#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
"""Carga segura e instalacion desde GitHub de Skills en ``skills/``.

Soporta:
  - ``skills/<nombre>.md`` (skill en un solo archivo, excepto ``README.md``).
  - ``skills/<nombre>/SKILL.md`` (carpeta con instrucciones y recursos anexos).
  - ``skills/<nombre>/skill.json`` (manifiesto local o descarga desde GitHub,
    incluyendo subcarpetas ``https://github.com/<owner>/<repo>/tree/<ref>/<subpath>``).

Igual que ``mod_loader.py``, ningun skill se entrega a las IAs sin aprobar antes
su huella SHA-256 en Windows (guardada localmente en ``skills/.approved.json``).
"""
from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from mod_loader import (
    _GH_OWNER_RE,
    _GH_REPO_RE,
    _IGNORED_DIR_NAMES,
    _IGNORED_FILE_NAMES,
    _approval_data,
    _clone_github_with_git,
    _download_github_zipball,
    _has_symlink_component,
    _inside,
    _is_valid_git_ref,
    _normalize_mod_id,
    _safe_local_dir,
    _safe_local_file,
    _save_approvals,
    _show_windows_error,
    find_external_tool,
    mod_digest,
)

ROOT = Path(__file__).resolve().parent
SKILLS_DIR = ROOT / "skills"
SKILL_APPROVAL_FILE = SKILLS_DIR / ".approved.json"
_SKILL_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_MAX_SINGLE_SKILL_BYTES = 2 * 1024 * 1024
_MAX_RESOURCE_READ_BYTES = 512 * 1024


@dataclass(frozen=True)
class SkillSpec:
    """Especificacion validada y aprobada de un skill disponible para las IAs."""

    skill_id: str
    name: str
    description: str
    entry_file: Path
    target_path: Path
    skill_root: Path | None
    resources: tuple[str, ...] = ()
    source: str = "folder"


@dataclass(frozen=True)
class GitHubSkillSpec:
    """Especificacion validada para descargar un skill desde GitHub."""

    skill_id: str
    owner: str
    repo: str
    ref: str | None
    subpath: str | None
    tree_segments: tuple[str, ...]
    entry_override: str | None
    description_override: str | None
    folder: Path
    repo_dir: Path

    @property
    def web_url(self) -> str:
        base = f"https://github.com/{self.owner}/{self.repo}"
        if self.tree_segments:
            return f"{base}/tree/{'/'.join(self.tree_segments)}"
        if self.ref and self.subpath:
            return f"{base}/tree/{self.ref}/{self.subpath}"
        if self.ref:
            return f"{base}/tree/{self.ref}"
        return base


def _clean_subpath(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip().replace("\\", "/").strip("/")
    if not cleaned:
        return None
    parts = [p for p in cleaned.split("/") if p]
    if not parts or any(p in (".", "..") or p.startswith("-") for p in parts):
        return None
    return "/".join(parts)


def parse_github_skill_url(
    raw: str,
    *,
    allow_shorthand: bool = True,
) -> tuple[str, str, tuple[str, ...]] | None:
    """Valida una URL HTTPS de GitHub (raiz o ``/tree/<ref>[/<subpath>]``) o ``owner/repo``."""
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or any(ch.isspace() for ch in text):
        return None

    tree_segments: tuple[str, ...] = ()
    if allow_shorthand and "://" not in text and not text.startswith(("/", "\\", "-")):
        parts = [p for p in text.split("/") if p]
        if len(parts) != 2:
            return None
        owner, repo = parts[0], parts[1]
    else:
        parsed = urllib.parse.urlparse(text)
        if parsed.scheme.casefold() != "https":
            return None
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            return None
        if (parsed.hostname or "").casefold() != "github.com":
            return None
        if parsed.port not in (None, 443):
            return None
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) == 2:
            owner, repo = parts[0], parts[1]
        elif len(parts) >= 4 and parts[2] in ("tree", "blob"):
            owner, repo = parts[0], parts[1]
            tail = parts[3:]
            # If user pasted a blob URL pointing directly at SKILL.md, keep its parent dir.
            if parts[2] == "blob" and tail and tail[-1].casefold().endswith(".md"):
                tail = tail[:-1]
            if not tail:
                return None
            if any(seg in (".", "..") or seg.startswith("-") for seg in tail):
                return None
            tree_segments = tuple(tail)
        else:
            return None

    if repo.casefold().endswith(".git"):
        repo = repo[:-4]
    if not _GH_OWNER_RE.fullmatch(owner):
        return None
    if not _GH_REPO_RE.fullmatch(repo) or repo in (".", ".."):
        return None
    if tree_segments and not _is_valid_git_ref(tree_segments[0]):
        return None
    return owner, repo, tree_segments


