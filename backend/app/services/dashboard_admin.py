"""Resumen mensual del Dashboard admin: cobros, ranking de planes y MRR.

Fuente de verdad de las tarjetas de NEGOCIO del mes:

* **Ingreso del mes** y **Ventas Bazar** leen `pagos` con `estado='aprobado'` del
  mes calendario de Chile. Es la MISMA tabla y el MISMO criterio que "Pagos del
  día" (`services/pagos_del_dia.py`), no la caja de
  `transacciones_financieras`: esa tabla se queda en $0 cuando el webhook no
  escribe la transacción y mezcla egresos, así que no sirve para "cuánto entró".
  Las CORTESIAS (Pago de $0 con medio `cortesia`, ver `shared.estados`) siguen
  en la lista `pagos`, pero NO suman a `cantidad` (ni por día): no son un cobro.
  El total en plata no cambia (ya suman $0).
* **Membresías del mes** son las membresías VENDIDAS del mes según la definición
  ÚNICA de `metricas_service.membresias_vendidas`: filas de
  `transacciones_financieras` con `tipo='ingreso'` y `categoria='membresia'` que
  pasan `sql_transaccion_real` (sin cuentas `es_prueba`), agrupadas por el plan
  que resuelve la referencia (suscripción o solicitud). NO se usa `pagos` ni se
  cuentan suscripciones por `fecha_inicio`. Las suscripciones comerciales sin
  transacción se informan aparte (`cargas_sin_cobro`) y NUNCA se suman.
* **MRR** son las membresías de pago vigentes HOY, agrupadas por plan. Una
  membresía deja de contar cuando vence su fecha O cuando se agotan sus
  créditos: se exige `estado='activo'`, fecha vigente en día chileno,
  `creditos_disponibles > 0` (o `NULL` si es ilimitada),
  `planes.precio_clp > 0` y se excluyen los planes de prueba. El MRR es
  MENSUALIZADO: los planes extendidos (`periodo_meses` 3/6/12) aportan su
  precio total dividido por los meses del periodo; los normales (NULL) aportan
  su precio completo. No hay comparación con meses anteriores porque no existe
  snapshot histórico de créditos. Se cuenta UN plan por alumno (el que vence
  más tarde) para no sumar dos veces a la misma persona.
* **Cuentas de prueba** (`usuarios.es_prueba = true`): sus cobros NO son negocio.
  Se excluyen del ingreso del mes, de "Ventas Bazar", de "Membresías del mes" y
  del ranking de planes; el MRR ya las excluía. Un pago SIN usuario se conserva
  (la plata entró aunque la fila del alumno ya no exista).
* **Planes de prueba en el MRR**: no son membresías de pago. No hay un flag
  dedicado en `planes` (`es_comercial` sigue en True para "Prueba"), así que se
  excluyen por NOMBRE (`prueba`/`test`/`trial`) en el MRR.
* **Alumnos activos** (`ids_alumnos_activos`) es la base compartida con
  `/kpis/churn`, Reportes y `/desglose/activos`: alumno rol `alumno`, usuario
  `estado='activo'`, `NOT es_prueba`, con una suscripción `activo` vigente HOY
  (día de Chile) de CUALQUIER plan EXCEPTO el "Pase de regreso" (nombre
  `NOMBRE_PLAN_PASE` de `beneficios_service`). Los planes especiales de
  migración (precio 0, `es_comercial=false`) SÍ cuentan. NO es
  `metricas_service.alumnos_vigentes` (esa exige `planes.es_comercial` y se usa
  solo para dinero/retención: "alumnos con plan comercial").
* **Ocupación por clase** (`ocupacion_mes_por_clase`) repite EXACTAMENTE los
  predicados de `metricas_service.ocupacion_promedio`, para que el panel y la
  tarjeta den el mismo porcentaje (asistentes marcados / cupo de las clases con
  asistencia marcada; sin umbral de cobertura).

Los cálculos puros (`dias_del_mes`, `agrupar_por_dia`, `_ranking_desde_ventas`,
`agrupar_mrr_por_plan`, `resumir_ingreso_mes`) no tocan la base: se prueban
aislados en `tests/test_dashboard_admin.py`.
"""
import calendar
from collections.abc import Sequence
from datetime import date, timedelta
from types import SimpleNamespace

from sqlalchemy import and_, func, literal_column, or_, text
from sqlalchemy.orm import Session, aliased

from app.core.estados import NOMBRE_PLAN_PASE, plan_no_es_pase, vigente_hoy
from app.models.pago import Pago
from app.models.pago_diferido import PagoDiferido
from app.models.plan import Plan
from app.models.solicitud_plan import SolicitudPlan
from app.models.suscripcion import Suscripcion
from app.models.usuario import Usuario
from app.services.clases_service import sql_clase_realizada
from shared.estados import (ESTADOS_SUSCRIPCION_NUNCA_VIGENTES,
                            ESTADOS_USUARIO_SIN_MRR)
