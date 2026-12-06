"""Cierra suscripciones `pendiente` que quedaron sin activar — Cron Job de Render.

POR QUÉ EXISTE
--------------
Una suscripción `pendiente` que MP canceló/pausó (o que el alumno abandonó) no la
cierra nadie: el webhook no llega y ningún job la mira. Queda ocupando el índice
único parcial 082, así que el alumno no puede volver a contratar ese plan (409
"en proceso") y el alta manual también queda bloqueada. Este job hace UNA pasada
diaria y cierra las que MP confirma que ya no van a cobrar.

QUÉ HACE (la regla vive en `app/services/cerrar_pendientes_por_silencio.py`)
  * toma las `pendiente` con más de 7 días desde `created_at`;
  * les pregunta a MP `GET /preapproval/{id}` (`mp.leer_preapproval`, SOLO lectura);
  * `cancelled`/`paused` ⇒ `estado='rechazado'` + `mp_estado` con ese status;
  * `pending`/`authorized`, sin `mp_preapproval_id`, o MP caído ⇒ NO se toca.

SEGURIDAD
  * Nunca borra filas y nunca toca `pagos`.
  * Sólo consulta a MP; no crea, ni cancela, ni modifica nada en Mercado Pago.
  * Idempotente: una fila ya `rechazado` no vuelve a entrar.

USO
---
    python -m maintenance.cerrar_pendientes_por_silencio            # 7 días
    python -m maintenance.cerrar_pendientes_por_silencio --dias 10  # ventana propia

Exit code: 0 si no falló ninguna consulta a MP; 1 si hubo errores (esas filas se
reintentan en la pasada del día siguiente) o si el job no pudo correr.
"""
import argparse
import logging
import sys

from app.db.database import SessionLocal
from app.services.cerrar_pendientes_por_silencio import (
    DIAS_POR_DEFECTO,
    cerrar_pendientes_por_silencio,
)

logger = logging.getLogger(__name__)


def ejecutar(*, dias: int = DIAS_POR_DEFECTO) -> dict:
    """Corre el cierre con su PROPIA sesión (lo llama el cron)."""
    db = SessionLocal()
    try:
        return cerrar_pendientes_por_silencio(db, dias=dias)
    finally:
        db.close()


def main(argv=None) -> int:
    """CLI del job: una pasada y devuelve 0 (ok) o 1 (hubo errores)."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dias", type=int, default=DIAS_POR_DEFECTO,
                        help="días sin activarse para considerar 'silencio' "
                             f"(default {DIAS_POR_DEFECTO})")
    args = parser.parse_args(argv)

    # Sin `basicConfig`, el `logger.info` del servicio se perdería en el cron.
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")

    try:
        resumen = ejecutar(dias=args.dias)
    except Exception:  # noqa: BLE001 - un cron no puede morir con un traceback
        logger.exception("Cierre por silencio: el job falló")
        return 1

    print(f"[cerrar_pendientes_por_silencio] {resumen}")
    return 0 if resumen["errores"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
