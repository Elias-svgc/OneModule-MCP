#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
"""Carga segura de servidores MCP instalados en ``mods/<nombre>/``.

Un mod activo solo se entrega al bridge tras validar su manifiesto (o
autodetectar su punto de entrada MCP), comprobar su codigo Python cuando
corresponda y aprobar la huella completa de su carpeta en una ventana de
Windows. La aprobacion es local y se invalida con cualquier cambio en el mod;
nunca viaja en Git.
"""
from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


ROOT = Path(__file__).resolve().parent
MODS_DIR = ROOT / "mods"
APPROVAL_FILE = MODS_DIR / ".approved.json"
_MOD_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_MAX_MOD_FILES = 4000
_MAX_MOD_BYTES = 50 * 1024 * 1024
_IGNORED_DIR_NAMES = {
    "__pycache__",
    ".git",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".tox",
    ".uv-cache",
    "node_modules",
    ".venv",
    "venv",
    "env",
    "Library",
    "Temp",
    "Obj",
    "Logs",
}
_IGNORED_FILE_NAMES = {".approved.json", ".DS_Store", "Thumbs.db"}
_AUTO_PY_NAMES = (
    "server.py",
    "mcp_server.py",
    "main.py",
    "app.py",
    "src/server.py",
    "src/mcp_server.py",
    "src/main.py",
    "Server/src/main.py",
    "Server/main.py",
    "Server/server.py",
    "server/src/main.py",
    "server/main.py",
    "server/server.py",
)
_AUTO_JS_NAMES = (
    "dist/index.js",
    "build/index.js",
    "dist/server.js",
    "build/server.js",
    "index.js",
    "server.js",
    "mcp.js",
    "index.mjs",
    "server.mjs",
)
_AUTO_BAT_NAMES = ("server.bat", "server.cmd", "start.bat", "run.bat")
_SKIP_SINGLE_PY = {"__init__.py", "setup.py", "install.py", "conftest.py"}
_SKIP_SINGLE_EXE_PREFIXES = ("unins", "uninstall", "setup", "install")
_BRANCH_SUFFIX_RE = re.compile(r"-(?:main|master|dev|develop|beta|latest|release)$")
_GH_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_GH_REPO_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_GH_REF_RE = re.compile(r"^[A-Za-z0-9._/\-]{1,128}$")
_GH_ALLOWED_HOSTS = {"github.com", "api.github.com", "codeload.github.com"}
_MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024
_MAX_ZIP_FILES = 16000
_MAX_ZIP_BYTES = 150 * 1024 * 1024


@dataclass(frozen=True)
class GitHubModSpec:
    """Especificacion validada para descargar un mod desde un repositorio de GitHub."""

    mod_id: str
    owner: str
    repo: str
    ref: str | None
    args: list[str]
    env: dict[str, str]
    folder: Path
    repo_dir: Path

    @property
    def web_url(self) -> str:
        return f"https://github.com/{self.owner}/{self.repo}"

    @property
    def clone_url(self) -> str:
        return f"https://github.com/{self.owner}/{self.repo}.git"


@dataclass(frozen=True)
class ModSpec:
    """Especificacion validada de un servidor MCP instalado como mod."""

    mod_id: str
    command: str
    args: list[str]
    env: dict[str, str]
    folder: Path
    cwd: Path | None = None
    source: str = "manifest"
    bootstrap: tuple[tuple[str, ...], ...] = ()
    bootstrap_cwd: Path | None = None


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def _has_symlink_component(raw_path: Path, root: Path) -> bool:
    """Detecta enlaces simbolicos en el destino o en cualquier carpeta intermedia."""
    try:
        rel = raw_path.relative_to(root)
    except ValueError:
        return True
    current = root
    for part in rel.parts:
        current = current / part
        if current.is_symlink():
            return True
    return False


def _safe_local_file(folder: Path, rel_path: str) -> Path | None:
    raw_target = Path(rel_path)
    if raw_target.is_absolute() or any(part == ".." for part in raw_target.parts):
        return None
    joined = folder / raw_target
    if _has_symlink_component(joined, folder):
        return None
    candidate = joined.resolve()
    if not _inside(candidate, folder) or not candidate.is_file() or candidate.is_symlink():
        return None
    return candidate


def _safe_planned_local_file(base_dir: Path, rel_path: str, mod_root: Path) -> Path | None:
    """Valida una ruta relativa de salida dentro del mod aunque aun no se haya compilado."""
    raw_target = Path(rel_path)
    if raw_target.is_absolute() or any(part == ".." for part in raw_target.parts):
        return None
    if mod_root.is_symlink() or base_dir.is_symlink():
        return None
    root_resolved = mod_root.resolve()
    base_resolved = base_dir.resolve()
    if _has_symlink_component(base_dir, mod_root) and _has_symlink_component(base_resolved, root_resolved):
        return None
    joined = base_resolved / raw_target
    try:
        rel_to_root = joined.relative_to(root_resolved)
    except ValueError:
        return None
    current = root_resolved
    for part in rel_to_root.parts:
        current = current / part
        if current.is_symlink():
            return None
    resolved = joined.resolve()
    if not _inside(resolved, root_resolved):
        return None
    return resolved


def _safe_local_dir(folder: Path, rel_path: str) -> Path | None:
    raw_target = Path(rel_path)
    if raw_target.is_absolute() or any(part == ".." for part in raw_target.parts):
        return None
    joined = folder / raw_target
    if _has_symlink_component(joined, folder):
        return None
    candidate = joined.resolve()
    if not _inside(candidate, folder) or not candidate.is_dir() or candidate.is_symlink():
        return None
    return candidate


def _normalize_mod_id(folder_name: str) -> str | None:
    if _MOD_ID_RE.fullmatch(folder_name):
        return folder_name
    slug = re.sub(r"[^a-z0-9_-]+", "-", folder_name.casefold()).strip("-_")
    if not slug:
        return None
    if not slug[0].isalpha():
        slug = f"mod-{slug}"
    slug = slug[:64].rstrip("-_")
    return slug if _MOD_ID_RE.fullmatch(slug) else None


def _repo_base_slug(folder_name: str) -> str:
    norm = _normalize_mod_id(folder_name) or folder_name.casefold()
    return _BRANCH_SUFFIX_RE.sub("", norm)


def _check_python_compiles(candidate: Path) -> str | None:
    try:
        compile(candidate.read_bytes(), str(candidate), "exec")
    except (OSError, SyntaxError) as exc:
        return f"Python command does not compile: {exc}"
    return None


def find_external_tool(name: str) -> str | None:
    """Busca herramientas CLI (uv, uvx, npx, node, npm) en PATH y rutas de usuario en Windows."""
    found = shutil.which(name)
    if found:
        return found
    if os.name != "nt":
        return None
    stem = name[:-4] if name.casefold().endswith(".exe") else name
    exe_name = f"{stem}.exe"
    candidates: list[Path] = []
    user_profile = os.environ.get("USERPROFILE", "")
    if user_profile:
        up = Path(user_profile)
        candidates.extend([
            up / ".local" / "bin" / exe_name,
            up / ".cargo" / "bin" / exe_name,
        ])
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        candidates.append(Path(appdata) / "Python" / "Scripts" / exe_name)
        py_roaming = Path(appdata) / "Python"
        if py_roaming.is_dir():
            candidates.extend(sorted(py_roaming.glob(f"Python*/Scripts/{exe_name}"), reverse=True))
    local_appdata = os.environ.get("LOCALAPPDATA", "")
    if local_appdata:
        py_local = Path(local_appdata) / "Programs" / "Python"
        if py_local.is_dir():
            candidates.extend(sorted(py_local.glob(f"Python*/Scripts/{exe_name}"), reverse=True))
    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def _python_has_venv_and_pip(py_cmd: list[str]) -> bool:
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        res = subprocess.run(
            [*py_cmd, "-c", "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('venv') and importlib.util.find_spec('pip') else 1)"],
            capture_output=True,
            timeout=6,
            creationflags=creationflags,
        )
        return res.returncode == 0
    except Exception:
        return False


