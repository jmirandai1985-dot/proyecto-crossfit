"""Unitarios aislados (sin red, sin TEST DB): membresías vendidas y alumnos activos.

Parte 1 de la auditoría de cifras. Fija las dos definiciones acordadas:

  1. MEMBRESÍA VENDIDA = fila de `transacciones_financieras` con tipo `ingreso`
     y categoría `membresia` que pasa `sql_transaccion_real` (excluye cuentas
     `es_prueba`). El plan se resuelve por la referencia (suscripción o
     solicitud, mismo CTE que `/kpis/financiero`). `cargas_sin_cobro` son las
     suscripciones comerciales del período SIN transacción de membresía: se
     informan aparte y nunca se suman.
  2. ALUMNO ACTIVO = rol alumno, usuario `estado='activo'`, `NOT es_prueba`, con
     suscripción `activo` vigente hoy (día de Chile) de CUALQUIER plan EXCEPTO
     el "Pase de regreso" (`NOMBRE_PLAN_PASE`). Los planes especiales de
     migración (precio 0, `es_comercial=false`) SÍ cuentan. Fuente única:
     `dashboard_admin.ids_alumnos_activos` / `listar_alumnos_activos`.

Se corre sin base externa: SQLite en memoria (con una función `timezone`
registrada para el predicado `vigente_hoy`).

    cd backend
    $env:ENVIRONMENT='test'; $env:EMAIL_MODO='noop'
    py -3.12 -m pytest tests/test_membresias_vendidas_activos_unit.py -q --noconftest
"""
import sys
from datetime import date
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import app.models  # noqa: E402,F401  (registra todos los mappers)
from app.services import dashboard_admin as dashboard  # noqa: E402
from app.services import metricas_service as metricas  # noqa: E402
from app.services.beneficios_service import NOMBRE_PLAN_PASE  # noqa: E402
from app.services.metricas_service import FRAGMENTOS_PLAN_PRUEBA  # noqa: E402


# ── Infraestructura: SQLite en memoria con las columnas de los modelos ───────
def _motor():
    from sqlalchemy import Column, MetaData, Table, Text, create_engine, event
    from sqlalchemy.dialects.postgresql import JSONB
    from sqlalchemy.pool import StaticPool

    from app.models.pago import Pago
    from app.models.pedido import Pedido
    from app.models.plan import Plan
    from app.models.solicitud_plan import SolicitudPlan
    from app.models.suscripcion import Suscripcion
    from app.models.transaccion_financiera import TransaccionFinanciera
    from app.models.usuario import Usuario

    engine = create_engine("sqlite://", poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def _registrar_timezone(dbapi_connection, _record):  # noqa: ANN001
        # `vigente_hoy` usa `func.date(func.timezone('America/Santiago', col))`.
        # En SQLite las fechas se guardan ya como texto local: `timezone` devuelve
        # el valor tal cual y `date()` extrae YYYY-MM-DD.
        dbapi_connection.create_function(
            "timezone", 2, lambda _tz, valor: valor)

    metadata = MetaData()
    for modelo in (Usuario, Plan, SolicitudPlan, Pago, Pedido, Suscripcion,
                   TransaccionFinanciera):
        columnas = [
            Column(col.name,
                   Text() if isinstance(col.type, JSONB) else col.type,
                   primary_key=col.primary_key, nullable=True)
            for col in modelo.__table__.columns
        ]
        Table(modelo.__tablename__, metadata, *columnas)
    metadata.create_all(engine)
    return engine


# ── 1. Membresías vendidas (transacciones_financieras) ───────────────────────
def _sembrar_membresias(engine):
    from sqlalchemy import text

    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO usuarios (id, tenant_id, nombre, correo, es_prueba, rol, estado) VALUES "
            "(1, 1, 'Ana Real', 'ana@t.local', 0, 'alumno', 'activo'),"
            "(2, 1, 'Cuenta Prueba', 'prueba@t.local', 1, 'alumno', 'activo'),"
            "(3, 1, 'Beto Sin Cobro', 'beto@t.local', 0, 'alumno', 'activo')"))
        conn.execute(text(
            "INSERT INTO planes (id, tenant_id, nombre, precio_clp) VALUES "
            "(10, 1, 'Plan Full', 30000),"
            "(11, 1, 'Plan Básico', 25000)"))
        conn.execute(text(
            "INSERT INTO solicitudes_planes (id, tenant_id, alumno_id, plan_id) VALUES "
            "(100, 1, 1, 11)"))
        conn.execute(text(
            "INSERT INTO suscripciones (id, tenant_id, usuario_id, plan_id, estado, fecha_inicio, fecha_expiracion) VALUES "
            "(1, 1, 1, 10, 'activo', '2026-11-01 12:00:00', '2026-12-31 12:00:00'),"
            "(2, 1, 2, 10, 'activo', '2026-11-01 12:00:00', '2026-12-31 12:00:00'),"
            "(3, 1, 3, 11, 'activo', '2026-11-01 12:00:00', '2026-12-31 12:00:00')"))
        # tx con transacción (real, referencia suscripción); es_prueba excluida;
        # compra en cola (referencia solicitud); ingreso sin referencia;
        # matrícula/egreso/otro mes NO son membresías vendidas de noviembre.
        conn.execute(text(
            "INSERT INTO transacciones_financieras "
            "(id, tenant_id, tipo, categoria, monto, descripcion, referencia_tipo, referencia_id, fecha, created_at) VALUES "
            "(1, 1, 'ingreso', 'membresia', 30000, 'tx1', 'suscripcion', 1, '2026-11-10', '2026-11-10 10:00:00'),"
            "(2, 1, 'ingreso', 'membresia', 30000, 'tx-prueba', 'suscripcion', 2, '2026-11-11', '2026-11-11 10:00:00'),"
            "(3, 1, 'ingreso', 'membresia', 25000, 'tx-cola', 'solicitud_plan', 100, '2026-11-12', '2026-11-12 10:00:00'),"
            "(4, 1, 'ingreso', 'membresia', 15000, 'tx-sin-ref', NULL, NULL, '2026-11-13', '2026-11-13 10:00:00'),"
            "(5, 1, 'ingreso', 'matricula', 8000, 'tx-matricula', NULL, NULL, '2026-11-14', '2026-11-14 10:00:00'),"
            "(6, 1, 'egreso', 'membresia', 9999, 'tx-egreso', NULL, NULL, '2026-11-15', '2026-11-15 10:00:00'),"
            "(7, 1, 'ingreso', 'membresia', 40000, 'tx-otro-mes', 'suscripcion', 1, '2026-12-01', '2026-12-01 10:00:00')"))


