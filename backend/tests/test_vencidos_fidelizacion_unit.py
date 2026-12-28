"""Chip "Vencidos" de Fidelización: regla pura, umbral y guardas de fuente.

Sin BD ni red. Fija:
  * `dias_vencido` en días de Chile (vence hoy = 0, venció ayer = 1, instantes UTC);
  * el umbral de `considerar_beneficio` (30 días = no, 31 = sí);
  * las exclusiones de la definición: plan vigente, plan futuro/programado, plan en cola,
    quien nunca tuvo plan, cuentas de prueba, Pase de regreso y estados que nunca fueron
    plan;
  * que el endpoint exija ADMIN y use el tenant del token (no el path param), y que el
    servicio reutilice la fuente única de activos y la regla de "plan en cola".

Correr (aislado, desde backend):
    ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest tests/test_vencidos_fidelizacion_unit.py -q --noconftest
"""
import inspect
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy.dialects import postgresql

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services.alumnos_vencidos import (  # noqa: E402
    UMBRAL_BENEFICIO_DIAS, _plan_futuro_existe, _plan_vencido_existe,
    considerar_beneficio, dias_vencido, es_vencido,
)
from app.utils.santiago import SANTIAGO  # noqa: E402

HOY = date(2026, 12, 24)
ALUMNO = {"rol": "alumno", "es_prueba": False, "estado": "activo"}


def _sus(estado="vencido", inicio=date(2026, 11, 1),
         expiracion=date(2026, 12, 18), **extra):
    base = {"estado": estado, "fecha_inicio": inicio,
            "fecha_expiracion": expiracion}
    base.update(extra)
    return base


# ── 1. Días vencido (día chileno) ───────────────────────────────────────────
def test_dias_vencido_vence_hoy_es_cero_y_ayer_es_uno():
    assert dias_vencido(date(2026, 12, 24), HOY) == 0
    assert dias_vencido(date(2026, 12, 23), HOY) == 1
    assert dias_vencido(date(2026, 12, 18), HOY) == 6
    assert dias_vencido(None, HOY) is None


def test_dias_vencido_usa_el_dia_chileno_del_instante():
    # 25/12 02:00 UTC = 24/12 23:00 en Chile: contra el 24 todavía da 0.
    en_utc = datetime(2026, 12, 25, 2, 0, tzinfo=timezone.utc)
    assert dias_vencido(en_utc, HOY) == 0
    # 24/12 23:00 en Chile = 0 contra el 24; contra el 25 ya es 1.
    fin_chile = datetime(2026, 12, 24, 23, 0, tzinfo=SANTIAGO)
    assert dias_vencido(fin_chile, HOY) == 0
    assert dias_vencido(fin_chile, date(2026, 12, 25)) == 1


# ── 2. Umbral de "Considerar beneficio" ─────────────────────────────────────
def test_considerar_beneficio_desde_31_dias():
    assert UMBRAL_BENEFICIO_DIAS == 30
    assert considerar_beneficio(30) is False
    assert considerar_beneficio(31) is True
    assert considerar_beneficio(6) is False
    assert considerar_beneficio(0) is False
    assert considerar_beneficio(None) is False


# ── 3. Definición de "vencido" (regla pura) ─────────────────────────────────
def test_plan_vencido_cuenta_sin_importar_el_estado_comercial():
    assert es_vencido(ALUMNO, [_sus()], hoy=HOY) is True
    # Un plan `activo` con la expiración pasada también está vencido.
    assert es_vencido(ALUMNO, [_sus(estado="activo")], hoy=HOY) is True
    # inactiva (baja del box) con expiración pasada: el plan venció igual.
    assert es_vencido(ALUMNO, [_sus(estado="inactiva")], hoy=HOY) is True


def test_con_plan_vigente_o_futuro_no_es_vencido():
    vigente = _sus(estado="activo", inicio=date(2026, 12, 1),
                   expiracion=date(2027, 1, 15))
    futuro = _sus(estado="activo", inicio=date(2026, 12, 28),
                  expiracion=date(2027, 1, 28))
    assert es_vencido(ALUMNO, [vigente], hoy=HOY) is False
    assert es_vencido(ALUMNO, [_sus(), vigente], hoy=HOY) is False
    assert es_vencido(ALUMNO, [futuro], hoy=HOY) is False
    assert es_vencido(ALUMNO, [_sus(), futuro], hoy=HOY) is False


def test_plan_en_cola_no_es_vencido():
    assert es_vencido(ALUMNO, [_sus()], plan_en_cola=True, hoy=HOY) is False
    assert es_vencido(ALUMNO, [_sus()], plan_en_cola=False, hoy=HOY) is True


def test_nunca_tuvo_plan_no_es_vencido():
    assert es_vencido(ALUMNO, [], hoy=HOY) is False
    assert es_vencido(ALUMNO, None, hoy=HOY) is False
    # pendiente / rechazado nunca fueron plan: no alcanzan para ser vencido.
    assert es_vencido(ALUMNO, [_sus(estado="pendiente")], hoy=HOY) is False
    assert es_vencido(ALUMNO, [_sus(estado="rechazado")], hoy=HOY) is False
    # y un pendiente/rechazado futuro no bloquea un vencido real.
    assert es_vencido(ALUMNO, [
        _sus(),
        _sus(estado="pendiente", inicio=date(2026, 12, 28),
             expiracion=date(2027, 1, 28)),
    ], hoy=HOY) is True


