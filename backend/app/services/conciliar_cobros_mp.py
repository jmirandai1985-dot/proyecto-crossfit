"""Detecta cobros automáticos que MP aprobó y nuestra base NO registró (punto A).

POR QUÉ EXISTE
--------------
El webhook `subscription_authorized_payment` es el ÚNICO camino que crea la fila en
`pagos` (`external_reference = 'ap:<id>'`, UNIQUE). Si ese aviso se pierde —deploy,
timeout, un 503 nuestro— el cobro existe en Mercado Pago y en la base NO: el alumno
pagó y su plan no se extendió. `maintenance/reconciliar_pagos.py` no tapa ese hueco
porque sólo consulta pagos que YA están en la base; y
`maintenance/reconciliar_renovaciones_mp.py` sólo reintenta renovaciones de cobros ya
guardados.

Este servicio **SÓLO DETECTA Y REPORTA**: no aplica cobros, no cambia suscripciones y
no escribe nada (ninguna sesión hace `commit`).

CÓMO
----
  * toma las suscripciones con cobro automático (`suscripciones.mp_preapproval_id`)
    y estado en ('activo','vencido','pendiente') — el resto ya está cerrado;
  * por cada una pide a MP sus `authorized_payments` de los últimos `dias`
    (`mp.buscar_cobros_autorizados`, `GET /authorized_payments/search`);
  * se queda con los APROBADOS: `payment.status == 'approved'` (la plata) o
    `status == 'processed'` cuando MP no adjunta el pago;
  * un cobro FALTA si no existe `pagos.external_reference = 'ap:<id>'` — UNA sola
    consulta a `pagos` por lote, no una por cobro;
  * un `ErrorMercadoPago` (o cualquier excepción) en UNA suscripción suma a
    `errores` y el lote SIGUE con la siguiente.

Lo corre `maintenance/conciliar_cobros_mp.py` (Cron Job de Render).
"""
import logging
from datetime import datetime, timedelta
from typing import NamedTuple, Optional

from sqlalchemy.orm import Session

from app.models.pago import Pago
from app.models.suscripcion import Suscripcion
from app.services import mercadopago_cliente as mp
from app.services.suscripciones_mp import PREFIJO_COBRO_AUTORIZADO
from app.utils.santiago import ahora_santiago

logger = logging.getLogger(__name__)

DIAS_POR_DEFECTO = 30

# Estados de la suscripción en los que el cobro automático todavía importa.
ESTADOS_CON_COBRO_AUTOMATICO = ("activo", "vencido", "pendiente")

# Estados de MP que significan "cobró la plata": el `payment` real (`approved`) o el
# cobro ya procesado (`processed`, cuando MP no adjunta el pago). `scheduled`,
# `recycling` y `cancelled` NO son plata cobrada.
ESTADOS_COBRO_APROBADO = frozenset({"approved", "processed"})


class CobroFaltante(NamedTuple):
    """Un cobro aprobado en MP sin fila en `pagos` (tupla, como pide el contrato)."""

    suscripcion_id: int
    mp_preapproval_id: str
    authorized_payment_id: str
    monto: int
    fecha_mp: Optional[datetime]


def _fecha(valor) -> Optional[datetime]:
    """`2026-12-05T10:00:00.000-03:00` -> datetime; `None` si no se puede leer."""
    texto = str(valor or "").strip()
    if not texto:
        return None
    try:
        return datetime.fromisoformat(texto.replace("Z", "+00:00"))
    except ValueError:
        return None


def _estado_del_cobro(cobro: dict) -> str:
    """Estado del cobro, con la misma prioridad que usa el webhook.

    Manda el estado del PAGO cuando MP lo adjunta (es el que dice si entró la
    plata); si no, el del cobro (`scheduled`/`processed`/...).
    """
    pago = cobro.get("payment")
    if isinstance(pago, dict):
        estado = str(pago.get("status") or "").strip().lower()
        if estado:
            return estado
    return str(cobro.get("status") or "").strip().lower()


def _fecha_del_cobro(cobro: dict) -> Optional[datetime]:
    """Cuándo se COBRÓ: `payment.date_approved`, si no `date_created` del cobro."""
    pago = cobro.get("payment")
    if isinstance(pago, dict):
        fecha = _fecha(pago.get("date_approved"))
        if fecha is not None:
            return fecha
    return _fecha(cobro.get("date_created"))


