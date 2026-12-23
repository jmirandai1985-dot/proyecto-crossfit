"""106 - planes diferidos ("paga despues"): tabla `pagos_diferidos` + concepto nuevo

Agrega:
  * tabla `pagos_diferidos`: la DEUDA de un plan cargado con el medio
    `paga_despues` (el plan queda ACTIVO, el ingreso se registra recien al
    pagar). Columnas: alumno, suscripcion, plan, monto, fecha de pago acordada,
    estado (`pendiente` | `en_revision` | `pagado` | `anulado`), quien cargo el
    plan, comprobante privado, el `Pago` que la cerro, quien aprobo y el ultimo
    dia en que se le mostro el aviso al alumno.
  * indice unico PARCIAL `uq_pagos_diferidos_abierta_por_alumno`
    (tenant_id, alumno_id) WHERE estado IN ('pendiente', 'en_revision'): un
    alumno solo puede tener UNA deuda abierta a la vez.
  * indices por (tenant_id, estado) y por (alumno_id).
  * `pagos.ck_pagos_concepto` suma `pago_diferido` (el saldo se paga con un
    `Pago` de ese concepto, tanto por tarjeta como en la aprobacion manual).

Idempotente (IF NOT EXISTS / chequeo de pg_constraint) porque TEST se arma con
`create_all()` desde el modelo. NO borra datos. El downgrade revierte todo:
suelta la tabla nueva y devuelve `ck_pagos_concepto` a su lista anterior SOLO si
no quedo ninguna fila con `concepto = 'pago_diferido'` (si las hay, se deja el
CHECK amplio para no romper datos existentes).

Revision ID: 106_pagos_diferidos
Revises: 105_kpis_ocupacion_nullable
Create Date: 2026-12-23
"""
from typing import Union

from alembic import op

revision: str = "106_pagos_diferidos"
down_revision: Union[str, None] = "105_kpis_ocupacion_nullable"
branch_labels: Union[str, None] = None
depends_on: Union[str, None] = None

INDICE_ABIERTA = "uq_pagos_diferidos_abierta_por_alumno"
PREDICADO_ABIERTA = "estado IN ('pendiente', 'en_revision')"
CHECK_CONCEPTO_NUEVO = (
    "concepto IN ('membresia', 'bazar', 'emergencia', 'pago_diferido')")
CHECK_CONCEPTO_ANTERIOR = (
    "concepto IN ('membresia', 'bazar', 'emergencia')")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS pagos_diferidos (
            id SERIAL PRIMARY KEY,
            tenant_id INTEGER NOT NULL
                REFERENCES tenants(id) ON DELETE CASCADE,
            alumno_id INTEGER NOT NULL
                REFERENCES usuarios(id) ON DELETE CASCADE,
            suscripcion_id INTEGER NOT NULL
                REFERENCES suscripciones(id) ON DELETE CASCADE,
            plan_id INTEGER NOT NULL
                REFERENCES planes(id) ON DELETE CASCADE,
            monto_clp INTEGER NOT NULL,
            fecha_pago DATE NOT NULL,
            estado VARCHAR(20) NOT NULL DEFAULT 'pendiente',
            creado_por INTEGER NULL
                REFERENCES usuarios(id) ON DELETE SET NULL,
            voucher_url TEXT NULL,
            voucher_subido_en TIMESTAMPTZ NULL,
            comentario_admin VARCHAR(500) NULL,
            pago_id INTEGER NULL
                REFERENCES pagos(id) ON DELETE SET NULL,
            pagado_en TIMESTAMPTZ NULL,
            aprobado_por INTEGER NULL
                REFERENCES usuarios(id) ON DELETE SET NULL,
            ultimo_aviso_fecha DATE NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_pagos_diferidos_estado CHECK (
                estado IN ('pendiente', 'en_revision', 'pagado', 'anulado')),
            CONSTRAINT ck_pagos_diferidos_monto_positivo CHECK (monto_clp > 0)
        )
        """
    )
    op.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {INDICE_ABIERTA} "
        f"ON pagos_diferidos (tenant_id, alumno_id) "
        f"WHERE {PREDICADO_ABIERTA}")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_pagos_diferidos_tenant_estado "
        "ON pagos_diferidos (tenant_id, estado)")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_pagos_diferidos_alumno "
        "ON pagos_diferidos (alumno_id)")

    # `pagos.concepto` suma el nuevo concepto. DROP + ADD (el CHECK no tiene
    # `IF NOT EXISTS`): las filas existentes siguen cumpliendo la lista nueva.
    op.execute("ALTER TABLE pagos DROP CONSTRAINT IF EXISTS ck_pagos_concepto")
    op.execute(
        "ALTER TABLE pagos ADD CONSTRAINT ck_pagos_concepto "
        f"CHECK ({CHECK_CONCEPTO_NUEVO})")


def downgrade() -> None:
    # El CHECK se devuelve a la lista anterior SOLO si ninguna fila usa el
    # concepto nuevo: si las hay, se deja el amplio (no se rompen datos).
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pagos WHERE concepto = 'pago_diferido'
            ) THEN
                ALTER TABLE pagos DROP CONSTRAINT IF EXISTS ck_pagos_concepto;
                ALTER TABLE pagos ADD CONSTRAINT ck_pagos_concepto
                    CHECK ({CHECK_CONCEPTO_ANTERIOR});
            END IF;
        END $$;
        """
    )
    op.execute("DROP INDEX IF EXISTS ix_pagos_diferidos_alumno")
    op.execute("DROP INDEX IF EXISTS ix_pagos_diferidos_tenant_estado")
    op.execute(f"DROP INDEX IF EXISTS {INDICE_ABIERTA}")
    op.execute("DROP TABLE IF EXISTS pagos_diferidos")
