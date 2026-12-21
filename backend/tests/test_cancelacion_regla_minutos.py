"""Regla de cancelación: 30 minutos desde el 2026-12-22 (antes: 6 horas).

Cubre:
  * `shared.reglas_cancelacion.minutos_limite`: antes y después de la vigencia
    (2026-12-22 00:00 hora de Chile), con y sin zona horaria;
  * el historial del alumno (`cancelada_tarde`) NO reinterpreta lo cancelado
    antes de la vigencia;
  * `DELETE /reservas/{id}` contra la app real (TestClient) y la rama TEST:
    a 31 minutos devuelve la clase, a 29 no (y avisa), con la regla vieja
    simulada sigue con 6 horas, y el plan ilimitado no devuelve crédito;
  * el mensaje del DELETE según el límite que rige;
  * la consulta A.3 del mantenimiento con las dos reglas (CASE por `updated_at`).

El endpoint mueve CRÉDITOS: por eso el DELETE se prueba de verdad contra la
base de TEST (solo si `DATABASE_URL` es rama TEST: falla cerrado).

Correr:
    cd backend && ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest \\
        tests/test_cancelacion_regla_minutos.py -q -rfE --tb=short --noconftest
"""
import sys
import uuid
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1.reservas import _mensaje_sin_devolucion              # noqa: E402
from app.services import historial_alumno_service as historial       # noqa: E402
from app.services.reservas_service import reembolsar_credito_reserva  # noqa: E402
from app.utils.santiago import SANTIAGO, ahora_santiago, fecha_chile  # noqa: E402
from shared import reglas_cancelacion as reglas                      # noqa: E402

BASE_RESERVAS = "/api/v1/reservas"


# ══════════════════════════════════════════════════════════════════════════════
# 1. La regla, pura (sin BD)
# ══════════════════════════════════════════════════════════════════════════════
def test_minutos_limite_antes_y_despues_de_la_vigencia():
    """30 minutos desde el 2026-12-22 00:00 de Chile; 6 horas antes de esa fecha."""
    assert reglas.MINUTOS_LIMITE_NUEVO == 30
    assert reglas.MINUTOS_LIMITE_ANTERIOR == 360

    antes = datetime(2026, 12, 21, 23, 59, 59, tzinfo=SANTIAGO)
    vigencia = datetime(2026, 12, 22, 0, 0, 0, tzinfo=SANTIAGO)
    despues = datetime(2027, 1, 15, 12, 0, 0, tzinfo=SANTIAGO)

    assert reglas.minutos_limite(antes) == 360
    assert reglas.minutos_limite(vigencia) == 30          # el borde ya es regla nueva
    assert reglas.minutos_limite(despues) == 30

    # El mismo instante en UTC: Chile es UTC-3 en diciembre (horario de verano).
    assert reglas.minutos_limite(datetime(2026, 12, 22, 2, 59, tzinfo=timezone.utc)) == 360
    assert reglas.minutos_limite(datetime(2026, 12, 22, 3, 0, tzinfo=timezone.utc)) == 30

    # Sin zona horaria se asume hora de Chile; sin dato, la regla anterior.
    assert reglas.minutos_limite(datetime(2026, 12, 22, 0, 0)) == 30
    assert reglas.minutos_limite(datetime(2026, 12, 21, 23, 59)) == 360
    assert reglas.minutos_limite(None) == 360


def test_el_historial_no_reinterpreta_lo_cancelado_antes_de_la_vigencia():
    """Una cancelación de antes del 2026-12-22 se sigue midiendo con las 6 horas."""
    # 2026-12-21 19:00, cancelada 2 h antes: con la regla vieja (6 h) es TARDE.
    clase_vieja = SimpleNamespace(fecha=datetime(2026, 12, 21).date(),
                                  hora_inicio=time(19, 0))
    reserva_vieja = SimpleNamespace(
        estado="cancelled",
        updated_at=datetime(2026, 12, 21, 17, 0, tzinfo=SANTIAGO))
    assert historial.estado_asistencia(reserva_vieja, clase_vieja) == "cancelada_tarde"

    # 2026-12-22 12:00, cancelada 2 h antes: con la regla nueva (30 min) es A TIEMPO.
    clase_nueva = SimpleNamespace(fecha=datetime(2026, 12, 22).date(),
                                  hora_inicio=time(12, 0))
    reserva_a_tiempo = SimpleNamespace(
        estado="cancelled",
        updated_at=datetime(2026, 12, 22, 10, 0, tzinfo=SANTIAGO))
    assert historial.estado_asistencia(reserva_a_tiempo, clase_nueva) == "cancelada"

    # 2026-12-22 12:00, cancelada 20 minutos antes: TARDE con la regla nueva.
    reserva_20min = SimpleNamespace(
        estado="cancelled",
        updated_at=datetime(2026, 12, 22, 11, 40, tzinfo=SANTIAGO))
    assert historial.estado_asistencia(reserva_20min, clase_nueva) == "cancelada_tarde"

    # 35 minutos antes: todavía a tiempo (el borde son 30 minutos).
    reserva_35min = SimpleNamespace(
        estado="cancelled",
        updated_at=datetime(2026, 12, 22, 11, 25, tzinfo=SANTIAGO))
    assert historial.estado_asistencia(reserva_35min, clase_nueva) == "cancelada"


