"""Mensualidad del sistema por HTTP — INTEGRACIÓN REAL (la corre Jebbus).

Llama por HTTP a la API local en TEST y usa la base de la rama de prueba. NO se
ejecuta en la validación local ni en Fase 2.

Requisitos para correrla:
  * API local en TEST (`ENVIRONMENT=test`, `EMAIL_MODO=noop`): el fixture
    `api_test_disponible` lo verifica con `/debug/db-url` y salta si no.
  * `SISTEMA_DUENO_USUARIO_IDS` con al menos un id de usuario ACTIVO, definido
    en el MISMO entorno con el que corre la API (p. ej. `backend/.env.test`).
    Si no hay ninguno, los tests del dueño se SALTAN con el motivo.

    cd backend
    $env:BOX_TEST_BASE='http://localhost:8000/api/v1'
    py -3.12 -m pytest tests/test_cobro_sistema_integracion.py -q -rs

Contrato:
  a) admin del box que NO es dueño → 403 en /config y /pagos, 200 en /estado;
  b) dueño → 200 en /config y /pagos (y 422 si el cuerpo no valida);
  c) otro box no ve ni modifica la config ni los pagos del box del dueño;
  d) /estado NO expone datos bancarios cuando `mostrar` es False;
  e) POST /pagos es idempotente y DELETE /pagos/{periodo} lo anula;
  f) ciclo completo: vence_hoy → vencida → pagado → mostrar False.

DATOS: los boxes de prueba se crean y se borran al final. Los tests del dueño
usan SU tenant (el del usuario de `SISTEMA_DUENO_USUARIO_IDS`) con snapshot y
restauración de `cobro_sistema_config` + `cobro_sistema_pagos`: la fila que
hubiera queda igual que antes de correr el test.
"""
import sys
import uuid
from pathlib import Path

import pytest
import requests
from sqlalchemy import text

_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.core.config import is_test_db_url, settings  # noqa: E402
from app.core.dependencies import ids_dueno_sistema  # noqa: E402
from app.core.security import create_access_token  # noqa: E402
from app.db.database import SessionLocal, engine  # noqa: E402
from app.utils.santiago import hoy_santiago  # noqa: E402
from tests.asistencia_urls import base_test, tiene_doble_api_v1, url_test  # noqa: E402
from tests.limpieza_test import borrar_tenant  # noqa: E402

pytestmark = pytest.mark.skipif(
    not is_test_db_url(settings.DATABASE_URL),
    reason="Integracion: necesita la base de TEST (ENVIRONMENT=test)",
)

# Columnas que se copian al restaurar el snapshot del box del dueño.
_CAMPOS_CONFIG = ("tenant_id", "activo", "dia_cobro", "monto_clp",
                  "desde_periodo", "banco", "tipo_cuenta", "numero_cuenta",
                  "titular", "rut", "correo", "created_at", "updated_at")
_CAMPOS_PAGO = ("tenant_id", "periodo", "monto_clp", "pagado_en",
                "registrado_por")


def _one(sql, **params):
    """Primera fila de una LECTURA (sin commit).

    `engine.connect()` NO confirma: al cerrar la conexión la transacción se
    descarta. Por eso esto es SÓLO para SELECT; lo que escribe va por `_exec`
    o `_ejecutar_uno`.
    """
    with engine.connect() as conexion:
        return conexion.execute(text(sql), params).first()


def _exec(sql, **params):
    """Ejecuta una ESCRITURA y la CONFirma (`engine.begin()` hace commit al salir)."""
    with engine.begin() as conexion:
        conexion.execute(text(sql), params)


def _ejecutar_uno(sql, **params):
    """Como `_exec` pero devuelve la primera fila (para `INSERT ... RETURNING`).

    El `engine.begin()` es lo que confirma el INSERT al salir del bloque: con
    `engine.connect()` el tenant se "creaba" (RETURNING daba un id) pero la
    fila se descartaba y el INSERT del usuario fallaba con
    `ForeignKeyViolation` en `usuarios.tenant_id`.
    """
    with engine.begin() as conexion:
        return conexion.execute(text(sql), params).first()


def _sufijo():
    return uuid.uuid4().hex[:10]


