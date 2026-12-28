"""Alta de alumno desde el panel: creado_por, aviso a admins y ficha — INTEGRACIÓN.

Llama por HTTP a la API local contra la rama TEST. NO se ejecuta en la
validación local ni en Fase 1: se deja escrito para la corrida de Jebbus.
Requiere la migración 109 (`usuarios.creado_por`) aplicada en TEST.

Cómo levantar la API local en modo test (la BD debe apuntar a la rama de prueba):
    cd backend
    $env:ENVIRONMENT='test'
    $env:EMAIL_MODO='noop'
    py -3.12 -m uvicorn app.main:app --host 127.0.0.1 --port 8000

Cómo correr SOLO este archivo:
    cd backend
    $env:BOX_TEST_BASE='http://localhost:8000/api/v1'
    py -3.12 -m pytest tests/test_usuario_creado_por_integracion.py -q -rs

Contrato que fija:
  a) POST /usuarios/ (rol alumno) como admin guarda `creado_por` = id del admin
     que hizo la llamada;
  b) la campana avisa a TODOS los administradores ACTIVOS del box, incluido el
     creador, con el texto exacto
     "Nuevo alumno creado por <admin>: <alumno> (<correo>)"; un admin de OTRO
     box no recibe nada y un admin dado de baja tampoco;
  c) crear un COACH desde el panel NO genera aviso (pero sí guarda creado_por);
  d) GET /usuarios/{id} como admin trae `creado_por_nombre`; como el propio
     alumno NO lo trae (hoy el endpoint es solo-admin: 403; si algún día se
     abriera al alumno, el campo debe seguir vacío);
  e) un usuario anterior (creado_por NULL) devuelve `creado_por_nombre` None
     sin error.

DATOS: cada test crea su propio box (tenant nuevo) con `EscenarioAsistencia`,
usa correo/RUT únicos y limpia TODO en el teardown: avisos -> usuarios creados
por HTTP -> filas del factory -> tenants.
"""
import uuid
from types import SimpleNamespace

import pytest
import requests
from sqlalchemy import text

from app.core.security import create_access_token
from app.db.database import engine
from app.utils.rut import validar_rut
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


def _rut_valido() -> str:
    """RUT con dígito verificador correcto y cuerpo único por corrida."""
    cuerpo = str(10000000 + (uuid.uuid4().int % 89999999))
    for dv in "0123456789K":
        if validar_rut(f"{cuerpo}-{dv}"):
            return f"{cuerpo}-{dv}"
    raise AssertionError("sin DV válido para el cuerpo generado")


def _marcar(sql, **params):
    with engine.begin() as conexion:
        conexion.execute(text(sql), params)


def _una(sql, **params):
    with engine.connect() as conexion:
        return conexion.execute(text(sql), params).first()


def _post_usuario(headers, **datos):
    return requests.post(url_test("/usuarios/"), headers=headers, json=datos,
                         timeout=30)


def _avisos_de(admin_ids):
    """Avisos `alumno_nuevo` dirigidos a esos administradores."""
    if not admin_ids:
        return []
    ids_sql = ", ".join(str(int(i)) for i in admin_ids)
    with engine.connect() as conexion:
        return conexion.execute(text(
            "SELECT alumno_id, mensaje FROM notificaciones "
            f"WHERE tipo = 'alumno_nuevo' AND alumno_id IN ({ids_sql}) "
            "ORDER BY alumno_id")).fetchall()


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


