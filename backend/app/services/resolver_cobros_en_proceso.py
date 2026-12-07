"""Resuelve los cobros automáticos que quedaron `en_proceso` en `pagos` (regla Jebbus).

POR QUÉ EXISTE
--------------
Cuando MP avisa un `authorized_payment` con status `processed` pero **sin** el objeto
`payment`, `procesar_cobro` no puede saber si entró la plata: guarda el pago con
`estado='en_proceso'` (`MAPA_ESTADO_COBRO`) y **no** renueva el plan, ni suma clases,
ni escribe la caja (todo eso está gateado por `estado == 'aprobado'`). Si el aviso
definitivo no llega nunca, ese cobro queda `en_proceso` para siempre: el alumno pagó
y su plan no se extendió.

REGLA (fijada por Jebbus)
-------------------------
  * esperar `horas` (24) desde `pagos.created_at`;
  * volver a preguntar el estado REAL del cobro a MP
    (`mp.leer_cobro_autorizado`, `GET /authorized_payments/{id}`, SÓLO lectura);
  * **aprobado** ⇒ se aplica por la RUTA NORMAL (`suscripciones_mp.procesar_cobro`):
    encuentra la fila por `external_reference`, la pasa a `aprobado` y renueva
    plan/créditos/caja exactamente como un cobro normal. No hay lógica duplicada y es
    idempotente (UNIQUE de `external_reference` + marca de renovación);
  * **rechazado o cancelado** ⇒ ESE pago pasa a `rechazado` y el motivo queda en
    `detalle_json["resolucion_en_proceso"]`. La SUSCRIPCIÓN no se toca;
  * **sigue `processed` sin `payment`** ⇒ no se toca nada, cuenta en `sin_resultado`;
  * y si un cobro lleva MÁS de `horas` (24) sin resultado, se avisa **una sola vez**
    al ADMIN del box (campana del panel, `notificaciones_panel`): el pago sigue
    `en_proceso`, no se toca ningún estado y al alumno no se le manda nada;
  * **error de MP o excepción** ⇒ cuenta en `errores` y el lote SIGUE.

Mientras el pago esté `en_proceso` NO se suman clases ni se renueva el plan: esa
regla no se cambia acá (sólo se resuelve el estado del PAGO).

Lo corre `maintenance/resolver_cobros_en_proceso.py` (Cron Job de Render).
"""
import logging
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from app.models.pago import Pago
from app.services import mercadopago_cliente as mp
from app.services import notificaciones_panel
from app.services import suscripciones_mp
from app.utils.santiago import ahora_santiago

logger = logging.getLogger(__name__)

HORAS_POR_DEFECTO = 24

# Estados internos (`pagos.estado`) que resuelven un `en_proceso` como rechazo.
ESTADOS_QUE_RECHAZAN = frozenset({"rechazado", "cancelado"})

# Clave del JSONB donde queda la traza de esta resolución (no pisa el snapshot).
CLAVE_RESOLUCION = "resolucion_en_proceso"

# ── Aviso al ADMIN de un cobro que sigue sin resultado ──────────────────────
# Se manda UNA sola vez por pago, con el mecanismo que ya usa el resto del módulo
# (`notificaciones_panel.notificar_admins_del_tenant`). La deduplicación es la marca
# en el PROPIO pago (`detalle_json`), igual que `caja_registrada`/`comprobante_enviado`
# en `suscripciones_mp`: así el job (que corre a diario) no repite el aviso.
# NO cambia `pagos.estado` ni la suscripción y no le escribe al alumno.
CLAVE_AVISO_SIN_RESULTADO = "aviso_sin_resultado_en"
# `notificaciones.tipo` es VARCHAR(20): este nombre tiene 19.
TIPO_AVISO_ADMIN_SIN_RESULTADO = "cobro_sin_resultado"

