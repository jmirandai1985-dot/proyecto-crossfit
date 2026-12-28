"""110 - "Anular plan" desde la ficha: estado `anulada` y su trazabilidad

Agrega lo necesario para que el admin pueda ANULAR un plan desde la ficha del
alumno (anulacion definitiva; NO existe restaurar):

1. `estado_suscripcion` suma el label **`anulada`** (ALTER TYPE ADD VALUE, sin
   recrear el tipo). Va en `shared/estados.ESTADOS_SUSCRIPCION_NUNCA_VIGENTES`:
   una anulada nunca cuenta (no suma MRR/retencion, no da acceso, no es plan
   futuro al cargar otro plan).
2. `suscripciones` suma la trazabilidad de la anulacion (las 4 NULLABLE; las
   filas existentes quedan en NULL, sin backfill):
     * `anulada_en`              TIMESTAMPTZ  (cuando se anulo)
     * `anulada_por`             INTEGER FK usuarios(id) ON DELETE SET NULL
     * `motivo_anulacion`        VARCHAR(20)  (plan_equivocado | alumno_equivocado
                                              | fecha_equivocada | otro)
     * `motivo_anulacion_texto`  VARCHAR(300) (texto libre SOLO con `otro`)
   NO se toca ninguna tabla de plata: `pagos`, `transacciones_financieras`,
   `suscripciones.pago_id` y `precio_pagado_clp` quedan intactos.
3. El indice unico parcial `uq_reservas_clase_alumno_viva` se recrea con el
   predicado que suma `cancelada_por_anulacion` a los estados cancelados (mismo
   patron que la 093 con `cancelada_por_suspension`): una reserva cancelada por
   la anulacion deja de contar como VIVA y el alumno puede volver a reservar esa
   clase (y `create_all` en TEST queda igual que PROD).

Idempotente: `ADD VALUE IF NOT EXISTS`, `ADD COLUMN IF NOT EXISTS` y el indice
se recrea con `DROP INDEX CONCURRENTLY IF EXISTS` + `CREATE UNIQUE INDEX
CONCURRENTLY` dentro de `autocommit_block()` (CONCURRENTLY no corre en
transaccion). El downgrade suelta las 4 columnas y restaura el indice de la 093;
el label `anulada` NO se quita (Postgres no permite borrar un valor de un enum).

Revision ID: 110_suscripcion_anulada
Revises: 109_usuarios_creado_por
Create Date: 2026-12-28
"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
# ⚠️ ≤32 caracteres (alembic_version.version_num es VARCHAR(32)).
revision: str = "110_suscripcion_anulada"
down_revision: Union[str, None] = "109_usuarios_creado_por"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TABLA_RESERVAS = "reservas"
INDICE = "uq_reservas_clase_alumno_viva"
COLUMNAS_INDICE = "clase_id, alumno_id"

# Espejo del predicado de la 093 (contrato congelado de esa migracion).
ESTADOS_CANCELADA_093 = ("cancelled", "cancelada", "cancelada_por_suspension")
# Espejo de `shared.estados.ESTADOS_CANCELADA`: suma la anulacion del plan.
ESTADOS_CANCELADA = ESTADOS_CANCELADA_093 + ("cancelada_por_anulacion",)


def _predicado(estados: tuple) -> str:
    return "estado NOT IN ({})".format(", ".join(f"'{e}'" for e in estados))


PREDICADO_093 = _predicado(ESTADOS_CANCELADA_093)
PREDICADO = _predicado(ESTADOS_CANCELADA)


def _recrear_indice(predicado: str) -> None:
    """DROP + CREATE del indice fuera de transaccion (lo exige CONCURRENTLY)."""
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDICE}")
        op.execute(
            f"CREATE UNIQUE INDEX CONCURRENTLY {INDICE} "
            f"ON {TABLA_RESERVAS} ({COLUMNAS_INDICE}) WHERE {predicado}"
        )


def upgrade() -> None:
    # ── 1. Estado nuevo `anulada` (va primero: cualquier UPDATE lo necesita) ──
    # Autocommit block: el label nuevo queda confirmado antes de usarlo.
    with op.get_context().autocommit_block():
        op.execute(
            "ALTER TYPE estado_suscripcion ADD VALUE IF NOT EXISTS 'anulada'")

    # ── 2. Trazabilidad de la anulacion (sin backfill) ────────────────────────
    op.execute(
        "ALTER TABLE suscripciones "
        "ADD COLUMN IF NOT EXISTS anulada_en TIMESTAMPTZ NULL")
    op.execute(
        "ALTER TABLE suscripciones "
        "ADD COLUMN IF NOT EXISTS anulada_por INTEGER NULL "
        "REFERENCES usuarios(id) ON DELETE SET NULL")
    op.execute(
        "ALTER TABLE suscripciones "
        "ADD COLUMN IF NOT EXISTS motivo_anulacion VARCHAR(20) NULL")
    op.execute(
        "ALTER TABLE suscripciones "
        "ADD COLUMN IF NOT EXISTS motivo_anulacion_texto VARCHAR(300) NULL")

    # ── 3. La reserva cancelada por anulacion libera el cupo (indice parcial) ──
    _recrear_indice(PREDICADO)


def downgrade() -> None:
    # Vuelve el indice al predicado de la 093 (las reservas canceladas por
    # anulacion NO se reactivan: volver a crearlas recrearia lo que se anulo).
    _recrear_indice(PREDICADO_093)
    op.execute("ALTER TABLE suscripciones DROP COLUMN IF EXISTS motivo_anulacion_texto")
    op.execute("ALTER TABLE suscripciones DROP COLUMN IF EXISTS motivo_anulacion")
    op.execute("ALTER TABLE suscripciones DROP COLUMN IF EXISTS anulada_por")
    op.execute("ALTER TABLE suscripciones DROP COLUMN IF EXISTS anulada_en")
    # ⚠️ El label `anulada` NO se elimina: Postgres no permite quitar un valor de
    # un enum. Queda como un label sin filas, inofensivo.
