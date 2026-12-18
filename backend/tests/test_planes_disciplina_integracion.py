"""Integración de planes con disciplina (Open / Musculación) y carga manual.

Requiere las migraciones 102 y 103 aplicadas en la rama TEST. Mientras falte
`planes.disciplina_id`, los tests se SALTAN (no escriben nada) y quedan
pendientes de aplicar `alembic upgrade head` en TEST.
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
from app.models.clase import Clase  # noqa: E402
from app.models.disciplina import Disciplina  # noqa: E402
from app.models.horario_base import HorarioBase  # noqa: E402
from app.models.pago import Pago  # noqa: E402
from app.models.plan import Plan  # noqa: E402
from app.models.reserva import Reserva  # noqa: E402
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
def _requiere_migraciones_102_103(db):
    """No toca TEST si el esquema todavía no tiene las columnas nuevas."""
    for tabla, columna in (("planes", "disciplina_id"),
                           ("suscripciones", "precio_pagado_clp")):
        existe = db.execute(text(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name = :t AND column_name = :c"
        ), {"t": tabla, "c": columna}).scalar()
        if not existe:
            pytest.skip(
                f"Pendiente en TEST: falta {tabla}.{columna} "
                "(aplicar migraciones 102 y 103)")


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


def _crear_tenant(db, etiqueta):
    suf = _sufijo()
    tid = db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :p, true, now()) RETURNING id
    """), {"n": f"Box {etiqueta} {suf}", "s": f"box-{etiqueta}-{suf}",
           "p": str(uuid.uuid4())}).scalar()
    db.commit()
    return tid


def _crear_usuario(db, tenant_id, rol, nombre):
    usuario = Usuario(
        tenant_id=tenant_id, rut=("EX" + uuid.uuid4().hex[:8]).upper(),
        nombre=nombre, correo=f"{uuid.uuid4().hex[:10]}@test.local",
        password_hash="x", rol=rol, activo=True, estado="activo",
    )
    db.add(usuario)
    db.commit()
    db.refresh(usuario)
    return usuario


def _crear_disciplina(db, tenant_id, nombre):
    disciplina = Disciplina(
        tenant_id=tenant_id, nombre=f"{nombre} {_sufijo()[:4]}",
        activo=True,
    )
    db.add(disciplina)
    db.commit()
    db.refresh(disciplina)
    return disciplina


