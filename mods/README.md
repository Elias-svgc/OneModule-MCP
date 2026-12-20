# Mods de One Module Script

Cada subcarpeta dentro de `mods/` es un servidor MCP opcional. El bridge examina `mods/*` al arrancar y cuando se pulsa **Restart MCP** en la extensión. Una carpeta activa aporta un servidor MCP aislado cuyo directorio de trabajo (`cwd`) es su propia carpeta (o subproyecto detectado) por defecto; una carpeta mal formada muestra una alerta de Windows con el error, se registra en el log y no afecta a los demás servidores.

## 1. Con manifiesto `mod.json`

Un manifiesto por comando tiene esta forma:

```json
{
  "enabled": true,
  "command": "server.py",
  "args": [],
  "env": {},
  "cwd": "."
}
```

- Las rutas locales de `command` y `cwd` (opcional) son relativas a la propia carpeta del mod y no pueden salir de ella ni atravesar enlaces simbólicos.
- También puedes usar comandos de sistema (`npx`, `uvx`, `uv`, `node`, `.bat`, `.cmd`) o pegar directamente un bloque `{ "mcpServers": { "<nombre>": { ... } } }` de la documentación del servidor MCP.
- Para descargar un repositorio directamente desde **GitHub**, indica `"github"` (y opcionalmente `"ref"` para rama, tag o commit):
  ```json
  {
    "enabled": true,
    "github": "https://github.com/Coding-Solo/godot-mcp",
    "env": {
      "GODOT_PATH": "C:\\Ruta\\a\\Godot.exe"
    }
  }
  ```
  Al pulsar **Restart MCP** (o arrancar `start.bat`), Windows te pedirá dos aprobaciones separadas: primero para descargar desde esa URL de `github.com` en `mods/<carpeta>/repo/` (usando `git clone` o zipball HTTPS si no hay Git instalado) y después para aprobar la huella SHA-256 del servidor detectado.

## 2. Instalar por CLI desde GitHub

También puedes instalar un repositorio directamente desde la terminal con el Python embebido:

```powershell
.\runtime\python\python.exe mod_loader.py install https://github.com/Chrrxs/robloxstudio-mcp
.\runtime\python\python.exe mod_loader.py install https://github.com/Coding-Solo/godot-mcp
.\runtime\python\python.exe mod_loader.py install https://github.com/CoplayDev/unity-mcp
.\runtime\python\python.exe mod_loader.py list
```

Opciones útiles: `--name <carpeta>`, `--ref <rama|tag|commit>`, `--zip` (fuerza descarga ZIP en lugar de `git`) y `--overwrite`.

## 3. Autodetección sin `mod.json`

Si clonas o descomprimes un servidor MCP externo en `mods/<carpeta>/` sin crear `mod.json`, el cargador detecta automáticamente:

1. **Paquetes y monorepos Node.js / TypeScript (`package.json`)**:
   - Soporta `bin` y `main` en la raíz, así como monorepos con `"workspaces"` (`packages/*`, por ejemplo [`Chrrxs/robloxstudio-mcp`](https://github.com/Chrrxs/robloxstudio-mcp)).
   - Si el repositorio clonado aún no tiene `dist/` o `build/` compilado (por ejemplo [`Coding-Solo/godot-mcp`](https://github.com/Coding-Solo/godot-mcp)), tras aprobar el mod en Windows el bridge ejecuta automáticamente `npm install` y `npm run build` antes de iniciar `node`.
2. **Proyectos y subproyectos Python (`pyproject.toml`)**:
   - Soporta `pyproject.toml` en la raíz o en `Server/pyproject.toml` (por ejemplo [`CoplayDev/unity-mcp`](https://github.com/CoplayDev/unity-mcp), añadiendo automáticamente `--transport stdio` a `mcp-for-unity`).
   - Usa `.venv` local si ya existe; si requiere paquetes externos, emplea `uv run` o prepara `.venv` con una instalación completa de Python tras la aprobación del usuario.
3. **Scripts directos y ejecutables**:
   - Puntos de entrada Python comunes (`server.py`, `mcp_server.py`, `main.py`, `src/main.py`, `Server/src/main.py`) o un único `.py` en la raíz.
   - Scripts Node comunes (`dist/index.js`, `build/index.js`, `index.js`, `server.js`, `mcp.js`, `.mjs`).
   - Ejecutables locales (`server.exe`, `mcp.exe`, `<carpeta>.exe` o un único `.exe`) y scripts `.bat`/`.cmd`.

## 4. Ejemplos listos para MCP externos populares

Puedes instalarlos **clonando el repositorio** directamente dentro de `mods/` (autodetección) o creando una carpeta ligera con `mod.json`:

### Roblox Studio (`Chrrxs/robloxstudio-mcp`)
- **Clonando repositorio**: `git clone https://github.com/Chrrxs/robloxstudio-mcp mods/robloxstudio-mcp` (si quieres usar solo este servidor sin prefijos por colisión con `mods/roblox`, pon `"enabled": false` en `mods/roblox/mod.json`).
- **Con `npx` (`mods/robloxstudio-mcp/mod.json`)**:
  ```json
  {
    "enabled": true,
    "command": "npx",
    "args": ["-y", "@chrrxs/robloxstudio-mcp@latest"]
  }
  ```

### Godot (`Coding-Solo/godot-mcp`)
- **Clonando repositorio**: `git clone https://github.com/Coding-Solo/godot-mcp mods/godot-mcp` (si defines `ZS_GODOT_EXE` o `GODOT_PATH`, se pasa automáticamente al servidor).
- **Con `npx` (`mods/godot-mcp/mod.json`)**:
  ```json
  {
    "enabled": true,
    "command": "npx",
    "args": ["-y", "@coding-solo/godot-mcp"],
    "env": {
      "GODOT_PATH": "C:\\Ruta\\a\\Godot.exe"
    }
  }
  ```

### Unity (`CoplayDev/unity-mcp`)
- **Clonando repositorio**: `git clone https://github.com/CoplayDev/unity-mcp mods/unity-mcp` (detecta `Server/pyproject.toml` y lanza `mcp-for-unity --transport stdio`).
- **Con `uvx` (`mods/unity-mcp/mod.json`)**:
  ```json
  {
    "enabled": true,
    "command": "uvx",
    "args": ["--from", "mcpforunityserver", "mcp-for-unity", "--transport", "stdio"]
  }
  ```

## 5. Aprobación local y seguridad

Cada vez que se añade, habilita o modifica un mod, Windows muestra un diálogo con el estado (nuevo o modificado), origen, carpeta, directorio de trabajo, preparación inicial (si aplica), comando exacto y huella SHA-256 (ignorando cachés pesados como `node_modules` o `.venv`, pero verificando manifiestos, lockfiles y código). La aprobación se guarda localmente en `mods/.approved.json` (ignorada por Git).

- `mods/roblox/` está activo por defecto para conservar la conexión con StudioMCP oficial.
- `mods/godot/` y `mods/unity/` incluyen los puentes ligeros propios del proyecto (desactivados por defecto).
