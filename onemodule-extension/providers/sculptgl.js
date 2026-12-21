// SPDX-License-Identifier: GPL-3.0-or-later
// providers/sculptgl.js - Control bridge for SculptGL (stephaneginier.com/sculptgl)
// Connects to engines/sculptgl_mcp.py (127.0.0.1:17624) via background.js.

(function () {
  "use strict";

  if (window.__zsSculptGLLoaded) return;
  window.__zsSculptGLLoaded = true;

  const log = (...a) => console.log("[zs-sculptgl]", ...a);
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  function getCanvas() {
    const canvases = Array.from(document.querySelectorAll("canvas"));
    if (!canvases.length) return null;
    canvases.sort((a, b) => (b.width * b.height) - (a.width * a.height));
    return canvases[0];
  }

  function toClientCoords(canvas, x, y, normalized) {
    const rect = canvas.getBoundingClientRect();
    if (normalized) {
      return {
        clientX: rect.left + x * rect.width,
        clientY: rect.top + y * rect.height,
      };
    }
    return {
      clientX: rect.left + x,
      clientY: rect.top + y,
    };
  }

  function buttonsMask(button) {
    if (button === 0) return 1;
    if (button === 2) return 2;
    if (button === 1) return 4;
    return 1;
  }

  function dispatchPointer(target, type, opts) {
    const common = {
      bubbles: true,
      cancelable: true,
      composed: true,
      view: window,
      clientX: opts.clientX,
      clientY: opts.clientY,
      screenX: opts.clientX,
      screenY: opts.clientY,
      button: opts.button,
      buttons: opts.buttons,
      altKey: !!opts.altKey,
      shiftKey: !!opts.shiftKey,
      ctrlKey: !!opts.ctrlKey,
      pointerId: 1,
      pointerType: "mouse",
      isPrimary: true,
      pressure: opts.buttons ? 0.5 : 0,
    };
    try {
      target.dispatchEvent(new PointerEvent(type.replace("mouse", "pointer"), common));
    } catch {}
    try {
      target.dispatchEvent(new MouseEvent(type, common));
    } catch {}
  }

  async function handleStroke(params) {
    const canvas = getCanvas();
    if (!canvas) throw new Error("SculptGL canvas not found");
    const points = Array.isArray(params.points) ? params.points : [];
    if (!points.length) throw new Error("points must not be empty");

    const normalized = params.normalized !== false;
    const button = Number.isFinite(params.button) ? params.button : 0;
    const mask = buttonsMask(button);
    const steps = Math.max(1, Math.min(Number(params.steps_per_segment) || 8, 100));
    const delayMs = Math.max(0, Math.min(Number(params.delay_ms) || 12, 200));
    const mods = {
      altKey: !!params.altKey,
      shiftKey: !!params.shiftKey,
      ctrlKey: !!params.ctrlKey,
    };

    const first = toClientCoords(canvas, points[0][0], points[0][1], normalized);
    dispatchPointer(canvas, "mousemove", { ...first, button: 0, buttons: 0, ...mods });
    dispatchPointer(canvas, "mousedown", { ...first, button, buttons: mask, ...mods });
    if (delayMs) await sleep(delayMs);

    let last = first;
    let totalEvents = 1;
    for (let i = 1; i < points.length; i++) {
      const next = toClientCoords(canvas, points[i][0], points[i][1], normalized);
      for (let s = 1; s <= steps; s++) {
        const t = s / steps;
        const cur = {
          clientX: last.clientX + (next.clientX - last.clientX) * t,
          clientY: last.clientY + (next.clientY - last.clientY) * t,
        };
        dispatchPointer(canvas, "mousemove", { ...cur, button, buttons: mask, ...mods });
        totalEvents++;
        if (delayMs) await sleep(delayMs);
      }
      last = next;
    }

    dispatchPointer(canvas, "mouseup", { ...last, button, buttons: 0, ...mods });
    return { ok: true, points: points.length, events_dispatched: totalEvents };
  }

  async function handleOrbit(params) {
    const sx = Number.isFinite(params.start_x) ? params.start_x : 0.5;
    const sy = Number.isFinite(params.start_y) ? params.start_y : 0.5;
    const dx = Number.isFinite(params.dx) ? params.dx : 0.15;
    const dy = Number.isFinite(params.dy) ? params.dy : 0.0;
    const button = Number.isFinite(params.button) ? params.button : 2;
    const steps = Math.max(1, Math.min(Number(params.steps) || 12, 100));
    const delayMs = Math.max(0, Math.min(Number(params.delay_ms) || 12, 200));
    return handleStroke({
      points: [[sx, sy], [sx + dx, sy + dy]],
      normalized: true,
      button,
      steps_per_segment: steps,
      delay_ms: delayMs,
    });
  }

  async function handleZoom(params) {
    const canvas = getCanvas();
    if (!canvas) throw new Error("SculptGL canvas not found");
    const deltaY = Number.isFinite(params.deltaY) ? params.deltaY : -120;
    const steps = Math.max(1, Math.min(Number(params.steps) || 3, 50));
    const pos = toClientCoords(
      canvas,
      Number.isFinite(params.x) ? params.x : 0.5,
      Number.isFinite(params.y) ? params.y : 0.5,
      true
    );
    for (let i = 0; i < steps; i++) {
      canvas.dispatchEvent(new WheelEvent("wheel", {
        bubbles: true,
        cancelable: true,
        clientX: pos.clientX,
        clientY: pos.clientY,
        deltaY,
        deltaMode: 0,
      }));
      await sleep(25);
    }
    return { ok: true, deltaY, steps };
  }

  async function handleKey(params) {
    const key = String(params.key || "");
    if (!key) throw new Error("key is required");
    const opts = {
      key,
      code: key.length === 1 ? `Key${key.toUpperCase()}` : key,
      keyCode: key.length === 1 ? key.toUpperCase().charCodeAt(0) : 0,
      which: key.length === 1 ? key.toUpperCase().charCodeAt(0) : 0,
      ctrlKey: !!params.ctrlKey,
      shiftKey: !!params.shiftKey,
      altKey: !!params.altKey,
      bubbles: true,
      cancelable: true,
    };
    const target = getCanvas() || document.body || window;
    window.dispatchEvent(new KeyboardEvent("keydown", opts));
    target.dispatchEvent(new KeyboardEvent("keydown", opts));
    await sleep(30);
    target.dispatchEvent(new KeyboardEvent("keyup", opts));
    window.dispatchEvent(new KeyboardEvent("keyup", opts));
    return { ok: true, key };
  }

  function listControls() {
    const nodes = Array.from(document.querySelectorAll("button, select, input, .gui-item, .gui-label, li"));
    const out = [];
    for (const el of nodes) {
      const rect = el.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) continue;
      const text = (el.innerText || el.textContent || el.getAttribute("title") || "").trim().replace(/\s+/g, " ");
      if (!text && el.tagName !== "INPUT" && el.tagName !== "SELECT") continue;
      out.push({
        tag: el.tagName.toLowerCase(),
        type: el.getAttribute("type") || undefined,
        text: text.slice(0, 80),
        value: (el.tagName === "INPUT" || el.tagName === "SELECT") ? el.value : undefined,
      });
      if (out.length >= 120) break;
    }
    return { count: out.length, controls: out };
  }

  function handleUiAction(params) {
    const action = String(params.action || "click");
    if (action === "list_controls") {
      return listControls();
    }
    let target = null;
    if (params.selector) {
      target = document.querySelector(params.selector);
    } else if (params.text) {
      const needle = String(params.text).trim().toLowerCase();
      const candidates = Array.from(document.querySelectorAll("button, select, input, label, li, div, span, a"));
      target = candidates.find((el) => {
        const t = (el.innerText || el.textContent || "").trim().toLowerCase();
        return t === needle || t.includes(needle);
      });
    }
    if (!target) {
      throw new Error(`UI element not found (selector=${params.selector || ""}, text=${params.text || ""})`);
    }
    if (action === "set_value") {
      if (target.tagName === "INPUT" || target.tagName === "SELECT") {
        target.value = params.value;
        target.dispatchEvent(new Event("input", { bubbles: true }));
        target.dispatchEvent(new Event("change", { bubbles: true }));
        return { ok: true, tag: target.tagName.toLowerCase(), value: target.value };
      }
      throw new Error(`Element <${target.tagName.toLowerCase()}> does not support set_value`);
    }
    target.click();
    return { ok: true, clicked: (target.innerText || target.tagName).trim().slice(0, 80) };
  }

  async function handleCapture() {
    const canvas = getCanvas();
    if (!canvas) throw new Error("SculptGL canvas not found");
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
    const dataUrl = canvas.toDataURL("image/png");
    const prefix = "data:image/png;base64,";
    const b64 = dataUrl.startsWith(prefix) ? dataUrl.slice(prefix.length) : "";
    return {
      width: canvas.width,
      height: canvas.height,
      image_base64: b64,
    };
  }

  function handleStatus() {
    const canvas = getCanvas();
    const rect = canvas ? canvas.getBoundingClientRect() : null;
    return {
      url: location.href,
      title: document.title,
      has_canvas: !!canvas,
      canvas_width: canvas ? canvas.width : 0,
      canvas_height: canvas ? canvas.height : 0,
      css_width: rect ? Math.round(rect.width) : 0,
      css_height: rect ? Math.round(rect.height) : 0,
    };
  }

  async function executeCommand(cmd) {
    const action = cmd.action;
    const params = cmd.params || {};
    switch (action) {
      case "status":
        return handleStatus();
      case "stroke":
        return handleStroke(params);
      case "orbit":
        return handleOrbit(params);
      case "zoom":
        return handleZoom(params);
      case "key":
        return handleKey(params);
      case "ui_action":
        return handleUiAction(params);
      case "capture":
        return handleCapture();
      default:
        throw new Error(`Unknown SculptGL action: ${action}`);
    }
  }

  function sendBg(msg) {
    return new Promise((resolve) => {
      try {
        chrome.runtime.sendMessage(msg, (resp) => {
          if (chrome.runtime.lastError) {
            resolve({ ok: false, error: chrome.runtime.lastError.message });
          } else {
            resolve(resp || { ok: false, error: "empty response" });
          }
        });
      } catch (err) {
        resolve({ ok: false, error: String(err) });
      }
    });
  }

  async function pollLoop() {
    log("Bridge started on", location.href);
    await sendBg({ type: "sculptgl_register", info: handleStatus() });
    while (true) {
      const resp = await sendBg({ type: "sculptgl_poll" });
      if (!resp || !resp.ok) {
        await sleep(2500);
        continue;
      }
      const cmd = resp.command;
      if (!cmd) continue;
      try {
        const result = await executeCommand(cmd);
        await sendBg({ type: "sculptgl_result", id: cmd.id, ok: true, result });
      } catch (err) {
        await sendBg({ type: "sculptgl_result", id: cmd.id, ok: false, error: String(err && err.message ? err.message : err) });
      }
    }
  }

  pollLoop();
})();
