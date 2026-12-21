// SPDX-License-Identifier: GPL-3.0-or-later
// background.js - service worker.
// Owns ONE resilient WebSocket to the local bridge (ws://127.0.0.1:PORT).
// Keeping the socket here (not in the content script) avoids https→ws mixed
// content issues and centralises reconnect / timeout logic.
//
// Contract with content.js: every sendMessage ALWAYS gets a response object,
// even when the bridge is offline. The agentic loop must never hang waiting.

const PORT = 17613;

// Token opcional para autenticación compartida con el bridge (ZS_BRIDGE_TOKEN).
// Se puede configurar via chrome.storage.local.set({zsBridgeToken: "..."}).
// Si no está configurado, se conecta sin token (compatibilidad hacia atrás).
let BRIDGE_TOKEN = "";

async function loadBridgeToken() {
  try {
    const data = await chrome.storage.local.get("zsBridgeToken");
    BRIDGE_TOKEN = (data.zsBridgeToken || "").trim();
  } catch {
    BRIDGE_TOKEN = "";
  }
}

function buildBridgeUrl() {
  const base = `ws://127.0.0.1:${PORT}`;
  if (BRIDGE_TOKEN) {
    return `${base}?token=${encodeURIComponent(BRIDGE_TOKEN)}`;
  }
  return base;
}

// Chat sites where a ZeroScript provider content script runs. Status pushes go
// to every tab matching these. Add the new provider's URL pattern here (and in
// manifest.json content_scripts + host_permissions) when integrating another AI.
const PROVIDER_URLS = [
  "https://chat.deepseek.com/*",
  "https://claude.ai/*",
  "https://chatgpt.com/*",
  "https://www.chatgpt.com/*",
  "https://chat.openai.com/*",
  "https://gemini.google.com/*",
  "https://aistudio.google.com/*",
  "https://grok.com/*",
  "https://chat.mistral.ai/*",
  "https://www.kimi.ai/*",
  "https://kimi.ai/*",
  "https://chat.z.ai/*",
  "https://chat.qwen.ai/*",
  "https://arena.ai/*",
  "https://www.arena.ai/*",
  "https://lmarena.ai/*",
  "https://www.lmarena.ai/*",
  "https://beta.lmarena.ai/*",
  "https://chat.lmsys.org/*",
  "https://www.meta.ai/*",
  "https://meta.ai/*",
];

const RECONNECT_MIN = 1000;
const RECONNECT_MAX = 5000;
const HEARTBEAT_MS = 10000;
// If no message (incl. pong) arrives within this window while we believe we're
// connected, the socket is half-open: force a reconnect instead of letting
// pending requests slowly time out.
const STALE_SOCKET_MS = 25000;
const REQUEST_TIMEOUT_DEFAULT = 130000; // a bit above the 120s tool timeout

let ws = null;
let connectingPromise = null;
let connected = false;
let reconnectDelay = RECONNECT_MIN;
let reconnectTimer = null;
let heartbeatTimer = null;
let lastMessageAt = 0; // timestamp of the last frame received from the bridge
let nextId = 1;
const pending = new Map(); // id -> {resolve, timer}
let toolsCache = [];
let mcpAlive = false;
let serversCache = [];

function log(...a) {
  console.log("[zs-bg]", ...a);
}

// ── WebSocket lifecycle ─────────────────────────────────────────────────
async function connect() {
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
    return;
  }
  if (connectingPromise) {
    return connectingPromise;
  }
  clearTimeout(reconnectTimer);
  connectingPromise = (async () => {
    try {
      // Cargar token antes de conectar (la primera vez o si cambió en storage)
      await loadBridgeToken();
      if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
        return;
      }
      try {
        ws = new WebSocket(buildBridgeUrl());
      } catch (e) {
        log("WebSocket ctor failed", e);
        scheduleReconnect();
        return;
      }

      ws.onopen = () => {
        connected = true;
        reconnectDelay = RECONNECT_MIN;
        lastMessageAt = Date.now();
        log("connected to bridge");
        startHeartbeat();
        broadcastStatus();
      };

      ws.onmessage = (ev) => {
        lastMessageAt = Date.now();
        let msg;
        try {
          msg = JSON.parse(ev.data);
        } catch {
          return;
        }
        handleBridgeMessage(msg);
      };

      ws.onclose = () => {
        connected = false;
        mcpAlive = false;
        serversCache = [];
        stopHeartbeat();
        failAllPending("bridge connection closed");
        broadcastStatus();
        scheduleReconnect();
      };

      ws.onerror = () => {
        // onclose will follow; nothing to do here but avoid an unhandled error.
        try { ws.close(); } catch {}
      };
    } finally {
      connectingPromise = null;
    }
  })();
  return connectingPromise;
}

