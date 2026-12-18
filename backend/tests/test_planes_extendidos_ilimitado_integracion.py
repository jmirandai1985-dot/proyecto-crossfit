"""Extendidos ILIMITADOS (Full trimestral/semestral/anual) — integración TEST.

Cubre (falla cerrado si `DATABASE_URL` no es rama TEST):
  * crear un extendido ilimitado desde un plan base ilimitado (hereda
    `es_ilimitado=True`, `creditos=NULL`, disciplina y marca de estudiante);
  * compra por APROBACIÓN de una solicitud pendiente: la suscripción nace con
    `creditos_totales`/`creditos_disponibles` NULL, sin `proxima_recarga` ni
    `recargas_pendientes`, y vence a `periodo_meses * 30` días;
  * el MRR por suscripción prorratea precio / meses igual que los demás;
  * `recargar_planes_extendidos` ignora las suscripciones ilimitadas sin error.

Cada test crea su propio tenant (sufijo único) y lo borra al final (CASCADE).
Correr:
    cd backend && ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest \
        tests/test_planes_extendidos_ilimitado_integracion.py -q -rfE --tb=short --noconftest
"""
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from starlette.background import BackgroundTasks

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.config import is_test_db_url, settings  # noqa: E402
from app.models.plan import Plan  # noqa: E402
from app.models.solicitud_plan import SolicitudPlan  # noqa: E402
from app.models.suscripcion import Suscripcion  # noqa: E402
from app.models.usuario import RolUsuario, Usuario  # noqa: E402
from app.services import aprobacion_planes  # noqa: E402
from app.services import dashboard_admin as dashboard_svc  # noqa: E402
from app.services import planes_extendidos_service as svc  # noqa: E402
from app.utils.santiago import (  # noqa: E402
    fecha_chile, fin_de_plan_chile, hoy_santiago,
)


def _sufijo():
    return uuid.uuid4().hex[:12]


@pytest.fixture
def db():
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad")
    sesion = SessionLocal()
    yield sesion
    sesion.rollback()
    sesion.close()


@pytest.fixture
def escenario(db):
    suf = _sufijo()
    tenant_id = db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :p, true, now()) RETURNING id
    """), {"n": f"Box ext full {suf}", "s": f"box-ext-full-{suf}",
           "p": str(uuid.uuid4())}).scalar()
    db.commit()
    admin = Usuario(
        tenant_id=tenant_id, rut=f"AF{suf[:9]}".upper(),
        nombre=f"Admin Full {suf}", correo=f"admin.full.{suf}@test.local",
        password_hash="x", rol=RolUsuario.administrador, activo=True,
        estado="activo",
    )
    alumno = Usuario(
        tenant_id=tenant_id, rut=f"EF{suf[:9]}".upper(),
        nombre=f"Alumno Full {suf}", correo=f"alumno.full.{suf}@test.local",
        password_hash="x", rol=RolUsuario.alumno, activo=True, estado="activo",
    )
    db.add_all([admin, alumno])
    db.commit()
    db.refresh(admin)
    db.refresh(alumno)
    base = Plan(
        tenant_id=tenant_id, nombre=f"King Kong Full {suf}", creditos=0,
        es_ilimitado=True, precio_clp=64000, duracion_dias=30, activo=True,
        es_comercial=True, genero="femenino",
    )
    db.add(base)
    db.commit()
    db.refresh(base)
    extendido = svc.crear_plan_extendido(
        db, tenant_id, plan_base_id=base.id, periodo_meses=6,
        precio_clp=360000)
    datos = {"tenant_id": tenant_id, "admin": admin, "alumno": alumno,
             "base": base, "extendido": extendido, "sufijo": suf}
    try:
        yield datos
    finally:
        try:
            db.rollback()
            db.execute(text("DELETE FROM tenants WHERE id = :t"),
                       {"t": tenant_id})
            db.commit()
        except Exception as error:  # pragma: no cover
            db.rollback()
            print(f"\n[WARN] no se pudo limpiar el tenant {tenant_id}: {error}\n")


def _fila(db, suscripcion_id):
    db.rollback()
    return db.query(Suscripcion).filter(Suscripcion.id == suscripcion_id).one()


def _aprobar(db, esc):
    sol = SolicitudPlan(
        tenant_id=esc["tenant_id"], alumno_id=esc["alumno"].id,
        plan_id=esc["extendido"].id, estado="pending",
        precio_clp_snapshot=esc["extendido"].precio_clp,
    )
    db.add(sol)
    db.commit()
    db.refresh(sol)
    aprobacion_planes.activar_plan(
        db, sol.id, tenant_id=esc["tenant_id"], actor_id=esc["admin"].id,
        origen=aprobacion_planes.ORIGEN_MANUAL,
        background_tasks=BackgroundTasks(),
    )
    db.rollback()
    db.refresh(sol)
    assert sol.estado == "approved"
    return (
        db.query(Suscripcion)
        .filter(Suscripcion.usuario_id == esc["alumno"].id)
        .order_by(Suscripcion.id.desc())
        .first()
    )


def test_extendido_ilimitado_hereda_base_y_no_reprograma_recarga(db, escenario):
    ext = escenario["extendido"]
    assert ext.es_ilimitado is True
    assert ext.creditos is None
    assert ext.periodo_meses == 6
    assert ext.duracion_dias == 180
    assert ext.plan_referencia_id == escenario["base"].id
    assert ext.nombre.endswith("semestral")
    with pytest.raises(svc.ErrorPlanExtendido) as err:
        svc.crear_plan_extendido(
            db, escenario["tenant_id"], plan_base_id=escenario["base"].id,
            periodo_meses=6, precio_clp=370000)
    assert err.value.status_code == 409


def test_aprobar_pendiente_de_extendido_ilimitado_deja_suscripcion_sin_recarga(
        db, escenario):
    sus = _aprobar(db, escenario)
    ext = escenario["extendido"]
    assert sus.estado == "activo"
    assert sus.plan_id == ext.id
    assert sus.creditos_totales is None
    assert sus.creditos_disponibles is None
    assert sus.proxima_recarga is None
    assert sus.recargas_pendientes is None
    assert sus.precio_pagado_clp == ext.precio_clp
    assert fecha_chile(sus.fecha_expiracion) == (
        hoy_santiago() + timedelta(days=180))
    assert sus.fecha_expiracion == fin_de_plan_chile(sus.fecha_inicio, 180)

    # MRR por suscripción: precio / meses (360.000 / 6 = 60.000), igual que los demás.
    resumen = dashboard_svc.agrupar_mrr_por_plan([(sus, ext)])
    assert resumen["alumnos"] == 1
    assert resumen["total_clp"] == 60000


def test_recargar_planes_extendidos_ignora_el_ilimitado(db, escenario):
    sus = _aprobar(db, escenario)
    ahora = datetime.now(sus.fecha_inicio.tzinfo) + timedelta(days=40)
    res = svc.recargar_planes_extendidos(db, ahora=ahora)
    assert res["errores"] == 0
    assert all(x["suscripcion_id"] != sus.id for x in res["recargas"])
    fila = _fila(db, sus.id)
    assert fila.creditos_totales is None
    assert fila.creditos_disponibles is None
    assert fila.proxima_recarga is None
    assert fila.recargas_pendientes is None
