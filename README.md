# Preservarr

**Preservarr** es un gestor de ROMs y biblioteca de juegos con la misma filosofía que la familia *arr* (Sonarr, Radarr, Lidarr): una aplicación web autoalojada que centraliza el catálogo, las fuentes, las descargas y el estado de tu colección.

> Incluye catálogo desde DAT, escáner y verificación de biblioteca, descargas directas desde Internet Archive, integración con qBittorrent, API REST y despliegue con Docker.

---

## Características

- **Navegación por plataformas**: la sección *Games* muestra un mosaico de consolas con el progreso de cada colección y su imagen.
- **Catálogo por plataforma** con filtros por **All / Owned / Missing / Downloading** y búsqueda dentro de la plataforma.
- **Catálogo prefijado compatible con RomM**: las 454 plataformas soportadas por RomM están disponibles con su nombre, slug y carpeta oficial; solo se gestionan las que tú elijas y no se pueden crear plataformas personalizadas.
- **Imágenes de plataforma**: iconos de consola incluidos para las plataformas más habituales, con inicial generada como respaldo.
- **Catálogo de juegos desde DAT**: cada plataforma muestra todos sus juegos, marcando como *Missing* los que no están en disco, con vista de tabla por defecto y un conmutador Posters/Table que recuerda tu elección en todas las plataformas.
- **1G1R como filtro duro**: solo se guarda una variante por juego según la prioridad de regiones (global o por plataforma); al cambiarla, el catálogo se recalcula automáticamente.
- **Monitorización selectiva**: al añadir una plataforma eliges si monitorizar todos sus juegos y si usarlos como objetivos de búsqueda; en la vista de tabla puedes activar o desactivar cada juego con un icono junto al nombre. Los juegos monitorizados que faltan se muestran como **Monitored**.
- **Búsqueda automática**: por juego o por plataforma, busca en los indexadores y elige la mejor release según título, región, consola/ruta y tamaño. La búsqueda interactiva sigue disponible para elegir manualmente.
- **Carátulas automáticas locales**: se descargan a `data/media/covers/` y se convierten a WebP al añadir un juego, al escanear la biblioteca o con **Update covers**; se validan las imágenes rotas y se pueden forzar desde la ficha del juego.
- **Metadatos desde ScreenScraper o RomM**: descripción, desarrollador, editor, género y año; al cambiar el idioma o el proveedor se refresca el catálogo automáticamente.
- **Cola de tareas y notificaciones**: las actualizaciones de carátulas se procesan de una plataforma en una, con barra de progreso en la campana y aviso al terminar.
- **Catálogos DAT locales**: CRC/MD5/SHA1 por plataforma, grupos parent/clone y actualización diaria opcional solo para plataformas gestionadas.
- **Plataformas** configurables (NES, SNES, Mega Drive, PS1, GBA, NDS…), con extensiones de ROM y requisitos de BIOS.
- **Carpeta de destino configurable** en *Settings*: cada plataforma gestionada usa automáticamente su subcarpeta oficial de RomM.
- **Formato de importación por plataforma**: ZIP, 7z, CSO, ZSO o CHD según compatibilidad, con nivel de compresión y renombrado según el DAT.
- **Escáner de archivos** (`scan_library`) y botón **Refresh** por plataforma: indexa ROMs, calcula CRC32, añade las nuevas y elimina los registros de archivos que ya no están en disco. Se ejecuta a diario de forma automática.
- **Descargas directas** desde Internet Archive, gestionadas por la propia aplicación: se guardan en la carpeta de la plataforma y se indexan automáticamente.
- **MiNERVA** para torrents y **Prowlarr** para importar y reutilizar tus indexers/scrapers existentes.
- **qBittorrent** como cliente de descarga, con prueba de conexión desde su configuración.
- **Historial** de actividad y dashboard con estadísticas.
- **Autenticación obligatoria** en toda la interfaz web (login/logout).
- **API REST versionada** (`/api/v1/`) protegida con API keys.
- **Admin de Django** en `/admin/` para gestión avanzada.
- Interfaz oscura inspirada en las aplicaciones *arr*.
- Docker y Docker Compose listos para usar.

## Stack

| Componente | Versión |
|---|---|
| Python | 3.11+ (probado con 3.14) |
| Django | 5.2 |
| Django REST Framework | 3.15+ |
| Base de datos | SQLite (por defecto) |
| Servidor WSGI | Gunicorn + WhiteNoise |

## Estructura del proyecto

```
preservarr/
├── apps/
│   ├── api/              # API REST (serializers, viewsets, router)
│   ├── core/             # Ajustes de instancia, API keys, dashboard, health
│   ├── downloadclients/  # Clientes y cola de descargas
│   ├── games/            # Juegos y metadatos
│   ├── history/          # Auditoría de actividad
│   ├── indexers/         # Fuentes de ROMs
│   ├── library/          # Destinos, archivos y escáner
│   ├── platforms/        # Consolas y sistemas
├── preservarr/           # Configuración del proyecto Django
├── templates/            # Plantillas (base, dashboard, CRUD, detalles)
├── static/               # CSS, JS y favicon
├── data/                 # SQLite, biblioteca y carátulas locales (ignorado por git)
├── Dockerfile
├── docker-compose.yml
├── Makefile
├── manage.py
└── requirements.txt
```

## Inicio rápido

### 1. Entorno local

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