def _headers(usuario_id, tenant_id, rol, correo="pago.sistema@test.local"):
    token = create_access_token({
        "usuario_id": usuario_id, "tenant_id": tenant_id,
        "rol": rol, "correo": correo,
    })
    return {"Authorization": f"Bearer {token}"}


def _crear_tenant():
    suf = _sufijo()
    fila = _ejecutar_uno(
        "INSERT INTO tenants (nombre, subdomain, public_id, activo) "
        "VALUES (:n, :s, :p, true) RETURNING id",
        n=f"TEST Cobro Sistema {suf}", s=f"test-cobro-sis-{suf}"[:63],
        p=str(uuid.uuid4()))
    return fila.id


def _crear_usuario(tenant_id, rol):
    suf = _sufijo()
    fila = _ejecutar_uno(
        "INSERT INTO usuarios (tenant_id, nombre, correo, password_hash, rol, "
        "activo, estado, es_prueba) "
        "VALUES (:t, :n, :c, 'x', :r, true, 'activo', false) RETURNING id",
        t=tenant_id, n=f"Test {rol} {suf}",
        c=f"cobro.{rol}.{suf}@test.local", r=rol)
    return fila.id


def _limpiar_box(tenant_id):
    """Borra el box de prueba en orden, con cada paso CONFIRMADO (`_exec`).

    Orden: pagos → config → (lo que bloquea el CASCADE) → tenant → usuarios.
    `borrar_tenant` limpia notificaciones/notificaciones_enviadas/
    solicitudes_planes/configuracion_negocio/pagos_eventos y después borra el
    tenant; `usuarios.tenant_id` es ON DELETE CASCADE, así que los usuarios se
    van con el tenant. El DELETE final de usuarios es sólo una red de
    seguridad (si el CASCADE ya los borró, no hace nada).
    """
    _exec("DELETE FROM cobro_sistema_pagos WHERE tenant_id = :t", t=tenant_id)
    _exec("DELETE FROM cobro_sistema_config WHERE tenant_id = :t", t=tenant_id)
    sesion = SessionLocal()
    try:
        borrar_tenant(sesion, tenant_id)
    finally:
        sesion.close()
    _exec("DELETE FROM usuarios WHERE tenant_id = :t", t=tenant_id)


# ── Snapshots del box del dueño (para no dejar residuos en TEST) ─────────────
def _snapshot(tenant_id):
    sesion = SessionLocal()
    try:
        config = sesion.execute(
            text("SELECT * FROM cobro_sistema_config WHERE tenant_id = :t"),
            {"t": tenant_id}).mappings().first()
        pagos = sesion.execute(
            text("SELECT * FROM cobro_sistema_pagos WHERE tenant_id = :t"),
            {"t": tenant_id}).mappings().all()
        return {
            "config": dict(config) if config else None,
            "pagos": [dict(fila) for fila in pagos],
        }
    finally:
        sesion.close()


def _reinsertar(tabla, fila, campos):
    columnas = ", ".join(campos)
    valores = ", ".join(f":{campo}" for campo in campos)
    _exec(f"INSERT INTO {tabla} ({columnas}) VALUES ({valores})",
          **{campo: fila.get(campo) for campo in campos})


def _restaurar(tenant_id, snapshot):
    _exec("DELETE FROM cobro_sistema_pagos WHERE tenant_id = :t", t=tenant_id)
    _exec("DELETE FROM cobro_sistema_config WHERE tenant_id = :t", t=tenant_id)
    if snapshot["config"]:
        _reinsertar("cobro_sistema_config", snapshot["config"], _CAMPOS_CONFIG)
    for fila in snapshot["pagos"]:
        _reinsertar("cobro_sistema_pagos", fila, _CAMPOS_PAGO)
    # Las secuencias quedan por delante del max(id) tras reinsertar sin id.
    for tabla in ("cobro_sistema_config", "cobro_sistema_pagos"):
        _exec(
            f"SELECT setval(pg_get_serial_sequence('{tabla}', 'id'), "
            f"GREATEST((SELECT COALESCE(MAX(id), 1) FROM {tabla}), 1))")


