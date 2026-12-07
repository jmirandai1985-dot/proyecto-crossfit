"""`GET /pagos/disponibilidad` expone si el COBRO RECURRENTE está habilitado.

Contrato que fija este archivo (sin red, sin base y sin credenciales):

  1. la respuesta trae DOS booleanos: `habilitado` (`MERCADOPAGO_HABILITADO`, el de
     siempre, sin cambios) y `suscripcion_recurrente_habilitada`
     (`MP_SUSCRIPCION_RECURRENTE_HABILITADA`, el nuevo);
  2. el nuevo campo sigue a la bandera: false ⇒ false, true ⇒ true;
  3. el campo viejo NO cambia de significado ni de valor por esto;
  4. `PagoDisponibleResponse` declara el campo (si no, FastAPI lo filtra);
  5. el endpoint sigue siendo PÚBLICO (sin dependencias de autenticación);
  6. la bandera real del entorno sigue en false y no se expone nada más.

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_disponibilidad_recurrente.py -q --noconftest
"""
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import pagos as api_pagos                          # noqa: E402
from app.schemas.pago import PagoDisponibleResponse                # noqa: E402
from app.services import mercadopago_cliente as mp                 # noqa: E402
from app.services import suscripciones_mp                          # noqa: E402


def _parchear(monkeypatch, *, pasarela: bool, recurrente: bool) -> None:
    """Pone los dos interruptores en el valor pedido (no se toca la config real)."""
    monkeypatch.setattr(mp, "habilitado", lambda: pasarela)
    monkeypatch.setattr(suscripciones_mp, "suscripcion_recurrente_habilitada",
                        lambda: recurrente)


# ── 1. La respuesta trae los dos campos ─────────────────────────────────────
def test_la_respuesta_trae_los_dos_booleanos(monkeypatch):
    _parchear(monkeypatch, pasarela=True, recurrente=True)

    datos = api_pagos.disponibilidad_pago()

    assert set(datos) == {"habilitado", "suscripcion_recurrente_habilitada"}
    assert datos["habilitado"] is True
    assert datos["suscripcion_recurrente_habilitada"] is True


def test_con_la_bandera_en_false_el_cobro_recurrente_es_false(monkeypatch):
    _parchear(monkeypatch, pasarela=True, recurrente=False)

    datos = api_pagos.disponibilidad_pago()

    assert datos["suscripcion_recurrente_habilitada"] is False


def test_con_la_bandera_en_true_el_cobro_recurrente_es_true(monkeypatch):
    _parchear(monkeypatch, pasarela=False, recurrente=True)

    datos = api_pagos.disponibilidad_pago()

    assert datos["suscripcion_recurrente_habilitada"] is True


# ── 2. El campo viejo no cambia ─────────────────────────────────────────────
def test_el_campo_habilitado_sigue_a_la_pasarela(monkeypatch):
    _parchear(monkeypatch, pasarela=True, recurrente=False)
    assert api_pagos.disponibilidad_pago()["habilitado"] is True

    _parchear(monkeypatch, pasarela=False, recurrente=True)
    assert api_pagos.disponibilidad_pago()["habilitado"] is False


# ── 3. El schema no filtra el campo nuevo ───────────────────────────────────
def test_el_schema_declara_el_campo_nuevo():
    """Sin esto, `response_model` borraría el campo de la respuesta HTTP."""
    modelo = PagoDisponibleResponse(
        habilitado=False, suscripcion_recurrente_habilitada=True)
    assert modelo.model_dump() == {
        "habilitado": False, "suscripcion_recurrente_habilitada": True}


def test_el_schema_admite_las_dos_combinaciones():
    assert PagoDisponibleResponse(
        habilitado=True, suscripcion_recurrente_habilitada=False
    ).suscripcion_recurrente_habilitada is False


# ── 4. El endpoint sigue siendo público ─────────────────────────────────────
def test_disponibilidad_no_exige_autenticacion():
    rutas = {ruta.path: ruta for ruta in api_pagos.router.routes}
    ruta = rutas["/disponibilidad"]
    assert ruta.dependant.dependencies == [], (
        "el endpoint es público: la pantalla de planes se mira sin token")


# ── 5. La bandera real del entorno sigue apagada ────────────────────────────
def test_la_bandera_real_sigue_en_false():
    """Guarda del entorno: este archivo NO cambia la configuración."""
    from app.core.config import settings

    assert settings.MP_SUSCRIPCION_RECURRENTE_HABILITADA is False
    assert suscripciones_mp.suscripcion_recurrente_habilitada() is False
