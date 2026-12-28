"""GET /api/v1/clases/asistentes — INTEGRACIÓN REAL (la corre Jebbus en TEST).

Llama por HTTP a la API local y usa la rama de prueba de Neon. NO se ejecuta en
la validación local ni en Fase 1: se deja escrito para la corrida de Jebbus.

Cómo levantar la API local en modo test (la BD debe apuntar a la rama de prueba):
    cd backend
    $env:ENVIRONMENT='test'
    $env:EMAIL_MODO='noop'
    py -3.12 -m uvicorn app.main:app --host 127.0.0.1 --port 8000

Cómo correr SOLO este archivo:
    cd backend
    $env:BOX_TEST_BASE='http://localhost:8000/api/v1'
    py -3.12 -m pytest tests/test_asistentes_clases_integracion.py -q -rs

Contrato que fija:
  a) el mapa va por clase_id y cada asistente trae SOLO alumno_id y nombre;
  b) las reservas canceladas no aparecen;
  c) es_prueba = true se excluye, salvo el propio usuario que consulta;
     un usuario anonimizado se excluye siempre;
  d) las clases de OTRO tenant no se filtran (aislamiento por tenant);
  e) el orden es por fecha_reserva ascendente (orden de llegada);
  f) un rango de más de 14 días (o invertido) responde 422 con mensaje claro;
  g) un alumno autenticado puede consultar (no hace falta ser staff).

DATOS: cada escenario crea sus propias filas con `EscenarioAsistencia` y las
borra en el teardown por IDs.
"""
from datetime import date, datetime, time, timedelta, timezone
from types import SimpleNamespace

import pytest
import requests
from sqlalchemy import text

from app.core.security import create_access_token
from app.db.database import engine
from tests.asistencia_factory import EscenarioAsistencia
from tests.asistencia_urls import base_test, url_test


def _headers(usuario):
    token = create_access_token({
        "usuario_id": usuario.id,
        "tenant_id": usuario.tenant_id,
        "rol": usuario.rol,
        "correo": usuario.correo,
    })
    return {"Authorization": f"Bearer {token}"}


def _get_asistentes(headers, desde, hasta):
    return requests.get(
        url_test(
            f"/clases/asistentes?fecha_desde={desde}&fecha_hasta={hasta}"),
        headers=headers, timeout=20,
    )


def _marcar(db_engine, sql, **params):
    with db_engine.begin() as conexion:
        conexion.execute(text(sql), params)


def _crear_clase(e, dia, coach, disciplina, cupo_maximo=20):
    """Clase propia (18:00-19:00) del día indicado, con horario propio."""
    horario = e.horario(disciplina.id, dia, time(18, 0), time(19, 0),
                        cupo_maximo=cupo_maximo)
    return e.clase(horario, dia, hora_inicio=time(18, 0), hora_fin=time(19, 0),
                   coach_id=coach.id, cupo_maximo=cupo_maximo)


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
    """Box 1 con una clase propia (día propio, lejos de hoy) y un alumno."""
    e = EscenarioAsistencia()
    dia = date.today() + timedelta(days=5)
    try:
        coach = e.usuario("coach")
        disciplina = e.disciplina(requiere_coach=True)
        clase = _crear_clase(e, dia, coach, disciplina)
        alumno = e.usuario("alumno", nombre="Camila Rojas")
        yield SimpleNamespace(e=e, dia=dia, coach=coach, disciplina=disciplina,
                             clase=clase, alumno=alumno)
    finally:
        e.limpiar()


def _lista_de_clase(respuesta, clase_id):
    return respuesta.json().get("asistentes", {}).get(str(clase_id))


# ── a) + g) payload mínimo y cualquier alumno autenticado puede consultar ────
def test_payload_solo_alumno_id_y_nombre_y_alumno_puede_consultar(escenario):
    s = escenario
    s.e.reserva(s.clase.id, s.alumno.id)

    respuesta = _get_asistentes(_headers(s.alumno), s.dia, s.dia)

    assert respuesta.status_code == 200, respuesta.text
    lista = _lista_de_clase(respuesta, s.clase.id)
    assert lista == [{"alumno_id": s.alumno.id, "nombre": "Camila Rojas"}]
    for asistente in lista:
        assert set(asistente) == {"alumno_id", "nombre"}, (
            "el asistente solo puede exponer alumno_id y nombre")


def test_un_alumno_autenticado_puede_consultar(escenario):
    s = escenario
    respuesta = _get_asistentes(_headers(s.alumno), s.dia, s.dia)
    assert respuesta.status_code == 200, respuesta.text
    assert isinstance(respuesta.json().get("asistentes"), dict)


# ── b) la reserva cancelada no aparece ──────────────────────────────────────
def test_reserva_cancelada_no_aparece(escenario):
    s = escenario
    cancelado = s.e.usuario("alumno", nombre="Diego Soto")
    s.e.reserva(s.clase.id, s.alumno.id)
    s.e.reserva(s.clase.id, cancelado.id, estado="cancelled")

    respuesta = _get_asistentes(_headers(s.alumno), s.dia, s.dia)

    assert respuesta.status_code == 200, respuesta.text
    ids = [a["alumno_id"] for a in _lista_de_clase(respuesta, s.clase.id)]
    assert ids == [s.alumno.id]