def parse_skill_markdown(text: str, default_name: str) -> tuple[str, str]:
    """Extrae ``(name, description)`` desde frontmatter YAML o encabezados Markdown."""
    name = default_name
    description = ""
    body = text.lstrip("\ufeff")
    lines = body.splitlines()

    if lines and lines[0].strip() == "---":
        end_idx: int | None = None
        for idx in range(1, min(len(lines), 120)):
            if lines[idx].strip() in ("---", "..."):
                end_idx = idx
                break
        if end_idx is not None:
            fm_lines = lines[1:end_idx]
            body_lines = lines[end_idx + 1 :]
            current_key: str | None = None
            folded_chunks: list[str] = []

            def _flush_folded() -> None:
                nonlocal current_key, name, description
                if current_key and folded_chunks:
                    joined = " ".join(c.strip() for c in folded_chunks if c.strip())
                    if current_key == "name" and joined:
                        name = joined
                    elif current_key == "description" and joined:
                        description = joined
                current_key = None
                folded_chunks.clear()

            for raw_line in fm_lines:
                if current_key is not None:
                    if raw_line.startswith((" ", "\t")):
                        folded_chunks.append(raw_line)
                        continue
                    _flush_folded()
                if ":" not in raw_line or raw_line.lstrip().startswith("#"):
                    continue
                k_raw, v_raw = raw_line.split(":", 1)
                key = k_raw.strip().casefold()
                val = v_raw.strip()
                if key in ("name", "title", "description"):
                    target_key = "name" if key in ("name", "title") else "description"
                    if val in ("|", ">", "|-", ">-", "|+", ">+"):
                        current_key = target_key
                        continue
                    unquoted = val.strip().strip("\"'").strip()
                    if unquoted:
                        if target_key == "name":
                            name = unquoted
                        else:
                            description = unquoted
            _flush_folded()
            lines = body_lines

    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            heading = stripped.lstrip("#").strip()
            if heading and name == default_name:
                name = heading
            continue
        if not description and not stripped.startswith(("```", "<!--", "---", "|", ">")):
            clean = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", stripped)
            description = clean[:220]
            break

    if not description:
        description = f"Skill '{name}'"
    return name[:80], description[:240]


def skill_digest(target: Path) -> str:
    """Calcula la huella SHA-256 de un skill (archivo ``.md`` suelto o carpeta)."""
    if target.is_symlink():
        raise ValueError(f"symlinks are not allowed in skills ({target.name})")
    if target.is_dir():
        return mod_digest(target)
    if not target.is_file():
        raise ValueError(f"skill path does not exist: {target}")
    size = target.stat().st_size
    if size > _MAX_SINGLE_SKILL_BYTES:
        raise ValueError(f"is larger than {_MAX_SINGLE_SKILL_BYTES // (1024 * 1024)} MiB")
    digest = hashlib.sha256()
    rel = target.name.encode("utf-8")
    digest.update(len(rel).to_bytes(4, "big"))
    digest.update(rel)
    digest.update(target.read_bytes())
    return digest.hexdigest()


def _collect_skill_resources(skill_root: Path, entry_file: Path) -> tuple[str, ...]:
    resources: list[str] = []
    entry_resolved = entry_file.resolve()
    for dirpath, dirnames, filenames in os.walk(skill_root, topdown=True, followlinks=False):
        cur = Path(dirpath)
        dirnames[:] = [
            d for d in sorted(dirnames, key=str.casefold)
            if d not in _IGNORED_DIR_NAMES and not (cur / d).is_symlink()
        ]
        for fname in sorted(filenames, key=str.casefold):
            if fname in _IGNORED_FILE_NAMES or fname == "skill.json":
                continue
            fpath = cur / fname
            if fpath.is_symlink() or not fpath.is_file():
                continue
            if fpath.resolve() == entry_resolved:
                continue
            resources.append(fpath.relative_to(skill_root).as_posix())
    resources.sort(key=str.casefold)
    return tuple(resources)


def format_skill_approval_prompt(
    skill_id: str,
    target_path: Path,
    digest: str,
    spec: SkillSpec | None = None,
    previous_digest: str | None = None,
    download_url: str | None = None,
) -> str:
    """Construye el texto de autorizacion en Windows para descargar o activar un skill."""
    if download_url:
        lines = [
            f"One Module Script quiere descargar el skill '{skill_id}' desde GitHub.",
            "",
            "Estado: Descarga pendiente desde GitHub",
            f"URL: {download_url}",
            f"Destino: {target_path}",
            f"Huella solicitud: {digest[:16]}…",
            "",
            "Tras descargar el repositorio, One Module Script pedira una segunda aprobacion "
            "con la huella SHA-256 del contenido del skill antes de exponerlo a las IAs.",
            "",
            "¿Aprobar la descarga desde GitHub?",
        ]
        return "\n".join(lines)

    state_line = (
        "Estado: Skill modificado desde la ultima aprobacion"
        if previous_digest
        else "Estado: Skill nuevo sin aprobacion previa"
    )
    origin_map = {
        "single-file": "archivo Markdown local (skills/*.md)",
        "folder": "carpeta local (SKILL.md)",
        "manifest": "manifiesto skill.json",
        "github": "repositorio de GitHub (skill.json)",
    }
    origin = origin_map.get(spec.source if spec else "", "carpeta skills/")
    lines = [
        f"One Module Script quiere habilitar el skill '{skill_id}' para las IAs.",
        "",
        state_line,
        f"Origen: {origin}",
        f"Ruta: {target_path}",
    ]
    if spec is not None:
        lines.append(f"Nombre: {spec.name}")
        lines.append(f"Descripcion: {spec.description}")
        lines.append(f"Entrada: {spec.entry_file}")
        if spec.resources:
            lines.append(f"Recursos anexos: {len(spec.resources)} archivo(s)")
    lines.extend([
        f"Huella: {digest[:16]}…",
        "",
        "Las IAs podran leer las instrucciones de este skill. Solo se aprobara esta "
        "version exacta; cualquier cambio volvera a pedir permiso.",
        "",
        "¿Aprobar esta version?",
    ])
    return "\n".join(lines)


