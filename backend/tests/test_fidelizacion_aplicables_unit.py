"""Plantillas aplicables a un alumno y una sola definición de "plan vigente" (sin BD).

Qué fija (unitarios aislados, con alumnos/suscripciones simulados como los tests de plantillas):
  * `aplicables()` devuelve SÓLO las plantillas cuyo `_contexto` no lanza PlantillaSinDatos, y la
    sugerida SIEMPRE está entre ellas (invariante).
  * Caso real Daniel: plan especial (`es_comercial=false`) vigente, nunca asistió, 68 días desde
    el inicio -> `plan_sin_usar`, y el correo no muestra "68" ni "dias".
  * Sin plan: 8 días -> `sin_plan_reciente` (7_14/15_30 no aplican) y el error de 7_14 nombra el
    LABEL, nunca el id; 45 días -> `inactividad_mas_30`; sin historial -> `sin_plan_reciente`.
  * Con plan: 10 días -> `7_14`; vence en 3 días -> `vencimiento`.
  * `motivo_situacion(..., tiene_historial=False)` dice "Sin asistencias registradas".
  * `plan_no_es_pase`: excluye sólo el nombre exacto del pase y permite NULL.

Correr (aislado):
    cd backend
    $env:ENVIRONMENT='test'; $env:EMAIL_MODO='noop'
    py -3.12 -m pytest tests/test_fidelizacion_aplicables_unit.py -q --noconftest
"""
import sys
from datetime import datetime, time as _time, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine, select
from sqlalchemy.pool import StaticPool

_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.core.estados import NOMBRE_PLAN_PASE, plan_no_es_pase          # noqa: E402
from app.services import churn_service                                  # noqa: E402
from app.services import email_service                                  # noqa: E402
from app.services import fidelizacion_plantillas as svc                 # noqa: E402
from app.services import plan_vencimiento as pv                         # noqa: E402
from app.utils.santiago import SANTIAGO, hoy_santiago                    # noqa: E402

HOY = hoy_santiago()


def _suscripcion(inicio_hace, vence_en, nombre="Especial full trimestral"):
    """(Suscripcion, Plan) simulados: vigente desde hace `inicio_hace` y vence en `vence_en`."""
    return (
        SimpleNamespace(
            id=1,
            tenant_id=1,
            usuario_id=7,
            estado="activo",
            fecha_inicio=datetime.combine(
                HOY - timedelta(days=inicio_hace), _time(12, 0), tzinfo=SANTIAGO),
            fecha_expiracion=datetime.combine(
                HOY + timedelta(days=vence_en), _time(23, 59), tzinfo=SANTIAGO),
        ),
        SimpleNamespace(id=10, nombre=nombre),
    )


def _alumno(created_hace=120):
    return SimpleNamespace(
        id=7,
        tenant_id=1,
        nombre="Daniel Pérez",
        correo="daniel@test.local",
        created_at=datetime.combine(
            HOY - timedelta(days=created_hace), _time(12, 0), tzinfo=SANTIAGO),
    )


def _preparar(monkeypatch, *, suscripcion=None, ultima_hace=None, prediccion=None,
              created_hace=120):
    """Alumno simulado + dobles de TODAS las consultas que usan los contextos y `sugerir`."""
    alumno = _alumno(created_hace)
    ultima = (HOY - timedelta(days=ultima_hace)) if ultima_hace is not None else None

    def _vigente(db, al, hoy=None, sin_pase=False):
        assert al is alumno
        return suscripcion

    def _ultimas(db, tenant_id, ids, hasta=None):
        return {alumno.id: ultima} if ultima is not None else {}

    monkeypatch.setattr(pv, "suscripcion_vigente", _vigente)
    monkeypatch.setattr(svc, "suscripcion_vigente", _vigente)
    monkeypatch.setattr(svc, "ultima_asistencia_por_alumno", _ultimas)
    monkeypatch.setattr(churn_service, "ultima_asistencia_por_alumno", _ultimas)
    monkeypatch.setattr(svc, "prediccion_riesgo", lambda db, al: prediccion)
    monkeypatch.setattr(svc, "_datos_sugerencia", lambda db, alumnos: {
        a.id: {"alumno": a, "ultima_asistencia": ultima,
               "suscripcion": suscripcion, "prediccion": prediccion}
        for a in alumnos})
    monkeypatch.setattr(email_service, "render_con_contacto",
                        lambda html, tenant_id=None, db=None: html)
    return alumno


