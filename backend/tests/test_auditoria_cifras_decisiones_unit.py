"""Decisiones 3-7 de la auditoría de cifras — unit tests puros / de fuente.

Sin BD ni red. Fija:
  * Decisión 3: MRR confirmado (pago/transacción) vs estimado (carga sin cobro a
    precio de lista), separados, sin sumarse; corte HOY en Dashboard/Reportes/KPIs.
  * Decisión 4: Nuevo (pagó membresía/matrícula o plan Prueba) vs Migrado (resto);
    sin usar correo/candidatos_boxmagic.
  * Decisión 5: "Sin datos" cuando no hay asistencia confirmada; base
    "en N de M clases"; "Reservas sobre cupo" independiente; migración 105.
  * Decisión 6: En riesgo = crítico + alto de activos (mismo número/lista);
    vencimientos 7 días, sin pruebas, día de Chile.
  * Decisión 7: montos completos con punto de miles, compacto solo en ejes;
    Excel chileno; fechas Chile.
"""
import inspect
import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parents[1]
RAIZ = BACKEND.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import kpis  # noqa: E402
from app.models.daily_kpis import DailyKpi  # noqa: E402
from app.models.monthly_kpis import MonthlyKpi  # noqa: E402
from app.services import alumnos_nuevos as alumnos_svc  # noqa: E402
from app.services import metricas_service as metricas  # noqa: E402
from app.services import reportes_service  # noqa: E402


def _sql(expr) -> str:
    from sqlalchemy.dialects import postgresql
    return str(expr.compile(dialect=postgresql.dialect(),
                            compile_kwargs={"literal_binds": True}))


# ── Decisión 3: MRR confirmado vs estimado ───────────────────────────────────
class _Res:
    def __init__(self, escalar=0):
        self._escalar = escalar

    def scalar(self):
        return self._escalar

    def first(self):
        return self._escalar

    def all(self):
        return list(self._escalar or [])

    def fetchall(self):
        return list(self._escalar or [])


class _SesionSql:
    def __init__(self, resultados):
        self.resultados = list(resultados)
        self.consultas = []

    def execute(self, sentencia, params=None):
        self.consultas.append((str(sentencia), dict(params or {})))
        return self.resultados.pop(0)


def test_mrr_confirmado_exige_pago_o_transaccion_y_estimado_va_aparte():
    db = _SesionSql([_Res(120000), _Res(35000)])
    datos = metricas.mrr_desglose(db, 7, date(2026, 12, 19))
    assert datos == {"confirmado": 120000.0, "estimado": 35000.0}
    sql_conf, params_conf = db.consultas[0]
    sql_est, params_est = db.consultas[1]
    for pieza in ("pago_id", "pagos", "transacciones_financieras",
                  "referencia_tipo = 'suscripcion'", "CASE", "ROUND("):
        assert pieza in sql_conf, pieza
    assert "NOT" in sql_est and "p.precio_clp::numeric" in sql_est
    assert "COALESCE(p.periodo_meses, 1)" in sql_est
    assert params_conf == {"tid": 7, "hasta": date(2026, 12, 19)}
    assert params_est == params_conf


def test_sql_mrr_confirmada_no_mezcla_estimado():
    bruto = metricas.sql_mrr_confirmada("s")
    assert "s.pago_id IS NOT NULL" in bruto
    assert "pagos pg" in bruto and "pg.estado = 'aprobado'" in bruto
    assert "transacciones_financieras tx" in bruto
    assert "tx.categoria = 'membresia'" in bruto
    assert bruto.startswith("(s.pago_id IS NOT NULL")


def test_sql_mrr_confirmada_incluye_solicitud_plan_aprobada_y_ventana_temporal():
    bruto = metricas.sql_mrr_confirmada("s")
    for pieza in (
        "JOIN solicitudes_planes sp",
        "sp.id = tx.referencia_id",
        "sp.tenant_id = tx.tenant_id",
        "tx.referencia_tipo = 'solicitud_plan'",
        "sp.alumno_id = s.usuario_id",
        "sp.plan_id = s.plan_id",
        "sp.estado IN ('approved', 'aprobado')",
        "tx.tipo = 'ingreso'",
        "tx.categoria = 'membresia'",
        "s.fecha_inicio AT TIME ZONE 'America/Santiago'",
        f"- {metricas.MRR_SOLICITUD_DIAS_ANTES}",
        f"+ {metricas.MRR_SOLICITUD_DIAS_DESPUES}",
    ):
        assert pieza in bruto, pieza
    # La transacción de solicitud no puede confirmar por sí sola una
    # suscripción de otro alumno u otro plan (los dos enlaces son obligatorios).
    assert "sp.alumno_id = s.usuario_id" in bruto
    assert "sp.plan_id = s.plan_id" in bruto


