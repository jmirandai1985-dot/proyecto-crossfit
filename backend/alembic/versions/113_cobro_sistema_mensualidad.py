"""113 - mensualidad del sistema: `cobro_sistema_config` + `cobro_sistema_pagos`

El box (tenant) le paga una mensualidad al dueño del sistema. Esta migración
crea las DOS tablas que lo registran (SÓLO datos de cobro del sistema: no toca
los pagos de alumnos, planes ni Mercado Pago):

  * `cobro_sistema_config` — UNA fila por box con lo que el dueño configuró:
    si el aviso está encendido (`activo`), el día de cobro (1..31, default 30),
    el monto en CLP, desde qué mes se cobra (`desde_periodo`, 'YYYY-MM') y los
    datos para transferir (banco, tipo/número de cuenta, titular, RUT, correo).
    `tenant_id` es UNIQUE: una configuración por box.
  * `cobro_sistema_pagos` — los meses ya pagados por el box. UNIQUE
    (tenant_id, periodo): un pago por mes (el POST es idempotente y esta
    restricción es la red contra dos clics simultáneos).

Idempotente (IF NOT EXISTS) porque TEST se arma con `create_all()` desde los
modelos. Reversible: el downgrade suelta las dos tablas.

Revision ID: 113_cobro_sistema_mensualidad
Revises: 112_suscripcion_clases_extra
Create Date: 2026-12-30
"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
# ⚠️ ≤32 caracteres (alembic_version.version_num es VARCHAR(32)).
revision: str = "113_cobro_sistema_mensualidad"
down_revision: Union[str, None] = "112_suscripcion_clases_extra"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS cobro_sistema_config (
            id SERIAL PRIMARY KEY,
            tenant_id INTEGER NOT NULL
                REFERENCES tenants(id) ON DELETE CASCADE,
            activo BOOLEAN NOT NULL DEFAULT false,
            dia_cobro INTEGER NOT NULL DEFAULT 30,
            monto_clp INTEGER NULL,
            desde_periodo VARCHAR(7) NULL,
            banco VARCHAR(100) NULL,
            tipo_cuenta VARCHAR(50) NULL,
            numero_cuenta VARCHAR(50) NULL,
            titular VARCHAR(120) NULL,
            rut VARCHAR(20) NULL,
            correo VARCHAR(200) NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_cobro_sistema_config_tenant UNIQUE (tenant_id),
            CONSTRAINT ck_cobro_sistema_config_dia_cobro CHECK (
                dia_cobro BETWEEN 1 AND 31)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS cobro_sistema_pagos (
            id SERIAL PRIMARY KEY,
            tenant_id INTEGER NOT NULL
                REFERENCES tenants(id) ON DELETE CASCADE,
            periodo VARCHAR(7) NOT NULL,
            monto_clp INTEGER NULL,
            pagado_en TIMESTAMPTZ NOT NULL DEFAULT now(),
            registrado_por INTEGER NULL
                REFERENCES usuarios(id) ON DELETE SET NULL,
            CONSTRAINT uq_cobro_sistema_pagos_periodo UNIQUE (tenant_id, periodo)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_cobro_sistema_pagos_tenant "
        "ON cobro_sistema_pagos (tenant_id)")


def downgrade() -> None:
    # Primero los pagos (hija) y después la configuración (padre).
    op.execute("DROP TABLE IF EXISTS cobro_sistema_pagos")
    op.execute("DROP TABLE IF EXISTS cobro_sistema_config")
