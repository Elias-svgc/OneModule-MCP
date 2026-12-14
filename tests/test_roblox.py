"""Soporte de Roblox Studio en el puente, con un StudioMCP simulado."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bridge  # noqa: E402


def _tool(name, required, props):
    return {"name": name, "inputSchema": {"type": "object", "required": required,
                                          "properties": {p: {"type": "string"} for p in props}}}


TOOLS = [
    _tool("list_roblox_studios", [], []),
    _tool("execute_luau", ["code", "datamodel_type", "studio_id"], ["code", "datamodel_type", "studio_id"]),
    _tool("get_studio_state", ["studio_id"], ["studio_id"]),
]


class FakeStudio(bridge.MCPClient):
    def __init__(self, studios, is_error=False, text="ok"):
        super().__init__("roblox", "x", [])
        self.tools_cache = TOOLS
        self.studios = studios
        self.is_error = is_error
        self.text = text
        self.sent = []

    def is_alive(self):
        return True

    def _request(self, method, params, timeout):
        if params["name"] == "list_roblox_studios":
            body = json.dumps({"studios": self.studios})
            return {"result": {"content": [{"type": "text", "text": body}]}}
        self.sent.append(params)
        return {"result": {"content": [{"type": "text", "text": self.text}], "isError": self.is_error}}


def _manager(client):
    mgr = bridge.MCPManager()
    mgr.clients = {"roblox": client}
    mgr.rebuild_index()
    return mgr


ONE = [{"id": "a", "name": "Juego"}]
TWO = ONE + [{"id": "b", "name": "Otro"}]


class RobloxBridgeTests(unittest.TestCase):
    def test_fills_studio_and_datamodel(self):
        client = FakeStudio(ONE)
        _manager(client).call("execute_luau", {"code": "return 1"}, 5)
        self.assertEqual(client.sent[-1]["arguments"],
                         {"code": "return 1", "datamodel_type": "Edit", "studio_id": "a"})

    def test_keeps_explicit_datamodel(self):
        client = FakeStudio(ONE)
        _manager(client).call("execute_luau", {"code": "x", "datamodel_type": "Server"}, 5)
        self.assertEqual(client.sent[-1]["arguments"]["datamodel_type"], "Server")

    def test_no_studio_is_an_error(self):
        client = FakeStudio([])
        with self.assertRaisesRegex(RuntimeError, "No Roblox Studio instances are connected"):
            _manager(client).call("execute_luau", {"code": "x"}, 5)
        self.assertEqual(client.sent, [])

    def test_several_studios_ask_then_remember_per_tab(self):
        client = FakeStudio(TWO)
        mgr = _manager(client)
        with self.assertRaisesRegex(RuntimeError, "Several Roblox Studio"):
            mgr.call("execute_luau", {"code": "x"}, 5, tab_id=1)
        mgr.call("get_studio_state", {"studio_id": "b"}, 5, tab_id=1)
        mgr.call("execute_luau", {"code": "x"}, 5, tab_id=1)
        self.assertEqual(client.sent[-1]["arguments"]["studio_id"], "b")
        with self.assertRaises(RuntimeError):
            mgr.call("execute_luau", {"code": "x"}, 5, tab_id=2)
        mgr.release_tab(1)
        with self.assertRaises(RuntimeError):
            mgr.call("execute_luau", {"code": "x"}, 5, tab_id=1)

    def test_is_error_becomes_exception_without_internal_frames(self):
        client = FakeStudio(ONE, is_error=True,
                            text="user_x.ExecuteLuauTool:139: CommandExecution:54: Vector3 expected, got string")
        with self.assertRaisesRegex(RuntimeError, "^Vector3 expected, got string$"):
            _manager(client).call("execute_luau", {"code": "x"}, 5)

    def test_advertised_schema_marks_autofilled_params_optional(self):
        client = FakeStudio(ONE)
        tools = {t["name"]: t for t in _manager(client).list_tools()}
        self.assertEqual(tools["execute_luau"]["inputSchema"]["required"], ["code"])
        # the cache used to fill the arguments must stay untouched
        self.assertIn("studio_id", TOOLS[1]["inputSchema"]["required"])

    def test_other_servers_are_not_touched(self):
        client = FakeStudio(ONE, is_error=True, text="fallo")
        client.tools_cache = [_tool("pc_read", ["path"], ["path"])]
        result = _manager(client).call("pc_read", {"path": "a"}, 5)
        self.assertEqual(result["text"], "fallo")
        self.assertEqual(client.sent[-1]["arguments"], {"path": "a"})


if __name__ == "__main__":
    unittest.main()
