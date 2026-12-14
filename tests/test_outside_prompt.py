"""Todo cambio fuera de la carpeta designada debe pedir permiso.

No ejecuta ningun comando ni abre ventanas: la ventana se sustituye por un doble
y los comandos solo pasan por el detector.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pc_agent_mcp as mcp  # noqa: E402


class TestOutsidePrompt(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name).resolve()
        self.ws = self.base / "ws"
        (self.ws / "sub").mkdir(parents=True)
        saved = dict(mcp.CFG)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(lambda: (mcp.CFG.clear(), mcp.CFG.update(saved)))
        mcp.CFG.update(
            workspace=self.ws,
            allow_outside_workspace=True,
            prompt_outside_workspace=True,
        )
        patcher = mock.patch.object(
            mcp, "_ask_user_outside_workspace_permission", return_value=False
        )
        self.ask = patcher.start()
        self.addCleanup(patcher.stop)

    def test_write_and_edit_outside_ask_every_time(self) -> None:
        target = str(self.base / "fuera.txt")
        for tool in ("pc_write", "pc_edit", "pc_write"):
            with self.assertRaises(PermissionError):
                mcp.resolve_path(target, for_mutation=True, tool_name=tool)
        self.assertEqual(self.ask.call_count, 3)

    def test_approval_applies_only_once(self) -> None:
        self.ask.return_value = True
        target = str(self.base / "fuera.txt")
        mcp.resolve_path(target, for_mutation=True, tool_name="pc_write")
        mcp.resolve_path(target, for_mutation=True, tool_name="pc_write")
        self.assertEqual(self.ask.call_count, 2)

    def test_inside_does_not_ask(self) -> None:
        mcp.resolve_path("sub/a.txt", for_mutation=True, tool_name="pc_write")
        self.ask.assert_not_called()

    def test_shell_commands_that_must_ask(self) -> None:
        commands = [
            f'Remove-Item "{self.base}\\fuera.txt"',
            r"Remove-Item ..\fuera.txt",
            r"del .\..\fuera.txt",
            r"Remove-Item sub\..\..\fuera.txt",
            r"Remove-Item $pwd\..\fuera.txt",
            r"Remove-Item \Users -Recurse",
            r"rd /s /q \Windows\Temp\x",
            r"cd \; Remove-Item x",
            r"Remove-Item /Users/x",
            r"Remove-Item $env:ZS_TEST_FUERA\x",
            r"Remove-Item %ZS_TEST_FUERA%\x",
            r"Remove-Item ~\x",
            r'Remove-Item ([Environment]::GetFolderPath("Desktop") + "\x")',
            r'Remove-Item "\Users"',
            r"iex (Get-Content x.ps1 -Raw)",
            r"powershell -EncodedCommand UgBlAG0AbwB2AGUALQBJAHQAZQBtAA==",
            r"Set-Location \Users; Remove-Item x",
        ]
        with mock.patch.dict(os.environ, {"ZS_TEST_FUERA": str(self.base)}):
            for command in commands:
                with self.subTest(command=command):
                    self.assertTrue(mcp._shell_outside_workspace_reasons(command, self.ws))

    def test_shell_commands_that_must_not_ask(self) -> None:
        commands = [
            r"Remove-Item sub\a.txt",
            r"Remove-Item sub\..\a.txt",
            f'Get-Content "{self.ws}\\sub\\a.txt"',
            r"Select-String '\bfoo\d+' bridge.py",
            r"Get-ChildItem | Where-Object { $_.FullName -notmatch '\\(\.git|node_modules)\\' }",
            "git log HEAD..main",
            "0..5 | ForEach-Object { $_ / 2 }",
            "cmd /c dir /s /q",
            'Write-Host "Cargando..."',
            r"robocopy sub sub2 /MIR /NP",
            r"Get-Content sub\a.txt 2>/dev/null",
            r"Get-Content sub\a.txt | Select-String 'a|b'",
            r"cd /d sub",
            r"Get-ChildItem sub -Recurse -Filter *.py",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(mcp._shell_outside_workspace_reasons(command, self.ws), [])


if __name__ == "__main__":
    unittest.main()
