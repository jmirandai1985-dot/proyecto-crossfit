"""Tramos de referidos (Parte C) — INTEGRACIÓN contra la rama TEST. NO se corre acá.

Cubre (Task del editor de tramos):
  (a) crear un tramo de CADA tipo por el endpoint y comprobarlo en el listado;
  (b) editar y borrar;
  (c) un rol NO admin recibe 403 en los endpoints de escritura;
  (d) aislamiento entre tenants (no ve ni borra tramos de otro box);
  (e) el texto publicado coincide con el tramo real;
  (f) al cerrar un ciclo con los referidos necesarios, cada tipo de premio se
      APLICA solo (sin confirmación del admin): extiende el plan o crea el
      crédito; `confirmado_por_usuario_id` queda NULL.

Cada test usa un tenant FRESCO (fixture `box`) y limpia en orden de claves foráneas.

    ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest \\
        tests/test_tramos_referidos_integracion.py -q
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

from app.core.security import create_access_token  # noqa: E402
from app.services import tramos_referidos_service as svc  # noqa: E402

BASE = "/api/v1/referidos/tramos"


@pytest.fixture(scope="module")
def db():
    from app.core.config import is_test_db_url, settings
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad")
    sesion = SessionLocal()
    yield sesion
    sesion.close()


@pytest.fixture(scope="module")
def cliente():
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


def _ins_tenant(db, sufijo):
    return db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :pub, true, now()) RETURNING id"""),
        {"n": f"Box {sufijo}", "s": f"box-{sufijo}".lower(),
         "pub": str(uuid.uuid4())}).scalar()


def _ins_usuario(db, tenant_id, rol, correo, es_prueba=False, estado="activo"):
    return db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, es_prueba, created_at)
        VALUES (:t, NULL, :nom, :c, 'x', :rol, true, :estado, :p, now())
        RETURNING id"""),
        {"t": tenant_id, "nom": f"U {correo}", "c": correo, "rol": rol,
         "estado": estado, "p": es_prueba}).scalar()


def _ins_plan(db, tenant_id, precio=20000):
    return db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, 20, false, :p, 30, true, true) RETURNING id"""),
        {"t": tenant_id, "n": f"Plan {uuid.uuid4().hex[:6]}", "p": precio}).scalar()


