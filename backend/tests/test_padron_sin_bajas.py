"""El padrón (GET /usuarios) NO muestra a los dados de baja, salvo que se pidan.

Bug reportado: después de "Eliminar" el alumno seguía apareciendo en
/admin/alumnos con el badge "baja", así que el admin no tenía forma de saber si
la baja se había aplicado (y el padrón arrastraba filas que ya no son alumnos).

Contrato que fija este archivo (sin red y sin base: se inspecciona la query que
arma `listar_usuarios`, no se ejecuta):

  1. sin `estado` -> se agrega `estado != 'baja'`;
  2. `?estado=baja` -> NO se excluye: se muestra igual que hoy;
  3. `?estado=<otro>` -> sólo la igualdad de siempre (no hace falta excluir);
  4. `?activo=false` (contrato viejo) -> excluye 'activo' Y ADEMÁS 'baja';
  5. `?activo=true` -> los activos (tampoco hay bajas);
  6. el header `X-Total-Count` sigue siendo el total que matchea el filtro.

Correr (aislado, desde backend):
    py -3.12 -m pytest tests/test_padron_sin_bajas.py -q
"""
from fastapi import Response

from app.api.v1.usuarios import listar_usuarios

TENANT_ID = 1
ADMIN_ID = 1001

ESTADOS_EXCLUIDOS = ("baja",)


class _Fila:
    """Fila del padrón: alcanza para contar y devolver la lista."""

    def __init__(self, id_):
        self.id = id_


FILAS = [_Fila(11), _Fila(12)]


class QueryFalsa:
    """`Query` de SQLAlchemy de mentira: anota los filtros y devuelve las filas."""

    def __init__(self):
        self.filtros = []

    def filter(self, *expresiones):
        self.filtros.extend(expresiones)
        return self

    def count(self):
        return len(FILAS)

    def order_by(self, *columnas):
        return self

    def offset(self, n):
        return self

    def limit(self, n):
        return self

    def all(self):
        return list(FILAS)


class SesionFalsa:
    """Sesión mínima: guarda la última query armada."""

    def __init__(self):
        self.ultima = None

    def query(self, modelo):
        self.ultima = QueryFalsa()
        return self.ultima


def _comparacion(expresion):
    """(columna, operador, valor) de un filtro de SQLAlchemy (`eq`, `ne`, ...)."""
    izquierda = getattr(expresion, "left", None)
    derecha = getattr(expresion, "right", None)
    return (
        getattr(izquierda, "key", None),
        getattr(getattr(expresion, "operator", None), "__name__", None),
        getattr(derecha, "value", None),
    )


def _listar(estado=None, activo=None):
    """Llama al endpoint como lo haría FastAPI y devuelve (filas, filtros, response)."""
    db = SesionFalsa()
    response = Response()
    filas = listar_usuarios(
        response=response,
        tenant_id=None,                 # se ignora: manda el del token
        skip=0,
        limit=100,
        activo=activo,
        rol="alumno",
        buscar=None,
        estado=estado,
        alta=None,
        con_membresia=False,
        excluir_prueba=False,
        db=db,
        current_user={"usuario_id": ADMIN_ID, "tenant_id": TENANT_ID,
                      "rol": "administrador"},
    )
    return filas, [_comparacion(f) for f in db.ultima.filtros], response


# ─────────────────────────────────────────────────────────────────────────────
# 1. Sin filtro: las bajas NO están en el padrón
# ─────────────────────────────────────────────────────────────────────────────
def test_sin_estado_el_padron_excluye_las_bajas():
    filas, filtros, response = _listar()

    assert ("estado", "ne", "baja") in filtros, (
        "sin `estado` el listado tiene que excluir estado='baja'")
    assert filas == FILAS, "la respuesta sigue siendo la lista (contrato intacto)"
    assert response.headers["X-Total-Count"] == str(len(FILAS))


def test_la_exclusion_no_pisa_el_filtro_de_tenant():
    _, filtros, _ = _listar()
    assert ("tenant_id", "eq", TENANT_ID) in filtros


# ─────────────────────────────────────────────────────────────────────────────
# 2. `?estado=baja` se sigue viendo (igual que hoy)
# ─────────────────────────────────────────────────────────────────────────────
def test_estado_baja_se_muestra_sin_exclusion():
    filas, filtros, response = _listar(estado="baja")

    assert ("estado", "eq", "baja") in filtros
    assert ("estado", "ne", "baja") not in filtros, (
        "pedir las bajas no puede excluirlas")
    assert filas == FILAS
    assert response.headers["X-Total-Count"] == str(len(FILAS))


def test_estado_activo_es_la_igualdad_de_siempre():
    _, filtros, _ = _listar(estado="activo")

    assert ("estado", "eq", "activo") in filtros
    assert ("estado", "ne", "baja") not in filtros


# ─────────────────────────────────────────────────────────────────────────────
# 3. Compatibilidad con `activo` (contrato viejo): tampoco trae bajas
# ─────────────────────────────────────────────────────────────────────────────
def test_activo_false_excluye_los_inactivos_y_ademas_las_bajas():
    _, filtros, _ = _listar(activo=False)

    assert ("estado", "ne", "activo") in filtros, "los inactivos quedan fuera"
    assert ("estado", "ne", "baja") in filtros, "las bajas quedan fuera igual"


def test_activo_true_devuelve_solo_activos_y_no_bajas():
    _, filtros, _ = _listar(activo=True)

    assert ("estado", "eq", "activo") in filtros
    assert ("estado", "ne", "baja") in filtros


def test_ningun_filtro_del_padron_pide_bajas_por_error():
    """Regresión: la exclusión es `!= 'baja'`, nunca `== 'baja'` sin pedirlo."""
    for estado, activo in ((None, None), (None, True), (None, False), ("activo", None)):
        _, filtros, _ = _listar(estado=estado, activo=activo)
        assert not any(estado_excluido in filtros
                       for estado_excluido in [("estado", "eq", "baja")]), (
            f"estado={estado!r} activo={activo!r} no debe pedir SOLO las bajas")
