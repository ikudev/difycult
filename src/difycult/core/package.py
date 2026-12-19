"""Load, validate, and build Dify DSL (.yml/.yaml) and App Package (.ifpkg) files."""
from dataclasses import dataclass, field
import hashlib
import io
import os
import posixpath
import re
from typing import Any, BinaryIO, Optional
import zipfile
import zlib

import yaml

ZIP_MAGIC_PREFIXES = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")


@dataclass
class BundledWorkflowTool:
    """A workflow bundled inside a .ifpkg v2 archive as a Workflow Tool."""

    id: str
    path: str
    name: str
    label: str
    provider_id: str
    dsl: dict
    raw_yaml: str


@dataclass
class BundledAgentSkill:
    """A Dify Agent Skill ZIP archive bundled inside a .ifpkg archive."""

    id: str
    path: str
    scope: str
    name: str
    package_ref: str
    zip_bytes: bytes


@dataclass
class BundledAgentFile:
    """A file asset bundled inside a .ifpkg archive for an Agent's config_files."""

    id: str
    path: str
    package_ref: str
    data_bytes: bytes


@dataclass
class BundledIcon:
    """An uploaded icon image bundled inside a .ifpkg archive."""

    id: str
    path: str
    data_bytes: bytes


@dataclass
class LoadedDifySource:
    """Normalized representation of a loaded Dify DSL or .ifpkg archive."""

    dsl: dict
    raw_yaml: str
    source_path: str
    source_format: str
    package_format: Optional[str] = None
    format_version: Optional[int] = None
    app_member_path: Optional[str] = None
    manifest: Optional[dict] = None
    workflow_tools: list[BundledWorkflowTool] = field(default_factory=list)
    icon_paths: list[str] = field(default_factory=list)
    agent_resource_refs: list[str] = field(default_factory=list)
    agent_skills: dict[str, list[BundledAgentSkill]] = field(default_factory=dict)
    agent_files: dict[str, list[BundledAgentFile]] = field(default_factory=dict)
    icons: list[BundledIcon] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def is_ifpkg_bytes(data: bytes) -> bool:
    """Return True if raw bytes represent a ZIP-based .ifpkg archive."""
    if not data.startswith(ZIP_MAGIC_PREFIXES):
        return False
    return zipfile.is_zipfile(io.BytesIO(data))


def is_ifpkg_file(path: str) -> bool:
    """Return True if path has a .ifpkg extension or is a ZIP archive."""
    if path.lower().endswith(".ifpkg"):
        return True
    return os.path.isfile(path) and zipfile.is_zipfile(path)


def _validate_member_path(member_path: str, source_label: str) -> None:
    if not member_path or "\\" in member_path or member_path.startswith("/"):
        raise ValueError(f"Unsafe archive member path '{member_path}' in {source_label}")
    norm = posixpath.normpath(member_path)
    if norm in ("", ".", "..") or norm.startswith("../") or "/../" in f"/{member_path}/":
        raise ValueError(f"Unsafe archive member path '{member_path}' in {source_label}")
    if ".." in member_path.split("/"):
        raise ValueError(f"Unsafe archive member path '{member_path}' in {source_label}")


def _verify_member_integrity(data: bytes, entry: dict, label: str) -> None:
    if "size" in entry and entry["size"] is not None:
        expected_size = entry["size"]
        if len(data) != expected_size:
            raise ValueError(f"Size mismatch for {label}: expected {expected_size} byte(s), got {len(data)}")
    if "sha256" in entry and entry["sha256"]:
        expected_sha = str(entry["sha256"]).lower()
        actual_sha = hashlib.sha256(data).hexdigest()
        if actual_sha != expected_sha:
            raise ValueError(f"SHA-256 mismatch for {label}: expected {expected_sha}, got {actual_sha}")


def _validate_dsl_mapping(dsl: object, source_label: str) -> dict:
    if not isinstance(dsl, dict):
        raise ValueError(f"Dify DSL must be a YAML mapping, got {type(dsl).__name__}: {source_label}")
    if "workflow" in dsl:
        return dsl
    if dsl.get("kind") == "app" and isinstance(dsl.get("app"), dict):
        return dsl
    raise ValueError(
        f"Invalid Dify DSL in {source_label}: expected top-level 'workflow' or ('kind: app' with 'app' mapping)."
    )


