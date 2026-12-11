"""Desgloses de PLATA (Fase 1) — pruebas PURAS, sin BD ni red.

Cubren los helpers de fecha/paginación y la etiqueta de ORIGEN del movimiento.
No ejecutan endpoints ni tocan base de datos.

    cd backend && py -3.12 -m pytest tests/test_kpis_desglose_plata_unit.py -q --noconftest
"""
import builtins
import dis
import sys
from datetime import date
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import kpis  # noqa: E402


def test_rangos_desglose_dia():
    inicio, fin = kpis._rangos_desglose("dia", date(2026, 11, 15), None, None)
    assert inicio == date(2026, 11, 15)
    assert fin == date(2026, 11, 15)


def test_rangos_desglose_mes_cierra_ultimo_dia():
    inicio, fin = kpis._rangos_desglose("mes", None, 2026, 11)
    assert inicio == date(2026, 11, 1)
    assert fin == date(2026, 11, 30)


def test_rangos_desglose_mes_febrero_bisiesto_y_normal():
    assert kpis._rangos_desglose("mes", None, 2026, 2)[1] == date(2026, 2, 28)
    assert kpis._rangos_desglose("mes", None, 2028, 2)[1] == date(2028, 2, 29)


def test_paginar_tope_y_defaults():
    filas = list(range(130))
    pg, pp, pagina = kpis._paginar_desglose(filas, 1, 25)
    assert (pg, pp, len(pagina)) == (1, 25, 25)
    assert pagina == list(range(25))
    # por_pagina por encima del tope -> 100
    assert kpis._paginar_desglose(filas, 1, 999)[1] == kpis.DESGLOSE_MAX_FILAS
    # valores basura -> defaults seguros
    assert kpis._paginar_desglose(filas, "x", "y")[0] == 1
    # segunda página
    pg2, _, pagina2 = kpis._paginar_desglose(filas, 2, 50)
    assert pg2 == 2 and pagina2[0] == 50


def test_origen_movimiento_contiene_etiquetas():
    sql = kpis._origen_movimiento("t")
    assert "Mercado Pago" in sql
    assert "Carga manual" in sql
    assert "solicitud_plan" in sql
    # Es sólo una etiqueta (CASE de texto), no una columna de monto.
    assert sql.strip().upper().startswith("CASE")


def _nombres_globales_cargados(func):
    """Nombres resueltos como GLOBAL (LOAD_GLOBAL) dentro de `func`."""
    return {ins.argval for ins in dis.get_instructions(func)
            if ins.opname == "LOAD_GLOBAL"}


def test_funciones_desglose_solo_usan_nombres_definidos():
    """Regresión del NameError real de Fase 1 (F821): cada función de desglose
    debe referenciar sólo nombres que existan en el módulo `kpis` o en builtins."""
    funciones = ("desglose_ingresos", "desglose_bazar", "desglose_mrr",
                 "_rangos_desglose", "_paginar_desglose", "_origen_movimiento")
    for nombre in funciones:
        func = getattr(kpis, nombre)
        for global_cargado in _nombres_globales_cargados(func):
            assert hasattr(kpis, global_cargado) or hasattr(builtins, global_cargado), (
                f"{nombre}: nombre global no definido: {global_cargado}")
    # `text` NO debe aparecer (el alias del módulo es `sql_text`); así se evita
    # reincidir con `NameError: name 'text' is not defined`.
    mrr_globales = _nombres_globales_cargados(kpis.desglose_mrr)
    assert "text" not in mrr_globales
    assert "sql_text" in mrr_globales
