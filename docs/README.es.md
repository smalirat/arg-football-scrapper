# ArgStats · Arg Football Scrapper

[English](../README.md) · **Español**

El repositorio central de **ArgStats**, un proyecto open source que arma una base unificada del fútbol argentino: Liga
Profesional, Primera Nacional, Primera B Metropolitana, Federal A, Copa Argentina e historia de Primera desde 1931.

En lugar de depender de una única API, funciona como agregador: recopila, cruza y limpia datos de varios proveedores
(FotMob, Kaggle, Football-Data.co.uk) y los carga en un único schema PostgreSQL, independiente de la fuente.

---

## El ecosistema ArgStats

| Repositorio | Rol |
|---|---|
| **arg-football-scrapper** (este) | Scrapers y ETL por fuente, cargas históricas y chequeos de la base. |
| [argstats-n8n](https://github.com/smalirat/argstats-n8n) | Pipeline semanal orquestado con n8n que mantiene al día todas las competiciones. |
| [arg-stats](https://github.com/smalirat/arg-stats) | El sitio de estadísticas y su API. **Demo:** [arg-stats.duckdns.org](https://arg-stats.duckdns.org) |

```
   FotMob · Kaggle · Football-Data.co.uk · (+)
                 │
                 ▼
 arg-football-scrapper ──┐  (cargas históricas)
                         ├──► PostgreSQL ◄── arg-stats (API Express + Astro)
 argstats-n8n ───────────┘  (actualización semanal)
```

## Arquitectura

El sistema está organizado por fuente, así se puede sumar un proveedor nuevo sin tocar los demás:

1. **Scraping.** Extractores en Python adaptados a cada fuente. A FotMob se llega con un Chrome automatizado
   (`nodriver`) con un perfil persistente que conserva el permiso de Cloudflare Turnstile entre ejecuciones. El JSON
   crudo se guarda primero en disco, así la carga se puede repetir sin volver a pedirle nada a la fuente.
2. **Transformación por fuente.** Cada fuente tiene su módulo de normalización para sus particularidades: IDs y
   nombres distintos para un mismo equipo, competiciones que cambiaron de nombre con los años, etapas y rondas de
   playoff en varios formatos.
3. **Carga centralizada.** Escrituras idempotentes (`INSERT … ON CONFLICT`) al schema común, para fusionar varias
   fuentes y repetir cargas sin duplicados.

## Qué aporta cada fuente

| Fuente | Datos | Módulo |
|---|---|---|
| **FotMob** | Fixtures, tablas, resultados, alineaciones, eventos, tiros con xG, momentum, ~70 estadísticas por jugador y partido, estadísticas de equipo, árbitro, estadio, técnicos, lesionados y suspendidos; páginas de jugador y de equipo (carrera, valores de mercado, títulos, planteles). | [sources/fotmob](../sources/fotmob/README.md) |
| **Kaggle** | Resultados de Primera desde 1931 (CSV), para el archivo histórico. | [sources/kaggle](../sources/kaggle/README.md) |
| **Football-Data.co.uk** | Cuotas de apuestas históricas (promedio y Pinnacle) de partidos de Primera que ya están en la base. | [sources/footballDataUk](../sources/footballDataUk/README.md) |

FotMob no publica el mismo detalle en todas las categorías: en la Primera Nacional tiene alineaciones y eventos, pero
no estadísticas de jugadores ni tiros; en la Primera B Metro y el Federal A, ni alineaciones ni estadísticas de
jugadores.

## Decisiones técnicas

- **Un ID por entidad.** La clave de un partido es su ID de FotMob. Los partidos históricos sin ID universal usan un
  rango reservado (`9000000000 + n`), y los IDs de equipo de los datasets históricos se traducen a los de FotMob antes
  de escribir (`configs/equipos_kaggle.py`), así toda la historia de un club queda en una sola fila.
- **Ediciones en lugar de torneos en texto libre.** Un partido pertenece a una edición: competición/etapa más
  temporada (`Liga Profesional Clausura` · `2026`). El ETL normaliza todos los formatos que usó FotMob con los años,
  playoffs incluidos (`Apertura - Quarter-finals` → `Liga Profesional Apertura Playoff`, ronda `1/4`), y toma la
  temporada del fixture de la liga, así las temporadas que cruzan dos años (`2016/2017`) no se parten.
- **Métricas comunes como columnas, el resto en JSONB.** Las estadísticas de jugador que también publican otras
  fuentes (pases, duelos, entradas, xG…) tienen su columna; lo propio de FotMob va en una columna `fotmob` JSONB.
- **Lectura defensiva.** Los payloads cambian según la importancia del partido y con el tiempo (nombres como texto u
  objeto, dos formatos de alineación, eventos con ID 0 desde 2026). El ETL lee las estructuras anidadas de forma
  segura y les da un ID sintético estable a los eventos que llegan sin uno.

## Estructura del repositorio

```
├── sources/                 Una carpeta por proveedor: scrapers, ETL y su manual
│   ├── fotmob/              Scraper de ligas y partidos, actualizador, páginas de jugador y equipo, ETL
│   ├── kaggle/              Carga del CSV histórico
│   ├── footballDataUk/      Cuotas de apuestas
│   └── lanusStats/pruebas/  Primeras pruebas con LanusStats (365Scores, FBref, Sofascore, Transfermarkt)
├── configs/                 IDs y temporadas de las ligas de FotMob, equivalencias de IDs de equipos
├── scripts-sql/
│   ├── creacion_inicial.sql          Schema inicial (DDL)
│   ├── auditoria_partidos_por_anio.sql   Auditoría de un año: partidos por torneo, fecha y equipo
│   └── chequeos_base.sql             Chequeos después de una carga: cobertura, duplicados, actualización, tamaño, permisos
├── validaciones/            Chequeos en Python de los datos contra resultados conocidos (campeones por temporada)
└── data/                    Archivos crudos (CSV, JSON). Los JSON descargados quedan en local y no se versionan.
```

## Primeros pasos

Requiere Python 3.13 (`nodriver` todavía no funciona con 3.14) y Chrome.

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env      # ARGSTATS_DB_URL = connection string de PostgreSQL (local o Supabase)
```

Creá una base vacía y armá el schema:

```bash
psql -U tu_usuario -d tu_base -f scripts-sql/creacion_inicial.sql
```

Después seguí el manual de cada fuente. Para FotMob, en resumen:

```bash
python sources/fotmob/fotmob_scraper.py            # ligas y partidos de configs/config.py, se puede retomar
python sources/fotmob/fotmob_updater.py 112 2026   # solo lo que falta de una liga y temporada
python sources/fotmob/inyect_fotmob.py             # carga todas las ligas y partidos guardados
python sources/fotmob/fotmob_perfiles.py           # páginas de jugador y equipo de los partidos bajados
python sources/fotmob/inyect_perfiles.py           # las carga
```

## Revisar los datos

- `scripts-sql/auditoria_partidos_por_anio.sql`: un año a la vez (partidos por torneo, fecha y equipo, estados,
  cobertura del detalle, posibles duplicados).
- `scripts-sql/chequeos_base.sql`: después de una carga. Cobertura del detalle por edición, cobertura histórica por
  fuente, si la temporada está al día, duplicados (partidos, estadios, transferencias), tablas de posiciones, contexto
  y perfiles cargados, tamaño de la base y permisos de lectura pública.
- `validaciones/`: la tabla calculada de cada edición contra la lista de campeones desde 1931, y los punteros y
  ganadores de las finales de los torneos modernos.

La extracción de FotMob se inspiró en [LanusStats](https://github.com/federicorabanos/LanusStats), la librería de
Federico Rábanos para obtener datos de fútbol de FotMob, Sofascore, FBref, Transfermarkt y otras fuentes.

> Los datos pertenecen a sus fuentes. Es un proyecto sin fines de lucro.
