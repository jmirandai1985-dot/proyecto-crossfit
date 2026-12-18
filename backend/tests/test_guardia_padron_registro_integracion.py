"""Integración: guardia del padrón en el registro público de alumno nuevo.

`POST /api/v1/alumnos/registro/alumno-nuevo` es un endpoint PÚBLICO que regala una
clase de prueba. Esta guardia evita que alguien que YA está en `candidatos_boxmagic`
se registre como alumno nuevo:

  * correo del registro (normalizado, con regla Gmail de puntos y `+alias`) que
    coincide con un candidato no `Completado` del mismo tenant -> 409, sin crear
    usuario ni plan Prueba (aunque venga con `token_invitacion`);
  * correo distinto pero nombre con coincidencia fuerte -> 201 y aviso al admin
    en la campana ("Posible alumno del padrón: revisar").

Se escribe y se BORRA en TEST (nunca PROD): el escenario crea un tenant propio con
valores únicos (uuid) y el teardown usa `tests/limpieza_test.borrar_tenant`.

    cd backend && ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest \
        tests/test_guardia_padron_registro_integracion.py -q -rfE --tb=short --noconftest
"""
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.config import settings  # noqa: E402
from app.services.guardia_padron import (  # noqa: E402
    MENSAJE_BLOQUEO_ACTIVACION, MENSAJE_BLOQUEO_RECUPERACION,
)
from tests.limpieza_test import borrar_tenant  # noqa: E402

RUTA_REGISTRO = "/api/v1/alumnos/registro/alumno-nuevo"


@pytest.fixture(scope="module")
def db():
    """Sesión contra la MISMA rama TEST que ve la API (falla cerrado)."""
    from app.core.config import is_test_db_url
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad "
                    "(define ENVIRONMENT=test / revisa .env.test)")
    sesion = SessionLocal()
    yield sesion
    sesion.close()


@pytest.fixture(scope="module")
def cliente():
    """TestClient del app real (sin servidor y sin correr el lifespan)."""
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


@pytest.fixture(autouse=True)
def _sin_rate_limit():
    """El límite de registro es 5/hora por IP y el TestClient comparte IP."""
    from app.core.rate_limit import limiter
    previo = getattr(limiter, "enabled", True)
    limiter.enabled = False
    yield
    limiter.enabled = previo


def _rut_valido() -> str:
    """RUT chileno válido y único (módulo 11), sin depender de datos de TEST."""
    cuerpo = str(10_000_000 + uuid.uuid4().int % 90_000_000)
    suma, multiplo = 0, 2
    for digito in reversed(cuerpo):
        suma += int(digito) * multiplo
        multiplo = 2 if multiplo == 7 else multiplo + 1
    resto = 11 - suma % 11
    dv = "0" if resto == 11 else "K" if resto == 10 else str(resto)
    return f"{cuerpo}-{dv}"


def _payload(tenant_id: int, correo: str, nombre: str, **extra) -> dict:
    base = {
        "nombre": nombre,
        "correo": correo,
        "rut": _rut_valido(),
        "tenant_id": tenant_id,
        "sexo": "M",
        "peso": 70,
        "estatura": 175,
        "telefono": "+56 9 1234 5678",
        "fecha_nacimiento": "1995-05-20",
        "acepta_tyc": True,
        "acepta_salud": True,
    }
    base.update(extra)
    return base


@pytest.fixture
def escenario(db):
    """Tenant propio (con un admin activo) y limpieza por `borrar_tenant`."""
    sufijo = uuid.uuid4().hex[:10]
    try:
        tenant_id = db.execute(text("""
            INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
            VALUES (:n, :s, :p, true, now()) RETURNING id"""),
            {"n": f"Box guardia {sufijo}", "s": f"guarda-{sufijo}".lower(),
             "p": str(uuid.uuid4())}).scalar()
        admin_id = db.execute(text("""
            INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash,
                                  rol, activo, estado, created_at)
            VALUES (:t, :r, :nom, :c, 'x', 'administrador', true, 'activo', now())
            RETURNING id"""),
            {"t": tenant_id, "r": f"adm{sufijo[:8]}", "nom": "Admin Guardia",
             "c": f"admin.{sufijo}@guardia-test.com"}).scalar()
        db.commit()
    except Exception:
        db.rollback()
        raise
    yield {"tenant_id": int(tenant_id), "admin_id": int(admin_id),
           "sufijo": sufijo, "db": db}
    borrar_tenant(db, int(tenant_id))


