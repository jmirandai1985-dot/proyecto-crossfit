"""
Schemas Pydantic para WOD
"""
from pydantic import BaseModel, Field
from datetime import date, datetime, time
from typing import Optional, List


class WodBloqueCreate(BaseModel):
    """Un bloque del WOD (metcon o RM). `orden` decide cómo se muestra."""
    orden: int = 1
    titulo: Optional[str] = None
    # Texto libre, igual que wods.tipo_metcon (AMRAP, EMOM, RFT, FOR TIME, RM).
    tipo_metcon: Optional[str] = None
    descripcion: Optional[str] = None


class WodBloqueResponse(BaseModel):
    id: int
    wod_id: int
    orden: int
    titulo: Optional[str] = None
    tipo_metcon: Optional[str] = None
    descripcion: Optional[str] = None

    class Config:
        from_attributes = True


class WodMovimientoCreate(BaseModel):
    movimiento_id: int
    orden: int = 1
    series: Optional[int] = None
    repeticiones: Optional[str] = None
    peso: Optional[float] = None
    tiempo: Optional[str] = None
    notas: Optional[str] = None
    # Fase del WOD: CALENTAMIENTO, FUERZA, WOD, o NULL
    fase: Optional[str] = None


class WodMovimientoResponse(BaseModel):
    id: int
    wod_id: int
    movimiento_id: int
    orden: int
    series: Optional[int]
    repeticiones: Optional[str]
    peso: Optional[float]
    tiempo: Optional[str]
    notas: Optional[str]
    fase: Optional[str] = None
    # Nombre del movimiento (resuelto desde la relación con Movimiento)
    nombre: Optional[str] = None

    class Config:
        from_attributes = True

    @classmethod
    def from_orm_with_movimiento(cls, wod_mov):
        """Crea una instancia desde un WodMovimiento, extrayendo el nombre
        de la relación con Movimiento (wod_mov.movimiento.nombre)"""
        data = {
            "id": wod_mov.id,
            "wod_id": wod_mov.wod_id,
            "movimiento_id": wod_mov.movimiento_id,
            "orden": wod_mov.orden,
            "series": wod_mov.series,
            "repeticiones": wod_mov.repeticiones,
            "peso": wod_mov.peso,
            "tiempo": wod_mov.tiempo,
            "notas": wod_mov.notas,
            "fase": wod_mov.fase,
            "nombre": wod_mov.movimiento.nombre if wod_mov.movimiento else None
        }
        return cls(**data)


class MovimientoEnFase(BaseModel):
    """Movimiento dentro de una fase (sin fase propia, hereda la de la fase)"""
    movimiento_id: int
    orden: int = 1
    series: Optional[int] = None
    repeticiones: Optional[str] = None
    peso: Optional[float] = None
    tiempo: Optional[str] = None
    notas: Optional[str] = None


class FaseWodCreate(BaseModel):
    """Una fase del WOD con sus movimientos"""
    nombre: str  # CALENTAMIENTO, FUERZA, WOD
    descripcion: Optional[str] = None
    movimientos: List[MovimientoEnFase] = []


class WodCreate(BaseModel):
    fecha: date
    hora_inicio: Optional[time] = None
    hora_fin: Optional[time] = None
    titulo: Optional[str] = None
    # `wods.descripcion` es VARCHAR(500): el mismo tope que Disciplina/Movimiento.
    # Sin esto un texto largo revienta al INSERT con un error de base (500) en vez
    # de devolver un 422 claro.
    descripcion: Optional[str] = Field(None, max_length=500)
    # Nuevos campos de texto libre
    calentamiento: Optional[str] = None
    fuerza_habilidad: Optional[str] = None
    wod_principal: Optional[str] = None
    tipo_metcon: Optional[str] = None  # AMRAP, EMOM, RFT, FOR TIME
    coach_id: Optional[int] = None
    estado: Optional[str] = "draft"
    # Bloque 3: "WOD con bloques" (varios metcons + RM en la misma clase).
    # Lista vacía = WOD simple (comportamiento histórico).
    bloques: List["WodBloqueCreate"] = []
    # Mantenemos compatibilidad con formato viejo por ahora
    movimientos: List[WodMovimientoCreate] = []
    fases: List[FaseWodCreate] = []


class WodBatchCreateRequest(BaseModel):
    """Body del endpoint POST /wods/batch-create.

    `wods` es una lista de WodCreate (una por fecha). Cada WodCreate ya incluye
    su propia `fecha`; disciplina_id y modo_emergencia se pasan como query
    params (igual que POST /wods).

    `clase_ids` (OPCIONAL, retrocompatible) define el ALCANCE del vínculo:
      - None (default) → comportamiento histórico: el WOD de cada fecha se
        vincula a TODAS las clases de esa fecha + disciplina.
      - [ids] → se vincula SOLO a esas clases (ej. "publicar únicamente en la
        clase de las 19:00"). Cada id se valida contra el tenant del token, y
        por cada WOD solo se vinculan las clases de SU fecha y SU disciplina.
    """
    wods: List[WodCreate]
    clase_ids: Optional[List[int]] = None


