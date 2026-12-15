# Mod Unity

El servidor MCP y el bridge de Unity viven por completo en esta carpeta. Para copiar el bridge a un proyecto:

```bat
runtime\python\python.exe mods\unity\install.py "RUTA_DEL_PROYECTO"
```

Unity lo compilará en `Assets/Editor/ZeroScriptBridge.cs`. Para cargar el servidor, cambia `mod.json` a `"enabled": true`, pulsa **Restart MCP** y aprueba la versión mostrada por Windows.