def _read_agent_resource_group(
    archive: zipfile.ZipFile,
    infos: dict[str, zipfile.ZipInfo],
    group: Any,
    *,
    package_ref: str,
    source_label: str,
) -> tuple[list[BundledAgentSkill], list[BundledAgentFile]]:
    skills: list[BundledAgentSkill] = []
    files: list[BundledAgentFile] = []
    if not isinstance(group, dict):
        raise ValueError(f"Invalid agent resource group for '{package_ref}' in {source_label}")

    for s_entry in group.get("skills") or []:
        if not isinstance(s_entry, dict):
            raise ValueError(f"Invalid skill entry for '{package_ref}' in {source_label}")
        spath = s_entry.get("path")
        if not isinstance(spath, str) or spath not in infos:
            raise ValueError(f"Skill member '{spath}' listed in manifest.yaml not found in {source_label}")
        s_bytes = archive.read(spath)
        _verify_member_integrity(s_bytes, s_entry, f"{source_label}!{spath}")
        skills.append(
            BundledAgentSkill(
                id=str(s_entry.get("id") or os.path.splitext(spath)[0]),
                path=spath,
                scope=str(s_entry.get("scope") or "agent_config"),
                name=str(s_entry.get("name") or ""),
                package_ref=package_ref,
                zip_bytes=s_bytes,
            )
        )

    for f_entry in group.get("files") or []:
        if not isinstance(f_entry, dict):
            raise ValueError(f"Invalid file entry for '{package_ref}' in {source_label}")
        fpath = f_entry.get("path")
        if not isinstance(fpath, str) or fpath not in infos:
            raise ValueError(f"File member '{fpath}' listed in manifest.yaml not found in {source_label}")
        f_bytes = archive.read(fpath)
        _verify_member_integrity(f_bytes, f_entry, f"{source_label}!{fpath}")
        files.append(
            BundledAgentFile(
                id=str(f_entry.get("id") or os.path.splitext(fpath)[0]),
                path=fpath,
                package_ref=package_ref,
                data_bytes=f_bytes,
            )
        )

    return skills, files


