"""Dify Agent Skill package parsing, validation, packing, and unpacking (stdlib + PyYAML only)."""
from __future__ import annotations

import ast
import hashlib
import io
import os
import posixpath
import re
import zipfile
import zlib
from typing import Any, Optional

import yaml

SKILL_MD_NAME = "SKILL.md"
SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MAX_SKILL_NAME_LENGTH = 64
MAX_SKILL_DESCRIPTION_LENGTH = 1024
MAX_SKILL_MD_BYTES = 2 * 1024 * 1024
MAX_SKILL_ARCHIVE_BYTES = 50 * 1024 * 1024
MAX_SKILL_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_SKILL_ENTRIES = 500
_ZIP_READ_CHUNK_BYTES = 64 * 1024
MAX_SKILL_BODY_LINES = 500
MIN_DESCRIPTION_LENGTH = 25

_IGNORED_FILES = {".DS_Store", "Thumbs.db"}
_IGNORED_DIRS = {"__pycache__", ".git", ".pytest_cache", ".mypy_cache"}
_IGNORED_SUFFIXES = (".pyc", ".pyo")

# Relative resource paths commonly referenced from SKILL.md bodies.
_SKILL_FILE_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_./\-])((?:references|scripts|assets)/[A-Za-z0-9_.\-/]+)"
)
_TRIGGER_HINT_RE = re.compile(
    r"\b(?:use\s+when|when\s+(?:the\s+)?user|trigger\s+when|asks?\s+(?:for|about|to)|for\s+[a-z]+ing)\b",
    re.IGNORECASE,
)
_TODO_RE = re.compile(r"\b(?:TODO|TBD|FIXME|XXX)\b")


def _safe_member_path(name: str, source_label: str) -> str:
    """Validate an archive member path against zip-slip and unsafe characters."""
    if not name or "\x00" in name or "\\" in name or name.startswith("/"):
        raise ValueError(f"Unsafe skill archive member path '{name}' in {source_label}")
    norm = posixpath.normpath(name)
    if norm in ("", ".", "..") or norm.startswith("../") or "/../" in f"/{name}/":
        raise ValueError(f"Unsafe skill archive member path '{name}' in {source_label}")
    if ".." in name.split("/"):
        raise ValueError(f"Unsafe skill archive member path '{name}' in {source_label}")
    return norm


def parse_skill_md(content: str) -> tuple[dict[str, Any], str]:
    """Parse SKILL.md YAML frontmatter and Markdown body.

    Frontmatter delimiters must be standalone ``---`` lines. CRLF line endings
    are normalized to LF before parsing.
    """
    normalized = content.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}, normalized.strip()
    closing_index: Optional[int] = None
    for idx, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            closing_index = idx
            break
    if closing_index is None:
        return {}, normalized.strip()

    fm_raw = "\n".join(lines[1:closing_index])
    loaded = yaml.safe_load(fm_raw)
    if loaded is None:
        fm: dict[str, Any] = {}
    elif isinstance(loaded, dict):
        fm = loaded
    else:
        raise ValueError("SKILL.md frontmatter must be a YAML mapping")
    body = "\n".join(lines[closing_index + 1 :]).lstrip("\n")
    return fm, body


def validate_skill_frontmatter(fm: dict[str, Any]) -> list[str]:
    """Validate Dify SkillPackageService frontmatter requirements (`name`, `description`)."""
    errors: list[str] = []
    raw_name = fm.get("name")
    name = raw_name.strip() if isinstance(raw_name, str) else ""
    if not name:
        errors.append("SKILL.md frontmatter 'name' is required")
    elif len(name) > MAX_SKILL_NAME_LENGTH or SKILL_NAME_RE.fullmatch(name) is None:
        errors.append(
            "SKILL.md frontmatter 'name' must be 1-64 lowercase alphanumeric/hyphen characters "
            "(matching ^[a-z0-9]+(?:-[a-z0-9]+)*$)"
        )

    raw_desc = fm.get("description")
    desc = raw_desc.strip() if isinstance(raw_desc, str) else ""
    if not desc:
        errors.append("SKILL.md frontmatter 'description' is required")
    elif len(desc) > MAX_SKILL_DESCRIPTION_LENGTH:
        errors.append(
            f"SKILL.md frontmatter 'description' must be at most {MAX_SKILL_DESCRIPTION_LENGTH} characters "
            f"(got {len(desc)})"
        )
    return errors


