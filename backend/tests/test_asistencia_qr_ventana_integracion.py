"""Check-in por QR con ventana de 120 min — INTEGRACIÓN REAL (la corre Jebbus).

Llama por HTTP a la API local y usa la rama de prueba de Neon. NO se ejecuta en
la validación local ni en Fase 2.

Cómo levantar la API local en modo test (la BD debe apuntar a la rama de prueba):
    cd backend
    $env:ENVIRONMENT='test'
    $env:EMAIL_MODO='noop'
    py -3.12 -m uvicorn app.main:app --host 127.0.0.1 --port 8000

Cómo correr SOLO este archivo:
    cd backend
    $env:BOX_TEST_BASE='http://localhost:8000/api/v1'
    py -3.12 -m pytest tests/test_asistencia_qr_ventana_integracion.py -q -rs

Contrato:
  a) una clase que empieza a +90 min (dentro de 120, fuera de 60) marca `ok`;
  b) una clase a +150 min queda fuera de la ventana (200 `sin_reserva`, mensaje
     con el texto derivado de la constante, sin emoji);
  c) con dos reservas consecutivas (+60 y +120) elige la de menor hora_inicio y
     el segundo escaneo devuelve `ya_marcado` sin reescribir;
  d) una marca previa del staff devuelve `ya_marcado` y conserva su vía;
  e) reserva cancelada o clase terminada no marcan;
  f) otro tenant -> 403, rol no alumno -> 403.

DATOS: el escenario es AUTOSUFICIENTE (crea sus usuarios, disciplina, horarios,
clases y reservas con un marcador único) y los borra en el teardown por IDs.
"""
from datetime import datetime, time, timedelta
from types import SimpleNamespace

import pytest
import requests
from sqlalchemy import text

from app.core.security import create_access_token
from app.db.database import engine
from app.utils.santiago import SANTIAGO, ahora_santiago
from tests.asistencia_factory import EscenarioAsistencia
from tests.asistencia_urls import base_test, url_test


def _one(sql, **params):
    with engine.connect() as c:
        return c.execute(text(sql), params).first()


def _headers(usuario):
    token = create_access_token({
        "usuario_id": usuario.id,
        "tenant_id": usuario.tenant_id,
        "rol": usuario.rol,
        "correo": usuario.correo,
    })
    return {"Authorization": f"Bearer {token}"}


def _public_id(tenant_id):
    return _one("SELECT public_id FROM tenants WHERE id = :t",
                t=tenant_id).public_id


def _checkin(headers, public_id):
    return requests.post(
        url_test(f"/asistencia/qr/{public_id}/check-in"),
        headers=headers, timeout=20,
    )


def _fila_reserva(reserva_id):
    return _one(
        "SELECT asistio, tokens_gastados, estado, asistencia_via, "
        "       asistencia_marcada_at, asistencia_marcada_por "
        "FROM reservas WHERE id = :rid", rid=reserva_id)


def _fila_clase(clase_id):
    return _one(
        "SELECT asistentes_confirmados FROM clases WHERE id = :cid",
        cid=clase_id)


def _crear_clase(e, disciplina, coach, minutos_desde_ahora):
    """Clase de 30 min relativa al reloj real (para probar la ventana por HTTP)."""
    ahora = ahora_santiago()
    inicio = (ahora + timedelta(minutes=minutos_desde_ahora)).replace(
        second=0, microsecond=0)
    fin = inicio + timedelta(minutes=30)
    if fin.date() != inicio.date():
        # `en_ventana_qr` combina c.fecha con hora_inicio y hora_fin: la clase
        # debe terminar el mismo día calendario que empieza.
        fin = datetime.combine(inicio.date(), time(23, 59), tzinfo=SANTIAGO)
    horario = e.horario(disciplina.id, inicio.date(), inicio.time(), fin.time())
    return e.clase(horario, inicio.date(), hora_inicio=inicio.time(),
                   hora_fin=fin.time(), coach_id=coach.id)


@pytest.fixture(scope="session", autouse=True)
def api_test_disponible():
    """La API local tiene que existir y estar en TEST; si no, se salta con el motivo."""
    raiz = base_test().replace("/api/v1", "")
    try:
        respuesta = requests.get(f"{raiz}/debug/db-url", timeout=3)
    except requests.RequestException as error:
        pytest.skip(
            "La API local no responde en "
            f"{base_test()}. Levantala con ENVIRONMENT=test y EMAIL_MODO=noop "
            f"(detalle: {error.__class__.__name__})")
    if respuesta.status_code != 200:
        pytest.skip(
            "La API local no está en ENVIRONMENT=test: /debug/db-url devolvió "
            f"{respuesta.status_code}. No se ejecutan tests contra otra base.")
    datos = respuesta.json()
    if not datos.get("is_safe"):
        pytest.skip(
            "La API local no está conectada a la rama de prueba "
            f"({datos.get('branch', 'sin branch')}).")


@pytest.fixture()
def escenario():
    e = EscenarioAsistencia()
    try:
        admin = e.usuario("administrador")
        coach = e.usuario("coach")
        alumno = e.usuario("alumno")
        disciplina = e.disciplina(requiere_coach=True)
        yield SimpleNamespace(
            e=e, admin=admin, coach=coach, alumno=alumno,
            disciplina=disciplina, public_id=_public_id(e.tenant_id),
        )
    finally:
        e.limpiar()


