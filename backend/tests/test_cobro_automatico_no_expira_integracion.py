"""Los cobros automáticos (`ap:%`) NO se expiran por tiempo (los resuelve el job).

INTEGRACIÓN contra la rama TEST (la fixture `db` falla cerrado si `DATABASE_URL` no
es de TEST). Mercado Pago se mockea SIEMPRE.

`services.pagos.expirar_pendientes` barre TODOS los boxes (como el cron), así que
cada test sólo afirma sobre las filas de su propio escenario.

  a) `ap:%` en `en_proceso` de hace 2 h → sigue `en_proceso` (no se expira);
  b) un pago NORMAL de membresía (sin `ap:`) de hace 2 h → se expira como antes
     (y su solicitud de plan se cierra);
  c) `ap:%` en `en_proceso` de 25 h → `resolver_cobros_en_proceso` lo encuentra
     (`consultados == 1`, `sin_resultado == 1` con MP en `processed` sin pago).

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_cobro_automatico_no_expira_integracion.py -q --noconftest
"""
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services import mercadopago_cliente as mp                     # noqa: E402
from app.services import pagos as servicio_pagos                      # noqa: E402
from app.services.resolver_cobros_en_proceso import (                 # noqa: E402
    resolver_cobros_en_proceso,
)


@pytest.fixture(scope="module")
def db():
    from app.core.config import is_test_db_url, settings
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad")
    sesion = SessionLocal()
    yield sesion
    sesion.close()


@pytest.fixture(autouse=True)
def mp_sin_red(monkeypatch):
    """Ninguna función de MP puede llamar a la red en este archivo."""

    def _prohibido(*args, **kwargs):
        raise AssertionError("esta función de MP no debería llamarse acá")

    monkeypatch.setattr(mp, "leer_preapproval", _prohibido)
    monkeypatch.setattr(mp, "buscar_cobros_autorizados", _prohibido)
    monkeypatch.setattr(mp, "leer_cobro_autorizado", _prohibido)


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
    """Box propio: plan, alumno, una SOLICITUD (`pending`) y una suscripción."""
    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}"
    datos = {"sufijo": sufijo, "tenant": None, "plan": None, "alumno": None,
             "solicitud": None, "suscripcion": None}
    datos["tenant"] = db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :pub, true, now()) RETURNING id"""),
        {"n": f"Box NoExp {sufijo}", "s": f"box-noexp-{sufijo}".lower(),
         "pub": str(uuid.uuid4())}).scalar()
    datos["plan"] = db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, 8, false, 44000, 30, true, true) RETURNING id"""),
        {"t": datos["tenant"], "n": f"Plan NoExp {sufijo}"}).scalar()
    datos["alumno"] = db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, created_at)
        VALUES (:t, :r, :nom, :c, 'x', 'alumno', true, 'activo', now())
        RETURNING id"""),
        {"t": datos["tenant"], "r": _rut_valido(),
         "nom": f"Alumno NoExp {sufijo}", "c": f"noexp.{sufijo}@test.local"}).scalar()
    datos["solicitud"] = db.execute(text("""
        INSERT INTO solicitudes_planes (tenant_id, alumno_id, plan_id, estado)
        VALUES (:t, :a, :p, 'pending') RETURNING id"""),
        {"t": datos["tenant"], "a": datos["alumno"],
         "p": datos["plan"]}).scalar()
    datos["suscripcion"] = db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion)
        VALUES (:t, :u, :p, 'vencido', 8, 0, now() - interval '40 days',
                now() - interval '10 days') RETURNING id"""),
        {"t": datos["tenant"], "u": datos["alumno"], "p": datos["plan"]}).scalar()
    db.commit()

    yield datos

    db.rollback()
    for sql in (
        "DELETE FROM notificaciones WHERE alumno_id = :u",
        "DELETE FROM notificaciones_enviadas WHERE alumno_id = :u",
        "DELETE FROM pagos WHERE tenant_id = :t",
        "DELETE FROM solicitudes_planes WHERE tenant_id = :t",
        "DELETE FROM suscripciones WHERE tenant_id = :t",
        "DELETE FROM usuarios WHERE tenant_id = :t",
        "DELETE FROM planes WHERE tenant_id = :t",
        "DELETE FROM tenants WHERE id = :t",
    ):
        try:
            db.execute(text(sql), {"t": datos["tenant"], "u": datos["alumno"]})
            db.commit()
        except Exception as error:  # pragma: no cover
            db.rollback()
            print(f"\n[WARN] limpieza: {error}")


