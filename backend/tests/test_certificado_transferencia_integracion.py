"""Transferencia de un plan de ESTUDIANTE: la regla del certificado también aplica.

INTEGRACIÓN contra la rama TEST (la fixture `db` falla cerrado). Mercado Pago no se
toca en este flujo (transferencia = comprobante + revisión del admin), así que no hay
ninguna llamada de red: sólo base de datos y la regla pura.

  * pendiente VENCIDA (> 48 h)  → 403 y NO se crea la solicitud
  * RECHAZADO                   → 403 y NO se crea la solicitud
  * APROBADO / dentro de plazo  → se crea (200) como siempre
  * plan NORMAL con certificado rechazado → se crea (regla E: sólo planes de estudiante)

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_certificado_transferencia_integracion.py -q --noconftest
"""
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import solicitudes_planes as api_solicitudes      # noqa: E402
from app.schemas.solicitud import SolicitudPlanCreate             # noqa: E402
from app.services import certificado_estudiante as reglas          # noqa: E402


@pytest.fixture(scope="module")
def db():
    from app.core.config import is_test_db_url, settings
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad")
    sesion = SessionLocal()
    yield sesion
    sesion.close()


def _rut_valido() -> str:
    cuerpo = str(10_000_000 + uuid.uuid4().int % 90_000_000)
    suma, multiplo = 0, 2
    for digito in reversed(cuerpo):
        suma += int(digito) * multiplo
        multiplo = 2 if multiplo == 7 else multiplo + 1
    resto = 11 - suma % 11
    dv = "0" if resto == 11 else ("K" if resto == 10 else str(resto))
    return f"{cuerpo}-{dv}"


@pytest.fixture
def escenario(db):
    """Box propio con un plan de estudiante, un plan normal y un alumno."""
    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}{uuid.uuid4().hex[:4]}"
    datos = {"sufijo": sufijo}
    datos["tenant"] = db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :pub, true, now()) RETURNING id"""),
        {"n": f"Box Transf {sufijo}", "s": f"box-transf-{sufijo}".lower(),
         "pub": str(uuid.uuid4())}).scalar()
    for clave, requiere, nombre in (("plan_estudiante", True, "Plan Estudiante"),
                                    ("plan_normal", False, "Plan Normal")):
        datos[clave] = db.execute(text("""
            INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                                duracion_dias, activo, es_comercial,
                                requiere_certificado_estudiante)
            VALUES (:t, :n, 8, false, 30000, 30, true, true, :req) RETURNING id"""),
            {"t": datos["tenant"], "n": f"{nombre} {sufijo}", "req": requiere}).scalar()
    datos["alumno"] = db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, created_at)
        VALUES (:t, :r, :nom, :c, 'x', 'alumno', true, 'activo', now())
        RETURNING id"""),
        {"t": datos["tenant"], "r": _rut_valido(),
         "nom": f"Alumno Transf {sufijo}", "c": f"transf.{sufijo}@test.local"}).scalar()
    db.commit()

    yield datos

    db.rollback()
    for sql in (
        "DELETE FROM notificaciones WHERE alumno_id IN "
        "(SELECT id FROM usuarios WHERE tenant_id = :t)",
        "DELETE FROM solicitudes_planes WHERE tenant_id = :t",
        "DELETE FROM pagos WHERE tenant_id = :t",
        "DELETE FROM usuarios WHERE tenant_id = :t",
        "DELETE FROM planes WHERE tenant_id = :t",
        "DELETE FROM tenants WHERE id = :t",
    ):
        try:
            db.execute(text(sql), {"t": datos["tenant"]})
            db.commit()
        except Exception as error:  # pragma: no cover
            db.rollback()
            print(f"\n[WARN] limpieza: {error}")


# ── Helpers ─────────────────────────────────────────────────────────────────
def _alumno(escenario) -> dict:
    return {"usuario_id": escenario["alumno"], "tenant_id": escenario["tenant"],
            "rol": "alumno"}


def _limpiar(db, escenario):
    """Sin solicitudes del alumno: el guard bloquea una segunda `pending`."""
    db.execute(text("DELETE FROM solicitudes_planes WHERE tenant_id = :t "
                    "AND alumno_id = :a"),
               {"t": escenario["tenant"], "a": escenario["alumno"]})
    db.commit()


