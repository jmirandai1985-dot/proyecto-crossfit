"""Reglas PURAS de deshacer asistencia (sin BD ni API).

Fijan la decision de negocio del panel Asistencia:
  * solo rol admin;
  * solo el mismo dia de la clase (Chile);
  * nunca una marca por QR del alumno ni la presencia sin cargo;
  * si, una marca manual del staff (`admin`, `coach` o el batch del panel).

    cd backend && py -3.12 -m pytest tests/test_asistencia_reglas_unit.py -q --noconftest
"""
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services.asistencia_reglas import (  # noqa: E402
    VIAS_MANUALES, etiqueta_via, puede_desmarcar, via_es_manual,
)


@pytest.mark.parametrize("via", ["admin", "coach", "batch"])
def test_una_marca_manual_del_staff_se_puede_deshacer(via):
    permitido, motivo = puede_desmarcar(via=via, es_hoy=True, rol="admin")
    assert permitido is True
    assert motivo == ""
    assert via_es_manual(via) is True


@pytest.mark.parametrize("rol", ["coach", "alumno", "", None])
def test_solo_el_admin_puede_deshacer(rol):
    permitido, motivo = puede_desmarcar(via="admin", es_hoy=True, rol=rol)
    assert permitido is False
    assert "administrador" in motivo


def test_no_se_puede_deshacer_una_clase_que_no_es_de_hoy():
    permitido, motivo = puede_desmarcar(via="admin", es_hoy=False, rol="administrador")
    assert permitido is False
    assert "mismo día" in motivo


def test_la_marca_por_qr_nunca_se_deshace():
    permitido, motivo = puede_desmarcar(via="qr_alumno", es_hoy=True, rol="admin")
    assert permitido is False
    assert "QR" in motivo
    assert via_es_manual("qr_alumno") is False


def test_la_presencia_sin_cargo_se_gestiona_en_reservas():
    permitido, motivo = puede_desmarcar(via="sin_cargo", es_hoy=True, rol="admin")
    assert permitido is False
    assert "Reservas" in motivo


@pytest.mark.parametrize("via", [None, "", "n8n", "desconocida"])
def test_una_via_desconocida_no_se_deshace(via):
    permitido, motivo = puede_desmarcar(via=via, es_hoy=True, rol="admin")
    assert permitido is False
    assert "a mano" in motivo
    assert via_es_manual(via) is False


def test_etiquetas_de_via_para_la_ui():
    assert etiqueta_via("qr_alumno") == "QR"
    assert etiqueta_via("coach") == "coach"
    assert etiqueta_via("admin") == "admin"
    assert etiqueta_via("batch") == "admin"
    assert etiqueta_via("sin_cargo") == "sin cargo"
    assert etiqueta_via(None) == "manual"


def test_vias_manuales_es_el_conjunto_esperado():
    assert VIAS_MANUALES == {"admin", "coach", "batch"}
