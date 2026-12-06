"""
Alta de la suscripción recurrente con el cobro automático APAGADO.

DECISIÓN DE NEGOCIO (2026-11-26): `MP_SUSCRIPCION_RECURRENTE_HABILITADA` está en
`false` (setting en `app/core/config.py` y en `render.yaml`), así que
`services/suscripciones_mp.crear_suscripcion_mp` es **fail-closed**: responde 503 con
`MENSAJE_RECURRENTE_APAGADA` ANTES de tocar la base o Mercado Pago
(`app/services/suscripciones_mp.py:1886-1890`). Ninguna prueba de este archivo
enciende esa bandera: está prohibido para el proyecto.

Qué se prueba entonces (sin red y sin base: `_SesionFalsa` + doble del SDK en
`mp._SDK_CACHE`, el patrón de `test_pago_mercadopago_descuento.py`):

1. **Lo que se le manda a MP** (`mp.crear_preapproval` llamado DIRECTO, sin pasar por
   el alta): `reason`, `external_reference=sus:<id>`, `payer_email`,
   `status=pending`, `auto_recurring` (`transaction_amount` = precio del plan, sin
   matrícula), `back_url` sólo con https y la ausencia de `notification_url`.
   Es el payload que hace que el webhook no dependa del correo del comprador.
2. **La guarda de la bandera** (secciones 2 y 3): con la bandera apagada el alta
   responde 503 con `MENSAJE_RECURRENTE_APAGADA` y NO escribe nada —ni
   `Suscripcion`, ni `SolicitudPlan`, ni `Pago`— ni llega a Mercado Pago (el SDK
   está espiado). Se cubre con cada escenario que antes probaba la ruta encendida
   (plan de otro box, plan sin precio, sin correo, preapproval previo
   pendiente/autorizado/cancelado/ilegible, MP caído, pasarela apagada, carrera del
   índice 082): la guarda corre ANTES de todos ellos, así que el 503 es el mismo y
   nada se toca. Cuando el negocio encienda la bandera, esas ramas vuelven a ser
   alcanzables y se reescriben contra el flujo real.
3. **No dependen de la bandera** y se mantienen tal cual: el resolver
   (`buscar_suscripcion`: id de MP -> referencia -> correo), `procesar_preapproval`
   vinculando por referencia y abriendo el periodo, y el contrato del índice único
   parcial de la migración 082 (modelo == migración, una sola cabeza).

CONTRATO DEL ENDPOINT `POST /pagos/suscripcion` con la bandera apagada: 503 con
`{"detail": MENSAJE_RECURRENTE_APAGADA}` (el endpoint traduce `ErrorSuscripcion`;
`api/v1/pagos.py:162-163`).

El flujo completo contra la BD de TEST (filas reales) está en
`tests/test_mp_webhook_suscripciones_integracion.py`; el monto recurrente sin
matrícula, en `tests/test_cola_monto_recurrente_sin_matricula.py`.

Correr (aislado, sin servidor ni suite completa):
    cd backend && py -3.12 -m pytest tests/test_suscripcion_mp_alta.py -q --noconftest
"""
import importlib.util
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import pagos as api_pagos            # noqa: E402
from app.core.config import settings                 # noqa: E402
from app.core.dependencies import require_full_access  # noqa: E402
from app.core.rate_limit import limiter              # noqa: E402
from app.db.database import get_db                   # noqa: E402
from app.models.pago import Pago                     # noqa: E402
from app.models.plan import Plan                     # noqa: E402
from app.models.solicitud_plan import SolicitudPlan  # noqa: E402
from app.models.suscripcion import (                 # noqa: E402
    EstadoSuscripcion, NOMBRE_INDICE_PENDIENTE_UNICA, PREDICADO_PENDIENTE,
    Suscripcion, es_suscripcion_pendiente_duplicada,
)
from app.models.usuario import Usuario                              # noqa: E402
from app.services import mercadopago_cliente as mp                   # noqa: E402
from app.services import suscripciones_mp                            # noqa: E402
from app.utils.santiago import fin_de_plan_chile                     # noqa: E402

# Token de mentira: el test verifica qué se le manda a MP, nunca un token real.
TOKEN_MP = "TEST-token-suscripcion"
ALUMNO = {"usuario_id": 55, "tenant_id": 1, "rol": "alumno",
          "correo": "alumno@test.com"}
PRECIO = 44990
ID_FILA = 4242


# ── Dobles ───────────────────────────────────────────────────────────────────

class _Consulta:
    """Cadena `query(...).filter(...).order_by(...).first()` de mentira."""

    def __init__(self, resultado, resultado_join=None):
        self._resultado = resultado
        self._resultado_join = resultado_join

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def join(self, *args, **kwargs):
        # `plan_vigente_usable` (cola de planes) consulta con `.join(Plan...)`.
        # En estos tests no hay otro plan vigente, así que devuelve None.
        return _Consulta(self._resultado_join)

    def first(self):
        return self._resultado


