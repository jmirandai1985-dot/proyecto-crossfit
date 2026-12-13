"""`_aplicar_premio`: aplicación AUTOMÁTICA del premio por ciclo (sin BD).

El admin ya no confirma ni rechaza: `evaluar_ciclos` aplica el premio en el acto
con el helper compartido. Este archivo prueba ese helper con una sesión falsa
(extiende el plan, crea el crédito, lo deja guardado si no hay plan vigente,
idempotencia del crédito) y deja guards de fuente de que la confirmación manual
no es alcanzable desde la UI.

    cd backend && py -3.12 -m pytest tests/test_tramos_premio_aplicacion_unit.py -q --noconftest
"""
import inspect
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.models.referidos import (EstadoCreditoReferido,  # noqa: E402
                                  EstadoPromocionDetectada, TipoPremio)
from app.services import tramos_referidos_service as svc  # noqa: E402
from app.utils.santiago import fin_de_plan_chile  # noqa: E402

RAIZ = BACKEND.parent
MOMENTO = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


class _ConsultaFalsa:
    def __init__(self, credito=None):
        self._credito = credito

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        return self._credito


class _SesionFalsa:
    """Sesión mínima: `query(CreditoReferido)...first()`, `add` y `flush`."""

    def __init__(self, credito=None):
        self._credito = credito
        self.agregados = []
        self.flushes = 0

    def query(self, *args, **kwargs):
        return _ConsultaFalsa(self._credito)

    def add(self, obj):
        self.agregados.append(obj)

    def flush(self):
        self.flushes += 1
        for indice, obj in enumerate(self.agregados, start=1):
            if getattr(obj, "id", None) is None:
                obj.id = 900 + indice


def _premio(tipo, valor=None, premio_id=42):
    return SimpleNamespace(
        id=premio_id, tenant_id=7, usuario_id=11, tipo_premio=tipo,
        valor_premio=valor, estado=EstadoPromocionDetectada.confirmado,
        fecha_confirmacion=None, confirmado_por_usuario_id=None,
        aplicado_en=None,
    )


def _suscripcion(expira=datetime(2027, 1, 15, 23, 59, 59, tzinfo=timezone.utc)):
    return SimpleNamespace(id=55, fecha_expiracion=expira)


def _sin_suscripcion(monkeypatch):
    monkeypatch.setattr(svc, "_suscripcion_a_extender",
                        lambda db, **kwargs: None)


def test_mes_gratis_extiende_el_plan_vigente(monkeypatch):
    suscripcion = _suscripcion()
    monkeypatch.setattr(svc, "_suscripcion_a_extender",
                        lambda db, **kwargs: suscripcion)
    premio = _premio(TipoPremio.mes_gratis)

    resultado = svc._aplicar_premio(_SesionFalsa(), premio, MOMENTO)

    assert resultado["dias_extendidos"] == 30
    assert resultado["suscripcion_id"] == 55
    assert suscripcion.fecha_expiracion == fin_de_plan_chile(
        datetime(2027, 1, 15, 23, 59, 59, tzinfo=timezone.utc), 30)
    assert premio.estado == EstadoPromocionDetectada.confirmado
    assert premio.aplicado_en == MOMENTO
    assert premio.fecha_confirmacion == MOMENTO
    assert premio.confirmado_por_usuario_id is None, (
        "el flujo automático no registra admin")


def test_dias_gratis_usa_los_dias_del_snapshot(monkeypatch):
    suscripcion = _suscripcion()
    monkeypatch.setattr(svc, "_suscripcion_a_extender",
                        lambda db, **kwargs: suscripcion)
    premio = _premio(TipoPremio.dias_gratis, 15)

    resultado = svc._aplicar_premio(_SesionFalsa(), premio, MOMENTO)

    assert resultado["dias_extendidos"] == 15
    assert premio.aplicado_en == MOMENTO


