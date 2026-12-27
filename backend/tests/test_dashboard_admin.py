"""Reglas del resumen mensual del Dashboard admin (sin red y sin base).

Cubre las funciones PURAS de `services/dashboard_admin.py`:

* el rango del mes en America/Santiago y los días que se muestran;
* la serie diaria de Ingreso del mes (todos los días, 0 incluido);
* el ranking que EXCLUYE el plan de prueba gratis (`precio_clp = 0`);
* el MRR que cuenta UN plan por alumno (el que vence más tarde) y descarta
  precios 0.

Y fija, sobre el código, que la fuente es `pagos` aprobados (no
`transacciones_financieras`) y que el MRR cuenta sólo membresías con fecha
vigente y créditos disponibles; una membresía sin créditos NO cuenta.

Correr aislado (sin servidor ni suite completa):
    cd backend && py -3.12 -m pytest tests/test_dashboard_admin.py -q --noconftest
"""
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services import dashboard_admin as svc
from app.utils.santiago import SANTIAGO


# ── Rango y días del mes ───────────────────────────────────────────────────
def test_rango_del_mes_usa_los_bordes_de_chile():
    primer, ultimo, inicio, fin = svc.rango_del_mes(2026, 11)

    assert primer == date(2026, 11, 1)
    assert ultimo == date(2026, 11, 30)
    assert inicio == datetime(2026, 11, 1, 0, 0, 0, tzinfo=SANTIAGO)
    assert fin == datetime(2026, 11, 30, 23, 59, 59, tzinfo=SANTIAGO)


def test_rango_del_mes_febrero_bisiesto():
    _, ultimo, _, _ = svc.rango_del_mes(2024, 2)
    assert ultimo == date(2024, 2, 29)


def test_dias_del_mes_en_curso_corta_en_hoy():
    dias = svc.dias_del_mes(
        date(2026, 11, 1), date(2026, 11, 30), hoy=date(2026, 11, 25))

    assert len(dias) == 25
    assert dias[0] == date(2026, 11, 1)
    assert dias[-1] == date(2026, 11, 25)


def test_dias_del_mes_cerrado_va_completo():
    dias = svc.dias_del_mes(
        date(2026, 10, 1), date(2026, 10, 31), hoy=date(2026, 11, 25))

    assert len(dias) == 31


# ── Serie diaria ───────────────────────────────────────────────────────────
def test_agrupar_por_dia_suma_y_conserva_los_dias_en_cero():
    dias = [date(2026, 10, 1), date(2026, 10, 2), date(2026, 10, 3)]
    cobros = [
        {"fecha": date(2026, 10, 1), "monto_clp": 40000},
        {"fecha": date(2026, 10, 1), "monto_clp": 15000},
        {"fecha": date(2026, 10, 3), "monto_clp": 25000},
    ]

    filas = svc.agrupar_por_dia(cobros, dias)

    assert [f["fecha"] for f in filas] == [
        "2026-10-01", "2026-10-02", "2026-10-03"]
    assert [f["total_clp"] for f in filas] == [55000, 0, 25000]
    assert [f["cantidad"] for f in filas] == [2, 0, 1]


def test_agrupar_por_dia_ignora_dias_fuera_del_rango():
    filas = svc.agrupar_por_dia(
        [{"fecha": date(2026, 9, 30), "monto_clp": 99999}],
        [date(2026, 10, 1)],
    )

    assert filas == [{"fecha": "2026-10-01", "total_clp": 0, "cantidad": 0}]


def test_resumir_ingreso_mes_separa_membresia_y_bazar_sin_cambiar_el_total():
    cobros = [
        {"fecha": date(2026, 10, 1), "monto_clp": 40000, "concepto": "membresia"},
        {"fecha": date(2026, 10, 1), "monto_clp": 15000, "concepto": "bazar"},
    ]
    pagos = [{"pago_id": 1}, {"pago_id": 2}]

    resumen = svc.resumir_ingreso_mes(
        cobros, pagos, [date(2026, 10, 1)])

    assert resumen["total_clp"] == 55000
    assert resumen["total_membresia_clp"] == 40000
    assert resumen["total_bazar_clp"] == 15000
    assert resumen["cantidad"] == 2
    assert resumen["total_clp"] == (resumen["total_membresia_clp"]
                                    + resumen["total_bazar_clp"])


