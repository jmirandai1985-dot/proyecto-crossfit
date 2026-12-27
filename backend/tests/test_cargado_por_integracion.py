"""Integracion: las CORTESIAS guardan quien las cargo (bloque 4, BD TEST).

Antes una cortesia (`valor_cobrado_clp = 0` en "Cargar plan con cobro") no
creaba `Pago` (el CHECK `ck_pagos_monto_positivo` era `monto_clp > 0`), asi que
no habia forma de saber que admin regalo el plan. Desde la migracion 108:

  * la cortesia crea un `Pago` `aprobado` de $0 (concepto `membresia`, origen
    `manual_admin`, `registrado_por` = el admin, `metodo_pago`/`tipo_pago` =
    `cortesia`, `precio_lista_clp` y `descuento_clp` = precio de lista) y
    `suscripciones.pago_id` apunta a ese Pago;
  * NO crea `TransaccionFinanciera` (no hay ingreso: no entro plata);
  * el reintento idempotente devuelve el resultado existente sin duplicar plan
    ni Pago;
  * un cobro normal (valor > 0) sigue creando su `Pago` > 0 como siempre;
  * "Pagos del dia" muestra Medio de pago "Cortesía" y Cargado por = el admin.

Cada test crea su propio box y lo borra al final (CASCADE). Necesita la rama
TEST con la migracion 108 aplicada.

    cd backend && py -3.12 -m pytest tests/test_cargado_por_integracion.py -q
"""
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.config import is_test_db_url, settings  # noqa: E402
from app.core.security import create_access_token  # noqa: E402
from app.models.pago import Pago  # noqa: E402
from app.models.plan import Plan  # noqa: E402
from app.models.suscripcion import Suscripcion  # noqa: E402
from app.models.transaccion_financiera import TransaccionFinanciera  # noqa: E402
from app.models.usuario import RolUsuario, Usuario  # noqa: E402
from tests.limpieza_test import borrar_tenant as _borrar_tenant  # noqa: E402

RUTA = "/api/v1/suscripciones/cargar-con-cobro"


@pytest.fixture
def db():
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad")
    sesion = SessionLocal()
    yield sesion
    sesion.rollback()
    sesion.close()


@pytest.fixture(autouse=True)
def _sin_rate_limit(monkeypatch):
    from app.core.rate_limit import limiter
    monkeypatch.setattr(limiter, "enabled", False, raising=False)
    try:
        limiter.reset()
    except Exception:  # noqa: BLE001
        pass


@pytest.fixture(scope="module")
def cliente():
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


def _sufijo():
    return uuid.uuid4().hex[:10]


