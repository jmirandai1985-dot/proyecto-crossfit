"""Guardas del ALTA recurrente (hallazgo #11) — sin base y sin red.

Dos reglas nuevas de `crear_suscripcion_mp`, ANTES de crear la fila `pendiente` o
el checkout de Mercado Pago:

  * **D5 — `requiere_compra_previa`**: el cobro automático sólo se inicia si el
    alumno ya tiene AL MENOS una compra aprobada (un pago `pagos.estado='aprobado'`
    o una membresía de un plan PAGADO en el historial). Si no, 409.
  * **`solo_planes_mensuales`**: el `preapproval` de MP cobra
    `frequency=1 / frequency_type=months`, así que sólo entran los planes de
    `duracion_dias == 30` (la ÚNICA representación de la duración: no hay
    `es_mensual` ni periodicidad en el esquema). Trimestral/semestral/anual
    quedan para el pago normal ⇒ 409.

Se verifica también que el `motivo` viaja en `ErrorSuscripcion.motivo` (el endpoint
sigue devolviendo `detail`, sin cambiar el contrato HTTP) y que con compra previa +
plan mensual el alta SIGUE (llega a crear el `preapproval`).

Sin base: la sesión es un doble (`_SesionFalsa`) que responde por entidad, y
`mp.crear_preapproval` está mockeado (el SDK nunca se toca).

Correr (aislado, sin servidor ni suite completa):
    cd backend && py -3.12 -m pytest tests/test_suscripcion_mp_guardas_alta.py -q --noconftest
"""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.config import settings                        # noqa: E402
from app.models.pago import Pago                            # noqa: E402
from app.models.plan import Plan                            # noqa: E402
from app.models.suscripcion import Suscripcion              # noqa: E402
from app.models.usuario import Usuario                      # noqa: E402
from app.services import mercadopago_cliente as mp          # noqa: E402
from app.services import suscripciones_mp                   # noqa: E402

TENANT = 1
ALUMNO = 55
PLAN_ID = 3
TOKEN_FALSO = "token-de-prueba-guardas"


class _Consulta:
    """Cadena `query(...).[join().|order_by()].filter(...).first()` de mentira.

    `resultado` es lo que devuelve una consulta SIMPLE; `resultado_join`, la que
    pasa por `.join(...)` (`matricula_service.alumno_es_nuevo` usa el join con
    `Plan`, así que el doble puede distinguir las dos consultas a `Suscripcion`).
    """

    def __init__(self, resultado=None, resultado_join=None):
        self._resultado = resultado
        self._resultado_join = resultado_join

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def join(self, *args, **kwargs):
        return _Consulta(self._resultado_join)

    def first(self):
        return self._resultado


class _SesionFalsa:
    """Responde por entidad: plan, usuario, pago aprobado y membresía histórica."""

    def __init__(self, *, plan, usuario, pago=None, membresia_pagada=False):
        self.plan = plan
        self.usuario = usuario
        self.pago = pago
        self.membresia_pagada = membresia_pagada
        self.agregados = []
        self.commits = 0

    def query(self, modelo):
        entidad = getattr(modelo, "class_", modelo)   # `Pago.id` -> Pago
        if entidad is Plan:
            return _Consulta(self.plan)
        if entidad is Usuario:
            return _Consulta(self.usuario)
        if entidad is Pago:
            return _Consulta(self.pago)
        if entidad is Suscripcion:
            fila = object() if self.membresia_pagada else None
            return _Consulta(None, fila)
        return _Consulta(None)

    def add(self, objeto):
        self.agregados.append(objeto)

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass


def _plan(*, duracion_dias=30, precio_clp=44000, nombre="Plan Mensual"):
    return SimpleNamespace(id=PLAN_ID, tenant_id=TENANT, nombre=nombre,
                           creditos=8, es_ilimitado=False,
                           precio_clp=precio_clp, duracion_dias=duracion_dias)


def _usuario(correo="alumna@test.com"):
    return SimpleNamespace(id=ALUMNO, tenant_id=TENANT, correo=correo,
                           nombre="Alumna Test")


def _pago_aprobado():
    return SimpleNamespace(id=9, estado="aprobado")


@pytest.fixture(autouse=True)
def _entorno(monkeypatch):
    """Bandera del recurrente encendida y pasarela configurada (sin SDK real)."""
    monkeypatch.setattr(settings, "MP_SUSCRIPCION_RECURRENTE_HABILITADA", True)
    monkeypatch.setattr(settings, "MERCADOPAGO_HABILITADO", True, raising=False)
    monkeypatch.setattr(settings, "MERCADOPAGO_ACCESS_TOKEN", TOKEN_FALSO,
                        raising=False)
    # Si el alta llega hasta acá, MP se mockea: nunca se toca el SDK.
    monkeypatch.setattr(
        mp, "crear_preapproval",
        lambda **kwargs: ("preap-nuevo", "https://mp.test/checkout"))


