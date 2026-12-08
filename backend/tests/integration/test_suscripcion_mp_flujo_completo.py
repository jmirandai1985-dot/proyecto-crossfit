"""
Integración del FLUJO COMPLETO de la suscripción recurrente con Mercado Pago,
SIN depender del sandbox externo de MP ni del navegador (MP 100% mockeado).

QUÉ PRUEBA (el flujo, paso a paso)
----------------------------------
1. `crear_suscripcion_mp(...)` —con el `crear_preapproval` de MP MOCKEADO— crea en
   la base una `Suscripcion` en estado `pendiente` y guarda el `mp_preapproval_id`
   que devolvería Mercado Pago (`"preapproval-test-123"`).
2. `procesar_preapproval(...)` con un aviso `authorized` SIMULADO (el body que MP
   manda por el webhook) aplica la autorización del cobro recurrente.
3. La suscripción queda en estado `activo`.
4. El `mp_preapproval_id` sigue guardado (es el vínculo con MP que usa el webhook).
5. La `fecha_inicio` se ACTUALIZA al momento de la autorización: `_abrir_periodo`
   reabre el periodo cuando MP autoriza —no cuando el alumno abrió el checkout—.

POR QUÉ BASE TEST REAL (y no un doble)
--------------------------------------
`crear_suscripcion_mp` COMMITEA la fila (su id arma `external_reference = sus:<id>`)
y `procesar_preapproval` la vuelve a buscar por su `mp_preapproval_id`. Un doble de
sesión tendría que reimplementar esas consultas; con filas reales el vínculo se
prueba de verdad. El fixture `db` falla CERRADO si `DATABASE_URL` no es una rama de
TEST (`is_test_db_url`) y el escenario borra TODO lo que crea, aunque el test falle.

Nada sale a la red: `crear_preapproval` se mockea (no hay `POST /preapproval`), no se
usa el navegador y el camino `authorized` no manda correos (`EMAIL_MODO=noop` de
todos modos, y `procesar_preapproval` autorizado no notifica).

Correr (aislado, sin servidor ni suite completa):
    cd backend && python -m pytest tests/integration/test_suscripcion_mp_flujo_completo.py -q --noconftest -s
"""
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[2]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.config import is_test_db_url, settings                     # noqa: E402
from app.models.pago import Pago                                         # noqa: E402
from app.models.plan import Plan                                         # noqa: E402
from app.models.suscripcion import EstadoSuscripcion, Suscripcion        # noqa: E402
from app.models.usuario import RolUsuario, Usuario                       # noqa: E402
from app.services import mercadopago_cliente as mp                       # noqa: E402
from app.services import suscripciones_mp                                # noqa: E402
from app.utils.santiago import fecha_chile, hoy_santiago                # noqa: E402

TENANT_ID = 1
# Lo que devuelve el mock de MP (lo que `crear_suscripcion_mp` debe guardar).
PREAPPROVAL_ID = "preapproval-test-123"
INIT_POINT = "https://www.mercadopago.cl/subscriptions/checkout?test=1"
PRECIO = 44000           # CLP del plan mensual de prueba


def _sufijo() -> str:
    """Sufijo único para correo/plan (varias corridas no chocan entre sí)."""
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


# ── Fixtures ─────────────────────────────────────────────────────────────────
@pytest.fixture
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


@pytest.fixture
def escenario(db):
    """Alumno + plan MENSUAL + una compra APROBADA previa (guarda D5). Se borra todo.

    La compra aprobada (`Pago` en estado `aprobado`) es lo que satisface la guarda
    D5 de `crear_suscripcion_mp` (`_tiene_compra_aprobada`): sin ella, el alta
    responde 409 "requiere compra previa" ANTES de crear nada.
    """
    sufijo = _sufijo()

    usuario = Usuario(
        tenant_id=TENANT_ID, rut=_rut_valido(),
        nombre=f"Alumno flujo MP {sufijo}",
        correo=f"flujo.mp.{sufijo}@flujo-suscripcion-test.com",
        password_hash="no-se-usa-en-este-test", rol=RolUsuario.alumno,
        activo=True, estado="activo")
    db.add(usuario)
    db.flush()

    # Plan MENSUAL (duracion_dias=30): es el único que admite cobro recurrente.
    plan = Plan(
        tenant_id=TENANT_ID, nombre=f"Plan mensual MP {sufijo}",
        creditos=8, es_ilimitado=False, precio_clp=PRECIO, duracion_dias=30,
        activo=True, es_comercial=True, es_estudiante=False,
        requiere_certificado_estudiante=False)
    db.add(plan)
    db.flush()

    # Compra aprobada previa (guarda D5). `external_reference` es UNIQUE.
    pago = Pago(
        tenant_id=TENANT_ID, usuario_id=usuario.id, concepto="membresia",
        monto_clp=PRECIO, estado="aprobado",
        external_reference=f"flujo-test-{sufijo}")
    db.add(pago)
    db.commit()

    datos = {"usuario": usuario, "plan": plan, "pago": pago}
    try:
        yield datos
    finally:
        _borrar_escenario(db, datos)


def _borrar_escenario(db, datos):
    """Borra TODO lo que creó `escenario` (y la suscripción del alta), aunque falle."""
    db.rollback()
    try:
        usuario_id = int(datos["usuario"].id)
        plan_id = int(datos["plan"].id)
    except Exception as error:  # pragma: no cover - sólo si el test rompió la BD
        db.rollback()
        print(f"\n[WARN] no se pudo releer el escenario del flujo MP: {error}")
        return
    try:
        # Primero lo que apunta al usuario (FKs): avisos, cobros y suscripción.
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
        print(f"\n[WARN] no se pudo limpiar el escenario del flujo MP: {error}")