class _SesionFalsa:
    """Sesión de mentira con una fila por tabla.

    `add()` le asigna el id a la fila nueva, como haría el `INSERT`: el servicio
    necesita ese id para armar `external_reference = sus:<id>`.
    """

    def __init__(self, *, plan=None, usuario=None, previa=None,
                 id_nuevo=ID_FILA, falla_commit=False):
        self.plan = plan
        self.usuario = usuario
        self.previa = previa
        self.id_nuevo = id_nuevo
        self.falla_commit = falla_commit
        self.agregados = []
        self.eliminados = []
        self.commits = 0
        self.rollbacks = 0

    def query(self, modelo):
        if modelo is Plan:
            return _Consulta(self.plan)
        if modelo is Usuario:
            return _Consulta(self.usuario)
        if modelo is Suscripcion:
            return _Consulta(self.previa)
        return _Consulta(None)

    def add(self, objeto):
        self.agregados.append(objeto)
        if getattr(objeto, "id", None) is None:
            objeto.id = self.id_nuevo

    def delete(self, objeto):
        self.eliminados.append(objeto)

    def commit(self):
        self.commits += 1
        if self.falla_commit:
            raise RuntimeError("la base se cayó")

    def rollback(self):
        self.rollbacks += 1


class _SesionSecuencial:
    """Sesión cuyo `query()` devuelve el SIGUIENTE resultado de esa tabla.

    El resolver consulta la misma tabla varias veces con criterios distintos
    (id de MP, referencia, correo): una lista por tabla dice exactamente qué
    devuelve cada consulta, en orden.

    Las claves son las CLASES del modelo: no sirve `**kwargs`, porque ahí las
    claves son strings y `db.query(Suscripcion)` no encontraría la lista.
    """

    def __init__(self, *, suscripcion=(), usuario=(), plan=()):
        self.restantes = {Suscripcion: list(suscripcion),
                          Usuario: list(usuario),
                          Plan: list(plan)}
        self.commits = 0

    def query(self, modelo):
        cola = self.restantes.get(modelo) or []
        return _Consulta(cola.pop(0) if cola else None)

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass


class _SesionCarrera:
    """Sesión de mentira que IMPONE el índice único parcial de la migración 082.

    `commit()` se comporta como Postgres: si ya hay una fila `pendiente`
    confirmada del mismo (usuario_id, plan_id), el INSERT de la nueva choca
    contra `uq_suscripciones_pendiente_por_alumno_plan` y no se confirma nada.
    Así el test reproduce la carrera real —entre la fila `pendiente` y el
    `mp_preapproval_id` hay una llamada HTTP— sin threads.
    """

    def __init__(self, *, plan=None, usuario=None, pendientes=()):
        self.plan = plan
        self.usuario = usuario
        self.pendientes = list(pendientes)  # filas `pendiente` YA confirmadas
        self.sin_confirmar = []
        self.eliminados = []
        self.commits = 0
        self.rollbacks = 0
        self.duplicados = 0
        self._siguiente_id = 5000

    @property
    def agregados(self):
        """Lo que el alta intentó escribir (acá `add` NO confirma hasta `commit`)."""
        return self.sin_confirmar

    def query(self, modelo):
        if modelo is Plan:
            return _Consulta(self.plan)
        if modelo is Usuario:
            return _Consulta(self.usuario)
        if modelo is Suscripcion:
            # `_previa_reutilizable`: sólo las que YA tienen id de MP.
            con_id = [f for f in self.pendientes if f.mp_preapproval_id]
            return _Consulta(con_id[-1] if con_id else None)
        return _Consulta(None)

    def add(self, objeto):
        self.sin_confirmar.append(objeto)

    def _choca_con_el_indice(self, objeto) -> bool:
        if suscripciones_mp.valor_estado(objeto.estado) != "pendiente":
            return False
        return any(
            suscripciones_mp.valor_estado(otra.estado) == "pendiente"
            and otra.usuario_id == objeto.usuario_id
            and otra.plan_id == objeto.plan_id
            for otra in self.pendientes)

    def commit(self):
        self.commits += 1
        for objeto in self.sin_confirmar:
            if self._choca_con_el_indice(objeto):
                self.duplicados += 1
                raise IntegrityError(
                    "INSERT INTO suscripciones ...", {},
                    Exception("duplicate key value violates unique constraint "
                              f'"{NOMBRE_INDICE_PENDIENTE_UNICA}"'))
            self._siguiente_id += 1
            objeto.id = self._siguiente_id
        self.pendientes.extend(self.sin_confirmar)
        self.sin_confirmar.clear()

    def delete(self, objeto):
        self.eliminados.append(objeto)
        if objeto in self.sin_confirmar:
            self.sin_confirmar.remove(objeto)

    def rollback(self):
        self.rollbacks += 1
        self.sin_confirmar.clear()


