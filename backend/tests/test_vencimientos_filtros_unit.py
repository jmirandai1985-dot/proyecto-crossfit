"""Vencimientos inminentes: las exclusiones de la definición del Dashboard.

Qué fija este archivo (sin BD ni red: la consulta se COMPILA, no se ejecuta):

  `GET /fidelizacion/tenant/{id}/vencimientos` (el Dashboard, KPIs y Fidelización
  comparten esta misma lista) devuelve las suscripciones activas de alumnos reales
  que vencen entre HOY y HOY+7 días, EXCEPTO:

    a) el alumno que YA tiene su siguiente plan en cola (`solicitudes_planes`
       en `en_cola`): la misma regla de `alertas_email_service._sql_sin_plan_en_cola`;
    b) el alumno que ya tiene OTRA suscripción futura cargada (otra fila, estado
       que llegó a existir, `fecha_inicio` posterior a HOY en día de Chile);
    c) la propia fila si es futura: un plan que todavía no parte no vence;
    d) los planes Prueba (`es_plan_prueba`): no son una renovación.

  Y que un alumno NORMAL (sin plan en cola, sin otra suscripción, con el plan ya
  empezado y de un plan comercial) SIGUE apareciendo, con la misma forma de siempre.

Cómo: se llama a la función del endpoint con una sesión falsa cuyo `query()` es un
`Query` REAL de SQLAlchemy que no ejecuta (`all()` devuelve las filas indicadas y
guarda la consulta). Así el SQL que se inspecciona es EXACTAMENTE el del endpoint,
con la correlación de los NOT EXISTS ya resuelta por SQLAlchemy.

Correr (aislado, desde backend):
    py -3.12 -m pytest tests/test_vencimientos_filtros_unit.py -q --noconftest
"""
import sys
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Query, Session

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1.fidelizacion import vencimientos_inminentes  # noqa: E402
from app.utils.santiago import (fin_del_dia_chile,  # noqa: E402
                                hoy_santiago)

TENANT = 1
ADMIN = {"usuario_id": 1001, "tenant_id": TENANT, "rol": "administrador"}


def _sesion(filas=None):
    """Sesión falsa: cada `query()` es un `Query` real que NO ejecuta nada."""
    capturadas = []

    class QuerySinBD(Query):
        def all(self):
            capturadas.append(self)
            return list(filas or [])

    class SesionFalsa:
        def __init__(self):
            self._session = Session()

        def query(self, *entities):
            return QuerySinBD(entities, self._session)

    return SesionFalsa(), capturadas


def _sql(filas=None):
    """SQL de la consulta que arma el endpoint (+ la respuesta que devolvió)."""
    db, capturadas = _sesion(filas=filas)
    respuesta = vencimientos_inminentes(db=db, current_user=ADMIN)
    assert len(capturadas) == 1, "el endpoint arma UNA sola consulta"
    sentencia = capturadas[0].statement.compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    # Un solo espacio entre tokens: el SQL compilado corta líneas donde quiere.
    return " ".join(str(sentencia).split()), respuesta


# ── Filtros base (lo que NO debía cambiar) ───────────────────────────────────
def test_conserva_los_filtros_base_y_la_forma_de_la_respuesta():
    sql, respuesta = _sql()

    # Alumno real y activo, suscripción activa, día de Chile, ventana de 7 días.
    assert "usuarios.rol = 'alumno'" in sql
    assert "usuarios.estado = 'activo'" in sql
    assert "usuarios.es_prueba IS false" in sql
    assert "suscripciones.estado = 'activo'" in sql
    assert "timezone('America/Santiago', suscripciones.fecha_expiracion)" in sql
    assert "suscripciones.tenant_id = 1" in sql and "usuarios.tenant_id = 1" in sql

    assert respuesta == {
        "status": "success", "total_vencimientos": 0, "dias_umbral": 7,
        "alumnos": [],
    }, "la forma de la respuesta no cambia (dias_umbral=7 por defecto)"