def test_sin_plan_vigente_queda_guardado(monkeypatch):
    _sin_suscripcion(monkeypatch)
    premio = _premio(TipoPremio.mes_gratis)
    db = _SesionFalsa()

    resultado = svc._aplicar_premio(db, premio, MOMENTO)

    assert resultado["pendiente_de_aplicar"] is True
    assert resultado["dias_extendidos"] == 30
    assert premio.estado == EstadoPromocionDetectada.confirmado
    assert premio.aplicado_en is None
    assert db.agregados == [], "no se crea nada hasta que tenga plan"


def test_descuento_extra_crea_un_credito_pendiente():
    premio = _premio(TipoPremio.descuento_extra, 20)
    db = _SesionFalsa()

    resultado = svc._aplicar_premio(db, premio, MOMENTO)

    assert resultado["porcentaje"] == 20.0
    assert len(db.agregados) == 1
    credito = db.agregados[0]
    assert float(credito.porcentaje) == 20
    assert credito.estado == EstadoCreditoReferido.pendiente
    assert credito.premio_tramo_ciclo_id == premio.id
    assert premio.aplicado_en == MOMENTO
    assert resultado["credito_referido_id"] == credito.id


def test_descuento_extra_no_duplica_el_credito_si_ya_existe():
    premio = _premio(TipoPremio.descuento_extra, 20)
    existente = SimpleNamespace(id=777, porcentaje=20)
    db = _SesionFalsa(credito=existente)

    resultado = svc._aplicar_premio(db, premio, MOMENTO)

    assert db.agregados == []
    assert resultado["credito_referido_id"] == 777


def test_confirmar_por_explicito_solo_desde_la_api_interna(monkeypatch):
    suscripcion = _suscripcion()
    monkeypatch.setattr(svc, "_suscripcion_a_extender",
                        lambda db, **kwargs: suscripcion)
    premio = _premio(TipoPremio.mes_gratis)

    svc._aplicar_premio(_SesionFalsa(), premio, MOMENTO, confirmado_por=99)

    assert premio.confirmado_por_usuario_id == 99


# ── Guards de fuente: la confirmación manual no es alcanzable ────────────────

def _fuente(rel):
    return (RAIZ / rel).read_text(encoding="utf-8")


def test_evaluar_ciclos_aplica_en_el_acto():
    fuente = inspect.getsource(svc.evaluar_ciclos)
    assert "_aplicar_premio(" in fuente
    assert "estado=EstadoPromocionDetectada.confirmado" in fuente
    assert "estado=EstadoPromocionDetectada.pendiente_confirmacion" not in fuente


def test_confirmar_premio_reusa_el_helper():
    fuente = inspect.getsource(svc.confirmar_premio)
    assert "_aplicar_premio(" in fuente


def test_no_hay_rutas_http_de_confirmar_ni_rechazar():
    fuente = _fuente("backend/app/api/v1/referidos.py")
    assert "/tramos/premios/{premio_id}/confirmar" not in fuente
    assert "/tramos/premios/{premio_id}/rechazar" not in fuente
    assert 'estado: str = "todas"' in fuente, (
        "el registro se pide completo (no 'pendiente_confirmacion')")


def test_el_front_no_ofrece_confirmar_ni_rechazar():
    registro = _fuente("frontend/src/components/PremiosTramoCiclo.jsx")
    assert "usePremiosTramo('todas')" in registro
    for prohibido in ("useConfirmarPremioTramo", "useRechazarPremioTramo",
                      "Confirmar premio", "Rechazar", "window.confirm"):
        assert prohibido not in registro, f"el registro no puede ofrecer {prohibido}"

    hooks = _fuente("frontend/src/hooks/queries.js")
    assert "export function useConfirmarPremioTramo" not in hooks
    assert "export function useRechazarPremioTramo" not in hooks


def test_la_notificacion_es_informativa():
    fuente = inspect.getsource(svc._mensaje_notificacion)
    assert "Se aplicó automáticamente" in fuente
    assert "Quedó guardado" in fuente
    assert "Confirma" not in fuente


def test_el_destino_del_aviso_es_el_registro():
    destinos = _fuente("frontend/src/components/kpis/destinoNotificacion.js")
    assert ("tramo_referido: { path: '/admin/marketing?tab=referidos', "
            "label: 'Marketing · Premios por ciclo' }") in destinos
    assert "pendientes?tab=premios" not in destinos

