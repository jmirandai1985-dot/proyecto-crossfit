"""Limpieza compartida de tenants creados por tests de integración (TEST).

`DELETE FROM tenants` no alcanza porque hay tablas con FK a `tenants` sin
`ON DELETE CASCADE` (`solicitudes_planes`, `notificaciones_enviadas`,
`configuracion_negocio`) y `notificaciones` referencia `usuarios` sin cascada.
Se borran esas filas primero y después el tenant; el resto cae por CASCADE.
"""
from sqlalchemy import text


def borrar_tenant(db, tenant_id: int) -> None:
    """Borra un tenant de prueba y las tablas que bloquean el CASCADE."""
    db.rollback()
    params = {"t": tenant_id}
    db.execute(text(
        "DELETE FROM notificaciones "
        "WHERE alumno_id IN (SELECT id FROM usuarios WHERE tenant_id = :t)"
    ), params)
    db.execute(text(
        "DELETE FROM notificaciones_enviadas "
        "WHERE tenant_id = :t OR alumno_id IN "
        "(SELECT id FROM usuarios WHERE tenant_id = :t)"
    ), params)
    db.execute(text(
        "DELETE FROM solicitudes_planes WHERE tenant_id = :t"
    ), params)
    db.execute(text(
        "DELETE FROM configuracion_negocio WHERE tenant_id = :t"
    ), params)
    # `pagos_eventos` no bloquea (SET NULL), pero se limpia para no dejar
    # filas huérfanas con tenant_id NULL.
    db.execute(text(
        "DELETE FROM pagos_eventos "
        "WHERE tenant_id = :t OR pago_id IN "
        "(SELECT id FROM pagos WHERE tenant_id = :t)"
    ), params)
    db.execute(text("DELETE FROM tenants WHERE id = :t"), params)
    db.commit()
