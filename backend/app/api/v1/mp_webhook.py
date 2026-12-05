"""
Webhook de Mercado Pago para **Planes y suscripciones** (`POST /api/v1/mp/webhook`).

Por qué hay DOS webhooks y este no reemplaza al otro:

* `/api/v1/pagos/webhook/mercadopago` es el webhook de **cobros** (Checkout Pro):
  firma HMAC obligatoria, `MERCADOPAGO_WEBHOOK_SECRET` fail-closed y sólo procesa
  `type=payment` (los demás topics se registran y se cortan).
* Este es el que se configura en el panel de MP para **suscripciones**. Procesa
  `type=subscription_preapproval` (estado del cobro recurrente) y
  `type=subscription_authorized_payment` (cada cobro mensual).
* Además acepta `type=payment` (Checkout Pro: la compra de UN plan o del Bazar) y
  lo delega en el MISMO camino firmado del webhook de cobros
  (`services/pagos.procesar_aviso_pago`). Motivo: en el panel de MP la URL de
  notificación se configura UNA sola vez por aplicación; si el admin la registra
  acá, un cobro real no puede quedar ignorado sólo por el topic.

Regla de oro: **siempre 200**. MP corta a los 22 s, reintenta cada 15 min y un 5xx
por "ese id no existe" (la simulación del panel manda ids de prueba como `123456`)
sólo genera reintentos inútiles. Todo lo que puede fallar —red, 404, 401, 5xx,
respuesta que no es JSON, error de base— se loguea y se traduce a 200.

Excepción deliberada (fail-closed): los topics que **mueven plata** responden 401
(firma ausente o inválida) o 503 (sin `MERCADOPAGO_WEBHOOK_SECRET`), igual que el
webhook de cobros, con el MISMO secreto:
  * `type=payment` (Checkout Pro: activa un plan),
  * `subscription_preapproval` / `preapproval` (alta y estado del débito automático),
  * `subscription_authorized_payment` (cada cobro mensual: extiende el plan).
Un aviso sin firma verificable no se lee ni se aplica; el intento queda en el log.
Los topics ignorados (plantillas, ajenos, sin `data.id` válido) siguen dando 200.

Eso es seguro porque el endpoint NO confía en el body:

1. **Sin autenticación de usuario**: MP no manda JWT. Es público, pero el body sólo
   aporta `type` y `data.id`; el estado real se RELEE en MP con el token del servidor
   (`GET /preapproval/{id}` o `GET /authorized_payments/{id}`). Un body manipulado no
   puede declarar "autorizado" ni cambiar un monto.
2. **`data.id` validado** con `fullmatch` antes de armar la URL: el id viene de un
   endpoint público y no puede convertirse en un path traversal.
3. **Capacidad acotada**: sólo se pueden tocar suscripciones que ya existen en el box
   y que MP confirma (el vínculo lo resuelve `services/suscripciones_mp.py`). Un id
   ajeno o inventado termina en un log `sin_suscripcion` y no escribe nada.
4. **Idempotente**: el estado no se reescribe dos veces y cada cobro se registra una
   sola vez (`pagos.external_reference` UNIQUE).

⚠️ El access token NUNCA se loguea ni se devuelve: sólo el id, el status HTTP y el
tipo de excepción.
"""
import logging
import re
from typing import Optional

import httpx
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.rate_limit import LIMIT_WEBHOOK_MP, limiter
from app.db.database import get_db
from app.services import mercadopago_cliente as mp
from app.services import pagos
from app.services import suscripciones_mp
from app.utils.santiago import ahora_santiago

logger = logging.getLogger(__name__)

router = APIRouter()

URL_PREAPPROVAL = "https://api.mercadopago.com/preapproval"
URL_COBRO_AUTORIZADO = "https://api.mercadopago.com/authorized_payments"
TIMEOUT_SEGUNDOS = 10.0

# Topics cuyo `data.id` ES un id de `preapproval`.
# (`preapproval` es el nombre viejo del mismo topic; MP manda los dos según la
# versión del panel.)
TOPICOS_PREAPPROVAL = frozenset({"subscription_preapproval", "preapproval"})

# Topic de cada cobro mensual: su `data.id` es un `authorized_payment`, no un
# preapproval, y se lee en OTRA ruta de la API.
TOPICO_COBRO = "subscription_authorized_payment"

# Topic de Checkout Pro (compra de UN plan o del Bazar). No se procesa acá: se
# delega en `services/pagos.procesar_aviso_pago`, el mismo camino del webhook de
# cobros, con la MISMA firma HMAC. Así da igual cuál de las dos URLs quedó
# registrada en el panel de MP.
TOPICO_PAGO = "payment"

