// Quick Node smoke test for core/config.js buildHandoffPrompt (run: node test-handoff.js). Not shipped.
const ZS = require("./core/config.js");

const ok = (name, cond) => {
  console.log((cond ? "PASS" : "FAIL") + "  " + name);
  if (!cond) process.exitCode = 1;
};

// 1. Basic handoff with all fields
const full = ZS.buildHandoffPrompt({
  provider: "Gemini",
  reason: "provider_error",
  url: "https://gemini.google.com/app/abc123",
  timestamp: "2026-12-14 23:45:00",
  lastUserRequest: "Termina la Fase 2 del relevo de sesion",
  recentTools: ["pc_read(core/main.js)", "pc_edit(core/main.js)"],
  recentTurns: [
    { role: "User", text: "Revisa el menu" },
    { role: "Gemini", text: "Listo, agregue la seccion Session handoff." },
  ],
});
ok("includes app header", full.includes("[Resumen para continuar — One Module Script]"));
ok("maps provider_error label", full.includes("Origen: Gemini (el proveedor mostró un error) | Capturado: 2026-12-14 23:45:00"));
ok("includes url", full.includes("URL: https://gemini.google.com/app/abc123"));
ok("includes resume instructions", full.includes("pc_system_info") && full.includes("ESTADO_TAREA.md"));
ok("includes latest user request", full.includes("Último pedido del usuario:\nTermina la Fase 2 del relevo de sesion"));
ok("includes recent tools", full.includes("- pc_read(core/main.js)") && full.includes("- pc_edit(core/main.js)"));
ok("includes recent turns", full.includes("User: Revisa el menu") && full.includes("Gemini: Listo, agregue la seccion Session handoff."));

// 2. Defaults & unknown reason fallback
const minimal = ZS.buildHandoffPrompt({ reason: "custom_reason" });
ok("defaults provider to AI", minimal.includes("Origen: AI (custom_reason)"));
ok("omits empty optional sections", !minimal.includes("Último pedido del usuario:") && !minimal.includes("Acciones recientes de herramientas") && !minimal.includes("Fragmento reciente del chat:"));

// 3. Truncation respects maxChars
const longText = "A".repeat(1000);
const truncated = ZS.buildHandoffPrompt({
  provider: "ChatGPT",
  reason: "context_limit",
  lastUserRequest: longText,
  maxChars: 350,
});
ok("truncates when exceeding maxChars", truncated.endsWith("[…resumen recortado para que quepa…]") && truncated.length <= 350);

// An unusually tiny budget cannot hold both content and a useful truncation
// marker. It must still be respected exactly instead of overflowing.
const tiny = ZS.buildHandoffPrompt({ lastUserRequest: longText, maxChars: 20 });
ok("always respects tiny maxChars", tiny.length === 20);
