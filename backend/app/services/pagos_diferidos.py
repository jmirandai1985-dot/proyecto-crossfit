"""
Planes diferidos ("paga despues"): la DEUDA de un plan cargado sin cobro.

Que resuelve este modulo (la logica de negocio vive aca, no en los endpoints):

* El administrador carga un plan con el medio `paga_despues`: la suscripcion se
  activa igual que hoy (ver `services/carga_con_cobro.py`) y nace una deuda
  `PagoDiferido` en estado `pendiente`. NO hay `Pago` ni `TransaccionFinanciera`
  hasta que el alumno paga: los ingresos, el MRR confirmado y los KPIs no la
  cuentan todavia.
* **Estado por fecha** (`antes` | `hoy` | `vencido`): se CALCULA con
  `hoy_santiago()`, no se guarda. Sin cron.
* El alumno paga con tarjeta (Mercado Pago: `pagar_con_tarjeta` crea el `Pago`
  con `concepto='pago_diferido'` y su preferencia; el cierre real lo hace el
  webhook, ver `cerrar_por_pago_diferido`) o sube un comprobante de
  transferencia (`subir_comprobante` -> `en_revision`).
* El administrador aprueba (`aprobar`: `Pago` manual + ingreso + correo,
  idempotente) o rechaza (`rechazar`: vuelve a `pendiente` con el motivo).

Reglas que NO viven aca: el bloqueo para pedir otro plan es de los endpoints de
compra (`solicitar_plan`, `crear_pago_membresia`), que consultan
`tiene_deuda_abierta()`.
"""
import logging
import uuid
from datetime import date, datetime, timedelta
from typing import Optional

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.models.pago import Pago
from app.models.pago_diferido import (
    ESTADO_ANULADO,
    ESTADO_EN_REVISION,
    ESTADO_PAGADO,
    ESTADO_PENDIENTE,
    ESTADOS_ABIERTOS,
    PagoDiferido,
)
from app.models.plan import Plan
from app.models.suscripcion import Suscripcion
from app.models.transaccion_financiera import TransaccionFinanciera
from app.models.usuario import Usuario
from app.services import mercadopago_cliente as mp
from app.services import pagos as pagos_svc
from app.services import storage
from app.services.auditoria_service import registrar_auditoria
from app.services.notificaciones_panel import notificar_admins_del_tenant
from app.utils.santiago import ahora_santiago, hoy_santiago

logger = logging.getLogger(__name__)

# ── Valores que viajan a `pagos` ─────────────────────────────────────────────
CONCEPTO_PAGO_DIFERIDO = "pago_diferido"
REFERENCIA_TIPO_PAGO_DIFERIDO = "pago_diferido"
ORIGEN_MERCADOPAGO = "mercadopago"
ORIGEN_MANUAL_ADMIN = "manual_admin"
# El comprobante es una transferencia: el `Pago` manual queda con ese medio.
MEDIO_TRANSFERENCIA = "transferencia"

# ── Ventana de la fecha de pago (hora de Chile) ──────────────────────────────
DIAS_MAXIMOS_FECHA_PAGO = 90

# ── Estado CALCULADO por fecha (no se guarda) ────────────────────────────────
ESTADO_FECHA_ANTES = "antes"
ESTADO_FECHA_HOY = "hoy"
ESTADO_FECHA_VENCIDO = "vencido"

# Largo maximo de la URL del comprobante guardada en la deuda (mismo tope que
# `suscripciones.voucher_url`: String(500)).
MAX_LARGO_VOUCHER = 500

# ── Mensajes (tuteo chileno neutro) ──────────────────────────────────────────
MENSAJE_DEUDA_ABIERTA = (
    "Este alumno ya tiene un plan diferido sin pagar. Primero debe cerrar esa "
    "deuda: puede pagarla con tarjeta o subir su comprobante desde la app."
)
MENSAJE_COMPROBANTE_EN_REVISION = (
    "Recibimos tu comprobante y lo estamos revisando. Te avisamos apenas esté "
    "aprobado."
)
MENSAJE_SIN_DEUDA = "No tienes un plan diferido abierto."
MENSAJE_CODIGO_DEUDA_ABIERTA = "pago_diferido_abierto"
MENSAJE_CODIGO_DEUDA_PENDIENTE = "pago_diferido_pendiente"


class ErrorPagoDiferido(Exception):
    """Error de negocio de los planes diferidos (el endpoint lo traduce a HTTP)."""

    def __init__(self, detalle: str, status_code: int = 400,
                 codigo: Optional[str] = None):
        super().__init__(detalle)
        self.detalle = detalle
        self.status_code = status_code
        self.codigo = codigo


