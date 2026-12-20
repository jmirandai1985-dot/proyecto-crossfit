"""Integración: alta pública con código de referido + origen de adquisición.

⚠️  ESTOS TESTS NECESITAN UNA BASE DE TEST (los corre el dueño, NO se corren acá).
Siguen el patrón de `test_suscripciones_editar_api.py`: `SessionLocal` contra la
rama TEST con guard `is_test_db_url` (falla cerrado si DATABASE_URL no es TEST) y
el `TestClient` del app real. REQUIEREN la migración `100_origen_adquisicion`
aplicada en la base de test (columnas `usuarios.origen_adquisicion/canal_entrada/campana`).

Cubren:
  * código VÁLIDO -> crea la fila `referidos_aplicados` `pendiente` (misma que
    `validar-codigo`) y origen='referido';
  * código INVÁLIDO / de otro box -> la cuenta se crea igual, SIN referido y con
    `mensaje_codigo` NEUTRO;
  * invitación + código juntos -> GANA la invitación (no se aplica el código);
  * el alumno nuevo recibe su PROPIO código (`codigos_referido`);
  * `_alumnos_nuevos_por_origen` cuenta por origen, aislado por tenant y excluye
    'migracion';
  * `completar_activacion` deja origen='migracion';
  * con un código que no se puede aplicar, el endpoint responde 429 (límite por IP).

    ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest \\
        tests/test_registro_origen_integracion.py -q
"""
import hashlib
import random
import string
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
from app.utils.santiago import hoy_santiago           # noqa: E402

RUTA_REGISTRO = "/api/v1/alumnos/registro/alumno-nuevo"
RUTA_COMPLETAR = "/api/v1/migracion-boxmagic/activacion/completar"
RUT_VALIDO = "12345678-9"


@pytest.fixture(scope="module")
def db():
    """Sesión contra la MISMA rama TEST que ve la API (falla cerrado)."""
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


@pytest.fixture(autouse=True)
def _sin_rate_limit():
    """El rate limit de slowapi es 5/hora por IP y el TestClient comparte IP: se
    apaga para que no interfiera con el resto de los casos (el 429 por IP con
    código se prueba aparte, con monkeypatch sobre el limitador del endpoint)."""
    from app.core.rate_limit import limiter
    previo = getattr(limiter, "enabled", True)
    limiter.enabled = False
    yield
    limiter.enabled = previo


def _insertar_tenant(db, sufijo):
    return db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :pub, true, now()) RETURNING id"""),
        {"n": f"Box {sufijo}", "s": f"box-{sufijo}".lower(),
         "pub": str(uuid.uuid4())}).scalar()


def _insertar_usuario(db, tenant_id, rol, correo, rut=None):
    return db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, created_at)
        VALUES (:t, :r, :nom, :c, 'x', :rol, true, 'activo', now())
        RETURNING id"""),
        {"t": tenant_id, "r": rut or uuid.uuid4().hex[:10], "nom": f"Usuario {correo}",
         "c": correo, "rol": rol}).scalar()


def _insertar_plan_prueba(db, tenant_id):
    return db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, 'Prueba', 1, false, 0, 7, true, true) RETURNING id
    """), {"t": tenant_id}).scalar()


def _insertar_suscripcion_prueba(db, tenant_id, usuario_id, plan_id, ahora):
    db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion)
        VALUES (:t, :u, :p, CAST('activo' AS estado_suscripcion), 1, 1,
                :ini, :fin)
    """), {"t": tenant_id, "u": usuario_id, "p": plan_id,
           "ini": ahora, "fin": ahora + timedelta(days=7)})


def _insertar_codigo(db, usuario_id, codigo):
    db.execute(text("""
        INSERT INTO codigos_referido (usuario_id, codigo, activo)
        VALUES (:u, :c, true)"""), {"u": usuario_id, "c": codigo})


def _insertar_invitacion(db, tenant_id, codigo_referido_id, enviado_por, token, correo):
    db.execute(text("""
        INSERT INTO invitaciones (tenant_id, origen, enviado_por_usuario_id,
                                  correo_prospecto, estado, codigo_referido_id, token_rastreo)
        VALUES (:t, 'alumno', :e, :c, 'enviada', :cid, :tok)"""),
        {"t": tenant_id, "e": enviado_por, "c": correo, "cid": codigo_referido_id,
         "tok": token})


def _payload_registro(tenant_id, correo, **extra):
    cuerpo = {
        "nombre": "Alumno Nuevo", "correo": correo, "sexo": "M", "peso": 70,
        "estatura": 175, "rut": RUT_VALIDO, "telefono": "912345678",
        "fecha_nacimiento": "1995-05-20", "acepta_tyc": True,
        "acepta_salud": True, "tenant_id": tenant_id,
    }
    cuerpo.update(extra)
    return cuerpo


