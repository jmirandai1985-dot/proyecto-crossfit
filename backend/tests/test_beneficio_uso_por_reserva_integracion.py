"""F2: el regalo de CLASES GRATIS se marca USADO en la primera reserva con su suscripción.

Qué fija este archivo
---------------------
El regalo de clases materializa el acceso en una suscripción (`beneficios.suscripcion_id`): el pase
que abre el regalo o el plan vigente del alumno al que se le SUMAN las clases. Los créditos son
FUNGIBLES —no se sabe cuál es del regalo—, así que la conversión que mide la F4 se cuenta UNA sola
vez: la primera reserva que gasta un crédito de ESA suscripción pasa el beneficio a `usado`.

  (a) dar un regalo de clases gratis y reservar => `usado` con `usado_en`; `GET /beneficios` lo mide
      (`estado: usado`, `dias_hasta_uso`);
  (b) una segunda reserva con la misma suscripción NO reescribe `usado_en` (ni crea otro `usado`);
  (c) después del uso el admin NO puede anularlo (409, `anular()` exige `ofrecido`) y los créditos
      del alumno no cambian;
  (d) un alumno sin regalo reserva normal y ningún beneficio se crea ni cambia;
  (e) un regalo de `descuento` no cambia por reservar (se usa al comprar el plan, no al reservar);
  (f) si el marcado falla (excepción), la reserva YA creada responde 201 igual (best-effort):
      la reserva es lo importante.

Reglas de test del proyecto: se escribe y se RESTAURA en la rama TEST (nunca PROD), no se manda
correo real (`EMAIL_MODO=noop`) y todo sale del escenario (no depende de datos del seed, salvo el
horario/disciplina que la clase necesita).

Correr (Jebbus, en PowerShell, contra TEST):
    pytest tests/test_beneficio_uso_por_reserva_integracion.py -q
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

from app.core.config import settings                                    # noqa: E402
from app.core.security import create_access_token                       # noqa: E402
from app.services import beneficios_service as svc                      # noqa: E402
from app.utils.santiago import SANTIAGO, hoy_santiago                   # noqa: E402

TENANT_ID = 1
CLASES_REGALADAS = 3
BASE_RESERVAS = "/api/v1/reservas"
BASE_BENEFICIOS = "/api/v1/beneficios"


@pytest.fixture(scope="module")
def db():
    """Sesión contra la MISMA rama TEST que ve la API (falla cerrado)."""
    from app.core.config import is_test_db_url
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad "
                    "(define ENVIRONMENT=test / revisa .env.test)")
    sesion = SessionLocal()
    yield sesion
    sesion.close()


@pytest.fixture(scope="module")
def cliente():
    """TestClient del app real (sin levantar servidor y sin correr el lifespan)."""
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


@pytest.fixture(scope="module")
def admin_headers(db):
    """Token REAL del admin de TEST (el mismo camino que el navegador)."""
    fila = db.execute(text(
        "SELECT id FROM usuarios WHERE tenant_id = :t AND rol = 'administrador' "
        "AND estado = 'activo' ORDER BY id LIMIT 1"), {"t": TENANT_ID}).first()
    if fila is None:
        pytest.skip("TEST no tiene un administrador activo")
    return {"Authorization": "Bearer " + create_access_token({
        "usuario_id": int(fila[0]), "tenant_id": TENANT_ID, "rol": "administrador",
        "correo": "admin.uso.beneficio@test.local"})}


def _crear_suscripcion(db, alumno_id, plan_id, creditos):
    """Una membresía vigente (vence en 30 días, último día completo de Chile)."""
    return db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado, creditos_totales,
                                   creditos_disponibles, fecha_inicio, fecha_expiracion)
        VALUES (:t, :u, :p, CAST(:e AS estado_suscripcion), :c, :c, :i, :f)
        RETURNING id"""),
        {"t": TENANT_ID, "u": alumno_id, "p": plan_id, "e": "activo", "c": creditos,
         "i": datetime.now(SANTIAGO),
         "f": datetime.combine(hoy_santiago() + timedelta(days=30), time(23, 59, 59),
                               tzinfo=SANTIAGO)}).scalar()


