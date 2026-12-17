"""Carga MANUAL de plan extendido — fórmula pura de ciclos (AISLADO, sin BD).

Cubre `app.utils.planes.calcular_carga_manual_extendida`:
  * caso de referencia (periodo 3, término 2027-03-01, hoy 2026-12-16);
  * último ciclo (sin recargas) y término = hoy;
  * hoy exactamente en un límite (se salta: el límite debe ser ESTRICTAMENTE
    posterior a hoy);
  * término pasado y término más lejano que `periodo_meses * 30` (ValueError);
  * cambio de horario de Chile (los límites son 00:00 de Chile, con su offset);
  * periodos 3, 6 y 12.

SIN BD y SIN red:
    cd backend && ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest \
        tests/test_cargar_plan_extendido_unit.py -q --noconftest
"""
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.utils.planes import (  # noqa: E402
    DIAS_CICLO, calcular_carga_manual_extendida,
)
from app.utils.santiago import (  # noqa: E402
    SANTIAGO, fecha_chile, inicio_del_dia_chile,
)


def test_caso_de_referencia():
    r = calcular_carga_manual_extendida(3, date(2027, 3, 1), date(2026, 12, 16))
    assert r["inicio_calculado"] == date(2026, 12, 1)
    assert r["proxima_recarga"] == datetime(2026, 12, 31, 0, 0, tzinfo=SANTIAGO)
    assert fecha_chile(r["proxima_recarga"]) == date(2026, 12, 31)
    assert r["proxima_recarga"].utcoffset() == timedelta(hours=-3)
    assert r["recargas_pendientes"] == 2


def test_ultimo_ciclo_sin_recargas():
    # 2027-02-01 ya pasó los dos límites (31-12 y 30-01): último ciclo.
    r = calcular_carga_manual_extendida(3, date(2027, 3, 1), date(2027, 2, 1))
    assert r["inicio_calculado"] == date(2026, 12, 1)
    assert r["proxima_recarga"] is None
    assert r["recargas_pendientes"] == 0


def test_termino_hoy_es_valido_y_es_ultimo_ciclo():
    hoy = date(2026, 12, 16)
    r = calcular_carga_manual_extendida(3, hoy, hoy)
    assert r["inicio_calculado"] == hoy - timedelta(days=90)
    assert r["proxima_recarga"] is None
    assert r["recargas_pendientes"] == 0


def test_hoy_exactamente_en_un_limite_no_lo_toma():
    # Límites: 31-12-2026 y 30-01-2027. Hoy = 31-12 -> el primero NO es
    # estrictamente posterior; la próxima recarga es 30-01-2027 (pendiente 1).
    r = calcular_carga_manual_extendida(3, date(2027, 3, 1), date(2026, 12, 31))
    assert r["inicio_calculado"] == date(2026, 12, 1)
    assert fecha_chile(r["proxima_recarga"]) == date(2027, 1, 30)
    assert r["proxima_recarga"] == datetime(2027, 1, 30, 0, 0, tzinfo=SANTIAGO)
    assert r["recargas_pendientes"] == 1


def test_termino_pasado_es_error():
    with pytest.raises(ValueError, match="anterior a hoy"):
        calcular_carga_manual_extendida(3, date(2026, 12, 15), date(2026, 12, 16))


def test_termino_mas_lejano_que_el_periodo_es_error():
    hoy = date(2026, 12, 16)
    # 90 días es el máximo del trimestral (permitido); 91 ya es demasiado.
    maximo = calcular_carga_manual_extendida(
        3, hoy + timedelta(days=90), hoy)
    assert maximo["inicio_calculado"] == hoy
    assert fecha_chile(maximo["proxima_recarga"]) == hoy + timedelta(days=30)
    assert maximo["recargas_pendientes"] == 2

    with pytest.raises(ValueError, match="superar"):
        calcular_carga_manual_extendida(3, hoy + timedelta(days=91), hoy)


def test_cambio_de_horario_de_chile(): 
    # Periodo 6: inicio 2026-01-16; límites 15-02, 17-03, 16-04, 16-05, 15-06.
    # Chile pasa de UTC-3 a UTC-4 el 2026-04-05: el límite de abril ya es -4.
    termino = date(2026, 7, 15)
    r_verano = calcular_carga_manual_extendida(6, termino, date(2026, 1, 20))
    assert r_verano["inicio_calculado"] == date(2026, 1, 16)
    assert r_verano["proxima_recarga"] == datetime(2026, 2, 15, 0, 0, tzinfo=SANTIAGO)
    assert r_verano["proxima_recarga"].utcoffset() == timedelta(hours=-3)
    assert r_verano["recargas_pendientes"] == 5

    r_invierno = calcular_carga_manual_extendida(6, termino, date(2026, 3, 20))
    assert r_invierno["proxima_recarga"] == datetime(2026, 4, 16, 0, 0, tzinfo=SANTIAGO)
    assert r_invierno["proxima_recarga"].utcoffset() == timedelta(hours=-4)
    assert r_invierno["recargas_pendientes"] == 3


@pytest.mark.parametrize("periodo", [3, 6, 12])
def test_periodos_3_6_y_12(periodo):
    hoy = date(2026, 12, 16)
    termino = hoy + timedelta(days=periodo * DIAS_CICLO)
    r = calcular_carga_manual_extendida(periodo, termino, hoy)
    assert r["inicio_calculado"] == hoy
    assert fecha_chile(r["proxima_recarga"]) == hoy + timedelta(days=DIAS_CICLO)
    assert r["proxima_recarga"] == inicio_del_dia_chile(
        hoy + timedelta(days=DIAS_CICLO))
    assert r["recargas_pendientes"] == periodo - 1


def test_periodo_invalido_es_error():
    for periodo in (1, 2, 4, 9, None):
        with pytest.raises(ValueError, match="Periodo inválido"):
            calcular_carga_manual_extendida(periodo, date(2027, 3, 1),
                                            date(2026, 12, 16))


def test_full_sin_recargas_conserva_fechas_y_no_programa_recarga():
    """Full (ilimitado): valida las mismas fechas, pero sin recargas."""
    hoy = date(2026, 12, 16)
    termino = date(2027, 3, 1)
    r = calcular_carga_manual_extendida(3, termino, hoy, sin_recargas=True)
    assert r["inicio_calculado"] == date(2026, 12, 1)
    assert r["proxima_recarga"] is None
    assert r["recargas_pendientes"] is None

    # Las validaciones de fecha siguen siendo las mismas.
    with pytest.raises(ValueError, match="anterior a hoy"):
        calcular_carga_manual_extendida(
            3, date(2026, 12, 15), hoy, sin_recargas=True)
    with pytest.raises(ValueError, match="superar"):
        calcular_carga_manual_extendida(
            3, hoy + timedelta(days=91), hoy, sin_recargas=True)
