"""Contenido guardado en notificaciones_enviadas (asunto + cuerpo HTML) — unit, sin BD ni red.

Qué fija este archivo
---------------------
  A. `normalizar_contenido_guardado`: asunto en una sola línea y recortado a 500,
     cuerpo HTML tal cual (no-texto/vacío → None), nunca lanza.
  B. `_enviar` guarda el contenido en `_registrar_envio` cuando `registrar=True`
     (también con `EMAIL_MODO=noop`) y deja `ULTIMO_ASUNTO`/`ULTIMO_HTML` para los
     flujos con `registrar=False`.
  C. `guardar_contenido` actualiza la fila YA reclamada (UPDATE + commit) con el
     contenido normalizado; sin contenido o sin id no toca la BD.
  D. `ultimos_envios_invitacion`: una consulta en lote con los tipos manuales y
     `estado='enviado'`; devuelve `{alumno_id: isoformat}`.
  E. `GET /notificaciones-enviadas/{id}/contenido`: sólo admin, tenant del token,
     404 para otro box, `contenido_disponible=False` en filas viejas (NULL).
  F. `GET .../invitacion/vista-previa` es sólo admin y reutiliza el mismo armado del
     envío (`preview_invitacion_prueba`, que sigue admitiendo coach).
  G. Migración 104: revision id <= 32 caracteres, cuelga de 103 y agrega las dos
     columnas nullable al modelo.
  H. Regla de seguridad: cada tipo de `TIPOS_SIN_CONTENIDO` guarda asunto y deja
     `cuerpo_html` en NULL en `_enviar`, `_registrar_envio` y `guardar_contenido`
     (flujos `registrar=False`); un tipo normal guarda ambos.
  I. El endpoint `/contenido` nunca devuelve cuerpo de un tipo sensible aunque la
     fila lo tenga: `contenido_disponible=False` y `motivo="sensible"`.

Correr (aislado, desde backend):
    ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest tests/test_notificaciones_contenido_unit.py -q --noconftest
"""
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.models.notificacion_enviada import NotificacionEnviada  # noqa: E402
from app.services import alertas_email_service as alertas  # noqa: E402
from app.services import email_service  # noqa: E402

RAIZ = BACKEND.parent


# ── A. Normalización del contenido ────────────────────────────────────────────
def test_a1_asunto_se_colapsa_en_una_linea_y_se_recorta():
    asunto, html = email_service.normalizar_contenido_guardado(
        "  Hola\n\n  Camila\t hoy  ", "<p>hola</p>")
    assert asunto == "Hola Camila hoy"
    assert html == "<p>hola</p>"


def test_a2_asunto_largo_se_recorta_a_500():
    asunto, _ = email_service.normalizar_contenido_guardado("x" * 900, "<p>x</p>")
    assert len(asunto) == email_service.MAX_ASUNTO_GUARDADO == 500


@pytest.mark.parametrize("asunto", [None, "", "   ", "\n\t"])
def test_a3_asunto_vacio_queda_en_none(asunto):
    assert email_service.normalizar_contenido_guardado(asunto, "<p>x</p>")[0] is None


@pytest.mark.parametrize("html", [None, "", "   ", 123, {"a": 1}, ["x"]])
def test_a4_cuerpo_html_que_no_es_texto_queda_en_none(html):
    assert email_service.normalizar_contenido_guardado("Asunto", html)[1] is None


def test_a5_el_cuerpo_html_se_guarda_tal_cual():
    crudo = "<html><body><p>Hola Camila</p></body></html>"
    assert email_service.normalizar_contenido_guardado("Asunto", crudo)[1] == crudo


def test_a6_normalizar_nunca_lanza():
    class _Raro:
        def __str__(self):
            raise RuntimeError("no se puede convertir")
    assert email_service.normalizar_contenido_guardado(_Raro(), "<p>x</p>") == (
        None, "<p>x</p>")


# ── B. `_enviar` (registrar=True / False) y `_registrar_envio` ───────────────
def test_b1_registrar_envio_guarda_asunto_y_cuerpo(monkeypatch):
    capturado = {}

    class _SesionFalsa:
        def add(self, reg):
            capturado["reg"] = reg
            reg.id = 77
        def commit(self):
            pass
        def close(self):
            pass

    monkeypatch.setattr("app.db.database.SessionLocal", lambda: _SesionFalsa())
    ident = email_service._registrar_envio(
        None, "prueba_clase_manual", "simulado", "detalle",
        destinatario_correo="camila@example.com",
        asunto=" Asunto\n con  saltos ", cuerpo_html="<p>Hola</p>")
    reg = capturado["reg"]
    assert ident == 77 and email_service.ULTIMO_ENVIO_ID == 77
    assert reg.asunto == "Asunto con saltos"
    assert reg.cuerpo_html == "<p>Hola</p>"
    assert reg.tenant_id is None and reg.destinatario_correo == "camila@example.com"


