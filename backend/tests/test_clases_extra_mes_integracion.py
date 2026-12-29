"""INTEGRACIÓN — "clases extra por mes" (PUT con extra + recarga) contra BD TEST.

⚠️ NO CORRER en aislado: necesita Postgres TEST con la migración 112 aplicada y
la corre el flujo de integración (Jebbus), no `--noconftest`.

Cubre:
  * `PUT /suscripciones/{id}` con `clases_extra_mes`: subir 0→4 suma el delta a
    `creditos_disponibles` de inmediato (10 → 14), deja la auditoría con quién,
    cuándo, antes/después y `clases_sumadas`; bajar 4→0 NO quita clases;
  * validación de rango (0..20) y rechazo en planes ilimitados (además de
    resetear el extra si el plan resultante queda ilimitado);
  * recarga nocturna (`planes_extendidos_service.recargar_planes_extendidos`)
    con cupo efectivo 12 + 4 = 16, y al quitar el extra la próxima recarga
    vuelve a 12; la auditoría de la recarga guarda `clases_extra_mes`;
  * una suscripción nueva (INSERT sin la columna) nace con `clases_extra_mes = 0`.

Cada test crea su propio tenant y lo borra al final (CASCADE).
Correr (Jebbus / integración):
    cd backend && ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest \
        tests/test_clases_extra_mes_integracion.py -q -rs
"""
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.security import create_access_token                    # noqa: E402
from app.services import planes_extendidos_service as svc            # noqa: E402
from app.utils.santiago import (                                     # noqa: E402
    SANTIAGO, fin_de_plan_chile, fin_del_dia_chile, hoy_santiago,
)

BASE_SUSCRIPCIONES = "/api/v1/suscripciones"
INICIO = datetime(2026, 1, 1, 0, 0, tzinfo=SANTIAGO)
PROX1 = datetime(2026, 1, 31, 0, 0, tzinfo=SANTIAGO)
EXPIRA3 = fin_de_plan_chile(INICIO, 90)
AHORA1 = PROX1 + timedelta(minutes=5)


@pytest.fixture(scope="module")
def db():
    """Sesión contra la MISMA rama TEST que ve la API (falla cerrado)."""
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


def _insertar_tenant(db, sufijo, etiqueta):
    return db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :pub, true, now()) RETURNING id"""),
        {"n": f"Box {etiqueta} {sufijo}", "s": f"box-{etiqueta}-{sufijo}".lower(),
         "pub": str(uuid.uuid4())}).scalar()


def _insertar_usuario(db, tenant_id, rol, correo):
    return db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, created_at)
        VALUES (:t, :r, :nom, :c, 'x', :rol, true, 'activo', now())
        RETURNING id"""),
        {"t": tenant_id, "r": uuid.uuid4().hex[:10],
         "nom": f"Usuario {rol} {correo}", "c": correo, "rol": rol}).scalar()


