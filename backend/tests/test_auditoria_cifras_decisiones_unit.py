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


def test_ocupacion_detalle_separa_asistencia_de_reservas_sobre_cupo():
    db = _SesionSql([_Res((0, 100, 40, 9, 0))])
    det = metricas.ocupacion_detalle(db, 7, date(2026, 12, 1),
                                     date(2026, 12, 19))
    assert det["pct"] is None, "sin asistencia confirmada -> Sin datos"
    assert det["pct_reservas"] == 40.0, "reservas/cupo es el indicador independiente"
    assert det["clases"] == 9 and det["clases_con_asistencia"] == 0
    assert det["cobertura_suficiente"] is False


def test_umbral_ocupacion_justo_bajo_50_da_none_y_50_o_mas_da_porcentaje():
    assert metricas.UMBRAL_OCUPACION_COBERTURA == 0.5
    # 4 de 9 = 44.44% -> justo bajo el 50%, no se publica porcentaje.
    assert metricas.ocupacion_cumple_umbral(4, 9) is False
    db = _SesionSql([_Res((70, 1000, 100, 9, 4))])
    det = metricas.ocupacion_detalle(db, 7, date(2026, 12, 1),
                                     date(2026, 12, 19))
    assert det["pct"] is None
    assert det["pct_reservas"] == 10.0, "Reservas sobre cupo no cambia por el umbral"
    assert det["clases"] == 9 and det["clases_con_asistencia"] == 4

    # 5 de 10 = 50% -> cumple (inclusive).
    assert metricas.ocupacion_cumple_umbral(5, 10) is True
    db = _SesionSql([_Res((62, 100, 50, 10, 5))])
    det = metricas.ocupacion_detalle(db, 7, date(2026, 12, 1),
                                     date(2026, 12, 19))
    assert det["pct"] == 62.0
    assert det["pct_reservas"] == 50.0
    assert det["cobertura_suficiente"] is True


def test_umbral_ocupacion_cero_clases_da_none():
    assert metricas.ocupacion_cumple_umbral(0, 0) is False
    assert metricas.ocupacion_cumple_umbral(0, 10) is False
    db = _SesionSql([_Res((0, 0, 0, 0, 0))])
    det = metricas.ocupacion_detalle(db, 7, date(2026, 12, 1),
                                     date(2026, 12, 19))
    assert det["pct"] is None
    assert det["clases"] == 0 and det["clases_con_asistencia"] == 0


# ── Asistencia REAL con el mismo umbral de cobertura que la ocupación ────────
class _QueryAsistencia:
    """Query ORM falsa para `calcular_asistencia_mes` (sin BD)."""

    def __init__(self, escalar=None, filas=None):
        self._escalar = escalar
        self._filas = filas

    def join(self, *args, **kwargs):
        return self

    def filter(self, *args, **kwargs):
        return self

    def distinct(self):
        return self

    def scalar(self):
        return self._escalar

    def all(self):
        return list(self._filas or [])


class _DbAsistencia:
    def __init__(self, respuestas):
        self.respuestas = list(respuestas)

    def query(self, *args, **kwargs):
        return self.respuestas.pop(0)


def _asistencia_mes(con_asistencia, realizadas, asistentes=6, reservas=10):
    from app.api.v1 import kpis_populate

    clases = [(i + 1, 10) for i in range(realizadas)]
    con_asis = [(i + 1,) for i in range(con_asistencia)]
    db = _DbAsistencia([
        _QueryAsistencia(escalar=asistentes),
        _QueryAsistencia(escalar=reservas),
        _QueryAsistencia(filas=clases),
        _QueryAsistencia(filas=con_asis),
    ])
    return kpis_populate.calcular_asistencia_mes(
        db, 7, date(2026, 12, 1), date(2026, 12, 19))


def test_asistencia_real_bajo_el_umbral_es_none_con_la_base_presente():
    datos = _asistencia_mes(con_asistencia=4, realizadas=9)
    assert datos["asistencia_promedio"] is None, (
        "4 de 9 clases (44,4%) no cubre el 50%: Sin datos, no un % falso")
    assert datos["clases_realizadas"] == 9
    assert datos["clases_con_asistencia"] == 4
    assert datos["asistentes"] == 6
    assert datos["reservas"] == 10


