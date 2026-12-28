"""Anulación de un plan desde la ficha del alumno (solo admin del box).

Reglas de negocio (decididas):

  1. Se anula una suscripción en estado `activo` (vigente o en cola = activo con
     inicio futuro), de cualquier origen. Otro estado -> 409.
  2. Si tiene `mp_preapproval_id` (cobro automático recurrente) -> 409 con el
     MISMO texto que el modal Editar: anularla dejaría el cobro mensual
     corriendo (para eso está "Cancelar cobro automático" en MP).
  3. El DINERO no se toca: `pagos`, `transacciones_financieras` y
     `precio_pagado_clp` quedan intactos. Sólo se lee `pago_id` para la auditoría.
  4. Motivo obligatorio de lista fija: plan_equivocado | alumno_equivocado |
     fecha_equivocada | otro. Solo con `otro` el texto libre es obligatorio
     (recortado, máximo 300 caracteres); con los otros tres se ignora.
  5. Las reservas FUTURAS de ESE plan (clase de hoy en adelante, estado vigente)
     se cancelan con `cancelada_por_anulacion`, con el MISMO helper que usa la
     suspensión (aforo atómico `-1` con `WHERE > 0`) y SIN devolver créditos.
     Las de otro plan o las pasadas no se tocan.
  6. No se avisa a la alumna (ni campana ni correo). El plan en cola no se mueve.
  7. Es definitiva: no existe restaurar.
  8. Lo llama solo el endpoint admin con el tenant del token.

Este módulo NO importa FastAPI: los errores de negocio salen como
`ErrorAnulacionSuscripcion` y el endpoint los traduce a HTTP (mismo patrón que
`ErrorCargaConCobro`).
"""
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.estados import ESTADO_CANCELADA_POR_ANULACION, no_cancelada
from app.models.clase import Clase
from app.models.plan import Plan
from app.models.reserva import Reserva
from app.models.suscripcion import EstadoSuscripcion, Suscripcion
from app.services.auditoria_service import registrar_auditoria
from app.services.cancelacion_reservas import cancelar_reservas_en_lote
from app.utils.santiago import ahora_santiago, hoy_santiago

# ── Motivos de la anulación (lista fija) ──────────────────────────────────────
MOTIVO_PLAN_EQUIVOCADO = "plan_equivocado"
MOTIVO_ALUMNO_EQUIVOCADO = "alumno_equivocado"
MOTIVO_FECHA_EQUIVOCADA = "fecha_equivocada"
MOTIVO_OTRO = "otro"
MOTIVOS_ANULACION = (
    MOTIVO_PLAN_EQUIVOCADO,
    MOTIVO_ALUMNO_EQUIVOCADO,
    MOTIVO_FECHA_EQUIVOCADA,
    MOTIVO_OTRO,
)
MOTIVO_TEXTO_MAX = 300

# Mismo texto que exporta el modal Editar (`EditarSuscripcionModal.jsx`): el
# 409 por cobro automático tiene que decir lo mismo que el tooltip del botón.
TEXTO_COBRO_AUTOMATICO = (
    "Tiene cobro automático de Mercado Pago; no se edita a mano"
)

MENSAJE_YA_ANULADA = "Este plan ya está anulado."
MENSAJE_NO_ENCONTRADA = "Suscripción no encontrada"
MENSAJE_ESTADO_NO_ANULABLE = (
    "Solo se puede anular un plan activo (vigente o en cola). "
    "Estado actual: {estado}."
)


class ErrorAnulacionSuscripcion(Exception):
    """Error de negocio de la anulación (el endpoint lo traduce a HTTP)."""

    def __init__(self, detail: str, status_code: int = 400,
                 motivo: str = "invalido"):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code
        self.motivo = motivo


# ── Helpers puros (sin BD) ────────────────────────────────────────────────────
def normalizar_motivo(motivo, motivo_texto=None):
    """Valida el motivo (lista fija) y el texto libre (solo con `otro`).

    Devuelve `(motivo, texto)`: con los tres motivos fijos el texto es SIEMPRE
    `None` (se ignora lo que venga); con `otro` es obligatorio, se recorta y no
    puede superar `MOTIVO_TEXTO_MAX`. Lanza `ErrorAnulacionSuscripcion` (422).
    """
    valor = str(motivo or "").strip().lower()
    if valor not in MOTIVOS_ANULACION:
        raise ErrorAnulacionSuscripcion(
            "Motivo de anulación inválido: usa plan_equivocado, "
            "alumno_equivocado, fecha_equivocada u otro.",
            422, "motivo_invalido")
    if valor != MOTIVO_OTRO:
        return valor, None
    texto = str(motivo_texto or "").strip()
    if not texto:
        raise ErrorAnulacionSuscripcion(
            "Escribe el motivo de la anulación.", 422,
            "motivo_texto_obligatorio")
    if len(texto) > MOTIVO_TEXTO_MAX:
        raise ErrorAnulacionSuscripcion(
            f"El motivo no puede superar los {MOTIVO_TEXTO_MAX} caracteres.",
            422, "motivo_texto_largo")
    return valor, texto


