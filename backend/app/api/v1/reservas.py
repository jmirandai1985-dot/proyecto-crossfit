import logging

from app.schemas.reserva import (
    ReservaCreate, ReservaUpdate, ReservaResponse
)
from app.core.dependencies import get_current_user, get_current_coach, verificar_coach_disciplina
# "Reserva cancelada" = UNA lista (`shared.estados`, la misma que usa el mantenimiento): acá se
# agregan los predicados de SQLAlchemy (`no_cancelada`) y el lado Python (`es_cancelada`).
# `da_acceso_hoy` = "el plan da acceso HOY" (corrección C): DÍAS de Chile y sin estado de corte, no
# el `estado == 'activo'` COMERCIAL (el "Pase de regreso" es un plan fuera del catálogo).
from app.core.estados import (ESTADO_CANCELADO, da_acceso_hoy, es_cancelada,
                              lista_sql, no_cancelada)
from app.models.usuario import Usuario
from app.models.disciplina import Disciplina
from app.models.plan import Plan
from app.models.clase import Clase
from app.models.reserva import Reserva, es_reserva_duplicada
from app.db.database import get_db
from typing import Optional
from sqlalchemy import and_, exists, func, or_, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session
from fastapi import (APIRouter, BackgroundTasks, Body, Depends, HTTPException,
                     Query, Request, status)
# Rate limit propio del alta de reservas: es el write más expuesto del alumno
# (doble clic / reintentos del móvil) y el que mueve aforo y créditos.
from app.core.rate_limit import limiter, LIMIT_RESERVA
# N-9: trazabilidad de las reservas que el staff crea en nombre de un alumno.
from app.services.auditoria_service import registrar_auditoria
from app.services import churn_service
# F2: el regalo de clases gratis se marca USADO en la primera reserva que gasta un crédito de su
# suscripción (los créditos son fungibles: la conversión se cuenta una vez).
from app.services import beneficios_service
# Devolución del crédito de una reserva cancelada: la MISMA función para la
# cancelación manual y para la cancelación por suspensión (ver services/reservas_service.py).
from app.services.reservas_service import reembolsar_credito_reserva, ReembolsoTransitorio
# Cuántos minutos antes de la clase se devuelve el crédito: 30 desde el 2026-12-22
# (hora de Chile) y 6 horas para lo cancelado antes de esa fecha. Una sola
# definición en `shared.reglas_cancelacion` (la misma que usan el historial del
# alumno y el mantenimiento).
from shared.reglas_cancelacion import (MINUTOS_LIMITE_NUEVO, minutos_limite)
# Restricción por disciplina del plan (migración 103): la reserva usa el plan
# cuya disciplina coincide con la clase; los planes sin disciplina siguen como hoy.
from app.services.plan_disciplina import (
    filtrar_planes_para_clase, mensaje_plan_no_permite, orden_prioridad_plan,
)
# El estado VISIBLE de una reserva ("Mis Reservas") es el MISMO que usa el Historial del
# alumno: una sola definición (`estado_asistencia`), para no volver a tener dos criterios.
from app.services.historial_alumno_service import estado_asistencia
from app.utils.santiago import hoy_santiago
"""
Router de endpoints para gestión de Reservas
"""


router = APIRouter()

logger = logging.getLogger(__name__)


