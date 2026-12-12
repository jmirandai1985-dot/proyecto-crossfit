"""
Deshacer asistencia desde el panel — `POST /asistencia/reservas/{id}/desmarcar`.

INTEGRACIÓN REAL: llama por HTTP a la API local y usa la rama de prueba de Neon.
NO se ejecuta en la validación local (la corre Jebbus).

Cómo levantar la API local en modo test (la BD debe apuntar a la rama de prueba):
    cd backend
    $env:ENVIRONMENT='test'
    $env:EMAIL_MODO='noop'
    py -3.12 -m uvicorn app.main:app --host 127.0.0.1 --port 8000

Cómo correr SOLO este archivo:
    cd backend
    $env:BOX_TEST_BASE='http://localhost:8000/api/v1'
    py -3.12 -m pytest tests/test_asistencia_desmarcar_integracion.py -q -rs

Comando completo de la suite de Asistencia:
    py -3.12 -m pytest tests/test_asistencia_desmarcar_integracion.py \
        tests/test_asistencia_clases_hoy.py tests/test_asistencia_sin_reserva.py -q -rs

DATOS: el escenario es AUTOSUFICIENTE (crea su disciplina, horario, clase, usuarios y
reservas con un marcador único) y los borra en el teardown por los IDs creados. No usa
ids fijos ni filas reales del box. Si la API no responde o no está en TEST, el test se
SALTA con el motivo; nunca se salta por "falta de datos".

Contrato:
  a) marcar -> deshacer revierte asistio y asistencia_marcada_por/at/via; tokens intactos;
     segunda llamada idempotente (200, desmarcada:false);
  b) QR (`qr_alumno`) no se deshace (409);
  c) presencia sin cargo (`sin_cargo`) no se deshace (409);
  d) clase de otro día -> 403;
  e) otro tenant -> 404;
  f) alumno/coach sin permiso admin -> 403.
"""
from datetime import time, timedelta
from types import SimpleNamespace

import pytest
import requests
from sqlalchemy import text

from app.db.database import engine
from app.utils.santiago import hoy_santiago
from tests.asistencia_factory import EscenarioAsistencia
from tests.asistencia_urls import base_test, url_test

HOY = hoy_santiago()


def _one(sql, **params):
    with engine.connect() as c:
        return c.execute(text(sql), params).first()


def _headers(usuario):
    from app.core.security import create_access_token
    token = create_access_token({
        "usuario_id": usuario.id,
        "tenant_id": usuario.tenant_id,
        "rol": usuario.rol,
        "correo": usuario.correo,
    })
    return {"Authorization": f"Bearer {token}"}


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
    """Datos propios de HOY + usuarios de los tres roles; limpieza por IDs."""
    e = EscenarioAsistencia()
    try:
        admin = e.usuario("administrador")
        coach = e.usuario("coach")
        alumno = e.usuario("alumno")
        disciplina = e.disciplina(requiere_coach=True)
        horario = e.horario(disciplina.id, HOY, time(8, 0), time(9, 0))
        clase = e.clase(horario, HOY, hora_inicio=time(8, 0), hora_fin=time(9, 0),
                        coach_id=coach.id)
        reserva = e.reserva(clase.id, alumno.id, tokens_gastados=3)
        yield SimpleNamespace(
            e=e, admin=admin, coach=coach, alumno=alumno,
            disciplina=disciplina, horario=horario, clase=clase, reserva=reserva,
        )
    finally:
        e.limpiar()


def _marcar(headers, clase_id, reserva_id):
    return requests.post(
        url_test(f"/asistencia/clases/{clase_id}/confirmar"),
        json={"asistencias": [{"reserva_id": reserva_id, "asistio": True}]},
        headers=headers, timeout=20,
    )


def _desmarcar(headers, reserva_id):
    return requests.post(
        url_test(f"/asistencia/reservas/{reserva_id}/desmarcar"),
        headers=headers, timeout=20,
    )


def _marcar_manual(headers, reserva_id):
    return requests.put(
        url_test(f"/reservas/{reserva_id}/asistencia"),
        json={"asistio": True}, headers=headers, timeout=20,
    )


def _fila_reserva(reserva_id):
    return _one(
        "SELECT asistio, tokens_gastados, asistencia_via, "
        "       asistencia_marcada_at, asistencia_marcada_por "
        "FROM reservas WHERE id = :rid", rid=reserva_id)


