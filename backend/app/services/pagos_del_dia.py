"""
Cobros del día: la lista que abre la tarjeta "Ingresos de hoy" del dashboard admin.

Qué cuenta como "pago del día": una fila de `pagos` —de una MEMBRESÍA
(`concepto='membresia'`) o de una compra del BAZAR (`concepto='bazar'`)— cuyo estado
es `aprobado` (la plata existe) o `pendiente` (MP lo informó y todavía no se acreditó)
y cuya fecha —el `pagado_en` de MP o, si no vino, el `created_at`— cae en el día
CALENDARIO de Chile. `iniciado` (el alumno abrió el checkout y no pasó nada más) NO
entra: no hay nada que mirar todavía.

⚠️ Los pedidos del Bazar cargados a MANO (sin checkout de MP) no crean fila en `pagos`
ni en `transacciones_financieras`: no aparecen acá (ver reporte: PENDIENTE).

`estado` del negocio, que es lo que pinta la tarjeta:

* `activo`    → el cobro aprobado ya tiene su `Suscripcion` activa (sólo membresías);
* `pendiente` → el dinero existe (o está en camino) pero el plan todavía no
                está activo: webhook perdido, plan en cola o cobro sin acreditar.

El filtro por día se hace sobre `coalesce(pagado_en, created_at)` y con los
bordes de `utils/santiago`: un cobro de las 21:30 de Chile es del día chileno,
no del día UTC del servidor.

Las CORTESIAS (el `Pago` de $0 con medio `cortesia`, ver `shared.estados`)
SIGUEN apareciendo en la lista —con medio "Cortesía" y el admin que las cargó—
pero NO son un cobro: no suman a `resumen.cantidad` ni a `pendientes_activar`.
El total en plata no cambia (ya suman $0).
"""
from datetime import date, datetime, timezone
from types import SimpleNamespace
from typing import Optional, Sequence

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session, aliased

from app.models.pago import Pago
from app.models.pago_diferido import PagoDiferido
from app.models.pedido import Pedido
from app.models.plan import Plan
from app.models.producto import Producto
from app.models.solicitud_plan import SolicitudPlan
from app.models.suscripcion import Suscripcion
from app.models.usuario import Usuario
from app.utils.santiago import (
    SANTIAGO, fin_del_dia_chile, hoy_santiago, inicio_del_dia_chile,
)
# Regla ÚNICA de "cortesía" (Pago de $0 con medio `cortesia`): vive en el paquete
# neutral `shared.estados`, la misma que usan Dashboard, alumnos nuevos y carga con
# cobro. Acá se usa el helper Python y se re-exporta `es_cortesia`/`MEDIO_CORTESIA`.
from shared.estados import MEDIO_CORTESIA, es_pago_cortesia

CONCEPTO_MEMBRESIA = "membresia"
CONCEPTO_BAZAR = "bazar"
# Saldo de un plan cargado con "Paga después" (migración 106): el plan ya estaba
# activo y recién al pagarse nace su `Pago` (migración 106). Cuenta como
# membresía en la lista del día cuando el pago existe (`aprobado`), y NO antes:
# mientras está impago no hay fila en `pagos`.
CONCEPTO_PAGO_DIFERIDO = "pago_diferido"
# Los orígenes que la lista muestra ("Origen: Membresía / Bazar"). El pago
# diferido se muestra como Membresía (ver `origen_del_pago`).
CONCEPTOS_DEL_DIA = (CONCEPTO_MEMBRESIA, CONCEPTO_BAZAR, CONCEPTO_PAGO_DIFERIDO)

# Estados del cobro que la tarjeta muestra. El resto (`iniciado`, `rechazado`,
# `cancelado`, `reembolsado`, `expirado`) no es "un pago del día".
ESTADOS_DEL_DIA = ("aprobado", "pendiente")

# Tope defensivo: la tarjeta es un resumen del día. Un pico absurdo de filas no
# puede volver lenta la carga del dashboard.
MAX_PAGOS = 200


