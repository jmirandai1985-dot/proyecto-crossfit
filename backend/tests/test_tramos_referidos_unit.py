"""Pruebas PURAS (sin BD) del editor de tramos de referidos.

Cubren las validaciones de `TramoReferidoCreate` (umbral entero >=1; días gratis
entero >=1; descuento extra 0.01–100; mes gratis sin valor) y el `texto_premio`
por tipo (el que se muestra al panel y al alumno).

    cd backend && py -3.12 -m pytest tests/test_tramos_referidos_unit.py -q --noconftest
"""
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.schemas.referidos import TramoReferidoCreate  # noqa: E402
from app.services.promociones_referidos_service import (  # noqa: E402
    DIAS_PREMIO_MES_GRATIS, dias_de_extension, texto_premio)
from app.models.referidos import TipoPremio  # noqa: E402


# ── Validaciones de creación ────────────────────────────────────────────────

def test_umbral_debe_ser_entero_mayor_o_igual_a_1():
    assert TramoReferidoCreate(umbral_referidos=3, tipo_premio="mes_gratis").umbral_referidos == 3
    for malo in (0, -1):
        with pytest.raises(ValidationError):
            TramoReferidoCreate(umbral_referidos=malo, tipo_premio="mes_gratis")
    with pytest.raises(ValidationError):
        TramoReferidoCreate(umbral_referidos=1.5, tipo_premio="mes_gratis")


def test_mes_gratis_no_lleva_valor():
    tramo = TramoReferidoCreate(umbral_referidos=3, tipo_premio="mes_gratis",
                                valor_premio=50)
    assert tramo.valor_premio is None


def test_dias_gratis_debe_ser_entero_mayor_que_0():
    assert TramoReferidoCreate(umbral_referidos=2, tipo_premio="dias_gratis",
                               valor_premio=15).valor_premio == 15
    for malo in (0, 1.5):
        with pytest.raises(ValidationError):
            TramoReferidoCreate(umbral_referidos=2, tipo_premio="dias_gratis",
                                valor_premio=malo)


def test_descuento_extra_entre_0_01_y_100():
    assert float(TramoReferidoCreate(umbral_referidos=1, tipo_premio="descuento_extra",
                                     valor_premio=0.01).valor_premio) == 0.01
    assert float(TramoReferidoCreate(umbral_referidos=1, tipo_premio="descuento_extra",
                                     valor_premio=100).valor_premio) == 100
    for malo in (0, 101, 0.001):
        with pytest.raises(ValidationError):
            TramoReferidoCreate(umbral_referidos=1, tipo_premio="descuento_extra",
                                valor_premio=malo)


# ── Texto del premio por tipo ───────────────────────────────────────────────

def test_texto_premio_por_tipo():
    assert texto_premio(TipoPremio.mes_gratis) == \
        f"1 mes gratis ({DIAS_PREMIO_MES_GRATIS} días)"
    assert texto_premio("dias_gratis", 15) == "15 días gratis"
    assert texto_premio("dias_gratis", 1) == "1 día gratis"
    assert texto_premio("descuento_extra", 20) == "20 % de descuento extra"


def test_dias_de_extension():
    assert dias_de_extension(TipoPremio.mes_gratis) == DIAS_PREMIO_MES_GRATIS
    assert dias_de_extension("dias_gratis", 15) == 15
    with pytest.raises(ValueError):
        dias_de_extension("dias_gratis", 0)
    with pytest.raises(ValueError):
        dias_de_extension("descuento_extra", 20)
