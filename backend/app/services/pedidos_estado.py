"""
Cambios de estado de un pedido del Bazar: UNA sola implementación.

Antes vivían dentro de `PUT /pedidos/{id}/estado` y `POST /pedidos/{id}/rechazar`.
Con Mercado Pago hay un segundo camino que valida un pedido (el webhook cuando
el pago queda `approved`) y no puede haber dos copias de las reglas del stock:
`rechazar_pedido` devuelve el stock en la MISMA transacción, y si el webhook
tuviera su propia versión, el stock podría volver dos veces.

Los endpoints siguen haciendo sus validaciones (transiciones permitidas,
`FOR UPDATE`, 404/400/409 con los mismos mensajes) y delegan ACÁ el efecto:

* `marcar_validado` genera el código de retiro (una vez), avisa al alumno y
  commitea. Un pedido validado es lo que el BI cuenta como venta cobrada
  (`shared/estados.ESTADOS_PAGO_BAZAR`): el Bazar NO escribe en
  `transacciones_financieras`, así que la pasarela tampoco debe hacerlo.
  Cuando lo valida un ADMIN (`origen='manual'`) además crea su `Pago` manual
  (`origen='manual_admin'`, `registrado_por` = el admin) para que las pantallas
  muestren medio de pago y quién cobró; el `Pago` de Mercado Pago ya existe y
  llega por `pago_id`.
* `marcar_entregado` deja la traza de quién entregó y cuándo.
* `rechazar_pedido` devuelve el stock y avisa con el motivo.

`actor_id=None` = lo hizo la pasarela (no hay humano que auditar).
"""
import logging
import uuid
from typing import Optional

from sqlalchemy.orm import Session

from app.models.pago import Pago
from app.models.pedido import Pedido
from app.models.producto import Producto, ProductoVariante
from app.services import codigos_retiro
from app.services.notificaciones_panel import notificar_alumno
from app.utils.santiago import ahora_santiago

logger = logging.getLogger(__name__)

ORIGEN_MANUAL = "manual"
ORIGEN_MERCADOPAGO = "mercadopago"

# ── Pago del Bazar cobrado a mano (Bloque 4) ─────────────────────────────────
# `pagos.origen` (migración 102) del cobro cargado por un admin, el medio que
# usa el mesón cuando el flujo no trae uno (`carga_con_cobro.MEDIOS_PAGO`) y la
# referencia polimórfica de un pedido.
ORIGEN_PAGO_MANUAL_ADMIN = "manual_admin"
MEDIO_BAZAR_MANUAL = "otro"
REFERENCIA_PEDIDO = "pedido"

# Mensaje de campana para el alumno dueño cuando su pedido avanza.
# OJO: 'validado' NO está acá a propósito — ese aviso lleva el CÓDIGO DE RETIRO
# y lo arma `services/codigos_retiro.texto_validado()`.
MENSAJES_ESTADO_PEDIDO = {
    "entregado": "📦 Tu pedido de {producto} x{cantidad} fue entregado",
    "rechazado": "❌ Tu pedido de {producto} x{cantidad} fue rechazado",
}


def texto_rechazo(producto: str, cantidad: int, motivo: str) -> str:
    """Mensaje de campana del pedido rechazado, CON el motivo que dejó el box.

    Puro (se testea sin BD). El motivo se agrega al final para que el aviso
    funcione igual aunque venga vacío en una llamada interna.
    """
    base = MENSAJES_ESTADO_PEDIDO["rechazado"].format(
        producto=producto, cantidad=cantidad)
    return f"{base}. Motivo: {motivo}"


def _nombre_producto(db: Session, producto_id: int) -> str:
    nombre = db.query(Producto.nombre).filter(
        Producto.id == producto_id).first()
    return nombre.nombre if nombre else "tu producto"


def _marcar_origen(db: Session, pedido: Pedido, origen: str,
                   pago_id: Optional[int]) -> None:
    """Deja la traza del cobro online en el pedido (no-op en el flujo manual)."""
    if origen != ORIGEN_MERCADOPAGO:
        return
    pedido.origen_pago = ORIGEN_MERCADOPAGO
    if pago_id is not None:
        pedido.pago_id = pago_id


