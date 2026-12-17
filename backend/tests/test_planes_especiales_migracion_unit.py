"""Planes ESPECIALES de migración (sin precio, ocultos) — unitario sin BD.

Cubre:
  * nombres deterministas (`Especial N clases trimestral|semestral|anual` y
    `Especial full trimestral|semestral|anual`);
  * creación con los campos exactos (activo=false, es_comercial=false,
    precio_clp=0, plan_referencia_id=NULL, periodo, creditos=N o NULL en Full,
    es_ilimitado sólo en Full);
  * reutilización del mismo plan (huella tenant/creditos/periodo/ilimitado/
    es_comercial=false/plan_referencia_id NULL) sin crear otro;
  * validación de clases 1..30 (rechaza 0, 31, None, bool, fracción) y periodo;
  * resolver sin plan base: NO exige base activa/comercial/con precio;
  * Full sin recargas (proxima_recarga/recargas_pendientes None) y fechas;
  * exclusión de MRR (plan no comercial y precio 0; SQL de metricas.mrr exige
    `p.es_comercial = true`).

    cd backend && py -3.12 -m pytest tests/test_planes_especiales_migracion_unit.py -q --noconftest
"""
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.models.plan import Plan  # noqa: E402
from app.services import dashboard_admin as dashboard_svc  # noqa: E402
from app.services import metricas_service as metricas  # noqa: E402
from app.services import planes_extendidos_service as svc  # noqa: E402
from app.utils.planes import (  # noqa: E402
    calcular_carga_manual_extendida, nombre_plan_especial_migracion,
)


