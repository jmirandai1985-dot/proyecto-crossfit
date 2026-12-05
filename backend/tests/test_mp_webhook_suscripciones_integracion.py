"""
Integración del webhook de suscripciones de Mercado Pago: notificación → BD.

Es el test del dinero y del estado de pago, así que va aparte de los unitarios y
corre contra la **branch TEST** (la misma que ve la API) con la **API de MP
mockeada** (`httpx.MockTransport`): no sale ningún request a Mercado Pago y no se
toca ninguna credencial.

Qué se verifica, con filas REALES en `suscripciones` y `pagos`:

1. Llega `subscription_preapproval` con un `preapproval` `authorized` cuyo
   `payer_email` es el correo del alumno (la suscripción todavía NO tiene
   `mp_preapproval_id`): se vincula, queda en `activo` y el id de MP se guarda.
2. Llega `subscription_authorized_payment`: se registra UN cobro en `pagos`
   (monto, moneda, estado, `payment_id` y `external_reference = ap:<id>`).
3. El MISMO aviso otra vez: no duplica la fila de `pagos` ni toca el estado.
4. Llega `cancelled` (o `paused`): la suscripción SIGUE `activo` y **sigue dando
   acceso** (`da_acceso_hoy`) hasta `fecha_expiracion`: MP dejó de cobrar el mes
   siguiente, no devuelve lo ya pagado.
5. Un preapproval que MP no conoce (404): 200, sin filas nuevas.

El PERIODO del plan (cobro recurrente) tiene sus propios casos, con fechas fijas:

6. Cobro `aprobado`: `fecha_expiracion` se corre un periodo con la MISMA regla
   que el resto del sistema (`fin_de_plan_chile`) y una suscripción vencida
   vuelve a dar acceso (`da_acceso_hoy`). El ancla es
   `max(vencimiento actual, hoy)`: ni quita días ni regala los de un cobro
   atrasado.
7. El MISMO aviso 3 veces (y el paso `en_proceso` -> `aprobado`): UNA fila en
   `pagos` y UNA sola extensión.
8. Cobro `rejected`: la fecha no se mueve.
9. Autorización directa del `preapproval` (sin cola): `_abrir_periodo` sigue
   fijando el primer periodo y sus reintentos no lo abren dos veces.
10. Plan con cupo: el cobro REPONE `creditos_disponibles` al valor del plan (no
    acumula, lo sobrante se pierde); un plan ILIMITADO no cambia. `creditos_totales`
    no se toca.
11. `_extender_periodo` puro, con fechas fijas, cruzando el cambio de hora de
    Chile (2026-09-06): el día de vencimiento esperado.

La RENOVACIÓN por cobro (`_renovar_por_cobro_aprobado`) tiene además:

12. Cobro sobre una `inactiva` de MP (`mp_estado` `cancelled`/`paused`): vuelve a
    `activo` y da acceso hoy.
13. Cobro sobre una `inactiva` del BOX (`mp_estado` distinto o vacío): sigue
    `inactiva`, sin acceso.
14. Sin otro cobro, al vencer la fecha el job REAL
    (`maintenance/marcar_plan_vencido.marcar_vencidos`) la deja `vencido`: no hay
    renovación automática.
15. Un fallo en la RENOVACIÓN no pierde el cobro: el pago queda guardado con
    `detalle_json["renovacion_aplicada"] = false` y la fecha y el cupo no cambian.
16. El reintento del mismo cobro completa la renovación pendiente (sin duplicar el
    pago); con la marca ya en `true` responde `duplicado` y no renueva de nuevo.
17. `test_cobro_autorizado_se_registra_en_pagos` (venía del archivo unitario, con una
    sesión de mentira que no podía modelar el `FOR UPDATE` de la renovación): un cobro
    aprobado deja UN pago COMPLETO (tenant, usuario, concepto, referencia, monto,
    moneda, estado, `payment_id`, `external_reference`, `pagado_en`, `preapproval_id`)
    **y** renueva el periodo (fecha nueva por `fin_de_plan_chile` + cupo repuesto) sin
    tocar el estado de la suscripción activa. Corre contra la base TEST con filas
    propias del test y MP mockeado.

Seguridad: el fixture `db` falla cerrado si `DATABASE_URL` no es una branch de
TEST, y el escenario borra TODO lo que crea (aunque el test falle).

    cd backend && py -3.12 -m pytest tests/test_mp_webhook_suscripciones_integracion.py -q -s
"""
import hashlib
import hmac
import sys
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import mp_webhook as api_mp                        # noqa: E402
from app.core.config import is_test_db_url, settings               # noqa: E402
from app.core.estados import da_acceso_hoy                         # noqa: E402
from app.core.rate_limit import limiter                            # noqa: E402
from app.models.pago import Pago                                   # noqa: E402
from app.models.plan import Plan                                   # noqa: E402
from app.models.suscripcion import EstadoSuscripcion, Suscripcion   # noqa: E402
from app.models.usuario import RolUsuario, Usuario                 # noqa: E402
from app.services import suscripciones_mp                          # noqa: E402
from app.utils.santiago import (                                   # noqa: E402
    fecha_chile, fin_de_plan_chile, fin_del_dia_chile, hoy_santiago,
)

TENANT_ID = 1
TOKEN_MP = "token-de-prueba-suscripciones"
# `.format()` y no `%`: el `@` del correo después de un `%` es un formato inválido.
CORREO = "mp.webhook.{sufijo}@webhook-suscripciones-test.com"

# Respuestas de MP por path. El test las reescribe; el handler corre en memoria.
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
    parche.setattr(settings, "MERCADOPAGO_ACCESS_TOKEN", TOKEN_MP,
                   raising=False)

    def handler(peticion: httpx.Request) -> httpx.Response:
        cuerpo = RESPUESTAS.get(peticion.url.path)
        if cuerpo is None:
            return httpx.Response(404, json={"message": "not found"})
        return httpx.Response(200, json=cuerpo)

    parche.setattr(api_mp, "TRANSPORT", httpx.MockTransport(handler))
    yield RESPUESTAS
    RESPUESTAS.clear()
    parche.undo()


