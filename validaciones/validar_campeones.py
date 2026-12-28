"""
Compara la lista de campeones de Primera (1931-2012) con el puntero de la tabla
que se calcula con los partidos de cada edición. Sirve para detectar ediciones
incompletas, partidos cargados en la edición equivocada o equipos duplicados.

No todo "DISTINTO" es un error: hasta 1995 la victoria valía 2 puntos (acá se
calcula con 3) y algunos torneos se definieron con desempates o finales.

    python validaciones/validar_campeones.py
"""
import os
from collections import defaultdict

import psycopg2

# Connection string en la variable de entorno ARGSTATS_DB_URL (ver .env.example)
con = psycopg2.connect(os.environ["ARGSTATS_DB_URL"])
cur = con.cursor()

B, R, IND, SL, EST, VEL, RAC, NOB, RC, HUR, ARG, LAN, FER, PLA, BAN, CHA, COL, QUI, ARS = (
    10077, 10076, 10078, 10083, 10094, 10079, 10080, 10201, 10084, 10081, 10086, 10082, 161733, 10089, 10087, 10093, 25, 10226, 10098)

# (torneo para mostrar, temporada, (nombre_torneo, temporada) de la edición, campeón)
C = []
anuales = {1931: B, 1932: R, 1933: SL, 1934: B, 1935: B, 1937: R, 1938: IND, 1939: IND, 1940: B, 1941: R, 1942: R,
           1943: B, 1944: B, 1945: R, 1946: SL, 1947: R, 1948: IND, 1949: RAC, 1950: RAC, 1951: RAC, 1952: R, 1953: R,
           1954: B, 1955: R, 1956: R, 1957: R, 1958: RAC, 1959: SL, 1960: IND, 1961: RAC, 1962: B, 1963: IND, 1964: B,
           1965: B, 1966: RAC}
for y, c in anuales.items():
    C.append(("Campeonato", str(y), ("Campeonato", str(y)), c))
C.append(("Copa de Honor", "1936", ("Copa de Honor", "1936"), SL))
C.append(("Copa Campeonato", "1936", ("Campeonato", "1936"), R))
metro = {1967: EST, 1968: SL, 1969: CHA, 1970: IND, 1971: IND, 1972: SL, 1973: HUR, 1974: NOB, 1975: R, 1976: B,
         1977: R, 1978: QUI, 1979: R, 1980: R, 1981: B, 1982: EST, 1983: IND, 1984: ARG}
nacional = {1967: IND, 1968: VEL, 1969: B, 1970: B, 1971: RC, 1972: SL, 1973: RC, 1974: SL, 1975: R, 1976: B,
            1977: IND, 1978: IND, 1979: R, 1980: RC, 1981: R, 1982: FER, 1983: EST, 1984: FER, 1985: ARG}
for y, c in metro.items():
    C.append(("Metropolitano", str(y), ("Metropolitano", str(y)), c))
for y, c in nacional.items():
    C.append(("Nacional", str(y), ("Nacional" if y <= 1981 else "Torneo Nacional", str(y)), c))
for t, c in {"1985/86": R, "1986/87": RC, "1987/88": NOB, "1988/89": IND, "1989/90": R, "1990/91": NOB}.items():
    C.append(("Campeonato", t, ("Campeonato", t), c))
apertura = {1991: R, 1992: B, 1993: R, 1994: R, 1995: VEL, 1996: R, 1997: R, 1998: B, 1999: R, 2000: B, 2001: RAC,
            2002: IND, 2003: B, 2004: NOB, 2005: B, 2006: EST, 2007: LAN, 2008: B, 2009: BAN, 2010: EST, 2011: B}
clausura = {1991: B, 1992: NOB, 1993: VEL, 1994: IND, 1995: SL, 1996: VEL, 1997: R, 1998: VEL, 1999: B, 2000: R,
            2001: SL, 2002: R, 2003: R, 2004: R, 2005: VEL, 2006: B, 2007: SL, 2008: R, 2009: VEL, 2010: ARG,
            2011: VEL, 2012: ARS}
for y, c in apertura.items():
    C.append(("Apertura", str(y), ("Torneo Apertura", str(y)), c))
for y, c in clausura.items():
    C.append(("Clausura", str(y), ("Torneo Clausura", str(y)), c))

ediciones = {}
cur.execute("SELECT edicion_id, nombre_torneo, temporada FROM ediciones")
for e_id, n, t in cur.fetchall():
    ediciones[(n, t)] = e_id

cur.execute("SELECT equipo_id, nombre_fuente FROM equipos")
nombres = dict(cur.fetchall())


def tabla(e_id):
    cur.execute("SELECT equipo_local_id, equipo_visitante_id, goles_local, goles_visitante FROM partidos WHERE edicion_id=%s AND goles_local IS NOT NULL", (e_id,))
    t = defaultdict(lambda: [0, 0])  # puntos, dif
    n = 0
    for l, v, gl, gv in cur.fetchall():
        n += 1
        t[l][1] += gl - gv
        t[v][1] += gv - gl
        if gl > gv: t[l][0] += 3
        elif gl < gv: t[v][0] += 3
        else:
            t[l][0] += 1; t[v][0] += 1
    orden = sorted(t.items(), key=lambda kv: (-kv[1][0], -kv[1][1]))
    return n, orden


mal = 0
for torneo, temp, clave, campeon in C:
    e_id = ediciones.get(clave)
    if not e_id:
        print(f"SIN EDICIÓN  {torneo} {temp} {clave}")
        mal += 1
        continue
    n, orden = tabla(e_id)
    lider = orden[0][0] if orden else None
    pos = next((i + 1 for i, (eq, _) in enumerate(orden) if eq == campeon), None)
    if lider != campeon:
        mal += 1
        print(f"DISTINTO     {torneo} {temp}: campeón {nombres.get(campeon)} (pos {pos}), puntero calculado {nombres.get(lider)} {orden[0][1] if orden else ''} | {n} partidos")
print(f"\n{len(C)} entradas, {mal} para revisar")

# Superposición Kaggle / FotMob: la misma temporada cargada desde las dos fuentes
for a, b in [(("Liga Profesional", "2010/2011"), ("Torneo Apertura", "2010")), (("Liga Profesional", "2010/2011"), ("Torneo Clausura", "2011"))]:
    if a in ediciones and b in ediciones:
        cur.execute("""SELECT count(*) FROM partidos x JOIN partidos y ON x.equipo_local_id=y.equipo_local_id AND x.equipo_visitante_id=y.equipo_visitante_id
                       AND x.goles_local=y.goles_local AND x.goles_visitante=y.goles_visitante WHERE x.edicion_id=%s AND y.edicion_id=%s""", (ediciones[a], ediciones[b]))
        print("misma fila (cruce y resultado)", a, b, cur.fetchone()[0])
cur.execute("SELECT count(*), min(partido_id), max(partido_id) FROM partidos WHERE edicion_id=%s", (ediciones.get(("Liga Profesional", "2010/2011")),))
print("Liga Profesional 2010/2011:", cur.fetchone())