def rango_del_dia(dia: Optional[date] = None) -> tuple[date, datetime, datetime]:
    """`(día, 00:00:00, 23:59:59)` de ese día en hora de Chile (hoy por defecto)."""
    dia = dia or hoy_santiago()
    return dia, inicio_del_dia_chile(dia), fin_del_dia_chile(dia)


def hora_chile(instante: Optional[datetime]) -> Optional[str]:
    """`HH:MM` en hora de Chile. Las columnas son tz-aware; NULL -> None."""
    if instante is None:
        return None
    if instante.tzinfo is None:
        instante = instante.replace(tzinfo=timezone.utc)
    return instante.astimezone(SANTIAGO).strftime("%H:%M")


def valor_estado(estado) -> str:
    """`EstadoSuscripcion.activo` -> 'activo' (`str(Enum)` no sirve en py3.11+)."""
    return str(getattr(estado, "value", estado) or "")


def origen_del_pago(pago) -> str:
    """`membresia` | `bazar`. Un concepto raro se trata como membresía (nunca se inventa).

    El saldo de un plan diferido (`pago_diferido`) ES una membresía: el plan ya
    estaba activo y este cobro cierra su deuda.
    """
    concepto = getattr(pago, "concepto", None)
    if concepto == CONCEPTO_PAGO_DIFERIDO:
        return CONCEPTO_MEMBRESIA
    return concepto if concepto in CONCEPTOS_DEL_DIA else CONCEPTO_MEMBRESIA


def canal_del_pago(pago) -> tuple:
    """`(canal, detalle)`: por dónde entró la plata.

    Los cobros de `pagos` pueden venir del checkout de Mercado Pago o de una carga
    manual del admin (`origen='manual_admin'`). El canal lo dice `origen`; el
    `metodo_pago` (visa, debit_card, transferencia, efectivo…) va como detalle.
    """
    metodo = getattr(pago, "metodo_pago", None)
    tipo = getattr(pago, "tipo_pago", None)
    detalle = metodo or tipo
    if str(getattr(pago, "origen", "") or "").lower() == "manual_admin" \
            or str(getattr(pago, "proveedor", "") or "").lower() == "manual_admin":
        return "Cobro manual", detalle
    return "Mercado Pago", detalle


# ── Tipo de cobro: crédito / débito / efectivo ──────────────────────────────
# `pagos.tipo_pago` guarda el `payment_type_id` de Mercado Pago (lo escribe el
# webhook) y `metodo_pago`, el `payment_method_id` ("visa", "master", …). Cuando el
# tipo viene informado se muestra el medio REAL; cuando no (cobros viejos o sin
# detalle de MP) NO se adivina: se cae al canal que sí existe ("Mercado Pago").
TIPOS_COBRO = {
    "credit_card": ("tarjeta_credito", "Tarjeta de crédito"),
    "debit_card": ("tarjeta_debito", "Tarjeta de débito"),
    "account_money": ("cuenta_mp", "Cuenta de Mercado Pago"),
    "bank_transfer": ("transferencia", "Transferencia"),
    "ticket": ("efectivo", "Efectivo"),
    "atm": ("efectivo", "Efectivo"),
    # Cobros manuales de la ficha (`pagos.tipo_pago` = medio elegido).
    "transferencia": ("transferencia", "Transferencia"),
    # "Tarjeta" = cobro manual con tarjeta (medio `tarjeta` de "Cargar plan con
    # cobro"). No se confunde con las tarjetas de Mercado Pago: esas traen
    # `credit_card` / `debit_card` y se etiquetan "Tarjeta de credito/debito".
    "tarjeta": ("tarjeta", "Tarjeta"),
    "efectivo": ("efectivo", "Efectivo"),
    "otro": ("otro", "Otro"),
    # CORTESIA de la ficha (`MEDIO_CORTESIA`): el plan se cargo con valor 0. Es un
    # registro MANUAL (origen `manual_admin`) de $0, no de Mercado Pago.
    MEDIO_CORTESIA: (MEDIO_CORTESIA, "Cortesía"),
}
CLAVE_CANAL = "canal"


