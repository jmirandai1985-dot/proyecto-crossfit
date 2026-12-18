"""Router de endpoints para el flujo de registro/activación de alumnos."""
from app.core.urls import url_frontend  # B.2
import string
import secrets
import logging
import sentry_sdk
from datetime import datetime, timedelta, date, timezone

from fastapi import APIRouter, Depends, HTTPException, status, Request, Query
from pydantic import (
    BaseModel, EmailStr, Field, AliasChoices, ConfigDict, model_validator,
    field_validator,
)
from sqlalchemy.orm import Session, joinedload
from typing import ClassVar, Literal, Optional

from app.db.database import get_db
from app.core.rate_limit import limiter, LIMIT_REGISTRO
from app.models.usuario import Usuario, RolUsuario
from app.models.plan import Plan
from app.models.suscripcion import Suscripcion
from app.models.clase import Clase
from app.models.reserva import Reserva
from app.models.wod import EstadoWod, Wod
from app.models.wod_bloque import WodBloque
from app.models.wod_resultado import WodResultado
from app.api.v1.usuarios import hash_password
from app.core.dependencies import get_current_user, get_current_admin, es_usuario_prueba
# Criterio ÚNICO de "da acceso hoy" (fechas en días de Chile, sin `inactiva`): el
# mismo predicado que usan `POST /reservas` y el panel. `GET /me/acceso` NO inventa
# otra regla: reusa ésta.
from app.core.estados import ESTADOS_SUSCRIPCION_VIGENTES, da_acceso_hoy
# El RUT chileno vive en `app/utils/rut.py` (módulo 11): lo comparten esta ruta y la
# configuración bancaria del box (`api/v1/configuracion.py`, donde el RUT es del titular
# de la cuenta). Se importa acá y se sigue exponiendo como `alumnos.validar_rut` porque
# hay consumidores que lo importan desde este módulo (`scripts/seed_ml_data*.py`).
from app.utils.rut import validar_rut
from app.utils.santiago import SANTIAGO, ahora_santiago, hoy_santiago
from app.services.auditoria_service import registrar_auditoria
# D3: peso/género son los insumos del nivel persistido (`usuarios.nivel_*`).
from app.services.nivel_service import recalcular_nivel
# Avisos del PANEL (la campana): el alta avisa al admin del box también in-app.
# Ver docs/NOTIFICACIONES_PANEL.md.
from app.services.notificaciones_panel import notificar_admins_del_tenant
# Fase 2 del Sistema de Referidos: el auto-registro del alumno le asigna su código.
# Migración 054: el link `/landing?inv=<token>` liga la invitación de un alumno
# al usuario que se registra (para prellenar el código en la compra).
from app.services.referidos_service import (
    asignar_codigo_referido,
    invitacion_pendiente_por_token,
    marcar_invitacion_registrada,
    motivo_codigo_invalido,
    normalizar_codigo_ingresado,
)
# Modelos del programa de referidos que el alta necesita para APLICAR un código
# (misma fila `pendiente` que crea `POST /referidos/validar-codigo`).
from app.models.referidos import CodigoReferido, EstadoReferido, ReferidoAplicado
# Reglas PURAS de origen de adquisición + límite por IP con código (anti adivinar).
from app.services import origen_adquisicion as origen_adq
from app.services.email_service import (
    enviar_email_solicitud_admin,
    send_solicitud_prueba_clase, send_bienvenida_activacion,
    send_confirmacion_renovacion_plan, formatear_fecha_es
)
# Recuperación (migración BoxMagic): el alta aplica la oferta que se le mandó a ese
# correo cuando el alumno vuelve (liga la oferta a la cuenta y crea el Beneficio real).
from app.services import promociones_recuperacion_service
# Guardia contra el auto-registro de alumnos que ya están en el padrón de BoxMagic
# (candidatos_boxmagic del mismo tenant, estado_boxmagic != 'Completado').
from app.services import guardia_padron

router = APIRouter()

logger = logging.getLogger(__name__)


class ActualizarMiPerfil(BaseModel):
    """Campos editables por el usuario sobre su PROPIO perfil (Ajustes).

    SOLO se aplican los campos AUTOEDITABLES:

        telefono · peso_kg · estatura_cm · genero (una sola vez, si está vacío)

    El resto de la ficha (`nombre`, `correo`, `fecha_nacimiento`) es dato de
    identidad/administración del box y se edita por `PUT /usuarios/{id}`
    (admin-only). Esos campos siguen declarados en el schema por compatibilidad
    con clientes viejos, pero se DESCARTAN antes de validar: el PUT responde
    200, no cambia nada y el intento queda en el log.

    D2 (2026-10-28): `genero` es obligatorio para clasificar el nivel. El alumno
    puede COMPLETARLO una vez si está vacío (solo `M`/`F`, auditado); si ya tiene
    valor, corregirlo sigue siendo del box (coach/admin). Peso y género también
    se piden en el alta (`RegistroAlumnoNuevo`).

    NO permite cambiar rol/activo/estado/password (eso es admin o un flujo
    dedicado).
    `extra='forbid'`: una clave desconocida falla con 422 en vez de ignorarse.
    """
    correo: Optional[EmailStr] = None
    telefono: Optional[str] = Field(None, max_length=20)
    peso_kg: Optional[float] = Field(None, gt=0, le=400)
    estatura_cm: Optional[int] = Field(None, ge=50, le=250)
    genero: Optional[str] = Field(None, max_length=10)
    fecha_nacimiento: Optional[date] = None

    model_config = ConfigDict(extra='forbid')

    # Campos que el alumno SÍ autogestiona (contrato con Ajustes.jsx).
    # D2: `genero` entra SOLO para completarlo cuando está vacío (el endpoint lo verifica
    # contra el valor actual: si ya tiene género, 409 y lo corrige el box).
    CAMPOS_AUTOEDITABLES: ClassVar[tuple] = (
        "telefono", "peso_kg", "estatura_cm", "genero")
    # Campos que sólo modifica el box (`PUT /usuarios/{id}`): si llegan por acá
    # se descartan (200 + log) en vez de aplicarse o dar 422.
    # D2: `genero` YA NO está acá — se autogestiona una vez si está vacío (ver endpoint).
    CAMPOS_SOLO_BOX: ClassVar[tuple] = (
        "nombre", "correo", "fecha_nacimiento")

    @model_validator(mode='before')
    @classmethod
    def _descartar_campos_solo_box(cls, data):
        """N-1 (extendido): ningún campo de `CAMPOS_SOLO_BOX` se edita por acá.

        Se descartan ANTES de validar, así que un cliente viejo que los mande
        (incluso con un `correo` malformado) recibe 200 + los valores viejos en
        la respuesta, y el intento queda registrado en el log.
        """
        if isinstance(data, dict):
            presentes = [c for c in cls.CAMPOS_SOLO_BOX if c in data]
            if presentes:
                logger.info(
                    "PUT /alumnos/me: descartados %s (solo los modifica el box "
                    "vía PUT /usuarios/{id})", ", ".join(sorted(presentes)))
                return {k: v for k, v in data.items()
                        if k not in cls.CAMPOS_SOLO_BOX}
        return data


def _serializar_mi_perfil(usuario):
    return {
        "id": usuario.id,
        # N-7: el `tenant_id` del token también se expone acá para que el front
        # pueda HIDRATAR su identidad desde el servidor (y no desde localStorage)
        # en el bootstrap de la sesión.
        "tenant_id": usuario.tenant_id,
        "nombre": usuario.nombre,
        "correo": usuario.correo,
        "telefono": usuario.telefono,
        "rut": usuario.rut,
        "rol": usuario.rol,
        "estado": usuario.estado,
        "activo": usuario.activo,
        "cambiar_password_al_login": usuario.cambiar_password_al_login,
        "peso_kg": usuario.peso_kg,
        "estatura_cm": usuario.estatura_cm,
        "genero": usuario.genero,
        "fecha_nacimiento": usuario.fecha_nacimiento,
    }



