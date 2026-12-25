"""Alumnos con plan VENCIDO para recuperarlos desde Fidelización.

POR QUÉ EXISTE
--------------
Fidelización trabaja hoy sobre `GET /kpis/churn?solo_activos=true`, así que cuando a un
alumno se le vence el plan sale de la tabla justo cuando hay que recuperarlo. `predictions_churn`
sí tiene fila para él (el populate recorre TODOS los alumnos `estado='activo'`), pero la lista
se recorta a `dashboard_admin.ids_alumnos_activos`, que exige plan vigente HOY. Esta lista es
aparte: NO depende del snapshot del data mart (un alumno nuevo puede no tener fila todavía).

DEFINICIÓN (la misma que el resto del panel, sin inventar otra)
---------------------------------------------------------------
Es "vencido" el alumno real (`rol='alumno'`, `es_prueba=false`, usuario fuera de
`ESTADOS_USUARIO_SIN_MRR`) que:
  * NO tiene plan vigente hoy: no está en `dashboard_admin.ids_alumnos_activos()` (FUENTE
    ÚNICA de "alumno activo"), que ya excluye el "Pase de regreso" (`NOMBRE_PLAN_PASE`);
  * NO tiene un plan programado ni en cola que vaya a empezar: ni una `Suscripcion` real
    (distinta de `pendiente`/`rechazado`, y que no sea el "Pase de regreso") con
    `fecha_inicio` posterior a hoy y todavía no vencida, ni una `SolicitudPlan` en estado
    `en_cola` (misma regla que `alertas_email_service.sin_plan_en_cola`, la que usan las
    alertas de renovación);
  * SÍ tiene un plan real (no Pase) que ya venció: día chileno de `fecha_expiracion` < hoy
    (el día de vencimiento vale completo, igual que `vigente_hoy`). Quien nunca tuvo plan no
    es vencido.

"Vencido hace N días" se mide desde la expiración del ÚLTIMO plan vencido del alumno, en días
de Chile (`dias_vencido`: vence hoy = 0, venció ayer = 1). Desde 31 días (`> 30`) se marca
`considerar_beneficio` para que el admin evalúe ofrecerle algo (hoy es sólo una marca de texto
en la pantalla; no promete nada por sí sola).

`es_vencido()` es la regla PURA (sin BD) y `listar()` es el espejo SQL que usa el endpoint
`GET /api/v1/fidelizacion/tenant/{tenant_id}/vencidos`. Las dos leen las MISMAS listas de
estados de `shared.estados`.
"""
import logging
from datetime import date, datetime
from typing import Final

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.core.estados import NOMBRE_PLAN_PASE, dia_chile, plan_no_es_pase
from app.models.plan import Plan
from app.models.suscripcion import Suscripcion
from app.models.usuario import Usuario
from app.services.alertas_email_service import sin_plan_en_cola
from app.services.asistencia_real import ultima_asistencia_por_alumno
from app.services.dashboard_admin import ids_alumnos_activos
from app.utils.santiago import fecha_chile, hoy_santiago
from shared.estados import (ESTADOS_SUSCRIPCION_NUNCA_VIGENTES,
                            ESTADOS_USUARIO_SIN_MRR)

logger = logging.getLogger(__name__)

# Desde CUÁNTOS días vencido se sugiere evaluar un beneficio: 30 días = todavía no,
# 31 días = sí (`dias_vencido > UMBRAL_BENEFICIO_DIAS`).
UMBRAL_BENEFICIO_DIAS: Final[int] = 30


# ── Regla PURA (sin BD): la que fijan los tests aislados ──────────────────────
def _campo(obj, nombre, defecto=None):
    """Lee `nombre` de un dict o de un objeto (mismo dato, dos formas)."""
    if isinstance(obj, dict):
        return obj.get(nombre, defecto)
    return getattr(obj, nombre, defecto)


def _dia(valor) -> date | None:
    """Día chileno de una fecha o un instante (`None` si no hay dato)."""
    if valor is None:
        return None
    if isinstance(valor, datetime):
        if valor.tzinfo is None:
            return valor.date()
        return fecha_chile(valor)
    return valor


def _es_pase(suscripcion) -> bool:
    """¿La suscripción es el "Pase de regreso"? (no cuenta como plan en la regla).

    Acepta `es_pase` ya resuelto o el nombre del plan (`plan_nombre`/`nombre_plan`).
    """
    valor = _campo(suscripcion, "es_pase")
    if valor is not None:
        return bool(valor)
    nombre = _campo(suscripcion, "plan_nombre") or _campo(suscripcion, "nombre_plan")
    return nombre == NOMBRE_PLAN_PASE


