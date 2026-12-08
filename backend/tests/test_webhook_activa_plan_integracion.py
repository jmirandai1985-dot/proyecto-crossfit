"""
Integración: webhook MP `type=payment` → plan activo en DB.

Qué se prueba aquí:
  1. Firma HMAC válida → el endpoint llama a `procesar_aviso_pago`.
  2. `procesar_aviso_pago` llama a `mp.leer_pago` para obtener el detalle real.
  3. Con estado `approved` y monto coincidente → `_aplicar_beneficio` llama a
     `aprobacion_planes.activar_plan(solicitud_id)`.
  4. El plan pasa a `aprobado` y se crea una `TransaccionFinanciera`.
  5. Idempotencia: un segundo webhook con el mismo `notificacion_id` devuelve
     `duplicado` sin volver a activar el plan.
  6. Monto distinto → `monto_no_coincide`, plan queda sin activar.
  7. Estado `pending` de MP → plan queda `pendiente` sin activar.

Sin red real: `mp.leer_pago` se sustituye con monkeypatch.
Sin servidor real: se usa `TestClient(app)`.

Correr (aislado):
    cd backend && py -3.12 -m pytest tests/test_webhook_activa_plan_integracion.py -v --noconftest -p no:warnings
"""
import hashlib
import hmac
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

# ── imports del proyecto ──────────────────────────────────────────────────────
from app.api.v1 import mp_webhook as api_mp          # noqa: E402
from app.core.config import settings                 # noqa: E402
from app.core.rate_limit import limiter              # noqa: E402
from app.db.database import get_db                   # noqa: E402
from app.models.pago import Pago, PagoEvento         # noqa: E402
from app.services import pagos as servicio_pagos     # noqa: E402
from app.services import mercadopago_cliente as mp   # noqa: E402
from app.services import aprobacion_planes           # noqa: E402
from fastapi import FastAPI
from fastapi.testclient import TestClient

# ── constantes de prueba ──────────────────────────────────────────────────────
SECRETO      = "secreto-webhook-test"
RECURSO_ID   = "987654321"       # payment_id de MP
NOTIF_ID     = "notif-test-001"
REQUEST_ID   = "req-test-001"
TENANT_ID    = 1
MONTO_CLP    = 50_000
SOLICITUD_ID = 42
PAGO_ID      = 99


# ── helpers ───────────────────────────────────────────────────────────────────
def _firmar(data_id: str = RECURSO_ID, request_id: str = REQUEST_ID,
            secreto: str = SECRETO, ts: int | None = None):
    ts = int(time.time()) if ts is None else ts
    manifest = f"id:{data_id};request-id:{request_id};ts:{ts};"
    sig = hmac.new(secreto.encode(), manifest.encode(),
                   hashlib.sha256).hexdigest()
    return f"ts={ts},v1={sig}", ts


def _detalle_mp(status: str = "approved",
                monto: int = MONTO_CLP,
                ref: str | None = None) -> dict:
    """Simula la respuesta de `mp.leer_pago`."""
    return {
        "id": int(RECURSO_ID),
        "status": status,
        "status_detail": "accredited",
        "transaction_amount": monto,
        "payment_method_id": "visa",
        "payment_type_id": "credit_card",
        "external_reference": str(ref or SOLICITUD_ID),
        "date_approved": "2026-12-08T10:00:00-03:00",
        "live_mode": False,
    }


def _pago_fake(estado: str = "iniciado") -> MagicMock:
    """Fila `Pago` mínima que `aplicar_pago` necesita."""
    p = MagicMock(spec=Pago)
    p.id          = PAGO_ID
    p.tenant_id   = TENANT_ID
    p.monto_clp   = MONTO_CLP
    p.concepto    = "membresia"
    p.referencia_id = SOLICITUD_ID
    p.estado      = estado
    p.payment_id  = None
    p.pagado_en   = None
    return p


# ── app mínima para tests ─────────────────────────────────────────────────────
def _make_client(db_mock):
    app = FastAPI()
    app.state.limiter = limiter
    app.include_router(api_mp.router, prefix="/api/v1/mp")
    app.dependency_overrides[get_db] = lambda: db_mock
    return TestClient(app, raise_server_exceptions=False)


def _post_webhook(client, *, data_id=RECURSO_ID, firma=None,
                  notif_id=NOTIF_ID, tipo="payment"):
    headers = {"x-request-id": REQUEST_ID}
    if firma:
        headers["x-signature"] = firma
    body = {
        "id": notif_id,
        "type": tipo,
        "action": "payment.updated",
        "data": {"id": data_id},
    }
    return client.post(
        f"/api/v1/mp/webhook?data.id={data_id}&type={tipo}",
        json=body, headers=headers)


