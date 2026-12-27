"""
Router de Notificaciones para alumnos
"""

from fastapi import APIRouter, Depends, HTTPException, status, Query, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session
from typing import Optional
from datetime import datetime, timezone

from app.db.database import get_db
from app.models.notificacion import Notificacion
from app.models.oferta_plan import TIPO_AVISO_OFERTA
from app.models.usuario import Usuario
from app.core.dependencies import get_current_admin, get_current_user
from app.core.rate_limit import limiter, LIMIT_CRITICO
from app.services.asistencia_service import verificar_token_optout

router = APIRouter()

# Tope de "Borrar todas" en una pasada: el MISMO límite del listado de la campana (50). Así el
# usuario borra exactamente lo que vio y confirmó; si tenía más, repite la acción.
MAX_BORRAR_NOTIFICACIONES = 50


def _vivas(db: Session, alumno_id: int):
    """Query base de las notificaciones VIVAS (soft delete: `eliminada_en IS NULL`)."""
    return db.query(Notificacion).filter(
        Notificacion.alumno_id == alumno_id,
        Notificacion.eliminada_en.is_(None),
    )


def _es_aviso_de_oferta(tipo) -> bool:
    """¿El aviso es el de una OFERTA de plan (`oferta_plan`)?

    El aviso de oferta es el UNICO camino del alumno a su oferta (la hoja de
    ofertas se abre tocándolo) y se borra solo cuando la oferta se paga o se
    anula. "Borrar todas" NUNCA se lo lleva.
    """
    return str(tipo or "").strip().lower() == TIPO_AVISO_OFERTA


def _filas_borrables(db: Session, alumno_id: int) -> list:
    """Las filas que "Borrar todas" tocaría AHORA (mismo orden y tope que el listado).

    Los avisos de oferta se sacan DESPUÉS de cortar la ventana de 50: así el N
    que muestra el panel (lo que devuelve el listado, que sí los incluye, menos
    los de tipo `oferta_plan`) es EXACTAMENTE el N que borra el backend. Si se
    excluyeran antes del LIMIT, el backend contaría filas más viejas que el
    panel no muestra y el 409 por cantidad nunca se resolvería.
    """
    ventana = _vivas(db, alumno_id).order_by(
        Notificacion.created_at.desc()
    ).limit(MAX_BORRAR_NOTIFICACIONES).all()
    return [fila for fila in ventana if not _es_aviso_de_oferta(fila.tipo)]


