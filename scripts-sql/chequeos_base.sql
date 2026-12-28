-- =====================================================================
-- CHEQUEOS DE LA BASE (para correr en el SQL Editor de Supabase o en psql)
--
-- Complementa auditoria_partidos_por_anio.sql: aquella mira un año entero;
-- estas sirven para revisar una carga (¿llegó el detalle?, ¿quedó algo
-- duplicado?, ¿está al día?) y el estado general de la base.
--
-- Las que tienen un CTE "params" arriba se ajustan ahí.
-- Estados de partido terminado: FT, AET (alargue), Pen (penales), AW (adjudicado).
-- =====================================================================


-- ---------------------------------------------------------------------
-- 1. COBERTURA DEL DETALLE POR EDICIÓN
--    Cuántos partidos jugados tienen cada tipo de dato. En el ascenso FotMob
--    publica alineaciones y eventos, pero no estadísticas de jugadores ni tiros.
-- ---------------------------------------------------------------------
WITH params AS (SELECT '2024'::text AS desde),
jugados AS (
    SELECT p.partido_id, p.edicion_id, p.metadata
    FROM partidos p
    WHERE p.estado IN ('FT', 'AET', 'Pen', 'AW')
)
SELECT
    e.temporada,
    e.nombre_torneo,
    COUNT(*) AS jugados,
    COUNT(*) FILTER (WHERE EXISTS (SELECT 1 FROM alineaciones a WHERE a.partido_id = j.partido_id))          AS con_alineaciones,
    COUNT(*) FILTER (WHERE EXISTS (SELECT 1 FROM eventos v WHERE v.partido_id = j.partido_id))               AS con_eventos,
    COUNT(*) FILTER (WHERE EXISTS (SELECT 1 FROM stats_jugador_partido s WHERE s.partido_id = j.partido_id)) AS con_stats_jugador,
    COUNT(*) FILTER (WHERE EXISTS (SELECT 1 FROM stats_jugador_partido s
                                   WHERE s.partido_id = j.partido_id AND s.pases_intentados IS NOT NULL))     AS con_detalle_jugador,
    COUNT(*) FILTER (WHERE EXISTS (SELECT 1 FROM tiros t WHERE t.partido_id = j.partido_id))                 AS con_tiros,
    COUNT(*) FILTER (WHERE j.metadata ? 'Periods')                                                           AS con_stats_equipo
FROM jugados j
JOIN ediciones e USING (edicion_id)
WHERE e.temporada >= (SELECT desde FROM params)
GROUP BY e.temporada, e.nombre_torneo
ORDER BY e.temporada DESC, e.nombre_torneo;


-- ---------------------------------------------------------------------
-- 2. COBERTURA HISTÓRICA
--    Antes de 2024: qué hay de cada categoría y cuánto viene de FotMob
--    (los partidos de Kaggle usan IDs desde 9000000000 y no tienen detalle).
-- ---------------------------------------------------------------------
SELECT
    split_part(e.nombre_torneo, ' ', 1) || ' ' || split_part(e.nombre_torneo, ' ', 2) AS categoria,
    e.temporada,
    COUNT(DISTINCT e.edicion_id)                                       AS ediciones,
    COUNT(p.partido_id)                                                AS partidos,
    COUNT(p.partido_id) FILTER (WHERE p.partido_id < 9000000000)       AS de_fotmob,
    COUNT(p.partido_id) FILTER (WHERE p.partido_id >= 9000000000)      AS de_kaggle,
    (SELECT COUNT(*) FROM posiciones x WHERE x.edicion_id = ANY (array_agg(DISTINCT e.edicion_id))) AS filas_tabla
FROM ediciones e
LEFT JOIN partidos p USING (edicion_id)
WHERE e.temporada < '2024'
GROUP BY 1, 2
ORDER BY 1, 2;


-- ---------------------------------------------------------------------
-- 3. ¿ESTÁ AL DÍA LA TEMPORADA?
--    Último partido jugado por torneo, partidos programados a futuro y
--    partidos con fecha pasada que siguen sin resultado (los que hay que bajar).
-- ---------------------------------------------------------------------
WITH params AS (SELECT '2026'::text AS temporada)
SELECT
    e.nombre_torneo,
    COUNT(*)                                                                                    AS total,
    COUNT(*) FILTER (WHERE p.fecha_utc::timestamptz > now())                                    AS futuros,
    COUNT(*) FILTER (WHERE p.estado NOT IN ('FT', 'AET', 'Pen', 'AW')
                       AND p.fecha_utc::timestamptz <= now())                                   AS pasados_sin_resultado,
    MAX(p.fecha_utc::timestamptz) FILTER (WHERE p.estado IN ('FT', 'AET', 'Pen', 'AW'))::date   AS ultimo_jugado,
    MAX(p.fecha_utc::timestamptz)::date                                                         AS ultimo_programado
FROM partidos p
JOIN ediciones e USING (edicion_id)
WHERE e.temporada = (SELECT temporada FROM params)
GROUP BY e.nombre_torneo
ORDER BY e.nombre_torneo;


-- ---------------------------------------------------------------------
-- 4. DUPLICADOS
-- ---------------------------------------------------------------------

-- 4.a Mismo cruce en la misma edición con uno de los dos sin jugar.
--     Pasa cuando FotMob cambia el ID de un partido al confirmar la fecha.
SELECT
    e.nombre_torneo, e.temporada,
    a.partido_id AS id_a, a.estado AS estado_a, a.fecha_utc AS fecha_a,
    b.partido_id AS id_b, b.estado AS estado_b, b.fecha_utc AS fecha_b