# Topics de suscripción: los dos cuyo `data.id` se lee en la API de Suscripciones
# (`preapproval` / `authorized_payments`). Los procesan los DOS endpoints de
# webhook con el MISMO camino y la MISMA firma (ver `procesar_aviso_suscripcion`).
TOPICOS_SUSCRIPCION = TOPICOS_PREAPPROVAL | {TOPICO_COBRO}

# `pagos_eventos.tipo` es VARCHAR(30) y `subscription_authorized_payment` mide 31
# caracteres: la BITÁCORA guarda el topic recortado (es una columna de log; el
# `tipo` completo se usa para decidir y viaja entero en el log). Recortar acá es
# preferible a una migración para un campo de auditoría.
LARGO_TIPO_BITACORA = 30


# Forma de un id de MP. Se valida ANTES de armar la URL: el id viene del body de un
# endpoint público y no puede convertirse en un path traversal. `fullmatch` (y no
# `match`) para que el patrón cubra TODO el string y no sólo su comienzo; el `strip()`
# previo ya saca los espacios/saltos de los extremos.
_ID_VALIDO = re.compile(r"[A-Za-z0-9_-]{1,64}")

# Topics de suscripciones cuyo `data.id` no es ni un preapproval ni un cobro (es un
# `preapproval_plan`, o sea la PLANTILLA, no la suscripción de una persona): se
# reconocen para el log y se cortan sin consultar nada.
TOPICOS_SIN_LECTURA = frozenset({"subscription_preapproval_plan", "plan"})

# Seam de tests: `tests/test_mp_webhook_suscripciones*.py` inyecta un
# `httpx.MockTransport` acá para simular 404/401/timeout sin red.
TRANSPORT: Optional[httpx.BaseTransport] = None


def _leer(url_base: str, recurso_id: str) -> Optional[dict]:
    """`GET {url_base}/{id}` en MP. NUNCA lanza: devuelve `None` si falla.

    Todo lo que puede salir mal (token vacío, DNS, TLS, timeout, 401, 404,
    respuesta que no es JSON) se loguea y se traduce a `None`: el webhook responde
    200 igual. Los mensajes sólo llevan el id, el status HTTP y el nombre de la
    excepción — nunca el token.
    """
    token = (settings.MERCADOPAGO_ACCESS_TOKEN or "").strip()
    if not token:
        logger.warning(
            "Webhook MP suscripciones: MERCADOPAGO_ACCESS_TOKEN vacío; no se "
            "consulta el recurso %s", recurso_id)
        return None

    recurso = url_base.rsplit("/", 1)[-1]
    try:
        with httpx.Client(timeout=TIMEOUT_SEGUNDOS,
                          transport=TRANSPORT) as cliente:
            respuesta = cliente.get(
                f"{url_base}/{recurso_id}",
                headers={"Authorization": f"Bearer {token}"},
            )
    except Exception as error:  # noqa: BLE001 - red: el webhook no puede fallar
        logger.warning(
            "Webhook MP suscripciones: falló la consulta de %s/%s (%s)",
            recurso, recurso_id, type(error).__name__)
        return None

    if respuesta.status_code != 200:
        # 404 = id de prueba/inexistente (la simulación del panel usa 123456);
        # 401 = token sin permiso; 5xx = MP caído. Los tres son "no se pudo
        # leer", no un error del endpoint.
        logger.warning(
            "Webhook MP suscripciones: %s/%s no se pudo leer (status=%s)",
            recurso, recurso_id, respuesta.status_code)
        return None

    try:
        datos = respuesta.json()
    except ValueError:
        logger.warning(
            "Webhook MP suscripciones: respuesta no JSON para %s/%s",
            recurso, recurso_id)
        return None

    if not isinstance(datos, dict):
        logger.warning(
            "Webhook MP suscripciones: %s/%s no devolvió un objeto",
            recurso, recurso_id)
        return None

    return datos


def _leer_preapproval(recurso_id: str) -> Optional[dict]:
    """`GET /preapproval/{id}`: estado REAL de la suscripción recurrente."""
    return _leer(URL_PREAPPROVAL, recurso_id)


def _leer_cobro_autorizado(recurso_id: str) -> Optional[dict]:
    """`GET /authorized_payments/{id}`: monto, fecha y estado de un cobro mensual."""
    return _leer(URL_COBRO_AUTORIZADO, recurso_id)