@pytest.fixture
def escenario(db):
    """Tres alumnos NUEVOS con plan comercial vigente, sus suscripciones y clases propias.

    - `regalo`: recibe los regalos de clases gratis (las clases se SUMAN a su plan).
    - `sin_regalo`: reserva sin ningún regalo.
    - `descuento`: recibe un regalo de descuento.

    Las clases son futuras y del escenario (no se toca el seed): el aforo se crea y se borra acá.
    """
    sufijo = uuid.uuid4().hex[:12]
    hoy = hoy_santiago()
    ids = {"alumnos": {}, "plan_id": None, "subs": {}, "clases": []}
    try:
        for clave, nombre in (("regalo", "Alumno Uso Beneficio TEST"),
                              ("sin_regalo", "Alumno Sin Regalo TEST"),
                              ("descuento", "Alumno Descuento TEST")):
            ids["alumnos"][clave] = db.execute(text("""
                INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol, activo,
                                      estado, created_at)
                VALUES (:t, :r, :nom, :c, 'x', 'alumno', true, 'activo', :alta)
                RETURNING id"""),
                {"t": TENANT_ID, "r": f"96{sufijo[:8]}-{len(ids['alumnos'])}",
                 "nom": nombre, "c": f"uso.beneficio.{clave}.{sufijo}@test.local",
                 "alta": datetime.now(SANTIAGO)}).scalar()

        ids["plan_id"] = db.execute(text("""
            INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                                duracion_dias, activo, es_comercial)
            VALUES (:t, :n, 10, false, 40000, 30, true, true) RETURNING id"""),
            {"t": TENANT_ID, "n": f"Plan mensual uso beneficio TEST {sufijo}"}).scalar()

        for clave, alumno_id in ids["alumnos"].items():
            ids["subs"][clave] = _crear_suscripcion(db, alumno_id, ids["plan_id"], creditos=5)

        horario_id = db.execute(text("SELECT id FROM horarios ORDER BY id LIMIT 1")).scalar()
        disciplina_id = db.execute(
            text("SELECT id FROM disciplinas ORDER BY id LIMIT 1")).scalar()
        if not horario_id or not disciplina_id:
            pytest.skip("TEST no tiene horarios/disciplinas para crear la clase")
        for n in range(6):
            ids["clases"].append(db.execute(text("""
                INSERT INTO clases (tenant_id, horario_base_id, disciplina_id, fecha, hora_inicio,
                                    hora_fin, cupo_maximo, cupo_original, asistentes_confirmados,
                                    cancelada)
                VALUES (:t, :h, :d, :f, '19:00', '20:00', 20, 20, 0, false)
                RETURNING id"""),
                {"t": TENANT_ID, "h": horario_id, "d": disciplina_id,
                 "f": hoy + timedelta(days=3 + n)}).scalar())
        db.commit()
        yield ids
    finally:
        db.rollback()
        try:
            for clase_id in ids["clases"]:
                db.execute(text("DELETE FROM reservas WHERE clase_id = :c"), {"c": clase_id})
            for alumno_id in ids["alumnos"].values():
                db.execute(text("DELETE FROM reservas WHERE alumno_id = :a"), {"a": alumno_id})
                db.execute(text("DELETE FROM beneficios WHERE alumno_id = :a"), {"a": alumno_id})
                db.execute(text("DELETE FROM notificaciones_enviadas WHERE alumno_id = :a"),
                           {"a": alumno_id})
                db.execute(text("DELETE FROM suscripciones WHERE usuario_id = :a"),
                           {"a": alumno_id})
            for clase_id in ids["clases"]:
                db.execute(text("DELETE FROM clases WHERE id = :c"), {"c": clase_id})
            for alumno_id in ids["alumnos"].values():
                db.execute(text("DELETE FROM usuarios WHERE id = :a"), {"a": alumno_id})
            if ids["plan_id"] is not None:
                db.execute(text("DELETE FROM planes WHERE id = :p"), {"p": ids["plan_id"]})
            db.commit()
        except Exception as e:      # el borrado no debe tapar el fallo real del test
            db.rollback()
            print(f"\n[WARN] no se pudo limpiar el escenario de uso por reserva: {e}")


