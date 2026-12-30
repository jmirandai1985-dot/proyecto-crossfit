"""
Esquemas Pydantic para Clase
"""
from pydantic import BaseModel, Field, ConfigDict
from typing import Optional
from datetime import datetime, date, time


class ClaseBase(BaseModel):
    """Esquema base para Clase"""
    horario_base_id: int = Field(..., gt=0, description="ID del horario base")
    coach_id: Optional[int] = Field(None, gt=0, description="ID del coach")
    disciplina_id: int = Field(..., gt=0, description="ID de la disciplina")
    fecha: date = Field(..., description="Fecha de la clase")
    hora_inicio: time = Field(..., description="Hora de inicio")
    hora_fin: time = Field(..., description="Hora de fin")
    # NULL = sin tope (Musculación / Open Box, migración 066). Con cupo real es
    # un entero > 0: el `gt=0` sigue aplicando al número, no al NULL.
    cupo_maximo: Optional[int] = Field(
        20, gt=0, description="Cupo máximo (None = sin tope / acceso libre)")
    asistentes_confirmados: int = Field(
        0, ge=0, description="Asistentes confirmados")
    cancelada: bool = Field(
        False, description="Indica si la clase está cancelada")


class ClaseCreate(ClaseBase):
    """Esquema para crear una Clase"""
    tenant_id: int = Field(..., gt=0, description="ID del tenant (box)")


class ClaseUpdate(BaseModel):
    """Esquema para actualizar una Clase"""
    coach_id: Optional[int] = Field(None, gt=0)
    hora_inicio: Optional[time] = None
    hora_fin: Optional[time] = None
    cupo_maximo: Optional[int] = Field(None, gt=0)
    asistentes_confirmados: Optional[int] = Field(None, ge=0)
    cancelada: Optional[bool] = None


class ClaseResponse(ClaseBase):
    """Esquema de respuesta para Clase"""
    id: int
    tenant_id: int
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ClaseListItem(BaseModel):
    """Esquema simplificado para listados de clases"""
    id: int
    fecha: date
    hora_inicio: time
    hora_fin: time
    disciplina_id: int
    coach_id: Optional[int]
    wod_id: Optional[int] = None
    # Título del WOD publicado en la clase: la tarjeta del panel Coach lo usa
    # para mostrar el nombre real en vez de "WOD #<id>". Sin declararlo acá, el
    # response_model lo descarta (mismo caso que cupo_original).
    wod_titulo: Optional[str] = None
    # NULL = sin tope (Musculación / Open Box): el front muestra "acceso libre"
    # y el KPI de ocupación cuenta reservas en vez de un porcentaje.
    cupo_maximo: Optional[int] = None
    cupo_original: Optional[int] = None
    asistentes_confirmados: int
    cancelada: bool
    coach_nombre: Optional[str] = None
    # Sala libre (sin coach): Open Box / Musculacion (`requiere_coach=False` o
    # `es_open_box=True`). La tarjeta del alumno muestra "Sala libre".
    sala_libre: bool = False
    disciplina_nombre: Optional[str] = None
    # Familia de formulario de la disciplina (migración 085): el ModalPublicarWod
    # la usa para decidir qué formulario mostrar sin pedir la disciplina aparte.
    disciplina_tipo_formulario: Optional[str] = None
    # ⚠️ Cobertura de emergencia: la query ya la calculaba, pero al no estar
    # declarada el response_model la BORRABA de la respuesta (el indicador del
    # panel nunca aparecía). Declarada acá, viaja de verdad.
    cobertura_emergencia: bool = False
    # ── Asignación de coach (Supervisión, migración 042/043) ──
    # 'coach' = la tomó el coach desde su panel (✅) · 'admin' = la asignó el admin
    # en emergencia (🟦) · None = sin marca.
    asignacion_origen: Optional[str] = None
    asignada_por: Optional[int] = None
    asignada_en: Optional[datetime] = None
    # Coach VIGENTE del horario recurrente de la clase (si lo hay).
    horario_coach_id: Optional[int] = None
    horario_coach_nombre: Optional[str] = None
    # Marca lista para pintar: sin_coach | coach | admin | emergencia
    marca: Optional[str] = None
    # Horario recurrente del que salió la clase (migración 042/043). El panel
    # Coach lo necesita para ofrecer "tomar / soltar TODOS los [día] [hora]":
    # esa opción sólo se ofrece si la clase viene de un horario fijo. Sin
    # declararlo acá el response_model lo descarta (mismo caso que cupo_original).
    horario_base_id: Optional[int] = None

    model_config = ConfigDict(from_attributes=True)


class AmpliarCupoRequest(BaseModel):
    """Body de POST /clases/{id}/ampliar-cupo (1 a 10 cupos extra)."""
    cupos_extra: int = Field(..., ge=1, le=10, description="Cupos extra a habilitar (1-10)")


class AsistenteClase(BaseModel):
    """Quién reservó una clase: SOLO id y nombre (sin correo, teléfono ni RUT)."""
    alumno_id: int
    nombre: str


class AsistentesClasesResponse(BaseModel):
    """Respuesta de GET /clases/asistentes: mapa clase_id -> asistentes."""
    asistentes: dict[int, list[AsistenteClase]]