class DiaSemanaWod(BaseModel):
    """Un día del archivo semanal del coach (mockup `#modal-wod`).

    Espeja las columnas del .xlsx: la vista previa devuelve estos campos y "Programar
    semana" manda de vuelta lo que el coach revisó, así que la pantalla nunca reinterpreta
    la planilla.
    """
    fecha: date
    calentamiento: Optional[str] = None
    musculacion: Optional[str] = None
    wod_nombre: str
    wod_tipo: Optional[str] = None
    wod_descripcion: str
    aviso: Optional[str] = None


class SemanaWodRequest(BaseModel):
    """Body de POST /wods/programar-semana.

    `clase_ids` repite el ALCANCE de `batch-create`: None = todas las clases de esa fecha +
    disciplina (el caso del archivo, que publica el día completo); [ids] = sólo esas.
    """
    dias: List[DiaSemanaWod]
    clase_ids: Optional[List[int]] = None


class SemanaArchivoResponse(BaseModel):
    """Vista previa del .xlsx: los días que se pueden programar y lo que falló."""
    dias: List[DiaSemanaWod] = []
    errores: List[str] = []


class WodUpdate(BaseModel):
    titulo: Optional[str] = None
    descripcion: Optional[str] = Field(None, max_length=500)
    estado: Optional[str] = None
    hora_inicio: Optional[time] = None
    hora_fin: Optional[time] = None
    # Nuevos campos de texto libre
    calentamiento: Optional[str] = None
    fuerza_habilidad: Optional[str] = None
    wod_principal: Optional[str] = None
    tipo_metcon: Optional[str] = None
    # Bloque 3: si viene la lista, REEMPLAZA los bloques del WOD (mismo criterio
    # que movimientos/fases). None = no se toca.
    bloques: Optional[List[WodBloqueCreate]] = None
    movimientos: Optional[List[WodMovimientoCreate]] = None
    fases: Optional[List[FaseWodCreate]] = None


class FaseWodResponse(BaseModel):
    """Fase en la respuesta del WOD"""
    nombre: str
    descripcion: Optional[str] = None
    movimientos: List[WodMovimientoResponse] = []


class WodResponse(BaseModel):
    id: int
    tenant_id: int
    fecha: date
    hora_inicio: Optional[time] = None
    hora_fin: Optional[time] = None
    titulo: Optional[str]
    descripcion: Optional[str]
    # Nuevos campos de texto libre
    calentamiento: Optional[str] = None
    fuerza_habilidad: Optional[str] = None
    wod_principal: Optional[str] = None
    tipo_metcon: Optional[str] = None
    coach_id: Optional[int]
    estado: str
    activo: bool
    created_at: datetime
    movimientos: List[WodMovimientoResponse] = []
    # Movimientos agrupados por fase (calculado del campo fase)
    fases: List[FaseWodResponse] = []
    # Bloque 3: bloques del WOD. Vacío = WOD simple ("WOD simple" intacto).
    bloques: List[WodBloqueResponse] = []

    class Config:
        from_attributes = True

    @classmethod
    def from_orm_with_names(cls, wod):
        """Crea WodResponse poblado con nombres de movimientos.
        Procesa cada WodMovimiento para extraer el nombre desde la relación."""
        movs = []
        for m in wod.movimientos or []:
            movs.append(WodMovimientoResponse.from_orm_with_movimiento(m))
        # Agrupar por fase (NULL → "OTROS")
        fases_map = {}
        for m in movs:
            fase_nombre = m.fase or "OTROS"
            if fase_nombre not in fases_map:
                fases_map[fase_nombre] = FaseWodResponse(
                    nombre=fase_nombre, descripcion=None)
            fases_map[fase_nombre].movimientos.append(m)
        wod_response = cls(
            id=wod.id,
            tenant_id=wod.tenant_id,
            fecha=wod.fecha,
            hora_inicio=wod.hora_inicio,
            hora_fin=wod.hora_fin,
            titulo=wod.titulo,
            descripcion=wod.descripcion,
            calentamiento=wod.calentamiento,
            fuerza_habilidad=wod.fuerza_habilidad,
            wod_principal=wod.wod_principal,
            tipo_metcon=wod.tipo_metcon,
            coach_id=wod.coach_id,
            estado=wod.estado.value if hasattr(
                wod.estado, 'value') else wod.estado,
            activo=wod.activo,
            created_at=wod.created_at,
            movimientos=movs,
            fases=list(fases_map.values()),
            bloques=[WodBloqueResponse.model_validate(b)
                     for b in (wod.bloques or [])]
        )
        return wod_response