def ask_skill_approval(
    skill_id: str,
    target_path: Path,
    digest: str,
    *,
    spec: SkillSpec | None = None,
    previous_digest: str | None = None,
    download_url: str | None = None,
) -> bool:
    """Pide permiso en Windows para activar o descargar un skill; por defecto niega."""
    mode = (
        os.environ.get("ZS_SKILL_APPROVAL_MODE", "").strip()
        or os.environ.get("ZS_MOD_APPROVAL_MODE", "").strip()
    ).casefold()
    if mode == "allow":
        return True
    if mode == "deny" or os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        ask = ctypes.WinDLL("user32", use_last_error=True).MessageBoxTimeoutW
        ask.argtypes = [
            wintypes.HWND,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.UINT,
            wintypes.WORD,
            wintypes.DWORD,
        ]
        ask.restype = ctypes.c_int
        text = format_skill_approval_prompt(
            skill_id,
            target_path,
            digest,
            spec=spec,
            previous_digest=previous_digest,
            download_url=download_url,
        )
        if download_url:
            title = "One Module Script - Descargar skill desde GitHub"
        elif previous_digest:
            title = "One Module Script - Reaprobar skill modificado"
        else:
            title = "One Module Script - Aprobar skill"
        flags = 0x4 | 0x30 | 0x100 | 0x40000 | 0x10000
        return ask(None, text, title, flags, 0, 60_000) == 6
    except Exception:
        return False


def show_skill_errors(
    errors: list[str],
    show_dialog: Callable[[str, str], bool] | None = None,
) -> bool:
    """Muestra un aviso agrupado si hay skills dañados (ignorando rechazos del usuario)."""
    if os.environ.get("ZS_SKILL_ERROR_DIALOG", "").strip().casefold() in {"0", "false", "no", "off"}:
        if show_dialog is None:
            return False
    damaged = [
        str(err)
        for err in errors
        if not str(err).endswith("not approved by the user")
        and not str(err).endswith("pending user approval")
    ]
    if not damaged:
        return False
    shown = damaged[:12]
    extra = len(damaged) - len(shown)
    detail = "\n".join(f"- {error}" for error in shown)
    if extra:
        detail += f"\n- ... y {extra} error(es) mas"
    text = (
        "One Module Script no cargo uno o mas skills porque estan dañados o mal configurados.\n\n"
        f"{detail}\n\n"
        "Los demas skills y herramientas siguen funcionando."
    )
    return (show_dialog or _show_windows_error)("One Module Script - Skill no cargado", text)


def _find_skill_entry_in_dir(
    search_dir: Path,
    *,
    root_boundary: Path,
    entry_override: str | None = None,
    preferred_stem: str = "",
) -> tuple[Path | None, str | None]:
    if entry_override:
        cand = _safe_local_file(search_dir, entry_override)
        if cand is None or not _inside(cand, root_boundary):
            return None, f"skill entry file is missing or outside the skill folder: {entry_override!r}"
        return cand, None

    # 1. Exact SKILL.md (case-insensitive)
    for item in sorted(search_dir.iterdir(), key=lambda p: p.name.casefold()):
        if item.is_file() and not item.is_symlink() and item.name.casefold() == "skill.md":
            resolved = item.resolve()
            if _inside(resolved, root_boundary):
                return resolved, None

    # 2. <folder_name>.md or single non-README .md file
    md_files = [
        item.resolve()
        for item in sorted(search_dir.iterdir(), key=lambda p: p.name.casefold())
        if item.is_file()
        and not item.is_symlink()
        and item.suffix.casefold() == ".md"
        and item.name.casefold() != "readme.md"
        and _inside(item.resolve(), root_boundary)
    ]
    if preferred_stem:
        for cand in md_files:
            if cand.stem.casefold() == preferred_stem.casefold():
                return cand, None
    if len(md_files) == 1:
        return md_files[0], None
    if len(md_files) > 1:
        names = ", ".join(p.name for p in md_files[:4])
        return None, f"multiple Markdown files found ({names}); rename the main one to SKILL.md or set 'entry' in skill.json"
    return None, "missing SKILL.md inside skill folder"


def _build_folder_skill_spec(
    skill_id: str,
    target_folder: Path,
    content_dir: Path,
    *,
    source: str,
    entry_override: str | None = None,
    description_override: str | None = None,
) -> tuple[SkillSpec | None, str | None]:
    entry, err = _find_skill_entry_in_dir(
        content_dir,
        root_boundary=target_folder,
        entry_override=entry_override,
        preferred_stem=skill_id,
    )
    if err or entry is None:
        return None, err or "missing SKILL.md"
    try:
        raw_text = entry.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return None, f"cannot read {entry.name}: {exc}"
    parsed_name, parsed_desc = parse_skill_markdown(raw_text, skill_id)
    desc = (description_override or "").strip() or parsed_desc
    resources = _collect_skill_resources(content_dir, entry)
    return SkillSpec(
        skill_id=skill_id,
        name=parsed_name,
        description=desc,
        entry_file=entry,
        target_path=target_folder,
        skill_root=content_dir,
        resources=resources,
        source=source,
    ), None


