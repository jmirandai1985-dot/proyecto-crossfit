"""Baja de alumno desde Alumnos (`DELETE /usuarios/{id}`): los TRES caminos.

INTEGRACIÓN contra la app real y la rama TEST (la fixture `db` falla cerrado si
`DATABASE_URL` no es de TEST). Mercado Pago se mockea en TODOS los casos:
`mercadopago_cliente.cancelar_preapproval` se reemplaza por un espía, así que este
archivo NUNCA sale a la red ni necesita token real.

`MP_SUSCRIPCION_RECURRENTE_HABILITADA` no interviene en la baja: no se toca ni se
inyecta (sigue en false).

Casos que fija:
  a) alumno SIN plan → baja inmediata (`estado='baja'` + `activo=False`) y CERO
     llamadas a MP;
  b) alumno con un plan que da acceso HOY y SIN cobro automático →
     `baja_programada_en = fecha_expiracion`, `estado`/`activo` INTACTOS (conserva el
     acceso) y CERO llamadas a MP;
  c) alumno con `mp_preapproval_id` y MP que falla (`ErrorMercadoPago`) → 502 y la
     base SIN CAMBIOS (ni `estado`, ni `activo`, ni `baja_programada_en`).
  d) alumno con SOLO el plan de PRUEBA vigente → baja INMEDIATA (la prueba es
     gratis: no es un periodo pagado y no programa la baja), `baja_programada_en`
     queda NULL;
  e) alumno con plan PAGADO y ADEMÁS la prueba → baja diferida con la fecha del
     plan pagado (no la de la prueba, aunque la prueba venza después);
  f) alumno con plan pagado solamente → igual que (b): baja diferida con su fecha.

(a) y (c) ya los cubren `tests/test_baja_alumno_cancela_mp.py` y
`tests/test_baja_programada.py`, pero mockeando el SDK por debajo; acá el mock es la
FUNCIÓN que la baja llama. El caso (b) "plan vigente SIN cobro automático" no estaba
cubierto: los tests de baja programada usan una suscripción CON `preapproval`.

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_baja_alumno_integracion.py -q --noconftest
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

from app.core.security import create_access_token              # noqa: E402
from app.services import mercadopago_cliente as mp            # noqa: E402
from app.utils.santiago import fin_del_dia_chile, hoy_santiago  # noqa: E402

BASE_USUARIOS = "/api/v1/usuarios"


# ── Fixtures ────────────────────────────────────────────────────────────────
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


class _Cancelaciones:
    """Espía de `mercadopago_cliente.cancelar_preapproval` (cero red).

    Anota los ids que la baja pidió cancelar y, si `error` está cargado, lo lanza: es
    exactamente lo que hace el cliente real cuando MP no confirma.
    """

    def __init__(self):
        self.ids = []
        self.error = None
        self.respuesta = {"status": "cancelled"}

    def __call__(self, preapproval_id):
        self.ids.append(preapproval_id)
        if self.error is not None:
            raise self.error
        return dict(self.respuesta, id=preapproval_id)


@pytest.fixture
def cancelaciones(monkeypatch):
    """Sustituye `cancelar_preapproval`: NUNCA se llama a Mercado Pago de verdad."""
    espia = _Cancelaciones()
    monkeypatch.setattr(mp, "cancelar_preapproval", espia)
    return espia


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
        {"n": f"Box Baja Integ {sufijo}", "s": f"box-bint-{sufijo}".lower(),
         "pub": str(uuid.uuid4())}).scalar()


def _insertar_usuario(db, tenant_id, rol, correo, *, rut=None, estado="activo"):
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
    """(estado, activo, baja_programada_en) leídos de la BD, sin caché del ORM."""
    db.rollback()
    db.expire_all()
    return db.execute(text(
        "SELECT estado, activo, baja_programada_en FROM usuarios WHERE id = :i"),
        {"i": usuario_id}).first()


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
    """Box propio con admin y un plan pagado + el plan de prueba: cada test crea su alumno."""
    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}"
    datos = {"sufijo": sufijo, "tenant": None, "admin": None, "plan": None,
             "plan_prueba": None}
    correo_admin = f"bint.admin.{sufijo}@test.local"
    try:
        datos["tenant"] = _insertar_tenant(db, sufijo)
        datos["admin"] = _insertar_usuario(
            db, datos["tenant"], "administrador", correo_admin)
        datos["plan"] = _insertar_plan(db, datos["tenant"], f"Plan BInt {sufijo}")
        # Plan de PRUEBA (gratis): su nombre lleva "prueba", que es lo que reconoce
        # la regla única del Dashboard (`metricas_service.FRAGMENTOS_PLAN_PRUEBA`).
        datos["plan_prueba"] = _insertar_plan(
            db, datos["tenant"], f"Prueba gratis {sufijo}")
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


def _crear(escenario, db, *, estado_sub=None, dias=20, preapproval=False):
    """Crea un alumno y, si `estado_sub`, UNA suscripción de prueba.

    Sin `estado_sub` el alumno no tiene ninguna suscripción (caso a). Con
    `preapproval=True` la fila queda con `mp_preapproval_id` (cobro automático).
    """
    correo = f"bint.{uuid.uuid4().hex[:10]}.{escenario['sufijo']}@test.local"
    usuario_id = _insertar_usuario(
        db, escenario["tenant"], "alumno", correo, rut=_rut_valido())
    datos = {"usuario": usuario_id, "correo": correo, "suscripcion": None,
             "preapproval": None, "fin": None}
    if estado_sub:
        fin = fin_del_dia_chile(hoy_santiago() + timedelta(days=dias))
        preapproval_id = f"preap-bint-{uuid.uuid4().hex[:10]}" if preapproval else None
        datos["suscripcion"] = _insertar_suscripcion(
            db, escenario["tenant"], usuario_id, escenario["plan"],
            estado=estado_sub, expiracion=fin, mp_preapproval_id=preapproval_id)
        datos["preapproval"] = preapproval_id
        datos["fin"] = fin
    db.commit()
    return datos


# ── a) Alumno SIN plan → baja inmediata, sin llamar a MP ────────────────────
def test_alumno_sin_plan_baja_inmediata(cliente, db, escenario, cancelaciones):
    """Sin ninguna suscripción no hay nada que conservar ni que cancelar."""
    datos = _crear(escenario, db)

    respuesta = _baja(cliente, escenario, datos["usuario"])

    assert respuesta.status_code == 204, respuesta.text
    assert cancelaciones.ids == [], "sin cobro automático no se llama a MP"
    fila = _usuario(db, datos["usuario"])
    assert (fila.estado, fila.activo) == ("baja", False)
    assert fila.baja_programada_en is None, "sin plan no hay nada que programar"
    assert [a.accion for a in _auditorias(db, datos["usuario"])] == ["DELETE"]


# ── b) Plan vigente SIN cobro automático → baja programada ──────────────────
def test_plan_vigente_sin_cobro_automatico_programa_la_baja(
        cliente, db, escenario, cancelaciones):
    """Conserva el acceso hasta el último día pagado: estado y activo NO cambian."""
    datos = _crear(escenario, db, estado_sub="activo", dias=20)   # sin preapproval

    respuesta = _baja(cliente, escenario, datos["usuario"])

    assert respuesta.status_code == 204, respuesta.text
    assert cancelaciones.ids == [], "sin cobro automático no se llama a MP"
    fila = _usuario(db, datos["usuario"])
    assert (fila.estado, fila.activo) == ("activo", True), (
        "con plan vigente el alumno sigue entrando y reservando")
    assert fila.baja_programada_en == datos["fin"], (
        "la baja queda programada para el último día pagado")
    assert [a.accion for a in _auditorias(db, datos["usuario"])] == ["UPDATE"]


# ── c) MP falla al cancelar → 502 y la base queda SIN CAMBIOS ───────────────
def test_si_mp_falla_no_se_da_de_baja(cliente, db, escenario, cancelaciones):
    """Primero la plata: si MP no confirma la cancelación, no hay baja."""
    datos = _crear(escenario, db, estado_sub="activo", dias=20, preapproval=True)
    antes = _usuario(db, datos["usuario"])
    assert (antes.estado, antes.activo) == ("activo", True)
    assert antes.baja_programada_en is None
    cancelaciones.error = mp.ErrorMercadoPago("MP caído (simulado)")

    respuesta = _baja(cliente, escenario, datos["usuario"])

    assert respuesta.status_code == 502, respuesta.text
    assert "NO se dio de baja" in respuesta.json()["detail"]
    assert cancelaciones.ids == [datos["preapproval"]], (
        "se intentó cancelar el preapproval del alumno")
    despues = _usuario(db, datos["usuario"])
    assert (despues.estado, despues.activo) == ("activo", True), (
        "sin OK de MP el alumno NO se da de baja")
    assert despues.baja_programada_en is None, "ni se programa la baja"
    assert _auditorias(db, datos["usuario"]) == [], "sin baja no hay auditoría"


# ── d) Solo el plan de PRUEBA vigente → baja INMEDIATA ──────────────────────
def test_solo_plan_prueba_vigente_baja_inmediata(cliente, db, escenario, cancelaciones):
    """La clase de prueba da acceso pero es gratis: NO es un periodo pagado."""
    datos = _crear(escenario, db)                       # alumno sin suscripciones
    fin_prueba = fin_del_dia_chile(hoy_santiago() + timedelta(days=7))
    _insertar_suscripcion(db, escenario["tenant"], datos["usuario"],
                          escenario["plan_prueba"], estado="activo",
                          expiracion=fin_prueba)
    db.commit()

    respuesta = _baja(cliente, escenario, datos["usuario"])

    assert respuesta.status_code == 204, respuesta.text
    assert cancelaciones.ids == [], "sin cobro automático no se llama a MP"
    fila = _usuario(db, datos["usuario"])
    assert (fila.estado, fila.activo) == ("baja", False), (
        "con solo la clase de prueba la baja es inmediata, como quien no tiene plan")
    assert fila.baja_programada_en is None, (
        "la clase de prueba no programa la baja: baja_programada_en queda NULL")
    assert [a.accion for a in _auditorias(db, datos["usuario"])] == ["DELETE"]


# ── e) Plan PAGADO + prueba vigentes → fecha del PAGADO, no la de la prueba ──
def test_plan_pagado_y_prueba_programa_con_la_fecha_del_pagado(
        cliente, db, escenario, cancelaciones):
    """La prueba vence DESPUÉS del plan pagado: la fecha no puede ser la de la prueba."""
    datos = _crear(escenario, db, estado_sub="activo", dias=20)
    fin_prueba = fin_del_dia_chile(hoy_santiago() + timedelta(days=40))
    assert fin_prueba > datos["fin"], "la prueba vence después del plan pagado"
    _insertar_suscripcion(db, escenario["tenant"], datos["usuario"],
                          escenario["plan_prueba"], estado="activo",
                          expiracion=fin_prueba)
    db.commit()

    respuesta = _baja(cliente, escenario, datos["usuario"])

    assert respuesta.status_code == 204, respuesta.text
    assert cancelaciones.ids == [], "sin cobro automático no se llama a MP"
    fila = _usuario(db, datos["usuario"])
    assert (fila.estado, fila.activo) == ("activo", True), (
        "con un plan pagado vigente se conserva el acceso hasta ese día")
    assert fila.baja_programada_en == datos["fin"], (
        "la baja se programa para el último día del plan PAGADO")
    assert fila.baja_programada_en != fin_prueba, (
        "la fecha de la clase de prueba NO se usa para programar la baja")
    assert [a.accion for a in _auditorias(db, datos["usuario"])] == ["UPDATE"]


# ── f) Plan pagado solamente → sin cambios (baja diferida con su fecha) ──────
def test_plan_pagado_solo_programa_la_baja_con_su_fecha(
        cliente, db, escenario, cancelaciones):
    datos = _crear(escenario, db, estado_sub="activo", dias=20)

    respuesta = _baja(cliente, escenario, datos["usuario"])

    assert respuesta.status_code == 204, respuesta.text
    fila = _usuario(db, datos["usuario"])
    assert (fila.estado, fila.activo) == ("activo", True)
    assert fila.baja_programada_en == datos["fin"], (
        "sin prueba de por medio, la fecha sigue siendo la del último día pagado")
    assert [a.accion for a in _auditorias(db, datos["usuario"])] == ["UPDATE"]
