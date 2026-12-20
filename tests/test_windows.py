"""Herramientas de ventanas: nunca capturan sin permiso ni fuera de los programas fijados.

No abren ventanas ni capturan la pantalla: usan ventanas falsas y simulan la API."""
from __future__ import annotations

import base64
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pc_agent_mcp as mcp  # noqa: E402
import window_tools as wt  # noqa: E402

LIST = "_open_windows"
ASK = "_ask_user_window_permission"
GRAB = "capture_window_bgra"


def win(hwnd, title, proc, pid=100, rect=(0, 0, 800, 600), minimized=False, blocked=False):
    exe = f"C:\\Apps\\{proc}"
    return {"hwnd": hwnd, "pid": pid, "proc": proc, "exe": exe, "title": title,
            "rect": rect, "minimized": minimized, "blocked": blocked}


VISUALIZE = win(1, "SOLIDWORKS Visualize 2024 - modelo.svpj", "Visualize.exe", 10)
SOLIDWORKS = win(2, "SOLIDWORKS 2024 - pieza", "SLDWORKS.exe", 20)
KEEPASS = win(3, "KeePass - claves", "KeePass.exe", 30, blocked=True)
BLOCKS = (VISUALIZE, SOLIDWORKS, KEEPASS)


def fake_shot(**extra):
    shot = {"width": 2, "height": 1, "bgra": bytes([10, 20, 30, 255]) * 2,
            "method": "PrintWindow", "black_ratio": 0.0, "note": ""}
    shot.update(extra)
    return shot


