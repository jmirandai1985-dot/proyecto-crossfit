"""
Router de endpoints para gestión de Usuarios
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query, Request, Response
from app.core.urls import url_frontend  # B.2
import bcrypt
from datetime import date, datetime, timezone, timedelta
from pydantic import BaseModel, Field
from sqlalchemy import and_, case, desc, exists, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from typing import List, Literal, Optional
import logging
import secrets
import string
import sentry_sdk

from app.db.database import get_db
from app.models.usuario import Usuario, RolUsuario
from app.models.plan import Plan
from app.models.suscripcion import Suscripcion
# Banderas del padrón (`?con_beneficios=true` y chips "Con beneficio" / "En cola"):
# beneficios de fidelización vigentes y solicitudes de plan en cola.
from app.models.beneficio import Beneficio, EstadoBeneficio
from app.models.solicitud_plan import SolicitudPlan
from app.schemas.usuario import (UsuarioCreate, UsuarioUpdate, UsuarioResponse,
                                UsuarioListItem, nombre_mostrado)
from app.core.dependencies import get_current_user, get_current_admin
from app.core.estados import (ESTADOS_SUSCRIPCION_NUNCA_VIGENTES,
                              NOMBRE_PLAN_PRUEBA, da_acceso_hoy, dia_chile,
                              plan_es_prueba, vigente_hoy)
from app.core.rate_limit import limiter, LIMIT_CRITICO
from app.services.asignaciones_clases import (
    hay_que_liberar_coach,
    liberar_coach,
)
from app.services.asistencia_real import ultima_asistencia_por_alumno
# Último correo manual de invitación de prueba por alumno (columna "Correo" del
# padrón con plan=en_prueba): misma consulta en lote que usa el panel de prueba.
from app.services.alertas_email_service import ultimos_envios_invitacion
# Regla ÚNICA de "alumno con plan de prueba vigente": la comparten el filtro/conteo
# `en_prueba` de este padrón y el campo `en_prueba` que marca `GET /kpis/churn`.
from app.services.prueba_vigente import condicion_prueba_vigente
from app.services import descuento_convenio
from app.services import plan_vencimiento
from app.services.auditoria_service import registrar_auditoria
# Campana del panel: el alta de un ALUMNO desde el panel avisa a TODOS los
# administradores activos del box (incluido el que lo creó).
from app.services.notificaciones_panel import notificar_admins_del_tenant
# Reglas puras del alta: texto del aviso y quién puede ver al autor (`creado_por`).
from app.services.avisos_alta_usuario import (
    mensaje_alumno_creado_por_admin,
    puede_ver_creado_por,
)
# Regla ÚNICA de "plan de prueba" por nombre (prueba/test/trial): la misma que usa
# el Dashboard. La baja diferida la necesita para no programar la baja sobre la
# clase de prueba (gratis). `metricas_service` no importa nada de `app.api`, así
# que este import no crea un ciclo.
from app.services.metricas_service import FRAGMENTOS_PLAN_PRUEBA
# Cancelación del cobro automático (preapproval) al dar de baja: el cliente de MP
# vive en un solo lugar y la baja REUSA su `cancelar_preapproval` (lo mismo que hace
# `POST /suscripciones/{id}/cancelar-recurrente`). Nunca se toca MP directo acá.
from app.services import mercadopago_cliente as mp
# D3: el nivel persistido depende de peso/género; el CRUD admin los puede cambiar.
from app.services.nivel_service import recalcular_nivel
from app.services.email_service import send_solicitud_prueba_clase
# Fase 2 del Sistema de Referidos: el alta del alumno le asigna su código.
from app.services.referidos_service import asignar_codigo_referido
from app.utils.santiago import (
    ahora_santiago,        # instante actual en Chile (misma ventana que beneficios)
    fecha_chile,           # día de Chile de un instante de la BD
    hoy_santiago,          # HOY en Chile (la TZ del proceso es UTC)
    dias_para_vencer,      # días que le quedan al plan (día de Chile, 0 = vence hoy)
    vigente_el_dia,        # el día de vencimiento vale COMPLETO
)
# Buscador del padrón: MISMA normalización que Fidelización (`unaccent` no existe en
# Neon, así que translate()+lower()). `ilike` sólo ignora mayúsculas: "Sebastian" no
# encontraba "Sebastián".
from app.utils.busqueda import columna_normalizada, normalizar
# Validación del RUT chileno compartida con el alta de alumno (`alumnos.py`) y los
# datos bancarios del box: el alta de coach EXIGE el mismo RUT real.
from app.utils.rut import normalizar_rut, validar_rut

router = APIRouter()


# ─── Schema inline para cambio de contraseña ─────────────────────────────
class CambiarPasswordRequest(BaseModel):
    password_actual: str = Field(..., min_length=1,
                                 description="Contraseña actual del usuario")
    nueva_password: str = Field(..., min_length=6,
                                description="Nueva contraseña (mínimo 6 caracteres)")
    confirmar_password: str = Field(..., min_length=6,
                                    description="Confirmación de la nueva contraseña")


def hash_password(password: str) -> str:
    """Hashea una contraseña usando bcrypt directamente"""
    password_bytes = password.encode('utf-8')[:72]
    salt = bcrypt.gensalt()
    hashed = bcrypt.hashpw(password_bytes, salt)
    return hashed.decode('utf-8')


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verifica una contraseña contra su hash"""
    password_bytes = plain_password.encode('utf-8')[:72]
    hashed_bytes = hashed_password.encode('utf-8')
    return bcrypt.checkpw(password_bytes, hashed_bytes)


# ─── Contraseña PROVISIONAL del coach ────────────────────────────────────────
# El alta de coach ya NO recibe contraseña del admin: la genera el backend y se
# la manda al coach por correo (sólo su hash queda en la base). El mínimo pedido
# es 10 caracteres, letras y números; se generan 12 para tener margen.
PASSWORD_PROVISIONAL_LARGO = 12
# Alfabeto sin caracteres ambiguos al copiar/pegar del correo (sin O/0/l/1/I):
# la contraseña se lee de una pantalla y se teclea a mano en el login.
_ALFABETO_MINUSCULAS = "abcdefghijkmnopqrstuvwxyz"      # sin 'l'
_ALFABETO_MAYUSCULAS = "ABCDEFGHJKLMNPQRSTUVWXYZ"       # sin 'I' ni 'O'
_ALFABETO_DIGITOS = "23456789"                          # sin '0' ni '1'
_ALFABETO_PROVISIONAL = (_ALFABETO_MINUSCULAS + _ALFABETO_MAYUSCULAS
                         + _ALFABETO_DIGITOS)


def generar_password_provisional(largo: int = PASSWORD_PROVISIONAL_LARGO) -> str:
    """Contraseña provisional ALEATORIA del coach (`secrets`, mínimo 10).

    Garantiza al menos una letra y un dígito (el requisito del flujo): se sortea
    del alfabeto completo con `secrets.choice` —nunca `random`— y se re-sortea si
    la combinación no lo cumple. La contraseña en claro SÓLO vive en memoria el
    tiempo de mandar el correo: en la base queda `hash_password(...)`.
    """
    largo = max(int(largo), 10)
    while True:
        clave = "".join(secrets.choice(_ALFABETO_PROVISIONAL)
                        for _ in range(largo))
        tiene_letra = any(c.isalpha() for c in clave)
        tiene_digito = any(c.isdigit() for c in clave)
        if tiene_letra and tiene_digito:
            return clave


def _disciplinas_del_coach(db: Session, coach_id: int) -> List[str]:
    """Nombres de las disciplinas ACTIVAS asignadas al coach (best-effort: []).

    Alimenta el correo de credenciales (el coach tiene que ver qué disciplinas le
    asignó el admin). Nunca puede tumbar el alta: si la consulta falla se devuelve
    una lista vacía y el correo lo dice explícitamente.
    """
    try:
        from app.models.coach_disciplina import CoachDisciplina
        from app.models.disciplina import Disciplina
        filas = (
            db.query(Disciplina.nombre)
            .join(CoachDisciplina, CoachDisciplina.disciplina_id == Disciplina.id)
            .filter(
                CoachDisciplina.coach_id == coach_id,
                CoachDisciplina.activo.is_(True),
            )
            .order_by(Disciplina.nombre)
            .all()
        )
        return [nombre for (nombre,) in filas if nombre]
    except Exception as e:  # noqa: BLE001 — best-effort: el correo sale igual
        logging.getLogger("uvicorn.usuarios").warning(
            "No se pudieron leer las disciplinas del coach %s: %s", coach_id, e)
        return []


def _sincronizar_disciplinas_coach(db: Session, tenant_id: int, coach_id: int,
                                   disciplina_ids: List[int]) -> None:
    """Asigna las disciplinas del coach DENTRO de la transacción del alta.

    Misma semántica que `PUT /coach-disciplinas/reemplazar` (upsert + baja lógica
    de las que ya no están) pero en la MISMA transacción del alta, para que el
    correo de credenciales pueda mostrar las disciplinas recién elegidas: el panel
    las manda en el POST y no en un segundo request. Los ids que no pertenecen al
    box se descartan (una disciplina vieja no puede romper el alta).
    """
    from app.models.coach_disciplina import CoachDisciplina
    from app.models.disciplina import Disciplina

    pedidas = {int(d) for d in (disciplina_ids or [])}
    validas = set()
    if pedidas:
        validas = {
            d.id for d in db.query(Disciplina).filter(
                Disciplina.tenant_id == tenant_id,
                Disciplina.id.in_(pedidas),
            ).all()
        }

    actuales = (
        db.query(CoachDisciplina)
        .filter(
            CoachDisciplina.tenant_id == tenant_id,
            CoachDisciplina.coach_id == coach_id,
        )
        .all()
    )
    por_disciplina = {cd.disciplina_id: cd for cd in actuales}

    for disc_id, cd in por_disciplina.items():
        cd.activo = disc_id in validas
    for disc_id in validas - set(por_disciplina):
        db.add(CoachDisciplina(
            tenant_id=tenant_id, coach_id=coach_id,
            disciplina_id=disc_id, activo=True,
        ))


def _normalizar_nombre_coach(nombre: str, rol, es_prueba: bool = False,
                             correo: str = "") -> str:
    """Capitaliza el nombre de un coach; no toca cuentas demo ni de prueba."""
    if str(getattr(rol, "value", rol)) != "coach":
        return nombre
    if es_prueba or "demo" in (nombre or "").lower() or "demo" in (correo or "").lower():
        return nombre
    return " ".join((nombre or "").strip().split()).title()


