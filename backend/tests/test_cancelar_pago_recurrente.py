"""API: cancelar el COBRO AUTOMÁTICO de una suscripción (`POST .../cancelar-recurrente`).

Qué fija este archivo (integración contra la app real y la rama TEST, con **Mercado
Pago mockeado** — nunca se llama a MP de verdad):

  1. cancela OK: 200 con el mensaje "Cobro automático cancelado en Mercado Pago" y la
     BASE NO CAMBIA (estado de la suscripción, créditos, vencimiento, vínculo con MP y
     el acceso del alumno siguen igual: el estado lo escribe el webhook);
  2. si MP falla: 502 y la base queda SIN CAMBIOS (no se escribe nada antes del OK);
  3. sin `mp_preapproval_id`: 409 y NO se llama a MP;
  4. la auditoría se registra (UPDATE / suscripcion) y, si fallara, la respuesta sigue
     siendo 200 (best-effort);
  5. 404 si la suscripción es de OTRO box, 403 si el que llama no es admin;
  6. `mp.cancelar_preapproval` (unitario, SDK falso): manda `{"status": "cancelled"}` a
     `PUT /preapproval/{id}` y traduce cualquier falla a `ErrorMercadoPago`.

REQUISITO: ENVIRONMENT=test y una DATABASE_URL del branch TEST (el fixture `db` falla
cerrado). Cada test crea SU PROPIO box/alumnos/planes y los borra al final.

Correr (aislado):
    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_cancelar_pago_recurrente.py -q
"""
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.security import create_access_token                    # noqa: E402
from app.services import mercadopago_cliente as mp                   # noqa: E402
from app.utils.santiago import fin_del_dia_chile, hoy_santiago       # noqa: E402

BASE_SUSCRIPCIONES = "/api/v1/suscripciones"
MENSAJE_OK = "Cobro automático cancelado en Mercado Pago"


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


def _insertar_tenant(db, sufijo, etiqueta):
    return db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :pub, true, now()) RETURNING id"""),
        {"n": f"Box {etiqueta} {sufijo}", "s": f"box-{etiqueta}-{sufijo}".lower(),
         "pub": str(uuid.uuid4())}).scalar()


def _insertar_usuario(db, tenant_id, rol, correo):
    return db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, created_at)
        VALUES (:t, :r, :nom, :c, 'x', :rol, true, 'activo', now())
        RETURNING id"""),
        {"t": tenant_id, "r": uuid.uuid4().hex[:10],
         "nom": f"Usuario {rol} {correo}", "c": correo, "rol": rol}).scalar()


def _insertar_plan(db, tenant_id, nombre):
    return db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, 20, false, 40000, 30, true, true) RETURNING id"""),
        {"t": tenant_id, "n": nombre}).scalar()


def _insertar_suscripcion(db, tenant_id, usuario_id, plan_id, *, expiracion,
                          mp_preapproval_id=None, estado="activo"):
    return db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion,
                                   mp_preapproval_id, mp_estado)
        VALUES (:t, :u, :p, :e, 20, 20, now(), :exp, :mp, :mpe)
        RETURNING id"""),
        {"t": tenant_id, "u": usuario_id, "p": plan_id, "e": estado,
         "exp": expiracion, "mp": mp_preapproval_id,
         "mpe": "authorized" if mp_preapproval_id else None}).scalar()


@pytest.fixture
def escenario(db):
    """Dos boxes propios (el del token y OTRO) con admin, alumno, plan y suscripción.

    Se crea desde cero y se borra al final (aunque el test falle): el archivo no
    depende del seed de TEST ni deja residuo.
    """
    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}"
    expiracion = fin_del_dia_chile(hoy_santiago() + timedelta(days=30))

    ids = {"tenant": None, "otro_tenant": None, "admin": None, "alumno": None,
           "alumno_otro": None, "plan": None, "plan_otro": None}
    try:
        ids["tenant"] = _insertar_tenant(db, sufijo, "Recu")
        ids["otro_tenant"] = _insertar_tenant(db, f"{sufijo}b", "Ajeno")
        ids["admin"] = _insertar_usuario(
            db, ids["tenant"], "administrador", f"recu.admin.{sufijo}@test.local")
        ids["alumno"] = _insertar_usuario(
            db, ids["tenant"], "alumno", f"recu.alumno.{sufijo}@test.local")
        ids["alumno_otro"] = _insertar_usuario(
            db, ids["otro_tenant"], "alumno", f"recu.otro.{sufijo}@test.local")
        ids["plan"] = _insertar_plan(db, ids["tenant"], f"Plan Recu {sufijo}")
        ids["plan_otro"] = _insertar_plan(db, ids["otro_tenant"], f"Plan Ajeno {sufijo}")
        db.commit()
    except Exception:
        db.rollback()
        raise

    headers = {"Authorization": "Bearer " + create_access_token({
        "usuario_id": ids["admin"], "tenant_id": ids["tenant"],
        "rol": "administrador", "correo": f"recu.admin.{sufijo}@test.local"})}

    yield {"db": db, "ids": ids, "headers": headers, "expiracion": expiracion,
           "sufijo": sufijo}

    # ── limpieza (siempre, aunque el test falle) ──
    db.rollback()
    try:
        for tabla in ("auditoria", "suscripciones", "usuarios", "planes"):
            for clave in ("tenant", "otro_tenant"):
                db.execute(text(f"DELETE FROM {tabla} WHERE tenant_id = :t"),
                           {"t": ids[clave]})
        for clave in ("tenant", "otro_tenant"):
            db.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": ids[clave]})
        db.commit()
    except Exception as e:
        db.rollback()
        print(f"\n[WARN] no se pudo limpiar el escenario de pago recurrente: {e}")


