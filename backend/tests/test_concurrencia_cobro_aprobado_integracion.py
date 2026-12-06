"""Concurrencia: un mismo cobro aprobado NO renueva dos veces (webhook vs job).

INTEGRACIÓN contra la rama TEST. Cada hilo abre su PROPIA `SessionLocal` (como la app
y el cron) y arranca con `threading.Barrier`, así los dos aplican el MISMO cobro a la
vez. Mercado Pago se mockea SIEMPRE (`leer_preapproval`,
`buscar_cobros_autorizados` y `leer_cobro_autorizado`): este archivo no sale a la red.

Casos:
  A) dos sesiones en paralelo aplican el mismo cobro con `procesar_cobro`;
  B) el `resolver_cobros_en_proceso` y un `procesar_cobro` con el mismo cobro;
  C) secuencial (dos veces seguidas) como control.

En los tres: **un solo pago**, `creditos_disponibles` repuesto UNA vez,
`fecha_expiracion` extendida UNA vez (~40 días, no ~70), la marca
`detalle_json['renovacion_aplicada']` en `true` y UN solo ingreso en caja.

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_concurrencia_cobro_aprobado_integracion.py -v --noconftest
"""
import sys
import threading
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

# Cobros que "devuelve MP" (se llena en cada escenario; el mock los busca acá).
COBROS_MP = {}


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
def sin_red(monkeypatch):
    """Mockea TODAS las funciones de red de MP con este archivo."""

    def _prohibido(*args, **kwargs):
        raise AssertionError("esta función de MP no debería llamarse acá")

    def _cobro(cobro_id):
        if cobro_id not in COBROS_MP:
            raise AssertionError(f"cobro {cobro_id!r} no mockeado")
        return dict(COBROS_MP[cobro_id])

    monkeypatch.setattr(mp, "leer_cobro_autorizado", _cobro)
    monkeypatch.setattr(mp, "leer_preapproval", _prohibido)
    monkeypatch.setattr(mp, "buscar_cobros_autorizados", _prohibido)
    yield
    COBROS_MP.clear()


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
    """Box propio + plan (8 créditos, $44.000) + un alumno."""
    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}"
    datos = {"sufijo": sufijo, "tenant": None, "plan": None, "alumno": None}
    datos["tenant"] = db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :pub, true, now()) RETURNING id"""),
        {"n": f"Box Conc {sufijo}", "s": f"box-conc-cob-{sufijo}".lower(),
         "pub": str(uuid.uuid4())}).scalar()
    datos["plan"] = db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, 8, false, 44000, 30, true, true) RETURNING id"""),
        {"t": datos["tenant"], "n": f"Plan ConcCob {sufijo}"}).scalar()
    datos["alumno"] = db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, created_at)
        VALUES (:t, :r, :nom, :c, 'x', 'alumno', true, 'activo', now())
        RETURNING id"""),
        {"t": datos["tenant"], "r": _rut_valido(),
         "nom": f"Alumno ConcCob {sufijo}",
         "c": f"conccob.{sufijo}@test.local"}).scalar()
    db.commit()

    yield datos

    db.rollback()
    for sql in (
        "DELETE FROM notificaciones WHERE alumno_id = :u",
        "DELETE FROM notificaciones_enviadas WHERE alumno_id = :u",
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
            db.execute(text(sql), {"t": datos["tenant"], "u": datos["alumno"]})
            db.commit()
        except Exception as error:  # pragma: no cover
            db.rollback()
            print(f"\n[WARN] limpieza: {error}")


# ── Helpers ─────────────────────────────────────────────────────────────────
def _crear(db, escenario, *, horas=25, creditos=0):
    """Sub `activo` (cupo 0, vence en 10 días) + pago `en_proceso` REAL + cobro aprobado."""
    sufijo = uuid.uuid4().hex[:10]
    preapproval = f"preap-conc-{sufijo}"
    sub = db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion, mp_preapproval_id)
        VALUES (:t, :u, :p, 'activo', 8, :cred, now() - interval '20 days',
                now() + interval '10 days', :mp) RETURNING id"""),
        {"t": escenario["tenant"], "u": escenario["alumno"],
         "p": escenario["plan"], "cred": creditos, "mp": preapproval}).scalar()
    db.commit()
    cobro_id = f"apcobro-conc-{sufijo}"
    # El pago nace 'en_proceso' por la RUTA REAL (`processed` sin `payment`).
    suscripciones_mp.procesar_cobro(db, {
        "id": cobro_id, "preapproval_id": preapproval, "status": "processed",
        "transaction_amount": 44000, "currency_id": "CLP",
        "date_created": datetime.now(timezone.utc).isoformat(),
    })
    db.execute(text("UPDATE pagos SET created_at = now() - (:h * interval '1 hour') "
                    "WHERE external_reference = :r"),
               {"h": horas, "r": f"ap:{cobro_id}"})
    db.commit()
    ahora = datetime.now(timezone.utc).isoformat()
    aprobado = {"id": cobro_id, "preapproval_id": preapproval,
                "status": "processed", "transaction_amount": 44000,
                "currency_id": "CLP", "date_created": ahora,
                "payment": {"id": f"pago-{cobro_id}", "status": "approved",
                            "status_detail": "accredited",
                            "date_approved": ahora}}
    COBROS_MP[cobro_id] = aprobado
    return {"suscripcion": sub, "pago": f"ap:{cobro_id}", "cobro_id": cobro_id,
            "cobro": aprobado, "preapproval": preapproval}