def _enviar_credenciales_coach(usuario: Usuario, password: str,
                               db: Optional[Session] = None) -> None:
    """Correo con las credenciales provisionales del coach (best-effort).

    Lo comparten el alta normal y la REACTIVACIÓN de un coach dado de baja (el
    admin lo da de alta de nuevo y se reusa la misma fila). El coach entra una
    vez con esta contraseña y el sistema le exige cambiarla
    (`cambiar_password_al_login=True`). Va DESPUÉS del commit y NUNCA puede
    revertir ni tumbar el alta: cualquier error se registra y se ignora.

    Usa `enviar_email_credenciales_coach` (función propia, no la de alumno): el
    correo dice que la cuenta es de COACH, lista las disciplinas asignadas (o dice
    explícitamente que todavía no tiene) y su botón lleva al login.
    """
    try:
        # Import local: el envío queda contenido en este try/except y los tests
        # pueden parchear `email_service` en tiempo de ejecución.
        from app.services.email_service import enviar_email_credenciales_coach
        # `db` es opcional: en el alta/reactivación llega la sesión del request (ya
        # commiteada). Sin sesión el correo sale igual, sin el detalle de disciplinas.
        disciplinas = _disciplinas_del_coach(db, usuario.id) if db is not None else []
        enviar_email_credenciales_coach(
            nombre=nombre_mostrado(usuario.nombre),
            correo=usuario.correo,
            password=password,
            disciplinas=disciplinas,
            tenant_id=usuario.tenant_id,
            coach_id=usuario.id,
        )
    except Exception:
        logging.getLogger("uvicorn.usuarios").exception(
            "No se pudo enviar el correo de credenciales al coach %s",
            usuario.id,
        )


def _enviar_credenciales_alumno(usuario: Usuario, password: str) -> None:
    """Correo con la contraseña PROVISIONAL del alumno (best-effort).

    Lo usa el alta del panel (Admin > Alumnos) cuando el admin NO escribe
    contraseña: el backend la sorteó, guardó sólo su hash y marca
    `cambiar_password_al_login=True`, así que el alumno entra una vez con esta
    clave y el sistema le exige cambiarla. Va DESPUÉS del commit y NUNCA puede
    revertir ni tumbar el alta: cualquier error se registra y se ignora.

    Se manda con `enviar_email_activacion_alumno` (la cuenta ya nace activa y el
    texto dice explícitamente "contraseña provisional" + que se le pedirá
    cambiarla al ingresar). No se usa para las llamadas internas que mandan su
    propia contraseña: esas conservan el correo de siempre.
    """
    try:
        # Import local: el envío queda contenido en este try/except y los tests
        # pueden parchear `email_service` en tiempo de ejecución.
        from app.services.email_service import enviar_email_activacion_alumno
        enviar_email_activacion_alumno(
            {"id": usuario.id,
             "nombre": nombre_mostrado(usuario.nombre),
             "correo": usuario.correo},
            password,
        )
    except Exception:
        logging.getLogger("uvicorn.usuarios").exception(
            "No se pudo enviar el correo de credenciales al alumno %s",
            usuario.id,
        )


def _esta_dado_de_baja(usuario: Usuario) -> bool:
    """Soft delete: `estado` es la fuente de verdad y `activo` su derivado."""
    return (usuario.estado or "") == "baja" or usuario.activo is False


def _otra_cuenta_con_rut_o_correo(db: Session, tenant_id: int, rut: str,
                                  correo: str, excluir_id: int):
    """Otra cuenta del box (CUALQUIER rol) que ya usa ese RUT o ese correo.

    Es el guard de unicidad de la reactivación: el UNIQUE es por tenant
    (`uq_rut_por_tenant` / `uq_correo_por_tenant`), así que la fila que se
    reactiva no puede quedarse con un RUT/correo que ya tiene OTRO usuario (ni
    siquiera de otro rol). Excluye la propia fila que se está reactivando.
    """
    return (
        db.query(Usuario)
        .filter(
            Usuario.tenant_id == tenant_id,
            Usuario.id != excluir_id,
            or_(Usuario.rut == rut, Usuario.correo == correo),
        )
        .order_by(Usuario.id)
        .first()
    )


