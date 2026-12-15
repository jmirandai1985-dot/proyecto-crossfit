"""El router de referidos ya NO expone el motor viejo de promociones por mes.

Tras la limpieza del 13/12/2026 (Tanda 2) el único motor de premios es el de
TRAMOS por ciclo. Este test fija el contrato HTTP sin BD ni entorno de la app:
lee los decoradores `@router.*` del módulo (importarlo arrastra el paquete
`app.api.v1` completo, que exige JWT_SECRET_KEY/DATABASE_URL solo para importar).

  * no existen las rutas de promociones ni la de cambio de motor;
  * las rutas VIVAS (código, configuración, tarjeta, tramos, registro de premios
    y "mi progreso") siguen declaradas con su método.

    cd backend && py -3.12 -m pytest tests/test_referidos_router_sin_motor_viejo_unit.py -q --noconftest
"""
import ast
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
MODULO = BACKEND / "app" / "api" / "v1" / "referidos.py"


def _rutas():
    """`{(path, método)}` declarados con `@router.get/post/put/delete(...)`."""
    arbol = ast.parse(MODULO.read_text(encoding="utf-8"))
    pares = set()
    for nodo in arbol.body:
        if not isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorador in nodo.decorator_list:
            if not (isinstance(decorador, ast.Call)
                    and isinstance(decorador.func, ast.Attribute)
                    and isinstance(decorador.func.value, ast.Name)
                    and decorador.func.value.id == "router"
                    and decorador.args
                    and isinstance(decorador.args[0], ast.Constant)):
                continue
            pares.add((decorador.args[0].value, decorador.func.attr.upper()))
    return pares


RUTAS = _rutas()


def test_el_modulo_declara_rutas():
    """Sanity check del parser: si no lee nada, los asserts de abajo no sirven."""
    assert len(RUTAS) >= 15, RUTAS


def test_no_queda_ninguna_ruta_de_promociones():
    """CRUD, publicación y detecciones del motor mensual salieron del router."""
    restos = sorted({camino for camino, _ in RUTAS if "/promociones" in camino})
    assert restos == [], f"quedaron rutas de promociones: {restos}"


def test_no_existe_el_cambio_de_motor():
    """El selector de motor (`PUT /tramos/motor`) ya no tiene endpoint."""
    assert ("/tramos/motor", "PUT") not in RUTAS


def test_no_existe_la_publicacion_de_escalera():
    """El carrusel sólo se publica con la tarjeta fija de referidos."""
    assert ("/tramos/publicar", "POST") not in RUTAS
    assert ("/tramos/publicar", "DELETE") not in RUTAS


def test_las_rutas_vivas_siguen_registradas():
    """Las rutas del motor de tramos y del programa siguen igual."""
    esperadas = [
        ("/mi-codigo", "GET"),
        ("/validar-codigo", "POST"),
        ("/mi-invitacion", "GET"),
        ("/invitaciones", "POST"),
        ("/configuracion", "GET"),
        ("/configuracion", "PUT"),
        ("/tarjeta", "GET"),
        ("/tarjeta", "PUT"),
        ("/metricas", "GET"),
        ("/tramos", "GET"),
        ("/tramos", "POST"),
        ("/tramos/{tramo_id}", "PUT"),
        ("/tramos/{tramo_id}", "DELETE"),
        ("/tramos/premios", "GET"),
        ("/mi-progreso", "GET"),
    ]
    faltantes = [par for par in esperadas if par not in RUTAS]
    assert faltantes == [], f"faltan rutas vivas: {faltantes}"