def _aplicar(cobro, resultados, errores, barrera):
    """Un hilo = UNA sesión propia, como el webhook y el cron."""
    from app.db.database import SessionLocal

    barrera.wait(timeout=30)
    sesion = SessionLocal()
    try:
        resultados.append(suscripciones_mp.procesar_cobro(sesion, dict(cobro)))
    except Exception as error:  # noqa: BLE001 - se reporta, no se oculta
        errores.append(f"{type(error).__name__}: {error}")
        sesion.rollback()
    finally:
        sesion.close()


def _resolver(escenario, barrera, res_resolver, errores):
    from app.db.database import SessionLocal

    barrera.wait(timeout=30)
    sesion = SessionLocal()
    try:
        res_resolver.append(resolver_cobros_en_proceso(
            sesion, tenant_id=escenario["tenant"]))
    except Exception as error:  # noqa: BLE001
        errores.append(f"{type(error).__name__}: {error}")
        sesion.rollback()
    finally:
        sesion.close()


def _estado(db, datos):
    """Conteos y fechas DESPUÉS, para afirmar y para el reporte."""
    db.rollback()
    fila = db.execute(text(
        "SELECT creditos_disponibles, fecha_expiracion, "
        "       extract(epoch FROM (fecha_expiracion - "
        "                          (now() + interval '40 days'))) "
        "FROM suscripciones WHERE id = :i"), {"i": datos["suscripcion"]}).first()
    pagos = db.execute(text("SELECT count(*) FROM pagos WHERE external_reference = :r"),
                       {"r": datos["pago"]}).scalar()
    marca = db.execute(text(
        "SELECT detalle_json->>'renovacion_aplicada' FROM pagos "
        "WHERE external_reference = :r"), {"r": datos["pago"]}).scalar()
    caja_marca = db.execute(text(
        "SELECT detalle_json->>'caja_registrada' FROM pagos "
        "WHERE external_reference = :r"), {"r": datos["pago"]}).scalar()
    caja = db.execute(text(
        "SELECT count(*) FROM transacciones_financieras WHERE referencia_tipo = "
        "'suscripcion' AND referencia_id = :i AND descripcion LIKE :q"),
        {"i": datos["suscripcion"], "q": f"%{datos['pago']}%"}).scalar()
    return {"creditos": fila.creditos_disponibles, "fecha": fila.fecha_expiracion,
            "dias_vs_40": round(float(fila[2]) / 86400, 2), "pagos": pagos,
            "marca": marca, "caja": caja, "caja_marca": caja_marca}


