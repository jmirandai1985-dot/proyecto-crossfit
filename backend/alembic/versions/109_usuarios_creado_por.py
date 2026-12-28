"""109 - usuarios.creado_por: quien dio de alta al usuario desde el panel

El alta de un alumno hecha por un administrador (`POST /api/v1/usuarios/`) no
guardaba QUIEN lo creo. Esta migracion agrega `usuarios.creado_por`, una FK a
la MISMA tabla (`usuarios.id`) con `ON DELETE SET NULL`: si el administrador se
borra, la fila del alumno sigue existiendo (solo pierde la marca de autoria).

Que NO hace: no borra ni rellena datos. Los usuarios que ya existian (altas del
panel anteriores a esta columna, y los registros publicos del alumno) quedan con
`creado_por = NULL`; el campo es opcional en la respuesta de la API.

Idempotente: `ADD COLUMN IF NOT EXISTS` (en TEST el esquema tambien se arma con
`create_all` desde el modelo, asi que la columna puede existir de antes). El
downgrade suelta la columna si existe.

Revision ID: 109_usuarios_creado_por
Revises: 108_pagos_monto_cero
Create Date: 2026-12-28
"""
from typing import Union

from alembic import op

revision: str = "109_usuarios_creado_por"
down_revision: Union[str, None] = "108_pagos_monto_cero"
branch_labels: Union[str, None] = None
depends_on: Union[str, None] = None


def upgrade() -> None:
    # FK a la MISMA tabla (usuarios.id). NULL = sin registro de autoria.
    op.execute(
        "ALTER TABLE usuarios "
        "ADD COLUMN IF NOT EXISTS creado_por INTEGER NULL "
        "REFERENCES usuarios(id) ON DELETE SET NULL"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE usuarios DROP COLUMN IF EXISTS creado_por")