@pytest.mark.parametrize("registrar", [True, False])
def test_b2_enviar_modo_noop_guarda_contenido_y_ultimo(monkeypatch, registrar):
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setattr(email_service.settings, "EMAIL_MODO", email_service.MODO_NOOP)
    llamadas = []

    def _registrar(*args, **kwargs):
        llamadas.append((args, kwargs))
        return 1

    monkeypatch.setattr(email_service, "_registrar_envio", _registrar)

    ok = email_service.send_clase_prueba(
        "Camila", "camila@example.com", 2, registrar=registrar)

    assert ok is True
    assert email_service.ULTIMO_ASUNTO
    assert "Camila" in email_service.ULTIMO_HTML
    if registrar:
        assert len(llamadas) == 1
        assert llamadas[0][1]["asunto"] == email_service.ULTIMO_ASUNTO
        assert llamadas[0][1]["cuerpo_html"] == email_service.ULTIMO_HTML
    else:
        assert llamadas == [], "con registrar=False la fila la reclama el endpoint"


def test_b3_cada_envio_reemplaza_el_contenido_anterior(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setattr(email_service.settings, "EMAIL_MODO", email_service.MODO_NOOP)
    monkeypatch.setattr(email_service, "_registrar_envio", lambda *a, **k: 1)
    email_service.ULTIMO_ASUNTO = "viejo"
    email_service.ULTIMO_HTML = "<p>viejo</p>"

    assert email_service._enviar(
        "camila@example.com", "Nuevo asunto", "<p>nuevo</p>", registrar=False) is True

    assert email_service.ULTIMO_ASUNTO == "Nuevo asunto"
    assert email_service.ULTIMO_HTML == "<p>nuevo</p>"


# ── C. `guardar_contenido` (flujos con registrar=False) ──────────────────────
class _DbGuarda:
    def __init__(self, falla=False):
        self.falla = falla
        self.ejecutados = []
        self.commits = 0
        self.rollbacks = 0

    def execute(self, sql, params=None):
        if self.falla:
            raise RuntimeError("boom")
        self.ejecutados.append((str(sql), params))

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


def test_c1_guardar_contenido_actualiza_la_fila_reclamada():
    db = _DbGuarda()
    ok = alertas.guardar_contenido(
        db, 15, " Asunto\n raro ", "<p>hola</p>")
    assert ok is True
    assert db.commits == 1
    sql, params = db.ejecutados[0]
    assert "UPDATE notificaciones_enviadas" in sql
    assert "asunto = :asunto" in sql and "cuerpo_html = :html" in sql
    assert params == {"asunto": "Asunto raro", "html": "<p>hola</p>", "id": 15}


@pytest.mark.parametrize("envio_id, asunto, html", [
    (None, "Asunto", "<p>x</p>"),
    (0, "Asunto", "<p>x</p>"),
    (15, None, None),
    (15, "  ", ""),
])
def test_c2_guardar_contenido_sin_id_o_sin_contenido_no_toca_la_bd(envio_id, asunto, html):
    db = _DbGuarda()
    assert alertas.guardar_contenido(db, envio_id, asunto, html) is False
    assert db.ejecutados == []


def test_c3_guardar_contenido_es_best_effort_si_la_bd_falla():
    db = _DbGuarda(falla=True)
    assert alertas.guardar_contenido(db, 15, "Asunto", "<p>x</p>") is False
    assert db.rollbacks == 1


def test_c4_guardar_contenido_ultimo_usa_lo_que_dejo_enviar(monkeypatch):
    db = _DbGuarda()
    monkeypatch.setattr(email_service, "ULTIMO_ASUNTO", "Asunto enviado")
    monkeypatch.setattr(email_service, "ULTIMO_HTML", "<p>enviado</p>")
    assert alertas._guardar_contenido_ultimo(db, 9) is True
    assert db.ejecutados[0][1] == {"asunto": "Asunto enviado",
                                   "html": "<p>enviado</p>", "id": 9}


# ── D. último envío de invitación por alumno (en lote) ───────────────────────
class _QueryLote:
    def __init__(self, filas):
        self.filas = filas
        self.filtros = []
        self.grupos = []

    def filter(self, *expr):
        self.filtros.extend(expr)
        return self

    def group_by(self, *expr):
        self.grupos.extend(expr)
        return self

    def all(self):
        return list(self.filas)


class _DbCampana:
    def __init__(self, filas):
        self.q = _QueryLote(filas)

    def query(self, *args):
        return self.q


def test_d1_ultimos_envios_invitacion_una_consulta_con_tipos_manuales():
    momento = datetime(2026, 12, 18, 15, 30, tzinfo=timezone.utc)
    db = _DbCampana([(7, momento), (8, None)])
    res = alertas.ultimos_envios_invitacion(db, [7, 8, 9])
    assert res == {7: momento.isoformat()}
    assert len(db.q.grupos) == 1
    sql = " && ".join(str(f.compile(
        dialect=sqlalchemy.dialects.postgresql.dialect(),
        compile_kwargs={"literal_binds": True})) for f in db.q.filtros)
    assert "notificaciones_enviadas.estado = 'enviado'" in sql
    assert "prueba_clase_manual" in sql and "prueba_plan_manual" in sql
    assert "IN (7, 8, 9)" in sql


@pytest.mark.parametrize("ids", [[], None])
def test_d2_sin_ids_no_consulta(ids):
    class _DbProhibida:
        def query(self, *a):
            raise AssertionError("no debía consultar")
    assert alertas.ultimos_envios_invitacion(_DbProhibida(), ids) == {}


# ── E. GET /notificaciones-enviadas/{id}/contenido ───────────────────────────
from fastapi import HTTPException  # noqa: E402

from app.api.v1.notificaciones_enviadas import obtener_contenido_notificacion  # noqa: E402

ADMIN = {"usuario_id": 1001, "tenant_id": 1, "rol": "administrador"}


class _QueryFila:
    def __init__(self, resultado):
        self.resultado = resultado
        self.filtros = []

    def filter(self, *expr):
        self.filtros.extend(expr)
        return self

    def first(self):
        return self.resultado


class _DbFilas:
    def __init__(self, resultados):
        self.resultados = list(resultados)
        self.queries = []

    def query(self, *args):
        q = _QueryFila(self.resultados.pop(0) if self.resultados else None)
        self.queries.append(q)
        return q


def _reg(**extra):
    base = dict(
        id=5, tipo="prueba_clase_manual", estado="enviado",
        fecha_envio=datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc),
        destinatario_correo="camila@example.com", destinatario_nombre=None,
        destinatario_rol=None, alumno_id=7, tenant_id=1,
        asunto="Tu clase de prueba sigue disponible",
        cuerpo_html="<p>Hola Camila</p>", detalle_error=None,
    )
    base.update(extra)
    return SimpleNamespace(**base)