def _afirmar_una_sola_renovacion(db, datos):
    estado = _estado(db, datos)
    print(f"\n  estado final: {estado}")
    assert estado["pagos"] == 1, estado
    assert estado["creditos"] == 8, f"el cupo se repone UNA vez ({estado})"
    assert abs(estado["dias_vs_40"]) < 2, (
        f"la fecha se extendió UNA vez (~40 días desde hoy); "
        f"quedó a {estado['dias_vs_40']} días de ese punto")
    assert str(estado["marca"]).lower() == "true", estado
    assert estado["caja"] == 1, f"un solo ingreso en caja ({estado})"
    assert str(estado["caja_marca"]).lower() == "true", (
        f"la marca caja_registrada tiene que quedar en true ({estado})")


# ── A) dos sesiones en paralelo aplican el MISMO cobro ─────────────────────
def test_a_dos_sesiones_en_paralelo(db, escenario):
    datos = _crear(db, escenario)
    barrera = threading.Barrier(2)
    resultados, errores = [], []
    hilos = [threading.Thread(target=_aplicar,
                              args=(datos["cobro"], resultados, errores, barrera),
                              daemon=True) for _ in range(2)]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join(60)

    print(f"\n  procesar_cobro (2 sesiones): {resultados}")
    assert not errores, errores
    assert len(resultados) == 2, resultados
    _afirmar_una_sola_renovacion(db, datos)


# ── B) el webhook y el resolver, a la vez ──────────────────────────────────
def test_b_webhook_y_resolver_a_la_vez(db, escenario):
    datos = _crear(db, escenario, horas=25)   # el resolver lo toma (>24 h)
    barrera = threading.Barrier(2)
    resultados, res_resolver, errores = [], [], []
    hilos = [
        threading.Thread(target=_aplicar,
                         args=(datos["cobro"], resultados, errores, barrera),
                         daemon=True),
        threading.Thread(target=_resolver,
                         args=(escenario, barrera, res_resolver, errores),
                         daemon=True),
    ]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join(60)

    print(f"\n  procesar_cobro: {resultados} | resolver: {res_resolver}")
    assert not errores, errores
    assert len(res_resolver) == 1, res_resolver
    assert res_resolver[0]["errores"] == 0, res_resolver
    _afirmar_una_sola_renovacion(db, datos)


# ── C) secuencial: dos veces seguidas ──────────────────────────────────────
def test_c_secuencial_no_suma_dos_veces(db, escenario):
    from app.db.database import SessionLocal

    datos = _crear(db, escenario)
    resultados = []
    for _ in range(2):
        sesion = SessionLocal()
        try:
            resultados.append(
                suscripciones_mp.procesar_cobro(sesion, dict(datos["cobro"])))
        finally:
            sesion.close()

    print(f"\n  procesar_cobro (secuencial): {resultados}")
    assert len(resultados) == 2, resultados
    assert resultados[1] == suscripciones_mp.RESULTADO_DUPLICADO, (
        f"la segunda pasada tiene que ser idempotente ({resultados})")
    _afirmar_una_sola_renovacion(db, datos)


# ── D) dos sesiones en paralelo: UN solo ingreso en caja ───────────────────
def test_d_dos_sesiones_no_duplican_la_caja(db, escenario):
    """Foco en la CAJA: el lock del pago deja UN ingreso y la marca en `true`."""
    datos = _crear(db, escenario, creditos=0)
    barrera = threading.Barrier(2)
    resultados, errores = [], []
    hilos = [threading.Thread(target=_aplicar,
                              args=(datos["cobro"], resultados, errores, barrera),
                              daemon=True) for _ in range(2)]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join(60)

    estado = _estado(db, datos)
    print(f"\n  resultados: {resultados} | estado final: {estado}")
    assert not errores, errores
    assert len(resultados) == 2, resultados
    assert estado["caja"] == 1, f"UN solo ingreso en caja para el cobro ({estado})"
    assert str(estado["caja_marca"]).lower() == "true", estado
    _afirmar_una_sola_renovacion(db, datos)
