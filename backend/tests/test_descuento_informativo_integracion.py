"""Integracion acotada (BD TEST, TestClient in-process): descuento informativo.

Decision 2026-12: `usuarios.descuento_convenio_pct` es SOLO INFORMATIVO y el
descuento real de cada plan vive en su `Pago`. Este archivo toca SOLO los
endpoints que cambian de dinero/forma:

  * `GET /usuarios/{id}` y la bandera del padron (`?con_beneficios=true`): el
    porcentaje informativo vale hasta la `fecha_expiracion` del plan EN CURSO;
    sin plan, vencido o con un plan EN COLA no figura vigente.
  * `GET /suscripciones`, `GET /alumnos/{id}/historial` (pagos, membresias y
    resumen): objeto UNIFORME
    {precio_lista_clp, descuento_clp, descuento_pct, cobrado_clp, origen, sin_cobro}
    armado desde el `Pago`; plan SIN pago -> `sin_cobro=True` y NO suma en
    `totales.descuentos_clp`; cortesia -> `origen='cortesia'` 100 %; cobro manual
    -> `origen='manual'`.

Cada test crea su propio tenant y lo borra al final (CASCADE).
Correr:
    ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest tests/test_descuento_informativo_integracion.py -q
"""
import sys
import uuid
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.config import is_test_db_url, settings  # noqa: E402
from app.core.security import create_access_token  # noqa: E402
from app.models.plan import Plan  # noqa: E402
from app.models.suscripcion import Suscripcion  # noqa: E402
from app.models.usuario import RolUsuario, Usuario  # noqa: E402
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
    monkeypatch.setattr(settings, "EMAIL_MODO", "noop")


@pytest.fixture(scope="module")
def cliente():
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


def _sufijo():
    return uuid.uuid4().hex[:10]


def _crear_tenant(db, etiqueta="descuento"):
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
        tenant_id=tenant_id, rut=("EX" + uuid.uuid4().hex[:8]).upper(),
        nombre=nombre, correo=f"{uuid.uuid4().hex[:10]}@example.cl",
        password_hash="x", rol=rol, activo=True, estado="activo",
    )
    db.add(usuario)
    db.commit()
    db.refresh(usuario)
    return usuario


