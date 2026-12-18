"""103 - planes con restricción por disciplina

Agrega `planes.disciplina_id` (FK a `disciplinas.id`, ON DELETE SET NULL):
NULL = el plan permite reservar cualquier disciplina (comportamiento actual);
un id = el plan sólo permite reservar clases de esa disciplina.

Los planes existentes quedan con NULL, así que no cambian de comportamiento.
No crea disciplinas ni siembra planes: "Open" y "Musculación" los crea el
admin desde la pestaña "Otros planes". Idempotente (IF NOT EXISTS) porque TEST
se arma con `create_all()` desde el modelo.

Revision ID: 103_planes_disciplina
Revises: 102_cobro_manual_convenio
Create Date: 2026-12-16
"""
from typing import Union

from alembic import op

revision: str = "103_planes_disciplina"
down_revision: Union[str, None] = "102_cobro_manual_convenio"
branch_labels: Union[str, None] = None
depends_on: Union[str, None] = None

FK = "fk_planes_disciplina_id"
INDICE = "ix_planes_disciplina_id"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE planes ADD COLUMN IF NOT EXISTS disciplina_id INTEGER NULL")
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint WHERE conname = '{FK}'
            ) THEN
                ALTER TABLE planes ADD CONSTRAINT {FK}
                    FOREIGN KEY (disciplina_id) REFERENCES disciplinas(id)
                    ON DELETE SET NULL;
            END IF;
        END $$;
        """
    )
    op.execute(
        f"CREATE INDEX IF NOT EXISTS {INDICE} ON planes (disciplina_id)")


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {INDICE}")
    op.execute(f"ALTER TABLE planes DROP CONSTRAINT IF EXISTS {FK}")
    op.execute("ALTER TABLE planes DROP COLUMN IF EXISTS disciplina_id")
