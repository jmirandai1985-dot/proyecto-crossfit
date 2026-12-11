"""100 - usuarios: origen de adquisición del alumno nuevo (landing pública)

Agrega tres columnas NULLABLE e INMUTABLES a `usuarios` (se escriben una sola vez
al registrarse) y un índice para las métricas "alumnos nuevos por origen":

  * origen_adquisicion VARCHAR(20): 'migracion'|'instagram'|'facebook'|'referido'|'directo'
  * canal_entrada      VARCHAR(20): 'instagram'|'facebook'|'directo'
  * campana            VARCHAR(60): texto corto opcional (ej. promo-diciembre)

BACKFILL: todos los alumnos EXISTENTES (rol='alumno') quedan con
`origen_adquisicion='migracion'` (no son "nuevos" en los KPIs). Los que NO son
alumnos (admin/coach) quedan en NULL.

Idempotente (IF NOT EXISTS / IF EXISTS): el entorno de TEST se arma con
`create_all()` desde el modelo, así que correr el upgrade sobre una base que ya
tiene las columnas no falla.

Revision ID: 100_origen_adquisicion
Revises: 099_certificado_estado
Create Date: 2026-12-21
"""
from typing import Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "100_origen_adquisicion"
down_revision: Union[str, None] = "099_certificado_estado"
branch_labels: Union[str, None] = None
depends_on: Union[str, None] = None

TABLA = "usuarios"
INDICE = "ix_usuarios_tenant_origen_adquisicion"
COLUMNAS = {
    "origen_adquisicion": "VARCHAR(20)",
    "canal_entrada": "VARCHAR(20)",
    "campana": "VARCHAR(60)",
}


def upgrade() -> None:
    for columna, tipo in COLUMNAS.items():
        op.execute(
            f"ALTER TABLE {TABLA} ADD COLUMN IF NOT EXISTS {columna} {tipo} NULL")
    op.execute(
        f"CREATE INDEX IF NOT EXISTS {INDICE} "
        f"ON {TABLA} (tenant_id, origen_adquisicion)")
    # Backfill: los alumnos históricos no son "nuevos" -> 'migracion'.
    # `rol` es el enum nativo `rol_usuario`; comparar contra el label funciona.
    op.execute(
        f"UPDATE {TABLA} SET origen_adquisicion = 'migracion' "
        f"WHERE rol = 'alumno' AND origen_adquisicion IS NULL")


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {INDICE}")
    for columna in COLUMNAS:
        op.execute(f"ALTER TABLE {TABLA} DROP COLUMN IF EXISTS {columna}")
