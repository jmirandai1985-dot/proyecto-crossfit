"""Cobro recurrente con MONTO DISTINTO al plan: no renueva y avisa al admin (#16).

Decisión D4: si el `transaction_amount` del cobro no es el precio del plan, el cobro
NO renueva el periodo. El pago se guarda igual (la plata entró), queda
`renovacion_aplicada=false` + `renovacion_motivo="monto_no_coincide"` y la campana
de los ADMINS del box recibe el aviso (mismo helper que
`services/pagos._alertar_admins`).

Corre contra la rama **TEST** (el fixture `db` falla cerrado) con Mercado Pago
mockeado (`httpx.MockTransport`) y la firma HMAC REAL del webhook. El escenario crea
su propio ADMIN para que el aviso sea determinista, y borra todo al final.

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_cobro_monto_distinto_integracion.py -q --noconftest
"""
import hashlib
import hmac
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import mp_webhook as api_mp                        # noqa: E402
from app.core.config import is_test_db_url, settings               # noqa: E402
from app.core.rate_limit import limiter                            # noqa: E402
from app.models.notificacion import Notificacion                   # noqa: E402
from app.models.pago import Pago                                   # noqa: E402
from app.models.plan import Plan                                   # noqa: E402
from app.models.suscripcion import EstadoSuscripcion, Suscripcion   # noqa: E402
from app.models.usuario import RolUsuario, Usuario                 # noqa: E402
from app.services import suscripciones_mp                          # noqa: E402
from app.utils.santiago import fecha_chile                         # noqa: E402

TENANT_ID = 1
TOKEN_MP = "token-de-prueba-monto-distinto"
PRECIO_PLAN = 44000
MONTO_COBRADO = 50000          # lo que "cobró" MP: distinto al precio del plan
CORREO = "monto.distinto.{sufijo}@webhook-monto-test.com"
CORREO_ADMIN = "admin.monto.{sufijo}@webhook-monto-test.com"

RESPUESTAS = {}


# ── Fixtures ─────────────────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def db():
    """Sesión contra la MISMA rama TEST que ve la API (falla cerrado)."""
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad "
                    "(define ENVIRONMENT=test / revisa .env.test)")
    print("\n[OK] base de datos de TEST confirmada\n")
    sesion = SessionLocal()
    yield sesion
    sesion.close()


@pytest.fixture(scope="module")
def cliente():
    from fastapi.testclient import TestClient

    from app.main import app
    return TestClient(app)


@pytest.fixture(autouse=True)
def _cuota_limpia():
    limiter.reset()
    yield


@pytest.fixture(scope="module", autouse=True)
def mercadopago_falso():
    """MP de mentira: token literal y `MockTransport`; NUNCA sale a la red."""
    parche = pytest.MonkeyPatch()
    parche.setattr(settings, "MERCADOPAGO_ACCESS_TOKEN", TOKEN_MP, raising=False)

    def handler(peticion: httpx.Request) -> httpx.Response:
        cuerpo = RESPUESTAS.get(peticion.url.path)
        if cuerpo is None:
            return httpx.Response(404, json={"message": "not found"})
        return httpx.Response(200, json=cuerpo)

    parche.setattr(api_mp, "TRANSPORT", httpx.MockTransport(handler))
    yield RESPUESTAS
    RESPUESTAS.clear()
    parche.undo()



# ── Utilidades ───────────────────────────────────────────────────────────────
def _sufijo() -> str:
    return f"{datetime.now():%Y%m%d%H%M%S%f}{uuid.uuid4().hex[:4]}"


def _rut_valido() -> str:
    cuerpo = str(10_000_000 + uuid.uuid4().int % 90_000_000)
    suma, multiplo = 0, 2
    for digito in reversed(cuerpo):
        suma += int(digito) * multiplo
        multiplo = 2 if multiplo == 7 else multiplo + 1
    resto = 11 - suma % 11
    dv = "0" if resto == 11 else ("K" if resto == 10 else str(resto))
    return f"{cuerpo}-{dv}"