# "Plan de prueba", "membresía comercial" y "membresías vendidas": UNA sola
# definición compartida con Reportes/Kpis (`metricas_service`). Antes cada
# módulo tenía su copia de la lista.
from app.services.metricas_service import (FRAGMENTOS_PLAN_PRUEBA,
                                           aporte_mensual_clp,
                                           cargas_sin_cobro,
                                           es_plan_de_prueba,
                                           membresias_vendidas,
                                           redondear_monto_clp,
                                           sql_mrr_confirmada)
from app.services.pagos_del_dia import (
    CONCEPTO_BAZAR,
    CONCEPTO_MEMBRESIA,
    CONCEPTOS_DEL_DIA,
    es_cortesia,
    origen_del_pago,
    productos_por_pedido,
    serializar_pago,
    suscripciones_por_pago,
    suscripciones_por_pago_diferido,
)
from app.utils.santiago import (
    fecha_chile,
    fin_del_dia_chile,
    hoy_santiago,
    inicio_del_dia_chile,
)

# Sólo la plata que EXISTE. `pendiente`/`en_proceso` todavía no es ingreso y
# `rechazado`/`cancelado`/`reembolsado` no lo son (o dejaron de serlo).
ESTADO_APROBADO = "aprobado"

# Tope defensivo: el panel es un resumen mensual. Un pico absurdo de filas no
# puede volver lenta la carga del Dashboard.
MAX_PAGOS_MES = 2000

# ── Planes que NO son membresías ────────────────────────────────────────────
# La lista y el predicado de "plan de prueba" viven en `metricas_service` (única
# fuente, compartida con Reportes): acá sólo se usa para el ranking y el MRR.
# `FRAGMENTOS_PLAN_PRUEBA` y `es_plan_de_prueba` se importan arriba y se
# reexportan para los consumidores que ya los usaban desde este módulo.


def _no_es_plan_prueba(columna):
    """Predicado SQL: el nombre del plan NO contiene una marca de prueba."""
    return and_(*[
        ~func.lower(columna).like(f"%{fragmento}%")
        for fragmento in FRAGMENTOS_PLAN_PRUEBA
    ])


# -- Cuentas de prueba en las cifras de NEGOCIO ------------------------------
# `usuarios.es_prueba=true` son cuentas demo/testers: sus cobros no son negocio.
# Los pagos SIN usuario (dato viejo/huerfano) SI se conservan: la plata entro.
def es_pago_de_negocio(es_prueba) -> bool:
    """Regla de negocio: el pago cuenta si el pagador no existe o no es de prueba."""
    return es_prueba is not True


def _pagador_no_es_prueba():
    """Predicado SQL de la regla: `Usuario` NULL se conserva; prueba se excluye."""
    return or_(Usuario.id.is_(None), Usuario.es_prueba.is_(False))


def rango_del_mes(anio: int | None = None, mes: int | None = None,
                  hoy: date | None = None) -> tuple[date, date, object, object]:
    """`(primer día, último día, inicio, fin)` del mes pedido, en Chile.

    Sin argumentos usa el MES EN CURSO de America/Santiago. Los bordes son
    instantes tz-aware de Chile (00:00:00 y 23:59:59): comparar contra los
    bordes UTC mandaría un cobro de las 21:30 al día/mes siguiente.
    """
    hoy = hoy or hoy_santiago()
    anio = int(anio or hoy.year)
    mes = int(mes or hoy.month)
    if not 1 <= mes <= 12:
        raise ValueError("mes fuera de rango")
    primer_dia = date(anio, mes, 1)
    ultimo_dia = date(anio, mes, calendar.monthrange(anio, mes)[1])
    return (primer_dia, ultimo_dia,
            inicio_del_dia_chile(primer_dia), fin_del_dia_chile(ultimo_dia))


def dias_del_mes(primer_dia: date, ultimo_dia: date,
                 hoy: date | None = None) -> list[date]:
    """Días que muestra el panel: el mes en curso hasta HOY; un mes cerrado, completo.

    Incluir los días sin cobros (con total 0) es a propósito: el panel muestra
    "cada día del mes con su total", y una lista que salta días hace pensar que
    faltan datos. Un mes futuro devuelve el mes completo en 0 (no hay datos).
    """
    hoy = hoy or hoy_santiago()
    es_mes_actual = (primer_dia.year, primer_dia.month) == (hoy.year, hoy.month)
    fin = min(ultimo_dia, hoy) if es_mes_actual else ultimo_dia
    if fin < primer_dia:
        return []
    return [primer_dia + timedelta(days=i)
            for i in range((fin - primer_dia).days + 1)]