# ── Fixtures ─────────────────────────────────────────────────────────────────
@pytest.fixture(scope="session", autouse=True)
def api_test_disponible():
    """La API local tiene que existir y estar en TEST; si no, se salta con el motivo."""
    raiz = base_test().replace("/api/v1", "")
    try:
        respuesta = requests.get(f"{raiz}/debug/db-url", timeout=3)
    except requests.RequestException as error:
        pytest.skip(
            f"La API local no responde en {base_test()} (detalle: "
            f"{error.__class__.__name__}). Levantala con ENVIRONMENT=test y "
            "EMAIL_MODO=noop.")
    if respuesta.status_code != 200:
        pytest.skip(
            "La API local no está en ENVIRONMENT=test: /debug/db-url devolvió "
            f"{respuesta.status_code}.")
    if not respuesta.json().get("is_safe"):
        pytest.skip("La API local no está conectada a la rama de prueba.")


@pytest.fixture
def box():
    """Box nuevo + su admin (NO es el dueño del sistema). Se borra al final.

    El usuario se crea DENTRO del try para que el tenant no quede huérfano en
    TEST si el INSERT del usuario falla.
    """
    tenant_id = _crear_tenant()
    try:
        admin_id = _crear_usuario(tenant_id, "administrador")
        yield {
            "tenant_id": tenant_id,
            "admin_id": admin_id,
            "headers": _headers(admin_id, tenant_id, "administrador"),
        }
    finally:
        _limpiar_box(tenant_id)


@pytest.fixture
def dueno():
    """Usuario de `SISTEMA_DUENO_USUARIO_IDS` (con el entorno de la API).

    Si la lista está vacía o ninguno de sus ids es un usuario activo de TEST,
    los tests que usan el fixture se SALTAN. Restaura la config y los pagos de
    su tenant al terminar (snapshot).
    """
    ids = sorted(ids_dueno_sistema(settings.SISTEMA_DUENO_USUARIO_IDS))
    if not ids:
        pytest.skip(
            "Define SISTEMA_DUENO_USUARIO_IDS (ids separados por coma) en el "
            "entorno de la API de TEST para correr los tests del dueño.")
    fila = None
    for usuario_id in ids:
        fila = _one(
            "SELECT id, tenant_id, rol, correo FROM usuarios "
            "WHERE id = :i AND estado = 'activo'", i=usuario_id)
        if fila is not None:
            break
    if fila is None:
        pytest.skip(
            "Ningún id de SISTEMA_DUENO_USUARIO_IDS es un usuario activo de TEST.")

    snapshot = _snapshot(fila.tenant_id)
    try:
        yield {
            "usuario_id": fila.id,
            "tenant_id": fila.tenant_id,
            "rol": fila.rol,
            "headers": _headers(fila.id, fila.tenant_id, fila.rol, fila.correo),
        }
    finally:
        _restaurar(fila.tenant_id, snapshot)


def _periodo_de(dia):
    return f"{dia.year:04d}-{dia.month:02d}"


def _mes_anterior(dia):
    if dia.month == 1:
        return f"{dia.year - 1:04d}-12"
    return f"{dia.year:04d}-{dia.month - 1:02d}"


# ── a) Admin que no es dueño: 403 en config/pagos, 200 en /estado ────────────
def test_admin_que_no_es_dueno_es_403_en_config_y_pagos_y_200_en_estado(box):
    headers = box["headers"]
    assert not tiene_doble_api_v1(url_test("/cobro-sistema/estado"))

    estado = requests.get(url_test("/cobro-sistema/estado"),
                          headers=headers, timeout=20)
    assert estado.status_code == 200, estado.text
    # Box sin configurar: no hay nada que avisar y no viaja ningún otro campo.
    assert estado.json() == {"mostrar": False}

    assert requests.get(url_test("/cobro-sistema/config"), headers=headers,
                        timeout=20).status_code == 403
    assert requests.put(url_test("/cobro-sistema/config"), headers=headers,
                        json={"activo": True}, timeout=20).status_code == 403
    assert requests.get(url_test("/cobro-sistema/pagos"), headers=headers,
                        timeout=20).status_code == 403
    assert requests.post(url_test("/cobro-sistema/pagos"), headers=headers,
                         json={"periodo": "2026-01"}, timeout=20).status_code == 403
    assert requests.delete(url_test("/cobro-sistema/pagos/2026-01"),
                           headers=headers, timeout=20).status_code == 403


