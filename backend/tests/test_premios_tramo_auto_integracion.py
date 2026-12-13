"""Premios por ciclo del invitador: APLICACIÓN AUTOMÁTICA — INTEGRACIÓN (TEST).

NO se corre en esta rama: lo ejecuta Jebbus en una ventana aparte.

Fija la regla final (el admin NO confirma ni rechaza nada):
  * al cerrar el ciclo, `evaluar_ciclos` crea el premio y lo APLICA en el acto
    (`confirmado_por_usuario_id = NULL`);
  * `mes_gratis`/`dias_gratis` extienden la suscripción VIGENTE (la del ciclo
    siguiente) con `fin_de_plan_chile`;
  * `descuento_extra` crea UN crédito pendiente consumible en la próxima compra
    (no depende del plan vigente ni vence por no renovar);
  * sin plan vigente el premio queda `confirmado` con `aplicado_en = NULL` y
    `aplicar_pendientes` lo aplica cuando el alumno contrata;
  * idempotencia: la segunda corrida no duplica créditos ni días;
  * máximo UN premio por ciclo (tramo O consuelo);
  * 0 referidos no escribe nada;
  * aislamiento entre tenants y cuentas `es_prueba` excluidas.

Cada test usa un tenant FRESCO y limpia en orden de claves foráneas. Se hace
`db.commit()` después de cada `evaluar_ciclos` (la función NO commitea y los
helpers de lectura hacen `rollback()`).

    cd backend
    $env:ENVIRONMENT="test"; $env:EMAIL_MODO="noop"
    pytest tests/test_premios_tramo_auto_integracion.py -q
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

from app.services import tramos_referidos_service as svc  # noqa: E402
from app.utils.santiago import fecha_chile  # noqa: E402

PCT_INVITADOR = 20
DIAS_MES = 30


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


def _ins_usuario(db, tenant_id, rol, correo, *, es_prueba=False):
    return db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, es_prueba, created_at)
        VALUES (:t, NULL, :nom, :c, 'x', :rol, true, 'activo', :p, now())
        RETURNING id"""),
        {"t": tenant_id, "nom": f"U {correo}", "c": correo, "rol": rol,
         "p": es_prueba}).scalar()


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
def _ins_config(db, tenant_id, *, activo=True):
    db.execute(text("""
        INSERT INTO configuracion_referidos (tenant_id,
               porcentaje_descuento_invitado, porcentaje_descuento_invitador,
               activo, motor_premios)
        VALUES (:t, 10, :pr, :a, 'tramos')"""),
        {"t": tenant_id, "pr": PCT_INVITADOR, "a": activo})


def _ins_tramo(db, tenant_id, umbral=3):
    db.execute(text(
        "INSERT INTO tramos_referido (tenant_id, umbral_referidos, "
        "tipo_premio, valor_premio, activo) "
        "VALUES (:t, :u, 'mes_gratis', NULL, true)"),
        {"t": tenant_id, "u": umbral})


