"""Integracion de Cargar plan con cobro + descuento por convenio (BD TEST).

Requiere las columnas de la migracion 102 aplicadas en la rama TEST. Cada test
crea su propio tenant y lo borra al final (CASCADE).
"""
import sys
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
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
from app.models.solicitud_plan import SolicitudPlan  # noqa: E402
from app.models.suscripcion import Suscripcion  # noqa: E402
from app.models.transaccion_financiera import TransaccionFinanciera  # noqa: E402
from app.models.usuario import RolUsuario, Usuario  # noqa: E402
from app.services import pagos as pagos_svc  # noqa: E402
from app.utils.santiago import hoy_santiago  # noqa: E402
from tests.limpieza_test import borrar_tenant as _borrar_tenant  # noqa: E402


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


def _crear_tenant(db, etiqueta="cobro"):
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
        rut=("EX" + uuid.uuid4().hex[:8]).upper(),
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


def _hoy_sql():
    hoy = hoy_santiago()
    return hoy, hoy.year, hoy.month


def test_carga_con_cobro_punta_a_punta_y_todas_las_superficies(
        cliente, db):
    tenant = _crear_tenant(db)
    try:
        admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin")
        alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Ana Perez")
        plan = _crear_plan(db, tenant)
        headers_admin = _token(admin, tenant, "administrador")
        idem = f"idem-{uuid.uuid4().hex[:20]}"
        resp = cliente.post(
            "/api/v1/suscripciones/cargar-con-cobro",
            headers=headers_admin,
            json={
                "usuario_id": alumno.id, "plan_id": plan.id,
                "valor_cobrado_clp": 50000, "medio_pago": "transferencia",
                "nota": "acuerdo empresa", "guardar_descuento": True,
                "idempotencia": idem,
            },
        )
        assert resp.status_code == 201, resp.text
        data = resp.json()
        assert data["precio_lista_clp"] == 60000
        assert data["precio_final_clp"] == 50000
        assert data["descuento_clp"] == 10000
        assert data["descuento_pct"] == 16.6667
        assert data["descuento_pct_mostrado"] == 17
        assert data["es_cortesia"] is False

        sus = db.query(Suscripcion).filter(
            Suscripcion.id == data["id"]).one()
        assert sus.precio_pagado_clp == 50000
        pago = db.query(Pago).filter(Pago.id == data["pago_id"]).one()
        assert pago.estado == "aprobado"
        assert pago.origen == "manual_admin"
        assert pago.registrado_por == admin.id
        assert pago.monto_clp == 50000
        assert pago.precio_lista_clp == 60000
        assert pago.descuento_clp == 10000
        assert pago.metodo_pago == "transferencia"
        assert pago.tipo_pago == "transferencia"
        db.refresh(alumno)
        # 2026-12: el descuento del cobro manual queda SOLO en el Pago; ya no se
        # escribe el porcentaje en el alumno aunque `guardar_descuento` venga true.
        assert alumno.descuento_convenio_pct is None
        assert pago.detalle_json["descuento_guardado"] is False
        assert pago.detalle_json["descuento_pct"] == 16.6667

        hoy, anio, mes = _hoy_sql()
        r = cliente.get("/api/v1/kpis/desglose/ingresos",
                        params={"periodo": "dia", "fecha": hoy.isoformat()},
                        headers=headers_admin)
        assert r.status_code == 200, r.text
        fila = next(f for f in r.json()["filas"]
                    if f["fuente"] == "transaccion")
        assert fila["monto"] == 50000
        assert fila["origen"] == "Cobro manual"
        assert fila["plan"] == plan.nombre
        r = cliente.get("/api/v1/kpis/desglose/ingresos-membresia",
                        params={"periodo": "mes", "year": anio, "month": mes},
                        headers=headers_admin)
        assert r.status_code == 200, r.text
        assert r.json()["total_cuadre"] == 50000
        r = cliente.get(f"/api/v1/alumnos/{alumno.id}/historial",
                        params={"seccion": "pagos"}, headers=headers_admin)
        assert r.status_code == 200, r.text
        item = next(i for i in r.json()["datos"]["items"]
                    if i["tipo"] == "membresia")
        assert item["monto_clp"] == 50000
        assert item["precio_lista_clp"] == 60000
        assert item["descuento_clp"] == 10000
        # Objeto UNIFORME de descuento armado desde el Pago del cobro manual.
        assert item["descuento"] == {
            "precio_lista_clp": 60000,
            "descuento_clp": 10000,
            "descuento_pct": 16.6667,
            "cobrado_clp": 50000,
            "origen": "manual",
            "sin_cobro": False,
        }
        r = cliente.get("/api/v1/admin/pagos-del-dia", headers=headers_admin)
        assert r.status_code == 200, r.text
        p = next(x for x in r.json()["pagos"] if x["pago_id"] == pago.id)
        assert p["plan"] == plan.nombre
        assert p["canal"] == "Cobro manual"
        assert p["tipo_cobro"] == "Transferencia"
        assert p["metodo"] == "manual_admin"
        assert p["estado"] == "activo"
        r = cliente.get("/api/v1/admin/ingreso-mes",
                        params={"anio": anio, "mes": mes}, headers=headers_admin)
        assert r.status_code == 200 and r.json()["total_clp"] == 50000
        r = cliente.get("/api/v1/admin/membresias-mes",
                        params={"anio": anio, "mes": mes}, headers=headers_admin)
        assert r.status_code == 200, r.text
        assert r.json()["total_altas"] == 1
        assert r.json()["planes"][0]["total_clp"] == 50000
        r = cliente.get("/api/v1/admin/mrr", headers=headers_admin)
        assert r.status_code == 200 and r.json()["total_clp"] == 50000
        r = cliente.get("/api/v1/kpis/desglose/mrr",
                        params={"year": anio, "month": mes},
                        headers=headers_admin)
        assert r.status_code == 200, r.text
        cuerpo = r.json()
        assert cuerpo["total_cuadre"] == 50000
        fila_mrr = next(f for f in cuerpo["filas"]
                        if f["alumno"] == alumno.nombre)
        assert fila_mrr["precio_lista_clp"] == 60000
        assert fila_mrr["precio_pagado_clp"] == 50000
        assert fila_mrr["monto"] == 50000
        r = cliente.get("/api/v1/reportes/", params={"tenant_id": tenant},
                        headers=headers_admin)
        assert r.status_code == 200, r.text
        rep = r.json()
        assert rep["mrr"] == 50000
        assert rep["ingresoMensual"] == 50000
    finally:
        _borrar_tenant(db, tenant)


