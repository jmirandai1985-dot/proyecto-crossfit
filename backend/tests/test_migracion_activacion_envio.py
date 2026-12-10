"""Envío masivo del correo de activación (`POST .../activacion/enviar`) — AISLADO.

SIN BD y SIN red: app mínima con el router REAL, `get_db` falsa y los helpers de
consulta monkeypatcheados (mismo patrón que `test_migracion_candidato_edicion.py`).
El trabajo en segundo plano (`BackgroundTasks`) lo ejecuta el TestClient dentro
del mismo `POST`, así que las aserciones de efectos siguen siendo síncronas.
Cubre:
  * el endpoint sólo PROGRAMA: responde `{programado, pendientes, tandas, ...}`
    y deja el envío al trabajo en segundo plano;
  * sólo se manda a los Activos con correo (omite los que no tienen email);
  * el token se guarda SOLO como hash sha256 del que viaja en el link;
  * un candidato con token vigente no recibe un segundo correo (idempotencia);
  * REANUDABLE: un candidato con `correo_migracion_enviado_en` reciente tampoco
    recibe otro correo (marca de envío por alumno); una marca vieja sí se
    reenvía, igual que antes;
  * un envío fallido invalida el token y NO marca `correo_migracion_enviado_en`;
  * los correos salen en tandas de `TAMANO_TANDA_ACTIVACION` con UNA pausa
    (`PAUSA_ENTRE_TANDAS_S`) entre tanda y tanda;
  * la primera corrida con enviados > 0 guarda `migracion_completada_en`, y una
    segunda corrida NO pisa la fecha existente;
  * un segundo disparo mientras hay una corrida ACTIVA no agenda otro trabajo
    (lock de proceso: `_lock_corrida`), y el lock se libera siempre al terminar;
  * 403 para un usuario que no es admin.

    cd backend && py -3.12 -m pytest tests/test_migracion_activacion_envio.py -q --noconftest
"""
import hashlib
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import migracion_boxmagic  # noqa: E402
from app.core.dependencies import (  # noqa: E402
    get_current_admin, get_current_user, get_db,
)
from app.models.candidato_boxmagic import CandidatoBoxmagic  # noqa: E402
from app.models.configuracion import ConfiguracionNegocio  # noqa: E402
from app.models.token_migracion_boxmagic import TokenMigracionBoxmagic  # noqa: E402
from app.services import email_service  # noqa: E402

TENANT = 1
ADMIN_ID = 7
RUTA = "/api/v1/migracion-boxmagic/activacion/enviar"


class _ConsultaConfig:
    def __init__(self, config):
        self._config = config

    def filter(self, *criterios):
        return self

    def first(self):
        return self._config


class _ConsultaTokens:
    """`db.query(TokenMigracionBoxmagic).filter(...).update(...)` de mentira.

    Simula la tabla de tokens: el `update` anula (`used_at`) los tokens sin usar del
    candidato que pide el filtro, y devuelve cuántos tocó (como el real).
    """

    def __init__(self, sesion):
        self._sesion = sesion
        self._candidato_id = None

    def filter(self, *criterios):
        for criterio in criterios:
            valor = getattr(getattr(criterio, "right", None), "value", None)
            if isinstance(valor, int):
                self._candidato_id = valor
        return self

    def update(self, valores, **_kw):
        ahora = next(iter(valores.values()), None)
        tocados = 0
        for token in self._sesion.tokens:
            if token.used_at is None and (
                    self._candidato_id is None
                    or token.candidato_id == self._candidato_id):
                token.used_at = ahora
                tocados += 1
        return tocados

    def all(self):
        return list(self._sesion.tokens)


class _SesionFalsa:
    """Sólo lo que tocan el endpoint y el trabajo en segundo plano."""

    def __init__(self, config=None):
        self.config = config
        self.added = []
        self.tokens = []
        self.commits = 0
        self.rollbacks = 0
        self.cerrada = False

    def query(self, modelo):
        if modelo is ConfiguracionNegocio:
            return _ConsultaConfig(self.config)
        if modelo is TokenMigracionBoxmagic:
            return _ConsultaTokens(self)
        return _ConsultaConfig(None)

    def add(self, obj):
        self.added.append(obj)
        if isinstance(obj, TokenMigracionBoxmagic):
            self.tokens.append(obj)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def refresh(self, obj):
        pass

    def close(self):
        # El trabajo en segundo plano cierra SU sesión al terminar: acá es
        # no-op para que el test siga viendo lo que quedó guardado.
        self.cerrada = True


