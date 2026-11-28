"""095 - candidatos_boxmagic.origen ('boxmagic' | 'manual')

Agrega la columna `origen` al padrón de migración para distinguir las filas que
vienen del Excel de BoxMagic de las que un admin carga a mano desde el panel de
Activación ("+ Agregar alumno").

`server_default='boxmagic'` deja las filas históricas marcadas correctamente sin
backfill aparte, y el importador no tiene que escribir la columna.

Revision ID: 095_candidato_origen
Revises: 094_clases_horario_fecha_unica
Create Date: 2026-11-28
"""
from typing import Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "095_candidato_origen"
down_revision: Union[str, None] = "094_clases_horario_fecha_unica"
branch_labels: Union[str, None] = None
depends_on: Union[str, None] = None

TABLA = "candidatos_boxmagic"
COLUMNA = "origen"


def upgrade() -> None:
    # Idempotente: si el entorno ya tiene la columna (p. ej. TEST armado con
    # `create_all()` desde el modelo), no falla.
    op.execute(
        f"ALTER TABLE {TABLA} ADD COLUMN IF NOT EXISTS {COLUMNA} "
        "VARCHAR(20) NOT NULL DEFAULT 'boxmagic'"
    )


def downgrade() -> None:
    op.execute(f"ALTER TABLE {TABLA} DROP COLUMN IF EXISTS {COLUMNA}")
