"""
Endpoints de pago online (Mercado Pago Checkout Pro).

| Método | Ruta | Quién | Qué hace |
|---|---|---|---|
| GET | `/pagos/disponibilidad` | autenticado | ¿se muestra el botón? (`MERCADOPAGO_HABILITADO` + credenciales) |
| POST | `/pagos/membresia` | alumno con acceso completo | solicitud + pago + `init_point` |
| POST | `/pagos/bazar` | alumno con acceso completo | pedido (reserva stock) + pago + `init_point` |
| GET | `/pagos/mi-cobro-automatico` | alumno dueño | estado de SU cobro automático (`null` si no tiene) |
| POST | `/pagos/mi-cobro-automatico/cancelar` | alumno dueño | cancela SU cobro automático en MP (no toca el acceso) |

| GET | `/pagos/{id}` | dueño o staff del box | estado del cobro + si ya se aplicó (polling del retorno) |
| POST | `/pagos/{id}/cancelar` | dueño del pago o admin | cierra el checkout ABANDONADO (`pendiente`/`en_proceso`) |
| POST | `/pagos/webhook/mercadopago` | NADIE (público, firmado) | el estado real del pago |

El monto SIEMPRE lo calcula el backend; el front sólo recibe `init_point` y
redirige (Checkout Pro: la tarjeta nunca pasa por el box).

`MERCADOPAGO_HABILITADO=false` (default) ⇒ los POST responden 503 con "usa
transferencia": la rama se puede desplegar sin encender nada.
"""
import logging
from typing import Optional

from fastapi import (
    APIRouter, Body, Depends, HTTPException, Query, Request, status,
)
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.v1 import mp_webhook as mp_webhook_api
from app.core.config import settings
from app.core.dependencies import get_current_user, require_full_access
from app.core.rate_limit import LIMIT_CRITICO, LIMIT_WEBHOOK_MP, limiter
from app.db.database import get_db
from app.models.pago import Pago
from app.models.pago import PagoEvento  # noqa: F401  (tipo del evento del webhook)
from app.models.plan import Plan
from app.models.suscripcion import Suscripcion
from app.services.auditoria_service import registrar_auditoria
from app.schemas.pago import (
    PagoBazarRequest, PagoCreacionResponse, PagoDisponibleResponse,
    PagoEstadoResponse, PagoMembresiaRequest, SuscripcionMpRequest,
    SuscripcionMpResponse,
)
from app.services import mercadopago_cliente as mp
from app.services import certificado_estudiante
from app.services import pagos
from app.services import suscripciones_mp
from app.utils.santiago import ahora_santiago

logger = logging.getLogger(__name__)

router = APIRouter()

# Personal del box: puede ver el estado de cualquier pago de su tenant.
ROLES_STAFF = ("coach", "admin", "administrador")
# Cancelar es una acción de NEGOCIO (cierra la solicitud y libera el guard del
# alumno), no una lectura: sólo el dueño del pago o un admin. El coach ve el
# estado con `GET /pagos/{id}`, pero no cancela cobros ajenos.
ROLES_ADMIN = ("admin", "administrador")

# ── El cobro automático es SÓLO del alumno (hallazgo #29) ────────────────────
# `POST /pagos/suscripcion` crea un `preapproval` a nombre del usuario del token:
# un `payer_email`, una tarjeta y un cargo mensual que el alumno autoriza. El staff
# (coach/admin) pasa `require_full_access` por diseño, pero NUNCA debe poder
# iniciar el cobro recurrente de otro: terminaría con una suscripción de MP a
# nombre del staff y un plan del box a nombre del alumno. Sólo `alumno` entra.
MENSAJE_SOLO_ALUMNOS = (
    "Sólo un alumno puede activar el cobro automático de su plan. El staff "
    "activa planes por el panel (mesón o aprobación manual)."
)


def _rol_de(current_user: dict) -> str:
    """El rol del token como texto (`admin`, `alumno`, ...).

    `current_user["rol"]` puede venir como miembro de `RolUsuario` (que es un
    `str`, enum) o como string: acá se normaliza a texto en minúsculas.
    """
    rol = current_user.get("rol")
    return str(getattr(rol, "value", rol) or "").strip().lower()



def _no_disponible(error: mp.PagoOnlineNoDisponible) -> HTTPException:
    """503 con un mensaje accionable (nunca un 500 ni un `init_point` vacío)."""
    logger.info("Pago online no disponible: %s", error.motivo)
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=("El pago online no está disponible en este momento. "
                "Puedes pagar por transferencia."),
    )


