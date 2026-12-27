"""
Endpoints de las OFERTAS DE PLAN (promociones por oferta) — Parte A.

| Metodo | Ruta | Quien | Que hace |
|---|---|---|---|
| GET  | `/ofertas-plan/mias` | alumno (token) | sus ofertas PENDIENTES |
| GET  | `/ofertas-plan/planes-promo` | admin | planes promo del box (`solo_oferta`) |
| GET  | `/ofertas-plan?alumno_id=` | admin | ofertas de UN alumno (todos los estados) |
| POST | `/ofertas-plan` | admin | ofrece un plan promo (`{alumno_id, plan_id}`) |
| POST | `/ofertas-plan/{id}/anular` | admin | anula una oferta pendiente (sin body) |

CONTRATO (lo consume el frontend ya construido, `utils/ofertasPlan.js`):

* `GET /mias` -> lista `[{id, estado, created_at, plan: {id, nombre, precio_clp,
  creditos, es_ilimitado, periodo_meses, duracion_dias}}]` (solo pendientes);
* `GET ?alumno_id=` -> la misma forma, con `estado` en `pendiente` | `pagada` |
  `anulada`;
* `GET /planes-promo` -> `[{id, nombre, precio_clp, creditos, es_ilimitado,
  periodo_meses, duracion_dias}]` (el plan pelado, sin `plan` ni `estado`);
* `POST /ofertas-plan` recibe `{alumno_id, plan_id}`; los errores de negocio
  (deuda abierta, oferta duplicada) son **409** con `detail` en espanol claro,
  porque la UI lo muestra tal cual;
* `POST /{id}/anular` va SIN body.

🔒 SEGURIDAD: `tenant_id` y el usuario salen SIEMPRE del token (nunca del body ni
del query). Las rutas del alumno miran solo SUS ofertas (el id se resuelve por
`usuario_id` del token) y las del admin exigen `get_current_admin`.
"""
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_admin, get_current_user
from app.core.rate_limit import LIMIT_CRITICO, limiter
from app.db.database import get_db
from app.services import ofertas_plan as servicio

logger = logging.getLogger(__name__)

router = APIRouter()


# ── Bodies ───────────────────────────────────────────────────────────────────
class OfertaPlanIn(BaseModel):
    """Body del `POST /ofertas-plan` (el contrato del frontend)."""

    alumno_id: int = Field(..., gt=0)
    plan_id: int = Field(..., gt=0)

    # `extra="forbid"`: una clave desconocida falla con 422 en vez de ignorarse
    # (mismo criterio que los bodies de `planes.py` y `horarios`).
    model_config = ConfigDict(extra="forbid")


def _error_negocio(error: servicio.ErrorOfertaPlan) -> HTTPException:
    """Traduce el error de negocio del servicio a su HTTPException."""
    return HTTPException(status_code=error.status_code, detail=error.detalle)


# ── Alumno ───────────────────────────────────────────────────────────────────
@router.get("/mias")
def mis_ofertas(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Las ofertas PENDIENTES del alumno del token (su hoja de la campana)."""
    return servicio.mis_ofertas(
        db, tenant_id=current_user["tenant_id"],
        alumno_id=current_user["usuario_id"])


# ── Administrador ────────────────────────────────────────────────────────────
@router.get("/planes-promo")
def planes_promo(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Planes promo activos del box (`solo_oferta = true`) para ofrecer."""
    return servicio.planes_promo(db, tenant_id=current_user["tenant_id"])


@router.get("")
def listar_ofertas(
    alumno_id: int = Query(..., gt=0),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Las ofertas de UN alumno del box (pendientes, pagadas y anuladas)."""
    return servicio.listar_ofertas(
        db, tenant_id=current_user["tenant_id"], alumno_id=alumno_id)


@router.post("", status_code=status.HTTP_201_CREATED)
@limiter.limit(LIMIT_CRITICO)
def ofrecer_plan_promo(
    request: Request,
    data: OfertaPlanIn,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Ofrece un plan promo a un alumno del box (crea la oferta y su aviso)."""
    try:
        return servicio.ofrecer(
            db, tenant_id=current_user["tenant_id"],
            alumno_id=data.alumno_id, plan_id=data.plan_id,
            actor_id=current_user["usuario_id"])
    except servicio.ErrorOfertaPlan as error:
        raise _error_negocio(error)


@router.post("/{oferta_id}/anular")
@limiter.limit(LIMIT_CRITICO)
def anular_oferta_plan(
    request: Request,
    oferta_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Anula una oferta PENDIENTE (sin body) y borra el aviso de la campana."""
    try:
        return servicio.anular(
            db, tenant_id=current_user["tenant_id"], oferta_id=oferta_id,
            actor_id=current_user["usuario_id"])
    except servicio.ErrorOfertaPlan as error:
        raise _error_negocio(error)