@router.put("/cambiar-password", status_code=status.HTTP_200_OK)
def cambiar_password(
    datos: CambiarPasswordRequest,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Cambia la contraseña del usuario autenticado.

    Verifica que la contraseña actual sea correcta antes de actualizar.
    Requiere token JWT válido en el header Authorization.
    """
    usuario_id = current_user["usuario_id"]

    # Obtener el usuario con su password_hash actual
    usuario = db.query(Usuario).filter(
        Usuario.id == usuario_id,
        # A-01: `estado` es la fuente de verdad (columna `activo` se deriva, CHECK 034).
        Usuario.estado == "activo",
    ).first()

    if not usuario:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Usuario no encontrado"
        )

    # Verificar que la contraseña actual sea correcta
    if not verify_password(datos.password_actual, usuario.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La contraseña actual es incorrecta"
        )

    # Verificar que nueva contraseña y confirmación coincidan
    if datos.nueva_password != datos.confirmar_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La nueva contraseña y su confirmación no coinciden"
        )

    # Verificar que la nueva contraseña sea diferente a la actual
    if verify_password(datos.nueva_password, usuario.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La nueva contraseña debe ser diferente a la actual"
        )

    # Hashear y guardar la nueva contraseña
    usuario.password_hash = hash_password(datos.nueva_password)
    db.commit()

    return {"message": "Contraseña actualizada exitosamente"}


@router.post("/", response_model=UsuarioResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit(LIMIT_CRITICO)
def crear_usuario(
    request: Request,
    response: Response,
    usuario_data: UsuarioCreate,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Crea un nuevo usuario en el sistema. Solo admin (tenant del token)."""
    # 🔒 SEGURIDAD: tenant_id SIEMPRE del token JWT.
    usuario_data.tenant_id = current_user["tenant_id"]

    # ── RUT REAL obligatorio para coaches (misma regla que el alta de alumno) ──
    # El formulario del panel generaba "TEMP-1234567" para no pedir RUT; ese
    # placeholder ya no sirve como identidad: el coach se da de alta con su RUT
    # real y validado (`app.utils.rut`, mismo módulo que usa `alumnos.py`).
    # Va ANTES de las consultas para rechazar sin tocar la base.
    if usuario_data.rol == RolUsuario.coach:
        rut_normalizado = normalizar_rut(usuario_data.rut)
        if rut_normalizado.startswith("TEMP-"):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=("El RUT del coach no puede ser temporal (TEMP-): "
                        "ingresa el RUT real."),
            )
        if not validar_rut(rut_normalizado):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=("RUT inválido: ingresa el RUT real del coach "
                        "(formato chileno, ej. 12345678-9)."),
            )

    # ── Re-alta de un COACH dado de baja: se REACTIVA el mismo registro ──────
    # El panel oculta a los coaches dados de baja y no tiene un botón aparte:
    # para volver a habilitar a alguien, el admin lo da de alta de nuevo. Si el
    # RUT o el correo ya existen en el box y ESA cuenta está de baja, se
    # actualiza la fila existente (mismo id) en vez de crear una nueva. Si la
    # cuenta está vigente es un conflicto: no se toca nada.
    if usuario_data.rol == RolUsuario.coach:
        # `.all()` en vez de `.first()`: si hubiera más de un coach con ese
        # RUT/correo, primero se decide si ALGUNO está vigente. Depender del
        # orden de `.first()` podía reactivar una baja y chocar con la vigente.
        existentes = (
            db.query(Usuario)
            .filter(
                Usuario.tenant_id == usuario_data.tenant_id,
                # Sólo coaches: un alumno con el mismo RUT/correo nunca se
                # "reactiva" como coach (ni se le pisan sus datos desde acá).
                Usuario.rol == RolUsuario.coach,
                or_(Usuario.rut == usuario_data.rut,
                    Usuario.correo == usuario_data.correo),
            )
            .order_by(Usuario.id)
            .all()
        )
        if existentes:
            if any(not _esta_dado_de_baja(coach) for coach in existentes):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=("Ya existe un coach activo con ese RUT/correo en "
                            "este box."),
                )
            existente = existentes[0]
            # El RUT/correo que se van a grabar también tienen que estar libres
            # en CUALQUIER otra cuenta del box: si pertenecen a otra cuenta, el
            # commit reventaría por `uq_rut_por_tenant` / `uq_correo_por_tenant`.
            if _otra_cuenta_con_rut_o_correo(
                    db, usuario_data.tenant_id, usuario_data.rut,
                    usuario_data.correo, excluir_id=existente.id) is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=("Ya existe otra cuenta con ese RUT/correo en "
                            "este box."),
                )
            # Reactivación: datos del formulario + contraseña provisional NUEVA.
            # Se genera al azar (nunca se reusa la anterior: el coach de baja pudo
            # haberla cambiado y además no la conocemos) y sólo se guarda el hash.
            password_provisional = generar_password_provisional()
            existente.nombre = usuario_data.nombre
            existente.correo = usuario_data.correo
            existente.telefono = usuario_data.telefono
            existente.rut = usuario_data.rut
            existente.password_hash = hash_password(password_provisional)
            existente.cambiar_password_al_login = True
            existente.estado = "activo"
            existente.activo = True
            # Disciplinas elegidas en el mismo formulario del alta (misma
            # transacción): el correo de credenciales las muestra.
            if usuario_data.disciplina_ids is not None:
                _sincronizar_disciplinas_coach(
                    db, usuario_data.tenant_id, existente.id,
                    usuario_data.disciplina_ids)
            try:
                db.commit()
            except IntegrityError:
                # Carrera con otra alta/edición: el UNIQUE por tenant manda.
                # Nunca un 500 por duplicado: se revierte y se responde 409.
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=("Ya existe otra cuenta con ese RUT/correo en "
                            "este box."),
                )
            db.refresh(existente)
            _enviar_credenciales_coach(existente, password_provisional, db=db)
            response.status_code = status.HTTP_200_OK
            return existente

    # Verificar si el RUT ya existe en este tenant
    existing_rut = db.query(Usuario).filter(
        Usuario.tenant_id == usuario_data.tenant_id,
        Usuario.rut == usuario_data.rut
    ).first()

    if existing_rut:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Ya existe un usuario con el RUT {usuario_data.rut} en este box"
        )

    # Verificar si el correo ya existe en este tenant
    existing_email = db.query(Usuario).filter(
        Usuario.tenant_id == usuario_data.tenant_id,
        Usuario.correo == usuario_data.correo
    ).first()

    if existing_email:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Ya existe un usuario con el correo {usuario_data.correo} en este box"
        )

    # Crear el nuevo usuario
    # ── `estado` es la fuente de verdad; `activo` se deriva (CHECK de la 034) ──
    estado_nuevo = (usuario_data.estado or "activo")
    # ── La contraseña del COACH y del ALUMNO la genera el BACKEND ────────────
    # El modal del alta ya no pide contraseña: el admin escribe nombre, correo,
    # RUT (y disciplinas / peso / género según el rol) y estado. Para un coach se
    # sortea SIEMPRE una provisional con `secrets` (mínimo 10, letras y números) y
    # la del payload se IGNORA a propósito (antes el admin la elegía a mano y
    # viajaba en texto plano en el request y en la BD de test de los operadores).
    # Para un alumno la provisional se genera SÓLO si el payload no trae
    # contraseña: las llamadas internas (migración, scripts, otros servicios) sí
    # la mandan y se respeta tal cual, sin cambiar su comportamiento.
    es_coach = usuario_data.rol == RolUsuario.coach
    es_alumno = usuario_data.rol == RolUsuario.alumno
    password_del_payload = (usuario_data.password or "").strip()
    password_provisional = None
    if es_coach:
        password_provisional = generar_password_provisional()
    elif es_alumno and not password_del_payload:
        password_provisional = generar_password_provisional()
    db_usuario = Usuario(
        tenant_id=usuario_data.tenant_id,
        rut=usuario_data.rut,
        nombre=usuario_data.nombre,
        telefono=usuario_data.telefono,
        correo=usuario_data.correo,
        password_hash=hash_password(
            password_provisional or usuario_data.password),
        rol=usuario_data.rol,
        activo=(estado_nuevo == "activo"), estado=estado_nuevo,
        # El alumno que entra con la clave provisional también la cambia al
        # ingresar; los demás roles ya nacían con el flag en True.
        cambiar_password_al_login=True,
        # D2: perfil para el nivel (el formulario del box los exige para rol alumno).
        peso_kg=usuario_data.peso_kg,
        genero=usuario_data.genero,
        # Migración 109: QUIÉN creó la cuenta desde el panel (el admin del token).
        creado_por=current_user["usuario_id"],
    )

    db.add(db_usuario)
    db.flush()

    # ── Disciplinas del coach en la MISMA transacción del alta ──────────────
    # El panel las elige en el mismo modal: si se asignaran en un segundo
    # request, el correo de credenciales (que se manda al final) saldría siempre
    # "sin disciplinas". `None` = el cliente no las manda (no se toca nada).
    if es_coach and usuario_data.disciplina_ids is not None:
        _sincronizar_disciplinas_coach(
            db, db_usuario.tenant_id, db_usuario.id, usuario_data.disciplina_ids)

    # ── FIX P3 (consistencia: alta por admin == flujo de landing) ──
    # Antes el alta directa dejaba al alumno SIN suscripción: no entraba al gate
    # de modo prueba (veía todo el menú) y además no podía reservar (sin
    # membresía activa). Ahora se crea la misma suscripción "Prueba" del landing
    # (1 token, 7 días), en estado ACTIVO porque el usuario ya se crea activo
    # (en el landing la suscripción pasa de pendiente→activa al activarse).
    # Resultado: el alumno entra al modo prueba real (require_full_access).
    if usuario_data.rol == RolUsuario.alumno:
        plan_prueba = db.query(Plan).filter(
            Plan.tenant_id == db_usuario.tenant_id,
            plan_es_prueba(Plan.nombre),
        ).first()
        if not plan_prueba:
            plan_prueba = Plan(
                tenant_id=db_usuario.tenant_id, nombre=NOMBRE_PLAN_PRUEBA, creditos=1,
                es_ilimitado=False, precio_clp=0, duracion_dias=7, activo=True,
            )
            db.add(plan_prueba)
            db.flush()
        db.add(Suscripcion(
            tenant_id=db_usuario.tenant_id,
            usuario_id=db_usuario.id,
            plan_id=plan_prueba.id,
            estado="activo",
            creditos_totales=1,
            creditos_disponibles=1,
            fecha_inicio=datetime.now(timezone.utc),
            fecha_expiracion=datetime.now(timezone.utc) + timedelta(days=7),
        ))

    # ── Sistema de Referidos (Fase 2): código SOLO para alumnos ────────────
    # Se asigna DENTRO de la misma transacción del alta: `asignar_codigo_referido`
    # hace flush() y el commit de abajo es el único que persiste alumno +
    # suscripción + código. Si la generación falla, se revierte TODO (no queda
    # un alumno sin código ni un código huérfano).
    if usuario_data.rol == RolUsuario.alumno:
        try:
            asignar_codigo_referido(db, db_usuario)
        except Exception:
            db.rollback()
            logging.getLogger("uvicorn.usuarios").exception(
                "Alta de alumno revertida: falló la generación del código "
                "de referido")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=("No se pudo completar el alta: falló la generación "
                        "del código de referido"),
            )

    db.commit()
    db.refresh(db_usuario)

    # ── Campana: alumno nuevo creado desde el panel ─────────────────────────
    # SOLO cuando el rol creado es alumno. Avisa a TODOS los administradores
    # activos del box, incluido el que hizo el alta (`notificar_admins_del_tenant`
    # filtra por `usuarios.tenant_id` + `rol = administrador` + `estado = activo`).
    # Va DESPUÉS del commit y el helper maneja el aviso en su propia transacción
    # (best-effort): si falla, el alta ya quedó guardada y el flujo no se cae.
    # Los coaches y otros roles NO avisan.
    if es_alumno:
        notificar_admins_del_tenant(
            db,
            db_usuario.tenant_id,
            "alumno_nuevo",
            mensaje_alumno_creado_por_admin(
                nombre_mostrado(current_user.get("nombre") or ""),
                nombre_mostrado(db_usuario.nombre),
                db_usuario.correo,
            ),
        )

    # ── Email con las credenciales del ALUMNO ──
    # Va DESPUÉS del commit: si el alta falla, no se envía el correo.
    # Son dos correos distintos según QUIÉN eligió la clave:
    #   * Alta normal del panel (sin `password` en el payload): el backend generó
    #     la provisional y se manda el correo de credenciales, que dice
    #     "contraseña provisional" y avisa que se le pedirá cambiarla al ingresar.
    #   * Llamadas internas (migración, scripts, otros servicios) que mandan su
    #     propia contraseña: se conserva el correo de siempre, sin tocar su flujo.
    # El coach tiene su propio envío más abajo (mismo patrón best-effort).
    if es_alumno:
        if password_provisional is not None:
            _enviar_credenciales_alumno(db_usuario, password_provisional)
        else:
            try:
                send_solicitud_prueba_clase(
                    db_usuario.nombre,
                    db_usuario.correo,
                    usuario_data.password,
                    url_frontend("/login"),
                    tenant_id=db_usuario.tenant_id,
                )
            except Exception as e:
                sentry_sdk.capture_exception(e)
                logging.getLogger("uvicorn.usuarios").warning(
                    "Fallo al enviar email de credenciales al alumno")

    # ── Email con las credenciales temporales (COACH) ──
    # Mismo patrón best-effort que el alumno: va DESPUÉS del commit y NUNCA puede
    # revertir ni tumbar el alta. `crear_usuario` fuerza
    # `cambiar_password_al_login=True`, así que el coach entra una vez con esta
    # contraseña provisional y el sistema le exige cambiarla. La contraseña que se
    # manda es la que GENERÓ el backend (la del payload se ignora).
    # El envío vive en `_enviar_credenciales_coach` porque la REACTIVACIÓN de un
    # coach dado de baja usa exactamente la misma lógica.
    if es_coach:
        _enviar_credenciales_coach(db_usuario, password_provisional, db=db)

    # ── Auditoría interna: alta de usuario (posible cambio de rol) ──
    registrar_auditoria(
        db,
        tenant_id=current_user["tenant_id"],
        usuario_id=current_user["usuario_id"],
        accion="CREATE",
        entidad="usuario",
        entidad_id=db_usuario.id,
        detalle={"rol": db_usuario.rol.value if hasattr(db_usuario.rol, "value") else str(db_usuario.rol),
                 "correo": db_usuario.correo},
    )

    return db_usuario


def _suscripcion_vigente_existe(tenant_id: int, hoy: Optional[date] = None):
    """EXISTS de una suscripción ACTIVA y VIGENTE HOY del alumno.

    Usa la MISMA regla de vigencia que `dashboard_admin.ids_alumnos_activos`
    (tarjeta "Alumnos activos" del Dashboard): `vigente_hoy` con fecha de
    expiración Y fecha de inicio, en día chileno, de modo que un plan que AÚN NO
    EMPIEZA no cuenta como "con plan". Estado `activo` igual que
    `obtener_membresia_activa` y la columna "Plan activo"/"Vence". Se correlaciona
    con `Usuario.id` y filtra por el tenant del token.

    NO excluye cuentas `es_prueba`: eso lo controla el checkbox "Excluir cuentas
    de prueba" (`excluir_prueba=true`) que ya existe en el padrón. Con ese
    checkbox marcado, "Con plan" debe coincidir con "Alumnos activos" del
    Dashboard (misma vigencia, mismo `es_prueba=false`).
    """
    hoy = hoy or hoy_santiago()
    return exists().where(
        Suscripcion.tenant_id == tenant_id,
        Suscripcion.usuario_id == Usuario.id,
        Suscripcion.estado == "activo",
        vigente_hoy(Suscripcion.fecha_expiracion, Suscripcion.fecha_inicio, hoy=hoy),
    )


def _suscripcion_prueba_vigente_existe(tenant_id: int, hoy: Optional[date] = None):
    """EXISTS del chip "En prueba": suscripción ACTIVA del plan "Prueba" no vencida.

    Regla ÚNICA compartida por el filtro `plan=en_prueba` y el conteo `en_prueba`:
    `estado='activo'` + `Plan.nombre='Prueba'` (del mismo box) y `fecha_expiracion`
    no vencida en día de Chile (`vigente_hoy`: el día de vencimiento vale
    completo). Es la misma condición del FIX 3 de `aprobacion_planes.py` (que
    expira las suscripciones activas del plan "Prueba" al aprobar un plan pago).
    NO usa `usuarios.es_prueba` (eso marca cuentas de prueba del equipo): la
    casilla "Excluir cuentas de prueba" se aplica aparte sobre la consulta base.
    Se correlaciona con `Usuario.id` y filtra por el tenant del token.

    La condición vive en `app/services/prueba_vigente.py` (`condicion_prueba_vigente`)
    porque `GET /kpis/churn` marca el mismo `en_prueba` en cada fila: acá queda sólo el
    nombre histórico que usan el filtro y el conteo de este router.
    """
    return condicion_prueba_vigente(tenant_id, hoy=hoy)


def _suscripcion_pasada_real_existe(tenant_id: int, hoy: date):
    """EXISTS de una suscripción REAL con la expiración ya pasada (día Chile).

    "Real" = estado ∉ `ESTADOS_SUSCRIPCION_NUNCA_VIGENTES` (`pendiente` y
    `rechazado` no cuentan: nunca fueron plan). El día de vencimiento vale
    completo, así que "ya pasó" es día chileno de expiración < hoy.
    """
    return exists().where(
        Suscripcion.tenant_id == tenant_id,
        Suscripcion.usuario_id == Usuario.id,
        Suscripcion.estado.notin_(ESTADOS_SUSCRIPCION_NUNCA_VIGENTES),
        dia_chile(Suscripcion.fecha_expiracion) < hoy,
    )