# ── Cortesías: siguen en la lista, pero NO cuentan como cobro ───────────────
def test_agrupar_por_dia_no_cuenta_cortesias_en_la_cantidad():
    """2 cobros reales + 1 cortesía el mismo día: cantidad 2 y el total no cambia."""
    dias = [date(2026, 10, 1)]
    cobros = [
        {"fecha": date(2026, 10, 1), "monto_clp": 40000, "concepto": "membresia",
         "es_cortesia": False},
        {"fecha": date(2026, 10, 1), "monto_clp": 0, "concepto": "membresia",
         "es_cortesia": True},
        {"fecha": date(2026, 10, 1), "monto_clp": 15000, "concepto": "bazar",
         "es_cortesia": False},
    ]

    filas = svc.agrupar_por_dia(cobros, dias)

    assert filas[0]["cantidad"] == 2
    assert filas[0]["total_clp"] == 55000


def test_resumir_ingreso_mes_no_cuenta_cortesias_en_la_cantidad():
    """2 cobros reales + 1 cortesía: cantidad 2, filas 3, total en plata igual."""
    cobros = [
        {"fecha": date(2026, 10, 1), "monto_clp": 40000, "concepto": "membresia",
         "es_cortesia": False},
        {"fecha": date(2026, 10, 1), "monto_clp": 0, "concepto": "membresia",
         "es_cortesia": True},
        {"fecha": date(2026, 10, 1), "monto_clp": 15000, "concepto": "bazar",
         "es_cortesia": False},
    ]
    pagos = [
        {"pago_id": 1, "monto_clp": 40000, "es_cortesia": False},
        {"pago_id": 2, "monto_clp": 0, "es_cortesia": True},
        {"pago_id": 3, "monto_clp": 15000, "es_cortesia": False},
    ]

    resumen = svc.resumir_ingreso_mes(
        cobros, pagos, [date(2026, 10, 1)])

    assert resumen["cantidad"] == 2
    assert len(resumen["pagos"]) == 3
    assert resumen["total_clp"] == 55000
    assert resumen["total_membresia_clp"] == 40000
    assert resumen["total_bazar_clp"] == 15000
    assert resumen["dias"][0] == {
        "fecha": "2026-10-01", "total_clp": 55000, "cantidad": 2}


# ── Ranking de planes (formato desde `membresias_vendidas`) ─────────────────
def test_ranking_desde_ventas_mapea_los_campos_del_contrato():
    ventas = {
        "n": 4,
        "monto": 145000.0,
        "planes": [
            {"plan_id": 2, "plan_nombre": "Plan Full", "precio_clp": 40000,
             "n": 3, "monto": 120000.0, "porcentaje": 75.0},
            {"plan_id": 6, "plan_nombre": "Plan Básico", "precio_clp": 25000,
             "n": 1, "monto": 25000.0, "porcentaje": 25.0},
        ],
    }

    ranking = svc._ranking_desde_ventas(ventas)

    assert ranking["total_altas"] == 4
    assert [p["plan_nombre"] for p in ranking["planes"]] == ["Plan Full", "Plan Básico"]
    assert ranking["planes"][0]["altas"] == 3
    assert ranking["planes"][0]["total_clp"] == 120000
    assert ranking["planes"][0]["porcentaje"] == 75.0
    assert ranking["planes"][1]["precio_clp"] == 25000


def test_ranking_vacio_no_inventa_porcentajes():
    assert svc._ranking_desde_ventas(
        {"n": 0, "monto": 0.0, "planes": []}) == {
        "total_altas": 0, "planes": []}


# ── MRR ────────────────────────────────────────────────────────────────────
def _suscripcion(usuario_id, suscripcion_id=1):
    return SimpleNamespace(id=suscripcion_id, usuario_id=usuario_id)


def _plan(plan_id, nombre, precio, periodo_meses=None):
    return SimpleNamespace(id=plan_id, nombre=nombre, precio_clp=precio,
                           periodo_meses=periodo_meses)


