"""Revisión del certificado de estudiante por el ADMIN (aprobado /rechazado).

Sin red y sin base: sesión y solicitud de mentira. Mercado Pago se mockea SIEMPRE.

Contrato que fija este archivo:

  1. `PUT /solicitudes/{id}/certificado/aprobar` deja `aprobado` + quién y cuándo
     revisó, y audita;
  2. `PUT /solicitudes/{id}/certificado/rechazar` deja `rechazado` con el mismo
     registro;
  3. otro BOX no puede revisar (403) y una solicitud inexistente es 404;
  4. sólo se revisa un certificado `pendiente`: si ya se revisó (o la solicitud no
     trae certificado) → 409;
  5. rechazar sin cobro automático activo no llama a Mercado Pago;
  6. los dos endpoints exigen ADMIN (`get_current_admin`).

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_certificado_revision.py -q --noconftest
"""
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import solicitudes_planes as api_solicitudes      # noqa: E402
from app.services import mercadopago_cliente as mp                # noqa: E402

ADMIN = {"usuario_id": 99, "tenant_id": 1, "rol": "administrador"}


class _SolicitudFalsa:
    def __init__(self, id_=1, tenant_id=1, alumno_id=5, plan_id=3,
                 certificado_estado="pendiente",
                 url="https://files.test/certificado.pdf"):
        self.id = id_
        self.tenant_id = tenant_id
        self.alumno_id = alumno_id
        self.plan_id = plan_id
        self.certificado_estado = certificado_estado
        self.certificado_estudiante_url = url
        self.certificado_subido_en = None
        self.certificado_revisado_en = None
        self.certificado_revisado_por = None


