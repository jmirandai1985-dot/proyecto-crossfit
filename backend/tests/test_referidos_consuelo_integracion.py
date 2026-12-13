"""Premio de consuelo del invitador (motor de tramos) — INTEGRACIÓN contra TEST.

NO se corre en esta rama: lo ejecuta Jebbus en una ventana aparte.

Regla que fija:
  * con 1 o 2 referidos convertidos en el ciclo y sin tramo alcanzado, el job
    crea UN `descuento_extra` (el % de `porcentaje_descuento_invitador`), sin
    escalón (`tramo_id = NULL`, `umbral_referidos = 0`) y con snapshot congelado;
  * con 3 referidos alcanza el tramo: UN premio `mes_gratis` y ningún consuelo;
  * reejecutar el job no duplica (idempotencia del ciclo);
  * el consuelo se aplica SOLO al cerrar el ciclo (sin confirmación del admin) y el
    alumno lo consume UNA vez en su compra;
  * con `motor_premios = 'tramos'` el invitado conserva su descuento pero el
    invitador NO gana el crédito inmediato por referido.

Cada test usa un tenant FRESCO y limpia en orden de claves foráneas.

    cd backend
    $env:ENVIRONMENT="test"; $env:EMAIL_MODO="noop"
    py -3.12 -m pytest tests/test_referidos_consuelo_integracion.py -q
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
from app.services import referidos_service as referidos_svc  # noqa: E402
from app.services import tramos_referidos_service as svc  # noqa: E402

BASE = "/api/v1/referidos/tramos"
PRECIO_LISTA = 20000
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
        VALUES (:t, :n, 20, false, :p, 30, true, true) RETURNING id"""),
        {"t": tenant_id, "n": f"Plan {uuid.uuid4().hex[:6]}",
         "p": PRECIO_LISTA}).scalar()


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


def _ins_referido(db, invitador_id, invitado_id, codigo_id, *, convertido, fecha):
    db.execute(text("""
        INSERT INTO referidos_aplicados (codigo_referido_id, usuario_invitador_id,
                                         usuario_invitado_id, estado,
                                         fecha_conversion)
        VALUES (:c, :inv, :inu, :estado, :f)"""),
        {"c": codigo_id, "inv": invitador_id, "inu": invitado_id,
         "estado": "convertido" if convertido else "pendiente",
         "f": fecha if convertido else None})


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


def _token(usuario_id, tenant_id, rol, correo):
    return {"Authorization": "Bearer " + create_access_token({
        "usuario_id": usuario_id, "tenant_id": tenant_id,
        "rol": rol, "correo": correo})}


def _borrar_tenant(db, tenant_id):
    """Borra todo lo del box en orden de FK (mismo criterio que los otros tests)."""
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
        f"DELETE FROM notificaciones_enviadas WHERE alumno_id IN {sub}",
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
    """Invitador con ciclo CERRADO + plan vigente, N referidos y escalera."""
    suf = uuid.uuid4().hex[:8]
    tenant = _ins_tenant(db, f"C{suf}")
    correo_admin = f"ac.{suf}@t.local"
    admin = _ins_usuario(db, tenant, "administrador", correo_admin)
    invitador = _ins_usuario(db, tenant, "alumno", f"iv.{suf}@t.local")
    plan = _ins_plan(db, tenant)
    ahora = datetime.now(timezone.utc)
    _ins_suscripcion(db, tenant, invitador, plan,
                     ahora - timedelta(days=20), ahora - timedelta(days=1))
    vigente = _ins_suscripcion(db, tenant, invitador, plan,
                               ahora, ahora + timedelta(days=15))
    codigo = _ins_codigo(db, invitador)
    for _ in range(referidos):
        invitado = _ins_usuario(db, tenant, "alumno",
                                f"in{uuid.uuid4().hex[:10]}.{suf}@t.local")
        _ins_referido(db, invitador, invitado, codigo, convertido=True,
                      fecha=ahora - timedelta(days=5))
    _ins_tramo(db, tenant, tramo_umbral)
    _ins_config(db, tenant)
    db.commit()
    return {
        "tenant": tenant, "admin": admin, "invitador": invitador,
        "plan": plan, "vigente": vigente, "codigo": codigo,
        "headers": _token(admin, tenant, "administrador", correo_admin),
    }


