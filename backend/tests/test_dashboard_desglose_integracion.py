"""Fase 1b — INTEGRACIÓN: Dashboard == Kpis para la misma plata. NO se corre acá.

Guard `is_test_db_url` (falla cerrado). Cada test usa su PROPIO tenant (fixture
`escenario` de función) para que las filas de un test no contaminen a otro.

Cubre lo que pide la fase:
  (i)   una carga manual aparece IGUAL en el desglose del Dashboard y en el de Kpis;
  (ii)  una venta/movimiento de cuenta `es_prueba` NO aparece en ninguno;
  (iii) aislamiento entre tenants (otro box no suma);
  (iv)  el total del Dashboard == el total de Kpis (mismo helper) por período.

El Dashboard (useResumenAdmin) y Kpis leen los MISMOS endpoints `/kpis/desglose/*`;
el "total de Kpis" es el helper de `metricas_service` (lo que persiste el BI).

    ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest \\
        tests/test_dashboard_desglose_integracion.py -q
"""
import sys
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.security import create_access_token  # noqa: E402
from app.utils.santiago import fin_del_dia_chile, inicio_del_dia_chile  # noqa: E402
from app.services import metricas_service as metricas  # noqa: E402

ANIO, MES = 2026, 11
INICIO, FIN = date(ANIO, MES, 1), date(ANIO, MES, 30)
FECHA = date(ANIO, MES, 15)
RUTA_INGRESOS = "/api/v1/kpis/desglose/ingresos"
RUTA_BAZAR = "/api/v1/kpis/desglose/bazar"
RUTA_MRR = "/api/v1/kpis/desglose/mrr"


@pytest.fixture(scope="module")
def db():
    from app.core.config import is_test_db_url, settings
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad")
    sesion = SessionLocal()
    yield sesion
    sesion.close()


@pytest.fixture(scope="module")
def cliente():
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


def _ins_tenant(db, sufijo):
    return db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :pub, true, now()) RETURNING id"""),
        {"n": f"Box {sufijo}", "s": f"box-{sufijo}".lower(),
         "pub": str(uuid.uuid4())}).scalar()


def _ins_usuario(db, tenant_id, rol, correo, es_prueba=False):
    return db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, es_prueba, created_at)
        VALUES (:t, :r, :nom, :c, 'x', :rol, true, 'activo', :p, now())
        RETURNING id"""),
        {"t": tenant_id, "r": uuid.uuid4().hex[:10], "nom": f"U {correo}",
         "c": correo, "rol": rol, "p": es_prueba}).scalar()


def _ins_plan(db, tenant_id, nombre, precio=40000):
    return db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, 20, false, :p, 30, true, true) RETURNING id"""),
        {"t": tenant_id, "n": nombre, "p": precio}).scalar()


def _ins_suscripcion(db, tenant_id, usuario_id, plan_id):
    return db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion)
        VALUES (:t, :u, :p, 'activo', 20, 20, :ini, :fin) RETURNING id"""),
        {"t": tenant_id, "u": usuario_id, "p": plan_id,
         "ini": inicio_del_dia_chile(INICIO), "fin": fin_del_dia_chile(FIN)}).scalar()


def _ins_tx(db, tenant_id, tipo, categoria, monto, *, ref_tipo=None, ref_id=None,
            fecha=FECHA):
    db.execute(text("""
        INSERT INTO transacciones_financieras
            (tenant_id, tipo, categoria, monto, descripcion, referencia_tipo,
             referencia_id, fecha, created_at)
        VALUES (:t, :tipo, :cat, :m, 'x', :rt, :ri, :f, now())"""),
        {"t": tenant_id, "tipo": tipo, "cat": categoria, "m": monto,
         "rt": ref_tipo, "ri": ref_id, "f": fecha})


def _ins_producto(db, tenant_id, nombre):
    return db.execute(text("""
        INSERT INTO productos (tenant_id, nombre, precio)
        VALUES (:t, :n, 1000) RETURNING id"""),
        {"t": tenant_id, "n": nombre}).scalar()


