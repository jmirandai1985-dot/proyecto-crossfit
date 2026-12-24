"""Plan "Prueba" (el gratuito): UNA sola definición, por NOMBRE.

Qué fija este archivo (sin BD ni red):

  A. La regla pura `es_plan_prueba(nombre)` es de IGUALDAD normalizada: "Prueba",
     "prueba" y " PRUEBA " son el plan de prueba gratuito; "Prueba concurrencia"
     (un plan de test) y "Plan Pago" NO (no es una comparación por fragmento).
  B. Los predicados ORM (`plan_es_prueba` / `plan_no_es_prueba`) y los de SQL crudo
     (`sql_es_plan_prueba` / `sql_no_es_plan_prueba`) dicen lo MISMO.
  C. Los módulos que preguntaban por el nombre a mano (`Plan.nombre == "Prueba"`,
     `!= "Prueba"`, `LOWER(TRIM(pl.nombre)) = 'prueba'` suelto) usan el helper:
     si alguien vuelve a compararlo por su cuenta, este guard falla.
  D. `es_suscripcion_prueba_vigente` (regla pura del chip "En prueba") usa el helper:
     acepta "prueba" en minúscula y sigue rechazando cualquier otro plan.

Correr (aislado, desde backend):
    py -3.12 -m pytest tests/test_plan_prueba_helper_unit.py -q --noconftest
"""
import re
import sys
from datetime import date
from pathlib import Path

from sqlalchemy.dialects import postgresql

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.estados import (  # noqa: E402
    NOMBRE_PLAN_PRUEBA, PLAN_PRUEBA_NORMALIZADO, es_plan_prueba,
    es_suscripcion_prueba_vigente, plan_es_prueba, plan_no_es_prueba,
    sql_es_plan_prueba, sql_no_es_plan_prueba,
)
from app.models.plan import Plan  # noqa: E402


def _sql(expr) -> str:
    return str(expr.compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


# ── A. Regla pura ────────────────────────────────────────────────────────────
def test_a_es_plan_prueba_es_igualdad_normalizada():
    assert NOMBRE_PLAN_PRUEBA == "Prueba"
    assert PLAN_PRUEBA_NORMALIZADO == "prueba"

    for nombre in ("Prueba", "prueba", " PRUEBA ", "Prueba  "):
        assert es_plan_prueba(nombre) is True, f"{nombre!r} es el plan de prueba"

    for nombre in ("Prueba concurrencia", "Prueba Premium", "Plan Pago",
                   "pruebas", "", None):
        assert es_plan_prueba(nombre) is False, (
            f"{nombre!r} NO es el plan de prueba gratuito (igualdad, no LIKE)")


# ── B. Predicados SQL (ORM y crudo) ──────────────────────────────────────────
def test_b_los_predicados_orm_y_crudos_dicen_lo_mismo():
    assert _sql(plan_es_prueba(Plan.nombre)) == "lower(trim(planes.nombre)) = 'prueba'"
    assert _sql(plan_no_es_prueba(Plan.nombre)) == "lower(trim(planes.nombre)) != 'prueba'"
    assert sql_es_plan_prueba("pl") == "LOWER(TRIM(pl.nombre)) = 'prueba'"
    assert sql_no_es_plan_prueba("pl") == "LOWER(TRIM(pl.nombre)) <> 'prueba'"
    assert sql_es_plan_prueba("p") == "LOWER(TRIM(p.nombre)) = 'prueba'"


def test_b_la_definicion_unica_del_nuevo_alumno_la_usa():
    from app.services.alumnos_nuevos import _sql_es_nuevo

    sql = _sql_es_nuevo("u")
    assert "LOWER(TRIM(pl.nombre)) = 'prueba'" in sql, (
        "la definición de NUEVO (decisión 4) no se tocó, pero ahora sale del helper")


# ── C. Nadie compara el nombre a mano ────────────────────────────────────────
SUELTO = re.compile(r"nombre\s*[=!]=\s*[\"'][^\"']*Prueba[^\"']*[\"']", re.IGNORECASE)
CRUDO_SUELTO = re.compile(r"(?i)lower\(trim\([a-z_]+\.nombre\)\)\s*=\s*'prueba'")


def test_c_ningun_modulo_compara_el_nombre_del_plan_a_mano():
    importados = [
        "app/api/v1/admin.py", "app/api/v1/alumnos.py",
        "app/api/v1/suscripciones.py", "app/api/v1/usuarios.py",
        "app/api/v1/kpis_populate.py", "app/core/dependencies.py",
        "app/core/estados.py", "app/services/aprobacion_planes.py",
        "app/services/carga_con_cobro.py",
    ]
    for relativo in importados:
        fuente = (BACKEND / relativo).read_text(encoding="utf-8")
        assert not SUELTO.search(fuente), (
            f"{relativo} volvió a comparar el nombre del plan a mano: usa "
            "plan_es_prueba()/plan_no_es_prueba()/es_plan_prueba()")
        assert not CRUDO_SUELTO.search(fuente), (
            f"{relativo} escribió el SQL del plan Prueba a mano: usa "
            "sql_es_plan_prueba()")


def test_c_los_sitios_clave_usan_el_helper():
    admin = (BACKEND / "app/api/v1/admin.py").read_text(encoding="utf-8")
    assert admin.count("plan_es_prueba(Plan.nombre)") == 3, (
        "alumnos-prueba-hoy, suscripciones de prueba vigentes y la invitación manual")
    assert "plan_no_es_prueba(Plan.nombre)" in admin, "el plan comercial vigente"

    kpis = (BACKEND / "app/api/v1/kpis_populate.py").read_text(encoding="utf-8")
    assert "plan_es_prueba(Plan.nombre)" in kpis, "la cohorte de Prueba del embudo"

    usuarios = (BACKEND / "app/api/v1/usuarios.py").read_text(encoding="utf-8")
    assert "plan_es_prueba(Plan.nombre)" in usuarios, "chip y filtro 'En prueba'"

    suscripciones = (BACKEND / "app/api/v1/suscripciones.py").read_text(encoding="utf-8")
    assert "es_plan_prueba(plan_nuevo.nombre)" in suscripciones
    assert "plan_es_prueba(Plan.nombre)" in suscripciones

    carga = (BACKEND / "app/services/carga_con_cobro.py").read_text(encoding="utf-8")
    assert "es_plan_prueba(plan.nombre)" in carga
    assert "plan_es_prueba(Plan.nombre)" in carga

    alumnos = (BACKEND / "app/api/v1/alumnos.py").read_text(encoding="utf-8")
    assert alumnos.count("plan_es_prueba(Plan.nombre)") == 2
    assert "plan_no_es_prueba(Plan.nombre)" in alumnos, "la detección de renovación"


# ── D. Regla pura del chip "En prueba" ───────────────────────────────────────
HOY = date(2026, 12, 18)


def test_d_la_regla_pura_acepta_prueba_en_minuscula_y_rechaza_otros_planes():
    assert es_suscripcion_prueba_vigente("activo", "Prueba", HOY, hoy=HOY) is True
    assert es_suscripcion_prueba_vigente("activo", "prueba", HOY, hoy=HOY) is True, (
        "'prueba' en minúscula es el mismo plan de prueba")
    assert es_suscripcion_prueba_vigente(
        "activo", "Prueba concurrencia", HOY, hoy=HOY) is False, (
        "un plan de test con ese nombre NO es el plan de prueba gratuito")
    assert es_suscripcion_prueba_vigente("activo", "Plan Pago", HOY, hoy=HOY) is False
    assert es_suscripcion_prueba_vigente("vencido", "prueba", HOY, hoy=HOY) is False