def test_el_mensaje_sin_devolucion_usa_el_limite_que_rige():
    """Con la regla nueva nombra los 30 minutos; con la vieja conserva las 6 horas."""
    nuevo = _mensaje_sin_devolucion(30)
    assert "menos de 30 minutos" in nuevo
    assert "se descuenta la clase" in nuevo

    viejo = _mensaje_sin_devolucion(360)
    assert "menos de 6 horas" in viejo
    assert "NO se devuelve" in viejo


def test_a_29_minutos_no_se_devuelve_ni_tocando_la_base():
    """`reembolsar_credito_reserva` corta ANTES de consultar la membresía."""
    reserva = SimpleNamespace(tokens_gastados=1, suscripcion_id=1, alumno_id=1,
                              clase_id=1, id=1)
    # 29 minutos con la regla nueva (30) -> no devuelve y ni siquiera toca la BD.
    assert reembolsar_credito_reserva(
        None, tenant_id=1, reserva=reserva,
        horas_restantes=29 / 60, minutos_limite=30) == (False, None)


def test_la_consulta_a3_del_mantenimiento_trae_las_dos_reglas():
    """A.3 decide el margen por `r.updated_at` (6 h antes de la vigencia, 30 min después)."""
    from maintenance import mantenimiento_cloud as men

    sql = men.sql_descuadre_creditos({"tenant_id": 1})
    assert "CASE WHEN r.updated_at >= " in sql
    assert "2026-12-22 00:00:00" in sql
    assert "interval '30 minutes'" in sql
    assert "interval '360 minutes'" in sql
    assert "AT TIME ZONE 'America/Santiago'" in sql
    # Los umbrales NO se copian en el job: salen del módulo compartido.
    assert men.MINUTOS_LIMITE_NUEVO == reglas.MINUTOS_LIMITE_NUEVO
    assert men.MINUTOS_LIMITE_ANTERIOR == reglas.MINUTOS_LIMITE_ANTERIOR


# ══════════════════════════════════════════════════════════════════════════════
# 2. DELETE /reservas/{id} contra la app real (TestClient) y la rama TEST
# ══════════════════════════════════════════════════════════════════════════════
@pytest.fixture(scope="module")
def db():
    """Sesión contra la MISMA rama TEST que ve la API (falla cerrado)."""
    from app.core.config import is_test_db_url, settings
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad")
    sesion = SessionLocal()
    yield sesion
    sesion.close()


@pytest.fixture(scope="module")
def cliente():
    """TestClient del app real (sin levantar servidor y sin correr el lifespan)."""
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


@pytest.fixture
def escenario(db):
    """Box propio (se borra al final) con un alumno y su token."""
    from app.core.security import create_access_token

    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}"
    ids = {}
    correo = f"cancel.{sufijo}@test.local"
    try:
        ids["tenant"] = db.execute(text("""
            INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
            VALUES (:n, :s, :p, true, now()) RETURNING id"""),
            {"n": f"Box Cancel {sufijo}", "s": f"box-cancel-{sufijo}".lower(),
             "p": str(uuid.uuid4())}).scalar()
        ids["disciplina"] = db.execute(text("""
            INSERT INTO disciplinas (tenant_id, nombre, activo)
            VALUES (:t, :n, true) RETURNING id"""),
            {"t": ids["tenant"], "n": f"CrossFit {sufijo}"}).scalar()
        ids["horario"] = db.execute(text("""
            INSERT INTO horarios (tenant_id, disciplina_id, dia_semana, hora_inicio,
                                  hora_fin, cupo_maximo, activo, created_at)
            VALUES (:t, :d, 0, '08:00', '09:00', 16, true, now()) RETURNING id"""),
            {"t": ids["tenant"], "d": ids["disciplina"]}).scalar()
        ids["alumno"] = db.execute(text("""
            INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                                  activo, estado, created_at)
            VALUES (:t, :r, :nom, :c, 'x', 'alumno', true, 'activo', now())
            RETURNING id"""),
            {"t": ids["tenant"], "r": uuid.uuid4().hex[:10],
             "nom": f"Alumno Cancel {sufijo}", "c": correo}).scalar()
        db.commit()
    except Exception:
        db.rollback()
        raise

    headers = {"Authorization": "Bearer " + create_access_token({
        "usuario_id": ids["alumno"], "tenant_id": ids["tenant"],
        "rol": "alumno", "correo": correo})}

    yield {"db": db, "ids": ids, "headers": headers}

    db.rollback()
    try:
        for tabla in ("auditoria", "reservas", "clases", "suscripciones",
                      "planes", "usuarios", "horarios", "disciplinas"):
            db.execute(text(f"DELETE FROM {tabla} WHERE tenant_id = :t"),
                       {"t": ids["tenant"]})
        db.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": ids["tenant"]})
        db.commit()
    except Exception as error:  # pragma: no cover
        db.rollback()
        print(f"\n[WARN] no se pudo limpiar el escenario de cancelación: {error}\n")


