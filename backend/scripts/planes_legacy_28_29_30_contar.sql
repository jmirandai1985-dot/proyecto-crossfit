-- ═══════════════════════════════════════════════════════════════════════════════
-- SOLO LECTURA: referencias a los planes legacy 28 (Trimestral), 29 (Semestral)
-- y 30 (Anual) en TODAS las tablas que tienen una FK hacia `planes`.
--
-- Ejecutar en una rama/copia de Neon ANTES de intentar cualquier borrado.
-- No modifica datos. Cubre también `planes.plan_referencia_id` (FK hacia sí
-- misma): si un plan nuevo apunta a 28/29/30, aparece como referencia.
-- ═══════════════════════════════════════════════════════════════════════════════

-- 0) Qué filas son (confirmar ids/nombres antes de borrar)
SELECT id, tenant_id, nombre, activo, duracion_dias, precio_clp
FROM planes
WHERE id IN (28, 29, 30)
ORDER BY id;

-- 1) Detalle por tabla/columna con FK a `planes`
WITH fks AS (
    SELECT n.nspname AS esquema,
           c.relname AS tabla,
           a.attname AS columna
    FROM pg_constraint con
    JOIN pg_class c ON c.oid = con.conrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    JOIN pg_attribute a ON a.attrelid = con.conrelid
                       AND a.attnum = ANY (con.conkey)
    WHERE con.contype = 'f'
      AND con.confrelid = 'planes'::regclass
)
SELECT esquema,
       tabla,
       columna,
       (xpath('/row/cnt/text()',
              query_to_xml(format(
                  'SELECT count(*) AS cnt FROM %I.%I WHERE %I IN (28, 29, 30)',
                  esquema, tabla, columna),
                  false, true, '')))[1]::text::bigint AS referencias
FROM fks
ORDER BY esquema, tabla, columna;

-- 2) Total de referencias (debe dar 0 para poder borrar)
WITH fks AS (
    SELECT n.nspname AS esquema,
           c.relname AS tabla,
           a.attname AS columna
    FROM pg_constraint con
    JOIN pg_class c ON c.oid = con.conrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    JOIN pg_attribute a ON a.attrelid = con.conrelid
                       AND a.attnum = ANY (con.conkey)
    WHERE con.contype = 'f'
      AND con.confrelid = 'planes'::regclass
)
SELECT COALESCE(SUM(
           (xpath('/row/cnt/text()',
                  query_to_xml(format(
                      'SELECT count(*) AS cnt FROM %I.%I WHERE %I IN (28, 29, 30)',
                      esquema, tabla, columna),
                      false, true, '')))[1]::text::bigint
       ), 0) AS total_referencias
FROM fks;
