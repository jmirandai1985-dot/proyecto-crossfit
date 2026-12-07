"""Al expirar un pago NO se cierran solicitudes de plan ajenas.

INTEGRACIÓN contra la rama TEST (la fixture `db` falla cerrado si `DATABASE_URL` no
es de TEST). Mercado Pago NO se usa en este flujo (se mockea igual por prolijidad).

`pagos.referencia_id` es POLIMÓRFICO: para un cobro de suscripción es una
`suscripciones.id`, y sin filtrar por `referencia_tipo` el UPDATE de
`solicitudes_planes` cerraba la solicitud cuyo id coincidiera numéricamente.

  a) pago con `referencia_tipo='suscripcion'` y `referencia_id = <id de la solicitud>`
     de OTRO alumno → la solicitud sigue `iniciado`;
  b) pago de solicitud (`referencia_tipo='solicitud_plan'`) → la solicitud SÍ se
     cierra como siempre (`expirada` + `comentario_admin`).

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_expirar_no_cierra_solicitud_ajena_integracion.py -q --noconftest
"""
import sys
import uuid
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services import mercadopago_cliente as mp                     # noqa: E402
from app.services import pagos as servicio_pagos                      # noqa: E402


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
    """Box propio: plan, alumno y UNA solicitud en `iniciado` (la que no debe cerrarse)."""
    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}"
    datos = {"sufijo": sufijo, "tenant": None, "plan": None, "alumno": None,
             "solicitud": None}
    datos["tenant"] = db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :pub, true, now()) RETURNING id"""),
        {"n": f"Box SolAje {sufijo}", "s": f"box-solaje-{sufijo}".lower(),
         "pub": str(uuid.uuid4())}).scalar()
    datos["plan"] = db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, 8, false, 44000, 30, true, true) RETURNING id"""),
        {"t": datos["tenant"], "n": f"Plan SolAje {sufijo}"}).scalar()
    datos["alumno"] = db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, created_at)
        VALUES (:t, :r, :nom, :c, 'x', 'alumno', true, 'activo', now())
        RETURNING id"""),
        {"t": datos["tenant"], "r": _rut_valido(),
         "nom": f"Alumno SolAje {sufijo}",
         "c": f"solaje.{sufijo}@test.local"}).scalar()
    datos["solicitud"] = db.execute(text("""
        INSERT INTO solicitudes_planes (tenant_id, alumno_id, plan_id, estado)
        VALUES (:t, :a, :p, 'iniciado') RETURNING id"""),
        {"t": datos["tenant"], "a": datos["alumno"],
         "p": datos["plan"]}).scalar()
    db.commit()

    yield datos

    db.rollback()
    for sql in (
        "DELETE FROM notificaciones WHERE alumno_id = :u",
        "DELETE FROM notificaciones_enviadas WHERE alumno_id = :u",
        "DELETE FROM pagos WHERE tenant_id = :t",
        "DELETE FROM solicitudes_planes WHERE tenant_id = :t",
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
def _crear_pago(db, escenario, *, referencia, referencia_tipo, referencia_id,
                horas=2, estado="en_proceso"):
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


def _solicitud(db, solicitud_id):
    db.rollback()
    return db.execute(text(
        "SELECT estado, comentario_admin FROM solicitudes_planes WHERE id = :i"),
        {"i": solicitud_id}).first()


# ── a) pago de SUSCRIPCIÓN que coincide con el id de una solicitud ajena ───
def test_no_cierra_la_solicitud_de_otro_alumno(db, escenario):
    referencia = str(uuid.uuid4())
    _crear_pago(db, escenario, referencia=referencia,
                referencia_tipo="suscripcion",
                referencia_id=escenario["solicitud"])
    db.commit()

    servicio_pagos.expirar_pendientes(db)

    assert _estado_pago(db, referencia) == "expirado", "el pago SÍ se expira"
    fila = _solicitud(db, escenario["solicitud"])
    assert fila.estado == "iniciado", (
        f"la solicitud es de OTRO flujo (su id sólo coincide con una suscripción): "
        f"no se toca ({tuple(fila)})")
    assert fila.comentario_admin is None, tuple(fila)


# ── b) pago de SOLICITUD: se cierra como siempre ───────────────────────────
def test_cierra_la_solicitud_del_pago(db, escenario):
    referencia = str(uuid.uuid4())
    _crear_pago(db, escenario, referencia=referencia,
                referencia_tipo="solicitud_plan",
                referencia_id=escenario["solicitud"])
    db.commit()

    servicio_pagos.expirar_pendientes(db)

    assert _estado_pago(db, referencia) == "expirado"
    fila = _solicitud(db, escenario["solicitud"])
    assert fila.estado == "expirada", tuple(fila)
    assert fila.comentario_admin, (
        f"tiene que quedar el comentario de expiración ({tuple(fila)})")
