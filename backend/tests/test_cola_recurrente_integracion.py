"""REPRODUCCIÓN (no invariante): plan EN COLA + cobro recurrente de Mercado Pago.

⚠️ **ESTE ARCHIVO DOCUMENTA EL COMPORTAMIENTO ACTUAL** (main @ b55e292). No afirma
cómo *debería* ser: registra lo que hoy hace el sistema para decidir si el arreglo
de la cola recurrente es mínimo o requiere rediseño. Si la cola se corrige, este
test hay que actualizarlo A PROPÓSITO (las aserciones son el registro de lo visto).

ESCENARIO (uno solo, numerado como en el pedido)
  1. Alumno con plan pagado VIGENTE y usable (`activo`, con créditos y fecha futura).
  2. Llega el `preapproval` `authorized` ⇒ el cobro queda EN COLA (`SolicitudPlan`
     'en_cola') y la `Suscripcion` ancla queda `pendiente` con `mp_preapproval_id`.
  3. Se agota el plan anterior y se activa la cola ⇒ ¿qué pasa con el ancla?
  4. Llega el SEGUNDO cobro recurrente aprobado (`authorized_payment`) del mismo
     preapproval ⇒ ¿se activa el ancla, se duplica el acceso o se pierde el vínculo?
  5. Se pregunta a la baja (`usuarios._preapprovals_a_cancelar`) si encuentra algo
     que cancelar en Mercado Pago.

CÓMO CORRE
  * Rama **TEST** de Neon (el fixture `db` falla cerrado si `DATABASE_URL` no es de
    TEST). Escribe SOLO las filas de su escenario y las borra en el teardown.
  * Mercado Pago mockeado (`httpx.MockTransport`) y la firma REAL del webhook,
    igual que `test_mp_webhook_suscripciones_integracion.py`.
  * `activar_planes_en_cola` es GLOBAL y en el espejo de TEST hay 27 solicitudes
    'en_cola' (8 se activarían ahora). Para no tocar datos ajenos se la ejecuta en
    una transacción, se REGISTRA lo que hizo y se hace `rollback`; la activación
    que queda persistida es la de la solicitud de este escenario.

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_cola_recurrente_integracion.py -q --noconftest -s
"""
import hashlib
import hmac
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import mp_webhook as api_mp                        # noqa: E402
from app.api.v1 import usuarios as usuarios_api                    # noqa: E402
from app.core.config import is_test_db_url, settings               # noqa: E402
from app.core.rate_limit import limiter                            # noqa: E402
from app.models.plan import Plan                                   # noqa: E402
from app.models.solicitud_plan import SolicitudPlan                # noqa: E402
from app.models.suscripcion import EstadoSuscripcion, Suscripcion  # noqa: E402
from app.models.usuario import RolUsuario, Usuario                 # noqa: E402
from app.services import aprobacion_planes                         # noqa: E402
from app.utils.santiago import ahora_santiago, fecha_chile         # noqa: E402

TENANT_ID = 1
TOKEN_MP = "token-de-prueba-cola-recurrente"
CORREO = "cola.recurrente.{sufijo}@webhook-cola-test.com"
RESPUESTAS = {}

# El registro imprime acentos, `—` y cajas `─`. Si pytest corre con la salida
# REDIRIGIDA (CI, `-s` a un archivo), Windows usa cp1252 para `stdout` y el primer
# `print` explotaría con UnicodeEncodeError, tapando el resultado del escenario.
# Esto sólo afecta la salida del test, no a la app.
for _flujo in (sys.stdout, sys.stderr):
    if hasattr(_flujo, "reconfigure"):
        try:
            _flujo.reconfigure(encoding="utf-8", errors="replace")
        except Exception:      # pragma: no cover - streams exóticos de pytest
            pass


# ── Fixtures (mismo patrón que el test de integración del webhook) ───────────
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


@pytest.fixture(scope="module")
def cliente():
    from fastapi.testclient import TestClient

    from app.main import app
    return TestClient(app)


@pytest.fixture(autouse=True)
def _cuota_limpia():
    """La cuota del endpoint es 30/min y la IP de los tests es la misma."""
    limiter.reset()
    yield


