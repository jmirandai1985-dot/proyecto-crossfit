"""107 - ofertas de plan (promociones por oferta): tabla `ofertas_plan` + `planes.solo_oferta`

Agrega:
  * `planes.solo_oferta` (BOOLEAN NOT NULL DEFAULT false): el plan es una PROMO.
    En `GET /planes` y en `GET /planes/{id}` lo ve UNICAMENTE el alumno que tiene
    una oferta PENDIENTE de ese plan en su box; el resto de los alumnos y
    cualquier listado publico no lo ven. El staff ve todo.
  * tabla `ofertas_plan`: la oferta de un plan promo a UN alumno. Columnas:
    alumno, plan, estado (`pendiente` | `pagada` | `anulada`), quien la creo,
    quien la anulo, el aviso de la campana que origino (`notificacion_id`),
    `pagada_en`, `anulada_en` y fechas de control.
  * indice unico PARCIAL `uq_ofertas_plan_pendiente_por_alumno_plan`
    (tenant_id, alumno_id, plan_id) WHERE estado = 'pendiente': un alumno no
    puede tener dos veces la MISMA oferta pendiente.
  * indices por (tenant_id, estado), por (alumno_id) y por (plan_id).

El tipo de aviso de la campana que usa el servicio es `'oferta_plan'`
(11 caracteres: entra en el VARCHAR(20) de `notificaciones.tipo`).

Idempotente (IF NOT EXISTS) porque TEST se arma con `create_all()` desde los
modelos. NO borra datos. El downgrade suelta la tabla nueva y quita la columna
SOLO si ningun plan quedo marcado como `solo_oferta` (si los hay, se conserva
para no perder que planes eran promociones).

Revision ID: 107_ofertas_plan
Revises: 106_pagos_diferidos
Create Date: 2026-12-26
"""
from typing import Union

from alembic import op

revision: str = "107_ofertas_plan"
down_revision: Union[str, None] = "106_pagos_diferidos"
branch_labels: Union[str, None] = None
depends_on: Union[str, None] = None

INDICE_PENDIENTE = "uq_ofertas_plan_pendiente_por_alumno_plan"
PREDICADO_PENDIENTE = "estado = 'pendiente'"


def upgrade() -> None:
    # `solo_oferta`: las filas existentes quedan en `false` (plan normal).
    op.execute(
        "ALTER TABLE planes ADD COLUMN IF NOT EXISTS solo_oferta "
        "BOOLEAN NOT NULL DEFAULT false")

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS ofertas_plan (
            id SERIAL PRIMARY KEY,
            tenant_id INTEGER NOT NULL
                REFERENCES tenants(id) ON DELETE CASCADE,
            alumno_id INTEGER NOT NULL
                REFERENCES usuarios(id) ON DELETE CASCADE,
            plan_id INTEGER NOT NULL
                REFERENCES planes(id) ON DELETE CASCADE,
            estado VARCHAR(20) NOT NULL DEFAULT 'pendiente',
            creado_por INTEGER NULL
                REFERENCES usuarios(id) ON DELETE SET NULL,
            anulado_por INTEGER NULL
                REFERENCES usuarios(id) ON DELETE SET NULL,
            notificacion_id INTEGER NULL
                REFERENCES notificaciones(id) ON DELETE SET NULL,
            pagada_en TIMESTAMPTZ NULL,
            anulada_en TIMESTAMPTZ NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_ofertas_plan_estado CHECK (
                estado IN ('pendiente', 'pagada', 'anulada'))
        )
        """
    )
    op.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {INDICE_PENDIENTE} "
        f"ON ofertas_plan (tenant_id, alumno_id, plan_id) "
        f"WHERE {PREDICADO_PENDIENTE}")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ofertas_plan_tenant_estado "
        "ON ofertas_plan (tenant_id, estado)")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ofertas_plan_alumno "
        "ON ofertas_plan (alumno_id)")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ofertas_plan_plan "
        "ON ofertas_plan (plan_id)")


def downgrade() -> None:
    # La tabla nueva se va (con sus indices). Antes se sueltan las FK que
    # apuntan a `notificaciones`/`usuarios`: van con ON DELETE SET NULL, asi que
    # el DROP TABLE no rompe nada.
    op.execute("DROP TABLE IF EXISTS ofertas_plan")
    # La columna se quita SOLO si ningun plan quedo como promo: si los hay, se
    # conserva (perder que planes eran `solo_oferta` seria perder datos).
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM planes WHERE solo_oferta IS TRUE) THEN
                ALTER TABLE planes DROP COLUMN IF EXISTS solo_oferta;
            END IF;
        END $$;
        """
    )
