# One Module Script — Puente MCP de Blender

Esta carpeta conserva el servidor MCP y el plugin de **Blender**. Godot y Unity son ahora mods autocontenidos en `mods/godot/` y `mods/unity/`; Roblox Studio está en `mods/roblox/`.

## Arquitectura

Cada motor tiene un servidor MCP por `stdio` que `bridge.py` lanza desde `config.json`, y un plugin ligero dentro del editor que escucha **solo en `127.0.0.1`** usando JSON por linea:

| Motor | Servidor MCP | Puerto TCP local | Plugin del editor | Modo sin GUI (CLI) |
|---|---|---|---|---|
| **Blender** | `engines/blender_mcp.py` | `17621` | `engines/plugins/blender_zeroscript_bridge.py` | `blender_run_headless` |

## 1. Registrar los servidores MCP en `config.json`

Desde la raiz del proyecto:

```powershell
# Ver estado actual (registro, ejecutables detectados y conexion TCP)
python engines/setup_engines.py status

# Activar Blender
python engines/setup_engines.py enable blender

# Quitar Blender del registro
python engines/setup_engines.py disable blender
```

Despues de modificar `config.json`, reinicia `bridge.py` (o usa **Restart MCP** en la extension). En el chat la IA podra listar los servidores con `list_mcp_servers` y consultar las herramientas de cada motor con `list_commands`.

## 2. Instalar el plugin en cada editor

### Blender (3.6+ / 4.x)
- Automatico: `python engines/setup_engines.py install-blender`
- Manual: en Blender abre **Edit > Preferences > Add-ons > Install...**, selecciona `engines/plugins/blender_zeroscript_bridge.py` y activa **One Module Script Live Bridge**.
- El panel aparece en la vista 3D (**tecla N > pestana ZeroScript**). Al activarse empieza a escuchar en `127.0.0.1:17621`.

### Godot 4 y Unity

Consulta `mods/godot/README.md` y `mods/unity/README.md`. Cada mod contiene su servidor, plugin, instalador y manifiesto, por lo que se habilita sin editar `config.json`.

## 3. Variables de entorno opcionales

- `ZS_BLENDER_EXE`, `ZS_BLENDER_HOST`, `ZS_BLENDER_PORT`
- `ZS_GODOT_EXE`, `ZS_GODOT_HOST`, `ZS_GODOT_PORT`
- `ZS_UNITY_EXE`, `ZS_UNITY_HOST`, `ZS_UNITY_PORT`
