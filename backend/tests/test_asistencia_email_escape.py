"""Escape del NOMBRE en los correos de asistencia (racha, cumplimiento, acompañamiento
y reactivación).

SIN BD, SIN red y SIN SMTP: `asistencia_email_service` importa `_enviar` directamente
desde `email_service`, así que el doble se parchea SOBRE ESE MÓDULO
(`asistencia_email._enviar`) y captura el HTML ya armado. Todos los datos son falsos.

    cd backend && py -3.12 -m pytest tests/test_asistencia_email_escape.py -q --noconftest
"""
import sys
from datetime import date
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import app.services.asistencia_email_service as asistencia_email  # noqa: E402

MES = "octubre"
MES_REF = date(2026, 10, 1)
CORREO = "alumno@test.local"
ALUMNO_ID = 1234
# Primer nombre con markup + apellido con `&`: si no se escapa, rompe el HTML.
MALO = "<b>Ana</b> Pérez & Co"
ESCAPADO = "&lt;b&gt;Ana&lt;/b&gt;"
CRUDO = "<b>Ana</b>"
NORMAL = "Ana Pérez"


def _html(fn, monkeypatch):
    """HTML del correo que arma `fn`, con `asistencia_email._enviar` interceptado."""
    capturado = {}

    def _enviar_falso(destinatario, asunto, html, *args, **kwargs):
        capturado["html"] = html
        return True

    monkeypatch.setattr(asistencia_email, "_enviar", _enviar_falso)
    fn()
    assert "html" in capturado, "el correo no llegó a _enviar"
    return capturado["html"]


# Un caso por función. `_enviar_racha` se llama directo: sus dos llamadores
# (`asistencia_service.procesar_mes` y `notificaciones_enviadas._reenviar_asistencia`)
# necesitan una sesión de BD y objetos ORM, que acá no se tocan.
CASOS = (
    ("racha", lambda nombre: asistencia_email._enviar_racha(
        nombre, CORREO, ALUMNO_ID, 1, MES, MES_REF)),
    ("cumplimiento", lambda nombre: asistencia_email.enviar_email_cumplimiento(
        nombre, CORREO, ALUMNO_ID, MES, 12, 3, MES_REF)),
    ("acompanamiento", lambda nombre: asistencia_email.enviar_email_acompanamiento(
        nombre, CORREO, ALUMNO_ID, MES, 8, 12, "Coach Falso", MES_REF)),
    ("reactivacion", lambda nombre: asistencia_email.enviar_email_reactivacion(
        nombre, CORREO, ALUMNO_ID, 2, MES, MES_REF)),
)


@pytest.mark.parametrize("caso,fn", CASOS, ids=[caso for caso, _ in CASOS])
def test_el_nombre_se_escapa_en_el_html(caso, fn, monkeypatch):
    html = _html(lambda: fn(MALO), monkeypatch)

    assert ESCAPADO in html, f"{caso}: falta el nombre escapado"
    assert CRUDO not in html, f"{caso}: el nombre crudo se coló en el HTML"


@pytest.mark.parametrize("caso,fn", CASOS, ids=[caso for caso, _ in CASOS])
def test_un_nombre_normal_sale_sin_cambios(caso, fn, monkeypatch):
    html = _html(lambda: fn(NORMAL), monkeypatch)

    assert "Hola Ana," in html, f"{caso}: el saludo cambió"