def _load_ifpkg_from_stream(
    stream: BinaryIO,
    source_label: str,
    *,
    allow_workflow_tools: bool = True,
) -> LoadedDifySource:
    warnings: list[str] = []
    try:
        with zipfile.ZipFile(stream, "r") as archive:
            infos: dict[str, zipfile.ZipInfo] = {}
            seen_casefolded: set[str] = set()
            for info in archive.infolist():
                if info.is_dir():
                    continue
                _validate_member_path(info.filename, source_label)
                cf = info.filename.casefold()
                if cf in seen_casefolded:
                    raise ValueError(f"Duplicate archive member '{info.filename}' in {source_label}")
                seen_casefolded.add(cf)
                infos[info.filename] = info

            if "manifest.yaml" not in infos:
                raise ValueError(f"Invalid .ifpkg archive (missing manifest.yaml): {source_label}")

            manifest_raw = archive.read("manifest.yaml").decode("utf-8-sig")
            manifest = yaml.safe_load(manifest_raw)
            if not isinstance(manifest, dict):
                raise ValueError(f"Invalid manifest.yaml in {source_label}: expected a YAML mapping")

            pkg_format = manifest.get("format")
            if pkg_format not in ("dify.app", "dify.roster-agent"):
                raise ValueError(f"Unsupported .ifpkg manifest format {pkg_format!r} in {source_label}")

            format_version = manifest.get("format_version")
            if not isinstance(format_version, int) or isinstance(format_version, bool) or format_version < 1:
                raise ValueError(f"Invalid .ifpkg format_version {format_version!r} in {source_label}")
            if pkg_format == "dify.roster-agent" and format_version != 1:
                warnings.append(
                    f"Unknown dify.roster-agent format_version {format_version} in {source_label}; attempting best-effort load."
                )
            elif pkg_format == "dify.app" and format_version not in (1, 2):
                warnings.append(
                    f"Unknown .ifpkg format_version {format_version} in {source_label}; attempting best-effort load."
                )

            apps = manifest.get("apps")
            if not isinstance(apps, list) or not apps or not isinstance(apps[0], dict):
                raise ValueError(f"Invalid .ifpkg manifest in {source_label}: 'apps' must contain an app entry")
            app_entry = apps[0]
            app_path = app_entry.get("path")
            if (
                not isinstance(app_path, str)
                or not app_path
                or "/" in app_path
                or "\\" in app_path
                or ".." in app_path
                or not app_path.lower().endswith((".yaml", ".yml"))
                or app_path.casefold() == "manifest.yaml"
            ):
                raise ValueError(f"Invalid app member path {app_path!r} in {source_label}")
            if app_path not in infos:
                raise ValueError(f"App DSL member '{app_path}' listed in manifest.yaml not found in {source_label}")

            app_bytes = archive.read(app_path)
            _verify_member_integrity(app_bytes, app_entry, f"{source_label}!{app_path}")
            raw_yaml = app_bytes.decode("utf-8-sig")
            dsl = _validate_dsl_mapping(yaml.safe_load(raw_yaml), f"{source_label}!{app_path}")

            icons_raw = manifest.get("icons") or []
            icon_paths: list[str] = []
            icons: list[BundledIcon] = []
            if isinstance(icons_raw, list):
                for item in icons_raw:
                    if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                        continue
                    ipath = item["path"]
                    icon_paths.append(ipath)
                    if ipath not in infos:
                        raise ValueError(f"Icon member '{ipath}' listed in manifest.yaml not found in {source_label}")
                    ibytes = archive.read(ipath)
                    _verify_member_integrity(ibytes, item, f"{source_label}!{ipath}")
                    icons.append(
                        BundledIcon(
                            id=str(item.get("id") or os.path.splitext(ipath)[0]),
                            path=ipath,
                            data_bytes=ibytes,
                        )
                    )

            agent_skills: dict[str, list[BundledAgentSkill]] = {}
            agent_files: dict[str, list[BundledAgentFile]] = {}

            if pkg_format == "dify.roster-agent":
                app_mode = str((dsl.get("app") or {}).get("mode") or "").strip().lower()
                agent_meta = dsl.get("agent")
                agent_pkgs = dsl.get("agent_packages")
                pkg_ref = agent_meta.get("package_ref") if isinstance(agent_meta, dict) else None
                if (
                    dsl.get("kind") != "app"
                    or app_mode != "agent"
                    or not isinstance(pkg_ref, str)
                    or not pkg_ref
                    or not isinstance(agent_pkgs, dict)
                    or pkg_ref not in agent_pkgs
                ):
                    raise ValueError(
                        f"Invalid Roster Agent package '{source_label}': "
                        "app.yaml must declare kind: app, app.mode: agent, agent.package_ref, and agent_packages."
                    )
                agent_resource_refs = [pkg_ref]
                skills, files = _read_agent_resource_group(
                    archive,
                    infos,
                    {"skills": manifest.get("skills") or [], "files": manifest.get("files") or []},
                    package_ref=pkg_ref,
                    source_label=source_label,
                )
                if skills:
                    agent_skills[pkg_ref] = skills
                if files:
                    agent_files[pkg_ref] = files
                workflow_tools: list[BundledWorkflowTool] = []
            else:
                agent_resources_raw = manifest.get("agent_resources") or {}
                agent_resource_refs = list(agent_resources_raw.keys()) if isinstance(agent_resources_raw, dict) else []
                if isinstance(agent_resources_raw, dict):
                    for ref, group in agent_resources_raw.items():
                        skills, files = _read_agent_resource_group(
                            archive,
                            infos,
                            group,
                            package_ref=str(ref),
                            source_label=source_label,
                        )
                        if skills:
                            agent_skills[str(ref)] = skills
                        if files:
                            agent_files[str(ref)] = files

                workflow_tools_raw = manifest.get("workflow_tools") or []
                if workflow_tools_raw and not allow_workflow_tools:
                    raise ValueError(f"Nested workflow tool .ifpkg must not bundle workflow tools: {source_label}")
                if workflow_tools_raw and format_version == 1:
                    raise ValueError(f"App package workflow tools require format_version 2: {source_label}")

                workflow_tools = []
                if isinstance(workflow_tools_raw, list):
                    for tool_entry in workflow_tools_raw:
                        if not isinstance(tool_entry, dict):
                            raise ValueError(f"Invalid workflow_tools entry in {source_label}")
                        tool_path = tool_entry.get("path")
                        if not isinstance(tool_path, str) or tool_path not in infos:
                            raise ValueError(
                                f"Workflow tool member '{tool_path}' listed in manifest.yaml not found in {source_label}"
                            )
                        tool_bytes = archive.read(tool_path)
                        _verify_member_integrity(tool_bytes, tool_entry, f"{source_label}!{tool_path}")
                        nested = _load_ifpkg_from_stream(
                            io.BytesIO(tool_bytes),
                            f"{source_label}!{tool_path}",
                            allow_workflow_tools=False,
                        )
                        warnings.extend(nested.warnings)
                        workflow_tools.append(
                            BundledWorkflowTool(
                                id=str(tool_entry.get("id", "")),
                                path=tool_path,
                                name=str(tool_entry.get("name", "")),
                                label=str(tool_entry.get("label", "")),
                                provider_id=str(tool_entry.get("provider_id", "")),
                                dsl=nested.dsl,
                                raw_yaml=nested.raw_yaml,
                            )
                        )

            return LoadedDifySource(
                dsl=dsl,
                raw_yaml=raw_yaml,
                source_path=source_label,
                source_format="ifpkg",
                package_format=pkg_format,
                format_version=format_version,
                app_member_path=app_path,
                manifest=manifest,
                workflow_tools=workflow_tools,
                icon_paths=icon_paths,
                agent_resource_refs=agent_resource_refs,
                agent_skills=agent_skills,
                agent_files=agent_files,
                icons=icons,
                warnings=warnings,
            )
    except (zipfile.BadZipFile, OSError, zlib.error, EOFError) as exc:
        raise ValueError(f"Invalid .ifpkg archive (not a valid ZIP file): {source_label}") from exc