def test_mrr_cuenta_cada_plan_vigente_aunque_sean_del_mismo_alumno():
    filas = [
        # El alumno 3 tiene dos planes vigentes a la vez (p. ej. CrossFit +
        # Musculación): cada plan cobrado suma su precio al MRR.
        (_suscripcion(3, 10), _plan(2, "Plan Full", 40000)),
        (_suscripcion(3, 11), _plan(6, "Plan Básico", 25000)),
        (_suscripcion(4, 12), _plan(2, "Plan Full", 40000)),
    ]

    mrr = svc.agrupar_mrr_por_plan(filas)

    assert mrr["alumnos"] == 3
    assert mrr["total_clp"] == 105000
    assert mrr["planes"] == [{
        "plan_id": 2, "plan_nombre": "Plan Full", "precio_clp": 40000,
        "periodo_meses": None, "alumnos": 2, "total_clp": 80000,
    }, {
        "plan_id": 6, "plan_nombre": "Plan Básico", "precio_clp": 25000,
        "periodo_meses": None, "alumnos": 1, "total_clp": 25000,
    }]


def test_mrr_mensualiza_plan_extendido():
    """Un trimestral de 150.000 aporta 50.000 al mes (precio total / 3 meses)."""
    mrr = svc.agrupar_mrr_por_plan([
        (_suscripcion(3, 10), _plan(7, "Plan Trimestral", 150000, periodo_meses=3)),
    ])

    assert mrr["alumnos"] == 1
    assert mrr["total_clp"] == 50000
    assert mrr["planes"] == [{
        "plan_id": 7, "plan_nombre": "Plan Trimestral", "precio_clp": 150000,
        "periodo_meses": 3, "alumnos": 1, "total_clp": 50000,
    }]


def test_mrr_suma_normal_y_extendido_redondeando_al_final():
    """Normal (40.000) + extendido (100.000 / 3): redondeo al final = 73.333,33."""
    mrr = svc.agrupar_mrr_por_plan([
        (_suscripcion(3, 10), _plan(2, "Plan Full", 40000)),
        (_suscripcion(4, 11), _plan(8, "Plan Semestral", 100000, periodo_meses=3)),
    ])

    assert mrr["alumnos"] == 2
    assert mrr["total_clp"] == 73333.33
    por_plan = {p["plan_id"]: p for p in mrr["planes"]}
    assert por_plan[2]["total_clp"] == 40000
    assert por_plan[8]["total_clp"] == 33333.33
    assert por_plan[8]["periodo_meses"] == 3


def test_mrr_no_cuenta_planes_gratis():
    mrr = svc.agrupar_mrr_por_plan([
        (_suscripcion(3, 10), _plan(5, "Plan Test", 0)),
    ])

    assert mrr == {"alumnos": 0, "total_clp": 0, "planes": []}


class _ConsultaCredito:
    """Doble de consulta que aplica el filtro de créditos de `_filas_mrr`.

    Los demás filtros no se evalúan: este test aísla la regla que importa,
    `creditos_disponibles IS NULL OR creditos_disponibles > 0`.
    """

    def __init__(self, filas):
        self.filas = list(filas)

    def join(self, *args, **kwargs):
        return self

    def filter(self, *criterios):
        if any("creditos_disponibles" in str(c) for c in criterios):
            self.filas = [
                (s, p) for s, p in self.filas
                if getattr(s, "creditos_disponibles", None) is None
                or s.creditos_disponibles > 0
            ]
        return self

    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        return list(self.filas)


class _SesionCredito:
    def __init__(self, filas):
        self.filas = filas

    def query(self, *modelos):
        return _ConsultaCredito(self.filas)


def _membresia(usuario_id, creditos_disponibles, suscripcion_id=1):
    hoy = svc.hoy_santiago()
    return (
        SimpleNamespace(
            id=suscripcion_id, usuario_id=usuario_id, estado="activo",
            fecha_inicio=hoy - timedelta(days=30),
            fecha_expiracion=hoy + timedelta(days=30),
            creditos_disponibles=creditos_disponibles,
        ),
        _plan(2, "Plan Full", 40000),
    )


def test_mrr_actual_no_cuenta_membresia_vigente_con_creditos_agotados():
    filas = [
        _membresia(3, 0, suscripcion_id=10),
        _membresia(4, 5, suscripcion_id=11),
    ]

    resultado = svc.mrr_por_plan(_SesionCredito(filas), 1)

    assert resultado["actual"]["alumnos"] == 1
    assert resultado["actual"]["total_clp"] == 40000
    assert [p["plan_nombre"] for p in resultado["planes"]] == ["Plan Full"]