def _ids(res) -> list:
    return [p["id"] for p in res["aplicables"]]


# ── a) Plan especial (es_comercial=false) vigente, nunca asistió, 68 días ──────
def test_a_plan_especial_sin_asistir_es_plan_sin_usar(monkeypatch):
    alumno = _preparar(monkeypatch, suscripcion=_suscripcion(inicio_hace=68, vence_en=22),
                       ultima_hace=None, created_hace=90)

    res = svc.aplicables(None, alumno)

    assert res["sugerida"] == svc.P_PLAN_SIN_USAR
    assert _ids(res) == [svc.P_PLAN_SIN_USAR]
    correo = svc.render(None, alumno, svc.P_PLAN_SIN_USAR)
    assert "68 días" not in correo["html"]
    assert "<strong>68" not in correo["html"]
    assert "dias" not in correo["html"].lower()
    assert "hace" not in correo["html"].lower()
    # Copy neutro: no afirma que sea su primera clase ni que no haya reservado.
    assert "activo y listo para usar" in correo["html"]
    assert "Reservar una clase" in correo["html"]
    assert "primera" not in correo["html"].lower()
    assert "todavía no reservaste" not in correo["html"].lower()


# ── b) Sin plan, 8 días desde la última asistencia ────────────────────────────
def test_b_sin_plan_8_dias_es_sin_plan_reciente(monkeypatch):
    alumno = _preparar(monkeypatch, suscripcion=None, ultima_hace=8, created_hace=90)

    res = svc.aplicables(None, alumno)

    assert res["sugerida"] == svc.P_SIN_PLAN_RECIENTE
    ids = _ids(res)
    assert svc.P_INACTIVIDAD_7_14 not in ids
    assert svc.P_INACTIVIDAD_15_30 not in ids
    assert ids == [svc.P_SIN_PLAN_RECIENTE]

    with pytest.raises(svc.PlantillaSinDatos) as error:
        svc.contexto(None, alumno, svc.P_INACTIVIDAD_7_14)
    etiqueta = svc.plantilla(svc.P_SIN_PLAN_RECIENTE)["label"]
    assert etiqueta == "Recuperación (sin plan, menos de 30 días)"
    assert etiqueta in str(error.value)
    assert svc.P_SIN_PLAN_RECIENTE not in str(error.value), "el error no muestra el id interno"


# ── c) Sin plan, 45 días desde la última asistencia ───────────────────────────
def test_c_sin_plan_45_dias_es_inactividad_mas_30(monkeypatch):
    alumno = _preparar(monkeypatch, suscripcion=None, ultima_hace=45, created_hace=120)

    res = svc.aplicables(None, alumno)

    assert res["sugerida"] == svc.P_INACTIVIDAD_MAS_30
    assert _ids(res) == [svc.P_INACTIVIDAD_MAS_30]


# ── d) Sin plan y sin asistencias nunca ───────────────────────────────────────
def test_d_sin_plan_y_sin_historial_es_sin_plan_reciente(monkeypatch):
    alumno = _preparar(monkeypatch, suscripcion=None, ultima_hace=None, created_hace=80)

    res = svc.aplicables(None, alumno)

    assert res["sugerida"] == svc.P_SIN_PLAN_RECIENTE
    assert _ids(res) == [svc.P_SIN_PLAN_RECIENTE]
    correo = svc.render(None, alumno, svc.P_SIN_PLAN_RECIENTE)
    assert "80" not in correo["html"]
    assert "días" not in correo["html"].lower(), "el correo nuevo no menciona días"
    assert "Tu plan terminó, tu lugar sigue acá" in correo["html"]
    assert "Activar mi plan" in correo["html"]
    assert correo["asunto"].startswith("Tu plan terminó, Daniel")


