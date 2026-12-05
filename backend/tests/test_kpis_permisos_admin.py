"""KPI, dashboard y segmentación son EXCLUSIVOS de administradores.

Qué fija este archivo (sin base de datos):
  A. Cada endpoint GET de `/kpis`, `/dashboard` y `/segmentacion` que expone datos
     del box responde **403** a un alumno y a un coach.
  B. Un administrador NO recibe 403: la request atraviesa la guarda de rol y llega
     a pedir la sesión (se detecta con un centinela, ver `_centinela_db`).
  C. En los 5 endpoints del BI, `get_current_admin` se resuelve **ANTES** de
     `require_bi_desbloqueada`: un alumno recibe 403, nunca 423.
  D. Contrato estructural: las rutas GET declaran `get_current_admin`, así nadie
     puede volver a abrirlas por descuido.

NO se abre ninguna conexión: `get_db` se reemplaza por `_centinela_db`, que levanta
418 — el código de "llegué al handler sin haber tocado la base".

Correr desde `backend/`:
    py -3.12 -m pytest tests/test_kpis_permisos_admin.py -q --noconftest
"""
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

import pytest  # noqa: E402
from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.api.v1 import dashboard as dashboard_api  # noqa: E402
from app.api.v1 import kpis as kpis_api  # noqa: E402
from app.api.v1 import segmentacion as segmentacion_api  # noqa: E402
from app.core.dependencies import get_current_admin, get_current_user  # noqa: E402
from app.db.database import get_db  # noqa: E402

ALUMNO = {"usuario_id": 2, "tenant_id": 1, "rol": "alumno", "nombre": "Alumno"}
COACH = {"usuario_id": 3, "tenant_id": 1, "rol": "coach", "nombre": "Coach"}
ADMIN = {"usuario_id": 1, "tenant_id": 1, "rol": "administrador", "nombre": "Admin"}

# Los GET que exponen datos del box (todos tienen que exigir admin).
ENDPOINTS = [
    "/api/v1/kpis/diario",
    "/api/v1/kpis/mensual?year=2026&month=11",
    "/api/v1/kpis/mensual/periodos",
    "/api/v1/kpis/mes-en-curso",
    "/api/v1/kpis/churn",
    "/api/v1/kpis/estacionalidad",
    "/api/v1/kpis/forecast",
    "/api/v1/kpis/financiero",
    "/api/v1/kpis/bloques-horarios",
    "/api/v1/kpis/cohortes",
    "/api/v1/dashboard/1/ocupacion-hoy",
    "/api/v1/segmentacion",
]

# Los 5 que además tienen la ventana de BI (423 cuando está bloqueada).
BI = ("/estacionalidad", "/forecast", "/financiero", "/bloques-horarios", "/cohortes")


def _centinela_db():
    """La sesión nunca se pide: si alguien la pide, ya pasó la guarda de rol."""
    raise HTTPException(status_code=418, detail="llegó al handler (pasó la guarda de rol)")


def _cliente(usuario: dict) -> TestClient:
    """App mínima con los 3 routers, montados igual que `app/main.py`."""
    app = FastAPI()
    app.include_router(kpis_api.router)
    app.include_router(dashboard_api.router, prefix="/api/v1/dashboard")
    app.include_router(segmentacion_api.router)
    app.dependency_overrides[get_current_user] = lambda: usuario
    app.dependency_overrides[get_db] = _centinela_db
    return TestClient(app)


# ── A. Alumno y coach: 403 en TODOS ─────────────────────────────────────────
@pytest.mark.parametrize("camino", ENDPOINTS)
def test_un_alumno_recibe_403(camino):
    respuesta = _cliente(ALUMNO).get(camino)
    assert respuesta.status_code == 403, (camino, respuesta.status_code, respuesta.text)
    assert "administrador" in respuesta.json()["detail"]


@pytest.mark.parametrize("camino", ENDPOINTS)
def test_un_coach_recibe_403(camino):
    respuesta = _cliente(COACH).get(camino)
    assert respuesta.status_code == 403, (camino, respuesta.status_code, respuesta.text)


# ── B. Admin: la guarda de rol lo deja pasar ────────────────────────────────
@pytest.mark.parametrize("camino", ENDPOINTS)
def test_un_admin_pasa_la_guarda_de_rol(camino):
    """418 = el centinela: pasó el rol y la request siguió hasta pedir la sesión."""
    respuesta = _cliente(ADMIN).get(camino)
    assert respuesta.status_code == 418, (camino, respuesta.status_code, respuesta.text)


# ── C. En el BI, el rol se valida ANTES de la ventana de 6 meses ────────────
@pytest.mark.parametrize("ruta", BI)
def test_en_el_bi_el_rol_gana_sobre_el_423(ruta):
    """Un alumno recibe 403 (rol), no 423 (BI bloqueada): son guardas distintas."""
    respuesta = _cliente(ALUMNO).get(f"/api/v1/kpis{ruta}")
    assert respuesta.status_code == 403, respuesta.text


def test_el_orden_de_las_dependencias_es_rol_primero():
    """Contrato explícito: `get_current_admin` antes que `require_bi_desbloqueada`."""
    for ruta in BI:
        ruta_obj = next(r for r in kpis_api.router.routes
                        if getattr(r, "path", "").endswith(ruta))
        llamadas = [d.call for d in ruta_obj.dependant.dependencies]
        assert get_current_admin in llamadas, f"{ruta}: falta get_current_admin"
        bi = next(c for c in llamadas
                  if getattr(c, "__name__", "") == "require_bi_desbloqueada")
        assert llamadas.index(get_current_admin) < llamadas.index(bi), (
            f"{ruta}: get_current_admin tiene que resolverse antes del BI")


# ── D. Contrato estructural de las rutas GET ────────────────────────────────
def test_las_rutas_get_declaran_get_current_admin():
    rutas = [r for r in kpis_api.router.routes if getattr(r, "methods", None)]
    rutas += [r for r in dashboard_api.router.routes if getattr(r, "methods", None)]
    rutas += [r for r in segmentacion_api.router.routes if getattr(r, "methods", None)]
    sin_admin = []
    for ruta in rutas:
        if "GET" not in (ruta.methods or set()):
            continue          # el POST /reentrenar va por X-N8N-API-Key a propósito
        llamadas = [d.call for d in ruta.dependant.dependencies]
        if get_current_admin not in llamadas:
            sin_admin.append(ruta.path)
    assert not sin_admin, f"GET sin get_current_admin: {sin_admin}"


def test_get_current_admin_rechaza_alumno_y_coach_y_acepta_admin():
    import asyncio

    for usuario in (ALUMNO, COACH):
        with pytest.raises(HTTPException) as error:
            asyncio.run(get_current_admin(usuario))
        assert error.value.status_code == 403

    for rol in ("admin", "administrador"):
        assert asyncio.run(
            get_current_admin({**ADMIN, "rol": rol}))["rol"] == rol

