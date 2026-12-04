"""Baja PROGRAMADA: al alumno con plan vigente no se le corta el acceso.

Contrato que fija este archivo (integración contra la app real y la rama TEST, con
Mercado Pago **mockeado**):

  1. ALUMNO con plan que da acceso hoy → `baja_programada_en = fecha_expiracion`,
     `estado` sigue `activo` (login y reservas intactos), MP cancelado UNA vez, 204;
  2. sin plan vigente → baja inmediata como siempre;
  3. COACH con plan vigente → baja inmediata (sólo los alumnos se programan);
  4. MP falla → 502 y no se programa nada (la base queda igual);
  5. baja repetida / ya programada → 409 sin llamar de nuevo a MP;
  6. job `ejecutar_bajas_programadas`: fecha pasada → `estado='baja'` + `activo=False`;
     fecha futura → no toca nada; idempotente; y si el alumno VOLVIÓ a tener plan que
     da acceso hoy → NO lo da de baja y limpia `baja_programada_en`;
  7. `GET /usuarios` devuelve `baja_programada_en`.

Cómo se mockea MP (igual que `tests/test_baja_alumno_cancela_mp.py`):
  * la CANCELACIÓN pasa por el SDK (`requests`) → se sustituye
    `mercadopago.http.http_client.HttpClient.request` (el único punto por el que pasan
    todos los verbos);
  * el WEBHOOK usa httpx → `httpx.MockTransport`.

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_baja_programada.py -q
"""
import json
import sys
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
from app.core.security import create_access_token                 # noqa: E402
from app.utils.santiago import fin_del_dia_chile, hoy_santiago    # noqa: E402
from maintenance.ejecutar_bajas_programadas import (              # noqa: E402
    ejecutar_bajas_programadas,
)

TOKEN_MP = "token-de-prueba-baja-programada"
BASE_USUARIOS = "/api/v1/usuarios"

# Respuestas del cliente httpx del WEBHOOK (por path). Ningún test las usa hoy, pero
# el transporte queda mockeado: este archivo NUNCA sale a la red.
RESPUESTAS = {}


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
    from app.core.rate_limit import limiter
    limiter.reset()
    yield


@pytest.fixture(scope="module", autouse=True)
def _mp_sin_red():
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
    """Anota `(método, path, body)` de cada llamada del SDK y responde lo pedido."""

    def __init__(self):
        self.llamadas = []
        self.status = 200
        self.cuerpo = {"id": "preapproval-falso", "status": "cancelled"}
        self.error = None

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
        {"n": f"Box Baja Prog {sufijo}", "s": f"box-bprog-{sufijo}".lower(),
         "pub": str(uuid.uuid4())}).scalar()


