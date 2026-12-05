"""El comprobante del cobro se marca DESPUÉS de enviar el correo (hallazgo #20).

BUG: `suscripciones_mp.avisar_comprobante_cobro` escribía
`pagos.detalle_json['comprobante_enviado'] = true` ANTES de mandar el correo. Si
el SMTP fallaba, el cobro quedaba marcado como "comprobante enviado" y el alumno
no lo recibía nunca más (la marca es lo que evita el duplicado).

QUÉ FIJA ESTE ARCHIVO (sin red, sin base y sin correo)
  1. si el envío FALLA, la marca NO queda (y no se commitea nada);
  2. si el envío FUNCIONA, la marca queda en `true` y se commitea;
  3. un segundo intento con la marca puesta no manda el correo otra vez.

La sesión es un doble (`_SesionFalsa`) y `_enviar_correo_aviso` /
`notificar_alumno` se sustituyen: no sale ningún correo ni se toca ninguna BD.

Correr (aislado, sin servidor ni suite completa):
    cd backend && py -3.12 -m pytest tests/test_comprobante_marca_tras_envio.py -q --noconftest
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.models.pago import Pago                       # noqa: E402
from app.models.suscripcion import (                   # noqa: E402
    EstadoSuscripcion, Suscripcion,
)
from app.services import suscripciones_mp             # noqa: E402


class _Consulta:
    """Cadena `query(...).filter(...).first()` de mentira."""

    def __init__(self, resultado):
        self._resultado = resultado

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        return self._resultado


class _SesionFalsa:
    """Sólo lo que usa `avisar_comprobante_cobro`: leer usuario/plan y commitear."""

    def __init__(self, *, usuario, plan):
        self._usuario = usuario
        self._plan = plan
        self.commits = 0

    def query(self, modelo):
        from app.models.plan import Plan
        from app.models.usuario import Usuario
        if modelo is Usuario:
            return _Consulta(self._usuario)
        if modelo is Plan:
            return _Consulta(self._plan)
        return _Consulta(None)

    def add(self, _objeto):          # `notificar_alumno` está mockeado: no se usa
        raise AssertionError("no se esperaba un INSERT en este test")

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass


def _pago(*, renovacion=True, comprobante=None):
    """Cobro recurrente APROBADO, con/sin las marcas de `detalle_json`."""
    datos = {"preapproval_id": "preap-1"}
    if renovacion:
        datos[suscripciones_mp.CLAVE_RENOVACION_APLICADA] = True
    if comprobante is not None:
        datos[suscripciones_mp.CLAVE_COMPROBANTE_ENVIADO] = comprobante
    return Pago(
        id=9, tenant_id=1, usuario_id=55, concepto="membresia",
        referencia_tipo="suscripcion", referencia_id=77, monto_clp=44000,
        moneda="CLP", estado="aprobado", proveedor="mercadopago",
        external_reference="ap:cobro-1", detalle_json=datos)


def _suscripcion():
    ahora = datetime.now(timezone.utc)
    return Suscripcion(
        id=77, tenant_id=1, usuario_id=55, plan_id=3,
        estado=EstadoSuscripcion.activo, fecha_inicio=ahora,
        fecha_expiracion=ahora + timedelta(days=30))


@pytest.fixture
def entorno(monkeypatch):
    """Usuario/plan legibles y campana silenciosa (sin DB ni notificaciones)."""
    usuario = SimpleNamespace(id=55, nombre="Alumna Test",
                              correo="alumna@test.com")
    plan = SimpleNamespace(nombre="Plan Mensual")
    sesion = _SesionFalsa(usuario=usuario, plan=plan)

    monkeypatch.setattr(suscripciones_mp, "notificar_alumno",
                        lambda *a, **k: None)
    correos = {"enviados": 0, "falla": False}

    def _enviar(*_args, **_kwargs):
        if correos["falla"]:
            raise RuntimeError("SMTP caído (simulado)")
        correos["enviados"] += 1

    monkeypatch.setattr(suscripciones_mp, "_enviar_correo_aviso", _enviar)
    return {"sesion": sesion, "correos": correos}


def test_si_el_envio_falla_la_marca_no_queda(entorno):
    """El bug: se marcaba antes de mandar y el alumno se quedaba sin comprobante."""
    entorno["correos"]["falla"] = True
    pago = _pago(renovacion=True)

    enviado = suscripciones_mp.avisar_comprobante_cobro(
        entorno["sesion"], pago, _suscripcion())

    assert enviado is False
    assert suscripciones_mp.comprobante_enviado(pago) is False, (
        "la marca quedó escrita aunque el correo falló: el comprobante no se "
        "reintenta nunca")
    assert pago.detalle_json.get("comprobante_enviado") is not True
    assert entorno["sesion"].commits == 0


def test_si_el_envio_funciona_la_marca_queda(entorno):
    pago = _pago(renovacion=True)

    enviado = suscripciones_mp.avisar_comprobante_cobro(
        entorno["sesion"], pago, _suscripcion())

    assert enviado is True
    assert entorno["correos"]["enviados"] == 1
    assert suscripciones_mp.comprobante_enviado(pago) is True
    assert entorno["sesion"].commits == 1


def test_con_la_marca_puesta_no_se_manda_otra_vez(entorno):
    """Idempotencia: el reintento del webhook no repite el comprobante."""
    pago = _pago(renovacion=True, comprobante=True)

    enviado = suscripciones_mp.avisar_comprobante_cobro(
        entorno["sesion"], pago, _suscripcion())

    assert enviado is False
    assert entorno["correos"]["enviados"] == 0
    assert entorno["sesion"].commits == 0


def test_sin_renovacion_aplicada_no_se_manda_ni_se_marca(entorno):
    pago = _pago(renovacion=False)

    enviado = suscripciones_mp.avisar_comprobante_cobro(
        entorno["sesion"], pago, _suscripcion())

    assert enviado is False
    assert entorno["correos"]["enviados"] == 0
    assert "comprobante_enviado" not in pago.detalle_json
    assert entorno["sesion"].commits == 0


def test_reintento_tras_un_fallo_marca_al_segundo_intento(entorno):
    """El caso completo del hallazgo: falla, queda sin marca, y el reintento la deja."""
    pago = _pago(renovacion=True)
    sesion = entorno["sesion"]

    entorno["correos"]["falla"] = True
    assert suscripciones_mp.avisar_comprobante_cobro(
        sesion, pago, _suscripcion()) is False
    assert suscripciones_mp.comprobante_enviado(pago) is False

    entorno["correos"]["falla"] = False
    assert suscripciones_mp.avisar_comprobante_cobro(
        sesion, pago, _suscripcion()) is True
    assert suscripciones_mp.comprobante_enviado(pago) is True
    assert entorno["correos"]["enviados"] == 1
