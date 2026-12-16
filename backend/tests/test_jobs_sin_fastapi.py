"""Los módulos de Cron Jobs importan SIN fastapi/starlette/uvicorn.

POR QUÉ EXISTE
--------------
`backend/Dockerfile.jobs` NO instala fastapi a propósito (ningún job de los crons
lo necesita) y su smoke test importa cada módulo de `maintenance.jobs.JOBS`. Un
import de `app.utils.db_commit` a nivel de módulo en un servicio alcanzable desde
un cron arrastra `fastapi` y el BUILD falla con "No module named 'fastapi'"
(pasó con `planes_extendidos_service` en el commit b123d65a).

QUÉ FIJA
--------
En un subproceso con `fastapi`, `starlette` y `uvicorn` bloqueados
(`sys.modules[nombre] = None`), `from maintenance.jobs import JOBS` y el import de
CADA `job.module` tienen que funcionar y exponer `main()`. Si alguien vuelve a
meter uno de esos imports a nivel de módulo en el camino de un job, este test
falla antes de que lo haga el build de Render.

SIN BD y SIN red:
    cd backend && ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest \
        tests/test_jobs_sin_fastapi.py -q --noconftest
"""
import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]

# Se ejecuta en un intérprete LIMPIO: los módulos ya importados en este proceso
# (pytest/conftest/app) no contaminan la prueba del bloqueo.
_SCRIPT = """
import importlib
import sys

for nombre in ("fastapi", "starlette", "uvicorn"):
    sys.modules[nombre] = None

try:
    import fastapi  # noqa: F401
except ImportError:
    pass
else:
    raise SystemExit("el bloqueo de fastapi no funciono")

from maintenance.jobs import JOBS

fallos = []
for job in JOBS:
    try:
        modulo = importlib.import_module(job.module)
    except Exception as error:
        fallos.append(f"{job.module}: {type(error).__name__}: {error}")
        continue
    if not callable(getattr(modulo, "main", None)):
        fallos.append(f"{job.module}: sin main()")

if fallos:
    raise SystemExit("Jobs de cron que no importan sin fastapi:\\n" + "\\n".join(fallos))
print(f"OK: {len(JOBS)} jobs importados sin fastapi/starlette/uvicorn")
"""


def test_los_jobs_importan_sin_fastapi_starlette_ni_uvicorn():
    """Cada módulo de `JOBS` importa con fastapi/starlette/uvicorn bloqueados."""
    entorno = os.environ.copy()
    entorno["ENVIRONMENT"] = "test"
    entorno["EMAIL_MODO"] = "noop"
    # Nunca credenciales reales: el test no conecta a ninguna BD.
    entorno.pop("DATABASE_URL", None)
    entorno.pop("DIRECT_URL", None)
    entorno.setdefault("PYTHONIOENCODING", "utf-8")

    resultado = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        cwd=str(BACKEND),
        env=entorno,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    salida = (resultado.stdout or "") + (resultado.stderr or "")
    assert resultado.returncode == 0, (
        "Algún módulo de maintenance.jobs importa fastapi/starlette/uvicorn a "
        f"nivel de módulo (Dockerfile.jobs no los instala):\n{salida}"
    )
    assert "jobs importados sin fastapi" in salida, salida
