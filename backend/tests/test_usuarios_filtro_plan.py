"""Filtro por plan vigente y conteos de los chips del padrón (SIN BD ni red).

Qué fija este archivo
---------------------
  A. `GET /usuarios/?plan=con|vencido|sin`: `con` y `sin` usan EXISTS / NOT EXISTS
     de una suscripción `estado='activo'` y vigente HOY con `vigente_hoy(...)` — la
     MISMA regla que `ids_alumnos_activos` (tarjeta "Alumnos activos" del Dashboard).
     `vencido` = tuvo un plan real (estado ∉ pendiente/rechazado) con expiración
     pasada, sin plan vigente hoy ni futuro; ordena por la última expiración DESC.
     `sin` NO cambia y sigue incluyendo a los vencidos. Correlacionado al usuario y
     al tenant del token; sin `plan` no se agrega nada. El helper NO excluye
     `es_prueba`: lo controla el checkbox "Excluir cuentas de prueba" del padrón.
  B. `GET /usuarios/conteo-plan` devuelve `{todos, con_plan, vencidos, sin_plan}` en
     UNA sola consulta con agregados condicionales, scoped al tenant del token, con
     la misma base del padrón (rol alumno, sin bajas por defecto) y los mismos filtros
     (estado, excluir_prueba, alta). `sin_plan` sigue siendo `todos - con_plan`
     (incluye a los vencidos; los chips no suman). El query `tenant_id` se ignora.
     `alta=mes_sin_migracion` aplica la definición de NUEVO del Dashboard: creado
     en el mes, no migrado y con pago real o plan Prueba (compatible con
     `alta=mes`, que sigue incluyendo todas las fichas creadas en el mes).
  C. El endpoint se declara ANTES de `/{usuario_id}` (si no, FastAPI lo confunde con
     un id y responde 422).

Correr (aislado, desde backend):
    py -3.12 -m pytest tests/test_usuarios_filtro_plan.py -q -rs --noconftest
"""
import sys
from datetime import date, datetime
from pathlib import Path

from fastapi import Response
from sqlalchemy.dialects import postgresql

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1.usuarios import (  # noqa: E402
    contar_alumnos_por_plan, listar_usuarios,
)
from app.core.estados import es_suscripcion_prueba_vigente  # noqa: E402
from app.utils.santiago import SANTIAGO  # noqa: E402

TENANT = 1
ADMIN = {"usuario_id": 1001, "tenant_id": TENANT, "rol": "administrador"}
FILAS = [{"id": 11}, {"id": 12}]