def _headers(alumno_id):
    """Token REAL del alumno del escenario (mismo camino que el navegador)."""
    return {"Authorization": "Bearer " + create_access_token({
        "usuario_id": alumno_id, "tenant_id": TENANT_ID, "rol": "alumno",
        "correo": f"uso.beneficio.{alumno_id}@test.local"})}


def _reservar(cliente, clase_id, alumno_id):
    """El POST REAL de la reserva, como lo manda el alumno para sí mismo."""
    return cliente.post(BASE_RESERVAS, headers=_headers(alumno_id), json={
        "clase_id": clase_id, "alumno_id": alumno_id, "tenant_id": TENANT_ID})


def _dar(cliente, admin_headers, alumno_id, tipo, valor):
    """El POST REAL del regalo (el mismo que usa el panel): materializa el acceso."""
    return cliente.post(BASE_BENEFICIOS, headers=admin_headers, json={
        "alumno_id": alumno_id, "tipo": tipo, "valor": valor})


def _estado(db, beneficio_id):
    """`(estado, usado_en, suscripcion_id, descuento_clp)` de la fila, leído de la BD."""
    return db.execute(text(
        "SELECT estado::text, usado_en, suscripcion_id, descuento_clp "
        "FROM beneficios WHERE id = :b"), {"b": beneficio_id}).first()


def _creditos(db, suscripcion_id):
    return db.execute(text("SELECT creditos_disponibles FROM suscripciones WHERE id = :s"),
                      {"s": suscripcion_id}).scalar()


def _item_de(cliente, admin_headers, alumno_id, beneficio_id):
    """El beneficio como lo devuelve `GET /beneficios` (estado real + `dias_hasta_uso`)."""
    r = cliente.get(BASE_BENEFICIOS, headers=admin_headers,
                    params={"alumno_id": alumno_id, "estado": "todos"})
    assert r.status_code == 200, r.text
    return next(i for i in r.json()["items"] if i["id"] == beneficio_id)


def test_a_la_primera_reserva_marca_el_regalo_como_usado(cliente, admin_headers, db, escenario):
    """(a) Regalo de clases gratis + primera reserva con su suscripción => `usado` con `usado_en`."""
    alumno_id = escenario["alumnos"]["regalo"]
    sub_id = escenario["subs"]["regalo"]
    regalo = _dar(cliente, admin_headers, alumno_id, svc.TIPO_CLASES_GRATIS, CLASES_REGALADAS)
    assert regalo.status_code == 201, regalo.text
    beneficio_id = regalo.json()["beneficio"]["id"]

    estado, usado_en, fila_sub, _ = _estado(db, beneficio_id)
    assert estado == "ofrecido" and usado_en is None
    assert fila_sub == sub_id, "las clases se sumaron al plan vigente del alumno"
    assert _creditos(db, sub_id) == 5 + CLASES_REGALADAS

    reserva = _reservar(cliente, escenario["clases"][0], alumno_id)

    assert reserva.status_code == 201, reserva.text
    estado, usado_en, _, _ = _estado(db, beneficio_id)
    assert estado == "usado"
    assert usado_en is not None
    assert _creditos(db, sub_id) == 5 + CLASES_REGALADAS - 1

    # El panel lo mide: `GET /beneficios` muestra estado usado y los días hasta el uso (0: hoy).
    item = _item_de(cliente, admin_headers, alumno_id, beneficio_id)
    assert item["estado"] == "usado"
    assert item["estado_bd"] == "usado"
    assert item["usado_en"] is not None
    assert item["dias_hasta_uso"] == 0
    assert item["puede_anular"] is False


