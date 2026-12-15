#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
"""Carga segura de servidores MCP instalados en ``mods/<nombre>/``.

Un mod activo solo se entrega al bridge tras validar su manifiesto, comprobar
su codigo Python cuando corresponda y aprobar la huella completa de su carpeta
en una ventana de Windows. La aprobacion es local y se invalida con cualquier
cambio en el mod; nunca viaja en Git.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


ROOT = Path(__file__).resolve().parent
MODS_DIR = ROOT / "mods"
APPROVAL_FILE = MODS_DIR / ".approved.json"
_MOD_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_MAX_MOD_FILES = 500
_MAX_MOD_BYTES = 10 * 1024 * 1024


@dataclass(frozen=True)
class ModSpec:
    """Especificacion validada de un servidor MCP instalado como mod."""

    mod_id: str
    command: str
    args: list[str]
    env: dict[str, str]
    folder: Path


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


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
    """Hash de todos los archivos del mod para invalidar una aprobacion al cambiarlo."""
    files: list[Path] = []
    total = 0
    for path in sorted(folder.rglob("*"), key=lambda p: p.as_posix().casefold()):
        relative = path.relative_to(folder)
        if "__pycache__" in relative.parts or path.name == ".approved.json":
            continue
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


def ask_mod_approval(mod_id: str, folder: Path, digest: str) -> bool:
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
        text = (
            f"ZeroScript quiere cargar el mod '{mod_id}'.\n\n"
            f"Carpeta: {folder}\n"
            f"Huella: {digest[:16]}…\n\n"
            "El mod puede iniciar un servidor MCP local. Solo se cargara esta version; "
            "cualquier archivo modificado volvera a pedir permiso.\n\n"
            "¿Aprobar esta version?"
        )
        # Yes/No, aviso, No por defecto, siempre encima y en primer plano.
        flags = 0x4 | 0x30 | 0x100 | 0x40000 | 0x10000
        return ask(None, text, "ZeroScript - Aprobar mod", flags, 0, 60_000) == 6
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
        "ZeroScript no cargo uno o mas mods porque estan dañados o mal configurados.\n\n"
        f"{detail}\n\n"
        "Los demas mods y herramientas siguen funcionando. Corrige la carpeta del mod "
        "y pulsa Restart MCP para volver a escanearla."
    )
    return (show_dialog or _show_windows_error)("ZeroScript - Mod no cargado", text)


def _validate_mod(folder: Path, raw: Any) -> tuple[ModSpec | None, str | None]:
    mod_id = folder.name
    if not _MOD_ID_RE.fullmatch(mod_id):
        return None, "folder name must match [a-z][a-z0-9_-]{0,63}"
    if not isinstance(raw, dict):
        return None, "mod.json must be an object"
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        return None, "'enabled' must be true or false"
    if not enabled:
        return None, None
    command = raw.get("command")
    if not isinstance(command, str) or not command.strip():
        if isinstance(raw.get("url"), str):
            return None, "URL mods are not supported yet; use a command mod"
        return None, "active mods need a non-empty 'command'"
    command = command.strip()
    args = raw.get("args", [])
    env = raw.get("env", {})
    if not isinstance(args, list) or not all(isinstance(item, str) for item in args):
        return None, "'args' must be an array of strings"
    if not isinstance(env, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                            for k, v in env.items()):
        return None, "'env' must be an object of string values"

    # A path in a manifest is always relative to *its own* mod folder. A bare
    # executable (for example npx) remains a PATH command and is still covered
    # by the folder approval.
    is_path = any(sep in command for sep in ("/", "\\")) or Path(command).suffix.casefold() == ".py"
    if is_path:
        candidate = (folder / command).resolve()
        if not _inside(candidate, folder) or not candidate.is_file() or candidate.is_symlink():
            return None, f"command file is missing or outside the mod: {command!r}"
        if candidate.suffix.casefold() == ".py":
            try:
                compile(candidate.read_bytes(), str(candidate), "exec")
            except (OSError, SyntaxError) as exc:
                return None, f"Python command does not compile: {exc}"
        command = str(candidate)
    return ModSpec(mod_id, command, list(args), dict(env), folder), None


Approval = Callable[[str, Path, str], bool]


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
        if not manifest_path.is_file():
            errors.append(f"{folder.name}: missing mod.json")
            continue
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            errors.append(f"{folder.name}: invalid mod.json ({exc})")
            continue
        spec, problem = _validate_mod(folder, raw)
        if problem:
            errors.append(f"{folder.name}: {problem}")
            continue
        if spec is None:  # disabled is deliberately quiet
            continue
        try:
            digest = mod_digest(folder)
        except ValueError as exc:
            errors.append(f"{folder.name}: cannot fingerprint mod ({exc})")
            continue
        if approvals.get(spec.mod_id) != digest:
            if not approve(spec.mod_id, folder, digest):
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
