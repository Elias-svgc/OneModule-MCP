#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
"""Servidor MCP para controlar Unity Editor desde ZeroScriptModify.

Soporta dos modos complementarios:
  1. En vivo (live): conecta por TCP local (127.0.0.1:17623) al script Editor
     engines/plugins/unity_zeroscript_bridge/Editor/ZeroScriptBridge.cs.
  2. Batchmode (CLI): ejecuta Unity.exe -batchmode -quit para builds,
     compilaciones o metodos estaticos sin intervencion manual.
"""

from __future__ import annotations

import json
import os
import sys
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
DEFAULT_HOST = os.environ.get("ZS_UNITY_HOST", "127.0.0.1")
DEFAULT_PORT = int(os.environ.get("ZS_UNITY_PORT", "17623"))

ADDON_HINT = (
    "Copy engines/plugins/unity_zeroscript_bridge/Editor/ZeroScriptBridge.cs into "
    "your Unity project at Assets/Editor/ZeroScriptBridge.cs. Unity compiles it "
    "automatically and starts listening on 127.0.0.1:17623 (Tools > ZeroScript Bridge). "
    "Or use unity_run_batchmode for CLI mode."
)

CLIENT = EngineTCPClient(
    engine_name="Unity",
    host=DEFAULT_HOST,
    port=DEFAULT_PORT,
    addon_hint=ADDON_HINT,
)

UNITY_GLOBS = [
    r"%ProgramFiles%\Unity\Hub\Editor\*\Editor\Unity.exe",
    r"%ProgramFiles%\Unity*\Editor\Unity.exe",
    r"C:\Unity\Hub\Editor\*\Editor\Unity.exe",
    "/Applications/Unity/Hub/Editor/*/Unity.app/Contents/MacOS/Unity",
    "~/Unity/Hub/Editor/*/Editor/Unity",
]


def find_unity_exe() -> str | None:
    return find_executable("ZS_UNITY_EXE", ["Unity", "Unity.exe"], UNITY_GLOBS)


