"""Capa de la app sobre `shared.estados`: agrega los predicados de SQLAlchemy.

La constante vive en `shared/estados.py` (paquete neutral que también usa el Cron Job de
mantenimiento, que **no** tiene SQLAlchemy instalada). Acá se re-exporta —para que la app tenga un
único punto de importación— y se agregan los predicados ORM: `no_cancelada()` (reservas) y
`da_acceso_hoy()` / `vigente_hoy()` / `dia_chile()` (suscripciones: quién da acceso hoy, con el día
de vencimiento COMPLETO y en días de Chile).
"""
from sqlalchemy import and_, func, or_
from datetime import datetime
from typing import Final

from app.utils.santiago import fecha_chile, hoy_santiago
from shared import estados
from shared.estados import (  # noqa: F401  (re-export: punto de importación de la app)
    COLUMNA_ES_COMERCIAL,
    ESTADO_CANCELADO,
    ESTADO_CANCELADA_POR_ANULACION,
    ESTADO_CANCELADA_POR_SUSPENSION,
    ESTADOS_CANCELADA,
    ESTADOS_PAGO_BAZAR,
    ESTADOS_SUSCRIPCION_NUNCA_VIGENTES,
    ESTADOS_SUSCRIPCION_SIN_ACCESO,
    ESTADOS_SUSCRIPCION_VIGENTES,
    ZONA_CHILE,
    es_cancelada,
    lista_sql,
    lista_sql_pago_bazar,
    sql_fecha_en_chile,
    sql_hoy_chile,
    sql_plan_comercial,
    sql_suscripcion_vigente,
)


def no_cancelada(columna):
    """`columna.notin_(ESTADOS_CANCELADA)`: "la reserva está viva", en una consulta ORM.

    Mismo criterio y misma lista que el `NOT IN (...)` del SQL del mantenimiento (`sql_viva()`).
    La lista se lee de `shared.estados` en cada llamada (no se captura al importar).
    """
    return columna.notin_(estados.ESTADOS_CANCELADA)


def plan_comercial(columna):
    """`columna.is_(True)`: "el plan es una membresía de cliente", en una consulta ORM.

    Espejo ORM de `shared.estados.sql_plan_comercial()` (la MISMA columna,
    `planes.es_comercial`): lo usan las métricas de DINERO (MRR, membresías vendidas,
    retención, reportes) para que el "Pase de regreso" no cuente como membresía. Un `NULL`
    (imposible hoy: la columna es NOT NULL) NO pasaría el filtro, que es el lado seguro.

    Para "plan vigente" del churn/BI/lista de Fidelización la regla es OTRA: cuenta
    CUALQUIER plan con acceso EXCEPTO el "Pase de regreso" (por NOMBRE exacto), así que
    esos consumidores usan `plan_no_es_pase()`.
    """
    return columna.is_(True)


# ── "Plan vigente" del churn/BI: CUALQUIER plan EXCEPTO el "Pase de regreso" ──
# El "Pase de regreso" es un regalo que da acceso sin ser una membresía comprada: no puede
# contar como plan vigente en el churn/BI/lista de Fidelización. La regla es por NOMBRE
# exacto (el mismo con el que `beneficios_service` identifica el plan del pase). Los planes
# especiales de migración (precio 0, `es_comercial=false`) SÍ cuentan como plan vigente.
NOMBRE_PLAN_PASE: Final[str] = "Pase de regreso"


def plan_no_es_pase(columna_nombre):
    """Predicado ORM: el plan NO es el "Pase de regreso" (`NOMBRE_PLAN_PASE`).

    Permite el plan ausente (`NULL`, p. ej. un plan borrado): un alumno con una suscripción
    vigente no deja de tener plan por eso. La exclusión es por NOMBRE exacto: un plan
    "Pase de regreso TEST" o "Especial full trimestral" NO se excluye.
    """
    return or_(columna_nombre.is_(None), columna_nombre != NOMBRE_PLAN_PASE)


def pago_bazar(columna):
    """`columna.in_(ESTADOS_PAGO_BAZAR)`: "el pedido del Bazar ya está cobrado", en una consulta ORM.

    Espejo ORM de `shared.estados.lista_sql_pago_bazar()` (la MISMA lista, `("validado",
    "entregado")`): la usan el historial del alumno y la pestaña Bazar para que "venta del Bazar"
    signifique lo mismo que en el BI y en el Excel de Reportes. La lista se lee de
    `shared.estados` en CADA llamada (no se captura al importar), igual que `no_cancelada()`.
    """
    return columna.in_(estados.ESTADOS_PAGO_BAZAR)


def dia_chile(columna):
    """`(columna AT TIME ZONE 'America/Santiago')::date`: el DÍA CHILENO, en una consulta ORM.

    Espejo ORM de `shared.estados.sql_fecha_en_chile()`: sin esto, `func.date(columna)` sobre una
    columna `timestamptz` usa la TZ de la **sesión** de Postgres (UTC en Neon), no la de Chile.
    """
    return func.date(func.timezone(estados.ZONA_CHILE, columna))


