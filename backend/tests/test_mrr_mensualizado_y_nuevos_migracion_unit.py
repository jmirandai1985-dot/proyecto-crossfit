"""MRR mensualizado (planes extendidos) y "Nuevos del mes" sin migración.

Pruebas PURAS / de fuente, sin BD ni red.

Qué fija:
  * `metricas_service.aporte_mensual_clp`: un plan extendido (periodo_meses 3/6/12)
    trae en `precio_clp` el precio TOTAL del periodo -> aporta precio / meses;
    un plan normal (NULL/1) aporta su precio completo. Aritmética Decimal, nunca
    división entera; redondeo al final.
  * `metricas_service.mrr` arma el SQL con `precio_clp::numeric / COALESCE(periodo_meses, 1)`
    y ROUND al final. Planes normales quedan idénticos.
  * `kpis.desglose_mrr` muestra el aporte mensual por fila + el periodo del plan y
    su `total_cuadre` es el mismo `mrr_helper` de la tarjeta (150.000 trimestral
    aporta 50.000).
  * `dashboard_admin.agrupar_mrr_por_plan` mensualiza igual (ver test_dashboard_admin).
  * `alumnos_nuevos.listar_alumnos_nuevos(excluir_migracion=True)` deja fuera
    `origen_adquisicion='migracion'` pero conserva los orígenes NULL; el default
    NO cambia (data mart / KPIs diario y mensual siguen incluyendo migración).
  * `kpis.desglose_alumnos` reenvía `excluir_migracion` y la tarjeta del Dashboard
    (escritorio y móvil) lo pide + enlaza a `/admin/alumnos?alta=mes_sin_migracion`.

    cd backend && py -3.12 -m pytest tests/test_mrr_mensualizado_y_nuevos_migracion_unit.py -q --noconftest
"""
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy.dialects import postgresql

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import kpis  # noqa: E402
from app.services import alumnos_nuevos as alumnos_svc  # noqa: E402
from app.services import metricas_service as metricas  # noqa: E402

RAIZ = BACKEND.parent
TENANT = 7
CORTE = date(2026, 12, 31)