# ── (a) el alumno ya tiene su siguiente plan en cola ─────────────────────────
def test_a_excluye_al_alumno_con_plan_en_cola():
    sql, _ = _sql()

    assert "NOT (EXISTS (SELECT * " in sql
    assert "FROM solicitudes_planes" in sql
    assert "solicitudes_planes.tenant_id = usuarios.tenant_id" in sql, (
        "la cola se mira en el MISMO box del alumno")
    assert "solicitudes_planes.alumno_id = usuarios.id" in sql
    assert "solicitudes_planes.estado = 'en_cola'" in sql, (
        "misma regla que alertas_email_service._sql_sin_plan_en_cola()")
    assert "FROM solicitudes_planes WHERE" in sql, (
        "usuarios va correlacionado: el EXISTS no puede abrir un FROM propio")
    assert "FROM solicitudes_planes," not in sql, (
        "si el EXISTS abriera su propio FROM (usuarios) el filtro se anularía")


# ── (b) el alumno ya tiene otra suscripción futura cargada ───────────────────
def test_b_excluye_al_alumno_con_otra_suscripcion_futura():
    sql, _ = _sql()

    assert "FROM suscripciones AS suscripciones_1" in sql, (
        "la fila que se busca adentro lleva alias propio (la de afuera es la misma tabla)")
    tramo = sql.split("FROM suscripciones AS suscripciones_1")[1]
    assert "suscripciones_1.tenant_id = suscripciones.tenant_id" in tramo
    assert "suscripciones_1.usuario_id = suscripciones.usuario_id" in tramo
    assert "suscripciones_1.id != suscripciones.id" in tramo, (
        "tiene que ser OTRA fila: la propia se evalúa aparte (punto c)")
    assert ("suscripciones_1.estado NOT IN ('pendiente', 'rechazado', 'anulada', 'inactiva')"
            in tramo), "pendiente / rechazado / anulada / inactiva no son un plan cargado"
    assert ("date(timezone('America/Santiago', suscripciones_1.fecha_inicio)) > '"
            in tramo), "futura = empieza después de HOY en día de Chile"
    assert "FROM suscripciones AS suscripciones_1 WHERE" in sql, (
        "suscripciones va correlacionado, no en un FROM propio")
    assert "FROM suscripciones AS suscripciones_1," not in sql


# ── (c) la propia fila no puede ser futura ───────────────────────────────────
def test_c_excluye_la_propia_fila_si_es_futura():
    sql, _ = _sql()

    assert ("(suscripciones.fecha_inicio IS NULL OR "
            "date(timezone('America/Santiago', suscripciones.fecha_inicio)) <= '"
            in sql), (
        "un plan que todavía no parte no vence; `fecha_inicio` NULL-able se conserva")


# ── (d) los planes Prueba no son una renovación ──────────────────────────────
def test_d_excluye_los_planes_prueba():
    sql, _ = _sql()

    assert "lower(trim(planes.nombre)) != 'prueba'" in sql, (
        "el plan de prueba gratuito se nombra con el helper único "
        "(igualdad normalizada: 'Prueba concurrencia' NO queda fuera)")


# ── El alumno normal sigue apareciendo ───────────────────────────────────────
def test_un_alumno_normal_sin_cola_sigue_apareciendo():
    hoy = hoy_santiago()
    vence = hoy + timedelta(days=3)
    fila = (
        SimpleNamespace(id=77, fecha_expiracion=fin_del_dia_chile(vence),
                        creditos_disponibles=4),
        SimpleNamespace(id=55, nombre="Ana Normal", correo="ana@test.local"),
        SimpleNamespace(nombre="Plan Mensual"),
    )
    sql, respuesta = _sql(filas=[fila])

    assert "NOT (EXISTS (SELECT * " in sql
    assert "lower(trim(planes.nombre)) != 'prueba'" in sql
    assert respuesta["total_vencimientos"] == 1, (
        "las exclusiones son filtros del SQL: la fila que la consulta devuelve se publica")
    assert respuesta["alumnos"] == [{
        "id": 77,
        "usuario_id": 55,
        "nombre": "Ana Normal",
        "correo": "ana@test.local",
        "plan_nombre": "Plan Mensual",
        "fecha_expiracion": str(vence),
        "dias_restantes": 3,
        "creditos_disponibles": 4,
    }], "misma forma de fila que antes del cambio"