def extract_skill_file_refs(body: str) -> list[str]:
    """Extract unique relative `references/...`, `scripts/...`, or `assets/...` paths from SKILL.md."""
    refs: list[str] = []
    seen: set[str] = set()
    for match in _SKILL_FILE_REF_RE.findall(body or ""):
        cleaned = match.rstrip(".,;:)`'\"")
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            refs.append(cleaned)
    return refs


def _find_skill_md(paths: list[str], source_label: str) -> str:
    candidates = [p for p in paths if posixpath.basename(p) == SKILL_MD_NAME]
    if not candidates:
        raise ValueError(f"Skill archive {source_label} must contain a SKILL.md")
    return min(candidates, key=lambda p: (p.count("/"), len(p)))


def _can_strip_single_top_level_folder(*, paths: list[str], entry_path: str) -> bool:
    if entry_path.count("/") != 1:
        return False
    candidates = [p for p in paths if p.count("/") == 1 and posixpath.basename(p) == SKILL_MD_NAME]
    return len(candidates) == 1 and candidates[0] == entry_path


def _read_zip_member_capped(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    *,
    max_bytes: int,
    source_label: str,
    member_label: Optional[str] = None,
) -> bytes:
    """Read a zip member in chunks while enforcing a hard uncompressed byte cap."""
    label = member_label or info.filename
    if info.file_size > max_bytes:
        raise ValueError(
            f"Member '{label}' in skill archive {source_label} exceeds uncompressed limit ({max_bytes} bytes)"
        )
    chunks: list[bytes] = []
    read_total = 0
    with zf.open(info, "r") as stream:
        while True:
            chunk = stream.read(_ZIP_READ_CHUNK_BYTES)
            if not chunk:
                break
            read_total += len(chunk)
            if read_total > max_bytes:
                raise ValueError(
                    f"Member '{label}' in skill archive {source_label} exceeds uncompressed limit ({max_bytes} bytes)"
                )
            chunks.append(chunk)
    return b"".join(chunks)


def _extract_zip_member_capped(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    out_path: str,
    *,
    max_bytes: int,
    source_label: str,
    member_label: Optional[str] = None,
) -> int:
    """Stream a zip member to disk in chunks while enforcing a hard uncompressed byte cap."""
    label = member_label or info.filename
    if info.file_size > max_bytes:
        raise ValueError(
            f"Member '{label}' in skill archive {source_label} exceeds uncompressed limit ({max_bytes} bytes)"
        )
    written = 0
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    try:
        with zf.open(info, "r") as src, open(out_path, "wb") as out_f:
            while True:
                chunk = src.read(_ZIP_READ_CHUNK_BYTES)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise ValueError(
                        f"Member '{label}' in skill archive {source_label} exceeds uncompressed limit ({max_bytes} bytes)"
                    )
                out_f.write(chunk)
    except Exception:
        if os.path.exists(out_path):
            try:
                os.remove(out_path)
            except OSError:
                pass
        raise
    return written


