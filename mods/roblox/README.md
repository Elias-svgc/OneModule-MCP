# Mod Roblox Studio

`server.py` busca el `StudioMCP.exe` más reciente de Roblox Studio y reenvía su stdio. Activa **Studio as MCP server** en Assistant Settings y deja `mod.json` habilitado. Al arrancar o reiniciar MCP, aprueba la huella del mod en la ventana de Windows.

El bridge detecta las herramientas de Studio, completa `studio_id` y `datamodel_type` cuando corresponde, y la extensión muestra la guía Luau solo si este mod está cargado.
