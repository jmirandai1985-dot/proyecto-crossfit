"""Nuevos vs migrados de BoxMagic (INTEGRACIÓN, solo TEST).

NUEVO = creado en el mes, no migrado, con pago real de membresía/matrícula o
plan Prueba. MIGRADO = creado en el mes con origen_adquisicion='migracion',
aunque pague. El padrón `alta=mes_sin_migracion` devuelve la misma lista.
"""
import sys
import uuid
from datetime import datetime, time, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import usuarios as usuarios_api  # noqa: E402
from app.models.usuario import Usuario  # noqa: E402
from app.services import alumnos_nuevos as alumnos_svc  # noqa: E402
from app.utils.santiago import SANTIAGO, hoy_santiago  # noqa: E402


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
        VALUES (:n, :s, :pub, true, now()) RETURNING id
    """), {"n": f"Box Nuevos {sufijo}", "s": f"nuevos-{sufijo}".lower(),
           "pub": str(uuid.uuid4())}).scalar()


def _ins_usuario(db, tenant_id, nombre, correo, origen):
    return db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, es_prueba, origen_adquisicion,
                              created_at)
        VALUES (:t, NULL, :nom, :c, 'x', 'alumno', true, 'activo', false, :o,
                now()) RETURNING id
    """), {"t": tenant_id, "nom": nombre, "c": correo, "o": origen}).scalar()


def _ins_plan(db, tenant_id, nombre, precio, duracion=30):
    return db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, 20, false, :p, :d, true, true) RETURNING id
    """), {"t": tenant_id, "n": nombre, "p": precio, "d": duracion}).scalar()


def _ins_suscripcion(db, tenant_id, usuario_id, plan_id, inicio, fin,
                     precio_pagado=None):
    return db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion,
                                   precio_pagado_clp)
        VALUES (:t, :u, :p, 'activo', 20, 20, :ini, :fin, :pagado) RETURNING id
    """), {"t": tenant_id, "u": usuario_id, "p": plan_id,
           "ini": inicio, "fin": fin, "pagado": precio_pagado}).scalar()


def _ins_tx(db, tenant_id, suscripcion_id, monto, fecha):
    db.execute(text("""
        INSERT INTO transacciones_financieras (tenant_id, tipo, categoria,
                                               monto, descripcion,
                                               referencia_tipo, referencia_id, fecha)
        VALUES (:t, 'ingreso', 'membresia', :m, 'Suscripcion',
                'suscripcion', :s, :f)
    """), {"t": tenant_id, "m": monto, "s": suscripcion_id, "f": fecha})


def _borrar_tenant(db, tenant_id):
    pasos = (
        "DELETE FROM transacciones_financieras WHERE tenant_id = :t",
        "DELETE FROM solicitudes_planes WHERE tenant_id = :t",
        "DELETE FROM suscripciones WHERE tenant_id = :t",
        "DELETE FROM planes WHERE tenant_id = :t",
        "DELETE FROM usuarios WHERE tenant_id = :t",
        "DELETE FROM tenants WHERE id = :t",
    )
    for sql in pasos:
        try:
            db.execute(text(sql), {"t": tenant_id})
        except Exception:
            db.rollback()
    db.commit()


def _escenario(db):
    suf = uuid.uuid4().hex[:8]
    tenant = _ins_tenant(db, suf)
    plan_pago = _ins_plan(db, tenant, "Plan Mensual", 30000)
    plan_prueba = _ins_plan(db, tenant, "Prueba", 0, duracion=7)
    hoy = hoy_santiago()
    inicio = datetime.combine(hoy, time(0, 0), tzinfo=SANTIAGO)
    fin = datetime.combine(hoy + timedelta(days=30), time(23, 59, 59),
                           tzinfo=SANTIAGO)

    # Caso 1: no migrado, pagó membresía real -> NUEVO.
    u_pago = _ins_usuario(db, tenant, "Nuevo Pagado",
                          f"pagado.{suf}@t.local", "directo")
    s_pago = _ins_suscripcion(db, tenant, u_pago, plan_pago, inicio, fin, 30000)
    _ins_tx(db, tenant, s_pago, 30000, hoy)

    # Caso 2: no migrado, entró al plan Prueba -> NUEVO.
    u_prueba = _ins_usuario(db, tenant, "Nuevo Prueba",
                            f"prueba.{suf}@t.local", "instagram")
    _ins_suscripcion(db, tenant, u_prueba, plan_prueba, inicio, fin, None)

    # Caso 3: migrado de BoxMagic que pagó -> MIGRADO, nunca nuevo.
    u_migrado = _ins_usuario(db, tenant, "Migrado Pagado",
                             f"migrado.{suf}@t.local", "migracion")
    s_migrado = _ins_suscripcion(db, tenant, u_migrado, plan_pago,
                                 inicio, fin, 30000)
    _ins_tx(db, tenant, s_migrado, 30000, hoy)

    # Extra: no migrado sin pago ni Prueba -> no es nuevo ni migrado.
    _ins_usuario(db, tenant, "Directo Sin Pago",
                 f"sinpago.{suf}@t.local", "directo")
    db.commit()
    return {"tenant": tenant, "hoy": hoy}


def test_nuevos_tres_casos_y_padron_coincide(db):
    datos = _escenario(db)
    tenant, hoy = datos["tenant"], datos["hoy"]
    inicio = hoy.replace(day=1)
    siguiente = (inicio.replace(year=inicio.year + 1, month=1)
                 if inicio.month == 12 else inicio.replace(month=inicio.month + 1))
    try:
        resumen = alumnos_svc.resumen_alumnos_nuevos(
            db, tenant, inicio, siguiente)
        # `pagaron` / `en_prueba`: "Nuevo Pagado" pagó y "Nuevo Prueba" quedó en
        # el plan Prueba; suman los 2 nuevos.
        assert resumen == {"nuevos": 2, "migrados": 1, "total": 4,
                           "total_creados": 4, "pagaron": 1, "en_prueba": 1}
        assert alumnos_svc.contar_alumnos_nuevos(
            db, tenant, inicio, siguiente) == 2
        assert alumnos_svc.contar_alumnos_migrados(
            db, tenant, inicio, siguiente) == 1

        lista = alumnos_svc.listar_alumnos_nuevos(
            db, tenant, inicio, siguiente)
        nombres = {a["nombre"] for a in lista}
        assert nombres == {"Nuevo Pagado", "Nuevo Prueba"}
        assert "Migrado Pagado" not in nombres

        # El padrón al que lleva la tarjeta usa la MISMA definición.
        q = db.query(Usuario).filter(Usuario.tenant_id == tenant)
        q = usuarios_api._aplicar_alta_mes(q, "mes_sin_migracion", hoy)
        nombres_padron = {u.nombre for u in q.all()}
        assert nombres_padron == nombres
        assert len(nombres_padron) == resumen["nuevos"]
    finally:
        _borrar_tenant(db, tenant)