def find_full_python() -> tuple[str, ...] | None:
    """Devuelve un comando Python con ``venv`` y ``pip`` disponibles (no el runtime embebido)."""
    override = os.environ.get("ZS_MOD_PYTHON", "").strip()
    if override:
        if _python_has_venv_and_pip([override]):
            return (override,)
    if _python_has_venv_and_pip([sys.executable]):
        return (sys.executable,)
    if os.name == "nt":
        local_appdata = os.environ.get("LOCALAPPDATA", "")
        if local_appdata:
            py_root = Path(local_appdata) / "Programs" / "Python"
            if py_root.is_dir():
                # Prefer stable Python 3.12 / 3.13 / 3.11 / 3.14 wheels before pre-releases.
                preferred = ("Python312", "Python313", "Python311", "Python314", "Python310")
                ordered_dirs: list[Path] = []
                for name in preferred:
                    cand = py_root / name
                    if cand.is_dir():
                        ordered_dirs.append(cand)
                for cand in sorted(py_root.glob("Python3*"), reverse=True):
                    if cand.is_dir() and cand not in ordered_dirs:
                        ordered_dirs.append(cand)
                for cand in ordered_dirs:
                    exe = cand / "python.exe"
                    if exe.is_file() and _python_has_venv_and_pip([str(exe)]):
                        return (str(exe),)
        py_launcher = shutil.which("py")
        if py_launcher:
            for ver in ("-3.12", "-3.13", "-3.11", "-3.14", "-3"):
                if _python_has_venv_and_pip([py_launcher, ver]):
                    return (py_launcher, ver)
            if _python_has_venv_and_pip([py_launcher]):
                return (py_launcher,)
    for name in ("python3", "python"):
        exe = shutil.which(name)
        if exe and Path(exe).resolve() != Path(sys.executable).resolve():
            if _python_has_venv_and_pip([exe]):
                return (exe,)
    return None


def _approval_data(path: Path) -> dict[str, str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        mods = data.get("mods") if isinstance(data, dict) else None
        if isinstance(mods, dict):
            return {str(k): str(v) for k, v in mods.items()}
    except (OSError, ValueError, TypeError):
        pass
    return {}


def _save_approvals(path: Path, approvals: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"version": 1, "mods": approvals}, indent=2, sort_keys=True) + "\n"
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                     prefix=".approved-", suffix=".tmp", delete=False) as tmp:
        tmp.write(payload)
        temp_path = Path(tmp.name)
    try:
        os.replace(temp_path, path)
    finally:
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass


def mod_digest(folder: Path) -> str:
    """Hash de todos los archivos del mod para invalidar una aprobacion al cambiarlo.

    Ignora directorios de dependencias/caches locales (``node_modules``, ``.venv``,
    ``Library``, ``Temp``...) sin atravesarlos, pero sigue hasheando todos los
    manifiestos, lockfiles, fuentes y artefactos compilados del mod.
    """
    files: list[Path] = []
    total = 0
    for dirpath, dirnames, filenames in os.walk(folder, topdown=True, followlinks=False):
        current_dir = Path(dirpath)
        kept_dirs: list[str] = []
        for dname in sorted(dirnames, key=str.casefold):
            sub = current_dir / dname
            rel_dir = sub.relative_to(folder)
            if sub.is_symlink():
                raise ValueError(f"symlinks are not allowed in a mod ({rel_dir.as_posix()})")
            if dname in _IGNORED_DIR_NAMES:
                continue
            kept_dirs.append(dname)
        dirnames[:] = kept_dirs

        for fname in filenames:
            if fname in _IGNORED_FILE_NAMES:
                continue
            path = current_dir / fname
            relative = path.relative_to(folder)
            if path.is_symlink():
                raise ValueError(f"symlinks are not allowed in a mod ({relative.as_posix()})")
            if not path.is_file():
                continue
            files.append(path)
            if len(files) > _MAX_MOD_FILES:
                raise ValueError(f"has more than {_MAX_MOD_FILES} files")
            try:
                total += path.stat().st_size
            except OSError as exc:
                raise ValueError(f"cannot stat {relative.as_posix()}: {exc}") from None
            if total > _MAX_MOD_BYTES:
                raise ValueError(f"is larger than {_MAX_MOD_BYTES // (1024 * 1024)} MiB")

    files.sort(key=lambda p: p.relative_to(folder).as_posix().casefold())
    digest = hashlib.sha256()
    for path in files:
        relative = path.relative_to(folder).as_posix().encode("utf-8")
        digest.update(len(relative).to_bytes(4, "big"))
        digest.update(relative)
        try:
            digest.update(path.read_bytes())
        except OSError as exc:
            raise ValueError(f"cannot read {path.relative_to(folder).as_posix()}: {exc}") from None
    return digest.hexdigest()


def refresh_mod_approval(mod_id: str, folder: Path, approval_path: Path = APPROVAL_FILE,
                         expected_previous_digest: str | None = None) -> str | None:
    """Actualiza la huella de un mod ya aprobado tras completar su bootstrap local."""
    approvals = _approval_data(approval_path)
    current_saved = approvals.get(mod_id)
    if not current_saved:
        return None
    if expected_previous_digest and current_saved != expected_previous_digest:
        return None
    new_digest = mod_digest(folder)
    if new_digest != current_saved:
        approvals[mod_id] = new_digest
        _save_approvals(approval_path, approvals)
    return new_digest


def parse_github_repo_url(raw: str, *, allow_shorthand: bool = True) -> tuple[str, str, str | None] | None:
    """Valida una URL HTTPS de repositorio GitHub (o ``owner/repo`` opcional)."""
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or any(ch.isspace() for ch in text):
        return None

    ref: str | None = None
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
        elif len(parts) >= 4 and parts[2] == "tree":
            owner, repo = parts[0], parts[1]
            ref = "/".join(parts[3:])
        else:
            return None

    if repo.casefold().endswith(".git"):
        repo = repo[:-4]
    if not _GH_OWNER_RE.fullmatch(owner):
        return None
    if not _GH_REPO_RE.fullmatch(repo) or repo in (".", ".."):
        return None
    if ref is not None and not _is_valid_git_ref(ref):
        return None
    return owner, repo, ref


def _is_valid_git_ref(ref: str) -> bool:
    if not ref or ref.startswith(("-", "/")) or ref.endswith("/") or ".." in ref or "//" in ref:
        return False
    return bool(_GH_REF_RE.fullmatch(ref))


class _SafeGitHubRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Solo permite redirecciones HTTPS hacia dominios oficiales de GitHub."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlparse(newurl)
        if parsed.scheme.casefold() != "https" or (parsed.hostname or "").casefold() not in _GH_ALLOWED_HOSTS:
            raise ValueError(f"blocked redirect to untrusted URL: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _clone_github_with_git(clone_url: str, ref: str | None, dest_dir: Path, git_exe: str) -> None:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    base_opts = [git_exe, "-c", "core.symlinks=false", "-c", "protocol.file.allow=never"]

    if ref is None:
        cmd = [*base_opts, "clone", "--depth", "1", "--", clone_url, str(dest_dir)]
        res = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=180,
            creationflags=creationflags,
        )
        if res.returncode != 0:
            raise RuntimeError(f"git clone failed: {(res.stderr or res.stdout).strip()[:400]}")
        return

    cmd_branch = [*base_opts, "clone", "--depth", "1", "--branch", ref, "--", clone_url, str(dest_dir)]
    res = subprocess.run(
        cmd_branch,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=180,
        creationflags=creationflags,
    )
    if res.returncode == 0:
        return

    # Fallback when `ref` is a commit SHA (git clone --branch only accepts branch/tag names).
    if dest_dir.exists():
        shutil.rmtree(dest_dir, ignore_errors=True)
    dest_dir.mkdir(parents=True, exist_ok=True)
    for step in (
        [*base_opts, "init"],
        [*base_opts, "remote", "add", "origin", "--", clone_url],
        [*base_opts, "fetch", "--depth", "1", "origin", ref],
        [*base_opts, "checkout", "--detach", "FETCH_HEAD"],
    ):
        step_res = subprocess.run(
            step,
            cwd=str(dest_dir),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=180,
            creationflags=creationflags,
        )
        if step_res.returncode != 0:
            raise RuntimeError(
                f"git failed fetching ref {ref!r}: {(step_res.stderr or step_res.stdout).strip()[:400]}"
            )