def dias_vencido(fecha_expiracion, hoy: date | None = None) -> int | None:
    """Días (Chile) desde que venció el plan: vence hoy = 0, venció ayer = 1.

    `None` si no hay fecha. Un instante se convierte a su día chileno antes de restar:
    un plan que vence el 24 a las 23:00 de Chile da 0 contra el 24, aunque en UTC ya sea
    el 25.
    """
    dia = _dia(fecha_expiracion)
    if dia is None:
        return None
    hoy = hoy or hoy_santiago()
    return (hoy - dia).days


def considerar_beneficio(dias: int | None) -> bool:
    """¿Ya pasó el umbral para evaluar un beneficio? 30 días = no, 31 = sí."""
    return dias is not None and dias > UMBRAL_BENEFICIO_DIAS


def es_vencido(alumno, suscripciones, *, plan_en_cola: bool = False,
               hoy: date | None = None) -> bool:
    """Regla PURA de "alumno vencido" (la del docstring del módulo).

    `alumno`: dict u objeto con `rol`, `es_prueba` y `estado`.
    `suscripciones`: lista de dicts/objetos con `estado`, `fecha_inicio`,
    `fecha_expiracion` y opcionalmente `es_pase` (o `plan_nombre`/`nombre_plan`).
    `plan_en_cola`: True si tiene una solicitud de plan en estado `en_cola`.
    """
    rol = _campo(alumno, "rol")
    rol = getattr(rol, "value", rol)
    if rol != "alumno":
        return False
    if bool(_campo(alumno, "es_prueba")):
        return False
    if _campo(alumno, "estado") in ESTADOS_USUARIO_SIN_MRR:
        return False
    if plan_en_cola:
        return False

    hoy = hoy or hoy_santiago()
    paso = vigente = futura = False
    for suscripcion in suscripciones or []:
        estado = _campo(suscripcion, "estado")
        estado = getattr(estado, "value", estado)
        if estado in ESTADOS_SUSCRIPCION_NUNCA_VIGENTES:
            continue
        if _es_pase(suscripcion):
            continue
        inicio = _dia(_campo(suscripcion, "fecha_inicio"))
        expiracion = _dia(_campo(suscripcion, "fecha_expiracion"))
        if expiracion is not None and expiracion < hoy:
            paso = True
        if (estado == "activo" and inicio is not None and expiracion is not None
                and inicio <= hoy <= expiracion):
            vigente = True
        if (inicio is not None and expiracion is not None
                and inicio > hoy and expiracion >= hoy):
            futura = True
    return paso and not vigente and not futura


# ── Espejo SQL (el endpoint): MISMA regla, en 3 consultas para todo el box ────
def _planes_no_pase(tenant_id: int):
    """Subconsulta: ids de planes del box que NO son el "Pase de regreso"."""
    return select(Plan.id).where(
        Plan.tenant_id == tenant_id,
        plan_no_es_pase(Plan.nombre),
    )


def _plan_vencido_existe(tenant_id: int, hoy: date):
    """EXISTS de un plan real (no Pase) con la expiración ya pasada (día Chile)."""
    return exists().where(
        Suscripcion.tenant_id == tenant_id,
        Suscripcion.usuario_id == Usuario.id,
        Suscripcion.estado.notin_(ESTADOS_SUSCRIPCION_NUNCA_VIGENTES),
        Suscripcion.plan_id.in_(_planes_no_pase(tenant_id)),
        dia_chile(Suscripcion.fecha_expiracion) < hoy,
    )


def _plan_futuro_existe(tenant_id: int, hoy: date):
    """EXISTS de un plan real (no Pase) que aún no empieza y no está vencido."""
    return exists().where(
        Suscripcion.tenant_id == tenant_id,
        Suscripcion.usuario_id == Usuario.id,
        Suscripcion.estado.notin_(ESTADOS_SUSCRIPCION_NUNCA_VIGENTES),
        Suscripcion.plan_id.in_(_planes_no_pase(tenant_id)),
        dia_chile(Suscripcion.fecha_inicio) > hoy,
        dia_chile(Suscripcion.fecha_expiracion) >= hoy,
    )