class _PreapprovalMP:
    """`sdk.preapproval()`: guarda lo que se le manda y devuelve lo que se le pide."""

    def __init__(self, *, creado=None, actual=None, error_create=None,
                 error_get=None):
        self.payloads = []
        self.leidos = []
        self.creado = creado if creado is not None else {
            "status": 201,
            "response": {"id": "pre-1", "status": "pending",
                         "init_point": "https://mp/checkout"},
        }
        self.actual = actual if actual is not None else {
            "status": 200,
            "response": {"id": "pre-viejo", "status": "pending",
                         "init_point": "https://mp/reuso"},
        }
        self.error_create = error_create
        self.error_get = error_get

    def create(self, datos, request_options=None):
        self.payloads.append(datos)
        if self.error_create is not None:
            raise self.error_create
        return self.creado

    def get(self, preapproval_id):
        self.leidos.append(preapproval_id)
        if self.error_get is not None:
            raise self.error_get
        return self.actual


class _SDKFalso:
    def __init__(self, preapproval):
        self._preapproval = preapproval

    def preapproval(self):
        return self._preapproval


@pytest.fixture(autouse=True)
def pasarela(monkeypatch):
    """Pasarela ENCENDIDA + SDK de mentira: nada sale a la red.

    `monkeypatch.setitem` borra la entrada de `_SDK_CACHE` al terminar, así el SDK
    real queda intacto (mismo patrón que `test_pago_mercadopago_descuento.py`).
    """
    monkeypatch.setattr(settings, "MERCADOPAGO_HABILITADO", True, raising=False)
    monkeypatch.setattr(settings, "MERCADOPAGO_ACCESS_TOKEN", TOKEN_MP,
                        raising=False)
    monkeypatch.setattr(settings, "MERCADOPAGO_MODO", "test", raising=False)
    monkeypatch.setattr(settings, "MERCADOPAGO_BACK_URL_BASE",
                        "https://app.test", raising=False)
    doble = _PreapprovalMP()
    monkeypatch.setitem(mp._SDK_CACHE, TOKEN_MP, _SDKFalso(doble))
    return doble


def _con_sdk(monkeypatch, doble):
    """Cambia el doble del SDK por uno con otra respuesta (misma caché)."""
    monkeypatch.setitem(mp._SDK_CACHE, TOKEN_MP, _SDKFalso(doble))
    return doble


def _plan(**extra):
    datos = {"id": 3, "tenant_id": 1, "nombre": "Plan Full", "creditos": 12,
             "es_ilimitado": False, "precio_clp": PRECIO, "duracion_dias": 30}
    datos.update(extra)
    return Plan(**datos)


def _alumno(correo="alumno@test.com"):
    return Usuario(id=ALUMNO["usuario_id"], tenant_id=1, correo=correo,
                   rol="alumno")


def _suscripcion(*, estado=EstadoSuscripcion.pendiente, preapproval_id=None,
                 plan_id=3, dias=10):
    """Fila de mentira: empieza `dias` atrás, para ver si el periodo se reabre."""
    inicio = datetime.now(timezone.utc) - timedelta(days=dias)
    return Suscripcion(
        id=77, tenant_id=1, usuario_id=ALUMNO["usuario_id"], plan_id=plan_id,
        estado=estado, mp_preapproval_id=preapproval_id, fecha_inicio=inicio,
        fecha_expiracion=inicio + timedelta(days=30))



def _filas_de(sesion, modelo):
    """Objetos de ese modelo que el servicio intentó escribir en la sesión."""
    return [objeto for objeto in sesion.agregados if isinstance(objeto, modelo)]


def _afirmar_sin_efectos(sesion, doble):
    """La guarda corre ANTES de la base y de MP: ni filas, ni INSERT, ni llamadas.

    No nace ninguna fila (ni `Suscripcion`, ni `SolicitudPlan`, ni `Pago`) en ese
    box y el SDK de Mercado Pago no recibe nada: ni un `POST /preapproval` ni un
    `GET` de una suscripción anterior.
    """
    assert _filas_de(sesion, Suscripcion) == []
    assert _filas_de(sesion, SolicitudPlan) == []
    assert _filas_de(sesion, Pago) == []
    assert sesion.agregados == []
    assert sesion.commits == 0, "la guarda corre antes de cualquier INSERT"
    assert sesion.eliminados == [], "sin fila creada no hay nada que borrar"
    assert doble.payloads == [], "no se crea ningún `preapproval` en MP"
    assert doble.leidos == [], "ni se relee uno anterior"


def _afirmar_apagada(sesion, doble, error):
    """Contrato completo de la guarda: 503 con `MENSAJE_RECURRENTE_APAGADA` + nada."""
    assert error.value.status_code == 503
    assert error.value.detalle == suscripciones_mp.MENSAJE_RECURRENTE_APAGADA
    _afirmar_sin_efectos(sesion, doble)