def _extract_github_zip_safely(zip_path: Path, dest_dir: Path) -> None:
    dest_resolved = dest_dir.resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    total_files = 0
    total_bytes = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        if not infos:
            raise ValueError("downloaded GitHub archive is empty")
        top_roots = {
            PurePosixPath_part
            for info in infos
            if (PurePosixPath_part := info.filename.replace("\\", "/").split("/", 1)[0])
        }
        strip_prefix = len(top_roots) == 1

        for info in infos:
            raw_name = info.filename.replace("\\", "/")
            if not raw_name or raw_name.startswith("/"):
                raise ValueError(f"unsafe absolute path in archive: {info.filename!r}")
            # Reject symlinks stored in ZIP archives.
            mode = (info.external_attr >> 16) & 0o170000
            if mode == stat.S_IFLNK:
                raise ValueError(f"symlinks are not allowed in GitHub archive: {info.filename!r}")
            parts = raw_name.split("/")
            if strip_prefix:
                parts = parts[1:]
            if not parts or all(not p for p in parts):
                continue
            if any(p in ("..", ".") for p in parts if p):
                raise ValueError(f"unsafe path traversal in archive: {info.filename!r}")
            rel_path = Path(*[p for p in parts if p])
            out_path = (dest_dir / rel_path).resolve()
            if not _inside(out_path, dest_resolved):
                raise ValueError(f"archive entry escapes destination: {info.filename!r}")
            if info.is_dir() or raw_name.endswith("/"):
                out_path.mkdir(parents=True, exist_ok=True)
                continue
            total_files += 1
            if total_files > _MAX_ZIP_FILES:
                raise ValueError(f"archive exceeds maximum file count ({_MAX_ZIP_FILES})")
            total_bytes += info.file_size
            if total_bytes > _MAX_ZIP_BYTES:
                raise ValueError(f"archive exceeds maximum extracted size ({_MAX_ZIP_BYTES // (1024 * 1024)} MiB)")
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, open(out_path, "wb") as dst:
                shutil.copyfileobj(src, dst)


def _download_github_zipball(owner: str, repo: str, ref: str | None, dest_dir: Path) -> None:
    suffix = f"/{urllib.parse.quote(ref, safe='/')}" if ref else ""
    url = f"https://api.github.com/repos/{owner}/{repo}/zipball{suffix}"
    opener = urllib.request.build_opener(_SafeGitHubRedirectHandler())
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "OneModuleScript-ModLoader/1.0",
            "Accept": "application/vnd.github+json",
        },
    )
    with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tmp_zip:
        zip_path = Path(tmp_zip.name)
        downloaded = 0
        try:
            with opener.open(req, timeout=60) as resp:
                final_parsed = urllib.parse.urlparse(resp.geturl())
                if (
                    final_parsed.scheme.casefold() != "https"
                    or (final_parsed.hostname or "").casefold() not in _GH_ALLOWED_HOSTS
                ):
                    raise ValueError(f"unexpected download host: {final_parsed.hostname!r}")
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    downloaded += len(chunk)
                    if downloaded > _MAX_DOWNLOAD_BYTES:
                        raise ValueError(
                            f"GitHub archive exceeds {_MAX_DOWNLOAD_BYTES // (1024 * 1024)} MiB limit"
                        )
                    tmp_zip.write(chunk)
        except Exception:
            tmp_zip.close()
            zip_path.unlink(missing_ok=True)
            raise
    try:
        _extract_github_zip_safely(zip_path, dest_dir)
    finally:
        zip_path.unlink(missing_ok=True)


def install_github_mod(
    repo_url: str,
    *,
    mods_dir: Path = MODS_DIR,
    mod_id: str | None = None,
    ref: str | None = None,
    target_dir: Path | None = None,
    overwrite: bool = False,
    prefer_git: bool = True,
) -> Path:
    """Clona o descarga de forma segura un repositorio GitHub dentro de ``mods/``."""
    parsed = parse_github_repo_url(repo_url, allow_shorthand=True)
    if parsed is None:
        raise ValueError(f"invalid GitHub repository URL: {repo_url!r} (expected https://github.com/owner/repo)")
    owner, repo, url_ref = parsed
    effective_ref = ref.strip() if isinstance(ref, str) and ref.strip() else url_ref
    if effective_ref is not None and not _is_valid_git_ref(effective_ref):
        raise ValueError(f"invalid GitHub ref: {effective_ref!r}")

    if target_dir is None:
        resolved_id = mod_id.strip() if mod_id else _normalize_mod_id(repo)
        if not resolved_id or not _MOD_ID_RE.fullmatch(resolved_id):
            raise ValueError(f"invalid mod id derived from {repo!r}; pass a valid name matching [a-z][a-z0-9_-]{{0,63}}")
        mods_dir.mkdir(parents=True, exist_ok=True)
        dest = (mods_dir / resolved_id).resolve()
        if not _inside(dest, mods_dir.resolve()):
            raise ValueError("destination escapes mods directory")
    else:
        dest = target_dir.resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)

    if dest.exists():
        if not overwrite:
            raise FileExistsError(f"destination already exists: {dest}")
        if dest.is_symlink() or not dest.is_dir():
            raise ValueError(f"existing destination is not a regular directory: {dest}")

    stage_parent = Path(tempfile.mkdtemp(prefix=".zs-gh-", dir=str(dest.parent)))
    stage_dir = stage_parent / "checkout"
    try:
        git_exe = find_external_tool("git") if prefer_git else None
        clone_url = f"https://github.com/{owner}/{repo}.git"
        if git_exe:
            _clone_github_with_git(clone_url, effective_ref, stage_dir, git_exe)
        else:
            _download_github_zipball(owner, repo, effective_ref, stage_dir)
        if not stage_dir.is_dir():
            raise RuntimeError("downloaded GitHub repository directory is missing")
        if dest.exists() and overwrite:
            backup_dir = stage_parent / "old"
            os.replace(dest, backup_dir)
            try:
                os.replace(stage_dir, dest)
            except Exception:
                os.replace(backup_dir, dest)
                raise
        else:
            os.replace(stage_dir, dest)
        return dest
    finally:
        if stage_parent.exists():
            shutil.rmtree(stage_parent, ignore_errors=True)


def _format_parts_preview(parts: list[str] | tuple[str, ...], limit: int = 180) -> str:
    try:
        rendered = subprocess.list2cmdline(list(parts))
    except Exception:
        rendered = " ".join(parts)
    if len(rendered) > limit:
        rendered = rendered[: limit - 3] + "..."
    return rendered


def _format_command_preview(spec: ModSpec | None) -> str:
    if spec is None:
        return "(no especificado)"
    return _format_parts_preview([spec.command, *spec.args])


def format_approval_prompt(mod_id: str, folder: Path, digest: str,
                           spec: ModSpec | None = None,
                           previous_digest: str | None = None) -> str:
    """Construye el texto de autorizacion en Windows con datos verificables del mod."""
    if previous_digest:
        state_line = "Estado: Mod modificado desde la ultima aprobacion"
    else:
        state_line = "Estado: Mod nuevo sin aprobacion previa"
    origin = "manifiesto mod.json"
    if spec is not None and spec.source == "autodetect":
        origin = "autodeteccion (sin mod.json)"
    elif spec is not None and spec.source == "github-download":
        origin = "descarga desde repositorio de GitHub (mod.json)"
    elif spec is not None and spec.source == "github":
        origin = "repositorio de GitHub (mod.json)"
    cwd_path = (spec.cwd if spec is not None and spec.cwd is not None else folder)
    if spec is not None and spec.source == "github-download":
        lines = [
            f"One Module Script quiere descargar el mod '{mod_id}' desde GitHub.",
            "",
            "Estado: Descarga pendiente desde GitHub",
            f"Origen: {origin}",
            f"Carpeta destino: {cwd_path}",
            f"Comando: {_format_command_preview(spec)}",
            f"Huella solicitud: {digest[:16]}…",
            "",
            "Tras descargar el repositorio, One Module Script detectara su servidor MCP "
            "y pedira una segunda aprobacion con la huella SHA-256 del codigo descargado.",
            "",
            "¿Aprobar la descarga desde GitHub?",
        ]
        return "\n".join(lines)
    lines = [
        f"One Module Script quiere cargar el mod '{mod_id}'.",
        "",
        state_line,
        f"Origen: {origin}",
        f"Carpeta: {folder}",
        f"Directorio de trabajo: {cwd_path}",
    ]
    if spec is not None:
        if spec.bootstrap:
            prep = " && ".join(_format_parts_preview(step, 80) for step in spec.bootstrap)
            lines.append(f"Preparacion inicial: {prep}")
        lines.append(f"Comando: {_format_command_preview(spec)}")
    lines.extend([
        f"Huella: {digest[:16]}…",
        "",
        "El mod puede iniciar un servidor MCP local. Solo se cargara esta version; "
        "cualquier archivo modificado volvera a pedir permiso.",
        "",
        "¿Aprobar esta version?",
    ])
    return "\n".join(lines)


