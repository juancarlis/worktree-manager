# Worktree Manager — MVP Specification

**Nombre del proyecto:** `worktree-manager`  
**Comando público:** `wt`  
**Estado:** propuesta para implementación  
**Plataforma objetivo:** Linux (Ubuntu), Zsh, Git y GitHub

## 1. Contexto y objetivo

El usuario trabaja simultáneamente en varios repositorios Git, desarrollando features, corrigiendo bugs y revisando pull requests. Actualmente utiliza terminal, Zsh, LazyGit, fzf y espacios de trabajo independientes para organizar sus tareas.

Se busca una CLI que simplifique el ciclo de vida de los Git worktrees, manteniendo el repositorio principal como referencia estable y los trabajos activos en directorios independientes. La herramienta debe evitar cambios de rama, stashes innecesarios y acumulación desordenada de worktrees.

No se pretende reemplazar Git ni LazyGit: la herramienta será una capa de conveniencia sobre los comandos nativos de Git.

## 2. Alcance del MVP

| Comando | Propósito |
| --- | --- |
| `wt new <branch> [--base <ref>]` | Crear un worktree para una rama nueva o existente |
| `wt pr <number> [--remote <name>]` | Crear un worktree para revisar un PR de GitHub |
| `wt ls` | Listar los worktrees del repositorio actual |
| `wt ls --all` | Listar los proyectos descubiertos y sus worktrees |
| `wt cd [--all]` | Seleccionar un worktree con fzf y cambiar el directorio de la shell |
| `wt rm [<path>] [--all]` | Eliminar de forma segura un worktree vinculado |
| `wt help`, `wt --help` | Mostrar ayuda |

Fuera del MVP: sincronización automática de PRs, soporte de URLs de PR, integración con Herdr, borrado de ramas, limpieza automática, detección de PRs mergeados, migración de worktrees existentes, soporte Windows nativo, repositorios bare y búsqueda recursiva de repositorios.

## 3. Convención de directorios y configuración

Valores predeterminados:

```text
WT_CODE_DIR=~/code
WT_WORKTREES_DIR=$WT_CODE_DIR/worktrees
```

Ambos pueden sobrescribirse mediante variables de entorno. Expandir `~` y normalizar rutas absolutas. No requerir configuración por proyecto ni crear una base de datos.

Ejemplo:

```text
~/code/
├── fury_ads-dmp-airflow-etls/        # checkout principal, normalmente develop
├── ads-dagctl-cli/                  # checkout principal, normalmente main
└── worktrees/
    ├── fury_ads-dmp-airflow-etls/
    │   ├── feature-DMP-9000/
    │   └── pr-382/
    └── ads-dagctl-cli/
        └── fix-validation/
```

El directorio del proyecto se crea bajo `WT_WORKTREES_DIR` únicamente cuando sea necesario. Su nombre deriva del basename del checkout principal, no del checkout actual ni del remoto.

Para ramas normales, reemplazar `/` por `-` en el nombre del directorio (ej. `feature/DMP-9000` → `feature-DMP-9000`). Para PRs, usar `pr-<number>`. Validar nombres y rutas: no permitir escapes del directorio administrado, sobrescrituras ni reutilización accidental de directorios existentes. Si dos ramas producen el mismo nombre, informar la colisión y abortar. Si dos repositorios diferentes tienen el mismo basename dentro del espacio administrado, detectar la ambigüedad cuando sea observable en el inventario y abortar; no mezclar silenciosamente sus worktrees. Limitar la creación administrada a repositorios cuyo checkout principal sea hijo directo de `WT_CODE_DIR`; informar si está fuera de ese alcance.

## 4. Descubrimiento y modelo de datos

Git es la fuente de verdad. No inferir los worktrees registrados escaneando únicamente `WT_WORKTREES_DIR`.

- Detectar el repositorio actual con `git rev-parse --show-toplevel`.
- Obtener identidad compartida con `git rev-parse --path-format=absolute --git-common-dir`.
- Obtener el inventario con `git worktree list --porcelain -z`; el primer registro corresponde al checkout principal. Rechazar repositorios bare de forma explícita.
- Usar rutas canónicas e identidad del directorio Git común para deduplicar repositorios y verificar pertenencia.
- `--all` descubre checkouts principales en los hijos directos de `WT_CODE_DIR`, excluyendo `WT_WORKTREES_DIR`. No recorrer submódulos ni repositorios anidados. Los directorios no Git se ignoran; no confundir un directorio dentro de un repositorio padre con un repositorio independiente.
- Incluir todos los worktrees registrados por Git, incluso los creados manualmente, mediante LazyGit o fuera de la estructura administrada.
- Reconocer HEAD detached, worktrees bloqueados y registros prunable. No confundir un checkout inaccesible con uno limpio.

