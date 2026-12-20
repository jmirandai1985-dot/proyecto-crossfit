"""MRR: la tarjeta y su desglose cuadran y NO suman planes de prueba (INTEGRACIÓN).

NO se corre en esta rama: lo ejecuta Jebbus en una ventana aparte.

Fija la decisión del Bloque C:
  * `metricas_service.mrr` excluye los planes de prueba por NOMBRE
    (`sql_plan_no_prueba`), no sólo por `planes.es_comercial` (el plan "Prueba"
    del autoservicio sigue con `es_comercial = true` a propósito);
  * `GET /kpis/desglose/mrr` usa el MISMO predicado: la suma de sus filas es la
    cifra de la tarjeta (`mrr_helper`) y la de Reportes/Dashboard;
  * un plan de prueba con precio simbólico NO suma, y la membresía de una cuenta
    `es_prueba` tampoco.

El escenario NO inserta clases: no hace falta `horario_base_id` (si un caso futuro
necesitara una, se crea el `horarios` antes, como en
`test_reportes_paridad_integracion.py`).

Cada test crea un tenant FRESCO y lo borra en orden de claves foráneas.

    cd backend
    $env:ENVIRONMENT="test"; $env:EMAIL_MODO="noop"
    pytest tests/test_mrr_paridad_integracion.py -q
"""
import sys
import uuid
from datetime import datetime, time, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import kpis, reportes  # noqa: E402
from app.services import metricas_service as metricas  # noqa: E402
from app.utils.santiago import SANTIAGO, hoy_santiago  # noqa: E402

PLAN_REAL = "Plan Mensual"
PLAN_SIMBOLICO = "Prueba Premium"
PRECIO_REAL = 30000
PRECIO_SIMBOLICO = 1500


@pytest.fixture(scope="module")
def db():
    from app.core.config import is_test_db_url, settings
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad")
    sesion = SessionLocal()
    yield sesion
    sesion.close()


def _ins_tenant(db, sufijo):
    return db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :pub, true, now()) RETURNING id"""),
        {"n": f"Box MRR {sufijo}", "s": f"mrr-{sufijo}".lower(),
         "pub": str(uuid.uuid4())}).scalar()


def _ins_usuario(db, tenant_id, sufijo, *, es_prueba=False):
    return db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, es_prueba, created_at)
        VALUES (:t, NULL, :nom, :c, 'x', 'alumno', true, 'activo', :p, now())
        RETURNING id"""),
        {"t": tenant_id, "nom": f"Alumno {sufijo}",
         "c": f"alumno.{sufijo}@t.local", "p": es_prueba}).scalar()


def _ins_plan(db, tenant_id, nombre, precio, *, comercial=True):
    return db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, 20, false, :p, 30, true, :c) RETURNING id"""),
        {"t": tenant_id, "n": nombre, "p": precio, "c": comercial}).scalar()


def _ins_suscripcion(db, tenant_id, usuario_id, plan_id, inicio, fin):
    return db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion)
        VALUES (:t, :u, :p, 'activo', 20, 20, :ini, :fin) RETURNING id"""),
        {"t": tenant_id, "u": usuario_id, "p": plan_id,
         "ini": inicio, "fin": fin}).scalar()


def _inicio_dia_chile(fecha):
    return datetime.combine(fecha, time(0, 0), tzinfo=SANTIAGO)


def _fin_dia_chile(fecha):
    return datetime.combine(fecha, time(23, 59, 59), tzinfo=SANTIAGO)


def _ins_transaccion_membresia(db, tenant_id, suscripcion_id, monto):
    db.execute(text("""
        INSERT INTO transacciones_financieras (tenant_id, tipo, categoria,
                                               monto, descripcion,
                                               referencia_tipo, referencia_id, fecha)
        VALUES (:t, 'ingreso', 'membresia', :m, 'Suscripcion MRR',
                'suscripcion', :s, :f)
    """), {"t": tenant_id, "m": monto, "s": suscripcion_id, "f": hoy_santiago()})


def _borrar_tenant(db, tenant_id):
    pasos = [
        "DELETE FROM transacciones_financieras WHERE tenant_id = :t",
        "DELETE FROM suscripciones WHERE tenant_id = :t",
        "DELETE FROM planes WHERE tenant_id = :t",
        "DELETE FROM usuarios WHERE tenant_id = :t",
        "DELETE FROM tenants WHERE id = :t",
    ]
    for sql in pasos:
        try:
            db.execute(text(sql), {"t": tenant_id})
        except Exception:
            db.rollback()
    db.commit()