def _pago_del_pedido(db: Session, pedido: Pedido) -> Optional[Pago]:
    """El `Pago` que ya representa este pedido, o `None` si hay que crearlo.

    Mira el enlazado en el pedido (`pedidos.pago_id`: checkout de Mercado Pago o
    un `Pago` manual anterior) y, si no hay, uno colgado por referencia. Es la
    red de idempotencia del Bazar manual: dos validaciones no crean dos `Pago`.
    """
    if pedido.pago_id:
        pago = (db.query(Pago)
                .filter(Pago.id == pedido.pago_id,
                        Pago.tenant_id == pedido.tenant_id)
                .first())
        if pago is not None:
            return pago
    return (db.query(Pago)
            .filter(Pago.tenant_id == pedido.tenant_id,
                    Pago.referencia_tipo == REFERENCIA_PEDIDO,
                    Pago.referencia_id == pedido.id)
            .order_by(Pago.id.desc())
            .first())


def _registrar_pago_bazar_manual(db: Session, pedido: Pedido,
                                 actor_id: Optional[int]) -> Optional[Pago]:
    """Crea el `Pago` del pedido del Bazar cobrado A MANO por un admin.

    Un pedido validado a mano (transferencia o efectivo en el mesón) no tenía
    `Pago`: las pantallas del admin mostraban "Medio de pago" y "Cargado por"
    vacíos. Ahora queda un `Pago` `aprobado` con `concepto='bazar'`,
    `origen='manual_admin'`, `registrado_por` = el admin y el medio del flujo
    (`otro`: lo único que se sabe de un cobro en el mesón). El monto es el total
    del pedido redondeado a CLP entero (`pedidos.total` es Float).

    Si el pedido ya tiene `Pago` (el del webhook de Mercado Pago, o un
    reintento) NO se crea otro. Va en la MISMA transacción del cambio de estado:
    el que llama hace el `commit`.
    """
    existente = _pago_del_pedido(db, pedido)
    if existente is not None:
        if not pedido.pago_id:
            pedido.pago_id = existente.id
        return existente
    monto = int(round(float(pedido.total or 0)))
    pago = Pago(
        tenant_id=pedido.tenant_id,
        usuario_id=pedido.alumno_id,
        concepto="bazar",
        referencia_tipo=REFERENCIA_PEDIDO,
        referencia_id=pedido.id,
        monto_clp=monto,
        moneda="CLP",
        estado="aprobado",
        proveedor=ORIGEN_PAGO_MANUAL_ADMIN,
        origen=ORIGEN_PAGO_MANUAL_ADMIN,
        registrado_por=actor_id,
        precio_lista_clp=monto,
        descuento_clp=0,
        external_reference=str(uuid.uuid4()),
        metodo_pago=MEDIO_BAZAR_MANUAL,
        tipo_pago=MEDIO_BAZAR_MANUAL,
        estado_detalle="bazar_manual",
        pagado_en=ahora_santiago(),
        detalle_json={
            "origen": ORIGEN_PAGO_MANUAL_ADMIN,
            "registrado_por": actor_id,
            "pedido_id": pedido.id,
            "medio_pago": MEDIO_BAZAR_MANUAL,
            "monto_clp": monto,
        },
    )
    db.add(pago)
    db.flush()
    pedido.pago_id = pago.id
    return pago


