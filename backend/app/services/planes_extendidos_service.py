"""Planes EXTENDIDOS: alta/edición para el admin y recarga automática de ciclos.

Un plan extendido es un `Plan` con `periodo_meses` en {3, 6, 12}:
  * `plan_referencia_id` = plan base de la grilla (de ahí salen las clases/mes),
  * `duracion_dias` = periodo_meses * 30,
  * `creditos` = clases POR CICLO (las clases por mes del plan base),
  * `precio_clp` = precio TOTAL del periodo (lo fija el admin),
  * `genero = NULL` (unisex), `es_ilimitado = False`.

La recarga automática reinicia `creditos_disponibles` al cupo del ciclo nuevo
(`creditos_totales` de la suscripción) cada 30 días, descuenta del cupo las
reservas que YA existen para el ciclo que empieza (para no duplicar clases ya
pagadas con créditos del ciclo anterior) y nunca deja el saldo negativo.
"""
import logging
from datetime import datetime, timedelta

from sqlalchemy import func

from app.core.estados import no_cancelada
from app.models.clase import Clase
from app.models.plan import Plan
from app.models.reserva import Reserva
from app.models.suscripcion import Suscripcion
from app.services.auditoria_service import registrar_auditoria
# `app.utils.db_commit` importa fastapi: se carga DENTRO de las funciones que lo
# usan (no acá) porque la imagen de los crons (Dockerfile.jobs) no instala fastapi.
from app.utils.planes import (DIAS_CICLO, PERIODOS_EXTENDIDOS,
                              calcular_recarga_ciclo, clases_por_mes_de_plan,
                              nombre_plan_extendido)
from app.utils.santiago import ahora_santiago, fecha_chile

logger = logging.getLogger(__name__)


class ErrorPlanExtendido(Exception):
    """Error de negocio de un plan extendido (el endpoint lo traduce a HTTP)."""

    def __init__(self, detail: str, status_code: int = 400, motivo: str = "invalido"):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code
        self.motivo = motivo


def validar_base_para_extendido(base) -> None:
    """El plan base debe estar ACTIVO, ser comercial, tener precio y clases."""
    if base is None:
        raise ErrorPlanExtendido("El plan base no existe en este box.", 404,
                                 "base_no_encontrada")
    if getattr(base, "periodo_meses", None):
        raise ErrorPlanExtendido(
            "Un plan extendido no puede usarse como plan base.", 400,
            "base_es_extendido")
    if not getattr(base, "activo", False):
        raise ErrorPlanExtendido(
            "El plan base debe estar activo.", 400, "base_inactiva")
    if getattr(base, "es_ilimitado", False) or getattr(base, "creditos", None) is None:
        raise ErrorPlanExtendido(
            "El plan base debe tener clases (no puede ser ilimitado).", 400,
            "base_ilimitada")
    if getattr(base, "es_comercial", True) is False:
        raise ErrorPlanExtendido(
            "El plan base no es un plan comercial.", 400, "base_no_comercial")
    if int(getattr(base, "precio_clp", 0) or 0) <= 0:
        raise ErrorPlanExtendido(
            "El plan base debe tener un precio de venta.", 400, "base_sin_precio")
    if clases_por_mes_de_plan(base) <= 0:
        raise ErrorPlanExtendido(
            "El plan base debe tener clases por mes.", 400, "base_sin_clases")


def _aplicar_datos_extendido(plan: Plan, base: Plan, periodo_meses: int,
                             precio_clp: int) -> None:
    """Copia al plan extendido los datos derivados de su plan base."""
    plan.nombre = nombre_plan_extendido(base.nombre, periodo_meses)
    plan.tenant_id = base.tenant_id
    plan.plan_referencia_id = base.id
    plan.periodo_meses = periodo_meses
    plan.duracion_dias = periodo_meses * DIAS_CICLO
    plan.creditos = clases_por_mes_de_plan(base)
    plan.es_ilimitado = False
    plan.genero = None
    plan.es_comercial = True
    plan.es_estudiante = bool(getattr(base, "es_estudiante", False))
    plan.requiere_certificado_estudiante = bool(
        getattr(base, "requiere_certificado_estudiante", False))
    plan.precio_clp = int(precio_clp)
    plan.activo = True