def _suscripcion(escenario, *, creditos=20, ilimitado=False):
    """Plan + suscripción vigente del alumno (con cupo o ilimitado)."""
    db, ids = escenario["db"], escenario["ids"]
    plan_id = db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, :c, :i, 40000, 30, true, true) RETURNING id"""),
        {"t": ids["tenant"], "n": f"Plan Cancel {uuid.uuid4().hex[:10]}",
         "c": None if ilimitado else creditos, "i": ilimitado}).scalar()
    hoy = fecha_chile(ahora_santiago())
    sus_id = db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion)
        VALUES (:t, :u, :p, 'activo', :ct, :cd, :ini, :exp) RETURNING id"""),
        {"t": ids["tenant"], "u": ids["alumno"], "p": plan_id,
         "ct": None if ilimitado else creditos,
         "cd": None if ilimitado else creditos,
         "ini": datetime.combine(hoy, time(0, 0), tzinfo=SANTIAGO),
         "exp": datetime.combine(hoy + timedelta(days=30), time(23, 59, 59),
                                 tzinfo=SANTIAGO)}).scalar()
    db.commit()
    return sus_id


def _reserva(escenario, *, minutos, suscripcion_id):
    """Clase a `minutos` de ahora (negativo = ya empezó) y la reserva que la ocupa."""
    db, ids = escenario["db"], escenario["ids"]
    inicio = (ahora_santiago() + timedelta(minutes=minutos)).replace(
        second=0, microsecond=0)
    clase_id = db.execute(text("""
        INSERT INTO clases (tenant_id, horario_base_id, disciplina_id, fecha,
                            hora_inicio, hora_fin, cupo_maximo, cupo_original,
                            asistentes_confirmados, cancelada)
        VALUES (:t, :h, :d, :f, :hi, :hf, 16, 16, 1, false) RETURNING id"""),
        {"t": ids["tenant"], "h": ids["horario"], "d": ids["disciplina"],
         "f": inicio.date(), "hi": inicio.time(),
         "hf": (inicio + timedelta(hours=1)).time()}).scalar()
    reserva_id = db.execute(text("""
        INSERT INTO reservas (tenant_id, clase_id, alumno_id, estado, asistio,
                              tokens_gastados, suscripcion_id)
        VALUES (:t, :c, :u, 'reserved', false, 1, :s) RETURNING id"""),
        {"t": ids["tenant"], "c": clase_id, "u": ids["alumno"],
         "s": suscripcion_id}).scalar()
    db.commit()
    return reserva_id, clase_id


def _fila_suscripcion(db, suscripcion_id):
    db.rollback()
    return db.execute(text(
        "SELECT creditos_totales, creditos_disponibles FROM suscripciones "
        "WHERE id = :i"), {"i": suscripcion_id}).first()


def _activar_regla_nueva(monkeypatch):
    """Simula que la vigencia (2026-12-22 00:00 de Chile) ya pasó.

    La regla se activa SOLA ese día: mientras el reloj real sea anterior, el
    margen vigente son las 6 horas. Los casos de la regla nueva la adelantan.
    """
    monkeypatch.setattr(reglas, "VIGENCIA_REGLA_NUEVA",
                        datetime(2026, 1, 1, 0, 0, tzinfo=SANTIAGO))


def test_delete_a_31_minutos_devuelve_la_clase(escenario, cliente, db, monkeypatch):
    """Con la regla nueva: 31 minutos de margen alcanzan para recuperar la clase."""
    _activar_regla_nueva(monkeypatch)
    sus_id = _suscripcion(escenario)
    rid, _ = _reserva(escenario, minutos=31, suscripcion_id=sus_id)
    resp = cliente.delete(f"{BASE_RESERVAS}/{rid}", headers=escenario["headers"])
    assert resp.status_code == 200, resp.text
    cuerpo = resp.json()
    assert cuerpo["reembolsado"] is True
    assert "crédito devuelto" in cuerpo["mensaje"]
    assert _fila_suscripcion(db, sus_id).creditos_disponibles == 21


