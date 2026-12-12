#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
"""Servidor MCP para controlar Godot 4 desde ZeroScriptModify.

Soporta dos modos complementarios:
  1. En vivo (live): conecta por TCP local (127.0.0.1:17622) al EditorPlugin
     engines/plugins/godot_zeroscript_bridge/ dentro del editor de Godot.
  2. Headless (CLI): ejecuta godot --headless para validar proyectos, escenas
     o ejecutar scripts GDScript sin abrir la interfaz.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from mcp_base import (
    EngineTCPClient,
    SimpleMCPServer,
    find_executable,
    format_engine_response,
    run_subprocess,
)

SERVER_VERSION = "0.1.0"
DEFAULT_HOST = os.environ.get("ZS_GODOT_HOST", "127.0.0.1")
DEFAULT_PORT = int(os.environ.get("ZS_GODOT_PORT", "17622"))

ADDON_HINT = (
    "Copy engines/plugins/godot_zeroscript_bridge into your Godot project at "
    "res://addons/zeroscript_bridge/ and enable 'ZeroScript Bridge' under "
    "Project > Project Settings > Plugins. Or use godot_run_headless for CLI mode."
)

CLIENT = EngineTCPClient(
    engine_name="Godot",
    host=DEFAULT_HOST,
    port=DEFAULT_PORT,
    addon_hint=ADDON_HINT,
)

GODOT_GLOBS = [
    r"%ProgramFiles%\Godot*\*Godot*.exe",
    r"%LOCALAPPDATA%\Programs\Godot*\*Godot*.exe",
    r"%USERPROFILE%\Downloads\Godot*\*Godot*.exe",
    r"%USERPROFILE%\Desktop\Godot*\*Godot*.exe",
    r"C:\Godot*\*Godot*.exe",
    "/Applications/Godot.app/Contents/MacOS/Godot",
    "/usr/bin/godot4",
    "/usr/bin/godot",
]


def find_godot_exe() -> str | None:
    return find_executable(
        "ZS_GODOT_EXE",
        ["godot4", "godot", "godot4.exe", "godot.exe", "Godot_v4.exe"],
        GODOT_GLOBS,
    )


def tool_status(_args: dict[str, Any]) -> str:
    alive, info = CLIENT.ping(timeout=2.0)
    exe = find_godot_exe()
    payload = {
        "engine": "godot",
        "live_connected": alive,
        "host": DEFAULT_HOST,
        "port": DEFAULT_PORT,
        "live_info": info if alive else None,
        "live_error": None if alive else info,
        "godot_executable": exe,
        "plugin_path": str((SCRIPT_DIR / "plugins" / "godot_zeroscript_bridge").resolve()),
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def tool_get_scene_tree(args: dict[str, Any]) -> str:
    params = {
        "max_depth": int(args.get("max_depth", 12)),
        "include_properties": bool(args.get("include_properties", False)),
    }
    return str(format_engine_response(CLIENT.request("get_scene_tree", params, timeout=20.0)))


def tool_add_node(args: dict[str, Any]) -> str:
    node_type = str(args.get("type") or "").strip()
    if not node_type:
        raise ValueError("type is required (e.g. Node3D, MeshInstance3D, CharacterBody2D)")
    params = {
        "type": node_type,
        "name": args.get("name"),
        "parent_path": str(args.get("parent_path") or "."),
        "properties": args.get("properties") if isinstance(args.get("properties"), dict) else {},
    }
    return str(format_engine_response(CLIENT.request("add_node", params, timeout=20.0)))


def tool_set_node_property(args: dict[str, Any]) -> str:
    node_path = str(args.get("node_path") or "").strip()
    if not node_path:
        raise ValueError("node_path is required")
    params = {
        "node_path": node_path,
        "properties": args.get("properties") if isinstance(args.get("properties"), dict) else {},
        "new_name": args.get("new_name"),
        "delete": bool(args.get("delete", False)),
    }
    return str(format_engine_response(CLIENT.request("set_node_property", params, timeout=20.0)))


def tool_attach_script(args: dict[str, Any]) -> str:
    node_path = str(args.get("node_path") or "").strip()
    script_path = str(args.get("script_path") or "").strip()
    if not node_path:
        raise ValueError("node_path is required")
    if not script_path:
        raise ValueError("script_path is required (e.g. res://scripts/player.gd)")
    params = {
        "node_path": node_path,
        "script_path": script_path,
        "code": args.get("code"),
    }
    return str(format_engine_response(CLIENT.request("attach_script", params, timeout=20.0)))


def tool_save_scene(args: dict[str, Any]) -> str:
    params = {"path": args.get("path")}
    return str(format_engine_response(CLIENT.request("save_scene", params, timeout=20.0)))


def tool_run_gdscript(args: dict[str, Any]) -> str | dict[str, Any]:
    code = args.get("code")
    if not isinstance(code, str) or not code.strip():
        raise ValueError("code must be a non-empty GDScript string")
    timeout_s = max(5.0, min(float(args.get("timeout_s", 30.0)), 180.0))
    resp = CLIENT.request("run_gdscript", {"code": code}, timeout=timeout_s)
    return format_engine_response(resp)


def tool_capture_viewport(args: dict[str, Any]) -> str | dict[str, Any]:
    params = {
        "viewport": str(args.get("viewport", "3d")).lower(),
    }
    resp = CLIENT.request("capture_viewport", params, timeout=30.0)
    return format_engine_response(resp)


def tool_run_headless(args: dict[str, Any]) -> str:
    exe = str(args.get("godot_exe") or "").strip() or find_godot_exe()
    if not exe:
        raise FileNotFoundError(
            "Godot executable not found. Set ZS_GODOT_EXE or pass godot_exe."
        )
    project_path = str(args.get("project_path") or "").strip()
    script_path = str(args.get("script_path") or "").strip()
    code = args.get("code")
    extra_args = args.get("extra_args")
    timeout_s = max(5.0, min(float(args.get("timeout_s", 120.0)), 600.0))

    cmd: list[str] = [exe, "--headless"]
    if project_path:
        cmd.extend(["--path", project_path])

    temp_file: Path | None = None
    try:
        if code:
            fd, tmp_name = tempfile.mkstemp(prefix="zs_godot_", suffix=".gd")
            os.close(fd)
            temp_file = Path(tmp_name)
            temp_file.write_text(str(code), encoding="utf-8")
            cmd.extend(["--script", str(temp_file)])
        elif script_path:
            cmd.extend(["--script", script_path])
        elif args.get("check_only", False):
            cmd.append("--quit")
        if isinstance(extra_args, list):
            cmd.extend(str(x) for x in extra_args)
        result = run_subprocess(cmd, cwd=project_path or args.get("cwd"), timeout_s=timeout_s)
        return json.dumps(result, indent=2, ensure_ascii=False)
    finally:
        if temp_file and temp_file.exists():
            try:
                temp_file.unlink()
            except OSError:
                pass


TOOLS: list[dict[str, Any]] = [
    {
        "name": "godot_status",
        "description": "Check live Godot EditorPlugin TCP status and detected Godot CLI executable.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "godot_get_scene_tree",
        "description": "Inspect the currently edited scene tree in live Godot Editor.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "max_depth": {"type": "integer", "description": "Maximum tree depth (default 12)"},
                "include_properties": {"type": "boolean", "description": "Include transform/visibility summary"},
            },
        },
    },
    {
        "name": "godot_add_node",
        "description": "Add a new node to the edited scene in live Godot Editor.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "type": {"type": "string", "description": "Godot class name (e.g. Node3D, MeshInstance3D, Camera3D, Sprite2D)"},
                "name": {"type": "string", "description": "Optional node name"},
                "parent_path": {"type": "string", "description": "Path relative to scene root (default '.')"},
                "properties": {"type": "object", "description": "Optional map of property names to values"},
            },
            "required": ["type"],
        },
    },
    {
        "name": "godot_set_node_property",
        "description": "Update properties, rename or delete a node in the edited Godot scene.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_path": {"type": "string", "description": "Path relative to scene root ('.' for root)"},
                "properties": {"type": "object", "description": "Map of property names to values (vectors as [x,y] or [x,y,z])"},
                "new_name": {"type": "string", "description": "Rename node"},
                "delete": {"type": "boolean", "description": "Delete node if true"},
            },
            "required": ["node_path"],
        },
    },
    {
        "name": "godot_attach_script",
        "description": "Write (if code given) and attach a GDScript file to a node in the active Godot scene.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_path": {"type": "string", "description": "Path relative to scene root"},
                "script_path": {"type": "string", "description": "Resource path like res://scripts/player.gd"},
                "code": {"type": "string", "description": "Optional GDScript source to write before attaching"},
            },
            "required": ["node_path", "script_path"],
        },
    },
    {
        "name": "godot_save_scene",
        "description": "Save the active edited scene in Godot Editor (or save as a new res:// path).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Optional res:// path to save as"},
            },
        },
    },
    {
        "name": "godot_run_gdscript",
        "description": "Compile and execute a GDScript snippet inside the live Godot Editor (define func run(editor_interface, scene_root)).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "GDScript source containing func run(editor_interface, scene_root)"},
                "timeout_s": {"type": "number", "description": "Timeout in seconds (default 30)"},
            },
            "required": ["code"],
        },
    },
    {
        "name": "godot_capture_viewport",
        "description": "Capture a PNG screenshot from the active 3D or 2D Godot Editor viewport.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "viewport": {"type": "string", "enum": ["3d", "2d"], "description": "Viewport to capture (default 3d)"},
            },
        },
    },
    {
        "name": "godot_run_headless",
        "description": "Run Godot CLI in --headless mode on a project or script without opening the editor GUI.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string", "description": "Path to Godot project directory (containing project.godot)"},
                "script_path": {"type": "string", "description": "Path to a .gd SceneTree script"},
                "code": {"type": "string", "description": "Inline GDScript (extends SceneTree) to execute"},
                "check_only": {"type": "boolean", "description": "Pass --quit to validate project load"},
                "godot_exe": {"type": "string", "description": "Optional explicit path to Godot executable"},
                "cwd": {"type": "string", "description": "Working directory"},
                "extra_args": {"type": "array", "items": {"type": "string"}, "description": "Extra Godot CLI flags"},
                "timeout_s": {"type": "number", "description": "Timeout in seconds (default 120)"},
            },
        },
    },
]

HANDLERS = {
    "godot_status": tool_status,
    "godot_get_scene_tree": tool_get_scene_tree,
    "godot_add_node": tool_add_node,
    "godot_set_node_property": tool_set_node_property,
    "godot_attach_script": tool_attach_script,
    "godot_save_scene": tool_save_scene,
    "godot_run_gdscript": tool_run_gdscript,
    "godot_capture_viewport": tool_capture_viewport,
    "godot_run_headless": tool_run_headless,
}


def check_info() -> dict[str, Any]:
    alive, live = CLIENT.ping(timeout=1.0)
    return {
        "host": DEFAULT_HOST,
        "port": DEFAULT_PORT,
        "live_connected": alive,
        "live_detail": live,
        "godot_executable": find_godot_exe(),
    }


def main(argv: list[str] | None = None) -> int:
    server = SimpleMCPServer(
        server_name="zeroscript-godot",
        title="ZeroScript Godot MCP",
        version=SERVER_VERSION,
        instructions=(
            "Control Godot 4 via the local ZeroScript EditorPlugin (127.0.0.1:17622) or headless CLI. "
            "Call godot_status first to verify whether the live editor plugin is connected."
        ),
        tools=TOOLS,
        handlers=HANDLERS,
        check_callback=check_info,
    )
    return server.run_cli(argv)


if __name__ == "__main__":
    raise SystemExit(main())