# ── d) /estado NO expone datos bancarios cuando mostrar es False ─────────────
def test_estado_no_expone_datos_bancarios_cuando_no_hay_aviso(box):
    # Config con datos bancarios FALSOS pero con el aviso apagado.
    _exec(
        "INSERT INTO cobro_sistema_config (tenant_id, activo, dia_cobro, "
        "monto_clp, desde_periodo, banco, tipo_cuenta, numero_cuenta, titular, "
        "rut, correo) VALUES (:t, false, 30, 30000, '2026-01', "
        "'Banco Falso SA', 'Cuenta Falsa', '000-000-000', 'Titular Falso', "
        "'RUT FALSO 000', 'pagos@falso.test')",
        t=box["tenant_id"])

    respuesta = requests.get(url_test("/cobro-sistema/estado"),
                             headers=box["headers"], timeout=20)

    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json() == {"mostrar": False}
    for dato in ("Banco Falso", "000-000-000", "Titular Falso", "RUT FALSO",
                 "pagos@falso.test", "datos_pago", "monto_clp"):
        assert dato not in respuesta.text, dato


# ── b) Dueño: 200 en /config (y 422 si el cuerpo no valida) ──────────────────
def test_dueno_lee_y_guarda_su_config_y_valida_el_cuerpo(dueno):
    headers = dueno["headers"]

    leida = requests.get(url_test("/cobro-sistema/config"),
                         headers=headers, timeout=20)
    assert leida.status_code == 200, leida.text
    assert leida.json()["tenant_id"] == dueno["tenant_id"]

    # Día fuera de rango y monto <= 0: 422 y no se guarda nada.
    malo_dia = requests.put(url_test("/cobro-sistema/config"), headers=headers,
                            json={"dia_cobro": 32}, timeout=20)
    assert malo_dia.status_code == 422, malo_dia.text
    malo_monto = requests.put(url_test("/cobro-sistema/config"), headers=headers,
                              json={"monto_clp": 0}, timeout=20)
    assert malo_monto.status_code == 422, malo_monto.text
    malo_periodo = requests.put(url_test("/cobro-sistema/config"), headers=headers,
                                json={"desde_periodo": "2099-13"}, timeout=20)
    assert malo_periodo.status_code == 422, malo_periodo.text

    guardada = requests.put(url_test("/cobro-sistema/config"), headers=headers,
                            timeout=20, json={
        "activo": False,
        "dia_cobro": 30,
        "monto_clp": 30000,
        "desde_periodo": "2099-01",
        "banco": "Banco Falso SA",
        "tipo_cuenta": "Cuenta Falsa",
        "numero_cuenta": "000-000-000",
        "titular": "Titular Falso",
        "rut": "RUT FALSO 000",
        "correo": "pagos@falso.test",
    })
    assert guardada.status_code == 200, guardada.text
    body = guardada.json()
    assert body["configurado"] is True
    assert body["tenant_id"] == dueno["tenant_id"]
    assert body["activo"] is False
    assert body["dia_cobro"] == 30
    assert body["monto_clp"] == 30000
    assert body["desde_periodo"] == "2099-01"
    assert body["banco"] == "Banco Falso SA"
    assert requests.get(url_test("/cobro-sistema/pagos"), headers=headers,
                        timeout=20).status_code == 200