def _error_pago(error: pagos.ErrorPago) -> HTTPException:
    return HTTPException(status_code=error.status_code, detail=error.detalle)


def _verificar_certificado_estudiante(db: Session, current_user: dict, plan,
                                      *, cobro_automatico: bool = False) -> None:
    """Reglas del certificado al comprar un plan de ESTUDIANTE (403 si bloquea).

    Sólo se consulta cuando el plan pide certificado (`requiere_certificado_
    estudiante`): los planes NORMALES no cambian (regla E). La decisión es la MISMA
    función pura que prueban los tests (`services/certificado_estudiante`); acá sólo
    se traduce a un 403 con el mensaje en tuteo. La regla vive en el backend, no en
    la pantalla.

    `cobro_automatico=True` (POST /pagos/suscripcion) exige ADEMÁS el certificado
    APROBADO (regla C): antes de eso no se le pide ninguna autorización a MP.
    """
    if plan is None or not getattr(plan, "requiere_certificado_estudiante", False):
        return
    ultimo = certificado_estudiante.ultimo_certificado_de_alumno(
        db, tenant_id=current_user["tenant_id"],
        alumno_id=current_user["usuario_id"])
    resultado = certificado_estudiante.estado_compra_plan_estudiante(
        ultimo, ahora_santiago())
    if certificado_estudiante.esta_bloqueada(resultado):
        logger.info(
            "Compra de plan de estudiante BLOQUEADA (%s) para el usuario %s",
            resultado, current_user.get("usuario_id"))
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=certificado_estudiante.mensaje_bloqueo(resultado))
    if cobro_automatico and not \
            certificado_estudiante.puede_cobro_automatico_estudiante(ultimo):
        logger.info(
            "Cobro automático de plan de estudiante rechazado: certificado no "
            "aprobado (usuario %s)", current_user.get("usuario_id"))
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=certificado_estudiante.MENSAJE_COBRO_AUTOMATICO)


@router.get("/disponibilidad", response_model=PagoDisponibleResponse)
def disponibilidad_pago():
    """¿Se puede ofrecer "Pagar con Mercado Pago" en esta instalación?

    Lo consulta el front en Solicitar plan y en el Bazar. Es PÚBLICO a propósito (no
    lleva `Depends`): la pantalla de planes se mira antes de tener cuenta. No expone
    credenciales ni el modo (test/producción): sólo dos booleanos.

    `suscripcion_recurrente_habilitada` es la MISMA bandera que valida
    `suscripciones_mp.crear_suscripcion_mp` antes de crear el `preapproval`: con la
    bandera en false la casilla "Pagar automáticamente cada mes" no se muestra y el
    backend rechaza el alta recurrente. Hoy está apagada por default.
    """
    return {
        "habilitado": mp.habilitado(),
        "suscripcion_recurrente_habilitada":
            suscripciones_mp.suscripcion_recurrente_habilitada(),
    }


@router.post("/membresia", response_model=PagoCreacionResponse)
@limiter.limit(LIMIT_CRITICO)
def pagar_membresia(
    request: Request,
    datos: PagoMembresiaRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_full_access),
):
    """Crea la solicitud de plan (sin voucher) y devuelve el `init_point` de MP.

    `require_full_access` bloquea a los alumnos en plan de prueba, igual que el
    resto de las secciones de pago.
    """
    # Reglas D/E: si el plan es de ESTUDIANTE, el certificado tiene que estar en
    # regla (primera vez, aprobado o pendiente de ≤48 h). Los planes normales no
    # pasan por acá.
    _verificar_certificado_estudiante(
        db, current_user, db.query(Plan).filter(Plan.id == datos.plan_id).first())
    try:
        return pagos.crear_pago_membresia(
            db,
            current_user=current_user,
            plan_id=datos.plan_id,
            certificado_estudiante_url=datos.certificado_estudiante_url,
        )
    except mp.PagoOnlineNoDisponible as error:
        raise _no_disponible(error)
    except pagos.ErrorPago as error:
        if error.codigo:
            # Motivo corto y estable (`{"codigo": ..., "detail": ...}`): el front
            # lo usa para abrir el aviso del plan diferido sin leer el texto.
            return JSONResponse(
                status_code=error.status_code,
                content={"codigo": error.codigo, "detail": error.detalle})
        raise _error_pago(error)


