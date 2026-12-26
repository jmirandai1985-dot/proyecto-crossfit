"""Metricas COMPARTIDAS entre Reportes (GET /api/v1/reportes/) y el BI
(POST /api/v1/kpis/populate/*, GET /api/v1/kpis/*).

Antes MRR, ingresos del mes, ocupacion promedio y retencion/churn se calculaban
DOS veces (en vivo en reportes.py y en kpis_populate.py) con SQL escrito por
separado, que podia divergir. Aca vive UNA definicion por metrica y las dos
pantallas la importan.

Lo que NO unifica (a proposito): el PERIODO. Reportes es vista en vivo (MRR
hasta hoy, ingresos y ocupacion del mes en curso); kpis_populate calcula un mes
cerrado (o un dia) y lo persiste en monthly_kpis / daily_kpis como foto
historica. La formula es la misma; el periodo es distinto y legitimo.
"""
import calendar
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from sqlalchemy import text
from sqlalchemy.orm import Session

from shared.estados import (ESTADOS_USUARIO_SIN_MRR, lista_sql,
                            lista_sql_pago_bazar, sql_fecha_en_chile,
                            sql_plan_comercial, sql_suscripcion_vigente)
from app.services.clases_service import sql_clase_realizada
from app.utils.santiago import hoy_santiago

# Umbral minimo de base para publicar retencion/churn. Mismo criterio que
# /kpis/cohortes (null cuando el horizonte no maduro): con una base muy chica el
# porcentaje no representa al box (el caso reportado: 1 alumno vigente hace 30
# dias contra 76 hoy daba 7600 por ciento). Bajo el umbral se devuelve None y la
# UI muestra que no hay dato.
MIN_BASE_RETENCION = 5


def sql_usuario_real(alias: str = "u") -> str:
    """Predicado SQL: el usuario NO es una cuenta de prueba/demostración.

    Las cuentas de prueba/demo (administradores, testers, datos de demostración)
    llevan `usuarios.es_prueba = true` y se excluyen de TODAS las métricas de
    KPIs. Para consultas ORM el equivalente es `Usuario.es_prueba.is_(False)`.

    `alias` es una constante del código (p. ej. "u", "usuarios"), nunca texto de
    un request: se interpola en el SQL como el resto de los predicados
    compartidos de `shared/estados.py`.
    """
    return f"NOT {alias}.es_prueba"


def sql_transaccion_real(alias_tx: str = "t") -> str:
    """Predicado SQL: deja pasar una transacción si su usuario NO es `es_prueba`.

    `transacciones_financieras` no tiene `usuario_id`; el usuario se resuelve por
    la referencia:
      * `referencia_tipo='suscripcion'` → `suscripciones.usuario_id`
      * `referencia_tipo='solicitud_plan'` → `solicitudes_planes.alumno_id`
      * `referencia_tipo='pedido'` → `pedidos.alumno_id` (Bazar)

    Regla de los casos ambiguos: una transacción SIN referencia, con
    `referencia_id` NULL, con un `referencia_tipo` desconocido o cuya fila
    destino no existe, **se cuenta** (no se puede probar que sea de una cuenta
    de prueba). Sólo se excluye cuando el destino existe y su usuario tiene
    `es_prueba = true`. Se usa `NOT EXISTS` para no duplicar filas.

    `alias_tx` es una constante del código (p. ej. "t",
    "transacciones_financieras"), nunca texto de un request.
    """
    t = alias_tx
    return (
        f"({t}.referencia_tipo IS NULL"
        f" OR {t}.referencia_id IS NULL"
        f" OR {t}.referencia_tipo NOT IN "
        f"('suscripcion', 'solicitud_plan', 'pedido')"
        f" OR ({t}.referencia_tipo = 'suscripcion' AND NOT EXISTS ("
        f"   SELECT 1 FROM suscripciones s"
        f"   JOIN usuarios u ON u.id = s.usuario_id"
        f"   WHERE s.id = {t}.referencia_id"
        f"     AND s.tenant_id = {t}.tenant_id"
        f"     AND u.tenant_id = s.tenant_id"
        f"     AND u.es_prueba = true))"
        f" OR ({t}.referencia_tipo = 'solicitud_plan' AND NOT EXISTS ("
        f"   SELECT 1 FROM solicitudes_planes sp"
        f"   JOIN usuarios u ON u.id = sp.alumno_id"
        f"   WHERE sp.id = {t}.referencia_id"
        f"     AND sp.tenant_id = {t}.tenant_id"
        f"     AND u.tenant_id = sp.tenant_id"
        f"     AND u.es_prueba = true))"
        f" OR ({t}.referencia_tipo = 'pedido' AND NOT EXISTS ("
        f"   SELECT 1 FROM pedidos p"
        f"   JOIN usuarios u ON u.id = p.alumno_id"
        f"   WHERE p.id = {t}.referencia_id"
        f"     AND p.tenant_id = {t}.tenant_id"
        f"     AND u.tenant_id = p.tenant_id"
        f"     AND u.es_prueba = true))"
        f")"  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros
    )


# ── Membresía PAGADA de un alumno real (definición única) ────────────────────
# Un plan de prueba (gratis o con precio simbólico, p. ej. $1.500) NO es una
# membresía: no es una venta recurrente. No hay un flag dedicado en `planes`
# (`es_comercial` sigue en True para "Prueba"), así que la marca disponible es el
# NOMBRE. Misma lista que usa el Dashboard (`dashboard_admin`, que la importa de
# acá): el ranking de "Membresías del mes" y Reportes no pueden divergir.
FRAGMENTOS_PLAN_PRUEBA = ("prueba", "test", "trial")


def es_plan_de_prueba(nombre) -> bool:
    """¿El nombre del plan corresponde a una clase de prueba (no a una membresía)?"""
    texto = str(nombre or "").strip().lower()
    return any(fragmento in texto for fragmento in FRAGMENTOS_PLAN_PRUEBA)


def sql_plan_no_prueba(alias_plan: str = "p") -> str:
    """Predicado SQL: el nombre del plan NO contiene una marca de prueba.

    `alias_plan` es una constante del código (p. ej. "p", "p2"), nunca texto de
    un request.
    """
    return " AND ".join(
        f"LOWER({alias_plan}.nombre) NOT LIKE '%{fragmento}%'"
        for fragmento in FRAGMENTOS_PLAN_PRUEBA
    )


def es_membresia_comercial(precio_clp, es_prueba, rol, plan_nombre) -> bool:
    """Regla LEGIBLE de "membresía pagada de un alumno real" (el espejo Python
    de `sql_membresia_comercial`).

    Queda fuera: un plan sin precio (clase de prueba gratis), una cuenta
    `es_prueba`, un rol que no sea `alumno` y un plan de prueba por nombre.
    """
    try:
        precio = int(precio_clp or 0)
    except (TypeError, ValueError):
        precio = 0
    rol_normalizado = getattr(rol, "value", rol)
    return (precio > 0
            and es_prueba is not True
            and rol_normalizado == "alumno"
            and not es_plan_de_prueba(plan_nombre))


