# Módulo FotMob: Extracción y ETL

Este módulo es el motor principal del proyecto. Se conecta a la API no documentada de FotMob para descargar ligas,
partidos y páginas de jugadores y equipos del fútbol argentino, los guarda en disco como JSON (*data lake* local) y
después los procesa y los carga en PostgreSQL.

> **Créditos:** la extracción de FotMob se inspiró en [LanusStats](https://github.com/federicorabanos/LanusStats),
> la librería de Federico Rábanos para obtener datos de fútbol de FotMob, Sofascore, FBref, Transfermarkt y otras
> fuentes. Las primeras pruebas con esas fuentes están en `sources/lanusStats/pruebas/`.

## Archivos del módulo

* `fotmob_scraper.py`: descarga principal. Recorre las ligas y temporadas de `configs/config.py` con un sistema de
  "goteo" (pausas al azar entre pedidos) y guarda el progreso en `checkpoint.json` para poder retomarlo.
* `fotmob_updater.py`: baja solo lo que falta de una liga y temporada puntual. Ideal para torneos en curso o para
  completar una temporada vieja.
* `fotmob_perfiles.py`: baja las páginas de jugador y de equipo de todos los que aparecen en los partidos ya
  descargados. Las páginas de menos de 30 días no se vuelven a pedir.
* `inyect_fotmob.py`: ETL de ligas y partidos. Lee los JSON y los reparte en las tablas (`ediciones`, `posiciones`,
  `partidos`, `alineaciones`, `stats_jugador_partido`, `eventos`, `tiros`, `momentum`, `partido_equipos`, `bajas`,
  `tecnicos`, `arbitros`, `estadios`...).
* `inyect_perfiles.py`: ETL de las páginas de jugador y equipo (nacimiento, altura, contrato, valores de mercado,
  trayectoria, títulos, planteles, técnicos e historial de posiciones).
* `auditor.py`: cuenta y verifica los archivos descargados.

Los IDs de FotMob de cada competición y sus temporadas están en `configs/config.py`.

## Desafíos técnicos resueltos

### 1. Sistemas anti-bot (Cloudflare Turnstile)
Las APIs deportivas modernas bloquean los pedidos automatizados estándar (como la librería `requests`). Este módulo usa
**nodriver** para manejar un Chrome indetectable. El perfil local (`chrome_profile`) guarda las cookies y el permiso de
la sesión, así las ejecuciones siguientes corren solas. Si FotMob pide verificación, el script se frena hasta que se
resuelve a mano en la ventana de Chrome.

### 2. Datos asimétricos (lectura defensiva)
Los *payloads* cambian mucho según la importancia del partido: uno de Primera trae xG, mapa de tiros y estadísticas de
cada jugador; uno del ascenso, no. También cambian con el tiempo: dos formatos de alineación, nombres como texto u
objeto, y desde el Clausura 2026 goles y tarjetas con `eventId` 0 (se les da un ID negativo estable por partido). El
ETL lee las estructuras anidadas sin romperse ante valores faltantes.

### 3. Nombres de competición y temporada
FotMob cambió de formato con los años (`"Liga Profesional Clausura"` + ronda `"13"` pasó a `"Liga Profesional
Argentina"` + `"Clausura - Round 13"`) y publica algunas competiciones con nombres genéricos (`"Cup"`, `"Super Cup"`,
`"Primera B Nacional"`). El ETL lo normaliza todo al formato de la base, playoffs incluidos. La temporada de cada
partido sale del fixture de su liga (el detalle del partido no la trae), así una temporada como `2016/2017` queda en
una sola edición.

### 4. Carga idempotente
Las tablas tienen restricciones `UNIQUE` y los scripts usan `ON CONFLICT DO UPDATE` u `ON CONFLICT DO NOTHING`. Se
pueden correr las veces que haga falta: los datos se actualizan si cambiaron (por ejemplo, el resultado de un partido
en curso) sin generar duplicados, y lo que no viene en un JSON no pisa lo que ya estaba.

### 5. El JSON completo de las estadísticas de equipo
La columna `metadata` (`JSONB`) de `partidos` guarda el bloque completo de estadísticas de los equipos, así una métrica
que hoy no se usa (por ejemplo, la posesión) se puede analizar después sin volver a consultar la API.

## Primer uso

1. Configurá la base: copiá `.env.example` a `.env` y completá `ARGSTATS_DB_URL`, o definila en la consola:
   ```powershell
   $env:ARGSTATS_DB_URL = "postgresql://usuario:contraseña@localhost:5432/nombre_db"
   ```
2. Desde la raíz del repo, corré `python sources/fotmob/fotmob_scraper.py`. El perfil de Chrome queda en la carpeta
   `chrome_profile` de la raíz.
3. Si el script se frena por un bloqueo, andá a la ventana de Chrome que se abrió, resolvé el captcha y presioná
   `ENTER` en la consola.
4. Las cookies quedan guardadas en el perfil para las próximas ejecuciones.

El progreso queda en `data/fotmob/checkpoint.json`. Si la ejecución se corta, volvé a correr el comando y sigue desde
el último partido descargado. Para empezar de cero, borrá ese archivo.

## Carga en la base

Con los JSON descargados en `data/fotmob/`:

```bash
python sources/fotmob/inyect_fotmob.py      # ligas (tablas) y partidos
python sources/fotmob/inyect_perfiles.py    # jugadores y equipos (o --tipo player / --tipo team)
```

## Torneos en curso y temporadas sueltas (`fotmob_updater.py`)

Para seguir una liga que se está jugando, o completar una temporada vieja, no hace falta correr el scraper completo:

```bash
python sources/fotmob/fotmob_updater.py 112 2026          # Liga Profesional 2026
python sources/fotmob/fotmob_updater.py 8965 "2016/2017"  # Primera Nacional 2016/17
```

Lee el fixture de esa liga y baja solo los partidos que todavía no están en disco.

## Páginas de jugador y equipo (`fotmob_perfiles.py`)

```bash
python sources/fotmob/fotmob_perfiles.py                         # equipos y después jugadores
python sources/fotmob/fotmob_perfiles.py --tipo player --ids 1234,5678
```

Por defecto toma todos los equipos y jugadores (titulares, suplentes y bajas) de los partidos descargados. Cambian
poco, así que conviene volver a bajarlos de vez en cuando y no en cada actualización.