def _nueva_suscripcion(escenario, *, mp_preapproval_id=None, otro_box=False):
    """Suscripción NUEVA por test (no se comparten: los tests las miran)."""
    db, ids = escenario["db"], escenario["ids"]
    sid = _insertar_suscripcion(
        db,
        ids["otro_tenant"] if otro_box else ids["tenant"],
        ids["alumno_otro"] if otro_box else ids["alumno"],
        ids["plan_otro"] if otro_box else ids["plan"],
        expiracion=escenario["expiracion"],
        mp_preapproval_id=mp_preapproval_id,
    )
    db.commit()
    return sid


def _fila(escenario, suscripcion_id):
    """La suscripción tal como quedó en la BD (sin pasar por el ORM)."""
    return escenario["db"].execute(text(
        "SELECT estado, creditos_totales, creditos_disponibles, fecha_expiracion, "
        "       mp_preapproval_id, mp_estado, usuario_id "
        "FROM suscripciones WHERE id = :i"), {"i": suscripcion_id}).first()


def _usuario(escenario, usuario_id):
    return escenario["db"].execute(text(
        "SELECT estado, activo FROM usuarios WHERE id = :i"),
        {"i": usuario_id}).first()


def _auditorias(escenario, suscripcion_id):
    return escenario["db"].execute(text(
        "SELECT accion, entidad, entidad_id, usuario_id, detalle FROM auditoria "
        "WHERE entidad = 'suscripcion' AND entidad_id = :i ORDER BY id DESC"),
        {"i": suscripcion_id}).all()


def _mp_id():
    return f"preapproval-{uuid.uuid4().hex[:12]}"


@pytest.fixture
def mp_ok(monkeypatch):
    """Mercado Pago mockeado: `cancelar_preapproval` responde OK y anota la llamada.

    Se parchea el atributo del MÓDULO (`app.services.mercadopago_cliente`), que es el
    que usa el endpoint: no hay red, no hay credenciales y no se toca MP de verdad.
    """
    llamadas = []

    def falso(preapproval_id):
        llamadas.append(preapproval_id)
        return {"id": preapproval_id, "status": "cancelled"}

    monkeypatch.setattr(mp, "cancelar_preapproval", falso)
    return llamadas



# ─────────────────────────────────────────────────────────────────────────────
# 1. Cancela OK: MP confirma y la base NO cambia
# ─────────────────────────────────────────────────────────────────────────────
def test_cancela_ok_y_la_base_no_cambia(escenario, cliente, mp_ok):
    preapproval = _mp_id()
    sid = _nueva_suscripcion(escenario, mp_preapproval_id=preapproval)
    antes = _fila(escenario, sid)
    alumno_antes = _usuario(escenario, escenario["ids"]["alumno"])

    resp = cliente.post(f"{BASE_SUSCRIPCIONES}/{sid}/cancelar-recurrente",
                        headers=escenario["headers"])

    assert resp.status_code == 200, resp.text
    cuerpo = resp.json()
    assert cuerpo["ok"] is True
    assert cuerpo["mensaje"] == MENSAJE_OK
    assert cuerpo["mp_preapproval_id"] == preapproval
    assert mp_ok == [preapproval], "se pidió UNA cancelación, con el id de MP"

    despues = _fila(escenario, sid)
    assert despues == antes, "cancelar el cobro NO puede tocar la suscripción"
    assert despues.estado == "activo", (
        "el estado lo escribe el webhook (procesar_preapproval), no este endpoint")
    # El alumno conserva el acceso: no se dio de baja ni se desactivó.
    assert _usuario(escenario, escenario["ids"]["alumno"]) == alumno_antes


