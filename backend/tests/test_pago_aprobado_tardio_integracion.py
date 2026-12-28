"""Pago APROBADO de Mercado Pago: los flujos que necesitan Postgres (INTEGRACION).

Compañero de `tests/test_pago_aprobado_tardio_unit.py` (que es sin base). Acá se
prueba contra la base de TEST lo que no se puede simular con dobles:

  * (g) un pago NORMAL (`pendiente` -> `approved`) dentro de los 10 min sigue
    activando el plan, UNA sola vez (la suscripción, la transacción y el evento),
    y un segundo aviso del mismo cobro devuelve `duplicado`;
  * (c/d) un `approved` sobre un pago ya cerrado (`expirado`+`expirada`, o
    `rechazado`+`rejected`) deja el pago `aprobado` con su `payment_id`, el evento
    con `pago_id`, la alerta `pago_aprobado_solicitud_rechazada` EN
    `notificaciones` (columna `tipo` VARCHAR(60), migración 111) y NO crea la
    suscripción;
  * (h) un intento `iniciado` de 11 min se expira y después se puede abrir un
    cobro NUEVO (sin el error "ya tienes un pago en curso").

`mp.leer_pago` y `mp.crear_preferencia` se monkeypatchean: NO hay llamadas a
Mercado Pago. Se saltea si la base no es la de TEST (`ENVIRONMENT=test`).

Correr (Jebbus, en TEST):
    cd backend && ENVIRONMENT=test py -3.12 -m pytest tests/test_pago_aprobado_tardio_integracion.py -q
"""
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import func, text

_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.core.config import is_test_db_url, settings                  # noqa: E402
from app.models.notificacion import Notificacion                     # noqa: E402
from app.models.pago import Pago, PagoEvento                         # noqa: E402
from app.models.plan import Plan                                     # noqa: E402
from app.models.solicitud_plan import SolicitudPlan                  # noqa: E402
from app.models.suscripcion import EstadoSuscripcion, Suscripcion    # noqa: E402
from app.models.transaccion_financiera import TransaccionFinanciera  # noqa: E402
from app.models.usuario import RolUsuario, Usuario                   # noqa: E402
from app.services import mercadopago_cliente as mp                   # noqa: E402
from app.services import pagos as svc                                # noqa: E402

pytestmark = pytest.mark.skipif(
    not is_test_db_url(settings.DATABASE_URL),
    reason="Integracion: necesita la base de TEST (ENVIRONMENT=test)",
)

TENANT_ID = 1
TIPOS_ALERTA_ADMIN = ("pago_aprobado_solicitud_rechazada", "plan_pagado_online")


@pytest.fixture()
def db():
    from app.db.database import SessionLocal
    sesion = SessionLocal()
    try:
        yield sesion
    finally:
        sesion.close()


def _sufijo():
    return f"{datetime.now():%Y%m%d%H%M%S%f}"


def _crear_alumno(db):
    sufijo = _sufijo()
    usuario = Usuario(
        tenant_id=TENANT_ID, rut=f"97{sufijo[-8:]}-9",
        nombre=f"Alumno pago tardio {sufijo}",
        correo=f"pago.tardio.{sufijo}@test.local",
        password_hash="no-se-usa-en-este-test", rol=RolUsuario.alumno,
        activo=True, estado="activo")
    db.add(usuario)
    db.flush()
    return usuario


def _crear_plan(db, precio=78000):
    plan = Plan(
        tenant_id=TENANT_ID, nombre=f"Plan tardio {_sufijo()}", creditos=12,
        es_ilimitado=False, precio_clp=precio, duracion_dias=30, activo=True,
        es_comercial=True, es_estudiante=False,
        requiere_certificado_estudiante=False)
    db.add(plan)
    db.flush()
    return plan


