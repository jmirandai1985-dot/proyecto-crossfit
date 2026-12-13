"""Pruebas PURAS (sin BD) del editor de tramos de referidos.

Cubren las validaciones de `TramoReferidoCreate` (umbral entero >=1; días gratis
entero >=1; descuento extra 0.01–100; mes gratis sin valor), el `texto_premio`
por tipo (el que se muestra al panel y al alumno) y las reglas PURAS de la
escalera: `umbral_mas_alto` (un solo premio, el más alto), `ventana_efectiva`
(corte por compra anticipada), `texto_escalera` y `advertencias_escalera`.

    cd backend && py -3.12 -m pytest tests/test_tramos_referidos_unit.py -q --noconftest
"""
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.schemas.referidos import TramoReferidoCreate  # noqa: E402
from app.services.tramos_referidos_service import (  # noqa: E402
    DIAS_PREMIO_MES_GRATIS, UMBRAL_CONSUELO, advertencias_escalera,
    decidir_premio, dias_de_extension, es_premio_consuelo, texto_escalera,
    texto_premio, umbral_mas_alto, ventana_efectiva)
from app.models.referidos import TipoPremio  # noqa: E402


# ── Selección del escalón MÁS ALTO (pura, sin BD) ───────────────────────────

def _escalera():
    return [
        {"umbral_referidos": 1, "tipo_premio": "descuento_extra", "valor_premio": 10},
        {"umbral_referidos": 2, "tipo_premio": "dias_gratis", "valor_premio": 7},
        {"umbral_referidos": 3, "tipo_premio": "mes_gratis", "valor_premio": None},
    ]


def test_con_tres_referidos_devuelve_solo_el_escalon_de_tres():
    """Con 3 convertidos y escalera 1/2/3 se paga UN premio: el de 3."""
    tramo = umbral_mas_alto(3, _escalera())
    assert tramo is not None
    assert tramo["umbral_referidos"] == 3


def test_sin_alcanzar_nada_devuelve_none():
    assert umbral_mas_alto(0, _escalera()) is None


def test_si_no_llega_al_siguiente_paga_el_anterior():
    assert umbral_mas_alto(2, _escalera())["umbral_referidos"] == 2


def test_mas_referidos_que_el_tope_paga_el_tope():
    assert umbral_mas_alto(50, _escalera())["umbral_referidos"] == 3


def test_un_tramo_apagado_no_compite():
    escalera = _escalera()
    escalera[2]["activo"] = False
    assert umbral_mas_alto(3, escalera)["umbral_referidos"] == 2


def test_ventana_efectiva_corta_por_compra_anticipada():
    """El día del nuevo inicio pertenece al ciclo siguiente (no se cuenta doble)."""
    from datetime import date

    assert ventana_efectiva(date(2026, 1, 1), date(2026, 1, 31)) == \
        (date(2026, 1, 1), date(2026, 1, 31))
    assert ventana_efectiva(date(2026, 1, 1), date(2026, 1, 31),
                            date(2026, 1, 20)) == \
        (date(2026, 1, 1), date(2026, 1, 20))


def test_texto_escalera_ordena_y_omite_apagados():
    escalera = _escalera()
    escalera[0]["activo"] = False
    assert texto_escalera(escalera) == [
        "2 referidos = 7 días gratis",
        "3 referidos = 1 mes gratis (30 días)",
    ]


def test_advertencias_avisa_escalon_que_premia_menos():
    escalera = [
        {"umbral_referidos": 1, "tipo_premio": "mes_gratis", "valor_premio": None},
        {"umbral_referidos": 2, "tipo_premio": "descuento_extra", "valor_premio": 5},
    ]
    avisos = advertencias_escalera(escalera)
    assert len(avisos) == 1 and "premia menos" in avisos[0]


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


def test_creditos_gratis_ya_no_se_ofrece_al_crear_tramo():
    """El motor no aplica créditos: el tipo se rechaza con un mensaje claro."""
    with pytest.raises(ValidationError) as error:
        TramoReferidoCreate(umbral_referidos=1, tipo_premio="creditos_gratis",
                            valor_premio=5)
    assert "ya no se ofrece" in str(error.value)
    # También sin valor: el rechazo no depende de los campos restantes.
    with pytest.raises(ValidationError):
        TramoReferidoCreate(umbral_referidos=1, tipo_premio="creditos_gratis")


def test_los_tres_tipos_vigentes_siguen_validos():
    assert TramoReferidoCreate(
        umbral_referidos=1, tipo_premio="mes_gratis").valor_premio is None
    assert TramoReferidoCreate(
        umbral_referidos=1, tipo_premio="dias_gratis",
        valor_premio=7).valor_premio == 7
    assert float(TramoReferidoCreate(
        umbral_referidos=1, tipo_premio="descuento_extra",
        valor_premio="12.5").valor_premio) == 12.5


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


