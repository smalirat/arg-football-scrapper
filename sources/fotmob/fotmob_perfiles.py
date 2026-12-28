"""
Baja las páginas de jugador (playerData) y de equipo (teams) de FotMob para
todos los que aparecen en los partidos ya descargados en data/fotmob/matches.
No necesita la base: los IDs salen de los JSON de partidos.

Las páginas bajadas hace menos de 30 días no se vuelven a pedir, así que se
puede cortar y retomar.

    python sources/fotmob/fotmob_perfiles.py                 # equipos y jugadores
    python sources/fotmob/fotmob_perfiles.py --tipo team
    python sources/fotmob/fotmob_perfiles.py --tipo player --ids 1234,5678
"""
import argparse
import asyncio
import json
import random
import time
from pathlib import Path

import nodriver as uc

CHROME_PROFILE_PATH = "./chrome_profile"
BASE_PATH = Path(__file__).resolve().parents[2] / "data" / "fotmob"
URLS = {
    "player": "https://www.fotmob.com/api/data/playerData?id={id}",
    "team": "https://www.fotmob.com/api/data/teams?id={id}",
}
CARPETAS = {"player": "players", "team": "teams"}
DIAS_VIGENCIA = 30


async def obtener_json_seguro(page):
    """Igual que en fotmob_scraper.py: si FotMob pide verificación, espera a que se resuelva a mano."""
    await asyncio.sleep(1)
    while True:
        try:
            data = json.loads(await page.evaluate("document.body.innerText"))
            if isinstance(data, dict) and (data.get("code") == "TURNSTILE_REQUIRED" or "Verification" in str(data)):
                print("\nBLOQUEO: Turnstile detectado.")
                input("Acción: resolvé el captcha en Chrome y presioná ENTER acá...")
                return "REINTENTAR"
            return data
        except Exception:
            print("\nCONTENIDO NO VÁLIDO (bloqueo silencioso).")
            input("Acción: interactuá con el navegador y presioná ENTER acá...")


def ids_de_partidos(carpeta_matches):
    """IDs de equipos y jugadores (alineaciones, stats y bajas) de los partidos descargados."""
    equipos, jugadores = set(), set()
    for archivo in Path(carpeta_matches).glob("match_*.json"):
        with open(archivo, "r", encoding="utf-8") as f:
            data = json.load(f)
        content = data.get("content") or {}
        for t in (data.get("header") or {}).get("teams") or []:
            if t.get("id"):
                equipos.add(int(t["id"]))
        jugadores.update(int(j) for j in (content.get("playerStats") or {}) if str(j).isdigit())
        lineup = content.get("lineup") or {}
        for clave in ("homeTeam", "awayTeam"):
            team = lineup.get(clave) or {}
            for p in [*(team.get("starters") or []), *(team.get("subs") or []), *(team.get("unavailable") or [])]:
                if p.get("id"):
                    jugadores.add(int(p["id"]))
    return {"team": sorted(equipos), "player": sorted(jugadores)}


def es_reciente(path):
    try:
        return (time.time() - path.stat().st_mtime) < DIAS_VIGENCIA * 86400
    except OSError:
        return False


async def descargar(tipo, ids):
    carpeta = BASE_PATH / CARPETAS[tipo]
    carpeta.mkdir(parents=True, exist_ok=True)
    pendientes = [i for i in ids if not es_reciente(carpeta / f"{tipo}_{i}.json")]
    print(f"== {tipo}: {len(ids)} en total, {len(pendientes)} por bajar")
    if not pendientes:
        return

    browser = await uc.start(user_data_dir=CHROME_PROFILE_PATH, no_sandbox=True,
                             browser_args=["--disable-gpu", "--no-first-run"])
    try:
        for n, i in enumerate(pendientes, 1):
            await asyncio.sleep(random.uniform(4, 8))
            page = await browser.get(URLS[tipo].format(id=i))
            data = await obtener_json_seguro(page)
            if data == "REINTENTAR":
                return
            if isinstance(data, dict):
                with open(carpeta / f"{tipo}_{i}.json", "w", encoding="utf-8") as f:
                    json.dump(data, f)
            if n % 50 == 0:
                print(f"   {n} de {len(pendientes)}")
    finally:
        browser.stop()


async def main(tipos, ids):
    todos = ids_de_partidos(BASE_PATH / "matches") if ids is None else None
    for tipo in tipos:
        await descargar(tipo, ids if ids is not None else todos[tipo])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Baja páginas de jugador y de equipo de FotMob.")
    parser.add_argument("--tipo", choices=["team", "player"], help="Por defecto, los dos (primero equipos)")
    parser.add_argument("--ids", help="IDs separados por coma (por defecto, todos los de los partidos descargados)")
    args = parser.parse_args()
    ids = [int(i) for i in args.ids.split(",")] if args.ids else None
    uc.loop().run_until_complete(main([args.tipo] if args.tipo else ["team", "player"], ids))