def test_mrr_confirmado_y_estimado_son_complemento_exacto():
    db = _SesionSql([_Res(0), _Res(0)])
    metricas.mrr(db, 7, date(2026, 12, 19))
    metricas.mrr_estimado(db, 7, date(2026, 12, 19))
    sql_conf = db.consultas[0][0]
    sql_est = db.consultas[1][0]
    predicado = metricas.sql_mrr_confirmada("s")
    assert f"WHEN {predicado}" in sql_conf
    assert f"WHEN NOT {predicado}" in sql_est
    assert predicado in sql_conf and predicado in sql_est



def test_mrr_por_plan_separa_confirmado_y_estimado_sin_sumarlos():
    from app.services import dashboard_admin as svc

    sus = SimpleNamespace(id=1, precio_pagado_clp=40000)
    plan = SimpleNamespace(id=2, nombre="Plan Full", precio_clp=50000,
                           es_comercial=True, periodo_meses=None)
    filas = [(sus, plan, True), (sus, plan, False)]
    confirmado = svc.agrupar_mrr_por_plan(filas)
    estimado = svc.agrupar_mrr_estimado(filas)
    assert confirmado["total_clp"] == 40000
    assert estimado["total_clp"] == 50000  # precio de LISTA, no lo pagado
    assert confirmado["total_clp"] + 0 == 40000


def test_dashboard_reportes_y_kpis_cortan_mrr_a_hoy_en_chile():
    resumen = (RAIZ / "frontend/src/components/dashboard/useResumenAdmin.js").read_text(encoding="utf-8")
    reportes = (RAIZ / "backend/app/api/v1/reportes.py").read_text(encoding="utf-8")
    kpis_src = (RAIZ / "backend/app/api/v1/kpis.py").read_text(encoding="utf-8")
    assert "useMrr()" in resumen and "mrr_estimado_clp" in resumen
    assert "hoy_chile" in reportes and "mrr_estimado" in reportes
    assert 'elif (anio, mes) == (hoy.year, hoy.month):' in kpis_src
    assert "mrr_estimado_metrica" in kpis_src


# ── Decisión 4: Nuevo vs Migrado ─────────────────────────────────────────────
def test_sql_nuevo_usa_pago_transaccion_y_plan_prueba_no_correo():
    sql = alumnos_svc._sql_es_nuevo("u")
    for pieza in ("transacciones_financieras", "pagos pg",
                  "categoria IN ('membresia', 'matricula')",
                  "LOWER(TRIM(pl.nombre)) = 'prueba'"):
        assert pieza in sql, pieza
    assert "candidato" not in sql.lower() and "correo" not in sql.lower()


def test_resumen_nuevos_separa_nuevos_de_migrados():
    # 5 columnas: total_creados, migrados (origen migracion), nuevos y las dos
    # del subtítulo de "Nuevos del mes" (pagaron / en_prueba), que suman `nuevos`.
    db = _SesionSql([_Res((10, 7, 3, 1, 2))])
    res = alumnos_svc.resumen_alumnos_nuevos(db, 7, date(2026, 12, 1),
                                            date(2027, 1, 1))
    assert res == {"nuevos": 3, "migrados": 7, "total": 10,
                   "total_creados": 10, "pagaron": 1, "en_prueba": 2}
    assert res["pagaron"] + res["en_prueba"] == res["nuevos"]
    sql = db.consultas[0][0]
    assert "COUNT(*) FILTER" in sql
    assert "origen_adquisicion = 'migracion'" in sql
    assert "origen_adquisicion IS NULL" in sql


def test_nuevo_excluye_migracion_aunque_pague():
    sql = alumnos_svc._sql_es_nuevo("u")
    assert sql.startswith("((u.origen_adquisicion IS NULL")
    assert "u.origen_adquisicion <> 'migracion'" in sql
    assert "EXISTS (" in sql and "suscripciones sp" in sql


# ── Decisión 5: Sin datos, base y Reservas sobre cupo ────────────────────────
def test_sin_asistencia_confirmada_es_sin_datos_y_con_datos_es_porcentaje():
    assert metricas._porcentaje_o_sin_datos(0, 100) is None
    assert metricas._porcentaje_o_sin_datos(10, 0) is None
    assert metricas._porcentaje_o_sin_datos(62, 100) == 62.0


# Columnas del SELECT de `ocupacion_detalle`:
# (asistentes, asistentes_cupo, cupo, reservas, reservas_todas, clases,
#  clases_con_asistencia, cupo_marcadas, reservas_marcadas)
def test_ocupacion_detalle_separa_asistencia_de_reservas_sobre_cupo():
    db = _SesionSql([_Res((0, 0, 100, 40, 40, 9, 0, 0, 0))])
    det = metricas.ocupacion_detalle(db, 7, date(2026, 12, 1),
                                     date(2026, 12, 19))
    assert det["pct"] is None, "sin ninguna clase marcada -> Sin datos"
    assert det["pct_reservas"] == 40.0, "reservas/cupo es el indicador independiente"
    assert det["clases"] == 9 and det["clases_con_asistencia"] == 0
    assert det["cupo_marcadas"] == 0 and det["reservas_marcadas"] == 0
    assert "cobertura_suficiente" not in det
    assert not hasattr(metricas, "ocupacion_cumple_umbral")
    assert not hasattr(metricas, "UMBRAL_OCUPACION_COBERTURA")


