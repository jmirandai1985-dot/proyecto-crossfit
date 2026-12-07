"""Reglas del certificado de estudiante (puras: sin base, sin red, sin MP).

Fija las reglas D (compra) y C (cobro automático) de la especificación:

  D. Último certificado → compra de plan de estudiante:
       aprobado                  → permitida
       pendiente con ≤ 48 h      → permitida
       pendiente con > 48 h      → bloqueada_pendiente_vencida
       rechazado                 → bloqueada_rechazada
       sin certificado (1ª vez)  → permitida_primera_vez
  C. Cobro automático de un plan de estudiante: SÓLO con el certificado aprobado.

Todas las fechas son RELATIVAS (`ahora - timedelta(...)`): nunca fijas.

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_certificado_estudiante_reglas.py -q --noconftest
"""
import inspect
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services import certificado_estudiante as reglas            # noqa: E402

AHORA = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


class _Certificado:
    """Lo mínimo de `SolicitudPlan` que leen las reglas."""

    def __init__(self, estado=None, *, horas=1.0, subido_en=None, created_at=None):
        self.certificado_estado = estado
        self.certificado_subido_en = (
            subido_en if subido_en is not None
            else AHORA - timedelta(hours=horas))
        self.created_at = created_at if created_at is not None else self.certificado_subido_en


# ── Regla D: las cinco combinaciones ───────────────────────────────────────
def test_sin_certificado_es_primera_vez_y_esta_permitida():
    assert reglas.estado_compra_plan_estudiante(None, AHORA) == reglas.PERMITIDA_PRIMERA_VEZ
    assert reglas.esta_bloqueada(reglas.PERMITIDA_PRIMERA_VEZ) is False


def test_certificado_aprobado_permite_comprar():
    certificado = _Certificado(reglas.APROBADO, horas=500)
    assert reglas.estado_compra_plan_estudiante(certificado, AHORA) == reglas.PERMITIDA
    assert reglas.esta_bloqueada(reglas.PERMITIDA) is False


def test_pendiente_de_menos_de_48_horas_permite_comprar():
    certificado = _Certificado(reglas.PENDIENTE, horas=47)
    assert reglas.estado_compra_plan_estudiante(certificado, AHORA) == reglas.PERMITIDA


def test_pendiente_de_mas_de_48_horas_bloquea():
    certificado = _Certificado(reglas.PENDIENTE, horas=49)
    resultado = reglas.estado_compra_plan_estudiante(certificado, AHORA)
    assert resultado == reglas.BLOQUEADA_PENDIENTE_VENCIDA
    assert reglas.esta_bloqueada(resultado) is True
    assert "48 horas" in reglas.mensaje_bloqueo(resultado)


def test_certificado_rechazado_bloquea():
    certificado = _Certificado(reglas.RECHAZADO, horas=1)
    resultado = reglas.estado_compra_plan_estudiante(certificado, AHORA)
    assert resultado == reglas.BLOQUEADA_RECHAZADA
    assert reglas.esta_bloqueada(resultado) is True
    assert "no fue aprobado" in reglas.mensaje_bloqueo(resultado)


# ── Borde de las 48 h (regla G) ────────────────────────────────────────────
def test_exactamente_48_horas_todavia_permite():
    certificado = _Certificado(reglas.PENDIENTE, horas=48)
    assert reglas.horas_desde_subida(certificado, AHORA) == pytest.approx(48.0)
    assert reglas.estado_compra_plan_estudiante(certificado, AHORA) == reglas.PERMITIDA


def test_un_minuto_pasadas_las_48_horas_ya_bloquea():
    certificado = _Certificado(reglas.PENDIENTE, horas=48 + 1 / 60)
    assert reglas.estado_compra_plan_estudiante(
        certificado, AHORA) == reglas.BLOQUEADA_PENDIENTE_VENCIDA


# ── Fechas: histórico sin `certificado_subido_en` y sin ninguna fecha ──────
def test_sin_subido_en_usa_created_at():
    created = AHORA - timedelta(hours=10)
    certificado = _Certificado(reglas.PENDIENTE, subido_en=None, created_at=created)
    certificado.certificado_subido_en = None

    assert reglas.horas_desde_subida(certificado, AHORA) == pytest.approx(10.0)
    assert reglas.estado_compra_plan_estudiante(certificado, AHORA) == reglas.PERMITIDA


