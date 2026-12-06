"""Resuelve cobros automáticos que quedaron `en_proceso` — Cron Job de Render.

POR QUÉ EXISTE
--------------
MP puede avisar un `authorized_payment` con status `processed` y SIN el objeto
`payment`: `procesar_cobro` no sabe si entró la plata, guarda el pago `en_proceso` y
NO renueva el plan ni suma clases. Si el aviso definitivo no llega, ese cobro queda
`en_proceso` para siempre (alumno que pagó y plan sin extender). Este job hace UNA
pasada diaria con la regla de Jebbus:

  * candidatos: `pagos.estado='en_proceso'` con `external_reference 'ap:%'` creados
    hace más de `--horas` (24);
  * les pregunta el estado REAL a MP (`GET /authorized_payments/{id}`, SÓLO lectura);
  * **aprobado** ⇒ se aplica por la ruta normal (`procesar_cobro`: renueva plan,
    créditos y caja; idempotente por `external_reference`);
  * **rechazado/cancelado** ⇒ ese PAGO pasa a `rechazado` (la suscripción NO se toca)
    y el motivo queda en `detalle_json`;
  * **sigue `processed`** ⇒ no se toca y se reporta (`sin_resultado`).

SEGURIDAD
  * No crea cobros ni toca Mercado Pago (sólo GETs).
  * No duplica renovación ni caja: el caso aprobado entra por `procesar_cobro`.
  * Idempotente: un pago ya resuelto no vuelve a ser candidato.

USO
---
    python -m maintenance.resolver_cobros_en_proceso              # 24 h
    python -m maintenance.resolver_cobros_en_proceso --horas 48   # ventana propia
    python -m maintenance.resolver_cobros_en_proceso --tenant 1   # un solo box

Exit code: 0 si no hubo errores; 1 si hubo errores consultando/procesando o si el job
no pudo correr (se reintenta en la próxima pasada).
"""
import argparse
import logging
import sys
from typing import Optional

from app.db.database import SessionLocal
from app.services.resolver_cobros_en_proceso import (
    HORAS_POR_DEFECTO,
    resolver_cobros_en_proceso,
)

logger = logging.getLogger(__name__)


def ejecutar(*, horas: int = HORAS_POR_DEFECTO,
             tenant_id: Optional[int] = None) -> dict:
    """Corre la resolución con su PROPIA sesión."""
    db = SessionLocal()
    try:
        return resolver_cobros_en_proceso(db, horas=horas, tenant_id=tenant_id)
    finally:
        db.close()


def main(argv=None) -> int:
    """CLI del job: una pasada y devuelve 0 (ok) o 1 (hubo errores)."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--horas", type=int, default=HORAS_POR_DEFECTO,
                        help="horas mínimas desde `pagos.created_at` para resolver "
                             f"(default {HORAS_POR_DEFECTO})")
    parser.add_argument("--tenant", type=int, default=None,
                        help="filtra a UN box (tenant_id). Sin esto, todos.")
    args = parser.parse_args(argv)

    # Sin `basicConfig`, el `logger.info` del servicio se perdería en el cron.
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")

    try:
        resumen = ejecutar(horas=args.horas, tenant_id=args.tenant)
    except Exception:  # noqa: BLE001 - un cron no puede morir con un traceback
        logger.exception("Resolución en_proceso: el job falló")
        return 1

    print(f"[resolver_cobros_en_proceso] {resumen}")
    return 0 if resumen["errores"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