@router.post("", response_model=ReservaResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit(LIMIT_RESERVA)
def crear_reserva(
    request: Request,
    reserva_data: ReservaCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Crea una nueva reserva con validaciones de aforo y cálculo automático de tokens.

    ARREGLO 1: Control de aforo
    - Verifica que asistentes_confirmados < cupo_maximo
    - `cupo_maximo IS NULL` = SIN TOPE (migración 066: Musculación / Open Box):
      la reserva nunca se rechaza por cupo lleno
    - Si está lleno → HTTPException 400
    - Si hay cupo → Crea reserva e INCREMENTA asistentes_confirmados

    ARREGLO 3: Protección IDOR
    - tenant_id se extrae del usuario autenticado (no del body)
    - tokens_gastados se calcula automáticamente según plan/disciplina

    CRÍTICO 1 (IDOR): El endpoint exige autenticación y el alumno solo puede
    reservar para sí mismo (alumno_id == usuario_id del token JWT).

    ACID (fix concurrencia):
    - la suscripción se lee con `FOR UPDATE` y el crédito se descuenta con un
      UPDATE condicional (`creditos_disponibles > 0`): dos requests simultáneos
      NO pueden gastar el mismo crédito dos veces;
    - el duplicado lo garantiza el índice único parcial de la migración 057
      (`uq_reservas_clase_alumno_viva`): si los dos requests pasan el SELECT a
      la vez, el segundo choca contra el índice y se traduce a 400.
    """

    # ── N-9: quién puede reservar para quién (mismo patrón que POST /pedidos y
    # POST /solicitudes-planes):
    #   * ALUMNO  -> sólo para sí mismo (si no, 403);
    #   * STAFF   -> para un alumno DE SU BOX; si el alumno es de otro box, 403
    #                (no 404: no se confirma si el id existe fuera del box).
    # El resto de las validaciones (cupo atómico, duplicados, créditos) son las
    # MISMAS en los dos caminos: cambia quién pide, no las reglas de negocio.
    rol = current_user.get("rol", "")
    es_staff = rol in ("coach", "admin", "administrador")

    # CRÍTICO 1 (IDOR): el alumno reserva para sí mismo.
    # La clave del payload del JWT es 'usuario_id' (ver app/core/dependencies.py).
    if not es_staff and reserva_data.alumno_id != current_user.get("usuario_id"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No puedes reservar para otro usuario",
        )

    # ARREGLO 3: Extraer tenant_id del usuario autenticado (no del JSON)
    # (endurecimiento IDOR: el body no puede forzar otro tenant)
    tenant_id = current_user["tenant_id"]

    # ── N-9: frontera de tenant para el staff (antes de tocar cupo/créditos) ──
    if es_staff and reserva_data.alumno_id != current_user.get("usuario_id"):
        destino = db.query(Usuario.id).filter(
            Usuario.id == reserva_data.alumno_id,
            Usuario.tenant_id == tenant_id,
        ).first()
        if not destino:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="El alumno destino no pertenece a este box",
            )

    # Verificar que la clase existe y pertenece al tenant
    clase = db.query(Clase).filter(
        Clase.id == reserva_data.clase_id,
        Clase.tenant_id == tenant_id
    ).first()

    if not clase:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Clase no encontrada"
        )

    # ── P0-2 (auditoría Alumno, D-03): el CLIENTE no decide estado ni asistencia ──
    # Antes `estado` y `asistio` se guardaban tal cual venían del body: un alumno
    # podía auto-marcarse presente (`asistio=true`) al reservar una clase futura y
    # escribir cualquier `estado` (rompía los filtros del panel, el % de
    # asistencia y la racha). Ahora se FUERZAN server-side; si el front sigue
    # mandándolos, se ignoran.
    reserva_data.estado = "confirmada"
    reserva_data.asistio = False

    # ── P0-2: tampoco se reservan clases de fechas pasadas ni canceladas ──
    from app.utils.santiago import hoy_santiago
    if clase.fecha < hoy_santiago():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No puedes reservar una clase de una fecha pasada",
        )
    if clase.cancelada:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La clase fue cancelada por el box",
        )

    # ── Una clase por franja: el alumno no puede reservar DOS clases distintas
    # el mismo día a la misma hora de inicio (p. ej. Musculación y CrossFit a
    # las 07:00). Cada reserva descuenta un crédito, así que se cobraría por
    # clases que no se pueden tomar a la vez. Compara fecha + hora_inicio
    # EXACTA (no rangos que se traslapan) y sólo mira reservas VIVAS del mismo
    # alumno en clases del box NO canceladas (`no_cancelada` = la misma lista
    # de estados que usa el índice único de la migración 057). Exento el
    # staff: la reserva que coach/admin hace en nombre del alumno (p. ej. una
    # presencia en Asistencia) queda como estaba.
    if not es_staff:
        cruce_horario = db.query(
            exists().where(
                Reserva.clase_id == Clase.id,
                Reserva.tenant_id == tenant_id,
                Reserva.alumno_id == reserva_data.alumno_id,
                no_cancelada(Reserva.estado),
                Clase.id != clase.id,
                Clase.tenant_id == tenant_id,
                Clase.fecha == clase.fecha,
                Clase.hora_inicio == clase.hora_inicio,
                Clase.cancelada.is_(False),
            )
        ).scalar()
        if cruce_horario:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Ya tienes una clase reservada a esa hora. Cancélala si quieres cambiarte.",
            )

    # ARREGLO 1+3: Validación de aforo + incremento ATÓMICOS.
    # UPDATE condicional: solo incrementa si hay cupo (WHERE asistentes < cupo).
    # Elimina la race condition check-then-use: si la clase se llenó entre la
    # lectura del objeto y este UPDATE, rowcount=0 -> 400 (sin overbooking).
    # ── Migración 066: `cupo_maximo IS NULL` = SIN TOPE ─────────────────────
    # Musculación y Open Box no tienen capacidad que reservar: el `OR` deja
    # pasar la reserva sin mirar el aforo (el contador `asistentes_confirmados`
    # se sigue incrementando: es el dato que muestran los KPIs de esas salas).
    # Sin el `OR`, comparar contra NULL daría NULL -> rowcount=0 -> "Clase sin
    # cupos disponibles" en una sala de acceso libre.
    # ── FIX cierre (test de esfuerzo): wrapper de errores de BD ──
    # Bajo contención extrema el UPDATE condicional puede fallar con deadlock
    # o timeout; se devuelve 503 "Alta demanda" en vez de un 500 genérico.
    try:
        result = db.execute(
            update(Clase)
            .where(Clase.id == clase.id)
            .where(or_(
                Clase.cupo_maximo.is_(None),
                Clase.asistentes_confirmados < Clase.cupo_maximo,
            ))
            .values(asistentes_confirmados=Clase.asistentes_confirmados + 1)
        )
    except DBAPIError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Alta demanda, intenta de nuevo",
        )

    if result.rowcount == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Clase sin cupos disponibles"
        )

    # Verificar que el alumno existe y pertenece al tenant
    alumno = db.query(Usuario).filter(
        Usuario.id == reserva_data.alumno_id,
        Usuario.tenant_id == tenant_id
    ).first()

    if not alumno:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Alumno no encontrado"
        )

    # Verificar créditos disponibles del alumno
    from app.models.suscripcion import Suscripcion

    # ── El plan vale hasta las 23:59:59 de su ÚLTIMO día, hora de Chile (fix 2026-09-29) ──
    # Antes: `fecha_expiracion > datetime.now(timezone.utc)`. Como las fechas se guardan con el
    # reloj del último día en UTC (20:59 CLT), a partir de esa hora el alumno quedaba SIN plan el
    # mismo día que le tocaba seguir entrenando: un plan de septiembre rechazaba reservas el 30/09
    # a las 21:00. `da_acceso_hoy` compara DÍAS CHILENOS, así que el último día sirve completo.
    # ── Corrección C (F2): reservar se decide por VIGENCIA + CRÉDITOS, NO por `estado == 'activo'`
    # (ése es el estado COMERCIAL, y el "Pase de regreso" es una suscripción gratuita de un plan que
    # no está en el catálogo: `planes.activo = false`). Es el MISMO criterio del SQL del
    # mantenimiento (`shared.estados.sql_suscripcion_vigente`): `pendiente`/`rechazado` NUNCA dan
    # acceso y el resto lo deciden las fechas (día de Chile, último día completo).
    # ── CRÉDITOS (ACID): el read-modify-write se hace con LOCK de la fila ──────
    # Antes: `SELECT` de la membresía → `creditos_disponibles -= 1` en Python →
    # UPDATE al commitear. Dos requests simultáneos del mismo alumno leían el
    # MISMO valor (ej. 1 crédito), los dos pasaban el `<= 0` y los dos gastaban
    # ese único crédito: dos clases por un crédito (double-spend).
    # Ahora, en este orden:
    #   1. `with_for_update()` bloquea la suscripción hasta el commit/rollback:
    #      el segundo request ESPERA y, al entrar, ya lee los créditos que dejó
    #      el primero (READ COMMITTED + lock = valor fresco).
    #   2. Un UPDATE **condicional** (`WHERE creditos_disponibles > 0`) es la
    #      red final: si aun así llegara con 0, rowcount=0 → 400 y no se crea
    #      la reserva (ni se consume el asiento/aforo).
    #   3. El índice único de la migración 057 cierra la carrera del duplicado.
    # ── Restricción por disciplina (migración 103) ──────────────────────────
    # Se consideran sólo los planes vigentes que aceptan la disciplina de la
    # clase (los planes sin `disciplina_id` siguen aceptando todo) y, si el
    # alumno tiene varios, se prefiere el plan específico de esa disciplina
    # sobre el general (p. ej. Musculación antes que el plan CrossFit).
    consulta_membresia = db.query(Suscripcion).join(
        Plan, Plan.id == Suscripcion.plan_id
    ).filter(
        Suscripcion.tenant_id == tenant_id,
        Suscripcion.usuario_id == reserva_data.alumno_id,
        da_acceso_hoy(Suscripcion.estado, Suscripcion.fecha_expiracion)
    )
    disciplina_clase = getattr(clase, "disciplina_id", None)
    orden_membresia = []
    if disciplina_clase is not None:
        orden_membresia.append(orden_prioridad_plan(disciplina_clase))
    orden_membresia.extend([
        Suscripcion.creditos_disponibles.desc().nulls_last(),
        Suscripcion.fecha_expiracion.desc(),
        # Desempate determinista: dos planes con el mismo saldo y el mismo
        # vencimiento hacían que "cuál se cobra" dependiera del plan de la BD.
        Suscripcion.id.desc(),
    ])
    membresia = filtrar_planes_para_clase(
        consulta_membresia, disciplina_clase
    ).order_by(*orden_membresia).with_for_update().first()

    if not membresia:
        db.rollback()
        # ¿No tiene ningún plan vigente o tiene planes que no aceptan esta
        # disciplina? El mensaje distingue los dos casos (tuteo).
        activas = db.query(Suscripcion).join(
            Plan, Plan.id == Suscripcion.plan_id
        ).filter(
            Suscripcion.tenant_id == tenant_id,
            Suscripcion.usuario_id == reserva_data.alumno_id,
            da_acceso_hoy(Suscripcion.estado, Suscripcion.fecha_expiracion),
        ).order_by(
            Suscripcion.fecha_expiracion.desc(),
            Suscripcion.id.desc(),
        ).all()
        if not activas:
            raise HTTPException(
                status_code=400, detail="No tienes una membresía activa")
        _sus = activas[0]
        plan_activo = db.query(Plan).filter(
            Plan.id == _sus.plan_id,
            Plan.tenant_id == tenant_id,
        ).first()
        permitida = None
        if getattr(plan_activo, "disciplina_id", None) is not None:
            disciplina = db.query(Disciplina).filter(
                Disciplina.id == plan_activo.disciplina_id,
                Disciplina.tenant_id == tenant_id,
            ).first()
            permitida = disciplina.nombre if disciplina else None
        if len(activas) == 1 and plan_activo is not None:
            detalle = mensaje_plan_no_permite(plan_activo, permitida)
        elif len(activas) == 1:
            detalle = "Tu plan actual no permite reservar esta clase."
        elif disciplina_clase is not None:
            disciplina_obj = db.query(Disciplina).filter(
                Disciplina.id == disciplina_clase,
                Disciplina.tenant_id == tenant_id,
            ).first()
            nombre_clase = disciplina_obj.nombre if disciplina_obj else None
            detalle = (
                f"Tus planes actuales no permiten reservar clases de {nombre_clase}."
                if nombre_clase else
                "Tus planes actuales no permiten reservar clases de esta disciplina."
            )
        else:
            detalle = "Tus planes actuales no permiten reservar esta clase."
        raise HTTPException(status_code=400, detail=detalle)

    # Verificar que no exista una reserva duplicada.
    # VA DESPUÉS del lock de la suscripción a propósito: el alumno tiene UNA
    # suscripción, así que ese lock serializa también el "¿ya reservó esta
    # clase?" del MISMO alumno. El segundo request espera, y al entrar ya ve la
    # reserva que el primero commiteó -> 400 limpio (sin gastar crédito ni
    # asiento). El índice único de la migración 057 queda como última red para
    # lo que no pasa por acá (scripts, n8n, otro endpoint).
    existing = db.query(Reserva).filter(
        Reserva.clase_id == reserva_data.clase_id,
        Reserva.alumno_id == reserva_data.alumno_id,
        no_cancelada(Reserva.estado)
    ).first()

    if existing:
        # El aforo ya se incrementó arriba: se devuelve el asiento antes de salir.
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El alumno ya tiene una reserva activa para esta clase"
        )

    if membresia.creditos_disponibles is not None and membresia.creditos_disponibles <= 0:
        db.rollback()
        raise HTTPException(
            status_code=400, detail="No te quedan clases disponibles. Renueva tu plan.")

    tokens_gastados = 1

    # Crear la reserva
    db_reserva = Reserva(
        tenant_id=tenant_id,
        clase_id=reserva_data.clase_id,
        alumno_id=reserva_data.alumno_id,
        asistio=reserva_data.asistio,
        # De QUÉ plan sale el crédito (migración 059). `DELETE /reservas/{id}`
        # devuelve el crédito A ESTA suscripción y no a "la mejor que tenga hoy":
        # con dos planes (una renovación, un pase de regreso) adivinar movía el
        # saldo de un plan a otro sin que el alumno hubiera hecho nada.
        suscripcion_id=membresia.id,
        tokens_gastados=tokens_gastados,
        estado=reserva_data.estado
    )

    # Descontar token: UPDATE condicional, NUNCA un `-= 1` en memoria.
    # `creditos_disponibles IS NULL` = plan ilimitado: no hay nada que descontar.
    # `synchronize_session=False`: el objeto ORM no se re-evalúa (el commit lo
    # expira igual); el valor de verdad es el de la BD.
    if membresia.creditos_disponibles is not None:
        try:
            descuento = db.execute(
                update(Suscripcion)
                .where(Suscripcion.id == membresia.id)
                .where(Suscripcion.tenant_id == tenant_id)
                .where(Suscripcion.creditos_disponibles > 0)
                .values(creditos_disponibles=Suscripcion.creditos_disponibles - 1)
                .execution_options(synchronize_session=False)
            )
        except DBAPIError:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Alta demanda, intenta de nuevo",
            )
        if descuento.rowcount == 0:
            db.rollback()
            raise HTTPException(
                status_code=400,
                detail="No te quedan clases disponibles. Renueva tu plan.")

    db.add(db_reserva)
    try:
        db.commit()
    except IntegrityError as error:
        # Carrera del check-then-insert: los dos requests vieron "sin duplicado"
        # y el índice único `uq_reservas_clase_alumno_viva` (migración 057)
        # rechazó el segundo. Es un 400 de negocio, no un 500. El rollback
        # devuelve el crédito y el asiento de ESTE request.
        db.rollback()
        if not es_reserva_duplicada(error):
            raise
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El alumno ya tiene una reserva activa para esta clase",
        )
    db.refresh(db_reserva)

    # ── F2: si esta reserva gastó un crédito de la suscripción de un regalo de CLASES GRATIS,
    #    el regalo se marca `usado` (la conversión que mide la F4, UNA sola vez). Va DESPUÉS del
    #    commit de la reserva y es BEST-EFFORT: si el marcado falla, la reserva ya creada NO se
    #    deshace ni responde error — sólo se revierte lo pendiente del marcado y se deja un
    #    warning. Una reserva sin regalo asociado no cambia nada (`marcar_uso_por_reserva` devuelve
    #    `None`). Cancelar después no revierte el uso: la decisión de negocio es que la conversión
    #    ocurrió una vez.
    reserva_id = db_reserva.id
    suscripcion_que_pago = db_reserva.suscripcion_id
    try:
        beneficios_service.marcar_uso_por_reserva(
            db, alumno_id=reserva_data.alumno_id,
            suscripcion_id=suscripcion_que_pago)
    except Exception as error:      # noqa: BLE001 — el marcado NUNCA tumba la reserva
        db.rollback()
        logger.warning(
            "La reserva %s se creó, pero no se pudo marcar el uso del beneficio "
            "(alumno_id=%s, suscripcion_id=%s): %s",
            reserva_id, reserva_data.alumno_id, suscripcion_que_pago, error)

    # ── La reserva descontó un crédito -> recalc del churn del alumno (segundo plano). ──
    churn_service.programar_recalculo(background_tasks, tenant_id, reserva_data.alumno_id)

    # ── N-9: trazabilidad de la reserva creada POR el staff para un alumno ──
    # (el alumno reservando para sí mismo no se audita: sería ruido; una reserva
    # "en nombre de" sí es una acción sensible del box).
    if es_staff and reserva_data.alumno_id != current_user.get("usuario_id"):
        registrar_auditoria(
            db,
            tenant_id=tenant_id,
            usuario_id=current_user["usuario_id"],
            accion="CREATE",
            entidad="reserva",
            entidad_id=db_reserva.id,
            detalle={
                "alumno_id": reserva_data.alumno_id,
                "clase_id": reserva_data.clase_id,
                "creada_por_rol": rol,
                "en_nombre_de": True,
            },
        )

    return db_reserva


@router.put("/{reserva_id}/asistencia")
def marcar_asistencia(
    reserva_id: int,
    tenant_id: Optional[int] = None,
    db: Session = Depends(get_db),
    asistio: bool = Body(True, embed=True),
    current_user: dict = Depends(get_current_coach),
    modo_emergencia: bool = Query(
        False, description="Modo cobertura de emergencia"),
    background_tasks: BackgroundTasks = None,
):
    """
    Marca la asistencia de una reserva.
    SOLO registra el dato de asistencia — NO modifica créditos.
    El crédito ya se maneja en el flujo de reserva/cancelación existente.

    Seguridad: coach_id se obtiene del token JWT (current_user).
    Los coaches solo pueden marcar asistencia en clases de disciplinas a las que pertenecen.
    modo_emergencia=true permite marcar asistencia en disciplinas no asignadas (con auditoria).
    """
    # 🔒 SEGURIDAD: tenant_id SIEMPRE del token JWT.
    tenant_id = current_user["tenant_id"]

    reserva = db.query(Reserva).filter(
        Reserva.id == reserva_id,
        Reserva.tenant_id == tenant_id
    ).first()

    if not reserva:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Reserva no encontrada"
        )

    # ── VENTANA DE CORRECCIÓN (Fase 1, decisión confirmada): el marcado solo
    #    se permite el MISMO día calendario de la clase (hasta las 23:59:59
    #    hora de Chile). Validada en el BACKEND, no solo en la UI.
    #    Excepción: modo_emergencia (cobertura auditable) y admin/administrador.
    rol = current_user.get("rol", "")
    if rol == "coach" and not modo_emergencia:
        from app.utils.santiago import hoy_santiago
        _clase = db.query(Clase).filter(
            Clase.id == reserva.clase_id,
            Clase.tenant_id == tenant_id
        ).first()
        if _clase and _clase.fecha != hoy_santiago():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="La asistencia solo se puede marcar o corregir el mismo día de la clase "
                       "(hasta las 23:59 hora de Chile).",
            )

    # Validacion OBLIGATORIA: coach debe pertenecer a la disciplina de la clase
    coach_id = current_user["usuario_id"]
    if rol == "coach":
        clase = db.query(Clase).filter(
            Clase.id == reserva.clase_id,
            Clase.tenant_id == tenant_id
        ).first()
        if clase and clase.disciplina_id:
            verificar_coach_disciplina(
                coach_id, clase.disciplina_id, db,
                modo_emergencia=modo_emergencia,
                clase_id=reserva.clase_id,
                accion="marcar_asistencia", tenant_id=tenant_id
            )
    # Admin: bypass

    # Auditoría de marcado (Fase 1): quién, cuándo y por qué vía.
    from app.utils.santiago import ahora_santiago
    reserva.asistio = asistio
    reserva.asistencia_marcada_por = current_user["usuario_id"]
    reserva.asistencia_marcada_at = ahora_santiago()
    reserva.asistencia_via = "coach" if rol == "coach" else "admin"
    db.commit()
    db.refresh(reserva)

    # ── Marcó asistencia -> su situación de churn cambió -> recalc (segundo plano). ──
    churn_service.programar_recalculo(background_tasks, tenant_id, reserva.alumno_id)

    return {
        "id": reserva.id,
        "clase_id": reserva.clase_id,
        "alumno_id": reserva.alumno_id,
        "asistio": reserva.asistio,
        "estado": reserva.estado,
    }


@router.get("/por-clase/{clase_id}")
def listar_reservas_por_clase(
    clase_id: int,
    tenant_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_coach),
    modo_emergencia: bool = Query(
        False, description="Modo cobertura de emergencia"),
):
    """
    Lista todas las reservas de una clase específica. Solo coach/admin.

    🔒 FIX 2: el coach solo puede ver reservas de clases de disciplinas a las
    que está asignado (misma validación que la creación/edición de WODs).
    Admin/administrador siempre pasa. modo_emergencia=true permite verlas en
    disciplinas no asignadas (con auditoría en cobertura_emergencia).
    """
    # 🔒 SEGURIDAD: tenant_id del token; el query param se ignora.
    tenant_id = current_user["tenant_id"]

    # 🔒 FIX 2: validar pertenencia del coach a la disciplina de la clase.
    if current_user.get("rol") == "coach":
        clase = db.query(Clase).filter(
            Clase.id == clase_id,
            Clase.tenant_id == tenant_id,
        ).first()
        if not clase:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Clase no encontrada",
            )
        if clase.disciplina_id:
            verificar_coach_disciplina(
                coach_id=current_user["usuario_id"],
                disciplina_id=clase.disciplina_id,
                db=db,
                modo_emergencia=modo_emergencia,
                clase_id=clase_id,
                accion="ver_reservas",
                tenant_id=tenant_id,
            )

    # ── Sin N+1: el nombre del alumno viaja en la MISMA consulta ─────────────
    # ANTES: 1 SELECT de `reservas` + 1 SELECT de `usuarios` por CADA reserva
    # (una clase de 25 alumnos = 26 consultas; el panel la llama por día y por
    # clase, así que el costo crecía con el aforo).
    # AHORA: 1 SELECT con LEFT JOIN a `usuarios` por (id, tenant_id) — el MISMO
    # filtro de tenant de antes, así que un alumno de otro box sigue cayendo en
    # el fallback `Alumno #<id>` en vez de mostrar su nombre.
    filas = db.query(Reserva, Usuario.nombre).outerjoin(
        Usuario,
        and_(Usuario.id == Reserva.alumno_id, Usuario.tenant_id == tenant_id),
    ).filter(
        Reserva.clase_id == clase_id,
        Reserva.tenant_id == tenant_id,
    ).order_by(Reserva.created_at.asc(), Reserva.id.asc()).all()

    result = []
    for r, alumno_nombre in filas:
        result.append({
            "id": r.id,
            "tenant_id": r.tenant_id,
            "clase_id": r.clase_id,
            "alumno_id": r.alumno_id,
            "asistio": r.asistio,
            "activa": not es_cancelada(r.estado),
            "tokens_gastados": r.tokens_gastados,
            "fecha_reserva": str(r.fecha_reserva) if r.fecha_reserva else None,
            "alumno_nombre": alumno_nombre or f"Alumno #{r.alumno_id}",
        })
    return result


@router.get("/asistencia-semanal")
def obtener_asistencia_semanal(
    tenant_id: Optional[int] = None,
    usuario_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Retorna la asistencia del alumno agrupada por semana en los últimos 3 meses.
    Cada elemento tiene: semana (fecha ISO), asistencias, total_reservas.

    🔒 SEGURIDAD: tenant_id del token. Si usuario_id no es el propio, se
    requiere rol coach/admin del mismo box.
    """
    from datetime import date, timedelta

    # 🔒 SEGURIDAD: tenant_id del token + acceso al usuario.
    tenant_id = current_user["tenant_id"]
    rol = current_user.get("rol", "")
    if usuario_id is not None:
        if rol not in ("coach", "admin", "administrador") and usuario_id != current_user["usuario_id"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No puedes ver la asistencia de otro alumno",
            )
    else:
        usuario_id = current_user["usuario_id"]

    # TZ Chile: el mes en curso del alumno es el de su calendario, no el UTC.
    from app.utils.santiago import hoy_santiago
    hoy = hoy_santiago()
    hace_3_meses = date(hoy.year, hoy.month, 1) - timedelta(days=90)

    reservas = db.query(
        Clase.fecha,
        Reserva.asistio
    ).join(
        Clase, Reserva.clase_id == Clase.id
    ).filter(
        Reserva.tenant_id == tenant_id,
        Reserva.alumno_id == usuario_id,
        Reserva.estado.in_(["confirmada", "completada"]),
        Clase.fecha >= hace_3_meses,
        Clase.fecha <= hoy
    ).order_by(Clase.fecha.asc()).all()

    # Agrupar por semana (ISO week)
    from collections import defaultdict
    semanas = defaultdict(lambda: {"asistencias": 0, "total": 0})

    for fecha, asistio in reservas:
        semana_key = fecha.isocalendar()[:2]  # (year, week)
        label = f"{semana_key[0]}-S{semana_key[1]:02d}"
        semanas[label]["total"] += 1
        if asistio:
            semanas[label]["asistencias"] += 1

    resultado = []
    for label in sorted(semanas.keys()):
        d = semanas[label]
        resultado.append({
            "semana": label,
            "asistencias": d["asistencias"],
            "total": d["total"],
            "porcentaje": round((d["asistencias"] / d["total"] * 100), 0) if d["total"] > 0 else 0,
        })

    return resultado


@router.get("/asistencia-mes")
def obtener_asistencia_mes(
    tenant_id: Optional[int] = None,
    usuario_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Calcula la asistencia del alumno en el mes actual.
    Usa la fecha de la clase (Clase.fecha) para determinar si pertenece al mes,
    no la fecha de creación de la reserva.

    Retorna: total_reservas, asistencias, porcentaje

    🔒 SEGURIDAD: tenant_id del token. Si usuario_id no es el propio, se
    requiere rol coach/admin del mismo box.
    """
    from datetime import date

    # 🔒 SEGURIDAD: tenant_id del token + acceso al usuario.
    tenant_id = current_user["tenant_id"]
    rol = current_user.get("rol", "")
    if usuario_id is not None:
        if rol not in ("coach", "admin", "administrador") and usuario_id != current_user["usuario_id"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No puedes ver la asistencia de otro alumno",
            )
    else:
        usuario_id = current_user["usuario_id"]

    # TZ Chile: el mes en curso se calcula con el calendario chileno.
    from app.utils.santiago import hoy_santiago
    hoy = hoy_santiago()
    primer_dia_mes = date(hoy.year, hoy.month, 1)

    # Total de reservas del alumno en el mes actual
    # JOIN con Clase para filtrar por fecha de la clase (no fecha de reserva)
    total_reservas = db.query(func.count(Reserva.id)).join(
        Clase, Reserva.clase_id == Clase.id
    ).filter(
        Reserva.tenant_id == tenant_id,
        Reserva.alumno_id == usuario_id,
        Reserva.estado.in_(["confirmada", "completada"]),
        Clase.fecha >= primer_dia_mes,
        Clase.fecha <= hoy
    ).scalar() or 0

    # Asistencias confirmadas (asistio = true) en el mes actual
    asistencias = db.query(func.count(Reserva.id)).join(
        Clase, Reserva.clase_id == Clase.id
    ).filter(
        Reserva.tenant_id == tenant_id,
        Reserva.alumno_id == usuario_id,
        Reserva.estado.in_(["confirmada", "completada"]),
        Reserva.asistio == True,
        Clase.fecha >= primer_dia_mes,
        Clase.fecha <= hoy
    ).scalar() or 0

    porcentaje = round((asistencias / total_reservas * 100),
                       0) if total_reservas > 0 else 0

    # Contar reservas confirmadas FUTURAS (fecha > hoy, dentro del mismo mes)
    # para mejorar el mensaje en la UI
    import calendar
    ultimo_dia_mes = date(hoy.year, hoy.month,
                          calendar.monthrange(hoy.year, hoy.month)[1])
    reservas_futuras = db.query(func.count(Reserva.id)).join(
        Clase, Reserva.clase_id == Clase.id
    ).filter(
        Reserva.tenant_id == tenant_id,
        Reserva.alumno_id == usuario_id,
        Reserva.estado.in_(["confirmada", "completada"]),
        Clase.fecha >= primer_dia_mes,
        Clase.fecha > hoy,
        Clase.fecha <= ultimo_dia_mes
    ).scalar() or 0

    sin_reservas = total_reservas == 0 and reservas_futuras == 0
    solo_futuras = total_reservas == 0 and reservas_futuras > 0

    return {
        "total_reservas": total_reservas,
        "asistencias": asistencias,
        "porcentaje": int(porcentaje),
        "sin_datos": sin_reservas,
        "solo_futuras": solo_futuras,
        "reservas_futuras": reservas_futuras,
    }


def _item_reserva(reserva: Reserva, clase: Clase, disciplina_nombre) -> dict:
    """Serializa UNA reserva para el listado de `GET /reservas`.

    Incluye `estado_visible`: la MISMA clasificación que el Historial del alumno
    (`historial_alumno_service.estado_asistencia`) -> asistio | falto | cancelada |
    cancelada_tarde | reservada. Así "Mis Reservas" y el Historial nunca vuelven a
    mostrar dos criterios distintos para la misma reserva. El `estado` crudo (el de
    la BD) se conserva intacto: este cambio NO lo toca.
    """
    return {
        "id": reserva.id,
        "tenant_id": reserva.tenant_id,
        "clase_id": reserva.clase_id,
        "alumno_id": reserva.alumno_id,
        "asistio": reserva.asistio,
        "tokens_gastados": reserva.tokens_gastados,
        "estado": reserva.estado,
        "estado_visible": estado_asistencia(reserva, clase),
        "fecha_reserva": str(reserva.fecha_reserva) if reserva.fecha_reserva else None,
        "created_at": str(reserva.created_at) if reserva.created_at else None,
        "disciplina_nombre": disciplina_nombre,
        "clase_fecha": str(clase.fecha) if clase.fecha else None,
        "hora_inicio": clase.hora_inicio,
        "hora_fin": clase.hora_fin,
    }


@router.get("")
def listar_reservas(
    tenant_id: Optional[int] = None,
    skip: int = 0,
    limit: int = 100,
    estado: Optional[str] = None,
    usuario_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Lista reservas del tenant con paginación y filtros opcionales.
    Incluye datos de la clase asociada (disciplina, fecha, horario).

    NOTA: Carga las entidades ORM (Reserva, Clase) y arma cada fila con
    `_item_reserva` — así se reutiliza `estado_asistencia` y se evita el patrón
    frágil de acceso row.ModelName que causó bugs previos.

    🔒 SEGURIDAD: tenant_id del token. Si se filtra por usuario, se requiere
    que sea el propio alumno o staff del box.
    """
    # 🔒 SEGURIDAD: tenant_id del token + acceso al usuario.
    tenant_id = current_user["tenant_id"]
    rol = current_user.get("rol", "")
    if usuario_id is not None:
        if rol not in ("coach", "admin", "administrador") and usuario_id != current_user["usuario_id"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No puedes ver las reservas de otro alumno",
            )
    elif rol not in ("coach", "admin", "administrador"):
        # Alumno sin filtro: listar solo sus propias reservas.
        usuario_id = current_user["usuario_id"]

    # ── Construir query ──
    # Se cargan las entidades ORM (Reserva, Clase) + el nombre de la disciplina: así el
    # estado VISIBLE se calcula con la MISMA función que el Historial (`estado_asistencia`),
    # pasándole objetos reales en vez de reconstruir la lógica con columnas sueltas.
    query = db.query(
        Reserva,
        Clase,
        Disciplina.nombre.label('disciplina_nombre'),
    ).join(
        Clase, Reserva.clase_id == Clase.id
    ).join(
        Disciplina, Clase.disciplina_id == Disciplina.id
    ).filter(
        Reserva.tenant_id == tenant_id
    )

    if estado is not None:
        query = query.filter(Reserva.estado == estado)

    if usuario_id is not None:
        query = query.filter(Reserva.alumno_id == usuario_id)

    # ── Orden por cercanía al día de HOY (Chile) ──
    # Sin `order_by`, `limit=100` podía dejar fuera la reserva de hoy cuando el
    # alumno ya tenía muchas filas. Con la distancia a hoy, la clase de hoy
    # queda SIEMPRE dentro del límite y primero; el mismo día se ordena por
    # horario y, ante un empate, por id (resultado estable).
    hoy = hoy_santiago()
    rows = query.order_by(
        func.abs(Clase.fecha - hoy).asc(),
        Clase.hora_inicio.asc(),
        Reserva.id.asc(),
    ).offset(skip).limit(limit).all()

    return [_item_reserva(reserva, clase, disciplina_nombre)
            for reserva, clase, disciplina_nombre in rows]


@router.get("/{reserva_id}", response_model=ReservaResponse)
def obtener_reserva(
    reserva_id: int,
    tenant_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Obtiene una reserva por su ID.
    Solo el dueño de la reserva, coaches o admins pueden verla.
    """
    # 🔒 SEGURIDAD: tenant_id del token.
    tenant_id = current_user["tenant_id"]
    reserva = db.query(Reserva).filter(
        Reserva.id == reserva_id,
        Reserva.tenant_id == tenant_id
    ).first()

    if not reserva:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Reserva con ID {reserva_id} no encontrada"
        )

    # 🔒 IDOR: verificar ownership
    rol = current_user.get("rol", "")
    if rol not in ("coach", "admin", "administrador") and reserva.alumno_id != current_user.get("usuario_id"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No puedes ver reservas de otro usuario",
        )

    return reserva


@router.put("/{reserva_id}", response_model=ReservaResponse)
def actualizar_reserva(
    reserva_id: int,
    reserva_data: ReservaUpdate,
    tenant_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    background_tasks: BackgroundTasks = None,
):
    """
    Actualiza una reserva existente.
    Solo el dueño de la reserva, coaches o admins pueden modificarla.

    ⚠️ Un `estado` de cancelación NO se escribe a mano: se delega en `_cancelar_reserva`,
    la MISMA lógica de `DELETE /reservas/{id}` (devuelve el crédito, baja el aforo,
    aplica la ventana de 6h, la idempotencia y la auditoría del reembolso). Antes este
    PUT guardaba el string tal cual y la reserva quedaba cancelada SIN devolver nada.
    """
    # 🔒 SEGURIDAD: tenant_id del token.
    tenant_id = current_user["tenant_id"]

    reserva = db.query(Reserva).filter(
        Reserva.id == reserva_id,
        Reserva.tenant_id == tenant_id
    ).first()

    if not reserva:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Reserva con ID {reserva_id} no encontrada"
        )

    # 🔒 IDOR: verificar ownership
    rol = current_user.get("rol", "")
    if rol not in ("coach", "admin", "administrador") and reserva.alumno_id != current_user.get("usuario_id"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No puedes modificar reservas de otro usuario",
        )

    # ── P0-2 (auditoría Alumno, R-02): el alumno NO puede reescribir su reserva ──
    # Con el body de este PUT podía cambiar `estado` (string libre), `asistio`
    # (auto-marcarse presente) y `tokens_gastados` (reproducido en TEST).
    # Ninguna pantalla lo usa: el alumno cancela con DELETE /reservas/{id} y la
    # asistencia la marca el staff con PUT /reservas/{id}/asistencia.
    if rol not in ("coach", "admin", "administrador"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=("No puedes modificar tus reservas. Para cancelar usa "
                    "DELETE /reservas/{id}; la asistencia la marca tu coach."),
        )

    update_data = reserva_data.model_dump(exclude_unset=True)

    # ── BUG (créditos): `estado='cancelled'` por el body EVADÍA la cancelación ──
    # Este endpoint hacía `setattr(reserva, "estado", "cancelled")` en el loop de abajo:
    # la reserva quedaba cancelada pero el crédito NO volvía, `asistentes_confirmados`
    # NO bajaba, el segundo PUT no daba 409 (no había idempotencia) y el fallback del
    # reembolso no dejaba su registro en `auditoria` — todo lo que sí hace
    # `DELETE /reservas/{id}`. La reserva es la MISMA: se delega en su función en vez de
    # duplicar (o de reimplementar a mano con `setattr`) el aforo atómico, el `FOR UPDATE`,
    # el reembolso por `suscripcion_id` y el recálculo del churn. Cualquier variante que
    # la app lee como cancelada (`estados.ESTADOS_CANCELADA`: `cancelled` y la vieja
    # `cancelada`) entra acá, y se guarda con la forma que escribe la app.
    if es_cancelada(update_data.get("estado")):
        # El resto del body se ignora: cancelar es una transición COMPLETA (devolver el
        # crédito y liberar el asiento), no un `UPDATE` de columnas sueltas. Si el body
        # manda `asistio` o `tokens_gastados` junto al estado, mandan las reglas de la
        # cancelación: lo contrario sería dejar que el request elija cuánto reembolsar.
        _cancelar_reserva(
            reserva,
            tenant_id=tenant_id,
            current_user=current_user,
            db=db,
            background_tasks=background_tasks,
        )
        db.refresh(reserva)
        return reserva

    for field, value in update_data.items():
        setattr(reserva, field, value)

    db.commit()
    db.refresh(reserva)

    return reserva


def _mensaje_sin_devolucion(limite_minutos: int) -> str:
    """Mensaje del DELETE cuando la reserva se cancela SIN devolver la clase.

    La causa es el margen: con la regla nueva se nombra el límite real (30
    minutos); si todavía rige la anterior se conserva el texto de las 6 horas,
    porque lo cancelado antes de la vigencia no se reinterpreta.
    """
    if limite_minutos == MINUTOS_LIMITE_NUEVO:
        return ("Faltaban menos de 30 minutos para la clase: la reserva se "
                "canceló y se descuenta la clase.")
    return ("Reserva cancelada. Faltaban menos de 6 horas para la clase, "
            "así que el crédito NO se devuelve.")


def _cancelar_reserva(
    reserva: Reserva,
    *,
    tenant_id: int,
    current_user: dict,
    db: Session,
    background_tasks: BackgroundTasks = None,
) -> dict:
    """Núcleo de la cancelación de UNA reserva: la MISMA lógica para DELETE y PUT.

    Vive acá (y no copiada en cada endpoint) porque `PUT /reservas/{id}` podía escribir
    `estado='cancelled'` desde el body: la reserva quedaba cancelada pero el crédito NO
    volvía, el aforo NO bajaba y la idempotencia y la auditoría del DELETE no corrían
    (bug de créditos reproducido en TEST). El PUT ahora DELEGA acá; el DELETE también.

    Qué hace, en orden (los porqués están comentados en cada bloque):
      1. transición de estado con UPDATE condicional -> idempotencia (409 si ya estaba);
      2. aforo con UPDATE atómico (`- 1`, nunca por debajo de 0);
      3. margen mínimo en hora de Chile (`shared.reglas_cancelacion`: 30 minutos
         desde el 2026-12-22, 6 horas antes de esa fecha) — con menos margen no
         se devuelve el crédito;
      4. reembolso del crédito a la membresía que lo pagó (`reserva.suscripcion_id`,
         migración 059) con fallback auditado y guard `tokens_gastados > 0`;
      5. auditoría de la redirección (después del commit) y recálculo del churn.

    Recibe la reserva YA resuelta y YA autorizada (tenant + ownership): el control de
    acceso se queda en cada endpoint, que es quien conoce su propio mensaje de error.
    Devuelve el resumen con el que responde `DELETE /reservas/{id}`.
    """
    from datetime import datetime

    reserva_id = reserva.id

    # ── P0-2 (auditoría Alumno, R-03): idempotencia de la cancelación ──
    # Un DELETE repetido volvía a decrementar el aforo y a DEVOLVER EL CRÉDITO
    # otra vez (reproducido en TEST: 3 DELETE seguidos = +3 créditos sobre una
    # reserva ya cancelada). El UPDATE condicional garantiza que solo la PRIMERA
    # cancelación hace la transición de estado; las siguientes reciben 409 y no
    # tocan ni el aforo ni los créditos.
    cambio = db.execute(
        text(  # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
            f"UPDATE reservas SET estado = '{ESTADO_CANCELADO}', updated_at = now() "
            f"WHERE id = :rid AND tenant_id = :tid AND estado NOT IN ({lista_sql()})"  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros
        ),
        {"rid": reserva_id, "tid": tenant_id},
    ).rowcount
    if cambio == 0:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=("La reserva ya estaba cancelada: no se devuelve el crédito "
                    "dos veces"),
        )
    db.expire(reserva)

    # ── ARREGLO 1: el aforo baja con un UPDATE ATÓMICO, no en memoria ────────
    # Antes: `clase.asistentes_confirmados -= 1` (read-modify-write en Python).
    # Dos cancelaciones simultáneas de reservas DISTINTAS de la MISMA clase leían
    # el mismo asiento ocupado y la última en commitear lo reponía: una de las dos
    # cancelaciones se perdía y el aforo quedaba con un ocupante fantasma.
    # Mismo patrón que `POST /reservas` y `POST .../sin-reserva`: el `- 1` lo
    # resuelve la base sobre la fila bloqueada, y `WHERE > 0` evita bajar de cero
    # (una clase ya en 0 se queda en 0, sin excepción).
    clase = db.query(Clase).filter(Clase.id == reserva.clase_id).first()

    if clase:
        try:
            db.execute(
                update(Clase)
                .where(Clase.id == clase.id)
                .where(Clase.asistentes_confirmados > 0)
                .values(asistentes_confirmados=Clase.asistentes_confirmados - 1)
                .execution_options(synchronize_session=False)
            )
        except DBAPIError:
            # El rollback deja la reserva como estaba (el estado también vuelve):
            # el cliente puede reintentar sin perder el asiento ni el crédito.
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Alta demanda, intenta de nuevo",
            )

    # ── P0-3 (auditoría Alumno, R-01): la hora de corte va en horario de CHILE ──
    # Antes se armaba `datetime(..., tzinfo=timezone.utc)` con la hora LOCAL
    # chilena de la clase: comparada contra `datetime.now(timezone.utc)` restaba
    # ~3-4h del margen real (reproducido en TEST: una clase a 7.05h reales se veía
    # como 4.05h -> no devolvía el crédito que sí correspondía).
    from app.utils.santiago import SANTIAGO, ahora_santiago
    ahora = ahora_santiago()
    hora_inicio = clase.hora_inicio
    inicio_clase = datetime(
        clase.fecha.year, clase.fecha.month, clase.fecha.day,
        hora_inicio.hour, hora_inicio.minute, tzinfo=SANTIAGO,
    )
    horas_restantes = (inicio_clase - ahora).total_seconds() / 3600
    # Anticipación mínima para que la clase vuelva al plan: 30 minutos desde el
    # 2026-12-22 00:00 hora de Chile y 6 horas para lo cancelado antes de esa
    # fecha (`shared.reglas_cancelacion`). Con menos margen la reserva se cancela
    # igual (se libera el cupo) pero la clase NO se devuelve.
    limite_minutos = minutos_limite(ahora)

    # ── De QUÉ membresía vuelve el crédito (migración 059) ───────────────────
    # Antes se ADIVINABA: "la membresía vigente del alumno" con `ORDER BY
    # creditos_disponibles DESC, fecha_expiracion DESC`. Con dos planes (una
    # renovación, un "Pase de regreso", una compra de emergencia) el crédito
    # volvía al plan equivocado: el saldo TOTAL del alumno quedaba igual, pero el
    # cuadre por plan no (A.3 del mantenimiento lo reporta como descuadre que no
    # existe, y el alumno ve desaparecer un crédito del plan que pagó).
    #
    # Ahora manda el dato: `reserva.suscripcion_id`, que escribe `POST /reservas`.
    # Se usa SÓLO si esa membresía todavía da acceso; si está en NULL (reserva
    # anterior a la 059, presencia sin cargo) o si ya no lo da (venció, se
    # rechazó, se borró), se cae al ORDER BY de siempre. Esa redirección se
    # registra en `auditoria`: sin el registro, una devolución desviada y un
    # descuadre real del mantenimiento se ven exactamente igual.
    #
    # Vigencia por DÍA CHILENO (`da_acceso_hoy`): el plan del último día todavía devuelve el
    # crédito a las 21:00/23:00 CLT — antes la comparación por instante ya no lo encontraba.
    # Misma puerta que el POST: el alumno con el "Pase de regreso" (plan no comercial) también
    # recupera su crédito, porque acá tampoco decide el `estado == 'activo'` comercial (corrección C).
    #
    # `tokens_gastados > 0` (bug B): una reserva de presencia sin cargo
    # (`POST /asistencia/.../sin-reserva`) NO pagó ningún crédito. Devolverle uno
    # le REGALABA saldo al alumno, y antes pasaba cada vez que cancelaba con más
    # de 6h de margen.
    reembolsado = False
    redireccion = None
    try:
        # Devolución del crédito (la MISMA lógica que usa la suspensión de plan):
        # por `reserva.suscripcion_id`, con fallback auditado y guard `tokens_gastados > 0`.
        reembolsado, redireccion = reembolsar_credito_reserva(
            db, tenant_id=tenant_id, reserva=reserva,
            horas_restantes=horas_restantes,
            minutos_limite=limite_minutos,
        )
    except ReembolsoTransitorio as e:
        # El rollback de la devolución deja la reserva como estaba (el estado también
        # vuelve): el cliente puede reintentar sin perder el asiento ni el crédito.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(e),
        )

    db.commit()

    # ── La redirección queda AUDITADA (después del commit: no puede romperlo) ──
    # Si el crédito volvió a una membresía distinta de la que lo pagó, tiene que
    # quedar rastro de CUÁL era la original y A CUÁL fue: es el dato que permite
    # cuadrar después (y distinguir una reserva vieja sin dato de un plan que se
    # venció antes de la cancelación). El `try` es a propósito: la cancelación ya
    # está commiteada y el crédito ya volvió; si falla el insert de auditoría, el
    # alumno no puede ver un 500 por un reembolso que SÍ ocurrió.
    if redireccion:
        try:
            registrar_auditoria(
                db,
                tenant_id=tenant_id,
                usuario_id=current_user.get("usuario_id"),
                accion="UPDATE",
                entidad="reserva",
                entidad_id=reserva_id,
                detalle={"tipo": "reembolso_redirigido", **redireccion},
            )
        except Exception:  # noqa: BLE001 — ver el comentario de arriba
            db.rollback()

    # ── Si se devolvió el crédito, cambió la situación -> recalc del churn (segundo plano). ──
    if reembolsado:
        churn_service.programar_recalculo(background_tasks, tenant_id, reserva.alumno_id)

    # ── P0-3: el response DICE si hubo reembolso ──
    # Antes devolvía 204 (sin body) y el front mostraba siempre "Reserva
    # cancelada exitosamente", incluso cuando el crédito NO volvía.
    if reembolsado:
        mensaje = "Reserva cancelada y crédito devuelto."
    elif horas_restantes * 60 < limite_minutos:
        mensaje = _mensaje_sin_devolucion(limite_minutos)
    elif (reserva.tokens_gastados or 0) <= 0:
        # Bug B: la reserva no gastó crédito (presencia sin cargo). Antes caía en
        # el mensaje del plan ilimitado y el alumno leía algo que no era cierto.
        mensaje = ("Reserva cancelada. Esta reserva no gastó crédito: no había "
                   "nada que devolver.")
    else:
        mensaje = ("Reserva cancelada. Tu plan es ilimitado: no había crédito "
                   "que devolver.")

    return {
        "ok": True,
        "reserva_id": reserva_id,
        "reembolsado": reembolsado,
        "horas_restantes": round(horas_restantes, 2),
        "mensaje": mensaje,
    }


@router.delete("/{reserva_id}")
def eliminar_reserva(
    reserva_id: int,
    tenant_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    background_tasks: BackgroundTasks = None,
):
    """
    Cancela una reserva (soft delete) y DECREMENTA asistentes_confirmados.

    Política de cancelación (ver `shared/reglas_cancelacion`):
    - Si faltan al menos el margen mínimo (30 minutos desde el 2026-12-22 00:00
      hora de Chile; 6 horas para lo cancelado antes de esa fecha): cancela y
      DEVUELVE el crédito.
    - Con menos margen: cancela pero NO devuelve el crédito (se libera el cupo).

    Solo el dueño de la reserva, coaches o admins pueden cancelarla.

    La cancelación en sí (idempotencia, aforo atómico, reembolso por `suscripcion_id`
    con fallback auditado y recálculo del churn) vive en `_cancelar_reserva`: es la
    MISMA función que usa `PUT /reservas/{id}` cuando el body trae `estado='cancelled'`.
    """
    # 🔒 SEGURIDAD: tenant_id del token.
    tenant_id = current_user["tenant_id"]

    reserva = db.query(Reserva).filter(
        Reserva.id == reserva_id,
        Reserva.tenant_id == tenant_id
    ).first()

    if not reserva:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Reserva con ID {reserva_id} no encontrada"
        )

    # 🔒 IDOR: verificar ownership
    rol = current_user.get("rol", "")
    if rol not in ("coach", "admin", "administrador") and reserva.alumno_id != current_user.get("usuario_id"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No puedes cancelar reservas de otro usuario",
        )

    return _cancelar_reserva(
        reserva,
        tenant_id=tenant_id,
        current_user=current_user,
        db=db,
        background_tasks=background_tasks,
    )