def agrupar_por_dia(cobros: Sequence[dict], dias: Sequence[date]) -> list[dict]:
    """Totales por día chileno, con TODOS los días pedidos (0 si no hubo cobros).

    `cobros` es `[{"fecha": date, "monto_clp": int[, "es_cortesia": bool]}]` (la
    fecha ya convertida al día de Chile). Un cobro de un día que no está en `dias`
    se ignora: así el panel de un mes cerrado no se contamina con filas de otro
    período. `cantidad` cuenta COBROS: una cortesía suma $0 al total pero NO suma
    a la cantidad del día (`es_cortesia` = True).
    """
    totales = {
        dia.isoformat(): {"fecha": dia.isoformat(), "total_clp": 0, "cantidad": 0}
        for dia in dias
    }
    for cobro in cobros:
        clave = cobro.get("fecha")
        clave = clave.isoformat() if isinstance(clave, date) else str(clave or "")[:10]
        fila = totales.get(clave)
        if fila is None:
            continue
        fila["total_clp"] += int(cobro.get("monto_clp") or 0)
        if not cobro.get("es_cortesia"):
            fila["cantidad"] += 1
    return [totales[dia.isoformat()] for dia in dias]


def resumir_ingreso_mes(cobros: Sequence[dict], pagos: Sequence[dict],
                        dias: Sequence[date]) -> dict:
    """Arma el payload de Ingreso del mes (total, desglose y serie diaria).

    PURA: recibe los cobros ya normalizados y la lista serializada, y devuelve
    las cuentas. `total_clp` es la suma de los cobros APROBADOS del mes (todos
    los planes + Bazar); `total_membresia_clp` y `total_bazar_clp` lo separan sin
    cambiar el total. `cantidad` cuenta COBROS: las cortesías (`es_cortesia` en la
    fila serializada) siguen en `pagos` pero no suman a la cantidad.
    """
    total = sum(int(c.get("monto_clp") or 0) for c in cobros)
    membresia = sum(int(c.get("monto_clp") or 0) for c in cobros
                    if c.get("concepto") == CONCEPTO_MEMBRESIA)
    bazar = sum(int(c.get("monto_clp") or 0) for c in cobros
                if c.get("concepto") == CONCEPTO_BAZAR)
    return {
        "total_clp": total,
        "cantidad": sum(1 for p in pagos if not p.get("es_cortesia")),
        "total_membresia_clp": membresia,
        "total_bazar_clp": bazar,
        "dias": agrupar_por_dia(cobros, dias),
        "pagos": list(pagos),
    }


def _ranking_desde_ventas(ventas: dict) -> dict:
    """Formato de la tarjeta "Membresías del mes" a partir de `membresias_vendidas`.

    `ventas` es la salida de `metricas_service.membresias_vendidas` (n, monto,
    planes). Se conservan los nombres de campos del contrato (`total_altas`,
    `planes[].altas`, `planes[].total_clp`) para no romper Dashboard/Kpis; el
    detalle y la tarjeta salen de la MISMA función.
    """
    planes = [{
        "plan_id": p["plan_id"],
        "plan_nombre": p["plan_nombre"],
        "precio_clp": int(p.get("precio_clp") or 0),
        "altas": int(p["n"]),
        "total_clp": int(round(p["monto"])),
        "porcentaje": p["porcentaje"],
    } for p in ventas["planes"]]
    return {"total_altas": int(ventas["n"]), "planes": planes}


def _desempaquetar_fila_mrr(fila):
    """`(suscripcion, plan, confirmada)` desde filas de 2 o 3 columnas."""
    if len(fila) >= 3:
        return fila[0], fila[1], bool(fila[2])
    return fila[0], fila[1], True


def agrupar_mrr_por_plan(filas: Sequence) -> dict:
    """MRR CONFIRMADO MENSUALIZADO agrupado por plan.

    `filas` = `[(Suscripcion, Plan[, confirmada])]` ya filtradas por la consulta.
    Las filas sin flag (dobles de tests viejos) se tratan como confirmadas. Solo
    las confirmadas (con pago/transacción) suman al MRR principal; las cargas sin
    cobro se calculan aparte con `agrupar_mrr_estimado`.
    """
    por_plan = {}
    total_exacto = 0
    for fila in filas:
        suscripcion, plan, confirmada = _desempaquetar_fila_mrr(fila)
        if not confirmada:
            continue
        precio = int(getattr(plan, "precio_clp", 0) or 0)
        pagado = getattr(suscripcion, "precio_pagado_clp", None)
        precio_efectivo = (
            int(pagado) if pagado is not None else precio)
        if (precio_efectivo <= 0
                or getattr(plan, "es_comercial", True) is False
                or es_plan_de_prueba(getattr(plan, "nombre", None))):
            continue
        periodo = getattr(plan, "periodo_meses", None)
        aporte = aporte_mensual_clp(precio, periodo,
                                    precio_pagado_clp=precio_efectivo)
        fila = por_plan.setdefault(plan.id, {
            "plan_id": plan.id,
            "plan_nombre": getattr(plan, "nombre", None),
            "precio_clp": precio,
            "periodo_meses": int(periodo) if periodo else None,
            "alumnos": 0,
            "total_clp": aporte_mensual_clp(0),
        })
        fila["alumnos"] += 1
        fila["total_clp"] += aporte
        total_exacto += aporte
    planes = []
    for fila in por_plan.values():
        fila["total_clp"] = redondear_monto_clp(fila["total_clp"])
        planes.append(fila)
    planes.sort(key=lambda p: (-p["total_clp"], p["plan_nombre"] or ""))
    return {
        "alumnos": sum(p["alumnos"] for p in planes),
        "total_clp": redondear_monto_clp(total_exacto),
        "planes": planes,
    }


