"""Filtro por disciplina de "Clases disponibles" — guard de fuente.

Qué fija este archivo (guard de fuente del FRONTEND, sin red y sin base):

  A. Los chips se pintan DENTRO de la sección de clases (el ancla por defecto
      `#ub-clases` de "Reservar otra clase") y ANTES de la lista de clases del día.
      El bloque vive en el componente COMPARTIDO `GrillaReservaClasesMobile.jsx`,
      que montan el Inicio móvil y la pestaña "Agendar Reserva".
  B. El filtro se aplica a la LISTA del día (`clasesFiltradas`) y NO a la rejilla
      de 7 días: el contador de cada día sigue saliendo de `clasesPorDia[...]`
      (el TOTAL de clases de ese día), que es justo lo que se pidió.
  C. El control NO se duplica: las dos pantallas usan el mismo componente
      (`components/FiltroDisciplina.jsx`) y la misma lógica
      (`hooks/useFiltroDisciplina` + `utils/filtroDisciplina`).
  D. El Inicio sigue siendo SÓLO móvil: se pinta bajo `<div className="md:hidden">`
      del Dashboard del alumno. El filtro de "Mis Reservas" ya NO se esconde en
      desktop: se ve como una fila de chips que envuelve (`md:flex-wrap`), a
      diferencia de la versión anterior que lo ocultaba con `md:hidden`.

Correr (aislado):
    cd backend && py -3.12 -m pytest tests/test_filtro_disciplina_inicio_front.py -q --noconftest
"""
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]          # .../proyecto-crossfit
INICIO = "frontend/src/pages/alumno/InicioMobile.jsx"
GRILLA = "frontend/src/components/GrillaReservaClasesMobile.jsx"
RESERVAS = "frontend/src/pages/alumno/MisReservas.jsx"
COMPONENTE = "frontend/src/components/FiltroDisciplina.jsx"
HOOK = "frontend/src/hooks/useFiltroDisciplina.js"
UTIL = "frontend/src/utils/filtroDisciplina.js"
DASHBOARD = "frontend/src/pages/alumno/Dashboard.jsx"
CSS = "frontend/src/pages/alumno/inicioMobile.css"


def _fuente(relativa: str) -> str:
    return (RAIZ / relativa).read_text(encoding="utf-8")


def test_a_los_chips_viven_dentro_de_la_seccion_y_antes_de_la_lista():
    fuente = _fuente(GRILLA)
    # El Inicio móvil ya no pinta la lista inline: monta el bloque compartido.
    assert "<GrillaReservaClasesMobile" in _fuente(INICIO)
    seccion = fuente.index("id={id}")
    cierre_lista = fuente.index('<div className="clases">')
    chips = fuente.index("<FiltroDisciplina")
    assert seccion < chips < cierre_lista, \
        "los chips van dentro de la sección de clases y antes de la lista del día"
    # El ancla por defecto es la de "Reservar otra clase" (#ub-clases).
    assert "id = 'ub-clases'," in fuente
    # Orden del mockup: CrossFit primero (insignia resaltada), el resto, "Todas"
    # al final. El chip activo se marca con aria-pressed.
    assert "aria-pressed={activo}" in _fuente(COMPONENTE)
    assert "ordenarChips(disciplinas)" in _fuente(COMPONENTE)
    assert "esInsignia(disciplina)" in _fuente(COMPONENTE)
    util = _fuente(UTIL)
    assert "export const DISCIPLINA_INSIGNIA = 'crossfit';" in util
    assert "export const ordenarChips" in util
    assert "return [...insignia, ...resto, TODAS];" in util
    assert "lista.filter((d) => esInsignia(d))" in util


def test_b_el_filtro_aplica_a_la_lista_del_dia_y_no_a_la_rejilla_de_7_dias():
    fuente = _fuente(GRILLA)
    # La lista del día se filtra (y después se combina con la franja horaria)…
    assert "const clasesFiltradas = filtrarPorDisciplina(clasesDelDia, filtroClases);" in fuente
    assert "clasesFiltradasPorFranja.map((clase) => {" in fuente
    # …y la lista CRUDA del día ya no se pinta sin filtrar.
    assert "clasesDelDia.map((clase) => {" not in fuente
    # La rejilla de 7 días sigue contando el TOTAL de clases de cada día: su
    # contador sale de `clasesPorDia` y no de una lista filtrada.
    assert "const n = (clasesPorDia[d.fecha] || []).length;" in fuente
    assert "clasesPorDia[d.fecha].filter" not in fuente
    assert "filtrarPorDisciplina(clasesPorDia" not in fuente
    # Se filtra una copia: el filtro nunca muta la lista del día.
    assert "filtrarPorDisciplina = (filas, filtro) => (" in _fuente(UTIL)


def test_c_el_control_no_se_duplica_entre_las_dos_pantallas():
    grilla = _fuente(GRILLA)
    reservas = _fuente(RESERVAS)
    for pantalla in (grilla, reservas):
        assert "import FiltroDisciplina from" in pantalla
        assert "useFiltroDisciplina(" in pantalla
    # Ni chips propios ni sessionStorage suelto: la lógica vive en un solo módulo.
    assert 'className="md:hidden flex gap-2 overflow-x-auto pb-1"' not in grilla
    assert "sessionStorage" not in reservas
    assert "sessionStorage" not in grilla
    # Cada pantalla recuerda su última disciplina con su propia clave.
    assert "CLAVE_FILTRO_INICIO" in grilla and "CLAVE_FILTRO_RESERVAS" in reservas
    util = _fuente(UTIL)
    assert "export const CLAVE_FILTRO_INICIO = 'ub-inicio.disciplina';" in util
    assert "export const CLAVE_FILTRO_RESERVAS = 'misReservas.disciplina';" in util


def test_d_el_inicio_sigue_siendo_solo_movil_regla_de_oro_768():
    # El Inicio móvil entero se pinta bajo <768px (el layout ≥768px no cambia).
    assert '<div className="md:hidden">' in _fuente(DASHBOARD)
    assert '<div className="hidden md:block">' in _fuente(DASHBOARD)
    # El filtro de "Mis Reservas" ya no se oculta en desktop: se ve como una fila
    # normal de chips que envuelve (ver el docstring de `FiltroDisciplina`).
    componente = _fuente(COMPONENTE)
    assert "md:flex-wrap" in componente
    assert "md:hidden" not in componente
    # Chips ≥44px de alto (objetivo táctil) en las dos pieles.
    assert "min-h-11" in componente                 # claro (Tailwind: 44px)
    assert "min-height: 44px;" in _fuente(CSS)      # ub (.ub-inicio)
