"""Transpile template.yml + nodes/*.py + prompts/*.prompt + skills/* into dist/<name>.yml or .ifpkg."""
import ast
import os
from typing import Any, Optional
import yaml

from difycult.core.config import (
    BlockDumper,
    get_workflow_name,
    is_dify_agent_v2_node,
    is_model_config_dsl,
    is_roster_agent_dsl,
    load_workflow_env,
    require_workflow_dir,
    resolve_dist_dir,
)
from difycult.core.package import build_ifpkg_bytes
from difycult.core.skill_package import pack_skill_dir
from difycult.llm.dotprompt import (
    agent_prompt_ref,
    agent_v2_job_prompt_ref,
    check_agent_prompt_links,
    check_agent_v2_prompt_links,
    compile_dotprompt_into_agent_node,
    compile_dotprompt_into_agent_v2_node,
    compile_dotprompt_into_dify_node,
    compile_dotprompt_into_model_config,
    compile_dotprompt_into_roster_agent,
    roster_agent_prompt_ref,
)


def _validate_signature(py_path: str, code_str: str, expected_vars: list, title: str, nid: str):
    tree = ast.parse(code_str, filename=py_path)
    fn = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main"), None)
    if fn is None:
        raise ValueError(f"Node [{nid}] '{title}' ({py_path}) is missing 'def main(...)'.")
    actual = [a.arg for a in fn.args.args]
    num_defaults = len(fn.args.defaults)
    required = actual[:-num_defaults] if num_defaults > 0 else actual
    if not fn.args.vararg and not fn.args.kwarg:
        # Valid if expected matches all arguments, or matches required arguments with optional defaults omitted in YAML
        is_valid = (actual == expected_vars) or (required == expected_vars and len(actual) >= len(expected_vars))
        if not is_valid:
            raise ValueError(
                f"Signature mismatch in [{nid}] '{title}' ({py_path}):\n"
                f"  YAML variables: {expected_vars}\n  Python main() : {actual}"
            )


def _has_local_agent_resources(dsl: dict) -> bool:
    agent_pkgs = dsl.get("agent_packages")
    if not isinstance(agent_pkgs, dict):
        return False
    for pkg in agent_pkgs.values():
        if not isinstance(pkg, dict):
            continue
        soul = pkg.get("soul") if isinstance(pkg.get("soul"), dict) else {}
        for sk in soul.get("config_skills") or []:
            if isinstance(sk, dict) and isinstance(sk.get("file_id"), str) and sk["file_id"].startswith("@dir:"):
                return True
        for wsk in pkg.get("workspace_skills") or []:
            if isinstance(wsk, dict) and isinstance(wsk.get("source"), str) and wsk["source"].startswith("@dir:"):
                return True
        for cf in soul.get("config_files") or []:
            if isinstance(cf, dict) and isinstance(cf.get("file_id"), str) and cf["file_id"].startswith("@file:"):
                return True
    return False


