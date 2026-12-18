"""Carga MANUAL de plan extendido — integración contra la BD TEST.

Cubre `POST /api/v1/suscripciones/cargar-extendido`: plan inexistente se crea
OCULTO con precio provisorio y no aparece en los activos del alumno; plan oculto
o publicado se reutiliza sin tocar activo/precio; créditos = clases por ciclo,
fechas, recarga y auditoría; recarga posterior reinicia clases; rechazos (409
plan vigente, base ilimitada/inactiva, alumno de otro tenant, fecha pasada o
lejana) sin dejar plan a medias; y crear en Planes publica el oculto existente.

Cada test crea su propio tenant (sufijo único) y lo borra al final (CASCADE).
    cd backend && ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest \
        tests/test_cargar_plan_extendido_integracion.py -q -rs --noconftest
"""
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.config import is_test_db_url, settings  # noqa: E402
from app.core.security import create_access_token  # noqa: E402
from app.models.auditoria import Auditoria  # noqa: E402
from app.models.plan import Plan  # noqa: E402
from app.models.suscripcion import Suscripcion  # noqa: E402
from app.models.transaccion_financiera import TransaccionFinanciera  # noqa: E402
from app.models.usuario import RolUsuario, Usuario  # noqa: E402
from app.services import planes_extendidos_service as svc  # noqa: E402
from app.utils.santiago import (  # noqa: E402
    SANTIAGO, fecha_chile, fin_del_dia_chile, hoy_santiago,
    inicio_del_dia_chile,
)
from tests.limpieza_test import borrar_tenant as _borrar_tenant  # noqa: E402

RUTA = "/api/v1/suscripciones/cargar-extendido"
CLASES_CICLO = 12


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


@pytest.fixture(scope="module")
def cliente():
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


def _sufijo():
    return uuid.uuid4().hex[:12]


def _crear_tenant(db, etiqueta="ext"):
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
        tenant_id=tenant_id,
        rut=("EX" + uuid.uuid4().hex[:8]).upper(),
        nombre=nombre,
        correo=f"{uuid.uuid4().hex[:10]}@test.local",
        password_hash="x", rol=rol, activo=True, estado="activo",
    )
    db.add(usuario)
    db.commit()
    db.refresh(usuario)
    return usuario


