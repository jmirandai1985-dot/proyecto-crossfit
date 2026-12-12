"""
`GET /asistencia/clases-hoy` -> la pestaña Asistencia del coach: TODO su día.

BUG REAL (mismo origen que el de `test_clases_coach_alcance.py`, 2026-10-14): el endpoint
recortaba la lista por `hora_inicio >= ahora` y, además, miraba SÓLO sus disciplinas. Con
eso:

  * una clase de la mañana DESAPARECÍA de la pantalla al mediodía (seguía sin marcar y el
    coach ya no la veía por ningún lado);
  * una clase EN CURSO no aparecía hasta que terminaba de empezar (hora_inicio < ahora);
  * una clase que el admin le asignó (`clases.coach_id`) o que cubre su horario vigente
    (`horarios_coach`) no aparecía si su disciplina no estaba en su lista.

QUÉ SE PRUEBA (integración real contra la API del branch TEST):

  1. el coach ve TODAS las clases de HOY que son suyas —pasada, en curso y futura— y NO ve
     una clase del box que no es suya (no se filtra de menos);
  2. una clase ASIGNADA a él de una disciplina que NO dicta se ve Y se puede abrir/marcar
     (el candado de la pestaña usa la misma definición: antes era un 403 al abrirla), y una
     clase ajena sigue dando 403;
  3. `/asistencia/clases-hoy` y `/clases/?coach_id=` devuelven lo MISMO para el mismo coach
     (una sola definición de "mis clases");
  4. los contadores de la fila son reales (`reservas_count` / `marcados_count` = reservas
     con `asistio = true`) y las reservas canceladas no cuentan.

⚠️ INTEGRACIÓN REAL: llama por HTTP a la API local y usa la rama de prueba de Neon.
El escenario es AUTOSUFICIENTE: crea su coach, disciplina, horario (con el día de semana
de HOY), clases, alumnos y reservas con un marcador único, y los borra en el teardown por
los IDs creados. No usa ids fijos ni horarios reales del box (evita
`uq_clases_horario_base_fecha`), así que pasa cualquier día de la semana.

Cómo levantar la API local en modo test (BD apuntando a la rama de prueba):
    cd backend
    $env:ENVIRONMENT='test'
    $env:EMAIL_MODO='noop'
    py -3.12 -m uvicorn app.main:app --host 127.0.0.1 --port 8000

Cómo correr este archivo:
    cd backend
    $env:BOX_TEST_BASE='http://localhost:8000/api/v1'
    py -3.12 -m pytest tests/test_asistencia_clases_hoy.py -q -rs
"""
from datetime import time, timedelta
from types import SimpleNamespace

import pytest
import requests

from app.core.security import create_access_token
from app.utils.santiago import ahora_santiago, hoy_santiago
from tests.asistencia_factory import EscenarioAsistencia
from tests.conftest import BASE

HOY = hoy_santiago()


def _token(row, rol="coach"):
    return {"Authorization": "Bearer " + create_access_token({
        "usuario_id": row.id,
        "tenant_id": row.tenant_id,
        "rol": rol,
        "correo": row.correo,
    })}


@pytest.fixture(scope="session", autouse=True)
def api_test_disponible():
    """La API local tiene que existir y estar en TEST; si no, se salta con el motivo."""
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


@pytest.fixture()
def escenario():
    """Coach, disciplina y horario PROPIOS (día de semana de HOY). Limpieza por IDs."""
    e = EscenarioAsistencia()
    try:
        coach = e.usuario("coach")
        disciplina = e.disciplina(requiere_coach=True)
        horario = e.horario(disciplina.id, HOY, time(10, 0), time(11, 0))
        yield SimpleNamespace(
            e=e, coach=coach, disciplina=disciplina, horario=horario,
        )
    finally:
        e.limpiar()


def _get(headers, ruta, **params):
    r = requests.get(f"{BASE}{ruta}", params=params, headers=headers, timeout=20)
    assert r.status_code == 200, r.text
    return r.json()


def _ids_por_asistencia(headers):
    """Ids de las clases de hoy que devuelve la pestaña Asistencia."""
    return {c["id"] for c in _get(headers, "/asistencia/clases-hoy")}


