"""
Módulo de Fidelización Inteligente
Analiza la asistencia REAL (reservas.asistio) y detecta alumnos en riesgo de abandono
"""
from fastapi import APIRouter, Depends, HTTPException, status, BackgroundTasks
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session
from datetime import date
from typing import Optional
import pandas as pd
from app.services.email_service import enviar_email_fidelizacion, espaciar_envio

from app.db.database import get_db
from app.models.usuario import Usuario, RolUsuario
from app.models.asistencia import Asistencia
from app.core.dependencies import get_current_admin, get_current_coach
# Vigencia de un plan y "hoy": SIEMPRE en hora de Chile (un plan vale hasta las 23:59:59 de su
# último día; `date.today()` de noche en UTC ya es mañana). `dia_chile` es el cast SQL del día.
from app.core.estados import (ESTADOS_SUSCRIPCION_NUNCA_VIGENTES,
                              ESTADOS_SUSCRIPCION_SIN_ACCESO, dia_chile,
                              vigente_hoy)
from app.utils.santiago import dias_para_vencer, fecha_chile, hoy_santiago
from app.services.auditoria_service import registrar_auditoria
# D3: al cargar/corregir peso y género desde la ficha hay que recalcular el nivel persistido.
from app.services.nivel_service import recalcular_nivel
from app.services import churn_service
# Plantillas de Fidelización: la ÚNICA definición de "qué correo le corresponde a cada alumno"
# (`sugerir`) y del render/envío. El preview y el envío de contacto del coach la reusan para no
# duplicar la heurística del panel de Fidelización (bug: mandaba siempre la misma plantilla).
from app.services import fidelizacion_plantillas
# "Mis alumnos" del coach: UNA sola definición (el alcance de las dos pestañas del panel).
from app.services.clases_service import alumnos_del_coach
# "Última asistencia" de un alumno: UNA sola definición, y sale de `reservas.asistio`, NO de la
# tabla `asistencias` (que nadie puebla: ver el bug "En riesgo = 251" en `asistencia_real.py`).
from app.services.asistencia_real import ultima_asistencia_por_alumno
# Alumnos con plan VENCIDO (chip "Vencidos" de Fidelización): definición propia en un
# servicio (regla pura + espejo SQL) para no depender del snapshot del churn.
from app.services import alumnos_vencidos as alumnos_vencidos_service

router = APIRouter()

UMBRAL_ALERTA_DIAS = 7  # Días sin asistir para considerar alumno en riesgo


class PerfilNivelAlumno(BaseModel):
    """Peso y género del alumno, editables por el coach desde la ficha (D2).

    Son los DOS datos que el motor de niveles necesita y que el alta no pedía: en PROD había
    404 alumnos sin perfil completo (300 con peso y sin género, 104 sin nada), así que su
    nivel nunca se podía clasificar. El coach los carga/corrige acá; el cambio queda auditado.
    """

    peso_kg: float = Field(..., gt=0, le=400, description="Peso corporal en kg")
    genero: str = Field(..., description="Género: M o F")

    model_config = ConfigDict(extra="forbid")

    @field_validator("genero")
    @classmethod
    def _genero_valido(cls, valor):
        normalizado = str(valor or "").strip().upper()
        if normalizado not in ("M", "F"):
            raise ValueError("Género inválido: usa M o F")
        return normalizado


def _registros_json(df):
    """DataFrame -> lista de dicts JSON-safe (arregla el 500 por NaN).

    pandas convierte a NaN los `None` numéricos (p.ej. `dias_ausente` de un
    alumno sin historial) y el serializador de FastAPI rechaza NaN con
    "Out of range float values are not JSON compliant" -> el endpoint devolvía
    500 y el frontend lo mostraba como 0 en silencio. Acá se normaliza a None
    (JSON `null`) y se convierten los escalares de numpy a tipos nativos.
    """
    registros = df.to_dict(orient="records")
    for reg in registros:
        for clave, valor in reg.items():
            if hasattr(valor, "item"):       # escalar de numpy -> python
                valor = valor.item()
            try:
                if pd.isna(valor):           # NaN / NaT -> None
                    valor = None
            except (TypeError, ValueError):  # listas/dicts: pd.isna no aplica
                pass
            reg[clave] = valor
    return registros


