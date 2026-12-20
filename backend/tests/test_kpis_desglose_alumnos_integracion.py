"""Fase 2a — INTEGRACIÓN: desglose de ALUMNOS NUEVOS. NO se corre acá.

Guard `is_test_db_url` (falla cerrado). Cada test usa su PROPIO tenant (fixture
`escenario` de función) para no contaminarse.

Cubre lo que pide la fase:
  (i)   el total de la tarjeta == número de filas del desglose (general y por origen);
  (ii)  'migracion' se LISTA en el desglose general pero NO cuenta en las tarjetas
        por origen (suma por origen = total − migración);
  (iii) las cuentas `es_prueba` quedan fuera de total y filas;
  (iv)  aislamiento entre tenants (otro box no aparece);
  (v)   un usuario NO administrador recibe 403;
  (vi)  las filas NO traen correo, teléfono ni RUT.

    ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest \\
        tests/test_kpis_desglose_alumnos_integracion.py -q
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
from app.services import alumnos_nuevos as alumnos_svc  # noqa: E402

ANIO, MES = 2026, 11
RUTA = "/api/v1/kpis/desglose/alumnos"
PROHIBIDOS = {"correo", "telefono", "teléfono", "rut", "password_hash"}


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


def _token(usuario_id, tenant_id, rol, correo):
    return {"Authorization": "Bearer " + create_access_token({
        "usuario_id": usuario_id, "tenant_id": tenant_id,
        "rol": rol, "correo": correo})}


def _ins_alumno(db, tenant_id, nombre, correo, *, dia, origen=None,
                canal=None, campana=None, es_prueba=False, rol="alumno"):
    creado = datetime(ANIO, MES, dia, 15, 0, tzinfo=timezone.utc)
    return db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, es_prueba, origen_adquisicion,
                              canal_entrada, campana, created_at)
        VALUES (:t, NULL, :nom, :c, 'x', :rol, true, 'activo', :p, :origen,
                :canal, :camp, :cre)
        RETURNING id"""),
        {"t": tenant_id, "nom": nombre, "c": correo, "rol": rol, "p": es_prueba,
         "origen": origen, "canal": canal, "camp": campana,
         "cre": creado}).scalar()


@pytest.fixture
def escenario(db):
    suf = f"{datetime.now():%H%M%S%f}{uuid.uuid4().hex[:4]}"
    ids = {}
    try:
        ids["tenant"] = _ins_tenant(db, f"E{suf}")
        ids["otro"] = _ins_tenant(db, f"F{suf}")
        admin = _ins_alumno(db, ids["tenant"], "Admin Box", f"admin.{suf}@t.local",
                            dia=1, rol="administrador")
        coach = _ins_alumno(db, ids["tenant"], "Coach Box", f"coach.{suf}@t.local",
                            dia=1, rol="coach")
        # Tenant propio: A ref (Prueba), B insta (membresía pagada), C migracion,
        # D directo (sin pago ni Prueba -> migrados), E es_prueba.
        # Decisión 4: Nuevo = pagó membresía/matrícula o se inscribió en Prueba;
        # Migrado = el resto de creados.
        ana = _ins_alumno(db, ids["tenant"], "Ana Referida", f"ana.{suf}@t.local",
                          dia=5, origen="referido", canal="instagram", campana="promo-x")
        bruno = _ins_alumno(db, ids["tenant"], "Bruno Insta", f"bruno.{suf}@t.local",
                            dia=6, origen="instagram", canal="instagram")
        _ins_alumno(db, ids["tenant"], "Carla Migrada", f"carla.{suf}@t.local",
                    dia=7, origen="migracion", canal="directo")
        _ins_alumno(db, ids["tenant"], "Diego Directo", f"diego.{suf}@t.local",
                    dia=8, origen="directo", canal="directo")
        _ins_alumno(db, ids["tenant"], "Eva Prueba", f"eva.{suf}@t.local",
                    dia=9, origen="referido", es_prueba=True)
        # Otro tenant: no debe aparecer.
        _ins_alumno(db, ids["otro"], "Fabian Otro", f"fabian.{suf}@t.local",
                    dia=10, origen="referido")
        # Ana: suscripción al plan Prueba (Nueva por la regla).
        plan_prueba = _ins_plan(db, ids["tenant"], "Prueba", 0)
        _ins_suscripcion(db, ids["tenant"], ana, plan_prueba,
                         datetime(ANIO, MES, 5, 12, tzinfo=timezone.utc),
                         datetime(ANIO, MES, 12, 12, tzinfo=timezone.utc))
        # Bruno: plan pagado + transacción de membresía (Nuevo por pago).
        plan_pago = _ins_plan(db, ids["tenant"], "Plan Mensual", 30000)
        sus_bruno = _ins_suscripcion(db, ids["tenant"], bruno, plan_pago,
                                     datetime(ANIO, MES, 6, 12, tzinfo=timezone.utc),
                                     datetime(2027, 1, 6, 12, tzinfo=timezone.utc))
        _ins_transaccion(db, ids["tenant"], sus_bruno, 30000, date(ANIO, MES, 6))
        db.commit()
    except Exception:
        db.rollback()
        raise
    ids["admin"] = _token(admin, ids["tenant"], "administrador", f"admin.{suf}@t.local")
    ids["coach"] = _token(coach, ids["tenant"], "coach", f"coach.{suf}@t.local")
    yield ids
    db.rollback()
    for clave in ("tenant", "otro"):
        try:
            db.execute(text("DELETE FROM transacciones_financieras WHERE tenant_id = :t"), {"t": ids[clave]})
            db.execute(text("DELETE FROM suscripciones WHERE tenant_id = :t"), {"t": ids[clave]})
            db.execute(text("DELETE FROM planes WHERE tenant_id = :t"), {"t": ids[clave]})
            db.execute(text("DELETE FROM usuarios WHERE tenant_id = :t"), {"t": ids[clave]})
            db.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": ids[clave]})
        except Exception:
            db.rollback()
    db.commit()


