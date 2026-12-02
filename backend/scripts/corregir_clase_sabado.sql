-- =============================================================================
-- corregir_clase_sabado.sql
-- Clase Intensiva Sabado (disciplina 6) sin plantilla en `horarios`
-- =============================================================================
--
-- SÍNTOMA (Admin > Gestión de Cupos): la disciplina "Clase Intensiva Sabado"
-- aparece con "· sin horarios configurados" y los botones de cupo
-- deshabilitados.
--
-- CAUSA (verificada con SELECT en producción el 2026-12-02):
--   * `disciplinas`: id = 6, tenant_id = 1, nombre = 'Clase Intensiva Sabado',
--     activo = true, requiere_coach = true, es_open_box = false.
--   * `horarios` (plantilla REAL, la que lee `services/generar_clases.py` y la
--     que cuenta `GET /supervision/cupos-disciplinas`): **0 filas** para la
--     disciplina 6. Es la causa exacta del bloqueo de la pantalla: el backend
--     devuelve `horarios_count = 0` y `SupervisionClases.jsx` deshabilita los
--     botones cuando ese conteo es 0.
--   * `horarios_base` (tabla LEGADO, ver docs/SUPERVISION_CLASES.md): existe
--     pero tiene **0 filas** -> no hay nada que migrar (no es el Caso 2).
--   * `clases`: **0 filas** con disciplina_id = 6 -> la clase nunca se generó
--     (no es el Caso 1). El sábado a las 10:00 lo ocupa la plantilla 205, que
--     hoy pertenece a la disciplina 1 (crossfit), 10:00-12:00, cupo 20.
--   * `horarios_coach`: sin filas para el sábado (dia_semana = 5) y
--     `coach_disciplinas`: sin filas para la disciplina 6 -> **no hay coach
--     real que asignar**. Por eso este script NO crea coach: la clase se
--     generará sin coach y se asigna después desde Supervisión.
--   * No hay disciplinas duplicadas (ni "Sabado" vs "Sábado", ni espacios):
--     la búsqueda normalizada (lower/trim/sin tildes) devolvió 0 duplicados.
--
-- ⚠️ DECISIÓN PREVIA A TOMAR (leer antes de cambiar ROLLBACK por COMMIT)
--   El box tiene UNA sola clase el sábado: 10:00-12:00. Este script AGREGA una
--   segunda plantilla a esa misma franja (Intensiva). Consecuencia:
--     - Admin > Cupos: la disciplina 6 pasa a tener horarios_count = 1 y sus
--       botones quedan habilitados (es el bug reportado y queda resuelto).
--     - `generar_clases.py` creará DOS clases por sábado: crossfit (205) e
--       intensiva (nueva), a la misma hora. Es lo que "Clase Intensiva Sabado
--       siempre existió a las 10:00" implica, pero si en la realidad el sábado
--       de las 10:00 ES la clase intensiva (y no hay una segunda clase de
--       crossfit en paralelo), la corrección correcta NO es este INSERT sino
--       re-apuntar la plantilla 205 a la disciplina 6 (ver ALTERNATIVA B, al
--       final, comentada y NO probada: requiere aprobación de Jebbus).
--     - La regla del endpoint `POST /horarios` (`_validar_solapamiento_horario`
--       en backend/app/api/v1/horarios.py) habría rechazado este horario con
--       409 porque se solapa con crossfit 10:00-12:00: por eso no se puede
--       crear desde la UI y se corrige con SQL. El insert NO pasa por esa
--       validación (es un cambio de datos administrado).
--
-- ⚠️ DATOS QUE HAY QUE CONFIRMAR CON EL BOX
--   * hora_fin = 12:00: se toma de la ÚNICA plantilla de sábado existente
--     (horarios.id = 205, 10:00-12:00). El inicio 10:00 lo confirmó Jebbus.
--   * cupo_maximo = 16: default del repo (`HorarioCreate.cupo_maximo = 16` y
--     fallback de la pantalla de cupos). La clase de sábado actual (205) tiene
--     20; si debe arrancar igual, cambiar 16 -> 20 antes de ejecutar.
--
-- CÓMO SE PROBÓ
--   El INSERT (con ON CONFLICT e idempotente) se corrió en la rama TEST dentro
--   de BEGIN ... ROLLBACK: horarios_count 0 -> 1, la consulta del generador
--   devolvió la plantilla nueva para el sábado, y después del ROLLBACK el
--   conteo volvió a 0 (no quedó ningún dato).
--
-- CÓMO EJECUTAR (producción)
--   1. Copiar este archivo al SQL Editor de Neon (o psql) apuntando a
--      producción, con el rol de escritura.
--   2. Correr TAL CUAL: termina en ROLLBACK. Leer los SELECT de control.
--   3. Si todo está bien, cambiar la última línea `ROLLBACK;` por `COMMIT;`
--      y volver a correrlo completo.
--   4. Verificar en el panel (Admin > Gestión de Cupos) que la disciplina ya
--      permite subir/bajar cupo, y en Supervisión que el sábado aparecen las
--      clases del rango generado.
-- =============================================================================