def test_mrr_por_plan_no_devuelve_cierre_ni_variacion():
    resultado = svc.mrr_por_plan(
        _SesionCredito([_membresia(4, 5)]), 1)

    assert "mes_anterior" not in resultado
    assert "variacion_clp" not in resultado
    assert "variacion_pct" not in resultado
    assert resultado["actual"] == {
        "total_clp": 40000, "alumnos": 1,
        "fecha_corte": svc.hoy_santiago().isoformat()}


def test_mrr_por_plan_rechaza_fecha_pasada():
    with pytest.raises(ValueError, match="snapshot de créditos"):
        svc.mrr_por_plan(
            None, 1, fecha=svc.hoy_santiago() - timedelta(days=1))


def test_mrr_usa_la_regla_de_creditos_de_plan_vigente_usable():
    fuente = (BACKEND / "app" / "services" / "dashboard_admin.py").read_text(
        encoding="utf-8")

    assert "Suscripcion.estado.in_(ESTADOS_SUSCRIPCION_NUNCA_VIGENTES)" in fuente
    assert "vigente_hoy(Suscripcion.fecha_expiracion" in fuente
    assert "Suscripcion.creditos_disponibles.is_(None)" in fuente
    assert "Suscripcion.creditos_disponibles > 0" in fuente
    # Decisión 3: el MRR principal solo cuenta suscripciones CONFIRMADAS
    # (pago o transacción asociada); las cargas sin cobro van al estimado.
    # El flag usa el MISMO predicado compartido que metricas.mrr (incluye
    # transacciones de solicitud_plan aprobadas).
    assert "sql_mrr_confirmada('suscripciones')" in fuente
    assert "agrupar_mrr_estimado" in fuente


# ── La fuente, en el código ────────────────────────────────────────────────
def test_las_fuentes_de_cada_tarjeta_estan_declaradas_en_el_codigo():
    fuente = (BACKEND / "app" / "services" / "dashboard_admin.py").read_text(
        encoding="utf-8")

    # Ingreso del mes (pagos): sigue leyendo `pagos` aprobados del día chileno.
    assert "func.coalesce(Pago.pagado_en, Pago.created_at)" in fuente, (
        "el día de un cobro se decide por pagado_en (o created_at si no vino)")
    assert "Pago.estado == ESTADO_APROBADO" in fuente
    assert "Pago.concepto.in_(CONCEPTOS_DEL_DIA)" in fuente, (
        "Ingreso del mes incluye membresías Y Bazar")
    # MRR: principal = confirmado (pago/transacción); estimado = cargas sin
    # cobro a precio de lista, aparte y sin sumarse.
    assert "def agrupar_mrr_estimado(" in fuente
    assert "mrr_estimado_clp" in fuente
    assert "sql_mrr_confirmada('suscripciones')" in fuente
    # Membresías del mes: fuente ÚNICA = membresias_vendidas (transacciones),
    # NO pagos ni suscripciones por fecha_inicio. `cargas_sin_cobro` va aparte.
    inicio = fuente.index("def ranking_planes_mes(")
    bloque_ranking = fuente[inicio:fuente.index("def _filas_mrr(", inicio)]
    assert "membresias_vendidas(" in bloque_ranking
    assert "cargas_sin_cobro(" in bloque_ranking
    assert "func.coalesce(Pago.pagado_en" not in bloque_ranking
    assert "Pago.estado ==" not in bloque_ranking
    assert "plan_precio > 0" not in bloque_ranking






# ── Planes de prueba: ni el gratis ni el de precio simbólico son membresías ──
def test_es_plan_de_prueba_por_nombre():
    assert svc.es_plan_de_prueba("Prueba") is True
    assert svc.es_plan_de_prueba("Clase de prueba") is True
    assert svc.es_plan_de_prueba("Plan Test") is True
    assert svc.es_plan_de_prueba("Trial 1 clase") is True
    assert svc.es_plan_de_prueba("Princesa") is False
    assert svc.es_plan_de_prueba("Plan Full") is False
    assert svc.es_plan_de_prueba(None) is False