def test_asistencia_real_justo_en_el_umbral_publica_el_porcentaje():
    datos = _asistencia_mes(con_asistencia=5, realizadas=10)
    assert datos["asistencia_promedio"] == 60.0
    assert datos["clases_realizadas"] == 10
    assert datos["clases_con_asistencia"] == 5
    # 1 de 2 clases (50% exacto, inclusive) también publica.
    datos_borde = _asistencia_mes(con_asistencia=1, realizadas=2)
    assert datos_borde["asistencia_promedio"] == 60.0


def test_asistencia_real_sin_clases_realizadas_es_none():
    datos = _asistencia_mes(con_asistencia=0, realizadas=0, asistentes=0,
                            reservas=0)
    assert datos["asistencia_promedio"] is None
    assert datos["clases_realizadas"] == 0
    assert datos["clases_con_asistencia"] == 0
    assert datos["asistentes"] == 0 and datos["reservas"] == 0


def test_snapshot_mensual_guarda_null_de_asistencia_bajo_el_umbral(monkeypatch):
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
        "asistentes": 6, "reservas": 10, "asistencia_promedio": None,
        "clases_realizadas": 9, "clases_con_asistencia": 4})
    monkeypatch.setattr(kpis_populate.metricas, "alumnos_vigentes", lambda *a, **k: 10)
    monkeypatch.setattr(kpis_populate.metricas, "retencion_cohorte", lambda *a, **k: (None, 0))
    monkeypatch.setattr(kpis_populate.metricas, "churn_desde_retencion", lambda *a, **k: None)
    monkeypatch.setattr(kpis_populate.metricas, "mrr", lambda *a, **k: 0)
    monkeypatch.setattr(kpis_populate.metricas, "ingresos_netos", lambda *a, **k: 0)
    monkeypatch.setattr(kpis_populate.metricas, "ventas_bazar", lambda *a, **k: 0)
    monkeypatch.setattr(kpis_populate.metricas, "ocupacion_promedio", lambda *a, **k: None)
    monkeypatch.setattr(kpis_populate, "hoy_santiago", lambda: date(2026, 12, 31))

    db = _DbMonthly()
    resultado = kpis_populate._upsert_mes_monthly(db, 7, 2026, 12)

    assert db.commits == 1 and len(db.agregados) == 1
    fila = db.agregados[0]
    assert fila.asistencia_promedio is None
    assert fila.ocupacion_promedio is None
    assert resultado["valores"]["asistencia_promedio"] is None


