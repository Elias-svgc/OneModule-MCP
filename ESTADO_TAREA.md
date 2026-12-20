# Estado de tarea - One Module Script

## Objetivo
Consolidar el estado actual del repositorio One Module Script (infraestructura Windows 11, cargador seguro de mods MCP externos y puente SculptGL), manteniendo todas las validaciones y pruebas en verde.

## Decisiones
- Mantener los commits locales limpios y sin rutas personales ni artefactos ajenos (`studio_window.png`).
- `comprobar_proyecto.py` valida todos los módulos Python activos (incluidos `window_tools.py` y todas las suites de `tests/`), los manifiestos `mods/*/mod.json` y los 25 `host_permissions` de `zeroscript-extension/manifest.json`, ignorando cachés locales (`node_modules`, `.venv`).
- El puente HTTP local de SculptGL (`engines/sculptgl_mcp.py`) restringe `Host` y `Origin` igual que `bridge.py` y `chat-local`, sin exponer `Access-Control-Allow-Origin: *` a páginas web arbitrarias.

## En curso / Responsable
- Responsable: Antigravity
- Fase 1 completada: infraestructura Windows, `comprobar_proyecto.py` actualizado y validaciones de proyecto completas.
- Fase 2 completada: relevo de sesión (`buildHandoffPrompt` en `core/config.js`, **Continuar en otro chat** en `core/main.js` y `zeroscript-extension/test-handoff.js` en verde).
- Fase 3 completada: soporte completo de mods MCP externos (`Chrrxs/robloxstudio-mcp`, `Coding-Solo/godot-mcp`, `CoplayDev/unity-mcp`) e instalación directa desde URL de GitHub tanto para `mods/` (`mod_loader.py`) como para `skills/` (`skill_loader.py` + herramientas MCP `skill_list` y `skill_read`), protección `Origin`/`Host` en SculptGL y cobertura de pruebas ampliada.

## Roblox Studio (Claude, 2026-12-14)
- Hecho: port del soporte Roblox desde `ZeroScript-Free-master` (ver `CHANGELOG.md`), incluido junto con `pc_screenshot`. Respaldo en `backups/roblox-mcp-20261214/`.
- Probado en vivo: puente + parser ejecutan `###LUA###` en Studio y los errores llegan como error.

## Programas abiertos (Codex, 2026-12-14)
- Hecho: localización de ventanas por nombre (`pc_processes`) y fijación por sesión (`pc_target_add`, `pc_target_remove`, `pc_target_clear`) con confirmación nativa por captura/OCR en `window_tools.py`.

## Mods: Roblox, Godot, Unity y MCP externos
- `mods/roblox/`, `mods/godot/` y `mods/unity/` contienen los servidores integrados; `mcp_base.py` permanece como base común en la raíz.
- `mod_loader.py` ignora `node_modules`/`.venv` sin atravesarlos en `mod_digest`, soporta `mod.json` (incluidos bloques `mcpServers`, `npx` y `uvx`), monorepos `workspaces` (`Chrrxs/robloxstudio-mcp`), proyectos Node/TypeScript con bootstrap tras aprobación (`Coding-Solo/godot-mcp` + `GODOT_PATH`) y subproyectos Python `Server/pyproject.toml` (`CoplayDev/unity-mcp` con `--transport stdio`).
- `bridge.py` selecciona automáticamente el `.venv` local de cada mod Python, ejecuta `.bat`/`.cmd` y `npx` con rutas con espacios mediante `cmd.exe /d /s /c`, ejecuta el bootstrap únicamente tras aprobación de Windows y difunde `broadcast_status()` al terminar `restart_mcp`.

## Pendientes
- Actualizar `PROYECTO.md` y `CHANGELOG.md` cuando se cierre la siguiente versión etiquetada.