def _validar_firma(request: Request, recurso_id: str, etiqueta: str) -> Optional[str]:
    """Valida la firma HMAC del aviso y devuelve el `x-request-id` del pedido.

    Fail-closed y compartida por los DOS caminos que pueden mover plata: `payment`
    (Checkout Pro) y los topics de suscripción (`preapproval` y
    `authorized_payment`, que activan o extienden un plan pago). Sin
    `MERCADOPAGO_WEBHOOK_SECRET` responde **503**; con una firma ausente, vencida o
    mal firmada responde **401** y deja el intento en el log (con el `request_id` y
    la IP, nunca con el header completo).
    """
    secreto = (settings.MERCADOPAGO_WEBHOOK_SECRET or "").strip()
    if not secreto:
        logger.error(
            "Webhook MP (%s) rechazado: MERCADOPAGO_WEBHOOK_SECRET vacío", etiqueta)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Webhook de pagos no configurado")

    x_signature = request.headers.get("x-signature")
    x_request_id = request.headers.get("x-request-id")
    try:
        mp.validar_firma(x_signature, x_request_id, recurso_id, secreto)
    except mp.FirmaInvalida as error:
        logger.warning(
            "Webhook MP (%s) con firma inválida (%s, request_id=%s, ip=%s)",
            etiqueta, error.motivo, x_request_id,
            request.client.host if request.client else "?")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Firma inválida")
    except mp.ErrorMercadoPago as error:  # SDK ausente o roto
        logger.error("Webhook MP (%s) sin validador disponible: %s", etiqueta, error)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Webhook de pagos no disponible")
    return x_request_id


def _tipo_bitacora(tipo) -> Optional[str]:
    """Topic como entra en `pagos_eventos.tipo` (VARCHAR(30)); `None` si viene vacío."""
    return (str(tipo or "").strip()[:LARGO_TIPO_BITACORA]) or None


def _registrar_bitacora(db: Session, *, notificacion_id: Optional[str],
                        tipo: Optional[str], recurso_id: Optional[str],
                        request_id: Optional[str],
                        ts_header: Optional[str]):
    """Anota el aviso de suscripción en `pagos_eventos` (helper de `services/pagos`).

    Hallazgo #15: hasta acá los avisos de `preapproval` / `authorized_payment` NO
    dejaban ninguna fila en la bitácora (sólo log), así que no había forma de
    auditar qué llegó, con qué firma y qué se hizo con eso.

    Es BEST-EFFORT: la bitácora no puede tumbar el aviso del dinero. Si no hay
    `notificacion_id` (MP no lo mandó) o el `UNIQUE` dice que ya está anotado, el
    helper devuelve `None` y el aviso se procesa igual —el estado y los cobros ya
    son idempotentes por su cuenta—.

    Se guarda `firma_valida=True` porque sólo se llama después de validar la
    firma, más el `recurso_id` (`data.id`) y, al cerrar, el `resultado`
    (`_cerrar_bitacora`).
    """
    if not notificacion_id:
        return None
    try:
        return pagos.registrar_evento(
            db, notificacion_id=notificacion_id, tipo=_tipo_bitacora(tipo),
            recurso_id=(str(recurso_id)[:64] if recurso_id else None),
            firma_valida=True, request_id=request_id, ts_header=ts_header)
    except Exception as error:  # noqa: BLE001 - la bitácora es best-effort
        try:
            db.rollback()
        except Exception:  # pragma: no cover - la sesión ya está rota
            pass
        logger.warning(
            "Webhook MP (%s): no se pudo anotar el aviso %s en pagos_eventos (%s)",
            tipo or "?", str(notificacion_id)[:64], type(error).__name__)
        return None


def _cerrar_bitacora(db: Session, evento, resultado: str,
                     procesado: bool = True) -> None:
    """Cierra la fila de `pagos_eventos` con el `resultado` real del aviso.

    `procesado=False` deja `procesado_en` en NULL: la fila queda visible como
    pendiente (es lo que hace `services/pagos` con un aviso que no se pudo aplicar).
    """
    if evento is None:
        return
    try:
        evento.resultado = str(resultado or "")[:40]
        if procesado:
            evento.procesado_en = ahora_santiago()
        db.commit()
    except Exception as error:  # noqa: BLE001 - best-effort
        db.rollback()
        logger.warning(
            "Webhook MP: no se pudo cerrar el aviso %s de pagos_eventos (%s)",
            str(getattr(evento, "notificacion_id", "?"))[:64],
            type(error).__name__)


