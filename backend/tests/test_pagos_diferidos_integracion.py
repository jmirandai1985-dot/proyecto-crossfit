"""Integracion de los PLANES DIFERIDOS ("paga despues") contra la base TEST.

NO CORRER en la sesion que los escribio: los corre Jebbus contra la rama TEST
(`run_tests.bat` / pytest con el servidor apuntando a TEST). Cada test crea su
propio tenant y lo borra al final (CASCADE), asi que no dejan basura.

Cubre:
  * cargar con `paga_despues`: plan ACTIVO y SIN `Pago` ni transaccion;
  * segunda deuda abierta -> 409;
  * el alumno no ve ni toca la deuda de otro, y solo el admin aprueba/rechaza/ve
    el comprobante (con aislamiento entre boxes);
  * aprobar crea 1 `Pago` + 1 transaccion y es idempotente; rechazar vuelve a
    `pendiente` con el motivo;
  * el webhook aprobado cierra la deuda sin duplicar (ni con un segundo pago);
  * el bloqueo 409 al pedir otro plan es solo para alumnos;
  * el pago diferido aparece en "Ingresos del dia" recien cuando se paga.

Correr (cuando corresponda):
    cd backend && py -3.12 -m pytest tests/test_pagos_diferidos_integracion.py -q
"""
import sys
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.config import is_test_db_url, settings  # noqa: E402
from app.core.security import create_access_token  # noqa: E402
from app.models.pago import Pago  # noqa: E402
from app.models.pago_diferido import (  # noqa: E402
    ESTADO_EN_REVISION,
    ESTADO_PAGADO,
    ESTADO_PENDIENTE,
    PagoDiferido,
)
from app.models.plan import Plan  # noqa: E402
from app.models.suscripcion import Suscripcion  # noqa: E402
from app.models.transaccion_financiera import TransaccionFinanciera  # noqa: E402
from app.models.usuario import RolUsuario, Usuario  # noqa: E402
from app.services import pagos as pagos_svc  # noqa: E402
from app.utils.santiago import ahora_santiago, hoy_santiago  # noqa: E402
from tests.limpieza_test import borrar_tenant as _borrar_tenant  # noqa: E402

API = "/api/v1"
VOUCHER_PRIVADO = "/privado/vouchers/voucher_pago_diferido.png"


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


def _crear_tenant(db, etiqueta="diferido"):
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
        rut=("EX" + uuid.uuid4().hex[:8]).upper(),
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


def _fecha_pago(dias=15):
    return hoy_santiago() + timedelta(days=dias)


