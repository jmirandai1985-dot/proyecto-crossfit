"""112 - `suscripciones.clases_extra_mes`: clases extra por mes por suscripción

El admin puede regalarle clases extra a UNA suscripción con cupo (p. ej. Gorila
12 Clases semestral + 4 extra = 16 por mes) sin cambiarle el plan (sigue siendo
el que pagó). `creditos_totales` sigue siendo el cupo del PLAN; el cupo mensual
efectivo es `creditos_totales + clases_extra_mes` y la recarga automática lo
aplica en cada ciclo. La columna NO se hereda: nace en 0 en toda suscripción
nueva.

Entero, NOT NULL, `server_default 0` (backfill implícito para las filas
existentes). Rango 0..20 validado en backend y frontend.

Reversible: el downgrade elimina la columna.

Revision ID: 112_suscripcion_clases_extra
Revises: 111_notificaciones_tipo_60
Create Date: 2026-12-28
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
# ⚠️ ≤32 caracteres (alembic_version.version_num es VARCHAR(32)).
revision: str = "112_suscripcion_clases_extra"
down_revision: Union[str, None] = "111_notificaciones_tipo_60"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TABLA = "suscripciones"
COLUMNA = "clases_extra_mes"


def upgrade() -> None:
    op.add_column(
        TABLA,
        sa.Column(COLUMNA, sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column(TABLA, COLUMNA)