def crear_plan_extendido(db, tenant_id: int, *, plan_base_id: int,
                         periodo_meses: int, precio_clp: int) -> Plan:
    """Crea (o reactiva) el plan extendido de un plan base + periodo."""
    if int(periodo_meses) not in PERIODOS_EXTENDIDOS:
        raise ErrorPlanExtendido(
            "Periodo inválido: usa 3 (trimestral), 6 (semestral) o 12 (anual).",
            400, "periodo_invalido")
    if int(precio_clp) <= 0:
        raise ErrorPlanExtendido(
            "El precio total del periodo debe ser mayor a 0.", 400, "precio_invalido")

    base = db.query(Plan).filter(
        Plan.id == plan_base_id,
        Plan.tenant_id == tenant_id,
    ).first()
    validar_base_para_extendido(base)

    activo = (
        db.query(Plan)
        .filter(
            Plan.tenant_id == tenant_id,
            Plan.plan_referencia_id == base.id,
            Plan.periodo_meses == int(periodo_meses),
            Plan.activo.is_(True),
        )
        .order_by(Plan.id.desc())
        .first()
    )
    if activo is not None:
        raise ErrorPlanExtendido(
            "Ya existe un plan extendido activo para ese plan base y periodo.",
            409, "duplicado_activo")

    # Sin activo para esa combinación: se reutiliza el existente (p. ej. uno
    # OCULTO creado por la carga manual). `_aplicar_datos_extendido` lo deja
    # activo=True con el precio nuevo, y como no hay otro activo el índice único
    # parcial `uq_planes_extendidos_activo` no choca.
    existente = (
        db.query(Plan)
        .filter(
            Plan.tenant_id == tenant_id,
            Plan.plan_referencia_id == base.id,
            Plan.periodo_meses == int(periodo_meses),
        )
        .order_by(Plan.id.desc())
        .first()
    )

    if existente is not None:
        plan = existente
    else:
        plan = Plan(tenant_id=tenant_id, nombre="", precio_clp=int(precio_clp),
                    creditos=0, duracion_dias=int(periodo_meses) * DIAS_CICLO,
                    activo=True)
        db.add(plan)
    _aplicar_datos_extendido(plan, base, int(periodo_meses), int(precio_clp))
    # import local: `app.utils.db_commit` importa fastapi y la imagen de los crons
    # (Dockerfile.jobs) no lo instala.
    from app.utils.db_commit import commit_o_4xx
    commit_o_4xx(
        db,
        "No se pudo crear el plan extendido: revisa el plan base y el precio.",
        unico="Ya existe un plan con ese nombre en este box.",
        contexto="crear_plan_extendido",
    )
    db.refresh(plan)
    return plan


def obtener_o_crear_plan_extendido_oculto(db, tenant_id: int, *, base: Plan,
                                          periodo_meses: int):
    """Plan extendido de la combinación (base + periodo) para una carga manual.

    Devuelve `(plan, creado)`:
      * si ya existe uno del box para esa combinación (activo o no), lo devuelve
        SIN cambiarle `activo` ni `precio_clp` (`creado=False`);
      * si no existe, crea uno OCULTO (`activo=False`) con precio provisorio
        `base.precio_clp * periodo_meses` y lo agrega a la sesión (`creado=True`).
    No commitea ni hace flush: la transacción (plan + suscripción + auditoría)
    la controla el llamador. El plan base debe venir ya validado con
    `validar_base_para_extendido`.
    """
    if int(periodo_meses) not in PERIODOS_EXTENDIDOS:
        raise ErrorPlanExtendido(
            "Periodo inválido: usa 3 (trimestral), 6 (semestral) o 12 (anual).",
            400, "periodo_invalido")
    existente = (
        db.query(Plan)
        .filter(
            Plan.tenant_id == tenant_id,
            Plan.plan_referencia_id == base.id,
            Plan.periodo_meses == int(periodo_meses),
        )
        # Si hay más de una fila histórica, preferir la publicada; si todas
        # están ocultas, la más reciente.
        .order_by(Plan.activo.desc(), Plan.id.desc())
        .first()
    )
    if existente is not None:
        return existente, False

    precio_provisorio = int(getattr(base, "precio_clp", 0) or 0) * int(periodo_meses)
    plan = Plan(
        tenant_id=tenant_id, nombre="", precio_clp=precio_provisorio,
        creditos=0, duracion_dias=int(periodo_meses) * DIAS_CICLO, activo=True,
    )
    db.add(plan)
    _aplicar_datos_extendido(plan, base, int(periodo_meses), precio_provisorio)
    # La carga manual crea el plan OCULTO (no se publica a los alumnos).
    plan.activo = False
    return plan, True


def _plan_extendido_del_box(db, tenant_id: int, plan_id: int) -> Plan:
    plan = db.query(Plan).filter(
        Plan.id == plan_id,
        Plan.tenant_id == tenant_id,
        Plan.periodo_meses.isnot(None),
    ).first()
    if plan is None:
        raise ErrorPlanExtendido("Plan extendido no encontrado.", 404,
                                 "no_encontrado")
    return plan