function scheduleReconnect() {
  clearTimeout(reconnectTimer);
  reconnectTimer = setTimeout(connect, reconnectDelay);
  reconnectDelay = Math.min(reconnectDelay * 1.7, RECONNECT_MAX);
}

function startHeartbeat() {
  stopHeartbeat();
  heartbeatTimer = setInterval(() => {
    if (connected) {
      // Half-open socket: the WS still reports OPEN but nothing comes through.
      // The pong (and every other frame) refreshes lastMessageAt; if it has
      // gone stale, drop the dead socket so onclose triggers a reconnect.
      if (lastMessageAt && Date.now() - lastMessageAt > STALE_SOCKET_MS) {
        log("socket stale, forcing reconnect");
        try { ws.close(); } catch {}
        return;
      }
      // Keeps the MV3 service worker alive AND detects a half-open socket.
      send({ type: "ping" }).catch(() => {});
    }
  }, HEARTBEAT_MS);
}

function stopHeartbeat() {
  clearInterval(heartbeatTimer);
  heartbeatTimer = null;
}

// Resolve once the socket is OPEN, or false after `timeout` ms.
async function waitForConnection(timeout = 8000) {
  if (connected && ws && ws.readyState === WebSocket.OPEN) return true;
  await connect(); // nudge a (re)connection - important after a worker wake-up
  const t0 = Date.now();
  return new Promise((resolve) => {
    const iv = setInterval(() => {
      if (connected && ws && ws.readyState === WebSocket.OPEN) {
        clearInterval(iv);
        resolve(true);
      } else if (Date.now() - t0 > timeout) {
        clearInterval(iv);
        resolve(false);
      }
    }, 100);
  });
}

// ── request/response over the socket ────────────────────────────────────
async function send(obj, timeout = REQUEST_TIMEOUT_DEFAULT) {
  // The MV3 service worker can be suspended; the first message after a wake-up
  // arrives before the socket has re-opened. Wait for it instead of failing -
  // otherwise the agent wrongly hears "bridge offline".
  if (!connected || !ws || ws.readyState !== WebSocket.OPEN) {
    await waitForConnection(8000);
  }
  return new Promise((resolve) => {
    if (!connected || !ws || ws.readyState !== WebSocket.OPEN) {
      resolve({ ok: false, kind: "disconnected", error: "bridge not connected" });
      return;
    }
    const id = nextId++;
    const payload = { ...obj, id };
    const timer = setTimeout(() => {
      if (pending.has(id)) {
        pending.delete(id);
        resolve({ ok: false, kind: "timeout", error: "bridge did not respond in time" });
      }
    }, timeout);
    pending.set(id, { resolve, timer });
    try {
      ws.send(JSON.stringify(payload));
    } catch (e) {
      clearTimeout(timer);
      pending.delete(id);
      resolve({ ok: false, kind: "disconnected", error: String(e) });
    }
  });
}

function handleBridgeMessage(msg) {
  if (msg.type === "connected") {
    mcpAlive = !!msg.mcp_alive;
    if (Array.isArray(msg.tools)) toolsCache = msg.tools;
    if (Array.isArray(msg.servers)) serversCache = msg.servers;
    broadcastStatus();
    return;
  }
  if (msg.type === "pong") {
    resolvePending(msg.id, { ok: true });
    return;
  }
  if (msg.type === "tools") {
    if (Array.isArray(msg.tools)) toolsCache = msg.tools;
    if (Array.isArray(msg.servers)) serversCache = msg.servers;
    mcpAlive = !!msg.mcp_alive;
    resolvePending(msg.id, { ok: true, tools: toolsCache });
    broadcastStatus();
    return;
  }
  if (msg.type === "tool_result") {
    resolvePending(msg.id, msg.ok
      ? { ok: true, text: msg.text, images: msg.images || [] }
      : { ok: false, kind: msg.kind, error: msg.error });
    return;
  }
  if (msg.type === "mcp_status") {
    mcpAlive = !!msg.alive;
    if (Array.isArray(msg.tools)) toolsCache = msg.tools;
    if (Array.isArray(msg.servers)) serversCache = msg.servers;
    resolvePending(msg.id, { ok: !!msg.ok, alive: msg.alive, error: msg.error });
    broadcastStatus();
    return;
  }
  if (msg.type === "server_changed") {
    // The bridge acks, then restarts itself to reload config.json. The socket
    // will drop right after this - the content script shows a spinner until the
    // reconnect lands and a fresh status arrives.
    resolvePending(msg.id, { ok: !!msg.ok, error: msg.error, restarting: !!msg.restarting });
    return;
  }
  if (msg.type === "error") {
    resolvePending(msg.id, { ok: false, error: msg.error });
    return;
  }
}

