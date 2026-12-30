"""Regla de SALA LIBRE en el listado de clases del alumno (unitario, sin BD).

`GET /api/v1/clases/` marca `sala_libre` con los flags de `disciplinas`
(`requiere_coach=False` O `es_open_box=True`) y NO aplica el respaldo de coach
por disciplina en salas libres (Open Box / Musculacion). El respaldo se
conserva para las disciplinas que SI requieren coach, y el nombre real de una
clase con `coach_id` nunca se toca.

    py -3.12 -m pytest tests/test_clases_sala_libre_unit.py --noconftest -q
"""
import inspect
import sys
from pathlib import Path
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1.clases import (  # noqa: E402
    es_sala_libre,
    resolver_coach_nombre,
)


# ── 1. La bandera `sala_libre` sale de los flags, no del nombre ─────────────

def test_es_sala_libre_por_flags():
    assert es_sala_libre(False, False) is True      # sin coach (Musculacion)
    assert es_sala_libre(False, True) is True       # sin coach + Open Box
    assert es_sala_libre(True, True) is True        # Open Box
    assert es_sala_libre(True, False) is False      # con coach (CrossFit, GAP, LO)
    assert es_sala_libre(None, None) is False       # sin disciplina / flags ausentes
    assert es_sala_libre(None, False) is False
    assert es_sala_libre(True, None) is False


def _fila(coach_id=None, coach_nombre=None, disciplina_id=10,
          requiere=True, open_box=False):
    return SimpleNamespace(
        coach_id=coach_id, coach_nombre=coach_nombre,
        disciplina_id=disciplina_id,
        disciplina_requiere_coach=requiere,
        disciplina_es_open_box=open_box,
    )


# ── 2. Seleccion del texto: sala libre ignora el respaldo ───────────────────

def test_sala_libre_ignora_el_respaldo_de_coach():
    fila = _fila(disciplina_id=3, requiere=False, open_box=False)
    nombre, sala_libre = resolver_coach_nombre(fila, {3: "Pepe Coach"})
    assert sala_libre is True
    assert nombre is None, "la sala libre no muestra el coach de respaldo"


def test_open_box_ignora_el_respaldo():
    fila = _fila(disciplina_id=4, requiere=True, open_box=True)
    nombre, sala_libre = resolver_coach_nombre(fila, {4: "Pepe Coach"})
    assert sala_libre is True
    assert nombre is None


def test_disciplina_con_coach_conserva_el_respaldo():
    fila = _fila(disciplina_id=5, requiere=True, open_box=False)
    nombre, sala_libre = resolver_coach_nombre(fila, {5: "Pepe Coach"})
    assert sala_libre is False
    assert nombre == "Pepe Coach"


def test_disciplina_con_coach_sin_respaldo_queda_en_none():
    fila = _fila(disciplina_id=5, requiere=True, open_box=False)
    assert resolver_coach_nombre(fila, {}) == (None, False)


def test_clase_con_coach_real_no_cambia_su_nombre():
    fila = _fila(coach_id=7, coach_nombre="Ana Coach", disciplina_id=3,
                 requiere=False, open_box=False)
    nombre, sala_libre = resolver_coach_nombre(fila, {3: "Pepe Coach"})
    assert nombre == "Ana Coach", "el coach real asignado no se reemplaza"
    assert sala_libre is True


def test_clase_sin_disciplina_no_es_sala_libre_ni_usa_respaldo():
    fila = _fila(disciplina_id=None, requiere=None, open_box=None)
    assert resolver_coach_nombre(fila, {None: "Pepe Coach"}) == (None, False)


# ── 3. Contrato del endpoint: trae los flags y expone `sala_libre` ──────────

def test_listado_expone_sala_libre_y_usa_el_resolver():
    from app.api.v1 import clases as modulo
    fuente = inspect.getsource(modulo.listar_clases)
    assert "d.requiere_coach AS disciplina_requiere_coach" in fuente
    assert "d.es_open_box AS disciplina_es_open_box" in fuente
    assert "resolver_coach_nombre(" in fuente
    assert '"sala_libre": sala_libre' in fuente
