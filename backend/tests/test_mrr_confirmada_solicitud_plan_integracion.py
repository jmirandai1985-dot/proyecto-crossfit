"""MRR CONFIRMADO: la transacción de solicitud_plan aprobada confirma la suscripción.

Integración contra TEST (guard `is_test_db_url`). Casos:
  1. suscripción con transacción referencia_tipo='suscripcion' -> CONFIRMADA.
  2. suscripción con transacción referencia_tipo='solicitud_plan' (solicitud
     aprobada del mismo alumno y plan, fecha cerca del inicio) -> CONFIRMADA.
  3. carga sin pago ni transacción -> ESTIMADA a precio de lista.

También verifica `/admin/mrr` (`dashboard_admin.mrr_por_plan`) y
`/kpis/desglose/mrr` con el mismo flag complementario.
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

from app.api.v1 import kpis  # noqa: E402
from app.services import dashboard_admin as dashboard_svc  # noqa: E402
from app.services import metricas_service as metricas  # noqa: E402
from app.utils.santiago import SANTIAGO, hoy_santiago  # noqa: E402

PRECIO_SUSCRIPCION = 30000
PRECIO_SOLICITUD = 44000
PRECIO_SIN_COBRO = 50000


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
        VALUES (:n, :s, :pub, true, now()) RETURNING id
    """), {"n": f"Box MRR sol {sufijo}", "s": f"mrr-sol-{sufijo}".lower(),
           "pub": str(uuid.uuid4())}).scalar()


def _ins_usuario(db, tenant_id, sufijo):
    return db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, es_prueba, created_at)
        VALUES (:t, NULL, :nom, :c, 'x', 'alumno', true, 'activo', false, now())
        RETURNING id
    """), {"t": tenant_id, "nom": f"Alumno {sufijo}",
           "c": f"alumno.{sufijo}@t.local"}).scalar()


def _ins_plan(db, tenant_id, nombre, precio):
    return db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, 20, false, :p, 30, true, true) RETURNING id
    """), {"t": tenant_id, "n": nombre, "p": precio}).scalar()


