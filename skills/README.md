# Skills de One Module Script

Carpeta para instalar y organizar **Skills** (instrucciones especializadas, plantillas y recursos reutilizables) que todas las IAs conectadas —tanto chats web mediante la extensión como clientes MCP de escritorio— pueden consultar con las herramientas `skill_list` y `skill_read`.

## 1. Formatos admitidos en `skills/`

1. **Skill en un solo archivo**: `skills/<nombre>.md` (excepto `README.md`).
2. **Skill en carpeta**: `skills/<nombre>/SKILL.md` (con frontmatter YAML opcional `name` y `description`, más archivos anexos como `templates/`, `examples/` o `references/`).
3. **Manifiesto `skills/<nombre>/skill.json`** (local o desde **GitHub**):
   ```json
   {
     "enabled": true,
     "github": "https://github.com/anthropics/skills/tree/main/skills/frontend-design"
   }
   ```
   También admite `"ref"` (rama, tag o commit), `"subpath"` (subcarpeta dentro del repositorio), `"entry"` (archivo `.md` principal) y `"description"`.

## 2. Instalar Skills desde GitHub por CLI

Puedes instalar tanto un repositorio individual, como una subcarpeta concreta (`/tree/<rama>/<subcarpeta>`), o un paquete con múltiples skills usando el Python embebido:

```powershell
# Instalar un repositorio con un skill ( o todos los skills de una coleccion )
.\runtime\python\python.exe skill_loader.py install https://github.com/usuario/mi-skill

# Instalar solo un skill concreto desde un monorepo de skills en GitHub
.\runtime\python\python.exe skill_loader.py install https://github.com/anthropics/skills/tree/main/skills/frontend-design

# Elegir un skill por nombre dentro de un paquete multi-skill
.\runtime\python\python.exe skill_loader.py install https://github.com/anthropics/skills --skill pdf

# Listar los skills instalados y su estado de aprobacion
.\runtime\python\python.exe skill_loader.py list
```

Opciones adicionales: `--name <id>`, `--ref <rama|tag|commit>`, `--subpath <ruta>`, `--zip` (descarga zipball HTTPS sin requerir `git`) y `--overwrite`.

## 3. Seguridad y aprobación local

Para proteger frente a instrucciones no autorizadas o inyección de prompts:

- Si un `skill.json` apunta a `"github"`, Windows solicita **dos aprobaciones**: primero antes de descargar desde `github.com` en `skills/<carpeta>/repo/` y después con el nombre, descripción y huella **SHA-256** del contenido descargado.
- La aprobación se guarda únicamente en `skills/.approved.json` (ignorada por Git) y se invalida automáticamente si cambia cualquier archivo del skill.
