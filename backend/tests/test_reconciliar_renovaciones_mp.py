"""Conciliación diaria de renovaciones de Mercado Pago (`renovacion_aplicada = false`).

El webhook guarda el pago y aplica la renovación aparte: si la renovación falla, el
cobro queda registrado con `pagos.detalle_json["renovacion_aplicada"] = false` y
Mercado Pago no vuelve a mandar el aviso. Ese pendiente lo levanta
`maintenance/reconciliar_renovaciones_mp.py`, y esto es lo que se prueba acá:

  1. DRY-RUN (default): informa el cobro pendiente y NO escribe nada.
  2. `aplicar=True`: renueva una vez (fecha + cupo); una segunda pasada no renueva.
  3. Dos conciliaciones SIMULTÁNEAS: sólo una renueva (bloqueo `FOR UPDATE` sobre la
     suscripción + relectura de la marca DENTRO del bloqueo).
  4. Filtro: un pago aprobado SIN la marca (anterior a esta función) y un cobro de
     Checkout Pro no se tocan.

Corre contra la MISMA rama TEST que ve la API (`is_test_db_url` falla cerrado) y
borra todo lo que crea. No llama a Mercado Pago: trabaja sobre filas de
`pagos`/`suscripciones`.

    cd backend && py -3.12 -m pytest tests/test_reconciliar_renovaciones_mp.py -q
"""
import sys
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.config import is_test_db_url, settings                  # noqa: E402
from app.models.pago import Pago                                    # noqa: E402
from app.models.plan import Plan                                    # noqa: E402
from app.models.suscripcion import EstadoSuscripcion, Suscripcion    # noqa: E402
from app.models.usuario import RolUsuario, Usuario                   # noqa: E402
from app.utils.santiago import (                                     # noqa: E402
    fecha_chile, fin_de_plan_chile, fin_del_dia_chile, hoy_santiago,
)
from maintenance.reconciliar_renovaciones_mp import (                # noqa: E402
    _conciliar_pago, reconciliar,
)

TENANT_ID = 1
CORREO = "rec.mp.{sufijo}@reconciliacion-test.com"


def _sufijo() -> str:
    return f"{datetime.now():%Y%m%d%H%M%S%f}{uuid.uuid4().hex[:4]}"


def _rut_valido() -> str:
    """RUT chileno válido y único (módulo 11), sin depender de datos de TEST."""
    cuerpo = str(10_000_000 + uuid.uuid4().int % 90_000_000)
    suma, multiplo = 0, 2
    for digito in reversed(cuerpo):
        suma += int(digito) * multiplo
        multiplo = 2 if multiplo == 7 else multiplo + 1
    resto = 11 - suma % 11
    dv = "0" if resto == 11 else ("K" if resto == 10 else str(resto))
    return f"{cuerpo}-{dv}"


@pytest.fixture(scope="module")
def db():
    """Sesión contra la MISMA rama TEST que ve la API (falla cerrado)."""
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad "
                    "(define ENVIRONMENT=test / revisa .env.test)")
    print("\n[OK] base de datos de TEST confirmada\n")
    sesion = SessionLocal()
    yield sesion
    sesion.close()


def _crear_pago(db, *, con_marca=True, marcador=False, estado_pago="aprobado",
                referencia=None, duracion_dias=30, plan_creditos=8,
                creditos_suscripcion=0):
    """Alumno + plan + suscripción + cobro recurrente en el estado indicado.

    `con_marca=False` reproduce un pago ANTERIOR a esta función (renovó en la misma
    transacción con el código viejo): no tiene la clave en `detalle_json`.
    """
    sufijo = _sufijo()
    ahora = datetime.now(timezone.utc)
    vencimiento = fin_del_dia_chile(hoy_santiago() - timedelta(days=1))

    usuario = Usuario(
        tenant_id=TENANT_ID, rut=_rut_valido(),
        nombre=f"Alumno conciliación MP {sufijo}",
        correo=CORREO.format(sufijo=sufijo),
        password_hash="no-se-usa-en-este-test", rol=RolUsuario.alumno,
        activo=True, estado="activo")
    db.add(usuario)
    db.flush()

    plan = Plan(
        tenant_id=TENANT_ID, nombre=f"Plan conciliación MP {sufijo}",
        creditos=plan_creditos, es_ilimitado=False, precio_clp=44000,
        duracion_dias=duracion_dias, activo=True, es_comercial=True,
        es_estudiante=False, requiere_certificado_estudiante=False)
    db.add(plan)
    db.flush()

    preapproval_id = f"preap-rec-{sufijo}"
    suscripcion = Suscripcion(
        tenant_id=TENANT_ID, usuario_id=usuario.id, plan_id=plan.id,
        estado=EstadoSuscripcion.activo,
        creditos_totales=creditos_suscripcion,
        creditos_disponibles=creditos_suscripcion,
        fecha_inicio=ahora, fecha_expiracion=vencimiento,
        mp_preapproval_id=preapproval_id, mp_estado="authorized")
    db.add(suscripcion)
    db.flush()

    cobro_id = f"apcobro-{sufijo}"
    detalle = {"id": cobro_id, "preapproval_id": preapproval_id,
               "status": "processed", "transaction_amount": 44000,
               "payment": {"id": f"pago-{cobro_id}", "status": "approved"}}
    if con_marca:
        detalle["renovacion_aplicada"] = marcador
    pago = Pago(
        tenant_id=TENANT_ID, usuario_id=usuario.id, concepto="membresia",
        referencia_tipo="suscripcion", referencia_id=suscripcion.id,
        monto_clp=44000, moneda="CLP", estado=estado_pago,
        proveedor="mercadopago",
        external_reference=referencia or f"ap:{cobro_id}",
        pagado_en=ahora if estado_pago == "aprobado" else None,
        detalle_json=detalle)
    db.add(pago)
    db.commit()

    return {"usuario": usuario, "plan": plan, "suscripcion": suscripcion,
            "pago": pago, "vencimiento_previo": vencimiento}