def _collect_and_compile_agent_resources(
    wf_dir: str,
    dsl: dict,
    *,
    for_ifpkg: bool,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]], list[dict[str, Any]], int]:
    """Pack `@dir:` skills and `@file:` config_files, updating `dsl` in-place.

    Returns ``(skill_archives, file_assets, icons, skill_count)``.
    """
    agent_pkgs = dsl.get("agent_packages")
    if not isinstance(agent_pkgs, dict):
        return {}, {}, [], 0

    skill_archives: dict[str, list[dict[str, Any]]] = {}
    file_assets: dict[str, list[dict[str, Any]]] = {}
    icons: list[dict[str, Any]] = []
    skill_idx = 0
    file_idx = 0
    skill_count = 0

    for pkg_ref, pkg in agent_pkgs.items():
        if not isinstance(pkg, dict):
            continue
        ref_str = str(pkg_ref)
        soul = pkg.get("soul") if isinstance(pkg.get("soul"), dict) else {}
        config_skills = soul.get("config_skills") if isinstance(soul.get("config_skills"), list) else []
        workspace_skills = pkg.get("workspace_skills") if isinstance(pkg.get("workspace_skills"), list) else []
        config_files = soul.get("config_files") if isinstance(soul.get("config_files"), list) else []
        omitted = pkg.get("omitted_assets") if isinstance(pkg.get("omitted_assets"), list) else []

        ref_skills: list[dict[str, Any]] = []
        ref_files: list[dict[str, Any]] = []

        for sk in config_skills:
            if not isinstance(sk, dict):
                continue
            fid = sk.get("file_id")
            if not (isinstance(fid, str) and fid.startswith("@dir:")):
                continue
            rel_dir = fid[len("@dir:"):].strip()
            abs_dir = os.path.join(wf_dir, rel_dir.replace("/", os.sep))
            zbytes, manifest = pack_skill_dir(abs_dir)
            skill_count += 1
            if manifest.get("description"):
                sk["description"] = manifest["description"]
            if for_ifpkg:
                skill_idx += 1
                sid = f"s_{skill_idx:06d}"
                sk["file_id"] = sid
                sk["is_missing"] = False
                sk["size"] = manifest["size"]
                sk["hash"] = manifest["hash"]
                sk.setdefault("file_kind", "tool_file")
                sk.setdefault("mime_type", "application/zip")
                ref_skills.append(
                    {
                        "id": sid,
                        "path": f"{sid}.zip",
                        "scope": "agent_config",
                        "name": str(sk.get("name") or manifest["name"]),
                        "bytes": zbytes,
                    }
                )
            else:
                sk["file_id"] = ""
                sk["is_missing"] = True
                sk["size"] = manifest["size"]
                sk["hash"] = manifest["hash"]
                if not any(
                    isinstance(oa, dict) and oa.get("kind") == "skill" and oa.get("name") == sk.get("name")
                    for oa in omitted
                ):
                    omitted.append(
                        {
                            "kind": "skill",
                            "name": str(sk.get("name") or manifest["name"]),
                            "size": manifest["size"],
                            "hash": manifest["hash"],
                            "mime_type": "application/zip",
                        }
                    )

        for wsk in workspace_skills:
            if not isinstance(wsk, dict):
                continue
            src = wsk.pop("source", None)
            if not (isinstance(src, str) and src.startswith("@dir:")):
                continue
            rel_dir = src[len("@dir:"):].strip()
            abs_dir = os.path.join(wf_dir, rel_dir.replace("/", os.sep))
            zbytes, manifest = pack_skill_dir(abs_dir)
            skill_count += 1
            if manifest.get("description") and not wsk.get("description"):
                wsk["description"] = manifest["description"]
            if manifest.get("display_name") and not wsk.get("display_name"):
                wsk["display_name"] = manifest["display_name"]
            if for_ifpkg:
                skill_idx += 1
                sid = f"s_{skill_idx:06d}"
                ref_skills.append(
                    {
                        "id": sid,
                        "path": f"{sid}.zip",
                        "scope": "workspace",
                        "name": str(wsk.get("name") or manifest["name"]),
                        "bytes": zbytes,
                    }
                )

        for cf in config_files:
            if not isinstance(cf, dict):
                continue
            fid = cf.get("file_id")
            if not (isinstance(fid, str) and fid.startswith("@file:")):
                continue
            rel_f = fid[len("@file:"):].strip()
            abs_f = os.path.join(wf_dir, rel_f.replace("/", os.sep))
            if not os.path.isfile(abs_f):
                raise FileNotFoundError(f"Agent config file not found: {abs_f}")
            with open(abs_f, "rb") as f_in:
                fbytes = f_in.read()
            if for_ifpkg:
                file_idx += 1
                fid_new = f"f_{file_idx:06d}"
                ext = os.path.splitext(rel_f)[1] or ".bin"
                cf["file_id"] = fid_new
                cf["is_missing"] = False
                cf["size"] = len(fbytes)
                ref_files.append(
                    {
                        "id": fid_new,
                        "path": f"{fid_new}{ext}",
                        "bytes": fbytes,
                    }
                )
            else:
                cf["file_id"] = ""
                cf["is_missing"] = True
                cf["size"] = len(fbytes)

        if omitted and not for_ifpkg:
            pkg["omitted_assets"] = omitted
        if ref_skills or ref_files:
            skill_archives[ref_str] = ref_skills
            file_assets[ref_str] = ref_files

    if for_ifpkg:
        icons_dir = os.path.join(wf_dir, "assets", "icons")
        if os.path.isdir(icons_dir):
            for fname in sorted(os.listdir(icons_dir)):
                abs_icon = os.path.join(icons_dir, fname)
                if not os.path.isfile(abs_icon):
                    continue
                with open(abs_icon, "rb") as i_in:
                    ibytes = i_in.read()
                icons.append(
                    {
                        "id": os.path.splitext(fname)[0],
                        "path": fname,
                        "bytes": ibytes,
                    }
                )

    return skill_archives, file_assets, icons, skill_count