def test_umbral_se_aplica_en_dashboard_y_desglose_de_ocupacion():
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

    def _clase(idx, asistentes):
        return SimpleNamespace(
            id=idx, fecha=date(2026, 12, idx), hora_inicio=None,
            disciplina="CrossFit", coach=None, cupo_maximo=10,
            asistentes=asistentes)

    # 9 clases, asistencia marcada en 4 (44.4%) -> total None, base visible.
    filas = [_clase(i + 1, 1 if i < 4 else 0) for i in range(9)]
    res = svc.ocupacion_mes_por_clase(_DbOc(filas), 7, anio=2026, mes=12)
    assert res["total_pct"] is None
    assert res["clases_realizadas"] == 9
    assert res["clases_con_asistencia"] == 4
    # La lista solo trae clases con asistencia confirmada, más reciente primero.
    assert len(res["clases"]) == 4
    assert all(c["asistentes"] > 0 for c in res["clases"])
    assert [c["fecha"] for c in res["clases"]] == [
        "2026-12-04", "2026-12-03", "2026-12-02", "2026-12-01"]

    # 10 clases, asistencia en 5 (50%) -> publica porcentaje.
    filas = [_clase(i + 1, 1 if i < 5 else 0) for i in range(10)]
    res = svc.ocupacion_mes_por_clase(_DbOc(filas), 7, anio=2026, mes=12)
    assert res["total_pct"] == 5.0  # 5 asistentes / 100 cupos
    assert res["clases_realizadas"] == 10
    assert res["clases_con_asistencia"] == 5
    assert len(res["clases"]) == 5

    # Clases realizadas sin ninguna asistencia marcada: lista vacía y totales
    # completos (el cupo y las clases realizadas se conservan).
    filas = [_clase(i + 1, 0) for i in range(3)]
    res = svc.ocupacion_mes_por_clase(_DbOc(filas), 7, anio=2026, mes=12)
    assert res["clases"] == []
    assert res["clases_realizadas"] == 3
    assert res["clases_con_asistencia"] == 0
    assert res["asistentes"] == 0
    assert res["cupo"] == 30
    assert res["total_pct"] is None

    # Cero clases -> None.
    res = svc.ocupacion_mes_por_clase(_DbOc([]), 7, anio=2026, mes=12)
    assert res["total_pct"] is None
    assert res["clases_realizadas"] == 0
    assert res["clases"] == []

    # Desglose /kpis/desglose/ocupacion: 4 de 9 clases -> total None.
    class _ResDesglose:
        def __init__(self, filas):
            self._filas = filas

        def fetchall(self):
            return self._filas

    class _DbDesglose:
        def __init__(self, filas):
            self._filas = filas

        def execute(self, *args, **kwargs):
            return _ResDesglose(self._filas)

    raw = [SimpleNamespace(fecha=date(2026, 12, i + 1), disciplina="CrossFit",
                           cupo_maximo=10, asistentes=1 if i < 4 else 0)
           for i in range(9)]
    datos = kpis.desglose_ocupacion(
        periodo="mes", year=2026, month=12, pagina=1, por_pagina=50,
        current_user={"tenant_id": 7}, db=_DbDesglose(raw))
    assert datos["total_cuadre"] is None
    assert datos["clases_realizadas"] == 9
    assert datos["clases_con_asistencia"] == 4
    # Solo filas con asistencia confirmada, ordenadas de más reciente a más antigua.
    assert len(datos["filas"]) == 4
    assert datos["total_filas"] == 4
    assert all(f["asistentes"] > 0 for f in datos["filas"])
    assert [f["fecha"] for f in datos["filas"]] == [
        "2026-12-04", "2026-12-03", "2026-12-02", "2026-12-01"]

    # Sin asistencia confirmada: filas vacías, totales y base intactos.
    raw_sin = [SimpleNamespace(fecha=date(2026, 12, i + 1), disciplina="CrossFit",
                               cupo_maximo=10, asistentes=0)
               for i in range(3)]
    datos = kpis.desglose_ocupacion(
        periodo="mes", year=2026, month=12, pagina=1, por_pagina=50,
        current_user={"tenant_id": 7}, db=_DbDesglose(raw_sin))
    assert datos["filas"] == []
    assert datos["total_filas"] == 0
    assert datos["clases_realizadas"] == 3
    assert datos["clases_con_asistencia"] == 0
    assert datos["total_cuadre"] is None


def test_umbral_ocupacion_en_reportes_por_disciplina_y_ui():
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

    # 4 de 9 clases con asistencia (44.4%): sin porcentaje.
    fila = SimpleNamespace(
        id=1, nombre="CrossFit", total_clases=9, clases_sin_tope=0,
        asistentes=70, asistentes_con_tope=70, cupo=1000,
        alumnos_unicos=5, reservas=80, clases_con_asistencia=4)
    res = reportes._ocupacion_por_disciplina(
        _Db(fila), 7, datetime(2026, 12, 1), datetime(2026, 12, 19))
    assert res[0]["ocupacion_pct"] is None
    assert res[0]["clases_con_asistencia"] == 4
    assert res[0]["clases_con_cupo"] == 9

    # 5 de 10 (50%): porcentaje.
    fila.clases, fila.clases_con_asistencia = 10, 5
    fila.cupo, fila.asistentes_con_tope = 100, 50
    res = reportes._ocupacion_por_disciplina(
        _Db(fila), 7, datetime(2026, 12, 1), datetime(2026, 12, 19))
    assert res[0]["ocupacion_pct"] == 50

    formato = (RAIZ / "frontend/src/utils/formato.js").read_text(
        encoding="utf-8")
    assert "Asistencia marcada en ${con} de ${total} clases" in formato
    for rel in (
        "frontend/src/pages/admin/Dashboard.jsx",
        "frontend/src/pages/admin/Reportes.jsx",
        "frontend/src/pages/admin/Kpis.jsx",
        "frontend/src/pages/admin/InicioMobileAdmin.jsx",
        "frontend/src/components/dashboard/PanelesNegocio.jsx",
    ):
        assert "textoOcupacion" in (RAIZ / rel).read_text(encoding="utf-8"), rel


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