def agrupar_mrr_estimado(filas: Sequence) -> dict:
    """MRR ESTIMADO: cargas sin cobro valoradas a PRECIO DE LISTA (línea aparte).

    Nunca se suma al MRR confirmado. Usa la misma mensualización de planes
    extendidos (`periodo_meses`). Si el plan no tiene precio de lista > 0 no
    aporta.
    """
    por_plan = {}
    total_exacto = 0
    for fila in filas:
        _suscripcion, plan, confirmada = _desempaquetar_fila_mrr(fila)
        if confirmada:
            continue
        precio = int(getattr(plan, "precio_clp", 0) or 0)
        if (precio <= 0
                or getattr(plan, "es_comercial", True) is False
                or es_plan_de_prueba(getattr(plan, "nombre", None))):
            continue
        periodo = getattr(plan, "periodo_meses", None)
        aporte = aporte_mensual_clp(precio, periodo, precio_pagado_clp=precio)
        bucket = por_plan.setdefault(plan.id, {
            "plan_id": plan.id,
            "plan_nombre": getattr(plan, "nombre", None),
            "precio_clp": precio,
            "periodo_meses": int(periodo) if periodo else None,
            "alumnos": 0,
            "total_clp": aporte_mensual_clp(0),
        })
        bucket["alumnos"] += 1
        bucket["total_clp"] += aporte
        total_exacto += aporte
    planes = []
    for bucket in por_plan.values():
        bucket["total_clp"] = redondear_monto_clp(bucket["total_clp"])
        planes.append(bucket)
    planes.sort(key=lambda p: (-p["total_clp"], p["plan_nombre"] or ""))
    return {
        "alumnos": sum(p["alumnos"] for p in planes),
        "total_clp": redondear_monto_clp(total_exacto),
        "planes": planes,
    }


def _cargar_pagos_mes(db: Session, tenant_id: int, inicio, fin):
    """Pagos aprobados del rango, serializados + la lista mínima para agrupar.

    Reutiliza EXACTAMENTE los helpers de "Pagos del día" (`serializar_pago`,
    `suscripciones_por_pago`, `productos_por_pedido`): un cobro se pinta igual en
    el día y en el mes, sin dos definiciones del mismo dato.

    Excluye los cobros de cuentas `es_prueba=true` (demo/testers); un pago sin
    usuario asociado se conserva (la plata entró).
    """
    fecha_cobro = func.coalesce(Pago.pagado_en, Pago.created_at)
    plan_solicitud = aliased(Plan)
    plan_suscripcion = aliased(Plan)
    # Plan del saldo de un plan diferido (`pago_diferido`, migración 106).
    deuda_ref = aliased(PagoDiferido)
    plan_diferido = aliased(Plan)
    suscripcion_ref = aliased(Suscripcion)
    plan_nombre = func.coalesce(plan_solicitud.nombre, plan_suscripcion.nombre,
                                plan_diferido.nombre)
    filas = (
        db.query(Pago, SolicitudPlan, Usuario, plan_nombre.label("plan_nombre"))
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
        .filter(_pagador_no_es_prueba())
        .filter(Pago.tenant_id == tenant_id)
        .filter(Pago.concepto.in_(CONCEPTOS_DEL_DIA))
        .filter(Pago.estado == ESTADO_APROBADO)
        .filter(fecha_cobro >= inicio)
        .filter(fecha_cobro <= fin)
        .order_by(fecha_cobro.asc())
        .limit(MAX_PAGOS_MES)
        .all()
    )

    vigencias = suscripciones_por_pago(
        db, tenant_id, [pago.id for pago, *_ in filas])
    if filas:
        vigencias.update(suscripciones_por_pago_diferido(
            db, tenant_id, [pago.id for pago, *_ in filas]))
    pedidos_bazar = [
        getattr(pago, "referencia_id", None) for pago, *_ in filas
        if origen_del_pago(pago) == CONCEPTO_BAZAR
        and getattr(pago, "referencia_id", None)
    ]
    productos = productos_por_pedido(db, tenant_id, pedidos_bazar)

    pagos, cobros = [], []
    for pago, solicitud, alumno, plan_info in filas:
        referencia = getattr(pago, "referencia_id", None)
        if plan_info is None or isinstance(plan_info, str):
            plan_obj = SimpleNamespace(nombre=plan_info) if plan_info else None
        else:
            plan_obj = plan_info
        pagos.append(serializar_pago(
            pago, solicitud, alumno, plan_obj,
            vigencias.get(pago.id),
            origen_detalle=productos.get(referencia),
        ))
        instante = pago.pagado_en or pago.created_at
        cobros.append({
            "fecha": fecha_chile(instante),
            "monto_clp": int(pago.monto_clp or 0),
            "concepto": origen_del_pago(pago),
            # La cortesía (Pago de $0) suma $0 al total y NO a la cantidad.
            "es_cortesia": es_cortesia(pago),
        })
    return pagos, cobros