# ── 1. Lo que se le manda a MP (`crear_preapproval` directo: sin la bandera) ─
def test_crear_preapproval_manda_la_referencia_el_correo_y_el_monto(pasarela):
    """`POST /preapproval` con lo que pide la referencia de Suscripciones de MP.

    El alta está apagada por la bandera, así que el payload se verifica llamando
    `mp.crear_preapproval` DIRECTO (no depende de la guarda). `external_reference`
    `sus:<id>` es el vínculo que usa el webhook cuando el aviso llega antes de
    guardar el `id`; `transaction_amount` es el precio del PLAN —la matrícula no se
    suma, porque MP cobra ese monto en cada renovación—.
    """
    preapproval_id, init_point = mp.crear_preapproval(
        suscripcion_id=ID_FILA, motivo="Plan Full", email="alumno@test.com",
        monto_clp=PRECIO, referencia=f"sus:{ID_FILA}")

    payload = pasarela.payloads[0]
    assert payload["reason"] == "Plan Full"
    assert payload["external_reference"] == f"sus:{ID_FILA}"
    assert payload["payer_email"] == "alumno@test.com"
    assert payload["status"] == "pending"
    assert payload["auto_recurring"] == {
        "frequency": 1, "frequency_type": "months",
        "transaction_amount": PRECIO, "currency_id": "CLP"}
    assert payload["back_url"].startswith(
        "https://app.test/alumno/solicitar-plan")
    # `notification_url` NO es un campo de `POST /preapproval`: la URL del webhook
    # se configura en el panel de MP.
    assert "notification_url" not in payload
    # La matrícula no viaja en NINGÚN campo del body (se cobra aparte, una vez).
    assert "matricula" not in json.dumps(payload, ensure_ascii=False).lower()

    assert preapproval_id == "pre-1"
    assert init_point == "https://mp/checkout"


def test_el_alta_apagada_responde_503_y_no_escribe_nada(pasarela):
    """El alta real (`crear_suscripcion_mp`) corta en la guarda: 503 y nada escrito.

    Con la bandera apagada no hay checkout recurrente: ni fila `pendiente`, ni
    `preapproval`. Es el caso que antes probaba el flujo feliz del alta.
    """
    sesion = _SesionFalsa(plan=_plan(), usuario=_alumno())

    with pytest.raises(suscripciones_mp.ErrorSuscripcion) as error:
        suscripciones_mp.crear_suscripcion_mp(sesion, current_user=ALUMNO,
                                             plan_id=3)

    _afirmar_apagada(sesion, pasarela, error)


def test_la_bandera_del_cobro_recurrente_esta_apagada():
    """La bandera sigue en `false`: este archivo NO la enciende (prohibido)."""
    assert settings.MP_SUSCRIPCION_RECURRENTE_HABILITADA is False
    assert suscripciones_mp.suscripcion_recurrente_habilitada() is False


@pytest.mark.parametrize("base", ["http://localhost:5173", ""])
def test_back_url_sin_https_se_omite(monkeypatch, pasarela, base):
    """MP exige https en `back_url`: con http se omite en vez de arriesgar un 400.

    Es una regla del payload (`crear_preapproval`), no del alta: se verifica
    llamándolo directo, así no depende de la bandera.
    """
    monkeypatch.setattr(settings, "MERCADOPAGO_BACK_URL_BASE", base, raising=False)
    monkeypatch.setattr(settings, "FRONTEND_URL", base, raising=False)

    mp.crear_preapproval(suscripcion_id=ID_FILA, motivo="Plan Full",
                         email="alumno@test.com", monto_clp=PRECIO,
                         referencia=f"sus:{ID_FILA}")

    payload = pasarela.payloads[0]
    assert "back_url" not in payload
    # Lo demás del contrato se manda igual: sin `back_url` no se pierde nada más.
    assert payload["external_reference"] == f"sus:{ID_FILA}"
    assert payload["auto_recurring"]["transaction_amount"] == PRECIO


def test_pasarela_apagada_no_llama_a_mp(monkeypatch, pasarela):
    """Sin pasarela (`MERCADOPAGO_HABILITADO=false`) no se toca el SDK de MP."""
    monkeypatch.setattr(settings, "MERCADOPAGO_HABILITADO", False, raising=False)

    with pytest.raises(mp.PagoOnlineNoDisponible):
        mp.crear_preapproval(suscripcion_id=ID_FILA, motivo="Plan Full",
                             email="alumno@test.com", monto_clp=PRECIO,
                             referencia=f"sus:{ID_FILA}")

    assert pasarela.payloads == []


def test_plan_de_otro_box_tambien_es_503(pasarela):
    """La guarda corre antes de buscar el plan: un plan ajeno no cambia la respuesta.

    Con la bandera encendida esto era 404 "Plan no encontrado"; apagada, el alta ni
    mira la base (y no puede filtrar qué planes existen en el box). El 404 vuelve a
    ser alcanzable cuando el negocio encienda la bandera.
    """
    sesion = _SesionFalsa(plan=None, usuario=_alumno())

    with pytest.raises(suscripciones_mp.ErrorSuscripcion) as error:
        suscripciones_mp.crear_suscripcion_mp(sesion, current_user=ALUMNO,
                                             plan_id=3)

    _afirmar_apagada(sesion, pasarela, error)