def _borrar_tenant(db, tenant_id):
    sub = "(SELECT id FROM usuarios WHERE tenant_id = :t)"
    pasos = [
        "DELETE FROM creditos_referido WHERE tenant_id = :t",
        "DELETE FROM premios_tramo_ciclo WHERE tenant_id = :t",
        f"DELETE FROM referidos_aplicados WHERE usuario_invitador_id IN {sub} "
        f"OR usuario_invitado_id IN {sub}",
        f"DELETE FROM codigos_referido WHERE usuario_id IN {sub}",
        "DELETE FROM tramos_referido WHERE tenant_id = :t",
        "DELETE FROM configuracion_referidos WHERE tenant_id = :t",
        f"DELETE FROM notificaciones WHERE alumno_id IN {sub}",
        f"DELETE FROM notificaciones_enviadas WHERE alumno_id IN {sub}",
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


def _crear_box(db, *, referidos, con_plan_vigente=True, es_prueba=False,
               tramo_umbral=3, config_activa=True):
    """Invitador con ciclo CERRADO (+ plan vigente opcional), N referidos y escalera."""
    suf = uuid.uuid4().hex[:8]
    tenant = _ins_tenant(db, f"A{suf}")
    invitador = _ins_usuario(db, tenant, "alumno", f"iv{suf}@t.local",
                             es_prueba=es_prueba)
    plan = _ins_plan(db, tenant)
    ahora = datetime.now(timezone.utc)
    _ins_suscripcion(db, tenant, invitador, plan,
                     ahora - timedelta(days=20), ahora - timedelta(days=1))
    vigente = None
    if con_plan_vigente:
        vigente = _ins_suscripcion(db, tenant, invitador, plan,
                                   ahora, ahora + timedelta(days=15))
    codigo = _ins_codigo(db, invitador)
    for _ in range(referidos):
        invitado = _ins_usuario(db, tenant, "alumno",
                                f"in{uuid.uuid4().hex[:10]}{suf}@t.local")
        _ins_referido_convertido(db, invitador, invitado, codigo,
                                 ahora - timedelta(days=5))
    _ins_tramo(db, tenant, tramo_umbral)
    _ins_config(db, tenant, activo=config_activa)
    db.commit()
    return {"tenant": tenant, "invitador": invitador, "plan": plan,
            "vigente": vigente, "codigo": codigo}


@pytest.fixture
def box(db):
    tenants = []

    def crear(**kwargs):
        datos = _crear_box(db, **kwargs)
        tenants.append(datos["tenant"])
        return datos

    yield crear
    db.rollback()
    for tenant in tenants:
        _borrar_tenant(db, tenant)


def _premios_de(db, usuario_id):
    db.rollback()
    return db.execute(text(
        "SELECT id, tramo_id, tipo_premio::text AS tipo_premio, valor_premio, "
        "umbral_referidos, referidos_convertidos, estado::text AS estado, "
        "aplicado_en, confirmado_por_usuario_id "
        "FROM premios_tramo_ciclo WHERE usuario_id = :u ORDER BY id"),
        {"u": usuario_id}).all()


def _creditos(db, usuario_id):
    db.rollback()
    return db.execute(text(
        "SELECT id, porcentaje, estado::text AS estado, premio_tramo_ciclo_id "
        "FROM creditos_referido WHERE usuario_id = :u ORDER BY id"),
        {"u": usuario_id}).all()


def _expiracion(db, suscripcion_id):
    db.rollback()
    return db.execute(text(
        "SELECT fecha_expiracion FROM suscripciones WHERE id = :i"),
        {"i": suscripcion_id}).scalar()



def test_tramo_mes_gratis_extiende_el_plan_vigente(db, box):
    datos = box(referidos=3)
    antes = fecha_chile(_expiracion(db, datos["vigente"]))

    premios = svc.evaluar_ciclos(db, tenant_id=datos["tenant"])
    db.commit()

    assert len(premios) == 1
    premio = premios[0]
    assert premio["tipo_premio"] == "mes_gratis"
    assert premio["es_consuelo"] is False
    assert premio["aplicado"] is True
    assert premio["dias_extendidos"] == DIAS_MES

    despues = fecha_chile(_expiracion(db, datos["vigente"]))
    assert despues == antes + timedelta(days=DIAS_MES), (
        "mes_gratis extiende la suscripción VIGENTE al aplicarse solo")

    fila = _premios_de(db, datos["invitador"])[0]
    assert fila.estado == "confirmado"
    assert fila.aplicado_en is not None
    assert fila.confirmado_por_usuario_id is None, "aplicado por el sistema, no por un admin"


def test_consuelo_crea_un_credito_y_no_extiende_el_plan(db, box):
    datos = box(referidos=2)
    antes = _expiracion(db, datos["vigente"])

    premios = svc.evaluar_ciclos(db, tenant_id=datos["tenant"])
    db.commit()

    assert len(premios) == 1
    premio = premios[0]
    assert premio["es_consuelo"] is True
    assert premio["tipo_premio"] == "descuento_extra"
    assert premio["aplicado"] is True

    creditos = _creditos(db, datos["invitador"])
    assert len(creditos) == 1
    assert float(creditos[0].porcentaje) == PCT_INVITADOR
    assert creditos[0].estado == "pendiente"
    assert _expiracion(db, datos["vigente"]) == antes, (
        "el descuento por referidos NO toca la fecha del plan")


def test_sin_plan_vigente_queda_guardado_y_se_aplica_al_contratar(db, box):
    datos = box(referidos=3, con_plan_vigente=False)

    premios = svc.evaluar_ciclos(db, tenant_id=datos["tenant"])
    db.commit()

    assert len(premios) == 1
    assert premios[0]["aplicado"] is False
    assert premios[0]["pendiente_de_aplicar"] is True
    fila = _premios_de(db, datos["invitador"])[0]
    assert fila.estado == "confirmado", "no se pierde: queda guardado"
    assert fila.aplicado_en is None

    # El alumno contrata un plan: la siguiente corrida de aplicar_pendientes lo aplica.
    ahora = datetime.now(timezone.utc)
    nueva = _ins_suscripcion(db, datos["tenant"], datos["invitador"],
                             datos["plan"], ahora, ahora + timedelta(days=10))
    db.commit()
    antes = fecha_chile(_expiracion(db, nueva))

    resultado = svc.aplicar_pendientes(db, tenant_id=datos["tenant"])
    db.commit()

    assert resultado["total"] == 1
    fila = _premios_de(db, datos["invitador"])[0]
    assert fila.aplicado_en is not None
    assert (fecha_chile(_expiracion(db, nueva))
            == antes + timedelta(days=DIAS_MES))


def test_segunda_corrida_no_duplica_creditos_ni_dias(db, box):
    datos = box(referidos=3)
    svc.evaluar_ciclos(db, tenant_id=datos["tenant"])
    db.commit()
    primera = _expiracion(db, datos["vigente"])

    svc.evaluar_ciclos(db, tenant_id=datos["tenant"])
    db.commit()

    assert _expiracion(db, datos["vigente"]) == primera, (
        "la segunda corrida no puede volver a extender el plan")
    assert len(_premios_de(db, datos["invitador"])) == 1

    # Y con consuelo, tampoco duplica el crédito.
    otro = box(referidos=2)
    svc.evaluar_ciclos(db, tenant_id=otro["tenant"])
    db.commit()
    svc.evaluar_ciclos(db, tenant_id=otro["tenant"])
    db.commit()
    assert len(_creditos(db, otro["invitador"])) == 1


def test_maximo_un_premio_por_ciclo(db, box):
    datos = box(referidos=3)   # alcanza el tramo (y "tendría" consuelo)

    premios = svc.evaluar_ciclos(db, tenant_id=datos["tenant"])
    db.commit()

    assert len(premios) == 1
    assert premios[0]["es_consuelo"] is False
    assert len(_premios_de(db, datos["invitador"])) == 1
    assert _creditos(db, datos["invitador"]) == [], (
        "un ciclo entrega tramo O consuelo, nunca los dos")


def test_cero_referidos_no_escribe(db, box):
    datos = box(referidos=0)

    assert svc.evaluar_ciclos(db, tenant_id=datos["tenant"]) == []
    db.commit()

    assert _premios_de(db, datos["invitador"]) == []
    assert _creditos(db, datos["invitador"]) == []


def test_aislamiento_entre_tenants(db, box):
    uno = box(referidos=2)
    dos = box(referidos=2)

    premios_uno = svc.evaluar_ciclos(db, tenant_id=uno["tenant"])
    db.commit()
    assert len(premios_uno) == 1
    assert _premios_de(db, uno["invitador"]) != []
    assert _premios_de(db, dos["invitador"]) == [], (
        "evaluar un box no puede aplicar premios de otro")

    premios_dos = svc.evaluar_ciclos(db, tenant_id=dos["tenant"])
    db.commit()
    assert len(premios_dos) == 1
    assert len(_premios_de(db, dos["invitador"])) == 1


def test_cuenta_es_prueba_no_gana(db, box):
    demo = box(referidos=3, es_prueba=True)

    assert svc.evaluar_ciclos(db, tenant_id=demo["tenant"]) == []
    db.commit()

    assert _premios_de(db, demo["invitador"]) == []
    assert _creditos(db, demo["invitador"]) == []