def editar_precio_plan_extendido(db, tenant_id: int, plan_id: int,
                                 precio_clp: int) -> Plan:
    """Edita SÓLO el precio total del periodo."""
    if int(precio_clp) <= 0:
        raise ErrorPlanExtendido(
            "El precio total del periodo debe ser mayor a 0.", 400, "precio_invalido")
    plan = _plan_extendido_del_box(db, tenant_id, plan_id)
    plan.precio_clp = int(precio_clp)
    # import local: `app.utils.db_commit` importa fastapi y la imagen de los crons
    # (Dockerfile.jobs) no lo instala.
    from app.utils.db_commit import commit_o_4xx
    commit_o_4xx(
        db,
        "No se pudo actualizar el precio del plan extendido.",
        contexto="editar_precio_plan_extendido",
    )
    db.refresh(plan)
    return plan


def cambiar_activo_plan_extendido(db, tenant_id: int, plan_id: int,
                                  activo: bool) -> Plan:
    plan = _plan_extendido_del_box(db, tenant_id, plan_id)
    if activo:
        otro = db.query(Plan).filter(
            Plan.tenant_id == tenant_id,
            Plan.plan_referencia_id == plan.plan_referencia_id,
            Plan.periodo_meses == plan.periodo_meses,
            Plan.activo.is_(True),
            Plan.id != plan.id,
        ).first()
        if otro is not None:
            raise ErrorPlanExtendido(
                "Ya existe otro plan extendido activo para ese plan base y periodo.",
                409, "duplicado_activo")
    plan.activo = bool(activo)
    # import local: `app.utils.db_commit` importa fastapi y la imagen de los crons
    # (Dockerfile.jobs) no lo instala.
    from app.utils.db_commit import commit_o_4xx
    commit_o_4xx(
        db,
        "No se pudo cambiar el estado del plan extendido.",
        contexto="cambiar_activo_plan_extendido",
    )
    db.refresh(plan)
    return plan


# ══════════════════════════════════════════════════════════════════════════════
# Recarga automática de ciclos (cron diario)
# ══════════════════════════════════════════════════════════════════════════════


def reservadas_en_ciclo(db, suscripcion, inicio_ciclo) -> int:
    """Reservas VIVAS ya hechas para el ciclo que empieza (clases del ciclo).

    Cuenta reservas del alumno pagadas con créditos (`tokens_gastados > 0`) de
    ESTA suscripción cuya clase cae en `[inicio_ciclo, inicio_ciclo + 30 días)`.
    Se descuentan del cupo que se recarga para no duplicar clases ya reservadas
    para el ciclo nuevo. `inicio_ciclo` es un datetime (o fecha) en día de Chile.
    """
    if suscripcion is None or inicio_ciclo is None:
        return 0
    inicio_dia = (fecha_chile(inicio_ciclo)
                  if isinstance(inicio_ciclo, datetime) else inicio_ciclo)
    fin_exclusivo = inicio_dia + timedelta(days=DIAS_CICLO)
    cantidad = (
        db.query(func.count(Reserva.id))
        .join(Clase, Clase.id == Reserva.clase_id)
        .filter(
            Reserva.tenant_id == suscripcion.tenant_id,
            Reserva.suscripcion_id == suscripcion.id,
            Reserva.alumno_id == suscripcion.usuario_id,
            Reserva.tokens_gastados > 0,
            no_cancelada(Reserva.estado),
            Clase.tenant_id == suscripcion.tenant_id,
            Clase.fecha >= inicio_dia,
            Clase.fecha < fin_exclusivo,
        )
        .scalar()
    )
    return int(cantidad or 0)


def _iso(valor):
    return valor.isoformat() if isinstance(valor, datetime) else valor