def _crear_solicitud_y_pago(db, alumno, plan, *, estado_pago, estado_solicitud,
                            payment_id=None, creado=None, monto=78000):
    solicitud = SolicitudPlan(
        tenant_id=TENANT_ID, alumno_id=alumno.id, plan_id=plan.id,
        estado=estado_solicitud, voucher_url=None,
        precio_clp_snapshot=plan.precio_clp, precio_final_clp=monto,
        origen_pago="mercadopago")
    db.add(solicitud)
    db.flush()
    pago = Pago(
        tenant_id=TENANT_ID, usuario_id=alumno.id, concepto="membresia",
        referencia_tipo="solicitud_plan", referencia_id=solicitud.id,
        monto_clp=monto, moneda="CLP", estado=estado_pago,
        proveedor="mercadopago", origen="mercadopago",
        external_reference=str(uuid.uuid4()), payment_id=payment_id,
        created_at=creado or datetime.now(timezone.utc))
    db.add(pago)
    db.flush()
    solicitud.pago_id = pago.id
    db.commit()
    return solicitud, pago


def _detalle_mp(pago, payment_id, status="approved", monto=None):
    return {
        "id": payment_id, "status": status, "status_detail": "accredited",
        "transaction_amount": monto if monto is not None else pago.monto_clp,
        "payment_method_id": "visa", "payment_type_id": "credit_card",
        "external_reference": pago.external_reference,
        "date_approved": "2026-12-28T11:05:00.000-03:00", "live_mode": False,
    }


def _limpiar(db, alumno_id, plan_ids, pago_ids, max_notif_id):
    db.rollback()
    try:
        db.execute(text("DELETE FROM transacciones_financieras "
                        "WHERE referencia_tipo = 'suscripcion' AND referencia_id IN "
                        "(SELECT id FROM suscripciones WHERE usuario_id = :a)"),
                   {"a": alumno_id})
        db.execute(text("DELETE FROM notificaciones WHERE alumno_id = :a"),
                   {"a": alumno_id})
        db.execute(text("DELETE FROM notificaciones "
                        "WHERE id > :m AND tipo = ANY(:tipos)"),
                   {"m": max_notif_id, "tipos": list(TIPOS_ALERTA_ADMIN)})
        db.execute(text("DELETE FROM suscripciones WHERE usuario_id = :a"),
                   {"a": alumno_id})
        db.execute(text("DELETE FROM solicitudes_planes WHERE alumno_id = :a"),
                   {"a": alumno_id})
        db.execute(text("DELETE FROM pagos_eventos WHERE recurso_id = ANY(:rids)"),
                   {"rids": [str(p) for p in pago_ids]})
        db.execute(text("DELETE FROM pagos WHERE usuario_id = :a"), {"a": alumno_id})
        db.execute(text("DELETE FROM usuarios WHERE id = :a"), {"a": alumno_id})
        db.execute(text("DELETE FROM planes WHERE id = ANY(:ids)"),
                   {"ids": plan_ids})
        db.commit()
    except Exception:  # pragma: no cover - limpieza best-effort
        db.rollback()


def _max_notificacion_id(db):
    return db.query(func.coalesce(func.max(Notificacion.id), 0)).scalar() or 0


def _avisos_nuevos(db, max_notif_id, tipo):
    return (db.query(Notificacion)
            .filter(Notificacion.id > max_notif_id, Notificacion.tipo == tipo)
            .all())


def _correr_aviso(db, monkeypatch, pago, *, payment_id, status="approved",
                  notificacion_id=None, monto=None):
    detalle = _detalle_mp(pago, payment_id, status=status, monto=monto)
    monkeypatch.setattr(mp, "leer_pago", lambda recurso_id: detalle)
    return svc.procesar_aviso_pago(
        db, notificacion_id=notificacion_id or f"notif-{uuid.uuid4()}",
        tipo="payment", recurso_id=str(payment_id))


