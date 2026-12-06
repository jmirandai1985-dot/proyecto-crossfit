"""Resolución de cobros automáticos `en_proceso` (regla Jebbus: 24 h + re-consultar).

INTEGRACIÓN contra la app real y la rama TEST (la fixture `db` falla cerrado si
`DATABASE_URL` no es de TEST). Mercado Pago se mockea SIEMPRE:
`mercadopago_cliente.leer_cobro_autorizado` se reemplaza por un espía (cero red).

Casos:
  a) `en_proceso` de 25 h, MP aprobado → pago `aprobado` y el plan/créditos cambian
     como en un cobro normal (una sola vez)
  b) `en_proceso` de 25 h, MP rechazado → pago `rechazado` y la SUSCRIPCIÓN no cambia
  c) `en_proceso` de 25 h, MP sigue `processed` sin `payment` → `sin_resultado`
  d) `en_proceso` de 3 h → no se consulta MP ni se toca nada
  e) resolver dos veces seguidas no duplica el cobro ni los créditos
  f) `ErrorMercadoPago` en un pago → `errores=1` y el siguiente se procesa
  g) `RuntimeError` en un pago → `errores=1` y el siguiente se procesa
  h) mientras está `en_proceso` no cambian créditos ni fecha de expiración

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_resolver_cobros_en_proceso_integracion.py -q --noconftest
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
from app.services import suscripciones_mp                             # noqa: E402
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


class _LeerCobro:
    """Espía de `mercadopago_cliente.leer_cobro_autorizado` (cero red)."""

    def __init__(self):
        self.llamadas = []
        self.por_cobro = {}
        self.errores = {}

    def __call__(self, cobro_id):
        self.llamadas.append(cobro_id)
        error = self.errores.get(cobro_id)
        if error is not None:
            raise error
        return dict(self.por_cobro.get(cobro_id) or {})


@pytest.fixture
def leer(monkeypatch):
    """Sustituye `leer_cobro_autorizado`: NUNCA se llama a Mercado Pago de verdad."""
    espia = _LeerCobro()
    monkeypatch.setattr(mp, "leer_cobro_autorizado", espia)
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
    """Box propio + plan (8 créditos, $44.000) + DOS alumnos."""
    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}"
    datos = {"sufijo": sufijo, "tenant": None, "plan": None, "alumnos": []}
    datos["tenant"] = db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :pub, true, now()) RETURNING id"""),
        {"n": f"Box Res {sufijo}", "s": f"box-res-{sufijo}".lower(),
         "pub": str(uuid.uuid4())}).scalar()
    datos["plan"] = db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, 8, false, 44000, 30, true, true) RETURNING id"""),
        {"t": datos["tenant"], "n": f"Plan Res {sufijo}"}).scalar()
    for i in range(2):
        datos["alumnos"].append(db.execute(text("""
            INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                                  activo, estado, created_at)
            VALUES (:t, :r, :nom, :c, 'x', 'alumno', true, 'activo', now())
            RETURNING id"""),
            {"t": datos["tenant"], "r": _rut_valido(),
             "nom": f"Alumno Res {sufijo} {i}",
             "c": f"res{i}.{sufijo}@test.local"}).scalar())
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
        "DELETE FROM pagos_eventos WHERE tenant_id = :t",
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
def _crear_en_proceso(db, escenario, indice=0, *, horas=25, creditos=None):
    """Sub + pago `en_proceso` REAL: `procesar_cobro` con `processed` sin `payment`."""
    sufijo = uuid.uuid4().hex[:10]
    preapproval = f"preap-res-{sufijo}"
    sub = db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion, mp_preapproval_id)
        VALUES (:t, :u, :p, 'activo', 8, 8, now() - interval '20 days',
                now() + interval '10 days', :mp) RETURNING id"""),
        {"t": escenario["tenant"], "u": escenario["alumnos"][indice],
         "p": escenario["plan"], "mp": preapproval}).scalar()
    db.commit()
    cobro_id = f"apcobro-res-{sufijo}"
    suscripciones_mp.procesar_cobro(db, {
        "id": cobro_id, "preapproval_id": preapproval, "status": "processed",
        "transaction_amount": 44000, "currency_id": "CLP",
        "date_created": datetime.now(timezone.utc).isoformat(),
    })
    db.execute(text("UPDATE pagos SET created_at = now() - (:h * interval '1 hour') "
                    "WHERE external_reference = :r"),
               {"h": horas, "r": f"ap:{cobro_id}"})
    if creditos is not None:
        db.execute(text("UPDATE suscripciones SET creditos_disponibles = :c "
                        "WHERE id = :i"), {"c": creditos, "i": sub})
    db.commit()
    return {"suscripcion": sub, "pago": f"ap:{cobro_id}", "cobro_id": cobro_id,
            "preapproval": preapproval}