def _sql(expr) -> str:
    return str(expr.compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


# ── A. Nombres ───────────────────────────────────────────────────────────────
def test_nombres_especiales_con_cupo_y_full():
    assert nombre_plan_especial_migracion(3, 3) == "Especial 3 clases trimestral"
    assert nombre_plan_especial_migracion(4, 6) == "Especial 4 clases semestral"
    assert nombre_plan_especial_migracion(5, 12) == "Especial 5 clases anual"
    assert nombre_plan_especial_migracion(
        None, 3, es_ilimitado=True) == "Especial full trimestral"
    assert nombre_plan_especial_migracion(
        None, 6, es_ilimitado=True) == "Especial full semestral"
    assert nombre_plan_especial_migracion(
        None, 12, es_ilimitado=True) == "Especial full anual"


# ── B. Servicio: crear / reutilizar / validar ────────────────────────────────
class _QueryFalsa:
    def __init__(self, resultado=None):
        self.resultado = resultado
        self.filtros = []

    def filter(self, *criterios):
        self.filtros.extend(criterios)
        return self

    def order_by(self, *cols, **kwargs):
        return self

    def first(self):
        return self.resultado


class _SesionFalsa:
    def __init__(self, resultado=None):
        self.resultado = resultado
        self.ultima_query = None
        self.agregados = []

    def query(self, modelo):
        self.ultima_query = _QueryFalsa(self.resultado)
        return self.ultima_query

    def add(self, obj):
        self.agregados.append(obj)


def test_crear_plan_especial_con_cupo_sin_base_ni_precio():
    db = _SesionFalsa()
    plan, creado = svc.obtener_o_crear_plan_especial_migracion(
        db, 7, clases_por_ciclo=4, periodo_meses=3)

    assert creado is True
    assert db.agregados == [plan]
    assert plan.nombre == "Especial 4 clases trimestral"
    assert plan.tenant_id == 7
    assert plan.activo is False
    assert plan.es_comercial is False
    assert plan.precio_clp == 0
    assert plan.plan_referencia_id is None
    assert plan.periodo_meses == 3
    assert plan.creditos == 4
    assert plan.es_ilimitado is False
    assert plan.duracion_dias == 90
    assert plan.genero is None


def test_crear_plan_especial_full_es_ilimitado_sin_creditos():
    db = _SesionFalsa()
    plan, creado = svc.obtener_o_crear_plan_especial_migracion(
        db, 7, es_ilimitado=True, periodo_meses=6)

    assert creado is True
    assert plan.nombre == "Especial full semestral"
    assert plan.es_ilimitado is True
    assert plan.creditos is None
    assert plan.es_comercial is False
    assert plan.precio_clp == 0
    assert plan.activo is False
    assert plan.plan_referencia_id is None
    assert plan.periodo_meses == 6
    assert plan.duracion_dias == 180


def test_reutiliza_el_plan_especial_igual_sin_crear_otro():
    existente = Plan(
        tenant_id=7, nombre="Especial 5 clases anual", creditos=5,
        es_ilimitado=False, precio_clp=0, duracion_dias=360, activo=False,
        plan_referencia_id=None, periodo_meses=12, es_comercial=False,
    )
    db = _SesionFalsa(resultado=existente)
    plan, creado = svc.obtener_o_crear_plan_especial_migracion(
        db, 7, clases_por_ciclo=5, periodo_meses=12)

    assert plan is existente
    assert creado is False
    assert db.agregados == []


def test_busqueda_del_especial_valida_la_huella_completa():
    db = _SesionFalsa()
    svc.obtener_o_crear_plan_especial_migracion(
        db, 7, clases_por_ciclo=3, periodo_meses=3)
    sql = " && ".join(_sql(c) for c in db.ultima_query.filtros)
    assert "planes.tenant_id = 7" in sql
    assert "planes.plan_referencia_id IS NULL" in sql
    assert "planes.periodo_meses = 3" in sql
    assert "planes.es_comercial IS false" in sql
    assert "planes.es_ilimitado IS false" in sql
    assert "planes.creditos = 3" in sql

    db_full = _SesionFalsa()
    svc.obtener_o_crear_plan_especial_migracion(
        db_full, 7, es_ilimitado=True, periodo_meses=12)
    sql_full = " && ".join(_sql(c) for c in db_full.ultima_query.filtros)
    assert "planes.creditos IS NULL" in sql_full
    assert "planes.es_ilimitado IS true" in sql_full


@pytest.mark.parametrize("malo", [None, 0, 31, -1, True, 2.5, "x"])
def test_validacion_de_clases_1_a_30_rechaza_invalidos(malo):
    with pytest.raises(svc.ErrorPlanExtendido) as err:
        svc.obtener_o_crear_plan_especial_migracion(
            _SesionFalsa(), 7, clases_por_ciclo=malo, periodo_meses=3)
    assert err.value.status_code == 400
    assert err.value.motivo == "clases_invalidas"


@pytest.mark.parametrize("limite", [1, 30])
def test_validacion_de_clases_acepta_los_extremos(limite):
    db = _SesionFalsa()
    plan, creado = svc.obtener_o_crear_plan_especial_migracion(
        db, 7, clases_por_ciclo=limite, periodo_meses=3)
    assert creado is True
    assert plan.creditos == limite


def test_full_rechaza_numero_de_clases_y_periodo_invalido():
    with pytest.raises(svc.ErrorPlanExtendido) as err:
        svc.obtener_o_crear_plan_especial_migracion(
            _SesionFalsa(), 7, clases_por_ciclo=3, periodo_meses=3,
            es_ilimitado=True)
    assert err.value.motivo == "clases_invalidas"

    with pytest.raises(svc.ErrorPlanExtendido) as err:
        svc.obtener_o_crear_plan_especial_migracion(
            _SesionFalsa(), 7, clases_por_ciclo=3, periodo_meses=2)
    assert err.value.motivo == "periodo_invalido"


def test_resolver_sin_plan_base_no_exige_base_ni_precio():
    db = _SesionFalsa()
    plan, base, creado = svc.resolver_plan_para_carga_extendida(
        db, 7, plan_base_id=None, clases_por_ciclo=5, periodo_meses=6)
    assert base is None
    assert creado is True
    assert plan.nombre == "Especial 5 clases semestral"
    assert plan.activo is False and plan.precio_clp == 0

    db_full = _SesionFalsa()
    plan_full, base_full, creado_full = svc.resolver_plan_para_carga_extendida(
        db_full, 7, plan_base_id=None, es_ilimitado=True, periodo_meses=3)
    assert base_full is None and creado_full is True
    assert plan_full.es_ilimitado is True
    assert plan_full.nombre == "Especial full trimestral"


def test_resolver_exige_algo_cuando_no_hay_base():
    with pytest.raises(svc.ErrorPlanExtendido) as err:
        svc.resolver_plan_para_carga_extendida(
            _SesionFalsa(), 7, plan_base_id=None, clases_por_ciclo=None,
            periodo_meses=3, es_ilimitado=False)
    assert err.value.motivo == "plan_requerido"


# ── C. Full sin recargas ─────────────────────────────────────────────────────
def test_full_sin_recargas_y_validacion_de_fechas():
    r = calcular_carga_manual_extendida(
        3, date(2027, 3, 1), date(2026, 12, 16), sin_recargas=True)
    assert r == {
        "inicio_calculado": date(2026, 12, 1),
        "proxima_recarga": None,
        "recargas_pendientes": None,
    }
    # Un extendido normal sigue programando recargas.
    normal = calcular_carga_manual_extendida(
        3, date(2027, 3, 1), date(2026, 12, 16))
    assert normal["recargas_pendientes"] == 2
    assert normal["proxima_recarga"] is not None


# ── D. Exclusión de MRR ──────────────────────────────────────────────────────
def test_mrr_excluye_especial_no_comercial_y_sin_precio():
    especial = SimpleNamespace(
        id=99, nombre="Especial full trimestral", precio_clp=0,
        es_ilimitado=True, periodo_meses=3, es_comercial=False,
        creditos=None,
    )
    resumen = dashboard_svc.agrupar_mrr_por_plan([
        (SimpleNamespace(usuario_id=1), especial),
    ])
    assert resumen == {"alumnos": 0, "total_clp": 0, "planes": []}

    # Aunque tuviera precio, `es_comercial=false` no es membresía comercial.
    con_precio = SimpleNamespace(
        id=100, nombre="Especial 4 clases trimestral", precio_clp=50000,
        es_ilimitado=False, periodo_meses=3, es_comercial=False, creditos=4,
    )
    resumen2 = dashboard_svc.agrupar_mrr_por_plan([
        (SimpleNamespace(usuario_id=2), con_precio),
    ])
    assert resumen2["total_clp"] == 0


class _SesionSql:
    def __init__(self):
        self.sql = ""

    def execute(self, sentencia, params=None):
        self.sql = str(sentencia)
        return self

    def scalar(self):
        return 0


def test_metricas_mrr_filtra_plan_comercial():
    db = _SesionSql()
    assert metricas.mrr(db, 7, date(2026, 12, 31)) == 0.0
    assert "p.es_comercial = true" in db.sql
    assert "COALESCE(s.precio_pagado_clp, p.precio_clp)::numeric" in db.sql
    assert "/ COALESCE(p.periodo_meses, 1)" in db.sql


# ── E. Endpoint: contrato y auditoría ────────────────────────────────────────
def test_endpoint_soporta_especial_sin_base_y_lo_marca_en_auditoria():
    fuente = (BACKEND / "app/api/v1/suscripciones.py").read_text(encoding="utf-8")
    assert "plan_base_id: Optional[int] = None" in fuente
    assert "clases_por_ciclo: Optional[int] = None" in fuente
    assert "es_ilimitado: bool = False" in fuente
    assert "sin_recargas=sin_recargas" in fuente
    assert '"es_especial": bool(es_especial)' in fuente
    assert '"es_especial_ilimitado"' in fuente
    assert "resolver_plan_para_carga_extendida" in fuente


def test_schema_acepta_especial_sin_plan_base():
    from app.api.v1.suscripciones import CargarPlanExtendidoIn

    con_cupo = CargarPlanExtendidoIn(
        usuario_id=1, clases_por_ciclo=5, periodo_meses=3,
        fecha_termino="2027-03-01")
    assert con_cupo.plan_base_id is None
    assert con_cupo.clases_por_ciclo == 5
    assert con_cupo.es_ilimitado is False

    full = CargarPlanExtendidoIn(
        usuario_id=1, es_ilimitado=True, periodo_meses=6,
        fecha_termino="2027-07-01")
    assert full.plan_base_id is None
    assert full.clases_por_ciclo is None
    assert full.es_ilimitado is True

    normal = CargarPlanExtendidoIn(
        usuario_id=1, plan_base_id=9, periodo_meses=12,
        fecha_termino="2027-12-16")
    assert normal.plan_base_id == 9 and normal.es_ilimitado is False
