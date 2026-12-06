"""098 - suscripciones: next_payment_date, mp_payer_id y version

POR QUÉ EXISTE
El cobro recurrente de Mercado Pago necesita tres datos que hoy no tienen dónde
vivir en `suscripciones` (hallazgo #26 de la auditoría del recurrente, que quedó
bloqueado justamente porque necesitaba una migración):

* `next_payment_date`: cuándo MP va a cobrar de nuevo. Espejo INFORMATIVO de lo que
  dice MP (`auto_recurring`): no decide nada — la fecha real la manda MP en cada
  aviso y el acceso lo sigue dando `fecha_expiracion`.
* `mp_payer_id`: el id del pagador en MP (el alumno). Permite cruzar un aviso con la
  persona sin depender del correo ni del `mp_preapproval_id`.
* `version`: contador de versión de la fila (control de concurrencia / de qué
  versión del `preapproval` nació). `NOT NULL DEFAULT 0` para que las filas
  históricas queden en 0 sin backfill ni ventana de nulos.

Ninguna cambia reglas de negocio: son columnas nuevas que el código todavía NO lee.
`MP_SUSCRIPCION_RECURRENTE_HABILITADA` sigue en false: esto sólo prepara el esquema.

NULLABLE: `next_payment_date` y `mp_payer_id` nacen NULL (no hay dato para las filas
viejas ni para las compras manuales, que nunca pasan por MP).

Revision ID: 098_suscripcion_campos_nuevos
Revises: 097_baja_programada
Create Date: 2026-12-05
"""
import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "098_suscripcion_campos_nuevos"
down_revision: str | None = "097_baja_programada"
branch_labels = None
depends_on = None

TABLA = "suscripciones"
# (nombre, tipo, kwargs) en el orden en que `upgrade` las agrega; el downgrade las
# elimina en orden INVERSO. Los tipos son los mismos que declara el modelo
# (`app/models/suscripcion.py`): TIMESTAMP(tz) como `fecha_expiracion`, String(64)
# como `mp_preapproval_id`, Integer con default 0 en la base.
COLUMNAS = (
    ("next_payment_date", sa.TIMESTAMP(timezone=True), {"nullable": True}),
    ("mp_payer_id", sa.String(length=64), {"nullable": True}),
    ("version", sa.Integer(), {"nullable": False, "server_default": sa.text("0")}),
)


def _tablas() -> set:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columnas(tabla: str) -> set:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(tabla)}


def upgrade() -> None:
    """Agrega las tres columnas si faltan (idempotente: el seed de TEST usa create_all)."""
    if TABLA not in _tablas():
        return
    existentes = _columnas(TABLA)
    for nombre, tipo, kwargs in COLUMNAS:
        if nombre in existentes:
            continue
        op.add_column(TABLA, sa.Column(nombre, tipo, **kwargs))


def downgrade() -> None:
    """Elimina las columnas en orden INVERSO al de `upgrade`."""
    if TABLA not in _tablas():
        return
    existentes = _columnas(TABLA)
    for nombre, _tipo, _kwargs in reversed(COLUMNAS):
        if nombre in existentes:
            op.drop_column(TABLA, nombre)
