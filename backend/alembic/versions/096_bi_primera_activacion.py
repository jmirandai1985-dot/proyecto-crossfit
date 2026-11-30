"""096 - configuracion_negocio.bi_primera_activacion_en (bloqueo de BI)

Agrega la fecha de la PRIMERA activación real de un alumno del padrón BoxMagic
(link `POST /api/v1/migracion-boxmagic/activacion/completar`). Inteligencia de
Negocio queda bloqueada 6 meses desde ese hito; la columna se escribe UNA sola
vez (idempotente) y su ausencia significa "sin activaciones".

Nullable y sin default: no hay backfill. Un box que nunca activó queda en NULL
(= BI bloqueada con motivo 'sin_activaciones' y sin fecha de desbloqueo).

Revision ID: 096_bi_primera_activacion
Revises: 095_candidato_origen
Create Date: 2026-12-01
"""

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "096_bi_primera_activacion"
down_revision: str | None = "095_candidato_origen"
branch_labels = None
depends_on = None

TABLA = "configuracion_negocio"
COLUMNA = "bi_primera_activacion_en"


def _tablas() -> set:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columnas(tabla: str) -> set:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(tabla)}


def upgrade() -> None:
    """Agrega la columna si falta (idempotente si el esquema ya la tiene)."""
    if TABLA not in _tablas():
        return
    if COLUMNA in _columnas(TABLA):
        return
    op.add_column(
        TABLA,
        sa.Column(COLUMNA, sa.TIMESTAMP(timezone=True), nullable=True),
    )


def downgrade() -> None:
    if TABLA in _tablas() and COLUMNA in _columnas(TABLA):
        op.drop_column(TABLA, COLUMNA)
