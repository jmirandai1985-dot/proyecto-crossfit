"""Alta de COACH: contraseña provisional generada por el backend + primer login.

Flujo que fijan estos tests (el que pidió el box):

    1. El admin llena el modal de Admin > Coaches (nombre, correo, RUT,
       disciplinas, estado) y NO escribe contraseña.
    2. El backend genera una contraseña provisional aleatoria, guarda SÓLO su
       hash, marca `cambiar_password_al_login=True` y manda el correo con el
       correo de acceso + la contraseña + el rol + las disciplinas.
    3. El coach entra al login con su correo y esa contraseña.
    4. El sistema detecta el cambio obligatorio y le pide una contraseña nueva.
    5. Con la contraseña nueva entra y aterriza en `/coach/dashboard`.

Parte A — AISLADA (sin BD, sin red, sin SMTP):
    * `generar_password_provisional`: largo ≥ 10, letras y números, unicidad, y
      que la base guarde el HASH (nunca el texto plano).
    * Alta de coach SIN `password` en el payload: 201 y `password` del payload
      IGNORADA (se usa la generada).
    * Regresión del schema: los roles que NO generan clave provisional (admin)
      siguen exigiendo contraseña.
    * El correo del coach: dice COACH (no alumno), lista las disciplinas (o dice
      explícitamente que no tiene), muestra correo + contraseña y el botón
      "Entrar a mi panel de coach" apunta a `/login`.
    * El rol `coach` resuelve a `/coach/dashboard` en el frontend.

Parte B — INTEGRACIÓN contra la BD TEST (TestClient de la app real):
    * Alta de punta a punta con la contraseña generada (capturada del correo).
    * Login con esa contraseña → `cambiar_password_al_login=True` y SIN cookie de
      sesión (el único camino es el modal de cambio).
    * `POST /auth/cambiar-password-inicial` con el Bearer del login → flag a False.
    * Login con la contraseña nueva → sesión normal, rol `coach`.
    * Las disciplinas del payload quedaron asignadas en `coach_disciplinas`.

Correr (aislado, contra TEST; NUNCA contra la rama de PROD):
    cd backend && py -3.12 -m pytest tests/test_coach_alta_password_provisional.py -q --noconftest
"""
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import usuarios as api_usuarios               # noqa: E402
from app.core.dependencies import get_current_admin, get_db   # noqa: E402
from app.core.rate_limit import limiter                       # noqa: E402
from app.services import email_service                        # noqa: E402
from app.utils.rut import validar_rut                         # noqa: E402

RUTA = "/api/v1/usuarios/"
TENANT = 1
# Contraseña que NUNCA debe usarse: se manda en el payload para comprobar que el
# backend la ignora para coaches.
CLAVE_DEL_PAYLOAD = "Provisoria123"


# ══════════════════════════════════════════════════════════════════════════════
# Helper: app mínima con el router REAL y una sesión falsa (sin BD)
# ══════════════════════════════════════════════════════════════════════════════
def _rut_valido(cuerpo: str) -> str:
    """RUT con el dígito verificador correcto para un cuerpo dado."""
    for dv in "0123456789K":
        if validar_rut(f"{cuerpo}-{dv}"):
            return f"{cuerpo}-{dv}"
    raise AssertionError(f"sin DV válido para el cuerpo {cuerpo}")


class _ConsultaFalsa:
    def __init__(self, sesion):
        self._sesion = sesion

    def filter(self, *criterios):
        return self

    def order_by(self, *criterios):
        return self

    def first(self):
        return self._siguiente()

    def all(self):
        return self._siguiente()

    def _siguiente(self):
        if not self._sesion.resultados:
            raise AssertionError(
                "consulta inesperada: el test no fijó un resultado para ella")
        return self._sesion.resultados.pop(0)


class _SesionFalsa:
    """Sin BD: cada consulta devuelve el siguiente resultado prefijado, en orden.

    Orden de las consultas del alta de coach sin coincidencias:
      (1) coaches con ese RUT/correo -> `.all()` (lista vacía),
      (2) RUT duplicado -> `.first()`,
      (3) correo duplicado -> `.first()`.
    """

    def __init__(self, resultados=None, id_nuevo=901):
        self.resultados = list(resultados or [])
        self.id_nuevo = id_nuevo
        self.added = []
        self.commits = 0

    def query(self, *args, **kwargs):
        return _ConsultaFalsa(self)

    def add(self, obj):
        self.added.append(obj)

    def flush(self):
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                obj.id = self.id_nuevo
            if getattr(obj, "created_at", None) is None:
                obj.created_at = datetime.now(timezone.utc)

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass

    def refresh(self, obj):
        pass

    def close(self):
        pass