def _escenario(db):
    """3 suscripciones vigentes: real, de prueba con precio y de cuenta es_prueba."""
    suf = uuid.uuid4().hex[:8]
    tenant = _ins_tenant(db, suf)
    plan_real = _ins_plan(db, tenant, PLAN_REAL, PRECIO_REAL)
    # `es_comercial=True` a propósito: así está el plan "Prueba" del autoservicio.
    plan_simbolico = _ins_plan(db, tenant, PLAN_SIMBOLICO, PRECIO_SIMBOLICO,
                               comercial=True)

    hoy = hoy_santiago()
    real = _ins_usuario(db, tenant, f"real.{suf}")
    prueba = _ins_usuario(db, tenant, f"simb.{suf}")
    cuenta_prueba = _ins_usuario(db, tenant, f"demo.{suf}", es_prueba=True)

    for alumno, plan in ((real, plan_real), (prueba, plan_simbolico),
                         (cuenta_prueba, plan_real)):
        sus_id = _ins_suscripcion(db, tenant, alumno, plan,
                                  _inicio_dia_chile(hoy),
                                  _fin_dia_chile(hoy + timedelta(days=30)))
        # Decisión 3: solo las suscripciones con pago/transacción cuentan como
        # MRR confirmado. La del alumno real tiene su transacción de membresía.
        if alumno == real:
            _ins_transaccion_membresia(db, tenant, sus_id, PRECIO_REAL)
    db.commit()
    return {"tenant": tenant, "suf": suf, "hoy": hoy}


@pytest.fixture
def box(db):
    creados = []

    def crear():
        datos = _escenario(db)
        creados.append(datos["tenant"])
        return datos

    yield crear
    db.rollback()
    for tenant in creados:
        _borrar_tenant(db, tenant)


def test_el_mrr_no_suma_el_plan_de_prueba_ni_la_cuenta_es_prueba(db, box):
    datos = box()
    tenant, hoy = datos["tenant"], datos["hoy"]

    mrr = metricas.mrr(db, tenant, hoy)

    assert mrr == pytest.approx(float(PRECIO_REAL)), (
        "sólo la membresía real de precio de lista suma al MRR")
    assert mrr != pytest.approx(float(PRECIO_REAL + PRECIO_SIMBOLICO)), (
        "el plan de prueba con precio simbólico NO es ingreso recurrente")
    assert mrr != pytest.approx(float(PRECIO_REAL * 2)), (
        "la membresía de una cuenta `es_prueba` no suma")


def test_el_desglose_del_mrr_cuadra_con_la_tarjeta(db, box):
    import calendar

    datos = box()
    tenant, hoy = datos["tenant"], datos["hoy"]
    fin_mes = hoy.replace(day=calendar.monthrange(hoy.year, hoy.month)[1])

    desglose = kpis.desglose_mrr(
        year=hoy.year, month=hoy.month,
        current_user={"tenant_id": tenant}, db=db)

    # La tarjeta (`metricas.mrr` al cierre) y el total del desglose son el MISMO número.
    mrr_cierre = metricas.mrr(db, tenant, fin_mes)
    assert desglose["total_cuadre"] == pytest.approx(mrr_cierre)
    assert desglose["mrr_helper"] == pytest.approx(mrr_cierre)
    assert desglose["total_cuadre"] == pytest.approx(float(PRECIO_REAL))

    planes = [fila["plan"] for fila in desglose["filas"]]
    assert planes == [PLAN_REAL], (
        f"el desglose no puede listar el plan de prueba (planes: {planes})")
    assert PLAN_SIMBOLICO not in planes
    assert [fila["alumno"] for fila in desglose["filas"]] == [f"Alumno real.{datos['suf']}"]


def test_reportes_expone_el_mismo_mrr(db, box):
    datos = box()
    tenant, hoy = datos["tenant"], datos["hoy"]

    reporte = reportes.obtener_reportes_analytics(
        tenant_id=tenant, db=db, current_user={"tenant_id": tenant})

    assert reporte["mrr"] == pytest.approx(metricas.mrr(db, tenant, hoy))
    assert reporte["mrr"] == pytest.approx(float(PRECIO_REAL))


def test_regresion_sin_el_predicado_el_mrr_suma_de_mas(db, box):
    """La cifra VIEJA (sólo `es_comercial`) incluye el plan simbólico: 31.500."""
    datos = box()
    tenant, hoy = datos["tenant"], datos["hoy"]

    viejo = float(db.execute(text("""
        SELECT COALESCE(SUM(p.precio_clp), 0)
        FROM suscripciones s
        JOIN planes p ON p.id = s.plan_id
        JOIN usuarios u ON u.id = s.usuario_id AND u.tenant_id = s.tenant_id
        WHERE s.tenant_id = :tid AND u.rol = 'alumno' AND NOT u.es_prueba
          AND p.es_comercial = true
          AND (s.fecha_expiracion AT TIME ZONE 'America/Santiago')::date >= :hoy
          AND (s.fecha_inicio AT TIME ZONE 'America/Santiago')::date <= :hoy
    """), {"tid": tenant, "hoy": hoy}).scalar() or 0)

    assert viejo == pytest.approx(float(PRECIO_REAL + PRECIO_SIMBOLICO))
    assert metricas.mrr(db, tenant, hoy) != pytest.approx(viejo)