def tool_status(_args: dict[str, Any]) -> str:
    alive, info = CLIENT.ping(timeout=2.0)
    exe = find_unity_exe()
    payload = {
        "engine": "unity",
        "live_connected": alive,
        "host": DEFAULT_HOST,
        "port": DEFAULT_PORT,
        "live_info": info if alive else None,
        "live_error": None if alive else info,
        "unity_executable": exe,
        "plugin_path": str((SCRIPT_DIR / "plugins" / "unity_zeroscript_bridge" / "Editor" / "ZeroScriptBridge.cs").resolve()),
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def tool_get_hierarchy(args: dict[str, Any]) -> str:
    params = {
        "max_depth": int(args.get("max_depth", 10)),
        "include_components": bool(args.get("include_components", True)),
        "include_transforms": bool(args.get("include_transforms", False)),
    }
    return str(format_engine_response(CLIENT.request("get_hierarchy", params, timeout=20.0)))


def tool_create_gameobject(args: dict[str, Any]) -> str:
    params = {
        "name": str(args.get("name") or "GameObject"),
        "primitive": str(args.get("primitive") or "Empty"),
        "parent_path": str(args.get("parent_path") or ""),
        "position": args.get("position", [0.0, 0.0, 0.0]),
        "rotation": args.get("rotation", [0.0, 0.0, 0.0]),
        "scale": args.get("scale", [1.0, 1.0, 1.0]),
    }
    return str(format_engine_response(CLIENT.request("create_gameobject", params, timeout=20.0)))


def tool_modify_gameobject(args: dict[str, Any]) -> str:
    path = str(args.get("path") or "").strip()
    if not path:
        raise ValueError("path is required (hierarchy path like 'Player' or 'Level/SpawnPoint')")
    params: dict[str, Any] = {"path": path}
    for key in ("position", "rotation", "scale", "new_name", "active", "add_component", "delete"):
        if key in args:
            params[key] = args[key]
    return str(format_engine_response(CLIENT.request("modify_gameobject", params, timeout=20.0)))


def tool_write_script(args: dict[str, Any]) -> str:
    asset_path = str(args.get("asset_path") or "").strip()
    code = args.get("code")
    if not asset_path:
        raise ValueError("asset_path is required (e.g. Assets/Scripts/PlayerController.cs)")
    if not isinstance(code, str):
        raise ValueError("code must be a string")
    params = {
        "asset_path": asset_path,
        "code": code,
        "refresh": bool(args.get("refresh", True)),
    }
    return str(format_engine_response(CLIENT.request("write_script", params, timeout=30.0)))


def tool_play_mode(args: dict[str, Any]) -> str:
    action = str(args.get("action") or "status").strip().lower()
    if action not in ("play", "stop", "pause", "unpause", "status"):
        raise ValueError("action must be one of: play, stop, pause, unpause, status")
    return str(format_engine_response(CLIENT.request("play_mode", {"action": action}, timeout=20.0)))


def tool_get_console_logs(args: dict[str, Any]) -> str:
    params = {
        "limit": int(args.get("limit", 50)),
        "level": str(args.get("level") or "all").lower(),
        "clear": bool(args.get("clear", False)),
    }
    return str(format_engine_response(CLIENT.request("get_console_logs", params, timeout=15.0)))


def tool_save_scene(args: dict[str, Any]) -> str:
    params = {"path": str(args.get("path") or "")}
    return str(format_engine_response(CLIENT.request("save_scene", params, timeout=20.0)))


def tool_execute_menu(args: dict[str, Any]) -> str:
    menu_path = str(args.get("menu_path") or "").strip()
    if not menu_path:
        raise ValueError("menu_path is required (e.g. 'Assets/Refresh' or 'File/Save Project')")
    return str(format_engine_response(CLIENT.request("execute_menu", {"menu_path": menu_path}, timeout=30.0)))


def tool_capture_scene(args: dict[str, Any]) -> str | dict[str, Any]:
    params = {
        "source": str(args.get("source") or "scene").lower(),
        "width": int(args.get("width", 800)),
        "height": int(args.get("height", 600)),
    }
    resp = CLIENT.request("capture_scene", params, timeout=30.0)
    return format_engine_response(resp)


def tool_run_batchmode(args: dict[str, Any]) -> str:
    exe = str(args.get("unity_exe") or "").strip() or find_unity_exe()
    if not exe:
        raise FileNotFoundError(
            "Unity executable not found. Set ZS_UNITY_EXE or pass unity_exe."
        )
    project_path = str(args.get("project_path") or "").strip()
    if not project_path:
        raise ValueError("project_path is required")
    execute_method = str(args.get("execute_method") or "").strip()
    timeout_s = max(10.0, min(float(args.get("timeout_s", 300.0)), 600.0))

    cmd: list[str] = [exe, "-batchmode", "-nographics", "-quit", "-projectPath", project_path, "-logFile", "-"]
    if execute_method:
        cmd.extend(["-executeMethod", execute_method])
    extra = args.get("extra_args")
    if isinstance(extra, list):
        cmd.extend(str(x) for x in extra)
    result = run_subprocess(cmd, cwd=project_path, timeout_s=timeout_s)
    return json.dumps(result, indent=2, ensure_ascii=False)


TOOLS: list[dict[str, Any]] = [
    {
        "name": "unity_status",
        "description": "Check live Unity Editor TCP bridge status and detected Unity CLI executable.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "unity_get_hierarchy",
        "description": "Inspect the active scene GameObject hierarchy in live Unity Editor.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "max_depth": {"type": "integer", "description": "Max hierarchy depth (default 10)"},
                "include_components": {"type": "boolean", "description": "Include component names (default true)"},
                "include_transforms": {"type": "boolean", "description": "Include position/rotation/scale (default false)"},
            },
        },
    },
    {
        "name": "unity_create_gameobject",
        "description": "Create an empty GameObject or primitive (Cube, Sphere, Capsule, Cylinder, Plane, Quad) in live Unity Editor.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "GameObject name"},
                "primitive": {
                    "type": "string",
                    "enum": ["Empty", "Cube", "Sphere", "Capsule", "Cylinder", "Plane", "Quad"],
                    "description": "Primitive type (default Empty)",
                },
                "parent_path": {"type": "string", "description": "Optional parent hierarchy path"},
                "position": {"type": "array", "items": {"type": "number"}, "description": "[x, y, z]"},
                "rotation": {"type": "array", "items": {"type": "number"}, "description": "[rx, ry, rz] euler angles in degrees"},
                "scale": {"type": "array", "items": {"type": "number"}, "description": "[sx, sy, sz]"},
            },
        },
    },
    {
        "name": "unity_modify_gameobject",
        "description": "Transform, rename, toggle active, add a component, or delete a GameObject in live Unity Editor.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "GameObject hierarchy path (e.g. 'Main Camera' or 'Environment/Floor')"},
                "position": {"type": "array", "items": {"type": "number"}, "description": "[x, y, z]"},
                "rotation": {"type": "array", "items": {"type": "number"}, "description": "[rx, ry, rz] degrees"},
                "scale": {"type": "array", "items": {"type": "number"}, "description": "[sx, sy, sz]"},
                "new_name": {"type": "string", "description": "New GameObject name"},
                "active": {"type": "boolean", "description": "SetActive(true/false)"},
                "add_component": {"type": "string", "description": "Component type name to add (e.g. Rigidbody, BoxCollider, AudioSource)"},
                "delete": {"type": "boolean", "description": "Destroy GameObject if true"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "unity_write_script",
        "description": "Create or overwrite a C# script under Assets/ in live Unity Editor and optionally refresh AssetDatabase.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "asset_path": {"type": "string", "description": "Project-relative path starting with Assets/ (e.g. Assets/Scripts/Spin.cs)"},
                "code": {"type": "string", "description": "Full C# source code"},
                "refresh": {"type": "boolean", "description": "Call AssetDatabase.Refresh() (default true)"},
            },
            "required": ["asset_path", "code"],
        },
    },
    {
        "name": "unity_play_mode",
        "description": "Control or query Unity Editor Play Mode (play, stop, pause, unpause, status).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["play", "stop", "pause", "unpause", "status"],
                    "description": "Play mode action",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "unity_get_console_logs",
        "description": "Read recent Unity Editor Console messages (logs, warnings, errors) captured by the bridge.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "Max log entries (default 50)"},
                "level": {"type": "string", "enum": ["all", "error", "warning", "log"], "description": "Filter by level"},
                "clear": {"type": "boolean", "description": "Clear buffered logs after reading"},
            },
        },
    },
    {
        "name": "unity_save_scene",
        "description": "Save the active Unity scene (or save as a new Assets/... path).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Optional Assets/.../Scene.unity path"},
            },
        },
    },
    {
        "name": "unity_execute_menu",
        "description": "Invoke a Unity Editor menu item via EditorApplication.ExecuteMenuItem.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "menu_path": {"type": "string", "description": "Exact Unity menu path (e.g. 'File/Save Project')"},
            },
            "required": ["menu_path"],
        },
    },
    {
        "name": "unity_capture_scene",
        "description": "Capture a PNG render from the live Unity SceneView camera or Main Camera.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source": {"type": "string", "enum": ["scene", "camera"], "description": "Camera source (default scene)"},
                "width": {"type": "integer", "description": "Width in pixels (default 800)"},
                "height": {"type": "integer", "description": "Height in pixels (default 600)"},
            },
        },
    },
    {
        "name": "unity_run_batchmode",
        "description": "Run Unity CLI in -batchmode -quit on a project (for builds, tests, or static methods).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string", "description": "Path to Unity project root"},
                "execute_method": {"type": "string", "description": "Optional ClassName.StaticMethod to execute"},
                "unity_exe": {"type": "string", "description": "Optional explicit path to Unity.exe"},
                "extra_args": {"type": "array", "items": {"type": "string"}, "description": "Extra Unity CLI arguments"},
                "timeout_s": {"type": "number", "description": "Timeout in seconds (default 300)"},
            },
            "required": ["project_path"],
        },
    },
]