def _candidato(id_, nombre, correo, estado="Activo"):
    return CandidatoBoxmagic(
        id=id_, tenant_id=TENANT, nombre=nombre, correo=correo,
        estado_boxmagic=estado, grupo="activacion",
    )


async def _admin_falso():
    return {"usuario_id": ADMIN_ID, "tenant_id": TENANT, "rol": "admin"}


def _cliente(sesion, rol="admin"):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(migracion_boxmagic.router,
                       prefix="/api/v1/migracion-boxmagic")
    app.dependency_overrides[get_db] = lambda: sesion
    if rol == "admin":
        app.dependency_overrides[get_current_admin] = _admin_falso
    else:
        async def _no_admin():
            return {"usuario_id": 1, "tenant_id": TENANT, "rol": rol}
        app.dependency_overrides[get_current_user] = _no_admin
    return TestClient(app)


def _sin_espera(monkeypatch):
    monkeypatch.setattr(email_service, "espaciar_envio", lambda *a, **k: 0.0)


def _preparar(monkeypatch, candidatos, con_token=None, enviar_ok=None,
              config=None, sesion=None, activados=None):
    sesion = sesion or _SesionFalsa(config=config)
    monkeypatch.setattr(
        migracion_boxmagic, "_candidatos_activos",
        lambda db, tenant, ids=None: [
            c for c in candidatos if ids is None or c.id in ids])
    monkeypatch.setattr(migracion_boxmagic, "_ids_activados",
                        lambda db, tenant, cands: set(activados or ()))
    monkeypatch.setattr(migracion_boxmagic, "_ids_con_token_vigente",
                        lambda db, ahora: set(con_token or ()))
    monkeypatch.setattr(migracion_boxmagic, "url_frontend",
                        lambda path: "https://app.test" + path)
    # El trabajo en segundo plano abre SU PROPIA sesión: en el test es la
    # misma falsa (no hay base) para poder mirar lo que quedó guardado.
    monkeypatch.setattr(migracion_boxmagic, "_nueva_sesion", lambda: sesion)
    esperas = []
    monkeypatch.setattr(migracion_boxmagic, "_esperar_entre_tandas",
                        lambda: esperas.append(datetime.now(timezone.utc)))

    enviados = {}

    def _enviar_falso(candidato, link):
        enviados[candidato["correo"]] = link
        if enviar_ok is None:
            return True
        return bool(enviar_ok(candidato["correo"]))

    monkeypatch.setattr(email_service, "enviar_email_migracion_boxmagic",
                        _enviar_falso)
    _sin_espera(monkeypatch)
    return sesion, enviados, esperas


def test_envia_solo_a_los_que_tienen_correo_y_cuadra_los_conteos(monkeypatch):
    candidatos = [
        _candidato(1, "Ana", "ana@test.com"),
        _candidato(2, "Beto", "beto@test.com"),
        _candidato(3, "Sin Correo", ""),
        _candidato(4, "Ya Tiene Token", "token@test.com"),
    ]
    sesion, enviados, esperas = _preparar(
        monkeypatch, candidatos, con_token=[4])

    r = _cliente(sesion).post(RUTA)

    assert r.status_code == 200, r.text
    datos = r.json()
    # El endpoint sólo PROGRAMA: los conteos de envío los hace el background.
    assert datos["programado"] is True
    assert (datos["total"], datos["pendientes"], datos["omitidos"],
            datos["tandas"]) == (4, 2, 2, 1)
    assert (datos["enviados"], datos["fallidos"]) == (0, 0)
    # Una sola tanda -> ninguna pausa entre tandas.
    assert esperas == []
    assert set(enviados) == {"ana@test.com", "beto@test.com"}
    assert candidatos[0].correo_migracion_enviado_en is not None
    assert candidatos[1].correo_migracion_enviado_en is not None
    assert candidatos[2].correo_migracion_enviado_en is None
    assert candidatos[3].correo_migracion_enviado_en is None


