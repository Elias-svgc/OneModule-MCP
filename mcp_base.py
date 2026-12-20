#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
"""Base compartida para servidores MCP de motores (Unity, Blender, Godot).

Solo usa biblioteca estandar de Python 3.9+ para funcionar sin instalar nada
con el Python embebido de One Module Script (runtime/python/).
"""

from __future__ import annotations

import base64
import concurrent.futures
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

SUPPORTED_PROTOCOL_VERSIONS = {
    "2024-11-05",
    "2025-03-26",
    "2025-06-18",
    "2025-11-25",
}

MAX_OUTPUT_CHARS = 40_000
MAX_TCP_LINE_BYTES = 16 * 1024 * 1024

_SEND_LOCK = threading.Lock()


def truncate_text(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    keep = max(0, limit - 120)
    omitted = len(text) - keep
    return f"{text[:keep]}\n... [truncated: {omitted} more characters]"


def _json_dumps_safe(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def send_jsonrpc(payload: dict[str, Any]) -> None:
    line = _json_dumps_safe(payload) + "\n"
    with _SEND_LOCK:
        sys.stdout.write(line)
        sys.stdout.flush()


def make_image_result(caption: str, image_bytes: bytes, mime: str = "image/png") -> dict[str, Any]:
    encoded = base64.b64encode(image_bytes).decode("ascii")
    return {
        "_mcp_content": [
            {"type": "text", "text": caption},
            {"type": "image", "data": encoded, "mimeType": mime},
        ],
        "_is_error": False,
    }


def make_image_from_file(path: Path, caption: str | None = None, mime: str = "image/png") -> dict[str, Any]:
    data = path.read_bytes()
    label = caption or f"Captured image ({path.name}, {len(data)} bytes)"
    return make_image_result(label, data, mime=mime)


class EngineTCPClient:
    """Cliente TCP JSON-line para plugins locales escuchando en 127.0.0.1."""

    def __init__(
        self,
        engine_name: str,
        host: str,
        port: int,
        addon_hint: str,
        connect_timeout: float = 2.0,
    ) -> None:
        self.engine_name = engine_name
        self.host = host
        self.port = int(port)
        self.addon_hint = addon_hint
        self.connect_timeout = connect_timeout

    def ping(self, timeout: float = 2.0) -> tuple[bool, dict[str, Any] | str]:
        try:
            resp = self.request("ping", {}, timeout=timeout)
            return True, resp
        except Exception as exc:
            return False, str(exc)

    def request(self, action: str, params: dict[str, Any] | None = None, timeout: float = 30.0) -> dict[str, Any]:
        req_id = f"{int(time.time() * 1000)}-{threading.get_ident()}"
        payload = {
            "id": req_id,
            "action": action,
            "params": params or {},
        }
        encoded = (_json_dumps_safe(payload) + "\n").encode("utf-8")
        try:
            sock = socket.create_connection((self.host, self.port), timeout=min(self.connect_timeout, timeout))
        except OSError as exc:
            raise ConnectionError(
                f"{self.engine_name} bridge is not reachable at {self.host}:{self.port} ({exc}). "
                f"{self.addon_hint}"
            ) from exc
        try:
            sock.settimeout(timeout)
            sock.sendall(encoded)
            buf = bytearray()
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                buf.extend(chunk)
                if b"\n" in chunk:
                    break
                if len(buf) > MAX_TCP_LINE_BYTES:
                    raise RuntimeError(f"{self.engine_name} response exceeded {MAX_TCP_LINE_BYTES} bytes")
            raw_line = buf.split(b"\n", 1)[0].decode("utf-8", errors="replace").strip()
            if not raw_line:
                raise RuntimeError(f"{self.engine_name} closed the connection without sending a reply")
            data = json.loads(raw_line)
            if not isinstance(data, dict):
                raise RuntimeError(f"{self.engine_name} returned non-object JSON reply")
            if not data.get("ok", False):
                err = data.get("error") or "unknown engine error"
                raise RuntimeError(str(err))
            result = data.get("result")
            if isinstance(result, dict):
                return result
            return {"value": result}
        except socket.timeout as exc:
            raise TimeoutError(
                f"{self.engine_name} did not reply to '{action}' within {timeout:.1f}s"
            ) from exc
        finally:
            try:
                sock.close()
            except OSError:
                pass


def format_engine_response(data: dict[str, Any]) -> str | dict[str, Any]:
    """Convierte respuestas de plugin (incluidas imagenes base64) a salida MCP."""
    img_b64 = data.get("image_base64")
    if isinstance(img_b64, str) and img_b64:
        mime = str(data.get("mime_type") or "image/png")
        caption = str(data.get("caption") or data.get("message") or "Viewport capture")
        meta = {k: v for k, v in data.items() if k not in ("image_base64", "mime_type")}
        if meta:
            caption = f"{caption}\n{json.dumps(meta, indent=2, ensure_ascii=False)}"
        return {
            "_mcp_content": [
                {"type": "text", "text": truncate_text(caption)},
                {"type": "image", "data": img_b64, "mimeType": mime},
            ],
            "_is_error": False,
        }
    return truncate_text(json.dumps(data, indent=2, ensure_ascii=False))


def find_executable(env_var: str, names: list[str], extra_globs: list[str] | None = None) -> str | None:
    """Localiza un ejecutable por variable de entorno, PATH o rutas habituales."""
    override = os.environ.get(env_var, "").strip()
    if override and Path(override).is_file():
        return str(Path(override).resolve())
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    candidates: list[Path] = []
    for pattern in extra_globs or []:
        expanded = os.path.expandvars(os.path.expanduser(pattern))
        # Split at first glob wildcard to walk safely
        p = Path(expanded)
        if not any(ch in expanded for ch in "*?"):
            if p.is_file():
                candidates.append(p)
            continue
        parts = Path(expanded).parts
        root_parts: list[str] = []
        glob_parts: list[str] = []
        hit_glob = False
        for part in parts:
            if not hit_glob and not any(ch in part for ch in "*?"):
                root_parts.append(part)
            else:
                hit_glob = True
                glob_parts.append(part)
        if not root_parts:
            continue
        root = Path(*root_parts)
        if not root.exists():
            continue
        try:
            for match in root.glob("/".join(glob_parts)):
                if match.is_file():
                    candidates.append(match)
        except OSError:
            continue
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item.stat().st_mtime, str(item)), reverse=True)
    return str(candidates[0])