def _insertar_candidato(db, tenant_id, nombre, correo, *, estado="Activo",
                        grupo="activacion") -> int:
    candidato_id = db.execute(text("""
        INSERT INTO candidatos_boxmagic (tenant_id, nombre, correo,
                                         estado_boxmagic, grupo)
        VALUES (:t, :n, :c, :e, :g) RETURNING id"""),
        {"t": tenant_id, "n": nombre, "c": correo, "e": estado,
         "g": grupo}).scalar()
    db.commit()
    return int(candidato_id)


def test_bloquea_por_correo_gmail_con_punto_y_no_crea_usuario(cliente, escenario):
    """Caso real: padrón `jav.xx@gmail.com`, registro `javxx@gmail.com` -> 409.

    Incluye un `token_invitacion`: el token NO exime del bloqueo. No debe crearse
    usuario ni el plan "Prueba" del tenant.
    """
    db, tid, suf = escenario["db"], escenario["tenant_id"], escenario["sufijo"]
    correo_padron = f"jav.{suf}@gmail.com"
    correo_registro = f"jav{suf}@gmail.com"
    _insertar_candidato(db, tid, "Javier Purrán", correo_padron,
                        estado="Activo", grupo="activacion")

    resp = cliente.post(RUTA_REGISTRO, json=_payload(
        tid, correo_registro, "Otro Nombre Distinto",
        token_invitacion=f"token-{suf}"))

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == MENSAJE_BLOQUEO_ACTIVACION
    assert "Javier" not in resp.text and correo_padron not in resp.text

    usuarios = db.execute(text(
        "SELECT count(*) FROM usuarios WHERE tenant_id = :t "
        "AND lower(correo) IN (:a, :b)"),
        {"t": tid, "a": correo_padron, "b": correo_registro}).scalar()
    assert usuarios == 0, "el registro bloqueado no debe crear usuario"
    planes = db.execute(text(
        "SELECT count(*) FROM planes WHERE tenant_id = :t"), {"t": tid}).scalar()
    assert planes == 0, "la guardia corre antes de crear el plan Prueba"


def test_bloquea_candidato_de_recuperacion_con_su_mensaje(cliente, escenario):
    db, tid, suf = escenario["db"], escenario["tenant_id"], escenario["sufijo"]
    correo = f"vuelve.{suf}@recuperacion-test.com"
    _insertar_candidato(db, tid, "Alumna Antigua", correo,
                        estado="Inactivo", grupo="recuperacion")

    resp = cliente.post(RUTA_REGISTRO, json=_payload(
        tid, correo.upper(), "Alumna Nueva"))

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == MENSAJE_BLOQUEO_RECUPERACION
    assert "Alumna Antigua" not in resp.text
    usuarios = db.execute(text(
        "SELECT count(*) FROM usuarios WHERE tenant_id = :t "
        "AND lower(correo) = :c"), {"t": tid, "c": correo}).scalar()
    assert usuarios == 0


def test_permite_por_nombre_fuerte_y_avisa_al_admin(cliente, escenario):
    db, tid, suf = escenario["db"], escenario["tenant_id"], escenario["sufijo"]
    nombre_candidato = "José Luis Tapia Figueroa"
    correo_candidato = f"padron.{suf}@test.cl"
    _insertar_candidato(db, tid, nombre_candidato, correo_candidato)

    correo_registro = f"nuevo.{suf}@registro-test.com"
    resp = cliente.post(RUTA_REGISTRO, json=_payload(
        tid, correo_registro, "Jose Luis"))

    assert resp.status_code == 201, resp.text
    usuario = db.execute(text(
        "SELECT id, nombre FROM usuarios WHERE tenant_id = :t AND correo = :c"),
        {"t": tid, "c": correo_registro}).first()
    assert usuario is not None, "el registro por nombre sí crea la cuenta"
    assert usuario.nombre == "Jose Luis"

    avisos = db.execute(text(
        "SELECT mensaje FROM notificaciones "
        "WHERE alumno_id = :a AND tipo = 'alumno_nuevo' ORDER BY id"),
        {"a": escenario["admin_id"]}).all()
    mensajes = [fila.mensaje for fila in avisos]
    aviso_padron = [m for m in mensajes if "Posible alumno del padrón: revisar" in m]
    assert aviso_padron, (
        "debe quedar el aviso de posible alumno del padrón para el admin")
    assert correo_registro in aviso_padron[0]
    assert "Jose Luis" in aviso_padron[0]
    assert nombre_candidato in aviso_padron[0]
    assert correo_candidato in aviso_padron[0]

