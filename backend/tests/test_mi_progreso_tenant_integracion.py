"""`GET /referidos/mi-progreso` — aislamiento entre boxes. INTEGRACIÓN (TEST).

NO se corre en esta rama: lo ejecuta Jebbus en una ventana aparte.

Regla que fija:
  * el alumno ve la escalera y el `porcentaje_descuento_invitador` de SU box
    (el `tenant_id` sale del token), nunca los de otro tenant;
  * la respuesta sólo suma los dos campos de lectura de la configuración
    (`programa_activo` y `porcentaje_descuento_invitador`): nada más;
  * sin plan vigente el ciclo es `None` y el mensaje lo explica, pero la
    escalera y el % del box igual viajan (la pantalla los muestra).

Cada test crea boxes FRESCOS y los borra en orden de claves foráneas.

    cd backend
    $env:ENVIRONMENT="test"; $env:EMAIL_MODO="noop"
    py -3.12 -m pytest tests/test_mi_progreso_tenant_integracion.py -q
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

BASE = "/api/v1/referidos/mi-progreso"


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


def _ins_usuario(db, tenant_id, correo):
    return db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, es_prueba, created_at)
        VALUES (:t, NULL, :nom, :c, 'x', 'alumno', true, 'activo', false, now())
        RETURNING id"""),
        {"t": tenant_id, "nom": f"U {correo}", "c": correo}).scalar()


def _ins_config(db, tenant_id, *, porcentaje_invitador, activo=True):
    db.execute(text("""
        INSERT INTO configuracion_referidos (tenant_id,
               porcentaje_descuento_invitado, porcentaje_descuento_invitador,
               activo, motor_premios)
        VALUES (:t, 10, :p, :a, 'tramos')"""),
        {"t": tenant_id, "p": porcentaje_invitador, "a": activo})


def _ins_tramo(db, tenant_id, *, umbral, tipo, valor=None):
    db.execute(text(
        "INSERT INTO tramos_referido (tenant_id, umbral_referidos, "
        "tipo_premio, valor_premio, activo) "
        "VALUES (:t, :u, :tipo, :val, true)"),
        {"t": tenant_id, "u": umbral, "tipo": tipo, "val": valor})


def _token(usuario_id, tenant_id, correo):
    return {"Authorization": "Bearer " + create_access_token({
        "usuario_id": usuario_id, "tenant_id": tenant_id,
        "rol": "alumno", "correo": correo})}


def _borrar_tenant(db, tenant_id):
    sub = "(SELECT id FROM usuarios WHERE tenant_id = :t)"
    pasos = [
        "DELETE FROM creditos_referido WHERE tenant_id = :t",
        "DELETE FROM premios_tramo_ciclo WHERE tenant_id = :t",
        f"DELETE FROM referidos_aplicados WHERE usuario_invitador_id IN {sub} "
        f"OR usuario_invitado_id IN {sub}",
        f"DELETE FROM codigos_referido WHERE usuario_id IN {sub}",
        "DELETE FROM tramos_referido WHERE tenant_id = :t",
        "DELETE FROM configuracion_referidos WHERE tenant_id = :t",
        "DELETE FROM suscripciones WHERE tenant_id = :t",
        "DELETE FROM planes WHERE tenant_id = :t",
        f"DELETE FROM notificaciones WHERE alumno_id IN {sub}",
        f"DELETE FROM notificaciones_enviadas WHERE alumno_id IN {sub}",
        "DELETE FROM auditoria WHERE tenant_id = :t",
        "DELETE FROM usuarios WHERE tenant_id = :t",
    ]
    for sql in pasos:
        try:
            db.execute(text(sql), {"t": tenant_id})
        except Exception:
            db.rollback()
    try:
        db.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": tenant_id})
    except Exception:
        db.rollback()
    db.commit()


@pytest.fixture
def boxes(db):
    """Crea boxes con (porcentaje, umbral, tipo) propios y los limpia al final."""
    creados = []

    def crear(*, porcentaje_invitador, umbral, tipo, valor=None, activo=True):
        suf = uuid.uuid4().hex[:8]
        tenant = _ins_tenant(db, f"P{suf}")
        correo = f"al.{suf}@t.local"
        alumno = _ins_usuario(db, tenant, correo)
        _ins_config(db, tenant, porcentaje_invitador=porcentaje_invitador,
                    activo=activo)
        _ins_tramo(db, tenant, umbral=umbral, tipo=tipo, valor=valor)
        db.commit()
        datos = {"tenant": tenant, "alumno": alumno,
                 "headers": _token(alumno, tenant, correo)}
        creados.append(tenant)
        return datos

    yield crear
    db.rollback()
    for tenant in creados:
        _borrar_tenant(db, tenant)


def test_cada_alumno_ve_solo_su_box(db, cliente, boxes):
    box_a = boxes(porcentaje_invitador=11, umbral=2, tipo="mes_gratis")
    box_b = boxes(porcentaje_invitador=44, umbral=7, tipo="dias_gratis",
                  valor=10)

    respuesta_a = cliente.get(BASE, headers=box_a["headers"])
    assert respuesta_a.status_code == 200, respuesta_a.text
    datos_a = respuesta_a.json()

    assert datos_a["programa_activo"] is True
    assert datos_a["porcentaje_descuento_invitador"] == 11.0
    assert [t["umbral_referidos"] for t in datos_a["escalera"]] == [2]
    assert datos_a["escalera"][0]["premio_texto"] == "1 mes gratis (30 días)"
    assert 7 not in [t["umbral_referidos"] for t in datos_a["escalera"]]
    # Sin plan vigente: no se inventa un ciclo, pero la escalera igual viaja.
    assert datos_a["ciclo"] is None
    assert datos_a["mensaje"]
    assert datos_a["referidos_convertidos"] == 0

    respuesta_b = cliente.get(BASE, headers=box_b["headers"])
    assert respuesta_b.status_code == 200, respuesta_b.text
    datos_b = respuesta_b.json()

    assert datos_b["programa_activo"] is True
    assert datos_b["porcentaje_descuento_invitador"] == 44.0
    assert [t["umbral_referidos"] for t in datos_b["escalera"]] == [7]
    assert datos_b["escalera"][0]["premio_texto"] == "10 días gratis"
    assert 2 not in [t["umbral_referidos"] for t in datos_b["escalera"]]
    assert datos_b["porcentaje_descuento_invitador"] != \
        datos_a["porcentaje_descuento_invitador"]


def test_programa_apagado_viaja_como_false_y_no_esconde_la_escalera(
        db, cliente, boxes):
    box = boxes(porcentaje_invitador=25, umbral=3, tipo="mes_gratis",
                activo=False)
    respuesta = cliente.get(BASE, headers=box["headers"])
    assert respuesta.status_code == 200, respuesta.text
    datos = respuesta.json()
    assert datos["programa_activo"] is False
    assert datos["porcentaje_descuento_invitador"] == 25.0
    assert [t["umbral_referidos"] for t in datos["escalera"]] == [3]
