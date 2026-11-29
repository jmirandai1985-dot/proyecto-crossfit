"""Botón "Ver WOD" de las tarjetas reservables del alumno — guard de fuente.

Qué fija este archivo (guard del FRONTEND, sin red, sin base y sin navegador):

  A. Las DOS grillas reservables pintan el botón cuando la clase trae `wod_id`:
     la móvil (`GrillaReservaClasesMobile`, que montan el Inicio móvil y la
     pestaña "Agendar Reserva") y la de escritorio (`GrillaReservaClases`, que
     montan el Inicio ≥768px y "Agendar Reserva" ≥768px).
  B. El texto del botón es SIEMPRE "Ver WOD": el título del WOD (`wod_titulo`)
     NO se usa como etiqueta. Antes el Inicio lo pintaba como texto muerto y
     una clase con WOD sin título no mostraba NADA (la tarjeta quedaba sin
     línea de WOD ni botón).
  C. Sin `onVerWod` no se pinta nada: `onVerWod` es lo que abre
     `WodDetalleModal`, así que no se deja un botón que no lleva a ningún lado.
  D. El Inicio le pasa `onVerWod` a su grilla (antes no lo hacía: por eso el
     alumno no podía abrir el detalle del WOD desde el Inicio) y el Dashboard
     del alumno monta el modal con el MISMO patrón de "Agendar Reserva":
     `useWodDetalle(claseWod?.wod_id)`.

Correr (aislado):
    py -3.12 -m pytest backend/tests/test_wod_en_grilla_alumno_front.py -q --noconftest
"""
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]          # .../proyecto-crossfit
INICIO = "frontend/src/pages/alumno/InicioMobile.jsx"
DASHBOARD = "frontend/src/pages/alumno/Dashboard.jsx"
RESERVAS = "frontend/src/pages/alumno/AgendarReserva.jsx"
GRILLA_MOVIL = "frontend/src/components/GrillaReservaClasesMobile.jsx"
GRILLA_DESKTOP = "frontend/src/components/GrillaReservaClases.jsx"


def _fuente(relativa: str) -> str:
    return (RAIZ / relativa).read_text(encoding="utf-8")


def _elemento(fuente: str, apertura: str) -> str:
    """Fuente del elemento JSX desde su apertura hasta `/>` (suficiente para
    comprobar qué props recibe). Falla si el elemento no está o no cierra."""
    inicio = fuente.index(apertura)
    fin = fuente.index("/>", inicio)
    return fuente[inicio:fin]


# ── A. Las dos grillas pintan el botón ──────────────────────────────────────
def test_a_grilla_movil_pinta_ver_wod_cuando_la_clase_tiene_wod():
    fuente = _fuente(GRILLA_MOVIL)
    assert "{clase.wod_id && onVerWod && (" in fuente, \
        "el botón depende de `wod_id` (la clase tiene WOD) y de `onVerWod`"
    assert "onClick={() => onVerWod(clase)}" in fuente, \
        "el botón abre el detalle de ESA clase"
    assert 'data-testid={`ver-wod-${clase.id}`}' in fuente
    assert 'className="cw"' in fuente, \
        "conserva la línea de la tarjeta (CSS `.ub-inicio .clase .cw`)"


def test_a_grilla_escritorio_pinta_ver_wod_cuando_la_clase_tiene_wod():
    fuente = _fuente(GRILLA_DESKTOP)
    assert "{clase.wod_id && onVerWod && (" in fuente
    assert "onClick={() => onVerWod(clase)}" in fuente
    assert 'data-testid={`ver-wod-${clase.id}`}' in fuente


# ── B. El texto es "Ver WOD", nunca el título ───────────────────────────────
def test_b_el_texto_del_boton_es_siempre_ver_wod():
    for relativa in (GRILLA_MOVIL, GRILLA_DESKTOP):
        fuente = _fuente(relativa)
        assert "Ver WOD" in fuente, f"{relativa} no muestra el botón"
        assert "wod_titulo" not in fuente, \
            f"{relativa} usa el título del WOD: la etiqueta es siempre 'Ver WOD'"
        assert "tituloWod" not in fuente, \
            f"{relativa} todavía deriva la etiqueta del título"


def test_b_sin_onverwod_no_queda_un_texto_muerto():
    for relativa in (GRILLA_MOVIL, GRILLA_DESKTOP):
        fuente = _fuente(relativa)
        # El viejo respaldo pintaba el título en un <span> cuando no había acción.
        assert '<span className="cw">' not in fuente
        assert "🏋️" not in fuente, "la etiqueta del botón es sólo el texto 'Ver WOD'"


# ── C. El Inicio móvil recibe y pasa `onVerWod` ─────────────────────────────
def test_c_inicio_movil_declara_y_pasa_onverwod():
    fuente = _fuente(INICIO)
    inicio_firma = fuente.index("const InicioMobile = ({")
    firma = fuente[inicio_firma:fuente.index("}) => {", inicio_firma)]
    assert "onVerWod" in firma, \
        "InicioMobile declara la prop `onVerWod`"
    grilla = _elemento(fuente, "<GrillaReservaClasesMobile")
    assert "onVerWod={onVerWod}" in grilla, \
        "el Inicio móvil pasa `onVerWod` a la grilla compartida"


# ── D. El Dashboard del alumno abre el modal ────────────────────────────────
def test_d_dashboard_importa_y_monta_el_modal_del_wod():
    fuente = _fuente(DASHBOARD)
    assert "import WodDetalleModal from '../../components/WodDetalleModal';" in fuente
    assert "useWodDetalle" in fuente, "el detalle se pide a GET /wods/{id}"
    assert "useWodDetalle(claseWod?.wod_id)" in fuente, \
        "el id del detalle es `clase.wod_id` (nunca el título)"
    assert "const [claseWod, setClaseWod] = useState(null);" in fuente
    modal = _elemento(fuente, "<WodDetalleModal")
    for prop in ("wod={wodDetalleQ.data || null}", "clase={claseWod}",
                 "loading={wodDetalleQ.isPending}", "onClose={() => setClaseWod(null)}"):
        assert prop in modal, f"el modal no recibe {prop}"
    assert "No se pudo cargar el WOD de esta clase." in modal


def test_d_dashboard_pasa_onverwod_a_las_dos_grillas():
    fuente = _fuente(DASHBOARD)
    assert fuente.count("onVerWod={setClaseWod}") == 2, \
        "el Inicio (móvil y escritorio) abre el WOD con el mismo estado"
    assert "onVerWod={setClaseWod}" in _elemento(fuente, "<InicioMobile")
    grilla_desktop = fuente[fuente.index("<GrillaReservaClases"):]
    assert "onVerWod={setClaseWod}" in grilla_desktop[:grilla_desktop.index("/>")]


def test_d_agendar_reserva_sigue_abriendo_el_mismo_modal():
    fuente = _fuente(RESERVAS)
    assert "useWodDetalle(claseWod?.wod_id)" in fuente
    assert fuente.count("onVerWod={setClaseWod}") == 2, \
        "la pestaña Reservas usa el botón en móvil y en escritorio"
    assert "<WodDetalleModal" in fuente
