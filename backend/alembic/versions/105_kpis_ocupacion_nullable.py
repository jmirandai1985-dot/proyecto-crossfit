"""105 - KPIs diario/mensual: ocupación y asistencia aceptan NULL

Decisión 5 de la auditoría de cifras: `daily_kpis.ocupacion_promedio`,
`monthly_kpis.ocupacion_promedio` y `monthly_kpis.asistencia_promedio` deben
guardar NULL cuando no hay datos de asistencia (en vez del 0% falso).

No hace backfill: las filas históricas conservan su valor. Idempotente
(DROP NOT NULL no falla si la columna ya es nullable).

Revision ID: 105_kpis_ocupacion_nullable
Revises: 104_notificacion_contenido
Create Date: 2026-12-19
"""
from typing import Union

from alembic import op

revision: str = "105_kpis_ocupacion_nullable"
down_revision: Union[str, None] = "104_notificacion_contenido"
branch_labels: Union[str, None] = None
depends_on: Union[str, None] = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE daily_kpis "
        "ALTER COLUMN ocupacion_promedio DROP NOT NULL")
    op.execute(
        "ALTER TABLE monthly_kpis "
        "ALTER COLUMN ocupacion_promedio DROP NOT NULL")
    op.execute(
        "ALTER TABLE monthly_kpis "
        "ALTER COLUMN asistencia_promedio DROP NOT NULL")


def downgrade() -> None:
    op.execute("UPDATE daily_kpis SET ocupacion_promedio = 0 "
               "WHERE ocupacion_promedio IS NULL")
    op.execute("UPDATE monthly_kpis SET ocupacion_promedio = 0 "
               "WHERE ocupacion_promedio IS NULL")
    op.execute("UPDATE monthly_kpis SET asistencia_promedio = 0 "
               "WHERE asistencia_promedio IS NULL")
    op.execute(
        "ALTER TABLE daily_kpis "
        "ALTER COLUMN ocupacion_promedio SET NOT NULL")
    op.execute(
        "ALTER TABLE monthly_kpis "
        "ALTER COLUMN ocupacion_promedio SET NOT NULL")
    op.execute(
        "ALTER TABLE monthly_kpis "
        "ALTER COLUMN asistencia_promedio SET NOT NULL")
