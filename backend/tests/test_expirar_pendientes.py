"""Expiración de pagos online no cobrados (`services/pagos.expirar_pendientes`).

Tests AISLADOS (sin red y sin base de datos): la regla del umbral y los guardas
de estado, no la consulta real.

  * `pago_vencido` es una función PURA: un pago REAL de membresía
    (`pendiente`/`en_proceso`) vence JUSTO a los 30 min; un intento `iniciado`
    (sin ningún aviso de MP) vence a los 10 min (`MINUTOS_LINK_MP`, lo que dura
    el link de Mercado Pago). Son DOS umbrales separados.
  * El Bazar conserva 30 min; una intención abandonada no puede bloquear al
    alumno (10 min) ni el stock del Bazar queda tomado más de 30 min.
  * `expirar_pendientes` mira pagos abiertos (`iniciado`/`pendiente`/`en_proceso`):
    un pago `aprobado` no entra a la lista, así que no expira. `iniciado` es el
    checkout que nunca tuvo ningún aviso de MP: se cierra por housekeeping.
  * La solicitud pasa a `expirada` si seguía `iniciado` o `pending`; una ya
    `rejected` no se toca. El comentario es distinto: 10 min para el intento y
    30 min para el pago real.
  * Un pago aprobado DESPUÉS de expirar avisa a los admins (no se pierde plata).

Correr (aislado):
    cd backend && py -3.12 -m pytest tests/test_expirar_pendientes.py -q --noconftest
"""
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.models.notificacion import Notificacion  # noqa: E402
from app.models.notificacion_enviada import NotificacionEnviada  # noqa: E402
from app.models.pago import Pago  # noqa: E402
from app.models.plan import Plan  # noqa: E402
from app.models.solicitud_plan import SolicitudPlan  # noqa: E402
from app.models.usuario import Usuario  # noqa: E402
from app.services import email_service  # noqa: E402
from app.services import pagos as servicio_pagos  # noqa: E402

AHORA = datetime(2026, 1, 10, 12, 0, 0)


def _pago(concepto="membresia", estado="pendiente", creado=AHORA,
          referencia_id=10, tenant_id=1, pago_id=1,
          referencia_tipo="solicitud_plan", external_reference="uuid-de-prueba"):
    """Pago de mentira con los campos que `expirar_pendientes` mira hoy.

    `referencia_tipo='solicitud_plan'` es el valor REAL de un cobro de plan
    (`services/pagos.crear_pago_membresia`): el cierre de la solicitud exige ese
    filtro (el `referencia_id` es polimórfico). `external_reference` fuera de `ap:`
    es un pago de Checkout Pro (los automáticos NO vencen por tiempo).
    """
    return SimpleNamespace(id=pago_id, concepto=concepto, estado=estado,
                           created_at=creado, referencia_id=referencia_id,
                           tenant_id=tenant_id, monto_clp=50000,
                           referencia_tipo=referencia_tipo,
                           external_reference=external_reference)


def _solicitud(estado="pending", solicitud_id=10, alumno_id=None,
               plan_id=None):
    return SimpleNamespace(id=solicitud_id, estado=estado, comentario_admin=None,
                           alumno_id=alumno_id, plan_id=plan_id)


# ── pago_vencido (puro): dos umbrales de membresía + Bazar ───────────────────
def test_un_pago_real_de_membresia_vence_justo_a_los_30_minutos():
    pago = _pago(estado="pendiente", creado=AHORA - timedelta(minutes=30))
    assert servicio_pagos.pago_vencido(pago, ahora=AHORA) is True


def test_un_pago_real_de_membresia_no_vence_antes_de_los_30_minutos():
    pago = _pago(estado="pendiente", creado=AHORA - timedelta(minutes=29))
    assert servicio_pagos.pago_vencido(pago, ahora=AHORA) is False


def test_un_intento_iniciado_vence_justo_a_los_10_minutos_del_link():
    """El intento `iniciado` vence con el link de Mercado Pago (MINUTOS_LINK_MP)."""
    pago = _pago(estado="iniciado", creado=AHORA - timedelta(minutes=10))
    assert servicio_pagos.pago_vencido(pago, ahora=AHORA) is True


def test_un_intento_iniciado_no_vence_antes_de_los_10_minutos():
    pago = _pago(estado="iniciado", creado=AHORA - timedelta(minutes=9))
    assert servicio_pagos.pago_vencido(pago, ahora=AHORA) is False