def _alumno(id=7, tenant=1, nombre="Camila", correo="camila@example.com"):
    return SimpleNamespace(id=id, tenant_id=tenant, nombre=nombre, correo=correo)


def test_e1_contenido_devuelve_asunto_cuerpo_y_destinatario():
    db = _DbFilas([_reg(), _alumno()])
    body = obtener_contenido_notificacion(notif_id=5, db=db, current_user=ADMIN)
    assert body["contenido_disponible"] is True
    assert body["asunto"] == "Tu clase de prueba sigue disponible"
    assert body["cuerpo_html"] == "<p>Hola Camila</p>"
    assert body["destinatario"] == "camila@example.com"
    assert body["destinatario_nombre"] == "Camila"
    assert body["tipo"] == "prueba_clase_manual"


def test_e2_fila_anterior_sin_contenido_avisa_no_disponible():
    db = _DbFilas([_reg(asunto=None, cuerpo_html=None), _alumno()])
    body = obtener_contenido_notificacion(notif_id=5, db=db, current_user=ADMIN)
    assert body["contenido_disponible"] is False
    assert body["asunto"] is None and body["cuerpo_html"] is None


def test_e3_tenant_aislado_responde_404_sin_revelar():
    db = _DbFilas([None])
    with pytest.raises(HTTPException) as exc:
        obtener_contenido_notificacion(notif_id=5, db=db,
                                       current_user={"tenant_id": 99, "rol": "administrador"})
    assert exc.value.status_code == 404
    sql = " && ".join(str(f.compile(
        dialect=sqlalchemy.dialects.postgresql.dialect(),
        compile_kwargs={"literal_binds": True})) for f in db.queries[0].filtros)
    assert "notificaciones_enviadas.tenant_id = 99" in sql


