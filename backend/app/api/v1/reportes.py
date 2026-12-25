"""
Router de endpoints para generación de Reportes Excel y KPIs del Dashboard
"""
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy import text as sql_text
from datetime import date, datetime, timedelta
import calendar
import io

import logging

from app.db.database import get_db
from app.core.dependencies import get_current_admin
# `no cancelada` = UNA lista compartida (`shared.estados`): el conteo de reservas
# por disciplina del KPI de ocupación usa el mismo criterio que la app.
from app.core.estados import lista_sql
# Cancelaciones: la MISMA definición que la tarjeta de KPIs y su desglose
# (`listar_cancelaciones` del BI), no una copia en Reportes.
from app.api.v1.kpis_populate import listar_cancelaciones
from app.services import alumnos_nuevos as alumnos_nuevos_svc
from app.services import dashboard_admin as dashboard_svc
from app.services import metricas_service as metricas
from app.services.clases_service import (sql_clase_ejecutada,
                                         sql_clase_realizada)
from app.utils.santiago import SANTIAGO, ahora_santiago, hoy_santiago

logger = logging.getLogger(__name__)

router = APIRouter()


def _mes_desplazado(anio: int, mes: int, offset_meses: int) -> tuple[int, int]:
    """(año, mes) desplazado `offset_meses` sin depender de la duración del mes."""
    total = int(anio) * 12 + (int(mes) - 1) + int(offset_meses)
    return total // 12, total % 12 + 1


def _primer_dia_mes(offset_meses=0, ahora=None) -> date:
    """Primer día (Chile) del mes actual + offset.

    `ahora` se puede inyectar en los tests (default: ahora en Chile).
    """
    referencia = ahora or ahora_santiago()
    anio, mes = _mes_desplazado(referencia.year, referencia.month, offset_meses)
    return date(anio, mes, 1)


def _primer_dia_mes_siguiente(offset_meses=0, ahora=None) -> date:
    """Primer día (Chile) del mes SIGUIENTE al actual + offset (borde exclusivo)."""
    referencia = ahora or ahora_santiago()
    anio, mes = _mes_desplazado(referencia.year, referencia.month,
                                int(offset_meses) + 1)
    return date(anio, mes, 1)


def _inicio_fin_mes(offset_meses=0, ahora=None):
    """(inicio, fin) del mes actual + offset_meses, en America/Santiago.

    Regla del sistema: TODOS los límites de mes son de CHILE (decisión 5). Antes
    se armaban con la hora UTC del proceso, así que entre las 21:00 y las 23:59
    CLT del último día del mes la fila ya caía en el mes siguiente.

    - Las consultas por columna DATE de clases usan `.date()` de estos bordes.
    - Las de `timestamptz` comparan contra el instante CON zona: mismo recorte y
      sin depender de la TZ de la sesión de Postgres (UTC en Neon).

    `fin` es el último instante del último día chileno (23:59:59.999999).
    `ahora` se puede inyectar en los tests (default: ahora en Chile).
    """
    referencia = ahora or ahora_santiago()
    anio, mes = _mes_desplazado(referencia.year, referencia.month, offset_meses)
    anio_sig, mes_sig = _mes_desplazado(anio, mes, 1)
    inicio = datetime(anio, mes, 1, tzinfo=SANTIAGO)
    siguiente = datetime(anio_sig, mes_sig, 1, tzinfo=SANTIAGO)
    return inicio, siguiente - timedelta(microseconds=1)