class _Box:
    """Box nuevo con 2 admins activos, 1 admin de baja, 1 coach y un alumno
    anterior (creado con `creado_por` NULL), más un box ajeno con su admin."""

    def __init__(self):
        self.e = EscenarioAsistencia()
        self.tenant, self.admin_creador = self.e.tenant_con_admin()
        # El admin creado por el factory trae un nombre genérico: se renombra
        # para que el texto EXACTO del aviso sea predecible.
        _marcar("UPDATE usuarios SET nombre = :n WHERE id = :i",
                n="Admin Creador", i=self.admin_creador.id)
        self.admin_dos = self.e.usuario_en(self.tenant, "administrador",
                                           nombre="Admin Dos")
        self.admin_baja = self.e.usuario_en(self.tenant, "administrador",
                                            nombre="Admin Baja")
        _marcar("UPDATE usuarios SET estado = 'baja', activo = false WHERE id = :i",
                i=self.admin_baja.id)
        self.coach = self.e.usuario_en(self.tenant, "coach", nombre="Coach Uno")
        self.alumno_anterior = self.e.usuario_en(self.tenant, "alumno",
                                                 nombre="Alumno Anterior")
        # El factory usa correos `@test.local`, que `EmailStr` (UsuarioResponse)
        # no acepta al serializar la ficha: se les pone un dominio válido.
        sufijo = uuid.uuid4().hex[:8]
        _marcar("UPDATE usuarios SET correo = :c WHERE id = :i",
                c=f"anterior.alumno.{sufijo}@example.com",
                i=self.alumno_anterior.id)
        _marcar("UPDATE usuarios SET correo = :c WHERE id = :i",
                c=f"anterior.coach.{sufijo}@example.com", i=self.coach.id)
        self.tenant_otro, self.admin_otro_box = self.e.tenant_con_admin()
        self.creados = []          # ids de usuarios creados por HTTP

    def admin_ids(self):
        return [self.admin_creador.id, self.admin_dos.id, self.admin_baja.id]

    def limpiar(self):
        # 1) Avisos de la campana: `notificaciones.alumno_id` no tiene CASCADE.
        ids_sql = ", ".join(str(int(i)) for i in
                            self.admin_ids() + [self.admin_otro_box.id])
        with engine.begin() as conexion:
            conexion.execute(text(
                f"DELETE FROM notificaciones WHERE alumno_id IN ({ids_sql})"))
            # 2) Usuarios creados por HTTP (suscripción y código de referido
            #    caen por CASCADE).
            for uid in self.creados:
                conexion.execute(text("DELETE FROM usuarios WHERE id = :i"),
                                 {"i": uid})
        # 3) Lo del factory (admins, coach, alumno anterior) y los tenants.
        self.e.limpiar()


def _crear_alumno_por_http(box, nombre="Camila Rojas"):
    sufijo = uuid.uuid4().hex[:10]
    correo = f"creado.por.{sufijo}@example.com"
    respuesta = _post_usuario(
        _headers(box.admin_creador),
        tenant_id=box.tenant,
        rut=_rut_valido(), nombre=nombre, correo=correo,
        rol="alumno", peso_kg=62.5, genero="F",
    )
    assert respuesta.status_code == 201, respuesta.text
    alumno_id = respuesta.json()["id"]
    box.creados.append(alumno_id)
    return SimpleNamespace(id=alumno_id, nombre=nombre, correo=correo,
                           tenant_id=box.tenant, rol="alumno")


# ── a) + b) creado_por y aviso a TODOS los admins activos del box ────────────
def test_alta_de_alumno_guarda_creado_por_y_avisa_a_todos_los_admins_activos():
    box = _Box()
    try:
        alumno = _crear_alumno_por_http(box, nombre="Camila Rojas")

        fila = _una("SELECT creado_por, tenant_id FROM usuarios WHERE id = :i",
                    i=alumno.id)
        assert fila.tenant_id == box.tenant
        assert fila.creado_por == box.admin_creador.id, (
            "creado_por guarda el id del administrador que hizo el alta")

        avisos = _avisos_de(box.admin_ids())
        destinatarios = sorted(a.alumno_id for a in avisos)
        assert destinatarios == sorted([box.admin_creador.id, box.admin_dos.id]), (
            "el aviso llega a TODOS los admins activos del box (incluido el "
            "creador) y no al admin dado de baja")
        esperado = ("Nuevo alumno creado por Admin Creador: Camila Rojas "
                    f"({alumno.correo})")
        assert all(a.mensaje == esperado for a in avisos), (
            f"texto exacto del aviso; se esperaba: {esperado}")

        # Un admin de OTRO box no recibe nada.
        assert _avisos_de([box.admin_otro_box.id]) == []
    finally:
        box.limpiar()