def resumen_ingreso_mes(db: Session, tenant_id: int,
                        anio: int | None = None,
                        mes: int | None = None) -> dict:
    """`GET /admin/ingreso-mes`: cobros aprobados del mes por día.

    Incluye TODOS los planes y las ventas del Bazar (las dos viven en `pagos`).
    `dias` trae cada día del mes con su total (0 incluido) y arriba va el total
    del mes, para que el panel no tenga que sumar en el cliente.
    """
    primer_dia, ultimo_dia, inicio, fin = rango_del_mes(anio, mes)
    pagos, cobros = _cargar_pagos_mes(db, tenant_id, inicio, fin)
    dias = dias_del_mes(primer_dia, ultimo_dia)
    resumen = resumir_ingreso_mes(cobros, pagos, dias)
    hoy = hoy_santiago()
    resumen.update({
        "anio": primer_dia.year,
        "mes": primer_dia.month,
        "desde": primer_dia.isoformat(),
        "hasta": ultimo_dia.isoformat(),
        "parcial": (primer_dia.year, primer_dia.month) == (hoy.year, hoy.month),
    })
    return resumen


def ranking_planes_mes(db: Session, tenant_id: int,
                       anio: int | None = None,
                       mes: int | None = None) -> dict:
    """`GET /admin/membresias-mes`: membresías VENDIDAS del mes, por plan.

    Única fuente: `metricas_service.membresias_vendidas` (filas de
    `transacciones_financieras` ingreso/membresía reales del mes calendario de
    Chile, sin cuentas `es_prueba`; plan resuelto por referencia). NO usa
    `pagos` ni suscripciones por `fecha_inicio`. `cargas_sin_cobro` viaja aparte
    (suscripciones comerciales del período sin transacción) y nunca se suma a
    `total_altas`.
    """
    primer_dia, ultimo_dia, _, _ = rango_del_mes(anio, mes)
    ventas = membresias_vendidas(db, tenant_id, primer_dia, ultimo_dia)
    resultado = _ranking_desde_ventas(ventas)
    resultado.update({
        "monto": ventas["monto"],
        "cargas_sin_cobro": cargas_sin_cobro(db, tenant_id, primer_dia, ultimo_dia),
        "anio": primer_dia.year,
        "mes": primer_dia.month,
        "desde": primer_dia.isoformat(),
        "hasta": ultimo_dia.isoformat(),
    })
    return resultado