def test_ocupacion_clase_20_cupos_con_20_asistentes_es_100_por_ciento():
    # Una clase de 20 cupos con 20 asistentes marcados y 20 reservas confirmadas.
    db = _SesionSql([_Res((20, 20, 20, 20, 20, 1, 1, 20, 20))])
    det = metricas.ocupacion_detalle(db, 7, date(2026, 12, 1),
                                     date(2026, 12, 19))
    assert det["pct"] == 100.0
    assert det["pct_reservas"] == 100.0


def test_una_sola_clase_marcada_de_10_ya_publica_numero():
    """Sin umbral de cobertura: 1 de 10 clases marcada ya tiene porcentaje."""
    # 10 clases realizadas con cupo (200 cupos); 1 marcada con 20 de 20 asistentes.
    # Reservas confirmadas: 150 en todas las clases con cupo; 20 en la marcada.
    db = _SesionSql([_Res((20, 20, 200, 150, 180, 10, 1, 20, 20))])
    det = metricas.ocupacion_detalle(db, 7, date(2026, 12, 1),
                                     date(2026, 12, 19))
    assert det["pct"] == 100.0, "ocupación = 20 asistentes / 20 cupos marcados"
    assert det["cupo_marcadas"] == 20 and det["reservas_marcadas"] == 20
    assert det["clases"] == 10 and det["clases_con_asistencia"] == 1
    # Reservas sobre cupo NO cambia: sigue sobre todas las clases realizadas.
    assert det["pct_reservas"] == 75.0
    # Asistencia real usa el MISMO conjunto de clases: 20 / 20 = 100 %.
    db_asistencia = _SesionSql([_Res((20, 20, 200, 150, 180, 10, 1, 20, 20))])
    assert metricas.asistencia_promedio(db_asistencia, 7, date(2026, 12, 1),
                                        date(2026, 12, 19)) == 100.0


def test_sin_ninguna_clase_marcada_ocupacion_y_asistencia_son_none():
    db = _SesionSql([_Res((0, 0, 100, 40, 40, 9, 0, 0, 0))])
    assert metricas.ocupacion_promedio(db, 7, date(2026, 12, 1),
                                       date(2026, 12, 19)) is None
    db = _SesionSql([_Res((0, 0, 0, 0, 0, 0, 0, 0, 0))])
    det = metricas.ocupacion_detalle(db, 7, date(2026, 12, 1),
                                     date(2026, 12, 19))
    assert det["pct"] is None
    assert det["clases"] == 0 and det["clases_con_asistencia"] == 0


def test_ocupacion_excluye_sin_tope_y_asistencia_real_los_incluye():
    # 2 clases marcadas: una con cupo 20 (10 asistentes) y una Open Box sin cupo
    # (5 asistentes, 7 reservas confirmadas). Totales del período: 4 clases.
    db = _SesionSql([_Res((15, 10, 50, 30, 35, 4, 2, 20, 25))])
    det = metricas.ocupacion_detalle(db, 7, date(2026, 12, 1),
                                     date(2026, 12, 19))
    assert det["pct"] == 50.0, "ocupación = 10 asistentes con cupo / 20 cupos"
    assert det["cupo_marcadas"] == 20
    # Asistencia real = 15 asistentes marcados / 25 reservas de las marcadas.
    assert det["reservas_marcadas"] == 25
    db = _SesionSql([_Res((15, 10, 50, 30, 35, 4, 2, 20, 25))])
    assert metricas.asistencia_promedio(db, 7, date(2026, 12, 1),
                                        date(2026, 12, 19)) == 60.0


# ── Asistencia REAL: definición única en metricas_service (sin umbral) ───────
def _asistencia_mes(asistentes=6, asistentes_cupo=6, cupo=100, reservas_cupo=30,
                    reservas_todas=40, realizadas=10, con_asistencia=1,
                    cupo_marcadas=10, reservas_marcadas=8):
    from app.api.v1 import kpis_populate

    db = _SesionSql([_Res((asistentes, asistentes_cupo, cupo, reservas_cupo,
                           reservas_todas, realizadas, con_asistencia,
                           cupo_marcadas, reservas_marcadas))])
    return kpis_populate.calcular_asistencia_mes(
        db, 7, date(2026, 12, 1), date(2026, 12, 19))


def test_asistencia_real_una_sola_clase_marcada_de_10_ya_publica_numero():
    """1 de 10 clases marcada (6 asistentes de 8 reservas) -> 75 %, sin umbral."""
    datos = _asistencia_mes()
    assert datos["asistencia_promedio"] == 75.0
    assert datos["asistentes"] == 6
    assert datos["reservas"] == 40, "reservas_confirmadas sigue siendo el total del mes"
    assert datos["reservas_marcadas"] == 8, "denominador de la tasa: reservas de las marcadas"
    assert datos["clases_realizadas"] == 10
    assert datos["clases_con_asistencia"] == 1