# ── (g) Pago normal dentro de los 10 min: activa UNA sola vez ────────────────
def test_g_pago_normal_activa_el_plan_una_sola_vez(db, monkeypatch):
    alumno = _crear_alumno(db)
    plan = _crear_plan(db)
    max_notif = _max_notificacion_id(db)
    payment_id = 810000000 + int(_sufijo()[-8:])
    solicitud, pago = _crear_solicitud_y_pago(
        db, alumno, plan, estado_pago="pendiente", estado_solicitud="pending")
    try:
        primera = _correr_aviso(db, monkeypatch, pago, payment_id=payment_id)
        db.expire_all()
        pago = db.query(Pago).filter(Pago.id == pago.id).one()
        solicitud = db.query(SolicitudPlan).filter(
            SolicitudPlan.id == solicitud.id).one()

        assert primera == "aplicado"
        assert pago.estado == "aprobado"
        assert pago.payment_id == str(payment_id)
        assert pago.pagado_en is not None
        assert solicitud.estado == "approved"

        suscripciones = db.query(Suscripcion).filter(
            Suscripcion.usuario_id == alumno.id).all()
        assert len(suscripciones) == 1, "una sola suscripción"
        assert suscripciones[0].estado is EstadoSuscripcion.activo
        assert suscripciones[0].pago_id == pago.id
        transacciones = db.query(TransaccionFinanciera).filter(
            TransaccionFinanciera.referencia_tipo == "suscripcion",
            TransaccionFinanciera.referencia_id == suscripciones[0].id).all()
        assert len(transacciones) == 1, "un solo ingreso"
        evento = db.query(PagoEvento).filter(
            PagoEvento.recurso_id == str(payment_id)).one()
        assert evento.resultado == "aplicado"
        assert evento.pago_id == pago.id

        # Segundo aviso (OTRO notificacion_id) del mismo cobro: duplicado.
        segunda = _correr_aviso(db, monkeypatch, pago, payment_id=payment_id)
        db.expire_all()
        assert segunda == "duplicado"
        assert db.query(Suscripcion).filter(
            Suscripcion.usuario_id == alumno.id).count() == 1
    finally:
        _limpiar(db, alumno.id, [plan.id], [payment_id], max_notif)


# ── (c) Approved sobre pago expirado + solicitud expirada ────────────────────
def test_c_approved_sobre_expirado_deja_pago_aprobado_y_alerta(db, monkeypatch):
    alumno = _crear_alumno(db)
    plan = _crear_plan(db)
    max_notif = _max_notificacion_id(db)
    payment_id = 820000000 + int(_sufijo()[-8:])
    solicitud, pago = _crear_solicitud_y_pago(
        db, alumno, plan, estado_pago="expirado", estado_solicitud="expirada",
        creado=datetime.now(timezone.utc) - timedelta(hours=2))
    try:
        resultado = _correr_aviso(db, monkeypatch, pago, payment_id=payment_id)
        db.expire_all()
        pago = db.query(Pago).filter(Pago.id == pago.id).one()
        solicitud = db.query(SolicitudPlan).filter(
            SolicitudPlan.id == solicitud.id).one()

        assert resultado == "aplicado"
        assert pago.estado == "aprobado"
        assert pago.payment_id == str(payment_id)
        assert pago.pagado_en is not None
        assert solicitud.estado == "expirada"
        assert db.query(Suscripcion).filter(
            Suscripcion.usuario_id == alumno.id).count() == 0
        evento = db.query(PagoEvento).filter(
            PagoEvento.recurso_id == str(payment_id)).one()
        assert evento.pago_id == pago.id
        assert evento.resultado == "aplicado"

        avisos = _avisos_nuevos(db, max_notif, "pago_aprobado_solicitud_rechazada")
        assert len(avisos) == 1, "la alerta al admin quedó en notificaciones"
        assert alumno.nombre in avisos[0].mensaje
        assert str(payment_id) in avisos[0].mensaje
        assert "activa el plan desde la ficha del alumno" in avisos[0].mensaje
    finally:
        _limpiar(db, alumno.id, [plan.id], [payment_id], max_notif)