def _ins_plan(db, tenant_id, nombre, precio):
    return db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, 10, false, :p, 30, true, true) RETURNING id
    """), {"t": tenant_id, "n": nombre, "p": precio}).scalar()


def _ins_suscripcion(db, tenant_id, usuario_id, plan_id, inicio, fin):
    return db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion)
        VALUES (:t, :u, :p, CAST('activo' AS estado_suscripcion), 10, 10,
                :ini, :fin) RETURNING id
    """), {"t": tenant_id, "u": usuario_id, "p": plan_id,
           "ini": inicio, "fin": fin}).scalar()


def _ins_transaccion(db, tenant_id, suscripcion_id, monto, fecha):
    db.execute(text("""
        INSERT INTO transacciones_financieras (tenant_id, tipo, categoria,
                                               monto, descripcion,
                                               referencia_tipo, referencia_id, fecha)
        VALUES (:t, 'ingreso', 'membresia', :m, 'Suscripcion prueba',
                'suscripcion', :s, :f)
    """), {"t": tenant_id, "m": monto, "s": suscripcion_id, "f": fecha})


def _rango_mes():
    desde = date(ANIO, MES, 1)
    hasta = date(ANIO, MES + 1, 1)
    return desde, hasta


def test_total_igual_filas_y_excluye_prueba_otro_tenant(db, cliente, escenario):
    ids = escenario
    r = cliente.get(RUTA, headers=ids["admin"],
                    params={"periodo": "mes", "year": ANIO, "month": MES})
    assert r.status_code == 200, r.text
    data = r.json()
    # Nuevos = no migrados con pago/Prueba: Ana (Prueba) y Bruno (pago).
    # Carla es migrada de BoxMagic (origen_adquisicion='migracion'); Diego es
    # no migrado sin pago/Prueba y no suma en ninguna de las dos categorías.
    assert data["total_cuadre"] == 2
    assert data["total_filas"] == 2
    assert data["migrados"] == 1
    assert data["total_creados"] == 4
    assert data["total_cuadre"] == len(data["filas"])
    nombres = {f["nombre"] for f in data["filas"]}
    assert nombres == {"Ana Referida", "Bruno Insta"}
    # (iii)/(iv) es_prueba y otro tenant FUERA.
    assert "Eva Prueba" not in nombres and "Fabian Otro" not in nombres
    # (v) un NO administrador recibe 403.
    rc = cliente.get(RUTA, headers=ids["coach"],
                     params={"periodo": "mes", "year": ANIO, "month": MES})
    assert rc.status_code == 403
    # (vi) sin datos personales (id interno para el cruce con convertidos).
    for fila in data["filas"]:
        assert set(fila.keys()) <= {"id", "nombre", "fecha", "origen", "canal", "campana"}
        assert not (PROHIBIDOS & set(fila.keys()))


def test_por_origen_cuadra_y_excluye_migracion(db, cliente, escenario):
    ids = escenario
    r = cliente.get(RUTA, headers=ids["admin"],
                    params={"periodo": "mes", "year": ANIO, "month": MES,
                            "origen": "referido"})
    assert r.status_code == 200, r.text
    data = r.json()
    # Sólo Ana (Eva es es_prueba -> fuera) es nueva con origen referido.
    assert data["total_cuadre"] == 1
    assert data["total_cuadre"] == len(data["filas"])
    assert data["filas"][0]["origen"] == "referido"

    desde, hasta = _rango_mes()
    por_origen = alumnos_svc.contar_por_origen(db, ids["tenant"], desde, hasta)
    assert por_origen == {"referido": 1, "instagram": 1, "facebook": 0, "directo": 0}
    total = alumnos_svc.contar_alumnos_nuevos(db, ids["tenant"], desde, hasta)
    assert total == 2
    assert alumnos_svc.contar_alumnos_migrados(
        db, ids["tenant"], desde, hasta) == 1
    # Todas las tarjetas por origen suman los NUEVOS (los migrados quedan fuera).
    assert sum(por_origen.values()) == total