def recargar_planes_extendidos(db, ahora=None) -> dict:
    """Recarga las clases del nuevo ciclo de cada suscripción extendida vencida.

    Corre una vez al día (Cron Job). Idempotente: al avanzar `proxima_recarga` y
    descontar `recargas_pendientes`, una segunda corrida el mismo día no vuelve a
    recargar. Cada suscripción se procesa en su propia transacción con
    `FOR UPDATE SKIP LOCKED`: un error en una NO frena las demás (se hace
    rollback sólo de esa fila y se registra el error).

    Escribe una fila de auditoría por recarga (`accion='UPDATE'`,
    `entidad='suscripcion'`, detalle con `accion='recarga_ciclo'` y antes/después).
    """
    ahora = ahora or ahora_santiago()
    resultado = {
        "revisadas": 0,
        "recargadas": 0,
        "errores": 0,
        "recargas": [],
        "errores_detalle": [],
    }

    ids = [
        fila[0]
        for fila in db.query(Suscripcion.id).filter(
            Suscripcion.estado == "activo",
            Suscripcion.proxima_recarga.isnot(None),
            Suscripcion.proxima_recarga <= ahora,
            Suscripcion.recargas_pendientes.isnot(None),
            Suscripcion.recargas_pendientes > 0,
            Suscripcion.fecha_expiracion > ahora,
        ).order_by(Suscripcion.id).all()
    ]
    resultado["revisadas"] = len(ids)

    for suscripcion_id in ids:
        try:
            sub = (
                db.query(Suscripcion)
                .filter(Suscripcion.id == suscripcion_id)
                .with_for_update(skip_locked=True)
                .first()
            )
            if sub is None:
                # Otra instancia lo está procesando (o ya no existe): se salta.
                db.rollback()
                continue

            estado = getattr(sub.estado, "value", sub.estado)
            if (estado != "activo"
                    or sub.proxima_recarga is None
                    or sub.proxima_recarga > ahora
                    or sub.recargas_pendientes is None
                    or sub.recargas_pendientes <= 0
                    or sub.fecha_expiracion is None
                    or sub.fecha_expiracion <= ahora):
                db.rollback()
                continue

            calculo = calcular_recarga_ciclo(
                proxima_recarga=sub.proxima_recarga,
                recargas_pendientes=sub.recargas_pendientes,
                fecha_expiracion=sub.fecha_expiracion,
                ahora=ahora,
                creditos_totales=sub.creditos_totales,
                reservadas_en_ciclo=0,
            )
            if not calculo["recargar"]:
                db.rollback()
                continue

            reservadas = reservadas_en_ciclo(db, sub, calculo["inicio_ciclo"])
            if reservadas:
                calculo = calcular_recarga_ciclo(
                    proxima_recarga=sub.proxima_recarga,
                    recargas_pendientes=sub.recargas_pendientes,
                    fecha_expiracion=sub.fecha_expiracion,
                    ahora=ahora,
                    creditos_totales=sub.creditos_totales,
                    reservadas_en_ciclo=reservadas,
                )

            antes = {
                "creditos_disponibles": sub.creditos_disponibles,
                "proxima_recarga": _iso(sub.proxima_recarga),
                "recargas_pendientes": sub.recargas_pendientes,
            }
            sub.creditos_disponibles = calculo["creditos_disponibles"]
            sub.proxima_recarga = calculo["proxima_recarga"]
            sub.recargas_pendientes = calculo["recargas_pendientes"]
            db.flush()
            despues = {
                "creditos_disponibles": calculo["creditos_disponibles"],
                "proxima_recarga": _iso(calculo["proxima_recarga"]),
                "recargas_pendientes": calculo["recargas_pendientes"],
            }
            registrar_auditoria(
                db,
                tenant_id=sub.tenant_id,
                usuario_id=None,
                accion="UPDATE",
                entidad="suscripcion",
                entidad_id=sub.id,
                detalle={
                    "accion": "recarga_ciclo",
                    "plan_id": sub.plan_id,
                    "usuario_id": sub.usuario_id,
                    "ciclos_avanzados": calculo["ciclos_avanzados"],
                    "inicio_ciclo": _iso(calculo["inicio_ciclo"]),
                    "reservadas_en_ciclo": reservadas,
                    "antes": antes,
                    "despues": despues,
                },
            )
            db.commit()
            resultado["recargadas"] += 1
            resultado["recargas"].append({
                "suscripcion_id": suscripcion_id,
                "ciclos_avanzados": calculo["ciclos_avanzados"],
                "creditos_disponibles": calculo["creditos_disponibles"],
                "proxima_recarga": despues["proxima_recarga"],
                "recargas_pendientes": calculo["recargas_pendientes"],
                "reservadas_en_ciclo": reservadas,
            })
            logger.info(
                "Suscripción #%s recargada: %s ciclo(s), %s clases, "
                "próxima recarga %s",
                suscripcion_id, calculo["ciclos_avanzados"],
                calculo["creditos_disponibles"],
                despues["proxima_recarga"])
        except Exception as error:  # noqa: BLE001 - aislar por suscripción
            db.rollback()
            resultado["errores"] += 1
            resultado["errores_detalle"].append(
                {"suscripcion_id": suscripcion_id, "error": str(error)[:300]})
            logger.exception(
                "Error al recargar el ciclo de la suscripción #%s",
                suscripcion_id)

    return resultado
