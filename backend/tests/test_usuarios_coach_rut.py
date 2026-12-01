"""Alta de COACH: exige RUT real (misma regla que el alta de alumno) — AISLADO.

Contexto: el formulario de Coaches generaba un RUT falso `TEMP-1234567` para no
pedir el dato. Ahora el alta de coach exige el RUT real y valida su formato con
`app.utils.rut.validar_rut`, el MISMO módulo que usa el alta de alumno
(`api/v1/alumnos.py`); cualquier RUT que empiece con `TEMP-` se rechaza aunque
pudiera pasar el largo mínimo del schema.

SIN BD y SIN red: app mínima con el router REAL, `get_db` falsa (falla si algo
la consulta) y `get_current_admin` overrideado — mismo patrón que
`test_migracion_activacion_envio.py` / `test_activar_plan_manual.py`. El rechazo
ocurre por validación (Pydantic) o antes de la primera consulta, así que la
sesión nunca se usa.

Cubre:
  * POST de coach SIN RUT -> 422 (el campo es obligatorio);
  * POST de coach con RUT `TEMP-...` -> 422 con el mensaje explícito.

    cd backend && py -3.12 -m pytest tests/test_usuarios_coach_rut.py -q --noconftest
"""
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import usuarios as api_usuarios  # noqa: E402
from app.core.dependencies import get_current_admin, get_db  # noqa: E402
from app.core.rate_limit import limiter  # noqa: E402

RUTA = "/api/v1/usuarios/"
TENANT = 1


class _SesionQueNoSeUsa:
    """El rechazo ocurre ANTES de consultar: si alguien toca la BD, el test falla."""

    def query(self, *args, **kwargs):
        raise AssertionError(
            "la validación del RUT del coach debe rechazar antes de consultar la BD")


def _cliente():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.state.limiter = limiter
    app.include_router(api_usuarios.router, prefix="/api/v1/usuarios")
    app.dependency_overrides[get_db] = lambda: _SesionQueNoSeUsa()
    app.dependency_overrides[get_current_admin] = lambda: {
        "usuario_id": 7, "tenant_id": TENANT, "rol": "administrador"}
    return TestClient(app, raise_server_exceptions=False)


def _payload_coach(**extra):
    datos = {
        "tenant_id": TENANT,
        "nombre": "Coach RUT Prueba",
        "correo": "coach.rut.prueba@example.com",
        "password": "Provisoria123",
        "rol": "coach",
    }
    datos.update(extra)
    return datos


def test_alta_de_coach_sin_rut_responde_422():
    r = _cliente().post(RUTA, json=_payload_coach())

    assert r.status_code == 422, r.text
    errores = r.json()["detail"]
    assert any(e.get("loc", [])[-1:] == ["rut"] for e in errores), errores


def test_alta_de_coach_con_rut_temporal_responde_422():
    r = _cliente().post(RUTA, json=_payload_coach(rut="TEMP-1234567"))

    assert r.status_code == 422, r.text
    assert "TEMP-" in r.text
    assert "RUT real" in r.text