# ── c) es_prueba excluido salvo el propio usuario; anonimizado siempre ──────
def test_es_prueba_excluido_salvo_el_propio_y_anonimizado_siempre_excluido(escenario):
    s = escenario
    prueba = s.e.usuario("alumno", nombre="Cuenta Prueba")
    anonimo = s.e.usuario("alumno", nombre="Usuario Anonimizado")
    _marcar(engine, "UPDATE usuarios SET es_prueba = true WHERE id = :i",
            i=prueba.id)
    _marcar(engine, "UPDATE usuarios SET anonimizado_en = now() WHERE id = :i",
            i=anonimo.id)
    s.e.reserva(s.clase.id, s.alumno.id)
    s.e.reserva(s.clase.id, prueba.id)
    s.e.reserva(s.clase.id, anonimo.id)

    # Consultada por el alumno real: la cuenta de prueba y el anonimizado no están.
    propia = _get_asistentes(_headers(s.alumno), s.dia, s.dia)
    ids = {a["alumno_id"] for a in _lista_de_clase(propia, s.clase.id)}
    assert ids == {s.alumno.id}

    # Consultada por la cuenta es_prueba: se ve a sí misma (el "Tú" propio),
    # pero el usuario anonimizado sigue excluido.
    de_prueba = _get_asistentes(_headers(prueba), s.dia, s.dia)
    ids_prueba = {a["alumno_id"] for a in _lista_de_clase(de_prueba, s.clase.id)}
    assert ids_prueba == {prueba.id, s.alumno.id}


# ── d) aislamiento por tenant ───────────────────────────────────────────────
def test_aislamiento_por_tenant(escenario):
    s = escenario
    s.e.reserva(s.clase.id, s.alumno.id)
    tenant_b, _admin_b = s.e.tenant_con_admin()
    e_b = EscenarioAsistencia(tenant_id=tenant_b)
    try:
        coach_b = e_b.usuario("coach")
        disciplina_b = e_b.disciplina(requiere_coach=True)
        clase_b = _crear_clase(e_b, s.dia, coach_b, disciplina_b)
        alumno_b = e_b.usuario("alumno", nombre="Alumno Otro Box")
        e_b.reserva(clase_b.id, alumno_b.id)

        # El box 1 no ve la clase del box 2 y sí ve la suya.
        respuesta_a = _get_asistentes(_headers(s.alumno), s.dia, s.dia)
        assert respuesta_a.status_code == 200, respuesta_a.text
        mapa_a = respuesta_a.json()["asistentes"]
        assert str(clase_b.id) not in mapa_a
        assert [a["alumno_id"] for a in mapa_a.get(str(s.clase.id), [])] == [
            s.alumno.id]

        # El box 2 solo ve su propia clase.
        respuesta_b = _get_asistentes(_headers(alumno_b), s.dia, s.dia)
        assert respuesta_b.status_code == 200, respuesta_b.text
        mapa_b = respuesta_b.json()["asistentes"]
        assert str(clase_b.id) in mapa_b
        assert str(s.clase.id) not in mapa_b
    finally:
        e_b.limpiar()


# ── e) orden por fecha_reserva ascendente ───────────────────────────────────
def test_orden_por_fecha_reserva(escenario):
    s = escenario
    primero = s.e.usuario("alumno", nombre="Primero Llegado")
    segundo = s.e.usuario("alumno", nombre="Segundo Llegado")
    tercero = s.e.usuario("alumno", nombre="Tercero Llegado")
    reserva_segundo = s.e.reserva(s.clase.id, segundo.id)
    reserva_tercero = s.e.reserva(s.clase.id, tercero.id)
    reserva_primero = s.e.reserva(s.clase.id, primero.id)

    base = datetime.now(timezone.utc) - timedelta(days=1)
    _marcar(engine, "UPDATE reservas SET fecha_reserva = :f WHERE id = :r",
            f=base, r=reserva_primero.id)
    _marcar(engine, "UPDATE reservas SET fecha_reserva = :f WHERE id = :r",
            f=base + timedelta(minutes=5), r=reserva_segundo.id)
    _marcar(engine, "UPDATE reservas SET fecha_reserva = :f WHERE id = :r",
            f=base + timedelta(minutes=10), r=reserva_tercero.id)

    respuesta = _get_asistentes(_headers(s.alumno), s.dia, s.dia)

    assert respuesta.status_code == 200, respuesta.text
    nombres = [a["nombre"] for a in _lista_de_clase(respuesta, s.clase.id)]
    assert nombres == ["Primero Llegado", "Segundo Llegado", "Tercero Llegado"]


# ── f) rango > 14 días o invertido: 422 con mensaje claro ───────────────────
def test_rango_mayor_a_14_dias_se_rechaza(escenario):
    s = escenario
    hasta = s.dia + timedelta(days=14)   # 15 días calendario inclusive
    respuesta = _get_asistentes(_headers(s.alumno), s.dia, hasta)
    assert respuesta.status_code in (400, 422), respuesta.text
    assert "14" in str(respuesta.json().get("detail"))


def test_rango_invertido_se_rechaza(escenario):
    s = escenario
    respuesta = _get_asistentes(
        _headers(s.alumno), s.dia, s.dia - timedelta(days=1))
    assert respuesta.status_code in (400, 422), respuesta.text
    assert "anterior" in str(respuesta.json().get("detail"))

