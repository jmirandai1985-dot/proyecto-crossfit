"""Guard de FUENTE: la asistencia quedó en UNA pantalla y el Dashboard ya no la duplica.

No usa BD ni red: inspecciona el código del frontend.
  * `/admin/asistencia` es la pantalla única (filtros, contadores, tarjetas, deshacer);
  * el Dashboard y el Inicio móvil NAVEGAN a ella (no abren el resumen viejo);
  * la alerta "N clases de hoy sin coach" sigue existiendo en el Dashboard;
  * la etiqueta "Sin coach" sigue en la tarjeta de cada clase.

    cd backend && py -3.12 -m pytest tests/test_asistencia_pantalla_unificada_front.py -q --noconftest
"""
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
ASISTENCIA = RAIZ / "frontend/src/pages/admin/Asistencia.jsx"
DASHBOARD = RAIZ / "frontend/src/pages/admin/Dashboard.jsx"
MOVIL = RAIZ / "frontend/src/pages/admin/InicioMobileAdmin.jsx"
TARJETA = RAIZ / "frontend/src/components/asistencia/TarjetaClaseAsistencia.jsx"
FILA = RAIZ / "frontend/src/components/asistencia/FilaAlumnoAsistencia.jsx"


def _texto(ruta):
    return ruta.read_text(encoding="utf-8")


def test_la_pantalla_asistencia_es_la_unica_y_tiene_las_piezas():
    src = _texto(ASISTENCIA)
    for pieza in (
        "FiltroDisciplinas", "ContadoresAsistencia", "TarjetaClaseAsistencia",
        "autoRefrescoMs: 45_000", "+ Agregar alumno sin reserva",
        "useDesmarcarAsistenciaReserva",
    ):
        assert pieza in src, f"falta {pieza} en la pantalla de asistencia"
    # Ya no delega en el componente viejo (ese queda para el coach).
    assert "AsistenciaClases" not in src, "la pantalla del admin volvió al componente viejo"


def test_la_tarjeta_muestra_el_estado_y_la_alerta_de_coach():
    tarjeta = _texto(TARJETA)
    fila = _texto(FILA)
    assert "Sin coach" in tarjeta and "sinCoach(clase)" in tarjeta
    assert "Todos asistieron" in tarjeta
    for chip in ("QR ", "etiquetaMarcaManual", "Reservó", "deshacer"):
        assert chip in fila, f"falta el estado {chip} en la fila del alumno"
    assert "puedeDeshacer(reserva.asistencia_via)" in fila, (
        "el boton de deshacer tiene que depender de la via (QR no se deshace)")


def test_el_dashboard_navega_a_asistencia_y_conserva_la_alerta_de_coach():
    src = _texto(DASHBOARD)
    assert src.count("navigate('/admin/asistencia')") >= 2, (
        "las tarjetas Clases de hoy y Asistencia de hoy deben llevar a la pantalla única")
    for muerto in ("PanelAsistenciaHoy", "id=\"clases-hoy\"", "GraficoClasesHoy",
                   "abrirDetalleClase"):
        assert muerto not in src, f"quedó el duplicado viejo: {muerto}"
    assert "clasesDiaSinCoach" in src and "de hoy sin coach" in src, (
        "la alerta compacta de coach no puede desaparecer")


def test_el_inicio_movil_tambien_navega():
    src = _texto(MOVIL)
    assert "mostrarAsistencia" not in src, "el panel viejo de asistencia sigue en móvil"
    assert "navigate('/admin/asistencia')" in src, (
        "la tarjeta móvil Asistencia de hoy debe navegar a la pantalla única")