# ─────────────────────────────────────────
# ENDPOINT 1: Analizar asistencias
# ─────────────────────────────────────────
@router.get("/analizar/{tenant_id}")
def analizar_fidelizacion(
    tenant_id: Optional[int] = None,
    umbral_dias: int = UMBRAL_ALERTA_DIAS,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """
    Analiza la última asistencia de cada alumno
    y detecta quiénes llevan más de X días sin ir. Solo admin (tenant del token).
    """
    # 🔒 SEGURIDAD: tenant_id del token; el path param se ignora.
    tenant_id = current_user["tenant_id"]
    alumnos = db.query(Usuario).filter(
        Usuario.tenant_id == tenant_id,
        Usuario.rol == RolUsuario.alumno,
        Usuario.estado == "activo"
    ).all()

    if not alumnos:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No hay alumnos activos en este box"
        )

    # Asistencia REAL del alumno: `reservas.asistio` sobre la fecha de la clase (una sola
    # consulta para todo el box). Antes esto leía la tabla `asistencias`, que nadie puebla:
    # TODOS los alumnos quedaban "Nunca asistió" y entraban a la alerta.
    mapa_asistencias = ultima_asistencia_por_alumno(
        db, tenant_id, [a.id for a in alumnos])

    # El "hoy" es el de CHILE: las fechas del mapa son chilenas (`clases.fecha`), y de noche en
    # UTC `date.today()` ya era mañana (el conteo de días sin entrenar se corría un día).
    hoy = hoy_santiago()
    data = []
    for alumno in alumnos:
        ultima = mapa_asistencias.get(alumno.id)
        # BUGFIX 999: antes, un alumno que nunca asistió quedaba con dias=999 y
        # entraba a la alerta (y a la campaña de email) como si llevara 999 días
        # sin entrenar. Se replica el patrón de /coach/{id}/en-riesgo y
        # /tenant/{id}/en-riesgo: sin historial -> dias=None, tiene_historial=False.
        if ultima:
            dias = (hoy - ultima).days
            tiene_historial = True
            ultima_str = str(ultima)
        else:
            dias = None  # Nunca ha asistido
            tiene_historial = False
            ultima_str = "Nunca"
        data.append({
            "id": alumno.id,
            "nombre": alumno.nombre,
            "correo": alumno.correo,
            "telefono": alumno.telefono,
            "ultima_asistencia": ultima_str,
            "dias_ausente": dias,
            "tiene_historial": tiene_historial
        })

    df = pd.DataFrame(data)
    # Un alumno sin historial NO es un ausente (nunca empezó a entrenar): va a su
    # propio bucket en vez de entrar a la alerta por inactividad.
    df_con_historial = df[df["tiene_historial"] == True].copy()
    df_sin_historial = df[df["tiene_historial"] == False].copy()
    df_alerta = df_con_historial[
        df_con_historial["dias_ausente"] >= umbral_dias].copy()
    df_ok = df_con_historial[
        df_con_historial["dias_ausente"] < umbral_dias].copy()
    df_alerta = df_alerta.sort_values("dias_ausente", ascending=False)

    return {
        "status": "success",
        "fecha_analisis": str(hoy),
        "umbral_dias": umbral_dias,
        "total_alumnos": len(df),
        "total_activos": len(df_ok),
        "total_alerta": len(df_alerta),
        "total_sin_historial": len(df_sin_historial),
        "alumnos_alerta": _registros_json(df_alerta),
        "alumnos_activos": _registros_json(df_ok),
        "alumnos_sin_historial": _registros_json(df_sin_historial)
    }


# ─────────────────────────────────────────
# ENDPOINT 2: Registrar asistencia
# ─────────────────────────────────────────
@router.post("/registrar", status_code=status.HTTP_201_CREATED)
def registrar_asistencia(
    tenant_id: Optional[int] = None,
    usuario_id: int = None,
    clase: Optional[str] = "WOD",
    fecha: Optional[date] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
    background_tasks: BackgroundTasks = None,
):
    """Registra la asistencia de un alumno al box. Solo admin (tenant del token).

    ⚠️ Es el ÚNICO `INSERT` de la app en la tabla `asistencias` (histórica) y hoy NO lo llama
    ninguna pantalla: el coach y el alumno marcan por `POST /asistencia/clases/{id}/confirmar`,
    que escribe `reservas.asistio` — la fuente que usa TODO el panel. Se deja intacto a
    propósito (no se toca el flujo de guardado): ningún cálculo de riesgo/inactividad vuelve a
    leer `asistencias` (ver `services/asistencia_real.py`), así que un alta acá ya no puede
    distorsionar el KPI.
    """
    # 🔒 SEGURIDAD: tenant_id del token; el query param se ignora.
    tenant_id = current_user["tenant_id"]
    usuario = db.query(Usuario).filter(
        Usuario.id == usuario_id,
        Usuario.tenant_id == tenant_id,
        Usuario.estado == "activo"
    ).first()

    if not usuario:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Usuario no encontrado en este box"
        )

    fecha_asistencia = fecha or hoy_santiago()

    ya_asistio = db.query(Asistencia).filter(
        Asistencia.usuario_id == usuario_id,
        Asistencia.fecha == fecha_asistencia
    ).first()

    if ya_asistio:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{usuario.nombre} ya registró asistencia hoy"
        )

    nueva = Asistencia(
        tenant_id=tenant_id,
        usuario_id=usuario_id,
        fecha=fecha_asistencia,
        clase=clase
    )

    db.add(nueva)
    db.commit()

    # ── Registró una asistencia -> su situación de churn cambió -> recalc (segundo plano). ──
    churn_service.programar_recalculo(background_tasks, tenant_id, usuario_id)

    return {
        "status": "success",
        "mensaje": f"Asistencia registrada para {usuario.nombre}",
        "fecha": str(fecha_asistencia),
        "clase": clase
    }