Modelo sugerido: `Repository` (nombre, ruta principal, identidad Git) y `Worktree` (ruta, rama opcional, HEAD, principal, detached, locked, prunable).

## 5. Contrato funcional

### 5.1 `wt new <branch> [--base <ref>]`

Debe funcionar desde el checkout principal, un worktree vinculado o cualquier subdirectorio de ellos.

1. Resolver repositorio e identidad principal.
2. Validar la rama con Git y calcular la ruta de destino.
3. Si la rama local existe y no está checked out, reutilizarla. Si se proporcionó `--base` junto con una rama existente, rechazar la combinación para evitar ambigüedad.
4. Si la rama está checked out, mostrar la ruta existente y abortar sin crear otro checkout.
5. Si la rama es nueva, resolver su base según la política de la sección 6.
6. Crear el directorio padre si es necesario y ejecutar `git worktree add` (con `-b` solo para ramas nuevas; usar `--no-track` al crearlas para no establecer un upstream incorrecto hacia la rama base).
7. Mostrar rama, base efectiva (si corresponde) y ruta creada. No cambiar automáticamente el directorio de la shell.

```bash
wt new feature/DMP-9000
wt new fix/validation --base origin/main
```

Una rama existente nunca debe resetearse para ajustarla a una base distinta. No hacer checkout, pull, stash ni reset sobre el checkout principal.

### 5.2 `wt pr <number> [--remote <name>]`

El número debe ser un entero positivo. El remoto predeterminado es `origin`. Esta operación presupone un remoto compatible con las referencias de PR de GitHub; no requiere `gh`.

Para el PR 382, usar el equivalente de:

```bash
git fetch origin refs/pull/382/head
git worktree add --no-track -b review/pr-382 \
    "$WT_WORKTREES_DIR/fury_ads-dmp-airflow-etls/pr-382" FETCH_HEAD
```

El ejemplo muestra la semántica; la implementación debe obtener y usar el SHA descargado, evitando depender innecesariamente de un `FETCH_HEAD` mutable entre operaciones concurrentes. Puede usar una referencia dedicada de fetch por PR y remoto, siempre que no sobrescriba ramas locales de trabajo y documente su ciclo de vida.

- Crear una rama local `review/pr-<number>` sin configurar upstream hacia la rama del autor.
- El checkout contiene el HEAD del PR, no el merge ref de GitHub.
- Si el worktree o la rama de review ya existe, informar y abortar sin actualizarlo ni sobrescribirlo. La sincronización de un PR existente queda fuera del MVP; explicar cómo reutilizar la rama existente con Git si su directorio fue eliminado.
- Ante errores de red, autenticación o referencia inexistente, mostrar el error original de Git y no crear un checkout sobre una referencia vieja.
- No publicar ramas, aprobar PRs ni enviar comentarios.

### 5.3 `wt ls [--all]`

Sin `--all`, requiere estar dentro de un repositorio. Con `--all`, funciona desde cualquier directorio.

Mostrar el nombre del repositorio, el checkout principal, los worktrees vinculados, sus ramas (o SHA para detached HEAD), rutas y estado. Incluir proyectos sin worktrees vinculados.

Salida ilustrativa (no es necesario reproducir exactamente el diseño):

```text
fury_ads-dmp-airflow-etls
  develop             main checkout  clean   ~/code/fury_ads-dmp-airflow-etls
  feature/DMP-9000                   dirty   ~/code/worktrees/.../feature-DMP-9000
  review/pr-382                      clean   ~/code/worktrees/.../pr-382
ads-dagctl-cli
  main                main checkout  clean   ~/code/ads-dagctl-cli

2 repositories | 2 linked worktrees | 1 dirty
```

Usar `git status --porcelain=v1 -z --untracked-files=normal` para evaluar cambios locales. Mostrar estados especiales (`locked`, `prunable`, `missing`, `unknown`) de manera distinguible; no presentar errores como `clean`. No consultar la red al listar. Un estado `clean` no significa que sea seguro borrar el directorio ni que los commits estén publicados. No requerir colores; si se agregan, deshabilitarlos al redirigir la salida.