def _ocupacion_por_disciplina(db: Session, tenant_id: int, inicio_mes, fin_mes):
    """Ocupación por disciplina del mes en UNA sola consulta.

    ANTES: 1 consulta para las disciplinas + 1 consulta por CADA disciplina para
    contar los alumnos únicos (N+1; con 3 disciplinas eran 4 viajes a Neon).
    AHORA: tres CTE (`clases_disc`, `alumnos_disc` y `reservas_disc`) + LEFT JOIN,
    un solo viaje.

    ── Migración 066: hay dos clases de disciplina ──────────────────────────────
      * CON tope (`cupo_maximo` numérico): el % de ocupación es asistentes marcados /
        cupo máximo de las clases CON asistencia marcada (`cupo_marcadas`). Misma
        definición que `metricas_service.ocupacion_promedio` (sin umbral de cobertura:
        con una sola clase marcada ya hay porcentaje).
      * SIN tope (`cupo_maximo IS NULL`, Musculación / Open Box): no hay
        denominador posible, así que `ocupacion_pct` viaja en `None` y la
        pantalla muestra el CONTEO DE RESERVAS (`reservas`) en su lugar.
        `sin_tope` es la bandera que usa el front; `clases_sin_tope` explica
        por qué una disciplina puede tener clases y cupo_total 0.
    """
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    filas = db.execute(sql_text("""
        WITH clases_disc AS (
            SELECT d.id, d.nombre,
                   COUNT(c.id) as total_clases,
                   COUNT(c.id) FILTER (WHERE c.cupo_maximo IS NULL) as clases_sin_tope,
                   COALESCE(SUM(c.cupo_maximo)
                            FILTER (WHERE c.cupo_maximo IS NOT NULL), 0) as cupo,
                   COALESCE(SUM(c.cupo_maximo) FILTER (
                       WHERE c.cupo_maximo IS NOT NULL
                         AND EXISTS (
                             SELECT 1 FROM reservas rm
                             JOIN usuarios um ON um.id = rm.alumno_id
                             WHERE rm.clase_id = c.id
                               AND rm.tenant_id = c.tenant_id
                               AND rm.asistio = true
                               AND um.tenant_id = c.tenant_id
                               AND NOT um.es_prueba
                         )
                   ), 0) as cupo_marcadas
            FROM clases c
            JOIN disciplinas d ON c.disciplina_id = d.id
            WHERE c.tenant_id = :tid
              AND c.fecha >= :inicio_d
              AND c.fecha <= :fin_d
              AND """ + sql_clase_realizada("c") +  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros
              """
            GROUP BY d.id, d.nombre
        ),
        asistencias_disc AS (
            -- Asistencia REAL (`reservas.asistio`), no el contador de reservas.
            SELECT c.disciplina_id,
                   COUNT(r.id) as asistentes,
                   COUNT(r.id) FILTER (WHERE c.cupo_maximo IS NOT NULL) as asistentes_con_tope,
                   COUNT(DISTINCT c.id) FILTER (
                       WHERE c.cupo_maximo IS NOT NULL
                   ) as clases_con_asistencia
            FROM reservas r
            JOIN clases c ON r.clase_id = c.id
            JOIN usuarios u ON u.id = r.alumno_id
            WHERE c.tenant_id = :tid
              AND r.asistio = true
              AND u.tenant_id = :tid
              AND NOT u.es_prueba
              AND c.fecha >= :inicio_d
              AND c.fecha <= :fin_d
              AND """ + sql_clase_realizada("c") + """
            GROUP BY c.disciplina_id
        ),
        alumnos_disc AS (
            SELECT c.disciplina_id, COUNT(DISTINCT r.alumno_id) as alumnos_unicos
            FROM reservas r
            JOIN clases c ON r.clase_id = c.id
            JOIN usuarios u ON u.id = r.alumno_id
            WHERE c.tenant_id = :tid
              AND r.asistio = true
              AND u.tenant_id = :tid
              AND NOT u.es_prueba
              AND c.fecha >= :inicio_d
              AND c.fecha <= :fin_d
            GROUP BY c.disciplina_id
        ),
        reservas_disc AS (
            SELECT c.disciplina_id, COUNT(r.id) as reservas
            FROM reservas r
            JOIN clases c ON r.clase_id = c.id
            JOIN usuarios u ON u.id = r.alumno_id
            WHERE c.tenant_id = :tid
              AND u.tenant_id = :tid
              AND NOT u.es_prueba
              AND c.fecha >= :inicio_d
              AND c.fecha <= :fin_d
              AND r.estado NOT IN (""" + lista_sql() + """)
            GROUP BY c.disciplina_id
        )
        SELECT cd.id, cd.nombre, cd.total_clases, cd.clases_sin_tope,
               COALESCE(ad.asistentes, 0) as asistentes,
               COALESCE(ad.asistentes_con_tope, 0) as asistentes_con_tope,
               COALESCE(ad.clases_con_asistencia, 0) as clases_con_asistencia,
               cd.cupo, cd.cupo_marcadas,
               COALESCE(al.alumnos_unicos, 0) as alumnos_unicos,
               COALESCE(rd.reservas, 0) as reservas
        FROM clases_disc cd
        LEFT JOIN asistencias_disc ad ON ad.disciplina_id = cd.id
        LEFT JOIN alumnos_disc al ON al.disciplina_id = cd.id
        LEFT JOIN reservas_disc rd ON rd.disciplina_id = cd.id
        ORDER BY cd.id
    """), {
        "tid": tenant_id,
        "inicio_d": inicio_mes.date(),
        "fin_d": fin_mes.date(),
    }).fetchall()

    resultado = []
    for r in filas:
        cupo = r.cupo or 0
        total_clases = int(r.total_clases or 0)
        clases_sin_tope = int(r.clases_sin_tope or 0)
        clases_con_cupo = max(0, total_clases - clases_sin_tope)
        clases_con_asistencia = int(getattr(r, "clases_con_asistencia", 0) or 0)
        # Sin tope = sin denominador: % None (el front pinta las reservas).
        sin_tope = total_clases > 0 and clases_sin_tope == total_clases
        cupo_marcadas = int(getattr(r, "cupo_marcadas", 0) or 0)
        pct = None
        if (not sin_tope and cupo_marcadas > 0
                and (r.asistentes_con_tope or 0) > 0):
            pct = round(r.asistentes_con_tope / cupo_marcadas * 100)
        resultado.append({
            "id": r.id,
            "nombre": r.nombre.strip() if r.nombre else "—",
            "clases": total_clases,
            "clases_sin_tope": clases_sin_tope,
            "clases_con_cupo": clases_con_cupo,
            "clases_con_asistencia": clases_con_asistencia,
            "sin_tope": sin_tope,
            "asistentes": r.asistentes,
            "reservas": r.reservas,
            "cupo_total": cupo,
            "cupo_marcadas": cupo_marcadas,
            "alumnos_unicos": r.alumnos_unicos,
            "ocupacion_pct": pct,
        })
    return resultado