# Resultados de `procesar_cobro` que significan "no se pudo aplicar": se cuentan como
# error (este job escribe, así que es más estricto que la conciliación de lectura).
SIN_APLICAR = frozenset({
    suscripciones_mp.RESULTADO_SIN_ID,
    suscripciones_mp.RESULTADO_SIN_SUSCRIPCION,
    suscripciones_mp.RESULTADO_OTRO_PREAPPROVAL,
    suscripciones_mp.RESULTADO_MONTO_INVALIDO,
    suscripciones_mp.RESULTADO_ESTADO_DESCONOCIDO,
})


def _candidatos(db: Session, corte: datetime, tenant_id: Optional[int] = None):
    """Pagos `en_proceso` de un cobro automático, creados ANTES de `corte`."""
    consulta = db.query(Pago).filter(
        Pago.estado == "en_proceso",
        Pago.external_reference.like(
            f"{suscripciones_mp.PREFIJO_COBRO_AUTORIZADO}%"),
        Pago.created_at <= corte,
    )
    if tenant_id is not None:
        consulta = consulta.filter(Pago.tenant_id == tenant_id)
    return consulta.order_by(Pago.id)


def _id_del_cobro(external_reference) -> str:
    """`ap:<id>` -> `<id>` ('' si la referencia no tiene el prefijo)."""
    prefijo = suscripciones_mp.PREFIJO_COBRO_AUTORIZADO
    texto = str(external_reference or "")
    if not texto.startswith(prefijo):
        return ""
    return texto[len(prefijo):].strip()


def _preapproval_del_pago(pago: Pago) -> str:
    """`preapproval_id` del snapshot del pago (fallback si MP no lo devuelve)."""
    detalle = pago.detalle_json if isinstance(pago.detalle_json, dict) else {}
    return str(detalle.get("preapproval_id") or "").strip()


def aviso_sin_resultado_enviado(pago: Pago) -> bool:
    """¿Ya se avisó al admin de que ESTE pago quedó sin resultado? (marca del pago)."""
    detalle = pago.detalle_json if isinstance(pago.detalle_json, dict) else {}
    return bool(detalle.get(CLAVE_AVISO_SIN_RESULTADO))


def _marcar_aviso_sin_resultado(pago: Pago, ahora: datetime) -> None:
    """Deja `aviso_sin_resultado_en` en `detalle_json` (merge, dict NUEVO).

    ⚠️ `detalle_json` es JSONB sin `MutableDict`: se asigna SIEMPRE un dict nuevo.
    NO commitea y NO toca `estado`.
    """
    detalle = dict(pago.detalle_json) if isinstance(pago.detalle_json, dict) else {}
    detalle[CLAVE_AVISO_SIN_RESULTADO] = ahora.isoformat()
    pago.detalle_json = detalle


def _mensaje_sin_resultado(pago: Pago) -> str:
    """Texto del aviso al admin (campana del panel). Sin datos del pagador."""
    referencia = str(getattr(pago, "external_reference", "") or "?")
    monto = int(getattr(pago, "monto_clp", 0) or 0)
    numero = int(getattr(pago, "id", 0) or 0)
    return (
        f"⚠️ El cobro automático {referencia} lleva más de 24 h 'en proceso' en "
        f"Mercado Pago y MP todavía no confirmó el resultado (pago #{numero}, "
        f"${monto} CLP). NO se acreditó nada todavía: revísalo en el panel de "
        "Mercado Pago antes de tocar el plan del alumno.")