@router.post("/suscripcion", response_model=SuscripcionMpResponse)
@limiter.limit(LIMIT_CRITICO)
def suscribirse_con_mercadopago(
    request: Request,
    datos: SuscripcionMpRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_full_access),
):
    """Crea la suscripción RECURRENTE del plan y devuelve su `init_point`.

    Distinto de `/membresia` (un pago único de Checkout Pro): acá MP cobra solo
    todos los meses con la autorización que el alumno da en su checkout. La fila
    nace `pendiente` y el acceso lo abre el webhook cuando llega `authorized`, así
    que este endpoint NUNCA adelanta el plan.

    Mismo guard que el resto de las secciones de pago (`require_full_access`) MÁS
    uno propio (hallazgo #29): **sólo el rol `alumno`** puede iniciar el cobro
    automático. `require_full_access` deja pasar al staff (coach/admin) porque es
    su guard de secciones pagas, y un `preapproval` abierto con el token del staff
    sería un cobro mensual a su nombre por el plan de otra persona. El staff
    activa planes por el panel, no por acá: 403 con el motivo.
    """
    if _rol_de(current_user) != "alumno":
        logger.info(
            "Cobro recurrente rechazado: el usuario %s tiene rol %r (sólo alumno)",
            current_user.get("usuario_id"), _rol_de(current_user))
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=MENSAJE_SOLO_ALUMNOS)

    # Regla C: el cobro automático de un plan de ESTUDIANTE sólo se crea con el
    # certificado APROBADO por el admin. Antes de eso NO se llama a Mercado Pago:
    # ninguna autorización queda abierta.
    _verificar_certificado_estudiante(
        db, current_user, db.query(Plan).filter(Plan.id == datos.plan_id).first(),
        cobro_automatico=True)

    try:
        return suscripciones_mp.crear_suscripcion_mp(
            db, current_user=current_user, plan_id=datos.plan_id)
    except mp.PagoOnlineNoDisponible as error:
        raise _no_disponible(error)
    except suscripciones_mp.ErrorSuscripcion as error:
        raise HTTPException(status_code=error.status_code, detail=error.detalle)
    except mp.ErrorMercadoPago as error:  # MP caído o respuesta sin `init_point`
        logger.warning("MP suscripciones: fallo al crear el checkout recurrente: %s",
                       error)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=("Mercado Pago no respondió al crear la suscripción. "
                    "Vuelve a intentarlo en unos minutos."),
        )


# ── Cobro automático del ALUMNO: verlo y cancelarlo ─────────────────────────
# Estados con cobro automático VIVO: `activo` (cobra el mes siguiente), `vencido`
# (MP todavía puede reintentar/renovar) y `pendiente` (el `preapproval` YA existe en
# Mercado Pago: es un débito autorizado que todavía no cobró). Mismo criterio que
# `api/v1/usuarios.ESTADOS_CON_COBRO_AUTOMATICO`.
ESTADOS_CON_COBRO_AUTOMATICO = ("activo", "vencido", "pendiente")


def _exigir_alumno(current_user: dict) -> int:
    """`usuario_id` del token si el rol es `alumno`; 403 con el motivo si no.

    El cobro automático es del ALUMNO (hallazgo #29): el staff activa planes por el
    panel y no tiene un `preapproval` propio que mirar ni cancelar.
    """
    if _rol_de(current_user) != "alumno":
        logger.info(
            "Cobro automático del alumno: rechazado el usuario %s con rol %r",
            current_user.get("usuario_id"), _rol_de(current_user))
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=MENSAJE_SOLO_ALUMNOS)
    return current_user["usuario_id"]


def _suscripcion_recurrente_viva(db: Session, tenant_id: int, usuario_id: int):
    """La suscripción con cobro automático VIVO del alumno (la más nueva) o `None`."""
    return (
        db.query(Suscripcion)
        .filter(
            Suscripcion.tenant_id == tenant_id,
            Suscripcion.usuario_id == usuario_id,
            Suscripcion.mp_preapproval_id.isnot(None),
            Suscripcion.estado.in_(ESTADOS_CON_COBRO_AUTOMATICO),
        )
        .order_by(Suscripcion.fecha_expiracion.desc(), Suscripcion.id.desc())
        .first()
    )