def _historico_membresias_6m(db: Session, tenant_id: int):
    """Membresías VENDIDAS de los últimos 6 meses en UNA consulta.

    Única definición (Parte 1 de la auditoría de cifras): membresía vendida =
    fila de `transacciones_financieras` con `tipo='ingreso'` y
    `categoria='membresia'` que pasa `sql_transaccion_real` (excluye cuentas
    `es_prueba`), en el día chileno de `fecha`. Es la MISMA definición de
    `metricas_service.membresias_vendidas`, `suscripcionesMes`,
    `planesMasVendidos` y el "Membresías del mes" del Dashboard. NO se cuentan
    suscripciones por `fecha_inicio`.

    El mes se agrupa por `t.fecha` (DATE, ya en día chileno) y las claves del
    dict son los primeros días de mes chilenos que devuelve `_inicio_fin_mes`,
    así el gráfico y los bordes de mes no se corren.
    """
    desde, _ = _inicio_fin_mes(-5)
    _, hasta = _inicio_fin_mes(0)
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    filas = db.execute(sql_text(f"""
        SELECT date_trunc('month', t.fecha)::date AS mes,
               COUNT(*) AS membresias
        FROM transacciones_financieras t
        WHERE t.tenant_id = :tid
          AND t.fecha >= :desde
          AND t.fecha <= :hasta
          AND {metricas.sql_membresia_vendida("t")}
        GROUP BY 1
    """), {"tid": tenant_id, "desde": desde.date(),
          "hasta": hasta.date()}).fetchall()  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros
    por_mes = {r.mes: int(r.membresias or 0) for r in filas}
    hoy = hoy_santiago()

    historico = []
    for i in range(5, -1, -1):
        ini, _ = _inicio_fin_mes(-i)
        label = f"{MESES[ini.month - 1]} {ini.year}"
        historico.append({
            "mes": label,
            "anio": ini.year,
            "mes_num": ini.month,
            "membresias": por_mes.get(ini.date(), 0),
            # El mes en curso está a medias: se marca para que el gráfico no lo
            # dibuje como un mes completo (la caída visual no es real).
            "parcial": (ini.year, ini.month) == (hoy.year, hoy.month),
        })
    return historico


