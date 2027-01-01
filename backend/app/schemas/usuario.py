"""
Esquemas Pydantic para Usuario
Define la estructura de datos para requests y responses
"""
from pydantic import (BaseModel, EmailStr, Field, ConfigDict, field_serializer,
                      field_validator, model_validator)
from typing import List, Optional
from datetime import datetime, date
from app.models.usuario import RolUsuario


def nombre_mostrado(nombre: str) -> str:
    """Title Case SOLO para mostrar; la base guarda el nombre tal como se escribió.

    Es la capa de salida elegida (respuestas de la API) para no tocar el dato
    guardado ni cada pantalla del frontend: `UsuarioResponse` y `UsuarioListItem`
    la aplican al serializar. `usuarios.py` la usa además para el nombre que va
    en el correo de credenciales (también es texto que ve la persona).
    """
    return " ".join((nombre or "").strip().split()).title()


# Schema base con campos comunes
class UsuarioBase(BaseModel):
    """Campos base de usuario"""
    rut: str = Field(..., min_length=7, max_length=12,
                     description="RUT del usuario (sin puntos, con guión)")
    nombre: str = Field(..., min_length=2, max_length=150,
                        description="Nombre completo del usuario")
    telefono: Optional[str] = Field(
        None, max_length=20, description="Teléfono de contacto")
    correo: EmailStr = Field(..., description="Correo electrónico")
    rol: RolUsuario = Field(default=RolUsuario.alumno,
                            description="Rol del usuario en el sistema")


# Roles cuyo alta NO pide contraseña: la genera el BACKEND (aleatoria) y se manda
# por correo como "provisional" para que la persona la cambie en su primer ingreso.
ROLES_CON_PASSWORD_PROVISIONAL = (RolUsuario.coach, RolUsuario.alumno)


# Schema para crear un usuario (incluye password)
class UsuarioCreate(UsuarioBase):
    """Schema para crear un nuevo usuario.

    `password` es OPCIONAL en el schema porque el alta de COACH y de ALUMNO ya no
    la piden: el backend genera una contraseña provisional aleatoria
    (`usuarios.generar_password_provisional`), guarda sólo su hash, marca
    `cambiar_password_al_login=True` y se la manda por correo a la persona. Para
    los demás roles (administrador) el campo sigue siendo OBLIGATORIO: lo exige el
    `model_validator` de abajo (un alta de admin sin contraseña es 422).
    """
    tenant_id: int = Field(..., gt=0,
                           description="ID del tenant (box) al que pertenece")
    password: Optional[str] = Field(
        None, max_length=100,
        description="Contraseña del usuario (obligatoria salvo rol coach/alumno: "
                    "ahí el alta genera una provisional y la del payload se respeta "
                    "sólo como contraseña ya elegida por una llamada interna)")
    # `estado` es la fuente de verdad; el endpoint deriva `activo` (CHECK de la 034).
    estado: Optional[str] = Field(
        None, pattern="^(activo|pendiente_activacion|rechazado|baja)$",
        description="activo | pendiente_activacion | rechazado | baja")
    # D2: el alta del alumno desde el panel del box también carga peso y género (el formulario
    # los exige para rol alumno). Sin ellos el nivel no se puede clasificar.
    peso_kg: Optional[float] = Field(
        None, gt=0, le=400, description="Peso corporal en kg (obligatorio para alumnos)")
    genero: Optional[str] = Field(
        None, max_length=10, description="Género: M o F (obligatorio para alumnos)")
    # Disciplinas del COACH en el mismo POST del alta. El panel ya las elige en el
    # mismo modal y el correo de credenciales tiene que poder mostrarlas: si se
    # asignaran en un segundo request, el correo saldría siempre "sin disciplinas".
    # Se ignoran para los demás roles.
    disciplina_ids: Optional[List[int]] = Field(
        None, description="IDs de disciplinas a asignar (solo rol coach)")

    @field_validator("genero")
    @classmethod
    def _genero_valido(cls, valor):
        if valor is None:
            return None
        normalizado = str(valor).strip().upper()
        if normalizado not in ("M", "F"):
            raise ValueError("Género inválido: usa M o F")
        return normalizado

    @model_validator(mode="after")
    def _password_obligatoria_salvo_provisional(self):
        """La contraseña sólo deja de ser obligatoria para COACH y ALUMNO.

        Esos dos roles son los que se dan de alta desde el panel: el admin escribe
        nombre/RUT/correo/teléfono (y peso/género si es alumno) y el backend sortea
        la contraseña provisional. Cualquier otro rol (administrador) sin
        contraseña sigue siendo 422: una cuenta con permisos totales no puede nacer
        con una clave que nadie eligió.
        """
        if (self.rol not in ROLES_CON_PASSWORD_PROVISIONAL
                and not (self.password or "").strip()):
            raise ValueError("La contraseña es obligatoria para este rol")
        return self


