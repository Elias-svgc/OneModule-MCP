#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
"""Servidor MCP para controlar SculptGL en el navegador desde One Module Script.

Funciona con la biblioteca estandar de Python (sin dependencias externas).
Expone un servidor HTTP local (127.0.0.1:17624) al que se conecta la
extension One Module Script cuando hay una pestana de SculptGL abierta.
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import os
import queue
import sys
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT_DIR = SCRIPT_DIR.parent
for _path in (SCRIPT_DIR, ROOT_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from mcp_base import SimpleMCPServer, make_image_result

SERVER_VERSION = "0.1.0"
DEFAULT_HOST = os.environ.get("ZS_SCULPTGL_HOST", "127.0.0.1")
DEFAULT_PORT = int(os.environ.get("ZS_SCULPTGL_PORT", "17624"))
MAX_HTTP_BODY_BYTES = 16 * 1024 * 1024
_EXT_ID_CACHE: str | None = None


def _expected_extension_id() -> str:
    global _EXT_ID_CACHE
    env_id = os.environ.get("ZS_BRIDGE_EXTENSION_ID", "").strip()
    if env_id:
        return env_id
    if _EXT_ID_CACHE is not None:
        return _EXT_ID_CACHE
    ext_dir = ROOT_DIR / "zeroscript-extension"
    manifest_path = ext_dir / "manifest.json"
    try:
        raw_bytes: bytes | None = None
        if manifest_path.is_file():
            data = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            key = (data.get("key") or "").strip() if isinstance(data, dict) else ""
            if key:
                raw_bytes = base64.b64decode(key)
        if raw_bytes is None and ext_dir.is_dir():
            raw_bytes = str(ext_dir.resolve()).encode("utf-16-le")
        if raw_bytes is not None:
            digest = hashlib.sha256(raw_bytes).hexdigest()[:32]
            _EXT_ID_CACHE = "".join(chr(ord("a") + int(c, 16)) for c in digest)
            return _EXT_ID_CACHE
    except Exception:
        pass
    _EXT_ID_CACHE = ""
    return ""


def _validate_http_origin_and_host(headers: Any, bind_host: str) -> tuple[bool, str | None, str]:
    """Rechaza peticiones web cruzadas o DNS rebinding contra el puente HTTP local."""
    raw_host = str(headers.get("Host") or "").strip().lower()
    if raw_host:
        if raw_host.startswith("["):
            host_only = raw_host.split("]", 1)[0] + "]"
        else:
            host_only = raw_host.split(":", 1)[0]
        allowed_hosts = {"127.0.0.1", "localhost", "[::1]", "::1", bind_host.strip().lower()}
        if host_only not in allowed_hosts:
            return False, None, "forbidden host"

    raw_origin = headers.get("Origin")
    if raw_origin is None or not str(raw_origin).strip():
        return True, None, ""
    origin = str(raw_origin).strip()
    if os.environ.get("ZS_BRIDGE_ALLOW_ANY_ORIGIN", "").strip().lower() in ("1", "true", "yes", "on"):
        return True, origin, ""
    extra = {o.strip() for o in os.environ.get("ZS_BRIDGE_ALLOWED_ORIGINS", "").split(",") if o.strip()}
    if origin in extra:
        return True, origin, ""
    parsed_origin = urllib.parse.urlparse(origin)
    if parsed_origin.scheme in ("http", "https") and (parsed_origin.hostname or "").lower() in (
        "127.0.0.1",
        "localhost",
        "::1",
    ):
        return True, origin, ""
    ext_id = _expected_extension_id()
    if ext_id:
        if origin in (f"chrome-extension://{ext_id}", f"moz-extension://{ext_id}"):
            return True, origin, ""
        return False, None, "forbidden origin"
    if origin.startswith(("chrome-extension://", "moz-extension://")):
        return True, origin, ""
    return False, None, "forbidden origin"


class SculptGLBridgeHub:
    """Puente HTTP local (long-poll) entre el servidor MCP y la pestana de SculptGL."""

    def __init__(self, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
        self.host = host
        self.port = int(port)
        self._lock = threading.Lock()
        self._cmd_queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self._pending: dict[str, tuple[threading.Event, dict[str, Any]]] = {}
        self._last_tab: dict[str, Any] | None = None
        self._last_seen: float = 0.0
        self._httpd: http.server.ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._started = False

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            hub = self

            class _Handler(http.server.BaseHTTPRequestHandler):
                def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                    return

                def _send_json(self, code: int, payload: dict[str, Any], cors_origin: str | None = None) -> None:
                    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    if cors_origin:
                        self.send_header("Access-Control-Allow-Origin", cors_origin)
                        self.send_header("Vary", "Origin")
                    self.end_headers()
                    self.wfile.write(body)

                def _check_access(self) -> tuple[bool, str | None]:
                    ok, cors_origin, reason = _validate_http_origin_and_host(self.headers, hub.host)
                    if not ok:
                        self._send_json(403, {"ok": False, "error": reason})
                        return False, None
                    return True, cors_origin

                def _read_json(self) -> dict[str, Any]:
                    length = int(self.headers.get("Content-Length", "0") or "0")
                    if length <= 0:
                        return {}
                    if length > MAX_HTTP_BODY_BYTES:
                        raise ValueError(f"payload exceeds {MAX_HTTP_BODY_BYTES} bytes")
                    raw = self.rfile.read(length)
                    data = json.loads(raw.decode("utf-8", errors="replace"))
                    return data if isinstance(data, dict) else {}

                def do_OPTIONS(self) -> None:  # noqa: N802
                    ok, cors_origin, reason = _validate_http_origin_and_host(self.headers, hub.host)
                    if not ok:
                        self._send_json(403, {"ok": False, "error": reason})
                        return
                    self.send_response(204)
                    if cors_origin:
                        self.send_header("Access-Control-Allow-Origin", cors_origin)
                        self.send_header("Vary", "Origin")
                    self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                    self.send_header("Access-Control-Allow-Headers", "Content-Type")
                    self.end_headers()

                def do_GET(self) -> None:  # noqa: N802
                    ok, cors_origin = self._check_access()
                    if not ok:
                        return
                    parsed = urllib.parse.urlparse(self.path)
                    if parsed.path == "/health":
                        self._send_json(200, {
                            "ok": True,
                            "server": "sculptgl-mcp",
                            "version": SERVER_VERSION,
                            "connected": hub.is_tab_connected(),
                        }, cors_origin=cors_origin)
                        return
                    if parsed.path == "/poll":
                        qs = urllib.parse.parse_qs(parsed.query)
                        try:
                            timeout = float(qs.get("timeout", ["15"])[0])
                        except ValueError:
                            timeout = 15.0
                        timeout = max(0.5, min(timeout, 25.0))
                        hub.touch_tab()
                        try:
                            cmd = hub._cmd_queue.get(timeout=timeout)
                            self._send_json(200, {"ok": True, "command": cmd}, cors_origin=cors_origin)
                        except queue.Empty:
                            self._send_json(200, {"ok": True, "command": None}, cors_origin=cors_origin)
                        return
                    self._send_json(404, {"ok": False, "error": "not found"}, cors_origin=cors_origin)

                def do_POST(self) -> None:  # noqa: N802
                    ok, cors_origin = self._check_access()
                    if not ok:
                        return
                    parsed = urllib.parse.urlparse(self.path)
                    try:
                        data = self._read_json()
                    except Exception as exc:
                        self._send_json(400, {"ok": False, "error": f"invalid json: {exc}"}, cors_origin=cors_origin)
                        return
                    if parsed.path == "/register":
                        hub.register_tab(data)
                        self._send_json(200, {"ok": True}, cors_origin=cors_origin)
                        return
                    if parsed.path == "/result":
                        cmd_id = str(data.get("id") or "")
                        hub.resolve_command(cmd_id, data)
                        self._send_json(200, {"ok": True}, cors_origin=cors_origin)
                        return
                    self._send_json(404, {"ok": False, "error": "not found"}, cors_origin=cors_origin)

            class _ReusableHTTPServer(http.server.ThreadingHTTPServer):
                allow_reuse_address = True
                daemon_threads = True

            self._httpd = _ReusableHTTPServer((self.host, self.port), _Handler)
            self.port = self._httpd.server_address[1]
            self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True, name="sculptgl-http")
            self._thread.start()
            self._started = True

    def stop(self) -> None:
        with self._lock:
            if self._httpd is not None:
                try:
                    self._httpd.shutdown()
                    self._httpd.server_close()
                except Exception:
                    pass
                self._httpd = None
            self._started = False

    def register_tab(self, info: dict[str, Any]) -> None:
        with self._lock:
            self._last_tab = dict(info)
            self._last_seen = time.time()

    def touch_tab(self) -> None:
        with self._lock:
            self._last_seen = time.time()

    def is_tab_connected(self, max_age: float = 35.0) -> bool:
        with self._lock:
            return self._last_seen > 0 and (time.time() - self._last_seen) <= max_age

    def tab_info(self) -> dict[str, Any]:
        with self._lock:
            return {
                "connected": self._last_seen > 0 and (time.time() - self._last_seen) <= 35.0,
                "last_seen_seconds_ago": round(time.time() - self._last_seen, 1) if self._last_seen else None,
                "tab": dict(self._last_tab) if self._last_tab else None,
                "host": self.host,
                "port": self.port,
            }

    def resolve_command(self, cmd_id: str, payload: dict[str, Any]) -> None:
        with self._lock:
            entry = self._pending.get(cmd_id)
            if entry is not None:
                ev, box = entry
                box["payload"] = payload
                ev.set()

    def send_command(self, action: str, params: dict[str, Any] | None = None, timeout: float = 30.0) -> dict[str, Any]:
        self.start()
        if not self.is_tab_connected():
            raise ConnectionError(
                f"No SculptGL browser tab is connected to http://{self.host}:{self.port}. "
                "Open https://stephaneginier.com/sculptgl/ with the One Module Script extension reloaded."
            )
        cmd_id = f"{int(time.time() * 1000)}-{threading.get_ident()}"
        ev = threading.Event()
        box: dict[str, Any] = {}
        with self._lock:
            self._pending[cmd_id] = (ev, box)
        self._cmd_queue.put({
            "id": cmd_id,
            "action": action,
            "params": params or {},
        })
        try:
            if not ev.wait(timeout=timeout):
                raise TimeoutError(f"SculptGL did not respond to '{action}' within {timeout}s")
            payload = box.get("payload") or {}
            if not payload.get("ok", False):
                raise RuntimeError(str(payload.get("error") or f"SculptGL '{action}' failed"))
            return payload.get("result") if isinstance(payload.get("result"), dict) else {"result": payload.get("result")}
        finally:
            with self._lock:
                self._pending.pop(cmd_id, None)


HUB = SculptGLBridgeHub(host=DEFAULT_HOST, port=DEFAULT_PORT)


def tool_status(_args: dict[str, Any]) -> str:
    HUB.start()
    info = HUB.tab_info()
    if info["connected"]:
        try:
            live = HUB.send_command("status", {}, timeout=5.0)
            info["live"] = live
        except Exception as exc:
            info["live_error"] = str(exc)
    return json.dumps(info, indent=2, ensure_ascii=False)


def tool_stroke(args: dict[str, Any]) -> str:
    points = args.get("points")
    if not isinstance(points, list) or len(points) < 1:
        return "ERROR: 'points' must be a non-empty list of [x, y] pairs."
    params = {
        "points": points,
        "normalized": bool(args.get("normalized", True)),
        "button": int(args.get("button", 0)),
        "altKey": bool(args.get("altKey", False)),
        "shiftKey": bool(args.get("shiftKey", False)),
        "ctrlKey": bool(args.get("ctrlKey", False)),
        "steps_per_segment": int(args.get("steps_per_segment", 8)),
        "delay_ms": int(args.get("delay_ms", 12)),
    }
    res = HUB.send_command("stroke", params, timeout=60.0)
    return json.dumps(res, indent=2, ensure_ascii=False)


def tool_orbit(args: dict[str, Any]) -> str:
    params = {
        "start_x": float(args.get("start_x", 0.5)),
        "start_y": float(args.get("start_y", 0.5)),
        "dx": float(args.get("dx", 0.15)),
        "dy": float(args.get("dy", 0.0)),
        "button": int(args.get("button", 2)),
        "steps": int(args.get("steps", 12)),
        "delay_ms": int(args.get("delay_ms", 12)),
    }
    res = HUB.send_command("orbit", params, timeout=30.0)
    return json.dumps(res, indent=2, ensure_ascii=False)


def tool_zoom(args: dict[str, Any]) -> str:
    params = {
        "deltaY": float(args.get("deltaY", -120)),
        "steps": int(args.get("steps", 3)),
        "x": float(args.get("x", 0.5)),
        "y": float(args.get("y", 0.5)),
    }
    res = HUB.send_command("zoom", params, timeout=15.0)
    return json.dumps(res, indent=2, ensure_ascii=False)


def tool_key(args: dict[str, Any]) -> str:
    key = str(args.get("key") or "").strip()
    if not key:
        return "ERROR: 'key' is required."
    params = {
        "key": key,
        "ctrlKey": bool(args.get("ctrlKey", False)),
        "shiftKey": bool(args.get("shiftKey", False)),
        "altKey": bool(args.get("altKey", False)),
    }
    res = HUB.send_command("key", params, timeout=15.0)
    return json.dumps(res, indent=2, ensure_ascii=False)


def tool_ui_action(args: dict[str, Any]) -> str:
    params = {
        "action": str(args.get("action") or "click"),
        "text": str(args.get("text") or ""),
        "selector": str(args.get("selector") or ""),
        "value": args.get("value"),
    }
    res = HUB.send_command("ui_action", params, timeout=20.0)
    return json.dumps(res, indent=2, ensure_ascii=False)


def tool_capture(_args: dict[str, Any]) -> Any:
    res = HUB.send_command("capture", {}, timeout=20.0)
    b64 = res.get("image_base64")
    if not isinstance(b64, str) or not b64:
        return "ERROR: SculptGL capture returned no image data."
    raw = base64.b64decode(b64)
    w = res.get("width", "?")
    h = res.get("height", "?")
    return make_image_result(f"SculptGL viewport ({w}x{h})", raw, mime="image/png")


TOOLS: list[dict[str, Any]] = [
    {
        "name": "sculptgl_status",
        "description": "Check if a SculptGL browser tab is connected and return canvas dimensions and UI info.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "sculptgl_stroke",
        "description": "Simulate a mouse/pointer sculpting stroke on the SculptGL canvas along a path of [x, y] points. Coordinates are normalized (0.0 to 1.0) by default.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "points": {
                    "type": "array",
                    "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "description": "List of [x, y] points along the stroke path.",
                },
                "normalized": {"type": "boolean", "default": True},
                "button": {"type": "integer", "default": 0, "description": "0=left (sculpt), 1=middle (pan), 2=right (orbit)"},
                "altKey": {"type": "boolean", "default": False, "description": "Hold Alt (invert brush in SculptGL)"},
                "shiftKey": {"type": "boolean", "default": False, "description": "Hold Shift (smooth brush in SculptGL)"},
                "ctrlKey": {"type": "boolean", "default": False},
                "steps_per_segment": {"type": "integer", "default": 8},
                "delay_ms": {"type": "integer", "default": 12},
            },
            "required": ["points"],
        },
    },
    {
        "name": "sculptgl_orbit",
        "description": "Rotate the SculptGL camera by dragging with the right mouse button.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "start_x": {"type": "number", "default": 0.5},
                "start_y": {"type": "number", "default": 0.5},
                "dx": {"type": "number", "default": 0.15, "description": "Horizontal normalized delta"},
                "dy": {"type": "number", "default": 0.0, "description": "Vertical normalized delta"},
                "button": {"type": "integer", "default": 2},
                "steps": {"type": "integer", "default": 12},
                "delay_ms": {"type": "integer", "default": 12},
            },
        },
    },
    {
        "name": "sculptgl_zoom",
        "description": "Zoom the SculptGL camera using simulated mouse wheel events.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "deltaY": {"type": "number", "default": -120, "description": "Negative zooms in, positive zooms out"},
                "steps": {"type": "integer", "default": 3},
                "x": {"type": "number", "default": 0.5},
                "y": {"type": "number", "default": 0.5},
            },
        },
    },
    {
        "name": "sculptgl_key",
        "description": "Send a keyboard shortcut to SculptGL (e.g. '1'-'9' brushes, 'z' undo with ctrlKey, 'f' focus, 'w' wireframe).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "key": {"type": "string"},
                "ctrlKey": {"type": "boolean", "default": False},
                "shiftKey": {"type": "boolean", "default": False},
                "altKey": {"type": "boolean", "default": False},
            },
            "required": ["key"],
        },
    },
    {
        "name": "sculptgl_ui_action",
        "description": "Click a SculptGL UI control by visible text or CSS selector, or set an input/select value.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["click", "set_value", "list_controls"], "default": "click"},
                "text": {"type": "string", "description": "Visible label text to match"},
                "selector": {"type": "string", "description": "CSS selector to match"},
                "value": {"description": "New value for set_value"},
            },
        },
    },
    {
        "name": "sculptgl_capture",
        "description": "Capture the current SculptGL 3D viewport canvas as a PNG image so you can inspect the sculpture.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]

HANDLERS = {
    "sculptgl_status": tool_status,
    "sculptgl_stroke": tool_stroke,
    "sculptgl_orbit": tool_orbit,
    "sculptgl_zoom": tool_zoom,
    "sculptgl_key": tool_key,
    "sculptgl_ui_action": tool_ui_action,
    "sculptgl_capture": tool_capture,
}


def _check_callback() -> dict[str, Any]:
    return {
        "engine": "sculptgl",
        "host": DEFAULT_HOST,
        "port": DEFAULT_PORT,
        "connected": HUB.is_tab_connected(),
    }


def main(argv: list[str] | None = None) -> int:
    cli_args = list(sys.argv[1:] if argv is None else argv)
    if not cli_args:
        HUB.start()
    server = SimpleMCPServer(
        server_name="sculptgl",
        title="One Module Script SculptGL MCP",
        version=SERVER_VERSION,
        instructions=(
            "Control SculptGL in the browser via simulated pointer strokes, camera orbit/zoom, "
            "keyboard shortcuts, UI actions, and live viewport PNG captures."
        ),
        tools=TOOLS,
        handlers=HANDLERS,
        check_callback=_check_callback,
    )
    try:
        return server.run_cli(cli_args)
    finally:
        HUB.stop()


if __name__ == "__main__":
    raise SystemExit(main())
