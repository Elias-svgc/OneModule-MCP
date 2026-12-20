# Contributing to One Module Script

Thank you for contributing to **One Module Script**! Because this project bridges AI models with local files, shells, and desktop windows, we hold every change to strict safety, portability, and zero-dependency standards.

## License & Attribution (GPL-3.0)

One Module Script is distributed under the **GNU General Public License v3.0 (GPL-3.0)** and derives from [ZeroScript-Free](https://github.com/sebattfg/ZeroScript-Free).
- By submitting a pull request, you agree that your contribution is licensed under **GPL-3.0-or-later**.
- Never remove `SPDX-License-Identifier: GPL-3.0-or-later` headers, [LICENSE](LICENSE), or [NOTICE.md](NOTICE.md).

## Architectural & Security Guardrails

1. **Zero mandatory third-party runtime dependencies for core servers:** `pc_agent_mcp.py`, `mcp_base.py`, `mod_loader.py`, `skill_loader.py`, `mailbox_store.py`, `window_tools.py`, and `chat-local/server.py` must run on Python 3.12's standard library (the portable runtime only bundles `websockets` and `watchdog` for `bridge.py` and `vigilante_cambios.py`).
2. **Never weaken security boundaries:**
   - Local HTTP/WebSocket listeners must bind only to `127.0.0.1` and validate `Origin` / `Host` headers (never `Access-Control-Allow-Origin: *`).
   - File mutations, outside-workspace access, screen/window captures, and external `mods/` or `skills/` must preserve explicit user confirmation and SHA-256 tamper invalidation.
   - Do not use `eval()`, `new Function()`, `<all_urls>`, or remote code in `zeroscript-extension/`.
   - Never open URLs or custom URI handlers via `cmd.exe`, PowerShell, `explorer`, or `webbrowser` inside MCP tools.
3. **Windows batch line endings & paths:**
   - All `.bat` and `.cmd` files **must** use `CRLF` (`\r\n`) line endings (`cmd.exe` fails on `goto`/labels with `LF`) and quote paths so directories with spaces (e.g. `C:\...\One Module Script`) always work.
   - Never commit personal machine paths (`C:\Users\<your-name>`) or local runtime files (`pc_agent_config.json`, `despertar_config.json`, `mods/.approved.json`, `skills/.approved.json`).

## Local Verification (Required Before Opening a PR)

Run the full verification suite from the repository root (works with either the embedded `.\runtime\python\python.exe` or system Python 3.11+ and Node.js 18+):

```powershell
# 1. Pre-commit project & security validator (syntax, JSON schemas, MV3 manifest, CRLF, personal paths)
python comprobar_proyecto.py

# 2. MCP server self-checks
python pc_agent_mcp.py --check
python engines/blender_mcp.py --check
python engines/sculptgl_mcp.py --check

# 3. Python unit & security test suite
$env:ZS_MOD_ERROR_DIALOG="0"
$env:ZS_SKILL_ERROR_DIALOG="0"
python -m unittest discover -s tests -v

# 4. Browser extension parser, DOM adapter & handoff tests
node zeroscript-extension/test-parser.js
node zeroscript-extension/test-chatgpt.js
node zeroscript-extension/test-handoff.js
```

## Pull Request Process

1. Fork the repository and create a focused branch (`feat/...`, `fix/...`, `docs/...`, or `security/...`).
2. Add or update unit tests in `tests/` (Python) or `zeroscript-extension/test-*.js` (JavaScript) for any behavioral change.
3. Update both [README.md](README.md) (English) and [README.es.md](README.es.md) (Spanish) when changing user-facing features or flags, and add an entry under `## [Unreleased]` in [CHANGELOG.md](CHANGELOG.md).
4. Ensure `python comprobar_proyecto.py` reports **0 blocking problems and 0 personal-path warnings**.
