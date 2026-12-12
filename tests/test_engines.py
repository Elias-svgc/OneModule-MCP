#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pruebas de los servidores MCP y setup para Blender, Godot y Unity."""

from __future__ import annotations

import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENGINES_DIR = ROOT / "engines"

if str(ENGINES_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINES_DIR))

import setup_engines  # noqa: E402


class _MockEngineTCPServer:
    """Servidor TCP JSON-line minimo para probar llamadas live sin abrir el editor."""

    def __init__(self, handler):
        self._handler = handler
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._sock.listen(4)
        self._sock.settimeout(0.2)
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self):
        while self._running:
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                data = b""
                while b"\n" not in data:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                line = data.split(b"\n", 1)[0].decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                req = json.loads(line)
                reply = self._handler(req)
                conn.sendall((json.dumps(reply) + "\n").encode("utf-8"))

    def close(self):
        self._running = False
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=1.0)


def _mcp_roundtrip(script: Path, requests: list[dict], env_extra: dict[str, str] | None = None) -> list[dict]:
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    stdin_text = "".join(json.dumps(r) + "\n" for r in requests)
    proc = subprocess.run(
        [sys.executable, str(script)],
        input=stdin_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        env=env,
    )
    if proc.returncode != 0:
        raise AssertionError(f"{script.name} fallo (rc={proc.returncode}): {proc.stderr}")
    return [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]


class EngineMCPTests(unittest.TestCase):
    def test_all_engine_servers_check_cli(self):
        for script_name in ("blender_mcp.py", "godot_mcp.py", "unity_mcp.py"):
            proc = subprocess.run(
                [sys.executable, str(ENGINES_DIR / script_name), "--check"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0, f"{script_name} --check fallo: {proc.stderr}")
            self.assertIn("Result: OK", proc.stdout)

    def test_all_engine_servers_mcp_handshake_and_tools_list(self):
        expected = {
            "blender_mcp.py": {"blender_status", "blender_get_scene", "blender_execute_python", "blender_render_viewport"},
            "godot_mcp.py": {"godot_status", "godot_get_scene_tree", "godot_add_node", "godot_capture_viewport"},
            "unity_mcp.py": {"unity_status", "unity_get_hierarchy", "unity_write_script", "unity_capture_scene"},
        }
        for script_name, required_tools in expected.items():
            responses = _mcp_roundtrip(
                ENGINES_DIR / script_name,
                [
                    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                ],
            )
            by_id = {r["id"]: r for r in responses}
            self.assertEqual(by_id[1]["result"]["protocolVersion"], "2024-11-05")
            names = {t["name"] for t in by_id[2]["result"]["tools"]}
            self.assertTrue(required_tools.issubset(names), f"Faltan tools en {script_name}: {required_tools - names}")

    def test_live_tcp_bridge_text_and_image_roundtrip(self):
        fake_png = base64.b64encode(b"\x89PNG\r\n\x1a\nFAKE").decode("ascii")

        def handler(req):
            action = req.get("action")
            if action == "ping":
                return {"id": req["id"], "ok": True, "result": {"engine": "blender", "version": "4.2.0"}}
            if action == "render_viewport":
                return {
                    "id": req["id"],
                    "ok": True,
                    "result": {
                        "caption": "Mock render",
                        "mime_type": "image/png",
                        "image_base64": fake_png,
                        "width": 320,
                        "height": 240,
                    },
                }
            return {"id": req["id"], "ok": False, "error": f"unexpected action {action}"}

        mock = _MockEngineTCPServer(handler)
        try:
            responses = _mcp_roundtrip(
                ENGINES_DIR / "blender_mcp.py",
                [
                    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "blender_status", "arguments": {}}},
                    {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "blender_render_viewport", "arguments": {"width": 320, "height": 240}}},
                ],
                env_extra={"ZS_BLENDER_PORT": str(mock.port)},
            )
        finally:
            mock.close()

        by_id = {r["id"]: r for r in responses}
        status_text = by_id[2]["result"]["content"][0]["text"]
        status_data = json.loads(status_text)
        self.assertTrue(status_data["live_connected"])
        self.assertEqual(status_data["live_info"]["version"], "4.2.0")

        img_blocks = by_id[3]["result"]["content"]
        self.assertEqual(len(img_blocks), 2)
        self.assertEqual(img_blocks[1]["type"], "image")
        self.assertEqual(img_blocks[1]["data"], fake_png)
        self.assertFalse(by_id[3]["result"]["isError"])

    def test_setup_engines_config_and_plugin_installers(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg_path = tmp_path / "config.json"

            added = setup_engines.enable_engines(["blender", "godot", "unity"], config_path=cfg_path)
            self.assertEqual(added, ["blender", "godot", "unity"])
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertIn("pc", cfg["mcpServers"])
            self.assertEqual(cfg["mcpServers"]["blender"]["command"], "engines/blender_mcp.py")
            self.assertEqual(cfg["mcpServers"]["godot"]["command"], "engines/godot_mcp.py")
            self.assertEqual(cfg["mcpServers"]["unity"]["command"], "engines/unity_mcp.py")

            removed = setup_engines.disable_engines(["unity"], config_path=cfg_path)
            self.assertEqual(removed, ["unity"])
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertNotIn("unity", cfg["mcpServers"])
            self.assertIn("blender", cfg["mcpServers"])

            # Installers against dummy project trees
            godot_proj = tmp_path / "godot_game"
            godot_proj.mkdir()
            (godot_proj / "project.godot").write_text("[application]\n", encoding="utf-8")
            g_dst = setup_engines.install_godot_plugin(godot_proj)
            self.assertTrue((g_dst / "plugin.cfg").is_file())
            self.assertTrue((g_dst / "zeroscript_bridge.gd").is_file())

            unity_proj = tmp_path / "unity_game"
            (unity_proj / "Assets").mkdir(parents=True)
            u_dst = setup_engines.install_unity_plugin(unity_proj)
            self.assertTrue(u_dst.is_file())
            self.assertEqual(u_dst.name, "ZeroScriptBridge.cs")

            blender_addons = tmp_path / "blender_addons"
            b_paths = setup_engines.install_blender_addon(target_dir=blender_addons)
            self.assertEqual(len(b_paths), 1)
            self.assertTrue(b_paths[0].is_file())


if __name__ == "__main__":
    unittest.main()