def tipo_cobro_del_pago(pago) -> tuple:
    """`(clave, etiqueta)` del medio de pago, o `(None, None)` si MP no lo informó."""
    tipo = str(getattr(pago, "tipo_pago", None) or "").strip().lower()
    return TIPOS_COBRO.get(tipo, (None, None))


# ── Medio de pago y "Cargado por": UNA sola regla para la vista del admin ────
# Son las dos preguntas que la pantalla "Pagos del día" tiene que responder de
# cada cobro: ¿con qué se pagó? y ¿quién lo cargó? Antes cada superficie lo
# resolvía por su cuenta y el admin terminaba leyendo el valor crudo de MP
# ("credit_card", "visa") o un "Admin #12" inventado. Ahora sale todo de acá.
PAGADOR_ALUMNO = "Pagó el alumno"
MEDIO_MERCADO_PAGO = "Mercado Pago"
MEDIO_TRANSFERENCIA = "Transferencia"
# Medios que el admin elige a mano en la ficha (`carga_con_cobro.MEDIOS_PAGO`,
# sin `paga_despues`: ese no crea `Pago`), mas `cortesia` (el `Pago` de $0 de una
# cortesia). Cualquier otro valor no se traduce.
MEDIOS_MANUALES = ("transferencia", "tarjeta", "efectivo", "otro", "cortesia")


def _clave(valor) -> str:
    """Normaliza un campo de `pagos` para compararlo (minúsculas, sin espacios)."""
    return str(valor or "").strip().lower()


def es_cobro_manual(pago) -> bool:
    """¿Lo registró un admin a mano? (`origen` o `proveedor` = manual_admin)."""
    return (_clave(getattr(pago, "origen", None)) == "manual_admin"
            or _clave(getattr(pago, "proveedor", None)) == "manual_admin")


def es_cortesia(pago) -> bool:
    """¿El `Pago` es una cortesía? (monto 0 con `tipo_pago`/`metodo_pago` = `cortesia`).

    La regla vive en `shared.estados.es_pago_cortesia` (una sola definición para la
    pantalla del día, el Dashboard, "alumnos nuevos" y el SQL). La cortesía SIGUE
    apareciendo en la lista, pero NO cuenta como cobro: no suma a las cantidades.
    """
    if pago is None:
        return False
    return es_pago_cortesia(
        getattr(pago, "monto_clp", None),
        getattr(pago, "tipo_pago", None),
        getattr(pago, "metodo_pago", None),
    )