# ── Helpers puros (sin BD) ────────────────────────────────────────────────────
def _dia(valor) -> Optional[date]:
    """Normaliza `date`/`datetime`/`'YYYY-MM-DD'` a dia calendario (o None)."""
    if valor is None:
        return None
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    if isinstance(valor, str) and len(valor) >= 10:
        try:
            return date.fromisoformat(valor[:10])
        except ValueError:
            return None
    return None


def estado_por_fecha(fecha_pago, hoy) -> str:
    """`antes` | `hoy` | `vencido` comparando el dia de pago con `hoy`.

    Puro: lo usan la etiqueta del inicio del alumno, la lista del admin y el
    pop-up de aviso. `fecha_pago` es la fecha ACORDADA (no un instante) y `hoy`
    es el dia de Chile (`hoy_santiago()`). Sin fecha se devuelve `antes` (nunca
    se inventa un vencimiento).
    """
    dia = _dia(fecha_pago)
    hoy = _dia(hoy)
    if dia is None or hoy is None:
        return ESTADO_FECHA_ANTES
    if dia < hoy:
        return ESTADO_FECHA_VENCIDO
    if dia == hoy:
        return ESTADO_FECHA_HOY
    return ESTADO_FECHA_ANTES


def dias_vencido(fecha_pago, hoy) -> int:
    """Dias (de Chile) de atraso: 0 si la fecha de pago es hoy o futura."""
    dia = _dia(fecha_pago)
    hoy = _dia(hoy)
    if dia is None or hoy is None:
        return 0
    return max(0, (hoy - dia).days)


def validar_fecha_pago(fecha_pago, hoy) -> date:
    """Fecha de pago acordada: obligatoria, desde hoy y hasta `hoy + 90` dias.

    Lanza `ErrorPagoDiferido` (422) con un mensaje claro en español. La usa la
    carga del plan con "Paga despues": el calendario del panel ya limita, pero
    la regla vive aca (el backend no confia en el front).
    """
    dia = _dia(fecha_pago)
    if dia is None:
        raise ErrorPagoDiferido(
            "Falta la fecha de pago del plan diferido.", 422,
            "fecha_pago_invalida")
    hoy = _dia(hoy) or hoy_santiago()
    if dia < hoy:
        raise ErrorPagoDiferido(
            "La fecha de pago no puede ser anterior a hoy.", 422,
            "fecha_pago_invalida")
    limite = hoy + timedelta(days=DIAS_MAXIMOS_FECHA_PAGO)
    if dia > limite:
        raise ErrorPagoDiferido(
            f"La fecha de pago no puede quedar más allá de "
            f"{DIAS_MAXIMOS_FECHA_PAGO} días (máximo {limite.strftime('%d-%m-%Y')}).",
            422, "fecha_pago_invalida")
    return dia


def mostrar_aviso(estado, fecha_pago, ultimo_aviso_fecha, hoy) -> bool:
    """¿Sale el pop-up de aviso hoy?

    Sale el dia de pago y, pasada la fecha, una vez al dia (la primera vez que
    el alumno abre la app ese dia) mientras la deuda siga `pendiente`. NO sale
    con el comprobante en revision ni cuando ya se le mostro hoy.
    """
    if str(estado or "") != ESTADO_PENDIENTE:
        return False
    por_fecha = estado_por_fecha(fecha_pago, hoy)
    if por_fecha not in (ESTADO_FECHA_HOY, ESTADO_FECHA_VENCIDO):
        return False
    return _dia(ultimo_aviso_fecha) != _dia(hoy)


def validar_url_voucher_privada(voucher_url) -> str:
    """Valida que la URL del comprobante sea del almacenamiento PRIVADO.

    Solo se acepta `/privado/vouchers/<archivo>` (lo que devuelve
    `POST /upload/voucher?privado=1`): un nombre PLANO, sin separadores ni `..`.
    Así una deuda nunca apunta a un archivo público ni a una ruta arbitraria.
    """
    url = str(voucher_url or "").strip()
    if not url:
        raise ErrorPagoDiferido(
            "Falta la URL del comprobante.", 422, "voucher_invalido")
    if len(url) > MAX_LARGO_VOUCHER:
        raise ErrorPagoDiferido(
            "La URL del comprobante es demasiado larga.", 422, "voucher_invalido")
    if not url.startswith(storage.PRIVATE_PREFIX):
        raise ErrorPagoDiferido(
            "El comprobante debe subirse como documento privado "
            f"({storage.PRIVATE_PREFIX}...).", 422, "voucher_invalido")
    nombre = url[len(storage.PRIVATE_PREFIX):]
    if not nombre or "/" in nombre or "\\" in nombre or ".." in nombre:
        raise ErrorPagoDiferido(
            "La URL del comprobante no es válida.", 422, "voucher_invalido")
    return url


