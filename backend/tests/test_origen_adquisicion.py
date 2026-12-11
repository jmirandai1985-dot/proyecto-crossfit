"""Reglas PURAS del origen de adquisición — AISLADO (sin BD ni servidor).

Prueba `app/services/origen_adquisicion.py`:
  * lista blanca de `?origen` (instagram/facebook/directo);
  * regex + minúsculas de `campana` (se ignora si no cumple);
  * prioridad del origen (invitación > código > ?origen > directo);
  * canal_entrada vs origen (Instagram + código => origen 'referido', canal 'instagram');
  * el limitador por IP (anti adivinar) y el mensaje NEUTRO.

    cd backend && py -3.12 -m pytest tests/test_origen_adquisicion.py -q --noconftest
"""
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services import origen_adquisicion as oa  # noqa: E402


def test_origen_param_lista_blanca():
    assert oa.normalizar_origen_param("Instagram") == "instagram"
    assert oa.normalizar_origen_param("  facebook ") == "facebook"
    assert oa.normalizar_origen_param("tiktok") is None
    assert oa.normalizar_origen_param("") is None
    assert oa.normalizar_origen_param(None) is None


def test_campana_regex_y_minusculas():
    assert oa.normalizar_campana("Promo-Diciembre") == "promo-diciembre"
    assert oa.normalizar_campana(" promo_2026 ") == "promo_2026"
    assert oa.normalizar_campana("con espacio") is None      # espacio no permitido
    assert oa.normalizar_campana("con!signo") is None        # símbolo no permitido
    assert oa.normalizar_campana("") is None
    assert oa.normalizar_campana("a" * 60) == "a" * 60
    assert oa.normalizar_campana("a" * 61) is None           # > 60


@pytest.mark.parametrize("invitacion,codigo,origen_param,esperado", [
    (True, False, None, "referido"),          # invitación gana
    (True, True, "instagram", "referido"),    # invitación gana al código
    (False, True, None, "referido"),          # código válido
    (False, True, "facebook", "referido"),    # código gana a ?origen
    (False, False, "instagram", "instagram"),  # ?origen de la lista blanca
    (False, False, "facebook", "facebook"),
    (False, False, None, "directo"),
])
def test_resolver_origen_prioridad(invitacion, codigo, origen_param, esperado):
    assert oa.resolver_origen(
        hay_invitacion=invitacion, aplico_codigo=codigo,
        origen_param=origen_param) == esperado


def test_canal_entrada_lista_blanca():
    assert oa.resolver_canal_entrada("instagram") == "instagram"
    assert oa.resolver_canal_entrada("facebook") == "facebook"
    assert oa.resolver_canal_entrada(None) == "directo"
    assert oa.resolver_canal_entrada("tiktok") == "directo"


def test_canal_vs_origen_instagram_con_codigo():
    """Llegó por Instagram Y usó código: origen='referido', canal_entrada='instagram'."""
    param = oa.normalizar_origen_param("instagram")
    assert oa.resolver_origen(
        hay_invitacion=False, aplico_codigo=True, origen_param=param) == "referido"
    assert oa.resolver_canal_entrada(param) == "instagram"


def test_limitador_ip_bloquea_y_expira():
    lim = oa.LimitadorIP(maximo=3, ventana_segundos=60)
    assert lim.permitir("1.1.1.1", ahora=0) is True
    assert lim.permitir("1.1.1.1", ahora=10) is True
    assert lim.permitir("1.1.1.1", ahora=20) is True
    assert lim.permitir("1.1.1.1", ahora=25) is False   # 4º dentro de la ventana -> 429
    assert lim.permitir("2.2.2.2", ahora=25) is True    # otra IP no se ve afectada
    assert lim.permitir("1.1.1.1", ahora=120) is True   # la ventana vieja expiró


def test_mensaje_neutro_no_revela():
    assert "No pudimos aplicar" in oa.MENSAJE_CODIGO_NO_APLICADO
    # No debe nombrar existencia, tenant ni motivo.
    bajo = oa.MENSAJE_CODIGO_NO_APLICADO.lower()
    for palabra in ("existe", "box", "tenant", "inactivo", "propio"):
        assert palabra not in bajo