def marcar_validado(db: Session, pedido: Pedido, *,
                    actor_id: Optional[int] = None,
                    origen: str = ORIGEN_MANUAL,
                    pago_id: Optional[int] = None) -> Pedido:
    """`pendiente → validado`: genera el código de retiro y avisa al alumno.

    Se llama con el pedido YA bloqueado (`with_for_update`) por el llamador. Si
    no hay código disponible se hace rollback y se propaga
    `codigos_retiro.SinCodigoDisponible` (el endpoint responde 503; el webhook
    deja el pago sin aplicar y la reconciliación reintenta).
    """
    pedido.estado = "validado"
    if not pedido.codigo_retiro:
        try:
            pedido.codigo_retiro = codigos_retiro.generar_codigo_unico(
                db, pedido.tenant_id)
        except codigos_retiro.SinCodigoDisponible:
            db.rollback()
            raise
    _marcar_origen(db, pedido, origen, pago_id)
    # Bazar MANUAL (Bloque 4): el pedido validado a mano por el admin registra su
    # `Pago` (concepto 'bazar', origen 'manual_admin', registrado_por = el admin).
    # El webhook de Mercado Pago NO entra acá: ese `Pago` ya existe y se enlazó
    # arriba con `_marcar_origen`.
    if origen == ORIGEN_MANUAL:
        _registrar_pago_bazar_manual(db, pedido, actor_id)
    db.commit()
    db.refresh(pedido)

    # Aviso en la campana del alumno dueño (best-effort, ya commiteado).
    # El aviso de validación llega con el CÓDIGO DE RETIRO adentro.
    notificar_alumno(
        db, pedido.alumno_id, "pedido_validado",
        codigos_retiro.texto_validado(
            _nombre_producto(db, pedido.producto_id), pedido.cantidad,
            pedido.codigo_retiro),
    )
    return pedido


def marcar_entregado(db: Session, pedido: Pedido, *,
                     actor_id: Optional[int] = None) -> Pedido:
    """`validado → entregado`, con la traza de quién entregó y cuándo."""
    pedido.estado = "entregado"
    pedido.entregado_por = actor_id
    pedido.entregado_en = ahora_santiago()
    db.commit()
    db.refresh(pedido)

    notificar_alumno(
        db, pedido.alumno_id, "pedido_entregado",
        MENSAJES_ESTADO_PEDIDO["entregado"].format(
            producto=_nombre_producto(db, pedido.producto_id),
            cantidad=pedido.cantidad),
    )
    return pedido


def rechazar_pedido(db: Session, pedido: Pedido, motivo: str, *,
                    actor_id: Optional[int] = None,
                    origen: str = ORIGEN_MANUAL) -> Pedido:
    """`pendiente → rechazado`: devuelve el stock y avisa el motivo.

    El stock se devuelve en la MISMA transacción que el cambio de estado, con el
    producto bloqueado: dos rechazos simultáneos no devuelven el stock dos veces.
    El llamador ya validó que el pedido estaba `pendiente` (un pedido cobrado se
    devuelve con un reembolso, no con un rechazo).

    Tallas (migración 083): si el pedido trae `variante_id`, lo que se bloquea y
    repone es la fila de `producto_variantes` (el stock se descontó de ahí). En un
    producto con variantes `productos.stock` NUNCA se toca: queda congelado.
    Los dos caminos de la pasarela que devuelven stock (pago rechazado y
    expiración de un pago no cobrado) pasan por acá, así que heredan la regla.
    """
    motivo = (motivo or "").strip()
    producto = (
        db.query(Producto)
        .filter(Producto.id == pedido.producto_id)
        .with_for_update()
        .first()
    )
    variante = None
    if pedido.variante_id:
        variante = (
            db.query(ProductoVariante)
            .filter(ProductoVariante.id == pedido.variante_id)
            .filter(ProductoVariante.producto_id == pedido.producto_id)
            .with_for_update()
            .first()
        )
    if variante is not None:
        variante.stock = (variante.stock or 0) + pedido.cantidad
    elif producto is not None and not producto.tiene_variantes:
        producto.stock = (producto.stock or 0) + pedido.cantidad
    pedido.estado = "rechazado"
    _marcar_origen(db, pedido, origen, None)
    db.commit()
    db.refresh(pedido)

    notificar_alumno(
        db, pedido.alumno_id, "pedido_rechazado",
        texto_rechazo(producto.nombre if producto else "tu producto",
                      pedido.cantidad, motivo),
    )
    return pedido