def test_plan_sin_precio_tambien_es_503(pasarela):
    """Plan gratis (`precio_clp=0`): antes era 400, ahora la guarda gana con 503."""
    sesion = _SesionFalsa(plan=_plan(precio_clp=0), usuario=_alumno())

    with pytest.raises(suscripciones_mp.ErrorSuscripcion) as error:
        suscripciones_mp.crear_suscripcion_mp(sesion, current_user=ALUMNO,
                                             plan_id=3)

    _afirmar_apagada(sesion, pasarela, error)


def test_sin_correo_tambien_es_503(pasarela):
    """Sin `payer_email` válido: antes era 400, ahora la guarda gana con 503.

    `payer_email` es obligatorio en `POST /preapproval`, pero con la bandera apagada
    el alta ni llega a leer el correo del alumno.
    """
    sesion = _SesionFalsa(plan=_plan(), usuario=_alumno(correo=""))

    with pytest.raises(suscripciones_mp.ErrorSuscripcion) as error:
        suscripciones_mp.crear_suscripcion_mp(sesion, current_user=ALUMNO,
                                             plan_id=3)

    _afirmar_apagada(sesion, pasarela, error)



# ── 2. La guarda gana a cualquier atajo del alta ────────────────────────────
def test_un_preapproval_pendiente_no_se_reusa(pasarela):
    """Con la bandera apagada ni siquiera se RELEE el preapproval anterior.

    Con la bandera encendida este caso devolvía el checkout pendiente que ya
    existía (dos clics, una sola autorización). Apagada, la guarda corta antes de
    mirar la suscripción previa: 503, sin `GET /preapproval` y sin filas nuevas.
    """
    previa = _suscripcion(preapproval_id="pre-viejo")
    sesion = _SesionFalsa(plan=_plan(), usuario=_alumno(), previa=previa)

    with pytest.raises(suscripciones_mp.ErrorSuscripcion) as error:
        suscripciones_mp.crear_suscripcion_mp(sesion, current_user=ALUMNO,
                                             plan_id=3)

    _afirmar_apagada(sesion, pasarela, error)


def test_un_preapproval_autorizado_tambien_es_503(monkeypatch, pasarela):
    """Antes era 409 "ya está activo"; apagada, la guarda responde 503 igual."""
    doble = _con_sdk(monkeypatch, _PreapprovalMP(actual={
        "status": 200,
        "response": {"id": "pre-viejo", "status": "authorized"}}))
    previa = _suscripcion(estado=EstadoSuscripcion.activo,
                          preapproval_id="pre-viejo")
    sesion = _SesionFalsa(plan=_plan(), usuario=_alumno(), previa=previa)

    with pytest.raises(suscripciones_mp.ErrorSuscripcion) as error:
        suscripciones_mp.crear_suscripcion_mp(sesion, current_user=ALUMNO,
                                             plan_id=3)

    _afirmar_apagada(sesion, doble, error)


def test_un_preapproval_cancelado_tambien_es_503(monkeypatch, pasarela):
    """Antes emitía uno nuevo (la anterior ya no cobraba); apagada, no emite nada."""
    doble = _con_sdk(monkeypatch, _PreapprovalMP(actual={
        "status": 200,
        "response": {"id": "pre-viejo", "status": "cancelled"}}))
    previa = _suscripcion(estado=EstadoSuscripcion.inactiva,
                          preapproval_id="pre-viejo")
    sesion = _SesionFalsa(plan=_plan(), usuario=_alumno(), previa=previa)

    with pytest.raises(suscripciones_mp.ErrorSuscripcion) as error:
        suscripciones_mp.crear_suscripcion_mp(sesion, current_user=ALUMNO,
                                             plan_id=3)

    _afirmar_apagada(sesion, doble, error)


def test_si_no_se_puede_leer_la_anterior_tambien_es_503(monkeypatch, pasarela):
    """Antes era 503 "no verificable" (fail-closed); apagada, ni se intenta leer."""
    doble = _con_sdk(monkeypatch,
                     _PreapprovalMP(error_get=RuntimeError("timeout")))
    sesion = _SesionFalsa(plan=_plan(), usuario=_alumno(),
                          previa=_suscripcion(preapproval_id="pre-viejo"))

    with pytest.raises(suscripciones_mp.ErrorSuscripcion) as error:
        suscripciones_mp.crear_suscripcion_mp(sesion, current_user=ALUMNO,
                                             plan_id=3)

    _afirmar_apagada(sesion, doble, error)


