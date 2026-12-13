"""`/health` acepta HEAD además de GET (UptimeRobot usa HEAD y antes daba 405).

El monitor gratis de UptimeRobot chequea con HEAD: con sólo `@app.get("/health")`
FastAPI respondía 405 Method Not Allowed y el monitor marcaba Down aunque la app
estuviera sana. La ruta ahora se declara con `api_route(..., methods=["GET",
"HEAD"])`; el cuerpo y el JSON de GET no cambian.

Se usa TestClient SIN el context manager: no corre el lifespan (no arranca el
scheduler) y `/health` es liveness puro, así que no toca la BD.

    cd backend && py -3.12 -m pytest tests/test_health_head_unit.py --noconftest -q
"""
import os
import secrets
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

# `app.main` importa `app.core.security`, que exige JWT_SECRET_KEY desde el
# entorno y .env/.env.test no la traen. Se genera una sólo si el entorno no la
# dio (no se pisa la de una ventana de integración).
os.environ.setdefault("JWT_SECRET_KEY", secrets.token_hex(32))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


def _cliente():
    """TestClient sin `with`: NO corre el lifespan ni arranca el scheduler."""
    return TestClient(app)


def test_la_ruta_declara_get_y_head():
    ruta = next(r for r in app.routes if getattr(r, "path", None) == "/health")
    assert {"GET", "HEAD"} <= set(ruta.methods)


def test_head_health_responde_200_sin_cuerpo():
    respuesta = _cliente().head("/health")
    assert respuesta.status_code == 200
    assert respuesta.content == b""


def test_get_health_sigue_200_y_con_el_mismo_json():
    respuesta = _cliente().get("/health")
    assert respuesta.status_code == 200
    datos = respuesta.json()
    assert datos["status"] == "healthy"
    assert datos["database"] == "not_checked"