def _cobro_automatico_publico(db: Session, suscripcion) -> dict:
    """Lo que ve el alumno de su cobro automático (sin credenciales ni modo de MP)."""
    plan = db.query(Plan).filter(Plan.id == suscripcion.plan_id).first()
    mp_estado = str(suscripcion.mp_estado or "").strip().lower()
    preapproval_id = (suscripcion.mp_preapproval_id or "").strip()
    return {
        "suscripcion_id": suscripcion.id,
        "estado": str(getattr(suscripcion.estado, "value", suscripcion.estado)),
        "plan_id": suscripcion.plan_id,
        "plan_nombre": plan.nombre if plan is not None else None,
        "monto_clp": plan.precio_clp if plan is not None else None,
        "fecha_expiracion": suscripcion.fecha_expiracion,
        "mp_estado": suscripcion.mp_estado,
        # MP ya lo canceló/pausó (o no hay `preapproval`): no hay botón que ofrecer.
        "puede_cancelar": (bool(preapproval_id)
                           and mp_estado not in suscripciones_mp.MP_ESTADOS_INACTIVA),
    }


def mi_cobro_automatico_del_alumno(db: Session, current_user: dict):
    """El cobro automático del alumno del token (`None` si no tiene)."""
    usuario_id = _exigir_alumno(current_user)
    suscripcion = _suscripcion_recurrente_viva(
        db, current_user["tenant_id"], usuario_id)
    if suscripcion is None:
        return None
    return _cobro_automatico_publico(db, suscripcion)


def cancelar_cobro_automatico_del_alumno(db: Session, current_user: dict,
                                         suscripcion_id: Optional[int] = None) -> dict:
    """Cancela en Mercado Pago el cobro automático del ALUMNO dueño (no del staff).

    `suscripcion_id` es opcional: sin él se cancela el cobro automático VIVO del
    token. Con él se valida la PROPIEDAD: una suscripción de OTRO alumno del box
    responde **403**, y una de otro box (o inexistente) **404** — así no se filtra
    la existencia de filas de otros tenants.

    Misma lógica que el endpoint del admin (`POST /suscripciones/{id}/cancelar-recurrente`):
    **Mercado Pago PRIMERO** y, si no confirma, la base queda SIN CAMBIOS. No toca
    `suscripciones.estado` (lo escribe el webhook `cancelled`) ni el acceso: el
    alumno conserva el periodo que ya pagó.
    """
    usuario_id = _exigir_alumno(current_user)
    tenant_id = current_user["tenant_id"]

    if suscripcion_id is None:
        suscripcion = _suscripcion_recurrente_viva(db, tenant_id, usuario_id)
        if suscripcion is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No tienes un cobro automático activo.")
    else:
        suscripcion = (
            db.query(Suscripcion)
            .filter(Suscripcion.id == suscripcion_id,
                    Suscripcion.tenant_id == tenant_id)
            .first()
        )
        if suscripcion is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Suscripción no encontrada")
        if suscripcion.usuario_id != usuario_id:
            logger.info(
                "Cobro automático: el alumno %s intentó cancelar la suscripción %s "
                "de otro alumno (%s)", usuario_id, suscripcion.id,
                suscripcion.usuario_id)
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Esa suscripción es de otro alumno: no puedes cancelarla.")

    preapproval_id = (suscripcion.mp_preapproval_id or "").strip()
    if not preapproval_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=("Esta suscripción no tiene cobro automático de Mercado Pago: "
                    "no hay nada que cancelar."))

    try:
        datos_mp = mp.cancelar_preapproval(preapproval_id)
    except mp.PagoOnlineNoDisponible:
        logger.warning(
            "MP no disponible al cancelar el cobro automático de la suscripción %s "
            "(alumno %s)", suscripcion.id, usuario_id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=("Mercado Pago no está disponible ahora. El cobro automático NO "
                    "se canceló y no se te descontó nada."),
        )
    except mp.ErrorMercadoPago as error:
        logger.warning(
            "MP: no se pudo cancelar el cobro automático de la suscripción %s "
            "(alumno %s): %s", suscripcion.id, usuario_id, error)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=("Mercado Pago no confirmó la cancelación. El cobro automático "
                    "NO se canceló y no se te descontó nada."),
        )

    # Auditoría best-effort: NUNCA rompe la respuesta (ni deshace lo de MP).
    try:
        registrar_auditoria(
            db,
            tenant_id=tenant_id,
            usuario_id=usuario_id,
            accion="UPDATE",
            entidad="suscripcion",
            entidad_id=suscripcion.id,
            detalle={
                "accion": "cancelar_recurrente",
                "origen": "alumno",
                "usuario_id": suscripcion.usuario_id,
                "mp_preapproval_id": preapproval_id,
                "mp_estado": (datos_mp or {}).get("status"),
                "nota": ("el propio alumno canceló el cobro automático; conserva su "
                         "acceso hasta el fin del periodo pagado"),
            },
        )
    except Exception as error:  # noqa: BLE001 — best-effort
        logger.warning(
            "No se pudo auditar la cancelación del cobro automático de la "
            "suscripción %s (alumno %s): %s", suscripcion.id, usuario_id, error)

    return {
        "ok": True,
        "mensaje": "Cobro automático cancelado en Mercado Pago",
        "suscripcion_id": suscripcion.id,
        "mp_preapproval_id": preapproval_id,
        "mp_estado": (datos_mp or {}).get("status"),
    }