def ask_mod_approval(mod_id: str, folder: Path, digest: str, *,
                     spec: ModSpec | None = None,
                     previous_digest: str | None = None) -> bool:
    """Pide permiso para cargar una version exacta de un mod; por defecto niega."""
    mode = os.environ.get("ZS_MOD_APPROVAL_MODE", "").strip().casefold()
    if mode == "allow":  # Solo para pruebas automatizadas controladas.
        return True
    if mode == "deny" or os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        ask = ctypes.WinDLL("user32", use_last_error=True).MessageBoxTimeoutW
        ask.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR,
                        wintypes.UINT, wintypes.WORD, wintypes.DWORD]
        ask.restype = ctypes.c_int
        text = format_approval_prompt(
            mod_id,
            folder,
            digest,
            spec=spec,
            previous_digest=previous_digest,
        )
        title = (
            "One Module Script - Reaprobar mod modificado"
            if previous_digest
            else "One Module Script - Aprobar mod"
        )
        # Yes/No, aviso, No por defecto, siempre encima y en primer plano.
        flags = 0x4 | 0x30 | 0x100 | 0x40000 | 0x10000
        return ask(None, text, title, flags, 0, 60_000) == 6
    except Exception:
        return False


def _damaged_mod_errors(errors: list[str]) -> list[str]:
    """Separa fallos del mod de una aprobacion que el usuario simplemente nego."""
    return [str(error) for error in errors if not str(error).endswith("not approved by the user")]


def _show_windows_error(title: str, text: str) -> bool:
    """Muestra un aviso informativo sin bloquear el arranque indefinidamente."""
    if os.name != "nt" or os.environ.get("ZS_MOD_ERROR_DIALOG", "").strip().casefold() in {
        "0", "false", "no", "off",
    }:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        message_box = ctypes.WinDLL("user32", use_last_error=True).MessageBoxTimeoutW
        message_box.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                wintypes.UINT, wintypes.WORD, wintypes.DWORD]
        message_box.restype = ctypes.c_int
        # OK | error icon | always on top | foreground. Si nadie responde en
        # un minuto, el bridge sigue funcionando con los mods sanos.
        flags = 0x0 | 0x10 | 0x40000 | 0x10000
        message_box(None, text, title, flags, 0, 60_000)
        return True
    except Exception:
        return False


def show_mod_errors(errors: list[str], show_dialog: Callable[[str, str], bool] | None = None) -> bool:
    """Avisa en Windows si un mod esta dañado, sin alertar por un rechazo normal.

    Todos los errores se agrupan en una sola ventana para que varios mods
    defectuosos no generen una cascada de dialogs durante un reinicio.
    """
    damaged = _damaged_mod_errors(errors)
    if not damaged:
        return False
    shown = damaged[:12]
    extra = len(damaged) - len(shown)
    detail = "\n".join(f"- {error}" for error in shown)
    if extra:
        detail += f"\n- ... y {extra} error(es) mas; revisa logs\\bridge_debug.log"
    text = (
        "One Module Script no cargo uno o mas mods porque estan dañados o mal configurados.\n\n"
        f"{detail}\n\n"
        "Los demas mods y herramientas siguen funcionando. Corrige la carpeta del mod "
        "y pulsa Restart MCP para volver a escanearla."
    )
    return (show_dialog or _show_windows_error)("One Module Script - Mod no cargado", text)


def _default_mod_env(mod_id: str, package_hint: str = "") -> dict[str, str]:
    """Variables de entorno auxiliares para motores conocidos cuando no estan fijadas."""
    env: dict[str, str] = {}
    hint = f"{mod_id} {package_hint}".casefold()
    if "godot" in hint and "GODOT_PATH" not in os.environ:
        zs_godot = os.environ.get("ZS_GODOT_EXE", "").strip()
        if zs_godot and Path(zs_godot).is_file():
            env["GODOT_PATH"] = zs_godot
    return env


def _unwrap_manifest_dict(raw: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None, str | None]:
    """Acepta tanto ``mod.json`` nativo como un bloque ``{"mcpServers": {"x": {...}}}``."""
    if "command" in raw or "url" in raw or "enabled" in raw:
        return raw, None, None
    mcp_servers = raw.get("mcpServers")
    if isinstance(mcp_servers, dict):
        if len(mcp_servers) != 1:
            return None, None, "mod.json 'mcpServers' must declare exactly one server"
        key, sub = next(iter(mcp_servers.items()))
        if not isinstance(sub, dict):
            return None, None, "mod.json server entry must be an object"
        merged = dict(sub)
        merged.setdefault("enabled", True)
        return merged, str(key), None
    return raw, None, None


def _validate_mod(folder: Path, raw: Any) -> tuple[ModSpec | GitHubModSpec | None, str | None]:
    if not isinstance(raw, dict):
        return None, "mod.json must be an object"
    data, inferred_id, unwrap_err = _unwrap_manifest_dict(raw)
    if unwrap_err or data is None:
        return None, unwrap_err or "mod.json must be an object"

    raw_id = data.get("id")
    if raw_id is not None:
        if not isinstance(raw_id, str) or not _MOD_ID_RE.fullmatch(raw_id.strip()):
            return None, "'id' must match [a-z][a-z0-9_-]{0,63}"
        mod_id = raw_id.strip()
    else:
        mod_id = _normalize_mod_id(folder.name) or (_normalize_mod_id(inferred_id) if inferred_id else None)
        if mod_id is None:
            return None, "folder name must match [a-z][a-z0-9_-]{0,63}"

    enabled = data.get("enabled", False)
    if not isinstance(enabled, bool):
        return None, "'enabled' must be true or false"
    if not enabled:
        return None, None

    args = data.get("args", [])
    env = data.get("env", {})
    if not isinstance(args, list) or not all(isinstance(item, str) for item in args):
        return None, "'args' must be an array of strings"
    if not isinstance(env, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                            for k, v in env.items()):
        return None, "'env' must be an object of string values"

    command = data.get("command")
    if not isinstance(command, str) or not command.strip():
        gh_raw = data.get("github")
        if gh_raw is None:
            gh_raw = data.get("repo")
        allow_short = gh_raw is not None
        if gh_raw is None and isinstance(data.get("url"), str):
            maybe_gh = parse_github_repo_url(data["url"], allow_shorthand=False)
            if maybe_gh is not None:
                gh_raw = data["url"]
            else:
                return None, "URL mods are not supported yet; use a command mod"
        if gh_raw is not None:
            if not isinstance(gh_raw, str):
                return None, "'github' must be a GitHub repository URL or owner/repo"
            parsed_gh = parse_github_repo_url(gh_raw, allow_shorthand=allow_short)
            if parsed_gh is None:
                return None, f"invalid GitHub repository URL: {gh_raw!r}"
            owner, repo, url_ref = parsed_gh
            raw_ref = data.get("ref")
            if raw_ref is not None:
                if not isinstance(raw_ref, str) or not _is_valid_git_ref(raw_ref.strip()):
                    return None, f"invalid GitHub 'ref': {raw_ref!r}"
                ref = raw_ref.strip()
            else:
                ref = url_ref
            repo_dir = folder / "repo"
            if repo_dir.is_symlink():
                return None, "'repo' directory cannot be a symlink"
            return GitHubModSpec(mod_id, owner, repo, ref, list(args), dict(env), folder, repo_dir), None
        return None, "active mods need a non-empty 'command'"
    command = command.strip()

    cwd_path = folder
    raw_cwd = data.get("cwd")
    if raw_cwd is not None:
        if not isinstance(raw_cwd, str) or not raw_cwd.strip():
            return None, "'cwd' must be a non-empty relative path"
        resolved_cwd = _safe_local_dir(folder, raw_cwd.strip())
        if resolved_cwd is None:
            return None, f"cwd directory is missing or outside the mod: {raw_cwd!r}"
        cwd_path = resolved_cwd

    # A path in a manifest is always relative to *its own* mod folder (or cwd if present).
    # A bare executable (for example npx, uvx or node) remains a PATH command unless a file
    # with that name exists directly inside the mod folder.
    has_sep = any(sep in command for sep in ("/", "\\"))
    is_py = Path(command).suffix.casefold() == ".py"
    local_probe = folder / command
    cwd_probe = cwd_path / command
    is_local_candidate = (
        has_sep
        or is_py
        or local_probe.exists()
        or local_probe.is_symlink()
        or (cwd_path != folder and (cwd_probe.exists() or cwd_probe.is_symlink()))
    )
    if is_local_candidate:
        candidate = _safe_local_file(folder, command)
        if candidate is None and cwd_path != folder:
            candidate = _safe_local_file(cwd_path, command)
            if candidate is not None and not _inside(candidate, folder):
                candidate = None
        if candidate is None:
            return None, f"command file is missing or outside the mod: {command!r}"
        if candidate.suffix.casefold() == ".py":
            compile_err = _check_python_compiles(candidate)
            if compile_err:
                return None, compile_err
        command = str(candidate)

    merged_env = _default_mod_env(mod_id, " ".join(args))
    merged_env.update(env)
    return ModSpec(mod_id, command, list(args), merged_env, folder, cwd=cwd_path, source="manifest"), None