def _validate_skill_manifest(
    folder: Path,
    raw: Any,
) -> tuple[SkillSpec | GitHubSkillSpec | None, str | None]:
    if not isinstance(raw, dict):
        return None, "skill.json must be an object"
    raw_id = raw.get("id")
    if raw_id is not None:
        if not isinstance(raw_id, str) or not _SKILL_ID_RE.fullmatch(raw_id.strip()):
            return None, "'id' must match [a-z][a-z0-9_-]{0,63}"
        skill_id = raw_id.strip()
    else:
        skill_id = _normalize_mod_id(folder.name)
        if skill_id is None:
            return None, "folder name must match [a-z][a-z0-9_-]{0,63}"

    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        return None, "'enabled' must be true or false"
    if not enabled:
        return None, None

    entry_override = raw.get("entry")
    if entry_override is not None and (not isinstance(entry_override, str) or not entry_override.strip()):
        return None, "'entry' must be a non-empty relative path"
    entry_str = entry_override.strip() if isinstance(entry_override, str) else None

    desc_override = raw.get("description")
    if desc_override is not None and not isinstance(desc_override, str):
        return None, "'description' must be a string"

    gh_raw = raw.get("github")
    if gh_raw is None:
        gh_raw = raw.get("repo")
    allow_short = gh_raw is not None
    if gh_raw is None and isinstance(raw.get("url"), str):
        if parse_github_skill_url(raw["url"], allow_shorthand=False) is not None:
            gh_raw = raw["url"]
        else:
            return None, "only GitHub repository URLs are supported in skill.json"

    if gh_raw is not None:
        if not isinstance(gh_raw, str):
            return None, "'github' must be a GitHub URL or owner/repo"
        parsed_gh = parse_github_skill_url(gh_raw, allow_shorthand=allow_short)
        if parsed_gh is None:
            return None, f"invalid GitHub skill URL: {gh_raw!r}"
        owner, repo, tree_segments = parsed_gh
        raw_ref = raw.get("ref")
        ref: str | None = None
        if raw_ref is not None:
            if not isinstance(raw_ref, str) or not _is_valid_git_ref(raw_ref.strip()):
                return None, f"invalid GitHub 'ref': {raw_ref!r}"
            ref = raw_ref.strip()
        raw_sub = raw.get("subpath")
        subpath: str | None = None
        if raw_sub is not None:
            if not isinstance(raw_sub, str):
                return None, "'subpath' must be a relative path string"
            subpath = _clean_subpath(raw_sub)
            if subpath is None:
                return None, f"invalid GitHub 'subpath': {raw_sub!r}"
        repo_dir = folder / "repo"
        if repo_dir.is_symlink():
            return None, "'repo' directory cannot be a symlink"
        return GitHubSkillSpec(
            skill_id=skill_id,
            owner=owner,
            repo=repo,
            ref=ref,
            subpath=subpath,
            tree_segments=tree_segments,
            entry_override=entry_str,
            description_override=desc_override,
            folder=folder,
            repo_dir=repo_dir,
        ), None

    return _build_folder_skill_spec(
        skill_id,
        folder,
        folder,
        source="manifest",
        entry_override=entry_str,
        description_override=desc_override,
    )


def _checkout_github_tree(
    owner: str,
    repo: str,
    *,
    ref: str | None,
    subpath: str | None,
    tree_segments: tuple[str, ...],
    checkout_dir: Path,
    prefer_git: bool = True,
) -> Path:
    """Descarga el repo y devuelve la carpeta efectiva del skill (raiz o subcarpeta)."""
    git_exe = find_external_tool("git") if prefer_git else None
    clone_url = f"https://github.com/{owner}/{repo}.git"

    candidates: list[tuple[str | None, str | None]] = []
    if ref is not None or subpath is not None or not tree_segments:
        eff_ref = ref or ("/".join(tree_segments) if tree_segments else None)
        candidates.append((eff_ref, subpath))
    else:
        # `/tree/<seg0>/<seg1>/...`: try seg0 as branch/tag and the rest as subpath first,
        # then fall back to full tree_segments as a branch with slashes.
        if len(tree_segments) >= 2:
            sub_candidate = _clean_subpath("/".join(tree_segments[1:]))
            if sub_candidate is not None:
                candidates.append((tree_segments[0], sub_candidate))
        full_ref = "/".join(tree_segments)
        if _is_valid_git_ref(full_ref):
            candidates.append((full_ref, None))

    last_err: Exception | None = None
    for cand_ref, cand_sub in candidates:
        if checkout_dir.exists():
            shutil.rmtree(checkout_dir, ignore_errors=True)
        try:
            if git_exe:
                _clone_github_with_git(clone_url, cand_ref, checkout_dir, git_exe)
            else:
                _download_github_zipball(owner, repo, cand_ref, checkout_dir)
        except Exception as exc:
            last_err = exc
            continue

        if cand_sub:
            sub_dir = _safe_local_dir(checkout_dir, cand_sub)
            if sub_dir is None:
                last_err = FileNotFoundError(f"subpath {cand_sub!r} not found in {owner}/{repo}")
                continue
            return sub_dir
        return checkout_dir

    raise RuntimeError(str(last_err or f"could not download {owner}/{repo} from GitHub"))