python manage.py migrate
python manage.py seed_demo          # datos de ejemplo (opcional)
python manage.py runserver 0.0.0.0:8787
```

Abre <http://localhost:8787>. La interfaz redirige a `/login/` y requiere un usuario autenticado.

Las migraciones crean automáticamente un administrador inicial:

```text
usuario: admin
contraseña: preservarr
```

Cámbialo en producción con `PRESERVARR_ADMIN_USERNAME`, `PRESERVARR_ADMIN_PASSWORD` y `PRESERVARR_ADMIN_EMAIL`, o después desde `/admin/`. Si prefieres otro usuario, ejecuta `python manage.py createsuperuser`.

También puedes usar el Makefile:

```bash
make install
make migrate
make seed
make run
```

### 2. Docker

```bash
cp .env.example .env
# Edita DJANGO_SECRET_KEY antes de exponer la instancia
docker compose up -d --build
```

El contenedor aplica las migraciones al arrancar y guarda la base de datos y la biblioteca en `./data`.

### Desarrollo con Docker

Para desarrollar sin reconstruir la imagen en cada cambio:

```bash
make docker-dev
# equivalente a:
docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build
```

Ese compose de desarrollo:

- monta el proyecto completo en `/app`;
- ejecuta `runserver` con autorecarga;
- activa `DJANGO_DEBUG`;
- desactiva los bucles diarios de DAT y escaneo.

Los cambios en Python, plantillas, CSS y JS se ven al guardar. Los datos siguen
en `./data`. El servidor de desarrollo escucha en **<http://localhost:8788>**
por defecto para no chocar con una instancia de producción o un `runserver`
antiguo en el 8787. Puedes cambiar el puerto publicado en el host con
`PRESERVARR_DEV_PORT` (el puerto interno del contenedor sigue siendo 8787). Si
cambias `requirements.txt` o el `Dockerfile`, vuelve a ejecutar el comando con
`--build`.

Si ves errores raros de tablas o código que ya no existe, comprueba que estás
abriendo el 8788 y no un proceso antiguo en el 8787:
`ss -ltnp | grep -E '8787|8788'`.

El compose de desarrollo incluye también **qBittorrent**:

- Web UI: <http://localhost:8080> (cambiable con `QBITTORRENT_WEBUI_PORT`).
- En Preservarr, configura el cliente con host `qbittorrent` y puerto `8080`.
- La contraseña temporal de `admin` aparece en los logs:
  `docker compose -f docker-compose.yml -f docker-compose.dev.yml logs qbittorrent`.
- Sus descargas van a `/downloads`, montado sobre `./data/downloads`, separado
  de la biblioteca. Cuando quieras importar algo, muévelo o cópialo a la
  carpeta de la plataforma dentro de `./data/library` y lanza un escaneo.

## Configuración

La configuración se lee de variables de entorno (ver `.env.example`):

| Variable | Por defecto | Descripción |
|---|---|---|
| `DJANGO_SECRET_KEY` | clave insegura de desarrollo | Cámbiala en producción |
| `DJANGO_DEBUG` | `true` | Desactívala en producción |
| `DJANGO_ALLOWED_HOSTS` | `*` si DEBUG | Hosts permitidos, separados por comas |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | vacío | Orígenes de confianza para CSRF |
| `PRESERVARR_DATA_DIR` | `./data` | Base de datos y biblioteca |
| `PRESERVARR_DB_PATH` | `$DATA_DIR/db.sqlite3` | Ruta alternativa de SQLite |
| `PRESERVARR_SQLITE_TIMEOUT` | `30` | Segundos de espera antes de dar `database is locked` |
| `PRESERVARR_INDEXER_TIMEOUT` | `20` | Timeout de búsquedas y conexión con indexers |
| `PRESERVARR_QBITTORRENT_TIMEOUT` | `20` | Timeout de las llamadas a la Web API de qBittorrent |
| `PRESERVARR_QBITTORRENT_CACHE_SECONDS` | `10` | Segundos que se reutiliza el listado de torrents antes de volver a consultarlo |
| `PRESERVARR_QBITTORRENT_METADATA_TIMEOUT` | `120` | Tiempo máximo que un lote espera los metadatos de los magnets |
| `PRESERVARR_DOWNLOAD_TIMEOUT` | `1800` | Timeout máximo de una descarga directa |
| `PRESERVARR_DOWNLOAD_SYNC` | `true` | Sincronizar la cola de qBittorrent en Docker |
| `PRESERVARR_DOWNLOAD_SYNC_INTERVAL` | `5` | Segundos entre consultas a qBittorrent |
| `PRESERVARR_LIBRARY_PATH` | vacío | Sobrescribe la carpeta de biblioteca (útil en Docker) |
| `PRESERVARR_IMPORT_PATH` | `/data/import` | Carpeta por defecto del importador global (`DATA_DIR/import`) |
| `PRESERVARR_PORT` | `8787` | Puerto de referencia |
| `PRESERVARR_TIME_ZONE` | `UTC` | Zona horaria |
| `PRESERVARR_LANGUAGE` | `en-us` | Idioma de Django |
| `PRESERVARR_LOG_LEVEL` | `INFO` | Nivel de logging |
| `PRESERVARR_FETCH_COVERS` | `true` | Descargar carátulas desde Libretro thumbnails |
| `PRESERVARR_VALIDATE_COVERS` | `true` | Comprobar que las carátulas devuelven una imagen real |
| `PRESERVARR_COVER_TIMEOUT` | `10` | Timeout en segundos para la búsqueda de carátulas |
| `PRESERVARR_LIBRARY_SCAN` | `true` | Escaneo diario de la biblioteca en Docker |
| `PRESERVARR_LIBRARY_SCAN_INTERVAL_HOURS` | `24` | Horas entre escaneos automáticos de una carpeta |
| `PRESERVARR_SCAN_HISTORY_DAYS` | `30` | Días de historial de escaneos visibles en la interfaz |
| `PRESERVARR_WORKERS` | `2` | Número de tareas de fondo que pueden ejecutarse en paralelo |
| `PRESERVARR_SEARCH_WORKERS` | `4` | Búsquedas de juegos simultáneas dentro de una búsqueda de plataforma |
| `PRESERVARR_WORKER_HEARTBEAT_SECONDS` | `30` | Frecuencia del latido de los workers y base para recuperar tareas huérfanas |
| `PRESERVARR_DAT_SYNC` | `true` | Sincronización diaria de catálogos DAT |
| `PRESERVARR_DAT_SYNC_INTERVAL_HOURS` | `24` | Horas entre comprobaciones de un mismo catálogo |
| `PRESERVARR_DAT_TIMEOUT` | `60` | Timeout en segundos para descargar un DAT |
| `PRESERVARR_ADMIN_USERNAME` | `admin` | Usuario administrador creado por las migraciones |
| `PRESERVARR_ADMIN_PASSWORD` | `preservarr` | Contraseña inicial; cámbiala en producción |
| `PRESERVARR_ADMIN_EMAIL` | `admin@localhost` | Email del administrador inicial |
| `SCREENSCRAPER_DEVID` | vacío | Dev ID de la aplicación en ScreenScraper |
| `SCREENSCRAPER_DEVPASSWORD` | vacío | Contraseña de desarrollo de la aplicación |
| `SCREENSCRAPER_SOFTNAME` | `preservarr` | Nombre de software registrado en ScreenScraper |

Los ajustes de instancia (nombre, tema, idioma, renombrado, etc.) se editan desde **Settings** en la interfaz.

### Idioma

El idioma de origen de la interfaz es **inglés**. Las traducciones usan el
sistema estándar de Django/gettext:

```text
locale/es/LC_MESSAGES/django.po
locale/es/LC_MESSAGES/django.mo
locale/es/LC_MESSAGES/djangojs.po
locale/es/LC_MESSAGES/djangojs.mo
```

Las plantillas usan `{% trans %}` y `{% blocktrans %}`, los mensajes de Python
usan `gettext`/`ngettext`, y JavaScript usa el catálogo estándar
`JavaScriptCatalog` de Django.

Para actualizar las cadenas:

```bash
python manage.py makemessages -l es --no-wrap
python manage.py makemessages -d djangojs -l es --no-wrap
python manage.py compilemessages -l es
```

El catálogo `.mo` compilado se guarda en el repositorio para que el contenedor
no necesite herramientas de compilación en tiempo de ejecución.

La prioridad de idioma es:

1. preferencia del usuario guardada en su perfil;
2. idioma seleccionado en la cabecera durante la sesión;
3. idioma predeterminado del servidor en **Settings**;
4. `PRESERVARR_LANGUAGE` como último respaldo.

Solo se traducen las cadenas de interfaz: los nombres de plataformas, títulos
de juegos, descripciones y metadatos se muestran siempre tal cual están en la
base de datos.

Cada usuario puede cambiarlo desde el selector de la cabecera o desde
**Profile**. Para añadir otro idioma, añade su código a `LANGUAGES` en
`preservarr/settings.py`, crea `locale/<código>/LC_MESSAGES/django.po` con
`makemessages` y compílalo con `compilemessages`.

### SQLite y concurrencia

Preservarr usa SQLite por defecto y aplica automáticamente una configuración
pensada para que las peticiones web y los trabajos en segundo plano no choquen:

- **WAL**: permite leer mientras otro proceso escribe.
- **`busy_timeout`**: una escritura espera hasta `PRESERVARR_SQLITE_TIMEOUT`
  segundos (30 por defecto) antes de devolver `database is locked`.
- **Transacciones `IMMEDIATE`**: las escrituras reservan el bloqueo al empezar,
  evitando los interbloqueos por actualización de transacciones de lectura.

Si aun así aparece el error en un servidor con mucha actividad, sube
`PRESERVARR_SQLITE_TIMEOUT` (por ejemplo a `60`). Los trabajos de fondo se ejecutan con un número limitado de workers en paralelo
(`PRESERVARR_WORKERS`), así que este margen cubre la competencia normal entre
esos trabajos y las peticiones web.

## Autenticación

- Toda la interfaz web (dashboard, juegos, biblioteca, ajustes) requiere sesión iniciada.
- Crea el primer usuario con `python manage.py createsuperuser` o desde Docker:

  ```bash
  docker compose exec preservarr python manage.py createsuperuser
  ```

- `/login/`, `/logout/` y `/health/` son públicos; `/api/` queda fuera del login web y usa `X-Api-Key`.
- Las migraciones aseguran que el administrador inicial exista. Configúralo con las variables `PRESERVARR_ADMIN_*`.
- El comando `seed_demo` no crea usuarios: no sobrescribe la autenticación.

## Sección Games

La sección *Games* funciona como navegador de catálogo generado desde los DAT:

1. La portada lista las plataformas gestionadas con juegos totales, poseídos, faltantes y descargando.
2. Al entrar en una plataforma aparecen **todos los juegos de su DAT**, no solo los que ya están en disco. Los que no tienen archivos se muestran como **Missing**.
3. Los filtros **Owned / Missing / Downloading** afectan al listado y muestran contadores en tiempo real.
4. El listado se puede ver como **Posters** o como **tabla**.
5. La búsqueda global del encabezado busca en todas las plataformas.

Ya no existe la opción **Add game**: el catálogo se alimenta de los DAT y los
juegos nuevos aparecen al sincronizar la plataforma. Los juegos existentes
conservan su estado, archivos y metadatos.

### 1G1R y prioridad de regiones

En **Settings** hay una lista ordenable de regiones para 1G1R. Se pueden añadir
regiones y ordenarlas arrastrando; la primera tiene prioridad. Las plataformas
usan esa lista global por defecto.

En el **Edit** de cada plataforma se puede desmarcar
**Use global 1G1R regions** y definir un orden propio para esa plataforma.

1G1R es un **filtro duro**: cuando está activo, la base de datos solo guarda
la variante ganadora de cada grupo parent/clone según la prioridad configurada;
no se almacenan todas las variantes. Al cambiar la prioridad de regiones
(global o de una plataforma), el catálogo se recalcula: se añaden las variantes
que ahora ganan y se eliminan las que dejan de superar el filtro. Los juegos
que tienen archivos en disco nunca se eliminan.

El filtro se activa o desactiva con **Enforce 1G1R (hard filter)** en
**Settings**. Al desactivarlo, la siguiente sincronización vuelve a guardar
todas las variantes del DAT. La agrupación usa `variant_group` de Retool y, como
respaldo, el título normalizado.

### Monitorización selectiva

Al añadir una plataforma desde **Platform catalog**, la pantalla de
confirmación ofrece dos opciones:

- **Monitor all games**: marca todos los juegos de la plataforma como
  monitorizados y hace que los juegos nuevos del DAT también nazcan
  monitorizados.
- **Search them when accepting**: usa los juegos no poseídos como objetivos de
  búsqueda. No hay un estado *Wanted* aparte: cualquier juego monitorizado que
  falte se muestra como **Monitored** y es el que deben buscar los indexers.
  Requiere tener indexers y clientes de descarga configurados.

El estado *Wanted* se ha eliminado: **Monitored** lo sustituye en la interfaz.
Un juego monitorizado sin archivos aparece como *Monitored*; uno no monitorizado
aparece como *Missing*, y el que tiene archivos se muestra como **Owned**.

El estado es interno y lo gestiona el programa (escáner, descargas y
monitorización): no se puede editar desde la ficha del juego ni desde la API.

En el catálogo de una plataforma, la **vista de tabla** muestra un icono de ojo
a la izquierda del nombre de cada juego: naranja si está monitorizado y gris
tachado si no. Pulsarlo activa o desactiva la monitorización al instante, sin
recargar la página.

### Descargas directas e indexers

**Interactive search** abre un modal sobre la página actual (también desde los
iconos del listado de ROMs), lanza la búsqueda en segundo plano y va añadiendo
los releases en cuanto cada fuente responde. Al pulsar **Download**, la
descarga se encola mediante AJAX sin navegar fuera de la página. Preservarr la
importa con el formato configurado para la plataforma, vuelve a escanearla y
avisa por notificación al terminar.

**Automatic search** busca y elige la mejor release sin intervención. Puntúa
título, región, ruta/consola del torrent y tamaño esperado según el DAT,
penalizando protos, hacks, betas y variantes no deseadas. Está disponible en la
ficha del juego y en el listado de la plataforma. Desde la plataforma también
puedes lanzar **Auto search** para buscar todos los juegos monitorizados que
faltan.

- **Internet Archive** es el proveedor directo principal: busca por título y
  variantes regionales del DAT, y solo acepta archivos cuyo nombre normalizado
  coincide exactamente para evitar romhacks o secuelas.
- **MiNERVA** busca en su API y devuelve magnet links. Los torrents se envían a
  qBittorrent y aparecen en **Download queue**.
- **Prowlarr**: desde la lista de indexers, **Import from Prowlarr** lee su API
  y crea un indexador local por cada indexer de Prowlarr. Las búsquedas se
  delegan a Prowlarr (`/api/v1/search`) y los resultados torrent se envían a
  qBittorrent. Así puedes reutilizar los módulos/scrapers que ya tengas en
  Prowlarr sin reimplementarlos.
- **Importer**: desde la lista de indexers, **Importer** recorre una carpeta
  mixta y calcula el CRC de cada ROM, archivo comprimido o imagen de disco.
  Busca ese CRC en los DAT de todas las plataformas gestionadas y lo importa en
  la carpeta de la plataforma correspondiente, sin tener que separar los
  ficheros por consola.
- **Torznab y RSS** se consultan directamente: Torznab usa su endpoint
  `/api`, y RSS lee el feed configurado. Los magnet/enlaces torrent se envían
  a qBittorrent.
- Newznab y los scrapers HTML genéricos se retiraron porque no tenían soporte
  real; para esos casos se usa Prowlarr como puente.

En **Download clients** solo está disponible **qBittorrent**. Configura host,
puerto, SSL, credenciales, categoría y las rutas de descarga. Puedes usar
usuario y contraseña, o una **API Key** de qBittorrent 5.2 o superior; si
indicas una API Key, Preservarr la envía como `Authorization: Bearer` y se
salta el login por cookies:

- **qBittorrent path**: ruta tal y como la ve qBittorrent, por ejemplo
  `/downloads`.
- **Preservarr path**: la misma carpeta tal y como la ve Preservarr, por
  ejemplo `/data/downloads` en Docker o `./data/downloads` en local.

Ambos campos forman el mapeo y deben rellenarse juntos. Si qBittorrent y
Preservarr ven exactamente la misma ruta, déjalos vacíos.

Usa **Test connection** para comprobar el acceso a su Web API.

qBittorrent no ofrece callbacks, así que Preservarr consulta su API
periódicamente (`sync_downloads`, cada 5 s en Docker). La cola pasa de
*Queued* a *Downloading* y luego a *Completed*. Al terminar, el contenido se
copia a la carpeta de la plataforma y se escanea automáticamente.

Para no saturar su Web API, la sincronización mantiene un listado local
cacheado y, cuando todos los elementos tienen infohash, pide solo esos torrents
en lugar del listado completo. La sesión autenticada también se reutiliza entre
llamadas. La caché se refresca cada
`PRESERVARR_QBITTORRENT_CACHE_SECONDS` segundos; **Refresh queue** la salta y
reconcilia la cola inmediatamente. Además, una búsqueda automática de plataforma
agrupa todas las descargas y torrents encontrados en un único trabajo con
progreso por ROM y una sola notificación al terminar. Los magnets nuevos se
añaden en pausa, se esperan sus metadatos en conjunto y solo entonces se
selecciona el fichero y se reanuda la descarga; así no se abren archivos
incompletos ni se bloquea el lote entero por un magnet lento. Los fallos de
conexión se reintentan y no marcan la ROM como fallida. En el panel de
notificaciones, las tareas activas del mismo tipo y plataforma también se
muestran como una sola entrada (`Game download: <plataforma>`), con el progreso
agregado.

En la cola, los elementos en estado **Failed** tienen un botón **Retry**
individual y el botón **Retry failed (N)** reintenta todos los fallidos a la
vez, sin tener que volver a buscarlos. Además, los fallos se reintentan
automáticamente con espera progresiva (1 min, 5 min, 15 min, 1 h y luego cada
6 h), de modo que un error temporal de qBittorrent o de red no deja la descarga
bloqueada para siempre.

También puedes forzar la sincronización con:

```bash
make sync-downloads
```

Las páginas dinámicas usan **SSE**, no polling del navegador:

- cola de descargas: `/downloads/queue/events/`;
- notificaciones y progreso de trabajos: `/notifications/events/`;
- tabla y contadores de una plataforma: `/games/platform/<id>/events/`;
- contadores de la portada de plataformas: `/games/events/`;
- búsqueda de indexers: `/games/<id>/releases/<job>/events/`.

Solo se envían eventos cuando cambia el snapshot. El frontend cierra todos los
`EventSource` al navegar, recargar o salir de la página y los suspende cuando la
pestaña pasa a segundo plano, reabriéndolos al volver a estar activa. Además,
cada stream tiene una vida máxima de 30 s y el navegador lo reconecta
automáticamente. Así no quedan conexiones huérfanas acumuladas tras muchos F5
ni se consumen hilos por pestañas inactivas. El servidor de
producción usa Gunicorn con workers `gthread` (3×16 hilos) para mantener varias
conexiones SSE abiertas sin bloquear las peticiones normales. Los endpoints JSON
antiguos se conservan como fallback para navegadores sin `EventSource`.

### Renombrado de archivos

El listado de una plataforma incluye el botón **Preview renaming**. Abre un
modal con la lista de ROMs enlazados a juegos y muestra el nombre actual, el
nombre propuesto (a partir del título del juego en el catálogo, conservando la
carpeta y la extensión) y el estado de cada archivo. Los archivos que ya tienen
el nombre correcto se marcan como *Already correct*; los que chocarían con otro
archivo o cuyo original ya no existe se marcan como conflicto o ausente y no se
tocan.

El botón **Do it** aplica los renombrados listos para cambiar, actualiza las
rutas indexadas en la biblioteca y deja un evento en el historial.

## Plataformas prefijadas

Preservarr no permite crear plataformas personalizadas. El catálogo se carga
desde la lista oficial de RomM (454 entradas) mediante las migraciones y se
mantiene sincronizado en cada `migrate`.

- **Platforms** muestra solo las plataformas que has decidido gestionar.
- **Platform catalog** muestra todo el catálogo con búsqueda y filtros
  *All / Managed / Available*.
- **Add** abre una confirmación que pregunta si monitorizar todos los juegos y
  si buscarlos al aceptar; al confirmar, la plataforma pasa a gestionada.
  **Remove** deja de gestionarla sin borrar juegos ni archivos.
- El `slug` y la carpeta de cada plataforma coinciden con los de RomM, lo que
  facilita reutilizar la misma estructura de biblioteca.
- La **carpeta de destino** se configura una sola vez en *Settings*. Cada
  plataforma gestionada crea automáticamente su subcarpeta con el nombre que
  RomM usa para esa plataforma.
- La subcarpeta se puede cambiar desde **Edit** en la plataforma; el resto de
  datos (nombre, slug) siguen viniendo del catálogo.
- Puedes ajustar extensiones de ROM, requisito de BIOS y monitorización desde
  la edición de la plataforma.
- Cada plataforma tiene un **formato de importación** (ZIP por defecto) y un
  **nivel de compresión** de 0 a 9. Los formatos disponibles dependen de las
  extensiones: ZIP/7z siempre; CHD para plataformas de disco; CSO/ZSO para
  plataformas que aceptan ISO.

### Importación y conversión

Al importar una descarga, Preservarr:

1. Descomprime ZIP, 7z, CSO, ZSO o CHD si hace falta.
2. Identifica el ROM por nombre o CRC contra el DAT.
3. Lo comprime al formato configurado para la plataforma.
4. Lo guarda **directamente** en la carpeta de la biblioteca de la plataforma,
   con el nombre del DAT, sin conservar subcarpetas del torrent.

Los archivos ya existentes no se sobrescriben.
- Los iconos de plataforma proceden del proyecto
  [RomM](https://github.com/rommapp/romm) y de Libretro/RetroArch. La
  atribución completa está en
  [`static/platforms/icons/ATTRIBUTIONS.md`](static/platforms/icons/ATTRIBUTIONS.md).

El catálogo vive en `apps/platforms/data/romm_platforms.json`. Si RomM añade
plataformas nuevas, basta con ampliar ese archivo y ejecutar `migrate` para que
aparezcan como disponibles.

## Escanear la biblioteca

1. Indica la **carpeta de destino** en *Settings* y activa las plataformas que
   quieras gestionar desde *Platform catalog*.
2. Ejecuta el escáner:

```bash
python manage.py scan_library
# solo una carpeta interna concreta (id de RootFolder)
python manage.py scan_library --root 3
# sin calcular CRC32 (más rápido)
python manage.py scan_library --no-hash
# sin buscar carátulas durante el escaneo
python manage.py scan_library --no-covers
# solo carpetas sin un escaneo reciente
python manage.py scan_library --due
```

También puedes lanzar el escaneo de una plataforma desde su listado de juegos
con el botón **Refresh**. El trabajo se ejecuta en segundo plano y avisa en la
campana de notificaciones al terminar.

Preservarr crea una subcarpeta por plataforma dentro del destino, usando el
nombre de carpeta de RomM. Si cambias el destino o la subcarpeta, las rutas se
actualizan sin perder los registros de archivos ni el historial de escaneos.

El escáner:

- Recorre la carpeta respetando las extensiones configuradas en la plataforma.
  Además se aceptan automáticamente formatos comprimidos:
  - **ZIP** y **7z** en cualquier plataforma con extensiones definidas.
  - **CHD** en plataformas que usan imágenes de disco (ISO, CUE, GDI, CDI…).
  - **ZSO** en plataformas que soportan ISO (por ejemplo PSP o PS2).

  Una NES, por ejemplo, acepta `.zip` y `.7z` pero no `.chd` ni `.zso`, porque
  no trabaja con imágenes ISO.
- Registra cada archivo como `GameFile` con tamaño y CRC32.
- Verifica el **CRC real del ROM** contra el DAT de la plataforma:
  - En ficheros normales (incluidos ISO) calcula el CRC del propio ROM.
  - En ZIP y 7z usa el CRC del miembro descomprimido, no el del contenedor.
  - En **CSO y ZSO** descomprime bloque a bloque en memoria y calcula el CRC
    del ISO resultante, descartando cada bloque ya procesado.
  - En **CHD** extrae bloques acotados con `chdman`, los procesa en memoria y
    los libera. En CHD de CD compara cada pista (incluido el pregap de
    Redump) con las entradas del DAT; en CHD de DVD compara el ISO completo.
  - Marca cada archivo como **Valid**, **Invalid**, **Unverified** o **Can't verify**.
  - Los ficheros de descriptor (`.cue`, `.gdi`, `.m3u`) se marcan como
    **Unverified**: sus pistas se verifican por separado.

  La verificación de CHD requiere `chdman` (paquete `mame-tools` en Debian y
  derivados). La imagen Docker ya lo incluye.
- Intenta asociarlo a un juego por título normalizado (ignora etiquetas como `(USA)` o `[Rev 1]`).
  Si el título no coincide pero el CRC sí, usa la entrada del DAT para enlazar el juego.
- Marca el juego como `Owned` cuando encuentra una coincidencia.
- Elimina los `GameFile` cuyo archivo ya no está en disco. Si el juego se queda
  sin archivos vuelve a `Missing` y, con **Unmonitor deleted** activo, se
  desmonitoriza.
- Guarda un registro en `LibraryScan` y otro en `History`.
- Si encuentra un juego sin carátula, la busca automáticamente.

En Docker, el contenedor ejecuta `scan_library --due` cada hora y solo escanea
carpetas cuyo último escaneo correcto sea más antiguo que el intervalo
configurado. Fuera de Docker puedes usar cron:

```cron
30 3 * * * cd /ruta/preservarr && .venv/bin/python manage.py scan_library --due
```

## Carátulas

Las carátulas se obtienen de la colección
[Libretro thumbnails](https://github.com/libretro-thumbnails), que usa nombres
No-Intro compatibles con RomM. Cada imagen se **descarga y se guarda dentro de
`data/media/covers/<plataforma>/` en formato WebP**; la base de datos solo
guarda la ruta relativa y la web sirve la imagen local desde `/media/`. No se
enlaza al exterior en ningún listado. Cada carátula se descarga, se convierte y
se registra en la base de datos de inmediato, así que una interrupción no
pierde las que ya estaban listas.

La misma función se usa en todos los flujos:

- Al **añadir o editar** un juego, si no tiene carátula se busca una.
- Durante `scan_library`, para los juegos que encuentren archivos.
- Con el botón **Update covers** de cada plataforma, que actualiza **toda la
  plataforma**, no solo la página visible: rellena las que faltan y comprueba
  las existentes, eliminando imágenes rotas o punteros de Git LFS y
  sustituyéndolos por otra variante válida cuando es posible. El trabajo se
  encola y se ejecuta en segundo plano, mostrando el aviso **Covers queued…** o
  **Updating covers…** mientras está en marcha. Varias plataformas pueden
  procesarse en paralelo según `PRESERVARR_WORKERS`. Las
  URLs externas de versiones anteriores se descargan y se convierten en
  archivos locales automáticamente.
- Desde la ficha del juego con **Update cover** (solo si falta o está rota) y
  **Force cover** (ignora la URL actual y vuelve a buscar).
- Desde la línea de comandos para todas las plataformas:

```bash
python manage.py update_covers
# solo una plataforma
python manage.py update_covers --platform snes
# refrescar también las que ya tienen carátula
python manage.py update_covers --all
# convertir URLs externas antiguas en archivos locales, sin buscar nuevas
python manage.py localize_covers
# recomprimir las carátulas locales existentes a WebP
python manage.py optimize_covers
# recalcular el catálogo guardado según el filtro 1G1R actual
python manage.py apply_one_game_one_rom
```

El botón de una plataforma solo modifica los juegos de esa plataforma y no
permite encolar dos trabajos para la misma plataforma. El comando
`update_covers` sin `--platform` sí recorre todas las plataformas gestionadas;
usa `--platform <slug>` para limitarlo. Las tareas de varias plataformas se
procesan en cola, con hasta `PRESERVARR_WORKERS` en paralelo.

Mientras hay tareas activas, la campana de notificaciones muestra una barra de
progreso con los juegos procesados. Al terminar, la tarea crea una notificación
con el resultado y enlaza de vuelta a la plataforma. La campana muestra el
número de notificaciones sin leer, permite marcarlas todas como leídas y
comprueba periódicamente si hay novedades, así que también avisa con un toast
si terminas navegando en otra sección.

## Metadatos

Los metadatos textuales (descripción, desarrollador, editor, género y año) se
pueden obtener de [ScreenScraper](https://www.screenscraper.fr/) o reutilizar
los que ya tenga una instancia de [RomM](https://romm.app/). Para ScreenScraper,
la API se autoriza con credenciales de **aplicación** (`devid`, `devpassword`
y nombre del software), que pertenecen a la cuenta de desarrollador registrada
para Preservarr y **no aparecen en la página de miembro normal**. Normalmente
las proporciona la propia instalación mediante las variables
`SCREENSCRAPER_DEVID`, `SCREENSCRAPER_DEVPASSWORD` y
`SCREENSCRAPER_SOFTNAME`, así que no tienes que rellenarlas. En **Settings**
solo necesitas, si quieres ampliar la cuota, tu usuario y contraseña de
miembro de ScreenScraper; son opcionales.

- **Metadata provider** permite elegir **ScreenScraper**, **RomM** o
  **Demo metadata**.
- Con **RomM** solo hay que indicar la URL base (`http://romm:8080`) y una API
  Key con permiso de lectura. Preservarr busca la plataforma en RomM, descarga
  el listado de ROMs una vez y reutiliza descripción, desarrollador, editor,
  género y año. Si el ROM no está emparejado en RomM, no se inventa nada: el
  valor local existente se conserva.
