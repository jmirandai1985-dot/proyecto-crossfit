"""`buscar_suscripcion` ya NO resuelve una suscripción por `payer_email`.

El tercer fallback (`_suscripcion_por_correo`) se eliminó el 2026-12-05: el correo no
identifica una suscripción ni un box, y un vínculo por correo podía mover la
suscripción de otro tenant. Quedan sólo dos caminos, en este orden:
  1. `suscripciones.mp_preapproval_id` (el vínculo que se guarda la primera vez),
  2. `preapproval.external_reference` (`sus:<id>` o el id pelado).

Sin coincidencia se devuelve `(None, None)` y el caso queda en el log
(`procesar_preapproval` lo traduce a `sin_suscripcion` + 200).

Sin base y sin red: la sesión es un doble que registra QUÉ modelos se consultan.

Correr desde `backend/`:
    py -3.12 -m pytest tests/test_buscar_suscripcion_sin_correo.py -q --noconftest
"""
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.models.suscripcion import Suscripcion  # noqa: E402
from app.models.usuario import Usuario  # noqa: E402
from app.services import suscripciones_mp  # noqa: E402


class _ConsultaEspia:
    def __init__(self, fila):
        self._fila = fila

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def first(self):
        return self._fila


class _SesionEspia:
    """Sesión de mentira: registra los modelos consultados y devuelve filas dadas."""

    def __init__(self, filas=()):
        self.modelos = []
        self._filas = list(filas)

    def query(self, *entidades):
        self.modelos.extend(entidades)
        return _ConsultaEspia(self._filas.pop(0) if self._filas else None)


SUSCRIPCION = Suscripcion(id=77, tenant_id=1, usuario_id=55, plan_id=3)


def _preapproval(**extra):
    datos = {
        "id": "pre-123",
        "status": "authorized",
        "external_reference": None,
        "payer_email": "alumno@test.com",
    }
    datos.update(extra)
    return datos


def test_sin_id_ni_referencia_no_se_toma_una_suscripcion_por_correo():
    """El alumno existe y el correo coincide… y aun así NO se vincula nada."""
    sesion = _SesionEspia(filas=[])          # ninguna de las dos búsquedas acierta

    suscripcion, via = suscripciones_mp.buscar_suscripcion(
        sesion, _preapproval())

    assert suscripcion is None
    assert via is None
    assert Usuario not in sesion.modelos, (
        "no se puede buscar la suscripción por correo del pagador")
    # Una sola consulta: sin `external_reference` la segunda búsqueda ni se intenta.
    assert sesion.modelos == [Suscripcion]


def test_se_vincula_por_el_id_de_preapproval_guardado():
    sesion = _SesionEspia(filas=[SUSCRIPCION])

    suscripcion, via = suscripciones_mp.buscar_suscripcion(sesion, _preapproval())

    assert suscripcion is SUSCRIPCION
    assert via == suscripciones_mp.VIA_PREAPPROVAL
    assert sesion.modelos == [Suscripcion], "con el id no hace falta otra consulta"


def test_se_vincula_por_external_reference_cuando_no_hay_id_guardado():
    sesion = _SesionEspia(filas=[None, SUSCRIPCION])

    suscripcion, via = suscripciones_mp.buscar_suscripcion(
        sesion, _preapproval(external_reference="sus:77"))

    assert suscripcion is SUSCRIPCION
    assert via == suscripciones_mp.VIA_REFERENCIA


def test_una_referencia_invalida_no_dispara_otra_consulta():
    """`external_reference` basura: se descarta sin ir a la base (ni por correo)."""
    sesion = _SesionEspia(filas=[])

    suscripcion, via = suscripciones_mp.buscar_suscripcion(
        sesion, _preapproval(external_reference="../../users/me"))

    assert (suscripcion, via) == (None, None)
    assert sesion.modelos == [Suscripcion], "la referencia inválida no consulta"


def test_ya_no_existe_el_helper_por_correo():
    """Guarda del borrado: si alguien lo reintroduce, avisa."""
    assert not hasattr(suscripciones_mp, "_suscripcion_por_correo")
    assert not hasattr(suscripciones_mp, "VIA_CORREO")
