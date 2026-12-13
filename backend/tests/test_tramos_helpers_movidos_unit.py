"""Las piezas compartidas del motor viejo viven ahora en el motor de tramos.

La limpieza del 13/12/2026 borró `promociones_referidos_service.py`, pero el
flujo VIVO (tramos) usaba piezas suyas. Este test fija, sin BD:

  * que esas piezas estén definidas en `tramos_referidos_service` (no importadas
    de un módulo que ya no existe);
  * que `evaluar_y_notificar` siga enviando los premios por `_enviar_correos`
    de ESTE módulo (el correo al admin no se perdió con la mudanza).

    cd backend && py -3.12 -m pytest tests/test_tramos_helpers_movidos_unit.py -q --noconftest
"""
import importlib.util
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services import tramos_referidos_service as svc  # noqa: E402

NOMBRES = (
    "DIAS_PREMIO_MES_GRATIS",
    "ErrorPromocion",
    "_texto_decimal",
    "texto_premio",
    "dias_de_extension",
    "_suscripcion_a_extender",
    "_enviar_correos",
)

FUNCIONES = (
    "texto_premio",
    "dias_de_extension",
    "_texto_decimal",
    "_suscripcion_a_extender",
    "_enviar_correos",
)


def test_las_piezas_movidas_viven_en_el_motor_de_tramos():
    for nombre in NOMBRES:
        assert hasattr(svc, nombre), f"falta {nombre} en tramos_referidos_service"


def test_las_piezas_estan_definidas_aca_y_no_reexportadas():
    assert svc.ErrorPromocion.__module__ == svc.__name__
    for nombre in FUNCIONES:
        funcion = getattr(svc, nombre)
        assert funcion.__module__ == svc.__name__, \
            f"{nombre} se reexporta desde {funcion.__module__}"


def test_el_servicio_viejo_ya_no_existe():
    assert importlib.util.find_spec(
        "app.services.promociones_referidos_service") is None


def test_el_motor_de_tramos_no_importa_el_servicio_viejo():
    fuente = Path(svc.__file__).read_text(encoding="utf-8")
    assert "promociones_referidos_service" not in fuente


def test_evaluar_y_notificar_usa_el_helper_de_este_modulo(monkeypatch):
    """El flujo vivo entrega los premios al `_enviar_correos` LOCAL."""
    premio = {"premio_id": 1, "es_consuelo": False, "aplicado": True}
    avisos = []
    correos = []

    class _SesionFalsa:
        def __init__(self):
            self.commits = 0

        def commit(self):
            self.commits += 1

    monkeypatch.setattr(svc, "evaluar_ciclos", lambda *args, **kwargs: [premio])
    monkeypatch.setattr(svc, "_notificar",
                        lambda db, premios: avisos.append(premios) or 1)
    monkeypatch.setattr(svc, "_enviar_correos",
                        lambda premios: correos.append(premios) or len(premios))

    db = _SesionFalsa()
    resultado = svc.evaluar_y_notificar(db)

    assert db.commits == 1, "el premio se guarda ANTES de avisar"
    assert avisos == [[premio]], "la campana del admin usa los premios del ciclo"
    assert correos == [[premio]], "el correo sale por el helper local"
    assert resultado["nuevos"] == 1
    assert resultado["avisos_campana"] == 1
    assert resultado["correos"] == 1