### 5.4 `wt cd [--all]`

Seleccionar entre los checkouts existentes y accesibles usando `fzf`. Por defecto, limitar al repositorio actual si se ejecuta dentro de uno; fuera de un repositorio, usar el inventario global. `--all` fuerza el alcance global. Incluir los checkouts principales para facilitar el regreso.

La selección debe mostrar proyecto, rama y ruta, y usar un identificador inequívoco para resolver el resultado (no depender de cortar campos por espacios). Soportar rutas con espacios. Si el usuario cancela, no cambiar de directorio.

Una CLI externa no puede modificar el directorio de la shell padre. Implementar una función Zsh pública `wt` que delegue al ejecutable interno (`wt-core` sugerido), capture exclusivamente la ruta seleccionada en stdout y ejecute `builtin cd -- "$target"` solo si el proceso terminó exitosamente y la ruta es válida. Los demás comandos se delegan sin capturar su salida. No usar `eval`.

El ejecutable público puede ser `wt` y el wrapper invocarlo mediante `command wt`, si el agente demuestra que evita recursión y funciona en instalaciones limpias. Documentar claramente la opción adoptada. Sin wrapper, la operación puede imprimir la ruta, pero no debe afirmar que cambió el directorio padre.

### 5.5 `wt rm [<path>] [--all]`

Sin ruta, usar fzf para seleccionar un worktree vinculado. Aplicar el mismo alcance que `wt cd`. Con ruta, verificar que corresponda exactamente a un worktree registrado dentro del alcance seleccionado. Excluir siempre los checkouts principales.

Antes de eliminar:

1. Resolver nuevamente el inventario y verificar identidad y ruta.
2. Rechazar worktrees locked, prunable, faltantes o inaccesibles; recomendar inspección manual.
3. Rechazar el worktree que contiene el directorio actual de la shell.
4. Rechazar cambios staged, unstaged o archivos untracked. Detectar archivos ignorados (por ejemplo `.venv`, `.env` o resultados de pruebas): advertir que también se eliminarán y requerir confirmación explícita adicional o bloquear la eliminación. No recorrer archivos ignorados innecesariamente para listar; comprobarlos al eliminar.
5. Evaluar commits respecto de referencias remotas locales, si existe upstream válido. Advertir sobre commits ahead, divergencia, ausencia de upstream o imposibilidad de comprobar publicación. No afirmar que un commit está publicado basándose en un estado remoto no verificado. Para detached HEAD, bloquear eliminación si no se puede demostrar que HEAD está preservado por una referencia de rama o tag (o bloquear todos los detached HEAD en el MVP).
6. Mostrar ruta absoluta, rama, estado, advertencias y pedir confirmación interactiva (default: no). Sin TTY, abortar. Si se ejecuta con fzf y el usuario cancela, no hacer nada.
7. Revalidar inmediatamente antes de llamar a `git worktree remove <path>` sin `--force`. Git conserva la rama; no ejecutar `git branch -d` ni `-D`.

No usar `rm -rf`, no borrar directorios ajenos y no limpiar registros con `prune` implícitamente. Si Git rechaza la eliminación, conservar su error. La comprobación previa no garantiza ausencia de cambios concurrentes: Git sigue siendo la última línea de defensa.

## 6. Política de rama base y red

La rama predeterminada del remoto no siempre coincide con la rama de integración (por ejemplo, `main` frente a `develop`). Adoptar esta política para ramas nuevas:

1. Si se pasa `--base`, usar esa referencia explícita.
2. En caso contrario, usar la rama actualmente checked out en el repositorio principal. Esta decisión debe ser independiente de la rama del worktree desde el que se ejecuta `wt new`.
3. Si esa rama tiene upstream configurado, preferir la referencia upstream (actualizada con `git fetch` de su remoto antes de crear la rama). Si no tiene upstream, usar la rama principal local e informar claramente que es una base local.
4. Si el checkout principal está detached y no se pasó `--base`, abortar solicitando una base explícita.

Para `--base` que referencia una rama remota conocida, actualizar el remoto correspondiente antes de resolverla. Las bases locales, tags y SHAs se resuelven localmente. Si falla un fetch requerido, abortar; no usar silenciosamente referencias antiguas. No realizar merge, pull ni modificar el checkout principal. La creación de worktrees para ramas locales existentes debe funcionar sin remoto ni red.