def test_membresia_tiene_dos_umbrales_y_el_bazar_conserva_30():
    """El guard/iniciado dura lo que el link (10 min); el pago REAL y el Bazar, 30.

    Este test es el candado para que nadie vuelva a igualar los dos umbrales de
    membresía «porque eran el mismo número».
    """
    assert servicio_pagos.MINUTOS_LINK_MP == 10
    assert servicio_pagos.MINUTOS_GUARD_MEMBRESIA == servicio_pagos.MINUTOS_LINK_MP
    assert servicio_pagos.MINUTOS_MEMBRESIA == 30
    assert servicio_pagos.MINUTOS_BAZAR == 30

    pendiente = _pago(estado="pendiente")
    iniciado = _pago(estado="iniciado")
    bazar = _pago(concepto="bazar", estado="pendiente")
    for pago, limite in ((pendiente, 30), (iniciado, 10), (bazar, 30)):
        vencido = _pago(concepto=pago.concepto, estado=pago.estado,
                        creado=AHORA - timedelta(minutes=limite))
        fresco = _pago(concepto=pago.concepto, estado=pago.estado,
                       creado=AHORA - timedelta(minutes=limite - 1))
        assert servicio_pagos.pago_vencido(vencido, ahora=AHORA) is True, pago
        assert servicio_pagos.pago_vencido(fresco, ahora=AHORA) is False, pago


def test_bazar_vence_a_los_30_minutos():
    vencido = _pago(concepto="bazar", creado=AHORA - timedelta(minutes=30))
    fresco = _pago(concepto="bazar", creado=AHORA - timedelta(minutes=29))
    assert servicio_pagos.pago_vencido(vencido, ahora=AHORA) is True
    assert servicio_pagos.pago_vencido(fresco, ahora=AHORA) is False


def test_sin_fecha_o_concepto_desconocido_no_expira():
    assert servicio_pagos.pago_vencido(_pago(creado=None), ahora=AHORA) is False
    assert servicio_pagos.pago_vencido(
        _pago(concepto="emergencia"), ahora=AHORA) is False


# ── expirar_pendientes (fake DB, camino membresía) ────────────────────────────
class _FakeResult:
    def __init__(self, rowcount):
        self.rowcount = rowcount


class _FakeQueryList:
    def __init__(self, items):
        self._items = items

    def filter(self, *a, **k):
        return self

    def all(self):
        return self._items

    def first(self):
        return self._items[0] if self._items else None


def _valores(stmt) -> dict:
    """Valores de un `update()`: {columna: valor}, para afirmar el efecto."""
    out = {}
    for col, param in getattr(stmt, "_values", {}).items():
        out[col.name] = getattr(param, "value", param)
    return out


class _FakeDBExpirar:
    def __init__(self, pagos, solicitud=None, plan=None, alumno=None):
        self._pagos = pagos
        self._solicitud = solicitud
        self._plan = plan
        self._alumno = alumno
        self.commits = 0
        self.rollbacks = 0
        self.pago_valores = []
        self.solicitud_valores = []

    def query(self, modelo):
        if modelo is Pago:
            return _FakeQueryList(self._pagos)
        if modelo is SolicitudPlan:
            return _FakeQueryList([self._solicitud] if self._solicitud else [])
        # `db.query(Plan.nombre)` -> la columna; su clase es `Plan`.
        if getattr(modelo, "class_", None) is Plan:
            return _FakeQueryList([(self._plan,)] if self._plan else [])
        if modelo is Usuario:
            return _FakeQueryList([self._alumno] if self._alumno else [])
        raise AssertionError(f"modelo inesperado: {modelo}")

    def execute(self, stmt):
        valores = _valores(stmt)
        if stmt.table.name == "pagos":
            self.pago_valores.append(valores)
            return _FakeResult(1)
        if stmt.table.name == "solicitudes_planes":
            self.solicitud_valores.append(valores)
            # Simula el `WHERE ... estado IN ('iniciado', 'pending')` del UPDATE.
            if (self._solicitud is not None
                    and self._solicitud.estado in ("iniciado", "pending")):
                self._solicitud.estado = valores.get("estado", self._solicitud.estado)
                self._solicitud.comentario_admin = valores.get("comentario_admin")
                return _FakeResult(1)
            return _FakeResult(0)
        raise AssertionError(f"update inesperado: {stmt.table.name}")

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


