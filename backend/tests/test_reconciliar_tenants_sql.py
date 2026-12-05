"""SQL de la consulta de tenants de la reconciliación MP — sin base de datos.

El job `box-crossfit-reconciliar-renovaciones-prod` falló en PROD con:

    sqlalchemy.exc.ProgrammingError: InvalidColumnReference:
    for SELECT DISTINCT, ORDER BY expressions must appear in select list

El `ORDER BY pagos.id` que trae `_pendientes()` (correcto para conciliar fila por
fila) es INVÁLIDO al combinarse con `SELECT DISTINCT pagos.tenant_id`. Acá se arma
la consulta real con una SESIÓN FALSA: `create_engine()` es perezoso y no se ejecuta
ningún statement, así que no hay conexión ni datos. El SQL se compila con el
dialecto `postgresql` y se verifica que NO lleve `ORDER BY`.

Se corre con:
    py -3.12 -m pytest tests/test_reconciliar_tenants_sql.py -q --noconftest
"""
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

import pytest  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.dialects import postgresql  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from maintenance import reconciliar_renovaciones_mp as rec  # noqa: E402

# `create_engine` NO abre conexión: sólo resuelve dialecto + DBAPI.
MOTOR = create_engine("postgresql+psycopg2://user:pass@localhost/db")


class _ConsultaEspia:
    """Query REAL de SQLAlchemy que nunca se ejecuta: en `.all()` captura el SQL."""

    def __init__(self, query, filas, capturadas):
        self._query = query
        self._filas = filas
        self._capturadas = capturadas

    # Los métodos que usan `_pendientes()` y `ejecutar_reconciliacion()`.
    def filter(self, *args, **kwargs):
        return _ConsultaEspia(self._query.filter(*args, **kwargs),
                              self._filas, self._capturadas)

    def order_by(self, *args, **kwargs):
        return _ConsultaEspia(self._query.order_by(*args, **kwargs),
                              self._filas, self._capturadas)

    def with_entities(self, *args, **kwargs):
        return _ConsultaEspia(self._query.with_entities(*args, **kwargs),
                              self._filas, self._capturadas)

    def distinct(self, *args, **kwargs):
        return _ConsultaEspia(self._query.distinct(*args, **kwargs),
                              self._filas, self._capturadas)

    def limit(self, numero):
        return _ConsultaEspia(self._query.limit(numero),
                              self._filas, self._capturadas)

    @property
    def sql(self) -> str:
        """El SELECT compilado con el dialecto de PostgreSQL (sin ejecutarlo)."""
        return str(self._query.statement.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True}))

    def all(self):
        self._capturadas.append(self.sql)      # se captura, no se ejecuta
        return self._filas


class _SesionFalsa:
    """Sesión sin conexión: arma las queries reales y los valores vienen dados."""

    def __init__(self, filas=()):
        self._sesion = Session(bind=MOTOR)
        self._filas = list(filas)
        self.sqls = []
        self.cerrada = False

    def query(self, *entidades):
        return _ConsultaEspia(self._sesion.query(*entidades),
                              self._filas, self.sqls)

    def close(self):
        self.cerrada = True


def _sql_de_tenants(monkeypatch, filas):
    """Corre `ejecutar_reconciliacion` con sesión falsa y devuelve (SQL, llamadas)."""
    sesion = _SesionFalsa(filas=filas)
    llamadas = []
    monkeypatch.setattr(rec, "SessionLocal", lambda: sesion)
    # `reconciliar` se stubea: acá se prueba la CONSULTA que lista tenants, no la
    # conciliación de cada pago (que tiene su propio bloqueo y sus propias sesiones).
    monkeypatch.setattr(rec, "reconciliar",
                        lambda **kwargs: llamadas.append(kwargs) or {"errores": 0})
    return sesion, llamadas


def test_la_consulta_de_tenants_no_lleva_order_by(monkeypatch):
    """El bug de PROD: `SELECT DISTINCT pagos.tenant_id ... ORDER BY pagos.id`."""
    sesion, llamadas = _sql_de_tenants(monkeypatch, filas=[(2,), (1,)])

    assert rec.ejecutar_reconciliacion(aplicar=False) is True

    assert len(sesion.sqls) == 1, sesion.sqls
    sql = sesion.sqls[0]
    assert "DISTINCT" in sql.upper(), sql
    assert "pagos.tenant_id" in sql, sql
    assert "ORDER BY" not in sql.upper(), f"el DISTINCT no admite ORDER BY: {sql}"
    # Se consultó UNA vez y la sesión se cerró.
    assert sesion.cerrada is True
    # El orden de los boxes lo resuelve Python (`sorted`), no la base.
    assert [llamada["tenant_id"] for llamada in llamadas] == [1, 2]
    assert all(llamada["aplicar"] is False for llamada in llamadas)


def test_la_consulta_de_tenants_compila_con_el_dialecto_postgresql(monkeypatch):
    """Compila sin error con `postgresql.dialect()` (lo que fallaba era el servidor)."""
    sesion, _ = _sql_de_tenants(monkeypatch, filas=[(1,)])

    rec.ejecutar_reconciliacion(aplicar=True)

    sql = sesion.sqls[0]
    assert "FROM pagos" in sql, sql
    # Los filtros de `_pendientes()` siguen ahí: sólo se quitó el ORDER BY.
    assert "pagos.estado" in sql, sql
    assert "renovacion_aplicada" in sql, sql


def test_sin_pendientes_no_se_concilla_ningun_box(monkeypatch):
    """Sin filas no se llama a `reconciliar` y el job termina OK (exit 0)."""
    sesion, llamadas = _sql_de_tenants(monkeypatch, filas=[])

    assert rec.ejecutar_reconciliacion(aplicar=True) is True
    assert llamadas == []
    assert "ORDER BY" not in sesion.sqls[0].upper()


def test_la_consulta_por_pago_conserva_su_order_by():
    """Guarda: `_pendientes()` NO se tocó, sigue ordenando por `pagos.id`."""
    sesion = _SesionFalsa(filas=[(7,)])

    sql = rec._pendientes(sesion).with_entities(rec.Pago.id).limit(
        rec.LIMITE_POR_DEFECTO).sql

    assert "ORDER BY pagos.id" in sql, sql
