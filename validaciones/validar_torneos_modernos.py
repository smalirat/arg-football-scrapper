"""
Torneos de Primera desde 2012/13: puntero de la tabla calculada y ganador de la
final (si la hubo) de cada edición, para chequear los campeones de la era con
playoffs y copas.

    python validaciones/validar_torneos_modernos.py
"""
import os
from collections import defaultdict

import psycopg2

# Connection string en la variable de entorno ARGSTATS_DB_URL (ver .env.example)
con = psycopg2.connect(os.environ["ARGSTATS_DB_URL"])
cur = con.cursor()
cur.execute("SELECT equipo_id, nombre_fuente FROM equipos")
nombres = dict(cur.fetchall())

cur.execute("""SELECT edicion_id, nombre_torneo, temporada FROM ediciones
WHERE (nombre_torneo LIKE 'Liga Profesional%%' OR nombre_torneo LIKE 'Copa de la Liga%%') AND temporada >= '2012'
ORDER BY temporada, nombre_torneo""")
for e_id, n, t in cur.fetchall():
    cur.execute("""SELECT equipo_local_id, equipo_visitante_id, goles_local, goles_visitante, penales_local, penales_visitante, ronda, estado
                   FROM partidos WHERE edicion_id=%s AND goles_local IS NOT NULL""", (e_id,))
    filas = cur.fetchall()
    if not filas:
        continue
    pts = defaultdict(int)
    finales = []
    for l, v, gl, gv, pl, pv, ronda, estado in filas:
        if gl > gv: pts[l] += 3
        elif gl < gv: pts[v] += 3
        else: pts[l] += 1; pts[v] += 1
        if str(ronda).lower() in ("final", "superfinal") or "final" == str(ronda).lower():
            a, b = (gl, gv) if gl != gv or pl is None else (pl, pv)
            finales.append(f"final {nombres.get(l)} {gl}-{gv} {nombres.get(v)}" + (f" ({pl}-{pv} pen)" if pl is not None else "") + f" -> {nombres.get(l if a > b else v)}")
    lider = max(pts.items(), key=lambda kv: kv[1])
    rondas = sorted({str(f[6]) for f in filas}, key=lambda r: (not r.isdigit(), int(r) if r.isdigit() else 0, r))
    print(f"{e_id} {n} {t}: {len(filas)} pj, puntero {nombres.get(lider[0])} {lider[1]} pts | rondas no numéricas: {[r for r in rondas if not r.isdigit()][:6]}")
    for f in finales:
        print("     ", f)
