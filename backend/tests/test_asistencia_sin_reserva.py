"""
Walk-in del coach — `POST /asistencia/clases/{id}/sin-reserva` y `GET .../elegibles`.

INTEGRACIÓN REAL: llama por HTTP a la API local y usa la rama de prueba de Neon.
El escenario es AUTOSUFICIENTE: crea su propia disciplina, horario (con el día de HOY),
clase de hoy y clase de ayer, admin, coach, alumnos con/sin plan y un alumno de otro box.
Todo se borra en el teardown por los IDs creados; no depende de filas reales del box ni
se salta por falta de datos. Sólo se salta si la API local no responde o no está en TEST.

Cómo levantar la API local en modo test (BD apuntando a la rama de prueba):
    cd backend
    $env:ENVIRONMENT='test'
    $env:EMAIL_MODO='noop'
    py -3.12 -m uvicorn app.main:app --host 127.0.0.1 --port 8000

Cómo correr este archivo:
    cd backend
    $env:BOX_TEST_BASE='http://localhost:8000/api/v1'
    py -3.12 -m pytest tests/test_asistencia_sin_reserva.py -q -rs

Contrato:
  1. `elegibles` usa el mismo predicado de `POST /reservas`;
  2. sin plan → 409 y nada escrito;
  2b. plan vigente sin créditos → 201, presente sin cargo, aforo +1 y auditoría;
  3. con plan y créditos → 409 (camino de la reserva normal);
  4. repetir el alta → 400;
  5. alumno de otro box → 404; alumno no puede → 403; coach ajeno → 403;
  6. clase de otro día → 403.
"""
from datetime import time, timedelta
from types import SimpleNamespace

import pytest
import requests
from sqlalchemy import text

from app.core.security import create_access_token
from app.db.database import engine
from app.utils.santiago import hoy_santiago
from tests.asistencia_factory import EscenarioAsistencia
from tests.conftest import BASE

HOY = hoy_santiago()


def _one(sql, **params):
    with engine.connect() as c:
        return c.execute(text(sql), params).first()


