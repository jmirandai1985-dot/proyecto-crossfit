"""Rechazar un certificado CANCELA el cobro automático de estudiante (DINERO).

INTEGRACIÓN contra la rama TEST (la fixture `db` falla cerrado). Mercado Pago se
mockea SIEMPRE (`mp.cancelar_preapproval`): el test comprueba *a quién* se le pide
la cancelación, y que un fallo de MP deja el certificado como estaba.

  * regla F: rechazar = cancelar el cobro automático del alumno en MP, y sólo el de
    los planes que PIDEN certificado (un plan normal no se toca);
  * si MP falla (502) el certificado sigue `pendiente`: nada cambió.

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_certificado_rechazo_cancela_mp.py -q --noconftest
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
from app.services import mercadopago_cliente as mp                # noqa: E402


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
    """Box con: plan de estudiante, plan normal, alumno, admin y el certificado."""
    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}{uuid.uuid4().hex[:4]}"
    datos = {"sufijo": sufijo}
    datos["tenant"] = db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :pub, true, now()) RETURNING id"""),
        {"n": f"Box CertMP {sufijo}", "s": f"box-certmp-{sufijo}".lower(),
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
         "nom": f"Alumno CertMP {sufijo}", "c": f"certmp.{sufijo}@test.local"}).scalar()
    datos["admin"] = db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, created_at)
        VALUES (:t, :r, :nom, :c, 'x', 'administrador', true, 'activo', now())
        RETURNING id"""),
        {"t": datos["tenant"], "r": _rut_valido(),
         "nom": f"Admin CertMP {sufijo}", "c": f"admincertmp.{sufijo}@test.local"}).scalar()
    # La solicitud CON certificado PENDIENTE que el admin va a rechazar.
    datos["solicitud"] = db.execute(text("""
        INSERT INTO solicitudes_planes (tenant_id, alumno_id, plan_id, estado,
                                        certificado_estudiante_url,
                                        certificado_estado, certificado_subido_en,
                                        created_at)
        VALUES (:t, :a, :p, 'pending', 'https://files.test/certificado.pdf',
                'pendiente', :subido, :subido) RETURNING id"""),
        {"t": datos["tenant"], "a": datos["alumno"], "p": datos["plan_estudiante"],
         "subido": datetime.now(timezone.utc) - timedelta(hours=5)}).scalar()
    db.commit()

    yield datos

    db.rollback()
    for sql in (
        "DELETE FROM notificaciones WHERE alumno_id IN "
        "(SELECT id FROM usuarios WHERE tenant_id = :t)",
        "DELETE FROM pagos WHERE tenant_id = :t",
        "DELETE FROM solicitudes_planes WHERE tenant_id = :t",
        "DELETE FROM suscripciones WHERE tenant_id = :t",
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


def _admin(escenario, rol="administrador") -> dict:
    return {"usuario_id": escenario["admin"], "tenant_id": escenario["tenant"],
            "rol": rol}


def _suscripcion(db, escenario, plan_id, preapproval_id, *, estado="activo"):
    return db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion, mp_preapproval_id)
        VALUES (:t, :u, :p, :estado, 8, 8, now() - interval '5 days',
                now() + interval '25 days', :mp) RETURNING id"""),
        {"t": escenario["tenant"], "u": escenario["alumno"], "p": plan_id,
         "estado": estado, "mp": preapproval_id}).scalar()


def _estado_certificado(db, solicitud_id):
    db.rollback()
    return db.execute(text(
        "SELECT certificado_estado, certificado_revisado_por "
        "FROM solicitudes_planes WHERE id = :i"), {"i": solicitud_id}).first()


@pytest.fixture
def mp_mock(monkeypatch):
    llamadas = []

    def _cancelar(preapproval_id):
        llamadas.append(preapproval_id)
        return {"id": preapproval_id, "status": "cancelled"}

    monkeypatch.setattr(mp, "cancelar_preapproval", _cancelar)
    monkeypatch.setattr(api_solicitudes, "registrar_auditoria", lambda db, **k: None)
    return llamadas