def test_asistencia_real_sin_ninguna_clase_marcada_es_none():
    datos = _asistencia_mes(asistentes=0, asistentes_cupo=0, reservas_todas=40,
                            con_asistencia=0, cupo_marcadas=0, reservas_marcadas=0)
    assert datos["asistencia_promedio"] is None
    assert datos["clases_realizadas"] == 10
    assert datos["clases_con_asistencia"] == 0
    assert datos["reservas_marcadas"] == 0


def test_asistencia_real_sin_clases_realizadas_es_none():
    datos = _asistencia_mes(asistentes=0, asistentes_cupo=0, cupo=0,
                            reservas_cupo=0, reservas_todas=0, realizadas=0,
                            con_asistencia=0, cupo_marcadas=0, reservas_marcadas=0)
    assert datos["asistencia_promedio"] is None
    assert datos["clases_realizadas"] == 0
    assert datos["clases_con_asistencia"] == 0
    assert datos["asistentes"] == 0 and datos["reservas"] == 0


def _snapshot_mensual(monkeypatch, *, marcadas, ocupacion):
    from app.api.v1 import kpis_populate

    class _Q:
        def __init__(self, escalar=None, primero=None):
            self._escalar = escalar
            self._primero = primero

        def filter(self, *args, **kwargs):
            return self

        def scalar(self):
            return self._escalar

        def first(self):
            return self._primero

    class _DbMonthly:
        def __init__(self):
            self.respuestas = [_Q(escalar=0), _Q(primero=None)]
            self.agregados = []
            self.commits = 0

        def query(self, *args, **kwargs):
            return self.respuestas.pop(0)

        def add(self, obj):
            self.agregados.append(obj)

        def commit(self):
            self.commits += 1

    monkeypatch.setattr(kpis_populate, "calcular_embudo_conversion", lambda *a, **k: {
        "alumnos_prueba": 0, "alumnos_clase_prueba_ejecutada": 0,
        "alumnos_plan_comprado": 0, "conversion_rate": None})
    monkeypatch.setattr(kpis_populate, "calcular_asistencia_mes", lambda *a, **k: {
        "asistentes": 20, "reservas": 40, "reservas_marcadas": 20,
        "asistencia_promedio": ocupacion,
        "clases_realizadas": 10, "clases_con_asistencia": marcadas})
    monkeypatch.setattr(kpis_populate.metricas, "alumnos_vigentes", lambda *a, **k: 10)
    monkeypatch.setattr(kpis_populate.metricas, "retencion_cohorte", lambda *a, **k: (None, 0))
    monkeypatch.setattr(kpis_populate.metricas, "churn_desde_retencion", lambda *a, **k: None)
    monkeypatch.setattr(kpis_populate.metricas, "mrr", lambda *a, **k: 0)
    monkeypatch.setattr(kpis_populate.metricas, "ingresos_netos", lambda *a, **k: 0)
    monkeypatch.setattr(kpis_populate.metricas, "ventas_bazar", lambda *a, **k: 0)
    monkeypatch.setattr(kpis_populate.metricas, "ocupacion_detalle", lambda *a, **k: {
        "pct": ocupacion, "clases_con_asistencia": marcadas, "clases": 10,
        "cupo_marcadas": 20 if marcadas else 0, "reservas_marcadas": 20 if marcadas else 0})
    monkeypatch.setattr(kpis_populate, "hoy_santiago", lambda: date(2026, 12, 31))

    db = _DbMonthly()
    resultado = kpis_populate._upsert_mes_monthly(db, 7, 2026, 12)
    assert db.commits == 1 and len(db.agregados) == 1
    return db.agregados[0], resultado


def test_snapshot_mensual_guarda_null_solo_sin_clases_marcadas(monkeypatch):
    fila, resultado = _snapshot_mensual(monkeypatch, marcadas=0, ocupacion=None)
    assert fila.asistencia_promedio is None
    assert fila.ocupacion_promedio is None
    assert resultado["valores"]["asistencia_promedio"] is None
    assert resultado["valores"]["ocupacion_suficiente"] is False


def test_snapshot_mensual_con_una_clase_marcada_publica_numero(monkeypatch):
    fila, resultado = _snapshot_mensual(monkeypatch, marcadas=1, ocupacion=100.0)
    assert fila.ocupacion_promedio == 100.0
    assert fila.asistencia_promedio == 100.0
    # `ocupacion_suficiente` ahora significa "hay al menos una clase marcada".
    assert resultado["valores"]["ocupacion_suficiente"] is True