def test_delete_a_29_minutos_no_devuelve_la_clase_y_avisa(
        escenario, cliente, db, monkeypatch):
    """Con 29 minutos: la reserva se cancela (se libera el cupo) pero la clase NO vuelve."""
    _activar_regla_nueva(monkeypatch)
    sus_id = _suscripcion(escenario)
    rid, clase_id = _reserva(escenario, minutos=29, suscripcion_id=sus_id)
    resp = cliente.delete(f"{BASE_RESERVAS}/{rid}", headers=escenario["headers"])
    assert resp.status_code == 200, resp.text
    cuerpo = resp.json()
    assert cuerpo["reembolsado"] is False
    assert cuerpo["mensaje"] == (
        "Faltaban menos de 30 minutos para la clase: la reserva se canceló y "
        "se descuenta la clase.")
    assert _fila_suscripcion(db, sus_id).creditos_disponibles == 20

    db.rollback()
    estado = db.execute(text("SELECT estado FROM reservas WHERE id = :i"),
                        {"i": rid}).scalar()
    assert estado in ("cancelled", "cancelada"), "la reserva tiene que quedar cancelada"
    asistentes = db.execute(text(
        "SELECT asistentes_confirmados FROM clases WHERE id = :c"),
        {"c": clase_id}).scalar()
    assert asistentes == 0, "el cupo se libera igual (no se devuelve la clase)"


def test_con_la_regla_vieja_simulada_siguen_las_6_horas(
        escenario, cliente, db, monkeypatch):
    """Antes de la vigencia el margen son 6 horas, con su mensaje de siempre."""
    monkeypatch.setattr(reglas, "VIGENCIA_REGLA_NUEVA",
                        datetime(2030, 1, 1, 0, 0, tzinfo=SANTIAGO))
    sus_id = _suscripcion(escenario)

    # A 2 horas: con las 6 horas no se devuelve la clase y el mensaje es el viejo.
    rid_cerca, _ = _reserva(escenario, minutos=120, suscripcion_id=sus_id)
    resp = cliente.delete(f"{BASE_RESERVAS}/{rid_cerca}", headers=escenario["headers"])
    assert resp.status_code == 200, resp.text
    assert resp.json()["reembolsado"] is False
    assert "menos de 6 horas" in resp.json()["mensaje"]
    assert _fila_suscripcion(db, sus_id).creditos_disponibles == 20

    # A 10 horas: con las 6 horas sí devuelve la clase.
    rid_lejos, _ = _reserva(escenario, minutos=600, suscripcion_id=sus_id)
    resp2 = cliente.delete(f"{BASE_RESERVAS}/{rid_lejos}", headers=escenario["headers"])
    assert resp2.status_code == 200, resp2.text
    assert resp2.json()["reembolsado"] is True
    assert _fila_suscripcion(db, sus_id).creditos_disponibles == 21


def test_plan_ilimitado_no_devuelve_credito(escenario, cliente, db, monkeypatch):
    """Sin cupo numérico no hay clase que devolver: se libera el cupo y nada más."""
    _activar_regla_nueva(monkeypatch)
    sus_id = _suscripcion(escenario, ilimitado=True)
    rid, _ = _reserva(escenario, minutos=31, suscripcion_id=sus_id)
    resp = cliente.delete(f"{BASE_RESERVAS}/{rid}", headers=escenario["headers"])
    assert resp.status_code == 200, resp.text
    assert resp.json()["reembolsado"] is False
    assert "ilimitado" in resp.json()["mensaje"]
    fila = _fila_suscripcion(db, sus_id)
    assert fila.creditos_totales is None
    assert fila.creditos_disponibles is None


def test_cancelar_una_clase_ya_empezada_se_permite_sin_devolver(
        escenario, cliente, db, monkeypatch):
    """Comportamiento de HOY (esta tarea NO lo cambia): una clase ya empezada se
    puede cancelar (no hay 403/400) y la clase NO se devuelve.
    """
    _activar_regla_nueva(monkeypatch)
    sus_id = _suscripcion(escenario)
    rid, _ = _reserva(escenario, minutos=-20, suscripcion_id=sus_id)
    resp = cliente.delete(f"{BASE_RESERVAS}/{rid}", headers=escenario["headers"])
    assert resp.status_code == 200, resp.text
    assert resp.json()["reembolsado"] is False
    assert "menos de 30 minutos" in resp.json()["mensaje"]
    assert _fila_suscripcion(db, sus_id).creditos_disponibles == 20
