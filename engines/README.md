# ZeroScriptModify — Puentes MCP para Motores (Blender, Godot y Unity)

Esta carpeta contiene servidores MCP locales (100 % biblioteca estandar de Python, compatibles con el Python embebido de `runtime/python/`) y los plugins de editor para controlar **Blender**, **Godot 4** y **Unity** desde ZeroScriptModify.

## Arquitectura

Cada motor tiene un servidor MCP por `stdio` que `bridge.py` lanza desde `config.json`, y un plugin ligero dentro del editor que escucha **solo en `127.0.0.1`** usando JSON por linea:

| Motor | Servidor MCP | Puerto TCP local | Plugin del editor | Modo sin GUI (CLI) |
|---|---|---|---|---|
| **Blender** | `engines/blender_mcp.py` | `17621` | `engines/plugins/blender_zeroscript_bridge.py` | `blender_run_headless` |
| **Godot 4** | `engines/godot_mcp.py` | `17622` | `engines/plugins/godot_zeroscript_bridge/` | `godot_run_headless` |
| **Unity** | `engines/unity_mcp.py` | `17623` | `engines/plugins/unity_zeroscript_bridge/Editor/ZeroScriptBridge.cs` | `unity_run_batchmode` |

## 1. Registrar los servidores MCP en `config.json`

Desde la raiz del proyecto:

```powershell
# Ver estado actual (registro, ejecutables detectados y conexion TCP)
python engines/setup_engines.py status

# Activar todos (o elegir solo uno/varios: blender godot unity)
python engines/setup_engines.py enable all
python engines/setup_engines.py enable blender godot

# Quitar del registro
python engines/setup_engines.py disable unity
```

Despues de modificar `config.json`, reinicia `bridge.py` (o usa **Restart MCP** en la extension). En el chat la IA podra listar los servidores con `list_mcp_servers` y consultar las herramientas de cada motor con `list_commands`.

## 2. Instalar el plugin en cada editor

### Blender (3.6+ / 4.x)
- Automatico: `python engines/setup_engines.py install-blender`
- Manual: en Blender abre **Edit > Preferences > Add-ons > Install...**, selecciona `engines/plugins/blender_zeroscript_bridge.py` y activa **ZeroScriptModify Live Bridge**.
- El panel aparece en la vista 3D (**tecla N > pestana ZeroScript**). Al activarse empieza a escuchar en `127.0.0.1:17621`.

### Godot 4
- Automatico: `python engines/setup_engines.py install-godot "RUTA_DEL_PROYECTO"`
- Manual: copia `engines/plugins/godot_zeroscript_bridge/` dentro del proyecto como `res://addons/zeroscript_bridge/`.
- En Godot abre **Proyecto > Configuracion del Proyecto > Plugins** y activa **ZeroScript Bridge** (`127.0.0.1:17622`).

### Unity (2021.3+ / 2022.3+ / Unity 6)
- Automatico: `python engines/setup_engines.py install-unity "RUTA_DEL_PROYECTO"`
- Manual: copia `engines/plugins/unity_zeroscript_bridge/Editor/ZeroScriptBridge.cs` en `Assets/Editor/ZeroScriptBridge.cs`.
- Unity lo compila automaticamente y abre el servidor en `127.0.0.1:17623` (controles manuales en **Tools > ZeroScript Bridge**).

## 3. Variables de entorno opcionales

- `ZS_BLENDER_EXE`, `ZS_BLENDER_HOST`, `ZS_BLENDER_PORT`
- `ZS_GODOT_EXE`, `ZS_GODOT_HOST`, `ZS_GODOT_PORT`
- `ZS_UNITY_EXE`, `ZS_UNITY_HOST`, `ZS_UNITY_PORT`
