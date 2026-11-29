"""Correos de renovación NO se envían a alumnos con un plan en cola (Bug 1).

Un alumno que YA pagó su próximo plan (`SolicitudPlan` en `en_cola`) no debe
recibir el recordatorio de renovación: su plan siguiente se activa solo. Las
alertas `enviar_alertas_renovacion` (vence en 3 días), `enviar_alertas_urgencia`
(vence hoy) y `enviar_alertas_sin_creditos` (0 créditos) excluyen en el SQL a los
alumnos con plan en cola, con la MISMA regla que el banner del Dashboard del
alumno (`frontend/src/utils/bannerPlan.js`).

El correo de ÚLTIMO CRÉDITO es la excepción a propósito: SÍ se manda (le queda 1
clase), pero hablando de SU PLAN —nombre, fecha de contratación y vencimiento— y,
si hay un plan en cola, diciendo cuándo se activa. Ya no se habla de "días del mes
calendario": el crédito se pierde cuando vence el plan.

Sin BD ni correos reales:
    py -3.12 -m pytest tests/test_alertas_plan_en_cola.py -q --noconftest
"""
import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import pytest  # noqa: E402

import app.services.alertas_email_service as alertas  # noqa: E402
import app.services.email_service as email_service  # noqa: E402
from app.utils.santiago import SANTIAGO  # noqa: E402


class _Res:
    def __init__(self, row=None, rows=None, escalar=None):
        self._row, self._rows, self._escalar = row, rows, escalar

    def first(self):
        return self._row

    def fetchall(self):
        return self._rows or []

    def scalar(self):
        return self._escalar


class FakeDB:
    """Sesión de mentira: captura el SQL y devuelve las filas que le digas.

    El SELECT principal (el que filtra candidatos) devuelve `rows`; las consultas
    de dedupe/claim devuelven "no enviado / reclamado" para que el flujo llegue a
    `send_*`.
    """

    def __init__(self, rows=()):
        self.rows = list(rows)
        self.sql = []
        self._next = 100

    def execute(self, clause, params=None):
        sql = " ".join(str(clause).split()).lower()
        self.sql.append(sql)
        if sql.startswith("select 1"):
            return _Res(row=None)            # `_ya_enviado`: nunca enviado antes
        if sql.startswith("insert into notificaciones_enviadas"):
            self._next += 1
            return _Res(escalar=self._next)  # `_reclamar_envio`: reclamado OK
        return _Res(rows=self.rows)          # SELECT principal del job

    def commit(self):
        pass


def test_fragmento_sql_excluye_alumnos_con_plan_en_cola():
    frag = alertas._sql_sin_plan_en_cola()
    assert "NOT EXISTS" in frag
    assert "solicitudes_planes" in frag
    assert "estado = 'en_cola'" in frag
    assert "sp.alumno_id = u.id" in frag


@pytest.mark.parametrize("funcion",
                         ["enviar_alertas_renovacion", "enviar_alertas_urgencia",
                          "enviar_alertas_sin_creditos"])
def test_alertas_de_renovacion_excluyen_plan_en_cola(funcion):
    db = FakeDB(rows=[])
    getattr(alertas, funcion)(db, tenant_id=1)
    sql = db.sql[0]  # el SELECT principal del job
    assert "not exists" in sql
    assert "solicitudes_planes" in sql
    assert "estado = 'en_cola'" in sql


def test_renovacion_sin_plan_en_cola_sigue_enviando(monkeypatch):
    """Con un candidato (la BD ya descartó a los que tienen plan en cola) el
    recordatorio de renovación se envía igual que antes."""
    fila = SimpleNamespace(id=1, nombre="Ana", correo="ana@x.cl",
                           fecha_expiracion=date(2026, 10, 4))
    db = FakeDB(rows=[fila])
    llamadas = []
    monkeypatch.setattr(email_service, "send_renovacion_plan",
                        lambda *a, **k: llamadas.append(k) or True)

    res = alertas.enviar_alertas_renovacion(db, tenant_id=1)

    assert res["enviados"] == 1
    assert llamadas and llamadas[0]["registrar"] is False
    # y la selección sigue excluyendo a los que están en cola
    assert "not exists" in db.sql[0]