def vigente_hoy(columna_expiracion, columna_inicio=None, hoy=None):
    """Predicado ORM de "la suscripción da acceso HOY" (el día de vencimiento, COMPLETO).

    Regla del negocio: un plan vale hasta las 23:59:59 del último día, hora de Chile — el 30/09 un
    plan de septiembre sigue vigente y recién desde el 01/10 está vencido. Por eso se comparan DÍAS
    CHILENOS (nunca un instante: `fecha_expiracion > datetime.now(timezone.utc)` cortaba el último
    día a las 20:59 CLT y dependía de la TZ del proceso). El `>=` es inclusivo y `hoy` se puede
    inyectar para probar la fecha exacta.

    Variables: `columna_expiracion` es `Suscripcion.fecha_expiracion`; `columna_inicio` (opcional)
    agrega el borde de abajo, igual que el `fecha_inicio <= fecha` del SQL, para no contar una
    suscripción que todavía no empieza.

    Espejo de `shared.estados.sql_suscripcion_vigente()` (SQL crudo) y de
    `app.utils.santiago.vigente_el_dia()` (Python): las tres tienen que decir lo mismo.
    """
    hoy = hoy or hoy_santiago()
    predicado = dia_chile(columna_expiracion) >= hoy
    if columna_inicio is not None:
        predicado = and_(dia_chile(columna_inicio) <= hoy, predicado)
    return predicado


# ── Plan de prueba gratuito: UNA sola definición, por NOMBRE ─────────────────
# `planes.es_comercial` sigue en True para el plan "Prueba" (no hay un flag dedicado),
# así que el plan de prueba gratuito se reconoce por NOMBRE. La comparación es de
# IGUALDAD normalizada (sin distinguir mayúsculas ni espacios), NO de fragmento:
# "Prueba concurrencia" (un plan de test) NO es el plan de prueba.
# NO confundir con `metricas_service.es_plan_de_prueba` / `FRAGMENTOS_PLAN_PRUEBA`
# (prueba / test / trial): esa es OTRA regla, la de las cifras de dinero (MRR,
# membresías vendidas), donde cualquier plan con nombre de prueba queda fuera.
NOMBRE_PLAN_PRUEBA = "Prueba"          # nombre canónico cuando hay que crearlo
PLAN_PRUEBA_NORMALIZADO = NOMBRE_PLAN_PRUEBA.strip().lower()    # "prueba"


def es_plan_prueba(nombre) -> bool:
    """Regla PURA: ¿`nombre` es el plan de prueba gratuito ("Prueba")?

    True para "Prueba", "prueba" y " PRUEBA "; False para "Prueba concurrencia",
    "Plan Pago" o `None` (un plan sin nombre no es el de prueba).
    """
    if nombre is None:
        return False
    return str(nombre).strip().lower() == PLAN_PRUEBA_NORMALIZADO


def plan_es_prueba(columna):
    """Predicado ORM: la columna (`planes.nombre`) ES el plan de prueba gratuito.

    El nombre lleva `plan_` adelante a propósito: en varios módulos hay una variable
    local `plan_prueba` (el objeto `Plan`) que taparía la función.
    """
    return func.lower(func.trim(columna)) == PLAN_PRUEBA_NORMALIZADO


def plan_no_es_prueba(columna):
    """Predicado ORM negado: el plan NO es el de prueba gratuito.

    Espejo de un `!=`: un `nombre` NULL queda fuera, igual que antes.
    """
    return func.lower(func.trim(columna)) != PLAN_PRUEBA_NORMALIZADO


def sql_es_plan_prueba(alias_plan: str = "pl") -> str:
    """`plan_es_prueba()` en SQL crudo: el MISMO predicado para las consultas con `text()`."""
    return f"LOWER(TRIM({alias_plan}.nombre)) = '{PLAN_PRUEBA_NORMALIZADO}'"


def sql_no_es_plan_prueba(alias_plan: str = "pl") -> str:
    """`plan_no_es_prueba()` en SQL crudo (espejo del `!=`)."""
    return f"LOWER(TRIM({alias_plan}.nombre)) <> '{PLAN_PRUEBA_NORMALIZADO}'"


def es_suscripcion_prueba_vigente(estado, plan_nombre, fecha_expiracion, hoy=None) -> bool:
    """Regla PURA del chip "En prueba": suscripción ACTIVA del plan "Prueba" no vencida.

    Misma regla que `_suscripcion_prueba_vigente_existe` (SQL) y que la limpieza
    FIX 3 de `aprobacion_planes.py` (al aprobar un plan pago se expiran las
    suscripciones activas del plan "Prueba"): `estado == 'activo'`,
    `es_plan_prueba(plan_nombre)` y `fecha_expiracion` no vencida (día de Chile: el
    día de vencimiento vale completo). NO tiene relación con `usuarios.es_prueba`.
    """
    hoy = hoy or hoy_santiago()
    estado_valor = getattr(estado, "value", estado)
    if estado_valor != "activo" or not es_plan_prueba(plan_nombre):
        return False
    if fecha_expiracion is None:
        return False
    dia = (fecha_chile(fecha_expiracion)
           if isinstance(fecha_expiracion, datetime) else fecha_expiracion)
    return dia is not None and dia >= hoy


