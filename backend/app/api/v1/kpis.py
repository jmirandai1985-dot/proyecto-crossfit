"""Endpoints de KPIs / Data Marts (BI) para el panel admin.

Consumen las tablas analíticas (daily_kpis, monthly_kpis, predictions_churn,
predictions_forecast) + `churn_gestion` (dato de NEGOCIO: la gestión del riesgo
vive en tabla propia para que el full refresh de la data mart no la borre).

Todos filtran por `tenant_id` del token JWT (nunca por query/body).
"""
import calendar
import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import or_, text as sql_text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.core.dependencies import get_current_admin, require_bi_desbloqueada
from app.core.estados import dia_chile       # el DÍA de Chile (no el de la sesión de Postgres)
from app.models.churn_gestion import ChurnGestion
from app.models.daily_kpis import DailyKpi
from app.models.monthly_kpis import MonthlyKpi
from app.models.notificacion_enviada import NotificacionEnviada
from app.models.predictions_churn import PredictionsChurn
from app.models.predictions_forecast import PredictionsForecast
from app.models.segmentacion_alumno import SegmentacionAlumno
from app.models.usuario import Usuario
from app.services.clases_service import (sql_clase_ejecutada,
                                         sql_clase_realizada)
from app.services import churn_service
from app.services import plan_vencimiento
from app.services import alumnos_nuevos as alumnos_svc
# Regla ÚNICA de "alumno con plan de prueba vigente" (la misma del chip "En prueba" del
# padrón de Alumnos): marca `en_prueba` en cada fila del churn en UNA consulta por lote.
from app.services.prueba_vigente import ids_con_prueba_vigente
# Base ÚNICA de "alumno activo": la tarjeta Alumnos activos y el riesgo tienen
# que salir de la MISMA foto, o el riesgo podría superar a los activos.
from app.services.dashboard_admin import ids_alumnos_activos, listar_alumnos_activos
# Del cobro de una transacción a su medio de pago y "cargado por" (vínculo y etiquetas
# reutilizados de "Pagos del día" y del historial del alumno, una sola definición).
from app.services.cobros_transacciones import (
    cobro_de_fila,
    cobros_de_transacciones,
)
# Resolvedor ÚNICO de "Medio de pago" y "Cargado por" (el mismo de "Pagos del
# día"): lo usa también la fila del Bazar, que no viene de una transacción.
from app.services.pagos_del_dia import medio_y_cargado_por
from app.services.metricas_service import (MIN_BASE_RETENCION,
                                           aporte_mensual_clp,
                                           cargas_sin_cobro,
                                           ingresos_brutos,
                                           ingresos_categoria, ingresos_netos,
                                           membresias_vendidas,
                                           mrr as mrr_metrica,
                                           mrr_estimado as mrr_estimado_metrica,
                                           asistencia_real_detalle,
                                           ocupacion_detalle,
                                           ocupacion_promedio,
                                           redondear_monto_clp,
                                           reservas_sobre_cupo,
                                           sql_cte_tx_plan_membresia,
                                           sql_mrr_confirmada,
                                           sql_origen_movimiento,
                                           sql_plan_no_prueba, sql_usuario_real,
                                           sql_transaccion_real, ventas_bazar)
# El embudo prueba→plan y la asistencia real del MES EN CURSO se calculan con las MISMAS
# funciones que usa el job BI para publicar `monthly_kpis` (una sola definición de cada
# métrica, sin duplicar SQL en el endpoint que lee el Dashboard).
from app.api.v1.kpis_populate import (calcular_actividad_mes,
                                      calcular_asistencia_mes,
                                      calcular_embudo_conversion,
                                      listar_cancelaciones,
                                      listar_cohorte_prueba)
from shared.estados import (ESTADOS_USUARIO_SIN_MRR, lista_sql_pago_bazar,
                            sql_fecha_en_chile, sql_plan_comercial,
                            sql_suscripcion_vigente)
# La asistencia REAL del panel (`reservas.asistio` sobre la fecha de la clase): UNA sola definición
# para el churn servido en vivo y para las dos consultas crudas de BI (`sql_cte_asistencias()`).
from app.services.asistencia_real import (asistencias_entre_por_alumno, sql_cte_asistencias,
                                          ultima_asistencia_por_alumno)
from app.services.auditoria_service import registrar_auditoria
from app.services.bloqueo_bi import estado_bi_tenant
from app.utils.busqueda import columna_normalizada, normalizar
from app.utils.santiago import fecha_chile, hoy_santiago

router = APIRouter(prefix="/api/v1/kpis", tags=["KPIs"])

# ── Bloques de la pestaña BI ─────────────────────────────────────────────────
# Días por mes promedio (365.25 / 12): base para pasar días a meses en la vida
# promedio de un alumno (insumo del LTV).
DIAS_POR_MES = 30.44

# ── Gestión del riesgo de abandono (dato de negocio en `churn_gestion`) ──────
# Un alumno SIN fila en churn_gestion se considera PENDIENTE (no se crea fila
# hasta que un admin lo gestione con el PUT).
ESTADO_GESTION_DEFAULT = "PENDIENTE"


class EstadoGestionUpdate(BaseModel):
    """Body del PUT: un label inválido responde 422 (validación de Pydantic)."""

    estado_gestion: Literal["PENDIENTE", "CONTACTADO", "RECUPERADO"]


def _gestion_por_alumno(db: Session, tenant_id: int, ids: list) -> dict:
    """{usuario_id: estado_gestion} de los alumnos que YA tienen fila."""
    if not ids:
        return {}
    filas = db.query(ChurnGestion).filter(
        ChurnGestion.tenant_id == tenant_id,
        ChurnGestion.usuario_id.in_(ids),
    ).all()
    return {g.usuario_id: g.estado_gestion for g in filas}


def _ultimo_contacto_por_alumno(db: Session, tenant_id: int, ids: list) -> dict:
    """{usuario_id: {tipo, fecha, hace_dias}} del último correo ENVIADO.

    Una sola query (ORDER BY desc + "el primero gana"), sin N+1. Los correos
    automáticos de retención quedan registrados en `notificaciones_enviadas`.

    ⚠️ NO se filtra por `notificaciones_enviadas.tenant_id`: ese campo quedó
    NULL en los envíos del scheduler (el registro de envío no lo setea) y
    filtrarlo escondería TODAS las filas. `ids` ya viene scopeado al tenant
    (son los `usuario_id` de `predictions_churn` del token) y un usuario
    pertenece a un solo tenant, así que el filtro por alumno_id alcanza.
    """
    if not ids:
        return {}
    recientes = db.query(NotificacionEnviada).filter(
        NotificacionEnviada.alumno_id.in_(ids),
        NotificacionEnviada.estado == "enviado",
    ).order_by(
        NotificacionEnviada.alumno_id,
        NotificacionEnviada.fecha_envio.desc(),
        NotificacionEnviada.id.desc(),
    ).all()

    ultimo = {}
    for n in recientes:
        ultimo.setdefault(n.alumno_id, n)   # el 1º de cada alumno = el más reciente

    hoy = hoy_santiago()
    # El DÍA del envío es el de CHILE (`fecha_chile`): `fecha_envio` es `timestamptz` y su
    # `.date()` sale en la TZ del proceso (UTC), así que un correo enviado entre las 21:00 y
    # las 23:59 CLT aparecía con un día de más en "hace X días".
    salida = {}
    for uid, n in ultimo.items():
        dia = fecha_chile(n.fecha_envio)
        if dia is None:
            continue
        salida[uid] = {
            "tipo": n.tipo,
            "fecha": dia.isoformat(),
            "hace_dias": (hoy - dia).days,
        }
    return salida


def _arquetipo_por_alumno(db: Session, tenant_id: int, ids: list) -> dict:
    """{usuario_id: {arquetipo, cluster_id, perfil, modelo_fecha}} de la segmentación.

    Una sola query (sin N+1), mismo patrón que `_ultimo_contacto_por_alumno`.
    `segmentacion_alumnos` es un full refresh: un alumno tiene 1 fila o NINGUNA
    (si el reentrenamiento todavía no corrió) -> .get() devuelve None y el panel
    lo muestra como "Sin segmentar". Un `perfil_json` corrupto no rompe la fila:
    la etiqueta es lo importante.
    """
    if not ids:
        return {}
    filas = db.query(SegmentacionAlumno).filter(
        SegmentacionAlumno.tenant_id == tenant_id,
        SegmentacionAlumno.usuario_id.in_(ids),
    ).all()
    salida = {}
    for f in filas:
        perfil = None
        if f.perfil_json:
            try:
                perfil = json.loads(f.perfil_json)
            except (TypeError, ValueError):
                perfil = None
        salida[f.usuario_id] = {
            "arquetipo": f.arquetipo,
            "cluster_id": f.cluster_id,
            "perfil": perfil,
            "modelo_fecha": (f.modelo_fecha.isoformat()
                             if f.modelo_fecha else None),
        }
    return salida


def _situacion_en_vivo(db: Session, predicciones: list, dias_plan: dict,
                       dias_inactivo: dict, hoy: date | None = None,
                       historial: dict | None = None) -> dict:
    """{usuario_id: {...}} de la SITUACIÓN 100% en vivo (motivo, recomendación y fecha de
    próxima renovación de HOY). El snapshot del modelo (`predictions_churn`) sólo aporta el
    riesgo, la probabilidad y el arquetipo.

    La recomendación y la fecha de próxima renovación se RECALCULAN acá con la MISMA regla que
    el populate y el recálculo por alumno (`churn_service.recomendacion_churn`), para que la
    pantalla nunca muestre una recomendación vieja. `desactualizada=True` avisa que el snapshot
    guardaba otra recomendación (o fecha) que la que HOY corresponde: lo usa el GET para encolar
    el recálculo de ese alumno.
    """
    ids = [p.usuario_id for p in predicciones]
    if not ids:
        return {}
    hoy = hoy or hoy_santiago()
    tenant_id = predicciones[0].tenant_id
    asis_30 = _asistencias_ventana_por_alumno(db, tenant_id, ids, 30)
    asis_90 = _asistencias_ventana_por_alumno(db, tenant_id, ids, 90)
    psu = churn_service.plan_sin_usar_lote(db, tenant_id, ids, hoy)

    salida = {}
    for p in predicciones:
        uid = p.usuario_id
        dias_para_vencer = dias_plan.get(uid)
        recomendacion, codigo = churn_service.recomendacion_churn(
            p.riesgo_nivel, dias_para_vencer is not None, dias_para_vencer,
            asis_30.get(uid, 0), asis_90.get(uid, 0),
            es_plan_sin_usar=uid in psu)
        fecha_renov = (hoy + timedelta(days=dias_para_vencer)
                       if dias_para_vencer is not None else None)
        # El snapshot quedó viejo si la recomendación guardada (o la fecha de renovación) difiere
        # de la de HOY: el panel lo marca y el GET encola el recálculo de ese alumno.
        desactualizada = (
            p.recomendacion_codigo != codigo
            or p.fecha_proxima_renovacion != fecha_renov)
        salida[uid] = {
            "motivo": plan_vencimiento.motivo_situacion(
                dias_inactivo.get(uid), dias_para_vencer,
                tiene_historial=(historial or {}).get(uid, True)),
            # Días sin asistir de HOY: la pantalla de Fidelización filtra por este
            # número (p. ej. `?filtro=sin_actividad`) sin tener que parsear el motivo.
            "dias_inactivo": dias_inactivo.get(uid),
            # False = nunca asistió. La tarjeta "sin actividad > 7 días" sólo cuenta
            # alumnos con historial, así el número y la lista usan el mismo criterio.
            "tiene_historial": (historial or {}).get(uid),
            "recomendacion": recomendacion,
            "recomendacion_codigo": codigo,
            "fecha_proxima_renovacion": fecha_renov,
            "desactualizada": desactualizada,
        }
    return salida


def _marcar_activos(predicciones: list, ids_activos: set) -> list:
    """Agrega `activo=True/False` a cada fila del churn.

    La base de activos es la MISMA de la tarjeta "Alumnos activos"
    (`dashboard_admin.ids_alumnos_activos`). El frontend usa este campo para el
    filtro "Solo activos" y así la lista no puede incluir a alguien que no esté
    en el contador.
    """
    for fila in predicciones:
        fila["activo"] = fila.get("usuario_id") in ids_activos
    return predicciones


def _marcar_en_prueba(db: Session, tenant_id: int, predicciones: list) -> list:
    """Agrega `en_prueba=True/False` a cada fila del churn (UNA consulta por lote).

    La regla es la MISMA del chip "En prueba" del padrón de Alumnos
    (`services.prueba_vigente.ids_con_prueba_vigente`): suscripción activa de un plan de
    prueba (`Plan.nombre == "Prueba"`) no vencida en día de Chile, filtrada por el tenant
    del token. NO usa `usuarios.es_prueba` (eso marca cuentas del equipo).

    El front la usa en la columna "Arquetipo": un alumno sin arquetipo del modelo que está
    en prueba se muestra como "En prueba" en vez de "Sin segmentar".
    """
    ids = [fila.get("usuario_id") for fila in predicciones]
    con_prueba = ids_con_prueba_vigente(db, tenant_id, ids)
    for fila in predicciones:
        fila["en_prueba"] = fila.get("usuario_id") in con_prueba
    return predicciones


def _usuario_id_de(fila):
    """`usuario_id` de una fila del churn, sea predicción o tupla del query."""
    if hasattr(fila, "usuario_id"):
        return fila.usuario_id
    return fila[0].usuario_id


def _filtrar_solo_activos(predicciones: list, ids_activos: set) -> list:
    """Predicciones cuyo alumno pertenece a la base de activos.

    PURA: la usan el endpoint (`solo_activos=true`) y su test aislado. No toca
    la base ni duplica la regla de activos: recibe los IDs ya calculados por
    `ids_alumnos_activos()`. Acepta tanto filas de predicción como las tuplas
    `(PredictionsChurn, nombre, correo)` que devuelve el query.
    """
    return [p for p in predicciones if _usuario_id_de(p) in ids_activos]


