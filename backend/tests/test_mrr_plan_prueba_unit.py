"""MRR: los planes de prueba por NOMBRE no suman (tarjeta y desglose cuadran).

Sin BD ni red. Fija la decisión: `metricas_service.mrr` y `GET /kpis/desglose/mrr`
excluyen los planes de prueba por nombre (`sql_plan_no_prueba`: la lista
`FRAGMENTOS_PLAN_PRUEBA` de `prueba` / `test` / `trial`), igual que el ranking del
Dashboard. `planes.es_comercial` no alcanza: el plan "Prueba" del autoservicio
sigue con `es_comercial = true` a propósito, así que un plan de prueba con precio
simbólico sumaba como ingreso recurrente.

    cd backend && py -3.12 -m pytest tests/test_mrr_plan_prueba_unit.py -q --noconftest
"""
import inspect
import sys
from datetime import date
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import kpis  # noqa: E402
from app.services import metricas_service as metricas  # noqa: E402

TENANT = 7
CORTE = date(2026, 12, 31)


# ── A. Guard de fuente: el predicado está en las DOS consultas ───────────────

def test_mrr_de_metricas_excluye_planes_de_prueba_por_nombre():
    fuente = inspect.getsource(metricas.mrr)
    base = inspect.getsource(metricas._sql_mrr_base)
    assert "_sql_mrr_base(" in fuente
    assert "sql_plan_no_prueba(alias_p)" in base, (
        "metricas.mrr tiene que excluir los planes de prueba por nombre")
    # Sigue exigiendo el plan comercial y la vigencia compartida.
    assert "sql_plan_comercial(alias_p)" in base
    assert "sql_suscripcion_vigente" in base


def test_desglose_mrr_usa_el_mismo_predicado():
    fuente = inspect.getsource(kpis.desglose_mrr)
    assert "sql_plan_no_prueba('pl')" in fuente, (
        "el desglose del MRR tiene que usar la misma exclusión que la tarjeta")
    assert "sql_plan_comercial('pl')" in fuente


def test_el_predicado_es_el_compartido():
    for fragmento in metricas.FRAGMENTOS_PLAN_PRUEBA:
        assert f"LOWER(p.nombre) NOT LIKE '%{fragmento}%'" in \
            metricas.sql_plan_no_prueba("p")


# ── B. Función pura: la regla de "membresía" que gobierna el MRR ─────────────

def _mrr_de_filas(filas):
    """Suma el precio de las filas que la regla de membresía acepta (espejo puro)."""
    return sum(
        int(precio or 0) for precio, es_prueba, rol, nombre in filas
        if metricas.es_membresia_comercial(precio, es_prueba, rol, nombre)
    )


def test_un_plan_de_prueba_con_precio_simbolico_no_suma():
    filas = [
        (30000, False, "alumno", "Plan Mensual"),
        (1500, False, "alumno", "Prueba"),          # simbólico y por nombre
        (50000, False, "alumno", "Plan Test 50K"),  # por nombre
        (30000, True, "alumno", "Plan Mensual"),    # cuenta es_prueba
    ]
    assert _mrr_de_filas(filas) == 30000


# ── C. Las dos consultas, capturadas (sin BD) ───────────────────────────────

class _Resultado:
    def __init__(self, filas):
        self._filas = filas

    def fetchall(self):
        return self._filas

    def scalar(self):
        return 0


class _SesionFalsa:
    """Sólo guarda `(SQL, params)` y devuelve filas vacías / 0."""

    def __init__(self):
        self.consultas = []

    def execute(self, sentencia, params=None):
        self.consultas.append((str(sentencia), dict(params or {})))
        return _Resultado([])


def test_la_consulta_del_mrr_pide_la_exclusion_por_nombre():
    db = _SesionFalsa()

    assert metricas.mrr(db, TENANT, CORTE) == 0.0

    sql, params = db.consultas[0]
    assert "LOWER(p.nombre) NOT LIKE '%prueba%'" in sql
    assert "LOWER(p.nombre) NOT LIKE '%test%'" in sql
    assert "LOWER(p.nombre) NOT LIKE '%trial%'" in sql
    assert "p.es_comercial = true" in sql
    assert ("COALESCE(s.precio_pagado_clp, p.precio_clp)::numeric" in sql
            and "/ COALESCE(p.periodo_meses, 1)" in sql), (
        "el MRR tiene que usar el precio pagado real (o lista) y mensualizar "
        "los planes extendidos con división numérica")
    assert "ROUND(COALESCE(SUM(" in sql, "y redondear AL FINAL del SUM"
    assert params == {"tid": TENANT, "hasta": CORTE}


def test_el_desglose_del_mrr_pide_la_misma_exclusion_y_cuadra_con_el_helper():
    db = _SesionFalsa()

    datos = kpis.desglose_mrr(year=CORTE.year, month=CORTE.month,
                              current_user={"tenant_id": TENANT}, db=db)

    sql_filas, _ = db.consultas[0]
    sql_helper, _ = db.consultas[-1]
    assert "LOWER(pl.nombre) NOT LIKE '%prueba%'" in sql_filas
    assert "LOWER(p.nombre) NOT LIKE '%prueba%'" in sql_helper
    assert "pl.periodo_meses" in sql_filas, (
        "el desglose tiene que traer el periodo del plan para mostrar el aporte mensual")
    assert datos["total_cuadre"] == 0
    assert datos["mrr_helper"] == 0
    # Decisión 3: el mes en curso corta HOY en Chile (no el último día del mes).
    from app.utils.santiago import hoy_santiago
    assert datos["corte"] == hoy_santiago().isoformat()
    assert datos["mrr_estimado_clp"] == 0
