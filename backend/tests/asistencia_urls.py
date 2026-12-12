"""URLs de los tests de integración de Asistencia (sin red, importable por unitarios).

`tests/conftest.py` define `BASE` con `/api/v1` incluido. Los tests que armaban
`f"{BASE}/api/v1/..."` producían `/api/v1/api/v1/...` y un 404. `url_test()` normaliza
SIEMPRE el path: acepta con o sin `/api/v1` y con o sin slash inicial, y devuelve una
sola vez el prefijo.
"""
import os

BASE_DEFECTO = "http://localhost:8000/api/v1"


def base_test(base=None):
    return (base or os.getenv("BOX_TEST_BASE") or BASE_DEFECTO).rstrip("/")


def url_test(path, base=None):
    """URL absoluta de la API de prueba sin duplicar `/api/v1`."""
    raiz = base_test(base)
    limpio = str(path or "").strip().lstrip("/")
    # Si el path ya trae el prefijo (error histórico), se saca UNA vez.
    for prefijo in ("api/v1/", "api/v1"):
        if limpio == prefijo.rstrip("/") or limpio.startswith(prefijo):
            limpio = limpio[len(prefijo):].lstrip("/")
            break
    return f"{raiz}/{limpio}" if limpio else raiz


def tiene_doble_api_v1(url):
    return "/api/v1/api/v1" in str(url)
