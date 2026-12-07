"""Baja de un alumno: cancela ANTES su cobro automático en Mercado Pago.

Reglas que fija este archivo (integración contra la app real y la rama TEST, con
Mercado Pago **mockeado**: nunca sale un request):

  1. baja CON `preapproval` vivo → MP recibe EXACTAMENTE una cancelación, el alumno
     queda `estado='baja'`/`activo=False` y la suscripción NO se toca a mano;
  2. si MP falla (500 o timeout) → **502** y la base queda SIN CAMBIOS (el alumno sigue
     activo y la suscripción igual);
  3. baja SIN `preapproval` → se da de baja sin llamar a MP;
  4. baja de un alumno ya dado de baja → 409 y **ninguna** llamada nueva a MP;
  5. el webhook `cancelled` que llega DESPUÉS de la baja no reactiva nada (el alumno
     sigue de baja; la suscripción sólo guarda la traza `mp_estado`);
  6. clase de prueba: un RUT de una cuenta dada de baja se rechaza (409, no crea nada);
     un RUT nuevo se acepta (201).

ALCANCE (baja programada): estos casos son la baja INMEDIATA —el alumno NO tiene un
plan que dé acceso hoy— más la cancelación en Mercado Pago. La baja DIFERIDA (alumno
con plan vigente que conserva el acceso hasta el último día pagado) se prueba en
`tests/test_baja_programada.py`.

Cómo se mockea MP:
  * la CANCELACIÓN pasa por el SDK (`requests`), así que se sustituye
    `mercadopago.http.http_client.HttpClient.request` (el único punto por el que pasan
    todos los verbos): el código real corre y sólo se corta el socket;
  * el WEBHOOK usa httpx, así que se usa `httpx.MockTransport` como en
    `tests/test_mp_webhook_suscripciones_integracion.py`.

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_baja_alumno_cancela_mp.py -q
"""
import hashlib
import hmac
import json
import sys
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import mp_webhook as api_mp                        # noqa: E402
from app.core.config import settings                              # noqa: E402
from app.core.security import create_access_token                 # noqa: E402
from app.utils.santiago import fin_del_dia_chile, hoy_santiago    # noqa: E402

TOKEN_MP = "token-de-prueba-baja-cancela-mp"
BASE_USUARIOS = "/api/v1/usuarios"
RUTA_REGISTRO = "/api/v1/alumnos/registro/alumno-nuevo"

# Respuestas del cliente httpx del WEBHOOK (por path). El test las reescribe.
RESPUESTAS = {}


