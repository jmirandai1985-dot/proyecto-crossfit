"""Un alumno no puede reservar DOS clases distintas el mismo día a la misma hora.

Regla nueva de `POST /reservas`: si el alumno (no staff) ya tiene una reserva
VIVA en una clase no cancelada con la misma `fecha` y la misma `hora_inicio`
que la clase pedida, responde 400 con

    "Ya tienes una clase reservada a esa hora. Cancélala si quieres cambiarte."

sin descontar crédito, sin incrementar `asistentes_confirmados` y sin crear la
reserva. La comparación es fecha + hora_inicio EXACTA (no rangos que se
traslapan) y el staff que reserva en nombre del alumno queda exento.

Corre contra la rama TEST (TestClient en proceso, sin levantar servidor):

    Remove-Item Env:DIRECT_URL -ErrorAction SilentlyContinue
    $env:ENVIRONMENT="test"
    $env:EMAIL_MODO="noop"
    py -3.12 -m pytest tests/test_reserva_misma_hora.py -q -rfE --tb=short --noconftest

Todo lo que crea (alumno, staff, plan, suscripción, horarios y clases ficticias)
se borra al terminar cada test. Cada clase usa su PROPIO horario base ficticio:
`clases` tiene UNIQUE (horario_base_id, fecha) (`uq_clases_horario_base_fecha`).
"""
import sys
import uuid
from datetime import datetime, time, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.config import is_test_db_url, settings                     # noqa: E402
from app.core.security import create_access_token                       # noqa: E402
from app.utils.santiago import SANTIAGO, hoy_santiago                   # noqa: E402
from shared.estados import ESTADO_CANCELADO                             # noqa: E402

TENANT_ID = 1
BASE = "/api/v1/reservas"
DETAIL_BLOQUEO = (
    "Ya tienes una clase reservada a esa hora. Cancélala si quieres cambiarte."
)

# Horas "raras" fuera del horario del box: el seed no las usa y así los horarios
# ficticios no chocan con `uq_horario_unico`
# (disciplina_id, dia_semana, hora_inicio, hora_fin).
HORA_A = (time(3, 10), time(3, 50))     # franja "07:00" de los casos
HORA_B = (time(4, 10), time(4, 50))     # franja "08:00" (hora distinta)
VENTANA_RARA_DESDE = time(3, 0)
VENTANA_RARA_HASTA = time(5, 0)         # exclusivo: 03:00 a 04:59


def _borrar_restos_horas_raras(db):
    """Borra restos de corridas anteriores fallidas del tenant del test y de las
    horas raras (03:00 a 04:59), respetando FKs: asistencias/reservas de esas
    clases -> clases -> horarios.
    """
    parametros = {"t": TENANT_ID, "h0": VENTANA_RARA_DESDE, "h1": VENTANA_RARA_HASTA}
    clases_raras = (
        "SELECT id FROM clases "
        "WHERE tenant_id = :t AND hora_inicio >= :h0 AND hora_inicio < :h1"
    )
    db.execute(text("DELETE FROM asistencias WHERE clase_id IN (" + clases_raras + ")"),
               parametros)
    db.execute(text("DELETE FROM reservas WHERE clase_id IN (" + clases_raras + ")"),
               parametros)
    db.execute(text(
        "DELETE FROM clases WHERE tenant_id = :t AND hora_inicio >= :h0 AND hora_inicio < :h1"),
        parametros)
    db.execute(text(
        "DELETE FROM horarios WHERE tenant_id = :t AND hora_inicio >= :h0 AND hora_inicio < :h1"),
        parametros)
    db.commit()


@pytest.fixture
def db():
    """Sesión contra la MISMA rama TEST que ve la app (falla cerrado)."""
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad "
                    "(define ENVIRONMENT=test / revisa .env.test)")
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture
def cliente():
    """`TestClient` del app real: no levanta servidor, pega contra la BD del proceso (TEST)."""
    from fastapi.testclient import TestClient
    from app.main import app

    return TestClient(app)