# ── 3. Lo mismo cuando MP o la base fallarían (nunca se llega) ──────────────
def test_mp_caido_no_llega_a_llamarse(monkeypatch, pasarela):
    """Con MP roto el alta responde el 503 de la bandera: no se intenta crear nada.

    Es el contrato que queda del viejo "si MP falla, la fila pendiente se borra":
    sin fila creada no hay nada que borrar.
    """
    doble = _con_sdk(monkeypatch,
                     _PreapprovalMP(error_create=RuntimeError("boom")))
    sesion = _SesionFalsa(plan=_plan(), usuario=_alumno())

    with pytest.raises(suscripciones_mp.ErrorSuscripcion) as error:
        suscripciones_mp.crear_suscripcion_mp(sesion, current_user=ALUMNO,
                                             plan_id=3)

    _afirmar_apagada(sesion, doble, error)


def test_sin_init_point_no_llega_a_mp(monkeypatch, pasarela):
    """MP respondería sin `init_point`: apagada, el alta ni pregunta."""
    doble = _con_sdk(monkeypatch, _PreapprovalMP(creado={
        "status": 201, "response": {"id": "pre-9", "status": "pending"}}))
    sesion = _SesionFalsa(plan=_plan(), usuario=_alumno())

    with pytest.raises(suscripciones_mp.ErrorSuscripcion) as error:
        suscripciones_mp.crear_suscripcion_mp(sesion, current_user=ALUMNO,
                                             plan_id=3)

    _afirmar_apagada(sesion, doble, error)


def test_crear_preapproval_sin_init_point_es_error_de_mp(monkeypatch, pasarela):
    """`crear_preapproval` (llamado directo) exige `init_point`: sin él, error de MP.

    Es la parte del viejo "sin init_point también se borra" que NO depende del alta.
    """
    doble = _con_sdk(monkeypatch, _PreapprovalMP(creado={
        "status": 201, "response": {"id": "pre-9", "status": "pending"}}))

    with pytest.raises(mp.ErrorMercadoPago):
        mp.crear_preapproval(suscripcion_id=ID_FILA, motivo="Plan Full",
                             email="alumno@test.com", monto_clp=PRECIO,
                             referencia=f"sus:{ID_FILA}")

    assert len(doble.payloads) == 1, "se intentó crear en MP"


def test_crear_preapproval_traduce_la_caida_de_mp(monkeypatch, pasarela):
    """Si el SDK explota, `crear_preapproval` levanta `ErrorMercadoPago` (no un 500)."""
    _con_sdk(monkeypatch, _PreapprovalMP(error_create=RuntimeError("boom")))

    with pytest.raises(mp.ErrorMercadoPago):
        mp.crear_preapproval(suscripcion_id=ID_FILA, motivo="Plan Full",
                             email="alumno@test.com", monto_clp=PRECIO,
                             referencia=f"sus:{ID_FILA}")



# ── 4. El resolver: id guardado -> referencia -> correo ─────────────────────
def test_el_resolver_prioriza_el_id_guardado():
    fila = _suscripcion(preapproval_id="pre-1")
    sesion = _SesionSecuencial(suscripcion=[fila])

    encontrada, via = suscripciones_mp.buscar_suscripcion(
        sesion, {"id": "pre-1", "external_reference": "sus:999",
                 "payer_email": "otro@test.com"})

    assert encontrada is fila
    assert via == suscripciones_mp.VIA_PREAPPROVAL


def test_el_resolver_usa_la_referencia_si_no_hay_id_guardado():
    """El aviso puede llegar antes de que se guarde el `mp_preapproval_id`."""
    fila = _suscripcion()
    sesion = _SesionSecuencial(suscripcion=[None, fila])

    encontrada, via = suscripciones_mp.buscar_suscripcion(
        sesion, {"id": "pre-nuevo", "external_reference": "sus:77",
                 "payer_email": "otro@test.com"})

    assert encontrada is fila
    assert via == suscripciones_mp.VIA_REFERENCIA


@pytest.mark.skip(
    reason="Producción YA no resuelve por `payer_email`: `buscar_suscripcion` sólo "
           "mira el id de MP y la `external_reference` (suscripciones_mp.py:368-394, "
           "'el correo no identifica una suscripción ni un box') y la constante "
           "`VIA_CORREO` se eliminó del servicio. Este test afirma el orden viejo "
           "id -> referencia -> correo, que se quitó a propósito. El caso 'sin "
           "coincidencia no se inventa una suscripción' sigue cubierto por "
           "`test_sin_ningun_dato_no_inventa_una_suscripcion`.")
def test_el_correo_es_el_ultimo_recurso():
    fila = _suscripcion()
    sesion = _SesionSecuencial(suscripcion=[None, fila], usuario=[_alumno()])

    encontrada, via = suscripciones_mp.buscar_suscripcion(
        sesion, {"id": "pre-nuevo", "external_reference": "otro:9",
                 "payer_email": "alumno@test.com"})

    assert encontrada is fila
    assert via == suscripciones_mp.VIA_CORREO


