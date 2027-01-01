"""Unitarios: MRR con el valor realmente cobrado (o lista si NULL) y cortesías."""
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import kpis  # noqa: E402
from app.services import dashboard_admin as svc  # noqa: E402
from app.services import metricas_service as metricas  # noqa: E402


def test_aporte_mensual_usa_el_precio_pagado_y_el_periodo():
    assert metricas.aporte_mensual_clp(150000, 3) == Decimal("50000")
    assert metricas.aporte_mensual_clp(150000, 3, precio_pagado_clp=120000) == Decimal("40000")
    assert metricas.aporte_mensual_clp(60000, None, precio_pagado_clp=50000) == Decimal("50000")
    assert metricas.aporte_mensual_clp(60000, None, precio_pagado_clp=0) == Decimal("0")


def test_agrupar_mrr_por_plan_usa_lo_cobrado_y_excluye_cortesias():
    plan = SimpleNamespace(
        id=2, nombre="Plan Full", precio_clp=60000,
        periodo_meses=None, es_comercial=True)
    filas = [
        (SimpleNamespace(usuario_id=1, precio_pagado_clp=50000), plan),
        (SimpleNamespace(usuario_id=2, precio_pagado_clp=None), plan),
        (SimpleNamespace(usuario_id=3, precio_pagado_clp=0), plan),
    ]
    mrr = svc.agrupar_mrr_por_plan(filas)
    assert mrr["alumnos"] == 2
    assert mrr["total_clp"] == 110000
    assert mrr["planes"][0]["total_clp"] == 110000


def test_agrupar_mrr_extendido_con_precio_pagado_mensualiza():
    plan = SimpleNamespace(
        id=7, nombre="Plan Trimestral", precio_clp=150000,
        periodo_meses=3, es_comercial=True)
    mrr = svc.agrupar_mrr_por_plan([
        (SimpleNamespace(usuario_id=1, precio_pagado_clp=120000), plan),
    ])
    assert mrr["total_clp"] == 40000


class _SesionMrr:
    def __init__(self):
        self.sql = ""

    def execute(self, sentencia, params=None):
        self.sql = str(sentencia)
        return self

    def scalar(self):
        return Decimal("50000")


def test_metricas_mrr_sql_usa_precio_pagado_con_fallback_a_lista():
    db = _SesionMrr()
    assert metricas.mrr(db, 1, date(2026, 12, 31)) == 50000.0
    assert "COALESCE(s.precio_pagado_clp, p.precio_clp)::numeric" in db.sql
    assert "COALESCE(s.precio_pagado_clp, p.precio_clp) > 0" in db.sql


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

    def execute(self, sentencia, params=None):
        return self.resultados.pop(0)


def _fila(alumno, plan, precio, periodo, pagado):
    return SimpleNamespace(
        alumno=alumno, plan=plan, precio_clp=precio,
        precio_pagado_clp=pagado, periodo_meses=periodo,
        fecha_inicio=None, fecha_expiracion=None,
    )


def test_desglose_mrr_muestra_aporte_real_y_omite_cortesia():
    db = _SesionDesglose([
        _Resultado(filas=[
            _fila("Ana", "Plan Full", 60000, None, 50000),
            _fila("Beto", "Plan Full", 60000, None, None),
            _fila("Caro", "Plan Full", 60000, None, 0),
        ]),
        # Después de la consulta de filas, `kpis.desglose_mrr` hace DOS lecturas
        # escalares, en este orden: `mrr_estimado_metrica(...)` (cargas sin cobro,
        # línea aparte) y `mrr_metrica(...)` (MRR confirmado -> `mrr_helper`).
        _Resultado(escalar=Decimal("25000.00")),   # estimado
        _Resultado(escalar=Decimal("110000.00")),  # confirmado (`mrr_helper`)
    ])
    datos = kpis.desglose_mrr(
        year=2026, month=12, pagina=1, por_pagina=50,
        current_user={"tenant_id": 1}, db=db)
    por_alumno = {f["alumno"]: f for f in datos["filas"]}
    assert set(por_alumno) == {"Ana", "Beto"}
    assert por_alumno["Ana"]["monto"] == 50000
    assert por_alumno["Ana"]["precio_pagado_clp"] == 50000
    assert por_alumno["Ana"]["precio_lista_clp"] == 60000
    assert por_alumno["Beto"]["monto"] == 60000
    assert por_alumno["Beto"]["precio_pagado_clp"] is None
    assert datos["total_cuadre"] == 110000
    # Cada escalar va a su campo: `mrr_helper` sale de `mrr_metrica` y el
    # estimado de `mrr_estimado_metrica` (no se cruzan).
    assert datos["mrr_helper"] == 110000
    assert datos["mrr_estimado_clp"] == 25000


def test_activar_plan_guarda_el_precio_cobrado_en_la_suscripcion():
    fuente = (BACKEND / "app" / "services" / "aprobacion_planes.py").read_text(
        encoding="utf-8")
    assert "suscripcion.precio_pagado_clp = cobrado" in fuente
    fuente_pagos = (BACKEND / "app" / "services" / "pagos.py").read_text(
        encoding="utf-8")
    assert "precio_lista_clp=lista" in fuente_pagos
    assert "descuento_clp=max(0, lista - monto)" in fuente_pagos
    # 2026-12: el convenio es SOLO INFORMATIVO (no cambia el precio de la compra):
    # ni Mercado Pago ni la solicitud por transferencia vuelven a aplicarlo.
    assert "import descuento_convenio" not in fuente_pagos
    assert "descuento_convenio." not in fuente_pagos
    fuente_sol = (BACKEND / "app" / "api" / "v1" / "solicitudes_planes.py").read_text(
        encoding="utf-8")
    assert "import descuento_convenio" not in fuente_sol
    assert "descuento_convenio." not in fuente_sol