def _sql(expr) -> str:
    return str(expr.compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


# ── A. Helper de mensualización ──────────────────────────────────────────────
def test_aporte_mensual_plan_trimestral_y_normal():
    assert metricas.aporte_mensual_clp(150000, 3) == Decimal("50000")
    assert metricas.aporte_mensual_clp(150000, None) == Decimal("150000")
    assert metricas.aporte_mensual_clp(150000, 1) == Decimal("150000")
    assert metricas.aporte_mensual_clp(0, None) == 0
    assert metricas.redondear_monto_clp(Decimal(100000) / Decimal(3)) == 33333.33


class _SesionMrr:
    """Sesión falsa: guarda el SQL y devuelve el valor encolado."""

    def __init__(self, valores):
        self.valores = list(valores)
        self.consultas = []

    def execute(self, sentencia, params=None):
        self.consultas.append((str(sentencia), dict(params or {})))
        return self

    def scalar(self):
        return self.valores.pop(0) if self.valores else 0


def test_mrr_sql_mensualiza_con_numerico_y_redondea_al_final():
    db = _SesionMrr([Decimal("50000")])
    assert metricas.mrr(db, TENANT, CORTE) == 50000.0

    sql, params = db.consultas[0]
    assert ("COALESCE(s.precio_pagado_clp, p.precio_clp)::numeric" in sql
            and "/ COALESCE(p.periodo_meses, 1)" in sql)
    assert "ROUND(COALESCE(SUM(" in sql
    assert params == {"tid": TENANT, "hasta": CORTE}


# ── B. Desglose del MRR: aporte mensual por fila + periodo ───────────────────
class _Resultado:
    def __init__(self, filas=None, escalar=0):
        self.filas = filas or []
        self.escalar = escalar

    def fetchall(self):
        return self.filas

    def scalar(self):
        return self.escalar


class _SesionDesglose:
    def __init__(self, resultados):
        self.resultados = list(resultados)
        self.consultas = []

    def execute(self, sentencia, params=None):
        self.consultas.append((str(sentencia), dict(params or {})))
        return self.resultados.pop(0)


def _fila_mrr(alumno, plan, precio, periodo):
    return SimpleNamespace(
        alumno=alumno, plan=plan, precio_clp=precio, periodo_meses=periodo,
        fecha_inicio=None, fecha_expiracion=None,
    )


def test_desglose_mrr_muestra_aporte_mensual_y_cuadra_con_la_tarjeta():
    db = _SesionDesglose([
        _Resultado(filas=[
            _fila_mrr("Ana", "Plan Trimestral", 150000, 3),
            _fila_mrr("Beto", "Plan Mensual", 40000, None),
        ]),
        # Orden de las consultas en desglose_mrr: filas -> mrr_estimado -> mrr.
        _Resultado(escalar=Decimal("25000.00")),
        _Resultado(escalar=Decimal("90000.00")),
    ])

    datos = kpis.desglose_mrr(
        year=2026, month=12, pagina=1, por_pagina=50,
        current_user={"tenant_id": TENANT}, db=db)

    sql_filas, _ = db.consultas[0]
    assert "pl.periodo_meses" in sql_filas
    assert "sql_mrr_confirmada" not in sql_filas
    assert "pago_id" in sql_filas and "transacciones_financieras" in sql_filas
    assert datos["total_cuadre"] == 90000
    assert datos["mrr_helper"] == 90000
    # El estimado va aparte y NO se suma al principal.
    assert datos["mrr_estimado_clp"] == 25000
    assert datos["estimado"]["total_clp"] == 25000
    assert datos["total_cuadre"] != datos["total_cuadre"] + datos["mrr_estimado_clp"]
    por_alumno = {f["alumno"]: f for f in datos["filas"]}
    assert por_alumno["Ana"]["monto"] == 50000
    assert por_alumno["Ana"]["periodo"] == "3 meses"
    assert por_alumno["Ana"]["periodo_meses"] == 3
    assert por_alumno["Beto"]["monto"] == 40000
    assert por_alumno["Beto"]["periodo"] == "Mensual"
    assert sum(f["monto"] for f in datos["filas"]) == datos["total_cuadre"]


# ── C. "Nuevos del mes" sin traspasos de migración ───────────────────────────
class _ConsultaFalsa:
    def __init__(self):
        self.filtros = []

    def filter(self, *expresiones):
        self.filtros.extend(expresiones)
        return self

    def order_by(self, *columnas, **kwargs):
        return self

    def with_entities(self, *columnas):
        return self

    def scalar(self):
        return 0

    def all(self):
        return []


class _DbFalsa:
    def __init__(self):
        self.ultima = None

    def query(self, *columnas):
        self.ultima = _ConsultaFalsa()
        return self.ultima


def test_listar_alumnos_nuevos_excluir_migracion_filtra_solo_si_se_pide():
    """Decisión 4: la lista de NUEVOS filtra por pago/transacción o plan Prueba.

    `excluir_migracion` se conserva por compatibilidad, pero ya NO es el
    criterio de clasificación (no se usa origen ni candidatos_boxmagic).
    """
    db_sin = _DbFalsa()
    alumnos_svc.listar_alumnos_nuevos(
        db_sin, TENANT, date(2026, 12, 1), date(2027, 1, 1),
        excluir_migracion=True)
    sql_sin = " && ".join(_sql(f) for f in db_sin.ultima.filtros)
    assert "transacciones_financieras" in sql_sin
    assert "pagos" in sql_sin
    assert "LOWER(TRIM(pl.nombre)) = 'prueba'" in sql_sin
    assert "candidatos_boxmagic" not in sql_sin
    # Definición nueva: NUEVO excluye migración aunque pague o esté en Prueba.
    assert "origen_adquisicion IS NULL" in sql_sin
    assert "origen_adquisicion <> 'migracion'" in sql_sin

    db_default = _DbFalsa()
    alumnos_svc.listar_alumnos_nuevos(
        db_default, TENANT, date(2026, 12, 1), date(2027, 1, 1))
    sql_default = " && ".join(_sql(f) for f in db_default.ultima.filtros)
    assert "transacciones_financieras" in sql_default
    assert "origen_adquisicion <> 'migracion'" in sql_default
    assert "candidatos_boxmagic" not in sql_default


def test_desglose_alumnos_reenvia_excluir_migracion(monkeypatch):
    visto = {}

    def falso(db, tenant_id, desde, hasta, origen=None, excluir_migracion=False):
        visto["args"] = (tenant_id, origen, excluir_migracion)
        return []

    def falso_resumen(db, tenant_id, desde, hasta, origen=None):
        # `origen` se reenvía para que `pagaron`/`en_prueba` sumen `total_cuadre`
        # también cuando el desglose mira un origen puntual.
        visto["origen_resumen"] = origen
        return {"nuevos": 0, "migrados": 3, "total": 3, "total_creados": 3,
                "pagaron": 0, "en_prueba": 0}

    monkeypatch.setattr(kpis.alumnos_svc, "listar_alumnos_nuevos", falso)
    monkeypatch.setattr(kpis.alumnos_svc, "resumen_alumnos_nuevos", falso_resumen)
    datos = kpis.desglose_alumnos(
        periodo="mes", fecha=None, year=2026, month=12, origen=None,
        excluir_migracion=True, pagina=1, por_pagina=50,
        current_user={"tenant_id": TENANT}, db=object())

    assert visto["args"] == (TENANT, None, True)
    assert visto["origen_resumen"] is None
    assert datos["excluir_migracion"] is True
    assert datos["total_cuadre"] == 0
    assert datos["migrados"] == 3
    assert datos["total_creados"] == 3
    # Campos nuevos del subtítulo de "Nuevos del mes" (aditivos).
    assert datos["pagaron"] == 0 and datos["en_prueba"] == 0


def test_front_dashboard_y_movil_piden_el_mismo_desglose_de_nuevos():
    dashboard = (RAIZ / "frontend/src/pages/admin/Dashboard.jsx").read_text(encoding="utf-8")
    movil = (RAIZ / "frontend/src/pages/admin/InicioMobileAdmin.jsx").read_text(encoding="utf-8")
    cols = (RAIZ / "frontend/src/components/kpis/columnasDesglose.js").read_text(encoding="utf-8")

    assert "excluir_migracion: true" in dashboard
    assert "params={{ periodo: 'mes', year: anioNuevos, month: mesNuevos, excluir_migracion: true }}" in dashboard
    # En móvil Nuevos abre la MISMA hoja/desglose que el escritorio; ya no
    # navega al padrón `?alta=mes_sin_migracion`.
    assert "params={{ periodo: 'mes', year: anioNuevos, month: mesNuevos, excluir_migracion: true }}" in movil
    assert "setMostrarNuevosMes(true)" in movil
    assert "hoja-inferior-movil" in movil and "enHojaInferior" in movil
    assert "navigate('/admin/alumnos?alta=mes_sin_migracion')" not in movil
    assert "navigate('/admin/alumnos?alta=mes')" not in movil
    assert "Aporte mensual" in cols and "key: 'periodo'" in cols
