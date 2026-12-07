"""NO se avisa al admin si el pago dejó de estar `en_proceso` antes del aviso.

INTEGRACIÓN contra la rama TEST (la fixture `db` falla cerrado si `DATABASE_URL` no
es de TEST). Mercado Pago y el envío del aviso se mockean SIEMPRE.

La carrera real: el job consulta MP (`leer_cobro_autorizado`) y, MIENTRAS espera, el
webhook aprueba el cobro. Si el aviso saliera igual, el admin leería "NO se acreditó
nada todavía" (falso) y la marca `aviso_sin_resultado_en` quedaría puesta. La sección
de rechazos ya revalidaba el estado; la de avisos ahora también.

Caso único:
  * pago `ap:%` en `en_proceso` de 25 h; el mock de MP cambia el pago a `aprobado`
    (y commitea, como el webhook) ANTES de devolver el cobro sin resultado;
  * el resolver NO llama a `notificar_admins_del_tenant`, el pago sigue `aprobado`,
    no queda la marca y no cuenta como error.

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_aviso_no_si_cambia_estado_integracion.py -q --noconftest
"""
import json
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
from app.services import notificaciones_panel                         # noqa: E402
from app.services.resolver_cobros_en_proceso import (                 # noqa: E402
    CLAVE_AVISO_SIN_RESULTADO,
    resolver_cobros_en_proceso,
)
from app.utils.santiago import ahora_santiago                         # noqa: E402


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
    """Box propio: plan, alumno, ADMIN activo y un preapproval."""
    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}"
    datos = {"sufijo": sufijo, "tenant": None, "plan": None, "alumno": None,
             "admin": None, "preapproval": f"preap-cambio-{sufijo}"}
    datos["tenant"] = db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :pub, true, now()) RETURNING id"""),
        {"n": f"Box Cambio {sufijo}", "s": f"box-cambio-{sufijo}".lower(),
         "pub": str(uuid.uuid4())}).scalar()
    datos["plan"] = db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, 8, false, 44000, 30, true, true) RETURNING id"""),
        {"t": datos["tenant"], "n": f"Plan Cambio {sufijo}"}).scalar()
    datos["alumno"] = db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, created_at)
        VALUES (:t, :r, :nom, :c, 'x', 'alumno', true, 'activo', now())
        RETURNING id"""),
        {"t": datos["tenant"], "r": _rut_valido(),
         "nom": f"Alumno Cambio {sufijo}", "c": f"cambio.{sufijo}@test.local"}).scalar()
    datos["admin"] = db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, created_at)
        VALUES (:t, :r, :nom, :c, 'x', 'administrador', true, 'activo', now())
        RETURNING id"""),
        {"t": datos["tenant"], "r": _rut_valido(),
         "nom": f"Admin Cambio {sufijo}", "c": f"adminc.{sufijo}@test.local"}).scalar()
    db.commit()

    yield datos

    db.rollback()
    for sql in (
        "DELETE FROM notificaciones WHERE alumno_id IN "
        "(SELECT id FROM usuarios WHERE tenant_id = :t)",
        "DELETE FROM notificaciones_enviadas WHERE alumno_id IN "
        "(SELECT id FROM usuarios WHERE tenant_id = :t)",
        "DELETE FROM transacciones_financieras WHERE referencia_tipo = 'suscripcion' "
        "AND referencia_id IN (SELECT id FROM suscripciones WHERE tenant_id = :t)",
        "DELETE FROM pagos WHERE tenant_id = :t",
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


# ── Helpers ─────────────────────────────────────────────────────────────────
def _crear(db, escenario, *, horas=25):
    """Suscripción `activo` + pago `ap:%` en `en_proceso` de `horas` atrás."""
    sub = db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion, mp_preapproval_id)
        VALUES (:t, :u, :p, 'activo', 8, 8, now() - interval '20 days',
                now() + interval '10 days', :mp) RETURNING id"""),
        {"t": escenario["tenant"], "u": escenario["alumno"],
         "p": escenario["plan"], "mp": escenario["preapproval"]}).scalar()
    cobro_id = f"apcobro-cambio-{uuid.uuid4().hex[:10]}"
    referencia = f"ap:{cobro_id}"
    db.execute(text("""
        INSERT INTO pagos (tenant_id, usuario_id, concepto, referencia_tipo,
                           referencia_id, monto_clp, moneda, estado, proveedor,
                           external_reference, detalle_json, created_at)
        VALUES (:t, :u, 'membresia', 'suscripcion', :s, 44000, 'CLP', 'en_proceso',
                'mercadopago', :ext, CAST(:detalle AS jsonb),
                now() - (:h * interval '1 hour'))"""),
        {"t": escenario["tenant"], "u": escenario["alumno"], "s": sub,
         "ext": referencia, "h": horas,
         "detalle": json.dumps({"preapproval_id": escenario["preapproval"]})})
    db.commit()
    return {"suscripcion": sub, "pago": referencia, "cobro_id": cobro_id}


def _pago(db, referencia):
    db.rollback()
    return db.execute(text(
        "SELECT estado, detalle_json FROM pagos WHERE external_reference = :r"),
        {"r": referencia}).first()


def _marca(db, referencia):
    db.rollback()
    return db.execute(text(
        "SELECT detalle_json->>:k FROM pagos WHERE external_reference = :r"),
        {"k": CLAVE_AVISO_SIN_RESULTADO, "r": referencia}).scalar()


# ── El webhook aprueba el cobro mientras se consulta MP: NO se avisa ──────
def test_aprobado_durante_la_consulta_no_avisa(db, escenario, monkeypatch):
    datos = _crear(db, escenario, horas=25)
    avisos = []

    def _espia_notificar(*args, **kwargs):
        avisos.append((args, kwargs))
        return 1  # si se llamara, dejaría marca y el test lo detectaría

    monkeypatch.setattr(notificaciones_panel, "notificar_admins_del_tenant",
                        _espia_notificar)

    def _mp_devuelve_sin_resultado_pero_el_webhook_aprueba(cobro_id):
        # El webhook llega ANTES de que este job pueda avisar: mismo `db`, commit
        # propio (como haría la petición del webhook).
        db.execute(text(
            "UPDATE pagos SET estado = 'aprobado' WHERE external_reference = :r"),
            {"r": datos["pago"]})
        db.commit()
        return {"id": cobro_id, "preapproval_id": escenario["preapproval"],
                "status": "processed", "transaction_amount": 44000,
                "currency_id": "CLP",
                "date_created": datetime.now(timezone.utc).isoformat()}

    monkeypatch.setattr(mp, "leer_cobro_autorizado",
                        _mp_devuelve_sin_resultado_pero_el_webhook_aprueba)

    def _no_llamar(*args, **kwargs):  # pragma: no cover
        raise AssertionError("MP no se debe llamar por otro camino")

    monkeypatch.setattr(mp, "leer_preapproval", _no_llamar)
    monkeypatch.setattr(mp, "buscar_cobros_autorizados", _no_llamar)

    resumen = resolver_cobros_en_proceso(db, tenant_id=escenario["tenant"],
                                         ahora=ahora_santiago())

    assert avisos == [], "no se avisa: el pago ya no está en_proceso"
    fila = _pago(db, datos["pago"])
    assert fila.estado == "aprobado", fila.estado
    assert _marca(db, datos["pago"]) is None, (
        "sin aviso no se pone la marca `aviso_sin_resultado_en`")
    assert resumen["errores"] == 0, resumen
    assert resumen["aprobados"] == 0, resumen  # el resolver no aplicó nada
    print(f"\n[SIN AVISO] resumen={resumen} pago={fila.estado} "
          f"avisos={len(avisos)}")
