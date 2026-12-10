"""Script `scripts/asignar_codigo_referido_alumno.py` — AISLADO (sin base ni red).

Prueba la LÓGICA del script (`ejecutar`) con dobles de sesión y `asignar_codigo_referido`
espía: NUNCA se conecta a una base ni se corre `main()`. Cubre:

  d) simulación (sin --aplicar): no escribe ni commitea;
  e) con --aplicar y host correcto: asigna SÓLO al alumno indicado y commitea;
  f) con --aplicar y host incorrecto o ausente: aborta sin escribir;
  g) correo inexistente / de un admin o coach / ya con código: no escribe y avisa.

    cd backend && py -3.12 -m pytest tests/test_asignar_codigo_referido_alumno.py -q --noconftest
"""
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
if str(BACKEND / "scripts") not in sys.path:
    sys.path.insert(0, str(BACKEND / "scripts"))

import asignar_codigo_referido_alumno as script  # noqa: E402
from app.models.referidos import CodigoReferido  # noqa: E402
from app.models.usuario import RolUsuario, Usuario  # noqa: E402

HOST = "ep-cool-db.neon.tech"
CORREO = "ricardo@box.cl"


class _Q:
    def __init__(self, filas):
        self._filas = list(filas)

    def filter(self, *a, **k):
        return self

    def all(self):
        return list(self._filas)

    def first(self):
        return self._filas[0] if self._filas else None


class _SesionFalsa:
    """Responde por entidad (Usuario / CodigoReferido) y registra escrituras."""

    def __init__(self, usuarios=None, codigos=None):
        self._usuarios = usuarios or []
        self._codigos = codigos or []
        self.agregados = []
        self.commits = 0
        self.rollbacks = 0

    def query(self, modelo):
        if modelo is Usuario:
            return _Q(self._usuarios)
        if modelo is CodigoReferido:
            return _Q(self._codigos)
        return _Q([])

    def add(self, obj):
        self.agregados.append(obj)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        pass


class _Fila:
    def __init__(self, codigo):
        self.codigo = codigo


_LLAMADAS = []


def _spy_asignar(db, usuario):
    _LLAMADAS.append(usuario)
    return _Fila("REYES234")


@pytest.fixture(autouse=True)
def _asignar_espia(monkeypatch):
    """`asignar_codigo_referido` nunca corre de verdad: se registra a quién se llamó."""
    _LLAMADAS.clear()
    monkeypatch.setattr(script, "asignar_codigo_referido", _spy_asignar)
    return _LLAMADAS


def _usuario(id_=55, rol=RolUsuario.alumno, correo=CORREO):
    return Usuario(id=id_, tenant_id=1, nombre="Ricardo Reyes", correo=correo,
                   password_hash="x", rol=rol, activo=True, estado="activo")


def _codigo(usuario_id, codigo="REYES234"):
    return CodigoReferido(usuario_id=usuario_id, codigo=codigo, activo=True)


# ── Pureza: el hostname sale de la URL, sin filtrar credenciales ───────────────
def test_hostname_de_url_solo_devuelve_el_host():
    url = "postgresql://user:super-secreta@ep-cool-db.neon.tech:5432/box"
    assert script.hostname_de_url(url) == "ep-cool-db.neon.tech"


def test_normalizar_correo_y_es_alumno():
    assert script.normalizar_correo("  RICARDO@Box.CL ") == "ricardo@box.cl"
    assert script.es_alumno(_usuario(rol=RolUsuario.alumno)) is True
    assert script.es_alumno(_usuario(rol=RolUsuario.coach)) is False


# ── (d) SIMULACIÓN: no escribe, no commitea ────────────────────────────────────
def test_d_simulacion_no_escribe_ni_commitea(_asignar_espia):
    alumno = _usuario()
    sesion = _SesionFalsa(usuarios=[alumno])
    salida = []

    rc = script.ejecutar(sesion, correo=CORREO, aplicar=False,
                         confirmar_host="", host=HOST, out=salida.append)

    assert rc == script.EXIT_OK
    assert _asignar_espia == []            # no se llamó a asignar
    assert sesion.commits == 0             # no commiteó
    assert sesion.agregados == []          # no escribió nada
    # Imprime SÓLO el hostname, nunca la URL/contraseña.
    assert salida[0] == f"Base de datos (host): {HOST}"
    assert any("SIMULACIÓN" in linea for linea in salida)