# ── Lectura (con BD) ─────────────────────────────────────────────────────────
def deuda_abierta(db: Session, *, tenant_id: int, alumno_id: int,
                  bloquear: bool = False) -> Optional[PagoDiferido]:
    """La deuda ABIERTA (`pendiente`/`en_revision`) del alumno, o `None`.

    La mas nueva si hubiera mas de una (dato viejo): la regla del indice unico
    parcial garantiza que solo exista una.
    """
    consulta = db.query(PagoDiferido).filter(
        PagoDiferido.tenant_id == tenant_id,
        PagoDiferido.alumno_id == alumno_id,
        PagoDiferido.estado.in_(ESTADOS_ABIERTOS),
    ).order_by(PagoDiferido.id.desc())
    if bloquear:
        consulta = consulta.with_for_update()
    return consulta.first()


def tiene_deuda_abierta(db: Session, *, tenant_id: int, alumno_id: int) -> bool:
    """¿El alumno tiene una deuda abierta? (bloqueo de compra, sin traer la fila)"""
    fila = db.query(PagoDiferido.id).filter(
        PagoDiferido.tenant_id == tenant_id,
        PagoDiferido.alumno_id == alumno_id,
        PagoDiferido.estado.in_(ESTADOS_ABIERTOS),
    ).first()
    return fila is not None


def deuda_por_id(db: Session, *, tenant_id: int, deuda_id: int,
                 bloquear: bool = False) -> Optional[PagoDiferido]:
    """Una deuda del box (por id) o `None`. Con `bloquear` toma FOR UPDATE."""
    consulta = db.query(PagoDiferido).filter(
        PagoDiferido.id == deuda_id,
        PagoDiferido.tenant_id == tenant_id,
    )
    if bloquear:
        consulta = consulta.with_for_update()
    return consulta.first()


def nombre_plan(db: Session, plan_id) -> str:
    """Nombre del plan de la deuda (nunca None: texto de reemplazo legible)."""
    if not plan_id:
        return "tu plan"
    fila = db.query(Plan.nombre).filter(Plan.id == plan_id).first()
    return (fila[0] if fila and fila[0] else "tu plan")


def vista_alumno(db: Session, deuda: PagoDiferido, hoy=None) -> dict:
    """Lo que ve el ALUMNO de su deuda abierta (etiqueta y pop-up del inicio)."""
    hoy = hoy or hoy_santiago()
    return {
        "id": deuda.id,
        "plan_nombre": nombre_plan(db, deuda.plan_id),
        "monto_clp": int(deuda.monto_clp or 0),
        "fecha_pago": deuda.fecha_pago.isoformat() if deuda.fecha_pago else None,
        "estado": deuda.estado,
        "estado_fecha": estado_por_fecha(deuda.fecha_pago, hoy),
        "dias_vencido": dias_vencido(deuda.fecha_pago, hoy),
        "comentario_admin": deuda.comentario_admin,
        "mostrar_aviso": mostrar_aviso(
            deuda.estado, deuda.fecha_pago, deuda.ultimo_aviso_fecha, hoy),
    }


def vista_admin(deuda: PagoDiferido, alumno_nombre, plan_nombre, hoy) -> dict:
    """Una fila de la lista del ADMIN (tarjeta "Pagos diferidos").

    `suscripcion_id` es SOLO LECTURA: la ficha del alumno lo usa para marcar la
    suscripcion a la que pertenece la deuda (Resumen, Planes y Membresias) sin
    pedir otro endpoint.
    """
    return {
        "id": deuda.id,
        "alumno_id": deuda.alumno_id,
        "suscripcion_id": deuda.suscripcion_id,
        "alumno_nombre": alumno_nombre or f"Alumno #{deuda.alumno_id}",
        "plan_nombre": plan_nombre or "Plan eliminado",
        "monto_clp": int(deuda.monto_clp or 0),
        "fecha_pago": deuda.fecha_pago.isoformat() if deuda.fecha_pago else None,
        "estado": deuda.estado,
        "estado_fecha": estado_por_fecha(deuda.fecha_pago, hoy),
        "dias_vencido": dias_vencido(deuda.fecha_pago, hoy),
        "tiene_comprobante": bool(deuda.voucher_url),
    }


