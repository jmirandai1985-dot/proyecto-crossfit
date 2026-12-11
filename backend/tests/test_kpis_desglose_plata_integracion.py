"""Desgloses de PLATA (Fase 1) — INTEGRACIÓN contra la rama TEST.

⚠️  NO se corren acá; los corre Jebbus en la rama de Neon de test. Guard
`is_test_db_url` (falla cerrado si DATABASE_URL no es TEST). Cubren:
  (i) el total del desglose == KPI (`ingresos_netos`/`ventas_bazar`/`mrr`) para un
      set con cuentas REALES y `es_prueba`;
  (ii) aislamiento entre tenants (otro box no aparece ni suma);
  (iii) una venta/movimiento de cuenta `es_prueba` NO aparece ni suma.

    ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest \\
        tests/test_kpis_desglose_plata_integracion.py -q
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

ANIO, MES = 2026, 11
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


def _ins_suscripcion(db, tenant_id, usuario_id, plan_id,
                     inicio=date(ANIO, MES, 1), fin=date(ANIO, MES, 30)):
    return db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion)
        VALUES (:t, :u, :p, 'activo', 20, 20, :ini, :fin) RETURNING id"""),
        {"t": tenant_id, "u": usuario_id, "p": plan_id,
         "ini": inicio_del_dia_chile(inicio),
         "fin": fin_del_dia_chile(fin)}).scalar()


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


@pytest.fixture(scope="module")
def escenario(db):
    suf = f"{datetime.now():%H%M%S%f}"
    ids = {}
    try:
        ids["tenant"] = _ins_tenant(db, f"A{suf}")
        ids["otro"] = _ins_tenant(db, f"B{suf}")
        ids["admin"] = _ins_usuario(db, ids["tenant"], "administrador", f"adm.{suf}@t.local")
        ids["real"] = _ins_usuario(db, ids["tenant"], "alumno", f"real.{suf}@t.local", False)
        ids["prueba"] = _ins_usuario(db, ids["tenant"], "alumno", f"pru.{suf}@t.local", True)
        ids["otro_alumno"] = _ins_usuario(db, ids["otro"], "alumno", f"otro.{suf}@t.local", False)
        ids["plan"] = _ins_plan(db, ids["tenant"], f"Plan {suf}", 40000)
        ids["producto"] = _ins_producto(db, ids["tenant"], f"Prod {suf}")
        ids["producto_otro"] = _ins_producto(db, ids["otro"], f"ProdO {suf}")
        ids["susc_real"] = _ins_suscripcion(db, ids["tenant"], ids["real"], ids["plan"])
        ids["susc_prueba"] = _ins_suscripcion(db, ids["tenant"], ids["prueba"], ids["plan"])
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


def test_ingresos_mes_cuadra_con_kpi_y_excluye_prueba_y_otro_tenant(db, cliente, escenario):
    ids = escenario
    # Cuenta REAL: ingreso 50.000 (membresía) + egreso manual 10.000.
    _ins_tx(db, ids["tenant"], "ingreso", "membresia", 50000,
            ref_tipo="suscripcion", ref_id=ids["susc_real"])
    _ins_tx(db, ids["tenant"], "egreso", "planilla", 10000)
    # Cuenta es_prueba: 77.777 -> debe quedar FUERA de detalle y total.
    _ins_tx(db, ids["tenant"], "ingreso", "membresia", 77777,
            ref_tipo="suscripcion", ref_id=ids["susc_prueba"])
    # Otro tenant: no debe sumar.
    _ins_tx(db, ids["otro"], "ingreso", "membresia", 99999)
    db.commit()

    r = cliente.get(RUTA_INGRESOS, headers=ids["headers"],
                    params={"periodo": "mes", "year": ANIO, "month": MES})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["total_cuadre"] == 40000            # 50.000 - 10.000
    assert data["subtotales"]["ingresos"] == 50000
    assert data["subtotales"]["egresos"] == 10000
    assert data["subtotales"]["ingresos_netos_helper"] == 40000
    assert data["total_filas"] == 2
    montos = [f["monto"] for f in data["filas"]]
    assert 77777 not in montos and 99999 not in montos
    ingreso = sum(f["monto"] for f in data["filas"] if f["tipo"] == "ingreso")
    egreso = sum(f["monto"] for f in data["filas"] if f["tipo"] == "egreso")
    assert ingreso - egreso == data["total_cuadre"]  # suma de filas == total


def test_bazar_cuadra_y_excluye_prueba_y_otro_tenant(db, cliente, escenario):
    ids = escenario
    _ins_pedido(db, ids["tenant"], ids["real"], ids["producto"], 20000)       # real -> SUMA
    _ins_pedido(db, ids["tenant"], ids["prueba"], ids["producto"], 30000)     # es_prueba -> FUERA
    _ins_pedido(db, ids["otro"], ids["otro_alumno"], ids["producto_otro"], 40000)  # otro tenant -> FUERA
    db.commit()

    r = cliente.get(RUTA_BAZAR, headers=ids["headers"],
                    params={"periodo": "mes", "year": ANIO, "month": MES})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["total_cuadre"] == 20000
    assert data["ventas_bazar_helper"] == 20000
    assert data["total_filas"] == 1
    assert [f["monto"] for f in data["filas"]] == [20000]


def test_mrr_cuadra_y_excluye_prueba(db, cliente, escenario):
    ids = escenario
    r = cliente.get(RUTA_MRR, headers=ids["headers"],
                    params={"year": ANIO, "month": MES})
    assert r.status_code == 200, r.text
    data = r.json()
    # Sólo la suscripción REAL (40.000); la de cuenta es_prueba queda FUERA.
    assert data["total_cuadre"] == 40000
    assert data["mrr_helper"] == 40000
    assert data["total_filas"] == 1

