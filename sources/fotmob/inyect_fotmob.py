import html
import json
import os
import re
from pathlib import Path
from sqlalchemy import create_engine, text

# Connection string en la variable de entorno ARGSTATS_DB_URL (ver .env.example)
DB_URL = os.getenv("ARGSTATS_DB_URL", "postgresql://usuario:contraseña@localhost:5432/nombre_db")
engine = create_engine(DB_URL)



def upsert_equipo(conn, equipo_id, nombre, nombre_corto=None):
    if not nombre_corto:
        nombre_corto = nombre
    conn.execute(text("""
        INSERT INTO equipos (equipo_id, nombre_fuente, nombre_corto)
        VALUES (:id, :nombre, :corto)
        ON CONFLICT (equipo_id) DO UPDATE SET
            nombre_fuente = EXCLUDED.nombre_fuente,
            nombre_corto = EXCLUDED.nombre_corto
    """), {"id": equipo_id, "nombre": nombre, "corto": nombre_corto})

def upsert_jugador(conn, jugador_id, nombre):
    conn.execute(text("""
        INSERT INTO jugadores (jugador_id, nombre_completo) VALUES (:jid, :nom)
        ON CONFLICT (jugador_id) DO UPDATE SET nombre_completo = EXCLUDED.nombre_completo
    """), {"jid": jugador_id, "nom": nombre})

def upsert_edicion(conn, torneo, temporada):
    res = conn.execute(text("""
        INSERT INTO ediciones (nombre_torneo, temporada)
        VALUES (:torneo, :temp)
        ON CONFLICT (nombre_torneo, temporada) DO UPDATE 
        SET nombre_torneo = EXCLUDED.nombre_torneo
        RETURNING edicion_id
    """), {"torneo": torneo, "temp": temporada})
    return res.scalar()

def entero(valor):
    try: return int(valor)
    except (TypeError, ValueError): return None

def upsert_perfil(conn, p):
    """Datos del jugador que vienen en la alineación; lo que no viene no pisa lo que ya estaba."""
    conn.execute(text("""
        INSERT INTO jugadores (jugador_id, nombre_completo, nombre, apellido, pais, pais_codigo,
                               posicion_habitual_id, opta_id, seleccion_id)
        VALUES (:jid, :nom, :n, :a, :pais, :cod, :pos, :opta, :sel)
        ON CONFLICT (jugador_id) DO UPDATE SET
            nombre_completo = EXCLUDED.nombre_completo,
            nombre = COALESCE(EXCLUDED.nombre, jugadores.nombre),
            apellido = COALESCE(EXCLUDED.apellido, jugadores.apellido),
            pais = COALESCE(EXCLUDED.pais, jugadores.pais),
            pais_codigo = COALESCE(EXCLUDED.pais_codigo, jugadores.pais_codigo),
            posicion_habitual_id = COALESCE(EXCLUDED.posicion_habitual_id, jugadores.posicion_habitual_id),
            opta_id = COALESCE(EXCLUDED.opta_id, jugadores.opta_id),
            seleccion_id = COALESCE(EXCLUDED.seleccion_id, jugadores.seleccion_id)
    """), {"jid": p['id'], "nom": extraer_nombre(p.get('name')), "n": p.get('firstName') or None,
           "a": p.get('lastName') or None, "pais": p.get('countryName') or None, "cod": p.get('countryCode') or None,
           # 0 arquero, 1 defensor, 2 mediocampista, 3 delantero
           "pos": p.get('usualPlayingPositionId'), "opta": str(p['optaId']) if p.get('optaId') else None,
           "sel": p.get('nationalTeamId') or None})

def upsert_arbitro(conn, info):
    """Árbitro del infoBox (FotMob no le da ID: se identifica por nombre)."""
    arb = info.get('Referee') or {}
    if not arb.get('text'): return None
    return conn.execute(text("""
        INSERT INTO arbitros (nombre_completo, pais, pais_codigo) VALUES (:nom, :pais, :cod)
        ON CONFLICT (nombre_completo) DO UPDATE SET
            pais = COALESCE(EXCLUDED.pais, arbitros.pais), pais_codigo = COALESCE(EXCLUDED.pais_codigo, arbitros.pais_codigo)
        RETURNING arbitro_id
    """), {"nom": arb['text'], "pais": arb.get('country') or None, "cod": arb.get('countryCode') or None}).scalar()

