"""Regla ÚNICA de "alumno con plan de PRUEBA vigente".

POR QUÉ EXISTE: la usan el padrón de Alumnos (el filtro `?plan=en_prueba` y el conteo
`en_prueba` de `GET /usuarios/resumen`) y, desde ahora, `GET /kpis/churn`, que marca cada
fila con `en_prueba` para que la columna "Arquetipo" muestre "En prueba" cuando el modelo
no le asignó arquetipo. Las tres lecturas tienen que decir lo mismo, así que la condición
vive acá una sola vez (antes estaba sólo en `app/api/v1/usuarios.py`).

DEFINICIÓN (la de siempre, sin cambios): suscripción `estado='activo'` de un plan de
prueba (`plan_es_prueba`: nombre exacto "Prueba" del mismo box) cuya `fecha_expiracion` no
está vencida en día de Chile (`vigente_hoy`: el día de vencimiento vale completo). Es la
misma condición del FIX 3 de `aprobacion_planes.py`, que expira las suscripciones activas
del plan "Prueba" al aprobar un plan pago.

NO usa `usuarios.es_prueba` (eso marca cuentas de prueba del equipo): la casilla "Excluir
cuentas de prueba" se aplica aparte sobre la consulta base.

Servicio SIN FastAPI (sólo SQLAlchemy + modelos): lo importan tanto el router de usuarios
como el de KPIs.
"""
from collections.abc import Iterable
from datetime import date

from sqlalchemy import exists, select

from app.core.estados import plan_es_prueba, vigente_hoy
from app.models.plan import Plan
from app.models.suscripcion import Suscripcion
from app.models.usuario import Usuario
from app.utils.santiago import hoy_santiago


def _planes_prueba(tenant_id: int):
    """Subconsulta: ids de los planes de prueba del box (`Plan.nombre == "Prueba"`)."""
    return select(Plan.id).where(
        Plan.tenant_id == tenant_id,
        plan_es_prueba(Plan.nombre),
    )


def _filtros_prueba_vigente(tenant_id: int, hoy: date):
    """Las condiciones de una suscripción de prueba vigente (misma regla en las 2 formas).

    Se comparten entre el EXISTS (padrón de Alumnos) y la consulta por lote (churn) para
    que no puedan separarse: tenant del box, plan de prueba, estado activo y no vencida
    en día de Chile.
    """
    return (
        Suscripcion.tenant_id == tenant_id,
        Suscripcion.plan_id.in_(_planes_prueba(tenant_id)),
        Suscripcion.estado == "activo",
        vigente_hoy(Suscripcion.fecha_expiracion, hoy=hoy),
    )


def condicion_prueba_vigente(tenant_id: int, hoy: date | None = None):
    """EXISTS correlacionado con `Usuario.id`: True si ese alumno tiene prueba vigente.

    Es la forma que usan el filtro `?plan=en_prueba` y el conteo `en_prueba` de Alumnos
    (se aplica dentro de la consulta sobre `Usuario`). Queda correlacionado a propósito:
    el llamador lo mete en `filter(...)` o en `case(...)` y SQLAlchemy lo resuelve por fila.
    """
    hoy = hoy or hoy_santiago()
    return exists().where(
        Suscripcion.usuario_id == Usuario.id,
        *_filtros_prueba_vigente(tenant_id, hoy),
    )


def ids_con_prueba_vigente(db, tenant_id: int, ids: Iterable[int],
                           hoy: date | None = None) -> set:
    """`{usuario_id}` de la lista que tienen prueba vigente, en UNA sola consulta.

    Pensada para marcar una página de filas (p. ej. las predicciones de churn) sin N+1:
    un solo SELECT sobre `suscripciones` con los ids de la página, filtrado por el tenant
    y por el día de Chile. Devuelve un set vacío si no hay ids (no consulta).
    """
    hoy = hoy or hoy_santiago()
    lista = [i for i in (ids or []) if i is not None]
    if not lista:
        return set()
    filas = db.query(Suscripcion.usuario_id).filter(
        Suscripcion.usuario_id.in_(lista),
        *_filtros_prueba_vigente(tenant_id, hoy),
    ).distinct().all()
    return {fila[0] for fila in filas}
