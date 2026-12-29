"""Planes EXTENDIDOS: alta/edición para el admin y recarga automática de ciclos.

Un plan extendido es un `Plan` con `periodo_meses` en {3, 6, 12}:
  * `plan_referencia_id` = plan base de la grilla (de ahí salen las clases/mes),
  * `duracion_dias` = periodo_meses * 30,
  * `creditos` = clases POR CICLO (las clases por mes del plan base) o `NULL`
    cuando el base es ILIMITADO (el extendido hereda `es_ilimitado=True`),
  * `precio_clp` = precio TOTAL del periodo (lo fija el admin),
  * `genero = NULL` (unisex), `disciplina_id` y marca de estudiante heredados
    del plan base.

Un extendido ILIMITADO no tiene recargas: su suscripción nace con
`creditos_totales`/`creditos_disponibles` NULL, `proxima_recarga` NULL y
`recargas_pendientes` NULL, y el cron lo ignora.

La recarga automática reinicia `creditos_disponibles` al cupo EFECTIVO del ciclo
nuevo (`creditos_totales` del plan + `clases_extra_mes` de la suscripción, p. ej.
12 + 4 = 16) cada 30 días, descuenta del cupo las reservas que YA existen para el
ciclo que empieza (para no duplicar clases ya pagadas con créditos del ciclo
anterior) y nunca deja el saldo negativo.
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
from app.utils.planes import (CLASES_ESPECIAL_MAX, CLASES_ESPECIAL_MIN,
                              DIAS_CICLO, PERIODOS_EXTENDIDOS,
                              calcular_recarga_ciclo, clases_por_mes_de_plan,
                              nombre_plan_especial_migracion,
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


def base_es_ilimitada(base) -> bool:
    """¿El plan base es ILIMITADO? `es_ilimitado=True` o `creditos NULL`."""
    if base is None:
        return False
    return (bool(getattr(base, "es_ilimitado", False))
            or getattr(base, "creditos", None) is None)


def validar_base_para_extendido(base) -> None:
    """El plan base debe estar ACTIVO, ser comercial, tener precio y clases.

    Un plan base ILIMITADO (Full, Musculación ilimitada, Open Box ilimitado) es
    válido: su extendido hereda `es_ilimitado=True` y `creditos=NULL`. Los
    planes con cupo deben tener clases por mes (> 0).
    """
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
    if getattr(base, "es_comercial", True) is False:
        raise ErrorPlanExtendido(
            "El plan base no es un plan comercial.", 400, "base_no_comercial")
    if int(getattr(base, "precio_clp", 0) or 0) <= 0:
        raise ErrorPlanExtendido(
            "El plan base debe tener un precio de venta.", 400, "base_sin_precio")
    if base_es_ilimitada(base):
        return
    if clases_por_mes_de_plan(base) <= 0:
        raise ErrorPlanExtendido(
            "El plan base debe tener clases por mes.", 400, "base_sin_clases")


def _aplicar_datos_extendido(plan: Plan, base: Plan, periodo_meses: int,
                             precio_clp: int) -> None:
    """Copia al plan extendido los datos derivados de su plan base.

    Un base ilimitado produce un extendido ilimitado (`es_ilimitado=True`,
    `creditos=NULL`, sin recarga). En ambos casos se hereda la disciplina
    (reserva restringida, p. ej. Open Box) y la marca de estudiante.
    """
    ilimitado = base_es_ilimitada(base)
    plan.nombre = nombre_plan_extendido(base.nombre, periodo_meses)
    plan.tenant_id = base.tenant_id
    plan.plan_referencia_id = base.id
    plan.periodo_meses = periodo_meses
    plan.duracion_dias = periodo_meses * DIAS_CICLO
    plan.creditos = None if ilimitado else clases_por_mes_de_plan(base)
    plan.es_ilimitado = ilimitado
    plan.genero = None
    plan.disciplina_id = getattr(base, "disciplina_id", None)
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


def validar_especial_migracion(clases_por_ciclo, periodo_meses: int,
                                es_ilimitado: bool = False):
    """Valida un plan ESPECIAL de migración y devuelve `(periodo, clases)`.

    * `periodo_meses` debe ser 3, 6 o 12.
    * Full (`es_ilimitado=True`): sin número de clases (`clases=None`).
    * Con cupo: `clases_por_ciclo` entero entre 1 y 30 (no bool, no fracción).
    """
    try:
        periodo = int(periodo_meses)
    except (TypeError, ValueError):
        raise ErrorPlanExtendido(
            "Periodo inválido: usa 3 (trimestral), 6 (semestral) o 12 (anual).",
            400, "periodo_invalido")
    if periodo not in PERIODOS_EXTENDIDOS:
        raise ErrorPlanExtendido(
            "Periodo inválido: usa 3 (trimestral), 6 (semestral) o 12 (anual).",
            400, "periodo_invalido")
    if es_ilimitado:
        if clases_por_ciclo is not None:
            raise ErrorPlanExtendido(
                "Un plan Full (ilimitado) no lleva número de clases.",
                400, "clases_invalidas")
        return periodo, None
    mensaje = ("Las clases por ciclo deben ser un entero entre "
               f"{CLASES_ESPECIAL_MIN} y {CLASES_ESPECIAL_MAX}.")
    if isinstance(clases_por_ciclo, bool) or clases_por_ciclo is None:
        raise ErrorPlanExtendido(mensaje, 400, "clases_invalidas")
    try:
        clases = int(clases_por_ciclo)
    except (TypeError, ValueError):
        raise ErrorPlanExtendido(mensaje, 400, "clases_invalidas")
    if isinstance(clases_por_ciclo, float) and not clases_por_ciclo.is_integer():
        raise ErrorPlanExtendido(mensaje, 400, "clases_invalidas")
    if clases < CLASES_ESPECIAL_MIN or clases > CLASES_ESPECIAL_MAX:
        raise ErrorPlanExtendido(mensaje, 400, "clases_invalidas")
    return periodo, clases


def obtener_o_crear_plan_especial_migracion(
        db, tenant_id: int, *, clases_por_ciclo=None, periodo_meses: int,
        es_ilimitado: bool = False):
    """Plan ESPECIAL de migración reutilizable y OCULTO. Devuelve `(plan, creado)`.

    No depende de un plan base ni exige precio/comercialidad: son planes de
    traspaso sin cobro (para alumnos migrados). Se busca por la MISMA huella
    (tenant, créditos, periodo, ilimitado, `es_comercial=false`,
    `plan_referencia_id=NULL`) porque el índice `uq_planes_extendidos_activo` no
    cubre los planes ocultos con referencia NULL: si existe se reutiliza sin
    tocar `activo` ni precio; si no, se crea con `activo=false`, `es_comercial=false`,
    `precio_clp=0`, `plan_referencia_id=NULL`, `periodo_meses=3/6/12`,
    `creditos=N` (o `NULL` en Full) y `es_ilimitado=true` sólo en Full.

    No commitea ni hace flush: la transacción la controla el llamador.
    """
    periodo, clases = validar_especial_migracion(
        clases_por_ciclo, periodo_meses, es_ilimitado)
    ilimitado = bool(es_ilimitado)
    filtros = [
        Plan.tenant_id == tenant_id,
        Plan.plan_referencia_id.is_(None),
        Plan.periodo_meses == periodo,
        Plan.es_comercial.is_(False),
        Plan.es_ilimitado.is_(ilimitado),
        Plan.creditos.is_(None) if ilimitado else Plan.creditos == clases,
    ]
    existente = (
        db.query(Plan)
        .filter(*filtros)
        .order_by(Plan.activo.desc(), Plan.id.desc())
        .first()
    )
    if existente is not None:
        return existente, False

    plan = Plan(
        tenant_id=tenant_id,
        nombre=nombre_plan_especial_migracion(
            clases, periodo, es_ilimitado=ilimitado),
        creditos=None if ilimitado else clases,
        es_ilimitado=ilimitado,
        genero=None,
        es_estudiante=False,
        requiere_certificado_estudiante=False,
        precio_clp=0,
        duracion_dias=periodo * DIAS_CICLO,
        activo=False,
        plan_referencia_id=None,
        periodo_meses=periodo,
        es_comercial=False,
    )
    db.add(plan)
    return plan, True


def resolver_plan_para_carga_extendida(
        db, tenant_id: int, *, plan_base_id=None, clases_por_ciclo=None,
        periodo_meses: int, es_ilimitado: bool = False):
    """Resuelve el plan de una carga manual y devuelve `(plan_ext, base, creado)`.

    * Con `plan_base_id`: flujo de siempre; valida el base con
      `validar_base_para_extendido` (activo, comercial, precio > 0, con clases) y
      reutiliza/crea el extendido oculto de (base + periodo).
    * Sin `plan_base_id`: plan ESPECIAL de migración (sin base ni precio); exige
      `clases_por_ciclo` (1..30) o `es_ilimitado=True` (Full). Devuelve `base=None`.
    """
    if plan_base_id is not None:
        if clases_por_ciclo is not None or es_ilimitado:
            raise ErrorPlanExtendido(
                "No combines un plan base con un plan especial de migración.",
                400, "opciones_incompatibles")
        base = db.query(Plan).filter(
            Plan.id == plan_base_id,
            Plan.tenant_id == tenant_id,
        ).first()
        validar_base_para_extendido(base)
        plan, creado = obtener_o_crear_plan_extendido_oculto(
            db, tenant_id, base=base, periodo_meses=periodo_meses)
        return plan, base, creado

    if clases_por_ciclo is None and not es_ilimitado:
        raise ErrorPlanExtendido(
            "Elige un plan base o un plan especial de migración "
            "(clases por ciclo o Full).",
            400, "plan_requerido")
    plan, creado = obtener_o_crear_plan_especial_migracion(
        db, tenant_id, clases_por_ciclo=clases_por_ciclo,
        periodo_meses=periodo_meses, es_ilimitado=es_ilimitado)
    return plan, None, creado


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
    recargar. Las suscripciones ILIMITADAS (extendido ilimitado, p. ej. Full)
    tienen `creditos_totales`, `proxima_recarga` y `recargas_pendientes` NULL:
    se ignoran sin error. Cada suscripción se procesa en su propia transacción
    con `FOR UPDATE SKIP LOCKED`: un error en una NO frena las demás (se hace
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
            # Los ilimitados (creditos_totales NULL) no tienen ciclos que recargar.
            Suscripcion.creditos_totales.isnot(None),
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
                    or sub.creditos_totales is None
                    or sub.proxima_recarga is None
                    or sub.proxima_recarga > ahora
                    or sub.recargas_pendientes is None
                    or sub.recargas_pendientes <= 0
                    or sub.fecha_expiracion is None
                    or sub.fecha_expiracion <= ahora):
                db.rollback()
                continue

            extra = int(getattr(sub, "clases_extra_mes", 0) or 0)
            calculo = calcular_recarga_ciclo(
                proxima_recarga=sub.proxima_recarga,
                recargas_pendientes=sub.recargas_pendientes,
                fecha_expiracion=sub.fecha_expiracion,
                ahora=ahora,
                creditos_totales=sub.creditos_totales,
                reservadas_en_ciclo=0,
                clases_extra_mes=extra,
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
                    clases_extra_mes=extra,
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
                    # Cupo efectivo aplicado en esta recarga (plan + extra).
                    "creditos_totales": sub.creditos_totales,
                    "clases_extra_mes": extra,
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
                "clases_extra_mes": extra,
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