def _insertar_usuario(db, tenant_id, rol, correo, *, rut=None, estado="activo",
                      baja_programada_en=None):
    return db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, baja_programada_en, created_at)
        VALUES (:t, :r, :nom, :c, 'x', :rol, :activo, :estado, :baja, now())
        RETURNING id"""),
        {"t": tenant_id, "r": rut, "nom": f"Usuario {rol} {correo}", "c": correo,
         "rol": rol, "activo": estado == "activo", "estado": estado,
         "baja": baja_programada_en}).scalar()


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
    return db.execute(text(
        "SELECT estado, activo, baja_programada_en FROM usuarios WHERE id = :i"),
        {"i": usuario_id}).first()


def _suscripcion(db, suscripcion_id):
    db.rollback()
    db.expire_all()
    return db.execute(text(
        "SELECT estado, mp_estado, fecha_expiracion, mp_preapproval_id "
        "FROM suscripciones WHERE id = :i"), {"i": suscripcion_id}).first()


def _auditorias(db, usuario_id):
    db.rollback()
    return db.execute(text(
        "SELECT accion, detalle FROM auditoria "
        "WHERE entidad = 'usuario' AND entidad_id = :i ORDER BY id"),
        {"i": usuario_id}).all()


def _baja(cliente, escenario, usuario_id):
    return cliente.delete(f"{BASE_USUARIOS}/{usuario_id}",
                          headers=escenario["headers"])



# ── Escenario ───────────────────────────────────────────────────────────────
@pytest.fixture
def escenario(db):
    """Box propio con admin y un plan: cada test crea sus alumnos/coach."""
    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}"
    datos = {"sufijo": sufijo, "tenant": None, "admin": None, "plan": None}
    correo_admin = f"bprog.admin.{sufijo}@test.local"
    try:
        datos["tenant"] = _insertar_tenant(db, sufijo)
        datos["admin"] = _insertar_usuario(
            db, datos["tenant"], "administrador", correo_admin)
        datos["plan"] = _insertar_plan(db, datos["tenant"], f"Plan BProg {sufijo}")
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
        print(f"\n[WARN] no se pudo limpiar el escenario de baja programada: {error}")


def _crear_con_plan(escenario, db, *, rol="alumno", dias=20, estado_sub="activo",
                    preapproval=True, baja_programada_en=None):
    """Crea una persona con UNA suscripción de prueba y devuelve sus datos."""
    correo = f"bprog.{uuid.uuid4().hex[:10]}.{escenario['sufijo']}@test.local"
    usuario_id = _insertar_usuario(
        db, escenario["tenant"], rol, correo, rut=_rut_valido(),
        baja_programada_en=baja_programada_en)
    fin = fin_del_dia_chile(hoy_santiago() + timedelta(days=dias))
    preapproval_id = f"preap-bprog-{uuid.uuid4().hex[:10]}" if preapproval else None
    suscripcion_id = _insertar_suscripcion(
        db, escenario["tenant"], usuario_id, escenario["plan"],
        estado=estado_sub, expiracion=fin, mp_preapproval_id=preapproval_id)
    db.commit()
    return {"usuario": usuario_id, "suscripcion": suscripcion_id,
            "preapproval": preapproval_id, "correo": correo, "fin": fin}



# ── 1. ALUMNO con plan vigente → baja PROGRAMADA ────────────────────────────
def test_baja_con_plan_vigente_programa_la_baja(cliente, db, escenario, mp_sdk):
    datos = _crear_con_plan(escenario, db)

    respuesta = _baja(cliente, escenario, datos["usuario"])

    assert respuesta.status_code == 204, respuesta.text
    # MP se cancela UNA vez (el cobro automático no puede seguir vivo).
    assert mp_sdk.llamadas == [(
        "PUT", f"/preapproval/{datos['preapproval']}",
        {"status": "cancelled"})], mp_sdk.llamadas

    fila = _usuario(db, datos["usuario"])
    assert (fila.estado, fila.activo) == ("activo", True), (
        "con plan vigente el alumno NO se da de baja: conserva el acceso")
    assert fila.baja_programada_en == datos["fin"], (
        "la baja queda programada para el último día pagado")

    sub = _suscripcion(db, datos["suscripcion"])
    assert (sub.estado, sub.mp_estado) == ("activo", None), (
        "la suscripción no se toca a mano (el webhook escribe la traza)")

    auditorias = _auditorias(db, datos["usuario"])
    assert [a.accion for a in auditorias] == ["UPDATE"], auditorias
    # Se compara el INSTANTE (el JSONB guarda el ISO que leyó de la BD, en UTC).
    assert datetime.fromisoformat(
        auditorias[0].detalle["baja_programada_en"]) == datos["fin"]


# ── 2. Sin plan vigente → baja INMEDIATA ────────────────────────────────────
def test_baja_sin_plan_vigente_es_inmediata(cliente, db, escenario, mp_sdk):
    datos = _crear_con_plan(escenario, db, dias=-5, estado_sub="vencido",
                            preapproval=False)

    respuesta = _baja(cliente, escenario, datos["usuario"])

    assert respuesta.status_code == 204, respuesta.text
    assert mp_sdk.llamadas == [], "sin cobro automático no se llama a MP"
    fila = _usuario(db, datos["usuario"])
    assert (fila.estado, fila.activo) == ("baja", False)
    assert fila.baja_programada_en is None
    assert [a.accion for a in _auditorias(db, datos["usuario"])] == ["DELETE"]


# ── 3. COACH con plan vigente → baja INMEDIATA (no se programa) ─────────────
def test_baja_de_un_coach_con_plan_vigente_es_inmediata(cliente, db, escenario,
                                                        mp_sdk):
    datos = _crear_con_plan(escenario, db, rol="coach")

    respuesta = _baja(cliente, escenario, datos["usuario"])

    assert respuesta.status_code == 204, respuesta.text
    assert len(mp_sdk.llamadas) == 1, "el cobro automático se cancela igual"
    fila = _usuario(db, datos["usuario"])
    assert (fila.estado, fila.activo) == ("baja", False), (
        "al coach/staff se le da de baja en el acto (sale de horarios y clases ya)")
    assert fila.baja_programada_en is None
    assert [a.accion for a in _auditorias(db, datos["usuario"])] == ["DELETE"]


# ── 4. MP falla → 502 y NO se programa nada ─────────────────────────────────
@pytest.mark.parametrize("modo", ["500", "timeout"])
def test_si_mp_falla_no_cambia_nada_ni_programa(cliente, db, escenario, mp_sdk,
                                                modo):
    if modo == "500":
        mp_sdk.status = 500
        mp_sdk.cuerpo = {"message": "internal error"}
    else:
        mp_sdk.error = RuntimeError("timeout simulado")
    datos = _crear_con_plan(escenario, db)
    antes_sub = _suscripcion(db, datos["suscripcion"])

    respuesta = _baja(cliente, escenario, datos["usuario"])

    assert respuesta.status_code == 502, respuesta.text
    assert "NO se dio de baja" in respuesta.json()["detail"]
    fila = _usuario(db, datos["usuario"])
    assert (fila.estado, fila.activo, fila.baja_programada_en) == (
        "activo", True, None), "si MP falla no se programa ni se da de baja"
    assert _suscripcion(db, datos["suscripcion"]) == antes_sub
    assert _auditorias(db, datos["usuario"]) == []


# ── 5. Baja repetida / ya programada → 409 sin otra llamada a MP ────────────
def test_baja_programada_no_se_repite(cliente, db, escenario, mp_sdk):
    datos = _crear_con_plan(escenario, db)
    assert _baja(cliente, escenario, datos["usuario"]).status_code == 204

    segunda = _baja(cliente, escenario, datos["usuario"])

    assert segunda.status_code == 409, segunda.text
    assert "baja programada" in segunda.json()["detail"]
    assert len(mp_sdk.llamadas) == 1, "no se vuelve a llamar a MP"
    assert _usuario(db, datos["usuario"]).estado == "activo"



# ── 6. Job: fecha pasada → baja REAL ───────────────────────────────────────
def test_el_job_pasa_a_baja_cuando_el_dia_ya_paso(db, escenario):
    ayer = fin_del_dia_chile(hoy_santiago() - timedelta(days=1))
    datos = _crear_con_plan(escenario, db, dias=-5, estado_sub="vencido",
                            preapproval=False, baja_programada_en=ayer)

    assert ejecutar_bajas_programadas() is True

    fila = _usuario(db, datos["usuario"])
    assert (fila.estado, fila.activo) == ("baja", False), (
        "pasado el último día pagado, el sistema lo deja dado de baja")
    assert fila.baja_programada_en == ayer, "la fecha queda como traza"


# ── 7. Job: fecha futura → no toca nada ────────────────────────────────────
def test_el_job_no_toca_una_fecha_futura(db, escenario):
    futuro = fin_del_dia_chile(hoy_santiago() + timedelta(days=10))
    datos = _crear_con_plan(escenario, db, dias=-5, estado_sub="vencido",
                            preapproval=False, baja_programada_en=futuro)

    assert ejecutar_bajas_programadas() is True

    fila = _usuario(db, datos["usuario"])
    assert (fila.estado, fila.activo) == ("activo", True)
    assert fila.baja_programada_en == futuro, "la programación sigue vigente"


# ── 8. Job: idempotente ────────────────────────────────────────────────────
def test_el_job_es_idempotente(db, escenario):
    ayer = fin_del_dia_chile(hoy_santiago() - timedelta(days=1))
    datos = _crear_con_plan(escenario, db, dias=-5, estado_sub="vencido",
                            preapproval=False, baja_programada_en=ayer)
    assert ejecutar_bajas_programadas() is True
    primera = _usuario(db, datos["usuario"])

    assert ejecutar_bajas_programadas() is True

    assert _usuario(db, datos["usuario"]) == primera, "la 2da corrida no cambia nada"
    assert _auditorias(db, datos["usuario"]) == [], "el job no audita"


# ── 9. Job: volvió a tener acceso → NO da de baja y limpia la programación ──
def test_el_job_no_da_de_baja_si_volvio_a_tener_acceso(db, escenario):
    ayer = fin_del_dia_chile(hoy_santiago() - timedelta(days=1))
    datos = _crear_con_plan(escenario, db, dias=20, estado_sub="activo",
                            preapproval=False, baja_programada_en=ayer)

    assert ejecutar_bajas_programadas() is True

    fila = _usuario(db, datos["usuario"])
    assert (fila.estado, fila.activo) == ("activo", True), (
        "volvió a tener un plan que da acceso hoy: NO se da de baja")
    assert fila.baja_programada_en is None, "y la programación se limpia"


# ── 10. GET /usuarios expone la baja programada ────────────────────────────
def test_get_usuarios_devuelve_baja_programada_en(cliente, db, escenario, mp_sdk):
    datos = _crear_con_plan(escenario, db)
    assert _baja(cliente, escenario, datos["usuario"]).status_code == 204

    respuesta = cliente.get(
        f"{BASE_USUARIOS}/",
        params={"rol": "alumno", "buscar": datos["correo"]},
        headers=escenario["headers"])

    assert respuesta.status_code == 200, respuesta.text
    fila = next(f for f in respuesta.json() if f["id"] == datos["usuario"])
    assert fila["estado"] == "activo", "el alumno sigue activo (no es baja total)"
    assert fila["baja_programada_en"] is not None
    assert datetime.fromisoformat(fila["baja_programada_en"]) == datos["fin"]