def upsert_estadio(conn, info):
    """Estadio del infoBox (sin ID en FotMob: se identifica por nombre y ciudad)."""
    est = info.get('Stadium') or {}
    if not est.get('name'): return None
    # "Ciudad, Provincia": FotMob a veces corta el texto, pero la ciudad (antes de la coma) llega entera
    ciudad, _, provincia = str(est.get('city') or '').partition(',')
    return conn.execute(text("""
        INSERT INTO estadios (nombre, ciudad, provincia, pais, capacidad, latitud, longitud, superficie)
        VALUES (:nom, :ciudad, :prov, :pais, :cap, :lat, :lon, :sup)
        ON CONFLICT (nombre, ciudad) DO UPDATE SET
            provincia = CASE WHEN length(EXCLUDED.provincia) > coalesce(length(estadios.provincia), 0)
                             THEN EXCLUDED.provincia ELSE estadios.provincia END,
            pais = COALESCE(EXCLUDED.pais, estadios.pais), capacidad = COALESCE(EXCLUDED.capacidad, estadios.capacidad),
            latitud = COALESCE(EXCLUDED.latitud, estadios.latitud), longitud = COALESCE(EXCLUDED.longitud, estadios.longitud),
            superficie = COALESCE(EXCLUDED.superficie, estadios.superficie)
        RETURNING estadio_id
    """), {"nom": est['name'], "ciudad": ciudad.strip() or None, "prov": provincia.strip() or None, "pais": est.get('country') or None,
           "cap": entero(est.get('capacity')), "lat": est.get('lat'), "lon": est.get('long'),
           "sup": est.get('surface') or None}).scalar()

# --- Estadísticas de jugador ------------------------------------------------
# Columnas de stats_jugador_partido que salen de playerStats: (columna, clave
# de FotMob, "value" o "total" en las fracciones). Son las métricas que también
# publican otras fuentes; lo propio de FotMob va a la columna `fotmob`.
COLUMNAS_STATS = [
    ('tiros_al_arco', 'ShotsOnTarget', 'value'),
    ('tiros_bloqueados', 'blocked_shots', 'value'),
    ('tiros_al_palo', 'shots_woodwork', 'value'),
    ('xgot', 'expected_goals_on_target_variant', 'value'),
    ('npxg', 'expected_goals_non_penalty', 'value'),
    ('grandes_ocasiones_falladas', 'big_chance_missed_title', 'value'),
    ('pases_precisos', 'accurate_passes', 'value'),
    ('pases_intentados', 'accurate_passes', 'total'),
    ('pases_ultimo_tercio', 'passes_into_final_third', 'value'),
    ('pases_largos_precisos', 'long_balls_accurate', 'value'),
    ('pases_largos_intentados', 'long_balls_accurate', 'total'),
    ('centros_precisos', 'accurate_crosses', 'value'),
    ('centros_intentados', 'accurate_crosses', 'total'),
    ('ocasiones_creadas', 'chances_created', 'value'),
    ('grandes_ocasiones_creadas', 'big_chance_created_team_title', 'value'),
    ('toques', 'touches', 'value'),
    ('toques_area_rival', 'touches_opp_box', 'value'),
    ('regates_exitosos', 'dribbles_succeeded', 'value'),
    ('regates_intentados', 'dribbles_succeeded', 'total'),
    ('perdidas', 'dispossessed', 'value'),
    ('offsides', 'Offsides', 'value'),
    ('entradas', 'matchstats.headers.tackles', 'value'),
    ('intercepciones', 'interceptions', 'value'),
    ('despejes', 'clearances', 'value'),
    ('bloqueos', 'shot_blocks', 'value'),
    ('recuperaciones', 'recoveries', 'value'),
    ('regateado', 'dribbled_past', 'value'),
    ('duelos_ganados', 'duel_won', 'value'),
    ('duelos_perdidos', 'duel_lost', 'value'),
    ('duelos_terrestres_ganados', 'ground_duels_won', 'value'),
    ('duelos_terrestres_intentados', 'ground_duels_won', 'total'),
    ('duelos_aereos_ganados', 'aerials_won', 'value'),
    ('duelos_aereos_intentados', 'aerials_won', 'total'),
    ('faltas_cometidas', 'fouls', 'value'),
    ('faltas_recibidas', 'was_fouled', 'value'),
    ('penales_ganados', 'penalties_won', 'value'),
    ('penales_cometidos', 'conceded_penalties', 'value'),
    ('penales_errados', 'missed_penalty', 'value'),
    ('errores_gol', 'errors_led_to_goal', 'value'),
    ('goles_en_contra', 'owngoal', 'value'),
]
# Solo de arqueros: en el resto quedan en NULL (no aplica)
COLUMNAS_ARQUERO = [
    ('atajadas', 'saves', 'value'),
    ('goles_recibidos', 'goals_conceded', 'value'),
    ('xgot_recibido', 'expected_goals_on_target_faced', 'value'),
    ('penales_atajados', 'saved_penalties', 'value'),
]
# Claves con columna propia o que se calculan con otras: no se repiten en `fotmob`
CLAVES_CON_COLUMNA = {
    'minutes_played', 'rating_title', 'goals', 'assists', 'expected_goals', 'expected_assists',
    'total_shots', 'ShotsOffTarget',
    *(k for _, k, _ in COLUMNAS_STATS), *(k for _, k, _ in COLUMNAS_ARQUERO),
}
CLAVES_DERIVADAS = {'xg_and_xa', 'shot_accuracy', 'goals_prevented', None}


