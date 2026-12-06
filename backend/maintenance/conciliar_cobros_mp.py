"""Detecta cobros automáticos que MP aprobó y la base NO registró — Cron Job.

POR QUÉ EXISTE
--------------
El webhook `subscription_authorized_payment` es el único camino que crea la fila en
`pagos` (`external_reference = 'ap:<id>'`). Si el aviso se pierde, el cobro existe en
Mercado Pago y la base no sabe nada: el alumno pagó y su plan no se extendió. Hoy
ningún job busca ese hueco (`reconciliar_pagos` sólo mira pagos que ya existen y
`reconciliar_renovaciones_mp` sólo reintenta renovaciones de cobros guardados).

QUÉ HACE (la lógica vive en `app/services/conciliar_cobros_mp.py`)
  * recorre las suscripciones con `mp_preapproval_id` y estado en
    ('activo','vencido','pendiente');
  * pide a MP sus `authorized_payments` de los últimos `--dias` (30) días
    (`GET /authorized_payments/search`, SÓLO lectura);
  * reporta los cobros APROBADOS que no tienen `pagos.external_reference`.

⚠️ NO APLICA NADA: no escribe en la base, no cambia suscripciones y no llama a
ningún endpoint de escritura de MP. Es un detector para revisar a mano.

USO
---
    python -m maintenance.conciliar_cobros_mp              # últimos 30 días
    python -m maintenance.conciliar_cobros_mp --dias 90    # ventana propia
    python -m maintenance.conciliar_cobros_mp --tenant 1   # un solo box

Exit code: 0 si no hubo errores consultando MP; 1 si hubo errores o si el job no
pudo correr (esas suscripciones se reintentan en la próxima pasada).
"""
import argparse
import logging
import sys
from typing import Optional

from app.db.database import SessionLocal
from app.services.conciliar_cobros_mp import (
    DIAS_POR_DEFECTO,
    conciliar_cobros_mp,
)

logger = logging.getLogger(__name__)


def ejecutar(*, dias: int = DIAS_POR_DEFECTO,
             tenant_id: Optional[int] = None) -> dict:
    """Corre la conciliación con su PROPIA sesión (nunca commitea)."""
    db = SessionLocal()
    try:
        return conciliar_cobros_mp(db, dias=dias, tenant_id=tenant_id)
    finally:
        db.close()


def main(argv=None) -> int:
    """CLI del job: una pasada y devuelve 0 (ok) o 1 (hubo errores)."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dias", type=int, default=DIAS_POR_DEFECTO,
                        help="ventana en días sobre date_created del cobro "
                             f"(default {DIAS_POR_DEFECTO})")
    parser.add_argument("--tenant", type=int, default=None,
                        help="filtra a UN box (tenant_id). Sin esto, todos.")
    args = parser.parse_args(argv)

    # Sin `basicConfig`, el `logger.info` del servicio se perdería en el cron.
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")

    try:
        resumen = ejecutar(dias=args.dias, tenant_id=args.tenant)
    except Exception:  # noqa: BLE001 - un cron no puede morir con un traceback
        logger.exception("Conciliación de cobros MP: el job falló")
        return 1

    for faltante in resumen["detalle"]:
        logger.warning(
            "COBRO APROBADO SIN REGISTRO: suscripción #%s (preapproval %s) cobro %s "
            "monto=%s fecha_mp=%s", faltante.suscripcion_id,
            faltante.mp_preapproval_id, faltante.authorized_payment_id,
            faltante.monto, faltante.fecha_mp)

    print(f"[conciliar_cobros_mp] revisadas={resumen['revisadas']} "
          f"faltantes={resumen['faltantes']} errores={resumen['errores']}")
    return 0 if resumen["errores"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