def _firmar_aviso(data_id: str) -> dict:
    """Headers `x-signature` + `x-request-id` con la firma REAL (como MP)."""
    secreto = (settings.MERCADOPAGO_WEBHOOK_SECRET or "").strip()
    assert secreto, "MERCADOPAGO_WEBHOOK_SECRET vacío: no se puede firmar el aviso"
    ts = int(time.time())
    request_id = f"req-{uuid.uuid4().hex[:16]}"
    manifest = f"id:{data_id};request-id:{request_id};ts:{ts};"
    firma = hmac.new(secreto.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    return {"x-signature": f"ts={ts},v1={firma}", "x-request-id": request_id}


def _avisar(cliente, topic, recurso_id):
    """POST del aviso de MP firmado (el validador del backend NO se parchea)."""
    return cliente.post(
        f"/api/v1/mp/webhook?type={topic}&data.id={recurso_id}",
        json={"id": f"notif-{recurso_id}", "type": topic,
              "data": {"id": recurso_id}},
        headers=_firmar_aviso(recurso_id))


# ── Escenario ────────────────────────────────────────────────────────────────
def _crear_escenario(db):
    """Alumno + plan + suscripción ACTIVA con preapproval + un ADMIN del box."""
    sufijo = _sufijo()
    ahora = datetime.now(timezone.utc)

    usuario = Usuario(
        tenant_id=TENANT_ID, rut=_rut_valido(),
        nombre=f"Alumno monto {sufijo}", correo=CORREO.format(sufijo=sufijo),
        password_hash="no-se-usa-en-este-test", rol=RolUsuario.alumno,
        activo=True, estado="activo")
    admin = Usuario(
        tenant_id=TENANT_ID, rut=_rut_valido(),
        nombre=f"Admin monto {sufijo}",
        correo=CORREO_ADMIN.format(sufijo=sufijo),
        password_hash="no-se-usa-en-este-test", rol=RolUsuario.administrador,
        activo=True, estado="activo")
    db.add_all([usuario, admin])
    db.flush()

    plan = Plan(
        tenant_id=TENANT_ID, nombre=f"Plan monto {sufijo}", creditos=8,
        es_ilimitado=False, precio_clp=PRECIO_PLAN, duracion_dias=30, activo=True,
        es_comercial=True, es_estudiante=False,
        requiere_certificado_estudiante=False)
    db.add(plan)
    db.flush()

    preapproval_id = f"preap-monto-{sufijo}"
    # Periodo ABIERTO hace 20 días y vence en 10: el cobro de hoy cae FUERA de la
    # ventana del primer mes, así que lo único que puede impedir la renovación es
    # el monto (que es lo que prueba este archivo).
    suscripcion = Suscripcion(
        tenant_id=TENANT_ID, usuario_id=usuario.id, plan_id=plan.id,
        estado=EstadoSuscripcion.activo, creditos_totales=8,
        creditos_disponibles=8, fecha_inicio=ahora - timedelta(days=20),
        fecha_expiracion=ahora + timedelta(days=10),
        mp_preapproval_id=preapproval_id, mp_estado="authorized",
        mp_sincronizado_en=ahora - timedelta(days=20))
    db.add(suscripcion)
    db.commit()

    return {"usuario": usuario, "admin": admin, "plan": plan,
            "suscripcion": suscripcion, "preapproval_id": preapproval_id,
            "cobro_id": f"apcobro-monto-{sufijo}",
            "vencimiento_previo": suscripcion.fecha_expiracion}


def _borrar_escenario(db, datos):
    """Borra TODO lo que creó el escenario (aunque el test falle)."""
    db.rollback()
    try:
        usuario_id = int(datos["usuario"].id)
        admin_id = int(datos["admin"].id)
        plan_id = int(datos["plan"].id)
        suscripcion_id = int(datos["suscripcion"].id)
    except Exception as error:  # pragma: no cover - sólo si el test rompió la BD
        db.rollback()
        print(f"\n[WARN] no se pudo releer el escenario del monto: {error}")
        return
    try:
        referencia = f"ap:{datos['cobro_id']}"
        db.execute(text("DELETE FROM notificaciones WHERE alumno_id IN (:u, :a)"),
                   {"u": usuario_id, "a": admin_id})
        # El aviso del admin se busca por la REFERENCIA del cobro (otros admins del
        # box también lo recibieron): es lo único que lo distingue.
        db.execute(text("DELETE FROM notificaciones "
                        "WHERE tipo = 'monto_no_coincide' AND mensaje LIKE :ref"),
                   {"ref": f"%{referencia}%"})
        db.execute(text("DELETE FROM notificaciones_enviadas WHERE alumno_id = :u"),
                   {"u": usuario_id})
        db.execute(text("DELETE FROM pagos_eventos WHERE recurso_id IN (:pre, :cobro)"),
                   {"pre": datos["preapproval_id"], "cobro": datos["cobro_id"]})
        db.execute(text("DELETE FROM transacciones_financieras "
                        "WHERE referencia_tipo = 'suscripcion' AND referencia_id = :s"),
                   {"s": suscripcion_id})
        db.execute(text("DELETE FROM pagos WHERE usuario_id = :u"), {"u": usuario_id})
        db.execute(text("DELETE FROM suscripciones WHERE usuario_id = :u"),
                   {"u": usuario_id})
        db.execute(text("DELETE FROM usuarios WHERE id IN (:u, :a)"),
                   {"u": usuario_id, "a": admin_id})
        db.execute(text("DELETE FROM planes WHERE id = :p"), {"p": plan_id})
        db.commit()
    except Exception as error:  # pragma: no cover
        db.rollback()
        print(f"\n[WARN] no se pudo limpiar el escenario del monto: {error}")


@pytest.fixture
def escenario(db):
    datos = _crear_escenario(db)
    yield datos
    _borrar_escenario(db, datos)



# ── Payload de MP (mock) ────────────────────────────────────────────────────
def _cobro(escenario, monto=MONTO_COBRADO):
    """`GET /authorized_payments/{id}`: cobro aprobado con OTRO monto que el plan."""
    ahora = datetime.now(timezone.utc)
    return {
        "id": escenario["cobro_id"],
        "preapproval_id": escenario["preapproval_id"],
        "status": "processed",
        "transaction_amount": monto,
        "currency_id": "CLP",
        "date_created": (ahora - timedelta(days=20)).isoformat(),
        "payment": {"id": f"pago-{escenario['cobro_id']}", "status": "approved",
                    "status_detail": "accredited", "payment_method_id": "visa",
                    "payment_type_id": "credit_card",
                    "date_approved": ahora.isoformat()},
    }


# ── El caso de #16 contra TEST ──────────────────────────────────────────────
def test_un_cobro_con_monto_distinto_no_renueva_y_avisa_al_admin(
        cliente, db, escenario):
    """D4: el pago queda, el periodo NO se mueve y el admin recibe el aviso."""
    suscripcion_id = escenario["suscripcion"].id
    usuario_id = escenario["usuario"].id
    admin_id = escenario["admin"].id
    referencia = f"ap:{escenario['cobro_id']}"

    RESPUESTAS[f"/authorized_payments/{escenario['cobro_id']}"] = _cobro(escenario)

    respuesta = _avisar(cliente, "subscription_authorized_payment",
                        escenario["cobro_id"])

    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["resultado"] == \
        suscripciones_mp.RESULTADO_MONTO_NO_COINCIDE

    # 1) El PAGO se guarda igual: la plata entró y hay que verla.
    db.expire_all()
    pago = (db.query(Pago)
            .filter(Pago.external_reference == referencia).first())
    assert pago is not None, "el cobro se registra aunque no renueve"
    assert pago.monto_clp == MONTO_COBRADO
    assert pago.estado == "aprobado"
    assert pago.detalle_json["renovacion_aplicada"] is False
    assert pago.detalle_json["renovacion_motivo"] == \
        suscripciones_mp.MOTIVO_MONTO_NO_COINCIDE

    # 2) El PERIODO no se movió (esto es lo que protege D4).
    db.expire_all()
    suscripcion = (db.query(Suscripcion)
                   .filter(Suscripcion.id == suscripcion_id).first())
    assert suscripcion.fecha_expiracion == escenario["vencimiento_previo"], (
        "un cobro con otro monto no puede correr el vencimiento: "
        f"{fecha_chile(escenario['vencimiento_previo'])} -> "
        f"{fecha_chile(suscripcion.fecha_expiracion)}")

    # 3) El ADMIN del box recibe el aviso (campana), con los dos montos.
    db.expire_all()
    avisos = (db.query(Notificacion)
              .filter(Notificacion.alumno_id == admin_id,
                      Notificacion.tipo
                      == suscripciones_mp.TIPO_AVISO_ADMIN_MONTO_NO_COINCIDE)
              .all())
    assert len(avisos) == 1, "el admin tiene que enterarse del monto raro"
    assert referencia in avisos[0].mensaje
    assert "$50.000" in avisos[0].mensaje
    assert "$44.000" in avisos[0].mensaje
    assert avisos[0].leida is False

    # 4) El ALUMNO no recibe comprobante: no hubo renovación.
    db.expire_all()
    assert (db.query(Notificacion)
            .filter(Notificacion.alumno_id == usuario_id).all()) == []

