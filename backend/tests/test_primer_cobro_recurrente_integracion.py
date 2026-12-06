"""El PRIMER cobro recurrente no duplica el mes (hallazgo #1 / D1) — TEST real.

D1: la autorización de MP abre el periodo (`_abrir_periodo`) y ese periodo ES el
primer mes pagado. El primer cobro del `preapproval` se registra con
`renovacion_aplicada=true` y `renovacion_motivo="incluido_en_apertura"` y **NO**
extiende la fecha. Antes, el alumno pagaba un mes y recibía dos.

Se cubren las DOS secuencias posibles de llegada de los avisos:

  A. `subscription_preapproval authorized` → `subscription_authorized_payment`:
     queda un solo mes (el que abrió la autorización).
  B. `subscription_authorized_payment` → `subscription_preapproval authorized`:
     el cobro no extiende y, cuando llega la autorización, `_abrir_periodo` abre
     UN solo periodo (no pisa ni suma un segundo mes).
  C. Un SEGUNDO cobro (mes siguiente) sigue extendiendo como hoy (D3).

Corre contra la rama **TEST** (el fixture `db` falla cerrado) con Mercado Pago
mockeado (`httpx.MockTransport`) y la firma HMAC REAL del webhook.

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_primer_cobro_recurrente_integracion.py -q --noconftest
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
from app.models.pago import Pago                                   # noqa: E402
from app.models.plan import Plan                                   # noqa: E402
from app.models.suscripcion import EstadoSuscripcion, Suscripcion   # noqa: E402
from app.models.usuario import RolUsuario, Usuario                 # noqa: E402
from app.services import suscripciones_mp                          # noqa: E402
from app.utils.santiago import (                                   # noqa: E402
    fecha_chile, fin_de_plan_chile, hoy_santiago,
)

TENANT_ID = 1
TOKEN_MP = "token-de-prueba-primer-cobro"
CORREO = "primer.cobro.{sufijo}@webhook-primer-cobro-test.com"

# Respuestas de MP por path (las reescribe cada test). El handler corre en memoria.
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
    """El webhook tiene cuota propia por IP y todos los casos usan la misma."""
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
def _crear_escenario(db, *, alta_hace_dias=1):
    """Alumno + plan + suscripción `pendiente` VINCULADA al preapproval de MP.

    La fila arranca como la deja el alta (`POST /pagos/suscripcion`): `pendiente`,
    con `mp_preapproval_id` y SIN `mp_sincronizado_en` (todavía no llegó ningún
    aviso de MP). `fecha_inicio` es la del alta (hace `alta_hace_dias` días).
    """
    sufijo = _sufijo()
    ahora = datetime.now(timezone.utc)
    inicio = ahora - timedelta(days=alta_hace_dias)

    usuario = Usuario(
        tenant_id=TENANT_ID, rut=_rut_valido(),
        nombre=f"Alumno primer cobro {sufijo}",
        correo=CORREO.format(sufijo=sufijo),
        password_hash="no-se-usa-en-este-test", rol=RolUsuario.alumno,
        activo=True, estado="activo")
    db.add(usuario)
    db.flush()

    plan = Plan(
        tenant_id=TENANT_ID, nombre=f"Plan primer cobro {sufijo}", creditos=8,
        es_ilimitado=False, precio_clp=44000, duracion_dias=30, activo=True,
        es_comercial=True, es_estudiante=False,
        requiere_certificado_estudiante=False)
    db.add(plan)
    db.flush()

    preapproval_id = f"preap-primero-{sufijo}"
    suscripcion = Suscripcion(
        tenant_id=TENANT_ID, usuario_id=usuario.id, plan_id=plan.id,
        estado=EstadoSuscripcion.pendiente, creditos_totales=8,
        creditos_disponibles=8, fecha_inicio=inicio,
        fecha_expiracion=fin_de_plan_chile(inicio, plan.duracion_dias),
        mp_preapproval_id=preapproval_id)
    db.add(suscripcion)
    db.commit()

    return {"usuario": usuario, "plan": plan, "suscripcion": suscripcion,
            "correo": usuario.correo, "preapproval_id": preapproval_id,
            "cobro_id": f"apcobro-primero-{sufijo}",
            "vencimiento_alta": suscripcion.fecha_expiracion}


def _borrar_escenario(db, datos):
    """Borra TODO lo que creó el escenario (aunque el test falle)."""
    db.rollback()
    try:
        usuario_id = int(datos["usuario"].id)
        plan_id = int(datos["plan"].id)
        suscripcion_id = int(datos["suscripcion"].id)
    except Exception as error:  # pragma: no cover - sólo si el test rompió la BD
        db.rollback()
        print(f"\n[WARN] no se pudo releer el escenario del primer cobro: {error}")
        return
    try:
        db.execute(text("DELETE FROM notificaciones WHERE alumno_id = :u"),
                   {"u": usuario_id})
        db.execute(text("DELETE FROM notificaciones_enviadas WHERE alumno_id = :u"),
                   {"u": usuario_id})
        db.execute(text("DELETE FROM pagos_eventos "
                        "WHERE recurso_id IN (:pre, :cobro)"),
                   {"pre": datos["preapproval_id"], "cobro": datos["cobro_id"]})
        db.execute(text("DELETE FROM transacciones_financieras "
                        "WHERE referencia_tipo = 'suscripcion' AND referencia_id = :s"),
                   {"s": suscripcion_id})
        db.execute(text("DELETE FROM pagos WHERE usuario_id = :u"), {"u": usuario_id})
        db.execute(text("DELETE FROM suscripciones WHERE usuario_id = :u"),
                   {"u": usuario_id})
        db.execute(text("DELETE FROM usuarios WHERE id = :u"), {"u": usuario_id})
        db.execute(text("DELETE FROM planes WHERE id = :p"), {"p": plan_id})
        db.commit()
    except Exception as error:  # pragma: no cover
        db.rollback()
        print(f"\n[WARN] no se pudo limpiar el escenario del primer cobro: {error}")


@pytest.fixture
def escenario(db):
    """Escenario del test; se borra SIEMPRE al final."""
    datos = _crear_escenario(db)
    yield datos
    _borrar_escenario(db, datos)


# ── Payloads de MP (mock) ────────────────────────────────────────────────────
def _preapproval(escenario, status="authorized"):
    """`GET /preapproval/{id}`: el vínculo con la fila es `sus:<id>`."""
    return {
        "id": escenario["preapproval_id"],
        "status": status,
        "payer_email": escenario["correo"],
        "external_reference": f"sus:{escenario['suscripcion'].id}",
        "auto_recurring": {"transaction_amount": 44000, "currency_id": "CLP",
                           "frequency": 1, "frequency_type": "months"},
        "date_created": "2026-05-01T09:00:00.000-04:00",
    }


def _cobro(escenario, *, cobro_id=None, pagado=None):
    """`GET /authorized_payments/{id}`: un cobro aprobado del preapproval."""
    cobro_id = cobro_id or escenario["cobro_id"]
    pagado = pagado or datetime.now(timezone.utc)
    return {
        "id": cobro_id,
        "preapproval_id": escenario["preapproval_id"],
        "status": "processed",
        "transaction_amount": 44000,
        "currency_id": "CLP",
        "date_created": "2026-05-12T10:00:00.000-04:00",
        "payment": {"id": f"pago-{cobro_id}", "status": "approved",
                    "status_detail": "accredited", "payment_method_id": "visa",
                    "payment_type_id": "credit_card",
                    "date_approved": pagado.isoformat()},
    }


def _avisar_cobro(cliente, escenario, *, cobro_id=None, pagado=None) -> str:
    cobro_id = cobro_id or escenario["cobro_id"]
    RESPUESTAS[f"/authorized_payments/{cobro_id}"] = _cobro(
        escenario, cobro_id=cobro_id, pagado=pagado)
    respuesta = _avisar(cliente, "subscription_authorized_payment", cobro_id)
    assert respuesta.status_code == 200, respuesta.text
    return respuesta.json()["resultado"]


# ── Lectura de la base (el commit lo hizo el WEBHOOK, en otra sesión) ───────
def _suscripcion(db, suscripcion_id):
    db.expire_all()
    return (db.query(Suscripcion)
            .filter(Suscripcion.id == suscripcion_id).first())


def _pagos(db, usuario_id):
    db.expire_all()
    return (db.query(Pago).filter(Pago.usuario_id == usuario_id)
            .order_by(Pago.id).all())


# ── A. Autorización → PRIMER cobro: un solo mes ─────────────────────────────
def test_autorizacion_y_despues_el_primer_cobro_dejan_un_solo_mes(cliente, db,
                                                                 escenario):
    """La autorización abre el periodo y el primer cobro NO lo extiende (D1)."""
    suscripcion_id = escenario["suscripcion"].id
    usuario_id = escenario["usuario"].id
    duracion = escenario["plan"].duracion_dias

    # 1) El `preapproval` se autoriza ⇒ `_abrir_periodo` arranca el mes HOY.
    RESPUESTAS[f"/preapproval/{escenario['preapproval_id']}"] = _preapproval(
        escenario, "authorized")
    aviso = _avisar(cliente, "subscription_preapproval",
                    escenario["preapproval_id"])
    assert aviso.status_code == 200, aviso.text
    assert aviso.json()["resultado"] == "actualizada"

    suscripcion = _suscripcion(db, suscripcion_id)
    assert suscripcion.estado is EstadoSuscripcion.activo
    apertura = fin_de_plan_chile(hoy_santiago(), duracion)
    assert suscripcion.fecha_expiracion == apertura, (
        "la autorización abre el primer mes: vence a los "
        f"{duracion} días desde hoy")

    # 2) Llega el PRIMER cobro (aprobado hoy) ⇒ se registra y NO extiende.
    assert _avisar_cobro(cliente, escenario) == "cobro_registrado"

    pagos = _pagos(db, usuario_id)
    assert len(pagos) == 1
    assert pagos[0].estado == "aprobado"
    assert pagos[0].detalle_json[suscripciones_mp.CLAVE_RENOVACION_APLICADA] is True
    assert suscripciones_mp.estado_motivo_renovacion(pagos[0]) == \
        suscripciones_mp.MOTIVO_INCLUIDO_EN_APERTURA

    suscripcion = _suscripcion(db, suscripcion_id)
    assert suscripcion.fecha_expiracion == apertura, (
        "el primer cobro NO puede correr la fecha: pagaría un mes y recibiría dos")
    # Un mes, no dos: el vencimiento NO es `hoy + 2 * duración`.
    assert suscripcion.fecha_expiracion != fin_de_plan_chile(
        hoy_santiago() + timedelta(days=duracion), duracion)


# ── B. PRIMER cobro → autorización: un solo periodo ────────────────────────
def test_el_primer_cobro_antes_de_la_autorizacion_no_suma_un_segundo_mes(
        cliente, db, escenario):
    """El cobro llega primero: no extiende y la autorización abre UN periodo."""
    suscripcion_id = escenario["suscripcion"].id
    usuario_id = escenario["usuario"].id
    duracion = escenario["plan"].duracion_dias
    vencimiento_alta = escenario["vencimiento_alta"]

    # 1) El cobro aprobado llega ANTES de que MP avise la autorización.
    assert _avisar_cobro(cliente, escenario) == "cobro_registrado"

    pagos = _pagos(db, usuario_id)
    assert len(pagos) == 1
    assert pagos[0].detalle_json[suscripciones_mp.CLAVE_RENOVACION_APLICADA] is True
    assert suscripciones_mp.estado_motivo_renovacion(pagos[0]) == \
        suscripciones_mp.MOTIVO_INCLUIDO_EN_APERTURA
    suscripcion = _suscripcion(db, suscripcion_id)
    assert suscripcion.estado is EstadoSuscripcion.pendiente, (
        "sin autorización la fila sigue pendiente: el cobro no da acceso solo")
    assert suscripcion.fecha_expiracion == vencimiento_alta, (
        "el cobro no puede extender una fecha que todavía no abrió nadie")

    # 2) Llega la autorización ⇒ `_abrir_periodo` abre UN solo periodo (hoy + 30).
    RESPUESTAS[f"/preapproval/{escenario['preapproval_id']}"] = _preapproval(
        escenario, "authorized")
    aviso = _avisar(cliente, "subscription_preapproval",
                    escenario["preapproval_id"])
    assert aviso.status_code == 200, aviso.text
    assert aviso.json()["resultado"] == "actualizada"

    suscripcion = _suscripcion(db, suscripcion_id)
    assert suscripcion.estado is EstadoSuscripcion.activo
    assert fecha_chile(suscripcion.fecha_inicio) == hoy_santiago()
    assert suscripcion.fecha_expiracion == fin_de_plan_chile(
        hoy_santiago(), duracion), (
        "la autorización abre el periodo UNA vez: no suma el mes del cobro "
        "que ya había llegado")
    # El cobro sigue marcado como incluido en la apertura (un solo mes pagado).
    pagos = _pagos(db, usuario_id)
    assert len(pagos) == 1
    assert suscripciones_mp.estado_motivo_renovacion(pagos[0]) == \
        suscripciones_mp.MOTIVO_INCLUIDO_EN_APERTURA


# ── C. El cobro del mes SIGUIENTE sí extiende (D3, sin cambios) ────────────
def test_el_segundo_cobro_sigue_renovando_el_periodo(cliente, db, escenario):
    """D1 toca SÓLO el primer cobro: el siguiente corre la fecha como siempre."""
    suscripcion_id = escenario["suscripcion"].id
    usuario_id = escenario["usuario"].id
    duracion = escenario["plan"].duracion_dias

    RESPUESTAS[f"/preapproval/{escenario['preapproval_id']}"] = _preapproval(
        escenario, "authorized")
    assert _avisar(cliente, "subscription_preapproval",
                   escenario["preapproval_id"]).status_code == 200
    primero = _suscripcion(db, suscripcion_id).fecha_expiracion

    assert _avisar_cobro(cliente, escenario) == "cobro_registrado"
    assert _suscripcion(db, suscripcion_id).fecha_expiracion == primero

    segundo_cobro = f"{escenario['cobro_id']}-mes2"
    assert _avisar_cobro(cliente, escenario, cobro_id=segundo_cobro) == \
        "cobro_registrado"

    suscripcion = _suscripcion(db, suscripcion_id)
    assert suscripcion.fecha_expiracion == fin_de_plan_chile(
        fecha_chile(primero) or hoy_santiago(), duracion)
    assert len(_pagos(db, usuario_id)) == 2

    pagos = _pagos(db, usuario_id)
    assert suscripciones_mp.estado_motivo_renovacion(pagos[1]) is None, (
        "el motivo `incluido_en_apertura` es SÓLO del primer cobro")
    assert pagos[1].detalle_json[suscripciones_mp.CLAVE_RENOVACION_APLICADA] is True