def _suscripcion_futura_existe(tenant_id: int, hoy: date):
    """EXISTS de una suscripción REAL que aún no empieza y no está vencida."""
    return exists().where(
        Suscripcion.tenant_id == tenant_id,
        Suscripcion.usuario_id == Usuario.id,
        Suscripcion.estado.notin_(ESTADOS_SUSCRIPCION_NUNCA_VIGENTES),
        dia_chile(Suscripcion.fecha_inicio) > hoy,
        dia_chile(Suscripcion.fecha_expiracion) >= hoy,
    )


def _suscripcion_vencida_existe(tenant_id: int, hoy: Optional[date] = None):
    """ALUMNO VENCIDO para el chip "Vencidos".

    Tiene un plan real con la expiración pasada Y NO tiene ninguna suscripción
    vigente hoy (misma `vigente_hoy` con expiración e inicio que "Con plan")
    ni una suscripción futura (inicio > hoy, aún no vencida). Quien nunca tuvo
    plan no cumple la primera condición. Si compra/le cargan un plan vigente o
    futuro deja de cumplirla de inmediato. No excluye `es_prueba`: eso lo
    controla el checkbox del padrón.
    """
    hoy = hoy or hoy_santiago()
    return and_(
        _suscripcion_pasada_real_existe(tenant_id, hoy),
        ~_suscripcion_vigente_existe(tenant_id, hoy=hoy),
        ~_suscripcion_futura_existe(tenant_id, hoy),
    )


def _ultima_expiracion_suscripcion(tenant_id: int):
    """Subconsulta escalar: `max(fecha_expiracion)` de las suscripciones reales.

    Ordena el chip "Vencidos" por la expiración del último plan, más reciente
    primero. Es una subconsulta correlacionada con `Usuario.id` (sin N+1).
    """
    return (
        select(func.max(Suscripcion.fecha_expiracion))
        .where(
            Suscripcion.tenant_id == tenant_id,
            Suscripcion.usuario_id == Usuario.id,
            Suscripcion.estado.notin_(ESTADOS_SUSCRIPCION_NUNCA_VIGENTES),
        )
        .correlate(Usuario)
        .scalar_subquery()
    )


# ── Beneficios vigentes y plan en cola (chips y banderas del padrón) ──────────
# Las reglas son las MISMAS que usan la pantalla de Beneficios y la ficha:
#   * convenio: `usuarios.descuento_convenio_pct` > 0 y VIGENTE (solo informativo:
#     vale mientras haya una suscripción activa EN CURSO, hasta su fecha_expiracion);
#   * fidelización: beneficio `ofrecido` cuya ventana no pasó (`esta_vivo` de
#     `beneficios_service`: estado ofrecido + vigente_hasta > ahora);
#   * plan en cola: `solicitudes_planes.estado = 'en_cola'`.
# Los EXISTS se correlacionan con `Usuario.id` y el tenant del token.
def _convenio_activo_existe(hoy: Optional[date] = None):
    """Condición SQL: el alumno tiene un porcentaje informativo VIGENTE.

    El convenio es SOLO INFORMATIVO (2026-12) y vale mientras dure el plan EN
    CURSO: `descuento_convenio_pct > 0` + una suscripción activa que ya empezó y
    no venció hoy (días de Chile; un plan en cola no cuenta).
    """
    hoy = hoy or hoy_santiago()
    return and_(
        Usuario.descuento_convenio_pct.isnot(None),
        Usuario.descuento_convenio_pct > 0,
        exists().where(
            Suscripcion.tenant_id == Usuario.tenant_id,
            Suscripcion.usuario_id == Usuario.id,
            Suscripcion.estado == "activo",
            vigente_hoy(Suscripcion.fecha_expiracion, Suscripcion.fecha_inicio, hoy),
        ),
    )


def _beneficio_fidelizacion_existe(tenant_id: int, ahora: Optional[datetime] = None):
    """EXISTS de un beneficio de fidelización usable HOY (mismo criterio que `esta_vivo`)."""
    momento = ahora or ahora_santiago()
    return exists().where(
        Beneficio.tenant_id == tenant_id,
        Beneficio.alumno_id == Usuario.id,
        Beneficio.estado == EstadoBeneficio.ofrecido,
        Beneficio.vigente_hasta > momento,
    )


def _con_beneficio_existe(tenant_id: int, ahora: Optional[datetime] = None,
                          hoy: Optional[date] = None):
    """EXISTS de "Con beneficio": convenio vigente O beneficio de fidelización sin usar."""
    momento = ahora or ahora_santiago()
    return or_(
        _convenio_activo_existe(hoy=hoy or momento.date()),
        _beneficio_fidelizacion_existe(tenant_id, ahora=momento),
    )


def _plan_en_cola_existe(tenant_id: int):
    """EXISTS de una solicitud de plan pagada y esperando que termine el plan actual."""
    return exists().where(
        SolicitudPlan.tenant_id == tenant_id,
        SolicitudPlan.alumno_id == Usuario.id,
        SolicitudPlan.estado == "en_cola",
    )


def _banderas_beneficios_alumno(usuario, con_beneficio_ids, en_cola_ids,
                                vigencia=None, hoy: Optional[date] = None) -> dict:
    """Banderas de UN alumno a partir de los ids ya resueltos en lote (sin consultas).

    El convenio sale de la fila (`descuento_convenio_pct`) pero SOLO cuenta si
    sigue VIGENTE (`descuento_convenio.convenio_vigente`): `vigencia` es la
    `fecha_expiracion` del plan EN CURSO (None = sin plan en curso -> no vigente;
    un plan en cola no cuenta). Los otros dos salen de los conjuntos
    `con_beneficio_ids` / `en_cola_ids` que arma `_banderas_beneficios_en_lote`.
    """
    pct = descuento_convenio.convenio_vigente(usuario, vigencia, hoy)
    return {
        "tiene_convenio": pct is not None,
        "descuento_convenio_pct": float(pct) if pct is not None else None,
        "descuento_pct_mostrado": (
            descuento_convenio.porcentaje_mostrado(pct)
            if pct is not None else None),
        "tiene_beneficio": usuario.id in con_beneficio_ids,
        "en_cola": usuario.id in en_cola_ids,
    }


def _banderas_beneficios_en_lote(db: Session, tenant_id: int, usuarios,
                                 ahora: Optional[datetime] = None) -> dict:
    """`{usuario_id: banderas}` para la página entera: TRES consultas en lote, sin N+1.

    Las consultas traen sólo los `alumno_id` distintos de los ids pedidos; el
    resultado se indexa en un `set`/dict y el armado final es en memoria. La
    tercera consulta es la vigencia del plan EN CURSO (para el convenio
    informativo: vale hasta su `fecha_expiracion`).
    """
    ids = [u.id for u in usuarios]
    con_beneficio_ids, en_cola_ids, vigencias = set(), set(), {}
    if ids:
        momento = ahora or ahora_santiago()
        con_beneficio_ids = {
            fila[0] for fila in db.query(Beneficio.alumno_id).filter(
                Beneficio.tenant_id == tenant_id,
                Beneficio.alumno_id.in_(ids),
                Beneficio.estado == EstadoBeneficio.ofrecido,
                Beneficio.vigente_hasta > momento,
            ).distinct().all()
        }
        en_cola_ids = {
            fila[0] for fila in db.query(SolicitudPlan.alumno_id).filter(
                SolicitudPlan.tenant_id == tenant_id,
                SolicitudPlan.alumno_id.in_(ids),
                SolicitudPlan.estado == "en_cola",
            ).distinct().all()
        }
        vigencias = plan_vencimiento.vencimiento_en_curso_lote(
            db, tenant_id, ids, hoy=momento.date())
    return {
        u.id: _banderas_beneficios_alumno(
            u, con_beneficio_ids, en_cola_ids,
            vigencia=vigencias.get(u.id), hoy=(ahora or ahora_santiago()).date(),
        )
        for u in usuarios
    }


def _plan_vencido_en_lote(db: Session, tenant_id: int, usuarios,
                          hoy: Optional[date] = None) -> set:
    """Ids de los alumnos con PLAN VENCIDO en esta página, en UNA consulta.

    Usa EXACTAMENTE `_suscripcion_vencida_existe` (la misma expresión del chip
    "Vencidos" y del filtro `plan=vencido`): la bandera `plan_vencido` de la fila
    no puede discrepar del chip. Una sola consulta con IN para toda la página
    (sin N+1); sin ids no consulta.
    """
    ids = [u.id for u in usuarios]
    if not ids:
        return set()
    hoy = hoy or hoy_santiago()
    filas = (
        db.query(Usuario.id)
        .filter(
            Usuario.id.in_(ids),
            Usuario.tenant_id == tenant_id,
            _suscripcion_vencida_existe(tenant_id, hoy),
        )
        .all()
    )
    return {fila[0] for fila in filas}


def _items_con_beneficios(db: Session, tenant_id: int, usuarios) -> List[dict]:
    """Filas del listado + banderas del padrón (solo con `?con_beneficios=true`).

    Todo se calcula en lote para la página (sin N+1): `_banderas_beneficios_en_lote`
    (3 consultas: beneficios, cola y vigencia del plan en curso), `_plan_vencido_en_lote` (1)
    y `ultimos_envios_invitacion` (1).
    `plan_vencido` usa la MISMA regla del chip "Vencidos" y `ultimo_envio_invitacion`
    es el último correo manual de invitación de prueba (`estado='enviado'`), que el
    padrón pinta como "Enviado hoy HH:MM" / "Último envío: dd/mm".
    """
    banderas = _banderas_beneficios_en_lote(db, tenant_id, usuarios)
    vencidos = _plan_vencido_en_lote(db, tenant_id, usuarios)
    ultimos_invitacion = ultimos_envios_invitacion(db, [u.id for u in usuarios])
    return [
        {
            "id": u.id,
            "nombre": u.nombre,
            "correo": u.correo,
            "telefono": u.telefono,
            "rol": u.rol,
            "activo": u.activo,
            "estado": u.estado,
            "baja_programada_en": getattr(u, "baja_programada_en", None),
            "created_at": getattr(u, "created_at", None),
            "plan_vencido": u.id in vencidos,
            "ultimo_envio_invitacion": ultimos_invitacion.get(u.id),
            **banderas.get(u.id, {}),
        }
        for u in usuarios
    ]


