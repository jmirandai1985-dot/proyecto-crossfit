"""
Extracción de features para los modelos de ML (churn / forecast).

Reusa los MISMOS criterios que `app/api/v1/kpis_populate.py`, para que lo que
aprende el modelo coincida con lo que ya calcula el backend:

  - `_dias_inactividad`  -> dias_desde_ultima_asistencia (con fallback a created_at)
  - `_ultima_asistencia` -> última fecha con asistencia REAL (`services/asistencia_real`:
    `reservas.asistio` sobre la fecha de la clase, no la tabla histórica `asistencias`)
  - suscripción activa   -> vigente a la fecha de corte, en DÍAS DE CHILE
    (`dia_chile`: el día de vencimiento cuenta completo, igual que el resto del backend)

Uso:
    import ml.features as features
    df = features.build_features(db, tenant_id=1)          # 1 fila por alumno
"""
from datetime import timedelta

import pandas as pd
from sqlalchemy import func

from app.models.suscripcion import Suscripcion
from app.core.estados import (   # los MISMOS criterios que el mantenimiento
    dia_chile,
    plan_no_es_pase,
)
from shared.estados import ESTADOS_USUARIO_SIN_MRR
from app.models.plan import Plan
from app.services.plan_vencimiento import dias_hasta   # días de Chile, UNA sola definición
# La asistencia REAL del panel (`reservas.asistio` sobre la fecha de la clase): el modelo tiene que
# entrenarse con lo mismo que muestra el box (`services/asistencia_real.py`).
from app.services.asistencia_real import (asistencias_entre_por_alumno,
                                          ultima_asistencia_por_alumno)

from app.utils.santiago import fecha_chile, hoy_santiago   # el DÍA, siempre en hora de Chile
from app.models.usuario import RolUsuario, Usuario

# Regla del label de abandono (idéntica a la del seed sintético ml.seed.*).
UMBRAL_ABANDONO_DIAS = 45
VENTANAS_DIAS = (30, 60, 90)

# Columnas que consume el modelo (orden estable).
FEATURE_COLS = [
    "dias_desde_ultima_asistencia",
    "asistencias_ultimos_30_dias",
    "asistencias_ultimos_60_dias",
    "asistencias_ultimos_90_dias",
    "antiguedad_dias",
    "tiene_suscripcion_activa",
    "dias_para_vencer_plan",
]
# Identificadores: NO son features (sirven para auditar/reportar).
ID_COLS = ["usuario_id", "correo"]


def dias_desde_ultima_asistencia(ultima, created_at, fecha_ref):
    """Días desde la última asistencia; si nunca asistió, desde el registro.

    Réplica exacta de `kpis_populate._dias_inactividad` (el fix del 999 fijo).
    """
    referencia = ultima or fecha_chile(created_at)
    if referencia is None:
        return 0
    return max(0, (fecha_ref - referencia).days)


def label_abandonado(dias_inactivo: int, tiene_susc_activa: bool) -> bool:
    """Label real de churn: sin suscripción activa Y >45 días sin asistir.

    Misma regla que el seed `ml.seed.*` y que el ETL de churn.
    """
    return (not tiene_susc_activa) and dias_inactivo > UMBRAL_ABANDONO_DIAS


def _ultima_asistencia(db, tenant_id, usuario_id, hasta=None):
    """Última fecha de asistencia REAL (None si nunca fue).

    Delega en `asistencia_real` (`reservas.asistio` sobre la fecha de la clase). Antes leía la
    tabla histórica `asistencias`, que nadie puebla: el modelo aprendía "todos sin historial" y
    puntuaba desde el alta.

    `hasta` acota la búsqueda a `fecha <= hasta`: imprescindible para calcular
    features "as-of" (si no, veríamos asistencias POSTERIORES a la fecha de
    corte = fuga de información del futuro).
    """
    return ultima_asistencia_por_alumno(
        db, tenant_id, [usuario_id], hasta=hasta).get(usuario_id)


