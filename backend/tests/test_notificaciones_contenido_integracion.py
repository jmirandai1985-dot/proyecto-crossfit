"""Integración (SOLO BD de TEST, EMAIL_MODO=noop): contenido de notificaciones e invitación.

Cubre contra la base real de TEST:
  * la migración 104 aplicada (`asunto` y `cuerpo_html` NULL-ables);
  * la vista previa (preview del panel móvil y vista-previa solo-admin) NO registra
    nada en `notificaciones_enviadas`;
  * el envío manual de invitación guarda asunto y cuerpo HTML en su fila (también
    en modo noop) y la dedupe diaria sigue dejando UNA fila;
  * `GET /notificaciones-enviadas/{id}/contenido` devuelve lo guardado, marca
    `contenido_disponible=False` en filas viejas (NULL) y aísla por tenant (404);
  * los tipos sensibles (reset con token) guardan solo el asunto y el endpoint no
    expone `cuerpo_html` ni siquiera si la fila lo tiene (`motivo="sensible"`);
  * la vista previa aísla por tenant (404 para un admin de otro box).

Limpia TODO lo que inserta. Procedimiento (PowerShell desde backend):

    Remove-Item Env:DIRECT_URL -ErrorAction SilentlyContinue
    $env:ENVIRONMENT="test"; $env:EMAIL_MODO="noop"
    py -3.12 -m pytest tests/test_notificaciones_contenido_integracion.py -q -rfE --tb=short --noconftest
"""
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import inspect, text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1.admin import (  # noqa: E402
    preview_invitacion_prueba, enviar_invitacion_prueba,
    vista_previa_invitacion_prueba,
)
from app.api.v1.notificaciones_enviadas import obtener_contenido_notificacion  # noqa: E402
from app.db.database import SessionLocal, engine  # noqa: E402
from app.models.notificacion_enviada import NotificacionEnviada  # noqa: E402
from app.models.plan import Plan  # noqa: E402
from app.models.suscripcion import EstadoSuscripcion, Suscripcion  # noqa: E402
from app.models.usuario import RolUsuario, Usuario  # noqa: E402
from app.services import email_service  # noqa: E402
from app.utils.santiago import ahora_santiago, fin_de_plan_chile, hoy_santiago  # noqa: E402


@pytest.fixture(scope="module")
def db():
    from app.core.config import is_test_db_url, settings

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es TEST: aborto (exporta ENVIRONMENT=test)")
    if not email_service.es_modo_simulado():
        pytest.fail("EMAIL_MODO debe ser noop en TEST: este test NO manda correos reales")
    sesion = SessionLocal()
    yield sesion
    sesion.close()


@pytest.fixture(scope="module")
def escenario(db):
    """Alumno nuevo EN PRUEBA (plan Prueba + suscripción vigente) en un tenant real."""
    plan = db.query(Plan).filter(Plan.nombre == "Prueba").order_by(Plan.id).first()
    plan_creado = False
    if plan is None:
        from app.models.tenant import Tenant
        tenant = db.query(Tenant).order_by(Tenant.id).first()
        if tenant is None:
            pytest.skip("TEST no tiene tenants")
        plan = Plan(tenant_id=tenant.id, nombre="Prueba", creditos=1,
                    es_ilimitado=False, precio_clp=0, duracion_dias=7,
                    activo=True, es_comercial=True)
        db.add(plan)
        db.flush()
        plan_creado = True

    admin = (db.query(Usuario)
             .filter(Usuario.tenant_id == plan.tenant_id,
                     Usuario.rol == RolUsuario.administrador)
             .order_by(Usuario.id).first())
    if admin is None:
        pytest.skip("TEST no tiene un administrador para el tenant del plan Prueba")
    otro = (db.query(Usuario.tenant_id)
            .filter(Usuario.tenant_id != plan.tenant_id).first())
    otro_tenant_id = otro[0] if otro else (plan.tenant_id + 900000)

    sufijo = uuid.uuid4().hex[:10]
    alumno = Usuario(
        tenant_id=plan.tenant_id, nombre=f"Prueba Contenido {sufijo}",
        correo=f"prueba.contenido.{sufijo}@example.com",
        password_hash="x", rol=RolUsuario.alumno, activo=True, estado="activo",
        es_prueba=False,
    )
    db.add(alumno)
    db.flush()

    inicio = ahora_santiago()
    sus = Suscripcion(
        tenant_id=plan.tenant_id, usuario_id=alumno.id, plan_id=plan.id,
        estado=EstadoSuscripcion.activo, creditos_totales=1, creditos_disponibles=1,
        fecha_inicio=inicio, fecha_expiracion=fin_de_plan_chile(inicio, 7),
        es_compra_emergencia=False, puede_comprar_emergencia=True,
    )
    db.add(sus)
    db.commit()

    datos = {
        "alumno_id": alumno.id, "tenant_id": plan.tenant_id,
        "admin": {"usuario_id": admin.id, "tenant_id": plan.tenant_id,
                  "rol": "administrador"},
        "otro_tenant_id": otro_tenant_id,
    }
    try:
        yield datos
    finally:
        db.rollback()
        db.execute(text("DELETE FROM auditoria WHERE entidad = 'usuario' "
                        "AND entidad_id = :a AND accion = 'EMAIL_MANUAL'"),
                   {"a": alumno.id})
        db.execute(text("DELETE FROM notificaciones_enviadas WHERE alumno_id = :a"),
                   {"a": alumno.id})
        db.execute(text("DELETE FROM suscripciones WHERE id = :s"), {"s": sus.id})
        db.execute(text("DELETE FROM usuarios WHERE id = :u"), {"u": alumno.id})
        if plan_creado:
            db.execute(text("DELETE FROM planes WHERE id = :p"), {"p": plan.id})
        db.commit()