def medio_y_cargado_por(pago, nombre_admin=None) -> dict:
    """`{"medio_pago", "cargado_por"}`: cómo se pagó y quién lo cargó.

    `nombre_admin` es el `usuarios.nombre` de `pagos.registrado_por` (el JOIN lo
    hace `resumen_del_dia`). Si el admin se borró o el cobro no lo tiene, llega
    `None` y `cargado_por` queda en `None`: NUNCA se inventa un "Admin #12".

    Reglas, en este orden:

    1. **Cobro manual del admin** (`origen='manual_admin'`): el medio es
       `tipo_pago`/`metodo_pago` (transferencia, efectivo u otro — las únicas
       opciones de la ficha) y `cargado_por` es el administrador que lo cargó.
    2. **Mercado Pago con `tipo_pago`**: la etiqueta REAL del `payment_type_id`
       (Tarjeta de crédito / débito / Cuenta de Mercado Pago / Transferencia /
       Efectivo) y `cargado_por` = "Pagó el alumno".
    3. **Saldo de un plan diferido** (`concepto='pago_diferido'`) sin tipo de MP:
       el comprobante aprobado es una transferencia. El `Pago` sólo guarda quién
       lo aprobó en `registrado_por` (NULL si cerró por webhook de tarjeta), así
       que el admin sale de ahí o queda en `None`.
    4. **Mercado Pago sin `tipo_pago`** (cobros viejos): "Mercado Pago". No se
       adivina una tarjeta que MP nunca informó.
    """
    nombre_admin = str(nombre_admin or "").strip() or None
    if es_cobro_manual(pago):
        medio = None
        for campo in ("tipo_pago", "metodo_pago"):
            clave = _clave(getattr(pago, campo, None))
            if clave in MEDIOS_MANUALES:
                medio = TIPOS_COBRO[clave][1]
                break
        return {"medio_pago": medio, "cargado_por": nombre_admin}
    _, etiqueta = tipo_cobro_del_pago(pago)
    if etiqueta:
        # Un pago diferido pagado con tarjeta por el alumno cae acá: el medio
        # REAL es el que informó MP (antes se mostraba "Transferencia").
        return {"medio_pago": etiqueta, "cargado_por": PAGADOR_ALUMNO}
    if getattr(pago, "concepto", None) == CONCEPTO_PAGO_DIFERIDO:
        return {"medio_pago": MEDIO_TRANSFERENCIA, "cargado_por": nombre_admin}
    return {"medio_pago": MEDIO_MERCADO_PAGO, "cargado_por": PAGADOR_ALUMNO}


def texto_producto(nombre, talla=None) -> Optional[str]:
    """Nombre del producto del Bazar con su talla cuando el pedido la tiene.

    La talla es la COPIA que guarda el pedido al comprar (`pedidos.talla`): renombrar
    o borrar la variante después no reescribe el texto de la tarjeta.
    """
    nombre = str(nombre or "").strip()
    if not nombre:
        return None
    talla = str(talla or "").strip()
    return f"{nombre} · Talla {talla}" if talla else nombre


