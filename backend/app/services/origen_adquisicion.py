"""Reglas PURAS del ORIGEN DE ADQUISICIÓN del alumno nuevo (landing pública).

Este módulo no toca la base ni hace I/O: junta las decisiones cerradas del dueño
para que se prueben sin BD ni servidor (`tests/test_origen_adquisicion.py`).

Qué se guarda en `usuarios` (una sola vez al registrarse, inmutable):
  * origen_adquisicion: 'migracion' | 'instagram' | 'facebook' | 'referido' | 'directo'
  * canal_entrada:      'instagram' | 'facebook' | 'directo'  (por dónde llegó el link)
  * campana:            texto corto opcional (ej. promo-diciembre)

Prioridad del ORIGEN (nunca se confía en el cliente):
  invitación de un alumno > código de referido válido > ?origen de la lista blanca
  (instagram / facebook) > 'directo'.
"""
from __future__ import annotations

import re
import threading
import time
from typing import Dict, Optional, Tuple

# Orígenes posibles (incluye 'migracion', que NO es un alumno "nuevo" en los KPIs).
ORIGENES_ADQUISICION: Tuple[str, ...] = (
    "migracion", "instagram", "facebook", "referido", "directo",
)
# Valores que puede traer `?origen` en el link y que cuentan como CANAL de entrada.
CANALES_ENTRADA: Tuple[str, ...] = ("instagram", "facebook", "directo")

# `?origen` sólo se acepta si es de esta lista (si no, cae a 'directo').
ORIGENES_PARAM_VALIDOS = frozenset({"instagram", "facebook"})

# Mensaje NEUTRO e ÚNICO para todos los rechazos de código (no revela si existe,
# de qué box ni por qué falló). Viaja en la respuesta del alta, sin bloquearla.
MENSAJE_CODIGO_NO_APLICADO = (
    "No pudimos aplicar el código. Puedes ingresarlo después en Invita y gana."
)

# `campana`: minúsculas, sólo [a-z0-9_-], 1..60. Si no cumple se IGNORA (NULL).
_PATRON_CAMPANA = re.compile(r"^[a-z0-9_-]{1,60}$")


def normalizar_origen_param(valor: Optional[str]) -> Optional[str]:
    """`?origen=` -> 'instagram' | 'facebook' | None (lista blanca, sin confiar).

    Cualquier otro valor (o vacío) devuelve `None`: el llamador cae a 'directo'.
    """
    limpio = str(valor or "").strip().lower()
    return limpio if limpio in ORIGENES_PARAM_VALIDOS else None


def normalizar_campana(valor: Optional[str]) -> Optional[str]:
    """`?campana=` -> texto válido en minúsculas, o `None` si no cumple el formato.

    Nunca lanza: una campaña rara simplemente se ignora (queda NULL).
    """
    limpio = str(valor or "").strip().lower()
    return limpio if _PATRON_CAMPANA.match(limpio) else None


def resolver_origen(*, hay_invitacion: bool, aplico_codigo: bool,
                    origen_param: Optional[str]) -> str:
    """Origen final del alumno con la prioridad cerrada.

    1. invitación de un alumno -> 'referido';
    2. código de referido válido -> 'referido';
    3. `?origen` de la lista blanca (instagram/facebook) -> ese valor;
    4. si no, 'directo'.
    """
    if hay_invitacion or aplico_codigo:
        return "referido"
    if origen_param in ORIGENES_PARAM_VALIDOS:
        return origen_param
    return "directo"


def resolver_canal_entrada(origen_param: Optional[str]) -> str:
    """Canal por el que llegó el link: `?origen` de la lista blanca, si no 'directo'."""
    return origen_param if origen_param in ORIGENES_PARAM_VALIDOS else "directo"


# ── Rate limit por IP para el alta CON código de referido (anti adivinar) ─────
# slowapi no puede leer el JSON del body al aplicar el límite (sólo ve el
# Request), así que el "más estricto cuando viene codigo_referido" se aplica acá,
# dentro del endpoint, con una ventana deslizante en memoria por IP. Es una capa
# EXTRA sobre el `@limiter.limit(LIMIT_REGISTRO)` general del endpoint.
LIMITE_IP_CODIGO_MAXIMO = 5          # intentos por IP...
LIMITE_IP_CODIGO_VENTANA_S = 600     # ...en 10 minutos


class LimitadorIP:
    """Ventana deslizante por IP, en memoria y con lock (testeable con `ahora`)."""

    def __init__(self, maximo: int, ventana_segundos: float):
        self.maximo = int(maximo)
        self.ventana = float(ventana_segundos)
        self._eventos: Dict[str, list] = {}
        self._lock = threading.Lock()

    def permitir(self, ip: str, ahora: Optional[float] = None) -> bool:
        """True si la IP todavía puede; False si superó `maximo` en la ventana.

        `ahora` se puede inyectar (segundos) para tests deterministas.
        """
        instante = time.monotonic() if ahora is None else float(ahora)
        clave = str(ip or "desconocido")
        piso = instante - self.ventana
        with self._lock:
            vivos = [t for t in self._eventos.get(clave, []) if t > piso]
            if len(vivos) >= self.maximo:
                self._eventos[clave] = vivos
                return False
            vivos.append(instante)
            self._eventos[clave] = vivos
            return True


# Instancia compartida que usa el endpoint (una por proceso).
LIMITADOR_REGISTRO_CON_CODIGO = LimitadorIP(
    LIMITE_IP_CODIGO_MAXIMO, LIMITE_IP_CODIGO_VENTANA_S)

__all__ = [
    "ORIGENES_ADQUISICION",
    "CANALES_ENTRADA",
    "ORIGENES_PARAM_VALIDOS",
    "MENSAJE_CODIGO_NO_APLICADO",
    "LIMITE_IP_CODIGO_MAXIMO",
    "LIMITE_IP_CODIGO_VENTANA_S",
    "LIMITADOR_REGISTRO_CON_CODIGO",
    "LimitadorIP",
    "normalizar_origen_param",
    "normalizar_campana",
    "resolver_origen",
    "resolver_canal_entrada",
]
