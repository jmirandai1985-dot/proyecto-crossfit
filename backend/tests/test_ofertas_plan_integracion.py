"""Integración de las OFERTAS DE PLAN (promociones por oferta, Parte A) en la rama TEST.

Qué fija (contra la API real con `TestClient`, cada test en su propio box de prueba):

  1. El admin ofrece un plan promo (`solo_oferta = true`) a UN alumno y **solo ese
     alumno ve el plan** en `GET /planes` y en `GET /planes/{id}`; otro alumno del
     mismo box no lo ve (404 en el detalle) y el staff lo sigue viendo.
  2. El aviso de la campana nace con tipo `oferta_plan` y desaparece (soft delete)
     cuando el admin ANULA la oferta o cuando el pago la cierra (`pagada`).
  3. Una oferta ANULADA o PAGADA deja de mostrar el plan.
  4. Oferta duplicada y deuda abierta responden **409** con `detail` en espanol
     claro (la UI lo muestra tal cual).
  5. El medio de cobro manual `tarjeta` se puede cargar y sale como "Tarjeta".
  6. Si el alumno YA tiene un plan vigente, el pago aprueba la solicitud y el plan
     queda EN COLA: la oferta se cierra igual (`pagada`) y su aviso se borra.
  7. "Borrar todas" de la campana NO se lleva el aviso de oferta pendiente (es el
     único camino del alumno a su oferta) y el N confirmado es el que se borra.

Necesita la rama TEST con la migracion 107 aplicada y el servidor NO hace falta
(`TestClient`). Si falta la migracion, el archivo se SALTA (no escribe nada).

    cd backend && py -3.12 -m pytest tests/test_ofertas_plan_integracion.py -q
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
from app.models.notificacion import Notificacion  # noqa: E402
from app.models.oferta_plan import (  # noqa: E402
    ESTADO_ANULADA, ESTADO_PAGADA, ESTADO_PENDIENTE, TIPO_AVISO_OFERTA,
    OfertaPlan,
)
from app.models.pago import Pago  # noqa: E402
from app.models.pago_diferido import PagoDiferido  # noqa: E402
from app.models.plan import Plan  # noqa: E402
from app.models.solicitud_plan import SolicitudPlan  # noqa: E402
from app.models.suscripcion import Suscripcion  # noqa: E402
from app.models.usuario import RolUsuario, Usuario  # noqa: E402
from app.services import ofertas_plan as servicio_ofertas  # noqa: E402
from app.services import pagos_del_dia  # noqa: E402
from app.utils.santiago import hoy_santiago  # noqa: E402
from tests.limpieza_test import borrar_tenant as _borrar_tenant  # noqa: E402

CLAVES_PLAN = ["id", "nombre", "precio_clp", "creditos", "es_ilimitado",
               "periodo_meses", "duracion_dias"]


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
def _requiere_migracion_107(db):
    """No toca TEST si el esquema todavia no tiene `planes.solo_oferta`."""
    columna = db.execute(text(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name = 'planes' AND column_name = 'solo_oferta'"
    ), {}).scalar()
    tabla = db.execute(text(
        "SELECT to_regclass('public.ofertas_plan') IS NOT NULL"
    ), {}).scalar()
    if not columna or not tabla:
        pytest.skip("Pendiente en TEST: falta la migracion 107 (solo_oferta + ofertas_plan)")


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


def _crear_tenant(db, etiqueta="ofertas"):
    suf = _sufijo()
    tid = db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :p, true, now()) RETURNING id
    """), {"n": f"Box {etiqueta} {suf}", "s": f"box-{etiqueta}-{suf}",
           "p": str(uuid.uuid4())}).scalar()
    db.commit()
    return tid


def _crear_usuario(db, tenant_id, rol, nombre):
    usuario = Usuario(
        tenant_id=tenant_id, rut=("OF" + uuid.uuid4().hex[:8]).upper(),
        nombre=nombre, correo=f"{uuid.uuid4().hex[:10]}@test.local",
        password_hash="x", rol=rol, activo=True, estado="activo",
    )
    db.add(usuario)
    db.commit()
    db.refresh(usuario)
    return usuario