def test_e4_alumno_de_otro_tenant_no_se_usa_para_el_destinatario():
    db = _DbFilas([_reg(destinatario_correo="camila@example.com"), None])
    body = obtener_contenido_notificacion(notif_id=5, db=db, current_user=ADMIN)
    assert body["destinatario_nombre"] == "camila@example.com"


# ── F. Endpoint vista-previa: solo admin y reusa el armado real ──────────────
def _bloque(fuente: str, desde: str, hasta: str) -> str:
    inicio = fuente.index(desde)
    final = fuente.find(hasta, inicio)
    return fuente[inicio:] if final == -1 else fuente[inicio:final]


def test_f1_vista_previa_es_solo_admin_y_reutiliza_el_preview():
    fuente = (BACKEND / "app/api/v1/admin.py").read_text(encoding="utf-8")
    nuevo = _bloque(fuente, "def vista_previa_invitacion_prueba", "\n@router.")
    assert "get_current_admin" in nuevo
    assert "get_current_coach" not in nuevo
    assert "preview_invitacion_prueba(" in nuevo
    assert "/invitacion/vista-previa" in fuente
    # El preview original del panel móvil sigue admitiendo coach (no se tocó).
    viejo = _bloque(fuente, "def preview_invitacion_prueba", "\n@router.")
    assert "get_current_coach" in viejo and "get_current_admin" not in viejo


def test_f2_el_envio_manual_guarda_el_contenido_de_la_fila_reclamada():
    fuente = (BACKEND / "app/api/v1/admin.py").read_text(encoding="utf-8")
    enviar = _bloque(fuente, "def enviar_invitacion_prueba", "\n@router.")
    assert "guardar_contenido(db, envio_id, email_service.ULTIMO_ASUNTO" in enviar


# ── G. Migración 104 y modelo ────────────────────────────────────────────────
def test_g1_migracion_104_cuelga_de_103_y_trae_las_dos_columnas():
    ruta = BACKEND / "alembic/versions/104_notificacion_contenido.py"
    fuente = ruta.read_text(encoding="utf-8")
    assert 'revision: str = "104_notificacion_contenido"' in fuente
    assert len("104_notificacion_contenido") <= 32
    assert 'down_revision: Union[str, None] = "103_planes_disciplina"' in fuente
    assert "ADD COLUMN IF NOT EXISTS asunto VARCHAR(500) NULL" in fuente
    assert "ADD COLUMN IF NOT EXISTS cuerpo_html TEXT NULL" in fuente


def test_g2_el_modelo_tiene_las_columnas_nullable():
    cols = NotificacionEnviada.__table__.columns
    assert cols["asunto"].nullable is True
    assert cols["cuerpo_html"].nullable is True
    assert cols["asunto"].type.length == 500


@pytest.mark.parametrize("tipo", [
    "reset_password", "activacion", "credenciales_coach",
    "migracion_activacion", "invitacion_referido",
])
def test_h6_enviar_registrar_true_sensible_no_entrega_html(monkeypatch, tipo):
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setattr(email_service.settings, "EMAIL_MODO", email_service.MODO_NOOP)
    capturado = {}

    def _registrar(*args, **kwargs):
        capturado["args"] = args
        capturado["kwargs"] = kwargs
        return 1

    monkeypatch.setattr(email_service, "_registrar_envio", _registrar)
    ok = email_service._enviar(
        "alguien@example.com", "Asunto", "<p>token=SECRETO</p>", None, tipo=tipo)
    assert ok is True
    assert capturado["kwargs"]["asunto"] == "Asunto"
    assert capturado["kwargs"]["cuerpo_html"] is None
    assert email_service.ULTIMO_TIPO == tipo
    assert email_service.ULTIMO_ASUNTO == "Asunto"
    assert email_service.ULTIMO_HTML is None