def _firmar_aviso(data_id: str) -> dict:
    """Headers `x-signature` + `x-request-id` con la firma REAL (como MP).

    Mismo helper (y mismo manifest) que `tests/test_cobro_monto_distinto_integracion.py`
    y `tests/test_mp_webhook_suscripciones_integracion.py`:

        id:<data.id>;request-id:<x-request-id>;ts:<ts>;

    firmado con HMAC-SHA256 y `MERCADOPAGO_WEBHOOK_SECRET` del entorno (NUNCA
    literal en el test). El validador del backend NO se parchea: sin firma válida
    el webhook responde 401.
    """
    secreto = (settings.MERCADOPAGO_WEBHOOK_SECRET or "").strip()
    assert secreto, "MERCADOPAGO_WEBHOOK_SECRET vacío: no se puede firmar el aviso"
    ts = int(time.time())
    request_id = f"req-{uuid.uuid4().hex[:16]}"
    manifest = f"id:{data_id};request-id:{request_id};ts:{ts};"
    firma = hmac.new(secreto.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    return {"x-signature": f"ts={ts},v1={firma}", "x-request-id": request_id}


@pytest.fixture(scope="module")
def db():
    """Sesión contra la MISMA rama TEST que ve la API (falla cerrado)."""
    from app.core.config import is_test_db_url, settings
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad")
    sesion = SessionLocal()
    yield sesion
    sesion.close()


@pytest.fixture(scope="module")
def cliente():
    """TestClient del app real (sin levantar servidor y sin correr el lifespan)."""
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


@pytest.fixture(autouse=True)
def _cuota_limpia():
    """El alta pública es 5/hour por IP y la IP de los tests es la misma."""
    from app.core.rate_limit import limiter
    limiter.reset()
    yield


@pytest.fixture(scope="module", autouse=True)
def _webhook_mp_falso():
    """El cliente httpx del WEBHOOK apunta a `MockTransport` (nunca sale a la red)."""
    from app.core.config import settings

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


# ── Doble de la capa HTTP del SDK de MP (equivale a `MockTransport` en `requests`) ──
class _MPSDKFalso:
    """Anota `(método, path, body)` de cada llamada del SDK y responde lo que se le pida.

    El SDK oficial usa `requests`; `httpx.MockTransport` no lo intercepta. Se sustituye
    `HttpClient.request`, el ÚNICO punto por el que pasan todos los verbos: el código
    real de `mercadopago_cliente.cancelar_preapproval` corre completo y sólo se corta
    el socket.
    """

    def __init__(self):
        self.llamadas = []      # [(metodo, path, body_dict)]
        self.status = 200
        self.cuerpo = {"id": "preapproval-falso", "status": "cancelled"}
        self.error = None       # si no es None, el "socket" explota

    def request(self, method, url=None, *args, **kwargs):
        body = kwargs.get("data")
        if isinstance(body, str):
            try:
                body = json.loads(body)
            except ValueError:
                pass
        path = str(url or (args[0] if args else ""))
        if "api.mercadopago.com" in path:
            path = path.split("api.mercadopago.com", 1)[1]
        self.llamadas.append((method, path, body))
        if self.error is not None:
            raise self.error
        return {"status": self.status, "response": self.cuerpo}


@pytest.fixture
def mp_sdk(monkeypatch):
    """Mockea el SDK de MP (cero red) y devuelve el doble con las llamadas."""
    from app.core.config import settings
    from mercadopago.http.http_client import HttpClient

    monkeypatch.setattr(settings, "MERCADOPAGO_HABILITADO", True, raising=False)
    monkeypatch.setattr(settings, "MERCADOPAGO_ACCESS_TOKEN", TOKEN_MP, raising=False)
    monkeypatch.setattr(settings, "MERCADOPAGO_MODO", "test", raising=False)

    falso = _MPSDKFalso()
    monkeypatch.setattr(
        HttpClient, "request",
        lambda self, method, url=None, *a, **kw: falso.request(method, url, *a, **kw))
    return falso


# ── Helpers de datos ────────────────────────────────────────────────────────
def _rut_valido() -> str:
    """RUT chileno válido y único (módulo 11)."""
    cuerpo = str(10_000_000 + uuid.uuid4().int % 90_000_000)
    suma, multiplo = 0, 2
    for digito in reversed(cuerpo):
        suma += int(digito) * multiplo
        multiplo = 2 if multiplo == 7 else multiplo + 1
    resto = 11 - suma % 11
    dv = "0" if resto == 11 else ("K" if resto == 10 else str(resto))
    return f"{cuerpo}-{dv}"


def _insertar_tenant(db, sufijo):
    return db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :pub, true, now()) RETURNING id"""),
        {"n": f"Box Baja MP {sufijo}", "s": f"box-baja-{sufijo}".lower(),
         "pub": str(uuid.uuid4())}).scalar()


def _insertar_usuario(db, tenant_id, rol, correo, rut=None, estado="activo"):
    return db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, created_at)
        VALUES (:t, :r, :nom, :c, 'x', :rol, :activo, :estado, now())
        RETURNING id"""),
        {"t": tenant_id, "r": rut, "nom": f"Usuario {rol} {correo}", "c": correo,
         "rol": rol, "activo": estado == "activo", "estado": estado}).scalar()


def _insertar_plan(db, tenant_id, nombre):
    return db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, 20, false, 40000, 30, true, true) RETURNING id"""),
        {"t": tenant_id, "n": nombre}).scalar()


def _insertar_suscripcion(db, tenant_id, usuario_id, plan_id, *, estado,
                          expiracion, mp_preapproval_id=None):
    return db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion, mp_preapproval_id)
        VALUES (:t, :u, :p, :e, 20, 20, now(), :exp, :mp)
        RETURNING id"""),
        {"t": tenant_id, "u": usuario_id, "p": plan_id, "e": estado,
         "exp": expiracion, "mp": mp_preapproval_id}).scalar()