def _fila_churn(p, nombre, correo, estado_gestion, ultimo_contacto,
                arquetipo=None, situacion=None) -> dict:
    """Formato de fila que consume el frontend (GET y PUT responden igual).

    El estado del MODELO (probabilidad/riesgo/arquetipo) viene del snapshot `predictions_churn`;
    la SITUACIÓN (motivo, recomendación y fecha de próxima renovación) viene de `situacion`,
    calculada 100% EN VIVO por `_situacion_en_vivo`. `desactualizada` avisa que el snapshot quedó
    viejo respecto de la situación de hoy (el GET, entonces, encola el recálculo del alumno).
    """
    situacion = situacion or {}
    return {
        "usuario_id": p.usuario_id,
        "alumno_nombre": nombre,
        "alumno_correo": correo,
        "probabilidad_churn": float(p.probabilidad_churn),
        "riesgo_nivel": p.riesgo_nivel,
        "motivo": situacion.get("motivo"),
        # Días sin asistir de HOY (calculados en vivo). Fidelización los usa para
        # el filtro `sin_actividad`; `None` sólo si no hay fecha de referencia.
        "dias_inactivo": situacion.get("dias_inactivo"),
        # False = nunca asistió; None = backend sin el dato (compatibilidad).
        "tiene_historial": situacion.get("tiene_historial"),
        "recomendacion": situacion.get("recomendacion"),
        "recomendacion_codigo": situacion.get("recomendacion_codigo"),
        "estado_gestion": estado_gestion,
        "arquetipo": arquetipo,
        "fecha_proxima_renovacion": situacion.get("fecha_proxima_renovacion"),
        "desactualizada": situacion.get("desactualizada", False),
        "ultimo_contacto_automatico": ultimo_contacto,
        # Cuándo se calculó el MODELO (snapshot): el panel lo muestra junto a Riesgo y Arquetipo
        # para no confundirlo con la SITUACIÓN (que es de hoy, calculada en vivo).
        "riesgo_calculado_en": (p.created_at.isoformat() if p.created_at else None),
        "arquetipo_calculado_en": (arquetipo.get("modelo_fecha")
                                   if isinstance(arquetipo, dict) else None),
    }


# ── Insights automáticos (resumen ejecutivo del churn) ───────────────────────
# Pool fijo de reglas DETERMINISTAS (sin NLP ni modelos nuevos): agrupan datos
# que el data mart ya tiene y devuelven 1-2 frases accionables. Se incluyen las
# métricas que originan cada frase (auditable) y, si nada supera las guardas,
# un mensaje neutral.
INSIGHT_NEUTRAL = "Sin alertas relevantes esta semana."

# Buckets de inactividad (días sin asistir) para la concentración del crítico.
INSIGHT_BUCKETS = (
    (0, 30, "0-30", "hasta 1 mes"),
    (31, 60, "31-60", "entre 1 y 2 meses"),
    (61, 90, "61-90", "entre 2 y 3 meses"),
    (91, None, "+90", "más de 3 meses"),
)
# Guardas: sin estos mínimos el dato no es representativo (evita "insights"
# construidos sobre 1-2 alumnos).
INSIGHT_MIN_CRITICOS = 3
INSIGHT_MIN_PCT = 40


def _dias_inactividad_por_alumno(db: Session, tenant_id: int, ids: list,
                                con_historial: bool = False):
    """{usuario_id: días sin asistir} con 2 consultas agregadas (sin N+1).

    Misma fórmula que `kpis_populate._dias_inactividad` y `ml.features`: días desde la última
    asistencia REAL (`asistencia_real`: `reservas.asistio` sobre la fecha de la clase, no la tabla
    histórica `asistencias`) y, si nunca asistió, desde el registro del alumno.

    `con_historial=True` devuelve `(dias, {usuario_id: asistió_alguna_vez})`. Lo usa el GET
    de churn para publicar `tiene_historial` sin una consulta extra: la tarjeta
    "sin actividad > 7 días" sólo debe contar a quien tiene historial real.
    """
    if not ids:
        return ({}, {}) if con_historial else {}
    ultimas = ultima_asistencia_por_alumno(db, tenant_id, ids)
    altas = dict(db.query(Usuario.id, dia_chile(Usuario.created_at)).filter(
        Usuario.tenant_id == tenant_id,
        Usuario.id.in_(ids),
    ).all())

    hoy = hoy_santiago()
    dias = {}
    for uid in ids:
        referencia = ultimas.get(uid) or altas.get(uid)
        if referencia is not None:
            dias[uid] = max(0, (hoy - referencia).days)
    if con_historial:
        return dias, {uid: uid in ultimas for uid in ids}
    return dias


def _asistencias_ventana_por_alumno(db: Session, tenant_id: int, ids: list,
                                    dias: int) -> dict:
    """{usuario_id: nº de asistencias} en los últimos `dias` (UNA query agregada, sin N+1).

    Misma ventana que `churn_service._conteos` y MISMA fuente (`asistencia_real`: la asistencia
    REAL, entre `hoy - dias` y HOY en días de Chile): alimenta la detección de "caída reciente"
    de la recomendación servida en vivo, que no puede decir algo distinto del churn.
    """
    hoy = hoy_santiago()
    return asistencias_entre_por_alumno(db, tenant_id, ids, hoy - timedelta(days=dias), hoy)


def _generar_insight(filas: list, dias_por_alumno: dict) -> dict:
    """Resumen ejecutivo (1-2 frases) con reglas deterministas.

    `filas`: filas ya armadas por `_fila_churn` (usa riesgo_nivel y
    fecha_proxima_renovacion). `dias_por_alumno`: ver _dias_inactividad_por_alumno.

    Reglas (en orden; se agrega la frase sólo si pasa su guarda):
      A. concentracion_critico: dónde se concentra el riesgo CRITICO por rango de
         inactividad (requiere >= 3 críticos con dato y un bucket top >= 40%).
      B. riesgo_con_plan: cuántos ALTO/CRITICO tienen plan vigente y cuántos
         vencen en <= 7 días (basta con 1).
    Sin reglas activas -> mensaje neutral.
    """
    mensajes, reglas = [], []
    criticos = [f for f in filas if f.get("riesgo_nivel") == "CRITICO"]

    # ── Métricas base (siempre, para que el payload sea auditable) ──
    buckets = {clave: 0 for _lo, _hi, clave, _txt in INSIGHT_BUCKETS}
    conocidos = 0
    for f in criticos:
        dias = dias_por_alumno.get(f["usuario_id"])
        if dias is None:
            continue
        conocidos += 1
        for lo, hi, clave, _txt in INSIGHT_BUCKETS:
            if dias >= lo and (hi is None or dias <= hi):
                buckets[clave] += 1
                break

    con_plan = [f for f in filas
                if f.get("riesgo_nivel") in ("ALTO", "CRITICO")
                and f.get("fecha_proxima_renovacion")]
    limite = hoy_santiago() + timedelta(days=7)
    vencen = [f for f in con_plan if f["fecha_proxima_renovacion"] <= limite]

    metricas = {
        "criticos": len(criticos),
        "criticos_con_dato": conocidos,
        "buckets": buckets,
        "alto_critico_con_plan": len(con_plan),
        "vencen_7d": len(vencen),
    }

    # ── A) Concentración del riesgo crítico por inactividad ──
    if conocidos >= INSIGHT_MIN_CRITICOS:
        # Desempate determinista: más alumnos y, si empatan, el rango mayor.
        orden = [b[2] for b in INSIGHT_BUCKETS]
        top_clave, top_n = max(
            buckets.items(), key=lambda kv: (kv[1], orden.index(kv[0])))
        pct = round(top_n / conocidos * 100)
        metricas["top_bucket"] = top_clave
        metricas["top_pct"] = pct
        if top_n > 0 and pct >= INSIGHT_MIN_PCT:
            rango_txt = next(t for _lo, _hi, c, t in INSIGHT_BUCKETS
                             if c == top_clave)
            mensajes.append(
                f"El {pct}% del riesgo crítico ({top_n} de {conocidos}) "
                f"lleva {rango_txt} sin asistir.")
            reglas.append("concentracion_critico")

    # ── B) Riesgo alto/crítico con plan vigente ──
    if con_plan:
        n, m = len(con_plan), len(vencen)
        texto = (f"Hay {n} {'alumno' if n == 1 else 'alumnos'} con plan activo "
                 f"y riesgo alto o crítico")
        if vencen:
            texto += (f": {m} {'vence' if m == 1 else 'vencen'} en 7 días o "
                      f"menos — conviene revisarlos antes de que venza el plan.")
        else:
            texto += " — conviene revisarlos antes de que venza su plan."
        mensajes.append(texto)
        reglas.append("riesgo_con_plan")

    if not mensajes:
        mensajes = [INSIGHT_NEUTRAL]

    return {"mensajes": mensajes, "reglas": reglas, "metricas": metricas}