class _ConsultaFalsa:
    def __init__(self, sesion):
        self.sesion = sesion

    def filter(self, *args, **kwargs):
        return self

    def join(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def first(self):
        return self.sesion.solicitud

    def all(self):
        return self.sesion.preapprovals


class _SesionFalsa:
    def __init__(self, solicitud=None, preapprovals=()):
        self.solicitud = solicitud
        self.preapprovals = list(preapprovals)
        self.commits = 0

    def query(self, *args, **kwargs):
        return _ConsultaFalsa(self)

    def commit(self):
        self.commits += 1

    def refresh(self, obj):
        return None


@pytest.fixture
def auditorias(monkeypatch):
    guardadas = []
    monkeypatch.setattr(api_solicitudes, "registrar_auditoria",
                        lambda db, **kw: guardadas.append(kw))
    return guardadas


@pytest.fixture
def mp_mock(monkeypatch):
    llamadas = []

    def _cancelar(preapproval_id):
        llamadas.append(preapproval_id)
        return {"id": preapproval_id, "status": "cancelled"}

    monkeypatch.setattr(mp, "cancelar_preapproval", _cancelar)
    return llamadas


@pytest.fixture
def avisos(monkeypatch):
    enviados = []
    monkeypatch.setattr(api_solicitudes, "notificar_admins_del_tenant",
                        lambda *a, **k: enviados.append((a, k)) or 1)
    return enviados


def _aprobar(db):
    return api_solicitudes.aprobar_certificado.__wrapped__(None, 1, db, ADMIN)


def _rechazar(db):
    return api_solicitudes.rechazar_certificado.__wrapped__(None, 1, db, ADMIN)


# ── 1. Aprobar ─────────────────────────────────────────────────────────────
def test_aprobar_deja_el_certificado_aprobado_y_audita(mp_mock, auditorias):
    solicitud = _SolicitudFalsa()
    db = _SesionFalsa(solicitud=solicitud)

    resultado = _aprobar(db)

    assert resultado["status"] == "aprobado"
    assert solicitud.certificado_estado == "aprobado"
    assert solicitud.certificado_revisado_por == ADMIN["usuario_id"]
    assert solicitud.certificado_revisado_en is not None
    assert db.commits == 1
    assert len(auditorias) == 1
    assert auditorias[0]["detalle"]["accion"] == "certificado_aprobado"
    assert mp_mock == [], "aprobar no habla con Mercado Pago"


# ── 2. Rechazar ────────────────────────────────────────────────────────────
def test_rechazar_sin_cobro_automatico_solo_cambia_el_estado(mp_mock, auditorias):
    solicitud = _SolicitudFalsa()
    db = _SesionFalsa(solicitud=solicitud, preapprovals=[])

    resultado = _rechazar(db)

    assert resultado["status"] == "rechazado"
    assert resultado["cobros_cancelados"] == []
    assert solicitud.certificado_estado == "rechazado"
    assert solicitud.certificado_revisado_por == ADMIN["usuario_id"]
    assert mp_mock == [], "sin cobro automático no se llama a MP"
    assert auditorias[0]["detalle"]["accion"] == "certificado_rechazado"


def test_rechazar_cancela_el_cobro_automatico_de_estudiante(mp_mock, auditorias):
    solicitud = _SolicitudFalsa()
    db = _SesionFalsa(solicitud=solicitud, preapprovals=[("preap-1",)])

    resultado = _rechazar(db)

    assert mp_mock == ["preap-1"], "se cancela el preapproval del alumno"
    assert resultado["cobros_cancelados"][0]["mp_preapproval_id"] == "preap-1"
    assert solicitud.certificado_estado == "rechazado"
    assert auditorias[0]["detalle"]["cobros_automaticos_cancelados"]


def test_si_mp_falla_el_certificado_no_cambia(monkeypatch, auditorias):
    def _explota(preapproval_id):  # pragma: no cover - se llama y falla
        raise mp.ErrorMercadoPago("502 simulado")

    monkeypatch.setattr(mp, "cancelar_preapproval", _explota)
    solicitud = _SolicitudFalsa()
    db = _SesionFalsa(solicitud=solicitud, preapprovals=[("preap-1",)])

    with pytest.raises(HTTPException) as error:
        _rechazar(db)

    assert error.value.status_code == 502
    assert "quedó como estaba" in error.value.detail
    assert solicitud.certificado_estado == "pendiente", "no se rechaza sin MP"
    assert db.commits == 0
    assert auditorias == []


def test_si_la_pasarela_esta_apagada_es_503(monkeypatch, auditorias):
    def _apagada(preapproval_id):  # pragma: no cover - se llama y falla
        raise mp.PagoOnlineNoDisponible("deshabilitado")

    monkeypatch.setattr(mp, "cancelar_preapproval", _apagada)
    solicitud = _SolicitudFalsa()
    db = _SesionFalsa(solicitud=solicitud, preapprovals=[("preap-1",)])

    with pytest.raises(HTTPException) as error:
        _rechazar(db)

    assert error.value.status_code == 503
    assert solicitud.certificado_estado == "pendiente"


# ── 3. Permisos y estados ──────────────────────────────────────────────────
@pytest.mark.parametrize("endpoint", ["_aprobar", "_rechazar"])
def test_otro_box_recibe_403(endpoint, mp_mock, auditorias):
    solicitud = _SolicitudFalsa(tenant_id=2)   # otro box
    db = _SesionFalsa(solicitud=solicitud)
    llamar = _aprobar if endpoint == "_aprobar" else _rechazar

    with pytest.raises(HTTPException) as error:
        llamar(db)

    assert error.value.status_code == 403
    assert "otro box" in error.value.detail
    assert solicitud.certificado_estado == "pendiente"
    assert mp_mock == []


@pytest.mark.parametrize("endpoint", ["_aprobar", "_rechazar"])
def test_una_solicitud_inexistente_es_404(endpoint, mp_mock):
    db = _SesionFalsa(solicitud=None)
    llamar = _aprobar if endpoint == "_aprobar" else _rechazar

    with pytest.raises(HTTPException) as error:
        llamar(db)

    assert error.value.status_code == 404


@pytest.mark.parametrize("estado", ["aprobado", "rechazado"])
def test_ya_revisado_es_409(estado, mp_mock, auditorias):
    solicitud = _SolicitudFalsa(certificado_estado=estado)
    db = _SesionFalsa(solicitud=solicitud)

    with pytest.raises(HTTPException) as error:
        _aprobar(db)

    assert error.value.status_code == 409
    assert "ya fue revisado" in error.value.detail


def test_sin_certificado_es_409(mp_mock):
    solicitud = _SolicitudFalsa(certificado_estado=None, url=None)
    db = _SesionFalsa(solicitud=solicitud)

    with pytest.raises(HTTPException) as error:
        _rechazar(db)

    assert error.value.status_code == 409
    assert "no tiene un certificado" in error.value.detail


def test_el_certificado_sin_estado_tambien_es_409(mp_mock):
    """Fila histórica con archivo pero sin `certificado_estado` (pre-backfill)."""
    solicitud = _SolicitudFalsa(certificado_estado=None)
    db = _SesionFalsa(solicitud=solicitud)

    with pytest.raises(HTTPException) as error:
        _aprobar(db)

    assert error.value.status_code == 409


# ── 4. Los dos endpoints exigen ADMIN ──────────────────────────────────────
@pytest.mark.parametrize("ruta", [
    "/{solicitud_id}/certificado/aprobar",
    "/{solicitud_id}/certificado/rechazar",
])
def test_los_endpoints_exigen_admin(ruta):
    rutas = {r.path: r for r in api_solicitudes.router.routes}
    dependencias = [d.call.__name__ for d in rutas[ruta].dependant.dependencies]
    assert "get_current_admin" in dependencias
