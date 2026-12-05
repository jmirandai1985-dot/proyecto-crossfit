"""Timeout EXPLÍCITO en las llamadas al SDK de Mercado Pago (hallazgo #17).

QUÉ FIJA ESTE ARCHIVO (sin red, sin base y sin Mercado Pago real)
----------------------------------------------------------------
Las CUATRO llamadas al SDK que pueden quedar colgadas cuando MP no contesta
—`crear_preapproval`, `leer_preapproval`, `cancelar_preapproval` y `leer_pago`—
mandan `request_options` con un timeout de 10 segundos (los 10_000 ms del
hallazgo). El SDK fijado (`mercadopago==3.6.0`) recibe un objeto
`mercadopago.config.RequestOptions` y mide el timeout en SEGUNDOS
(`connection_timeout`, float; su default son 60 s): un dict `{"timeout": ...}`
lo rechaza con `ValueError`.

El cliente del SDK se sustituye por un doble (`_SdkFalso`) que anota los
`request_options` de cada llamada: no sale ningún request y el token es un
literal de prueba.

Correr (aislado, sin servidor ni suite completa):
    cd backend && py -3.12 -m pytest tests/test_mp_timeout_sdk.py -q --noconftest
"""
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.config import settings                       # noqa: E402
from app.services import mercadopago_cliente as mp        # noqa: E402

TOKEN_FALSO = "token-de-prueba-no-real"
TIMEOUT_MS = 10_000
TIMEOUT_SEGUNDOS = TIMEOUT_MS / 1000          # el SDK cuenta en segundos


# ── Doble del SDK ────────────────────────────────────────────────────────────
class _RecursoFalso:
    """`sdk.preapproval()` / `sdk.payment()`: anota los kwargs de cada llamada."""

    def __init__(self, respuesta, llamadas):
        self._respuesta = respuesta
        self._llamadas = llamadas

    def _anotar(self, metodo, *args, **kwargs):
        self._llamadas.append({"metodo": metodo, "args": args, "kwargs": kwargs})
        return self._respuesta

    def create(self, *args, **kwargs):
        return self._anotar("create", *args, **kwargs)

    def get(self, *args, **kwargs):
        return self._anotar("get", *args, **kwargs)

    def update(self, *args, **kwargs):
        return self._anotar("update", *args, **kwargs)


class _SdkFalso:
    """SDK de mentira: mismo contrato (`preapproval()` / `payment()`)."""

    def __init__(self):
        self.llamadas_preapproval = []
        self.llamadas_payment = []
        self.respuesta_preapproval = {}
        self.respuesta_payment = {}

    def preapproval(self):
        return _RecursoFalso(self.respuesta_preapproval,
                             self.llamadas_preapproval)

    def payment(self):
        return _RecursoFalso(self.respuesta_payment, self.llamadas_payment)


def _sdk_falso(monkeypatch, *, preapproval=None, payment=None):
    """Deja `_sdk()` devolviendo un doble, con la pasarela "habilitada"."""
    monkeypatch.setattr(settings, "MERCADOPAGO_HABILITADO", True, raising=False)
    monkeypatch.setattr(settings, "MERCADOPAGO_ACCESS_TOKEN", TOKEN_FALSO,
                        raising=False)
    sdk = _SdkFalso()
    sdk.respuesta_preapproval = preapproval or {}
    sdk.respuesta_payment = payment or {}
    monkeypatch.setattr(mp, "_SDK_CACHE", {TOKEN_FALSO: sdk})
    return sdk


def _assert_timeout(llamada):
    """El SDK recibió un `RequestOptions` REAL con 10 s (= 10_000 ms)."""
    from mercadopago.config import RequestOptions

    opciones = llamada["kwargs"].get("request_options")
    assert isinstance(opciones, RequestOptions), (
        "el SDK 3.6 exige un objeto RequestOptions con timeout explícito "
        f"(recibió {type(opciones).__name__})")
    assert opciones.connection_timeout == pytest.approx(TIMEOUT_SEGUNDOS), (
        f"timeout {opciones.connection_timeout}s != {TIMEOUT_SEGUNDOS}s "
        f"({TIMEOUT_MS} ms)")


# ── Las cuatro llamadas que pueden quedar colgadas ──────────────────────────
def test_crear_preapproval_manda_timeout(monkeypatch):
    sdk = _sdk_falso(monkeypatch, preapproval={
        "status": 201,
        "response": {"id": "preap-1", "status": "pending",
                     "init_point": "https://mp.test/checkout",
                     "sandbox_init_point": "https://mp.test/sandbox"},
    })

    preapproval_id, url = mp.crear_preapproval(
        suscripcion_id=7, motivo="Plan Mensual", email="alumno@test.com",
        monto_clp=44000, referencia="sus:7")

    assert preapproval_id == "preap-1" and url
    assert len(sdk.llamadas_preapproval) == 1
    _assert_timeout(sdk.llamadas_preapproval[0])
    # La lógica NO cambia: el body sigue yendo como primer argumento.
    assert sdk.llamadas_preapproval[0]["args"][0]["external_reference"] == "sus:7"


def test_leer_preapproval_manda_timeout(monkeypatch):
    sdk = _sdk_falso(monkeypatch, preapproval={
        "status": 200, "response": {"id": "preap-1", "status": "authorized"}})

    datos = mp.leer_preapproval("preap-1")

    assert datos["status"] == "authorized"
    assert len(sdk.llamadas_preapproval) == 1
    _assert_timeout(sdk.llamadas_preapproval[0])


def test_cancelar_preapproval_manda_timeout(monkeypatch):
    sdk = _sdk_falso(monkeypatch, preapproval={
        "status": 200, "response": {"id": "preap-1", "status": "cancelled"}})

    datos = mp.cancelar_preapproval("preap-1")

    assert datos["status"] == "cancelled"
    assert len(sdk.llamadas_preapproval) == 1
    _assert_timeout(sdk.llamadas_preapproval[0])
    # La lógica no cambió: se sigue pidiendo `status=cancelled`.
    assert sdk.llamadas_preapproval[0]["args"][1] == {"status": "cancelled"}


def test_leer_pago_manda_timeout(monkeypatch):
    sdk = _sdk_falso(monkeypatch, payment={
        "status": 200, "response": {"id": "555", "status": "approved"}})

    datos = mp.leer_pago("555")

    assert datos["status"] == "approved"
    assert len(sdk.llamadas_payment) == 1
    _assert_timeout(sdk.llamadas_payment[0])


def test_el_timeout_es_el_mismo_en_todas_las_llamadas():
    """Una sola constante: si alguien la cambia, cambia para las cuatro."""
    assert mp.TIMEOUT_LLAMADA_SEGUNDOS == pytest.approx(TIMEOUT_SEGUNDOS)
    assert TIMEOUT_SEGUNDOS * 1000 == TIMEOUT_MS