def _cliente(sesion):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.state.limiter = limiter
    app.include_router(api_usuarios.router, prefix="/api/v1/usuarios")
    app.dependency_overrides[get_db] = lambda: sesion
    app.dependency_overrides[get_current_admin] = lambda: {
        "usuario_id": 7, "tenant_id": TENANT, "rol": "administrador"}
    return TestClient(app, raise_server_exceptions=False)


def _envios(monkeypatch):
    """Captura los envíos de credenciales del coach sin tocar la red."""
    enviados = []

    def _fake(**kwargs):
        enviados.append(kwargs)
        return True

    monkeypatch.setattr(email_service, "enviar_email_credenciales_coach", _fake)
    return enviados


# ══════════════════════════════════════════════════════════════════════════════
# A.1 La contraseña provisional (pura)
# ══════════════════════════════════════════════════════════════════════════════
def test_a1_la_password_provisional_cumple_largo_y_alfabeto():
    """Mínimo 10 caracteres, con letras Y números (el requisito del flujo)."""
    for _ in range(200):
        clave = api_usuarios.generar_password_provisional()
        assert len(clave) >= 10, clave
        assert len(clave) == api_usuarios.PASSWORD_PROVISIONAL_LARGO, clave
        assert any(c.isalpha() for c in clave), clave
        assert any(c.isdigit() for c in clave), clave
        # Sin caracteres ambiguos: la clave se copia de un correo y se teclea.
        assert not any(c in "O0lI1" for c in clave), clave
    # Nunca por debajo del mínimo pedido, aunque el llamador pida menos.
    assert len(api_usuarios.generar_password_provisional(4)) >= 10


def test_a2_la_password_provisional_es_unica():
    """`secrets` y no `random`: 500 altas no pueden repetir la clave."""
    claves = {api_usuarios.generar_password_provisional() for _ in range(500)}
    assert len(claves) == 500, "la contraseña provisional se está repitiendo"


def test_a3_la_base_guarda_el_hash_nunca_el_texto_plano():
    """`hash_password` es bcrypt: la clave no aparece en el hash y se verifica."""
    clave = api_usuarios.generar_password_provisional()
    hash_guardado = api_usuarios.hash_password(clave)

    assert hash_guardado != clave
    assert clave not in hash_guardado
    assert hash_guardado.startswith("$2")
    assert api_usuarios.verify_password(clave, hash_guardado)
    assert not api_usuarios.verify_password(clave + "x", hash_guardado)
    # Dos altas de la MISMA clave no comparten hash (salt distinto).
    assert api_usuarios.hash_password(clave) != hash_guardado


# ══════════════════════════════════════════════════════════════════════════════
# A.2 El alta: contraseña del payload IGNORADA para coaches
# ══════════════════════════════════════════════════════════════════════════════
def _payload_coach(**extra):
    datos = {
        "tenant_id": TENANT,
        "rut": _rut_valido("77777777"),
        "nombre": "Coach Password Prueba",
        "correo": "coach.password.prueba@example.com",
        "rol": "coach",
    }
    datos.update(extra)
    return datos


def test_a4_el_alta_de_coach_funciona_sin_password_en_el_payload(monkeypatch):
    """El modal no manda `password`: el alta tiene que responder 201 igual."""
    sesion = _SesionFalsa(resultados=[[], None, None])
    monkeypatch.setattr(api_usuarios, "registrar_auditoria", lambda *a, **k: None)
    enviados = _envios(monkeypatch)

    payload = _payload_coach()
    assert "password" not in payload
    r = _cliente(sesion).post(RUTA, json=payload)

    assert r.status_code == 201, r.text
    nuevo = sesion.added[0]
    assert nuevo.cambiar_password_al_login is True
    assert len(enviados) == 1
    password = enviados[0]["password"]
    assert len(password) >= 10
    assert api_usuarios.verify_password(password, nuevo.password_hash)


def test_a5_el_alta_de_coach_ignora_la_password_del_payload(monkeypatch):
    """Si un cliente viejo manda `password`, se usa la GENERADA, no la del payload."""
    sesion = _SesionFalsa(resultados=[[], None, None])
    monkeypatch.setattr(api_usuarios, "registrar_auditoria", lambda *a, **k: None)
    enviados = _envios(monkeypatch)

    r = _cliente(sesion).post(RUTA, json=_payload_coach(password=CLAVE_DEL_PAYLOAD))

    assert r.status_code == 201, r.text
    nuevo = sesion.added[0]
    password = enviados[0]["password"]
    assert password != CLAVE_DEL_PAYLOAD
    assert api_usuarios.verify_password(password, nuevo.password_hash)
    assert not api_usuarios.verify_password(CLAVE_DEL_PAYLOAD, nuevo.password_hash)