def _discover_collection_skill_dirs(checkout_root: Path) -> list[Path]:
    """Localiza carpetas con SKILL.md cuando un repo de GitHub agrupa varios skills."""
    found: list[Path] = []
    search_bases = [checkout_root]
    skills_sub = _safe_local_dir(checkout_root, "skills")
    if skills_sub is not None:
        search_bases.insert(0, skills_sub)

    seen: set[Path] = set()
    for base in search_bases:
        for child in sorted(base.iterdir(), key=lambda p: p.name.casefold()):
            if child.name.startswith(".") or child.name in _IGNORED_DIR_NAMES or child.is_symlink() or not child.is_dir():
                continue
            resolved_child = child.resolve()
            if resolved_child in seen or not _inside(resolved_child, checkout_root.resolve()):
                continue
            has_skill_md = any(
                f.is_file() and not f.is_symlink() and f.name.casefold() == "skill.md"
                for f in resolved_child.iterdir()
            )
            if has_skill_md:
                seen.add(resolved_child)
                found.append(resolved_child)
    return found


def _copy_clean_skill_tree(src_dir: Path, dst_dir: Path) -> None:
    src_root = src_dir.resolve()
    dst_dir.mkdir(parents=True, exist_ok=True)
    for dirpath, dirnames, filenames in os.walk(src_root, topdown=True, followlinks=False):
        cur = Path(dirpath)
        rel_dir = cur.relative_to(src_root)
        kept: list[str] = []
        for d in sorted(dirnames, key=str.casefold):
            sub = cur / d
            if sub.is_symlink():
                raise ValueError(f"symlinks are not allowed in a skill ({sub.relative_to(src_root).as_posix()})")
            if d in _IGNORED_DIR_NAMES:
                continue
            kept.append(d)
        dirnames[:] = kept

        target_cur = dst_dir / rel_dir if str(rel_dir) != "." else dst_dir
        target_cur.mkdir(parents=True, exist_ok=True)
        for fname in filenames:
            if fname in _IGNORED_FILE_NAMES:
                continue
            fpath = cur / fname
            if fpath.is_symlink():
                raise ValueError(f"symlinks are not allowed in a skill ({fpath.relative_to(src_root).as_posix()})")
            if fpath.is_file():
                shutil.copy2(fpath, target_cur / fname)


