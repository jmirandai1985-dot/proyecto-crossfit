"""Cada aviso de SUSCRIPCIÓN queda anotado en `pagos_eventos` (hallazgo #15).

Antes los avisos de `subscription_preapproval` / `subscription_authorized_payment`
sólo dejaban una línea de log: no había forma de auditar qué llegó, con qué firma,
sobre qué recurso y qué se hizo con eso. Ahora se usa el MISMO helper que el
webhook de cobros (`services/pagos.registrar_evento`):

  * `notificacion_id` (clave UNIQUE de la bitácora),
  * `tipo` (recortado a 30: la columna es VARCHAR(30) y el topic del cobro mide 31),
  * `recurso_id` (`data.id`) y `firma_valida=True`,
  * al terminar, `resultado` y `procesado_en` (NULL si no se pudo aplicar).

Sin red y sin base: `registrar_evento`, la lectura en MP y el procesamiento del
aviso se sustituyen por dobles; la sesión sólo cuenta commits/rollbacks.

Correr (aislado, sin servidor ni suite completa):
    cd backend && py -3.12 -m pytest tests/test_bitacora_avisos_suscripcion.py -q --noconftest
"""
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import mp_webhook as api_mp          # noqa: E402

PREAPPROVAL = "subscription_preapproval"
COBRO = "subscription_authorized_payment"


class _SesionFalsa:
    """Sólo cuenta lo que la bitácora pide: commits y rollbacks."""

    def __init__(self):
        self.commits = 0
        self.rollbacks = 0

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class _Evento:
    """Fila de `pagos_eventos` en memoria."""

    def __init__(self, notificacion_id):
        self.notificacion_id = notificacion_id
        self.resultado = None
        self.procesado_en = None


def _espia_bitacora(monkeypatch, *, explota=False):
    """Sustituye `pagos.registrar_evento` y devuelve la lista de llamadas."""
    llamadas = []

    def falso(db, *, notificacion_id, tipo=None, recurso_id=None,
              firma_valida=False, request_id=None, ts_header=None):
        if explota:
            raise RuntimeError("la tabla no existe (simulado)")
        llamadas.append({"notificacion_id": notificacion_id, "tipo": tipo,
                         "recurso_id": recurso_id, "firma_valida": firma_valida,
                         "request_id": request_id, "ts_header": ts_header})
        return _Evento(notificacion_id)

    monkeypatch.setattr(api_mp.pagos, "registrar_evento", falso)
    return llamadas


def _leer(monkeypatch, *, preapproval=None, cobro=None):
    monkeypatch.setattr(api_mp, "_leer_preapproval", lambda _id: preapproval)
    monkeypatch.setattr(api_mp, "_leer_cobro_autorizado", lambda _id: cobro)


def test_el_aviso_de_preapproval_se_anota_y_se_cierra(monkeypatch):
    llamadas = _espia_bitacora(monkeypatch)
    _leer(monkeypatch, preapproval={"id": "123", "status": "authorized"})
    monkeypatch.setattr(api_mp.suscripciones_mp, "procesar_preapproval",
                        lambda db, recurso: "actualizada")
    sesion = _SesionFalsa()

    resultado = api_mp.procesar_aviso_suscripcion(
        sesion, tipo=PREAPPROVAL, recurso_id="123", notificacion_id="notif-1",
        request_id="req-1", ts_header="1700000000")

    assert resultado == "actualizada"
    assert len(llamadas) == 1
    assert llamadas[0] == {
        "notificacion_id": "notif-1", "tipo": PREAPPROVAL, "recurso_id": "123",
        "firma_valida": True, "request_id": "req-1", "ts_header": "1700000000"}
    # Se cierra la fila con el resultado real (un solo commit).
    assert sesion.commits == 1