# ─────────────────────────────────────────────────────────────────────────────
# 2. MP falla: error y la base queda SIN CAMBIOS
# ─────────────────────────────────────────────────────────────────────────────
def test_si_mp_falla_la_base_no_cambia(escenario, cliente, monkeypatch):
    sid = _nueva_suscripcion(escenario, mp_preapproval_id=_mp_id())
    antes = _fila(escenario, sid)

    def falla(preapproval_id):
        raise mp.ErrorMercadoPago("timeout simulado")

    monkeypatch.setattr(mp, "cancelar_preapproval", falla)
    resp = cliente.post(f"{BASE_SUSCRIPCIONES}/{sid}/cancelar-recurrente",
                        headers=escenario["headers"])

    assert resp.status_code == 502, resp.text
    assert "NO se canceló" in resp.json()["detail"]
    assert _fila(escenario, sid) == antes, "sin OK de MP no se escribe nada"
    assert _auditorias(escenario, sid) == [], "sin OK de MP tampoco se audita"


def test_503_si_la_pasarela_no_esta_disponible(escenario, cliente, monkeypatch):
    sid = _nueva_suscripcion(escenario, mp_preapproval_id=_mp_id())
    antes = _fila(escenario, sid)

    def apagada(preapproval_id):
        raise mp.PagoOnlineNoDisponible("deshabilitado")

    monkeypatch.setattr(mp, "cancelar_preapproval", apagada)
    resp = cliente.post(f"{BASE_SUSCRIPCIONES}/{sid}/cancelar-recurrente",
                        headers=escenario["headers"])

    assert resp.status_code == 503, resp.text
    assert _fila(escenario, sid) == antes


# ─────────────────────────────────────────────────────────────────────────────
# 3. Sin cobro automático: 409 y MP no se llama
# ─────────────────────────────────────────────────────────────────────────────
def test_sin_cobro_automatico_da_409_y_no_llama_a_mp(escenario, cliente, mp_ok):
    sid = _nueva_suscripcion(escenario)          # alta manual: sin mp_preapproval_id
    antes = _fila(escenario, sid)

    resp = cliente.post(f"{BASE_SUSCRIPCIONES}/{sid}/cancelar-recurrente",
                        headers=escenario["headers"])

    assert resp.status_code == 409, resp.text
    assert "no tiene cobro automático" in resp.json()["detail"]
    assert mp_ok == [], "sin vínculo con MP no se llama a MP"
    assert _fila(escenario, sid) == antes



# ─────────────────────────────────────────────────────────────────────────────
# 4. Auditoría: se registra y nunca rompe la respuesta
# ─────────────────────────────────────────────────────────────────────────────
def test_queda_auditado_como_update_de_la_suscripcion(escenario, cliente, mp_ok):
    preapproval = _mp_id()
    sid = _nueva_suscripcion(escenario, mp_preapproval_id=preapproval)

    resp = cliente.post(f"{BASE_SUSCRIPCIONES}/{sid}/cancelar-recurrente",
                        headers=escenario["headers"])
    assert resp.status_code == 200, resp.text

    filas = _auditorias(escenario, sid)
    assert len(filas) == 1, "la cancelación tiene que quedar auditada UNA vez"
    fila = filas[0]
    assert fila.accion == "UPDATE"
    assert fila.entidad == "suscripcion"
    assert fila.entidad_id == sid
    assert fila.usuario_id == escenario["ids"]["admin"]
    assert fila.detalle["accion"] == "cancelar_recurrente"
    assert fila.detalle["mp_preapproval_id"] == preapproval
    assert fila.detalle["usuario_id"] == escenario["ids"]["alumno"]
    assert fila.detalle["mp_estado"] == "cancelled"


def test_la_auditoria_que_falla_no_rompe_la_respuesta(escenario, cliente, mp_ok,
                                                      monkeypatch):
    preapproval = _mp_id()
    sid = _nueva_suscripcion(escenario, mp_preapproval_id=preapproval)

    def boom(*args, **kwargs):
        raise RuntimeError("la tabla auditoria no está disponible")

    monkeypatch.setattr("app.api.v1.suscripciones.registrar_auditoria", boom)
    resp = cliente.post(f"{BASE_SUSCRIPCIONES}/{sid}/cancelar-recurrente",
                        headers=escenario["headers"])

    assert resp.status_code == 200, resp.text
    assert resp.json()["mensaje"] == MENSAJE_OK
    assert mp_ok == [preapproval], (
        "MP ya confirmó: la respuesta no se cae por la auditoría")