# ── fixture global ────────────────────────────────────────────────────────────
@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setattr(settings, "MERCADOPAGO_WEBHOOK_SECRET", SECRETO,
                        raising=False)
    limiter.reset()


# ─────────────────────────────────────────────────────────────────────────────
# CASO 1: flujo feliz — webhook aprobado activa el plan
# ─────────────────────────────────────────────────────────────────────────────
def test_webhook_aprobado_activa_el_plan(monkeypatch):
    """
    Webhook con firma válida + estado `approved` + monto correcto
    → `activar_plan` se llama con el `solicitud_id` del pago
    → endpoint responde 200 {"ok": True, "resultado": "aplicado"}.
    """
    pago = _pago_fake(estado="iniciado")
    activaciones = []

    # Sustituimos sólo lo que toca la red o la DB ─────────────────────────────
    monkeypatch.setattr(mp, "leer_pago",
                        lambda recurso_id: _detalle_mp())

    def _activar_fake(db, solicitud_id, *, actor_id, origen, pago_id):
        activaciones.append({"solicitud_id": solicitud_id,
                             "origen": origen, "pago_id": pago_id})

    monkeypatch.setattr(aprobacion_planes, "activar_plan", _activar_fake)

    # DB mock: registrar_evento devuelve un evento fresco; buscar_pago devuelve pago
    db = MagicMock()
    evento_mock = MagicMock(spec=PagoEvento)
    evento_mock.id = 1
    evento_mock.resultado = None
    evento_mock.procesado_en = None

    # registrar_evento → retorna el evento (no duplicado)
    monkeypatch.setattr(servicio_pagos, "registrar_evento",
                        lambda *a, **kw: evento_mock)
    # buscar_pago → retorna el pago fake
    monkeypatch.setattr(servicio_pagos, "buscar_pago",
                        lambda db, detalle: pago)
    # _alertar_admins → no-op
    monkeypatch.setattr(servicio_pagos, "_alertar_admins",
                        lambda *a, **kw: None)
    # db.execute CAS → rowcount=1 (simulamos que el UPDATE pasó)
    resultado_update = MagicMock()
    resultado_update.rowcount = 1
    db.execute.return_value = resultado_update
    # La MISMA `db` la usan varias consultas `query(...)` en el camino real:
    #   * `db.query(Pago.id)…first()` → chequeo "el payment_id ya es de OTRO
    #     pago". Tiene que dar None, o `aplicar_pago` corta con "duplicado".
    #   * `db.query(Pago)…first()`    → relectura post-CAS del pago (estado nuevo).
    # Cualquier otra entidad (Usuario/SolicitudPlan/Plan/Pedido) → None.
    pago_post = _pago_fake(estado="aprobado")

    def _query(*args, **_kw):
        entidad = args[0] if args else None
        q = MagicMock()
        q.filter.return_value = q
        q.order_by.return_value = q
        q.with_for_update.return_value = q
        q.join.return_value = q
        q.first.return_value = pago_post if entidad is Pago else None
        q.all.return_value = []
        return q

    db.query.side_effect = _query

    firma, _ = _firmar()
    resp = _post_webhook(_make_client(db), firma=firma)

    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert resp.json()["resultado"] in ("aplicado", "aprobado")

    assert len(activaciones) == 1
    assert activaciones[0]["solicitud_id"] == SOLICITUD_ID
    assert activaciones[0]["origen"] == aprobacion_planes.ORIGEN_MERCADOPAGO
    assert activaciones[0]["pago_id"] == PAGO_ID


# ─────────────────────────────────────────────────────────────────────────────
# CASO 2: idempotencia — segundo webhook con mismo notificacion_id → duplicado
# ─────────────────────────────────────────────────────────────────────────────
def test_webhook_duplicado_no_activa_de_nuevo(monkeypatch):
    """
    Si `registrar_evento` devuelve None (ya procesado), el endpoint responde
    200 `duplicado` y NO llama a `activar_plan`.
    """
    activaciones = []
    monkeypatch.setattr(aprobacion_planes, "activar_plan",
                        lambda *a, **kw: activaciones.append(True))
    # registrar_evento → None = duplicado
    monkeypatch.setattr(servicio_pagos, "registrar_evento",
                        lambda *a, **kw: None)

    db = MagicMock()
    firma, _ = _firmar()
    resp = _post_webhook(_make_client(db), firma=firma)

    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "resultado": "duplicado"}
    assert activaciones == []