- Si RomM usa un certificado autofirmado, activa **Ignore RomM SSL
  certificate**. Está pensado solo para servidores de confianza.
- El botón **Test metadata API** guarda la configuración y prueba el proveedor
  seleccionado (ScreenScraper o RomM), mostrando un aviso con el resultado.
- El modo demo genera descripciones y datos locales, sin red ni credenciales,
  para probar la cola, el progreso y la interfaz durante el desarrollo. No debe
  usarse en producción.
- **Metadata language** elige el idioma de las sinopsis y géneros. Si un juego
  no tiene traducción se usa inglés y, si tampoco existe, el único texto
  disponible.
- El botón **Update metadata** de cada plataforma refresca todos sus juegos en
  segundo plano, con barra de progreso y notificación al terminar.
- Al cambiar el idioma en *Settings* se encolan automáticamente las
  plataformas gestionadas para volver a descargar los textos en el nuevo
  idioma.
- Solo se sobrescriben los campos que ScreenScraper devuelve; si un juego no
  aparece o no tiene un dato, el valor local se conserva.

```bash
# actualizar metadatos de todas las plataformas gestionadas
python manage.py update_metadata
# solo una plataforma
python manage.py update_metadata --platform snes
```

Con ScreenScraper las peticiones son secuenciales para respetar sus límites y
una plataforma grande puede tardar bastante. Con RomM se descarga una sola vez
el listado de ROMs de la plataforma y el emparejamiento se hace localmente.
En ambos casos el trabajo queda en segundo plano.