# ── c) Otro box no ve ni modifica el cobro del box del dueño ─────────────────
def test_otro_box_no_ve_ni_modifica_el_cobro_del_box_del_dueno(dueno, box):
    headers = dueno["headers"]
    tenant_dueno = dueno["tenant_id"]
    tenant_b = box["tenant_id"]

    requests.put(url_test("/cobro-sistema/config"), headers=headers, timeout=20,
                 json={
                     "activo": False, "dia_cobro": 30, "monto_clp": 30000,
                     "desde_periodo": "2099-01", "banco": "BANCO FALSO A",
                     "tipo_cuenta": "CUENTA FALSA", "numero_cuenta": "AAA-000",
                     "titular": "TITULAR FALSO A", "rut": "RUT FALSO A",
                     "correo": "a@falso.test",
                 }).raise_for_status()
    # El box B tiene su propia config (insertada directo, con datos falsos).
    _exec(
        "INSERT INTO cobro_sistema_config (tenant_id, activo, dia_cobro, "
        "monto_clp, desde_periodo, banco) "
        "VALUES (:t, false, 30, 99999, '2099-01', 'BANCO FALSO B')",
        t=tenant_b)

    # El dueño lee y edita SU config (tenant del token), nunca la de B.
    leida = requests.get(url_test("/cobro-sistema/config"), headers=headers,
                         timeout=20)
    assert leida.status_code == 200, leida.text
    assert leida.json()["tenant_id"] == tenant_dueno
    assert leida.json()["banco"] == "BANCO FALSO A"

    editada = requests.put(url_test("/cobro-sistema/config"), headers=headers,
                           timeout=20, json={"monto_clp": 35000})
    assert editada.status_code == 200, editada.text
    assert editada.json()["monto_clp"] == 35000

    fila_b = _one(
        "SELECT monto_clp, banco FROM cobro_sistema_config "
        "WHERE tenant_id = :t", t=tenant_b)
    assert fila_b.monto_clp == 99999
    assert fila_b.banco == "BANCO FALSO B"
    fila_a = _one("SELECT monto_clp FROM cobro_sistema_config "
                  "WHERE tenant_id = :t", t=tenant_dueno)
    assert fila_a.monto_clp == 35000

    # Los pagos de B no aparecen en el listado del dueño.
    _exec(
        "INSERT INTO cobro_sistema_pagos (tenant_id, periodo, monto_clp) "
        "VALUES (:t, '2099-02', 99999)", t=tenant_b)
    listado = requests.get(url_test("/cobro-sistema/pagos"), headers=headers,
                           timeout=20)
    assert listado.status_code == 200, listado.text
    periodos = [pago["periodo"] for pago in listado.json()["pagos"]]
    assert "2099-02" not in periodos


# ── e) POST /pagos idempotente y DELETE lo anula ─────────────────────────────
def test_post_pagos_es_idempotente_y_delete_lo_anula(dueno):
    headers = dueno["headers"]
    periodo = "2099-03"
    requests.put(url_test("/cobro-sistema/config"), headers=headers, timeout=20,
                 json={"activo": False, "desde_periodo": "2099-01",
                       "dia_cobro": 30}).raise_for_status()

    primero = requests.post(url_test("/cobro-sistema/pagos"), headers=headers,
                            json={"periodo": periodo, "monto_clp": 30000},
                            timeout=20)
    assert primero.status_code == 200, primero.text
    assert primero.json()["periodo"] == periodo
    assert primero.json()["monto_clp"] == 30000
    assert primero.json()["pagado_en"]

    # Segundo registro del MISMO mes: devuelve el existente, no lo reescribe.
    segundo = requests.post(url_test("/cobro-sistema/pagos"), headers=headers,
                            json={"periodo": periodo, "monto_clp": 12345},
                            timeout=20)
    assert segundo.status_code == 200, segundo.text
    assert segundo.json()["pagado_en"] == primero.json()["pagado_en"]
    assert segundo.json()["monto_clp"] == 30000
    filas = _one(
        "SELECT COUNT(*) AS n FROM cobro_sistema_pagos "
        "WHERE tenant_id = :t AND periodo = :p",
        t=dueno["tenant_id"], p=periodo)
    assert filas.n == 1

    # Un periodo con formato inválido es 422.
    invalido = requests.post(url_test("/cobro-sistema/pagos"), headers=headers,
                             json={"periodo": "2099-13"}, timeout=20)
    assert invalido.status_code == 422, invalido.text

    borrado = requests.delete(url_test(f"/cobro-sistema/pagos/{periodo}"),
                              headers=headers, timeout=20)
    assert borrado.status_code == 200, borrado.text
    assert borrado.json()["anulado"] is True
    assert _one(
        "SELECT COUNT(*) AS n FROM cobro_sistema_pagos "
        "WHERE tenant_id = :t AND periodo = :p",
        t=dueno["tenant_id"], p=periodo).n == 0

    # Borrar de nuevo no es error: simplemente ya no había nada.
    otra = requests.delete(url_test(f"/cobro-sistema/pagos/{periodo}"),
                           headers=headers, timeout=20)
    assert otra.status_code == 200, otra.text
    assert otra.json()["anulado"] is False