# ── Alumno: su deuda, el aviso, el pago con tarjeta y el comprobante ──────────
def mi_deuda(db: Session, *, tenant_id: int, alumno_id: int) -> Optional[dict]:
    """`GET /pagos-diferidos/mio`: la deuda abierta del alumno del token (o None)."""
    deuda = deuda_abierta(db, tenant_id=tenant_id, alumno_id=alumno_id)
    if deuda is None:
        return None
    return vista_alumno(db, deuda)


def marcar_aviso_visto(db: Session, *, tenant_id: int, alumno_id: int) -> dict:
    """`POST /pagos-diferidos/mio/aviso-visto`: el pop-up ya se mostro hoy.

    Se guarda el dia de Chile en `ultimo_aviso_fecha`: el aviso vuelve a salir
    manana si la deuda sigue `pendiente`. Sin deuda abierta no escribe nada (la
    pudo haber pagado en otra pestana) y responde igual: es un aviso de UI.
    """
    deuda = deuda_abierta(db, tenant_id=tenant_id, alumno_id=alumno_id)
    hoy = hoy_santiago()
    if deuda is None:
        return {"ok": True, "ultimo_aviso_fecha": None}
    deuda.ultimo_aviso_fecha = hoy
    db.commit()
    return {"ok": True, "ultimo_aviso_fecha": hoy.isoformat()}


def _iniciado_vigente(pago, *, ahora=None) -> bool:
    """¿Este `pago_diferido` en `iniciado` todavia reserva el guard de checkout?

    Puro (mismo criterio que `pagos.iniciado_vigente`): un intento sin ningun
    aviso de MP bloquea solo `pagos.MINUTOS_GUARD_MEMBRESIA` minutos. Un
    `created_at` nulo no reserva nada (no se bloquea al alumno para siempre).
    """
    if pago is None or pago.concepto != CONCEPTO_PAGO_DIFERIDO:
        return False
    if pago.estado != "iniciado" or pago.created_at is None:
        return False
    ahora = ahora or ahora_santiago()
    return pago.created_at > ahora - timedelta(
        minutes=pagos_svc.MINUTOS_GUARD_MEMBRESIA)


def _pagos_iniciados(db: Session, *, tenant_id: int, alumno_id: int) -> list:
    """Los `Pago` de pago diferido en `iniciado` del alumno (mas nuevos primero)."""
    return db.query(Pago).filter(
        Pago.tenant_id == tenant_id,
        Pago.usuario_id == alumno_id,
        Pago.concepto == CONCEPTO_PAGO_DIFERIDO,
        Pago.estado == "iniciado",
    ).order_by(Pago.created_at.desc()).all()


def _cerrar_iniciados_vencidos(db: Session, *, tenant_id: int,
                               alumno_id: int) -> int:
    """Housekeeping: los checkouts `iniciado` vencidos pasan a `expirado`."""
    ahora = ahora_santiago()
    viejos = [pago.id for pago in _pagos_iniciados(
        db, tenant_id=tenant_id, alumno_id=alumno_id)
        if not _iniciado_vigente(pago, ahora=ahora)]
    if not viejos:
        return 0
    db.execute(
        update(Pago)
        .where(Pago.id.in_(viejos))
        .where(Pago.estado == "iniciado")
        .values(estado="expirado")
    )
    db.commit()
    return len(viejos)