def resolver_cobros_en_proceso(db: Session, *, ahora: Optional[datetime] = None,
                               horas: int = HORAS_POR_DEFECTO,
                               tenant_id: Optional[int] = None) -> dict:
    """Resuelve los pagos `en_proceso` consultando el estado real en MP.

    Devuelve `{"consultados", "aprobados", "rechazados", "sin_resultado", "errores"}`:
      * `consultados` — pagos candidatos a los que se les preguntó a MP;
      * `aprobados` — MP confirmó aprobado y se aplicaron por `procesar_cobro`;
      * `rechazados` — MP confirmó rechazado/cancelado ⇒ el PAGO pasó a `rechazado`;
      * `sin_resultado` — MP sigue `processed` sin `payment` (o el pago cambió
        mientras tanto): NO se toca; si es la primera vez, se avisa al ADMIN;
      * `errores` — MP falló, excepción inesperada o el cobro no se pudo aplicar.

    `tenant_id=None` = todos los boxes (como lo corre el cron). `ahora` se puede
    inyectar para probar la ventana de `horas`.
    """
    ahora = ahora or ahora_santiago()
    corte = ahora - timedelta(hours=horas)
    resumen = {"consultados": 0, "aprobados": 0, "rechazados": 0,
               "sin_resultado": 0, "errores": 0}
    aprobaciones: list = []   # [(pago_id, cobro)]: se aplican DESPUÉS, ruta normal
    rechazos: list = []       # [(pago_id, estado_mp)]: se marcan al final
    avisos: list = []         # [pago_id]: sin resultado y SIN aviso previo (se avisa al final)

    # ── 1) Consultar MP y clasificar (acá NO se escribe nada) ──
    for pago in _candidatos(db, corte, tenant_id).all():
        pago_id = int(pago.id)
        cobro_id = _id_del_cobro(pago.external_reference)
        resumen["consultados"] += 1
        if not cobro_id:
            resumen["errores"] += 1
            logger.warning(
                "Resolución en_proceso: el pago #%s tiene una external_reference sin "
                "id de cobro (%r); se omite", pago_id, pago.external_reference)
            continue
        try:
            cobro = mp.leer_cobro_autorizado(cobro_id)
        except mp.ErrorMercadoPago as error:
            resumen["errores"] += 1
            logger.warning(
                "Resolución en_proceso: no se pudo leer el cobro %s del pago #%s "
                "(%s); se reintenta mañana", cobro_id, pago_id,
                type(error).__name__)
            continue
        except Exception:  # noqa: BLE001 - un pago roto no aborta el lote
            resumen["errores"] += 1
            logger.exception(
                "Resolución en_proceso: error inesperado al leer el cobro %s del "
                "pago #%s; se sigue", cobro_id, pago_id)
            continue

        estado = suscripciones_mp.estado_pago_desde_cobro(cobro or {})
        if estado == "aprobado":
            aprobaciones.append((pago_id, dict(cobro or {})))
        elif estado in ESTADOS_QUE_RECHAZAN:
            rechazos.append((pago_id, estado))
        else:
            resumen["sin_resultado"] += 1
            logger.info(
                "Resolución en_proceso: el pago #%s sigue %r en MP (sin resultado); "
                "no se toca", pago_id, estado or "?")
            if not aviso_sin_resultado_enviado(pago):
                # Primera vez que queda sin resultado: el aviso al admin sale al final
                # del lote (una sola vez por pago; la marca va en el propio pago).
                avisos.append(pago_id)

    # ── 2) Aprobados: RUTA NORMAL (`procesar_cobro`), sin duplicar renovación ni caja ──
    for pago_id, cobro in aprobaciones:
        if not str(cobro.get("preapproval_id") or "").strip():
            # MP no lo mandó: se usa el snapshot del propio pago (lo guarda
            # `procesar_cobro` en `detalle_json`).
            pago = db.query(Pago).filter(Pago.id == pago_id).first()
            preapproval = _preapproval_del_pago(pago) if pago is not None else ""
            if preapproval:
                cobro["preapproval_id"] = preapproval
        try:
            resultado = suscripciones_mp.procesar_cobro(db, cobro)
        except Exception:  # noqa: BLE001 - el cobro se reintenta en la próxima pasada
            db.rollback()
            resumen["errores"] += 1
            logger.exception(
                "Resolución en_proceso: `procesar_cobro` falló para el pago #%s; se "
                "sigue con el siguiente", pago_id)
            continue
        if resultado in SIN_APLICAR:
            resumen["errores"] += 1
            logger.warning(
                "Resolución en_proceso: MP dice aprobado para el pago #%s pero el "
                "cobro NO se pudo aplicar (%s)", pago_id, resultado)
            continue
        resumen["aprobados"] += 1
        logger.info(
            "Resolución en_proceso: cobro del pago #%s aplicado como aprobado "
            "(resultado=%s)", pago_id, resultado)

    # ── 3) Rechazados: se marca SOLO el pago (la suscripción no se toca) ──
    for pago_id, estado_mp in rechazos:
        pago = db.query(Pago).filter(Pago.id == pago_id).first()
        if pago is None or pago.estado != "en_proceso":
            resumen["sin_resultado"] += 1
            logger.info(
                "Resolución en_proceso: el pago #%s ya no está en_proceso (%r); no se "
                "toca", pago_id, None if pago is None else pago.estado)
            continue
        detalle = dict(pago.detalle_json) if isinstance(pago.detalle_json, dict) else {}
        detalle[CLAVE_RESOLUCION] = {
            "estado_mp": estado_mp,
            "estado_anterior": "en_proceso",
            "resuelto_en": ahora.isoformat(),
        }
        pago.detalle_json = detalle
        pago.estado = "rechazado"
        resumen["rechazados"] += 1
        logger.info(
            "Resolución en_proceso: el pago #%s pasó a 'rechazado' (MP status=%s); la "
            "suscripción queda igual", pago_id, estado_mp)

    # ── 4) Sin resultado: avisar al ADMIN una sola vez por pago (no cambia estados) ──
    # `notificar_admins_del_tenant` es el mecanismo que ya usa el módulo (campana del
    # panel). `commit=False`: la transacción es de este lote. NO se le escribe al
    # alumno, NO se cambia `pagos.estado` ni la suscripción.
    avisos_marcados = 0
    for pago_id in avisos:
        pago = db.query(Pago).filter(Pago.id == pago_id).first()
        # Mismo control que la sección 3: entre la consulta a MP y este aviso, el
        # webhook pudo APROBAR el cobro. Avisar "NO se acreditó nada" sería falso y
        # la marca quedaría puesta (el pago ya no está `en_proceso`).
        if pago is None or pago.estado != "en_proceso":
            logger.info(
                "Resolución en_proceso: el pago #%s ya no está en_proceso (%r); no se "
                "avisa", pago_id, None if pago is None else pago.estado)
            continue
        try:
            creados = notificaciones_panel.notificar_admins_del_tenant(
                db, pago.tenant_id, TIPO_AVISO_ADMIN_SIN_RESULTADO,
                _mensaje_sin_resultado(pago), commit=False)
        except Exception:  # noqa: BLE001 - un aviso no frena el lote
            resumen["errores"] += 1
            logger.exception(
                "Resolución en_proceso: no se pudo avisar al admin del cobro sin "
                "resultado del pago #%s; se sigue", pago_id)
            continue
        if not creados:
            # Box sin admins ACTIVOS: no se marca (se reintenta en la próxima pasada).
            logger.info(
                "Resolución en_proceso: el box %s no tiene admins activos para avisar "
                "del pago #%s", pago.tenant_id, pago_id)
            continue
        _marcar_aviso_sin_resultado(pago, ahora)
        avisos_marcados += 1
        logger.info(
            "Resolución en_proceso: avisado(s) %s admin(s) del cobro %s, que sigue sin "
            "resultado en MP (pago #%s)", creados,
            getattr(pago, "external_reference", "?"), pago_id)

    # ── 5) Una sola transacción para los rechazos y las marcas de aviso ──
    if resumen["rechazados"] or avisos_marcados:
        try:
            db.commit()
        except Exception:  # noqa: BLE001 - se revierte y se propaga
            db.rollback()
            logger.exception(
                "Resolución en_proceso: falló el commit de %s rechazo(s) y %s "
                "aviso(s); se revirtió todo", resumen["rechazados"], avisos_marcados)
            raise

    logger.info("Resolución en_proceso: %s", resumen)
    return resumen
