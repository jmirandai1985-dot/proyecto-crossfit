"""GET /alumnos/me/acceso — el criterio de acceso del panel del alumno.

Es el dato con el que el frontend decide el MENÚ y el GUARD de rutas, así que fija:

  1. `vigente`   — hay una suscripción que DA ACCESO hoy (mismo criterio que
                   `da_acceso_hoy`, el de `POST /reservas`);
  2. `vencido`   — tuvo un plan aprobado y hoy no da acceso (fecha pasada o `inactiva`);
  3. `sin_plan`  — nunca tuvo plan aprobado (o sólo `pendiente`/`rechazado`);
  4. `prueba`    — plan "Prueba": `es_prueba=true` y motivo `prueba` (su menú NO cambia);
  5. `tiene_plan_vigente` coincide EXACTAMENTE con `da_acceso_hoy`, incluido el día de
     vencimiento COMPLETO (hora de Chile).

Integración contra la app real y la rama TEST (el fixture `db` falla cerrado). Cada
test crea su propio box/alumnos/planes/suscripciones y los borra al final.

Correr (aislado):
    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_alumnos_me_acceso.py -q
"""
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.estados import da_acceso_hoy                        # noqa: E402
from app.core.security import create_access_token                 # noqa: E402
from app.models.suscripcion import Suscripcion                    # noqa: E402
from app.utils.santiago import fin_del_dia_chile, hoy_santiago    # noqa: E402

RUTA = "/api/v1/alumnos/me/acceso"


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


def _insertar_tenant(db, sufijo):
    return db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :pub, true, now()) RETURNING id"""),
        {"n": f"Box Acceso {sufijo}", "s": f"box-acceso-{sufijo}".lower(),
         "pub": str(uuid.uuid4())}).scalar()


def _insertar_usuario(db, tenant_id, correo):
    return db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, created_at)
        VALUES (:t, :r, :nom, :c, 'x', 'alumno', true, 'activo', now())
        RETURNING id"""),
        {"t": tenant_id, "r": uuid.uuid4().hex[:10],
         "nom": f"Alumno acceso {correo}", "c": correo}).scalar()


def _insertar_plan(db, tenant_id, nombre):
    return db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, 20, false, 40000, 30, true, true) RETURNING id"""),
        {"t": tenant_id, "n": nombre}).scalar()


def _insertar_suscripcion(db, tenant_id, usuario_id, plan_id, *, estado,
                          expiracion):
    return db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion)
        VALUES (:t, :u, :p, :e, 20, 20, now(), :exp)
        RETURNING id"""),
        {"t": tenant_id, "u": usuario_id, "p": plan_id, "e": estado,
         "exp": expiracion}).scalar()


def _headers(usuario_id, tenant_id):
    return {"Authorization": "Bearer " + create_access_token({
        "usuario_id": usuario_id, "tenant_id": tenant_id,
        "rol": "alumno", "correo": "alumno@test.local"})}


@pytest.fixture
def escenario(db):
    """Un box con SIETE alumnos: vigente, vencido, sin plan, prueba, inactiva,
    pendiente y "vence hoy"."""
    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}"
    hoy = hoy_santiago()
    ids = {"tenant": None, "plan": None, "plan_prueba": None}
    alumnos = ("vigente", "vencido", "sin_plan", "prueba", "inactiva",
               "pendiente", "hoy")
    try:
        ids["tenant"] = _insertar_tenant(db, sufijo)
        ids["plan"] = _insertar_plan(db, ids["tenant"], f"Plan Acceso {sufijo}")
        # ⚠️ `es_usuario_prueba` busca el plan por NOMBRE exacto "Prueba": se crea con
        # el sufijo (nombre único en el box) y se renombra a "Prueba" en este box.
        ids["plan_prueba"] = _insertar_plan(
            db, ids["tenant"], f"Prueba {sufijo}")
        db.execute(text("UPDATE planes SET nombre = 'Prueba' WHERE id = :p"),
                   {"p": ids["plan_prueba"]})

        for clave in alumnos:
            ids[clave] = _insertar_usuario(
                db, ids["tenant"], f"acceso.{clave}.{sufijo}@test.local")

        futuro = fin_del_dia_chile(hoy + timedelta(days=10))
        pasado = fin_del_dia_chile(hoy - timedelta(days=5))
        _insertar_suscripcion(db, ids["tenant"], ids["vigente"], ids["plan"],
                              estado="activo", expiracion=futuro)
        _insertar_suscripcion(db, ids["tenant"], ids["vencido"], ids["plan"],
                              estado="vencido", expiracion=pasado)
        _insertar_suscripcion(db, ids["tenant"], ids["prueba"],
                              ids["plan_prueba"], estado="activo",
                              expiracion=futuro)
        # `inactiva` (baja del box) con la fecha todavía en el futuro: NO da acceso.
        _insertar_suscripcion(db, ids["tenant"], ids["inactiva"], ids["plan"],
                              estado="inactiva", expiracion=futuro)
        _insertar_suscripcion(db, ids["tenant"], ids["pendiente"], ids["plan"],
                              estado="pendiente", expiracion=futuro)
        # Vence HOY: el día de vencimiento vale COMPLETO (hora de Chile).
        _insertar_suscripcion(db, ids["tenant"], ids["hoy"], ids["plan"],
                              estado="activo", expiracion=fin_del_dia_chile(hoy))
        # "sin_plan" no tiene NINGUNA suscripción (a propósito).
        db.commit()
    except Exception:
        db.rollback()
        raise

    yield {"db": db, "ids": ids, "sufijo": sufijo}

    # ── limpieza (siempre, aunque el test falle) ──
    db.rollback()
    try:
        for tabla in ("notificaciones", "notificaciones_enviadas"):
            db.execute(text(
                f"DELETE FROM {tabla} WHERE alumno_id IN "
                "(SELECT id FROM usuarios WHERE tenant_id = :t)"),
                {"t": ids["tenant"]})
        for tabla in ("auditoria", "suscripciones", "usuarios", "planes"):
            db.execute(text(f"DELETE FROM {tabla} WHERE tenant_id = :t"),
                       {"t": ids["tenant"]})
        db.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": ids["tenant"]})
        db.commit()
    except Exception as error:  # pragma: no cover - sólo si el test rompió la BD
        db.rollback()
        print(f"\n[WARN] no se pudo limpiar el escenario de acceso: {error}")