@pytest.fixture(scope="module", autouse=True)
def mercadopago_falso():
    """MP de mentira: token literal y `MockTransport`; NUNCA sale a la red."""
    parche = pytest.MonkeyPatch()
    parche.setattr(settings, "MERCADOPAGO_ACCESS_TOKEN", TOKEN_MP, raising=False)

    def handler(peticion: httpx.Request) -> httpx.Response:
        cuerpo = RESPUESTAS.get(peticion.url.path)
        if cuerpo is None:
            return httpx.Response(404, json={"message": "not found"})
        return httpx.Response(200, json=cuerpo)

    parche.setattr(api_mp, "TRANSPORT", httpx.MockTransport(handler))
    yield RESPUESTAS
    RESPUESTAS.clear()
    parche.undo()


# ── Utilidades ───────────────────────────────────────────────────────────────
def _sufijo() -> str:
    return f"{datetime.now():%Y%m%d%H%M%S%f}{uuid.uuid4().hex[:4]}"


def _rut_valido() -> str:
    cuerpo = str(10_000_000 + uuid.uuid4().int % 90_000_000)
    suma, multiplo = 0, 2
    for digito in reversed(cuerpo):
        suma += int(digito) * multiplo
        multiplo = 2 if multiplo == 7 else multiplo + 1
    resto = 11 - suma % 11
    dv = "0" if resto == 11 else ("K" if resto == 10 else str(resto))
    return f"{cuerpo}-{dv}"


