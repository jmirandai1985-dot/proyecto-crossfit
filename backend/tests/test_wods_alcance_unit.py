"""Alcance del vínculo WOD → clases de `POST /wods/batch-create` — unitario PURO.

Qué fija este archivo (sin base de datos, sin red y sin navegador):

  A. `_clase_en_alcance` es el ÚNICO criterio del vínculo: fecha + disciplina.
     - fecha distinta  → la clase queda FUERA;
     - disciplina distinta → la clase queda FUERA;
     - `coach_id` NULL (o de OTRO coach) → la clase queda DENTRO: el WOD es del
       horario, no de una persona. `horario_coach_id` ni se mira (es un campo de
       la RESPUESTA de GET /clases, no una columna de `clases`).
     - `disciplina_id` None → NADA entra. Antes eso se traducía en
       `disciplina_id IS NULL` (la columna es NOT NULL), así que el lote terminaba
       en 200 con `clases_vinculadas: 0` y el admin creía haber publicado.
  B. `_exigir_disciplina_para_alcance` corta ese caso ANTES de escribir nada:
     400 para cualquier rol con alcance "día completo"; el mensaje histórico del
     coach se conserva y el alcance "seleccion" no se toca (ahí ya viene la clase).
  C. El endpoint rechaza el lote si un día quedó en 0 clases (409) y ese rechazo
     ocurre ANTES del `commit`, dentro del `try` que hace rollback total.

Correr (aislado):
    py -3.12 -m pytest backend/tests/test_wods_alcance_unit.py -q --noconftest
"""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

# El router importa toda la cadena de la API (`app.api.v1.__init__`), que exige la
# clave del JWT al cargar `app.core.security`. Acá NO se firma ni se valida ningún
# token y no se abre ninguna conexión: la clave es un relleno sólo para poder
# IMPORTAR el módulo (el valor real vive en `backend/.env`).
os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("JWT_SECRET_KEY", "test-only-import-placeholder")

import pytest

_BACKEND = Path(__file__).resolve().parents[1]      # .../proyecto-crossfit/backend
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from fastapi import HTTPException  # noqa: E402

from app.api.v1.wods import (  # noqa: E402
    _clase_en_alcance,
    _exigir_disciplina_para_alcance,
)

RAIZ = Path(__file__).resolve().parents[2]
WODS = "backend/app/api/v1/wods.py"
FECHA = "2026-11-29"
DISCIPLINA = 3


def _clase(**extra):
    """Clase mínima: sólo los campos que mira el alcance (el resto da igual)."""
    base = {
        "id": 10, "fecha": FECHA, "disciplina_id": DISCIPLINA,
        "coach_id": 55, "horario_base_id": 7,
    }
    base.update(extra)
    return SimpleNamespace(**base)


def _fuente(relativa: str) -> str:
    return (RAIZ / relativa).read_text(encoding="utf-8")


def _endpoint_batch_create() -> str:
    """Fuente de `crear_wods_batch` (desde su `def` hasta el endpoint siguiente)."""
    fuente = _fuente(WODS)
    inicio = fuente.index("def crear_wods_batch(")
    fin = fuente.index('@router.post("/semana-archivo"', inicio)
    return fuente[inicio:fin]


# ── A. El predicado de alcance ──────────────────────────────────────────────
def test_a_la_clase_de_la_fecha_y_la_disciplina_entra():
    assert _clase_en_alcance(_clase(), FECHA, DISCIPLINA) is True


def test_a_otra_fecha_queda_fuera():
    assert _clase_en_alcance(_clase(fecha="2026-11-30"), FECHA, DISCIPLINA) is False


def test_a_otra_disciplina_queda_fuera():
    assert _clase_en_alcance(_clase(disciplina_id=9), FECHA, DISCIPLINA) is False


def test_a_clase_sin_coach_entra():
    """Las clases nacen sin coach (`coach_id` NULL) y el WOD les corresponde igual:
    se lo asigna el horario, no la persona."""
    assert _clase_en_alcance(_clase(coach_id=None), FECHA, DISCIPLINA) is True


def test_a_clase_de_otro_coach_entra():
    assert _clase_en_alcance(_clase(coach_id=99), FECHA, DISCIPLINA) is True


def test_a_el_coach_del_horario_no_cambia_nada():
    """`horario_coach_id` es un campo de la respuesta, no del modelo: el alcance
    no lo lee, así que una clase con horario asignado entra igual."""
    con_horario = _clase(coach_id=None, horario_coach_id=77)
    sin_horario = _clase(coach_id=None, horario_coach_id=None)
    assert _clase_en_alcance(con_horario, FECHA, DISCIPLINA) is True
    assert _clase_en_alcance(sin_horario, FECHA, DISCIPLINA) is True


def test_a_sin_disciplina_no_entra_ninguna_clase():
    """El bug: `disciplina_id` None no puede significar "todas las clases"."""
    assert _clase_en_alcance(_clase(), FECHA, None) is False
    assert _clase_en_alcance(_clase(disciplina_id=None), FECHA, None) is False


# ── B. Publicar el día completo sin disciplina es 400 ───────────────────────
@pytest.mark.parametrize("rol", ["admin", "administrador", "coach", ""])
def test_b_dia_completo_sin_disciplina_es_400_para_cualquier_rol(rol):
    with pytest.raises(HTTPException) as error:
        _exigir_disciplina_para_alcance("dia_completo", None, rol)
    assert error.value.status_code == 400
    assert "disciplina_id" in error.value.detail


def test_b_el_mensaje_del_coach_no_cambia():
    with pytest.raises(HTTPException) as error:
        _exigir_disciplina_para_alcance("dia_completo", None, "coach")
    assert error.value.detail == "disciplina_id es obligatorio para coaches"


def test_b_con_disciplina_no_corta():
    assert _exigir_disciplina_para_alcance("dia_completo", DISCIPLINA, "admin") is None
    assert _exigir_disciplina_para_alcance("dia_completo", DISCIPLINA, "coach") is None


def test_b_el_alcance_seleccion_no_se_toca():
    """Con `clase_ids` la clase ya viene: no se exige disciplina para ese alcance."""
    assert _exigir_disciplina_para_alcance("seleccion", None, "admin") is None


# ── C. Un día sin clases vinculadas es 409 (y hace rollback) ────────────────
def test_c_el_endpoint_valida_la_disciplina_antes_de_crear_nada():
    endpoint = _endpoint_batch_create()
    assert "_exigir_disciplina_para_alcance(alcance, disciplina_id, rol)" in endpoint
    # Antes de crear el primer WOD (`creados = []` abre la tanda): no se escribe nada.
    assert (endpoint.index("_exigir_disciplina_para_alcance(alcance, disciplina_id, rol)")
            < endpoint.index("creados = []"))


def test_c_un_wod_sin_clases_responde_409_antes_del_commit():
    endpoint = _endpoint_batch_create()
    assert "status_code=status.HTTP_409_CONFLICT" in endpoint
    assert "no quedó en ninguna clase" in endpoint
    assert "if not clase_ids:" in endpoint
    # El rechazo va DENTRO del try, antes del commit: el except hace el rollback.
    assert (endpoint.index("if not clase_ids:")
            < endpoint.index("db.commit()")
            < endpoint.index("db.rollback()"))


def test_c_el_vinculo_usa_el_predicado_puro_en_las_dos_ramas():
    endpoint = _endpoint_batch_create()
    assert endpoint.count("_clase_en_alcance(c, wd.fecha, disciplina_id)") == 2, \
        "día completo y clases elegidas comparten el MISMO criterio"