def _fila_usuario(db, tenant_id, correo):
    return db.execute(text(
        "SELECT id, origen_adquisicion, canal_entrada, campana FROM usuarios "
        "WHERE tenant_id = :t AND correo = :c"),
        {"t": tenant_id, "c": correo}).first()


def _rut(seed: int) -> str:
    """RUT chileno válido (módulo 11) a partir de un entero, para datos únicos."""
    mult, suma = 2, 0
    for dig in reversed(str(seed)):
        suma += int(dig) * mult
        mult = 2 if mult == 7 else mult + 1
    dv = 11 - (suma % 11)
    dv = {11: "0", 10: "K"}.get(dv, str(dv))
    return f"{seed}-{dv}"


def _generar_codigo_unico(db, intentos: int = 30) -> str:
    """Código con el FORMATO REAL (1 letra inicial + 5 letras + 3 dígitos) y ÚNICO.

    Antes de usarlo se revisa que no exista ya en `codigos_referido` (reintenta si
    choca). Evita el UniqueViolation `uq_codigos_referido_codigo` cuando una corrida
    anterior dejó códigos en la base de test (por eso NO se usa un literal fijo).
    """
    for _ in range(intentos):
        codigo = ("".join(random.choices(string.ascii_uppercase, k=6))
                  + "".join(random.choices(string.digits, k=3)))
        existe = db.execute(text(
            "SELECT 1 FROM codigos_referido WHERE codigo = :c"),
            {"c": codigo}).first()
        if not existe:
            return codigo
    raise RuntimeError(
        "No se pudo generar un código de referido único para el escenario de test")


@pytest.fixture(scope="module")
def escenario(db):
    suf = f"{datetime.now():%H%M%S%f}"
    ids = {}
    try:
        ids["tenant"] = _insertar_tenant(db, f"A{suf}")
        ids["tenant_b"] = _insertar_tenant(db, f"B{suf}")
        ids["invitador"] = _insertar_usuario(
            db, ids["tenant"], "alumno", f"inv.{suf}@registro-test.com")
        # Código ÚNICO por corrida (formato real) que no choque con residuos previos.
        ids["codigo"] = _generar_codigo_unico(db)
        _insertar_codigo(db, ids["invitador"], ids["codigo"])
        db.commit()
    except Exception:
        db.rollback()
        raise
    # La sesión de base de datos también viaja en el dict: varios tests la leen
    # como `escenario["db"]` para verificar el resultado del alta.
    ids["db"] = db
    yield ids
    # ── Limpieza EXPLÍCITA, respetando el orden de las claves foráneas ──
    # 1) Referidos y códigos de los usuarios de los DOS boxes de prueba. Van ANTES
    #    de borrar usuarios/tenants (referidos_aplicados y codigos_referido apuntan
    #    a usuarios; el código repetido era justo lo que chocaba entre corridas).
    #    Cada paso se commitea solo y cualquier fallo se REPORTA (no en silencio).
    db.rollback()
    problemas = []

    def _limpiar(descripcion, sentencia, params):
        try:
            db.execute(text(sentencia), params)
            db.commit()
        except Exception as error:      # no silencioso: se acumula y se imprime abajo
            db.rollback()
            problemas.append(f"{descripcion}: {error}")

    usuarios_de = "IN (SELECT id FROM usuarios WHERE tenant_id IN (:a, :b))"
    _limpiar(
        "referidos_aplicados",
        "DELETE FROM referidos_aplicados "
        "WHERE usuario_invitador_id " + usuarios_de +
        " OR usuario_invitado_id " + usuarios_de,
        {"a": ids["tenant"], "b": ids["tenant_b"]})
    _limpiar(
        "codigos_referido",
        "DELETE FROM codigos_referido WHERE usuario_id " + usuarios_de,
        {"a": ids["tenant"], "b": ids["tenant_b"]})

    # 2) Resto de tablas por tenant_id (usuarios va acá, ya sin sus códigos).
    for tabla in ("auditoria", "invitaciones", "suscripciones",
                  "notificaciones_enviadas", "usuarios", "planes",
                  "candidatos_boxmagic", "tokens_migracion_boxmagic"):
        for clave in ("tenant", "tenant_b"):
            _limpiar(f"{tabla} (tenant {ids[clave]})",
                     f"DELETE FROM {tabla} WHERE tenant_id = :t",
                     {"t": ids[clave]})

    # 3) Los tenants al final.
    for clave in ("tenant", "tenant_b"):
        _limpiar(f"tenant {ids[clave]}",
                 "DELETE FROM tenants WHERE id = :t", {"t": ids[clave]})

    if problemas:
        print("\n[WARN] Limpieza INCOMPLETA del escenario de registro "
              "(revisar a mano la base de test):")
        for problema in problemas:
            print(f"  - {problema}")