def _suscripciones_con_cobro(db: Session, tenant_id: Optional[int] = None):
    """`Suscripcion` con `mp_preapproval_id` y estado en el que el cobro importa."""
    consulta = db.query(Suscripcion).filter(
        Suscripcion.mp_preapproval_id.isnot(None),
        Suscripcion.estado.in_(ESTADOS_CON_COBRO_AUTOMATICO),
    )
    if tenant_id is not None:
        consulta = consulta.filter(Suscripcion.tenant_id == tenant_id)
    return consulta.order_by(Suscripcion.id)


def conciliar_cobros_mp(db: Session, *, dias: int = DIAS_POR_DEFECTO,
                        tenant_id: Optional[int] = None,
                        ahora: Optional[datetime] = None) -> dict:
    """Busca en MP los cobros aprobados que no tienen fila en `pagos`. SÓLO LEE.

    Devuelve `{"revisadas", "faltantes", "errores", "detalle"}`:
      * `revisadas` — suscripciones con cobro automático a las que se les preguntó
        a MP;
      * `faltantes` — cantidad de cobros aprobados sin `pagos.external_reference`;
      * `errores` — suscripciones cuya consulta a MP falló (se reintenta mañana);
      * `detalle` — lista de `CobroFaltante` (tuplas).

    `tenant_id=None` = todos los boxes (como lo corre el cron). `ahora` se puede
    inyectar para probar la ventana. NO escribe: no hay `commit` en todo el recorrido.
    """
    ahora = ahora or ahora_santiago()
    desde = ahora - timedelta(days=dias)
    resumen = {"revisadas": 0, "faltantes": 0, "errores": 0, "detalle": []}
    candidatos: list = []

    for suscripcion in _suscripciones_con_cobro(db, tenant_id).all():
        suscripcion_id = suscripcion.id
        tenant = suscripcion.tenant_id
        preapproval_id = str(suscripcion.mp_preapproval_id or "").strip()
        resumen["revisadas"] += 1
        try:
            cobros = mp.buscar_cobros_autorizados(preapproval_id, desde=desde,
                                                  hasta=ahora)
        except mp.ErrorMercadoPago as error:
            resumen["errores"] += 1
            logger.warning(
                "Conciliación de cobros: no se pudo consultar MP para la "
                "suscripción #%s (preapproval %s, tenant %s): %s; se sigue",
                suscripcion_id, preapproval_id, tenant, type(error).__name__)
            continue
        except Exception:  # noqa: BLE001 - una fila rota no aborta el lote
            resumen["errores"] += 1
            logger.exception(
                "Conciliación de cobros: error inesperado al consultar MP para la "
                "suscripción #%s (preapproval %s); se sigue", suscripcion_id,
                preapproval_id)
            continue

        for cobro in cobros or []:
            if not isinstance(cobro, dict):
                continue
            if _estado_del_cobro(cobro) not in ESTADOS_COBRO_APROBADO:
                continue
            fecha_mp = _fecha_del_cobro(cobro)
            if fecha_mp is not None and fecha_mp < desde:
                # Fuera de la ventana: MP no respetó el rango, o el cobro es viejo.
                continue
            cobro_id = str(cobro.get("id") or "").strip()
            if not cobro_id:
                continue
            candidatos.append(CobroFaltante(
                suscripcion_id=suscripcion_id,
                mp_preapproval_id=preapproval_id,
                authorized_payment_id=cobro_id,
                monto=mp.monto_clp(cobro.get("transaction_amount")),
                fecha_mp=fecha_mp,
            ))

    if candidatos:
        # UNA consulta por LOTE (nunca una por cobro): qué referencias ya existen.
        referencias = [f"{PREFIJO_COBRO_AUTORIZADO}{c.authorized_payment_id}"
                       for c in candidatos]
        existentes = {fila[0] for fila in
                      db.query(Pago.external_reference)
                      .filter(Pago.external_reference.in_(referencias)).all()}
        resumen["detalle"] = [c for c, referencia in zip(candidatos, referencias)
                              if referencia not in existentes]

    resumen["faltantes"] = len(resumen["detalle"])
    logger.info(
        "Conciliación de cobros: %s suscripción(es) revisada(s), %s faltante(s), "
        "%s error(es) (ventana %s días)", resumen["revisadas"],
        resumen["faltantes"], resumen["errores"], dias)
    return resumen