def stats_por_clave(player_data):
    """Todas las estadísticas de un jugador por su clave de FotMob (la primera vez que aparece)."""
    stats = {}
    for grupo in player_data.get('stats', []) or []:
        for stat_info in (grupo.get('stats') or {}).values() if isinstance(grupo, dict) else []:
            if isinstance(stat_info, dict):
                stats.setdefault(stat_info.get('key'), stat_info.get('stat') or {})
    return stats


def valor_stat(stats, clave, campo='value', faltante=0):
    """FotMob no manda la estadística cuando vale 0: si el jugador tiene estadísticas, lo que falta es 0."""
    stat = stats.get(clave)
    if stat is None:
        return faltante
    valor = stat.get(campo)
    return valor if valor is not None else faltante


def stats_fotmob(player_data, stats):
    """JSON con lo propio de FotMob: lo que no tiene columna ni se calcula con otras."""
    propias = {}
    for clave, stat in stats.items():
        if clave in CLAVES_CON_COLUMNA or clave in CLAVES_DERIVADAS or 'value' not in stat:
            continue
        propias[clave] = [stat['value'], stat['total']] if 'total' in stat else stat['value']
    if player_data.get('isPotm'):
        propias['jugador_del_partido'] = True
    return json.dumps(propias) if propias else None


def tarjetas_por_jugador(eventos):
    """(amarilla, roja) por jugador según los eventos (la doble amarilla cuenta en las dos). None si no hay eventos."""
    if not eventos:
        return None
    tarjetas = {}
    for ev in eventos:
        if ev.get('type') != 'Card':
            continue
        j_id = (ev.get('player') or {}).get('id') or ev.get('playerId')
        if not j_id:
            continue
        amarilla, roja = tarjetas.get(int(j_id), (False, False))
        carta = ev.get('card')
        tarjetas[int(j_id)] = (amarilla or carta in ('Yellow', 'YellowRed'), roja or carta in ('Red', 'YellowRed'))
    return tarjetas


COLUMNAS_INSERT_STATS = [
    'minutos_jugados', 'rating', 'goles', 'asistencias', 'xg', 'xa', 'tarjeta_amarilla', 'tarjeta_roja', 'tiros',
    *(c for c, _, _ in COLUMNAS_STATS), *(c for c, _, _ in COLUMNAS_ARQUERO), 'fotmob',
]
SQL_STATS = text(f"""
    INSERT INTO stats_jugador_partido (partido_id, jugador_id, equipo_id, {', '.join(COLUMNAS_INSERT_STATS)})
    VALUES (:partido_id, :jugador_id, :equipo_id, {', '.join(':' + c for c in COLUMNAS_INSERT_STATS)})
    ON CONFLICT (partido_id, jugador_id) DO UPDATE SET
        {', '.join(f'{c} = EXCLUDED.{c}' for c in COLUMNAS_INSERT_STATS)}
""")


def fila_stats(partido_id, jugador_id, p_data, tarjetas):
    stats = stats_por_clave(p_data)
    arquero = bool(p_data.get('isGoalkeeper'))
    # Total de tiros: a veces no viene total_shots, pero siempre es al arco + afuera + bloqueados
    tiros = valor_stat(stats, 'total_shots', faltante=None)
    if tiros is None:
        tiros = sum(valor_stat(stats, k) for k in ('ShotsOnTarget', 'ShotsOffTarget', 'blocked_shots'))
    amarilla, roja = (None, None) if tarjetas is None else tarjetas.get(jugador_id, (False, False))
    fila = {
        'partido_id': partido_id, 'jugador_id': jugador_id, 'equipo_id': p_data.get('teamId'),
        'minutos_jugados': valor_stat(stats, 'minutes_played'),
        'rating': valor_stat(stats, 'rating_title', faltante=None),
        'goles': valor_stat(stats, 'goals'),
        'asistencias': valor_stat(stats, 'assists'),
        'xg': valor_stat(stats, 'expected_goals', faltante=0.0),
        'xa': valor_stat(stats, 'expected_assists', faltante=0.0),
        'tarjeta_amarilla': amarilla, 'tarjeta_roja': roja, 'tiros': tiros,
        'fotmob': stats_fotmob(p_data, stats),
    }
    fila.update({c: valor_stat(stats, k, campo) for c, k, campo in COLUMNAS_STATS})
    fila.update({c: valor_stat(stats, k, campo) if arquero else None for c, k, campo in COLUMNAS_ARQUERO})
    return fila

def extraer_nombre(obj_name):
    """Maneja inconsistencias: a veces es string, a veces diccionario"""
    if isinstance(obj_name, dict):
        return obj_name.get('fullName', 'Desconocido')
    return str(obj_name) if obj_name else 'Desconocido'


# --- Nombres de edición ---------------------------------------------------
# La base usa edición = competición/etapa + temporada, con el nombre sin año
# (ej. "Liga Profesional Clausura" · "2026"). FotMob cambió de formato con el
# tiempo, así que se normaliza al formato de la base.

