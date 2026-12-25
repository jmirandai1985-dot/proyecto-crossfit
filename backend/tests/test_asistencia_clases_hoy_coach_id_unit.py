"""`GET /asistencia/clases-hoy` -> cada fila trae `coach_id` (id del coach asignado o None).

POR QUÉ EXISTE: el panel "Clases de hoy sin coach" del Dashboard necesita saber QUÉ coach
tiene cada clase para calcular quién está libre a esa hora (`coachesLibresParaClase`). Antes
la respuesta sólo traía `coach` (el nombre), así que el front emparejaba por nombre. El
campo nuevo `coach_id` va JUNTO a `coach`: no se quitó ni renombró ningún campo.

Es un test UNITARIO aislado (sin BD ni HTTP): llama a la función `clases_hoy` con una sesión
falsa que devuelve las clases, disciplinas y coaches del escenario, y revisa la respuesta con
coach y sin coach. `_contadores_de_clases` (el único que consulta reservas) se reemplaza por
un doble: acá no se prueba el conteo.

    cd backend && py -3.12 -m pytest tests/test_asistencia_clases_hoy_coach_id_unit.py -q --noconftest
"""
from datetime import time
from types import SimpleNamespace

from app.api.v1 import asistencia as asistencia_mod
from app.api.v1.asistencia import clases_hoy
from app.models.clase import Clase
from app.models.disciplina import Disciplina
from app.models.usuario import Usuario
from app.utils.santiago import hoy_santiago

HOY = hoy_santiago()


class _ConsultaFalsa:
    """Encadena `.filter()` / `.order_by()` y devuelve las filas fijadas en `.all()`."""

    def __init__(self, filas):
        self._filas = filas

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        return list(self._filas)


class _SesionFalsa:
    """Sesión mínima: cada modelo devuelve lo que el test le pasó."""

    def __init__(self, por_modelo):
        self._por_modelo = por_modelo

    def query(self, modelo, *args, **kwargs):
        return _ConsultaFalsa(self._por_modelo.get(modelo, []))


def _clase(id, coach_id=None):
    return SimpleNamespace(
        id=id, fecha=HOY, hora_inicio=time(10, 0), hora_fin=time(11, 0),
        disciplina_id=7, coach_id=coach_id, cupo_maximo=10, cupo_original=10,
        asistentes_confirmados=0, cancelada=False,
    )


def _respuesta(monkeypatch, clases, coaches):
    """Llama al endpoint real como función, con la BD cambiada por dobles."""
    monkeypatch.setattr(
        asistencia_mod, "_contadores_de_clases", lambda db, ids: ({}, {}, set(), {}))
    db = _SesionFalsa({
        Clase: clases,
        Disciplina: [SimpleNamespace(
            id=7, nombre="Funcional", requiere_coach=True, tipo_formulario="normal")],
        Usuario: coaches,
    })
    return clases_hoy(db=db, current_user={
        "tenant_id": 1, "usuario_id": 99, "rol": "administrador"})


def test_la_respuesta_trae_coach_id_junto_al_nombre(monkeypatch):
    filas = _respuesta(monkeypatch, [_clase(1, coach_id=42)],
                       [SimpleNamespace(id=42, nombre="Ana")])
    assert len(filas) == 1, "la respuesta debe traer la clase del día"
    fila = filas[0]
    assert fila["coach"] == "Ana", "el nombre del coach (`coach`) no puede cambiar"
    assert "coach_id" in fila, "falta `coach_id` en la respuesta de /asistencia/clases-hoy"
    assert fila["coach_id"] == 42, (
        f"`coach_id` debe ser el id del coach asignado, dio {fila.get('coach_id')!r}")


def test_una_clase_sin_coach_trae_coach_id_none(monkeypatch):
    filas = _respuesta(monkeypatch, [_clase(2, coach_id=None)], [])
    assert len(filas) == 1
    fila = filas[0]
    assert fila["coach"] is None, "sin coach, `coach` sigue siendo None"
    assert "coach_id" in fila, "`coach_id` viaja SIEMPRE, también cuando no hay coach"
    assert fila["coach_id"] is None, (
        f"una clase sin coach debe traer coach_id = None, dio {fila.get('coach_id')!r}")


def test_las_dos_claves_conviven_en_todas_las_filas(monkeypatch):
    """La misma respuesta con una clase con coach y otra sin coach."""
    filas = _respuesta(
        monkeypatch,
        [_clase(10, coach_id=7), _clase(11, coach_id=None)],
        [SimpleNamespace(id=7, nombre="Beto")],
    )
    por_id = {fila["id"]: fila for fila in filas}
    assert set(por_id) == {10, 11}
    for fila in filas:
        assert "coach" in fila and "coach_id" in fila, (
            f"la fila {fila['id']} debe traer `coach` y `coach_id`")
    assert por_id[10]["coach_id"] == 7 and por_id[10]["coach"] == "Beto"
    assert por_id[11]["coach_id"] is None and por_id[11]["coach"] is None