def test_ranking_delega_en_membresias_vendidas_y_cargas_sin_cobro():
    """El ranking del mes ya no lee `pagos`: usa `membresias_vendidas` + `cargas_sin_cobro`."""
    fuente = (BACKEND / "app" / "services" / "dashboard_admin.py").read_text(
        encoding="utf-8")
    inicio = fuente.index("def ranking_planes_mes(")
    bloque = fuente[inicio:fuente.index("def _filas_mrr(", inicio)]
    assert "membresias_vendidas(" in bloque
    assert "cargas_sin_cobro(" in bloque
    assert "_ranking_desde_ventas(" in bloque
    assert "Pago" not in bloque


def test_mrr_excluye_plan_prueba_con_precio_simbolico():
    mrr = svc.agrupar_mrr_por_plan([
        (_suscripcion(3, 10), _plan(2, "Plan Full", 40000)),
        (_suscripcion(4, 11), _plan(5, "Prueba", 1500)),
    ])

    assert mrr["alumnos"] == 1
    assert mrr["total_clp"] == 40000
    assert [p["plan_nombre"] for p in mrr["planes"]] == ["Plan Full"]


# ── Alumnos activos: una fila por alumno y misma base para el riesgo ─────────
class _ConsultaFalsa:
    def __init__(self, filas):
        self.filas = filas

    def join(self, *args, **kwargs):
        return self

    def outerjoin(self, *args, **kwargs):
        return self

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        return list(self.filas)


class _SesionFalsa:
    def __init__(self, filas):
        self.filas = filas

    def query(self, *modelos):
        return _ConsultaFalsa(self.filas)


def _alumno(usuario_id, nombre, creado="2026-11-01"):
    return SimpleNamespace(
        id=usuario_id, nombre=nombre, correo=f"{usuario_id}@box.cl",
        created_at=datetime.fromisoformat(creado),
    )


def _suscripcion_activa(usuario_id, suscripcion_id=1):
    return SimpleNamespace(
        id=suscripcion_id, usuario_id=usuario_id, creditos_disponibles=3,
        fecha_expiracion=datetime(2026, 12, 1, 23, 59, 59, tzinfo=SANTIAGO),
    )


def test_listar_alumnos_activos_cuenta_una_vez_por_alumno():
    filas = [
        (_suscripcion_activa(3, 10), _alumno(3, "Ana"), _plan(2, "Plan Full", 40000)),
        # Misma alumna con otra suscripción vigente: no se cuenta dos veces.
        (_suscripcion_activa(3, 11), _alumno(3, "Ana"), _plan(6, "Plan Básico", 25000)),
        (_suscripcion_activa(4, 12), _alumno(4, "Beto"), _plan(2, "Plan Full", 40000)),
    ]

    resultado = svc.listar_alumnos_activos(_SesionFalsa(filas), 1, limite=10)

    assert resultado["total"] == 2
    assert {a["nombre"] for a in resultado["alumnos"]} == {"Ana", "Beto"}


def test_la_base_de_activos_es_la_misma_que_usa_el_riesgo():
    fuente = (BACKEND / "app" / "services" / "dashboard_admin.py").read_text(
        encoding="utf-8")

    assert "def ids_alumnos_activos" in fuente
    assert 'Usuario.rol == "alumno"' in fuente
    assert "Usuario.es_prueba.is_(False)" in fuente
    assert 'Suscripcion.estado == "activo"' in fuente
    assert "vigente_hoy(Suscripcion.fecha_expiracion" in fuente


# ── Ocupación por clase: misma fórmula que la tarjeta ───────────────────────
class _ResultadoFalso:
    def __init__(self, filas=None, scalar=None):
        self._filas = filas or []
        self._scalar = scalar

    def fetchall(self):
        return self._filas

    def scalar(self):
        return self._scalar


class _SesionOcupacion:
    def __init__(self, filas, sin_cupo):
        self.filas = filas
        self.sin_cupo = sin_cupo
        self.llamadas = 0

    def execute(self, *args, **kwargs):
        self.llamadas += 1
        if self.llamadas == 1:
            return _ResultadoFalso(filas=self.filas)
        return _ResultadoFalso(scalar=self.sin_cupo)


