# ToDo — Cola de descargas e importación

> Estado: las fases 1–3 (estados `Waiting to import`/`Importing`, cola filtrada y ordenada, y caducidad de historial) están implementadas en la versión 0.27.0. Queda pendiente únicamente la detección automática de ficheros nuevos en torrents.

## Objetivo

Hacer que la cola de descargas muestre de forma limpia el estado real de cada descarga y de su importación posterior, incluyendo un estado intermedio de espera mientras el torrent ya ha terminado en qBittorrent pero todavía no ha empezado la importación.

La cola debe mostrar únicamente descargas/importaciones activas y descargas fallidas. Las descargas completadas o saltadas deben desaparecer de la vista normal de la cola.

## Estados propuestos de `DownloadItem`

Añadir a `DownloadItem.Status`:

- `QUEUED` — En cola en el cliente de descargas.
- `DOWNLOADING` — Descargando.
- `WAITING_IMPORT` — **Espera para importar**: la descarga ha llegado al 100 % y qBittorrent la ha dado por terminada, pero la importación aún no ha empezado.
- `IMPORTING` — Importando (incluye descompresión, conversión a CHD/CSO/ZIP/7z y verificación posterior).
- `COMPLETED` — Importado correctamente.
- `SKIPPED` — Omitido/duplicado.
- `FAILED` — Fallido; debe permanecer visible en la cola.

Etiquetas visuales:

- `WAITING_IMPORT`: «Espera para importar» / «Waiting to import».
- `IMPORTING`: «Importando» / «Importing».

## Flujo de estados

1. `sync_client()` consulta el torrent.
2. Mientras descarga: `QUEUED` / `DOWNLOADING` con el porcentaje real.
3. Cuando el torrent está al 100 %, `state` es completado y `amount_left == 0`:
   - Si aún no se ha importado (`imported_at is None`), pasar a `WAITING_IMPORT`, guardar `progress = 100` y persistir inmediatamente.
   - No ejecutar la conversión/importación dentro del poll de qBittorrent si eso impide ver el estado de espera.
4. El worker/proceso de importación toma los elementos en `WAITING_IMPORT`:
   - Pasar a `IMPORTING` y guardar antes de llamar a `import_source()`.
   - Al terminar correctamente: `COMPLETED` y `imported_at`.
   - Si se omite/duplica: `SKIPPED` y motivo.
   - Si falla: `FAILED` con error y política de reintento existente.
5. Si el proceso se interrumpe durante `IMPORTING`, al recuperar debe poder volver a `WAITING_IMPORT` o reintentar la importación sin dejar el elemento bloqueado.

## Visibilidad de la cola

- La vista normal de la cola debe incluir:
  - `IMPORTING`
  - `WAITING_IMPORT`
  - `DOWNLOADING`
  - `QUEUED`
  - `FAILED`
- Ocultar por defecto:
  - `COMPLETED`
  - `SKIPPED`
- Decisión acordada: conservar las filas `COMPLETED`/`SKIPPED` en la base de datos para métricas, API e historial, pero excluirlas de la consulta por defecto de la cola y **caducarlas automáticamente** pasado un tiempo configurable para que la BBDD no crezca indefinidamente.
- Mantener visible `FAILED` para poder revisarlo y reintentarlo. Los fallidos no se eliminarán automáticamente mientras sigan pendientes de revisión; se borran manualmente o al reintentarlos correctamente. Valorar opcionalmente una retención específica para fallidos antiguos si hiciera falta.
- El filtro de estados de la cola debe incluir los nuevos estados; valorar si se permite consultar `COMPLETED`/`SKIPPED` mediante filtro explícito o si se dejan solo en historial/API.
- Actualizar el subtítulo de la página: ya no debería decir solo «Active and recent downloads» si solo se muestran activas y fallidas.

## Caducidad y limpieza de la cola

- Añadir ajuste configurable, por ejemplo `PRESERVARR_DOWNLOAD_HISTORY_DAYS` (valor por defecto recomendado: **90 días**, similar a `PRESERVARR_IMPORT_HISTORY_DAYS`).
- Documentarlo en `.env.example` y README.
- Purgar periódicamente solo filas terminales antiguas:
  - `COMPLETED`
  - `SKIPPED`
  - Usar como referencia `imported_at` si existe, si no `updated_at`.
- Mantener `FAILED` y estados activos (`QUEUED`, `DOWNLOADING`, `WAITING_IMPORT`, `IMPORTING`) sin caducar.
- Ejecutar la purga desde una tarea programada diaria (por ejemplo `Download history cleanup`, o integrada en la limpieza diaria existente) para no depender de que alguien abra la cola.
- Las métricas diarias (`record_snapshot`) deben seguir conservando los contadores históricos aunque se purguen los `DownloadItem` antiguos.
- Añadir tests de:
  - Borra `COMPLETED`/`SKIPPED` más antiguos que la retención.
  - Conserva los recientes.
  - Conserva `FAILED` y los estados activos.
  - Respeta el ajuste de días configurado.

## Ordenación de la cola

Ordenar por prioridad de estado y después por progreso descendente:

1. `IMPORTING`
2. `WAITING_IMPORT`
3. `DOWNLOADING` — mayor `progress` primero, después por fecha de actualización/alta más reciente.
4. `QUEUED`
5. `FAILED` — al final, pero siempre visible; dentro de fallidos, el más reciente primero.

