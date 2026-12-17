"""Chip "Vencidos": regla pura del alumno vencido (sin BD ni red).

`app.core.estados.es_alumno_vencido` es el espejo Python de
`usuarios._suscripcion_vencida_existe`:
  * plan REAL (estado ∉ pendiente/rechazado) con expiración ya pasada;
  * NO tiene plan vigente hoy (activo + inicio <= hoy <= expiración);
  * NO tiene plan futuro real (inicio > hoy y aún no vencido);
  * nunca tuvo plan no es vencido; pendiente/rechazado no cuentan.

    cd backend && py -3.12 -m pytest tests/test_alumnos_vencidos_unit.py -q --noconftest
"""
import sys
from datetime import date, datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.estados import es_alumno_vencido  # noqa: E402
from app.utils.santiago import SANTIAGO  # noqa: E402

HOY = date(2026, 12, 16)


def _sus(estado="vencido", inicio=date(2026, 11, 1),
         expiracion=date(2026, 12, 15)):
    return {
        "estado": estado,
        "fecha_inicio": inicio,
        "fecha_expiracion": expiracion,
    }


def test_vencido_con_plan_pasado_cuenta():
    assert es_alumno_vencido([_sus()], HOY) is True


def test_vencido_con_plan_activo_ya_expirado_cuenta():
    # Un plan activo con la expiración pasada es un vencido (mismo caso que
    # "Gonzalo": se vio su último plan hasta que el cron cambie el estado).
    assert es_alumno_vencido([
        _sus(estado="activo", inicio=date(2026, 11, 1),
             expiracion=date(2026, 12, 15)),
    ], HOY) is True


def test_con_plan_vigente_no_es_vencido():
    assert es_alumno_vencido([
        _sus(estado="activo", inicio=date(2026, 12, 1),
             expiracion=date(2027, 1, 15)),
    ], HOY) is False
    # Vencido + vigente: manda el vigente, sale de Vencidos.
    assert es_alumno_vencido([
        _sus(),
        _sus(estado="activo", inicio=date(2026, 12, 1),
             expiracion=date(2027, 1, 15)),
    ], HOY) is False


def test_con_plan_futuro_no_es_vencido():
    futuro = _sus(estado="activo", inicio=date(2026, 12, 20),
                  expiracion=date(2027, 1, 20))
    assert es_alumno_vencido([futuro], HOY) is False
    # Tuvo un plan vencido, pero ya tiene uno futuro: no está vencido.
    assert es_alumno_vencido([_sus(), futuro], HOY) is False


def test_nunca_tuvo_plan_no_es_vencido():
    assert es_alumno_vencido([], HOY) is False
    assert es_alumno_vencido(None, HOY) is False


def test_pendiente_y_rechazado_no_cuentan_como_plan_real():
    assert es_alumno_vencido([_sus(estado="pendiente")], HOY) is False
    assert es_alumno_vencido([_sus(estado="rechazado")], HOY) is False
    # Un pendiente/rechazado futuro tampoco bloquea un vencido real.
    assert es_alumno_vencido([
        _sus(),
        _sus(estado="pendiente", inicio=date(2026, 12, 20),
             expiracion=date(2027, 1, 20)),
    ], HOY) is True


def test_inactiva_con_expiracion_pasada_cuenta_como_vencido():
    assert es_alumno_vencido([
        _sus(estado="inactiva", inicio=date(2026, 11, 1),
             expiracion=date(2026, 12, 15)),
    ], HOY) is True


def test_el_dia_de_vencimiento_vale_completo():
    # Vence HOY: todavía no pasó (y si está activo, está vigente hoy).
    assert es_alumno_vencido([
        _sus(estado="activo", inicio=date(2026, 12, 1),
             expiracion=HOY),
    ], HOY) is False
    assert es_alumno_vencido([
        _sus(estado="vencido", inicio=date(2026, 12, 1),
             expiracion=HOY),
    ], HOY) is False
    # Ayer ya pasó.
    assert es_alumno_vencido([
        _sus(estado="vencido", inicio=date(2026, 11, 1),
             expiracion=date(2026, 12, 15)),
    ], HOY) is True


def test_acepta_datetimes_y_usa_el_dia_chileno():
    fin_ayer_chile = datetime(2026, 12, 15, 23, 0, tzinfo=SANTIAGO)  # 15/12 23:00 Chile
    assert es_alumno_vencido([
        _sus(estado="vencido",
             inicio=datetime(2026, 11, 1, 0, 0, tzinfo=SANTIAGO),
             expiracion=fin_ayer_chile),
    ], HOY) is True