def sql_membresia_comercial(alias_usuario: str = "u",
                            alias_plan: str = "p") -> str:
    """Predicado SQL de "la suscripción es una MEMBRESÍA PAGADA de un alumno real".

    Se combina con el filtro de fechas (mes de Chile) y con `tenant_id` en cada
    tabla que haga el llamador. Es el espejo de `es_membresia_comercial`.

    ⚠️ Los alias se interpolan en el SQL: son constantes del código, nunca texto
    de un request.
    """
    return (
        f"{alias_usuario}.rol = 'alumno'"
        f" AND {sql_usuario_real(alias_usuario)}"
        f" AND {alias_plan}.precio_clp IS NOT NULL"
        f" AND {alias_plan}.precio_clp > 0"
        f" AND {sql_plan_no_prueba(alias_plan)}"
    )  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros


def _vigente_sql(param_fecha):
    """Predicado SQL (alias u = usuarios): alumno con PLAN COMERCIAL vigente en la
    fecha del parametro indicado (:desde, :hasta, ...).

    Es la definicion de "alumno con plan comercial vigente" (la usan
    `alumnos_vigentes`, la retencion y las metricas de dinero): NO es "alumno
    activo". "Alumno activo" (tarjeta Alumnos activos) vive en
    `dashboard_admin.ids_alumnos_activos` y usa otra regla (cualquier plan
    excepto el "Pase de regreso"; ver Parte 1 de la auditoria de cifras).

    La vigencia en una fecha la decide `sql_suscripcion_vigente()` (la MISMA que
    usa el SQL del mantenimiento), no el estado de hoy: filtrar por
    `estado = 'activo'` hacia que una suscripcion vencida hoy desapareciera
    tambien de las fechas PASADAS en las que si estuvo vigente, asi que la
    retencion/churn historica se movia sola (fix 2026-09-27).

    Y el plan tiene que ser COMERCIAL (`sql_plan_comercial()`): el "Pase de
    regreso" da acceso pero no es un cliente, asi que no entra a la cohorte ni
    puede contar como retenido.
    """
    return (
        " u.tenant_id = :tid"
        " AND u.rol = 'alumno'"
        " AND u.estado = 'activo'"
        " AND " + sql_usuario_real("u") +  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros
        " AND EXISTS ("
        "   SELECT 1 FROM suscripciones s"
        "   JOIN planes p ON p.id = s.plan_id"
        "   WHERE s.usuario_id = u.id"
        "     AND s.tenant_id = :tid"
        "     AND " + sql_suscripcion_vigente("s", param_fecha) +
        "     AND " + sql_plan_comercial("p") +
        " )"
    )


def aporte_mensual_clp(precio_clp, periodo_meses=None,
                       precio_pagado_clp=None) -> Decimal:
    """Aporte MENSUAL al MRR de una suscripcion: precio / periodo.

    El precio es el REALMENTE COBRADO (`precio_pagado_clp`) si existe; si es
    NULL usa el precio de lista del plan (`precio_clp`). Una cortesia
    (`precio_pagado_clp=0`) aporta 0.

    Los planes extendidos (trimestral/semestral/anual) guardan en `precio_clp` el
    precio TOTAL del periodo y el numero de meses en `periodo_meses` (3/6/12). Los
    planes normales tienen `periodo_meses = NULL` (o 1) y aportan su precio
    completo. Se usa aritmetica Decimal (nunca division entera) y se redondea AL
    FINAL del total, no plan por plan: asi la suma de aportes no pierde centavos.
    """
    valor = precio_pagado_clp if precio_pagado_clp is not None else precio_clp
    try:
        precio = Decimal(str(valor if valor is not None else 0))
    except (InvalidOperation, ValueError):
        precio = Decimal(0)
    try:
        meses = int(periodo_meses) if periodo_meses else 1
    except (TypeError, ValueError):
        meses = 1
    if meses < 1:
        meses = 1
    return precio / Decimal(meses)