Los elementos en `WAITING_IMPORT` e `IMPORTING` deben aparecer al principio, por delante de las descargas en curso. Mostrar `progress = 100` en ambos estados o una barra/indicador equivalente.

## Integración con el flujo actual

- `apps/downloadclients/models.py`:
  - Ampliar `DownloadItem.Status`.
  - Generar migración de `AlterField` para `status`.
- `apps/downloadclients/sync.py`:
  - Separar la detección de descarga completada (`WAITING_IMPORT`) de la ejecución de la importación (`IMPORTING` → resultado).
  - Persistir el estado antes de lanzar `import_completed()` / `import_source()`.
  - Revisar `reconcile_game_statuses()` para considerar activos `QUEUED`, `DOWNLOADING`, `WAITING_IMPORT` e `IMPORTING`.
  - Revisar reintentos: `DownloadItemRetryView` y `DownloadQueueRetryAllView` deben dejar el elemento en `QUEUED` y limpiar `imported_at`, error y contadores.
- `apps/downloadclients/views.py`:
  - `queue_queryset()`: excluir `COMPLETED` y `SKIPPED` por defecto y aplicar la nueva ordenación con `Case`/`When`.
  - `queue_snapshot()`: incluir los nuevos estados y etiquetas para el SSE.
  - `failed_count` y contadores de la cola deben seguir funcionando.
  - Revisar `live_stats()` / `system_status()` para que `queue_active_count` y la API reflejen correctamente los nuevos estados.
  - Revisar `sync_client`/`sync_all` y las métricas (`record_snapshot`, `completed_period`, `failed_period`).
- `templates/downloads/queue.html` y JS asociado:
  - Mostrar badge para `WAITING_IMPORT` e `IMPORTING`.
  - Revisar la columna «Imported» y el estado vacío.
  - Mantener botones de reintento/borrado solo donde corresponda.
- Traducciones:
  - Añadir cadenas nuevas a `locale/es/LC_MESSAGES/django.po`.
  - Recompilar `django.mo`.

## Evitar el solapamiento de importaciones

- Revisar por qué `sync_client()` podía importar a la vez que una importación de carpeta:
  - El worker de descargas (`preservarr-download-sync`) no pasa por el límite de `HEAVY_JOB_KINDS`.
  - La importación de descargas debe coordinarse con el worker de importación o usar un mecanismo de exclusión equivalente.
- Mantener la posibilidad de dos heavy workers para ficheros pequeños si se desea, pero evitar:
  - Dos conversiones del mismo destino con el mismo `.chd-tmp`.
  - Más conversiones CHD simultáneas de las permitidas.
- Opciones a valorar:
  - Lock por fichero destino o nombre temporal único por job (UUID/PID) para evitar colisiones.
  - Lock/semáforo global opcional para `chdman` o para la fase de importación.
  - Cola explícita de importación de descargas en `WAITING_IMPORT` procesada secuencialmente/respetando el límite de workers.

## Tests a añadir/actualizar

- Transición `DOWNLOADING` → `WAITING_IMPORT` al completarse el torrent al 100 %.
- Paso `WAITING_IMPORT` → `IMPORTING` → `COMPLETED` y `IMPORTING` → `FAILED`.
- Cola normal:
  - Incluye `QUEUED`, `DOWNLOADING`, `WAITING_IMPORT`, `IMPORTING` y `FAILED`.
  - Excluye `COMPLETED` y `SKIPPED`.
- Ordenación:
  - `IMPORTING` primero.
  - Después `WAITING_IMPORT`.
  - Después `DOWNLOADING` por porcentaje descendente.
  - Después `QUEUED`.
  - `FAILED` visible al final/según criterio acordado.
- SSE/snapshot con los nuevos estados.
- Reintento de fallidos y reintento masivo limpian correctamente el estado.
- `reconcile_game_statuses()` mantiene el juego como descargando/activo durante `WAITING_IMPORT` e `IMPORTING`.
- `DownloadQueueBulkDeleteView` y borrado individual siguen funcionando.
- Traducciones y plantillas.
- Migración de `DownloadItem.Status`.

## Documentación

- Actualizar `CHANGELOG.md` con la nueva cola y estados.
- Actualizar README si se documenta el flujo de descargas/importaciones.

## Futuro — Detección automática de ficheros nuevos en torrents (para más adelante)

**No forma parte de este cambio.** Ahora mismo el usuario descarga todos los ficheros de un torrent (normalmente de una plataforma completa) y luego los importa manualmente con el importador de carpetas. La cola de descargas solo sigue los `DownloadItem` creados por Preservarr.

Más adelante, estudiar:

- Detectar ficheros nuevos o torrentes no gestionados en qBittorrent y/o dentro de torrentes ya seguidos.
- Emparejar cada fichero con su plataforma/juego mediante título, extensiones y/o CRC contra los DAT.
- Crear automáticamente un `DownloadItem` por juego detectado, evitando duplicados y respetando los filtros de catálogo.
- Mostrar esos elementos en la cola con los mismos estados (`WAITING_IMPORT`, `IMPORTING`, `COMPLETED`, `FAILED`, etc.) y su caducidad.
- Integrar la importación automática de esos ficheros con el flujo de importación existente, sin obligar a pasar por el importador de carpetas.
- Definir qué hacer con torrentes compartidos por varios juegos y cómo evitar reimportar ficheros ya importados.
