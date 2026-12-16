# ZeroScript Modify — IA WEB y claude desktop para Windows

ZeroScript Modify es un agente MCP local para Windows. Conecta chats de IA como ChatGPT, Claude y Gemini con tus archivos, proyectos y programas compatibles, sin obligarte a usar una web adicional.

Puedes usarlo para trabajar con proyectos de software, Roblox Studio, Godot, Unity, Blender y SculptGL desde un chat de IA compatible. La extensión del navegador se comunica con un bridge que se ejecuta en tu propio equipo.

El programa funciona en tu propio ordenador. Cuando autorizas a una IA a leer un archivo, una imagen o una ventana, el resultado necesario se envía al chat de IA que estés usando. Tú decides qué permisos dar y cuándo aceptar una acción.

> Proyecto Beta derivado de [ZeroScript-Free](https://github.com/sebattfg/ZeroScript-Free). Se distribuye bajo la GPL-3.0 y sigue sujeto a la licencia y los avisos del proyecto original. Consulta [LICENSE](LICENSE) y [NOTICE.md](NOTICE.md).

## Chats web compatibles

Puedes usar la extensión con **ChatGPT, Claude, Gemini, Google AI Studio, DeepSeek, Kimi, Qwen, GLM (Z.ai), Grok, Mistral Le Chat, Meta AI** y **Arena**. Abre el chat que prefieras y pídele ayuda con tu proyecto.

## ¿Qué puede hacer?

- Ayudarte a leer, buscar y organizar archivos de un proyecto.
- Crear o editar archivos cuando tú lo autorizas.
- Ejecutar tareas como comprobar un proyecto, usar Git o lanzar herramientas de desarrollo.
- Consultar programas que ya tienes abiertos, con tu permiso, mediante una imagen o la lectura de texto en pantalla.
- Conectarse a programas opcionales como Roblox Studio, Godot o Unity.

## Empezar es sencillo

1. Descarga o copia esta carpeta en tu PC.
2. Abre `start.bat`.
3. En Chrome o Edge, abre `chrome://extensions`, activa el modo desarrollador y pulsa **Cargar descomprimida**. Elige la carpeta `zeroscript-extension`.
4. Abre uno de tus chats compatibles y pídele ayuda con tu proyecto.

La primera vez, ZeroScript prepara lo necesario automáticamente. Mantén abierta la ventana que abrió `start.bat` mientras lo uses.

## Tu control y privacidad

- Antes de cambiar archivos o ejecutar comandos, ZeroScript pide confirmación por defecto.
- Las capturas de pantalla y la lectura de un programa abierto siempre piden permiso en Windows. Si dices que no, no se captura nada.
- Los gestores de contraseñas y monederos quedan excluidos de la lista de programas que una IA puede consultar.
- Puedes apagar funciones que no quieras usar desde la configuración del programa.

## Programas opcionales

ZeroScript incluye una carpeta `mods` para añadir o quitar conexiones con otros programas sin cambiar el resto del sistema.

| Programa | Estado inicial | Cómo usarlo |
| --- | --- | --- |
| Roblox Studio | Activado | Abre tu juego en Studio y habilita su servidor para asistentes. |
| Godot | Desactivado | Actívalo desde `mods/godot/mod.json` y reinicia las conexiones. |
| Unity | Desactivado | Actívalo desde `mods/unity/mod.json` y reinicia las conexiones. |

Para volver a buscar los programas opcionales, usa el botón **⟳ Restart PC agent** de la extensión. Aunque el botón conserva ese nombre, reinicia todas las conexiones de ZeroScript durante unos segundos.

Cada programa opcional pide aprobación de Windows antes de cargarse por primera vez o después de modificarse. Si una carpeta está dañada, incompleta o mal configurada, aparece una ventana con el error y el resto de ZeroScript sigue funcionando. Quitar una carpeta desactiva ese programa; volver a poner la misma versión lo recupera.

Blender y SculptGL también están disponibles. Consulta [la guía de motores](engines/README.md) para ellos y [la guía de mods](mods/README.md) si quieres crear o ajustar un programa opcional.

## Cosas a tener en cuenta

- Necesitas Windows 10 u 11, y Chrome o Edge para usar la extensión.
- Algunos chats pueden tener límites de uso o cambiar su interfaz; en esos casos quizá necesiten una actualización.
- ZeroScript está en fase Beta. Revisa las acciones importantes antes de aceptarlas y conserva copias de seguridad de tus proyectos.

## Más información

- [Guía de programas opcionales](mods/README.md)
- [Conectar clientes de escritorio](MCP_CLIENTS.md)
- [Documentación técnica](PROYECTO.md)
- [Historial de cambios](CHANGELOG.md)
