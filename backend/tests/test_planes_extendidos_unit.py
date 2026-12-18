"""Planes EXTENDIDOS — cálculos, recarga y validaciones (AISLADO, sin BD).

Cubre:
  * `datos_suscripcion_plan` para periodos de 3, 6 y 12 meses, con fechas en
    hora de Chile (incluye cruces de horario de verano/invierno);
  * `calcular_recarga_ciclo`: recarga normal, idempotencia, salto de ciclos,
    último ciclo, vencido, sin recargas pendientes, reservas ya hechas para el
    ciclo nuevo y créditos nunca negativos;
  * validaciones de creación de un plan extendido: periodo/precio inválidos,
    plan base ilimitado/inactivo/sin clases, duplicado activo y nombre generado.

SIN BD y SIN red:
    cd backend && py -3.12 -m pytest tests/test_planes_extendidos_unit.py -q --noconftest
"""
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1.planes_extendidos import (  # noqa: E402
    PlanExtendidoActivoUpdate, PlanExtendidoCreate, PlanExtendidoPrecioUpdate,
)
from app.models.plan import Plan  # noqa: E402
from app.services import planes_extendidos_service as svc  # noqa: E402
from app.utils.planes import (  # noqa: E402
    calcular_recarga_ciclo, clases_por_mes_de_plan, datos_suscripcion_plan,
    nombre_plan_extendido,
)
from app.utils.santiago import SANTIAGO, fecha_chile, fin_de_plan_chile  # noqa: E402


def _plan_ext(periodo=3, creditos=12):
    return SimpleNamespace(
        periodo_meses=periodo, creditos=creditos, es_ilimitado=False,
        duracion_dias=periodo * 30, activo=True, es_comercial=True,
        precio_clp=150000, nombre="Plan Mensual",
    )


def test_datos_suscripcion_trimestral_cruza_cambio_de_horario():
    """Ene 15 (verano, UTC-3) -> vence Abr 15 (invierno, UTC-4)."""
    inicio = datetime(2026, 1, 15, 18, 0, tzinfo=SANTIAGO)
    datos = datos_suscripcion_plan(_plan_ext(3, 12), inicio)
    assert datos["creditos_totales"] == 12
    assert datos["creditos_disponibles"] == 12
    assert datos["recargas_pendientes"] == 2
    expira = datos["fecha_expiracion"]
    assert fecha_chile(expira) == date(2026, 4, 15)
    assert expira.utcoffset() == timedelta(hours=-4)
    prox = datos["proxima_recarga"]
    assert prox == datetime(2026, 2, 14, 0, 0, tzinfo=SANTIAGO)
    assert fecha_chile(prox) == date(2026, 2, 14)
    assert prox.utcoffset() == timedelta(hours=-3)


def test_datos_suscripcion_semestral_y_anual():
    inicio = datetime(2026, 8, 20, 10, 0, tzinfo=SANTIAGO)
    semestral = datos_suscripcion_plan(_plan_ext(6, 8), inicio)
    assert semestral["creditos_totales"] == 8
    assert semestral["recargas_pendientes"] == 5
    assert fecha_chile(semestral["fecha_expiracion"]) == date(2026, 8, 20) + timedelta(days=180)
    assert semestral["proxima_recarga"] == datetime(2026, 9, 19, 0, 0, tzinfo=SANTIAGO)
    assert semestral["proxima_recarga"].utcoffset() == timedelta(hours=-3)

    anual = datos_suscripcion_plan(_plan_ext(12, 16), inicio)
    assert anual["creditos_totales"] == 16
    assert anual["recargas_pendientes"] == 11
    assert fecha_chile(anual["fecha_expiracion"]) == date(2026, 8, 20) + timedelta(days=360)


def test_datos_suscripcion_plan_normal_no_se_toca():
    normal = SimpleNamespace(
        periodo_meses=None, creditos=10, es_ilimitado=False, duracion_dias=30)
    inicio = datetime(2026, 2, 1, 12, 0, tzinfo=SANTIAGO)
    datos = datos_suscripcion_plan(normal, inicio)
    assert datos["creditos_totales"] == 10
    assert datos["creditos_disponibles"] == 10
    assert datos["fecha_expiracion"] == fin_de_plan_chile(inicio, 30)
    assert datos["proxima_recarga"] is None
    assert datos["recargas_pendientes"] is None


def _plan_ext_ilimitado(periodo=6):
    return SimpleNamespace(
        periodo_meses=periodo, creditos=None, es_ilimitado=True,
        duracion_dias=periodo * 30, activo=True, es_comercial=True,
        precio_clp=360000, nombre="Full",
    )


