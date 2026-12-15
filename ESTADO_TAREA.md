# Estado de tarea - ZeroScriptModify

## Objetivo
Consolidar el estado actual del repositorio ZeroScriptModify (infraestructura Windows 11, mods MCP y puente SculptGL), mantener las validaciones y pruebas en verde, y preparar las mejoras de flujo para planes gratuitos (captura de estado, portapapeles y cambio de cuenta/IA).

## Decisiones
- Mantener los commits locales limpios y separados por ambito: (1) infraestructura Windows/vigilante y validacion de proyecto, (2) motores MCP/mods, SculptGL y pruebas.
- No versionar artefactos locales ajenos al fork (`TheTribezBot_refactor/`, `studio_window.png`).
- `comprobar_proyecto.py` debe validar `mcp_base.py`, los mods instalados, `tests/test_engines.py`, `tests/test_mods.py` y los 25 `host_permissions` actuales de `zeroscript-extension/manifest.json`.

## En curso / Responsable
- Responsable: Gemini-NeonAlto
- Fase 1 completada: `comprobar_proyecto.py` sin avisos, `unittest` 14/14 OK y commits locales consolidados.
- Fase 2 completada: relevo de sesión (`buildHandoffPrompt` exportado en `core/config.js`, sección y listeners **Continuar en otro chat** en `core/main.js`, `handoffReason: "provider_error"` en el banner de error del proveedor y pruebas en `zeroscript-extension/test-handoff.js` pasando).

## Roblox Studio (Claude, 2026-12-14)
- Hecho: port del soporte Roblox desde `ZeroScript-Free-master` (ver `CHANGELOG.md`), incluido en el commit local del 2026-12-14 junto con `pc_screenshot`. Respaldo en `backups/roblox-mcp-20261214/`.
- Probado en vivo (2026-12-14, solo lectura): puente + parser ejecutan `###LUA###` en Studio y los errores llegan como error. Falta probar desde la extension en el navegador.
- No portado: indicador de estado de Studio en el popup.

## Programas abiertos (Codex, 2026-12-14)
- Hecho: la IA puede localizar ventanas por nombre (`pc_processes`), fijar varios programas ya abiertos para una tarea (`pc_target_add`) y soltarlos de forma individual o conjunta cuando el usuario lo pide (`pc_target_remove` / `pc_target_clear`).
- Seguridad: los programas fijados son propios de cada proceso de IA; solo ellos se pueden consultar. Cada imagen u OCR requiere confirmación nativa, las ventanas minimizadas no se restauran y gestores de contraseñas/monederos se excluyen.
- Validado: suite Python y comprobación de proyecto en verde; `tests/test_windows.py` cubre el flujo y sus límites.

## Mods: Roblox, Godot y Unity (Codex, 2026-12-14)
- Hecho: `mods/roblox/`, `mods/godot/` y `mods/unity/` ya contienen sus servidores; Godot y Unity incluyen además sus plugins e instaladores. `mcp_base.py` queda como componente común en la raíz.
- El bridge descubre `mods/*/mod.json` al iniciar y al ejecutar Restart MCP. Solo carga un mod habilitado que compile y que el usuario haya aprobado para la huella exacta de su carpeta; las carpetas inválidas, incompletas o rechazadas se omiten sin reinicios.
- Compatibilidad: Roblox sigue habilitado; Godot y Unity se mantienen deshabilitados por defecto, igual que antes cuando no estaban en `config.json`. Blender y SculptGL no se movieron en esta fase.

## Pendientes
- Fase 3: Ampliar `tests/test_engines.py` con pruebas HTTP de `engines/sculptgl_mcp.py` y verificar el ciclo completo del puente SculptGL (`background.js` + `providers/sculptgl.js`).
- Fase 4: Actualizar `PROYECTO.md` y `CHANGELOG.md` con el port 1.9.2, `pc_read_image`, `engines/` y SculptGL.