@router.get("")
def listar_notificaciones(
    alumno_id: Optional[int] = Query(None),
    solo_no_leidas: Optional[bool] = Query(False),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Devuelve las notificaciones de un alumno.

    🔒 SEGURIDAD:
      * ALUMNO: `alumno_id` se deriva del JWT; si pide el de otro → 403.
      * STAFF (coach/admin): puede pedir el de un alumno **de su box**, y sólo
        de su box (N-3). `notificaciones` no tiene `tenant_id` (sigue al
        alumno), así que la pertenencia se valida contra `usuarios.tenant_id`:
        un alumno de otro box → 403 (antes se devolvían sus avisos).
    """
    rol = current_user.get("rol", "")
    if alumno_id is not None:
        if rol in ("coach", "admin", "administrador"):
            # ── N-3: frontera de tenant para el staff ──
            # Mismo criterio de aislamiento que el resto del proyecto: la
            # fuente de verdad de "de qué box es este alumno" es su fila en
            # `usuarios`. Sin esta validación, un staff de otro box leía los
            # avisos de cualquier alumno conociendo su id.
            pertenece_al_box = db.query(Usuario.id).filter(
                Usuario.id == alumno_id,
                Usuario.tenant_id == current_user["tenant_id"],
            ).first()
            if not pertenece_al_box:
                # 403 (no 404): no se confirma si el alumno existe o no.
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Ese alumno no pertenece a este box",
                )
        elif alumno_id != current_user["usuario_id"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No puedes ver las notificaciones de otro alumno",
            )
    else:
        alumno_id = current_user["usuario_id"]

    query = _vivas(db, alumno_id)
    if solo_no_leidas:
        query = query.filter(Notificacion.leida == False)

    notificaciones = query.order_by(
        Notificacion.created_at.desc()
    ).limit(50).all()

    return [
        {
            "id": n.id,
            "alumno_id": n.alumno_id,
            "tipo": n.tipo,
            "mensaje": n.mensaje,
            "leida": n.leida,
            "created_at": n.created_at,
        }
        for n in notificaciones
    ]


@router.put("/{notificacion_id}/leer")
def marcar_como_leida(
    notificacion_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Marca una notificación como leída (solo el dueño)"""
    notif = _vivas(db, current_user["usuario_id"]).filter(
        Notificacion.id == notificacion_id).first()
    if not notif:
        raise HTTPException(
            status_code=404, detail="Notificación no encontrada")

    # 🔒 IDOR: solo el dueño puede marcarla.
    if notif.alumno_id != current_user["usuario_id"]:
        raise HTTPException(
            status_code=403, detail="No puedes marcar notificaciones de otro alumno")

    notif.leida = True
    db.commit()
    return {"status": "ok", "message": "Notificación marcada como leída"}


@router.put("/leer-todas")
def marcar_todas_como_leidas(
    alumno_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Marca todas las notificaciones del alumno autenticado como leídas"""
    # 🔒 SEGURIDAD: alumno_id del token; el query param se ignora.
    alumno_id = current_user["usuario_id"]
    _vivas(db, alumno_id).filter(
        Notificacion.leida == False
    ).update({"leida": True})
    db.commit()
    return {"status": "ok", "message": "Todas las notificaciones marcadas como leídas"}


@router.delete("")
def borrar_todas_las_notificaciones(
    confirmar: int = Query(
        ..., ge=0,
        description="Cantidad de notificaciones que el usuario vio y confirmó borrar"),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """SOFT-DELETE de las notificaciones propias ("Borrar todas").

    El panel de la campana muestra el número N y pide confirmación explícita; el request manda
    `confirmar=N`. Si la cantidad cambió (llegó un aviso nuevo mientras el diálogo estaba
    abierto), responde 409 con `total_actual` y NO borra nada: el usuario ve el número nuevo y
    vuelve a confirmar. Así un "borrar todas" nunca se lleva avisos que el usuario no vio.

    - No se borran filas: se marca `eliminada_en` (el listado y el badge filtran por eso).
    - Los avisos de OFERTA de plan (`oferta_plan`) NO se borran nunca desde acá:
      son el único camino del alumno a su oferta y se borran solos al pagarla o
      al anularla. El panel los muestra, pero no los cuenta en el N que confirma
      (`_filas_borrables` los excluye).
    - Tope: las mismas 50 filas que devuelve el listado; si había más, se repite la acción.
    - Idempotente: con la lista vacía y `confirmar=0` responde 200 con `eliminadas=0`.
    """
    alumno_id = current_user["usuario_id"]
    filas = _filas_borrables(db, alumno_id)

    if confirmar != len(filas):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "mensaje": ("La cantidad de notificaciones cambió; "
                            "revisa el número y confirma de nuevo"),
                "total_actual": len(filas),
            },
        )

    ahora = datetime.now(timezone.utc)
    for fila in filas:
        fila.eliminada_en = ahora
    db.commit()
    return {"status": "ok", "eliminadas": len(filas)}


# ═══════════════════════════════════════════════════════════════════════
# ALERTAS AUTOMÁTICAS DE EMAIL — disparo manual (admin)
# Misma lógica que los jobs del scheduler, para probar/forzar sin esperar la hora.
# ═══════════════════════════════════════════════════════════════════════

@router.post("/enviar-alertas-vencimiento")
def disparar_alertas_vencimiento(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Email 3 - Planes que vencen en 3 días (send_renovacion_plan)."""
    from app.services.alertas_email_service import enviar_alertas_renovacion
    return enviar_alertas_renovacion(db)


@router.post("/enviar-alertas-inactividad")
def disparar_alertas_inactividad(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Email 4 - Alumnos con 7+ días sin asistencia (send_alerta_inactividad)."""
    from app.services.alertas_email_service import enviar_alertas_inactividad
    return enviar_alertas_inactividad(db)


@router.post("/enviar-alertas-urgencia")
def disparar_alertas_urgencia(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Email 5 - Planes que vencen HOY (send_alerta_urgencia_renovacion)."""
    from app.services.alertas_email_service import enviar_alertas_urgencia
    return enviar_alertas_urgencia(db)


@router.post("/enviar-alertas-ultimo-credito")
def disparar_alertas_ultimo_credito(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Alerta de ÚLTIMO crédito: alumnos con 1 crédito y días restantes del mes."""
    from app.services.alertas_email_service import enviar_alertas_ultimo_credito
    return enviar_alertas_ultimo_credito(db)


@router.post("/enviar-alertas-sin-creditos")
def disparar_alertas_sin_creditos(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Alerta de SIN créditos: alumnos con 0 créditos y suscripción activa."""
    from app.services.alertas_email_service import enviar_alertas_sin_creditos
    return enviar_alertas_sin_creditos(db)


# ═════════════════════════════════════════════════════════════════════════════
# OPT-OUT de reactivación (endpoint PÚBLICO, sin JWT)
#   GET /api/v1/notificaciones/reactivacion/optout?token=<token>
# Token HMAC-SHA256 stateless (payload 'alumno_id:reactivacion'), verificado con
# secrets.compare_digest (patrón del proyecto). Responde HTML simple de
# confirmación — no requiere frontend ni login.
# ═════════════════════════════════════════════════════════════════════════════
def _html_optout(ok: bool) -> str:
    # El encabezado de marca es el MISMO que el de los correos (`email_service.encabezado_marca`):
    # el logo del gorila se define una sola vez. La página es HTML público, así que la URL del
    # logo se resuelve igual (`url_frontend`).
    from app.services.email_service import encabezado_marca
    if ok:
        titulo, texto = "Preferencia registrada ✅", (
            "Dejaste de recibir los correos de reactivación. "
            "Si quieres volver a recibirlos, responde cualquiera de nuestros correos "
            "y lo activamos.")
    else:
        titulo, texto = "Link inválido o expirado ❌", (
            "El link que usaste no es válido. Si sigue pasando, "
            "escríbenos y lo resolvemos.")
    return f"""<!DOCTYPE html>
<html><body style="margin:0;padding:0;background:#f4f4f5;font-family:Arial,Helvetica,sans-serif;">
<div style="max-width:480px;margin:40px auto;background:#ffffff;border-radius:12px;padding:32px;text-align:center;border:1px solid #e4e4e7;">
  {encabezado_marca()}
  <h1 style="font-size:20px;color:#09090b;margin:24px 0 12px;">{titulo}</h1>
  <p style="color:#3f3f46;font-size:14px;line-height:1.6;margin:0;">{texto}</p>
</div>
</body></html>"""


@router.get("/reactivacion/optout")
@limiter.limit(LIMIT_CRITICO)
def reactivacion_optout(
    request: Request,
    token: str = Query(..., description="Token HMAC firmado (alumno_id:reactivacion)"),
    db: Session = Depends(get_db),
):
    """Desuscribe al alumno de los correos de reactivación (sin login).

    Idempotente: si se reutiliza el mismo token (o ya estaba dado de baja), solo
    vuelve a confirmar — no rompe ni duplica nada (flag booleano).
    """
    alumno_id = verificar_token_optout(token)
    if alumno_id is None:
        return HTMLResponse(_html_optout(ok=False),
                            status_code=status.HTTP_400_BAD_REQUEST)
    alumno = db.query(Usuario).filter(Usuario.id == alumno_id).first()
    if not alumno:
        return HTMLResponse(_html_optout(ok=False),
                            status_code=status.HTTP_404_NOT_FOUND)
    alumno.acepta_correo_reactivacion = False
    db.commit()
    return HTMLResponse(_html_optout(ok=True))