@router.get("/mi-certificado")
def mi_certificado(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Estado del certificado de estudiante del alumno del token.

    Lo usa la pantalla de Solicitar plan para mostrar el mensaje y deshabilitar el
    pago de los planes de estudiante ANTES de intentarlo; el backend igual responde
    403 al comprar, porque la regla vive acá. Sólo rol `alumno`.
    """
    usuario_id = _exigir_alumno(current_user)
    ultimo = certificado_estudiante.ultimo_certificado_de_alumno(
        db, tenant_id=current_user["tenant_id"], alumno_id=usuario_id)
    resultado = certificado_estudiante.estado_compra_plan_estudiante(
        ultimo, ahora_santiago())
    return {
        "estado": certificado_estudiante.estado_visible(ultimo),
        "compra_plan_estudiante": resultado,
        "bloqueada": certificado_estudiante.esta_bloqueada(resultado),
        "mensaje": certificado_estudiante.mensaje_bloqueo(resultado),
        "puede_cobro_automatico":
            certificado_estudiante.puede_cobro_automatico_estudiante(ultimo),
        "subido_en": certificado_estudiante.subido_en(ultimo),
    }


@router.get("/mi-cobro-automatico")
def mi_cobro_automatico(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """El cobro automático del alumno del token. `null` si no tiene.

    Lo usa la pantalla de Solicitar plan para mostrar "Activo" y el botón de
    cancelar. `GET /pagos/{pago_id}` NO sirve para esto: acá es una SUSCRIPCIÓN, no
    un pago. Va declarada ANTES de `/{pago_id}` por el orden de rutas de FastAPI
    (si no, "mi-cobro-automatico" se leería como un `pago_id`).
    """
    return mi_cobro_automatico_del_alumno(db, current_user)


@router.post("/mi-cobro-automatico/cancelar")
@limiter.limit(LIMIT_CRITICO)
def cancelar_mi_cobro_automatico(
    request: Request,
    suscripcion_id: Optional[int] = Query(
        None,
        description=("Suscripción a cancelar. Sin él, la del cobro automático vivo "
                     "del alumno del token.")),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Cancela el cobro automático del alumno DUEÑO de la suscripción (si no, 403)."""
    return cancelar_cobro_automatico_del_alumno(
        db, current_user, suscripcion_id=suscripcion_id)


@router.post("/bazar", response_model=PagoCreacionResponse)
@limiter.limit(LIMIT_CRITICO)
def pagar_bazar(
    request: Request,
    datos: PagoBazarRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_full_access),
):
    """Crea el pedido (reservando stock) y devuelve el `init_point` de MP."""
    try:
        return pagos.crear_pago_bazar(
            db,
            current_user=current_user,
            producto_id=datos.producto_id,
            cantidad=datos.cantidad,
            # Talla elegida (migración 083): obligatoria si el producto tiene
            # variantes; el servicio valida y descuenta ESA fila.
            variante_id=datos.variante_id,
        )
    except mp.PagoOnlineNoDisponible as error:
        raise _no_disponible(error)
    except pagos.ErrorPago as error:
        raise _error_pago(error)