def _ins_suscripcion(db, tenant_id, usuario_id, plan_id, inicio, fin,
                     estado="activo"):
    return db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion)
        VALUES (:t, :u, :p, :e, 20, 20, :ini, :fin) RETURNING id"""),
        {"t": tenant_id, "u": usuario_id, "p": plan_id, "e": estado,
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


def _ins_motor_tramos(db, tenant_id):
    db.execute(text("""
        INSERT INTO configuracion_referidos (tenant_id, motor_premios)
        VALUES (:t, 'tramos')"""), {"t": tenant_id})


def _token(usuario_id, tenant_id, rol, correo):
    return {"Authorization": "Bearer " + create_access_token({
        "usuario_id": usuario_id, "tenant_id": tenant_id,
        "rol": rol, "correo": correo})}


def _borrar_tenant(db, tenant_id):
    """Borra todo lo del box en orden de FK. `referidos_aplicados` y
    `codigos_referido` NO tienen `tenant_id` → se borran por `usuario`."""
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
        "DELETE FROM usuarios WHERE tenant_id = :t",
        "DELETE FROM auditoria WHERE tenant_id = :t",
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


@pytest.fixture
def box(db):
    suf = f"{datetime.now():%H%M%S%f}{uuid.uuid4().hex[:4]}"
    tenant = _ins_tenant(db, suf)
    admin = _ins_usuario(db, tenant, "administrador", f"adm.{suf}@t.local")
    coach = _ins_usuario(db, tenant, "coach", f"coach.{suf}@t.local")
    db.commit()
    yield {
        "tenant": tenant,
        "admin": _token(admin, tenant, "administrador", f"adm.{suf}@t.local"),
        "coach": _token(coach, tenant, "coach", f"coach.{suf}@t.local"),
    }
    db.rollback()
    _borrar_tenant(db, tenant)


TIPOS = [
    ("mes_gratis", None, "1 mes gratis (30 días)"),
    ("dias_gratis", 15, "15 días gratis"),
    ("descuento_extra", 20, "20 % de descuento extra"),
]


def test_crear_listar_editar_borrar_cada_tipo(cliente, box):
    creados = {}
    for umbral, (tipo, valor, texto) in enumerate(TIPOS, start=1):
        payload = {"umbral_referidos": umbral, "tipo_premio": tipo, "activo": True}
        if valor is not None:
            payload["valor_premio"] = valor
        r = cliente.post(BASE, headers=box["admin"], json=payload)
        assert r.status_code == 201, r.text
        data = r.json()
        assert data["premio_texto"] == texto
        assert data["umbral_referidos"] == umbral
        creados[tipo] = data["id"]

    r = cliente.get(BASE, headers=box["admin"])
    assert r.status_code == 200, r.text
    ids = {t["id"] for t in r.json()["tramos"]}
    assert set(creados.values()) <= ids

    # editar
    first = creados["mes_gratis"]
    r = cliente.put(f"{BASE}/{first}", headers=box["admin"],
                    json={"umbral_referidos": 5, "tipo_premio": "mes_gratis",
                          "activo": True})
    assert r.status_code == 200, r.text
    assert r.json()["umbral_referidos"] == 5

    # borrar
    r = cliente.delete(f"{BASE}/{first}", headers=box["admin"])
    assert r.status_code in (200, 204), r.text
    r = cliente.get(BASE, headers=box["admin"])
    assert first not in {t["id"] for t in r.json()["tramos"]}


def test_no_admin_recibe_403(cliente, box):
    payload = {"umbral_referidos": 1, "tipo_premio": "mes_gratis", "activo": True}
    assert cliente.post(BASE, headers=box["coach"], json=payload).status_code == 403
    assert cliente.put(f"{BASE}/999999", headers=box["coach"],
                       json={"umbral_referidos": 2, "tipo_premio": "mes_gratis",
                             "activo": True}).status_code == 403
    assert cliente.delete(f"{BASE}/999999", headers=box["coach"]).status_code == 403
    assert cliente.put(f"{BASE}/motor", headers=box["coach"],
                       json={"motor_premios": "tramos"}).status_code == 403
    assert cliente.post(f"{BASE}/publicar", headers=box["coach"], json={
        "titulo": "x", "texto": "y", "vigente_desde": "2026-01-01",
        "vigente_hasta": "2026-02-01", "fijado_arriba": False}).status_code == 403


def test_aislamiento_entre_tenants(db, cliente, box):
    suf = uuid.uuid4().hex[:8]
    otro = _ins_tenant(db, f"X{suf}")
    otro_admin = _ins_usuario(db, otro, "administrador", f"ox.{suf}@t.local")
    db.commit()
    try:
        h_otro = _token(otro_admin, otro, "administrador", f"ox.{suf}@t.local")
        r = cliente.post(BASE, headers=box["admin"], json={
            "umbral_referidos": 1, "tipo_premio": "mes_gratis", "activo": True})
        tramo_a = r.json()["id"]
        r = cliente.get(BASE, headers=h_otro)
        assert r.status_code == 200, r.text
        assert tramo_a not in {t["id"] for t in r.json()["tramos"]}
        assert cliente.delete(f"{BASE}/{tramo_a}", headers=h_otro).status_code == 404
    finally:
        db.rollback()
        _borrar_tenant(db, otro)


def test_publicar_texto_coincide_con_el_tramo(cliente, box):
    r = cliente.post(BASE, headers=box["admin"], json={
        "umbral_referidos": 3, "tipo_premio": "mes_gratis", "activo": True})
    assert r.status_code == 201, r.text
    hoy = datetime.now(timezone.utc).date()
    r = cliente.post(f"{BASE}/publicar", headers=box["admin"], json={
        "titulo": "Invita y gana", "texto": "Trae amigos",
        "vigente_desde": hoy.isoformat(),
        "vigente_hasta": (hoy + timedelta(days=30)).isoformat(),
        "fijado_arriba": False})
    assert r.status_code in (200, 201), r.text
    r = cliente.get(BASE, headers=box["admin"])
    data = r.json()
    assert data["publicada"] is True
    assert "3 referidos = 1 mes gratis (30 días)" in (data["publicada_texto"] or "")


@pytest.fixture
def escenario_f(db):
    """Crea un box por tipo: invitador con ciclo CERRADO (para detectar) + un plan
    VIGENTE (para aplicar la extensión), 3 referidos convertidos, el tramo del
    tipo y el motor en 'tramos'."""
    tenants = []

    def crear(tipo, valor):
        suf = uuid.uuid4().hex[:8]
        tenant = _ins_tenant(db, f"F{suf}")
        tenants.append(tenant)
        admin = _ins_usuario(db, tenant, "administrador", f"af.{suf}@t.local")
        invitador = _ins_usuario(db, tenant, "alumno", f"inv.{suf}@t.local")
        plan = _ins_plan(db, tenant)
        ahora = datetime.now(timezone.utc)
        _ins_suscripcion(db, tenant, invitador, plan,
                         ahora - timedelta(days=20), ahora - timedelta(days=1))
        _ins_suscripcion(db, tenant, invitador, plan,
                         ahora, ahora + timedelta(days=15))
        codigo = _ins_codigo(db, invitador)
        for _ in range(3):
            invitado = _ins_usuario(db, tenant, "alumno",
                                    f"inu{uuid.uuid4().hex[:8]}.{suf}@t.local")
            _ins_referido_convertido(db, invitador, invitado, codigo,
                                     ahora - timedelta(days=5))
        db.execute(text(
            "INSERT INTO tramos_referido (tenant_id, umbral_referidos, "
            "tipo_premio, valor_premio, activo) "
            "VALUES (:t, 3, :tipo, :val, true)"),
            {"t": tenant, "tipo": tipo, "val": valor})
        _ins_motor_tramos(db, tenant)
        db.commit()
        return tenant, admin

    yield crear
    db.rollback()
    for tenant in tenants:
        _borrar_tenant(db, tenant)


def test_cada_tipo_detecta_y_aplica(db, escenario_f):
    """El premio se APLICA solo al detectarse (no hay cola de confirmación)."""
    for tipo, valor, dias in [("mes_gratis", None, 30), ("dias_gratis", 10, 10),
                              ("descuento_extra", 25, None)]:
        tenant, _admin = escenario_f(tipo, valor)
        premios = svc.evaluar_ciclos(db, tenant_id=tenant)
        db.commit()
        assert premios, f"no se detectó premio para {tipo}"
        premio = premios[0]
        assert premio["tipo_premio"] == tipo
        premio_id = premio["premio_id"]
        assert premio["aplicado"] is True, (
            "el premio se aplica solo al cerrar el ciclo (sin confirmación)")

        fila = db.execute(text(
            "SELECT referidos_convertidos, umbral_referidos, estado::text AS estado, "
            "aplicado_en, confirmado_por_usuario_id "
            "FROM premios_tramo_ciclo WHERE id = :i"), {"i": premio_id}).first()
        assert fila is not None
        assert int(fila.referidos_convertidos) == 3
        assert int(fila.umbral_referidos) == 3
        # Nace CONFIRMADO y aplicado, con `confirmado_por_usuario_id` NULL
        # (= automático): el admin no confirma nada.
        assert fila.estado == "confirmado"
        assert fila.aplicado_en is not None
        assert fila.confirmado_por_usuario_id is None

        if tipo == "descuento_extra":
            credito = db.execute(text(
                "SELECT porcentaje FROM creditos_referido "
                "WHERE premio_tramo_ciclo_id = :p"), {"p": premio_id}).first()
            assert credito is not None and float(credito.porcentaje) == 25
        else:
            assert premio["dias_extendidos"] == dias