def _asistencias_en_ventana(db, tenant_id, usuario_id, desde, hasta):
    """Cuenta de asistencias REALES en el rango [desde, hasta] (`asistencia_real`)."""
    return asistencias_entre_por_alumno(
        db, tenant_id, [usuario_id], desde, hasta).get(usuario_id, 0)


def _suscripcion_activa(db, tenant_id, usuario_id, fecha_ref):
    """(tiene_activa, dias_para_vencer) de la suscripción VIGENTE a `fecha_ref`.

    ⚠️ LIMITACIÓN (documentada a propósito): `suscripciones.estado` es un
    SNAPSHOT MUTABLE (no hay historial de cambios de estado), así que no sirve
    para reconstruir el pasado. Se aproxima con las FECHAS, que sí son hechos
    inmutables:

        estaba activa a fecha_ref  <=>  fecha_inicio <= fecha_ref <= fecha_expiracion

    Consecuencias de la aproximación:
      - NO se usa `estado`: una suscripción cancelada después sigue contando
        como activa para fechas anteriores a su `fecha_expiracion`.
      - `dias_para_vencer` nunca es negativo (a lo sumo 0 = vence ese día).

    Y el plan tiene que ser un plan vigente de verdad: CUALQUIER plan con acceso
    EXCEPTO el "Pase de regreso" (`plan_no_es_pase`, por NOMBRE exacto). El pase da
    acceso sin ser un cliente, así que NO cuenta como plan vigente; si contara, el
    modelo aprendería que un alumno con un pase gratis "sigue siendo cliente". Los
    planes especiales de migración (`es_comercial=false`) SÍ cuentan.
    """
    vence = db.query(func.max(Suscripcion.fecha_expiracion)).join(
        Plan, Suscripcion.plan_id == Plan.id
    ).filter(
        Suscripcion.tenant_id == tenant_id,
        Suscripcion.usuario_id == usuario_id,
        dia_chile(Suscripcion.fecha_inicio) <= fecha_ref,
        dia_chile(Suscripcion.fecha_expiracion) >= fecha_ref,
        plan_no_es_pase(Plan.nombre),
    ).scalar()
    if not vence:
        return False, None
    # Días de Chile: misma función que la situación del BI y la recomendación.
    return True, dias_hasta(vence, fecha_ref)


def features_alumno(db, tenant_id, alumno, fecha_ref) -> dict:
    """Features de UN alumno **a `fecha_ref`** (as-of: sólo datos <= esa fecha)."""
    ultima = _ultima_asistencia(db, tenant_id, alumno.id, hasta=fecha_ref)
    tiene_activa, dias_vencer = _suscripcion_activa(
        db, tenant_id, alumno.id, fecha_ref)
    antiguedad = ((fecha_ref - fecha_chile(alumno.created_at)).days
                  if alumno.created_at else 0)

    fila = {
        "usuario_id": alumno.id,
        "correo": alumno.correo,
        "dias_desde_ultima_asistencia": dias_desde_ultima_asistencia(
            ultima, alumno.created_at, fecha_ref),
        "antiguedad_dias": max(0, antiguedad),
        "tiene_suscripcion_activa": tiene_activa,
        "dias_para_vencer_plan": dias_vencer,
    }
    for dias in VENTANAS_DIAS:
        fila[f"asistencias_ultimos_{dias}_dias"] = _asistencias_en_ventana(
            db, tenant_id, alumno.id, fecha_ref - timedelta(days=dias), fecha_ref)
    return fila


def cargar_alumnos(db, tenant_id):
    """Alumnos segmentables: reales, sin prueba y sin estados sin MRR.

    La segmentación se calcula sobre la misma población que el resto del BI:
    `es_prueba = false` y fuera los estados de `ESTADOS_USUARIO_SIN_MRR`
    (`rechazado`). No se filtra por `estado='activo'`: las bajas también son
    parte del universo de retención/arquetipos.
    """
    return db.query(Usuario).filter(
        Usuario.tenant_id == tenant_id,
        Usuario.rol == RolUsuario.alumno,
        Usuario.es_prueba.is_(False),
        Usuario.estado.notin_(ESTADOS_USUARIO_SIN_MRR),
    ).order_by(Usuario.id).all()


