"""Clases extra por mes de una suscripción — aritmética pura (AISLADO, sin BD).

Cubre la regla de la migración 112 SIN base de datos ni red:
  * `calcular_recarga_ciclo` con y sin extra (cupo efectivo = plan + extra),
    con reservas ya hechas para el ciclo nuevo, sin acumular entre ciclos,
    en la última recarga y en un plan ilimitado (sin cupo: no recarga);
  * el extra que BAJA o se quita no le quita clases al ciclo actual (el saldo
    de ahora no cambia) y sólo la próxima recarga usa el cupo más chico;
  * el delta inmediato al SUBIR el extra (de a a b suma b - a a disponibles);
  * validación de rango (entero 0..20);
  * no herencia: toda suscripción nueva (normal, extendida o ilimitada) nace
    con `clases_extra_mes = 0` (`datos_suscripcion_plan`).

Sin BD y sin red (desde backend):
    ENVIRONMENT=test py -3.12 -m pytest tests/test_clases_extra_mes_unit.py -q --noconftest
"""
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.utils.planes import (  # noqa: E402
    aplicar_extra_a_disponibles, calcular_recarga_ciclo,
    clases_extra_a_sumar, cupo_efectivo_mes, datos_suscripcion_plan,
    validar_clases_extra_mes,
)
from app.utils.santiago import SANTIAGO, fin_de_plan_chile  # noqa: E402

INICIO = datetime(2026, 1, 1, 0, 0, tzinfo=SANTIAGO)
EXPIRA = fin_de_plan_chile(INICIO, 90)        # 2026-04-01 23:59:59 Chile
PROX1 = datetime(2026, 1, 31, 0, 0, tzinfo=SANTIAGO)
AHORA1 = PROX1 + timedelta(minutes=5)


def _recarga(**over):
    base = dict(proxima_recarga=PROX1, recargas_pendientes=2,
                fecha_expiracion=EXPIRA, ahora=AHORA1,
                creditos_totales=12, reservadas_en_ciclo=0,
                clases_extra_mes=0)
    base.update(over)
    return calcular_recarga_ciclo(**base)


def _plan_ext(periodo=3, creditos=12, ilimitado=False):
    return SimpleNamespace(
        periodo_meses=periodo, creditos=creditos, es_ilimitado=ilimitado,
        duracion_dias=periodo * 30,
    )


# ── Recarga mensual: cupo efectivo (plan + extra) ────────────────────────────
def test_recarga_sin_extra_es_el_cupo_del_plan_menos_reservas():
    assert _recarga()["creditos_disponibles"] == 12
    assert _recarga(reservadas_en_ciclo=3)["creditos_disponibles"] == 9


def test_recarga_con_extra_suma_el_cupo_efectivo():
    r = _recarga(clases_extra_mes=4)
    assert r["recargar"] is True
    assert r["creditos_disponibles"] == 16          # 12 + 4
    assert cupo_efectivo_mes(12, 4) == 16


def test_recarga_con_extra_y_reservas_ya_hechas_descuenta_del_cupo_efectivo():
    r = _recarga(clases_extra_mes=4, reservadas_en_ciclo=3)
    assert r["creditos_disponibles"] == 13          # 16 - 3
    # Nunca negativo aunque haya más reservas que cupo.
    r2 = _recarga(clases_extra_mes=4, reservadas_en_ciclo=40)
    assert r2["creditos_disponibles"] == 0


def test_recarga_no_acumula_entre_ciclos():
    primera = _recarga(clases_extra_mes=4)
    assert primera["creditos_disponibles"] == 16
    segunda = _recarga(
        clases_extra_mes=4,
        proxima_recarga=primera["proxima_recarga"],
        recargas_pendientes=primera["recargas_pendientes"],
        ahora=primera["proxima_recarga"] + timedelta(days=1),
    )
    assert segunda["recargar"] is True
    assert segunda["creditos_disponibles"] == 16    # no 32: no acumula


def test_ultima_recarga_con_extra_deja_pendientes_en_cero():
    r = _recarga(clases_extra_mes=4, recargas_pendientes=1)
    assert r["recargar"] is True
    assert r["recargas_pendientes"] == 0
    assert r["creditos_disponibles"] == 16
    despues = _recarga(
        clases_extra_mes=4, recargas_pendientes=0,
        proxima_recarga=r["proxima_recarga"],
        ahora=r["proxima_recarga"] + timedelta(minutes=1),
    )
    assert despues["recargar"] is False


def test_plan_ilimitado_no_recarga_ni_aplica_extra():
    # creditos_totales NULL = ilimitado: no hay ciclo que recargar.
    assert _recarga(creditos_totales=None)["recargar"] is False
    assert _recarga(creditos_totales=None,
                    clases_extra_mes=4)["recargar"] is False


# ── El extra que baja/quita NO quita clases del ciclo actual ─────────────────
def test_bajar_o_quitar_el_extra_no_quita_clases_del_ciclo_actual():
    # Saldo actual 14 (10 disponibles + 4 extra): bajar a 2 o a 0 no resta.
    assert aplicar_extra_a_disponibles(14, 4, 2) == 14
    assert aplicar_extra_a_disponibles(14, 4, 0) == 14
    assert clases_extra_a_sumar(4, 2) == 0
    assert clases_extra_a_sumar(4, 0) == 0


def test_la_proxima_recarga_ya_no_incluye_el_extra_bajado():
    # Baja de 4 a 2: el ciclo actual conserva 14, el siguiente carga 12 + 2.
    assert aplicar_extra_a_disponibles(14, 4, 2) == 14
    r = _recarga(clases_extra_mes=2)
    assert r["creditos_disponibles"] == 14           # 12 + 2
    # Quitado (0): el ciclo siguiente carga sólo el plan.
    assert _recarga(clases_extra_mes=0)["creditos_disponibles"] == 12


# ── Delta inmediato al SUBIR el extra ────────────────────────────────────────
def test_subir_el_extra_suma_la_diferencia_a_los_disponibles():
    assert clases_extra_a_sumar(0, 4) == 4
    assert clases_extra_a_sumar(4, 6) == 2
    assert aplicar_extra_a_disponibles(10, 0, 4) == 14   # 10 disponibles + 4
    assert aplicar_extra_a_disponibles(14, 4, 6) == 16
    # Saldo inexistente (ilimitado) se queda en None.
    assert aplicar_extra_a_disponibles(None, 0, 4) is None


# ── Validación de rango (0..20, entero) ──────────────────────────────────────
def test_rango_del_extra_acepta_enteros_de_0_a_20():
    for valor in (0, 1, 4, 20):
        assert validar_clases_extra_mes(valor) == valor


@pytest.mark.parametrize("valor", [-1, 21, 100, 4.5, True, False, None, "x", []])
def test_rango_del_extra_rechaza_fuera_de_rango_o_no_enteros(valor):
    with pytest.raises(ValueError) as error:
        validar_clases_extra_mes(valor)
    assert "0 y 20" in str(error.value)


# ── No herencia: toda suscripción nueva nace con extra 0 ─────────────────────
def test_datos_suscripcion_plan_no_hereda_extra():
    normal = SimpleNamespace(periodo_meses=None, creditos=12,
                             es_ilimitado=False, duracion_dias=30)
    extendido = _plan_ext(periodo=6, creditos=12)
    ilimitado = _plan_ext(periodo=3, creditos=0, ilimitado=True)
    for plan in (normal, extendido, ilimitado):
        datos = datos_suscripcion_plan(plan, INICIO)
        assert datos["clases_extra_mes"] == 0
