"""Padrón de Alumnos: bandera `plan_vencido` (igual al chip) y último envío de invitación.

Qué fija este archivo
---------------------
  A. `_plan_vencido_en_lote` usa EXACTAMENTE `_suscripcion_vencida_existe`: el SQL
     compilado es idéntico al del filtro `plan=vencido` (el chip "Vencidos" y la
     columna Estado no pueden discrepar).
  B. `_items_con_beneficios` agrega `plan_vencido` y `ultimo_envio_invitacion` con
     4 consultas en lote para TODA la página (sin N+1), independiente del tamaño.
  C. `UsuarioListItem` acepta los dos campos nuevos (aditivos, con default).

Correr (aislado, desde backend):
    ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest tests/test_alumnos_plan_vencido_unit.py -q --noconftest
"""
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from fastapi import Response
from sqlalchemy.dialects import postgresql

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import usuarios as u  # noqa: E402
from app.schemas.usuario import UsuarioListItem  # noqa: E402

TENANT = 1
ADMIN = {"usuario_id": 1001, "tenant_id": TENANT, "rol": "administrador"}
HOY = date(2026, 12, 18)
MOMENTO = datetime(2026, 12, 18, 15, 30, tzinfo=timezone.utc)


def _sql(expr) -> str:
    return str(expr.compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


class QueryFalsa:
    def __init__(self, filas=None):
        self.filas = filas if filas is not None else []
        self.filtros = []

    def filter(self, *expr):
        self.filtros.extend(expr)
        return self

    def join(self, *a, **k):
        return self

    def outerjoin(self, *a, **k):
        return self

    def distinct(self):
        return self

    def count(self):
        return len(self.filas)

    def order_by(self, *a, **k):
        return self

    def offset(self, n):
        return self

    def limit(self, n):
        return self

    def group_by(self, *a, **k):
        return self

    def all(self):
        return list(self.filas)


class SesionFalsa:
    def __init__(self, resultados=None):
        self.resultados = list(resultados or [])
        self.queries = []

    def query(self, *args):
        cfg = self.resultados.pop(0) if self.resultados else {}
        q = QueryFalsa(filas=cfg.get("filas"))
        self.queries.append(q)
        return q


def _alumno(id=1, pct=None):
    return SimpleNamespace(
        id=id, nombre=f"Alumna {id}", correo=f"a{id}@test.cl", telefono="+569",
        rol="alumno", activo=True, estado="activo", baja_programada_en=None,
        created_at=MOMENTO, descuento_convenio_pct=pct,
    )


# ── A. La bandera es la MISMA regla del chip ──────────────────────────────────
def test_a1_plan_vencido_en_lote_usa_el_mismo_exists_que_el_filtro(monkeypatch):
    monkeypatch.setattr(u, "hoy_santiago", lambda: HOY)

    db_filtro = SesionFalsa([
        {"filas": [_alumno(11)]},   # el listado
        {"filas": []},              # beneficios
        {"filas": []},              # en cola
        {"filas": []},              # vigencia del plan en curso (convenio informativo)
        {"filas": []},              # plan vencido
        {"filas": []},              # invitaciones
    ])
    u.listar_usuarios(
        response=Response(), tenant_id=None, skip=0, limit=100, activo=None,
        rol=None, buscar=None, estado=None, alta=None, con_membresia=False,
        excluir_prueba=False, plan="vencido", con_beneficios=True,
        db=db_filtro, current_user=ADMIN,
    )
    filtro_chip = next(f for f in db_filtro.queries[0].filtros
                       if "suscripciones.estado" in _sql(f))

    db_lote = SesionFalsa([{"filas": [(1,)]}])
    vencidos = u._plan_vencido_en_lote(
        db_lote, TENANT, [_alumno(1), _alumno(2)])
    assert vencidos == {1}
    filtro_lote = next(f for f in db_lote.queries[0].filtros
                       if "suscripciones.estado" in _sql(f))

    sql_chip = _sql(filtro_chip)
    sql_lote = _sql(filtro_lote)
    assert sql_lote == sql_chip, "la bandera plan_vencido y el chip usan la misma expresión"
    assert "suscripciones.tenant_id = 1" in sql_lote
    assert "suscripciones.usuario_id = usuarios.id" in sql_lote


def test_a2_plan_vencido_en_lote_sin_usuarios_no_consulta():
    class _DbProhibida:
        def query(self, *a):
            raise AssertionError("no debía consultar")

    assert u._plan_vencido_en_lote(_DbProhibida(), TENANT, []) == set()


# ── B. El padrón enriquece sin N+1 ───────────────────────────────────────────
def test_b1_items_con_beneficios_trae_las_dos_banderas_en_lote():
    usuarios = [_alumno(1), _alumno(2, pct=16.6667), _alumno(3)]
    db = SesionFalsa([
        {"filas": [(3,)]},                      # beneficios vivos
        {"filas": [(1,)]},                      # planes en cola
        {"filas": [(2, date(2027, 1, 15))]},    # plan en curso (vigencia del convenio)
        {"filas": [(2,)]},                      # plan vencido
        {"filas": [(1, MOMENTO)]},              # último envío de invitación
    ])
    filas = u._items_con_beneficios(db, TENANT, usuarios)
    assert len(db.queries) == 5, (
        "3 de banderas (beneficios, cola y vigencia) + 1 de plan vencido "
        "+ 1 de invitaciones")
    por_id = {f["id"]: f for f in filas}
    assert por_id[1]["plan_vencido"] is False
    assert por_id[1]["ultimo_envio_invitacion"] == MOMENTO.isoformat()
    assert por_id[1]["en_cola"] is True
    assert por_id[2]["plan_vencido"] is True
    assert por_id[2]["ultimo_envio_invitacion"] is None
    assert por_id[2]["descuento_pct_mostrado"] == 17
    assert por_id[3]["tiene_beneficio"] is True
    assert por_id[3]["plan_vencido"] is False


def test_b2_el_numero_de_consultas_no_depende_de_la_cantidad_de_filas():
    chica = SesionFalsa([{}, {}, {}, {}, {}])
    grande = SesionFalsa([{}, {}, {}, {}, {}])
    u._items_con_beneficios(chica, TENANT, [_alumno(1)])
    u._items_con_beneficios(grande, TENANT, [_alumno(i) for i in range(1, 26)])
    assert len(chica.queries) == len(grande.queries) == 5


def test_b3_el_listado_sin_con_beneficios_no_cambia(monkeypatch):
    monkeypatch.setattr(u, "hoy_santiago", lambda: HOY)
    db = SesionFalsa([{"filas": [{"id": 11}]}])
    response = Response()
    filas = u.listar_usuarios(
        response=response, tenant_id=None, skip=0, limit=100, activo=None,
        rol="alumno", buscar=None, estado=None, alta=None, con_membresia=False,
        excluir_prueba=False, plan=None, con_beneficios=False,
        db=db, current_user=ADMIN,
    )
    assert filas == [{"id": 11}]
    assert len(db.queries) == 1, "sin con_beneficios no se pagan consultas extra"
    assert response.headers["X-Total-Count"] == "1"


# ── C. Schema aditivo ────────────────────────────────────────────────────────
def test_c1_usuario_list_item_acepta_plan_vencido_y_ultimo_envio():
    item = UsuarioListItem.model_validate({
        "id": 1, "nombre": "Camila Soto", "correo": "camila@test.cl",
        "rol": "alumno", "activo": True, "estado": "activo",
        "plan_vencido": True,
        "ultimo_envio_invitacion": MOMENTO.isoformat(),
    })
    assert item.plan_vencido is True
    assert item.ultimo_envio_invitacion == MOMENTO
    # Defaults: los consumidores que no piden `con_beneficios` no cambian.
    base = UsuarioListItem.model_validate({
        "id": 2, "nombre": "Ana", "correo": "ana@test.cl",
        "rol": "alumno", "activo": True,
    })
    assert base.plan_vencido is False
    assert base.ultimo_envio_invitacion is None