def test_sin_ninguna_fecha_es_conservador_y_bloquea():
    certificado = _Certificado(reglas.PENDIENTE, subido_en=None, created_at=None)
    certificado.certificado_subido_en = None
    certificado.created_at = None

    assert reglas.pendiente_vencida(certificado, AHORA) is True
    assert reglas.estado_compra_plan_estudiante(
        certificado, AHORA) == reglas.BLOQUEADA_PENDIENTE_VENCIDA


# ── Regla C: cobro automático SOLO con certificado aprobado ────────────────
@pytest.mark.parametrize("estado, esperado", [
    (reglas.APROBADO, True),
    (reglas.PENDIENTE, False),
    (reglas.RECHAZADO, False),
    (None, False),
])
def test_cobro_automatico_solo_con_certificado_aprobado(estado, esperado):
    certificado = _Certificado(estado)
    assert reglas.puede_cobro_automatico_estudiante(certificado) is esperado


def test_sin_certificado_no_hay_cobro_automatico():
    assert reglas.puede_cobro_automatico_estudiante(None) is False


def test_el_pendiente_dentro_del_plazo_permite_comprar_pero_no_el_automatico():
    """La gracia de 48 h es para COMPRAR; el débito automático espera al admin."""
    certificado = _Certificado(reglas.PENDIENTE, horas=2)

    assert reglas.estado_compra_plan_estudiante(certificado, AHORA) == reglas.PERMITIDA
    assert reglas.puede_cobro_automatico_estudiante(certificado) is False


# ── Estado que ve el ADMIN (incluye el "Vencido" derivado) ────────────────
@pytest.mark.parametrize("estado, horas, esperado", [
    (reglas.PENDIENTE, 1, reglas.PENDIENTE),
    (reglas.PENDIENTE, 72, reglas.VISTA_VENCIDO),
    (reglas.APROBADO, 72, reglas.APROBADO),
    (reglas.RECHAZADO, 1, reglas.RECHAZADO),
])
def test_estado_visible_para_el_admin(estado, horas, esperado):
    certificado = _Certificado(estado, horas=horas)
    assert reglas.estado_visible(certificado, AHORA) == esperado


def test_sin_certificado_no_hay_nada_que_revisar():
    assert reglas.estado_visible(None, AHORA) is None


# ── El módulo es PURO ──────────────────────────────────────────────────────
def test_el_modulo_no_habla_con_mp_ni_con_http():
    codigo = inspect.getsource(reglas)
    for prohibido in ("mercadopago", "httpx", "requests", "SessionLocal", "urllib"):
        assert prohibido not in codigo, f"el módulo de reglas no puede usar {prohibido}"


# ── Atajo de UNA consulta que usa la compra (también la transferencia) ─────
class _SesionCertificados:
    """Sesión de mentira: `query(...).filter(...).order_by(...).first()`."""

    def __init__(self, certificado=None):
        self.certificado = certificado

    def query(self, *args, **kwargs):
        return self

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def first(self):
        return self.certificado


class _PlanFalso:
    def __init__(self, requiere):
        self.requiere_certificado_estudiante = requiere


def test_resultado_compra_plan_normal_no_aplica_la_regla():
    """Regla E: un plan que no pide certificado devuelve '' y no bloquea."""
    resultado = reglas.resultado_compra_plan(
        _SesionCertificados(), tenant_id=1, alumno_id=5, plan=_PlanFalso(False))
    assert resultado == ""
    assert reglas.esta_bloqueada(resultado) is False


def test_resultado_compra_plan_sin_certificado_es_primera_vez():
    resultado = reglas.resultado_compra_plan(
        _SesionCertificados(None), tenant_id=1, alumno_id=5, plan=_PlanFalso(True))
    assert resultado == reglas.PERMITIDA_PRIMERA_VEZ


@pytest.mark.parametrize("estado, horas, esperado", [
    (reglas.APROBADO, 500, reglas.PERMITIDA),
    (reglas.PENDIENTE, 10, reglas.PERMITIDA),
    (reglas.PENDIENTE, 72, reglas.BLOQUEADA_PENDIENTE_VENCIDA),
    (reglas.RECHAZADO, 1, reglas.BLOQUEADA_RECHAZADA),
])
def test_resultado_compra_plan_con_certificado(estado, horas, esperado):
    certificado = _Certificado(estado, horas=horas)
    resultado = reglas.resultado_compra_plan(
        _SesionCertificados(certificado), tenant_id=1, alumno_id=5,
        plan=_PlanFalso(True), ahora=AHORA)
    assert resultado == esperado
