"""Fase 2b — INTEGRACIÓN: desgloses mensuales (dinero + permisos). NO se corre acá.

Guard `is_test_db_url` (falla cerrado). Tenant FRESCO por test (fixture de función).

Cubre:
  (a) total de "Ingresos por membresía" == suma de las filas del desglose;
  (b) una transacción de cuenta es_prueba NO aparece en total ni filas;
  (c) otro tenant no ve filas ajenas;
  (d) un rol NO admin recibe 403 en CADA /desglose/* nuevo;
  (e) nº de Activos y Conversión == cantidad de filas de su desglose.

    ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest \\
        tests/test_kpis_desglose_mensual_integracion.py -q
"""
import sys
import uuid
from datetime import date, datetime, timedelta, timezone, time  # noqa: F401
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.security import create_access_token  # noqa: E402
from app.core.estados import ESTADOS_CANCELADA  # noqa: E402
from app.utils.santiago import hoy_santiago  # noqa: E402
from app.services import metricas_service as metricas  # noqa: E402

TODAS_RUTAS = [
    "/api/v1/kpis/desglose/clases",
    "/api/v1/kpis/desglose/asistencias",
    "/api/v1/kpis/desglose/reservas",
    "/api/v1/kpis/desglose/cancelaciones",
    "/api/v1/kpis/desglose/ocupacion",
    "/api/v1/kpis/desglose/asistencia",
    "/api/v1/kpis/desglose/ingresos-membresia",
    "/api/v1/kpis/desglose/activos",
    "/api/v1/kpis/desglose/riesgo",
    "/api/v1/kpis/desglose/conversion",
]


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


def _ins_alumno(db, tenant_id, nombre, correo, *, rol="alumno", es_prueba=False):
    return db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, es_prueba, created_at)
        VALUES (:t, NULL, :nom, :c, 'x', :rol, true, 'activo', :p, now())
        RETURNING id"""),
        {"t": tenant_id, "nom": nombre, "c": correo, "rol": rol,
         "p": es_prueba}).scalar()


def _ins_plan(db, tenant_id, nombre="Plan", precio=20000):
    return db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, 20, false, :p, 30, true, true) RETURNING id"""),
        {"t": tenant_id, "n": nombre, "p": precio}).scalar()


