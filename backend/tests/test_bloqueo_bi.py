"""Tests del bloqueo de Inteligencia de Negocio (6 meses desde la 1ª activación).

Qué fija este archivo:
  A. `sumar_meses`/`calcular_desbloqueo`: 6 meses de calendario, meses cortos
     (31-ago -> 28/29-feb), cambio de año y zona America/Santiago.
  B. `estado_bi`: NULL -> `sin_activaciones`; antes -> `ventana_minima_datos`;
     después -> desbloqueada. `ahora` inyectable.
  C. `marcar_primera_activacion`: idempotente (no pisa una fecha existente).
  D. `require_bi_desbloqueada`: BloqueoBIError (423) vs pasa.
  E. Integración (SQLite temporal, nunca una base real): `completar_activacion`
     marca la fecha la primera vez y no la cambia en la segunda; los 5 endpoints
     del BI responden 423 bloqueados y 200 desbloqueados; diario, mensual y
     churn NO se ven afectados.

Correr desde `backend/` (para que `app` sea importable):
    py -3.12 -m pytest tests/test_bloqueo_bi.py -q --noconftest
"""
from __future__ import annotations

import asyncio
import hashlib
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.api.v1 import kpis as kpis_api
from app.api.v1.migracion_boxmagic import CompletarActivacion, completar_activacion
from app.core.dependencies import get_current_user, require_bi_desbloqueada
from app.db.database import Base, get_db
from app.models.candidato_boxmagic import CandidatoBoxmagic
from app.models.configuracion import ConfiguracionNegocio
from app.models.daily_kpis import DailyKpi
from app.models.monthly_kpis import MonthlyKpi
from app.models.predictions_forecast import PredictionsForecast
from app.models.tenant import Tenant
from app.models.token_migracion_boxmagic import TokenMigracionBoxmagic
from app.models.usuario import Usuario
from app.services import bloqueo_bi
from app.services.bloqueo_bi import BloqueoBIError

AHORA = datetime(2026, 3, 10, 15, 0, tzinfo=UTC)
PRIMERA = datetime(2026, 8, 31, 12, 0, tzinfo=UTC)      # 31-ago -> 28-feb
VIEJA = datetime(2020, 1, 1, 12, 0, tzinfo=UTC)         # ya desbloqueada
ENDPOINTS_BI = (
    "/api/v1/kpis/forecast",
    "/api/v1/kpis/estacionalidad",
    "/api/v1/kpis/cohortes",
    "/api/v1/kpis/financiero",
    "/api/v1/kpis/bloques-horarios",
)


def _utc(valor):
    """Fecha en UTC (SQLite devuelve los `timestamptz` sin tzinfo)."""
    if valor is None:
        return None
    return valor.replace(tzinfo=UTC) if valor.tzinfo is None else valor.astimezone(UTC)


def _motor(tmp_path):
    """Engine SQLite con SOLO las tablas que usan estos tests."""
    engine = create_engine(f"sqlite:///{tmp_path / 'bi.sqlite'}", poolclass=NullPool)
    Base.metadata.create_all(engine, tables=[
        Tenant.__table__, Usuario.__table__, ConfiguracionNegocio.__table__,
        CandidatoBoxmagic.__table__, TokenMigracionBoxmagic.__table__,
        DailyKpi.__table__, MonthlyKpi.__table__, PredictionsForecast.__table__,
    ])
    return engine


def _sesion(tmp_path, primera=None):
    """Sesión SQLite con el tenant 1 y su fila de configuración (BI)."""
    engine = _motor(tmp_path)
    session = Session(bind=engine)
    session.add(Tenant(id=1, nombre="Box", subdomain="box", public_id="uuid-1"))
    session.add(ConfiguracionNegocio(tenant_id=1, bi_primera_activacion_en=primera))
    session.commit()
    return session, engine