def test_guarda_solo_el_hash_del_token_que_viaja_en_el_link(monkeypatch):
    candidato = _candidato(11, "Ana", "ana@test.com")
    sesion, enviados, esperas = _preparar(monkeypatch, [candidato])

    r = _cliente(sesion).post(RUTA)

    assert r.status_code == 200, r.text
    link = enviados["ana@test.com"]
    token = link.split("token=", 1)[1]
    assert link.startswith("https://app.test/migracion/activar?token=")

    filas = [o for o in sesion.added
             if isinstance(o, TokenMigracionBoxmagic)]
    assert len(filas) == 1
    esperado = hashlib.sha256(token.encode("utf-8")).hexdigest()
    assert filas[0].token_hash == esperado
    assert token not in filas[0].token_hash
    assert filas[0].used_at is None
    assert filas[0].expires_at > datetime.now(timezone.utc)


def test_envio_fallido_invalida_el_token_y_no_marca_al_candidato(monkeypatch):
    candidato = _candidato(21, "Falla", "falla@test.com")
    sesion, _, _ = _preparar(
        monkeypatch, [candidato], enviar_ok=lambda correo: False)

    r = _cliente(sesion).post(RUTA)

    assert r.status_code == 200, r.text
    datos = r.json()
    assert datos["programado"] is True
    assert (datos["pendientes"], datos["omitidos"], datos["tandas"]) == (1, 0, 1)
    assert candidato.correo_migracion_enviado_en is None
    filas = [o for o in sesion.added
             if isinstance(o, TokenMigracionBoxmagic)]
    assert len(filas) == 1
    # Un token vigente de un envío fallido bloquearía el reintento: queda usado.
    assert filas[0].used_at is not None


def test_primera_corrida_guarda_la_fecha_del_box(monkeypatch):
    config = ConfiguracionNegocio(tenant_id=TENANT)
    sesion, _, _ = _preparar(
        monkeypatch, [_candidato(31, "Ana", "ana@test.com")], config=config)

    r = _cliente(sesion).post(RUTA)

    assert r.status_code == 200, r.text
    assert config.migracion_completada_en is not None


def test_si_ya_hay_fecha_no_se_pisa(monkeypatch):
    anterior = datetime(2026, 1, 2, 3, 4, tzinfo=timezone.utc)
    config = ConfiguracionNegocio(tenant_id=TENANT,
                                  migracion_completada_en=anterior)
    sesion, _, _ = _preparar(
        monkeypatch, [_candidato(41, "Ana", "ana@test.com")], config=config)

    r = _cliente(sesion).post(RUTA)

    assert r.status_code == 200, r.text
    assert config.migracion_completada_en == anterior


def test_sin_enviados_no_marca_la_migracion(monkeypatch):
    config = ConfiguracionNegocio(tenant_id=TENANT)
    sesion, _, _ = _preparar(
        monkeypatch, [_candidato(51, "Sin Correo", "")], config=config)

    r = _cliente(sesion).post(RUTA)

    assert r.status_code == 200, r.text
    datos = r.json()
    assert datos["programado"] is False
    assert datos["pendientes"] == 0
    assert "No hay correos por enviar" in datos["mensaje"]
    assert config.migracion_completada_en is None


@pytest.mark.parametrize("rol", ["alumno", "coach"])
def test_no_admin_403(monkeypatch, rol):
    sesion, _, _ = _preparar(
        monkeypatch, [_candidato(61, "Ana", "ana@test.com")])

    r = _cliente(sesion, rol=rol).post(RUTA)

    assert r.status_code == 403, r.text

def test_las_tandas_esperan_entre_ellas(monkeypatch):
    """25 pendientes con tanda de 10 -> 3 tandas y 2 pausas (no 25 de una)."""
    monkeypatch.setattr(email_service, "TAMANO_TANDA_ACTIVACION", 10)
    candidatos = [_candidato(i, f"Alumno {i:02d}", f"a{i:02d}@test.com")
                  for i in range(1, 26)]
    sesion, enviados, esperas = _preparar(monkeypatch, candidatos)

    r = _cliente(sesion).post(RUTA)

    assert r.status_code == 200, r.text
    datos = r.json()
    assert (datos["pendientes"], datos["tandas"]) == (25, 3)
    assert len(esperas) == 2, f"pausas entre tandas: {len(esperas)}"
    assert datos["segundos_estimados"] == 2 * email_service.PAUSA_ENTRE_TANDAS_S
    assert len(enviados) == 25
    assert all(c.correo_migracion_enviado_en is not None for c in candidatos)