def _ins_pedido(db, tenant_id, alumno_id, producto_id, total, estado="validado"):
    db.execute(text("""
        INSERT INTO pedidos (tenant_id, alumno_id, producto_id, cantidad, total,
                             estado, fecha_pedido)
        VALUES (:t, :a, :prod, 1, :tot, :e, :f)"""),
        {"t": tenant_id, "a": alumno_id, "prod": producto_id, "tot": total,
         "e": estado,
         "f": datetime(ANIO, MES, 15, 14, 0, tzinfo=timezone.utc)})


@pytest.fixture
def escenario(db):
    """Tenant FRESCO por test (function scope): evita que las filas de un test
    contaminen el total de otro (los dos leen el mismo mes)."""
    suf = f"{datetime.now():%H%M%S%f}{uuid.uuid4().hex[:4]}"
    ids = {}
    try:
        ids["tenant"] = _ins_tenant(db, f"C{suf}")
        ids["otro"] = _ins_tenant(db, f"D{suf}")
        ids["admin"] = _ins_usuario(db, ids["tenant"], "administrador", f"adm.{suf}@t.local")
        ids["real"] = _ins_usuario(db, ids["tenant"], "alumno", f"real.{suf}@t.local", False)
        ids["prueba"] = _ins_usuario(db, ids["tenant"], "alumno", f"pru.{suf}@t.local", True)
        ids["otro_alumno"] = _ins_usuario(db, ids["otro"], "alumno", f"otro.{suf}@t.local", False)
        ids["plan"] = _ins_plan(db, ids["tenant"], f"Plan {suf}", 40000)
        ids["susc_real"] = _ins_suscripcion(db, ids["tenant"], ids["real"], ids["plan"])
        ids["susc_prueba"] = _ins_suscripcion(db, ids["tenant"], ids["prueba"], ids["plan"])
        ids["producto"] = _ins_producto(db, ids["tenant"], f"Prod {suf}")
        ids["producto_otro"] = _ins_producto(db, ids["otro"], f"ProdO {suf}")
        db.commit()
    except Exception:
        db.rollback()
        raise
    ids["headers"] = {"Authorization": "Bearer " + create_access_token({
        "usuario_id": ids["admin"], "tenant_id": ids["tenant"],
        "rol": "administrador", "correo": f"adm.{suf}@t.local"})}
    yield ids
    db.rollback()
    for tabla in ("transacciones_financieras", "pedidos", "suscripciones",
                  "productos", "planes", "usuarios", "auditoria"):
        for clave in ("tenant", "otro"):
            try:
                db.execute(text(f"DELETE FROM {tabla} WHERE tenant_id = :t"),
                           {"t": ids[clave]})
            except Exception:
                db.rollback()
    for clave in ("tenant", "otro"):
        try:
            db.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": ids[clave]})
        except Exception:
            db.rollback()
    db.commit()


def test_ingreso_neto_mes_dashboard_igual_kpi_con_carga_manual(db, cliente, escenario):
    ids = escenario
    _ins_tx(db, ids["tenant"], "ingreso", "membresia", 50000,
            ref_tipo="suscripcion", ref_id=ids["susc_real"])
    _ins_tx(db, ids["tenant"], "ingreso", "manual", 12345)      # carga manual -> CUENTA
    _ins_tx(db, ids["tenant"], "egreso", "planilla", 10000)     # egreso
    _ins_tx(db, ids["tenant"], "ingreso", "membresia", 77777,
            ref_tipo="suscripcion", ref_id=ids["susc_prueba"])  # es_prueba -> FUERA
    _ins_tx(db, ids["otro"], "ingreso", "membresia", 99999)     # otro tenant -> FUERA
    db.commit()

    r = cliente.get(RUTA_INGRESOS, headers=ids["headers"],
                    params={"periodo": "mes", "year": ANIO, "month": MES})
    assert r.status_code == 200, r.text
    data = r.json()
    esperado = metricas.ingresos_netos(db, ids["tenant"], INICIO, FIN)
    assert data["total_cuadre"] == 52345                      # 50.000 + 12.345 - 10.000
    assert data["total_cuadre"] == round(esperado, 2)         # (iv) Dashboard == Kpi
    montos = [f["monto"] for f in data["filas"]]
    assert 12345 in montos        # (i) la carga manual aparece igual
    assert 77777 not in montos    # (ii) es_prueba fuera
    assert 99999 not in montos    # (iii) otro tenant fuera