def generar_password_provisional(longitud=8) -> str:
    alfabeto = string.ascii_letters + string.digits
    return "".join(secrets.choice(alfabeto) for _ in range(longitud))


class RegistroAlumnoNuevo(BaseModel):
    """Alta de alumno (landing público y alta del box).

    D2 (2026-10-28): `sexo` y `peso` son OBLIGATORIOS y se validan acá, en el endpoint real,
    no solo en el formulario. Sin peso+género el motor de niveles no puede clasificar fuerza
    (necesita el ratio peso_rm/peso_corporal) y la gimnasia necesita el género para elegir la
    tabla M/F; esa era la causa de los 404 perfiles incompletos de PROD.
    """
    nombre: str
    correo: EmailStr
    sexo: str = Field(..., description="Género: M o F (obligatorio)")
    peso: float = Field(
        ..., gt=0, le=400, validation_alias=AliasChoices("peso", "peso_kg"),
        description="Peso en kg (obligatorio; acepta campo 'peso' o 'peso_kg')")
    estatura: Optional[float] = Field(
        None, validation_alias=AliasChoices("estatura", "estatura_cm"),
        description="Estatura en cm (acepta campo 'estatura' o 'estatura_cm')")
    rut: str
    telefono: str = Field(..., min_length=6, max_length=20)
    fecha_nacimiento: date = Field(...)
    # Consentimientos obligatorios del alta (T&C + declaración de salud).
    # Son independientes entre sí; se guarda fecha/versión en el Usuario.
    acepta_tyc: bool
    acepta_salud: bool
    tenant_id: int = 1
    # Token del link `/landing?inv=<token>` (invitación de un alumno). Es
    # OPCIONAL: el auto-registro directo sigue funcionando igual y un token
    # inválido/vencido/ya usado se ignora en silencio (el alta nunca falla por
    # eso, y la respuesta no revela si el token existía).
    token_invitacion: Optional[str] = Field(None, max_length=64)
    # ── Origen de adquisición + código de referido (landing pública) ──
    # Se VALIDAN y NORMALIZAN en el SERVIDOR (nunca se confía en el cliente):
    # origen/campana se filtran por lista blanca/regex; el código se aplica con la
    # MISMA regla de `POST /referidos/validar-codigo`. Un código inválido NO bloquea
    # el alta (mensaje neutro en la respuesta).
    codigo_referido: Optional[str] = Field(None, max_length=20)
    origen: Optional[str] = Field(None, max_length=20)
    campana: Optional[str] = Field(None, max_length=60)

    model_config = {"populate_by_name": True}

    @field_validator("sexo")
    @classmethod
    def _genero_valido(cls, valor):
        """Normaliza a M/F. Acepta minúsculas (clientes viejos) y rechaza vacío/otro."""
        normalizado = str(valor or "").strip().upper()
        if normalizado not in ("M", "F"):
            raise ValueError("Género inválido: usa M o F")
        return normalizado

    @field_validator("fecha_nacimiento")
    @classmethod
    def _fecha_nacimiento_valida(cls, valor: date):
        """Rechaza fechas futuras y edades fuera de rango razonable (10–100 años)."""
        hoy = hoy_santiago()
        if valor > hoy:
            raise ValueError("La fecha de nacimiento no puede ser futura")
        edad = hoy.year - valor.year - (
            (hoy.month, hoy.day) < (valor.month, valor.day))
        if not (10 <= edad <= 100):
            raise ValueError(
                "La fecha de nacimiento debe corresponder a una edad "
                "entre 10 y 100 años")
        return valor