# ── (d) Rechazado y luego aprobado con el mismo external_reference ───────────
def test_d_approved_tras_rechazo_deja_pago_aprobado_y_alerta(db, monkeypatch):
    alumno = _crear_alumno(db)
    plan = _crear_plan(db, precio=64000)
    max_notif = _max_notificacion_id(db)
    pago_rechazado = 830000000 + int(_sufijo()[-8:])
    pago_aprobado = pago_rechazado + 1
    solicitud, pago = _crear_solicitud_y_pago(
        db, alumno, plan, estado_pago="rechazado", estado_solicitud="rejected",
        payment_id=str(pago_rechazado), monto=64000)
    try:
        resultado = _correr_aviso(db, monkeypatch, pago,
                                  payment_id=pago_aprobado, monto=64000)
        db.expire_all()
        pago = db.query(Pago).filter(Pago.id == pago.id).one()
        solicitud = db.query(SolicitudPlan).filter(
            SolicitudPlan.id == solicitud.id).one()

        assert resultado == "aplicado"
        assert pago.estado == "aprobado"
        assert pago.payment_id == str(pago_aprobado), "queda el pago aprobado"
        assert solicitud.estado == "rejected"
        assert db.query(Suscripcion).filter(
            Suscripcion.usuario_id == alumno.id).count() == 0
        avisos = _avisos_nuevos(db, max_notif, "pago_aprobado_solicitud_rechazada")
        assert len(avisos) == 1
        assert str(pago_aprobado) in avisos[0].mensaje
    finally:
        _limpiar(db, alumno.id, [plan.id],
                 [pago_rechazado, pago_aprobado], max_notif)


# ── (h) Tras 10 min vence el intento y se puede abrir un cobro NUEVO ─────────
def test_h_tras_10_min_se_expira_el_intento_y_se_puede_reintentar(db, monkeypatch):
    alumno = _crear_alumno(db)
    plan = _crear_plan(db)
    max_notif = _max_notificacion_id(db)
    solicitud, pago = _crear_solicitud_y_pago(
        db, alumno, plan, estado_pago="iniciado", estado_solicitud="iniciado",
        creado=datetime.now(timezone.utc) - timedelta(minutes=11))
    try:
        # A los 11 min el guard ya no bloquea y la expiración cierra las dos filas.
        assert svc.bloqueo_solicitud_en_curso(
            db, tenant_id=TENANT_ID, alumno_id=alumno.id) is None
        svc.expirar_pendientes(db)
        db.expire_all()
        assert db.query(Pago).filter(Pago.id == pago.id).one().estado == "expirado"
        assert db.query(SolicitudPlan).filter(
            SolicitudPlan.id == solicitud.id).one().estado == "expirada"

        # Reintento: se crea un cobro NUEVO (no el error "ya tienes un pago en curso").
        monkeypatch.setattr(mp, "configuracion", lambda: {
            "access_token": "test", "modo": "test", "sandbox": True,
            "test_buyer_email": "", "webhook_secret": "s",
            "notification_url": "", "back_url_base": "https://app.test"})
        monkeypatch.setattr(mp, "crear_preferencia",
                            lambda **kw: ("pref-nueva", "https://mp.test/init"))
        monkeypatch.setattr(svc.matricula_service, "monto_para_alumno",
                            lambda *a, **k: 0)

        resultado = svc.crear_pago_membresia(
            db, current_user={"usuario_id": alumno.id, "tenant_id": TENANT_ID,
                              "rol": "alumno"}, plan_id=plan.id)

        assert resultado["pago_id"] != pago.id, "el reintento crea otro Pago"
        assert resultado["init_point"] == "https://mp.test/init"
        nuevos = db.query(Pago).filter(Pago.usuario_id == alumno.id,
                                       Pago.estado == "iniciado").all()
        assert [p.id for p in nuevos] == [resultado["pago_id"]]
    finally:
        _limpiar(db, alumno.id, [plan.id], [], max_notif)