def _borrar(db, datos):
    """Borra TODO lo que creó `_crear_pago`, aunque el test haya fallado."""
    db.rollback()
    try:
        usuario_id = int(datos["usuario"].id)
        plan_id = int(datos["plan"].id)
    except Exception as error:  # pragma: no cover - sólo si el test rompió la BD
        db.rollback()
        print(f"\n[WARN] no se pudo releer el escenario de conciliación: {error}")
        return
    try:
        # Primero lo que apunta al usuario (FKs): los AVISOS del comprobante que
        # escribe la renovación (campana y correo) y los cobros.
        db.execute(text("DELETE FROM notificaciones WHERE alumno_id = :u"),
                   {"u": usuario_id})
        db.execute(text("DELETE FROM notificaciones_enviadas WHERE alumno_id = :u"),
                   {"u": usuario_id})
        db.execute(text("DELETE FROM pagos WHERE usuario_id = :u"),
                   {"u": usuario_id})
        db.execute(text("DELETE FROM suscripciones WHERE usuario_id = :u"),
                   {"u": usuario_id})
        db.execute(text("DELETE FROM usuarios WHERE id = :u"), {"u": usuario_id})
        db.execute(text("DELETE FROM planes WHERE id = :p"), {"p": plan_id})
        db.commit()
    except Exception as error:  # pragma: no cover - sólo si el test rompe la BD
        db.rollback()
        print(f"\n[WARN] no se pudo limpiar el escenario de conciliación: {error}")


@pytest.fixture(scope="module", autouse=True)
def _sin_restos_de_corridas_anteriores(db):
    """Purga escenarios que dejó una corrida anterior cortada (mismo correo).

    La renovación ahora crea también avisos (`notificaciones`), así que si el
    cleanup de un test se interrumpe las filas quedan y la FK impide borrar el
    usuario. Se limpia SOLO lo que crea este archivo (correo `rec.mp.*@…`).
    """
    correos = ("SELECT id FROM usuarios "
               "WHERE correo LIKE 'rec.mp.%@reconciliacion-test.com'")
    planes = ("SELECT id FROM planes "
              "WHERE nombre LIKE 'Plan conciliación MP %'")
    for tabla, columna, sub in (
        ("notificaciones", "alumno_id", correos),
        ("notificaciones_enviadas", "alumno_id", correos),
        ("pagos", "usuario_id", correos),
        ("suscripciones", "usuario_id", correos),
    ):
        db.execute(text(f"DELETE FROM {tabla} WHERE {columna} IN ({sub})"))
    db.execute(text(f"DELETE FROM usuarios WHERE id IN ({correos})"))
    db.execute(text(f"DELETE FROM planes WHERE id IN ({planes})"))
    db.commit()
    yield



@pytest.fixture
def crear_pago(db):
    """Fábrica del escenario; limpia todo al final (aunque el test falle)."""
    creados = []

    def _crear(**parametros):
        datos = _crear_pago(db, **parametros)
        creados.append(datos)
        return datos

    yield _crear
    for datos in creados:
        _borrar(db, datos)


def _suscripcion(db, suscripcion_id):
    """Relee la fila: los `commit` los hizo la conciliación, en otra sesión."""
    db.rollback()
    return (db.query(Suscripcion)
            .filter(Suscripcion.id == suscripcion_id).first())


def _pago(db, pago_id):
    """Relee la fila del pago (incluida la marca de `detalle_json`)."""
    db.rollback()
    return db.query(Pago).filter(Pago.id == pago_id).first()