FROM partidos a
JOIN partidos b ON a.edicion_id = b.edicion_id
               AND a.equipo_local_id = b.equipo_local_id
               AND a.equipo_visitante_id = b.equipo_visitante_id
               AND a.partido_id < b.partido_id
JOIN ediciones e ON e.edicion_id = a.edicion_id
WHERE a.goles_local IS NULL OR b.goles_local IS NULL
ORDER BY e.temporada DESC, e.nombre_torneo;

-- 4.b Mismo cruce el mismo día en más de una fila (de cualquier edición)
SELECT
    p.equipo_local_id, p.equipo_visitante_id, LEFT(p.fecha_utc::text, 10) AS dia,
    array_agg(p.partido_id ORDER BY p.partido_id)        AS partidos,
    array_agg(e.nombre_torneo ORDER BY p.partido_id)     AS ediciones
FROM partidos p
JOIN ediciones e USING (edicion_id)
WHERE p.fecha_utc IS NOT NULL
GROUP BY 1, 2, 3
HAVING COUNT(*) > 1;

-- 4.c Estadios con el mismo nombre (FotMob no les da ID: si la ciudad llega
--     escrita distinto, el mismo estadio queda dos veces)
SELECT nombre, array_agg(ciudad ORDER BY estadio_id) AS ciudades, array_agg(estadio_id ORDER BY estadio_id) AS ids
FROM estadios
GROUP BY nombre
HAVING COUNT(*) > 1;

-- 4.d Transferencias repetidas (la carga de ligas no tiene clave única para ellas)
SELECT COUNT(*) AS filas,
       COUNT(DISTINCT (jugador_id, fecha, equipo_origen_id, equipo_destino_id)) AS distintas
FROM transferencias;


-- ---------------------------------------------------------------------
-- 5. TABLAS DE POSICIONES
--    Ediciones con tabla, sus zonas y cuántos partidos tienen. Una edición
--    con tabla y sin partidos es una temporada que todavía no se bajó.
-- ---------------------------------------------------------------------
SELECT
    e.edicion_id, e.nombre_torneo, e.temporada, po.zona,
    COUNT(*)                                                             AS equipos,
    (SELECT COUNT(*) FROM partidos p WHERE p.edicion_id = e.edicion_id)  AS partidos
FROM ediciones e
JOIN posiciones po USING (edicion_id)
GROUP BY e.edicion_id, e.nombre_torneo, e.temporada, po.zona
ORDER BY e.nombre_torneo, e.temporada DESC, po.zona;


-- ---------------------------------------------------------------------
-- 6. CONTEXTO DE PARTIDO Y PERFILES: ¿cuánto se cargó?
-- ---------------------------------------------------------------------
SELECT 'partidos con árbitro'      AS dato, COUNT(*) FILTER (WHERE arbitro_id IS NOT NULL) AS cantidad FROM partidos
UNION ALL SELECT 'partidos con estadio',      COUNT(*) FILTER (WHERE estadio_id IS NOT NULL) FROM partidos
UNION ALL SELECT 'partidos con público',      COUNT(*) FILTER (WHERE asistencia IS NOT NULL) FROM partidos
UNION ALL SELECT 'técnicos',                  COUNT(*) FROM tecnicos
UNION ALL SELECT 'árbitros',                  COUNT(*) FROM arbitros
UNION ALL SELECT 'estadios',                  COUNT(*) FROM estadios
UNION ALL SELECT 'bajas (lesión/sanción)',    COUNT(*) FROM bajas
UNION ALL SELECT 'jugadores con perfil',      COUNT(*) FILTER (WHERE perfil_actualizado IS NOT NULL) FROM jugadores
UNION ALL SELECT 'equipos con perfil',        COUNT(*) FILTER (WHERE perfil_actualizado IS NOT NULL) FROM equipos
UNION ALL SELECT 'valores de mercado',        COUNT(*) FROM valores_mercado
UNION ALL SELECT 'títulos de equipos',        COUNT(*) FROM titulos_equipo;


-- ---------------------------------------------------------------------
-- 7. TAMAÑO DE LA BASE (el plan gratis de Supabase permite 500 MB)
-- ---------------------------------------------------------------------
SELECT pg_size_pretty(pg_database_size(current_database())) AS total;

SELECT c.relname AS tabla, pg_size_pretty(pg_total_relation_size(c.oid)) AS tamano
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind = 'r'
ORDER BY pg_total_relation_size(c.oid) DESC
LIMIT 10;


-- ---------------------------------------------------------------------
-- 8. PERMISOS DE LECTURA PÚBLICA
--    La web lee con la clave pública: todas las tablas tienen que tener RLS
--    con política de lectura, y las vistas security_invoker para respetarla.
-- ---------------------------------------------------------------------
SELECT relname AS tabla, relrowsecurity AS rls
FROM pg_class
WHERE relnamespace = 'public'::regnamespace AND relkind = 'r'
ORDER BY relrowsecurity, relname;

SELECT polrelid::regclass AS tabla, polname AS politica, pg_get_expr(polqual, polrelid) AS condicion
FROM pg_policy
ORDER BY 1;

SELECT c.relname AS vista, c.reloptions AS opciones
FROM pg_class c
WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'v'
ORDER BY 1;
