"""Unitarios de descuento por convenio y filtros de la carga con cobro (sin BD)."""
import sys
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services import carga_con_cobro, descuento_convenio  # noqa: E402


def test_60000_con_50000_cobrado_guarda_16_6667_y_vuelve_a_50000():
    pct = descuento_convenio.porcentaje_desde_precios(60000, 50000)
    assert pct == Decimal("16.6667")
    assert descuento_convenio.porcentaje_mostrado(pct) == 17
    assert descuento_convenio.precio_con_descuento(60000, pct) == 50000

    desglose = descuento_convenio.desglose_convenio(60000, pct)
    assert desglose["precio_lista_clp"] == 60000
    assert desglose["descuento_clp"] == 10000
    assert desglose["precio_final_clp"] == 50000
    assert desglose["descuento_pct_mostrado"] == 17
    assert desglose["descuento_pct"] == 16.6667


def test_redondeo_al_peso_entero_half_up():
    # 999 * 50 % = 499.5 -> 500 (HALF_UP)
    assert descuento_convenio.precio_con_descuento(999, 50) == 500
    # 1000 con 33,3333 % -> 666.667 -> 667
    assert descuento_convenio.precio_con_descuento(1000, Decimal("33.3333")) == 667
    # sin porcentaje devuelve la lista intacta
    assert descuento_convenio.precio_con_descuento(60000, None) == 60000
    assert descuento_convenio.precio_con_descuento(60000, 0) == 60000


def test_valor_cobrado_mayor_que_lista_se_rechaza():
    with pytest.raises(descuento_convenio.DescuentoConvenioInvalido):
        descuento_convenio.porcentaje_desde_precios(60000, 60001)

    plan = SimpleNamespace(precio_clp=60000)
    with pytest.raises(carga_con_cobro.ErrorCargaConCobro) as error:
        carga_con_cobro.validar_valor_cobrado(plan, 70000)
    assert error.value.status_code == 422
    assert error.value.motivo == "cobrado_mayor_que_lista"


def test_cobrado_cero_es_cortesia_con_100_por_ciento():
    desglose = carga_con_cobro.validar_valor_cobrado(
        SimpleNamespace(precio_clp=60000), 0)
    assert desglose["valor_cobrado_clp"] == 0
    assert desglose["descuento_clp"] == 60000
    assert desglose["descuento_pct"] == 100.0
    assert desglose["descuento_pct_decimal"] == Decimal("100.0000")


def test_valor_cobrado_invalido_o_en_plan_sin_precio():
    with pytest.raises(carga_con_cobro.ErrorCargaConCobro) as error:
        carga_con_cobro.validar_valor_cobrado(SimpleNamespace(precio_clp=60000), -1)
    assert error.value.status_code == 422
    with pytest.raises(carga_con_cobro.ErrorCargaConCobro) as error:
        carga_con_cobro.validar_valor_cobrado(SimpleNamespace(precio_clp=0), 0)
    assert error.value.status_code == 400


def test_porcentaje_invalido_fuera_de_rango():
    with pytest.raises(descuento_convenio.DescuentoConvenioInvalido):
        descuento_convenio.normalizar_porcentaje(100.01)
    with pytest.raises(descuento_convenio.DescuentoConvenioInvalido):
        descuento_convenio.normalizar_porcentaje(-1)


def test_porcentaje_de_alumno_tolera_cero_null_y_decimal():
    assert descuento_convenio.porcentaje_de_alumno(
        SimpleNamespace(descuento_convenio_pct=Decimal("16.6667"))) == Decimal("16.6667")
    assert descuento_convenio.porcentaje_de_alumno(
        SimpleNamespace(descuento_convenio_pct=0)) is None
    assert descuento_convenio.porcentaje_de_alumno(
        SimpleNamespace(descuento_convenio_pct=None)) is None
    assert descuento_convenio.porcentaje_de_alumno(SimpleNamespace()) is None


def test_plan_comercial_para_carga_con_cobro_incluye_oculto_pero_no_prueba():
    comercial = SimpleNamespace(
        nombre="Plan Full", precio_clp=60000, es_comercial=True, activo=False)
    assert carga_con_cobro.es_plan_para_carga_con_cobro(comercial) is True

    assert carga_con_cobro.es_plan_para_carga_con_cobro(SimpleNamespace(
        nombre="Pase de regreso", precio_clp=60000, es_comercial=False)) is False
    assert carga_con_cobro.es_plan_para_carga_con_cobro(SimpleNamespace(
        nombre="Prueba", precio_clp=1500, es_comercial=True)) is False
    assert carga_con_cobro.es_plan_para_carga_con_cobro(SimpleNamespace(
        nombre="Plan gratis", precio_clp=0, es_comercial=True)) is False


def test_tuvo_suscripcion_real_excluye_pendiente_y_rechazado():
    assert carga_con_cobro.tuvo_suscripcion_real([
        {"estado": "pendiente"}, {"estado": "rechazado"},
    ]) is False
    assert carga_con_cobro.tuvo_suscripcion_real([
        {"estado": "pendiente"}, {"estado": "vencido"},
    ]) is True
    assert carga_con_cobro.tuvo_suscripcion_real([]) is False


def test_precios_con_convenio_mantiene_la_forma_que_espera_el_front():
    from app.api.v1 import beneficios as beneficios_api

    class _Consulta:
        def __init__(self, planes):
            self.planes = planes

        def filter(self, *args, **kwargs):
            return self

        def all(self):
            return list(self.planes)

    class _Db:
        def __init__(self, planes):
            self.planes = planes

        def query(self, *args):
            return _Consulta(self.planes)

    plan = SimpleNamespace(id=7, precio_clp=60000, tenant_id=1)
    precios = beneficios_api._precios_con_convenio(
        _Db([plan]), 1, Decimal("16.6667"), "7,99")
    assert precios["7"] == {
        "precio_lista_clp": 60000,
        "descuento_pct": 17,
        "descuento_pct_exacto": 16.6667,
        "descuento_clp": 10000,
        "precio_final_clp": 50000,
    }