def _resuelto(cobro_id, preapproval, *, estado_pago="approved"):
    """El cobro como lo devuelve MP al re-consultarlo (`processed` + `payment`)."""
    ahora = datetime.now(timezone.utc).isoformat()
    datos = {"id": cobro_id, "preapproval_id": preapproval, "status": "processed",
             "transaction_amount": 44000, "currency_id": "CLP",
             "date_created": ahora}
    if estado_pago:
        datos["payment"] = {"id": f"pago-{cobro_id}", "status": estado_pago,
                            "status_detail": "accredited",
                            "date_approved": ahora}
    return datos


def _pago(db, referencia):
    db.rollback()
    return db.execute(text(
        "SELECT estado, pagado_en, detalle_json FROM pagos "
        "WHERE external_reference = :r"), {"r": referencia}).first()


def _suscripcion(db, suscripcion_id):
    db.rollback()
    return db.execute(text(
        "SELECT estado, creditos_disponibles, fecha_expiracion FROM suscripciones "
        "WHERE id = :i"), {"i": suscripcion_id}).first()


def _resolver(escenario, db, **kwargs):
    return resolver_cobros_en_proceso(db, tenant_id=escenario["tenant"], **kwargs)


# ── a) 25 h + MP aprobado → se aplica el cobro ─────────────────────────────
def test_a_aprobado_aplica_el_cobro(db, escenario, leer):
    datos = _crear_en_proceso(db, escenario, creditos=0)
    antes = _suscripcion(db, datos["suscripcion"])
    assert antes.creditos_disponibles == 0
    leer.por_cobro[datos["cobro_id"]] = _resuelto(datos["cobro_id"],
                                                 datos["preapproval"])

    resumen = _resolver(escenario, db)

    assert (resumen["consultados"], resumen["aprobados"], resumen["rechazados"],
            resumen["sin_resultado"], resumen["errores"]) == (1, 1, 0, 0, 0)
    assert leer.llamadas == [datos["cobro_id"]]
    pago = _pago(db, datos["pago"])
    assert pago.estado == "aprobado"
    assert pago.pagado_en is not None
    despues = _suscripcion(db, datos["suscripcion"])
    assert despues.creditos_disponibles == 8, "se repone el cupo del plan"
    assert despues.fecha_expiracion > antes.fecha_expiracion, \
        "se extiende el periodo como en un cobro normal"


# ── b) 25 h + MP rechazado → sólo el pago cambia ───────────────────────────
def test_b_rechazado_marca_solo_el_pago(db, escenario, leer):
    datos = _crear_en_proceso(db, escenario)
    antes = _suscripcion(db, datos["suscripcion"])
    leer.por_cobro[datos["cobro_id"]] = _resuelto(datos["cobro_id"],
                                                 datos["preapproval"],
                                                 estado_pago="rejected")

    resumen = _resolver(escenario, db)

    assert (resumen["consultados"], resumen["aprobados"], resumen["rechazados"],
            resumen["sin_resultado"], resumen["errores"]) == (1, 0, 1, 0, 0)
    pago = _pago(db, datos["pago"])
    assert pago.estado == "rechazado"
    detalle = pago.detalle_json or {}
    assert detalle["resolucion_en_proceso"]["estado_mp"] == "rechazado"
    despues = _suscripcion(db, datos["suscripcion"])
    assert (despues.estado, despues.creditos_disponibles,
            despues.fecha_expiracion) == (antes.estado,
                                          antes.creditos_disponibles,
                                          antes.fecha_expiracion), \
        "la SUSCRIPCIÓN no se toca"


# ── c) 25 h + MP sigue `processed` sin payment → sin resultado ─────────────
def test_c_sin_resultado_no_cambia_nada(db, escenario, leer):
    datos = _crear_en_proceso(db, escenario)
    antes = _suscripcion(db, datos["suscripcion"])
    leer.por_cobro[datos["cobro_id"]] = _resuelto(datos["cobro_id"],
                                                 datos["preapproval"],
                                                 estado_pago=None)

    resumen = _resolver(escenario, db)

    assert (resumen["consultados"], resumen["aprobados"], resumen["rechazados"],
            resumen["sin_resultado"], resumen["errores"]) == (1, 0, 0, 1, 0)
    assert _pago(db, datos["pago"]).estado == "en_proceso"
    despues = _suscripcion(db, datos["suscripcion"])
    assert (despues.creditos_disponibles, despues.fecha_expiracion) == (
        antes.creditos_disponibles, antes.fecha_expiracion)


