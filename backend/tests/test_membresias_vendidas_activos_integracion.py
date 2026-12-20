"""Integración (solo TEST): membresías vendidas y alumnos activos, una sola fuente.

Crea un box temporal con:
  * una venta real (suscripción + transacción de membresía),
  * una venta en cola (transacción con referencia a la solicitud),
  * una carga sin cobro (suscripción comercial SIN transacción),
  * una cuenta es_prueba con transacción (excluida de todo),
  * un plan especial de migración vigente (precio 0, es_comercial=false: SÍ activo),
  * el "Pase de regreso" vigente (NO activo),
  * una suscripción vencida (NO activa).

Verifica que `membresias_vendidas`, `cargas_sin_cobro`, `ranking_planes_mes`
(`/admin/membresias-mes`), `/kpis/desglose/ingresos-membresia` y `/reportes/`
cuadran entre sí, y que `ids_alumnos_activos`, `listar_alumnos_activos`,
`/admin/alumnos-activos` y `/kpis/desglose/activos` dan el mismo total.

Correr (desde backend, PowerShell):
    Remove-Item Env:DIRECT_URL -ErrorAction SilentlyContinue
    $env:ENVIRONMENT="test"; $env:EMAIL_MODO="noop"
    py -3.12 -m pytest tests/test_membresias_vendidas_activos_integracion.py -q --noconftest
"""
import sys
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import app.models  # noqa: F401,E402
from app.core.config import is_test_db_url, settings  # noqa: E402
from app.core.security import create_access_token  # noqa: E402
from app.services import dashboard_admin as dashboard  # noqa: E402
from app.services import metricas_service as metricas  # noqa: E402
from app.services.beneficios_service import NOMBRE_PLAN_PASE  # noqa: E402
from app.utils.santiago import (  # noqa: E402
    fin_del_dia_chile,
    hoy_santiago,
    inicio_del_dia_chile,
)
from tests.limpieza_test import borrar_tenant as _borrar_tenant  # noqa: E402


@pytest.fixture(scope="module")
def db():
    from app.db.database import SessionLocal

    if not is_test_db_url(str(settings.DATABASE_URL)):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad")
    sesion = SessionLocal()
    yield sesion
    sesion.close()


@pytest.fixture(scope="module")
def cliente():
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


def _sufijo():
    return uuid.uuid4().hex[:10]


def _ins_tenant(db):
    suf = _sufijo()
    return db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :p, true, now()) RETURNING id"""),
        {"n": f"Box membre {suf}", "s": f"box-membre-{suf}",
         "p": str(uuid.uuid4())}).scalar()


def _ins_usuario(db, tenant_id, rol="alumno", *, es_prueba=False,
                 estado="activo", correo=None):
    suf = _sufijo()
    return db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, es_prueba, created_at)
        VALUES (:t, NULL, :nom, :c, 'x', :rol, true, :estado, :p, now())
        RETURNING id"""),
        {"t": tenant_id, "nom": f"{rol} {suf}",
         "c": correo or f"{rol}.{suf}@test.local", "rol": rol,
         "estado": estado, "p": bool(es_prueba)}).scalar()


def _ins_plan(db, tenant_id, nombre, precio, *, comercial=True):
    return db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, 20, false, :p, 30, true, :c) RETURNING id"""),
        {"t": tenant_id, "n": nombre, "p": precio, "c": bool(comercial)}).scalar()


def _ins_suscripcion(db, tenant_id, usuario_id, plan_id, *, inicio, fin,
                     estado="activo", precio_pagado=None):
    return db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion,
                                   precio_pagado_clp)
        VALUES (:t, :u, :p, CAST(:e AS estado_suscripcion), 20, 20, :ini, :fin,
                :pagado) RETURNING id"""),
        {"t": tenant_id, "u": usuario_id, "p": plan_id, "e": estado,
         "ini": inicio, "fin": fin, "pagado": precio_pagado}).scalar()


def _ins_tx_membresia(db, tenant_id, monto, *, ref_tipo, ref_id,
                      fecha=None):
    return db.execute(text("""
        INSERT INTO transacciones_financieras
            (tenant_id, tipo, categoria, monto, descripcion, referencia_tipo,
             referencia_id, fecha, created_at)
        VALUES (:t, 'ingreso', 'membresia', :m, 'test membresia', :rt, :ri,
                :f, now()) RETURNING id"""),
        {"t": tenant_id, "m": monto, "rt": ref_tipo, "ri": ref_id,
         "f": fecha or hoy_santiago()}).scalar()