def test_sin_ningun_dato_no_inventa_una_suscripcion():
    sesion = _SesionSecuencial(suscripcion=[None], usuario=[None])

    encontrada, via = suscripciones_mp.buscar_suscripcion(
        sesion, {"id": "pre-x", "payer_email": "nadie@test.com"})

    assert (encontrada, via) == (None, None)


def test_un_preapproval_nuevo_se_vincula_por_la_referencia_y_abre_el_periodo():
    """El caso del bug: la fila no tenía id de MP y el correo no coincidía."""
    fila = _suscripcion(dias=10)  # pendiente, sin `mp_preapproval_id`
    sesion = _SesionSecuencial(suscripcion=[None, fila], plan=[_plan()])

    resultado = suscripciones_mp.procesar_preapproval(sesion, {
        "id": "pre-nuevo", "status": "authorized",
        "external_reference": "sus:77", "payer_email": "otro@correo.com"})

    assert resultado == suscripciones_mp.RESULTADO_ACTUALIZADA
    assert fila.mp_preapproval_id == "pre-nuevo", "el vínculo queda guardado"
    assert fila.estado is EstadoSuscripcion.activo
    assert fila.mp_estado == "authorized"
    # El periodo arranca al autorizar, no cuando se abrió el checkout.
    assert fila.fecha_inicio > datetime.now(timezone.utc) - timedelta(days=1)
    assert fila.fecha_expiracion == fin_de_plan_chile(fila.fecha_inicio, 30)
    assert sesion.commits == 1


# ── 5. El contrato de `POST /pagos/suscripcion` ─────────────────────────────
def _app(sesion):
    """App mínima: sólo el router de pagos, con base y guard sustituidos."""
    app = FastAPI()
    app.state.limiter = limiter
    app.include_router(api_pagos.router, prefix="/pagos")
    app.dependency_overrides[get_db] = lambda: sesion
    app.dependency_overrides[require_full_access] = lambda: dict(ALUMNO)
    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize("pasarela_encendida", [True, False])
def test_el_endpoint_responde_503_con_el_mensaje_de_la_bandera(
        monkeypatch, pasarela, pasarela_encendida):
    """`POST /pagos/suscripcion` → 503 `{"detail": MENSAJE_RECURRENTE_APAGADA}`.

    Con la bandera encendida este endpoint devolvía 200 con el `init_point`. Ahora
    la guarda responde 503 y no escribe nada. Da igual si la pasarela de MP está
    apagada (`MERCADOPAGO_HABILITADO=false`): la bandera del cobro automático se
    evalúa ANTES, así que el mensaje es el mismo (no el de "paga por transferencia").
    """
    if not pasarela_encendida:
        monkeypatch.setattr(settings, "MERCADOPAGO_HABILITADO", False,
                            raising=False)
    sesion = _SesionFalsa(plan=_plan(), usuario=_alumno())

    respuesta = _app(sesion).post("/pagos/suscripcion", json={"plan_id": 3})

    assert respuesta.status_code == 503, respuesta.text
    assert respuesta.json() == {
        "detail": suscripciones_mp.MENSAJE_RECURRENTE_APAGADA}
    _afirmar_sin_efectos(sesion, pasarela)


def test_el_endpoint_con_un_alta_previa_en_proceso_tambien_es_503(pasarela):
    """Antes era 409 "en proceso" (índice 082); apagada, el endpoint responde 503."""
    sesion = _SesionCarrera(plan=_plan(), usuario=_alumno(),
                            pendientes=[_suscripcion()])

    respuesta = _app(sesion).post("/pagos/suscripcion", json={"plan_id": 3})

    assert respuesta.status_code == 503, respuesta.text
    assert respuesta.json() == {
        "detail": suscripciones_mp.MENSAJE_RECURRENTE_APAGADA}
    _afirmar_sin_efectos(sesion, pasarela)
    assert len(sesion.pendientes) == 1, "la fila previa queda como estaba"
    assert sesion.commits == 0


# ── 6. La carrera del alta (índice parcial de la migración 082) ─────────────
def test_dos_altas_simultaneas_no_llegan_a_mp(pasarela):
    """Dos altas del MISMO alumno+plan: las dos cortan en la guarda, cero llamadas.

    Con la bandera encendida este era el test del índice único 082 (una sola fila
    `pendiente` y un solo `preapproval`). Apagada no hay carrera posible: la guarda
    corta antes del INSERT, así que no se toca ni el índice (ni `rollback`, ni
    `duplicados`).
    """
    sesion = _SesionCarrera(plan=_plan(), usuario=_alumno())

    errores = []
    for _ in range(2):
        with pytest.raises(suscripciones_mp.ErrorSuscripcion) as error:
            suscripciones_mp.crear_suscripcion_mp(sesion, current_user=ALUMNO,
                                                  plan_id=3)
        errores.append(error)

    for error in errores:
        _afirmar_apagada(sesion, pasarela, error)
    assert sesion.duplicados == 0 and sesion.rollbacks == 0
    assert sesion.pendientes == [], "no nació ninguna fila `pendiente`"


