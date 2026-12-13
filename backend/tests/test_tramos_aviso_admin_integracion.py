"""Aviso al ADMIN del flujo de tramos (campana + correo) — INTEGRACIÓN contra TEST.

Cubre la mudanza de la Tanda 2 (13/12/2026): el correo al admin lo enviaba
`promociones_referidos_service._enviar_correos` y ahora vive en
`tramos_referidos_service`. Este test corre el job real
(`evaluar_y_notificar`) sobre un box FRESCO y verifica los DOS canales del
aviso, sin monkeypatchear los helpers del flujo:

  * campana in-app (`notificaciones`) a cada admin activo, con el texto
    informativo del premio YA aplicado;
  * correo registrado en `notificaciones_enviadas` con `tipo='promo_referido'`,
    destinatario el admin y estado `simulado` (modo prueba, sin SMTP).

NO se corre en esta rama: lo ejecuta Jebbus en una ventana aparte.

    cd backend
    $env:ENVIRONMENT="test"; $env:EMAIL_MODO="noop"
    py -3.12 -m pytest tests/test_tramos_aviso_admin_integracion.py -q

Cada test usa un tenant FRESCO y limpia en orden de claves foráneas.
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

from app.services import email_service  # noqa: E402
from app.services import tramos_referidos_service as svc  # noqa: E402

PCT_INVITADO = 10
PCT_INVITADOR = 20


@pytest.fixture(scope="module")
def db():
    from app.core.config import is_test_db_url, settings
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad")
    sesion = SessionLocal()
    yield sesion
    sesion.close()


def _ins_tenant(db, sufijo):
    return db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :pub, true, now()) RETURNING id"""),
        {"n": f"Box {sufijo}", "s": f"box-{sufijo}".lower(),
         "pub": str(uuid.uuid4())}).scalar()


def _ins_usuario(db, tenant_id, rol, correo):
    return db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, es_prueba, created_at)
        VALUES (:t, NULL, :nom, :c, 'x', :rol, true, 'activo', false, now())
        RETURNING id"""),
        {"t": tenant_id, "nom": f"U {correo}", "c": correo, "rol": rol}).scalar()


def _ins_plan(db, tenant_id):
    return db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, 20, false, 20000, 30, true, true) RETURNING id"""),
        {"t": tenant_id, "n": f"Plan {uuid.uuid4().hex[:6]}"}).scalar()