class WindowToolsBase(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(mcp.CFG, {"allow_window_capture": True, "max_window_targets": 5,
                                            "window_blocked_processes": ["keepass"]})
        patcher.start()
        self.addCleanup(patcher.stop)
        mcp._WINDOW_TARGETS.clear()
        self.addCleanup(mcp._WINDOW_TARGETS.clear)
        os_patch = mock.patch.object(mcp.os, "name", "nt")
        os_patch.start()
        self.addCleanup(os_patch.stop)
        self.windows = list(BLOCKS)
        list_patch = mock.patch.object(mcp, LIST, side_effect=lambda: list(self.windows))
        list_patch.start()
        self.addCleanup(list_patch.stop)


class MatchingTests(unittest.TestCase):
    def test_process_key_uses_pid_when_windows_hides_the_process_name(self):
        unknown_a = win(11, "Aplicacion A", "", 101)
        unknown_b = win(12, "Aplicacion B", "", 102)
        unknown_a["exe"] = unknown_b["exe"] = ""
        self.assertEqual(wt.process_key(unknown_a), "pid:101")
        self.assertNotEqual(wt.process_key(unknown_a), wt.process_key(unknown_b))

    def test_match_needs_all_words_in_title_or_process(self):
        self.assertEqual(wt.match_windows(list(BLOCKS), "solidworks visualize"), [VISUALIZE])
        self.assertEqual(wt.match_windows(list(BLOCKS), "sldworks"), [SOLIDWORKS])
        self.assertEqual(wt.match_windows(list(BLOCKS), "   "), [])

    def test_is_blocked_uses_process_name_without_exe(self):
        self.assertTrue(wt.is_blocked("KeePassXC.exe", ["keepass"]))
        self.assertFalse(wt.is_blocked("Visualize.exe", ["keepass"]))

    def test_resolve_prefers_visible_then_matching_then_larger(self):
        entry = {"key": wt.process_key(VISUALIZE), "query": "visualize"}
        small = win(4, "Visualize - dialogo", "Visualize.exe", 10, rect=(0, 0, 100, 100))
        hidden = win(5, "Visualize 2024", "Visualize.exe", 10, rect=(0, 0, 900, 900), minimized=True)
        self.assertEqual(wt.resolve_window(entry, [hidden, small, VISUALIZE])["hwnd"], VISUALIZE["hwnd"])
        self.assertEqual(wt.resolve_window(entry, [hidden, small], "dialogo")["hwnd"], 4)
        self.assertIsNone(wt.resolve_window(entry, [SOLIDWORKS]))

    def test_covering_windows_are_the_ones_above_that_overlap(self):
        top = win(9, "Otra", "otra.exe", rect=(700, 500, 900, 700))
        far = win(8, "Lejos", "lejos.exe", rect=(2000, 0, 2100, 100))
        below = win(7, "Debajo", "debajo.exe", rect=(0, 0, 800, 600))
        got = wt.covering_windows(VISUALIZE, [far, top, VISUALIZE, below])
        self.assertEqual([w["hwnd"] for w in got], [9])


class ProcessListTests(WindowToolsBase):
    def test_protected_programs_are_hidden_and_counted(self):
        text = mcp.tool_processes({})
        self.assertIn("Visualize.exe", text)
        self.assertNotIn("KeePass", text)
        self.assertIn("1 window(s) of protected programs", text)

    def test_filter(self):
        text = mcp.tool_processes({"filter": "sldworks"})
        self.assertIn("SLDWORKS.exe", text)
        self.assertNotIn("Visualize.exe", text)


class TargetTests(WindowToolsBase):
    def test_add_finds_program_by_name_and_lists_it(self):
        out = mcp.tool_target_add({"name": "SOLIDWORKS Visualize 2024"})
        self.assertIn("Visualize.exe", out)
        self.assertIn("Visualize.exe: open", mcp.tool_target_list({}))

    def test_several_programs_can_be_fixed_and_dropped_one_by_one(self):
        mcp.tool_target_add({"name": "visualize"})
        mcp.tool_target_add({"name": "sldworks"})
        self.assertEqual(len(mcp._WINDOW_TARGETS.items()), 2)
        mcp.tool_target_remove({"name": "visualize"})
        self.assertEqual([t["proc"] for t in mcp._WINDOW_TARGETS.items()], ["SLDWORKS.exe"])
        self.assertIn("Dropped 1", mcp.tool_target_clear({}))

    def test_not_open_says_so(self):
        with self.assertRaisesRegex(ValueError, "no open program matches"):
            mcp.tool_target_add({"name": "photoshop"})

    def test_ambiguous_name_lists_options_and_fixes_nothing(self):
        with self.assertRaisesRegex(ValueError, "2 different programs"):
            mcp.tool_target_add({"name": "solidworks"})
        self.assertEqual(mcp._WINDOW_TARGETS.items(), [])

    def test_protected_program_cannot_be_fixed(self):
        with self.assertRaises(PermissionError):
            mcp.tool_target_add({"name": "keepass"})

    def test_limit_of_targets(self):
        with mock.patch.dict(mcp.CFG, {"max_window_targets": 1}):
            mcp.tool_target_add({"name": "visualize"})
            with self.assertRaisesRegex(ValueError, "limit 1"):
                mcp.tool_target_add({"name": "sldworks"})

    def test_same_program_twice_is_not_duplicated(self):
        mcp.tool_target_add({"name": "visualize"})
        self.assertIn("Already fixed", mcp.tool_target_add({"name": "visualize 2024"}))
        self.assertEqual(len(mcp._WINDOW_TARGETS.items()), 1)


class CaptureTests(WindowToolsBase):
    def test_nothing_fixed_means_no_question_and_no_capture(self):
        with mock.patch.object(mcp, ASK) as ask, mock.patch.object(wt, GRAB) as grab:
            with self.assertRaisesRegex(ValueError, "no program is fixed"):
                mcp.tool_window_capture({"reason": "x"})
        ask.assert_not_called()
        grab.assert_not_called()

    def test_only_fixed_programs_can_be_chosen(self):
        mcp.tool_target_add({"name": "visualize"})
        with mock.patch.object(mcp, ASK) as ask, mock.patch.object(wt, GRAB) as grab:
            with self.assertRaisesRegex(ValueError, "matches no fixed program"):
                mcp.tool_window_capture({"reason": "x", "name": "sldworks"})
        ask.assert_not_called()
        grab.assert_not_called()

    def test_several_fixed_programs_need_a_name(self):
        mcp.tool_target_add({"name": "visualize"})
        mcp.tool_target_add({"name": "sldworks"})
        with self.assertRaisesRegex(ValueError, "pass 'name'"):
            mcp.tool_window_capture({"reason": "x"})

    def test_refusal_captures_nothing(self):
        mcp.tool_target_add({"name": "visualize"})
        with mock.patch.object(mcp, ASK, return_value=False), mock.patch.object(wt, GRAB) as grab:
            with self.assertRaisesRegex(PermissionError, "Nothing was captured"):
                mcp.tool_window_capture({"reason": "x"})
        grab.assert_not_called()

    def test_disabled_does_not_even_ask(self):
        with mock.patch.dict(mcp.CFG, {"allow_window_capture": False}), \
             mock.patch.object(mcp, ASK) as ask:
            for call in (mcp.tool_processes, mcp.tool_target_add, mcp.tool_window_capture,
                         mcp.tool_window_text):
                with self.assertRaises(PermissionError):
                    call({"name": "visualize", "reason": "x"})
        ask.assert_not_called()

    def test_minimized_window_is_not_restored(self):
        mcp.tool_target_add({"name": "visualize"})
        self.windows[0] = dict(VISUALIZE, minimized=True)
        with mock.patch.object(mcp, ASK) as ask, mock.patch.object(wt, GRAB) as grab:
            with self.assertRaisesRegex(ValueError, "minimized"):
                mcp.tool_window_capture({"reason": "x"})
        ask.assert_not_called()
        grab.assert_not_called()

    def test_closed_program_is_reported(self):
        mcp.tool_target_add({"name": "visualize"})
        self.windows = [SOLIDWORKS]
        with self.assertRaisesRegex(ValueError, "no open window"):
            mcp.tool_window_capture({"reason": "x"})

    def test_accepted_returns_png_block_of_that_window(self):
        mcp.tool_target_add({"name": "visualize"})
        with mock.patch.object(mcp, ASK, return_value=True) as ask, \
             mock.patch.object(wt, GRAB, return_value=fake_shot()) as grab, \
             mock.patch.object(mcp.time, "sleep"):
            result = mcp.tool_window_capture({"reason": "x"})
        grab.assert_called_once()
        self.assertEqual(grab.call_args.args[0], VISUALIZE["hwnd"])
        ask.assert_called_once()
        block = result["_mcp_content"][1]
        data = base64.b64decode(block["data"])
        self.assertEqual(block["mimeType"], "image/png")
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")

    def test_screen_copy_is_not_allowed_when_another_window_covers_it(self):
        self.windows = [win(9, "Tapa", "tapa.exe", rect=(100, 100, 300, 300)), VISUALIZE]
        mcp.tool_target_add({"name": "visualize"})
        with mock.patch.object(mcp, ASK, return_value=True), \
             mock.patch.object(wt, GRAB, return_value=fake_shot()) as grab, \
             mock.patch.object(mcp.time, "sleep"):
            mcp.tool_window_capture({"reason": "x"})
        self.assertIs(grab.call_args.kwargs["screen_fallback"], False)

    def test_text_returns_only_text_and_keeps_it_out_of_the_summary(self):
        mcp.tool_target_add({"name": "visualize"})
        with mock.patch.object(mcp, ASK, return_value=True), \
             mock.patch.object(wt, GRAB, return_value=fake_shot()), \
             mock.patch.object(wt, "ocr_png", return_value="secreto 123") as ocr, \
             mock.patch.object(mcp.time, "sleep"):
            result = mcp.tool_window_text({"reason": "x", "language": "es"})
        self.assertEqual(ocr.call_args.args[1], "es")
        self.assertEqual([b["type"] for b in result["_mcp_content"]], ["text"])
        self.assertIn("secreto 123", result["_mcp_content"][0]["text"])
        self.assertNotIn("secreto", result["_summary"])


class OcrInputTests(unittest.TestCase):
    def test_bad_language_tag_is_rejected_before_running_anything(self):
        with mock.patch.object(wt.os, "name", "nt"), mock.patch.object(wt.subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "BCP-47"):
                wt.ocr_png(b"x", "es; calc")
        run.assert_not_called()

    def test_deny_mode_refuses_without_a_window(self):
        with mock.patch.dict("os.environ", {"ZS_PC_OUTSIDE_PROMPT_MODE": "deny"}):
            self.assertFalse(wt.ask_permission("claude", "x", "ver", "detalle", 1))

    def test_black_ratio(self):
        self.assertEqual(wt.black_ratio(bytes(16)), 1.0)
        self.assertEqual(wt.black_ratio(bytes([1, 2, 3, 255]) * 4), 0.0)


class RegistrationTests(unittest.TestCase):
    NAMES = ("pc_processes", "pc_target_add", "pc_target_remove", "pc_target_clear",
             "pc_target_list", "pc_window_capture", "pc_window_text")

    def test_tools_are_registered_and_annotated(self):
        for name in self.NAMES:
            self.assertIn(name, mcp.TOOL_HANDLERS)
            self.assertIn(name, [t["name"] for t in mcp.TOOLS])
        by_name = {t["name"]: t for t in mcp.TOOLS}
        self.assertTrue(by_name["pc_processes"]["annotations"]["readOnlyHint"])
        self.assertFalse(by_name["pc_window_capture"]["annotations"]["readOnlyHint"])
        self.assertFalse(by_name["pc_window_capture"]["annotations"]["destructiveHint"])

    def test_restricted_profile_turns_it_off(self):
        import json
        checked = 0
        for name in ("pc_agent_config.restricted.example.json", "pc_agent_config.restricted.json"):
            p = ROOT / name
            if not p.is_file():
                continue
            data = json.loads(p.read_text(encoding="utf-8-sig"))
            self.assertIs(data["allow_window_capture"], False, name)
            checked += 1
        self.assertGreaterEqual(checked, 1)


if __name__ == "__main__":
    unittest.main()