def test_el_alta_normal_tampoco_escribe_nada(pasarela):
    """Sin competencia, el alta corta igual en la guarda: ni fila ni `preapproval`."""
    sesion = _SesionCarrera(plan=_plan(), usuario=_alumno())

    with pytest.raises(suscripciones_mp.ErrorSuscripcion) as error:
        suscripciones_mp.crear_suscripcion_mp(sesion, current_user=ALUMNO,
                                             plan_id=3)

    _afirmar_apagada(sesion, pasarela, error)
    assert sesion.duplicados == 0 and sesion.rollbacks == 0


def test_un_integrity_error_ajeno_no_llega_a_ocurrir(pasarela):
    """Con la bandera apagada no hay INSERT: ningún `IntegrityError` sube.

    Antes este test cuidaba que SÓLO la violación del índice 082 se tradujera a 409
    (el resto subía). Ahora el `commit` ni se ejecuta —la guarda corta antes—, así
    que el error de la base no aparece. La traducción del índice sigue cubierta por
    `test_la_violacion_del_indice_se_reconoce_por_su_nombre`.
    """
    class _SesionRota(_SesionCarrera):
        def commit(self):
            self.commits += 1
            raise IntegrityError(
                "INSERT INTO suscripciones ...", {},
                Exception("insert or update violates foreign key constraint"))

    sesion = _SesionRota(plan=_plan(), usuario=_alumno())

    with pytest.raises(suscripciones_mp.ErrorSuscripcion) as error:
        suscripciones_mp.crear_suscripcion_mp(sesion, current_user=ALUMNO,
                                             plan_id=3)

    _afirmar_apagada(sesion, pasarela, error)


def test_la_violacion_del_indice_se_reconoce_por_su_nombre():
    error = IntegrityError(
        "INSERT INTO suscripciones ...", {},
        Exception("duplicate key value violates unique constraint "
                  f'"{NOMBRE_INDICE_PENDIENTE_UNICA}"'))

    assert es_suscripcion_pendiente_duplicada(error) is True
    assert es_suscripcion_pendiente_duplicada(IntegrityError(
        "INSERT INTO suscripciones ...", {},
        Exception("insert or update violates foreign key constraint"))) is False


# ── 7. Modelo y migración 082: el mismo índice, una sola cabeza ─────────────
VERSIONES = BACKEND / "alembic" / "versions"
MIGRACION_082 = "082_suscripcion_pendiente_unica"


def _modulo_migracion(nombre: str):
    ruta = VERSIONES / f"{nombre}.py"
    spec = importlib.util.spec_from_file_location(nombre, ruta)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def _indice_del_modelo():
    for indice in Suscripcion.__table__.indexes:
        if indice.name == NOMBRE_INDICE_PENDIENTE_UNICA:
            return indice
    raise AssertionError("el modelo no declara el índice único de pendientes")


def test_el_modelo_y_la_migracion_082_declaran_el_mismo_indice():
    """Si divergen, `create_all` (TEST) y las migraciones (PROD) no coinciden."""
    migracion = _modulo_migracion(MIGRACION_082)
    indice = _indice_del_modelo()

    assert migracion.TABLA == Suscripcion.__tablename__ == "suscripciones"
    assert migracion.INDICE == indice.name == NOMBRE_INDICE_PENDIENTE_UNICA
    assert indice.unique is True
    assert [c.name for c in indice.columns] == ["usuario_id", "plan_id"]
    predicado = indice.dialect_options["postgresql"]["where"].text
    assert predicado == migracion.PREDICADO == PREDICADO_PENDIENTE
    assert predicado == "estado = 'pendiente'"


def test_la_082_es_la_unica_cabeza_sobre_la_081():
    migracion = _modulo_migracion(MIGRACION_082)
    assert migracion.revision == MIGRACION_082
    assert migracion.down_revision == "081_wod_resultados"
    assert len(migracion.revision) <= 32, \
        "alembic_version.version_num es VARCHAR(32)"

    hijas = [ruta.stem for ruta in VERSIONES.glob("*.py")
             if re.search(r"down_revision[^=]*=\s*['\"]081_wod_resultados['\"]",
                          ruta.read_text(encoding="utf-8-sig", errors="ignore"))]
    assert hijas == [MIGRACION_082], f"cabezas sobre 081_wod_resultados: {hijas}"


def test_el_downgrade_de_la_082_dropea_el_mismo_indice():
    fuente = (VERSIONES / f"{MIGRACION_082}.py").read_text(
        encoding="utf-8-sig", errors="ignore")

    assert "op.drop_index(INDICE, table_name=TABLA)" in fuente
    assert 'op.create_index(INDICE, TABLA, ["usuario_id", "plan_id"]' in fuente
    assert "unique=True" in fuente
    assert "postgresql_where=sa.text(PREDICADO)" in fuente

