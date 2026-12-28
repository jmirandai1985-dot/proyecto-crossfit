"""111 - `notificaciones.tipo` a VARCHAR(60): las alertas de cobro entran en la columna

Las alertas al admin de `services/pagos.py` (`_alertar_admins`) usan tipos como
`pago_aprobado_solicitud_rechazada` (33 caracteres), `pago_monto_no_coincide` (22),
`pago_aprobado_sin_plan` (22), `pago_bazar_sin_pedido` (21) y
`pago_bazar_pedido_vencido` (25). La columna era `VARCHAR(20)` (lo mismo que decia
`app/models/notificacion.py`), asi que el INSERT fallaba con
"value too long for type character varying(20)" y la alerta NUNCA llegaba al admin:
un pago aprobado sobre una solicitud expirada o rechazada quedaba sin plan y sin
aviso (y el rollback del aviso fallido deshacia el `UPDATE pagos` a `aprobado`).

Se ensancha a `VARCHAR(60)` — mismo criterio que la 015 con
`notificaciones_enviadas.tipo`. `mensaje` es `TEXT`: los mensajes nuevos no tienen
tope y no se tocan.

Reversible: el downgrade vuelve a `VARCHAR(20)`. Si existieran filas con tipos de
mas de 20 caracteres el downgrade falla a proposito (no se truncan datos).

Revision ID: 111_notificaciones_tipo_60
Revises: 110_suscripcion_anulada
Create Date: 2026-12-28
"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
# ⚠️ ≤32 caracteres (alembic_version.version_num es VARCHAR(32)).
revision: str = "111_notificaciones_tipo_60"
down_revision: Union[str, None] = "110_suscripcion_anulada"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TABLA = "notificaciones"
COLUMNA = "tipo"
LARGO_NUEVO = 60
LARGO_ANTERIOR = 20


def upgrade() -> None:
    op.execute(
        f"ALTER TABLE {TABLA} ALTER COLUMN {COLUMNA} TYPE VARCHAR({LARGO_NUEVO})")


def downgrade() -> None:
    op.execute(
        f"ALTER TABLE {TABLA} ALTER COLUMN {COLUMNA} TYPE VARCHAR({LARGO_ANTERIOR})")