@pytest.fixture
def reset_certificado(db, escenario):
    """Deja el certificado `pendiente` antes de cada test y limpia las suscripciones."""
    db.execute(text("DELETE FROM suscripciones WHERE tenant_id = :t"),
               {"t": escenario["tenant"]})
    db.execute(text("""
        UPDATE solicitudes_planes
           SET certificado_estado = 'pendiente', certificado_revisado_en = NULL,
               certificado_revisado_por = NULL
         WHERE id = :i"""), {"i": escenario["solicitud"]})
    db.commit()
    return None


def _rechazar(db, escenario):
    return api_solicitudes.rechazar_certificado.__wrapped__(
        None, escenario["solicitud"], db, _admin(escenario))


# ── Regla F ────────────────────────────────────────────────────────────────
def test_rechazar_cancela_solo_el_cobro_automatico_de_estudiante(
        db, escenario, reset_certificado, mp_mock):
    _suscripcion(db, escenario, escenario["plan_estudiante"], "preap-estudiante")
    # Cobro automático de un plan NORMAL: NO se cancela.
    _suscripcion(db, escenario, escenario["plan_normal"], "preap-normal")
    db.commit()

    resultado = _rechazar(db, escenario)

    assert mp_mock == ["preap-estudiante"], (
        "sólo se cancela el cobro automático de un plan de ESTUDIANTE")
    assert resultado["status"] == "rechazado"
    certificado = _estado_certificado(db, escenario["solicitud"])
    assert certificado.certificado_estado == "rechazado"
    assert certificado.certificado_revisado_por == escenario["admin"]
    # El mes ya pagado no se devuelve: la suscripción sigue en pie.
    filas = db.execute(text(
        "SELECT count(*) FROM suscripciones WHERE tenant_id = :t"),
        {"t": escenario["tenant"]}).scalar()
    assert filas == 2, "cancelar el cobro automático no borra la suscripción"


def test_sin_cobro_automatico_no_se_llama_a_mp(db, escenario, reset_certificado,
                                               mp_mock):
    resultado = _rechazar(db, escenario)

    assert mp_mock == []
    assert resultado["cobros_cancelados"] == []
    assert _estado_certificado(
        db, escenario["solicitud"]).certificado_estado == "rechazado"


def test_si_mp_falla_el_certificado_no_se_rechaza(db, escenario, reset_certificado,
                                                  monkeypatch):
    def _explota(preapproval_id):  # pragma: no cover - se llama y falla
        raise mp.ErrorMercadoPago("502 simulado")

    monkeypatch.setattr(mp, "cancelar_preapproval", _explota)
    monkeypatch.setattr(api_solicitudes, "registrar_auditoria", lambda db, **k: None)
    _suscripcion(db, escenario, escenario["plan_estudiante"], "preap-estudiante")
    db.commit()

    with pytest.raises(HTTPException) as error:
        _rechazar(db, escenario)

    assert error.value.status_code == 502
    certificado = _estado_certificado(db, escenario["solicitud"])
    assert certificado.certificado_estado == "pendiente", (
        "sin el OK de MP el certificado queda como estaba")
    assert certificado.certificado_revisado_por is None


def test_un_cobro_automatico_cancelado_en_mp_no_se_vuelve_a_cancelar(
        db, escenario, reset_certificado, mp_mock):
    """`mp_estado='cancelled'` con estado `activo`: sigue siendo un cobro vivo.

    La regla es por ESTADO de la suscripción (activo/vencido/pendiente) y por el
    plan que pide certificado; lo que diga `mp_estado` lo confirma el webhook.
    """
    _suscripcion(db, escenario, escenario["plan_estudiante"], "preap-viejo",
                 estado="vencido")
    db.commit()

    _rechazar(db, escenario)

    assert mp_mock == ["preap-viejo"]