def build_features(db, tenant_id, fecha_ref=None) -> pd.DataFrame:
    """DataFrame con 1 fila por alumno (columnas = ID_COLS + FEATURE_COLS).

    `dias_para_vencer_plan` queda en None cuando el alumno no tiene plan activo
    (es el único campo que puede venir nulo).

    Rendimiento: usa 5 queries AGREGADAS (GROUP BY) en vez de ~6 por alumno.
    Con Neon y ~100 alumnos, la versión por alumno tardaba minutos; esta tarda
    segundos. Los features son idénticos a `features_alumno()`.
    """
    fecha_ref = fecha_ref or hoy_santiago()
    alumnos = cargar_alumnos(db, tenant_id)
    if not alumnos:
        return pd.DataFrame(columns=ID_COLS + FEATURE_COLS)

    ids = [a.id for a in alumnos]

    # 1) última asistencia por alumno (AS-OF: sólo hasta fecha_ref; sin la cota
    #    superior se verían asistencias POSTERIORES = fuga del futuro).
    #    Fuente: `asistencia_real` — la asistencia REAL, la misma del panel y del churn.
    ultimas = ultima_asistencia_por_alumno(db, tenant_id, ids, hasta=fecha_ref)

    # 2) conteo de asistencias por ventana (1 query por ventana, misma fuente)
    conteos = {}
    for dias in VENTANAS_DIAS:
        conteos[dias] = asistencias_entre_por_alumno(
            db, tenant_id, ids, fecha_ref - timedelta(days=dias), fecha_ref)

    # 3) vencimiento MÁS LEJANO entre las suscripciones VIGENTES a fecha_ref.
    #    AS-OF con FECHAS (no con `estado`, que es un snapshot mutable): ver el
    #    detalle/limitación en `_suscripcion_activa`. Cualquier plan EXCEPTO el
    #    "Pase de regreso" (`plan_no_es_pase`): mismo criterio que `_suscripcion_activa`.
    vencimientos = dict(db.query(
        Suscripcion.usuario_id, func.max(Suscripcion.fecha_expiracion)
    ).join(
        Plan, Suscripcion.plan_id == Plan.id
    ).filter(
        Suscripcion.tenant_id == tenant_id,
        Suscripcion.usuario_id.in_(ids),
        dia_chile(Suscripcion.fecha_inicio) <= fecha_ref,
        dia_chile(Suscripcion.fecha_expiracion) >= fecha_ref,
        plan_no_es_pase(Plan.nombre),
    ).group_by(Suscripcion.usuario_id).all())

    filas = []
    for alumno in alumnos:
        vence = vencimientos.get(alumno.id)
        vence_date = fecha_chile(vence) if vence else None
        antiguedad = ((fecha_ref - fecha_chile(alumno.created_at)).days
                      if alumno.created_at else 0)
        fila = {
            "usuario_id": alumno.id,
            "correo": alumno.correo,
            "dias_desde_ultima_asistencia": dias_desde_ultima_asistencia(
                ultimas.get(alumno.id), alumno.created_at, fecha_ref),
            "antiguedad_dias": max(0, antiguedad),
            # As-of: la query ya garantiza fecha_expiracion >= fecha_ref.
            "tiene_suscripcion_activa": vence_date is not None,
            # Días de Chile: la MISMA función que la situación del BI y la recomendación.
            "dias_para_vencer_plan": dias_hasta(vence, fecha_ref),
        }
        for dias in VENTANAS_DIAS:
            fila[f"asistencias_ultimos_{dias}_dias"] = conteos[dias].get(
                alumno.id, 0)
        filas.append(fila)

    return pd.DataFrame(filas, columns=ID_COLS + FEATURE_COLS)