Imprimir siempre la referencia y el SHA efectivos para las ramas nuevas. No crear upstream automáticamente: publicar una feature sigue siendo una decisión explícita del usuario (`git push -u ...`).

## 7. Arquitectura y requisitos técnicos

Python 3.13+ como baseline (`requires-python = ">=3.13"`), con `.python-version` fijado a `3.13` para desarrollo reproducible. No depender del Python del sistema. Usar Click como única dependencia Python de runtime inicialmente; emplear la biblioteca estándar (`subprocess`, `pathlib`, `dataclasses`) para el resto. Click gestiona subcomandos, opciones, validación, ayuda y confirmaciones; mantener la lógica de Git independiente de Click. No incorporar Typer ni Rich.

Git 2.43+ como baseline de pruebas. `fzf` requerido únicamente para selección interactiva. Zsh para navegación en la shell. Usar uv para gestionar versiones de Python, dependencias, entornos, ejecución, lockfile e instalación de la herramienta. Usar pytest y Ruff como dependencias de desarrollo, declaradas en `[dependency-groups]` (grupo `dev`). Versionar `uv.lock` y `.python-version`; no versionar `.venv`. Declarar un backend de build y un entry point instalable en `pyproject.toml`, por ejemplo `[project.scripts]` con `wt = "worktree_manager.cli:main"`. No usar pip, Poetry ni virtualenv manual en el flujo documentado.

Flujo de desarrollo:

```bash
uv python install 3.13
uv sync
uv run wt --help
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

En CI usar `uv sync --locked` y ejecutar las mismas verificaciones. Generar y versionar el lockfile durante la implementación; no inventarlo en la especificación.

Estructura inicial sugerida:

```text
worktree-manager/
├── README.md
├── SPEC.md
├── pyproject.toml
├── uv.lock
├── .python-version
├── install.sh
├── shell/
│   └── wt.zsh
├── src/
│   └── worktree_manager/
│       ├── __init__.py
│       ├── cli.py
│       ├── git.py
│       └── worktrees.py
└── tests/
    ├── test_discovery.py
    ├── test_creation.py
    ├── test_listing.py
    ├── test_navigation.py
    └── test_removal.py
