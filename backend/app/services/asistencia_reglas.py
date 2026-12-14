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
from datetime import datetime, timedelta
from typing import Optional

from app.utils.santiago import SANTIAGO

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


# ── Ventana del check-in por QR del alumno ───────────────────────────────────
# Reglas PURAS (sin BD ni FastAPI) para poder probar los bordes horarios aislados.
QR_VENTANA_DIA_MIN = 24 * 60


def dias_margen_qr(minutos: int) -> int:
    """Días calendario a cada lado del día actual que hay que consultar.

    La ventana previa (p. ej. 120 min) puede caer en el día calendario anterior
    a la clase (una clase a las 00:30 abre a las 22:30 del día anterior) o, al
    escanear después de medianoche, la clase puede ser del día anterior. Se
    deriva de la constante para que no quede un margen viejo si se amplía.
    """
    minutos = max(0, int(minutos))
    return max(1, (minutos + QR_VENTANA_DIA_MIN - 1) // QR_VENTANA_DIA_MIN)


def texto_ventana_previa(minutos: int) -> str:
    """Texto legible de la ventana previa para el mensaje al alumno."""
    minutos = max(0, int(minutos))
    if minutos > 0 and minutos % 60 == 0:
        horas = minutos // 60
        return "1 hora" if horas == 1 else f"{horas} horas"
    return f"{minutos} minutos"


def en_ventana_qr(clase, ahora, ventana_previa_min: int) -> bool:
    """True si `ahora` cae en `[hora_inicio - ventana_previa_min, hora_fin)`.

    La aritmética es de reloj de pared en America/Santiago (igual que el resto
    del módulo de asistencia): en los dos días de cambio de hora la ventana
    puede diferir 1 h respecto de una ventana de duración absoluta.
    """
    ini = (datetime.combine(clase.fecha, clase.hora_inicio, SANTIAGO)
           - timedelta(minutes=ventana_previa_min))
    fin = datetime.combine(clase.fecha, clase.hora_fin, SANTIAGO)
    return ini <= ahora < fin


def elegir_reserva_qr(en_ventana):
    """Elige UNA reserva entre los candidatos ya filtrados por `en_ventana_qr`.

    Recibe `[(reserva, clase), ...]` y devuelve `(elegida, ids_ambiguos)`:
      * sin candidatos -> `(None, [])`;
      * uno o varios con distinta `hora_inicio` -> el de menor `hora_inicio`
        (orden `(hora_inicio, hora_fin, reserva.id)`), `ids_ambiguos=[]`;
      * empate en la menor `hora_inicio` -> `(None, ids ordenados de los
        empatados)`: dos clases a la misma hora no se adivinan.
    """
    if not en_ventana:
        return None, []
    ordenados = sorted(
        en_ventana,
        key=lambda par: (par[1].hora_inicio, par[1].hora_fin, par[0].id),
    )
    menor_inicio = ordenados[0][1].hora_inicio
    empatadas = [par for par in ordenados if par[1].hora_inicio == menor_inicio]
    if len(empatadas) > 1:
        return None, sorted(par[0].id for par in empatadas)
    return ordenados[0], []
