"""Integracion: quien COBRO queda guardado en `pagos` (bloque 4, BD TEST).

Dos mitades en este archivo:

A) CORTESIAS (migracion 108): un plan cargado con valor 0 crea un `Pago` de $0
   para que quede el admin que lo regalo (tests 1 a 4).
B) FLUJOS MANUALES que antes no creaban `Pago` (tests 5 a 9): el comprobante de
   transferencia aprobado, la rama EN COLA, la activacion manual del admin y el
   Bazar validado a mano. Todos dejan `origen='manual_admin'` y
   `registrado_por` = el admin que cobro, UNA sola vez por compra.

Lo que fija la primera mitad:

Antes una cortesia (`valor_cobrado_clp = 0` en "Cargar plan con cobro") no
creaba `Pago` (el CHECK `ck_pagos_monto_positivo` era `monto_clp > 0`), asi que
no habia forma de saber que admin regalo el plan. Desde la migracion 108:

  * la cortesia crea un `Pago` `aprobado` de $0 (concepto `membresia`, origen
    `manual_admin`, `registrado_por` = el admin, `metodo_pago`/`tipo_pago` =
    `cortesia`, `precio_lista_clp` y `descuento_clp` = precio de lista) y
    `suscripciones.pago_id` apunta a ese Pago;
  * NO crea `TransaccionFinanciera` (no hay ingreso: no entro plata);
  * el reintento idempotente devuelve el resultado existente sin duplicar plan
    ni Pago;
  * un cobro normal (valor > 0) sigue creando su `Pago` > 0 como siempre;
  * "Pagos del dia" muestra Medio de pago "Cortesía" y Cargado por = el admin.

Cada test crea su propio box y lo borra al final (CASCADE). Necesita la rama
TEST con la migracion 108 aplicada.

    cd backend && py -3.12 -m pytest tests/test_cargado_por_integracion.py -q
"""
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.config import is_test_db_url, settings  # noqa: E402
from app.core.security import create_access_token  # noqa: E402
from app.models.pago import Pago  # noqa: E402
from app.models.pedido import Pedido  # noqa: E402
from app.models.plan import Plan  # noqa: E402
from app.models.producto import Producto  # noqa: E402
from app.models.solicitud_plan import SolicitudPlan  # noqa: E402
from app.models.suscripcion import Suscripcion  # noqa: E402
from app.models.transaccion_financiera import TransaccionFinanciera  # noqa: E402
from app.models.usuario import RolUsuario, Usuario  # noqa: E402
from app.utils.santiago import ahora_santiago, hoy_santiago  # noqa: E402
from tests.limpieza_test import borrar_tenant as _borrar_tenant  # noqa: E402

RUTA = "/api/v1/suscripciones/cargar-con-cobro"


@pytest.fixture
def db():
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad")
    sesion = SessionLocal()
    yield sesion
    sesion.rollback()
    sesion.close()


@pytest.fixture(autouse=True)
def _sin_rate_limit(monkeypatch):
    from app.core.rate_limit import limiter
    monkeypatch.setattr(limiter, "enabled", False, raising=False)
    try:
        limiter.reset()
    except Exception:  # noqa: BLE001
        pass


@pytest.fixture(scope="module")
def cliente():
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


def _sufijo():
    return uuid.uuid4().hex[:10]