# Schema para actualizar un usuario (todos los campos opcionales)
class UsuarioUpdate(BaseModel):
    """Schema para actualizar un usuario existente"""
    nombre: Optional[str] = Field(None, min_length=2, max_length=150)
    telefono: Optional[str] = Field(None, max_length=20)
    correo: Optional[EmailStr] = None
    password: Optional[str] = Field(None, min_length=1, max_length=100)
    rol: Optional[RolUsuario] = None
    activo: Optional[bool] = None
    # Ciclo de vida del registro: `estado` es la FUENTE DE VERDAD y `activo` su
    # derivado. Si llega `estado`, el endpoint calcula `activo` (y viceversa), así
    # que el CHECK de la migración 034 nunca puede romperse desde la API.
    estado: Optional[str] = Field(
        None, pattern="^(activo|pendiente_activacion|rechazado|baja)$",
        description="activo | pendiente_activacion | rechazado | baja")
    peso_kg: Optional[float] = Field(
        None, gt=0, description="Peso corporal en kg")
    estatura_cm: Optional[int] = Field(
        None, ge=50, le=250, description="Estatura en centímetros")
    genero: Optional[str] = Field(
        None, max_length=10, description="Género: M o F")
    fecha_nacimiento: Optional[str] = Field(
        None, description="Fecha de nacimiento YYYY-MM-DD")

    # Endurecimiento: si el cliente manda una clave desconocida (p. ej. la
    # antigua "estado" de la UI), que falle ruidosamente con 422 en vez de
    # ignorarse en silencio (Pydantic default extra='ignore').
    model_config = ConfigDict(extra='forbid')

    @field_validator("genero")
    @classmethod
    def _genero_valido(cls, valor):
        """D2: el box solo puede cargar M o F (es lo que el motor de niveles entiende).

        Se normaliza a mayúscula. Un valor viejo raro ('otro', '') que ya esté en la BD no se
        toca si no se manda en el update; mandarlo por acá falla con 422.
        """
        if valor is None:
            return None
        normalizado = str(valor).strip().upper()
        if normalizado not in ("M", "F"):
            raise ValueError("Género inválido: usa M o F")
        return normalizado


# Schema para respuesta (lo que devuelve la API)
class UsuarioResponse(UsuarioBase):
    """Schema de respuesta con datos del usuario (sin password)"""
    # El RUT es OPCIONAL en la RESPUESTA aunque `UsuarioBase` lo exija: los alumnos
    # que activan su cuenta desde el link de migración BoxMagic
    # (`POST /migracion-boxmagic/activacion/completar`) pueden quedar con
    # `usuarios.rut = NULL` (migración 091 hizo la columna nullable). Sin este
    # override, serializar la ficha (`GET /usuarios/{id}` y `PUT /usuarios/{id}`)
    # revienta con ResponseValidationError -> 500. El ALTA (`UsuarioCreate`, que
    # hereda de `UsuarioBase`) sigue exigiendo RUT: acá sólo se relaja la salida.
    rut: Optional[str] = None
    id: int
    tenant_id: int
    activo: bool
    # Ciclo de vida del registro: 'pendiente_activacion' | 'activo' | 'rechazado'.
    # Se expone (aditivo) para que el panel muestre el estado REAL y no un derivado
    # de `activo`, que es un flag heredado y puede contradecirlo.
    estado: Optional[str] = None
    peso_kg: Optional[float] = None
    estatura_cm: Optional[int] = None
    genero: Optional[str] = None
    # Descuento por convenio (migración 102): porcentaje exacto 0..100 o NULL.
    # Es SOLO INFORMATIVO (2026-12): no cambia el precio de ninguna compra. Este
    # campo es el valor GUARDADO (lo que el admin edita); para saber si sigue
    # vigente ver `descuento_convenio_vigente_pct` / `_hasta`.
    descuento_convenio_pct: Optional[float] = None
    # Porcentaje informativo VIGENTE hoy (hasta la fecha_expiracion del plan EN
    # CURSO; None si no hay plan en curso o ya venció) y hasta cuándo vale.
    descuento_convenio_vigente_pct: Optional[float] = None
    descuento_convenio_vigente_hasta: Optional[date] = None
    fecha_nacimiento: Optional[date] = Field(
        None, description="Fecha de nacimiento YYYY-MM-DD")
    # Consentimientos del alta (T&C + declaración de salud): fecha y versión.
    # None en alumnos existentes; se completan en el autoservicio de registro.
    acepta_tyc_en: Optional[datetime] = None
    acepta_tyc_version: Optional[str] = None
    acepta_salud_en: Optional[datetime] = None
    acepta_salud_version: Optional[str] = None
    created_at: datetime
    # ── Quién creó al usuario desde el panel (migración 109) ───────────────────
    # NOMBRE del administrador que hizo el alta con `POST /usuarios/`; NULL si la
    # cuenta no viene de ese alta o si el registro es anterior a la columna. Es
    # OPCIONAL: las demás respuestas con `UsuarioResponse` no lo llenan y quedan
    # en None sin fallar. `GET /usuarios/{id}` lo resuelve SOLO para personal del
    # box (administrador/coach); al alumno no se le expone.
    # La fecha de alta es `created_at` (ya está acá): no se agrega `creado_en`.
    creado_por_nombre: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)

    @field_serializer("nombre")
    def _nombre_title_case(self, valor: str) -> str:
        """El nombre se guarda tal como se escribió; la API lo muestra en Title Case."""
        return nombre_mostrado(valor)