@pytest.fixture()
def motor_membresias():
    engine = _motor()
    _sembrar_membresias(engine)
    yield engine
    engine.dispose()


def test_membresias_vendidas_cuenta_transacciones_reales_del_periodo(motor_membresias):
    from sqlalchemy.orm import Session

    with Session(bind=motor_membresias) as db:
        resultado = metricas.membresias_vendidas(
            db, 1, date(2026, 11, 1), date(2026, 11, 30))

    # 3 ventas: tx1 (suscripción) + tx3 (solicitud en cola) + tx4 (sin ref).
    # Quedan fuera: tx2 (es_prueba), tx5 (matrícula), tx6 (egreso), tx7 (otro mes).
    assert resultado["n"] == 3
    assert resultado["monto"] == 70000.0
    assert sum(f["monto"] for f in resultado["filas"]) == resultado["monto"]
    assert len(resultado["filas"]) == 3

    por_plan = {p["plan_nombre"]: p for p in resultado["planes"]}
    assert por_plan["Plan Full"]["n"] == 1
    assert por_plan["Plan Full"]["monto"] == 30000.0
    assert por_plan["Plan Básico"]["n"] == 1          # resuelto por la solicitud
    assert por_plan["Plan Básico"]["monto"] == 25000.0
    assert por_plan["Sin plan"]["n"] == 1             # no tiene referencia válida
    assert por_plan["Sin plan"]["monto"] == 15000.0
    assert all(p["porcentaje"] == round(1 / 3 * 100, 1)
               for p in resultado["planes"])

    # La venta de la cuenta es_prueba no aparece en el detalle.
    assert all(f["alumno"] != "Cuenta Prueba" for f in resultado["filas"])


def test_membresias_vendidas_sin_transacciones_devuelve_cero(motor_membresias):
    """Una suscripción SIN transacción (carga sin cobro) no es una membresía vendida."""
    from sqlalchemy.orm import Session

    with Session(bind=motor_membresias) as db:
        resultado = metricas.membresias_vendidas(
            db, 1, date(2027, 1, 1), date(2027, 1, 31))

    assert resultado == {"n": 0, "monto": 0.0, "planes": [], "filas": []}