def install_github_skill(
    repo_url: str,
    *,
    skills_dir: Path = SKILLS_DIR,
    skill_id: str | None = None,
    select_skill: str | None = None,
    ref: str | None = None,
    subpath: str | None = None,
    target_dir: Path | None = None,
    overwrite: bool = False,
    prefer_git: bool = True,
) -> list[Path]:
    """Instala uno o varios skills desde un repositorio (o subcarpeta) de GitHub."""
    parsed = parse_github_skill_url(repo_url, allow_shorthand=True)
    if parsed is None:
        raise ValueError(f"invalid GitHub skill URL: {repo_url!r} (expected https://github.com/owner/repo)")
    owner, repo, tree_segments = parsed
    clean_ref = ref.strip() if isinstance(ref, str) and ref.strip() else None
    if clean_ref is not None and not _is_valid_git_ref(clean_ref):
        raise ValueError(f"invalid GitHub ref: {clean_ref!r}")
    clean_sub = _clean_subpath(subpath)
    if subpath is not None and clean_sub is None:
        raise ValueError(f"invalid GitHub subpath: {subpath!r}")

    skills_dir.mkdir(parents=True, exist_ok=True)
    stage_parent = Path(
        tempfile.mkdtemp(
            prefix=".zs-sk-",
            dir=str((target_dir.parent if target_dir is not None else skills_dir).resolve()),
        )
    )
    checkout_dir = stage_parent / "checkout"
    try:
        selected_root = _checkout_github_tree(
            owner,
            repo,
            ref=clean_ref,
            subpath=clean_sub,
            tree_segments=tree_segments,
            checkout_dir=checkout_dir,
            prefer_git=prefer_git,
        )

        # Case 1: Explicit target_dir (used by `skill.json` -> `skills/<id>/repo/`).
        if target_dir is not None:
            entry, _ = _find_skill_entry_in_dir(selected_root, root_boundary=checkout_dir)
            chosen_src = selected_root
            if entry is None:
                collection = _discover_collection_skill_dirs(selected_root)
                wanted = (select_skill or skill_id or "").strip().casefold()
                matches = [d for d in collection if d.name.casefold() == wanted] if wanted else collection
                if len(matches) == 1:
                    chosen_src = matches[0]
                elif len(collection) > 1:
                    names = ", ".join(d.name for d in collection[:8])
                    raise ValueError(
                        f"repository contains multiple skills ({names}); specify 'subpath' in skill.json"
                    )
                else:
                    raise ValueError("no SKILL.md found in the specified GitHub repository")
            prepared = stage_parent / "prepared_single"
            _copy_clean_skill_tree(chosen_src, prepared)
            dest = target_dir.resolve()
            if dest.exists():
                if not overwrite:
                    raise FileExistsError(f"destination already exists: {dest}")
                shutil.rmtree(dest)
            os.replace(prepared, dest)
            return [dest]

        # Case 2: Installing into `skills/<id>/` (single skill or multi-skill pack).
        root_entry, _ = _find_skill_entry_in_dir(selected_root, root_boundary=checkout_dir)
        sources_to_install: list[tuple[str, Path]] = []
        if root_entry is not None and not select_skill:
            default_raw_name = selected_root.name if selected_root != checkout_dir else repo
            derived = (skill_id or "").strip() or (_normalize_mod_id(default_raw_name) or "")
            if not _SKILL_ID_RE.fullmatch(derived):
                raise ValueError(f"invalid skill id {derived!r}; pass --name matching [a-z][a-z0-9_-]{{0,63}}")
            sources_to_install.append((derived, selected_root))
        else:
            collection = _discover_collection_skill_dirs(selected_root)
            if not collection:
                raise ValueError("no SKILL.md found in GitHub repository")
            if select_skill:
                wanted_low = select_skill.strip().casefold()
                picked = [d for d in collection if d.name.casefold() == wanted_low]
                if not picked:
                    available = ", ".join(d.name for d in collection[:10])
                    raise ValueError(f"skill {select_skill!r} not found in repo (available: {available})")
                collection = picked
            if skill_id and len(collection) != 1:
                raise ValueError("--name can only be used when installing a single skill (use --skill <name>)")
            for sdir in collection:
                sid = (skill_id or "").strip() if len(collection) == 1 and skill_id else (_normalize_mod_id(sdir.name) or "")
                if not _SKILL_ID_RE.fullmatch(sid):
                    continue
                sources_to_install.append((sid, sdir))

        if not sources_to_install:
            raise ValueError("no valid skill directories could be installed from repository")

        # Validate destinations before touching anything on disk.
        planned_moves: list[tuple[Path, Path]] = []
        for idx, (sid, src_path) in enumerate(sources_to_install):
            dest = (skills_dir / sid).resolve()
            if not _inside(dest, skills_dir.resolve()):
                raise ValueError(f"destination escapes skills directory: {dest}")
            if dest.exists():
                if not overwrite:
                    raise FileExistsError(f"skill already exists: {dest} (use --overwrite to replace)")
                if dest.is_symlink() or not dest.is_dir():
                    raise ValueError(f"existing destination is not a regular directory: {dest}")
            staged = stage_parent / f"out_{idx}_{sid}"
            _copy_clean_skill_tree(src_path, staged)
            planned_moves.append((staged, dest))

        installed: list[Path] = []
        for staged, dest in planned_moves:
            if dest.exists() and overwrite:
                shutil.rmtree(dest)
            os.replace(staged, dest)
            installed.append(dest)
        return installed
    finally:
        if stage_parent.exists():
            shutil.rmtree(stage_parent, ignore_errors=True)


SkillApproval = Callable[..., bool]


def _invoke_skill_approval(
    approve: SkillApproval,
    skill_id: str,
    target_path: Path,
    digest: str,
    *,
    spec: SkillSpec | None = None,
    previous_digest: str | None = None,
    download_url: str | None = None,
) -> bool:
    if approve is ask_skill_approval:
        return ask_skill_approval(
            skill_id,
            target_path,
            digest,
            spec=spec,
            previous_digest=previous_digest,
            download_url=download_url,
        )
    try:
        sig = inspect.signature(approve)
        params = sig.parameters
        has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        kwargs: dict[str, Any] = {}
        if has_varkw or "spec" in params:
            kwargs["spec"] = spec
        if has_varkw or "previous_digest" in params:
            kwargs["previous_digest"] = previous_digest
        if has_varkw or "download_url" in params:
            kwargs["download_url"] = download_url
        if kwargs:
            return bool(approve(skill_id, target_path, digest, **kwargs))
    except (TypeError, ValueError):
        pass
    return bool(approve(skill_id, target_path, digest))