La lista de archivos de cada plataforma se cachea en memoria durante una hora,
así que actualizar una colección completa descarga el índice una sola vez. Si
la instancia no tiene salida a internet, desactiva la función con
`PRESERVARR_FETCH_COVERS=false`; los juegos mantienen sus iniciales como
respaldo.

## Catálogos DAT

Preservarr puede cachear localmente los listados verificados de ROMs (CRC,
MD5, SHA1, región, serial y relaciones parent/clone). Solo se descargan las
plataformas que estén marcadas como gestionadas.

### Fuentes legales

- **Libretro Database** (`libretro/libretro-database`, licencia CC BY-SA 4.0):
  espejo público de los DAT de No-Intro y Redump. Es la fuente automática por
  defecto y se descarga desde `raw.githubusercontent.com`, sin cuentas ni
  scraping.
- **No-Intro DAT-o-MATIC** (<https://datomatic.no-intro.org/>): fuente oficial.
  Sus paquetes **P/C XML** incluyen `cloneof`/`romof`. La descarga automática
  masiva no se realiza para respetar sus términos; puedes descargar el P/C XML
  y ejecutar `import_dat` para incorporarlo.
- **Redump** (<http://redump.org/dats/>): DAT oficiales de sistemas en disco.
  También se pueden importar manualmente con `import_dat`.
- **Retool clone lists**
  (`unexpectedpanda/retool-clonelists-metadata`, BSD-3-Clause): grupos de
  variantes regionales parent/clone que se descargan junto al DAT y se guardan
  en `DatGame.variant_group`. Es la base para aplicar 1G1R con prioridad de
  región.

No se descarga ni distribuye ningún ROM: solo metadatos y hashes.

### Caché y actualizaciones

Los archivos se guardan en `data/dats/<plataforma>.dat` y
`data/dats/<plataforma>.clones.json`. Cada comprobación usa `ETag` y
`If-Modified-Since`, de modo que si el listado no ha cambiado el servidor
responde `304` y no se vuelve a descargar.

También puedes lanzarlo manualmente con el botón **Update DATs** de la sección
*Platforms* (afecta solo a las plataformas gestionadas).

```bash
# comprobar y actualizar solo las plataformas gestionadas
python manage.py sync_dats

# solo las que llevan más de PRESERVARR_DAT_SYNC_INTERVAL_HOURS sin revisar
python manage.py sync_dats --due

# una plataforma concreta, forzando la descarga
python manage.py sync_dats --platform snes --force

# importar un P/C XML oficial descargado a mano
python manage.py import_dat --platform snes --file "Nintendo - SNES (P/C).xml"

# importar también una lista de clones de Retool
python manage.py import_dat --platform psx --file "Sony - PlayStation.dat" \
  --clone-list "Sony - PlayStation (Redump).json"
```

En Docker, el contenedor arranca un comprobador cada hora que ejecuta
`sync_dats --due` cuando `PRESERVARR_DAT_SYNC=true`. Fuera de Docker puedes
usar cron:

```cron
0 3 * * * cd /ruta/preservarr && .venv/bin/python manage.py sync_dats --due
```

Los modelos `DatFile` y `DatGame` quedan disponibles para la futura selección
1G1R: agrupa por `variant_group`, elige la región preferida y conserva una sola
copia por grupo.

Un DAT importado manualmente se conserva: `sync_dats` no lo sobrescribe salvo
que se ejecute con `--force`. Así puedes usar un P/C XML oficial con
`cloneof`/`romof` y seguir actualizando el resto de plataformas automáticamente.

## API REST

Crea una API key:

```bash
python manage.py create_api_key "Mi script" --user admin
```

La clave se muestra una sola vez en la salida del comando (también puedes crearla desde `/admin/core/apikey/`).

```bash
curl -H "X-Api-Key: TU_CLAVE" http://localhost:8787/api/v1/status/
curl -H "X-Api-Key: TU_CLAVE" http://localhost:8787/api/v1/games/?search=mario
```

Recursos disponibles en `/api/v1/`:

`platforms`, `games`, `rootfolders`, `files`, `scans`, `indexers`, `downloadclients`, `downloadqueue`, `history`, `settings`, `apikeys`, `status`.

La API admite paginación (`?page=`), búsqueda (`?search=`), filtros (`?status=missing`, `?monitored=true`) y ordenación (`?ordering=title`). Las peticiones requieren una API key válida o una sesión de staff.

## Tests

```bash
python manage.py test
```

Cubren autenticación, administrador inicial, catálogo RomM, altas/bajas de plataformas, sincronización de DAT, población del catálogo de juegos, dashboard, ajustes, navegación por plataformas, vistas posters/tabla, búsqueda y descarga directa, qBittorrent, API, escaneo y verificación de biblioteca, notificaciones, tareas en segundo plano y normalización de títulos.

## Roadmap

Ideas naturales para continuar el proyecto:

1. **Más proveedores de metadatos**: IGDB, TheGamesDB y MobyGames además de ScreenScraper.
2. **Newznab y scrapers HTML**: integración genérica o mediante Prowlarr.
3. **Importación automática**: hardlinks y detección avanzada de sets.
4. **Cola persistente de tareas**: Celery + Redis para escaneos, búsquedas y trabajos que sobrevivan a un reinicio del servidor.
5. **Webhooks** y notificaciones externas (Discord, Telegram, etc.).
6. **Roles y permisos** (administrador, invitado) y API keys por usuario.
7. **Catálogo remoto**: importar listados No-Intro/Redump para marcar automáticamente qué juegos faltan por plataforma.
8. **Sincronización con RomM**: importar plataformas, juegos y archivos desde una instancia RomM existente.

## Aviso

Preservarr no incluye ni distribuye ROMs. Úsalo únicamente con contenido que tengas derecho a conservar y respeta la legislación de tu país.