# ── 1. DRY-RUN (default) ────────────────────────────────────────────────────
def test_dry_run_no_escribe_nada(db, crear_pago):
    """Sin `--aplicar` el job sólo informa: no toca la fecha, el cupo ni la marca."""
    datos = crear_pago(marcador=False)
    suscripcion_id = datos["suscripcion"].id
    pago_id = datos["pago"].id

    resumen = reconciliar(tenant_id=TENANT_ID, aplicar=False)

    assert resumen["modo"] == "dry_run"
    assert resumen["errores"] == 0
    assert resumen["renovados"] == 0
    assert resumen["simulados"] >= 1            # mi cobro está entre los pendientes

    suscripcion = _suscripcion(db, suscripcion_id)
    assert fecha_chile(suscripcion.fecha_expiracion) == fecha_chile(
        datos["vencimiento_previo"])
    assert suscripcion.creditos_disponibles == 0
    assert _pago(db, pago_id).detalle_json["renovacion_aplicada"] is False


# ── 2. `--aplicar` ──────────────────────────────────────────────────────────
def test_aplicar_renueva_una_sola_vez(db, crear_pago):
    """`--aplicar` renueva una vez; volver a correrlo no renueva de nuevo."""
    datos = crear_pago(marcador=False)
    suscripcion_id = datos["suscripcion"].id
    pago_id = datos["pago"].id

    resumen = reconciliar(tenant_id=TENANT_ID, aplicar=True)
    assert resumen["errores"] == 0
    assert resumen["renovados"] >= 1

    suscripcion = _suscripcion(db, suscripcion_id)
    assert suscripcion.fecha_expiracion == fin_de_plan_chile(
        hoy_santiago(), datos["plan"].duracion_dias)
    assert suscripcion.creditos_disponibles == 8
    assert _pago(db, pago_id).detalle_json["renovacion_aplicada"] is True

    # Segunda pasada: ya no está pendiente, así que no se mueve nada.
    renovada = suscripcion.fecha_expiracion
    reconciliar(tenant_id=TENANT_ID, aplicar=True)
    suscripcion = _suscripcion(db, suscripcion_id)
    assert suscripcion.fecha_expiracion == renovada
    assert suscripcion.creditos_disponibles == 8


# ── 3. Dos conciliaciones SIMULTÁNEAS ───────────────────────────────────────
def test_dos_conciliaciones_simultaneas_renuevan_una_sola_vez(db, crear_pago):
    """El `FOR UPDATE` + la relectura de la marca dejan UNA sola renovación."""
    datos = crear_pago(marcador=False)
    pago_id = datos["pago"].id
    suscripcion_id = datos["suscripcion"].id
    resultados = []
    barrera = threading.Barrier(2)
    candado = threading.Lock()

    def _correr():
        barrera.wait(timeout=30)
        detalle = _conciliar_pago(pago_id, True)
        with candado:
            resultados.append(detalle["resultado"])

    hilos = [threading.Thread(target=_correr) for _ in range(2)]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join(timeout=60)

    assert not any(hilo.is_alive() for hilo in hilos), (
        "un hilo no terminó: ¿deadlock o timeout del bloqueo?")
    assert sorted(resultados) == ["renovado", "ya_aplicada"]

    # UNA sola extensión: renovar dos veces habría sumado otro periodo encima.
    suscripcion = _suscripcion(db, suscripcion_id)
    assert suscripcion.fecha_expiracion == fin_de_plan_chile(
        hoy_santiago(), datos["plan"].duracion_dias)
    assert _pago(db, pago_id).detalle_json["renovacion_aplicada"] is True


# ── 4. Filtro: lo que NO se toca ────────────────────────────────────────────
def test_no_toca_pagos_sin_marca_ni_cobros_de_checkout_pro(db, crear_pago):
    """Un pago del código VIEJO (sin la clave) y un Checkout Pro no se concilian."""
    viejo = crear_pago(con_marca=False)          # aprobado, sin la clave
    checkout = crear_pago(marcador=False, referencia=f"pedido-{_sufijo()}")

    resumen = reconciliar(tenant_id=TENANT_ID, aplicar=True)
    assert resumen["errores"] == 0

    for datos in (viejo, checkout):
        suscripcion = _suscripcion(db, datos["suscripcion"].id)
        assert fecha_chile(suscripcion.fecha_expiracion) == fecha_chile(
            datos["vencimiento_previo"])
        assert suscripcion.creditos_disponibles == 0

    assert "renovacion_aplicada" not in _pago(db, viejo["pago"].id).detalle_json
    assert _pago(
        db, checkout["pago"].id).detalle_json["renovacion_aplicada"] is False

    # Ni siquiera llamando al reintento directo: sin un `false` EXPLÍCITO no renueva.
    detalle = _conciliar_pago(viejo["pago"].id, True)
    assert detalle["resultado"] == "ya_aplicada"
    assert fecha_chile(_suscripcion(
        db, viejo["suscripcion"].id).fecha_expiracion) == fecha_chile(
            viejo["vencimiento_previo"])