def _crear_plan(db, tenant_id, *, nombre="Plan Descuento", precio=60000):
    plan = Plan(
        tenant_id=tenant_id, nombre=f"{nombre} {_sufijo()[:5]}",
        creditos=12, es_ilimitado=False, precio_clp=precio,
        duracion_dias=30, activo=True, es_comercial=True,
        genero="masculino",
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return plan


def _token(usuario, tenant_id, rol):
    return {"Authorization": "Bearer " + create_access_token({
        "usuario_id": usuario.id, "tenant_id": tenant_id, "rol": rol,
        "correo": usuario.correo,
    })}


def _suscripcion(db, tenant_id, alumno_id, plan_id, *, desde, hasta,
                 estado="activo", pago_id=None):
    sus = Suscripcion(
        tenant_id=tenant_id, usuario_id=alumno_id, plan_id=plan_id,
        estado=estado, creditos_totales=12, creditos_disponibles=12,
        fecha_inicio=datetime.combine(desde, time(12, 0), tzinfo=timezone.utc),
        fecha_expiracion=datetime.combine(hasta, time(12, 0), tzinfo=timezone.utc),
        pago_id=pago_id,
    )
    db.add(sus)
    db.commit()
    db.refresh(sus)
    return sus


def test_convenio_informativo_solo_vigente_con_plan_en_curso(cliente, db):
    """Ficha y padrón: el % informativo vale hasta la expiración del plan EN CURSO."""
    tenant = _crear_tenant(db, "ficha")
    try:
        admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin")
        alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Alumna Informe")
        plan = _crear_plan(db, tenant)
        headers = _token(admin, tenant, "administrador")
        r = cliente.put(f"/api/v1/usuarios/{alumno.id}/descuento-convenio",
                        headers=headers, json={"pct": 21.5686})
        assert r.status_code == 200, r.text

        # Sin plan en curso: el porcentaje está guardado (se puede editar) pero NO vigente.
        ficha = cliente.get(f"/api/v1/usuarios/{alumno.id}", headers=headers).json()
        assert ficha["descuento_convenio_pct"] == 21.5686
        assert ficha["descuento_convenio_vigente_pct"] is None
        assert ficha["descuento_convenio_vigente_hasta"] is None

        hoy = hoy_santiago()
        vence = hoy + timedelta(days=10)
        en_curso = _suscripcion(db, tenant, alumno.id, plan.id,
                                desde=hoy - timedelta(days=5), hasta=vence)
        # Plan EN COLA (empieza después): NO extiende la vigencia informativa.
        _suscripcion(db, tenant, alumno.id, plan.id,
                     desde=vence + timedelta(days=1),
                     hasta=vence + timedelta(days=31))

        ficha = cliente.get(f"/api/v1/usuarios/{alumno.id}", headers=headers).json()
        assert ficha["descuento_convenio_pct"] == 21.5686
        assert ficha["descuento_convenio_vigente_pct"] == 21.5686
        assert ficha["descuento_convenio_vigente_hasta"] == vence.isoformat()

        r = cliente.get("/api/v1/usuarios/", headers=headers,
                        params={"rol": "alumno", "con_beneficios": "true"})
        assert r.status_code == 200, r.text
        fila = next(u for u in r.json() if u["id"] == alumno.id)
        assert fila["tiene_convenio"] is True
        assert fila["descuento_pct_mostrado"] == 22

        # Pasada la fecha del plan en curso -> deja de estar vigente (sin tocar el dato).
        en_curso.fecha_expiracion = datetime.combine(
            hoy - timedelta(days=1), time(12, 0), tzinfo=timezone.utc)
        db.commit()
        ficha = cliente.get(f"/api/v1/usuarios/{alumno.id}", headers=headers).json()
        assert ficha["descuento_convenio_pct"] == 21.5686
        assert ficha["descuento_convenio_vigente_pct"] is None
        r = cliente.get("/api/v1/usuarios/", headers=headers,
                        params={"rol": "alumno", "con_beneficios": "true"})
        fila = next(u for u in r.json() if u["id"] == alumno.id)
        assert fila["tiene_convenio"] is False
    finally:
        _borrar_tenant(db, tenant)


def test_objeto_uniforme_desde_el_pago_en_suscripciones_e_historial(cliente, db):
    """El descuento sale del `Pago`: manual con %, y plan SIN pago = sin_cobro."""
    tenant = _crear_tenant(db, "objeto")
    try:
        admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin")
        alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Beto Objeto")
        plan = _crear_plan(db, tenant, precio=60000)
        headers = _token(admin, tenant, "administrador")
        r = cliente.post("/api/v1/suscripciones/cargar-con-cobro", headers=headers,
                         json={
                             "usuario_id": alumno.id, "plan_id": plan.id,
                             "valor_cobrado_clp": 40000, "medio_pago": "transferencia",
                             "nota": "convenio empresa", "guardar_descuento": True,
                             "idempotencia": f"idem-{_sufijo()}",
                         })
        assert r.status_code == 201, r.text
        con_pago = r.json()
        # Plan viejo cargado SIN cobro (no tiene Pago): no se le inventa descuento.
        hoy = hoy_santiago()
        sin_pago = _suscripcion(db, tenant, alumno.id, plan.id,
                                desde=hoy - timedelta(days=40),
                                hasta=hoy - timedelta(days=10), estado="vencido")

        esperado_manual = {
            "precio_lista_clp": 60000, "descuento_clp": 20000,
            "descuento_pct": 33.3333, "cobrado_clp": 40000,
            "origen": "manual", "sin_cobro": False,
        }
        esperado_sin_cobro = {
            "precio_lista_clp": 60000, "descuento_clp": 0, "descuento_pct": 0.0,
            "cobrado_clp": 0, "origen": "ninguno", "sin_cobro": True,
        }

        # 1) GET /suscripciones
        r = cliente.get("/api/v1/suscripciones", headers=headers,
                        params={"usuario_id": alumno.id})
        assert r.status_code == 200, r.text
        por_id = {f["id"]: f for f in r.json()}
        assert por_id[con_pago["id"]]["descuento"] == esperado_manual
        assert por_id[sin_pago.id]["descuento"] == esperado_sin_cobro

        # 2) Detalle de pagos
        r = cliente.get(f"/api/v1/alumnos/{alumno.id}/historial", headers=headers,
                        params={"seccion": "pagos"})
        assert r.status_code == 200, r.text
        datos = r.json()["datos"]
        items = {i["referencia_id"]: i for i in datos["items"]
                 if i["tipo"] == "membresia"}
        assert items[con_pago["id"]]["descuento"] == esperado_manual
        assert items[con_pago["id"]]["precio_lista_clp"] == 60000
        assert items[con_pago["id"]]["descuento_clp"] == 20000
        # Plan sin Pago: 0 y sin_cobro; y NO suma en el total de descuentos.
        assert items[sin_pago.id]["descuento"] == esperado_sin_cobro
        assert items[sin_pago.id]["descuento_clp"] == 0
        assert datos["totales"]["descuentos_clp"] == 20000

        # 3) Membresías
        r = cliente.get(f"/api/v1/alumnos/{alumno.id}/historial", headers=headers,
                        params={"seccion": "membresias"})
        assert r.status_code == 200, r.text
        filas = {f["id"]: f for f in r.json()["datos"]["suscripciones"]}
        assert filas[con_pago["id"]]["descuento"] == esperado_manual
        assert filas[sin_pago.id]["descuento"] == esperado_sin_cobro

        # 4) Resumen: el plan en curso trae su objeto de descuento
        r = cliente.get(f"/api/v1/alumnos/{alumno.id}/historial", headers=headers,
                        params={"seccion": "resumen"})
        assert r.status_code == 200, r.text
        actual = r.json()["datos"]["membresia"]["actual"]
        assert actual["suscripcion_id"] == con_pago["id"]
        assert actual["descuento"] == esperado_manual

        # El cobro manual ya NO guarda el porcentaje en el alumno (guardar_descuento
        # se acepta pero no tiene efecto: el descuento vive solo en el Pago).
        ficha = cliente.get(f"/api/v1/usuarios/{alumno.id}", headers=headers).json()
        assert ficha["descuento_convenio_pct"] is None
    finally:
        _borrar_tenant(db, tenant)


def test_cortesia_es_origen_cortesia_y_suma_cien_por_ciento(cliente, db):
    """Una cortesía real (Pago de $0) es origen `cortesia`, no `sin_cobro`."""
    tenant = _crear_tenant(db, "cortesia")
    try:
        admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin")
        alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Carla Cortesia")
        plan = _crear_plan(db, tenant, precio=60000)
        headers = _token(admin, tenant, "administrador")
        r = cliente.post("/api/v1/suscripciones/cargar-con-cobro", headers=headers,
                         json={
                             "usuario_id": alumno.id, "plan_id": plan.id,
                             "valor_cobrado_clp": 0, "medio_pago": "otro",
                             "nota": "cortesia", "idempotencia": f"idem-{_sufijo()}",
                         })
        assert r.status_code == 201, r.text
        cortesia = r.json()
        r = cliente.get(f"/api/v1/alumnos/{alumno.id}/historial", headers=headers,
                        params={"seccion": "pagos"})
        assert r.status_code == 200, r.text
        datos = r.json()["datos"]
        item = next(i for i in datos["items"] if i["tipo"] == "membresia")
        assert item["referencia_id"] == cortesia["id"]
        assert item["descuento"] == {
            "precio_lista_clp": 60000, "descuento_clp": 60000,
            "descuento_pct": 100.0, "cobrado_clp": 0,
            "origen": "cortesia", "sin_cobro": False,
        }
        assert datos["totales"]["descuentos_clp"] == 60000
    finally:
        _borrar_tenant(db, tenant)

