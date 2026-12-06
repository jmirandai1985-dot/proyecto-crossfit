"""Cierra suscripciones `pendiente` que quedaron sin activar (punto B de la auditoría).

POR QUÉ EXISTE
--------------
Una suscripción nace `pendiente` cuando se crea el `preapproval` de Mercado Pago
(`suscripciones_mp.crear_suscripcion_mp`) y sólo el webhook la mueve
(`procesar_preapproval`). Si MP la cancela o la pausa y el aviso se pierde —o si el
alumno abandona el checkout y MP la deja vencer— la fila queda `pendiente` PARA
SIEMPRE, y eso bloquea:

  * el índice único parcial 082 (`uq_suscripciones_pendiente_por_alumno_plan`): otra
    alta `pendiente` del mismo alumno+plan choca y responde 409 "en proceso";
  * `api/v1/usuarios._cobro_recurrente_vivo`, que cuenta `pendiente` como cobro
    automático VIVO (`ESTADOS_RECURRENTE_CERRADO` no la incluye) ⇒ el alta manual
    también responde 409.

Este servicio cierra ese hueco con la regla de negocio fijada por Jebbus:

  * "vencida por silencio" = `estado='pendiente'` y **más de 7 días** desde
    `created_at` (la antigüedad sale de `suscripciones.created_at`, con
    `server_default=now()`);
  * se pregunta el estado REAL a MP con `mp.leer_preapproval`
    (`GET /preapproval/{id}`) — nunca se adivina;
  * `cancelled` / `paused` ⇒ `estado='rechazado'` + `mp_estado` con ese valor;
  * `pending` / `authorized` ⇒ NO se toca (la suscripción sigue viva: el alumno
    todavía puede autorizar el cobro);
  * MP falla (red, 4xx, 5xx) ⇒ NO se toca, se loguea y se reintenta al día siguiente;
  * sin `mp_preapproval_id` ⇒ NO se toca (no hay nada que preguntar), se loguea.

Nunca borra filas y nunca toca `pagos`. Es idempotente: una fila ya `rechazado` no
vuelve a entrar en la consulta. Lo corre
`maintenance/cerrar_pendientes_por_silencio.py` (Cron Job de Render).
"""
import logging
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from app.models.suscripcion import EstadoSuscripcion, Suscripcion
from app.services import mercadopago_cliente as mp
from app.utils.santiago import ahora_santiago

logger = logging.getLogger(__name__)

# Regla de negocio (Jebbus): "vencida por silencio" a los 7 días sin activarse.
DIAS_POR_DEFECTO = 7

# Estados de MP que significan "ya no va a cobrar nunca más": la fila `pendiente` se
# cierra como `rechazado` (el mismo estado que deja un alta rechazada). `pending` y
# `authorized` NO están acá a propósito: la suscripción sigue viva.
ESTADOS_MP_QUE_CIERRAN = frozenset({"cancelled", "paused"})


def _candidatas(db: Session, corte: datetime, tenant_id: Optional[int] = None):
    """`pendiente` creadas antes de `corte` (más viejas que la ventana de silencio)."""
    consulta = db.query(Suscripcion).filter(
        Suscripcion.estado == EstadoSuscripcion.pendiente,
        Suscripcion.created_at <= corte,
    )
    if tenant_id is not None:
        consulta = consulta.filter(Suscripcion.tenant_id == tenant_id)
    return consulta.order_by(Suscripcion.id)


def cerrar_pendientes_por_silencio(
    db: Session,
    *,
    ahora: Optional[datetime] = None,
    dias: int = DIAS_POR_DEFECTO,
    tenant_id: Optional[int] = None,
) -> dict:
    """Cierra las `pendiente` con más de `dias` sin activar y devuelve el resumen.

    Resumen: `{"cerradas", "sin_cambios", "errores"}`.
      * `cerradas` — pasaron a `rechazado` porque MP las canceló/pausó;
      * `sin_cambios` — MP dice `pending`/`authorized`, o no tienen
        `mp_preapproval_id`, o MP devolvió un status que no cierra nada;
      * `errores` — la consulta a MP falló: quedan para el reintento del día
        siguiente.

    `tenant_id=None` (default) = TODOS los boxes, que es como lo corre el cron. Los
    tests lo acotan a su box para no tocar filas de otros escenarios.
    """
    ahora = ahora or ahora_santiago()
    corte = ahora - timedelta(days=dias)
    resumen = {"cerradas": 0, "sin_cambios": 0, "errores": 0}

    for suscripcion in _candidatas(db, corte, tenant_id).all():
        preapproval_id = (suscripcion.mp_preapproval_id or "").strip()
        if not preapproval_id:
            resumen["sin_cambios"] += 1
            logger.info(
                "Cierre por silencio: la suscripción #%s (tenant %s) no tiene "
                "mp_preapproval_id; no se toca", suscripcion.id,
                suscripcion.tenant_id)
            continue

        try:
            datos = mp.leer_preapproval(preapproval_id)
        except mp.ErrorMercadoPago as error:
            resumen["errores"] += 1
            logger.warning(
                "Cierre por silencio: no se pudo leer el preapproval %s de la "
                "suscripción #%s (%s); se reintenta mañana",
                preapproval_id, suscripcion.id, type(error).__name__)
            continue

        status = str((datos or {}).get("status") or "").strip().lower()
        if status not in ESTADOS_MP_QUE_CIERRAN:
            resumen["sin_cambios"] += 1
            logger.info(
                "Cierre por silencio: la suscripción #%s sigue %r en MP; no se toca",
                suscripcion.id, status or "?")
            continue

        suscripcion.estado = EstadoSuscripcion.rechazado
        # `suscripciones.mp_estado` es VARCHAR(30): el status crudo de MP, sin tocar.
        suscripcion.mp_estado = status[:30]
        resumen["cerradas"] += 1
        logger.info(
            "Cierre por silencio: suscripción #%s (tenant %s) 'pendiente' -> "
            "'rechazado' (MP status=%s)", suscripcion.id, suscripcion.tenant_id,
            status)

    if resumen["cerradas"]:
        # Una sola transacción para todos los cierres: si falla, no queda a medias.
        db.commit()
    return resumen