def _alta(db):
    return suscripciones_mp.crear_suscripcion_mp(
        db, current_user={"usuario_id": ALUMNO, "tenant_id": TENANT,
                          "rol": "alumno"}, plan_id=PLAN_ID)


# ── (a) D5: compra aprobada previa ──────────────────────────────────────────
def test_sin_compra_previa_es_409_requiere_compra_previa():
    sesion = _SesionFalsa(plan=_plan(), usuario=_usuario(), pago=None,
                          membresia_pagada=False)

    with pytest.raises(suscripciones_mp.ErrorSuscripcion) as error:
        _alta(sesion)

    assert error.value.status_code == 409
    assert error.value.motivo == "requiere_compra_previa"
    assert error.value.detalle == \
        suscripciones_mp.MENSAJE_REQUIERE_COMPRA_PREVIA
    # No nació ninguna fila ni se llamó a MP.
    assert sesion.agregados == [] and sesion.commits == 0


def test_un_pago_aprobado_previo_alcanza():
    """Con un pago `aprobado` + plan mensual el alta SIGUE (crea el preapproval)."""
    sesion = _SesionFalsa(plan=_plan(), usuario=_usuario(),
                          pago=_pago_aprobado())

    resultado = _alta(sesion)

    assert resultado["init_point"] == "https://mp.test/checkout"
    assert resultado["monto_clp"] == 44000
    assert resultado["estado"] == "pendiente"
    assert len(sesion.agregados) == 1
    assert isinstance(sesion.agregados[0], Suscripcion)


def test_una_membresia_pagada_en_el_historial_alcanza():
    """Sin pagos en `pagos`, una membresía de plan PAGADO también cuenta (D5)."""
    sesion = _SesionFalsa(plan=_plan(), usuario=_usuario(), pago=None,
                          membresia_pagada=True)

    resultado = _alta(sesion)

    assert resultado["init_point"] == "https://mp.test/checkout"
    assert len(sesion.agregados) == 1


# ── (b) sólo planes MENSUALES ───────────────────────────────────────────────
@pytest.mark.parametrize("dias", [90, 180, 365, 31, 29])
def test_un_plan_que_no_dura_30_dias_es_409_solo_planes_mensuales(dias):
    """La duración se mide con `duracion_dias`: mensual es EXACTAMENTE 30 días."""
    sesion = _SesionFalsa(plan=_plan(duracion_dias=dias),
                          usuario=_usuario(), pago=_pago_aprobado())

    with pytest.raises(suscripciones_mp.ErrorSuscripcion) as error:
        _alta(sesion)

    assert error.value.status_code == 409
    assert error.value.motivo == "solo_planes_mensuales"
    assert error.value.detalle == \
        suscripciones_mp.MENSAJE_SOLO_PLANES_MENSUALES
    assert sesion.agregados == [] and sesion.commits == 0


def test_la_guarda_de_compra_previa_corre_antes_que_la_de_plan():
    """Sin compra previa Y con plan trimestral manda `requiere_compra_previa`."""
    sesion = _SesionFalsa(plan=_plan(duracion_dias=90), usuario=_usuario(),
                          pago=None, membresia_pagada=False)

    with pytest.raises(suscripciones_mp.ErrorSuscripcion) as error:
        _alta(sesion)

    assert error.value.motivo == "requiere_compra_previa"


# ── Contrato de los helpers y del error ─────────────────────────────────────
@pytest.mark.parametrize("dias,esperado", [(30, True), (90, False),
                                           (180, False), (365, False),
                                           (31, False), (None, False)])
def test_es_plan_mensual(dias, esperado):
    assert suscripciones_mp._es_plan_mensual(
        SimpleNamespace(duracion_dias=dias)) is esperado


def test_los_dias_del_plan_mensual_son_los_del_modelo():
    """`DIAS_PLAN_MENSUAL` es el default de `planes.duracion_dias`."""
    assert suscripciones_mp.DIAS_PLAN_MENSUAL == 30
    assert Plan.__table__.c.duracion_dias.default.arg == 30


def test_el_error_sigue_siendo_compatible_sin_motivo():
    error = suscripciones_mp.ErrorSuscripcion("mensaje", 400)
    assert error.detalle == "mensaje" and error.status_code == 400
    assert error.motivo is None
