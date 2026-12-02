"""Alta de COACH desde el panel: contraseña PROVISIONAL generada + correo.

Contexto: `crear_usuario` ya forzaba `cambiar_password_al_login=True` para
CUALQUIER rol, pero la contraseña la escribía el admin en el modal y viajaba en
el payload. Ahora el admin NO escribe contraseña: el backend genera una
provisional aleatoria (`generar_password_provisional`, `secrets`, mínimo 10),
guarda SÓLO su hash y se la manda al coach por correo
(`enviar_email_credenciales_coach`), que además dice que la cuenta es de COACH y
lista las disciplinas asignadas.

Lo que fija este archivo (por HTTP, TestClient de la app real, BD TEST):
  1. Al crear un coach SIN `password` en el payload se INTENTA el envío con sus
     datos reales (id/nombre/correo/tenant) y la contraseña GENERADA.
  2. `password` del payload se IGNORA para coaches (aunque venga).
  3. Si el envío LANZA una excepción, el alta NO falla: responde 201 y el
     usuario queda creado en la BD (mismo patrón best-effort que el alumno).
  4. El coach nace con `cambiar_password_al_login=True` (entra una vez con la
     provisoria y el sistema le exige cambiarla).
  5. El hash guardado corresponde a la contraseña enviada (en claro no queda).

Correr (aislado, contra TEST):
    cd backend && py -3.12 -m pytest tests/test_usuarios_alta_coach_email.py -q --noconftest
"""
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.config import settings                   # noqa: E402
from app.core.security import create_access_token     # noqa: E402
from app.api.v1.usuarios import verify_password        # noqa: E402
# El alta de coach ahora EXIGE un RUT chileno válido (misma regla que el alta de
# alumno): el fixture genera uno real en vez del sintético anterior.
from app.utils.rut import validar_rut                  # noqa: E402

API = "/api/v1/usuarios/"
# Contraseña que el payload NO debe usar: se manda a propósito para probar que el
# backend la ignora para coaches.
CLAVE_DEL_PAYLOAD = "Provisoria123"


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
def box(db):
    """Box temporal: tenant + admin activo (el alta exige rol administrador)."""
    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}{uuid.uuid4().hex[:4]}"
    alta = datetime.now(timezone.utc)
    try:
        tenant = db.execute(text("""
            INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
            VALUES (:n, :s, :pub, true, :alta) RETURNING id"""),
            {"n": f"Box Alta Coach TEST {sufijo}", "s": f"box-alta-coach-{sufijo}",
             "pub": str(uuid.uuid4()), "alta": alta}).scalar()
        admin = db.execute(text("""
            INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                                  activo, estado, created_at)
            VALUES (:t, :r, 'Admin Alta Coach TEST', :c, 'x', 'administrador',
                    true, 'activo', :alta) RETURNING id"""),
            {"t": tenant, "r": f"66{sufijo[-6:]}-6",
             "c": f"alta.coach.admin.{sufijo}@test.local", "alta": alta}).scalar()
        db.commit()
    except Exception:
        db.rollback()
        raise

    token = "Bearer " + create_access_token({
        "usuario_id": admin, "tenant_id": tenant, "rol": "administrador",
        "correo": "alta.coach@test.local"})
    datos = {"db": db, "tenant_id": tenant, "admin_id": admin,
             "admin": {"Authorization": token}}
    try:
        yield datos
    finally:
        db.rollback()
        for tabla in ("auditoria", "usuarios"):
            try:
                with db.begin_nested():
                    db.execute(text(f"DELETE FROM {tabla} WHERE tenant_id = :t"),
                               {"t": tenant})
            except Exception:
                print(f"\n[WARN] no se pudo limpiar {tabla} del box {tenant}")
        try:
            with db.begin_nested():
                db.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": tenant})
        except Exception:
            print(f"\n[WARN] no se pudo borrar el box {tenant}")
        db.commit()


def _rut_unico() -> str:
    """RUT único con dígito verificador válido (el alta de coach lo exige)."""
    cuerpo = f"8{uuid.uuid4().int % 10**7:07d}"
    for dv in "0123456789K":
        if validar_rut(f"{cuerpo}-{dv}"):
            return f"{cuerpo}-{dv}"
    raise AssertionError("no se pudo generar un RUT válido para el test")


def _datos_coach(box, **extra):
    """Payload único (RUT/correo) para no chocar con altas anteriores.

    SIN `password`: el alta de coach ya no la pide (la genera el backend).
    """
    sufijo = uuid.uuid4().hex[:10]
    nombre = f"Coach Alta TEST {sufijo}"
    correo = f"coach.{sufijo}@example.com"
    payload = {
        "tenant_id": box["tenant_id"],
        "rut": _rut_unico(),
        "nombre": nombre,
        "correo": correo,
        "rol": "coach",
    }
    payload.update(extra)
    return payload, nombre, correo


def _en_bd(db, usuario_id):
    """Fila COMMITEADA del usuario (rollback para no leer caché de la sesión)."""
    db.rollback()
    fila = db.execute(text("""
        SELECT nombre, rol::text AS rol, estado, activo, cambiar_password_al_login,
               password_hash
        FROM usuarios WHERE id = :i
    """), {"i": usuario_id}).first()
    return dict(fila._mapping) if fila else None


def _titulo(nombre):
    """La regla de la CAPA DE SALIDA (Title Case). El nombre se guarda tal como se
    escribió; la API (y el correo de credenciales) lo muestran capitalizado."""
    return " ".join((nombre or "").strip().split()).title()