def pagar_con_tarjeta(db: Session, *, current_user: dict) -> dict:
    """`POST /pagos-diferidos/mio/pagar-con-tarjeta`.

    Crea el `Pago` (concepto `pago_diferido`, estado `iniciado`, monto = el de
    la deuda, tomado del servidor) y pide la preferencia a Mercado Pago con el
    MISMO `_crear_preferencia` del pago de membresia: pasarela deshabilitada,
    un solo checkout en curso y limpieza si MP no responde. El cierre real lo
    hace el webhook (`cerrar_por_pago_diferido`).

    Solo se paga una deuda `pendiente`: con el comprobante en revision no se
    abre un checkout en paralelo.
    """
    tenant_id = current_user["tenant_id"]
    alumno_id = current_user["usuario_id"]

    deuda = deuda_abierta(db, tenant_id=tenant_id, alumno_id=alumno_id)
    if deuda is None:
        raise ErrorPagoDiferido(MENSAJE_SIN_DEUDA, 404)
    if deuda.estado == ESTADO_EN_REVISION:
        raise ErrorPagoDiferido(MENSAJE_COMPROBANTE_EN_REVISION, 409)
    if deuda.estado != ESTADO_PENDIENTE:
        raise ErrorPagoDiferido(MENSAJE_SIN_DEUDA, 409)

    # Fail-fast ANTES de escribir: pasarela apagada o sin credenciales -> 503.
    mp.configuracion()

    deuda_id = deuda.id
    plan_id = deuda.plan_id
    monto = int(deuda.monto_clp or 0)
    if monto <= 0:
        raise ErrorPagoDiferido(
            "El saldo del plan diferido no tiene un monto cobrable.", 409)

    # Housekeeping + guard de "un solo checkout en curso" (doble clic, dos
    # pestanas): sin esto, dos clics abririan dos preferencias en paralelo.
    _cerrar_iniciados_vencidos(db, tenant_id=tenant_id, alumno_id=alumno_id)
    for abierto in _pagos_iniciados(
            db, tenant_id=tenant_id, alumno_id=alumno_id):
        if _iniciado_vigente(abierto):
            raise ErrorPagoDiferido(pagos_svc.MENSAJE_PAGO_EN_CURSO, 409,
                                    "pago_en_curso")

    pago = Pago(
        tenant_id=tenant_id,
        usuario_id=alumno_id,
        concepto=CONCEPTO_PAGO_DIFERIDO,
        referencia_tipo=REFERENCIA_TIPO_PAGO_DIFERIDO,
        referencia_id=deuda_id,
        monto_clp=monto,
        origen=ORIGEN_MERCADOPAGO,
        estado="iniciado",
        # UUID: el id secuencial de la fila no se filtra a un tercero.
        external_reference=str(uuid.uuid4()),
    )
    db.add(pago)
    db.flush()
    db.commit()

    return pagos_svc._crear_preferencia(
        db, pago, titulo=f"Saldo plan {nombre_plan(db, plan_id)}")


def subir_comprobante(db: Session, *, current_user: dict,
                      voucher_url: str) -> dict:
    """`POST /pagos-diferidos/mio/comprobante`: el alumno subio su comprobante.

    La URL tiene que venir del almacenamiento PRIVADO de vouchers (la que
    devuelve `POST /upload/voucher?privado=1`). La deuda pasa a `en_revision` y
    se avisa a los administradores del box con el mismo mecanismo que usa
    `solicitar_plan` cuando llega un voucher (`plan_solicitado` en la campana).
    Solo desde `pendiente`.
    """
    url = validar_url_voucher_privada(voucher_url)
    tenant_id = current_user["tenant_id"]
    alumno_id = current_user["usuario_id"]

    deuda = deuda_abierta(db, tenant_id=tenant_id, alumno_id=alumno_id)
    if deuda is None:
        raise ErrorPagoDiferido(MENSAJE_SIN_DEUDA, 404)
    if deuda.estado != ESTADO_PENDIENTE:
        raise ErrorPagoDiferido(MENSAJE_COMPROBANTE_EN_REVISION, 409)

    deuda.voucher_url = url
    deuda.voucher_subido_en = ahora_santiago()
    deuda.estado = ESTADO_EN_REVISION
    # Un comprobante NUEVO limpia el motivo del rechazo anterior.
    deuda.comentario_admin = None
    db.commit()
    db.refresh(deuda)

    registrar_auditoria(
        db,
        tenant_id=tenant_id,
        usuario_id=alumno_id,
        accion="UPDATE",
        entidad="pago_diferido",
        entidad_id=deuda.id,
        detalle={
            "accion": "pago_diferido_comprobante_subido",
            "alumno_id": alumno_id,
            "plan_id": deuda.plan_id,
            "monto_clp": int(deuda.monto_clp or 0),
        },
    )

    try:
        alumno = db.query(Usuario).filter(Usuario.id == alumno_id).first()
        nombre_alumno = (alumno.nombre if alumno and alumno.nombre
                         else f"Alumno #{alumno_id}")
        notificar_admins_del_tenant(
            db, tenant_id, "plan_solicitado",
            f"Nuevo comprobante de pago diferido de {nombre_alumno}: "
            f"{nombre_plan(db, deuda.plan_id)} (deuda #{deuda.id})")
    except Exception as error:  # noqa: BLE001 - el aviso nunca tumba el comprobante
        logger.warning(
            "No se pudo avisar a los admins del comprobante de la deuda #%s: %s",
            deuda.id, error)

    return vista_alumno(db, deuda)