@pytest.fixture
def box(db):
    tenants = []

    def crear(**kwargs):
        datos = _crear_escenario(db, **kwargs)
        tenants.append(datos["tenant"])
        return datos

    yield crear
    db.rollback()
    for tenant in tenants:
        _borrar_tenant(db, tenant)


def _premios_de(db, usuario_id):
    db.rollback()
    return db.execute(text(
        "SELECT id, tramo_id, tipo_premio::text AS tipo_premio, "
        "valor_premio, umbral_referidos, referidos_convertidos, "
        "estado::text AS estado, aplicado_en, confirmado_por_usuario_id "
        "FROM premios_tramo_ciclo WHERE usuario_id = :u ORDER BY id"),
        {"u": usuario_id}).all()


def _premio(db, premio_id):
    db.rollback()
    return db.execute(text(
        "SELECT id, tramo_id, tipo_premio::text AS tipo_premio, "
        "valor_premio, umbral_referidos, referidos_convertidos, "
        "estado::text AS estado, aplicado_en, confirmado_por_usuario_id "
        "FROM premios_tramo_ciclo WHERE id = :i"),
        {"i": premio_id}).first()


def _creditos(db, usuario_id):
    db.rollback()
    return db.execute(text(
        "SELECT id, porcentaje, estado::text AS estado, "
        "premio_tramo_ciclo_id, descuento_aplicado_clp, suscripcion_id "
        "FROM creditos_referido WHERE usuario_id = :u ORDER BY id"),
        {"u": usuario_id}).all()


# ── 1. Flujo completo del consuelo ──────────────────────────────────────────

def test_consuelo_dos_referidos_se_aplica_solo_y_se_consume_una_vez(
        db, cliente, box, monkeypatch):
    datos = box(referidos=2)          # 2 < umbral 3: le toca consuelo
    tenant = datos["tenant"]
    invitador = datos["invitador"]

    avisos, correos = [], []
    monkeypatch.setattr(svc, "notificar_admins_del_tenant",
                        lambda *args, **kwargs: avisos.append(args[3]) or 1)
    monkeypatch.setattr(svc, "_enviar_correos",
                        lambda premios: correos.extend(premios) or len(premios))

    resultado = svc.evaluar_y_notificar(db, tenant_id=tenant)
    assert resultado["nuevos"] == 1, resultado
    premio = resultado["premios"][0]
    assert premio["es_consuelo"] is True
    assert premio["tipo_premio"] == "descuento_extra"
    assert premio["valor_premio"] == float(PCT_INVITADOR)
    assert premio["aplicado"] is True, "el consuelo se aplica solo"
    premio_id = premio["premio_id"]

    # La campana y el correo salen por el MISMO canal, con el texto de consuelo
    # (informativo: el premio YA se aplicó, no pide confirmar nada).
    assert len(avisos) == 1 and "sin alcanzar el premio mayor" in avisos[0]
    assert "automáticamente" in avisos[0]
    assert len(correos) == 1 and correos[0]["es_consuelo"] is True

    fila = _premio(db, premio_id)
    assert fila is not None
    assert fila.tramo_id is None, "el consuelo no tiene escalón"
    assert int(fila.umbral_referidos) == 0
    assert int(fila.referidos_convertidos) == 2
    assert fila.tipo_premio == "descuento_extra"
    assert float(fila.valor_premio) == float(PCT_INVITADOR)
    # Sin cola de confirmación: nace confirmado, aplicado y sin admin.
    assert fila.estado == "confirmado"
    assert fila.aplicado_en is not None
    assert fila.confirmado_por_usuario_id is None

    creditos = _creditos(db, invitador)
    assert len(creditos) == 1, "el consuelo crea UN crédito al aplicarse solo"
    credito = creditos[0]
    assert credito.estado == "pendiente"
    assert float(credito.porcentaje) == float(PCT_INVITADOR)
    assert credito.premio_tramo_ciclo_id == premio_id

    # La ruta HTTP de confirmación ya no existe (404/405, no 200).
    ruta = cliente.post(f"{BASE}/premios/{premio_id}/confirmar",
                        headers=datos["headers"])
    assert ruta.status_code in (404, 405), (
        "la confirmación manual ya no está expuesta por HTTP")

    # La SIGUIENTE compra del invitador consume el crédito, una sola vez.
    compra = referidos_svc.confirmar_compra(
        db, tenant_id=tenant, usuario_id=invitador,
        precio_lista_clp=PRECIO_LISTA, suscripcion_id=datos["vigente"])
    db.commit()
    descuento_esperado = round(PRECIO_LISTA * PCT_INVITADOR / 100)
    assert compra is not None
    assert compra["origen"] == "credito_invitador"
    assert compra["descuento_clp"] == descuento_esperado

    credito = _creditos(db, invitador)[0]
    assert credito.estado == "usado"
    assert credito.descuento_aplicado_clp == descuento_esperado
    assert credito.suscripcion_id == datos["vigente"]

    # No se reusa: la compra siguiente vuelve a precio de lista.
    otra = referidos_svc.confirmar_compra(
        db, tenant_id=tenant, usuario_id=invitador,
        precio_lista_clp=PRECIO_LISTA)
    db.commit()
    assert otra is None, "el premio de consuelo se consume UNA sola vez"


