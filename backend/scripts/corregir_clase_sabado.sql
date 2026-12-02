-- =============================================================================
-- corregir_clase_sabado.sql
-- La clase del sábado 10:00 pasa de "crossfit" a "Clase Intensiva Sabado"
-- =============================================================================
--
-- DECISIÓN DE JEBUS (2026-12-02): la clase "Crossfit" del sábado a las 10:00
-- (10:00–12:00) ES la clase "Clase Intensiva Sabado". Solo se corrigen los
-- sábados desde el 2026-12-05 en adelante; el historial (clases pasadas,
-- asistencias y reservas ya realizadas) NO se toca.
--
-- QUÉ HACE
--   * `horarios.id = 205` (plantilla del sábado) pasa de disciplina 1
--     (crossfit) a disciplina 6 (Clase Intensiva Sabado).
--   * Las clases YA generadas de esa plantilla con `fecha >= '2026-12-05'`
--     pasan a disciplina 6.
--   * NO crea clases, NO crea horarios, NO cambia hora (10:00–12:00) ni cupo
--     (20), NO toca `reservas` ni `asistencias`, NO toca clases pasadas.
--
-- POR QUÉ ALCANZA CON ESTOS DOS UPDATE
--   * `backend/app/services/generar_clases.py:84` crea cada clase con
--     `disciplina_id=h.disciplina_id` (el de la plantilla `horarios`): al
--     cambiar la plantilla, TODAS las clases que se generen de ahora en
--     adelante (scheduler 00:05, arranque, `POST /horarios/generar-clases-dia`
--     y el fallback de `GET /clases`) salen ya como Intensiva, sin más cambios.
--   * `clases.horario_base_id` sigue apuntando a la 205: el vínculo plantilla
--     → clase no cambia, solo la disciplina.
--
-- RESTRICCIONES REVISADAS (no bloquean este UPDATE, verificado en TEST)
--   * `clases.disciplina_id` → FK a `disciplinas(id)` ON DELETE CASCADE: la
--     disciplina 6 existe.
--   * `clases` NO tiene triggers (pg_trigger: 0 no internos) y sus dos CHECK
--     (`ck_clases_asignacion_origen`, `ck_clases_cupo_maximo_positivo`) no
--     miran `disciplina_id`.
--   * `uq_clases_horario_base_fecha` es un índice ÚNICO PARCIAL:
--     `(horario_base_id, fecha) WHERE horario_base_id IS NOT NULL AND
--      disciplina_id IN (1, 2)`. Al pasar a disciplina 6 las filas SALEN de
--     ese índice: la unicidad se relaja, nunca se viola.
--   * `reservas`: sin columna de disciplina; su único vínculo es
--     `clase_id → clases(id)` (y `asistencias`/`cobertura_emergencia` igual).
--     Actualizar la disciplina de la clase no cambia ninguna reserva.
--
-- ESTADO DE PARTIDA EN PRODUCCIÓN (SELECT de solo lectura, 2026-12-02)
--   * Plantilla 205: tenant 1, disciplina 1, dia_semana 5 (sábado),
--     10:00–12:00, cupo 20, activa.
--   * Clases futuras de la 205 (>= 2026-12-05): 4 → 7786 (12-05), 7917
--     (12-12), 8045 (12-19) y 8173 (12-26), todas disciplina 1, sin coach,
--     sin reservas (0 reservas en total).
--   * Clases pasadas de la 205 (< 2026-12-05): 18, todas disciplina 1.
--   * Nota: las clases 7786 y 7917 tienen `cupo_maximo = 16` (snapshot de
--     cuando la plantilla tenía 16) y 8045/8173 tienen 20. Este script NO
--     toca el cupo: la decisión fue mantenerlo.
--
-- PRUEBA EN TEST (rama TEST, 2026-12-02, dentro de BEGIN … ROLLBACK)
--   * La plantilla y las clases de TEST son las mismas en lo que importa:
--     205 = disciplina 1, sábado 10:00–12:00, cupo 20; 1 clase futura
--     (7917, 2026-12-12) y 61 pasadas. TEST NO tiene las 4 clases de
--     producción (solo existe la del 12-12): no se inventó ninguna.
--   * Antes: futuras disc. 1 = 1, pasadas disc. 1 = 61, horarios_count de la
--     disciplina 6 = 0, reservas de las clases de la 205 = 814, reservas del
--     tenant = 23.642.
--   * Después de los dos UPDATE: futuras disc. 6 = 1, pasadas disc. 1 = 61
--     (intactas), horarios_count de la disciplina 6 = 1 (0 → 1), de la 1 = 44
--     (45 → 44), reservas de la 205 = 814 y del tenant = 23.642 (SIN cambios).
--   * Tras ROLLBACK: todo volvió a su estado original (nada quedó en TEST).
--
-- CÓMO EJECUTAR (producción)
--   Es SQL estándar (sin meta-comandos de psql): se puede pegar COMPLETO en el
--   SQL Editor de Neon o correr con `psql -f backend/scripts/corregir_clase_sabado.sql`.
--   1. Correr el archivo COMPLETO tal cual: termina en ROLLBACK (no cambia nada).
--   2. Revisar los SELECT de control (conteos, lista de clases futuras, cupos).
--   3. Cambiar la última línea `ROLLBACK;` por `COMMIT;` y volver a correrlo.
--   4. Verificar en Admin > Gestión de Cupos (la disciplina Intensiva ya
--      aparece con horario) y en el panel de alumnos que el sábado 10:00 sale
--      como "Clase Intensiva Sabado".
-- =============================================================================

BEGIN;