HANDLERS = {
    "unity_status": tool_status,
    "unity_get_hierarchy": tool_get_hierarchy,
    "unity_create_gameobject": tool_create_gameobject,
    "unity_modify_gameobject": tool_modify_gameobject,
    "unity_write_script": tool_write_script,
    "unity_play_mode": tool_play_mode,
    "unity_get_console_logs": tool_get_console_logs,
    "unity_save_scene": tool_save_scene,
    "unity_execute_menu": tool_execute_menu,
    "unity_capture_scene": tool_capture_scene,
    "unity_run_batchmode": tool_run_batchmode,
}


def check_info() -> dict[str, Any]:
    alive, live = CLIENT.ping(timeout=1.0)
    return {
        "host": DEFAULT_HOST,
        "port": DEFAULT_PORT,
        "live_connected": alive,
        "live_detail": live,
        "unity_executable": find_unity_exe(),
    }


def main(argv: list[str] | None = None) -> int:
    server = SimpleMCPServer(
        server_name="zeroscript-unity",
        title="ZeroScript Unity MCP",
        version=SERVER_VERSION,
        instructions=(
            "Control Unity Editor via the local ZeroScript C# bridge (127.0.0.1:17623) or CLI -batchmode. "
            "Call unity_status first to check whether live Unity Editor is connected."
        ),
        tools=TOOLS,
        handlers=HANDLERS,
        check_callback=check_info,
    )
    return server.run_cli(argv)


if __name__ == "__main__":
    raise SystemExit(main())
