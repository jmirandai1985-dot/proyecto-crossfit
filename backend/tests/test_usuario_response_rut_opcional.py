"""UsuarioResponse acepta rut NULL; el alta (UsuarioCreate) sigue exigiendo RUT — AISLADO.

Contexto: los alumnos que activan su cuenta desde el link de migración BoxMagic
(`POST /api/v1/migracion-boxmagic/activacion/completar`, con `rut` opcional)
quedan con `usuarios.rut = NULL` (migración 091). `GET /api/v1/usuarios/{id}`
(usado por la ficha del admin) declara `response_model=UsuarioResponse`, que
heredaba de `UsuarioBase` el campo obligatorio `rut: str`; al serializar un
alumno sin RUT, FastAPI reventaba con ResponseValidationError (500).

La decisión de negocio es que el RUT siga siendo OPCIONAL al activar la cuenta
durante la migración, así que se relaja SÓLO la RESPUESTA (`UsuarioResponse`).
El alta de usuarios desde el panel (`UsuarioCreate`) sigue rechazando el RUT
vacío: no se toca `UsuarioBase`.

SIN BD y SIN red: sólo se construyen schemas Pydantic.

    cd backend && py -3.12 -m pytest tests/test_usuario_response_rut_opcional.py -q --noconftest
"""
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.models.usuario import RolUsuario  # noqa: E402
from app.schemas.usuario import UsuarioCreate, UsuarioResponse  # noqa: E402

AHORA = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)


def _base_response(**overrides):
    datos = dict(
        id=7,
        tenant_id=1,
        rut=None,
        nombre="Ana Pérez",
        correo="ana@example.com",
        telefono=None,
        rol=RolUsuario.alumno,
        activo=True,
        estado="activo",
        created_at=AHORA,
    )
    datos.update(overrides)
    return datos


def test_usuario_response_acepta_rut_none():
    resp = UsuarioResponse(**_base_response(rut=None))
    assert resp.rut is None
    assert resp.model_dump()["rut"] is None


def test_usuario_response_serializa_orm_con_rut_none():
    """El caso real: `from_attributes=True` sobre un Usuario con rut NULL."""
    orm = SimpleNamespace(
        id=7, tenant_id=1, rut=None, nombre="Alumno Migrado",
        correo="migrado@example.com", telefono=None, rol=RolUsuario.alumno,
        activo=True, estado="activo", peso_kg=None, estatura_cm=None,
        genero=None, fecha_nacimiento=None, acepta_tyc_en=None,
        acepta_tyc_version=None, acepta_salud_en=None,
        acepta_salud_version=None, created_at=AHORA,
    )
    resp = UsuarioResponse.model_validate(orm)
    assert resp.rut is None
    assert resp.nombre == "Alumno Migrado"


def test_usuario_response_acepta_rut_valido():
    resp = UsuarioResponse(**_base_response(rut="12345678-5"))
    assert resp.rut == "12345678-5"


def test_rut_no_es_requerido_en_el_schema_de_respuesta():
    schema = UsuarioResponse.model_json_schema()
    assert "rut" in schema["properties"]
    assert "rut" not in schema.get("required", [])


def test_usuario_create_sigue_rechazando_rut_vacio():
    for rut_invalido in ("", None, "123"):
        with pytest.raises(ValidationError):
            UsuarioCreate(
                tenant_id=1,
                rut=rut_invalido,
                nombre="Nuevo Alumno",
                correo="nuevo@example.com",
            )


def test_usuario_create_acepta_rut_valido():
    creado = UsuarioCreate(
        tenant_id=1,
        rut="12345678-5",
        nombre="Nuevo Alumno",
        correo="nuevo@example.com",
    )
    assert creado.rut == "12345678-5"