def _usuario(db, usuario_id):
    db.rollback()
    db.expire_all()
    return db.execute(text("SELECT estado, activo FROM usuarios WHERE id = :i"),
                      {"i": usuario_id}).first()


def _suscripcion(db, suscripcion_id):
    db.rollback()
    db.expire_all()
    return db.execute(text(
        "SELECT estado, mp_estado, fecha_expiracion, mp_preapproval_id "
        "FROM suscripciones WHERE id = :i"), {"i": suscripcion_id}).first()


def _auditorias_de_baja(db, usuario_id):
    db.rollback()
    return db.execute(text(
        "SELECT accion, entidad, detalle FROM auditoria "
        "WHERE entidad = 'usuario' AND entidad_id = :i AND accion = 'DELETE'"),
        {"i": usuario_id}).all()


def _payload_registro(tenant_id, rut, correo):
    return {
        "nombre": "Alumno Prueba Baja", "correo": correo, "rut": rut,
        "sexo": "M", "peso": 70.0, "estatura": 175.0, "telefono": "912345678",
        "fecha_nacimiento": "1990-05-20", "acepta_tyc": True,
        "acepta_salud": True, "tenant_id": tenant_id,
    }



# ── Escenario ───────────────────────────────────────────────────────────────
@pytest.fixture
def escenario(db):
    """Box propio: admin + alumno con cobro automático, alumno sin él y alumno ya de baja."""
    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}"
    datos = {"tenant": None, "admin": None, "plan": None}
    correo_admin = f"baja.admin.{sufijo}@test.local"
    correo_alumno = f"baja.mp.{sufijo}@test.local"
    try:
        datos["tenant"] = _insertar_tenant(db, sufijo)
        datos["admin"] = _insertar_usuario(
            db, datos["tenant"], "administrador", correo_admin)
        datos["plan"] = _insertar_plan(db, datos["tenant"], f"Plan Baja {sufijo}")

        datos["rut_alumno"] = _rut_valido()
        datos["rut_baja"] = _rut_valido()
        datos["correo_alumno"] = correo_alumno
        datos["alumno"] = _insertar_usuario(
            db, datos["tenant"], "alumno", correo_alumno,
            rut=datos["rut_alumno"])
        datos["alumno_sin_mp"] = _insertar_usuario(
            db, datos["tenant"], "alumno", f"baja.sinmp.{sufijo}@test.local",
            rut=_rut_valido())
        datos["alumno_baja"] = _insertar_usuario(
            db, datos["tenant"], "alumno", f"baja.ya.{sufijo}@test.local",
            rut=datos["rut_baja"], estado="baja")

        # PLAN VENCIDO a propósito: este archivo cubre la baja INMEDIATA (sin plan que
        # dé acceso hoy) + la cancelación en MP. La baja DIFERIDA de un alumno con plan
        # vigente vive en `tests/test_baja_programada.py`.
        datos["expiracion"] = fin_del_dia_chile(hoy_santiago() - timedelta(days=5))
        datos["preapproval_id"] = f"preap-baja-{sufijo}"
        datos["suscripcion"] = _insertar_suscripcion(
            db, datos["tenant"], datos["alumno"], datos["plan"],
            estado="vencido", expiracion=datos["expiracion"],
            mp_preapproval_id=datos["preapproval_id"])
        datos["suscripcion_sin_mp"] = _insertar_suscripcion(
            db, datos["tenant"], datos["alumno_sin_mp"], datos["plan"],
            estado="vencido", expiracion=datos["expiracion"])
        db.commit()
    except Exception:
        db.rollback()
        raise

    datos["headers"] = {"Authorization": "Bearer " + create_access_token({
        "usuario_id": datos["admin"], "tenant_id": datos["tenant"],
        "rol": "administrador", "correo": correo_admin})}

    yield datos

    # ── limpieza (siempre, aunque el test falle) ──
    db.rollback()
    try:
        for tabla in ("notificaciones", "notificaciones_enviadas"):
            db.execute(text(
                f"DELETE FROM {tabla} WHERE alumno_id IN "
                "(SELECT id FROM usuarios WHERE tenant_id = :t)"),
                {"t": datos["tenant"]})
        for tabla in ("pagos", "auditoria", "suscripciones", "usuarios", "planes"):
            db.execute(text(f"DELETE FROM {tabla} WHERE tenant_id = :t"),
                       {"t": datos["tenant"]})
        db.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": datos["tenant"]})
        db.commit()
    except Exception as error:  # pragma: no cover - sólo si el test rompió la BD
        db.rollback()
        print(f"\n[WARN] no se pudo limpiar el escenario de baja: {error}")


