"""Cierre de suscripciones `pendiente` por silencio (punto B de la auditoría).

INTEGRACIÓN contra la app real y la rama TEST (la fixture `db` falla cerrado si
`DATABASE_URL` no es de TEST). Mercado Pago se mockea SIEMPRE:
`mercadopago_cliente.leer_preapproval` se reemplaza por un espía, así que este
archivo NUNCA sale a la red. `MP_SUSCRIPCION_RECURRENTE_HABILITADA` no interviene
(sigue en false y no se toca: el job no la usa).

Regla que se fija (Jebbus): `pendiente` + más de 7 días ⇒ se le pregunta a MP.
  a) 8 días, MP 'cancelled'  → `rechazado` + `mp_estado='cancelled'`
  b) 8 días, MP 'paused'     → `rechazado` + `mp_estado='paused'`
  c) 8 días, MP 'pending'    → no cambia
  d) 8 días, MP 'authorized' → no cambia
  e) 3 días, MP 'cancelled'  → no cambia (no llega a los 7 días: NI se pregunta)
  f) 8 días, MP lanza `ErrorMercadoPago` → no cambia y el resumen cuenta el error
  g) 8 días, sin `mp_preapproval_id`     → no cambia y no se pregunta a MP
  h) después del `rechazado` se puede crear OTRA `pendiente` del mismo alumno+plan:
     el índice único parcial 082 (`uq_suscripciones_pendiente_por_alumno_plan`) ya
     no la bloquea (y sigue vivo para el resto: dos `pendiente` chocan).
  i) CARRERA: el webhook ACTIVA la fila mientras MP responde 'cancelled' → el job no
     la pisa (escritura condicional: `sin_cambios`, la fila queda 'activo').
  j) Una excepción que NO es `ErrorMercadoPago` en la primera fila cuenta en
     `errores` y el lote sigue: la segunda se cierra igual.

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_cerrar_pendientes_por_silencio_integracion.py -q --noconftest
"""
import sys
import uuid
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services import mercadopago_cliente as mp                     # noqa: E402
from app.services.cerrar_pendientes_por_silencio import (             # noqa: E402
    DIAS_POR_DEFECTO,
    cerrar_pendientes_por_silencio,
)


# ── Fixtures ────────────────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def db():
    """Sesión contra la MISMA rama TEST que ve la app (falla cerrado)."""
    from app.core.config import is_test_db_url, settings
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad")
    sesion = SessionLocal()
    yield sesion
    sesion.close()


class _LeerPreapproval:
    """Espía de `mercadopago_cliente.leer_preapproval` (cero red).

    Anota los ids consultados y responde `status`; si `error` está cargado, lo lanza
    (es lo que hace el cliente real cuando MP no responde). `errores_por_llamada`
    permite un error distinto por consulta (o `None` para responder normalmente) y
    `antes_de_responder` simula lo que hace el WEBHOOK mientras MP responde.
    """

    def __init__(self):
        self.ids = []
        self.status = "cancelled"
        self.error = None
        self.errores_por_llamada = []
        self.antes_de_responder = None

    def __call__(self, preapproval_id):
        self.ids.append(preapproval_id)
        if self.errores_por_llamada:
            error = self.errores_por_llamada.pop(0)
            if error is not None:
                raise error
        if self.error is not None:
            raise self.error
        if self.antes_de_responder is not None:
            self.antes_de_responder(preapproval_id)
        return {"id": preapproval_id, "status": self.status}


@pytest.fixture
def leer(monkeypatch):
    """Sustituye `leer_preapproval`: NUNCA se llama a Mercado Pago de verdad."""
    espia = _LeerPreapproval()
    monkeypatch.setattr(mp, "leer_preapproval", espia)
    return espia


# ── Helpers de datos ────────────────────────────────────────────────────────
def _rut_valido() -> str:
    """RUT chileno válido y único (módulo 11)."""
    cuerpo = str(10_000_000 + uuid.uuid4().int % 90_000_000)
    suma, multiplo = 0, 2
    for digito in reversed(cuerpo):
        suma += int(digito) * multiplo
        multiplo = 2 if multiplo == 7 else multiplo + 1
    resto = 11 - suma % 11
    dv = "0" if resto == 11 else ("K" if resto == 10 else str(resto))
    return f"{cuerpo}-{dv}"