def test_cortesia_cero_crea_pago_de_cero_sin_transaccion_y_no_aporta_mrr(
        cliente, db):
    tenant = _crear_tenant(db, "cortesia")
    try:
        admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin")
        alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Beto Diaz")
        plan = _crear_plan(db, tenant, nombre="Plan Cortesia")
        headers = _token(admin, tenant, "administrador")
        resp = cliente.post(
            "/api/v1/suscripciones/cargar-con-cobro", headers=headers,
            json={"usuario_id": alumno.id, "plan_id": plan.id,
                  "valor_cobrado_clp": 0, "medio_pago": "otro",
                  "nota": "cortesia", "idempotencia": f"c-{_sufijo()}"},
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["es_cortesia"] is True
        # La cortesía deja su Pago de $0 (migración 108): queda quién la cargó.
        pagos = db.query(Pago).filter(Pago.tenant_id == tenant).all()
        assert len(pagos) == 1, "la cortesía registra un Pago de $0"
        pago = pagos[0]
        db.refresh(pago)
        assert pago.monto_clp == 0
        assert pago.estado == "aprobado"
        assert pago.metodo_pago == "cortesia" and pago.tipo_pago == "cortesia"
        assert pago.registrado_por == admin.id
        assert pago.precio_lista_clp == plan.precio_clp
        assert pago.descuento_clp == plan.precio_clp
        assert db.query(TransaccionFinanciera).filter(
            TransaccionFinanciera.tenant_id == tenant).count() == 0
        sus = db.query(Suscripcion).filter(
            Suscripcion.id == resp.json()["id"]).one()
        assert sus.precio_pagado_clp == 0
        assert sus.pago_id == pago.id
        _, anio, mes = _hoy_sql()
        r = cliente.get("/api/v1/kpis/desglose/mrr",
                        params={"year": anio, "month": mes}, headers=headers)
        assert r.status_code == 200
        assert r.json()["total_filas"] == 0
        r = cliente.get("/api/v1/admin/mrr", headers=headers)
        assert r.status_code == 200 and r.json()["total_clp"] == 0
    finally:
        _borrar_tenant(db, tenant)


def test_inicio_al_vencer_plan_actual_y_doble_envio_idempotente(cliente, db):
    tenant = _crear_tenant(db, "inicio")
    try:
        admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin")
        alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Carla Rojas")
        plan = _crear_plan(db, tenant, nombre="Plan Renovacion")
        hoy = hoy_santiago()
        vence = hoy + timedelta(days=5)
        db.add(Suscripcion(
            tenant_id=tenant, usuario_id=alumno.id, plan_id=plan.id,
            estado="activo", creditos_totales=12, creditos_disponibles=5,
            fecha_inicio=datetime.combine(hoy - timedelta(days=10),
                                          datetime.min.time(), tzinfo=timezone.utc),
            fecha_expiracion=datetime.combine(vence, datetime.max.time(),
                                              tzinfo=timezone.utc),
        ))
        db.commit()
        headers = _token(admin, tenant, "administrador")
        idem = f"doble-{_sufijo()}"
        payload = {
            "usuario_id": alumno.id, "plan_id": plan.id,
            "valor_cobrado_clp": 50000, "medio_pago": "efectivo",
            "guardar_descuento": False, "idempotencia": idem,
        }
        r1 = cliente.post("/api/v1/suscripciones/cargar-con-cobro",
                          headers=headers, json=payload)
        assert r1.status_code == 201, r1.text
        d1 = r1.json()
        assert d1["motivo_inicio"] == "al_vencer_plan_actual"
        assert d1["fecha_inicio"].startswith(
            (vence + timedelta(days=1)).isoformat())
        r2 = cliente.post("/api/v1/suscripciones/cargar-con-cobro",
                          headers=headers, json=payload)
        assert r2.status_code == 201, r2.text
        assert r2.json()["id"] == d1["id"]
        assert r2.json()["idempotente"] is True
        assert db.query(Suscripcion).filter(
            Suscripcion.tenant_id == tenant).count() == 2
        assert db.query(Pago).filter(Pago.tenant_id == tenant).count() == 1
    finally:
        _borrar_tenant(db, tenant)


def test_compra_con_tarjeta_no_aplica_el_convenio_informativo(
        cliente, db, monkeypatch):
    """2026-12: el convenio guardado en el alumno es SOLO INFORMATIVO.

    Con 16,6667 % guardado, la vitrina y la compra por Mercado Pago cobran el
    PRECIO DE LISTA (no 50.000) y el porcentaje no viaja como origen de descuento.
    """
    from app.services import mercadopago_cliente as mp
    tenant = _crear_tenant(db, "tarjeta")
    try:
        admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin")
        alumna = _crear_usuario(db, tenant, RolUsuario.alumno, "Dana Soto")
        plan = _crear_plan(db, tenant, nombre="Plan Mensual")
        headers_admin = _token(admin, tenant, "administrador")
        r = cliente.put(
            f"/api/v1/usuarios/{alumna.id}/descuento-convenio",
            headers=headers_admin, json={"pct": 16.6667})
        assert r.status_code == 200, r.text
        assert r.json()["descuento_convenio_pct"] == 16.6667
        assert r.json()["descuento_pct_mostrado"] == 17

        headers_alumna = _token(alumna, tenant, "alumno")
        r = cliente.get("/api/v1/beneficios/mios",
                        params={"plan_ids": plan.id}, headers=headers_alumna)
        assert r.status_code == 200, r.text
        precios = r.json()
        assert precios["descuento_origen"] is None, "el convenio ya no es origen de descuento"
        assert precios["descuento_pct"] is None
        assert precios["descuento_convenio_pct"] is None
        assert precios["precios"] == {}, "sin F2 ni referido no hay precios con descuento"

        monkeypatch.setattr(mp, "configuracion", lambda: {
            "access_token": "test", "modo": "test", "sandbox": True,
            "test_buyer_email": "buyer@test.local", "webhook_secret": "s",
            "notification_url": "", "back_url_base": "https://app.test",
        })
        preference_id = f"pref-test-{uuid.uuid4().hex}"
        monkeypatch.setattr(
            mp, "crear_preferencia",
            lambda **kwargs: (preference_id, "https://mp.test/init"))
        r = cliente.post("/api/v1/pagos/membresia", headers=headers_alumna,
                         json={"plan_id": plan.id})
        assert r.status_code == 200, r.text
        assert r.json()["monto_clp"] == 60000, "se cobra el precio de lista"

        solicitud = db.query(SolicitudPlan).filter(
            SolicitudPlan.alumno_id == alumna.id).one()
        pago = db.query(Pago).filter(Pago.usuario_id == alumna.id).one()
        assert pago.preference_id == preference_id
        assert solicitud.precio_final_clp == 60000
        assert pago.monto_clp == 60000
        assert pago.precio_lista_clp == 60000
        assert pago.descuento_clp == 0

        solicitud.estado = "pending"
        db.commit()
        payment_id = f"mp-test-{uuid.uuid4().hex}"
        detalle = {
            "id": payment_id, "status": "approved",
            "transaction_amount": 60000, "payment_method_id": "visa",
            "payment_type_id": "credit_card",
            "date_approved": datetime.now(timezone.utc).isoformat(),
        }
        resultado = pagos_svc.aplicar_pago(db, pago, detalle)
        assert resultado == "aplicado"
        db.expire_all()
        sus = db.query(Suscripcion).filter(
            Suscripcion.usuario_id == alumna.id).one()
        assert sus.precio_pagado_clp == 60000
        pago = db.query(Pago).filter(Pago.id == pago.id).one()
        assert pago.payment_id == payment_id
        assert pago.estado == "aprobado"
        assert pago.precio_lista_clp == 60000
        assert pago.descuento_clp == 0
        # El porcentaje guardado SIGUE en el alumno (es informativo, no se borra).
        db.refresh(alumna)
        assert alumna.descuento_convenio_pct == Decimal("16.6667")
    finally:
        _borrar_tenant(db, tenant)


def test_opciones_sin_cobro_bloqueadas_si_ya_tuvo_plan(cliente, db):
    tenant = _crear_tenant(db, "sincobro")
    try:
        admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin")
        alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Elena Vega")
        plan = _crear_plan(db, tenant, nombre="Plan Bloqueo")
        headers = _token(admin, tenant, "administrador")
        r = cliente.post(
            "/api/v1/suscripciones/cargar-con-cobro", headers=headers,
            json={"usuario_id": alumno.id, "plan_id": plan.id,
                  "valor_cobrado_clp": 50000, "medio_pago": "transferencia",
                  "idempotencia": f"b-{_sufijo()}"},
        )
        assert r.status_code == 201, r.text
        vence = (hoy_santiago() + timedelta(days=10)).isoformat()
        r = cliente.post(
            "/api/v1/suscripciones/cargar-existente", headers=headers,
            json={"usuario_id": alumno.id, "plan_id": plan.id,
                  "clases_restantes": 3, "fecha_vencimiento": vence},
        )
        assert r.status_code == 409, r.text
        r = cliente.post(
            "/api/v1/suscripciones/cargar-extendido", headers=headers,
            json={"usuario_id": alumno.id, "plan_base_id": plan.id,
                  "periodo_meses": 3, "fecha_termino": vence},
        )
        assert r.status_code == 409, r.text
    finally:
        _borrar_tenant(db, tenant)