def test_solicitud_pendiente_pasados_30_min_se_marca_expirada(monkeypatch):
    monkeypatch.setattr(servicio_pagos, "ahora_santiago", lambda: AHORA)
    pago = _pago(estado="pendiente", creado=AHORA - timedelta(minutes=31))
    solicitud = _solicitud(estado="pending")
    db = _FakeDBExpirar([pago], solicitud)

    resultado = servicio_pagos.expirar_pendientes(db)

    assert resultado["expirados"] == 1
    assert resultado["solicitudes_expiradas"] == 1
    assert solicitud.estado == "expirada"
    assert solicitud.comentario_admin == servicio_pagos.COMENTARIO_EXPIRADA
    assert solicitud.comentario_admin == "Expirada: pago online no completado en 30 min"
    assert db.pago_valores and db.pago_valores[0].get("estado") == "expirado"


def test_solicitud_iniciada_pasados_10_min_se_marca_expirada(monkeypatch):
    """El checkout que nunca tuvo aviso de MP se cierra a los 10 min (lo que dura
    el link de MP; housekeeping). La fila era invisible para el admin, pero no se
    acumula para siempre."""
    monkeypatch.setattr(servicio_pagos, "ahora_santiago", lambda: AHORA)
    pago = _pago(estado="iniciado", creado=AHORA - timedelta(minutes=11))
    solicitud = _solicitud(estado="iniciado")
    db = _FakeDBExpirar([pago], solicitud)

    resultado = servicio_pagos.expirar_pendientes(db)

    assert resultado["expirados"] == 1
    assert resultado["solicitudes_expiradas"] == 1
    assert solicitud.estado == "expirada"
    assert solicitud.comentario_admin == servicio_pagos.COMENTARIO_EXPIRADA_INTENTO
    assert solicitud.comentario_admin == "Expirada: intento de pago no completado en 10 min"


@pytest.mark.parametrize("estado_pago,minutos,estado_solicitud", [
    ("pendiente", 29, "pending"),
    ("iniciado", 9, "iniciado"),
])
def test_antes_del_umbral_no_se_toca_nada(monkeypatch, estado_pago, minutos,
                                          estado_solicitud):
    monkeypatch.setattr(servicio_pagos, "ahora_santiago", lambda: AHORA)
    pago = _pago(estado=estado_pago, creado=AHORA - timedelta(minutes=minutos))
    solicitud = _solicitud(estado=estado_solicitud)
    db = _FakeDBExpirar([pago], solicitud)

    resultado = servicio_pagos.expirar_pendientes(db)

    assert resultado["expirados"] == 0
    assert resultado["solicitudes_expiradas"] == 0
    assert db.pago_valores == [] and db.solicitud_valores == []


def test_solicitud_ya_rechazada_no_se_toca(monkeypatch):
    monkeypatch.setattr(servicio_pagos, "ahora_santiago", lambda: AHORA)
    pago = _pago(creado=AHORA - timedelta(minutes=31))
    solicitud = _solicitud(estado="rejected")
    db = _FakeDBExpirar([pago], solicitud)

    resultado = servicio_pagos.expirar_pendientes(db)

    assert resultado["expirados"] == 1          # el pago sí expira
    assert resultado["solicitudes_expiradas"] == 0
    assert solicitud.estado == "rejected"       # la solicitud NO se toca


def test_ya_pagada_no_expira_porque_el_filtro_solo_mira_abiertos():
    """El `abiertos` se arma con `estado IN (iniciado, pendiente, en_proceso)`:
    un pago `aprobado` (ya pagado) no entra a la lista y por lo tanto no expira."""
    fuente = (_BACKEND / "app" / "services" / "pagos.py").read_text(encoding="utf-8")
    assert ('Pago.estado.in_(("iniciado", "pendiente", "en_proceso"))'
            in fuente)


# ── Pago aprobado DESPUÉS de expirar: avisa a los admins ──────────────────────
def test_pago_aprobado_sobre_solicitud_expirada_avisa_admins(monkeypatch):
    avisos = []

    def _activar(*a, **k):
        raise servicio_pagos.aprobacion_planes.SolicitudNoProcesable("ya_procesada")

    monkeypatch.setattr(servicio_pagos.aprobacion_planes, "activar_plan", _activar)
    monkeypatch.setattr(
        servicio_pagos, "_alertar_admins",
        lambda db, tenant_id, tipo, mensaje: avisos.append((tipo, mensaje)))

    pago = _pago(estado="aprobado", referencia_id=10)
    solicitud = _solicitud(estado="expirada")
    db = _FakeDBExpirar([pago], solicitud)

    servicio_pagos._aplicar_beneficio(db, pago)

    assert avisos and avisos[0][0] == "pago_aprobado_solicitud_rechazada"
    assert "EXPIRADA" in avisos[0][1]