def _filas_invitacion(db, alumno_id):
    return db.query(NotificacionEnviada).filter(
        NotificacionEnviada.alumno_id == alumno_id).all()


def _asegurar_envio(db, escenario):
    """La fila de invitación enviada del escenario (la manda si todavía no existe)."""
    filas = _filas_invitacion(db, escenario["alumno_id"])
    if not filas:
        enviar_invitacion_prueba(alumno_id=escenario["alumno_id"], db=db,
                                 current_user=escenario["admin"])
        filas = _filas_invitacion(db, escenario["alumno_id"])
    return filas[0]


# ── Migración 104 ─────────────────────────────────────────────────────────────
def test_01_migracion_104_aplicada(db):
    cols = {c["name"]: c for c in inspect(engine).get_columns("notificaciones_enviadas")}
    assert "asunto" in cols and cols["asunto"]["nullable"] is True
    assert "cuerpo_html" in cols and cols["cuerpo_html"]["nullable"] is True
    version = db.execute(text("SELECT version_num FROM alembic_version")).scalar()
    assert version == "104_notificacion_contenido", (
        f"TEST deberia estar en 104_notificacion_contenido y esta en {version}")


# ── Vista previa: sin efectos ─────────────────────────────────────────────────
def test_02_vista_previa_no_registra_nada_y_elige_el_tipo(db, escenario):
    antes = len(_filas_invitacion(db, escenario["alumno_id"]))
    admin = escenario["admin"]

    payload = vista_previa_invitacion_prueba(
        alumno_id=escenario["alumno_id"], db=db, current_user=admin)
    movil = preview_invitacion_prueba(
        alumno_id=escenario["alumno_id"], db=db, current_user=admin)

    assert payload == movil, "vista-previa y preview arman EXACTAMENTE lo mismo"
    assert payload["tipo"] == "prueba_clase_manual", (
        "alumno sin asistencia de prueba -> recordatorio de clase de prueba")
    assert payload["estado"] == "sin_clase"
    assert payload["asunto"] and payload["html"]
    assert payload["nombre"] in payload["html"]
    assert payload["enviado_hoy"] is False
    assert len(_filas_invitacion(db, escenario["alumno_id"])) == antes == 0, (
        "la vista previa NO registra filas en notificaciones_enviadas")


def test_03_vista_previa_aisla_por_tenant(db, escenario):
    otro_admin = {"usuario_id": escenario["admin"]["usuario_id"],
                  "tenant_id": escenario["otro_tenant_id"], "rol": "administrador"}
    with pytest.raises(HTTPException) as exc:
        vista_previa_invitacion_prueba(
            alumno_id=escenario["alumno_id"], db=db, current_user=otro_admin)
    assert exc.value.status_code == 404
    assert db.query(NotificacionEnviada).filter(
        NotificacionEnviada.alumno_id == escenario["alumno_id"]).count() == 0


# ── Envío manual: guarda contenido (también en EMAIL_MODO=noop) ───────────────
def test_04_envio_manual_guarda_asunto_y_cuerpo(db, escenario):
    admin = escenario["admin"]
    alumno_id = escenario["alumno_id"]

    respuesta = enviar_invitacion_prueba(alumno_id=alumno_id, db=db, current_user=admin)
    assert respuesta["exito"] is True, respuesta
    assert respuesta["ya_enviado"] is False
    assert respuesta["tipo"] == "prueba_clase_manual"

    filas = _filas_invitacion(db, alumno_id)
    assert len(filas) == 1, "una sola fila por envío (la reclama el endpoint)"
    fila = filas[0]
    assert fila.tipo == "prueba_clase_manual"
    assert fila.estado == "enviado"
    assert fila.dia_chile == hoy_santiago()
    assert fila.asunto, "el asunto quedó guardado"
    assert fila.cuerpo_html and "<" in fila.cuerpo_html, "el cuerpo HTML quedó guardado"
    assert "Prueba Contenido" in fila.cuerpo_html
    assert "prueba de prueba" not in (fila.asunto or "").lower()

    # Segundo intento el mismo día: dedupe diaria (no duplica fila ni manda otro).
    repetido = enviar_invitacion_prueba(alumno_id=alumno_id, db=db, current_user=admin)
    assert repetido["exito"] is True and repetido["ya_enviado"] is True
    assert len(_filas_invitacion(db, alumno_id)) == 1