# ── Helpers ─────────────────────────────────────────────────────────────────
def _crear_pago(db, escenario, *, referencia, horas, referencia_tipo,
                referencia_id, estado="en_proceso"):
    """Pago de membresía abierto, creado `horas` atrás."""
    return db.execute(text("""
        INSERT INTO pagos (tenant_id, usuario_id, concepto, referencia_tipo,
                           referencia_id, monto_clp, moneda, estado, proveedor,
                           external_reference, created_at)
        VALUES (:t, :u, 'membresia', :rt, :rid, 44000, 'CLP', :e, 'mercadopago',
                :ext, now() - (:h * interval '1 hour'))
        RETURNING id"""),
        {"t": escenario["tenant"], "u": escenario["alumno"], "rt": referencia_tipo,
         "rid": referencia_id, "e": estado, "ext": referencia, "h": horas}).scalar()


def _estado_pago(db, referencia):
    db.rollback()
    return db.execute(text("SELECT estado FROM pagos WHERE external_reference = :r"),
                      {"r": referencia}).scalar()


def _estado_solicitud(db, solicitud_id):
    db.rollback()
    return db.execute(text("SELECT estado FROM solicitudes_planes WHERE id = :i"),
                      {"i": solicitud_id}).scalar()


# ── a) `ap:%` en `en_proceso` de 2 h: NO se expira ─────────────────────────
def test_cobro_automatico_en_proceso_no_se_expira(db, escenario):
    referencia = f"ap:apcobro-noexp-{uuid.uuid4().hex[:10]}"
    _crear_pago(db, escenario, referencia=referencia, horas=2,
                referencia_tipo="suscripcion",
                referencia_id=escenario["suscripcion"])
    db.commit()

    servicio_pagos.expirar_pendientes(db)

    assert _estado_pago(db, referencia) == "en_proceso", (
        "un cobro automático NO se expira por tiempo: lo resuelve el job de 24 h")
    assert _estado_solicitud(db, escenario["solicitud"]) == "pending", (
        "y por él no se cierra ninguna solicitud")


# ── b) pago normal de membresía de 2 h: SÍ se expira (como antes) ──────────
def test_pago_normal_en_proceso_si_se_expira(db, escenario):
    referencia = str(uuid.uuid4())
    _crear_pago(db, escenario, referencia=referencia, horas=2,
                referencia_tipo="solicitud_plan",
                referencia_id=escenario["solicitud"])
    db.commit()

    servicio_pagos.expirar_pendientes(db)

    assert _estado_pago(db, referencia) == "expirado"
    assert _estado_solicitud(db, escenario["solicitud"]) == "expirada", (
        "el camino normal (pago de solicitud -> solicitud expirada) sigue igual")


# ── c) `ap:%` de 25 h: el resolver lo encuentra ────────────────────────────
def test_el_resolver_encuentra_el_cobro_automatico_viejo(db, escenario,
                                                         monkeypatch):
    referencia = f"ap:apcobro-viejo-{uuid.uuid4().hex[:10]}"
    _crear_pago(db, escenario, referencia=referencia, horas=25,
                referencia_tipo="suscripcion",
                referencia_id=escenario["suscripcion"])
    db.commit()
    servicio_pagos.expirar_pendientes(db)   # no lo expira (aunque tenga 25 h)
    assert _estado_pago(db, referencia) == "en_proceso"
    monkeypatch.setattr(mp, "leer_cobro_autorizado", lambda cid: {
        "id": cid, "preapproval_id": f"preap-noexp-{escenario['sufijo']}",
        "status": "processed", "transaction_amount": 44000, "currency_id": "CLP",
        "date_created": datetime.now(timezone.utc).isoformat(),
    })

    resumen = resolver_cobros_en_proceso(db, tenant_id=escenario["tenant"])

    assert resumen["consultados"] == 1, resumen
    assert resumen["sin_resultado"] == 1, resumen
    assert resumen["aprobados"] == 0 and resumen["errores"] == 0, resumen