def _filas_mrr(db: Session, tenant_id: int, hoy: date):
    """Suscripciones comerciales vigentes HOY con su flag de CONFIRMADA.

    La base es la MISMA de `metricas_service.mrr`: suscripción vigente por fecha
    (`sql_suscripcion_vigente`: estado no pendiente/rechazado), alumno real rol
    alumno no es_prueba, usuario no rechazado, plan comercial y no de prueba,
    créditos disponibles > 0 (o NULL). El flag `mrr_confirmada` usa EXACTAMENTE
    el mismo predicado SQL `metricas_service.sql_mrr_confirmada()` (incluye la
    transacción de `solicitud_plan` aprobada del mismo alumno y plan, con ventana
    temporal), así que `agrupar_mrr_estimado` es su complemento exacto y nunca
    se cuenta dos veces la misma suscripción. Si no está confirmada, es una carga
    sin cobro y va al MRR estimado (a precio de lista), nunca al principal.

    Un alumno puede tener varios planes vigentes: se devuelven TODOS.
    """
    # SQL compartido con metricas.mrr: una sola definición de "confirmada" para
    # tarjeta, /admin/mrr y desglose. El alias es la tabla real de este query.
    confirmada = literal_column(
        f"({sql_mrr_confirmada('suscripciones')})")  # nosec B608
    return (
        db.query(Suscripcion, Plan, confirmada.label("mrr_confirmada"))
        .join(Plan, and_(Plan.id == Suscripcion.plan_id,
                         Plan.tenant_id == Suscripcion.tenant_id))
        .join(Usuario, Usuario.id == Suscripcion.usuario_id)
        .filter(Suscripcion.tenant_id == tenant_id)
        .filter(Usuario.tenant_id == tenant_id)
        .filter(Usuario.rol == "alumno")
        .filter(Usuario.es_prueba.is_(False))
        .filter(~Usuario.estado.in_(ESTADOS_USUARIO_SIN_MRR))
        .filter(~Suscripcion.estado.in_(ESTADOS_SUSCRIPCION_NUNCA_VIGENTES))
        .filter(Plan.es_comercial.is_(True))
        .filter(_no_es_plan_prueba(Plan.nombre))
        .filter(vigente_hoy(Suscripcion.fecha_expiracion,
                            Suscripcion.fecha_inicio, hoy=hoy))
        .filter(or_(
            Suscripcion.creditos_disponibles.is_(None),
            Suscripcion.creditos_disponibles > 0,
        ))
        .order_by(
            Suscripcion.usuario_id.asc(),
            Suscripcion.fecha_expiracion.desc(),
            Suscripcion.id.desc(),
        )
        .all()
    )


def mrr_por_plan(db: Session, tenant_id: int,
                 fecha: date | None = None) -> dict:
    """`GET /admin/mrr`: MRR CONFIRMADO de HOY + MRR ESTIMADO como línea aparte.

    `total_clp`/`planes`/`actual` son el MRR principal (confirmado: suscripción
    con pago o transacción). `estimado` (y `mrr_estimado_clp`) son las cargas sin
    cobro a precio de lista; NUNCA se suman al principal. El corte es HOY (día
    de Chile).
    """
    hoy = hoy_santiago()
    if fecha is not None and fecha != hoy:
        raise ValueError("el MRR histórico requiere snapshot de créditos")
    fecha = fecha or hoy
    filas = _filas_mrr(db, tenant_id, hoy=fecha)
    resumen = agrupar_mrr_por_plan(filas)
    estimado = agrupar_mrr_estimado(filas)
    fecha_corte = fecha.isoformat()
    return {
        # Compatibilidad con la tarjeta/panel anterior (MRR principal).
        "fecha": fecha_corte,
        "fecha_corte": fecha_corte,
        "total_clp": resumen["total_clp"],
        "alumnos": resumen["alumnos"],
        "planes": resumen["planes"],
        "actual": {
            "total_clp": resumen["total_clp"],
            "alumnos": resumen["alumnos"],
            "fecha_corte": fecha_corte,
        },
        "confirmado": {
            "total_clp": resumen["total_clp"],
            "alumnos": resumen["alumnos"],
            "planes": resumen["planes"],
        },
        "estimado": {
            "total_clp": estimado["total_clp"],
            "mrr_estimado_clp": estimado["total_clp"],
            "alumnos": estimado["alumnos"],
            "planes": estimado["planes"],
        },
        "mrr_estimado_clp": estimado["total_clp"],
    }



# ── Alumnos ACTIVOS (la base del padrón y del riesgo) ───────────────────────
def _no_es_plan_del_pase(columna_nombre):
    """Predicado ORM: el plan NO es el "Pase de regreso" (`NOMBRE_PLAN_PASE`).

    Delega en la definición ÚNICA de `app.core.estados.plan_no_es_pase` (permite `NULL`,
    exclusión por NOMBRE exacto, los planes especiales de migración SÍ cuentan). Se mantiene
    el nombre local para los llamadores de este módulo.
    """
    return plan_no_es_pase(columna_nombre)


def ids_alumnos_activos(db: Session, tenant_id: int,
                        hoy: date | None = None) -> set[int]:
    """IDs de alumnos ACTIVOS hoy: FUENTE ÚNICA de "alumnos activos".

    "Activo" = alumno real (`rol='alumno'`, `es_prueba=false`), usuario en estado
    `activo` y al menos una suscripción `activo` cuya vigencia (día chileno)
    incluye hoy, de CUALQUIER plan EXCEPTO el "Pase de regreso"
    (`NOMBRE_PLAN_PASE`). Es la MISMA base para la tarjeta "Alumnos activos",
    Reportes, `/desglose/activos` y para contar "Alumnos en riesgo": el riesgo
    se intersecta con estos IDs, así que nunca puede superar a los activos.
    No es `metricas_service.alumnos_vigentes` (esa exige `planes.es_comercial`
    y es para dinero/retención: "alumnos con plan comercial").
    """
    hoy = hoy or hoy_santiago()
    tiene_plan = (
        db.query(Suscripcion.id)
        .outerjoin(Plan, and_(
            Plan.id == Suscripcion.plan_id,
            Plan.tenant_id == Suscripcion.tenant_id,
        ))
        .filter(
            Suscripcion.usuario_id == Usuario.id,
            Suscripcion.tenant_id == tenant_id,
            Suscripcion.estado == "activo",
            vigente_hoy(Suscripcion.fecha_expiracion,
                        Suscripcion.fecha_inicio, hoy=hoy),
            _no_es_plan_del_pase(Plan.nombre),
        )
        .exists()
    )
    filas = db.query(Usuario.id).filter(
        Usuario.tenant_id == tenant_id,
        Usuario.rol == "alumno",
        Usuario.estado == "activo",
        Usuario.es_prueba.is_(False),
        tiene_plan,
    ).all()
    return {int(uid) for (uid,) in filas}


