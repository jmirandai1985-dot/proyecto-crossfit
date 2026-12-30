"""Reconciliación de pagos MP con `--aplicar` (INTEGRACION, solo TEST).

Fase 1: el cron nocturno RESUELVE SOLO los pagos ABIERTOS aprobados en MP
(webhook perdido). Los pagos cerrados/expirados NO se activan: siguen solo con
aviso (`pago_aprobado_no_aplicado`).

Mercado Pago se mockea (`mp.buscar_pagos` / `mp.leer_pago`): NO hay llamadas
reales. Correos en modo noop. Se salta si la base no es de TEST.

    cd backend && ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest \
        tests/test_reconciliar_pagos_aplicar_integracion.py -q -rs
"""
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text

_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.core.config import is_test_db_url, settings                 # noqa: E402
from app.models.notificacion import Notificacion                     # noqa: E402
from app.models.pago import Pago, PagoEvento                         # noqa: E402
from app.models.pago_diferido import PagoDiferido                    # noqa: E402
from app.models.pedido import Pedido                                 # noqa: E402
from app.models.plan import Plan                                     # noqa: E402
from app.models.producto import Producto                             # noqa: E402
from app.models.solicitud_plan import SolicitudPlan                  # noqa: E402
from app.models.suscripcion import Suscripcion                       # noqa: E402
from app.models.transaccion_financiera import TransaccionFinanciera  # noqa: E402
from app.models.usuario import RolUsuario, Usuario                   # noqa: E402
from app.services import codigos_retiro                              # noqa: E402
from app.services import mercadopago_cliente as mp                   # noqa: E402
from app.services import pagos as svc                                # noqa: E402
from app.utils.santiago import hoy_santiago                          # noqa: E402
from maintenance import reconciliar_pagos as job                     # noqa: E402
from tests.limpieza_test import borrar_tenant as _borrar_tenant      # noqa: E402

pytestmark = pytest.mark.skipif(
    not is_test_db_url(settings.DATABASE_URL),
    reason="Integracion: necesita la base de TEST (ENVIRONMENT=test)",
)


@pytest.fixture
def db():
    from app.db.database import SessionLocal
    sesion = SessionLocal()
    try:
        yield sesion
    finally:
        sesion.rollback()
        sesion.close()


@pytest.fixture(autouse=True)
def _sin_correo_real(monkeypatch):
    from app.services import email_service
    monkeypatch.setattr(settings, "EMAIL_MODO", email_service.MODO_NOOP)


def _sufijo():
    return uuid.uuid4().hex[:10]


def _payment_id():
    return 100000000 + (int(uuid.uuid4().hex[:8], 16) % 800000000)