def test_ocupacion_mes_por_clase_y_desglose_con_definicion_nueva():
    from app.services import dashboard_admin as svc
    from app.api.v1 import kpis

    class _ResFila:
        def __init__(self, filas=None, scalar=0):
            self._filas = filas or []
            self._scalar = scalar

        def fetchall(self):
            return self._filas

        def scalar(self):
            return self._scalar

    class _DbOc:
        def __init__(self, filas):
            self.filas = filas
            self.llamadas = 0

        def execute(self, *args, **kwargs):
            self.llamadas += 1
            if self.llamadas == 1:
                return _ResFila(filas=self.filas)
            return _ResFila(scalar=0)

    def _clase(idx, asistentes, cupo=10):
        return SimpleNamespace(
            id=idx, fecha=date(2026, 12, idx), hora_inicio=None,
            disciplina="CrossFit", coach=None, cupo_maximo=cupo,
            asistentes=asistentes)

    # 9 clases: 4 marcadas con 1 asistente de 10 cupos -> 4 / 40 = 10 % (sin umbral).
    filas = [_clase(i + 1, 1 if i < 4 else 0) for i in range(9)]
    res = svc.ocupacion_mes_por_clase(_DbOc(filas), 7, anio=2026, mes=12)
    assert res["total_pct"] == 10.0
    assert res["clases_realizadas"] == 9
    assert res["clases_con_asistencia"] == 4
    assert res["asistentes"] == 4 and res["cupo"] == 40  # cupo de las marcadas
    # El detalle lista cada clase y marca cuáles cuentan, más reciente primero.
    assert len(res["clases"]) == 9
    assert [c["cuenta"] for c in res["clases"]] == [False] * 5 + [True] * 4
    assert [c["fecha"] for c in res["clases"] if c["cuenta"]] == [
        "2026-12-04", "2026-12-03", "2026-12-02", "2026-12-01"]
    # Cada clase se lee sola: 20 cupos con 20 asistentes = 100 %.
    res = svc.ocupacion_mes_por_clase(
        _DbOc([_clase(1, 20, cupo=20)]), 7, anio=2026, mes=12)
    assert res["total_pct"] == 100.0
    assert res["clases"][0]["pct"] == 100.0 and res["clases"][0]["cuenta"] is True
    # Sin ninguna clase marcada: total None; la lista trae todas con cuenta=False.
    filas = [_clase(i + 1, 0) for i in range(3)]
    res = svc.ocupacion_mes_por_clase(_DbOc(filas), 7, anio=2026, mes=12)
    assert res["total_pct"] is None
    assert res["clases_realizadas"] == 3
    assert res["clases_con_asistencia"] == 0
    assert len(res["clases"]) == 3 and not any(c["cuenta"] for c in res["clases"])
    assert res["asistentes"] == 0 and res["cupo"] == 0
    # Cero clases -> None.
    res = svc.ocupacion_mes_por_clase(_DbOc([]), 7, anio=2026, mes=12)
    assert res["total_pct"] is None
    assert res["clases_realizadas"] == 0 and res["clases"] == []

    # Desglose /kpis/desglose/ocupacion: mismos totales (de metricas_service).
    class _ResDesglose:
        def __init__(self, filas=None, tuple_first=None):
            self._filas = filas or []
            self._tuple = tuple_first

        def fetchall(self):
            return self._filas

        def first(self):
            return self._tuple

    class _DbDesglose:
        def __init__(self, filas, detalle):
            self._filas = filas
            self._detalle = detalle
            self.llamadas = 0

        def execute(self, *args, **kwargs):
            self.llamadas += 1
            if self.llamadas == 1:
                return _ResDesglose(tuple_first=self._detalle)
            return _ResDesglose(filas=self._filas)

    raw = [SimpleNamespace(fecha=date(2026, 12, i + 1), disciplina="CrossFit",
                           cupo_maximo=10, asistentes=1 if i < 4 else 0)
           for i in range(9)]
    # (asistentes, asistentes_cupo, cupo, reservas, reservas_todas, clases,
    #  clases_con_asistencia, cupo_marcadas, reservas_marcadas)
    datos = kpis.desglose_ocupacion(
        periodo="mes", year=2026, month=12, pagina=1, por_pagina=50,
        current_user={"tenant_id": 7},
        db=_DbDesglose(raw, (4, 4, 90, 36, 36, 9, 4, 40, 4)))
    assert datos["total_cuadre"] == 10.0
    assert datos["clases_realizadas"] == 9
    assert datos["clases_con_asistencia"] == 4
    assert len(datos["filas"]) == 4 and datos["total_filas"] == 4
    assert [f["fecha"] for f in datos["filas"]] == [
        "2026-12-04", "2026-12-03", "2026-12-02", "2026-12-01"]
    # Sin ninguna marcada: total None y filas vacías.
    raw_sin = [SimpleNamespace(fecha=date(2026, 12, i + 1), disciplina="CrossFit",
                               cupo_maximo=10, asistentes=0)
               for i in range(3)]
    datos = kpis.desglose_ocupacion(
        periodo="mes", year=2026, month=12, pagina=1, por_pagina=50,
        current_user={"tenant_id": 7},
        db=_DbDesglose(raw_sin, (0, 0, 30, 10, 10, 3, 0, 0, 0)))
    assert datos["total_cuadre"] is None and datos["filas"] == []
    assert datos["clases_realizadas"] == 3 and datos["clases_con_asistencia"] == 0


