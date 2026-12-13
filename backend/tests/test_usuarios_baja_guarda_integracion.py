"""Guarda de la baja de usuarios: ni uno mismo ni otro admin (INTEGRACIÓN, TEST).

Fija el comportamiento REAL del endpoint `DELETE /api/v1/usuarios/{id}` contra la
rama TEST (sin Mercado Pago: los usuarios no tienen cobro automático):

  * un admin NO puede darse de baja a sí mismo (403) y sigue activo;
  * un admin NO puede dar de baja a OTRO admin (403) y ese admin sigue activo;
  * un alumno normal SÍ se da de baja (204, `estado='baja'`/`activo=False`).

Cada test usa un tenant FRESCO y limpia en orden de claves foráneas. No envía
correos: la baja no manda correo y EMAIL_MODO queda en `noop`.

    cd backend
    $env:ENVIRONMENT="test"; $env:EMAIL_MODO="noop"
    py -3.12 -m pytest tests/test_usuarios_baja_guarda_integracion.py -q
"""
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.security import create_access_token  # noqa: E402

BASE = "/api/v1/usuarios"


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


def _ins_usuario(db, tenant_id, rol, correo):
    return db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, es_prueba, created_at)
        VALUES (:t, NULL, :nom, :c, 'x', :rol, true, 'activo', false, now())
        RETURNING id"""),
        {"t": tenant_id, "nom": f"U {correo}", "c": correo, "rol": rol}).scalar()


def _token(usuario_id, tenant_id, rol, correo):
    return {"Authorization": "Bearer " + create_access_token({
        "usuario_id": usuario_id, "tenant_id": tenant_id,
        "rol": rol, "correo": correo})}


def _estado(db, usuario_id):
    db.rollback()
    fila = db.execute(text(
        "SELECT estado, activo FROM usuarios WHERE id = :u"),
        {"u": usuario_id}).first()
    return {"estado": fila.estado, "activo": bool(fila.activo)}


def _borrar_tenant(db, tenant_id):
    for sql in (
        "DELETE FROM auditoria WHERE tenant_id = :t",
        "DELETE FROM usuarios WHERE tenant_id = :t",
        "DELETE FROM tenants WHERE id = :t",
    ):
        try:
            db.execute(text(sql), {"t": tenant_id})
        except Exception:
            db.rollback()
    db.commit()


@pytest.fixture()
def box(db):
    """Tenant con DOS admins y UN alumno, con sus tokens."""
    suf = uuid.uuid4().hex[:8]
    tenant = _ins_tenant(db, f"G{suf}")
    correos = {"admin": f"adm.{suf}@t.local", "admin2": f"adm2.{suf}@t.local",
               "alumno": f"al.{suf}@t.local"}
    ids = {
        "admin": _ins_usuario(db, tenant, "administrador", correos["admin"]),
        "admin2": _ins_usuario(db, tenant, "administrador", correos["admin2"]),
        "alumno": _ins_usuario(db, tenant, "alumno", correos["alumno"]),
    }
    db.commit()
    yield {
        "tenant": tenant,
        "ids": ids,
        "headers": _token(ids["admin"], tenant, "administrador",
                          correos["admin"]),
    }
    _borrar_tenant(db, tenant)



def test_admin_no_puede_darse_de_baja_a_si_mismo(cliente, db, box):
    admin_id = box["ids"]["admin"]
    respuesta = cliente.delete(f"{BASE}/{admin_id}", headers=box["headers"])

    assert respuesta.status_code == 403, respuesta.text
    assert respuesta.json()["detail"] == "No puedes darte de baja a ti mismo."
    assert _estado(db, admin_id) == {"estado": "activo", "activo": True}


def test_admin_no_puede_dar_de_baja_a_otro_admin(cliente, db, box):
    otro_admin = box["ids"]["admin2"]
    respuesta = cliente.delete(f"{BASE}/{otro_admin}", headers=box["headers"])

    assert respuesta.status_code == 403, respuesta.text
    assert respuesta.json()["detail"] == \
        "Un administrador no se da de baja desde esta pantalla."
    assert _estado(db, otro_admin) == {"estado": "activo", "activo": True}


def test_admin_si_puede_dar_de_baja_a_un_alumno(cliente, db, box):
    alumno = box["ids"]["alumno"]
    respuesta = cliente.delete(f"{BASE}/{alumno}", headers=box["headers"])

    assert respuesta.status_code == 204, respuesta.text
    estado = _estado(db, alumno)
    assert estado == {"estado": "baja", "activo": False}