def _sql(expr) -> str:
    return str(expr.compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


class QueryFalsa:
    """Query mínima: anota los filtros y devuelve filas/conteos fijos."""

    def __init__(self, resultado=(2, 1, 0), filas=None):
        self.resultado = resultado
        self.filas = filas if filas is not None else list(FILAS)
        self.filtros = []
        self.ordenes = []

    def filter(self, *expresiones):
        self.filtros.extend(expresiones)
        return self

    def count(self):
        return len(self.filas)

    def order_by(self, *columnas, **kwargs):
        self.ordenes.extend(columnas)
        return self

    def offset(self, n):
        return self

    def limit(self, n):
        return self

    def all(self):
        return list(self.filas)

    def one(self):
        return self.resultado


class SesionFalsa:
    """Sesión mínima: guarda cada query armada (y sus argumentos)."""

    def __init__(self, resultado=(2, 1, 0), filas=None):
        self.resultado = resultado
        self.filas = filas
        self.queries = []
        self.args = []

    def query(self, *args):
        self.args.append(args)
        q = QueryFalsa(resultado=self.resultado, filas=self.filas)
        self.queries.append(q)
        return q


def _listar(plan=None, tenant_query=None, **overrides):
    db = SesionFalsa()
    response = Response()
    args = {
        "response": response,
        "tenant_id": tenant_query,
        "skip": 0, "limit": 100, "activo": None, "rol": "alumno",
        "buscar": None, "estado": None, "alta": None,
        "con_membresia": False, "excluir_prueba": False, "plan": plan,
        "con_beneficios": False, "db": db, "current_user": ADMIN,
    }
    args.update(overrides)
    filas = listar_usuarios(**args)
    return filas, db.queries[-1].filtros, response


def _contar(**overrides):
    db = SesionFalsa(resultado=overrides.pop("resultado", (34, 25, 7, 0, 0, 0)))
    args = {
        "tenant_id": None, "estado": None, "alta": None, "excluir_prueba": False,
        "db": db, "current_user": ADMIN,
    }
    args.update(overrides)
    body = contar_alumnos_por_plan(**args)
    return body, db


def _filtros_sql(filtros):
    return " && ".join(_sql(f) for f in filtros)


# ── A. Parámetro `plan` del listado ──────────────────────────────────────────
def test_a1_plan_con_agrega_exists_de_suscripcion_activa_vigente_hoy():
    _, filtros, _ = _listar(plan="con")
    sql = _filtros_sql(filtros)
    assert "EXISTS (SELECT" in sql
    assert "suscripciones.tenant_id = 1" in sql, "scoped al tenant del token"
    assert "suscripciones.usuario_id = usuarios.id" in sql, "correlacionado al usuario"
    assert "suscripciones.estado = 'activo'" in sql, "sólo suscripciones activas"
    assert "timezone('America/Santiago', suscripciones.fecha_expiracion)" in sql
    assert ">=" in sql, "vigente_hoy: día de vencimiento inclusivo en Chile"
    assert "timezone('America/Santiago', suscripciones.fecha_inicio)" in sql, (
        "vigente_hoy también exige que el plan ya haya empezado (misma regla que "
        "ids_alumnos_activos del Dashboard)")
    assert "<=" in sql, "vigente_hoy: fecha_inicio <= hoy en Chile"


def test_a2_plan_sin_es_not_exists():
    _, filtros, _ = _listar(plan="sin")
    sql = _filtros_sql(filtros)
    assert "EXISTS (SELECT" in sql
    assert "NOT" in sql, "plan=sin es la negación del EXISTS"
    assert "suscripciones.usuario_id = usuarios.id" in sql
    assert "suscripciones.estado = 'activo'" in sql


def test_a3_sin_plan_no_agrega_nada_ni_cambia_el_contrato():
    filas, filtros, response = _listar(plan=None)
    sql = _filtros_sql(filtros)
    assert "EXISTS" not in sql, "sin `plan` el listado queda idéntico a hoy"
    assert filas == FILAS
    assert response.headers["X-Total-Count"] == str(len(FILAS))


def test_a4_plan_invalido_en_llamada_directa_no_filtra_y_el_query_usa_literal():
    _, filtros, _ = _listar(plan="raro")
    assert "EXISTS" not in _filtros_sql(filtros)
    fuente = (BACKEND / "app/api/v1/usuarios.py").read_text(encoding="utf-8")
    assert ('plan: Optional[Literal["con", "sin", "vencido", "beneficio", '
            '"en_cola", "en_prueba"]] = Query(' in fuente), (
        "FastAPI valida con Literal: un valor raro en la URL da 422")


def test_a5_el_tenant_sale_del_token_y_no_del_query():
    _, filtros, _ = _listar(plan="con", tenant_query=999)
    sql = _filtros_sql(filtros)
    assert "usuarios.tenant_id = 1" in sql
    assert "suscripciones.tenant_id = 1" in sql
    assert "= 999" not in sql, "el tenant_id de query se ignora"


def test_a6_la_vigencia_reutiliza_el_helper_compartido():
    fuente = (BACKEND / "app/api/v1/usuarios.py").read_text(encoding="utf-8")
    assert "from app.core.estados import (ESTADOS_SUSCRIPCION_NUNCA_VIGENTES," in fuente
    assert "NOMBRE_PLAN_PRUEBA, da_acceso_hoy, dia_chile," in fuente
    assert "plan_es_prueba, vigente_hoy)" in fuente
    assert "vigente_hoy(Suscripcion.fecha_expiracion, Suscripcion.fecha_inicio, hoy=hoy)" in fuente, (
        "el chip Con plan tiene que usar la MISMA vigencia que Alumnos activos "
        "(expiración e inicio, con el hoy de Chile)")
    assert "hoy = hoy or hoy_santiago()" in fuente
    assert 'Suscripcion.estado == "activo"' in fuente


def test_a7b_plan_vencido_exige_plan_real_pasado_sin_vigente_ni_futuro():
    _, filtros, _ = _listar(plan="vencido")
    sql = _filtros_sql(filtros)
    assert "EXISTS (SELECT" in sql, "tuvo un plan real con expiración pasada"
    assert "suscripciones.usuario_id = usuarios.id" in sql
    assert "suscripciones.tenant_id = 1" in sql
    assert "suscripciones.estado NOT IN ('pendiente', 'rechazado', 'anulada')" in sql, (
        "pendiente/rechazado/anulada no son un plan real")
    assert "timezone('America/Santiago', suscripciones.fecha_expiracion)) < " in sql, (
        "la expiración ya pasó (día chileno anterior a hoy)")
    assert sql.count("EXISTS (SELECT") == 3, (
        "tuvo plan pasado + NOT vigente hoy + NOT plan futuro")
    assert sql.count("NOT (EXISTS (SELECT") == 2, (
        "ni plan vigente hoy ni plan futuro real")
    assert "timezone('America/Santiago', suscripciones.fecha_inicio)) > " in sql, (
        "descarta suscripciones futuras (fecha_inicio > hoy)")
    assert "suscripciones.estado = 'activo'" in sql, (
        "la vigencia de hoy usa el mismo helper que Con plan")


def test_a7c_plan_sin_no_cambia_y_sigue_incluyendo_vencidos():
    _, filtros_sin, _ = _listar(plan="sin")
    sql_sin = _filtros_sql(filtros_sin)
    assert "NOT (EXISTS" in sql_sin or "NOT EXISTS" in sql_sin or "NOT (" in sql_sin
    assert "fecha_inicio) > " not in sql_sin, "Sin plan no agrega el filtro Vencidos"
    assert "estado NOT IN ('pendiente', 'rechazado', 'anulada')" not in sql_sin


def test_a8_vencidos_ordena_por_la_expiracion_mas_reciente():
    db = SesionFalsa()
    response = Response()
    listar_usuarios(
        response=response, tenant_id=None, skip=0, limit=100, activo=None,
        rol="alumno", buscar=None, estado=None, alta=None, con_membresia=False,
        excluir_prueba=False, plan="vencido", db=db, current_user=ADMIN,
    )
    ordenes = db.queries[-1].ordenes
    assert ordenes, "plan=vencido debe definir un orden por vencimiento"
    sql_orden = _sql(ordenes[0])
    assert "max(suscripciones.fecha_expiracion)" in sql_orden
    assert "DESC" in sql_orden.upper()
    assert "usuarios.id" in _sql(ordenes[1]), "desempate estable para paginar"


def test_a7_listar_alta_mes_sin_migracion_excluye_migracion_y_conserva_mes():
    _, filtros_mes, _ = _listar(alta="mes")
    sql_mes = _filtros_sql(filtros_mes)
    assert "timezone('America/Santiago', usuarios.created_at)" in sql_mes
    assert "origen_adquisicion" not in sql_mes, "alta=mes conserva el contrato: todos los orígenes"

    _, filtros_sin, _ = _listar(alta="mes_sin_migracion")
    sql_sin = _filtros_sql(filtros_sin)
    assert "timezone('America/Santiago', usuarios.created_at)" in sql_sin
    assert "usuarios.origen_adquisicion IS NULL" in sql_sin, (
        "los orígenes NULL (cuentas anteriores al campo) sí cuentan")
    assert "usuarios.origen_adquisicion <> 'migracion'" in sql_sin
    # Definición NUEVO compartida con el Dashboard/Reportes/KPIs.
    assert "transacciones_financieras" in sql_sin
    assert "pagos pg" in sql_sin
    assert "LOWER(TRIM(pl.nombre)) = 'prueba'" in sql_sin

    _, filtros_raro, _ = _listar(alta="otro")
    assert "origen_adquisicion" not in _filtros_sql(filtros_raro)
    fuente = (BACKEND / "app/api/v1/usuarios.py").read_text(encoding="utf-8")
    assert 'alta: Optional[Literal["mes", "mes_sin_migracion"]] = Query(' in fuente


# ── A-bis. Chip "En prueba" ──────────────────────────────────────────────────
HOY_PRUEBA = date(2026, 12, 18)


def test_regla_pura_en_prueba_activa_vigente_de_plan_prueba():
    assert es_suscripcion_prueba_vigente(
        "activo", "Prueba", datetime(2026, 12, 18, 23, 59, tzinfo=SANTIAGO),
        hoy=HOY_PRUEBA) is True, "el día de vencimiento vale completo"
    assert es_suscripcion_prueba_vigente(
        "activo", "Prueba", datetime(2026, 12, 19, 0, 0, tzinfo=SANTIAGO),
        hoy=HOY_PRUEBA) is True
    assert es_suscripcion_prueba_vigente(
        "activo", "Prueba", date(2026, 12, 18), hoy=HOY_PRUEBA) is True


def test_regla_pura_en_prueba_no_cuenta_vencida_otro_plan_ni_estado():
    assert es_suscripcion_prueba_vigente(
        "activo", "Prueba", datetime(2026, 12, 17, 23, 59, tzinfo=SANTIAGO),
        hoy=HOY_PRUEBA) is False, "vencida -> no cuenta"
    assert es_suscripcion_prueba_vigente(
        "activo", "Prueba", date(2026, 12, 17), hoy=HOY_PRUEBA) is False
    assert es_suscripcion_prueba_vigente(
        "activo", "Plan Pago", date(2026, 12, 31), hoy=HOY_PRUEBA) is False, (
        "otro plan (aunque esté activo) -> no cuenta")
    assert es_suscripcion_prueba_vigente(
        "vencido", "Prueba", date(2026, 12, 31), hoy=HOY_PRUEBA) is False, (
        "el plan Prueba tiene que estar en estado activo")
    assert es_suscripcion_prueba_vigente(
        "activo", "Prueba", None, hoy=HOY_PRUEBA) is False


def test_regla_pura_en_prueba_convive_con_plan_pago_solo_si_prueba_sigue_activa():
    """Alumno con plan "Prueba" Y un plan pago: cuenta sólo si el de Prueba sigue activo."""
    assert es_suscripcion_prueba_vigente(
        "activo", "Prueba", date(2026, 12, 18), hoy=HOY_PRUEBA) is True
    assert es_suscripcion_prueba_vigente(
        "activo", "Prueba", date(2026, 12, 17), hoy=HOY_PRUEBA) is False
    assert es_suscripcion_prueba_vigente(
        "vencido", "Prueba", date(2026, 12, 31), hoy=HOY_PRUEBA) is False


def test_a9_plan_en_prueba_filtra_activo_plan_prueba_no_vencido_y_rol_alumno():
    _, filtros, _ = _listar(plan="en_prueba", tenant_query=999)
    sql = _filtros_sql(filtros)
    assert "usuarios.tenant_id = 1" in sql
    assert "usuarios.rol = 'alumno'" in sql, "sólo rol alumno, igual que el padrón"
    assert "suscripciones.tenant_id = 1" in sql, "mismo box (tenant del token)"
    assert "suscripciones.usuario_id = usuarios.id" in sql
    assert "suscripciones.estado = 'activo'" in sql
    assert "lower(trim(planes.nombre)) = 'prueba'" in sql, (
        "el plan Prueba se nombra con el helper único (app.core.estados.plan_es_prueba)")
    assert "planes.tenant_id = 1" in sql, "el plan Prueba es del mismo box"
    assert "timezone('America/Santiago', suscripciones.fecha_expiracion)" in sql
    assert ">=" in sql, "fecha_expiracion no vencida (día chileno, último día completo)"
    assert "= 999" not in sql, "el tenant_id de query se ignora"
    assert "usuarios.es_prueba" not in sql, "NO usa usuarios.es_prueba"


def test_a9b_en_prueba_respeta_excluir_prueba_como_los_demas_chips():
    _, filtros, _ = _listar(plan="en_prueba", excluir_prueba=True)
    sql = _filtros_sql(filtros)
    assert "usuarios.es_prueba IS false" in sql


# ── B. Endpoint de conteo ────────────────────────────────────────────────────
def test_b1_devuelve_todos_con_plan_vencidos_y_sin_plan():
    body, _ = _contar(resultado=(34, 25, 7, 5, 3, 4))
    assert body == {
        "todos": 34, "con_plan": 25, "vencidos": 7,
        "con_beneficio": 5, "en_cola": 3, "en_prueba": 4, "sin_plan": 9,
    }
    assert body["sin_plan"] >= body["vencidos"], (
        "Sin plan sigue incluyendo a los vencidos (los chips no suman)")


def test_b2_una_sola_consulta_con_agregados_condicionales():
    _, db = _contar()
    assert len(db.queries) == 1, "una sola consulta (sin N+1)"
    assert len(db.args) == 1
    todos, con_plan, vencidos, con_beneficio, en_cola, en_prueba = db.args[0]
    sql_todos = _sql(todos)
    sql_con_plan = _sql(con_plan)
    sql_vencidos = _sql(vencidos)
    sql_con_beneficio = _sql(con_beneficio)
    sql_en_cola = _sql(en_cola)
    sql_en_prueba = _sql(en_prueba)
    assert "count(usuarios.id)" in sql_todos
    assert "CASE WHEN (EXISTS" in sql_con_plan, "con_plan es un agregado condicional"
    assert "Prueba" not in sql_con_plan, (
        "Con plan NO cambia: sigue incluyendo también a los alumnos en prueba")
    assert "suscripciones.estado = 'activo'" in sql_con_plan
    assert "timezone('America/Santiago', suscripciones.fecha_expiracion)" in sql_con_plan
    assert "timezone('America/Santiago', suscripciones.fecha_inicio)" in sql_con_plan, (
        "el conteo de los chips usa la misma vigencia completa que el listado")
    assert "CASE WHEN (" in sql_vencidos and "EXISTS" in sql_vencidos, (
        "vencidos es otro agregado condicional en la MISMA consulta")
    assert "suscripciones.estado NOT IN ('pendiente', 'rechazado', 'anulada')" in sql_vencidos
    assert "NOT (EXISTS (SELECT" in sql_vencidos
    assert "timezone('America/Santiago', suscripciones.fecha_inicio)) > " in sql_vencidos
    assert "CASE WHEN (" in sql_con_beneficio, (
        "'Con beneficio' es otro agregado condicional de la MISMA consulta")
    assert "usuarios.descuento_convenio_pct > 0" in sql_con_beneficio
    assert "beneficios.estado = 'ofrecido'" in sql_con_beneficio
    assert "beneficios.vigente_hasta >" in sql_con_beneficio
    assert "CASE WHEN (" in sql_en_cola, (
        "'En cola' es otro agregado condicional de la MISMA consulta")
    assert "solicitudes_planes.estado = 'en_cola'" in sql_en_cola
    assert "CASE WHEN (EXISTS" in sql_en_prueba, (
        "'En prueba' es otro agregado condicional de la MISMA consulta")
    assert "suscripciones.estado = 'activo'" in sql_en_prueba
    assert "lower(trim(planes.nombre)) = 'prueba'" in sql_en_prueba
    assert "planes.tenant_id = 1" in sql_en_prueba
    assert "timezone('America/Santiago', suscripciones.fecha_expiracion)" in sql_en_prueba
    assert "es_prueba" not in sql_en_prueba, (
        "En prueba NO usa usuarios.es_prueba (eso son cuentas de prueba del equipo)")


def test_b3_base_del_padron_rol_alumno_sin_bajas_y_tenant_del_token():
    _, db = _contar(tenant_id=999, estado=None)
    sql = _filtros_sql(db.queries[0].filtros)
    assert "usuarios.tenant_id = 1" in sql
    assert "= 999" not in sql, "tenant_id de query ignorado"
    assert "usuarios.rol = 'alumno'" in sql
    assert "usuarios.estado != 'baja'" in sql, "sin estado, mismas bajas excluidas que el listado"


def test_b4_estado_explicito_reemplaza_la_exclusion_de_bajas():
    _, db = _contar(estado="baja")
    sql = _filtros_sql(db.queries[0].filtros)
    assert "usuarios.estado = 'baja'" in sql
    assert "usuarios.estado != 'baja'" not in sql


def test_b5_respeta_excluir_prueba_y_alta_del_mes():
    _, db = _contar(excluir_prueba=True, alta="mes")
    sql = _filtros_sql(db.queries[0].filtros)
    assert "usuarios.es_prueba IS false" in sql
    assert "timezone('America/Santiago', usuarios.created_at)" in sql
    assert "origen_adquisicion" not in sql, "alta=mes no filtra origen"


def test_b5b_alta_mes_sin_migracion_excluye_traspasos_en_el_conteo():
    _, db = _contar(alta="mes_sin_migracion")
    sql = _filtros_sql(db.queries[0].filtros)
    assert "timezone('America/Santiago', usuarios.created_at)" in sql
    assert "usuarios.origen_adquisicion IS NULL" in sql
    assert "usuarios.origen_adquisicion <> 'migracion'" in sql
    assert "transacciones_financieras" in sql


def test_b6_padron_vacio_y_sin_plan_no_negativo():
    body, _ = _contar(resultado=(0, 0, 0, 0, 0, 0))
    assert body == {
        "todos": 0, "con_plan": 0, "vencidos": 0,
        "con_beneficio": 0, "en_cola": 0, "en_prueba": 0, "sin_plan": 0,
    }
    body2, _ = _contar(resultado=(0, 5, 0, 0, 0, 1))
    assert body2 == {
        "todos": 0, "con_plan": 5, "vencidos": 0,
        "con_beneficio": 0, "en_cola": 0, "en_prueba": 1, "sin_plan": 0,
    }, "sin_plan nunca negativo"
    body3, _ = _contar(resultado=(2, 1, 1, 1, 1, 1))
    assert body3["sin_plan"] == 1 and body3["vencidos"] == 1
    assert body3["con_beneficio"] == 1 and body3["en_cola"] == 1
    assert body3["en_prueba"] == 1


# ── C. Seguridad y orden de rutas ────────────────────────────────────────────
def test_c1_ruta_declarada_antes_de_usuario_id_y_con_guard_admin():
    fuente = (BACKEND / "app/api/v1/usuarios.py").read_text(encoding="utf-8")
    pos_conteo = fuente.index('@router.get("/conteo-plan")')
    pos_id = fuente.index('@router.get("/{usuario_id}"')
    assert pos_conteo < pos_id, (
        "conteo-plan tiene que declararse antes de /{usuario_id} o FastAPI lo toma como id")
    bloque = fuente[pos_conteo:pos_id]
    assert "Depends(get_current_admin)" in bloque, "solo admin"
    assert 'current_user["tenant_id"]' in bloque, "tenant del token"