# Schema del resumen de membresía (extras OPTATIVOS del listado)
class MembresiaResumenItem(BaseModel):
    """Membresía VIGENTE de un alumno, para la ficha rápida del buscador móvil.

    Solo se completa cuando el listado se pide con `?con_membresia=true`: el resto de
    los consumidores (Alumnos.jsx, Coaches.jsx, ModalClase.jsx…) recibe la respuesta de
    siempre, con estos campos en `None`, sin pagar las consultas extra.
    """

    plan_nombre: Optional[str] = None
    # `creditos_disponibles` puede ser NULL en la BD = "cupo no cargado" (el front lo
    # pinta con la regla compartida: ilimitado -> ∞, NULL -> —, número -> el número).
    creditos_disponibles: Optional[int] = None
    creditos_totales: Optional[int] = None
    es_ilimitado: Optional[bool] = None
    fecha_expiracion: Optional[datetime] = None
    dias_restantes: Optional[int] = None


# Schema simplificado para listados
class UsuarioListItem(BaseModel):
    """Schema simplificado para listados de usuarios"""
    id: int
    nombre: str
    correo: str
    telefono: Optional[str] = None
    rol: RolUsuario
    activo: bool
    # Estado real del registro (para que la lista muestre Pendiente/Rechazado/Baja
    # y no un badge inventado a partir de `activo`).
    estado: Optional[str] = None
    # Baja DIFERIDA (migración 097): el alumno SIGUE `activo`/`estado='activo'` y
    # conserva el acceso hasta este instante (su último día pagado). NULL = sin baja
    # programada. El padrón lo usa para rotular "baja programada" + la fecha.
    baja_programada_en: Optional[datetime] = None
    fechaRegistro: Optional[datetime] = Field(None, alias="created_at")
    # ── Extras OPTATIVOS (solo con `?con_membresia=true`) ──────────────────────
    # Plan/vigencia del alumno y su última asistencia registrada: los necesita la
    # ficha rápida del buscador <768px. Aditivos y en None por defecto, así el
    # contrato de los consumidores existentes no cambia.
    membresia: Optional[MembresiaResumenItem] = None
    ultima_asistencia: Optional[date] = None
    # ── Extras OPTATIVOS (solo con `?con_beneficios=true`) ─────────────────────
    # Banderas del padrón para mostrar los íconos de beneficios vigentes y plan
    # en cola. Aditivas y en False/None por defecto: los consumidores existentes
    # (Coaches, ModalClase, paso1.py) no cambian.
    tiene_convenio: bool = False
    descuento_convenio_pct: Optional[float] = None
    descuento_pct_mostrado: Optional[int] = None
    tiene_beneficio: bool = False
    en_cola: bool = False
    # Plan vencido (MISMA regla que el chip "Vencidos" / `plan=vencido`): la
    # columna Estado del padrón muestra "plan vencido" en vez de "activo".
    plan_vencido: bool = False
    # Último correo manual de invitación de prueba (`estado='enviado'`), para el
    # botón "Enviado hoy HH:MM" / "Último envío: dd/mm" de la columna Correo.
    ultimo_envio_invitacion: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True, populate_by_name=True, serialize_by_alias=True)

    @field_serializer("nombre")
    def _nombre_title_case(self, valor: str) -> str:
        """Listado del panel: misma regla de salida que `UsuarioResponse`."""
        return nombre_mostrado(valor)