def _filas_alumnos_activos(db: Session, tenant_id: int, hoy: date):
    """Filas (suscripción, alumno, plan) de los activos, ordenadas para deduplicar."""
    return (
        db.query(Suscripcion, Usuario, Plan)
        .join(Usuario, Usuario.id == Suscripcion.usuario_id)
        # outerjoin: un plan borrado no puede hacer desaparecer al alumno del
        # padrón activo (la suscripción sigue vigente).
        .outerjoin(Plan, and_(
            Plan.id == Suscripcion.plan_id,
            Plan.tenant_id == Suscripcion.tenant_id,
        ))
        .filter(
            Suscripcion.tenant_id == tenant_id,
            Usuario.tenant_id == tenant_id,
            Usuario.rol == "alumno",
            Usuario.estado == "activo",
            Usuario.es_prueba.is_(False),
            Suscripcion.estado == "activo",
            vigente_hoy(Suscripcion.fecha_expiracion,
                        Suscripcion.fecha_inicio, hoy=hoy),
            _no_es_plan_del_pase(Plan.nombre),
        )
        .order_by(
            Suscripcion.usuario_id.asc(),
            Suscripcion.fecha_expiracion.desc(),
            Suscripcion.id.desc(),
        )
        .all()
    )


def listar_alumnos_activos(db: Session, tenant_id: int,
                           limite: int = 10,
                           hoy: date | None = None) -> dict:
    """`GET /admin/alumnos-activos`: total y los últimos `limite` alumnos activos.

    Un alumno puede tener más de una suscripción vigente: se cuenta UNA vez (la
    que vence más tarde). El detalle completo sigue en
    `/admin/alumnos?estado=activo`.
    """
    hoy = hoy or hoy_santiago()
    vistos = set()
    alumnos = []
    for suscripcion, alumno, plan in _filas_alumnos_activos(db, tenant_id, hoy):
        if alumno.id in vistos:
            continue
        # Guard defensivo (la consulta ya excluye el pase): si una fila del
        # "Pase de regreso" llegara igual, no se cuenta como activo.
        if plan is not None and getattr(plan, "nombre", None) == NOMBRE_PLAN_PASE:
            continue
        vistos.add(alumno.id)
        alumnos.append({
            "id": alumno.id,
            "nombre": alumno.nombre,
            "correo": alumno.correo,
            "plan_id": plan.id if plan is not None else None,
            "plan_nombre": plan.nombre if plan is not None else None,
            "precio_clp": int(plan.precio_clp or 0) if plan is not None else 0,
            "fecha_expiracion": (suscripcion.fecha_expiracion.isoformat()
                                 if suscripcion.fecha_expiracion else None),
            "creditos_disponibles": suscripcion.creditos_disponibles,
            "_alta": (alumno.created_at.isoformat()
                      if getattr(alumno, "created_at", None) else ""),
        })
    # "Últimos" = altas más recientes. Se ordena después de deduplicar y el
    # campo de apoyo no se devuelve.
    alumnos.sort(key=lambda a: (a["_alta"], a["nombre"] or ""), reverse=True)
    for alumno in alumnos:
        alumno.pop("_alta", None)
    limite = max(1, int(limite or 10))
    return {"total": len(alumnos), "alumnos": alumnos[:limite]}



