"""El cobro mensual recurrente es el PRECIO DEL PLAN, sin matrícula — ruta de COLA.

CONTEXTO (por qué este archivo existe)
--------------------------------------
El cobro recurrente se arma en UN solo lugar: `mercadopago_cliente.crear_preapproval`,
que manda `auto_recurring.transaction_amount`. El monto se calcula en
`suscripciones_mp.crear_suscripcion_mp` (`monto_clp(plan.precio_clp)`), y la
MATRÍCULA NO se suma: el `preapproval` cobra ese `transaction_amount` TODOS los
meses, así que sumarla la cobraría en cada renovación (decisión 2026-11-17, D6).

La ruta de COLA (`_encolar_recurrente` + `aprobacion_planes.activar_planes_en_cola`)
**no vuelve a mandar ningún monto a Mercado Pago**: el `preapproval` ya existía
(se creó en el alta) y la cola sólo traspasa su `mp_preapproval_id` a la fila que
activa. Lo que sí escribe la cola son los PRECIOS de la `SolicitudPlan`, que es la
plata que se cobra: tienen que ser el precio del plan y NO precio + matrícula.

QUÉ FIJA ESTE ARCHIVO (aislado: sin base, sin red y sin Mercado Pago real)
  1. la COLA registra el precio del plan (50.000) y NO 50.000 + 20.000;
  2. la COLA no envía ningún monto a MP (el SDK está espiado y no se llama);
  3. el body que SÍ viaja a MP (`crear_preapproval`) lleva 50.000 y no 70.000, y
     no tiene ningún campo de matrícula.

La bandera `MP_SUSCRIPCION_RECURRENTE_HABILITADA` NO se toca: este archivo no pasa
`crear_suscripcion_mp` (el alta directa, que está apagada), sino la cola y el armado
del body del `preapproval`.

Correr (aislado, sin servidor ni suite completa):
    cd backend && py -3.12 -m pytest tests/test_cola_monto_recurrente_sin_matricula.py -q --noconftest
"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.config import settings                        # noqa: E402
from app.models.candidato_boxmagic import CandidatoBoxmagic  # noqa: E402
from app.models.plan import Plan                            # noqa: E402
from app.models.solicitud_plan import SolicitudPlan          # noqa: E402
from app.models.suscripcion import (                         # noqa: E402
    EstadoSuscripcion, Suscripcion,
)
from app.models.tenant import Tenant                         # noqa: E402
from app.models.usuario import Usuario                       # noqa: E402
from app.services import aprobacion_planes                   # noqa: E402
from app.services import mercadopago_cliente as mp           # noqa: E402
from app.services import suscripciones_mp                    # noqa: E402

TENANT_ID = 1
ALUMNO_ID = 55
PLAN_ID = 3
PRECIO_PLAN = 50000        # lo que cuesta el plan mensual
MATRICULA = 20000          # lo que el box cobra por matrícula: NO va en el recurrente
PRECIO_CON_MATRICULA = PRECIO_PLAN + MATRICULA     # 70000: el número PROHIBIDO
TOKEN_MP = "token-de-prueba-cola-monto"


# ── Dobles (sin base y sin red) ─────────────────────────────────────────────
class _QueryFalsa:
    """`filter(...).order_by(...).first()/all()` sobre una lista en memoria."""

    def __init__(self, filas):
        self._filas = list(filas)

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def join(self, *args, **kwargs):
        return self

    def with_for_update(self):
        return self

    def populate_existing(self):
        return self

    def first(self):
        return self._filas[0] if self._filas else None

    def all(self):
        return list(self._filas)


class _SesionFalsa:
    """Sesión de mentira que responde por entidad (misma forma que usan los servicios).

    `membresia_pagada` = el alumno ya tiene un plan PAGADO (por eso cae en la cola y
    la matrícula no aplica). Se distingue `query(Suscripcion.id)` (la que usa
    `matricula_service.alumno_es_nuevo`, con join) de `query(Suscripcion)` (la que
    usa el cierre de planes / el traspaso del preapproval).
    """

    def __init__(self, *, plan, usuario, tenant, solicitud=None):
        self.plan = plan
        self.usuario = usuario
        self.tenant = tenant
        self.solicitud = solicitud
        self.agregadas = []
        self._next_id = 900
        self.commits = 0

    def query(self, modelo):
        entidad = getattr(modelo, "class_", modelo)
        if entidad is SolicitudPlan:
            return _QueryFalsa([self.solicitud] if self.solicitud else [])
        if entidad is Plan:
            return _QueryFalsa([self.plan])
        if entidad is Usuario:
            return _QueryFalsa([self.usuario])
        if entidad is Tenant:
            return _QueryFalsa([self.tenant])
        if entidad is CandidatoBoxmagic:
            return _QueryFalsa([])          # el alumno no salió del padrón BoxMagic
        if entidad is Suscripcion:
            # `query(Suscripcion.id)` (join) = membresía pagada histórica: SÍ.
            # `query(Suscripcion)` = ancla/planes activos: ninguno.
            return _QueryFalsa([object()] if modelo is not Suscripcion else [])
        return _QueryFalsa([])

    def add(self, obj):
        if getattr(obj, "id", None) is None:
            self._next_id += 1
            obj.id = self._next_id
        self.agregadas.append(obj)

    def flush(self):
        pass

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass


class _PreapprovalFalso:
    """`sdk.preapproval()`: guarda el body que se manda a MP (`POST /preapproval`)."""

    def __init__(self):
        self.payloads = []

    def create(self, datos, request_options=None):
        self.payloads.append(datos)
        return {"status": 201,
                "response": {"id": "pre-nuevo", "status": "pending",
                             "init_point": "https://mp/checkout"}}


class _SDKFalso:
    def __init__(self, preapproval):
        self._preapproval = preapproval

    def preapproval(self):
        return self._preapproval


# ── Fixtures propias (sin base ni red) ──────────────────────────────────────
@pytest.fixture
def plan_mensual():
    """Plan mensual de 50.000: `duracion_dias == 30` es lo que el código llama mensual."""
    return Plan(id=PLAN_ID, tenant_id=TENANT_ID, nombre="Plan Mensual",
                creditos=12, es_ilimitado=False, es_comercial=True,
                precio_clp=PRECIO_PLAN, duracion_dias=30, activo=True)


@pytest.fixture
def alumno():
    """Alumno SIN correo: no se dispara ningún email desde el flujo (aislamiento)."""
    return Usuario(id=ALUMNO_ID, tenant_id=TENANT_ID, correo=None, rol="alumno",
                   nombre="Alumno")


@pytest.fixture
def box_con_matricula():
    """Box con matrícula ACTIVA de 20.000: el caso que NO tiene que sumarse."""
    return Tenant(id=TENANT_ID, nombre="Box", subdomain="box",
                  public_id="00000000-0000-0000-0000-000000000001",
                  activo=True, matricula_activa=True,
                  matricula_monto_clp=MATRICULA,
                  matricula_activada_en=datetime.now(timezone.utc))


@pytest.fixture
def suscripcion_pendiente():
    """Fila-ancla del preapproval: es la `Suscripcion` que el aviso de MP dejó."""
    inicio = datetime.now(timezone.utc) - timedelta(days=5)
    return Suscripcion(
        id=77, tenant_id=TENANT_ID, usuario_id=ALUMNO_ID, plan_id=PLAN_ID,
        estado=EstadoSuscripcion.pendiente, mp_preapproval_id="pre-1",
        creditos_totales=12, creditos_disponibles=12,
        fecha_inicio=inicio, fecha_expiracion=inicio + timedelta(days=30))


# ── 1. La COLA registra el precio del plan, NO precio + matrícula ────────────
def test_la_cola_registra_el_precio_del_plan_y_no_la_matricula(
        plan_mensual, alumno, box_con_matricula, suscripcion_pendiente):
    """`_encolar_recurrente` escribe los precios que se van a cobrar: 50.000, no 70.000.

    El plan en cola es el que se activa cuando termina el actual, y su
    `precio_final_clp`/`precio_clp_snapshot` son la plata del recurrente. La matrícula
    vive en su propio snapshot (`matricula_clp_snapshot`) y NUNCA se suma al precio.
    """
    sesion = _SesionFalsa(plan=plan_mensual, usuario=alumno,
                          tenant=box_con_matricula)

    # Guarda: la matrícula SÍ está activa y vale 20.000 en este box. Si el flujo la
    # sumara, el número sería 70.000.
    assert suscripciones_mp.matricula_service.monto_vigente(sesion, TENANT_ID) == MATRICULA

    solicitud_id = suscripciones_mp._encolar_recurrente(sesion, suscripcion_pendiente)

    solicitud = next(o for o in sesion.agregadas if isinstance(o, SolicitudPlan))
    assert solicitud_id == solicitud.id
    assert solicitud.estado == "en_cola"
    assert solicitud.precio_clp_snapshot == PRECIO_PLAN
    assert solicitud.precio_final_clp == PRECIO_PLAN, \
        "el precio del plan en cola tiene que ser el del plan (50.000)"
    assert solicitud.precio_final_clp != PRECIO_CON_MATRICULA, \
        "50.000 + 20.000 = 70.000: la matrícula NO se suma al cobro recurrente"
    assert solicitud.matricula_clp_snapshot is None, \
        ("la matrícula no se cobra en el recurrente: si esta rama cambiara, el "
         "snapshot tiene que seguir separado del precio")


# ── 2. La COLA no manda ningún monto a Mercado Pago ─────────────────────────
def test_la_cola_no_envia_ningun_monto_a_mercado_pago(
        monkeypatch, plan_mensual, alumno, box_con_matricula):
    """Activar el plan en cola NO crea ni cobra nada en MP: no hay monto que sumar.

    El `preapproval` ya se creó en el alta (con el precio del plan) y la cola sólo
    traspasa su `mp_preapproval_id`. Este test fija eso: si algún día la activación
    empezara a mandar un `transaction_amount`, acá se cae.
    """
    llamadas = []

    def _espia(nombre):
        def _falso(*args, **kwargs):
            llamadas.append((nombre, dict(kwargs)))
            return {"id": "pre-x", "init_point": "https://mp/x"}
        return _falso

    monkeypatch.setattr(mp, "crear_preapproval", _espia("crear_preapproval"))
    monkeypatch.setattr(mp, "crear_preferencia", _espia("crear_preferencia"))
    # El plan actual ya no es usable (sin clases): la cola se activa.
    monkeypatch.setattr(aprobacion_planes, "_plan_vigente_usable",
                        lambda db, tenant_id, alumno_id: None)

    cola = SolicitudPlan(
        id=400, tenant_id=TENANT_ID, alumno_id=ALUMNO_ID, plan_id=PLAN_ID,
        estado="en_cola", origen_pago=aprobacion_planes.ORIGEN_MERCADOPAGO,
        precio_clp_snapshot=PRECIO_PLAN, precio_final_clp=PRECIO_PLAN,
        matricula_clp_snapshot=None)
    sesion = _SesionFalsa(plan=plan_mensual, usuario=alumno,
                          tenant=box_con_matricula, solicitud=cola)

    creadas = aprobacion_planes.activar_planes_en_cola(sesion)

    assert len(creadas) == 1
    nueva = next(o for o in sesion.agregadas if isinstance(o, Suscripcion))
    assert nueva.estado == EstadoSuscripcion.activo
    assert nueva.creditos_totales == 12
    assert cola.estado == "approved"

    assert llamadas == [], \
        f"la cola no manda ningún monto a MP (se llamó {llamadas!r})"
    for _, kwargs in llamadas:
        assert "monto_clp" not in kwargs or kwargs["monto_clp"] != PRECIO_CON_MATRICULA


# ── 3. El body que MP cobra todos los meses: 50.000, no 70.000 ───────────────
def test_el_preapproval_que_mp_cobra_cada_mes_lleva_el_precio_del_plan(
        monkeypatch, plan_mensual):
    """`crear_preapproval` es el ÚNICO punto donde MP recibe el monto mensual.

    Se arma con el precio del plan (`monto_clp(plan.precio_clp)`, igual que en
    `crear_suscripcion_mp`) y el body NO puede llevar la matrícula: ese
    `transaction_amount` se cobra en CADA renovación.
    """
    monkeypatch.setattr(settings, "MERCADOPAGO_HABILITADO", True, raising=False)
    monkeypatch.setattr(settings, "MERCADOPAGO_ACCESS_TOKEN", TOKEN_MP, raising=False)
    monkeypatch.setattr(settings, "MERCADOPAGO_MODO", "test", raising=False)
    doble = _PreapprovalFalso()
    monkeypatch.setitem(mp._SDK_CACHE, TOKEN_MP, _SDKFalso(doble))

    monto_recurrente = suscripciones_mp.monto_clp(plan_mensual.precio_clp)
    mp.crear_preapproval(suscripcion_id=77, motivo=plan_mensual.nombre,
                         email="alumno@test.com", monto_clp=monto_recurrente,
                         referencia="sus:77")

    payload = doble.payloads[0]
    assert payload["auto_recurring"]["transaction_amount"] == PRECIO_PLAN
    assert payload["auto_recurring"]["transaction_amount"] != PRECIO_CON_MATRICULA
    assert payload["auto_recurring"]["frequency"] == 1
    assert payload["auto_recurring"]["frequency_type"] == "months"
    # Ni la matrícula ni el total inflado viajan a MP en ningún campo del body.
    cuerpo = json.dumps(payload, ensure_ascii=False).lower()
    assert "matricula" not in cuerpo
    assert str(PRECIO_CON_MATRICULA) not in json.dumps(payload)
