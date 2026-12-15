# Mod Godot 4

El servidor MCP y el plugin viven por completo en esta carpeta. Para instalar el plugin en un proyecto:

```bat
runtime\python\python.exe mods\godot\install.py "RUTA_DEL_PROYECTO"
```

Después actívalo en **Proyecto > Configuración del Proyecto > Plugins > ZeroScript Bridge**. Para cargar el servidor, cambia `mod.json` a `"enabled": true`, pulsa **Restart MCP** y aprueba la versión mostrada por Windows.