def _crear_plan(db, tenant_id, nombre, *, disciplina_id=None, precio=39000,
                ilimitado=True, creditos=0):
    plan = Plan(
        tenant_id=tenant_id, nombre=f"{nombre} {_sufijo()[:5]}",
        precio_clp=precio, duracion_dias=30, creditos=creditos,
        es_ilimitado=ilimitado, genero=None, disciplina_id=disciplina_id,
        activo=True, es_comercial=True,
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return plan


def _crear_suscripcion(db, alumno, plan, *, dias=30, creditos=None):
    hoy = hoy_santiago()
    sus = Suscripcion(
        tenant_id=alumno.tenant_id, usuario_id=alumno.id, plan_id=plan.id,
        estado="activo", creditos_totales=creditos,
        creditos_disponibles=creditos,
        fecha_inicio=datetime.combine(
            hoy, datetime.min.time(), tzinfo=timezone.utc),
        fecha_expiracion=datetime.combine(
            hoy + timedelta(days=dias), datetime.max.time(),
            tzinfo=timezone.utc),
        precio_pagado_clp=plan.precio_clp,
    )
    db.add(sus)
    db.commit()
    db.refresh(sus)
    return sus


def _crear_clase(db, tenant_id, disciplina, fecha, hora=12):
    horario = HorarioBase(
        tenant_id=tenant_id, disciplina_id=disciplina.id, dia_semana=0,
        hora_inicio=time(hora, 0), hora_fin=time(hora + 1, 0),
        cupo_maximo=10, activo=True,
    )
    db.add(horario)
    db.flush()
    clase = Clase(
        tenant_id=tenant_id, horario_base_id=horario.id,
        disciplina_id=disciplina.id, fecha=fecha,
        hora_inicio=time(hora, 0), hora_fin=time(hora + 1, 0),
        cupo_maximo=10, cupo_original=10, asistentes_confirmados=0,
        cancelada=False,
    )
    db.add(clase)
    db.commit()
    db.refresh(clase)
    return clase


def _token(usuario, tenant_id, rol):
    return {"Authorization": "Bearer " + create_access_token({
        "usuario_id": usuario.id, "tenant_id": tenant_id,
        "rol": rol, "correo": usuario.correo,
    })}


def test_admin_crea_otros_planes_y_alumno_no_es_admin(cliente, db):
    tenant = _crear_tenant(db, "planes")
    try:
        admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin")
        alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Ana Perez")
        musc = _crear_disciplina(db, tenant, "Musculación")
        headers_admin = _token(admin, tenant, "administrador")
        headers_alumno = _token(alumno, tenant, "alumno")
        payload = {
            "nombre": "Musculación", "precio_clp": 39000,
            "duracion_dias": 30, "creditos": 0, "es_ilimitado": True,
            "genero": None, "disciplina_id": musc.id,
            "es_estudiante": False, "requiere_certificado_estudiante": False,
            "activo": True,
        }
        r = cliente.post("/api/v1/planes", headers=headers_admin, json=payload)
        assert r.status_code == 201, r.text
        data = r.json()
        assert data["genero"] is None
        assert data["disciplina_id"] == musc.id
        assert data["es_ilimitado"] is True
        # No-admin no puede crear planes.
        r = cliente.post("/api/v1/planes", headers=headers_alumno, json=payload)
        assert r.status_code == 403, r.text
        # Disciplina inexistente -> 400, no 500.
        payload["nombre"] = "Open"
        payload["disciplina_id"] = 999999
        r = cliente.post("/api/v1/planes", headers=headers_admin, json=payload)
        assert r.status_code == 400, r.text
    finally:
        _borrar_tenant(db, tenant)


def test_reserva_por_disciplina_selecciona_plan_y_filtra_clases(cliente, db):
    tenant = _crear_tenant(db, "reserva")
    try:
        admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin")
        alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Ana Perez")
        solo_musc = _crear_usuario(db, tenant, RolUsuario.alumno, "Beto Diaz")
        crossfit = _crear_disciplina(db, tenant, "CrossFit")
        musc = _crear_disciplina(db, tenant, "Musculación")
        plan_crossfit = _crear_plan(
            db, tenant, "Plan CrossFit", precio=60000,
            ilimitado=False, creditos=10)
        plan_musc = _crear_plan(
            db, tenant, "Musculación", disciplina_id=musc.id,
            precio=39000, ilimitado=True)
        sus_crossfit = _crear_suscripcion(
            db, alumno, plan_crossfit, creditos=10)
        sus_musc = _crear_suscripcion(db, alumno, plan_musc, creditos=None)
        sus_solo_musc = _crear_suscripcion(
            db, solo_musc, plan_musc, creditos=None)

        manana = hoy_santiago() + timedelta(days=1)
        clase_crossfit = _crear_clase(db, tenant, crossfit, manana, 12)
        clase_musc = _crear_clase(db, tenant, musc, manana, 13)
        headers_admin = _token(admin, tenant, "administrador")
        headers_alumno = _token(alumno, tenant, "alumno")
        headers_solo = _token(solo_musc, tenant, "alumno")

        def reservar(headers, alumno_id, clase):
            return cliente.post("/api/v1/reservas", headers=headers, json={
                "tenant_id": tenant, "alumno_id": alumno_id,
                "clase_id": clase.id, "estado": "confirmada",
            })

        # Musculación: usa el plan específico (ilimitado) y NO gasta CrossFit.
        r = reservar(headers_alumno, alumno.id, clase_musc)
        assert r.status_code == 201, r.text
        reserva_musc = db.query(Reserva).filter(
            Reserva.id == r.json()["id"]).one()
        assert reserva_musc.suscripcion_id == sus_musc.id
        db.refresh(sus_crossfit)
        assert sus_crossfit.creditos_disponibles == 10

        # CrossFit: usa el plan general de CrossFit.
        r = reservar(headers_alumno, alumno.id, clase_crossfit)
        assert r.status_code == 201, r.text
        reserva_crossfit = db.query(Reserva).filter(
            Reserva.id == r.json()["id"]).one()
        assert reserva_crossfit.suscripcion_id == sus_crossfit.id
        db.refresh(sus_crossfit)
        assert sus_crossfit.creditos_disponibles == 9

        # Alumno con solo Musculación: no puede reservar una clase de CrossFit.
        r = reservar(headers_solo, solo_musc.id, clase_crossfit)
        assert r.status_code == 400, r.text
        assert r.json()["detail"] == (
            f"Tu plan {plan_musc.nombre} solo permite reservar clases de "
            f"{musc.nombre}.")

        # El alumno solo ve las clases que su(s) plan(es) permiten reservar.
        r = cliente.get("/api/v1/clases/", headers=headers_solo, params={
            "fecha_desde": manana.isoformat(),
            "fecha_hasta": manana.isoformat(), "limit": 100})
        assert r.status_code == 200, r.text
        ids = {c["id"] for c in r.json()}
        assert clase_musc.id in ids
        assert clase_crossfit.id not in ids

        # Con plan general (CrossFit) ve todas.
        r = cliente.get("/api/v1/clases/", headers=headers_alumno, params={
            "fecha_desde": manana.isoformat(),
            "fecha_hasta": manana.isoformat(), "limit": 100})
        assert r.status_code == 200, r.text
        ids = {c["id"] for c in r.json()}
        assert {clase_musc.id, clase_crossfit.id} <= ids

        # Alumnos activos: dos alumnos distintos aunque haya 3 planes vigentes.
        r = cliente.get("/api/v1/admin/alumnos-activos",
                        headers=headers_admin)
        assert r.status_code == 200, r.text
        assert r.json()["total"] == 2

        # MRR: suma CADA plan vigente (3 planes, no 2 alumnos).
        r = cliente.get("/api/v1/admin/mrr", headers=headers_admin)
        assert r.status_code == 200, r.text
        assert r.json()["total_clp"] == 60000 + 39000 + 39000
        assert r.json()["alumnos"] == 3
        assert db.query(Reserva).filter(
            Reserva.tenant_id == tenant).count() == 2
    finally:
        _borrar_tenant(db, tenant)


def test_carga_con_cobro_y_sin_cobro_de_plan_de_disciplina(cliente, db):
    tenant = _crear_tenant(db, "carga")
    try:
        admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin")
        alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Carla Rojas")
        crossfit = _crear_disciplina(db, tenant, "CrossFit")
        musc = _crear_disciplina(db, tenant, "Musculación")
        plan_crossfit = _crear_plan(
            db, tenant, "Plan CrossFit", precio=60000,
            ilimitado=False, creditos=10)
        plan_musc = _crear_plan(
            db, tenant, "Musculación", disciplina_id=musc.id,
            precio=39000, ilimitado=True)
        _crear_suscripcion(db, alumno, plan_crossfit, creditos=10)
        headers_admin = _token(admin, tenant, "administrador")
        hoy = hoy_santiago()

        # Con cobro: empieza HOY (no se encola detrás de CrossFit).
        r = cliente.post("/api/v1/suscripciones/cargar-con-cobro",
                         headers=headers_admin, json={
            "usuario_id": alumno.id, "plan_id": plan_musc.id,
            "valor_cobrado_clp": 39000, "medio_pago": "transferencia",
            "idempotencia": f"idem-{_sufijo()}",
        })
        assert r.status_code == 201, r.text
        data = r.json()
        assert data["motivo_inicio"] == "hoy"
        assert data["fecha_inicio"].startswith(hoy.isoformat())
        assert db.query(Pago).filter(Pago.tenant_id == tenant).count() == 1
        # MRR suma CrossFit + Musculación del mismo alumno.
        r = cliente.get("/api/v1/admin/mrr", headers=headers_admin)
        assert r.status_code == 200, r.text
        assert r.json()["total_clp"] == 60000 + 39000
        assert r.json()["alumnos"] == 2
        assert crossfit.id

        # Cargar plan SIN cobro de una disciplina distinta (Open) también
        # funciona para un alumno que ya tenía plan real y empieza hoy.
        open_disc = _crear_disciplina(db, tenant, "Open Box")
        plan_open = _crear_plan(
            db, tenant, "Open", disciplina_id=open_disc.id,
            precio=39000, ilimitado=True)
        r = cliente.post("/api/v1/suscripciones/cargar-existente",
                         headers=headers_admin, json={
            "usuario_id": alumno.id, "plan_id": plan_open.id,
            "fecha_vencimiento": (hoy + timedelta(days=30)).isoformat(),
        })
        assert r.status_code == 201, r.text
        data = r.json()
        assert data["motivo_inicio"] == "hoy"
        assert data["fecha_inicio"].startswith(hoy.isoformat())
        assert db.query(Pago).filter(Pago.tenant_id == tenant).count() == 1
    finally:
        _borrar_tenant(db, tenant)