ALIAS_LIGA = {
    "Primera B Nacional": "Primera Nacional",
    # Nombres viejos de FotMob: quedan con el prefijo que agrupa a cada competición en la web
    "Primera Apertura": "Liga Profesional Apertura",
    "Primera Clausura": "Liga Profesional Clausura",
    "Primera Torneo Inicial": "Liga Profesional Inicial",
    "Primera Torneo Final": "Liga Profesional Final",
    "Torneo De Transicion": "Primera Nacional",
    "Torneo De Transicion Promotion Group": "Primera Nacional Promotion Group",
    "Fase Primer Ascenso Zona A": "Primera Nacional Fase Primer Ascenso Zona A",
    "Fase Primer Ascenso Zona B": "Primera Nacional Fase Primer Ascenso Zona B",
    "Fase Segundo Ascenso Zona A": "Primera Nacional Fase Segundo Ascenso Zona A",
    "Fase Segundo Ascenso Zona B": "Primera Nacional Fase Segundo Ascenso Zona B",
}

def temporada_de(season):
    """Temporada de FotMob sin la etapa: '2013/2014 - Inicial' -> '2013/2014'."""
    return str(season).split(' - ')[0].strip() if season else None

def temporadas_por_partido(carpeta_leagues):
    """
    {partido_id: temporada} según los archivos de liga. El matchDetails no dice
    la temporada, y en las que cruzan dos años (2013/2014) el año de la fecha
    partiría la misma edición en dos.
    """
    temporadas = {}
    for archivo in Path(carpeta_leagues).glob('*.json'):
        with open(archivo, 'r', encoding='utf-8') as f:
            data = json.load(f)
        temporada = temporada_de((data.get('details') or {}).get('selectedSeason'))
        partidos = (data.get('fixtures') or {}).get('allMatches') or data.get('leagueOverviewMatches') or []
        for m in partidos:
            if temporada and m.get('id'):
                temporadas[int(m['id'])] = temporada
    return temporadas

def ronda_playoff(texto):
    """'8th Finals' -> '1/8', 'Quarter-finals' -> '1/4', 'Semi-finals' -> '1/2', 'Final' -> 'final'"""
    texto = texto.strip().lower()
    m = re.fullmatch(r"(\d+)(st|nd|rd|th) finals", texto)
    if m:
        return f"1/{m.group(1)}"
    return {"quarter-finals": "1/4", "semi-finals": "1/2", "final": "final"}.get(texto)

def normalizar_ronda(ronda):
    """'Clausura - Round 13' -> ('Clausura', '13', False); 'Apertura - 8th Finals' -> ('Apertura', '1/8', True)"""
    ronda = str(ronda) if ronda is not None else 'N/A'
    m = re.fullmatch(r"\s*(.+?)\s+-\s+(.+?)\s*", ronda)
    if not m:
        # Sin etapa (copas): las rondas eliminatorias en el mismo formato ('16th Finals' -> '1/16')
        return None, ronda_playoff(ronda) or ronda, False
    etapa, resto = m.group(1), m.group(2)
    numero = re.fullmatch(r"Round\s+(\d+)", resto)
    if numero:
        return etapa, numero.group(1), False
    playoff = ronda_playoff(resto)
    if playoff:
        return etapa, playoff, True
    return etapa, resto, False

def normalizar_torneo(nombre, etapa, es_playoff=False):
    """'Liga Profesional Argentina' + 'Clausura' -> 'Liga Profesional Clausura' (+ ' Playoff' si corresponde)"""
    if etapa and etapa.lower() not in nombre.lower():
        nombre = f"{nombre.removesuffix(' Argentina')} {etapa}"
    if es_playoff and 'playoff' not in nombre.lower():
        nombre = f"{nombre} Playoff"
    return nombre

def edicion_de_tabla(liga, tabla):
    """(edición, zona) de una tabla de posiciones: 'Clausura Group A' -> ('<liga> Clausura', 'Group A')"""
    liga = ALIAS_LIGA.get(liga, liga)
    tabla = re.sub(r"\s+", " ", tabla).strip() if tabla else None
    if not tabla:
        return liga, None
    etapa = re.fullmatch(r"(Apertura|Clausura)\s*(?:-\s*)?(.+)", tabla)
    if etapa:
        return normalizar_torneo(liga, etapa.group(1)), etapa.group(2)
    # Una zona suelta pertenece a la liga; cualquier otro nombre es su propia competición
    if re.fullmatch(r"(Zona|Group|Grupo)\s+\S+", tabla):
        return liga, tabla
    return ALIAS_LIGA.get(tabla, tabla), None