def _assert_no_unresolved_prompt_refs(dsl: dict) -> None:
    """Fail the build if any `@file:` prompt placeholder remains after compilation."""
    unresolved: list[str] = []
    mc = dsl.get("model_config")
    if isinstance(mc, dict):
        pre = mc.get("pre_prompt")
        if isinstance(pre, str) and pre.startswith("@file:"):
            unresolved.append(f"model_config.pre_prompt={pre}")

    agent_pkgs = dsl.get("agent_packages")
    if isinstance(agent_pkgs, dict):
        for pkg_ref, pkg in agent_pkgs.items():
            if not isinstance(pkg, dict):
                continue
            sys_ref = roster_agent_prompt_ref(pkg)
            if sys_ref:
                unresolved.append(f"agent_packages.{pkg_ref}.soul.prompt.system_prompt=@file:{sys_ref}")

    for node in ((dsl.get("workflow") or {}).get("graph") or {}).get("nodes") or []:
        if not isinstance(node, dict):
            continue
        data = node.get("data") or {}
        if data.get("type") == "agent" and is_dify_agent_v2_node(data):
            job_ref = agent_v2_job_prompt_ref(data)
            if job_ref:
                nid = node.get("id", "")
                unresolved.append(f"node[{nid}].agent_job.workflow_prompt=@file:{job_ref}")

    if unresolved:
        raise ValueError(
            "Unresolved @file: prompt placeholder(s) remain after compiling: "
            + ", ".join(unresolved)
        )