# ─────────────────────────────────────────────────────────────────────────────
# 5. Alcance y rol
# ─────────────────────────────────────────────────────────────────────────────
def test_404_si_es_de_otro_box(escenario, cliente, mp_ok):
    sid = _nueva_suscripcion(escenario, mp_preapproval_id=_mp_id(), otro_box=True)

    resp = cliente.post(f"{BASE_SUSCRIPCIONES}/{sid}/cancelar-recurrente",
                        headers=escenario["headers"])

    assert resp.status_code == 404
    assert mp_ok == [], "no se cancela nada de otro box"


def test_requiere_admin(escenario, cliente, mp_ok):
    sid = _nueva_suscripcion(escenario, mp_preapproval_id=_mp_id())
    token_alumno = {"Authorization": "Bearer " + create_access_token({
        "usuario_id": escenario["ids"]["alumno"],
        "tenant_id": escenario["ids"]["tenant"],
        "rol": "alumno", "correo": "recu.alumno@test.local"})}

    resp = cliente.post(f"{BASE_SUSCRIPCIONES}/{sid}/cancelar-recurrente",
                        headers=token_alumno)

    assert resp.status_code == 403
    assert mp_ok == []



# ─────────────────────────────────────────────────────────────────────────────
# 6. `mp.cancelar_preapproval` (unitario, SDK falso: sin red y sin credenciales)
# ─────────────────────────────────────────────────────────────────────────────
TOKEN_MP = "TEST-TOKEN-CANCELAR-RECURRENTE"


class _PreapprovalSDKFalso:
    """`sdk.preapproval()` de mentira: anota el update y responde lo que se le pide."""

    def __init__(self, respuesta=None, error=None):
        self.respuesta = respuesta
        self.error = error
        self.llamadas = []

    def update(self, preapproval_id, datos, request_options=None):
        """`PUT /preapproval/{id}` del SDK real.

        Acepta `request_options`: `mp.cancelar_preapproval` se lo manda
        (`request_options=_opciones_request()` — timeout y reintentos), así que el
        doble tiene que aceptarlo aunque no lo use. Antes el doble sólo tomaba
        `(preapproval_id, datos)` y el test reventaba con `TypeError` en el kwarg.
        """
        self.llamadas.append((preapproval_id, datos))
        self.opciones = request_options
        if self.error is not None:
            raise self.error
        return self.respuesta


class _SDKFalso:
    def __init__(self, preapproval):
        self._preapproval = preapproval

    def preapproval(self):
        return self._preapproval


@pytest.fixture
def sdk_mp(monkeypatch):
    """Monta un SDK falso en la caché del cliente: cero llamadas a Mercado Pago."""
    from app.core.config import settings as settings_mod

    monkeypatch.setattr(settings_mod, "MERCADOPAGO_HABILITADO", True, raising=False)
    monkeypatch.setattr(settings_mod, "MERCADOPAGO_ACCESS_TOKEN", TOKEN_MP,
                        raising=False)
    monkeypatch.setattr(settings_mod, "MERCADOPAGO_MODO", "test", raising=False)

    def _montar(preapproval):
        monkeypatch.setitem(mp._SDK_CACHE, TOKEN_MP, _SDKFalso(preapproval))
        return preapproval

    return _montar


def test_cancelar_preapproval_manda_status_cancelled(sdk_mp):
    """El contrato con MP: `PUT /preapproval/{id}` con `{"status": "cancelled"}`."""
    preapproval = sdk_mp(_PreapprovalSDKFalso(
        respuesta={"status": 200,
                   "response": {"id": "pre-1", "status": "cancelled"}}))

    datos = mp.cancelar_preapproval("pre-1")

    assert datos["status"] == "cancelled"
    assert preapproval.llamadas == [("pre-1", {"status": "cancelled"})]


def test_cancelar_preapproval_traduce_el_error_del_sdk(sdk_mp):
    """Si el SDK revienta (red/timeout), sale `ErrorMercadoPago` y nada más."""
    sdk_mp(_PreapprovalSDKFalso(error=RuntimeError("Connection reset")))

    with pytest.raises(mp.ErrorMercadoPago):
        mp.cancelar_preapproval("pre-1")


def test_cancelar_preapproval_falla_si_mp_no_confirma(sdk_mp):
    """Un 500 (o una respuesta vacía) NO es un OK: se levanta `ErrorMercadoPago`."""
    for respuesta in ({"status": 500, "response": {}},
                      {"status": 200, "response": {}},
                      {"status": 400, "response": {"message": "invalid_status"}}):
        sdk_mp(_PreapprovalSDKFalso(respuesta=respuesta))
        with pytest.raises(mp.ErrorMercadoPago):
            mp.cancelar_preapproval("pre-1")