def _baja(cliente, escenario, usuario_id):
    return cliente.delete(f"{BASE_USUARIOS}/{usuario_id}",
                          headers=escenario["headers"])



# ── 1. Baja con cobro automático: MP recibe UNA cancelación ──────────────────
def test_baja_cancela_el_cobro_automatico_en_mp(cliente, db, escenario, mp_sdk):
    usuario_id = escenario["alumno"]
    antes = _suscripcion(db, escenario["suscripcion"])

    respuesta = _baja(cliente, escenario, usuario_id)

    assert respuesta.status_code == 204, respuesta.text
    # EXACTAMENTE una llamada, al preapproval de SU suscripción y con el body de MP.
    assert mp_sdk.llamadas == [(
        "PUT", f"/preapproval/{escenario['preapproval_id']}",
        {"status": "cancelled"})], mp_sdk.llamadas

    fila = _usuario(db, usuario_id)
    assert (fila.estado, fila.activo) == ("baja", False), "la baja se aplicó"

    despues = _suscripcion(db, escenario["suscripcion"])
    assert despues == antes, (
        "la suscripción NO se toca a mano: el estado y la traza los escribe el webhook")
    assert despues.estado == "vencido" and despues.mp_estado is None

    auditorias = _auditorias_de_baja(db, usuario_id)
    assert len(auditorias) == 1, "la baja queda auditada una sola vez"
    detalle = auditorias[0].detalle
    assert detalle["preapprovals_cancelados"] == [escenario["preapproval_id"]]


# ── 2. MP falla: 502 y la base NO cambia ────────────────────────────────────
@pytest.mark.parametrize("modo", ["500", "timeout"])
def test_si_mp_falla_la_baja_no_se_aplica(cliente, db, escenario, mp_sdk, modo):
    if modo == "500":
        mp_sdk.status = 500
        mp_sdk.cuerpo = {"message": "internal error"}
    else:
        mp_sdk.error = RuntimeError("timeout simulado")

    antes = _suscripcion(db, escenario["suscripcion"])
    respuesta = _baja(cliente, escenario, escenario["alumno"])

    assert respuesta.status_code == 502, respuesta.text
    assert "NO se dio de baja" in respuesta.json()["detail"]
    assert len(mp_sdk.llamadas) == 1, "se intentó cancelar en MP (y falló)"

    fila = _usuario(db, escenario["alumno"])
    assert (fila.estado, fila.activo) == ("activo", True), (
        "si MP no confirma, el alumno NO se da de baja")
    assert _suscripcion(db, escenario["suscripcion"]) == antes
    assert _auditorias_de_baja(db, escenario["alumno"]) == [], (
        "sin baja no hay auditoría de baja")


# ── 3. Sin cobro automático: baja sin llamar a MP ───────────────────────────
def test_baja_sin_preapproval_no_llama_a_mp(cliente, db, escenario, mp_sdk):
    respuesta = _baja(cliente, escenario, escenario["alumno_sin_mp"])

    assert respuesta.status_code == 204, respuesta.text
    assert mp_sdk.llamadas == [], "sin cobro automático no se llama a MP"
    fila = _usuario(db, escenario["alumno_sin_mp"])
    assert (fila.estado, fila.activo) == ("baja", False)


# ── 4. Ya dado de baja: no duplica llamadas ─────────────────────────────────
def test_baja_de_un_alumno_ya_dado_de_baja_no_duplica_llamadas(
        cliente, db, escenario, mp_sdk):
    primera = _baja(cliente, escenario, escenario["alumno"])
    assert primera.status_code == 204, primera.text
    assert len(mp_sdk.llamadas) == 1

    segunda = _baja(cliente, escenario, escenario["alumno"])

    assert segunda.status_code == 409, segunda.text
    assert "ya está dado de baja" in segunda.json()["detail"]
    assert len(mp_sdk.llamadas) == 1, "una baja ya aplicada no vuelve a llamar a MP"
    assert len(_auditorias_de_baja(db, escenario["alumno"])) == 1


