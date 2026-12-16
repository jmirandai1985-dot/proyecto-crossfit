"""API de Planes EXTENDIDOS (trimestral / semestral / anual) — panel del admin.

Un plan extendido se crea desde un plan base de la grilla:
`POST /api/v1/planes-extendidos` con `plan_base_id`, `periodo_meses` (3|6|12) y
`precio_clp` (total del periodo, entero > 0). El nombre se genera automático
("<Nombre base> trimestral|semestral|anual"), `duracion_dias` = meses * 30 y
`creditos` = clases por mes del plan base.

Los planes extendidos activos aparecen solos en `GET /api/v1/planes?activo=true`
(que consume la pantalla del alumno) y desaparecen al desactivarlos.
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session
from typing import Optional

from app.core.dependencies import get_current_admin
from app.db.database import get_db
from app.models.plan import Plan
from app.services import planes_extendidos_service as svc
from app.utils.planes import PERIODOS_EXTENDIDOS

router = APIRouter()


def _traducir(error: svc.ErrorPlanExtendido):
    raise HTTPException(status_code=error.status_code, detail=error.detail)


class PlanExtendidoCreate(BaseModel):
    """Body del POST /planes-extendidos."""

    plan_base_id: int = Field(..., gt=0)
    periodo_meses: int
    precio_clp: int = Field(..., gt=0,
                            description="Precio total del periodo (CLP entero)")

    model_config = ConfigDict(extra="forbid")

    @field_validator("periodo_meses")
    @classmethod
    def _periodo_valido(cls, valor):
        if int(valor) not in PERIODOS_EXTENDIDOS:
            raise ValueError(
                "Periodo inválido: usa 3 (trimestral), 6 (semestral) o 12 (anual).")
        return int(valor)


class PlanExtendidoPrecioUpdate(BaseModel):
    """Body del PUT /planes-extendidos/{id}: SOLO el precio total."""

    precio_clp: int = Field(..., gt=0)

    model_config = ConfigDict(extra="forbid")


class PlanExtendidoActivoUpdate(BaseModel):
    """Body del PUT /planes-extendidos/{id}/activo."""

    activo: bool

    model_config = ConfigDict(extra="forbid")


@router.post("", status_code=201)
def crear_plan_extendido(
    data: PlanExtendidoCreate,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Crea un plan extendido a partir de un plan base. Solo admin del box."""
    tenant_id = current_user["tenant_id"]
    try:
        return svc.crear_plan_extendido(
            db, tenant_id,
            plan_base_id=data.plan_base_id,
            periodo_meses=data.periodo_meses,
            precio_clp=data.precio_clp,
        )
    except svc.ErrorPlanExtendido as error:
        _traducir(error)


@router.get("")
def listar_planes_extendidos(
    activo: Optional[bool] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Lista los planes extendidos del box (activos e inactivos por defecto)."""
    tenant_id = current_user["tenant_id"]
    query = db.query(Plan).filter(
        Plan.tenant_id == tenant_id,
        Plan.periodo_meses.isnot(None),
    )
    if activo is not None:
        query = query.filter(Plan.activo.is_(activo))
    return query.order_by(Plan.id).all()


@router.put("/{plan_id}")
def editar_precio_plan_extendido(
    plan_id: int,
    data: PlanExtendidoPrecioUpdate,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Edita SOLO el precio total del periodo. Solo admin del box."""
    tenant_id = current_user["tenant_id"]
    try:
        return svc.editar_precio_plan_extendido(
            db, tenant_id, plan_id, data.precio_clp)
    except svc.ErrorPlanExtendido as error:
        _traducir(error)


@router.put("/{plan_id}/activo")
def cambiar_activo_plan_extendido(
    plan_id: int,
    data: PlanExtendidoActivoUpdate,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Activa o desactiva un plan extendido. Solo admin del box."""
    tenant_id = current_user["tenant_id"]
    try:
        return svc.cambiar_activo_plan_extendido(
            db, tenant_id, plan_id, data.activo)
    except svc.ErrorPlanExtendido as error:
        _traducir(error)