def unpack_skill_zip(
    zip_bytes: bytes,
    dest_dir: str,
    *,
    source_label: str = "<memory>",
) -> dict[str, Any]:
    """Validate a Dify skill ``.zip``/``.skill`` archive and unpack it into ``dest_dir``."""
    if not zip_bytes:
        raise ValueError(f"Skill archive {source_label} is empty")
    if len(zip_bytes) > MAX_SKILL_ARCHIVE_BYTES:
        raise ValueError(f"Skill archive {source_label} exceeds {MAX_SKILL_ARCHIVE_BYTES} bytes")

    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except (zipfile.BadZipFile, OSError, zlib.error, EOFError) as exc:
        raise ValueError(f"Skill archive {source_label} is not a valid ZIP file") from exc

    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_SKILL_ENTRIES:
            raise ValueError(f"Skill archive {source_label} has too many entries (>{MAX_SKILL_ENTRIES})")

        members: list[tuple[zipfile.ZipInfo, str]] = []
        seen_raw: set[str] = set()
        for info in infos:
            if info.is_dir():
                continue
            safe = _safe_member_path(info.filename, source_label)
            if safe in seen_raw:
                raise ValueError(f"Duplicate member path '{safe}' in skill archive {source_label}")
            seen_raw.add(safe)
            members.append((info, safe))

        member_paths = [p for _, p in members]
        entry_path = _find_skill_md(member_paths, source_label)
        skill_root = posixpath.dirname(entry_path)
        prefix = f"{skill_root}/" if skill_root else None
        strip_single_root = _can_strip_single_top_level_folder(paths=member_paths, entry_path=entry_path)

        normalized_members: dict[str, zipfile.ZipInfo] = {}
        for info, safe in members:
            if prefix is not None:
                if not safe.startswith(prefix):
                    if strip_single_root:
                        continue
                    raise ValueError(
                        f"Skill archive {source_label} contains files outside skill root '{skill_root}'"
                    )
                rel = safe[len(prefix) :]
            else:
                rel = safe
            if not rel or rel == ".":
                raise ValueError(f"Unsafe normalized path '{rel}' in skill archive {source_label}")
            if rel in normalized_members:
                raise ValueError(f"Duplicate normalized member path '{rel}' in skill archive {source_label}")
            normalized_members[rel] = info

        if SKILL_MD_NAME not in normalized_members:
            raise ValueError(f"Skill archive {source_label} is missing root SKILL.md")

        skill_md_info = normalized_members[SKILL_MD_NAME]
        skill_md_cap = min(MAX_SKILL_MD_BYTES, MAX_SKILL_UNCOMPRESSED_BYTES)
        if skill_md_info.file_size > skill_md_cap:
            raise ValueError(f"SKILL.md in {source_label} exceeds {skill_md_cap} bytes")

        declared_total = sum(max(0, info.file_size) for info in normalized_members.values())
        if declared_total > MAX_SKILL_UNCOMPRESSED_BYTES:
            raise ValueError(
                f"Skill archive {source_label} exceeds uncompressed size limit ({MAX_SKILL_UNCOMPRESSED_BYTES} bytes)"
            )

        try:
            skill_md_bytes = _read_zip_member_capped(
                zf,
                skill_md_info,
                max_bytes=skill_md_cap,
                source_label=source_label,
                member_label=SKILL_MD_NAME,
            )
            skill_md_raw = skill_md_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError(f"SKILL.md in {source_label} must be UTF-8 encoded") from exc

        skill_md_norm = skill_md_raw.replace("\r\n", "\n").replace("\r", "\n")
        fm, body = parse_skill_md(skill_md_norm)
        fm_errors = validate_skill_frontmatter(fm)
        if fm_errors:
            raise ValueError(f"Invalid SKILL.md in {source_label}: {'; '.join(fm_errors)}")

        dest_abs = os.path.abspath(dest_dir)
        os.makedirs(dest_abs, exist_ok=True)
        total_uncompressed = 0
        extracted_files: list[str] = []

        for rel in sorted(normalized_members):
            out_path = os.path.abspath(os.path.join(dest_abs, rel.replace("/", os.sep)))
            if out_path != dest_abs and not out_path.startswith(dest_abs + os.sep):
                raise ValueError(f"Unsafe destination path for '{rel}'")
            remaining = MAX_SKILL_UNCOMPRESSED_BYTES - total_uncompressed
            if rel == SKILL_MD_NAME:
                payload = skill_md_norm.encode("utf-8")
                if len(payload) > remaining:
                    raise ValueError(
                        f"Skill archive {source_label} exceeds uncompressed size limit ({MAX_SKILL_UNCOMPRESSED_BYTES} bytes)"
                    )
                os.makedirs(os.path.dirname(out_path), exist_ok=True)
                with open(out_path, "wb") as out_f:
                    out_f.write(payload)
                total_uncompressed += len(payload)
            else:
                written = _extract_zip_member_capped(
                    zf,
                    normalized_members[rel],
                    out_path,
                    max_bytes=remaining,
                    source_label=source_label,
                    member_label=rel,
                )
                total_uncompressed += written
            extracted_files.append(rel)

    return {
        "name": str(fm["name"]).strip(),
        "display_name": str(fm.get("display_name") or "").strip(),
        "description": str(fm["description"]).strip(),
        "frontmatter": fm,
        "body": body,
        "files": extracted_files,
        "size": total_uncompressed,
        "sha256": hashlib.sha256(zip_bytes).hexdigest(),
    }


def _collect_skill_files(skill_dir: str) -> list[tuple[str, str]]:
    """Return sorted ``(rel_posix_path, abs_path)`` pairs inside ``skill_dir``."""
    abs_root = os.path.abspath(skill_dir)
    if not os.path.isdir(abs_root):
        raise FileNotFoundError(f"Skill directory not found: {abs_root}")

    collected: list[tuple[str, str]] = []
    for root, dirs, files in os.walk(abs_root):
        dirs[:] = sorted(d for d in dirs if d not in _IGNORED_DIRS and not d.startswith("."))
        for fname in sorted(files):
            if fname.startswith(".") or fname in _IGNORED_FILES or fname.endswith(_IGNORED_SUFFIXES):
                continue
            abs_file = os.path.join(root, fname)
            rel_os = os.path.relpath(abs_file, abs_root)
            rel_posix = rel_os.replace(os.sep, "/")
            _safe_member_path(rel_posix, abs_root)
            collected.append((rel_posix, abs_file))
    collected.sort(key=lambda item: item[0])
    return collected