def test_05_contenido_endpoint_y_fila_legacy(db, escenario):
    admin = escenario["admin"]
    fila = _asegurar_envio(db, escenario)

    body = obtener_contenido_notificacion(notif_id=fila.id, db=db, current_user=admin)
    assert body["contenido_disponible"] is True
    assert body["asunto"] == fila.asunto
    assert body["cuerpo_html"] == fila.cuerpo_html
    assert body["destinatario"]

    # Fila anterior a la migración 104: sin asunto ni cuerpo -> "no disponible".
    legacy = NotificacionEnviada(
        alumno_id=escenario["alumno_id"], tenant_id=escenario["tenant_id"],
        tipo="tipo_legacy_sin_contenido", estado="enviado",
        fecha_envio=datetime.now(timezone.utc),
        destinatario_correo="legacy@example.com",
    )
    db.add(legacy)
    db.commit()
    vieja = obtener_contenido_notificacion(notif_id=legacy.id, db=db, current_user=admin)
    assert vieja["contenido_disponible"] is False
    assert vieja["asunto"] is None and vieja["cuerpo_html"] is None


def test_06_contenido_aisla_por_tenant(db, escenario):
    fila = _asegurar_envio(db, escenario)
    otro_admin = {"usuario_id": escenario["admin"]["usuario_id"],
                  "tenant_id": escenario["otro_tenant_id"], "rol": "administrador"}
    with pytest.raises(HTTPException) as exc:
        obtener_contenido_notificacion(notif_id=fila.id, db=db, current_user=otro_admin)
    assert exc.value.status_code == 404


# ── Tipo sensible: no se guarda cuerpo y el endpoint nunca lo expone ─────────
def test_07_tipo_sensible_no_guarda_cuerpo_y_endpoint_no_lo_expone(db, escenario):
    admin = escenario["admin"]
    tenant_id = escenario["tenant_id"]
    correo = f"reset.{uuid.uuid4().hex[:10]}@example.com"
    try:
        # `send_reset_password` arma un link con token de un solo uso. En TEST
        # (EMAIL_MODO=noop) no sale ningún correo real, pero SÍ se registra la fila.
        ok = email_service.send_reset_password(
            "Prueba Contenido", correo,
            "http://localhost:5173/reset-password?token=SECRETO-PRUEBA",
            tenant_id=tenant_id)
        assert ok is True

        fila = (db.query(NotificacionEnviada)
                .filter(NotificacionEnviada.tipo == "reset_password",
                        NotificacionEnviada.destinatario_correo == correo)
                .order_by(NotificacionEnviada.id.desc()).first())
        assert fila is not None
        assert fila.asunto, "el asunto sí se guarda"
        assert fila.cuerpo_html is None, (
            "un correo con token de reset no puede guardar cuerpo_html")
        assert "SECRETO-PRUEBA" not in (fila.asunto or "")

        body = obtener_contenido_notificacion(
            notif_id=fila.id, db=db, current_user=admin)
        assert body["contenido_disponible"] is False
        assert body["motivo"] == "sensible"
        assert body["cuerpo_html"] is None
        assert "SECRETO-PRUEBA" not in str(body)

        # Defensa en profundidad: una fila sensible que SÍ tenga cuerpo (por
        # ejemplo histórica o de un flujo futuro) tampoco se expone.
        expuesta = NotificacionEnviada(
            alumno_id=escenario["alumno_id"], tenant_id=tenant_id,
            tipo="reset_password", estado="enviado",
            fecha_envio=datetime.now(timezone.utc),
            destinatario_correo=correo, asunto="Reset con cuerpo guardado",
            cuerpo_html="<p>token=SECRETO-FILA</p>",
        )
        db.add(expuesta)
        db.commit()
        body2 = obtener_contenido_notificacion(
            notif_id=expuesta.id, db=db, current_user=admin)
        assert body2["contenido_disponible"] is False
        assert body2["motivo"] == "sensible"
        assert body2["cuerpo_html"] is None
        assert "SECRETO-FILA" not in str(body2)
    finally:
        db.rollback()
        db.execute(text(
            "DELETE FROM notificaciones_enviadas WHERE destinatario_correo = :c"),
            {"c": correo})
        db.commit()