def test_datos_suscripcion_plan_extendido_ilimitado_sin_recarga():
    """Extendido ilimitado: créditos NULL, expira a periodo*30 días, sin recarga."""
    inicio = datetime(2026, 1, 15, 18, 0, tzinfo=SANTIAGO)
    datos = datos_suscripcion_plan(_plan_ext_ilimitado(3), inicio)
    assert datos["creditos_totales"] is None
    assert datos["creditos_disponibles"] is None
    assert datos["proxima_recarga"] is None
    assert datos["recargas_pendientes"] is None
    expira = datos["fecha_expiracion"]
    assert fecha_chile(expira) == date(2026, 4, 15)
    assert expira.utcoffset() == timedelta(hours=-4)

    anual = datos_suscripcion_plan(_plan_ext_ilimitado(12), inicio)
    assert anual["creditos_totales"] is None
    assert fecha_chile(anual["fecha_expiracion"]) == date(2026, 1, 15) + timedelta(days=360)
    assert anual["proxima_recarga"] is None
    assert anual["recargas_pendientes"] is None

    # Un "ilimitado" marcado solo por creditos NULL también cuenta como tal.
    por_creditos_null = SimpleNamespace(
        periodo_meses=3, creditos=None, es_ilimitado=False, duracion_dias=90)
    datos2 = datos_suscripcion_plan(por_creditos_null, inicio)
    assert datos2["creditos_totales"] is None
    assert datos2["proxima_recarga"] is None
    assert datos2["recargas_pendientes"] is None


def test_clases_por_mes_y_nombre_generado():
    assert clases_por_mes_de_plan(SimpleNamespace(periodo_meses=None, creditos=12,
                                                  duracion_dias=30, es_ilimitado=False)) == 12
    assert clases_por_mes_de_plan(SimpleNamespace(periodo_meses=3, creditos=12,
                                                  duracion_dias=90, es_ilimitado=False)) == 12
    assert clases_por_mes_de_plan(SimpleNamespace(periodo_meses=None, creditos=30,
                                                  duracion_dias=90, es_ilimitado=False)) == 10
    assert nombre_plan_extendido("Plan Mensual", 3) == "Plan Mensual trimestral"
    assert nombre_plan_extendido("Plan Mensual", 6) == "Plan Mensual semestral"
    assert nombre_plan_extendido("Plan Mensual", 12) == "Plan Mensual anual"


# ── Recarga automática: aritmética pura ──────────────────────────────────────
INICIO = datetime(2026, 1, 1, 0, 0, tzinfo=SANTIAGO)
EXPIRA = fin_de_plan_chile(INICIO, 90)      # 2026-04-01 23:59:59 Chile
PROX1 = datetime(2026, 1, 31, 0, 0, tzinfo=SANTIAGO)


def _recarga(**over):
    base = dict(proxima_recarga=PROX1, recargas_pendientes=2,
                fecha_expiracion=EXPIRA, ahora=PROX1 + timedelta(minutes=5),
                creditos_totales=12, reservadas_en_ciclo=0)
    base.update(over)
    return calcular_recarga_ciclo(**base)


def test_recarga_normal_avanza_un_ciclo_y_reinicia_clases():
    r = _recarga(reservadas_en_ciclo=0)
    assert r["recargar"] is True
    assert r["ciclos_avanzados"] == 1
    assert r["recargas_pendientes"] == 1
    assert r["inicio_ciclo"] == PROX1
    assert r["proxima_recarga"] == datetime(2026, 3, 2, 0, 0, tzinfo=SANTIAGO)
    assert r["creditos_disponibles"] == 12


def test_recarga_idempotente_si_la_proxima_ya_esta_en_el_futuro():
    primera = _recarga()
    segunda = calcular_recarga_ciclo(
        proxima_recarga=primera["proxima_recarga"],
        recargas_pendientes=primera["recargas_pendientes"],
        fecha_expiracion=EXPIRA,
        ahora=PROX1 + timedelta(minutes=5),
        creditos_totales=12,
    )
    assert segunda["recargar"] is False
    assert segunda["creditos_disponibles"] is None


def test_recarga_salto_de_ciclos_descuenta_pendientes_y_reinicia_una_vez():
    ahora = datetime(2026, 3, 10, 8, 0, tzinfo=SANTIAGO)
    r = _recarga(ahora=ahora)
    assert r["recargar"] is True
    assert r["ciclos_avanzados"] == 2
    assert r["recargas_pendientes"] == 0
    assert r["proxima_recarga"] == datetime(2026, 4, 1, 0, 0, tzinfo=SANTIAGO)
    assert r["creditos_disponibles"] == 12


def test_recarga_ultimo_ciclo_no_deja_pendientes():
    r = _recarga(recargas_pendientes=1)
    assert r["recargar"] is True
    assert r["recargas_pendientes"] == 0
    despues = _recarga(recargas_pendientes=0,
                       proxima_recarga=r["proxima_recarga"],
                       ahora=r["proxima_recarga"] + timedelta(minutes=1))
    assert despues["recargar"] is False