function resolvePending(id, value) {
  const p = pending.get(id);
  if (!p) return;
  clearTimeout(p.timer);
  pending.delete(id);
  p.resolve(value);
}

function failAllPending(reason) {
  for (const [, p] of pending) {
    clearTimeout(p.timer);
    p.resolve({ ok: false, kind: "disconnected", error: reason });
  }
  pending.clear();
}

// ── status push to any open DeepSeek tab + popup ─────────────────────────
function statusObj() {
  return { type: "zs-status", connected, mcpAlive, tools: toolsCache.length, servers: serversCache };
}

function broadcastStatus() {
  chrome.runtime.sendMessage(statusObj()).catch(() => {});
  chrome.tabs.query({ url: PROVIDER_URLS }, (tabs) => {
    for (const t of tabs) chrome.tabs.sendMessage(t.id, statusObj()).catch(() => {});
  });
}

// ── messages from content.js / popup.js ─────────────────────────────────
chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  (async () => {
    switch (msg.type) {
      case "status":
        if (!connected) await connect(); // self-heal after a worker wake-up
        sendResponse(statusObj());
        break;
      case "list_tools": {
        // Prefer a live refresh; fall back to cache so the loop never stalls.
        // 10s, not 25s: a catalogue request only blocks this long when one of the
        // MCP server is dead, and in that case we already hold a perfectly good
        // cached catalogue. Waiting the full 25s just froze the boot for no new data.
        const tabId = (_sender && _sender.tab && _sender.tab.id != null) ? _sender.tab.id : null;
        const r = await send({
          type: "list_tools",
          agent: msg.agent || "",
          provider: msg.provider || "",
          tab_id: tabId,
        }, 10000);
        if (r.ok) sendResponse({ ok: true, tools: r.tools });
        else sendResponse({ ok: toolsCache.length > 0, tools: toolsCache, error: r.error });
        break;
      }
      case "call_tool": {
        const timeout = (msg.timeout || 120000) + 10000;
        const tabId = (_sender && _sender.tab && _sender.tab.id != null) ? _sender.tab.id : null;
        const tabAgent = tabId != null ? `tab-${tabId}` : "";
        const r = await send(
          {
            type: "call_tool",
            name: msg.name,
            arguments: msg.arguments,
            timeout: msg.timeout,
            agent: msg.agent || tabAgent,
            provider: msg.provider || "",
            tab_id: tabId,
          },
          timeout
        );
        sendResponse(r);
        break;
      }
      case "restart_mcp": {
        const r = await send({ type: "restart_mcp" }, 30000);
        sendResponse(r);
        break;
      }
      case "add_server": {
        const r = await send({
          type: "add_server", server_id: msg.server_id,
          command: msg.command, args: msg.args, env: msg.env,
        }, 15000);
        sendResponse(r);
        break;
      }
      case "remove_server": {
        const r = await send({ type: "remove_server", server_id: msg.server_id }, 15000);
        sendResponse(r);
        break;
      }
      case "reconnect":
        reconnectDelay = RECONNECT_MIN;
        connect();
        sendResponse({ ok: true });
        break;
      case "sculptgl_register": {
        try {
          const resp = await fetch("http://127.0.0.1:17624/register", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(msg.info || {}),
          });
          sendResponse(await resp.json());
        } catch (err) {
          sendResponse({ ok: false, error: String(err) });
        }
        break;
      }
      case "sculptgl_poll": {
        try {
          const resp = await fetch("http://127.0.0.1:17624/poll?timeout=15");
          sendResponse(await resp.json());
        } catch (err) {
          sendResponse({ ok: false, error: String(err) });
        }
        break;
      }
      case "sculptgl_result": {
        try {
          const resp = await fetch("http://127.0.0.1:17624/result", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              id: msg.id,
              ok: !!msg.ok,
              result: msg.result,
              error: msg.error,
            }),
          });
          sendResponse(await resp.json());
        } catch (err) {
          sendResponse({ ok: false, error: String(err) });
        }
        break;
      }
      default:
        sendResponse({ ok: false, error: "unknown message" });
    }
  })();
  return true; // async sendResponse
});

// Wake/keepalive hooks.
chrome.runtime.onStartup.addListener(() => connect());
chrome.runtime.onInstalled.addListener(() => connect());
try {
  chrome.tabs.onRemoved.addListener((tabId) => {
    if (connected) {
      send({ type: "tab_closed", tab_id: tabId }, 3000).catch(() => {});
    }
  });
} catch {}

connect();