def discover_active_skills(
    skills_dir: Path = SKILLS_DIR,
    approval_path: Path | None = None,
    approve: SkillApproval = ask_skill_approval,
    *,
    prompt_unapproved: bool = True,
    only_skill_id: str | None = None,
) -> tuple[dict[str, SkillSpec], list[str]]:
    """Devuelve los skills activos y aprobados junto con la lista de motivos omitidos."""
    if not skills_dir.is_dir():
        return {}, []
    approval_path = approval_path or skills_dir / ".approved.json"
    approvals = _approval_data(approval_path)
    changed = False
    specs: dict[str, SkillSpec] = {}
    errors: list[str] = []
    wanted = only_skill_id.strip().casefold() if isinstance(only_skill_id, str) and only_skill_id.strip() else None

    for item in sorted(skills_dir.iterdir(), key=lambda p: p.name.casefold()):
        if item.name.startswith("."):
            continue
        if item.name.casefold() == "readme.md" and not item.is_symlink():
            continue

        if item.is_symlink():
            errors.append(f"{item.name}: symlinks are not allowed in skills")
            continue

        spec: SkillSpec | GitHubSkillSpec | None = None
        problem: str | None = None

        if item.is_file():
            if item.suffix.casefold() != ".md":
                continue
            sid = _normalize_mod_id(item.stem)
            if sid is None:
                errors.append(f"{item.name}: file name must match [a-z][a-z0-9_-]{{0,63}}.md")
                continue
            if wanted and sid.casefold() != wanted:
                continue
            try:
                raw_text = item.read_text(encoding="utf-8", errors="replace")
                sname, sdesc = parse_skill_markdown(raw_text, sid)
                spec = SkillSpec(
                    skill_id=sid,
                    name=sname,
                    description=sdesc,
                    entry_file=item.resolve(),
                    target_path=item.resolve(),
                    skill_root=None,
                    resources=(),
                    source="single-file",
                )
            except OSError as exc:
                problem = f"cannot read Markdown skill ({exc})"
        elif item.is_dir():
            manifest_path = item / "skill.json"
            if manifest_path.is_symlink():
                errors.append(f"{item.name}: skill.json cannot be a symlink")
                continue
            if manifest_path.is_file():
                try:
                    raw_json = json.loads(manifest_path.read_text(encoding="utf-8"))
                except (OSError, ValueError) as exc:
                    errors.append(f"{item.name}: invalid skill.json ({exc})")
                    continue
                spec, problem = _validate_skill_manifest(item, raw_json)
            else:
                sid = _normalize_mod_id(item.name)
                if sid is None:
                    problem = "folder name must match [a-z][a-z0-9_-]{0,63}"
                else:
                    if wanted and sid.casefold() != wanted:
                        continue
                    spec, problem = _build_folder_skill_spec(sid, item, item, source="folder")
        else:
            continue

        if problem:
            errors.append(f"{item.name}: {problem}")
            continue
        if spec is None:
            continue
        if wanted and spec.skill_id.casefold() != wanted:
            continue

        if isinstance(spec, GitHubSkillSpec):
            gh = spec
            if not gh.repo_dir.exists():
                if not prompt_unapproved:
                    errors.append(f"{item.name}: pending user approval")
                    continue
                req_digest = hashlib.sha256(
                    f"{gh.web_url}@{gh.ref or ''}#{gh.subpath or ''}".encode("utf-8")
                ).hexdigest()
                if not _invoke_skill_approval(
                    approve,
                    gh.skill_id,
                    gh.repo_dir,
                    req_digest,
                    download_url=gh.web_url,
                ):
                    errors.append(f"{item.name}: not approved by the user")
                    continue
                try:
                    install_github_skill(
                        gh.web_url,
                        skills_dir=skills_dir,
                        skill_id=gh.skill_id,
                        ref=gh.ref,
                        subpath=gh.subpath,
                        target_dir=gh.repo_dir,
                    )
                except Exception as exc:
                    errors.append(f"{item.name}: GitHub download failed ({exc})")
                    continue
            if not gh.repo_dir.is_dir() or gh.repo_dir.is_symlink():
                errors.append(f"{item.name}: downloaded GitHub skill directory is invalid")
                continue
            built_spec, build_err = _build_folder_skill_spec(
                gh.skill_id,
                gh.folder,
                gh.repo_dir,
                source="github",
                entry_override=gh.entry_override,
                description_override=gh.description_override,
            )
            if build_err or built_spec is None:
                errors.append(f"{item.name}: {build_err or 'invalid GitHub skill contents'}")
                continue
            spec = built_spec

        if spec.skill_id in specs:
            errors.append(f"{item.name}: duplicate skill id '{spec.skill_id}'")
            continue

        try:
            digest = skill_digest(spec.target_path)
        except ValueError as exc:
            errors.append(f"{item.name}: cannot fingerprint skill ({exc})")
            continue

        previous_digest = approvals.get(spec.skill_id)
        if previous_digest != digest:
            if not prompt_unapproved:
                errors.append(f"{item.name}: pending user approval")
                continue
            if not _invoke_skill_approval(
                approve,
                spec.skill_id,
                spec.target_path,
                digest,
                spec=spec,
                previous_digest=previous_digest,
            ):
                errors.append(f"{item.name}: not approved by the user")
                continue
            approvals[spec.skill_id] = digest
            changed = True

        specs[spec.skill_id] = spec

    if changed:
        try:
            _save_approvals(approval_path, approvals)
        except OSError as exc:
            errors.append(f"could not save local skill approvals: {exc}")
            saved_now = _approval_data(approval_path)
            specs = {k: v for k, v in specs.items() if approvals.get(k) == saved_now.get(k)}

    return specs, errors


def classify_skill_resources(resources: tuple[str, ...]) -> dict[str, tuple[str, ...]]:
    """Clasifica archivos anexos segun la estructura estandar SKILL.md (scripts/, references/, assets/)."""
    buckets: dict[str, list[str]] = {
        "scripts": [],
        "references": [],
        "assets": [],
        "other": [],
    }
    for rel in resources:
        head = rel.split("/", 1)[0].casefold() if "/" in rel else ""
        if head in ("scripts", "references", "assets"):
            buckets[head].append(rel)
        else:
            buckets["other"].append(rel)
    return {k: tuple(v) for k, v in buckets.items()}