def test_b_una_segunda_reserva_no_reescribe_usado_en(cliente, admin_headers, db, escenario):
    """(b) La conversión ocurre UNA vez: la segunda reserva no cambia `usado_en` ni el estado."""
    alumno_id = escenario["alumnos"]["regalo"]
    sub_id = escenario["subs"]["regalo"]
    regalo = _dar(cliente, admin_headers, alumno_id, svc.TIPO_CLASES_GRATIS, CLASES_REGALADAS)
    assert regalo.status_code == 201, regalo.text
    beneficio_id = regalo.json()["beneficio"]["id"]

    assert _reservar(cliente, escenario["clases"][0], alumno_id).status_code == 201
    estado, usado_primero, _, _ = _estado(db, beneficio_id)
    assert estado == "usado"
    assert usado_primero is not None

    segunda = _reservar(cliente, escenario["clases"][1], alumno_id)

    assert segunda.status_code == 201, segunda.text
    estado, usado_segundo, _, _ = _estado(db, beneficio_id)
    assert estado == "usado"
    assert usado_segundo == usado_primero, "la segunda reserva no puede reescribir usado_en"
    assert _creditos(db, sub_id) == 5 + CLASES_REGALADAS - 2
    # Sigue habiendo UNA sola fila del regalo (no se duplicó ni se creó otro).
    assert db.execute(text("SELECT count(*) FROM beneficios WHERE alumno_id = :a"),
                      {"a": alumno_id}).scalar() == 1


def test_c_un_regalo_ya_usado_no_se_anula_ni_toca_las_clases(cliente, admin_headers, db,
                                                             escenario):
    """(c) `anular()` exige `ofrecido`: tras el uso responde 409 y no revoca nada.

    No se cambió `anular()`/`_revocar()`: con el uso marcado, un regalo usado ya no es anulable y
    los créditos del alumno quedan como están (la clase ya se tomó).
    """
    alumno_id = escenario["alumnos"]["regalo"]
    sub_id = escenario["subs"]["regalo"]
    regalo = _dar(cliente, admin_headers, alumno_id, svc.TIPO_CLASES_GRATIS, CLASES_REGALADAS)
    assert regalo.status_code == 201, regalo.text
    beneficio_id = regalo.json()["beneficio"]["id"]
    assert _reservar(cliente, escenario["clases"][0], alumno_id).status_code == 201

    creditos_antes = _creditos(db, sub_id)
    assert creditos_antes == 5 + CLASES_REGALADAS - 1

    r = cliente.post(f"{BASE_BENEFICIOS}/{beneficio_id}/anular", headers=admin_headers,
                     json={"motivo": "prueba: ya se uso"})

    assert r.status_code == 409, r.text
    assert "usado" in r.json()["detail"]
    estado, usado_en, _, _ = _estado(db, beneficio_id)
    assert estado == "usado"
    assert usado_en is not None
    assert db.execute(text("SELECT anulado_at FROM beneficios WHERE id = :b"),
                      {"b": beneficio_id}).scalar() is None
    assert _creditos(db, sub_id) == creditos_antes, "una anulación rechazada no revoca créditos"
    # La suscripción sigue dando acceso (la membresía del alumno no se tocó).
    assert db.execute(text("SELECT estado::text FROM suscripciones WHERE id = :s"),
                      {"s": sub_id}).scalar() == "activo"


