"""Clases ejecutadas = clase realizada Y con >=1 reserva confirmada de alumno real.

Unitario sin BD ni red:
  * predicado SQL único `sql_clase_ejecutada` (realizada + EXISTS reserva
    `confirmada` de usuario `rol='alumno'` y `NOT es_prueba`);
  * espejo Python `es_clase_ejecutada` con los casos pedidos: realizada con
    reservas cuenta; realizada sin reservas no; sólo canceladas no; cancelada
    no; reservas de cuentas de prueba / rol no alumno no;
  * que mensual en vivo (`calcular_actividad_mes`), diario
    (`populate_daily_kpis`) y desglose (`desglose_clases`) usen el MISMO helper;
  * que ocupación/asistencia no cambien de fórmula (siguen con `sql_clase_realizada`);
  * que reportes use el mismo helper para `clasesImpartidas`/clases por coach.

    cd backend && py -3.12 -m pytest tests/test_clases_ejecutadas_unit.py -q --noconftest
"""
import inspect
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import kpis, kpis_populate, reportes  # noqa: E402
from app.services import clases_service as cs  # noqa: E402
from app.services import metricas_service  # noqa: E402


def _res(estado="confirmada", rol="alumno", es_prueba=False):
    return SimpleNamespace(estado=estado, rol=rol, es_prueba=es_prueba)


class _EnumValor:
    def __init__(self, value):
        self.value = value


def test_sql_clase_ejecutada_exige_realizada_y_reserva_confirmada_real():
    sql = cs.sql_clase_ejecutada("c")
    assert cs.sql_clase_realizada("c") in sql, "parte de 'clase realizada'"
    assert "EXISTS (" in sql
    assert "FROM reservas r" in sql
    assert "JOIN usuarios u" in sql
    assert "r.clase_id = c.id" in sql
    assert "r.tenant_id = c.tenant_id" in sql
    assert "u.tenant_id = r.tenant_id" in sql
    assert "r.estado = 'confirmada'" in sql
    assert "u.rol = 'alumno'" in sql
    assert "NOT u.es_prueba" in sql
    # No es un estado alternativo ni "cualquier reserva viva".
    assert "cancelada" not in sql.replace("NOT c.cancelada", "")
    assert "reserved" not in sql


def test_reserva_confirmada_cuenta_espejo_python():
    assert cs.reserva_confirmada_cuenta("confirmada", "alumno", False) is True
    assert cs.reserva_confirmada_cuenta(
        _EnumValor("confirmada"), _EnumValor("alumno"), False) is True
    assert cs.reserva_confirmada_cuenta("cancelada", "alumno", False) is False
    assert cs.reserva_confirmada_cuenta("reserved", "alumno", False) is False
    assert cs.reserva_confirmada_cuenta("confirmada", "coach", False) is False
    assert cs.reserva_confirmada_cuenta("confirmada", "alumno", True) is False


def test_clase_realizada_con_reserva_confirmada_cuenta():
    assert cs.es_clase_ejecutada(True, [_res()]) is True


def test_clase_realizada_sin_reservas_no_cuenta():
    assert cs.es_clase_ejecutada(True, []) is False
    assert cs.es_clase_ejecutada(True, None) is False


def test_clase_con_solo_reservas_canceladas_no_cuenta():
    assert cs.es_clase_ejecutada(
        True, [_res(estado="cancelada"), _res(estado="cancelada")]) is False
    assert cs.es_clase_ejecutada(
        True, [_res(estado="cancelada"), _res()]) is True


def test_clase_cancelada_o_no_realizada_no_cuenta():
    assert cs.es_clase_ejecutada(False, [_res()]) is False


def test_reservas_de_cuentas_de_prueba_o_rol_no_alumno_no_cuentan():
    assert cs.es_clase_ejecutada(True, [_res(es_prueba=True)]) is False
    assert cs.es_clase_ejecutada(True, [_res(rol="coach")]) is False
    assert cs.es_clase_ejecutada(
        True, [_res(es_prueba=True), _res(rol="coach")]) is False


class _QueryEjecutadas:
    def __init__(self):
        self.filtros = []

    def filter(self, *criterios):
        self.filtros.extend(criterios)
        return self

    def scalar(self):
        return 3


class _DbEjecutadas:
    def __init__(self):
        self.query_obj = _QueryEjecutadas()

    def query(self, *args):
        return self.query_obj


def test_calcular_actividad_mes_consulta_con_el_helper_unico(monkeypatch):
    db = _DbEjecutadas()
    monkeypatch.setattr(kpis_populate, "listar_cancelaciones", lambda *a, **k: [])
    monkeypatch.setattr(kpis_populate, "calcular_asistencia_mes", lambda *a, **k: {
        "asistentes": 1, "reservas": 2, "asistencia_promedio": 50.0})
    monkeypatch.setattr(kpis_populate.metricas, "ocupacion_promedio",
                        lambda *a, **k: 10.0)

    datos = kpis_populate.calcular_actividad_mes(
        db, 7, date(2026, 12, 1), date(2026, 12, 31))

    assert datos["clases_ejecutadas"] == 3
    sql = " && ".join(str(c) for c in db.query_obj.filtros)
    assert "EXISTS (" in sql
    assert "r.estado = 'confirmada'" in sql
    assert "NOT u.es_prueba" in sql


def test_mensual_diario_y_desglose_usan_el_mismo_helper():
    assert 'sql_clase_ejecutada("clases")' in inspect.getsource(
        kpis_populate.calcular_actividad_mes)
    assert 'sql_clase_ejecutada("clases")' in inspect.getsource(
        kpis_populate.populate_daily_kpis)
    assert "sql_clase_ejecutada('c')" in inspect.getsource(kpis.desglose_clases)


def test_ocupacion_y_asistencia_usan_la_definicion_unica_sin_umbral():
    # La ocupación diaria sigue calculando el cupo de TODAS las clases realizadas.
    diario = inspect.getsource(kpis_populate.populate_daily_kpis)
    assert "clases_realizadas = db.query(Clase)" in diario
    assert 'text(sql_clase_realizada("clases"))' in diario
    assert "cupo_total = sum((c.cupo_maximo or 0) for c in clases_realizadas)" in diario
    # Asistencia mensual y ocupación promedio: UNA definición en metricas_service
    # (clases con asistencia marcada), sin umbral de cobertura.
    asistencia = inspect.getsource(kpis_populate.calcular_asistencia_mes)
    assert "metricas.asistencia_real_detalle(" in asistencia
    assert "ocupacion_cumple_umbral" not in asistencia
    assert not hasattr(metricas_service, "ocupacion_cumple_umbral")
    assert "ocupacion_detalle(" in inspect.getsource(
        metricas_service.ocupacion_promedio)
    assert "ocupacion_detalle(" in inspect.getsource(
        metricas_service.asistencia_real_detalle)
    detalle = inspect.getsource(metricas_service.ocupacion_detalle)
    assert "sql_clase_realizada(" in detalle
    assert "cupo_marcadas" in detalle and "reservas_marcadas" in detalle


def test_reportes_usa_el_mismo_helper_para_clases_impartidas_y_por_coach():
    fuente = inspect.getsource(reportes.obtener_reportes_analytics)
    assert fuente.count('sql_clase_ejecutada("clases")') >= 1
    assert fuente.count('sql_clase_ejecutada("c")') >= 1