def pack_skill_dir(skill_dir: str) -> tuple[bytes, dict[str, Any]]:
    """Validate and pack a skill directory into deterministic Dify-compliant ZIP bytes."""
    abs_root = os.path.abspath(skill_dir)
    files = _collect_skill_files(abs_root)
    if len(files) > MAX_SKILL_ENTRIES:
        raise ValueError(f"Skill directory {abs_root} exceeds max entry limit ({MAX_SKILL_ENTRIES})")

    rel_map = dict(files)
    if SKILL_MD_NAME not in rel_map:
        raise ValueError(f"Skill directory {abs_root} is missing {SKILL_MD_NAME}")

    skill_md_path = rel_map[SKILL_MD_NAME]
    with open(skill_md_path, "rb") as f:
        raw_bytes = f.read()
    if len(raw_bytes) > MAX_SKILL_MD_BYTES:
        raise ValueError(f"{skill_md_path} exceeds max size ({MAX_SKILL_MD_BYTES} bytes)")
    try:
        skill_md_text = raw_bytes.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{skill_md_path} must be UTF-8 encoded") from exc

    if not skill_md_text.strip():
        raise ValueError(f"{skill_md_path} is empty")
    fm, _body = parse_skill_md(skill_md_text)
    fm_errors = validate_skill_frontmatter(fm)
    if fm_errors:
        raise ValueError(f"Invalid {SKILL_MD_NAME} in {abs_root}: {'; '.join(fm_errors)}")

    buf = io.BytesIO()
    total_size = 0
    file_names: list[str] = []
    fixed_dt = (2025, 1, 1, 0, 0, 0)

    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel_posix, abs_file in files:
            if rel_posix == SKILL_MD_NAME:
                payload = skill_md_text.encode("utf-8")
            else:
                with open(abs_file, "rb") as f:
                    payload = f.read()
            total_size += len(payload)
            zinfo = zipfile.ZipInfo(filename=rel_posix, date_time=fixed_dt)
            zinfo.compress_type = zipfile.ZIP_DEFLATED
            zinfo.external_attr = 0o644 << 16
            zf.writestr(zinfo, payload)
            file_names.append(rel_posix)

    archive_bytes = buf.getvalue()
    if len(archive_bytes) > MAX_SKILL_ARCHIVE_BYTES:
        raise ValueError(
            f"Packed skill archive for {abs_root} exceeds max size ({MAX_SKILL_ARCHIVE_BYTES} bytes)"
        )

    manifest = {
        "name": str(fm["name"]).strip(),
        "display_name": str(fm.get("display_name") or "").strip(),
        "description": str(fm["description"]).strip(),
        "entry_path": SKILL_MD_NAME,
        "files": file_names,
        "size": total_size,
        "hash": hashlib.sha256(archive_bytes).hexdigest(),
    }
    return archive_bytes, manifest