def test_membresias_vendidas_usa_el_predicado_unico_y_el_cte_compartido():
    fuente = (BACKEND / "app" / "services" / "metricas_service.py").read_text(
        encoding="utf-8")
    assert "WITH {sql_cte_tx_plan_membresia()}" in fuente
    assert "def sql_membresia_vendida(" in fuente
    assert "def sql_cte_tx_plan_membresia(" in fuente
    sql = metricas.sql_cte_tx_plan_membresia()
    assert "tx_plan AS (" in sql
    assert "referencia_tipo = 'suscripcion'" in sql
    assert "referencia_tipo = 'solicitud_plan'" in sql
    assert "t.tipo = 'ingreso'" in sql
    assert "t.categoria = 'membresia'" in sql
    assert "NOT EXISTS" in sql and "u.es_prueba = true" in sql
    # El CTE de `/kpis/financiero` se reutiliza (no se duplica en kpis.py).
    kpis_src = (BACKEND / "app" / "api" / "v1" / "kpis.py").read_text(
        encoding="utf-8")
    assert "sql_cte_tx_plan_membresia()" in kpis_src
    assert "tx_plan AS (" not in kpis_src


# ── 2. Cargas sin cobro (suscripciones comerciales sin transacción) ──────────
class _DbFalsa:
    def __init__(self, escalar=0):
        self.escalar = escalar
        self.consultas = []

    def execute(self, sentencia, params=None):
        self.consultas.append((str(sentencia), dict(params or {})))
        return self

    def scalar(self):
        return self.escalar


def test_cargas_sin_cobro_devuelve_el_conteo_y_usa_la_definicion_comercial():
    db = _DbFalsa(escalar=2)
    assert metricas.cargas_sin_cobro(
        db, 1, date(2026, 11, 1), date(2026, 11, 30)) == 2

    sql, params = db.consultas[0]
    assert "FROM suscripciones s" in sql
    assert "u.rol = 'alumno'" in sql
    assert "NOT u.es_prueba" in sql
    assert "p.precio_clp > 0" in sql
    for fragmento in FRAGMENTOS_PLAN_PRUEBA:
        assert f"LOWER(p.nombre) NOT LIKE '%{fragmento}%'" in sql
    assert "NOT EXISTS" in sql
    assert "transacciones_financieras t" in sql
    assert "t.referencia_tipo = 'suscripcion'" in sql
    assert "t.referencia_id = s.id" in sql
    assert "t.tipo = 'ingreso'" in sql and "t.categoria = 'membresia'" in sql
    assert "America/Santiago" in sql           # período en día chileno
    assert params == {"tid": 1, "desde": date(2026, 11, 1),
                      "hasta": date(2026, 11, 30)}


def test_cargas_sin_cobro_sin_dato_devuelve_cero():
    assert metricas.cargas_sin_cobro(_DbFalsa(escalar=None), 1,
                                     date(2026, 11, 1), date(2026, 11, 30)) == 0
    assert metricas.cargas_sin_cobro(_DbFalsa(escalar=0), 1,
                                     date(2026, 11, 1), date(2026, 11, 30)) == 0


