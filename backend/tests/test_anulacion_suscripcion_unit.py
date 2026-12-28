"""Anulación de plan: reglas puras y flujo del servicio — unitario (sin BD).

Fija:
  * motivo de lista cerrada; `otro` exige texto (recortado, máximo 300) y con
    los otros tres el texto se ignora;
  * una anulada / con cobro automático / en estado no activo -> 409 con el
    mensaje que corresponde (el del cobro automático es el MISMO del modal Editar);
  * la anulación marca estado/anulada_en/anulada_por/motivo, cancela las reservas
    futuras con `cancelada_por_anulacion` (aforo atómico) SIN devolver créditos y
    NO toca el dinero (`pago_id`, `precio_pagado_clp`);
  * `previa` devuelve el conteo.

Correr (aislado, sin base):
    cd backend
    py -3.12 -m pytest tests/test_anulacion_suscripcion_unit.py -q --noconftest
"""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND = Path(__file__).resolve().parents[1]
RAIZ = BACKEND.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.models.suscripcion import EstadoSuscripcion, Suscripcion  # noqa: E402
from app.services import anulacion_suscripcion as svc  # noqa: E402
from app.services import cancelacion_reservas as lote  # noqa: E402


# ── Helpers: sesión falsa que devuelve los resultados en orden ────────────────
class _ConsultaFalsa:
    def __init__(self, resultado):
        self._resultado = resultado

    def join(self, *args, **kwargs):
        return self

    def filter(self, *args, **kwargs):
        return self

    def with_for_update(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def first(self):
        return self._resultado

    def all(self):
        return self._resultado if isinstance(self._resultado, list) else [self._resultado]

    def scalar(self):
        return self._resultado


class _SesionFalsa:
    """Cada `db.query(...)` consume el siguiente resultado de `respuestas`."""

    def __init__(self, respuestas):
        self._respuestas = list(respuestas)
        self.ejecutados = []
        self.commits = 0
        self.refreshes = []

    def query(self, *entidades, **kwargs):
        if not self._respuestas:
            raise AssertionError(f"consulta inesperada: {entidades}")
        return _ConsultaFalsa(self._respuestas.pop(0))

    def execute(self, sentencia):
        self.ejecutados.append(sentencia)
        return SimpleNamespace(rowcount=1)

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass

    def refresh(self, obj):
        self.refreshes.append(obj)


def _suscripcion(**extra):
    datos = dict(
        id=10, tenant_id=1, usuario_id=55, plan_id=3,
        estado=EstadoSuscripcion.activo, creditos_totales=8,
        creditos_disponibles=5, pago_id=77, precio_pagado_clp=30000,
        fecha_inicio=None, fecha_expiracion=None,
    )
    datos.update(extra)
    sus = Suscripcion(**datos)
    return sus


def _plan(nombre="Plan Mensual"):
    return SimpleNamespace(id=3, nombre=nombre)


def _reserva_y_clase(reserva_id=101, clase_id=5):
    reserva = SimpleNamespace(id=reserva_id, estado="confirmada",
                              suscripcion_id=10, alumno_id=55)
    clase = SimpleNamespace(id=clase_id, asistentes_confirmados=4)
    return (reserva, clase)


# ── 1. Validación del motivo ──────────────────────────────────────────────────
@pytest.mark.parametrize("motivo", svc.MOTIVOS_ANULACION[:3])
def test_los_motivos_fijos_ignoran_el_texto(motivo):
    assert svc.normalizar_motivo(motivo, "lo que sea") == (motivo, None)


def test_motivo_invalido_es_422_en_espanol():
    with pytest.raises(svc.ErrorAnulacionSuscripcion) as error:
        svc.normalizar_motivo("porque_si")
    assert error.value.status_code == 422
    assert "Motivo" in error.value.detail


def test_otro_exige_texto():
    with pytest.raises(svc.ErrorAnulacionSuscripcion) as error:
        svc.normalizar_motivo("otro", "   ")
    assert error.value.status_code == 422
    assert error.value.motivo == "motivo_texto_obligatorio"


def test_otro_recorta_el_texto_y_tolera_mayusculas():
    assert svc.normalizar_motivo(" OTRO ", "  se eligió mal el plan  ") == (
        "otro", "se eligió mal el plan")


def test_otro_texto_maximo_300():
    assert svc.normalizar_motivo("otro", "x" * 300) == ("otro", "x" * 300)
    with pytest.raises(svc.ErrorAnulacionSuscripcion) as error:
        svc.normalizar_motivo("otro", "x" * 301)
    assert error.value.status_code == 422
    assert error.value.motivo == "motivo_texto_largo"


def test_el_texto_del_cobro_automatico_es_el_mismo_del_modal_editar():
    modal = (RAIZ / "frontend" / "src" / "components" /
             "EditarSuscripcionModal.jsx").read_text(encoding="utf-8")
    assert svc.TEXTO_COBRO_AUTOMATICO in modal


# ── 2. previa: cuántas reservas futuras tiene el plan ────────────────────────
def test_previa_devuelve_el_conteo_de_reservas_futuras():
    db = _SesionFalsa([_suscripcion(), 3])
    assert svc.previa(db, tenant_id=1, suscripcion_id=10) == {"reservas_futuras": 3}


def test_previa_sin_suscripcion_es_404():
    db = _SesionFalsa([None])
    with pytest.raises(svc.ErrorAnulacionSuscripcion) as error:
        svc.previa(db, tenant_id=1, suscripcion_id=999)
    assert error.value.status_code == 404


# ── 3. anular: marca, cancela reservas futuras y NO toca el dinero ────────────
def test_anular_marca_el_plan_cancela_reservas_y_no_toca_el_dinero(monkeypatch):
    suscripcion = _suscripcion(estado=EstadoSuscripcion.activo)
    reservas = [_reserva_y_clase(101, 5), _reserva_y_clase(102, 6)]
    db = _SesionFalsa([suscripcion, _plan(), reservas])
    auditorias = []

    def _auditar(db_, **kwargs):
        auditorias.append(kwargs)

    monkeypatch.setattr(svc, "registrar_auditoria", _auditar)

    def _no_reembolsar(*args, **kwargs):
        raise AssertionError("la anulación NO devuelve créditos")

    monkeypatch.setattr(lote, "reembolsar_credito_reserva", _no_reembolsar)

    resultado = svc.anular(
        db, tenant_id=1, admin_id=9, suscripcion_id=10,
        motivo="otro", motivo_texto="  se eligió mal el plan  ")

    assert resultado == {"suscripcion_id": 10, "reservas_canceladas": 2}
    assert suscripcion.estado == EstadoSuscripcion.anulada
    assert suscripcion.anulada_por == 9
    assert suscripcion.anulada_en is not None
    assert suscripcion.motivo_anulacion == "otro"
    assert suscripcion.motivo_anulacion_texto == "se eligió mal el plan"
    # Las reservas futuras quedan con la causa nueva y el aforo se tocó 2 veces.
    assert [r.estado for r, _ in reservas] == ["cancelada_por_anulacion"] * 2
    assert len(db.ejecutados) == 2
    # El dinero NO cambia.
    assert suscripcion.pago_id == 77
    assert suscripcion.precio_pagado_clp == 30000
    # Auditoría con el detalle pedido + la nota de que el pago no se tocó.
    assert len(auditorias) == 1
    detalle = auditorias[0]["detalle"]
    assert auditorias[0]["accion"] == "UPDATE"
    assert auditorias[0]["entidad"] == "suscripcion"
    assert detalle["accion"] == "anular_plan"
    assert detalle["usuario_id"] == 55
    assert detalle["plan_id"] == 3
    assert detalle["plan_nombre"] == "Plan Mensual"
    assert detalle["motivo"] == "otro"
    assert detalle["motivo_texto"] == "se eligió mal el plan"
    assert detalle["reservas_canceladas"] == 2
    assert detalle["pago_id"] == 77
    assert detalle["pago_no_modificado"] is True
    assert db.commits >= 1


# ── 4. Reglas que responden 409 / 404 ────────────────────────────────────────
def test_anular_una_anulada_responde_409():
    db = _SesionFalsa([_suscripcion(estado=EstadoSuscripcion.anulada)])
    with pytest.raises(svc.ErrorAnulacionSuscripcion) as error:
        svc.anular(db, 1, 9, 10, "plan_equivocado")
    assert error.value.status_code == 409
    assert error.value.detail == svc.MENSAJE_YA_ANULADA
    assert db.commits == 0


def test_anular_con_cobro_automatico_responde_409_con_el_texto_del_modal():
    db = _SesionFalsa([_suscripcion(mp_preapproval_id="pre-1")])
    with pytest.raises(svc.ErrorAnulacionSuscripcion) as error:
        svc.anular(db, 1, 9, 10, "plan_equivocado")
    assert error.value.status_code == 409
    assert error.value.detail == svc.TEXTO_COBRO_AUTOMATICO
    assert db.commits == 0


@pytest.mark.parametrize("estado", [EstadoSuscripcion.vencido,
                                    EstadoSuscripcion.inactiva,
                                    EstadoSuscripcion.rechazado,
                                    EstadoSuscripcion.pendiente])
def test_anular_un_estado_que_no_es_activo_responde_409(estado):
    db = _SesionFalsa([_suscripcion(estado=estado)])
    with pytest.raises(svc.ErrorAnulacionSuscripcion) as error:
        svc.anular(db, 1, 9, 10, "plan_equivocado")
    assert error.value.status_code == 409
    assert "activo" in error.value.detail


def test_anular_una_suscripcion_de_otro_box_es_404():
    db = _SesionFalsa([None])
    with pytest.raises(svc.ErrorAnulacionSuscripcion) as error:
        svc.anular(db, 1, 9, 999, "plan_equivocado")
    assert error.value.status_code == 404
    assert db.commits == 0