def redondear_monto_clp(valor) -> float:
    """Monto CLP a 2 decimales con HALF_UP (mismo criterio que SQL ROUND numeric)."""
    try:
        numero = valor if isinstance(valor, Decimal) else Decimal(str(valor or 0))
    except (InvalidOperation, ValueError):
        numero = Decimal(0)
    return float(numero.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


# Ventana de coincidencia para transacciones que referencian una SOLICITUD de
# plan (no la suscripción): la solicitud no tiene `suscripcion_id`, así que se
# enlaza por tenant + alumno + plan. La transacción puede ser del mismo día de
# la activación o de unos días antes (compra en cola); un pago viejo no debe
# confirmar una suscripción nueva distinta.
MRR_SOLICITUD_DIAS_ANTES = 30
MRR_SOLICITUD_DIAS_DESPUES = 1


def sql_mrr_confirmada(alias_s: str = "s") -> str:
    """Predicado SQL: la suscripción tiene pago o transacción de membresía asociada.

    MRR CONFIRMADO (decisión 3 de la auditoría de cifras): una suscripción cuenta
    como confirmada si tiene:
      * `pago_id` o un `pago` aprobado que la referencia;
      * una `transaccion_financiera` real de ingreso/membresía con
        `referencia_tipo='suscripcion'` y `referencia_id = s.id`;
      * una `transaccion_financiera` real de ingreso/membresía con
        `referencia_tipo='solicitud_plan'` cuya `solicitudes_planes` coincida
        con la suscripción en `tenant_id`, `alumno_id = s.usuario_id` y
        `plan_id = s.plan_id`, esté aprobada (`approved`/`aprobado`) y cuya
        fecha esté cerca del inicio de la suscripción (`MRR_SOLICITUD_DIAS_ANTES`
        días antes a `MRR_SOLICITUD_DIAS_DESPUES` día después; fechas de Chile).

    Las que no cumplen son cargas sin cobro y van al MRR ESTIMADO (a precio de
    lista), que usa exactamente `NOT sql_mrr_confirmada(...)`.
    """
    s = alias_s
    return (
        f"({s}.pago_id IS NOT NULL"
        f" OR EXISTS ("
        f"   SELECT 1 FROM pagos pg"
        f"   WHERE pg.tenant_id = {s}.tenant_id"
        f"     AND pg.referencia_tipo = 'suscripcion'"
        f"     AND pg.referencia_id = {s}.id"
        f"     AND pg.estado = 'aprobado'"
        f" )"
        f" OR EXISTS ("
        f"   SELECT 1 FROM transacciones_financieras tx"
        f"   WHERE tx.tenant_id = {s}.tenant_id"
        f"     AND tx.referencia_tipo = 'suscripcion'"
        f"     AND tx.referencia_id = {s}.id"
        f"     AND tx.tipo = 'ingreso'"
        f"     AND tx.categoria = 'membresia'"
        f"     AND {sql_transaccion_real('tx')}"
        f" )"
        f" OR EXISTS ("
        f"   SELECT 1 FROM transacciones_financieras tx"
        f"   JOIN solicitudes_planes sp"
        f"     ON sp.id = tx.referencia_id"
        f"    AND sp.tenant_id = tx.tenant_id"
        f"   WHERE tx.tenant_id = {s}.tenant_id"
        f"     AND tx.referencia_tipo = 'solicitud_plan'"
        f"     AND tx.tipo = 'ingreso'"
        f"     AND tx.categoria = 'membresia'"
        f"     AND sp.alumno_id = {s}.usuario_id"
        f"     AND sp.plan_id = {s}.plan_id"
        f"     AND sp.estado IN ('approved', 'aprobado')"
        f"     AND tx.fecha >= (({s}.fecha_inicio AT TIME ZONE 'America/Santiago')::date"
        f" - {MRR_SOLICITUD_DIAS_ANTES})"
        f"     AND tx.fecha <= (({s}.fecha_inicio AT TIME ZONE 'America/Santiago')::date"
        f" + {MRR_SOLICITUD_DIAS_DESPUES})"
        f"     AND {sql_transaccion_real('tx')}"
        f" ))"
    )  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros


def _sql_mrr_base(alias_s: str, alias_p: str, alias_u: str) -> str:
    """Filtros comunes de MRR confirmado y estimado (una sola base)."""
    return (
        f" {alias_u}.rol = 'alumno'"
        f" AND {sql_usuario_real(alias_u)}"
        f" AND {alias_u}.estado NOT IN ({lista_sql(ESTADOS_USUARIO_SIN_MRR)})"
        f" AND {sql_suscripcion_vigente(alias_s, ':hasta')}"
        f" AND {sql_plan_comercial(alias_p)}"
        f" AND {sql_plan_no_prueba(alias_p)}"
        f" AND ({alias_s}.creditos_disponibles IS NULL"
        f" OR {alias_s}.creditos_disponibles > 0)"
    )  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros


def mrr(db: Session, tenant_id: int, hasta: date) -> float:
    """MRR CONFIRMADO MENSUALIZADO de las suscripciones vigentes EN `hasta`.

    Decisión 3 de la auditoría de cifras: solo cuentan las suscripciones
    comerciales vigentes que tienen pago o transacción asociada
    (`sql_mrr_confirmada`). Las cargas sin cobro NO se suman acá: se informan
    aparte en `mrr_estimado()` a precio de lista y nunca se suman al principal.
    El corte es el día `hasta` (hoy en Chile para las tarjetas; el último día del
    mes para snapshots históricos).

    El resto de la definición sigue igual: MRR MENSUALIZADO de las suscripciones
    vigentes EN LA FECHA `hasta`.

    El precio de cada suscripcion es el REALMENTE COBRADO (`precio_pagado_clp`)
    o, si es NULL, el precio de lista del plan (`planes.precio_clp`). Una
    cortesia (`precio_pagado_clp=0`) no aporta. Los planes extendidos dividen
    su precio total entre `periodo_meses`. Se comparan FECHAS (::date) porque las
    columnas son timestamptz: asi una suscripcion que empieza o vence el mismo
    dia cuenta como vigente ese dia. Se exige fecha_inicio <= hasta para no
    contar suscripciones futuras.

    El estado NO es "activo" (fix 2026-09-27): la metrica es de una FECHA, asi
    que una suscripcion vencida hoy tiene que seguir sumando para los meses en
    los que estaba vigente (antes `mrr` a fin del mes anterior se recalculaba y
    la variacion de MRR cambiaba sin que hubiera pasado nada en el negocio). El
    estado solo descarta lo que NUNCA estuvo vigente (`pendiente`/`rechazado`,
    `ESTADOS_SUSCRIPCION_NUNCA_VIGENTES` en shared/estados.py).

    Solo cuentan suscripciones de ALUMNOS REALES (2026-11-22): se une `usuarios`
    y se excluyen `u.rol != 'alumno'`, `u.es_prueba = true` (administradores,
    testers, cuentas de prueba y datos de demostración) y los estados de
    `ESTADOS_USUARIO_SIN_MRR` (`rechazado`). Un alta rechazada puede tener una
    suscripción date-vigente; no es un cliente y no debe inflar el MRR.

    Tampoco suman los planes de PRUEBA por nombre (`sql_plan_no_prueba`: la lista
    `FRAGMENTOS_PLAN_PRUEBA` de `prueba`/`test`/`trial`). `planes.es_comercial` no
    alcanza: el plan "Prueba" del autoservicio sigue con `es_comercial = true` a
    propósito, así que un plan de prueba con precio simbólico sumaba como ingreso
    recurrente. Es la MISMA exclusión que ya hacía el ranking del Dashboard
    (`dashboard_admin._no_es_plan_prueba`) y que `/kpis/desglose/mrr` aplica para
    que la tarjeta y su detalle cuadren.

    MENSUALIZACION (planes extendidos): `planes.precio_clp` es el precio TOTAL del
    periodo cuando `planes.periodo_meses` = 3/6/12; un plan trimestral de 150.000
    aporta 50.000 al MRR. Se divide con aritmetica NUMERICA (`::numeric`, nunca
    division entera) por `COALESCE(periodo_meses, 1)` (los planes normales con
    NULL quedan identicos a como estaban) y se redondea al final del SUM.

    HISTORICO: este cambio aplica SOLO a lo que se calcule de ahora en adelante.
    Las filas ya guardadas en `monthly_kpis` / `daily_kpis` NO se recalculan ni se
    reescriben: son snapshots del cierre tomados con la definicion vigente en ese
    momento; reescribirlas cambiaria la historia (variacion de MRR, reportes,
    series del BI) sin que haya pasado nada en el negocio ese mes.
    """
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    valor = db.execute(text(f"""
        SELECT ROUND(COALESCE(SUM(CASE
            WHEN {sql_mrr_confirmada("s")}
             AND COALESCE(s.precio_pagado_clp, p.precio_clp) > 0
            THEN COALESCE(s.precio_pagado_clp, p.precio_clp)::numeric
                 / COALESCE(p.periodo_meses, 1)
            ELSE 0 END), 0), 2)
        FROM suscripciones s
        JOIN planes p ON s.plan_id = p.id AND p.tenant_id = s.tenant_id
        JOIN usuarios u ON u.id = s.usuario_id AND u.tenant_id = s.tenant_id
        WHERE s.tenant_id = :tid
          AND {_sql_mrr_base("s", "p", "u")}
    """), {"tid": tenant_id, "hasta": hasta}).scalar() or 0  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros
    return float(valor)


def mrr_estimado(db: Session, tenant_id: int, hasta: date) -> float:
    """MRR ESTIMADO de las cargas sin cobro vigentes en `hasta`, a precio de lista.

    Son las suscripciones comerciales vigentes que NO tienen pago ni transacción
    asociada (`NOT sql_mrr_confirmada`). Se informa como línea APARTE debajo del
    MRR principal y NUNCA se suma a él. El equivalente mensual por plan
    (`periodo_meses`) se calcula igual que en el MRR confirmado.
    """
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    valor = db.execute(text(f"""
        SELECT ROUND(COALESCE(SUM(CASE
            WHEN NOT {sql_mrr_confirmada("s")} AND p.precio_clp > 0
            THEN p.precio_clp::numeric / COALESCE(p.periodo_meses, 1)
            ELSE 0 END), 0), 2)
        FROM suscripciones s
        JOIN planes p ON s.plan_id = p.id AND p.tenant_id = s.tenant_id
        JOIN usuarios u ON u.id = s.usuario_id AND u.tenant_id = s.tenant_id
        WHERE s.tenant_id = :tid
          AND {_sql_mrr_base("s", "p", "u")}
    """), {"tid": tenant_id, "hasta": hasta}).scalar() or 0  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros
    return float(valor)


def mrr_desglose(db: Session, tenant_id: int, hasta: date) -> dict:
    """`{confirmado, estimado}` de MRR en una fecha (principal + línea aparte)."""
    return {
        "confirmado": mrr(db, tenant_id, hasta),
        "estimado": mrr_estimado(db, tenant_id, hasta),
    }


def ingresos_netos(db: Session, tenant_id: int, inicio: date, fin: date) -> float:
    """Ingresos menos egresos de transacciones_financieras en el rango.

    NETA a proposito: es el numero que Reportes muestra como Ingreso Neto
    Mensual, la columna ingresos_total de monthly_kpis y la base del ARPU (que a
    su vez alimenta el LTV del BI).
    """
    params = {"tid": tenant_id, "ini": inicio, "fin": fin}
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    ing = db.execute(text(f"""
        SELECT COALESCE(SUM(monto), 0) FROM transacciones_financieras
        WHERE tenant_id = :tid AND tipo = 'ingreso'
          AND fecha >= :ini AND fecha <= :fin
          AND {sql_transaccion_real("transacciones_financieras")}
    """), params).scalar() or 0  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    egr = db.execute(text(f"""
        SELECT COALESCE(SUM(monto), 0) FROM transacciones_financieras
        WHERE tenant_id = :tid AND tipo = 'egreso'
          AND fecha >= :ini AND fecha <= :fin
          AND {sql_transaccion_real("transacciones_financieras")}
    """), params).scalar() or 0  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros
    return float(ing) - float(egr)


def ingresos_brutos(db: Session, tenant_id: int, inicio: date, fin: date) -> float:
    """Ingresos de MEMBRESÍA y MATRÍCULA (sin restar egresos) en el rango.

    Es la base del "Ingresos del día (bruto)" del KPI diario: el populate suma
    `_sum_ingresos(membresia) + _sum_ingresos(matricula) + ventas_bazar(día)`. Acá
    se unen las dos categorías de transacciones en una sola consulta con el MISMO
    predicado `sql_transaccion_real` (excluye cuentas `es_prueba`); el Bazar se
    suma aparte con `ventas_bazar` porque no vive en `transacciones_financieras`.

    No descuenta egresos a propósito (es BRUTO). Para el neto del mes está
    `ingresos_netos`.
    """
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    valor = db.execute(text(f"""
        SELECT COALESCE(SUM(monto), 0) FROM transacciones_financieras
        WHERE tenant_id = :tid AND tipo = 'ingreso'
          AND categoria IN ('membresia', 'matricula')
          AND fecha >= :ini AND fecha <= :fin
          AND {sql_transaccion_real("transacciones_financieras")}
    """), {"tid": tenant_id, "ini": inicio, "fin": fin}).scalar() or 0  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros
    return float(valor)


def ingresos_categoria(db: Session, tenant_id: int, inicio: date, fin: date,
                       categoria: str) -> float:
    """Ingresos (suma) de `transacciones_financieras` de UNA categoría en el rango.

    Misma fuente oficial que `ingresos_brutos`/`ingresos_netos`: excluye cuentas
    `es_prueba` con `sql_transaccion_real`. Base del desglose/tarjeta "Ingresos por
    membresía" (categoria='membresia'); el total de la tarjeta es esta función y el
    desglose lista las MISMAS filas (cuadre §11.4)."""
    valor = db.execute(text(f"""
        SELECT COALESCE(SUM(monto), 0) FROM transacciones_financieras
        WHERE tenant_id = :tid AND tipo = 'ingreso' AND categoria = :cat
          AND fecha >= :ini AND fecha <= :fin
          AND {sql_transaccion_real("transacciones_financieras")}
    """), {"tid": tenant_id, "cat": categoria, "ini": inicio,
          "fin": fin}).scalar() or 0  # nosec B608  # SQL fijo: solo helpers/constantes
    return float(valor)



# ── Membresías VENDIDAS: UNA sola fuente (`transacciones_financieras`) ───────
# Decisión de la Parte 1 de la auditoría de cifras: una membresía vendida es
# una fila de `transacciones_financieras` con `tipo='ingreso'` y
# `categoria='membresia'` que pasa `sql_transaccion_real` (excluye cuentas
# `es_prueba`). NO se usa la tabla `pagos` ni se cuentan suscripciones por
# `fecha_inicio`: el plan se resuelve por la referencia de la transacción
# (`suscripcion` o `solicitud_plan`), igual que el CTE de `/kpis/financiero`.
def sql_membresia_vendida(alias: str = "t") -> str:
    """Predicado SQL de "esta fila es una membresía vendida" (ingreso real).

    `alias` es una constante del código (p. ej. "t"), nunca texto de un request.
    """
    return (
        f"{alias}.tipo = 'ingreso' AND {alias}.categoria = 'membresia'"
        f" AND {sql_transaccion_real(alias)}"
    )  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros


def sql_cte_tx_plan_membresia() -> str:
    """CTE `tx_plan` (plan_id, tx_id, monto, fecha) de las compras de membresía.

    Resuelve el PLAN de cada transacción real de membresía por su referencia:
      * compras normales: la transacción referencia la suscripción
        (`referencia_tipo='suscripcion'`);
      * compras EN COLA: todavía no hay suscripción; la transacción referencia la
        solicitud (`referencia_tipo='solicitud_plan'`).

    UNA sola definición: la reutilizan `GET /kpis/financiero` y
    `membresias_vendidas()`. Requiere el parámetro `:tid` (tenant del token).
    """
    return (
        "tx_plan AS ("
        " SELECT s.plan_id, t.id AS tx_id, t.monto, t.fecha"
        " FROM transacciones_financieras t"
        " JOIN suscripciones s"
        "   ON s.id = t.referencia_id"
        "  AND s.tenant_id = t.tenant_id"
        " WHERE t.tenant_id = :tid"
        "   AND t.tipo = 'ingreso'"
        "   AND t.categoria = 'membresia'"
        "   AND t.referencia_tipo = 'suscripcion'"
        f"   AND {sql_transaccion_real('t')}"
        " UNION ALL"
        " SELECT sp.plan_id, t.id AS tx_id, t.monto, t.fecha"
        " FROM transacciones_financieras t"
        " JOIN solicitudes_planes sp"
        "   ON sp.id = t.referencia_id"
        "  AND sp.tenant_id = t.tenant_id"
        " WHERE t.tenant_id = :tid"
        "   AND t.tipo = 'ingreso'"
        "   AND t.categoria = 'membresia'"
        "   AND t.referencia_tipo = 'solicitud_plan'"
        f"   AND {sql_transaccion_real('t')}"
        ")"
    )  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros


def sql_origen_movimiento(alias: str = "t") -> str:
    """Etiqueta del ORIGEN del movimiento (columna, NO suma). `s` = join a
    suscripciones y `pg` = join a pagos (se resuelve por suscripcion.pago_id).

    La usan los desgloses de plata de Kpis y `membresias_vendidas()`.
    """
    return (
        f"CASE "
        f" WHEN {alias}.referencia_tipo = 'suscripcion' THEN "
        f"   CASE WHEN pg.id IS NOT NULL AND pg.origen = 'manual_admin' "
        f"        THEN 'Cobro manual' "
        f"        WHEN s.mp_preapproval_id IS NOT NULL OR s.pago_id IS NOT NULL "
        f"        THEN 'Mercado Pago' "
        f"        WHEN s.id IS NOT NULL THEN 'Alta manual' ELSE 'Carga manual' END "
        f" WHEN {alias}.referencia_tipo = 'solicitud_plan' THEN 'Solicitud de plan' "
        f" ELSE 'Carga manual' END"
    )  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros


def _monto_decimal(valor) -> Decimal:
    """Monto a Decimal sin perder centavos (acepta None/str/Decimal/float)."""
    try:
        return Decimal(str(valor if valor is not None else 0))
    except (InvalidOperation, ValueError):
        return Decimal(0)


def membresias_vendidas(db: Session, tenant_id: int, desde: date,
                        hasta: date) -> dict:
    """Membresías VENDIDAS en `[desde, hasta]` (días chilenos, inclusivos).

    Definición ÚNICA: filas de `transacciones_financieras` con `tipo='ingreso'` y
    `categoria='membresia'` que pasan `sql_transaccion_real` (excluye cuentas
    `es_prueba`). El plan se resuelve por la referencia con el MISMO CTE de
    `/kpis/financiero` (`sql_cte_tx_plan_membresia()`). Una transacción sin
    referencia válida TAMBIÉN es una venta y se agrupa como "Sin plan".

    Devuelve:
      n      : cantidad de ventas (filas de transacción)
      monto  : suma de montos (2 decimales)
      planes : [{plan_id, plan_nombre, precio_clp, n, monto, porcentaje}] con el
               % sobre `n` (más vendidos primero; empate por nombre)
      filas  : detalle [{fecha, hora, alumno, plan, plan_id, plan_nombre, monto,
               origen, referencia_tipo, referencia_id}] (más recientes primero). La suma
               de `filas[].monto` es `monto` (el detalle cuadra con la tarjeta). La
               referencia es contable: con ella el desglose de Kpis le cuelga su `Pago`
               para mostrar el medio de pago y quién lo cargó.
    """
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    rows = db.execute(text(f"""
        WITH {sql_cte_tx_plan_membresia()}
        SELECT t.id AS tx_id, t.fecha, t.created_at, t.monto,
               t.referencia_tipo, t.referencia_id,
               tp.plan_id AS plan_id,
               pl.nombre AS plan_nombre,
               pl.precio_clp AS precio_lista,
               COALESCE(us.nombre, usp.nombre) AS alumno,
               {sql_origen_movimiento("t")} AS origen
        FROM transacciones_financieras t
        LEFT JOIN tx_plan tp ON tp.tx_id = t.id
        LEFT JOIN planes pl ON pl.id = tp.plan_id
               AND pl.tenant_id = t.tenant_id
        LEFT JOIN suscripciones s ON t.referencia_tipo = 'suscripcion'
               AND s.id = t.referencia_id AND s.tenant_id = t.tenant_id
        LEFT JOIN pagos pg ON pg.id = s.pago_id AND pg.tenant_id = t.tenant_id
        LEFT JOIN usuarios us ON us.id = s.usuario_id AND us.tenant_id = s.tenant_id
        LEFT JOIN solicitudes_planes sp ON t.referencia_tipo = 'solicitud_plan'
               AND sp.id = t.referencia_id AND sp.tenant_id = t.tenant_id
        LEFT JOIN usuarios usp ON usp.id = sp.alumno_id AND usp.tenant_id = sp.tenant_id
        WHERE t.tenant_id = :tid
          AND t.fecha >= :desde AND t.fecha <= :hasta
          AND {sql_membresia_vendida("t")}
        ORDER BY t.fecha DESC, t.created_at DESC, t.id DESC
    """), {"tid": tenant_id, "desde": desde, "hasta": hasta}).fetchall()  # nosec B608

    def _iso(valor, solo_fecha=False):
        if valor is None:
            return None
        if hasattr(valor, "isoformat"):
            return valor.isoformat()
        texto = str(valor)
        return texto[:10] if solo_fecha else texto

    filas = []
    por_plan = {}
    total_exacto = Decimal(0)
    for r in rows:
        monto = _monto_decimal(r.monto)
        total_exacto += monto
        nombre_plan = r.plan_nombre or "Sin plan"
        filas.append({
            "fecha": _iso(r.fecha, solo_fecha=True),
            "hora": _iso(r.created_at),
            "alumno": r.alumno,
            "plan": nombre_plan,
            "plan_id": r.plan_id,
            "plan_nombre": nombre_plan,
            "monto": redondear_monto_clp(monto),
            "origen": r.origen,
            # Referencia contable de la fila (sirve para colgarle su `Pago` y mostrar el
            # medio de pago y "cargado por" en el desglose; NO es un dato de la tarjeta).
            "referencia_tipo": r.referencia_tipo,
            "referencia_id": r.referencia_id,
        })
        clave = (r.plan_id, nombre_plan)
        bucket = por_plan.get(clave)
        if bucket is None:
            bucket = {
                "plan_id": r.plan_id,
                "plan_nombre": nombre_plan,
                "precio_clp": int(getattr(r, "precio_lista", None) or 0),
                "n": 0,
                "_monto": Decimal(0),
            }
            por_plan[clave] = bucket
        bucket["n"] += 1
        bucket["_monto"] += monto

    n = len(filas)
    planes = []
    for bucket in por_plan.values():
        monto_plan = bucket.pop("_monto")
        bucket["monto"] = redondear_monto_clp(monto_plan)
        bucket["porcentaje"] = round(bucket["n"] / n * 100, 1) if n else 0.0
        planes.append(bucket)
    planes.sort(key=lambda p: (-p["n"], p["plan_nombre"] or ""))

    return {
        "n": n,
        "monto": redondear_monto_clp(total_exacto) if n else 0.0,
        "planes": planes,
        "filas": filas,
    }


def cargas_sin_cobro(db: Session, tenant_id: int, desde: date,
                     hasta: date) -> int:
    """Suscripciones comerciales del período que NO tienen transacción de membresía.

    "Comercial" = la definición única `sql_membresia_comercial("u", "p")`: rol
    alumno, usuario real (`NOT es_prueba`), plan con `precio_clp > 0` y que no sea
    plan de prueba por nombre. El período es el día CHILENO de `fecha_inicio`
    (el alta del plan en el box), inclusivo en `[desde, hasta]`.

    "Sin cobro" = no existe en `transacciones_financieras` una fila de membresía
    (`tipo='ingreso'`, `categoria='membresia'`) que apunte a ESA suscripción
    (`referencia_tipo='suscripcion'`, `referencia_id = s.id`). Son las cargas
    manuales sin cobro (migración, cortesías, regalos, extendidos): se informan
    como LÍNEA APARTE y NUNCA se suman a las membresías vendidas.
    """
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    valor = db.execute(text(f"""
        SELECT COUNT(*) AS n
        FROM suscripciones s
        JOIN usuarios u ON u.id = s.usuario_id AND u.tenant_id = s.tenant_id
        JOIN planes p ON p.id = s.plan_id AND p.tenant_id = s.tenant_id
        WHERE s.tenant_id = :tid
          AND {sql_membresia_comercial("u", "p")}
          AND {sql_fecha_en_chile("s.fecha_inicio")} >= :desde
          AND {sql_fecha_en_chile("s.fecha_inicio")} <= :hasta
          AND NOT EXISTS (
              SELECT 1 FROM transacciones_financieras t
              WHERE t.tenant_id = s.tenant_id
                AND t.referencia_tipo = 'suscripcion'
                AND t.referencia_id = s.id
                AND t.tipo = 'ingreso'
                AND t.categoria = 'membresia'
          )
    """), {"tid": tenant_id, "desde": desde, "hasta": hasta}).scalar() or 0  # nosec B608
    return int(valor)


def _ultimo_mes_cerrado(hoy: date):
    """(year, month, inicio, fin) del último mes CERRADO (el mes anterior a `hoy`).

    PURA (sin BD). Un mes está cerrado cuando su último día ya pasó; para el día 1
    de un mes, el mes anterior ya está completo y es el que se devuelve.
    """
    if hoy.month == 1:
        anio, mes = hoy.year - 1, 12
    else:
        anio, mes = hoy.year, hoy.month - 1
    inicio = date(anio, mes, 1)
    fin = date(anio, mes, calendar.monthrange(anio, mes)[1])
    return anio, mes, inicio, fin


def calcular_arpu(ingresos, alumnos) -> float:
    """ARPU = ingresos / alumnos redondeado a entero. 0 si no hay alumnos."""
    return round(ingresos / alumnos, 0) if alumnos else 0


def arpu_mes_cerrado(db: Session, tenant_id: int, hoy: date = None) -> float:
    """ARPU del último mes CERRADO: ingresos netos / alumnos vigentes al cierre.

    Antes el ARPU se calculaba con el mes EN CURSO (ingresos parciales del mes /
    alumnos activos hoy): el día 2 del mes daba un ARPU sin sentido (un par de
    días de ingresos contra la base completa). Igual que el MRR histórico, se
    corta al último día del mes cerrado (`_ultimo_mes_cerrado`).
    """
    hoy = hoy or hoy_santiago()
    _, _, inicio, fin = _ultimo_mes_cerrado(hoy)
    ingresos = ingresos_netos(db, tenant_id, inicio, fin)
    alumnos = alumnos_vigentes(db, tenant_id, fin)
    return calcular_arpu(ingresos, alumnos)


def ventas_bazar_detalle(db: Session, tenant_id: int, inicio: date, fin: date) -> dict:
    """`{"monto": ..., "pedidos": ...}` de las ventas del Bazar cobradas en el rango.

    `ventas_bazar` devuelve sólo el monto; las tarjetas necesitan además cuántos
    pedidos lo componen para que "$225K" no sea un número sin contexto. Las dos
    funciones usan el MISMO WHERE (una sola definición de "venta cobrada"): la de
    monto delega acá para que no puedan divergir.
    """
    fila = db.execute(text(
        "SELECT COALESCE(SUM(p.total), 0), COUNT(*) FROM pedidos p"
        " WHERE p.tenant_id = :tid"
        "   AND " + sql_fecha_en_chile("p.fecha_pedido") + " >= :desde"  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros
        "   AND " + sql_fecha_en_chile("p.fecha_pedido") + " <= :hasta"
        "   AND p.estado IN (" + lista_sql_pago_bazar() + ")"
        "   AND NOT EXISTS ("
        "     SELECT 1 FROM usuarios u"
        "     WHERE u.id = p.alumno_id"
        "       AND u.tenant_id = p.tenant_id"
        "       AND u.es_prueba = true)"
    ), {"tid": tenant_id, "desde": inicio, "hasta": fin}).first()
    return {
        "monto": float(fila[0] or 0) if fila else 0.0,
        "pedidos": int(fila[1] or 0) if fila else 0,
    }


def ventas_bazar(db: Session, tenant_id: int, inicio: date, fin: date) -> float:
    """Ventas del Bazar COBRADAS en el rango de DÍAS chilenos [inicio, fin], inclusive.

    ÚNICA definición de "venta del Bazar": suma de `pedidos.total` de los pedidos cobrados
    (`ESTADOS_PAGO_BAZAR` = `validado` / `entregado`). Un pedido `pendiente` todavía no es plata
    (el comprobante no se revisó) y uno `cancelado` nunca lo fue.

    POR QUÉ EXISTE (2026-10): las tres pantallas que hablan de ventas del Bazar tenían reglas
    distintas y daban números distintos para el mismo mes —
      · el BI (`daily_kpis.ingresos_bazar`) sumaba `transacciones_financieras` con
        `categoria='bazar'`, y como el Bazar NUNCA inserta transacciones el KPI quedaba en 0;
      · el Excel de Reportes contaba `estado != 'cancelado'` (o sea también los `pendiente`);
      · el historial del alumno contaba `validado`/`entregado`.
    Ahora las tres la importan y sólo se diferencian en el PERIODO (el BI persiste un día o un mes
    cerrado; Reportes muestra el mes en vivo y el historial la vida del alumno).

    La fecha es el DÍA CHILENO de `pedidos.fecha_pedido` (timestamptz), igual que el resto de las
    métricas históricas: comparar contra los bordes UTC del día mandaba la venta de la noche
    (21:00-23:59 CLT) al día siguiente.

    ⚠️ El neto de `ingresos_netos()` (transacciones) NO incluye estas ventas: hoy el Bazar no
    genera transacción financiera, así que sumar los dos números no duplica nada. Si en una fase
    siguiente el pedido inserta su transacción (`categoria='bazar'`), esta función y
    `ingresos_netos()` se solaparían y habría que excluir la categoría en uno de los dos.
    """
    return ventas_bazar_detalle(db, tenant_id, inicio, fin)["monto"]


def _porcentaje_o_sin_datos(numerador, denominador):
    """Porcentaje con 2 decimales; None (\"Sin datos\") si falta base o asistencia."""
    if not denominador or not numerador:
        return None
    return round(numerador / denominador * 100, 2)


def ocupacion_detalle(db: Session, tenant_id: int, inicio: date, fin: date) -> dict:
    """Detalle de ocupación/asistencia del período (definición ÚNICA, sin umbral).

    Una clase "con asistencia marcada" es una clase realizada (`sql_clase_realizada`)
    con al menos un asistente marcado (`reservas.asistio = true`, alumno real: sin
    cuentas `es_prueba`). Sobre ESE conjunto de clases:

    - `pct` (ocupación) = asistentes marcados de las clases con cupo / `cupo_marcadas`
      (cupo máximo de las clases con asistencia marcada y con tope). Las clases de
      acceso libre (Musculación / Open Box, `cupo_maximo NULL`) siguen fuera del
      denominador y del numerador de ocupación.
    - Asistencia real (`asistencia_real_detalle`): asistentes marcados /
      `reservas_marcadas` (reservas confirmadas de las clases con asistencia marcada,
      incluidas las de acceso libre).
    - `pct` es None ("Sin datos") SOLO si no hay ninguna clase con asistencia marcada
      (o si las marcadas no tienen cupo, para la ocupación). Nunca por un umbral.
    - `reservas` / `cupo` / `pct_reservas`: indicador independiente "Reservas sobre
      cupo" sobre TODAS las clases realizadas con tope. No es asistencia real.
    - `clases` y `clases_con_asistencia`: información de la base (clases realizadas y
      cuántas tienen asistencia marcada).
    - `cupo_marcadas` / `reservas_marcadas`: los denominadores nuevos (cupo y reservas
      confirmadas de las clases con asistencia marcada).
    """
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    fila = db.execute(text(f"""
        SELECT COALESCE(SUM(asis.asistentes), 0) AS asistentes,
               COALESCE(SUM(asis.asistentes) FILTER (WHERE asis.cupo IS NOT NULL), 0)
                   AS asistentes_cupo,
               COALESCE(SUM(asis.cupo) FILTER (WHERE asis.cupo IS NOT NULL), 0) AS cupo,
               COALESCE(SUM(asis.reservas) FILTER (WHERE asis.cupo IS NOT NULL), 0)
                   AS reservas,
               COALESCE(SUM(asis.reservas), 0) AS reservas_todas,
               COUNT(*) AS clases,
               COUNT(*) FILTER (WHERE asis.asistentes > 0) AS clases_con_asistencia,
               COALESCE(SUM(asis.cupo) FILTER (
                   WHERE asis.asistentes > 0 AND asis.cupo IS NOT NULL), 0) AS cupo_marcadas,
               COALESCE(SUM(asis.reservas) FILTER (WHERE asis.asistentes > 0), 0)
                   AS reservas_marcadas
        FROM (
            SELECT c.id,
                   c.cupo_maximo AS cupo,
                   COUNT(r.id) FILTER (
                       WHERE r.asistio IS TRUE AND NOT u.es_prueba
                   ) AS asistentes,
                   COUNT(r.id) FILTER (
                       WHERE r.estado = 'confirmada'
                         AND u.rol = 'alumno' AND NOT u.es_prueba
                   ) AS reservas
            FROM clases c
            LEFT JOIN reservas r
                   ON r.clase_id = c.id
                  AND r.tenant_id = c.tenant_id
            LEFT JOIN usuarios u
                   ON u.id = r.alumno_id
                  AND u.tenant_id = c.tenant_id
            WHERE c.tenant_id = :tid
              AND c.fecha >= :ini AND c.fecha <= :fin
              AND {sql_clase_realizada("c")}
            GROUP BY c.id, c.cupo_maximo
        ) AS asis
    """), {"tid": tenant_id, "ini": inicio, "fin": fin}).first()  # nosec B608
    valores = tuple(fila) if fila else (0,) * 9
    (asistentes, asistentes_cupo, cupo, reservas, reservas_todas, clases,
     clases_con_asistencia, cupo_marcadas, reservas_marcadas) = (
        int(valor or 0) for valor in valores)
    return {
        "asistentes": asistentes,
        "cupo": cupo,
        "reservas": reservas,
        "reservas_marcadas": reservas_marcadas,
        "reservas_todas": reservas_todas,
        "cupo_marcadas": cupo_marcadas,
        "clases": clases,
        "clases_con_asistencia": clases_con_asistencia,
        # Ocupación: asistentes de las clases con cupo / cupo de las clases marcadas.
        "pct": _porcentaje_o_sin_datos(asistentes_cupo, cupo_marcadas),
        "pct_reservas": round(reservas / cupo * 100, 2) if cupo > 0 else None,
    }


def ocupacion_promedio(db: Session, tenant_id: int, inicio: date, fin: date):
    """Ocupación del período: asistentes marcados / cupo de las clases con asistencia
    marcada (y con tope). `None` ("Sin datos") solo si no hay ninguna clase marcada."""
    return ocupacion_detalle(db, tenant_id, inicio, fin)["pct"]


def asistencia_real_detalle(db: Session, tenant_id: int, inicio: date, fin: date) -> dict:
    """Asistencia REAL del período sobre las clases con asistencia marcada.

    `pct` = asistentes marcados / reservas confirmadas de las clases con asistencia
    marcada (incluye las clases sin tope). `None` ("Sin datos") solo si no hay
    ninguna clase con asistencia marcada. `reservas_confirmadas` sigue siendo el total
    de reservas confirmadas de TODAS las clases realizadas (conteo de actividad).
    """
    det = ocupacion_detalle(db, tenant_id, inicio, fin)
    return {
        "asistentes": det["asistentes"],
        "reservas_marcadas": det["reservas_marcadas"],
        "reservas_confirmadas": det["reservas_todas"],
        "pct": _porcentaje_o_sin_datos(det["asistentes"], det["reservas_marcadas"]),
        "clases": det["clases"],
        "clases_con_asistencia": det["clases_con_asistencia"],
    }


def asistencia_promedio(db: Session, tenant_id: int, inicio: date, fin: date):
    """Asistencia REAL del período (misma definición que `asistencia_real_detalle`)."""
    return asistencia_real_detalle(db, tenant_id, inicio, fin)["pct"]


def reservas_sobre_cupo(db: Session, tenant_id: int, inicio: date, fin: date):
    """Indicador \"Reservas sobre cupo\": reservas confirmadas / cupo (NO asistencia)."""
    return ocupacion_detalle(db, tenant_id, inicio, fin)["pct_reservas"]


def arpu_actual(db: Session, tenant_id: int, fecha: date = None) -> float:
    """ARPU del box en una fecha: MRR / alumnos vigentes EN ESA FECHA.

    Antes el ARPU se calculaba con ingresos netos del último mes cerrado, una
    base que podía incluir dinero no recurrente y alumnos que ya no estaban.
    Para que sea coherente con las tarjetas que se muestran juntas (MRR y
    alumnos activos), usa exactamente las MISMAS dos definiciones compartidas:

        ARPU = metricas_service.mrr(fecha) / alumnos_vigentes(fecha)

    Ambas ya filtran usuarios reales (`sql_usuario_real`) y estados sin MRR.
    Si no hay alumnos, `calcular_arpu` devuelve 0.
    """
    fecha = fecha or hoy_santiago()
    return calcular_arpu(
        mrr(db, tenant_id, fecha),
        alumnos_vigentes(db, tenant_id, fecha),
    )


def reservas_sin_tope(db: Session, tenant_id: int, inicio: date, fin: date) -> int:
    """Reservas vivas del periodo en clases SIN tope (Musculación / Open Box).

    Es el número que reemplaza al "% de ocupación" de esas disciplinas: sin
    denominador no hay porcentaje honesto, pero el uso real sí se puede contar.
    Sólo reservas NO canceladas, el mismo criterio que el resto de la app.
    """
    from shared import estados

    return int(db.execute(text(  # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
        "SELECT COUNT(r.id) FROM reservas r "
        "JOIN clases c ON c.id = r.clase_id "
        "WHERE c.tenant_id = :tid "
        "  AND c.fecha >= :ini AND c.fecha <= :fin "
        "  AND c.cupo_maximo IS NULL "
        "  AND r.estado NOT IN (" + estados.lista_sql() + ")"  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros
    ), {"tid": tenant_id, "ini": inicio, "fin": fin}).scalar() or 0)


def alumnos_vigentes(db: Session, tenant_id: int, fecha: date) -> int:
    """ALUMNOS CON PLAN COMERCIAL vigente **EN LA FECHA** `fecha` (criterio de esta capa).

    OJO: esta función NO es "alumnos activos" (la tarjeta del panel). Los
    "alumnos activos" son `dashboard_admin.ids_alumnos_activos`: cualquier plan
    vigente hoy excepto el "Pase de regreso". Esta función, en cambio, exige
    `planes.es_comercial` y se usa SOLO para el dinero y la retención (ARPU, MRR,
    retención/cohorte, alumnos al inicio del mes del data mart). Por eso su
    rótulo en pantalla es "alumnos con plan comercial".

    Es la MISMA definición que la cohorte de retención (`_vigente_sql`): rol `alumno`,
    `estado = 'activo'`, una suscripción que no sea de las que nunca dieron acceso
    (`sql_suscripcion_vigente()`, o sea las FECHAS en días de Chile) y con `planes.es_comercial`
    (`sql_plan_comercial()`): el "Pase de regreso" da acceso pero no es un cliente.

    POR QUÉ EXISTE (fix 2026-10-01): `monthly_kpis.alumnos_activos_inicio` es "cuántos alumnos
    había al ABRIR el mes" — una métrica HISTÓRICA —, así que se calcula con esa fecha y no con el
    estado de HOY. El populate la llenaba con `estado = 'activo'` + las fechas, así que un mes ya
    cerrado quedaba en 0 apenas sus suscripciones vencían (y de ahí salían `frecuencia_semanal` en
    0 y la serie de alumnos de la estacionalidad sin datos). Con esta función, un mes pasado dice
    lo mismo hoy que el día en que se calculó.

    `fecha` es un DÍA chileno (`date`), el mismo tipo que el resto de las fechas del BI: la
    comparación la hace `vigente_hoy()`/`sql_suscripcion_vigente()` contra el día chileno de cada
    `timestamptz`, así que el plan que vence el último día del mes cuenta ese día COMPLETO.

    El marcador del SQL es `:desde` (el nombre con el que viaja la fecha en el predicado
    compartido): es el MISMO texto que ya emitía la cohorte de retención, así que la consulta no
    cambió al unificar el conteo (y los tests que la tienen fijada siguen valiendo).
    """
    return int(db.execute(
        # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
        text("SELECT COUNT(*) FROM usuarios u WHERE " + _vigente_sql(":desde")),  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros
        {"tid": tenant_id, "desde": fecha}).scalar() or 0)


def retencion_cohorte(db: Session, tenant_id: int, desde: date, hasta: date):
    """Retencion de COHORTE: de los vigentes en una fecha, cuantos siguen vigentes.

    Antes Reportes dividia activos de hoy sobre activos de hace 30 dias, que no
    es retencion: el numerador incluia a los alumnos nuevos, asi que un box que
    crece daba mas de 100 por ciento (el bug del 7600).

    Devuelve (retencion_pct, base):
      - retencion_pct: entero 0-100 de 0 a 100 por construccion (es un
        subconjunto), o None si la base no llega a MIN_BASE_RETENCION.
      - base: alumnos que habia en la cohorte (para explicar el sin dato). Sale de
        `alumnos_vigentes()`, la misma funcion que cuenta "alumnos al inicio del mes" en el BI.
    """
    base = alumnos_vigentes(db, tenant_id, desde)
    if base < MIN_BASE_RETENCION:
        return None, base
    sql_siguen = (
        "SELECT COUNT(*) FROM usuarios u WHERE " + _vigente_sql(":desde") +  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros
        " AND EXISTS ("
        "   SELECT 1 FROM suscripciones s2"
        "   JOIN planes p2 ON p2.id = s2.plan_id"
        "   WHERE s2.usuario_id = u.id"
        "     AND s2.tenant_id = :tid"
        "     AND " + sql_suscripcion_vigente("s2", ":hasta") +
        "     AND " + sql_plan_comercial("p2") +
        " )"
    )
    siguen = int(db.execute(text(sql_siguen), {  # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
        "tid": tenant_id, "desde": desde, "hasta": hasta}).scalar() or 0)
    return round(siguen / base * 100), base


def retencion_ultimos_30_dias(db: Session, tenant_id: int, hoy: date = None):
    """Atajo de retencion_cohorte para la ventana de los ultimos 30 dias."""
    hoy = hoy or hoy_santiago()   # el "hoy" de Chile, no el del proceso (UTC en el contenedor)
    return retencion_cohorte(db, tenant_id, hoy - timedelta(days=30), hoy)


def churn_desde_retencion(retencion_pct):
    """Churn = 100 menos retencion, misma cohorte y periodo. None si no hay dato."""
    return None if retencion_pct is None else round(100 - retencion_pct, 2)