# ── La regla está duplicada en el cron SQL: tiene que decir LO MISMO ──────────
def test_el_cron_sql_replica_los_mismos_umbrales_que_el_servicio():
    """`maintenance/expirar_pendientes.py` no puede importar la app (imagen de
    cron mínima), así que repite la regla en SQL. Este test es el candado para
    que los dos números no se separen (el de antes: 24 h en la app, 30 min en
    el Bazar)."""
    fuente = (_BACKEND / "maintenance" / "expirar_pendientes.py").read_text(
        encoding="utf-8")
    assert f"MINUTOS_GUARD_MEMBRESIA = {servicio_pagos.MINUTOS_GUARD_MEMBRESIA}" in fuente
    assert f"MINUTOS_MEMBRESIA = {servicio_pagos.MINUTOS_MEMBRESIA}" in fuente
    assert f"MINUTOS_BAZAR = {servicio_pagos.MINUTOS_BAZAR}" in fuente
    # SQL: intervalos en MINUTOS para los TRES umbrales (ningún `hours`).
    assert "interval '{MINUTOS_GUARD_MEMBRESIA} minutes'" in fuente
    assert "interval '{MINUTOS_MEMBRESIA} minutes'" in fuente
    assert "interval '{MINUTOS_BAZAR} minutes'" in fuente
    assert "hours" not in fuente
    # El cron también cierra los `iniciado` (checkout sin ningún aviso de MP),
    # usando el umbral de 10 min (`MINUTOS_LINK_MP`) y su propio comentario.
    assert "estado = 'iniciado' AND concepto = 'membresia'" in fuente
    assert "c.estado_anterior = 'iniciado'" in fuente
    assert "s.estado IN ('iniciado', 'pending')" in fuente
    # El comentario que ve el admin es el MISMO de la app.
    assert "COMENTARIO_EXPIRADA = f\"Expirada: pago online no completado en " in fuente
    assert "COMENTARIO_EXPIRADA_INTENTO = (" in fuente
    assert (servicio_pagos.COMENTARIO_EXPIRADA
            == "Expirada: pago online no completado en 30 min")
    assert (servicio_pagos.COMENTARIO_EXPIRADA_INTENTO
            == "Expirada: intento de pago no completado en 10 min")
    # Y el cron es horario: el umbral nuevo se aplica con hasta ~1 h de retraso.
    render = (_BACKEND.parent / "render.yaml").read_text(encoding="utf-8")
    assert 'name: box-crossfit-expirar-pendientes' in render
    assert 'schedule: "0 * * * *"' in render



# ── Aviso al ALUMNO al expirar (antes NO se le avisaba) ───────────────────────
# Regla: sólo se avisa si la solicitud ya había sido VISIBLE (hubo un aviso real
# de MP, o sea el pago estaba `pendiente`/`en_proceso`). Un intento `iniciado`
# nunca se le mostró al alumno: avisarle de una expiración que no conocía sería
# ruido. El aviso va en la misma transacción del cierre y el correo después.
@pytest.fixture
def avisos_alumno(monkeypatch):
    lista = []

    def falso(db, alumno_id, tipo, mensaje, **kwargs):
        lista.append({"alumno_id": alumno_id, "tipo": tipo,
                      "mensaje": mensaje, "kwargs": kwargs})
        return None

    monkeypatch.setattr(servicio_pagos, "notificar_alumno", falso)
    return lista


@pytest.fixture
def correos(monkeypatch):
    enviados = {"plan_expirado": [], "plan_rechazado": []}

    def falso(tipo):
        def _enviar(nombre, correo, plan_nombre, alumno_id=None,
                    registrar=True):
            enviados[tipo].append({"nombre": nombre, "correo": correo,
                                   "plan": plan_nombre, "alumno_id": alumno_id})
            return True
        return _enviar

    monkeypatch.setattr(email_service, "send_plan_expirado",
                        falso("plan_expirado"))
    monkeypatch.setattr(email_service, "send_plan_rechazado",
                        falso("plan_rechazado"))
    return enviados


def _db_con_alumno(solicitud, pago):
    """Fake DB que además resuelve el nombre del plan y el alumno (correo)."""
    return _FakeDBExpirar(
        [pago], solicitud, plan="Plan Full",
        alumno=SimpleNamespace(id=7, nombre="Ana Pérez",
                               correo="ana@test.com"))