def test_a6_el_schema_no_relaja_los_roles_con_clave_obligatoria():
    """Regresión: hacer opcional `password` no deja crear un ADMIN sin clave.

    (El alta de ALUMNO tampoco la pide ya —la genera el backend— y eso se cubre
    en `test_alumno_alta_password_provisional.py`; acá se fija que el resto de
    los roles siga exigiendo contraseña.)
    """
    from app.schemas.usuario import UsuarioCreate

    with pytest.raises(Exception) as excinfo:
        UsuarioCreate(
            tenant_id=TENANT, rut=_rut_valido("12345678"),
            nombre="Admin Sin Clave", correo="admin.sin.clave@example.com",
            rol="administrador",
        )
    assert "contraseña" in str(excinfo.value).lower()



# ══════════════════════════════════════════════════════════════════════════════
# A.3 El correo del coach (puro: sin SMTP, sin BD)
# ══════════════════════════════════════════════════════════════════════════════
def _html_correo_coach(disciplinas=None, password="Abc123Xyz987",
                       correo="coach.correo@example.com"):
    asunto, html = email_service.render_email_credenciales_coach(
        "Coach Prueba", correo, password, disciplinas)
    return asunto, html


def test_a7_el_correo_dice_que_la_cuenta_es_de_coach_y_lista_disciplinas():
    asunto, html = _html_correo_coach(disciplinas=["CrossFit", "Halterofilia"])

    assert "coach" in asunto.lower(), asunto
    assert "COACH" in html, "el correo tiene que decir que la cuenta es de COACH"
    assert "no es una cuenta de alumno" in html.lower(), \
        "y tiene que descartar explícitamente la cuenta de alumno"
    assert "Hola Coach" in html, "el saludo usa el nombre del coach"
    assert "<strong>Rol:</strong> Coach" in html, "el rol tiene que estar visible"
    assert "Disciplinas asignadas:</strong> CrossFit, Halterofilia" in html, \
        "el correo tiene que listar las disciplinas asignadas"


def test_a8_sin_disciplinas_el_correo_lo_dice_explicitamente():
    _asunto, html = _html_correo_coach(disciplinas=[])

    assert "Disciplinas asignadas:" in html
    assert "todavía no tienes ninguna" in html, \
        "sin disciplinas el correo no puede quedar en silencio"
    # Basura en la lista (None / cadena vacía) no puede pintar "None".
    _asunto2, html2 = _html_correo_coach(disciplinas=[None, "", "  "])
    assert "None" not in html2
    assert "todavía no tienes ninguna" in html2


def test_a9_el_correo_muestra_correo_y_password_provisional():
    """Los dos datos que el coach necesita copiar del correo."""
    asunto, html = _html_correo_coach(
        disciplinas=["CrossFit"], password="Zz9Kk2Mm4Pp7",
        correo="coach.destino@example.com")

    assert "Correo de acceso:" in html
    assert "coach.destino@example.com" in html, "el correo de acceso tiene que estar"
    assert "Contraseña provisional:" in html
    assert "Zz9Kk2Mm4Pp7" in html, "la contraseña provisional tiene que estar en el cuerpo"
    assert "coach" in asunto.lower()


def test_a10_el_boton_lleva_al_login_con_el_texto_del_panel_de_coach():
    from app.core.urls import url_frontend

    _asunto, html = _html_correo_coach(disciplinas=["CrossFit"])
    login = url_frontend("/login")

    assert "Entrar a mi panel de coach" in html, "el botón tiene que nombrar el panel"
    assert f'href="{login}"' in html, f"el botón tiene que apuntar a {login}"
    assert login.endswith("/login"), login
    # El logo es el del correo (variante opaca), no el blanco del login.
    assert email_service.url_logo_email() in html
    assert email_service.url_logo_email().endswith("/imgs/logo-email.png")


def test_a11_el_correo_escapa_el_texto_del_panel():
    """Una disciplina/nombre con HTML no puede romper el markup del correo."""
    asunto, html = email_service.render_email_credenciales_coach(
        "<script>alert(1)</script>", "coach.xss@example.com", "Abc123Xyz987",
        ["<b>Disciplina</b>"])

    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "<b>Disciplina</b>" not in html
    assert "&lt;b&gt;" in html


