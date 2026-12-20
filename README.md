**English** · [Español](README.es.md)

# One Module Script — Local Windows MCP Bridge for Web AI Chats & Desktop Clients

**One Module Script** is an open-source, local-first Model Context Protocol (MCP) bridge and Manifest V3 browser extension for Windows 10/11 (GPL-3.0). It connects 12 web AI chats—including ChatGPT, Claude, Gemini, and DeepSeek—plus desktop MCP clients like Claude Desktop to local project files, terminal tools, 3D/game-engine mods, and `SKILL.md` skills without API keys.

> **Beta release (`v1.0.0-beta.1` target)** — formerly *ZeroScript Modify*, derived from [ZeroScript-Free](https://github.com/sebattfg/ZeroScript-Free). Distributed under the **GNU GPL-3.0** license and subject to the original project's copyright and attribution notices. See [LICENSE](LICENSE) and [NOTICE.md](NOTICE.md).

---

## Visual Overview

<!-- DEMO PLACEHOLDER: Replace the block below with ![One Module Script Demo](assets/demo.gif) (recommended: 1280x720, < 5 MB) showing start.bat + browser bar + live file/Studio tool call -->
> **Demo capture slot (`assets/demo.gif` / `assets/demo.png`)**
> *Workflow:* `start.bat` launches the local WebSocket-to-MCP bridge on `127.0.0.1:17613` → the Chrome/Edge extension injects an unobtrusive control bar into your chosen AI chat → every file edit, command, window capture, or external MCP mod requires your local permission.

---

## Compatibility Matrix

### 1. Web AI Chats (via Chrome / Edge Extension)

| Web AI Provider | Supported Domain(s) | Notes |
| :--- | :--- | :--- |
| **DeepSeek** | `chat.deepseek.com` | Full text & command loop support |
| **Claude** | `claude.ai` | Full text & image result support |
| **ChatGPT** | `chatgpt.com`, `chat.openai.com` | CodeMirror full-document tap; periodic context reminders |
| **Google Gemini** | `gemini.google.com` | Angular/Quill composer adapter |
| **Google AI Studio** | `aistudio.google.com` | Long-context developer sessions |
| **Grok** | `grok.com` | Full command loop support |
| **Mistral Le Chat** | `chat.mistral.ai` | Full command loop support |
| **Kimi** | `kimi.ai`, `www.kimi.ai` | Lexical composer adapter |
| **Qwen** | `chat.qwen.ai` | SSE stream tap + Monaco guard |
| **GLM (Z.ai)** | `chat.z.ai` | Svelte code-block adapter |
| **Meta AI** | `meta.ai`, `www.meta.ai` | React composer adapter |
| **Arena / LMArena** | `arena.ai`, `lmarena.ai`, `chat.lmsys.org` | Use **Direct** mode |

### 2. Desktop MCP Clients (Direct `stdio`, no browser needed)

`pc_agent_mcp.py` implements MCP protocol revisions `2024-11-05` through `2025-11-25` over `stdio` and works directly with **Claude Desktop**, **Antigravity**, **OpenCode**, **Cursor**, **Windsurf**, **Cline**, and **Continue**. See [MCP_CLIENTS.md](MCP_CLIENTS.md).

### 3. Modular Engines (`mods/` & `engines/`) and Skills (`skills/`)

| Module / Capability | Location | Default State | How It Works |
| :--- | :--- | :--- | :--- |
| **PC Agent (`23` tools)** | `pc_agent_mcp.py` | **Enabled** | Read/write/edit files, glob, grep, PowerShell, guarded screenshots, window OCR, skills, and local AI mailbox |
| **Roblox Studio** | `mods/roblox/` | **Enabled** | Forwards official `StudioMCP.exe`, auto-fills `studio_id`, supports `###LUA###` blocks |
| **Godot 4** | `mods/godot/` | Disabled | Built-in TCP GDScript bridge (`127.0.0.1:17622`) + installer, or external `@coding-solo/godot-mcp` |
| **Unity Editor** | `mods/unity/` | Disabled | Built-in C# Editor bridge (`127.0.0.1:17623`) + installer, or external `CoplayDev/unity-mcp` |
| **Blender 3.6+ / 4.x** | `engines/blender_mcp.py` | Optional | Live viewport/Python TCP addon (`127.0.0.1:17621`) + headless CLI mode |
| **SculptGL (Browser)** | `engines/sculptgl_mcp.py` | **Enabled** | Local `127.0.0.1:17624` bridge (Origin/Host restricted) for strokes, orbit, zoom, and PNG captures |
| **External GitHub MCP Mods** | `mod_loader.py` | On demand | Drop or install Node/TypeScript workspaces or Python `pyproject.toml` MCP repos from GitHub with SHA-256 Windows approval |
| **Reusable Agent Skills** | `skill_loader.py` | On demand | Load local `.md` / `SKILL.md` folders or install from GitHub monorepos via `skill_list` and `skill_read` |

---

## Honest Comparison vs. Alternatives

| Criterion | Standard Web AI Chat Alone | Desktop / CLI Agents (Cursor, Claude Code, Claude Desktop) | One Module Script |
| :--- | :--- | :--- | :--- |
| **API key or paid IDE required** | No (works on free web tiers) | Paid subscription or per-token API key required for heavy coding | **No API key required**; uses your existing web AI accounts **and/or** desktop MCP clients |
| **Direct local file & shell access** | No (manual copy-paste) | Yes (native) | **Yes** (workspace-scoped with confirmation prompts) |
| **Switch AI mid-task when quota runs out** | Manual copy-paste | Tied to configured API/client | **Built-in 1-click session handoff** + 48h workspace diff watcher (`vigilante_cambios.py`) |
| **External MCP servers & `SKILL.md`** | Not available in standard web UIs | Native MCP & skills | **Supported** across all 12 web chats and desktop clients via `mod_loader.py` and `skill_loader.py` |
| **Transport mechanism** | Web UI only | Native API tool-calling / stdio MCP | Native stdio MCP on desktop; fenced JSON / `###LUA###` blocks parsed locally in web chats |
| **OS & maintenance trade-offs** | Any browser | Cross-platform | **Windows 10/11 focused**; web chat DOM changes occasionally require provider updates |

---

## Quick Start (Verifiable Setup)

### Prerequisites
- **Windows 10 or Windows 11** (64-bit).
- **Google Chrome** or **Microsoft Edge**.
- *(No global Python install required: `start.bat` automatically bootstraps an embedded Python 3.12 runtime in `runtime\python\` verified by SHA-256).*

### Step-by-Step Installation

1. **Clone or extract the repository:**
   ```powershell
   git clone https://github.com/Elias136189/One-Module-Script.git
   cd "One-Module-Script"
   ```
2. **Start the local bridge:**
   ```bat
   start.bat
   ```
   Keep the `One Module Script Bridge` console window open while working. On first launch it creates `pc_agent_config.json` from `pc_agent_config.example.json` (with `allow_shell: false` and `allow_outside_workspace: false` by default).
3. **Load the browser extension:**
   - Open `chrome://extensions` (Chrome) or `edge://extensions` (Edge).
   - Enable **Developer mode**.
   - Click **Load unpacked** and select the `zeroscript-extension` folder inside this repository.
4. **Connect an AI chat:**
   - Open any supported chat (e.g. `https://chat.deepseek.com`, `https://claude.ai`, `https://chatgpt.com`, or `https://gemini.google.com`).
   - Click **Start agent** in the top One Module Script bar and ask the AI to inspect or work on your project.

### Optional: Install External MCP Mods or Skills from GitHub

```powershell
# Install external MCP servers into mods/ (approved via Windows SHA-256 prompt on next Restart MCP)
.\runtime\python\python.exe mod_loader.py install https://github.com/Chrrxs/robloxstudio-mcp
.\runtime\python\python.exe mod_loader.py install https://github.com/Coding-Solo/godot-mcp
.\runtime\python\python.exe mod_loader.py install https://github.com/CoplayDev/unity-mcp

# Install a SKILL.md skill from a GitHub repository or subfolder into skills/
.\runtime\python\python.exe skill_loader.py install https://github.com/anthropics/skills/tree/main/skills/frontend-design
```

### Verify Your Local Installation

```powershell
.\runtime\python\python.exe comprobar_proyecto.py
.\runtime\python\python.exe pc_agent_mcp.py --check
.\runtime\python\python.exe -m unittest discover -s tests
```

---

## Security & Privacy Controls

- **Localhost-only & Origin-locked:** `bridge.py` (`ws://127.0.0.1:17613`), `sculptgl_mcp.py` (`127.0.0.1:17624`), and `chat-local` (`127.0.0.1:8765`) bind strictly to loopback and reject untrusted `Origin` and `Host` headers. Optional shared HMAC token via `ZS_BRIDGE_TOKEN`.
- **Workspace confinement & explicit confirmations:** Write/edit/shell actions prompt for confirmation in the browser by default; paths or commands escaping the configured workspace trigger a native Windows Yes/No dialog.
- **Per-capture desktop permission:** `pc_screenshot`, `pc_window_capture`, and `pc_window_text` ask for native Windows approval on **every** call and block password managers and crypto wallets (`keepass`, `bitwarden`, `1password`, `monero-wallet`, `electrum`, `ledger`, `trezor`, etc.).
- **Tamper-evident Mods & Skills:** Every folder in `mods/` and `skills/` is fingerprinted with SHA-256 (`mods/.approved.json`, `skills/.approved.json`). Any file change invalidates prior approval and prompts again in Windows.
- **Horizontal Multi-AI Mailbox (Optional):** Multiple web/desktop AIs can coordinate through a local JSON mailbox without a chief agent, protected by optimistic file concurrency locks (`.zs.lock`), hop/cycle limits, and untrusted-peer rules.

---

## Documentation & License

- [Español — Documentación principal](README.es.md)
- [Optional MCP Mods Guide](mods/README.md)
- [Agent Skills Guide](skills/README.md)
- [Blender & Engines Guide](engines/README.md)
- [Connect Desktop MCP Clients & Shared Mailbox](MCP_CLIENTS.md)
- [Technical Architecture Reference](PROYECTO.md)
- [Changelog](CHANGELOG.md)
- **License:** [GNU General Public License v3.0](LICENSE) · [Attribution & Notices](NOTICE.md)
