"""`pagos.pagado_en` usa la FECHA REAL del cobro (hallazgo #24).

BUG: `_completar_pago` escribía `pagado_en` con `cobro.date_created`, que es
cuándo se CREÓ el cobro programado (puede ser días antes del débito). El campo
tiene que ser el instante en que entró la plata:

    1. `payment.date_approved`
    2. `cobro.debit_date`
    3. `cobro.date_created`

Sin red y sin base: `_completar_pago` sólo escribe atributos sobre una fila
`Pago` en memoria.

Correr (aislado, sin servidor ni suite completa):
    cd backend && py -3.12 -m pytest tests/test_pagado_en_fecha_cobro.py -q --noconftest
"""
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.models.pago import Pago                    # noqa: E402
from app.services import suscripciones_mp           # noqa: E402

CREADO = "2026-10-31T10:00:00.000-04:00"       # cuándo se programó el cobro
DEBITO = "2026-11-01T00:00:00.000-04:00"       # cuándo MP intentó debitarlo
APROBADO = "2026-11-05T09:30:00.000-04:00"     # cuándo entró la plata


def _fecha(valor):
    return datetime.fromisoformat(valor.replace("Z", "+00:00"))


def _pago():
    return Pago(id=1, tenant_id=1, usuario_id=2, concepto="membresia",
                referencia_tipo="suscripcion", referencia_id=3, monto_clp=44000,
                moneda="CLP", estado="aprobado",
                external_reference="ap:cobro-1")


def _cobro(**extra):
    datos = {
        "id": "cobro-1",
        "preapproval_id": "preap-1",
        "status": "processed",
        "transaction_amount": 44000,
        "currency_id": "CLP",
        "date_created": CREADO,
        "debit_date": DEBITO,
        "payment": {"id": "555", "status": "approved",
                    "status_detail": "accredited",
                    "payment_method_id": "visa",
                    "payment_type_id": "credit_card",
                    "date_approved": APROBADO},
    }
    datos.update(extra)
    return datos


def test_usa_la_fecha_de_aprobacion_del_pago():
    """Los TRES campos vienen distintos: manda `payment.date_approved`."""
    pago = _pago()

    suscripciones_mp._completar_pago(pago, _cobro(), "aprobado")

    assert pago.pagado_en == _fecha(APROBADO)
    assert pago.pagado_en != _fecha(DEBITO)
    assert pago.pagado_en != _fecha(CREADO)


def test_sin_date_approved_usa_debit_date():
    cobro = _cobro()
    cobro["payment"] = {k: v for k, v in cobro["payment"].items()
                        if k != "date_approved"}
    pago = _pago()

    suscripciones_mp._completar_pago(pago, cobro, "aprobado")

    assert pago.pagado_en == _fecha(DEBITO)
    assert pago.pagado_en != _fecha(CREADO)


def test_sin_date_approved_ni_debit_date_usa_date_created():
    cobro = _cobro(debit_date=None)
    cobro["payment"] = {k: v for k, v in cobro["payment"].items()
                        if k != "date_approved"}
    pago = _pago()

    suscripciones_mp._completar_pago(pago, cobro, "aprobado")

    assert pago.pagado_en == _fecha(CREADO)


def test_sin_ninguna_fecha_usa_ahora(monkeypatch):
    """MP nunca debería no mandar ninguna: si pasa, no se deja `pagado_en` en NULL."""
    cobro = {"id": "cobro-1", "status": "processed",
             "transaction_amount": 44000, "currency_id": "CLP"}
    pago = _pago()
    antes = suscripciones_mp.ahora_santiago()

    suscripciones_mp._completar_pago(pago, cobro, "aprobado")

    assert pago.pagado_en is not None
    assert abs(pago.pagado_en - antes) < timedelta(minutes=1)


def test_no_pisa_una_fecha_ya_escrita():
    """`pagado_en` es el gate de la renovación: se escribe UNA sola vez."""
    pago = _pago()
    fija = _fecha(APROBADO)
    pago.pagado_en = fija

    suscripciones_mp._completar_pago(pago, _cobro(), "aprobado")

    assert pago.pagado_en == fija


@pytest.mark.parametrize("estado", ["en_proceso", "pendiente", "rechazado"])
def test_un_cobro_no_aprobado_no_lleva_pagado_en(estado):
    pago = _pago()

    suscripciones_mp._completar_pago(pago, _cobro(), estado)

    assert pago.pagado_en is None


def test_el_snapshot_guarda_la_fecha_de_aprobacion():
    """Auditoría: la fecha del cobro queda en `detalle_json` sin volver a MP."""
    snapshot = suscripciones_mp._snapshot(_cobro())

    assert snapshot["payment"]["date_approved"] == APROBADO
    assert snapshot["debit_date"] == DEBITO