BEGIN;

-- ── 0. GUARDA: si la disciplina no es la esperada, aborta y no escribe nada ──
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM disciplinas
        WHERE id = 6 AND tenant_id = 1 AND nombre = 'Clase Intensiva Sabado'
    ) THEN
        RAISE EXCEPTION
            'La disciplina 6 del tenant 1 no es "Clase Intensiva Sabado": revisar antes de seguir';
    END IF;
END $$;

-- ── 1. ANTES: no tiene que haber NINGUNA plantilla para la disciplina 6 ──────
SELECT 'antes' AS momento,
       count(*) AS horarios_disciplina_6
FROM horarios
WHERE tenant_id = 1 AND disciplina_id = 6;

-- La MISMA consulta de la pantalla de cupos (supervision.py): debe dar 0 y por
-- eso los botones están deshabilitados.
SELECT d.id, d.nombre,
       (SELECT COUNT(*) FROM horarios h2
         WHERE h2.disciplina_id = d.id AND h2.tenant_id = 1) AS horarios_count
FROM disciplinas d
WHERE d.tenant_id = 1 AND d.id = 6;

-- ── 2. ACCIÓN: plantilla de sábado 10:00 a las 12:00 para la disciplina 6 ────
-- `dia_semana` usa la convención de Python (`date.weekday()`): 0=Lunes … 5=Sábado.
-- `ON CONFLICT` por `uq_horario_unico (disciplina_id, dia_semana, hora_inicio,
-- hora_fin)`: si alguien ya la creó, no duplica ni falla.
-- Sin coach: la plantilla no tiene columna de coach (`horarios_coach` está
-- vacía para el sábado y `coach_disciplinas` no tiene filas para la disciplina
-- 6). Se asigna después desde Supervisión.
INSERT INTO horarios (tenant_id, disciplina_id, dia_semana, hora_inicio,
                      hora_fin, cupo_maximo, activo)
VALUES (1, 6, 5, '10:00', '12:00', 16, true)
ON CONFLICT (disciplina_id, dia_semana, hora_inicio, hora_fin) DO NOTHING
RETURNING id, tenant_id, disciplina_id, dia_semana, hora_inicio, hora_fin,
          cupo_maximo, activo;

-- ── 3. DESPUÉS: conteo 0 -> 1 ────────────────────────────────────────────────
SELECT 'despues' AS momento,
       count(*) AS horarios_disciplina_6
FROM horarios
WHERE tenant_id = 1 AND disciplina_id = 6;

