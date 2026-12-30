"""Pago de membresía OCULTO hasta el primer webhook real de Mercado Pago.

Tests AISLADOS (sin red y sin base de datos): la regla de visibilidad, el guard
de intentos en curso y el cierre por rechazo, con una DB falsa.

Qué congelan:

  * un clic en "Pagar con tarjeta" deja el pago en `iniciado`: NO reserva el
    guard para siempre (la ventana es de 10 min, `MINUTOS_LINK_MP`, lo que dura
    el link de Mercado Pago) y NO se confunde con un pago `pendiente` ni con el
    Bazar;
  * el PRIMER webhook abre la solicitud oculta (`iniciado` -> `pending`) o la
    cierra (`rejected`) si MP rechaza/cancela/reembolsa;
  * un webhook repetido o un estado desconocido no vuelve a tocar nada;
  * el guard bloquea otra compra con una solicitud `pending` o con un pago
    `iniciado` fresco, y la libera cuando el intento ya venció.

Correr (aislado):
    cd backend && py -3.12 -m pytest tests/test_pago_iniciado_oculto.py -q --noconftest
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.models.notificacion import Notificacion            # noqa: E402
from app.models.notificacion_enviada import NotificacionEnviada  # noqa: E402
from app.models.plan import Plan                           # noqa: E402
from app.models.solicitud_plan import SolicitudPlan        # noqa: E402
from app.models.usuario import Usuario                     # noqa: E402
from app.services import email_service                      # noqa: E402
from app.services import pagos as servicio_pagos  # noqa: E402

AHORA = datetime(2026, 11, 16, 12, 0, tzinfo=timezone.utc)


def _pago(*, estado="iniciado", concepto="membresia", minutos=0,
          referencia_id=10, tenant_id=1, pago_id=1):
    return SimpleNamespace(
        id=pago_id, concepto=concepto, estado=estado,
        referencia_id=referencia_id, tenant_id=tenant_id,
        monto_clp=44000, created_at=AHORA - timedelta(minutes=minutos))


def _detalle(status, status_detail=None):
    return {"status": status, "status_detail": status_detail}


class _Resultado:
    def __init__(self, rowcount):
        self.rowcount = rowcount


def _valores(stmt):
    out = {}
    for col, param in getattr(stmt, "_values", {}).items():
        out[col.name] = getattr(param, "value", param)
    return out


class _DBPromocion:
    """DB mínima para `_promover_solicitud_webhook`: registra el UPDATE."""

    def __init__(self, rowcount):
        self.rowcount = rowcount
        self.tabla = None
        self.valores = None
        self.updates = 0

    def execute(self, stmt):
        self.updates += 1
        self.tabla = stmt.table.name
        self.valores = _valores(stmt)
        return _Resultado(self.rowcount)


# ── Ventana del guard ────────────────────────────────────────────────────────
def test_un_iniciado_de_4_minutos_sigue_reservando_el_guard():
    assert servicio_pagos.iniciado_vigente(
        _pago(minutos=4), ahora=AHORA) is True


def test_un_iniciado_dentro_de_los_10_minutos_sigue_reservando_el_guard():
    """`MINUTOS_LINK_MP` (10): mientras el link de MP siga vivo no se abre otro."""
    assert servicio_pagos.iniciado_vigente(
        _pago(minutos=9), ahora=AHORA) is True


def test_un_iniciado_de_11_minutos_ya_no_reserva_el_guard():
    assert servicio_pagos.iniciado_vigente(
        _pago(minutos=11), ahora=AHORA) is False


@pytest.mark.parametrize("pago", [
    None,
    _pago(estado="pendiente"),
    _pago(estado="aprobado"),
    _pago(concepto="bazar"),
    SimpleNamespace(concepto="membresia", estado="iniciado", created_at=None),
])
def test_no_reservan_el_guard_los_pagos_que_no_son_un_iniciado_vigente(pago):
    assert servicio_pagos.iniciado_vigente(pago, ahora=AHORA) is False


# ── Primer webhook: abrir o cerrar la solicitud oculta ───────────────────────
@pytest.mark.parametrize("status", ["approved", "pending", "in_process",
                                    "authorized"])
def test_el_primer_aviso_real_hace_visible_la_solicitud(status):
    db = _DBPromocion(rowcount=1)

    resultado = servicio_pagos._promover_solicitud_webhook(
        db, _pago(), _detalle(status))

    assert resultado == "pending"
    assert db.tabla == "solicitudes_planes"
    assert db.valores == {"estado": "pending"}


@pytest.mark.parametrize("status", ["rejected", "cancelled", "refunded",
                                    "charged_back"])
def test_un_rechazo_cancela_o_reembolso_CIERRA_la_solicitud(status):
    db = _DBPromocion(rowcount=1)

    resultado = servicio_pagos._promover_solicitud_webhook(
        db, _pago(), _detalle(status, "cc_rejected_other_reason"))

    assert resultado == "rejected"
    assert db.valores["estado"] == "rejected"
    assert "Mercado Pago" in db.valores["comentario_admin"]
    assert "cc_rejected_other_reason" in db.valores["comentario_admin"]


def test_un_webhook_repetido_no_vuelve_a_promover_ni_a_avisar():
    """La solicitud ya está `pending` (o `approved`): el UPDATE no toca filas y
    no se manda una segunda campana al admin."""
    db = _DBPromocion(rowcount=0)

    assert servicio_pagos._promover_solicitud_webhook(
        db, _pago(estado="pendiente"), _detalle("pending")) is None
    assert db.updates == 1


@pytest.mark.parametrize("status", ["unknown", None, ""])
def test_un_estado_de_MP_desconocido_no_inventa_visibilidad(status):
    db = _DBPromocion(rowcount=1)

    assert servicio_pagos._promover_solicitud_webhook(
        db, _pago(), _detalle(status)) is None
    assert db.updates == 0


def test_el_webhook_del_bazar_no_toca_solicitudes_de_plan():
    db = _DBPromocion(rowcount=1)

    assert servicio_pagos._promover_solicitud_webhook(
        db, _pago(concepto="bazar"), _detalle("approved")) is None
    assert db.updates == 0


# ── Guard: una sola solicitud/checkout en curso ──────────────────────────────
class _QueryFalsa:
    def __init__(self, primero=None, todos=()):
        self._primero = primero
        self._todos = list(todos)

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def first(self):
        return self._primero

    def all(self):
        return self._todos


class _DBGuard:
    def __init__(self, *, pendiente=None, pagos=()):
        self.pendiente = pendiente
        self.pagos = list(pagos)

    def query(self, objetivo):
        tabla = getattr(getattr(objetivo, "table", None), "name", None)
        if tabla is None:
            tabla = getattr(getattr(objetivo, "__table__", None), "name", None)
        if tabla == "solicitudes_planes":
            return _QueryFalsa(primero=self.pendiente)
        if tabla == "pagos":
            return _QueryFalsa(todos=self.pagos)
        raise AssertionError(f"query inesperada: {objetivo}")


def test_el_guard_sigue_bloqueando_una_solicitud_pending():
    db = _DBGuard(pendiente=77)

    assert servicio_pagos.bloqueo_solicitud_en_curso(
        db, tenant_id=1, alumno_id=2) == "solicitud_pendiente"


def test_el_guard_bloquea_un_segundo_checkout_con_un_iniciado_fresco():
    db = _DBGuard(pagos=[_pago(minutos=4)])

    assert servicio_pagos.bloqueo_solicitud_en_curso(
        db, tenant_id=1, alumno_id=2, ahora=AHORA) == "pago_en_curso"


def test_el_guard_se_libera_cuando_el_iniciado_ya_vencio():
    db = _DBGuard(pagos=[_pago(minutos=11)])

    assert servicio_pagos.bloqueo_solicitud_en_curso(
        db, tenant_id=1, alumno_id=2, ahora=AHORA) is None


def test_el_guard_no_confunde_un_pago_pendiente_con_un_checkout_abierto():
    db = _DBGuard(pagos=[_pago(estado="pendiente", minutos=1)])

    assert servicio_pagos.bloqueo_solicitud_en_curso(
        db, tenant_id=1, alumno_id=2, ahora=AHORA) is None


# ── Red de seguridad para el webhook perdido ────────────────────────────────
def test_la_reconciliacion_de_webhooks_perdidos_incluye_los_iniciado():
    """El primer aviso de MP puede perderse: el job de reconciliación tiene que
    levantar también un pago `iniciado` (si MP tiene un cobro real, lo aplica; si
    no, no hace nada)."""
    fuente = (_BACKEND / "maintenance" / "reconciliar_pagos.py").read_text(
        encoding="utf-8")
    assert 'Pago.estado == "iniciado"' in fuente
    assert 'Pago.estado.in_(("iniciado", "pendiente", "en_proceso"))' in fuente
    # Fase 1: solo pagos de la pasarela y fuera los prefijos no consultables.
    assert 'Pago.origen == "mercadopago"' in fuente
    assert "PREFIJOS_REFERENCIA_NO_CONSULTABLES" in fuente



# ── Aviso al ALUMNO cuando el webhook CIERRA la solicitud ─────────────────────
# Antes sólo se avisaba a los admins: el alumno no se enteraba de que su pago
# había sido rechazado y se quedaba esperando un plan que nunca se activaría.
# Ahora el cierre por webhook escribe `notificaciones` (tipo 'plan_rechazado',
# commit=False: misma transacción) y manda el correo después del commit.
class _Consulta:
    """`db.query(...).filter(...).first()` con un resultado fijo (no consume)."""

    def __init__(self, resultados):
        self._resultados = list(resultados)

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        return self._resultados[0] if self._resultados else None


class _DBWebhook:
    """DB mínima para `procesar_notificacion`: el UPDATE del cierre + lecturas.

    `rowcount=0` simula el REINTENTO del mismo webhook: la solicitud ya está
    `rejected`, el UPDATE no toca filas y no debe salir un segundo aviso.
    """

    def __init__(self, *, rowcount=1, solicitud=None, plan="Plan Full",
                 alumno=None):
        self.rowcount = rowcount
        self.solicitud = solicitud
        self.resultados = {
            SolicitudPlan: [solicitud],
            Plan: [(plan,)] if plan else [],
            Usuario: [alumno],
        }
        self.valores = None
        self.updates = 0
        self.commits = 0

    def execute(self, stmt):
        self.updates += 1
        self.valores = _valores(stmt)
        if self.solicitud is not None and self.rowcount:
            self.solicitud.estado = self.valores.get(
                "estado", self.solicitud.estado)
        return _Resultado(self.rowcount)

    def query(self, modelo):
        clave = (modelo if modelo in self.resultados
                 else getattr(modelo, "class_", None))
        return _Consulta(self.resultados.get(clave, []))

    def commit(self):
        self.commits += 1

    def rollback(self):  # pragma: no cover - el camino feliz no lo usa
        pass


@pytest.fixture
def avisos_alumno(monkeypatch):
    """Captura la campana del alumno en vez de escribir en `notificaciones`."""
    lista = []

    def falso(db, alumno_id, tipo, mensaje, **kwargs):
        lista.append({"alumno_id": alumno_id, "tipo": tipo,
                      "mensaje": mensaje, "kwargs": kwargs})
        return None

    monkeypatch.setattr(servicio_pagos, "notificar_alumno", falso)
    return lista


@pytest.fixture
def correos(monkeypatch):
    """Captura los correos en vez de mandarlos (sin SMTP ni modo noop)."""
    enviados = {"plan_rechazado": [], "plan_expirado": []}

    def falso(tipo):
        def _enviar(nombre, correo, plan_nombre, alumno_id=None,
                    registrar=True):
            enviados[tipo].append({"nombre": nombre, "correo": correo,
                                   "plan": plan_nombre,
                                   "alumno_id": alumno_id})
            return True
        return _enviar

    monkeypatch.setattr(email_service, "send_plan_rechazado",
                        falso("plan_rechazado"))
    monkeypatch.setattr(email_service, "send_plan_expirado",
                        falso("plan_expirado"))
    return enviados


def _procesar_webhook(monkeypatch, db, *, status="rejected",
                      resultado="duplicado"):
    """`procesar_notificacion` con el cobro y su aplicación mockeados (sin MP)."""
    pago = _pago()
    evento = SimpleNamespace(resultado=None, procesado_en=None,
                             pago_id=None, tenant_id=None)
    monkeypatch.setattr(servicio_pagos, "buscar_pago",
                        lambda db_, detalle: pago)
    monkeypatch.setattr(servicio_pagos, "aplicar_pago",
                        lambda db_, pago_, detalle: resultado)
    servicio_pagos.procesar_notificacion(db, evento, _detalle(status))
    return evento


def _db_aviso(rowcount=1, estado=None, alumno_correo="ana@test.com"):
    solicitud = SimpleNamespace(id=10, alumno_id=7, plan_id=2, estado=estado)
    alumno = SimpleNamespace(id=7, nombre="Ana Pérez", correo=alumno_correo)
    return _DBWebhook(rowcount=rowcount, solicitud=solicitud,
                      plan="Plan Full", alumno=alumno)


def test_el_rechazo_del_webhook_avisa_al_alumno_en_su_campana(
        monkeypatch, avisos_alumno, correos):
    _procesar_webhook(monkeypatch, _db_aviso())

    assert len(avisos_alumno) == 1
    aviso = avisos_alumno[0]
    assert aviso["tipo"] == "plan_rechazado"
    assert aviso["alumno_id"] == 7
    assert aviso["mensaje"] == (
        "Tu pago del plan Plan Full no se completó. "
        "Puedes intentarlo de nuevo desde la app.")
    # Misma transacción que el cierre: la primitiva sólo hace flush.
    assert aviso["kwargs"]["commit"] is False


def test_el_rechazo_del_webhook_manda_el_correo_una_vez(
        monkeypatch, avisos_alumno, correos):
    _procesar_webhook(monkeypatch, _db_aviso())

    assert correos["plan_expirado"] == []
    assert correos["plan_rechazado"] == [{
        "nombre": "Ana Pérez",
        "correo": "ana@test.com",
        "plan": "Plan Full",
        "alumno_id": 7,
    }]


def test_un_reintento_del_mismo_rechazo_no_duplica_ni_aviso_ni_correo(
        monkeypatch, avisos_alumno, correos):
    """Segundo webhook con el mismo aviso: la solicitud ya está `rejected`.

    El UPDATE no toca filas (`rowcount=0`) -> ni campana ni correo. Es la
    misma idempotencia que ya protegía al admin.
    """
    _procesar_webhook(monkeypatch, _db_aviso(rowcount=0, estado="rejected"))

    assert avisos_alumno == []
    assert correos["plan_rechazado"] == []
    assert correos["plan_expirado"] == []


def test_si_el_correo_revienta_el_cierre_de_la_solicitud_se_mantiene(
        monkeypatch, avisos_alumno, correos):
    """Un fallo de SMTP no puede revertir el cambio de estado ya commiteado."""
    def revienta(*args, **kwargs):
        raise RuntimeError("smtp caído")

    monkeypatch.setattr(email_service, "send_plan_rechazado", revienta)
    db = _db_aviso(estado="pending")

    _procesar_webhook(monkeypatch, db)   # no propaga la excepción

    assert db.solicitud.estado == "rejected"   # el cierre se mantiene
    assert db.commits == 1
    assert len(avisos_alumno) == 1


def test_sin_correo_del_alumno_la_campana_sigue_saliendo(
        monkeypatch, avisos_alumno, correos):
    """El aviso in-app no depende del correo: si el alumno no tiene correo, la
    campana sale igual y no se manda nada."""
    _procesar_webhook(monkeypatch, _db_aviso(alumno_correo=None))

    assert len(avisos_alumno) == 1
    assert correos["plan_rechazado"] == []


# ── Los tipos nuevos entran en las columnas REALES ───────────────────────────
def test_los_tipos_nuevos_entran_en_notificaciones_y_en_el_log_de_correos():
    largo_notificacion = Notificacion.__table__.c.tipo.type.length
    largo_correo = NotificacionEnviada.__table__.c.tipo.type.length
    assert largo_notificacion == 60
    assert largo_correo == 50

    for tipo in (servicio_pagos.TIPO_AVISO_PLAN_RECHAZADO,
                 servicio_pagos.TIPO_AVISO_PLAN_EXPIRADO):
        assert tipo in ("plan_rechazado", "plan_expirado")
        assert len(tipo) <= largo_notificacion
        assert len(tipo) <= largo_correo


def test_el_tipo_que_usa_el_correo_es_el_mismo_y_cabe_en_la_columna(
        monkeypatch):
    capturados = []

    def _envio_falso(destinatario, asunto, html, *args, **kwargs):
        capturados.append({"asunto": asunto, "html": html, **kwargs})
        return True

    monkeypatch.setattr(email_service, "_enviar", _envio_falso)

    assert email_service.send_plan_rechazado(
        "Ana Pérez", "ana@test.com", "Plan Full", alumno_id=7) is True
    assert email_service.send_plan_expirado(
        "Ana Pérez", "ana@test.com", "Plan Full", alumno_id=7) is True

    largo = NotificacionEnviada.__table__.c.tipo.type.length
    assert [c["tipo"] for c in capturados] == ["plan_rechazado",
                                               "plan_expirado"]
    for capturado in capturados:
        assert len(capturado["tipo"]) <= largo
        # Link al mismo lugar donde el alumno puede reintentar el pago.
        assert "/alumno/solicitar-plan" in capturado["html"]


def test_el_correo_escapa_el_nombre_y_el_plan(monkeypatch):
    capturados = []

    def _envio_falso(destinatario, asunto, html, *args, **kwargs):
        capturados.append({"asunto": asunto, "html": html, **kwargs})
        return True

    monkeypatch.setattr(email_service, "_enviar", _envio_falso)

    email_service.send_plan_rechazado(
        "<script>x</script>", "ana@test.com", "<b>Plan</b>")

    assert "<script>x</script>" not in capturados[0]["html"]
    assert "<b>Plan</b>" not in capturados[0]["html"]
    assert "&lt;script&gt;x&lt;/script&gt;" in capturados[0]["html"]