def _insertar_usuario(db, tenant_id, correo):
    return db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, created_at)
        VALUES (:t, :r, :nom, :c, 'x', 'alumno', true, 'activo', now())
        RETURNING id"""),
        {"t": tenant_id, "r": _rut_valido(), "nom": f"Alumno {correo}",
         "c": correo}).scalar()


def _insertar_plan(db, tenant_id, nombre):
    return db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, 20, false, 40000, 30, true, true) RETURNING id"""),
        {"t": tenant_id, "n": nombre}).scalar()


def _insertar_suscripcion(db, tenant_id, usuario_id, plan_id, *, dias,
                          estado="pendiente", mp_preapproval_id=None):
    """Fila con `created_at` de hace `dias` (la antigüedad que mira el job)."""
    return db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion,
                                   mp_preapproval_id, created_at)
        VALUES (:t, :u, :p, :e, 20, 20, now() - (:d * interval '1 day'),
                now() + interval '20 days', :mp, now() - (:d * interval '1 day'))
        RETURNING id"""),
        {"t": tenant_id, "u": usuario_id, "p": plan_id, "e": estado, "d": dias,
         "mp": mp_preapproval_id}).scalar()


def _suscripcion(db, suscripcion_id):
    """(estado, mp_estado, created_at) leídos de la BD, sin caché del ORM."""
    db.rollback()
    db.expire_all()
    return db.execute(text(
        "SELECT estado, mp_estado, created_at FROM suscripciones WHERE id = :i"),
        {"i": suscripcion_id}).first()


def _pendientes(db, usuario_id, plan_id):
    db.rollback()
    return [fila[0] for fila in db.execute(text(
        "SELECT id FROM suscripciones "
        "WHERE usuario_id = :u AND plan_id = :p AND estado = 'pendiente'"),
        {"u": usuario_id, "p": plan_id}).all()]


@pytest.fixture
def escenario(db):
    """Box propio con UN plan y un alumno: cada test crea su suscripción."""
    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}"
    datos = {"sufijo": sufijo, "tenant": None, "plan": None, "alumno": None}
    try:
        datos["tenant"] = db.execute(text("""
            INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
            VALUES (:n, :s, :pub, true, now()) RETURNING id"""),
            {"n": f"Box Silencio {sufijo}", "s": f"box-sil-{sufijo}".lower(),
             "pub": str(uuid.uuid4())}).scalar()
        datos["plan"] = _insertar_plan(db, datos["tenant"], f"Plan Sil {sufijo}")
        datos["alumno"] = _insertar_usuario(
            db, datos["tenant"], f"sil.{sufijo}@test.local")
        db.commit()
    except Exception:
        db.rollback()
        raise

    yield datos

    db.rollback()
    try:
        for tabla in ("notificaciones", "notificaciones_enviadas"):
            db.execute(text(
                f"DELETE FROM {tabla} WHERE alumno_id IN "
                "(SELECT id FROM usuarios WHERE tenant_id = :t)"),
                {"t": datos["tenant"]})
        for tabla in ("pagos", "auditoria", "suscripciones", "usuarios", "planes"):
            db.execute(text(f"DELETE FROM {tabla} WHERE tenant_id = :t"),
                       {"t": datos["tenant"]})
        db.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": datos["tenant"]})
        db.commit()
    except Exception as error:  # pragma: no cover - sólo si el test rompió la BD
        db.rollback()
        print(f"\n[WARN] no se pudo limpiar el escenario de silencio: {error}")


def _crear(escenario, db, *, dias=8, preapproval=True):
    """Suscripción `pendiente` de hace `dias`, con o sin `mp_preapproval_id`."""
    preapproval_id = f"preap-sil-{uuid.uuid4().hex[:10]}" if preapproval else None
    suscripcion_id = _insertar_suscripcion(
        db, escenario["tenant"], escenario["alumno"], escenario["plan"],
        dias=dias, mp_preapproval_id=preapproval_id)
    db.commit()
    return {"suscripcion": suscripcion_id, "preapproval": preapproval_id}


def _cerrar(escenario, db, **kwargs):
    """Corre el servicio ACOTADO al box del test (no toca filas de otros)."""
    return cerrar_pendientes_por_silencio(db, tenant_id=escenario["tenant"], **kwargs)


def test_la_ventana_de_silencio_son_siete_dias():
    """La regla de negocio (Jebbus) es 7 días: no se toca sin querer."""
    assert DIAS_POR_DEFECTO == 7


# ── a) MP 'cancelled' → rechazado ───────────────────────────────────────────
def test_cancelled_cierra_la_pendiente(db, escenario, leer):
    datos = _crear(escenario, db, dias=8)
    leer.status = "cancelled"

    resumen = _cerrar(escenario, db)

    assert resumen == {"cerradas": 1, "sin_cambios": 0, "errores": 0}
    assert leer.ids == [datos["preapproval"]]
    fila = _suscripcion(db, datos["suscripcion"])
    assert fila.estado == "rechazado"
    assert fila.mp_estado == "cancelled"


# ── b) MP 'paused' → rechazado ──────────────────────────────────────────────
def test_paused_cierra_la_pendiente(db, escenario, leer):
    datos = _crear(escenario, db, dias=8)
    leer.status = "paused"

    resumen = _cerrar(escenario, db)

    assert resumen == {"cerradas": 1, "sin_cambios": 0, "errores": 0}
    fila = _suscripcion(db, datos["suscripcion"])
    assert (fila.estado, fila.mp_estado) == ("rechazado", "paused")


# ── c)/d) MP sigue viva ('pending' / 'authorized') → no se toca ─────────────
@pytest.mark.parametrize("status", ["pending", "authorized"])
def test_mp_sigue_viva_no_se_toca(db, escenario, leer, status):
    datos = _crear(escenario, db, dias=8)
    leer.status = status

    resumen = _cerrar(escenario, db)

    assert resumen == {"cerradas": 0, "sin_cambios": 1, "errores": 0}
    assert leer.ids == [datos["preapproval"]], "se preguntó a MP"
    fila = _suscripcion(db, datos["suscripcion"])
    assert (fila.estado, fila.mp_estado) == ("pendiente", None)


# ── e) menos de 7 días → no se toca ni se pregunta ──────────────────────────
def test_menos_de_siete_dias_no_se_toca_ni_se_pregunta(db, escenario, leer):
    datos = _crear(escenario, db, dias=3)
    leer.status = "cancelled"

    resumen = _cerrar(escenario, db)

    assert resumen == {"cerradas": 0, "sin_cambios": 0, "errores": 0}
    assert leer.ids == [], "no se consulta MP por una pendiente reciente"
    assert _suscripcion(db, datos["suscripcion"]).estado == "pendiente"


# ── f) MP falla → no se toca y el resumen cuenta el error ───────────────────
def test_si_mp_falla_no_se_toca_y_cuenta_el_error(db, escenario, leer):
    datos = _crear(escenario, db, dias=8)
    leer.error = mp.ErrorMercadoPago("MP caído (simulado)")

    resumen = _cerrar(escenario, db)

    assert resumen == {"cerradas": 0, "sin_cambios": 0, "errores": 1}
    assert leer.ids == [datos["preapproval"]]
    fila = _suscripcion(db, datos["suscripcion"])
    assert (fila.estado, fila.mp_estado) == ("pendiente", None), \
        "sin OK de MP no se cierra: se reintenta al día siguiente"


# ── g) sin mp_preapproval_id → no se toca y no se pregunta ──────────────────
def test_sin_preapproval_no_se_toca_ni_se_pregunta(db, escenario, leer):
    datos = _crear(escenario, db, dias=8, preapproval=False)

    resumen = _cerrar(escenario, db)

    assert resumen == {"cerradas": 0, "sin_cambios": 1, "errores": 0}
    assert leer.ids == [], "sin preapproval no hay nada que preguntar a MP"
    fila = _suscripcion(db, datos["suscripcion"])
    assert (fila.estado, fila.mp_estado) == ("pendiente", None)


# ── h) el 'rechazado' libera el índice único parcial 082 ────────────────────
def test_el_rechazado_libera_el_indice_unico(db, escenario, leer):
    """Tras el cierre, otra `pendiente` del mismo alumno+plan entra sin chocar."""
    vieja = _crear(escenario, db, dias=8)
    leer.status = "cancelled"

    assert _cerrar(escenario, db)["cerradas"] == 1
    assert _suscripcion(db, vieja["suscripcion"]).estado == "rechazado", \
        "la fila vieja NO se borra: queda como histórico"

    # Antes esto habría violado `uq_suscripciones_pendiente_por_alumno_plan`.
    nueva = _insertar_suscripcion(
        db, escenario["tenant"], escenario["alumno"], escenario["plan"], dias=0,
        mp_preapproval_id=f"preap-sil-{uuid.uuid4().hex[:10]}")
    db.commit()
    assert _pendientes(db, escenario["alumno"], escenario["plan"]) == [nueva]

    # El índice sigue VIVO: una SEGUNDA pendiente del mismo alumno+plan choca.
    with pytest.raises(IntegrityError):
        _insertar_suscripcion(
            db, escenario["tenant"], escenario["alumno"], escenario["plan"],
            dias=0, mp_preapproval_id=f"preap-sil-{uuid.uuid4().hex[:10]}")
        db.commit()
    db.rollback()
    assert _pendientes(db, escenario["alumno"], escenario["plan"]) == [nueva]


# ── i) carrera: el webhook activa la fila mientras MP responde ──────────────
def test_no_sobrescribe_una_fila_activada_durante_la_consulta(db, escenario, leer):
    """Entre la consulta a MP y el cierre puede correr el webhook: no se pisa."""
    datos = _crear(escenario, db, dias=8)
    leer.status = "cancelled"

    def _webhook_activa(_preapproval_id):
        # Lo que hace `procesar_preapproval` con un 'authorized': la fila pasa a
        # 'activo' con su PROPIO commit (otra transacción ya confirmada).
        db.execute(text("UPDATE suscripciones SET estado = 'activo' WHERE id = :i"),
                   {"i": datos["suscripcion"]})
        db.commit()

    leer.antes_de_responder = _webhook_activa

    resumen = _cerrar(escenario, db)

    assert resumen == {"cerradas": 0, "sin_cambios": 1, "errores": 0}
    fila = _suscripcion(db, datos["suscripcion"])
    assert fila.estado == "activo", "el job NO pisa lo que escribió el webhook"
    assert fila.mp_estado is None, "tampoco le escribe la traza de MP encima"


# ── j) un error inesperado no aborta el lote ────────────────────────────────
def test_un_error_inesperado_no_aborta_el_lote(db, escenario, leer):
    """Una fila que revienta cuenta en `errores` y las demás se cierran igual."""
    primera = _crear(escenario, db, dias=8)
    # Segundo ALUMNO del mismo box y plan: dos `pendiente` del mismo alumno+plan
    # chocarían con el índice único parcial 082.
    otro = _insertar_usuario(db, escenario["tenant"],
                             f"sil2.{escenario['sufijo']}@test.local")
    db.commit()
    preap2 = f"preap-sil-{uuid.uuid4().hex[:10]}"
    segunda = _insertar_suscripcion(
        db, escenario["tenant"], otro, escenario["plan"], dias=8,
        mp_preapproval_id=preap2)
    db.commit()

    # 1ª consulta: un error que NO es `ErrorMercadoPago`; 2ª: MP dice 'cancelled'.
    leer.errores_por_llamada = [RuntimeError("fallo del SDK (simulado)"), None]
    leer.status = "cancelled"

    resumen = _cerrar(escenario, db)

    assert resumen == {"cerradas": 1, "sin_cambios": 0, "errores": 1}
    assert leer.ids == [primera["preapproval"], preap2], "se siguió con la 2ª fila"
    assert _suscripcion(db, primera["suscripcion"]).estado == "pendiente"
    fila2 = _suscripcion(db, segunda)
    assert (fila2.estado, fila2.mp_estado) == ("rechazado", "cancelled"), \
        "el lote no se abortó: la fila siguiente se cerró igual"