def _crear_escenario(db, *, plan_creditos=8, es_ilimitado=False,
                     creditos_suscripcion=None, duracion_dias=30,
                     estado=EstadoSuscripcion.pendiente, fecha_inicio=None,
                     fecha_expiracion=None, con_preapproval=False,
                     mp_estado=None):
    """Alumno + plan + suscripción del test (NO limpia: eso lo hace el fixture).

    `estado` y `fecha_expiracion` los fija cada test porque el PERIODO del plan es
    justamente lo que se prueba. `creditos_suscripcion` queda en NULL por defecto
    (lo mismo que hacía el fixture de siempre). `con_preapproval` guarda el
    `mp_preapproval_id` desde el alta: es lo que necesita el aviso de un COBRO para
    encontrar la fila (en el flujo normal lo completa el aviso del `preapproval`).
    `mp_estado` es la traza del último `preapproval.status` de MP: distingue una
    `inactiva` de MP (`cancelled`/`paused`) de una baja del box.
    """
    sufijo = _sufijo()
    ahora = fecha_inicio or datetime.now(timezone.utc)

    usuario = Usuario(
        tenant_id=TENANT_ID, rut=_rut_valido(),
        nombre=f"Alumno MP webhook {sufijo}",
        correo=CORREO.format(sufijo=sufijo),
        password_hash="no-se-usa-en-este-test", rol=RolUsuario.alumno,
        activo=True, estado="activo")
    db.add(usuario)
    db.flush()

    plan = Plan(
        tenant_id=TENANT_ID, nombre=f"Plan MP webhook {sufijo}",
        creditos=plan_creditos, es_ilimitado=es_ilimitado, precio_clp=44000,
        duracion_dias=duracion_dias, activo=True, es_comercial=True,
        es_estudiante=False, requiere_certificado_estudiante=False)
    db.add(plan)
    db.flush()

    preapproval_id = f"preap-{sufijo}"
    suscripcion = Suscripcion(
        tenant_id=TENANT_ID, usuario_id=usuario.id, plan_id=plan.id,
        estado=estado,
        creditos_totales=creditos_suscripcion,
        creditos_disponibles=creditos_suscripcion,
        fecha_inicio=ahora,
        fecha_expiracion=fecha_expiracion or (ahora + timedelta(days=duracion_dias)),
        mp_preapproval_id=preapproval_id if con_preapproval else None,
        mp_estado=mp_estado)
    db.add(suscripcion)
    db.commit()

    return {
        "usuario": usuario, "plan": plan, "suscripcion": suscripcion,
        "correo": usuario.correo, "preapproval_id": preapproval_id,
        "cobro_id": f"apcobro-{sufijo}",
    }


def _borrar_escenario(db, datos):
    """Borra TODO lo que creó `_crear_escenario`, aunque el test haya fallado."""
    db.rollback()
    try:
        usuario_id = int(datos["usuario"].id)
        plan_id = int(datos["plan"].id)
    except Exception as error:  # pragma: no cover - sólo si el test rompió la BD
        db.rollback()
        print(f"\n[WARN] no se pudo releer el escenario del webhook MP: {error}")
        return
    try:
        # Primero lo que apunta al usuario (FKs): los AVISOS que ahora crean
        # `procesar_cobro`/`procesar_preapproval` (campana y correos) y los cobros.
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
        print(f"\n[WARN] no se pudo limpiar el escenario del webhook MP: {error}")


@pytest.fixture
def escenario(db):
    """Alumno + plan + suscripción del test. Se borran SIEMPRE al final."""
    datos = _crear_escenario(db)
    yield datos
    _borrar_escenario(db, datos)


@pytest.fixture
def crear_escenario(db):
    """Fábrica del MISMO escenario con otro plan o con otras fechas."""
    creados = []

    def _crear(**parametros):
        datos = _crear_escenario(db, **parametros)
        creados.append(datos)
        return datos

    yield _crear
    for datos in creados:
        _borrar_escenario(db, datos)


# ── Utilidades del test ──────────────────────────────────────────────────────
def _preapproval(escenario, status, **extra):
    datos = {
        "id": escenario["preapproval_id"],
        "status": status,
        # El vínculo que se prueba es `external_reference` (`sus:<id>`): desde
        # 2026-12-05 NO hay fallback por `payer_email`, así que la fila se ata con la
        # referencia que manda el alta de este backend.
        "payer_email": escenario["correo"],
        "external_reference": f"sus:{escenario['suscripcion'].id}",
        "auto_recurring": {"transaction_amount": 44000, "currency_id": "CLP",
                           "frequency": 1, "frequency_type": "months"},
        "date_created": "2026-10-31T09:00:00.000-04:00",
    }
    datos.update(extra)
    return datos


def _cobro(escenario, **extra):
    datos = {
        "id": escenario["cobro_id"],
        "preapproval_id": escenario["preapproval_id"],
        "status": "processed",
        "transaction_amount": 44000,
        "currency_id": "CLP",
        "date_created": "2026-10-31T10:00:00.000-04:00",
        "payment": {"id": f"pago-{escenario['cobro_id']}", "status": "approved",
                    "status_detail": "accredited",
                    "payment_method_id": "visa",
                    "payment_type_id": "credit_card"},
    }
    datos.update(extra)
    return datos


