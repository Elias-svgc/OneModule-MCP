# ZeroScript Modify — Beta (v0.4.0)

Fork **no oficial** de [ZeroScript Free](https://github.com/sebattfg/ZeroScript-Free) orientado a la **colaboración horizontal multi-IA** (sin agente jefe) sobre tu propio PC en Windows.

- **Estado:** Beta (`0.4.0`). Core local probado con suite automatizada en Python y pruebas JS de la extensión. **Core de la extensión portado de ZeroScript 1.5.5 a 1.9.2** . El soporte de Roblox Studio volvió como servidor opcional.
- **Licencia:** GPL-3.0 (heredada del proyecto original).
- **Alcance:** Windows 10/11 con Python 3.12 embebido portable y extensión Chrome/Edge (MV3).

## Qué aporta esta versión

1. **Dos vías unificadas sobre el mismo workspace:**
   - **IAs en el navegador** (`zeroscript-extension/`): ChatGPT, DeepSeek, Gemini, Kimi, GLM, Qwen, Arena, Meta AI, **Claude**, **Grok**, **Mistral**, **AI Studio** conectadas mediante `bridge.py` (`ws://127.0.0.1:17613`).
   - **Clientes MCP de escritorio**: OpenCode, Claude Desktop, Antigravity, Codex CLI y Kimi Code CLI conectados por stdio a `pc_agent_mcp.py`.
2. **Aislamiento por pestaña web y nombres reales (`bridge.py`, `chat-local/`):**
   - Cada pestaña de IA web recibe su propio proceso `pc_agent_mcp.py --agent <NombreDeLaWeb>` con lectura automática del modelo/nombre visible en la página web y sufijo numérico si hay dos pestañas iguales.
   - El chat grupal (`http://127.0.0.1:8765`) detecta y muestra por separado a cada IA web y CLI conectada.
3. **Coordinación horizontal sin agente jefe:**
   - **Buzón compartido (`mailbox_store.py`):** escritura atómica, archivo histórico y control anti-bucles.
   - **Anti-evasión de `max_hops` con detección de ciclos:** `msg_send` encadena `reply_to` y suma `hops` tanto en pares (`A ↔ B`) como en ciclos dirigidos de 3+ IAs (`A → B → C → A`), sin bloquear tareas nuevas dirigidas a terceros sin ciclo (`opencode → gemini`, luego `gemini → antigravity` con `@despertar`).
   - **Estado vivo de tarea (`ESTADO_TAREA.md`) y caja negra de 48h (`vigilante_cambios.py`):** si existe `ESTADO_TAREA.md` reciente en la raíz, `pc_system_info` lo adjunta automáticamente junto con los diffs compactos (`.zs` atribución `mcp:<agente>`) y las últimas acciones MCP de las últimas 48 horas.
   - **Protocolo anti-eco:** asuntos tipados (`[PROPUESTA]`, `[AUDITORIA]`, `[EJECUCION]`, `[BLOQUEO]`), verificación obligatoria de `archivo:línea` antes de validar diagnósticos y prohibición de respuestas vacías de cortesía.
4. **Seguridad y control de concurrencia:**
   - **Identidad fija por proceso (`_resolve_alias`):** cuando el servidor tiene identidad asignada, rechaza intentos de suplantar o leer otro agente vía `"as"`.
   - **Límites del workspace:** `allow_shell: false` y `allow_outside_workspace: false` en el perfil inicial; cualquier intento de escritura o shell fuera de la carpeta designada exige confirmación nativa en Windows (`prompt_outside_workspace`, un solo uso, "No" por defecto).
   - **Concurrencia optimista y lock por archivo:** `pc_read` registra la huella SHA-256 del archivo; `pc_write` y `pc_edit` usan lock `.zs.lock` entre procesos y abortan con error de colisión si otra IA modificó el archivo tras la lectura.
   - **Despertar automático seguro (`despertar.py`):** los CLI se ejecutan bajo `pc_agent_config.restricted.json` (sin escritura ni shell); en modo `window` crea un `.wake_lock_<destino>.lock` temporal que bloquea `pc_write`, `pc_edit` y `pc_shell` en `pc_agent_mcp.py` hasta responder con `msg_reply` al `message_id` exacto (o expirar el TTL).

## Ver la pantalla (`pc_screenshot`)

La IA puede pedir una captura y recibirla como imagen (solo Windows, sin librerías extra). Para abrir una imagen que ya está en disco está `pc_read_image`.

- Cada captura abre una ventana de Sí/No en el escritorio ("No" por defecto; sin respuesta en 60 s cuenta como No).
- Tras aceptar espera 2 s (ajustable de 1 a 10) y captura el monitor principal o, si se pide, todos.
- La imagen se envía a la web o aplicación de esa IA con todo lo que esté visible.
- Se desactiva con `"allow_screenshot": false` en `pc_agent_config.json`; los perfiles restringidos vienen con ella apagada.
- En la web hace falta un modelo que lea imágenes. En DeepSeek, si muestra pestañas de modelo, elige **Vision**; en ChatGPT la extensión tiene las imágenes desactivadas.

## Ver programas abiertos sin controlarlos

Una IA puede buscar un programa que ya tengas abierto por el nombre del proceso o de la ventana —por ejemplo, `SOLIDWORKS Visualize 2024`— y trabajar con varios programas durante una misma tarea. No puede hacer clic, escribir, traer una ventana minimizada al frente ni modificar el programa.

1. `pc_processes` muestra las ventanas abiertas; acepta `filter` para reducir la lista.
2. `pc_target_add` fija el programa concreto que la IA podrá consultar. Puede fijar hasta cinco por agente a la vez; si el nombre coincide con varios programas, pide uno más específico.
3. `pc_window_capture` devuelve una imagen de una ventana fijada y `pc_window_text` lee su texto con el OCR de Windows. **Cada consulta** muestra una autorización Sí/No en el escritorio; si se rechaza o vence, no se captura nada.
4. Cuando indiques que deje de usar un programa, la IA ejecuta `pc_target_remove`; `pc_target_clear` libera todos. Los programas fijados pertenecen a esa instancia de IA y se olvidan al reiniciar su agente.

Los gestores de contraseñas y monederos configurados en `window_blocked_processes` nunca aparecen ni se pueden fijar. Para desactivar por completo la función, usa `"allow_window_capture": false` en `pc_agent_config.json`. La configuración inicial permite como máximo cinco objetivos y expone la lista bloqueada para que puedas ampliarla.

## Mods opcionales

Los programas opcionales viven en `mods/<programa>/`. Al iniciar ZeroScript y al pulsar el botón **⟳ Restart PC agent** de la extensión —que en realidad reinicia todos los servidores MCP— el bridge vuelve a examinar las carpetas de `mods/`.

- Una carpeta de mod necesita su propio `mod.json`. Con `"enabled": false` se ignora sin aviso; con `"enabled": true` necesita un comando válido dentro de esa misma carpeta.
- La primera vez que se carga una versión, y cada vez que cambia alguno de sus archivos, Windows pide aprobar la huella completa de la carpeta. La aprobación local queda en `mods/.approved.json`, fuera de Git.
- Si falta `mod.json`, el JSON es inválido, falta el archivo indicado o el servidor Python no compila, Windows muestra una única alerta agrupada con los motivos. Ese mod se omite: PC, Roblox y los otros servidores continúan funcionando.
- Quitar una carpeta desactiva su programa tras **Restart MCP**; volver a poner exactamente la misma versión lo recupera sin volver a aprobarla. Si cambió, pide aprobación otra vez.
- El identificador de la carpeta no puede coincidir con uno ya presente en `config.json` (por ejemplo `pc` o `sculptgl`); en ese caso se omite y el motivo queda en `logs/bridge_debug.log`.

Cada mod se ejecuta en su propio proceso MCP. El transporte actual es por `stdio`; los manifiestos con URL llegarán en una fase posterior.

## Mod Roblox Studio

- `mods/roblox/` conserva el servidor activo que antes figuraba en `config.json`. Abre un lugar en Studio y activa el servidor MCP en los ajustes del Assistant.
- La extensión acepta bloques `###LUA###` (`:Server` / `:Client`); `list_commands {"server":"roblox"}` devuelve la guía y las herramientas.
- El puente completa `studio_id` y `datamodel_type`; con varios Studio abiertos pide elegir uno y lo recuerda por pestaña.
- Estado: puente y parser probados en vivo en solo lectura; falta probarlo desde la extensión en el navegador. El indicador de Studio en el popup no está portado.

## Mods Godot y Unity

Los puentes, plugins e instaladores de Godot y Unity se movieron respectivamente a `mods/godot/` y `mods/unity/`. Ambos vienen desactivados para conservar el comportamiento anterior: cambia `"enabled": false` a `true` dentro de su `mod.json`, pulsa **Restart MCP** y aprueba el mod para activarlo. Las instrucciones de instalación están en los `README.md` de cada carpeta.

Blender y SculptGL siguen por ahora en `engines/` ([engines/README.md](engines/README.md)).

## Instalación rápida (portable)

1. Copia o extrae el proyecto en cualquier carpeta (por ejemplo `C:\ZeroScriptModify`; evita `Documentos` si Windows Defender tiene activo *Acceso controlado a carpetas*).
2. Ejecuta `start.bat` (o `start.bat /nochat` si no quieres abrir el navegador del chat local).
   - La primera vez prepara `runtime\python\` (Python 3.12.10 embebido + `websockets` + `watchdog`) y crea los `.json` locales desde `*.example.json`.
   - Mantén abierta la ventana de consola: al cerrarla (`X` o `Ctrl+C`), un Windows Job Object apaga limpiamente `bridge.py`, sus hijos MCP, `despertar` y `chat-local`.
3. En `chrome://extensions`, activa el modo desarrollador, pulsa **"Cargar descomprimida"** y elige `zeroscript-extension/`.
   - El `manifest.json` fija el ID de extensión `kmjgngkgeagldpddkklmdmllbkdopldb` en cualquier carpeta o PC.
4. Abre tus IAs web o configura tus clientes MCP siguiendo [MCP_CLIENTS.md](MCP_CLIENTS.md).

## Pruebas y comprobación

```bat
runtime\python\python.exe -m unittest discover -s tests -v
runtime\python\python.exe comprobar_proyecto.py
runtime\python\python.exe pc_agent_mcp.py --check
node zeroscript-extension\test-parser.js
node zeroscript-extension\test-chatgpt.js
```

## Limitaciones conocidas (Beta)

- **Dependencia del DOM en los proveedores web:** las 12 integraciones de `zeroscript-extension/providers/` dependen de la interfaz web de cada proveedor y pueden requerir ajustes si un sitio cambia su DOM.
- **Herramientas nativas fuera de MCP en modo `window`:** el bloqueo `.wake_lock` detiene `pc_write`, `pc_edit` y `pc_shell` dentro de `pc_agent_mcp.py`, pero no puede interceptar herramientas propias internas del IDE o aplicación anfitriona (para aislamiento completo usa destinos `method: "cli"`).
- **Cuotas gratuitas en `despertar.py`:** el despertar con modelos gratuitos depende de la disponibilidad del proveedor externo.
- **Entorno objetivo:** diseñado y probado principalmente para Windows 10/11.

## Documentación adicional

- Arquitectura interna y detalles técnicos: [PROYECTO.md](PROYECTO.md)
- Sistema y manifiestos de programas opcionales: [mods/README.md](mods/README.md)
- Configuración de clientes MCP de escritorio: [MCP_CLIENTS.md](MCP_CLIENTS.md)
- Historial de cambios: [CHANGELOG.md](CHANGELOG.md)
