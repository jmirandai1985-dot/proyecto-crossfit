"""Límites de mes de Reportes en hora de Chile (sin BD ni red).

Fija la decisión 5: TODOS los bordes de mes son de America/Santiago. Antes se
armaban con la hora UTC del proceso, así que 23:30 CLT del último día ya caía
en el mes siguiente.

    cd backend && py -3.12 -m pytest tests/test_reportes_periodos_chile_unit.py -q --noconftest
"""
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import reportes  # noqa: E402
from app.utils.santiago import SANTIAGO  # noqa: E402


def _chile(anio, mes, dia, hora=0, minuto=0):
    return datetime(anio, mes, dia, hora, minuto, tzinfo=SANTIAGO)


def test_2330_del_ultimo_dia_sigue_siendo_ese_mes():
    """30/11 23:30 Chile es noviembre aunque en UTC ya sea 01/12."""
    referencia = _chile(2026, 11, 30, 23, 30)
    assert referencia.astimezone(timezone.utc).day == 1
    inicio, fin = reportes._inicio_fin_mes(0, ahora=referencia)
    assert (inicio.year, inicio.month) == (2026, 11)
    assert fin.date() == date(2026, 11, 30)


def test_0030_del_dia_1_ya_es_el_mes_nuevo():
    inicio, fin = reportes._inicio_fin_mes(0, ahora=_chile(2026, 12, 1, 0, 30))
    assert (inicio.year, inicio.month) == (2026, 12)
    assert inicio.date() == date(2026, 12, 1)
    assert fin.date() == date(2026, 12, 31)


def test_meses_de_28_30_y_31_dias():
    for anio, mes, ultimo in ((2026, 2, 28), (2026, 4, 30), (2026, 1, 31)):
        _, fin = reportes._inicio_fin_mes(0, ahora=_chile(anio, mes, 15))
        assert fin.day == ultimo, f"{mes}/{anio} debe cerrar el día {ultimo}"
        assert (fin.hour, fin.minute, fin.second) == (23, 59, 59)
        assert fin.microsecond == 999999


def test_offsets_no_colapsan_al_mes_actual_y_cruzan_el_ano():
    referencia = _chile(2026, 3, 15)
    esperado = [(2025, 10), (2025, 11), (2025, 12),
                (2026, 1), (2026, 2), (2026, 3)]
    for offset, (anio, mes) in zip(range(-5, 1), esperado):
        inicio, fin = reportes._inicio_fin_mes(offset, ahora=referencia)
        assert (inicio.year, inicio.month) == (anio, mes), (
            f"offset {offset} debe dar {anio}-{mes}, dio {inicio}")
        assert (fin.year, fin.month) == (anio, mes)


def test_el_offset_positivo_es_el_mes_siguiente():
    inicio, _ = reportes._inicio_fin_mes(1, ahora=_chile(2026, 12, 15))
    assert (inicio.year, inicio.month) == (2027, 1)


def test_primer_dia_siguiente_es_el_borde_exclusivo():
    referencia = _chile(2026, 11, 30, 23, 30)
    assert reportes._primer_dia_mes(0, ahora=referencia) == date(2026, 11, 1)
    assert reportes._primer_dia_mes_siguiente(0, ahora=referencia) == \
        date(2026, 12, 1)
    assert reportes._primer_dia_mes_siguiente(
        0, ahora=_chile(2026, 12, 31, 23, 59)) == date(2027, 1, 1)


def test_el_fin_es_el_ultimo_instante_del_dia_chileno():
    inicio, fin = reportes._inicio_fin_mes(0, ahora=_chile(2026, 1, 10))
    assert inicio == datetime(2026, 1, 1, tzinfo=SANTIAGO)
    assert fin == datetime(2026, 1, 31, 23, 59, 59, 999999, tzinfo=SANTIAGO)
    assert (fin - inicio) == timedelta(days=31) - timedelta(microseconds=1)


def test_offset_horario_real_de_chile_en_verano_e_invierno():
    """Chile usa UTC-3 en verano y UTC-4 en invierno: no un offset fijo."""
    _, fin_verano = reportes._inicio_fin_mes(0, ahora=_chile(2026, 1, 10))
    _, fin_invierno = reportes._inicio_fin_mes(0, ahora=_chile(2026, 7, 10))
    assert fin_verano.utcoffset() == timedelta(hours=-3)
    assert fin_invierno.utcoffset() == timedelta(hours=-4)