def _historico_ingresos_6m(db: Session, tenant_id: int):
    """Ingresos NETOS de los últimos 6 meses en UNA consulta.

    ANTES: por cada mes se llamaba `metricas.ingresos_netos`, que hacía 2 SUM
    (ingreso y egreso) -> 12 consultas. AHORA: un GROUP BY con un CASE que
    replica exactamente ese neto (ingreso - egreso; cualquier otro tipo suma 0).
    """
    desde, _ = _inicio_fin_mes(-5)
    _, hasta = _inicio_fin_mes(0)
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    filas = db.execute(sql_text(f"""
        SELECT date_trunc('month', fecha)::date AS mes,
               COALESCE(SUM(CASE
                   WHEN tipo = 'ingreso' THEN monto
                   WHEN tipo = 'egreso' THEN -monto
                   ELSE 0
               END), 0) AS neto
        FROM transacciones_financieras
        WHERE tenant_id = :tid
          AND fecha >= :desde
          AND fecha <= :hasta
          AND {metricas.sql_transaccion_real("transacciones_financieras")}
        GROUP BY 1
    """), {  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros
        "tid": tenant_id,
        "desde": desde.date(),
        "hasta": hasta.date(),
    }).fetchall()
    por_mes = {r.mes: float(r.neto or 0) for r in filas}
    hoy = hoy_santiago()

    historico = []
    for i in range(5, -1, -1):
        ini, _ = _inicio_fin_mes(-i)
        label = f"{MESES[ini.month - 1]} {ini.year}"
        historico.append({
            "mes": label,
            "anio": ini.year,
            "mes_num": ini.month,
            "ingresos": por_mes.get(ini.date(), 0.0),
            "parcial": (ini.year, ini.month) == (hoy.year, hoy.month),
        })
    return historico