# ── 2. El premio mayor no deja consuelo ─────────────────────────────────────

def test_premio_mayor_con_tres_referidos_no_deja_consuelo(db, box):
    datos = box(referidos=3)          # 3 = umbral del escalón
    premios = svc.evaluar_ciclos(db, tenant_id=datos["tenant"])
    db.commit()
    assert len(premios) == 1
    assert premios[0]["tipo_premio"] == "mes_gratis"
    assert premios[0]["es_consuelo"] is False

    fila = _premio(db, premios[0]["premio_id"])
    assert fila.tramo_id is not None
    assert int(fila.umbral_referidos) == 3
    assert fila.tipo_premio == "mes_gratis"
    # Se aplicó solo (no hay confirmación del admin).
    assert fila.estado == "confirmado"
    assert fila.aplicado_en is not None
    assert fila.confirmado_por_usuario_id is None
    assert len(_premios_de(db, datos["invitador"])) == 1, (
        "un ciclo entrega UN premio: tramo O consuelo, nunca los dos")
    assert _creditos(db, datos["invitador"]) == []


# ── 3. Idempotencia del job ─────────────────────────────────────────────────

def test_reejecutar_el_job_no_duplica_el_premio(db, box):
    datos = box(referidos=2)
    primero = svc.evaluar_ciclos(db, tenant_id=datos["tenant"])
    db.commit()
    assert len(primero) == 1
    segundo = svc.evaluar_ciclos(db, tenant_id=datos["tenant"])
    db.commit()
    assert segundo == [], "la segunda corrida no puede crear otro premio"
    assert len(_premios_de(db, datos["invitador"])) == 1
    assert len(_creditos(db, datos["invitador"])) == 1, (
        "la segunda corrida no puede duplicar el crédito del consuelo")


# ── 4. Gate: el invitado descuenta, el invitador no cobra al instante ───────

def test_con_motor_tramos_el_invitado_descuenta_pero_el_invitador_no_cobra(
        db, box):
    datos = box(referidos=0)
    suf = uuid.uuid4().hex[:6]
    invitado = _ins_usuario(db, datos["tenant"], "alumno", f"pu{suf}@t.local")
    _ins_referido(db, datos["invitador"], invitado, datos["codigo"],
                  convertido=False, fecha=None)
    db.commit()

    compra = referidos_svc.confirmar_compra(
        db, tenant_id=datos["tenant"], usuario_id=invitado,
        precio_lista_clp=PRECIO_LISTA)
    db.commit()
    assert compra is not None
    assert compra["origen"] == "referido_invitado"
    assert compra["descuento_clp"] == round(PRECIO_LISTA * PCT_INVITADO / 100)
    assert compra["credito_otorgado_id"] is None, (
        "con motor tramos no se paga al invitador por cada referido")

    db.rollback()
    fila = db.execute(text(
        "SELECT estado::text AS estado, descuento_aplicado_invitado "
        "FROM referidos_aplicados WHERE usuario_invitado_id = :u"),
        {"u": invitado}).first()
    assert fila.estado == "convertido"
    assert float(fila.descuento_aplicado_invitado) == \
        float(PRECIO_LISTA * PCT_INVITADO / 100)
    assert _creditos(db, datos["invitador"]) == []