def test_cuentas_de_prueba_y_usuarios_no_reales_quedan_fuera():
    assert es_vencido({**ALUMNO, "es_prueba": True}, [_sus()], hoy=HOY) is False
    assert es_vencido({**ALUMNO, "rol": "administrador"}, [_sus()],
                      hoy=HOY) is False
    assert es_vencido({**ALUMNO, "rol": "coach"}, [_sus()], hoy=HOY) is False
    assert es_vencido({**ALUMNO, "estado": "rechazado"}, [_sus()],
                      hoy=HOY) is False


def test_el_pase_de_regreso_no_cuenta_como_plan():
    pase_vigente = _sus(estado="activo", inicio=date(2026, 12, 15),
                        expiracion=date(2026, 12, 30), es_pase=True)
    # Pagó un plan que venció y hoy sólo tiene un Pase: sigue vencido.
    assert es_vencido(ALUMNO, [_sus(), pase_vigente], hoy=HOY) is True
    # Sólo tuvo Pases: nunca tuvo un plan real.
    assert es_vencido(ALUMNO, [pase_vigente], hoy=HOY) is False
    assert es_vencido(ALUMNO, [_sus(es_pase=True)], hoy=HOY) is False
    # Un Pase futuro tampoco lo "programa" como plan.
    pase_futuro = _sus(estado="activo", inicio=date(2026, 12, 28),
                       expiracion=date(2027, 1, 10),
                       plan_nombre="Pase de regreso")
    assert es_vencido(ALUMNO, [_sus(), pase_futuro], hoy=HOY) is True


def test_el_dia_de_vencimiento_vale_completo():
    # Expira HOY: todavía no venció (y si está activo, está vigente hoy).
    assert es_vencido(ALUMNO, [_sus(estado="vencido", expiracion=HOY)],
                      hoy=HOY) is False
    assert es_vencido(ALUMNO, [_sus(estado="activo", inicio=date(2026, 12, 1),
                                    expiracion=HOY)], hoy=HOY) is False
    # Ayer ya pasó.
    assert es_vencido(ALUMNO, [_sus(expiracion=date(2026, 12, 23))],
                      hoy=HOY) is True


def test_acepta_instantes_con_zona_y_usa_el_dia_chileno():
    fin_24_chile = datetime(2026, 12, 24, 23, 0, tzinfo=SANTIAGO)
    assert es_vencido(ALUMNO, [_sus(expiracion=fin_24_chile)], hoy=HOY) is False
    assert es_vencido(ALUMNO, [_sus(expiracion=fin_24_chile)],
                      hoy=date(2026, 12, 25)) is True


# ── 4. Guardas de fuente: endpoint admin + tenant del token, servicio ────────
def test_endpoint_vencidos_exige_admin_y_usa_el_tenant_del_token():
    from app.api.v1 import fidelizacion as api
    from app.core.dependencies import get_current_admin

    rutas = [ruta.path for ruta in api.router.routes
             if getattr(ruta, "path", "").endswith("/vencidos")]
    assert "/tenant/{tenant_id}/vencidos" in rutas

    firma = inspect.signature(api.alumnos_vencidos)
    assert firma.parameters["current_user"].default.dependency is get_current_admin

    fuente = inspect.getsource(api.alumnos_vencidos)
    assert 'tenant_id = current_user["tenant_id"]' in fuente
    assert fuente.index('tenant_id = current_user["tenant_id"]') < \
        fuente.index("alumnos_vencidos_service.listar(db, tenant_id)")
    # La lista no sale del snapshot del churn (no puede depender de predictions_churn).
    assert "PredictionsChurn" not in fuente
    assert "predictions_churn" not in fuente.replace(
        "No depende de `predictions_churn`.", "")


def test_servicio_reutiliza_la_fuente_de_activos_y_la_regla_de_plan_en_cola():
    from app.services import alumnos_vencidos as svc

    fuente = inspect.getsource(svc)
    assert "ids_alumnos_activos(" in fuente
    assert "sin_plan_en_cola(" in fuente
    assert "ultima_asistencia_por_alumno(" in fuente
    assert "ESTADOS_USUARIO_SIN_MRR" in fuente
    assert "ESTADOS_SUSCRIPCION_NUNCA_VIGENTES" in fuente
    assert "Prueba" not in inspect.getsource(svc.es_vencido)


# ── 5. Espejo SQL: plan real (no Pase), fechas en día chileno y cola ────────
def _sql(expr) -> str:
    return str(expr.compile(dialect=postgresql.dialect(),
                            compile_kwargs={"literal_binds": True}))


def test_sql_de_vencido_exige_plan_real_no_pase_y_expiracion_pasada():
    sql = _sql(_plan_vencido_existe(1, HOY))
    assert "suscripciones.estado NOT IN ('pendiente', 'rechazado', 'anulada')" in sql
    assert "Pase de regreso" in sql
    assert "America/Santiago" in sql
    assert "'2026-12-24'" in sql
    assert "< '2026-12-24'" in sql
    assert "suscripciones.usuario_id = usuarios.id" in sql


def test_sql_de_plan_futuro_exige_inicio_posterior_y_no_vencido():
    sql = _sql(_plan_futuro_existe(1, HOY))
    assert "timezone('America/Santiago', suscripciones.fecha_inicio)) > '2026-12-24'" in sql
    assert "timezone('America/Santiago', suscripciones.fecha_expiracion)) >= '2026-12-24'" in sql
    assert "suscripciones.estado NOT IN ('pendiente', 'rechazado', 'anulada')" in sql
    assert "Pase de regreso" in sql
