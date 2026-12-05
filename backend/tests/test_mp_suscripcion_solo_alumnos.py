"""El cobro automático (preapproval) sólo lo puede iniciar un ALUMNO (hallazgo #29).

`POST /pagos/suscripcion` abre un `preapproval` a nombre del usuario del token:
una tarjeta, un `payer_email` y un cargo MENSUAL. El staff (coach/admin) pasa
`require_full_access` (es su guard de secciones pagas), así que sin este control
un coach podía iniciar el cobro recurrente de otra persona. Ahora:

  * `admin` / `administrador` / `coach` ⇒ **403** y no se toca la base ni MP;
  * `alumno` ⇒ pasa la guarda y el que decide es el servicio (con la bandera
    `MP_SUSCRIPCION_RECURRENTE_HABILITADA` apagada responde 503, sin base).

Sin base y sin red: `require_full_access` y `get_db` se sustituyen y la sesión es
una trampa (`_DbProhibida`) que falla si alguien la toca antes de la guarda.

Correr (aislado, sin servidor ni suite completa):
    cd backend && py -3.12 -m pytest tests/test_mp_suscripcion_solo_alumnos.py -q --noconftest
"""
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import pagos as api_pagos              # noqa: E402
from app.core.config import settings                    # noqa: E402
from app.core.dependencies import require_full_access    # noqa: E402
from app.core.rate_limit import limiter                  # noqa: E402
from app.db.database import get_db                       # noqa: E402
from app.models.usuario import RolUsuario                # noqa: E402
from app.services import suscripciones_mp                # noqa: E402

TOKEN_USUARIO = {
    "usuario_id": 2,
    "tenant_id": 1,
    "correo": "alguien@test.com",
    "nombre": "Alguien",
    "activo": True,
    "estado": "activo",
}


class _DbProhibida:
    """Sesión trampa: el 403 tiene que salir ANTES de cualquier consulta."""

    def __getattr__(self, nombre):
        raise AssertionError(
            f"la base se tocó ({nombre}) antes de validar el rol para el cobro "
            "automático")


def _cliente(rol):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    usuario = dict(TOKEN_USUARIO, rol=rol)
    app = FastAPI()
    app.state.limiter = limiter
    app.include_router(api_pagos.router, prefix="/api/v1/pagos")
    app.dependency_overrides[require_full_access] = lambda: usuario
    app.dependency_overrides[get_db] = lambda: _DbProhibida()
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def _cuota_limpia(monkeypatch):
    """La ruta es LIMIT_CRITICO (30/min) y todos los casos usan la misma IP."""
    limiter.reset()
    # La bandera del cobro automático arranca APAGADA en este archivo: el alumno
    # tiene que llegar al servicio y recibir SU 503 (no un 403 de rol).
    monkeypatch.setattr(settings, "MP_SUSCRIPCION_RECURRENTE_HABILITADA", False)
    yield
    limiter.reset()


@pytest.mark.parametrize("rol", ["admin", "administrador", "coach",
                                 RolUsuario.administrador, RolUsuario.coach])
def test_el_staff_recibe_403(rol):
    respuesta = _cliente(rol).post("/api/v1/pagos/suscripcion",
                                   json={"plan_id": 1})

    assert respuesta.status_code == 403, respuesta.text
    assert respuesta.json()["detail"] == api_pagos.MENSAJE_SOLO_ALUMNOS


def test_sin_rol_tambien_se_rechaza():
    respuesta = _cliente(None).post("/api/v1/pagos/suscripcion",
                                    json={"plan_id": 1})

    assert respuesta.status_code == 403
    assert respuesta.json()["detail"] == api_pagos.MENSAJE_SOLO_ALUMNOS


def test_el_alumno_pasa_la_guarda():
    """Pasa el control de rol y el servicio corta por la bandera (503), sin base."""
    respuesta = _cliente(RolUsuario.alumno).post("/api/v1/pagos/suscripcion",
                                                 json={"plan_id": 1})

    assert respuesta.status_code == 503, respuesta.text
    assert respuesta.json()["detail"] == suscripciones_mp.MENSAJE_RECURRENTE_APAGADA


def test_alumno_como_string_tambien_pasa():
    respuesta = _cliente("alumno").post("/api/v1/pagos/suscripcion",
                                        json={"plan_id": 1})

    assert respuesta.status_code == 503, respuesta.text
    assert respuesta.json()["detail"] == suscripciones_mp.MENSAJE_RECURRENTE_APAGADA


@pytest.mark.parametrize("valor,esperado", [
    (RolUsuario.alumno, "alumno"),
    ("alumno", "alumno"),
    (RolUsuario.administrador, "administrador"),
    ("  COACH  ", "coach"),
    (None, ""),
])
def test_normalizacion_del_rol(valor, esperado):
    assert api_pagos._rol_de({"rol": valor}) == esperado
