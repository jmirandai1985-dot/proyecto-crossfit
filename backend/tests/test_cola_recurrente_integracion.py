"""INVARIANTE del cobro recurrente EN COLA (hallazgo #3) — TEST real.

⚠️ Este archivo NACIÓ como reproducción (main @ b55e292) y registraba el
comportamiento roto: el cobro recurrente que quedaba en cola dejaba el
`mp_preapproval_id` en el ANCLA `pendiente`, la cola creaba otra fila `activo` SIN
vínculo y el 2º cobro mensual se acreditaba en el ancla ⇒ el alumno pagaba y la
suscripción que da acceso no se extendía nunca. Arreglado el traspaso
(`aprobacion_planes._traspasar_preapproval`), las aserciones ahora fijan el
INVARIANTE (el propio docstring pedía actualizarlas a propósito al corregir la cola).

ESCENARIO
  1. Alumno con plan pagado VIGENTE y usable (`activo`, con créditos y fecha futura).
  2. Llega el `preapproval` `authorized` ⇒ el cobro queda EN COLA (`SolicitudPlan`
     'en_cola') y la `Suscripcion` ancla queda `pendiente` con `mp_preapproval_id`.
  3. Se agota el plan anterior y el job activa la cola ⇒ el vínculo de MP pasa a la
     fila nueva (que da acceso) y el ancla queda `rechazado`, sin bloquear el índice
     único parcial 082.
  4. Llega el 2º cobro recurrente aprobado del mismo preapproval ⇒ renueva la fila
     ACTIVA; el ancla no se mueve y no hay dos filas `activo` del mismo preapproval.
  5. La baja (`usuarios._preapprovals_a_cancelar`) sigue encontrando qué cancelar.

CÓMO CORRE
  * Rama **TEST** de Neon (el fixture `db` falla cerrado si `DATABASE_URL` no es de
    TEST). Escribe SOLO las filas de su escenario y las borra en el teardown.
  * Mercado Pago mockeado (`httpx.MockTransport`) y la firma REAL del webhook.
  * La activación la hace `activar_planes_en_cola` **REAL**, restringida a la
    solicitud de este escenario: ver `_activar_cola` (las solicitudes 'en_cola' de
    otros alumnos se "aparcan" dentro de la misma transacción y se devuelven antes
    del commit; la lógica de la función no se toca ni se replica).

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
from sqlalchemy import text, update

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
from app.services import suscripciones_mp                          # noqa: E402
from app.utils.santiago import fecha_chile, fin_de_plan_chile      # noqa: E402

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
        db.execute(text("DELETE FROM pagos_eventos WHERE recurso_id LIKE :pre"),
                   {"pre": f"%{datos['preapproval_id']}%"})
        # Ingresos en caja del cobro recurrente (hallazgo #4: una por cobro).
        db.execute(text("DELETE FROM transacciones_financieras "
                        "WHERE referencia_tipo = 'suscripcion' "
                        "  AND referencia_id IN "
                        "      (SELECT id FROM suscripciones WHERE usuario_id = :u)"),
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


def _pagos(db, usuario_id):
    """Cobros del alumno (el commit lo hizo el WEBHOOK, en otra sesión)."""
    from app.models.pago import Pago

    db.expire_all()
    return (db.query(Pago).filter(Pago.usuario_id == usuario_id)
            .order_by(Pago.id).all())


def _suscripcion(db, suscripcion_id):
    """Relee UNA suscripción (el commit lo hizo el WEBHOOK, en otra sesión)."""
    db.expire_all()
    return (db.query(Suscripcion)
            .filter(Suscripcion.id == suscripcion_id).first())


def _activar_cola(db, datos):
    """Corre el `activar_planes_en_cola` REAL, restringido a MI solicitud.

    La función es GLOBAL (recorre toda la tabla y en TEST hay otras solicitudes
    'en_cola' de otros alumnos), y su lógica NO se toca ni se replica. Para que
    procese sólo la solicitud de este escenario, dentro de la MISMA transacción:

      1. se "aparcan" las solicitudes de los DEMÁS (`estado='pending'`, un valor
         válido del modelo): las otras sesiones no ven el cambio (MVCC: no hay
         commit) y así la función no las activa;
      2. se llama a la función REAL, que ahora sólo ve la mía;
      3. se devuelve cada solicitud ajena a 'en_cola' ANTES del `commit`, así que
         las filas ajenas quedan exactamente como estaban (sin cambio neto).

    Lo que se persiste es la activación que hizo la función real, con sus pasos
    reales (`_cerrar_planes_no_usables`, la `Suscripcion` nueva, el traspaso del
    preapproval, la notificación y el correo).

    Devuelve la lista de ids de las suscripciones creadas.
    """
    alumno_id = datos["usuario"].id
    solicitud = _mi_solicitud(db, datos)
    assert solicitud is not None, "el preapproval no dejó la solicitud en cola"
    assert solicitud.estado == "en_cola", (
        f"precondición: mi solicitud tiene que estar 'en_cola' (visto: "
        f"{solicitud.estado})")

    ajenas = [fila[0] for fila in db.query(SolicitudPlan.id).filter(
        SolicitudPlan.estado == "en_cola",
        SolicitudPlan.alumno_id != alumno_id).all()]
    print(f"\n[PASO 3] solicitudes 'en_cola' de otros alumnos que se aparcan: "
          f"{len(ajenas)}")

    if ajenas:
        db.execute(update(SolicitudPlan)
                   .where(SolicitudPlan.id.in_(ajenas))
                   .values(estado="pending"))
        db.flush()

    try:
        creadas = aprobacion_planes.activar_planes_en_cola(db)
    finally:
        if ajenas:
            db.execute(update(SolicitudPlan)
                       .where(SolicitudPlan.id.in_(ajenas))
                       .values(estado="en_cola"))
            db.flush()

    db.commit()
    print(f"[PASO 3] activar_planes_en_cola REAL -> creadas={creadas}")
    return creadas


# ══════════════════════════════════════════════════════════════════════════════
# TEST DE REPRODUCCIÓN — registra lo que el sistema hace HOY (no lo que debería)
# ══════════════════════════════════════════════════════════════════════════════
def test_cola_recurrente_con_segundo_cobro(cliente, db, escenario):
    """Plan vigente + `preapproval` authorized (cola) + 2º cobro recurrente.

    Invariante del hallazgo #3: al activarse la cola, el `mp_preapproval_id` pasa a
    la suscripción que da acceso (el ancla queda `rechazado`), así que el cobro
    mensual siguiente RENUEVA esa fila. Sin el traspaso, el cobro se acreditaba en
    el ancla `pendiente` y el alumno pagaba sin recibir el mes.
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

    # ── PASO 2b: el PRIMER cobro del preapproval (el de la autorización) ─────
    # D1: paga el PRIMER MES, que es justo el que quedó EN COLA ⇒ se registra con
    # `renovacion_motivo="incluido_en_apertura"` y NO extiende nada. Queda con
    # `referencia_id` del ancla (la fila activa todavía no existe), así que el
    # "primer cobro" se cuenta POR PREAPPROVAL (hallazgo #1 + #3).
    fecha_ancla_inicial = escenario["ancla"].fecha_expiracion
    primer_cobro = f"{escenario['cobro_id']}-mes1"
    RESPUESTAS[f"/authorized_payments/{primer_cobro}"] = _cobro(
        escenario, id=primer_cobro,
        payment={"id": f"pago-{primer_cobro}", "status": "approved",
                 "status_detail": "accredited", "payment_method_id": "visa",
                 "payment_type_id": "credit_card"})
    primero = _avisar(cliente, "subscription_authorized_payment", primer_cobro)
    assert primero.status_code == 200, primero.text
    print(f"\n[PASO 2b] webhook 1er cobro (el del mes en cola) -> {primero.json()}")
    assert primero.json()["resultado"] == "cobro_registrado"

    ancla = _suscripcion(db, ancla_id)
    assert ancla.fecha_expiracion == fecha_ancla_inicial, (
        "el PRIMER cobro no extiende el mes que quedó en cola (D1): "
        f"{fecha_chile(fecha_ancla_inicial)} -> {fecha_chile(ancla.fecha_expiracion)}")
    pagos_del_ancla = [p for p in _pagos(db, usuario_id)
                       if p.referencia_id == ancla_id]
    assert len(pagos_del_ancla) == 1, (
        f"el primer cobro se guarda contra el ancla (visto: {len(pagos_del_ancla)})")
    assert pagos_del_ancla[0].detalle_json.get("renovacion_motivo") == \
        suscripciones_mp.MOTIVO_INCLUIDO_EN_APERTURA, (
        "el primer cobro queda marcado como incluido en la apertura "
        f"(visto: {pagos_del_ancla[0].detalle_json})")

    # ── PASO 3: se agota el plan viejo y se activa la cola ──────────────────
    db.execute(text("UPDATE suscripciones SET creditos_disponibles = 0 WHERE id = :s"),
               {"s": escenario["vigente"].id})
    db.commit()
    print("\n[PASO 3] plan vigente agotado: creditos_disponibles = 0")

    creadas = _activar_cola(db, escenario)
    tras_cola = _foto(db, usuario_id, "PASO 3 — después de activar la cola")
    assert len(creadas) == 1, (
        "la activación restringida tiene que crear SÓLO mi suscripción "
        f"(creadas={creadas})")
    nueva_id = creadas[0]
    viejo = next(s for s in tras_cola if s.id == escenario["vigente"].id)
    ancla = next(s for s in tras_cola if s.id == ancla_id)
    nueva = next(s for s in tras_cola if s.id == nueva_id)

    assert _estado(viejo) == "vencido", (
        f"el plan agotado tiene que quedar 'vencido' (visto: {_estado(viejo)})")
    assert _estado(nueva) == "activo", (
        "la cola crea una suscripción 'activo' nueva")
    # ── Hallazgo #3: el vínculo de MP pasa a la fila que DA ACCESO ──
    assert nueva.mp_preapproval_id == escenario["preapproval_id"], (
        "la suscripción que da acceso tiene que quedar VINCULADA al preapproval "
        f"(visto: {nueva.mp_preapproval_id!r})")
    assert _estado(ancla) == "rechazado", (
        "el ancla se cierra como 'rechazado' (libera el índice único parcial 082 "
        f"sin borrar historial; visto: {_estado(ancla)})")
    assert ancla.mp_preapproval_id is None, (
        "el ancla no puede quedarse con el vínculo (es UNIQUE y ya lo tiene la "
        f"fila activa; visto: {ancla.mp_preapproval_id!r})")
    # Un solo dueño del preapproval y ninguna fila `pendiente` que bloquee un alta.
    duenios = [s.id for s in tras_cola
               if s.mp_preapproval_id == escenario["preapproval_id"]]
    assert duenios == [nueva_id], (
        f"dos filas no pueden reclamar el mismo preapproval (visto: {duenios})")
    pendientes = [s.id for s in tras_cola if _estado(s) == "pendiente"]
    assert pendientes == [], (
        "no queda ancla 'pendiente' del mismo alumno+plan: el índice único parcial "
        f"082 queda libre para un alta nueva (visto: {pendientes})")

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
        f"el 2º cobro se registra (visto: {segundo.json()})")
    assert _estado(ancla) == "rechazado", (
        f"el ancla queda cerrada, sin recibir la extensión (visto: {_estado(ancla)})")
    assert ancla.fecha_expiracion == fecha_ancla_antes, (
        "el 2º cobro NO puede correr la fecha del ancla: ya no es la fila vinculada "
        f"({fecha_chile(fecha_ancla_antes)} -> {fecha_chile(ancla.fecha_expiracion)})")
    assert len(activas) == 1 and activas[0].id == nueva_id, (
        f"NO se duplica el acceso — hay 1 sola 'activo' (visto: "
        f"{[s.id for s in activas]})")
    # ── Hallazgo #3: el cobro mensual RENUEVA la fila que da acceso ──
    assert nueva.fecha_expiracion > fecha_acceso_antes, (
        "el 2º cobro tiene que EXTENDER la suscripción que da acceso "
        f"({fecha_chile(fecha_acceso_antes)} -> {fecha_chile(nueva.fecha_expiracion)})")
    assert fecha_chile(nueva.fecha_expiracion) == fecha_chile(fin_de_plan_chile(
        fecha_chile(fecha_acceso_antes), escenario["plan_nuevo"].duracion_dias)), (
        "la extensión usa la MISMA regla de siempre (un periodo más desde el "
        f"vencimiento vigente; visto: {fecha_chile(nueva.fecha_expiracion)})")

    # ── PASO 5: ¿la baja (por mp_preapproval_id) encuentra qué cancelar? ────
    a_cancelar = usuarios_api._preapprovals_a_cancelar(db, TENANT_ID, usuario_id)
    print(f"\n[PASO 5] _preapprovals_a_cancelar(usuario {usuario_id}) -> {a_cancelar}")
    print("[PASO 5] el ancla es 'pendiente' y tiene el vínculo ⇒ entra en "
          "ESTADOS_CON_COBRO_AUTOMATICO")

    assert a_cancelar == [escenario["preapproval_id"]], (
        "OBSERVADO: la baja SÍ encuentra el preapproval a cancelar "
        f"(visto: {a_cancelar})")

    # ── Resumen final ───────────────────────────────────────────────────────
    print("\n" + "=" * 72)
    print("RESUMEN DEL INVARIANTE (hallazgo #3)")
    print(f"  - el vínculo de MP quedó en la fila de acceso?  SI  (sub #{nueva.id})")
    print(f"  - el ancla quedó cerrada sin vínculo?           SI  ({_estado(ancla)})")
    print(f"  - queda duplicado el acceso?                    NO  ({len(activas)} 'activo')")
    print("  - el acceso refleja el 2º pago?                 SI  (la 'activo' se movió)")
    print(f"  - la baja encuentra la suscripción?             SI  ({a_cancelar})")
    print("=" * 72)