@pytest.fixture
def escenario(db):
    """Alumno y staff NUEVOS (ficticios) + plan/suscripción con 20 créditos + 4 horarios
    y clases propias (un horario base por clase para no chocar con el UNIQUE).

    Clases del escenario (todas con cupo 20 y `cancelada = false`; las horas
    reales son "raras", fuera del horario del box, para no chocar con el seed
    ni con `uq_horario_unico`):
      * a_07_dia                  -> día D a las 03:10-03:50 (disciplina 1)
      * b_07_otra_disciplina      -> día D a las 03:10-03:50 (OTRA disciplina) = la que se intenta
      * c_08_dia                  -> día D a las 04:10-04:50 (misma disciplina que b)
      * d_07_otro_dia             -> día D+1 a las 03:10-03:50 (misma disciplina que b)
    No se toca ninguna clase/usuario del seed.
    """
    sufijo = uuid.uuid4().hex[:12]
    hoy = hoy_santiago()
    dia = hoy + timedelta(days=1)
    otro_dia = hoy + timedelta(days=2)
    ids = {"alumno_id": None, "staff_id": None, "plan_id": None, "sub_id": None,
           "horarios": [], "clases": {}}
    try:
        # Restos de corridas fallidas anteriores: SOLO tenant del test y horas 03:00-04:59.
        _borrar_restos_horas_raras(db)

        ids["alumno_id"] = db.execute(text("""
            INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol, activo, estado,
                                  created_at)
            VALUES (:t, :r, 'Alumno Misma Hora TEST', :c, 'x', 'alumno', true, 'activo', :alta)
            RETURNING id"""),
            {"t": TENANT_ID, "r": f"98{sufijo[:8]}-9",
             "c": f"misma.hora.{sufijo}@test.local",
             "alta": datetime.now(SANTIAGO)}).scalar()

        ids["staff_id"] = db.execute(text("""
            INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol, activo, estado,
                                  created_at)
            VALUES (:t, :r, 'Admin Misma Hora TEST', :c, 'x', 'administrador', true, 'activo', :alta)
            RETURNING id"""),
            {"t": TENANT_ID, "r": f"96{sufijo[:8]}-9",
             "c": f"staff.misma.hora.{sufijo}@test.local",
             "alta": datetime.now(SANTIAGO)}).scalar()

        ids["plan_id"] = db.execute(text("""
            INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp, duracion_dias,
                                activo, es_comercial)
            VALUES (:t, :n, 20, false, 0, 30, true, true)
            RETURNING id"""),
            {"t": TENANT_ID, "n": f"Plan misma hora TEST {sufijo}"}).scalar()

        ids["sub_id"] = db.execute(text("""
            INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado, creditos_totales,
                                       creditos_disponibles, fecha_inicio, fecha_expiracion)
            VALUES (:t, :u, :p, CAST('activo' AS estado_suscripcion), 20, 20, :i, :f)
            RETURNING id"""),
            {"t": TENANT_ID, "u": ids["alumno_id"], "p": ids["plan_id"],
             "i": datetime.now(SANTIAGO),
             "f": datetime.combine(hoy + timedelta(days=10), time(23, 59, 59),
                                   tzinfo=SANTIAGO)}).scalar()

        disciplinas = [fila[0] for fila in db.execute(text(
            "SELECT id FROM disciplinas WHERE tenant_id = :t ORDER BY id LIMIT 2"),
            {"t": TENANT_ID}).fetchall()]
        if len(disciplinas) < 2:
            pytest.skip("TEST no tiene dos disciplinas para armar el escenario")
        disciplina_1, disciplina_2 = disciplinas

        def _clase(clave, disciplina_id, fecha, hora_inicio, hora_fin):
            # Horario base PROPIO por clase: `(horario_base_id, fecha)` es UNIQUE
            # (`uq_clases_horario_base_fecha`) y `(disciplina_id, dia_semana,
            # hora_inicio, hora_fin)` también (`uq_horario_unico`). Con las horas
            # raras: a y b comparten hora pero cambian de disciplina; c usa otra
            # hora; d usa la misma hora/disciplina que b pero OTRO día de semana.
            horario_id = db.execute(text("""
                INSERT INTO horarios (tenant_id, disciplina_id, dia_semana, hora_inicio,
                                      hora_fin, cupo_maximo, activo)
                VALUES (:t, :d, :dia, :hi, :hf, 20, true)
                RETURNING id"""),
                {"t": TENANT_ID, "d": disciplina_id, "dia": fecha.weekday(),
                 "hi": hora_inicio, "hf": hora_fin}).scalar()
            # Se registra apenas se crea: si algo falla después, el finally lo borra.
            ids["horarios"].append(horario_id)

            clase_id = db.execute(text("""
                INSERT INTO clases (tenant_id, horario_base_id, disciplina_id, fecha, hora_inicio,
                                    hora_fin, cupo_maximo, cupo_original, asistentes_confirmados,
                                    cancelada)
                VALUES (:t, :h, :d, :f, :hi, :hf, 20, 20, 0, false)
                RETURNING id"""),
                {"t": TENANT_ID, "h": horario_id, "d": disciplina_id, "f": fecha,
                 "hi": hora_inicio, "hf": hora_fin}).scalar()
            ids["clases"][clave] = clase_id

        _clase("a_07_dia", disciplina_1, dia, *HORA_A)
        _clase("b_07_otra_disciplina", disciplina_2, dia, *HORA_A)
        _clase("c_08_dia", disciplina_2, dia, *HORA_B)
        _clase("d_07_otro_dia", disciplina_2, otro_dia, *HORA_A)

        db.commit()
        yield ids
    finally:
        # Corre SIEMPRE (incluso si la creación falló a medias): cada borrado va
        # en su propia transacción para que un fallo no deje sin limpiar el resto.
        db.rollback()

        def _borrar(sql, params):
            try:
                db.execute(text(sql), params)
                db.commit()
            except Exception as e:      # el borrado no debe tapar el fallo real del test
                db.rollback()
                print(f"\n[WARN] no se pudo limpiar ({sql.split()[2]}): {e}")

        if ids["alumno_id"]:
            _borrar("DELETE FROM reservas WHERE alumno_id = :a",
                    {"a": ids["alumno_id"]})
        for clase_id in ids["clases"].values():
            _borrar("DELETE FROM clases WHERE id = :c", {"c": clase_id})
        for horario_id in ids["horarios"]:
            _borrar("DELETE FROM horarios WHERE id = :h", {"h": horario_id})
        if ids["staff_id"]:
            _borrar("DELETE FROM auditoria WHERE usuario_id = :u",
                    {"u": ids["staff_id"]})
        if ids["alumno_id"]:
            _borrar("DELETE FROM suscripciones WHERE usuario_id = :a",
                    {"a": ids["alumno_id"]})
        if ids["plan_id"]:
            _borrar("DELETE FROM planes WHERE id = :p", {"p": ids["plan_id"]})
        if ids["alumno_id"]:
            _borrar("DELETE FROM usuarios WHERE id = :a", {"a": ids["alumno_id"]})
        if ids["staff_id"]:
            _borrar("DELETE FROM usuarios WHERE id = :u", {"u": ids["staff_id"]})


