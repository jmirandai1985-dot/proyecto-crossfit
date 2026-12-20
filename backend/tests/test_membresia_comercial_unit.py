"""Definición única de "membresía comercial" + guard de fuente de Reportes.

Sin BD ni red. Fija la decisión 4: "membresía" = plan con precio > 0, de un
alumno real (rol alumno, no `es_prueba`) y que no sea un plan de prueba por
nombre. Las suscripciones gratuitas (clase de prueba) NO cuentan.

    cd backend && py -3.12 -m pytest tests/test_membresia_comercial_unit.py -q --noconftest
"""
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services import dashboard_admin  # noqa: E402
from app.services import metricas_service as metricas  # noqa: E402

REPORTES = BACKEND / "app/api/v1/reportes.py"


def test_precio_cero_o_ausente_queda_fuera():
    for precio in (0, None, "0", -1, ""):
        assert metricas.es_membresia_comercial(
            precio, False, "alumno", "Plan Mensual") is False


def test_cuenta_de_prueba_queda_fuera():
    assert metricas.es_membresia_comercial(
        30000, True, "alumno", "Plan Mensual") is False


def test_rol_no_alumno_queda_fuera():
    for rol in ("coach", "administrador", None, "alumno "):
        assert metricas.es_membresia_comercial(
            30000, False, rol, "Plan Mensual") is False


def test_plan_de_prueba_por_nombre_queda_fuera():
    for nombre in ("Prueba", "Clase de Prueba", "TEST 1", "Trial mensual"):
        assert metricas.es_membresia_comercial(
            30000, False, "alumno", nombre) is False


def test_membresia_pagada_de_alumno_real_entra():
    assert metricas.es_membresia_comercial(
        30000, False, "alumno", "Plan Mensual") is True
    assert metricas.es_membresia_comercial(
        "30000", False, "alumno", "Plan Trimestral") is True


def test_predicado_sql_tiene_las_cuatro_condiciones():
    sql = metricas.sql_membresia_comercial("u", "p")
    assert "u.rol = 'alumno'" in sql
    assert "NOT u.es_prueba" in sql
    assert "p.precio_clp > 0" in sql
    for fragmento in metricas.FRAGMENTOS_PLAN_PRUEBA:
        assert f"LOWER(p.nombre) NOT LIKE '%{fragmento}%'" in sql


def test_el_dashboard_usa_la_misma_definicion():
    """El ranking de "Membresías del mes" no puede tener su propia copia."""
    assert dashboard_admin.FRAGMENTOS_PLAN_PRUEBA is \
        metricas.FRAGMENTOS_PLAN_PRUEBA
    assert dashboard_admin.es_plan_de_prueba is metricas.es_plan_de_prueba


# ── Guard de fuente: Reportes sin bordes UTC y con las funciones compartidas ──

def _fuente_reportes() -> str:
    return REPORTES.read_text(encoding="utf-8-sig")


def test_reportes_no_tiene_bordes_de_mes_en_utc():
    fuente = _fuente_reportes()
    assert "AT TIME ZONE 'UTC'" not in fuente
    assert "datetime.now(timezone.utc)" not in fuente
    assert "timezone" not in fuente, (
        "reportes.py ya no debe importar/ usar timezone: los bordes son de Chile")


def test_reportes_usa_las_definiciones_compartidas():
    fuente = _fuente_reportes()
    for pieza in (
        "listar_alumnos_activos(",
        "resumen_alumnos_nuevos(",
        "listar_cancelaciones(",
        # Parte 1 de la auditoría: membresía vendida = transacción real de
        # membresía (`membresias_vendidas` / `sql_membresia_vendida`), no una
        # suscripción por fecha_inicio.
        "membresias_vendidas(",
        "sql_membresia_vendida(",
        "cargas_sin_cobro(",
        'sql_clase_realizada("c")',
        'sql_clase_ejecutada("clases")',
    ):
        assert pieza in fuente, f"reportes.py no usa {pieza}"


def test_clases_por_coach_solo_cuenta_clases_ejecutadas():
    """Clases por coach = misma definición que Clases ejecutadas (realizada + reserva)."""
    fuente = _fuente_reportes()
    bloque = fuente[fuente.index("# --- 12. CLASES POR COACH"):
                    fuente.index("# --- 13. COBERTURAS")]
    assert 'sql_clase_ejecutada("c")' in bloque


def test_ya_no_hay_planes_vencidos_y_el_detalle_son_cancelaciones():
    fuente = _fuente_reportes()
    assert "s.estado = 'vencido'" not in fuente
    assert '"cancelacionesDetalle": cancelaciones_detalle' in fuente
    assert '"planesVencidosMes": []' in fuente
