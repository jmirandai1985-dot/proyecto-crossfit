"""097 - usuarios.baja_programada_en (baja diferida al vencer el plan)

POR QUÉ EXISTE
Al dar de baja a un alumno con plan vigente, el box decidió NO cortarle el acceso en
el acto: conserva lo que ya pagó (login, reservas y clases hasta `fecha_expiracion`)
y recién cuando ese día pasa el sistema lo deja `estado='baja'`.

`NULL` = "sin baja programada" (todo el padrón actual; sin default ni backfill).
Cuando el admin da de baja a un ALUMNO con una suscripción que DA ACCESO hoy, el
endpoint escribe acá la `fecha_expiracion` de la más lejana (su último día pagado) y
NO toca `estado` ni `activo`. El job diario
(`maintenance/ejecutar_bajas_programadas.py`) pasa a `estado='baja'` + `activo=False`
cuando `dia_chile(baja_programada_en) < hoy` (mismo criterio que `marcar_plan_vencido`:
el día vale completo, hora de Chile). Coach/staff siguen con baja inmediata.

Sin índice: lo escanea el job una vez por día y el filtro
(`baja_programada_en IS NOT NULL`) es diminuto; si crece, se agrega un índice parcial
después.

Revision ID: 097_baja_programada
Revises: 096_bi_primera_activacion
Create Date: 2026-04-12
"""
import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "097_baja_programada"
down_revision: str | None = "096_bi_primera_activacion"
branch_labels = None
depends_on = None

TABLA = "usuarios"
COLUMNA = "baja_programada_en"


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