def serializar_pago(pago, solicitud, alumno, plan, suscripcion,
                    origen_detalle=None, nombre_admin=None) -> dict:
    """Una fila de la lista: lo que la tarjeta necesita para pintarla.

    `estado` se deriva del NEGOCIO (¿hay suscripción activa?), no del cobro:
    un pago aprobado con el plan todavía en cola es "pendiente" para el admin.
    `estado_pago` es el estado REAL del cobro (aprobado / pendiente / cancelado…).
    `origen` dice si el cobro es de una membresía o de una compra del Bazar;
    `producto` es el plan (membresía) o el producto con talla (Bazar).
    `tipo_cobro` es el medio de pago ("Tarjeta de crédito", …) y `tipo_cobro_clave`
    la clave para elegir el ícono; si MP no informó el tipo se devuelve el canal.
    `medio_pago` y `cargado_por` son las dos respuestas de la vista admin (medio
    legible y quién lo cargó) y salen del ÚNICO resolvedor
    `medio_y_cargado_por`: nunca el valor crudo de MP. `nombre_admin` es el
    `usuarios.nombre` de `pagos.registrado_por` (None si no hay admin).
    `es_cortesia` marca la fila de $0 con medio "Cortesía": la fila se muestra,
    pero no cuenta como cobro en las cantidades.
    """
    instante = pago.pagado_en or pago.created_at
    activo = (pago.estado == "aprobado" and suscripcion is not None
              and valor_estado(suscripcion.estado) == "activo")
    nombre = getattr(alumno, "nombre", None) or f"Alumno #{pago.usuario_id}"
    origen = origen_del_pago(pago)
    nombre_plan = (getattr(plan, "nombre", None) if plan is not None else None)
    detalle = origen_detalle if origen == CONCEPTO_BAZAR else nombre_plan
    canal, canal_detalle = canal_del_pago(pago)
    tipo_clave, tipo_etiqueta = tipo_cobro_del_pago(pago)
    if not tipo_etiqueta:
        # Sin `tipo_pago` no se inventa el medio: se muestra el canal REAL del cobro.
        tipo_clave, tipo_etiqueta = CLAVE_CANAL, canal
    cobro = medio_y_cargado_por(pago, nombre_admin)
    # Estado del NEGOCIO: en una membresía es "activo" sólo si el plan ya está activo;
    # en el Bazar no hay plan que activar, así que un cobro aprobado ya está "activo".
    if origen == CONCEPTO_BAZAR:
        estado_negocio = "activo" if pago.estado == "aprobado" else "pendiente"
    else:
        estado_negocio = "activo" if activo else "pendiente"
    return {
        "pago_id": pago.id,
        "alumno_id": pago.usuario_id,
        "nombre": nombre,
        # Correo del alumno: la lista del día lo muestra bajo el nombre. Si el
        # alumno no está (dato viejo) se devuelve None, nunca un texto inventado.
        "correo": getattr(alumno, "correo", None),
        "plan": detalle or "Sin plan",
        "producto": detalle,
        "origen": origen,
        "origen_detalle": detalle,
        "monto_clp": int(pago.monto_clp or 0),
        # Cortesía = Pago de $0 con medio `cortesia`. La fila se muestra igual;
        # las cantidades de cobros la excluyen (ver `es_cortesia`).
        "es_cortesia": es_cortesia(pago),
        "hora": hora_chile(instante),
        "fecha": instante.isoformat() if instante else None,
        "estado": estado_negocio,
        "estado_pago": pago.estado,
        "metodo": ("manual_admin"
                   if str(getattr(pago, "origen", "") or "").lower() == "manual_admin"
                   else "mercadopago"),
        "origen_cobro": (getattr(pago, "origen", None) or "mercadopago"),
        "canal": canal,
        "canal_detalle": canal_detalle,
        "tipo_cobro": tipo_etiqueta,
        "tipo_cobro_clave": tipo_clave,
        # Vista admin: "Medio de pago" y "Cargado por" (etiquetas legibles, o
        # None si el dato no existe: la pantalla pinta "—"). Sólo para admin.
        "medio_pago": cobro["medio_pago"],
        "cargado_por": cobro["cargado_por"],
        "solicitud_id": getattr(solicitud, "id", None),
        "suscripcion_id": getattr(suscripcion, "id", None),
    }


def suscripciones_por_pago(db: Session, tenant_id: int,
                           pagos_ids: Sequence[int]) -> dict:
    """`{pago_id: Suscripcion}` de las suscripciones creadas por esos cobros.

    Se consulta aparte (y no con un JOIN) para que un pago con dos
    suscripciones —dato viejo o un reintento— no duplique su fila. Si hay más de
    una, gana la ACTIVA.
    """
    if not pagos_ids:
        return {}
    filas = (
        db.query(Suscripcion)
        .filter(Suscripcion.tenant_id == tenant_id)
        .filter(Suscripcion.pago_id.in_(list(pagos_ids)))
        .order_by(Suscripcion.id)
        .all()
    )
    mapa = {}
    for suscripcion in filas:
        actual = mapa.get(suscripcion.pago_id)
        if actual is None or valor_estado(suscripcion.estado) == "activo":
            mapa[suscripcion.pago_id] = suscripcion
    return mapa


def suscripciones_por_pago_diferido(db: Session, tenant_id: int,
                                    pagos_ids: Sequence[int]) -> dict:
    """`{pago_id: Suscripcion}` de las deudas de plan diferido que esos cobros cerraron.

    Un `Pago` de `concepto='pago_diferido'` NO apunta a la suscripción por
    `referencia_id` (apunta a la DEUDA, `referencia_tipo='pago_diferido'`): el
    plan ya estaba activo desde la carga. Se resuelve por
    `pagos_diferidos.pago_id`, así la fila del día dice "activo" igual que
    cualquier otra membresía pagada.
    """
    if not pagos_ids:
        return {}
    filas = (
        db.query(PagoDiferido.pago_id, Suscripcion)
        .join(Suscripcion, Suscripcion.id == PagoDiferido.suscripcion_id)
        .filter(PagoDiferido.tenant_id == tenant_id)
        .filter(PagoDiferido.pago_id.in_(list(pagos_ids)))
        .all()
    )
    return {pago_id: suscripcion for pago_id, suscripcion in filas
            if pago_id is not None}


