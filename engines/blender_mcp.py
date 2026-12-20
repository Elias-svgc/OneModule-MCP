#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
"""Servidor MCP para controlar Blender desde One Module Script.

Soporta dos modos complementarios:
  1. En vivo (live): conecta por TCP local (127.0.0.1:17621) al addon
     engines/plugins/blender_zeroscript_bridge.py dentro de Blender abierto.
  2. Headless (CLI): ejecuta blender --background con scripts Python cuando
     Blender no esta abierto o para tareas batch/exportacion.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT_DIR = SCRIPT_DIR.parent
for _path in (SCRIPT_DIR, ROOT_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from mcp_base import (
    EngineTCPClient,
    SimpleMCPServer,
    find_executable,
    format_engine_response,
    run_subprocess,
)

SERVER_VERSION = "0.1.0"
DEFAULT_HOST = os.environ.get("ZS_BLENDER_HOST", "127.0.0.1")
DEFAULT_PORT = int(os.environ.get("ZS_BLENDER_PORT", "17621"))

ADDON_HINT = (
    "Install and enable engines/plugins/blender_zeroscript_bridge.py in Blender "
    "(Edit > Preferences > Add-ons > Install...) and click 'Start ZeroScript Bridge' "
    "in the 3D Viewport N-panel (ZeroScript tab). Or use blender_run_headless for CLI mode."
)

CLIENT = EngineTCPClient(
    engine_name="Blender",
    host=DEFAULT_HOST,
    port=DEFAULT_PORT,
    addon_hint=ADDON_HINT,
)

BLENDER_GLOBS = [
    r"%ProgramFiles%\Blender Foundation\Blender*\blender.exe",
    r"%ProgramFiles(x86)%\Blender Foundation\Blender*\blender.exe",
    r"%LOCALAPPDATA%\Programs\Blender Foundation\Blender*\blender.exe",
    r"C:\Blender*\blender.exe",
    "/Applications/Blender.app/Contents/MacOS/Blender",
    "/usr/bin/blender",
    "/snap/bin/blender",
]


def find_blender_exe() -> str | None:
    return find_executable("ZS_BLENDER_EXE", ["blender", "blender.exe"], BLENDER_GLOBS)


def tool_status(_args: dict[str, Any]) -> str:
    alive, info = CLIENT.ping(timeout=2.0)
    exe = find_blender_exe()
    payload = {
        "engine": "blender",
        "live_connected": alive,
        "host": DEFAULT_HOST,
        "port": DEFAULT_PORT,
        "live_info": info if alive else None,
        "live_error": None if alive else info,
        "blender_executable": exe,
        "addon_path": str((SCRIPT_DIR / "plugins" / "blender_zeroscript_bridge.py").resolve()),
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def tool_get_scene(args: dict[str, Any]) -> str:
    params = {
        "include_meshes": bool(args.get("include_meshes", False)),
        "limit": int(args.get("limit", 200)),
    }
    return str(format_engine_response(CLIENT.request("get_scene", params, timeout=20.0)))


def tool_get_object(args: dict[str, Any]) -> str:
    name = str(args.get("name") or "").strip()
    if not name:
        raise ValueError("name is required")
    return str(format_engine_response(CLIENT.request("get_object", {"name": name}, timeout=20.0)))


def tool_create_primitive(args: dict[str, Any]) -> str:
    primitive = str(args.get("primitive") or "cube").strip().lower()
    params = {
        "primitive": primitive,
        "name": args.get("name"),
        "location": args.get("location", [0.0, 0.0, 0.0]),
        "rotation": args.get("rotation", [0.0, 0.0, 0.0]),
        "scale": args.get("scale", [1.0, 1.0, 1.0]),
        "size": float(args.get("size", 2.0)),
    }
    return str(format_engine_response(CLIENT.request("create_primitive", params, timeout=25.0)))


def tool_transform_object(args: dict[str, Any]) -> str:
    name = str(args.get("name") or "").strip()
    if not name:
        raise ValueError("name is required")
    params = {"name": name}
    for key in ("location", "rotation", "scale", "new_name", "visible", "delete"):
        if key in args:
            params[key] = args[key]
    return str(format_engine_response(CLIENT.request("transform_object", params, timeout=20.0)))


def tool_set_material(args: dict[str, Any]) -> str:
    object_name = str(args.get("object_name") or "").strip()
    if not object_name:
        raise ValueError("object_name is required")
    params = {
        "object_name": object_name,
        "material_name": args.get("material_name"),
        "base_color": args.get("base_color"),
        "metallic": args.get("metallic"),
        "roughness": args.get("roughness"),
        "emission_color": args.get("emission_color"),
        "emission_strength": args.get("emission_strength"),
    }
    return str(format_engine_response(CLIENT.request("set_material", params, timeout=20.0)))


def tool_execute_python(args: dict[str, Any]) -> str | dict[str, Any]:
    code = args.get("code")
    if not isinstance(code, str) or not code.strip():
        raise ValueError("code must be a non-empty Python string")
    timeout_s = max(5.0, min(float(args.get("timeout_s", 45.0)), 300.0))
    resp = CLIENT.request("execute_python", {"code": code}, timeout=timeout_s)
    return format_engine_response(resp)


def tool_render_viewport(args: dict[str, Any]) -> str | dict[str, Any]:
    params = {
        "width": int(args.get("width", 800)),
        "height": int(args.get("height", 600)),
        "mode": str(args.get("mode", "viewport")),
        "samples": int(args.get("samples", 16)),
    }
    timeout_s = max(10.0, min(float(args.get("timeout_s", 60.0)), 300.0))
    resp = CLIENT.request("render_viewport", params, timeout=timeout_s)
    return format_engine_response(resp)


def tool_run_headless(args: dict[str, Any]) -> str:
    exe = str(args.get("blender_exe") or "").strip() or find_blender_exe()
    if not exe:
        raise FileNotFoundError(
            "Blender executable not found. Set ZS_BLENDER_EXE or pass blender_exe."
        )
    code = args.get("code")
    script_path = str(args.get("script_path") or "").strip()
    blend_file = str(args.get("blend_file") or "").strip()
    if not code and not script_path:
        raise ValueError("Provide either code or script_path")
    timeout_s = max(5.0, min(float(args.get("timeout_s", 120.0)), 600.0))
    cmd: list[str] = [exe, "--background"]
    if blend_file:
        cmd.append(blend_file)
    else:
        cmd.append("--factory-startup")
    temp_file: Path | None = None
    try:
        if code:
            fd, tmp_name = tempfile.mkstemp(prefix="zs_blender_", suffix=".py")
            os.close(fd)
            temp_file = Path(tmp_name)
            temp_file.write_text(str(code), encoding="utf-8")
            cmd.extend(["--python", str(temp_file)])
        else:
            cmd.extend(["--python", script_path])
        extra = args.get("extra_args")
        if isinstance(extra, list):
            cmd.extend(str(x) for x in extra)
        result = run_subprocess(cmd, cwd=args.get("cwd"), timeout_s=timeout_s)
        return json.dumps(result, indent=2, ensure_ascii=False)
    finally:
        if temp_file and temp_file.exists():
            try:
                temp_file.unlink()
            except OSError:
                pass


TOOLS: list[dict[str, Any]] = [
    {
        "name": "blender_status",
        "description": "Check live Blender addon TCP status and detected Blender CLI executable.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "blender_get_scene",
        "description": "Inspect the active scene in live Blender: objects, collections, camera, render engine and frames.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_meshes": {"type": "boolean", "description": "Include vertex/polygon counts"},
                "limit": {"type": "integer", "description": "Max objects to return (default 200)"},
            },
        },
    },
    {
        "name": "blender_get_object",
        "description": "Get transform, bounds, modifiers, materials and mesh stats for a named Blender object.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Exact Blender object name"},
            },
            "required": ["name"],
        },
    },
    {
        "name": "blender_create_primitive",
        "description": "Create a primitive mesh, light, camera or empty in live Blender.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "primitive": {
                    "type": "string",
                    "enum": ["cube", "uv_sphere", "ico_sphere", "cylinder", "cone", "plane", "torus", "monkey", "empty", "light", "camera"],
                    "description": "Object type to add",
                },
                "name": {"type": "string", "description": "Optional object name"},
                "location": {"type": "array", "items": {"type": "number"}, "description": "[x, y, z]"},
                "rotation": {"type": "array", "items": {"type": "number"}, "description": "[rx, ry, rz] in radians"},
                "scale": {"type": "array", "items": {"type": "number"}, "description": "[sx, sy, sz]"},
                "size": {"type": "number", "description": "Base size (default 2.0)"},
            },
            "required": ["primitive"],
        },
    },
    {
        "name": "blender_transform_object",
        "description": "Move, rotate, scale, rename, hide/show or delete an object in live Blender.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Target object name"},
                "location": {"type": "array", "items": {"type": "number"}, "description": "[x, y, z]"},
                "rotation": {"type": "array", "items": {"type": "number"}, "description": "[rx, ry, rz] in radians"},
                "scale": {"type": "array", "items": {"type": "number"}, "description": "[sx, sy, sz]"},
                "new_name": {"type": "string", "description": "New name for the object"},
                "visible": {"type": "boolean", "description": "Viewport visibility"},
                "delete": {"type": "boolean", "description": "Delete the object if true"},
            },
            "required": ["name"],
        },
    },
    {
        "name": "blender_set_material",
        "description": "Create or update a Principled BSDF material on a Blender object.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_name": {"type": "string", "description": "Target object name"},
                "material_name": {"type": "string", "description": "Material name (optional)"},
                "base_color": {"type": "array", "items": {"type": "number"}, "description": "[r, g, b] or [r, g, b, a] in 0..1"},
                "metallic": {"type": "number", "description": "Metallic factor 0..1"},
                "roughness": {"type": "number", "description": "Roughness factor 0..1"},
                "emission_color": {"type": "array", "items": {"type": "number"}, "description": "[r, g, b] or [r, g, b, a]"},
                "emission_strength": {"type": "number", "description": "Emission strength"},
            },
            "required": ["object_name"],
        },
    },
    {
        "name": "blender_execute_python",
        "description": "Execute Python (bpy) code directly inside the live Blender main thread. Set variable 'result' to return structured data.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "Python code using bpy"},
                "timeout_s": {"type": "number", "description": "Timeout in seconds (default 45)"},
            },
            "required": ["code"],
        },
    },
    {
        "name": "blender_render_viewport",
        "description": "Render a PNG preview from live Blender (viewport OpenGL or camera render) and return it as an image.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "width": {"type": "integer", "description": "Image width (default 800)"},
                "height": {"type": "integer", "description": "Image height (default 600)"},
                "mode": {"type": "string", "enum": ["viewport", "camera"], "description": "Render mode (default viewport)"},
                "samples": {"type": "integer", "description": "Samples for camera render (default 16)"},
                "timeout_s": {"type": "number", "description": "Timeout in seconds (default 60)"},
            },
        },
    },
    {
        "name": "blender_run_headless",
        "description": "Run Blender CLI in --background mode with Python code or script_path (no GUI required).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "blend_file": {"type": "string", "description": "Optional .blend file to open"},
                "code": {"type": "string", "description": "Inline Python script to run inside Blender"},
                "script_path": {"type": "string", "description": "Path to a .py script to run"},
                "blender_exe": {"type": "string", "description": "Optional explicit path to blender executable"},
                "cwd": {"type": "string", "description": "Working directory"},
                "extra_args": {"type": "array", "items": {"type": "string"}, "description": "Additional CLI flags"},
                "timeout_s": {"type": "number", "description": "Timeout in seconds (default 120)"},
            },
        },
    },
]

HANDLERS = {
    "blender_status": tool_status,
    "blender_get_scene": tool_get_scene,
    "blender_get_object": tool_get_object,
    "blender_create_primitive": tool_create_primitive,
    "blender_transform_object": tool_transform_object,
    "blender_set_material": tool_set_material,
    "blender_execute_python": tool_execute_python,
    "blender_render_viewport": tool_render_viewport,
    "blender_run_headless": tool_run_headless,
}


def check_info() -> dict[str, Any]:
    alive, live = CLIENT.ping(timeout=1.0)
    return {
        "host": DEFAULT_HOST,
        "port": DEFAULT_PORT,
        "live_connected": alive,
        "live_detail": live,
        "blender_executable": find_blender_exe(),
    }


def main(argv: list[str] | None = None) -> int:
    server = SimpleMCPServer(
        server_name="zeroscript-blender",
        title="ZeroScript Blender MCP",
        version=SERVER_VERSION,
        instructions=(
            "Control Blender via the local ZeroScript addon (127.0.0.1:17621) or headless CLI. "
            "Call blender_status first to check if live Blender is connected."
        ),
        tools=TOOLS,
        handlers=HANDLERS,
        check_callback=check_info,
    )
    return server.run_cli(argv)


if __name__ == "__main__":
    raise SystemExit(main())