# ── 5. El webhook `cancelled` posterior no reactiva ─────────────────────────
def test_el_webhook_cancelled_despues_de_la_baja_no_reactiva(
        cliente, db, escenario, mp_sdk):
    assert _baja(cliente, escenario, escenario["alumno"]).status_code == 204

    preapproval_id = escenario["preapproval_id"]
    RESPUESTAS[f"/preapproval/{preapproval_id}"] = {
        "id": preapproval_id, "status": "cancelled",
        "payer_email": escenario["correo_alumno"], "external_reference": None,
        "auto_recurring": {"transaction_amount": 44000, "currency_id": "CLP",
                           "frequency": 1, "frequency_type": "months"},
        "date_created": "2026-10-31T09:00:00.000-04:00",
    }
    respuesta = cliente.post(
        f"/api/v1/mp/webhook?type=subscription_preapproval&data.id={preapproval_id}",
        json={"id": f"notif-{preapproval_id}", "type": "subscription_preapproval",
              "data": {"id": preapproval_id}},
        headers=_firmar_aviso(preapproval_id))

    assert respuesta.status_code == 200, respuesta.text
    fila = _usuario(db, escenario["alumno"])
    assert (fila.estado, fila.activo) == ("baja", False), (
        "el webhook no puede reactivar a un alumno dado de baja")
    sub = _suscripcion(db, escenario["suscripcion"])
    assert sub.estado == "vencido", (
        "el webhook sólo guarda la traza: no cambia el estado de la suscripción")
    assert sub.mp_estado == "cancelled", "sólo se guarda la traza del webhook"
    assert sub.fecha_expiracion == escenario["expiracion"], "la fecha queda intacta"



# ── 6. Clase de prueba: RUT de una cuenta DADA DE BAJA ─────────────────────
def test_clase_de_prueba_con_rut_de_alumno_en_baja_se_rechaza(
        cliente, db, escenario, mp_sdk):
    """El RUT de un alumno dado de baja NO vuelve a tomar la clase de prueba."""
    # Dominio REAL (no `.local`): el alta pública valida el correo con `EmailStr`.
    correo_nuevo = f"nuevo.rechazado.{uuid.uuid4().hex[:8]}@baja-mp-test.com"

    respuesta = cliente.post(RUTA_REGISTRO, json=_payload_registro(
        escenario["tenant"], escenario["rut_baja"], correo_nuevo))

    assert respuesta.status_code == 409, respuesta.text
    assert "dada de baja" in respuesta.json()["detail"]
    # No se crea NADA (ni usuario, ni suscripción).
    db.rollback()
    creados = db.execute(text(
        "SELECT count(*) FROM usuarios WHERE tenant_id = :t AND correo = :c"),
        {"t": escenario["tenant"], "c": correo_nuevo}).scalar()
    assert creados == 0
    assert mp_sdk.llamadas == [], "el alta de prueba no habla con MP"


# ── 7. Clase de prueba: RUT nuevo (flujo intacto) ──────────────────────────
def test_clase_de_prueba_con_rut_nuevo_se_acepta(cliente, db, escenario, mp_sdk):
    correo_nuevo = f"nuevo.ok.{uuid.uuid4().hex[:8]}@baja-mp-test.com"

    respuesta = cliente.post(RUTA_REGISTRO, json=_payload_registro(
        escenario["tenant"], _rut_valido(), correo_nuevo))

    assert respuesta.status_code == 201, respuesta.text
    db.rollback()
    fila = db.execute(text(
        "SELECT estado, activo FROM usuarios WHERE tenant_id = :t AND correo = :c"),
        {"t": escenario["tenant"], "c": correo_nuevo}).first()
    assert fila is not None
    assert (fila.estado, fila.activo) == ("activo", True)
    # Y nace con su suscripción de prueba (plan "Prueba", la crea el endpoint).
    subs = db.execute(text(
        "SELECT count(*) FROM suscripciones s "
        "JOIN usuarios u ON u.id = s.usuario_id "
        "WHERE s.tenant_id = :t AND u.correo = :c"),
        {"t": escenario["tenant"], "c": correo_nuevo}).scalar()
    assert subs == 1
    assert mp_sdk.llamadas == [], "el alta de prueba no habla con MP"