# ══════════════════════════════════════════════════════════════════════════════
# Último crédito: el correo habla del PLAN (nombre + fechas), no del mes
# ══════════════════════════════════════════════════════════════════════════════
def _fila_ultimo_credito(plan_en_cola_nombre=None, **extra):
    datos = dict(
        id=1, nombre="Ana", correo="ana@x.cl", creditos_disponibles=1,
        plan_nombre="Plan Full",
        fecha_inicio=datetime(2026, 10, 11, 12, 0, tzinfo=SANTIAGO),
        fecha_expiracion=datetime(2026, 11, 9, 23, 59, 59, tzinfo=SANTIAGO),
        plan_en_cola_nombre=plan_en_cola_nombre)
    datos.update(extra)
    return SimpleNamespace(**datos)


def _capturar_html(monkeypatch):
    capturado = {}

    def _enviar_falso(correo, asunto, html, *a, **k):
        capturado["html"] = html
        capturado["correo"] = correo
        return True

    monkeypatch.setattr(email_service, "_enviar", _enviar_falso)
    return capturado


def test_ultimo_credito_incluye_plan_y_fechas_sin_bloque_de_cola(monkeypatch):
    """Sin plan en cola: nombre del plan + fechas, y NADA de "está en cola"."""
    capturado = _capturar_html(monkeypatch)

    ok = email_service.send_alerta_ultimo_credito(
        "Ana", "ana@x.cl", plan_nombre="Plan Full",
        fecha_contratacion="11 de octubre de 2026",
        fecha_vencimiento="9 de noviembre de 2026", registrar=False)

    assert ok is True
    html = capturado["html"]
    assert "Plan Full" in html
    assert "11 de octubre de 2026" in html
    assert "9 de noviembre de 2026" in html
    assert "en cola" not in html


def test_ultimo_credito_agrega_bloque_de_plan_en_cola(monkeypatch):
    capturado = _capturar_html(monkeypatch)

    email_service.send_alerta_ultimo_credito(
        "Ana", "ana@x.cl", plan_nombre="Plan Full",
        fecha_contratacion="11 de octubre de 2026",
        fecha_vencimiento="9 de noviembre de 2026",
        plan_en_cola="Plan Trimestral", registrar=False)

    html = capturado["html"]
    assert "Plan Trimestral" in html
    assert "está en cola" in html
    assert "al día siguiente de que se acaben las clases" in html


def test_ultimo_credito_escapa_los_datos_del_plan(monkeypatch):
    capturado = _capturar_html(monkeypatch)

    email_service.send_alerta_ultimo_credito(
        "Ana", "ana@x.cl", plan_nombre="Plan <VIP> & co",
        fecha_contratacion="11 de octubre de 2026",
        fecha_vencimiento="9 de noviembre de 2026",
        plan_en_cola="<Trimestral>", registrar=False)

    html = capturado["html"]
    assert "Plan &lt;VIP&gt; &amp; co" in html
    assert "&lt;Trimestral&gt;" in html
    assert "<VIP>" not in html


def test_ultimo_credito_consulta_plan_fechas_y_cola():
    """El SELECT trae el JOIN del plan y la cola: sin ellos el correo no puede hablar del plan."""
    db = FakeDB(rows=[_fila_ultimo_credito()])
    alertas.enviar_alertas_ultimo_credito(db, tenant_id=1)

    sql = db.sql[0]
    assert "join planes p on p.id = s.plan_id" in sql
    assert "s.fecha_inicio" in sql and "s.fecha_expiracion" in sql
    assert "plan_en_cola_nombre" in sql
    assert "solicitudes_planes" in sql


@pytest.mark.parametrize("plan_en_cola_nombre", ["Plan Trimestral", None])
def test_job_ultimo_credito_pasa_los_datos_del_plan(monkeypatch, plan_en_cola_nombre):
    """El job formatea las fechas (día chileno) y pasa el plan en cola SÓLO si existe."""
    db = FakeDB(rows=[_fila_ultimo_credito(plan_en_cola_nombre)])
    llamadas = []
    monkeypatch.setattr(email_service, "send_alerta_ultimo_credito",
                        lambda *a, **k: llamadas.append((a, k)) or True)

    res = alertas.enviar_alertas_ultimo_credito(db, tenant_id=1)

    assert res["enviados"] == 1
    args, kwargs = llamadas[0]
    assert args[0] == "Ana" and args[1] == "ana@x.cl"
    assert kwargs["plan_nombre"] == "Plan Full"
    assert kwargs["fecha_contratacion"] == "11 de octubre de 2026"
    assert kwargs["fecha_vencimiento"] == "9 de noviembre de 2026"
    assert kwargs["plan_en_cola"] == plan_en_cola_nombre
    assert kwargs["registrar"] is False
