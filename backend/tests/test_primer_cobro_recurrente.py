"""El PRIMER cobro recurrente no extiende un periodo ya abierto (hallazgo #1 / D1).

Decisión D1: la autorización de MP abre el periodo (`_abrir_periodo`) y ese periodo
ES el primer mes; el primer cobro del `preapproval` NO puede extenderlo (si lo
hiciera, el alumno pagaría un mes y recibiría dos).

`primer_cobro_incluido_en_apertura` decide, en este orden:

  1. sólo el PRIMER cobro `aprobado` del preapproval puede venir incluido;
  2. si el aviso del `preapproval` todavía no llegó (`mp_sincronizado_en` vacío), se
     incluye igual: el periodo lo abrirá la autorización (un solo periodo);
  3. si ya abrió, la fecha del cobro tiene que caer dentro de ±2 días de la
     apertura (`fecha_inicio`).

La marca queda en el PAGO (`detalle_json`): `renovacion_aplicada=true` +
`renovacion_motivo="incluido_en_apertura"` (sin columnas nuevas).

Sin base y sin red: la sesión es un doble que sólo responde "¿hay otro cobro
aprobado?" y las fechas se arman en memoria.

Correr (aislado, sin servidor ni suite completa):
    cd backend && py -3.12 -m pytest tests/test_primer_cobro_recurrente.py -q --noconftest
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.models.pago import Pago                        # noqa: E402
from app.models.suscripcion import (                    # noqa: E402
    EstadoSuscripcion, Suscripcion,
)
from app.services import suscripciones_mp               # noqa: E402

AHORA = datetime(2026, 5, 12, 12, 0, tzinfo=timezone.utc)


class _Consulta:
    """`query(...).filter(...).first()` de mentira."""

    def __init__(self, resultado):
        self._resultado = resultado

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        return self._resultado


class _SesionFalsa:
    """Responde la búsqueda de "otro cobro aprobado" con lo que diga el test."""

    def __init__(self, *, hay_otro_aprobado=False):
        self.hay_otro_aprobado = hay_otro_aprobado
        self.consultas = 0

    def query(self, _modelo):
        self.consultas += 1
        return _Consulta("pago-previo" if self.hay_otro_aprobado else None)


def _suscripcion(*, inicio=None, sincronizada=True,
                 estado=EstadoSuscripcion.activo):
    return Suscripcion(
        id=77, tenant_id=1, usuario_id=55, plan_id=3,
        estado=estado,
        fecha_inicio=inicio or AHORA,
        fecha_expiracion=(inicio or AHORA) + timedelta(days=30),
        mp_preapproval_id="preap-1",
        mp_estado="authorized",
        mp_sincronizado_en=AHORA if sincronizada else None)


def _pago(*, pagado_en=AHORA, estado="aprobado", id_=None):
    return Pago(
        id=id_, tenant_id=1, usuario_id=55, concepto="membresia",
        referencia_tipo="suscripcion", referencia_id=77, monto_clp=44000,
        moneda="CLP", estado=estado, external_reference="ap:cobro-1",
        pagado_en=pagado_en, detalle_json={})


# ── La regla ────────────────────────────────────────────────────────────────
def test_primer_cobro_del_mismo_dia_que_la_apertura_esta_incluido():
    """Caso normal: autorización y primer cobro el mismo día ⇒ no extiende."""
    assert suscripciones_mp.primer_cobro_incluido_en_apertura(
        _SesionFalsa(), suscripcion=_suscripcion(), pago=_pago()) is True


def test_primer_cobro_con_la_fila_pendiente_esta_incluido():
    """El cobro llegó ANTES que el `preapproval`: la autorización abrirá el periodo.

    Es el único caso en que la fila está `pendiente` (sin periodo abierto): no hay
    nada que extender y la autorización que viene abre UN solo periodo.
    """
    assert suscripciones_mp.primer_cobro_incluido_en_apertura(
        _SesionFalsa(),
        suscripcion=_suscripcion(estado=EstadoSuscripcion.pendiente,
                                 sincronizada=False),
        pago=_pago(pagado_en=AHORA - timedelta(days=9))) is True


def test_una_fila_ya_abierta_no_se_da_por_incluida_aunque_no_haya_traza():
    """`activo` SIN `mp_sincronizado_en` (fila migrada): manda la fecha, no la traza."""
    assert suscripciones_mp.primer_cobro_incluido_en_apertura(
        _SesionFalsa(),
        suscripcion=_suscripcion(sincronizada=False),
        pago=_pago(pagado_en=AHORA - timedelta(days=9))) is False


@pytest.mark.parametrize("dias", [0, 1, 2, -1, -2])
def test_la_tolerancia_es_de_dos_dias(dias):
    assert suscripciones_mp.primer_cobro_incluido_en_apertura(
        _SesionFalsa(), suscripcion=_suscripcion(),
        pago=_pago(pagado_en=AHORA + timedelta(days=dias))) is True


@pytest.mark.parametrize("dias", [3, -3, 10, 40])
def test_fuera_de_la_tolerancia_es_el_mes_siguiente(dias):
    """Un cobro que llega días después es un mes nuevo: tiene que EXTENDER (D3)."""
    assert suscripciones_mp.primer_cobro_incluido_en_apertura(
        _SesionFalsa(), suscripcion=_suscripcion(),
        pago=_pago(pagado_en=AHORA + timedelta(days=dias))) is False


def test_un_segundo_cobro_nunca_esta_incluido():
    """Con otro cobro aprobado en la fila, este es el mes siguiente."""
    assert suscripciones_mp.primer_cobro_incluido_en_apertura(
        _SesionFalsa(hay_otro_aprobado=True), suscripcion=_suscripcion(),
        pago=_pago()) is False


@pytest.mark.parametrize("estado", ["en_proceso", "pendiente", "rechazado"])
def test_un_cobro_no_aprobado_no_esta_incluido(estado):
    assert suscripciones_mp.primer_cobro_incluido_en_apertura(
        _SesionFalsa(), suscripcion=_suscripcion(),
        pago=_pago(estado=estado)) is False


def test_sin_fecha_de_cobro_no_se_adivina():
    """Sin `pagado_en` y con la apertura hecha no se puede afirmar nada."""
    assert suscripciones_mp.primer_cobro_incluido_en_apertura(
        _SesionFalsa(), suscripcion=_suscripcion(),
        pago=_pago(pagado_en=None)) is False


def test_el_pago_actual_se_excluye_de_la_busqueda():
    """Al re-marcar un cobro existente, su propia fila no cuenta como "otro"."""
    pago = _pago(id_=9)
    sesion = _SesionFalsa(hay_otro_aprobado=False)

    assert suscripciones_mp.primer_cobro_incluido_en_apertura(
        sesion, suscripcion=_suscripcion(), pago=pago,
        excluir_pago_id=pago.id) is True


# ── La marca en el pago (JSON existente, sin columnas nuevas) ───────────────
def test_la_marca_guardada_explica_por_que_no_extensiono():
    pago = _pago()

    suscripciones_mp._marcar_renovacion(
        pago, aplicada=True,
        motivo=suscripciones_mp.MOTIVO_INCLUIDO_EN_APERTURA)

    assert pago.detalle_json["renovacion_aplicada"] is True
    assert suscripciones_mp.estado_renovacion(pago) == \
        suscripciones_mp.RENOVACION_APLICADA
    assert suscripciones_mp.estado_motivo_renovacion(pago) == "incluido_en_apertura"


def test_remarcar_aplicada_conserva_el_motivo():
    """`scheduled` -> `processed` vuelve a marcar: el motivo no se puede perder."""
    pago = _pago()
    suscripciones_mp._marcar_renovacion(
        pago, aplicada=True,
        motivo=suscripciones_mp.MOTIVO_INCLUIDO_EN_APERTURA)

    suscripciones_mp._marcar_renovacion(pago, aplicada=True)

    assert suscripciones_mp.estado_motivo_renovacion(pago) == "incluido_en_apertura"


def test_marcar_pendiente_limpia_el_motivo():
    pago = _pago()
    suscripciones_mp._marcar_renovacion(
        pago, aplicada=True,
        motivo=suscripciones_mp.MOTIVO_INCLUIDO_EN_APERTURA)

    suscripciones_mp._marcar_renovacion(pago, aplicada=False)

    assert suscripciones_mp.estado_motivo_renovacion(pago) is None