def _cargar_diferido(cliente, db, *, tenant, admin, alumno, plan,
                     monto=55000, dias=15, idempotencia=None):
    """POST /suscripciones/cargar-con-cobro con `paga_despues`."""
    resp = cliente.post(
        f"{API}/suscripciones/cargar-con-cobro",
        headers=_token(admin, tenant, "administrador"),
        json={
            "usuario_id": alumno.id, "plan_id": plan.id,
            "valor_cobrado_clp": monto, "medio_pago": "paga_despues",
            "fecha_pago": _fecha_pago(dias).isoformat(),
            "idempotencia": idempotencia or f"idem-{uuid.uuid4().hex[:20]}",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _deuda_de(db, deuda_id: int) -> PagoDiferido:
    db.expire_all()
    return db.query(PagoDiferido).filter(PagoDiferido.id == deuda_id).one()


def _pagos_de_concepto(db, tenant_id: int, concepto="pago_diferido"):
    db.expire_all()
    return db.query(Pago).filter(
        Pago.tenant_id == tenant_id, Pago.concepto == concepto).all()


def _transacciones_de(db, tenant_id: int, referencia_id: int):
    db.expire_all()
    return db.query(TransaccionFinanciera).filter(
        TransaccionFinanciera.tenant_id == tenant_id,
        TransaccionFinanciera.referencia_id == referencia_id).all()


# ── 1. Cargar con "paga después": plan activo y SIN ingreso ──────────────────
def test_cargar_con_paga_despues_activa_el_plan_sin_pago_ni_transaccion(
        cliente, db):
    tenant = _crear_tenant(db)
    try:
        admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin")
        alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Ana Perez")
        plan = _crear_plan(db, tenant)

        data = _cargar_diferido(cliente, db, tenant=tenant, admin=admin,
                                alumno=alumno, plan=plan, monto=55000, dias=15)

        assert data["medio_pago"] == "paga_despues"
        assert data["pago_diferido_id"]
        assert data["fecha_pago"] == _fecha_pago(15).isoformat()
        assert data["pago_id"] is None
        assert data["precio_final_clp"] == 55000
        assert data["es_cortesia"] is False

        # El plan queda ACTIVO igual que cualquier otra carga.
        sus = db.query(Suscripcion).filter(Suscripcion.id == data["id"]).one()
        assert str(getattr(sus.estado, "value", sus.estado)) == "activo"
        assert sus.precio_pagado_clp == 55000
        assert sus.pago_id is None

        # NO hay Pago ni TransaccionFinanciera: el ingreso no existe todavia.
        assert _pagos_de_concepto(db, tenant) == []
        assert _transacciones_de(db, tenant, sus.id) == []

        deuda = _deuda_de(db, data["pago_diferido_id"])
        assert deuda.estado == ESTADO_PENDIENTE
        assert deuda.monto_clp == 55000
        assert deuda.fecha_pago == _fecha_pago(15)
        assert deuda.plan_id == plan.id
        assert deuda.suscripcion_id == sus.id
        assert deuda.alumno_id == alumno.id
        assert deuda.creado_por == admin.id
        assert deuda.pago_id is None and deuda.pagado_en is None

        # El alumno ve su deuda abierta con la etiqueta del inicio.
        mio = cliente.get(f"{API}/pagos-diferidos/mio",
                          headers=_token(alumno, tenant, "alumno"))
        assert mio.status_code == 200, mio.text
        assert mio.json()["id"] == deuda.id
        assert mio.json()["estado"] == ESTADO_PENDIENTE
        assert mio.json()["estado_fecha"] == "antes"
        assert mio.json()["monto_clp"] == 55000
        assert mio.json()["mostrar_aviso"] is False
    finally:
        _borrar_tenant(db, tenant)


# ── 2. Una sola deuda abierta por alumno ─────────────────────────────────────
def test_segunda_deuda_abierta_responde_409(cliente, db):
    tenant = _crear_tenant(db)
    try:
        admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin")
        alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Ana Perez")
        plan = _crear_plan(db, tenant)
        _cargar_diferido(cliente, db, tenant=tenant, admin=admin,
                         alumno=alumno, plan=plan)

        resp = cliente.post(
            f"{API}/suscripciones/cargar-con-cobro",
            headers=_token(admin, tenant, "administrador"),
            json={
                "usuario_id": alumno.id, "plan_id": plan.id,
                "valor_cobrado_clp": 55000, "medio_pago": "paga_despues",
                "fecha_pago": _fecha_pago(20).isoformat(),
                "idempotencia": f"idem-{uuid.uuid4().hex[:20]}",
            },
        )
        assert resp.status_code == 409, resp.text
        assert "plan diferido" in resp.json()["detail"].lower()
        assert db.query(PagoDiferido).filter(
            PagoDiferido.tenant_id == tenant).count() == 1
    finally:
        _borrar_tenant(db, tenant)


# ── 3. Aislamiento: la deuda de uno no la ve ni la toca otro ─────────────────
def test_el_alumno_no_ve_ni_toca_la_deuda_de_otro(cliente, db):
    tenant = _crear_tenant(db)
    tenant_ajeno = _crear_tenant(db, "ajeno")
    try:
        admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin")
        admin_ajeno = _crear_usuario(db, tenant_ajeno, RolUsuario.administrador,
                                     "Admin Ajeno")
        alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Ana Perez")
        otro = _crear_usuario(db, tenant, RolUsuario.alumno, "Beto Otro")
        plan = _crear_plan(db, tenant)
        data = _cargar_diferido(cliente, db, tenant=tenant, admin=admin,
                                alumno=alumno, plan=plan)
        deuda_id = data["pago_diferido_id"]

        headers_otro = _token(otro, tenant, "alumno")
        # Otro alumno del mismo box: no tiene deuda propia -> null y 404.
        mio = cliente.get(f"{API}/pagos-diferidos/mio", headers=headers_otro)
        assert mio.status_code == 200 and mio.json() is None
        comprobante = cliente.post(
            f"{API}/pagos-diferidos/mio/comprobante",
            headers=headers_otro, json={"voucher_url": VOUCHER_PRIVADO})
        assert comprobante.status_code == 404, comprobante.text
        tarjeta = cliente.post(f"{API}/pagos-diferidos/mio/pagar-con-tarjeta",
                               headers=headers_otro)
        assert tarjeta.status_code == 404, tarjeta.text
        # La deuda de Ana sigue intacta.
        assert _deuda_de(db, deuda_id).estado == ESTADO_PENDIENTE

        # Un alumno NO puede usar las rutas del admin.
        for metodo, url in (
            ("get", f"{API}/pagos-diferidos"),
            ("get", f"{API}/pagos-diferidos/resumen"),
            ("get", f"{API}/pagos-diferidos/{deuda_id}/voucher"),
            ("put", f"{API}/pagos-diferidos/{deuda_id}/aprobar"),
            ("put", f"{API}/pagos-diferidos/{deuda_id}/rechazar"),
        ):
            resp = getattr(cliente, metodo)(
                url, headers=_token(alumno, tenant, "alumno"))
            assert resp.status_code == 403, (url, resp.text)

        # Un admin de OTRO box no ve ni aprueba la deuda: 404 y lista vacia.
        headers_ajeno = _token(admin_ajeno, tenant_ajeno, "administrador")
        assert cliente.get(f"{API}/pagos-diferidos/{deuda_id}/voucher",
                           headers=headers_ajeno).status_code == 404
        assert cliente.put(f"{API}/pagos-diferidos/{deuda_id}/aprobar",
                           headers=headers_ajeno).status_code == 404
        lista_ajena = cliente.get(f"{API}/pagos-diferidos",
                                  headers=headers_ajeno)
        assert lista_ajena.status_code == 200 and lista_ajena.json() == []
    finally:
        _borrar_tenant(db, tenant)
        _borrar_tenant(db, tenant_ajeno)


# ── 4. Comprobante -> revisión -> aprobar (1 Pago + 1 transacción, idempotente)
def test_aprobar_crea_un_pago_y_una_transaccion_y_es_idempotente(cliente, db):
    tenant = _crear_tenant(db)
    try:
        admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin")
        alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Ana Perez")
        plan = _crear_plan(db, tenant)
        data = _cargar_diferido(cliente, db, tenant=tenant, admin=admin,
                                alumno=alumno, plan=plan, monto=55000)
        deuda_id = data["pago_diferido_id"]
        suscripcion_id = data["id"]

        headers_alumno = _token(alumno, tenant, "alumno")
        headers_admin = _token(admin, tenant, "administrador")

        # El comprobante tiene que ser del almacenamiento PRIVADO.
        malo = cliente.post(f"{API}/pagos-diferidos/mio/comprobante",
                            headers=headers_alumno,
                            json={"voucher_url": "/static/uploads/x.png"})
        assert malo.status_code == 422, malo.text

        subido = cliente.post(f"{API}/pagos-diferidos/mio/comprobante",
                              headers=headers_alumno,
                              json={"voucher_url": VOUCHER_PRIVADO})
        assert subido.status_code == 200, subido.text
        assert subido.json()["estado"] == ESTADO_EN_REVISION
        assert _deuda_de(db, deuda_id).estado == ESTADO_EN_REVISION

        # El panel muestra la deuda en revision con su comprobante.
        lista = cliente.get(f"{API}/pagos-diferidos", headers=headers_admin)
        assert lista.status_code == 200, lista.text
        filas = [f for f in lista.json() if f["id"] == deuda_id]
        assert len(filas) == 1
        assert filas[0]["estado"] == ESTADO_EN_REVISION
        assert filas[0]["tiene_comprobante"] is True
        assert filas[0]["monto_clp"] == 55000
        resumen = cliente.get(f"{API}/pagos-diferidos/resumen",
                              headers=headers_admin)
        assert resumen.json() == {"cantidad": 1, "total_clp": 55000,
                                  "vencidos": 0, "vence_hoy": 0}

        aprobado = cliente.put(f"{API}/pagos-diferidos/{deuda_id}/aprobar",
                               headers=headers_admin)
        assert aprobado.status_code == 200, aprobado.text
        body = aprobado.json()
        assert body["estado"] == ESTADO_PAGADO
        assert body["ya_estaba"] is False
        assert body["aprobado_por"] == admin.id

        pagos = _pagos_de_concepto(db, tenant)
        assert len(pagos) == 1
        pago = pagos[0]
        assert pago.estado == "aprobado"
        assert pago.origen == "manual_admin"
        assert pago.registrado_por == admin.id
        assert pago.metodo_pago == "transferencia"
        assert pago.tipo_pago == "transferencia"
        assert pago.monto_clp == 55000
        assert pago.referencia_tipo == "pago_diferido"
        assert pago.referencia_id == deuda_id
        assert pago.external_reference.startswith("manual:")

        transacciones = _transacciones_de(db, tenant, suscripcion_id)
        assert len(transacciones) == 1
        tx = transacciones[0]
        assert tx.tipo == "ingreso" and tx.categoria == "membresia"
        assert int(tx.monto) == 55000
        assert tx.referencia_tipo == "suscripcion"
        assert "Pago diferido" in (tx.descripcion or "")

        deuda = _deuda_de(db, deuda_id)
        assert deuda.estado == ESTADO_PAGADO
        assert deuda.pago_id == pago.id
        assert deuda.pagado_en is not None
        assert deuda.aprobado_por == admin.id

        # Aprobar de nuevo NO duplica nada (doble clic / dos pestanas).
        repetido = cliente.put(f"{API}/pagos-diferidos/{deuda_id}/aprobar",
                               headers=headers_admin)
        assert repetido.status_code == 200, repetido.text
        assert repetido.json()["ya_estaba"] is True
        assert len(_pagos_de_concepto(db, tenant)) == 1
        assert len(_transacciones_de(db, tenant, suscripcion_id)) == 1

        # Cerrada la deuda: el alumno ya no la ve y puede pedir otro plan.
        assert cliente.get(f"{API}/pagos-diferidos/mio",
                           headers=headers_alumno).json() is None
        plan2 = _crear_plan(db, tenant, nombre="Plan Nuevo")
        solicitud = cliente.post(
            f"{API}/solicitudes/solicitar", headers=headers_alumno,
            json={"tenant_id": tenant, "alumno_id": alumno.id,
                  "plan_id": plan2.id})
        assert solicitud.status_code == 201, solicitud.text
    finally:
        _borrar_tenant(db, tenant)


# ── 5. Rechazar: vuelve a pendiente con el motivo, sin registrar ingreso ──────
def test_rechazar_vuelve_a_pendiente_con_motivo(cliente, db):
    tenant = _crear_tenant(db)
    try:
        admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin")
        alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Ana Perez")
        plan = _crear_plan(db, tenant)
        data = _cargar_diferido(cliente, db, tenant=tenant, admin=admin,
                                alumno=alumno, plan=plan)
        deuda_id = data["pago_diferido_id"]
        headers_alumno = _token(alumno, tenant, "alumno")
        headers_admin = _token(admin, tenant, "administrador")

        cliente.post(f"{API}/pagos-diferidos/mio/comprobante",
                     headers=headers_alumno,
                     json={"voucher_url": VOUCHER_PRIVADO})

        rechazo = cliente.put(
            f"{API}/pagos-diferidos/{deuda_id}/rechazar",
            headers=headers_admin, json={"comentario": "El monto no coincide"})
        assert rechazo.status_code == 200, rechazo.text
        assert rechazo.json()["estado"] == ESTADO_PENDIENTE

        deuda = _deuda_de(db, deuda_id)
        assert deuda.estado == ESTADO_PENDIENTE
        assert deuda.voucher_url is None
        assert deuda.voucher_subido_en is None
        assert deuda.comentario_admin == "El monto no coincide"
        # Nada de dinero registrado.
        assert _pagos_de_concepto(db, tenant) == []
        assert _transacciones_de(db, tenant, data["id"]) == []

        # El alumno ve el motivo y puede volver a pagar.
        mio = cliente.get(f"{API}/pagos-diferidos/mio", headers=headers_alumno)
        assert mio.json()["comentario_admin"] == "El monto no coincide"
        assert mio.json()["estado"] == ESTADO_PENDIENTE

        # Rechazar de nuevo (ya no esta en revision) responde 409.
        otra = cliente.put(f"{API}/pagos-diferidos/{deuda_id}/rechazar",
                           headers=headers_admin, json={})
        assert otra.status_code == 409, otra.text
    finally:
        _borrar_tenant(db, tenant)


# ── 6. Webhook aprobado: cierra la deuda sin duplicar ─────────────────────────
def _pago_diferido_iniciado(db, *, deuda, monto):
    """Un `Pago` de plan diferido como el que crea `pagar_con_tarjeta` (sin MP)."""
    pago = Pago(
        tenant_id=deuda.tenant_id,
        usuario_id=deuda.alumno_id,
        concepto="pago_diferido",
        referencia_tipo="pago_diferido",
        referencia_id=deuda.id,
        monto_clp=int(monto),
        origen="mercadopago",
        estado="iniciado",
        external_reference=str(uuid.uuid4()),
    )
    db.add(pago)
    db.commit()
    db.refresh(pago)
    return pago


def _detalle_mp(pago, monto):
    return {
        "id": str(uuid.uuid4().int)[:18],
        "status": "approved",
        "status_detail": "accredited",
        "transaction_amount": int(monto),
        "payment_method_id": "visa",
        "payment_type_id": "credit_card",
        "external_reference": pago.external_reference,
        "date_approved": ahora_santiago().isoformat(),
        "live_mode": False,
    }


def test_webhook_aprobado_cierra_la_deuda_sin_duplicar(cliente, db):
    tenant = _crear_tenant(db)
    try:
        admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin")
        alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Ana Perez")
        plan = _crear_plan(db, tenant)
        data = _cargar_diferido(cliente, db, tenant=tenant, admin=admin,
                                alumno=alumno, plan=plan, monto=55000)
        deuda_id = data["pago_diferido_id"]
        suscripcion_id = data["id"]
        deuda = _deuda_de(db, deuda_id)

        pago = _pago_diferido_iniciado(db, deuda=deuda, monto=55000)
        detalle = _detalle_mp(pago, 55000)
        assert pagos_svc.aplicar_pago(db, pago, detalle) == "aplicado"

        deuda = _deuda_de(db, deuda_id)
        assert deuda.estado == ESTADO_PAGADO
        assert deuda.pago_id == pago.id
        assert deuda.pagado_en is not None
        # El cierre por tarjeta no tiene admin detras.
        assert deuda.aprobado_por is None
        transacciones = _transacciones_de(db, tenant, suscripcion_id)
        assert len(transacciones) == 1
        assert transacciones[0].categoria == "membresia"
        assert int(transacciones[0].monto) == 55000

        # Reintento exacto del webhook: `duplicado` y nada nuevo.
        db.refresh(pago)
        assert pagos_svc.aplicar_pago(db, pago, detalle) == "duplicado"
        assert len(_transacciones_de(db, tenant, suscripcion_id)) == 1

        # Un SEGUNDO pago aprobado para la misma deuda no duplica el ingreso.
        otro_pago = _pago_diferido_iniciado(db, deuda=deuda, monto=55000)
        assert pagos_svc.aplicar_pago(
            db, otro_pago, _detalle_mp(otro_pago, 55000)) == "aplicado"
        deuda = _deuda_de(db, deuda_id)
        assert deuda.pago_id == pago.id          # sigue apuntando al primero
        assert len(_transacciones_de(db, tenant, suscripcion_id)) == 1
    finally:
        _borrar_tenant(db, tenant)


# ── 7. Bloqueo 409 al pedir otro plan: SOLO para alumnos ──────────────────────
def test_bloqueo_409_al_pedir_otro_plan_solo_para_alumnos(cliente, db):
    tenant = _crear_tenant(db)
    try:
        admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin")
        alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Ana Perez")
        plan = _crear_plan(db, tenant)
        plan2 = _crear_plan(db, tenant, nombre="Plan Nuevo")
        _cargar_diferido(cliente, db, tenant=tenant, admin=admin,
                         alumno=alumno, plan=plan)

        headers_alumno = _token(alumno, tenant, "alumno")
        # Solicitar un plan (transferencia) -> 409 con codigo estable.
        solicitud = cliente.post(
            f"{API}/solicitudes/solicitar", headers=headers_alumno,
            json={"tenant_id": tenant, "alumno_id": alumno.id,
                  "plan_id": plan2.id})
        assert solicitud.status_code == 409, solicitud.text
        assert solicitud.json()["codigo"] == "pago_diferido_pendiente"
        assert "plan diferido" in solicitud.json()["detail"].lower()

        # Pagar con tarjeta un plan nuevo -> 409 con el mismo codigo (va antes
        # del fail-fast de la pasarela).
        tarjeta = cliente.post(
            f"{API}/pagos/membresia", headers=headers_alumno,
            json={"plan_id": plan2.id})
        assert tarjeta.status_code == 409, tarjeta.text
        assert tarjeta.json()["codigo"] == "pago_diferido_pendiente"

        # El ADMIN no se bloquea: carga planes igual desde el panel.
        del_admin = cliente.post(
            f"{API}/solicitudes/solicitar",
            headers=_token(admin, tenant, "administrador"),
            json={"tenant_id": tenant, "alumno_id": alumno.id,
                  "plan_id": plan2.id})
        assert del_admin.status_code == 201, del_admin.text
    finally:
        _borrar_tenant(db, tenant)


# ── 8. "Ingresos del día": aparece recién cuando se paga ──────────────────────
def test_pago_diferido_aparece_en_ingresos_del_dia_solo_al_pagarse(cliente, db):
    tenant = _crear_tenant(db)
    try:
        admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin")
        alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Ana Perez")
        plan = _crear_plan(db, tenant)
        headers_admin = _token(admin, tenant, "administrador")
        headers_alumno = _token(alumno, tenant, "alumno")

        data = _cargar_diferido(cliente, db, tenant=tenant, admin=admin,
                                alumno=alumno, plan=plan, monto=55000)
        deuda_id = data["pago_diferido_id"]

        # Impago: NO hay ningún cobro en "Ingresos del día".
        antes = cliente.get(f"{API}/admin/pagos-del-dia", headers=headers_admin)
        assert antes.status_code == 200, antes.text
        assert antes.json()["pagos"] == []
        assert antes.json()["resumen"]["cantidad"] == 0

        # Se paga por transferencia (comprobante aprobado).
        cliente.post(f"{API}/pagos-diferidos/mio/comprobante",
                     headers=headers_alumno,
                     json={"voucher_url": VOUCHER_PRIVADO})
        aprobado = cliente.put(f"{API}/pagos-diferidos/{deuda_id}/aprobar",
                               headers=headers_admin)
        assert aprobado.status_code == 200, aprobado.text

        despues = cliente.get(f"{API}/admin/pagos-del-dia",
                              headers=headers_admin)
        assert despues.status_code == 200, despues.text
        pagos = despues.json()["pagos"]
        assert len(pagos) == 1
        fila = pagos[0]
        assert fila["monto_clp"] == 55000
        assert fila["origen"] == "membresia"
        assert fila["estado"] == "activo"
        assert fila["plan"].startswith("Plan Full")
        assert despues.json()["resumen"]["total_clp"] == 55000
    finally:
        _borrar_tenant(db, tenant)