# ─── POST /registro/alumno-nuevo (público con rate limit) ───
@router.post("/registro/alumno-nuevo", status_code=status.HTTP_201_CREATED)
@limiter.limit(LIMIT_REGISTRO)
def registrar_alumno_nuevo(
    request: Request,
    datos: RegistroAlumnoNuevo,
    db: Session = Depends(get_db)
):
    """Registro público (autoservicio): valida correo/RUT únicos, crea el
    usuario ACTIVO con contraseña temporal (cambio forzado en el 1er login) y
    una suscripción de prueba activa (plan "Prueba", 1 crédito, 7 días)."""
    # ── Anti-fuerza-bruta por IP cuando llega un CÓDIGO de referido ──
    # El `@limiter.limit(LIMIT_REGISTRO)` general ya cubre el endpoint; esto lo
    # ENDURECE para los intentos de adivinar códigos (slowapi no ve el body, así
    # que el límite extra se aplica acá, dentro del endpoint).
    if datos.codigo_referido:
        _ip = request.client.host if request.client else "desconocido"
        if not origen_adq.LIMITADOR_REGISTRO_CON_CODIGO.permitir(_ip):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Demasiados intentos con código de referido. Intenta más tarde.",
            )

    if db.query(Usuario).filter(
        Usuario.correo == datos.correo.lower(),
        Usuario.tenant_id == datos.tenant_id
    ).first():
        raise HTTPException(status_code=400, detail="Ya existe un usuario con ese correo")

    # Endurecimiento: rechaza el registro si el correo pertenece a un admin
    # (independiente del tenant), para evitar suplantación de cuentas admin.
    # NOTA: el valor del enum rol_usuario es 'administrador'.
    admin_con_correo = db.query(Usuario).filter(
        Usuario.correo == datos.correo.lower(),
        Usuario.rol == RolUsuario.administrador
    ).first()
    if admin_con_correo:
        raise HTTPException(status_code=400, detail="Correo pertenece a administrador")

    usuario_con_rut = db.query(Usuario).filter(
        Usuario.rut == datos.rut.strip().upper(),
        Usuario.tenant_id == datos.tenant_id
    ).first()
    if usuario_con_rut is not None:
        # ── RUT de una cuenta DADA DE BAJA: no vuelve a tomar la clase de prueba ──
        # El RUT ya la usó cuando estuvo en el box; el regreso se coordina con el
        # equipo (otro flujo), no por el alta pública. Mismo criterio de "baja" que el
        # soft delete (`usuarios._esta_dado_de_baja`): `estado` es la fuente de verdad
        # y `activo` su derivado.
        if ((usuario_con_rut.estado or "") == "baja"
                or usuario_con_rut.activo is False):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=("Ese RUT pertenece a una cuenta que fue dada de baja del box. "
                        "La clase de prueba es sólo para alumnos nuevos: escríbenos "
                        "y coordinamos tu regreso."),
            )
        raise HTTPException(status_code=400, detail="Ya existe un usuario con ese RUT")

    if not validar_rut(datos.rut):
        raise HTTPException(status_code=400, detail="RUT inválido (formato chileno requerido)")

    # ── Consentimientos del alta (obligatorios e independientes) ───────────
    # Se validan ANTES de construir el Usuario: sin aceptación no se escribe nada.
    if not datos.acepta_tyc:
        raise HTTPException(status_code=400, detail="Debes aceptar los Términos y Condiciones.")
    if not datos.acepta_salud:
        raise HTTPException(status_code=400, detail="Debes aceptar la declaración de salud.")

    # ── Guardia contra el PADRÓN de BoxMagic ───────────────────────────────
    # Antes de escribir NADA (plan de prueba, Usuario, suscripción, invitación):
    #   * correo (normalizado, con regla Gmail) en el padrón -> 409 y no se crea nada;
    #   * solo nombre fuerte -> el registro sigue y más abajo se avisa al admin;
    #   * nada -> flujo idéntico al de siempre.
    # Se evalúa SIEMPRE, también si viene con `token_invitacion` (el token no exime).
    guardia = guardia_padron.evaluar_registro(
        db, datos.tenant_id, datos.correo, datos.nombre)
    if guardia.veredicto == guardia_padron.VEREDICTO_BLOQUEAR_CORREO:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=guardia_padron.mensaje_bloqueo(guardia.candidato),
        )

    # ── Invitación de un ALUMNO (migración 054) ─────────────────────────────
    # Se busca ANTES de escribir nada: si el token no existe, es de otro box o
    # ya se usó, la invitación es `None` y el registro sigue exactamente igual.
    invitacion = invitacion_pendiente_por_token(
        db, datos.token_invitacion, datos.tenant_id)

    # ── Origen de adquisición + aplicación del código (reglas del SERVIDOR) ──
    # Prioridad: invitación > código válido > ?origen (instagram/facebook) > directo.
    origen_param = origen_adq.normalizar_origen_param(datos.origen)
    campana_norm = origen_adq.normalizar_campana(datos.campana)
    canal_entrada = origen_adq.resolver_canal_entrada(origen_param)

    codigo_row = None
    if datos.codigo_referido and invitacion is None:
        codigo_norm = normalizar_codigo_ingresado(datos.codigo_referido)
        codigo_row = db.query(CodigoReferido).join(
            Usuario, Usuario.id == CodigoReferido.usuario_id
        ).filter(
            CodigoReferido.codigo == codigo_norm,
            Usuario.tenant_id == datos.tenant_id,
        ).first()
        # MISMA regla que `POST /referidos/validar-codigo` (no se copia): el invitado
        # todavía no existe -> `es_propio` y `ya_referido` son False por construcción.
        motivo = motivo_codigo_invalido(
            existe=codigo_row is not None,
            activo=bool(codigo_row.activo) if codigo_row is not None else False,
            es_propio=False,
            ya_referido=False,
        )
        if motivo is not None:
            codigo_row = None

    aplico_codigo = codigo_row is not None
    origen_final = origen_adq.resolver_origen(
        hay_invitacion=invitacion is not None,
        aplico_codigo=aplico_codigo,
        origen_param=origen_param,
    )

    plan_prueba = db.query(Plan).filter(
        Plan.tenant_id == datos.tenant_id,
        Plan.nombre == "Prueba"
    ).first()
    if not plan_prueba:
        plan_prueba = Plan(
            tenant_id=datos.tenant_id, nombre="Prueba", creditos=1,
            es_ilimitado=False, precio_clp=0, duracion_dias=7, activo=True,
        )
        db.add(plan_prueba)
        db.flush()

    # ── AUTOSERVICIO (Bloque 1) ──────────────────────────────────────────
    # El alumno nuevo nace ACTIVO de inmediato (ya no queda "pendiente_activacion")
    # para que pueda ingresar con la contraseña temporal recibida por correo.
    # cambiar_password_al_login=True lo fuerza a cambiar la temporal en el 1er login.
    password_tmp = generar_password_provisional(10)
    usuario = Usuario(
        tenant_id=datos.tenant_id,
        rut=datos.rut.strip().upper(),
        nombre=datos.nombre.strip(),
        telefono=datos.telefono.strip(),
        correo=datos.correo.lower(),
        password_hash=hash_password(password_tmp),
        rol=RolUsuario.alumno,
        activo=True,
        estado="activo",
        # Origen de adquisición (inmutable): lo resuelve el SERVIDOR abajo.
        origen_adquisicion=origen_final,
        canal_entrada=canal_entrada,
        campana=campana_norm,
        cambiar_password_al_login=True,
        peso_kg=datos.peso,
        estatura_cm=int(datos.estatura) if datos.estatura else None,
        genero=datos.sexo,
        fecha_nacimiento=datos.fecha_nacimiento,
        acepta_tyc_en=datetime.now(timezone.utc),
        acepta_tyc_version="v1",
        acepta_salud_en=datetime.now(timezone.utc),
        acepta_salud_version="v1",
    )
    db.add(usuario)
    db.flush()

    # La invitación de un alumno queda ligada a la cuenta recién creada: es lo
    # que permite que `GET /referidos/mi-invitacion` devuelva el código de quien
    # lo invitó y `SolicitarPlan` lo prellene. Misma transacción del alta: si
    # algo falla después, la invitación sigue `enviada` y el link se puede reusar.
    marcar_invitacion_registrada(invitacion, usuario.id)

    # La suscripción "Prueba" nace ACTIVA (no "pendiente"): el crédito de prueba
    # queda usable de inmediato y el gate de acceso limitado (require_full_access)
    # empieza a aplicar sin intervención del admin.
    # `fecha_inicio` se escribe SIEMPRE y EXPLÍCITA: en la BD real la columna es NULLABLE y SIN
    # default (aunque el modelo la declare NOT NULL —deriva de esquema—), así que omitirla guarda
    # NULL y el Historial del alumno se caía en 500 al leerla (`None.year` en `historial_alumno_
    # service`): el alta del landing rompía el panel del box. Mismo criterio que el alta del admin
    # (`usuarios.py`): inicio = ahora, vence a los 7 días.
    ahora_prueba = datetime.now(timezone.utc)
    suscripcion = Suscripcion(
        tenant_id=datos.tenant_id,
        usuario_id=usuario.id,
        plan_id=plan_prueba.id,
        estado="activo",
        creditos_totales=1,
        creditos_disponibles=1,
        fecha_inicio=ahora_prueba,
        fecha_expiracion=ahora_prueba + timedelta(days=7),
    )
    db.add(suscripcion)

    # ── Sistema de Referidos (Fase 2): código SOLO para alumnos ────────────
    # El alta pública siempre crea `alumno`, pero se confirma el rol igual (la
    # regla de negocio vive en el servicio). Se hace ANTES del commit y dentro
    # de la misma transacción: si la generación falla, `rollback()` revierte
    # usuario + suscripción + código, y no se avisa a nadie de un alta que no
    # existió.
    if usuario.rol == RolUsuario.alumno:
        try:
            asignar_codigo_referido(db, usuario)
        except Exception:
            db.rollback()
            logger.exception(
                "Auto-registro revertido: falló la generación del código "
                "de referido")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=("No se pudo completar el registro: falló la "
                        "generación del código de referido"),
            )

    # ── Aviso al ADMIN por posible alumno del padrón (caso AVISAR_NOMBRE) ──
    # Va en la MISMA transacción del alta (`commit=False`): si el commit falla
    # no queda un aviso de un usuario que no existe. Usa la campana del panel
    # (mismo tipo `alumno_nuevo` que "Nuevo alumno de prueba").
    if (guardia.veredicto == guardia_padron.VEREDICTO_AVISAR_NOMBRE
            and guardia.candidato is not None):
        notificar_admins_del_tenant(
            db, datos.tenant_id, "alumno_nuevo",
            guardia_padron.mensaje_aviso_admin(usuario, guardia.candidato),
            commit=False,
        )

    db.commit()

    # ── Aplicar el código de referido (best-effort, DESPUÉS del commit del alta) ──
    # El registro del alumno YA quedó guardado: si la aplicación falla no se pierde
    # ni queda la transacción a medias. Se crea la MISMA fila `pendiente` que
    # `POST /referidos/validar-codigo`; el descuento se aplica al comprar el plan.
    # El mensaje es NEUTRO e IDÉNTICO para cualquier rechazo (no revela si el código
    # existe ni de qué box es).
    mensaje_codigo = None
    if aplico_codigo and codigo_row is not None:
        try:
            referido = ReferidoAplicado(
                codigo_referido_id=codigo_row.id,
                usuario_invitador_id=codigo_row.usuario_id,
                usuario_invitado_id=usuario.id,
                fecha_ingreso_codigo=datetime.now(timezone.utc),
                estado=EstadoReferido.pendiente,
            )
            db.add(referido)
            db.commit()
            db.refresh(referido)
        except Exception as e:
            db.rollback()
            sentry_sdk.capture_exception(e)
            logger.warning(
                "No se pudo aplicar el código de referido en el alta de %s",
                usuario.correo)
            mensaje_codigo = origen_adq.MENSAJE_CODIGO_NO_APLICADO
    elif datos.codigo_referido and invitacion is None:
        # Llegó un código pero no se aplicó (inválido / de otro box / inactivo).
        mensaje_codigo = origen_adq.MENSAJE_CODIGO_NO_APLICADO

    # ── RECUPERACIÓN (migración BoxMagic): la oferta que se le mandó a este correo
    #    se hace efectiva AHORA que la cuenta existe ──
    # Si el correo del alta coincide con un candidato del padrón que tiene una oferta
    # `enviada` vigente, se liga la fila a la cuenta nueva y se crea el Beneficio REAL
    # (clases gratis o % de descuento): el regalo deja de vivir sólo en el correo y pasa
    # a existir en el sistema (créditos/descuento + trazabilidad F4). Se hace DESPUÉS del
    # commit del alta y el servicio es best-effort: una oferta NUNCA puede tumbar un
    # registro que ya está guardado.
    try:
        promociones_recuperacion_service.aplicar_promocion_al_registrar(db, usuario)
    except Exception as e:
        sentry_sdk.capture_exception(e)
        logger.warning(
            "Fallo al aplicar la promoción de recuperación al registrar %s",
            usuario.correo)

    # ── Campana del ADMIN: el alta también avisa in-app ──
    # El registro avisa por EMAIL más abajo (enviar_email_solicitud_admin), pero el
    # correo no siempre es un canal disponible (con EMAIL_MODO=noop —TEST— no llega
    # nada, y en prod puede fallar el SMTP). El aviso del panel deja el alta visible
    # en la campana del box apenas el alumno se registra. Best-effort: si el aviso
    # falla, el registro NO se cae (el alumno ya está creado).
    notificar_admins_del_tenant(
        db, datos.tenant_id, "alumno_nuevo",
        f"🆕 Nuevo alumno de prueba: {usuario.nombre} ({usuario.correo})")

    try:
        # Notifica al admin que ingresó un alumno de prueba hoy (tarjeta informativa)
        enviar_email_solicitud_admin({
            "nombre": usuario.nombre,
            "correo": usuario.correo,
            "id": usuario.id,
        }, tenant_id=datos.tenant_id)
    except Exception as e:
        sentry_sdk.capture_exception(e)
        logging.getLogger("uvicorn.alumnos").warning(
            "Fallo al notificar al admin (email solicitud)")

    # RG-04: ⚠️ el servicio de correo NO levanta excepción cuando falla: devuelve False
    # (y guarda el detalle en ULTIMO_ERROR_SMTP). Antes el endpoint ignoraba el valor y
    # respondía siempre "revisa tu correo", incluso si el alumno nunca iba a recibir la
    # contraseña temporal. Ahora se usa el valor devuelto (y también se cubre una
    # eventual excepción) y, si falló, se devuelve la contraseña provisional + aviso.
    email_enviado = False
    try:
        # Confirma al LEAD con sus credenciales temporales para agendar la clase de prueba
        email_enviado = bool(send_solicitud_prueba_clase(
            usuario.nombre,
            usuario.correo,
            password_tmp,
            url_frontend("/login"),
            tenant_id=datos.tenant_id,
        ))
    except Exception as e:
        sentry_sdk.capture_exception(e)
        logging.getLogger("uvicorn.alumnos").warning(
            "Excepcion al enviar email de clase de prueba: %s", e)

    if not email_enviado:
        logging.getLogger("uvicorn.alumnos").warning(
            "Email de clase de prueba NO enviado a %s: se devuelve la contrasena provisional",
            usuario.correo)
        return {
            "mensaje": ("Tu registro quedó creado, pero NO pudimos enviarte el correo con "
                        "la contraseña temporal. Usa la contraseña de abajo para ingresar "
                        "y cambiala desde Ajustes."),
            "email_enviado": False,
            "password_provisional": password_tmp,
            "aviso": ("El envío del correo falló; si no puedes ingresar, contacta al box "
                      "para que te ayuden a restablecerla."),
            "mensaje_codigo": mensaje_codigo,
        }

    return {
        "mensaje": "Registro exitoso. Revisa tu correo para obtener tu contraseña temporal.",
        "email_enviado": True,
        "mensaje_codigo": mensaje_codigo,
    }