def _crear_base(db, tenant_id, *, nombre="Plan Mensual Ext", creditos=CLASES_CICLO,
                precio=60000, activo=True, ilimitado=False):
    plan = Plan(
        tenant_id=tenant_id, nombre=f"{nombre} {_sufijo()[:6]}",
        creditos=creditos, es_ilimitado=ilimitado, precio_clp=precio,
        duracion_dias=30, activo=activo, es_comercial=True,
        genero="masculino",
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return plan


def _token(usuario, rol=None):
    rol_valor = rol or getattr(usuario.rol, "value", usuario.rol)
    return {"Authorization": "Bearer " + create_access_token({
        "usuario_id": usuario.id, "tenant_id": usuario.tenant_id,
        "rol": rol_valor, "correo": usuario.correo or "test@test.local",
    })}


@pytest.fixture
def escenario(db):
    tenant_id = _crear_tenant(db)
    admin = _crear_usuario(db, tenant_id, RolUsuario.administrador, "Admin Ext")
    alumno = _crear_usuario(db, tenant_id, RolUsuario.alumno, "Alumno Ext")
    base = _crear_base(db, tenant_id)
    datos = {"tenant_id": tenant_id, "admin": admin, "alumno": alumno,
             "base": base}
    try:
        yield datos
    finally:
        _borrar_tenant(db, tenant_id)


def _fecha_futura(dias=90):
    return str(hoy_santiago() + timedelta(days=dias))


def _post(cliente, esc, **over):
    payload = {
        "usuario_id": esc["alumno"].id,
        "plan_base_id": esc["base"].id,
        "periodo_meses": 3,
        "fecha_termino": _fecha_futura(90),
    }
    payload.update(over)
    return cliente.post(RUTA, json=payload, headers=_token(esc["admin"]))


def _plan_ext(db, esc, base=None, periodo=3):
    db.rollback()
    db.expire_all()
    return (
        db.query(Plan)
        .filter(
            Plan.tenant_id == esc["tenant_id"],
            Plan.plan_referencia_id == (base or esc["base"]).id,
            Plan.periodo_meses == periodo,
        )
        .order_by(Plan.id.desc())
        .first()
    )


def _auditorias(db, suscripcion_id, accion=None):
    db.rollback()
    db.expire_all()
    q = db.query(Auditoria).filter(
        Auditoria.entidad == "suscripcion",
        Auditoria.entidad_id == suscripcion_id,
    )
    if accion is not None:
        q = q.filter(Auditoria.accion == accion)
    return q.order_by(Auditoria.id).all()


# 1) Plan extendido inexistente: se crea OCULTO y no aparece para el alumno
def test_no_existe_crea_oculto_con_precio_provisorio_y_no_aparece_para_alumno(
        db, cliente, escenario):
    hoy = hoy_santiago()
    termino = hoy + timedelta(days=90)
    r = _post(cliente, escenario, fecha_termino=str(termino))
    assert r.status_code == 201, r.text
    data = r.json()

    assert data["plan_creado"] is True
    assert data["plan_activo"] is False
    assert data["plan_base_id"] == escenario["base"].id
    assert data["periodo_meses"] == 3
    assert data["creditos_totales"] == CLASES_CICLO
    assert data["creditos_disponibles"] == CLASES_CICLO
    assert data["fecha_termino"] == termino.isoformat()
    assert data["inicio_calculado"] == hoy.isoformat()
    assert data["recargas_pendientes"] == 2

    ext = _plan_ext(db, escenario)
    assert ext is not None
    assert ext.id == data["plan_id"]
    assert ext.activo is False
    assert ext.precio_clp == escenario["base"].precio_clp * 3   # provisorio
    assert ext.creditos == CLASES_CICLO
    assert ext.duracion_dias == 90
    assert ext.genero is None
    assert ext.nombre.endswith("trimestral")

    db.expire_all()
    sub = db.query(Suscripcion).filter(Suscripcion.id == data["id"]).one()
    assert sub.plan_id == ext.id
    assert getattr(sub.estado, "value", sub.estado) == "activo"
    assert (sub.creditos_totales, sub.creditos_disponibles) == (
        CLASES_CICLO, CLASES_CICLO)
    assert fecha_chile(sub.fecha_expiracion) == termino
    exp_chile = sub.fecha_expiracion.astimezone(SANTIAGO)
    assert (exp_chile.hour, exp_chile.minute, exp_chile.second) == (23, 59, 59)
    assert fecha_chile(sub.fecha_inicio) == hoy
    assert sub.proxima_recarga == inicio_del_dia_chile(
        hoy + timedelta(days=30))
    assert sub.recargas_pendientes == 2
    assert db.query(TransaccionFinanciera).filter(
        TransaccionFinanciera.tenant_id == escenario["tenant_id"]).count() == 0

    # El alumno solo ve planes ACTIVOS: el oculto no aparece.
    r_alumno = cliente.get("/api/v1/planes?activo=true",
                           headers=_token(escenario["alumno"]))
    assert r_alumno.status_code == 200, r_alumno.text
    assert ext.id not in {p["id"] for p in r_alumno.json()}
    # El listado completo del admin SÍ lo incluye, marcado activo=false.
    r_admin = cliente.get("/api/v1/planes",
                          headers=_token(escenario["admin"]))
    assert r_admin.status_code == 200, r_admin.text
    fila = next(p for p in r_admin.json() if p["id"] == ext.id)
    assert fila["activo"] is False
    assert fila["periodo_meses"] == 3

    auditorias = _auditorias(db, sub.id, "CREATE")
    assert len(auditorias) == 1
    det = auditorias[0].detalle
    assert det["accion"] == "cargar_plan_extendido"
    assert det["origen"] == "traspaso_boxmagic"
    assert det["usuario_id"] == escenario["alumno"].id
    assert det["plan_id"] == ext.id
    assert det["plan_base_id"] == escenario["base"].id
    assert det["periodo_meses"] == 3
    assert det["fecha_termino"] == termino.isoformat()
    assert det["proxima_recarga"] == inicio_del_dia_chile(
        hoy + timedelta(days=30)).isoformat()
    assert det["recargas_pendientes"] == 2
    assert det["plan_creado"] is True


# 2) Existe OCULTO: se reutiliza SIN cambiar activo ni precio
def test_existe_oculto_se_reutiliza_sin_cambiar_activo_ni_precio(
        db, cliente, escenario):
    base = escenario["base"]
    oculto = Plan(
        tenant_id=escenario["tenant_id"],
        nombre=f"{base.nombre} trimestral",
        precio_clp=170000, creditos=CLASES_CICLO, es_ilimitado=False,
        duracion_dias=90, activo=False, es_comercial=True, genero=None,
        plan_referencia_id=base.id, periodo_meses=3,
    )
    db.add(oculto)
    db.commit()
    db.refresh(oculto)

    r = _post(cliente, escenario)
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["plan_id"] == oculto.id
    assert data["plan_creado"] is False
    assert data["plan_activo"] is False
    assert data["creditos_totales"] == CLASES_CICLO

    db.rollback()
    db.expire_all()
    fila = db.query(Plan).filter(Plan.id == oculto.id).one()
    assert fila.activo is False
    assert fila.precio_clp == 170000      # no se pisa con el provisorio
    sub = db.query(Suscripcion).filter(Suscripcion.id == data["id"]).one()
    assert sub.plan_id == oculto.id
    det = _auditorias(db, sub.id, "CREATE")[0].detalle
    assert det["plan_creado"] is False
    assert det["accion"] == "cargar_plan_extendido"


# 3) Existe PUBLICADO: se reutiliza SIN ocultarlo
def test_existe_publicado_se_reutiliza_sin_ocultarlo(db, cliente, escenario):
    base = escenario["base"]
    publicado = svc.crear_plan_extendido(
        db, escenario["tenant_id"], plan_base_id=base.id,
        periodo_meses=3, precio_clp=150000)
    assert publicado.activo is True

    r = _post(cliente, escenario)
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["plan_id"] == publicado.id
    assert data["plan_creado"] is False
    assert data["plan_activo"] is True

    db.rollback()
    db.expire_all()
    fila = db.query(Plan).filter(Plan.id == publicado.id).one()
    assert fila.activo is True
    assert fila.precio_clp == 150000
    sub = db.query(Suscripcion).filter(Suscripcion.id == data["id"]).one()
    assert sub.plan_id == publicado.id
    det = _auditorias(db, sub.id, "CREATE")[0].detalle
    assert det["plan_creado"] is False

    # Sigue publicado: el alumno lo sigue viendo entre los activos.
    r_alumno = cliente.get("/api/v1/planes?activo=true",
                           headers=_token(escenario["alumno"]))
    assert publicado.id in {p["id"] for p in r_alumno.json()}


# 4) Recarga automática posterior a la carga: vuelve al ciclo completo
def test_recarga_tras_la_carga_reinicia_las_clases(db, cliente, escenario):
    r = _post(cliente, escenario)
    assert r.status_code == 201, r.text
    sub_id = r.json()["id"]

    db.rollback()
    db.expire_all()
    sub = db.query(Suscripcion).filter(Suscripcion.id == sub_id).one()
    prox = sub.proxima_recarga
    assert prox is not None
    sub.creditos_disponibles = 1          # simula clases ya usadas
    db.commit()

    res = svc.recargar_planes_extendidos(db, ahora=prox + timedelta(minutes=5))
    assert res["errores"] == 0
    assert any(x["suscripcion_id"] == sub_id for x in res["recargas"])

    db.rollback()
    db.expire_all()
    fila = db.query(Suscripcion).filter(Suscripcion.id == sub_id).one()
    assert fila.creditos_disponibles == CLASES_CICLO
    assert fila.recargas_pendientes == 1
    assert fila.proxima_recarga == inicio_del_dia_chile(
        fecha_chile(prox) + timedelta(days=30))
    recargas = [a for a in _auditorias(db, sub_id, "UPDATE")
                if (a.detalle or {}).get("accion") == "recarga_ciclo"]
    assert len(recargas) == 1


# 5) 409 si el alumno ya tiene un plan vigente (no crea plan ni suscripción)
def test_409_si_ya_tiene_plan_vigente(db, cliente, escenario):
    db.add(Suscripcion(
        tenant_id=escenario["tenant_id"], usuario_id=escenario["alumno"].id,
        plan_id=escenario["base"].id, estado="activo",
        creditos_totales=CLASES_CICLO, creditos_disponibles=CLASES_CICLO,
        fecha_inicio=datetime.now(timezone.utc),
        fecha_expiracion=fin_del_dia_chile(hoy_santiago() + timedelta(days=10)),
    ))
    db.commit()

    r = _post(cliente, escenario)
    assert r.status_code == 409, r.text
    assert "plan vigente" in r.json()["detail"].lower()

    db.rollback()
    db.expire_all()
    assert _plan_ext(db, escenario) is None
    assert db.query(Suscripcion).filter(
        Suscripcion.usuario_id == escenario["alumno"].id).count() == 1


# 6) Último ciclo: sin límites futuros -> proxima_recarga NULL y pendientes 0
def test_ultimo_ciclo_carga_sin_proxima_recarga(db, cliente, escenario):
    hoy = hoy_santiago()
    r = _post(cliente, escenario, fecha_termino=str(hoy))
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["proxima_recarga"] is None
    assert data["recargas_pendientes"] == 0
    assert data["inicio_calculado"] == str(hoy - timedelta(days=90))
    assert data["creditos_totales"] == CLASES_CICLO
    assert data["creditos_disponibles"] == CLASES_CICLO

    db.rollback()
    db.expire_all()
    sub = db.query(Suscripcion).filter(Suscripcion.id == data["id"]).one()
    assert sub.proxima_recarga is None
    assert sub.recargas_pendientes == 0
    assert fecha_chile(sub.fecha_expiracion) == hoy


# 7) Plan base ilimitado: se acepta (extendido ilimitado, sin recargas).
#    Plan base inactivo: sigue rechazado por validar_base_para_extendido.
def test_acepta_base_ilimitada_sin_recargas_y_rechaza_inactiva(
        db, cliente, escenario):
    tid = escenario["tenant_id"]
    ilimitado = _crear_base(db, tid, nombre="Ilimitado", creditos=0,
                            ilimitado=True)
    inactivo = _crear_base(db, tid, nombre="Inactivo", activo=False)

    r = _post(cliente, escenario, plan_base_id=ilimitado.id)
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["es_ilimitado"] is True
    assert data["creditos_totales"] is None
    assert data["creditos_disponibles"] is None
    assert data["proxima_recarga"] is None
    assert data["recargas_pendientes"] is None
    assert data["periodo_meses"] == 3

    db.rollback()
    db.expire_all()
    ext = db.query(Plan).filter(Plan.id == data["plan_id"]).one()
    assert ext.es_ilimitado is True
    assert ext.creditos is None
    assert ext.plan_referencia_id == ilimitado.id
    assert ext.duracion_dias == 90
    sub = db.query(Suscripcion).filter(Suscripcion.id == data["id"]).one()
    assert sub.creditos_totales is None
    assert sub.proxima_recarga is None
    assert sub.recargas_pendientes is None

    # El inactivo sigue rechazado y no crea nada.
    r2 = _post(cliente, escenario, plan_base_id=inactivo.id)
    assert r2.status_code == 400, r2.text
    assert "activo" in r2.json()["detail"].lower()
    assert _plan_ext(db, escenario, base=inactivo) is None


# 8) Alumno de otro tenant: 404 (sin revelar ni crear nada)
def test_rechaza_alumno_de_otro_tenant(db, cliente, escenario):
    tid_otro = _crear_tenant(db, etiqueta="otro")
    try:
        alumno_otro = _crear_usuario(
            db, tid_otro, RolUsuario.alumno, "Alumno Otro")
        r = _post(cliente, escenario, usuario_id=alumno_otro.id)
        assert r.status_code == 404, r.text
        assert r.json()["detail"] == "Alumno no encontrado"

        db.rollback()
        db.expire_all()
        assert _plan_ext(db, escenario) is None
        assert db.query(Suscripcion).filter(
            Suscripcion.usuario_id == alumno_otro.id).count() == 0
    finally:
        _borrar_tenant(db, tid_otro)


# 9) Fecha pasada o más lejana que el periodo: 400 y nada creado a medias
def test_rechaza_fecha_pasada_y_demasiado_lejana(db, cliente, escenario):
    hoy = hoy_santiago()
    casos = (
        (hoy - timedelta(days=1), "anterior a hoy"),
        (hoy + timedelta(days=91), "superar"),
    )
    for fecha, texto in casos:
        r = _post(cliente, escenario, fecha_termino=str(fecha))
        assert r.status_code == 400, r.text
        assert texto in r.json()["detail"].lower()

    db.rollback()
    db.expire_all()
    assert _plan_ext(db, escenario) is None
    assert db.query(Suscripcion).filter(
        Suscripcion.usuario_id == escenario["alumno"].id).count() == 0


# 10) Crear en Planes un plan que ya existe OCULTO: lo publica con precio nuevo
def test_crear_en_planes_publica_el_oculto_existente(db, cliente, escenario):
    r = _post(cliente, escenario)
    assert r.status_code == 201, r.text
    oculto_id = r.json()["plan_id"]

    db.rollback()
    db.expire_all()
    antes = db.query(Plan).filter(Plan.id == oculto_id).one()
    assert antes.activo is False
    assert antes.precio_clp == escenario["base"].precio_clp * 3

    r_planes = cliente.post(
        "/api/v1/planes-extendidos",
        json={"plan_base_id": escenario["base"].id,
              "periodo_meses": 3, "precio_clp": 200000},
        headers=_token(escenario["admin"]),
    )
    assert r_planes.status_code == 201, r_planes.text
    data = r_planes.json()
    assert data["id"] == oculto_id
    assert data["activo"] is True
    assert data["precio_clp"] == 200000
    assert data["periodo_meses"] == 3

    db.rollback()
    db.expire_all()
    filas = db.query(Plan).filter(
        Plan.tenant_id == escenario["tenant_id"],
        Plan.plan_referencia_id == escenario["base"].id,
        Plan.periodo_meses == 3,
    ).all()
    assert len(filas) == 1                      # se reutilizó, no se duplicó
    assert filas[0].id == oculto_id
    assert filas[0].activo is True
    assert filas[0].precio_clp == 200000

    # Ya publicado: aparece en los planes activos que ve el alumno.
    r_alumno = cliente.get("/api/v1/planes?activo=true",
                           headers=_token(escenario["alumno"]))
    assert oculto_id in {p["id"] for p in r_alumno.json()}

