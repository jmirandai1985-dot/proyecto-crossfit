"""Unitarios (sin BD): restricción de planes por disciplina, selección con 2
planes, regla de inicio y conteos sin duplicar alumnos.
"""
import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services import carga_con_cobro as carga  # noqa: E402
from app.services import dashboard_admin as dash  # noqa: E402
from app.services.plan_disciplina import (  # noqa: E402
    elegir_plan_para_clase, mensaje_plan_no_permite, plan_permite_disciplina,
)

HOY = date(2026, 12, 16)


def _plan(plan_id, nombre, disciplina_id=None):
    return SimpleNamespace(id=plan_id, nombre=nombre, disciplina_id=disciplina_id)


def _sus(ident, plan_id, *, estado="activo", inicio=date(2026, 12, 1),
         expiracion=date(2026, 12, 31), creditos=None, usuario_id=1):
    return SimpleNamespace(
        id=ident, plan_id=plan_id, usuario_id=usuario_id, estado=estado,
        fecha_inicio=inicio, fecha_expiracion=expiracion,
        creditos_disponibles=creditos, precio_pagado_clp=None,
    )


def test_plan_con_disciplina_solo_permite_su_disciplina():
    musc = _plan(2, "Musculación", disciplina_id=5)
    assert plan_permite_disciplina(5, 5) is True
    assert plan_permite_disciplina(5, 1) is False
    assert plan_permite_disciplina(None, 1) is True  # plan general: como hoy
    assert plan_permite_disciplina(5, None) is False
    assert mensaje_plan_no_permite(musc, "Musculación") == (
        "Tu plan Musculación solo permite reservar clases de Musculación.")


def test_reserva_elige_el_plan_de_la_disciplina_con_dos_planes_vigentes():
    crossfit = _plan(1, "CrossFit", disciplina_id=None)
    musc = _plan(2, "Musculación", disciplina_id=5)
    s_crossfit = _sus(10, 1, creditos=10)
    s_musc = _sus(11, 2, creditos=None, expiracion=date(2026, 12, 20))
    candidatos = [(s_crossfit, crossfit), (s_musc, musc)]
    # Musculación: gana el plan específico aunque el general tenga más créditos.
    elegido = elegir_plan_para_clase(candidatos, 5)
    assert elegido == (s_musc, musc)
    # CrossFit (disciplina 1): el plan general sí aplica; Musculación no.
    elegido = elegir_plan_para_clase(candidatos, 1)
    assert elegido == (s_crossfit, crossfit)
    # Una disciplina sin plan propio cae al plan general (sin restricción).
    assert elegir_plan_para_clase(candidatos, 9) == (s_crossfit, crossfit)


def test_plan_de_otra_disciplina_no_es_compatible():
    musc = _plan(2, "Musculación", disciplina_id=5)
    s_musc = _sus(11, 2)
    assert elegir_plan_para_clase([(s_musc, musc)], 1) is None


def test_inicio_con_plan_de_otra_disciplina_empieza_hoy():
    # CrossFit vigente + Musculación nueva (disciplina 5): Musculación no se
    # encola detrás de CrossFit.
    crossfit = _sus(10, 1, expiracion=date(2026, 12, 20))
    inicio = carga.calcular_inicio_plan(
        [crossfit], HOY, disciplina_plan=5,
        disciplina_por_suscripcion={1: None})
    assert inicio == {"fecha_inicio": HOY, "vigente_hasta": None}


def test_inicio_con_misma_disciplina_empieza_al_dia_siguiente():
    musc_vieja = _sus(11, 2, expiracion=date(2026, 12, 20))
    inicio = carga.calcular_inicio_plan(
        [musc_vieja], HOY, disciplina_plan=5,
        disciplina_por_suscripcion={2: 5})
    assert inicio == {
        "fecha_inicio": date(2026, 12, 21),
        "vigente_hasta": date(2026, 12, 20),
    }


def test_inicio_sin_disciplina_conserva_la_regla_de_siempre():
    crossfit = _sus(10, 1, expiracion=date(2026, 12, 20))
    inicio = carga.calcular_inicio_plan([crossfit], HOY)
    assert inicio == {
        "fecha_inicio": date(2026, 12, 21),
        "vigente_hasta": date(2026, 12, 20),
    }


def test_mrr_cuenta_los_dos_planes_de_un_mismo_alumno():
    full = SimpleNamespace(id=1, nombre="Plan Full", precio_clp=40000,
                           periodo_meses=None, es_comercial=True)
    musc = SimpleNamespace(id=2, nombre="Musculación", precio_clp=39000,
                           periodo_meses=None, es_comercial=True)
    filas = [
        (_sus(10, 1, usuario_id=3), full),
        (_sus(11, 2, usuario_id=3), musc),
    ]
    mrr = dash.agrupar_mrr_por_plan(filas)
    assert mrr["alumnos"] == 2  # dos planes vigentes, no un alumno deduplicado
    assert mrr["total_clp"] == 79000
    assert {p["plan_id"] for p in mrr["planes"]} == {1, 2}


def test_conteo_diario_de_alumnos_activos_usa_distinct_por_alumno():
    fuente = (BACKEND / "app" / "api" / "v1" / "kpis_populate.py").read_text(
        encoding="utf-8")
    assert "func.count(func.distinct(Suscripcion.usuario_id))" in fuente
    assert "func.count(Suscripcion.id)" not in fuente.split("def populate_daily_kpis")[1].split("def ")[0]
