"""JWT HS256 de `app/core/security.py` — AISLADO (sin BD ni red).

Fija lo que la subida de `python-jose` (3.3.0 -> 3.5.0) NO puede romper en el login:
  * `create_access_token` + `verify_token` hacen el round-trip y conservan el payload;
  * el algoritmo es HS256 (lo que lee `jwt.decode`);
  * un token con la FIRMA alterada o firmado con OTRO secreto se rechaza (`None`);
  * un token EXPIRADO se rechaza (`None`);
  * `access_token_exp_seconds` devuelve el TTL restante, y el default si el token no se puede leer.

Usa las funciones REALES de `app.core.security`; no levanta la app ni consulta la base.

Correr:
    cd backend && py -3.12 -m pytest tests/test_security_jwt_unit.py --noconftest -q
"""
import os
import secrets
import sys
from datetime import timedelta
from pathlib import Path

from jose import jwt

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

# `app.core.security` exige JWT_SECRET_KEY al importarse; se genera una sola si el entorno no la dio
# (mismo patrón que `test_health_head_unit.py`).
os.environ.setdefault("JWT_SECRET_KEY", secrets.token_hex(32))

from app.core import security                                         # noqa: E402

DATOS = {"usuario_id": 4242, "tenant_id": 1, "rol": "alumno", "correo": "alumno@test.local"}


def test_roundtrip_hs256_conserva_el_payload():
    """`create_access_token` -> `verify_token` con el algoritmo real (HS256) y el `exp` puesto."""
    token = security.create_access_token(DATOS)

    assert len(token.split(".")) == 3
    assert jwt.get_unverified_header(token)["alg"] == "HS256"

    payload = security.verify_token(token)

    assert payload is not None
    for clave, valor in DATOS.items():
        assert payload[clave] == valor
    assert "exp" in payload


def test_un_token_con_la_firma_alterada_se_rechaza():
    """Cambiar un carácter de la firma invalida el token: `verify_token` devuelve `None`."""
    token = security.create_access_token(DATOS)
    cabecera, cuerpo, firma = token.split(".")
    alterada = ("A" if firma[0] != "A" else "B") + firma[1:]

    assert security.verify_token(f"{cabecera}.{cuerpo}.{alterada}") is None
    assert security.verify_token("no-es-un-jwt") is None
    assert security.verify_token("") is None


def test_un_token_firmado_con_otro_secreto_se_rechaza():
    """Firmar con otro secreto NO entra: se rechaza (es lo que protege al login)."""
    ajeno = jwt.encode(DATOS, "otro-secreto-cualquiera", algorithm="HS256")

    assert security.verify_token(ajeno) is None


def test_un_token_expirado_se_rechaza():
    """Un `exp` en el pasado deja de servir: `verify_token` devuelve `None`."""
    vencido = security.create_access_token(DATOS, expires_delta=timedelta(seconds=-5))

    assert security.verify_token(vencido) is None


def test_access_token_exp_seconds_devuelve_el_ttl_restante_y_el_default_si_no_se_puede_leer():
    """La cookie dura lo mismo que el JWT; un token ilegible cae al TTL por defecto."""
    vigente = security.create_access_token(DATOS, expires_delta=timedelta(minutes=5))

    segundos = security.access_token_exp_seconds(vigente)
    assert 0 < segundos <= 5 * 60

    default = security.ACCESS_TOKEN_EXPIRE_MINUTES * 60
    assert security.access_token_exp_seconds("no-es-un-jwt") == default


def test_el_algoritmo_es_hs256_y_el_secreto_no_esta_vacio():
    """Guardas mínimas del módulo: HS256 (no `none`/RS) y un secreto presente."""
    assert security.ALGORITHM == "HS256"
    assert isinstance(security.SECRET_KEY, str) and security.SECRET_KEY