def _crear_tenant(db):
    suf = _sufijo()
    tid = db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :p, true, now()) RETURNING id
    """), {"n": f"Box recon {suf}", "s": f"box-recon-{suf}",
           "p": str(uuid.uuid4())}).scalar()
    db.commit()
    return tid


def _crear_usuario(db, tenant_id, rol, nombre):
    usuario = Usuario(
        tenant_id=tenant_id, rut=("RC" + uuid.uuid4().hex[:8]).upper(),
        nombre=nombre, correo=f"{uuid.uuid4().hex[:10]}@test.local",
        password_hash="x", rol=rol, activo=True, estado="activo",
    )
    db.add(usuario)
    db.commit()
    db.refresh(usuario)
    return usuario


def _escenario(db):
    tenant = _crear_tenant(db)
    admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin Recon")
    alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Alumno Recon")
    plan = Plan(
        tenant_id=tenant, nombre=f"Plan recon {_sufijo()[:5]}",
        creditos=12, es_ilimitado=False, precio_clp=78000,
        duracion_dias=30, activo=True, es_comercial=True,
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return {"tenant": tenant, "admin": admin, "alumno": alumno, "plan": plan}


def _crear_pago_membresia(db, e, *, estado_pago="pendiente",
                          estado_solicitud="pending", creado=None,
                          monto=None, external_reference=None,
                          origen="mercadopago", payment_id=None):
    monto = int(monto if monto is not None else e["plan"].precio_clp)
    solicitud = SolicitudPlan(
        tenant_id=e["tenant"], alumno_id=e["alumno"].id,
        plan_id=e["plan"].id, estado=estado_solicitud,
        precio_clp_snapshot=e["plan"].precio_clp, precio_final_clp=monto,
        origen_pago="mercadopago",
    )
    db.add(solicitud)
    db.flush()
    pago = Pago(
        tenant_id=e["tenant"], usuario_id=e["alumno"].id,
        concepto="membresia", referencia_tipo="solicitud_plan",
        referencia_id=solicitud.id, monto_clp=monto, moneda="CLP",
        estado=estado_pago, proveedor=origen, origen=origen,
        external_reference=external_reference or str(uuid.uuid4()),
        payment_id=payment_id,
        created_at=creado or datetime.now(timezone.utc),
    )
    db.add(pago)
    db.flush()
    solicitud.pago_id = pago.id
    db.commit()
    db.refresh(pago)
    return solicitud, pago


def _detalle(pago, payment_id, *, status="approved", monto=None):
    return {
        "id": payment_id, "status": status, "status_detail": "accredited",
        "transaction_amount": monto if monto is not None else pago.monto_clp,
        "payment_method_id": "visa", "payment_type_id": "credit_card",
        "external_reference": pago.external_reference,
        "date_approved": "2026-12-28T11:05:00.000-03:00",
        "live_mode": False,
    }


def _mock_mp(monkeypatch, pago, payment_id, *, monto=None, status="approved",
             llamadas=None):
    detalle = _detalle(pago, payment_id, status=status, monto=monto)

    def buscar(external_reference):
        if llamadas is not None:
            llamadas.append(external_reference)
        if str(external_reference) == str(pago.external_reference):
            return [detalle]
        return []

    monkeypatch.setattr(mp, "buscar_pagos", buscar)
    return detalle


def _suscripciones(db, alumno_id):
    db.expire_all()
    return db.query(Suscripcion).filter(
        Suscripcion.usuario_id == alumno_id).all()


def _avisos_admin(db, admin_id, tipo):
    db.expire_all()
    return db.query(Notificacion).filter(
        Notificacion.alumno_id == admin_id, Notificacion.tipo == tipo).all()


# ── 1. Pago pendiente de 20 min + MP approved -> plan activo UNA vez ─────────
def test_1_pendiente_20_min_aprobado_activa_una_vez_y_no_duplica(db, monkeypatch):
    e = _escenario(db)
    try:
        payment_id = _payment_id()
        solicitud, pago = _crear_pago_membresia(
            db, e, estado_pago="pendiente", estado_solicitud="pending",
            creado=datetime.now(timezone.utc) - timedelta(minutes=20))
        _mock_mp(monkeypatch, pago, payment_id)

        primera = job.reconciliar(db, True)
        assert primera["aplicados"] >= 1
        assert primera["errores"] == 0

        db.expire_all()
        pago = db.query(Pago).filter(Pago.id == pago.id).one()
        solicitud = db.query(SolicitudPlan).filter(
            SolicitudPlan.id == solicitud.id).one()
        assert pago.estado == "aprobado"
        assert pago.payment_id == str(payment_id)
        assert pago.pagado_en is not None
        assert solicitud.estado == "approved"
        suscripciones = _suscripciones(db, e["alumno"].id)
        assert len(suscripciones) == 1
        assert suscripciones[0].pago_id == pago.id
        transacciones = db.query(TransaccionFinanciera).filter(
            TransaccionFinanciera.referencia_tipo == "suscripcion",
            TransaccionFinanciera.referencia_id == suscripciones[0].id).all()
        assert len(transacciones) == 1

        evento = db.query(PagoEvento).filter(
            PagoEvento.notificacion_id == f"reconciliacion-{payment_id}").one()
        assert evento.resultado == "aplicado"
        assert evento.procesado_en is not None
        assert evento.pago_id == pago.id

        # Segunda corrida: el pago ya está aprobado (no es candidato) -> no duplica.
        job.reconciliar(db, True)
        db.expire_all()
        assert len(_suscripciones(db, e["alumno"].id)) == 1
        assert db.query(TransaccionFinanciera).filter(
            TransaccionFinanciera.referencia_tipo == "suscripcion",
            TransaccionFinanciera.referencia_id == suscripciones[0].id).count() == 1
    finally:
        _borrar_tenant(db, e["tenant"])


# ── 2. procesar_notificacion falla la 1a vez -> la 2a corrida reprocesa ─────
def test_2_fallo_en_procesar_notificacion_se_reprocesa(db, monkeypatch):
    e = _escenario(db)
    try:
        payment_id = _payment_id()
        solicitud, pago = _crear_pago_membresia(
            db, e, estado_pago="pendiente", estado_solicitud="pending",
            creado=datetime.now(timezone.utc) - timedelta(minutes=20))
        _mock_mp(monkeypatch, pago, payment_id)

        original = svc.procesar_notificacion
        llamadas = {"n": 0}

        def falla_la_primera(db_, evento, detalle):
            llamadas["n"] += 1
            if llamadas["n"] == 1:
                raise RuntimeError("fallo simulado en procesar_notificacion")
            return original(db_, evento, detalle)

        monkeypatch.setattr(svc, "procesar_notificacion", falla_la_primera)

        primera = job.reconciliar(db, True)
        assert primera["errores"] >= 1
        db.expire_all()
        pago = db.query(Pago).filter(Pago.id == pago.id).one()
        solicitud = db.query(SolicitudPlan).filter(
            SolicitudPlan.id == solicitud.id).one()
        assert pago.estado == "pendiente"
        assert solicitud.estado == "pending"
        assert len(_suscripciones(db, e["alumno"].id)) == 0
        evento = db.query(PagoEvento).filter(
            PagoEvento.notificacion_id == f"reconciliacion-{payment_id}").one()
        assert evento.procesado_en is None
        assert evento.resultado in (None, "error")

        # Segunda corrida: el evento quedó huérfano -> se reprocesa y activa.
        segunda = job.reconciliar(db, True)
        assert segunda["aplicados"] >= 1
        db.expire_all()
        pago = db.query(Pago).filter(Pago.id == pago.id).one()
        solicitud = db.query(SolicitudPlan).filter(
            SolicitudPlan.id == solicitud.id).one()
        assert pago.estado == "aprobado"
        assert solicitud.estado == "approved"
        assert len(_suscripciones(db, e["alumno"].id)) == 1
        evento = db.query(PagoEvento).filter(
            PagoEvento.notificacion_id == f"reconciliacion-{payment_id}").one()
        assert evento.procesado_en is not None
        assert evento.resultado == "aplicado"
    finally:
        _borrar_tenant(db, e["tenant"])


# ── 3. MP approved con monto distinto -> alerta, sin activar ─────────────────
def test_3_monto_distinto_alerta_y_no_activa(db, monkeypatch):
    e = _escenario(db)
    try:
        payment_id = _payment_id()
        solicitud, pago = _crear_pago_membresia(
            db, e, estado_pago="pendiente", estado_solicitud="pending",
            monto=78000,
            creado=datetime.now(timezone.utc) - timedelta(minutes=20))
        _mock_mp(monkeypatch, pago, payment_id, monto=70000)

        informe = job.reconciliar(db, True)
        assert informe["otros"] >= 1
        db.expire_all()
        pago = db.query(Pago).filter(Pago.id == pago.id).one()
        solicitud = db.query(SolicitudPlan).filter(
            SolicitudPlan.id == solicitud.id).one()
        assert pago.estado == "pendiente"
        assert solicitud.estado == "pending"
        assert len(_suscripciones(db, e["alumno"].id)) == 0
        evento = db.query(PagoEvento).filter(
            PagoEvento.notificacion_id == f"reconciliacion-{payment_id}").one()
        assert evento.resultado == "monto_no_coincide"
        avisos = _avisos_admin(db, e["admin"].id, "pago_monto_no_coincide")
        assert len(avisos) == 1
        assert f"#{pago.id}" in avisos[0].mensaje
    finally:
        _borrar_tenant(db, e["tenant"])


# ── 4. Webhook llega DESPUES del rescate -> duplicado, sin segundo plan ──────
def test_4_webhook_despues_del_rescate_es_duplicado(db, monkeypatch):
    e = _escenario(db)
    try:
        payment_id = _payment_id()
        solicitud, pago = _crear_pago_membresia(
            db, e, estado_pago="pendiente", estado_solicitud="pending",
            creado=datetime.now(timezone.utc) - timedelta(minutes=20))
        detalle = _mock_mp(monkeypatch, pago, payment_id)

        job.reconciliar(db, True)
        db.expire_all()
        assert len(_suscripciones(db, e["alumno"].id)) == 1
        assert db.query(Pago).filter(Pago.id == pago.id).one().estado == "aprobado"

        # Llega el webhook real (otro notificacion_id) del mismo cobro.
        monkeypatch.setattr(mp, "leer_pago", lambda recurso_id: detalle)
        resultado = svc.procesar_aviso_pago(
            db, notificacion_id=f"mp-webhook-{uuid.uuid4().hex[:8]}",
            tipo="payment", recurso_id=str(payment_id))

        assert resultado == "duplicado"
        db.expire_all()
        assert len(_suscripciones(db, e["alumno"].id)) == 1
        assert db.query(TransaccionFinanciera).filter(
            TransaccionFinanciera.tenant_id == e["tenant"]).count() == 1
        evento_webhook = db.query(PagoEvento).filter(
            PagoEvento.recurso_id == str(payment_id),
            PagoEvento.notificacion_id != f"reconciliacion-{payment_id}").one()
        assert evento_webhook.resultado == "duplicado"
    finally:
        _borrar_tenant(db, e["tenant"])


# ── 5. Pago expirado/cerrado con MP approved -> NO activa; solo aviso ────────
def test_5_pago_cerrado_aprobado_en_mp_no_activa_solo_avisa(db, monkeypatch):
    e = _escenario(db)
    try:
        payment_id = _payment_id()
        solicitud, pago = _crear_pago_membresia(
            db, e, estado_pago="expirado", estado_solicitud="expirada",
            creado=datetime.now(timezone.utc) - timedelta(hours=2))
        _mock_mp(monkeypatch, pago, payment_id)

        job.reconciliar(db, True)
        db.expire_all()
        assert db.query(Pago).filter(Pago.id == pago.id).one().estado == "expirado"
        assert db.query(SolicitudPlan).filter(
            SolicitudPlan.id == solicitud.id).one().estado == "expirada"
        assert len(_suscripciones(db, e["alumno"].id)) == 0
        assert db.query(PagoEvento).filter(
            PagoEvento.notificacion_id == f"reconciliacion-{payment_id}").first() is None

        avisos_informe = job.avisar_pagos_aprobados_no_aplicados(db)
        assert avisos_informe["avisados"] >= 1
        avisos = _avisos_admin(db, e["admin"].id, "pago_aprobado_no_aplicado")
        assert len(avisos) == 1
        assert f"[pago:{pago.id}]" in avisos[0].mensaje
        db.expire_all()
        assert db.query(Pago).filter(Pago.id == pago.id).one().estado == "expirado"
        assert len(_suscripciones(db, e["alumno"].id)) == 0
    finally:
        _borrar_tenant(db, e["tenant"])


# ── 6. external_reference "ap:" o "manual:" -> no se consulta a MP ───────────
def test_6_referencias_no_consultables_no_llegan_a_mp(db, monkeypatch):
    e = _escenario(db)
    try:
        suf = _sufijo()
        pagos_filtrados = []
        for referencia in (f"ap:cobro-{suf}", f"manual:{suf}"):
            pago = Pago(
                tenant_id=e["tenant"], usuario_id=e["alumno"].id,
                concepto="membresia", referencia_tipo="solicitud_plan",
                referencia_id=None, monto_clp=78000, moneda="CLP",
                estado="pendiente", proveedor="mercadopago",
                origen="mercadopago", external_reference=referencia,
                created_at=datetime.now(timezone.utc) - timedelta(minutes=20),
            )
            db.add(pago)
            pagos_filtrados.append(pago)
        normal = Pago(
            tenant_id=e["tenant"], usuario_id=e["alumno"].id,
            concepto="membresia", referencia_tipo="solicitud_plan",
            referencia_id=None, monto_clp=78000, moneda="CLP",
            estado="pendiente", proveedor="mercadopago",
            origen="mercadopago", external_reference=str(uuid.uuid4()),
            created_at=datetime.now(timezone.utc) - timedelta(minutes=20),
        )
        db.add(normal)
        db.commit()

        llamadas = []
        monkeypatch.setattr(mp, "buscar_pagos",
                            lambda ref: llamadas.append(str(ref)) or [])
        job.reconciliar(db, True)

        refs_filtradas = [p.external_reference for p in pagos_filtrados]
        assert not any(ref in llamadas for ref in refs_filtradas)
        assert normal.external_reference in llamadas
        db.expire_all()
        for p in pagos_filtrados:
            assert db.query(Pago).filter(Pago.id == p.id).one().estado == "pendiente"
    finally:
        _borrar_tenant(db, e["tenant"])


def _crear_pago_bazar(db, e, pedido, *, estado_pago="pendiente"):
    pago = Pago(
        tenant_id=e["tenant"], usuario_id=e["alumno"].id,
        concepto="bazar", referencia_tipo="pedido", referencia_id=pedido.id,
        monto_clp=int(pedido.total), moneda="CLP", estado=estado_pago,
        proveedor="mercadopago", origen="mercadopago",
        external_reference=str(uuid.uuid4()),
        created_at=datetime.now(timezone.utc) - timedelta(minutes=20),
    )
    db.add(pago)
    db.commit()
    db.refresh(pago)
    return pago


# ── 7a. Bazar con pedido pendiente -> se valida ──────────────────────────────
def test_7a_bazar_pedido_pendiente_se_valida(db, monkeypatch):
    e = _escenario(db)
    try:
        producto = Producto(
            tenant_id=e["tenant"], nombre=f"Polera {_sufijo()}",
            precio=50000.0, stock=5, activo=True)
        db.add(producto)
        db.commit()
        db.refresh(producto)
        pedido = Pedido(
            tenant_id=e["tenant"], alumno_id=e["alumno"].id,
            producto_id=producto.id, cantidad=1, total=50000.0,
            estado="pendiente", origen_pago="mercadopago",
            # Formato real `UB-XXXX` (CHECK ck_pedidos_codigo_retiro_formato).
            codigo_retiro=codigos_retiro.generar_codigo_unico(db, e["tenant"]))
        db.add(pedido)
        db.commit()
        db.refresh(pedido)
        pago = _crear_pago_bazar(db, e, pedido)
        payment_id = _payment_id()
        _mock_mp(monkeypatch, pago, payment_id)

        informe = job.reconciliar(db, True)
        assert informe["aplicados"] >= 1
        db.expire_all()
        pedido = db.query(Pedido).filter(Pedido.id == pedido.id).one()
        pago = db.query(Pago).filter(Pago.id == pago.id).one()
        assert pedido.estado == "validado"
        assert pedido.origen_pago == "mercadopago"
        assert pedido.pago_id == pago.id
        assert pago.estado == "aprobado"
        assert len(_suscripciones(db, e["alumno"].id)) == 0
    finally:
        _borrar_tenant(db, e["tenant"])


# ── 7b. Bazar con pedido rechazado -> alerta, stock sin cambios ──────────────
def test_7b_bazar_pedido_rechazado_alerta_y_stock_intacto(db, monkeypatch):
    e = _escenario(db)
    try:
        producto = Producto(
            tenant_id=e["tenant"], nombre=f"Polera {_sufijo()}",
            precio=50000.0, stock=5, activo=True)
        db.add(producto)
        db.commit()
        db.refresh(producto)
        pedido = Pedido(
            tenant_id=e["tenant"], alumno_id=e["alumno"].id,
            producto_id=producto.id, cantidad=1, total=50000.0,
            estado="rechazado", origen_pago="mercadopago")
        db.add(pedido)
        db.commit()
        db.refresh(pedido)
        pago = _crear_pago_bazar(db, e, pedido)
        payment_id = _payment_id()
        _mock_mp(monkeypatch, pago, payment_id)

        job.reconciliar(db, True)
        db.expire_all()
        pedido = db.query(Pedido).filter(Pedido.id == pedido.id).one()
        producto = db.query(Producto).filter(Producto.id == producto.id).one()
        pago = db.query(Pago).filter(Pago.id == pago.id).one()
        assert pago.estado == "aprobado"
        assert pedido.estado == "rechazado", "no se revive un pedido rechazado"
        assert producto.stock == 5, "el stock ya devuelto no cambia"
        avisos = _avisos_admin(db, e["admin"].id, "pago_bazar_pedido_vencido")
        assert len(avisos) == 1
        assert f"#{pago.id}" in avisos[0].mensaje
    finally:
        _borrar_tenant(db, e["tenant"])


# ── 8. pago_diferido abierto + MP approved + deuda pendiente -> pagada 1 vez ─
def test_8_pago_diferido_cierra_la_deuda_una_sola_vez(db, monkeypatch):
    e = _escenario(db)
    try:
        ahora = datetime.now(timezone.utc)
        sus = Suscripcion(
            tenant_id=e["tenant"], usuario_id=e["alumno"].id,
            plan_id=e["plan"].id, estado="activo",
            creditos_totales=12, creditos_disponibles=12,
            fecha_inicio=ahora,
            fecha_expiracion=ahora + timedelta(days=30),
            precio_pagado_clp=e["plan"].precio_clp)
        db.add(sus)
        db.commit()
        db.refresh(sus)
        deuda = PagoDiferido(
            tenant_id=e["tenant"], alumno_id=e["alumno"].id,
            suscripcion_id=sus.id, plan_id=e["plan"].id, monto_clp=50000,
            fecha_pago=hoy_santiago() + timedelta(days=15),
            estado="pendiente", creado_por=e["admin"].id)
        db.add(deuda)
        db.commit()
        db.refresh(deuda)
        payment_id = _payment_id()
        pago = Pago(
            tenant_id=e["tenant"], usuario_id=e["alumno"].id,
            concepto="pago_diferido", referencia_tipo="pago_diferido",
            referencia_id=deuda.id, monto_clp=50000, moneda="CLP",
            estado="pendiente", proveedor="mercadopago",
            origen="mercadopago", external_reference=str(uuid.uuid4()),
            created_at=datetime.now(timezone.utc) - timedelta(minutes=20),
        )
        db.add(pago)
        db.commit()
        db.refresh(pago)
        _mock_mp(monkeypatch, pago, payment_id)

        job.reconciliar(db, True)
        db.expire_all()
        deuda = db.query(PagoDiferido).filter(
            PagoDiferido.id == deuda.id).one()
        pago = db.query(Pago).filter(Pago.id == pago.id).one()
        assert pago.estado == "aprobado"
        assert deuda.estado == "pagado"
        assert deuda.pago_id == pago.id
        assert deuda.pagado_en is not None
        transacciones = db.query(TransaccionFinanciera).filter(
            TransaccionFinanciera.referencia_tipo == "suscripcion",
            TransaccionFinanciera.referencia_id == sus.id).all()
        assert len(transacciones) == 1

        # Segunda corrida: el pago ya está aprobado -> no duplica la deuda/ingreso.
        job.reconciliar(db, True)
        db.expire_all()
        assert db.query(TransaccionFinanciera).filter(
            TransaccionFinanciera.referencia_tipo == "suscripcion",
            TransaccionFinanciera.referencia_id == sus.id).count() == 1
    finally:
        _borrar_tenant(db, e["tenant"])


# ── 9. Orden: reconciliar ANTES de expirar (no se expira antes de rescatar) ──
def test_9_orden_reconciliar_antes_de_expirar_rescata_iniciado(db, monkeypatch):
    """Mismo orden que `main()`: reconciliar y después expirar.

    Un `iniciado` de 20 min es elegible para reconciliar (>15 min) y para
    expirar (>10 min): con el orden viejo (expirar primero) quedaba `expirado`
    y se perdía; con el orden nuevo se rescata antes de que lo cierre.
    (Un `iniciado` de 12 min cae en el hueco 10-15 min: reconciliar todavía no
    lo mira y expirar lo cierra; ese hueco no lo cubre la Fase 1.)
    """
    e = _escenario(db)
    try:
        payment_id = _payment_id()
        solicitud, pago = _crear_pago_membresia(
            db, e, estado_pago="iniciado", estado_solicitud="iniciado",
            creado=datetime.now(timezone.utc) - timedelta(minutes=20))
        _mock_mp(monkeypatch, pago, payment_id)

        informe = job.reconciliar(db, True)
        assert informe["aplicados"] >= 1
        job.expirar(db, True)

        db.expire_all()
        pago = db.query(Pago).filter(Pago.id == pago.id).one()
        solicitud = db.query(SolicitudPlan).filter(
            SolicitudPlan.id == solicitud.id).one()
        assert pago.estado == "aprobado"
        assert solicitud.estado == "approved"
        assert len(_suscripciones(db, e["alumno"].id)) == 1
    finally:
        _borrar_tenant(db, e["tenant"])