def build_ifpkg_bytes(
    dsl: dict,
    *,
    package_format: str = "dify.app",
    format_version: Optional[int] = None,
    app_path: str = "app.yaml",
    skill_archives: Optional[dict[str, list[dict[str, Any]]]] = None,
    file_assets: Optional[dict[str, list[dict[str, Any]]]] = None,
    icons: Optional[list[dict[str, Any]]] = None,
) -> bytes:
    """Build a Dify-compliant ``.ifpkg`` ZIP archive (``dify.roster-agent`` v1 or ``dify.app`` v2)."""
    if package_format not in ("dify.app", "dify.roster-agent"):
        raise ValueError(f"Unsupported package_format {package_format!r}")
    resolved_version = format_version if format_version is not None else (1 if package_format == "dify.roster-agent" else 2)

    app_bytes = yaml.safe_dump(dsl, sort_keys=False, allow_unicode=True).encode("utf-8")
    manifest: dict[str, Any] = {
        "format": package_format,
        "format_version": resolved_version,
        "apps": [
            {
                "path": app_path,
                "size": len(app_bytes),
                "sha256": hashlib.sha256(app_bytes).hexdigest(),
            }
        ],
    }

    skill_archives = skill_archives or {}
    file_assets = file_assets or {}
    icons = icons or []

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
        zf.writestr(app_path, app_bytes)

        manifest_icons: list[dict[str, Any]] = []
        for icon in icons:
            ibytes = icon["bytes"]
            ipath = icon["path"]
            zf.writestr(ipath, ibytes)
            manifest_icons.append(
                {
                    "id": icon["id"],
                    "path": ipath,
                    "size": len(ibytes),
                    "sha256": hashlib.sha256(ibytes).hexdigest(),
                }
            )
        if manifest_icons:
            manifest["icons"] = manifest_icons

        if package_format == "dify.roster-agent":
            pkg_ref = str((dsl.get("agent") or {}).get("package_ref") or "")
            if not pkg_ref and skill_archives:
                pkg_ref = next(iter(skill_archives))
            skills_meta: list[dict[str, Any]] = []
            for sk in skill_archives.get(pkg_ref, []):
                zbytes = sk["bytes"]
                spath = sk["path"]
                zf.writestr(spath, zbytes)
                skills_meta.append(
                    {
                        "id": sk["id"],
                        "path": spath,
                        "size": len(zbytes),
                        "sha256": hashlib.sha256(zbytes).hexdigest(),
                        "scope": sk.get("scope", "agent_config"),
                        "name": sk["name"],
                    }
                )
            files_meta: list[dict[str, Any]] = []
            for fa in file_assets.get(pkg_ref, []):
                fbytes = fa["bytes"]
                fpath = fa["path"]
                zf.writestr(fpath, fbytes)
                files_meta.append(
                    {
                        "id": fa["id"],
                        "path": fpath,
                        "size": len(fbytes),
                        "sha256": hashlib.sha256(fbytes).hexdigest(),
                    }
                )
            manifest["skills"] = skills_meta
            manifest["files"] = files_meta
        else:
            agent_resources: dict[str, dict[str, list[dict[str, Any]]]] = {}
            all_refs = list(dict.fromkeys([*skill_archives.keys(), *file_assets.keys()]))
            for ref in all_refs:
                skills_meta = []
                for sk in skill_archives.get(ref, []):
                    zbytes = sk["bytes"]
                    spath = sk["path"]
                    zf.writestr(spath, zbytes)
                    skills_meta.append(
                        {
                            "id": sk["id"],
                            "path": spath,
                            "size": len(zbytes),
                            "sha256": hashlib.sha256(zbytes).hexdigest(),
                            "scope": sk.get("scope", "agent_config"),
                            "name": sk["name"],
                        }
                    )
                files_meta = []
                for fa in file_assets.get(ref, []):
                    fbytes = fa["bytes"]
                    fpath = fa["path"]
                    zf.writestr(fpath, fbytes)
                    files_meta.append(
                        {
                            "id": fa["id"],
                            "path": fpath,
                            "size": len(fbytes),
                            "sha256": hashlib.sha256(fbytes).hexdigest(),
                        }
                    )
                agent_resources[ref] = {"skills": skills_meta, "files": files_meta}
            if agent_resources:
                manifest["agent_resources"] = agent_resources

        zf.writestr("manifest.yaml", yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True))

    return buf.getvalue()