def _ids_por_mis_clases(headers, coach_id):
    """Ids de hoy de `GET /clases/?coach_id=` (las canceladas quedan fuera: la pestaña
    Asistencia tampoco las muestra)."""
    filas = _get(headers, "/clases/", coach_id=coach_id, fecha_desde=str(HOY),
                 fecha_hasta=str(HOY), limit=500)
    return {c["id"] for c in filas if not c["cancelada"]}


def _horas_de_prueba():
    """(pasada, en_curso_inicio, en_curso_fin) DENTRO del mismo día chileno.

    No se salta por el reloj: si el proceso corre cerca de medianoche, las horas se
    recortan al día actual (00:00 / 23:59:59), de modo que una clase siga siendo
    'realizada' y otra 'en_curso' sin cruzar de fecha.
    """
    ahora = ahora_santiago()
    inicio_dia = ahora.replace(hour=0, minute=0, second=0, microsecond=0)
    fin_dia = ahora.replace(hour=23, minute=59, second=59, microsecond=999999)
    pasada = max(ahora - timedelta(minutes=90), inicio_dia)
    curso_ini = max(ahora - timedelta(minutes=20), inicio_dia)
    curso_fin = min(ahora + timedelta(minutes=20), fin_dia)
    return pasada.time(), curso_ini.time(), curso_fin.time()




# ── 1. Todo el día del coach (pasadas, en curso y futuras) ─────────────────────────────
def test_el_coach_ve_todo_su_dia_no_solo_lo_que_resta(escenario):
    """La clase de la mañana sigue ahí a la tarde; la que está en curso, también."""
    horas = _horas_de_prueba()
    pasada, curso_ini, curso_fin = horas
    coach = escenario.coach

    # Las dos son SUYAS por la vía 1 (`clases.coach_id`), que no depende de sus disciplinas.
    # Horarios PROPIOS distintos: `(horario_base_id, fecha)` es UNIQUE.
    horario_pasada = escenario.e.horario(
        escenario.disciplina.id, HOY, pasada, pasada)
    horario_curso = escenario.e.horario(
        escenario.disciplina.id, HOY, curso_ini, curso_fin)
    mia_pasada = escenario.e.clase(
        horario_pasada, HOY, hora_inicio=pasada, hora_fin=pasada,
        coach_id=coach.id)
    mia_en_curso = escenario.e.clase(
        horario_curso, HOY, hora_inicio=curso_ini, hora_fin=curso_fin,
        coach_id=coach.id)

    filas = {c["id"]: c for c in _get(_token(coach), "/asistencia/clases-hoy")}
    assert mia_pasada.id in filas, (
        "la clase de HOY ya PASADA no vino en /asistencia/clases-hoy: el endpoint "
        "volvió a recortar por `hora_inicio >= ahora`")
    assert mia_en_curso.id in filas, (
        "la clase EN CURSO no vino en /asistencia/clases-hoy (hora_inicio < ahora)")
    assert filas[mia_pasada.id]["estado"] == "realizada", (
        f"la clase de {pasada} debería estar 'realizada', vino "
        f"{filas[mia_pasada.id]['estado']!r}")
    assert filas[mia_en_curso.id]["estado"] == "en_curso", (
        f"la clase de {curso_ini} debería estar 'en_curso', vino "
        f"{filas[mia_en_curso.id]['estado']!r}")
    # El contador que alimenta la fila del mockup viaja SIEMPRE (aunque sea 0).
    assert filas[mia_pasada.id]["marcados_count"] == 0, (
        "una clase sin reservas marcadas debe traer marcados_count = 0")


