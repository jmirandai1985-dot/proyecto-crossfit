"""Asignar coach a una clase desde Asistencia: contrato del PUT parcial (sin BD).

La pantalla Asistencia del admin manda `PUT /api/v1/clases/{id}` con SOLO `{ "coach_id": N }`
(y `?modo_emergencia=true` si el coach es de otra disciplina). Estos unitarios fijan que:

  1. `ClaseUpdate` acepta ese cuerpo parcial: los demás campos quedan en `None` y el endpoint
     solo toca `coach_id` (no pisa horas/cupo/estado).
  2. El endpoint sigue siendo el que valida: solo admin asigna a un tercero, pasa por
     `verificar_coach_disciplina` (con `modo_emergencia`) y por `_validar_cruce_coach` (409).

La prueba de integración real (con base) se corre cuando Jebbus levante el stack: los flujos
de coach ya están en `tests/test_supervision_asignacion_coach.py`.

Correr (aislado, sin base):
    cd backend
    $env:ENVIRONMENT='test'; $env:EMAIL_MODO='noop'
    py -3.12 -m pytest tests/test_asignar_coach_clase_unit.py -q --noconftest
"""
import ast
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
CLASES = BACKEND / "app" / "api" / "v1" / "clases.py"


def _fuente(relativa: str) -> str:
    return (BACKEND / relativa).read_text(encoding="utf-8")


def _cuerpos(fuente: str) -> dict:
    return {n.name: ast.get_source_segment(fuente, n)
            for n in ast.parse(fuente).body if isinstance(n, ast.FunctionDef)}


# ── 1. El esquema acepta SOLO { coach_id } ────────────────────────────────────
def test_clase_update_acepta_solo_coach_id():
    from app.schemas.clase import ClaseUpdate

    parcial = ClaseUpdate(coach_id=15)
    assert parcial.coach_id == 15
    assert parcial.hora_inicio is None and parcial.hora_fin is None
    assert parcial.cupo_maximo is None and parcial.asistentes_confirmados is None
    assert parcial.cancelada is None
    assert parcial.model_dump(exclude_unset=True) == {"coach_id": 15}

    # Un cuerpo vacío o con coach_id inválido lo frena Pydantic antes del endpoint.
    assert ClaseUpdate().model_dump(exclude_unset=True) == {}
    try:
        ClaseUpdate(coach_id=0)
    except Exception as error:  # ValidationError de Pydantic (prefijo estable: gt=0)
        assert "coach_id" in str(error)
    else:
        raise AssertionError("coach_id=0 debe ser rechazado por el esquema")


# ── 2. El PUT es parcial, valida disciplina y cruce, y respeta el rol ─────────
def test_el_put_de_clase_es_el_contrato_que_usa_asistencia():
    fuente = _fuente("app/api/v1/clases.py")
    cuerpo = _cuerpos(fuente)["actualizar_clase"]

    assert "@router.put(\"/{clase_id}\"" in fuente
    assert "clase_update: schemas.ClaseUpdate" in cuerpo
    assert "modo_emergencia: bool = Query(" in cuerpo
    assert "clase.coach_id = clase_update.coach_id" in cuerpo
    # Cada campo se aplica SOLO si vino en el cuerpo: con `{coach_id}` no se pisa nada más.
    for campo in ("hora_inicio", "hora_fin", "cupo_maximo"):
        assert f"if clase_update.{campo} is not None:" in cuerpo, campo
    # Sólo admin puede asignar a otro coach (un coach sólo se auto-asigna).
    assert "if not es_admin and clase_update.coach_id != current_user[\"usuario_id\"]:" in cuerpo
    assert "status_code=403" in cuerpo
    # Validación de coach-disciplina con modo emergencia y cruce de horario.
    assert "verificar_coach_disciplina(" in cuerpo
    assert "modo_emergencia=modo_emergencia" in cuerpo
    assert "_validar_cruce_coach(" in cuerpo
    # El cruce se valida antes del commit (si choca, 409 con el motivo en español).
    assert cuerpo.index("_validar_cruce_coach(") < cuerpo.index("commit_o_4xx(")