def _aplicar_alta_mes(query, alta, hoy: date):
    """Filtra el padrón por alta del MES EN CURSO (día chileno).

    `alta='mes'` incluye todas las fichas de alumno creadas en el mes (contrato
    histórico del padrón). `alta='mes_sin_migracion'` aplica la MISMA definición
    de "Nuevo" que la tarjeta y el desglose del Dashboard: creado en el mes, NO
    migrado (`origen_adquisicion <> 'migracion'` o NULL) y con pago real de
    membresía/matrícula en el mes o suscripción al plan Prueba. Así el número de
    la tarjeta, su detalle y esta lista coinciden exactamente.
    """
    if alta not in ("mes", "mes_sin_migracion"):
        return query
    # Día CHILENO del alta (no el de la sesión UTC de Postgres): el 1° de mes a
    # las 00:30 de Chile es el mes anterior en UTC y no puede quedar fuera.
    inicio = date(hoy.year, hoy.month, 1)
    fin = (date(hoy.year + 1, 1, 1) if hoy.month == 12
           else date(hoy.year, hoy.month + 1, 1))
    query = query.filter(
        dia_chile(Usuario.created_at) >= inicio,
        dia_chile(Usuario.created_at) < fin,
    )
    if alta == "mes_sin_migracion":
        from app.services import alumnos_nuevos as alumnos_nuevos_svc
        query = query.filter(
            text(alumnos_nuevos_svc._sql_es_nuevo("usuarios")).bindparams(
                desde=inicio, hasta=fin))
    return query


# ── Conteos de los chips Todos / Con plan / Vencidos / Sin plan (PADRÓN) ─────
# Declarado ANTES de `/{usuario_id}`: si no, FastAPI intenta leer "conteo-plan"
# como un id numérico y responde 422.
@router.get("/conteo-plan")
def contar_alumnos_por_plan(
    tenant_id: Optional[int] = None,
    estado: Optional[str] = Query(
        None, description="Filtra por estado: activo | pendiente_activacion | "
                          "rechazado | baja"),
    alta: Optional[Literal["mes", "mes_sin_migracion"]] = Query(
        None, description="Filtra por fecha de alta: 'mes' = creados este mes "
                          "(America/Santiago); 'mes_sin_migracion' = además sin "
                          "traspasos de migración"),
    excluir_prueba: bool = Query(
        False, description="Si true, oculta las cuentas `es_prueba` del padrón."),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Conteos para los chips "Todos / Con plan / Vencidos / Sin plan / En prueba"
    y "Con beneficio / En cola" del padrón.

    Misma base que `GET /usuarios/` cuando lo consume el padrón: rol `alumno`,
    tenant del token y, sin `estado`, excluye las bajas (`estado != 'baja'`).
    Respeta `estado`, `excluir_prueba` y `alta`; NO depende de `buscar` (los chips
    cuentan el padrón completo y la búsqueda se aplica dentro del filtro elegido).
    "Con plan" = suscripción estado 'activo' y vigente hoy con la MISMA regla del
    Dashboard (`vigente_hoy` con expiración e inicio): un plan que aún no empieza
    no cuenta; "Vencidos" = plan real con expiración pasada y sin plan vigente ni
    futuro (ver `_suscripcion_vencida_existe`); "Sin plan" = el resto del padrón
    (SIGUE incluyendo a los vencidos; los chips no suman); "En prueba" =
    suscripción activa del plan "Prueba" no vencida (misma regla que el filtro
    `plan=en_prueba`; sigue contando en "Con plan"). Una sola consulta con
    agregados condicionales.
    """
    # 🔒 SEGURIDAD: tenant del token; el query param se ignora.
    tenant_id = current_user["tenant_id"]
    hoy = hoy_santiago()
    con_plan = _suscripcion_vigente_existe(tenant_id, hoy=hoy)
    vencido = _suscripcion_vencida_existe(tenant_id, hoy)
    con_beneficio = _con_beneficio_existe(tenant_id, ahora=ahora_santiago(), hoy=hoy)
    en_cola = _plan_en_cola_existe(tenant_id)
    en_prueba = _suscripcion_prueba_vigente_existe(tenant_id, hoy=hoy)
    query = db.query(
        func.count(Usuario.id).label("todos"),
        func.count(case((con_plan, Usuario.id))).label("con_plan"),
        func.count(case((vencido, Usuario.id))).label("vencidos"),
        func.count(case((con_beneficio, Usuario.id))).label("con_beneficio"),
        func.count(case((en_cola, Usuario.id))).label("en_cola"),
        func.count(case((en_prueba, Usuario.id))).label("en_prueba"),
    ).filter(
        Usuario.tenant_id == tenant_id,
        Usuario.rol == "alumno",
    )

    if estado:
        query = query.filter(Usuario.estado == estado)
    else:
        query = query.filter(Usuario.estado != "baja")

    query = _aplicar_alta_mes(query, alta, hoy)

    if excluir_prueba:
        query = query.filter(Usuario.es_prueba.is_(False))

    (todos, con_plan_total, vencidos_total, con_beneficio_total,
     en_cola_total, en_prueba_total) = query.one()
    todos = int(todos or 0)
    con_plan_total = int(con_plan_total or 0)
    vencidos_total = int(vencidos_total or 0)
    return {
        "todos": todos,
        "con_plan": con_plan_total,
        "vencidos": vencidos_total,
        # "Con beneficio" = convenio activo o beneficio de fidelización sin usar.
        "con_beneficio": int(con_beneficio_total or 0),
        # "En cola" = solicitud de plan en estado `en_cola`.
        "en_cola": int(en_cola_total or 0),
        # "En prueba" = suscripción activa del plan "Prueba" no vencida (misma
        # regla que el filtro `plan=en_prueba`). Sigue contando en "Con plan".
        "en_prueba": int(en_prueba_total or 0),
        # "Sin plan" NO cambia: sigue siendo todo lo que no está vigente hoy,
        # incluidos los vencidos.
        "sin_plan": max(0, todos - con_plan_total),
    }


@router.get("/{usuario_id}", response_model=UsuarioResponse)
def obtener_usuario(
    usuario_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Obtiene un usuario por su ID. Solo admin (tenant del token)."""
    # 🔒 SEGURIDAD: tenant del token (antes no filtraba por tenant).
    tenant_id = current_user["tenant_id"]
    usuario = db.query(Usuario).filter(
        Usuario.id == usuario_id,
        Usuario.tenant_id == tenant_id,
    ).first()

    if not usuario:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Usuario con ID {usuario_id} no encontrado"
        )

    # ── Quién creó a este usuario (migración 109) ────────────────────────────
    # El NOMBRE del administrador que hizo el alta se expone SOLO al personal
    # del box (administrador o coach, ver `puede_ver_creado_por`); si alguna vez
    # consulta el propio alumno, el campo queda vacío. Se resuelve con UNA
    # consulta y solo cuando `creado_por` tiene valor (usuarios anteriores
    # quedan en None sin consultar nada).
    respuesta = UsuarioResponse.model_validate(usuario)
    # Porcentaje informativo (SOLO INFORMATIVO: no cambia precios de ninguna compra).
    # Vigente mientras dure su plan EN CURSO, hasta su `fecha_expiracion`; sin plan
    # en curso (o vencido ese día) queda en None. Un plan en cola no cuenta.
    if usuario.descuento_convenio_pct is not None:
        en_curso = plan_vencimiento.suscripcion_en_curso(
            db, usuario, tenant_id=tenant_id)
        vence = en_curso[0].fecha_expiracion if en_curso is not None else None
        pct_vigente = descuento_convenio.convenio_vigente(usuario, vence)
        if pct_vigente is not None:
            respuesta.descuento_convenio_vigente_pct = float(pct_vigente)
            respuesta.descuento_convenio_vigente_hasta = fecha_chile(vence)
    if usuario.creado_por and puede_ver_creado_por(current_user.get("rol")):
        creador = db.query(Usuario.nombre).filter(
            Usuario.id == usuario.creado_por,
            Usuario.tenant_id == tenant_id,
        ).first()
        if creador is not None:
            respuesta.creado_por_nombre = nombre_mostrado(creador.nombre)
    return respuesta


class DescuentoConvenioUpdate(BaseModel):
    """Body del PUT /usuarios/{id}/descuento-convenio (NULL = quitar)."""
    pct: Optional[float] = Field(
        None, description="Porcentaje de convenio 0..100 (NULL o 0 = sin descuento)")