@pytest.fixture
def mp_mockeado(monkeypatch):
    """Mercado Pago de mentira: pasarela encendida + `crear_preapproval` mockeado.

    Devuelve la lista de llamadas a `crear_preapproval` para inspeccionar el payload
    que el alta le pasa a MP. NUNCA se llama a la API de MP (no hay red).
    """
    monkeypatch.setattr(settings, "MERCADOPAGO_HABILITADO", True, raising=False)
    monkeypatch.setattr(settings, "MERCADOPAGO_ACCESS_TOKEN", "TEST-token-flujo",
                        raising=False)
    monkeypatch.setattr(settings, "MERCADOPAGO_MODO", "test", raising=False)
    # Enciende el cobro automático SÓLO para este test (default `False`, fail-closed).
    monkeypatch.setattr(settings, "MP_SUSCRIPCION_RECURRENTE_HABILITADA", True,
                        raising=False)

    llamadas = []

    def _crear_preapproval(*, suscripcion_id, motivo, email, monto_clp, referencia):
        llamadas.append({
            "suscripcion_id": suscripcion_id, "motivo": motivo, "email": email,
            "monto_clp": monto_clp, "referencia": referencia})
        return PREAPPROVAL_ID, INIT_POINT

    monkeypatch.setattr(mp, "crear_preapproval", _crear_preapproval)
    return llamadas


# ── El flujo completo ───────────────────────────────────────────────────────
def test_flujo_completo_preapproval_authorized_activa_la_suscripcion(
        db, escenario, mp_mockeado):
    """Alta `pendiente` -> aviso `authorized` -> `activo` + vínculo + fecha reabierta."""
    usuario = escenario["usuario"]
    plan = escenario["plan"]

    # ── 1. ALTA vía crear_suscripcion_mp (MP mockeado) ──────────────────────
    resultado = suscripciones_mp.crear_suscripcion_mp(
        db,
        current_user={"usuario_id": usuario.id, "tenant_id": TENANT_ID,
                      "rol": "alumno", "correo": usuario.correo},
        plan_id=plan.id)

    suscripcion_id = resultado["suscripcion_id"]
    assert resultado["estado"] == "pendiente"
    assert resultado["init_point"] == INIT_POINT

    # El alta pasó a MP la referencia `sus:<id>`, el correo del alumno y el monto.
    assert len(mp_mockeado) == 1
    assert mp_mockeado[0]["suscripcion_id"] == suscripcion_id
    assert mp_mockeado[0]["referencia"] == f"sus:{suscripcion_id}"
    assert mp_mockeado[0]["email"] == usuario.correo
    assert mp_mockeado[0]["monto_clp"] == PRECIO

    db.expire_all()
    suscripcion = (db.query(Suscripcion)
                   .filter(Suscripcion.id == suscripcion_id)
                   .first())
    assert suscripcion is not None, "el alta tiene que haber creado la fila"
    assert suscripcion.estado is EstadoSuscripcion.pendiente
    assert suscripcion.mp_preapproval_id == PREAPPROVAL_ID, \
        "el id de MP se guarda en el alta"

    # Simulamos que el alumno abandonó el checkout unos días: dejamos la
    # `fecha_inicio` del alta en el PASADO. Al autorizar, `_abrir_periodo` la tiene
    # que reabrir (el periodo arranca cuando MP autoriza, no al abrir el checkout).
    suscripcion.fecha_inicio = datetime.now(timezone.utc) - timedelta(days=5)
    db.commit()
    inicio_antes = suscripcion.fecha_inicio

    # ── 2. AVISO `authorized` SIMULADO (body del webhook de MP) ─────────────
    aviso = {
        "id": PREAPPROVAL_ID,
        "status": "authorized",
        "external_reference": f"sus:{suscripcion_id}",
        "payer_email": usuario.correo,
    }
    resultado_proc = suscripciones_mp.procesar_preapproval(db, aviso)
    assert resultado_proc == suscripciones_mp.RESULTADO_ACTUALIZADA

    # ── 3/4/5. Releemos la fila (el commit lo hizo el servicio) ─────────────
    db.expire_all()
    suscripcion = (db.query(Suscripcion)
                   .filter(Suscripcion.id == suscripcion_id)
                   .first())

    # 3. Estado del negocio: `activo`.
    assert suscripcion.estado is EstadoSuscripcion.activo

    # 4. El vínculo con MP sigue guardado (lo usa el webhook para encontrar la fila).
    assert suscripcion.mp_preapproval_id == PREAPPROVAL_ID

    # 5. La `fecha_inicio` se ACTUALIZÓ a la autorización (dejó de ser la vieja).
    assert suscripcion.fecha_inicio > inicio_antes, \
        "la autorización tiene que reabrir el periodo (fecha_inicio al día)"
    assert fecha_chile(suscripcion.fecha_inicio) == hoy_santiago()
    # El periodo quedó abierto: expira en el futuro, un mes después del inicio.
    assert suscripcion.fecha_expiracion > suscripcion.fecha_inicio

    # Traza de MP y sincronización, como en el webhook real.
    assert suscripcion.mp_estado == "authorized"
    assert suscripcion.mp_sincronizado_en is not None

