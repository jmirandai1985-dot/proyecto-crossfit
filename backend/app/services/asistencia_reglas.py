"""Reglas PURAS de la asistencia (sin BD), compartidas y testeables aisladas.

Hoy las usa el endpoint de deshacer marca (`POST /asistencia/reservas/{id}/desmarcar`)
para decidir si una asistencia se puede revertir. Viven acá, y no dentro del router,
para poder probarlas sin levantar FastAPI ni tocar Postgres.

Regla de negocio (decisión 2026-12)
-----------------------------------
El admin puede deshacer SOLO una marca MANUAL hecha por el staff y SOLO el mismo día
de la clase (Chile). Una asistencia registrada por el alumno escaneando el QR
(`qr_alumno`) NO se deshace desde el panel: el QR es la evidencia del alumno y
revertirla desde el box abriría una discusión de asistencia. La presencia sin cargo
del walk-in (`sin_cargo`) tampoco se deshace por acá: esa reserva se creó ya presente
y quitarla dejaría una reserva con aforo cobrado (se gestiona desde Reservas).
"""
from typing import Optional

VIA_QR = "qr_alumno"
VIA_SIN_CARGO = "sin_cargo"
# Vías que escriben el panel/coach al marcar a mano. `batch` es el Confirmar del
# panel (histórico); `admin`/`coach` es el PUT de una reserva.
VIAS_MANUALES = frozenset({"admin", "coach", "batch"})

ROLES_ADMIN = frozenset({"admin", "administrador"})


def puede_desmarcar(*, via: Optional[str], es_hoy: bool, rol: Optional[str]) -> tuple[bool, str]:
    """¿Se puede deshacer esta marca? Devuelve `(permitido, motivo)`.

    El orden importa para el mensaje que ve el admin: primero el rol, después la
    ventana del día y al final la vía de la marca.
    """
    if (rol or "") not in ROLES_ADMIN:
        return False, "Solo un administrador puede deshacer una asistencia."
    if not es_hoy:
        return False, ("La asistencia solo se puede deshacer el mismo día de la clase "
                       "(hasta las 23:59 hora de Chile).")
    if via == VIA_QR:
        return False, ("La asistencia registrada por el QR del alumno no se puede "
                       "deshacer desde el panel.")
    if via == VIA_SIN_CARGO:
        return False, ("La presencia sin reserva se gestiona desde Reservas; "
                       "no se deshace desde Asistencia.")
    if via not in VIAS_MANUALES:
        return False, ("Solo se puede deshacer una asistencia marcada a mano por el "
                       "admin o el coach.")
    return True, ""


def via_es_manual(via: Optional[str]) -> bool:
    """True si la vía corresponde a una marca manual del staff."""
    return via in VIAS_MANUALES


def etiqueta_via(via: Optional[str]) -> str:
    """Texto corto de la vía para la UI (sin exponer el valor crudo)."""
    if via == VIA_QR:
        return "QR"
    if via == "coach":
        return "coach"
    if via in ("admin", "batch"):
        return "admin"
    if via == VIA_SIN_CARGO:
        return "sin cargo"
    return "manual"