# ── 1. El alta del coach envía una contraseña GENERADA (el payload no la trae) ─
def test_el_alta_de_coach_envia_una_password_generada(cliente, box,
                                                      monkeypatch):
    llamadas = []

    def _fake(**kwargs):
        llamadas.append(kwargs)
        return True

    monkeypatch.setattr(
        "app.services.email_service.enviar_email_credenciales_coach", _fake)

    payload, nombre, correo = _datos_coach(box)
    assert "password" not in payload, "el alta de coach no pide contraseña"
    r = cliente.post(API, headers=box["admin"], json=payload)

    assert r.status_code == 201, r.text
    creado = r.json()

    assert len(llamadas) == 1, "el coach tiene que recibir sus credenciales"
    envio = llamadas[0]
    assert envio["correo"] == correo
    assert envio["nombre"] == _titulo(nombre)
    assert creado["nombre"] == _titulo(nombre), \
        "la API MUESTRA el nombre en Title Case"
    assert envio["tenant_id"] == box["tenant_id"]
    assert envio["coach_id"] == creado["id"]
    # Sin `disciplina_ids` en el payload no hay nada asignado: el correo lo dice.
    assert envio["disciplinas"] == []

    # Contraseña PROVISIONAL: aleatoria, ≥10 y con letras y números.
    password = envio["password"]
    assert isinstance(password, str) and len(password) >= 10, password
    assert any(c.isalpha() for c in password) and any(c.isdigit() for c in password), \
        password

    fila = _en_bd(box["db"], creado["id"])
    assert fila["nombre"] == nombre, \
        "la base guarda el nombre TAL COMO lo escribió el admin (sin normalizar)"
    assert fila["rol"] == "coach"
    assert fila["estado"] == "activo"
    assert fila["cambiar_password_al_login"] is True, (
        "el primer login del coach tiene que exigir cambio de contraseña")
    assert password not in (fila["password_hash"] or ""), \
        "la contraseña en claro NO puede quedar en la base"
    assert verify_password(password, fila["password_hash"]), \
        "el hash guardado tiene que corresponder a la enviada"


# ── 2. La contraseña del payload se IGNORA para coaches ─────────────────────
def test_la_password_del_payload_se_ignora_para_coach(cliente, box, monkeypatch):
    enviados = []

    monkeypatch.setattr(
        "app.services.email_service.enviar_email_credenciales_coach",
        lambda **kwargs: enviados.append(kwargs) or True)

    payload, _nombre, _correo = _datos_coach(box, password=CLAVE_DEL_PAYLOAD)
    r = cliente.post(API, headers=box["admin"], json=payload)

    assert r.status_code == 201, r.text
    creado = r.json()
    password = enviados[0]["password"]

    assert password != CLAVE_DEL_PAYLOAD, \
        "la contraseña del payload no puede usarse: la genera el backend"
    fila = _en_bd(box["db"], creado["id"])
    assert verify_password(password, fila["password_hash"])
    assert not verify_password(CLAVE_DEL_PAYLOAD, fila["password_hash"])


# ── 3. Si el correo falla, el coach se crea IGUAL (best-effort) ─────────────
def test_si_el_correo_falla_el_coach_se_crea_igual(cliente, box, monkeypatch):
    def _explota(**kwargs):
        raise RuntimeError("SMTP caído a propósito")

    monkeypatch.setattr(
        "app.services.email_service.enviar_email_credenciales_coach", _explota)

    payload, _nombre, correo = _datos_coach(box)
    r = cliente.post(API, headers=box["admin"], json=payload)

    # El envío NO puede tumbar el alta: mismo 201 que sin fallo de correo.
    assert r.status_code == 201, r.text
    creado = r.json()
    assert creado["correo"] == correo
    assert creado["rol"] == "coach"

    fila = _en_bd(box["db"], creado["id"])
    assert fila is not None, "el coach quedó creado aunque el correo falló"
    assert fila["rol"] == "coach"
    assert fila["estado"] == "activo"
    assert fila["cambiar_password_al_login"] is True


# ── 3. El control de identidad es el RUT (UNIQUE por tenant) ─────────────────
def test_un_alta_con_rut_repetido_se_rechaza(cliente, box, monkeypatch):
    """No se puede crear un segundo usuario con el MISMO RUT en el mismo box.

    Es el control que ya existe (`uq_rut_por_tenant` + validación del alta). La
    regla del "tercer ingreso con el mismo nombre" NO se implementa: el nombre no
    identifica a nadie, el RUT sí. Si el RUT es de un coach ACTIVO el alta
    responde 409 (una cuenta dada de baja, en cambio, se REACTIVA).
    """
    monkeypatch.setattr(
        "app.services.email_service.enviar_email_credenciales_coach",
        lambda **kwargs: True)

    payload, _nombre, _correo = _datos_coach(box)
    primero = cliente.post(API, headers=box["admin"], json=payload)
    assert primero.status_code == 201, primero.text

    repetido = dict(payload)
    repetido["correo"] = f"coach.repetido.{uuid.uuid4().hex[:10]}@example.com"
    segundo = cliente.post(API, headers=box["admin"], json=repetido)

    assert segundo.status_code == 409, segundo.text
    detalle = segundo.json().get("detail", "")
    assert "coach activo" in detalle, detalle
    assert "RUT" in detalle, detalle
    print(f"\n[OK] RUT repetido (coach activo) rechazado: {detalle}")
