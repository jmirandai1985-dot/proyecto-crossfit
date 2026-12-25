"""`GET /api/v1/kpis/churn` marca `en_prueba` en cada fila (regla única del plan Prueba).

POR QUÉ EXISTE: Fidelización muestra la columna "Arquetipo"; los alumnos que el modelo no
clasificó decían "Sin segmentar" aunque estuvieran en prueba. Ahora cada fila del churn trae
`en_prueba` (booleano) y el front muestra "En prueba" cuando no hay arquetipo.

Lo que se fija acá (UNITARIO, sin BD ni HTTP):
  1. `ids_con_prueba_vigente` resuelve la lista en UNA sola consulta por lote (sin N+1) y
     filtra por el tenant que recibe.
  2. La condición es la de siempre (`exists` correlacionado con `Usuario.id`: plan
     "Prueba" + `estado='activo'` + no vencida en día de Chile).
  3. `_marcar_en_prueba` pone True/False en cada fila y llama UNA vez a la regla compartida.
  4. El endpoint usa el tenant del token (`current_user["tenant_id"]`) y marca las filas de
     la respuesta; el padrón de Alumnos usa la MISMA regla (delega, no la copia).
  5. El servicio compartido no importa FastAPI.

    cd backend && py -3.12 -m pytest tests/test_churn_en_prueba_unit.py -q --noconftest
"""
import inspect
import sys
from datetime import date
from pathlib import Path

from sqlalchemy.dialects import postgresql

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import kpis as kpis_mod
from app.api.v1 import usuarios as usuarios_mod
from app.services import prueba_vigente as pv

HOY = date(2026, 12, 20)


class _ConsultaFalsa:
    """Encadena `.filter()` / `.distinct()` y devuelve las filas fijadas en `.all()`."""

    def __init__(self, registro, filas):
        self._registro = registro
        self._filas = filas

    def filter(self, *args, **kwargs):
        self._registro["filtros"].append(args)
        return self

    def distinct(self):
        return self

    def all(self):
        return list(self._filas)


class _SesionFalsa:
    """Sesión mínima: registra cuántas `query()` se hicieron (una por lote)."""

    def __init__(self, filas):
        self.registro = {"consultas": 0, "filtros": []}
        self._filas = filas

    def query(self, *columnas):
        self.registro["consultas"] += 1
        return _ConsultaFalsa(self.registro, self._filas)


def _sql(expresion) -> str:
    """SQL de una condición ORM con los valores literales (para revisar la regla)."""
    return str(expresion.compile(dialect=postgresql.dialect(),
                                 compile_kwargs={"literal_binds": True}))


def test_ids_con_prueba_vigente_es_una_sola_consulta_por_lote():
    db = _SesionFalsa([(740,), (741,)])
    ids = pv.ids_con_prueba_vigente(db, 5, [740, 741, 742], hoy=HOY)
    assert ids == {740, 741}, "devuelve el set de ids con prueba vigente"
    assert db.registro["consultas"] == 1, (
        "la regla se resuelve en UNA consulta por lote (sin N+1)")


def test_la_consulta_filtra_por_el_tenant_recibido_y_por_la_regla():
    db = _SesionFalsa([])
    pv.ids_con_prueba_vigente(db, 5, [740], hoy=HOY)
    filtros = " ".join(_sql(arg) for arg in db.registro["filtros"][0])
    assert "tenant_id = 5" in filtros, "filtra por el tenant recibido (el del token)"
    assert "estado = 'activo'" in filtros, "sólo suscripciones activas"
    assert "'prueba'" in filtros, "sólo el plan de prueba (plan_es_prueba)"
    assert "2026-12-20" in filtros, "no vencida en el día de Chile recibido"


def test_sin_ids_no_consulta():
    db = _SesionFalsa([])
    assert pv.ids_con_prueba_vigente(db, 5, []) == set()
    assert db.registro["consultas"] == 0, "sin ids no se pega a la base"


def test_la_condicion_es_el_exists_de_siempre():
    sql = _sql(pv.condicion_prueba_vigente(5, hoy=HOY)).lower()
    assert "exists" in sql
    assert "tenant_id = 5" in sql
    assert "estado = 'activo'" in sql
    assert "'prueba'" in sql
    assert "2026-12-20" in sql
    assert "usuario_id = usuarios.id" in sql, (
        "sigue correlacionado con Usuario.id (lo usan el filtro y el conteo de Alumnos)")


def test_cada_fila_del_churn_trae_en_prueba_en_una_sola_llamada(monkeypatch):
    llamadas = []

    def falso(db, tenant_id, ids):
        llamadas.append((tenant_id, list(ids)))
        return {740}

    monkeypatch.setattr(kpis_mod, "ids_con_prueba_vigente", falso)
    filas = [{"usuario_id": 740}, {"usuario_id": 741}, {"usuario_id": 742}]
    salida = kpis_mod._marcar_en_prueba("db-falsa", 5, filas)
    assert [f["en_prueba"] for f in salida] == [True, False, False]
    assert all(isinstance(f["en_prueba"], bool) for f in salida), (
        "`en_prueba` es booleano en todas las filas")
    assert llamadas == [(5, [740, 741, 742])], (
        "UNA llamada por lote, con el tenant recibido y todos los ids de la página")


def test_el_endpoint_marca_con_el_tenant_del_token():
    src = inspect.getsource(kpis_mod.get_predictions_churn)
    assert 'tenant_id = current_user["tenant_id"]' in src
    assert "_marcar_en_prueba(db, tenant_id, predicciones)" in src, (
        "el churn marca `en_prueba` con el tenant del token")
    assert src.count("_marcar_en_prueba(") == 1, (
        "se marca una vez por respuesta (no dentro del loop de filas)")
    assert "_fila_churn(" in src and "en_prueba=" not in src, (
        "`_fila_churn` no cambia: el flag es sólo del GET /kpis/churn")


def test_el_padron_de_alumnos_usa_la_misma_regla_sin_copiarla():
    src = inspect.getsource(usuarios_mod._suscripcion_prueba_vigente_existe)
    assert "condicion_prueba_vigente(tenant_id, hoy=hoy)" in src, (
        "el filtro/conteo en_prueba de Alumnos delega en la regla compartida")
    assert "plan_es_prueba" not in src and "exists()" not in src, (
        "la regla no quedó duplicada en usuarios.py")


def test_el_servicio_compartido_no_importa_fastapi():
    src = inspect.getsource(pv)
    assert "from fastapi" not in src and "import fastapi" not in src