def _crear_tenant(db, etiqueta="cargado"):
    suf = _sufijo()
    tid = db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :p, true, now()) RETURNING id
    """), {"n": f"Box {etiqueta} {suf}", "s": f"box-{etiqueta}-{suf}",
           "p": str(uuid.uuid4())}).scalar()
    db.commit()
    return tid


def _crear_usuario(db, tenant_id, rol, nombre="Test"):
    usuario = Usuario(
        tenant_id=tenant_id,
        rut=("CA" + uuid.uuid4().hex[:8]).upper(),
        nombre=nombre,
        correo=f"{uuid.uuid4().hex[:10]}@test.local",
        password_hash="x", rol=rol, activo=True, estado="activo",
    )
    db.add(usuario)
    db.commit()
    db.refresh(usuario)
    return usuario


def _crear_plan(db, tenant_id, *, nombre="Plan Full", precio=60000,
                creditos=12, duracion=30):
    plan = Plan(
        tenant_id=tenant_id, nombre=f"{nombre} {_sufijo()[:5]}",
        creditos=creditos, es_ilimitado=False, precio_clp=precio,
        duracion_dias=duracion, activo=True, es_comercial=True,
        genero="masculino",
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return plan


def _token(usuario, tenant_id, rol):
    return {"Authorization": "Bearer " + create_access_token({
        "usuario_id": usuario.id,
        "tenant_id": tenant_id,
        "rol": rol,
        "correo": usuario.correo,
    })}


def _escenario(db, etiqueta="cargado"):
    """Box nuevo con un admin (el que carga) y un alumno con su plan."""
    tenant = _crear_tenant(db, etiqueta)
    admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin Cargo")
    alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Alumno Cortesia")
    plan = _crear_plan(db, tenant)
    return {"tenant": tenant, "admin": admin, "alumno": alumno, "plan": plan,
            "headers": _token(admin, tenant, "administrador")}


def _cargar(cliente, e, *, valor, medio="otro", idempotencia=None):
    cuerpo = {"usuario_id": e["alumno"].id, "plan_id": e["plan"].id,
              "valor_cobrado_clp": valor, "medio_pago": medio,
              "nota": "cortesia del box"}
    if idempotencia:
        cuerpo["idempotencia"] = idempotencia
    return cliente.post(RUTA, headers=e["headers"], json=cuerpo)


def _pagos_del_tenant(db, tenant):
    return db.query(Pago).filter(Pago.tenant_id == tenant).all()


# ── (a) La cortesía crea su Pago de $0 con quién la cargó ────────────────────
def test_1_cortesia_crea_pago_de_cero_con_quien_la_cargo(cliente, db):
    e = _escenario(db)
    try:
        resp = _cargar(cliente, e, valor=0,
                       idempotencia=f"cortesia-{_sufijo()}")
        assert resp.status_code == 201, resp.text
        cuerpo = resp.json()
        assert cuerpo["es_cortesia"] is True
        assert cuerpo["precio_final_clp"] == 0
        assert cuerpo["pago_id"], "la respuesta trae el id del Pago de $0"

        pagos = _pagos_del_tenant(db, e["tenant"])
        assert len(pagos) == 1, "la cortesía registra exactamente un Pago"
        pago = pagos[0]
        db.refresh(pago)
        assert pago.id == cuerpo["pago_id"]
        assert pago.monto_clp == 0
        assert pago.estado == "aprobado"
        assert pago.concepto == "membresia"
        assert pago.origen == "manual_admin" and pago.proveedor == "manual_admin"
        assert pago.registrado_por == e["admin"].id
        assert pago.metodo_pago == "cortesia"
        assert pago.tipo_pago == "cortesia"
        assert pago.estado_detalle == "cortesia_admin"
        assert pago.precio_lista_clp == e["plan"].precio_clp
        assert pago.descuento_clp == e["plan"].precio_clp, "cortesía = 100 %"
        assert (pago.detalle_json or {}).get("es_cortesia") is True
        assert (pago.detalle_json or {}).get("registrado_por") == e["admin"].id
        assert pago.pagado_en is not None
        assert pago.referencia_tipo == "suscripcion"

        sus = db.query(Suscripcion).filter(
            Suscripcion.id == cuerpo["id"]).one()
        db.refresh(sus)
        assert sus.precio_pagado_clp == 0
        assert sus.pago_id == pago.id, "la suscripción queda atada a su Pago"
        assert pago.referencia_id == sus.id

        # "Pagos del día": la fila dice "Cortesía" y quién la cargó.
        dia = cliente.get("/api/v1/admin/pagos-del-dia", headers=e["headers"])
        assert dia.status_code == 200, dia.text
        fila = next(p for p in dia.json()["pagos"] if p["pago_id"] == pago.id)
        assert fila["medio_pago"] == "Cortesía"
        assert fila["tipo_cobro"] == "Cortesía"
        assert fila["cargado_por"] == e["admin"].nombre
        assert fila["monto_clp"] == 0
    finally:
        _borrar_tenant(db, e["tenant"])


# ── (b) La cortesía NO crea TransaccionFinanciera ────────────────────────────
def test_2_cortesia_no_crea_transaccion_financiera(cliente, db):
    e = _escenario(db, "cortesia")
    try:
        resp = _cargar(cliente, e, valor=0, idempotencia=f"c-{_sufijo()}")
        assert resp.status_code == 201, resp.text
        assert resp.json()["es_cortesia"] is True
        assert db.query(TransaccionFinanciera).filter(
            TransaccionFinanciera.tenant_id == e["tenant"]).count() == 0, (
            "una cortesía no es un ingreso: no deja TransaccionFinanciera")
        assert len(_pagos_del_tenant(db, e["tenant"])) == 1
    finally:
        _borrar_tenant(db, e["tenant"])


# ── (c) El reintento idempotente no duplica ──────────────────────────────────
def test_3_reintento_idempotente_no_duplica(cliente, db):
    e = _escenario(db, "idempotencia")
    try:
        clave = f"cortesia-{_sufijo()}"
        primera = _cargar(cliente, e, valor=0, idempotencia=clave)
        assert primera.status_code == 201, primera.text
        assert primera.json()["idempotente"] is False
        pago_id = primera.json()["pago_id"]

        segunda = _cargar(cliente, e, valor=0, idempotencia=clave)
        assert segunda.status_code == 201, segunda.text
        cuerpo = segunda.json()
        assert cuerpo["idempotente"] is True
        assert cuerpo["id"] == primera.json()["id"]
        assert cuerpo["es_cortesia"] is True
        assert cuerpo["pago_id"] == pago_id

        assert len(_pagos_del_tenant(db, e["tenant"])) == 1, (
            "no se duplica el Pago de la cortesía")
        assert db.query(Suscripcion).filter(
            Suscripcion.tenant_id == e["tenant"],
            Suscripcion.usuario_id == e["alumno"].id).count() == 1, (
            "no se duplica la suscripción")
        assert db.query(TransaccionFinanciera).filter(
            TransaccionFinanciera.tenant_id == e["tenant"]).count() == 0
    finally:
        _borrar_tenant(db, e["tenant"])


# ── (d) Un cobro normal sigue creando su Pago > 0 ────────────────────────────
def test_4_cobro_normal_sigue_creando_pago_mayor_a_cero(cliente, db):
    e = _escenario(db, "normal")
    try:
        resp = _cargar(cliente, e, valor=50000, medio="transferencia",
                       idempotencia=f"n-{_sufijo()}")
        assert resp.status_code == 201, resp.text
        cuerpo = resp.json()
        assert cuerpo["es_cortesia"] is False
        assert cuerpo["precio_final_clp"] == 50000

        pagos = _pagos_del_tenant(db, e["tenant"])
        assert len(pagos) == 1
        pago = pagos[0]
        db.refresh(pago)
        assert pago.monto_clp == 50000
        assert pago.estado == "aprobado"
        assert pago.registrado_por == e["admin"].id
        assert pago.metodo_pago == "transferencia"
        assert pago.tipo_pago == "transferencia"
        assert pago.estado_detalle == "cobro_manual_admin"
        assert pago.descuento_clp == e["plan"].precio_clp - 50000
        assert (pago.detalle_json or {}).get("es_cortesia") is None, (
            "el cobro normal no se marca como cortesía")
        assert db.query(TransaccionFinanciera).filter(
            TransaccionFinanciera.tenant_id == e["tenant"]).count() == 1, (
            "el cobro normal SÍ registra su ingreso")

        sus = db.query(Suscripcion).filter(Suscripcion.id == cuerpo["id"]).one()
        db.refresh(sus)
        assert sus.pago_id == pago.id
        assert sus.precio_pagado_clp == 50000
    finally:
        _borrar_tenant(db, e["tenant"])


# ═══════════════════════════════════════════════════════════════════════════
#  BLOQUE 4 — flujos MANUALES que antes no creaban `Pago`
#  (comprobante aprobado, en cola, activación manual y Bazar manual)
# ═══════════════════════════════════════════════════════════════════════════
def _crear_solicitud(db, e, *, plan=None, precio=None, origen_pago="manual"):
    """Solicitud de plan pendiente (el comprobante de transferencia por aprobar)."""
    plan = plan or e["plan"]
    monto = precio if precio is not None else plan.precio_clp
    solicitud = SolicitudPlan(
        tenant_id=e["tenant"], alumno_id=e["alumno"].id, plan_id=plan.id,
        estado="pending", origen_pago=origen_pago,
        precio_clp_snapshot=monto, precio_final_clp=monto,
        voucher_url="https://test.local/voucher.jpg",
    )
    db.add(solicitud)
    db.commit()
    db.refresh(solicitud)
    return solicitud


def _crear_suscripcion_vigente(db, e):
    """Plan pagado, vigente y con clases: manda el plan nuevo a la COLA."""
    hoy = hoy_santiago()
    sus = Suscripcion(
        tenant_id=e["tenant"], usuario_id=e["alumno"].id,
        plan_id=e["plan"].id, estado="activo",
        creditos_totales=12, creditos_disponibles=12,
        fecha_inicio=datetime.combine(hoy - timedelta(days=5),
                                      datetime.min.time(), tzinfo=timezone.utc),
        fecha_expiracion=datetime.combine(hoy + timedelta(days=25),
                                          datetime.max.time(), tzinfo=timezone.utc),
        precio_pagado_clp=e["plan"].precio_clp,
    )
    db.add(sus)
    db.commit()
    db.refresh(sus)
    return sus


def _crear_pedido(db, e, *, total=15000):
    """Pedido del Bazar pendiente y cargado A MANO (sin checkout de MP)."""
    producto = Producto(
        tenant_id=e["tenant"], nombre=f"Polera {_sufijo()}", precio=float(total),
        stock=5, activo=True,
    )
    db.add(producto)
    db.commit()
    db.refresh(producto)
    pedido = Pedido(
        tenant_id=e["tenant"], alumno_id=e["alumno"].id,
        producto_id=producto.id, cantidad=1, total=float(total),
        estado="pendiente", origen_pago="manual",
        voucher_url="https://test.local/voucher-bazar.jpg",
    )
    db.add(pedido)
    db.commit()
    db.refresh(pedido)
    return pedido


# ── (a) Aprobar el comprobante crea el Pago manual con el admin ──────────────
def test_5_aprobar_comprobante_crea_pago_manual_con_el_admin(cliente, db):
    e = _escenario(db, "comprobante")
    try:
        solicitud = _crear_solicitud(db, e)
        resp = cliente.put(f"/api/v1/solicitudes/{solicitud.id}/aprobar",
                           headers=e["headers"])
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "approved"

        pagos = _pagos_del_tenant(db, e["tenant"])
        assert len(pagos) == 1, "la aprobación del comprobante registra su Pago"
        pago = pagos[0]
        db.refresh(pago)
        assert pago.concepto == "membresia"
        assert pago.origen == "manual_admin" and pago.proveedor == "manual_admin"
        assert pago.registrado_por == e["admin"].id, "queda el admin que aprobó"
        assert pago.tipo_pago == "transferencia"
        assert pago.metodo_pago == "transferencia"
        assert pago.estado == "aprobado"
        assert pago.estado_detalle == "comprobante_aprobado"
        assert pago.monto_clp == e["plan"].precio_clp
        assert pago.precio_lista_clp == e["plan"].precio_clp
        assert pago.descuento_clp == 0
        assert pago.pagado_en is not None
        assert pago.referencia_tipo == "suscripcion"
        assert (pago.detalle_json or {}).get("solicitud_id") == solicitud.id
        assert (pago.detalle_json or {}).get("registrado_por") == e["admin"].id

        sus = db.query(Suscripcion).filter(
            Suscripcion.id == pago.referencia_id).one()
        db.refresh(sus)
        assert sus.pago_id == pago.id
        db.refresh(solicitud)
        assert solicitud.estado == "approved"
        assert solicitud.pago_id == pago.id
        # El ingreso sigue siendo UNA transacción (el Pago no es plata nueva).
        assert db.query(TransaccionFinanciera).filter(
            TransaccionFinanciera.tenant_id == e["tenant"],
            TransaccionFinanciera.categoria == "membresia").count() == 1
    finally:
        _borrar_tenant(db, e["tenant"])


# ── (b) Reintentar la aprobación no duplica el Pago ──────────────────────────
def test_6_reintentar_la_aprobacion_no_duplica_el_pago(cliente, db):
    e = _escenario(db, "reintento")
    try:
        solicitud = _crear_solicitud(db, e)
        primera = cliente.put(f"/api/v1/solicitudes/{solicitud.id}/aprobar",
                              headers=e["headers"])
        assert primera.status_code == 200, primera.text
        pago_id = _pagos_del_tenant(db, e["tenant"])[0].id

        # Segunda aprobación: la solicitud ya está procesada (400), no se toca nada.
        otra = cliente.put(f"/api/v1/solicitudes/{solicitud.id}/aprobar",
                           headers=e["headers"])
        assert otra.status_code == 400, otra.text
        assert len(_pagos_del_tenant(db, e["tenant"])) == 1

        # El guard del Pago también es idempotente si se lo vuelve a llamar.
        from app.services import aprobacion_planes
        db.expire_all()
        pago = db.query(Pago).filter(Pago.id == pago_id).one()
        sus = db.query(Suscripcion).filter(
            Suscripcion.id == pago.referencia_id).one()
        solicitud = db.query(SolicitudPlan).filter(
            SolicitudPlan.id == solicitud.id).one()
        repetido = aprobacion_planes._registrar_pago_manual(
            db, solicitud, suscripcion=sus, monto=e["plan"].precio_clp,
            precio_lista=e["plan"].precio_clp, actor_id=e["admin"].id,
            medio_pago="transferencia", estado_detalle="comprobante_aprobado",
            ahora=ahora_santiago())
        assert repetido is not None and repetido.id == pago_id
        assert len(_pagos_del_tenant(db, e["tenant"])) == 1
    finally:
        _borrar_tenant(db, e["tenant"])


# ── (c) La rama EN COLA también crea el Pago, una sola vez ──────────────────
def test_7_aprobar_en_cola_crea_el_pago_una_sola_vez(cliente, db):
    e = _escenario(db, "cola")
    try:
        _crear_suscripcion_vigente(db, e)   # alumno con plan vigente y usable
        nuevo = _crear_plan(db, e["tenant"], nombre="Plan Nuevo", precio=45000)
        solicitud = _crear_solicitud(db, e, plan=nuevo)

        primera = cliente.put(f"/api/v1/solicitudes/{solicitud.id}/aprobar",
                              headers=e["headers"])
        assert primera.status_code == 200, primera.text
        assert primera.json().get("estado") == "en_cola", "el plan quedó EN COLA"
        db.expire_all()
        solicitud = db.query(SolicitudPlan).filter(
            SolicitudPlan.id == solicitud.id).one()
        assert solicitud.estado == "en_cola"

        pagos = _pagos_del_tenant(db, e["tenant"])
        assert len(pagos) == 1, "la rama en cola registra su Pago una sola vez"
        pago = pagos[0]
        db.refresh(pago)
        assert pago.concepto == "membresia"
        assert pago.origen == "manual_admin" and pago.proveedor == "manual_admin"
        assert pago.registrado_por == e["admin"].id
        assert pago.tipo_pago == "transferencia"
        assert pago.estado == "aprobado"
        assert pago.estado_detalle == "comprobante_aprobado"
        assert pago.monto_clp == 45000
        assert pago.referencia_tipo == "solicitud_plan", (
            "sin suscripción todavía, el Pago cuelga de la solicitud")
        assert pago.referencia_id == solicitud.id
        db.refresh(solicitud)
        assert solicitud.pago_id == pago.id, (
            "el Pago queda enlazado en la solicitud que espera en la cola")

        # Reintentar no duplica ni el Pago ni la solicitud en cola.
        otra = cliente.put(f"/api/v1/solicitudes/{solicitud.id}/aprobar",
                           headers=e["headers"])
        assert otra.status_code in (400, 409), otra.text
        assert len(_pagos_del_tenant(db, e["tenant"])) == 1
        assert db.query(SolicitudPlan).filter(
            SolicitudPlan.tenant_id == e["tenant"],
            SolicitudPlan.estado == "en_cola").count() == 1
    finally:
        _borrar_tenant(db, e["tenant"])


# ── (d) activar_plan_manual guarda el admin que lo ejecutó ───────────────────
def test_8_activar_manual_guarda_el_admin_que_lo_hizo(cliente, db):
    e = _escenario(db, "manual")
    try:
        resp = cliente.post(
            f"/api/v1/admin/planes/{e['plan'].id}/activar-manual",
            headers=e["headers"],
            json={"alumno_id": e["alumno"].id, "motivo": "pago en efectivo"})
        assert resp.status_code == 200, resp.text

        pagos = _pagos_del_tenant(db, e["tenant"])
        assert len(pagos) == 1
        pago = pagos[0]
        db.refresh(pago)
        assert pago.concepto == "membresia"
        assert pago.origen == "manual_admin" and pago.proveedor == "manual_admin"
        assert pago.registrado_por == e["admin"].id
        assert pago.tipo_pago == "otro" and pago.metodo_pago == "otro", (
            "la activación manual no tiene medio propio: queda 'otro'")
        assert pago.estado == "aprobado"
        assert pago.estado_detalle == "activacion_manual"
        assert pago.monto_clp == e["plan"].precio_clp
        assert pago.precio_lista_clp == e["plan"].precio_clp
        assert pago.referencia_tipo == "suscripcion"
        sus = db.query(Suscripcion).filter(
            Suscripcion.id == pago.referencia_id).one()
        db.refresh(sus)
        assert sus.pago_id == pago.id
        assert db.query(TransaccionFinanciera).filter(
            TransaccionFinanciera.tenant_id == e["tenant"],
            TransaccionFinanciera.categoria == "membresia").count() == 1
    finally:
        _borrar_tenant(db, e["tenant"])


# ── (e) Bazar manual: Pago con concepto 'bazar' y el admin que cobró ─────────
def test_9_bazar_manual_crea_pago_con_el_admin(cliente, db):
    e = _escenario(db, "bazar")
    try:
        pedido = _crear_pedido(db, e, total=15000)
        resp = cliente.put(f"/api/v1/pedidos/{pedido.id}/estado",
                           headers=e["headers"], params={"nuevo_estado": "validado"})
        assert resp.status_code == 200, resp.text

        db.expire_all()
        pedido = db.query(Pedido).filter(Pedido.id == pedido.id).one()
        assert pedido.estado == "validado"

        pagos = _pagos_del_tenant(db, e["tenant"])
        assert len(pagos) == 1, "el pedido validado a mano registra su Pago"
        pago = pagos[0]
        db.refresh(pago)
        assert pago.concepto == "bazar"
        assert pago.origen == "manual_admin" and pago.proveedor == "manual_admin"
        assert pago.registrado_por == e["admin"].id
        assert pago.tipo_pago == "otro" and pago.metodo_pago == "otro"
        assert pago.estado == "aprobado"
        assert pago.estado_detalle == "bazar_manual"
        assert pago.monto_clp == 15000
        assert pago.referencia_tipo == "pedido"
        assert pago.referencia_id == pedido.id
        assert pago.usuario_id == e["alumno"].id
        assert pedido.pago_id == pago.id

        # Un segundo intento de validar el mismo pedido no crea otro Pago.
        otra = cliente.put(f"/api/v1/pedidos/{pedido.id}/estado",
                           headers=e["headers"], params={"nuevo_estado": "validado"})
        assert otra.status_code == 400, otra.text
        assert len(_pagos_del_tenant(db, e["tenant"])) == 1
    finally:
        _borrar_tenant(db, e["tenant"])


# ── (f) La cortesía NO convierte al alumno en "nuevo que pagó" ───────────────
def test_10_cortesia_no_cuenta_como_alumno_nuevo_que_pago(cliente, db):
    """Alumno nuevo con plan de CORTESÍA no aparece como "nuevo que pagó"; con
    un cobro REAL sí (definición única de `services/alumnos_nuevos`).

    La cortesía deja un `Pago` `aprobado` de $0 con medio `cortesia`: la fila
    existe, pero no es plata cobrada, así que `pagaron`/`nuevos` no la cuentan.
    """
    from app.services import alumnos_nuevos

    e_cortesia = _escenario(db, "nuevocortesia")
    e_pago = _escenario(db, "nuevopago")
    try:
        cortesia = _cargar(cliente, e_cortesia, valor=0,
                           idempotencia=f"corto-{_sufijo()}")
        assert cortesia.status_code == 201, cortesia.text
        assert cortesia.json()["es_cortesia"] is True

        real = _cargar(cliente, e_pago, valor=50000, medio="transferencia",
                       idempotencia=f"real-{_sufijo()}")
        assert real.status_code == 201, real.text
        assert real.json()["es_cortesia"] is False

        hoy = hoy_santiago()
        desde, hasta = hoy - timedelta(days=1), hoy + timedelta(days=1)
        resumen_cortesia = alumnos_nuevos.resumen_alumnos_nuevos(
            db, e_cortesia["tenant"], desde, hasta)
        resumen_real = alumnos_nuevos.resumen_alumnos_nuevos(
            db, e_pago["tenant"], desde, hasta)

        assert resumen_cortesia["pagaron"] == 0, (
            "una cortesía ($0 con medio cortesía) no es un alumno nuevo que pagó")
        assert resumen_cortesia["nuevos"] == 0, (
            "el alumno de una cortesía no entra como nuevo que pagó")
        assert resumen_real["pagaron"] == 1, (
            "un cobro real SÍ cuenta como alumno nuevo que pagó membresía")
        assert resumen_real["nuevos"] == 1
    finally:
        _borrar_tenant(db, e_cortesia["tenant"])
        _borrar_tenant(db, e_pago["tenant"])