def test_un_intento_iniciado_no_avisa_al_alumno(monkeypatch, avisos_alumno,
                                                correos):
    """Un abandono que el alumno nunca vio no genera ni campana ni correo."""
    monkeypatch.setattr(servicio_pagos, "ahora_santiago", lambda: AHORA)
    pago = _pago(estado="iniciado", creado=AHORA - timedelta(minutes=11))
    solicitud = _solicitud(estado="iniciado", alumno_id=7, plan_id=3)
    db = _db_con_alumno(solicitud, pago)

    resultado = servicio_pagos.expirar_pendientes(db)

    assert resultado["solicitudes_expiradas"] == 1
    assert solicitud.estado == "expirada"
    assert avisos_alumno == []
    assert correos["plan_expirado"] == []


def test_un_pago_real_expirado_avisa_al_alumno_en_su_campana(
        monkeypatch, avisos_alumno, correos):
    monkeypatch.setattr(servicio_pagos, "ahora_santiago", lambda: AHORA)
    pago = _pago(estado="pendiente", creado=AHORA - timedelta(minutes=31))
    solicitud = _solicitud(estado="pending", alumno_id=7, plan_id=3)
    db = _db_con_alumno(solicitud, pago)

    servicio_pagos.expirar_pendientes(db)

    assert len(avisos_alumno) == 1
    aviso = avisos_alumno[0]
    assert aviso["tipo"] == "plan_expirado"
    assert aviso["alumno_id"] == 7
    assert aviso["mensaje"] == (
        "Tu solicitud del plan Plan Full expiró porque no se completó el pago. "
        "Puedes volver a intentarlo desde la app.")
    # Misma transacción que el cierre de la solicitud.
    assert aviso["kwargs"]["commit"] is False


def test_un_pago_real_expirado_manda_el_correo_una_vez(monkeypatch,
                                                       avisos_alumno,
                                                       correos):
    monkeypatch.setattr(servicio_pagos, "ahora_santiago", lambda: AHORA)
    pago = _pago(estado="pendiente", creado=AHORA - timedelta(minutes=31))
    solicitud = _solicitud(estado="pending", alumno_id=7, plan_id=3)
    db = _db_con_alumno(solicitud, pago)

    servicio_pagos.expirar_pendientes(db)

    assert correos["plan_rechazado"] == []
    assert correos["plan_expirado"] == [{
        "nombre": "Ana Pérez",
        "correo": "ana@test.com",
        "plan": "Plan Full",
        "alumno_id": 7,
    }]



def test_una_solicitud_que_ya_no_estaba_abierta_no_avisa(
        monkeypatch, avisos_alumno, correos):
    """El job es idempotente: si el UPDATE no cambia filas (la solicitud ya no
    estaba `iniciado`/`pending`), no sale un segundo aviso ni un segundo correo."""
    monkeypatch.setattr(servicio_pagos, "ahora_santiago", lambda: AHORA)
    pago = _pago(estado="pendiente", creado=AHORA - timedelta(minutes=31))
    solicitud = _solicitud(estado="rejected", alumno_id=7, plan_id=3)
    db = _db_con_alumno(solicitud, pago)

    resultado = servicio_pagos.expirar_pendientes(db)

    assert resultado["expirados"] == 1          # el pago sí expira
    assert resultado["solicitudes_expiradas"] == 0
    assert avisos_alumno == []
    assert correos["plan_expirado"] == []


def test_si_el_correo_de_expiracion_revienta_la_expiracion_se_mantiene(
        monkeypatch, avisos_alumno, correos):
    """Un SMTP caído no revierte ni corta la expiración ya commiteada."""
    def revienta(*args, **kwargs):
        raise RuntimeError("smtp caído")

    monkeypatch.setattr(email_service, "send_plan_expirado", revienta)
    monkeypatch.setattr(servicio_pagos, "ahora_santiago", lambda: AHORA)
    pago = _pago(estado="pendiente", creado=AHORA - timedelta(minutes=31))
    solicitud = _solicitud(estado="pending", alumno_id=7, plan_id=3)
    db = _db_con_alumno(solicitud, pago)

    resultado = servicio_pagos.expirar_pendientes(db)   # no propaga el error

    assert resultado["solicitudes_expiradas"] == 1
    assert solicitud.estado == "expirada"
    assert db.commits == 1
    assert len(avisos_alumno) == 1                      # la campana salió igual


def test_el_tipo_de_la_expiracion_entra_en_las_dos_columnas():
    tipo = servicio_pagos.TIPO_AVISO_PLAN_EXPIRADO
    largo_notificacion = Notificacion.__table__.c.tipo.type.length
    largo_correo = NotificacionEnviada.__table__.c.tipo.type.length

    assert tipo == "plan_expirado"
    assert len(tipo) <= largo_notificacion == 60
    assert len(tipo) <= largo_correo == 50

