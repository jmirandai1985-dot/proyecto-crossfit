"""101 - planes extendidos: periodo_meses en planes y recarga en suscripciones

Agrega lo mínimo para los planes extendidos (trimestral / semestral / anual):

  * `planes.periodo_meses` (INTEGER NULL): NULL = plan normal; 3, 6 o 12 = plan
    extendido. El plan base se sigue referenciando con `plan_referencia_id`.
  * `suscripciones.proxima_recarga` (TIMESTAMPTZ NULL): inicio del próximo ciclo
    de 30 días (00:00 hora de Chile). NULL en planes normales.
  * `suscripciones.recargas_pendientes` (INTEGER NULL): ciclos que faltan por
    recargar (`periodo_meses - 1`). NULL en planes normales.
  * Índice único parcial `uq_planes_extendidos_activo`: un solo plan extendido
    activo por (tenant, plan base, periodo). Excluye `periodo_meses IS NULL`.

Las tres columnas nacen NULL: los planes y suscripciones existentes NO cambian
de comportamiento. Idempotente (IF NOT EXISTS) porque TEST se arma con
`create_all()` desde el modelo.

Revision ID: 101_planes_extendidos
Revises: 100_origen_adquisicion
Create Date: 2026-12-16
"""
from typing import Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "101_planes_extendidos"
down_revision: Union[str, None] = "100_origen_adquisicion"
branch_labels: Union[str, None] = None
depends_on: Union[str, None] = None

INDICE = "uq_planes_extendidos_activo"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE planes ADD COLUMN IF NOT EXISTS periodo_meses INTEGER NULL")
    op.execute(
        "ALTER TABLE suscripciones ADD COLUMN IF NOT EXISTS proxima_recarga "
        "TIMESTAMPTZ NULL")
    op.execute(
        "ALTER TABLE suscripciones ADD COLUMN IF NOT EXISTS "
        "recargas_pendientes INTEGER NULL")
    op.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {INDICE} ON planes "
        "(tenant_id, plan_referencia_id, periodo_meses) "
        "WHERE periodo_meses IS NOT NULL AND activo")


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {INDICE}")
    op.execute(
        "ALTER TABLE suscripciones DROP COLUMN IF EXISTS recargas_pendientes")
    op.execute(
        "ALTER TABLE suscripciones DROP COLUMN IF EXISTS proxima_recarga")
    op.execute("ALTER TABLE planes DROP COLUMN IF EXISTS periodo_meses")