# ── Administrador: lista, resumen, aprobar y rechazar ─────────────────────────
def listar_abiertas(db: Session, *, tenant_id: int) -> list:
    """`GET /pagos-diferidos`: las deudas abiertas del box, vencidas primero.

    El orden es por `fecha_pago` ascendente (la fecha mas vieja primero): las
    vencidas quedan arriba sin ordenar por un estado que se calcula en Python.
    """
    filas = (
        db.query(PagoDiferido, Usuario.nombre, Plan.nombre)
        .outerjoin(Usuario, Usuario.id == PagoDiferido.alumno_id)
        .outerjoin(Plan, Plan.id == PagoDiferido.plan_id)
        .filter(PagoDiferido.tenant_id == tenant_id)
        .filter(PagoDiferido.estado.in_(ESTADOS_ABIERTOS))
        .order_by(PagoDiferido.fecha_pago.asc(), PagoDiferido.id.asc())
        .all()
    )
    hoy = hoy_santiago()
    return [vista_admin(deuda, alumno_nombre, plan_nombre, hoy)
            for deuda, alumno_nombre, plan_nombre in filas]


def resumen(db: Session, *, tenant_id: int) -> dict:
    """`GET /pagos-diferidos/resumen`: lo que muestra la tarjeta del inicio.

    Campos (no cambiar los tres primeros: los consume la tarjeta del inicio):

    * `cantidad` y `total_clp`: TODAS las deudas abiertas del box
      (`pendiente` o `en_revision`, ver `listar_abiertas`, ya filtradas por
      `tenant_id`).
    * `vencidos`: deudas abiertas con `fecha_pago` anterior a HOY (Chile).
    * `vence_hoy`: deudas abiertas cuya `fecha_pago` es HOY (día de Chile,
      `estado_por_fecha` == `hoy`). Es el aviso "N pagos diferidos vencen
      hoy" de "Requiere atención": mismo conjunto que `cantidad`, así que
      `vence_hoy` nunca cuenta una deuda cerrada (`pagado`/`anulado`).
    """
    filas = listar_abiertas(db, tenant_id=tenant_id)
    return {
        "cantidad": len(filas),
        "total_clp": sum(int(fila["monto_clp"] or 0) for fila in filas),
        "vencidos": sum(1 for fila in filas
                        if fila["estado_fecha"] == ESTADO_FECHA_VENCIDO),
        "vence_hoy": sum(1 for fila in filas
                         if fila["estado_fecha"] == ESTADO_FECHA_HOY),
    }


def _alertar_admins(db: Session, tenant_id: int, tipo: str,
                    mensaje: str) -> None:
    """Aviso en la campana del box (best-effort: nunca tumba el pago)."""
    try:
        notificar_admins_del_tenant(db, tenant_id, tipo, mensaje)
    except Exception as error:  # pragma: no cover - best-effort
        logger.warning(
            "No se pudo avisar a los admins del box %s (%s): %s",
            tenant_id, tipo, error)


def _resultado_db(deuda: PagoDiferido, *, ya_estaba: bool = False) -> dict:
    """Respuesta comun de aprobar/rechazar (el estado REAL ya confirmado)."""
    return {
        "id": deuda.id,
        "alumno_id": deuda.alumno_id,
        "plan_id": deuda.plan_id,
        "monto_clp": int(deuda.monto_clp or 0),
        "fecha_pago": deuda.fecha_pago.isoformat() if deuda.fecha_pago else None,
        "estado": deuda.estado,
        "pago_id": deuda.pago_id,
        "pagado_en": deuda.pagado_en.isoformat() if deuda.pagado_en else None,
        "aprobado_por": deuda.aprobado_por,
        "comentario_admin": deuda.comentario_admin,
        "ya_estaba": ya_estaba,
    }


def _correo_pagado(db: Session, *, alumno, plan_nombre: str, monto: int,
                   pagado_en, suscripcion, deuda_id: int, tenant_id: int) -> bool:
    """Correo "ya estas al dia" (best-effort: nunca deshace el pago)."""
    try:
        if alumno is None or not (alumno.correo or "").strip():
            return False
        from app.services import email_service
        return bool(email_service.enviar_email_pago_diferido_pagado(
            nombre=alumno.nombre,
            correo=alumno.correo,
            plan=plan_nombre,
            monto=monto,
            fecha_pago=pagado_en,
            vence_el=(suscripcion.fecha_expiracion
                      if suscripcion is not None else None),
            alumno_id=alumno.id,
            tenant_id=tenant_id,
        ))
    except Exception as error:  # noqa: BLE001 - el correo nunca tumba el pago
        logger.warning(
            "No se pudo enviar el correo de pago diferido pagado "
            "(deuda #%s): %s", deuda_id, error)
        return False


