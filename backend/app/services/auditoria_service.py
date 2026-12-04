"""
Servicio de Auditoría
Proporciona funciones para registrar acciones en el sistema
"""
import logging
from sqlalchemy.orm import Session
from typing import Optional

from app.models.auditoria import Auditoria

logger = logging.getLogger(__name__)


def registrar_auditoria(
    db: Session,
    tenant_id: int,
    usuario_id: Optional[int],
    accion: str,
    entidad: str,
    entidad_id: Optional[int] = None,
    detalle: Optional[dict] = None
) -> Optional[Auditoria]:
    """
    Registra una acción en la auditoría.

    La auditoría es SECUNDARIA: si su INSERT/commit falla (columna faltante,
    constraint, FK, timeout…), la respuesta del endpoint NO se cae. El error se
    registra con `logger.warning` y la función devuelve `None`. Sin esto, la baja
    de un alumno (o un alta / una edición) devolvía 500 DESPUÉS de haber
    commiteado el cambio real: el panel mostraba un error sobre algo que sí se
    había aplicado.

    El INSERT vive en un SAVEPOINT (`db.begin_nested()`): si falla, se revierte
    SÓLO la auditoría. NUNCA se hace `db.rollback()` de la sesión completa, porque
    eso descartaría los cambios que el endpoint llamador todavía no commiteó.

    Args:
        db: Sesión de base de datos
        tenant_id: ID del tenant
        usuario_id: ID del usuario que realizó la acción
        accion: Tipo de acción (CREATE, UPDATE, DELETE, LOGIN)
        entidad: Nombre de la entidad afectada (ej: reserva, clase, pedido)
        entidad_id: ID de la entidad afectada (opcional)
        detalle: Detalles adicionales en formato dict (opcional)

    Returns:
        Registro de auditoría creado, o `None` si no se pudo auditar.
    """
    savepoint = None
    try:
        registro = Auditoria(
            tenant_id=tenant_id,
            usuario_id=usuario_id,
            accion=accion,
            entidad=entidad,
            entidad_id=entidad_id,
            detalle=detalle
        )

        # SAVEPOINT: el INSERT se ejecuta DENTRO del savepoint (`db.flush()` lo manda
        # a la base ahí adentro, no en el commit). Si la tabla/columna no existe o una
        # constraint lo rechaza, el error queda contenido en el savepoint.
        savepoint = db.begin_nested()
        db.add(registro)
        db.flush()
        savepoint.commit()      # libera el savepoint; la fila sigue en la transacción
        savepoint = None        # ya liberado: no hay nada que revertir si el commit falla

        db.commit()             # confirma la transacción completa (auditoría + lo pendiente)
        db.refresh(registro)

        return registro
    except Exception as e:                    # noqa: BLE001 — la auditoría NUNCA corta
        logger.warning(
            "No se pudo registrar la auditoría (accion=%s, entidad=%s, "
            "entidad_id=%s): %s", accion, entidad, entidad_id, e)
        # OJO: acá NO va `db.rollback()`. La versión anterior lo hacía y descartaba
        # los cambios pendientes del endpoint que nos llamó (un UPDATE/alta todavía
        # sin commitear). Se revierte únicamente el savepoint de la auditoría.
        if savepoint is not None:
            try:
                savepoint.rollback()
            except Exception as exc:          # noqa: BLE001 — el rollback tampoco rompe
                logger.warning(
                    "No se pudo revertir el savepoint de la auditoría: %s", exc)
        return None