# ─────────────────────────────────────────
# ENDPOINT 3: Enviar campaña de emails
# ─────────────────────────────────────────
@router.post("/campana-email/{tenant_id}")
def enviar_campana_email(
    tenant_id: Optional[int] = None,
    umbral_dias: int = UMBRAL_ALERTA_DIAS,
    background_tasks: BackgroundTasks = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Envía emails automáticos a alumnos ausentes. Solo admin (tenant del token).

    ── FIX S4 (seguridad) ──
    Se eliminaron los query params gmail_user/gmail_password (credenciales SMTP
    expuestas en URL/logs). Los correos se envían SIEMPRE con las credenciales
    centralizadas del sistema (settings.GMAIL_SMTP_USER / GMAIL_SMTP_APP_PASSWORD),
    igual que el resto de email_service. Los parámetros manuales eran código
    muerto: enviar_email_fidelizacion ya no los usa (migrado a SMTP central).
    """
    # 🔒 SEGURIDAD: tenant_id del token; el path param se ignora.
    tenant_id = current_user["tenant_id"]
    analisis = analizar_fidelizacion(tenant_id, umbral_dias, db, current_user)
    alumnos_alerta = analisis["alumnos_alerta"]

    if not alumnos_alerta:
        return {"status": "success", "mensaje": "No hay alumnos en alerta"}

    enviados = []
    fallidos = []
    omitidos = []

    for alumno in alumnos_alerta:
        # Guard defensivo: a un alumno sin historial (nunca asistió) no se le puede
        # decir "llevas N días sin entrenar" -> no recibe el email de ausencia.
        if not alumno.get("tiene_historial") or alumno.get("dias_ausente") is None:
            omitidos.append(alumno["correo"])
            continue

        # MISMO motor que el resto de Fidelización: la plantilla sale de `sugerir` según la
        # situación REAL del alumno (vencimiento, plan sin usar, inactividad, riesgo), no de
        # la plantilla fija de "15-30 días". `alumno` acá es un dict, así que se recupera el
        # objeto Usuario por su id para poder llamar `sugerir`/`enviar`.
        alumno_obj = db.query(Usuario).filter(Usuario.id == alumno["id"]).first()
        sugerencia = fidelizacion_plantillas.sugerir(db, alumno_obj) if alumno_obj else {"plantilla": None, "motivo": "Alumno no encontrado"}
        if sugerencia["plantilla"] is None:
            omitidos.append(alumno["correo"])
            continue
        resultado = fidelizacion_plantillas.enviar(db, alumno_obj, sugerencia["plantilla"])
        exito = resultado["ok"]
        if exito:
            enviados.append(alumno["correo"])
        else:
            fallidos.append(alumno["correo"])
        espaciar_envio()   # ráfaga: espacia el próximo correo (en noop no duerme)

    return {
        "status": "success",
        "emails_enviados": len(enviados),
        "emails_fallidos": len(fallidos),
        "omitidos_sin_historial": omitidos,
        "detalle_enviados": enviados,
        "detalle_fallidos": fallidos
    }


# ─────────────────────────────────────────
# ENDPOINT 4: Alumnos en riesgo de un coach específico
# Mismo alcance que ENDPOINT 4b (Alumnos): los DOS usan `alumnos_del_coach`
# (services/clases_service.py). Antes esto miraba SÓLO `clases.coach_id` y la
# pestaña "En Riesgo" del panel quedaba vacía para todo coach que dicta por
# disciplina u horario, aunque "Alumnos" le mostrara cientos.
# ─────────────────────────────────────────
@router.get("/coach/{coach_id}/en-riesgo")
def alumnos_coach_en_riesgo(
    coach_id: int,
    tenant_id: Optional[int] = None,
    umbral_dias: int = UMBRAL_ALERTA_DIAS,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_coach),
):
    """
    Obtiene alumnos en riesgo (días sin asistir > umbral) para un coach específico.
    Un alumno "es de un coach" si tiene al menos una reserva viva (no cancelada) en
    una clase que es suya: asignada (`clases.coach_id`), de un horario que dicta
    vigente esa fecha, o de una disciplina que tiene activa. Es EXACTAMENTE la misma
    definición que la pestaña Alumnos (`alumnos_del_coach`), así que las dos pantallas
    no pueden mostrar universos distintos.
    Coach/admin del box (un coach solo puede consultar su propio coach_id).
    """
    # 🔒 SEGURIDAD: tenant_id del token; el query param se ignora.
    tenant_id = current_user["tenant_id"]
    rol = current_user.get("rol", "")
    if rol == "coach" and current_user["usuario_id"] != coach_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo puedes consultar los alumnos en riesgo de tus propias clases",
        )
    alumno_ids = alumnos_del_coach(db, tenant_id, coach_id)

    if not alumno_ids:
        return {
            "status": "success",
            "coach_id": coach_id,
            "total_alumnos": 0,
            "total_alerta": 0,
            "alumnos_alerta": []
        }

    alumnos = db.query(Usuario).filter(
        Usuario.id.in_(alumno_ids),
        Usuario.tenant_id == tenant_id,
        Usuario.rol == RolUsuario.alumno,
        Usuario.estado == "activo"
    ).all()

    if not alumnos:
        return {
            "status": "success",
            "coach_id": coach_id,
            "total_alumnos": 0,
            "total_alerta": 0,
            "alumnos_alerta": []
        }

    # Asistencia REAL (una consulta para los alumnos del coach): `reservas.asistio` sobre la
    # fecha de la clase. Ver `services/asistencia_real.py` (bug "En riesgo = 251").
    mapa_asistencias = ultima_asistencia_por_alumno(
        db, tenant_id, [a.id for a in alumnos])

    # El "hoy" es el de CHILE (misma razón que en el resto del panel: las fechas de asistencia
    # son chilenas y `date.today()` ya era mañana de noche en UTC).
    hoy = hoy_santiago()
    data = []
    for alumno in alumnos:
        ultima = mapa_asistencias.get(alumno.id)
        if ultima:
            dias = (hoy - ultima).days
            tiene_historial = True
            ultima_str = str(ultima)
        else:
            dias = None
            tiene_historial = False
            ultima_str = "Nunca"
        data.append({
            "id": alumno.id,
            "nombre": alumno.nombre,
            "correo": alumno.correo,
            "telefono": alumno.telefono,
            "ultima_asistencia": ultima_str,
            "dias_ausente": dias,
            "tiene_historial": tiene_historial
        })

    df = pd.DataFrame(data)
    df_alerta = df[
        (df["tiene_historial"] == False) | (df["dias_ausente"] >= umbral_dias)
    ].copy()
    df_alerta = df_alerta.sort_values(
        "dias_ausente", ascending=False, na_position="last")

    return {
        "status": "success",
        "coach_id": coach_id,
        "umbral_dias": umbral_dias,  # para que el copy del panel no lo tenga hardcodeado
        "total_alumnos": len(alumnos),
        "total_alerta": len(df_alerta),
        "alumnos_alerta": _registros_json(df_alerta)
    }


# ─────────────────────────────────────────
# ENDPOINT 4b: Alumnos de un coach (dashboard coach)
# Un alumno "es del coach" si tiene al menos una reserva viva (no cancelada) en
# una clase del coach, y eso lo define `alumnos_del_coach`
# (services/clases_service.py): clases.coach_id, un horario que dicta vigente esa
# fecha, o una disciplina que tiene activa. Es la MISMA definición que ENDPOINT 4
# (En Riesgo), así que las dos pestañas del panel no pueden divergir.
# Coach solo su propio id; admin puede consultar cualquiera.
# ─────────────────────────────────────────
@router.get("/coach/{coach_id}/alumnos")
def alumnos_de_coach(
    coach_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_coach),
):
    tenant_id = current_user["tenant_id"]
    rol = current_user.get("rol", "")
    if rol == "coach" and current_user["usuario_id"] != coach_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo puedes consultar los alumnos de tus propias clases/disciplinas",
        )

    alumno_ids = alumnos_del_coach(db, tenant_id, coach_id)

    if not alumno_ids:
        return {"coach_id": coach_id, "total_alumnos": 0, "alumnos": []}

    alumnos = db.query(Usuario).filter(
        Usuario.id.in_(alumno_ids),
        Usuario.tenant_id == tenant_id,
        Usuario.rol == RolUsuario.alumno,
        Usuario.estado == "activo",
    ).order_by(Usuario.nombre.asc()).all()

    return {
        "coach_id": coach_id,
        "total_alumnos": len(alumnos),
        "alumnos": [
            {
                "id": a.id,
                "nombre": a.nombre,
                "correo": a.correo,
                "telefono": a.telefono,
                "genero": a.genero,
            }
            for a in alumnos
        ],
    }


# ─────────────────────────────────────────
# ENDPOINT 4c: Contactar por correo a un alumno (panel coach)
# Coach-scoped: el coach solo puede contactar alumnos de su propio box y usando su propio
# `coach_id`. La plantilla NO es fija: sale del MISMO motor que el panel de Fidelización
# (`fidelizacion_plantillas.sugerir`), que elige entre 6 plantillas reales según la situación
# (vencimiento, plan sin usar, inactividad por tramo, riesgo del modelo). El envío lo registra
# `fidelizacion_plantillas.enviar` en `notificaciones_enviadas` con el `tipo_envio` real de la
# plantilla (p.ej. 'inactividad'), así que la dedupe de la alerta automática de inactividad
# sigue funcionando para el tramo de inactividad.
# ─────────────────────────────────────────
def _alumno_para_contacto(db: Session, current_user: dict, coach_id: int,
                          alumno_id: int) -> Usuario:
    """Guardas comunes de los endpoints de contacto/preview del panel coach.

    - Coach: solo su propio `coach_id` (403).
    - El alumno debe ser del box del token y tener rol alumno (404).
    - Sin correo registrado -> 400 con detalle claro (no falla en silencio).
    """
    tenant_id = current_user["tenant_id"]
    rol = current_user.get("rol", "")
    if rol == "coach" and current_user["usuario_id"] != coach_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo puedes contactar alumnos desde tu propio panel",
        )

    alumno = db.query(Usuario).filter(
        Usuario.id == alumno_id,
        Usuario.tenant_id == tenant_id,
        Usuario.rol == RolUsuario.alumno,
    ).first()
    if not alumno:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Alumno no encontrado en este box",
        )
    if not alumno.correo:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El alumno no tiene correo registrado",
        )
    return alumno


def _dias_inactividad_alumno(db: Session, tenant_id: int, alumno: Usuario) -> int:
    """Dias REALES de inactividad: ultima asistencia; si nunca asistio, la fecha
    de alta; minimo 1. Lo usan el preview y el envio, para que el numero que ve
    el coach sea el mismo que sale en el correo.

    La última asistencia sale de `reservas.asistio` (la fuente real del panel: ver
    `services/asistencia_real.py`). Leyendo la tabla `asistencias` —que nadie puebla— el
    correo le decía al alumno "llevas N días sin entrenar" con N = días desde su alta.
    """
    ultima = ultima_asistencia_por_alumno(db, tenant_id, [alumno.id]).get(alumno.id)
    referencia = ultima or fecha_chile(alumno.created_at)
    return max(1, (hoy_santiago() - referencia).days) if referencia else 1


@router.get("/coach/{coach_id}/contactar/{alumno_id}/preview")
def preview_correo_contacto(
    coach_id: int,
    alumno_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_coach),
):
    """Preview del correo de inactividad ANTES de enviarlo (panel coach).

    Es un GET sin efectos secundarios: NO registra nada ni manda nada. Devuelve
    el asunto y el HTML EXACTOS que enviaria el POST de contacto (mismo render y
    mismos dias), para que el coach confirme sobre el mensaje real.
    """
    alumno = _alumno_para_contacto(db, current_user, coach_id, alumno_id)

    # MISMO motor que el panel de Fidelización (`_sugerir_con` vía `sugerir`): elige entre las 6
    # plantillas reales según la situación del alumno (vencimiento, plan sin usar, inactividad,
    # riesgo del modelo), en vez de mandar siempre la plantilla fija de "15-30 días".
    sugerencia = fidelizacion_plantillas.sugerir(db, alumno)
    plantilla_id = sugerencia["plantilla"]
    if plantilla_id is None:
        # Caso "sin_situacion" (p.ej. entrenó ayer y no hay nada que justificar). Este endpoint
        # es el preview del botón "Enviar correo" de un alumno que YA está en la lista de Riesgo,
        # así que en la práctica siempre hay una situación; si igual no la hay, se informa con 400
        # en vez de forzar un correo.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=sugerencia["motivo"],
        )

    try:
        mensaje = fidelizacion_plantillas.render(db, alumno, plantilla_id)
    except fidelizacion_plantillas.PlantillaSinDatos as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    return {
        "destinatario": mensaje["destinatario"],
        "nombre": alumno.nombre,
        "asunto": mensaje["asunto"],
        "html": mensaje["html"],
        "plantilla": plantilla_id,
        "label": mensaje["label"],
        "motivo": sugerencia["motivo"],
        "dias_inactividad": sugerencia["contexto"].get("dias_inactividad"),
    }


@router.post("/coach/{coach_id}/contactar/{alumno_id}")
def contactar_alumno_por_email(
    coach_id: int,
    alumno_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_coach),
):
    """Envia el correo de inactividad a un alumno del box desde el panel coach.

    - Coach: solo su propio `coach_id` (mismo criterio que los otros /coach/...).
    - El alumno debe ser del box del token y tener rol alumno.
    - Sin correo registrado -> 400 con detalle claro (no falla en silencio).
    - Calcula los dias REALES de inactividad (ultima asistencia; si nunca asistio,
      la fecha de alta; minimo 1) y registra el envio con su estado.
    """
    tenant_id = current_user["tenant_id"]
    alumno = _alumno_para_contacto(db, current_user, coach_id, alumno_id)

    # MISMO motor que el panel de Fidelización: la plantilla sale de `sugerir` (la MISMA función
    # que usa el preview), así que el correo que se manda es EXACTAMENTE el que se vio. El registro
    # en `notificaciones_enviadas` lo deja `fidelizacion_plantillas.enviar` con el `tipo_envio` real
    # de la plantilla (antes quedaba SIEMPRE como 'inactividad' aunque fuera un vencimiento).
    sugerencia = fidelizacion_plantillas.sugerir(db, alumno)
    plantilla_id = sugerencia["plantilla"]
    if plantilla_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=sugerencia["motivo"],
        )

    try:
        resultado = fidelizacion_plantillas.enviar(db, alumno, plantilla_id)
    except fidelizacion_plantillas.PlantillaSinDatos as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    exito = resultado["ok"]
    detalle_error = resultado["detalle_error"]
    dias = sugerencia["contexto"].get("dias_inactividad")

    registrar_auditoria(
        db,
        tenant_id=tenant_id,
        usuario_id=current_user["usuario_id"],
        accion="EMAIL_MANUAL",
        entidad="usuario",
        entidad_id=alumno.id,
        detalle={"tipo": resultado["tipo_envio"], "plantilla": plantilla_id,
                 "dias_inactividad": dias,
                 "exito": exito, "origen": "panel_coach"},
    )

    return {
        "exito": exito,
        "estado": "enviado" if exito else "fallido",
        "detalle_error": None if exito else detalle_error,
        "dias_inactividad": dias,
    }


# ─────────────────────────────────────────
# ENDPOINT 4d: Ficha del alumno para el panel coach (P2)
# Datos EXACTOS (pedido confirmado): telefono, antiguedad, plan actual y
# creditos/vencimiento reales. Los endpoints admin (GET /usuarios/{id} y
# GET /suscripciones) son admin-only, asi que el coach necesita esta version
# acotada: no expone datos financieros ni el listado completo de suscripciones.
# ─────────────────────────────────────────
@router.get("/coach/{coach_id}/alumno/{alumno_id}/ficha")
def ficha_alumno_coach(
    coach_id: int,
    alumno_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_coach),
):
    """Ficha acotada de un alumno del box para el panel coach.

    - Coach: solo su propio `coach_id` (mismo criterio que los otros /coach/...).
    - El alumno debe ser del box del token y tener rol alumno.
    - Devuelve telefono + fecha de alta (+ antiguedad en dias) y el plan activo
      con sus creditos disponibles y fecha de vencimiento EXACTAS. Si no tiene
      suscripcion activa, `plan` viene en null (el front muestra Sin plan activo).
    """
    tenant_id = current_user["tenant_id"]
    rol = current_user.get("rol", "")
    if rol == "coach" and current_user["usuario_id"] != coach_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo puedes ver la ficha de alumnos de tu propio panel",
        )

    alumno = db.query(Usuario).filter(
        Usuario.id == alumno_id,
        Usuario.tenant_id == tenant_id,
        Usuario.rol == RolUsuario.alumno,
    ).first()
    if not alumno:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Alumno no encontrado en este box",
        )

    from app.models.suscripcion import Suscripcion
    from app.models.plan import Plan

    # El plan VIGENTE de hoy: vigencia por DÍA CHILENO (`vigente_hoy`), porque el plan vale hasta
    # las 23:59:59 de su último día. Sin el predicado, la fila que el job aún no marcó `vencido`
    # (corre 02:30) pasaba como vigente un día de más.
    suscripcion = db.query(Suscripcion).filter(
        Suscripcion.usuario_id == alumno.id,
        Suscripcion.tenant_id == tenant_id,
        Suscripcion.estado == "activo",
        vigente_hoy(Suscripcion.fecha_expiracion),
    ).order_by(Suscripcion.fecha_expiracion.desc()).first()

    plan_data = None
    if suscripcion:
        plan = db.query(Plan).filter(
            Plan.id == suscripcion.plan_id,
            Plan.tenant_id == tenant_id,
        ).first()
        plan_data = {
            "plan_id": suscripcion.plan_id,
            "nombre": plan.nombre if plan else None,
            "creditos_disponibles": suscripcion.creditos_disponibles,
            "creditos_totales": suscripcion.creditos_totales,
            "es_ilimitado": bool(plan.es_ilimitado) if plan else None,
            "fecha_expiracion": (suscripcion.fecha_expiracion.isoformat()
                                 if suscripcion.fecha_expiracion else None),
            "estado": suscripcion.estado,
        }

    # Antigüedad y fecha de alta, en días de CHILE (el `created_at` es `timestamptz`: su `.date()`
    # crudo es el día UTC, que de noche ya es mañana). La cuenta NO se repite acá: es la MISMA
    # `dias_de_antiguedad` del Historial, así la ficha y "Mi historial" no pueden divergir.
    from app.services.historial_alumno_service import dias_de_antiguedad

    alta = fecha_chile(alumno.created_at)
    return {
        "id": alumno.id,
        "nombre": alumno.nombre,
        "correo": alumno.correo,
        "telefono": alumno.telefono,
        # D2: peso y género viajan en la ficha para que el coach vea si faltan y los cargue
        # (antes no había NINGÚN lugar donde editarlos). `perfil_completo` es derivado: la UI
        # no adivina la regla.
        "peso_kg": alumno.peso_kg,
        "genero": alumno.genero,
        "perfil_completo": bool(alumno.peso_kg and alumno.genero in ("M", "F")),
        "created_at": alumno.created_at.isoformat() if alumno.created_at else None,
        "antiguedad_dias": dias_de_antiguedad(alta),
        "plan": plan_data,
    }


@router.put("/coach/{coach_id}/alumno/{alumno_id}/perfil")
def actualizar_perfil_alumno_coach(
    coach_id: int,
    alumno_id: int,
    datos: PerfilNivelAlumno,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_coach),
):
    """D2: el coach carga/corrige peso y género del alumno desde la ficha.

    Mismo alcance que `GET .../ficha`: coach solo con su propio `coach_id`, alumno del box del
    token y rol alumno. Es la vía para cerrar los perfiles incompletos que ya existen (el alta
    nueva ya exige los dos datos). Cada cambio se audita con valor anterior/nuevo.
    """
    tenant_id = current_user["tenant_id"]
    rol = current_user.get("rol", "")
    if rol == "coach" and current_user["usuario_id"] != coach_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo puedes editar el perfil de alumnos de tu propio panel",
        )

    alumno = db.query(Usuario).filter(
        Usuario.id == alumno_id,
        Usuario.tenant_id == tenant_id,
        Usuario.rol == RolUsuario.alumno,
    ).first()
    if not alumno:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Alumno no encontrado en este box",
        )

    anterior = {"peso_kg": alumno.peso_kg, "genero": alumno.genero}
    alumno.peso_kg = datos.peso_kg
    alumno.genero = datos.genero
    db.commit()
    db.refresh(alumno)

    # D3: el nivel depende de estos dos datos -> recalcular lo persistido en la misma request.
    recalcular_nivel(db, alumno.id, tenant_id)

    registrar_auditoria(
        db,
        tenant_id=tenant_id,
        usuario_id=current_user["usuario_id"],
        accion="UPDATE",
        entidad="usuario",
        entidad_id=alumno.id,
        detalle={
            "campos": ["peso_kg", "genero"],
            "peso_kg_anterior": anterior["peso_kg"],
            "peso_kg_nuevo": alumno.peso_kg,
            "genero_anterior": anterior["genero"],
            "genero_nuevo": alumno.genero,
            "origen": "ficha_coach",
        },
    )

    return {
        "id": alumno.id,
        "peso_kg": alumno.peso_kg,
        "genero": alumno.genero,
        "perfil_completo": bool(alumno.peso_kg and alumno.genero in ("M", "F")),
    }


# ─────────────────────────────────────────
# ENDPOINT 5: Alumnos en riesgo del tenant (para admin, sin filtrar por coach)
# ─────────────────────────────────────────
@router.get("/tenant/{tenant_id}/en-riesgo")
def alumnos_tenant_en_riesgo(
    tenant_id: Optional[int] = None,
    umbral_dias: int = UMBRAL_ALERTA_DIAS,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """
    Obtiene TODOS los alumnos activos del tenant que estan en riesgo
    (dias sin asistir > umbral). Version global para admin, sin filtrar por coach.
    """
    # 🔒 SEGURIDAD: tenant_id del token; el path param se ignora.
    tenant_id = current_user["tenant_id"]
    alumnos = db.query(Usuario).filter(
        Usuario.tenant_id == tenant_id,
        Usuario.rol == RolUsuario.alumno,
        Usuario.estado == "activo"
    ).all()

    if not alumnos:
        return {
            "status": "success",
            "total_alumnos": 0,
            "total_alerta": 0,
            "alumnos_alerta": []
        }

    # Asistencia REAL (una consulta para los alumnos del box): `reservas.asistio` sobre la
    # fecha de la clase. Ver `services/asistencia_real.py` (bug "En riesgo = 251").
    mapa_asistencias = ultima_asistencia_por_alumno(
        db, tenant_id, [a.id for a in alumnos])

    # El "hoy" es el de CHILE (ver la nota del otro endpoint de riesgo).
    hoy = hoy_santiago()
    data = []
    for alumno in alumnos:
        ultima = mapa_asistencias.get(alumno.id)
        if ultima:
            dias = (hoy - ultima).days
            tiene_historial = True
            ultima_str = str(ultima)
        else:
            dias = None  # Nunca ha asistido
            tiene_historial = False
            ultima_str = "Nunca"
        data.append({
            "id": alumno.id,
            "nombre": alumno.nombre,
            "correo": alumno.correo,
            "telefono": alumno.telefono,
            "ultima_asistencia": ultima_str,
            "dias_ausente": dias,
            "tiene_historial": tiene_historial
        })

    df = pd.DataFrame(data)
    df_alerta = df[
        (df["tiene_historial"] == False) | (df["dias_ausente"] >= umbral_dias)
    ].copy()
    df_alerta = df_alerta.sort_values(
        "dias_ausente", ascending=False, na_position="last")

    return {
        "status": "success",
        "total_alumnos": len(alumnos),
        "total_alerta": len(df_alerta),
        "alumnos_alerta": _registros_json(df_alerta)
    }


# ─────────────────────────────────────────
# ENDPOINT 6: Vencimientos inminentes (proximos 5 dias)
# ─────────────────────────────────────────
@router.get("/tenant/{tenant_id}/vencimientos")
def vencimientos_inminentes(
    tenant_id: Optional[int] = None,
    dias_umbral: int = 7,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Vencimientos de los próximos 7 días (decisión 6).

    Suscripciones vigentes (`estado='activo'`) de alumnos reales (`rol=alumno`,
    `NOT es_prueba`, usuario activo) que vencen entre HOY y HOY+7 días, con
    fechas calculadas en hora de Chile. El Dashboard, KPIs y Fidelización usan
    esta misma lista/regla.

    Lo que NO es un vencimiento (se excluye, alineado con las alertas de renovación):
      * (a) el alumno que YA tiene su siguiente plan en cola (`solicitudes_planes`
            en `en_cola`: el próximo plan está pagado y se activa solo) — la MISMA
            regla de `alertas_email_service._sql_sin_plan_en_cola()`;
      * (b) el alumno que ya tiene OTRA suscripción futura cargada (mismo box y
            usuario, otra fila, estado que llegó a existir, `fecha_inicio` posterior
            a HOY en día de Chile);
      * (c) la propia fila si es futura: un plan que todavía no parte no vence;
      * (d) los planes Prueba (`plan_no_es_prueba(Plan.nombre)` los deja fuera): no son
            una renovación.
    """
    from sqlalchemy import exists, or_
    from sqlalchemy.orm import aliased
    from app.models.suscripcion import Suscripcion
    from app.models.plan import Plan
    from app.core.estados import plan_no_es_prueba
    # `sin_plan_en_cola()` es el espejo ORM de `_sql_sin_plan_en_cola()` (misma regla).
    from app.services.alertas_email_service import sin_plan_en_cola
    from datetime import timedelta

    # 🔒 SEGURIDAD: tenant_id del token; el path param se ignora.
    tenant_id = current_user["tenant_id"]

    hoy = hoy_santiago()
    fecha_limite = hoy + timedelta(days=dias_umbral)

    # (b) "Otra suscripción futura del mismo alumno": la tabla exterior es
    # `suscripciones`, así que la de adentro lleva alias propio. Los estados que no
    # cuentan son los que NUNCA dieron acceso (`pendiente`, `rechazado`) más la baja
    # del box (`inactiva`), las dos listas únicas de `shared.estados`.
    otra = aliased(Suscripcion)
    tiene_otra_futura = exists().where(
        otra.tenant_id == Suscripcion.tenant_id,
        otra.usuario_id == Suscripcion.usuario_id,
        otra.id != Suscripcion.id,
        otra.estado.notin_(ESTADOS_SUSCRIPCION_NUNCA_VIGENTES
                           + ESTADOS_SUSCRIPCION_SIN_ACCESO),
        dia_chile(otra.fecha_inicio) > hoy,
    )

    suscripciones = db.query(Suscripcion, Usuario, Plan).join(
        Usuario, Suscripcion.usuario_id == Usuario.id
    ).join(
        Plan, Suscripcion.plan_id == Plan.id
    ).filter(
        Suscripcion.tenant_id == tenant_id,
        Usuario.tenant_id == tenant_id,
        Usuario.rol == 'alumno',
        Usuario.estado == 'activo',
        Usuario.es_prueba.is_(False),
        Suscripcion.estado == 'activo',
        dia_chile(Suscripcion.fecha_expiracion) >= hoy,
        dia_chile(Suscripcion.fecha_expiracion) <= fecha_limite,
        # (a) ya tiene el siguiente plan en cola: no hay nada que renovar.
        sin_plan_en_cola(Usuario.id, Usuario.tenant_id),
        # (b) ya tiene otra suscripción futura cargada.
        ~tiene_otra_futura,
        # (c) la propia fila no puede ser futura. `fecha_inicio` es NULL-able en la
        # BD real: sin fecha se conserva la fila (se trata como plan ya empezado).
        or_(Suscripcion.fecha_inicio.is_(None),
            dia_chile(Suscripcion.fecha_inicio) <= hoy),
        # (d) el plan Prueba (gratuito) no es una renovación.
        plan_no_es_prueba(Plan.nombre),
    ).all()

    resultado = []
    for s, u, p in suscripciones:
        resultado.append({
            "id": s.id,
            "usuario_id": u.id,
            "nombre": u.nombre,
            "correo": u.correo,
            "plan_nombre": p.nombre,
            "fecha_expiracion": str(fecha_chile(s.fecha_expiracion)),
            "dias_restantes": dias_para_vencer(s.fecha_expiracion),
            "creditos_disponibles": s.creditos_disponibles
        })

    return {
        "status": "success",
        "total_vencimientos": len(resultado),
        "dias_umbral": dias_umbral,
        "alumnos": resultado
    }


# ─────────────────────────────────────────────────────────────────────────
# ENDPOINT 7: Alumnos con plan vencido (recuperación desde Fidelización)
# ─────────────────────────────────────────────────────────────────────────
@router.get("/tenant/{tenant_id}/vencidos")
def alumnos_vencidos(
    tenant_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Alumnos reales que HOY no tienen plan vigente y sí uno ya vencido.

    La definición vive en `app.services.alumnos_vencidos` (regla pura + espejo SQL):
    sin plan vigente hoy (`ids_alumnos_activos`, el "Pase de regreso" no cuenta), sin
    plan programado ni en cola, y con un plan real vencido. Cada fila trae el último
    plan vencido, los días vencido (día Chile), la última asistencia y la marca
    `considerar_beneficio` (> 30 días). No depende de `predictions_churn`.

    Sólo admin: el tenant sale del TOKEN (el path param se ignora).
    """
    # SEGURIDAD: tenant_id del token; el path param se ignora.
    tenant_id = current_user["tenant_id"]
    return alumnos_vencidos_service.listar(db, tenant_id)