def test_ingresos_dia_bruto_igual_kpi(db, cliente, escenario):
    ids = escenario
    _ins_tx(db, ids["tenant"], "ingreso", "membresia", 50000,
            ref_tipo="suscripcion", ref_id=ids["susc_real"], fecha=FECHA)
    _ins_tx(db, ids["tenant"], "ingreso", "matricula", 8000, fecha=FECHA)
    _ins_tx(db, ids["tenant"], "ingreso", "manual", 12345, fecha=FECHA)  # NO es bruto
    _ins_tx(db, ids["tenant"], "ingreso", "membresia", 77777,
            ref_tipo="suscripcion", ref_id=ids["susc_prueba"], fecha=FECHA)  # prueba
    db.commit()

    r = cliente.get(RUTA_INGRESOS, headers=ids["headers"],
                    params={"periodo": "dia", "fecha": FECHA.isoformat()})
    assert r.status_code == 200, r.text
    data = r.json()
    esperado = (metricas.ingresos_brutos(db, ids["tenant"], FECHA, FECHA)
                + metricas.ventas_bazar(db, ids["tenant"], FECHA, FECHA))
    assert data["total_cuadre"] == 58000                      # membresía + matrícula
    assert data["total_cuadre"] == round(esperado, 2)         # igual al KPI diario (bruto)
    montos = [f["monto"] for f in data["filas"]]
    assert 12345 not in montos and 77777 not in montos


def test_bazar_y_mrr_dashboard_igual_kpi(db, cliente, escenario):
    ids = escenario
    # El MRR es CONFIRMADO (2026-12-20): una suscripción sólo suma si cumple
    # `metricas_service.sql_mrr_confirmada` (pago, o una transacción real de
    # ingreso/membresía ligada a la suscripción o a su solicitud). La suscripción REAL del
    # escenario se crea SIN cobro, así que se le registra su ingreso de membresía en el mes
    # del test: es lo mínimo para que quede confirmada. Va acá (y no en el fixture
    # compartido) para no cambiar los totales de ingresos que verifican los otros tests.
    _ins_tx(db, ids["tenant"], "ingreso", "membresia", 40000,
            ref_tipo="suscripcion", ref_id=ids["susc_real"], fecha=FECHA)
    _ins_pedido(db, ids["tenant"], ids["real"], ids["producto"], 20000)          # SUMA
    _ins_pedido(db, ids["tenant"], ids["prueba"], ids["producto"], 30000)        # prueba FUERA
    _ins_pedido(db, ids["otro"], ids["otro_alumno"], ids["producto_otro"], 40000)  # otro FUERA
    db.commit()

    rb = cliente.get(RUTA_BAZAR, headers=ids["headers"],
                     params={"periodo": "mes", "year": ANIO, "month": MES})
    assert rb.status_code == 200, rb.text
    bazar = rb.json()
    assert bazar["total_cuadre"] == round(
        metricas.ventas_bazar(db, ids["tenant"], INICIO, FIN), 2)
    assert bazar["total_cuadre"] == 20000

    rm = cliente.get(RUTA_MRR, headers=ids["headers"],
                     params={"year": ANIO, "month": MES})
    assert rm.status_code == 200, rm.text
    mrr = rm.json()
    assert mrr["total_cuadre"] == round(metricas.mrr(db, ids["tenant"], FIN), 2)
    assert mrr["total_cuadre"] == 40000                       # sólo la suscripción REAL

