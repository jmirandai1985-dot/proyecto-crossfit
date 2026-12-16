-- ═══════════════════════════════════════════════════════════════════════════════
-- BORRADO de los planes legacy 28 (Trimestral), 29 (Semestral) y 30 (Anual).
--
-- ⚠️ NO ejecutar en PRODUCCIÓN directo. Jebbus lo corre en una rama de Neon
--    SOLO si `planes_legacy_28_29_30_contar.sql` dio total_referencias = 0.
--    El bloque DO vuelve a contar las referencias dentro de la misma transacción
--    y ABORTA si hay alguna: nunca deja FKs rotas ni borra datos relacionados.
-- ═══════════════════════════════════════════════════════════════════════════════

BEGIN;

DO $$
DECLARE
    total bigint;
BEGIN
    SELECT COALESCE(SUM(
               (xpath('/row/cnt/text()',
                      query_to_xml(format(
                          'SELECT count(*) AS cnt FROM %I.%I WHERE %I IN (28, 29, 30)',
                          n.nspname, c.relname, a.attname),
                          false, true, '')))[1]::text::bigint
           ), 0)
    INTO total
    FROM pg_constraint con
    JOIN pg_class c ON c.oid = con.conrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    JOIN pg_attribute a ON a.attrelid = con.conrelid
                       AND a.attnum = ANY (con.conkey)
    WHERE con.contype = 'f'
      AND con.confrelid = 'planes'::regclass;

    IF total > 0 THEN
        RAISE EXCEPTION
            'ABORTADO: existen % referencias a los planes 28/29/30; revisar con planes_legacy_28_29_30_contar.sql',
            total;
    END IF;
END $$;

DELETE FROM planes
WHERE id IN (28, 29, 30);

COMMIT;