def test_desglose_asistencia_usa_el_mismo_conjunto_de_clases_marcadas():
    from app.api.v1 import kpis

    class _ResAsis:
        def __init__(self, filas=None, tuple_first=None):
            self._filas = filas or []
            self._tuple = tuple_first

        def fetchall(self):
            return self._filas

        def first(self):
            return self._tuple

    class _DbAsis:
        def __init__(self, filas, detalle):
            self._filas = filas
            self._detalle = detalle
            self.llamadas = 0

        def execute(self, *args, **kwargs):
            self.llamadas += 1
            if self.llamadas == 1:
                return _ResAsis(tuple_first=self._detalle)
            return _ResAsis(filas=self._filas)

    # 3 clases realizadas; 1 marcada con 4 asistentes de 5 reservas confirmadas.
    # Las otras dos tienen reservas confirmadas (6 cada una) sin asistencia marcada.
    raw = [
        SimpleNamespace(fecha=date(2026, 12, 3), disciplina="CrossFit",
                        asistentes=4, confirmadas=5),
        SimpleNamespace(fecha=date(2026, 12, 2), disciplina="CrossFit",
                        asistentes=0, confirmadas=6),
        SimpleNamespace(fecha=date(2026, 12, 1), disciplina="CrossFit",
                        asistentes=0, confirmadas=6),
    ]
    # (asistentes, asistentes_cupo, cupo, reservas, reservas_todas, clases,
    #  clases_con_asistencia, cupo_marcadas, reservas_marcadas)
    datos = kpis.desglose_asistencia(
        periodo="mes", year=2026, month=12, pagina=1, por_pagina=50,
        current_user={"tenant_id": 7},
        db=_DbAsis(raw, (4, 4, 30, 17, 17, 3, 1, 10, 5)))
    assert datos["total_cuadre"] == 80.0, "4 asistentes / 5 reservas de la clase marcada"
    assert datos["clases_realizadas"] == 3 and datos["clases_con_asistencia"] == 1
    assert datos["total_filas"] == 3

    # Sin ninguna clase marcada -> None ("Sin datos").
    datos = kpis.desglose_asistencia(
        periodo="mes", year=2026, month=12, pagina=1, por_pagina=50,
        current_user={"tenant_id": 7},
        db=_DbAsis([SimpleNamespace(fecha=date(2026, 12, 1), disciplina="CrossFit",
                                    asistentes=0, confirmadas=6)],
                   (0, 0, 30, 17, 17, 3, 0, 0, 0)))
    assert datos["total_cuadre"] is None
    assert datos["clases_realizadas"] == 3 and datos["clases_con_asistencia"] == 0


def test_ocupacion_por_disciplina_usa_cupo_de_las_clases_marcadas():
    from app.api.v1 import reportes

    class _Res:
        def __init__(self, filas):
            self._filas = filas

        def fetchall(self):
            return self._filas

    class _Db:
        def __init__(self, fila):
            self._fila = fila

        def execute(self, *args, **kwargs):
            return _Res([self._fila])

    # 4 de 9 clases marcadas: 70 asistentes sobre 100 cupos de las marcadas -> 70 %.
    fila = SimpleNamespace(
        id=1, nombre="CrossFit", total_clases=9, clases_sin_tope=0,
        asistentes=70, asistentes_con_tope=70, cupo=1000, cupo_marcadas=100,
        alumnos_unicos=5, reservas=80, clases_con_asistencia=4)
    res = reportes._ocupacion_por_disciplina(
        _Db(fila), 7, datetime(2026, 12, 1), datetime(2026, 12, 19))
    assert res[0]["ocupacion_pct"] == 70
    assert res[0]["cupo_marcadas"] == 100 and res[0]["cupo_total"] == 1000
    assert res[0]["clases_con_asistencia"] == 4
    assert res[0]["clases_con_cupo"] == 9

    # 1 de 10 clases marcada: ya publica (20 asistentes / 20 cupos = 100 %).
    fila.clases, fila.clases_con_asistencia = 10, 1
    fila.asistentes_con_tope, fila.cupo_marcadas = 20, 20
    res = reportes._ocupacion_por_disciplina(
        _Db(fila), 7, datetime(2026, 12, 1), datetime(2026, 12, 19))
    assert res[0]["ocupacion_pct"] == 100

    # Sin clases marcadas -> None ("Sin datos").
    fila.asistentes_con_tope, fila.cupo_marcadas = 0, 0
    fila.clases_con_asistencia = 0
    res = reportes._ocupacion_por_disciplina(
        _Db(fila), 7, datetime(2026, 12, 1), datetime(2026, 12, 19))
    assert res[0]["ocupacion_pct"] is None

    formato = (RAIZ / "frontend/src/utils/formato.js").read_text(
        encoding="utf-8")
    assert ("Calculado con las ${con} clases con asistencia marcada de "
            "${total} realizadas") in formato
    for rel in (
        "frontend/src/pages/admin/Dashboard.jsx",
        "frontend/src/pages/admin/Reportes.jsx",
        "frontend/src/pages/admin/Kpis.jsx",
        "frontend/src/pages/admin/InicioMobileAdmin.jsx",
        "frontend/src/components/dashboard/PanelesNegocio.jsx",
    ):
        assert "textoOcupacion" in (RAIZ / rel).read_text(encoding="utf-8"), rel
    panel = (RAIZ / "frontend/src/components/dashboard/PanelAsistenciaReal.jsx"
             ).read_text(encoding="utf-8")
    assert "TEXTO_UMBRAL_ASISTENCIA_REAL" not in panel
    assert "mitad de las clases" not in panel


