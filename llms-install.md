# One Module Script — LLM & Automated MCP Installation Guide (`llms-install.md`)

This document provides deterministic, non-interactive instructions for AI coding assistants (Cline, Claude Code, OpenCode, Antigravity, Cursor, Windsurf) and developers to install, verify, and register **One Module Script** (`io.github.Elias136189/one-module-script`) as a local `stdio` Model Context Protocol (MCP) server on Windows 10 or Windows 11.

## 1. Prerequisites

- **Operating System:** Windows 10 or Windows 11 (x64).
- **Python:** Python 3.9+ (`py -3` or `python`), **or** no system Python at all (`preparar_portable.bat` / `start.bat` downloads and SHA-256-verifies an embedded Python 3.12 runtime into `runtime\python\python.exe`).
- **Dependencies for `pc_agent_mcp.py`:** None (`pc_agent_mcp.py` uses only the Python standard library; no `pip install` is required for standalone `stdio` MCP clients).

## 2. Clone and Verify the Server

Choose a clean installation directory (for example `C:\Tools\One-Module-Script`) and clone the repository:

```powershell
git clone https://github.com/Elias136189/One-Module-Script.git "C:\Tools\One-Module-Script"
Set-Location "C:\Tools\One-Module-Script"
```

If Python 3.9+ is not already installed on the machine, bootstrap the portable Python 3.12 runtime first:

```bat
preparar_portable.bat
```

Verify that the `stdio` MCP server starts cleanly and reports all 18 local tools (`pc_*`, `msg_*`, `skill_list`, `skill_read`):

```bat
pc_agent_mcp.cmd --version
pc_agent_mcp.cmd --check
```

Expected exit code: `0`.

## 3. Generate Client-Specific MCP Configuration

Never hardcode guessed Python paths. Run `--print-config` from the installed folder to emit the exact JSON block using the verified absolute `python.exe` and `pc_agent_mcp.py` paths:

```bat
REM Claude Desktop (%APPDATA%\Claude\claude_desktop_config.json)
pc_agent_mcp.cmd --print-config claude

REM Google Antigravity (%USERPROFILE%\.gemini\config\mcp_config.json)
pc_agent_mcp.cmd --print-config antigravity

REM OpenCode V2 (~/.config/opencode/opencode.json)
pc_agent_mcp.cmd --print-config opencode

REM Generic stdio MCP clients (Cursor, Windsurf, Cline, Continue)
pc_agent_mcp.cmd --print-config generic
```

### Standard `mcpServers` Entry Shape

Merge the generated block into the target client's MCP settings file without deleting existing servers:

```json
{
  "mcpServers": {
    "zeroscript-pc": {
      "command": "C:\\Tools\\One-Module-Script\\runtime\\python\\python.exe",
      "args": [
        "C:\\Tools\\One-Module-Script\\pc_agent_mcp.py"
      ],
      "env": {
        "ZS_PC_AGENT_NAME": "claude",
        "ZS_PC_WORKSPACE": "C:\\path\\to\\active-project",
        "ZS_PC_ALLOW_OUTSIDE_WORKSPACE": "false",
        "ZS_PC_ALLOW_SHELL": "false",
        "ZS_PC_ALLOW_WRITE": "true"
      }
    }
  }
}
```

> **Important:** Give each MCP client a distinct `ZS_PC_AGENT_NAME` (`claude`, `antigravity`, `opencode`, `cursor`, `cline`) so shared mailbox tools (`msg_send`, `msg_inbox`, `msg_wait`, `msg_reply`) isolate per-agent inboxes cleanly.

## 4. Security Defaults & Environment Overrides

By default (`pc_agent_config.example.json`), One Module Script enforces conservative local boundaries:

- `allow_shell: false` — `pc_shell` is disabled unless explicitly enabled by the user. Even when enabled, `pc_shell` blocks opening external `http://`, `https://`, or custom URI schemes via `Start-Process`, `cmd /c start`, `explorer`, or `rundll32`.
- `allow_outside_workspace: false` — File reads, writes, edits, globs, and greps stay confined to `workspace`.
- `allow_write: true` — Set `ZS_PC_ALLOW_WRITE=false` for strict read-only auditing sessions.
- Screen/window tools (`pc_screenshot`, `pc_window_capture`, `pc_window_text`) always display a native Windows Yes/No confirmation per call and exclude password managers and cryptocurrency wallets.

## 5. Optional: Web AI Chat Bridge & External Mods / Skills

- **Browser Extension + WebSocket Bridge (12 web AI chats):**
  1. Run `start.bat` to launch `bridge.py` on `ws://127.0.0.1:17613`.
  2. In Chrome or Edge, open `chrome://extensions` or `edge://extensions`, enable **Developer mode**, click **Load unpacked**, and select `C:\Tools\One-Module-Script\zeroscript-extension`.
- **Install External MCP Mods or `SKILL.md` Skills from GitHub:**
  ```bat
  pc_agent_mcp.cmd --help
  python mod_loader.py install https://github.com/Coding-Solo/godot-mcp
  python skill_loader.py install https://github.com/anthropics/skills/tree/main/skills/frontend-design
  ```
  *(Every mod or skill requires two-stage SHA-256 local approval on Windows before activation.)*

## 6. Post-Install Integrity Check

Run the repository checker to confirm all JSON manifests, Python modules, CRLF batch launchers, and security invariants are valid:

```bat
python comprobar_proyecto.py
```