def _ins_suscripcion(db, tenant_id, usuario_id, plan_id, inicio, fin,
                     precio_pagado=None):
    return db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion,
                                   precio_pagado_clp)
        VALUES (:t, :u, :p, 'activo', 20, 20, :ini, :fin, :pagado) RETURNING id
    """), {"t": tenant_id, "u": usuario_id, "p": plan_id,
           "ini": inicio, "fin": fin, "pagado": precio_pagado}).scalar()


def _ins_solicitud(db, tenant_id, alumno_id, plan_id, estado="approved"):
    return db.execute(text("""
        INSERT INTO solicitudes_planes (tenant_id, alumno_id, plan_id, estado)
        VALUES (:t, :u, :p, :e) RETURNING id
    """), {"t": tenant_id, "u": alumno_id, "p": plan_id, "e": estado}).scalar()


def _ins_transaccion(db, tenant_id, referencia_tipo, referencia_id, monto, fecha):
    db.execute(text("""
        INSERT INTO transacciones_financieras (tenant_id, tipo, categoria,
                                               monto, descripcion,
                                               referencia_tipo, referencia_id, fecha)
        VALUES (:t, 'ingreso', 'membresia', :m, 'Suscripcion MRR',
                :rt, :ri, :f)
    """), {"t": tenant_id, "m": monto, "rt": referencia_tipo,
           "ri": referencia_id, "f": fecha})


def _borrar_tenant(db, tenant_id):
    pasos = (
        "DELETE FROM transacciones_financieras WHERE tenant_id = :t",
        "DELETE FROM solicitudes_planes WHERE tenant_id = :t",
        "DELETE FROM suscripciones WHERE tenant_id = :t",
        "DELETE FROM planes WHERE tenant_id = :t",
        "DELETE FROM usuarios WHERE tenant_id = :t",
        "DELETE FROM tenants WHERE id = :t",
    )
    for sql in pasos:
        try:
            db.execute(text(sql), {"t": tenant_id})
        except Exception:
            db.rollback()
    db.commit()


def _escenario(db):
    suf = uuid.uuid4().hex[:8]
    tenant = _ins_tenant(db, suf)
    plan_suscripcion = _ins_plan(db, tenant, "Plan Suscripcion", PRECIO_SUSCRIPCION)
    plan_solicitud = _ins_plan(db, tenant, "Plan Solicitud", PRECIO_SOLICITUD)
    plan_sin_cobro = _ins_plan(db, tenant, "Plan Sin Cobro", PRECIO_SIN_COBRO)

    u_suscripcion = _ins_usuario(db, tenant, f"sus.{suf}")
    u_solicitud = _ins_usuario(db, tenant, f"sol.{suf}")
    u_sin_cobro = _ins_usuario(db, tenant, f"free.{suf}")

    hoy = hoy_santiago()
    inicio = datetime.combine(hoy, time(0, 0), tzinfo=SANTIAGO)
    fin = datetime.combine(hoy + timedelta(days=30), time(23, 59, 59),
                           tzinfo=SANTIAGO)

    # Caso 1: transacción referenciando la suscripción.
    sus_1 = _ins_suscripcion(db, tenant, u_suscripcion, plan_suscripcion,
                             inicio, fin, PRECIO_SUSCRIPCION)
    _ins_transaccion(db, tenant, "suscripcion", sus_1,
                     PRECIO_SUSCRIPCION, hoy)

    # Caso 2: transacción referenciando la solicitud aprobada. La suscripción
    # se enlaza por alumno + plan (solicitudes_planes no tiene suscripcion_id).
    sus_2 = _ins_suscripcion(db, tenant, u_solicitud, plan_solicitud,
                             inicio, fin, PRECIO_SOLICITUD)
    solicitud_2 = _ins_solicitud(db, tenant, u_solicitud, plan_solicitud,
                                 estado="approved")
    _ins_transaccion(db, tenant, "solicitud_plan", solicitud_2,
                     PRECIO_SOLICITUD, hoy)

    # Caso 3: carga sin cobro (sin pago ni transacción).
    sus_3 = _ins_suscripcion(db, tenant, u_sin_cobro, plan_sin_cobro,
                             inicio, fin, None)
    db.commit()
    return {"tenant": tenant, "hoy": hoy,
            "suscripciones": (sus_1, sus_2, sus_3)}


def test_mrr_confirmado_y_estimado_con_tres_casos(db):
    datos = _escenario(db)
    tenant, hoy = datos["tenant"], datos["hoy"]
    try:
        # Servicio único de MRR: confirmado suma casos 1 y 2; estimado solo caso 3.
        assert metricas.mrr(db, tenant, hoy) == pytest.approx(
            float(PRECIO_SUSCRIPCION + PRECIO_SOLICITUD))
        assert metricas.mrr_estimado(db, tenant, hoy) == pytest.approx(
            float(PRECIO_SIN_COBRO))

        # /admin/mrr usa el mismo flag mrr_confirmada (complemento exacto).
        admin_mrr = dashboard_svc.mrr_por_plan(db, tenant)
        assert admin_mrr["total_clp"] == pytest.approx(
            float(PRECIO_SUSCRIPCION + PRECIO_SOLICITUD))
        assert admin_mrr["mrr_estimado_clp"] == pytest.approx(float(PRECIO_SIN_COBRO))
        assert admin_mrr["estimado"]["total_clp"] == pytest.approx(float(PRECIO_SIN_COBRO))
        assert {p["plan_nombre"] for p in admin_mrr["planes"]} == {
            "Plan Suscripcion", "Plan Solicitud"}
        assert [p["plan_nombre"] for p in admin_mrr["estimado"]["planes"]] == [
            "Plan Sin Cobro"]

        # Desglose /kpis/desglose/mrr: aparecen los dos confirmados (incluido el
        # de solicitud_plan) y NO la carga sin cobro; el estimado va aparte.
        desglose = kpis.desglose_mrr(
            year=hoy.year, month=hoy.month,
            current_user={"tenant_id": tenant}, db=db)
        assert desglose["total_cuadre"] == pytest.approx(
            float(PRECIO_SUSCRIPCION + PRECIO_SOLICITUD))
        assert desglose["mrr_helper"] == pytest.approx(
            float(PRECIO_SUSCRIPCION + PRECIO_SOLICITUD))
        assert desglose["mrr_estimado_clp"] == pytest.approx(float(PRECIO_SIN_COBRO))
        planes_desglose = {f["plan"] for f in desglose["filas"]}
        assert planes_desglose == {"Plan Suscripcion", "Plan Solicitud"}
        fila_solicitud = next(
            f for f in desglose["filas"] if f["plan"] == "Plan Solicitud")
        assert fila_solicitud["precio_pagado_clp"] == PRECIO_SOLICITUD
        assert fila_solicitud["monto"] == PRECIO_SOLICITUD
        assert "Plan Sin Cobro" not in planes_desglose
    finally:
        _borrar_tenant(db, tenant)