# ── c) crear un coach no avisa ───────────────────────────────────────────────
def test_crear_coach_no_genera_aviso():
    box = _Box()
    try:
        correo = f"coach.creado.{uuid.uuid4().hex[:10]}@example.com"
        respuesta = _post_usuario(
            _headers(box.admin_creador),
            tenant_id=box.tenant,
            rut=_rut_valido(), nombre="Coach Nuevo", correo=correo,
            rol="coach",
        )
        assert respuesta.status_code == 201, respuesta.text
        coach_id = respuesta.json()["id"]
        box.creados.append(coach_id)

        fila = _una("SELECT creado_por FROM usuarios WHERE id = :i", i=coach_id)
        assert fila.creado_por == box.admin_creador.id

        assert _avisos_de(box.admin_ids()) == [], "un coach creado no avisa a nadie"
        assert _avisos_de([box.admin_otro_box.id]) == []
    finally:
        box.limpiar()


# ── d) GET /usuarios/{id}: admin sí ve el nombre; el alumno no ───────────────
def test_get_como_admin_trae_creado_por_nombre():
    box = _Box()
    try:
        alumno = _crear_alumno_por_http(box)

        respuesta = requests.get(
            url_test(f"/usuarios/{alumno.id}"),
            headers=_headers(box.admin_creador), timeout=20)
        assert respuesta.status_code == 200, respuesta.text
        datos = respuesta.json()
        assert datos["creado_por_nombre"] == "Admin Creador"
        assert datos.get("created_at"), (
            "la fecha de alta ya viaja como created_at (no se duplica en creado_en)")

        # Otro admin activo del mismo box también ve al autor.
        respuesta_dos = requests.get(
            url_test(f"/usuarios/{alumno.id}"),
            headers=_headers(box.admin_dos), timeout=20)
        assert respuesta_dos.status_code == 200, respuesta_dos.text
        assert respuesta_dos.json()["creado_por_nombre"] == "Admin Creador"
    finally:
        box.limpiar()


def test_get_como_el_propio_alumno_no_trae_creado_por_nombre():
    box = _Box()
    try:
        alumno = _crear_alumno_por_http(box)

        respuesta = requests.get(
            url_test(f"/usuarios/{alumno.id}"),
            headers=_headers(alumno), timeout=20)

        if respuesta.status_code == 200:
            assert respuesta.json().get("creado_por_nombre") is None, (
                "el alumno no puede ver quién lo creó")
        else:
            # Hoy `GET /usuarios/{id}` es solo-admin: al alumno no le llega ni el
            # dato. Si algún día se abriera al propio alumno, debe seguir vacío.
            assert respuesta.status_code == 403, respuesta.text
    finally:
        box.limpiar()


# ── e) usuarios anteriores (creado_por NULL): None sin error ────────────────
def test_usuario_anterior_sin_creado_por_devuelve_none():
    box = _Box()
    try:
        alumno_anterior = _una(
            "SELECT creado_por FROM usuarios WHERE id = :i",
            i=box.alumno_anterior.id)
        assert alumno_anterior.creado_por is None, (
            "el factory no setea creado_por: queda en NULL como los usuarios viejos")

        respuesta = requests.get(
            url_test(f"/usuarios/{box.alumno_anterior.id}"),
            headers=_headers(box.admin_creador), timeout=20)
        assert respuesta.status_code == 200, respuesta.text
        assert respuesta.json().get("creado_por_nombre") is None

        # También un coach anterior (sin creado_por) responde sin error.
        respuesta_coach = requests.get(
            url_test(f"/usuarios/{box.coach.id}"),
            headers=_headers(box.admin_creador), timeout=20)
        assert respuesta_coach.status_code == 200, respuesta_coach.text
        assert respuesta_coach.json().get("creado_por_nombre") is None
    finally:
        box.limpiar()