@router.get("/{pago_id}", response_model=PagoEstadoResponse)
def estado_pago(
    pago_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Estado del pago para la pantalla de retorno de Checkout Pro.

    🔒 Sólo el dueño del pago o el staff del MISMO box (tenant del token). No
    devuelve `external_reference` ni `payment_id`: con esos ids se puede consultar
    el pago en MP y no hacen falta para pintar la pantalla.

    NO "auto-sana": el estado lo escribe únicamente el webhook (o la
    reconciliación). Un GET no puede activar un plan.
    """
    tenant_id = current_user["tenant_id"]
    pago = db.query(Pago).filter(
        Pago.id == pago_id, Pago.tenant_id == tenant_id).first()
    if not pago:
        raise HTTPException(status_code=404, detail="Pago no encontrado")

    rol = current_user.get("rol", "")
    if rol not in ROLES_STAFF and pago.usuario_id != current_user["usuario_id"]:
        raise HTTPException(
            status_code=403, detail="No puedes ver el pago de otra persona")

    return pagos.estado_publico(db, pago)


@router.post("/{pago_id}/cancelar", response_model=PagoEstadoResponse)
def cancelar_pago(
    pago_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Cancela un pago ABANDONADO antes de completar el checkout.

    El alumno abandona Mercado Pago (cierra el checkout o se devuelve sin meter
    la tarjeta): MP no genera ningún pago, así que no hay webhook. La solicitud
    queda `pending` y el guard "ya tienes una solicitud pendiente" le impide
    volver a comprar. Este POST la cierra al toque, sin esperar la expiración
    automática.

    🔒 Sólo el dueño del pago o un ADMIN del mismo box (tenant del token). No
    basta con ser staff: cerrar una solicitud es una acción de negocio.

    El estado lo decide el CAS del servicio (`pagos.cancelar_pago`): si el
    webhook ya aprobó el cobro, responde 409 y no toca nada. Se devuelve el
    estado público del pago para que la pantalla de retorno pueda pintarlo.
    """
    tenant_id = current_user["tenant_id"]
    pago = db.query(Pago).filter(
        Pago.id == pago_id, Pago.tenant_id == tenant_id).first()
    if not pago:
        raise HTTPException(status_code=404, detail="Pago no encontrado")

    rol = current_user.get("rol", "")
    es_dueno = pago.usuario_id == current_user["usuario_id"]
    if rol not in ROLES_ADMIN and not es_dueno:
        raise HTTPException(
            status_code=403, detail="No puedes cancelar el pago de otra persona")

    try:
        pagos.cancelar_pago(db, pago)
    except pagos.ErrorPago as error:
        raise _error_pago(error)

    return pagos.estado_publico(db, pago)


@router.post("/webhook/mercadopago")
@limiter.limit(LIMIT_WEBHOOK_MP)
def webhook_mercadopago(
    request: Request,
    db: Session = Depends(get_db),
    data_id: Optional[str] = Query(None, alias="data.id"),
    tipo_query: Optional[str] = Query(None, alias="type"),
    cuerpo: Optional[dict] = Body(default=None),
):
    """Notificación de Mercado Pago. PÚBLICO: la autenticación es la FIRMA.

    Reglas de seguridad (en este orden):

    1. **Fail-closed**: sin `MERCADOPAGO_WEBHOOK_SECRET` responde 503 y no toca
       nada. Nunca "aceptar porque no hay secreto configurado".
    2. **Firma HMAC** (`x-signature` + `x-request-id` + `data.id`, tolerancia
       300 s) validada con el SDK oficial. Firma inválida ⇒ 401 y se registra el
       intento (sin loguear la firma ni el secreto).
    3. **El body sólo aporta ids**: el estado y el monto se leen con
       `payment().get(id)` usando el access token del servidor. Un body
       manipulado no puede declarar "aprobado".
    4. **Idempotencia**: `pagos_eventos.notificacion_id` UNIQUE (reintento exacto)
       + UPDATE condicional sobre `pagos` (dos eventos distintos del mismo cobro).
    5. **200 rápido**: MP corta a los 22 s y reintenta cada 15 min. Si MP no
       responde al leer el pago (o falla algo interno) se responde 200, el evento
       queda `procesado_en=NULL` y la reconciliación lo levanta. Devolver 5xx por
       algo ya aplicado sólo genera reintentos inútiles.
    """
    secreto = (settings.MERCADOPAGO_WEBHOOK_SECRET or "").strip()
    if not secreto:
        logger.error("Webhook de MP rechazado: MERCADOPAGO_WEBHOOK_SECRET vacío")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Webhook de pagos no configurado",
        )

    cuerpo = cuerpo or {}
    recurso_en_body = (cuerpo.get("data") or {}).get("id")
    recurso_id = str(data_id or recurso_en_body or "").strip() or None
    # SIN truncar: `subscription_authorized_payment` mide 31 caracteres y
    # `subscription_preapproval` 23. Antes se recortaba a 30 y el topic del cobro
    # mensual llegaba irreconocible (nunca entraba a ninguna rama).
    tipo = str(tipo_query or cuerpo.get("type") or "").strip()[:40] or None
    # El `id` del body es un UUID: clave de idempotencia, no un dato de negocio.
    notificacion_id = str(cuerpo.get("id") or "").strip()[:64]

    x_signature = request.headers.get("x-signature")
    x_request_id = request.headers.get("x-request-id")
    ts_header = _ts_de_firma(x_signature)

    try:
        mp.validar_firma(x_signature, x_request_id, recurso_id, secreto)
    except mp.FirmaInvalida as error:
        logger.warning(
            "Webhook de MP con firma inválida (%s, request_id=%s, ip=%s)",
            error.motivo, x_request_id,
            request.client.host if request.client else "?")
        _registrar_intento_invalido(
            db, notificacion_id=notificacion_id, tipo=tipo,
            recurso_id=recurso_id, request_id=x_request_id, ts_header=ts_header)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Firma inválida",
        )
    except mp.ErrorMercadoPago as error:  # SDK ausente o roto
        logger.error("Webhook de MP sin validador disponible: %s", error)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Webhook de pagos no disponible",
        )


    # ── Firma OK: el aviso se aplica en `services/pagos.procesar_aviso_pago` ──
    # Mismo camino que usa `POST /api/v1/mp/webhook` para `type=payment`: una sola
    # definición de "aplicar un cobro" (ids mínimos, idempotencia, relectura en MP
    # y `activar_plan`), aunque el panel de MP tenga UNA sola URL registrada.
    #
    # Los topics de SUSCRIPCIÓN (hallazgo #23) se delegan en el OTRO webhook
    # (`app/api/v1/mp_webhook.py`) para que se apliquen igual sin importar cuál de
    # las dos URLs quedó configurada en Mercado Pago: la firma se valida acá
    # (arriba, con el MISMO `MERCADOPAGO_WEBHOOK_SECRET`) y el procesamiento es el
    # mismo `procesar_aviso_suscripcion` de `/api/v1/mp/webhook`.
    if tipo in mp_webhook_api.TOPICOS_SUSCRIPCION:
        return {"status": mp_webhook_api.procesar_aviso_suscripcion(
            db, tipo=tipo, recurso_id=recurso_id,
            notificacion_id=notificacion_id, request_id=x_request_id,
            ts_header=ts_header)}

    return {"status": pagos.procesar_aviso_pago(
        db, notificacion_id=notificacion_id, tipo=tipo, recurso_id=recurso_id,
        request_id=x_request_id, ts_header=ts_header)}


