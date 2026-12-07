"""Avisa de las suscripciones `pendiente` atascadas — Cron Job de Render (B2).

POR QUÉ EXISTE
--------------
`cerrar_pendientes_por_silencio` cierra las `pendiente` que MP confirma
canceladas/pausadas. Las que MP todavía tiene vivas (o en un estado raro) se quedan
`pendiente` para siempre y nadie las mira: el alumno no tiene acceso, el box no cobra
y esa fila bloquea el alta (índice único parcial 082). Este job NO decide nada: avisa
al admin del box para que revise el caso.

QUÉ HACE (la regla vive en `app/services/avisar_suscripciones_atascadas.py`)
  * toma las `pendiente` con más de 7 días desde `created_at` (umbral configurable);
  * crea UN aviso en la campana del panel por suscripción
    (`notificaciones_panel.notificar_admins_del_tenant`, `tipo='susc_atascada'`);
  * NO cambia estados, NO toca `pagos`, NO llama a Mercado Pago y NO borra nada;
  * es idempotente: el aviso ya creado (`[sus:<id>]`) es la marca.

USO
---
    python -m maintenance.avisar_suscripciones_atascadas            # 7 días
    python -m maintenance.avisar_suscripciones_atascadas --dias 10

Exit code: 0 si no hubo errores; 1 si alguna fila falló (se reintenta al día
siguiente) o si el job no pudo correr.
"""
import argparse
import logging
import sys

from app.db.database import SessionLocal
from app.services.avisar_suscripciones_atascadas import (
    DIAS_POR_DEFECTO,
    avisar_suscripciones_atascadas,
)

logger = logging.getLogger(__name__)


def ejecutar(*, dias: int = DIAS_POR_DEFECTO) -> dict:
    """Corre el aviso con su PROPIA sesión (lo llama el cron)."""
    db = SessionLocal()
    try:
        return avisar_suscripciones_atascadas(db, dias=dias)
    finally:
        db.close()


def main(argv=None) -> int:
    """CLI del job: una pasada y devuelve 0 (ok) o 1 (hubo errores)."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dias", type=int, default=DIAS_POR_DEFECTO,
                        help="días en 'pendiente' para considerarla atascada "
                             f"(default {DIAS_POR_DEFECTO})")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")

    try:
        resumen = ejecutar(dias=args.dias)
    except Exception:  # noqa: BLE001 - un cron no puede morir con un traceback
        logger.exception("Aviso de suscripciones atascadas: el job falló")
        return 1

    print(f"[avisar_suscripciones_atascadas] {resumen}")
    return 0 if resumen["errores"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