# ── Ocupación del mes POR CLASE (misma fórmula que la tarjeta) ───────────────
def ocupacion_mes_por_clase(db: Session, tenant_id: int,
                            anio: int | None = None,
                            mes: int | None = None) -> dict:
    """`GET /admin/ocupacion-mes`: asistentes marcados / cupo, por clase realizada.

    Usa EXACTAMENTE los mismos predicados que
    `metricas_service.ocupacion_promedio` (la fuente del número de la tarjeta):
    clases con `cupo_maximo` no nulo, `sql_clase_realizada("c")` y asistencias
    `reservas.asistio = true` de usuarios que NO son `es_prueba`. El total del
    panel (suma de asistentes / suma de cupos de las clases CON asistencia
    marcada) coincide con el porcentaje de la tarjeta. No hay umbral de cobertura:
    con UNA sola clase marcada ya se publica el porcentaje.

    Las clases sin tope (Musculación / Open Box) no tienen denominador: se
    informan como conteo (`clases_sin_cupo`) y quedan fuera del porcentaje.
    Cada clase se lee sola: 20 cupos con 20 asistentes = 100 %. `cuenta` marca
    si la clase entra en el total (tiene asistencia marcada). La lista `clases`
    incluye TODAS las clases realizadas con cupo, de la más reciente a la más
    antigua; la UI muestra solo las marcadas. `total_pct` es None ("Sin datos")
    SOLO si ninguna clase tiene asistencia marcada.
    """
    primer_dia, ultimo_dia, _, _ = rango_del_mes(anio, mes)

    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    filas = db.execute(text(f"""
        SELECT c.id, c.fecha, c.hora_inicio,
               d.nombre AS disciplina, uc.nombre AS coach,
               c.cupo_maximo,
               COUNT(r.id) FILTER (
                   WHERE r.asistio IS TRUE AND NOT ua.es_prueba
               ) AS asistentes
        FROM clases c
        LEFT JOIN disciplinas d
               ON d.id = c.disciplina_id
        LEFT JOIN usuarios uc
               ON uc.id = c.coach_id
        LEFT JOIN reservas r
               ON r.clase_id = c.id
              AND r.tenant_id = c.tenant_id
        LEFT JOIN usuarios ua
               ON ua.id = r.alumno_id
              AND ua.tenant_id = c.tenant_id
        WHERE c.tenant_id = :tid
          AND c.fecha >= :ini
          AND c.fecha <= :fin
          AND c.cupo_maximo IS NOT NULL
          AND {sql_clase_realizada("c")}
        GROUP BY c.id, c.fecha, c.hora_inicio, d.nombre, uc.nombre, c.cupo_maximo
        ORDER BY c.fecha DESC, c.hora_inicio DESC
    """), {"tid": tenant_id, "ini": primer_dia, "fin": ultimo_dia}).fetchall()  # nosec B608

    clases = []
    for fila in filas:
        asistentes_clase = int(fila.asistentes or 0)
        cupo_clase = int(fila.cupo_maximo or 0)
        tiene_asistencia = asistentes_clase > 0
        clases.append({
            "id": fila.id,
            "fecha": fila.fecha.isoformat() if fila.fecha else None,
            "hora_inicio": (fila.hora_inicio.strftime("%H:%M")
                            if fila.hora_inicio else None),
            "disciplina": fila.disciplina or "Clase",
            "coach": fila.coach,
            "cupo": cupo_clase,
            "asistentes": asistentes_clase,
            # `cuenta` = la clase tiene asistencia marcada y entra en el total.
            "cuenta": tiene_asistencia,
            # Per-class: una clase sin asistencia confirmada es "Sin datos".
            "pct": (round(asistentes_clase / cupo_clase * 100, 2)
                    if (cupo_clase > 0 and tiene_asistencia) else None),
        })

    # Más reciente primero (independiente del ORDER BY de la consulta).
    clases.sort(key=lambda c: (c["fecha"] or "", c["hora_inicio"] or ""),
                reverse=True)
    marcadas = [clase for clase in clases if clase["cuenta"]]
    asistentes = sum(clase["asistentes"] for clase in marcadas)
    cupo = sum(clase["cupo"] for clase in marcadas)
    clases_realizadas = len(clases)
    clases_con_asistencia = len(marcadas)
    total_pct = (
        round(asistentes / cupo * 100, 2)
        if (cupo > 0 and asistentes > 0) else None
    )

    # Clases realizadas SIN tope: no entran al %, pero el panel las informa.
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    sin_cupo = db.execute(text(f"""
        SELECT COUNT(*)
        FROM clases c
        WHERE c.tenant_id = :tid
          AND c.fecha >= :ini
          AND c.fecha <= :fin
          AND c.cupo_maximo IS NULL
          AND {sql_clase_realizada("c")}
    """), {"tid": tenant_id, "ini": primer_dia, "fin": ultimo_dia}).scalar() or 0  # nosec B608

    return {
        "anio": primer_dia.year,
        "mes": primer_dia.month,
        "desde": primer_dia.isoformat(),
        "hasta": ultimo_dia.isoformat(),
        "total_pct": total_pct,
        "clases_realizadas": clases_realizadas,
        "clases_con_asistencia": clases_con_asistencia,
        "asistentes": asistentes,
        "cupo": cupo,
        "clases_sin_cupo": int(sin_cupo),
        "clases": clases,
    }

