"""Avisos al alumno por el cobro recurrente de Mercado Pago (campana + correo).

Qué fija este archivo (integración contra la MISMA rama TEST que ve la API, con
Mercado Pago mockeado: `httpx.MockTransport`, nunca sale a la red):

  1. Cobro APROBADO con la renovación APLICADA: 1 comprobante (aviso + correo).
  2. El MISMO cobro aprobado otra vez (reintento de MP): no se repite nada.
  3. Cobro RECHAZADO: 1 aviso `cobro_rechazado` (texto neutro) + 1 correo.
  4. Reintento del mismo cobro rechazado: no se repite nada.
  5. CANCELACIÓN en MP: la suscripción SIGUE `activo` (conserva el periodo pagado)
     y sale 1 aviso `susc_cancelada` + 1 correo, con la fecha hasta la que hay acceso.
  6. PAUSA en MP: igual que la cancelación (`suscripcion_pausada`).
  7. Si el CORREO explota, el cobro y la renovación quedan intactos (un aviso nunca
     revierte el negocio).
  8. Ningún tipo nuevo pasa de 20 caracteres (`notificaciones.tipo`) ni de 50
     (`notificaciones_enviadas.tipo`), y coincide con el que espera la campana.
  9. Cobro aprobado con la renovación PENDIENTE: el webhook NO manda comprobante.
 10. La CONCILIACIÓN lo manda al aplicar la renovación, con la FECHA NUEVA.
 11. Dos pasadas de la conciliación: un solo comprobante (marca del pago).
 12. Si el correo del job falla, la renovación queda aplicada igual.
 13. La firma HMAC del webhook es OBLIGATORIA: un aviso con `x-signature` alterada
     responde 401 y no se procesa.

FIRMA DE LOS AVISOS (desde `cda6f38` los topics de suscripción la exigen): cada
POST lleva `x-signature` + `x-request-id` calculados con el
`MERCADOPAGO_WEBHOOK_SECRET` del entorno (`_firmar_aviso`, la misma lógica que
`tests/test_mp_webhook_suscripciones_integracion.py`). El validador del backend NO
se parchea: sin firma válida el webhook responde 401 `MissingSignatureHeader`, que
es exactamente lo que dejó este archivo en rojo.

PRIMER COBRO (hallazgo #1, decisión D1): el primer cobro del preapproval no
extiende un periodo que la autorización ya abrió. Acá eso NO cambia ninguna
aserción: el escenario fija `fecha_inicio = ahora` y el cobro mockeado se fecha
3 días atrás (`_date_created`), o sea que queda FUERA de los ±2 días de la
apertura y se trata como el mes siguiente (extiende), igual que antes. La fecha es
RELATIVA a propósito: el literal `2026-10-31` que había acá ya venció (date bomb).

`EMAIL_MODO=noop`: `email_service` NO abre SMTP y registra el intento como
`simulado` en `notificaciones_enviadas`; esa fila es la que cuenta como "correo".

    cd backend && py -3.12 -m pytest tests/test_avisos_cobro_recurrente.py -q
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
from app.models.notificacion_enviada import NotificacionEnviada    # noqa: E402
from app.models.pago import Pago                                   # noqa: E402
from app.models.plan import Plan                                   # noqa: E402
from app.models.suscripcion import EstadoSuscripcion, Suscripcion   # noqa: E402
from app.models.usuario import RolUsuario, Usuario                 # noqa: E402
from app.services import email_service                             # noqa: E402
from app.services import suscripciones_mp                          # noqa: E402
from app.utils.santiago import (                                   # noqa: E402
    fecha_chile, fin_de_plan_chile, fin_del_dia_chile, hoy_santiago,
)
from maintenance.reconciliar_renovaciones_mp import reconciliar     # noqa: E402

TENANT_ID = 1
TOKEN_MP = "token-de-prueba-avisos-cobro"
# `.format()` y no `%`: el `@` del correo después de un `%` es un formato inválido.
CORREO = "avisos.mp.{sufijo}@avisos-cobro-test.com"

# Respuestas de MP por path (el handler de `MockTransport` corre en memoria).
RESPUESTAS = {}


def _sufijo() -> str:
    return f"{datetime.now():%Y%m%d%H%M%S%f}{uuid.uuid4().hex[:4]}"


def _rut_valido() -> str:
    """RUT chileno válido y único (módulo 11), sin depender de datos de TEST."""
    cuerpo = str(10_000_000 + uuid.uuid4().int % 90_000_000)
    suma, multiplo = 0, 2
    for digito in reversed(cuerpo):
        suma += int(digito) * multiplo
        multiplo = 2 if multiplo == 7 else multiplo + 1
    resto = 11 - suma % 11
    dv = "0" if resto == 11 else ("K" if resto == 10 else str(resto))
    return f"{cuerpo}-{dv}"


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
    """La cuota del endpoint es 30/min y la IP de los tests es la misma."""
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


# ── Escenario (alumno + plan + suscripción) y su limpieza ────────────────────
def _crear_escenario(db, *, estado=EstadoSuscripcion.activo,
                     mp_estado="authorized", plan_creditos=8,
                     creditos_suscripcion=0, duracion_dias=30,
                     fecha_expiracion=None, con_preapproval=True):
    """Filas REALES en TEST; el fixture de abajo las borra siempre."""
    sufijo = _sufijo()
    ahora = datetime.now(timezone.utc)
    vencimiento = fecha_expiracion or fin_del_dia_chile(
        hoy_santiago() - timedelta(days=1))

    usuario = Usuario(
        tenant_id=TENANT_ID, rut=_rut_valido(),
        nombre=f"Alumno avisos MP {sufijo}",
        correo=CORREO.format(sufijo=sufijo),
        password_hash="no-se-usa-en-este-test", rol=RolUsuario.alumno,
        activo=True, estado="activo")
    db.add(usuario)
    db.flush()

    plan = Plan(
        tenant_id=TENANT_ID, nombre=f"Plan avisos MP {sufijo}",
        creditos=plan_creditos, es_ilimitado=False, precio_clp=44000,
        duracion_dias=duracion_dias, activo=True, es_comercial=True,
        es_estudiante=False, requiere_certificado_estudiante=False)
    db.add(plan)
    db.flush()

    preapproval_id = f"preap-avisos-{sufijo}"
    suscripcion = Suscripcion(
        tenant_id=TENANT_ID, usuario_id=usuario.id, plan_id=plan.id,
        estado=estado,
        creditos_totales=creditos_suscripcion,
        creditos_disponibles=creditos_suscripcion,
        fecha_inicio=ahora, fecha_expiracion=vencimiento,
        mp_preapproval_id=preapproval_id if con_preapproval else None,
        mp_estado=mp_estado)
    db.add(suscripcion)
    db.commit()

    return {"usuario": usuario, "plan": plan, "suscripcion": suscripcion,
            "correo": usuario.correo, "preapproval_id": preapproval_id,
            "cobro_id": f"apcobro-avisos-{sufijo}",
            "vencimiento_previo": vencimiento}


def _borrar_escenario(db, datos):
    """Borra TODO lo que creó `_crear_escenario` (aunque el test haya fallado)."""
    db.rollback()
    try:
        usuario_id = int(datos["usuario"].id)
        plan_id = int(datos["plan"].id)
    except Exception as error:  # pragma: no cover - sólo si el test rompió la BD
        db.rollback()
        print(f"\n[WARN] no se pudo releer el escenario de avisos: {error}")
        return
    try:
        # Primero lo que apunta al usuario (FKs): avisos, correos y cobros.
        db.execute(text("DELETE FROM notificaciones WHERE alumno_id = :u"),
                   {"u": usuario_id})
        db.execute(text("DELETE FROM notificaciones_enviadas WHERE alumno_id = :u"),
                   {"u": usuario_id})
        db.execute(text("DELETE FROM pagos WHERE usuario_id = :u"),
                   {"u": usuario_id})
        db.execute(text("DELETE FROM suscripciones WHERE usuario_id = :u"),
                   {"u": usuario_id})
        db.execute(text("DELETE FROM usuarios WHERE id = :u"), {"u": usuario_id})
        db.execute(text("DELETE FROM planes WHERE id = :p"), {"p": plan_id})
        db.commit()
    except Exception as error:  # pragma: no cover - sólo si el test rompe la BD
        db.rollback()
        print(f"\n[WARN] no se pudo limpiar el escenario de avisos: {error}")


@pytest.fixture
def crear_escenario(db):
    """Fábrica del escenario; limpia todo al final (aunque el test falle)."""
    creados = []

    def _crear(**parametros):
        datos = _crear_escenario(db, **parametros)
        creados.append(datos)
        return datos

    yield _crear
    for datos in creados:
        _borrar_escenario(db, datos)


# ── Avisos de MP (mockeados) y lectura de lo que quedó en la base ────────────
def _date_created(*, dias_atras: int = 3, hora: int = 10) -> str:
    """`date_created` del cobro RELATIVO a hoy (antes: el literal `2026-10-31`).

    DATE BOMB: el escenario necesita que el cobro quede FUERA de la ventana de ±2
    días (`suscripciones_mp.DIAS_TOLERANCIA_PRIMER_COBRO`) alrededor de la apertura,
    para que cuente como el mes SIGUIENTE y extienda el periodo. Con una fecha fija
    eso dependía del calendario: al vencer el literal, el cobro quedaba a meses de
    la apertura y las aserciones de "extiende" dejaban de describir el caso real.
    Tres días atrás está SIEMPRE fuera de la ventana y siempre cerca de la apertura.
    """
    momento = datetime.now(timezone.utc) - timedelta(days=dias_atras)
    return momento.replace(hour=hora, minute=0, second=0,
                           microsecond=0).isoformat()


def _preapproval(escenario, status):
    return {
        "id": escenario["preapproval_id"],
        "status": status,
        "payer_email": escenario["correo"],
        "external_reference": None,
        "auto_recurring": {"transaction_amount": 44000, "currency_id": "CLP",
                           "frequency": 1, "frequency_type": "months"},
        "date_created": _date_created(hora=9),
    }


def _cobro(escenario, **extra):
    datos = {
        "id": escenario["cobro_id"],
        "preapproval_id": escenario["preapproval_id"],
        "status": "processed",
        "transaction_amount": 44000,
        "currency_id": "CLP",
        "date_created": _date_created(),
        "payment": {"id": f"pago-{escenario['cobro_id']}", "status": "approved",
                    "status_detail": "accredited",
                    "payment_method_id": "visa",
                    "payment_type_id": "credit_card"},
    }
    datos.update(extra)
    return datos


def _firmar_aviso(data_id: str) -> dict:
    """Headers `x-signature` + `x-request-id`, como los manda Mercado Pago.

    Misma lógica que `tests/test_mp_webhook_suscripciones_integracion.py` (commit
    `b55e292`): el manifest que valida el SDK
    (`WebhookSignatureValidator.validate`) es

        id:<data.id>;request-id:<x-request-id>;ts:<ts>;

    firmado con HMAC-SHA256 y el secreto de la aplicación
    (`MERCADOPAGO_WEBHOOK_SECRET`, del entorno — NUNCA literal en el test).
    `ts` va en **segundos** y el validador tolera 300 s de desfasaje.

    La firma es REAL: el validador del backend NO se parchea en ningún lado.
    """
    secreto = (settings.MERCADOPAGO_WEBHOOK_SECRET or "").strip()
    assert secreto, ("MERCADOPAGO_WEBHOOK_SECRET vacío en el entorno: "
                     "no se puede firmar el aviso")
    ts = int(time.time())
    request_id = f"req-{uuid.uuid4().hex[:16]}"
    manifest = f"id:{data_id};request-id:{request_id};ts:{ts};"
    firma = hmac.new(secreto.encode(), manifest.encode(),
                     hashlib.sha256).hexdigest()
    return {"x-signature": f"ts={ts},v1={firma}", "x-request-id": request_id}


def _avisar(cliente, topic, recurso_id):
    """POST del aviso de MP **firmado** (sin firma válida el webhook responde 401)."""
    return cliente.post(
        f"/api/v1/mp/webhook?type={topic}&data.id={recurso_id}",
        json={"id": f"notif-{recurso_id}", "type": topic,
              "data": {"id": recurso_id}},
        headers=_firmar_aviso(recurso_id))


def _avisar_cobro(cliente, escenario, **extra) -> str:
    """Manda el aviso de UN cobro (aprobado salvo `extra`) y devuelve el resultado."""
    RESPUESTAS[f"/authorized_payments/{escenario['cobro_id']}"] = _cobro(
        escenario, **extra)
    respuesta = _avisar(cliente, "subscription_authorized_payment",
                        escenario["cobro_id"])
    assert respuesta.status_code == 200, respuesta.text
    return respuesta.json()["resultado"]


def _avisar_preapproval(cliente, escenario, status) -> str:
    """Manda el aviso del `preapproval` con ese status y devuelve el resultado."""
    RESPUESTAS[f"/preapproval/{escenario['preapproval_id']}"] = _preapproval(
        escenario, status)
    respuesta = _avisar(cliente, "subscription_preapproval",
                        escenario["preapproval_id"])
    assert respuesta.status_code == 200, respuesta.text
    return respuesta.json()["resultado"]


def _notificaciones(db, usuario_id, tipo=None):
    """Avisos de la campana del alumno (opcionalmente de un tipo)."""
    db.rollback()
    consulta = db.query(Notificacion).filter(
        Notificacion.alumno_id == usuario_id)
    if tipo:
        consulta = consulta.filter(Notificacion.tipo == tipo)
    return consulta.order_by(Notificacion.id).all()


def _correos(db, usuario_id, tipo=None):
    """Filas de `notificaciones_enviadas` (en TEST quedan como `simulado`)."""
    db.rollback()
    consulta = db.query(NotificacionEnviada).filter(
        NotificacionEnviada.alumno_id == usuario_id)
    if tipo:
        consulta = consulta.filter(NotificacionEnviada.tipo == tipo)
    return consulta.order_by(NotificacionEnviada.id).all()


def _suscripcion(db, suscripcion_id):
    db.rollback()
    return (db.query(Suscripcion)
            .filter(Suscripcion.id == suscripcion_id).first())


def _pagos(db, usuario_id):
    db.rollback()
    return (db.query(Pago)
            .filter(Pago.usuario_id == usuario_id)
            .order_by(Pago.id).all())


# ── 1. Cobro aprobado ───────────────────────────────────────────────────────
def test_cobro_aprobado_avisa_una_vez(cliente, db, crear_escenario):
    """Primera aprobación: 1 aviso en la campana y 1 correo (comprobante)."""
    escenario = crear_escenario()
    usuario_id = escenario["usuario"].id

    assert _avisar_cobro(cliente, escenario) == "cobro_registrado"

    avisos = _notificaciones(db, usuario_id)
    assert [a.tipo for a in avisos] == ["cobro_aprobado"]
    mensaje = avisos[0].mensaje
    assert escenario["plan"].nombre in mensaje
    assert "$44.000" in mensaje
    assert "vencimiento" in mensaje
    assert avisos[0].leida is False

    correos = _correos(db, usuario_id)
    assert [c.tipo for c in correos] == ["cobro_aprobado"]
    assert correos[0].estado == "simulado"          # EMAIL_MODO=noop
    assert correos[0].destinatario_correo == escenario["correo"]

    # El comprobante quedó marcado en el PAGO: es lo que evita el duplicado.
    pago = _pagos(db, usuario_id)[0]
    assert pago.detalle_json["renovacion_aplicada"] is True
    assert pago.detalle_json["comprobante_enviado"] is True


# ── 2. Reintento del mismo cobro aprobado ───────────────────────────────────
def test_el_reintento_del_cobro_aprobado_no_repite_el_aviso(
        cliente, db, crear_escenario):
    """El mismo aviso otra vez (MP reintenta): ni campana ni correo nuevos."""
    escenario = crear_escenario()
    usuario_id = escenario["usuario"].id

    assert _avisar_cobro(cliente, escenario) == "cobro_registrado"
    assert _avisar_cobro(cliente, escenario) == "duplicado"
    assert _avisar_cobro(cliente, escenario) == "duplicado"

    assert len(_notificaciones(db, usuario_id)) == 1
    assert len(_correos(db, usuario_id)) == 1


# ── 3. Cobro rechazado ──────────────────────────────────────────────────────
def test_cobro_rechazado_avisa_una_vez(cliente, db, crear_escenario):
    """Rechazo: 1 aviso con el texto neutro + 1 correo; el periodo NO se toca."""
    escenario = crear_escenario()
    usuario_id = escenario["usuario"].id

    assert _avisar_cobro(cliente, escenario, payment={
        "id": f"pago-{escenario['cobro_id']}", "status": "rejected",
        "status_detail": "cc_rejected_insufficient_amount",
        "payment_method_id": "visa", "payment_type_id": "credit_card",
    }) == "cobro_registrado"

    avisos = _notificaciones(db, usuario_id)
    assert [a.tipo for a in avisos] == ["cobro_rechazado"]
    mensaje = avisos[0].mensaje
    assert escenario["plan"].nombre in mensaje
    assert "no se completó" in mensaje
    assert "Mercado Pago reintentará el cobro" in mensaje
    assert "revisa tu medio de pago" in mensaje

    correos = _correos(db, usuario_id)
    assert [c.tipo for c in correos] == ["cobro_rechazado"]
    # Un rechazo no renueva: la fecha sigue como estaba.
    assert _suscripcion(
        db, escenario["suscripcion"].id).fecha_expiracion == (
            escenario["vencimiento_previo"])


# ── 4. Reintento del mismo cobro rechazado ──────────────────────────────────
def test_el_reintento_del_cobro_rechazado_no_repite_el_aviso(
        cliente, db, crear_escenario):
    """El mismo cobro rechazado otra vez: ni campana ni correo nuevos."""
    escenario = crear_escenario()
    usuario_id = escenario["usuario"].id
    rechazo = {
        "id": f"pago-{escenario['cobro_id']}", "status": "rejected",
        "status_detail": "cc_rejected_insufficient_amount",
        "payment_method_id": "visa", "payment_type_id": "credit_card",
    }

    assert _avisar_cobro(cliente, escenario, payment=rechazo) == "cobro_registrado"
    assert _avisar_cobro(cliente, escenario, payment=rechazo) == "duplicado"

    assert len(_notificaciones(db, usuario_id)) == 1
    assert len(_correos(db, usuario_id)) == 1


# ── 5 y 6. Baja del cobro automático en Mercado Pago ────────────────────────
@pytest.mark.parametrize("status,tipo,verbo", [
    ("cancelled", "susc_cancelada", "Cancelaste"),
    ("paused", "suscripcion_pausada", "Pausaste"),
])
def test_la_baja_en_mp_avisa_una_vez_y_conserva_el_acceso(
        cliente, db, crear_escenario, status, tipo, verbo):
    """Cancelación o pausa: la fila sigue `activo`, 1 aviso + 1 correo."""
    vencimiento = fin_del_dia_chile(hoy_santiago() + timedelta(days=10))
    escenario = crear_escenario(estado=EstadoSuscripcion.activo,
                                fecha_expiracion=vencimiento)
    usuario_id = escenario["usuario"].id
    suscripcion_id = escenario["suscripcion"].id

    assert _avisar_preapproval(cliente, escenario, status) == "actualizada"

    despues = _suscripcion(db, suscripcion_id)
    assert despues.estado is EstadoSuscripcion.activo, (
        "MP dejó de cobrar: el alumno conserva el periodo que ya pagó")
    assert despues.fecha_expiracion == escenario["vencimiento_previo"], (
        "la fecha del periodo pagado queda intacta")
    assert despues.mp_estado == status

    avisos = _notificaciones(db, usuario_id)
    assert [a.tipo for a in avisos] == [tipo]
    mensaje = avisos[0].mensaje
    assert mensaje.startswith(f"{verbo} el cobro automático de tu plan ")
    assert escenario["plan"].nombre in mensaje
    assert "Tu acceso sigue hasta el" in mensaje
    assert "Para seguir, compra un plan desde la app." in mensaje
    assert "deshabilitado" not in mensaje, "el acceso NO se corta"

    correos = _correos(db, usuario_id)
    assert [c.tipo for c in correos] == [tipo]
    assert correos[0].estado == "simulado"

    # El mismo aviso otra vez: la transición ya no ocurre, no hay aviso nuevo.
    assert _avisar_preapproval(cliente, escenario, status) == "sin_cambios"
    assert len(_notificaciones(db, usuario_id)) == 1
    assert len(_correos(db, usuario_id)) == 1


def test_cancelacion_de_un_plan_nunca_pagado_no_promete_acceso(
        cliente, db, crear_escenario):
    """Una fila `pendiente` (checkout abandonado) no tiene periodo pagado.

    Tiene `fecha_expiracion` (se calcula al crear la fila), pero NUNCA dio acceso:
    el aviso no puede decir "tu acceso sigue hasta…".
    """
    escenario = crear_escenario(estado=EstadoSuscripcion.pendiente,
                                fecha_expiracion=fin_del_dia_chile(
                                    hoy_santiago() + timedelta(days=10)))
    usuario_id = escenario["usuario"].id

    assert _avisar_preapproval(cliente, escenario, "cancelled") == "actualizada"

    avisos = _notificaciones(db, usuario_id)
    assert [a.tipo for a in avisos] == ["susc_cancelada"]
    mensaje = avisos[0].mensaje
    assert "Tu acceso sigue hasta el" not in mensaje
    assert "Para seguir, compra un plan desde la app." in mensaje
    # Y el estado sigue siendo el que era: la cancelación no "activa" ni "vence" nada.
    assert _suscripcion(db, escenario["suscripcion"].id).estado is EstadoSuscripcion.pendiente


def test_cancelacion_con_el_periodo_vencido_no_promete_acceso(
        cliente, db, crear_escenario):
    """Si ya venció, el aviso NO dice "tu acceso sigue hasta…" (sería mentira)."""
    escenario = crear_escenario(estado=EstadoSuscripcion.activo)   # venció ayer
    usuario_id = escenario["usuario"].id

    assert _avisar_preapproval(cliente, escenario, "cancelled") == "actualizada"

    avisos = _notificaciones(db, usuario_id)
    assert [a.tipo for a in avisos] == ["susc_cancelada"]
    mensaje = avisos[0].mensaje
    assert "Tu acceso sigue hasta el" not in mensaje
    assert "Para seguir, compra un plan desde la app." in mensaje


# ── 7. Un aviso NUNCA revierte el cobro ni la renovación ────────────────────
def test_si_falla_el_correo_el_cobro_y_la_renovacion_siguen(
        cliente, db, crear_escenario, monkeypatch):
    """El correo explota: el pago queda, el periodo se renueva y el cupo se repone."""
    escenario = crear_escenario(plan_creditos=8, creditos_suscripcion=0)
    usuario_id = escenario["usuario"].id
    suscripcion_id = escenario["suscripcion"].id

    def _explota(*_args, **_kwargs):
        raise RuntimeError("SMTP caído (simulado)")

    monkeypatch.setattr(email_service, "send_cobro_aprobado", _explota)

    assert _avisar_cobro(cliente, escenario) == "cobro_registrado"

    pagos = _pagos(db, usuario_id)
    assert len(pagos) == 1
    assert pagos[0].estado == "aprobado"
    assert pagos[0].detalle_json["renovacion_aplicada"] is True

    suscripcion = _suscripcion(db, suscripcion_id)
    assert suscripcion.fecha_expiracion == fin_de_plan_chile(
        hoy_santiago(), escenario["plan"].duracion_dias)
    assert suscripcion.creditos_disponibles == 8

    # El aviso de la campana sí quedó (se crea antes del correo): el alumno se
    # entera igual, aunque el SMTP falle.
    assert len(_notificaciones(db, usuario_id, "cobro_aprobado")) == 1
    assert _correos(db, usuario_id) == []


# ── 8. Los tipos entran en las columnas reales ──────────────────────────────
def test_los_tipos_nuevos_entran_en_las_columnas():
    """`notificaciones.tipo` es VARCHAR(20) y `notificaciones_enviadas.tipo` 50."""
    tipos = suscripciones_mp.TIPOS_AVISO_COBRO_RECURRENTE
    assert tipos == ("cobro_aprobado", "cobro_rechazado", "susc_cancelada",
                     "suscripcion_pausada")
    largo_notificacion = Notificacion.__table__.c.tipo.type.length
    largo_correo = NotificacionEnviada.__table__.c.tipo.type.length
    assert largo_notificacion == 20
    assert largo_correo == 50
    for tipo in tipos:
        assert len(tipo) <= largo_notificacion, tipo
        assert len(tipo) <= largo_correo, tipo


# ── 9. Renovación PENDIENTE: el webhook NO manda el comprobante ─────────────
def test_cobro_con_renovacion_pendiente_no_manda_comprobante(
        cliente, db, crear_escenario, monkeypatch):
    """Si la renovación falla, el cobro queda guardado pero el comprobante no sale."""
    escenario = crear_escenario(plan_creditos=8, creditos_suscripcion=0)
    usuario_id = escenario["usuario"].id

    def _explota(*_args, **_kwargs):
        raise RuntimeError("fallo simulado en la renovación")

    monkeypatch.setattr(suscripciones_mp, "_renovar_por_cobro_aprobado", _explota)

    assert _avisar_cobro(cliente, escenario) == "renovacion_fallida"

    pagos = _pagos(db, usuario_id)
    assert len(pagos) == 1                          # el cobro NO se pierde
    assert pagos[0].detalle_json["renovacion_aplicada"] is False
    assert pagos[0].detalle_json.get("comprobante_enviado") is None
    # Ni campana ni correo: el periodo todavía no se extendió.
    assert _notificaciones(db, usuario_id) == []
    assert _correos(db, usuario_id) == []
    assert _suscripcion(
        db, escenario["suscripcion"].id).fecha_expiracion == (
            escenario["vencimiento_previo"])


# ── 10. La conciliación manda el comprobante al aplicar la renovación ───────
def test_la_conciliacion_manda_el_comprobante_con_la_fecha_nueva(
        cliente, db, crear_escenario, monkeypatch):
    """El comprobante sale cuando el job nocturno aplica la renovación pendiente."""
    escenario = crear_escenario(plan_creditos=8, creditos_suscripcion=0)
    usuario_id = escenario["usuario"].id
    suscripcion_id = escenario["suscripcion"].id

    def _explota(*_args, **_kwargs):
        raise RuntimeError("fallo simulado en la renovación")

    monkeypatch.setattr(suscripciones_mp, "_renovar_por_cobro_aprobado", _explota)
    assert _avisar_cobro(cliente, escenario) == "renovacion_fallida"
    assert _notificaciones(db, usuario_id) == []
    assert _correos(db, usuario_id) == []

    # "Se arregla" la renovación y corre el job nocturno.
    monkeypatch.undo()
    resumen = reconciliar(tenant_id=TENANT_ID, aplicar=True)
    assert resumen["errores"] == 0

    nueva = fin_de_plan_chile(hoy_santiago(), escenario["plan"].duracion_dias)
    assert _suscripcion(db, suscripcion_id).fecha_expiracion == nueva
    pago = _pagos(db, usuario_id)[0]
    assert pago.detalle_json["renovacion_aplicada"] is True
    assert pago.detalle_json["comprobante_enviado"] is True

    avisos = _notificaciones(db, usuario_id, "cobro_aprobado")
    assert len(avisos) == 1
    # La fecha del comprobante es la NUEVA (la que dejó la renovación).
    assert f"{fecha_chile(nueva):%d/%m/%Y}" in avisos[0].mensaje
    assert len(_correos(db, usuario_id, "cobro_aprobado")) == 1


# ── 11. La conciliación no repite el comprobante ────────────────────────────
def test_la_conciliacion_no_repite_el_comprobante(
        cliente, db, crear_escenario, monkeypatch):
    """Dos pasadas del job nocturno: renovación y comprobante, una sola vez."""
    escenario = crear_escenario()
    usuario_id = escenario["usuario"].id

    def _explota(*_args, **_kwargs):
        raise RuntimeError("fallo simulado en la renovación")

    monkeypatch.setattr(suscripciones_mp, "_renovar_por_cobro_aprobado", _explota)
    assert _avisar_cobro(cliente, escenario) == "renovacion_fallida"
    monkeypatch.undo()

    primera = reconciliar(tenant_id=TENANT_ID, aplicar=True)
    assert primera["renovados"] >= 1
    assert len(_notificaciones(db, usuario_id, "cobro_aprobado")) == 1

    # Segunda pasada: el cobro ya no está pendiente, así que no hay comprobante nuevo.
    segunda = reconciliar(tenant_id=TENANT_ID, aplicar=True)
    assert segunda["renovados"] == 0
    assert len(_notificaciones(db, usuario_id, "cobro_aprobado")) == 1
    assert len(_correos(db, usuario_id, "cobro_aprobado")) == 1


# ── 12. El correo del job falla: la renovación queda aplicada igual ─────────
def test_fallo_del_correo_en_la_conciliacion_no_revierte_la_renovacion(
        cliente, db, crear_escenario, monkeypatch):
    """Un SMTP caído no deshace la renovación que el job acaba de aplicar.

    Hallazgo #20: la marca `comprobante_enviado` se escribe SÓLO si el correo
    salió, así que un fallo de SMTP la deja sin escribir (el comprobante se
    reintenta en el próximo aviso del mismo cobro) en vez de darlo por enviado.
    """
    escenario = crear_escenario(plan_creditos=8, creditos_suscripcion=0)
    usuario_id = escenario["usuario"].id
    suscripcion_id = escenario["suscripcion"].id

    def _explota_renovacion(*_args, **_kwargs):
        raise RuntimeError("fallo simulado en la renovación")

    monkeypatch.setattr(suscripciones_mp, "_renovar_por_cobro_aprobado",
                        _explota_renovacion)
    assert _avisar_cobro(cliente, escenario) == "renovacion_fallida"
    monkeypatch.undo()

    def _explota_correo(*_args, **_kwargs):
        raise RuntimeError("SMTP caído (simulado)")

    monkeypatch.setattr(email_service, "send_cobro_aprobado", _explota_correo)

    resumen = reconciliar(tenant_id=TENANT_ID, aplicar=True)
    assert resumen["errores"] == 0          # el correo no es un error del job

    nueva = fin_de_plan_chile(hoy_santiago(), escenario["plan"].duracion_dias)
    assert _suscripcion(db, suscripcion_id).fecha_expiracion == nueva
    pago = _pagos(db, usuario_id)[0]
    assert pago.detalle_json["renovacion_aplicada"] is True
    # Hallazgo #20: el correo falló, así que la marca NO queda (antes se escribía
    # ANTES de enviar y el alumno no recibía el comprobante nunca).
    assert pago.detalle_json.get("comprobante_enviado") is not True
    # El aviso de la campana sí quedó; el correo no (y el cobro queda sin marca
    # para reintentarlo en el próximo aviso del mismo cobro).
    assert len(_notificaciones(db, usuario_id, "cobro_aprobado")) == 1
    assert _correos(db, usuario_id) == []


# ── 13. La firma HMAC es obligatoria (no se parchea el validador) ───────────
def test_un_aviso_con_firma_alterada_responde_401(cliente):
    """Un aviso manipulado no se procesa: 401 y nada se lee en MP.

    Se usa el MISMO topic y el MISMO `data.id` que un aviso legítimo; lo único que
    cambia es el hash de `x-signature`. El control (firma intacta) confirma que el
    401 viene de la manipulación y no de un helper mal armado.
    """
    recurso_id = f"preap-firma-{_sufijo()}"
    camino = (f"/api/v1/mp/webhook?type=subscription_preapproval"
              f"&data.id={recurso_id}")
    cuerpo = {"id": f"notif-{recurso_id}", "type": "subscription_preapproval",
              "data": {"id": recurso_id}}

    # 1) Firma manipulada: el hash no corresponde al manifest ⇒ 401.
    headers = _firmar_aviso(recurso_id)
    ts_y_version = headers["x-signature"].split("v1=")[0]
    headers["x-signature"] = f"{ts_y_version}v1={'0' * 64}"

    alterada = cliente.post(camino, json=cuerpo, headers=headers)
    assert alterada.status_code == 401, alterada.text
    assert alterada.json()["detail"] == "Firma inválida"

    # 2) Control: con la firma intacta NO hay 401 (MP devuelve 404 para ese id
    #    ⇒ `no_leido`, pero la guarda de firma ya pasó).
    intacta = cliente.post(camino, json=cuerpo,
                           headers=_firmar_aviso(recurso_id))
    assert intacta.status_code == 200, intacta.text
    assert intacta.json() == {"ok": True, "resultado": "no_leido"}