-- ── 0. GUARDA: si los datos no son los esperados, aborta sin escribir nada ───
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM horarios
        WHERE id = 205 AND tenant_id = 1 AND disciplina_id = 1
    ) THEN
        RAISE EXCEPTION
            'La plantilla 205 no es (tenant 1, disciplina 1): revisar antes de seguir';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM disciplinas
        WHERE id = 6 AND nombre = 'Clase Intensiva Sabado'
    ) THEN
        RAISE EXCEPTION
            'La disciplina 6 no se llama "Clase Intensiva Sabado": revisar antes de seguir';
    END IF;
END $$;

-- ── 1. SELECT PREVIO ─────────────────────────────────────────────────────────
-- --- 1. Plantilla 205 (antes) ---
SELECT id, tenant_id, disciplina_id, dia_semana, hora_inicio, hora_fin,
       cupo_maximo, activo
FROM horarios WHERE id = 205;

-- --- 2. Clases de la 205 por disciplina (antes) ---
SELECT disciplina_id, count(*) AS clases
FROM clases WHERE horario_base_id = 205
GROUP BY disciplina_id ORDER BY disciplina_id;

-- --- 3. Clases FUTURAS de la 205 (fecha >= 2026-12-05) que se van a corregir ---
SELECT id, fecha, hora_inicio, hora_fin, disciplina_id, tenant_id, coach_id,
       cupo_maximo, cancelada
FROM clases
WHERE horario_base_id = 205 AND fecha >= '2026-12-05'
ORDER BY fecha;

-- --- 4. Clases PASADAS de la 205 (control: NO se tocan) ---
SELECT disciplina_id, count(*) AS clases
FROM clases WHERE horario_base_id = 205 AND fecha < '2026-12-05'
GROUP BY disciplina_id;

-- --- 5. Reservas de las clases afectadas y del tenant (control) ---
SELECT count(r.id) AS reservas_clases_afectadas
FROM clases c LEFT JOIN reservas r ON r.clase_id = c.id
WHERE c.horario_base_id = 205 AND c.fecha >= '2026-12-05';
SELECT count(*) AS reservas_tenant FROM reservas WHERE tenant_id = 1;

-- --- 6. Pantalla de cupos: horarios_count de las disciplinas 1 y 6 (antes) ---
SELECT d.id, d.nombre,
       (SELECT count(*) FROM horarios h2
         WHERE h2.disciplina_id = d.id AND h2.tenant_id = 1) AS horarios_count
FROM disciplinas d WHERE d.id IN (1, 6) ORDER BY d.id;

-- ── 2. LOS DOS UPDATE ────────────────────────────────────────────────────────
-- (a) la plantilla del sábado pasa a Clase Intensiva Sabado
UPDATE horarios
   SET disciplina_id = 6
 WHERE id = 205 AND tenant_id = 1 AND disciplina_id = 1;

-- (b) las clases ya generadas desde 2026-12-05 pasan a Clase Intensiva Sabado.
--     `tenant_id = 1` extra: red de seguridad (la 205 es del tenant 1; ninguna
--     fila de otro box puede quedar tocada por accidente).
UPDATE clases
   SET disciplina_id = 6
 WHERE horario_base_id = 205
   AND fecha >= '2026-12-05'
   AND disciplina_id = 1
   AND tenant_id = 1;

-- ── 3. SELECT POSTERIOR ──────────────────────────────────────────────────────
-- --- 7. Plantilla 205 (después: disciplina_id = 6) ---
SELECT id, tenant_id, disciplina_id, dia_semana, hora_inicio, hora_fin,
       cupo_maximo, activo
FROM horarios WHERE id = 205;

-- --- 8. Clases de la 205 por disciplina (después) ---
SELECT disciplina_id, count(*) AS clases
FROM clases WHERE horario_base_id = 205
GROUP BY disciplina_id ORDER BY disciplina_id;

-- --- 9. Clases FUTURAS de la 205 (después: todas disciplina 6) ---
SELECT id, fecha, hora_inicio, hora_fin, disciplina_id, coach_id, cupo_maximo,
       cancelada
FROM clases
WHERE horario_base_id = 205 AND fecha >= '2026-12-05'
ORDER BY fecha;

-- --- 10. CONTROL: las clases pasadas siguen igual (mismo número, disc. 1) ---
SELECT disciplina_id, count(*) AS clases
FROM clases WHERE horario_base_id = 205 AND fecha < '2026-12-05'
GROUP BY disciplina_id;
-- Debe coincidir EXACTAMENTE con el SELECT previo (4): misma disciplina y
-- mismo número. Si cambió, NO ejecutar el COMMIT y avisar.

-- --- 11. CONTROL: reservas sin cambios (mismos totales que el SELECT previo 5) ---
SELECT count(r.id) AS reservas_clases_afectadas
FROM clases c LEFT JOIN reservas r ON r.clase_id = c.id
WHERE c.horario_base_id = 205 AND c.fecha >= '2026-12-05';
SELECT count(*) AS reservas_tenant FROM reservas WHERE tenant_id = 1;

-- --- 12. Pantalla de cupos después: disciplina 6 pasa de 0 a 1 ---
SELECT d.id, d.nombre,
       (SELECT count(*) FROM horarios h2
         WHERE h2.disciplina_id = d.id AND h2.tenant_id = 1) AS horarios_count
FROM disciplinas d WHERE d.id IN (1, 6) ORDER BY d.id;

-- --- 13. El generador ya ve la plantilla como Intensiva (dia_semana = 5) ---
SELECT id, disciplina_id, dia_semana, hora_inicio, hora_fin, cupo_maximo
FROM horarios
WHERE tenant_id = 1 AND dia_semana = 5 AND activo = true
ORDER BY id;

-- Cambiar ROLLBACK por COMMIT solo después de revisar los SELECT
ROLLBACK;