def test_ocupacion_por_clase_suma_asistentes_y_cupos():
    filas = [
        SimpleNamespace(id=1, fecha=date(2026, 11, 2), hora_inicio=time(18, 0),
                        disciplina="CrossFit", coach="Ana", cupo_maximo=10,
                        asistentes=4),
        SimpleNamespace(id=2, fecha=date(2026, 11, 3), hora_inicio=time(19, 0),
                        disciplina="CrossFit", coach="Ana", cupo_maximo=10,
                        asistentes=1),
    ]

    resultado = svc.ocupacion_mes_por_clase(
        _SesionOcupacion(filas, sin_cupo=7), 1, anio=2026, mes=11)

    assert resultado["asistentes"] == 5
    assert resultado["cupo"] == 20
    assert resultado["total_pct"] == 25.0
    assert resultado["clases_realizadas"] == 2
    assert resultado["clases_con_asistencia"] == 2
    assert resultado["clases_sin_cupo"] == 7
    # Más reciente primero.
    assert [c["pct"] for c in resultado["clases"]] == [10.0, 40.0]
    assert resultado["clases"][0]["hora_inicio"] == "19:00"


def test_ocupacion_por_clase_solo_lista_clases_con_asistencia_y_ordena_reciente():
    filas = [
        SimpleNamespace(id=1, fecha=date(2026, 11, 2), hora_inicio=time(18, 0),
                        disciplina="CrossFit", coach="Ana", cupo_maximo=10,
                        asistentes=4),
        SimpleNamespace(id=2, fecha=date(2026, 11, 3), hora_inicio=time(19, 0),
                        disciplina="CrossFit", coach="Ana", cupo_maximo=10,
                        asistentes=0),
        SimpleNamespace(id=3, fecha=date(2026, 11, 4), hora_inicio=time(20, 0),
                        disciplina="CrossFit", coach="Ana", cupo_maximo=10,
                        asistentes=2),
    ]

    resultado = svc.ocupacion_mes_por_clase(
        _SesionOcupacion(filas, sin_cupo=7), 1, anio=2026, mes=11)

    assert resultado["clases_realizadas"] == 3
    assert resultado["clases_con_asistencia"] == 2
    assert resultado["asistentes"] == 6
    assert resultado["cupo"] == 30
    assert resultado["total_pct"] == 20.0
    assert [c["fecha"] for c in resultado["clases"]] == [
        "2026-11-04", "2026-11-02"]
    assert all(c["asistentes"] > 0 for c in resultado["clases"])


def test_ocupacion_por_clase_sin_asistencia_devuelve_lista_vacia_y_totales():
    filas = [
        SimpleNamespace(id=1, fecha=date(2026, 11, 2), hora_inicio=time(18, 0),
                        disciplina="CrossFit", coach="Ana", cupo_maximo=10,
                        asistentes=0),
        SimpleNamespace(id=2, fecha=date(2026, 11, 3), hora_inicio=time(19, 0),
                        disciplina="CrossFit", coach="Ana", cupo_maximo=15,
                        asistentes=0),
    ]

    resultado = svc.ocupacion_mes_por_clase(
        _SesionOcupacion(filas, sin_cupo=7), 1, anio=2026, mes=11)

    assert resultado["clases"] == []
    assert resultado["clases_realizadas"] == 2
    assert resultado["clases_con_asistencia"] == 0
    assert resultado["asistentes"] == 0
    assert resultado["cupo"] == 25
    assert resultado["total_pct"] is None
    assert resultado["clases_sin_cupo"] == 7


# ── Cuentas de prueba (es_prueba) fuera de las cifras de NEGOCIO ────────────
def test_es_pago_de_negocio_por_la_cuenta_del_pagador():
    # Sin usuario asociado (dato viejo/huerfano) el cobro SE CONSERVA.
    assert svc.es_pago_de_negocio(None) is True
    assert svc.es_pago_de_negocio(False) is True
    assert svc.es_pago_de_negocio(True) is False


def test_predicado_sql_conserva_sin_usuario_y_excluye_prueba():
    sql = str(svc._pagador_no_es_prueba())
    assert "usuarios.id IS NULL" in sql
    assert "usuarios.es_prueba IS false" in sql