# ══════════════════════════════════════════════════════════════════════════════
# A.4 El rol coach aterriza en /coach/dashboard (contrato con el frontend)
# ══════════════════════════════════════════════════════════════════════════════
def test_a12_el_rol_coach_resuelve_a_coach_dashboard():
    """El mapa de redirección por rol del frontend tiene coach -> /coach/dashboard."""
    roles_js = (REPO / "frontend" / "src" / "config" / "roles.js").read_text(encoding="utf-8")
    assert "coach: '/coach/dashboard'" in roles_js, roles_js

    login_js = (REPO / "frontend" / "src" / "pages" / "Login.jsx").read_text(encoding="utf-8")
    assert "coach: '/coach/dashboard'" in login_js, \
        "el Login tiene que mandar al coach a su dashboard tras el cambio de clave"
    # La ruta existe y el panel se llama así.
    app_js = (REPO / "frontend" / "src" / "App.jsx").read_text(encoding="utf-8")
    assert 'path="/coach/*"' in app_js
    assert '<Route path="dashboard" element={<CoachDashboard />} />' in app_js



# ══════════════════════════════════════════════════════════════════════════════
# B. INTEGRACIÓN contra la BD TEST (alta -> primer login -> cambio -> dashboard)
# ══════════════════════════════════════════════════════════════════════════════
@pytest.fixture(scope="module")
def db():
    """Sesión contra la MISMA rama TEST que ve la API (falla cerrado)."""
    from app.core.config import is_test_db_url, settings
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad "
                    "(define ENVIRONMENT=test / revisa .env.test)")
    sesion = SessionLocal()
    yield sesion
    sesion.close()


@pytest.fixture(scope="module")
def cliente():
    """TestClient de la app real (sin levantar servidor y sin correr el lifespan)."""
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


@pytest.fixture(scope="module")
def box(db):
    """Box temporal: tenant + admin activo + dos disciplinas del box."""
    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}{uuid.uuid4().hex[:4]}"
    alta = datetime.now(timezone.utc)
    try:
        tenant = db.execute(text("""
            INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
            VALUES (:n, :s, :pub, true, :alta) RETURNING id"""),
            {"n": f"Box Coach Password TEST {sufijo}",
             "s": f"box-coach-pwd-{sufijo}", "pub": str(uuid.uuid4()),
             "alta": alta}).scalar()
        admin = db.execute(text("""
            INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                                  activo, estado, created_at)
            VALUES (:t, :r, 'Admin Coach Password TEST', :c, 'x', 'administrador',
                    true, 'activo', :alta) RETURNING id"""),
            {"t": tenant, "r": f"55{sufijo[-6:]}-5",
             "c": f"coach.pwd.admin.{sufijo}@test.local", "alta": alta}).scalar()
        disciplinas = {}
        for nombre in ("CrossFit", "Halterofilia"):
            disciplinas[nombre] = db.execute(text("""
                INSERT INTO disciplinas (tenant_id, nombre, activo)
                VALUES (:t, :n, true) RETURNING id"""),
                {"t": tenant, "n": f"{nombre} {sufijo}"}).scalar()
        db.commit()
    except Exception:
        db.rollback()
        raise

    from app.core.security import create_access_token
    token = "Bearer " + create_access_token({
        "usuario_id": admin, "tenant_id": tenant, "rol": "administrador",
        "correo": f"coach.pwd.admin.{sufijo}@test.local"})
    datos = {"db": db, "tenant_id": tenant, "admin_id": admin,
             "admin": {"Authorization": token}, "disciplinas": disciplinas,
             "sufijo": sufijo}
    try:
        yield datos
    finally:
        db.rollback()
        for tabla in ("coach_disciplinas", "disciplinas", "auditoria", "usuarios"):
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
    cuerpo = f"9{uuid.uuid4().int % 10**7:07d}"
    for dv in "0123456789K":
        if validar_rut(f"{cuerpo}-{dv}"):
            return f"{cuerpo}-{dv}"
    raise AssertionError("no se pudo generar un RUT válido para el test")


def _fila_usuario(db, usuario_id):
    """Fila COMMITEADA del usuario (rollback para no leer caché de la sesión)."""
    db.rollback()
    fila = db.execute(text("""
        SELECT nombre, rol::text AS rol, estado, cambiar_password_al_login,
               password_hash
        FROM usuarios WHERE id = :i"""), {"i": usuario_id}).first()
    return dict(fila._mapping) if fila else None



