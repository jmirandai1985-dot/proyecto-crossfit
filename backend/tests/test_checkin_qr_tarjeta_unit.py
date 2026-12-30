"""Tarjeta del alumno en el check-in por QR: la función PURA (sin BD ni API).

Fija los 3 campos que `POST /asistencia/qr/{public_id}/check-in` agrega a las
respuestas `ok` y `ya_marcado` (los existentes no cambian):

  · `disciplina_nombre` — nombre de la disciplina de la clase, o None;
  · `hora_inicio` — 'HH:MM' de `Clase.hora_inicio`, o None;
  · `plan_vence` — día CHILENO de término de la suscripción ('YYYY-MM-DD') o None.

Correr (aislado):
    cd backend && py -3.12 -m pytest tests/test_checkin_qr_tarjeta_unit.py -q --noconftest
"""
import sys
from datetime import date, datetime, time, timezone
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1.asistencia import _datos_tarjeta_checkin  # noqa: E402

# 2026-01-29 02:59:59 UTC = 2026-01-28 23:59:59 en Chile (UTC-3 en enero):
# el día que vale es el 28, no el 29 (las columnas son timestamptz).
VENCE_ULTIMO_DIA_CHILE = datetime(2026, 1, 29, 2, 59, 59, tzinfo=timezone.utc)


def test_con_suscripcion_y_disciplina_arma_los_tres_campos():
    datos = _datos_tarjeta_checkin(
        "CrossFit", time(19, 0), VENCE_ULTIMO_DIA_CHILE)

    assert datos == {
        "disciplina_nombre": "CrossFit",
        "hora_inicio": "19:00",
        "plan_vence": "2026-01-28",
    }


def test_sin_suscripcion_plan_vence_es_none():
    datos = _datos_tarjeta_checkin("CrossFit", time(19, 0), None)

    assert datos["plan_vence"] is None
    assert datos["disciplina_nombre"] == "CrossFit"
    assert datos["hora_inicio"] == "19:00"


@pytest.mark.parametrize("nombre", [None, ""])
def test_sin_disciplina_el_nombre_es_none_y_no_un_texto(nombre):
    datos = _datos_tarjeta_checkin(nombre, time(9, 30), None)

    assert datos["disciplina_nombre"] is None


@pytest.mark.parametrize("hora,esperado", [
    (time(9, 5), "09:05"),
    (time(0, 0), "00:00"),
    (time(23, 59), "23:59"),
    ("19:00:00", "19:00"),
    (None, None),
])
def test_hora_inicio_en_formato_hh_mm_o_none(hora, esperado):
    assert _datos_tarjeta_checkin("CrossFit", hora, None)["hora_inicio"] == esperado


def test_plan_vence_acepta_una_fecha_sola():
    datos = _datos_tarjeta_checkin("CrossFit", time(19, 0), date(2026, 3, 1))

    assert datos["plan_vence"] == "2026-03-01"


def test_sin_datos_todo_es_none_y_nunca_la_cadena_none_ni_undefined():
    datos = _datos_tarjeta_checkin(None, None, None)

    assert set(datos) == {"disciplina_nombre", "hora_inicio", "plan_vence"}
    assert all(valor is None for valor in datos.values())
    # Ningún campo viaja como texto: el front omite la fila con `None`/`null`.
    assert not any(isinstance(valor, str) for valor in datos.values())


def test_el_endpoint_usa_la_funcion_en_las_dos_ramas_de_exito():
    """Guard de fuente: los campos nuevos viajan en `ok` y en `ya_marcado`."""
    fuente = (BACKEND / "app" / "api" / "v1" / "asistencia.py").read_text(
        encoding="utf-8")
    bloque = fuente[fuente.index("def qr_checkin_alumno"):]

    assert bloque.count("**datos_tarjeta") == 2
    assert "suscripcion.fecha_expiracion" in bloque
    # Los campos que ya existían siguen con su nombre y valor.
    assert bloque.count('"creditos": creditos') == 2
    assert bloque.count('"ilimitado": ilimitado') == 2
