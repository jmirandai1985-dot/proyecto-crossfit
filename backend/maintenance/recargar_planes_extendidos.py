"""Recarga automática de clases de los planes EXTENDIDOS (cada 30 días).

Corre una vez al día en la madrugada de Chile. Para cada suscripción extendida
vigente con `proxima_recarga <= ahora`, `recargas_pendientes > 0` y
`fecha_expiracion > ahora`:

  * reinicia `creditos_disponibles` al cupo EFECTIVO del ciclo
    (`creditos_totales` del plan + `clases_extra_mes` de la suscripción),
    descontando las reservas YA hechas para el ciclo que empieza (nunca
    negativo);
  * avanza `proxima_recarga` cada 30 días hasta dejarla en el futuro y descuenta
    `recargas_pendientes` por cada ciclo consumido (cron caído = salto de ciclos,
    pero las clases se reinician UNA sola vez);
  * registra auditoría (`entidad='suscripcion'`, detalle `accion='recarga_ciclo'`
    con antes/después).

Es IDEMPOTENTE (una segunda corrida el mismo día no recarga dos veces) y aísla
los errores por suscripción: una que falla no frena a las demás.

Uso (Cron Job de Render, `render.yaml`):
    python -m maintenance.recargar_planes_extendidos

Exit code: 0 si la corrida terminó sin errores por suscripción (aunque no hubiera
nada que recargar); 1 si falló la corrida completa o si alguna suscripción no se
pudo recargar. En este último caso se procesan igual todas las demás y cada error
queda en el log.
"""
import argparse
import logging
import sys

from app.db.database import SessionLocal
from app.services.planes_extendidos_service import recargar_planes_extendidos as _recargar

logger = logging.getLogger(__name__)


def ejecutar_recarga():
    """Corre la recarga con una sesión propia. Devuelve el resumen o None si falló."""
    db = SessionLocal()
    try:
        resultado = _recargar(db)
        logger.info(
            "Planes extendidos: %s recargada(s) de %s revisada(s), %s error(es)",
            resultado.get("recargadas", 0), resultado.get("revisadas", 0),
            resultado.get("errores", 0))
        for item in resultado.get("errores_detalle", []):
            logger.error(
                "Suscripción #%s no se pudo recargar: %s",
                item.get("suscripcion_id"), item.get("error"))
        return resultado
    except Exception:
        db.rollback()
        logger.exception("Error general al recargar planes extendidos")
        return None
    finally:
        db.close()


def main(argv=None) -> int:
    """Punto de entrada CLI del Cron Job (contrato de `maintenance/jobs.py`).

    Exit 0 solo si la corrida terminó y no hubo errores por suscripción. Si
    alguna suscripción falló (el servicio ya procesó las demás) devuelve 1, igual
    que cuando falla la corrida completa.
    """
    parser = argparse.ArgumentParser(
        description="Recarga las clases del nuevo ciclo de los planes extendidos "
                    "(idempotente: avanza proxima_recarga y recargas_pendientes).")
    parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    resultado = ejecutar_recarga()
    if resultado is None:
        return 1
    return 1 if (resultado.get("errores") or 0) > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
