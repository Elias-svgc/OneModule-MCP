"""Pruebas del cargador seguro y de los mods Roblox, Godot y Unity."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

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

    def test_autodetects_python_node_and_batch_mods_without_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            mods_dir = Path(tmp) / "mods"
            approvals = Path(tmp) / "approvals.json"

            py_mod = mods_dir / "My Py Tool"
            py_mod.mkdir(parents=True)
            (py_mod / "helper.py").write_text("print('py-ok')\n", encoding="utf-8")

            node_mod = mods_dir / "node_pkg"
            (node_mod / "dist").mkdir(parents=True)
            (node_mod / "package.json").write_text(
                json.dumps({"name": "@scope/node_pkg", "bin": {"node_pkg": "dist/index.js"}}),
                encoding="utf-8",
            )
            (node_mod / "dist" / "index.js").write_text("console.log('ok')\n", encoding="utf-8")

            bat_mod = mods_dir / "wrapper_bat"
            bat_mod.mkdir(parents=True)
            (bat_mod / "server.bat").write_text("@echo off\r\necho ok\r\n", encoding="utf-8")

            found, errors = mod_loader.discover_active_mods(mods_dir, approvals, lambda *_: True)
            self.assertEqual(errors, [])
            self.assertEqual(set(found), {"my-py-tool", "node_pkg", "wrapper_bat"})
            self.assertEqual(found["my-py-tool"].source, "autodetect")
            self.assertEqual(Path(found["my-py-tool"].command), (py_mod / "helper.py").resolve())
            self.assertEqual(found["my-py-tool"].cwd, py_mod)
            self.assertEqual(found["node_pkg"].command, "node")
            self.assertEqual(found["node_pkg"].args, [str((node_mod / "dist" / "index.js").resolve())])
            self.assertEqual(Path(found["wrapper_bat"].command), (bat_mod / "server.bat").resolve())

    def test_autodetect_rejects_ambiguous_or_empty_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            mods_dir = Path(tmp) / "mods"
            ambiguous = mods_dir / "two_scripts"
            ambiguous.mkdir(parents=True)
            (ambiguous / "alpha.py").write_text("print(1)\n", encoding="utf-8")
            (ambiguous / "beta.py").write_text("print(2)\n", encoding="utf-8")

            empty = mods_dir / "empty_mod"
            empty.mkdir(parents=True)

            found, errors = mod_loader.discover_active_mods(mods_dir, Path(tmp) / "approvals.json", lambda *_: True)
            self.assertEqual(found, {})
            self.assertTrue(any("multiple Python entry points" in err for err in errors))
            self.assertTrue(any("no supported MCP entry point" in err for err in errors))

    def test_manifest_cwd_validation_and_bridge_propagation(self):
        with tempfile.TemporaryDirectory() as tmp:
            mods_dir = Path(tmp) / "mods"
            ok_mod = mods_dir / "subcwd"
            (ok_mod / "work").mkdir(parents=True)
            (ok_mod / "mod.json").write_text(
                json.dumps({"enabled": True, "command": "server.py", "cwd": "work"}),
                encoding="utf-8",
            )
            (ok_mod / "server.py").write_text("print('ok')\n", encoding="utf-8")

            bad_mod = mods_dir / "escape_cwd"
            bad_mod.mkdir(parents=True)
            (bad_mod / "mod.json").write_text(
                json.dumps({"enabled": True, "command": "server.py", "cwd": ".."}),
                encoding="utf-8",
            )
            (bad_mod / "server.py").write_text("print('ok')\n", encoding="utf-8")

            cfg_path = Path(tmp) / "config.json"
            cfg_path.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
            manager = bridge.MCPManager(cfg_path, mods_dir, lambda *_: True, mod_error_notify=None)
            manager.load_config()

            self.assertEqual(set(manager.clients), {"subcwd"})
            self.assertEqual(Path(manager.specs["subcwd"]["cwd"]), (ok_mod / "work").resolve())
            self.assertEqual(Path(manager.clients["subcwd"].cwd), (ok_mod / "work").resolve())
            self.assertTrue(any("escape_cwd" in err and "cwd directory" in err for err in manager.mod_errors))

    def test_approval_prompt_includes_origin_command_cwd_and_change_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            mods_dir = Path(tmp) / "mods"
            mod = mods_dir / "auto_demo"
            mod.mkdir(parents=True)
            (mod / "server.py").write_text("print('v1')\n", encoding="utf-8")
            approvals = Path(tmp) / "approvals.json"
            seen: list[tuple[str, str | None]] = []

            def approve(mod_id, folder, digest, *, spec=None, previous_digest=None):
                prompt = mod_loader.format_approval_prompt(
                    mod_id, folder, digest, spec=spec, previous_digest=previous_digest
                )
                seen.append((prompt, previous_digest))
                return True

            found, errors = mod_loader.discover_active_mods(mods_dir, approvals, approve)
            self.assertEqual(errors, [])
            self.assertIn("auto_demo", found)
            self.assertIsNone(seen[0][1])
            self.assertIn("Mod nuevo", seen[0][0])
            self.assertIn("autodeteccion", seen[0][0])
            self.assertIn("Comando:", seen[0][0])
            self.assertIn("Directorio de trabajo:", seen[0][0])

            (mod / "server.py").write_text("print('v2')\n", encoding="utf-8")
            found, errors = mod_loader.discover_active_mods(mods_dir, approvals, approve)
            self.assertEqual(errors, [])
            self.assertIsNotNone(seen[1][1])
            self.assertIn("Mod modificado", seen[1][0])

    def test_digest_ignores_large_node_modules_and_venv(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = Path(tmp) / "heavy_mod"
            (mod / "node_modules" / "pkg").mkdir(parents=True)
            (mod / ".venv" / "Lib").mkdir(parents=True)
            (mod / "package.json").write_text('{"name": "heavy", "main": "index.js"}\n', encoding="utf-8")
            (mod / "index.js").write_text("console.log(1)\n", encoding="utf-8")
            # Create > 600 files inside node_modules to verify os.walk prunes it cleanly.
            for idx in range(620):
                (mod / "node_modules" / "pkg" / f"f_{idx}.js").write_text("x", encoding="utf-8")
            (mod / ".venv" / "Lib" / "site.py").write_text("x", encoding="utf-8")

            d1 = mod_loader.mod_digest(mod)
            (mod / "node_modules" / "pkg" / "extra.js").write_text("ignored", encoding="utf-8")
            self.assertEqual(mod_loader.mod_digest(mod), d1)

            (mod / "package.json").write_text('{"name": "heavy", "main": "index.js", "version": "2"}\n', encoding="utf-8")
            self.assertNotEqual(mod_loader.mod_digest(mod), d1)

    def test_autodetects_chrrxs_robloxstudio_mcp_monorepo_unbuilt_and_built(self):
        with tempfile.TemporaryDirectory() as tmp:
            mods_dir = Path(tmp) / "mods"
            approvals = Path(tmp) / "approvals.json"
            repo = mods_dir / "robloxstudio-mcp-main"
            (repo / "packages" / "core").mkdir(parents=True)
            (repo / "packages" / "robloxstudio-mcp" / "src").mkdir(parents=True)
            (repo / "packages" / "robloxstudio-mcp-inspector" / "src").mkdir(parents=True)

            (repo / "package.json").write_text(
                json.dumps({
                    "name": "robloxstudio-mcp-monorepo",
                    "private": True,
                    "workspaces": ["packages/*"],
                    "scripts": {"build": "npm run build --workspaces"},
                }),
                encoding="utf-8",
            )
            (repo / "packages" / "core" / "package.json").write_text(
                json.dumps({"name": "@chrrxs/core", "private": True, "main": "dist/index.js"}),
                encoding="utf-8",
            )
            (repo / "packages" / "robloxstudio-mcp-inspector" / "package.json").write_text(
                json.dumps({
                    "name": "@chrrxs/robloxstudio-mcp-inspector",
                    "bin": {"robloxstudio-mcp-inspector": "dist/index.js"},
                    "main": "dist/index.js",
                }),
                encoding="utf-8",
            )
            (repo / "packages" / "robloxstudio-mcp" / "package.json").write_text(
                json.dumps({
                    "name": "@chrrxs/robloxstudio-mcp",
                    "bin": {"robloxstudio-mcp": "dist/index.js"},
                    "main": "dist/index.js",
                    "dependencies": {"@modelcontextprotocol/sdk": "^1.0.0"},
                }),
                encoding="utf-8",
            )
            (repo / "packages" / "robloxstudio-mcp" / "src" / "index.ts").write_text("// ts\n", encoding="utf-8")

            # 1. Fresh unbuilt clone: selects primary package (not core or inspector) and sets npm bootstrap.
            found, errors = mod_loader.discover_active_mods(mods_dir, approvals, lambda *_: True)
            self.assertEqual(errors, [])
            spec = found["robloxstudio-mcp-main"]
            expected_pkg = (repo / "packages" / "robloxstudio-mcp").resolve()
            self.assertEqual(spec.command, "node")
            self.assertEqual(spec.args, [str(expected_pkg / "dist" / "index.js")])
            self.assertEqual(spec.cwd, expected_pkg)
            self.assertEqual(len(spec.bootstrap), 2)
            self.assertEqual(spec.bootstrap[0][0], "npm")
            self.assertEqual(spec.bootstrap[1], ("npm", "run", "build"))
            self.assertEqual(spec.bootstrap_cwd, repo)

            # 2. Once built with node_modules installed: no bootstrap needed.
            (repo / "node_modules").mkdir()
            (repo / "packages" / "robloxstudio-mcp" / "dist").mkdir()
            (repo / "packages" / "robloxstudio-mcp" / "dist" / "index.js").write_text("console.log('mcp')\n", encoding="utf-8")
            found2, errors2 = mod_loader.discover_active_mods(mods_dir, approvals, lambda *_: True)
            self.assertEqual(errors2, [])
            spec2 = found2["robloxstudio-mcp-main"]
            self.assertEqual(spec2.bootstrap, ())
            self.assertEqual(spec2.command, "node")
            self.assertEqual(spec2.args, [str(expected_pkg / "dist" / "index.js")])

    def test_autodetects_coding_solo_godot_mcp_and_propagates_godot_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            mods_dir = Path(tmp) / "mods"
            approvals = Path(tmp) / "approvals.json"
            fake_godot = Path(tmp) / "Godot_v4.exe"
            fake_godot.write_text("stub", encoding="utf-8")

            repo = mods_dir / "godot-mcp"
            (repo / "src").mkdir(parents=True)
            (repo / "package.json").write_text(
                json.dumps({
                    "name": "@coding-solo/godot-mcp",
                    "bin": {"godot-mcp": "build/index.js"},
                    "main": "build/index.js",
                    "scripts": {"build": "tsc"},
                    "dependencies": {"@modelcontextprotocol/sdk": "^1.0.0"},
                }),
                encoding="utf-8",
            )
            (repo / "src" / "index.ts").write_text("// godot mcp\n", encoding="utf-8")

            with mock.patch.dict(os.environ, {"ZS_GODOT_EXE": str(fake_godot)}, clear=False):
                os.environ.pop("GODOT_PATH", None)
                found, errors = mod_loader.discover_active_mods(mods_dir, approvals, lambda *_: True)
            self.assertEqual(errors, [])
            spec = found["godot-mcp"]
            self.assertEqual(spec.command, "node")
            self.assertEqual(spec.args, [str((repo / "build" / "index.js").resolve())])
            self.assertEqual(spec.env.get("GODOT_PATH"), str(fake_godot))
            self.assertEqual(len(spec.bootstrap), 2)

    def test_autodetects_coplaydev_unity_mcp_server_pyproject_with_stdio(self):
        with tempfile.TemporaryDirectory() as tmp:
            mods_dir = Path(tmp) / "mods"
            approvals = Path(tmp) / "approvals.json"
            repo = mods_dir / "unity-mcp"
            (repo / "MCPForUnity" / "Editor").mkdir(parents=True)
            (repo / "MCPForUnity" / "Editor" / "Bridge.cs").write_text("// csharp\n", encoding="utf-8")
            server_dir = repo / "Server"
            (server_dir / "src").mkdir(parents=True)
            (server_dir / "pyproject.toml").write_text(
                '[project]\n'
                'name = "mcpforunityserver"\n'
                'version = "1.0.0"\n'
                'dependencies = ["fastmcp>=2.0.0", "mcp>=1.0.0"]\n\n'
                '[project.scripts]\n'
                'mcp-for-unity = "main:main"\n',
                encoding="utf-8",
            )
            (server_dir / "src" / "main.py").write_text("def main():\n    return 0\n", encoding="utf-8")

            # Case A: uv available on system -> uses `uv run --directory <Server> mcp-for-unity --transport stdio`.
            with mock.patch.object(mod_loader, "find_external_tool", side_effect=lambda name: r"C:\Tools\uv.exe" if name == "uv" else None):
                found, errors = mod_loader.discover_active_mods(mods_dir, approvals, lambda *_: True)
            self.assertEqual(errors, [])
            spec_uv = found["unity-mcp"]
            self.assertEqual(spec_uv.command, r"C:\Tools\uv.exe")
            self.assertEqual(
                spec_uv.args,
                ["run", "--directory", str(server_dir.resolve()), "mcp-for-unity", "--transport", "stdio"],
            )
            self.assertEqual(spec_uv.cwd, server_dir.resolve())

            # Case B: pre-existing local Server/.venv -> uses console script directly with --transport stdio.
            bin_dir = server_dir / ".venv" / ("Scripts" if os.name == "nt" else "bin")
            bin_dir.mkdir(parents=True)
            entry_exe = bin_dir / ("mcp-for-unity.exe" if os.name == "nt" else "mcp-for-unity")
            entry_exe.write_text("stub", encoding="utf-8")
            found_venv, errors_venv = mod_loader.discover_active_mods(mods_dir, approvals, lambda *_: True)
            self.assertEqual(errors_venv, [])
            spec_venv = found_venv["unity-mcp"]
            self.assertEqual(Path(spec_venv.command), entry_exe.resolve())
            self.assertEqual(spec_venv.args, ["--transport", "stdio"])
            self.assertEqual(spec_venv.cwd, server_dir.resolve())

    def test_manifest_supports_npx_uvx_and_mcpservers_wrapper(self):
        with tempfile.TemporaryDirectory() as tmp:
            mods_dir = Path(tmp) / "mods"
            approvals = Path(tmp) / "approvals.json"

            r_mod = mods_dir / "RobloxStudio-MCP"
            r_mod.mkdir(parents=True)
            (r_mod / "mod.json").write_text(
                json.dumps({
                    "enabled": True,
                    "command": "npx",
                    "args": ["-y", "@chrrxs/robloxstudio-mcp@latest"],
                }),
                encoding="utf-8",
            )

            u_mod = mods_dir / "Unity-UVX"
            u_mod.mkdir(parents=True)
            (u_mod / "mod.json").write_text(
                json.dumps({
                    "mcpServers": {
                        "UnityMCP": {
                            "command": "uvx",
                            "args": ["--from", "mcpforunityserver", "mcp-for-unity", "--transport", "stdio"],
                        }
                    }
                }),
                encoding="utf-8",
            )

            found, errors = mod_loader.discover_active_mods(mods_dir, approvals, lambda *_: True)
            self.assertEqual(errors, [])
            self.assertEqual(set(found), {"robloxstudio-mcp", "unity-uvx"})
            self.assertEqual(found["robloxstudio-mcp"].command, "npx")
            self.assertEqual(found["unity-uvx"].command, "uvx")
            self.assertIn("--transport", found["unity-uvx"].args)

    def test_bridge_venv_selection_bootstrap_digest_refresh_and_spaced_bat(self):
        with tempfile.TemporaryDirectory(prefix="zs mod space ") as tmp:
            base = Path(tmp)
            # 1. Verify _select_python_for_script prefers local .venv Python over sys.executable.
            mod_root = base / "py_mod"
            venv_bin = mod_root / ".venv" / ("Scripts" if os.name == "nt" else "bin")
            venv_bin.mkdir(parents=True)
            fake_py = venv_bin / ("python.exe" if os.name == "nt" else "python")
            fake_py.write_text("stub", encoding="utf-8")
            script = mod_root / "server.py"
            script.write_text("print('ok')\n", encoding="utf-8")
            chosen = bridge._select_python_for_script(str(script), str(mod_root), mod_folder=str(mod_root))
            self.assertEqual(Path(chosen).resolve(), fake_py.resolve())

            # 2. Verify bootstrap runs after approval, refreshes post-build digest, and launches MCP server.
            mods_dir = base / "mods"
            approvals = base / "approvals.json"
            b_mod = mods_dir / "boot_demo"
            b_mod.mkdir(parents=True)
            (b_mod / "mcp_echo.py").write_text(
                "import json, sys\n"
                "for line in sys.stdin:\n"
                "    msg = json.loads(line)\n"
                "    mid = msg.get('id')\n"
                "    if mid is None:\n"
                "        continue\n"
                "    if msg.get('method') == 'initialize':\n"
                "        res = {'protocolVersion': '2024-11-05', 'capabilities': {}, 'serverInfo': {'name': 'b', 'version': '1'}}\n"
                "    elif msg.get('method') == 'tools/list':\n"
                "        res = {'tools': [{'name': 'boot_ping', 'description': 'ok', 'inputSchema': {'type': 'object'}}]}\n"
                "    else:\n"
                "        res = {'content': [{'type': 'text', 'text': 'pong'}]}\n"
                "    sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': res}) + '\\n')\n"
                "    sys.stdout.flush()\n",
                encoding="utf-8",
            )
            (b_mod / "mod.json").write_text(
                json.dumps({"enabled": True, "command": "mcp_echo.py"}),
                encoding="utf-8",
            )
            found, errors = mod_loader.discover_active_mods(mods_dir, approvals, lambda *_: True)
            self.assertEqual(errors, [])

            # Attach a bootstrap step that generates build_artifact.txt (simulating `npm run build`).
            gen_code = "from pathlib import Path; Path('build_artifact.txt').write_text('built', encoding='utf-8')"
            client = bridge.MCPClient(
                "boot_demo",
                found["boot_demo"].command,
                [],
                cwd=str(b_mod),
                bootstrap=((sys.executable, "-c", gen_code),),
                bootstrap_cwd=str(b_mod),
                mod_folder=str(b_mod),
                approval_path=str(approvals),
            )
            try:
                client.start()
                self.assertTrue((b_mod / "build_artifact.txt").is_file())
                self.assertEqual([t["name"] for t in client.tools_cache], ["boot_ping"])
            finally:
                client.stop()

            # Post-build digest was refreshed -> next scan does NOT re-prompt.
            found_after, errors_after = mod_loader.discover_active_mods(mods_dir, approvals, lambda *_: False)
            self.assertEqual(errors_after, [])
            self.assertIn("boot_demo", found_after)

            # Tampering with the built artifact afterwards MUST invalidate approval.
            (b_mod / "build_artifact.txt").write_text("tampered", encoding="utf-8")
            found_tampered, errors_tampered = mod_loader.discover_active_mods(mods_dir, approvals, lambda *_: False)
            self.assertEqual(found_tampered, {})
            self.assertTrue(any("not approved" in e for e in errors_tampered))

            # 3. On Windows, verify .bat wrapper inside a path with spaces + argument with spaces works end-to-end.
            if os.name == "nt":
                bat_path = b_mod / "run with space.bat"
                bat_path.write_bytes(
                    f'@echo off\r\n"{sys.executable}" "%~dp0mcp_echo.py" "%~1"\r\n'.encode("utf-8")
                )
                bat_client = bridge.MCPClient(
                    "spaced_bat",
                    str(bat_path),
                    ["arg with spaces"],
                    cwd=str(b_mod),
                )
                try:
                    bat_client.start()
                    self.assertEqual([t["name"] for t in bat_client.tools_cache], ["boot_ping"])
                finally:
                    bat_client.stop()

    def test_parse_github_repo_url_validation(self):
        self.assertEqual(
            mod_loader.parse_github_repo_url("https://github.com/Chrrxs/robloxstudio-mcp"),
            ("Chrrxs", "robloxstudio-mcp", None),
        )
        self.assertEqual(
            mod_loader.parse_github_repo_url("https://github.com/Coding-Solo/godot-mcp.git"),
            ("Coding-Solo", "godot-mcp", None),
        )
        self.assertEqual(
            mod_loader.parse_github_repo_url("https://github.com/CoplayDev/unity-mcp/tree/release/1.0"),
            ("CoplayDev", "unity-mcp", "release/1.0"),
        )
        self.assertEqual(
            mod_loader.parse_github_repo_url("CoplayDev/unity-mcp"),
            ("CoplayDev", "unity-mcp", None),
        )
        self.assertIsNone(mod_loader.parse_github_repo_url("CoplayDev/unity-mcp", allow_shorthand=False))
        for bad in (
            "http://github.com/owner/repo",
            "https://evil.example/owner/repo",
            "https://user:pass@github.com/owner/repo",
            "https://github.com/owner/repo?token=1",
            "https://github.com/owner/repo/tree/../main",
            "https://github.com/-owner/repo",
            "--upload-pack=evil/repo",
        ):
            self.assertIsNone(mod_loader.parse_github_repo_url(bad), bad)

    def test_extract_github_zip_safely_and_rejects_traversal_or_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            ok_zip = base / "ok.zip"
            with zipfile.ZipFile(ok_zip, "w") as zf:
                zf.writestr("Coding-Solo-godot-mcp-abc123/package.json", '{"name": "godot-mcp", "main": "build/index.js"}')
                zf.writestr("Coding-Solo-godot-mcp-abc123/build/index.js", "console.log('ok')\n")
            dest = base / "extracted"
            mod_loader._extract_github_zip_safely(ok_zip, dest)
            self.assertTrue((dest / "package.json").is_file())
            self.assertTrue((dest / "build" / "index.js").is_file())

            slip_zip = base / "slip.zip"
            with zipfile.ZipFile(slip_zip, "w") as zf:
                zf.writestr("repo-sha/../../evil.txt", "pwn")
            with self.assertRaisesRegex(ValueError, "path traversal"):
                mod_loader._extract_github_zip_safely(slip_zip, base / "slip_out")

            link_zip = base / "link.zip"
            with zipfile.ZipFile(link_zip, "w") as zf:
                info = zipfile.ZipInfo("repo-sha/badlink")
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                zf.writestr(info, "/etc/passwd")
            with self.assertRaisesRegex(ValueError, "symlinks"):
                mod_loader._extract_github_zip_safely(link_zip, base / "link_out")

    def test_github_manifest_requires_two_stage_approval_and_non_github_url_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            mods_dir = base / "mods"
            approvals = base / "approvals.json"

            # Non-GitHub URL stays rejected as unsupported URL mod.
            http_mod = mods_dir / "remote_http"
            http_mod.mkdir(parents=True)
            (http_mod / "mod.json").write_text(
                json.dumps({"enabled": True, "url": "https://example.com/mcp"}),
                encoding="utf-8",
            )

            # GitHub mod manifest.
            gh_mod = mods_dir / "godot_gh"
            gh_mod.mkdir(parents=True)
            (gh_mod / "mod.json").write_text(
                json.dumps({
                    "enabled": True,
                    "github": "https://github.com/Coding-Solo/godot-mcp",
                    "env": {"GODOT_PATH": "C:\\Godot\\godot.exe"},
                }),
                encoding="utf-8",
            )

            # Build a fake zipball response so no network call occurs.
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr(
                    "Coding-Solo-godot-mcp-deadbeef/package.json",
                    json.dumps({"name": "@coding-solo/godot-mcp", "bin": {"godot-mcp": "build/index.js"}}),
                )
                zf.writestr("Coding-Solo-godot-mcp-deadbeef/build/index.js", "console.log('godot')\n")
            zip_bytes = buf.getvalue()

            def _fake_download(owner, repo, ref, stage_dir):
                zpath = stage_dir.parent / "dl.zip"
                zpath.write_bytes(zip_bytes)
                mod_loader._extract_github_zip_safely(zpath, stage_dir)

            # 1. Declining download leaves repo/ absent and is not treated as damaged mod error.
            found, errors = mod_loader.discover_active_mods(mods_dir, approvals, lambda *_: False)
            self.assertEqual(found, {})
            self.assertFalse((gh_mod / "repo").exists())
            self.assertTrue(any("remote_http" in e and "URL mods are not supported" in e for e in errors))
            self.assertTrue(any("godot_gh: not approved" in e for e in errors))

            # 2. Approving executes download approval first, then code approval with SHA-256.
            stages: list[tuple[str, str]] = []

            def _approve_and_record(mod_id, folder, digest, *, spec=None, previous_digest=None):
                prompt = mod_loader.format_approval_prompt(
                    mod_id, folder, digest, spec=spec, previous_digest=previous_digest
                )
                stages.append((spec.source if spec else "", prompt))
                return True

            with (
                mock.patch.object(mod_loader, "find_external_tool", return_value=None),
                mock.patch.object(mod_loader, "_download_github_zipball", side_effect=_fake_download),
            ):
                found, errors = mod_loader.discover_active_mods(mods_dir, approvals, _approve_and_record)

            self.assertIn("godot_gh", found)
            spec = found["godot_gh"]
            self.assertEqual(spec.source, "github")
            self.assertEqual(spec.command, "node")
            self.assertEqual(spec.args, [str((gh_mod / "repo" / "build" / "index.js").resolve())])
            self.assertEqual(spec.env.get("GODOT_PATH"), "C:\\Godot\\godot.exe")
            self.assertEqual([s[0] for s in stages], ["github-download", "github"])
            self.assertIn("Descarga pendiente desde GitHub", stages[0][1])
            self.assertIn("https://github.com/Coding-Solo/godot-mcp", stages[0][1])

            # 3. Subsequent scan does not re-download or re-prompt.
            found2, errors2 = mod_loader.discover_active_mods(mods_dir, approvals, lambda *_: False)
            self.assertIn("godot_gh", found2)
            self.assertFalse(any("godot_gh" in e for e in errors2))

            # 4. CLI install (--zip) + list work end-to-end without network.
            with (
                mock.patch.object(mod_loader, "_download_github_zipball", side_effect=_fake_download),
                mock.patch("sys.stdout", new_callable=io.StringIO) as out,
            ):
                rc = mod_loader.main([
                    "install",
                    "https://github.com/Coding-Solo/godot-mcp",
                    "--name",
                    "godot-cli",
                    "--mods-dir",
                    str(mods_dir),
                    "--zip",
                ])
                self.assertEqual(rc, 0)
                self.assertTrue((mods_dir / "godot-cli" / "build" / "index.js").is_file())
                rc_list = mod_loader.main(["list", "--mods-dir", str(mods_dir)])
                self.assertEqual(rc_list, 0)
                listing = out.getvalue()
                self.assertIn("godot-cli: autodetect", listing)
                self.assertIn("godot_gh: github https://github.com/Coding-Solo/godot-mcp (downloaded)", listing)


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
