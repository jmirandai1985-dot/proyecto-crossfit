"""Compra de un plan de ESTUDIANTE y revisión del certificado (DINERO, TEST).

INTEGRACIÓN contra la rama TEST (la fixture `db` falla cerrado). Mercado Pago se
mockea SIEMPRE: se sustituyen `services.pagos.crear_pago_membresia` y
`services.suscripciones_mp.crear_suscripcion_mp` en el namespace del endpoint, así
que **ninguna** llamada sale a la red — y cuando la compra está bloqueada se
comprueba que ni siquiera se llega a esas funciones (no se crea autorización).

Cubre la regla D y C de la especificación:

  * primera vez (sin certificado)            → permitida
  * pendiente con ≤ 48 h                     → permitida
  * pendiente con > 48 h                     → 403, sin tocar MP
  * rechazado                                → 403, sin tocar MP
  * aprobado                                 → permitida
  * plan NORMAL con certificado rechazado    → permitida (la regla es sólo de
                                               planes de estudiante)
  * POST /pagos/suscripcion con pendiente    → 403 (nunca crea la autorización)
  * POST /pagos/solicitar con certificado    → sale `pendiente` + aviso al admin

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_certificado_compra_integracion.py -q --noconftest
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

from app.api.v1 import pagos as api_pagos                          # noqa: E402
from app.api.v1 import solicitudes_planes as api_solicitudes      # noqa: E402
from app.schemas.pago import PagoMembresiaRequest, SuscripcionMpRequest  # noqa: E402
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
    """Box propio: plan de estudiante, plan normal, alumno y admin."""
    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}{uuid.uuid4().hex[:4]}"
    datos = {"sufijo": sufijo, "tenant": None, "plan_estudiante": None,
             "plan_normal": None, "alumno": None, "admin": None}
    datos["tenant"] = db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :pub, true, now()) RETURNING id"""),
        {"n": f"Box Cert {sufijo}", "s": f"box-cert-{sufijo}".lower(),
         "pub": str(uuid.uuid4())}).scalar()
    for clave, requiere, nombre in (
            ("plan_estudiante", True, "Plan Estudiante"),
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
         "nom": f"Alumno Cert {sufijo}", "c": f"cert.{sufijo}@test.local"}).scalar()
    datos["admin"] = db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, created_at)
        VALUES (:t, :r, :nom, :c, 'x', 'administrador', true, 'activo', now())
        RETURNING id"""),
        {"t": datos["tenant"], "r": _rut_valido(),
         "nom": f"Admin Cert {sufijo}", "c": f"admincert.{sufijo}@test.local"}).scalar()
    db.commit()

    yield datos

    db.rollback()
    for sql in (
        "DELETE FROM notificaciones WHERE alumno_id IN "
        "(SELECT id FROM usuarios WHERE tenant_id = :t)",
        "DELETE FROM notificaciones_enviadas WHERE alumno_id IN "
        "(SELECT id FROM usuarios WHERE tenant_id = :t)",
        "DELETE FROM pagos WHERE tenant_id = :t",
        "DELETE FROM solicitudes_planes WHERE tenant_id = :t",
        "DELETE FROM suscripciones WHERE tenant_id = :t",
        "DELETE FROM transacciones_financieras WHERE tenant_id = :t",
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


def _certificado(db, escenario, *, estado, horas):
    """Inserta una solicitud CON certificado subido hace `horas`."""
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


def _limpiar_solicitudes(db, escenario):
    """Deja al alumno sin solicitudes en curso (el guard bloquea la 2ª `pending`)."""
    db.execute(text(
        "DELETE FROM solicitudes_planes WHERE tenant_id = :t AND alumno_id = :a "
        "AND estado = 'pending'"),
        {"t": escenario["tenant"], "a": escenario["alumno"]})
    db.commit()


@pytest.fixture
def mp_mock(monkeypatch):
    """Mockea las dos puertas a Mercado Pago y anota cuáles se llamaron."""
    llamadas = {"membresia": 0, "suscripcion": 0}

    def _membresia(*args, **kwargs):
        llamadas["membresia"] += 1
        return {"pago_id": 1, "init_point": "https://mp.test/checkout", "monto_clp": 30000}

    def _suscripcion(*args, **kwargs):
        llamadas["suscripcion"] += 1
        return {"suscripcion_id": 1, "init_point": "https://mp.test/preapproval",
                "monto_clp": 30000, "estado": "pendiente"}

    monkeypatch.setattr(api_pagos.pagos, "crear_pago_membresia", _membresia)
    monkeypatch.setattr(api_pagos.suscripciones_mp, "crear_suscripcion_mp", _suscripcion)
    return llamadas


def _pagar_membresia(db, escenario, plan_id):
    """Cuerpo real del endpoint (sin el wrapper de rate-limit)."""
    return api_pagos.pagar_membresia.__wrapped__(
        None, PagoMembresiaRequest(plan_id=plan_id), db, _alumno(escenario))


def _suscribir(db, escenario, plan_id):
    return api_pagos.suscribirse_con_mercadopago.__wrapped__(
        None, SuscripcionMpRequest(plan_id=plan_id), db, _alumno(escenario))


# ── Regla D: primera compra y certificado en regla ─────────────────────────
def test_primera_compra_de_plan_de_estudiante_esta_permitida(db, escenario, mp_mock):
    resultado = _pagar_membresia(db, escenario, escenario["plan_estudiante"])

    assert resultado["init_point"].startswith("https://mp.test")
    assert mp_mock["membresia"] == 1


def test_pendiente_de_menos_de_48_horas_permite(db, escenario, mp_mock):
    _certificado(db, escenario, estado=reglas.PENDIENTE, horas=10)

    _pagar_membresia(db, escenario, escenario["plan_estudiante"])

    assert mp_mock["membresia"] == 1


def test_pendiente_de_mas_de_48_horas_bloquea_sin_tocar_mp(db, escenario, mp_mock):
    _certificado(db, escenario, estado=reglas.PENDIENTE, horas=72)

    with pytest.raises(HTTPException) as error:
        _pagar_membresia(db, escenario, escenario["plan_estudiante"])

    assert error.value.status_code == 403
    assert "48 horas" in error.value.detail
    assert mp_mock["membresia"] == 0, "no se pide nada a Mercado Pago"


def test_certificado_rechazado_bloquea_sin_tocar_mp(db, escenario, mp_mock):
    _certificado(db, escenario, estado=reglas.RECHAZADO, horas=2)

    with pytest.raises(HTTPException) as error:
        _pagar_membresia(db, escenario, escenario["plan_estudiante"])

    assert error.value.status_code == 403
    assert "no fue aprobado" in error.value.detail
    assert mp_mock["membresia"] == 0


def test_certificado_aprobado_permite(db, escenario, mp_mock):
    _certificado(db, escenario, estado=reglas.APROBADO, horas=100)

    _pagar_membresia(db, escenario, escenario["plan_estudiante"])

    assert mp_mock["membresia"] == 1


def test_plan_normal_no_pasa_por_la_regla(db, escenario, mp_mock):
    """Regla E: con el certificado rechazado igual puede comprar planes normales."""
    _certificado(db, escenario, estado=reglas.RECHAZADO, horas=2)

    _pagar_membresia(db, escenario, escenario["plan_normal"])

    assert mp_mock["membresia"] == 1


# ── Regla C: el cobro automático espera la aprobación del admin ────────────
def test_cobro_automatico_bloqueado_sin_certificado_aprobado(db, escenario, mp_mock):
    _certificado(db, escenario, estado=reglas.PENDIENTE, horas=1)

    with pytest.raises(HTTPException) as error:
        _suscribir(db, escenario, escenario["plan_estudiante"])

    assert error.value.status_code == 403
    assert "cobro automático" in error.value.detail.lower()
    assert mp_mock["suscripcion"] == 0, "no se crea NINGUNA autorización en MP"


def test_cobro_automatico_sin_certificado_tampoco(db, escenario, mp_mock):
    with pytest.raises(HTTPException) as error:
        _suscribir(db, escenario, escenario["plan_estudiante"])

    assert error.value.status_code == 403
    assert mp_mock["suscripcion"] == 0


def test_cobro_automatico_con_certificado_aprobado_pasa(db, escenario, mp_mock):
    _certificado(db, escenario, estado=reglas.APROBADO, horas=100)

    resultado = _suscribir(db, escenario, escenario["plan_estudiante"])

    assert resultado["init_point"].startswith("https://mp.test")
    assert mp_mock["suscripcion"] == 1


def test_cobro_automatico_de_plan_normal_no_pasa_por_la_regla(db, escenario, mp_mock):
    _certificado(db, escenario, estado=reglas.RECHAZADO, horas=2)

    _suscribir(db, escenario, escenario["plan_normal"])

    assert mp_mock["suscripcion"] == 1


# ── Reglas A y B: subir el certificado lo deja PENDIENTE y avisa al admin ──
def test_solicitud_con_certificado_queda_pendiente_y_avisa_al_admin(
        db, escenario, monkeypatch):
    _limpiar_solicitudes(db, escenario)
    avisos = []

    def _espia(db_, tenant_id, tipo, mensaje, commit=True):
        avisos.append({"tipo": tipo, "mensaje": mensaje, "commit": commit})
        return 1

    monkeypatch.setattr(api_solicitudes, "notificar_admins_del_tenant", _espia)

    data = SolicitudPlanCreate(
        tenant_id=escenario["tenant"], alumno_id=escenario["alumno"],
        plan_id=escenario["plan_estudiante"],
        voucher_url="https://files.test/voucher.pdf",
        certificado_estudiante_url="https://files.test/certificado.pdf")

    respuesta = api_solicitudes.solicitar_plan.__wrapped__(
        None, data, db, _alumno(escenario))

    assert respuesta["status"] == "pending"
    db.rollback()
    fila = db.execute(text(
        "SELECT certificado_estado, certificado_subido_en, certificado_revisado_en "
        "FROM solicitudes_planes WHERE id = :i"), {"i": respuesta["id"]}).first()
    assert fila.certificado_estado == reglas.PENDIENTE
    assert fila.certificado_subido_en is not None, "arranca el reloj de las 48 h"
    assert fila.certificado_revisado_en is None, "todavía nadie lo revisó"

    tipos = [aviso["tipo"] for aviso in avisos]
    assert reglas.TIPO_AVISO_CERTIFICADO in tipos
    aviso_cert = [a for a in avisos if a["tipo"] == reglas.TIPO_AVISO_CERTIFICADO][0]
    assert aviso_cert["commit"] is False
    assert f"#{respuesta['id']}" in aviso_cert["mensaje"]


def test_solicitud_sin_certificado_no_marca_nada(db, escenario, monkeypatch):
    _limpiar_solicitudes(db, escenario)
    monkeypatch.setattr(api_solicitudes, "notificar_admins_del_tenant",
                        lambda *a, **k: 1)

    data = SolicitudPlanCreate(
        tenant_id=escenario["tenant"], alumno_id=escenario["alumno"],
        plan_id=escenario["plan_normal"], voucher_url="https://files.test/v.pdf")

    respuesta = api_solicitudes.solicitar_plan.__wrapped__(
        None, data, db, _alumno(escenario))

    db.rollback()
    fila = db.execute(text(
        "SELECT certificado_estado, certificado_subido_en FROM solicitudes_planes "
        "WHERE id = :i"), {"i": respuesta["id"]}).first()
    assert fila.certificado_estado is None
    assert fila.certificado_subido_en is None