def procesar_ligas(conn, carpeta_leagues):
    archivos = list(Path(carpeta_leagues).glob('*.json'))
    print(f"Procesando {len(archivos)} archivos de ligas...")

    for archivo in archivos:
        with open(archivo, 'r', encoding='utf-8') as f:
            data = json.load(f)
            detalles = data.get('details') or {}
            if not detalles:
                continue
            torneo = html.unescape(detalles.get('name') or 'Desconocido')
            temporada = temporada_de(detalles.get('selectedSeason'))
            tables_data = data.get('table') or []
            if tables_data and isinstance(tables_data, list) and tables_data[0].get('data'):
                t_data = tables_data[0]['data']
                zonas = t_data.get('tables') if 'tables' in t_data else [{'leagueName': None, 'table': t_data.get('table', {})}]
                for zona in zonas:
                    # Cada tabla va a la edición de su etapa, igual que los partidos
                    nombre_edicion, nombre_zona = edicion_de_tabla(torneo, zona.get('leagueName'))
                    edicion_id = upsert_edicion(conn, nombre_edicion, temporada)
                    equipos_zona = (zona.get('table') or {}).get('all', [])
                    for equipo in equipos_zona:
                        eq_id = equipo.get('id')
                        if not eq_id: continue
                        upsert_equipo(conn, eq_id, equipo.get('name', 'Desconocido'), equipo.get('shortName'))
                        score_str = equipo.get('scoresStr', '0-0').split('-')
                        gf = int(score_str[0]) if len(score_str) > 0 and score_str[0].isdigit() else 0
                        gc = int(score_str[1]) if len(score_str) > 1 and score_str[1].isdigit() else 0

                        conn.execute(text("""
                            INSERT INTO posiciones (
                                edicion_id, equipo_id, zona, posicion, partidos_jugados, 
                                victorias, empates, derrotas, goles_favor, goles_contra, diferencia_gol, puntos
                            ) VALUES (
                                :ed_id, :eq_id, :zona, :pos, :pj, :v, :e, :d, :gf, :gc, :dif, :pts
                            ) ON CONFLICT (edicion_id, equipo_id) DO UPDATE SET
                                zona = EXCLUDED.zona, posicion = EXCLUDED.posicion, partidos_jugados = EXCLUDED.partidos_jugados,
                                victorias = EXCLUDED.victorias, empates = EXCLUDED.empates, derrotas = EXCLUDED.derrotas,
                                goles_favor = EXCLUDED.goles_favor, goles_contra = EXCLUDED.goles_contra,
                                diferencia_gol = EXCLUDED.diferencia_gol, puntos = EXCLUDED.puntos
                        """), {
                            "ed_id": edicion_id, "eq_id": eq_id, "zona": nombre_zona, "pos": equipo.get('idx'),
                            "pj": equipo.get('played', 0), "v": equipo.get('wins', 0), "e": equipo.get('draws', 0),
                            "d": equipo.get('losses', 0), "gf": gf, "gc": gc, "dif": equipo.get('goalConDiff', 0),
                            "pts": equipo.get('pts', 0)
                        })

            transfers_obj = data.get('transfers') or {}
            if isinstance(transfers_obj, dict):
                lista_transferencias = transfers_obj.get('data') or []
                for t in lista_transferencias:
                    j_id = t.get('playerId')
                    if not j_id: continue
                    
                    upsert_jugador(conn, j_id, t.get('name', 'Desconocido'))
                    
                    conn.execute(text("""
                        INSERT INTO transferencias (jugador_id, fecha, equipo_origen_id, equipo_destino_id, tipo_transferencia)
                        VALUES (:jid, :fecha, :ori, :dest, :tipo)
                    """), {
                        "jid": j_id,
                        "fecha": t.get('transferDate'),
                        "ori": t.get('fromClubId'),
                        "dest": t.get('toClubId'),
                        "tipo": t.get('transferType', {}).get('text')
                    })