def es_alumno_vencido(suscripciones, hoy=None) -> bool:
    """Regla PURA de "alumno vencido" (espejo de `_suscripcion_vencida_existe`).

    Un alumno está VENCIDO si:
      * tiene al menos una suscripción REAL (estado ∉ `ESTADOS_SUSCRIPCION_NUNCA_VIGENTES`,
        es decir, no es `pendiente`, `rechazado` ni `anulada`) cuyo día chileno de
        `fecha_expiracion` ya pasó (anterior a `hoy`; el día de vencimiento vale
        completo), y
      * NO tiene ninguna suscripción vigente hoy (estado `activo` y
        `vigente_hoy`: inicio <= hoy <= expiración, en días de Chile), ni
      * una suscripción real futura (inicio > hoy y todavía no vencida).

    `suscripciones` puede ser una lista de objetos o dicts con `estado`,
    `fecha_inicio` y `fecha_expiracion` (date/datetime). Nunca tuvo plan -> False.
    """
    hoy = hoy or hoy_santiago()
    paso = vigente = futura = False
    for suscripcion in suscripciones or []:
        if isinstance(suscripcion, dict):
            estado = suscripcion.get("estado")
            inicio = suscripcion.get("fecha_inicio")
            expiracion = suscripcion.get("fecha_expiracion")
        else:
            estado = getattr(suscripcion, "estado", None)
            inicio = getattr(suscripcion, "fecha_inicio", None)
            expiracion = getattr(suscripcion, "fecha_expiracion", None)
        estado = getattr(estado, "value", estado)
        if estado in estados.ESTADOS_SUSCRIPCION_NUNCA_VIGENTES:
            continue
        inicio = (fecha_chile(inicio)
                  if hasattr(inicio, "hour") or (inicio is not None and hasattr(inicio, "tzinfo"))
                  else inicio)
        expiracion = (fecha_chile(expiracion)
                      if hasattr(expiracion, "hour") or (expiracion is not None and hasattr(expiracion, "tzinfo"))
                      else expiracion)
        if expiracion is not None and expiracion < hoy:
            paso = True
        if (estado == "activo" and inicio is not None and expiracion is not None
                and inicio <= hoy <= expiracion):
            vigente = True
        if (inicio is not None and expiracion is not None
                and inicio > hoy and expiracion >= hoy):
            futura = True
    return paso and not vigente and not futura


def da_acceso_hoy(estado, columna_expiracion, columna_inicio=None, hoy=None):
    """Predicado ORM de "esta suscripción DA ACCESO hoy" (corrección C de la F2).

    Espejo ORM de `shared.estados.sql_suscripcion_vigente()` —la MISMA definición, no una nueva—:
    el `estado` sólo descarta lo que NUNCA dio acceso (`pendiente` = todavía no se aprobó,
    `rechazado` = no se aprobó nunca; la lista `ESTADOS_SUSCRIPCION_NUNCA_VIGENTES`) y el resto lo
    deciden las FECHAS, en DÍAS DE CHILE (`vigente_hoy`).

    **Por qué `POST /reservas` no puede filtrar por `estado == 'activo'`:** ese es el estado
    COMERCIAL de hoy, y el "Pase de regreso" es una suscripción gratuita de un plan que NO está en el
    catálogo (`planes.activo = false`, `es_comercial = false`): atando el acceso al `activo`
    comercial, el regalo queda inusable en cuanto su fila no sea exactamente `activo`. Quién puede
    reservar lo deciden la **vigencia** y los **créditos**.

    `columna_inicio` es opcional (las reservas NO la pasan: ese borde no cambia acá), mientras que el
    SQL crudo del mantenimiento sí exige `fecha_inicio <= fecha` para no contar una suscripción que
    todavía no empieza.

    **Además** de las fechas, se descarta la suscripción que el BOX dio de baja
    (`ESTADOS_SUSCRIPCION_SIN_ACCESO` = `inactiva`): una baja manual no da acceso aunque
    su `fecha_expiracion` todavía esté en el futuro. Una cancelación o pausa de Mercado
    Pago NO entra acá: el cobro automático deja de existir, pero la fila sigue `activo`
    y el alumno conserva el periodo que pagó (lo corta la fecha, no el aviso de MP). Va
    acá —y no en cada endpoint— para que los 7 lugares que preguntan "¿puede reservar?"
    digan lo mismo (`admin`, `asistencia` y `reservas`).

    ⚠️ La lista se lee de `shared.estados` en CADA llamada (no se captura al importar), igual que en
    `no_cancelada()`: un estado nuevo del enum se clasifica en un solo lugar.
    """
    return and_(estado.notin_(estados.ESTADOS_SUSCRIPCION_NUNCA_VIGENTES),
                estado.notin_(estados.ESTADOS_SUSCRIPCION_SIN_ACCESO),
                vigente_hoy(columna_expiracion, columna_inicio, hoy))