# ── Premio de consuelo: un solo premio por ciclo (puro, sin BD) ─────────────

def _escalera_3_y_5():
    """Escalera mínima del producto: 3 = mes gratis, 5 = días gratis."""
    return [
        {"umbral_referidos": 3, "tipo_premio": "mes_gratis", "valor_premio": None},
        {"umbral_referidos": 5, "tipo_premio": "dias_gratis", "valor_premio": 10},
    ]


def test_sin_referidos_no_hay_ningun_premio():
    assert decidir_premio(0, _escalera_3_y_5(), porcentaje_invitador=20) is None


def test_uno_y_dos_referidos_dan_consuelo_con_el_porcentaje_configurado():
    for convertidos in (1, 2):
        decision = decidir_premio(convertidos, _escalera_3_y_5(),
                                  porcentaje_invitador=20)
        assert decision is not None and decision["origen"] == "consuelo"
        assert decision["porcentaje"] == 20
        assert "tramo" not in decision, "el consuelo no trae escalón"


def test_el_consuelo_usa_el_porcentaje_con_decimales():
    decision = decidir_premio(2, _escalera_3_y_5(), porcentaje_invitador=12.5)
    assert decision["origen"] == "consuelo"
    assert decision["porcentaje"] == Decimal("12.5")


def test_tres_referidos_dan_el_premio_de_tramo_y_no_consuelo():
    decision = decidir_premio(3, _escalera_3_y_5(), porcentaje_invitador=20)
    assert decision["origen"] == "tramo"
    assert decision["tramo"]["umbral_referidos"] == 3
    assert "porcentaje" not in decision, "el tramo no trae consuelo"


def test_cinco_referidos_pagan_el_tramo_mas_alto():
    decision = decidir_premio(5, _escalera_3_y_5(), porcentaje_invitador=20)
    assert decision["origen"] == "tramo"
    assert decision["tramo"]["umbral_referidos"] == 5


def test_consuelo_con_porcentaje_cero_no_paga_nada():
    for porcentaje in (0, 0.0, "0.00", None):
        assert decidir_premio(2, _escalera_3_y_5(),
                              porcentaje_invitador=porcentaje) is None


def test_programa_inactivo_no_paga_consuelo_pero_si_tramo():
    """La escalera no cambia; el apagado solo bloquea el consuelo."""
    assert decidir_premio(2, _escalera_3_y_5(), porcentaje_invitador=20,
                          programa_activo=False) is None
    tramo = decidir_premio(3, _escalera_3_y_5(), porcentaje_invitador=20,
                           programa_activo=False)
    assert tramo["origen"] == "tramo"


def test_nunca_dos_premios_en_la_misma_decision():
    """La decisión tiene UNA sola rama: no hay tramo + consuelo juntos."""
    for convertidos in (1, 2, 3, 5):
        decision = decidir_premio(convertidos, _escalera_3_y_5(),
                                  porcentaje_invitador=20)
        claves = set(decision) - {"origen"}
        assert claves in ({"tramo"}, {"porcentaje"}), (
            f"con {convertidos} referidos la decisión trae dos premios: {claves}")


def test_es_premio_consuelo_por_columnas_existentes():
    assert es_premio_consuelo({"tramo_id": None,
                               "umbral_referidos": UMBRAL_CONSUELO}) is True
    # Escalón borrado (tramo_id SET NULL) pero con su umbral congelado: NO es consuelo.
    assert es_premio_consuelo({"tramo_id": None, "umbral_referidos": 3}) is False
    # Premio de tramo normal.
    assert es_premio_consuelo({"tramo_id": 7, "umbral_referidos": 3}) is False
    # Un consuelo con umbral 0 pero con escalón no existe: se descarta.
    assert es_premio_consuelo({"tramo_id": 7, "umbral_referidos": 0}) is False


def test_es_premio_consuelo_acepta_un_orm():
    from types import SimpleNamespace

    premio = SimpleNamespace(tramo_id=None, umbral_referidos=0)
    assert es_premio_consuelo(premio) is True
    premio.tramo_id = 4
    assert es_premio_consuelo(premio) is False


def test_mensaje_de_consuelo_no_dice_que_alcanzo_el_tramo():
    from app.services.tramos_referidos_service import _mensaje_notificacion

    consuelo = {"alumno_nombre": "Ana", "periodo_cumplido": "01/01 - 30/01",
                "referidos_convertidos": 2, "es_consuelo": True,
                "umbral_referidos": 0,
                "premio_texto": "20 % de descuento extra"}
    texto = _mensaje_notificacion(consuelo)
    assert "sin alcanzar el premio mayor" in texto
    assert "alcanzó el tramo" not in texto

    tramo = dict(consuelo, es_consuelo=False, umbral_referidos=3)
    assert "alcanzó el tramo de 3" in _mensaje_notificacion(tramo)
