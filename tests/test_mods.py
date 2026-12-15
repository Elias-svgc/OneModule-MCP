"""Pruebas del cargador seguro y de los mods Roblox, Godot y Unity."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODS = ROOT / "mods"
sys.path.insert(0, str(ROOT))

import bridge  # noqa: E402
import mod_loader  # noqa: E402


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ModLoaderTests(unittest.TestCase):
    def test_builtin_manifests_are_discovered_and_bridge_adds_roblox(self):
        with tempfile.TemporaryDirectory() as tmp:
            approval_path = Path(tmp) / "approvals.json"
            mods, errors = mod_loader.discover_active_mods(
                MODS, approval_path=approval_path, approve=lambda *_: True)
            self.assertEqual(errors, [])
            self.assertEqual(set(mods), {"roblox"})
            self.assertTrue(Path(mods["roblox"].command).is_file())

            cfg_path = Path(tmp) / "config.json"
            cfg_path.write_text(json.dumps({"mcpServers": {"pc": {"command": "pc_agent_mcp.py", "args": []}}}),
                                encoding="utf-8")
            manager = bridge.MCPManager(cfg_path, MODS, lambda *_: True)
            manager.load_config()
            self.assertEqual(set(manager.clients), {"pc", "roblox"})
            self.assertTrue(Path(manager.specs["roblox"]["command"]).is_file())

    def test_approval_is_specific_to_the_exact_folder_contents(self):
        with tempfile.TemporaryDirectory() as tmp:
            mods_dir = Path(tmp) / "mods"
            mod = mods_dir / "demo"
            mod.mkdir(parents=True)
            (mod / "mod.json").write_text('{"enabled": true, "command": "server.py"}\n', encoding="utf-8")
            (mod / "server.py").write_text("print('ok')\n", encoding="utf-8")
            approvals = Path(tmp) / "approvals.json"
            calls: list[str] = []
            found, errors = mod_loader.discover_active_mods(
                mods_dir, approvals, lambda mod_id, *_: calls.append(mod_id) or True)
            self.assertEqual(errors, [])
            self.assertIn("demo", found)
            self.assertEqual(calls, ["demo"])

            found, errors = mod_loader.discover_active_mods(mods_dir, approvals, lambda *_: False)
            self.assertEqual(errors, [])
            self.assertIn("demo", found)

            (mod / "server.py").write_text("print('changed')\n", encoding="utf-8")
            found, errors = mod_loader.discover_active_mods(mods_dir, approvals, lambda *_: False)
            self.assertEqual(found, {})
            self.assertIn("demo: not approved", errors[0])

    def test_invalid_mod_is_skipped_before_it_can_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            mods_dir = Path(tmp) / "mods"
            mod = mods_dir / "bad"
            mod.mkdir(parents=True)
            (mod / "mod.json").write_text('{"enabled": true, "command": "server.py"}\n', encoding="utf-8")
            (mod / "server.py").write_text("def broken(:\n", encoding="utf-8")
            found, errors = mod_loader.discover_active_mods(mods_dir, Path(tmp) / "approvals.json", lambda *_: True)
            self.assertEqual(found, {})
            self.assertIn("Python command does not compile", errors[0])

    def test_damage_notification_groups_failures_but_not_user_refusals(self):
        received: list[tuple[str, str]] = []
        shown = mod_loader.show_mod_errors(
            [
                "bad-json: invalid mod.json (Expecting property name)",
                "bad-code: Python command does not compile: invalid syntax",
                "optional: not approved by the user",
            ],
            show_dialog=lambda title, text: received.append((title, text)) or True,
        )
        self.assertTrue(shown)
        self.assertEqual(len(received), 1)
        self.assertIn("bad-json", received[0][1])
        self.assertIn("bad-code", received[0][1])
        self.assertNotIn("optional", received[0][1])
        self.assertIn("Restart MCP", received[0][1])
        self.assertFalse(mod_loader.show_mod_errors(
            ["optional: not approved by the user"], show_dialog=lambda *_: True))

    def test_removing_and_restoring_a_mod_folder_keeps_discovery_healthy(self):
        with tempfile.TemporaryDirectory() as tmp:
            mods_dir = Path(tmp) / "mods"
            mod = mods_dir / "demo"

            def write_mod():
                mod.mkdir(parents=True)
                (mod / "mod.json").write_text(
                    '{"enabled": true, "command": "server.py"}\n', encoding="utf-8")
                (mod / "server.py").write_text("print('ok')\n", encoding="utf-8")

            write_mod()
            approvals = Path(tmp) / "approvals.json"
            found, errors = mod_loader.discover_active_mods(mods_dir, approvals, lambda *_: True)
            self.assertEqual(errors, [])
            self.assertIn("demo", found)

            shutil.rmtree(mod)
            found, errors = mod_loader.discover_active_mods(mods_dir, approvals, lambda *_: False)
            self.assertEqual(found, {})
            self.assertEqual(errors, [])

            write_mod()
            found, errors = mod_loader.discover_active_mods(mods_dir, approvals, lambda *_: False)
            self.assertEqual(errors, [])
            self.assertIn("demo", found)


class MovedModTests(unittest.TestCase):
    def test_godot_and_unity_servers_compile_and_advertise_tools(self):
        expected = {
            "godot": {"godot_status", "godot_get_scene_tree", "godot_add_node", "godot_capture_viewport"},
            "unity": {"unity_status", "unity_get_hierarchy", "unity_write_script", "unity_capture_scene"},
        }
        for mod_id, required in expected.items():
            script = MODS / mod_id / "server.py"
            check = subprocess.run([sys.executable, str(script), "--check"], capture_output=True,
                                   text=True, encoding="utf-8", timeout=15)
            self.assertEqual(check.returncode, 0, check.stderr)
            self.assertIn("Result: OK", check.stdout)
            proc = subprocess.run(
                [sys.executable, str(script)],
                input=(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}) + "\n" +
                       json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}) + "\n"),
                capture_output=True, text=True, encoding="utf-8", timeout=15,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            reply = {item["id"]: item for item in (json.loads(line) for line in proc.stdout.splitlines() if line)}
            self.assertEqual(reply[1]["result"]["protocolVersion"], "2024-11-05")
            self.assertTrue(required.issubset({tool["name"] for tool in reply[2]["result"]["tools"]}))

    def test_mod_installers_copy_their_own_plugins(self):
        godot_install = _load_module("godot_mod_install", MODS / "godot" / "install.py")
        unity_install = _load_module("unity_mod_install", MODS / "unity" / "install.py")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            godot_project = base / "godot"
            godot_project.mkdir()
            (godot_project / "project.godot").write_text("[application]\n", encoding="utf-8")
            godot_target = godot_install.install_plugin(godot_project)
            self.assertTrue((godot_target / "plugin.cfg").is_file())
            unity_project = base / "unity"
            (unity_project / "Assets").mkdir(parents=True)
            unity_target = unity_install.install_plugin(unity_project)
            self.assertTrue(unity_target.is_file())
            self.assertEqual(unity_target.name, "ZeroScriptBridge.cs")
