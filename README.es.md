[English](README.md) · **Español**

# One Module Script — Puente MCP Local en Windows para Chats de IA Web y Escritorio

**One Module Script** es un puente local Model Context Protocol (MCP) de código abierto y una extensión Manifest V3 para Windows 10/11 (GPL-3.0). Conecta 12 chats de IA web —como ChatGPT, Claude, Gemini y DeepSeek— y clientes como Claude Desktop con tus archivos locales, terminal, mods de motores 3D y `SKILL.md` sin claves API.

> **Versión Beta (objetivo `v1.0.0-beta.1`)** — antes *ZeroScript Modify*, derivado de [ZeroScript-Free](https://github.com/sebattfg/ZeroScript-Free). Se distribuye bajo la licencia **GNU GPL-3.0** y mantiene los avisos de autoría y atribución del proyecto original. Consulta [LICENSE](LICENSE) y [NOTICE.md](NOTICE.md).

---

## Vista rápida

<!-- ESPACIO PARA DEMO: Reemplaza este bloque por ![Demostración de One Module Script](assets/demo.gif) (recomendado: 1280x720, < 5 MB) mostrando start.bat + barra en el navegador + ejecución de herramienta -->
> **Espacio reservado para captura o GIF (`assets/demo.gif` / `assets/demo.png`)**
> *Flujo real:* `start.bat` inicia el puente local WebSocket-a-MCP en `127.0.0.1:17613` → la extensión de Chrome/Edge añade una barra ligera en tu chat de IA → cada edición, comando, captura de ventana o mod MCP externo requiere tu autorización local.

---

## Tabla de compatibilidad real

### 1. Chats de IA web (mediante la extensión de Chrome / Edge)

| Proveedor de IA web | Dominios soportados | Notas |
| :--- | :--- | :--- |
| **DeepSeek** | `chat.deepseek.com` | Soporte completo de bucle de comandos |
| **Claude** | `claude.ai` | Soporte completo de texto e imágenes MCP |
| **ChatGPT** | `chatgpt.com`, `chat.openai.com` | Lectura completa de CodeMirror y recordatorios de contexto |
| **Google Gemini** | `gemini.google.com` | Adaptador para editor Angular/Quill |
| **Google AI Studio** | `aistudio.google.com` | Sesiones largas para desarrollo |
| **Grok** | `grok.com` | Soporte completo de bucle de comandos |
| **Mistral Le Chat** | `chat.mistral.ai` | Soporte completo de bucle de comandos |
| **Kimi** | `kimi.ai`, `www.kimi.ai` | Adaptador para editor Lexical |
| **Qwen** | `chat.qwen.ai` | Captura de stream SSE y protección de Monaco |
| **GLM (Z.ai)** | `chat.z.ai` | Adaptador para bloques de código en Svelte |
| **Meta AI** | `meta.ai`, `www.meta.ai` | Adaptador de editor React |
| **Arena / LMArena** | `arena.ai`, `lmarena.ai`, `chat.lmsys.org` | Usar en modo **Direct** |

### 2. Clientes MCP de escritorio (`stdio` directo, sin navegador)

`pc_agent_mcp.py` habla las versiones del protocolo MCP `2024-11-05` a `2025-11-25` por `stdio` y se conecta directamente con **Claude Desktop**, **Antigravity**, **OpenCode**, **Cursor**, **Windsurf**, **Cline** y **Continue**. Consulta [MCP_CLIENTS.md](MCP_CLIENTS.md).

### 3. Motores modulares (`mods/` y `engines/`) y Skills (`skills/`)

| Módulo / Capacidad | Ubicación | Estado inicial | Funcionamiento |
| :--- | :--- | :--- | :--- |
| **Agente de PC (`23` herramientas)** | `pc_agent_mcp.py` | **Activado** | Lectura/escritura/edición, glob, grep, PowerShell, capturas protegidas, OCR de ventanas, skills y buzón local entre IAs |
| **Roblox Studio** | `mods/roblox/` | **Activado** | Conecta con `StudioMCP.exe` oficial, autocompleta `studio_id` y soporta bloques `###LUA###` |
| **Godot 4** | `mods/godot/` | Desactivado | Puente TCP GDScript propio (`127.0.0.1:17622`) + instalador, o servidor externo `@coding-solo/godot-mcp` |
| **Unity Editor** | `mods/unity/` | Desactivado | Puente C# propio (`127.0.0.1:17623`) + instalador, o servidor externo `CoplayDev/unity-mcp` |
| **Blender 3.6+ / 4.x** | `engines/blender_mcp.py` | Opcional | Add-on TCP en vivo (`127.0.0.1:17621`) + ejecución sin interfaz (CLI) |
| **SculptGL (Navegador)** | `engines/sculptgl_mcp.py` | **Activado** | Puente local `127.0.0.1:17624` (restringido por `Origin`/`Host`) para trazos, cámara y capturas PNG |
| **Mods MCP externos desde GitHub** | `mod_loader.py` | Bajo demanda | Autodetecta o instala repositorios Node/TypeScript (`workspaces`) y Python (`pyproject.toml`) con aprobación SHA-256 en Windows |
| **Skills reutilizables (`SKILL.md`)** | `skill_loader.py` | Bajo demanda | Carga archivos `.md` / carpetas `SKILL.md` locales o desde GitHub mediante `skill_list` y `skill_read` |

---

## Comparativa honesta frente a alternativas

| Criterio | Chat de IA web por sí solo | Agentes de escritorio / CLI (Cursor, Claude Code, Claude Desktop) | One Module Script |
| :--- | :--- | :--- | :--- |
| **Requiere clave API o suscripción de IDE** | No (funciona con cuentas gratuitas) | Requiere suscripción o pago por tokens en uso intensivo | **No requiere clave API**; aprovecha tus chats web actuales **y/o** clientes MCP de escritorio |
| **Acceso directo a archivos y terminal local** | No (copiar y pegar manual) | Sí (nativo) | **Sí** (acotado a la carpeta de trabajo con confirmación) |
| **Cambio de IA cuando se agota la cuota** | Copiar y pegar manual | Atado al cliente/API configurado | **Relevo de sesión en 1 clic** (*Continuar en otro chat*) + vigilante de diffs 48 h (`vigilante_cambios.py`) |
| **Servidores MCP externos y `SKILL.md`** | No disponibles en chats web estándar | MCP y skills nativos | **Soportados** en los 12 chats web y en clientes de escritorio vía `mod_loader.py` y `skill_loader.py` |
| **Mecanismo de transporte** | Solo interfaz web | Tool-calling nativo por API / MCP stdio | MCP stdio nativo en escritorio; bloques JSON / `###LUA###` parseados localmente en chats web |
| **Límites reales a considerar** | Cualquier navegador | Multiplataforma | **Enfocado en Windows 10/11**; si un chat web cambia su DOM puede requerir actualizar su adaptador |

---

## Instalación rápida y verificable

### Requisitos
- **Windows 10 o Windows 11** (64 bits).
- **Google Chrome** o **Microsoft Edge**.
- *(No necesitas instalar Python en el sistema: `start.bat` descarga y verifica por SHA-256 un entorno Python 3.12 embebido en `runtime\python\`).*

### Pasos

1. **Clona o descomprime el repositorio:**
   ```powershell
   git clone https://github.com/Elias136189/One-Module-Script.git
   cd "One-Module-Script"
   ```
2. **Inicia el puente local:**
   ```bat
   start.bat
   ```
   Mantén abierta la ventana `One Module Script Bridge` mientras trabajes. La primera vez genera `pc_agent_config.json` desde `pc_agent_config.example.json` (con `allow_shell: false` y `allow_outside_workspace: false` por defecto).
3. **Carga la extensión en el navegador:**
   - Abre `chrome://extensions` (Chrome) o `edge://extensions` (Edge).
   - Activa el **Modo de desarrollador**.
   - Pulsa **Cargar descomprimida** y elige la carpeta `zeroscript-extension` dentro del proyecto.
4. **Conecta tu chat de IA:**
   - Abre cualquiera de los chats compatibles (por ejemplo `https://chat.deepseek.com`, `https://claude.ai`, `https://chatgpt.com` o `https://gemini.google.com`).
   - Pulsa **Start agent** en la barra superior de One Module Script y pídele ayuda con tu proyecto.

### Opcional: Instalar Mods MCP o Skills externos desde GitHub

```powershell
# Instalar servidores MCP externos en mods/ (pediran aprobacion SHA-256 en Windows al reiniciar MCP)
.\runtime\python\python.exe mod_loader.py install https://github.com/Chrrxs/robloxstudio-mcp
.\runtime\python\python.exe mod_loader.py install https://github.com/Coding-Solo/godot-mcp
.\runtime\python\python.exe mod_loader.py install https://github.com/CoplayDev/unity-mcp

# Instalar un skill SKILL.md desde un repositorio o subcarpeta de GitHub en skills/
.\runtime\python\python.exe skill_loader.py install https://github.com/anthropics/skills/tree/main/skills/frontend-design
```

### Verificar la instalación localmente

```powershell
.\runtime\python\python.exe comprobar_proyecto.py
.\runtime\python\python.exe pc_agent_mcp.py --check
.\runtime\python\python.exe -m unittest discover -s tests
```

---

## Seguridad, privacidad y control del usuario

- **Solo localhost y origen verificado:** `bridge.py` (`ws://127.0.0.1:17613`), `sculptgl_mcp.py` (`127.0.0.1:17624`) y `chat-local` (`127.0.0.1:8765`) escuchan únicamente en `127.0.0.1` y rechazan cabeceras `Origin` y `Host` no autorizadas. Soporta token HMAC opcional con `ZS_BRIDGE_TOKEN`.
- **Confinamiento al espacio de trabajo:** las escrituras y comandos piden confirmación en el navegador por defecto; cualquier intento de acceder o ejecutar fuera de la carpeta configurada abre un diálogo nativo Sí/No en Windows.
- **Permiso por cada captura:** `pc_screenshot`, `pc_window_capture` y `pc_window_text` piden permiso en Windows en **cada** intento y excluyen gestores de contraseñas y billeteras (`keepass`, `bitwarden`, `1password`, `monero-wallet`, `electrum`, `ledger`, `trezor`, etc.).
- **Mods y Skills con huella SHA-256:** cada elemento en `mods/` y `skills/` requiere aprobación local (`mods/.approved.json`, `skills/.approved.json`). Si cambia un solo byte, vuelve a pedir autorización.
- **Coordinación multi-IA horizontal (opcional):** varias IAs pueden colaborar mediante un buzón JSON local sin agente jefe, con bloqueo optimista por archivo (`.zs.lock`), detección de ciclos y tratamiento de mensajes entre IAs como datos no confiables.

---

## Documentación adicional y licencia

- [English — Main Documentation](README.md)
- [Guía de programas opcionales y mods MCP](mods/README.md)
- [Guía de Skills (`SKILL.md`)](skills/README.md)
- [Guía de Blender y motores](engines/README.md)
- [Conectar clientes MCP de escritorio y buzón compartido](MCP_CLIENTS.md)
- [Documentación técnica de arquitectura](PROYECTO.md)
- [Historial de cambios](CHANGELOG.md)
- **Licencia:** [GNU General Public License v3.0](LICENSE) · [Avisos de atribución](NOTICE.md)