# ── Lectura ───────────────────────────────────────────────────────────────────
def _suscripcion_del_box(db: Session, tenant_id: int, suscripcion_id: int):
    suscripcion = (
        db.query(Suscripcion)
        .filter(Suscripcion.id == suscripcion_id,
                Suscripcion.tenant_id == tenant_id)
        .first()
    )
    if suscripcion is None:
        raise ErrorAnulacionSuscripcion(
            MENSAJE_NO_ENCONTRADA, 404, "no_encontrada")
    return suscripcion


def _condiciones_reservas_futuras(suscripcion):
    """Reservas FUTURAS de ESE plan: hoy en adelante (día de Chile)."""
    return [
        Reserva.suscripcion_id == suscripcion.id,
        Reserva.alumno_id == suscripcion.usuario_id,
        Clase.fecha >= hoy_santiago(),
    ]


def previa(db: Session, tenant_id: int, suscripcion_id: int) -> dict:
    """`{"reservas_futuras": N}`: lo que el modal muestra antes de confirmar."""
    suscripcion = _suscripcion_del_box(db, tenant_id, suscripcion_id)
    total = (
        db.query(func.count(Reserva.id))
        .join(Clase, Reserva.clase_id == Clase.id)
        .filter(
            Reserva.tenant_id == tenant_id,
            no_cancelada(Reserva.estado),
            *_condiciones_reservas_futuras(suscripcion),
        )
        .scalar()
    )
    return {"reservas_futuras": int(total or 0)}


# ── Escritura (UNA transacción) ───────────────────────────────────────────────
def anular(db: Session, tenant_id: int, admin_id: int, suscripcion_id: int,
           motivo, motivo_texto=None) -> dict:
    """Anula el plan: estado `anulada` + cancelación de reservas futuras.

    Bloquea la fila (`FOR UPDATE`), valida las reglas 1-4, marca la suscripción
    (estado, `anulada_en`, `anulada_por`, motivo y texto), cancela las reservas
    futuras de ESE plan con `cancelada_por_anulacion` (sin devolver créditos) y
    registra auditoría. El dinero (`pagos`, `transacciones_financieras`,
    `precio_pagado_clp`) NO se modifica: `pago_id` sólo se lee para la auditoría.

    Devuelve `{"suscripcion_id", "reservas_canceladas"}`.
    """
    motivo_norm, texto_norm = normalizar_motivo(motivo, motivo_texto)

    suscripcion = (
        db.query(Suscripcion)
        .filter(Suscripcion.id == suscripcion_id,
                Suscripcion.tenant_id == tenant_id)
        .with_for_update()
        .first()
    )
    if suscripcion is None:
        raise ErrorAnulacionSuscripcion(
            MENSAJE_NO_ENCONTRADA, 404, "no_encontrada")

    estado = getattr(suscripcion.estado, "value", suscripcion.estado)
    if estado == EstadoSuscripcion.anulada.value:
        raise ErrorAnulacionSuscripcion(
            MENSAJE_YA_ANULADA, 409, "ya_anulada")
    if suscripcion.mp_preapproval_id:
        # Cobro automático recurrente: anular dejaría el cargo mensual corriendo.
        raise ErrorAnulacionSuscripcion(
            TEXTO_COBRO_AUTOMATICO, 409, "cobro_automatico")
    if estado != EstadoSuscripcion.activo.value:
        raise ErrorAnulacionSuscripcion(
            MENSAJE_ESTADO_NO_ANULABLE.format(estado=estado or "sin estado"),
            409, "estado_no_anulable")

    plan = db.query(Plan).filter(Plan.id == suscripcion.plan_id).first()
    plan_nombre = getattr(plan, "nombre", None)
    pago_id = suscripcion.pago_id          # solo lectura: el pago NO se toca

    # Reservas futuras de ESE plan -> cancelada_por_anulacion (sin créditos).
    reservas_canceladas = cancelar_reservas_en_lote(
        db,
        tenant_id=tenant_id,
        condiciones=_condiciones_reservas_futuras(suscripcion),
        estado_nuevo=ESTADO_CANCELADA_POR_ANULACION,
        reembolsar_creditos=False,
    )

    suscripcion.estado = EstadoSuscripcion.anulada
    suscripcion.anulada_en = ahora_santiago()
    suscripcion.anulada_por = admin_id
    suscripcion.motivo_anulacion = motivo_norm
    suscripcion.motivo_anulacion_texto = texto_norm

    registrar_auditoria(
        db,
        tenant_id=tenant_id,
        usuario_id=admin_id,
        accion="UPDATE",
        entidad="suscripcion",
        entidad_id=suscripcion.id,
        detalle={
            "accion": "anular_plan",
            "usuario_id": suscripcion.usuario_id,
            "plan_id": suscripcion.plan_id,
            "plan_nombre": plan_nombre,
            "motivo": motivo_norm,
            "motivo_texto": texto_norm,
            "reservas_canceladas": reservas_canceladas,
            "pago_id": pago_id,
            "pago_no_modificado": True,
            "nota": ("El pago, la transacción financiera y precio_pagado_clp "
                     "no se modificaron."),
        },
    )
    # `registrar_auditoria` commitea la transacción completa (suscripción +
    # reservas + auditoría). Si la auditoría es secundaria y falló, este commit
    # asegura igual la anulación.
    db.commit()
    db.refresh(suscripcion)
    return {
        "suscripcion_id": suscripcion.id,
        "reservas_canceladas": reservas_canceladas,
    }
