# Chrome Web Store & Microsoft Edge Add-ons — Review & Privacy Justifications

Use the verified texts below when submitting **One Module Script** (`zeroscript-extension/`) to the **Chrome Web Store Developer Dashboard** or **Microsoft Partner Center (Edge Add-ons)**.

---

## 1. Single Purpose Description

> **Single Purpose:** Connect the user's active web AI chat tab (such as ChatGPT, Claude, Gemini, or DeepSeek) to a user-operated localhost Model Context Protocol (MCP) bridge (`127.0.0.1`) so the user can authorize local project file operations, 3D/game-engine MCP tools, and reusable `SKILL.md` workflows directly from their browser.

---

## 2. Permission Justifications

### `storage` (`chrome.storage.local`)
> Used solely to store the user's local extension preferences in the browser (confirmation toggles for file/shell commands, custom system prompt notes, UI state, and optional shared localhost bridge authentication token `zsBridgeToken`). No data is synced or transmitted to external developer servers.

### `host_permissions` (`24` explicit patterns — NO `<all_urls>`)

1. **Supported Web AI Chat Domains (`21` patterns):**
   - `https://chat.deepseek.com/*`
   - `https://claude.ai/*`
   - `https://chatgpt.com/*`, `https://www.chatgpt.com/*`, `https://chat.openai.com/*`
   - `https://gemini.google.com/*`, `https://aistudio.google.com/*`
   - `https://grok.com/*`
   - `https://chat.mistral.ai/*`
   - `https://www.kimi.ai/*`, `https://kimi.ai/*`
   - `https://chat.z.ai/*`
   - `https://chat.qwen.ai/*`
   - `https://arena.ai/*`, `https://www.arena.ai/*`, `https://lmarena.ai/*`, `https://www.lmarena.ai/*`, `https://beta.lmarena.ai/*`, `https://chat.lmsys.org/*`
   - `https://www.meta.ai/*`, `https://meta.ai/*`
   > **Justification:** Required to inject the One Module Script control bar (`core/main.js` + provider DOM adapter) on the AI chat sites chosen by the user, read fenced JSON / `###LUA###` tool blocks emitted in the assistant's reply when the user clicks **Start agent**, and return local tool outputs into the chat composer. Inactive until the user explicitly starts an agent session in that tab.

2. **3D Sculpting Web Viewport (`1` pattern):**
   - `https://stephaneginier.com/sculptgl/*`
   > **Justification:** Required only when the user opens SculptGL in the browser so `providers/sculptgl.js` can forward user-authorized MCP sculpting strokes, camera orbit/zoom events, and canvas viewport PNG captures via the local bridge (`127.0.0.1:17624`).

3. **Localhost Loopback Bridge (`2` patterns):**
   - `ws://127.0.0.1/*`
   - `http://127.0.0.1/*`
   > **Justification:** Required for the MV3 background service worker (`background.js`) to maintain the local WebSocket connection to the user's own `bridge.py` (`ws://127.0.0.1:17613`) and local SculptGL MCP server (`http://127.0.0.1:17624`). Traffic never leaves the user's machine (`127.0.0.1`).

---

## 3. `world: "MAIN"` Content Scripts Justification

- `providers/chatgpt-cm.js` (`chatgpt.com`, `chat.openai.com`)
  > Reads the un-truncated text buffer from ChatGPT's in-page CodeMirror editor instances and mirrors it into a `data-zs-cm` DOM attribute because ChatGPT's virtualized DOM truncates long lines inside fenced code blocks, which would otherwise corrupt JSON tool calls. Does not read credentials, cookies, or network tokens.
- `providers/qwen-net.js` (`chat.qwen.ai`)
  > Observes Qwen's assistant SSE reply stream in-page so fenced JSON tool commands can be parsed reliably without Monaco/DOM virtualization loss. Does not exfiltrate data anywhere outside the page's own isolated content script (`providers/qwen.js`).

---

## 4. Remote Code & Dynamic Evaluation Declaration

- **Does this extension use remote code?** **No.**
- All JavaScript and CSS are packaged locally inside the extension bundle.
- `content_security_policy.extension_pages` is locked to `"script-src 'self'; object-src 'none';"`.
- Zero `eval()`, `new Function()`, `importScripts()`, or external `<script src="https://...">` exist anywhere in production code.

---

## 5. Privacy Policy & Data Disclosures Summary

- **Developer Telemetry / Analytics:** None (`0` analytics scripts, `0` developer servers).
- **Personal / Sensitive Data Collection:** The extension Developer collects **no user data**.
- **Data Flow:** When the user explicitly activates **Start agent** on a supported AI chat and approves a tool call, the requested local tool output (e.g., a project file snippet or approved window capture) is sent from the user's own `127.0.0.1` bridge into the active AI chat tab selected by the user, governed by that AI provider's own terms and privacy policy.
- **Store Packaging Note on `"key"`:** `manifest.json` includes a static RSA public `"key"` so local unpacked installs derive a deterministic extension ID (`kmjgngkgeagldpddkklmdmllbkdopldb`) verified by `bridge.py`'s `Origin` check. When uploading a store `.zip` to Microsoft Edge Add-ons (or if a store rejects pre-filled `"key"`), omit `"key"` in the store zip and add the store-assigned extension ID to `ZS_BRIDGE_ALLOWED_ORIGINS` or `bridge.py`.
