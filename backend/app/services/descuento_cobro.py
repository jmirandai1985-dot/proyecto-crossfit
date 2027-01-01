"""Objeto UNIFORME de descuento de un plan/cobro (lo que pintan las 4 pantallas).

Una sola forma para Resumen, Membresias, Beneficios, Detalle de pagos y
`GET /suscripciones`:

    {precio_lista_clp, descuento_clp, descuento_pct, cobrado_clp, origen, sin_cobro}

Reglas (decision 2026-12):
  * Se arma **desde el `Pago`** aprobado de la suscripcion (no de la resta
    "precio de lista menos lo que sumaron las transacciones"). Por eso:
      - **sin `Pago`** (plan cargado sin cobro, p. ej. alta del meson o un plan
        diferido aun impago): `origen = "ninguno"`, `sin_cobro = True`, sin
        descuento — NO se inventa un 100 % de descuento;
      - **cortesia real** (`Pago` de $0 con medio `cortesia`): `origen =
        "cortesia"`, descuento 100 % (`descuento_clp = lista`, `pct = 100`);
      - **cobro manual con descuento** (`origen='manual_admin'`): `origen =
        "manual"` y el `%` exacto sale con `porcentaje_desde_precios(lista, cobrado)`;
      - **promocion** (beneficio F2 o credito de referido detras del pago):
        `origen = "promo"`;
      - **pago con descuento que no es manual ni promo** (convenio historico o
        referido sin credito enlazado): `origen = "porcentaje_vigente"`;
      - **pago sin descuento**: `origen = "ninguno"` (con `sin_cobro = False`).
  * **Pagos diferidos** (el `Pago` que cierra la deuda no guarda lista ni
    descuento): no se toca ningun dato historico; aca se resuelve al leer con la
    lista del PLAN y lo cobrado del `Pago` (`monto_clp`), y si hay diferencia el
    origen es `"manual"` (el valor con descuento se fijo al cargar el plan).
  * `cobrado_clp` es lo cobrado por el **plan**: en Checkout Pro `pago.monto_clp`
    incluye la matricula, asi que cuando el `Pago` trae su discriminacion
    (`precio_lista_clp` + `descuento_clp`) el cobrado del plan es
    `lista - descuento` y la matricula no ensucia la linea.

Las funciones puras (`objeto_descuento`) se prueban sin BD en
`tests/test_descuento_cobro_unit.py`.
"""
from shared.estados import es_pago_cortesia

ORIGEN_MANUAL = "manual"
ORIGEN_PORCENTAJE_VIGENTE = "porcentaje_vigente"
ORIGEN_PROMO = "promo"
ORIGEN_CORTESIA = "cortesia"
ORIGEN_NINGUNO = "ninguno"
ORIGENES = (ORIGEN_MANUAL, ORIGEN_PORCENTAJE_VIGENTE, ORIGEN_PROMO,
            ORIGEN_CORTESIA, ORIGEN_NINGUNO)

# Mismo valor que `pagos_del_dia.CONCEPTO_PAGO_DIFERIDO` (el `Pago` del saldo de
# un plan cargado con "Paga despues", migracion 106).
CONCEPTO_PAGO_DIFERIDO = "pago_diferido"


def _entero(valor) -> int:
    """CLP entero; None/basura -> 0."""
    if valor is None or isinstance(valor, bool):
        return 0
    try:
        return int(valor)
    except (TypeError, ValueError):
        return 0


def _pct(lista: int, cobrado: int) -> float:
    """Porcentaje exacto (4 decimales) de lista -> cobrado; 0.0 si no aplica."""
    if lista <= 0 or cobrado < 0 or cobrado > lista:
        return 0.0
    from app.services import descuento_convenio

    try:
        return float(descuento_convenio.porcentaje_desde_precios(lista, cobrado))
    except descuento_convenio.DescuentoConvenioInvalido:
        return 0.0


def objeto_sin_cobro(precio_lista_clp=None) -> dict:
    """Objeto de un plan SIN pago registrado: origen `ninguno`, sin descuento."""
    return {
        "precio_lista_clp": _entero(precio_lista_clp),
        "descuento_clp": 0,
        "descuento_pct": 0.0,
        "cobrado_clp": 0,
        "origen": ORIGEN_NINGUNO,
        "sin_cobro": True,
    }


def es_pago_diferido(pago) -> bool:
    """True si el `Pago` es el saldo de un plan cargado con "Paga despues"."""
    if pago is None:
        return False
    concepto = str(getattr(pago, "concepto", "") or "").strip().lower()
    referencia = str(getattr(pago, "referencia_tipo", "") or "").strip().lower()
    return CONCEPTO_PAGO_DIFERIDO in (concepto, referencia)


def es_manual(pago) -> bool:
    """True si el `Pago` lo registro un admin (`origen`/`proveedor` manual_admin)."""
    if pago is None:
        return False
    origen = str(getattr(pago, "origen", None)
                 or getattr(pago, "proveedor", "") or "").strip().lower()
    return origen == "manual_admin"


def _es_cortesia(pago, detalle: dict) -> bool:
    """Cortesia: `Pago` de $0 con medio `cortesia` (regla unica de `shared.estados`)
    o la marca `es_cortesia` / `estado_detalle='cortesia_admin'` de la carga."""
    if es_pago_cortesia(getattr(pago, "monto_clp", None),
                        getattr(pago, "tipo_pago", None),
                        getattr(pago, "metodo_pago", None)):
        return True
    if detalle.get("es_cortesia") is True:
        return True
    return str(getattr(pago, "estado_detalle", "") or "").strip().lower() == "cortesia_admin"


