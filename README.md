# ArgStats · Arg Football Scrapper

**English** · [Español](docs/README.es.md)

The central repository of **ArgStats**, an open-source project that builds a unified database of Argentine football:
Liga Profesional, Primera Nacional, Primera B Metropolitana, Federal A, Copa Argentina and top-flight history since
1931.

Instead of depending on a single API, it works as an aggregator: it collects, cross-checks and cleans data from
several providers (FotMob, Kaggle, Football-Data.co.uk) and loads it into a single, source-agnostic PostgreSQL schema.

---

## The ArgStats ecosystem

| Repository | Role |
|---|---|
| **arg-football-scrapper** (this one) | Scrapers and ETL per source, historical loads and database checks. |
| [argstats-n8n](https://github.com/smalirat/argstats-n8n) | Weekly pipeline orchestrated by n8n that keeps every competition up to date. |
| [arg-stats](https://github.com/smalirat/arg-stats) | The statistics website and its API. **Live demo:** [arg-stats.duckdns.org](https://arg-stats.duckdns.org) |

```
   FotMob · Kaggle · Football-Data.co.uk · (+)
                 │
                 ▼
 arg-football-scrapper ──┐  (historical loads)
                         ├──► PostgreSQL ◄── arg-stats (Express API + Astro)
 argstats-n8n ───────────┘  (weekly updates)
```

## Architecture

The system is organised by source, so a new provider can be added without touching the others:

1. **Scraping.** Python extractors adapted to each source. FotMob is reached through an automated Chrome
   (`nodriver`) with a persistent profile that keeps the Cloudflare Turnstile clearance between runs. The raw JSON is
   saved to disk first, so loading can be repeated without asking the source again.
2. **Source-specific transformation.** Each source has its own normalisation module to handle its quirks: different
   IDs and names for the same team, competitions renamed over the years, stages and playoff rounds in several formats.
3. **Centralised load.** Idempotent writes (`INSERT … ON CONFLICT`) into the shared schema, so several sources can be
   merged and loads re-run without duplicates.

## What each source provides

| Source | Data | Module |
|---|---|---|
| **FotMob** | Fixtures, standings, results, lineups, events, shots with xG, momentum, ~70 per-player match stats, team stats, referee, stadium, coaches, injuries and suspensions; player and team pages (career, market values, trophies, squads). | [sources/fotmob](sources/fotmob/README.md) |
| **Kaggle** | Top-flight results since 1931 (CSV), for the historical archive. | [sources/kaggle](sources/kaggle/README.md) |
| **Football-Data.co.uk** | Historical betting odds (average and Pinnacle) for top-flight matches already in the database. | [sources/footballDataUk](sources/footballDataUk/README.md) |

FotMob doesn't publish the same detail for every division: in Primera Nacional it has lineups and events, but no
player stats or shots; in Primera B Metro and Federal A, neither lineups nor player stats.

## Technical decisions

- **One ID per entity.** The key of a match is its FotMob ID. Historical matches with no universal ID use a reserved
  range (`9000000000 + n`), and the historical datasets' team IDs are translated to FotMob's before writing
  (`configs/equipos_kaggle.py`), so a club's whole history lives in a single row.
- **Editions instead of free-text tournaments.** A match belongs to an edition: competition/stage plus season
  (`Liga Profesional Clausura` · `2026`). The ETL normalises every format FotMob has used over the years, playoffs
  included (`Apertura - Quarter-finals` → `Liga Profesional Apertura Playoff`, round `1/4`), and takes the season from
  the league fixture, so seasons that span two years (`2016/2017`) don't get split.
- **Common metrics as columns, the rest as JSONB.** Player stats that other sources also publish (passes, duels,
  tackles, xG…) get their own column; what is specific to FotMob goes into a `fotmob` JSONB column.
- **Defensive parsing.** Payloads change with the match's importance and over time (string or object names, two lineup
  formats, events with ID 0 since 2026). The ETL reads nested structures safely and gives a stable synthetic ID to the
  events that arrive without one.

## Repository structure

```
├── sources/                 One folder per provider: scrapers, ETL and their manual
│   ├── fotmob/              Match/league scraper, updater, player and team pages, ETL
│   ├── kaggle/              Historical CSV load
│   ├── footballDataUk/      Betting odds
│   └── lanusStats/pruebas/  Early experiments with LanusStats (365Scores, FBref, Sofascore, Transfermarkt)
├── configs/                 FotMob league IDs and seasons, team ID mappings
├── scripts-sql/
│   ├── creacion_inicial.sql          Initial schema (DDL)
│   ├── auditoria_partidos_por_anio.sql   Audit of a whole year: matches per tournament, round and team
│   └── chequeos_base.sql             Checks after a load: coverage, duplicates, freshness, size, permissions
├── validaciones/            Python checks of the data against known results (champions by season)
└── data/                    Raw files (CSV, JSON). The downloaded JSON stays local and is not versioned.
```

## Getting started

Requires Python 3.13 (`nodriver` doesn't work with 3.14 yet) and Chrome.

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env      # ARGSTATS_DB_URL = PostgreSQL connection string (local or Supabase)
```

Create an empty database and build the schema:

```bash
psql -U your_user -d your_db -f scripts-sql/creacion_inicial.sql
```

Then follow each source's manual. For FotMob, in short:

```bash
python sources/fotmob/fotmob_scraper.py            # leagues and matches in configs/config.py, resumable
python sources/fotmob/fotmob_updater.py 112 2026   # only what's missing from one league and season
python sources/fotmob/inyect_fotmob.py             # load every saved league and match
python sources/fotmob/fotmob_perfiles.py           # player and team pages of the downloaded matches
python sources/fotmob/inyect_perfiles.py           # load them
```

## Checking the data

- `scripts-sql/auditoria_partidos_por_anio.sql`: one year at a time (matches per tournament, round and team, statuses,
  detail coverage, possible duplicates).
- `scripts-sql/chequeos_base.sql`: after a load. Detail coverage per edition, historical coverage per source, whether
  the season is up to date, duplicates (matches, stadiums, transfers), standings, loaded context and profiles,
  database size and public read permissions.
- `validaciones/`: the computed table of each edition against the list of champions since 1931, and the leaders and
  final winners of the modern tournaments.

The FotMob extraction was inspired by [LanusStats](https://github.com/federicorabanos/LanusStats), Federico Rábanos'
library for football data from FotMob, Sofascore, FBref, Transfermarkt and other sources.

> The data belongs to its sources. This is a non-commercial project.