def run_subprocess(
    cmd: list[str],
    cwd: str | None = None,
    timeout_s: float = 120.0,
) -> dict[str, Any]:
    """Ejecuta un proceso CLI de forma segura y devuelve exit_code/stdout/stderr."""
    t0 = time.monotonic()
    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=cwd or None,
        creationflags=creationflags,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, stderr = proc.communicate()
        return {
            "timed_out": True,
            "exit_code": proc.returncode,
            "elapsed_s": round(time.monotonic() - t0, 2),
            "command": cmd,
            "stdout": truncate_text(stdout or "", 18_000),
            "stderr": truncate_text(stderr or "", 18_000),
        }
    return {
        "timed_out": False,
        "exit_code": proc.returncode,
        "elapsed_s": round(time.monotonic() - t0, 2),
        "command": cmd,
        "stdout": truncate_text(stdout or "", 18_000),
        "stderr": truncate_text(stderr or "", 18_000),
    }


def _enrich_tool_annotations(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Garantiza title y annotations MCP en todas las herramientas de motores."""
    enriched: list[dict[str, Any]] = []
    for raw_tool in tools:
        tool = dict(raw_tool)
        name = str(tool.get("name") or "")
        if "title" not in tool and name:
            tool["title"] = name.replace("_", " ").strip().title()
        if "annotations" not in tool:
            is_readonly = (
                name.endswith(("_status", "_capture", "_capture_viewport", "_capture_scene", "_render_viewport"))
                or "_get_" in name
                or "_list_" in name
            )
            is_destructive = name.endswith(("_execute_python", "_run_headless", "_write_script"))
            tool["annotations"] = {
                "readOnlyHint": is_readonly,
                "destructiveHint": (False if is_readonly else is_destructive),
                "idempotentHint": is_readonly,
                "openWorldHint": False,
            }
        enriched.append(tool)
    return enriched


class SimpleMCPServer:
    """Servidor MCP JSON-RPC 2.0 por stdio, compatible con bridge.py y clientes MCP."""

    def __init__(
        self,
        server_name: str,
        title: str,
        version: str,
        instructions: str,
        tools: list[dict[str, Any]],
        handlers: dict[str, Callable[[dict[str, Any]], Any]],
        check_callback: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.server_name = server_name
        self.title = title
        self.version = version
        self.instructions = instructions
        self.tools = _enrich_tool_annotations(tools)
        self.handlers = handlers
        self.check_callback = check_callback

    def _log(self, message: str) -> None:
        try:
            sys.stderr.write(f"[{self.server_name}] {message}\n")
            sys.stderr.flush()
        except Exception:
            pass

    def dispatch(self, name: str, arguments: dict[str, Any]) -> Any:
        handler = self.handlers.get(name)
        if handler is None:
            return f"ERROR: unknown tool '{name}'"
        try:
            return handler(arguments)
        except Exception as exc:
            return f"ERROR: {type(exc).__name__}: {exc}"

    def run_cli(self, argv: list[str] | None = None) -> int:
        cli_args = list(sys.argv[1:] if argv is None else argv)
        if cli_args:
            cmd = cli_args[0].lower()
            if cmd in ("--version", "-v"):
                print(f"{self.title} {self.version}")
                return 0
            if cmd in ("--help", "-h", "help"):
                print(f"{self.title} {self.version} (MCP stdio server)")
                print("Options: --version, --check, --help")
                return 0
            if cmd == "--check":
                info = self.check_callback() if self.check_callback else {}
                print(f"{self.title} {self.version}")
                print(f"Python: {platform.python_version()} ({sys.executable})")
                print(f"Tools ({len(self.tools)}): {', '.join(t['name'] for t in self.tools)}")
                if info:
                    print(json.dumps(info, indent=2, ensure_ascii=False))
                print("Result: OK")
                return 0
            print(f"unknown argument: {cli_args[0]}", file=sys.stderr)
            return 2

        try:
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

        self._log(f"started v{self.version} ({len(self.tools)} tools)")

        def _run_tool_call(req_id: Any, tool_name: str, tool_args: dict[str, Any]) -> None:
            try:
                outcome = self.dispatch(tool_name, tool_args)
                if isinstance(outcome, dict) and isinstance(outcome.get("_mcp_content"), list):
                    content = outcome["_mcp_content"]
                    is_error = bool(outcome.get("_is_error", False))
                else:
                    text = str(outcome)
                    content = [{"type": "text", "text": truncate_text(text)}]
                    is_error = text.startswith("ERROR:")
                send_jsonrpc({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": content,
                        "isError": is_error,
                    },
                })
            except Exception as exc:
                send_jsonrpc({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32603, "message": f"{type(exc).__name__}: {exc}"},
                })

        with concurrent.futures.ThreadPoolExecutor(max_workers=8, thread_name_prefix=f"{self.server_name}-tool") as executor:
            for raw_line in sys.stdin:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except Exception:
                    continue
                if not isinstance(message, dict):
                    continue
                method = message.get("method")
                req_id = message.get("id")
                if req_id is None:
                    continue
                try:
                    if method == "initialize":
                        params = message.get("params") if isinstance(message.get("params"), dict) else {}
                        requested = str(params.get("protocolVersion") or "")
                        protocol = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else "2024-11-05"
                        result: dict[str, Any] = {
                            "protocolVersion": protocol,
                            "capabilities": {
                                "tools": {"listChanged": False},
                                "resources": {"listChanged": False},
                                "prompts": {"listChanged": False},
                            },
                            "serverInfo": {
                                "name": self.server_name,
                                "title": self.title,
                                "version": self.version,
                            },
                            "instructions": self.instructions,
                        }
                    elif method == "tools/list":
                        result = {"tools": self.tools}
                    elif method == "resources/list":
                        result = {"resources": []}
                    elif method == "resources/templates/list":
                        result = {"resourceTemplates": []}
                    elif method == "prompts/list":
                        result = {"prompts": []}
                    elif method == "tools/call":
                        params = message.get("params") if isinstance(message.get("params"), dict) else {}
                        name = str(params.get("name") or "")
                        args = params.get("arguments")
                        executor.submit(
                            _run_tool_call,
                            req_id,
                            name,
                            args if isinstance(args, dict) else {},
                        )
                        continue
                    elif method == "ping":
                        result = {}
                    else:
                        send_jsonrpc({
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "error": {"code": -32601, "message": f"method not found: {method}"},
                        })
                        continue
                    send_jsonrpc({"jsonrpc": "2.0", "id": req_id, "result": result})
                except Exception as exc:
                    send_jsonrpc({
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32603, "message": f"{type(exc).__name__}: {exc}"},
                    })
        return 0