def _limpiar(db, tenant_id):
    for tabla in ("transacciones_financieras", "pagos", "suscripciones",
                  "planes", "auditoria"):
        try:
            db.execute(text(f"DELETE FROM {tabla} WHERE tenant_id = :t"),
                       {"t": tenant_id})
        except Exception:
            db.rollback()
    db.commit()
    _borrar_tenant(db, tenant_id)


@pytest.fixture(scope="module")
def escenario(db):
    tenant = _ins_tenant(db)
    ids = {"tenant": tenant}
    try:
        hoy = hoy_santiago()
        ids["hoy"] = hoy
        ids["admin"] = _ins_usuario(db, tenant, "administrador")
        ids["nombre_plan"] = f"Plan Comercial {_sufijo()}"
        plan = _ins_plan(db, tenant, ids["nombre_plan"], 40000)
        plan_migracion = _ins_plan(
            db, tenant, f"Plan Migracion {_sufijo()}", 0, comercial=False)
        plan_pase = _ins_plan(db, tenant, NOMBRE_PLAN_PASE, 0, comercial=False)
        ids["plan"] = plan

        inicio = inicio_del_dia_chile(hoy)
        fin = fin_del_dia_chile(hoy + timedelta(days=30))
        ids["u_venta"] = _ins_usuario(db, tenant)
        sus_venta = _ins_suscripcion(db, tenant, ids["u_venta"], plan,
                                     inicio=inicio, fin=fin)
        _ins_tx_membresia(db, tenant, 40000,
                          ref_tipo="suscripcion", ref_id=sus_venta)

        ids["u_sin_cobro"] = _ins_usuario(db, tenant)
        _ins_suscripcion(db, tenant, ids["u_sin_cobro"], plan,
                         inicio=inicio, fin=fin)

        # Venta EN COLA: la transacción referencia la solicitud (sin suscripción).
        ids["u_cola"] = _ins_usuario(db, tenant)
        solicitud_id = db.execute(text("""
            INSERT INTO solicitudes_planes (tenant_id, alumno_id, plan_id, estado)
            VALUES (:t, :u, :p, 'approved') RETURNING id"""),
            {"t": tenant, "u": ids["u_cola"], "p": plan}).scalar()
        _ins_tx_membresia(db, tenant, 40000,
                          ref_tipo="solicitud_plan", ref_id=solicitud_id)

        ids["u_es_prueba"] = _ins_usuario(db, tenant, es_prueba=True)
        sus_prueba = _ins_suscripcion(db, tenant, ids["u_es_prueba"], plan,
                                      inicio=inicio, fin=fin)
        _ins_tx_membresia(db, tenant, 99999,
                          ref_tipo="suscripcion", ref_id=sus_prueba)

        # Plan especial de migración: precio 0, es_comercial=false -> SÍ activo.
        ids["u_migracion"] = _ins_usuario(db, tenant)
        _ins_suscripcion(db, tenant, ids["u_migracion"], plan_migracion,
                         inicio=inicio, fin=fin)

        # Pase de regreso vigente -> NO activo.
        ids["u_pase"] = _ins_usuario(db, tenant)
        _ins_suscripcion(db, tenant, ids["u_pase"], plan_pase,
                         inicio=inicio, fin=fin)

        # Suscripción vencida (fechas pasadas, estado vencido) -> NO activa.
        ids["u_vencido"] = _ins_usuario(db, tenant)
        _ins_suscripcion(
            db, tenant, ids["u_vencido"], plan,
            inicio=inicio_del_dia_chile(hoy - timedelta(days=40)),
            fin=fin_del_dia_chile(hoy - timedelta(days=10)),
            estado="vencido")

        db.commit()
    except Exception:
        db.rollback()
        _limpiar(db, tenant)
        raise
    ids["headers"] = {"Authorization": "Bearer " + create_access_token({
        "usuario_id": ids["admin"], "tenant_id": tenant,
        "rol": "administrador", "correo": "admin@test.local"})}
    yield ids
    db.rollback()
    _limpiar(db, tenant)


