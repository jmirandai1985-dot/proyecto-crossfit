"""104 - contenido (asunto y cuerpo HTML) de los correos enviados

Agrega a `notificaciones_enviadas` las columnas nullable `asunto` (VARCHAR(500))
y `cuerpo_html` (TEXT): desde 2026-12-18 cada envío registrado guarda el correo
completo para poder verlo en /admin/notificaciones tal como salió.

Las filas anteriores quedan con las dos columnas en NULL (la pantalla muestra
"Contenido no disponible"). Idempotente (IF NOT EXISTS) porque TEST se arma con
`create_all()` desde el modelo.

Revision ID: 104_notificacion_contenido
Revises: 103_planes_disciplina
Create Date: 2026-12-18
"""
from typing import Union

from alembic import op

revision: str = "104_notificacion_contenido"
down_revision: Union[str, None] = "103_planes_disciplina"
branch_labels: Union[str, None] = None
depends_on: Union[str, None] = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE notificaciones_enviadas "
        "ADD COLUMN IF NOT EXISTS asunto VARCHAR(500) NULL")
    op.execute(
        "ALTER TABLE notificaciones_enviadas "
        "ADD COLUMN IF NOT EXISTS cuerpo_html TEXT NULL")


def downgrade() -> None:
    op.execute("ALTER TABLE notificaciones_enviadas DROP COLUMN IF EXISTS cuerpo_html")
    op.execute("ALTER TABLE notificaciones_enviadas DROP COLUMN IF EXISTS asunto")