def procesar_aviso_suscripcion(db: Session, *, tipo: Optional[str],
                               recurso_id: Optional[str],
                               notificacion_id: Optional[str] = None,
                               request_id: Optional[str] = None,
                               ts_header: Optional[str] = None) -> str:
    """Aplica un aviso de `preapproval` / `authorized_payment` YA autenticado.

    Es el camino ÚNICO de los topics de suscripción, compartido por los DOS
    endpoints de webhook de Mercado Pago (hallazgo #23): el de suscripciones
    (`POST /api/v1/mp/webhook`) y el de cobros
    (`POST /api/v1/pagos/webhook/mercadopago`). En el panel de MP la URL de
    notificación se configura UNA sola vez por aplicación, así que da igual cuál de
    las dos quedó registrada: un `subscription_preapproval` o un
    `subscription_authorized_payment` se aplica por acá en los dos casos.

    NO valida la firma: la valida el llamador, con el MISMO
    `MERCADOPAGO_WEBHOOK_SECRET` (fail-closed 401/503). Este camino sólo se ejecuta
    DESPUÉS de esa validación.

    Devuelve el `resultado` (`actualizada`, `cobro_registrado`, `duplicado`,
    `no_leido`, `error`, `ignorado`, ...). Nunca lanza: MP corta a los 22 s y
    reintenta cada 15 min.

    Hallazgo #15: CADA aviso deja su fila en `pagos_eventos` (helper de
    `services/pagos.registrar_evento`): `firma_valida=True`, el `recurso_id`
    (`data.id`), el `request_id`/`ts` del encabezado y, al terminar, el
    `resultado` real. Si no hay `notificacion_id` o la bitácora falla, el aviso se
    procesa igual (es best-effort).
    """
    if tipo not in TOPICOS_SUSCRIPCION:
        logger.info("Webhook MP (%s): topic sin nada que leer; se ignora",
                    tipo or "?")
        return "ignorado"
    # `fullmatch` para que el id (que viene de un endpoint público) no pueda
    # convertirse en un path traversal de la URL de MP.
    if not recurso_id or not _ID_VALIDO.fullmatch(str(recurso_id)):
        logger.info("Webhook MP (%s): sin data.id válido; se ignora", tipo or "?")
        return "ignorado"

    evento = _registrar_bitacora(
        db, notificacion_id=notificacion_id, tipo=tipo, recurso_id=recurso_id,
        request_id=request_id, ts_header=ts_header)

    if tipo in TOPICOS_PREAPPROVAL:
        recurso = _leer_preapproval(recurso_id)
    else:
        recurso = _leer_cobro_autorizado(recurso_id)

    if recurso is None:
        # MP no lo pudo confirmar (id de prueba, 401, timeout...): 200 y afuera.
        _cerrar_bitacora(db, evento, "no_leido")
        return "no_leido"

    try:
        if tipo in TOPICOS_PREAPPROVAL:
            resultado = suscripciones_mp.procesar_preapproval(db, recurso)
        else:
            resultado = suscripciones_mp.procesar_cobro(db, recurso)
    except Exception:  # noqa: BLE001 - nunca 5xx: MP reintenta y no arregla nada
        db.rollback()
        logger.exception(
            "Webhook MP (%s): fallo al aplicar el aviso %s",
            tipo, str(recurso_id)[:64])
        # `procesado_en` queda NULL: la fila se ve como pendiente en la bitácora.
        _cerrar_bitacora(db, evento, "error", procesado=False)
        return "error"

    logger.info("Webhook MP (%s): %s -> %s", tipo, str(recurso_id)[:64], resultado)
    _cerrar_bitacora(db, evento, resultado)
    return resultado


def _procesar_pago(db: Session, request: Request, *, recurso_id: str,
                   notificacion_id: str) -> dict:
    """Aviso `type=payment`: firma HMAC obligatoria y el camino del webhook de cobros.

    Es una de las ramas de este endpoint que puede responder 401/503 (fail-closed):
    acá se activa un plan con dinero real, así que una firma que no se puede
    verificar no se procesa. El estado y el monto NO salen del body: los relee
    `pagos.procesar_aviso_pago` en Mercado Pago con el token del servidor.
    """
    x_request_id = _validar_firma(request, recurso_id, "payment")

    resultado = pagos.procesar_aviso_pago(
        db, notificacion_id=notificacion_id, tipo=TOPICO_PAGO,
        recurso_id=recurso_id, request_id=x_request_id,
        ts_header=mp.ts_de_firma(request.headers.get("x-signature")))
    logger.info("Webhook MP (payment): %s -> %s", recurso_id[:64], resultado)
    return {"ok": True, "resultado": resultado}


