"""De una transacción financiera a su COBRO: `Pago`, medio de pago y "cargado por".

Una sola definición para el desglose de "Ingresos" de Kpis
(`/kpis/desglose/ingresos` y `/kpis/desglose/ingresos-membresia`) y para el "Detalle de
Movimientos" de Reportes (`/finanzas/transacciones`).

  * Las ETIQUETAS salen del resolvedor ÚNICO de "Pagos del día"
    (`pagos_del_dia.medio_y_cargado_por`): "Tarjeta de crédito", "Transferencia",
    "Efectivo", "Pagó el alumno" o el nombre del administrador. Acá no hay otra tabla
    de medios ni otra regla de quién cargó el cobro.
  * El VÍNCULO transacción -> `Pago` reutiliza el del historial del alumno
    (`historial_alumno_service.pagos_aprobados_por_suscripcion`), que resuelve las tres
    vías: `pagos.referencia_id`, `suscripciones.pago_id` y el saldo de un plan diferido
    (`pagos_diferidos`).

Vías según `referencia_tipo` de la transacción:

  * `'suscripcion'`  -> el `Pago` de esa membresía (las tres vías del historial; si tiene
                        varios aprobados gana el último, igual que en la ficha).
  * `'solicitud_plan'` -> `solicitudes_planes.pago_id` (el checkout que pagó la
                        solicitud). Un comprobante aprobado a mano NO tiene `Pago`.
  * `'pedido'` (Bazar) y cualquier otra -> sin cobro enlazado en este bloque.

Una transacción sin cobro enlazable NO aparece en el dict: la UI pinta "—". No se
adivina el medio ni quién lo cargó. Todo es SOLO LECTURA y se resuelve en a lo sumo dos
consultas para TODAS las filas del período (nada de N+1 por fila).
"""
from sqlalchemy import and_
from sqlalchemy.orm import Session

from app.models.pago import Pago
from app.models.solicitud_plan import SolicitudPlan
from app.models.usuario import Usuario
from app.services.historial_alumno_service import pagos_aprobados_por_suscripcion
from app.services.pagos_del_dia import medio_y_cargado_por

# `transacciones_financieras.referencia_tipo` de las dos referencias que este módulo sabe
# enlazar con un `Pago`.
REFERENCIA_SUSCRIPCION = "suscripcion"
REFERENCIA_SOLICITUD = "solicitud_plan"

# Lo que se devuelve cuando la transacción no tiene cobro enlazable.
SIN_COBRO = {"medio_pago": None, "cargado_por": None}


def _pagos_aprobados_por_solicitud(db: Session, tenant_id: int, ids) -> dict:
    """`{solicitud_id: (Pago, nombre_admin)}`: el cobro online de cada solicitud de plan.

    `solicitudes_planes.pago_id` es el checkout que pagó la solicitud (migración 067). Una
    solicitud pagada con comprobante aprobado a mano NO tiene fila en `pagos`: no entra al
    dict y la UI pinta "—". El nombre del administrador sale del LEFT JOIN a `usuarios` por
    `pagos.registrado_por` (mismo criterio que `pagos_del_dia` y el historial). UNA consulta
    para todas las solicitudes.
    """
    ids = [i for i in ids if i is not None]
    if not ids:
        return {}
    filas = (
        db.query(SolicitudPlan.id, Pago, Usuario.nombre)
        .join(Pago, and_(
            Pago.id == SolicitudPlan.pago_id,
            Pago.tenant_id == SolicitudPlan.tenant_id,
        ))
        .outerjoin(Usuario, and_(
            Usuario.id == Pago.registrado_por,
            Usuario.tenant_id == Pago.tenant_id,
        ))
        .filter(SolicitudPlan.tenant_id == tenant_id,
                SolicitudPlan.id.in_(ids))
        .all()
    )
    return {solicitud_id: (pago, admin) for solicitud_id, pago, admin in filas}


def cobros_de_transacciones(db: Session, tenant_id: int, referencias) -> dict:
    """`{(referencia_tipo, referencia_id): {"medio_pago", "cargado_por"}}` de esas filas.

    `referencias` es cualquier iterable de pares `(referencia_tipo, referencia_id)` (los de
    las transacciones del período). Se consulta UNA vez por tabla de referencia, sólo si
    hay filas de ese tipo: 0, 1 o 2 consultas para toda la página.
    """
    referencias = list(referencias)
    suscripciones = sorted({rid for tipo, rid in referencias
                            if tipo == REFERENCIA_SUSCRIPCION and rid is not None})
    solicitudes = sorted({rid for tipo, rid in referencias
                          if tipo == REFERENCIA_SOLICITUD and rid is not None})
    cobros = {}
    if suscripciones:
        for suscripcion_id, (pago, nombre_admin) in pagos_aprobados_por_suscripcion(
                db, tenant_id, suscripciones).items():
            cobros[(REFERENCIA_SUSCRIPCION, suscripcion_id)] = medio_y_cargado_por(
                pago, nombre_admin)
    if solicitudes:
        for solicitud_id, (pago, nombre_admin) in _pagos_aprobados_por_solicitud(
                db, tenant_id, solicitudes).items():
            cobros[(REFERENCIA_SOLICITUD, solicitud_id)] = medio_y_cargado_por(
                pago, nombre_admin)
    return cobros


def cobro_de_fila(cobros: dict, referencia_tipo, referencia_id) -> dict:
    """`{"medio_pago", "cargado_por"}` de UNA fila; sin cobro enlazado, los dos en None."""
    return cobros.get((referencia_tipo, referencia_id)) or dict(SIN_COBRO)