def test_b1_alta_login_cambio_obligatorio_y_rol_coach(cliente, box, monkeypatch):
    """El flujo completo del box, de punta a punta y contra la BD TEST.

    Alta (sin contraseña en el payload) -> correo con la generada -> login con
    esa contraseña -> `cambiar_password_al_login=True` -> cambio obligatorio ->
    login con la nueva -> rol `coach` (que el frontend resuelve a
    `/coach/dashboard`). Al final: las disciplinas quedaron asignadas.
    """
    db = box["db"]
    envios = []

    def _fake(**kwargs):
        envios.append(kwargs)
        return True

    # Se parchea el ENVÍO (no la generación): la contraseña que usa el coach en el
    # login es exactamente la que el backend mandó en el correo.
    monkeypatch.setattr(
        "app.services.email_service.enviar_email_credenciales_coach", _fake)

    sufijo = uuid.uuid4().hex[:10]
    correo = f"coach.pwd.{sufijo}@example.com"
    disciplinas_ids = sorted(box["disciplinas"].values())
    payload = {
        "tenant_id": box["tenant_id"],
        "rut": _rut_unico(),
        "nombre": "Coach Cambio Obligatorio TEST",
        "correo": correo,
        "rol": "coach",
        "disciplina_ids": disciplinas_ids,
    }

    # ── 1-2. Alta desde Admin > Coaches (sin contraseña) ──
    r = cliente.post(RUTA, headers=box["admin"], json=payload)
    assert r.status_code == 201, r.text
    creado = r.json()
    assert creado["rol"] == "coach"

    assert len(envios) == 1, "el coach tiene que recibir el correo de credenciales"
    envio = envios[0]
    clave_provisional = envio["password"]
    assert envio["correo"] == correo
    assert len(clave_provisional) >= 10
    assert len(envio["disciplinas"]) == 2, \
        f"el correo tiene que listar las 2 disciplinas: {envio['disciplinas']}"

    fila = _fila_usuario(db, creado["id"])
    assert fila["rol"] == "coach"
    assert fila["estado"] == "activo"
    assert fila["cambiar_password_al_login"] is True
    assert clave_provisional not in (fila["password_hash"] or ""), \
        "la contraseña en claro no puede quedar en la base"
    assert api_usuarios.verify_password(clave_provisional, fila["password_hash"])

    # Disciplinas asignadas en el MISMO alta (las que el correo muestra).
    asignadas = db.execute(text("""
        SELECT disciplina_id FROM coach_disciplinas
        WHERE coach_id = :c AND activo = true ORDER BY disciplina_id"""),
        {"c": creado["id"]}).all()
    assert [a[0] for a in asignadas] == disciplinas_ids

    # ── 3-5. Login con la contraseña PROVISIONAL del correo ──
    r = cliente.post("/api/v1/auth/login",
                     json={"correo": correo, "password": clave_provisional})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["cambiar_password_al_login"] is True, \
        "el primer login tiene que abrir la pantalla de cambio obligatorio"
    assert body["rol"] == "coach"
    assert body["usuario_id"] == creado["id"]
    # Sin cookie: el único camino es el modal de cambio (no se puede saltear).
    assert "access_token" not in r.cookies, \
        "con cambio pendiente NO se emite la cookie de sesión"
    token_provisional = body["access_token"]

    # ── 6. Cambio obligatorio (`/auth/cambiar-password-inicial`, min 8) ──
    nueva = f"NuevaClave{sufijo[:6]}"
    assert len(nueva) >= 8
    r = cliente.post(
        "/api/v1/auth/cambiar-password-inicial",
        json={"nueva_contraseña": nueva},
        headers={"Authorization": f"Bearer {token_provisional}"},
    )
    assert r.status_code == 200, r.text

    fila = _fila_usuario(db, creado["id"])
    assert fila["cambiar_password_al_login"] is False, \
        "al cambiar la contraseña el flag tiene que quedar en False"
    assert api_usuarios.verify_password(nueva, fila["password_hash"])
    assert not api_usuarios.verify_password(clave_provisional, fila["password_hash"]), \
        "la provisional deja de servir"

    # ── 7. Login con la contraseña nueva: sesión completa y rol coach ──
    r = cliente.post("/api/v1/auth/login",
                     json={"correo": correo, "password": nueva})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["cambiar_password_al_login"] is False
    assert body["rol"] == "coach", "el rol coach es el que lleva a /coach/dashboard"
    assert r.cookies.get("access_token"), \
        "sin cambio pendiente el login deja la cookie httpOnly de sesión"

    # La provisional ya no entra (no quedó una puerta abierta).
    r = cliente.post("/api/v1/auth/login",
                     json={"correo": correo, "password": clave_provisional})
    assert r.status_code == 401, r.text

