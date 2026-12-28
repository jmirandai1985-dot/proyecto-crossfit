"""Rango y contrato de GET /api/v1/clases/asistentes — unitario (sin BD ni API).

Fija:
  · el rango [fecha_desde, fecha_hasta] es inclusivo y admite hasta 14 días;
  · fecha_hasta anterior a fecha_desde se rechaza;
  · los estados vigentes son la MISMA lista del resto de la app;
  · la ruta /asistentes se declara ANTES de /{clase_id} (si no, "asistentes"
    se leería como un clase_id);
  · el asistente SOLO expone alumno_id y nombre (nunca correo, teléfono ni RUT).

Correr (aislado, sin base):
    cd backend
    py -3.12 -m pytest tests/test_asistentes_clases_unit.py -q --noconftest
"""
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services.asistentes_clases import (  # noqa: E402
    ESTADOS_RESERVA_VIGENTES, MAX_DIAS_RANGO, validar_rango_asistentes,
)


def _dias(cantidad):
    """Rango de `cantidad` días calendario (ambos extremos inclusive)."""
    desde = date(2026, 3, 1)
    return desde, desde + timedelta(days=cantidad - 1)


def test_un_solo_dia_es_valido():
    desde, hasta = _dias(1)
    assert validar_rango_asistentes(desde, hasta) is None


def test_la_semana_de_la_grilla_es_valida():
    desde, hasta = _dias(7)
    assert validar_rango_asistentes(desde, hasta) is None


def test_catorce_dias_es_el_tope():
    desde, hasta = _dias(MAX_DIAS_RANGO)
    assert validar_rango_asistentes(desde, hasta) is None


def test_mas_de_catorce_dias_se_rechaza():
    desde, hasta = _dias(MAX_DIAS_RANGO + 1)
    with pytest.raises(ValueError) as error:
        validar_rango_asistentes(desde, hasta)
    assert "14" in str(error.value)


def test_hasta_anterior_a_desde_se_rechaza():
    with pytest.raises(ValueError) as error:
        validar_rango_asistentes(date(2026, 3, 10), date(2026, 3, 9))
    assert "anterior" in str(error.value)


def test_las_fechas_son_obligatorias():
    with pytest.raises(ValueError) as error:
        validar_rango_asistentes(None, date(2026, 3, 10))
    assert "fecha_desde" in str(error.value)


def test_los_estados_vigentes_son_los_mismos_del_resto_de_la_app():
    assert ESTADOS_RESERVA_VIGENTES == ("confirmada", "completada")


def test_la_ruta_asistentes_se_declara_antes_de_clase_id():
    fuente = (BACKEND / "app" / "api" / "v1" / "clases.py").read_text(encoding="utf-8")
    ruta_asistentes = fuente.index('@router.get("/asistentes"')
    ruta_clase_id = fuente.index('@router.get("/{clase_id}"')
    assert ruta_asistentes < ruta_clase_id, (
        "/asistentes debe declararse antes de /{clase_id}")


def test_el_esquema_del_asistente_solo_expone_id_y_nombre():
    from app.schemas.clase import AsistenteClase, AsistentesClasesResponse

    assert set(AsistenteClase.model_fields) == {"alumno_id", "nombre"}
    assert "asistentes" in AsistentesClasesResponse.model_fields
