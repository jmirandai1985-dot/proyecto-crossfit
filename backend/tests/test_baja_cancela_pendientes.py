"""La baja cancela TAMBIÉN las suscripciones `pendiente` en Mercado Pago.

Una suscripción `pendiente` es un `preapproval` que YA existe en Mercado Pago (débito
autorizado) pero todavía no cobró. Antes la baja sólo miraba `activo`/`vencido`, así
que ese débito quedaba vivo y el primer cobro le llegaba al alumno DESPUÉS de la baja.

Sin base de datos: se compila la MISMA consulta que arma `_preapprovals_a_cancelar`
con el dialecto de PostgreSQL y se verifica qué estados entran en el `IN (...)`, sin
abrir ninguna conexión.

Correr desde `backend/`:
    py -3.12 -m pytest tests/test_baja_cancela_pendientes.py -q --noconftest
"""
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.dialects import postgresql  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.api.v1 import usuarios as usuarios_api  # noqa: E402

# `create_engine` NO abre conexión: sólo resuelve dialecto + DBAPI.
MOTOR = create_engine("postgresql+psycopg2://user:pass@localhost/db")


class _ConsultaEspia:
    """Query REAL que no se ejecuta: en `.all()` captura el SQL y devuelve filas."""

    def __init__(self, query, filas, estado):
        self._query = query
        self._filas = filas
        self._estado = estado

    def filter(self, *args, **kwargs):
        return _ConsultaEspia(self._query.filter(*args, **kwargs),
                              self._filas, self._estado)

    def order_by(self, *args, **kwargs):
        return _ConsultaEspia(self._query.order_by(*args, **kwargs),
                              self._filas, self._estado)

    def all(self):
        self._estado["sql"] = str(self._query.statement.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True}))
        return self._filas


class _SesionFalsa:
    """Sesión sin conexión: arma la query real y devuelve las filas que se le pasan."""

    def __init__(self, filas=()):
        self._sesion = Session(bind=MOTOR)
        self._filas = list(filas)
        self.estado = {"sql": None}

    def query(self, *entidades):
        return _ConsultaEspia(self._sesion.query(*entidades),
                              self._filas, self.estado)


def test_el_estado_pendiente_entra_en_el_cobro_automatico():
    assert usuarios_api.ESTADOS_CON_COBRO_AUTOMATICO == ("activo", "vencido", "pendiente")


def test_la_consulta_de_preapprovals_pide_cancelar_los_pendientes():
    """El `IN` del WHERE tiene que incluir 'pendiente' (y seguir con activo/vencido)."""
    sesion = _SesionFalsa(filas=[("preapproval-pendiente-1",)])

    ids = usuarios_api._preapprovals_a_cancelar(
        sesion, tenant_id=1, usuario_id=2)

    assert ids == ["preapproval-pendiente-1"]
    sql = sesion.estado["sql"]
    assert "pendiente" in sql, sql
    assert "'activo'" in sql and "'vencido'" in sql, sql
    # Sigue siendo la MISMA consulta: sólo cambia el conjunto de estados.
    assert "mp_preapproval_id" in sql and "usuario_id" in sql and "tenant_id" in sql
    assert "ORDER BY" in sql.upper()


def test_los_preapprovals_se_devuelven_sin_repetir():
    """Dos suscripciones `pendiente` con el mismo id se cancelan UNA vez."""
    sesion = _SesionFalsa(filas=[("pre-1",), ("pre-1",), (" ",)])

    assert usuarios_api._preapprovals_a_cancelar(
        sesion, tenant_id=1, usuario_id=2) == ["pre-1"]
