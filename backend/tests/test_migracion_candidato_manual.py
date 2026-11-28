"""Alta MANUAL en el padrón de migración (`POST /migracion-boxmagic/activacion`).

Cubre SIN BD ni red (app mínima con el router REAL, `get_db` falsa y dependencias
overrideadas): creación ok, normalización, 409 duplicado, 409 cuenta real,
422 correo inválido / nombre vacío y 403 no-admin.

    cd backend && py -3.12 -m pytest tests/test_migracion_candidato_manual.py -q --noconftest
"""
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import migracion_boxmagic  # noqa: E402
from app.core.dependencies import (  # noqa: E402
    get_current_admin, get_current_user, get_db,
)
from app.models.candidato_boxmagic import CandidatoBoxmagic  # noqa: E402
from app.models.usuario import Usuario  # noqa: E402

TENANT = 1
ADMIN_ID = 7
RUTA = "/api/v1/migracion-boxmagic"


class _Candidato:
    def __init__(self, id_, nombre, correo, grupo="activacion", tenant_id=TENANT):
        self.id = id_
        self.tenant_id = tenant_id
        self.nombre = nombre
        self.correo = correo
        self.grupo = grupo
        self.estado_boxmagic = "Activo"
        self.origen = "boxmagic"


class _Usuario:
    def __init__(self, id_, correo, tenant_id=TENANT):
        self.id = id_
        self.tenant_id = tenant_id
        self.correo = correo


class _Consulta:
    def __init__(self, filas=None):
        self._filas = list(filas or [])

    def filter(self, *criterios):
        return self

    def order_by(self, *criterios):
        return self

    def all(self):
        return self._filas

    def first(self):
        return self._filas[0] if self._filas else None


class _SesionFalsa:
    """Devuelve lo que el test le da; el filtrado real se prueba en integración."""

    def __init__(self, candidatos=None, usuarios=None):
        self._candidatos = candidatos or []
        self._usuarios = usuarios or []
        self.agregados = []
        self.commits = 0
        self.rollbacks = 0

    def query(self, *modelos):
        primero = modelos[0] if modelos else None
        if primero is CandidatoBoxmagic:
            return _Consulta(self._candidatos)
        if primero is Usuario:
            return _Consulta(self._usuarios)
        return _Consulta([])

    def add(self, obj):
        self.agregados.append(obj)

    def commit(self):
        self.commits += 1

    def refresh(self, obj):
        if getattr(obj, "id", None) is None:
            obj.id = 9001

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        pass


async def _admin_falso():
    return {"usuario_id": ADMIN_ID, "tenant_id": TENANT, "rol": "admin"}


def _cliente(sesion, rol="admin"):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(migracion_boxmagic.router, prefix=RUTA)
    app.dependency_overrides[get_db] = lambda: sesion
    if rol == "admin":
        app.dependency_overrides[get_current_admin] = _admin_falso
    else:
        async def _no_admin():
            return {"usuario_id": 1, "tenant_id": TENANT, "rol": rol}
        app.dependency_overrides[get_current_user] = _no_admin
    return TestClient(app)


def test_crea_candidato_manual_ok():
    sesion = _SesionFalsa()
    r = _cliente(sesion).post(
        f"{RUTA}/activacion",
        json={"nombre": "  Paulina   Thareau ", "correo": " Paulinanaranjo58@GMAIL.com "},
    )

    assert r.status_code == 201, r.text
    assert r.json() == {
        "candidato_id": 9001,
        "nombre": "Paulina Thareau",
        "correo": "paulinanaranjo58@gmail.com",
        "origen": "manual",
        "estado_boxmagic": "Activo",
        "etapa": "sin_invitar",
    }
    creado = sesion.agregados[0]
    assert creado.nombre == "Paulina Thareau"
    assert creado.correo == "paulinanaranjo58@gmail.com"
    assert creado.origen == "manual"
    assert creado.grupo == "activacion"
    assert creado.estado_boxmagic == "Activo"
    assert creado.tenant_id == TENANT
    assert sesion.commits == 1


def test_correo_duplicado_409_no_duplica():
    existente = _Candidato(55, "Paulina Thareau", "paulinanaranjo58@gmail.com")
    sesion = _SesionFalsa(candidatos=[existente])

    r = _cliente(sesion).post(
        f"{RUTA}/activacion",
        json={"nombre": "Otra Persona", "correo": "PAULINANARANJO58@GMAIL.COM"},
    )

    assert r.status_code == 409, r.text
    assert "ya está en el padrón" in r.json()["detail"]
    assert "Paulina Thareau" in r.json()["detail"]
    assert sesion.agregados == []
    assert sesion.commits == 0


def test_correo_de_cuenta_real_409_no_crea():
    sesion = _SesionFalsa(usuarios=[_Usuario(9, "paulinanaranjo58@gmail.com")])

    r = _cliente(sesion).post(
        f"{RUTA}/activacion",
        json={"nombre": "Paulina Thareau", "correo": "paulinanaranjo58@gmail.com"},
    )

    assert r.status_code == 409, r.text
    assert "cuenta de usuario" in r.json()["detail"]
    assert sesion.agregados == []
    assert sesion.commits == 0


def test_correo_invalido_422():
    sesion = _SesionFalsa()
    r = _cliente(sesion).post(
        f"{RUTA}/activacion",
        json={"nombre": "Paulina Thareau", "correo": "paulinanaranjo58"},
    )

    assert r.status_code == 422, r.text
    assert sesion.agregados == []


def test_nombre_vacio_422():
    sesion = _SesionFalsa()
    r = _cliente(sesion).post(
        f"{RUTA}/activacion",
        json={"nombre": "   ", "correo": "alguien@test.com"},
    )

    assert r.status_code == 422, r.text
    assert sesion.agregados == []


def test_no_admin_403():
    sesion = _SesionFalsa()
    r = _cliente(sesion, rol="alumno").post(
        f"{RUTA}/activacion",
        json={"nombre": "Paulina Thareau", "correo": "paulinanaranjo58@gmail.com"},
    )

    assert r.status_code == 403, r.text
    assert sesion.agregados == []