def _detect_node_pm(root_dir: Path) -> str:
    if (root_dir / "pnpm-lock.yaml").is_file() and find_external_tool("pnpm"):
        return "pnpm"
    if (root_dir / "yarn.lock").is_file() and find_external_tool("yarn"):
        return "yarn"
    return "npm"


def _node_install_step(pm: str) -> tuple[str, ...]:
    if pm == "pnpm":
        return ("pnpm", "install", "--frozen-lockfile=false")
    if pm == "yarn":
        return ("yarn", "install")
    return ("npm", "install", "--no-audit", "--no-fund")


def _extract_pkg_entry_candidates(pkg_dir: Path, data: dict[str, Any], folder_name: str) -> list[str]:
    candidates: list[str] = []
    bin_field = data.get("bin")
    raw_pkg_name = str(data.get("name") or "").strip()
    unscoped_name = raw_pkg_name.split("/")[-1]
    if isinstance(bin_field, str) and bin_field.strip():
        candidates.append(bin_field.strip())
    elif isinstance(bin_field, dict):
        base_slug = _repo_base_slug(folder_name)
        preferred_keys = [folder_name, base_slug, pkg_dir.name, unscoped_name]
        for key in preferred_keys:
            val = bin_field.get(key)
            if isinstance(val, str) and val.strip() and val.strip() not in candidates:
                candidates.append(val.strip())
        for val in bin_field.values():
            if isinstance(val, str) and val.strip() and val.strip() not in candidates:
                candidates.append(val.strip())

    main_field = data.get("main")
    if isinstance(main_field, str) and main_field.strip() and main_field.strip() not in candidates:
        candidates.append(main_field.strip())
    return candidates


