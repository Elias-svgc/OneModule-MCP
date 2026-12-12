# Estado de tarea - ZeroScriptModify

## Objetivo
Consolidar el estado actual del repositorio ZeroScriptModify (infraestructura Windows 11, motores MCP en `engines/` y puente SculptGL), mantener las validaciones y pruebas en verde, y preparar las mejoras de flujo para planes gratuitos (captura de estado, portapapeles y cambio de cuenta/IA).

## Decisiones
- Mantener los commits locales limpios y separados por ambito: (1) infraestructura Windows/vigilante y validacion de proyecto, (2) motores MCP (`engines/`, `launch_studio_mcp.py`, SculptGL y pruebas).
- No versionar artefactos locales ajenos al fork (`TheTribezBot_refactor/`, `studio_window.png`).
- `comprobar_proyecto.py` debe validar tambien los modulos de `engines/`, `launch_studio_mcp.py`, `tests/test_engines.py` y los 25 `host_permissions` actuales de `zeroscript-extension/manifest.json`.

## En curso / Responsable
- Responsable: Gemini-NeonAlto
- Fase 1 completada: `comprobar_proyecto.py` sin avisos, `unittest` 14/14 OK y commits locales consolidados.

## Pendientes
- Fase 2: Implementar captura de estado / relevo al portapapeles en `zeroscript-extension/core/main.js` y `core/config.js`, accesible desde menu y banner de `context_limit` / limite de cuota para cuentas gratuitas.
- Fase 3: Ampliar `tests/test_engines.py` con pruebas HTTP de `engines/sculptgl_mcp.py` y verificar el ciclo completo del puente SculptGL (`background.js` + `providers/sculptgl.js`).
- Fase 4: Actualizar `PROYECTO.md` y `CHANGELOG.md` con el port 1.9.2, `pc_read_image`, `engines/` y SculptGL.