def load_ifpkg_bytes(data: bytes, source_label: str = "<memory>") -> LoadedDifySource:
    """Load and validate an in-memory .ifpkg archive."""
    return _load_ifpkg_from_stream(io.BytesIO(data), source_label)


def load_dify_source(path: str) -> LoadedDifySource:
    """Load a Dify DSL (.yml/.yaml) or App Package (.ifpkg) file from disk."""
    abs_path = os.path.abspath(path)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"DSL or .ifpkg file not found: {abs_path}")

    if is_ifpkg_file(abs_path):
        with open(abs_path, "rb") as f:
            return _load_ifpkg_from_stream(f, abs_path)

    with open(abs_path, encoding="utf-8-sig") as f:
        raw_yaml = f.read()
    dsl = _validate_dsl_mapping(yaml.safe_load(raw_yaml), abs_path)
    return LoadedDifySource(
        dsl=dsl,
        raw_yaml=raw_yaml,
        source_path=abs_path,
        source_format="dsl",
    )


def load_dsl_dict(path: str) -> dict:
    """Load and return the Dify DSL dict from a .yml/.yaml or .ifpkg file."""
    return load_dify_source(path).dsl


def slugify_workflow_name(raw: str) -> str:
    """Convert an app or file name into a safe ASCII snake_case workflow directory name."""
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", raw).strip("_").lower()
    if not slug:
        return ""
    if slug[0].isdigit():
        slug = f"wf_{slug}"
    return slug


def derive_workflow_name(source: LoadedDifySource) -> str:
    """Derive a default workflow directory name from app metadata or source filename."""
    app_name = str((source.dsl.get("app") or {}).get("name") or "")
    candidate = slugify_workflow_name(app_name)
    if candidate:
        return candidate

    stem = os.path.splitext(os.path.basename(source.source_path))[0]
    candidate = slugify_workflow_name(stem)
    if candidate:
        return candidate

    raise ValueError(
        "Could not derive an ASCII workflow name from app metadata or filename; specify a workflow name explicitly."
    )