# ── 1) GET /api/v1/kpis/diario (pestaña DIARIA) ──────────────────────────────
# ── 0) GET /api/v1/kpis/estado-bi (bloqueo de Inteligencia de Negocio) ──────
# Existe para que el frontend pueda consultar el estado SIN provocar el 423:
# si la pestaña BI está bloqueada, se muestra el panel con la fecha en vez de
# disparar los endpoints (que responderían 423).
@router.get("/estado-bi")
def get_estado_bi(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Estado del bloqueo de BI del tenant: bloqueada, fecha y motivo.

    - `motivo='sin_activaciones'` -> todavía no se activó ningún alumno del
      padrón (no hay fecha de desbloqueo).
    - `motivo='ventana_minima_datos'` -> hay fecha y aún no se cumplen los 6
      meses.
    - `bloqueada=false` -> la pestaña está disponible (`desbloquea_en` queda
      como la fecha en que se habilitó).
    """
    return estado_bi_tenant(db, current_user["tenant_id"])


# Orígenes que SÍ cuentan como "alumno nuevo" en los KPIs. 'migracion' NO cuenta.
# La definición ÚNICA vive en `services.alumnos_nuevos` (la comparten Diario,
# Mensual, /mes-en-curso y el Dashboard).
ORIGENES_NUEVO_KPI = alumnos_svc.ORIGENES_NUEVO_KPI


def _resumen_nuevos_mes(db: Session, tenant_id: int, year: int, month: int) -> dict:
    """`{nuevos, migrados, total}` del mes calendario (días de Chile)."""
    inicio = date(year, month, 1)
    fin = inicio + timedelta(days=calendar.monthrange(year, month)[1])
    return alumnos_svc.resumen_alumnos_nuevos(db, tenant_id, inicio, fin)


def _alumnos_nuevos_por_origen(db: Session, tenant_id: int,
                               desde: date, hasta: date) -> dict:
    """Alumnos NUEVOS por origen en [desde, hasta) (días de Chile), aislado por box.

    Delega en `services.alumnos_nuevos.contar_por_origen` (una sola definición,
    excluye cuentas `es_prueba`; 'migracion' NO cuenta). Devuelve SIEMPRE las
    cuatro claves (0 si no hay) para que la tarjeta no invente defaults.
    """
    return alumnos_svc.contar_por_origen(db, tenant_id, desde, hasta)


@router.get("/diario")
def get_kpis_diario(
    fecha: date = Query(None, description="Fecha específica (YYYY-MM-DD); default: hoy"),
    # El ROL se valida antes de pedir la sesión: un alumno recibe 403 sin abrir conexión.
    current_user: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """KPIs del día para la pestaña DIARIA."""
    tenant_id = current_user["tenant_id"]
    if not fecha:
        fecha = hoy_santiago()

    kpi = db.query(DailyKpi).filter(
        DailyKpi.tenant_id == tenant_id,
        DailyKpi.fecha == fecha,
    ).first()
    if not kpi:
        raise HTTPException(status_code=404, detail="KPI diario no encontrado")

    resumen_nuevos = alumnos_svc.resumen_alumnos_nuevos(
        db, tenant_id, fecha, fecha + timedelta(days=1))
    oc_detalle = ocupacion_detalle(db, tenant_id, fecha, fecha)
    ocupacion = None
    if oc_detalle["pct"] is not None:
        ocupacion = (float(kpi.ocupacion_promedio)
                     if kpi.ocupacion_promedio is not None
                     else oc_detalle["pct"])
    return {
        "fecha": kpi.fecha,
        "alumnos_activos": kpi.alumnos_activos,
        "alumnos_nuevos": resumen_nuevos["nuevos"],
        "alumnos_migrados": resumen_nuevos["migrados"],
        # Histórico: valor guardado en `daily_kpis` (no se recalcula ni reescribe).
        "clases_ejecutadas": kpi.clases_ejecutadas,
        "asistentes_totales": kpi.asistentes_totales,
        # NULL = "Sin datos" (no hay clases con asistencia marcada); la base viaja siempre.
        "ocupacion_promedio": ocupacion,
        "ocupacion_detalle": oc_detalle,
        "clases_realizadas": oc_detalle["clases"],
        "clases_con_asistencia": oc_detalle["clases_con_asistencia"],
        "ingresos_membresia": float(kpi.ingresos_membresia),
        "ingresos_bazar": float(kpi.ingresos_bazar),
        "ingresos_total": float(kpi.ingresos_total),
        "reservas_confirmadas": kpi.reservas_confirmadas,
        "cancellaciones": kpi.cancellaciones,
        # Alumnos nuevos por origen del DÍA (dato crudo, aislado por box).
        "alumnos_nuevos_por_origen": _alumnos_nuevos_por_origen(
            db, tenant_id, fecha, fecha + timedelta(days=1)),
    }


# ── 2) GET /api/v1/kpis/mensual (pestaña MENSUAL) ────────────────────────────
@router.get("/mensual")
def get_kpis_mensual(
    year: int = Query(..., description="Año (YYYY)"),
    month: int = Query(..., description="Mes (1-12)"),
    current_user: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """KPIs del mes para la pestaña MENSUAL."""
    tenant_id = current_user["tenant_id"]

    kpi = db.query(MonthlyKpi).filter(
        MonthlyKpi.tenant_id == tenant_id,
        MonthlyKpi.year == year,
        MonthlyKpi.month == month,
    ).first()
    if not kpi:
        raise HTTPException(status_code=404, detail="KPI mensual no encontrado")

    inicio_mes = date(kpi.year, kpi.month, 1)
    fin_mes = inicio_mes + timedelta(
        days=calendar.monthrange(kpi.year, kpi.month)[1] - 1)
    oc_detalle = ocupacion_detalle(db, tenant_id, inicio_mes, fin_mes)
    ocupacion = None
    if oc_detalle["pct"] is not None:
        ocupacion = (float(kpi.ocupacion_promedio)
                     if kpi.ocupacion_promedio is not None
                     else oc_detalle["pct"])

    return {
        "year": kpi.year,
        "month": kpi.month,
        "alumnos_prueba": kpi.alumnos_prueba,
        "alumnos_clase_prueba_ejecutada": kpi.alumnos_clase_prueba_ejecutada,
        "alumnos_plan_comprado": kpi.alumnos_plan_comprado,
        "conversion_rate": (float(kpi.conversion_rate)
                            if kpi.conversion_rate is not None else None),
        "alumnos_activos_inicio": kpi.alumnos_activos_inicio,
        "alumnos_baja": kpi.alumnos_baja,
        # `churn_rate` es NULLABLE a propósito (migración 027): None = la cohorte
        # del mes no tiene base mínima y NO se publica retención; es un "sin dato",
        # no un 0% de churn real. Antes se hacía `float(kpi.churn_rate)` y el mes
        # con la columna en NULL respondía HTTP 500 (TypeError): la pestaña Mensual
        # lo descartaba y mostraba "Sin datos para el período" aunque el mes
        # existiera. La UI ya sabe mostrar "—" para null.
        "churn_rate": float(kpi.churn_rate) if kpi.churn_rate is not None else None,
        "mrr": float(kpi.mrr),
        "ingresos_total": float(kpi.ingresos_total),
        # Ventas del Bazar del mes (pedidos cobrados): MISMA definición que Reportes y el
        # historial del alumno (`metricas_service.ventas_bazar`). Se publica aparte del MRR
        # porque no es ingreso recurrente. Migración 045.
        "ingresos_bazar": float(kpi.ingresos_bazar),
        # Migración 105: NULL = "Sin datos".
        "asistencia_promedio": (float(kpi.asistencia_promedio)
                                if kpi.asistencia_promedio is not None else None),
        "frecuencia_semanal": float(kpi.frecuencia_semanal),
        # NULL = "Sin datos" (no hay clases con asistencia marcada); la base viaja siempre.
        "ocupacion_promedio": ocupacion,
        "ocupacion_detalle": oc_detalle,
        "clases_realizadas": oc_detalle["clases"],
        "clases_con_asistencia": oc_detalle["clases_con_asistencia"],
        # Alumnos NUEVOS/MIGRADOS del mes (decisión 4, misma función compartida).
        "alumnos_nuevos": _resumen_nuevos_mes(db, tenant_id, year, month)["nuevos"],
        "alumnos_migrados": _resumen_nuevos_mes(db, tenant_id, year, month)["migrados"],
        # Alumnos nuevos por origen del MES (dato crudo, aislado por box).
        "alumnos_nuevos_por_origen": _alumnos_nuevos_por_origen(
            db, tenant_id, date(year, month, 1),
            date(year, month, 1) + timedelta(
                days=calendar.monthrange(year, month)[1])),
        # Fecha en que se calculó la foto guardada (monthly_kpis.updated_at): la
        # tarjeta muestra "Calculado el ..." para no confundir el snapshot con vivo.
        "actualizado_en": (kpi.updated_at.isoformat()
                           if kpi.updated_at else None),
    }


# ── 2b) GET /api/v1/kpis/mensual/periodos (selector de la pestaña MENSUAL) ───
@router.get("/mensual/periodos")
def get_kpis_mensual_periodos(
    current_user: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Meses del tenant que tienen fila en `monthly_kpis`, con su `default`.

    POR QUÉ EXISTE: la pestaña Mensual pedía a ciegas los últimos 6 meses; los
    meses sin fila responden 404 y la UI los descartaba, así que mostraba "Sin
    datos para el período" aunque SÍ hubiera meses con datos (basta que estén
    fuera de esa ventana, o que el único mes con fila haya fallado). Con esta
    lista la UI pide sólo meses que existen y sabe cuál mostrar por defecto.

    Criterio de los campos (no se recalcula nada acá: es un índice de la tabla):
      - `parcial`: el período es el MES EN CURSO en Chile, así que sus números son
        de un mes a medias (se publican recién al cierre del mes).
      - `default`: el ÚLTIMO MES CERRADO con datos; si no hay ninguno cerrado, el
        más reciente de la lista. Sin filas => null.
      - `actual.tiene_fila`: si el mes en curso ya tiene fila (populate corrido a
        mitad de mes o backfill que incluyó el mes en curso).

    Orden ASCENDENTE por período (más viejo primero): la serie del gráfico se
    arma tomando los últimos N sin reordenar.
    """
    tenant_id = current_user["tenant_id"]
    hoy = hoy_santiago()

    filas = db.query(MonthlyKpi).filter(
        MonthlyKpi.tenant_id == tenant_id,
    ).order_by(MonthlyKpi.year.asc(), MonthlyKpi.month.asc()).all()

    periodos = [{
        "year": f.year,
        "month": f.month,
        "parcial": (f.year, f.month) == (hoy.year, hoy.month),
        "mrr": float(f.mrr),
        "ingresos_total": float(f.ingresos_total),
        "ingresos_bazar": float(f.ingresos_bazar),
        "alumnos_activos_inicio": f.alumnos_activos_inicio,
        "churn_rate": float(f.churn_rate) if f.churn_rate is not None else None,
    } for f in filas]

    mes_actual = (hoy.year, hoy.month)
    cerrados = [p for p in periodos if (p["year"], p["month"]) < mes_actual]
    elegido = cerrados[-1] if cerrados else (periodos[-1] if periodos else None)

    return {
        "hoy": hoy,
        "periodos": periodos,
        "default": ({"year": elegido["year"], "month": elegido["month"],
                     "parcial": elegido["parcial"]} if elegido else None),
        "actual": {"year": hoy.year, "month": hoy.month,
                   "tiene_fila": any(p["parcial"] for p in periodos),
                   "parcial": True},
    }


# ── 2c) GET /api/v1/kpis/mes-en-curso (tarjetas del Dashboard) ─────────────
@router.get("/mes-en-curso")
def get_kpis_mes_en_curso(
    current_user: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """KPIs del MES EN CURSO (hoy en Chile), calculados EN VIVO.

    POR QUÉ EXISTE: las tarjetas "Conversión", "Asistencia real" y "Ocupación" del
    Dashboard admin mostraban el último mes CERRADO de `monthly_kpis` (lo publica el
    job BI al cierre del mes). Ahora muestran el mes en curso, y el mes en curso
    todavía no tiene fila en el data mart: se calcula al leer, con las MISMAS
    funciones del populate (`calcular_embudo_conversion`, `calcular_asistencia_mes`,
    `metricas_service.ocupacion_promedio`). Es un GET: no escribe nada.

    Ventana: del día 1 del mes al DÍA DE HOY en America/Santiago. `asistencia_promedio`
    son las asistencias marcadas sobre las reservas confirmadas de las clases CON
    asistencia marcada del mes (misma definición del BI, sin umbral de cobertura).
    """
    tenant_id = current_user["tenant_id"]
    hoy = hoy_santiago()
    inicio = date(hoy.year, hoy.month, 1)

    embudo = calcular_embudo_conversion(db, tenant_id, inicio, hoy)
    asistencia = calcular_asistencia_mes(db, tenant_id, inicio, hoy)
    ocupacion = ocupacion_promedio(db, tenant_id, inicio, hoy)
    oc_detalle = ocupacion_detalle(db, tenant_id, inicio, hoy)
    actividad = calcular_actividad_mes(db, tenant_id, inicio, hoy)
    ingresos_membresia = ingresos_categoria(db, tenant_id, inicio, hoy, "membresia")
    resumen_nuevos = alumnos_svc.resumen_alumnos_nuevos(
        db, tenant_id, inicio, hoy + timedelta(days=1))

    return {
        "year": hoy.year,
        "month": hoy.month,
        "desde": inicio.isoformat(),
        "hasta": hoy.isoformat(),
        "parcial": True,
        "alumnos_prueba": embudo["alumnos_prueba"],
        "alumnos_clase_prueba_ejecutada": embudo["alumnos_clase_prueba_ejecutada"],
        "alumnos_plan_comprado": embudo["alumnos_plan_comprado"],
        "conversion_rate": embudo["conversion_rate"],
        # Alumnos NUEVOS/MIGRADOS del mes EN CURSO, en vivo (decisión 4).
        "alumnos_nuevos": resumen_nuevos["nuevos"],
        "alumnos_migrados": resumen_nuevos["migrados"],
        "alumnos_nuevos_por_origen": alumnos_svc.contar_por_origen(
            db, tenant_id, inicio, hoy + timedelta(days=1)),
        "asistentes": asistencia["asistentes"],
        "reservas_confirmadas": asistencia["reservas"],
        # Reservas confirmadas de las clases CON asistencia marcada (base de la tasa).
        "reservas_marcadas": asistencia["reservas_marcadas"],
        "clases_realizadas": oc_detalle["clases"],
        "clases_con_asistencia": oc_detalle["clases_con_asistencia"],
        "asistencia_promedio": asistencia["asistencia_promedio"],
        "ocupacion_promedio": ocupacion,
        # Indicador independiente: reservas confirmadas / cupo (NO asistencia).
        "reservas_sobre_cupo": oc_detalle["pct_reservas"],
        "ocupacion_detalle": oc_detalle,
        # Actividad del mes EN VIVO (nuevas tarjetas; función compartida).
        "clases_ejecutadas": actividad["clases_ejecutadas"],
        "cancelaciones": actividad["cancelaciones"],
        "ingresos_membresia": ingresos_membresia,
    }


# ── 2d) GET /api/v1/kpis/estacionalidad (BI: perfil del año) ─────────────────
# Meses CERRADOS con fila en `monthly_kpis` que hacen falta para publicar el
# índice: con menos, cada mes del calendario se observa a lo sumo una vez y el
# "perfil" es el ruido de unos pocos meses, no una estacionalidad.
MESES_MIN_ESTACIONALIDAD = 12
# Rótulos de mes: los MISMOS que usa la pestaña Mensual en el eje de sus gráficos.
MESES_CORTOS = ("ene", "feb", "mar", "abr", "may", "jun",
                "jul", "ago", "sep", "oct", "nov", "dic")


def _indice_estacional(filas: list) -> dict:
    """Índice estacional por mes del calendario: valor del mes / promedio.

    PURA (sin base ni HTTP): recibe `[{"month", "valor"}]` —sólo meses CERRADOS— y
    devuelve SIEMPRE las 12 filas (ene..dic), con `None` en los meses sin
    observaciones: así el gráfico tiene 12 puntos fijos y los huecos SE VEN (no se
    interpolan como si hubiera dato).

    Cómo se calcula:
      1. Se agrupa por mes del calendario (1..12) sobre TODA la historia cargada.
      2. `valor` de cada mes = promedio de sus observaciones (con un año de historia
         es UNA: el valor de ese mes) y `muestras` dice cuántas hay.
      3. `promedio` = promedio de TODAS las observaciones.
      4. `indice` = valor / promedio: 1.00 es un mes igual al promedio del período,
         > 1 un mes fuerte y < 1 un mes flojo. Con promedio 0 el índice es None
         ("sin dato" NO es "0", mismo criterio que `churn_rate`).

    `disponible`: False cuando NINGUNA observación es distinta de 0: sin esta bandera el gráfico
    dibujaría una línea plana en 0 que PARECE un dato. Nació del hallazgo de `alumnos_activos_inicio`
    (venía en 0 en TODOS los meses cerrados porque se contaba con el estado de HOY de la
    suscripción; el cálculo se corrigió el 2026-10-01 —ver `metricas_service.alumnos_vigentes`—) y
    queda como guarda genérica: un box sin historia sigue sin serie.
    """
    por_mes = {m: [] for m in range(1, 13)}
    # Decisión 2026-11-26: la estacionalidad se calcula con los ÚLTIMOS 12 MESES
    # CERRADOS. Antes se usaba TODA la historia cargada: con 13+ meses (un mes del
    # calendario repetido) el promedio global y el valor por mes se mezclaban y la
    # suma de índices dejaba de dar 12. La lista llega en orden cronológico.
    filas = list(filas)[-12:]
    for f in filas:
        valor = f.get("valor")
        if valor is None:
            continue
        por_mes[f["month"]].append(float(valor))

    todas = [v for valores in por_mes.values() for v in valores]
    promedio = (sum(todas) / len(todas)) if todas else None
    disponible = any(v != 0 for v in todas)

    meses = []
    for m in range(1, 13):
        valores = por_mes[m]
        media = (sum(valores) / len(valores)) if valores else None
        meses.append({
            "mes": m,
            "label": MESES_CORTOS[m - 1],
            "valor": round(media, 2) if media is not None else None,
            "muestras": len(valores),
            "indice": (round(media / promedio, 3)
                       if media is not None and promedio and disponible else None),
        })

    return {
        "meses": meses,
        "promedio": round(promedio, 2) if promedio is not None else None,
        "observaciones": len(todas),
        "disponible": disponible,
    }


def _meta_serie(serie: dict) -> dict:
    """Sólo los metadatos de una serie (los 12 meses van en `filas`)."""
    return {k: serie[k] for k in ("promedio", "observaciones", "disponible")}


@router.get("/estacionalidad", dependencies=[Depends(get_current_admin)])
def get_estacionalidad(
    db: Session = Depends(get_db),
    # `get_current_admin` (en el decorador) se resuelve ANTES que esta guarda: un
    # alumno recibe 403 y nunca llega al chequeo del BI.
    # BI exclusivo: 423 mientras dure la ventana de 6 meses desde la 1ª activación.
    current_user: dict = Depends(require_bi_desbloqueada),
):
    """Perfil estacional del box: índice por mes del año (ene..dic) de ingresos y alumnos.

    POR QUÉ EXISTE: el BI ya mostraba el mes a mes (series) y el pronóstico, pero no
    respondía la pregunta con la que se planifican campañas, profes y horarios:
    "¿cuáles son MIS meses fuertes y cuáles los flojos?". El índice estacional pone
    los meses en la MISMA escala (1.00 = promedio del período) aunque ingresos y
    alumnos se midan en unidades distintas: es lo que se mira para adelantar una
    campaña en el mes flojo y reforzar personal en el fuerte.

    Fuente: `monthly_kpis` (meses CERRADOS del tenant). El mes EN CURSO se EXCLUYE
    a propósito: son números de un mes a medias y ensuciarían el perfil (el
    `parcial` lo decide el calendario chileno, no el navegador).

    Honestidad del dato (todo viaja en la respuesta):
      · `suficiente`: sólo con >= `MESES_MIN_ESTACIONALIDAD` (12) meses cerrados;
        con menos, la UI avisa que todavía no hay historia suficiente.
      · `nota_historia`: con 12 meses cada mes del calendario se observa UNA vez,
        así que es el perfil de ESA ventana, no una tendencia de varios años.
      · `alumnos_activos.disponible` + `motivo`: la columna es "alumnos al ABRIR el mes" y se
        calcula con la vigencia EN ESA FECHA (`metricas_service.alumnos_vigentes`: fechas, estado
        y plan comercial), así que un mes cerrado ya no se cae a 0 cuando sus suscripciones vencen
        —ese era el hallazgo del 2026-09-29, corregido el 2026-10-01—. La bandera sigue: si NINGÚN
        mes cargado tiene alumnos, la serie se publica con su valor crudo y marcada como NO
        disponible (no se dibuja una línea plana que parezca un dato). Con la bandera en False
        sobre meses ya cargados, la lectura es "esos meses se calcularon antes del fix": se rehacen
        con el populate (`POST /kpis/populate/monthly?backfill=12`).

    Respuesta: `filas` = 12 filas (ene..dic) con el índice de las dos series, más
    `promedios`, `suficiente`, `meses_con_datos`, `ventana` y `nota_historia`.
    """
    tenant_id = current_user["tenant_id"]
    hoy = hoy_santiago()

    filas_bd = db.query(MonthlyKpi).filter(
        MonthlyKpi.tenant_id == tenant_id,
    ).order_by(MonthlyKpi.year.asc(), MonthlyKpi.month.asc()).all()

    # Sólo meses CERRADOS: el mes en curso no cerró y sus números son parciales.
    cerradas = [f for f in filas_bd
                if (f.year, f.month) != (hoy.year, hoy.month)]
    # Ventana publicada: los ÚLTIMOS 12 meses cerrados (misma decisión que
    # `_indice_estacional`). Así `meses_con_datos`, `ventana` y los índices
    # describen el MISMO conjunto y la suma de índices da 12.
    cerradas = cerradas[-12:]

    ingresos = _indice_estacional(
        [{"month": f.month, "valor": float(f.ingresos_total)} for f in cerradas])
    alumnos = _indice_estacional(
        [{"month": f.month, "valor": f.alumnos_activos_inicio} for f in cerradas])

    suficiente = len(cerradas) >= MESES_MIN_ESTACIONALIDAD
    motivo_alumnos = None if alumnos["disponible"] else (
        "Todavía no hay serie histórica de alumnos con plan comercial: ningún mes cargado tiene "
        "alumnos con un plan comercial vigente al ABRIR el mes, así que la línea no se dibuja "
        "(parecería un dato).")

    return {
        "suficiente": suficiente,
        "minimo_meses": MESES_MIN_ESTACIONALIDAD,
        "meses_con_datos": len(cerradas),
        "ventana": {
            "desde": ({"year": cerradas[0].year, "month": cerradas[0].month}
                      if cerradas else None),
            "hasta": ({"year": cerradas[-1].year, "month": cerradas[-1].month}
                      if cerradas else None),
        },
        "excluye_mes_en_curso": {"year": hoy.year, "month": hoy.month},
        "fuente": "monthly_kpis (meses cerrados)",
        "nota_historia": (
            "Es 1 año de historia: el perfil de ese período (cada mes del año se "
            "mira una sola vez), no una tendencia de varios años."
            if suficiente else
            f"Todavía no hay un año completo: {len(cerradas)} de "
            f"{MESES_MIN_ESTACIONALIDAD} meses cerrados con datos."),
        "ingresos": {
            "etiqueta": "Ingresos del mes (netos)",
            "columna": "monthly_kpis.ingresos_total",
            **_meta_serie(ingresos),
        },
        "alumnos_activos": {
            "etiqueta": "Alumnos con plan comercial (inicio del mes)",
            "columna": "monthly_kpis.alumnos_activos_inicio",
            **_meta_serie(alumnos),
            "motivo": motivo_alumnos,
        },
        "promedios": {"ingresos": ingresos["promedio"],
                      "alumnos_activos": alumnos["promedio"]},
        "filas": [{
            "mes": a["mes"], "label": a["label"], "muestras": a["muestras"],
            "alumnos_activos": a["valor"], "indice_alumnos": a["indice"],
            "ingresos": i["valor"], "indice_ingresos": i["indice"],
        } for a, i in zip(alumnos["meses"], ingresos["meses"])],
    }


# ── 3) GET /api/v1/kpis/churn (BI - CHURN) ───────────────────────────────────
@router.get("/churn")
def get_predictions_churn(
    background_tasks: BackgroundTasks,
    buscar: Optional[str] = Query(
        None, max_length=80,
        description="Filtra la tabla por nombre o correo del alumno (parcial, sin "
                    "distinguir mayúsculas ni tildes; server-side)."),
    solo_activos: bool = Query(
        False, description="Si true, la lista sólo incluye alumnos con "
                           "suscripción vigente hoy (misma base que Alumnos activos)."),
    # CHURN es BI del box: EXCLUSIVO de administradores. El rol se valida antes de
    # pedir la sesión (un alumno recibe 403 sin abrir conexión).
    current_user: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Predicciones de CHURN del box (array + conteos por nivel).

    - `alumno_nombre`/`alumno_correo`: join con `usuarios` (None si el alumno ya
      no existe) para que el panel no muestre el `usuario_id` crudo.
    - `estado_gestion`: se resuelve contra la tabla propia `churn_gestion`
      (dato de negocio que el refresh del data mart NO toca). Si el alumno
      todavía no tiene fila, se devuelve 'PENDIENTE' sin crearla.
    - `ultimo_contacto_automatico`: último correo automático ENVIADO (o None).
    - `arquetipo`: segmentación vigente del alumno (tabla
      `segmentacion_alumnos`), o None si el reentrenamiento no corrió.
    - `buscar`: filtra la TABLA por nombre o correo (server-side, sin mayúsculas
      ni tildes). Los CONTADORES de las tarjetas siguen siendo del box COMPLETO:
      buscar no cambia el tamaño del box.
    - `solo_activos`: filtra la TABLA a los alumnos con suscripción vigente hoy
      (la MISMA base de `ids_alumnos_activos()` que usa "Alumnos activos"). Cada
      fila trae `activo` para que Fidelización pueda filtrar sin otra request.
    - `criticos_activos`/`altos_activos`: contadores de las tarjetas del
      Dashboard, siempre intersecados con los activos.
    - `motivo`/`recomendacion`/`fecha_proxima_renovacion` (SITUACIÓN): se arman 100% EN VIVO
      (MISMA regla que el populate: `plan_vencimiento` + `churn_service.recomendacion_churn`) con
      el plan vigente, sus asistencias y los días sin asistir de HOY; no usan el snapshot del BI.
    - `desactualizada`: True si la recomendación guardada en el snapshot ya no es la de HOY (el
      GET encola el recálculo de ese alumno en segundo plano).
    - `en_prueba`: True si el alumno tiene una suscripción de prueba vigente (la MISMA regla
      del chip "En prueba" de Alumnos, `services.prueba_vigente`). Fidelización lo usa para
      mostrar "En prueba" en la columna Arquetipo cuando el modelo no le asignó arquetipo.
    """
    tenant_id = current_user["tenant_id"]

    # outerjoin: si el alumno fue borrado, la predicción igual se devuelve
    # (con nombre None) en vez de desaparecer de la lista.
    consulta = db.query(
        PredictionsChurn, Usuario.nombre, Usuario.correo,
    ).outerjoin(
        Usuario, Usuario.id == PredictionsChurn.usuario_id,
    ).filter(
        PredictionsChurn.tenant_id == tenant_id,
        Usuario.tenant_id == tenant_id,
        Usuario.rol == "alumno",
        Usuario.es_prueba.is_(False),
        Usuario.estado.notin_(ESTADOS_USUARIO_SIN_MRR),
    )

    # Contadores de las tarjetas: SIEMPRE del box COMPLETO (todas las predicciones),
    # no del subconjunto buscado. `total` es el tamaño del box, no el de la búsqueda.
    todas = consulta.all()
    # La LISTA sigue mostrando todas las predicciones del box (Fidelización no
    # cambia). Los contadores de las TARJETAS del Dashboard se limitan a los
    # alumnos ACTIVOS hoy: un alumno en riesgo siempre es parte de los activos.
    ids_activos = ids_alumnos_activos(db, tenant_id)
    criticos = sum(1 for p, _n, _c in todas if p.riesgo_nivel == "CRITICO")
    altos = sum(1 for p, _n, _c in todas if p.riesgo_nivel == "ALTO")
    medios = sum(1 for p, _n, _c in todas if p.riesgo_nivel == "MEDIO")
    criticos_activos = sum(
        1 for p, _n, _c in todas
        if p.riesgo_nivel == "CRITICO" and p.usuario_id in ids_activos)
    altos_activos = sum(
        1 for p, _n, _c in todas
        if p.riesgo_nivel == "ALTO" and p.usuario_id in ids_activos)

    # Filas de la TABLA: con `buscar`, filtradas SERVER-SIDE (sin mayúsculas ni tildes).
    if buscar and buscar.strip():
        patron = f"%{normalizar(buscar.strip())}%"
        filas = consulta.filter(or_(
            columna_normalizada(Usuario.nombre).like(patron),
            columna_normalizada(Usuario.correo).like(patron),
        )).all()
    else:
        filas = todas

    # `solo_activos=true`: la TABLA se recorta a la base de activos (la MISMA
    # que la tarjeta "Alumnos activos" y que `criticos_activos`/`altos_activos`).
    # Los contadores globales de arriba no cambian.
    if solo_activos:
        filas = _filtrar_solo_activos(filas, ids_activos)

    ids = [p.usuario_id for p, _n, _c in filas]
    gestion = _gestion_por_alumno(db, tenant_id, ids)
    contactos = _ultimo_contacto_por_alumno(db, tenant_id, ids)
    dias_inactivo, tiene_historial = _dias_inactividad_por_alumno(
        db, tenant_id, ids, con_historial=True)
    arquetipos = _arquetipo_por_alumno(db, tenant_id, ids)
    dias_plan = plan_vencimiento.dias_para_vencer_lote(db, tenant_id, ids)
    # SITUACIÓN en vivo (motivo/recomendación/renovación de HOY): el snapshot del modelo aporta
    # sólo riesgo/probabilidad/arquetipo. MISMA regla que el populate y el recálculo.
    situacion = _situacion_en_vivo(
        db, [p for p, _n, _c in filas], dias_plan, dias_inactivo,
        historial=tiene_historial)

    predicciones = [
        _fila_churn(
            p, nombre, correo,
            gestion.get(p.usuario_id, ESTADO_GESTION_DEFAULT),
            contactos.get(p.usuario_id),
            arquetipos.get(p.usuario_id),
            situacion.get(p.usuario_id),
        )
        for p, nombre, correo in filas
    ]
    # `activo` en cada fila: el filtro "Solo activos" de Fidelización lo usa
    # junto con el riesgo, así el número de la tarjeta y las filas coinciden.
    _marcar_activos(predicciones, ids_activos)
    # `en_prueba` en cada fila (una sola consulta por lote, con el tenant del token y el día
    # de Chile): la columna "Arquetipo" muestra "En prueba" si el modelo no le asignó uno.
    _marcar_en_prueba(db, tenant_id, predicciones)

    # Snapshot VIEJO: la recomendación guardada ya no es la de HOY. Se marca la fila
    # (`desactualizada`, que ya devuelve `_fila_churn`) y se ENCOLA el recálculo de ese alumno
    # (segundo plano, sin bloquear la respuesta): la próxima lectura ya trae el snapshot fresco.
    for p, _nombre, _correo in filas:
        if situacion.get(p.usuario_id, {}).get("desactualizada"):
            churn_service.programar_recalculo(background_tasks, tenant_id, p.usuario_id)

    return {
        "predicciones": predicciones,
        # Con `solo_activos` el total es el de las predicciones activas; sin el
        # flag sigue siendo el tamaño completo del box.
        "total": (len(_filtrar_solo_activos(todas, ids_activos))
                  if solo_activos else len(todas)),
        "criticos": criticos,
        "altos": altos,
        "medios": medios,
        # Contadores para las tarjetas del Dashboard/KPIs/Fidelización: SOLO
        # alumnos activos (misma base de "Alumnos activos", 64). El número
        # "En riesgo" es `riesgo_activo_total` = críticos + altos activos, y la
        # lista de detalle usa exactamente ese mismo conjunto.
        "total_activos": len(ids_activos),
        "criticos_activos": criticos_activos,
        "altos_activos": altos_activos,
        "riesgo_activo_total": criticos_activos + altos_activos,
        # Resumen ejecutivo (1-2 frases + métricas que lo originan).
        "insight": _generar_insight(predicciones, dias_inactivo),
    }


# ── 3b) PUT /api/v1/kpis/churn/{usuario_id}/estado (gestión del riesgo) ──────
@router.put("/churn/{usuario_id}/estado")
def actualizar_estado_gestion_churn(
    usuario_id: int,
    data: EstadoGestionUpdate,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Marca la GESTIÓN del riesgo de un alumno (solo admin logueado).

    - Auth: JWT de administrador (`get_current_admin`), NO la API key de n8n.
    - UPSERT en la tabla propia `churn_gestion` (al refrescar el data mart NO se
      pierde) guardando `actualizado_por` (del token) y `actualizado_en=now()`.
    - Audita SOLO si el estado cambió.
    - 404 si el alumno no tiene predicción de churn en este box.
    Devuelve la fila del churn (mismo formato que el GET) + `estado_anterior`.
    """
    tenant_id = current_user["tenant_id"]
    admin_id = current_user["usuario_id"]

    pred = db.query(
        PredictionsChurn, Usuario.nombre, Usuario.correo,
    ).outerjoin(
        Usuario, Usuario.id == PredictionsChurn.usuario_id,
    ).filter(
        PredictionsChurn.tenant_id == tenant_id,
        PredictionsChurn.usuario_id == usuario_id,
    ).first()
    if not pred:
        raise HTTPException(
            status_code=404,
            detail=(f"No hay predicción de churn para el alumno "
                    f"#{usuario_id} en este box"),
        )
    p, nombre, correo = pred

    # Estado anterior real (sin fila => el efectivo es el default).
    fila_gestion = db.query(ChurnGestion).filter(
        ChurnGestion.tenant_id == tenant_id,
        ChurnGestion.usuario_id == usuario_id,
    ).first()
    estado_anterior = (fila_gestion.estado_gestion if fila_gestion
                       else ESTADO_GESTION_DEFAULT)

    # UPSERT contra el UNIQUE (tenant_id, usuario_id) -> sin carrera posible.
    ahora = datetime.now(timezone.utc)
    db.execute(
        pg_insert(ChurnGestion).values(
            tenant_id=tenant_id,
            usuario_id=usuario_id,
            estado_gestion=data.estado_gestion,
            actualizado_por=admin_id,
            actualizado_en=ahora,
        ).on_conflict_do_update(
            index_elements=["tenant_id", "usuario_id"],
            set_={
                "estado_gestion": data.estado_gestion,
                "actualizado_por": admin_id,
                "actualizado_en": ahora,
            },
        )
    )
    db.commit()

    if estado_anterior != data.estado_gestion:
        registrar_auditoria(
            db,
            tenant_id=tenant_id,
            usuario_id=admin_id,
            accion="UPDATE",
            entidad="churn_gestion",
            entidad_id=usuario_id,
            detalle={
                "alumno_id": usuario_id,
                "antes": estado_anterior,
                "despues": data.estado_gestion,
            },
        )

    contactos = _ultimo_contacto_por_alumno(db, tenant_id, [usuario_id])
    arquetipos = _arquetipo_por_alumno(db, tenant_id, [usuario_id])
    dias_plan = plan_vencimiento.dias_para_vencer_lote(db, tenant_id, [usuario_id])
    dias_inactivo, tiene_historial = _dias_inactividad_por_alumno(
        db, tenant_id, [usuario_id], con_historial=True)
    # SITUACIÓN en vivo (misma que el GET): el snapshot sólo aporta riesgo/probabilidad/arquetipo.
    situacion = _situacion_en_vivo(
        db, [p], dias_plan, dias_inactivo, historial=tiene_historial)
    fila = _fila_churn(p, nombre, correo, data.estado_gestion,
                       contactos.get(usuario_id),
                       arquetipos.get(usuario_id),
                       situacion.get(usuario_id))
    fila["estado_anterior"] = estado_anterior
    return fila


# ── 4) GET /api/v1/kpis/forecast (BI - FORECAST) ─────────────────────────────
@router.get("/forecast", dependencies=[Depends(get_current_admin)])
def get_predictions_forecast(
    meses: int = Query(3, description="Cuántos meses proyectar (default 3)"),
    db: Session = Depends(get_db),
    # `get_current_admin` (decorador) corre ANTES: un alumno recibe 403, no 423.
    # BI exclusivo: 423 mientras dure la ventana de 6 meses desde la 1ª activación.
    current_user: dict = Depends(require_bi_desbloqueada),
):
    """Pronóstico de ingresos para los próximos N meses."""
    tenant_id = current_user["tenant_id"]

    proyecciones = db.query(PredictionsForecast).filter(
        PredictionsForecast.tenant_id == tenant_id
    ).order_by(PredictionsForecast.mes_prediccion).limit(meses).all()

    return {
        "proyecciones": [
            {
                "mes_prediccion": p.mes_prediccion,
                "ingresos_predicho": float(p.ingresos_predicho),
                "intervalo_confianza": float(p.intervalo_confianza),
                "alumnos_predicho": p.alumnos_predicho,
                "tasa_crecimiento": float(p.tasa_crecimiento),
                "notas": p.notas,
            }
            for p in proyecciones
        ]
    }



# ── 6.b) Bloques horarios (pico vs valle) ────────────────────────────────────
# Los turnos los define el HORARIO REAL del box (07-10, 11-15, 16-21); se evita
# inventar franjas que el box no usa.
BLOQUES_HORARIOS = (
    ("Mañana (07:00-10:59)", 7, 10),
    ("Mediodía (11:00-15:59)", 11, 15),
    ("Tarde-noche (16:00-21:59)", 16, 21),
)


# ── 6) GET /api/v1/kpis/financiero (BI - bloque financiero) ──────────────────
# ⚠️ ARPU NO se calcula acá A PROPÓSITO: ya existe en `GET /api/v1/reportes/`
# (ingresos netos del mes / alumnos activos; la misma definición que muestra
# Reportes.jsx) y se reusa desde el frontend, que compone el LTV:
#     LTV = ARPU × vida_promedio_meses
@router.get("/financiero", dependencies=[Depends(get_current_admin)])
def get_financiero(
    db: Session = Depends(get_db),
    # `get_current_admin` (decorador) corre ANTES: un alumno recibe 403, no 423.
    # BI exclusivo: 423 mientras dure la ventana de 6 meses desde la 1ª activación.
    current_user: dict = Depends(require_bi_desbloqueada),
):
    """Bloque financiero del BI: ticket promedio por plan + vida promedio.

    - `ticket_promedio`: avg(monto) de las transacciones REALES de membresía
      (`transacciones_financieras`: tipo=ingreso, categoria=membresia) agrupadas
      por el plan que la compra solicitó: las compras normales se resuelven por
      su suscripción (`referencia_tipo='suscripcion'`) y las compras EN COLA por
      su solicitud (`referencia_tipo='solicitud_plan'`), contando cada
      transacción UNA sola vez. Más el global. Se usan las transacciones y no el
      precio de lista para capturar descuentos/compras de emergencia si algún
      día existen.
    - `vida`: promedio de (fecha_baja o hoy - created_at) de los alumnos del
      tenant, en días y en meses -> insumo del LTV.
    - NO se calcula CAC: la base no tiene costo de adquisición (no se inventa).
    """
    tenant_id = current_user["tenant_id"]

    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    planes = db.execute(sql_text(f"""
        WITH {sql_cte_tx_plan_membresia()},
        tx_agg AS (
            -- Se agrega ANTES de unir con `planes`: si las transacciones se
            -- cruzaran con las N suscripciones del plan, cada compra en cola se
            -- multiplicaría por N y el SUM/AVG quedaría inflado (fan-out).
            SELECT plan_id,
                   COUNT(*) AS n_transacciones,
                   AVG(monto) AS ticket,
                   SUM(monto) AS ingreso_total
            FROM tx_plan
            GROUP BY plan_id
        ),
        subs_agg AS (
            -- Conteo de suscripciones aparte: no se cruza con las transacciones.
            -- Se une `usuarios` para excluir las cuentas es_prueba: el plan de
            -- prueba no debe aparecer con suscripciones de demo.
            SELECT s.plan_id,
                   COUNT(*) AS suscripciones
            FROM suscripciones s
            JOIN usuarios u
              ON u.id = s.usuario_id
             AND u.tenant_id = s.tenant_id
            WHERE s.tenant_id = :tid
              AND u.rol = 'alumno'
              AND {sql_usuario_real("u")}
              AND u.estado = 'activo'
            GROUP BY s.plan_id
        )
        SELECT p.nombre,
               p.precio_clp,
               COALESCE(sa.suscripciones, 0) AS suscripciones,
               COALESCE(ta.n_transacciones, 0) AS n_transacciones,
               COALESCE(ROUND(ta.ticket), 0) AS ticket,
               COALESCE(ta.ingreso_total, 0) AS ingreso_total
        FROM planes p
        LEFT JOIN tx_agg ta ON ta.plan_id = p.id
        LEFT JOIN subs_agg sa ON sa.plan_id = p.id
        WHERE p.tenant_id = :tid
        ORDER BY ingreso_total DESC, suscripciones DESC
    """), {"tid": tenant_id}).fetchall()  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros

    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    global_tx = db.execute(sql_text(f"""
        SELECT COUNT(*),
               COALESCE(ROUND(AVG(monto)), 0),
               COALESCE(SUM(monto), 0)
        FROM transacciones_financieras
        WHERE tenant_id = :tid AND tipo = 'ingreso' AND categoria = 'membresia'
          AND {sql_transaccion_real("transacciones_financieras")}
    """), {"tid": tenant_id}).first()  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros

    # ── Matrícula: MISMA forma que `ticket_promedio`, filtrada a su categoría ──
    # Es un ingreso APARTE de la membresía (`transacciones_financieras` con
    # categoria='matricula', una fila por alumno nuevo). El ticket es el monto
    # fijo vigente del box, salvo que haya cambiado entre medio (por eso promedio
    # y no el valor de configuración de hoy).
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    matricula_tx = db.execute(sql_text(f"""
        SELECT COUNT(*),
               COALESCE(ROUND(AVG(monto)), 0),
               COALESCE(SUM(monto), 0)
        FROM transacciones_financieras
        WHERE tenant_id = :tid AND tipo = 'ingreso' AND categoria = 'matricula'
          AND {sql_transaccion_real("transacciones_financieras")}
    """), {"tid": tenant_id}).first()  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros

    # Vida del alumno para el LTV: sólo alumnos ACTIVOS del box. Se excluyen
    # los estados 'rechazado' (no son clientes) y 'baja' (ya no están en la
    # base vigente), además de las cuentas es_prueba. La vida se mide desde el
    # alta hasta hoy (censura a la derecha, documentada en `limitaciones`).
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    vida = db.execute(sql_text(f"""
        SELECT COUNT(*) AS n_alumnos,
               COUNT(*) FILTER (WHERE u.fecha_baja IS NOT NULL) AS n_con_baja,
               COALESCE(ROUND(AVG(EXTRACT(EPOCH FROM (
                   COALESCE(u.fecha_baja::timestamptz, NOW()) - u.created_at
               )) / 86400.0)), 0) AS vida_dias
        FROM usuarios u
        WHERE u.tenant_id = :tid AND u.rol = 'alumno'
          AND u.estado = 'activo'
          AND {sql_usuario_real("u")}
    """), {"tid": tenant_id}).first()  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros

    vida_dias = int(vida[2] or 0)
    return {
        "moneda": "CLP",
        "ticket_promedio": {
            "global": float(global_tx[1] or 0),
            "n_transacciones": int(global_tx[0] or 0),
            "ingreso_total": float(global_tx[2] or 0),
            "criterio": (
                "avg(monto) de transacciones_financieras (tipo=ingreso, "
                "categoria=membresia) agrupado por el plan de la compra: "
                "suscripción (referencia_tipo=suscripcion) o solicitud en cola "
                "(referencia_tipo=solicitud_plan)"),
            "por_plan": [
                {
                    "plan": r[0],
                    "precio_lista": int(r[1] or 0),
                    "suscripciones": int(r[2] or 0),
                    "n_transacciones": int(r[3] or 0),
                    "ticket_promedio": float(r[4] or 0),
                    "ingreso_total": float(r[5] or 0),
                }
                for r in planes
            ],
        },
        # Bloque propio de la matrícula (misma forma que `ticket_promedio`).
        # `por_plan` queda vacío a propósito: la matrícula no pertenece a un plan.
        "matricula": {
            "global": float(matricula_tx[1] or 0),
            "n_transacciones": int(matricula_tx[0] or 0),
            "ingreso_total": float(matricula_tx[2] or 0),
            "criterio": (
                "avg(monto) de transacciones_financieras (tipo=ingreso, "
                "categoria=matricula): el cobro único del alumno nuevo"),
            "por_plan": [],
        },
        "vida": {
            "vida_promedio_dias": vida_dias,
            "vida_promedio_meses": round(vida_dias / DIAS_POR_MES, 2),
            "n_alumnos": int(vida[0] or 0),
            "n_con_baja": int(vida[1] or 0),
            "formula": (
                "promedio de días desde el alta hasta hoy de los alumnos "
                "activos del box, pasado a meses; excluye rechazados, bajas "
                "y cuentas de prueba"),
            "limitaciones": (
                "los alumnos que siguen activos sólo aportan el tiempo que llevan "
                "hasta hoy, así que la vida real de los más antiguos queda "
                "subestimada"),
        },
        "ltv_formula": (
            "LTV = ARPU mensual (el de Reportes) × vida promedio en meses"),
        "nota_cac": (
            "No se calcula el costo de adquisición (CAC): no hay registro de ese "
            "gasto, así que tampoco se puede estimar en cuánto tiempo se recupera "
            "lo invertido por alumno."),
    }



# ── 7) GET /api/v1/kpis/bloques-horarios (BI - pico vs valle) ────────────────
@router.get("/bloques-horarios", dependencies=[Depends(get_current_admin)])
def get_bloques_horarios(
    db: Session = Depends(get_db),
    # `get_current_admin` (decorador) corre ANTES: un alumno recibe 403, no 423.
    # BI exclusivo: 423 mientras dure la ventana de 6 meses desde la 1ª activación.
    current_user: dict = Depends(require_bi_desbloqueada),
):
    """Oferta y asistencia por bloque horario (pico vs valle).

    - `clases` y `cupo_promedio` son REALES (tabla `clases`).
    - `asistencias` / `asistencias_por_clase` salen de la asistencia REAL
      (`reservas.asistio` sobre la clase, ver `services/asistencia_real.py`), agrupada por la hora
      de inicio de la clase, y EXCLUYEN las cuentas de prueba (`usuarios.es_prueba`: definición 1).
      ⚠️ Antes esto leía la tabla histórica `asistencias`, que nadie puebla: TODOS los bloques
      daban 0 asistencias (y no se podía distinguir de "sin datos"). `cobertura` se mantiene como
      contrato de la UI: ahora la asistencia queda asociada a su clase por construcción (100%).
    """
    tenant_id = current_user["tenant_id"]

    # La asistencia REAL entra como CTE, con la MISMA forma que la tabla histórica (`id`,
    # `usuario_id`, `clase_id`, `tenant_id`, `fecha`): el resto de la consulta no cambia. El
    # `presente = true` del join viejo ya no hace falta: el CTE sólo trae asistencias.
    # Las cuentas de prueba (`es_prueba`) se excluyen del CONTEO (definición 1): el CTE las
    # incluye (es la misma fuente del churn) y acá se filtran con el join a `usuarios`.
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    filas = db.execute(sql_text(f"""
        WITH {sql_cte_asistencias()}
        SELECT EXTRACT(HOUR FROM c.hora_inicio)::int AS hora,
               COUNT(DISTINCT c.id) AS clases,
               ROUND(AVG(c.cupo_maximo), 1) AS cupo_promedio,
               COUNT(a.id) FILTER (WHERE COALESCE(ua.es_prueba, false) = false) AS asistencias
        FROM clases c
        LEFT JOIN asistencias a
               ON a.clase_id = c.id
              AND a.tenant_id = c.tenant_id
        LEFT JOIN usuarios ua
               ON ua.id = a.usuario_id
              AND ua.tenant_id = c.tenant_id
        WHERE c.tenant_id = :tid AND c.cancelada = false
        GROUP BY 1 ORDER BY 1
    """), {"tid": tenant_id}).fetchall()  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros

    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    cobertura = db.execute(sql_text(f"""
        WITH {sql_cte_asistencias()}
        SELECT COUNT(*) AS total, COUNT(a.clase_id) AS con_clase
        FROM asistencias a
        LEFT JOIN usuarios ua
               ON ua.id = a.usuario_id
              AND ua.tenant_id = a.tenant_id
        WHERE a.tenant_id = :tid AND COALESCE(ua.es_prueba, false) = false
    """), {"tid": tenant_id}).first()  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros

    por_hora = [
        {
            "hora": int(r[0]),
            "clases": int(r[1] or 0),
            "cupo_promedio": float(r[2] or 0),
            "asistencias": int(r[3] or 0),
            "asistencias_por_clase": round((r[3] or 0) / r[1], 2) if r[1] else 0.0,
        }
        for r in filas
    ]

    bloques = []
    for nombre, desde, hasta in BLOQUES_HORARIOS:
        horas = [h for h in por_hora if desde <= h["hora"] <= hasta]
        clases = sum(h["clases"] for h in horas)
        asis = sum(h["asistencias"] for h in horas)
        cupo = (round(sum(h["cupo_promedio"] * h["clases"] for h in horas) / clases, 1)
                if clases else 0.0)
        bloques.append({
            "bloque": nombre,
            "horas": [h["hora"] for h in horas],
            "clases": clases,
            "cupo_promedio": float(cupo or 0),
            "asistencias": asis,
            "asistencias_por_clase": round(asis / clases, 2) if clases else 0.0,
            "ocupacion_pct": round(asis / (cupo * clases) * 100, 1)
                             if (clases and cupo) else 0.0,
        })

    total_asis = int(cobertura[0] or 0)
    con_clase = int(cobertura[1] or 0)
    return {
        "criterio": (
            "clases/cupo reales de `clases` (no canceladas); asistencias por el "
            "join `reservas.asistio -> clases.hora_inicio` (asistencia REAL: ver "
            "`services/asistencia_real.py`), sin cuentas de prueba `es_prueba`"),
        "cobertura": {
            "asistencias_total": total_asis,
            "con_clase": con_clase,
            "pct": round(con_clase / total_asis * 100, 1) if total_asis else 0.0,
            "nota": (
                "Toda asistencia sale de una reserva con `asistio = true` de una clase no "
                "cancelada, así que queda asociada a su clase por construcción: el promedio por "
                "bloque y la ocupación son reales."),
        },
        "bloques": bloques,
        "por_hora": por_hora,
    }


# ── 8) GET /api/v1/kpis/cohortes (BI - retención por cohorte) ────────────────
@router.get("/cohortes", dependencies=[Depends(get_current_admin)])
def get_cohortes(
    db: Session = Depends(get_db),
    # `get_current_admin` (decorador) corre ANTES: un alumno recibe 403, no 423.
    # BI exclusivo: 423 mientras dure la ventana de 6 meses desde la 1ª activación.
    current_user: dict = Depends(require_bi_desbloqueada),
):
    """Cohortes de retención por MES DE ALTA del alumno (`usuarios.created_at`).

    Definición (documentada a propósito):
      - "Activo a los N días" = el alumno tiene >= 1 ASISTENCIA en la ventana
        [alta, alta + N días]. Es la señal de retención del box y sale de la asistencia REAL
        (`reservas.asistio` sobre la fecha de la clase: ver `services/asistencia_real.py`), la
        misma que ve el panel — antes leía la tabla histórica `asistencias`, que nadie puebla, así
        que la retención de todas las cohortes daba 0%.
      - Sólo se promedian los alumnos EVALUABLES: los que ya cumplieron el
        horizonte (alta + N <= hoy). Si la cohorte es más joven,
        `retencion_pct` viene en `null` -> NO se inventa un 0% por falta de
        historia.
    """
    tenant_id = current_user["tenant_id"]
    hoy = hoy_santiago()

    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    filas = db.execute(sql_text(f"""
        WITH {sql_cte_asistencias()},
        altas AS (
            SELECT u.id, u.tenant_id, {sql_fecha_en_chile("u.created_at")} AS alta
            FROM usuarios u
            WHERE u.tenant_id = :tid AND u.rol = 'alumno'
              AND {sql_usuario_real("u")}
        )
        SELECT to_char(date_trunc('month', alta), 'YYYY-MM') AS cohorte,
               COUNT(*) AS n_alumnos,
               COUNT(*) FILTER (WHERE alta + 30 <= :hoy) AS eval_30,
               COUNT(*) FILTER (WHERE alta + 30 <= :hoy AND EXISTS (
                   SELECT 1 FROM asistencias a
                   WHERE a.usuario_id = altas.id AND a.tenant_id = altas.tenant_id
                     AND a.fecha BETWEEN altas.alta AND altas.alta + 30)) AS act_30,
               COUNT(*) FILTER (WHERE alta + 60 <= :hoy) AS eval_60,
               COUNT(*) FILTER (WHERE alta + 60 <= :hoy AND EXISTS (
                   SELECT 1 FROM asistencias a
                   WHERE a.usuario_id = altas.id AND a.tenant_id = altas.tenant_id
                     AND a.fecha BETWEEN altas.alta AND altas.alta + 60)) AS act_60,
               COUNT(*) FILTER (WHERE alta + 90 <= :hoy) AS eval_90,
               COUNT(*) FILTER (WHERE alta + 90 <= :hoy AND EXISTS (
                   SELECT 1 FROM asistencias a
                   WHERE a.usuario_id = altas.id AND a.tenant_id = altas.tenant_id
                     AND a.fecha BETWEEN altas.alta AND altas.alta + 90)) AS act_90
        FROM altas
        GROUP BY 1 ORDER BY 1
    """), {"tid": tenant_id, "hoy": hoy}).fetchall()  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros

    def _h(evaluables, activos):
        evaluables, activos = int(evaluables or 0), int(activos or 0)
        # Mismo umbral que `metricas.retencion_cohorte` y la tarjeta de churn:
        # con menos de 5 evaluables el porcentaje no representa al box y se
        # publica n/d (None), no un 25 % de 4 personas.
        return {
            "evaluables": evaluables,
            "activos": activos,
            "retencion_pct": (round(activos / evaluables * 100, 1)
                              if evaluables >= MIN_BASE_RETENCION else None),
        }

    cohortes = [
        {
            "cohorte": r[0],
            "n_alumnos": int(r[1] or 0),
            "h30": _h(r[2], r[3]),
            "h60": _h(r[4], r[5]),
            "h90": _h(r[6], r[7]),
        }
        for r in filas
    ]

    globales = {}
    for clave, (i_eval, i_act) in (("h30", (2, 3)), ("h60", (4, 5)),
                                   ("h90", (6, 7))):
        globales[clave] = _h(sum(int(r[i_eval] or 0) for r in filas),
                             sum(int(r[i_act] or 0) for r in filas))

    return {
        "hoy": str(hoy),
        "definicion": (
            "Cohorte = el mes en que el alumno se dio de alta. Activo a los N días "
            "= tiene al menos 1 asistencia desde su alta hasta N días después; sólo "
            "se promedian los alumnos que ya cumplieron ese plazo (si la cohorte es "
            "más nueva, la celda queda en n/d)"),
        "horizontes_dias": [30, 60, 90],
        "cohortes": cohortes,
        "global": globales,
    }


# ═══════════════════════════════════════════════════════════════════════════════
# 8) DESGLOSES DE PLATA (Fase 1 de AUDITORIA_KPIS_DESGLOSE §11) — SOLO LECTURA
# ───────────────────────────────────────────────────────────────────────────────
# Cada desglose REUTILIZA el helper que calcula la cifra de la tarjeta
# (`metricas_service`) para el TOTAL de cuadre y lista las filas con el MISMO
# WHERE (regla de cuadre §11.4: una sola fuente, no dos cálculos). Todos:
# `get_current_admin`, tenant del token, paginación con tope. No escriben nada.
DESGLOSE_MAX_FILAS = 100


def _rangos_desglose(periodo: str, fecha, year, month):
    """(inicio, fin) en DÍAS de Chile para el desglose. `dia` = [fecha, fecha];
    `mes` = [día 1, último día]. Default: hoy (día) / mes en curso (mes)."""
    if periodo == "dia":
        objetivo = fecha or hoy_santiago()
        return objetivo, objetivo
    hoy = hoy_santiago()
    anio = int(year or hoy.year)
    mes = int(month or hoy.month)
    inicio = date(anio, mes, 1)
    fin = date(anio, mes, calendar.monthrange(anio, mes)[1])
    return inicio, fin


def _paginar_desglose(filas: list, pagina, por_pagina):
    """(pagina, por_pagina, filas_de_la_pagina), con tope de filas."""
    try:
        pp = max(1, min(int(por_pagina or DESGLOSE_MAX_FILAS), DESGLOSE_MAX_FILAS))
    except (TypeError, ValueError):
        pp = DESGLOSE_MAX_FILAS
    try:
        pg = max(1, int(pagina or 1))
    except (TypeError, ValueError):
        pg = 1
    inicio = (pg - 1) * pp
    return pg, pp, filas[inicio:inicio + pp]


def _origen_movimiento(alias: str = "t") -> str:
    """Etiqueta del ORIGEN del movimiento (columna, NO suma). `s` = join a
    suscripciones y `pg` = join a pagos (se resuelve por suscripcion.pago_id).

    La definición vive en `metricas_service.sql_origen_movimiento` (la comparten
    `membresias_vendidas` y estos desgloses).
    """
    return sql_origen_movimiento(alias)


@router.get("/desglose/ingresos")
def desglose_ingresos(
    periodo: Literal["dia", "mes"] = Query("mes"),
    fecha: Optional[date] = Query(None, description="YYYY-MM-DD (para periodo=dia)"),
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    pagina: int = Query(1),
    por_pagina: int = Query(DESGLOSE_MAX_FILAS),
    current_user: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Desglose de INGRESOS del día (BRUTO) o del mes (NETO). SOLO LECTURA.

    `dia` -> transacciones de membresía y matrícula (reales) + pedidos de Bazar
    cobrados del día; la suma == `daily_kpis.ingresos_total`.
    `mes` -> transacciones ingreso y egreso (reales); SUM(ing)-SUM(egr) ==
    `metricas_service.ingresos_netos` == `monthly_kpis.ingresos_total`.
    `origen` (Mercado Pago / Alta manual / Carga manual / Solicitud de plan /
    Bazar) es informativo: no entra en el monto ni en el total.
    """
    tenant_id = current_user["tenant_id"]
    inicio, fin = _rangos_desglose(periodo, fecha, year, month)
    real = sql_transaccion_real("t")
    if periodo == "dia":
        tx_where = ("t.tenant_id = :tid AND t.fecha = :inicio "
                    "AND t.tipo = 'ingreso' "
                    "AND t.categoria IN ('membresia','matricula') "
                    "AND " + real)
    else:
        tx_where = ("t.tenant_id = :tid AND t.fecha >= :inicio AND t.fecha <= :fin "
                    "AND " + real)
    tx_rows = db.execute(sql_text(f"""
        SELECT t.fecha, t.created_at, t.tipo, t.categoria, t.monto, t.descripcion,
               t.referencia_tipo, t.referencia_id,
               {_origen_movimiento('t')} AS origen,
               COALESCE(us.nombre, usp.nombre) AS alumno,
               COALESCE(pl.nombre, plp.nombre) AS plan
        FROM transacciones_financieras t
        LEFT JOIN suscripciones s ON t.referencia_tipo = 'suscripcion'
               AND s.id = t.referencia_id AND s.tenant_id = t.tenant_id
        LEFT JOIN pagos pg ON pg.id = s.pago_id AND pg.tenant_id = t.tenant_id
        LEFT JOIN usuarios us ON us.id = s.usuario_id AND us.tenant_id = s.tenant_id
        LEFT JOIN planes pl ON pl.id = s.plan_id
        LEFT JOIN solicitudes_planes sp ON t.referencia_tipo = 'solicitud_plan'
               AND sp.id = t.referencia_id AND sp.tenant_id = t.tenant_id
        LEFT JOIN usuarios usp ON usp.id = sp.alumno_id AND usp.tenant_id = sp.tenant_id
        LEFT JOIN planes plp ON plp.id = sp.plan_id
        WHERE {tx_where}
    """), {"tid": tenant_id, "inicio": inicio, "fin": fin}).fetchall()  # nosec B608
    # Medio de pago y "cargado por" de cada cobro: DOS consultas como máximo para todo el
    # período (ninguna si no hay transacciones). Sólo presentación: no toca montos ni total.
    cobros = cobros_de_transacciones(
        db, tenant_id,
        [(r.referencia_tipo, r.referencia_id) for r in tx_rows])
    filas = [{
        "fuente": "transaccion",
        "fecha": r.fecha.isoformat() if r.fecha else None,
        "hora": r.created_at.isoformat() if r.created_at else None,
        "orden": r.created_at, "tipo": r.tipo, "categoria": r.categoria,
        "origen": r.origen, "alumno": r.alumno, "plan": r.plan,
        "descripcion": r.descripcion, "monto": float(r.monto or 0),
        **cobro_de_fila(cobros, r.referencia_tipo, r.referencia_id),
    } for r in tx_rows]
    # Bazar (sólo en el DÍA bruto): pedidos COBRADOS, MISMA regla que ventas_bazar.
    if periodo == "dia":
        ped = db.execute(sql_text(f"""
            SELECT p.fecha_pedido, p.total, p.estado, u.nombre AS alumno,
                   pg.origen AS pago_origen, pg.proveedor AS pago_proveedor,
                   pg.tipo_pago, pg.metodo_pago, pg.concepto AS pago_concepto,
                   adm.nombre AS admin_nombre
            FROM pedidos p
            LEFT JOIN usuarios u ON u.id = p.alumno_id AND u.tenant_id = p.tenant_id
            LEFT JOIN pagos pg ON pg.id = p.pago_id AND pg.tenant_id = p.tenant_id
            LEFT JOIN usuarios adm ON adm.id = pg.registrado_por
                   AND adm.tenant_id = pg.tenant_id
            WHERE p.tenant_id = :tid
              AND {sql_fecha_en_chile('p.fecha_pedido')} = :inicio
              AND p.estado IN ({lista_sql_pago_bazar()})
              AND NOT EXISTS (SELECT 1 FROM usuarios u2
                              WHERE u2.id = p.alumno_id AND u2.tenant_id = p.tenant_id
                                AND u2.es_prueba = true)
        """), {"tid": tenant_id, "inicio": inicio}).fetchall()  # nosec B608
        for r in ped:
            # "Medio de pago" y "Cargado por" del Bazar salen del `Pago` del pedido
            # (el manual del admin o el de Mercado Pago) con la MISMA regla de
            # "Pagos del día": `medio_y_cargado_por`. Un pedido SIN `Pago`
            # (histórico, anterior al Bloque 4) queda en None y la pantalla pinta "—".
            cobro = (medio_y_cargado_por(
                SimpleNamespace(
                    origen=r.pago_origen, proveedor=r.pago_proveedor,
                    tipo_pago=r.tipo_pago, metodo_pago=r.metodo_pago,
                    concepto=r.pago_concepto),
                r.admin_nombre)
                if r.pago_origen else {"medio_pago": None, "cargado_por": None})
            filas.append({
                "fuente": "bazar",
                "fecha": r.fecha_pedido.date().isoformat() if r.fecha_pedido else None,
                "hora": r.fecha_pedido.isoformat() if r.fecha_pedido else None,
                "orden": r.fecha_pedido,
                "tipo": "ingreso", "categoria": "bazar",
                "origen": "Bazar", "alumno": r.alumno, "plan": None,
                "descripcion": "Pedido de Bazar (" + str(r.estado) + ")",
                "monto": float(r.total or 0),
                **cobro,
            })
    filas.sort(key=lambda f: (f["orden"] is None, f["orden"]), reverse=True)

    if periodo == "dia":
        subs = {
            "ingresos_membresia": round(sum(f["monto"] for f in filas
                                            if f["fuente"] == "transaccion"
                                            and f["categoria"] == "membresia"), 2),
            "ingresos_matricula": round(sum(f["monto"] for f in filas
                                            if f["fuente"] == "transaccion"
                                            and f["categoria"] == "matricula"), 2),
            "ingresos_bazar": round(sum(f["monto"] for f in filas
                                        if f["fuente"] == "bazar"), 2),
        }
        total = round(sum(f["monto"] for f in filas), 2)  # bruto
        # Cross-check con el MISMO helper del KPI diario (membresía+matrícula+Bazar).
        subs["ingresos_brutos_helper"] = round(
            ingresos_brutos(db, tenant_id, inicio, fin)
            + ventas_bazar(db, tenant_id, inicio, fin), 2)
        modo = "bruto"
    else:
        ing = sum(f["monto"] for f in filas if f["tipo"] == "ingreso")
        egr = sum(f["monto"] for f in filas if f["tipo"] == "egreso")
        subs = {"ingresos": round(ing, 2), "egresos": round(egr, 2)}
        total = round(ing - egr, 2)
        subs["ingresos_netos_helper"] = round(
            ingresos_netos(db, tenant_id, inicio, fin), 2)
        modo = "neto"

    pg, pp, page_filas = _paginar_desglose(filas, pagina, por_pagina)
    for f in page_filas:
        f.pop("orden", None)
    return {
        "periodo": periodo, "modo": modo, "unidad": "plata",
        "desde": inicio.isoformat(), "hasta": fin.isoformat(),
        "total_cuadre": total, "subtotales": subs,
        "total_filas": len(filas), "pagina": pg, "por_pagina": pp,
        "filas": page_filas,
    }


@router.get("/desglose/bazar")
def desglose_bazar(
    periodo: Literal["dia", "mes"] = Query("mes"),
    fecha: Optional[date] = Query(None),
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    pagina: int = Query(1),
    por_pagina: int = Query(DESGLOSE_MAX_FILAS),
    current_user: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Desglose de VENTAS BAZAR (pedidos COBRADOS). SOLO LECTURA.

    Misma regla que `metricas_service.ventas_bazar` (pedidos `validado`/`entregado`,
    día de Chile de `fecha_pedido`, excluye alumno `es_prueba`); la suma de las
    filas == `daily_kpis.ingresos_bazar` / `monthly_kpis.ingresos_bazar`.
    """
    tenant_id = current_user["tenant_id"]
    inicio, fin = _rangos_desglose(periodo, fecha, year, month)
    rows = db.execute(sql_text(f"""
        SELECT p.id, p.fecha_pedido, p.total, p.estado, u.nombre AS alumno, u.correo
        FROM pedidos p
        LEFT JOIN usuarios u ON u.id = p.alumno_id AND u.tenant_id = p.tenant_id
        WHERE p.tenant_id = :tid
          AND {sql_fecha_en_chile('p.fecha_pedido')} >= :inicio
          AND {sql_fecha_en_chile('p.fecha_pedido')} <= :fin
          AND p.estado IN ({lista_sql_pago_bazar()})
          AND NOT EXISTS (SELECT 1 FROM usuarios u2
                          WHERE u2.id = p.alumno_id AND u2.tenant_id = p.tenant_id
                            AND u2.es_prueba = true)
        ORDER BY p.fecha_pedido DESC
    """), {"tid": tenant_id, "inicio": inicio, "fin": fin}).fetchall()  # nosec B608
    filas = [{
        "pedido_id": r.id,
        "fecha": r.fecha_pedido.date().isoformat() if r.fecha_pedido else None,
        "hora": r.fecha_pedido.isoformat() if r.fecha_pedido else None,
        "estado": r.estado, "alumno": r.alumno, "correo": r.correo,
        "monto": float(r.total or 0),
    } for r in rows]
    total = round(sum(f["monto"] for f in filas), 2)
    pg, pp, page_filas = _paginar_desglose(filas, pagina, por_pagina)
    return {
        "periodo": periodo, "desde": inicio.isoformat(), "hasta": fin.isoformat(),
        "total_cuadre": total, "unidad": "plata",
        "ventas_bazar_helper": round(ventas_bazar(db, tenant_id, inicio, fin), 2),
        "total_filas": len(filas), "pagina": pg, "por_pagina": pp,
        "filas": page_filas,
    }


@router.get("/desglose/mrr")
def desglose_mrr(
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    fecha: Optional[date] = Query(
        None, description="Fecha de corte (YYYY-MM-DD); default HOY en Chile"),
    pagina: int = Query(1),
    por_pagina: int = Query(DESGLOSE_MAX_FILAS),
    current_user: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Desglose del MRR CONFIRMADO MENSUALIZADO. SOLO LECTURA.

    Corte: HOY en Chile (o la `fecha` pedida); un mes cerrado usa su último día.
    Cada fila es una suscripción comercial vigente CONFIRMADA (tiene pago o
    transacción asociada), con su aporte mensual real; la suma == `mrr_helper`.
    El MRR ESTIMADO (cargas sin cobro a precio de lista) se informa aparte en
    `mrr_estimado_clp`, nunca suma al principal.
    """
    tenant_id = current_user["tenant_id"]
    hoy = hoy_santiago()
    anio = int(year or hoy.year)
    mes = int(month or hoy.month)
    if isinstance(fecha, date):
        corte = fecha
    elif year is None and month is None:
        corte = hoy
    elif (anio, mes) == (hoy.year, hoy.month):
        corte = hoy
    else:
        corte = date(anio, mes, calendar.monthrange(anio, mes)[1])
    motivos = ", ".join(f"'{e}'" for e in ESTADOS_USUARIO_SIN_MRR)
    rows = db.execute(sql_text(f"""
        SELECT u.nombre AS alumno, pl.nombre AS plan, pl.precio_clp,
               s.precio_pagado_clp, pl.periodo_meses, s.fecha_inicio,
               s.fecha_expiracion
        FROM suscripciones s
        JOIN planes pl ON pl.id = s.plan_id AND pl.tenant_id = s.tenant_id
        JOIN usuarios u ON u.id = s.usuario_id AND u.tenant_id = s.tenant_id
        WHERE s.tenant_id = :tid
          AND u.rol = 'alumno' AND {sql_usuario_real('u')}
          AND u.estado NOT IN ({motivos})
          AND {sql_suscripcion_vigente('s', ':fin')}
          AND {sql_plan_comercial('pl')}
          AND {sql_plan_no_prueba('pl')}
          AND (s.creditos_disponibles IS NULL OR s.creditos_disponibles > 0)
          AND {sql_mrr_confirmada('s')}
          AND COALESCE(s.precio_pagado_clp, pl.precio_clp) > 0
        ORDER BY u.nombre
    """), {"tid": tenant_id, "fin": corte}).fetchall()  # nosec B608
    filas = []
    aportes = []
    for r in rows:
        periodo = int(r.periodo_meses) if r.periodo_meses else None
        pagado = getattr(r, "precio_pagado_clp", None)
        pagado = int(pagado) if pagado is not None else None
        efectivo = pagado if pagado is not None else int(r.precio_clp or 0)
        if efectivo <= 0:
            continue
        aporte = aporte_mensual_clp(
            r.precio_clp, periodo, precio_pagado_clp=efectivo)
        aportes.append(aporte)
        filas.append({
            "alumno": r.alumno, "plan": r.plan,
            "periodo": f"{periodo} meses" if periodo else "Mensual",
            "periodo_meses": periodo,
            "precio_lista_clp": int(r.precio_clp or 0),
            "precio_pagado_clp": pagado,
            "monto": redondear_monto_clp(aporte),
            "fecha_inicio": r.fecha_inicio.isoformat() if r.fecha_inicio else None,
            "fecha_expiracion": r.fecha_expiracion.isoformat() if r.fecha_expiracion else None,
        })
    total = redondear_monto_clp(sum(aportes)) if aportes else 0.0
    pg, pp, page_filas = _paginar_desglose(filas, pagina, por_pagina)
    estimado = redondear_monto_clp(mrr_estimado_metrica(db, tenant_id, corte))
    return {
        "year": corte.year, "month": corte.month, "corte": corte.isoformat(),
        "total_cuadre": total, "unidad": "plata",
        "mrr_helper": redondear_monto_clp(mrr_metrica(db, tenant_id, corte)),
        "mrr_confirmado_clp": total,
        "mrr_estimado_clp": estimado,
        "estimado": {"total_clp": estimado, "mrr_estimado_clp": estimado},
        "total_filas": len(filas), "pagina": pg, "por_pagina": pp,
        "filas": page_filas,
    }


@router.get("/desglose/alumnos")
def desglose_alumnos(
    periodo: Literal["dia", "mes"] = Query("mes"),
    fecha: Optional[date] = Query(None, description="YYYY-MM-DD (para periodo=dia)"),
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    origen: Optional[str] = Query(
        None, description="referido|instagram|facebook|directo (opcional)"),
    excluir_migracion: bool = Query(
        False, description="Si true, excluye origen_adquisicion='migracion' "
                           "(traspasos del sistema viejo: no son alumnos nuevos "
                           "del negocio). Default false: contrato actual."),
    pagina: int = Query(1),
    por_pagina: int = Query(DESGLOSE_MAX_FILAS),
    current_user: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Desglose de ALUMNOS NUEVOS (Diario y Mensual) — SOLO LECTURA.

    Filas = alumnos (nombre, fecha de registro, origen, canal, campaña) dados de
    alta en el período. `total_cuadre` = número de filas = la cifra de la tarjeta
    (§11.4). Sin `origen` lista TODOS (migración incluida), salvo
    `excluir_migracion=true`, que deja fuera los traspasos del sistema viejo (lo
    usa la tarjeta "Nuevos del mes" del Dashboard y su desglose). Con `origen`
    filtra a uno de los 4 del KPI. NO expone correo, teléfono ni RUT.

    `pagaron` / `en_prueba` (aditivos, subtítulo de "Nuevos del mes"): de los
    NUEVOS del período, cuántos pagaron membresía/matrícula/membresía aprobada
    y cuántos quedaron sólo en el plan Prueba. Los dos salen de la MISMA
    definición de NUEVO (`services.alumnos_nuevos`) y suman `total_cuadre`.
    """
    tenant_id = current_user["tenant_id"]
    if periodo == "dia":
        objetivo = fecha or hoy_santiago()
        inicio = objetivo
        fin = objetivo + timedelta(days=1)
    else:
        hoy = hoy_santiago()
        anio = int(year or hoy.year)
        mes = int(month or hoy.month)
        inicio = date(anio, mes, 1)
        fin = inicio + timedelta(days=calendar.monthrange(anio, mes)[1])
    origen = origen if origen in alumnos_svc.ORIGENES_NUEVO_KPI else None
    todas = alumnos_svc.listar_alumnos_nuevos(
        db, tenant_id, inicio, fin, origen,
        excluir_migracion=excluir_migracion)
    total = len(todas)
    resumen = alumnos_svc.resumen_alumnos_nuevos(
        db, tenant_id, inicio, fin, origen=origen)
    pg, pp, page_filas = _paginar_desglose(todas, pagina, por_pagina)
    return {
        "periodo": periodo, "desde": inicio.isoformat(),
        "hasta": (fin - timedelta(days=1)).isoformat(),
        "origen": origen, "excluir_migracion": excluir_migracion,
        "total_cuadre": total, "unidad": "alumnos",
        "migrados": resumen["migrados"], "total_creados": resumen["total"],
        # Subtítulo de "Nuevos del mes" (misma definición de NUEVO, sin cambiarla):
        # de los nuevos del período, cuántos PAGARON plan y cuántos quedaron sólo
        # en el plan Prueba. Suman `total_cuadre` (el conjunto es el mismo).
        "pagaron": resumen.get("pagaron", 0),
        "en_prueba": resumen.get("en_prueba", 0),
        "total_filas": total, "pagina": pg, "por_pagina": pp,
        "filas": page_filas,
    }


# ── Desgloses de ACTIVIDAD (Fase 2b): filas reales de cada tarjeta ───────────
# Read-only, admin, tenant del token. `periodo` dia|mes; bordes INCLUSIVOS.
# Ventana por FECHA DE CLASE (mismo criterio que `calcular_actividad_mes`).
def _desglose_actividad(db, tenant_id, periodo, fecha, year, month, pagina,
                        por_pagina, sql_filas, unidad, params_extra=None):
    inicio, fin = _rangos_desglose(periodo, fecha, year, month)
    params = {"tid": tenant_id, "ini": inicio, "fin": fin}
    if params_extra:
        params.update(params_extra)
    filas = [dict(r._mapping) for r in db.execute(sql_text(sql_filas), params).fetchall()]  # nosec B608
    for fila in filas:
        for clave, valor in list(fila.items()):
            if hasattr(valor, "isoformat") and not isinstance(valor, str):
                fila[clave] = valor.isoformat()
    total = len(filas)
    pg, pp, page_filas = _paginar_desglose(filas, pagina, por_pagina)
    return {"periodo": periodo, "desde": inicio.isoformat(),
            "hasta": fin.isoformat(), "unidad": unidad, "total_cuadre": total,
            "total_filas": total, "pagina": pg, "por_pagina": pp,
            "filas": page_filas}


@router.get("/desglose/clases")
def desglose_clases(
    periodo: Literal["dia", "mes"] = Query("mes"),
    fecha: Optional[date] = Query(None),
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    pagina: int = Query(1),
    por_pagina: int = Query(DESGLOSE_MAX_FILAS),
    current_user: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Clases EJECUTADAS del período (fila por clase). total_cuadre = nº clases.

    Misma definición única que la tarjeta (`sql_clase_ejecutada`): realizada Y
    con al menos una reserva confirmada de un alumno real (sin es_prueba).
    """
    sql = f"""
        SELECT c.fecha, to_char(c.hora_inicio, 'HH24:MI') AS hora,
               d.nombre AS disciplina, uc.nombre AS coach
        FROM clases c
        LEFT JOIN disciplinas d ON d.id = c.disciplina_id
        LEFT JOIN usuarios uc ON uc.id = c.coach_id
        WHERE c.tenant_id = :tid AND c.fecha >= :ini AND c.fecha <= :fin
          AND {sql_clase_ejecutada('c')}
        ORDER BY c.fecha DESC, c.hora_inicio DESC
    """
    return _desglose_actividad(db, current_user["tenant_id"], periodo, fecha,
                               year, month, pagina, por_pagina, sql, "clases")


@router.get("/desglose/asistencias")
def desglose_asistencias(
    periodo: Literal["dia", "mes"] = Query("mes"),
    fecha: Optional[date] = Query(None),
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    pagina: int = Query(1),
    por_pagina: int = Query(DESGLOSE_MAX_FILAS),
    current_user: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """ASISTENCIAS reales del período (reservas con asistencia marcada; sin
    es_prueba). total_cuadre = nº asistencias."""
    sql = f"""
        SELECT c.fecha, ua.nombre AS alumno, d.nombre AS disciplina
        FROM reservas r
        JOIN clases c ON c.id = r.clase_id
        JOIN usuarios ua ON ua.id = r.alumno_id AND ua.tenant_id = c.tenant_id
        LEFT JOIN disciplinas d ON d.id = c.disciplina_id
        WHERE c.tenant_id = :tid AND c.fecha >= :ini AND c.fecha <= :fin
          AND r.asistio IS TRUE AND ua.rol = 'alumno' AND NOT ua.es_prueba
          AND {sql_clase_realizada('c')}
        ORDER BY c.fecha DESC
    """
    return _desglose_actividad(db, current_user["tenant_id"], periodo, fecha,
                               year, month, pagina, por_pagina, sql, "asistencias")


# __DESGLOSE_C1__
@router.get("/desglose/reservas")
def desglose_reservas(
    periodo: Literal["dia", "mes"] = Query("mes"),
    fecha: Optional[date] = Query(None),
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    pagina: int = Query(1),
    por_pagina: int = Query(DESGLOSE_MAX_FILAS),
    current_user: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """RESERVAS CONFIRMADAS del período (clase realizada; sin es_prueba)."""
    sql = f"""
        SELECT c.fecha, ua.nombre AS alumno, d.nombre AS disciplina
        FROM reservas r
        JOIN clases c ON c.id = r.clase_id
        JOIN usuarios ua ON ua.id = r.alumno_id AND ua.tenant_id = c.tenant_id
        LEFT JOIN disciplinas d ON d.id = c.disciplina_id
        WHERE c.tenant_id = :tid AND c.fecha >= :ini AND c.fecha <= :fin
          AND r.estado = 'confirmada' AND ua.rol = 'alumno' AND NOT ua.es_prueba
          AND {sql_clase_realizada('c')}
        ORDER BY c.fecha DESC
    """
    return _desglose_actividad(db, current_user["tenant_id"], periodo, fecha,
                               year, month, pagina, por_pagina, sql, "reservas")


@router.get("/desglose/cancelaciones")
def desglose_cancelaciones(
    periodo: Literal["dia", "mes"] = Query("mes"),
    fecha: Optional[date] = Query(None),
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    pagina: int = Query(1),
    por_pagina: int = Query(DESGLOSE_MAX_FILAS),
    current_user: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """CANCELACIONES del período (reservas canceladas de clases realizadas).
    Definición ÚNICA compartida (`listar_cancelaciones`): excluye cuentas es_prueba
    y roles no alumno. total_cuadre = nº cancelaciones reales."""
    tenant_id = current_user["tenant_id"]
    inicio, fin = _rangos_desglose(periodo, fecha, year, month)
    filas = listar_cancelaciones(db, tenant_id, inicio, fin)
    total = len(filas)
    pg, pp, page_filas = _paginar_desglose(filas, pagina, por_pagina)
    return {"periodo": periodo, "desde": inicio.isoformat(), "hasta": fin.isoformat(),
            "unidad": "cancelaciones", "total_cuadre": total, "total_filas": total,
            "pagina": pg, "por_pagina": pp, "filas": page_filas}


# __DESGLOSE_C2__
@router.get("/desglose/ocupacion")
def desglose_ocupacion(
    periodo: Literal["dia", "mes"] = Query("mes"),
    fecha: Optional[date] = Query(None),
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    pagina: int = Query(1),
    por_pagina: int = Query(DESGLOSE_MAX_FILAS),
    current_user: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """OCUPACIÓN por clase (asistentes marcados / cupo). `total_cuadre` = % agregado
    de las clases CON asistencia marcada (definición única
    `metricas_service.ocupacion_detalle`, el mismo número que la tarjeta; sin umbral
    de cobertura). Las filas listan solo clases con asistencia marcada; `clases_realizadas`
    y `clases_con_asistencia` son información de la base."""
    tenant_id = current_user["tenant_id"]
    inicio, fin = _rangos_desglose(periodo, fecha, year, month)
    detalle = ocupacion_detalle(db, tenant_id, inicio, fin)
    sql = f"""
        SELECT c.fecha, d.nombre AS disciplina, c.cupo_maximo,
               COUNT(r.id) FILTER (WHERE r.asistio IS TRUE AND NOT ua.es_prueba)
                   AS asistentes
        FROM clases c
        LEFT JOIN disciplinas d ON d.id = c.disciplina_id
        LEFT JOIN reservas r ON r.clase_id = c.id AND r.tenant_id = c.tenant_id
        LEFT JOIN usuarios ua ON ua.id = r.alumno_id AND ua.tenant_id = c.tenant_id
        WHERE c.tenant_id = :tid AND c.fecha >= :ini AND c.fecha <= :fin
          AND c.cupo_maximo IS NOT NULL AND {sql_clase_realizada('c')}
        GROUP BY c.id, c.fecha, d.nombre, c.cupo_maximo
        ORDER BY c.fecha DESC
    """
    raw = db.execute(sql_text(sql), {"tid": tenant_id, "ini": inicio,
                                     "fin": fin}).fetchall()  # nosec B608
    filas = []
    for r in raw:
        cupo = int(r.cupo_maximo or 0)
        asis = int(r.asistentes or 0)
        filas.append({
            "fecha": r.fecha.isoformat() if r.fecha else None,
            "disciplina": r.disciplina, "asistentes": asis, "cupo": cupo,
            "pct": round(asis / cupo * 100, 2) if (cupo and asis) else None,
        })
    # Más reciente primero (la consulta ya ordena, se asegura también acá).
    filas.sort(key=lambda f: f["fecha"] or "", reverse=True)
    filas = [f for f in filas if f["asistentes"] > 0]
    pg, pp, page_filas = _paginar_desglose(filas, pagina, por_pagina)
    return {"periodo": periodo, "desde": inicio.isoformat(), "hasta": fin.isoformat(),
            "unidad": "porcentaje", "total_cuadre": detalle["pct"],
            "clases_realizadas": detalle["clases"],
            "clases_con_asistencia": detalle["clases_con_asistencia"],
            "total_filas": len(filas), "pagina": pg,
            "por_pagina": pp, "filas": page_filas}


@router.get("/desglose/asistencia")
def desglose_asistencia(
    periodo: Literal["dia", "mes"] = Query("mes"),
    fecha: Optional[date] = Query(None),
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    pagina: int = Query(1),
    por_pagina: int = Query(DESGLOSE_MAX_FILAS),
    current_user: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """ASISTENCIA REAL por clase (asistencias marcadas / reservas confirmadas).
    `total_cuadre` = % agregado sobre las clases CON asistencia marcada (definición
    única `metricas_service.asistencia_real_detalle`, el mismo número que la tarjeta;
    sin umbral de cobertura: None = "Sin datos" solo si no hay ninguna marcada)."""
    tenant_id = current_user["tenant_id"]
    inicio, fin = _rangos_desglose(periodo, fecha, year, month)
    detalle = asistencia_real_detalle(db, tenant_id, inicio, fin)
    sql = f"""
        SELECT c.fecha, d.nombre AS disciplina,
               COUNT(r.id) FILTER (WHERE r.asistio IS TRUE AND ua.rol = 'alumno'
                                   AND NOT ua.es_prueba) AS asistentes,
               COUNT(r.id) FILTER (WHERE r.estado = 'confirmada' AND ua.rol = 'alumno'
                                   AND NOT ua.es_prueba) AS confirmadas
        FROM clases c
        LEFT JOIN disciplinas d ON d.id = c.disciplina_id
        LEFT JOIN reservas r ON r.clase_id = c.id AND r.tenant_id = c.tenant_id
        LEFT JOIN usuarios ua ON ua.id = r.alumno_id AND ua.tenant_id = c.tenant_id
        WHERE c.tenant_id = :tid AND c.fecha >= :ini AND c.fecha <= :fin
          AND {sql_clase_realizada('c')}
        GROUP BY c.id, c.fecha, d.nombre
        ORDER BY c.fecha DESC
    """
    raw = db.execute(sql_text(sql), {"tid": tenant_id, "ini": inicio,
                                     "fin": fin}).fetchall()  # nosec B608
    filas = []
    for r in raw:
        asis = int(r.asistentes or 0)
        conf = int(r.confirmadas or 0)
        filas.append({
            "fecha": r.fecha.isoformat() if r.fecha else None,
            "disciplina": r.disciplina, "asistentes": asis, "confirmadas": conf,
            "pct": round(asis / conf * 100, 2) if (conf and asis) else None,
        })
    pg, pp, page_filas = _paginar_desglose(filas, pagina, por_pagina)
    return {"periodo": periodo, "desde": inicio.isoformat(), "hasta": fin.isoformat(),
            "unidad": "porcentaje", "total_cuadre": detalle["pct"],
            "clases_realizadas": detalle["clases"],
            "clases_con_asistencia": detalle["clases_con_asistencia"],
            "total_filas": len(filas), "pagina": pg,
            "por_pagina": pp, "filas": page_filas}


# __DESGLOSE_C3__
@router.get("/desglose/ingresos-membresia")
def desglose_ingresos_membresia(
    periodo: Literal["dia", "mes"] = Query("mes"),
    fecha: Optional[date] = Query(None),
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    pagina: int = Query(1),
    por_pagina: int = Query(DESGLOSE_MAX_FILAS),
    current_user: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """MEMBRESÍAS VENDIDAS del período (definición ÚNICA `membresias_vendidas`).

    El detalle (`filas`) sale de la MISMA función que la tarjeta y el ranking de
    `GET /admin/membresias-mes`: filas de `transacciones_financieras` con
    `tipo='ingreso'` y `categoria='membresia'` que pasan `sql_transaccion_real`
    (sin cuentas `es_prueba`); plan resuelto por referencia (suscripción o
    solicitud, mismo CTE que `/kpis/financiero`). `total_cuadre` = suma del
    detalle = `ingresos_categoria(membresia)` del período. `total_filas` = n.
    `cargas_sin_cobro` informa aparte las suscripciones comerciales sin
    transacción: NUNCA se suma a este total.
    """
    tenant_id = current_user["tenant_id"]
    inicio, fin = _rangos_desglose(periodo, fecha, year, month)
    ventas = membresias_vendidas(db, tenant_id, inicio, fin)
    # Medio de pago y "cargado por" de cada venta: la MISMA resolución que el desglose de
    # ingresos (vínculo y etiquetas reutilizados; máximo dos consultas para todo el período).
    cobros = cobros_de_transacciones(
        db, tenant_id,
        [(f.get("referencia_tipo"), f.get("referencia_id")) for f in ventas["filas"]])
    filas = [{
        "fecha": f["fecha"],
        "hora": f["hora"],
        "origen": f["origen"],
        "alumno": f["alumno"],
        "plan": f["plan"],
        "monto": f["monto"],
        # Todas las filas de esta lista son membresías cobradas (lo dice el endpoint).
        "categoria": "membresia",
        **cobro_de_fila(cobros, f.get("referencia_tipo"), f.get("referencia_id")),
    } for f in ventas["filas"]]
    total = round(sum(f["monto"] for f in filas), 2)
    pg, pp, page_filas = _paginar_desglose(filas, pagina, por_pagina)
    return {"periodo": periodo, "desde": inicio.isoformat(), "hasta": fin.isoformat(),
            "unidad": "plata", "total_cuadre": total,
            "cargas_sin_cobro": cargas_sin_cobro(db, tenant_id, inicio, fin),
            "total_filas": ventas["n"], "pagina": pg,
            "por_pagina": pp, "filas": page_filas}


@router.get("/desglose/activos")
def desglose_activos(
    pagina: int = Query(1),
    por_pagina: int = Query(DESGLOSE_MAX_FILAS),
    current_user: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """ALUMNOS ACTIVOS hoy (suscripción vigente; sin es_prueba; cualquier plan
    EXCEPTO el "Pase de regreso"). total_cuadre = nº de filas (misma base que
    `ids_alumnos_activos` / la tarjeta "Alumnos activos")."""
    tenant_id = current_user["tenant_id"]
    data = listar_alumnos_activos(db, tenant_id, limite=100000)
    filas = [{
        "nombre": a.get("nombre"),
        "plan": a.get("plan_nombre"),
        "fecha": a.get("fecha_expiracion"),
    } for a in data["alumnos"]]
    total = len(filas)
    pg, pp, page_filas = _paginar_desglose(filas, pagina, por_pagina)
    hoy = hoy_santiago().isoformat()
    return {"desde": hoy, "hasta": hoy, "unidad": "alumnos", "total_cuadre": total,
            "total_filas": total, "pagina": pg, "por_pagina": pp,
            "filas": page_filas}


# __DESGLOSE_C4__
@router.get("/desglose/riesgo")
def desglose_riesgo(
    pagina: int = Query(1),
    por_pagina: int = Query(DESGLOSE_MAX_FILAS),
    current_user: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """ALUMNOS EN RIESGO hoy (nivel CRITICO/ALTO de las predicciones, intersectado
    con los activos). total_cuadre = nº (misma base que `criticos_activos +
    altos_activos` de /kpis/churn)."""
    tenant_id = current_user["tenant_id"]
    ids_activos = ids_alumnos_activos(db, tenant_id)
    rows = db.query(
        PredictionsChurn.usuario_id, PredictionsChurn.riesgo_nivel, Usuario.nombre,
    ).outerjoin(Usuario, Usuario.id == PredictionsChurn.usuario_id).filter(
        PredictionsChurn.tenant_id == tenant_id,
        PredictionsChurn.riesgo_nivel.in_(["CRITICO", "ALTO"]),
        Usuario.tenant_id == tenant_id,
        Usuario.rol == "alumno",
        Usuario.es_prueba.is_(False),
        Usuario.estado.notin_(ESTADOS_USUARIO_SIN_MRR),
    ).all()
    filas = [{
        "nombre": nombre, "nivel": nivel,
        "fecha": None,
    } for uid, nivel, nombre in rows if uid in ids_activos]
    total = len(filas)
    pg, pp, page_filas = _paginar_desglose(filas, pagina, por_pagina)
    hoy = hoy_santiago().isoformat()
    return {"desde": hoy, "hasta": hoy, "unidad": "alumnos", "total_cuadre": total,
            "total_filas": total, "pagina": pg, "por_pagina": pp,
            "filas": page_filas}


@router.get("/desglose/conversion")
def desglose_conversion(
    periodo: Literal["dia", "mes"] = Query("mes"),
    fecha: Optional[date] = Query(None),
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    pagina: int = Query(1),
    por_pagina: int = Query(DESGLOSE_MAX_FILAS),
    current_user: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """COHORTE de prueba→plan del período: un alumno por fila con su estado
    ('Compró plan' / 'Hizo clase de prueba' / 'En prueba'). total_cuadre = nº de la
    cohorte = `alumnos_prueba` de `calcular_embudo_conversion` (misma consulta)."""
    tenant_id = current_user["tenant_id"]
    inicio, fin = _rangos_desglose(periodo, fecha, year, month)
    data = listar_cohorte_prueba(db, tenant_id, inicio, fin)
    filas = data["filas"]
    total = data["total"]
    pg, pp, page_filas = _paginar_desglose(filas, pagina, por_pagina)
    return {"periodo": periodo, "desde": inicio.isoformat(), "hasta": fin.isoformat(),
            "unidad": "alumnos", "total_cuadre": total, "total_filas": total,
            "pagina": pg, "por_pagina": pp, "filas": page_filas}