def test_reanudable_salta_a_los_que_ya_recibieron(monkeypatch):
    """La marca de envío reciente evita repetir; una marca vieja lo permite."""
    reciente = datetime.now(timezone.utc) - timedelta(hours=2)
    viejo = datetime.now(timezone.utc) - timedelta(days=30)
    ya = _candidato(1, "Ya recibio", "ya@test.com")
    ya.correo_migracion_enviado_en = reciente
    vieja = _candidato(2, "Marca vieja", "vieja@test.com")
    vieja.correo_migracion_enviado_en = viejo
    sesion, enviados, _ = _preparar(monkeypatch, [ya, vieja])

    r = _cliente(sesion).post(RUTA)

    assert r.status_code == 200, r.text
    datos = r.json()
    assert (datos["omitidos"], datos["pendientes"]) == (1, 1)
    assert set(enviados) == {"vieja@test.com"}


def test_doble_disparo_no_agenda_otra_corrida(monkeypatch):
    """Con una corrida en curso, un segundo POST no agenda otro trabajo."""
    sesion, enviados, _ = _preparar(
        monkeypatch, [_candidato(71, "Ana", "ana@test.com")])

    assert migracion_boxmagic._lock_corrida.acquire(blocking=False)
    try:
        r = _cliente(sesion).post(RUTA)
    finally:
        migracion_boxmagic._lock_corrida.release()

    assert r.status_code == 200, r.text
    datos = r.json()
    assert datos["programado"] is False
    assert (datos["pendientes"], datos["tandas"]) == (0, 0)
    assert "en curso" in datos["mensaje"]
    # No se agregó la tarea: ni un correo ni un token nuevo.
    assert enviados == {}
    assert sesion.added == []


def test_lock_se_libera_al_terminar(monkeypatch):
    """La corrida suelta `_lock_corrida` al terminar, incluso si revienta."""
    _preparar(monkeypatch, [_candidato(81, "Ana", "ana@test.com")])
    migracion_boxmagic.enviar_activaciones_en_tandas(TENANT)
    assert migracion_boxmagic._lock_corrida.locked() is False

    # Segunda corrida que falla a mitad de tanda: el finally debe soltar el lock.
    _preparar(monkeypatch, [_candidato(82, "Beto", "beto@test.com")])

    def _revienta(db, candidato, tenant_id):
        raise RuntimeError("falla simulada del envío")

    monkeypatch.setattr(migracion_boxmagic,
                        "_enviar_activacion_a_candidato", _revienta)

    resumen = migracion_boxmagic.enviar_activaciones_en_tandas(TENANT)

    assert resumen["enviados"] == 0
    assert migracion_boxmagic._lock_corrida.locked() is False


# ═════════════════════════════════════════════════════════════════════════════
# Parte A — elegir a QUIÉNES se envía (candidato_ids) y REENVIAR (reenviar)
# ═════════════════════════════════════════════════════════════════════════════

def test_candidatos_activos_con_ids_conserva_las_guardas_del_query():
    """El filtro por ids NO se come tenant/grupo/estado: un id ajeno o de un
    candidato no Activo no entra (las CUATRO condiciones viajan al WHERE)."""
    capturado = {"criterios": []}

    class _Q:
        def filter(self, *criterios):
            capturado["criterios"].extend(criterios)
            return self

        def order_by(self, *a, **k):
            return self

        def all(self):
            return ["ok"]

    class _S:
        def query(self, modelo):
            return _Q()

    resultado = migracion_boxmagic._candidatos_activos(_S(), TENANT, ids=[3, 5])
    assert resultado == ["ok"]
    columnas = set()
    for criterio in capturado["criterios"]:
        nombre = getattr(getattr(criterio, "left", None), "name", None)
        if nombre:
            columnas.add(nombre)
    assert {"tenant_id", "grupo", "estado_boxmagic", "id"} <= columnas