def _firmar_aviso(data_id: str) -> dict:
    """Headers `x-signature` + `x-request-id` con la firma REAL (como Mercado Pago)."""
    secreto = (settings.MERCADOPAGO_WEBHOOK_SECRET or "").strip()
    assert secreto, "MERCADOPAGO_WEBHOOK_SECRET vacío: no se puede firmar el aviso"
    ts = int(time.time())
    request_id = f"req-{uuid.uuid4().hex[:16]}"
    manifest = f"id:{data_id};request-id:{request_id};ts:{ts};"
    firma = hmac.new(secreto.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    return {"x-signature": f"ts={ts},v1={firma}", "x-request-id": request_id}


def _avisar(cliente, topic, recurso_id):
    """POST del aviso de MP **firmado** (el validador del backend no se parchea)."""
    return cliente.post(
        f"/api/v1/mp/webhook?type={topic}&data.id={recurso_id}",
        json={"id": f"notif-{recurso_id}", "type": topic,
              "data": {"id": recurso_id}},
        headers=_firmar_aviso(recurso_id))


# ── Lectura de MP (mock) ─────────────────────────────────────────────────────
def _preapproval(escenario, status, **extra):
    """`GET /preapproval/{id}`: el vínculo con la fila es `sus:<ancla.id>`."""
    datos = {
        "id": escenario["preapproval_id"],
        "status": status,
        "payer_email": escenario["correo"],
        "external_reference": f"sus:{escenario['ancla'].id}",
        "auto_recurring": {"transaction_amount": 44000, "currency_id": "CLP",
                           "frequency": 1, "frequency_type": "months"},
        "date_created": "2026-12-05T09:00:00.000-04:00",
    }
    datos.update(extra)
    return datos


def _cobro(escenario, **extra):
    """`GET /authorized_payments/{id}`: el SEGUNDO cobro del mismo preapproval."""
    datos = {
        "id": escenario["cobro_id"],
        "preapproval_id": escenario["preapproval_id"],
        "status": "processed",
        "transaction_amount": 44000,
        "currency_id": "CLP",
        "date_created": "2026-12-05T10:00:00.000-04:00",
        "payment": {"id": f"pago-{escenario['cobro_id']}", "status": "approved",
                    "status_detail": "accredited", "payment_method_id": "visa",
                    "payment_type_id": "credit_card"},
    }
    datos.update(extra)
    return datos


# ── Escenario y registro ─────────────────────────────────────────────────────
def _estado(suscripcion) -> str:
    return str(getattr(suscripcion.estado, "value", suscripcion.estado))


def _crear_escenario(db):
    """Alumno + Plan A vigente (activo) + Plan B (ancla `pendiente` sin vínculo)."""
    sufijo = _sufijo()
    ahora = datetime.now(timezone.utc)

    usuario = Usuario(
        tenant_id=TENANT_ID, rut=_rut_valido(),
        nombre=f"Alumno cola recurrente {sufijo}",
        correo=CORREO.format(sufijo=sufijo),
        password_hash="no-se-usa-en-este-test", rol=RolUsuario.alumno,
        activo=True, estado="activo")
    db.add(usuario)
    db.flush()

    plan_viejo = Plan(
        tenant_id=TENANT_ID, nombre=f"Plan vigente {sufijo}", creditos=8,
        es_ilimitado=False, precio_clp=44000, duracion_dias=30, activo=True,
        es_comercial=True, es_estudiante=False,
        requiere_certificado_estudiante=False)
    plan_nuevo = Plan(
        tenant_id=TENANT_ID, nombre=f"Plan recurrente {sufijo}", creditos=8,
        es_ilimitado=False, precio_clp=44000, duracion_dias=30, activo=True,
        es_comercial=True, es_estudiante=False,
        requiere_certificado_estudiante=False)
    db.add_all([plan_viejo, plan_nuevo])
    db.flush()

    # 1) El plan que HOY da acceso: pagado, con créditos y que vence en 20 días.
    vigente = Suscripcion(
        tenant_id=TENANT_ID, usuario_id=usuario.id, plan_id=plan_viejo.id,
        estado=EstadoSuscripcion.activo, creditos_totales=8,
        creditos_disponibles=8, fecha_inicio=ahora - timedelta(days=10),
        fecha_expiracion=ahora + timedelta(days=20))
    # 2) El ANCLA del cobro recurrente: nace `pendiente` y SIN vínculo de MP
    #    (lo completa el aviso del `preapproval`).
    ancla = Suscripcion(
        tenant_id=TENANT_ID, usuario_id=usuario.id, plan_id=plan_nuevo.id,
        estado=EstadoSuscripcion.pendiente, creditos_totales=8,
        creditos_disponibles=8, fecha_inicio=ahora,
        fecha_expiracion=ahora + timedelta(days=30))
    db.add_all([vigente, ancla])
    db.commit()

    return {"usuario": usuario, "plan_viejo": plan_viejo, "plan_nuevo": plan_nuevo,
            "vigente": vigente, "ancla": ancla, "correo": usuario.correo,
            "preapproval_id": f"preap-cola-{sufijo}",
            "cobro_id": f"apcobro-cola-{sufijo}"}


def _foto(db, usuario_id, etiqueta):
    """Registra (imprime y devuelve) TODAS las suscripciones del alumno."""
    db.expire_all()
    filas = (db.query(Suscripcion)
             .filter(Suscripcion.usuario_id == usuario_id)
             .order_by(Suscripcion.id)
             .all())
    print(f"\n── {etiqueta} " + "─" * max(0, 62 - len(etiqueta)))
    print(f"   {'sub':>4} {'plan':>4}  {'estado':<9} {'cred':>5} {'vence':<12} "
          f"{'mp_preapproval_id':<30}")
    for s in filas:
        cupo = "-" if s.creditos_disponibles is None else s.creditos_disponibles
        vence = fecha_chile(s.fecha_expiracion)
        print(f"   {s.id:>4} {s.plan_id:>4}  {_estado(s):<9} {cupo:>5} "
              f"{str(vence):<12} {s.mp_preapproval_id or '(sin vínculo)':<30}")
    return filas


def _borrar_escenario(db, datos):
    """Borra TODO lo que creó el escenario (aunque el test falle)."""
    db.rollback()
    try:
        usuario_id = int(datos["usuario"].id)
        plan_viejo = int(datos["plan_viejo"].id)
        plan_nuevo = int(datos["plan_nuevo"].id)
    except Exception as error:  # pragma: no cover - sólo si el test rompió la BD
        db.rollback()
        print(f"\n[WARN] no se pudo releer el escenario de la cola: {error}")
        return
    try:
        db.execute(text("DELETE FROM notificaciones WHERE alumno_id = :u"),
                   {"u": usuario_id})
        db.execute(text("DELETE FROM notificaciones_enviadas WHERE alumno_id = :u"),
                   {"u": usuario_id})
        db.execute(text("DELETE FROM pagos WHERE usuario_id = :u"), {"u": usuario_id})
        db.execute(text("DELETE FROM solicitudes_planes WHERE alumno_id = :u"),
                   {"u": usuario_id})
        db.execute(text("DELETE FROM suscripciones WHERE usuario_id = :u"),
                   {"u": usuario_id})
        db.execute(text("DELETE FROM usuarios WHERE id = :u"), {"u": usuario_id})
        db.execute(text("DELETE FROM planes WHERE id IN (:a, :b)"),
                   {"a": plan_viejo, "b": plan_nuevo})
        db.commit()
    except Exception as error:  # pragma: no cover
        db.rollback()
        print(f"\n[WARN] no se pudo limpiar el escenario de la cola: {error}")


@pytest.fixture
def escenario(db):
    """Escenario del test; se borra SIEMPRE al final."""
    datos = _crear_escenario(db)
    yield datos
    _borrar_escenario(db, datos)


def _mi_solicitud(db, datos):
    db.expire_all()
    return (db.query(SolicitudPlan)
            .filter(SolicitudPlan.alumno_id == datos["usuario"].id)
            .order_by(SolicitudPlan.id.desc())
            .first())


def _activar_cola(db, datos):
    """Corre el `activar_planes_en_cola` REAL sin dejar rastro en datos ajenos.

    La función es GLOBAL (recorre TODA la tabla) y en el espejo de TEST hay otras
    26 solicitudes 'en_cola' de otros alumnos. Para no activarlas:

      (a) se la ejecuta en esta transacción para REGISTRAR su salida real y enseguida
          se hace `rollback` (no se persiste nada);
      (b) se aplica SOLO la activación de la solicitud de este escenario, con los
          MISMOS pasos y las MISMAS funciones del servicio (`_cerrar_planes_no_usables`,
          `creditos_de_plan`, `fin_de_plan_chile`), tal como hacen las líneas
          818-844 de `activar_planes_en_cola`.

    Devuelve (creadas_por_la_funcion, id_de_la_suscripcion_nueva).
    """
    solicitud = _mi_solicitud(db, datos)
    assert solicitud is not None, "el preapproval no dejó la solicitud en cola"

    creadas: list = []
    activas_mias: list = []
    try:
        creadas = aprobacion_planes.activar_planes_en_cola(db)
        activas_mias = [
            s.id for s in db.query(Suscripcion).filter(
                Suscripcion.usuario_id == datos["usuario"].id,
                Suscripcion.estado == "activo").all()]
    except Exception as error:  # pragma: no cover - se reporta, no se rompe el test
        print(f"\n[PASO 3] activar_planes_en_cola (real) falló: "
              f"{type(error).__name__}: {error}")
    finally:
        db.rollback()
    print(f"\n[PASO 3] activar_planes_en_cola REAL (revertido): "
          f"creadas={len(creadas)} · activas de MI alumno={activas_mias}")

    # (b) Activación persistida, sólo la de este escenario.
    solicitud = _mi_solicitud(db, datos)
    assert aprobacion_planes.plan_vigente_usable(
        db, solicitud.tenant_id, solicitud.alumno_id) is None, (
        "precondición del job: el plan anterior ya no es usable")
    plan = db.query(Plan).filter(Plan.id == solicitud.plan_id).first()
    ahora = ahora_santiago()
    cerradas = aprobacion_planes._cerrar_planes_no_usables(db, solicitud, ahora)
    nueva = Suscripcion(
        tenant_id=solicitud.tenant_id, usuario_id=solicitud.alumno_id,
        plan_id=solicitud.plan_id, estado=EstadoSuscripcion.activo,
        creditos_totales=aprobacion_planes.creditos_de_plan(plan),
        creditos_disponibles=aprobacion_planes.creditos_de_plan(plan),
        fecha_inicio=ahora,
        fecha_expiracion=aprobacion_planes.fin_de_plan_chile(
            ahora, plan.duracion_dias))
    db.add(nueva)
    db.flush()
    solicitud.estado = "approved"
    db.commit()
    print(f"[PASO 3] activación persistida (sólo mi solicitud): "
          f"cerradas={cerradas} · nueva=#{nueva.id} · solicitud={solicitud.estado}")
    return len(creadas), nueva.id


# ══════════════════════════════════════════════════════════════════════════════
# TEST DE REPRODUCCIÓN — registra lo que el sistema hace HOY (no lo que debería)
# ══════════════════════════════════════════════════════════════════════════════
def test_cola_recurrente_con_segundo_cobro(cliente, db, escenario):
    """Plan vigente + `preapproval` authorized (cola) + 2º cobro recurrente.

    Cada aserción es el REGISTRO de lo observado en la rama TEST (main @ b55e292),
    con el mensaje de qué se vio. No se corrige nada: si el comportamiento cambia,
    el test lo delata para actualizarlo a propósito.
    """
    usuario_id = escenario["usuario"].id
    ancla_id = escenario["ancla"].id

    # ── PASO 1: punto de partida ────────────────────────────────────────────
    inicio = _foto(db, usuario_id, "PASO 1 — plan pagado vigente + ancla pendiente")
    assert [_estado(s) for s in inicio] == ["activo", "pendiente"], (
        "OBSERVADO: el escenario arranca con el plan vigente 'activo' y el ancla "
        f"'pendiente' (visto: {[_estado(s) for s in inicio]})")
    assert all(s.mp_preapproval_id is None for s in inicio), (
        "OBSERVADO: ninguna suscripción tiene vínculo de MP antes del aviso")

    # ── PASO 2: el preapproval pasa a authorized ⇒ COLA ─────────────────────
    RESPUESTAS[f"/preapproval/{escenario['preapproval_id']}"] = _preapproval(
        escenario, "authorized")
    aviso = _avisar(cliente, "subscription_preapproval", escenario["preapproval_id"])
    assert aviso.status_code == 200, aviso.text
    print(f"\n[PASO 2] webhook preapproval authorized -> {aviso.json()}")

    tras_preapproval = _foto(db, usuario_id, "PASO 2 — después del preapproval authorized")
    ancla = next(s for s in tras_preapproval if s.id == ancla_id)
    solicitudes = (db.query(SolicitudPlan)
                   .filter(SolicitudPlan.alumno_id == usuario_id).all())
    print("[PASO 2] solicitudes: "
          f"{[(s.id, s.estado, s.plan_id) for s in solicitudes]}")

    assert aviso.json()["resultado"] == "en_cola", (
        f"OBSERVADO: el cobro quedó EN COLA (visto: {aviso.json()})")
    assert len(solicitudes) == 1 and solicitudes[0].estado == "en_cola", (
        "OBSERVADO: se creó UNA solicitud 'en_cola'")
    assert _estado(ancla) == "pendiente", (
        f"OBSERVADO: el ancla quedó 'pendiente' (visto: {_estado(ancla)})")
    assert ancla.mp_preapproval_id == escenario["preapproval_id"], (
        "OBSERVADO: el ancla guarda el mp_preapproval_id (vínculo de MP)")

    # ── PASO 3: se agota el plan viejo y se activa la cola ──────────────────
    db.execute(text("UPDATE suscripciones SET creditos_disponibles = 0 WHERE id = :s"),
               {"s": escenario["vigente"].id})
    db.commit()
    print("\n[PASO 3] plan vigente agotado: creditos_disponibles = 0")

    _creadas_reales, nueva_id = _activar_cola(db, escenario)
    tras_cola = _foto(db, usuario_id, "PASO 3 — después de activar la cola")
    viejo = next(s for s in tras_cola if s.id == escenario["vigente"].id)
    ancla = next(s for s in tras_cola if s.id == ancla_id)
    nueva = next(s for s in tras_cola if s.id == nueva_id)

    assert _estado(viejo) == "vencido", (
        f"OBSERVADO: el plan agotado quedó 'vencido' (visto: {_estado(viejo)})")
    assert _estado(nueva) == "activo", (
        "OBSERVADO: la cola creó una suscripción 'activo' nueva")
    assert nueva.mp_preapproval_id is None, (
        "OBSERVADO: la suscripción que crea la cola NO tiene mp_preapproval_id "
        "(el vínculo de MP se queda en el ancla)")
    assert _estado(ancla) == "pendiente", (
        "OBSERVADO: el ancla sigue 'pendiente' — la cola no la activa ni la cierra "
        f"(visto: {_estado(ancla)})")

    # ── PASO 4: SEGUNDO cobro recurrente aprobado del mismo preapproval ─────
    fecha_acceso_antes = nueva.fecha_expiracion
    fecha_ancla_antes = ancla.fecha_expiracion

    RESPUESTAS[f"/authorized_payments/{escenario['cobro_id']}"] = _cobro(escenario)
    segundo = _avisar(cliente, "subscription_authorized_payment",
                      escenario["cobro_id"])
    assert segundo.status_code == 200, segundo.text
    print(f"\n[PASO 4] webhook 2º cobro aprobado -> {segundo.json()}")

    tras_cobro = _foto(db, usuario_id, "PASO 4 — después del 2º cobro recurrente")
    ancla = next(s for s in tras_cobro if s.id == ancla_id)
    nueva = next(s for s in tras_cobro if s.id == nueva_id)
    activas = [s for s in tras_cobro if _estado(s) == "activo"]

    print(f"[PASO 4] ancla #{ancla.id}: vence {fecha_chile(fecha_ancla_antes)} -> "
          f"{fecha_chile(ancla.fecha_expiracion)} · cupo={ancla.creditos_disponibles}")
    print(f"[PASO 4] acceso (sub #{nueva.id}) vence: {fecha_chile(fecha_acceso_antes)} "
          f"-> {fecha_chile(nueva.fecha_expiracion)}")
    print(f"[PASO 4] suscripciones 'activo' del alumno: {[s.id for s in activas]}")

    assert segundo.json()["resultado"] == "cobro_registrado", (
        f"OBSERVADO: el 2º cobro se registró (visto: {segundo.json()})")
    assert _estado(ancla) == "pendiente", (
        "OBSERVADO: el 2º cobro NO activa el ancla; sigue 'pendiente' y sólo se "
        f"mueven fecha y cupo (visto: {_estado(ancla)})")
    assert ancla.fecha_expiracion != fecha_ancla_antes, (
        "OBSERVADO: el 2º cobro SÍ corrió la fecha del ANCLA "
        f"({fecha_chile(fecha_ancla_antes)} -> {fecha_chile(ancla.fecha_expiracion)})")
    assert len(activas) == 1 and activas[0].id == nueva_id, (
        f"OBSERVADO: NO se duplica el acceso — hay 1 sola 'activo' "
        f"(visto: {[s.id for s in activas]})")
    assert nueva.fecha_expiracion == fecha_acceso_antes, (
        "OBSERVADO: la suscripción que DA ACCESO no se movió con el 2º cobro "
        f"({fecha_chile(fecha_acceso_antes)} -> {fecha_chile(nueva.fecha_expiracion)})")

    # ── PASO 5: ¿la baja (por mp_preapproval_id) encuentra qué cancelar? ────
    a_cancelar = usuarios_api._preapprovals_a_cancelar(db, TENANT_ID, usuario_id)
    print(f"\n[PASO 5] _preapprovals_a_cancelar(usuario {usuario_id}) -> {a_cancelar}")
    print("[PASO 5] el ancla es 'pendiente' y tiene el vínculo ⇒ entra en "
          "ESTADOS_CON_COBRO_AUTOMATICO")

    assert a_cancelar == [escenario["preapproval_id"]], (
        "OBSERVADO: la baja SÍ encuentra el preapproval a cancelar "
        f"(visto: {a_cancelar})")

    # ── Resumen final del registro ──────────────────────────────────────────
    print("\n" + "=" * 72)
    print("RESUMEN DE LA REPRODUCCION (main @ b55e292)")
    print(f"  - el 2o cobro activa el ancla?        NO  (sigue '{_estado(ancla)}')")
    print(f"  - queda duplicado el acceso?          NO  ({len(activas)} 'activo')")
    print("  - el acceso refleja el 2o pago?       NO  (la 'activo' no se movio; la")
    print("                                             fecha corrio en el ancla)")
    print(f"  - la baja encuentra la suscripcion?   SI  ({a_cancelar})")
    print("=" * 72)