def _filas_vencidas(db: Session, tenant_id: int, hoy: date) -> list:
    """Alumnos del box que cumplen la definición (sin ordenar todavía)."""
    consulta = db.query(Usuario).filter(
        Usuario.tenant_id == tenant_id,
        Usuario.rol == "alumno",
        Usuario.es_prueba.is_(False),
        Usuario.estado.notin_(ESTADOS_USUARIO_SIN_MRR),
        _plan_vencido_existe(tenant_id, hoy),
        ~_plan_futuro_existe(tenant_id, hoy),
        # Plan en cola (pagado, espera su turno): no está vencido, está esperando.
        sin_plan_en_cola(Usuario.id, Usuario.tenant_id),
    )
    # "Plan vigente hoy": la MISMA base de "Alumnos activos" (ya excluye el Pase).
    ids_activos = ids_alumnos_activos(db, tenant_id, hoy)
    if ids_activos:
        consulta = consulta.filter(Usuario.id.notin_(list(ids_activos)))
    return consulta.all()


def _ultimo_plan_vencido_por_alumno(db: Session, tenant_id: int, ids: list,
                                    hoy: date) -> dict:
    """`{usuario_id: (nombre_del_plan, fecha_expiracion)}` del último plan vencido.

    Una sola consulta para toda la lista (sin N+1): ordena por expiración descendente y
    se queda con la PRIMERA fila de cada alumno. Sólo planes reales que no sean el Pase.
    """
    if not ids:
        return {}
    filas = (
        db.query(Suscripcion.usuario_id, Plan.nombre, Suscripcion.fecha_expiracion)
        .join(Plan, Plan.id == Suscripcion.plan_id)
        .filter(
            Suscripcion.tenant_id == tenant_id,
            Suscripcion.usuario_id.in_(ids),
            Suscripcion.estado.notin_(ESTADOS_SUSCRIPCION_NUNCA_VIGENTES),
            plan_no_es_pase(Plan.nombre),
            dia_chile(Suscripcion.fecha_expiracion) < hoy,
        )
        .order_by(Suscripcion.usuario_id.asc(),
                  Suscripcion.fecha_expiracion.desc(),
                  Suscripcion.id.desc())
        .all()
    )
    salida = {}
    for usuario_id, nombre, expiracion in filas:
        salida.setdefault(usuario_id, (nombre, expiracion))
    return salida


def listar(db: Session, tenant_id: int, hoy: date | None = None) -> dict:
    """Lista de alumnos vencidos del box, del vencimiento más reciente al más viejo.

    `hoy` se puede inyectar (tests); por defecto es el día chileno. La respuesta lleva lo
    que la pantalla muestra por fila y lo que necesita el modal de correo: `usuario_id`,
    `alumno_nombre`, `alumno_correo`, `plan_vencido`, `fecha_expiracion`, `dias_vencido`,
    `considerar_beneficio` y `ultima_asistencia` (`None` si nunca asistió; la pantalla lo
    muestra como "Sin asistencias registradas").
    """
    hoy = hoy or hoy_santiago()
    alumnos = _filas_vencidas(db, tenant_id, hoy)
    if not alumnos:
        return {"status": "success", "total": 0, "alumnos": []}

    ids = [alumno.id for alumno in alumnos]
    planes = _ultimo_plan_vencido_por_alumno(db, tenant_id, ids, hoy)
    asistencias = ultima_asistencia_por_alumno(db, tenant_id, ids)

    filas = []
    for alumno in alumnos:
        plan = planes.get(alumno.id)
        if plan is None:
            # Defensivo: no debería pasar (el EXISTS exige el mismo plan vencido).
            logger.warning("alumno %s entra a vencidos sin plan vencido resoluble",
                           alumno.id)
            continue
        nombre_plan, expiracion = plan
        dias = dias_vencido(expiracion, hoy)
        ultima = asistencias.get(alumno.id)
        dia_expiracion = _dia(expiracion)
        filas.append({
            "usuario_id": alumno.id,
            "alumno_nombre": alumno.nombre,
            "alumno_correo": alumno.correo,
            "plan_vencido": nombre_plan,
            "fecha_expiracion": str(dia_expiracion) if dia_expiracion else None,
            "dias_vencido": dias,
            "considerar_beneficio": considerar_beneficio(dias),
            "ultima_asistencia": str(ultima) if ultima else None,
        })
    filas.sort(key=lambda fila: (fila["dias_vencido"] or 0,
                                 fila["alumno_nombre"] or ""))
    return {"status": "success", "total": len(filas), "alumnos": filas}