@router.put("/{usuario_id}/descuento-convenio")
def actualizar_descuento_convenio(
    usuario_id: int,
    datos: DescuentoConvenioUpdate,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Guarda o quita el porcentaje INFORMATIVO del alumno (solo admin del box).

    El porcentaje se guarda EXACTO con 4 decimales en `usuarios.descuento_convenio_pct`
    (p. ej. 16,6667) y se muestra redondeado en la respuesta. `null` o 0 lo quita.

    Es SOLO INFORMATIVO (2026-12): se muestra en las pantallas del admin, vale
    mientras dure el plan EN CURSO del alumno (hasta su `fecha_expiracion`, se
    resuelve al leer en `descuento_convenio.convenio_vigente`) y NO cambia el
    precio de ninguna compra.
    """
    tenant_id = current_user["tenant_id"]
    usuario = db.query(Usuario).filter(
        Usuario.id == usuario_id,
        Usuario.tenant_id == tenant_id,
    ).first()
    if usuario is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Usuario con ID {usuario_id} no encontrado",
        )
    if usuario.rol != RolUsuario.alumno:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El descuento por convenio solo aplica a alumnos.",
        )

    antes = (float(usuario.descuento_convenio_pct)
             if usuario.descuento_convenio_pct is not None else None)
    nuevo = None
    if datos.pct is not None:
        try:
            normalizado = descuento_convenio.normalizar_porcentaje(datos.pct)
        except descuento_convenio.DescuentoConvenioInvalido as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(error),
            )
        if normalizado > 0:
            nuevo = normalizado
    usuario.descuento_convenio_pct = nuevo
    db.commit()
    db.refresh(usuario)

    registrar_auditoria(
        db,
        tenant_id=tenant_id,
        usuario_id=current_user["usuario_id"],
        accion="UPDATE",
        entidad="usuario",
        entidad_id=usuario.id,
        detalle={
            "accion": "descuento_convenio",
            "antes": antes,
            "despues": float(nuevo) if nuevo is not None else None,
        },
    )
    return {
        "usuario_id": usuario.id,
        "descuento_convenio_pct": (
            float(usuario.descuento_convenio_pct)
            if usuario.descuento_convenio_pct is not None else None),
        "descuento_pct_mostrado": (
            descuento_convenio.porcentaje_mostrado(usuario.descuento_convenio_pct)
            if usuario.descuento_convenio_pct is not None else None),
    }


# ── Extras del buscador móvil: plan/vigencia del alumno + última asistencia ────
def _resumen_membresia(suscripcion, plan) -> Optional[dict]:
    """Resumen de la membresía vigente (None si el alumno no tiene plan activo).

    Mismas definiciones que el resto del panel: `vigente_el_dia` (el día de vencimiento
    vale completo, hora de Chile) y `dias_para_vencer` (0 = vence hoy, nunca negativo).
    `creditos_disponibles` se devuelve TAL CUAL (NULL incluido): "sin cupo cargado" no
    es "0 créditos" y el front lo pinta con la regla compartida.
    """
    if suscripcion is None:
        return None
    return {
        "plan_nombre": plan.nombre if plan else None,
        "creditos_disponibles": suscripcion.creditos_disponibles,
        "creditos_totales": suscripcion.creditos_totales,
        "es_ilimitado": bool(plan.es_ilimitado) if plan else None,
        "fecha_expiracion": suscripcion.fecha_expiracion,
        "dias_restantes": dias_para_vencer(suscripcion.fecha_expiracion),
    }


def _items_con_membresia(db: Session, tenant_id: int, usuarios: list) -> List[dict]:
    """Filas del listado + membresía vigente + última asistencia.

    TRES consultas para toda la página (suscripciones, planes y asistencia de los ids
    pedidos), no una por alumno: la ficha rápida del buscador no puede convertir el
    listado en un N+1.

    `ultima_asistencia` sale de la asistencia REAL
    (`services/asistencia_real.ultima_asistencia_por_alumno`: `reservas.asistio` sobre la fecha de
    la clase), la MISMA definición que usan el coach, el churn y las campañas de correo: un alumno
    que nunca asistió queda en `None`, no en una fecha inventada. Antes leía la tabla histórica
    `asistencias`, que nadie puebla: para el buscador TODOS eran "nunca asistió".
    """
    ids = [u.id for u in usuarios]
    vigentes, planes, ultimas = {}, {}, {}
    if ids:
        suscripciones = db.query(Suscripcion).filter(
            Suscripcion.tenant_id == tenant_id,
            Suscripcion.usuario_id.in_(ids),
            Suscripcion.estado == "activo",
        ).order_by(Suscripcion.fecha_expiracion.desc()).all()
        # Ya vienen ordenadas por vencimiento desc: la primera VIGENTE de cada alumno es
        # la que se muestra (vigencia por día chileno, `vigente_el_dia`).
        for s in suscripciones:
            if s.usuario_id in vigentes or not vigente_el_dia(s.fecha_expiracion):
                continue
            vigentes[s.usuario_id] = s

        plan_ids = {s.plan_id for s in vigentes.values()}
        if plan_ids:
            planes = {
                p.id: p for p in db.query(Plan).filter(Plan.id.in_(plan_ids)).all()
            }

        # Asistencia REAL de la página: UNA consulta agregada (`reservas.asistio` sobre la fecha
        # de la clase) para todos los ids, sin N+1. Ver `services/asistencia_real.py`.
        ultimas = ultima_asistencia_por_alumno(db, tenant_id, ids)

    return [
        {
            "id": u.id,
            "nombre": u.nombre,
            "correo": u.correo,
            "telefono": u.telefono,
            "rol": u.rol,
            "activo": u.activo,
            "estado": u.estado,
            # Baja diferida: se muestra en la ficha rápida del buscador móvil.
            "baja_programada_en": u.baja_programada_en,
            "fechaRegistro": u.created_at,
            "membresia": _resumen_membresia(
                vigentes.get(u.id),
                planes.get(vigentes[u.id].plan_id) if u.id in vigentes else None,
            ),
            "ultima_asistencia": ultimas.get(u.id),
        }
        for u in usuarios
    ]


@router.get("/", response_model=List[UsuarioListItem])
def listar_usuarios(
    response: Response,
    tenant_id: Optional[int] = None,
    # `skip` negativo: Postgres rechaza el OFFSET negativo ("OFFSET must not be
    # negative") y el endpoint devolvia 500. Con ge=0 es 422 (error del cliente).
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    activo: Optional[bool] = Query(None),
    rol: str = None,
    buscar: Optional[str] = Query(
        None, description="Filtra por nombre o correo (server-side, sin mayúsculas "
                          "ni tildes)"),
    estado: Optional[str] = Query(
        None, description="Filtra por estado: activo | pendiente_activacion | "
                          "rechazado | baja"),
    # Alta del MES EN CURSO (Chile). Lo usa la tarjeta "Nuevos del mes" del
    # Dashboard: antes abría `/admin/alumnos-prueba`, que es otra lista (pruebas
    # vigentes), y el número del KPI no coincidía con las filas.
    # `mes_sin_migracion` excluye además los traspasos del sistema viejo para
    # que la lista coincida con la tarjeta "Nuevos del mes" y su desglose.
    alta: Optional[Literal["mes", "mes_sin_migracion"]] = Query(
        None, description="Filtra por fecha de alta: 'mes' = creados este mes "
                          "(America/Santiago); 'mes_sin_migracion' = además sin "
                          "traspasos de migración"),
    con_membresia: bool = Query(
        False, description="Agrega `membresia` (plan, cupo, vencimiento) y "
                           "`ultima_asistencia` a cada fila. Default false: los "
                           "listados existentes no cambian ni pagan consultas extra."),
    excluir_prueba: bool = Query(
        False, description="Si true, oculta las cuentas `es_prueba` del padrón."),
    plan: Optional[Literal["con", "sin", "vencido", "beneficio", "en_cola", "en_prueba"]] = Query(
        None, description="Filtra por estado del plan: 'con' = suscripción activa "
                          "y vigente (`vigente_hoy`); 'vencido' = tuvo plan real "
                          "con expiración pasada y no tiene vigente ni futuro; "
                          "'sin' = no tiene plan vigente (incluye vencidos); "
                          "'beneficio' = convenio activo o beneficio de fidelización "
                          "sin usar; 'en_cola' = tiene una solicitud en cola; "
                          "'en_prueba' = suscripción activa del plan \"Prueba\" "
                          "no vencida."),
    con_beneficios: bool = Query(
        False, description="Agrega a cada fila las banderas de beneficios vigentes "
                           "(tiene_convenio, descuento_pct_mostrado, tiene_beneficio) "
                           "y plan en cola (`en_cola`). Default false: los listados "
                           "existentes no cambian ni pagan consultas extra."),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Lista usuarios del tenant (derivado del token) con paginación REAL. Solo admin.

    Paginación: `skip` (offset) + `limit`. El total de filas que matchean el filtro,
    SIN paginar, va en el header `X-Total-Count` -> el frontend puede mostrar
    "Página X de Y" sin una segunda llamada y sin cambiar el contrato (la respuesta
    sigue siendo la lista de usuarios).

    Contrato estable (compatibilidad con los consumidores existentes: Coaches.jsx,
    ModalClase.jsx, `paso1.py`): la respuesta es SIEMPRE la lista; `limit` default
    100 y tope 1000; `X-Total-Count` lleva el total del padron SIN paginar.
    `skip` mas alla del ultimo resultado NO es un error: 200 + lista vacia + total.

    `buscar` es server-side a propósito: con paginación real, filtrar en el cliente
    sólo alcanzaría a la página actual.
    """
    # 🔒 SEGURIDAD: tenant_id del token; el query param se ignora.
    tenant_id = current_user["tenant_id"]
    query = db.query(Usuario).filter(Usuario.tenant_id == tenant_id)

    if estado:
        query = query.filter(Usuario.estado == estado)
    else:
        # PADRÓN SIN BAJAS POR DEFECTO: quien fue dado de baja desaparece de la
        # lista (antes seguía apareciendo con el badge "baja" hasta que el admin
        # filtraba a mano). Se pide explícitamente con `?estado=baja`.
        query = query.filter(Usuario.estado != "baja")
        if activo is not None:
            # `activo` (contrato viejo) se traduce a `estado`, que es la fuente de
            # verdad. Se combina con la exclusión de arriba (baja nunca aparece).
            query = query.filter(
                Usuario.estado == "activo" if activo else Usuario.estado != "activo")

    if rol is not None:
        query = query.filter(Usuario.rol == rol)

    hoy = hoy_santiago()
    query = _aplicar_alta_mes(query, alta, hoy)

    if excluir_prueba:
        query = query.filter(Usuario.es_prueba.is_(False))

    # Filtro rápido del padrón (Todos / Con plan / Vencidos / Sin plan / Con
    # beneficio / En cola). Sin el parámetro no se agrega nada: contrato y
    # X-Total-Count idénticos a hoy.
    if plan in ("con", "sin"):
        existe_plan = _suscripcion_vigente_existe(tenant_id, hoy=hoy)
        query = query.filter(existe_plan if plan == "con" else ~existe_plan)
    elif plan == "vencido":
        query = query.filter(_suscripcion_vencida_existe(tenant_id, hoy))
    elif plan == "beneficio":
        query = query.filter(_con_beneficio_existe(
            tenant_id, ahora=ahora_santiago(), hoy=hoy))
    elif plan == "en_cola":
        query = query.filter(_plan_en_cola_existe(tenant_id))
    elif plan == "en_prueba":
        # "En prueba" es un concepto del padrón de alumnos: se acota a rol
        # alumno igual que los conteos, sin tocar los otros filtros.
        query = query.filter(Usuario.rol == "alumno")
        query = query.filter(_suscripcion_prueba_vigente_existe(tenant_id, hoy))

    if buscar and buscar.strip():
        # Sin mayúsculas NI tildes: el patrón y la columna se normalizan igual (kpis.py).
        patron = f"%{normalizar(buscar.strip())}%"
        query = query.filter(or_(
            columna_normalizada(Usuario.nombre).like(patron),
            columna_normalizada(Usuario.correo).like(patron),
        ))

    total = query.count()
    if plan == "vencido":
        # Vencidos: por fecha_expiracion de su última suscripción, más reciente
        # primero. `Usuario.id` como desempate mantiene estable la paginación.
        usuarios = (
            query.order_by(desc(_ultima_expiracion_suscripcion(tenant_id)),
                           Usuario.id)
            .offset(skip).limit(limit).all()
        )
    else:
        # order_by(id): sin un orden estable, la paginación puede repetir/saltear filas.
        usuarios = query.order_by(Usuario.id).offset(skip).limit(limit).all()
    response.headers["X-Total-Count"] = str(total)

    # Buscador móvil (<768px): la ficha rápida necesita plan, vencimiento, créditos y
    # última visita. Se pide explícitamente para no cambiar (ni encarecer) el listado
    # que ya consumen Alumnos, Coaches y el selector de clases.
    if con_membresia:
        return _items_con_membresia(db, tenant_id, usuarios)

    # Banderas de beneficios/cola para el padrón (`?con_beneficios=true`): la
    # página se enriquece en lote (2 consultas, sin N+1). Se exige `is True`
    # porque una llamada directa (tests) sin el parámetro recibe el objeto
    # `Query(False)`, que es truthy.
    if con_beneficios is True:
        return _items_con_beneficios(db, tenant_id, usuarios)

    return usuarios


@router.put("/{usuario_id}", response_model=UsuarioResponse)
def actualizar_usuario(
    usuario_id: int,
    usuario_data: UsuarioUpdate,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Actualiza los datos de un usuario existente. Solo admin (tenant del token)."""
    # 🔒 SEGURIDAD: tenant del token (antes no filtraba por tenant).
    tenant_id = current_user["tenant_id"]
    usuario = db.query(Usuario).filter(
        Usuario.id == usuario_id,
        Usuario.tenant_id == tenant_id,
    ).first()

    if not usuario:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Usuario con ID {usuario_id} no encontrado"
        )

    rol_anterior = usuario.rol.value if hasattr(usuario.rol, "value") else str(usuario.rol)
    # B6: el estado ANTES del cambio (para saber si hay que liberar al coach).
    estado_anterior = usuario.estado

    update_data = usuario_data.model_dump(exclude_unset=True)

    # ── Sincronizar activo <-> estado (FUENTE DE VERDAD: estado) ──
    # La BD tiene un CHECK (migración 034) que exige activo == (estado == 'activo'):
    # si el cliente manda uno solo de los dos, se deriva el otro.
    if "estado" in update_data:
        update_data["activo"] = (update_data["estado"] == "activo")
    elif "activo" in update_data:
        update_data["estado"] = "activo" if update_data["activo"] else "baja"

    # ── Baja DIFERIDA (migración 097) ──────────────────────────────────────────
    # Si el admin REACTIVA (el estado resultante no es `baja`), la baja programada ya
    # no corresponde: se limpia. Es lo ÚNICO que este PUT toca de la baja diferida;
    # la baja por esta puerta sigue siendo inmediata (otra fase).
    if "estado" in update_data and update_data["estado"] != "baja":
        update_data["baja_programada_en"] = None

    # Si se proporciona nueva contraseña, hashearla
    if "password" in update_data:
        update_data["password_hash"] = hash_password(
            update_data.pop("password"))

    # Si se actualiza el correo, verificar que no exista en el tenant
    if "correo" in update_data and update_data["correo"] != usuario.correo:
        existing_email = db.query(Usuario).filter(
            Usuario.tenant_id == usuario.tenant_id,
            Usuario.correo == update_data["correo"],
            Usuario.id != usuario_id
        ).first()

        if existing_email:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Ya existe otro usuario con el correo {update_data['correo']} en este box"
            )

    for field, value in update_data.items():
        setattr(usuario, field, value)

    # ── B6: si el coach queda inactivo o deja de ser coach se le sueltan sus
    #    horarios (se cierra la vigencia) y sus clases FUTURAS: nadie queda a cargo
    #    de una clase que ya no dicta. Misma transacción que el cambio de usuario.
    rol_nuevo_tmp = usuario.rol.value if hasattr(usuario.rol, "value") else str(usuario.rol)
    liberado = None
    if hay_que_liberar_coach(
        era_coach=(rol_anterior == "coach"),
        es_coach=(rol_nuevo_tmp == "coach"),
        estado_antes=estado_anterior,
        estado_despues=usuario.estado,
    ):
        liberado = liberar_coach(db, tenant_id, usuario.id, hoy_santiago())

    db.commit()
    db.refresh(usuario)

    # D3: peso y género son los insumos del nivel; si cambiaron, se recalcula lo persistido
    # (mismo cálculo que los RMs, no una regla nueva). Se audita justo después.
    if {"peso_kg", "genero"} & set(update_data):
        recalcular_nivel(db, usuario.id, tenant_id)

    # ── Auditoría interna: cambio de datos/rol de usuario ──
    rol_nuevo = usuario.rol.value if hasattr(usuario.rol, "value") else str(usuario.rol)
    registrar_auditoria(
        db,
        tenant_id=current_user["tenant_id"],
        usuario_id=current_user["usuario_id"],
        accion="UPDATE",
        entidad="usuario",
        entidad_id=usuario.id,
        detalle={
            "campos": sorted(update_data.keys()),
            "rol_anterior": rol_anterior,
            "rol_nuevo": rol_nuevo,
            "hubo_cambio_rol": rol_anterior != rol_nuevo,
            # B6: qué se le soltó al coach (None = no era coach / sigue activo).
            "coach_liberado": liberado,
        },
    )

    return usuario


# ─── Baja de un usuario: el cobro automático se cancela ANTES ────────────────
# Una baja NO puede dejar un débito automático vivo: el alumno deja de venir, pero
# Mercado Pago le seguiría cobrando todos los meses y nadie lo vería en el panel. Por
# eso el `preapproval` se cancela ANTES de tocar la base: si MP no confirma, la baja
# NO se aplica (mejor reintentar que dejar un cobro huérfano).
# Estados con cobro automático VIVO: `activo` (cobra el mes siguiente), `vencido`
# (MP todavía puede renovar/reintentar) y `pendiente` (el `preapproval` YA existe en
# Mercado Pago: es un débito autorizado que todavía no cobró, y si el alumno se va hay
# que darlo de baja igual — si no, el primer cobro le llega después de la baja).
# `rechazado`/`inactiva` no cobran y no hace falta llamar a MP.
ESTADOS_CON_COBRO_AUTOMATICO = ("activo", "vencido", "pendiente")


def _preapprovals_a_cancelar(db: Session, tenant_id: int,
                             usuario_id: int) -> List[str]:
    """`mp_preapproval_id` distintos de las suscripciones con cobro vivo del alumno.

    Se cancelan TODOS los distintos (en el caso normal es uno solo): si el alumno tuvo
    dos altas automáticas —una `vencido` y una nueva `activo`— dejar una viva sería
    seguirle cobrando. El orden es por vencimiento desc (la más nueva primero).
    """
    filas = (
        db.query(Suscripcion.mp_preapproval_id)
        .filter(
            Suscripcion.tenant_id == tenant_id,
            Suscripcion.usuario_id == usuario_id,
            Suscripcion.mp_preapproval_id.isnot(None),
            Suscripcion.estado.in_(ESTADOS_CON_COBRO_AUTOMATICO),
        )
        .order_by(Suscripcion.fecha_expiracion.desc(), Suscripcion.id.desc())
        .all()
    )
    ids: List[str] = []
    for (preapproval_id,) in filas:
        limpio = (preapproval_id or "").strip()
        if limpio and limpio not in ids:
            ids.append(limpio)
    return ids


def _fin_de_acceso_vigente(db: Session, tenant_id: int,
                           usuario_id: int) -> Optional[datetime]:
    """Último día PAGADO: `fecha_expiracion` MÁS LEJANA de las suscripciones que dan
    acceso HOY (el MISMO predicado que `POST /reservas`: `da_acceso_hoy`) y que NO
    son del plan de PRUEBA.

    La baja diferida existe para respetar un periodo PAGADO; la clase de prueba da
    acceso hoy pero es gratis, así que no programa la baja (un alumno que sólo
    tiene la prueba se da de baja en el acto, igual que quien no tiene plan).
    El plan de prueba se reconoce por NOMBRE con la regla única del Dashboard
    (`metricas_service.FRAGMENTOS_PLAN_PRUEBA`: prueba / test / trial).

    `None` = el alumno hoy no tiene plan pagado que dé acceso (→ baja inmediata).
    """
    return (
        db.query(func.max(Suscripcion.fecha_expiracion))
        .join(Plan, Plan.id == Suscripcion.plan_id)
        .filter(
            Suscripcion.tenant_id == tenant_id,
            Suscripcion.usuario_id == usuario_id,
            da_acceso_hoy(Suscripcion.estado, Suscripcion.fecha_expiracion),
            Plan.tenant_id == tenant_id,
            *[func.lower(Plan.nombre).notlike(f"%{fragmento}%")
              for fragmento in FRAGMENTOS_PLAN_PRUEBA],
        )
        .scalar()
    )


@router.delete("/{usuario_id}", status_code=status.HTTP_204_NO_CONTENT)
def eliminar_usuario(
    usuario_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Da de baja un usuario (soft delete). Solo admin (tenant del token).

    ORDEN (la plata primero):
      1. si el alumno tiene un cobro automático vivo en Mercado Pago se CANCELA en MP;
         si MP no confirma (red/4xx/5xx) se responde **502** —o **503** si la pasarela
         está apagada— y la base queda **SIN CAMBIOS**: el alumno NO se da de baja;
      2. **ALUMNO con un plan PAGADO que DA ACCESO hoy** ⇒ baja DIFERIDA: se guarda
         `baja_programada_en = fecha_expiracion` (su último día pagado) y NO se toca
         `estado` ni `activo` — sigue entrando y reservando hasta ese día. El job
         diario (`maintenance/ejecutar_bajas_programadas.py`) lo pasa a baja cuando el
         día ya pasó. La clase de PRUEBA (plan de prueba, gratis) no cuenta como
         periodo pagado: ver `_fin_de_acceso_vigente`;
      3. **sin plan pagado vigente (sólo prueba, o none) o staff/coach** ⇒ baja
         inmediata, exactamente como hoy: `estado='baja'` + `activo=False` (sin
         borrar filas);
      4. la auditoría sigue con `registrar_auditoria` (savepoint): nunca rompe la baja.

    El estado de la SUSCRIPCIÓN no se toca a mano: el webhook de MP (`cancelled`) es el
    que guarda la traza (`mp_estado`), y una cancelación/pausa NO corta el acceso antes
    de `fecha_expiracion`.
    """
    # 🔒 SEGURIDAD: tenant del token (antes no filtraba por tenant).
    tenant_id = current_user["tenant_id"]
    usuario = db.query(Usuario).filter(
        Usuario.id == usuario_id,
        Usuario.tenant_id == tenant_id,
    ).first()

    if not usuario:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Usuario con ID {usuario_id} no encontrado"
        )

    # La baja NO se aplica sobre el propio admin ni sobre OTRO administrador:
    # la lista de Alumnos incluye a los admins y esta pantalla no es la vía para
    # retirar el acceso de un administrador (ni de uno mismo).
    if usuario.id == current_user["usuario_id"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No puedes darte de baja a ti mismo.",
        )
    rol_del_usuario = (usuario.rol.value if hasattr(usuario.rol, "value")
                       else str(usuario.rol))
    if rol_del_usuario == RolUsuario.administrador.value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Un administrador no se da de baja desde esta pantalla.",
        )

    # Una baja NO se repite: ni otra llamada a MP ni otra auditoría.
    if _esta_dado_de_baja(usuario) or usuario.baja_programada_en is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=("Ese alumno ya está dado de baja o tiene una baja programada."),
        )

    # ── 1. COBRO AUTOMÁTICO: se cancela en MP ANTES de tocar la base ──
    # Si MP no confirma, la baja NO se aplica: la base queda como estaba.
    preapprovals = _preapprovals_a_cancelar(db, tenant_id, usuario.id)
    for preapproval_id in preapprovals:
        try:
            mp.cancelar_preapproval(preapproval_id)
        except mp.PagoOnlineNoDisponible:
            logging.getLogger("uvicorn.usuarios").warning(
                "Baja cancelada: Mercado Pago no está disponible para cancelar el "
                "cobro automático del usuario %s", usuario.id)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=("Mercado Pago no está disponible ahora: el cobro automático "
                        "NO se canceló y el alumno NO se dio de baja. Reintenta en "
                        "unos minutos."),
            )
        except mp.ErrorMercadoPago as error:
            logging.getLogger("uvicorn.usuarios").warning(
                "Baja cancelada: MP no confirmó la cancelación del cobro automático "
                "del usuario %s: %s", usuario.id, error)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=("Mercado Pago no confirmó la cancelación del cobro "
                        "automático: el alumno NO se dio de baja. Reintenta en unos "
                        "minutos."),
            )

    # ── 2. ¿BAJA DIFERIDA? Sólo ALUMNOS con un plan que DA ACCESO hoy ──
    # Conserva el periodo pagado: NO se toca `estado` ni `activo` (sigue entrando y
    # reservando hasta `fecha_expiracion`) y la baja real la hace el job diario
    # (`maintenance/ejecutar_bajas_programadas.py`) cuando ese día ya pasó.
    # Coach/staff NO se programan: bajan en el acto (ver el paso 3), para que
    # `liberar_coach` los saque de horarios y clases de inmediato.
    rol_liberado = usuario.rol.value if hasattr(usuario.rol, "value") else str(usuario.rol)
    if rol_liberado == "alumno":
        fin_pagado = _fin_de_acceso_vigente(db, tenant_id, usuario.id)
        if fin_pagado is not None:
            usuario.baja_programada_en = fin_pagado
            db.commit()
            # Auditoría best-effort (savepoint): no rompe la programación.
            registrar_auditoria(
                db,
                tenant_id=current_user["tenant_id"],
                usuario_id=current_user["usuario_id"],
                accion="UPDATE",
                entidad="usuario",
                entidad_id=usuario.id,
                detalle={
                    "rol": rol_liberado,
                    "baja_programada_en": fin_pagado.isoformat(),
                    "preapprovals_cancelados": preapprovals,
                },
            )
            return None

    # ── 3. Baja lógica inmediata: sin plan vigente, o staff/coach ──
    # Soft delete: se sincronizan AMBOS campos. `estado` es la fuente de verdad y el
    # CHECK de la migración 034 exige activo == (estado == 'activo').
    usuario.estado = "baja"
    usuario.activo = False

    # ── B6: dar de baja a un coach lo saca de sus horarios (vigencia) y de sus
    #    clases FUTURAS. Las clases pasadas se conservan como historia.
    liberado = None
    if rol_liberado == "coach":
        liberado = liberar_coach(db, tenant_id, usuario.id, hoy_santiago())

    db.commit()

    # ── Auditoría interna: baja (soft delete) de usuario ──
    # `registrar_auditoria` es best-effort (savepoint): si falla, la baja ya está
    # commiteada y la respuesta no se cae. La traza de la suscripción (`mp_estado`) la
    # escribe el webhook, no este endpoint.
    registrar_auditoria(
        db,
        tenant_id=current_user["tenant_id"],
        usuario_id=current_user["usuario_id"],
        accion="DELETE",
        entidad="usuario",
        entidad_id=usuario.id,
        detalle={
            "rol": str(usuario.rol),
            "coach_liberado": liberado,
            # Qué se canceló en MP ANTES de la baja (lista de preapprovals).
            "preapprovals_cancelados": preapprovals,
        },
    )

    return None