def test_migracion_105_hace_nullable_ocupacion_y_asistencia():
    ruta = BACKEND / "alembic/versions/105_kpis_ocupacion_nullable.py"
    fuente = ruta.read_text(encoding="utf-8")
    assert 'revision: str = "105_kpis_ocupacion_nullable"' in fuente
    assert len("105_kpis_ocupacion_nullable") <= 32
    assert 'down_revision: Union[str, None] = "104_notificacion_contenido"' in fuente
    assert fuente.count("ALTER COLUMN ocupacion_promedio DROP NOT NULL") == 2
    assert fuente.count("ALTER COLUMN asistencia_promedio DROP NOT NULL") == 1
    assert "daily_kpis" in fuente and "monthly_kpis" in fuente
    assert DailyKpi.__table__.columns["ocupacion_promedio"].nullable is True
    assert MonthlyKpi.__table__.columns["ocupacion_promedio"].nullable is True
    assert MonthlyKpi.__table__.columns["asistencia_promedio"].nullable is True


def test_no_hay_datos_en_ui_y_reservas_sobre_cupo_solo_en_reportes_y_kpis():
    dashboard = (RAIZ / "frontend/src/pages/admin/Dashboard.jsx").read_text(encoding="utf-8")
    movil = (RAIZ / "frontend/src/pages/admin/InicioMobileAdmin.jsx").read_text(
        encoding="utf-8")
    reportes = (RAIZ / "frontend/src/pages/admin/Reportes.jsx").read_text(encoding="utf-8")
    kpis_jsx = (RAIZ / "frontend/src/pages/admin/Kpis.jsx").read_text(encoding="utf-8")
    formato_src = (RAIZ / "frontend/src/utils/formato.js").read_text(encoding="utf-8")
    assert "Sin datos" in formato_src
    for fuente in (dashboard, movil):
        assert "formatPorcentaje" in fuente
    for fuente in (reportes, kpis_jsx):
        assert "Sin datos" in fuente
    # "Reservas sobre cupo" se oculta del dashboard (escritorio y celular),
    # pero sigue existiendo en Reportes y KPIs junto a su definición.
    assert "Reservas sobre cupo" not in dashboard
    assert "reservasSobreCupo" not in dashboard
    assert "Reservas sobre cupo" not in movil
    assert "reservasSobreCupo" not in movil
    for fuente in (reportes, kpis_jsx):
        assert "Reservas sobre cupo" in fuente or "reservas sobre cupo" in fuente.lower()
        assert "no es asistencia real" in fuente.lower()
    assert "porcentajeConBase" in (RAIZ / "frontend/src/utils/formato.js").read_text(
        encoding="utf-8") or "en ${conDato} de ${total} clases" in (
        RAIZ / "frontend/src/utils/formato.js").read_text(encoding="utf-8")


def test_detalle_ocupacion_simplificado_lista_con_tope_y_formato_coma():
    panel = (RAIZ / "frontend/src/components/dashboard/PanelesNegocio.jsx").read_text(
        encoding="utf-8")
    dashboard = (RAIZ / "frontend/src/pages/admin/Dashboard.jsx").read_text(
        encoding="utf-8")
    movil = (RAIZ / "frontend/src/pages/admin/InicioMobileAdmin.jsx").read_text(
        encoding="utf-8")
    formato = (RAIZ / "frontend/src/utils/formato.js").read_text(encoding="utf-8")

    # Resumen sin tarjetas repetidas y "Clases sin tope" condicional.
    assert 'label="Base de ocupación"' not in panel
    assert 'label="Clases con cupo"' not in panel
    assert 'label="Ocupación del mes"' in panel
    assert 'label="Asistencias / cupo"' in panel
    assert 'label="Clases realizadas"' in panel
    assert 'sinTope > 0 &&' in panel
    # Lista con tope de 10, botón Ver más y mensaje cuando no hay asistencia.
    assert "CLASES_VISIBLES = 10" in panel
    assert "Ver más" in panel
    assert "Aun no hay clases con asistencia marcada este mes." in panel
    assert ".filter((clase) => Number(clase?.asistentes || 0) > 0)" in panel
    # Formato chileno centralizado en formato.js (coma decimal, nunca punto).
    assert "export const formatPorcentaje" in formato
    assert "toLocaleString('es-CL'" in formato
    for fuente in (dashboard, movil, panel):
        assert "formatPorcentaje" in fuente
    assert "`${resumenAdmin.ocupacionReal}%`" not in dashboard
    assert "`${resumenAdmin.asistenciaReal}%`" not in dashboard
    assert "`${resumenAdmin.ocupacionReal}%`" not in movil
    assert "`${resumenAdmin.asistenciaReal}%`" not in movil
    assert "`${totalPct}%`" not in panel
    assert "`${clase.pct}%`" not in panel
    # El detalle de Ocupación muestra solo la base, sin repetir el porcentaje.
    assert "incluirPorcentaje: false" in panel
    # Reportes conserva sus tarjetas y también formatea con coma.
    reportes = (RAIZ / "frontend/src/pages/admin/Reportes.jsx").read_text(
        encoding="utf-8")
    assert "formatPorcentaje" in reportes
    assert "`${reportData.asistenciaPromedio}%`" not in reportes
    assert "`${reportData.reservasSobreCupo}%`" not in reportes