def productos_por_pedido(db: Session, tenant_id: int,
                         pedidos_ids: Sequence[int]) -> dict:
    """`{pedido_id: nombre del producto (+ talla si la tiene)}` de ese día.

    Se consulta aparte (igual que las suscripciones) para no duplicar filas del
    pago ni tocar el JOIN de las membresías. Sin ids no se consulta nada.
    """
    if not pedidos_ids:
        return {}
    filas = (
        db.query(Pedido.id, Producto.nombre, Pedido.talla)
        .outerjoin(Producto, Producto.id == Pedido.producto_id)
        .filter(Pedido.tenant_id == tenant_id)
        .filter(Pedido.id.in_(list(pedidos_ids)))
        .all()
    )
    return {
        pedido_id: texto_producto(nombre, talla)
        for pedido_id, nombre, talla in filas
        if texto_producto(nombre, talla)
    }


def resumen_del_dia(db: Session, tenant_id: int,
                    dia: Optional[date] = None) -> dict:
    """`GET /admin/pagos-del-dia`: cantidad, total CLP y lista del día.

    La lista incluye MEMBRESÍAS y compras del BAZAR pagadas por Mercado Pago (las
    dos viven en `pagos`). El origen de cada fila lo resuelve `origen_del_pago`.
    `cantidad` cuenta los COBROS: las cortesías (Pago de $0) aparecen en la lista
    pero no suman ahí (ni en `pendientes_activar`); `total_clp` no cambia.
    """
    dia, inicio, fin = rango_del_dia(dia)
    fecha_cobro = func.coalesce(Pago.pagado_en, Pago.created_at)
    plan_solicitud = aliased(Plan)
    plan_suscripcion = aliased(Plan)
    # Plan del saldo de un plan diferido (`pago_diferido`, migración 106).
    deuda_ref = aliased(PagoDiferido)
    plan_diferido = aliased(Plan)
    suscripcion_ref = aliased(Suscripcion)
    # Administrador que cargó/aprobó el cobro manual (`pagos.registrado_por`).
    # Alias propio: el `Usuario` de la consulta es el ALUMNO.
    admin_ref = aliased(Usuario)
    plan_nombre = func.coalesce(plan_solicitud.nombre, plan_suscripcion.nombre,
                                plan_diferido.nombre)
    filas = (
        db.query(Pago, SolicitudPlan, Usuario, plan_nombre.label("plan_nombre"),
                 admin_ref.nombre.label("admin_nombre"))
        # La solicitud se busca por `referencia_id` (el id de la solicitud) y no
        # por `solicitudes_planes.pago_id`: es el vínculo que escribe
        # `crear_pago_membresia` y no depende de que el pago se haya enlazado
        # después. El tipo de referencia evita cruzar un pago de suscripción con
        # una solicitud que tenga el mismo id. El tenant va en el ON para no
        # cruzar boxes. Un cobro del Bazar tiene `referencia_id` = id del pedido,
        # así que ambos JOIN quedan en NULL (el producto se resuelve aparte).
        .outerjoin(SolicitudPlan, and_(
            SolicitudPlan.id == Pago.referencia_id,
            SolicitudPlan.tenant_id == Pago.tenant_id,
            or_(Pago.referencia_tipo == "solicitud_plan",
                Pago.referencia_tipo.is_(None)),
            Pago.concepto == CONCEPTO_MEMBRESIA,
        ))
        .outerjoin(plan_solicitud, and_(
            plan_solicitud.id == SolicitudPlan.plan_id,
            plan_solicitud.tenant_id == Pago.tenant_id,
        ))
        .outerjoin(suscripcion_ref, and_(
            suscripcion_ref.id == Pago.referencia_id,
            suscripcion_ref.tenant_id == Pago.tenant_id,
            Pago.referencia_tipo == "suscripcion",
        ))
        .outerjoin(plan_suscripcion, and_(
            plan_suscripcion.id == suscripcion_ref.plan_id,
            plan_suscripcion.tenant_id == Pago.tenant_id,
        ))
        # `referencia_id` de un pago diferido = id de la DEUDA (`pagos_diferidos`).
        .outerjoin(deuda_ref, and_(
            deuda_ref.id == Pago.referencia_id,
            deuda_ref.tenant_id == Pago.tenant_id,
            Pago.referencia_tipo == "pago_diferido",
        ))
        .outerjoin(plan_diferido, and_(
            plan_diferido.id == deuda_ref.plan_id,
            plan_diferido.tenant_id == Pago.tenant_id,
        ))
        .outerjoin(Usuario, and_(
            Usuario.id == Pago.usuario_id,
            Usuario.tenant_id == Pago.tenant_id,
        ))
        # Quién cargó el cobro (admin). LEFT JOIN: un admin borrado deja
        # `registrado_por` en NULL y la fila sigue en la lista con "—".
        .outerjoin(admin_ref, and_(
            admin_ref.id == Pago.registrado_por,
            admin_ref.tenant_id == Pago.tenant_id,
        ))
        .filter(Pago.tenant_id == tenant_id)
        .filter(Pago.concepto.in_(CONCEPTOS_DEL_DIA))
        .filter(Pago.estado.in_(ESTADOS_DEL_DIA))
        .filter(fecha_cobro >= inicio)
        .filter(fecha_cobro <= fin)
        .order_by(fecha_cobro.desc())
        .limit(MAX_PAGOS)
        .all()
    )

    ids_pagos = [pago.id for pago, *_ in filas]
    ids_diferido = [pago.id for pago, *_ in filas
                    if getattr(pago, "concepto", None) == CONCEPTO_PAGO_DIFERIDO]
    # Solo se consulta la tabla nueva si algún cobro del día es un plan
    # diferido: los días sin deudas no pagan una consulta extra.
    vigencias = suscripciones_por_pago_diferido(db, tenant_id, ids_diferido)
    vigencias.update(suscripciones_por_pago(db, tenant_id, ids_pagos))
    pedidos_bazar = [
        getattr(pago, "referencia_id", None) for pago, *_ in filas
        if origen_del_pago(pago) == CONCEPTO_BAZAR
        and getattr(pago, "referencia_id", None)
    ]
    productos = productos_por_pedido(db, tenant_id, pedidos_bazar)
    pagos = []
    for pago, solicitud, alumno, plan_info, admin_nombre in filas:
        # En produccion llega el nombre (coalesce); los dobles de test pueden
        # devolver un objeto con `.nombre`. Se acepta cualquiera de los dos.
        if plan_info is None or isinstance(plan_info, str):
            plan_obj = SimpleNamespace(nombre=plan_info) if plan_info else None
        else:
            plan_obj = plan_info
        pagos.append(serializar_pago(
            pago, solicitud, alumno, plan_obj, vigencias.get(pago.id),
            origen_detalle=productos.get(
                getattr(pago, "referencia_id", None)),
            nombre_admin=admin_nombre))
    return {
        "fecha": dia.isoformat(),
        "resumen": {
            # Las cortesías SIGUEN en la lista (`pagos`), pero no son cobros: no
            # suman a la cantidad ni a "pendientes de activar" (no hay plata que
            # activar). El total en plata no cambia: ya suman $0.
            "cantidad": sum(1 for p in pagos if not p["es_cortesia"]),
            "total_clp": sum(p["monto_clp"] for p in pagos),
            "pendientes_activar": sum(
                1 for p in pagos
                if p["estado"] == "pendiente" and not p["es_cortesia"]),
        },
        "pagos": pagos,
    }