```

Separar parsing CLI, ejecución de Git, lógica de dominio y presentación. No introducir frameworks adicionales a Click, base de datos, daemon, caché persistente ni servicios externos. Adaptar la estructura si resulta más simple y justificar cambios relevantes.

Ejecutar subprocess mediante listas de argumentos, nunca concatenar comandos de shell con inputs del usuario (`shell=False`). Verificar códigos de retorno, tratar rutas y nombres con espacios correctamente, proteger argumentos que empiezan con `-` y no depender de mensajes de Git localizados para parsing. Usar formatos machine-readable y delimitar con NUL cuando esté disponible. No registrar credenciales ni variables de entorno sensibles.

Código y nombres de comandos en inglés; README y ayuda preferentemente en inglés. Mensajes breves y accionables.

### Convención de salida

- `0`: éxito, incluida cancelación deliberada de una operación interactiva no destructiva cuando no se requiere distinguirla del éxito.
- `1`: error operativo o rechazo de seguridad.
- `2`: uso inválido de la CLI o argumentos incorrectos.
- Para el comando interno de selección de ruta usado por el wrapper, la cancelación debe ser distinta de una selección exitosa (código no cero y stdout vacío).
- Diagnósticos en stderr; para el selector de ruta, stdout contiene exclusivamente una ruta seleccionada.

## 8. Instalación

Usar `uv tool install` como mecanismo de instalación global de la CLI, con entorno aislado administrado por uv, sin depender del checkout fuente durante la ejecución. Proveer `install.sh` idempotente como capa fina para instalar/actualizar la CLI y copiar el wrapper Zsh; no crear una venv manual, usar sudo ni modificar automáticamente `.zshrc`. Resolver el directorio fuente desde la ubicación del script y comprobar que uv y Git estén disponibles. No instalar paquetes del sistema ni descargar uv automáticamente.

Desde la raíz del proyecto, el flujo de referencia es:

```bash
uv python install 3.13
uv tool install --python 3.13 .
# Actualizar desde el checkout local:
uv tool install --python 3.13 --reinstall .
# Desinstalar:
uv tool uninstall worktree-manager
```

El instalador debe respetar el directorio de ejecutables configurado por uv (`uv tool dir --bin`, normalmente `~/.local/bin`), comprobar conflictos y no sobrescribir herramientas ajenas. Instalar el wrapper en una ruta estable, por ejemplo `${XDG_DATA_HOME:-$HOME/.local/share}/worktree-manager/wt.zsh`, y mostrar la línea `source` correspondiente. Preferir el entry point `wt` con wrapper que invoque `command wt`; mantener un contrato de stdout exclusivo para la selección de ruta. Documentar que desinstalar la herramienta con uv no elimina automáticamente el wrapper ni la línea de activación. No confundir el lockfile de desarrollo con la resolución de dependencias de `uv tool install`; no prometer instalación global idéntica al lockfile sin verificar el mecanismo.

Comprobar dependencias y mostrar instrucciones de activación, incluyendo PATH y una línea `source` para Zsh. Si falta `fzf`, los comandos no interactivos deben seguir funcionando. Documentar actualización y desinstalación; no sobrescribir archivos ajenos ni borrar configuraciones del usuario.

### Instalación remota

`bootstrap.sh` permite instalar o actualizar sin conservar un clon local. Descarga en un directorio temporal el commit de `main` o el tag exacto indicado con `--tag <nombre>` y delega en ese `install.sh`, que sigue usando uv. Si el tag no existe, no se debe usar una rama del mismo nombre. El bootstrap limpia su directorio al salir, incluso si falla la descarga o la instalación, sin modificar dotfiles ni utilizar sudo.

El flujo local se mantiene: `./install.sh` instala el checkout actual y `./install.sh --update` lo actualiza antes de reinstalar. El [README](README.md#installation) incluye los comandos y una alternativa para inspeccionar los scripts antes de ejecutarlos.

## 9. Seguridad y no objetivos

- No modificar el checkout principal ni sus archivos durante operaciones sobre worktrees vinculados.
- No borrar ramas, stashes, tags o referencias ajenas. No hacer force push, reset destructivo ni limpieza automática.
- No asumir que los worktrees aíslan servicios Docker, puertos, cachés o entornos remotos.
- Git comparte objetos, referencias, configuración y stash entre worktrees. Documentar esta limitación.
- No copiar automáticamente `.env`, credenciales, virtualenvs u otros archivos no versionados a nuevos worktrees.
- No usar repositorios laborales reales para pruebas automatizadas ni requerir acceso a GitHub.

## 10. Criterios de aceptación y pruebas

Utilizar repositorios temporales reales creados por los tests (`git init`), con identidad de commits configurada localmente. Para probar fetch y PRs, crear un remoto local bare de fixture y poblar `refs/pull/<n>/head`; el soporte de repositorios bare como proyectos administrados continúa fuera del alcance. No depender de la red ni de la configuración global del usuario. Simular fzf cuando corresponda.

| ID | Escenario | Resultado esperado |
| --- | --- | --- |
| AC01 | Crear feature desde checkout principal limpio o dirty | Checkout nuevo correcto; rama, HEAD, índice y archivos originales intactos |
| AC02 | Ejecutar desde subdirectorio o worktree vinculado | Mismo proyecto y raíz de destino, sin anidamientos |
| AC03 | Primera creación para un proyecto | Directorio padre creado automáticamente |
| AC04 | Rama existente disponible | Reutilizada sin cambios en su HEAD |
| AC05 | Rama existente checked out en otro directorio | Rechazo con ruta del checkout existente |
| AC06 | Ruta existente o colisión de nombres | No sobrescribir ni adoptar directorios |
| AC07 | Crear desde `develop` principal, aunque remoto default sea `main` | Base de integración correcta, sin upstream incorrecto |
| AC08 | Base explícita, base inválida, fetch fallido y repositorio sin remoto | Resolver correctamente o fallar sin crear checkout incorrecto |
| AC09 | PR disponible en remoto de fixture | Checkout en SHA del PR, rama review local, no publicación |
| AC10 | PR inexistente o repetido | Error claro, sin reset ni cambios de rama existentes |
| AC11 | Listado global con proyectos sin worktrees y directorios no Git | Inventario correcto, sin duplicados |
| AC12 | Worktree manual, externo, detached, locked o prunable | Detectado y presentado correctamente |
| AC13 | Archivos staged, unstaged, untracked o error de status | Estado correcto; nunca clasificado falsamente como limpio |
| AC14 | Selección fzf con rutas con espacios | Selección inequívoca; wrapper cambia directorio real |
| AC15 | Cancelación de fzf o falta de fzf | Sin mutaciones; error o cancelación clara |
| AC16 | Eliminación de worktree limpio confirmado | Directorio y registro eliminados por Git; rama preservada |
| AC17 | Eliminación de checkout principal, actual, dirty, locked o inaccesible | Bloqueada incluso si se pasa ruta explícita |
| AC18 | Eliminación con archivos ignorados | Bloqueada o confirmación adicional con advertencia explícita |
| AC19 | Eliminación con commits ahead, upstream ausente o detached HEAD | Advertencia/confirmación o bloqueo según política; referencias preservadas |
| AC20 | Cancelación, respuesta negativa o ausencia de TTY al eliminar | Ninguna eliminación |
| AC21 | Variables de entorno y rutas con espacios | Ubicaciones respetadas y argumentos seguros |
| AC22 | Instalación repetida mediante uv | Instalación idempotente, entry point funcional fuera del checkout, sin modificar .zshrc ni archivos ajenos |

Además, probar rechazo de nombres inválidos, deduplicación por identidad Git, ausencia de dependencias opcionales y manejo de errores de subprocess. Validar la navegación mediante una shell Zsh real cuando esté disponible; si no, documentar esa limitación y dejar instrucciones para el smoke test manual.

## 11. Entregables y Definition of Done

- CLI implementada con todos los comandos del MVP.
- Wrapper Zsh funcional y script de instalación idempotente basado en uv.
- `pyproject.toml`, `.python-version` y `uv.lock` versionados; entry point instalable con uv.
- Suite ejecutada con `uv run pytest` y verificaciones Ruff (`uv run ruff check .`, `uv run ruff format --check .`).
- README con instalación, ayuda, ejemplos, configuración, política de base, ciclo de vida y limitaciones.
- Suite automatizada de pruebas que cubra los criterios de aceptación, incluyendo tests de CLI con `click.testing.CliRunner` cuando corresponda; resultados reportados con los comandos ejecutados.
- Sin dependencia de red para la suite; sin modificaciones a repositorios reales ni dotfiles del usuario.
- Ejemplo de workflow completo: crear feature, listar, navegar, crear review PR, eliminar worktree sin eliminar rama.
- Documentar decisiones no previstas, casos no cubiertos y cualquier prueba que no haya podido ejecutarse. No afirmar que una prueba pasó si no se ejecutó.

## 12. Instrucciones para el agente implementador

1. Leer este SPEC y explorar el repositorio de implementación (si existe), sin modificar proyectos ajenos.
2. Presentar un diseño breve y plan de implementación, identificando contradicciones o riesgos. Si se usa SDD, mantener el proceso proporcional al MVP y tratar este archivo como especificación inicial.
3. Implementar primero descubrimiento e integración Git; luego creación, listado, navegación, eliminación e instalación.
4. Desarrollar y ejecutar pruebas con fixtures temporales. No validar operaciones destructivas usando repositorios de trabajo del usuario.
5. Mantener el alcance del MVP. No agregar integración Herdr, GitHub API, telemetría ni dependencias de runtime adicionales a Click sin justificación y aprobación.
6. Entregar código, documentación, evidencia de pruebas y limitaciones. No instalar en el entorno real, publicar a GitHub ni modificar dotfiles sin autorización explícita.

## 13. Evolución del proyecto

### Integración opcional con Herdr (implementada fuera del alcance original del MVP)

- `wt ls --herdr` muestra si cada worktree está abierto, disponible o en estado desconocido en la sesión actual de Herdr. Se puede combinar con `--all`.
- `wt herdr open [--all]` permite elegir un worktree vinculado disponible y abrirlo como workspace de Herdr, sin crear otro checkout de Git.

### Pendientes fuera del MVP

- `wt status`: commits ahead/behind, estado de publicación y metadatos de PR.
- `wt clean`: detectar candidatos a eliminar sin borrado automático; no confundir squash merges con trabajo pendiente.
- `wt sync`: actualizar reviews de forma segura, incluyendo force pushes del autor.
- `wt move`: migrar worktrees existentes mediante Git.
- `wt prune`: inspección de registros obsoletos con dry-run.
- Soporte de URL de PR y selección explícita de proyecto desde fuera de un repositorio.
- Completado de comandos para Zsh.

Principio rector: los worktrees son descartables; el trabajo del usuario no.
