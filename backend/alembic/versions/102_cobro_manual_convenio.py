"""102 - descuento por convenio, valor cobrado de la suscripcion y cobro manual

Agrega:
  * `usuarios.descuento_convenio_pct` NUMERIC(7,4) NULL (0..100): porcentaje
    exacto del descuento por convenio. NULL = sin convenio.
  * `suscripciones.precio_pagado_clp` INTEGER NULL: valor realmente cobrado por
    el plan (NULL = usa `planes.precio_clp`; 0 = cortesia, no aporta al MRR).
  * `pagos.origen` VARCHAR(20) NOT NULL DEFAULT 'mercadopago' (`mercadopago` |
    `manual_admin`), `pagos.registrado_por` FK usuarios NULL,
    `pagos.precio_lista_clp` INTEGER NULL y `pagos.descuento_clp` INTEGER NULL.

Las columnas nacen NULL / con default: las filas existentes NO cambian de
comportamiento. Idempotente (IF NOT EXISTS) porque TEST se arma con
`create_all()` desde el modelo.

Revision ID: 102_cobro_manual_convenio
Revises: 101_planes_extendidos
Create Date: 2026-12-16
"""
from typing import Union

from alembic import op

revision: str = "102_cobro_manual_convenio"
down_revision: Union[str, None] = "101_planes_extendidos"
branch_labels: Union[str, None] = None
depends_on: Union[str, None] = None


def _agregar_check(nombre: str, tabla: str, expresion: str) -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint WHERE conname = '{nombre}'
            ) THEN
                ALTER TABLE {tabla} ADD CONSTRAINT {nombre} CHECK ({expresion});
            END IF;
        END $$;
        """
    )


def upgrade() -> None:
    op.execute(
        "ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS "
        "descuento_convenio_pct NUMERIC(7, 4) NULL")
    _agregar_check(
        "ck_usuarios_descuento_convenio_pct", "usuarios",
        "descuento_convenio_pct IS NULL OR "
        "(descuento_convenio_pct >= 0 AND descuento_convenio_pct <= 100)")

    op.execute(
        "ALTER TABLE suscripciones ADD COLUMN IF NOT EXISTS "
        "precio_pagado_clp INTEGER NULL")
    _agregar_check(
        "ck_suscripciones_precio_pagado_no_negativo", "suscripciones",
        "precio_pagado_clp IS NULL OR precio_pagado_clp >= 0")
    op.execute(
        "ALTER TABLE suscripciones ADD COLUMN IF NOT EXISTS "
        "idempotencia_carga VARCHAR(64) NULL")
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_suscripciones_idempotencia_carga "
        "ON suscripciones (tenant_id, idempotencia_carga) "
        "WHERE idempotencia_carga IS NOT NULL")

    op.execute(
        "ALTER TABLE pagos ADD COLUMN IF NOT EXISTS origen VARCHAR(20) "
        "NOT NULL DEFAULT 'mercadopago'")
    op.execute(
        "ALTER TABLE pagos ADD COLUMN IF NOT EXISTS registrado_por INTEGER "
        "REFERENCES usuarios(id) ON DELETE SET NULL")
    op.execute(
        "ALTER TABLE pagos ADD COLUMN IF NOT EXISTS precio_lista_clp INTEGER NULL")
    op.execute(
        "ALTER TABLE pagos ADD COLUMN IF NOT EXISTS descuento_clp INTEGER NULL")
    _agregar_check(
        "ck_pagos_origen", "pagos",
        "origen IN ('mercadopago', 'manual_admin')")
    _agregar_check(
        "ck_pagos_montos_descuento", "pagos",
        "(precio_lista_clp IS NULL OR precio_lista_clp >= 0) AND "
        "(descuento_clp IS NULL OR descuento_clp >= 0)")


def downgrade() -> None:
    op.execute("ALTER TABLE pagos DROP CONSTRAINT IF EXISTS ck_pagos_montos_descuento")
    op.execute("ALTER TABLE pagos DROP CONSTRAINT IF EXISTS ck_pagos_origen")
    op.execute("ALTER TABLE pagos DROP COLUMN IF EXISTS descuento_clp")
    op.execute("ALTER TABLE pagos DROP COLUMN IF EXISTS precio_lista_clp")
    op.execute("ALTER TABLE pagos DROP COLUMN IF EXISTS registrado_por")
    op.execute("ALTER TABLE pagos DROP COLUMN IF EXISTS origen")
    op.execute("DROP INDEX IF EXISTS uq_suscripciones_idempotencia_carga")
    op.execute(
        "ALTER TABLE suscripciones DROP CONSTRAINT IF EXISTS "
        "ck_suscripciones_precio_pagado_no_negativo")
    op.execute(
        "ALTER TABLE suscripciones DROP COLUMN IF EXISTS idempotencia_carga")
    op.execute("ALTER TABLE suscripciones DROP COLUMN IF EXISTS precio_pagado_clp")
    op.execute(
        "ALTER TABLE usuarios DROP CONSTRAINT IF EXISTS "
        "ck_usuarios_descuento_convenio_pct")
    op.execute("ALTER TABLE usuarios DROP COLUMN IF EXISTS descuento_convenio_pct")