def test_a_90_min_antes_marca_ok_sin_tocar_aforo_ni_creditos(escenario):
    clase = _crear_clase(escenario.e, escenario.disciplina,
                         escenario.coach, 90)
    reserva = escenario.e.reserva(
        clase.id, escenario.alumno.id, tokens_gastados=2)
    aforo_antes = _fila_clase(clase.id).asistentes_confirmados

    r = _checkin(_headers(escenario.alumno), escenario.public_id)

    assert r.status_code == 200, r.text
    data = r.json()
    assert data["estado"] == "ok", data
    assert data["reserva_id"] == reserva.id
    assert "Asistencia registrada" in data["mensaje"]
    assert "✅" not in data["mensaje"]
    fila = _fila_reserva(reserva.id)
    assert fila.asistio is True
    assert fila.asistencia_via == "qr_alumno"
    assert fila.asistencia_marcada_at is not None
    assert fila.asistencia_marcada_por == escenario.alumno.id
    assert fila.tokens_gastados == 2
    assert _fila_clase(clase.id).asistentes_confirmados == aforo_antes


def test_b_fuera_de_ventana_120_devuelve_sin_reserva_y_mensaje_derivado(escenario):
    clase = _crear_clase(escenario.e, escenario.disciplina,
                         escenario.coach, 150)
    reserva = escenario.e.reserva(
        clase.id, escenario.alumno.id, tokens_gastados=1)

    r = _checkin(_headers(escenario.alumno), escenario.public_id)

    assert r.status_code == 200, r.text
    data = r.json()
    assert data["estado"] == "sin_reserva", data
    assert "2 horas" in data["mensaje"]
    assert "✅" not in data["mensaje"]
    fila = _fila_reserva(reserva.id)
    assert fila.asistio is False
    assert fila.asistencia_via is None
    assert fila.asistencia_marcada_at is None


def test_c_consecutivas_elige_la_primera_y_el_doble_escaneo_es_idempotente(escenario):
    primera = _crear_clase(escenario.e, escenario.disciplina,
                           escenario.coach, 60)
    segunda = _crear_clase(escenario.e, escenario.disciplina,
                           escenario.coach, 120)
    reserva_primera = escenario.e.reserva(
        primera.id, escenario.alumno.id, tokens_gastados=1)
    reserva_segunda = escenario.e.reserva(
        segunda.id, escenario.alumno.id, tokens_gastados=1)

    r = _checkin(_headers(escenario.alumno), escenario.public_id)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["estado"] == "ok", data
    assert data["reserva_id"] == reserva_primera.id
    marcada_at = _fila_reserva(reserva_primera.id).asistencia_marcada_at
    assert _fila_reserva(reserva_segunda.id).asistio is False

    repetida = _checkin(_headers(escenario.alumno), escenario.public_id)
    assert repetida.status_code == 200, repetida.text
    data2 = repetida.json()
    assert data2["estado"] == "ya_marcado", data2
    assert data2["reserva_id"] == reserva_primera.id
    assert _fila_reserva(reserva_primera.id).asistencia_marcada_at == marcada_at
    assert _fila_reserva(reserva_segunda.id).asistio is False


def test_d_marca_previa_del_staff_devuelve_ya_marcado_y_conserva_via(escenario):
    clase = _crear_clase(escenario.e, escenario.disciplina,
                         escenario.coach, 90)
    reserva = escenario.e.reserva(
        clase.id, escenario.alumno.id, asistio=True, tokens_gastados=1,
        via="coach", marcada_por=escenario.coach.id, marcada_at=True)

    r = _checkin(_headers(escenario.alumno), escenario.public_id)

    assert r.status_code == 200, r.text
    data = r.json()
    assert data["estado"] == "ya_marcado", data
    assert data["reserva_id"] == reserva.id
    fila = _fila_reserva(reserva.id)
    assert fila.asistencia_via == "coach"
    assert fila.asistencia_marcada_por == escenario.coach.id


def test_e_reserva_cancelada_y_clase_terminada_no_marcan(escenario):
    cancelada = _crear_clase(escenario.e, escenario.disciplina,
                             escenario.coach, 90)
    r_cancelada = escenario.e.reserva(
        cancelada.id, escenario.alumno.id, estado="cancelled")
    r = _checkin(_headers(escenario.alumno), escenario.public_id)
    assert r.status_code == 200, r.text
    assert r.json()["estado"] == "sin_reserva", r.json()
    assert _fila_reserva(r_cancelada.id).asistio is False

    terminada = _crear_clase(escenario.e, escenario.disciplina,
                             escenario.coach, -60)
    r_terminada = escenario.e.reserva(
        terminada.id, escenario.alumno.id, tokens_gastados=1)
    r2 = _checkin(_headers(escenario.alumno), escenario.public_id)
    assert r2.status_code == 200, r2.text
    assert r2.json()["estado"] == "sin_reserva", r2.json()
    assert _fila_reserva(r_terminada.id).asistio is False


def test_f_otro_tenant_y_rol_no_alumno_son_403(escenario):
    r_coach = _checkin(_headers(escenario.coach), escenario.public_id)
    assert r_coach.status_code == 403, r_coach.text
    assert "solo para alumnos" in r_coach.json()["detail"]

    tenant_ajeno, _admin_ajeno = escenario.e.tenant_con_admin()
    alumno_ajeno = escenario.e.usuario_en(tenant_ajeno, "alumno")
    r_ajeno = _checkin(_headers(alumno_ajeno), escenario.public_id)
    assert r_ajeno.status_code == 403, r_ajeno.text
    assert "otro box" in r_ajeno.json()["detail"]