@router.get("/monthly-sales")
def descargar_reporte_ventas_mensual(
    tenant_id: int,
    mes: int,
    anio: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Genera y descarga un reporte Excel con ventas mensuales. Solo admin (su tenant)."""
    # 🔒 El admin solo puede descargar reportes de su propio tenant
    if current_user.get("tenant_id") != tenant_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes acceso a este tenant",
        )
    from app.services.reportes_service import crear_reporte_ventas_mensual_bytes
    if mes < 1 or mes > 12:
        raise HTTPException(
            status_code=400, detail="Mes debe estar entre 1 y 12")
    if anio < 2000 or anio > 2100:
        raise HTTPException(
            status_code=400, detail="Año debe estar entre 2000 y 2100")
    try:
        excel_bytes = crear_reporte_ventas_mensual_bytes(
            db=db, tenant_id=tenant_id, mes=mes, anio=anio)
        filename = f"reporte_ventas_{mes:02d}_{anio}.xlsx"
        return StreamingResponse(
            io.BytesIO(excel_bytes),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Access-Control-Expose-Headers": "Content-Disposition",
            }
        )
    except Exception as e:
        # El detalle tecnico va SOLO al log del servidor: nunca en la respuesta
        # HTTP (el traceback exponia rutas, SQL y estructura interna).
        logger.error("reportes/monthly-sales tenant=%s %s-%s: %s",
                     tenant_id, mes, anio, e, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="Error al generar el reporte. El detalle quedo en los logs del servidor.")



@router.get("/")
def obtener_reportes_analytics(
    tenant_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """
    ENDPOINT PRINCIPAL DE KPIs REALES.
    Calcula todos los indicadores desde las tablas reales de la BD.
    Solo admin (su tenant).
    """
    # 🔒 El admin solo puede ver KPIs de su propio tenant
    if current_user.get("tenant_id") != tenant_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes acceso a este tenant",
        )
    try:
        # "Hoy" y TODOS los bordes de mes son de CHILE (decisión 5). Antes se
        # tomaba la hora UTC del proceso: de noche el mes se corría.
        hoy_chile = hoy_santiago()

        # --- PERIODOS ---
        inicio_mes, fin_mes = _inicio_fin_mes(0)
        inicio_mes_ant, fin_mes_ant = _inicio_fin_mes(-1)
        # Borde EXCLUSIVO del mes (primer día del siguiente) para las funciones
        # compartidas que usan rangos `[desde, hasta)` en días de Chile.
        primer_dia_mes_siguiente = _primer_dia_mes_siguiente(0)

        # --- 1. ALUMNOS ACTIVOS ---
        # Definición COMPARTIDA con el Dashboard y /kpis/churn:
        # `dashboard_admin.listar_alumnos_activos` (rol alumno, estado activo, no
        # es_prueba y suscripción vigente HOY en día chileno; un alumno cuenta una
        # sola vez aunque tenga varias suscripciones). Acá NO se reescribe el SQL.
        alumnos_activos = dashboard_svc.listar_alumnos_activos(
            db, tenant_id, limite=1, hoy=hoy_chile)["total"]

        # --- 2. NUEVOS ALUMNOS ESTE MES ---
        # Decisión 4: Nuevo = creado en el mes que pagó membresía/matrícula o se
        # inscribió en plan Prueba; Migrado = el resto de los creados. Excluye
        # es_prueba. Se informa migrados como nota aparte (sin tarjeta).
        resumen_nuevos = alumnos_nuevos_svc.resumen_alumnos_nuevos(
            db, tenant_id, inicio_mes.date(), primer_dia_mes_siguiente)
        nuevos_alumnos_mes = resumen_nuevos["nuevos"]
        migrados_alumnos_mes = resumen_nuevos["migrados"]

        # --- 3. CANCELACIONES ESTE MES ---
        # Misma cifra y desglose que la tarjeta "Cancelaciones" de KPIs y su
        # endpoint `/kpis/desglose/cancelaciones`: `listar_cancelaciones` cuenta
        # RESERVAS CANCELADAS de clases YA REALIZADAS, de alumnos reales
        # (`rol='alumno'`, `NOT es_prueba`). Se retiró el viejo "Planes Vencidos":
        # contaba vencimientos (incluidos quienes renovaron) y no era una
        # cancelación. Ventana: del día 1 al día de HOY (Chile), igual que
        # `/kpis/mes-en-curso` (`calcular_actividad_mes`).
        cancelaciones_detalle = listar_cancelaciones(
            db, tenant_id, inicio_mes.date(), min(fin_mes.date(), hoy_chile))
        cancelaciones_mes = len(cancelaciones_detalle)

        # --- 4. RETENCION (cohorte) ---
        # Definicion COMPARTIDA con el BI (metricas_service.retencion_cohorte):
        # de los alumnos VIGENTES hace 30 dias, cuantos siguen vigentes hoy.
        # Antes se dividia "activos de hoy / activos hace 30 dias", que no es
        # retencion (el numerador incluia a los alumnos nuevos) y por eso un box
        # que crece daba mas de 100%: el caso reportado del 7600%.
        retencion, base_retencion = metricas.retencion_ultimos_30_dias(
            db, tenant_id, hoy_chile)

        # --- 5. MRR (INGRESOS MENSUALES RECURRENTES) ---
        # Decisión 3: MRR principal = CONFIRMADO (suscripción con pago o
        # transacción) y corte HOY en Chile. El ESTIMADO (cargas sin cobro a
        # precio de lista) viaja aparte y nunca se suma.
        mrr = metricas.mrr(db, tenant_id, hoy_chile)
        mrr_estimado = metricas.mrr_estimado(db, tenant_id, hoy_chile)

        # --- 6. INGRESOS DEL MES (neto) ---
        # Definicion COMPARTIDA con el BI: metricas_service.ingresos_netos.
        # La comparación MoM usa el MISMO TRAMO: del día 1 al día de hoy del mes
        # actual, contra del día 1 al mismo día del mes anterior (si el mes
        # anterior tiene menos días, se corta en su último día).
        fin_tramo_actual = min(fin_mes.date(), hoy_chile)
        dia_ant = min(hoy_chile.day, calendar.monthrange(
            inicio_mes_ant.year, inicio_mes_ant.month)[1])
        fin_tramo_anterior = min(
            fin_mes_ant.date(),
            inicio_mes_ant.replace(day=dia_ant).date(),
        )
        ingresos_mes = metricas.ingresos_netos(
            db, tenant_id, inicio_mes.date(), fin_tramo_actual)

        # Mes anterior, mismo tramo de días (NO el mes completo).
        ingresos_mes_ant = metricas.ingresos_netos(
            db, tenant_id, inicio_mes_ant.date(), fin_tramo_anterior)

        # --- 6b. VENTAS DEL BAZAR DEL MES (bruto, NO neto) ---
        # Definicion COMPARTIDA con el BI (`daily/monthly_kpis`) y con el historial del alumno:
        # `metricas_service.ventas_bazar` = pedidos COBRADOS (`validado`/`entregado`). Se publica
        # en su propio campo porque el Bazar no genera transaccion financiera (no esta dentro de
        # `ingresoMensual`) y no es ingreso recurrente (no esta dentro del MRR).
        # El detalle agrega CUÁNTOS pedidos componen el monto y la variación contra el mes
        # anterior, para que la tarjeta no muestre sólo un "$225K" sin contexto.
        bazar_mes = metricas.ventas_bazar_detalle(
            db, tenant_id, inicio_mes.date(), fin_mes.date())
        bazar_mes_ant_det = metricas.ventas_bazar_detalle(
            db, tenant_id, inicio_mes_ant.date(), fin_mes_ant.date())
        bazar_mes_ant = bazar_mes_ant_det["monto"]
        # Base mínima de 5 pedidos cobrados: con 1 pedido el porcentaje no es
        # comparable y se publica None ("datos insuficientes").
        bazar_variacion = (
            int(round(((bazar_mes["monto"] - bazar_mes_ant) / bazar_mes_ant) * 100))
            if (bazar_mes["pedidos"] >= 5 and bazar_mes_ant_det["pedidos"] >= 5
                and bazar_mes_ant > 0)
            else None
        )

        # --- 7. ARPU (MRR / alumnos activos de la MISMA fecha) ---
        # Coherente con las tarjetas de MRR y alumnos: mismas definiciones y
        # mismo filtro de usuarios reales. Usa el día actual (no un mes cerrado
        # con otra base de alumnos).
        arpu = metricas.arpu_actual(db, tenant_id, hoy_chile)

        # --- 8. COMPARACION MoM ---
        # Si el mes anterior no es comparable (neto <= 0: sin movimientos o mas
        # egresos que ingresos) NO se devuelve 0% (que se lee como "no crecio"):
        # se devuelve None y la UI muestra "s/d".
        if ingresos_mes_ant > 0:
            crecimiento_mom = int(
                ((ingresos_mes - ingresos_mes_ant) / ingresos_mes_ant) * 100)
        else:
            crecimiento_mom = None

        # --- 9. CLASES IMPARTIDAS ESTE MES ---
        # Misma definición que "Clases ejecutadas" del Mensual: `sql_clase_ejecutada`
        # = clase REALIZADA (ya terminó en hora de Chile y no cancelada) Y con al menos
        # una reserva confirmada de un alumno real (sin es_prueba). Las reservas
        # canceladas o de cuentas de prueba no cuentan.
        # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
        clases_impartidas = db.execute(sql_text("""
            SELECT COUNT(*) FROM clases
            WHERE tenant_id = :tid
              AND fecha >= :inicio_d
              AND fecha <= :fin_d
              AND """ + sql_clase_ejecutada("clases") +  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros
              """
        """), {"tid": tenant_id, "inicio_d": inicio_mes.date(), "fin_d": fin_mes.date()}).scalar() or 0

        # --- 10. OCUPACION PROMEDIO (asistencia confirmada / cupo) ---
        # Se devuelve None = "Sin datos" si no hay asistencia confirmada o cupo.
        # `reservasSobreCupo` es un indicador INDEPENDIENTE (reservas / cupo) y
        # NO es asistencia real.
        ocupacion_detalle = metricas.ocupacion_detalle(
            db, tenant_id, inicio_mes.date(), fin_mes.date())
        ocupacion_promedio = ocupacion_detalle["pct"]
        reservas_sobre_cupo = ocupacion_detalle["pct_reservas"]

        # --- 11. OCUPACION POR DISCIPLINA ---
        # UNA consulta (CTE + LEFT JOIN): antes era 1 + N (una por disciplina).
        ocupacion_por_disciplina = _ocupacion_por_disciplina(
            db, tenant_id, inicio_mes, fin_mes)

        # --- 11b. RESERVAS DE LAS DISCIPLINAS SIN TOPE (migración 066) ---
        # Musculación / Open Box no tienen cupo: su uso va como CONTEO aparte,
        # fuera del denominador de ocupación (si no, el % se hunde otra vez).
        reservas_sin_cupo = metricas.reservas_sin_tope(
            db, tenant_id, inicio_mes.date(), fin_mes.date())

        # --- 12. CLASES POR COACH ESTE MES ---
        # Misma definición que `clasesImpartidas` y que "Clases ejecutadas" del
        # Mensual: `sql_clase_ejecutada` (realizada y con al menos una reserva
        # confirmada de alumno real). Así la suma por coach da el total.
        clases_por_coach = []
        coach_rows = db.execute(sql_text("""
            SELECT u.id, u.nombre, COUNT(c.id) as total_clases
            FROM clases c
            JOIN usuarios u ON c.coach_id = u.id
            WHERE c.tenant_id = :tid
              AND c.fecha >= :inicio_d
              AND c.fecha <= :fin_d
              AND c.coach_id IS NOT NULL
              AND """ + sql_clase_ejecutada("c") +  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros
              """
            GROUP BY u.id, u.nombre
            ORDER BY total_clases DESC
        """), {"tid": tenant_id, "inicio_d": inicio_mes.date(), "fin_d": fin_mes.date()}).fetchall()
        for r in coach_rows:
            clases_por_coach.append({
                "id": r.id,
                "nombre": r.nombre,
                "clases": r.total_clases
            })

        # --- 13. COBERTURAS DE EMERGENCIA ESTE MES ---
        coberturas_mes = db.execute(sql_text("""
            SELECT COUNT(*) FROM cobertura_emergencia
            WHERE tenant_id = :tid
              AND created_at >= :inicio
              AND created_at <= :fin
        """), {"tid": tenant_id, "inicio": inicio_mes, "fin": fin_mes}).scalar() or 0

        # --- 14. MEMBRESÍAS VENDIDAS DEL MES (detalle por alumno/plan/fecha) ---
        # Definición ÚNICA (`metricas_service.membresias_vendidas`): filas de
        # `transacciones_financieras` ingreso/membresía que pasan
        # `sql_transaccion_real` (sin cuentas es_prueba), del mes calendario de
        # Chile; el plan se resuelve por la referencia (suscripción o solicitud).
        # El detalle, el ranking y "Membresías del mes" del Dashboard salen de la
        # MISMA función: el detalle suma exactamente la tarjeta. Las cargas sin
        # cobro (suscripciones comerciales sin transacción) van aparte.
        ventas_mes = metricas.membresias_vendidas(
            db, tenant_id, inicio_mes.date(), fin_mes.date())
        cargas_sin_cobro_mes = metricas.cargas_sin_cobro(
            db, tenant_id, inicio_mes.date(), fin_mes.date())
        suscripciones_mes = [{
            "alumno_nombre": f["alumno"],
            "plan_nombre": f["plan"],
            # `fecha_inicio` se conserva por compatibilidad con la grilla del
            # frontend (muestra la columna "Fecha"): es la fecha del movimiento.
            "fecha_inicio": f["fecha"],
            "fecha": f["fecha"],
            "monto": f["monto"],
        } for f in ventas_mes["filas"]]

        # --- 14b. RANKING DE PLANES DEL MES ---
        # Mismo origen que el detalle (`membresias_vendidas`): la suma de `altas`
        # es `totalSuscripcionesMes`. El % se calcula sobre las ventas del mes.
        planes_mas_vendidos = [{
            "plan_nombre": p["plan_nombre"],
            "altas": p["n"],
            "porcentaje": p["porcentaje"],
            "total_clp": p["monto"],
        } for p in ventas_mes["planes"]]
        # --- 15. HISTORICO 6 MESES (suscripciones nuevas por mes) ---
        # UNA consulta con GROUP BY (antes eran 6 COUNT, uno por mes).
        historico_membresias = _historico_membresias_6m(db, tenant_id)

        # --- 15b. HISTORICO INGRESOS 6 MESES (desde transacciones_financieras) ---
        # FIX S12: antes hardcodeado [] con comentario desactualizado ("no existe
        # tabla de transacciones"). La tabla SI existe y es la misma fuente que
        # ingresos_mes: se agrupa por mes (ingreso - egreso) los ultimos 6 meses.
        # UNA consulta con GROUP BY (antes eran 12: 2 SUM por cada mes).
        historico_ingresos = _historico_ingresos_6m(db, tenant_id)

        # --- RESPUESTA COMPLETA ---
        result = {
            # Membresías VENDIDAS del mes (detalle para el modal/lista): filas de
            # `transacciones_financieras` ingreso/membresía reales (definición
            # ÚNICA `metricas_service.membresias_vendidas`, misma del Dashboard).
            "suscripcionesMes": suscripciones_mes,
            "totalSuscripcionesMes": ventas_mes["n"],
            # Suscripciones comerciales del período SIN transacción de membresía
            # (cargas manuales sin cobro): línea APARTE, nunca suma al total.
            "cargasSinCobro": cargas_sin_cobro_mes,
            # Ranking de planes de membresía del mes (misma función que el
            # detalle): la suma de `altas` es `totalSuscripcionesMes`.
            "planesMasVendidos": planes_mas_vendidos,
            # Membresía / Clientes
            "alumnosActivos": alumnos_activos,
            "nuevosAlumnosMes": nuevos_alumnos_mes,
            "migradosAlumnosMes": migrados_alumnos_mes,
            "alumnosCreadosMes": resumen_nuevos["total"],
            # Cancelaciones: MISMA cifra y desglose que KPIs
            # (`listar_cancelaciones`). `cancelacionesMes` sigue con el mismo
            # nombre, pero ahora son reservas canceladas de clases realizadas,
            # no planes vencidos.
            "cancelacionesMes": cancelaciones_mes,
            "cancelacionesDetalle": cancelaciones_detalle,
            # Compatibilidad: la clave vieja se conserva VACÍA para un cliente
            # viejo que aún la lea; el detalle real vive en `cancelacionesDetalle`.
            "planesVencidosMes": [],
            "retencion": retencion,  # None si la base no alcanza el minimo
            "tieneDatosRetencion": retencion is not None,
            # Transparencia: base usada y umbral, para explicar el "sin dato".
            "alumnosActivosHace30": base_retencion,
            "retencionBaseMinima": metricas.MIN_BASE_RETENCION,
            # Churn = 100 - retencion (misma cohorte/periodo, metricas_service).
            # None si la base no alcanza el minimo (no se inventa un numero).
            "churnMensual": metricas.churn_desde_retencion(retencion),

            # Ingresos
            "mrr": mrr,
            "mrrEstimado": mrr_estimado,
            "mrr_estimado": mrr_estimado,
            "ingresoMensual": ingresos_mes,
            "ingresoMesAnterior": ingresos_mes_ant,
            # Bruto del Bazar del mes (pedidos cobrados), en su propio campo: el
            # ingresoMensual es NETO de transacciones y no lo contiene.
            "ventasBazar": bazar_mes["monto"],
            "ventasBazarPedidos": bazar_mes["pedidos"],
            "ventasBazarMesAnterior": bazar_mes_ant,
            "ventasBazarMesAnteriorPedidos": bazar_mes_ant_det["pedidos"],
            # None si el mes anterior no vendió nada (no hay base comparable).
            "ventasBazarVariacion": bazar_variacion,
            "arpu": arpu,
            "crecimientoMensual": crecimiento_mom,  # None si no hay base comparable

            # Ocupación / asistencia
            "clasesImpartidas": clases_impartidas,
            # Ocupación = asistencias confirmadas / cupo. None = "Sin datos".
            "asistenciaPromedio": ocupacion_promedio,
            "tieneDatosOcupacion": ocupacion_promedio is not None,
            # Indicador independiente: reservas confirmadas / cupo. NO es
            # asistencia real; None si no hay clases con cupo.
            "reservasSobreCupo": reservas_sobre_cupo,
            "ocupacionDetalle": {
                **ocupacion_detalle,
                "etiqueta_base": (
                    f"Calculado con las {ocupacion_detalle['clases_con_asistencia']} "
                    f"clases con asistencia marcada de {ocupacion_detalle['clases']} "
                    "realizadas"
                ),
            },
            "ocupacionPorDisciplina": ocupacion_por_disciplina,
            # Conteo (no ratio) de las disciplinas sin tope del mes elegido.
            "reservasSinCupo": reservas_sin_cupo,
            # Coaches
            "clasesPorCoach": clases_por_coach,
            "coberturasEmergencia": coberturas_mes,

            # Planes

            # Histórico para gráficos
            "historicoMembresias": historico_membresias,
            "historicoIngresos": historico_ingresos,
        }
        return result

    except Exception as e:
        # Igual que en /monthly-sales: traceback al log, mensaje generico al cliente.
        logger.error("reportes/ tenant=%s: %s", tenant_id, e, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="Error al calcular los KPIs. El detalle quedo en los logs del servidor."
        )


MESES = ['Ene', 'Feb', 'Mar', 'Abr', 'May', 'Jun',
         'Jul', 'Ago', 'Sep', 'Oct', 'Nov', 'Dic']