def _discover_workspace_packages(folder: Path, root_data: dict[str, Any]) -> list[tuple[Path, dict[str, Any]]]:
    patterns: list[str] = []
    ws_field = root_data.get("workspaces")
    if isinstance(ws_field, list):
        patterns.extend(str(item).strip() for item in ws_field if isinstance(item, str) and item.strip())
    elif isinstance(ws_field, dict) and isinstance(ws_field.get("packages"), list):
        patterns.extend(
            str(item).strip() for item in ws_field["packages"] if isinstance(item, str) and item.strip()
        )
    if not patterns and not root_data.get("bin") and not root_data.get("main"):
        if _safe_local_dir(folder, "packages") is not None:
            patterns.append("packages/*")

    found_dirs: list[Path] = []
    for pat in patterns:
        clean_pat = pat.strip().strip("/\\").replace("\\", "/")
        if not clean_pat or ".." in Path(clean_pat).parts:
            continue
        if clean_pat.endswith("/*"):
            parent_rel = clean_pat[:-2]
            parent_dir = _safe_local_dir(folder, parent_rel)
            if parent_dir is None:
                continue
            for child in sorted(parent_dir.iterdir(), key=lambda p: p.name.casefold()):
                if child.name.startswith(".") or child.name in _IGNORED_DIR_NAMES:
                    continue
                safe_child = _safe_local_dir(folder, child.resolve().relative_to(folder.resolve()).as_posix())
                if safe_child is not None and safe_child not in found_dirs:
                    found_dirs.append(safe_child)
        else:
            safe_child = _safe_local_dir(folder, clean_pat)
            if safe_child is not None and safe_child not in found_dirs:
                found_dirs.append(safe_child)

    results: list[tuple[Path, dict[str, Any]]] = []
    for pkg_dir in found_dirs:
        pkg_json = pkg_dir / "package.json"
        if pkg_json.is_symlink() or not pkg_json.is_file():
            continue
        try:
            sub_data = json.loads(pkg_json.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(sub_data, dict):
            results.append((pkg_dir, sub_data))
    return results


def _score_workspace_package(pkg_dir: Path, data: dict[str, Any], folder_name: str) -> int:
    base_slug = _repo_base_slug(folder_name)
    raw_name = str(data.get("name") or "").strip().casefold()
    unscoped = raw_name.split("/")[-1]
    dir_low = pkg_dir.name.casefold()
    score = 0
    if dir_low == base_slug or unscoped == base_slug:
        score += 100
    elif base_slug and (base_slug in dir_low or base_slug in unscoped):
        score += 40
    if not bool(data.get("private", False)):
        score += 50
    if "mcp" in unscoped or "mcp" in dir_low:
        score += 30
    if unscoped.endswith(("-inspector", "-plugin", "-client", "-core", "-shared")) or dir_low in {
        "core",
        "shared",
        "common",
        "plugin",
        "studio-plugin",
    }:
        score -= 45
    if data.get("bin"):
        score += 20
    return score


def _resolve_package_json_spec(mod_id: str, folder: Path) -> tuple[ModSpec | None, str | None]:
    pkg_path = folder / "package.json"
    if pkg_path.is_symlink():
        return None, "package.json cannot be a symlink"
    if not pkg_path.is_file():
        return None, None
    try:
        root_data = json.loads(pkg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"invalid package.json ({exc})"
    if not isinstance(root_data, dict):
        return None, "package.json must be an object"

    target_dir = folder
    target_data = root_data
    candidates = _extract_pkg_entry_candidates(folder, root_data, folder.name)

    if not candidates:
        workspaces = _discover_workspace_packages(folder, root_data)
        scored: list[tuple[int, Path, dict[str, Any], list[str]]] = []
        for ws_dir, ws_data in workspaces:
            ws_entries = _extract_pkg_entry_candidates(ws_dir, ws_data, folder.name)
            if ws_entries:
                scored.append((_score_workspace_package(ws_dir, ws_data, folder.name), ws_dir, ws_data, ws_entries))
        if scored:
            scored.sort(key=lambda item: (-item[0], item[1].name.casefold()))
            _, target_dir, target_data, candidates = scored[0]

    if not candidates:
        return None, None

    # First verify none of the declared candidates escape the mod folder or traverse symlinks.
    planned_candidates: list[Path] = []
    for rel in candidates:
        if (target_dir / rel).is_symlink() or any(part == ".." for part in Path(rel).parts):
            return None, f"package.json entry escapes the mod folder: {rel!r}"
        planned = _safe_planned_local_file(target_dir, rel, folder)
        if planned is None:
            return None, f"package.json entry escapes the mod folder: {rel!r}"
        planned_candidates.append(planned)

    pkg_name = str(target_data.get("name") or root_data.get("name") or "")
    extra_env = _default_mod_env(mod_id, pkg_name)
    has_deps = bool(
        (isinstance(target_data.get("dependencies"), dict) and target_data.get("dependencies"))
        or (isinstance(root_data.get("dependencies"), dict) and root_data.get("dependencies"))
    )
    has_node_modules = (target_dir / "node_modules").is_dir() or (folder / "node_modules").is_dir()

    for rel in candidates:
        resolved = _safe_local_file(target_dir, rel)
        if resolved is not None:
            spec, err = _spec_from_local_entry(mod_id, folder, resolved, cwd=target_dir, extra_env=extra_env)
            if err or spec is None:
                return spec, err
            if has_deps and not has_node_modules:
                pm = _detect_node_pm(folder)
                return ModSpec(
                    spec.mod_id,
                    spec.command,
                    spec.args,
                    spec.env,
                    spec.folder,
                    cwd=spec.cwd,
                    source=spec.source,
                    bootstrap=(_node_install_step(pm),),
                    bootstrap_cwd=folder,
                ), None
            return spec, None

    # Entry point declared in package.json (e.g. dist/index.js or build/index.js) does not exist yet.
    primary_planned = planned_candidates[0]
    root_scripts = root_data.get("scripts") if isinstance(root_data.get("scripts"), dict) else {}
    pkg_scripts = target_data.get("scripts") if isinstance(target_data.get("scripts"), dict) else {}
    if primary_planned.suffix.casefold() in {".js", ".mjs", ".cjs"} and (
        "build" in root_scripts or "build" in pkg_scripts
    ):
        pm = _detect_node_pm(folder)
        install_step = _node_install_step(pm)
        if "build" in root_scripts or target_dir == folder:
            build_step: tuple[str, ...] = (pm, "run", "build")
            boot_cwd = folder
        elif pm == "npm":
            build_step = ("npm", "--prefix", str(target_dir), "run", "build")
            boot_cwd = folder
        else:
            build_step = (pm, "--dir" if pm == "pnpm" else "--cwd", str(target_dir), "run", "build")
            boot_cwd = folder
        return ModSpec(
            mod_id,
            "node",
            [str(primary_planned)],
            extra_env,
            folder,
            cwd=target_dir,
            source="autodetect",
            bootstrap=(install_step, build_step),
            bootstrap_cwd=boot_cwd,
        ), None

    return None, f"package.json entry file is missing: {candidates[0]!r} (run 'npm install && npm run build' or add mod.json)"


def _find_local_venv(sub_dir: Path, mod_root: Path) -> Path | None:
    search_roots = [sub_dir] if sub_dir == mod_root else [sub_dir, mod_root]
    for base in search_roots:
        for vname in (".venv", "venv"):
            candidate = _safe_local_dir(base, vname)
            if candidate is not None and _inside(candidate, mod_root):
                return candidate
    return None


def _venv_python_path(venv_dir: Path) -> Path:
    return venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _venv_script_path(venv_dir: Path, script_name: str) -> Path | None:
    bin_dir = venv_dir / ("Scripts" if os.name == "nt" else "bin")
    names = [f"{script_name}.exe", f"{script_name}.cmd", script_name] if os.name == "nt" else [script_name]
    for name in names:
        cand = bin_dir / name
        if cand.is_file() and not cand.is_symlink():
            return cand
    return None


def _locate_pyproject_py_entry(sub_dir: Path, mod_root: Path, script_target: str | None) -> Path | None:
    candidates: list[str] = []
    if script_target:
        mod_part = script_target.split(":", 1)[0].strip()
        if mod_part:
            rel_mod = mod_part.replace(".", "/")
            candidates.extend([
                f"src/{rel_mod}.py",
                f"{rel_mod}.py",
                f"src/{rel_mod}/__main__.py",
                f"{rel_mod}/__main__.py",
            ])
    candidates.extend([
        "src/main.py",
        "main.py",
        "src/server.py",
        "server.py",
        "src/mcp_server.py",
        "mcp_server.py",
    ])
    for rel in dict.fromkeys(candidates):
        resolved = _safe_local_file(sub_dir, rel)
        if resolved is not None and _inside(resolved, mod_root):
            return resolved
    return None


def _needs_unity_stdio_arg(mod_id: str, pkg_name: str, script_name: str | None, py_entry: Path | None) -> bool:
    pkg_low = pkg_name.casefold()
    scr_low = (script_name or "").casefold()
    if pkg_low == "mcpforunityserver" or scr_low == "mcp-for-unity":
        return True
    if "unity" in mod_id.casefold() and py_entry is not None:
        try:
            head = py_entry.read_text(encoding="utf-8", errors="ignore")[:16_000]
            if "--transport" in head and ("mcp-for-unity" in head or "mcpforunity" in head.casefold()):
                return True
        except OSError:
            pass
    return False


def _resolve_pyproject_spec(mod_id: str, folder: Path) -> tuple[ModSpec | None, str | None]:
    sub_dirs: list[Path] = [folder]
    for sub_name in ("Server", "server", "backend"):
        sub = _safe_local_dir(folder, sub_name)
        if sub is not None and sub not in sub_dirs:
            sub_dirs.append(sub)

    toml_path: Path | None = None
    target_dir = folder
    for cand_dir in sub_dirs:
        cand_toml = cand_dir / "pyproject.toml"
        if cand_toml.is_symlink():
            return None, "pyproject.toml cannot be a symlink"
        if cand_toml.is_file():
            toml_path = cand_toml
            target_dir = cand_dir
            break
    if toml_path is None:
        return None, None

    try:
        raw_toml = tomllib.loads(toml_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"invalid pyproject.toml ({exc})"
    if not isinstance(raw_toml, dict):
        return None, None

    project = raw_toml.get("project") if isinstance(raw_toml.get("project"), dict) else {}
    poetry = (
        ((raw_toml.get("tool") or {}).get("poetry") or {})
        if isinstance(raw_toml.get("tool"), dict)
        else {}
    )
    if not isinstance(poetry, dict):
        poetry = {}

    pkg_name = str(project.get("name") or poetry.get("name") or "").strip()
    deps_raw = project.get("dependencies")
    has_deps = bool(isinstance(deps_raw, list) and len(deps_raw) > 0)
    if not has_deps and isinstance(poetry.get("dependencies"), dict):
        has_deps = any(k.casefold() != "python" for k in poetry["dependencies"])

    scripts_map: dict[str, str] = {}
    for src_map in (project.get("scripts"), poetry.get("scripts")):
        if isinstance(src_map, dict):
            for k, v in src_map.items():
                if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
                    scripts_map[k.strip()] = v.strip()

    script_name: str | None = None
    script_target: str | None = None
    if scripts_map:
        base_slug = _repo_base_slug(folder.name)
        preferred = [mod_id, base_slug, pkg_name, "mcp-for-unity"]
        for key in preferred:
            if key and key in scripts_map:
                script_name = key
                script_target = scripts_map[key]
                break
        if script_name is None:
            mcp_keys = [k for k in scripts_map if "mcp" in k.casefold()]
            if mcp_keys:
                script_name = mcp_keys[0]
                script_target = scripts_map[script_name]
            elif len(scripts_map) == 1:
                script_name, script_target = next(iter(scripts_map.items()))

    py_entry = _locate_pyproject_py_entry(target_dir, folder, script_target)
    if py_entry is not None:
        compile_err = _check_python_compiles(py_entry)
        if compile_err:
            return None, compile_err

    if script_name is None and py_entry is None:
        return None, None

    default_args = ["--transport", "stdio"] if _needs_unity_stdio_arg(mod_id, pkg_name, script_name, py_entry) else []
    extra_env = _default_mod_env(mod_id, pkg_name)
    src_dir = _safe_local_dir(target_dir, "src")
    py_env = dict(extra_env)
    if src_dir is not None:
        py_env["PYTHONPATH"] = str(src_dir)

    # 1. Existing virtualenv inside the subproject or mod root.
    venv_dir = _find_local_venv(target_dir, folder)
    if venv_dir is not None:
        if script_name:
            venv_script = _venv_script_path(venv_dir, script_name)
            if venv_script is not None:
                return ModSpec(mod_id, str(venv_script), default_args, extra_env, folder, cwd=target_dir, source="autodetect"), None
        venv_py = _venv_python_path(venv_dir)
        if venv_py.is_file() and not venv_py.is_symlink() and py_entry is not None:
            return ModSpec(mod_id, str(venv_py), [str(py_entry), *default_args], py_env, folder, cwd=target_dir, source="autodetect"), None

    # 2. Pure stdlib Python mod with no external dependencies.
    if not has_deps and py_entry is not None:
        return ModSpec(mod_id, str(py_entry), default_args, py_env, folder, cwd=target_dir, source="autodetect"), None

    # 3. External dependencies required: prefer `uv run`, else bootstrap a local `.venv` with a full Python.
    uv_exe = find_external_tool("uv")
    if uv_exe:
        run_target = script_name or (py_entry.resolve().relative_to(target_dir.resolve()).as_posix() if py_entry is not None else "")
        return ModSpec(
            mod_id,
            uv_exe,
            ["run", "--directory", str(target_dir), run_target, *default_args],
            extra_env,
            folder,
            cwd=target_dir,
            source="autodetect",
        ), None

    full_py = find_full_python()
    if full_py is not None:
        planned_venv = target_dir / ".venv"
        planned_venv_py = _venv_python_path(planned_venv)
        bootstrap: tuple[tuple[str, ...], ...] = (
            (*full_py, "-m", "venv", str(planned_venv)),
            (str(planned_venv_py), "-m", "pip", "install", "--disable-pip-version-check", "-e", str(target_dir)),
        )
        if script_name and os.name == "nt":
            planned_cmd = str(planned_venv / "Scripts" / f"{script_name}.exe")
            return ModSpec(
                mod_id,
                planned_cmd,
                default_args,
                extra_env,
                folder,
                cwd=target_dir,
                source="autodetect",
                bootstrap=bootstrap,
                bootstrap_cwd=target_dir,
            ), None
        if script_name and os.name != "nt":
            planned_cmd = str(planned_venv / "bin" / script_name)
            return ModSpec(
                mod_id,
                planned_cmd,
                default_args,
                extra_env,
                folder,
                cwd=target_dir,
                source="autodetect",
                bootstrap=bootstrap,
                bootstrap_cwd=target_dir,
            ), None
        if py_entry is not None:
            return ModSpec(
                mod_id,
                str(planned_venv_py),
                [str(py_entry), *default_args],
                py_env,
                folder,
                cwd=target_dir,
                source="autodetect",
                bootstrap=bootstrap,
                bootstrap_cwd=target_dir,
            ), None

    return None, (
        "Python mod requires external packages from pyproject.toml, "
        "but neither 'uv' nor a Python installation with venv/pip was found"
    )


def _spec_from_local_entry(
    mod_id: str,
    folder: Path,
    candidate: Path,
    *,
    cwd: Path | None = None,
    extra_env: dict[str, str] | None = None,
) -> tuple[ModSpec | None, str | None]:
    work_cwd = cwd or folder
    env = dict(extra_env if extra_env is not None else _default_mod_env(mod_id))
    suffix = candidate.suffix.casefold()
    if suffix == ".py":
        compile_err = _check_python_compiles(candidate)
        if compile_err:
            return None, compile_err
        return ModSpec(mod_id, str(candidate), [], env, folder, cwd=work_cwd, source="autodetect"), None
    if suffix in {".js", ".mjs", ".cjs"}:
        return ModSpec(mod_id, "node", [str(candidate)], env, folder, cwd=work_cwd, source="autodetect"), None
    if suffix in {".exe", ".bat", ".cmd"}:
        return ModSpec(mod_id, str(candidate), [], env, folder, cwd=work_cwd, source="autodetect"), None
    # Extensionless CLI scripts (common in npm package.json `bin` fields).
    try:
        first_line = candidate.read_text(encoding="utf-8", errors="replace").splitlines()[0]
    except (OSError, IndexError):
        first_line = ""
    if first_line.startswith("#!") and "python" in first_line.casefold():
        compile_err = _check_python_compiles(candidate)
        if compile_err:
            return None, compile_err
        return ModSpec(mod_id, str(candidate), [], env, folder, cwd=work_cwd, source="autodetect"), None
    return ModSpec(mod_id, "node", [str(candidate)], env, folder, cwd=work_cwd, source="autodetect"), None


def _autodetect_mod(
    folder: Path,
    *,
    mod_id_override: str | None = None,
    approval_folder: Path | None = None,
    name_hint: str | None = None,
) -> tuple[ModSpec | None, str | None]:
    """Detecta servidores MCP externos sin mod.json dentro de ``mods/<carpeta>/``."""
    mod_id = mod_id_override or _normalize_mod_id(folder.name)
    if mod_id is None:
        return None, "folder name must match [a-z][a-z0-9_-]{0,63}"
    root_folder = approval_folder or folder

    pkg_spec, pkg_err = _resolve_package_json_spec(mod_id, folder)
    if pkg_err:
        return None, pkg_err
    if pkg_spec is not None:
        if root_folder != folder:
            return ModSpec(
                pkg_spec.mod_id, pkg_spec.command, pkg_spec.args, pkg_spec.env,
                root_folder, cwd=pkg_spec.cwd, source=pkg_spec.source,
                bootstrap=pkg_spec.bootstrap, bootstrap_cwd=pkg_spec.bootstrap_cwd,
            ), None
        return pkg_spec, None

    pyproj_spec, pyproj_err = _resolve_pyproject_spec(mod_id, folder)
    if pyproj_err:
        return None, pyproj_err
    if pyproj_spec is not None:
        if root_folder != folder:
            return ModSpec(
                pyproj_spec.mod_id, pyproj_spec.command, pyproj_spec.args, pyproj_spec.env,
                root_folder, cwd=pyproj_spec.cwd, source=pyproj_spec.source,
                bootstrap=pyproj_spec.bootstrap, bootstrap_cwd=pyproj_spec.bootstrap_cwd,
            ), None
        return pyproj_spec, None

    def _rebind(pair: tuple[ModSpec | None, str | None]) -> tuple[ModSpec | None, str | None]:
        sp, er = pair
        if sp is None or root_folder == folder:
            return sp, er
        return ModSpec(
            sp.mod_id, sp.command, sp.args, sp.env, root_folder,
            cwd=sp.cwd, source=sp.source, bootstrap=sp.bootstrap, bootstrap_cwd=sp.bootstrap_cwd,
        ), er

    for rel in _AUTO_PY_NAMES:
        candidate = _safe_local_file(folder, rel)
        if candidate is not None:
            rel_parts = Path(rel).parts
            sub_cwd = folder / rel_parts[0] if len(rel_parts) > 1 and rel_parts[0].casefold() == "server" else folder
            return _rebind(_spec_from_local_entry(mod_id, folder, candidate, cwd=sub_cwd))

    py_candidates = [
        path for path in sorted(folder.iterdir(), key=lambda p: p.name.casefold())
        if path.is_file()
        and not path.is_symlink()
        and path.suffix.casefold() == ".py"
        and path.name.casefold() not in _SKIP_SINGLE_PY
        and not path.name.casefold().startswith("test_")
        and not path.name.casefold().endswith("_test.py")
    ]
    if len(py_candidates) == 1:
        return _rebind(_spec_from_local_entry(mod_id, folder, py_candidates[0].resolve()))

    for rel in _AUTO_JS_NAMES:
        candidate = _safe_local_file(folder, rel)
        if candidate is not None:
            return _rebind(_spec_from_local_entry(mod_id, folder, candidate))

    preferred_exes = ("server.exe", "mcp.exe", f"{name_hint or folder.name}.exe", f"{mod_id}.exe")
    for rel in preferred_exes:
        candidate = _safe_local_file(folder, rel)
        if candidate is not None:
            return _rebind(_spec_from_local_entry(mod_id, folder, candidate))
    exe_candidates = [
        path for path in sorted(folder.iterdir(), key=lambda p: p.name.casefold())
        if path.is_file()
        and not path.is_symlink()
        and path.suffix.casefold() == ".exe"
        and not path.name.casefold().startswith(_SKIP_SINGLE_EXE_PREFIXES)
    ]
    if len(exe_candidates) == 1:
        return _rebind(_spec_from_local_entry(mod_id, folder, exe_candidates[0].resolve()))

    for rel in _AUTO_BAT_NAMES:
        candidate = _safe_local_file(folder, rel)
        if candidate is not None:
            return _rebind(_spec_from_local_entry(mod_id, folder, candidate))

    if len(py_candidates) > 1:
        names = ", ".join(path.name for path in py_candidates[:4])
        return None, f"missing mod.json and multiple Python entry points found ({names}); add mod.json to select one"
    return None, "missing mod.json and no supported MCP entry point found"


Approval = Callable[..., bool]


def _invoke_approval(approve: Approval, spec: ModSpec, digest: str,
                     previous_digest: str | None) -> bool:
    """Llama al callback de aprobacion conservando compatibilidad con callbacks de 3 argumentos."""
    if approve is ask_mod_approval:
        return ask_mod_approval(
            spec.mod_id,
            spec.folder,
            digest,
            spec=spec,
            previous_digest=previous_digest,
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
        if kwargs:
            return bool(approve(spec.mod_id, spec.folder, digest, **kwargs))
    except (TypeError, ValueError):
        pass
    return bool(approve(spec.mod_id, spec.folder, digest))


def discover_active_mods(mods_dir: Path = MODS_DIR, approval_path: Path | None = None,
                         approve: Approval = ask_mod_approval) -> tuple[dict[str, ModSpec], list[str]]:
    """Return approved active mods and human-readable reasons for every skipped folder."""
    if not mods_dir.is_dir():
        return {}, []
    approval_path = approval_path or mods_dir / ".approved.json"
    approvals = _approval_data(approval_path)
    changed = False
    specs: dict[str, ModSpec] = {}
    errors: list[str] = []
    for folder in sorted(mods_dir.iterdir(), key=lambda p: p.name.casefold()):
        if folder.name.startswith("."):
            continue
        # ``mods/README.md`` and other ordinary files document the collection;
        # only directories are mod candidates. Symlinks are still reported
        # because treating one as a mod would let its code escape this tree.
        if not folder.is_dir() and not folder.is_symlink():
            continue
        if folder.is_symlink() or not folder.is_dir():
            errors.append(f"{folder.name}: not a regular mod directory")
            continue
        manifest_path = folder / "mod.json"
        if manifest_path.is_symlink():
            errors.append(f"{folder.name}: mod.json cannot be a symlink")
            continue
        if manifest_path.is_file():
            try:
                raw = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                errors.append(f"{folder.name}: invalid mod.json ({exc})")
                continue
            spec, problem = _validate_mod(folder, raw)
        else:
            spec, problem = _autodetect_mod(folder)
        if problem:
            errors.append(f"{folder.name}: {problem}")
            continue
        if spec is None:  # disabled is deliberately quiet
            continue
        if isinstance(spec, GitHubModSpec):
            gh = spec
            if not gh.repo_dir.exists():
                dl_args = ["clone", "--depth", "1"]
                if gh.ref:
                    dl_args.extend(["--branch", gh.ref])
                dl_args.extend([gh.web_url, str(gh.repo_dir)])
                dl_spec = ModSpec(
                    gh.mod_id,
                    "git",
                    dl_args,
                    {},
                    folder,
                    cwd=gh.repo_dir,
                    source="github-download",
                )
                req_digest = hashlib.sha256(f"{gh.web_url}@{gh.ref or ''}".encode("utf-8")).hexdigest()
                if not _invoke_approval(approve, dl_spec, req_digest, None):
                    errors.append(f"{folder.name}: not approved by the user")
                    continue
                try:
                    install_github_mod(
                        gh.web_url,
                        mods_dir=mods_dir,
                        mod_id=gh.mod_id,
                        ref=gh.ref,
                        target_dir=gh.repo_dir,
                    )
                except Exception as exc:
                    errors.append(f"{folder.name}: GitHub download failed ({exc})")
                    continue
            if not gh.repo_dir.is_dir() or gh.repo_dir.is_symlink():
                errors.append(f"{folder.name}: downloaded GitHub repo directory is invalid")
                continue
            detected, detect_err = _autodetect_mod(
                gh.repo_dir,
                mod_id_override=gh.mod_id,
                approval_folder=folder,
                name_hint=gh.repo,
            )
            if detect_err or detected is None:
                errors.append(f"{folder.name}: {detect_err or 'could not detect entry point in GitHub repo'}")
                continue
            merged_args = list(detected.args)
            for extra_arg in gh.args:
                if extra_arg not in merged_args:
                    merged_args.append(extra_arg)
            merged_env = dict(detected.env)
            merged_env.update(gh.env)
            spec = ModSpec(
                gh.mod_id,
                detected.command,
                merged_args,
                merged_env,
                folder,
                cwd=detected.cwd,
                source="github",
                bootstrap=detected.bootstrap,
                bootstrap_cwd=detected.bootstrap_cwd,
            )
        if spec.mod_id in specs:
            errors.append(f"{folder.name}: duplicate mod id '{spec.mod_id}'")
            continue
        try:
            digest = mod_digest(folder)
        except ValueError as exc:
            errors.append(f"{folder.name}: cannot fingerprint mod ({exc})")
            continue
        previous_digest = approvals.get(spec.mod_id)
        if previous_digest != digest:
            if not _invoke_approval(approve, spec, digest, previous_digest):
                errors.append(f"{folder.name}: not approved by the user")
                continue
            approvals[spec.mod_id] = digest
            changed = True
        specs[spec.mod_id] = spec
    if changed:
        try:
            _save_approvals(approval_path, approvals)
        except OSError as exc:
            errors.append(f"could not save local mod approvals: {exc}")
            # Closed by default: an approval that cannot persist is not trusted.
            specs = {key: value for key, value in specs.items()
                     if approvals.get(key) == _approval_data(approval_path).get(key)}
    return specs, errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manage local and GitHub MCP mods in mods/.")
    sub = parser.add_subparsers(dest="action", required=True)

    p_install = sub.add_parser("install", help="Clone or download a GitHub MCP repository into mods/.")
    p_install.add_argument("url", help="GitHub repository URL (https://github.com/owner/repo) or owner/repo.")
    p_install.add_argument("--name", default=None, help="Target mod folder name inside mods/.")
    p_install.add_argument("--ref", default=None, help="Branch, tag, or commit SHA.")
    p_install.add_argument("--mods-dir", default=str(MODS_DIR), help="Target mods directory.")
    p_install.add_argument("--zip", action="store_true", help="Download GitHub zipball instead of using git.")
    p_install.add_argument("--overwrite", action="store_true", help="Replace an existing mod folder.")

    p_list = sub.add_parser("list", help="Inspect folders inside mods/ without prompting.")
    p_list.add_argument("--mods-dir", default=str(MODS_DIR), help="Mods directory to inspect.")

    args = parser.parse_args(argv)
    if args.action == "install":
        try:
            dest = install_github_mod(
                args.url,
                mods_dir=Path(args.mods_dir),
                mod_id=args.name,
                ref=args.ref,
                overwrite=bool(args.overwrite),
                prefer_git=not bool(args.zip),
            )
            print(f"Installed GitHub mod at: {dest}")
            print("Press 'Restart MCP' in the extension (or restart start.bat) to detect and approve it.")
            return 0
        except Exception as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1

    mods_dir = Path(args.mods_dir)
    if not mods_dir.is_dir():
        print(f"No mods directory at: {mods_dir}")
        return 0
    for folder in sorted(mods_dir.iterdir(), key=lambda p: p.name.casefold()):
        if not folder.is_dir() or folder.name.startswith("."):
            continue
        manifest = folder / "mod.json"
        if manifest.is_file():
            try:
                raw = json.loads(manifest.read_text(encoding="utf-8"))
                spec, problem = _validate_mod(folder, raw)
            except (OSError, ValueError) as exc:
                print(f"- {folder.name}: invalid mod.json ({exc})")
                continue
        else:
            spec, problem = _autodetect_mod(folder)
        if problem:
            print(f"- {folder.name}: ERROR - {problem}")
        elif spec is None:
            print(f"- {folder.name}: disabled")
        elif isinstance(spec, GitHubModSpec):
            state = "downloaded" if spec.repo_dir.is_dir() else "pending download"
            print(f"- {folder.name}: github {spec.web_url} ({state})")
        else:
            print(f"- {folder.name}: {spec.source} -> {spec.command} {' '.join(spec.args)}".rstrip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