def validate_skill_directory(
    skill_dir: str,
    *,
    expected_name: Optional[str] = None,
    available_tools: Optional[set[str]] = None,
) -> tuple[list[str], list[str], dict[str, Any]]:
    """Run Dify compliance + authoring-quality checks on a skill directory.

    Returns ``(errors, warnings, metadata)``.
    """
    errors: list[str] = []
    warnings: list[str] = []
    abs_root = os.path.abspath(skill_dir)

    if not os.path.isdir(abs_root):
        return [f"Skill directory not found: {abs_root}"], [], {}

    skill_md_path = os.path.join(abs_root, SKILL_MD_NAME)
    if not os.path.isfile(skill_md_path):
        return [f"Skill directory missing {SKILL_MD_NAME}: {abs_root}"], [], {}

    try:
        files = _collect_skill_files(abs_root)
    except (OSError, ValueError) as exc:
        return [str(exc)], [], {}

    rel_paths = [rel for rel, _ in files]
    if len(files) > MAX_SKILL_ENTRIES:
        errors.append(f"Skill directory has {len(files)} files (limit: {MAX_SKILL_ENTRIES})")

    try:
        with open(skill_md_path, "rb") as f:
            raw_bytes = f.read()
    except OSError as exc:
        return [f"Cannot read {skill_md_path}: {exc}"], [], {}

    if len(raw_bytes) > MAX_SKILL_MD_BYTES:
        errors.append(f"SKILL.md exceeds {MAX_SKILL_MD_BYTES} bytes")

    try:
        content = raw_bytes.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError as exc:
        return [f"SKILL.md must be UTF-8 encoded: {exc}"], [], {}

    if not content.strip():
        errors.append("SKILL.md is empty")
        return errors, warnings, {}

    try:
        fm, body = parse_skill_md(content)
    except (yaml.YAMLError, ValueError) as exc:
        errors.append(f"Invalid SKILL.md frontmatter: {exc}")
        return errors, warnings, {}

    errors.extend(validate_skill_frontmatter(fm))

    skill_name = str(fm.get("name") or "").strip()
    desc = str(fm.get("description") or "").strip()

    if expected_name and skill_name and skill_name != expected_name:
        errors.append(
            f"SKILL.md frontmatter name '{skill_name}' does not match wired skill name '{expected_name}'"
        )

    if not body.strip():
        errors.append("SKILL.md has an empty instruction body")
    else:
        body_lines = body.splitlines()
        if len(body_lines) > MAX_SKILL_BODY_LINES:
            warnings.append(
                f"SKILL.md body has {len(body_lines)} lines (>{MAX_SKILL_BODY_LINES}); "
                "move long details into references/*.md for progressive disclosure"
            )
        if _TODO_RE.search(body) or _TODO_RE.search(desc):
            warnings.append("SKILL.md still contains TODO/TBD/FIXME placeholders")

    if desc and len(desc) < MIN_DESCRIPTION_LENGTH:
        warnings.append(
            f"SKILL.md description is very short ({len(desc)} chars); include what it does and when to trigger it"
        )
    elif desc and not _TRIGGER_HINT_RE.search(desc):
        warnings.append(
            "SKILL.md description lacks explicit trigger phrasing (e.g. 'Use when the user asks to ...')"
        )

    rel_set = set(rel_paths)
    refs = extract_skill_file_refs(body)
    for ref in refs:
        if ref not in rel_set:
            errors.append(f"SKILL.md references missing file '{ref}'")

    referenced_set = set(refs)
    for rel in rel_paths:
        if rel == SKILL_MD_NAME:
            continue
        if rel.startswith(("references/", "scripts/")) and rel not in referenced_set:
            warnings.append(f"Bundled file '{rel}' is not referenced in SKILL.md")
        if rel.endswith(".py"):
            abs_py = os.path.join(abs_root, rel.replace("/", os.sep))
            try:
                with open(abs_py, encoding="utf-8") as py_f:
                    src = py_f.read()
                ast.parse(src, filename=abs_py)
            except (OSError, UnicodeDecodeError, SyntaxError) as exc:
                errors.append(f"Invalid Python script '{rel}': {exc}")

    if available_tools is not None and body:
        for tool_ref in re.findall(r"@([a-zA-Z0-9_\-]+)", body):
            if tool_ref not in available_tools and tool_ref not in {"param", "example"}:
                # Only warn for tool-like mentions when parent agent declares tools.
                if available_tools:
                    warnings.append(
                        f"SKILL.md mentions '@{tool_ref}' which is not in the parent agent's configured tools"
                    )

    packed_manifest: dict[str, Any] = {}
    if not errors:
        try:
            _bytes, packed_manifest = pack_skill_dir(abs_root)
        except Exception as exc:
            errors.append(f"Failed to pack skill archive: {exc}")

    meta = {
        "name": skill_name,
        "display_name": str(fm.get("display_name") or "").strip(),
        "description": desc,
        "frontmatter": fm,
        "body": body,
        "files": rel_paths,
        "references": refs,
        "size": packed_manifest.get("size"),
        "hash": packed_manifest.get("hash"),
    }
    return errors, warnings, meta


__all__ = [
    "MAX_SKILL_ARCHIVE_BYTES",
    "MAX_SKILL_BODY_LINES",
    "MAX_SKILL_DESCRIPTION_LENGTH",
    "MAX_SKILL_ENTRIES",
    "MAX_SKILL_MD_BYTES",
    "MAX_SKILL_NAME_LENGTH",
    "SKILL_MD_NAME",
    "SKILL_NAME_RE",
    "extract_skill_file_refs",
    "pack_skill_dir",
    "parse_skill_md",
    "unpack_skill_zip",
    "validate_skill_directory",
    "validate_skill_frontmatter",
]