def test_no_recarga_despues_del_vencimiento():
    ahora = datetime(2026, 4, 2, 0, 5, tzinfo=SANTIAGO)
    assert _recarga(ahora=ahora)["recargar"] is False


def test_recarga_resta_reservas_del_ciclo_nuevo_y_nunca_queda_negativa():
    r = _recarga(creditos_totales=12, reservadas_en_ciclo=3)
    assert r["creditos_disponibles"] == 9
    r2 = _recarga(creditos_totales=5, reservadas_en_ciclo=8)
    assert r2["creditos_disponibles"] == 0


def test_recarga_sin_creditos_totales_no_recarga():
    assert _recarga(creditos_totales=None)["recargar"] is False


# ── Validaciones de creación ─────────────────────────────────────────────────
def test_schema_rechaza_periodo_precio_y_campos_invalidos():
    for periodo in (1, 2, 4, 9, None):
        with pytest.raises(ValidationError):
            PlanExtendidoCreate(plan_base_id=1, periodo_meses=periodo, precio_clp=1000)
    with pytest.raises(ValidationError):
        PlanExtendidoCreate(plan_base_id=1, periodo_meses=3, precio_clp=0)
    with pytest.raises(ValidationError):
        PlanExtendidoCreate(plan_base_id=1, periodo_meses=3, precio_clp=-5)
    with pytest.raises(ValidationError):
        PlanExtendidoCreate(plan_base_id=1, periodo_meses=3, precio_clp=1000,
                            creditos=99)  # extra forbid
    for periodo in (3, 6, 12):
        assert PlanExtendidoCreate(plan_base_id=1, periodo_meses=periodo,
                                   precio_clp=1000).periodo_meses == periodo
    with pytest.raises(ValidationError):
        PlanExtendidoPrecioUpdate(precio_clp=0)
    assert PlanExtendidoPrecioUpdate(precio_clp=5000).precio_clp == 5000
    assert PlanExtendidoActivoUpdate(activo=False).activo is False


def _base_plan(**over):
    datos = dict(
        id=1, tenant_id=7, nombre="Plan Mensual", creditos=12,
        es_ilimitado=False, precio_clp=60000, duracion_dias=30, activo=True,
        es_comercial=True, es_estudiante=False,
        requiere_certificado_estudiante=False, genero="masculino",
        periodo_meses=None,
    )
    datos.update(over)
    return Plan(**datos)


def test_validar_base_rechaza_inactiva_sin_clases_y_extendida():
    base = _base_plan()
    svc.validar_base_para_extendido(base)

    casos = [
        (None, 404, "base_no_encontrada"),
        (_base_plan(creditos=0), 400, "base_sin_clases"),
        (_base_plan(activo=False), 400, "base_inactiva"),
        (_base_plan(es_comercial=False), 400, "base_no_comercial"),
        (_base_plan(precio_clp=0), 400, "base_sin_precio"),
        (_base_plan(periodo_meses=3), 400, "base_es_extendido"),
    ]
    for plan, status, motivo in casos:
        with pytest.raises(svc.ErrorPlanExtendido) as err:
            svc.validar_base_para_extendido(plan)
        assert err.value.status_code == status
        assert err.value.motivo == motivo


def test_validar_base_permite_ilimitada_con_es_ilimitado_o_creditos_null():
    """Full / Musculación / Open Box ilimitados pueden tener extendidos."""
    svc.validar_base_para_extendido(_base_plan(es_ilimitado=True, creditos=0))
    svc.validar_base_para_extendido(_base_plan(es_ilimitado=True, creditos=None))
    svc.validar_base_para_extendido(_base_plan(es_ilimitado=False, creditos=None))


class _Q:
    """Query falsa mínima para `db.query(Plan).filter(...).order_by(...).first()`."""

    def __init__(self, sesion, modelo):
        self.sesion = sesion
        self.modelo = modelo
        self.criterios = []

    def filter(self, *criterios):
        self.criterios.extend(criterios)
        return self

    def order_by(self, *a, **k):
        return self

    def _pares(self):
        pares = {}
        for criterio in self.criterios:
            left = getattr(criterio, "left", None)
            nombre = getattr(left, "name", None)
            if not nombre:
                continue
            right = getattr(criterio, "right", None)
            valor = getattr(right, "value", None)
            if valor is None:
                # `.is_(True)`/`.is_(False)` usan True_/False_ (sin `.value`).
                tipo = right.__class__.__name__
                if tipo == "True_":
                    valor = True
                elif tipo == "False_":
                    valor = False
            pares[nombre] = valor
        return pares

    def first(self):
        pares = self._pares()
        for plan in self.sesion.planes:
            if pares.get("id") is not None and plan.id != pares["id"]:
                continue
            if pares.get("tenant_id") is not None and plan.tenant_id != pares["tenant_id"]:
                continue
            if (pares.get("plan_referencia_id") is not None
                    and plan.plan_referencia_id != pares["plan_referencia_id"]):
                continue
            if (pares.get("periodo_meses") is not None
                    and plan.periodo_meses != pares["periodo_meses"]):
                continue
            if "activo" in pares and bool(plan.activo) != bool(pares["activo"]):
                continue
            return plan
        return None