# ── 2. Clase asignada de OTRA disciplina: se ve Y se puede abrir/marcar ────────────────
def test_la_clase_asignada_de_otra_disciplina_se_ve_y_se_puede_marcar(escenario):
    """El caso de PROD: la clase que el admin le asignó no es de sus disciplinas."""
    coach = escenario.coach
    mia = escenario.e.clase(escenario.horario, HOY, coach_id=coach.id)
    horario_box = escenario.e.horario(
        escenario.disciplina.id, HOY, time(12, 0), time(13, 0))
    del_box = escenario.e.clase(horario_box, HOY)
    headers = _token(coach)

    ids = _ids_por_asistencia(headers)
    assert mia.id in ids, (
        "la clase ASIGNADA al coach no vino en /asistencia/clases-hoy: el filtro volvió "
        "a mirar sólo sus disciplinas (el bug de PROD)")
    assert del_box.id not in ids, (
        "el coach ve una clase del box que no es suya (misma disciplina, sin coach)")

    # Y el candado de la pestaña tiene que dejar abrir/marcar lo MISMO que muestra.
    r_mia = requests.get(f"{BASE}/asistencia/clases/{mia.id}/alumnos",
                         headers=headers, timeout=20)
    assert r_mia.status_code == 200, (
        f"el coach no puede abrir la clase que su propia pantalla le muestra: "
        f"{r_mia.status_code} {r_mia.text[:200]}")
    # El batch con una reserva que no es de esa clase da 400 (no 403): prueba de que el
    # candado dejó pasar al coach. El 422 no sirve para esto: FastAPI valida el body
    # ANTES del candado (una lista vacía no llega ni a ejecutar el endpoint).
    r_confirmar = requests.post(
        f"{BASE}/asistencia/clases/{mia.id}/confirmar",
        json={"asistencias": [{"reserva_id": 999999999, "asistio": True}]},
        headers=headers, timeout=20)
    assert r_confirmar.status_code == 400, (
        f"el candado del coach debía dejar pasar el batch (400 por reserva ajena) y dio "
        f"{r_confirmar.status_code}: {r_confirmar.text[:200]}")

    r_ajena = requests.get(f"{BASE}/asistencia/clases/{del_box.id}/alumnos",
                           headers=headers, timeout=20)
    assert r_ajena.status_code == 403, (
        f"una clase ajena DEBE seguir dando 403, dio {r_ajena.status_code}")



# ── 3. Una sola definición de "mis clases" ────────────────────────────────────────────
def test_la_pestana_y_mis_clases_devuelven_lo_mismo(escenario):
    """`/asistencia/clases-hoy` y `/clases/?coach_id=` no pueden discrepar."""
    coach = escenario.coach
    mia = escenario.e.clase(escenario.horario, HOY, coach_id=coach.id)
    horario_box = escenario.e.horario(
        escenario.disciplina.id, HOY, time(12, 0), time(13, 0))
    del_box = escenario.e.clase(horario_box, HOY)   # misma disciplina, sin coach
    headers = _token(coach)

    de_la_pestana = _ids_por_asistencia(headers)
    de_mis_clases = _ids_por_mis_clases(headers, coach.id)
    assert de_la_pestana == de_mis_clases, (
        "la pestaña Asistencia y `GET /clases/?coach_id=` dicen cosas distintas del "
        f"mismo día: sólo en la pestaña {de_la_pestana - de_mis_clases}, sólo en "
        f"mis-clases {de_mis_clases - de_la_pestana}")
    assert mia.id in de_la_pestana and del_box.id not in de_la_pestana


# ── 4. Los contadores de la fila son reales ───────────────────────────────────────────
def test_los_contadores_de_la_clase_son_los_de_sus_reservas(escenario):
    """`reservas_count` = reservas vigentes; `marcados_count` = las que ya están presentes."""
    coach = escenario.coach
    alumnos = [escenario.e.usuario("alumno") for _ in range(3)]
    mia = escenario.e.clase(escenario.horario, HOY, coach_id=coach.id)

    escenario.e.reserva(mia.id, alumnos[0].id, asistio=True)     # vino
    escenario.e.reserva(mia.id, alumnos[1].id, asistio=True)     # vino
    escenario.e.reserva(mia.id, alumnos[2].id, asistio=False)    # reservó y faltó
    escenario.e.reserva(mia.id, alumnos[2].id, asistio=True,
                        estado="cancelada")                       # cancelada: no cuenta

    fila = next((c for c in _get(_token(coach), "/asistencia/clases-hoy")
                 if c["id"] == mia.id), None)
    assert fila is not None, "la clase de prueba no vino en /asistencia/clases-hoy"
    assert fila["reservas_count"] == 3, (
        f"reservas_count debe contar las 3 vigentes (la cancelada queda fuera), "
        f"dio {fila['reservas_count']}")
    assert fila["marcados_count"] == 2, (
        f"marcados_count debe contar las 2 que asistieron, dio {fila['marcados_count']}")

