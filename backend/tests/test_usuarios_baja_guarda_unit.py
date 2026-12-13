"""La baja de un usuario NO se aplica sobre el propio admin ni sobre otro admin.

Guard de FUENTE (sin BD ni app): `DELETE /usuarios/{id}` tiene que rechazar con
403 ANTES de cualquier llamada a Mercado Pago y de cambiar `estado`/`activo`.
Así una baja accidental del administrador no puede llegar a la pasarela.

    cd backend && py -3.12 -m pytest tests/test_usuarios_baja_guarda_unit.py -q --noconftest
"""
import ast
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
MODULO = BACKEND / "app" / "api" / "v1" / "usuarios.py"


def _fuente() -> str:
    # utf-8-sig: usuarios.py puede traer BOM y `ast.parse` no lo acepta.
    return MODULO.read_text(encoding="utf-8-sig")


def _codigo_funcion(nombre: str) -> str:
    fuente = _fuente()
    for nodo in ast.walk(ast.parse(fuente)):
        if (isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef))
                and nodo.name == nombre):
            return ast.get_source_segment(fuente, nodo)
    raise AssertionError(f"No se encontró la función {nombre!r}")


def test_la_guarda_corre_antes_de_mercado_pago_y_del_cambio_de_estado():
    codigo = _codigo_funcion("eliminar_usuario")

    propio = codigo.index('usuario.id == current_user["usuario_id"]')
    rol_admin = codigo.index("rol_del_usuario == RolUsuario.administrador.value")
    mercado_pago = codigo.index("_preapprovals_a_cancelar")
    cambio_estado = codigo.index('usuario.estado = "baja"')

    assert propio < rol_admin, "primero se revisa el propio usuario y después el rol"
    assert propio < mercado_pago, "la guarda va ANTES de tocar Mercado Pago"
    assert rol_admin < mercado_pago, "la guarda del admin va ANTES de Mercado Pago"
    assert propio < cambio_estado and rol_admin < cambio_estado, \
        "la guarda va antes de cambiar estado/activo"


def test_los_mensajes_son_los_acordados():
    codigo = _codigo_funcion("eliminar_usuario")
    assert "No puedes darte de baja a ti mismo." in codigo
    assert "Un administrador no se da de baja desde esta pantalla." in codigo
    assert codigo.count("status.HTTP_403_FORBIDDEN") >= 2
