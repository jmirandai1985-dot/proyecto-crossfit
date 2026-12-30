import logging
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import text
from typing import List, Optional
from datetime import date

from app.api.v1.horarios import _validar_cruce_coach
from app.db.database import get_db
from app.models.clase import Clase
from app.models.coach_disciplina import CoachDisciplina
from app.models.disciplina import Disciplina
from app.models.horario_base import HorarioBase
from app.models.plan import Plan
from app.models.suscripcion import Suscripcion
from app.core.estados import da_acceso_hoy
from app.services import asignaciones_clases as asignaciones
from app.services.asignaciones_clases import (
    ORIGEN_ADMIN,
    ORIGEN_COACH,
    marca_cobertura,
)
from app.services.auditoria_service import registrar_auditoria
from app.services.asistentes_clases import (
    asistentes_por_clase,
    validar_rango_asistentes,
)
from app.schemas import clase as schemas
from app.core.dependencies import (
    verificar_coach_disciplina, get_current_coach, get_current_user,
)
from app.utils.santiago import hoy_santiago   # HOY en Chile (la TZ del proceso es UTC)
# Auditoría 1.1: un choque de UNIQUE/FK/CHECK es un 400/409 del cliente, no un 500.
from app.utils.db_commit import commit_o_4xx, flush_o_4xx

logger = logging.getLogger("uvicorn.clases")

router = APIRouter(tags=["Clases"])


def es_sala_libre(requiere_coach, es_open_box) -> bool:
    """True si la disciplina es de SALA LIBRE (Open Box / Musculacion).

    Se decide con los flags de `disciplinas` (`requiere_coach=False` O
    `es_open_box=True`), NO por nombre: misma idea que
    `horarios._disciplina_sin_solapamiento`. Si no llegan los flags (clase sin
    disciplina / `disciplina_id` NULL) NO es sala libre. Levantamiento Olimpico
    y GAP tienen coach y quedan fuera.
    """
    return requiere_coach is False or es_open_box is True


def resolver_coach_nombre(row, coach_fallback_por_disciplina):
    """(coach_nombre, sala_libre) de una fila de `GET /clases`.

    - En una sala libre NO se aplica el respaldo por disciplina: sin `coach_id`
      real el nombre queda en `None` (la tarjeta del alumno muestra "Sala libre").
    - El resto conserva el respaldo de siempre: si la clase no tiene coach, se
      usa el UNICO coach activo de esa disciplina (si lo hay).
    - Si la clase tiene `coach_id` real, su `coach_nombre` no se toca nunca.
    """
    sala_libre = es_sala_libre(
        getattr(row, "disciplina_requiere_coach", None),
        getattr(row, "disciplina_es_open_box", None),
    )
    coach_nombre = row.coach_nombre
    if (row.coach_id is None and row.disciplina_id is not None
            and not sala_libre):
        coach_nombre = coach_fallback_por_disciplina.get(row.disciplina_id, None)
    return coach_nombre, sala_libre