# ── (e) APLICAR con host correcto: asigna al alumno indicado y commitea ─────────
def test_e_aplicar_con_host_correcto_asigna_solo_al_alumno(_asignar_espia):
    alumno = _usuario(id_=55)
    sesion = _SesionFalsa(usuarios=[alumno])
    salida = []

    rc = script.ejecutar(sesion, correo=CORREO, aplicar=True,
                         confirmar_host=HOST, host=HOST, out=salida.append)

    assert rc == script.EXIT_OK
    assert sesion.commits == 1
    # Se llamó UNA vez, SÓLO con el alumno del correo (a nadie más).
    assert _asignar_espia == [alumno]
    assert any("REYES234" in linea for linea in salida)
    assert any("APLICADO" in linea for linea in salida)


def test_e_aplica_al_alumno_del_correo_y_no_elige_otro(_asignar_espia):
    """El doble devuelve sólo al que coincide con el correo (simula el WHERE)."""
    alumno = _usuario(id_=55)
    sesion = _SesionFalsa(usuarios=[alumno])

    rc = script.ejecutar(sesion, correo=CORREO, aplicar=True,
                         confirmar_host=HOST, host=HOST, out=lambda *_: None)

    assert rc == script.EXIT_OK
    assert _asignar_espia == [alumno]


# ── (f) APLICAR con host incorrecto o ausente: aborta sin escribir ─────────────
@pytest.mark.parametrize("confirmar", ["otro-host.neon.tech", ""])
def test_f_aplicar_con_host_incorrecto_aborta_sin_escribir(_asignar_espia, confirmar):
    sesion = _SesionFalsa(usuarios=[_usuario()])
    salida = []

    rc = script.ejecutar(sesion, correo=CORREO, aplicar=True,
                         confirmar_host=confirmar, host=HOST, out=salida.append)

    assert rc == script.EXIT_CONFIG
    assert _asignar_espia == []
    assert sesion.commits == 0 and sesion.agregados == []
    assert any("ABORTADO" in linea for linea in salida)


# ── (g) correo inexistente / admin-coach / ya con código: no escribe y avisa ───
def test_g_correo_inexistente_no_escribe(_asignar_espia):
    sesion = _SesionFalsa(usuarios=[])

    rc = script.ejecutar(sesion, correo=CORREO, aplicar=True,
                         confirmar_host=HOST, host=HOST, out=lambda *_: None)

    assert rc == script.EXIT_DATOS
    assert _asignar_espia == []
    assert sesion.commits == 0 and sesion.agregados == []


def test_g_correo_de_admin_o_coach_no_escribe(_asignar_espia):
    sesion = _SesionFalsa(usuarios=[_usuario(rol=RolUsuario.coach)])
    salida = []

    rc = script.ejecutar(sesion, correo=CORREO, aplicar=True,
                         confirmar_host=HOST, host=HOST, out=salida.append)

    assert rc == script.EXIT_DATOS
    assert _asignar_espia == []
    assert sesion.commits == 0 and sesion.agregados == []
    assert any("NO es de un alumno" in linea for linea in salida)


def test_g_alumno_que_ya_tiene_codigo_no_escribe(_asignar_espia):
    alumno = _usuario(id_=55)
    sesion = _SesionFalsa(usuarios=[alumno], codigos=[_codigo(55, "EXISTE234")])
    salida = []

    rc = script.ejecutar(sesion, correo=CORREO, aplicar=True,
                         confirmar_host=HOST, host=HOST, out=salida.append)

    assert rc == script.EXIT_OK
    assert _asignar_espia == []
    assert sesion.commits == 0 and sesion.agregados == []
    assert any("EXISTE234" in linea for linea in salida)


def test_g_varios_alumnos_aborta_sin_escribir(_asignar_espia):
    sesion = _SesionFalsa(usuarios=[_usuario(id_=1), _usuario(id_=2)])

    rc = script.ejecutar(sesion, correo=CORREO, aplicar=True,
                         confirmar_host=HOST, host=HOST, out=lambda *_: None)

    assert rc == script.EXIT_DATOS
    assert _asignar_espia == []
    assert sesion.commits == 0 and sesion.agregados == []