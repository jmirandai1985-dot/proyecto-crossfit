"""Fase 2b — pruebas PURAS (sin BD ni red) de los desgloses nuevos.

Verifican que (1) TODOS los endpoints de desglose nuevos existen y están
registrados, (2) sus funciones sólo referencian nombres definidos (regresión del
bug `text` vs `sql_text`), y (3) las funciones compartidas nuevas son importables.

    cd backend && py -3.12 -m pytest tests/test_kpis_desglose_fase2b_unit.py -q --noconftest
"""
import builtins
import dis
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import kpis, kpis_populate  # noqa: E402
from app.services import metricas_service  # noqa: E402

RUTAS_NUEVAS = {
    "/desglose/clases": "desglose_clases",
    "/desglose/asistencias": "desglose_asistencias",
    "/desglose/reservas": "desglose_reservas",
    "/desglose/cancelaciones": "desglose_cancelaciones",
    "/desglose/ocupacion": "desglose_ocupacion",
    "/desglose/asistencia": "desglose_asistencia",
    "/desglose/ingresos-membresia": "desglose_ingresos_membresia",
    "/desglose/activos": "desglose_activos",
    "/desglose/riesgo": "desglose_riesgo",
    "/desglose/conversion": "desglose_conversion",
}


def test_endpoints_nuevos_registrados():
    rutas = {r.path for r in kpis.router.routes}
    for ruta in RUTAS_NUEVAS:
        assert any(ruta in r for r in rutas), f"falta la ruta {ruta}"


def _globals_cargados(func):
    return {ins.argval for ins in dis.get_instructions(func)
            if ins.opname == "LOAD_GLOBAL"}


def test_endpoints_solo_usan_nombres_definidos():
    """Regresión F821: cada endpoint de desglose nuevo referencia sólo nombres del
    módulo `kpis` o builtins (evita `NameError: text is not defined`)."""
    for nombre in RUTAS_NUEVAS.values():
        func = getattr(kpis, nombre)
        for g in _globals_cargados(func):
            assert hasattr(kpis, g) or hasattr(builtins, g), (
                f"{nombre}: nombre global no definido: {g}")
        # `text` NO debe usarse (el alias del módulo es `sql_text`).
        assert "text" not in _globals_cargados(func), (
            f"{nombre}: usa `text` en vez de `sql_text`")


def test_funciones_compartidas_nuevas_existen():
    assert hasattr(metricas_service, "ingresos_categoria")
    assert hasattr(kpis_populate, "calcular_actividad_mes")
    assert hasattr(kpis_populate, "listar_cohorte_prueba")
    # Las claves que devuelve la actividad del mes (contrato del desglose).
    import inspect
    src = inspect.getsource(kpis_populate.calcular_actividad_mes)
    for clave in ("clases_ejecutadas", "asistentes", "reservas_confirmadas",
                  "cancelaciones", "ocupacion_promedio", "asistencia_promedio"):
        assert clave in src, f"calcular_actividad_mes no devuelve {clave}"