def build_dsl(
    inject_env: bool = True,
    out_path: Optional[str] = None,
    workflow_dir: Optional[str] = None,
    dist_dir: Optional[str] = None,
    output_format: str = "auto",
) -> str:
    """Compile template.yml, Code nodes, Dotprompts, and Agent skills into dist/<name>.yml or .ifpkg."""
    wf_dir = require_workflow_dir(workflow_dir)
    wf_name = get_workflow_name(wf_dir)
    load_workflow_env(wf_dir)

    fmt = (output_format or "auto").strip().lower()
    if fmt not in ("auto", "yaml", "ifpkg"):
        raise ValueError(f"Unsupported build format '{output_format}'. Choose 'auto', 'yaml', or 'ifpkg'.")

    template_path = os.path.join(wf_dir, "template.yml")
    if not os.path.isfile(template_path):
        legacy_path = os.path.join(wf_dir, "workflow.t.yml")
        if os.path.isfile(legacy_path):
            template_path = legacy_path
        else:
            raise FileNotFoundError(f"Template DSL not found: {template_path}")

    with open(template_path, encoding="utf-8") as f:
        dsl = yaml.safe_load(f)

    count = 0
    prompt_count = 0
    agent_prompt_count = 0
    is_mc = is_model_config_dsl(dsl) and isinstance(dsl.get("model_config"), dict)
    is_roster = is_roster_agent_dsl(dsl)
    app_mode = str((dsl.get("app") or {}).get("mode") or "workflow").strip().lower()

    if is_mc:
        mc = dsl["model_config"]
        pre = mc.get("pre_prompt")
        if isinstance(pre, str) and pre.startswith("@file:"):
            rel = pre[len("@file:"):].strip()
            prompt_path = os.path.join(wf_dir, rel.replace("/", os.sep))
            if not os.path.isfile(prompt_path):
                raise FileNotFoundError(f"Prompt file not found for model_config.pre_prompt: {prompt_path}")
            compile_dotprompt_into_model_config(prompt_path, mc)
            prompt_count += 1
    elif is_roster:
        agent_meta = dsl.get("agent") if isinstance(dsl.get("agent"), dict) else {}
        pkg_ref = str(agent_meta.get("package_ref") or "agent_1")
        pkg = (dsl.get("agent_packages") or {}).get(pkg_ref)
        if isinstance(pkg, dict):
            rel = roster_agent_prompt_ref(pkg)
            if rel:
                prompt_path = os.path.join(wf_dir, rel.replace("/", os.sep))
                if not os.path.isfile(prompt_path):
                    raise FileNotFoundError(f"Prompt file not found for agent_packages.{pkg_ref}: {prompt_path}")
                compile_dotprompt_into_roster_agent(prompt_path, pkg)
                agent_prompt_count += 1
    else:
        agent_packages = dsl.get("agent_packages") if isinstance(dsl.get("agent_packages"), dict) else {}
        compiled_pkg_prompts: set[str] = set()

        for node in (dsl.get("workflow") or {}).get("graph", {}).get("nodes", []):
            data = node.get("data", {})
            ntype = data.get("type")
            if ntype == "code":
                ref = data.get("code", "")
                if isinstance(ref, str) and ref.startswith("@file:"):
                    rel = ref[len("@file:"):].strip()
                    py_path = os.path.join(wf_dir, rel.replace("/", os.sep))
                    with open(py_path, encoding="utf-8") as pf:
                        code_str = "\n".join(l.rstrip() for l in pf.read().splitlines()).strip() + "\n"
                    expected = [v.get("variable", "") for v in data.get("variables", []) if v.get("variable")]
                    _validate_signature(py_path, code_str, expected, data.get("title", ""), str(node.get("id", "")))
                    data["code"] = code_str
                    count += 1
            elif ntype == "agent":
                node_label = f"[{node.get('id', '')}] '{data.get('title', '')}'"
                if is_dify_agent_v2_node(data):
                    binding = data.get("agent_binding") if isinstance(data.get("agent_binding"), dict) else {}
                    pkg_ref = binding.get("package_ref")
                    pkg = agent_packages.get(pkg_ref) if isinstance(pkg_ref, str) else None
                    try:
                        check_agent_v2_prompt_links(data, pkg)
                        sys_ref = roster_agent_prompt_ref(pkg) if isinstance(pkg, dict) else None
                        job_ref = agent_v2_job_prompt_ref(data)
                        if sys_ref and sys_ref == job_ref:
                            prompt_path = os.path.join(wf_dir, sys_ref.replace("/", os.sep))
                            if not os.path.isfile(prompt_path):
                                raise FileNotFoundError(f"Prompt file not found for {node_label}: {prompt_path}")
                            compile_dotprompt_into_agent_v2_node(prompt_path, data, pkg)
                            compiled_pkg_prompts.add(str(pkg_ref))
                            agent_prompt_count += 1
                        else:
                            if sys_ref and str(pkg_ref) not in compiled_pkg_prompts:
                                sys_path = os.path.join(wf_dir, sys_ref.replace("/", os.sep))
                                if not os.path.isfile(sys_path):
                                    raise FileNotFoundError(f"Prompt file not found for {node_label}: {sys_path}")
                                compile_dotprompt_into_roster_agent(sys_path, pkg)
                                compiled_pkg_prompts.add(str(pkg_ref))
                                agent_prompt_count += 1
                            if job_ref:
                                job_path = os.path.join(wf_dir, job_ref.replace("/", os.sep))
                                if not os.path.isfile(job_path):
                                    raise FileNotFoundError(f"Prompt file not found for {node_label}: {job_path}")
                                compile_dotprompt_into_agent_v2_node(job_path, data, None)
                                agent_prompt_count += 1
                    except ValueError as exc:
                        raise ValueError(f"Agent V2 node {node_label}: {exc}") from exc
                    continue

                rel = agent_prompt_ref(data)
                try:
                    check_agent_prompt_links(data)
                    if rel:
                        prompt_path = os.path.join(wf_dir, rel.replace("/", os.sep))
                        if not os.path.isfile(prompt_path):
                            raise FileNotFoundError(f"Prompt file not found for {node_label}: {prompt_path}")
                        compile_dotprompt_into_agent_node(prompt_path, data)
                        agent_prompt_count += 1
                except ValueError as exc:
                    raise ValueError(f"Agent node {node_label}: {exc}") from exc
            elif ntype == "llm":
                pt = data.get("prompt_template")
                if isinstance(pt, str) and pt.startswith("@file:"):
                    rel = pt[len("@file:"):].strip()
                    prompt_path = os.path.join(wf_dir, rel.replace("/", os.sep))
                    if not os.path.isfile(prompt_path):
                        raise FileNotFoundError(
                            f"Prompt file not found for [{node.get('id', '')}] '{data.get('title', '')}': {prompt_path}"
                        )
                    compile_dotprompt_into_dify_node(prompt_path, data)
                    prompt_count += 1
                else:
                    messages = pt if isinstance(pt, list) else ([pt] if isinstance(pt, dict) else [])
                    for msg in messages:
                        if not isinstance(msg, dict):
                            continue
                        ref = msg.get("text", "")
                        if isinstance(ref, str) and ref.startswith("@file:"):
                            rel = ref[len("@file:"):].strip()
                            prompt_path = os.path.join(wf_dir, rel.replace("/", os.sep))
                            if not os.path.isfile(prompt_path):
                                raise FileNotFoundError(
                                    f"Prompt file not found for [{node.get('id', '')}] '{data.get('title', '')}': {prompt_path}"
                                )
                            with open(prompt_path, encoding="utf-8") as pf:
                                msg["text"] = pf.read().rstrip("\n")
                            prompt_count += 1

        for pkg_ref, pkg in agent_packages.items():
            if str(pkg_ref) in compiled_pkg_prompts or not isinstance(pkg, dict):
                continue
            sys_ref = roster_agent_prompt_ref(pkg)
            if sys_ref:
                sys_path = os.path.join(wf_dir, sys_ref.replace("/", os.sep))
                if not os.path.isfile(sys_path):
                    raise FileNotFoundError(f"Prompt file not found for agent_packages.{pkg_ref}: {sys_path}")
                compile_dotprompt_into_roster_agent(sys_path, pkg)
                agent_prompt_count += 1

        if inject_env:
            for ev in (dsl.get("workflow") or {}).get("environment_variables", []):
                name = ev.get("name")
                if name and not name.startswith("DIFY_") and os.environ.get(name):
                    ev["value"] = os.environ[name]

    _assert_no_unresolved_prompt_refs(dsl)

    has_resources = _has_local_agent_resources(dsl)
    if fmt == "ifpkg":
        emit_ifpkg = True
    elif fmt == "yaml":
        emit_ifpkg = False
    else:
        if out_path and out_path.lower().endswith((".yml", ".yaml")):
            emit_ifpkg = False
        elif out_path and out_path.lower().endswith(".ifpkg"):
            emit_ifpkg = True
        else:
            emit_ifpkg = is_roster or has_resources

    skill_archives, file_assets, icons, skill_count = _collect_and_compile_agent_resources(
        wf_dir,
        dsl,
        for_ifpkg=emit_ifpkg,
    )

    resolved_dist = resolve_dist_dir(dist_dir, workflow_dir=wf_dir)
    os.makedirs(resolved_dist, exist_ok=True)
    if emit_ifpkg:
        target = out_path or os.path.join(resolved_dist, f"{wf_name}.ifpkg")
        os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
        pkg_format = "dify.roster-agent" if is_roster else "dify.app"
        pkg_bytes = build_ifpkg_bytes(
            dsl,
            package_format=pkg_format,
            skill_archives=skill_archives,
            file_assets=file_assets,
            icons=icons,
        )
        with open(target, "wb") as f:
            f.write(pkg_bytes)
        print(
            f"[build] Packaged {pkg_format} ({agent_prompt_count} Agent prompt(s), {skill_count} skill(s)) -> {target}"
        )
        return target

    target = out_path or os.path.join(resolved_dist, f"{wf_name}.yml")
    os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
    header = (
        f"# Dify App DSL ({app_mode}): {wf_name}\n"
        "# Auto-generated by difycult build from template.yml.\n\n"
    )
    with open(target, "w", encoding="utf-8") as f:
        f.write(header + yaml.dump(dsl, Dumper=BlockDumper, allow_unicode=True, sort_keys=False, width=120))

    if is_mc:
        print(f"[build] Compiled {app_mode} app ({prompt_count} prompt file(s)) -> {target}")
    elif is_roster:
        print(f"[build] Compiled roster agent ({agent_prompt_count} prompt file(s)) -> {target}")
    else:
        prompt_suffix = f", {prompt_count} LLM prompt file(s)" if prompt_count else ""
        if agent_prompt_count:
            prompt_suffix += f", {agent_prompt_count} Agent prompt file(s)"
        if skill_count:
            prompt_suffix += f", {skill_count} skill(s)"
        print(f"[build] Transpiled {count} code node(s){prompt_suffix} -> {target}")
    return target
