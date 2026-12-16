"""`GET /planes/membresia-activa`: campo `clases_asistidas` (SIN BD).

Qué fija este archivo
---------------------
La tarjeta "Tu plan" del Inicio móvil muestra "Asististe a" para CUALQUIER plan activo:
cuántas clases asistió el alumno desde el día de inicio de su suscripción.

  * plan activo (con clases o ilimitado) -> cantidad de reservas propias con `asistio=True`
    cuya clase cae entre el día chileno de `fecha_inicio` y hoy (inclusive), acotada por
    `tenant_id` y `alumno_id` (join `Reserva -> Clase` por `clase_id`);
  * sin plan activo -> 0 (rama temprana, no se consulta).

Los dobles capturan la consulta y compilan el SQL con dialecto PostgreSQL: sin BD ni red.

Correr:
    cd backend && py -3.12 -m pytest tests/test_membresia_activa_clases_asistidas.py --noconftest -q
"""
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import and_
from sqlalchemy.dialects import postgresql

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import planes  # noqa: E402
from app.models.clase import Clase  # noqa: E402
from app.models.plan import Plan  # noqa: E402
from app.models.solicitud_plan import SolicitudPlan  # noqa: E402
from app.models.suscripcion import Suscripcion  # noqa: E402
from app.utils.santiago import ahora_santiago  # noqa: E402

TENANT = 1
ALUMNO = 42


class _ConsultaConteo:
    """Cadena `query(...).join(...).filter(...).scalar()` que captura lo que se pidió."""

    def __init__(self, db):
        self.db = db
        self.joins = []
        self.condiciones = []

    def join(self, *args):
        self.joins.append(args)
        return self

    def filter(self, *args):
        self.condiciones.extend(args)
        return self

    def scalar(self):
        self.db.scalar_llamadas += 1
        return self.db.total


class _DBConteo:
    """Sesión mínima para `_clases_asistidas_plan`."""

    def __init__(self, total=0):
        self.total = total
        self.ultima = None
        self.scalar_llamadas = 0

    def query(self, *expresion):
        self.ultima = _ConsultaConteo(self)
        return self.ultima


def _sql(expr):
    return str(expr.compile(dialect=postgresql.dialect(),
                            compile_kwargs={"literal_binds": True}))


def test_cualquier_plan_cuenta_asistencias_desde_el_dia_chileno_de_inicio_hasta_hoy():
    """Ventana del día chileno de `fecha_inicio` a hoy, propio alumno y tenant, `asistio=True`."""
    db = _DBConteo(total=7)
    # 2026-12-01 02:00 UTC = 2026-11-30 23:00 en Chile: el día de inicio es el 30/11.
    fecha_inicio = datetime(2026, 12, 1, 2, 0, tzinfo=timezone.utc)

    total = planes._clases_asistidas_plan(
        db, TENANT, ALUMNO, fecha_inicio, hasta=date(2026, 12, 15))

    assert total == 7
    assert db.scalar_llamadas == 1
    consulta = db.ultima
    assert len(consulta.joins) == 1
    objetivo, condicion_join = consulta.joins[0]
    assert objetivo is Clase
    assert "clases.id = reservas.clase_id" in _sql(condicion_join)

    where = _sql(and_(*consulta.condiciones))
    assert "reservas.tenant_id = 1" in where
    assert "reservas.alumno_id = 42" in where
    assert "reservas.asistio IS true" in where
    assert "clases.tenant_id = 1" in where
    assert "clases.fecha >= '2026-11-30'" in where
    assert "clases.fecha <= '2026-12-15'" in where


def test_sin_fecha_inicio_o_ventana_invertida_devuelve_cero_sin_consultar():
    db = _DBConteo(total=9)

    assert planes._clases_asistidas_plan(db, TENANT, ALUMNO, None) == 0
    assert db.ultima is None

    fecha_inicio = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    assert planes._clases_asistidas_plan(
        db, TENANT, ALUMNO, fecha_inicio, hasta=date(2026, 12, 1)) == 0
    assert db.ultima is None


class _ConsultaORM:
    """`query(Modelo).filter(...).order_by(...).first()` de la sesión doblada."""

    def __init__(self, valor):
        self.valor = valor

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def first(self):
        return self.valor


class _DBEndpoint:
    """Sesión mínima del endpoint: devuelve la fila fijada para cada modelo."""

    def __init__(self, solicitud=None, suscripcion=None, plan=None):
        self.resultados = {
            SolicitudPlan: solicitud,
            Suscripcion: suscripcion,
            Plan: plan,
        }

    def query(self, modelo, *args, **kwargs):
        return _ConsultaORM(self.resultados.get(modelo))


def _no_debe_calcular(*args, **kwargs):
    raise AssertionError("sin plan activo no se calcula clases_asistidas")


