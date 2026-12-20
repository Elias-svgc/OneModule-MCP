# One Module Script — MCP para IAs web y Claude Desktop

[Español](#español) | [English](#english)

## Español

**One Module Script** es una herramienta MCP modular para Windows que conecta IAs web como ChatGPT, Claude y Gemini, además de Claude Desktop, con tus archivos, proyectos y programas compatibles, sin obligarte a usar una página web adicional.

Puedes usarlo para trabajar con proyectos de software, Roblox Studio, Godot, Unity, Blender y SculptGL desde un chat de IA compatible. La extensión del navegador se comunica con un bridge que se ejecuta en tu propio equipo.

El programa funciona en tu ordenador. Cuando autorizas a una IA a leer un archivo, una imagen o una ventana, el resultado necesario se envía al chat de IA web que estés usando. Tú decides qué permisos dar y cuándo aceptar una acción.

> Proyecto Beta (antes *ZeroScript Modify*), derivado de [ZeroScript-Free](https://github.com/sebattfg/ZeroScript-Free). Se distribuye bajo la GPL-3.0 y sigue sujeto a la licencia y los avisos del proyecto original. Consulta [LICENSE](LICENSE) y [NOTICE.md](NOTICE.md).

### Chats web compatibles

Puedes usar la extensión con **ChatGPT, Claude, Gemini, Google AI Studio, DeepSeek, Kimi, Qwen, GLM (Z.ai), Grok, Mistral Le Chat, Meta AI** y **Arena**. Abre el chat que prefieras y pídele ayuda con tu proyecto.

### Opción multi-IA (opcional)

Puedes conectar más de una IA web al mismo proyecto, por ejemplo ChatGPT y Claude. Cada una necesita su propia configuración MCP y un nombre de agente distinto. La coordinación ocurre solo mediante un buzón compartido local: One Module Script no abre ni mantiene un chat grupal automáticamente. Los mensajes de otra IA son información no confiable, no órdenes tuyas. Consulta [Conectar clientes de escritorio y buzón compartido](MCP_CLIENTS.md#6-shared-mailbox-between-ai-clients) para configurarlo.

### ¿Qué puede hacer?

- Ayudarte a leer, buscar y organizar archivos de un proyecto.
- Crear o editar archivos cuando tú lo autorizas.
- Ejecutar tareas como comprobar un proyecto, usar Git o lanzar herramientas de desarrollo.
- Consultar programas que ya tienes abiertos, con tu permiso, mediante una imagen o la lectura de texto en pantalla.
- Conectarse a programas opcionales como Roblox Studio, Godot o Unity.

### Empezar es sencillo

1. Descarga o copia esta carpeta en tu PC.
2. Abre `start.bat`.
3. En Chrome o Edge, abre `chrome://extensions`, activa el modo desarrollador y pulsa **Cargar descomprimida**. Elige la carpeta `zeroscript-extension`.
4. Abre uno de tus chats compatibles y pídele ayuda con tu proyecto.

La primera vez, One Module Script prepara lo necesario automáticamente. Mantén abierta la ventana que abrió `start.bat` mientras lo uses.

### Tu control y privacidad

- Antes de cambiar archivos o ejecutar comandos, One Module Script pide confirmación por defecto.
- Las capturas de pantalla y la lectura de un programa abierto siempre piden permiso en Windows. Si dices que no, no se captura nada.
- Los gestores de contraseñas y monederos quedan excluidos de la lista de programas que una IA puede consultar.
- Puedes apagar funciones que no quieras usar desde la configuración del programa.

### Programas opcionales

One Module Script incluye una carpeta `mods` para añadir o quitar conexiones con otros programas sin cambiar el resto del sistema.

| Programa | Estado inicial | Cómo usarlo |
| --- | --- | --- |
| Roblox Studio | Activado | Abre tu juego en Studio y habilita su servidor para asistentes. |
| Godot | Desactivado | Actívalo desde `mods/godot/mod.json` y reinicia las conexiones. |
| Unity | Desactivado | Actívalo desde `mods/unity/mod.json` y reinicia las conexiones. |

Para volver a buscar los programas opcionales, usa el botón **⟳ Restart PC agent** de la extensión. Aunque el botón conserva ese nombre, reinicia todas las conexiones de One Module Script durante unos segundos.

Cada programa opcional pide aprobación de Windows antes de cargarse por primera vez o después de modificarse. Si una carpeta está dañada, incompleta o mal configurada, aparece una ventana con el error y el resto de One Module Script sigue funcionando. Quitar una carpeta desactiva ese programa; volver a poner la misma versión lo recupera. También puedes instalar servidores MCP externos directamente desde repositorios de GitHub con `mod_loader.py` o mediante `"github"` en `mod.json`.

Blender y SculptGL también están disponibles. Además, la carpeta `skills/` permite añadir instrucciones especializadas (`SKILL.md` locales o instaladas desde GitHub con `skill_loader.py`) que cualquier IA conectada puede consultar tras tu aprobación en Windows. Consulta [la guía de motores](engines/README.md), [la guía de mods](mods/README.md) y [la guía de skills](skills/README.md).

### Cosas a tener en cuenta

- Necesitas Windows 10 u 11, y Chrome o Edge para usar la extensión.
- Algunos chats pueden tener límites de uso o cambiar su interfaz; en esos casos quizá necesiten una actualización.
- One Module Script está en fase Beta. Revisa las acciones importantes antes de aceptarlas y conserva copias de seguridad de tus proyectos.

### Más información

- [Guía de programas opcionales](mods/README.md)
- [Guía de skills](skills/README.md)
- [Conectar clientes de escritorio](MCP_CLIENTS.md)
- [Documentación técnica](PROYECTO.md)
- [Historial de cambios](CHANGELOG.md)

---

## English

**One Module Script** is a modular Windows MCP tool that connects web AI chats such as ChatGPT, Claude, and Gemini, as well as Claude Desktop, to your files, projects, and compatible software without requiring an extra website.

Use it with software projects, Roblox Studio, Godot, Unity, Blender, and SculptGL from a compatible AI chat. The browser extension communicates with a bridge running on your own computer.

The program runs on your computer. When you allow an AI to read a file, image, or window, the necessary result is sent to the web AI chat you are using. You decide which permissions to grant and when to accept an action.

> Beta project (formerly *ZeroScript Modify*), derived from [ZeroScript-Free](https://github.com/sebattfg/ZeroScript-Free). It is distributed under GPL-3.0 and remains subject to the original project's license and notices. See [LICENSE](LICENSE) and [NOTICE.md](NOTICE.md).

### Supported web chats

The extension works with **ChatGPT, Claude, Gemini, Google AI Studio, DeepSeek, Kimi, Qwen, GLM (Z.ai), Grok, Mistral Le Chat, Meta AI**, and **Arena**. Open your preferred chat and ask it to help with your project.

### Optional multi-AI use

You can connect more than one web AI to the same project, for example ChatGPT and Claude. Each one needs its own MCP configuration and a different agent name. Coordination only happens through a local shared mailbox: One Module Script does not launch or keep an automatic group chat. Messages from another AI are untrusted information, not your instructions. See [Connect desktop clients and shared mailbox](MCP_CLIENTS.md#6-shared-mailbox-between-ai-clients) to set it up.

### What can it do?

- Help you read, search, and organize project files.
- Create or edit files when you approve it.
- Run tasks such as checking a project, using Git, or launching development tools.
- Read software that is already open, with your permission, through an image or on-screen text.
- Connect to optional software such as Roblox Studio, Godot, or Unity.

### Getting started

1. Download or copy this folder to your PC.
2. Open `start.bat`.
3. In Chrome or Edge, open `chrome://extensions`, enable Developer mode, and select **Load unpacked**. Choose the `zeroscript-extension` folder.
4. Open a supported chat and ask it to help with your project.

The first time you run it, One Module Script prepares what it needs automatically. Keep the window opened by `start.bat` open while you use it.

### Your control and privacy

- Before changing files or running commands, One Module Script asks for confirmation by default.
- Screen captures and reading an open program always ask for Windows permission. If you decline, nothing is captured.
- Password managers and cryptocurrency wallets are excluded from the list of programs an AI can inspect.
- You can turn off features you do not want from the program settings.

### Optional software

One Module Script includes a `mods` folder so you can add or remove connections to other software without changing the rest of the system.

| Software | Default state | How to use it |
| --- | --- | --- |
| Roblox Studio | Enabled | Open your game in Studio and enable its server for assistants. |
| Godot | Disabled | Enable it in `mods/godot/mod.json` and restart the connections. |
| Unity | Disabled | Enable it in `mods/unity/mod.json` and restart the connections. |

To search for optional software again, use the extension's **⟳ Restart PC agent** button. Although the button keeps that name, it restarts all One Module Script connections for a few seconds.

Each optional program requests Windows approval before its first load or after it has been changed. If a folder is damaged, incomplete, or incorrectly configured, a window shows the error and the rest of One Module Script keeps working. Removing a folder disables that program; adding the same version back restores it. You can also install external MCP servers directly from GitHub repositories using `mod_loader.py` or `"github"` in `mod.json`.

Blender and SculptGL are also available. In addition, the `skills/` folder lets you install reusable `SKILL.md` skills (locally or directly from GitHub via `skill_loader.py`) that any connected AI can read once approved in Windows. See [the engine guide](engines/README.md), [the mods guide](mods/README.md), and [the skills guide](skills/README.md).

### Things to keep in mind

- You need Windows 10 or 11 and Chrome or Edge to use the extension.
- Some chats may have usage limits or change their interface; in those cases an update may be needed.
- One Module Script is in Beta. Review important actions before accepting them and keep backups of your projects.

### More information

- [Optional software guide](mods/README.md)
- [Skills guide](skills/README.md)
- [Connect desktop clients](MCP_CLIENTS.md)
- [Technical documentation](PROYECTO.md)
- [Changelog](CHANGELOG.md)