def _ins_suscripcion(db, tenant_id, usuario_id, plan_id, inicio, fin):
    return db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion)
        VALUES (:t, :u, :p, 'activo', 20, 20, :ini, :fin) RETURNING id"""),
        {"t": tenant_id, "u": usuario_id, "p": plan_id,
         "ini": inicio, "fin": fin}).scalar()


def _ins_codigo(db, usuario_id):
    return db.execute(text("""
        INSERT INTO codigos_referido (usuario_id, codigo, activo)
        VALUES (:u, :c, true) RETURNING id"""),
        {"u": usuario_id, "c": "REF" + uuid.uuid4().hex[:8].upper()}).scalar()


def _ins_referido_convertido(db, invitador_id, invitado_id, codigo_id, fecha):
    db.execute(text("""
        INSERT INTO referidos_aplicados (codigo_referido_id, usuario_invitador_id,
                                         usuario_invitado_id, estado,
                                         fecha_conversion)
        VALUES (:c, :inv, :inu, 'convertido', :f)"""),
        {"c": codigo_id, "inv": invitador_id, "inu": invitado_id, "f": fecha})


def _ins_config(db, tenant_id):
    """Programa ACTIVO en el motor de tramos con los dos porcentajes."""
    db.execute(text("""
        INSERT INTO configuracion_referidos (tenant_id,
               porcentaje_descuento_invitado, porcentaje_descuento_invitador,
               activo, motor_premios)
        VALUES (:t, :pi, :pr, true, 'tramos')"""),
        {"t": tenant_id, "pi": PCT_INVITADO, "pr": PCT_INVITADOR})


def _ins_tramo(db, tenant_id, umbral):
    db.execute(text(
        "INSERT INTO tramos_referido (tenant_id, umbral_referidos, "
        "tipo_premio, valor_premio, activo) "
        "VALUES (:t, :u, 'mes_gratis', NULL, true)"),
        {"t": tenant_id, "u": umbral})


def _borrar_tenant(db, tenant_id):
    """Borra todo lo del box en orden de FK (incluye los avisos al admin)."""
    sub = "(SELECT id FROM usuarios WHERE tenant_id = :t)"
    pasos = [
        "DELETE FROM creditos_referido WHERE tenant_id = :t",
        "DELETE FROM premios_tramo_ciclo WHERE tenant_id = :t",
        f"DELETE FROM referidos_aplicados WHERE usuario_invitador_id IN {sub} "
        f"OR usuario_invitado_id IN {sub}",
        f"DELETE FROM codigos_referido WHERE usuario_id IN {sub}",
        "DELETE FROM tramos_referido WHERE tenant_id = :t",
        "DELETE FROM configuracion_referidos WHERE tenant_id = :t",
        "DELETE FROM suscripciones WHERE tenant_id = :t",
        "DELETE FROM planes WHERE tenant_id = :t",
        f"DELETE FROM notificaciones WHERE alumno_id IN {sub}",
        f"DELETE FROM notificaciones_enviadas WHERE tenant_id = :t "
        f"OR alumno_id IN {sub}",
        "DELETE FROM auditoria WHERE tenant_id = :t",
        "DELETE FROM usuarios WHERE tenant_id = :t",
    ]
    for sql in pasos:
        try:
            db.execute(text(sql), {"t": tenant_id})
        except Exception:
            db.rollback()
    try:
        db.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": tenant_id})
    except Exception:
        db.rollback()
    db.commit()


def _crear_escenario(db, *, referidos, tramo_umbral=3):
    """Invitador con ciclo CERRADO + plan vigente, N referidos y su escalera."""
    suf = uuid.uuid4().hex[:8]
    tenant = _ins_tenant(db, f"A{suf}")
    correo_admin = f"adm.{suf}@t.local"
    admin = _ins_usuario(db, tenant, "administrador", correo_admin)
    invitador = _ins_usuario(db, tenant, "alumno", f"iv.{suf}@t.local")
    plan = _ins_plan(db, tenant)
    ahora = datetime.now(timezone.utc)
    _ins_suscripcion(db, tenant, invitador, plan,
                     ahora - timedelta(days=20), ahora - timedelta(days=1))
    _ins_suscripcion(db, tenant, invitador, plan,
                     ahora, ahora + timedelta(days=15))
    codigo = _ins_codigo(db, invitador)
    for _ in range(referidos):
        invitado = _ins_usuario(db, tenant, "alumno",
                                f"in{uuid.uuid4().hex[:10]}.{suf}@t.local")
        _ins_referido_convertido(db, invitador, invitado, codigo,
                                 ahora - timedelta(days=5))
    _ins_tramo(db, tenant, tramo_umbral)
    _ins_config(db, tenant)
    db.commit()
    return {"tenant": tenant, "admin": admin, "invitador": invitador,
            "correo_admin": correo_admin}


def _avisos_de_campana(db, admin_id):
    db.rollback()
    return db.execute(text(
        "SELECT tipo, mensaje FROM notificaciones "
        "WHERE alumno_id = :a ORDER BY id"), {"a": admin_id}).all()


def _correos_registrados(db, tenant_id):
    db.rollback()
    return db.execute(text(
        "SELECT tipo, estado, destinatario_correo, destinatario_rol "
        "FROM notificaciones_enviadas WHERE tenant_id = :t ORDER BY id"),
        {"t": tenant_id}).all()


def test_el_aviso_al_admin_sale_por_campana_y_correo(db, monkeypatch):
    """El premio aplicado avisa a los DOS canales, desde los helpers movidos."""
    # Fuerza el modo simulado del correo: no abre SMTP y registra la fila
    # `simulado`, igual que EMAIL_MODO=noop en la ventana de integración.
    monkeypatch.setattr(email_service, "es_modo_simulado", lambda: True)
    datos = _crear_escenario(db, referidos=3)
    tenant, admin = datos["tenant"], datos["admin"]
    try:
        resultado = svc.evaluar_y_notificar(db, tenant_id=tenant)
        assert resultado["nuevos"] == 1, resultado
        premio = resultado["premios"][0]
        assert premio["aplicado"] is True, premio
        assert premio["umbral_referidos"] == 3

        # 1. Campana in-app: una fila por admin activo, informativa.
        avisos = _avisos_de_campana(db, admin)
        assert len(avisos) == 1, avisos
        assert avisos[0].tipo == "tramo_referido"
        assert "Se aplicó automáticamente." in avisos[0].mensaje
        assert "alcanzó el tramo de 3" in avisos[0].mensaje

        # 2. Correo: el helper movido lo registra como destinatario admin.
        correos = _correos_registrados(db, tenant)
        assert len(correos) == 1, correos
        assert correos[0].tipo == "promo_referido"
        assert correos[0].estado == "simulado"
        assert correos[0].destinatario_correo == datos["correo_admin"]
        assert correos[0].destinatario_rol == "administrador"
        assert resultado["correos"] == 1
    finally:
        _borrar_tenant(db, tenant)