def test_endpoint_ilimitado_devuelve_clases_asistidas_y_conserva_los_demas_campos(monkeypatch):
    fecha_inicio = ahora_santiago() - timedelta(days=10)
    suscripcion = SimpleNamespace(
        plan_id=3, fecha_inicio=fecha_inicio, creditos_disponibles=None,
        creditos_totales=None, fecha_expiracion=ahora_santiago() + timedelta(days=20))
    plan = SimpleNamespace(nombre="Plan Ilimitado", es_ilimitado=True)
    db = _DBEndpoint(suscripcion=suscripcion, plan=plan)
    llamadas = []

    def _contar(db_, tenant_id, alumno_id, inicio):
        llamadas.append((db_, tenant_id, alumno_id, inicio))
        return 5

    monkeypatch.setattr(planes, "_clases_asistidas_plan", _contar)

    body = planes.obtener_membresia_activa(
        db=db, current_user={"tenant_id": TENANT, "usuario_id": ALUMNO})

    assert body["clases_asistidas"] == 5
    assert llamadas == [(db, TENANT, ALUMNO, fecha_inicio)]
    assert body["activa"] is True
    assert body["plan_nombre"] == "Plan Ilimitado"
    assert body["es_ilimitado"] is True
    assert body["clases_disponibles"] is None
    assert body["clases_totales"] is None
    assert body["plan_en_cola"] is False
    assert body["dias_restantes"] > 0
    assert set(body) == {
        "activa", "plan_nombre", "dias_restantes", "clases_disponibles", "clases_totales",
        "es_ilimitado", "fecha_vencimiento", "plan_en_cola", "clases_asistidas",
        "periodo_meses", "recargas_pendientes", "proxima_recarga",
    }
    assert body["periodo_meses"] is None
    assert body["recargas_pendientes"] is None
    assert body["proxima_recarga"] is None


def test_endpoint_con_clases_tambien_calcula_clases_asistidas(monkeypatch):
    """"Asististe a" del plan con clases sale del mismo contador que el ilimitado."""
    fecha_inicio = ahora_santiago() - timedelta(days=5)
    suscripcion = SimpleNamespace(
        plan_id=2, fecha_inicio=fecha_inicio,
        creditos_disponibles=4, creditos_totales=8,
        fecha_expiracion=ahora_santiago() + timedelta(days=20))
    plan = SimpleNamespace(nombre="Mensual 8 clases", es_ilimitado=False)
    db = _DBEndpoint(suscripcion=suscripcion, plan=plan)
    llamadas = []

    def _contar(db_, tenant_id, alumno_id, inicio):
        llamadas.append((db_, tenant_id, alumno_id, inicio))
        return 3

    monkeypatch.setattr(planes, "_clases_asistidas_plan", _contar)

    body = planes.obtener_membresia_activa(
        db=db, current_user={"tenant_id": TENANT, "usuario_id": ALUMNO})

    assert body["clases_asistidas"] == 3
    assert llamadas == [(db, TENANT, ALUMNO, fecha_inicio)]
    assert body["es_ilimitado"] is False
    assert body["clases_disponibles"] == 4
    assert body["clases_totales"] == 8
    assert set(body) == {
        "activa", "plan_nombre", "dias_restantes", "clases_disponibles", "clases_totales",
        "es_ilimitado", "fecha_vencimiento", "plan_en_cola", "clases_asistidas",
        "periodo_meses", "recargas_pendientes", "proxima_recarga",
    }
    assert body["periodo_meses"] is None
    assert body["recargas_pendientes"] is None
    assert body["proxima_recarga"] is None


def test_endpoint_plan_extendido_expone_periodo_recargas_y_proxima_recarga(monkeypatch):
    """Plan extendido: agrega periodo_meses, recargas_pendientes y proxima_recarga ISO."""
    fecha_inicio = ahora_santiago() - timedelta(days=30)
    proxima_recarga = ahora_santiago() + timedelta(days=4)
    suscripcion = SimpleNamespace(
        plan_id=9, fecha_inicio=fecha_inicio, creditos_disponibles=12,
        creditos_totales=12, fecha_expiracion=ahora_santiago() + timedelta(days=60),
        recargas_pendientes=1, proxima_recarga=proxima_recarga)
    plan = SimpleNamespace(nombre="Plan Mensual trimestral", es_ilimitado=False,
                           periodo_meses=3)
    db = _DBEndpoint(suscripcion=suscripcion, plan=plan)
    monkeypatch.setattr(planes, "_clases_asistidas_plan", lambda *a, **k: 4)

    body = planes.obtener_membresia_activa(
        db=db, current_user={"tenant_id": TENANT, "usuario_id": ALUMNO})

    assert body["periodo_meses"] == 3
    assert body["recargas_pendientes"] == 1
    assert body["proxima_recarga"] == proxima_recarga.isoformat()
    # Los campos de siempre siguen igual.
    assert body["clases_disponibles"] == 12
    assert body["clases_totales"] == 12
    assert body["clases_asistidas"] == 4
    assert body["es_ilimitado"] is False


def test_endpoint_sin_plan_activo_devuelve_clases_asistidas_en_cero(monkeypatch):
    monkeypatch.setattr(planes, "_clases_asistidas_plan", _no_debe_calcular)

    body = planes.obtener_membresia_activa(
        db=_DBEndpoint(), current_user={"tenant_id": TENANT, "usuario_id": ALUMNO})

    assert body["activa"] is False
    assert body["clases_asistidas"] == 0
    assert body["clases_disponibles"] == 0
    assert body["es_ilimitado"] is False
    # Sin suscripción la respuesta NO cambia (no se agregan los campos de ciclos).
    assert set(body) == {
        "activa", "plan_nombre", "dias_restantes", "clases_disponibles", "clases_totales",
        "es_ilimitado", "fecha_vencimiento", "plan_en_cola", "clases_asistidas",
    }