def _motor_negocio(tmp_path):
    """SQLite temporal con las tablas que leen las cifras del mes.

    Clona las columnas de los modelos (sin FKs ni CHECKs y con JSONB -> TEXT)
    para que las consultas ORM del servicio corran tal cual.
    """
    from sqlalchemy import Column, MetaData, Table, Text, create_engine
    from sqlalchemy.dialects.postgresql import JSONB
    from sqlalchemy.pool import NullPool

    from app.models.pago import Pago
    # El plan del saldo de un plan diferido se resuelve con un LEFT JOIN a
    # `pagos_diferidos` (migración 106): la tabla se crea igual que las demás.
    from app.models.pago_diferido import PagoDiferido
    from app.models.pedido import Pedido
    from app.models.plan import Plan
    from app.models.solicitud_plan import SolicitudPlan
    from app.models.suscripcion import Suscripcion
    from app.models.transaccion_financiera import TransaccionFinanciera
    from app.models.usuario import Usuario

    engine = create_engine(f"sqlite:///{tmp_path / 'negocio.sqlite'}",
                           poolclass=NullPool)
    metadatos = MetaData()
    for modelo in (Usuario, Plan, SolicitudPlan, Pago, PagoDiferido, Pedido,
                   Suscripcion, TransaccionFinanciera):
        columnas = [
            Column(col.name,
                   Text() if isinstance(col.type, JSONB) else col.type,
                   primary_key=col.primary_key, nullable=True)
            for col in modelo.__table__.columns
        ]
        Table(modelo.__tablename__, metadatos, *columnas)
    metadatos.create_all(engine)
    return engine


def _sembrar_negocio(engine):
    from sqlalchemy import text

    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO usuarios (id, tenant_id, nombre, correo, es_prueba) "
            "VALUES (1, 1, 'Alumno Real', 'real@box.test', 0),"
            "       (2, 1, 'Cuenta Prueba', 'prueba@box.test', 1)"))
        conn.execute(text(
            "INSERT INTO planes (id, tenant_id, nombre, precio_clp) "
            "VALUES (10, 1, 'Mensual', 30000)"))
        conn.execute(text(
            "INSERT INTO solicitudes_planes (id, tenant_id, alumno_id, plan_id) "
            "VALUES (100, 1, 1, 10), (101, 1, 2, 10)"))
        conn.execute(text(
            "INSERT INTO pagos (id, tenant_id, usuario_id, concepto, "
            " referencia_tipo, referencia_id, monto_clp, moneda, estado, "
            " proveedor, external_reference, pagado_en) VALUES "
            "(1000, 1, 1, 'membresia', 'solicitud_plan', 100, 30000, 'CLP', "
            " 'aprobado', 'mercadopago', 'ext-1000', '2026-11-10 12:00:00'),"
            "(1001, 1, 2, 'membresia', 'solicitud_plan', 100, 99000, 'CLP', "
            " 'aprobado', 'mercadopago', 'ext-1001', '2026-11-11 12:00:00'),"
            "(1002, 1, 999, 'membresia', 'solicitud_plan', 100, 5000, 'CLP', "
            " 'aprobado', 'mercadopago', 'ext-1002', '2026-11-12 12:00:00')"))
        # Membresías vendidas (Parte 1): transacciones ingreso/membresía reales.
        # 1) real por solicitud 100 -> SUMA (plan Mensual)
        # 2) solicitud 101 de cuenta es_prueba -> FUERA
        # 3) sin referencia -> SUMA (agrupada "Sin plan")
        conn.execute(text(
            "INSERT INTO transacciones_financieras "
            "(id, tenant_id, tipo, categoria, monto, descripcion, "
            " referencia_tipo, referencia_id, fecha, created_at) VALUES "
            "(1, 1, 'ingreso', 'membresia', 30000, 'real', "
            " 'solicitud_plan', 100, '2026-11-10', '2026-11-10 12:00:00'),"
            "(2, 1, 'ingreso', 'membresia', 99000, 'prueba', "
            " 'solicitud_plan', 101, '2026-11-11', '2026-11-11 12:00:00'),"
            "(3, 1, 'ingreso', 'membresia', 5000, 'sin ref', "
            " NULL, NULL, '2026-11-12', '2026-11-12 12:00:00')"))
def test_integracion_resumen_mes_excluye_solo_las_cuentas_de_prueba(tmp_path):
    from sqlalchemy.orm import Session

    engine = _motor_negocio(tmp_path)
    _sembrar_negocio(engine)
    session = Session(bind=engine)
    try:
        resumen = svc.resumen_ingreso_mes(session, 1, anio=2026, mes=11)
        pagos = {p["pago_id"]: p for p in resumen["pagos"]}
        # El cobro de la cuenta de prueba (1001) NO aparece; el del alumno real
        # (1000) y el que no tiene usuario (1002, fila huerfana) SI.
        assert set(pagos) == {1000, 1002}
        assert pagos[1000]["alumno_id"] == 1
        assert pagos[1002]["alumno_id"] == 999
        assert pagos[1002]["nombre"] == "Alumno #999"
        # El total del mes excluye SOLO los de prueba (30000 + 5000).
        assert resumen["total_clp"] == 35000
        assert resumen["total_membresia_clp"] == 35000
        assert resumen["total_bazar_clp"] == 0
        assert resumen["cantidad"] == 2
    finally:
        session.close()
        engine.dispose()