def objeto_descuento(precio_lista_clp, pago=None, *, es_promo: bool = False,
                     es_diferido: bool = False) -> dict:
    """Objeto uniforme de descuento de un plan/membresia, armado desde su `Pago`.

    `precio_lista_clp` es el precio de lista del PLAN (el `Pago.precio_lista_clp`
    manda si lo trae). `es_promo` lo resuelve quien llama (beneficio F2 o credito
    de referido detras del pago: `pagos_promocionales`). `es_diferido` marca el
    `Pago` que cierra una deuda de "Paga despues" (su descuento, si lo hay, se
    fijo a mano al cargar el plan).
    """
    if pago is None:
        return objeto_sin_cobro(precio_lista_clp)
    # Un `Pago` de deuda diferida se reconoce por si mismo (no depende de que el
    # llamador se acuerde de pasar `es_diferido`).
    es_diferido = es_diferido or es_pago_diferido(pago)

    detalle = getattr(pago, "detalle_json", None)
    detalle = detalle if isinstance(detalle, dict) else {}
    cortesia = _es_cortesia(pago, detalle)

    monto_pago = max(0, _entero(getattr(pago, "monto_clp", 0)))
    lista_pago = _entero(getattr(pago, "precio_lista_clp", None))
    lista = lista_pago if lista_pago > 0 else _entero(precio_lista_clp)
    descuento_pago = getattr(pago, "descuento_clp", None)
    descuento_pago = None if descuento_pago is None else _entero(descuento_pago)

    if cortesia:
        descuento = lista
        cobrado = monto_pago
    elif lista_pago > 0 and descuento_pago is not None:
        descuento = min(descuento_pago, lista) if lista > 0 else descuento_pago
        # Cobrado del PLAN (sin matricula): lista - descuento del propio Pago.
        cobrado = max(0, lista - descuento)
    else:
        # El Pago no guarda discriminacion (deudas diferidas): lista del plan y
        # lo cobrado del Pago; si hay diferencia es el descuento de la carga.
        cobrado = monto_pago
        descuento = max(0, lista - cobrado)

    if descuento <= 0:
        descuento = 0
        origen = ORIGEN_NINGUNO
        pct = 0.0
    elif cortesia:
        origen = ORIGEN_CORTESIA
        pct = 100.0 if lista > 0 else 0.0
    elif es_manual(pago) or es_diferido:
        origen = ORIGEN_MANUAL
        pct = _pct(lista, cobrado)
    elif es_promo:
        origen = ORIGEN_PROMO
        pct = _pct(lista, cobrado)
    else:
        origen = ORIGEN_PORCENTAJE_VIGENTE
        pct = _pct(lista, cobrado)

    return {
        "precio_lista_clp": lista,
        "descuento_clp": descuento,
        "descuento_pct": pct,
        "cobrado_clp": cobrado,
        "origen": origen,
        "sin_cobro": False,
    }


def pagos_promocionales(db, tenant_id: int, pagos_por_suscripcion: dict) -> set:
    """Ids de suscripcion cuyo `Pago` trae un descuento de PROMOCION (F2 o referido).

    `pagos_por_suscripcion` es `{suscripcion_id: (Pago, nombre_admin)}` (lo que
    devuelve `historial_alumno_service.pagos_aprobados_por_suscripcion`) o
    `{suscripcion_id: Pago}`. Dos consultas por lote como maximo (sin N+1):
      * beneficio F2: la `SolicitudPlan` del pago tiene `beneficio_id`;
      * referido: hay un `CreditoReferido` consumido por esa suscripcion.
    """
    con_pago = {}
    for sus_id, valor in (pagos_por_suscripcion or {}).items():
        pago = valor[0] if isinstance(valor, (tuple, list)) else valor
        if pago is not None:
            con_pago[sus_id] = pago
    if not con_pago:
        return set()
    promo = set()
    pago_ids = [getattr(p, "id", None) for p in con_pago.values()]
    pago_ids = [i for i in pago_ids if i is not None]
    if pago_ids:
        from app.models.solicitud_plan import SolicitudPlan

        filas = (
            db.query(SolicitudPlan.pago_id, SolicitudPlan.beneficio_id)
            .filter(SolicitudPlan.tenant_id == tenant_id,
                    SolicitudPlan.pago_id.in_(pago_ids))
            .all()
        )
        con_beneficio = {pago_id for pago_id, beneficio_id in filas
                         if beneficio_id is not None}
        promo = {sus_id for sus_id, pago in con_pago.items()
                 if getattr(pago, "id", None) in con_beneficio}
    restantes = [sus_id for sus_id in con_pago if sus_id not in promo]
    if restantes:
        from app.models.referidos import CreditoReferido

        promo |= {
            fila[0] for fila in db.query(CreditoReferido.suscripcion_id).filter(
                CreditoReferido.tenant_id == tenant_id,
                CreditoReferido.suscripcion_id.in_(restantes),
            ).distinct().all()
        }
    return promo


def objetos_descuento(db, tenant_id: int, entradas) -> dict:
    """`{suscripcion_id: objeto}` para `entradas = [(suscripcion_id, precio_lista_clp, pago), ...]`.

    Resuelve en lote que pagos son de promocion y arma el objeto uniforme de
    cada suscripcion. Un `pago=None` da el objeto `sin_cobro`.
    """
    entradas = list(entradas or [])
    if not entradas:
        return {}
    pagos = {sus_id: (pago, None) for sus_id, _lista, pago in entradas}
    promo = pagos_promocionales(db, tenant_id, pagos)
    return {
        sus_id: objeto_descuento(
            lista, pago, es_promo=sus_id in promo,
            es_diferido=es_pago_diferido(pago),
        )
        for sus_id, lista, pago in entradas
    }