def test_el_topic_del_cobro_entra_en_la_columna_de_30(monkeypatch):
    """`pagos_eventos.tipo` es VARCHAR(30): el topic de 31 se recorta en la bitácora."""
    llamadas = _espia_bitacora(monkeypatch)
    _leer(monkeypatch, cobro={"id": "987", "preapproval_id": "123"})
    monkeypatch.setattr(api_mp.suscripciones_mp, "procesar_cobro",
                        lambda db, recurso: "cobro_registrado")

    resultado = api_mp.procesar_aviso_suscripcion(
        _SesionFalsa(), tipo=COBRO, recurso_id="987", notificacion_id="notif-2")

    assert resultado == "cobro_registrado"
    assert len(COBRO) == 31
    assert llamadas[0]["tipo"] == COBRO[:30]
    assert len(llamadas[0]["tipo"]) == api_mp.LARGO_TIPO_BITACORA


def test_un_aviso_que_mp_no_confirma_queda_como_no_leido(monkeypatch):
    _espia_bitacora(monkeypatch)
    _leer(monkeypatch, preapproval=None)
    sesion = _SesionFalsa()

    resultado = api_mp.procesar_aviso_suscripcion(
        sesion, tipo=PREAPPROVAL, recurso_id="123", notificacion_id="notif-3")

    assert resultado == "no_leido"
    assert sesion.commits == 1          # la fila se cierra con "no_leido"


def test_un_fallo_al_aplicar_deja_la_fila_sin_procesar(monkeypatch):
    _espia_bitacora(monkeypatch)
    _leer(monkeypatch, preapproval={"id": "123", "status": "authorized"})

    def _explota(db, recurso):
        raise RuntimeError("la base se cayó")

    monkeypatch.setattr(api_mp.suscripciones_mp, "procesar_preapproval", _explota)
    sesion = _SesionFalsa()

    resultado = api_mp.procesar_aviso_suscripcion(
        sesion, tipo=PREAPPROVAL, recurso_id="123", notificacion_id="notif-4")

    assert resultado == "error"
    assert sesion.rollbacks >= 1


def test_sin_notificacion_id_no_se_anota_pero_se_procesa(monkeypatch):
    llamadas = _espia_bitacora(monkeypatch)
    _leer(monkeypatch, preapproval={"id": "123", "status": "authorized"})
    monkeypatch.setattr(api_mp.suscripciones_mp, "procesar_preapproval",
                        lambda db, recurso: "actualizada")

    resultado = api_mp.procesar_aviso_suscripcion(
        _SesionFalsa(), tipo=PREAPPROVAL, recurso_id="123", notificacion_id=None)

    assert resultado == "actualizada"
    assert llamadas == []


def test_si_la_bitacora_falla_el_aviso_se_aplica_igual(monkeypatch):
    """La bitácora es best-effort: nunca puede tumbar el aviso del dinero."""
    _espia_bitacora(monkeypatch, explota=True)
    _leer(monkeypatch, preapproval={"id": "123", "status": "authorized"})
    monkeypatch.setattr(api_mp.suscripciones_mp, "procesar_preapproval",
                        lambda db, recurso: "actualizada")

    resultado = api_mp.procesar_aviso_suscripcion(
        _SesionFalsa(), tipo=PREAPPROVAL, recurso_id="123",
        notificacion_id="notif-5")

    assert resultado == "actualizada"


@pytest.mark.parametrize("tipo", ["payment", "merchant_order",
                                  "subscription_preapproval_plan"])
def test_los_topics_que_no_son_de_suscripcion_no_se_anotan(monkeypatch, tipo):
    llamadas = _espia_bitacora(monkeypatch)

    resultado = api_mp.procesar_aviso_suscripcion(
        _SesionFalsa(), tipo=tipo, recurso_id="123", notificacion_id="notif-6")

    assert resultado == "ignorado"
    assert llamadas == []


def test_un_id_invalido_no_se_anota_ni_se_consulta(monkeypatch):
    llamadas = _espia_bitacora(monkeypatch)
    _leer(monkeypatch, preapproval={"id": "123"})

    resultado = api_mp.procesar_aviso_suscripcion(
        _SesionFalsa(), tipo=PREAPPROVAL, recurso_id="../../users/me",
        notificacion_id="notif-7")

    assert resultado == "ignorado"
    assert llamadas == []