def test_codigo_valido_aplica_referido_y_origen_referido(escenario, cliente):
    tid = escenario["tenant"]
    correo = f"valido.{uuid.uuid4().hex[:8]}@registro-test.com"
    r = cliente.post(RUTA_REGISTRO, json=_payload_registro(
        tid, correo, rut=_rut(20123456), codigo_referido=escenario["codigo"].lower(),
        origen="instagram", campana="Promo-Diciembre"))
    assert r.status_code == 201, r.text
    fila = _fila_usuario(escenario["db"], tid, correo)
    assert fila.origen_adquisicion == "referido"      # código gana a ?origen
    assert fila.canal_entrada == "instagram"          # llegó por Instagram
    assert fila.campana == "promo-diciembre"          # normalizada a minúsculas
    ref = escenario["db"].execute(text(
        "SELECT usuario_invitador_id, estado FROM referidos_aplicados "
        "WHERE usuario_invitado_id = :u"), {"u": fila.id}).first()
    assert ref is not None and ref.estado == "pendiente"
    assert ref.usuario_invitador_id == escenario["invitador"]


def test_codigo_invalido_crea_cuenta_sin_referido_y_mensaje_neutro(escenario, cliente):
    tid = escenario["tenant"]
    correo = f"invalido.{uuid.uuid4().hex[:8]}@registro-test.com"
    r = cliente.post(RUTA_REGISTRO, json=_payload_registro(
        tid, correo, rut=_rut(30987654), codigo_referido="NOEXISTE999"))
    assert r.status_code == 201, r.text
    assert r.json().get("mensaje_codigo")             # mensaje neutro presente
    fila = _fila_usuario(escenario["db"], tid, correo)
    assert fila.origen_adquisicion == "directo"       # sin código válido -> directo
    n = escenario["db"].execute(text(
        "SELECT count(*) FROM referidos_aplicados WHERE usuario_invitado_id = :u"),
        {"u": fila.id}).scalar()
    assert n == 0


def test_invitacion_gana_sobre_codigo(escenario, cliente):
    tid = escenario["tenant"]
    correo = f"invit.{uuid.uuid4().hex[:8]}@registro-test.com"
    token = f"tok-{uuid.uuid4().hex[:16]}"
    codigo_id = escenario["db"].execute(text(
        "SELECT id FROM codigos_referido WHERE usuario_id = :u"),
        {"u": escenario["invitador"]}).scalar()
    _insertar_invitacion(escenario["db"], tid, codigo_id,
                         escenario["invitador"], token, correo)
    escenario["db"].commit()

    r = cliente.post(RUTA_REGISTRO, json=_payload_registro(
        tid, correo, rut=_rut(45678901), token_invitacion=token,
        codigo_referido=escenario["codigo"]))
    assert r.status_code == 201, r.text
    fila = _fila_usuario(escenario["db"], tid, correo)
    assert fila.origen_adquisicion == "referido"      # invitación -> referido
    # La invitación gana: NO se crea un `referidos_aplicados` por el código.
    n = escenario["db"].execute(text(
        "SELECT count(*) FROM referidos_aplicados WHERE usuario_invitado_id = :u"),
        {"u": fila.id}).scalar()
    assert n == 0


def test_alumno_nuevo_recibe_su_propio_codigo(escenario, cliente):
    tid = escenario["tenant"]
    correo = f"propio.{uuid.uuid4().hex[:8]}@registro-test.com"
    r = cliente.post(RUTA_REGISTRO, json=_payload_registro(
        tid, correo, rut=_rut(51234567)))
    assert r.status_code == 201, r.text
    fila = _fila_usuario(escenario["db"], tid, correo)
    n = escenario["db"].execute(text(
        "SELECT count(*) FROM codigos_referido WHERE usuario_id = :u"),
        {"u": fila.id}).scalar()
    assert n == 1