@router.get("/", response_model=List[schemas.ClaseListItem])
def listar_clases(
    db: Session = Depends(get_db),
    tenant_id: Optional[int] = Query(None),
    disciplina_id: Optional[int] = Query(
        None, description="Filtrar por disciplina"),
    coach_id: Optional[int] = Query(None),
    fecha: Optional[date] = Query(
        None, description="Filtrar por fecha unica (YYYY-MM-DD)"),
    fecha_desde: Optional[date] = Query(
        None, description="Filtrar desde fecha (YYYY-MM-DD)"),
    fecha_hasta: Optional[date] = Query(
        None, description="Filtrar hasta fecha (YYYY-MM-DD)"),
    solo_con_cupo: Optional[bool] = Query(
        None, description="Solo clases con cupos disponibles"),
    generar: bool = Query(
        False,
        description="Generar las clases faltantes del rango desde horarios_base. "
                    "OPT-IN (default false): un GET no debe escribir. Para forzar la "
                    "generacion usar POST /horarios/generar-clases-dia."),
    skip: int = Query(0),
    limit: int = Query(100),
    current_user: dict = Depends(get_current_user),
):
    # 🔒 SEGURIDAD: tenant_id SIEMPRE del token JWT (nunca del query).
    tenant_id = current_user["tenant_id"]

    # ── RESPALDO AUTOMÁTICO: Si se consulta un rango y faltan clases,
    #    se generan automáticamente desde horarios_base ──
    try:
        if generar:
            from datetime import timedelta
            from app.services.generar_clases import DIAS_ANTICIPACION
            hoy = hoy_santiago()
            # ¿Qué rango se está consultando?
            rango_desde = fecha_desde if fecha_desde is not None else (
                fecha if fecha is not None else hoy)
            rango_hasta = fecha_hasta if fecha_hasta is not None else (
                fecha if fecha is not None else hoy)

            # Determinar si debemos auto-generar:
            #  - Si el rango consultado es futuro (rango_desde > hoy), generar para ESE rango.
            #  - Si el rango incluye hoy o días cercanos, generar hasta hoy+28 (4 semanas).
            debe_generar = False
            gen_desde = None
            gen_hasta = None

            if fecha is not None:
                # Consulta de un solo día: generar solo ese día si faltan clases
                debe_generar = True
                gen_desde = fecha
                gen_hasta = fecha
            elif rango_desde is not None and rango_hasta is not None:
                # Consulta de rango: generamos SIEMPRE el rango consultado
                # (no solo [hoy, hoy+28]) para que navegar a semanas futuras funcione.
                debe_generar = True
                gen_desde = rango_desde
                gen_hasta = rango_hasta
                # Si el rango empieza antes/igual que hoy, aseguramos también hasta hoy+28
                if gen_desde <= hoy:
                    gen_hasta = max(gen_hasta, hoy + timedelta(days=DIAS_ANTICIPACION))

            if debe_generar and gen_desde is not None and gen_hasta is not None:
                from app.services.generar_clases import generar_clases_para_rango

                # Verificar si ALGUNA fecha del rango [gen_desde, gen_hasta] está incompleta
                faltan_clases = False
                f = gen_desde
                while f <= gen_hasta:
                    if f.weekday() == 6:  # domingo, skip
                        f += timedelta(days=1)
                        continue
                    # Contar clases existentes para esta fecha
                    count_clases = db.execute(
                        text(
                            "SELECT COUNT(*) FROM clases WHERE tenant_id = :tenant_id AND fecha = :fecha"),
                        {"tenant_id": tenant_id, "fecha": f}
                    ).scalar()
                    # Contar horarios_base activos para este día de semana
                    count_horarios = db.execute(
                        text(
                            "SELECT COUNT(*) FROM horarios WHERE tenant_id = :tenant_id AND dia_semana = :ds AND activo = true"),
                        {"tenant_id": tenant_id, "ds": f.weekday()}
                    ).scalar()
                    if count_clases < count_horarios:
                        faltan_clases = True
                        logger.info(
                            f"🔍 [Auto-generación] {f} tiene {count_clases}/{count_horarios} clases (faltan {count_horarios - count_clases})")
                        break
                    f += timedelta(days=1)

                if faltan_clases:
                    logger.info(
                        f"🔄 [Auto-generación] Faltan clases en el rango [{gen_desde} -> {gen_hasta}], generando desde horarios_base...")
                    resultado = generar_clases_para_rango(
                        db, tenant_id, fecha_desde=gen_desde, fecha_hasta=gen_hasta)
                    if resultado["creadas"] > 0:
                        logger.info(
                            f"✅ [Auto-generación] Creadas {resultado['creadas']} clases (tenant={tenant_id})")
                    else:
                        logger.info(
                            f"ℹ️ [Auto-generación] {resultado['message']}")
                else:
                    logger.info(
                        f"✅ [Auto-generación] Rango completo, no es necesario generar")
    except Exception as e:
        logger.error(
            f"❌ [Auto-generación] Error al generar clases automáticamente: {e}", exc_info=True)

    conditions = ["c.tenant_id = :tenant_id"]
    query_params = {"tenant_id": tenant_id, "limit": limit, "skip": skip}
    if disciplina_id is not None:
        conditions.append("c.disciplina_id = :disciplina_id")
        query_params["disciplina_id"] = disciplina_id
    if coach_id is not None:
        # ── "MIS clases" = las TRES formas en que una clase puede ser del coach ──
        #   1. me la asignaron a mí (`clases.coach_id`: el admin desde Supervisión, o yo al
        #      tomarla con `alcance=clase`);
        #   2. el HORARIO recurrente me tiene vigente (`horarios_coach`: cubre las clases
        #      ya generadas de ese horario);
        #   3. es de una disciplina que dicto (`coach_disciplinas`): el "pool" que puedo
        #      tomar aunque todavía no tenga coach.
        # ANTES sólo miraba (3). Consecuencia real: una clase que el admin me asignaba —o
        # que yo mismo tomaba— de una disciplina que no estaba en mi lista NO aparecía en
        # mi propio panel (200 OK con lista vacía). Reportado en PROD (2026-10-14): la
        # coach no tenía clases de su única disciplina (Gap, sin horarios cargados) y sus
        # clases asignadas no se contaban → "Clases hoy / Alumnos activos / En riesgo" en 0.
        # El subquery de disciplinas lleva `tenant_id` para no cruzar boxes.
        # ⚠️ Estas 3 vías están espejadas en `clases_service.condicion_mis_clases` (la versión
        # ORM que usa `/asistencia/clases-hoy` y los candados de la pestaña Asistencia): si
        # cambia una, cambia la otra — `tests/test_asistencia_clases_hoy.py` comprueba que los
        # dos endpoints devuelven el MISMO conjunto para el mismo coach.
        conditions.append(
            "(c.coach_id = :coach_id"
            " OR hco.coach_id = :coach_id"
            " OR c.disciplina_id IN (SELECT disciplina_id FROM coach_disciplinas"
            " WHERE coach_id = :coach_id AND activo = true"
            " AND tenant_id = c.tenant_id))")
        query_params["coach_id"] = coach_id
    if fecha is not None:
        conditions.append("c.fecha = :fecha")
        query_params["fecha"] = fecha
    if fecha_desde is not None:
        conditions.append("c.fecha >= :fecha_desde")
        query_params["fecha_desde"] = fecha_desde
    if fecha_hasta is not None:
        conditions.append("c.fecha <= :fecha_hasta")
        query_params["fecha_hasta"] = fecha_hasta
    if solo_con_cupo:
        # "Con cupos disponibles" incluye las clases SIN TOPE (migración 066:
        # Musculación / Open Box siempre tienen lugar). Si no, el `NULL < NULL`
        # las dejaría afuera y el alumno no las vería como reservables.
        conditions.append(
            "(c.cupo_maximo IS NULL"
            " OR c.asistentes_confirmados < c.cupo_maximo)")
    # ── Alumno: sólo ve clases que sus planes vigentes permiten reservar ────
    # Si tiene algún plan sin disciplina (o no tiene planes), no se filtra nada:
    # la vista de siempre queda igual. Si todos sus planes vigentes restringen
    # disciplina, sólo se muestran clases de esas disciplinas.
    rol_actual = current_user.get("rol")
    rol_actual = getattr(rol_actual, "value", rol_actual)
    if str(rol_actual or "").lower() == "alumno":
        filas_planes = db.query(Plan.disciplina_id).join(
            Suscripcion, Suscripcion.plan_id == Plan.id
        ).filter(
            Suscripcion.tenant_id == tenant_id,
            Suscripcion.usuario_id == current_user["usuario_id"],
            da_acceso_hoy(Suscripcion.estado, Suscripcion.fecha_expiracion),
        ).all()
        if filas_planes:
            tiene_general = any(disciplina_id is None
                                for (disciplina_id,) in filas_planes)
            if not tiene_general:
                permitidas = sorted({int(disciplina_id)
                                     for (disciplina_id,) in filas_planes
                                     if disciplina_id is not None})
                if permitidas:
                    marcadores = []
                    for indice, disciplina_id in enumerate(permitidas):
                        clave = f"disc_alumno_{indice}"
                        marcadores.append(f":{clave}")
                        query_params[clave] = disciplina_id
                    conditions.append(
                        f"c.disciplina_id IN ({', '.join(marcadores)})")
                else:
                    conditions.append("1 = 0")
    where_clause = "WHERE " + " AND ".join(conditions) if conditions else ""
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    query = text(f"""
        SELECT c.id, c.fecha, c.hora_inicio, c.hora_fin, c.disciplina_id, c.coach_id,
               c.wod_id,
               COALESCE(w.titulo, '') AS wod_titulo,
               c.cupo_maximo, c.cupo_original, c.asistentes_confirmados, c.cancelada,
               c.horario_base_id, c.tenant_id, c.created_at, c.updated_at,
               d.nombre AS disciplina_nombre,
               d.tipo_formulario AS disciplina_tipo_formulario,
               d.requiere_coach AS disciplina_requiere_coach,
               d.es_open_box AS disciplina_es_open_box,
               u.nombre AS coach_nombre,
               -- B2: quién y cómo se asignó el coach (✅ coach / 🟦 admin)
               c.asignacion_origen, c.asignada_por, c.asignada_en,
               -- B2: coach VIGENTE del horario recurrente (si lo hay)
               hco.coach_id AS horario_coach_id,
               uco.nombre AS horario_coach_nombre,
               CASE WHEN EXISTS (
                   SELECT 1 FROM cobertura_emergencia ce
                   WHERE ce.clase_id = c.id AND ce.tenant_id = c.tenant_id
               ) THEN true ELSE false END AS cobertura_emergencia
        FROM clases c
        LEFT JOIN disciplinas d ON c.disciplina_id = d.id
        LEFT JOIN usuarios u ON c.coach_id = u.id
        LEFT JOIN wods w ON c.wod_id = w.id
        -- Vigencia del horario que cubre ESTA fecha (migración 043)
        LEFT JOIN horarios_coach hco
               ON hco.horario_id = c.horario_base_id
              AND hco.tenant_id = c.tenant_id
              AND hco.vigente_desde <= c.fecha
              AND (hco.vigente_hasta IS NULL OR hco.vigente_hasta >= c.fecha)
        LEFT JOIN usuarios uco ON uco.id = hco.coach_id
        {where_clause}
        ORDER BY c.fecha DESC, c.hora_inicio ASC
        LIMIT :limit OFFSET :skip
    """)  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros
    rows = db.execute(query, query_params).fetchall()

    # ── Fix N+1: precomputar en UNA sola query el coach unico activo por
    #    disciplina (fallback para clases sin coach_id asignado), evitando
    #    una query dentro del loop por cada clase. ──
    coach_fallback_por_disciplina = {}
    if rows:
        filas_fallback = db.execute(
            text("""
                SELECT cd.disciplina_id, u.nombre
                FROM coach_disciplinas cd
                JOIN usuarios u ON u.id = cd.coach_id
                WHERE cd.tenant_id = :tenant_id
                  AND cd.activo = true
                  AND u.estado = 'activo'
                GROUP BY cd.disciplina_id, u.nombre
            """),
            {"tenant_id": tenant_id}
        ).fetchall()
        from collections import defaultdict
        nombres_por_disc = defaultdict(list)
        for fdisc, fnombre in filas_fallback:
            nombres_por_disc[fdisc].append(fnombre)
        for disc_id, nombres in nombres_por_disc.items():
            if len(nombres) == 1:
                coach_fallback_por_disciplina[disc_id] = nombres[0]

    result = []
    for row in rows:
        # Fallback: si la clase NO tiene coach, usar el UNICO coach activo
        # de esa disciplina (visible en el dict precomputado = 1 sola query).
        # Las salas libres (Open Box / Musculacion) NO usan ese respaldo:
        # `resolver_coach_nombre` devuelve ademas la bandera `sala_libre`.
        coach_nombre, sala_libre = resolver_coach_nombre(
            row, coach_fallback_por_disciplina)
        result.append({
            "id": row.id,
            "fecha": row.fecha,
            "hora_inicio": row.hora_inicio,
            "hora_fin": row.hora_fin,
            "disciplina_id": row.disciplina_id,
            "coach_id": row.coach_id,
            # B4: horario recurrente de la clase. La consulta ya lo traía, pero al
            # no viajar en la respuesta el panel Coach no podía ofrecer
            # "tomar/soltar TODOS los [día] [hora]" (esa opción sólo tiene
            # sentido si la clase viene de un horario fijo).
            "horario_base_id": row.horario_base_id,
            "wod_id": row.wod_id,
            # Título del WOD publicado ('' si no tiene): la tarjeta del panel Coach
            # lo usa para mostrar el nombre real en vez de "WOD #<id>".
            "wod_titulo": row.wod_titulo,
            "cupo_maximo": row.cupo_maximo,
            "cupo_original": row.cupo_original,
            "asistentes_confirmados": row.asistentes_confirmados,
            "cancelada": row.cancelada,
            "disciplina_nombre": row.disciplina_nombre,
            "disciplina_tipo_formulario": row.disciplina_tipo_formulario,
            "coach_nombre": coach_nombre,
            # Sala libre (sin coach) por flags de la disciplina: la tarjeta del
            # alumno muestra "Sala libre" en vez de "Con <coach>" o "Sin coach".
            "sala_libre": sala_libre,
            "cobertura_emergencia": bool(row.cobertura_emergencia),
            # B2: cómo se asignó el coach (marca ✅/🟦 de Supervisión) + si el
            # horario recurrente tiene coach vigente (migración 043).
            "asignacion_origen": row.asignacion_origen,
            "asignada_por": row.asignada_por,
            "asignada_en": row.asignada_en,
            "horario_coach_id": row.horario_coach_id,
            "horario_coach_nombre": row.horario_coach_nombre,
            "marca": marca_cobertura(row.coach_id, row.asignacion_origen,
                                     bool(row.cobertura_emergencia)),
        })
    return result