def read_skill_content(spec: SkillSpec, resource: str | None = None) -> str:
    """Lee el ``SKILL.md`` principal o un archivo anexo dentro de la carpeta aprobada del skill."""
    if resource is None or not str(resource).strip():
        size = spec.entry_file.stat().st_size
        if size > _MAX_SINGLE_SKILL_BYTES:
            raise ValueError(f"skill entry exceeds {_MAX_SINGLE_SKILL_BYTES} bytes")
        body = spec.entry_file.read_text(encoding="utf-8", errors="replace")
        header = [
            f"# Skill: {spec.name} ({spec.skill_id})",
            f"Description: {spec.description}",
            f"Entry: {spec.entry_file}",
        ]
        if spec.resources:
            grouped = classify_skill_resources(spec.resources)
            for section in ("scripts", "references", "assets"):
                items = grouped[section]
                if items:
                    header.append(f"{section}/ ({len(items)}): {', '.join(items[:20])}")
            shown = ", ".join(spec.resources[:40])
            more = f" (+{len(spec.resources) - 40} more)" if len(spec.resources) > 40 else ""
            header.append(f"Bundled resources (read via skill_read with resource=...): {shown}{more}")
        header.append("---")
        return "\n".join(header) + "\n" + body

    if spec.skill_root is None:
        raise ValueError(f"skill '{spec.skill_id}' is a single-file skill and has no bundled resources")
    clean_rel = str(resource).strip().replace("\\", "/")
    if _has_symlink_component(spec.skill_root / Path(clean_rel), spec.skill_root):
        raise ValueError(f"resource path is invalid or traverses a symlink: {resource!r}")
    target = _safe_local_file(spec.skill_root, clean_rel)
    if target is None or not _inside(target, spec.target_path.resolve()):
        raise ValueError(f"resource not found inside skill '{spec.skill_id}': {resource!r}")
    if target.suffix.casefold() in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}:
        rel_res = target.resolve().relative_to(spec.skill_root.resolve()).as_posix()
        return (
            f"# Skill Image Asset: {spec.skill_id}/{rel_res}\n"
            f"Path: {target}\n"
            "Use `pc_read_image` with the path above to inspect this image asset visually."
        )
    size = target.stat().st_size
    if size > _MAX_RESOURCE_READ_BYTES:
        raise ValueError(f"skill resource exceeds {_MAX_RESOURCE_READ_BYTES} bytes: {resource!r}")
    raw = target.read_bytes()
    if b"\x00" in raw[:4096]:
        raise ValueError(f"skill resource appears to be binary: {resource!r}")
    rel_res = target.resolve().relative_to(spec.skill_root.resolve()).as_posix()
    return (
        f"# Skill Resource: {spec.skill_id}/{rel_res}\n---\n"
        + raw.decode("utf-8", errors="replace")
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manage local and GitHub AI skills in skills/.")
    sub = parser.add_subparsers(dest="action", required=True)

    p_install = sub.add_parser("install", help="Install one or more skills from a GitHub URL into skills/.")
    p_install.add_argument(
        "url",
        help="GitHub repository or tree URL (e.g. https://github.com/owner/repo or .../tree/main/skills/my-skill).",
    )
    p_install.add_argument("--name", default=None, help="Target skill id when installing a single skill.")
    p_install.add_argument("--skill", default=None, help="Select one skill by folder name from a multi-skill repo.")
    p_install.add_argument("--ref", default=None, help="Branch, tag, or commit SHA.")
    p_install.add_argument("--subpath", default=None, help="Relative subfolder inside the GitHub repository.")
    p_install.add_argument("--skills-dir", default=str(SKILLS_DIR), help="Target skills directory.")
    p_install.add_argument("--zip", action="store_true", help="Download GitHub zipball instead of using git.")
    p_install.add_argument("--overwrite", action="store_true", help="Replace existing skill folder(s).")

    p_list = sub.add_parser("list", help="Inspect skills in skills/ without prompting.")
    p_list.add_argument("--skills-dir", default=str(SKILLS_DIR), help="Skills directory to inspect.")

    args = parser.parse_args(argv)
    if args.action == "install":
        try:
            installed = install_github_skill(
                args.url,
                skills_dir=Path(args.skills_dir),
                skill_id=args.name,
                select_skill=args.skill,
                ref=args.ref,
                subpath=args.subpath,
                overwrite=bool(args.overwrite),
                prefer_git=not bool(args.zip),
            )
            for path in installed:
                print(f"Installed skill: {path.name} -> {path}")
            print("Press 'Restart MCP' in the extension (or call skill_read) to approve and use it.")
            return 0
        except Exception as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1

    sdir = Path(args.skills_dir)
    if not sdir.is_dir():
        print(f"No skills directory at: {sdir}")
        return 0
    approved, notes = discover_active_skills(sdir, prompt_unapproved=False)
    for sid, sp in sorted(approved.items()):
        print(f"- {sid} [approved, {sp.source}]: {sp.description}")
    for note in notes:
        print(f"- {note}")
    if not approved and not notes:
        print("(no skills installed in skills/)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