def _ts_de_firma(x_signature: Optional[str]) -> Optional[str]:
    """`ts` del header `x-signature` (sólo se guarda en la bitácora).

    La lectura vive en `services/mercadopago_cliente.py` porque el webhook de
    `/api/v1/mp/webhook` guarda el mismo campo con la misma regla.
    """
    return mp.ts_de_firma(x_signature)


def _registrar_intento_invalido(db: Session, *, notificacion_id: str,
                                tipo, recurso_id, request_id,
                                ts_header) -> None:
    """Deja la traza de un webhook sin firma válida (best-effort).

    Se guarda `firma_valida=False` y `procesado_en` con la hora: no hay nada que
    reintentar. Si el `notificacion_id` no vino (o el evento ya existía), no se
    escribe: el UNIQUE es la clave de la bitácora.
    """
    if not notificacion_id:
        return
    try:
        db.add(PagoEvento(
            proveedor="mercadopago",
            notificacion_id=notificacion_id,
            # `pagos_eventos.tipo` es VARCHAR(30) y el topic del cobro mensual
            # (`subscription_authorized_payment`) mide 31: la bitácora lo recorta.
            tipo=(tipo[:30] if tipo else None),
            recurso_id=recurso_id,
            firma_valida=False,
            request_id=request_id,
            ts_header=ts_header,
            resultado="firma_invalida",
            procesado_en=ahora_santiago(),
        ))
        db.commit()
    except Exception as error:  # pragma: no cover - best-effort
        db.rollback()
        logger.warning("No se pudo registrar el intento de webhook inválido: %s",
                       error)

