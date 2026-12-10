"""Versión en TEXTO PLANO real de los correos (`_html_a_texto` + `_enviar`).

Antes la parte text/plain de todos los correos era un relleno sin contenido ni link
(malo para los filtros de spam y para quien lee en texto). Este archivo fija que
`_enviar` arma un text/plain LEGIBLE derivado del mismo html, sin tocar la parte html.

SIN red y SIN BD: se dobla `smtplib.SMTP_SSL` (acepta `timeout`, como el real) y se
fuerza producción + `EMAIL_MODO=real` con credenciales para que `_enviar` mande por el
doble, que guarda el `EmailMessage` para inspeccionar sus partes.

    cd backend && py -3.12 -m pytest tests/test_email_version_texto.py -q --noconftest
"""
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services import email_service  # noqa: E402

URL_ACTIVACION = "https://ejemplo.cl/migracion/activar?token=abc"
RESPALDO = "Este correo requiere un cliente que soporte HTML."


class _SMTPGuarda:
    """Doble de `smtplib.SMTP_SSL`: guarda el último `EmailMessage` enviado."""

    ultimo = None

    def __init__(self, host, port, timeout=None):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, usuario, clave):
        pass

    def send_message(self, msg):
        type(self).ultimo = msg


@pytest.fixture
def smtp_guarda(monkeypatch):
    """Producción + `EMAIL_MODO=real` + SMTP doblado: `_enviar` manda por el doble."""
    _SMTPGuarda.ultimo = None
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setattr(email_service.settings, "EMAIL_MODO", email_service.MODO_REAL)
    monkeypatch.setattr(email_service.settings, "GMAIL_SMTP_USER", "box@example.com")
    monkeypatch.setattr(email_service.settings, "GMAIL_SMTP_APP_PASSWORD", "app-password")
    monkeypatch.setattr(email_service, "_registrar_envio", lambda *a, **k: None)
    monkeypatch.setattr(email_service.smtplib, "SMTP_SSL", _SMTPGuarda)
    assert email_service.es_modo_simulado() is False
    return _SMTPGuarda


# (a) el correo de activación: saludo con el nombre + link, sin restos de HTML.
def test_el_correo_de_activacion_trae_saludo_y_link_en_texto():
    asunto, html = email_service.render_email_migracion_boxmagic(
        "Ricardo", URL_ACTIVACION)
    texto = email_service._html_a_texto(html)

    assert "Ricardo" in texto, "el saludo con el nombre tiene que estar en el texto"
    assert URL_ACTIVACION in texto, "el link de activación tiene que estar en el texto"
    assert "<" not in texto and ">" not in texto
    assert "style=" not in texto


# (b) <a href> -> "texto: URL" y decodifica &amp; a &.
def test_un_enlace_se_escribe_texto_dos_puntos_url_y_decodifica_el_amp():
    texto = email_service._html_a_texto(
        '<a href="https://x.cl/a?b=1&amp;c=2">Ir</a>')
    assert texto == "Ir: https://x.cl/a?b=1&c=2"


# (c) HTML vacío -> "" y `_enviar` usa el texto de respaldo.
def test_html_vacio_da_texto_vacio_y_enviar_usa_el_respaldo(smtp_guarda):
    assert email_service._html_a_texto("") == ""

    ok = email_service._enviar("alguien@example.com", "Asunto", "")
    assert ok is True
    cuerpo_plano = smtp_guarda.ultimo.get_body(("plain",)).get_content()
    assert cuerpo_plano.strip() == RESPALDO


# (d) text/plain real (con el link) + text/html IDÉNTICO al original.
def test_el_correo_sale_con_text_plain_real_y_html_identico(smtp_guarda):
    html = '<p>Hola</p><a href="https://x.cl/l?t=abc">Activar mi cuenta</a>'

    ok = email_service._enviar("alguien@example.com", "Asunto", html)
    assert ok is True

    msg = smtp_guarda.ultimo
    assert "https://x.cl/l?t=abc" in msg.get_body(("plain",)).get_content()
    # La parte html es la original tal cual (el paquete `email` agrega un `\n` final
    # de serialización MIME; se descarta para comparar el CONTENIDO).
    assert msg.get_body(("html",)).get_content().rstrip("\n") == html


# (e) <style> y <script> no aparecen en el texto.
def test_style_y_script_no_aparecen_en_el_texto():
    html = ('<head><style>.x{color:red}</style></head>'
            '<script>alert("no")</script><p>Hola visible</p>')
    texto = email_service._html_a_texto(html)

    assert "Hola visible" in texto
    assert "color:red" not in texto
    assert "alert" not in texto