def test_candidatos_activos_sin_ids_no_filtra_por_id():
    capturado = {"criterios": []}

    class _Q:
        def filter(self, *criterios):
            capturado["criterios"].extend(criterios)
            return self

        def order_by(self, *a, **k):
            return self

        def all(self):
            return []

    class _S:
        def query(self, modelo):
            return _Q()

    migracion_boxmagic._candidatos_activos(_S(), TENANT)
    columnas = {getattr(getattr(c, "left", None), "name", None)
                for c in capturado["criterios"]}
    assert "id" not in columnas


def test_con_candidato_ids_invita_solo_a_los_marcados(monkeypatch):
    candidatos = [
        _candidato(1, "Ana", "ana@test.com"),
        _candidato(2, "Beto", "beto@test.com"),
        _candidato(3, "Caro", "caro@test.com"),
    ]
    sesion, enviados, _ = _preparar(monkeypatch, candidatos)

    r = _cliente(sesion).post(RUTA, json={"candidato_ids": [1, 3]})

    assert r.status_code == 200, r.text
    datos = r.json()
    assert datos["programados"] == 2
    assert datos["total"] == 2
    assert set(enviados) == {"ana@test.com", "caro@test.com"}
    assert "beto@test.com" not in enviados


def test_lista_de_ids_vacia_es_422(monkeypatch):
    sesion, enviados, _ = _preparar(
        monkeypatch, [_candidato(1, "Ana", "ana@test.com")])

    r = _cliente(sesion).post(RUTA, json={"candidato_ids": []})

    assert r.status_code == 422, r.text
    assert enviados == {}


def test_ya_enviado_sin_reenviar_es_omitido(monkeypatch):
    c = _candidato(10, "Ya", "ya@test.com")
    c.correo_migracion_enviado_en = datetime.now(timezone.utc) - timedelta(hours=2)
    sesion, enviados, _ = _preparar(monkeypatch, [c])

    r = _cliente(sesion).post(RUTA, json={"candidato_ids": [10], "reenviar": False})

    datos = r.json()
    assert datos["programados"] == 0
    assert datos["omitidos"] == 1
    assert enviados == {}


def test_reenviar_anula_el_token_viejo_y_manda_un_solo_correo(monkeypatch):
    c = _candidato(20, "Reen", "reen@test.com")
    c.correo_migracion_enviado_en = datetime.now(timezone.utc) - timedelta(hours=2)
    token_viejo = TokenMigracionBoxmagic(
        candidato_id=20, token_hash="a" * 64,
        expires_at=datetime.now(timezone.utc) + timedelta(days=3))
    token_viejo.used_at = None

    sesion, enviados, _ = _preparar(monkeypatch, [c], con_token=[20])
    sesion.tokens.append(token_viejo)

    r = _cliente(sesion).post(
        RUTA, json={"candidato_ids": [20], "reenviar": True})

    assert r.status_code == 200, r.text
    datos = r.json()
    assert datos["programados"] == 1
    assert datos["reenvios"] == 1
    assert set(enviados) == {"reen@test.com"}
    # El token anterior deja de servir y se generó UNO nuevo sin usar.
    assert token_viejo.used_at is not None
    nuevos = [t for t in sesion.added if isinstance(t, TokenMigracionBoxmagic)]
    assert len(nuevos) == 1
    assert nuevos[0] is not token_viejo
    assert nuevos[0].used_at is None


def test_ya_activo_con_reenviar_igual_queda_omitido(monkeypatch):
    c = _candidato(30, "Act", "act@test.com")
    c.correo_migracion_enviado_en = datetime.now(timezone.utc) - timedelta(days=1)
    sesion, enviados, _ = _preparar(monkeypatch, [c], activados={30})

    r = _cliente(sesion).post(
        RUTA, json={"candidato_ids": [30], "reenviar": True})

    datos = r.json()
    assert datos["programados"] == 0
    assert datos["omitidos"] == 1
    assert enviados == {}


def test_sin_body_sigue_invitando_a_todos_los_pendientes(monkeypatch):
    candidatos = [
        _candidato(1, "Ana", "ana@test.com"),
        _candidato(2, "Beto", "beto@test.com"),
    ]
    sesion, enviados, _ = _preparar(monkeypatch, candidatos)

    r = _cliente(sesion).post(RUTA)  # SIN body

    assert r.status_code == 200, r.text
    datos = r.json()
    assert datos["programados"] == 2
    assert set(enviados) == {"ana@test.com", "beto@test.com"}