def _ins_susc_vigente_hoy(db, tenant_id, usuario_id, plan_id):
    hoy = hoy_santiago()
    ini = datetime.combine(hoy - timedelta(days=10), datetime.min.time(), timezone.utc)
    fin = datetime.combine(hoy + timedelta(days=10), datetime.min.time(), timezone.utc)
    return db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion)
        VALUES (:t, :u, :p, 'activo', 20, 20, :ini, :fin) RETURNING id"""),
        {"t": tenant_id, "u": usuario_id, "p": plan_id,
         "ini": ini, "fin": fin}).scalar()


def _ins_tx(db, tenant_id, monto, *, ref_id=None, categoria="membresia",
            fecha=None):
    db.execute(text("""
        INSERT INTO transacciones_financieras
            (tenant_id, tipo, categoria, monto, descripcion, referencia_tipo,
             referencia_id, fecha, created_at)
        VALUES (:t, 'ingreso', :cat, :m, 'x', 'suscripcion', :ri, :f, now())"""),
        {"t": tenant_id, "cat": categoria, "m": monto, "ri": ref_id,
         "f": fecha or hoy_santiago()})


@pytest.fixture
def escenario(db):
    suf = f"{datetime.now():%H%M%S%f}{uuid.uuid4().hex[:4]}"
    ids = {"tenant": _ins_tenant(db, f"G{suf}"), "otro": _ins_tenant(db, f"H{suf}")}
    try:
        admin = _ins_alumno(db, ids["tenant"], "Admin", f"a.{suf}@t.local", rol="administrador")
        coach = _ins_alumno(db, ids["tenant"], "Coach", f"c.{suf}@t.local", rol="coach")
        real = _ins_alumno(db, ids["tenant"], "Real", f"r.{suf}@t.local")
        prueba = _ins_alumno(db, ids["tenant"], "Prueba", f"p.{suf}@t.local", es_prueba=True)
        ids["real_alumno"] = real
        ids["prueba_alumno"] = prueba
        otro = _ins_alumno(db, ids["otro"], "Otro", f"o.{suf}@t.local")
        plan = _ins_plan(db, ids["tenant"], "Mensual", 20000)
        plan_otro = _ins_plan(db, ids["otro"], "Mensual", 20000)
        susc_real = _ins_susc_vigente_hoy(db, ids["tenant"], real, plan)
        susc_prueba = _ins_susc_vigente_hoy(db, ids["tenant"], prueba, plan)
        susc_otro = _ins_susc_vigente_hoy(db, ids["otro"], otro, plan_otro)
        _ins_tx(db, ids["tenant"], 1000, ref_id=susc_real)       # real -> suma
        _ins_tx(db, ids["tenant"], 5000, ref_id=susc_prueba)     # es_prueba -> fuera
        _ins_tx(db, ids["otro"], 9000, ref_id=susc_otro)         # otro tenant -> fuera
        db.commit()
    except Exception:
        db.rollback()
        raise
    ids["admin"] = {"Authorization": "Bearer " + create_access_token({
        "usuario_id": admin, "tenant_id": ids["tenant"],
        "rol": "administrador", "correo": f"a.{suf}@t.local"})}
    ids["coach"] = {"Authorization": "Bearer " + create_access_token({
        "usuario_id": coach, "tenant_id": ids["tenant"],
        "rol": "coach", "correo": f"c.{suf}@t.local"})}
    yield ids
    db.rollback()
    for tabla in ("reservas", "clases", "horarios", "disciplinas",
                  "transacciones_financieras", "suscripciones", "planes",
                  "usuarios", "auditoria"):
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


def test_ingresos_membresia_cuadra_y_excluye_prueba_y_otro(db, cliente, escenario):
    hoy = hoy_santiago()
    r = cliente.get("/api/v1/kpis/desglose/ingresos-membresia",
                    headers=escenario["admin"],
                    params={"periodo": "mes", "year": hoy.year, "month": hoy.month})
    assert r.status_code == 200, r.text
    data = r.json()
    # (a) total == suma de las filas del desglose.
    assert data["total_cuadre"] == round(sum(f["monto"] for f in data["filas"]), 2)
    inicio = date(hoy.year, hoy.month, 1)
    helper = metricas.ingresos_categoria(db, escenario["tenant"], inicio, hoy, "membresia")
    assert data["total_cuadre"] == round(helper, 2)
    assert data["total_cuadre"] == 1000
    montos = [f["monto"] for f in data["filas"]]
    assert 5000 not in montos   # (b) es_prueba fuera
    assert 9000 not in montos   # (c) otro tenant fuera
    assert 1000 in montos


def test_no_admin_recibe_403_en_cada_desglose(cliente, escenario):
    for ruta in TODAS_RUTAS:
        r = cliente.get(ruta, headers=escenario["coach"])
        assert r.status_code == 403, f"{ruta} devolvió {r.status_code}"


def test_activos_y_conversion_numero_igual_filas(cliente, escenario):
    hoy = hoy_santiago()
    r = cliente.get("/api/v1/kpis/desglose/activos", headers=escenario["admin"])
    assert r.status_code == 200, r.text
    data = r.json()
    # (e) nº == filas; sólo el alumno real vigente hoy (es_prueba y otro tenant fuera).
    assert data["total_cuadre"] == len(data["filas"])
    assert data["total_cuadre"] == 1

    r2 = cliente.get("/api/v1/kpis/desglose/conversion", headers=escenario["admin"],
                     params={"periodo": "mes", "year": hoy.year, "month": hoy.month})
    assert r2.status_code == 200, r2.text
    d2 = r2.json()
    assert d2["total_cuadre"] == len(d2["filas"])


def test_cancelaciones_excluye_es_prueba(db, cliente, escenario):
    """Una reserva cancelada de una cuenta es_prueba NO cuenta ni aparece en el
    desglose de Cancelaciones (misma definición compartida que el cron)."""
    # Clase de un día PASADO dentro de su propio mes (siempre "realizada").
    # `clases` exige horario_base_id y disciplina_id NOT NULL → se crean antes.
    disciplina = db.execute(text("""
        INSERT INTO disciplinas (tenant_id, nombre, es_open_box, requiere_coach,
                                 activo)
        VALUES (:t, 'CF', false, true, true) RETURNING id"""),
        {"t": escenario["tenant"]}).scalar()
    horario = db.execute(text("""
        INSERT INTO horarios (tenant_id, disciplina_id, dia_semana, hora_inicio,
                              hora_fin, activo)
        VALUES (:t, :d, 0, :hi, :hf, true) RETURNING id"""),
        {"t": escenario["tenant"], "d": disciplina,
         "hi": time(20, 0), "hf": time(21, 0)}).scalar()
    clase_fecha = hoy_santiago() - timedelta(days=1)
    clase = db.execute(text("""
        INSERT INTO clases (tenant_id, horario_base_id, disciplina_id, fecha,
                            hora_inicio, hora_fin, cupo_maximo,
                            asistentes_confirmados, cancelada)
        VALUES (:t, :hb, :d, :f, :hi, :hf, 10, 0, false) RETURNING id"""),
        {"t": escenario["tenant"], "hb": horario, "d": disciplina,
         "f": clase_fecha, "hi": time(20, 0), "hf": time(21, 0)}).scalar()
    estado = list(ESTADOS_CANCELADA)[0]
    for alumno_id in (escenario["real_alumno"], escenario["prueba_alumno"]):
        db.execute(text("""
            INSERT INTO reservas (tenant_id, clase_id, alumno_id, estado, asistio,
                                  tokens_gastados, fecha_reserva)
            VALUES (:t, :c, :a, :e, false, 0, now())"""),
            {"t": escenario["tenant"], "c": clase, "a": alumno_id, "e": estado})
    db.commit()

    r = cliente.get("/api/v1/kpis/desglose/cancelaciones", headers=escenario["admin"],
                    params={"periodo": "mes", "year": clase_fecha.year,
                            "month": clase_fecha.month})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["unidad"] == "cancelaciones"
    assert data["total_cuadre"] == 1        # sólo la cancelación REAL
    nombres = [f["alumno"] for f in data["filas"]]
    assert "Real" in nombres and "Prueba" not in nombres