def _crear_tenant(db, etiqueta="cargado"):
    suf = _sufijo()
    tid = db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :p, true, now()) RETURNING id
    """), {"n": f"Box {etiqueta} {suf}", "s": f"box-{etiqueta}-{suf}",
           "p": str(uuid.uuid4())}).scalar()
    db.commit()
    return tid


def _crear_usuario(db, tenant_id, rol, nombre="Test"):
    usuario = Usuario(
        tenant_id=tenant_id,
        rut=("CA" + uuid.uuid4().hex[:8]).upper(),
        nombre=nombre,
        correo=f"{uuid.uuid4().hex[:10]}@test.local",
        password_hash="x", rol=rol, activo=True, estado="activo",
    )
    db.add(usuario)
    db.commit()
    db.refresh(usuario)
    return usuario


def _crear_plan(db, tenant_id, *, nombre="Plan Full", precio=60000,
                creditos=12, duracion=30):
    plan = Plan(
        tenant_id=tenant_id, nombre=f"{nombre} {_sufijo()[:5]}",
        creditos=creditos, es_ilimitado=False, precio_clp=precio,
        duracion_dias=duracion, activo=True, es_comercial=True,
        genero="masculino",
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return plan


def _token(usuario, tenant_id, rol):
    return {"Authorization": "Bearer " + create_access_token({
        "usuario_id": usuario.id,
        "tenant_id": tenant_id,
        "rol": rol,
        "correo": usuario.correo,
    })}


def _escenario(db, etiqueta="cargado"):
    """Box nuevo con un admin (el que carga) y un alumno con su plan."""
    tenant = _crear_tenant(db, etiqueta)
    admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin Cargo")
    alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Alumno Cortesia")
    plan = _crear_plan(db, tenant)
    return {"tenant": tenant, "admin": admin, "alumno": alumno, "plan": plan,
            "headers": _token(admin, tenant, "administrador")}


def _cargar(cliente, e, *, valor, medio="otro", idempotencia=None):
    cuerpo = {"usuario_id": e["alumno"].id, "plan_id": e["plan"].id,
              "valor_cobrado_clp": valor, "medio_pago": medio,
              "nota": "cortesia del box"}
    if idempotencia:
        cuerpo["idempotencia"] = idempotencia
    return cliente.post(RUTA, headers=e["headers"], json=cuerpo)


def _pagos_del_tenant(db, tenant):
    return db.query(Pago).filter(Pago.tenant_id == tenant).all()


# ── (a) La cortesía crea su Pago de $0 con quién la cargó ────────────────────
def test_1_cortesia_crea_pago_de_cero_con_quien_la_cargo(cliente, db):
    e = _escenario(db)
    try:
        resp = _cargar(cliente, e, valor=0,
                       idempotencia=f"cortesia-{_sufijo()}")
        assert resp.status_code == 201, resp.text
        cuerpo = resp.json()
        assert cuerpo["es_cortesia"] is True
        assert cuerpo["precio_final_clp"] == 0
        assert cuerpo["pago_id"], "la respuesta trae el id del Pago de $0"

        pagos = _pagos_del_tenant(db, e["tenant"])
        assert len(pagos) == 1, "la cortesía registra exactamente un Pago"
        pago = pagos[0]
        db.refresh(pago)
        assert pago.id == cuerpo["pago_id"]
        assert pago.monto_clp == 0
        assert pago.estado == "aprobado"
        assert pago.concepto == "membresia"
        assert pago.origen == "manual_admin" and pago.proveedor == "manual_admin"
        assert pago.registrado_por == e["admin"].id
        assert pago.metodo_pago == "cortesia"
        assert pago.tipo_pago == "cortesia"
        assert pago.estado_detalle == "cortesia_admin"
        assert pago.precio_lista_clp == e["plan"].precio_clp
        assert pago.descuento_clp == e["plan"].precio_clp, "cortesía = 100 %"
        assert (pago.detalle_json or {}).get("es_cortesia") is True
        assert (pago.detalle_json or {}).get("registrado_por") == e["admin"].id
        assert pago.pagado_en is not None
        assert pago.referencia_tipo == "suscripcion"

        sus = db.query(Suscripcion).filter(
            Suscripcion.id == cuerpo["id"]).one()
        db.refresh(sus)
        assert sus.precio_pagado_clp == 0
        assert sus.pago_id == pago.id, "la suscripción queda atada a su Pago"
        assert pago.referencia_id == sus.id

        # "Pagos del día": la fila dice "Cortesía" y quién la cargó.
        dia = cliente.get("/api/v1/admin/pagos-del-dia", headers=e["headers"])
        assert dia.status_code == 200, dia.text
        fila = next(p for p in dia.json()["pagos"] if p["pago_id"] == pago.id)
        assert fila["medio_pago"] == "Cortesía"
        assert fila["tipo_cobro"] == "Cortesía"
        assert fila["cargado_por"] == e["admin"].nombre
        assert fila["monto_clp"] == 0
    finally:
        _borrar_tenant(db, e["tenant"])


# ── (b) La cortesía NO crea TransaccionFinanciera ────────────────────────────
def test_2_cortesia_no_crea_transaccion_financiera(cliente, db):
    e = _escenario(db, "cortesia")
    try:
        resp = _cargar(cliente, e, valor=0, idempotencia=f"c-{_sufijo()}")
        assert resp.status_code == 201, resp.text
        assert resp.json()["es_cortesia"] is True
        assert db.query(TransaccionFinanciera).filter(
            TransaccionFinanciera.tenant_id == e["tenant"]).count() == 0, (
            "una cortesía no es un ingreso: no deja TransaccionFinanciera")
        assert len(_pagos_del_tenant(db, e["tenant"])) == 1
    finally:
        _borrar_tenant(db, e["tenant"])


# ── (c) El reintento idempotente no duplica ──────────────────────────────────
def test_3_reintento_idempotente_no_duplica(cliente, db):
    e = _escenario(db, "idempotencia")
    try:
        clave = f"cortesia-{_sufijo()}"
        primera = _cargar(cliente, e, valor=0, idempotencia=clave)
        assert primera.status_code == 201, primera.text
        assert primera.json()["idempotente"] is False
        pago_id = primera.json()["pago_id"]

        segunda = _cargar(cliente, e, valor=0, idempotencia=clave)
        assert segunda.status_code == 201, segunda.text
        cuerpo = segunda.json()
        assert cuerpo["idempotente"] is True
        assert cuerpo["id"] == primera.json()["id"]
        assert cuerpo["es_cortesia"] is True
        assert cuerpo["pago_id"] == pago_id

        assert len(_pagos_del_tenant(db, e["tenant"])) == 1, (
            "no se duplica el Pago de la cortesía")
        assert db.query(Suscripcion).filter(
            Suscripcion.tenant_id == e["tenant"],
            Suscripcion.usuario_id == e["alumno"].id).count() == 1, (
            "no se duplica la suscripción")
        assert db.query(TransaccionFinanciera).filter(
            TransaccionFinanciera.tenant_id == e["tenant"]).count() == 0
    finally:
        _borrar_tenant(db, e["tenant"])


# ── (d) Un cobro normal sigue creando su Pago > 0 ────────────────────────────
def test_4_cobro_normal_sigue_creando_pago_mayor_a_cero(cliente, db):
    e = _escenario(db, "normal")
    try:
        resp = _cargar(cliente, e, valor=50000, medio="transferencia",
                       idempotencia=f"n-{_sufijo()}")
        assert resp.status_code == 201, resp.text
        cuerpo = resp.json()
        assert cuerpo["es_cortesia"] is False
        assert cuerpo["precio_final_clp"] == 50000

        pagos = _pagos_del_tenant(db, e["tenant"])
        assert len(pagos) == 1
        pago = pagos[0]
        db.refresh(pago)
        assert pago.monto_clp == 50000
        assert pago.estado == "aprobado"
        assert pago.registrado_por == e["admin"].id
        assert pago.metodo_pago == "transferencia"
        assert pago.tipo_pago == "transferencia"
        assert pago.estado_detalle == "cobro_manual_admin"
        assert pago.descuento_clp == e["plan"].precio_clp - 50000
        assert (pago.detalle_json or {}).get("es_cortesia") is None, (
            "el cobro normal no se marca como cortesía")
        assert db.query(TransaccionFinanciera).filter(
            TransaccionFinanciera.tenant_id == e["tenant"]).count() == 1, (
            "el cobro normal SÍ registra su ingreso")

        sus = db.query(Suscripcion).filter(Suscripcion.id == cuerpo["id"]).one()
        db.refresh(sus)
        assert sus.pago_id == pago.id
        assert sus.precio_pagado_clp == 50000
    finally:
        _borrar_tenant(db, e["tenant"])