def _headers(usuario, rol=None):
    token = create_access_token({
        "usuario_id": usuario.id,
        "tenant_id": usuario.tenant_id,
        "rol": rol or usuario.rol,
        "correo": usuario.correo,
    })
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="session", autouse=True)
def api_test_disponible():
    """Si la API no responde o no está en TEST, se salta con un mensaje claro."""
    raiz = BASE.replace("/api/v1", "")
    try:
        respuesta = requests.get(f"{raiz}/debug/db-url", timeout=3)
    except requests.RequestException as error:
        pytest.skip(
            "La API local no responde en "
            f"{BASE}. Levantala con ENVIRONMENT=test y EMAIL_MODO=noop "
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


@pytest.fixture(scope="module")
def escenario():
    """Todos los datos del módulo, propios y limpiados al final por IDs."""
    e = EscenarioAsistencia()
    try:
        staff = e.usuario("administrador")
        coach = e.usuario("coach")
        alumno_sin_plan = e.usuario("alumno")
        alumno_con_plan = e.usuario("alumno")
        alumno_sin_creditos = e.usuario("alumno")

        disciplina = e.disciplina(requiere_coach=True)
        horario = e.horario(disciplina.id, HOY, time(10, 0), time(11, 0))
        clase = e.clase(horario, HOY, hora_inicio=time(10, 0), hora_fin=time(11, 0))

        plan_creditos = e.plan(creditos=5)
        e.suscripcion(alumno_con_plan.id, plan_creditos.id, 5)
        plan_sin_creditos = e.plan(creditos=0)
        e.suscripcion(alumno_sin_creditos.id, plan_sin_creditos.id, 0)

        ayer = HOY - timedelta(days=1)
        horario_ayer = e.horario(disciplina.id, ayer, time(10, 0), time(11, 0))
        clase_ayer = e.clase(
            horario_ayer, ayer, hora_inicio=time(10, 0), hora_fin=time(11, 0))

        _tenant_ajeno, _admin_ajeno = e.tenant_con_admin()
        alumno_ajeno = e.usuario_en(_tenant_ajeno, "alumno")

        yield SimpleNamespace(
            e=e, staff=staff, coach=coach, clase=clase, clase_ayer=clase_ayer,
            alumno_sin_plan=alumno_sin_plan, alumno_con_plan=alumno_con_plan,
            alumno_sin_creditos=alumno_sin_creditos, alumno_ajeno=alumno_ajeno,
        )
    finally:
        e.limpiar()


def test_elegibles_trae_el_predicado_de_reservas(escenario):
    """(1) La lista del modal: quién puede reservar, quién no y quién ya está."""
    r = requests.get(f"{BASE}/asistencia/clases/{escenario.clase.id}/elegibles",
                     headers=_headers(escenario.staff), timeout=20)
    assert r.status_code == 200, r.text
    alumnos = r.json()["alumnos"]
    assert alumnos, "la lista no puede venir vacía en un box con alumnos"

    por_id = {a["alumno_id"]: a for a in alumnos}
    assert escenario.alumno_sin_plan.id in por_id, "tiene que estar el alumno sin plan"
    fila = por_id[escenario.alumno_sin_plan.id]
    assert fila["plan_vigente"] is False
    assert fila["puede_reservar"] is False, "sin plan vigente no puede reservar"

    # `puede_reservar` es el MISMO predicado de `POST /reservas`: exige plan vigente.
    for alumno in alumnos:
        if alumno["puede_reservar"]:
            assert alumno["plan_vigente"], f"{alumno['nombre']}: puede reservar sin plan vigente"


def test_sin_plan_da_409_y_no_escribe_nada(escenario):
    """(2) El alumno SIN plan activo no entrena gratis: 409 y nada escrito."""
    antes = _one("SELECT asistentes_confirmados FROM clases WHERE id = :c",
                 c=escenario.clase.id)

    r = requests.post(f"{BASE}/asistencia/clases/{escenario.clase.id}/sin-reserva",
                      json={"alumno_id": escenario.alumno_sin_plan.id},
                      headers=_headers(escenario.staff), timeout=20)
    assert r.status_code == 409, r.text
    assert "no tiene un plan activo" in r.json()["detail"]
    assert "Debe contratar un plan" in r.json()["detail"]

    # Ni reserva, ni aforo, ni auditoría: la acción se bloquea ANTES de escribir.
    assert _one("SELECT 1 FROM reservas WHERE clase_id = :c AND alumno_id = :a",
                c=escenario.clase.id, a=escenario.alumno_sin_plan.id) is None
    despues = _one("SELECT asistentes_confirmados FROM clases WHERE id = :c",
                   c=escenario.clase.id)
    assert despues.asistentes_confirmados == antes.asistentes_confirmados


def test_plan_sin_creditos_entra_presente_y_sin_cargo(escenario):
    """(2b) El único walk-in que queda: plan vigente SIN créditos → presente y 0 créditos."""
    antes = _one("SELECT asistentes_confirmados FROM clases WHERE id = :c",
                 c=escenario.clase.id)

    r = requests.post(f"{BASE}/asistencia/clases/{escenario.clase.id}/sin-reserva",
                      json={"alumno_id": escenario.alumno_sin_creditos.id},
                      headers=_headers(escenario.staff), timeout=20)
    assert r.status_code == 201, r.text
    datos = r.json()
    assert datos["cargo"] == "sin_cargo"

    fila = _one("SELECT asistio, tokens_gastados, asistencia_via "
                "FROM reservas WHERE id = :r", r=datos["reserva_id"])
    assert fila.asistio is True, "el punto del walk-in: entra PRESENTE"
    assert fila.tokens_gastados == 0, "no se le cobra: 0 créditos gastados"
    assert fila.asistencia_via == "sin_cargo"

    despues = _one("SELECT asistentes_confirmados FROM clases WHERE id = :c",
                   c=escenario.clase.id)
    assert despues.asistentes_confirmados == antes.asistentes_confirmados + 1, \
        "el aforo sube igual que con una reserva"

    audit = _one("SELECT detalle FROM auditoria WHERE entidad = 'reserva' "
                 "AND entidad_id = :r", r=datos["reserva_id"])
    assert audit is not None, "queda el rastro: dar por presente sin cobro es sensible"

    # Y el alumno aparece en la lista de la clase (lo que el coach ve al marcarla).
    lista = requests.get(f"{BASE}/asistencia/clases/{escenario.clase.id}/alumnos",
                         headers=_headers(escenario.staff), timeout=20)
    assert lista.status_code == 200, lista.text
    assert escenario.alumno_sin_creditos.id in {
        a["alumno_id"] for a in lista.json()["reservas"]}



def test_repetir_el_alta_da_400(escenario):
    """(4) La presencia no se duplica (con su propio alumno, sin depender de otro test)."""
    alumno = escenario.e.usuario("alumno")
    plan = escenario.e.plan(creditos=0)
    escenario.e.suscripcion(alumno.id, plan.id, 0)
    primera = requests.post(
        f"{BASE}/asistencia/clases/{escenario.clase.id}/sin-reserva",
        json={"alumno_id": alumno.id}, headers=_headers(escenario.staff), timeout=20)
    assert primera.status_code == 201, primera.text

    r = requests.post(f"{BASE}/asistencia/clases/{escenario.clase.id}/sin-reserva",
                      json={"alumno_id": alumno.id},
                      headers=_headers(escenario.staff), timeout=20)
    assert r.status_code == 400, r.text
    assert "reserva activa" in r.json()["detail"]


def test_con_plan_y_creditos_no_entra_por_aca(escenario):
    """(3) El candado del dinero: con plan y créditos, el camino es la reserva normal."""
    r = requests.post(f"{BASE}/asistencia/clases/{escenario.clase.id}/sin-reserva",
                      json={"alumno_id": escenario.alumno_con_plan.id},
                      headers=_headers(escenario.staff), timeout=20)
    assert r.status_code == 409, r.text
    assert "créditos" in r.json()["detail"]
    assert _one("SELECT 1 FROM reservas WHERE clase_id = :c AND alumno_id = :a",
                c=escenario.clase.id, a=escenario.alumno_con_plan.id) is None, \
        "no se escribe nada"


def test_un_alumno_no_puede_agregarse(escenario):
    """(5) Permisos: el endpoint es del staff."""
    r = requests.post(f"{BASE}/asistencia/clases/{escenario.clase.id}/sin-reserva",
                      json={"alumno_id": escenario.alumno_sin_plan.id},
                      headers=_headers(escenario.alumno_sin_plan), timeout=20)
    assert r.status_code == 403, r.text


def test_alumno_de_otro_box_da_404(escenario):
    """(5) Frontera de tenant: no se agrega gente de otro box."""
    r = requests.post(f"{BASE}/asistencia/clases/{escenario.clase.id}/sin-reserva",
                      json={"alumno_id": escenario.alumno_ajeno.id},
                      headers=_headers(escenario.staff), timeout=20)
    assert r.status_code == 404, r.text


def test_clase_que_no_es_de_hoy_da_403(escenario):
    """(6) La ventana de corrección es la del marcado: sólo el día de la clase."""
    r = requests.post(f"{BASE}/asistencia/clases/{escenario.clase_ayer.id}/sin-reserva",
                      json={"alumno_id": escenario.alumno_sin_plan.id},
                      headers=_headers(escenario.staff), timeout=20)
    assert r.status_code == 403, r.text


def test_coach_de_otra_disciplina_da_403(escenario):
    """(5) Un coach sin relación con la clase no agrega gente (ni asignado ni disciplina)."""
    r = requests.post(f"{BASE}/asistencia/clases/{escenario.clase.id}/sin-reserva",
                      json={"alumno_id": escenario.alumno_sin_plan.id},
                      headers=_headers(escenario.coach), timeout=20)
    assert r.status_code == 403, r.text