-- La MISMA consulta de la pantalla de cupos: horarios_count = 1 => los botones
-- de cupo se habilitan (cupo_actual sale de esta plantilla: 16).
SELECT d.id, d.nombre,
       CASE WHEN d.es_open_box THEN NULL
            ELSE COALESCE((SELECT h.cupo_maximo FROM horarios h
                            WHERE h.disciplina_id = d.id AND h.tenant_id = 1
                            ORDER BY h.id DESC LIMIT 1), 16)
       END AS cupo_actual,
       (SELECT COUNT(*) FROM horarios h2
         WHERE h2.disciplina_id = d.id AND h2.tenant_id = 1) AS horarios_count
FROM disciplinas d
WHERE d.tenant_id = 1 AND d.id = 6;

-- La MISMA consulta del generador (services/generar_clases.py): la plantilla
-- nueva tiene que aparecer para dia_semana = 5 (sábado).
SELECT id, disciplina_id, dia_semana, hora_inicio, hora_fin, cupo_maximo
FROM horarios
WHERE tenant_id = 1 AND dia_semana = 5 AND activo = true
ORDER BY hora_inicio, id;

-- Cómo quedará la clase del próximo sábado (coach_id NULL: sin coach asignado).
SELECT (SELECT min(d) FROM (SELECT CURRENT_DATE + g AS d
                            FROM generate_series(0, 7) g) s
         WHERE EXTRACT(DOW FROM d) = 6) AS proximo_sabado,
       h.disciplina_id, h.hora_inicio, h.hora_fin, h.cupo_maximo,
       NULL::int AS coach_id
FROM horarios h
WHERE h.tenant_id = 1 AND h.dia_semana = 5 AND h.activo = true
  AND h.disciplina_id = 6;

-- Choque con la plantilla 205 (crossfit 10:00-12:00). Si esta consulta devuelve
-- filas, el sábado tendrá DOS clases a la misma hora: es esperable con este
-- INSERT y es el punto que Jebbus tiene que aprobar (ver cabecera).
SELECT h.id, d.nombre, h.hora_inicio, h.hora_fin
FROM horarios h JOIN disciplinas d ON d.id = h.disciplina_id
WHERE h.tenant_id = 1 AND h.dia_semana = 5 AND h.activo
  AND h.disciplina_id <> 6
  AND '10:00'::time < h.hora_fin
  AND '12:00'::time > h.hora_inicio;

-- ── 4. CIERRE ────────────────────────────────────────────────────────────────
-- Primera versión: ROLLBACK (no cambia nada).
-- cambiar ROLLBACK por COMMIT solo después de revisar los SELECT de arriba.
ROLLBACK;

-- ── Comprobación final (después del ROLLBACK: sigue en 0) ────────────────────
SELECT 'final' AS momento, count(*) AS horarios_disciplina_6
FROM horarios WHERE tenant_id = 1 AND disciplina_id = 6;


-- =============================================================================
-- ALTERNATIVA B — NO PROBADA, NO EJECUTAR JUNTO CON LA ACCIÓN DE ARRIBA
-- =============================================================================
-- Si Jebbus confirma que el sábado de las 10:00 ES la Clase Intensiva (y no hay
-- una segunda clase de crossfit en paralelo), la corrección es re-apuntar la
-- plantilla existente a la disciplina 6 en vez de agregar una segunda:
--
--   BEGIN;
--   UPDATE horarios
--      SET disciplina_id = 6          -- la clase del sábado pasa a ser Intensiva
--    WHERE id = 205 AND tenant_id = 1 AND disciplina_id = 1;
--   -- OJO: las clases YA generadas del sábado siguen con disciplina_id = 1
--   -- (el generador copia la disciplina de la plantilla sólo al crear la clase).
--   -- El cupo vigente de 205 es 20.
--   ROLLBACK;   -- revisar, y recién entonces COMMIT
--
-- Esta variante NO se corrió en la rama de prueba (el pedido fue agregar la
-- plantilla faltante). Si se elige, probarla primero con BEGIN/ROLLBACK.
-- =============================================================================