def _firmar_aviso(data_id: str) -> dict:
    """Headers `x-signature` + `x-request-id`, como los manda Mercado Pago.

    Manifest que valida el SDK (`WebhookSignatureValidator.validate`):

        id:<data.id>;request-id:<x-request-id>;ts:<ts>;

    firmado con HMAC-SHA256 y el secreto de la aplicación
    (`MERCADOPAGO_WEBHOOK_SECRET`, del entorno — NUNCA literal en el test).
    `ts` va en **segundos** y el validador tolera 300 s de desfasaje.

    La firma es real: el validador del backend NO se parchea en ningún lado.
    """
    secreto = (settings.MERCADOPAGO_WEBHOOK_SECRET or "").strip()
    assert secreto, ("MERCADOPAGO_WEBHOOK_SECRET vacío en el entorno: "
                     "no se puede firmar el aviso")
    ts = int(time.time())
    request_id = f"req-{uuid.uuid4().hex[:16]}"
    manifest = f"id:{data_id};request-id:{request_id};ts:{ts};"
    firma = hmac.new(secreto.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    return {"x-signature": f"ts={ts},v1={firma}", "x-request-id": request_id}


def _avisar(cliente, topic, recurso_id):
    """POST del aviso de MP **firmado** (sin firma válida el webhook responde 401)."""
    return cliente.post(
        f"/api/v1/mp/webhook?type={topic}&data.id={recurso_id}",
        json={"id": f"notif-{recurso_id}", "type": topic,
              "data": {"id": recurso_id}},
        headers=_firmar_aviso(recurso_id))


def _suscripcion(db, suscripcion_id):
    """Relee la fila: el commit lo hizo el WEBHOOK, en otra sesión."""
    db.expire_all()
    return (db.query(Suscripcion)
            .filter(Suscripcion.id == suscripcion_id)
            .first())


def _pagos(db, usuario_id):
    db.expire_all()
    return (db.query(Pago)
            .filter(Pago.usuario_id == usuario_id)
            .order_by(Pago.id)
            .all())


# ── El flujo completo ───────────────────────────────────────────────────────
def test_flujo_completo_actualiza_estado_y_registra_el_cobro(
        cliente, db, escenario):
    suscripcion_id = escenario["suscripcion"].id
    usuario_id = escenario["usuario"].id
    preapproval_id = escenario["preapproval_id"]
    cobro_id = escenario["cobro_id"]

    # ── 1. subscription_preapproval `authorized` ──
    RESPUESTAS[f"/preapproval/{preapproval_id}"] = _preapproval(
        escenario, "authorized")
    respuesta = _avisar(cliente, "subscription_preapproval", preapproval_id)
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json() == {"ok": True, "resultado": "actualizada"}

    suscripcion = _suscripcion(db, suscripcion_id)
    assert suscripcion.estado is EstadoSuscripcion.activo
    assert suscripcion.mp_preapproval_id == preapproval_id   # vínculo guardado
    assert suscripcion.mp_estado == "authorized"
    assert suscripcion.mp_sincronizado_en is not None

    # ── 2. El mismo aviso otra vez: idempotente ──
    repetida = _avisar(cliente, "subscription_preapproval", preapproval_id)
    assert repetida.status_code == 200
    assert repetida.json()["resultado"] == "sin_cambios"
    assert _suscripcion(db, suscripcion_id).estado is EstadoSuscripcion.activo

    # ── 3. subscription_authorized_payment: se registra UN cobro ──
    assert _pagos(db, usuario_id) == []
    RESPUESTAS[f"/authorized_payments/{cobro_id}"] = _cobro(escenario)
    respuesta = _avisar(cliente, "subscription_authorized_payment", cobro_id)
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json() == {"ok": True, "resultado": "cobro_registrado"}

    pagos = _pagos(db, usuario_id)
    assert len(pagos) == 1
    pago = pagos[0]
    assert pago.concepto == "membresia"
    assert pago.referencia_tipo == "suscripcion"
    assert pago.referencia_id == suscripcion_id
    assert pago.monto_clp == 44000
    assert pago.moneda == "CLP"
    assert pago.estado == "aprobado"
    assert pago.payment_id == f"pago-{cobro_id}"
    assert pago.external_reference == f"ap:{cobro_id}"
    assert pago.pagado_en is not None
    assert pago.detalle_json["preapproval_id"] == preapproval_id

    # ── 4. El MISMO cobro otra vez: no duplica ──
    repetida = _avisar(cliente, "subscription_authorized_payment", cobro_id)
    assert repetida.status_code == 200
    assert repetida.json()["resultado"] == "duplicado"
    assert len(_pagos(db, usuario_id)) == 1

    # ── 5. `cancelled`: el acceso NO se corta (lo decide la fecha) ──
    fecha_antes = _suscripcion(db, suscripcion_id).fecha_expiracion
    RESPUESTAS[f"/preapproval/{preapproval_id}"] = _preapproval(
        escenario, "cancelled")
    respuesta = _avisar(cliente, "subscription_preapproval", preapproval_id)
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["resultado"] == "actualizada"

    suscripcion = _suscripcion(db, suscripcion_id)
    assert suscripcion.estado is EstadoSuscripcion.activo, (
        "cancelar el cobro automático no puede cortar el acceso antes del vencimiento")
    assert suscripcion.mp_estado == "cancelled"
    assert suscripcion.fecha_expiracion == fecha_antes, (
        "la fecha del periodo pagado queda intacta")

    # La fecha sigue en el futuro ⇒ SIGUE dando acceso: la fecha es la que manda.
    con_acceso = (db.query(Suscripcion)
                  .filter(Suscripcion.id == suscripcion_id,
                          da_acceso_hoy(Suscripcion.estado,
                                        Suscripcion.fecha_expiracion))
                  .first())
    assert con_acceso is not None, "el alumno conserva el periodo que ya pagó"

    # El cobro ya registrado no se toca por el aviso de cancelación.
    assert len(_pagos(db, usuario_id)) == 1


def test_cobro_autorizado_se_registra_en_pagos(cliente, db, crear_escenario):
    """Un cobro APROBADO deja UN pago completo **y renueva** el periodo.

    Reemplaza la versión con la sesión de mentira que vivía en
    `tests/test_mp_webhook_suscripciones.py`: ese doble no podía modelar el
    `populate_existing()` + `with_for_update()` con el que `renovar_cobro_aprobado`
    relee el cobro antes de renovar, así que el test moría con `AttributeError` y no
    ejercitaba nada del camino real. Acá corren la base TEST de verdad (MP sigue
    mockeado con `MockTransport`) y el fixture borra plan/usuario/suscripción/pago/
    avisos al final.
    """
    nuevo_vencimiento = fin_del_dia_chile(hoy_santiago() + timedelta(days=3))
    escenario = crear_escenario(
        estado=EstadoSuscripcion.activo, con_preapproval=True,
        mp_estado="authorized", plan_creditos=8, creditos_suscripcion=0,
        duracion_dias=30, fecha_expiracion=nuevo_vencimiento)
    usuario_id = escenario["usuario"].id
    suscripcion_id = escenario["suscripcion"].id
    cobro_id = escenario["cobro_id"]
    preapproval_id = escenario["preapproval_id"]
    vencimiento_antes = escenario["suscripcion"].fecha_expiracion

    assert _pagos(db, usuario_id) == []

    # `MockTransport` responde `_cobro()` en `/authorized_payments/<id>`: el webhook
    # lee el COBRO (no el preapproval) y lo aplica.
    RESPUESTAS[f"/authorized_payments/{cobro_id}"] = _cobro(escenario)
    respuesta = _avisar(cliente, "subscription_authorized_payment", cobro_id)

    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json() == {"ok": True, "resultado": "cobro_registrado"}

    pagos = _pagos(db, usuario_id)
    assert len(pagos) == 1, "un aviso = un pago (el reintento lo frena la idempotencia)"
    pago = pagos[0]
    assert pago.tenant_id == TENANT_ID and pago.usuario_id == usuario_id
    assert pago.concepto == "membresia"
    assert pago.referencia_tipo == "suscripcion"
    assert pago.referencia_id == suscripcion_id
    assert pago.monto_clp == 44000 and pago.moneda == "CLP"
    assert pago.estado == "aprobado"            # manda `payment.status`
    assert pago.payment_id == f"pago-{cobro_id}"
    assert pago.external_reference == f"ap:{cobro_id}"   # clave de idempotencia
    assert pago.pagado_en is not None
    assert pago.detalle_json["preapproval_id"] == preapproval_id

    # ── La RENOVACIÓN se aplicó: es el camino que relee el cobro con
    # `populate_existing()` + `FOR UPDATE` (lo que el doble no podía ejercitar) ──
    assert suscripciones_mp.estado_renovacion(pago) == \
        suscripciones_mp.RENOVACION_APLICADA
    suscripcion = _suscripcion(db, suscripcion_id)
    assert suscripcion.estado is EstadoSuscripcion.activo
    # El ancla es `max(vencimiento actual, hoy)` y el fin lo fija `fin_de_plan_chile`.
    assert suscripcion.fecha_expiracion == fin_de_plan_chile(
        fecha_chile(vencimiento_antes), escenario["plan"].duracion_dias)
    assert suscripcion.fecha_expiracion > vencimiento_antes
    # El cupo vuelve al del plan (las clases NO se acumulan).
    assert suscripcion.creditos_disponibles == escenario["plan"].creditos


def test_preapproval_que_mp_no_conoce_responde_200_y_no_escribe(
        cliente, db, escenario):
    """Id inventado / de otra cuenta: MP 404, el webhook 200 y cero filas nuevas."""
    inexistente = f"no-existe-{escenario['preapproval_id']}"
    RESPUESTAS.pop(f"/preapproval/{inexistente}", None)

    respuesta = _avisar(cliente, "subscription_preapproval", inexistente)

    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json() == {"ok": True, "resultado": "no_leido"}

    db.expire_all()
    suscripcion = _suscripcion(db, escenario["suscripcion"].id)
    assert suscripcion.estado is EstadoSuscripcion.pendiente
    assert suscripcion.mp_preapproval_id is None
    assert _pagos(db, escenario["usuario"].id) == []


def test_cobro_de_un_preapproval_sin_suscripcion_no_registra_nada(
        cliente, db, escenario):
    """Un cobro de otra cuenta no puede colarse: no hay suscripción que lo reclame."""
    cobro_id = f"ajeno-{escenario['cobro_id']}"
    RESPUESTAS[f"/authorized_payments/{cobro_id}"] = _cobro(
        escenario, id=cobro_id, preapproval_id="preapproval-de-otra-cuenta")

    respuesta = _avisar(cliente, "subscription_authorized_payment", cobro_id)

    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["resultado"] == "sin_suscripcion"
    assert _pagos(db, escenario["usuario"].id) == []


# ── PERIODO del plan: un cobro aprobado corre `fecha_expiracion` ────────────
def _acceso_hoy(db, suscripcion_id) -> bool:
    """¿La suscripción DA ACCESO hoy? (la MISMA definición que usan los endpoints)."""
    db.expire_all()
    return (db.query(Suscripcion.id)
            .filter(Suscripcion.id == suscripcion_id,
                    da_acceso_hoy(Suscripcion.estado,
                                  Suscripcion.fecha_expiracion))
            .first() is not None)


def _avisar_cobro(cliente, escenario, cobro_id=None, **extra) -> str:
    """Avisa UN cobro (aprobado salvo `extra`) y devuelve el `resultado` del webhook."""
    cobro_id = cobro_id or escenario["cobro_id"]
    RESPUESTAS[f"/authorized_payments/{cobro_id}"] = _cobro(
        dict(escenario, cobro_id=cobro_id), **extra)
    respuesta = _avisar(cliente, "subscription_authorized_payment", cobro_id)
    assert respuesta.status_code == 200, respuesta.text
    return respuesta.json()["resultado"]


def test_cobro_aprobado_de_un_plan_vencido_vuelve_a_dar_acceso(
        cliente, db, crear_escenario):
    """El bug: el periodo terminó, MP cobró el siguiente y el acceso se perdía."""
    hoy = hoy_santiago()
    vencimiento_previo = hoy - timedelta(days=3)
    escenario = crear_escenario(
        estado=EstadoSuscripcion.activo,
        fecha_expiracion=fin_del_dia_chile(vencimiento_previo),
        con_preapproval=True)
    suscripcion_id = escenario["suscripcion"].id
    assert _acceso_hoy(db, suscripcion_id) is False          # vencida: sin acceso

    assert _avisar_cobro(cliente, escenario) == "cobro_registrado"

    suscripcion = _suscripcion(db, suscripcion_id)
    # El periodo ya venció, así que el ancla es HOY (no se regalan los 3 días de
    # atraso) y el vencimiento es el mismo que daría cualquier otro alta/renovación.
    esperado = fin_de_plan_chile(max(vencimiento_previo, hoy),
                                 escenario["plan"].duracion_dias)
    assert suscripcion.fecha_expiracion == esperado
    assert fecha_chile(suscripcion.fecha_expiracion) == fecha_chile(esperado)
    assert _acceso_hoy(db, suscripcion_id) is True           # vuelve el acceso

    # Estado y fecha de inicio quedan como estaban; el CUPO sí vuelve con el periodo
    # nuevo (regla de negocio: las clases no se acumulan).
    assert suscripcion.estado is EstadoSuscripcion.activo
    assert fecha_chile(suscripcion.fecha_inicio) == fecha_chile(
        escenario["suscripcion"].fecha_inicio)
    assert suscripcion.creditos_disponibles == escenario["plan"].creditos
    assert len(_pagos(db, escenario["usuario"].id)) == 1


def test_cobro_con_el_periodo_vigente_no_pierde_los_dias_que_quedaban(
        cliente, db, crear_escenario):
    """Un cobro que llega ANTES del vencimiento suma desde el vencimiento real."""
    hoy = hoy_santiago()
    vencimiento_previo = hoy + timedelta(days=12)
    escenario = crear_escenario(
        estado=EstadoSuscripcion.activo,
        fecha_expiracion=fin_del_dia_chile(vencimiento_previo),
        con_preapproval=True)

    assert _avisar_cobro(cliente, escenario) == "cobro_registrado"

    suscripcion = _suscripcion(db, escenario["suscripcion"].id)
    assert suscripcion.fecha_expiracion == fin_de_plan_chile(
        vencimiento_previo, escenario["plan"].duracion_dias)


def test_tres_avisos_del_mismo_cobro_extienden_una_sola_vez(
        cliente, db, crear_escenario):
    """MP reintenta cada 15 min: el mismo cobro no puede pagar dos periodos."""
    escenario = crear_escenario(
        estado=EstadoSuscripcion.activo,
        fecha_expiracion=fin_del_dia_chile(hoy_santiago() - timedelta(days=1)),
        con_preapproval=True)
    suscripcion_id = escenario["suscripcion"].id

    assert _avisar_cobro(cliente, escenario) == "cobro_registrado"
    extendida = _suscripcion(db, suscripcion_id).fecha_expiracion

    for _ in range(2):
        assert _avisar_cobro(cliente, escenario) == "duplicado"
        assert _suscripcion(db, suscripcion_id).fecha_expiracion == extendida

    assert len(_pagos(db, escenario["usuario"].id)) == 1


def test_cobro_que_pasa_de_en_proceso_a_aprobado_extiende_una_sola_vez(
        cliente, db, crear_escenario):
    """La fila de `pagos` ya existe: la extensión se decide por `pagado_en`."""
    escenario = crear_escenario(
        estado=EstadoSuscripcion.activo,
        fecha_expiracion=fin_del_dia_chile(hoy_santiago() - timedelta(days=2)),
        con_preapproval=True)
    suscripcion_id = escenario["suscripcion"].id
    antes = _suscripcion(db, suscripcion_id).fecha_expiracion

    # Primero el aviso del INTENTO de cobro (sin `payment`: todavía no hay plata).
    assert _avisar_cobro(cliente, escenario, status="processed",
                         payment=None) == "cobro_registrado"
    assert _suscripcion(db, suscripcion_id).fecha_expiracion == antes

    # Después el MISMO cobro ya aprobado: acá se extiende (`pagado_en` se escribe).
    assert _avisar_cobro(cliente, escenario) == "cobro_actualizado"
    extendida = _suscripcion(db, suscripcion_id).fecha_expiracion
    assert extendida > antes

    # Y un tercer aviso aprobado ya no suma otro periodo.
    assert _avisar_cobro(cliente, escenario) == "duplicado"
    assert _suscripcion(db, suscripcion_id).fecha_expiracion == extendida
    assert len(_pagos(db, escenario["usuario"].id)) == 1


def test_cobro_rechazado_no_cambia_el_vencimiento(cliente, db, crear_escenario):
    """Un cobro `rejected` se registra, pero NO renueva el periodo."""
    escenario = crear_escenario(
        estado=EstadoSuscripcion.activo,
        fecha_expiracion=fin_del_dia_chile(hoy_santiago() - timedelta(days=5)),
        con_preapproval=True)
    suscripcion_id = escenario["suscripcion"].id
    antes = _suscripcion(db, suscripcion_id).fecha_expiracion

    assert _avisar_cobro(cliente, escenario, payment={
        "id": f"pago-{escenario['cobro_id']}", "status": "rejected",
        "status_detail": "cc_rejected_insufficient_amount",
        "payment_method_id": "visa", "payment_type_id": "credit_card",
    }) == "cobro_registrado"

    assert _suscripcion(db, suscripcion_id).fecha_expiracion == antes
    pagos = _pagos(db, escenario["usuario"].id)
    assert len(pagos) == 1
    assert pagos[0].estado == "rechazado"
    assert pagos[0].pagado_en is None
    # Un cobro rechazado no renueva ni deja marca de renovación: no hay nada que
    # reintentar (nunca hubo plata).
    assert "renovacion_aplicada" not in pagos[0].detalle_json
    assert _acceso_hoy(db, suscripcion_id) is False           # sigue vencida


def test_aviso_atrasado_parte_de_hoy_y_no_de_la_fecha_vieja(
        cliente, db, crear_escenario):
    """El aviso llega 10 días después: el periodo nuevo arranca HOY, completo."""
    hoy = hoy_santiago()
    vencimiento_previo = hoy - timedelta(days=10)
    escenario = crear_escenario(
        estado=EstadoSuscripcion.activo,
        fecha_expiracion=fin_del_dia_chile(vencimiento_previo),
        con_preapproval=True)

    assert _avisar_cobro(cliente, escenario) == "cobro_registrado"

    suscripcion = _suscripcion(db, escenario["suscripcion"].id)
    duracion = escenario["plan"].duracion_dias
    assert suscripcion.fecha_expiracion == fin_de_plan_chile(hoy, duracion)
    # Los 10 días de atraso NO se descuentan: la diferencia es exactamente el atraso.
    assert (suscripcion.fecha_expiracion
            - fin_de_plan_chile(vencimiento_previo, duracion)) == timedelta(days=10)


def test_autorizacion_directa_del_preapproval_abre_el_primer_periodo(
        cliente, db, escenario):
    """Sin cola: `_abrir_periodo` sigue fijando el primer periodo (intacto)."""
    suscripcion_id = escenario["suscripcion"].id
    preapproval_id = escenario["preapproval_id"]
    duracion = escenario["plan"].duracion_dias

    RESPUESTAS[f"/preapproval/{preapproval_id}"] = _preapproval(
        escenario, "authorized")
    respuesta = _avisar(cliente, "subscription_preapproval", preapproval_id)
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["resultado"] == "actualizada"

    suscripcion = _suscripcion(db, suscripcion_id)
    assert suscripcion.estado is EstadoSuscripcion.activo
    # El periodo arranca cuando MP autoriza, no cuando el alumno abrió el checkout.
    assert fecha_chile(suscripcion.fecha_inicio) == hoy_santiago()
    assert suscripcion.fecha_expiracion == fin_de_plan_chile(
        suscripcion.fecha_inicio, duracion)
    primera = suscripcion.fecha_expiracion

    # El reintento del aviso no abre un segundo periodo.
    repetida = _avisar(cliente, "subscription_preapproval", preapproval_id)
    assert repetida.json()["resultado"] == "sin_cambios"
    assert _suscripcion(db, suscripcion_id).fecha_expiracion == primera
    # Este camino no registra cobros (eso es el `authorized_payment`).
    assert _pagos(db, escenario["usuario"].id) == []


def test_cobro_aprobado_repone_el_cupo_del_plan(cliente, db, crear_escenario):
    """Un plan con cupo recupera sus clases al renovar: las que sobraban se pierden."""
    hoy = hoy_santiago()
    escenario = crear_escenario(
        plan_creditos=8, creditos_suscripcion=0,
        estado=EstadoSuscripcion.activo,
        fecha_expiracion=fin_del_dia_chile(hoy - timedelta(days=2)),
        con_preapproval=True)
    # El plan da 8 clases y al alumno no le quedaba ninguna.
    escenario["suscripcion"].creditos_totales = 8
    db.commit()

    assert _avisar_cobro(cliente, escenario) == "cobro_registrado"

    suscripcion = _suscripcion(db, escenario["suscripcion"].id)
    assert suscripcion.fecha_expiracion == fin_de_plan_chile(
        hoy, escenario["plan"].duracion_dias)
    assert suscripcion.creditos_disponibles == 8       # cupo del plan, no 0 + 8
    assert suscripcion.creditos_totales == 8           # snapshot del alta, intacto


def test_cobro_aprobado_repone_el_cupo_sin_acumular(cliente, db, crear_escenario):
    """Lo que sobraba NO se suma: el cupo vuelve al del plan, no a sobrante + plan."""
    hoy = hoy_santiago()
    escenario = crear_escenario(
        plan_creditos=8, creditos_suscripcion=5,
        estado=EstadoSuscripcion.activo,
        fecha_expiracion=fin_del_dia_chile(hoy - timedelta(days=1)),
        con_preapproval=True)

    assert _avisar_cobro(cliente, escenario) == "cobro_registrado"

    # 5 sobrantes + 8 del plan = 13 si acumulara; la regla es 8.
    assert _suscripcion(
        db, escenario["suscripcion"].id).creditos_disponibles == 8


def test_cobro_aprobado_no_toca_el_cupo_de_un_plan_ilimitado(
        cliente, db, crear_escenario):
    """Ilimitado = `NULL` ("∞"): no hay número que reponer ni que sumar."""
    hoy = hoy_santiago()
    escenario = crear_escenario(
        plan_creditos=None, es_ilimitado=True, creditos_suscripcion=None,
        estado=EstadoSuscripcion.activo,
        fecha_expiracion=fin_del_dia_chile(hoy - timedelta(days=2)),
        con_preapproval=True)

    assert _avisar_cobro(cliente, escenario) == "cobro_registrado"

    suscripcion = _suscripcion(db, escenario["suscripcion"].id)
    assert suscripcion.fecha_expiracion == fin_de_plan_chile(
        hoy, escenario["plan"].duracion_dias)
    assert suscripcion.creditos_totales is None
    assert suscripcion.creditos_disponibles is None


@pytest.mark.parametrize("mp_estado", ["cancelled", "paused"])
def test_cobro_aprobado_reactiva_el_acceso_que_corto_mercado_pago(
        cliente, db, crear_escenario, mp_estado):
    """MP cortó el cobro y después aprobó uno: el acceso vuelve (caso del bug)."""
    hoy = hoy_santiago()
    escenario = crear_escenario(
        plan_creditos=8, creditos_suscripcion=0,
        estado=EstadoSuscripcion.inactiva, mp_estado=mp_estado,
        fecha_expiracion=fin_del_dia_chile(hoy - timedelta(days=1)),
        con_preapproval=True)
    suscripcion_id = escenario["suscripcion"].id
    assert _acceso_hoy(db, suscripcion_id) is False          # cortado por MP

    assert _avisar_cobro(cliente, escenario) == "cobro_registrado"

    suscripcion = _suscripcion(db, suscripcion_id)
    assert suscripcion.estado is EstadoSuscripcion.activo
    assert suscripcion.mp_estado == mp_estado                 # traza de MP intacta
    assert _acceso_hoy(db, suscripcion_id) is True
    # Y el acceso es el del periodo pagado.
    assert fecha_chile(suscripcion.fecha_expiracion) > hoy
    assert suscripcion.creditos_disponibles == 8


def test_cobro_aprobado_no_reactiva_una_baja_del_box(cliente, db, crear_escenario):
    """`inactiva` que NO vino de MP (baja del box): el cobro no le da acceso."""
    hoy = hoy_santiago()
    escenario = crear_escenario(
        estado=EstadoSuscripcion.inactiva, mp_estado="authorized",
        fecha_expiracion=fin_del_dia_chile(hoy - timedelta(days=1)),
        con_preapproval=True)
    suscripcion_id = escenario["suscripcion"].id

    assert _avisar_cobro(cliente, escenario) == "cobro_registrado"

    suscripcion = _suscripcion(db, suscripcion_id)
    assert suscripcion.estado is EstadoSuscripcion.inactiva   # NO se reactiva
    assert _acceso_hoy(db, suscripcion_id) is False
    # El dinero queda registrado y el periodo se corre igual (no se pierde el pago).
    assert len(_pagos(db, escenario["usuario"].id)) == 1
    assert fecha_chile(suscripcion.fecha_expiracion) > hoy


def test_sin_otro_cobro_el_plan_vencido_no_vuelve_a_activo(
        cliente, db, crear_escenario):
    """Reactivado por un cobro: al pasar la fecha el job REAL la deja `vencido`.

    El job corre completo, como en `tests/test_mantenimiento_vencidos.py`: deja en
    toda la rama TEST el invariante "ninguna `activo` con la fecha pasada".
    """
    from maintenance.marcar_plan_vencido import marcar_vencidos

    hoy = hoy_santiago()
    escenario = crear_escenario(
        estado=EstadoSuscripcion.inactiva, mp_estado="cancelled",
        fecha_expiracion=fin_del_dia_chile(hoy - timedelta(days=1)),
        con_preapproval=True)
    suscripcion_id = escenario["suscripcion"].id

    assert _avisar_cobro(cliente, escenario) == "cobro_registrado"
    assert _suscripcion(db, suscripcion_id).estado is EstadoSuscripcion.activo

    # Se acabó el mes pagado y NO hay otro cobro: se mueve la fecha al pasado (no se
    # puede viajar en el tiempo) y corre el job REAL que usa el scheduler.
    db.rollback()
    db.execute(text("UPDATE suscripciones SET fecha_expiracion = :x WHERE id = :i"),
               {"x": fin_del_dia_chile(hoy - timedelta(days=1)),
                "i": suscripcion_id})
    db.commit()

    assert marcar_vencidos() is True

    db.rollback()
    suscripcion = _suscripcion(db, suscripcion_id)
    assert suscripcion.estado is EstadoSuscripcion.vencido
    assert _acceso_hoy(db, suscripcion_id) is False
    # Y un segundo pase del job no la revive: `vencido` no está en su filtro.
    assert marcar_vencidos() is True
    db.rollback()
    assert _suscripcion(db, suscripcion_id).estado is EstadoSuscripcion.vencido


def test_renovacion_ok_marca_renovacion_aplicada(cliente, db, crear_escenario):
    """Caso feliz: pago guardado, `renovacion_aplicada = true` y periodo/cupo al día."""
    hoy = hoy_santiago()
    escenario = crear_escenario(
        plan_creditos=8, creditos_suscripcion=0,
        estado=EstadoSuscripcion.activo,
        fecha_expiracion=fin_del_dia_chile(hoy - timedelta(days=1)),
        con_preapproval=True)

    assert _avisar_cobro(cliente, escenario) == "cobro_registrado"

    pago = _pagos(db, escenario["usuario"].id)[0]
    assert pago.estado == "aprobado"
    assert pago.detalle_json["renovacion_aplicada"] is True
    assert "renovacion_error" not in pago.detalle_json
    suscripcion = _suscripcion(db, escenario["suscripcion"].id)
    assert suscripcion.fecha_expiracion == fin_de_plan_chile(
        hoy, escenario["plan"].duracion_dias)
    assert suscripcion.creditos_disponibles == 8


def test_renovacion_fallida_conserva_el_pago_y_lo_marca_pendiente(
        cliente, db, crear_escenario, monkeypatch):
    """El cobro NO se pierde: el pago se guarda y la renovación queda pendiente."""
    hoy = hoy_santiago()
    vencimiento_previo = hoy - timedelta(days=2)
    escenario = crear_escenario(
        plan_creditos=8, creditos_suscripcion=0,
        estado=EstadoSuscripcion.activo,
        fecha_expiracion=fin_del_dia_chile(vencimiento_previo),
        con_preapproval=True)

    def _explota(*_args, **_kwargs):
        raise RuntimeError("fallo simulado en la renovación")

    monkeypatch.setattr(suscripciones_mp, "_renovar_por_cobro_aprobado", _explota)

    # El webhook responde 200 (`resultado` = renovacion_fallida, el pago quedó).
    assert _avisar_cobro(cliente, escenario) == "renovacion_fallida"

    pagos = _pagos(db, escenario["usuario"].id)
    assert len(pagos) == 1                                   # el pago SÍ queda
    assert pagos[0].estado == "aprobado"
    assert pagos[0].pagado_en is not None
    assert pagos[0].detalle_json["renovacion_aplicada"] is False
    assert pagos[0].detalle_json["renovacion_error"] == "RuntimeError"
    # La renovación no se aplicó: fecha y cupo como estaban.
    suscripcion = _suscripcion(db, escenario["suscripcion"].id)
    assert suscripcion.fecha_expiracion == fin_del_dia_chile(vencimiento_previo)
    assert suscripcion.creditos_disponibles == 0


def test_el_reintento_por_webhook_completa_la_renovacion(
        cliente, db, crear_escenario, monkeypatch):
    """El mismo aviso otra vez: no duplica el pago y completa la renovación."""
    hoy = hoy_santiago()
    escenario = crear_escenario(
        plan_creditos=8, creditos_suscripcion=0,
        estado=EstadoSuscripcion.activo,
        fecha_expiracion=fin_del_dia_chile(hoy - timedelta(days=1)),
        con_preapproval=True)
    original = suscripciones_mp._renovar_por_cobro_aprobado
    falla = {"ahora": True}

    def _a_veces(db_sesion, suscripcion):
        if falla["ahora"]:
            raise RuntimeError("fallo simulado en la renovación")
        return original(db_sesion, suscripcion)

    monkeypatch.setattr(suscripciones_mp, "_renovar_por_cobro_aprobado", _a_veces)

    assert _avisar_cobro(cliente, escenario) == "renovacion_fallida"
    assert len(_pagos(db, escenario["usuario"].id)) == 1

    # MP reintenta el aviso: completa la renovación sin registrar otro cobro.
    falla["ahora"] = False
    assert _avisar_cobro(cliente, escenario) == "renovacion_reintentada"

    pagos = _pagos(db, escenario["usuario"].id)
    assert len(pagos) == 1                                   # no se duplica
    assert pagos[0].detalle_json["renovacion_aplicada"] is True
    assert "renovacion_error" not in pagos[0].detalle_json
    suscripcion = _suscripcion(db, escenario["suscripcion"].id)
    assert suscripcion.fecha_expiracion == fin_de_plan_chile(
        hoy, escenario["plan"].duracion_dias)
    assert suscripcion.creditos_disponibles == 8

    # Y un tercer aviso ya no renueva nada.
    assert _avisar_cobro(cliente, escenario) == "duplicado"


def test_el_reintento_del_mismo_cobro_no_repone_cupo_ni_extiende(
        cliente, db, crear_escenario):
    """Gate `pagado_en`: el reintento de MP no vuelve a renovar lo ya renovado."""
    hoy = hoy_santiago()
    escenario = crear_escenario(
        plan_creditos=8, creditos_suscripcion=0,
        estado=EstadoSuscripcion.activo,
        fecha_expiracion=fin_del_dia_chile(hoy - timedelta(days=1)),
        con_preapproval=True)
    suscripcion_id = escenario["suscripcion"].id

    assert _avisar_cobro(cliente, escenario) == "cobro_registrado"
    extendida = _suscripcion(db, suscripcion_id).fecha_expiracion

    # El alumno gasta 5 de las 8 clases del periodo nuevo.
    db.execute(text("UPDATE suscripciones SET creditos_disponibles = 3 "
                    "WHERE id = :i"), {"i": suscripcion_id})
    db.commit()

    for _ in range(2):
        assert _avisar_cobro(cliente, escenario) == "duplicado"
        suscripcion = _suscripcion(db, suscripcion_id)
        assert suscripcion.creditos_disponibles == 3          # no vuelve a 8
        assert suscripcion.fecha_expiracion == extendida       # ni otro periodo

    assert len(_pagos(db, escenario["usuario"].id)) == 1




# ── Unitario PURO de `_extender_periodo` (sin base de datos, fechas fijas) ───
class _ConsultaFalsa:
    """`db.query(Plan).filter(...).first()` en memoria: no toca ninguna BD."""

    def __init__(self, plan):
        self._plan = plan

    def query(self, _modelo):
        return self

    def filter(self, *_args, **_kwargs):
        return self

    def first(self):
        return self._plan


def test_extender_periodo_cruza_el_cambio_de_hora_de_chile(monkeypatch):
    """07/08/2026 + 30 días = 06/09/2026, el día del cambio de hora de Chile.

    Ese día Chile pasa a horario de verano: el plan vence a las `23:59:59-03:00`,
    o sea `2026-09-07T02:59:59Z` (con el offset viejo, -04:00, sería una hora más
    tarde en UTC). El DÍA de vencimiento es el esperado.
    """
    hoy_fijo = date(2026, 8, 7)                  # invierno chileno: -04:00
    sesion = _ConsultaFalsa(SimpleNamespace(id=1, duracion_dias=30))
    monkeypatch.setattr(suscripciones_mp, "hoy_santiago", lambda: hoy_fijo)

    suscripcion = SimpleNamespace(
        plan_id=1,
        fecha_expiracion=fin_del_dia_chile(hoy_fijo),
        estado=EstadoSuscripcion.activo,
        fecha_inicio=fin_del_dia_chile(hoy_fijo),
        creditos_totales=8, creditos_disponibles=8)

    nueva = suscripciones_mp._extender_periodo(sesion, suscripcion)

    assert fecha_chile(nueva) == date(2026, 9, 6)
    assert nueva.utcoffset() == timedelta(hours=-3)
    assert nueva.astimezone(timezone.utc) == datetime(
        2026, 9, 7, 2, 59, 59, tzinfo=timezone.utc)

    # Cobro ATRASADO (vencida hace 10 días): cuenta desde HOY, no desde el 28/07.
    suscripcion.fecha_expiracion = fin_del_dia_chile(date(2026, 7, 28))
    atrasado = suscripciones_mp._extender_periodo(sesion, suscripcion)
    assert fecha_chile(atrasado) == date(2026, 9, 6)

    # Cobro ADELANTADO (vence el 20/09): no se le quitan los días que le quedaban.
    suscripcion.fecha_expiracion = fin_del_dia_chile(date(2026, 9, 20))
    adelantado = suscripciones_mp._extender_periodo(sesion, suscripcion)
    assert fecha_chile(adelantado) == date(2026, 10, 20)

    # Sólo se movió `fecha_expiracion`: estado, inicio y créditos intactos.
    assert suscripcion.estado is EstadoSuscripcion.activo
    assert fecha_chile(suscripcion.fecha_inicio) == hoy_fijo
    assert (suscripcion.creditos_totales,
            suscripcion.creditos_disponibles) == (8, 8)


def test_extender_periodo_sin_plan_no_cambia_nada():
    """Sin `plan_id` (o con un plan que ya no existe) no hay periodo que calcular."""
    plan = SimpleNamespace(id=1, duracion_dias=30)
    original = fin_del_dia_chile(date(2026, 9, 10))

    sin_plan = SimpleNamespace(plan_id=None, fecha_expiracion=original)
    assert suscripciones_mp._extender_periodo(
        _ConsultaFalsa(plan), sin_plan) is None
    assert sin_plan.fecha_expiracion == original

    plan_borrado = SimpleNamespace(plan_id=1, fecha_expiracion=original)
    assert suscripciones_mp._extender_periodo(
        _ConsultaFalsa(None), plan_borrado) is None
    assert plan_borrado.fecha_expiracion == original


# ── La firma es REAL: un aviso manipulado no se procesa ─────────────────────
def test_un_aviso_con_firma_alterada_responde_401(cliente):
    """Validador de verdad (no se parchea): firma alterada ⇒ 401 y nada se procesa.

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

    # 2) Control: el mismo aviso con la firma intacta NO recibe 401 (MP devuelve
    #    404 para ese id ⇒ `no_leido`, pero la guarda de firma ya pasó).
    intacta = cliente.post(camino, json=cuerpo, headers=_firmar_aviso(recurso_id))

    assert intacta.status_code == 200, intacta.text
    assert intacta.json() == {"ok": True, "resultado": "no_leido"}


# ── Hallazgo #23: los topics de SUSCRIPCIÓN por los DOS endpoints ────────────
# En el panel de Mercado Pago la URL de notificación se configura UNA sola vez por
# aplicación: el aviso de una suscripción tiene que aplicarse igual si esa URL es
# la de cobros (`/pagos/webhook/mercadopago`) o la de suscripciones
# (`/mp/webhook`). Los dos validan la MISMA firma HMAC (real, sin parchear).
ENDPOINTS_SUSCRIPCION = ("/api/v1/mp/webhook",
                         "/api/v1/pagos/webhook/mercadopago")


def _avisar_en(cliente, camino, topic, recurso_id):
    """POST del aviso firmado al endpoint indicado (mismo body y misma firma)."""
    return cliente.post(
        f"{camino}?type={topic}&data.id={recurso_id}",
        json={"id": f"notif-{topic[:3]}-{recurso_id}", "type": topic,
              "data": {"id": recurso_id}},
        headers=_firmar_aviso(recurso_id))


def _resultado(respuesta) -> str:
    """El resultado viaja como `resultado` (mp) o como `status` (pagos)."""
    cuerpo = respuesta.json()
    return cuerpo.get("resultado") or cuerpo.get("status")


@pytest.mark.parametrize("camino", ENDPOINTS_SUSCRIPCION)
def test_el_aviso_de_preapproval_se_aplica_por_los_dos_endpoints(
        cliente, db, crear_escenario, camino):
    """`subscription_preapproval` `authorized`: estado + vínculo, dé igual la URL."""
    escenario = crear_escenario()
    preapproval_id = escenario["preapproval_id"]
    RESPUESTAS[f"/preapproval/{preapproval_id}"] = _preapproval(
        escenario, "authorized")

    respuesta = _avisar_en(cliente, camino, "subscription_preapproval",
                           preapproval_id)

    assert respuesta.status_code == 200, respuesta.text
    assert _resultado(respuesta) == "actualizada"
    suscripcion = _suscripcion(db, escenario["suscripcion"].id)
    assert suscripcion.estado is EstadoSuscripcion.activo
    assert suscripcion.mp_preapproval_id == preapproval_id


@pytest.mark.parametrize("camino", ENDPOINTS_SUSCRIPCION)
def test_el_aviso_de_cobro_se_registra_por_los_dos_endpoints(
        cliente, db, crear_escenario, camino):
    """`subscription_authorized_payment`: UN pago por cobro, dé igual la URL."""
    escenario = crear_escenario(estado=EstadoSuscripcion.activo,
                                con_preapproval=True)
    cobro_id = escenario["cobro_id"]
    RESPUESTAS[f"/authorized_payments/{cobro_id}"] = _cobro(escenario)

    respuesta = _avisar_en(cliente, camino, "subscription_authorized_payment",
                           cobro_id)

    assert respuesta.status_code == 200, respuesta.text
    assert _resultado(respuesta) == "cobro_registrado"
    pagos = _pagos(db, escenario["usuario"].id)
    assert len(pagos) == 1
    assert pagos[0].external_reference == f"ap:{cobro_id}"


@pytest.mark.parametrize("camino", ENDPOINTS_SUSCRIPCION)
def test_un_payment_de_cobro_recurrente_sin_fila_queda_desconocido(
        cliente, db, crear_escenario, monkeypatch, camino):
    """`payment` de un cobro mensual que no está en `pagos`: 'desconocido', sin error.

    El cobro recurrente se registra por `subscription_authorized_payment`
    (`ap:<id>`); si MP manda también el `payment` suelto y no hay fila que lo
    reclame, el aviso se anota como desconocido y NO se crea nada.
    """
    from app.services import mercadopago_cliente

    escenario = crear_escenario()
    payment_id = f"pago-sin-fila-{escenario['cobro_id']}"

    def _pago_de_mentira(_pid):
        return {"id": payment_id, "status": "approved",
                "transaction_amount": 44000, "currency_id": "CLP",
                "external_reference": f"sus:{escenario['suscripcion'].id}",
                "payment_method_id": "visa", "payment_type_id": "credit_card"}

    monkeypatch.setattr(mercadopago_cliente, "leer_pago", _pago_de_mentira)

    respuesta = _avisar_en(cliente, camino, "payment", payment_id)

    assert respuesta.status_code == 200, respuesta.text
    assert _resultado(respuesta) == "desconocido"
    assert _pagos(db, escenario["usuario"].id) == []
