"""108 - pagos de $0: las cortesias guardan quien las cargo

El CHECK `ck_pagos_monto_positivo` ("monto_clp > 0") impedia guardar un `Pago`
de $0, asi que una CORTESIA (plan cargado con `valor_cobrado_clp = 0` desde la
ficha del alumno) no dejaba registro de que admin la regalo. Ahora las
cortesias crean un `Pago` `aprobado` de $0 (concepto `membresia`, origen
`manual_admin`, `registrado_por` = el admin, `metodo_pago`/`tipo_pago` =
`cortesia`, `precio_lista_clp` = precio de lista y `descuento_clp` = 100 %), y
este cambio reemplaza el CHECK por `monto_clp >= 0`.

Lo que NO cambia: los montos ya guardados, las SUMAS (un $0 no suma) y el
ingreso (una cortesia sigue sin `TransaccionFinanciera`: no hay plata).

Idempotente: suelta la restriccion si existe y la crea de nuevo con la
definicion nueva. El downgrade restaura `monto_clp > 0` SOLO si no hay pagos de
$0; si los hay, conserva `>= 0` para no dejar filas que violen la restriccion.

Revision ID: 108_pagos_monto_cero
Revises: 107_ofertas_plan
Create Date: 2026-12-27
"""
from typing import Union

from alembic import op

revision: str = "108_pagos_monto_cero"
down_revision: Union[str, None] = "107_ofertas_plan"
branch_labels: Union[str, None] = None
depends_on: Union[str, None] = None

NOMBRE_CHECK = "ck_pagos_monto_positivo"


def upgrade() -> None:
    # Mismo nombre de restriccion, nueva definicion: acepta el $0 de la cortesia.
    op.execute(f"ALTER TABLE pagos DROP CONSTRAINT IF EXISTS {NOMBRE_CHECK}")
    op.execute(
        f"ALTER TABLE pagos ADD CONSTRAINT {NOMBRE_CHECK} "
        "CHECK (monto_clp >= 0)")


def downgrade() -> None:
    # Vuelve al CHECK original (monto > 0) SOLO si no hay pagos de $0 guardados:
    # si los hay, se conserva `>= 0` (no se rompen filas ya existentes).
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pagos WHERE monto_clp = 0) THEN
                ALTER TABLE pagos DROP CONSTRAINT IF EXISTS {NOMBRE_CHECK};
                ALTER TABLE pagos ADD CONSTRAINT {NOMBRE_CHECK}
                    CHECK (monto_clp > 0);
            END IF;
        END $$;
        """
    )