@router.post("/webhook")
@limiter.limit(LIMIT_WEBHOOK_MP)
def webhook_suscripciones(
    request: Request,
    tipo_query: Optional[str] = Query(None, alias="type"),
    data_id_query: Optional[str] = Query(None, alias="data.id"),
    cuerpo: Optional[dict] = Body(default=None),
    db: Session = Depends(get_db),
):
    """Notificación de Planes y suscripciones de Mercado Pago. Público.

    Responde 200 siempre (ver el docstring del módulo) SALVO cuando la firma no se
    puede verificar o falta el secreto (**401/503**, fail-closed). Eso aplica a los
    topics que mueven plata: `type=payment` (Checkout Pro, delegado en el camino
    firmado del webhook de cobros), `subscription_preapproval`/`preapproval` y
    `subscription_authorized_payment` — los tres usan el MISMO
    `MERCADOPAGO_WEBHOOK_SECRET`. Los topics ignorados (plantillas, ajenos, sin
    `data.id` válido) siguen respondiendo 200 sin firma.

    El body sólo aporta `type` y `data.id`: el estado y el monto salen de MP,
    nunca de acá.
    """
    cuerpo = cuerpo if isinstance(cuerpo, dict) else {}
    datos = cuerpo.get("data")
    id_en_body = datos.get("id") if isinstance(datos, dict) else None
    # SIN truncar: recortar un id de 65 caracteres lo convertiría en OTRO id
    # (válido) y consultaría un recurso ajeno. `_ID_VALIDO` lo rechaza.
    recurso_id = str(data_id_query or id_en_body or "").strip()
    tipo = str(tipo_query or cuerpo.get("type") or cuerpo.get("topic")
               or "").strip()[:40]

    logger.info(
        "Webhook MP suscripciones recibido: type=%s data.id=%s action=%s "
        "request_id=%s", tipo or "?", recurso_id[:64] or "?",
        cuerpo.get("action") or "?",
        request.headers.get("x-request-id") or "?")

    if tipo == TOPICO_PAGO:
        # Checkout Pro (un plan o el Bazar): firma + relectura en MP + `activar_plan`.
        # Sin `data.id` válido no hay nada que firmar ni que consultar.
        if not recurso_id or not _ID_VALIDO.fullmatch(recurso_id):
            logger.info("Webhook MP (payment): sin data.id válido; se ignora")
            return {"ok": True, "resultado": "ignorado"}
        return _procesar_pago(
            db, request, recurso_id=recurso_id,
            notificacion_id=str(cuerpo.get("id") or "").strip()[:64])

    if tipo in TOPICOS_SIN_LECTURA:
        logger.info("Webhook MP suscripciones: topic %s (plantilla, no una "
                    "suscripción); se ignora", tipo)
        return {"ok": True, "resultado": "ignorado"}

    if tipo not in TOPICOS_PREAPPROVAL and tipo != TOPICO_COBRO:
        # Topic ajeno o desconocido: 200 para que MP no reintente. (`payment` ya
        # se resolvió arriba, por el camino firmado del webhook de cobros.)
        logger.info("Webhook MP suscripciones: topic %s sin nada que leer; se "
                    "ignora", tipo or "?")
        return {"ok": True, "resultado": "ignorado"}

    if not recurso_id or not _ID_VALIDO.fullmatch(recurso_id):
        logger.info("Webhook MP suscripciones: sin data.id válido; se ignora")
        return {"ok": True, "resultado": "ignorado"}

    # ── Firma OBLIGATORIA en los topics de suscripción ──────────────────────
    # `preapproval` y `authorized_payment` cambian el estado de un plan PAGO (alta,
    # renovación, cupo), así que un aviso sin firma verificable no se lee ni se
    # aplica: 401 (firma ausente/inválida) o 503 (sin secreto), igual que `payment`
    # y con el MISMO `MERCADOPAGO_WEBHOOK_SECRET`. Los topics ignorados de arriba
    # (plantillas, ajenos, sin `data.id`) siguen respondiendo 200 sin firma.
    _validar_firma(request, recurso_id, tipo)

    # Mismo camino que el webhook de cobros (`/pagos/webhook/mercadopago`) para
    # estos topics: leer el recurso en MP, aplicarlo y anotarlo en `pagos_eventos`.
    resultado = procesar_aviso_suscripcion(
        db, tipo=tipo, recurso_id=recurso_id,
        notificacion_id=str(cuerpo.get("id") or "").strip()[:64],
        request_id=request.headers.get("x-request-id"),
        ts_header=mp.ts_de_firma(request.headers.get("x-signature")))
    return {"ok": True, "resultado": resultado}