# ── e) Con plan y 10 días sin asistir ─────────────────────────────────────────
def test_e_con_plan_y_10_dias_es_inactividad_7_14(monkeypatch):
    alumno = _preparar(monkeypatch, suscripcion=_suscripcion(inicio_hace=100, vence_en=60),
                       ultima_hace=10, created_hace=150)

    res = svc.aplicables(None, alumno)
    ids = _ids(res)

    assert res["sugerida"] == svc.P_INACTIVIDAD_7_14
    assert svc.P_INACTIVIDAD_7_14 in ids
    assert svc.P_SIN_PLAN_RECIENTE not in ids
    assert svc.P_INACTIVIDAD_MAS_30 not in ids
    assert svc.P_PLAN_SIN_USAR not in ids


# ── f) Con plan que vence en 3 días ───────────────────────────────────────────
def test_f_con_plan_que_vence_en_3_dias_es_vencimiento(monkeypatch):
    alumno = _preparar(monkeypatch, suscripcion=_suscripcion(inicio_hace=30, vence_en=3),
                       ultima_hace=10, created_hace=90)

    res = svc.aplicables(None, alumno)

    assert res["sugerida"] == svc.P_VENCIMIENTO
    assert svc.P_VENCIMIENTO in _ids(res)


# ── g) motivo_situacion con/sin historial ─────────────────────────────────────
def test_g_motivo_sin_historial_no_inventa_dias():
    assert pv.motivo_situacion(68, None, tiene_historial=False) == (
        "Sin asistencias registradas · sin plan vigente")

    vence = hoy_santiago() + timedelta(days=7)
    assert pv.motivo_situacion(68, 7, tiene_historial=False) == (
        f"Sin asistencias registradas · plan vigente hasta {vence.day:02d}/{vence.month:02d}")

    # Con historial (default) se mantiene el texto de días reales.
    assert pv.motivo_situacion(8, None) == "8 días sin asistir · sin plan vigente"


# ── h) plan_no_es_pase: sólo el nombre exacto; permite NULL ───────────────────
def test_h_plan_no_es_pase_excluye_solo_el_nombre_exacto_pase():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    meta = MetaData()
    planes = Table("planes", meta, Column("id", Integer, primary_key=True),
                   Column("nombre", String))
    meta.create_all(engine)
    with engine.begin() as conn:
        conn.execute(planes.insert(), [
            {"id": 1, "nombre": NOMBRE_PLAN_PASE},
            {"id": 2, "nombre": None},
            {"id": 3, "nombre": "Especial full trimestral"},
            {"id": 4, "nombre": "Pase de regreso TEST"},
            {"id": 5, "nombre": "Plan Full"},
        ])
        ids = conn.execute(
            select(planes.c.id).where(plan_no_es_pase(planes.c.nombre))).scalars().all()
    assert sorted(ids) == [2, 3, 4, 5], "sólo se excluye el nombre exacto del pase (y NULL pasa)"


# ── i) INVARIANTE: la sugerida siempre está entre las aplicables ──────────────
ESCENARIOS = (
    ("a_plan_especial_sin_usar",
     {"suscripcion": _suscripcion(inicio_hace=68, vence_en=22), "ultima_hace": None,
      "created_hace": 90}),
    ("b_sin_plan_8_dias", {"suscripcion": None, "ultima_hace": 8, "created_hace": 90}),
    ("c_sin_plan_45_dias", {"suscripcion": None, "ultima_hace": 45, "created_hace": 120}),
    ("d_sin_plan_sin_historial",
     {"suscripcion": None, "ultima_hace": None, "created_hace": 80}),
    ("e_con_plan_10_dias",
     {"suscripcion": _suscripcion(inicio_hace=100, vence_en=60), "ultima_hace": 10,
      "created_hace": 150}),
    ("f_plan_vence_en_3_dias",
     {"suscripcion": _suscripcion(inicio_hace=30, vence_en=3), "ultima_hace": 10,
      "created_hace": 90}),
)


@pytest.mark.parametrize("nombre,kwargs", ESCENARIOS,
                         ids=[nombre for nombre, _ in ESCENARIOS])
def test_i_la_sugerida_siempre_esta_entre_las_aplicables(monkeypatch, nombre, kwargs):
    alumno = _preparar(monkeypatch, **kwargs)

    res = svc.aplicables(None, alumno)
    ids = _ids(res)

    if res["sugerida"] is not None:
        assert res["sugerida"] in ids, f"{nombre}: la sugerida no está entre las aplicables"
