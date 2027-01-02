"""Unitarios de `maintenance/verificar_integridad.py` (sin base de datos ni correos).

Qué fija este archivo
---------------------
  A. RUT duplicados: un `rut` NULL o en blanco NO es un duplicado (en PROD hay
     usuarios sin RUT; varios NULL no son "el mismo RUT"). Un RUT real repetido
     SIGUE generando el hallazgo y `verificar()` sigue devolviendo False.
  B. Guard de texto: la consulta lleva `WHERE rut IS NOT NULL AND btrim(rut) <> ''`
     antes del GROUP BY, la MISMA regla que `mantenimiento_cloud.SQL_DUP_RUT` (así
     el "(mostrando N de M)" de `sql_con_total` cuenta los mismos grupos). El
     chequeo de correos duplicados no cambia.
  C. El módulo de mantenimiento no importa fastapi.

La sesión se reemplaza por un doble que imita a PostgreSQL: aplica el filtro que
traiga la consulta y nunca abre una conexión.

Se corre con:
    py -3.12 -m pytest tests/test_verificar_integridad_unit.py -q --tb=short
"""
import ast
import logging
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from maintenance import verificar_integridad as vi  # noqa: E402

FILTRO_RUT = "WHERE rut IS NOT NULL AND btrim(rut) <> ''"


class _Resultado:
    def __init__(self, filas=None, escalar=0):
        self._filas = list(filas or [])
        self._escalar = escalar

    def fetchall(self):
        return self._filas

    def scalar(self):
        return self._escalar


class _SesionFalsa:
    """Sesión de mentira: `execute(text)` responde como PostgreSQL con el filtro de la consulta."""

    def __init__(self, ruts, correos=None):
        self.ruts = list(ruts)
        self.correos = list(correos or [])
        self.consultas = []
        self.cerrada = False

    def execute(self, stmt):
        sql = str(stmt)
        self.consultas.append(sql)
        if "GROUP BY rut" in sql:
            hay_filtro = "rut IS NOT NULL" in sql and "btrim(rut) <> ''" in sql
            grupos = {}
            for rut in self.ruts:
                if hay_filtro and (rut is None or str(rut).strip() == ""):
                    continue
                grupos[rut] = grupos.get(rut, 0) + 1
            return _Resultado(filas=[(r, n) for r, n in grupos.items() if n > 1])
        if "GROUP BY correo" in sql:
            grupos = {}
            for correo in self.correos:
                grupos[correo] = grupos.get(correo, 0) + 1
            return _Resultado(filas=[(c, n) for c, n in grupos.items() if n > 1])
        return _Resultado(escalar=0)

    def close(self):
        self.cerrada = True


def _correr(monkeypatch, sesion):
    monkeypatch.setattr(vi, "SessionLocal", lambda: sesion)
    return vi.verificar()


def test_a_rut_real_duplicado_sigue_detectandose(monkeypatch, caplog):
    """(a) dos usuarios con el mismo RUT real: hallazgo y `verificar()` en False."""
    sesion = _SesionFalsa(["12345678-9", "12345678-9", None, None])
    with caplog.at_level(logging.WARNING):
        resultado = _correr(monkeypatch, sesion)

    assert resultado is False
    texto = "\n".join(r.getMessage() for r in caplog.records)
    assert "RUT duplicados (1): [('12345678-9', 2)]" in texto
    assert sesion.cerrada is True


def test_b_usuarios_sin_rut_no_generan_hallazgo(monkeypatch, caplog):
    """(b) 20 NULL, un vacío y uno de espacios: la integridad queda OK."""
    sesion = _SesionFalsa([None] * 20 + ["", "   "])
    with caplog.at_level(logging.INFO):
        resultado = _correr(monkeypatch, sesion)

    assert resultado is True
    texto = "\n".join(r.getMessage() for r in caplog.records)
    assert "RUT duplicados" not in texto
    assert "Integridad OK" in texto


def test_c_la_consulta_filtra_rut_vacios_antes_del_group_by(monkeypatch):
    """(c) guard de texto: mismo filtro que el job PROD; correos no cambia."""
    sesion = _SesionFalsa([])
    _correr(monkeypatch, sesion)

    sql_rut = next(s for s in sesion.consultas if "GROUP BY rut" in s)
    sql_correo = next(s for s in sesion.consultas if "GROUP BY correo" in s)
    assert FILTRO_RUT in sql_rut
    assert sql_rut.index("WHERE rut IS NOT NULL") < sql_rut.index("GROUP BY rut")
    assert "HAVING COUNT(*) > 1" in sql_rut
    # El chequeo de correos duplicados NO cambia.
    assert "IS NOT NULL" not in sql_correo and "btrim" not in sql_correo

    # La MISMA regla del mantenimiento PROD (cada módulo tiene su copia del filtro
    # porque verificar_integridad usa el ORM del contenedor y el otro corre por psql).
    from maintenance import mantenimiento_cloud as men
    assert FILTRO_RUT in men.SQL_DUP_RUT
    assert FILTRO_RUT not in men.SQL_DUP_CORREO


def test_d_correos_duplicados_siguen_alertando(monkeypatch, caplog):
    """El chequeo hermano (correos) no se toca: dos correos iguales siguen en rojo."""
    sesion = _SesionFalsa([], correos=["ana@example.cl", "ana@example.cl"])
    with caplog.at_level(logging.WARNING):
        resultado = _correr(monkeypatch, sesion)

    assert resultado is False
    texto = "\n".join(r.getMessage() for r in caplog.records)
    assert "Correos duplicados (1): [('ana@example.cl', 2)]" in texto
    assert "RUT duplicados" not in texto


def _modulos_importados(ruta: Path) -> set:
    """Nombre de cada módulo importado en el archivo (sentencias `import`/`from`)."""
    arbol = ast.parse(ruta.read_text(encoding="utf-8"))
    nombres = set()
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Import):
            nombres.update(alias.name.split(".")[0] for alias in nodo.names)
        elif isinstance(nodo, ast.ImportFrom) and nodo.module:
            nombres.add(nodo.module.split(".")[0])
    return nombres


def test_e_los_modulos_de_mantenimiento_no_importan_fastapi():
    """Los módulos de `backend/maintenance` no dependen de la app (ni de FastAPI)."""
    for nombre in ("verificar_integridad.py", "mantenimiento_cloud.py"):
        importados = _modulos_importados(BACKEND / "maintenance" / nombre)
        assert "fastapi" not in importados, nombre
        assert "app" not in importados or nombre == "verificar_integridad.py", nombre