def _acceso(cliente, escenario, clave):
    """Llama al endpoint con el token de ESE alumno del escenario."""
    respuesta = cliente.get(RUTA, headers=_headers(
        escenario["ids"][clave], escenario["ids"]["tenant"]))
    assert respuesta.status_code == 200, respuesta.text
    return respuesta.json()



# ── 1. Los cuatro motivos ───────────────────────────────────────────────────
def test_vigente(cliente, escenario):
    assert _acceso(cliente, escenario, "vigente") == {
        "tiene_plan_vigente": True, "es_prueba": False, "motivo": "vigente"}


def test_vencido(cliente, escenario):
    assert _acceso(cliente, escenario, "vencido") == {
        "tiene_plan_vigente": False, "es_prueba": False, "motivo": "vencido"}


def test_sin_plan(cliente, escenario):
    assert _acceso(cliente, escenario, "sin_plan") == {
        "tiene_plan_vigente": False, "es_prueba": False, "motivo": "sin_plan"}


def test_prueba_sigue_siendo_prueba(cliente, escenario):
    """EL ALUMNO DE PRUEBA NO CAMBIA: `es_prueba=true` y motivo `prueba`."""
    datos = _acceso(cliente, escenario, "prueba")
    assert datos["es_prueba"] is True
    assert datos["motivo"] == "prueba"
    # Su plan Prueba está activo: también da acceso (el menú lo decide `es_prueba`).
    assert datos["tiene_plan_vigente"] is True


# ── 2. Bordes del criterio ──────────────────────────────────────────────────
def test_inactiva_no_da_acceso_y_es_vencido(cliente, escenario):
    """Una `inactiva` (baja del box) con la fecha futura NO da acceso."""
    datos = _acceso(cliente, escenario, "inactiva")
    assert datos["tiene_plan_vigente"] is False
    assert datos["motivo"] == "vencido"


def test_solo_pendiente_es_sin_plan(cliente, escenario):
    datos = _acceso(cliente, escenario, "pendiente")
    assert datos["tiene_plan_vigente"] is False
    assert datos["motivo"] == "sin_plan"


def test_el_dia_de_vencimiento_cuenta_completo(cliente, escenario):
    """La fecha de hoy vale COMPLETA (hora de Chile), igual que en `da_acceso_hoy`."""
    datos = _acceso(cliente, escenario, "hoy")
    assert datos["tiene_plan_vigente"] is True
    assert datos["motivo"] == "vigente"


# ── 3. El endpoint NO inventa un criterio: es `da_acceso_hoy` ───────────────
@pytest.mark.parametrize("clave", ["vigente", "vencido", "sin_plan", "prueba",
                                   "inactiva", "pendiente", "hoy"])
def test_coincide_con_da_acceso_hoy(cliente, escenario, clave):
    """Mismo predicado que `POST /reservas`: se compara con la verdad de la BD."""
    db = escenario["db"]
    db.rollback()
    esperado = (db.query(Suscripcion)
                .filter(Suscripcion.tenant_id == escenario["ids"]["tenant"],
                        Suscripcion.usuario_id == escenario["ids"][clave],
                        da_acceso_hoy(Suscripcion.estado,
                                      Suscripcion.fecha_expiracion))
                .first()) is not None
    assert _acceso(cliente, escenario, clave)["tiene_plan_vigente"] is esperado


# ── 4. Contrato y seguridad ────────────────────────────────────────────────
def test_contrato_de_la_respuesta(cliente, escenario):
    datos = _acceso(cliente, escenario, "vigente")
    assert set(datos) == {"tiene_plan_vigente", "es_prueba", "motivo"}
    assert isinstance(datos["tiene_plan_vigente"], bool)
    assert isinstance(datos["es_prueba"], bool)
    assert datos["motivo"] in {"vigente", "vencido", "sin_plan", "prueba"}


def test_requiere_autenticacion(cliente):
    assert cliente.get(RUTA).status_code in (401, 403)


def test_cada_alumno_ve_lo_suyo(cliente, escenario):
    """El usuario sale del TOKEN: dos tokens distintos, dos respuestas distintas."""
    assert _acceso(cliente, escenario, "vigente")["motivo"] == "vigente"
    assert _acceso(cliente, escenario, "vencido")["motivo"] == "vencido"

