"""Los webhooks de Mercado Pago tienen su PROPIO límite, más alto (hallazgo #27).

Los avisos de MP no son tráfico de usuario: llegan desde las IPs de Mercado Pago,
reintentan cada 15 min y, en una campaña de cobros recurrentes, pueden ser decenas
en segundos desde la misma IP. Con `LIMIT_CRITICO` (30/min) el endpoint respondía
429 y el aviso no se aplicaba hasta la reconciliación del día siguiente.

Qué fija este archivo (sin red y sin base):
  1. `LIMIT_WEBHOOK_MP` existe, es más alto que `LIMIT_CRITICO` y se cuenta por minuto;
  2. los DOS endpoints de webhook de MP lo usan;
  3. los demás endpoints de pagos conservan `LIMIT_CRITICO` (el límite general no
     se relajó).

Correr (aislado, sin servidor ni suite completa):
    cd backend && py -3.12 -m pytest tests/test_rate_limit_webhook_mp.py -q --noconftest
"""
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import mp_webhook as api_mp     # noqa: E402
from app.api.v1 import pagos as api_pagos       # noqa: E402
from app.core import rate_limit                 # noqa: E402


def _por_minuto(limite: str) -> int:
    """`'300/minute'` -> 300 (falla si la unidad no es por minuto)."""
    cantidad, _, unidad = limite.partition("/")
    assert unidad == "minute", f"se esperaba un límite por minuto, no {limite!r}"
    return int(cantidad)


def _decoradores(fuente: str, funcion: str):
    """Los decoradores (`@...`) que están justo encima de `def <funcion>(`."""
    lineas = fuente.splitlines()
    for indice, linea in enumerate(lineas):
        if linea.strip().startswith(f"def {funcion}("):
            encontrados = []
            for previa in reversed(lineas[:indice]):
                texto = previa.strip()
                if texto.startswith("@"):
                    encontrados.append(texto)
                elif not texto:
                    continue
                else:
                    break
            return encontrados
    raise AssertionError(f"no se encontró `def {funcion}(` en el módulo")


def _fuente(modulo) -> str:
    return Path(modulo.__file__).read_text(encoding="utf-8")


def test_el_limite_del_webhook_es_propio_y_mas_alto():
    assert rate_limit.LIMIT_WEBHOOK_MP == "300/minute"
    assert _por_minuto(rate_limit.LIMIT_WEBHOOK_MP) > _por_minuto(
        rate_limit.LIMIT_CRITICO)
    assert rate_limit.LIMIT_WEBHOOK_MP != rate_limit.LIMIT_CRITICO


def test_los_dos_webhooks_de_mp_usan_el_limite_propio():
    assert "@limiter.limit(LIMIT_WEBHOOK_MP)" in _decoradores(
        _fuente(api_mp), "webhook_suscripciones")
    assert "@limiter.limit(LIMIT_WEBHOOK_MP)" in _decoradores(
        _fuente(api_pagos), "webhook_mercadopago")


def test_los_demas_endpoints_conservan_el_limite_critico():
    """Regresión del hallazgo: el límite general NO se toca."""
    fuente = _fuente(api_pagos)
    for funcion in ("pagar_membresia", "suscribirse_con_mercadopago",
                    "pagar_bazar"):
        assert "@limiter.limit(LIMIT_CRITICO)" in _decoradores(fuente, funcion), (
            f"{funcion} tiene que seguir con LIMIT_CRITICO")
        assert "@limiter.limit(LIMIT_WEBHOOK_MP)" not in _decoradores(
            fuente, funcion), f"{funcion} no es un webhook: no lleva el límite alto"


def test_el_limite_critico_sigue_siendo_el_de_siempre():
    assert rate_limit.LIMIT_CRITICO == "30/minute"
