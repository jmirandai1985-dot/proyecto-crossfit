"""KPIs del MES EN CURSO: `GET /api/v1/kpis/mes-en-curso` (test AISLADO).

QUÉ FIJA Y POR QUÉ:

  * La ventana es el MES EN CURSO en America/Santiago: del día 1 al DÍA DE HOY.
    Las tarjetas "Conversión", "Asistencia real" y "Ocupación" del Dashboard ya no
    muestran el último mes cerrado (éste sigue en la pestaña KPIs).
  * Los tres cálculos salen de las MISMAS funciones del populate
    (`calcular_embudo_conversion`, `calcular_asistencia_mes`,
    `metricas_service.ocupacion_promedio`): el endpoint no reimplementa SQL.
  * El `tenant_id` es el del token; no hay parámetro para pedir otro box.
  * `ids_prueba_mes` es interno del populate y NO se publica.
  * El dashboard NO aplica mínimo de base para publicar la conversión (antes
    ocultaba el porcentaje hasta 5 alumnos de prueba y mostraba "n/d").

Correr (aislado):
    cd backend && py -3.12 -m pytest tests/test_kpis_mes_en_curso.py -q --noconftest
"""
import sys
from datetime import date
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import kpis                                  # noqa: E402
from app.core.dependencies import get_current_admin            # noqa: E402

RAIZ = BACKEND.parent


def test_usa_el_mes_en_curso_hasta_hoy_y_devuelve_los_conteos(monkeypatch):
    llamadas = {}

    def falso_embudo(db, tenant_id, inicio, fin):
        llamadas["embudo"] = (tenant_id, inicio, fin)
        return {"alumnos_prueba": 3, "alumnos_clase_prueba_ejecutada": 2,
                "alumnos_plan_comprado": 2, "conversion_rate": 66.67,
                "ids_prueba_mes": [1, 2, 3]}

    def falso_asistencia(db, tenant_id, inicio, fin):
        llamadas["asistencia"] = (tenant_id, inicio, fin)
        return {"asistentes": 80, "reservas": 100, "reservas_marcadas": 60,
                "asistencia_promedio": 80.0}

    def falso_ocupacion(db, tenant_id, inicio, fin):
        llamadas["ocupacion"] = (tenant_id, inicio, fin)
        return 62.5

    def falso_ocupacion_detalle(db, tenant_id, inicio, fin):
        return {"asistentes": 50, "cupo": 80, "reservas": 60,
                "clases": 9, "clases_con_asistencia": 4,
                "pct": 62.5, "pct_reservas": 75.0}

    def falso_actividad(db, tenant_id, inicio, fin):
        llamadas["actividad"] = (tenant_id, inicio, fin)
        return {"clases_ejecutadas": 5, "asistentes": 80,
                "reservas_confirmadas": 100, "cancelaciones": 1,
                "ocupacion_promedio": 62.5, "asistencia_promedio": 80.0}

    def falso_ingresos(db, tenant_id, inicio, fin, categoria):
        llamadas["ingresos"] = (tenant_id, inicio, fin, categoria)
        return 45000

    def falso_resumen(db, tenant_id, desde, hasta):
        llamadas["nuevos"] = (tenant_id, desde, hasta)
        return {"nuevos": 4, "migrados": 2, "total": 6}

    def falso_origen(db, tenant_id, desde, hasta):
        llamadas["origen"] = (tenant_id, desde, hasta)
        return {"referido": 1, "instagram": 1, "facebook": 1, "directo": 1}

    monkeypatch.setattr(kpis, "calcular_embudo_conversion", falso_embudo)
    monkeypatch.setattr(kpis, "calcular_asistencia_mes", falso_asistencia)
    monkeypatch.setattr(kpis, "ocupacion_promedio", falso_ocupacion)
    monkeypatch.setattr(kpis, "ocupacion_detalle", falso_ocupacion_detalle)
    monkeypatch.setattr(kpis, "calcular_actividad_mes", falso_actividad)
    monkeypatch.setattr(kpis, "ingresos_categoria", falso_ingresos)
    monkeypatch.setattr(kpis.alumnos_svc, "resumen_alumnos_nuevos", falso_resumen)
    monkeypatch.setattr(kpis.alumnos_svc, "contar_por_origen", falso_origen)
    monkeypatch.setattr(kpis, "hoy_santiago", lambda: date(2026, 11, 25))

    datos = kpis.get_kpis_mes_en_curso(db=object(), current_user={"tenant_id": 7})

    assert datos["year"] == 2026 and datos["month"] == 11
    assert datos["desde"] == "2026-11-01"
    assert datos["hasta"] == "2026-11-25"
    assert datos["alumnos_prueba"] == 3
    assert datos["alumnos_clase_prueba_ejecutada"] == 2
    assert datos["alumnos_plan_comprado"] == 2
    assert datos["conversion_rate"] == 66.67
    assert datos["asistentes"] == 80
    assert datos["reservas_confirmadas"] == 100
    # Base de la tasa: reservas confirmadas de las clases CON asistencia marcada.
    assert datos["reservas_marcadas"] == 60
    assert datos["asistencia_promedio"] == 80.0
    assert datos["ocupacion_promedio"] == 62.5
    assert datos["clases_ejecutadas"] == 5
    assert datos["cancelaciones"] == 1
    assert datos["ingresos_membresia"] == 45000
    # Decisión 4: nuevos vs migrados salen del resumen compartido.
    assert datos["alumnos_nuevos"] == 4
    assert datos["alumnos_migrados"] == 2
    assert datos["alumnos_nuevos_por_origen"]["referido"] == 1
    # Decisión 5: indicador independiente reservas/cupo (no asistencia real).
    assert datos["reservas_sobre_cupo"] == 75.0
    assert datos["ocupacion_promedio"] == 62.5
    # Todos los cálculos comparten ventana y tenant (no se puede colar otro box).
    assert llamadas["embudo"] == (7, date(2026, 11, 1), date(2026, 11, 25))
    assert llamadas["asistencia"] == llamadas["embudo"]
    assert llamadas["ocupacion"] == llamadas["embudo"]
    assert llamadas["actividad"] == llamadas["embudo"]
    assert llamadas["ingresos"] == (7, date(2026, 11, 1), date(2026, 11, 25), "membresia")
    assert llamadas["nuevos"] == (7, date(2026, 11, 1), date(2026, 11, 26))
    assert llamadas["origen"] == llamadas["nuevos"]
    # Detalle interno del populate: no se filtra al navegador.
    assert "ids_prueba_mes" not in datos


def test_la_ruta_exige_el_token_del_admin():
    """Contrato de auth de `/mes-en-curso`: SÓLO administradores (fix 2026-12-05)."""
    ruta = next(r for r in kpis.router.routes
                if getattr(r, "path", "").endswith("/mes-en-curso"))
    dependencias = [d.call for d in ruta.dependant.dependencies]
    assert get_current_admin in dependencias
    assert ruta.methods == {"GET"}, "es sólo lectura: no escribe monthly_kpis"


def test_el_dashboard_no_oculta_la_conversion_por_minimo_de_base():
    fuente = (RAIZ / "frontend" / "src" / "components" / "dashboard"
              / "useResumenAdmin.js").read_text(encoding="utf-8")

    assert "MIN_BASE_CONVERSION" not in fuente, (
        "sin mínimo de base: con 1 alumno en prueba ya se publica la conversión")
    assert "pagaron plan" in fuente, (
        "el texto debe mostrar el conteo (\"2 de 3 pagaron\") además del porcentaje")
    assert "/api/v1/kpis/mes-en-curso" in fuente
