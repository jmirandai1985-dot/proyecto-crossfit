"""Alta de alumnos desde el panel: aviso de la campana y visibilidad — unitario.

Sin BD ni API: fija las reglas PURAS (services/avisos_alta_usuario.py) y, con
lectura de fuente, que el endpoint las use donde corresponde.

  · texto EXACTO del aviso: "Nuevo alumno creado por <admin>: <alumno> (<correo>)"
    (sin emojis);
  · `creado_por_nombre` es solo para personal del box (administrador o coach):
    a un alumno no se le expone;
  · el aviso se dispara SOLO en la rama de rol alumno de crear_usuario;
  · el alta guarda `creado_por` con el id del administrador del token.

Correr (aislado, sin base):
    cd backend
    py -3.12 -m pytest tests/test_creado_por_usuario_unit.py -q --noconftest
"""
import ast
import re
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.models.usuario import RolUsuario  # noqa: E402
from app.services.avisos_alta_usuario import (  # noqa: E402
    ROLES_QUE_VEN_CREADO_POR,
    mensaje_alumno_creado_por_admin,
    puede_ver_creado_por,
)

EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]")


def test_mensaje_exacto_del_aviso():
    mensaje = mensaje_alumno_creado_por_admin(
        "Admin Uno", "Camila Rojas", "camila.rojas@example.com")
    assert mensaje == (
        "Nuevo alumno creado por Admin Uno: Camila Rojas "
        "(camila.rojas@example.com)")


def test_el_aviso_no_lleva_emojis():
    mensaje = mensaje_alumno_creado_por_admin(
        "Admin Uno", "Camila Rojas", "camila.rojas@example.com")
    assert not EMOJI.search(mensaje), "el texto nuevo va sin emojis"


@pytest.mark.parametrize("rol", ["admin", "administrador", "coach",
                                 "Administrador", " COACH ",
                                 RolUsuario.administrador, RolUsuario.coach])
def test_el_personal_del_box_ve_creado_por(rol):
    assert puede_ver_creado_por(rol) is True


@pytest.mark.parametrize("rol", ["alumno", RolUsuario.alumno, "", None,
                                 "cliente", 123])
def test_un_alumno_o_rol_desconocido_no_ve_creado_por(rol):
    assert puede_ver_creado_por(rol) is False


def test_roles_que_ven_creado_por_son_el_personal_del_box():
    assert set(ROLES_QUE_VEN_CREADO_POR) == {"admin", "administrador", "coach"}


# ── Guardas de fuente: el endpoint usa las reglas en el lugar correcto ───────
def _fuente_usuarios():
    return (BACKEND / "app" / "api" / "v1" / "usuarios.py").read_text(
        encoding="utf-8")


def test_el_alta_guarda_creado_por_con_el_admin_del_token():
    fuente = _fuente_usuarios()
    assert 'creado_por=current_user["usuario_id"],' in fuente


def test_el_aviso_de_alumno_solo_va_en_la_rama_de_alumno():
    """`notificar_admins_del_tenant` tiene que estar DENTRO de `if es_alumno:`."""
    arbol = ast.parse(_fuente_usuarios())
    crear = next(
        (nodo for nodo in ast.walk(arbol)
         if isinstance(nodo, ast.FunctionDef) and nodo.name == "crear_usuario"),
        None,
    )
    assert crear is not None, "no se encontró crear_usuario"
    en_rama_alumno = False
    for nodo in ast.walk(crear):
        if (isinstance(nodo, ast.If)
                and isinstance(nodo.test, ast.Name)
                and nodo.test.id == "es_alumno"):
            for sub in ast.walk(nodo):
                if (isinstance(sub, ast.Call)
                        and isinstance(sub.func, ast.Name)
                        and sub.func.id == "notificar_admins_del_tenant"):
                    en_rama_alumno = True
    assert en_rama_alumno, (
        "el aviso de la campana debe dispararse solo cuando el rol creado es alumno")


def test_el_aviso_usa_el_tipo_alumno_nuevo_y_el_mensaje_puro():
    fuente = _fuente_usuarios()
    assert '"alumno_nuevo"' in fuente
    assert "mensaje_alumno_creado_por_admin(" in fuente


def test_el_get_guarda_creado_por_nombre_con_la_regla_de_rol():
    fuente = _fuente_usuarios()
    assert "puede_ver_creado_por(current_user.get(\"rol\"))" in fuente
    assert "respuesta.creado_por_nombre = " in fuente