class _SesionFalsa:
    def __init__(self, planes):
        self.planes = list(planes)
        self._next_id = 100

    def query(self, modelo):
        return _Q(self, modelo)

    def add(self, obj):
        if getattr(obj, "id", None) is None:
            obj.id = self._next_id
            self._next_id += 1
        self.planes.append(obj)

    def commit(self):
        pass

    def rollback(self):
        pass

    def refresh(self, obj):
        pass


def test_crear_plan_extendido_deriva_del_base_y_genera_nombre():
    base = _base_plan()
    db = _SesionFalsa([base])
    creado = svc.crear_plan_extendido(
        db, 7, plan_base_id=base.id, periodo_meses=3, precio_clp=150000)
    assert creado.nombre == "Plan Mensual trimestral"
    assert creado.plan_referencia_id == base.id
    assert creado.periodo_meses == 3
    assert creado.duracion_dias == 90
    assert creado.creditos == 12
    assert creado.es_ilimitado is False
    assert creado.genero is None
    assert creado.precio_clp == 150000
    assert creado.activo is True


def test_crear_plan_extendido_de_base_ilimitado_hereda_flags_y_sin_creditos():
    base = _base_plan(
        es_ilimitado=True, creditos=0, nombre="Open Box", genero=None,
        disciplina_id=5, es_estudiante=False,
        requiere_certificado_estudiante=False,
        precio_clp=45000,
    )
    db = _SesionFalsa([base])
    creado = svc.crear_plan_extendido(
        db, 7, plan_base_id=base.id, periodo_meses=6, precio_clp=240000)
    assert creado.nombre == "Open Box semestral"
    assert creado.plan_referencia_id == base.id
    assert creado.periodo_meses == 6
    assert creado.duracion_dias == 180
    assert creado.es_ilimitado is True
    assert creado.creditos is None
    assert creado.disciplina_id == 5
    assert creado.genero is None
    assert creado.precio_clp == 240000
    assert creado.activo is True


def test_crear_plan_extendido_hereda_marca_estudiante_y_disciplina():
    base = _base_plan(
        nombre="Estudiante Musculación", es_ilimitado=True, creditos=None,
        disciplina_id=9, es_estudiante=True,
        requiere_certificado_estudiante=True,
    )
    db = _SesionFalsa([base])
    creado = svc.crear_plan_extendido(
        db, 7, plan_base_id=base.id, periodo_meses=12, precio_clp=480000)
    assert creado.es_ilimitado is True
    assert creado.creditos is None
    assert creado.disciplina_id == 9
    assert creado.es_estudiante is True
    assert creado.requiere_certificado_estudiante is True
    assert creado.duracion_dias == 360


def test_crear_plan_extendido_rechaza_duplicado_activo():
    base = _base_plan()
    activo = _base_plan(
        id=20, nombre="Plan Mensual trimestral", genero=None, creditos=12,
        duracion_dias=90, precio_clp=150000, plan_referencia_id=1,
        periodo_meses=3, activo=True,
    )
    db = _SesionFalsa([base, activo])
    with pytest.raises(svc.ErrorPlanExtendido) as err:
        svc.crear_plan_extendido(
            db, 7, plan_base_id=1, periodo_meses=3, precio_clp=180000)
    assert err.value.status_code == 409
    assert err.value.motivo == "duplicado_activo"


def test_crear_plan_extendido_reactiva_el_inactivo_de_la_misma_combinacion():
    base = _base_plan()
    inactivo = _base_plan(
        id=20, nombre="Plan Mensual trimestral", genero=None, creditos=12,
        duracion_dias=90, precio_clp=100000, plan_referencia_id=1,
        periodo_meses=3, activo=False,
    )
    db = _SesionFalsa([base, inactivo])
    creado = svc.crear_plan_extendido(
        db, 7, plan_base_id=1, periodo_meses=3, precio_clp=180000)
    assert creado.id == 20
    assert creado.activo is True
    assert creado.precio_clp == 180000
    assert len(db.planes) == 2


def test_crear_plan_extendido_rechaza_periodo_y_precio_invalidos():
    db = _SesionFalsa([_base_plan()])
    for kwargs in ({"periodo_meses": 2, "precio_clp": 1000},
                   {"periodo_meses": 3, "precio_clp": 0}):
        with pytest.raises(svc.ErrorPlanExtendido):
            svc.crear_plan_extendido(db, 7, plan_base_id=1, **kwargs)