def procesar_partidos(conn, carpeta_matches, temporadas=None):
    temporadas = temporadas or {}
    archivos = list(Path(carpeta_matches).glob('*.json'))
    print(f"Procesando {len(archivos)} archivos de partidos...")

    for archivo in archivos:
        with open(archivo, 'r', encoding='utf-8') as f:
            data = json.load(f)
            gen = data.get('general') or {}
            head = data.get('header') or {}
            status = head.get('status') or {}
            content = data.get('content') or {}
            match_facts = content.get('matchFacts') or {}
            if not gen or not head or 'teams' not in head:
                continue
            partido_id = int(gen['matchId'])
            fecha = gen.get('matchTimeUTCDate')
            # La temporada del fixture; si el partido no está en ningún archivo de liga, el año de la fecha
            año = temporadas.get(partido_id) or (fecha[:4] if fecha else "Desc")
            etapa, ronda, es_playoff = normalizar_ronda(gen.get('matchRound', 'N/A'))
            # Copa Argentina 2024 y 2025 llegan como sub-liga "Cup" (parentLeagueId 9305)
            # y la Supercopa Argentina (liga 9381) con el nombre en inglés, "Super Cup"
            nombre_liga = gen.get('leagueName') or 'Desconocido'
            if nombre_liga == 'Cup' and gen.get('parentLeagueId') == 9305:
                nombre_liga = 'Copa Argentina'
            elif gen.get('leagueId') == 9381:
                nombre_liga = 'Supercopa Argentina'
            nombre_liga = ALIAS_LIGA.get(nombre_liga, nombre_liga)
            torneo = normalizar_torneo(nombre_liga, etapa, es_playoff)
            edicion_id = upsert_edicion(conn, torneo, año)
            loc_id = head['teams'][0]['id']
            vis_id = head['teams'][1]['id']
            upsert_equipo(conn, loc_id, head['teams'][0]['name'])
            upsert_equipo(conn, vis_id, head['teams'][1]['name'])
            goles_loc = head['teams'][0].get('score', 0)
            goles_vis = head['teams'][1].get('score', 0)
            penales_loc, penales_vis = None, None
            if 'penalties' in status.get('reason', {}):
                pens = status['reason']['penalties']
                penales_loc = pens[0] if len(pens) > 0 else None
                penales_vis = pens[1] if len(pens) > 1 else None
            metadata_json = json.dumps(content.get('stats', {}))
            # Árbitro, estadio, figura, ida/vuelta, público y clima
            info = match_facts.get('infoBox') or {}
            llave = info.get('legInfo') or {}
            figura = match_facts.get('playerOfTheMatch') or {}
            if figura.get('id'): upsert_jugador(conn, figura['id'], extraer_nombre(figura.get('name')))
            clima = content.get('weather')
            conn.execute(text("""
                INSERT INTO partidos (
                    partido_id, edicion_id, equipo_local_id, equipo_visitante_id,
                    fecha_utc, ronda, goles_local, goles_visitante, penales_local, penales_visitante, estado, metadata,
                    arbitro_id, estadio_id, jugador_del_partido_id, llave_numero, llave_partido_id, asistencia, clima
                ) VALUES (
                    :p_id, :ed_id, :loc, :vis, :fecha, :ronda, :gl, :gv, :pl, :pv, :est, :meta,
                    :arb, :estadio, :figura, :llave, :llave_pid, :asist, :clima
                ) ON CONFLICT (partido_id) DO UPDATE SET
                    estado = EXCLUDED.estado, goles_local = EXCLUDED.goles_local, goles_visitante = EXCLUDED.goles_visitante,
                    penales_local = EXCLUDED.penales_local, penales_visitante = EXCLUDED.penales_visitante,
                    arbitro_id = COALESCE(EXCLUDED.arbitro_id, partidos.arbitro_id),
                    estadio_id = COALESCE(EXCLUDED.estadio_id, partidos.estadio_id),
                    jugador_del_partido_id = COALESCE(EXCLUDED.jugador_del_partido_id, partidos.jugador_del_partido_id),
                    llave_numero = COALESCE(EXCLUDED.llave_numero, partidos.llave_numero),
                    llave_partido_id = COALESCE(EXCLUDED.llave_partido_id, partidos.llave_partido_id),
                    asistencia = COALESCE(EXCLUDED.asistencia, partidos.asistencia),
                    clima = COALESCE(EXCLUDED.clima, partidos.clima)
            """), {
                "p_id": partido_id, "ed_id": edicion_id, "loc": loc_id, "vis": vis_id,
                "fecha": fecha, "ronda": ronda, "gl": goles_loc, "gv": goles_vis,
                "pl": penales_loc, "pv": penales_vis, "est": status.get('reason', {}).get('short', 'N/A'),
                "meta": metadata_json,
                "arb": upsert_arbitro(conn, info), "estadio": upsert_estadio(conn, info),
                "figura": figura.get('id') or None, "llave": entero(llave.get('bestOfNum')),
                # linkToOtherLeg: "/matches/a-vs-b/3wkloc4n#5062596"
                "llave_pid": entero(str(llave.get('linkToOtherLeg') or '').rpartition('#')[2]),
                "asist": entero(info.get('Attendance')), "clima": json.dumps(clima) if clima else None,
            })
            eventos = match_facts.get('events', {}).get('events', []) if isinstance(match_facts.get('events'), dict) else []
            tarjetas = tarjetas_por_jugador(eventos)

            player_stats = content.get('playerStats') or {}
            for p_id_str, p_data in player_stats.items():
                try: jugador_id = int(p_id_str)
                except ValueError: continue
                nombre_jugador = extraer_nombre(p_data.get('name'))
                upsert_jugador(conn, jugador_id, nombre_jugador)
                conn.execute(SQL_STATS, fila_stats(partido_id, jugador_id, p_data, tarjetas))

            # (equipo_id, jugador, es_titular). FotMob tiene dos formatos de lineup:
            # el viejo (lineup.lineup[].players/bench) y el actual (homeTeam/awayTeam con starters/subs).
            lineups = content.get('lineup') or {}
            jugadores_lineup = []
            for team in lineups.get('lineup', []):
                t_id = team.get('teamId')
                for row in team.get('players', []):
                    jugadores_lineup += [(t_id, p, True) for p in row]
                jugadores_lineup += [(t_id, p, False) for p in team.get('bench', [])]
            for team_key in ('homeTeam', 'awayTeam'):
                team = lineups.get(team_key) or {}
                jugadores_lineup += [(team.get('id'), p, True) for p in team.get('starters') or []]
                jugadores_lineup += [(team.get('id'), p, False) for p in team.get('subs') or []]

            # Un registro por equipo (técnico, formación, rating, edad y valor del once, color)
            # y sus bajas (lesionados/suspendidos), que se rehacen en cada carga
            colores = (gen.get('teamColors') or {}).get('lightMode') or {}
            conn.execute(text("DELETE FROM bajas WHERE partido_id = :pid"), {"pid": partido_id})
            for team_key, t_id, es_local in (('homeTeam', loc_id, True), ('awayTeam', vis_id, False)):
                team = lineups.get(team_key) or {}
                tecnico = team.get('coach') if isinstance(team.get('coach'), dict) else {}
                if tecnico.get('id'):
                    conn.execute(text("""
                        INSERT INTO tecnicos (tecnico_id, nombre_completo, nombre, apellido, pais, pais_codigo)
                        VALUES (:tid, :nom, :n, :a, :pais, :cod)
                        ON CONFLICT (tecnico_id) DO UPDATE SET nombre_completo = EXCLUDED.nombre_completo,
                            nombre = COALESCE(EXCLUDED.nombre, tecnicos.nombre), apellido = COALESCE(EXCLUDED.apellido, tecnicos.apellido),
                            pais = COALESCE(EXCLUDED.pais, tecnicos.pais), pais_codigo = COALESCE(EXCLUDED.pais_codigo, tecnicos.pais_codigo)
                    """), {"tid": tecnico['id'], "nom": extraer_nombre(tecnico.get('name')), "n": tecnico.get('firstName') or None,
                           "a": tecnico.get('lastName') or None, "pais": tecnico.get('countryName') or None,
                           "cod": tecnico.get('countryCode') or None})
                conn.execute(text("""
                    INSERT INTO partido_equipos (partido_id, equipo_id, es_local, tecnico_id, formacion, rating,
                                                 edad_promedio_titulares, valor_mercado_titulares, color)
                    VALUES (:pid, :eqid, :local, :tec, :form, :rating, :edad, :valor, :color)
                    ON CONFLICT (partido_id, equipo_id) DO UPDATE SET es_local = EXCLUDED.es_local,
                        tecnico_id = COALESCE(EXCLUDED.tecnico_id, partido_equipos.tecnico_id),
                        formacion = COALESCE(EXCLUDED.formacion, partido_equipos.formacion),
                        rating = COALESCE(EXCLUDED.rating, partido_equipos.rating),
                        edad_promedio_titulares = COALESCE(EXCLUDED.edad_promedio_titulares, partido_equipos.edad_promedio_titulares),
                        valor_mercado_titulares = COALESCE(EXCLUDED.valor_mercado_titulares, partido_equipos.valor_mercado_titulares),
                        color = COALESCE(EXCLUDED.color, partido_equipos.color)
                """), {"pid": partido_id, "eqid": t_id, "local": es_local, "tec": tecnico.get('id') or None,
                       "form": team.get('formation') or None, "rating": team.get('rating'),
                       "edad": team.get('averageStarterAge'), "valor": team.get('totalStarterMarketValue'),
                       "color": colores.get('home' if es_local else 'away')})
                for baja in team.get('unavailable') or []:
                    if not baja.get('id'): continue
                    motivo = baja.get('unavailability') or {}
                    upsert_perfil(conn, baja)
                    conn.execute(text("""
                        INSERT INTO bajas (partido_id, equipo_id, jugador_id, tipo, lesion_id, regreso_estimado)
                        VALUES (:pid, :eqid, :jid, :tipo, :lesion, :regreso)
                        ON CONFLICT (partido_id, jugador_id) DO NOTHING
                    """), {"pid": partido_id, "eqid": t_id, "jid": baja['id'], "tipo": motivo.get('type'),
                           "lesion": entero(motivo.get('injuryId')), "regreso": motivo.get('expectedReturn')})

            # FotMob marca solo al capitán: en los equipos sin capitán marcado queda NULL, no False
            con_capitan = {t_id for t_id, p, _ in jugadores_lineup if p.get('isCaptain')}
            for t_id, p, es_titular in jugadores_lineup:
                j_id = p.get('id')
                if not j_id: continue
                posicion = p.get('role') or p.get('positionId')
                # Minuto de entrada/salida según performance.substitutionEvents
                cambios = (p.get('performance') or {}).get('substitutionEvents') or []
                entrada = next((c.get('time') for c in cambios if c.get('type') == 'subIn'), None)
                salida = next((c.get('time') for c in cambios if c.get('type') == 'subOut'), None)
                upsert_perfil(conn, p)
                conn.execute(text("""
                    INSERT INTO alineaciones (partido_id, equipo_id, jugador_id, es_titular, dorsal, posicion, minuto_entrada, minuto_salida,
                                              edad, valor_mercado, es_capitan)
                    VALUES (:pid, :eqid, :jid, :tit, :dorsal, :pos, :ent, :sal, :edad, :valor, :cap)
                    ON CONFLICT (partido_id, jugador_id) DO UPDATE SET
                        minuto_entrada = EXCLUDED.minuto_entrada, minuto_salida = EXCLUDED.minuto_salida,
                        edad = COALESCE(EXCLUDED.edad, alineaciones.edad),
                        valor_mercado = COALESCE(EXCLUDED.valor_mercado, alineaciones.valor_mercado),
                        es_capitan = COALESCE(EXCLUDED.es_capitan, alineaciones.es_capitan)
                """), {"pid": partido_id, "eqid": t_id, "jid": j_id, "tit": es_titular, "dorsal": p.get('shirtNumber'),
                       "pos": str(posicion) if posicion is not None else None, "ent": entrada, "sal": salida,
                       "edad": entero(p.get('age')), "valor": entero(p.get('marketValue')),
                       "cap": bool(p.get('isCaptain')) if t_id in con_capitan else None})

            # Desde el Clausura 2026 FotMob manda eventId 0 en goles y tarjetas: se les
            # da un ID negativo estable por partido (no choca con los de FotMob) y se
            # rehacen en cada carga para no duplicarlos si cambia la lista
            conn.execute(text("DELETE FROM eventos WHERE evento_id < 0 AND partido_id = :pid"), {"pid": partido_id})
            sinteticos = 0
            for ev in eventos:
                ev_id = ev.get('eventId')
                if not ev_id:
                    if ev.get('type') not in ('Goal', 'Card', 'MissedPenalty'): continue
                    sinteticos += 1
                    ev_id = -(partido_id * 1000 + sinteticos)
                # FotMob manda id 0 cuando no sabe quién fue (pasa en el ascenso): queda en NULL
                j_id = (ev.get('player') or {}).get('id') or None
                if j_id: upsert_jugador(conn, j_id, extraer_nombre((ev.get('player') or {}).get('name')))
                conn.execute(text("""
                    INSERT INTO eventos (evento_id, partido_id, equipo_id, jugador_id, minuto, tipo_evento, detalle, asistencia_jugador_id)
                    VALUES (:evid, :pid, :eqid, :jid, :min, :tipo, :det, :asis)
                    ON CONFLICT (evento_id) DO UPDATE SET asistencia_jugador_id = EXCLUDED.asistencia_jugador_id
                """), {
                    "evid": ev_id, "pid": partido_id,
                    "eqid": loc_id if ev.get('isHome') else vis_id,
                    "jid": j_id, "min": ev.get('time'),
                    "tipo": ev.get('type'),
                    # En el formato nuevo el gol en contra viene aparte (ownGoal), no en goalDescription
                    "det": ev.get('card') or ev.get('goalDescription') or ('Own goal' if ev.get('ownGoal') in (True, 'True', 'true') else None),
                    "asis": int(ev['assistPlayerId']) if ev.get('type') == 'Goal' and ev.get('assistPlayerId') else None,
                })

            tiros = (content.get('shotmap') or {}).get('shots', [])
            for t in tiros:
                t_id = t.get('id')
                if not t_id: continue
                j_id = t.get('playerId') or None
                if j_id: upsert_jugador(conn, j_id, t.get('playerName', 'Desc'))
                conn.execute(text("""
                    INSERT INTO tiros (tiro_id, partido_id, equipo_id, jugador_id, minuto, x, y, xg, xgot, tipo_tiro, resultado, situacion)
                    VALUES (:tid, :pid, :eqid, :jid, :min, :x, :y, :xg, :xgot, :tipo, :res, :sit)
                    ON CONFLICT (tiro_id) DO UPDATE SET situacion = EXCLUDED.situacion
                """), {
                    "tid": t_id, "pid": partido_id, "eqid": t.get('teamId'), "jid": j_id,
                    "min": t.get('min'), "x": t.get('x'), "y": t.get('y'),
                    "xg": t.get('expectedGoals'), "xgot": t.get('expectedGoalsOnTarget'),
                    "tipo": t.get('shotType'), "res": t.get('eventType'), "sit": t.get('situation')
                })

            momentum_data = (((match_facts.get('momentum') or {}).get('main') or {}).get('data') or [])
            for m in momentum_data:
                conn.execute(text("""
                    INSERT INTO momentum (partido_id, minuto, valor)
                    VALUES (:pid, :min, :val)
                    ON CONFLICT (partido_id, minuto) DO NOTHING
                """), {"pid": partido_id, "min": m.get('minute'), "val": m.get('value')})


if __name__ == "__main__":
    # Misma carpeta donde guarda fotmob_scraper.py: <repo>/data/fotmob
    raiz = Path(__file__).resolve().parents[2]
    carpeta_leagues = raiz / "data" / "fotmob" / "leagues"
    carpeta_matches = raiz / "data" / "fotmob" / "matches"
    with engine.begin() as conn:
        print("--- Iniciando proceso de carga de Big Data ---")
        if carpeta_leagues.exists():
            procesar_ligas(conn, carpeta_leagues)
        else:
            print(f"Advertencia: No se encontró la carpeta {carpeta_leagues.resolve()}")
        if carpeta_matches.exists():
            temporadas = temporadas_por_partido(carpeta_leagues) if carpeta_leagues.exists() else {}
            procesar_partidos(conn, carpeta_matches, temporadas)
        else:
            print(f"Advertencia: No se encontró la carpeta {carpeta_matches.resolve()}")
        print("--- Carga finalizada y guardada con éxito ---")