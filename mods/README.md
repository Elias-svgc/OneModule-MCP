# Mods de ZeroScriptModify

Cada subcarpeta es un programa opcional. El bridge examina `mods/*/mod.json` al arrancar y cuando se pulsa **Restart MCP**. Una carpeta activa aporta un servidor MCP aislado; una carpeta mal formada o incompleta muestra una alerta de Windows con el error, se informa en el log y no afecta a los demás servidores. Rechazar una aprobación no se trata como error.

Un manifiesto por comando tiene esta forma:

```json
{
  "enabled": true,
  "command": "server.py",
  "args": [],
  "env": {}
}
```

Las rutas de `command` son relativas a la propia carpeta del mod y no pueden salir de ella. Una vez que el usuario habilita o modifica un mod, ZeroScript muestra una autorización de Windows que identifica la carpeta y su huella. La aprobación se guarda solo en `mods/.approved.json` (ignorada por Git) y deja de servir al cambiar cualquier archivo del mod.

- `roblox/` está activo por defecto para conservar la conexión existente con StudioMCP.
- `godot/` y `unity/` están incluidos pero desactivados por defecto, como lo estaban antes al no aparecer en `config.json`. Cambia únicamente su `mod.json` a `"enabled": true`, reinicia MCP y aprueba el cambio para activarlos.

Los manifiestos de URL están reservados para la siguiente fase: el bridge actual solo transporta MCP por stdio.