def test_membresias_vendidas_cargan_sin_cobro_y_ranking_cuadran(db, escenario):
    hoy = escenario["hoy"]
    tenant = escenario["tenant"]
    primero = date(hoy.year, hoy.month, 1)
    ultimo = date(
        hoy.year + (hoy.month == 12), (hoy.month % 12) + 1, 1
    ) - timedelta(days=1)

    ventas = metricas.membresias_vendidas(db, tenant, primero, ultimo)
    # 2 ventas reales: suscripción (40.000) + compra en cola por solicitud
    # (40.000). La cuenta es_prueba (99.999) queda fuera.
    assert ventas["n"] == 2
    assert ventas["monto"] == 80000.0
    assert sum(f["monto"] for f in ventas["filas"]) == 80000.0
    assert {f["plan"] for f in ventas["filas"]} == {escenario["nombre_plan"]}
    assert len(ventas["planes"]) == 1
    assert ventas["planes"][0]["n"] == 2
    assert ventas["planes"][0]["monto"] == 80000.0

    # Carga sin cobro: sólo la suscripción comercial sin transacción.
    assert metricas.cargas_sin_cobro(db, tenant, primero, ultimo) == 1

    ranking = dashboard.ranking_planes_mes(db, tenant, anio=hoy.year,
                                           mes=hoy.month)
    assert ranking["total_altas"] == ventas["n"]
    assert ranking["monto"] == ventas["monto"]
    assert ranking["cargas_sin_cobro"] == 1
    assert ranking["planes"][0]["plan_nombre"] == escenario["nombre_plan"]
    assert ranking["planes"][0]["altas"] == 2
    assert ranking["planes"][0]["total_clp"] == 80000


def test_alumnos_activos_una_sola_regla(db, escenario):
    tenant = escenario["tenant"]
    hoy = escenario["hoy"]
    esperados = {
        escenario["u_venta"], escenario["u_sin_cobro"],
        escenario["u_migracion"],
    }
    ids = dashboard.ids_alumnos_activos(db, tenant, hoy=hoy)
    listado = dashboard.listar_alumnos_activos(db, tenant, limite=50, hoy=hoy)

    assert ids == esperados
    assert listado["total"] == 3
    assert {a["id"] for a in listado["alumnos"]} == esperados
    # Fuera: Pase de regreso, cuenta es_prueba, suscripción vencida, y la
    # compra en cola (todavía sin suscripción).
    for excluido in ("u_pase", "u_es_prueba", "u_vencido", "u_cola"):
        assert escenario[excluido] not in ids, excluido


def test_endpoints_cuadran_con_las_funciones(db, cliente, escenario):
    tenant = escenario["tenant"]
    hoy = escenario["hoy"]
    headers = escenario["headers"]

    r = cliente.get("/api/v1/admin/membresias-mes", headers=headers,
                    params={"anio": hoy.year, "mes": hoy.month})
    assert r.status_code == 200, r.text
    m = r.json()
    assert m["total_altas"] == 2
    assert m["monto"] == 80000.0
    assert m["cargas_sin_cobro"] == 1
    assert m["planes"][0]["altas"] == 2
    assert m["planes"][0]["total_clp"] == 80000

    r = cliente.get("/api/v1/kpis/desglose/ingresos-membresia", headers=headers,
                    params={"periodo": "mes", "year": hoy.year, "month": hoy.month})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["total_cuadre"] == 80000.0
    assert d["total_filas"] == 2
    assert d["cargas_sin_cobro"] == 1
    assert round(sum(f["monto"] for f in d["filas"]), 2) == d["total_cuadre"]
    assert all(f["monto"] != 99999 for f in d["filas"])

    r = cliente.get("/api/v1/reportes/", headers=headers,
                    params={"tenant_id": tenant})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["totalSuscripcionesMes"] == 2
    assert len(rep["suscripcionesMes"]) == 2
    assert sum(p["altas"] for p in rep["planesMasVendidos"]) == 2
    assert rep["cargasSinCobro"] == 1
    assert rep["alumnosActivos"] == 3

    r = cliente.get("/api/v1/admin/alumnos-activos", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["total"] == 3

    r = cliente.get("/api/v1/kpis/desglose/activos", headers=headers)
    assert r.status_code == 200, r.text
    activos = r.json()
    assert activos["total_cuadre"] == 3
    assert activos["total_filas"] == 3
    assert {f["nombre"] for f in activos["filas"]} == {
        a["nombre"] for a in dashboard.listar_alumnos_activos(
            db, tenant, limite=50, hoy=hoy)["alumnos"]}
