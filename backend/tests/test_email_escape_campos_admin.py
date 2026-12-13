"""Escape de los datos que escribe el ADMIN en el HTML de los correos (sondeo XSS).

Cada caso mete `<VIP> & co` en el campo del panel —nombre del plan, del producto,
del coach, correo del alumno o contraseña temporal— y verifica que el correo sale
con el texto ESCAPADO (`&lt;VIP&gt; &amp; co`) y sin el `<VIP>` crudo.

SIN BD, SIN red y SIN SMTP: `_enviar` se reemplaza por un doble que captura el HTML
(mismo patrón que `test_email_migracion_boxmagic.py`) y las funciones que buscan al
admin usan una sesión falsa (nunca abren conexión).

    cd backend && py -3.12 -m pytest tests/test_email_escape_campos_admin.py -q --noconftest
"""
import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import app.db.database as dbmod                 # noqa: E402
from app.services import email_service          # noqa: E402
from app.utils.santiago import SANTIAGO         # noqa: E402

MALO = "<VIP> & co"
ESCAPADO = "&lt;VIP&gt; &amp; co"
CORREO = "alumno@test.local"
LINK = "https://app.test.local/x"


# ── Doble de la BD: sólo la búsqueda del admin (sin conexión) ────────────────
class _QueryFalsa:
    def filter(self, *a, **k):
        return self

    def order_by(self, *a, **k):
        return self

    def first(self):
        return SimpleNamespace(correo="admin@test.local", nombre="Admin")


class _SesionFalsa:
    def query(self, *a, **k):
        return _QueryFalsa()

    def close(self):
        pass


def _html(fn, monkeypatch):
    """HTML del correo que arma `fn`, con `_enviar` y la BD interceptados."""
    capturado = {}

    def _enviar_falso(destinatario, asunto, html, *args, **kwargs):
        capturado["html"] = html
        return True

    monkeypatch.setattr(email_service, "_enviar", _enviar_falso)
    monkeypatch.setattr(dbmod, "SessionLocal", _SesionFalsa)
    resultado = fn()
    if "html" in capturado:
        return capturado["html"]
    # Los `render_*` no envían: devuelven (asunto, html).
    assert isinstance(resultado, tuple) and len(resultado) == 2, resultado
    return resultado[1]


CASOS = (
    ("vencimiento_plan/plan", lambda: email_service.render_email_vencimiento_plan(
        "Ana", MALO, date(2026, 12, 2))),
    ("plan_sin_usar/plan", lambda: email_service.render_email_plan_sin_usar(
        "Ana", MALO, 10)),
    ("beneficio/plan", lambda: email_service.render_email_beneficio(
        "Ana", "clases_gratis", 2,
        datetime(2026, 12, 2, 23, 59, tzinfo=SANTIAGO), MALO)),
    ("bienvenida_activacion/plan_nombre",
     lambda: email_service.send_bienvenida_activacion(
         "Ana", CORREO, "Falsa123", MALO, 12, "2026-12-31", LINK)),
    ("confirmacion_renovacion/plan_nombre",
     lambda: email_service.send_confirmacion_renovacion_plan(
         "Ana", CORREO, MALO, 12, "2026-12-31", LINK)),
    ("confirmacion_plan/plan_nombre", lambda: email_service.send_confirmacion_plan(
        "Ana", CORREO, MALO, 12, "2026-12-31", LINK)),
    ("confirmacion_plan_en_cola/plan_nombre",
     lambda: email_service.send_confirmacion_plan_en_cola(
         "Ana", CORREO, MALO, LINK)),
    ("confirmacion_plan_activado_cola/plan_nombre",
     lambda: email_service.send_confirmacion_plan_activado_cola(
         "Ana", CORREO, MALO, 12, "2026-12-31", LINK)),
    ("promocion_referidos/nombre_promocion",
     lambda: email_service.enviar_email_promocion_referidos_admin(
         1, "Ana", MALO, 3, "Premio de prueba", "2026-11")),
    # Motor de tramos: el correo informativo (aplicado / guardado) también escapa.
    ("promocion_referidos_aplicado/alumno_nombre",
     lambda: email_service.enviar_email_promocion_referidos_admin(
         1, MALO, "Tramos", 3, "1 mes gratis", "2026-11", aplicado=True)),
    ("promocion_referidos_guardado/alumno_nombre",
     lambda: email_service.enviar_email_promocion_referidos_admin(
         1, MALO, "Tramos", 3, "1 mes gratis", "2026-11", aplicado=False)),
    ("invitacion_externa/nombre_coach",
     lambda: email_service.render_email_invitacion_externa("Ana", MALO)),
    ("solicitud_admin/correo_alumno",
     lambda: email_service.enviar_email_solicitud_admin(
         {"id": None, "nombre": "Ana", "correo": MALO}, 1)),
    ("confirmacion_pedido/producto_nombre",
     lambda: email_service.send_confirmacion_pedido(
         "Ana", CORREO, MALO, 1, 10000, LINK)),
    ("aviso_retiro/producto", lambda: email_service.render_email_aviso_retiro(
        "Ana", MALO, 1, "ABC123")),
    ("stock_bajo/producto_nombre",
     lambda: email_service.send_alerta_stock_bajo(MALO, 1, 3, 1)),
    ("activacion_alumno/password",
     lambda: email_service.enviar_email_activacion_alumno(
         {"id": None, "nombre": "Ana", "correo": CORREO}, MALO)),
    ("solicitud_prueba_clase/password_temporal",
     lambda: email_service.send_solicitud_prueba_clase(
         "Ana", CORREO, MALO, LINK, tenant_id=1)),
)


@pytest.mark.parametrize("caso,fn", CASOS, ids=[caso for caso, _ in CASOS])
def test_el_dato_del_admin_sale_escapado(caso, fn, monkeypatch):
    html = _html(fn, monkeypatch)

    assert ESCAPADO in html, f"{caso}: falta el valor escapado"
    assert "<VIP>" not in html, f"{caso}: el HTML crudo se coló"
