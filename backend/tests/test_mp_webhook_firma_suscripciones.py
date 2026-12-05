"""Firma HMAC en los webhooks de SUSCRIPCIÓN de Mercado Pago (401/503/200).

Desde 2026-12-05 `subscription_preapproval`/`preapproval` y
`subscription_authorized_payment` exigen `x-signature`, con el MISMO
`MERCADOPAGO_WEBHOOK_SECRET` que el webhook de pagos. Un aviso sin firma
verificable no se lee en MP ni se aplica: **401** (ausente/inválida/vencida) o
**503** (sin secreto configurado). Con firma válida sigue el flujo de siempre.

Sin red y sin base: `httpx` se mockea con `MockTransport` (para contar llamadas) y
`get_db` se sustituye por una sesión vacía. El validador es el REAL del SDK
(`mercadopago.webhook.WebhookSignatureValidator`), no un doble.

Correr desde `backend/`:
    py -3.12 -m pytest tests/test_mp_webhook_firma_suscripciones.py -q --noconftest
"""
import hashlib
import hmac
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.api.v1 import mp_webhook as api_mp   # noqa: E402
from app.core.config import settings          # noqa: E402
from app.core.rate_limit import limiter       # noqa: E402
from app.db.database import get_db            # noqa: E402

SECRETO = "secreto-de-prueba-firma"
REQUEST_ID = "req-de-prueba-1"
PREAPPROVAL = "subscription_preapproval"
COBRO = "subscription_authorized_payment"


class _SesionVacia:
    """Nada de base: con 404 de MP el flujo no llega a escribir."""

    def query(self, *a, **k):
        raise AssertionError("no se debe consultar la base en estos casos")

    def rollback(self):
        pass


@pytest.fixture(autouse=True)
def _entorno(monkeypatch):
    """Secreto conocido + token falso + limiter limpio (30 req/min por IP)."""
    monkeypatch.setattr(settings, "MERCADOPAGO_WEBHOOK_SECRET", SECRETO,
                        raising=False)
    monkeypatch.setattr(settings, "MERCADOPAGO_ACCESS_TOKEN", "token-falso",
                        raising=False)
    limiter.reset()


def _app() -> TestClient:
    app = FastAPI()
    app.state.limiter = limiter
    app.include_router(api_mp.router, prefix="/api/v1/mp")
    app.dependency_overrides[get_db] = lambda: _SesionVacia()
    return TestClient(app, raise_server_exceptions=False)


def _mock_mp(monkeypatch, *, status=404):
    """`MockTransport`: cuenta las llamadas a MP y nunca sale a la red."""
    llamadas = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(request)
        return httpx.Response(status, json={"message": "no encontrado"})

    monkeypatch.setattr(api_mp, "TRANSPORT", httpx.MockTransport(handler))
    return llamadas