# ── 3. Alumnos activos: una sola regla (dashboard_admin) ─────────────────────
def _sembrar_activos(engine):
    from sqlalchemy import text

    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO usuarios (id, tenant_id, nombre, correo, es_prueba, rol, estado, created_at) VALUES "
            "(1, 1, 'Comercial', 'c@t.local', 0, 'alumno', 'activo', '2026-01-01 12:00:00'),"
            "(2, 1, 'Migracion', 'm@t.local', 0, 'alumno', 'activo', '2026-01-01 12:00:00'),"
            "(8, 1, 'PaseYComercial', 'pc@t.local', 0, 'alumno', 'activo', '2026-01-01 12:00:00'),"
            "(3, 1, 'SoloPase', 'p@t.local', 0, 'alumno', 'activo', '2026-01-01 12:00:00'),"
            "(4, 1, 'CuentaPrueba', 'x@t.local', 1, 'alumno', 'activo', '2026-01-01 12:00:00'),"
            "(5, 1, 'SuscVencida', 'v@t.local', 0, 'alumno', 'activo', '2026-01-01 12:00:00'),"
            "(6, 1, 'Expirada', 'e@t.local', 0, 'alumno', 'activo', '2026-01-01 12:00:00'),"
            "(7, 1, 'Futura', 'f@t.local', 0, 'alumno', 'activo', '2026-01-01 12:00:00'),"
            "(9, 1, 'UsuarioBaja', 'b@t.local', 0, 'alumno', 'baja', '2026-01-01 12:00:00'),"
            "(10, 2, 'OtroTenant', 'o@t.local', 0, 'alumno', 'activo', '2026-01-01 12:00:00')"))
        conn.execute(text(
            "INSERT INTO planes (id, tenant_id, nombre, precio_clp, es_comercial) VALUES "
            "(20, 1, 'Plan Full', 40000, 1),"
            "(21, 1, 'Plan Migracion', 0, 0),"
            f"(22, 1, '{NOMBRE_PLAN_PASE}', 0, 0),"
            "(23, 2, 'Plan Otro', 40000, 1)"))
        conn.execute(text(
            "INSERT INTO suscripciones (id, tenant_id, usuario_id, plan_id, estado, fecha_inicio, fecha_expiracion) VALUES "
            "(1, 1, 1, 20, 'activo', '2026-12-10 12:00:00', '2026-12-31 12:00:00'),"
            "(2, 1, 2, 21, 'activo', '2026-12-10 12:00:00', '2026-12-31 12:00:00'),"
            "(3, 1, 3, 22, 'activo', '2026-12-10 12:00:00', '2026-12-31 12:00:00'),"
            "(4, 1, 4, 20, 'activo', '2026-12-10 12:00:00', '2026-12-31 12:00:00'),"
            "(5, 1, 5, 20, 'vencido', '2026-12-10 12:00:00', '2026-12-31 12:00:00'),"
            "(6, 1, 6, 20, 'activo', '2026-11-01 12:00:00', '2026-12-17 23:59:00'),"
            "(7, 1, 7, 20, 'activo', '2026-12-19 00:00:00', '2026-12-31 12:00:00'),"
            "(8, 1, 8, 22, 'activo', '2026-12-10 12:00:00', '2026-12-31 12:00:00'),"
            "(9, 1, 8, 20, 'activo', '2026-12-10 12:00:00', '2026-12-31 12:00:00'),"
            "(10, 1, 9, 20, 'activo', '2026-12-10 12:00:00', '2026-12-31 12:00:00'),"
            "(11, 2, 10, 23, 'activo', '2026-12-10 12:00:00', '2026-12-31 12:00:00')"))


@pytest.fixture()
def motor_activos():
    engine = _motor()
    _sembrar_activos(engine)
    yield engine
    engine.dispose()


def test_activos_excluye_pase_prueba_vencida_y_futura(motor_activos):
    from sqlalchemy.orm import Session

    hoy = date(2026, 12, 18)
    with Session(bind=motor_activos) as db:
        ids = dashboard.ids_alumnos_activos(db, 1, hoy=hoy)
        listado = dashboard.listar_alumnos_activos(db, 1, limite=10, hoy=hoy)

    # Quedan: Comercial (plan comercial), Migracion (plan especial: precio 0,
    # es_comercial=false) y PaseYComercial (su plan comercial vigente cuenta).
    assert ids == {1, 2, 8}
    assert listado["total"] == 3
    assert {a["nombre"] for a in listado["alumnos"]} == {
        "Comercial", "Migracion", "PaseYComercial"}


def test_activos_deduplica_por_alumno(motor_activos):
    from sqlalchemy.orm import Session

    hoy = date(2026, 12, 18)
    with Session(bind=motor_activos) as db:
        listado = dashboard.listar_alumnos_activos(db, 1, limite=10, hoy=hoy)
    ids = [a["id"] for a in listado["alumnos"]]
    assert len(ids) == len(set(ids)) == 3


def test_la_regla_de_activos_reutiliza_el_nombre_del_pase():
    assert NOMBRE_PLAN_PASE == "Pase de regreso"
    fuente_estados = (BACKEND / "app" / "core" / "estados.py").read_text(encoding="utf-8")
    assert 'NOMBRE_PLAN_PASE: Final[str] = "Pase de regreso"' in fuente_estados
    assert "def plan_no_es_pase(" in fuente_estados
    assert "!= NOMBRE_PLAN_PASE" in fuente_estados
    fuente = (BACKEND / "app" / "services" / "dashboard_admin.py").read_text(
        encoding="utf-8")
    assert "from app.core.estados import NOMBRE_PLAN_PASE, plan_no_es_pase" in fuente
    assert "def _no_es_plan_del_pase(" in fuente
    assert "return plan_no_es_pase(columna_nombre)" in fuente
    assert "== NOMBRE_PLAN_PASE" in fuente