def test_d_un_alumno_sin_regalo_reserva_y_ningun_beneficio_cambia(cliente, admin_headers, db,
                                                                  escenario):
    """(d) Sin regalo vivo en esa suscripción no hay nada que marcar."""
    alumno_id = escenario["alumnos"]["sin_regalo"]
    conteo_antes = db.execute(text(
        "SELECT count(*), coalesce(max(id), 0) FROM beneficios WHERE tenant_id = :t"),
        {"t": TENANT_ID}).first()

    reserva = _reservar(cliente, escenario["clases"][2], alumno_id)

    assert reserva.status_code == 201, reserva.text
    assert _creditos(db, escenario["subs"]["sin_regalo"]) == 5 - 1
    assert db.execute(text("SELECT count(*) FROM beneficios WHERE alumno_id = :a"),
                      {"a": alumno_id}).scalar() == 0
    conteo_despues = db.execute(text(
        "SELECT count(*), coalesce(max(id), 0) FROM beneficios WHERE tenant_id = :t"),
        {"t": TENANT_ID}).first()
    assert tuple(conteo_despues) == tuple(conteo_antes), \
        "una reserva sin regalo no crea ni modifica beneficios del box"


def test_e_un_regalo_de_descuento_no_cambia_por_reservar(cliente, admin_headers, db, escenario):
    """(e) El `descuento` se usa al COMPRAR el plan, no al reservar: reservar no lo toca."""
    valor = min(10, svc.tope_descuento(db, TENANT_ID))
    if valor <= 0:
        pytest.skip("el box de TEST no autoriza descuentos (beneficio_descuento_max_pct = 0)")
    alumno_id = escenario["alumnos"]["descuento"]
    regalo = _dar(cliente, admin_headers, alumno_id, svc.TIPO_DESCUENTO, valor)
    assert regalo.status_code == 201, regalo.text
    beneficio_id = regalo.json()["beneficio"]["id"]
    estado, usado_en, fila_sub, _ = _estado(db, beneficio_id)
    assert estado == "ofrecido" and usado_en is None
    assert fila_sub is None, "un descuento no materializa acceso en una suscripción"

    reserva = _reservar(cliente, escenario["clases"][3], alumno_id)

    assert reserva.status_code == 201, reserva.text
    estado, usado_en, _, descuento_clp = _estado(db, beneficio_id)
    assert estado == "ofrecido"
    assert usado_en is None
    assert descuento_clp is None, "el descuento se calcula al comprar el plan, no al reservar"
    assert _creditos(db, escenario["subs"]["descuento"]) == 5 - 1


def test_f_si_el_marcado_falla_la_reserva_se_crea_igual(cliente, admin_headers, db, escenario,
                                                        monkeypatch):
    """(f) Best-effort: si marcar el uso explota, la reserva YA creada responde 201.

    La reserva y el descuento del crédito quedaron commiteados ANTES del marcado; el endpoint
    revierte sólo lo pendiente del marcado y sigue. El regalo queda `ofrecido` (no se marcó), pero
    la reserva existe y el crédito se gastó.
    """
    alumno_id = escenario["alumnos"]["regalo"]
    sub_id = escenario["subs"]["regalo"]
    regalo = _dar(cliente, admin_headers, alumno_id, svc.TIPO_CLASES_GRATIS, CLASES_REGALADAS)
    assert regalo.status_code == 201, regalo.text
    beneficio_id = regalo.json()["beneficio"]["id"]

    def _explota(*args, **kwargs):
        raise RuntimeError("falla simulada del marcado de uso")

    # `reservas.py` llama `beneficios_service.marcar_uso_por_reserva`: el módulo es el MISMO.
    monkeypatch.setattr(svc, "marcar_uso_por_reserva", _explota)

    reserva = _reservar(cliente, escenario["clases"][4], alumno_id)

    assert reserva.status_code == 201, reserva.text
    reserva_id = reserva.json()["id"]
    assert db.execute(text("SELECT count(*) FROM reservas WHERE id = :r"),
                      {"r": reserva_id}).scalar() == 1, "la reserva no se deshizo"
    assert _creditos(db, sub_id) == 5 + CLASES_REGALADAS - 1, "el crédito se descontó igual"
    estado, usado_en, _, _ = _estado(db, beneficio_id)
    assert (estado, usado_en) == ("ofrecido", None), "el marcado falló: el regalo no se tocó"