def _firmar(data_id: str, *, secreto: str = SECRETO,
            request_id: str = REQUEST_ID, ts=None) -> dict:
    """Headers de MP con una firma HMAC-SHA256 válida (mismo manifest que MP)."""
    ts = int(time.time()) if ts is None else ts
    manifest = f"id:{data_id};request-id:{request_id};ts:{ts};"
    firma = hmac.new(secreto.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    return {"x-signature": f"ts={ts},v1={firma}", "x-request-id": request_id}


def _body(tipo: str, data_id: str) -> dict:
    return {"id": "notif-1", "type": tipo, "data": {"id": data_id}}


# ── 401: falta la firma ─────────────────────────────────────────────────────
@pytest.mark.parametrize("tipo", [PREAPPROVAL, COBRO])
def test_sin_firma_es_401_y_no_consulta_mp(monkeypatch, tipo):
    llamadas = _mock_mp(monkeypatch)

    respuesta = _app().post("/api/v1/mp/webhook", json=_body(tipo, "123456"))

    assert respuesta.status_code == 401, respuesta.text
    assert respuesta.json()["detail"] == "Firma inválida"
    assert llamadas == [], "sin firma no se puede tocar MP"


# ── 401: firma inválida, vencida o de otro recurso ──────────────────────────
@pytest.mark.parametrize("tipo", [PREAPPROVAL, COBRO])
def test_firma_con_otro_secreto_es_401(monkeypatch, tipo):
    llamadas = _mock_mp(monkeypatch)
    headers = _firmar("123456", secreto="secreto-equivocado")

    respuesta = _app().post("/api/v1/mp/webhook", json=_body(tipo, "123456"),
                            headers=headers)

    assert respuesta.status_code == 401, respuesta.text
    assert llamadas == []


@pytest.mark.parametrize("tipo", [PREAPPROVAL, COBRO])
def test_firma_vencida_es_401(monkeypatch, tipo):
    """La tolerancia acota el replay: un `ts` de hace una hora no vale."""
    llamadas = _mock_mp(monkeypatch)
    headers = _firmar("123456", ts=int(time.time()) - 3600)

    respuesta = _app().post("/api/v1/mp/webhook", json=_body(tipo, "123456"),
                            headers=headers)

    assert respuesta.status_code == 401, respuesta.text
    assert llamadas == []


def test_firma_de_otro_data_id_es_401(monkeypatch):
    """La firma cubre `id:<data.id>`: la de otro recurso no sirve."""
    llamadas = _mock_mp(monkeypatch)
    headers = _firmar("999999")

    respuesta = _app().post("/api/v1/mp/webhook",
                            json=_body(PREAPPROVAL, "123456"), headers=headers)

    assert respuesta.status_code == 401, respuesta.text
    assert llamadas == []


# ── 503: no hay secreto (fail-closed) ───────────────────────────────────────
@pytest.mark.parametrize("tipo", [PREAPPROVAL, COBRO])
def test_sin_secreto_configurado_es_503(monkeypatch, tipo):
    monkeypatch.setattr(settings, "MERCADOPAGO_WEBHOOK_SECRET", "", raising=False)
    llamadas = _mock_mp(monkeypatch)

    respuesta = _app().post("/api/v1/mp/webhook", json=_body(tipo, "123456"),
                            headers=_firmar("123456"))

    assert respuesta.status_code == 503, respuesta.text
    assert llamadas == []


# ── 200: firma válida, sigue el flujo de siempre ────────────────────────────
@pytest.mark.parametrize("tipo", [PREAPPROVAL, COBRO])
def test_firma_valida_sigue_el_flujo(monkeypatch, tipo):
    """Con firma válida el aviso se procesa igual que antes (404 de MP -> 200)."""
    llamadas = _mock_mp(monkeypatch, status=404)

    respuesta = _app().post("/api/v1/mp/webhook", json=_body(tipo, "123456"),
                            headers=_firmar("123456"))

    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json() == {"ok": True, "resultado": "no_leido"}
    assert len(llamadas) == 1, "se consultó MP una vez con el token del servidor"


# ── Los topics que NO mueven plata siguen sin firma (no se tocaron) ─────────
@pytest.mark.parametrize("tipo", ["subscription_preapproval_plan", "plan",
                                  "invoice", ""])
def test_los_topics_ignorados_no_piden_firma(monkeypatch, tipo):
    llamadas = _mock_mp(monkeypatch)

    respuesta = _app().post("/api/v1/mp/webhook", json=_body(tipo, "123456"))

    assert respuesta.status_code == 200, respuesta.text
    assert llamadas == []


def test_sin_data_id_valido_el_topic_de_suscripcion_sigue_siendo_200(monkeypatch):
    """Sin `data.id` no hay manifest que firmar ni recurso que leer: se ignora."""
    llamadas = _mock_mp(monkeypatch)

    respuesta = _app().post("/api/v1/mp/webhook",
                            json={"type": PREAPPROVAL, "data": {}})

    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json() == {"ok": True, "resultado": "ignorado"}
    assert llamadas == []