def test_a_marcar_y_deshacer_revierte_exacto_y_no_toca_tokens(escenario):
    headers = _headers(escenario.admin)
    antes = _fila_reserva(escenario.reserva.id)

    marcada = _marcar(headers, escenario.clase.id, escenario.reserva.id)
    assert marcada.status_code == 200, marcada.text
    tras_marcar = _fila_reserva(escenario.reserva.id)
    assert tras_marcar.asistio is True
    assert tras_marcar.asistencia_via == "batch"
    assert tras_marcar.asistencia_marcada_at is not None
    assert tras_marcar.asistencia_marcada_por == escenario.admin.id

    desmarcada = _desmarcar(headers, escenario.reserva.id)
    assert desmarcada.status_code == 200, desmarcada.text
    assert desmarcada.json()["desmarcada"] is True
    assert desmarcada.json()["via_previa"] == "batch"

    despues = _fila_reserva(escenario.reserva.id)
    assert despues.asistio is False
    assert despues.asistencia_via is None
    assert despues.asistencia_marcada_at is None
    assert despues.asistencia_marcada_por is None
    assert despues.tokens_gastados == antes.tokens_gastados == 3

    repetida = _desmarcar(headers, escenario.reserva.id)
    assert repetida.status_code == 200, repetida.text
    assert repetida.json()["desmarcada"] is False


def test_deshacer_una_marca_manual_admin(escenario):
    headers = _headers(escenario.admin)
    marcada = _marcar_manual(headers, escenario.reserva.id)
    assert marcada.status_code == 200, marcada.text
    assert _fila_reserva(escenario.reserva.id).asistencia_via == "admin"

    desmarcada = _desmarcar(headers, escenario.reserva.id)
    assert desmarcada.status_code == 200, desmarcada.text
    assert desmarcada.json()["via_previa"] == "admin"
    assert _fila_reserva(escenario.reserva.id).asistio is False


def test_b_una_asistencia_por_qr_no_se_puede_deshacer(escenario):
    alumno_qr = escenario.e.usuario("alumno")
    reserva_qr = escenario.e.reserva(
        escenario.clase.id, alumno_qr.id, asistio=True, tokens_gastados=1,
        via="qr_alumno", marcada_por=alumno_qr.id, marcada_at=True,
    )

    respuesta = _desmarcar(_headers(escenario.admin), reserva_qr.id)

    assert respuesta.status_code == 409, respuesta.text
    assert "QR" in respuesta.json()["detail"]
    fila = _fila_reserva(reserva_qr.id)
    assert fila.asistio is True
    assert fila.asistencia_via == "qr_alumno"


def test_c_una_presencia_sin_cargo_no_se_puede_deshacer(escenario):
    alumno_walkin = escenario.e.usuario("alumno")
    reserva_walkin = escenario.e.reserva(
        escenario.clase.id, alumno_walkin.id, asistio=True, tokens_gastados=0,
        via="sin_cargo", marcada_por=escenario.admin.id, marcada_at=True,
    )

    respuesta = _desmarcar(_headers(escenario.admin), reserva_walkin.id)

    assert respuesta.status_code == 409, respuesta.text
    assert "Reservas" in respuesta.json()["detail"]
    assert _fila_reserva(reserva_walkin.id).asistencia_via == "sin_cargo"



def test_d_una_clase_de_otro_dia_no_se_deshace(escenario):
    ayer = HOY - timedelta(days=1)
    horario_ayer = escenario.e.horario(
        escenario.disciplina.id, ayer, time(8, 0), time(9, 0))
    clase_ayer = escenario.e.clase(
        horario_ayer, ayer, hora_inicio=time(8, 0), hora_fin=time(9, 0))
    reserva_ayer = escenario.e.reserva(
        clase_ayer.id, escenario.alumno.id, asistio=True, via="admin",
        marcada_por=escenario.admin.id, marcada_at=True,
    )

    respuesta = _desmarcar(_headers(escenario.admin), reserva_ayer.id)

    assert respuesta.status_code == 403, respuesta.text
    assert "mismo día" in respuesta.json()["detail"]
    assert _fila_reserva(reserva_ayer.id).asistio is True


def test_e_otro_tenant_no_puede_deshacer(escenario):
    _tenant_ajeno, admin_ajeno = escenario.e.tenant_con_admin()

    respuesta = _desmarcar(_headers(admin_ajeno), escenario.reserva.id)

    assert respuesta.status_code == 404, respuesta.text


@pytest.mark.parametrize("rol", ["coach", "alumno"])
def test_f_coach_y_alumno_reciben_403(escenario, rol):
    usuario = escenario.coach if rol == "coach" else escenario.alumno

    respuesta = _desmarcar(_headers(usuario), escenario.reserva.id)

    assert respuesta.status_code == 403, respuesta.text