# ── f) Ciclo completo: vence_hoy -> vencida -> pagado -> mostrar False ───────
def test_ciclo_completo_vence_hoy_vencida_pago_y_no_mostrar(dueno):
    if dueno["rol"] not in ("admin", "administrador"):
        pytest.skip("/estado exige admin del box y el dueño de TEST no lo es")
    headers = dueno["headers"]
    hoy = hoy_santiago()
    actual = _periodo_de(hoy)
    anterior = _mes_anterior(hoy)

    # Arranca sin pagos en los dos meses que toca (el teardown restaura todo).
    for periodo in (actual, anterior):
        requests.delete(url_test(f"/cobro-sistema/pagos/{periodo}"),
                        headers=headers, timeout=20)

    # 1) Vence HOY: se cobra el mes actual con día de cobro = hoy.day.
    requests.put(url_test("/cobro-sistema/config"), headers=headers,
                 timeout=20, json={
                     "activo": True, "dia_cobro": hoy.day, "monto_clp": 30000,
                     "desde_periodo": actual, "banco": "Banco Falso SA",
                     "tipo_cuenta": "Cuenta Falsa",
                     "numero_cuenta": "000-000-000",
                     "titular": "Titular Falso", "rut": "RUT FALSO 000",
                     "correo": "pagos@falso.test",
                 }).raise_for_status()
    estado = requests.get(url_test("/cobro-sistema/estado"), headers=headers,
                          timeout=20)
    assert estado.status_code == 200, estado.text
    body = estado.json()
    assert body["mostrar"] is True
    assert body["estado"] == "vence_hoy"
    assert body["periodo"] == actual
    assert body["vence_el"] == hoy.isoformat()
    assert body["dias_atraso"] == 0
    assert body["monto_clp"] == 30000
    assert body["datos_pago"]["banco"] == "Banco Falso SA"

    # 2) Vencida: el mes anterior, cobrado el día 1, ya venció.
    requests.put(url_test("/cobro-sistema/config"), headers=headers,
                 timeout=20, json={
                     "activo": True, "dia_cobro": 1,
                     "desde_periodo": anterior,
                 }).raise_for_status()
    vencida = requests.get(url_test("/cobro-sistema/estado"), headers=headers,
                           timeout=20).json()
    assert vencida["mostrar"] is True
    assert vencida["estado"] == "vencida"
    assert vencida["periodo"] == anterior
    assert vencida["dias_atraso"] > 0

    # 3) Se registran los pagos: al pagar el mes anterior el aviso pasa al
    #    actual (también vencido con día 1) y al pagar el actual desaparece.
    pago_anterior = requests.post(url_test("/cobro-sistema/pagos"),
                                  headers=headers, timeout=20,
                                  json={"periodo": anterior, "monto_clp": 30000})
    assert pago_anterior.status_code == 200, pago_anterior.text
    pago_actual = requests.post(url_test("/cobro-sistema/pagos"),
                                headers=headers, timeout=20,
                                json={"periodo": actual, "monto_clp": 30000})
    assert pago_actual.status_code == 200, pago_actual.text

    pagado = requests.get(url_test("/cobro-sistema/estado"), headers=headers,
                          timeout=20).json()
    assert pagado == {"mostrar": False}

    # El listado del dueño muestra los dos meses como pagados.
    listado = requests.get(url_test("/cobro-sistema/pagos"), headers=headers,
                           timeout=20)
    assert listado.status_code == 200, listado.text
    por_periodo = {pago["periodo"]: pago for pago in listado.json()["pagos"]}
    assert por_periodo[anterior]["estado"] == "pagado"
    assert por_periodo[actual]["estado"] == "pagado"
    assert por_periodo[actual]["pagado_en"]




