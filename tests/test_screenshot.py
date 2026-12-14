"""pc_screenshot: nunca captura sin permiso. No abre ventanas ni captura la pantalla."""
from __future__ import annotations

import base64
import struct
import sys
import unittest
import zlib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pc_agent_mcp as mcp  # noqa: E402

ASK = "_ask_user_screenshot_permission"
GRAB = "_capture_screen_bgra"


class ScreenshotTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(mcp.CFG, {"allow_screenshot": True})
        patcher.start()
        self.addCleanup(patcher.stop)

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_refusal_captures_nothing(self):
        with mock.patch.object(mcp, ASK, return_value=False), mock.patch.object(mcp, GRAB) as grab:
            with self.assertRaisesRegex(PermissionError, "Nothing was captured"):
                mcp.tool_screenshot({"reason": "x"})
        grab.assert_not_called()

    def test_disabled_does_not_even_ask(self):
        with mock.patch.dict(mcp.CFG, {"allow_screenshot": False}), mock.patch.object(mcp, ASK) as ask:
            with self.assertRaises(PermissionError):
                mcp.tool_screenshot({"reason": "x"})
        ask.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_accepted_returns_png_block(self):
        pixel = bytes([10, 20, 30, 255])  # BGRA
        with mock.patch.object(mcp, ASK, return_value=True), \
             mock.patch.object(mcp, GRAB, return_value=(2, 1, pixel * 2)), \
             mock.patch.object(mcp.time, "sleep"):
            block = mcp.tool_screenshot({"reason": "x"})["_mcp_content"][1]
        data = base64.b64decode(block["data"])
        self.assertEqual(block["mimeType"], "image/png")
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack(">II", data[16:24]), (2, 1))
        idat = data.index(b"IDAT")
        length = struct.unpack(">I", data[idat - 4:idat])[0]
        rows = zlib.decompress(data[idat + 4:idat + 4 + length])
        self.assertEqual(rows, b"\x00" + bytes([30, 20, 10]) * 2)

    def test_deny_mode_refuses_without_a_window(self):
        with mock.patch.dict("os.environ", {"ZS_PC_OUTSIDE_PROMPT_MODE": "deny"}):
            self.assertFalse(mcp._ask_user_screenshot_permission("x", "tu pantalla", 2))

    def test_tool_is_registered(self):
        self.assertIn("pc_screenshot", mcp.TOOL_HANDLERS)
        tool = next(t for t in mcp.TOOLS if t["name"] == "pc_screenshot")
        self.assertFalse(tool["annotations"]["readOnlyHint"])


if __name__ == "__main__":
    unittest.main()