# ─── Borrado DEFINITIVO de un coach dado de baja ─────────────────────────────
# Lo llama la cruz de la sección "Dados de baja" del panel (Admin > Coaches).
# NO reemplaza a `DELETE /usuarios/{id}`: ese sigue siendo BAJA LÓGICA. Acá el
# borrado es físico, así que es un endpoint aparte, explícito en la ruta
# (`/permanente`) y con sus propias guardas.
#
# ── FKs que apuntan a `usuarios` y NO se limpian solas ──────────────────────
# Verificado en la BD real (`pg_constraint.confdeltype = 'a'` = NO ACTION): si el
# coach tiene filas en cualquiera de estas, el DELETE reventaría con
# IntegrityError. Por eso se responde 409 ANTES de tocar nada.
#   * notificaciones.alumno_id            (NOT NULL, NO ACTION)
#   * notificaciones_enviadas.alumno_id   (NO ACTION)
#   * solicitudes_planes.alumno_id        (NOT NULL, NO ACTION)
#   * solicitudes_planes.aprobado_por     (NO ACTION)
#   * suscripciones.aprobado_por          (NO ACTION) ← no estaba en el pedido
#   * horarios_base.coach_id              (NO ACTION) ← tabla LEGADO sin modelo
# El resto se limpia solo: `coach_disciplinas.coach_id` y `horarios_coach.coach_id`
# son ON DELETE CASCADE (se borran acá de forma explícita, mismo efecto y misma
# transacción) y `clases.coach_id` / `wods.coach_id` /
# `reservas.asistencia_marcada_por` son SET NULL.
BLOQUEO_BORRADO = "Tiene historial de notificaciones o solicitudes; no se puede borrar"