def _marcar_pagado(db: Session, deuda: PagoDiferido, *, pago: Pago,
                   actor_id, origen: str, pagado_en) -> None:
    """Cierra la deuda con su `Pago` + ingreso + auditoria + correo.

    El ÚNICO camino que registra el ingreso de un plan diferido (lo comparten
    la aprobacion manual del admin y el webhook de Mercado Pago): por eso una
    sola función y no dos copias. La `TransaccionFinanciera` se registra con
    `referencia_tipo='suscripcion'` y `referencia_id=suscripcion_id`: es lo que
    hace que el MRR confirmado y la caja cuenten este plan recien AHORA.
    """
    tenant_id = deuda.tenant_id
    alumno_id = deuda.alumno_id
    suscripcion_id = deuda.suscripcion_id
    plan_id = deuda.plan_id
    monto = int(deuda.monto_clp or 0)
    deuda_id = deuda.id

    deuda.estado = ESTADO_PAGADO
    deuda.pago_id = pago.id
    deuda.pagado_en = pagado_en or ahora_santiago()
    deuda.aprobado_por = actor_id
    db.flush()

    plan_nombre = nombre_plan(db, plan_id)
    alumno = db.query(Usuario).filter(Usuario.id == alumno_id).first()
    nombre_alumno = (alumno.nombre if alumno and alumno.nombre
                     else f"usuario #{alumno_id}")
    db.add(TransaccionFinanciera(
        tenant_id=tenant_id,
        tipo="ingreso",
        categoria="membresia",
        monto=monto,
        descripcion=f"Pago diferido plan {plan_nombre} ({nombre_alumno})",
        referencia_tipo="suscripcion",
        referencia_id=suscripcion_id,
        fecha=hoy_santiago(),
    ))
    db.flush()

    # `registrar_auditoria` commitea: el pago, el ingreso y la bitacora quedan
    # juntos (mismo patron que `aprobacion_planes.activar_plan`).
    registrar_auditoria(
        db,
        tenant_id=tenant_id,
        usuario_id=actor_id,
        accion="UPDATE",
        entidad="pago_diferido",
        entidad_id=deuda_id,
        detalle={
            "accion": "pago_diferido_pagado",
            "origen": origen,
            "alumno_id": alumno_id,
            "plan_id": plan_id,
            "plan_nombre": plan_nombre,
            "monto_clp": monto,
            "pago_id": pago.id,
            "aprobado_por": actor_id,
            "pagado_en": (deuda.pagado_en.isoformat()
                          if deuda.pagado_en else None),
            "suscripcion_id": suscripcion_id,
        },
    )

    suscripcion = db.query(Suscripcion).filter(
        Suscripcion.id == suscripcion_id,
        Suscripcion.tenant_id == tenant_id,
    ).first()
    _correo_pagado(db, alumno=alumno, plan_nombre=plan_nombre, monto=monto,
                   pagado_en=deuda.pagado_en, suscripcion=suscripcion,
                   deuda_id=deuda_id, tenant_id=tenant_id)


def aprobar(db: Session, *, tenant_id: int, deuda_id: int,
            actor_id: int) -> dict:
    """`PUT /pagos-diferidos/{id}/aprobar`: el admin aprobo el comprobante.

    Solo desde `en_revision`. Crea el `Pago` manual (`origen='manual_admin'`,
    `concepto='pago_diferido'`, medio transferencia), su
    `TransaccionFinanciera` de ingreso y cierra la deuda con quien aprobo.
    IDEMPOTENTE: si la deuda ya esta `pagado`, devuelve el resultado sin crear
    nada (doble clic o dos pestanas no duplican el ingreso).
    """
    deuda = deuda_por_id(db, tenant_id=tenant_id, deuda_id=deuda_id,
                         bloquear=True)
    if deuda is None:
        raise ErrorPagoDiferido("Deuda no encontrada", 404)
    if deuda.estado == ESTADO_PAGADO:
        return _resultado_db(deuda, ya_estaba=True)
    if deuda.estado != ESTADO_EN_REVISION:
        db.rollback()
        raise ErrorPagoDiferido(
            "Solo se puede aprobar un pago con el comprobante en revisión.",
            409)

    pago = Pago(
        tenant_id=tenant_id,
        usuario_id=deuda.alumno_id,
        concepto=CONCEPTO_PAGO_DIFERIDO,
        referencia_tipo=REFERENCIA_TIPO_PAGO_DIFERIDO,
        referencia_id=deuda.id,
        monto_clp=int(deuda.monto_clp or 0),
        estado="aprobado",
        proveedor=ORIGEN_MANUAL_ADMIN,
        origen=ORIGEN_MANUAL_ADMIN,
        registrado_por=actor_id,
        external_reference=f"manual:{uuid.uuid4().hex}",
        metodo_pago=MEDIO_TRANSFERENCIA,
        tipo_pago=MEDIO_TRANSFERENCIA,
        estado_detalle="pago_diferido_aprobado",
        pagado_en=ahora_santiago(),
        detalle_json={
            "origen": ORIGEN_MANUAL_ADMIN,
            "registrado_por": actor_id,
            "medio_pago": MEDIO_TRANSFERENCIA,
            "pago_diferido_id": deuda.id,
            "voucher_url": deuda.voucher_url,
        },
    )
    db.add(pago)
    db.flush()

    _marcar_pagado(db, deuda, pago=pago, actor_id=actor_id,
                   origen=ORIGEN_MANUAL_ADMIN, pagado_en=pago.pagado_en)
    db.refresh(deuda)
    return _resultado_db(deuda)