def test_h7_enviar_registrar_true_normal_si_entrega_html(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setattr(email_service.settings, "EMAIL_MODO", email_service.MODO_NOOP)
    capturado = {}

    def _registrar(*args, **kwargs):
        capturado["kwargs"] = kwargs
        return 1

    monkeypatch.setattr(email_service, "_registrar_envio", _registrar)
    ok = email_service._enviar(
        "alguien@example.com", "Asunto normal", "<p>Hola</p>", None,
        tipo="prueba_clase_manual")
    assert ok is True
    assert capturado["kwargs"]["cuerpo_html"] == "<p>Hola</p>"
    assert email_service.ULTIMO_HTML == "<p>Hola</p>"


# ── H. Regla de seguridad: los tipos sensibles guardan SOLO el asunto ─────────
def test_h1_constante_es_frozenset_y_cubre_los_tipos_sensibles():
    assert isinstance(email_service.TIPOS_SIN_CONTENIDO, frozenset)
    esperados = {
        # Valores reales que usa hoy el código.
        "reset_password", "bienvenida", "activacion", "bienvenida_activacion",
        "credenciales_coach", "solicitud_prueba_clase", "migracion_activacion",
        "invitacion_referido", "invitacion_externa_manual",
        # Aliases pedidos por la regla (nombres que no existen como tipo hoy).
        "migracion_boxmagic", "invitacion_externa", "invitacion_alumno",
    }
    assert esperados <= email_service.TIPOS_SIN_CONTENIDO
    assert "prueba_clase_manual" not in email_service.TIPOS_SIN_CONTENIDO
    assert "vencimiento" not in email_service.TIPOS_SIN_CONTENIDO


@pytest.mark.parametrize("tipo", sorted(email_service.TIPOS_SIN_CONTENIDO))
def test_h2_tipo_sensible_guarda_asunto_y_cuerpo_null(tipo):
    asunto, html = email_service.contenido_para_guardar(
        tipo, "  Asunto\n con  saltos ", "<p>token=SECRETO</p>")
    assert asunto == "Asunto con saltos"
    assert html is None, f"{tipo} no puede guardar cuerpo_html"


@pytest.mark.parametrize("tipo", ["prueba_clase_manual", "vencimiento", "", None])
def test_h3_tipo_normal_guarda_asunto_y_cuerpo(tipo):
    assert email_service.contenido_para_guardar(
        tipo, " Asunto ", "<p>hola</p>") == ("Asunto", "<p>hola</p>")


class _SesionFalsaRegistro:
    def __init__(self, capturado):
        self.capturado = capturado

    def add(self, reg):
        self.capturado["reg"] = reg
        reg.id = 77

    def commit(self):
        pass

    def close(self):
        pass


@pytest.mark.parametrize("tipo", sorted(email_service.TIPOS_SIN_CONTENIDO))
def test_h4_registrar_envio_sensible_deja_cuerpo_html_null(monkeypatch, tipo):
    capturado = {}
    monkeypatch.setattr(
        "app.db.database.SessionLocal",
        lambda: _SesionFalsaRegistro(capturado))
    ident = email_service._registrar_envio(
        None, tipo, "simulado", None,
        destinatario_correo="camila@example.com",
        asunto="Asunto sano", cuerpo_html="<p>token=SECRETO</p>")
    assert ident == 77
    reg = capturado["reg"]
    assert reg.asunto == "Asunto sano"
    assert reg.cuerpo_html is None


def test_h5_registrar_envio_normal_si_guarda_cuerpo(monkeypatch):
    capturado = {}
    monkeypatch.setattr(
        "app.db.database.SessionLocal",
        lambda: _SesionFalsaRegistro(capturado))
    email_service._registrar_envio(
        None, "prueba_clase_manual", "simulado", None,
        destinatario_correo="camila@example.com",
        asunto="Asunto normal", cuerpo_html="<p>Hola</p>")
    reg = capturado["reg"]
    assert reg.asunto == "Asunto normal"
    assert reg.cuerpo_html == "<p>Hola</p>"


# ── I. Flujos registrar=False: guardar_contenido aplica la misma regla ────────
def test_i1_guardar_contenido_sensible_deja_html_null():
    db = _DbGuarda()
    ok = alertas.guardar_contenido(
        db, 20, "Restablece tu contraseña", "<p>token=SECRETO</p>",
        tipo="reset_password")
    assert ok is True
    assert db.ejecutados[0][1] == {
        "asunto": "Restablece tu contraseña", "html": None, "id": 20}


def test_i2_guardar_contenido_usa_ultimo_tipo_si_no_se_pasa(monkeypatch):
    db = _DbGuarda()
    monkeypatch.setattr(email_service, "ULTIMO_TIPO", "credenciales_coach")
    assert alertas.guardar_contenido(db, 21, "Credenciales coach", "<p>clave</p>") is True
    assert db.ejecutados[0][1] == {
        "asunto": "Credenciales coach", "html": None, "id": 21}


def test_i3_guardar_contenido_ultimo_aplica_el_tipo_sensible(monkeypatch):
    db = _DbGuarda()
    monkeypatch.setattr(email_service, "ULTIMO_TIPO", "activacion")
    monkeypatch.setattr(email_service, "ULTIMO_ASUNTO", "Tu cuenta está activa")
    # Aunque alguien deje HTML crudo en ULTIMO_HTML, la regla lo deja en NULL.
    monkeypatch.setattr(email_service, "ULTIMO_HTML", "<p>clave provisional</p>")
    assert alertas._guardar_contenido_ultimo(db, 9) is True
    assert db.ejecutados[0][1] == {
        "asunto": "Tu cuenta está activa", "html": None, "id": 9}


def test_i4_guardar_contenido_ultimo_normal_si_guarda_html(monkeypatch):
    db = _DbGuarda()
    monkeypatch.setattr(email_service, "ULTIMO_TIPO", "prueba_clase_manual")
    monkeypatch.setattr(email_service, "ULTIMO_ASUNTO", "Clase de prueba")
    monkeypatch.setattr(email_service, "ULTIMO_HTML", "<p>hola</p>")
    assert alertas._guardar_contenido_ultimo(db, 10) is True
    assert db.ejecutados[0][1] == {
        "asunto": "Clase de prueba", "html": "<p>hola</p>", "id": 10}


def test_i5_los_flujos_registrar_false_pasan_el_tipo():
    admin_src = (BACKEND / "app/api/v1/admin.py").read_text(encoding="utf-8")
    enviar = _bloque(admin_src, "def enviar_invitacion_prueba", "\n@router.")
    assert "guardar_contenido(db, envio_id, email_service.ULTIMO_ASUNTO" in enviar
    assert "tipo=tipo" in enviar

    pedidos_src = (BACKEND / "app/api/v1/pedidos.py").read_text(encoding="utf-8")
    aviso = _bloque(pedidos_src, "def enviar_aviso_retiro", "\n@router.")
    assert "guardar_contenido(db, envio_id, email_service.ULTIMO_ASUNTO" in aviso
    assert "tipo=AVISO_RETIRO_TIPO" in aviso

    alertas_src = (BACKEND / "app/services/alertas_email_service.py").read_text(
        encoding="utf-8")
    ultimo = _bloque(alertas_src, "def _guardar_contenido_ultimo", "\n\ndef ")
    assert "tipo=email_service.ULTIMO_TIPO" in ultimo


# ── J. Endpoint /contenido: nunca devuelve cuerpo de un tipo sensible ────────
@pytest.mark.parametrize("tipo", [
    "reset_password", "activacion", "credenciales_coach",
    "solicitud_prueba_clase", "migracion_activacion", "invitacion_referido",
    "invitacion_externa_manual",
])
def test_j1_endpoint_no_devuelve_cuerpo_de_tipo_sensible(tipo):
    reg = _reg(tipo=tipo, asunto="Asunto del correo sensible",
               cuerpo_html="<p>token=SECRETO-FILA</p>")
    db = _DbFilas([reg, _alumno()])
    body = obtener_contenido_notificacion(notif_id=5, db=db, current_user=ADMIN)
    assert body["contenido_disponible"] is False
    assert body["motivo"] == "sensible"
    assert body["cuerpo_html"] is None
    assert body["asunto"] == "Asunto del correo sensible"
    assert "SECRETO-FILA" not in str(body)


def test_j2_endpoint_tipo_normal_con_contenido_no_es_sensible():
    db = _DbFilas([_reg(), _alumno()])
    body = obtener_contenido_notificacion(notif_id=5, db=db, current_user=ADMIN)
    assert body["contenido_disponible"] is True
    assert body["motivo"] is None
    assert body["cuerpo_html"] == "<p>Hola Camila</p>"


def test_j3_endpoint_fila_legacy_sin_contenido_no_es_sensible():
    db = _DbFilas([_reg(asunto=None, cuerpo_html=None), _alumno()])
    body = obtener_contenido_notificacion(notif_id=5, db=db, current_user=ADMIN)
    assert body["contenido_disponible"] is False
    assert body["motivo"] == "sin_contenido"


