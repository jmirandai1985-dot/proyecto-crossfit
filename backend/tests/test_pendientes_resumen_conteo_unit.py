"""`GET /admin/pendientes/resumen`: lo que el escritorio cuenta es lo mismo que el móvil.

Qué fija este archivo (sin BD ni red):

  El badge "Pendientes" del escritorio (Dashboard, menú lateral, campana) y el
  "En revisión" del Inicio móvil tienen que decir el MISMO número: solicitudes de
  plan CON comprobante + pedidos del Bazar CON comprobante. Los alumnos en
  `pendiente_activacion` NO se cuentan: ningún flujo de la app deja a un alumno en
  ese estado (el registro público, el alta del admin y la activación de migrados de
  BoxMagic crean la cuenta `activo`), así que sólo quedan filas históricas del flujo
  de aprobación de registros, que se retiró.

  A. El endpoint hace DOS consultas (solicitudes y pedidos) y ninguna sobre
     `pendiente_activacion`; conserva la clave `registros` en 0 para no romper el
     contrato con el front, y `total` = solicitudes + pedidos.
  B. Los filtros de cada cola no cambian (estado abierto + CON voucher + tenant).

Correr (aislado, desde backend):
    py -3.12 -m pytest tests/test_pendientes_resumen_conteo_unit.py -q --noconftest
"""
import inspect
import sys
from pathlib import Path

from sqlalchemy.dialects import postgresql

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1.admin import resumen_pendientes  # noqa: E402

TENANT = 1
ADMIN = {"usuario_id": 1001, "tenant_id": TENANT, "rol": "administrador"}


def _sql(expr) -> str:
    return str(expr.compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


class QueryFalsa:
    """Query mínima: guarda los filtros y devuelve el conteo indicado."""

    def __init__(self, valor):
        self.valor = valor
        self.filtros = []

    def filter(self, *expresiones):
        self.filtros.extend(expresiones)
        return self

    def scalar(self):
        return self.valor


class SesionFalsa:
    """Sesión mínima: una Query por `query()` con el conteo que le toca."""

    def __init__(self, valores=(0, 0)):
        self.valores = list(valores)
        self.queries = []

    def query(self, *args, **kwargs):
        valor = self.valores[len(self.queries)] if len(self.queries) < len(self.valores) else 0
        q = QueryFalsa(valor)
        self.queries.append(q)
        return q


def _resumen(valores=(0, 0)):
    db = SesionFalsa(valores)
    return resumen_pendientes(db, ADMIN), db


# ── A. Contrato: dos colas + `registros` en 0 ────────────────────────────────
def test_a_el_total_es_solicitudes_mas_pedidos_y_registros_queda_en_cero():
    resumen, db = _resumen(valores=(2, 3))

    assert resumen == {"solicitudes": 2, "pedidos": 3, "registros": 0, "total": 5}, (
        "registros NO suma: el escritorio cuenta lo mismo que el 'En revisión' móvil")
    assert all(isinstance(v, int) for v in resumen.values())
    assert len(db.queries) == 2, "DOS COUNT (solicitudes y pedidos), sin el de registros"
    assert "premios" not in resumen, "los premios de referidos se aplican solos"


def test_a_no_se_consulta_el_estado_pendiente_activacion():
    _, db = _resumen(valores=(1, 1))

    sql = " && ".join(_sql(f) for q in db.queries for f in q.filtros)
    assert "pendiente_activacion" not in sql, (
        "el conteo de pendientes ya no mira `usuarios.estado = 'pendiente_activacion'`")
    assert "usuarios.estado" not in sql, "ninguna de las dos consultas toca `usuarios`"

    fuente = inspect.getsource(resumen_pendientes)
    codigo = fuente.split('"""')[-1]  # el docstring explica el cambio; el código, no
    assert "Usuario.estado ==" not in fuente
    assert "func.count(Usuario.id)" not in codigo, (
        "se quitó el COUNT de registros: ya no se consulta la tabla usuarios")
    assert "RolUsuario.alumno" not in codigo


# ── B. Las dos colas que sí cuentan no cambian ───────────────────────────────
def test_b_las_dos_colas_conservan_estado_abierto_voucher_y_tenant():
    _, db = _resumen(valores=(0, 0))

    sql_solicitudes = " && ".join(_sql(f) for f in db.queries[0].filtros)
    assert "solicitudes_planes.tenant_id = 1" in sql_solicitudes
    assert "solicitudes_planes.estado = 'pending'" in sql_solicitudes
    assert "solicitudes_planes.voucher_url IS NOT NULL" in sql_solicitudes

    sql_pedidos = " && ".join(_sql(f) for f in db.queries[1].filtros)
    assert "pedidos.tenant_id = 1" in sql_pedidos
    assert "pedidos.estado = 'pendiente'" in sql_pedidos
    assert "pedidos.voucher_url IS NOT NULL" in sql_pedidos