def rechazar(db: Session, *, tenant_id: int, deuda_id: int, actor_id: int,
             comentario: Optional[str] = None) -> dict:
    """`PUT /pagos-diferidos/{id}/rechazar`: el comprobante no sirve.

    Solo desde `en_revision`. La deuda vuelve a `pendiente`, se borran la URL y
    la fecha del comprobante (el archivo queda en el almacenamiento privado,
    huerfano, pero la deuda ya no lo referencia) y se guarda el motivo opcional
    que el alumno ve en la app. El alumno puede volver a pagar con tarjeta o
    subir otro comprobante.
    """
    deuda = deuda_por_id(db, tenant_id=tenant_id, deuda_id=deuda_id,
                         bloquear=True)
    if deuda is None:
        raise ErrorPagoDiferido("Deuda no encontrada", 404)
    if deuda.estado != ESTADO_EN_REVISION:
        db.rollback()
        raise ErrorPagoDiferido(
            "Solo se puede rechazar un comprobante que está en revisión.", 409)

    motivo = None
    if comentario is not None:
        texto = str(comentario).strip()
        motivo = texto[:500] or None

    deuda.estado = ESTADO_PENDIENTE
    deuda.voucher_url = None
    deuda.voucher_subido_en = None
    deuda.comentario_admin = motivo
    db.commit()
    db.refresh(deuda)

    registrar_auditoria(
        db,
        tenant_id=tenant_id,
        usuario_id=actor_id,
        accion="UPDATE",
        entidad="pago_diferido",
        entidad_id=deuda.id,
        detalle={
            "accion": "pago_diferido_comprobante_rechazado",
            "alumno_id": deuda.alumno_id,
            "plan_id": deuda.plan_id,
            "monto_clp": int(deuda.monto_clp or 0),
            "comentario": motivo,
        },
    )
    return _resultado_db(deuda)


# ── Cierre por Mercado Pago (webhook) ─────────────────────────────────────────
def cerrar_por_pago_diferido(db: Session, pago: Pago) -> None:
    """Cierra la deuda cuando Mercado Pago confirma el pago (webhook).

    La llama `services/pagos._aplicar_beneficio` SOLO con un pago `aprobado`
    (el CAS de `aplicar_pago` ya garantiza una sola aplicacion por pago). Aca
    se toma `FOR UPDATE` sobre la deuda y se verifica el estado: si ya estaba
    cerrada por OTRO pago, no se registra un segundo ingreso y se avisa a los
    admins (plata sin contraprestacion). Es seguro ante reintentos del webhook.
    """
    deuda = (
        db.query(PagoDiferido)
        .filter(PagoDiferido.id == pago.referencia_id,
                PagoDiferido.tenant_id == pago.tenant_id)
        .with_for_update()
        .first()
    )
    if deuda is None:
        _alertar_admins(
            db, pago.tenant_id, "pago_diferido_sin_deuda",
            (f"Se aprobó un pago de plan diferido #{pago.id} "
             f"(${pago.monto_clp:,}) pero la deuda #{pago.referencia_id} ya no "
             "existe. Revisa el cobro en el panel de Mercado Pago."))
        return
    if deuda.estado == ESTADO_PAGADO and deuda.pago_id == pago.id:
        # Reintento/duplicado del MISMO pago: ya quedó todo aplicado.
        return
    if deuda.estado in (ESTADO_PAGADO, ESTADO_ANULADO):
        _alertar_admins(
            db, pago.tenant_id, "pago_diferido_ya_cerrado",
            (f"Se aprobó un pago de plan diferido #{pago.id} "
             f"(${pago.monto_clp:,}) de una deuda que ya estaba "
             f"{deuda.estado}. No se registró otro ingreso: revisa el caso."))
        return

    _marcar_pagado(db, deuda, pago=pago, actor_id=None,
                   origen=ORIGEN_MERCADOPAGO,
                   pagado_en=pago.pagado_en or ahora_santiago())
