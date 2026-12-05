"""El cobro recurrente APROBADO escribe su ingreso en caja UNA sola vez (hallazgo #4).

Antes el cobro mensual de Mercado Pago quedaba en `pagos` pero NO en
`transacciones_financieras` (la caja sólo la escribían la aprobación manual y el
alta del mesón): el plan renovado por débito automático no aparecía en los
reportes de ingreso.

Regla nueva: `_registrar_ingreso_cobro` crea la transacción
(`categoria='membresia'`, `referencia_tipo='suscripcion'`) en la MISMA transacción
del cobro —no commitea— y es IDEMPOTENTE por `external_reference` del cobro:

  * si el ingreso de ese cobro ya existe, no inserta nada (reintento de MP,
    segunda pasada de la conciliación);
  * si no existe, inserta UNA fila con el monto del cobro y sin commitear.

Sin base: la sesión es un doble (`_SesionFalsa`) que responde la búsqueda por
`descripcion` como lo haría el `contains(...)` real.

Correr (aislado, sin servidor ni suite completa):
    cd backend && py -3.12 -m pytest tests/test_ingreso_cobro_recurrente.py -q --noconftest
"""
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.models.pago import Pago                        # noqa: E402
from app.models.suscripcion import (                    # noqa: E402
    EstadoSuscripcion, Suscripcion,
)
from app.models.transaccion_financiera import TransaccionFinanciera  # noqa: E402
from app.services import suscripciones_mp               # noqa: E402

TENANT = 1
USUARIO = 55
SUSCRIPCION = 77
REFERENCIA = "ap:cobro-abc123"


class _Consulta:
    """Cadena `query(...).filter(...).first()` de mentira."""

    def __init__(self, resultado):
        self._resultado = resultado

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        return self._resultado


class _SesionFalsa:
    """Sesión de mentira: devuelve el ingreso existente (o nada) y anota los INSERT."""

    def __init__(self, *, ingreso_existente=None):
        self.ingreso_existente = ingreso_existente
        self.agregados = []
        self.commits = 0

    def query(self, _modelo):
        return _Consulta(self.ingreso_existente)

    def add(self, objeto):
        self.agregados.append(objeto)

    def commit(self):
        self.commits += 1


def _pago(monto=44000, referencia=REFERENCIA):
    return Pago(
        id=9, tenant_id=TENANT, usuario_id=USUARIO, concepto="membresia",
        referencia_tipo="suscripcion", referencia_id=SUSCRIPCION,
        monto_clp=monto, moneda="CLP", estado="aprobado",
        proveedor="mercadopago", external_reference=referencia)


def _suscripcion():
    ahora = datetime.now(timezone.utc)
    return Suscripcion(id=SUSCRIPCION, tenant_id=TENANT, usuario_id=USUARIO,
                       plan_id=3, estado=EstadoSuscripcion.activo,
                       fecha_inicio=ahora, fecha_expiracion=ahora)


def test_el_primer_aviso_crea_el_ingreso_sin_commitear():
    """La transacción del cobro es del llamador: este helper NO commitea."""
    sesion = _SesionFalsa()

    creado = suscripciones_mp._registrar_ingreso_cobro(
        sesion, _pago(), _suscripcion())

    assert creado is True
    assert sesion.commits == 0, "el ingreso tiene que ir en la transacción del cobro"
    assert len(sesion.agregados) == 1
    ingreso = sesion.agregados[0]
    assert isinstance(ingreso, TransaccionFinanciera)
    assert ingreso.tenant_id == TENANT
    assert ingreso.tipo == "ingreso"
    assert ingreso.categoria == "membresia"
    assert ingreso.referencia_tipo == "suscripcion"
    assert ingreso.referencia_id == SUSCRIPCION
    assert ingreso.monto == 44000
    # La referencia del cobro viaja en la descripción: es la clave de idempotencia.
    assert REFERENCIA in ingreso.descripcion


def test_el_reintento_del_mismo_cobro_no_duplica_el_ingreso():
    """Hallazgo #4: idempotente por `external_reference`."""
    existente = type("FilaIngreso", (), {"id": 321})()
    sesion = _SesionFalsa(ingreso_existente=existente)

    creado = suscripciones_mp._registrar_ingreso_cobro(
        sesion, _pago(), _suscripcion())

    assert creado is False
    assert sesion.agregados == []
    assert sesion.commits == 0


@pytest.mark.parametrize("referencia", ["", None])
def test_sin_referencia_no_se_escribe_nada(referencia):
    """Sin clave de idempotencia no se inventa un ingreso (se duplicaría)."""
    sesion = _SesionFalsa()

    assert suscripciones_mp._registrar_ingreso_cobro(
        sesion, _pago(referencia=referencia), _suscripcion()) is False
    assert sesion.agregados == []


def test_un_monto_invalido_no_crea_ingreso():
    sesion = _SesionFalsa()

    assert suscripciones_mp._registrar_ingreso_cobro(
        sesion, _pago(monto=0), _suscripcion()) is False
    assert sesion.agregados == []


def test_dos_cobros_distintos_son_dos_ingresos():
    """Cada cobro mensual es plata nueva: la idempotencia es POR referencia."""
    primero = _SesionFalsa()
    segundo = _SesionFalsa()

    assert suscripciones_mp._registrar_ingreso_cobro(
        primero, _pago(referencia="ap:cobro-1"), _suscripcion()) is True
    assert suscripciones_mp._registrar_ingreso_cobro(
        segundo, _pago(referencia="ap:cobro-2"), _suscripcion()) is True
    assert "ap:cobro-1" in primero.agregados[0].descripcion
    assert "ap:cobro-2" in segundo.agregados[0].descripcion