# ── Decisión 6: En riesgo activo y vencimientos 7 días ───────────────────────
def test_en_riesgo_usa_activos_en_kpis_dashboard_y_fidelizacion():
    kpis_jsx = (RAIZ / "frontend/src/pages/admin/Kpis.jsx").read_text(encoding="utf-8")
    fidelizacion = (RAIZ / "frontend/src/pages/admin/Fidelizacion.jsx").read_text(encoding="utf-8")
    resumen = (RAIZ / "frontend/src/components/dashboard/useResumenAdmin.js").read_text(encoding="utf-8")
    assert "churn.criticos_activos" in kpis_jsx and "churn.altos_activos" in kpis_jsx
    assert "criticos_activos" in fidelizacion and "altos_activos" in fidelizacion
    assert "riesgo_activo_total" in fidelizacion
    assert "criticos_activos" in resumen and "altos_activos" in resumen
    fuente_churn = inspect.getsource(kpis.get_predictions_churn)
    assert "criticos_activos" in fuente_churn and "riesgo_activo_total" in fuente_churn


def test_vencimientos_siete_dias_sin_pruebas_y_fecha_chile():
    from app.api.v1 import fidelizacion
    firma = inspect.signature(fidelizacion.vencimientos_inminentes)
    assert firma.parameters["dias_umbral"].default == 7
    fuente = inspect.getsource(fidelizacion.vencimientos_inminentes)
    assert "Usuario.es_prueba.is_(False)" in fuente
    assert "Usuario.rol == 'alumno'" in fuente
    assert "hoy_santiago()" in fuente
    dashboard = (RAIZ / "frontend/src/pages/admin/Dashboard.jsx").read_text(encoding="utf-8")
    fidel = (RAIZ / "frontend/src/pages/admin/Fidelizacion.jsx").read_text(encoding="utf-8")
    kpis_jsx = (RAIZ / "frontend/src/pages/admin/Kpis.jsx").read_text(encoding="utf-8")
    assert "Próximos 7 días" in dashboard
    assert "≤ 7 días" in fidel and "Próximos 7 días" in fidel
    assert "hoyChileStr" in fidel
    assert "Próximos 7 días" in kpis_jsx and "Vencimientos próximos 7 días" in kpis_jsx
    assert "/api/v1/fidelizacion/tenant/" in fidel
    assert "total_vencimientos" in fidel and "lista de vencimientos" in fidel
    # El detalle de riesgo replica los filtros de usuario del churn.
    riesgo_src = inspect.getsource(kpis.desglose_riesgo)
    assert "Usuario.es_prueba.is_(False)" in riesgo_src
    assert "ESTADOS_USUARIO_SIN_MRR" in riesgo_src


# ── Decisión 7: formato ──────────────────────────────────────────────────────
def test_formato_clp_chileno_en_backend_y_frontend():
    assert reportes_service._fmt_clp(1234567) == "$1.234.567"
    assert reportes_service._fmt_clp(0) == "$0"
    assert reportes_service._fmt_pct(12.34) == "+12,3%"
    assert reportes_service._fmt_pct(None) == "—"
    formato = (RAIZ / "frontend/src/utils/formato.js").read_text(encoding="utf-8")
    assert "formatCLP" in formato and "formatCompactCLP" in formato
    assert "toLocaleString('es-CL')" in formato
    reportes = (RAIZ / "frontend/src/pages/admin/Reportes.jsx").read_text(encoding="utf-8")
    assert "formatCompact(" not in reportes, "el compacto solo se usa en ejes (formatCompactCLP)"
    assert "formatCompactCLP(v)" in reportes
    assert "formatCLP(reportData?.mrr" in reportes
    # Fechas/cortes en Chile en el servicio de Excel.
    auditoria = inspect.getsource(reportes_service._corte_suscripciones)
    assert "hoy_santiago()" in auditoria and "timezone.utc" not in auditoria