# ─── GET /pendientes-activacion (admin only) ───
@router.get("/pendientes-activacion")
def alumnos_pendientes(
    tenant_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    # 🔒 SEGURIDAD: tenant_id del token; el query param se ignora.
    tenant_id = current_user["tenant_id"]
    lista = db.query(Usuario).filter(
        Usuario.tenant_id == tenant_id,
        Usuario.rol == RolUsuario.alumno,
        Usuario.estado == "pendiente_activacion"
    ).order_by(Usuario.created_at.desc()).all()

    return [
        {
            "id": u.id,
            "nombre": u.nombre,
            "correo": u.correo,
            "rut": u.rut,
            "genero": u.genero,
            "peso_kg": u.peso_kg,
            "estatura_cm": u.estatura_cm,
            "fecha_registro": u.created_at.isoformat() if u.created_at else None,
        }
        for u in lista
    ]


# ─── GET /pendientes-activacion/count (admin only) ───
@router.get("/pendientes-activacion/count")
def contar_alumnos_pendientes(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    count = db.query(Usuario).filter(
        Usuario.rol == RolUsuario.alumno,
        Usuario.estado == "pendiente_activacion",
        Usuario.tenant_id == current_user["tenant_id"],
    ).count()
    return {"count": count}


# ─── PUT /{alumno_id}/activar (admin only) ───
@router.put("/{alumno_id}/activar")
def activar_alumno(
    alumno_id: int,
    tenant_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    # 🔒 SEGURIDAD: tenant_id del token; el query param se ignora.
    tenant_id = current_user["tenant_id"]
    # Bloqueo de fila: "Activar" es un endpoint de estado. Sin el lock, dos clics
    # (o dos admins en dos dispositivos) leían `pendiente_activacion` a la vez y
    # los dos generaban contraseña + correo; el segundo dejaba al alumno con una
    # clave que ya no era la que se le envió por correo.
    usuario = db.query(Usuario).filter(
        Usuario.id == alumno_id, Usuario.tenant_id == tenant_id
    ).with_for_update().first()
    if not usuario:
        raise HTTPException(status_code=404, detail="Alumno no encontrado")

    # Guarda de estado: este endpoint ACTIVA un registro pendiente, no "revive"
    # cualquier fila. Ya activo / rechazado / inactivo → 409 con el estado real,
    # en vez de otra contraseña provisional, otro email y otra fila de auditoría
    # para alguien que ya entró (o que fue rechazado y no debe volver a entrar).
    if usuario.estado != "pendiente_activacion":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Este alumno ya no está pendiente de activación (estado: "
                f"'{usuario.estado}'). Refresca la cola: otro administrador pudo "
                "haberlo activado o rechazado."
            ),
        )

    password_provisional = generar_password_provisional(8)
    usuario.password_hash = hash_password(password_provisional)
    usuario.activo = True
    usuario.estado = "activo"
    usuario.cambiar_password_al_login = True
    db.flush()

    # Detectar si es RENOVACIÓN: el alumno ya tenía al menos 1 suscripción a un
    # plan PAGO. Se cuentan las ACTIVAS y también las VENCIDAS, porque el caso
    # normal de renovación es que el plan pago anterior ya haya expirado.
    # Se EXCLUYE el plan "Prueba" del conteo: con el flujo de autoservicio un
    # alumno recién registrado ya nace con una suscripción ACTIVA a ese plan
    # (ver registrar_alumno_nuevo), por lo que sin este filtro el conteo daba
    # >0 y su PRIMERA activación se trataba como renovación (email equivocado).
    # `inactiva` (Mercado Pago canceló o pausó el cobro, migración 068) también
    # cuenta: el alumno SÍ tuvo un plan pago.
    es_renovacion = db.query(Suscripcion).join(Plan, Suscripcion.plan_id == Plan.id).filter(
        Suscripcion.usuario_id == alumno_id,
        Suscripcion.tenant_id == tenant_id,
        Suscripcion.estado.in_(("activo", "vencido", "inactiva")),
        Plan.nombre != "Prueba",
    ).count() > 0

    sus = db.query(Suscripcion).filter(
        Suscripcion.usuario_id == alumno_id,
        Suscripcion.tenant_id == tenant_id,
        Suscripcion.estado == "pendiente"
    ).first()
    plan_nombre, cantidad_clases, fecha_vigencia = "Plan", 0, ""
    if sus:
        sus.estado = "activo"
        plan = db.query(Plan).filter(Plan.id == sus.plan_id).first()
        if plan:
            plan_nombre = plan.nombre
            cantidad_clases = plan.creditos if plan.creditos else 0
        if sus.fecha_expiracion:
            fecha_vigencia = formatear_fecha_es(sus.fecha_expiracion)
    db.commit()

    # ── Auditoría interna: activación de alumno (alta/cambio de estado) ──
    registrar_auditoria(
        db,
        tenant_id=current_user["tenant_id"],
        usuario_id=current_user["usuario_id"],
        accion="UPDATE",
        entidad="usuario",
        entidad_id=usuario.id,
        detalle={"alumno_id": usuario.id, "estado": "activo", "es_renovacion": es_renovacion},
    )

    email_enviado = False
    email_error = ""
    try:
        if es_renovacion:
            # RENOVACION -> Email 6: confirmacion de renovacion
            send_confirmacion_renovacion_plan(
                usuario.nombre,
                usuario.correo,
                plan_nombre,
                cantidad_clases,
                fecha_vigencia,
                url_frontend("/alumno/dashboard"),
            )
        else:
            # PRIMERA ACTIVACION -> Email 2: bienvenida con credenciales + resumen
            send_bienvenida_activacion(
                usuario.nombre,
                usuario.correo,
                password_provisional,
                plan_nombre,
                cantidad_clases,
                fecha_vigencia,
                url_frontend("/login"),
                tenant_id=usuario.tenant_id,
            )
        email_enviado = True
    except Exception as e:
        # No se silencia: la UI necesita el dato para mostrarle la contrasena
        # provisional al admin (si el correo no sale, el alumno queda activo sin
        # credenciales y nadie se enteraba).
        email_error = str(e)[:200]
        logging.getLogger("uvicorn.alumnos").warning(
            "Fallo al enviar email de activacion (alumno %s): %s", usuario.id, e)

    return {
        "ok": True,
        "mensaje": "Alumno activado",
        "password_provisional": password_provisional,
        "es_renovacion": es_renovacion,
        "plan_nombre": plan_nombre,
        "email_enviado": email_enviado,
        "email_error": email_error,
    }


# ─── PUT /{alumno_id}/rechazar (admin only) ───
@router.put("/{alumno_id}/rechazar")
def rechazar_alumno(
    alumno_id: int,
    tenant_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    # 🔒 SEGURIDAD: tenant_id del token; el query param se ignora.
    tenant_id = current_user["tenant_id"]
    usuario = db.query(Usuario).filter(
        Usuario.id == alumno_id, Usuario.tenant_id == tenant_id
    ).first()
    if not usuario:
        raise HTTPException(status_code=404, detail="Alumno no encontrado")
    usuario.estado = "rechazado"
    usuario.activo = False
    db.commit()

    # ── Auditoría interna: rechazo de registro de alumno ──
    registrar_auditoria(
        db,
        tenant_id=current_user["tenant_id"],
        usuario_id=current_user["usuario_id"],
        accion="UPDATE",
        entidad="usuario",
        entidad_id=usuario.id,
        detalle={"alumno_id": usuario.id, "estado": "rechazado"},
    )
    return {"ok": True, "mensaje": "Solicitud rechazada"}


# ─── Mis WODs (Performance Hub): resultado REAL vs. lo prescrito ───
# El alumno registra cómo le fue en un WOD al que asistió de verdad. La prescripción
# vive en `wods` y el resultado en `wod_resultados` (un registro por alumno y WOD).
TIPOS_WOD_POR_TIEMPO = frozenset({"FOR TIME", "FORTIME", "RFT", "INTERVALOS"})
TIPOS_WOD_POR_RONDAS = frozenset({"AMRAP", "EMOM"})
# Bloque 3: un bloque de RM se registra con PESO (kg), no con tiempo/rondas.
# Las familias nuevas de la migración 085: Fuerza también se mide en kg.
TIPOS_BLOQUE_RM = frozenset({"RM", "1RM", "PR", "1 PR", "FUERZA"})


class RegistrarResultadoWod(BaseModel):
    """Body de `POST /me/wods/{wod_id}/resultado` (y del endpoint por bloque).

    `modo` es obligatorio ('rx' | 'escalado'). Los campos del resultado dependen
    del `tipo_metcon` del WOD o del bloque: tiempo para FOR TIME/RFT, rondas
    (+ reps sueltas) para AMRAP/EMOM y peso_kg para un bloque tipo RM. La
    validación del tipo vive en el endpoint, no acá, porque necesita el WOD o el
    bloque.
    """
    modo: Literal["rx", "escalado"]
    tiempo_segundos: int | None = Field(None, gt=0)
    rondas: int | None = Field(None, ge=0)
    reps_extra: int | None = Field(None, ge=0)
    # Peso del bloque tipo RM. SIEMPRE en kilos (sin selector de unidad).
    peso_kg: float | None = Field(None, gt=0)
    nota: str | None = Field(None, max_length=500)

    model_config = ConfigDict(extra="forbid")


def _tipo_metcon_normalizado(valor) -> str:
    """'for time', 'FOR_TIME' y ' For  Time ' comparan igual."""
    return " ".join(str(valor or "").strip().upper().replace("_", " ").split())


def _grupo_resultado(tipo_metcon) -> str:
    """'tiempo' | 'rondas' | 'libre' según el tipo, tolerando sufijos reales.

    `wods.tipo_metcon` es texto libre: "AMRAP 12" o "FOR TIME (cap 20)" son
    variantes normales. Se comparan por prefijo para no degradar el formulario a
    "libre" por un sufijo.
    """
    tipo = _tipo_metcon_normalizado(tipo_metcon)
    if tipo in TIPOS_WOD_POR_TIEMPO or tipo.startswith("FOR TIME"):
        return "tiempo"
    if tipo in TIPOS_WOD_POR_RONDAS or tipo.startswith(("AMRAP", "EMOM", "ROUNDS")):
        return "rondas"
    # "RM", "RM Final", "1RM", "PR"…: el resultado del bloque es un peso en kg.
    if tipo in TIPOS_BLOQUE_RM or tipo.startswith(("RM ", "1RM ", "PR ")):
        return "peso"
    return "libre"


def _validar_resultado_wod(tipo_metcon, datos: RegistrarResultadoWod) -> None:
    """Exige el campo que corresponde al tipo de metcon del WOD.

    Sin `tipo_metcon` definido se acepta cualquiera de los dos, pero SIEMPRE hace
    falta uno: un resultado que no dice tiempo ni rondas no sirve para comparar
    contra lo prescrito.
    """
    grupo = _grupo_resultado(tipo_metcon)
    if grupo == "peso":
        if datos.peso_kg is None:
            raise HTTPException(
                status_code=422,
                detail="Este bloque es un RM: registra el peso en kg",
            )
        return
    if grupo == "tiempo" and datos.tiempo_segundos is None:
        raise HTTPException(
            status_code=422,
            detail="Este WOD es por tiempo: registra tu tiempo en mm:ss",
        )
    if grupo == "rondas" and datos.rondas is None:
        raise HTTPException(
            status_code=422,
            detail="Este WOD es por rondas: registra las rondas completadas",
        )
    if (grupo == "libre"
            and datos.tiempo_segundos is None and datos.rondas is None
            and datos.peso_kg is None):
        raise HTTPException(
            status_code=422,
            detail="Registra un tiempo, las rondas o el peso del WOD",
        )


def _bloques_json(wod) -> list[dict]:
    """Bloques del WOD en orden. Vacío = WOD simple (no agrega ruido al front)."""
    return [
        {
            "id": b.id,
            "wod_id": b.wod_id,
            "orden": b.orden,
            "titulo": b.titulo,
            "tipo_metcon": b.tipo_metcon,
            "descripcion": b.descripcion,
        }
        for b in sorted(wod.bloques or [], key=lambda x: (x.orden or 0, x.id or 0))
    ]


def _resultado_wod_json(resultado: WodResultado, wod: Wod) -> dict:
    """Respuesta pública de un resultado (misma forma en POST e historial)."""
    return {
        "id": resultado.id,
        "wod_id": resultado.wod_id,
        # NULL en un WOD simple; el bloque en un "WOD con bloques".
        "bloque_id": resultado.bloque_id,
        "fecha": wod.fecha.isoformat() if wod.fecha else None,
        "titulo": wod.titulo,
        "wod_principal": wod.wod_principal,
        "tipo_metcon": wod.tipo_metcon,
        "modo": resultado.modo,
        "tiempo_segundos": resultado.tiempo_segundos,
        "rondas": resultado.rondas,
        "reps_extra": resultado.reps_extra,
        "peso_kg": (float(resultado.peso_kg)
                    if resultado.peso_kg is not None else None),
        "nota": resultado.nota,
        "reserva_id": resultado.reserva_id,
        # Los bloques viajan DENTRO del WOD (vacío si es simple).
        "bloques": _bloques_json(wod),
        "created_at": (resultado.created_at.isoformat()
                       if resultado.created_at else None),
    }


def _momento_clase(fecha, hora_inicio):
    """Instante de la clase (fecha + hora, zona Chile) o `None` si falta un dato."""
    if fecha is None or hora_inicio is None:
        return None
    return datetime.combine(fecha, hora_inicio, tzinfo=SANTIAGO)


def _wod_publicado(wod) -> bool:
    """True si el WOD está en estado `publicado` (no borrador)."""
    estado = getattr(wod.estado, "value", wod.estado)
    return estado == EstadoWod.publicado.value


@router.get("/me/wods-pendientes")
def mis_wods_pendientes(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """WODs de las últimas 48 HORAS con asistencia real y SIN resultado registrado.

    La ventana se mide desde la FECHA + HORA DE LA CLASE (`clase.fecha` +
    `clase.hora_inicio`, zona Chile), no desde el día del WOD: una clase de ayer a
    las 09:00 y otra de ayer a las 18:00 pueden caer en lados distintos del corte
    de 48 h. La asistencia se apoya en `reservas.asistio=True` (la misma fuente de
    verdad que usa Asistencia). Un WOD puede tener varias clases/reservas: se deja
    una sola tarjeta por WOD.
    """
    # 🔒 SEGURIDAD: alumno y tenant SIEMPRE del token JWT.
    alumno_id = current_user.get("usuario_id")
    tenant_id = current_user.get("tenant_id")
    ahora = ahora_santiago()
    desde = ahora - timedelta(hours=48)

    filas = (
        db.query(
            Wod.id.label("wod_id"),
            Wod.fecha,
            Wod.titulo,
            Wod.wod_principal,
            Wod.tipo_metcon,
            # Datos de la CLASE: la ventana se calcula con fecha + hora exactas.
            Clase.fecha.label("clase_fecha"),
            Clase.hora_inicio.label("clase_hora_inicio"),
        )
        .join(Clase, Clase.wod_id == Wod.id)
        .join(Reserva, Reserva.clase_id == Clase.id)
        .filter(
            Reserva.alumno_id == alumno_id,
            Reserva.tenant_id == tenant_id,
            Reserva.asistio.is_(True),
            Clase.tenant_id == tenant_id,
            Wod.tenant_id == tenant_id,
            # Un borrador NUNCA se muestra como pendiente, aunque una fila vieja
            # de `clases.wod_id` lo esté apuntando: capa de defensa extra.
            Wod.estado == EstadoWod.publicado,
            # Prefiltro por FECHA (usa el índice y deja pasar las clases del día
            # del corte); la hora exacta se filtra abajo con `_momento_clase`.
            Clase.fecha >= desde.date(),
            Clase.fecha <= ahora.date(),
        )
        .order_by(
            Wod.fecha.desc(),
            Wod.id.desc(),
            Clase.fecha.desc(),
            Clase.hora_inicio.desc(),
        )
        .all()
    )

    resultado = []
    vistos = set()
    for fila in filas:
        if fila.wod_id in vistos:
            continue
        momento = _momento_clase(fila.clase_fecha, fila.clase_hora_inicio)
        # Ventana cerrada: la clase tiene que haber empezado entre hace 48 h y
        # ahora. Una clase futura no es "un WOD de los últimos 48 horas".
        if momento is None or not (desde <= momento <= ahora):
            continue
        vistos.add(fila.wod_id)
        resultado.append({
            "wod_id": fila.wod_id,
            "fecha": fila.fecha.isoformat() if fila.fecha else None,
            "titulo": fila.titulo,
            "wod_principal": fila.wod_principal,
            "tipo_metcon": fila.tipo_metcon,
        })

    if not resultado:
        return []

    # Bloque 3: un WOD con bloques sigue pendiente hasta registrar TODOS sus
    # bloques; un WOD simple (sin bloques) conserva la regla de siempre (basta
    # con no tener ningún resultado). Se resuelve en 2 consultas, sin N+1.
    wod_ids = [w["wod_id"] for w in resultado]
    bloques = (
        db.query(WodBloque)
        .filter(WodBloque.wod_id.in_(wod_ids))
        .order_by(WodBloque.wod_id, WodBloque.orden, WodBloque.id)
        .all()
    )
    bloques_por_wod = {}
    for b in bloques:
        bloques_por_wod.setdefault(b.wod_id, []).append(b)

    registrados = (
        db.query(WodResultado.wod_id, WodResultado.bloque_id)
        .filter(
            WodResultado.alumno_id == alumno_id,
            WodResultado.tenant_id == tenant_id,
            WodResultado.wod_id.in_(wod_ids),
        )
        .all()
    )
    simples_con_resultado = {
        r.wod_id for r in registrados if r.bloque_id is None
    }
    bloques_con_resultado = {
        (r.wod_id, r.bloque_id) for r in registrados if r.bloque_id is not None
    }

    pendientes = []
    for item in resultado:
        lista_bloques = bloques_por_wod.get(item["wod_id"], [])
        item["bloques"] = [
            {
                "id": b.id, "wod_id": b.wod_id, "orden": b.orden,
                "titulo": b.titulo, "tipo_metcon": b.tipo_metcon,
                "descripcion": b.descripcion,
                # Para que "Mis WODs" pinte SÓLO los bloques que faltan.
                "registrado": (b.wod_id, b.id) in bloques_con_resultado,
            }
            for b in lista_bloques
        ]
        if lista_bloques:
            completo = all(
                (b.wod_id, b.id) in bloques_con_resultado
                for b in lista_bloques
            )
        else:
            completo = item["wod_id"] in simples_con_resultado
        if not completo:
            pendientes.append(item)
    return pendientes


@router.post("/me/wods/{wod_id}/resultado")
def registrar_resultado_wod(
    wod_id: int,
    datos: RegistrarResultadoWod,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Registra (o corrige) el resultado del alumno en un WOD.

    Requiere una reserva propia con `asistio=True` para una clase de ese WOD: sin
    asistencia real no se puede registrar (403). Si ya existe un resultado para
    `(alumno_id, wod_id)`, se ACTUALIZA la misma fila (UPSERT) — el alumno puede
    corregir un tiempo o un modo sin crear un duplicado.

    Se guarda `reserva_id` de la asistencia MÁS RECIENTE que respalda el
    resultado (si el mismo WOD se dictó en varias clases).
    """
    # 🔒 SEGURIDAD: alumno y tenant SIEMPRE del token JWT.
    alumno_id = current_user.get("usuario_id")
    tenant_id = current_user.get("tenant_id")

    wod = db.query(Wod).filter(
        Wod.id == wod_id, Wod.tenant_id == tenant_id).first()
    if not wod:
        raise HTTPException(status_code=404, detail="WOD no encontrado")

    if not _wod_publicado(wod):
        raise HTTPException(
            status_code=403,
            detail="No puedes registrar un WOD que no está publicado",
        )

    reserva = (
        db.query(Reserva)
        .join(Clase, Reserva.clase_id == Clase.id)
        .filter(
            Reserva.alumno_id == alumno_id,
            Reserva.tenant_id == tenant_id,
            Reserva.asistio.is_(True),
            Clase.tenant_id == tenant_id,
            Clase.wod_id == wod_id,
        )
        .order_by(Reserva.fecha_reserva.desc(), Reserva.id.desc())
        .first()
    )
    if reserva is None:
        raise HTTPException(
            status_code=403,
            detail="No puedes registrar un WOD al que no asististe",
        )

    _validar_resultado_wod(wod.tipo_metcon, datos)

    resultado = db.query(WodResultado).filter(
        WodResultado.alumno_id == alumno_id,
        WodResultado.wod_id == wod_id,
        WodResultado.tenant_id == tenant_id,
    ).first()

    if resultado is None:
        resultado = WodResultado(
            tenant_id=tenant_id, alumno_id=alumno_id, wod_id=wod_id)
        db.add(resultado)

    resultado.reserva_id = reserva.id
    resultado.modo = datos.modo
    resultado.tiempo_segundos = datos.tiempo_segundos
    resultado.rondas = datos.rondas
    resultado.reps_extra = datos.reps_extra
    resultado.peso_kg = datos.peso_kg
    resultado.nota = datos.nota
    db.commit()
    db.refresh(resultado)

    return _resultado_wod_json(resultado, wod)


@router.post("/me/wods/{wod_id}/bloques/{bloque_id}/resultado")
def registrar_resultado_wod_bloque(
    wod_id: int,
    bloque_id: int,
    datos: RegistrarResultadoWod,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Registra (o corrige) el resultado del alumno en UN BLOQUE de un WOD.

    Bloque 3 ("WOD con bloques"): cada metcon/RM tiene su propio resultado y su
    propio ranking, porque miden cosas distintas y no se pueden comparar en un
    solo número.

    El candado es el MISMO del endpoint de WOD completo: exige una reserva
    propia con `asistio=True` para una clase de ESE `wod_id` (no del bloque).
    El UPSERT también es el mismo: si ya existe un resultado para
    `(alumno_id, bloque_id)`, se ACTUALIZA la fila (no se duplica).
    """
    # 🔒 SEGURIDAD: alumno y tenant SIEMPRE del token JWT.
    alumno_id = current_user.get("usuario_id")
    tenant_id = current_user.get("tenant_id")

    wod = db.query(Wod).filter(
        Wod.id == wod_id, Wod.tenant_id == tenant_id).first()
    if not wod:
        raise HTTPException(status_code=404, detail="WOD no encontrado")

    if not _wod_publicado(wod):
        raise HTTPException(
            status_code=403,
            detail="No puedes registrar un WOD que no está publicado",
        )

    bloque = db.query(WodBloque).filter(
        WodBloque.id == bloque_id,
        WodBloque.wod_id == wod.id,
    ).first()
    if not bloque:
        raise HTTPException(status_code=404, detail="Bloque no encontrado")

    # Mismo candado de asistencia que el resultado del WOD completo: la reserva
    # se valida contra el WOD, no contra el bloque.
    reserva = (
        db.query(Reserva)
        .join(Clase, Reserva.clase_id == Clase.id)
        .filter(
            Reserva.alumno_id == alumno_id,
            Reserva.tenant_id == tenant_id,
            Reserva.asistio.is_(True),
            Clase.tenant_id == tenant_id,
            Clase.wod_id == wod_id,
        )
        .order_by(Reserva.fecha_reserva.desc(), Reserva.id.desc())
        .first()
    )
    if reserva is None:
        raise HTTPException(
            status_code=403,
            detail="No puedes registrar un WOD al que no asististe",
        )

    # El tipo del BLOQUE decide qué campo se exige (tiempo/rondas/peso).
    _validar_resultado_wod(bloque.tipo_metcon, datos)

    resultado = db.query(WodResultado).filter(
        WodResultado.alumno_id == alumno_id,
        WodResultado.bloque_id == bloque.id,
        WodResultado.tenant_id == tenant_id,
    ).first()

    if resultado is None:
        resultado = WodResultado(
            tenant_id=tenant_id, alumno_id=alumno_id, wod_id=wod_id,
            bloque_id=bloque.id)
        db.add(resultado)

    resultado.reserva_id = reserva.id
    resultado.modo = datos.modo
    resultado.tiempo_segundos = datos.tiempo_segundos
    resultado.rondas = datos.rondas
    resultado.reps_extra = datos.reps_extra
    resultado.peso_kg = datos.peso_kg
    resultado.nota = datos.nota
    db.commit()
    db.refresh(resultado)

    return _resultado_wod_json(resultado, wod)


@router.get("/me/wods-historial")
def mi_historial_wods(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Resultados ya registrados por el alumno, del WOD más reciente al más viejo.

    Devuelve la prescripción (`titulo`, `wod_principal`, `tipo_metcon`) junto con
    el resultado real (`modo`, tiempo o rondas) para que el front pinte la
    comparación sin pedir el WOD por separado.
    """
    alumno_id = current_user.get("usuario_id")
    tenant_id = current_user.get("tenant_id")

    filas = (
        db.query(WodResultado, Wod)
        .join(Wod, Wod.id == WodResultado.wod_id)
        .options(joinedload(Wod.bloques))
        .filter(
            WodResultado.alumno_id == alumno_id,
            WodResultado.tenant_id == tenant_id,
            Wod.tenant_id == tenant_id,
        )
        .order_by(Wod.fecha.desc(), WodResultado.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    return [_resultado_wod_json(resultado, wod) for resultado, wod in filas]


# ─── GET /me (alumno autenticado) ───
@router.get("/me")
def obtener_mi_perfil(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Perfil del usuario autenticado (requiere token JWT)."""
    uid = current_user.get("usuario_id")
    usuario = db.query(Usuario).filter(
        Usuario.id == uid,
        Usuario.tenant_id == current_user.get("tenant_id"),
    ).first()
    if not usuario:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    return _serializar_mi_perfil(usuario)


# ─── PUT /me (el usuario edita su PROPIO perfil) ───
# Endpoint correcto para Ajustes del alumno: el CRUD /usuarios/{id} es
# admin-only por diseño. Acá sólo se editan los campos de perfil que el alumno
# autogestiona (telefono/peso_kg/estatura_cm y `genero` UNA vez si está vacío);
# `nombre`, `correo` y `fecha_nacimiento` los gestiona el box vía
# `PUT /usuarios/{id}` (N-1: si llegan, se descartan — ver `ActualizarMiPerfil`).
# NO se puede tocar rol/activo/estado/password.
@router.put("/me")
def actualizar_mi_perfil(
    datos: ActualizarMiPerfil,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Actualiza el perfil del usuario autenticado (solo campos autogestionados)."""
    uid = current_user.get("usuario_id")
    tenant_id = current_user.get("tenant_id")
    usuario = db.query(Usuario).filter(
        Usuario.id == uid,
        Usuario.tenant_id == tenant_id,
    ).first()
    if not usuario:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")

    update_data = datos.model_dump(exclude_unset=True)

    # 🔒 N-1 (defensa en profundidad): los campos de identidad/ficha nunca se
    # aplican desde este endpoint, aunque el schema los aceptara. El alumno no
    # cambia su propia identidad ni sus datos administrativos: eso es del box
    # (`PUT /usuarios/{id}`, admin-only). El valor de `rol` no interviene: el
    # único cliente de este endpoint es el Ajustes del alumno (y el descarte ya
    # ocurrió al validar, con log), así que la regla es la misma para todos.
    for campo_solo_box in ActualizarMiPerfil.CAMPOS_SOLO_BOX:
        update_data.pop(campo_solo_box, None)

    # D2: `genero` se COMPLETA una sola vez si está vacío (es obligatorio para clasificar el
    # nivel). No es un campo libre: si ya tiene valor, el alumno no lo cambia por acá (409);
    # la corrección queda para el box (coach/admin), que la audita igual.
    genero_anterior = usuario.genero
    if "genero" in update_data:
        genero_nuevo = str(update_data.get("genero") or "").strip().upper()
        if genero_nuevo not in ("M", "F"):
            raise HTTPException(
                status_code=422, detail="Género inválido: usa M o F")
        if genero_anterior:
            raise HTTPException(
                status_code=409,
                detail="El género ya está definido; pídele al box que lo corrija",
            )
        update_data["genero"] = genero_nuevo

    # Correo: único dentro del tenant (mismo criterio que el CRUD admin).
    # ⚠️ Hoy es código DEFENSIVO: `correo` viene en CAMPOS_SOLO_BOX, así que
    # `update_data` nunca lo trae. Se mantiene por si el campo se rehabilita.
    nuevo_correo = update_data.get("correo")
    if nuevo_correo is not None and nuevo_correo != usuario.correo:
        duplicado = db.query(Usuario).filter(
            Usuario.tenant_id == tenant_id,
            Usuario.correo == nuevo_correo,
            Usuario.id != uid,
        ).first()
        if duplicado:
            raise HTTPException(
                status_code=400,
                detail=f"Ya existe otro usuario con el correo {nuevo_correo} en este box",
            )

    for field, value in update_data.items():
        setattr(usuario, field, value)

    db.commit()
    db.refresh(usuario)

    # D2: el autoservicio de género queda auditado (valor anterior/nuevo). Solo entra acá el
    # caso "estaba vacío y el alumno lo completó": si ya tenía valor, el endpoint respondió 409.
    if genero_anterior is None and usuario.genero:
        registrar_auditoria(
            db,
            tenant_id=tenant_id,
            usuario_id=uid,
            accion="UPDATE",
            entidad="usuario",
            entidad_id=usuario.id,
            detalle={
                "campos": ["genero"],
                "genero_anterior": genero_anterior,
                "genero_nuevo": usuario.genero,
                "origen": "autoservicio_perfil",
            },
        )

    # D3: peso/género son los insumos del nivel -> recalcular lo persistido si cambiaron.
    if {"peso_kg", "genero"} & set(update_data):
        recalcular_nivel(db, usuario.id, tenant_id)

    return _serializar_mi_perfil(usuario)


# ─── GET /me/es-prueba (alumno autenticado) ───
@router.get("/me/es-prueba")
def es_prueba(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """True si el alumno tiene una suscripción ACTIVA del plan 'Prueba'.

    Comparte criterio con la dependency `require_full_access` (misma lógica).
    """
    uid = current_user.get("usuario_id")
    return {"es_prueba": es_usuario_prueba(db, uid)}


# ─── GET /me/acceso (alumno autenticado) ───
@router.get("/me/acceso")
def mi_acceso(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """¿Este alumno tiene un plan que le DA ACCESO hoy? Y si no, por qué.

    Es la ÚNICA fuente de verdad del menú y del guard de rutas del panel del alumno:
    el front NO puede deducir la vigencia de una fecha (la regla es el DÍA de Chile,
    con el día de vencimiento COMPLETO, y excluye las suscripciones `inactiva`).

    `tiene_plan_vigente` usa **el mismo criterio que `da_acceso_hoy`** (el predicado
    de `POST /reservas`): `estado NOT IN (nunca vigentes)` + `estado NOT IN (sin
    acceso = inactiva)` + `fecha_expiracion >= hoy` en días chilenos. No hay una
    segunda regla de vigencia.

    `motivo` (lo usa el front y lo lee soporte):
      * `prueba`   — es el plan "Prueba": menú restringido de siempre (no cambia);
      * `vigente`  — tiene una suscripción que da acceso hoy;
      * `vencido`  — tuvo un plan aprobado y hoy no da acceso (venció o quedó
                     `inactiva` por una baja del box);
      * `sin_plan` — nunca tuvo un plan aprobado (o sólo `pendiente`/`rechazado`).
    """
    # 🔒 SEGURIDAD: el usuario y el tenant salen del token, nunca del query.
    uid = current_user.get("usuario_id")
    tenant_id = current_user.get("tenant_id")

    prueba = es_usuario_prueba(db, uid)
    del_alumno = db.query(Suscripcion).filter(
        Suscripcion.usuario_id == uid,
        Suscripcion.tenant_id == tenant_id,
    )
    # MISMO criterio que `da_acceso_hoy` (el de `POST /reservas`).
    tiene_plan_vigente = del_alumno.filter(
        da_acceso_hoy(Suscripcion.estado, Suscripcion.fecha_expiracion),
    ).first() is not None

    if prueba:
        motivo = "prueba"
    elif tiene_plan_vigente:
        motivo = "vigente"
    else:
        # ¿Alguna vez tuvo un plan aprobado? (`activo`/`vencido`/`inactiva`): distingue
        # "se le venció" de "nunca tuvo", que es lo que el alumno necesita leer.
        tuvo_plan = del_alumno.filter(
            Suscripcion.estado.in_(ESTADOS_SUSCRIPCION_VIGENTES),
        ).first() is not None
        motivo = "vencido" if tuvo_plan else "sin_plan"

    return {
        "tiene_plan_vigente": tiene_plan_vigente,
        "es_prueba": prueba,
        "motivo": motivo,
    }


# ─── POST /me/primera-clase (alumno autenticado) ───
@router.post("/me/primera-clase")
def marcar_primera_clase(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    uid = current_user.get("usuario_id")
    sus = db.query(Suscripcion, Plan).join(
        Plan, Suscripcion.plan_id == Plan.id
    ).filter(
        Suscripcion.usuario_id == uid,
        Suscripcion.estado == "activo",
        Plan.nombre == "Prueba"
    ).first()
    if not sus:
        raise HTTPException(status_code=404, detail="No tienes plan de prueba activo")
    sus[1].primera_clase_tomada = True
    db.commit()
    return {"ok": True, "mensaje": "Primera clase marcada"}
