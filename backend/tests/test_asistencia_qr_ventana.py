"""Ventana de check-in por QR (120 min): reglas puras y contrato de la constante.

Aislado (sin BD ni API levantada):
    cd backend && py -3.12 -m pytest tests/test_asistencia_qr_ventana.py --noconftest -q

OJO DST: la ventana se calcula con aritmética de reloj de pared en America/Santiago
(`datetime.combine(..., SANTIAGO) +/- timedelta`). Los dos días de cambio de hora
la ventana puede diferir 1 h respecto de una duración absoluta; no se "arregla"
a propósito (misma convención que el resto de asistencia).
"""
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1.asistencia import (  # noqa: E402
    QR_VENTANA_PREVIA_MIN, QR_VENTANA_PREVIA_TEXTO,
)
from app.services.asistencia_reglas import (  # noqa: E402
    dias_margen_qr, elegir_reserva_qr, en_ventana_qr, texto_ventana_previa,
)
from app.utils.santiago import SANTIAGO  # noqa: E402

DIA = date(2026, 12, 14)


def _clase(hora_inicio, hora_fin, fecha=DIA):
    return SimpleNamespace(fecha=fecha, hora_inicio=hora_inicio,
                           hora_fin=hora_fin)


def _par(reserva_id, hora_inicio, hora_fin, fecha=DIA):
    return (SimpleNamespace(id=reserva_id),
            _clase(hora_inicio, hora_fin, fecha))


def _dt(hora, fecha=DIA):
    return datetime.combine(fecha, hora, SANTIAGO)


def test_la_constante_es_120_y_el_texto_del_mensaje_se_deriva_de_ella():
    assert QR_VENTANA_PREVIA_MIN == 120
    assert QR_VENTANA_PREVIA_TEXTO == texto_ventana_previa(
        QR_VENTANA_PREVIA_MIN) == "2 horas"


@pytest.mark.parametrize("minutos,esperado", [
    (60, "1 hora"),
    (120, "2 horas"),
    (90, "90 minutos"),
    (0, "0 minutos"),
])
def test_texto_ventana_previa_formatea_minutos_y_horas(minutos, esperado):
    assert texto_ventana_previa(minutos) == esperado


def test_dias_margen_qr_se_deriva_de_la_constante():
    assert dias_margen_qr(120) == 1
    assert dias_margen_qr(60) == 1
    assert dias_margen_qr(1441) == 2


def test_bordes_de_la_ventana_de_120_min():
    # OJO DST: ver docstring del módulo; la aritmética es de reloj de pared y
    # los dos días de cambio de hora puede diferir 1 h. No se corrige acá.
    clase = _clase(time(10, 0), time(11, 0))

    assert en_ventana_qr(clase, _dt(time(8, 0)), 120) is True
    assert en_ventana_qr(clase, _dt(time(7, 59, 59)), 120) is False
    assert en_ventana_qr(clase, _dt(time(9, 59, 59)), 120) is True
    assert en_ventana_qr(clase, _dt(time(10, 0)), 120) is True
    assert en_ventana_qr(clase, _dt(time(10, 59, 59)), 120) is True
    assert en_ventana_qr(clase, _dt(time(11, 0)), 120) is False


def test_madrugada_la_ventana_de_120_cubre_la_clase_del_dia_siguiente():
    """Una clase 00:30 del día D abre a las 22:30 de D-1 (día calendario anterior)."""
    clase = _clase(time(0, 30), time(1, 30), fecha=date(2026, 12, 15))
    ahora = datetime(2026, 12, 14, 22, 30, tzinfo=SANTIAGO)

    assert en_ventana_qr(clase, ahora, 120) is True
    assert en_ventana_qr(clase, ahora - timedelta(seconds=1), 120) is False

    margen = timedelta(days=dias_margen_qr(QR_VENTANA_PREVIA_MIN))
    hoy = ahora.date()
    assert clase.fecha <= hoy + margen
    assert clase.fecha >= hoy - margen


def test_consecutivas_elige_la_de_menor_hora_inicio_aunque_venga_desordenada():
    primera = _par(1, time(18, 0), time(19, 0))
    segunda = _par(2, time(19, 0), time(20, 0))

    for orden in ((primera, segunda), (segunda, primera)):
        elegida, ambiguos = elegir_reserva_qr(list(orden))
        assert elegida[0].id == 1
        assert ambiguos == []


def test_con_ventana_de_120_una_clase_lejana_no_le_gana_a_la_en_curso():
    en_curso = _par(1, time(18, 0), time(19, 0))
    lejana = _par(2, time(20, 0), time(21, 0))
    ahora = _dt(time(18, 30))

    en_ventana = [
        par for par in (lejana, en_curso)
        if en_ventana_qr(par[1], ahora, 120)
    ]
    elegida, ambiguos = elegir_reserva_qr(en_ventana)

    assert elegida[0].id == 1
    assert ambiguos == []


def test_al_cerrar_la_primera_ventana_queda_la_segunda():
    primera = _par(1, time(18, 0), time(19, 0))
    segunda = _par(2, time(19, 0), time(20, 0))
    ahora = _dt(time(19, 0))

    en_ventana = [
        par for par in (primera, segunda)
        if en_ventana_qr(par[1], ahora, 120)
    ]
    elegida, ambiguos = elegir_reserva_qr(en_ventana)

    assert elegida[0].id == 2
    assert ambiguos == []


def test_empate_en_hora_inicio_es_ambiguo_con_ids_ordenados():
    a = _par(9, time(18, 0), time(19, 0))
    b = _par(4, time(18, 0), time(20, 0))

    elegida, ambiguos = elegir_reserva_qr([a, b])

    assert elegida is None
    assert ambiguos == [4, 9]


def test_sin_candidatos_en_ventana_no_hay_elegida():
    assert elegir_reserva_qr([]) == (None, [])


def test_el_mensaje_sin_reserva_y_el_ok_no_tienen_emojis_en_el_qr():
    fuente = (BACKEND / "app" / "api" / "v1" / "asistencia.py").read_text(
        encoding="utf-8")
    assert 'f"{QR_VENTANA_PREVIA_TEXTO} antes del inicio' in fuente
    assert '"mensaje": "Asistencia registrada. ¡Buen entrenamiento!"' in fuente
    bloque = fuente[fuente.index("def qr_checkin_alumno"):]
    assert "✅" not in bloque
    assert "Tienes más de una reserva en tu ventana de check-in." in bloque