def _crear_plan(db, tenant_id, nombre, *, solo_oferta=False, precio=39000,
                creditos=12, ilimitado=False):
    plan = Plan(
        tenant_id=tenant_id, nombre=f"{nombre} {_sufijo()[:5]}",
        precio_clp=precio, duracion_dias=30, creditos=creditos,
        es_ilimitado=ilimitado, genero=None, activo=True, es_comercial=True,
        solo_oferta=solo_oferta,
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return plan


def _token(usuario, tenant_id, rol):
    return {"Authorization": "Bearer " + create_access_token({
        "usuario_id": usuario.id, "tenant_id": tenant_id,
        "rol": rol, "correo": usuario.correo,
    })}


def _escenario(db):
    """Box nuevo con admin, coach, dos alumnos, un plan promo y uno normal."""
    tenant = _crear_tenant(db)
    admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin Ofertas")
    coach = _crear_usuario(db, tenant, RolUsuario.coach, "Coach Ofertas")
    alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Alumno Uno")
    otro = _crear_usuario(db, tenant, RolUsuario.alumno, "Alumno Dos")
    promo = _crear_plan(db, tenant, "Promo Oferta", solo_oferta=True)
    normal = _crear_plan(db, tenant, "Plan Normal", solo_oferta=False)
    return {
        "tenant": tenant, "admin": admin, "coach": coach,
        "alumno": alumno, "otro": otro, "promo": promo, "normal": normal,
        "h_admin": _token(admin, tenant, "administrador"),
        "h_coach": _token(coach, tenant, "coach"),
        "h_alumno": _token(alumno, tenant, "alumno"),
        "h_otro": _token(otro, tenant, "alumno"),
    }


def _planes(cliente, headers):
    resp = cliente.get("/api/v1/planes?activo=true", headers=headers)
    assert resp.status_code == 200, resp.text
    return {p["id"] for p in resp.json()}


# ── 1. Ofrecer: solo el alumno de la oferta ve el plan promo ─────────────────
def test_1_ofrecer_promo_el_plan_se_ve_solo_para_el_alumno_con_oferta(cliente, db):
    e = _escenario(db)
    try:
        # Antes de la oferta: nadie del alumnado ve el plan promo.
        assert e["promo"].id not in _planes(cliente, e["h_alumno"])
        assert e["normal"].id in _planes(cliente, e["h_alumno"])
        assert e["promo"].id not in _planes(cliente, e["h_otro"])
        # El staff si lo ve.
        assert e["promo"].id in _planes(cliente, e["h_admin"])
        assert e["promo"].id in _planes(cliente, e["h_coach"])

        resp = cliente.post("/api/v1/ofertas-plan", headers=e["h_admin"],
                            json={"alumno_id": e["alumno"].id,
                                  "plan_id": e["promo"].id})
        assert resp.status_code == 201, resp.text
        oferta = resp.json()
        assert list(oferta.keys()) == ["id", "estado", "created_at", "plan"]
        assert oferta["estado"] == ESTADO_PENDIENTE
        assert list(oferta["plan"].keys()) == CLAVES_PLAN
        assert oferta["plan"]["id"] == e["promo"].id

        # Ahora el alumno de la oferta SI ve el plan (listado y detalle).
        assert e["promo"].id in _planes(cliente, e["h_alumno"])
        detalle = cliente.get(f"/api/v1/planes/{e['promo'].id}",
                              headers=e["h_alumno"])
        assert detalle.status_code == 200, detalle.text
        # El otro alumno del MISMO box sigue sin verlo (404, sin revelar nada).
        assert e["promo"].id not in _planes(cliente, e["h_otro"])
        assert cliente.get(f"/api/v1/planes/{e['promo'].id}",
                           headers=e["h_otro"]).status_code == 404

        # /mias trae la oferta con el plan anidado; el otro alumno no ve nada.
        mias = cliente.get("/api/v1/ofertas-plan/mias", headers=e["h_alumno"])
        assert mias.status_code == 200, mias.text
        assert [o["id"] for o in mias.json()] == [oferta["id"]]
        assert mias.json()[0]["plan"]["nombre"] == e["promo"].nombre
        assert cliente.get("/api/v1/ofertas-plan/mias",
                           headers=e["h_otro"]).json() == []

        # La lista del admin (todos los estados) y el catalogo promo.
        lista = cliente.get(f"/api/v1/ofertas-plan?alumno_id={e['alumno'].id}",
                            headers=e["h_admin"])
        assert lista.status_code == 200, lista.text
        assert [(o["id"], o["estado"]) for o in lista.json()] == [
            (oferta["id"], ESTADO_PENDIENTE)]
        catalogo = cliente.get("/api/v1/ofertas-plan/planes-promo",
                               headers=e["h_admin"])
        assert catalogo.status_code == 200, catalogo.text
        assert [p["id"] for p in catalogo.json()] == [e["promo"].id]
        assert list(catalogo.json()[0].keys()) == CLAVES_PLAN

        # El aviso de la campana nace con el tipo `oferta_plan`.
        avisos = db.query(Notificacion).filter(
            Notificacion.alumno_id == e["alumno"].id,
            Notificacion.tipo == TIPO_AVISO_OFERTA,
        ).all()
        assert len(avisos) == 1
        assert e["promo"].nombre in avisos[0].mensaje
        assert avisos[0].eliminada_en is None

        # El alumno no puede ofrecer (solo admin).
        assert cliente.post("/api/v1/ofertas-plan", headers=e["h_alumno"],
                            json={"alumno_id": e["alumno"].id,
                                  "plan_id": e["promo"].id}).status_code == 403
    finally:
        _borrar_tenant(db, e["tenant"])


def _ofrecer(cliente, e):
    resp = cliente.post("/api/v1/ofertas-plan", headers=e["h_admin"],
                        json={"alumno_id": e["alumno"].id,
                              "plan_id": e["promo"].id})
    assert resp.status_code == 201, resp.text
    return resp.json()


def _aviso_de_la_oferta(db, alumno_id):
    """El aviso de campana de las ofertas de ese alumno (o `None`)."""
    aviso = db.query(Notificacion).filter(
        Notificacion.alumno_id == alumno_id,
        Notificacion.tipo == TIPO_AVISO_OFERTA,
    ).first()
    if aviso is not None:
        db.refresh(aviso)
    return aviso


# ── 2. Anular: el plan deja de verse y el aviso desaparece ───────────────────
def test_2_anular_quita_el_aviso_y_deja_de_mostrar_el_plan(cliente, db):
    e = _escenario(db)
    try:
        oferta = _ofrecer(cliente, e)
        assert e["promo"].id in _planes(cliente, e["h_alumno"])

        # Anular va SIN body (contrato) y responde la oferta anulada.
        resp = cliente.post(f"/api/v1/ofertas-plan/{oferta['id']}/anular",
                            headers=e["h_admin"])
        assert resp.status_code == 200, resp.text
        assert resp.json()["estado"] == ESTADO_ANULADA

        # La oferta anulada deja de mostrar el plan (listado y detalle).
        assert e["promo"].id not in _planes(cliente, e["h_alumno"])
        assert cliente.get(f"/api/v1/planes/{e['promo'].id}",
                           headers=e["h_alumno"]).status_code == 404
        # Ya no esta en /mias (solo pendientes), pero si en la lista del admin.
        assert cliente.get("/api/v1/ofertas-plan/mias",
                           headers=e["h_alumno"]).json() == []
        lista = cliente.get(f"/api/v1/ofertas-plan?alumno_id={e['alumno'].id}",
                            headers=e["h_admin"]).json()
        assert [(o["id"], o["estado"]) for o in lista] == [
            (oferta["id"], ESTADO_ANULADA)]
        # El aviso de la campana quedo borrado (soft delete).
        assert _aviso_de_la_oferta(db, e["alumno"].id).eliminada_en is not None
        # Una segunda anulacion es 409 (no se reescribe el historial).
        otra = cliente.post(f"/api/v1/ofertas-plan/{oferta['id']}/anular",
                            headers=e["h_admin"])
        assert otra.status_code == 409 and otra.json()["detail"]
    finally:
        _borrar_tenant(db, e["tenant"])


# ── 3. Pagar: la oferta queda pagada y el aviso se borra ─────────────────────
def test_3_pagar_cierra_la_oferta_y_borra_el_aviso(cliente, db):
    e = _escenario(db)
    try:
        oferta = _ofrecer(cliente, e)
        # `marcar_pagada` es lo que llama el flujo de pago al confirmar el cobro.
        cerradas = servicio_ofertas.marcar_pagada(
            db, tenant_id=e["tenant"], alumno_id=e["alumno"].id,
            plan_id=e["promo"].id)
        assert cerradas == 1

        fila = db.query(OfertaPlan).filter(OfertaPlan.id == oferta["id"]).first()
        db.refresh(fila)
        assert fila.estado == ESTADO_PAGADA and fila.pagada_en is not None

        # La oferta pagada deja de mostrar el plan y sale de /mias.
        assert e["promo"].id not in _planes(cliente, e["h_alumno"])
        assert cliente.get(f"/api/v1/planes/{e['promo'].id}",
                           headers=e["h_alumno"]).status_code == 404
        assert cliente.get("/api/v1/ofertas-plan/mias",
                           headers=e["h_alumno"]).json() == []
        lista = cliente.get(f"/api/v1/ofertas-plan?alumno_id={e['alumno'].id}",
                            headers=e["h_admin"]).json()
        assert [(o["id"], o["estado"]) for o in lista] == [
            (oferta["id"], ESTADO_PAGADA)]
        assert _aviso_de_la_oferta(db, e["alumno"].id).eliminada_en is not None
        # Volver a pagar no hace nada (idempotente).
        assert servicio_ofertas.marcar_pagada(
            db, tenant_id=e["tenant"], alumno_id=e["alumno"].id,
            plan_id=e["promo"].id) == 0
    finally:
        _borrar_tenant(db, e["tenant"])


# ── 4. Errores de negocio: 409 con detail claro ──────────────────────────────
def test_4_oferta_duplicada_y_deuda_abierta_responden_409(cliente, db):
    e = _escenario(db)
    try:
        _ofrecer(cliente, e)
        # Oferta duplicada: misma oferta pendiente del mismo plan.
        repetida = cliente.post("/api/v1/ofertas-plan", headers=e["h_admin"],
                                json={"alumno_id": e["alumno"].id,
                                      "plan_id": e["promo"].id})
        assert repetida.status_code == 409, repetida.text
        assert "oferta pendiente" in repetida.json()["detail"]

        # Deuda abierta (plan diferido "Paga despues").
        hoy = hoy_santiago()
        sus = Suscripcion(
            tenant_id=e["tenant"], usuario_id=e["otro"].id,
            plan_id=e["normal"].id, estado="activo",
            creditos_totales=12, creditos_disponibles=12,
            fecha_inicio=datetime.combine(hoy, datetime.min.time(),
                                          tzinfo=timezone.utc),
            fecha_expiracion=datetime.combine(hoy + timedelta(days=30),
                                              datetime.max.time(),
                                              tzinfo=timezone.utc),
            precio_pagado_clp=e["normal"].precio_clp,
        )
        db.add(sus)
        db.commit()
        db.refresh(sus)
        db.add(PagoDiferido(
            tenant_id=e["tenant"], alumno_id=e["otro"].id,
            suscripcion_id=sus.id, plan_id=e["normal"].id,
            monto_clp=39000, fecha_pago=hoy + timedelta(days=15),
            estado="pendiente",
        ))
        db.commit()
        con_deuda = cliente.post("/api/v1/ofertas-plan", headers=e["h_admin"],
                                 json={"alumno_id": e["otro"].id,
                                       "plan_id": e["promo"].id})
        assert con_deuda.status_code == 409, con_deuda.text
        assert "Paga después" in con_deuda.json()["detail"]

        # Un plan que no es promo no se puede ofrecer (400, no 409).
        no_promo = cliente.post("/api/v1/ofertas-plan", headers=e["h_admin"],
                                json={"alumno_id": e["alumno"].id,
                                      "plan_id": e["normal"].id})
        assert no_promo.status_code == 400, no_promo.text
    finally:
        _borrar_tenant(db, e["tenant"])


# ── 5. Medio de cobro manual `tarjeta` ───────────────────────────────────────
def test_5_cargar_plan_con_cobro_acepta_el_medio_tarjeta(cliente, db):
    e = _escenario(db)
    try:
        resp = cliente.post(
            "/api/v1/suscripciones/cargar-con-cobro", headers=e["h_admin"],
            json={"usuario_id": e["alumno"].id, "plan_id": e["normal"].id,
                  "valor_cobrado_clp": 39000, "medio_pago": "tarjeta",
                  "idempotencia": f"tarjeta_{_sufijo()}"})
        assert resp.status_code in (200, 201), resp.text
        pago_id = resp.json().get("pago_id")
        assert pago_id, "el cobro manual tiene que crear su Pago"
        pago = db.query(Pago).filter(Pago.id == pago_id).first()
        db.refresh(pago)
        assert pago.tipo_pago == "tarjeta"
        # En "Pagos del dia" / ficha / ingresos sale la etiqueta "Tarjeta".
        datos = pagos_del_dia.medio_y_cargado_por(pago, e["admin"].nombre)
        assert datos["medio_pago"] == "Tarjeta"
        # Un medio inventado no se cuela (422 del body, o 403 si es el alumno).
        malo = cliente.post(
            "/api/v1/suscripciones/cargar-con-cobro", headers=e["h_admin"],
            json={"usuario_id": e["alumno"].id, "plan_id": e["normal"].id,
                  "valor_cobrado_clp": 39000, "medio_pago": "cripto"})
        assert malo.status_code == 422
    finally:
        _borrar_tenant(db, e["tenant"])


# ── 6. Pagar con el plan EN COLA: la oferta se cierra igual ─────────────────
def test_6_pagar_con_plan_vigente_deja_el_plan_en_cola_y_cierra_la_oferta(cliente, db):
    """El plan nuevo espera su turno, pero el pago ya está confirmado: la oferta
    pasa a `pagada` y su aviso sale de la campana (antes quedaba `pendiente`)."""
    e = _escenario(db)
    try:
        oferta = _ofrecer(cliente, e)
        hoy = hoy_santiago()
        # El alumno YA tiene un plan pagado, vigente y con clases: la regla de cola
        # manda el plan promo a esperar su turno.
        db.add(Suscripcion(
            tenant_id=e["tenant"], usuario_id=e["alumno"].id,
            plan_id=e["normal"].id, estado="activo",
            creditos_totales=12, creditos_disponibles=12,
            fecha_inicio=datetime.combine(hoy, datetime.min.time(),
                                          tzinfo=timezone.utc),
            fecha_expiracion=datetime.combine(hoy + timedelta(days=30),
                                              datetime.max.time(),
                                              tzinfo=timezone.utc),
            precio_pagado_clp=e["normal"].precio_clp,
        ))
        db.commit()

        # La solicitud pendiente del plan promo (la que deja la compra online).
        solicitud = SolicitudPlan(
            tenant_id=e["tenant"], alumno_id=e["alumno"].id,
            plan_id=e["promo"].id, estado="pending",
            precio_clp_snapshot=e["promo"].precio_clp,
            precio_final_clp=e["promo"].precio_clp,
        )
        db.add(solicitud)
        db.commit()
        db.refresh(solicitud)

        resp = cliente.put(f"/api/v1/solicitudes/{solicitud.id}/aprobar",
                           headers=e["h_admin"])
        assert resp.status_code == 200, resp.text
        assert resp.json().get("estado") == "en_cola", "el plan quedó EN COLA"

        db.refresh(solicitud)
        assert solicitud.estado == "en_cola"

        # La oferta se cerró por el pago aunque el plan no se haya activado aún.
        fila = db.query(OfertaPlan).filter(OfertaPlan.id == oferta["id"]).first()
        db.refresh(fila)
        assert fila.estado == ESTADO_PAGADA and fila.pagada_en is not None
        assert _aviso_de_la_oferta(db, e["alumno"].id).eliminada_en is not None
    finally:
        _borrar_tenant(db, e["tenant"])


# ── 7. "Borrar todas" deja vivo el aviso de la oferta pendiente ──────────────
def test_7_borrar_todas_deja_vivo_el_aviso_de_la_oferta_pendiente(cliente, db):
    e = _escenario(db)
    try:
        _ofrecer(cliente, e)
        aviso_oferta = _aviso_de_la_oferta(db, e["alumno"].id)
        assert aviso_oferta is not None and aviso_oferta.eliminada_en is None

        # Además del aviso de oferta, el alumno tiene un aviso normal en su campana.
        db.add(Notificacion(alumno_id=e["alumno"].id, tipo="aprobado",
                            mensaje="Tu plan quedó activo", leida=False))
        db.commit()

        listado = cliente.get("/api/v1/notificaciones", headers=e["h_alumno"])
        assert listado.status_code == 200, listado.text
        tipos = [n["tipo"] for n in listado.json()]
        assert TIPO_AVISO_OFERTA in tipos and "aprobado" in tipos, (
            "el aviso de oferta se sigue listando en la campana")
        # El N que confirma el panel excluye los avisos de oferta (misma regla que
        # `CampanaNotificaciones.jsx`).
        n_borrable = len([t for t in tipos if t != TIPO_AVISO_OFERTA])
        assert n_borrable == 1

        # Confirmar el total INCLUYENDO la oferta es 409 con el N real (no borra).
        malo = cliente.delete("/api/v1/notificaciones", headers=e["h_alumno"],
                              params={"confirmar": len(tipos)})
        assert malo.status_code == 409, malo.text
        assert malo.json()["detail"]["total_actual"] == n_borrable

        # Con el N correcto se borra el aviso normal y el de la oferta queda vivo.
        borrado = cliente.delete("/api/v1/notificaciones", headers=e["h_alumno"],
                                 params={"confirmar": n_borrable})
        assert borrado.status_code == 200, borrado.text
        assert borrado.json()["eliminadas"] == n_borrable
        assert _aviso_de_la_oferta(db, e["alumno"].id).eliminada_en is None, (
            "Borrar todas nunca se lleva el aviso de la oferta")
        # La oferta sigue pendiente: el alumno puede llegar a ella desde su campana.
        assert len(cliente.get("/api/v1/ofertas-plan/mias",
                               headers=e["h_alumno"]).json()) == 1
    finally:
        _borrar_tenant(db, e["tenant"])




