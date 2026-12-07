"""Los dos endpoints del ALUMNO para su cobro automático (pagos, hallazgo #29).

Contrato que fija este archivo (sin red y sin base de datos):

  1. `GET /pagos/mi-cobro-automatico` devuelve el cobro automático VIVO del alumno
     del token (`{suscripcion_id, estado, plan_nombre, monto_clp, puede_cancelar,
     ...}`) y **`None`** si no tiene;
  2. el STAFF (admin/coach/administrador) recibe **403** en los dos endpoints: el
     cobro automático es del ALUMNO (mismo guard que `POST /pagos/suscripcion`);
  3. un alumno NO puede cancelar la suscripción de OTRO alumno del box (**403**) y
     no se le pide nada a Mercado Pago;
  4. cancelación exitosa: se llama `mp.cancelar_preapproval` UNA vez con el id de la
     suscripción, se audita con `origen="alumno"` y se responde `{ok: True}`;
  5. sin cobro automático vivo ⇒ **404**; sin `mp_preapproval_id` ⇒ **409**;
  6. si MP falla (red/5xx o pasarela apagada) ⇒ 502/503 y la base queda SIN tocarse.

Mercado Pago se mockea SIEMPRE (`mp.cancelar_preapproval`) y `MP_SUSCRIPCION_
RECURRENTE_HABILITADA` no se toca.

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_mi_cobro_automatico.py -q --noconftest
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import pagos as api_pagos                          # noqa: E402
from app.models.plan import Plan                                   # noqa: E402
from app.models.suscripcion import Suscripcion                     # noqa: E402
from app.services import mercadopago_cliente as mp                 # noqa: E402

ALUMNO = {"usuario_id": 5, "tenant_id": 1, "rol": "alumno"}


class _SuscripcionFalsa:
    """Lo mínimo de `Suscripcion` que leen los endpoints."""

    def __init__(self, id_=10, tenant_id=1, usuario_id=5, plan_id=3,
                 estado="activo", mp_preapproval_id="preap-1",
                 mp_estado="authorized", dias=10):
        self.id = id_
        self.tenant_id = tenant_id
        self.usuario_id = usuario_id
        self.plan_id = plan_id
        self.estado = estado
        self.mp_preapproval_id = mp_preapproval_id
        self.mp_estado = mp_estado
        self.fecha_expiracion = datetime.now(timezone.utc) + timedelta(days=dias)


class _PlanFalso:
    nombre = "Mensual CrossFit"
    precio_clp = 44000


class _SesionFalsa:
    """`query(Modelo).filter(...).order_by(...).first()` sobre dos resultados fijos."""

    def __init__(self, suscripcion=None, plan=_PlanFalso()):
        self.suscripcion = suscripcion
        self.plan = plan
        self.modelo = None
        self.filtros = 0

    def query(self, modelo, *args, **kwargs):
        self.modelo = modelo
        return self

    def filter(self, *args, **kwargs):
        self.filtros += 1
        return self

    def order_by(self, *args, **kwargs):
        return self

    def first(self):
        if self.modelo is Suscripcion:
            return self.suscripcion
        if self.modelo is Plan:
            return self.plan
        return None


@pytest.fixture
def mp_mock(monkeypatch):
    """Sustituye la llamada a Mercado Pago y anota los ids que se cancelaron."""
    llamadas = []

    def _cancelar(preapproval_id):
        llamadas.append(preapproval_id)
        return {"id": preapproval_id, "status": "cancelled"}

    monkeypatch.setattr(mp, "cancelar_preapproval", _cancelar)
    return llamadas


@pytest.fixture
def auditorias(monkeypatch):
    """Anota las auditorías en vez de escribir en la base."""
    guardadas = []
    monkeypatch.setattr(api_pagos, "registrar_auditoria",
                        lambda db, **kw: guardadas.append(kw))
    return guardadas


# ── 1. El alumno ve su estado ───────────────────────────────────────────────
def test_el_alumno_ve_su_cobro_automatico():
    suscripcion = _SuscripcionFalsa()
    datos = api_pagos.mi_cobro_automatico_del_alumno(
        _SesionFalsa(suscripcion=suscripcion), ALUMNO)

    assert datos is not None
    assert datos["suscripcion_id"] == 10
    assert datos["estado"] == "activo"
    assert datos["plan_nombre"] == "Mensual CrossFit"
    assert datos["monto_clp"] == 44000
    assert datos["puede_cancelar"] is True
    assert "mp_preapproval_id" not in datos, "no se expone el id de MP al alumno"


def test_sin_cobro_automatico_devuelve_none():
    assert api_pagos.mi_cobro_automatico_del_alumno(
        _SesionFalsa(suscripcion=None), ALUMNO) is None


def test_si_mp_ya_lo_cancelo_no_se_ofrece_el_boton():
    suscripcion = _SuscripcionFalsa(mp_estado="cancelled")
    datos = api_pagos.mi_cobro_automatico_del_alumno(
        _SesionFalsa(suscripcion=suscripcion), ALUMNO)

    assert datos["puede_cancelar"] is False


def test_el_alumno_con_estado_pendiente_tambien_los_ve():
    suscripcion = _SuscripcionFalsa(estado="pendiente", mp_estado="pending")
    datos = api_pagos.mi_cobro_automatico_del_alumno(
        _SesionFalsa(suscripcion=suscripcion), ALUMNO)

    assert datos["estado"] == "pendiente"
    assert datos["puede_cancelar"] is True


# ── 2. El staff NO entra ────────────────────────────────────────────────────
@pytest.mark.parametrize("rol", ["coach", "admin", "administrador"])
def test_el_staff_recibe_403_en_los_dos_endpoints(rol, mp_mock):
    current_user = {"usuario_id": 99, "tenant_id": 1, "rol": rol}

    with pytest.raises(HTTPException) as ver:
        api_pagos.mi_cobro_automatico_del_alumno(
            _SesionFalsa(suscripcion=_SuscripcionFalsa()), current_user)
    assert ver.value.status_code == 403
    assert ver.value.detail == api_pagos.MENSAJE_SOLO_ALUMNOS

    with pytest.raises(HTTPException) as cancelar:
        api_pagos.cancelar_cobro_automatico_del_alumno(
            _SesionFalsa(suscripcion=_SuscripcionFalsa()), current_user)
    assert cancelar.value.status_code == 403
    assert mp_mock == [], "el staff no llega a llamar a Mercado Pago"


# ── 3. Un alumno no cancela la suscripción de otro ─────────────────────────
def test_el_alumno_no_cancela_una_suscripcion_ajena(mp_mock, auditorias):
    ajena = _SuscripcionFalsa(id_=77, usuario_id=8)   # otro alumno del box

    with pytest.raises(HTTPException) as error:
        api_pagos.cancelar_cobro_automatico_del_alumno(
            _SesionFalsa(suscripcion=ajena), ALUMNO, suscripcion_id=77)

    assert error.value.status_code == 403
    assert "otro alumno" in error.value.detail
    assert mp_mock == [], "no se cancela nada en MP"
    assert auditorias == [], "no se audita algo que no se hizo"


def test_una_suscripcion_inexistente_es_404(mp_mock):
    with pytest.raises(HTTPException) as error:
        api_pagos.cancelar_cobro_automatico_del_alumno(
            _SesionFalsa(suscripcion=None), ALUMNO, suscripcion_id=1234)

    assert error.value.status_code == 404
    assert mp_mock == []


# ── 4. Cancelación exitosa (MP mockeado) ────────────────────────────────────
def test_cancelacion_exitosa_del_cobro_automatico(mp_mock, auditorias):
    suscripcion = _SuscripcionFalsa()

    resultado = api_pagos.cancelar_cobro_automatico_del_alumno(
        _SesionFalsa(suscripcion=suscripcion), ALUMNO)

    assert resultado["ok"] is True
    assert resultado["suscripcion_id"] == 10
    assert resultado["mp_estado"] == "cancelled"
    assert mp_mock == ["preap-1"], "se cancela el preapproval de ESA suscripción"
    assert suscripcion.estado == "activo", (
        "el estado lo escribe el webhook de MP: acá no se adivina")
    assert len(auditorias) == 1
    assert auditorias[0]["detalle"]["origen"] == "alumno"
    assert auditorias[0]["detalle"]["mp_preapproval_id"] == "preap-1"


def test_cancelar_con_suscripcion_id_propio_tambien_funciona(mp_mock, auditorias):
    propia = _SuscripcionFalsa(id_=55, usuario_id=ALUMNO["usuario_id"])

    resultado = api_pagos.cancelar_cobro_automatico_del_alumno(
        _SesionFalsa(suscripcion=propia), ALUMNO, suscripcion_id=55)

    assert resultado["suscripcion_id"] == 55
    assert mp_mock == ["preap-1"]


# ── 5. Sin cobro activo / sin preapproval ───────────────────────────────────
def test_cancelar_sin_cobro_activo_es_404(mp_mock):
    with pytest.raises(HTTPException) as error:
        api_pagos.cancelar_cobro_automatico_del_alumno(
            _SesionFalsa(suscripcion=None), ALUMNO)

    assert error.value.status_code == 404
    assert "cobro automático activo" in error.value.detail
    assert mp_mock == []


def test_una_suscripcion_sin_preapproval_es_409(mp_mock, auditorias):
    sin_cobro = _SuscripcionFalsa(mp_preapproval_id=None)

    with pytest.raises(HTTPException) as error:
        api_pagos.cancelar_cobro_automatico_del_alumno(
            _SesionFalsa(suscripcion=sin_cobro), ALUMNO)

    assert error.value.status_code == 409
    assert mp_mock == []
    assert auditorias == []


# ── 6. Si MP falla, la base no se toca ──────────────────────────────────────
def test_si_mp_no_confirma_es_502_y_no_se_audita(monkeypatch, auditorias):
    def _explota(preapproval_id):  # pragma: no cover - se llama y falla
        raise mp.ErrorMercadoPago("502 simulado")

    monkeypatch.setattr(mp, "cancelar_preapproval", _explota)

    with pytest.raises(HTTPException) as error:
        api_pagos.cancelar_cobro_automatico_del_alumno(
            _SesionFalsa(suscripcion=_SuscripcionFalsa()), ALUMNO)

    assert error.value.status_code == 502
    assert "NO se canceló" in error.value.detail
    assert auditorias == [], "un fallo de MP no deja auditoría de cancelación"


def test_si_la_pasarela_esta_apagada_es_503(monkeypatch, auditorias):
    def _apagada(preapproval_id):  # pragma: no cover - se llama y falla
        raise mp.PagoOnlineNoDisponible("deshabilitado")

    monkeypatch.setattr(mp, "cancelar_preapproval", _apagada)

    with pytest.raises(HTTPException) as error:
        api_pagos.cancelar_cobro_automatico_del_alumno(
            _SesionFalsa(suscripcion=_SuscripcionFalsa()), ALUMNO)

    assert error.value.status_code == 503
    assert auditorias == []


# ── 7. Las rutas van ANTES de `/{pago_id}` ──────────────────────────────────
def test_las_rutas_del_cobro_automatico_van_antes_de_pago_id():
    rutas = [ruta.path for ruta in api_pagos.router.routes]
    assert "/mi-cobro-automatico" in rutas
    assert "/mi-cobro-automatico/cancelar" in rutas
    assert rutas.index("/mi-cobro-automatico") < rutas.index("/{pago_id}"), (
        "si /{pago_id} va primero, 'mi-cobro-automatico' se lee como un id")