class _SesionVacia:
    """Sesión falsa para los endpoints cuyo SQL es de PostgreSQL (no corre en SQLite).

    Devuelve vacío en todo salvo la lectura del hito de BI, que sí entrega la
    fecha real: así se prueba la GUARDA desbloqueada sin inventar resultados.
    """

    def __init__(self, primera):
        self._primera = primera
        self._clave = None
        self._modo = None

    def query(self, *entidades, **kwargs):
        self._clave = getattr(entidades[0], "key", None) if entidades else None
        self._modo = "query"
        return self

    def filter(self, *args, **kwargs):
        return self

    def filter_by(self, **kwargs):
        return self

    def outerjoin(self, *args, **kwargs):
        return self

    def join(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def offset(self, *args, **kwargs):
        return self

    def distinct(self, *args, **kwargs):
        return self

    def exists(self, *args, **kwargs):
        return self

    def all(self):
        return []

    def count(self):
        return 0

    def first(self):
        if self._modo == "query":
            if self._clave == "bi_primera_activacion_en":
                return (self._primera,)
            if self._clave == "id":
                return (1,)
        return (0, 0, 0)

    def execute(self, *args, **kwargs):
        self._modo = "execute"
        return self

    def fetchall(self):
        return []

    def fetchone(self):
        return (0, 0, 0)

    def scalar(self):
        return 0

    def add(self, *args, **kwargs):
        return None

    def flush(self, *args, **kwargs):
        return None


async def _manejar_bloqueo(request, exc):
    """Mismo cuerpo que el handler real de `main.py` (423 + detail/fecha/motivo)."""
    return JSONResponse(status_code=exc.status_code, content=exc.payload())


def _app(db):
    """App mínima con el router de KPIs y las dependencias apuntadas al test."""
    app = FastAPI()
    app.include_router(kpis_api.router)
    app.add_exception_handler(BloqueoBIError, _manejar_bloqueo)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: {
        "usuario_id": 1, "tenant_id": 1, "rol": "administrador", "nombre": "Admin",
    }
    return app


# ── A. Suma de meses y fecha de desbloqueo ──────────────────────────────────
def test_sumar_meses_no_desborda_meses_cortos():
    assert bloqueo_bi.sumar_meses(PRIMERA, 6) == datetime(
        2027, 2, 28, 12, 0, tzinfo=UTC)
    # 2028 es bisiesto: 31-ago-2027 + 6 meses cae el 29 de febrero.
    assert bloqueo_bi.sumar_meses(datetime(2027, 8, 31, 12, 0, tzinfo=UTC), 6) == datetime(
        2028, 2, 29, 12, 0, tzinfo=UTC)
    assert bloqueo_bi.sumar_meses(datetime(2026, 1, 31, 8, 0, tzinfo=UTC), 1) == datetime(
        2026, 2, 28, 8, 0, tzinfo=UTC)
    # Cambio de año.
    assert bloqueo_bi.sumar_meses(datetime(2026, 12, 15, 8, 0, tzinfo=UTC), 6) == datetime(
        2027, 6, 15, 8, 0, tzinfo=UTC)


def test_calcular_desbloqueo_es_6_meses_en_santiago():
    desbloqueo = bloqueo_bi.calcular_desbloqueo(PRIMERA)
    assert desbloqueo.date() == date(2027, 2, 28)
    assert getattr(desbloqueo.tzinfo, "key", "") == "America/Santiago"
    assert bloqueo_bi.calcular_desbloqueo(None) is None
    # Naive = UTC (así llega de SQLite); la fecha no cambia.
    assert bloqueo_bi.calcular_desbloqueo(
        datetime(2026, 8, 31, 12, 0)).date() == date(2027, 2, 28)


# ── B. Decisión del estado (ahora inyectable) ───────────────────────────────
def test_estado_bi_sin_activaciones():
    assert bloqueo_bi.estado_bi(None, AHORA) == {
        "bloqueada": True,
        "desbloquea_en": None,
        "motivo": "sin_activaciones",
        "bi_primera_activacion_en": None,
    }


def test_estado_bi_dentro_de_la_ventana_esta_bloqueada():
    estado = bloqueo_bi.estado_bi(PRIMERA, datetime(2027, 2, 27, 12, 0, tzinfo=UTC))
    assert estado["bloqueada"] is True
    assert estado["motivo"] == "ventana_minima_datos"
    assert estado["desbloquea_en"] == "2027-02-28"
    assert estado["bi_primera_activacion_en"] == "2026-08-31"


def test_estado_bi_despues_del_desbloqueo():
    estado = bloqueo_bi.estado_bi(PRIMERA, datetime(2027, 3, 1, 0, 0, tzinfo=UTC))
    assert estado["bloqueada"] is False
    assert estado["motivo"] is None
    assert estado["desbloquea_en"] == "2027-02-28"


def test_estado_bi_justo_en_el_instante_de_desbloqueo_ya_pasa():
    desbloqueo = bloqueo_bi.calcular_desbloqueo(PRIMERA)
    assert bloqueo_bi.estado_bi(PRIMERA, desbloqueo)["bloqueada"] is False


# ── C. marcar_primera_activacion idempotente ────────────────────────────────
@pytest.mark.parametrize("con_fila", [False, True])
def test_marcar_primera_activacion_no_pisa_una_fecha_existente(tmp_path, con_fila):
    engine = _motor(tmp_path)
    session = Session(bind=engine)
    try:
        if con_fila:
            session.add(ConfiguracionNegocio(tenant_id=1))
            session.commit()
        bloqueo_bi.marcar_primera_activacion(session, 1, PRIMERA)
        session.commit()
        assert _utc(bloqueo_bi.obtener_primera_activacion(session, 1)) == PRIMERA

        # Segunda activación del mismo box: NO reinicia el contador.
        bloqueo_bi.marcar_primera_activacion(
            session, 1, datetime(2027, 1, 5, 9, 0, tzinfo=UTC))
        session.commit()
        assert _utc(bloqueo_bi.obtener_primera_activacion(session, 1)) == PRIMERA

        # Otro tenant (sin fila) recibe su propia fecha, sin tocar la del box 1.
        bloqueo_bi.marcar_primera_activacion(
            session, 2, datetime(2027, 1, 5, 9, 0, tzinfo=UTC))
        session.commit()
        assert _utc(bloqueo_bi.obtener_primera_activacion(session, 2)) == datetime(
            2027, 1, 5, 9, 0, tzinfo=UTC)
        assert _utc(bloqueo_bi.obtener_primera_activacion(session, 1)) == PRIMERA
    finally:
        session.close()
        engine.dispose()


# ── D. dependency: 423 vs pasa ──────────────────────────────────────────────
def test_require_bi_desbloqueada_bloquea_y_luego_pasa(tmp_path):
    session, engine = _sesion(tmp_path, primera=PRIMERA)
    try:
        usuario = {"usuario_id": 1, "tenant_id": 1, "rol": "administrador"}
        with pytest.raises(BloqueoBIError) as info:
            asyncio.run(require_bi_desbloqueada(current_user=usuario, db=session))
        assert info.value.status_code == 423
        assert info.value.payload()["motivo"] == "ventana_minima_datos"
        assert "6 meses" in info.value.payload()["detail"]

        session.query(ConfiguracionNegocio).update(
            {"bi_primera_activacion_en": VIEJA})
        session.commit()
        assert asyncio.run(
            require_bi_desbloqueada(current_user=usuario, db=session)) == usuario
    finally:
        session.close()
        engine.dispose()


# ── E. Integración (SQLite temporal) ────────────────────────────────────────
def _sembrar_candidato(session, candidato_id, correo, token):
    """Candidato del padrón + token vigente para el link de activación."""
    session.add(CandidatoBoxmagic(
        id=candidato_id, tenant_id=1, nombre=f"Alumno {candidato_id}",
        correo=correo, estado_boxmagic="Nuevo", grupo="activacion"))
    session.add(TokenMigracionBoxmagic(
        candidato_id=candidato_id,
        token_hash=hashlib.sha256(token.encode("utf-8")).hexdigest(),
        expires_at=datetime.now(UTC) + timedelta(days=7)))
    session.commit()


def _datos_alta(token):
    return CompletarActivacion(
        token=token, password="secreta123", password_confirm="secreta123",
        acepta_tyc=True, acepta_salud=True)


def test_integracion_completar_activacion_marca_la_fecha_una_sola_vez(tmp_path):
    """La 1ª activación del padrón fija el hito; la 2ª NO lo mueve."""
    session, engine = _sesion(tmp_path)          # sin fecha
    try:
        _sembrar_candidato(session, 10, "uno@box.test", "token-uno")
        assert completar_activacion(
            _datos_alta("token-uno"), db=session)["mensaje"]
        primera = _utc(bloqueo_bi.obtener_primera_activacion(session, 1))
        assert primera is not None
        assert session.get(CandidatoBoxmagic, 10).estado_boxmagic == "Completado"
        assert session.query(Usuario).filter(
            Usuario.correo == "uno@box.test").count() == 1

        _sembrar_candidato(session, 11, "dos@box.test", "token-dos")
        assert completar_activacion(
            _datos_alta("token-dos"), db=session)["mensaje"]
        assert _utc(bloqueo_bi.obtener_primera_activacion(session, 1)) == primera
        assert session.query(Usuario).filter(
            Usuario.correo == "dos@box.test").count() == 1
    finally:
        session.close()
        engine.dispose()


@pytest.mark.parametrize("ruta", ENDPOINTS_BI)
def test_integracion_endpoints_bi_bloqueados_responden_423(tmp_path, ruta):
    """Dentro de la ventana, los 5 endpoints exclusivos del BI responden 423."""
    session, engine = _sesion(tmp_path, primera=datetime.now(UTC) - timedelta(days=10))
    try:
        respuesta = TestClient(_app(session)).get(ruta)
        assert respuesta.status_code == 423, respuesta.text
        cuerpo = respuesta.json()
        assert set(cuerpo) == {"detail", "desbloquea_en", "motivo"}
        assert cuerpo["motivo"] == "ventana_minima_datos"
        assert cuerpo["desbloquea_en"]
        assert "6 meses" in cuerpo["detail"]
    finally:
        session.close()
        engine.dispose()


def test_integracion_endpoint_bi_sin_activaciones_423_sin_fecha(tmp_path):
    session, engine = _sesion(tmp_path)          # bi_primera_activacion_en NULL
    try:
        respuesta = TestClient(_app(session)).get("/api/v1/kpis/forecast")
        assert respuesta.status_code == 423
        cuerpo = respuesta.json()
        assert cuerpo["motivo"] == "sin_activaciones"
        assert cuerpo["desbloquea_en"] is None
        assert "primer alumno" in cuerpo["detail"]
    finally:
        session.close()
        engine.dispose()


@pytest.mark.parametrize("ruta, usa_sqlite", [
    ("/api/v1/kpis/forecast", True),
    ("/api/v1/kpis/estacionalidad", True),
    ("/api/v1/kpis/cohortes", False),
    ("/api/v1/kpis/financiero", False),
    ("/api/v1/kpis/bloques-horarios", False),
])
def test_integracion_endpoints_bi_pasan_desbloqueados(tmp_path, ruta, usa_sqlite):
    """Pasada la ventana, la guarda deja pasar los 5 endpoints (sin 423)."""
    if usa_sqlite:
        session, engine = _sesion(tmp_path, primera=VIEJA)
        try:
            respuesta = TestClient(_app(session)).get(ruta)
        finally:
            session.close()
            engine.dispose()
    else:
        # SQL de PostgreSQL (EXTRACT/FILTER/to_char): sesión vacía, no SQLite.
        respuesta = TestClient(_app(_SesionVacia(primera=VIEJA))).get(ruta)
    assert respuesta.status_code == 200, respuesta.text


def test_integracion_estado_bi(tmp_path):
    """`/estado-bi` nunca responde 423: es la consulta previa del frontend."""
    session, engine = _sesion(tmp_path)          # sin activaciones
    try:
        client = TestClient(_app(session))
        sin_fecha = client.get("/api/v1/kpis/estado-bi")
        assert sin_fecha.status_code == 200
        assert sin_fecha.json() == {
            "bloqueada": True,
            "desbloquea_en": None,
            "motivo": "sin_activaciones",
            "bi_primera_activacion_en": None,
        }

        session.query(ConfiguracionNegocio).update(
            {"bi_primera_activacion_en": VIEJA})
        session.commit()
        desbloqueada = client.get("/api/v1/kpis/estado-bi")
        assert desbloqueada.status_code == 200
        assert desbloqueada.json() == {
            "bloqueada": False,
            "desbloquea_en": "2020-07-01",
            "motivo": None,
            "bi_primera_activacion_en": "2020-01-01",
        }
    finally:
        session.close()
        engine.dispose()


def _sembrar_kpis(session):
    """Una fila diaria y una mensual para probar que NO se bloquean."""
    session.add(DailyKpi(tenant_id=1, fecha=date(2026, 12, 1), alumnos_activos=7))
    session.add(MonthlyKpi(tenant_id=1, year=2026, month=11, mrr=123456))
    session.commit()


def test_integracion_diario_mensual_y_churn_no_se_bloquean(tmp_path):
    """Con el BI bloqueado, Diario/Mensual/periodos y churn siguen respondiendo."""
    session, engine = _sesion(tmp_path, primera=AHORA)   # BI bloqueada
    try:
        _sembrar_kpis(session)
        client = TestClient(_app(session))
        diario = client.get("/api/v1/kpis/diario", params={"fecha": "2026-12-01"})
        assert diario.status_code == 200
        assert diario.json()["alumnos_activos"] == 7

        mensual = client.get("/api/v1/kpis/mensual",
                             params={"year": 2026, "month": 11})
        assert mensual.status_code == 200
        assert mensual.json()["mrr"] == 123456

        periodos = client.get("/api/v1/kpis/mensual/periodos")
        assert periodos.status_code == 200
        assert periodos.json()["periodos"]

        # churn: la guarda NO aplica (no hay 423). Se usa la sesión vacía porque
        # su SQL es de PostgreSQL; lo que se prueba es que la ruta no está gateada.
        churn = TestClient(_app(_SesionVacia(primera=AHORA))).get(
            "/api/v1/kpis/churn")
        assert churn.status_code == 200
        assert "detail" not in churn.json()
    finally:
        session.close()
        engine.dispose()
