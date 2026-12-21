"""Regla de cancelación de una reserva: cuántos minutos antes vuelve la clase.

UNA sola definición para la app y los jobs (`maintenance/`), sin imports de
fastapi ni de `app` (el contenedor de `Dockerfile.jobs` no instala fastapi). La
importan `app/api/v1/reservas.py`, `app/services/reservas_service.py`,
`app/services/historial_alumno_service.py` y
`maintenance/mantenimiento_cloud.py`; el frontend la espeja en
`frontend/src/utils/reglaCancelacion.js`.

Regla (decidida en 2026-12):
  * Hasta 30 minutos antes de la clase, cancelar DEVUELVE la clase al plan. Con
    menos de ese margen la reserva se puede cancelar igual (se libera el cupo),
    pero la clase NO se devuelve y al alumno se le avisa antes.
  * La regla de 30 minutos rige desde el 2026-12-22 00:00 hora de Chile. Todo lo
    cancelado ANTES de esa fecha conserva la regla anterior de 6 horas: el
    historial (`cancelada_tarde`) y el mantenimiento (A.3) la usan para no
    reinterpretar datos ya escritos.
  * La cancelación por SUSPENSIÓN (`app/services/suspensiones_service.py`) no
    usa esta vigencia: siempre trabajó con la ventana de 6 horas (por eso
    `reembolsar_credito_reserva` toma el límite por defecto de 360 minutos).
"""
from datetime import datetime
from zoneinfo import ZoneInfo

TZ_CHILE = ZoneInfo("America/Santiago")

#: Anticipación mínima (en minutos) para que la clase vuelva al plan: regla nueva.
MINUTOS_LIMITE_NUEVO = 30
#: Anticipación mínima de la regla anterior (6 horas): la que conserva lo ya cancelado.
MINUTOS_LIMITE_ANTERIOR = 360
#: Desde cuándo rige la regla de 30 minutos: 2026-12-22 00:00 hora de Chile.
VIGENCIA_REGLA_NUEVA = datetime(2026, 12, 22, 0, 0, tzinfo=TZ_CHILE)


def minutos_limite(momento) -> int:
    """Minutos de anticipación mínima que le corresponden a una cancelación de `momento`.

    * 30 minutos si la cancelación es de la vigencia nueva en adelante
      (`momento >= VIGENCIA_REGLA_NUEVA`, 2026-12-22 00:00 hora de Chile);
    * 360 minutos (6 horas) si es anterior: lo ya cancelado NO se reinterpreta.

    `momento` puede venir sin zona horaria (se asume hora de Chile: es el reloj
    con el que se decide esta regla) o `None` (sin dato se devuelve la regla
    anterior: la opción conservadora es no cambiar lo que ya pasó).
    """
    if momento is None:
        return MINUTOS_LIMITE_ANTERIOR
    if momento.tzinfo is None:
        momento = momento.replace(tzinfo=TZ_CHILE)
    return (MINUTOS_LIMITE_NUEVO if momento >= VIGENCIA_REGLA_NUEVA
            else MINUTOS_LIMITE_ANTERIOR)
