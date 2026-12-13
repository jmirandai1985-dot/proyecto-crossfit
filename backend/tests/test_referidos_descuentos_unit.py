"""
Descuentos de REFERIDOS (Fase 3b) — tests AISLADOS, sin BD y sin red.

Qué se prueba
-------------
  * `calcular_descuento_clp`: la MISMA aritmética de `beneficios_service`
    (`round(precio * % / 100)`), con porcentajes enteros y con 2 decimales.
  * Los bordes que no pueden llegar a la BD: precio no positivo / no entero y
    porcentaje fuera de 0..100. Un descuento mal calculado es dinero mal cobrado.

La conversión real, el crédito del invitador y los montos cobrados se prueban
contra la rama TEST en `test_referidos_descuentos.py`.

    cd backend && py -3.12 -m pytest tests/test_referidos_descuentos_unit.py -q
"""
from decimal import Decimal
from pathlib import Path

import pytest

from app.models.referidos import MotorPremios
from app.services import referidos_service as rs


@pytest.mark.parametrize("precio,porcentaje,esperado", [
    (50000, 10, 5000),
    (50000, Decimal("15.00"), 7500),
    (50000, Decimal("5.50"), 2750),
    (50000, 0, 0),
    (50000, 100, 50000),
    # Redondeo al peso (sin centavos): 33.333 * 10% = 3.333,3 -> 3.333.
    (33333, 10, 3333),
    (33337, 10, 3334),
    (19990, Decimal("12.50"), 2499),   # 2.498,75 -> 2.499
])
def test_calcular_descuento_clp(precio, porcentaje, esperado):
    assert rs.calcular_descuento_clp(precio, porcentaje) == esperado


@pytest.mark.parametrize("precio", [0, -1, None, True, 1000.5, "50000"])
def test_calcular_descuento_rechaza_precio_invalido(precio):
    """Un plan gratis (Prueba) nunca entra: no hay precio sobre el que descontar."""
    with pytest.raises(ValueError):
        rs.calcular_descuento_clp(precio, 10)


@pytest.mark.parametrize("porcentaje", [-0.01, -1, 100.01, 101])
def test_calcular_descuento_rechaza_porcentaje_fuera_de_rango(porcentaje):
    with pytest.raises(ValueError):
        rs.calcular_descuento_clp(50000, porcentaje)


def test_cien_por_ciento_deja_el_plan_en_cero():
    """El máximo permitido no genera un precio negativo."""
    descuento = rs.calcular_descuento_clp(44000, 100)
    assert descuento == 44000
    assert 44000 - descuento == 0


# ── Gate del pago inmediato al invitador (motor de tramos) ──────────────────

@pytest.mark.parametrize("motor", ["tramos", MotorPremios.tramos])
def test_con_motor_tramos_el_invitador_no_cobra_en_la_compra(motor):
    """El premio del invitador se evalúa al cerrar SU ciclo, no por referido."""
    assert rs.paga_credito_inmediato(motor) is False


@pytest.mark.parametrize("motor", ["promociones", MotorPremios.promociones,
                                   None, ""])
def test_el_motor_viejo_conserva_el_credito_inmediato(motor):
    """Un box sin motor (fila vieja) no cambia de comportamiento."""
    assert rs.paga_credito_inmediato(motor) is True


def test_el_gate_esta_en_confirmar_compra_y_el_descuento_del_invitado_sigue():
    """Guard de fuente: sólo se apaga el crédito del invitador.

    El descuento del invitado y la conversión del referido NO dependen del
    motor: quitarlos sería romper la otra mitad de la regla.
    """
    fuente = (Path(__file__).resolve().parents[1]
              / "app/services/referidos_service.py").read_text(encoding="utf-8")
    assert "paga_credito_inmediato(config.motor_premios)" in fuente
    assert "referido.estado = EstadoReferido.convertido" in fuente
    assert "referido.descuento_aplicado_invitado = Decimal(descuento)" in fuente
