#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
"""Gestor CLI para configurar los servidores MCP y plugins de Blender, Godot y Unity."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

ENGINES_DIR = Path(__file__).resolve().parent
ROOT_DIR = ENGINES_DIR.parent
CONFIG_PATH = ROOT_DIR / "config.json"

for _p in (ENGINES_DIR, ROOT_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import blender_mcp  # noqa: E402
import godot_mcp  # noqa: E402
import launch_studio_mcp  # noqa: E402
import unity_mcp  # noqa: E402

ENGINE_SPECS: dict[str, dict[str, Any]] = {
    "blender": {
        "command": "engines/blender_mcp.py",
        "args": [],
        "port": blender_mcp.DEFAULT_PORT,
        "find_exe": blender_mcp.find_blender_exe,
        "ping": lambda: blender_mcp.CLIENT.ping(timeout=1.0),
        "plugin_src": ENGINES_DIR / "plugins" / "blender_zeroscript_bridge.py",
    },
    "godot": {
        "command": "engines/godot_mcp.py",
        "args": [],
        "port": godot_mcp.DEFAULT_PORT,
        "find_exe": godot_mcp.find_godot_exe,
        "ping": lambda: godot_mcp.CLIENT.ping(timeout=1.0),
        "plugin_src": ENGINES_DIR / "plugins" / "godot_zeroscript_bridge",
    },
    "unity": {
        "command": "engines/unity_mcp.py",
        "args": [],
        "port": unity_mcp.DEFAULT_PORT,
        "find_exe": unity_mcp.find_unity_exe,
        "ping": lambda: unity_mcp.CLIENT.ping(timeout=1.0),
        "plugin_src": ENGINES_DIR / "plugins" / "unity_zeroscript_bridge" / "Editor" / "ZeroScriptBridge.cs",
    },
    "roblox": {
        "command": "launch_studio_mcp.py",
        "args": [],
        "port": 13469,
        "find_exe": lambda: str(launch_studio_mcp.find_studio_mcp()) if launch_studio_mcp.find_studio_mcp() else None,
        "ping": lambda: (False, "Gestionado por StudioMCP.exe (puerto 13469)"),
        "plugin_src": ROOT_DIR / "launch_studio_mcp.py",
    },
}


def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("mcpServers", {})
                return data
        except Exception:
            pass
    return {
        "mcpServers": {
            "pc": {"command": "pc_agent_mcp.py", "args": []},
        }
    }


def save_config(data: dict[str, Any], path: Path = CONFIG_PATH) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def parse_engine_list(raw: list[str]) -> list[str]:
    if not raw or "all" in [x.lower() for x in raw]:
        return list(ENGINE_SPECS.keys())
    selected: list[str] = []
    for item in raw:
        key = item.strip().lower()
        if key not in ENGINE_SPECS:
            raise ValueError(f"Motor desconocido: {item!r}. Usa: blender, godot, unity o all")
        if key not in selected:
            selected.append(key)
    return selected


def cmd_status(config_path: Path = CONFIG_PATH) -> dict[str, Any]:
    cfg = load_config(config_path)
    registered = cfg.get("mcpServers", {}) if isinstance(cfg.get("mcpServers"), dict) else {}
    report: dict[str, Any] = {}
    for name, spec in ENGINE_SPECS.items():
        alive, detail = spec["ping"]()
        report[name] = {
            "registered_in_config": name in registered,
            "mcp_command": spec["command"],
            "tcp_port": spec["port"],
            "live_connected": alive,
            "live_detail": detail if alive else None,
            "executable": spec["find_exe"](),
            "plugin_source": str(spec["plugin_src"]),
        }
    return report


def enable_engines(engines: list[str], config_path: Path = CONFIG_PATH) -> list[str]:
    cfg = load_config(config_path)
    servers = cfg.setdefault("mcpServers", {})
    if "pc" not in servers:
        servers["pc"] = {"command": "pc_agent_mcp.py", "args": []}
    added: list[str] = []
    for name in engines:
        spec = ENGINE_SPECS[name]
        servers[name] = {"command": spec["command"], "args": list(spec["args"])}
        added.append(name)
    save_config(cfg, config_path)
    return added


def disable_engines(engines: list[str], config_path: Path = CONFIG_PATH) -> list[str]:
    cfg = load_config(config_path)
    servers = cfg.setdefault("mcpServers", {})
    removed: list[str] = []
    for name in engines:
        if name in servers:
            del servers[name]
            removed.append(name)
    save_config(cfg, config_path)
    return removed


def install_godot_plugin(project_dir: Path) -> Path:
    project_dir = project_dir.resolve()
    if not (project_dir / "project.godot").exists():
        raise FileNotFoundError(f"No se encontro project.godot en {project_dir}")
    dst = project_dir / "addons" / "zeroscript_bridge"
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(ENGINE_SPECS["godot"]["plugin_src"], dst)
    return dst


def install_unity_plugin(project_dir: Path) -> Path:
    project_dir = project_dir.resolve()
    if not (project_dir / "Assets").is_dir():
        raise FileNotFoundError(f"No se encontro la carpeta Assets/ en {project_dir}")
    dst_dir = project_dir / "Assets" / "Editor"
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / "ZeroScriptBridge.cs"
    shutil.copy2(ENGINE_SPECS["unity"]["plugin_src"], dst)
    return dst


def install_blender_addon(target_dir: Path | None = None) -> list[Path]:
    src = ENGINE_SPECS["blender"]["plugin_src"]
    installed: list[Path] = []
    if target_dir is not None:
        target_dir.mkdir(parents=True, exist_ok=True)
        dst = target_dir / src.name
        shutil.copy2(src, dst)
        installed.append(dst)
        return installed

    appdata = os.environ.get("APPDATA", "")
    if appdata:
        base = Path(appdata) / "Blender Foundation" / "Blender"
    else:
        base = Path.home() / ".config" / "blender"
    if not base.is_dir():
        raise FileNotFoundError(
            f"No se encontro la carpeta de configuracion de Blender en {base}. "
            "Pasa una ruta explicita o instala el archivo manualmente desde Preferencias > Add-ons."
        )
    versions = sorted([p for p in base.iterdir() if p.is_dir()], reverse=True)
    if not versions:
        raise FileNotFoundError(f"No hay versiones de Blender en {base}")
    for ver_dir in versions:
        addons_dir = ver_dir / "scripts" / "addons"
        addons_dir.mkdir(parents=True, exist_ok=True)
        dst = addons_dir / src.name
        shutil.copy2(src, dst)
        installed.append(dst)
    return installed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Configura los servidores MCP y plugins de Blender, Godot y Unity para ZeroScriptModify."
    )
    sub = parser.add_subparsers(dest="action", required=True)

    sub.add_parser("status", help="Muestra estado de registro, ejecutables detectados y conexion TCP")

    p_en = sub.add_parser("enable", help="Registra uno o varios motores en config.json")
    p_en.add_argument("engines", nargs="*", default=["all"], help="blender, godot, unity o all")

    p_dis = sub.add_parser("disable", help="Quita uno o varios motores de config.json")
    p_dis.add_argument("engines", nargs="*", default=["all"], help="blender, godot, unity o all")

    p_ig = sub.add_parser("install-godot", help="Copia el EditorPlugin en res://addons/zeroscript_bridge/")
    p_ig.add_argument("project_dir", help="Carpeta raiz del proyecto Godot (con project.godot)")

    p_iu = sub.add_parser("install-unity", help="Copia ZeroScriptBridge.cs en Assets/Editor/")
    p_iu.add_argument("project_dir", help="Carpeta raiz del proyecto Unity (con Assets/)")

    p_ib = sub.add_parser("install-blender", help="Copia el addon a la carpeta scripts/addons de Blender")
    p_ib.add_argument("--dir", dest="target_dir", default="", help="Carpeta addons opcional")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.action == "status":
        print(json.dumps(cmd_status(), indent=2, ensure_ascii=False))
        return 0
    if args.action == "enable":
        selected = parse_engine_list(args.engines)
        added = enable_engines(selected)
        print(f"Registrados en config.json: {', '.join(added)}")
        print("Reinicia bridge.py (o pulsa Restart MCP) para cargar los nuevos servidores.")
        return 0
    if args.action == "disable":
        selected = parse_engine_list(args.engines)
        removed = disable_engines(selected)
        print(f"Eliminados de config.json: {', '.join(removed) if removed else '(ninguno)'}")
        return 0
    if args.action == "install-godot":
        dst = install_godot_plugin(Path(args.project_dir))
        print(f"Plugin de Godot instalado en: {dst}")
        print("Activalo en Proyecto > Configuracion del Proyecto > Plugins > ZeroScript Bridge.")
        return 0
    if args.action == "install-unity":
        dst = install_unity_plugin(Path(args.project_dir))
        print(f"Bridge de Unity instalado en: {dst}")
        print("Unity lo compilara automaticamente y escuchara en 127.0.0.1:17623.")
        return 0
    if args.action == "install-blender":
        target = Path(args.target_dir) if args.target_dir else None
        paths = install_blender_addon(target)
        for p in paths:
            print(f"Addon de Blender copiado en: {p}")
        print("Activalo en Blender: Edit > Preferences > Add-ons > ZeroScriptModify Live Bridge.")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