def test_kpi_por_origen_aislado_y_excluye_migracion(escenario, db):
    from app.api.v1 import kpis
    tid = escenario["tenant"]
    tb = escenario["tenant_b"]
    # El `escenario` es COMPARTIDO por todo el archivo (varios tests ya crearon
    # alumnos con origen en este mismo box), así que NO se asume un box vacío: se
    # toma una LÍNEA BASE antes de insertar y se verifica por DIFERENCIA.
    desde = hoy_santiago()
    hasta = desde + timedelta(days=1)
    antes = kpis._alumnos_nuevos_por_origen(db, tid, desde, hasta)
    antes_b = kpis._alumnos_nuevos_por_origen(db, tb, desde, hasta)

    # Decisión 4: para contar como NUEVO deben pagar membresía/matrícula o
    # inscribirse en el plan Prueba. Acá se les crea la suscripción Prueba a los
    # 3 orígenes que deben sumar; `migracion` queda sin pago ni Prueba (migrado).
    plan_a = _insertar_plan_prueba(db, tid)
    plan_b = _insertar_plan_prueba(db, tb)
    ahora = datetime.now(timezone.utc)
    for origen, rid in (("referido", "a1"), ("instagram", "a2"),
                        ("directo", "a3"), ("migracion", "a4")):
        u = _insertar_usuario(db, tid, "alumno", f"{rid}.{uuid.uuid4().hex[:6]}@registro-test.com")
        db.execute(text("UPDATE usuarios SET origen_adquisicion = :o WHERE id = :i"),
                   {"o": origen, "i": u})
        if origen != "migracion":
            _insertar_suscripcion_prueba(db, tid, u, plan_a, ahora)
    ub = _insertar_usuario(db, tb, "alumno", f"b.{uuid.uuid4().hex[:6]}@registro-test.com")
    db.execute(text("UPDATE usuarios SET origen_adquisicion = 'instagram' WHERE id = :i"),
               {"i": ub})
    _insertar_suscripcion_prueba(db, tb, ub, plan_b, ahora)
    db.commit()

    despues = kpis._alumnos_nuevos_por_origen(db, tid, desde, hasta)
    despues_b = kpis._alumnos_nuevos_por_origen(db, tb, desde, hasta)

    # Diferencia en el box del test: +1 por cada origen insertado en `tid`.
    assert despues["referido"] - antes["referido"] == 1
    assert despues["instagram"] - antes["instagram"] == 1   # sólo a2; el de B NO entra
    assert despues["directo"] - antes["directo"] == 1
    assert despues["facebook"] - antes["facebook"] == 0
    # 'migracion' no es clave del resultado: nunca se cuenta como alumno nuevo.
    assert "migracion" not in despues
    # Aislamiento (por ambos lados): el alumno 'instagram' de tenant_b suma en SU
    # box (despues_b) y NO en el del test (lo garantiza el +1 de instagram arriba).
    assert despues_b["instagram"] - antes_b["instagram"] == 1



def test_completar_activacion_deja_origen_migracion(escenario, cliente):
    tid = escenario["tenant"]
    db = escenario["db"]
    token = f"act-{uuid.uuid4().hex[:16]}"
    correo = f"migrado.{uuid.uuid4().hex[:8]}@registro-test.com"
    cand_id = db.execute(text("""
        INSERT INTO candidatos_boxmagic (tenant_id, nombre, correo,
                                         estado_boxmagic, grupo)
        VALUES (:t, 'Migrado Test', :c, 'Activo', 'activacion') RETURNING id"""),
        {"t": tid, "c": correo}).scalar()
    db.execute(text("""
        INSERT INTO tokens_migracion_boxmagic (candidato_id, token_hash, expires_at)
        VALUES (:cid, :h, :exp)"""),
        {"cid": cand_id, "h": hashlib.sha256(token.encode()).hexdigest(),
         "exp": datetime.now(timezone.utc) + timedelta(days=7)})
    db.commit()

    r = cliente.post(RUTA_COMPLETAR, json={
        "token": token, "password": "secreto123", "password_confirm": "secreto123",
        "rut": _rut(60000111), "fecha_nacimiento": "1995-05-20",
        "estatura": 175, "peso": 70, "acepta_tyc": True, "acepta_salud": True,
    })
    assert r.status_code == 200, r.text
    fila = _fila_usuario(db, tid, correo)
    assert fila is not None
    assert fila.origen_adquisicion == "migracion"


def test_429_limite_ip_con_codigo(escenario, cliente, monkeypatch):
    from app.services import origen_adquisicion as origen_adq

    class _Bloquea:
        def permitir(self, ip, ahora=None):
            return False

    monkeypatch.setattr(origen_adq, "LIMITADOR_REGISTRO_CON_CODIGO", _Bloquea())
    correo = f"rl.{uuid.uuid4().hex[:8]}@registro-test.com"
    r = cliente.post(RUTA_REGISTRO, json=_payload_registro(
        escenario["tenant"], correo, rut=_rut(70000111), codigo_referido=escenario["codigo"]))
    assert r.status_code == 429, r.text