# ── d) 3 h → ni se consulta ────────────────────────────────────────────────
def test_d_menos_de_24_horas_no_se_consulta(db, escenario, leer):
    datos = _crear_en_proceso(db, escenario, horas=3)
    leer.por_cobro[datos["cobro_id"]] = _resuelto(datos["cobro_id"],
                                                 datos["preapproval"])

    resumen = _resolver(escenario, db)

    assert resumen == {"consultados": 0, "aprobados": 0, "rechazados": 0,
                       "sin_resultado": 0, "errores": 0}
    assert leer.llamadas == [], "un cobro reciente no se consulta"
    assert _pago(db, datos["pago"]).estado == "en_proceso"


def _contar_pagos(db, referencia):
    db.rollback()
    return db.execute(text(
        "SELECT count(*) FROM pagos WHERE external_reference = :r"),
        {"r": referencia}).scalar()


# ── e) resolver dos veces no duplica el cobro ni los créditos ──────────────
def test_e_resolver_dos_veces_no_duplica(db, escenario, leer):
    datos = _crear_en_proceso(db, escenario, creditos=0)
    leer.por_cobro[datos["cobro_id"]] = _resuelto(datos["cobro_id"],
                                                 datos["preapproval"])

    primero = _resolver(escenario, db)
    assert primero["aprobados"] == 1
    sub_1 = _suscripcion(db, datos["suscripcion"])
    assert sub_1.creditos_disponibles == 8

    segundo = _resolver(escenario, db)

    assert segundo["consultados"] == 0, "el pago ya no está en_proceso"
    assert segundo["aprobados"] == 0
    sub_2 = _suscripcion(db, datos["suscripcion"])
    assert (sub_2.creditos_disponibles, sub_2.fecha_expiracion) == (
        sub_1.creditos_disponibles, sub_1.fecha_expiracion), \
        "la segunda pasada no vuelve a sumar clases ni a extender el periodo"
    assert _contar_pagos(db, datos["pago"]) == 1


# ── f) ErrorMercadoPago en un pago → el lote sigue ─────────────────────────
def test_f_error_de_mp_no_aborta_el_lote(db, escenario, leer):
    primero = _crear_en_proceso(db, escenario, indice=0)
    segundo = _crear_en_proceso(db, escenario, indice=1)
    leer.errores[primero["cobro_id"]] = mp.ErrorMercadoPago("MP caído (simulado)")
    leer.por_cobro[segundo["cobro_id"]] = _resuelto(segundo["cobro_id"],
                                                   segundo["preapproval"])

    resumen = _resolver(escenario, db)

    assert (resumen["consultados"], resumen["aprobados"],
            resumen["errores"]) == (2, 1, 1)
    assert _pago(db, primero["pago"]).estado == "en_proceso"
    assert _pago(db, segundo["pago"]).estado == "aprobado"


# ── g) excepción no prevista en un pago → el lote sigue ────────────────────
def test_g_excepcion_no_prevista_no_aborta_el_lote(db, escenario, leer):
    primero = _crear_en_proceso(db, escenario, indice=0)
    segundo = _crear_en_proceso(db, escenario, indice=1)
    leer.errores[primero["cobro_id"]] = RuntimeError("fallo del SDK (simulado)")
    leer.por_cobro[segundo["cobro_id"]] = _resuelto(segundo["cobro_id"],
                                                   segundo["preapproval"])

    resumen = _resolver(escenario, db)

    assert (resumen["consultados"], resumen["aprobados"],
            resumen["errores"]) == (2, 1, 1)
    assert _pago(db, primero["pago"]).estado == "en_proceso"
    assert _pago(db, segundo["pago"]).estado == "aprobado"


# ── h) mientras está `en_proceso` no hay acceso ────────────────────────────
def test_h_sin_acceso_mientras_esta_en_proceso(db, escenario, leer):
    datos = _crear_en_proceso(db, escenario, creditos=0)

    fila = _pago(db, datos["pago"])
    assert fila.estado == "en_proceso" and fila.pagado_en is None
    sub = _suscripcion(db, datos["suscripcion"])
    assert sub.creditos_disponibles == 0, \
        "un cobro en_proceso NO repone clases"
    fecha_intacta = db.execute(text(
        "SELECT abs(extract(epoch FROM (fecha_expiracion - "
        "(now() + interval '10 days')))) < 120 FROM suscripciones WHERE id = :i"),
        {"i": datos["suscripcion"]}).scalar()
    assert fecha_intacta, "ni extiende el periodo (sigue a 10 días)"

    # Y si MP todavía no concluye, sigue exactamente igual.
    leer.por_cobro[datos["cobro_id"]] = _resuelto(datos["cobro_id"],
                                                 datos["preapproval"],
                                                 estado_pago=None)
    assert _resolver(escenario, db)["sin_resultado"] == 1
    sub_2 = _suscripcion(db, datos["suscripcion"])
    assert (sub_2.creditos_disponibles, sub_2.fecha_expiracion) == (
        sub.creditos_disponibles, sub.fecha_expiracion)