def _headers(usuario_id, rol):
    """Token REAL del usuario (mismo camino que el navegador)."""
    return {"Authorization": "Bearer " + create_access_token({
        "usuario_id": usuario_id, "tenant_id": TENANT_ID, "rol": rol,
        "correo": f"misma.hora.{usuario_id}@test.local",
    })}


def _reservar(cliente, headers, alumno_id, clase_id):
    return cliente.post(BASE, headers=headers, json={
        "clase_id": clase_id, "alumno_id": alumno_id, "tenant_id": TENANT_ID,
    })


def _creditos(db, sub_id):
    return db.execute(text("SELECT creditos_disponibles FROM suscripciones WHERE id = :s"),
                      {"s": sub_id}).scalar()


def _aforo(db, clase_id):
    return db.execute(text("SELECT asistentes_confirmados FROM clases WHERE id = :c"),
                      {"c": clase_id}).scalar()


def _reservas_en(db, clase_id, alumno_id):
    return db.execute(text(
        "SELECT COUNT(*) FROM reservas WHERE clase_id = :c AND alumno_id = :a"),
        {"c": clase_id, "a": alumno_id}).scalar()


# ═══════════════════════════════════════════════════════════════════
# a) viva a las 07:00 + otra clase (otra disciplina) el mismo día 07:00 -> 400
# ═══════════════════════════════════════════════════════════════════
def test_a_mismo_dia_y_hora_bloquea_la_segunda_clase_sin_tocar_credito_ni_cupo(
        cliente, db, escenario):
    alumno_id = escenario["alumno_id"]
    clase_a = escenario["clases"]["a_07_dia"]
    clase_b = escenario["clases"]["b_07_otra_disciplina"]

    primera = _reservar(cliente, _headers(alumno_id, "alumno"), alumno_id, clase_a)
    assert primera.status_code == 201, primera.text

    creditos_antes = _creditos(db, escenario["sub_id"])
    aforo_antes = _aforo(db, clase_b)

    r = _reservar(cliente, _headers(alumno_id, "alumno"), alumno_id, clase_b)

    assert r.status_code == 400, r.text
    assert r.json().get("detail") == DETAIL_BLOQUEO
    assert _creditos(db, escenario["sub_id"]) == creditos_antes, (
        "el 400 descontó un crédito")
    assert _aforo(db, clase_b) == aforo_antes, (
        "el 400 incrementó asistentes_confirmados de la segunda clase")
    assert _reservas_en(db, clase_b, alumno_id) == 0, (
        "el 400 dejó una reserva creada en la segunda clase")