@router.get("/asistentes", response_model=schemas.AsistentesClasesResponse)
def asistentes_clases(
    fecha_desde: date = Query(..., description="Primer día del rango (YYYY-MM-DD)"),
    fecha_hasta: date = Query(..., description="Último día del rango (YYYY-MM-DD)"),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Quién reservó cada clase del rango (grilla móvil de reserva).

    Lo puede consultar CUALQUIER usuario autenticado del box. El `tenant_id`
    sale SIEMPRE del token (nunca de la query). Cada asistente viaja SOLO con
    `alumno_id` y `nombre`: el `response_model` descarta cualquier campo extra.

    Rango máximo: 14 días. Si `fecha_hasta` es anterior a `fecha_desde` o el
    rango se pasa del tope, responde 422 con el motivo en español.
    """
    # 🔒 SEGURIDAD: tenant_id SIEMPRE del token JWT.
    tenant_id = current_user["tenant_id"]
    try:
        validar_rango_asistentes(fecha_desde, fecha_hasta)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error))

    return {
        "asistentes": asistentes_por_clase(
            db, tenant_id, fecha_desde, fecha_hasta,
            current_user["usuario_id"],
        )
    }


@router.get("/{clase_id}", response_model=schemas.ClaseResponse)
def obtener_clase(
    clase_id: int,
    db: Session = Depends(get_db),
    tenant_id: Optional[int] = Query(None),
    current_user: dict = Depends(get_current_user),
):
    # 🔒 SEGURIDAD: tenant_id del token; el query param se ignora.
    tenant_id = current_user["tenant_id"]

    clase = db.query(Clase).filter(
        Clase.id == clase_id,
        Clase.tenant_id == tenant_id
    ).first()

    if not clase:
        raise HTTPException(status_code=404, detail="Clase no encontrada")

    return clase


@router.post("/", response_model=schemas.ClaseResponse)
def crear_clase(
    clase: schemas.ClaseCreate,
    db: Session = Depends(get_db),
    tenant_id: Optional[int] = Query(None),
    current_user: dict = Depends(get_current_coach),
):
    # 🔒 SEGURIDAD: tenant_id SIEMPRE del token JWT.
    tenant_id = current_user["tenant_id"]
    rol = current_user.get("rol", "")
    es_admin = rol in ("admin", "administrador")

    # ── H-02: un coach solo crea clases de SUS disciplinas y a SU nombre ──
    # Antes se aceptaban tal cual el disciplina_id y el coach_id del body: un coach
    # podia crear clases de otra disciplina y asignarlas a otro coach.
    if not es_admin:
        if clase.disciplina_id:
            verificar_coach_disciplina(
                current_user["usuario_id"], clase.disciplina_id, db,
                accion="crear_clase", tenant_id=tenant_id)
        coach_id = current_user["usuario_id"]
    else:
        coach_id = clase.coach_id or current_user["usuario_id"]

    # ── Migración 066: una disciplina de acceso libre no tiene cupo ──────────
    # Aunque el cliente mande un número (o el default 20 del schema), la clase
    # de Musculación / Open Box nace SIN TOPE. Es la misma regla que aplica
    # `POST /horarios` a la plantilla, para que no haya dos caminos que digan
    # cosas distintas sobre la misma sala.
    disciplina = db.query(Disciplina).filter(
        Disciplina.id == clase.disciplina_id,
        Disciplina.tenant_id == tenant_id,
    ).first()
    # No se puede crear/activar una clase si la disciplina no tiene un horario
    # base activo para ese día: la clase quedaría huérfana y no se podría
    # sostener en el grid semanal. El mensaje lo muestra el modal tal cual.
    hay_horario = db.query(HorarioBase).filter(
        HorarioBase.tenant_id == tenant_id,
        HorarioBase.disciplina_id == clase.disciplina_id,
        HorarioBase.dia_semana == clase.fecha.weekday(),
        HorarioBase.activo.is_(True),
    ).first()
    if hay_horario is None:
        raise HTTPException(
            status_code=400,
            detail=("No hay un horario activo para esta disciplina ese día. "
                    "Crea el horario en Horarios antes de programar la clase."),
        )
    # Cruce de coach entre disciplinas: el coach de esta clase no puede tener
    # otro horario vigente que se pise ese día, aunque sea de otra disciplina o
    # sala. Se excluye su propia plantilla (`horario_base_id`): si no, la clase
    # chocaría consigo misma.
    _validar_cruce_coach(
        db, tenant_id, coach_id, disciplina, clase.fecha.weekday(),
        clase.hora_inicio, clase.hora_fin,
        excluir_horario_id=clase.horario_base_id,
    )
    cupo_maximo = clase.cupo_maximo
    cupo_original = None
    if disciplina is not None and disciplina.es_open_box:
        cupo_maximo = None
    elif cupo_maximo is not None:
        cupo_original = cupo_maximo

    nueva_clase = Clase(
        tenant_id=tenant_id,
        horario_base_id=clase.horario_base_id,
        coach_id=coach_id,
        disciplina_id=clase.disciplina_id,
        fecha=clase.fecha,
        hora_inicio=clase.hora_inicio,
        hora_fin=clase.hora_fin,
        cupo_maximo=cupo_maximo,
        # Snapshot del techo para "ampliar cupo" (+10 sobre el original). Sin
        # cupo no hay techo: NULL (antes se dejaba en NULL y el endpoint caía
        # al cupo actual, que tampoco existe).
        cupo_original=cupo_original,
        asistentes_confirmados=0,
        cancelada=False
    )

    db.add(nueva_clase)
    # Dos altas simultáneas de la misma disciplina a la misma hora chocan contra
    # el UNIQUE de `clases`: es un 409 del admin, no un 500 del servidor.
    commit_o_4xx(
        db,
        "No se pudo crear la clase: revisa los datos enviados.",
        unico="Ya existe una clase de esa disciplina a esa hora.",
        contexto=f"alta de clase {clase.fecha} {clase.hora_inicio}",
    )
    db.refresh(nueva_clase)

    return nueva_clase


@router.put("/{clase_id}", response_model=schemas.ClaseResponse)
def actualizar_clase(
    clase_id: int,
    clase_update: schemas.ClaseUpdate,
    db: Session = Depends(get_db),
    tenant_id: Optional[int] = Query(None),
    modo_emergencia: bool = Query(
        False, description="Si true, permite asignar coach de otra disciplina con auditoria"),
    current_user: dict = Depends(get_current_coach),
):
    # 🔒 SEGURIDAD: tenant_id SIEMPRE del token JWT.
    tenant_id = current_user["tenant_id"]

    clase = db.query(Clase).filter(
        Clase.id == clase_id,
        Clase.tenant_id == tenant_id
    ).first()

    if not clase:
        raise HTTPException(status_code=404, detail="Clase no encontrada")

    # ── FIX S11 (seguridad): solo admin reasigna un TERCER coach ──
    # Un coach puede auto-asignarse (cobertura de emergencia propia, intencional)
    # pero NO puede asignar a otro coach: eso es exclusivo de admin (Supervisión).
    # La auditoría distingue quién lo hizo (asignar_coach_admin vs _self).
    rol = current_user.get("rol", "")
    es_admin = rol in ("admin", "administrador")

    # Si se actualiza coach_id, verificar relación coach-disciplina (con emergencia)
    if clase_update.coach_id is not None:
        if not es_admin and clase_update.coach_id != current_user["usuario_id"]:
            raise HTTPException(
                status_code=403,
                detail="Solo un administrador puede asignar otro coach a una clase",
            )
        accion = "asignar_coach_admin" if es_admin else "asignar_coach_self"
        try:
            verificar_coach_disciplina(
                coach_id=clase_update.coach_id,
                disciplina_id=clase.disciplina_id,
                db=db,
                modo_emergencia=modo_emergencia,
                clase_id=clase_id,
                accion=accion,
                tenant_id=tenant_id
            )
        except HTTPException as e:
            if not modo_emergencia:
                raise e
            verificar_coach_disciplina(
                coach_id=clase_update.coach_id,
                disciplina_id=clase.disciplina_id,
                db=db,
                modo_emergencia=True,
                clase_id=clase_id,
                accion=accion,
                tenant_id=tenant_id
            )
        clase.coach_id = clase_update.coach_id

    if clase_update.hora_inicio is not None:
        clase.hora_inicio = clase_update.hora_inicio
    if clase_update.hora_fin is not None:
        clase.hora_fin = clase_update.hora_fin
    if clase_update.cupo_maximo is not None:
        # Migración 066: una clase de acceso libre (Musculación / Open Box) no
        # puede recibir un cupo por el PUT. La decisión de negocio es que esas
        # salas NO tienen tope; si se aceptara el número, volvería el placeholder
        # y con él el denominador inflado del KPI.
        disc = db.query(Disciplina).filter(
            Disciplina.id == clase.disciplina_id,
            Disciplina.tenant_id == tenant_id,
        ).first()
        if disc is not None and disc.es_open_box:
            raise HTTPException(
                status_code=400,
                detail=("Esta clase es de una disciplina de acceso libre "
                        "(Musculación / Open Box): no tiene cupo máximo."),
            )
        clase.cupo_maximo = clase_update.cupo_maximo

    # Cruce de coach entre disciplinas: con el coach y las horas YA efectivas,
    # se comprueba que no tenga otro horario vigente que se pise ese día. Se
    # excluye su propia plantilla para que la clase no choque consigo misma.
    disciplina_clase = db.query(Disciplina).filter(
        Disciplina.id == clase.disciplina_id,
        Disciplina.tenant_id == tenant_id,
    ).first()
    _validar_cruce_coach(
        db, tenant_id, clase.coach_id, disciplina_clase,
        clase.fecha.weekday(), clase.hora_inicio, clase.hora_fin,
        excluir_horario_id=clase.horario_base_id,
    )

    commit_o_4xx(
        db,
        "No se pudo actualizar la clase: revisa los datos enviados.",
        unico="Ya existe una clase de esa disciplina a esa hora.",
        contexto=f"update de clase {clase_id}",
    )
    db.refresh(clase)

    return clase


@router.delete("/{clase_id}")
def eliminar_clase(
    clase_id: int,
    db: Session = Depends(get_db),
    tenant_id: Optional[int] = Query(None),
    current_user: dict = Depends(get_current_coach),
):
    # 🔒 SEGURIDAD: tenant_id SIEMPRE del token JWT.
    tenant_id = current_user["tenant_id"]

    clase = db.query(Clase).filter(
        Clase.id == clase_id,
        Clase.tenant_id == tenant_id
    ).first()

    if not clase:
        raise HTTPException(status_code=404, detail="Clase no encontrada")

    db.delete(clase)
    # Borrar una clase que ya tiene asistencias/reservas es un 400 de negocio
    # (FK), no un 500.
    commit_o_4xx(
        db,
        "No se pudo eliminar la clase: tiene asistencias o reservas asociadas.",
        contexto=f"delete de clase {clase_id}",
    )

    return {"mensaje": "Clase eliminada"}


@router.post("/{clase_id}/ampliar-cupo")
def ampliar_cupo_clase(
    clase_id: int,
    body: schemas.AmpliarCupoRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_coach),
):
    """Amplia el cupo de UNA clase puntual (max +10 sobre el cupo original).

    Coach: solo sus clases asignadas (coach_id == usuario_id) o de sus disciplinas
    asignadas. Admin/administrador: cualquier clase de su tenant.
    No toca horarios (config general) ni el PUT /clases/{id}.
    """
    # SEGURIDAD: tenant_id SIEMPRE del token JWT.
    tenant_id = current_user["tenant_id"]
    rol = current_user.get("rol", "")
    es_admin = rol in ("admin", "administrador")

    clase = db.query(Clase).filter(
        Clase.id == clase_id,
        Clase.tenant_id == tenant_id,
    ).first()
    if not clase:
        raise HTTPException(status_code=404, detail="Clase no encontrada")

    if not es_admin:
        es_suya = clase.coach_id == current_user["usuario_id"]
        if not es_suya and clase.disciplina_id:
            es_suya = db.query(CoachDisciplina).filter(
                CoachDisciplina.coach_id == current_user["usuario_id"],
                CoachDisciplina.disciplina_id == clase.disciplina_id,
                CoachDisciplina.tenant_id == tenant_id,
                CoachDisciplina.activo == True,  # noqa: E712
            ).first() is not None
        if not es_suya:
            raise HTTPException(
                status_code=403,
                detail="Solo puedes ampliar el cupo de tus clases o de tus disciplinas asignadas",
            )

    # ── Migración 066: sin cupo no hay techo que ampliar ─────────────────────
    # Musculación / Open Box tienen `cupo_maximo = NULL` (acceso libre). Antes
    # esto seguía de largo y `original + 10` explotaba con TypeError (None + int)
    # -> 500. Es un 400 de negocio, no un error del servidor.
    if clase.cupo_maximo is None:
        raise HTTPException(
            status_code=400,
            detail=("Esta clase no tiene cupo (acceso libre): no hay cupo que "
                    "ampliar."),
        )

    original = clase.cupo_original or clase.cupo_maximo
    tope = original + 10
    if clase.cupo_maximo + body.cupos_extra > tope:
        raise HTTPException(
            status_code=409,
            detail="Tope alcanzado: cupo original %s, maximo permitido %s" % (original, tope),
        )

    cupo_antes = clase.cupo_maximo
    # UPDATE atomico (evita perder una ampliacion si dos coinciden).
    result = db.execute(
        text(
            "UPDATE clases SET cupo_maximo = cupo_maximo + :n, updated_at = now() "
            "WHERE id = :cid AND tenant_id = :tid AND cupo_maximo + :n <= :tope"
        ),
        {"n": body.cupos_extra, "cid": clase_id, "tid": tenant_id, "tope": tope},
    )
    if result.rowcount == 0:
        db.rollback()
        raise HTTPException(status_code=409, detail="No se pudo ampliar: tope alcanzado")

    # El UPDATE atómico ya respetó el tope; si el commit falla es un CHECK/NOT
    # NULL (400), no un 500.
    commit_o_4xx(
        db,
        "No se pudo ampliar el cupo: revisa el valor pedido.",
        contexto=f"ampliar cupo de clase {clase_id}",
    )
    db.refresh(clase)

    # Auditoria DESPUES del commit del UPDATE: si el UPDATE fallo, no queda fila falsa.
    registrar_auditoria(
        db=db,
        tenant_id=tenant_id,
        usuario_id=current_user["usuario_id"],
        accion="ampliar_cupo_clase",
        entidad="clase",
        entidad_id=clase_id,
        detalle={
            "cupos_extra": body.cupos_extra,
            "cupo_antes": cupo_antes,
            "cupo_despues": clase.cupo_maximo,
            "cupo_original": original,
            "rol": rol or "desconocido",
        },
    )
    return {
        "ok": True,
        "clase_id": clase.id,
        "cupo_maximo": clase.cupo_maximo,
        "cupo_original": original,
        "tope": tope,
        "extra_disponible": tope - clase.cupo_maximo,
    }


# ─────────────────────────────────────────────────────────────────────────────
# TOMAR / SOLTAR (panel del coach) — B2
#   El coach vive en `clases.coach_id`; `alcance='horario'` además se acuerda del
#   recurrente (`horarios_coach`, migración 043) para las clases que se generen.
#   Regla: NUNCA se pisa a otro coach (409 con el nombre de quien la tiene).
# ─────────────────────────────────────────────────────────────────────────────

def _alcance_valido(alcance: str) -> str:
    if alcance not in ("clase", "horario"):
        raise HTTPException(
            status_code=400,
            detail="'alcance' debe ser 'clase' (solo esta clase) o 'horario' "
                   "(todos los de ese día y hora)",
        )
    return alcance


def _nombre_usuario(db: Session, usuario_id) -> str:
    """Nombre del usuario para los mensajes de choque ("ya la tiene <nombre>")."""
    if not usuario_id:
        return "otro coach"
    nombre = db.execute(
        text("SELECT nombre FROM usuarios WHERE id = :id"), {"id": usuario_id}
    ).scalar()
    return nombre or f"Coach #{usuario_id}"


@router.post("/{clase_id}/tomar")
def tomar_clase(
    clase_id: int,
    alcance: str = Query(
        "clase",
        description="'clase' = sólo esta clase · 'horario' = todos los [día] [hora]"),
    modo_emergencia: bool = Query(
        False,
        description="Permite tomar una clase de otra disciplina (con auditoría)"),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_coach),
):
    """El coach TOMA una clase (✅) o su horario recurrente desde su panel.

    `alcance='horario'` aplica a las clases futuras de ese horario y a las que se
    generen después (vigencia en `horarios_coach`). Si otro coach la tiene → 409 con
    su nombre. Admin también puede usarlo (queda como 🟦 'admin').
    """
    tenant_id = current_user["tenant_id"]
    coach_id = current_user["usuario_id"]
    rol = current_user.get("rol", "")
    es_admin = rol in ("admin", "administrador")
    origen = ORIGEN_ADMIN if es_admin else ORIGEN_COACH
    alcance = _alcance_valido(alcance)

    clase = db.query(Clase).filter(
        Clase.id == clase_id, Clase.tenant_id == tenant_id).first()
    if not clase:
        raise HTTPException(status_code=404, detail="Clase no encontrada")
    if clase.cancelada:
        raise HTTPException(status_code=409, detail="Esa clase está cancelada")
    hoy = hoy_santiago()
    if clase.fecha < hoy:
        raise HTTPException(
            status_code=409, detail="No puedes tomar una clase que ya pasó")
    if clase.coach_id is not None and clase.coach_id != coach_id:
        raise HTTPException(
            status_code=409,
            detail=f"Esa clase ya la tiene {_nombre_usuario(db, clase.coach_id)}",
        )

    hid = clase.horario_base_id
    vigencia = None
    if alcance == "horario" and hid:
        # 1) ¿alguna clase futura del horario es de OTRO coach?
        choque = asignaciones.conflicto_futuro_en_horario(
            db, tenant_id, hid, hoy, coach_id)
        if choque:
            raise HTTPException(
                status_code=409,
                detail=f"Ese horario ya lo tiene {choque['coach_nombre']} "
                       f"(clase del {choque['fecha']}). El admin puede reasignarlo.",
            )
        # 2) ¿hay una vigencia vigente de otro coach?
        actual = asignaciones.coach_vigente(db, tenant_id, hid)
        if actual and actual.coach_id != coach_id:
            raise HTTPException(
                status_code=409,
                detail=f"Ese horario ya lo tiene "
                       f"{_nombre_usuario(db, actual.coach_id)}",
            )
        vigencia = actual

    # ── Relación coach<->disciplina (con cobertura de emergencia si se pidió) ──
    if clase.disciplina_id and not es_admin:
        verificar_coach_disciplina(
            coach_id, clase.disciplina_id, db,
            modo_emergencia=modo_emergencia, clase_id=clase_id,
            accion="tomar_clase", tenant_id=tenant_id)

    # ── Marcar (y acordarse del recurrente) ──
    asignaciones.marcar_clase(clase, coach_id, origen, quien_id=coach_id)
    horario_registrado = False
    if alcance == "horario" and hid:
        if vigencia is None:
            asignaciones.abrir_vigencia(
                db, tenant_id, hid, coach_id, hoy, creado_por=coach_id)
            horario_registrado = True
        # La vigencia tiene que existir antes del backfill.
        flush_o_4xx(
            db,
            "No se pudo registrar la asignación del horario.",
            unico="Ese coach ya tiene una vigencia abierta en ese horario.",
            contexto=f"abrir vigencia de horario {hid}",
        )
        clases_tocadas = asignaciones.backfill_horario(
            db, tenant_id, hid, coach_id, quien_id=coach_id, desde=hoy,
            origen=origen)
    else:
        clases_tocadas = 1

    commit_o_4xx(
        db,
        "No se pudo tomar la clase: revisa los datos enviados.",
        unico="Ese coach ya tiene una vigencia abierta en ese horario.",
        contexto=f"tomar clase {clase_id}",
    )
    db.refresh(clase)

    registrar_auditoria(
        db, tenant_id=tenant_id, usuario_id=coach_id,
        accion="tomar_clase", entidad="clase", entidad_id=clase_id,
        detalle={
            "alcance": alcance,
            "horario_base_id": hid,
            "origen": origen,
            "clases_tocadas": clases_tocadas,
            "vigencia_creada": horario_registrado,
            "rol": rol or "desconocido",
        },
    )
    return {
        "ok": True,
        "clase_id": clase.id,
        "alcance": alcance,
        "coach_id": coach_id,
        "coach_nombre": current_user.get("nombre"),
        "origen": origen,
        "marca": marca_cobertura(clase.coach_id, origen),
        "horario_base_id": hid,
        "horario_coach_vigente": horario_registrado or bool(vigencia),
        "clases_tocadas": clases_tocadas,
    }


@router.post("/{clase_id}/soltar")
def soltar_clase(
    clase_id: int,
    alcance: str = Query(
        "clase",
        description="'clase' = sólo esta clase · 'horario' = todos los [día] [hora]"),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_coach),
):
    """El coach SUELTA una clase (o su horario recurrente) desde su panel.

    `alcance='horario'` cierra la vigencia (`horarios_coach`) y libera las clases
    futuras de ese horario. Un coach sólo puede soltar lo suyo; el admin, cualquiera
    (es el mismo camino que usa Supervisión para quitar una asignación).
    """
    tenant_id = current_user["tenant_id"]
    coach_id = current_user["usuario_id"]
    rol = current_user.get("rol", "")
    es_admin = rol in ("admin", "administrador")
    alcance = _alcance_valido(alcance)

    clase = db.query(Clase).filter(
        Clase.id == clase_id, Clase.tenant_id == tenant_id).first()
    if not clase:
        raise HTTPException(status_code=404, detail="Clase no encontrada")

    hoy = hoy_santiago()
    if clase.fecha < hoy:
        raise HTTPException(
            status_code=409, detail="No puedes soltar una clase que ya pasó")
    if clase.coach_id is None:
        raise HTTPException(
            status_code=409, detail="Esa clase no tiene coach asignado")
    if not es_admin and clase.coach_id != coach_id:
        raise HTTPException(
            status_code=403,
            detail=f"Solo puedes soltar tus propias clases: esa la tiene "
                   f"{_nombre_usuario(db, clase.coach_id)}",
        )

    coach_que_la_tenia = clase.coach_id
    hid = clase.horario_base_id
    asignaciones.liberar_clase(clase)

    horario_cerrado = False
    clases_liberadas = 1
    if alcance == "horario" and hid:
        vigencia = asignaciones.coach_vigente(db, tenant_id, hid)
        if vigencia and vigencia.coach_id == coach_que_la_tenia:
            asignaciones.cerrar_vigencia(vigencia, hoy)
            horario_cerrado = True
        clases_liberadas = asignaciones.liberar_clases_futuras_de_horario(
            db, tenant_id, hid, hoy, coach_id=coach_que_la_tenia)

    commit_o_4xx(
        db,
        "No se pudo soltar la clase: revisa los datos enviados.",
        contexto=f"soltar clase {clase_id}",
    )
    db.refresh(clase)

    registrar_auditoria(
        db, tenant_id=tenant_id, usuario_id=coach_id,
        accion="soltar_clase", entidad="clase", entidad_id=clase_id,
        detalle={
            "alcance": alcance,
            "horario_base_id": hid,
            "coach_liberado_id": coach_que_la_tenia,
            "clases_liberadas": clases_liberadas,
            "horario_cerrado": horario_cerrado,
            "rol": rol or "desconocido",
        },
    )
    return {
        "ok": True,
        "clase_id": clase.id,
        "alcance": alcance,
        "coach_liberado_id": coach_que_la_tenia,
        "horario_base_id": hid,
        "horario_cerrado": horario_cerrado,
        "clases_liberadas": clases_liberadas,
        "marca": marca_cobertura(clase.coach_id),
    }