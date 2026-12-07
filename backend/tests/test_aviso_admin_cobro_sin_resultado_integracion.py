"""Aviso al ADMIN de un cobro automático sin resultado de MP tras 24 h.

INTEGRACIÓN contra la rama TEST (la fixture `db` falla cerrado si `DATABASE_URL` no
es de TEST). Mercado Pago se mockea SIEMPRE; el correo no participa (el aviso es una
notificación del panel, `notificaciones_panel.notificar_admins_del_tenant`).

  a) `ap:%` en `en_proceso` de 25 h con MP sin resultado → UN aviso al admin y el
     pago sigue `en_proceso` (no se toca ningún estado);
  b) segunda corrida → NO se repite el aviso (marca `aviso_sin_resultado_en` en el
     propio pago);
  c) pago de 3 h → no se avisa (todavía no llega a las 24 h);
  d) MP confirma aprobado → no se avisa: se aplica el cobro como siempre;
  e) fallo del envío → `errores == 1`, el pago queda igual (y se reintenta mañana).

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_aviso_admin_cobro_sin_resultado_integracion.py -q --noconftest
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
    TIPO_AVISO_ADMIN_SIN_RESULTADO,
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


class _LeerCobro:
    """Espía de `leer_cobro_autorizado` (cero red)."""

    def __init__(self):
        self.llamadas = []
        self.por_cobro = {}

    def __call__(self, cobro_id):
        self.llamadas.append(cobro_id)
        return dict(self.por_cobro.get(cobro_id) or {})


@pytest.fixture
def leer(monkeypatch):
    """Mockea MP: `leer_cobro_autorizado` responde lo que cargue el test."""
    espia = _LeerCobro()
    monkeypatch.setattr(mp, "leer_cobro_autorizado", espia)

    def _prohibido(*args, **kwargs):
        raise AssertionError("esta función de MP no debería llamarse acá")

    monkeypatch.setattr(mp, "leer_preapproval", _prohibido)
    monkeypatch.setattr(mp, "buscar_cobros_autorizados", _prohibido)
    return espia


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
    """Box propio: plan, alumno, ADMIN activo y una suscripción con preapproval."""
    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}"
    datos = {"sufijo": sufijo, "tenant": None, "plan": None, "alumno": None,
             "admin": None, "preapproval": f"preap-aviso-{sufijo}"}
    datos["tenant"] = db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :pub, true, now()) RETURNING id"""),
        {"n": f"Box Aviso {sufijo}", "s": f"box-aviso-{sufijo}".lower(),
         "pub": str(uuid.uuid4())}).scalar()
    datos["plan"] = db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, 8, false, 44000, 30, true, true) RETURNING id"""),
        {"t": datos["tenant"], "n": f"Plan Aviso {sufijo}"}).scalar()
    datos["alumno"] = db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, created_at)
        VALUES (:t, :r, :nom, :c, 'x', 'alumno', true, 'activo', now())
        RETURNING id"""),
        {"t": datos["tenant"], "r": _rut_valido(),
         "nom": f"Alumno Aviso {sufijo}", "c": f"aviso.{sufijo}@test.local"}).scalar()
    datos["admin"] = db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, created_at)
        VALUES (:t, :r, :nom, :c, 'x', 'administrador', true, 'activo', now())
        RETURNING id"""),
        {"t": datos["tenant"], "r": _rut_valido(),
         "nom": f"Admin Aviso {sufijo}", "c": f"admin.{sufijo}@test.local"}).scalar()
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
    cobro_id = f"apcobro-aviso-{uuid.uuid4().hex[:10]}"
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


def _cobro(cobro_id, preapproval, *, estado_pago=None):
    """`authorized_payment` de MP: `processed` sin `payment` (sin resultado)."""
    ahora = datetime.now(timezone.utc).isoformat()
    datos = {"id": cobro_id, "preapproval_id": preapproval, "status": "processed",
             "transaction_amount": 44000, "currency_id": "CLP",
             "date_created": ahora}
    if estado_pago:
        datos["payment"] = {"id": f"pago-{cobro_id}", "status": estado_pago,
                            "status_detail": "accredited", "date_approved": ahora}
    return datos


def _avisos(db, usuario_id):
    db.rollback()
    return db.execute(text(
        "SELECT count(*) FROM notificaciones WHERE alumno_id = :u AND tipo = :t"),
        {"u": usuario_id, "t": TIPO_AVISO_ADMIN_SIN_RESULTADO}).scalar()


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


# ── a) avisa al admin y NO cambia el pago ──────────────────────────────────
def test_avisa_al_admin_y_no_cambia_el_pago(db, escenario, leer):
    datos = _crear(db, escenario, horas=25)
    leer.por_cobro[datos["cobro_id"]] = _cobro(datos["cobro_id"],
                                              escenario["preapproval"])

    resumen = resolver_cobros_en_proceso(db, tenant_id=escenario["tenant"])

    assert resumen["sin_resultado"] == 1, resumen
    assert resumen["errores"] == 0, resumen
    assert _avisos(db, escenario["admin"]) == 1, "el admin tiene que recibir UN aviso"
    assert _avisos(db, escenario["alumno"]) == 0, "al alumno NO se le escribe"
    assert _pago(db, datos["pago"]).estado == "en_proceso", (
        "el aviso no cambia el estado del pago")
    assert _marca(db, datos["pago"]), "queda la marca del aviso en el pago"


# ── b) segunda corrida: no repite el aviso ────────────────────────────────
def test_no_repite_el_aviso_en_la_segunda_corrida(db, escenario, leer):
    datos = _crear(db, escenario, horas=25)
    leer.por_cobro[datos["cobro_id"]] = _cobro(datos["cobro_id"],
                                              escenario["preapproval"])

    resolver_cobros_en_proceso(db, tenant_id=escenario["tenant"])
    segundo = resolver_cobros_en_proceso(db, tenant_id=escenario["tenant"])

    assert segundo["sin_resultado"] == 1, segundo
    assert _avisos(db, escenario["admin"]) == 1, (
        "el aviso es UNA sola vez por pago (marca en el detalle)")
    assert _pago(db, datos["pago"]).estado == "en_proceso"


# ── c) 3 horas: no se avisa (ni se consulta) ──────────────────────────────
def test_pago_de_tres_horas_no_avisa(db, escenario, leer):
    datos = _crear(db, escenario, horas=3)
    leer.por_cobro[datos["cobro_id"]] = _cobro(datos["cobro_id"],
                                              escenario["preapproval"])

    resumen = resolver_cobros_en_proceso(db, tenant_id=escenario["tenant"])

    assert resumen["consultados"] == 0, resumen
    assert _avisos(db, escenario["admin"]) == 0
    assert _marca(db, datos["pago"]) is None


# ── d) MP confirma aprobado: se aplica y NO se avisa ──────────────────────
def test_aprobado_no_avisa_y_se_aplica(db, escenario, leer):
    datos = _crear(db, escenario, horas=25)
    leer.por_cobro[datos["cobro_id"]] = _cobro(datos["cobro_id"],
                                              escenario["preapproval"],
                                              estado_pago="approved")

    resumen = resolver_cobros_en_proceso(db, tenant_id=escenario["tenant"])

    assert resumen["aprobados"] == 1, resumen
    assert _pago(db, datos["pago"]).estado == "aprobado"
    assert _avisos(db, escenario["admin"]) == 0, "un cobro aprobado no genera aviso"


# ── e) si el aviso falla: cuenta error y no cambia nada ───────────────────
def test_si_el_aviso_falla_cuenta_error_y_no_cambia_nada(db, escenario, leer,
                                                         monkeypatch):
    datos = _crear(db, escenario, horas=25)
    leer.por_cobro[datos["cobro_id"]] = _cobro(datos["cobro_id"],
                                              escenario["preapproval"])

    def _explota(*args, **kwargs):
        raise RuntimeError("no se pudo avisar (simulado)")

    monkeypatch.setattr(notificaciones_panel, "notificar_admins_del_tenant",
                        _explota)

    resumen = resolver_cobros_en_proceso(db, tenant_id=escenario["tenant"])

    assert resumen["errores"] == 1, resumen
    assert resumen["sin_resultado"] == 1, resumen
    assert _pago(db, datos["pago"]).estado == "en_proceso"
    assert _marca(db, datos["pago"]) is None, (
        "sin aviso no hay marca: se reintenta en la próxima pasada")
    assert _avisos(db, escenario["admin"]) == 0