def test_integracion_ranking_mes_excluye_la_cuenta_de_prueba(tmp_path, monkeypatch):
    from sqlalchemy.orm import Session

    engine = _motor_negocio(tmp_path)
    _sembrar_negocio(engine)
    # `cargas_sin_cobro` usa `AT TIME ZONE` (Postgres): se aísla en la prueba
    # SQLite; su comportamiento real se cubre en el test de integración TEST.
    monkeypatch.setattr(svc, "cargas_sin_cobro", lambda *a, **k: 0)
    session = Session(bind=engine)
    try:
        ranking = svc.ranking_planes_mes(session, 1, anio=2026, mes=11)
        # 2 membresías vendidas: real (plan Mensual, 30.000) + sin referencia
        # (agrupada "Sin plan", 5.000). La cuenta es_prueba NO suma.
        assert ranking["total_altas"] == 2
        assert ranking["monto"] == 35000.0
        assert ranking["cargas_sin_cobro"] == 0
        por_plan = {p["plan_nombre"]: p for p in ranking["planes"]}
        assert por_plan["Mensual"]["plan_id"] == 10
        assert por_plan["Mensual"]["altas"] == 1
        assert por_plan["Mensual"]["total_clp"] == 30000
        assert por_plan["Sin plan"]["altas"] == 1
        assert por_plan["Sin plan"]["total_clp"] == 5000
    finally:
        session.close()
        engine.dispose()


def test_integracion_resumen_mes_no_cuenta_la_cortesia_como_cobro(tmp_path):
    """La cortesía ($0 con medio `cortesia`) sigue en la lista pero NO es un cobro.

    Camino completo `pagos` → `_cargar_pagos_mes` → `resumir_ingreso_mes`: la
    fila de la cortesía viaja en `pagos` (marcada `es_cortesia`), el total en
    plata no cambia y ni la cantidad del mes ni la del día la cuentan.
    """
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    engine = _motor_negocio(tmp_path)
    _sembrar_negocio(engine)
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO pagos (id, tenant_id, usuario_id, concepto, "
            " referencia_tipo, referencia_id, monto_clp, moneda, estado, "
            " proveedor, origen, metodo_pago, tipo_pago, external_reference, "
            " pagado_en) VALUES "
            "(1010, 1, 1, 'membresia', 'suscripcion', 500, 0, 'CLP', 'aprobado', "
            " 'manual_admin', 'manual_admin', 'cortesia', 'cortesia', "
            " 'manual:cortesia-1010', '2026-11-13 12:00:00')"))
    session = Session(bind=engine)
    try:
        resumen = svc.resumen_ingreso_mes(session, 1, anio=2026, mes=11)
        pagos = {p["pago_id"]: p for p in resumen["pagos"]}
        # La cortesía SIGUE en la lista del mes, marcada como cortesía.
        assert 1010 in pagos
        assert pagos[1010]["monto_clp"] == 0
        assert pagos[1010]["es_cortesia"] is True
        assert pagos[1010]["medio_pago"] == "Cortesía"
        # Los cobros reales (1000 y 1002) salen marcados como cobro.
        assert pagos[1000]["es_cortesia"] is False
        assert pagos[1002]["es_cortesia"] is False
        # Cantidad y total del mes: la cortesía no suma a ninguno (total ya era $0).
        assert resumen["cantidad"] == 2
        assert resumen["total_clp"] == 35000
        dias = {d["fecha"]: d for d in resumen["dias"]}
        assert dias["2026-11-13"] == {
            "fecha": "2026-11-13", "total_clp": 0, "cantidad": 0}
        assert dias["2026-11-10"]["cantidad"] == 1
        assert dias["2026-11-12"]["cantidad"] == 1
    finally:
        session.close()
        engine.dispose()