"""
Endpoints de los PLANES DIFERIDOS ("paga despues"): la deuda del alumno.

| Metodo | Ruta | Quien | Que hace |
|---|---|---|---|
| GET  | `/pagos-diferidos/mio` | alumno (token) | su deuda abierta o `null` |
| POST | `/pagos-diferidos/mio/aviso-visto` | alumno (token) | el pop-up ya se mostro hoy |
| POST | `/pagos-diferidos/mio/pagar-con-tarjeta` | alumno (token) | `Pago` + `init_point` de Mercado Pago |
| POST | `/pagos-diferidos/mio/comprobante` | alumno (token) | sube el comprobante privado (`en_revision`) |
| GET  | `/pagos-diferidos` | admin | deudas abiertas del box (vencidas primero) |
| GET  | `/pagos-diferidos/resumen` | admin | `{cantidad, total_clp, vencidos, vence_hoy}` (tarjeta del inicio) |
| GET  | `/pagos-diferidos/{id}/voucher` | admin | comprobante con autenticacion |
| PUT  | `/pagos-diferidos/{id}/aprobar` | admin | cierra la deuda: `Pago` + ingreso + correo |
| PUT  | `/pagos-diferidos/{id}/rechazar` | admin | vuelve a `pendiente` con el motivo |

🔒 SEGURIDAD: `tenant_id` y el usuario salen SIEMPRE del JWT (nunca del body).
Las rutas del alumno solo miran la deuda del propio alumno (el id no viaja en
la URL: se resuelve por `usuario_id` del token), y las del admin exigen el
mismo guard que el resto de los endpoints del panel (`get_current_admin`).
"""
import logging
from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_admin, get_current_user
from app.core.documentos_privados import respuesta_documento
from app.core.rate_limit import LIMIT_CRITICO, limiter
from app.db.database import get_db
from app.services import mercadopago_cliente as mp
from app.services import pagos_diferidos as servicio

logger = logging.getLogger(__name__)

router = APIRouter()


# ── Bodies ───────────────────────────────────────────────────────────────────
class ComprobanteIn(BaseModel):
    """URL privada del comprobante (la que devuelve `POST /upload/voucher`)."""
    voucher_url: str = Field(..., min_length=1, max_length=500)


class RechazoIn(BaseModel):
    """Motivo opcional del rechazo (lo ve el alumno en la app)."""
    comentario: Optional[str] = Field(None, max_length=500)


# ── Traduccion de errores ────────────────────────────────────────────────────
def _error_negocio(error: servicio.ErrorPagoDiferido) -> HTTPException:
    return HTTPException(status_code=error.status_code, detail=error.detalle)


def _pago_online_no_disponible(error: mp.PagoOnlineNoDisponible) -> HTTPException:
    """503 con un mensaje accionable (mismo texto que el pago de membresia)."""
    logger.info("Pago diferido: pasarela no disponible (%s)", error.motivo)
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=("El pago online no está disponible en este momento. "
                "Puedes pagar por transferencia."),
    )


# ── Alumno ───────────────────────────────────────────────────────────────────
@router.get("/mio")
def mi_pago_diferido(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """La deuda abierta del alumno del token (o `null` si no tiene)."""
    return servicio.mi_deuda(
        db, tenant_id=current_user["tenant_id"],
        alumno_id=current_user["usuario_id"])


@router.post("/mio/aviso-visto")
@limiter.limit(LIMIT_CRITICO)
def marcar_aviso_visto(
    request: Request,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """El alumno cerro el pop-up: no se le vuelve a mostrar hoy."""
    return servicio.marcar_aviso_visto(
        db, tenant_id=current_user["tenant_id"],
        alumno_id=current_user["usuario_id"])


@router.post("/mio/pagar-con-tarjeta")
@limiter.limit(LIMIT_CRITICO)
def pagar_con_tarjeta(
    request: Request,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Abre el checkout de Mercado Pago por el saldo de la deuda.

    El monto lo pone el servidor (el de la deuda): el body no manda plata.
    """
    try:
        return servicio.pagar_con_tarjeta(db, current_user=current_user)
    except mp.PagoOnlineNoDisponible as error:
        raise _pago_online_no_disponible(error)
    except servicio.ErrorPagoDiferido as error:
        raise _error_negocio(error)


@router.post("/mio/comprobante")
@limiter.limit(LIMIT_CRITICO)
def subir_comprobante(
    request: Request,
    data: ComprobanteIn,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """El alumno sube el comprobante de transferencia (deuda -> `en_revision`)."""
    try:
        return servicio.subir_comprobante(
            db, current_user=current_user, voucher_url=data.voucher_url)
    except servicio.ErrorPagoDiferido as error:
        raise _error_negocio(error)


# ── Administrador ────────────────────────────────────────────────────────────
@router.get("")
def listar_pagos_diferidos(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Deudas abiertas del box (las vencidas primero), para el panel."""
    return servicio.listar_abiertas(db, tenant_id=current_user["tenant_id"])


@router.get("/resumen")
def resumen_pagos_diferidos(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """`{cantidad, total_clp, vencidos, vence_hoy}` para la tarjeta del inicio del admin."""
    return servicio.resumen(db, tenant_id=current_user["tenant_id"])


@router.get("/{deuda_id}/voucher")
def descargar_voucher_diferido(
    deuda_id: int,
    inline: bool = False,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Sirve el comprobante de la deuda (solo admin del box, autenticado).

    Mismo patron que `GET /solicitudes/{id}/voucher`: el archivo vive en el
    almacenamiento privado (`/privado/vouchers/...`) y se sirve por streaming
    con `Content-Disposition` (`?inline=1` para previsualizar).
    """
    deuda = servicio.deuda_por_id(
        db, tenant_id=current_user["tenant_id"], deuda_id=deuda_id)
    if deuda is None:
        raise HTTPException(status_code=404, detail="Deuda no encontrada")
    if not deuda.voucher_url:
        raise HTTPException(status_code=404, detail="Sin comprobante disponible")
    return respuesta_documento(deuda.voucher_url, "voucher", inline)


@router.put("/{deuda_id}/aprobar")
@limiter.limit(LIMIT_CRITICO)
def aprobar_pago_diferido(
    request: Request,
    deuda_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Aprueba el comprobante: la deuda queda `pagado` y se registra el ingreso.

    Idempotente: aprobar dos veces no duplica el `Pago` ni la transaccion.
    """
    try:
        return servicio.aprobar(
            db, tenant_id=current_user["tenant_id"], deuda_id=deuda_id,
            actor_id=current_user["usuario_id"])
    except servicio.ErrorPagoDiferido as error:
        raise _error_negocio(error)


@router.put("/{deuda_id}/rechazar")
@limiter.limit(LIMIT_CRITICO)
def rechazar_pago_diferido(
    request: Request,
    deuda_id: int,
    data: Optional[RechazoIn] = Body(default=None),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Rechaza el comprobante: vuelve a `pendiente` con el motivo (opcional)."""
    try:
        return servicio.rechazar(
            db, tenant_id=current_user["tenant_id"], deuda_id=deuda_id,
            actor_id=current_user["usuario_id"],
            comentario=(data.comentario if data is not None else None))
    except servicio.ErrorPagoDiferido as error:
        raise _error_negocio(error)