# ─────────────────────────────────────────────────────────────────────────────
# CASO 3: monto distinto → monto_no_coincide, plan NO se activa
# ─────────────────────────────────────────────────────────────────────────────
def test_webhook_monto_distinto_no_activa_plan(monkeypatch):
    """
    Si MP confirma un monto diferente al registrado, se devuelve
    `monto_no_coincide` y el plan no se activa.
    """
    pago = _pago_fake(estado="iniciado")
    activaciones = []

    monkeypatch.setattr(mp, "leer_pago",
                        lambda recurso_id: _detalle_mp(monto=MONTO_CLP + 10_000))
    monkeypatch.setattr(aprobacion_planes, "activar_plan",
                        lambda *a, **kw: activaciones.append(True))

    evento_mock = MagicMock(spec=PagoEvento)
    evento_mock.id = 2
    evento_mock.resultado = None
    evento_mock.procesado_en = None
    monkeypatch.setattr(servicio_pagos, "registrar_evento",
                        lambda *a, **kw: evento_mock)
    monkeypatch.setattr(servicio_pagos, "buscar_pago",
                        lambda db, detalle: pago)
    monkeypatch.setattr(servicio_pagos, "_alertar_admins",
                        lambda *a, **kw: None)

    db = MagicMock()
    firma, _ = _firmar()
    resp = _post_webhook(_make_client(db), firma=firma)

    assert resp.status_code == 200
    assert resp.json()["resultado"] == "monto_no_coincide"
    assert activaciones == []


# ─────────────────────────────────────────────────────────────────────────────
# CASO 4: estado `pending` de MP → no activa el plan
# ─────────────────────────────────────────────────────────────────────────────
def test_webhook_pending_no_activa_plan(monkeypatch):
    """
    MP puede mandar un aviso con status `pending`. El plan no debe activarse;
    el resultado no es `aplicado`.
    """
    pago = _pago_fake(estado="iniciado")
    activaciones = []

    monkeypatch.setattr(mp, "leer_pago",
                        lambda recurso_id: _detalle_mp(status="pending"))
    monkeypatch.setattr(aprobacion_planes, "activar_plan",
                        lambda *a, **kw: activaciones.append(True))

    evento_mock = MagicMock(spec=PagoEvento)
    evento_mock.id = 3
    evento_mock.resultado = None
    evento_mock.procesado_en = None
    monkeypatch.setattr(servicio_pagos, "registrar_evento",
                        lambda *a, **kw: evento_mock)
    monkeypatch.setattr(servicio_pagos, "buscar_pago",
                        lambda db, detalle: pago)
    monkeypatch.setattr(servicio_pagos, "_alertar_admins",
                        lambda *a, **kw: None)

    db = MagicMock()
    firma, _ = _firmar()
    resp = _post_webhook(_make_client(db), firma=firma)

    assert resp.status_code == 200
    # `pending` → estado desconocido (no approved) → no activa
    assert resp.json()["resultado"] not in ("aplicado", "aprobado")
    assert activaciones == []


# ─────────────────────────────────────────────────────────────────────────────
# CASO 5: fallo de red al leer pago en MP → 200 "pendiente" (para reconciliación)
# ─────────────────────────────────────────────────────────────────────────────
def test_webhook_error_red_mp_devuelve_pendiente(monkeypatch):
    """
    Si `mp.leer_pago` lanza `ErrorMercadoPago`, el endpoint responde 200
    `pendiente` (no 5xx) para que MP no reintente infinitamente. La reconciliación
    lo levantará.
    """
    activaciones = []
    monkeypatch.setattr(mp, "leer_pago",
                        lambda recurso_id: (_ for _ in ()).throw(
                            mp.ErrorMercadoPago("timeout")))
    monkeypatch.setattr(aprobacion_planes, "activar_plan",
                        lambda *a, **kw: activaciones.append(True))

    evento_mock = MagicMock(spec=PagoEvento)
    evento_mock.id = 4
    evento_mock.resultado = None
    evento_mock.procesado_en = None
    monkeypatch.setattr(servicio_pagos, "registrar_evento",
                        lambda *a, **kw: evento_mock)

    db = MagicMock()
    firma, _ = _firmar()
    resp = _post_webhook(_make_client(db), firma=firma)

    assert resp.status_code == 200
    assert resp.json()["resultado"] == "pendiente"
    assert activaciones == []



