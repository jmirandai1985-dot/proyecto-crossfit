"""Cierra suscripciones `pendiente` HUÉRFANAS (sin `mp_preapproval_id`).

POR QUÉ EXISTE
--------------
Una suscripción nace `pendiente` en `suscripciones_mp.crear_suscripcion_mp`: primero
se COMMITEA la fila (para tener el id que arma `external_reference = sus:<id>`) y
recién después se llama a Mercado Pago para crear el `preapproval`. Si el proceso
muere (crash/kill) justo en esa ventana, la fila queda `pendiente` con
`mp_preapproval_id = NULL`: NUNCA se vinculó a MP y, como ocupa el índice único
parcial 082 (`uq_suscripciones_pendiente_por_alumno_plan`), BLOQUEA que el alumno
vuelva a contratar ese plan (409 "en proceso").

Este job cierra ese hueco: las `pendiente` SIN `mp_preapproval_id` que ya tienen más
de 1 hora (margen para que un alta en curso termine de vincularse) pasan a
`rechazado`. Es el MISMO estado con el que `cerrar_pendientes_por_silencio` cierra
las `pendiente` que MP ya no va a cobrar: así liberan el índice y el alumno puede
reintentar el alta.

⚠️ El enum nativo `estado_suscripcion` NO tiene el label `cancelado`: sus valores son
`pendiente | activo | vencido | rechazado | inactiva` (migraciones 023 y 068). Por eso
NO se usa "cancelado" (rompería el INSERT/UPDATE con un error del enum): `rechazado`
es el equivalente válido y consistente con el resto del sistema.

REGLAS
  * SOLO filas `estado='pendiente'` con `mp_preapproval_id IS NULL` y `created_at`
    anterior al corte (default: 1 hora);
  * NO toca `pagos`, NO llama a Mercado Pago y NO borra filas;
  * UPDATE condicional (vuelve a exigir `pendiente` + `mp_preapproval_id IS NULL`)
    para no pisar una fila que se vinculó mientras corría: las que cambiaron no se
    cuentan;
  * idempotente: una fila ya `rechazado` no vuelve a entrar en la consulta.

USO
---
    python -m maintenance.limpiar_suscripciones_huerfanas            # 1 hora
    python -m maintenance.limpiar_suscripciones_huerfanas --horas 3

Exit code: 0 si el job corrió (aunque no hubiera nada que cerrar); 1 si falló.
"""
import argparse
import logging
import sys
from datetime import datetime, timedelta
from typing import Optional

from app.db.database import SessionLocal
from app.models.suscripcion import EstadoSuscripcion, Suscripcion
from app.utils.santiago import ahora_santiago

logger = logging.getLogger(__name__)

# Margen para que un alta EN CURSO (fila creada, MP todavía respondiendo) no se
# cierre: sólo se tocan las que llevan más de esto sin conseguir `mp_preapproval_id`.
HORAS_POR_DEFECTO = 1


def limpiar_suscripciones_huerfanas(
    db,
    *,
    ahora: Optional[datetime] = None,
    horas: int = HORAS_POR_DEFECTO,
    tenant_id: Optional[int] = None,
) -> dict:
    """Cierra las `pendiente` sin `mp_preapproval_id` más viejas que `horas`.

    Devuelve `{"cerradas", "candidatas"}`: `candidatas` son las que matchearon la
    búsqueda (incluye las que otro proceso cambió justo antes del UPDATE y por eso
    no se tocaron); `cerradas` son las que realmente pasaron a `rechazado`.
    """
    ahora = ahora or ahora_santiago()
    corte = ahora - timedelta(hours=horas)

    consulta = db.query(Suscripcion.id).filter(
        Suscripcion.estado == EstadoSuscripcion.pendiente,
        Suscripcion.mp_preapproval_id.is_(None),
        Suscripcion.created_at < corte,
    )
    if tenant_id is not None:
        consulta = consulta.filter(Suscripcion.tenant_id == tenant_id)
    ids = [fila.id for fila in consulta.all()]

    if not ids:
        logger.info(
            "Suscripciones huérfanas: no hay `pendiente` sin mp_preapproval_id "
            "anteriores a %s hora(s)", horas)
        return {"cerradas": 0, "candidatas": 0}

    # UPDATE condicional: sólo gana si la fila SIGUE `pendiente` y SIN preapproval.
    # Si un alta en curso la vinculó justo ahora, no se toca.
    actualizadas = (
        db.query(Suscripcion)
        .filter(
            Suscripcion.id.in_(ids),
            Suscripcion.estado == EstadoSuscripcion.pendiente,
            Suscripcion.mp_preapproval_id.is_(None),
        )
        .update({Suscripcion.estado: EstadoSuscripcion.rechazado},
                synchronize_session=False)
    )
    if actualizadas:
        try:
            db.commit()
        except Exception:  # noqa: BLE001 - se revierte y se propaga
            db.rollback()
            logger.exception(
                "Suscripciones huérfanas: falló el commit de %s cierre(s); "
                "se revirtió todo", actualizadas)
            raise

    logger.info(
        "Suscripciones huérfanas: %s candidata(s), %s cerrada(s) "
        "(`pendiente` -> `rechazado`)", len(ids), actualizadas)
    return {"cerradas": int(actualizadas or 0), "candidatas": len(ids)}


def ejecutar(*, horas: int = HORAS_POR_DEFECTO,
             tenant_id: Optional[int] = None) -> dict:
    """Corre la limpieza con su PROPIA sesión (lo llama el cron)."""
    db = SessionLocal()
    try:
        return limpiar_suscripciones_huerfanas(db, horas=horas,
                                               tenant_id=tenant_id)
    finally:
        db.close()


def main(argv=None) -> int:
    """CLI del job: una pasada y devuelve 0 (ok) o 1 (falló)."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--horas", type=int, default=HORAS_POR_DEFECTO,
                        help="antigüedad mínima (en horas) para considerarla "
                             f"huérfana (default {HORAS_POR_DEFECTO})")
    args = parser.parse_args(argv)

    # Sin `basicConfig`, el `logger.info` del servicio se perdería en el cron.
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")

    try:
        resumen = ejecutar(horas=args.horas)
    except Exception:  # noqa: BLE001 - un cron no puede morir con un traceback
        logger.exception("Limpieza de suscripciones huérfanas: el job falló")
        return 1

    print(f"[limpiar_suscripciones_huerfanas] {resumen}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