# ═══════════════════════════════════════════════════════════════════
# b) la reserva de las 07:00 está CANCELADA -> otra clase a las 07:00 -> 201
# ═══════════════════════════════════════════════════════════════════
def test_b_reserva_cancelada_no_bloquea_otra_clase_a_la_misma_hora(cliente, db, escenario):
    alumno_id = escenario["alumno_id"]
    clase_a = escenario["clases"]["a_07_dia"]
    clase_b = escenario["clases"]["b_07_otra_disciplina"]

    primera = _reservar(cliente, _headers(alumno_id, "alumno"), alumno_id, clase_a)
    assert primera.status_code == 201, primera.text
    db.execute(text("UPDATE reservas SET estado = :e WHERE id = :r"),
               {"e": ESTADO_CANCELADO, "r": primera.json()["id"]})
    db.commit()

    r = _reservar(cliente, _headers(alumno_id, "alumno"), alumno_id, clase_b)

    assert r.status_code == 201, r.text
    assert r.json()["clase_id"] == clase_b


# ═══════════════════════════════════════════════════════════════════
# c) viva a las 07:00 -> otra clase a las 08:00 del mismo día -> 201
# ═══════════════════════════════════════════════════════════════════
def test_c_misma_fecha_distinta_hora_no_bloquea(cliente, db, escenario):
    alumno_id = escenario["alumno_id"]
    clase_a = escenario["clases"]["a_07_dia"]
    clase_c = escenario["clases"]["c_08_dia"]

    primera = _reservar(cliente, _headers(alumno_id, "alumno"), alumno_id, clase_a)
    assert primera.status_code == 201, primera.text

    r = _reservar(cliente, _headers(alumno_id, "alumno"), alumno_id, clase_c)

    assert r.status_code == 201, r.text
    assert r.json()["clase_id"] == clase_c


# ═══════════════════════════════════════════════════════════════════
# d) viva a las 07:00 -> otra clase a las 07:00 de OTRO día -> 201
# ═══════════════════════════════════════════════════════════════════
def test_d_misma_hora_otro_dia_no_bloquea(cliente, db, escenario):
    alumno_id = escenario["alumno_id"]
    clase_a = escenario["clases"]["a_07_dia"]
    clase_d = escenario["clases"]["d_07_otro_dia"]

    primera = _reservar(cliente, _headers(alumno_id, "alumno"), alumno_id, clase_a)
    assert primera.status_code == 201, primera.text

    r = _reservar(cliente, _headers(alumno_id, "alumno"), alumno_id, clase_d)

    assert r.status_code == 201, r.text
    assert r.json()["clase_id"] == clase_d


# ═══════════════════════════════════════════════════════════════════
# e) STAFF reserva para ese mismo alumno a la misma hora -> 201 (exento)
# ═══════════════════════════════════════════════════════════════════
def test_e_staff_reserva_para_el_alumno_a_la_misma_hora_queda_exento(
        cliente, db, escenario):
    alumno_id = escenario["alumno_id"]
    clase_a = escenario["clases"]["a_07_dia"]
    clase_b = escenario["clases"]["b_07_otra_disciplina"]

    primera = _reservar(cliente, _headers(alumno_id, "alumno"), alumno_id, clase_a)
    assert primera.status_code == 201, primera.text

    r = _reservar(cliente, _headers(escenario["staff_id"], "administrador"),
                  alumno_id, clase_b)

    assert r.status_code == 201, r.text
    assert r.json()["clase_id"] == clase_b
    assert r.json()["alumno_id"] == alumno_id


# ═══════════════════════════════════════════════════════════════════
# f) la clase de la primera reserva fue cancelada por el box -> 201
# ═══════════════════════════════════════════════════════════════════
def test_f_primera_clase_cancelada_por_el_box_no_bloquea(cliente, db, escenario):
    alumno_id = escenario["alumno_id"]
    clase_a = escenario["clases"]["a_07_dia"]
    clase_b = escenario["clases"]["b_07_otra_disciplina"]

    primera = _reservar(cliente, _headers(alumno_id, "alumno"), alumno_id, clase_a)
    assert primera.status_code == 201, primera.text
    db.execute(text("UPDATE clases SET cancelada = true WHERE id = :c"), {"c": clase_a})
    db.commit()

    r = _reservar(cliente, _headers(alumno_id, "alumno"), alumno_id, clase_b)

    assert r.status_code == 201, r.text
    assert r.json()["clase_id"] == clase_b