def _insertar_plan(db, tenant_id, nombre, creditos=12, ilimitado=False):
    return db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, :c, :i, 40000, 30, true, true) RETURNING id"""),
        {"t": tenant_id, "n": nombre, "c": creditos, "i": ilimitado}).scalar()


def _insertar_suscripcion(db, tenant_id, usuario_id, plan_id, *,
                          totales=12, disponibles=10, expiracion=None,
                          extra=None, proxima_recarga=None, pendientes=None):
    """Suscripción de prueba. `extra=None` OMITE la columna (prueba el default)."""
    columnas = ("tenant_id, usuario_id, plan_id, estado, creditos_totales, "
                "creditos_disponibles, fecha_inicio, fecha_expiracion, "
                "proxima_recarga, recargas_pendientes")
    valores = (":t, :u, :p, 'activo', :ct, :cd, :ini, :exp, :prox, :pend")
    params = {"t": tenant_id, "u": usuario_id, "p": plan_id,
              "ct": totales, "cd": disponibles,
              "ini": INICIO,
              "exp": expiracion or fin_del_dia_chile(
                  hoy_santiago() + timedelta(days=30)),
              "prox": proxima_recarga, "pend": pendientes}
    if extra is not None:
        columnas += ", clases_extra_mes"
        valores += ", :extra"
        params["extra"] = extra
    return db.execute(text(
        f"INSERT INTO suscripciones ({columnas}) VALUES ({valores}) RETURNING id"),
        params).scalar()


@pytest.fixture
def escenario(db):
    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}"
    ids = {"tenant": None, "admin": None, "alumno": None,
           "plan": None, "plan_ilimitado": None}
    try:
        ids["tenant"] = _insertar_tenant(db, sufijo, "Extra")
        ids["admin"] = _insertar_usuario(
            db, ids["tenant"], "administrador", f"extra.admin.{sufijo}@test.local")
        ids["alumno"] = _insertar_usuario(
            db, ids["tenant"], "alumno", f"extra.alumno.{sufijo}@test.local")
        ids["plan"] = _insertar_plan(db, ids["tenant"], f"Plan Extra {sufijo}", 12)
        ids["plan_ilimitado"] = _insertar_plan(
            db, ids["tenant"], f"Plan Ilim {sufijo}", creditos=None, ilimitado=True)
        db.commit()
    except Exception:
        db.rollback()
        raise

    headers = {"Authorization": "Bearer " + create_access_token({
        "usuario_id": ids["admin"], "tenant_id": ids["tenant"],
        "rol": "administrador", "correo": f"extra.admin.{sufijo}@test.local"})}

    yield {"db": db, "ids": ids, "headers": headers, "sufijo": sufijo}

    db.rollback()
    try:
        for tabla in ("auditoria", "suscripciones", "usuarios", "planes"):
            db.execute(text(f"DELETE FROM {tabla} WHERE tenant_id = :t"),
                       {"t": ids["tenant"]})
        db.execute(text("DELETE FROM tenants WHERE id = :t"),
                   {"t": ids["tenant"]})
        db.commit()
    except Exception as e:
        db.rollback()
        print(f"\n[WARN] no se pudo limpiar el escenario de extra: {e}")


def _fila(db, suscripcion_id):
    db.rollback()
    return db.execute(text(
        "SELECT creditos_totales, creditos_disponibles, clases_extra_mes "
        "FROM suscripciones WHERE id = :i"), {"i": suscripcion_id}).first()


def _ultima_auditoria(db, suscripcion_id):
    db.rollback()
    return db.execute(text(
        "SELECT usuario_id, fecha, detalle FROM auditoria "
        "WHERE entidad = 'suscripcion' AND entidad_id = :i "
        "ORDER BY id DESC LIMIT 1"), {"i": suscripcion_id}).first()


def test_put_extra_sube_suma_delta_audita_y_bajar_no_quita(escenario, cliente):
    ids = escenario["ids"]
    db = escenario["db"]
    sid = _insertar_suscripcion(db, ids["tenant"], ids["alumno"], ids["plan"],
                                totales=12, disponibles=10, extra=0)
    db.commit()

    # Sube 0 -> 4: 10 disponibles + 4 extra = 14 de inmediato.
    resp = cliente.put(f"{BASE_SUSCRIPCIONES}/{sid}",
                       json={"clases_extra_mes": 4},
                       headers=escenario["headers"])
    assert resp.status_code == 200, resp.text
    fila = _fila(db, sid)
    assert (fila.creditos_totales, fila.creditos_disponibles,
            fila.clases_extra_mes) == (12, 14, 4)

    audit = _ultima_auditoria(db, sid)
    assert audit.usuario_id == ids["admin"]
    assert audit.fecha is not None
    detalle = audit.detalle
    assert detalle["cambios"]["clases_extra_mes"] == {
        "antes": 0, "despues": 4}
    assert detalle["clases_extra_mes_cambio"] == {
        "antes": 0, "despues": 4, "clases_sumadas": 4}

    # Baja 4 -> 0: el alumno CONSERVA las 14 clases del ciclo actual.
    resp2 = cliente.put(f"{BASE_SUSCRIPCIONES}/{sid}",
                        json={"clases_extra_mes": 0},
                        headers=escenario["headers"])
    assert resp2.status_code == 200, resp2.text
    fila2 = _fila(db, sid)
    assert (fila2.creditos_disponibles, fila2.clases_extra_mes) == (14, 0)
    audit2 = _ultima_auditoria(db, sid)
    assert audit2.detalle["clases_extra_mes_cambio"] == {
        "antes": 4, "despues": 0, "clases_sumadas": 0}


def test_put_extra_valida_rango_y_plan_ilimitado(escenario, cliente):
    ids = escenario["ids"]
    db = escenario["db"]
    sid = _insertar_suscripcion(db, ids["tenant"], ids["alumno"], ids["plan"],
                                totales=12, disponibles=10, extra=0)
    db.commit()
    for invalido in (21, -1):
        resp = cliente.put(f"{BASE_SUSCRIPCIONES}/{sid}",
                           json={"clases_extra_mes": invalido},
                           headers=escenario["headers"])
        assert resp.status_code == 400, resp.text
    # Plan ilimitado: el extra no aplica (rechaza > 0).
    resp_ilim = cliente.put(f"{BASE_SUSCRIPCIONES}/{sid}",
                            json={"clases_extra_mes": 4,
                                  "plan_id": ids["plan_ilimitado"]},
                            headers=escenario["headers"])
    assert resp_ilim.status_code == 400, resp_ilim.text
    assert _fila(db, sid).clases_extra_mes == 0

    # Con extra cargado, pasar a un plan ilimitado lo resetea a 0.
    cliente.put(f"{BASE_SUSCRIPCIONES}/{sid}", json={"clases_extra_mes": 4},
                headers=escenario["headers"])
    resp_pasar = cliente.put(f"{BASE_SUSCRIPCIONES}/{sid}",
                             json={"plan_id": ids["plan_ilimitado"]},
                             headers=escenario["headers"])
    assert resp_pasar.status_code == 200, resp_pasar.text
    assert _fila(db, sid).clases_extra_mes == 0


def test_recarga_usa_cupo_efectivo_y_al_bajar_el_extra_carga_el_plan(
        escenario, db):
    ids = escenario["ids"]
    alumno2 = _insertar_usuario(
        db, ids["tenant"], "alumno", f"extra.a2.{escenario['sufijo']}@test.local")
    db.commit()
    sus_con_extra = _insertar_suscripcion(
        db, ids["tenant"], ids["alumno"], ids["plan"], totales=12,
        disponibles=3, extra=4, expiracion=EXPIRA3,
        proxima_recarga=PROX1, pendientes=2)
    sus_sin_extra = _insertar_suscripcion(
        db, ids["tenant"], alumno2, ids["plan"], totales=12,
        disponibles=3, extra=0, expiracion=EXPIRA3,
        proxima_recarga=PROX1, pendientes=2)
    db.commit()

    resultado = svc.recargar_planes_extendidos(db, ahora=AHORA1)
    assert resultado["recargadas"] == 2 and resultado["errores"] == 0
    fila_extra = _fila(db, sus_con_extra)
    fila_sin_extra = _fila(db, sus_sin_extra)
    assert fila_extra.creditos_disponibles == 16     # 12 + 4
    assert fila_extra.clases_extra_mes == 4
    assert fila_sin_extra.creditos_disponibles == 12  # sólo el plan

    audit = _ultima_auditoria(db, sus_con_extra)
    assert audit.detalle["accion"] == "recarga_ciclo"
    assert audit.detalle["clases_extra_mes"] == 4
    assert audit.detalle["despues"]["creditos_disponibles"] == 16


def test_suscripcion_nueva_nace_con_extra_cero(escenario, db):
    ids = escenario["ids"]
    # INSERT sin la columna: el server_default 0 de la migración 112 la completa.
    sid = _insertar_suscripcion(db, ids["tenant"], ids["alumno"], ids["plan"],
                                totales=12, disponibles=12, extra=None)
    db.commit()
    assert _fila(db, sid).clases_extra_mes == 0