def _certificado(db, escenario, *, estado, horas):
    """Deja UN certificado como último del alumno, subido hace `horas`."""
    subido = datetime.now(timezone.utc) - timedelta(hours=horas)
    db.execute(text("""
        INSERT INTO solicitudes_planes (tenant_id, alumno_id, plan_id, estado,
                                        certificado_estudiante_url,
                                        certificado_estado, certificado_subido_en,
                                        created_at)
        VALUES (:t, :a, :p, 'approved', 'https://files.test/certificado.pdf',
                :estado, :subido, :subido)"""),
        {"t": escenario["tenant"], "a": escenario["alumno"],
         "p": escenario["plan_estudiante"], "estado": estado, "subido": subido})
    db.commit()


def _solicitudes(db, escenario) -> int:
    db.rollback()
    return db.execute(text(
        "SELECT count(*) FROM solicitudes_planes WHERE tenant_id = :t "
        "AND alumno_id = :a AND estado = 'pending'"),
        {"t": escenario["tenant"], "a": escenario["alumno"]}).scalar()


@pytest.fixture
def sin_avisos(monkeypatch):
    """El aviso al admin no aporta a este test (y no debe romperlo)."""
    monkeypatch.setattr(api_solicitudes, "notificar_admins_del_tenant",
                        lambda *a, **k: 1)


def _solicitar(db, escenario, plan_id, *, con_certificado=True):
    data = SolicitudPlanCreate(
        tenant_id=escenario["tenant"], alumno_id=escenario["alumno"],
        plan_id=plan_id,
        voucher_url="https://files.test/voucher.pdf",
        certificado_estudiante_url=(
            "https://files.test/certificado.pdf" if con_certificado else None))
    return api_solicitudes.solicitar_plan.__wrapped__(
        None, data, db, _alumno(escenario))


# ── Regla D en la transferencia ────────────────────────────────────────────
def test_pendiente_vencida_bloquea_y_no_crea_la_solicitud(db, escenario, sin_avisos):
    _limpiar(db, escenario)
    _certificado(db, escenario, estado=reglas.PENDIENTE, horas=72)

    with pytest.raises(HTTPException) as error:
        _solicitar(db, escenario, escenario["plan_estudiante"])

    assert error.value.status_code == 403
    assert "48 horas" in error.value.detail
    assert _solicitudes(db, escenario) == 0, "no se crea ninguna solicitud"


def test_certificado_rechazado_bloquea_y_no_crea_la_solicitud(db, escenario,
                                                              sin_avisos):
    _limpiar(db, escenario)
    _certificado(db, escenario, estado=reglas.RECHAZADO, horas=2)

    with pytest.raises(HTTPException) as error:
        _solicitar(db, escenario, escenario["plan_estudiante"])

    assert error.value.status_code == 403
    assert "no fue aprobado" in error.value.detail
    assert _solicitudes(db, escenario) == 0


def test_certificado_aprobado_permite_la_transferencia(db, escenario, sin_avisos):
    _limpiar(db, escenario)
    _certificado(db, escenario, estado=reglas.APROBADO, horas=100)

    respuesta = _solicitar(db, escenario, escenario["plan_estudiante"])

    assert respuesta["status"] == "pending"
    assert _solicitudes(db, escenario) == 1
    # La solicitud nueva arranca su propio certificado pendiente de revisión.
    db.rollback()
    fila = db.execute(text(
        "SELECT certificado_estado FROM solicitudes_planes WHERE id = :i"),
        {"i": respuesta["id"]}).first()
    assert fila.certificado_estado == reglas.PENDIENTE


def test_pendiente_dentro_del_plazo_permite_la_transferencia(db, escenario,
                                                             sin_avisos):
    _limpiar(db, escenario)
    _certificado(db, escenario, estado=reglas.PENDIENTE, horas=5)

    respuesta = _solicitar(db, escenario, escenario["plan_estudiante"])

    assert respuesta["status"] == "pending"
    assert _solicitudes(db, escenario) == 1


def test_primera_compra_sin_certificado_previo_permite(db, escenario, sin_avisos):
    _limpiar(db, escenario)

    respuesta = _solicitar(db, escenario, escenario["plan_estudiante"])

    assert respuesta["status"] == "pending"
    assert _solicitudes(db, escenario) == 1


def test_plan_normal_sigue_igual_con_certificado_rechazado(db, escenario, sin_avisos):
    """Regla E: el plan normal no mira el certificado."""
    _limpiar(db, escenario)
    _certificado(db, escenario, estado=reglas.RECHAZADO, horas=2)

    respuesta = _solicitar(db, escenario, escenario["plan_normal"])

    assert respuesta["status"] == "pending"
    assert _solicitudes(db, escenario) == 1