def _referencias_que_bloquean(db: Session, usuario_id: int) -> List[str]:
    """Tablas con filas del usuario que impiden el borrado físico ([] = se puede).

    Cada consulta es un `SELECT 1 ... LIMIT 1`: no se traen filas, sólo se sabe si
    existe al menos una. `horarios_base` es una tabla LEGADO (sin modelo
    SQLAlchemy): se consulta con SQL y, si en el entorno no existe, se ignora
    dentro de un SAVEPOINT para no abortar la transacción del request.
    """
    from app.models.notificacion import Notificacion
    from app.models.notificacion_enviada import NotificacionEnviada
    from app.models.solicitud_plan import SolicitudPlan

    bloqueos: List[str] = []
    if db.query(Notificacion.id).filter(
            Notificacion.alumno_id == usuario_id).first():
        bloqueos.append("notificaciones")
    if db.query(NotificacionEnviada.id).filter(
            NotificacionEnviada.alumno_id == usuario_id).first():
        bloqueos.append("notificaciones_enviadas")
    if db.query(SolicitudPlan.id).filter(or_(
            SolicitudPlan.alumno_id == usuario_id,
            SolicitudPlan.aprobado_por == usuario_id)).first():
        bloqueos.append("solicitudes_planes")
    if db.query(Suscripcion.id).filter(
            Suscripcion.aprobado_por == usuario_id).first():
        bloqueos.append("suscripciones")

    try:
        with db.begin_nested():
            hay_legado = db.execute(
                text("SELECT 1 FROM horarios_base WHERE coach_id = :c LIMIT 1"),
                {"c": usuario_id},
            ).first()
    except Exception:  # noqa: BLE001 — la tabla legado puede no existir
        hay_legado = None
    if hay_legado:
        bloqueos.append("horarios_base")

    return bloqueos


@router.delete("/{usuario_id}/permanente", status_code=status.HTTP_204_NO_CONTENT)
def eliminar_usuario_permanente(
    usuario_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Borra DEFINITIVAMENTE (hard delete) un coach que ya está dado de baja.

    Guardas (todas antes de tocar la base):
      * admin del MISMO box (`tenant_id` del token, nunca del cliente);
      * la fila tiene que ser un COACH (si no, 404: un alumno o un admin no se
        borran por acá);
      * tiene que estar DADO DE BAJA (`estado = 'baja'` o `activo = false`); si
        está ACTIVO se responde 409 "Primero dale de baja" (así nadie borra un
        coach en uso por accidente: la baja lógica además lo saca de horarios y
        de sus clases futuras);
      * no puede tener historial en las tablas con FK NO ACTION
        (`_referencias_que_bloquean`), donde el DELETE fallaría: 409 con el motivo.

    Todo el borrado va en UNA transacción (coach + coach_disciplinas +
    horarios_coach) con rollback ante cualquier error. La auditoría se escribe al
    final y es best-effort: si fallara, el borrado ya está commiteado y NO se
    revierte (una fila de auditoría no puede resucitar al coach).
    """
    tenant_id = current_user["tenant_id"]

    coach = db.query(Usuario).filter(
        Usuario.id == usuario_id,
        Usuario.tenant_id == tenant_id,
        Usuario.rol == RolUsuario.coach,
    ).first()

    if not coach:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Coach con ID {usuario_id} no encontrado en este box",
        )

    if not _esta_dado_de_baja(coach):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=("Primero dale de baja: sólo se puede eliminar "
                    "definitivamente un coach dado de baja."),
        )

    bloqueos = _referencias_que_bloquean(db, coach.id)
    if bloqueos:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"{BLOQUEO_BORRADO}. Referencias: {', '.join(bloqueos)}.",
        )

    log = logging.getLogger("uvicorn.usuarios")
    # Lo mínimo para la auditoría: después del commit la fila ya no existe y no
    # se puede volver a leer.
    datos_coach = {"nombre": coach.nombre, "correo": coach.correo,
                   "rut": coach.rut, "estado": coach.estado,
                   "activo": coach.activo}

    try:
        from app.models.coach_disciplina import CoachDisciplina
        from app.models.horario_coach import HorarioCoach
        # Las dos tablas hijas del coach son ON DELETE CASCADE en la base; se
        # borran explícitas para que el borrado se lea también en el código (y
        # para que funcione igual si alguna FK perdiera el CASCADE).
        db.query(CoachDisciplina).filter(
            CoachDisciplina.coach_id == coach.id
        ).delete(synchronize_session=False)
        db.query(HorarioCoach).filter(
            HorarioCoach.coach_id == coach.id
        ).delete(synchronize_session=False)
        db.delete(coach)
        db.commit()
    except IntegrityError:
        # Carrera con un INSERT nuevo (p. ej. una notificación creada entre la
        # guarda y el DELETE): nunca un 500, se revierte y se explica.
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"{BLOQUEO_BORRADO}.",
        )
    except Exception:
        db.rollback()
        log.exception(
            "No se pudo eliminar definitivamente al coach %s", usuario_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se pudo eliminar el coach. Intenta de nuevo.",
        )

    # ── Auditoría interna: borrado DEFINITIVO de un coach ──
    try:
        registrar_auditoria(
            db,
            tenant_id=tenant_id,
            usuario_id=current_user["usuario_id"],
            accion="DELETE",
            entidad="usuario",
            entidad_id=usuario_id,
            detalle={"permanente": True, "rol": "coach", **datos_coach},
        )
    except Exception:  # noqa: BLE001 — best-effort: el borrado ya está commiteado
        log.exception(
            "El coach %s se borró pero no se pudo registrar la auditoría",
            usuario_id)

    return None

