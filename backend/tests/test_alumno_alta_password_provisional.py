"""Alta de ALUMNO: contraseña provisional generada por el backend + primer login.

Flujo que fijan estos tests (el mismo del alta de coach, ahora para alumnos):

    1. El admin entra a Admin > Alumnos, pulsa "+ Nuevo Alumno" y llena nombre,
       RUT, correo, teléfono, peso, género, estado y plan. NO escribe contraseña.
    2. El backend genera una contraseña provisional aleatoria (`generar_password_
       provisional`, la MISMA de los coaches), guarda SÓLO su hash, marca
       `cambiar_password_al_login=True` y manda el correo con el correo de acceso
       y la clave provisional.
    3. El alumno entra a `/login` con su correo y esa clave.
    4. El sistema le pide cambiarla de inmediato (mínimo 8 caracteres).
    5. Después del cambio cae en su panel (`/alumno/dashboard`).

Los alumnos que YA existen no cambian: nada de esto toca sus contraseñas.

Parte A — AISLADA (sin BD, sin red, sin SMTP):
    * `generar_password_provisional`: largo 12, letras y números, sin caracteres
      ambiguos, única, y la base guarda el HASH (nunca el texto plano).
    * Alta de alumno SIN `password` en el payload: 201, contraseña generada,
      `cambiar_password_al_login=True` y correo enviado DESPUÉS del commit.
    * Un fallo del correo NO revierte el alta (best-effort).
    * Alta de alumno CON `password` (llamadas internas / migración / scripts):
      se respeta la del payload y se mantiene el correo de siempre.
    * Alta de ADMIN sin `password`: sigue siendo 422.
    * El correo del alumno: dice "contraseña provisional", muestra el correo de
      acceso y la clave, avisa que se le pedirá cambiarla y apunta a `/login`.

Parte B — INTEGRACIÓN contra la BD TEST (TestClient de la app real):
    * Alta de punta a punta sin contraseña (la clave se captura del correo).
    * Login con la provisional → `cambiar_password_al_login=True` y SIN cookie.
    * `POST /auth/cambiar-password-inicial` con el Bearer del login → flag a False.
    * Login con la clave nueva → sesión normal y rol `alumno`.
    * El alumno nace con su suscripción de prueba (planes/cupos intactos).

Correr (aislado, contra TEST; NUNCA contra la rama de PROD):
    cd backend && py -3.12 -m pytest tests/test_alumno_alta_password_provisional.py -q --noconftest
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
# Contraseña de una llamada interna (script/migración): se respeta tal cual.
CLAVE_DEL_PAYLOAD = "Interna123"


def _rut_valido(cuerpo: str) -> str:
    """RUT con el dígito verificador correcto para un cuerpo dado."""
    for dv in "0123456789K":
        if validar_rut(f"{cuerpo}-{dv}"):
            return f"{cuerpo}-{dv}"
    raise AssertionError(f"sin DV válido para el cuerpo {cuerpo}")


class _PlanPrueba:
    """Plan "Prueba" ya existente en el box (evita que el alta lo cree)."""

    id = 55
    nombre = "Prueba"
    creditos = 1
    es_ilimitado = False
    duracion_dias = 7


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

    Orden de las consultas del alta de ALUMNO sin coincidencias:
      (1) RUT duplicado -> `.first()`,
      (2) correo duplicado -> `.first()`,
      (3) plan "Prueba" del box -> `.first()`.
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


def _envios_alumno(monkeypatch, sesion, falla=False):
    """Captura el correo de credenciales del alumno sin tocar la red.

    Guarda también cuántos commits había cuando se llamó: el correo tiene que
    salir DESPUÉS del commit del alta (si el alta falla, no se avisa a nadie).
    """
    enviados = []

    def _fake(alumno, password):
        enviados.append({
            "alumno": alumno, "password": password,
            "commits_al_enviar": sesion.commits,
        })
        if falla:
            raise RuntimeError("SMTP caído (simulado)")
        return True

    monkeypatch.setattr(email_service, "enviar_email_activacion_alumno", _fake)
    return enviados


def _payload_alumno(**extra):
    datos = {
        "tenant_id": TENANT,
        "rut": _rut_valido("12345678"),
        "nombre": "Alumno Password Prueba",
        "correo": "alumno.password.prueba@example.com",
        "telefono": "+56911112222",
        "rol": "alumno",
        "peso_kg": 72.5,
        "genero": "M",
    }
    datos.update(extra)
    return datos


def _sesion_de_alta():
    """Sesión falsa lista para un alta de alumno sin duplicados."""
    return _SesionFalsa(resultados=[None, None, _PlanPrueba()])


def _sin_efectos_colaterales(monkeypatch):
    """Aísla auditoría y código de referido (no son el objeto de estos tests)."""
    monkeypatch.setattr(api_usuarios, "registrar_auditoria", lambda *a, **k: None)
    monkeypatch.setattr(api_usuarios, "asignar_codigo_referido",
                        lambda db, usuario: None)


# ══════════════════════════════════════════════════════════════════════════════
# A.1 La contraseña provisional del alumno (misma función que la del coach)
# ══════════════════════════════════════════════════════════════════════════════
def test_a1_la_password_provisional_del_alumno_cumple_largo_y_alfabeto():
    """Mismo generador que el alta de coach: 12 caracteres, letras Y números."""
    for _ in range(200):
        clave = api_usuarios.generar_password_provisional()
        assert len(clave) == api_usuarios.PASSWORD_PROVISIONAL_LARGO == 12, clave
        assert len(clave) >= 8, "el cambio obligatorio pide mínimo 8"
        assert any(c.isalpha() for c in clave), clave
        assert any(c.isdigit() for c in clave), clave
        # Sin caracteres ambiguos: la clave se copia de un correo y se teclea.
        assert not any(c in "O0lI1" for c in clave), clave


def test_a2_la_password_provisional_del_alumno_es_unica():
    """`secrets` y no `random`: 300 altas no pueden repetir la clave."""
    claves = {api_usuarios.generar_password_provisional() for _ in range(300)}
    assert len(claves) == 300, "la contraseña provisional se está repitiendo"


def test_a3_la_base_guarda_el_hash_nunca_el_texto_plano():
    """`hash_password` es bcrypt: la clave no aparece en el hash y se verifica."""
    clave = api_usuarios.generar_password_provisional()
    hash_guardado = api_usuarios.hash_password(clave)

    assert hash_guardado != clave
    assert clave not in hash_guardado
    assert hash_guardado.startswith("$2")
    assert api_usuarios.verify_password(clave, hash_guardado)
    assert not api_usuarios.verify_password(clave + "x", hash_guardado)


# ══════════════════════════════════════════════════════════════════════════════
# A.2 El alta de alumno: contraseña generada + correo DESPUÉS del commit
# ══════════════════════════════════════════════════════════════════════════════
def test_a4_el_alta_de_alumno_sin_password_genera_la_provisional(monkeypatch):
    """El modal del panel no manda `password`: el alta responde 201 igual."""
    sesion = _sesion_de_alta()
    _sin_efectos_colaterales(monkeypatch)
    enviados = _envios_alumno(monkeypatch, sesion)

    payload = _payload_alumno()
    assert "password" not in payload
    r = _cliente(sesion).post(RUTA, json=payload)

    assert r.status_code == 201, r.text
    nuevo = sesion.added[0]
    assert nuevo.cambiar_password_al_login is True, \
        "el primer login tiene que pedir el cambio de contraseña"
    assert nuevo.estado == "activo" and nuevo.activo is True
    assert len(enviados) == 1, "el alumno tiene que recibir el correo de credenciales"
    clave = enviados[0]["password"]
    assert len(clave) == api_usuarios.PASSWORD_PROVISIONAL_LARGO
    assert any(c.isalpha() for c in clave) and any(c.isdigit() for c in clave)
    assert api_usuarios.verify_password(clave, nuevo.password_hash)
    assert clave not in (nuevo.password_hash or ""), \
        "la contraseña en claro no puede quedar guardada"
    # Correo DESPUÉS del commit y con los datos con los que la persona entra.
    assert enviados[0]["commits_al_enviar"] == 1, \
        "el correo se manda después de guardar el alta"
    assert enviados[0]["alumno"]["correo"] == payload["correo"]
    assert enviados[0]["alumno"]["id"] == nuevo.id


def test_a5_un_fallo_del_correo_no_revierte_el_alta(monkeypatch):
    """Best-effort: el SMTP caído se registra y el alta queda creada (201)."""
    sesion = _sesion_de_alta()
    _sin_efectos_colaterales(monkeypatch)
    enviados = _envios_alumno(monkeypatch, sesion, falla=True)

    r = _cliente(sesion).post(RUTA, json=_payload_alumno())

    assert r.status_code == 201, r.text
    assert len(enviados) == 1
    assert sesion.commits == 1, "el alta se commiteó antes del correo"
    assert sesion.added[0].cambiar_password_al_login is True


def test_a6_el_alta_de_alumno_con_password_respeta_la_del_payload(monkeypatch):
    """Llamadas internas / migración / scripts: su contraseña NO se reemplaza.

    Esas rutas ya mandan una clave elegida (y su propio correo): el alta la guarda
    tal cual, no sortea otra ni manda el correo de credenciales provisionales.
    """
    sesion = _sesion_de_alta()
    _sin_efectos_colaterales(monkeypatch)
    provisionales = _envios_alumno(monkeypatch, sesion)
    legado = []
    monkeypatch.setattr(
        api_usuarios, "send_solicitud_prueba_clase",
        lambda *a, **k: legado.append({"args": a, "kwargs": k}) or True)

    r = _cliente(sesion).post(
        RUTA, json=_payload_alumno(password=CLAVE_DEL_PAYLOAD))

    assert r.status_code == 201, r.text
    nuevo = sesion.added[0]
    assert api_usuarios.verify_password(CLAVE_DEL_PAYLOAD, nuevo.password_hash)
    assert not provisionales, "con contraseña propia no se manda la provisional"
    assert len(legado) == 1, "se conserva el correo de siempre"
    assert legado[0]["args"][2] == CLAVE_DEL_PAYLOAD



# ══════════════════════════════════════════════════════════════════════════════
# A.3 El schema: coach y alumno sin contraseña; el admin la sigue exigiendo
# ══════════════════════════════════════════════════════════════════════════════
def test_a7_el_alta_de_administrador_sin_password_sigue_siendo_422():
    """Un rol con permisos totales no puede nacer con una clave que nadie eligió."""
    sesion = _SesionFalsa()

    r = _cliente(sesion).post(RUTA, json=_payload_alumno(
        rol="administrador",
        rut=_rut_valido("11111111"),
        correo="admin.sin.clave@example.com",
    ))

    assert r.status_code == 422, r.text
    assert "contraseña" in r.text.lower()
    assert not sesion.added, "no se puede crear nada con un payload inválido"


def test_a8_el_schema_acepta_alumno_y_coach_sin_password():
    """Contrato del schema: los dos roles que genera el backend quedan sin clave."""
    from app.schemas.usuario import UsuarioCreate

    for rol in ("alumno", "coach"):
        creado = UsuarioCreate(
            tenant_id=TENANT, rut=_rut_valido("12345678"),
            nombre="Sin Clave", correo=f"{rol}.sin.clave@example.com", rol=rol)
        assert creado.password is None, rol

    with pytest.raises(Exception) as excinfo:
        UsuarioCreate(
            tenant_id=TENANT, rut=_rut_valido("12345678"),
            nombre="Admin Sin Clave", correo="admin.sin.clave@example.com",
            rol="administrador")
    assert "contraseña" in str(excinfo.value).lower()


# ══════════════════════════════════════════════════════════════════════════════
# A.4 El correo del alumno (puro: sin SMTP, sin BD)
# ══════════════════════════════════════════════════════════════════════════════
def _html_correo_alumno(clave="Zz9Kk2Mm4Pp7", correo="alumno.destino@example.com",
                        nombre="Ana Pérez"):
    capturado = {}
    original = email_service._enviar

    def _envio_falso(destinatario, asunto, html, *args, **kwargs):
        capturado.update({"destinatario": destinatario, "asunto": asunto,
                          "html": html, "args": args, "kwargs": kwargs})
        return True

    email_service._enviar = _envio_falso
    try:
        ok = email_service.enviar_email_activacion_alumno(
            {"id": 1, "nombre": nombre, "correo": correo}, clave)
    finally:
        email_service._enviar = original
    assert ok is True
    return capturado


def test_a9_el_correo_dice_que_la_clave_es_provisional_y_que_se_cambiara():
    """Los dos datos que el alumno necesita + el aviso del cambio obligatorio."""
    html = _html_correo_alumno()["html"]

    assert "Contrase&ntilde;a provisional:" in html
    assert "Zz9Kk2Mm4Pp7" in html, "la contraseña provisional tiene que estar"
    assert "alumno.destino@example.com" in html, "el correo de acceso tiene que estar"
    assert "te va a pedir cambiarla" in html, \
        "el correo tiene que avisar el cambio obligatorio"
    assert "mínimo 8 caracteres" in html
    assert "panel de alumno" in html, "el correo tiene que decir dónde cae"


def test_a10_el_boton_lleva_al_login_y_mantiene_el_logo_del_correo():
    from app.core.urls import url_frontend

    correo = _html_correo_alumno()
    login = url_frontend("/login")

    assert "Ingresar a mi cuenta" in correo["html"]
    assert f'href="{login}"' in correo["html"], f"el botón tiene que apuntar a {login}"
    assert login.endswith("/login"), login
    # Logo y encabezado de marca ya corregidos (variante opaca del correo).
    assert email_service.url_logo_email() in correo["html"]
    assert email_service.url_logo_email().endswith("/imgs/logo-email.png")
    # Se registra como `activacion` (reenviable desde Admin > Notificaciones).
    assert correo["kwargs"]["tipo"] == "activacion"


def test_a11_el_rol_alumno_aterriza_en_su_panel():
    """El mapa de redirección del frontend manda al alumno a /alumno/dashboard."""
    roles_js = (REPO / "frontend" / "src" / "config" / "roles.js").read_text(encoding="utf-8")
    assert "alumno: '/alumno/dashboard'" in roles_js, roles_js

    login_js = (REPO / "frontend" / "src" / "pages" / "Login.jsx").read_text(encoding="utf-8")
    assert "alumno: '/alumno/dashboard'" in login_js, \
        "el Login tiene que mandar al alumno a su dashboard tras el cambio de clave"
    app_js = (REPO / "frontend" / "src" / "App.jsx").read_text(encoding="utf-8")
    assert 'path="/alumno/*"' in app_js



# ══════════════════════════════════════════════════════════════════════════════
# B. INTEGRACIÓN contra la BD TEST (alta -> primer login -> cambio -> panel)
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
    """Box temporal: tenant + admin activo (el alta de alumno crea su plan Prueba)."""
    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}{uuid.uuid4().hex[:4]}"
    alta = datetime.now(timezone.utc)
    try:
        tenant = db.execute(text("""
            INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
            VALUES (:n, :s, :pub, true, :alta) RETURNING id"""),
            {"n": f"Box Alumno Password TEST {sufijo}",
             "s": f"box-alumno-pwd-{sufijo}", "pub": str(uuid.uuid4()),
             "alta": alta}).scalar()
        admin = db.execute(text("""
            INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                                  activo, estado, created_at)
            VALUES (:t, :r, 'Admin Alumno Password TEST', :c, 'x', 'administrador',
                    true, 'activo', :alta) RETURNING id"""),
            {"t": tenant, "r": f"66{sufijo[-6:]}-6",
             "c": f"alumno.pwd.admin.{sufijo}@test.local", "alta": alta}).scalar()
        db.commit()
    except Exception:
        db.rollback()
        raise

    from app.core.security import create_access_token
    token = "Bearer " + create_access_token({
        "usuario_id": admin, "tenant_id": tenant, "rol": "administrador",
        "correo": f"alumno.pwd.admin.{sufijo}@test.local"})
    datos = {"db": db, "tenant_id": tenant, "admin_id": admin,
             "admin": {"Authorization": token}, "sufijo": sufijo}
    try:
        yield datos
    finally:
        db.rollback()
        # `codigos_referido` no tiene tenant_id: se borra por los alumnos del box
        # (el alta le asigna su código de referido en la misma transacción).
        limpiezas = (
            ("codigos_referido",
             "DELETE FROM codigos_referido WHERE usuario_id IN "
             "(SELECT id FROM usuarios WHERE tenant_id = :t)"),
            ("suscripciones", "DELETE FROM suscripciones WHERE tenant_id = :t"),
            ("auditoria", "DELETE FROM auditoria WHERE tenant_id = :t"),
            ("usuarios", "DELETE FROM usuarios WHERE tenant_id = :t"),
            ("planes", "DELETE FROM planes WHERE tenant_id = :t"),
        )
        for tabla, sql in limpiezas:
            try:
                with db.begin_nested():
                    db.execute(text(sql), {"t": tenant})
            except Exception:
                print(f"\n[WARN] no se pudo limpiar {tabla} del box {tenant}")
        try:
            with db.begin_nested():
                db.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": tenant})
        except Exception:
            print(f"\n[WARN] no se pudo borrar el box {tenant}")
        db.commit()


def _rut_unico() -> str:
    """RUT único (el alta de coach lo exige; el de alumno lo guarda tal cual)."""
    cuerpo = f"8{uuid.uuid4().int % 10**7:07d}"
    for dv in "0123456789K":
        if validar_rut(f"{cuerpo}-{dv}"):
            return f"{cuerpo}-{dv}"
    raise AssertionError("no se pudo generar un RUT válido para el test")


def _fila_usuario(db, usuario_id):
    """Fila COMMITEADA del usuario (rollback para no leer caché de la sesión)."""
    db.rollback()
    fila = db.execute(text("""
        SELECT nombre, rol::text AS rol, estado, activo, cambiar_password_al_login,
               password_hash
        FROM usuarios WHERE id = :i"""), {"i": usuario_id}).first()
    return dict(fila._mapping) if fila else None



def test_b1_alta_alumno_sin_password_primer_login_obligatorio(cliente, box, monkeypatch):
    """El flujo completo del box, de punta a punta y contra la BD TEST.

    Alta (sin contraseña en el payload) -> correo con la generada -> login con
    esa contraseña -> `cambiar_password_al_login=True` -> cambio obligatorio ->
    login con la nueva -> rol `alumno` (que el frontend resuelve a
    `/alumno/dashboard`). Al final: suscripción de prueba intacta y la
    provisional ya no entra.
    """
    db = box["db"]
    envios = []

    def _fake(alumno, password):
        envios.append({"alumno": alumno, "password": password})
        return True

    # Se parchea el ENVÍO (no la generación): la contraseña que usa el alumno en
    # el login es exactamente la que el backend mandó en el correo.
    monkeypatch.setattr(
        "app.services.email_service.enviar_email_activacion_alumno", _fake)

    sufijo = uuid.uuid4().hex[:10]
    correo = f"alumno.pwd.{sufijo}@example.com"
    payload = {
        "tenant_id": box["tenant_id"],
        "rut": _rut_unico(),
        "nombre": "Alumno Cambio Obligatorio TEST",
        "correo": correo,
        "telefono": "+56911112222",
        "rol": "alumno",
        "peso_kg": 71.5,
        "genero": "M",
    }

    # ── 1-2. Alta desde Admin > Alumnos (sin contraseña) ──
    r = cliente.post(RUTA, headers=box["admin"], json=payload)
    assert r.status_code == 201, r.text
    creado = r.json()
    assert creado["rol"] == "alumno"

    assert len(envios) == 1, "el alumno tiene que recibir el correo de credenciales"
    envio = envios[0]
    clave_provisional = envio["password"]
    assert envio["alumno"]["correo"] == correo
    assert len(clave_provisional) == api_usuarios.PASSWORD_PROVISIONAL_LARGO
    assert any(c.isalpha() for c in clave_provisional)
    assert any(c.isdigit() for c in clave_provisional)

    fila = _fila_usuario(db, creado["id"])
    assert fila["rol"] == "alumno"
    assert fila["estado"] == "activo" and fila["activo"] is True
    assert fila["cambiar_password_al_login"] is True
    assert clave_provisional not in (fila["password_hash"] or ""), \
        "la contraseña en claro no puede quedar en la base"
    assert api_usuarios.verify_password(clave_provisional, fila["password_hash"])

    # El alta no rompió planes ni cupos: nace con la suscripción "Prueba".
    suscripciones = db.execute(text("""
        SELECT p.nombre, s.creditos_totales, s.creditos_disponibles, s.estado
        FROM suscripciones s JOIN planes p ON p.id = s.plan_id
        WHERE s.usuario_id = :u"""), {"u": creado["id"]}).all()
    assert len(suscripciones) == 1, suscripciones
    assert suscripciones[0][0] == "Prueba"
    assert suscripciones[0][1] == 1 and suscripciones[0][2] == 1
    assert suscripciones[0][3] == "activo"

    # ── 3-5. Login con la contraseña PROVISIONAL del correo ──
    r = cliente.post("/api/v1/auth/login",
                     json={"correo": correo, "password": clave_provisional})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["cambiar_password_al_login"] is True, \
        "el primer login tiene que abrir la pantalla de cambio obligatorio"
    assert body["rol"] == "alumno"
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

    # ── 7. Login con la contraseña nueva: sesión completa y rol alumno ──
    r = cliente.post("/api/v1/auth/login",
                     json={"correo": correo, "password": nueva})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["cambiar_password_al_login"] is False
    assert body["rol"] == "alumno", "el rol alumno es el que lleva a /alumno/dashboard"
    assert r.cookies.get("access_token"), \
        "sin cambio pendiente el login deja la cookie httpOnly de sesión"

    # La provisional ya no entra (no quedó una puerta abierta).
    r = cliente.post("/api/v1/auth/login",
                     json={"correo": correo, "password": clave_provisional})
    assert r.status_code == 401, r.text

