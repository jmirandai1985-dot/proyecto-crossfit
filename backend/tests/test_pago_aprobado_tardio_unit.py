"""Pago APROBADO de Mercado Pago sobre un cobro ya cerrado (UNITARIO, sin BD).

CASO REAL (incidente en produccion): la alumna abrio el checkout, el intento
`iniciado` vencio y despues Mercado Pago aprobo el pago. El webhook encontraba el
`Pago` (por `external_reference`), pero la `SolicitudPlan` ya estaba `expirada`, asi
que `activar_plan` no hacia nada y `_aplicar_beneficio` intentaba avisar al admin con
`tipo='pago_aprobado_solicitud_rechazada'` (33 caracteres). La columna
`notificaciones.tipo` era VARCHAR(20): el INSERT fallaba, `notificar_admins_del_tenant`
hacia `db.rollback()` y ese rollback deshacia TAMBIEN el `UPDATE pagos` a `aprobado` y
el `pagos_eventos.pago_id`. Resultado: pago sin aprobar, evento con `resultado`
'aplicado' y `pago_id` NULL, plan sin activar y nadie avisado.

Lo que fija este archivo:
  a) todos los `tipo` que usa `_alertar_admins` caben en `notificaciones.tipo` (60);
  b) si el aviso a los admins falla (columna vieja de 20), `aplicar_pago` deja el pago
     `aprobado` con su `payment_id` y el evento con `pago_id` (solo se pierde el aviso);
  c) aprobado sobre pago `expirado` + solicitud `expirada`: pago aprobado, evento con
     `pago_id`, alerta creada (con nombre, monto, operacion MP y la accion) y SIN
     suscripcion;
  d) `rejected` y luego `approved` con el mismo `external_reference` (caso Flavio):
     pago aprobado, alerta creada, plan NO activado;
  e) reintento del mismo `notificacion_id`: `duplicado`, sin segunda alerta;
  f) la preferencia de membresia lleva vencimiento de 10 min; la del Bazar no;
  h) tras 10 min el intento `iniciado` vence y se puede reintentar sin "pago en curso".

Los flujos completos contra Postgres (activacion real de un pago normal, nuevo cobro
tras los 10 min) viven en `tests/test_pago_aprobado_tardio_integracion.py`.

Correr (aislado):
    cd backend && py -3.12 -m pytest tests/test_pago_aprobado_tardio_unit.py -q --noconftest
"""
import logging
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError

_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.models.notificacion import Notificacion                  # noqa: E402
from app.models.pago import Pago, PagoEvento                       # noqa: E402
from app.models.plan import Plan                                   # noqa: E402
from app.models.solicitud_plan import SolicitudPlan                # noqa: E402
from app.models.suscripcion import Suscripcion                     # noqa: E402
from app.models.usuario import Usuario                             # noqa: E402
from app.services import mercadopago_cliente as mp                 # noqa: E402
from app.services import pagos as svc                              # noqa: E402

TENANT = 1
AHORA = datetime(2026, 12, 28, 12, 0, 0)


def _pago(*, estado="expirado", pago_id=44, monto=78000,
          external_reference="uuid-pago-44", payment_id=None,
          referencia_id=181, concepto="membresia", usuario_id=7):
    return SimpleNamespace(
        id=pago_id, tenant_id=TENANT, usuario_id=usuario_id, concepto=concepto,
        referencia_tipo="solicitud_plan", referencia_id=referencia_id,
        estado=estado, monto_clp=monto, external_reference=external_reference,
        payment_id=payment_id, pagado_en=None, created_at=AHORA - timedelta(hours=2),
    )


def _solicitud(estado="expirada", solicitud_id=181, alumno_id=7, plan_id=3):
    return SimpleNamespace(id=solicitud_id, tenant_id=TENANT, estado=estado,
                           alumno_id=alumno_id, plan_id=plan_id,
                           comentario_admin=None, origen_pago="mercadopago",
                           pago_id=None, precio_final_clp=78000,
                           matricula_clp_snapshot=0, beneficio_id=None)


def _detalle(*, payment_id=196712346503, status="approved", monto=78000,
             external_reference="uuid-pago-44"):
    return {
        "id": payment_id,
        "status": status,
        "status_detail": "accredited",
        "transaction_amount": monto,
        "payment_method_id": "visa",
        "payment_type_id": "credit_card",
        "external_reference": external_reference,
        "date_approved": "2026-12-28T11:05:00.000-03:00",
    }


def _valores(stmt) -> dict:
    """Valores de un `update()`: {columna: valor}, para afirmar el efecto."""
    out = {}
    for col, param in getattr(stmt, "_values", {}).items():
        out[col.name] = getattr(param, "value", param)
    return out


def _valor_de(criterios, clave):
    """Valor comparado en un `filter(columna == valor)` (o None si no está)."""
    for criterio in criterios:
        izquierda = getattr(criterio, "left", None)
        if getattr(izquierda, "key", None) == clave:
            return getattr(getattr(criterio, "right", None), "value", None)
    return None


class _FakeResult:
    def __init__(self, rowcount):
        self.rowcount = rowcount


class _Savepoint:
    """SAVEPOINT falso: `rollback()` deshace lo pendiente; `commit()` lo suelta."""

    def __init__(self, db):
        self.db = db
        self._snap = db._snapshot()
        self.activo = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):  # noqa: ARG002
        if exc_type is not None:
            self.rollback()
        else:
            self.commit()
        return False

    def commit(self):
        self.activo = False

    def rollback(self):
        if self.activo:
            self.db._restaurar(self._snap)
            self.activo = False


class _Consulta:
    """`db.query(modelo)` de mentira: filtra/ordena sin efecto y devuelve lo cargado."""

    def __init__(self, db, modelo):
        self.db = db
        self.modelo = modelo
        self.criterios = []

    def filter(self, *criterios, **kwargs):  # noqa: ARG002
        self.criterios.extend(criterios)
        return self

    def join(self, *args, **kwargs):  # noqa: ARG002
        return self

    def order_by(self, *args, **kwargs):  # noqa: ARG002
        return self

    def with_for_update(self):
        return self

    def first(self):
        return self.db.primero(self.modelo, self.criterios)

    def all(self):
        return self.db.todos(self.modelo)


class _DBFalsa:
    """Sesion de mentira con transaccion y SAVEPOINT de verdad (en memoria).

    `commit()` recien ahi "persiste" el `UPDATE pagos` y los avisos agregados; un
    `savepoint.rollback()` (o `rollback()`) los descarta. Asi se puede afirmar que
    un aviso fallido NO revierte el pago (y que un rollback de verdad si lo haria).
    `largo_tipo` imita el largo real de `notificaciones.tipo` (20 antes de la
    migracion 111, 60 despues): un `tipo` mas largo hace fallar el flush.
    """

    def __init__(self, *, pago, solicitud=None, plan=None, alumno=None,
                 admins=(), largo_tipo=60):
        self.pago = pago
        self.solicitud = solicitud
        self.plan = plan or SimpleNamespace(id=3, nombre="Plan Promo", precio_clp=78000)
        self.alumno = alumno or SimpleNamespace(id=7, nombre="Valentina Pérez")
        self.admins = list(admins) or [SimpleNamespace(id=1, nombre="Admin Uno")]
        self.largo_tipo = largo_tipo
        self.fallar_notificacion = False

        self.pago_commit = {"estado": pago.estado, "payment_id": pago.payment_id}
        self.commits = 0
        self.rollbacks = 0
        self.flushes = 0
        self.savepoints = 0
        self.updates_pago = []
        self.updates_solicitud = []
        self.notificaciones = []            # agregadas (pendientes de commit)
        self.notificaciones_commit = []     # commiteadas
        self.eventos = {}                   # notificacion_id -> PagoEvento (commiteado)
        self.suscripciones_creadas = []
        self._pendientes_avisos = []
        self._pendientes_eventos = []

    # ── savepoints / commit / rollback ────────────────────────────────────
    def _snapshot(self):
        return {
            "pago": {"estado": self.pago.estado, "payment_id": self.pago.payment_id,
                     "pagado_en": self.pago.pagado_en},
            "avisos": len(self._pendientes_avisos),
            "eventos": len(self._pendientes_eventos),
        }

    def _restaurar(self, snap):
        for attr, valor in snap["pago"].items():
            setattr(self.pago, attr, valor)
        del self._pendientes_avisos[snap["avisos"]:]
        del self._pendientes_eventos[snap["eventos"]:]

    def begin_nested(self):
        self.savepoints += 1
        return _Savepoint(self)

    def commit(self):
        self.flush()
        self.pago_commit = {"estado": self.pago.estado,
                            "payment_id": self.pago.payment_id}
        self.notificaciones_commit.extend(self._pendientes_avisos)
        for evento in self._pendientes_eventos:
            self.eventos[evento.notificacion_id] = evento
        self._pendientes_avisos = []
        self._pendientes_eventos = []
        self.commits += 1

    def rollback(self):
        for attr, valor in self.pago_commit.items():
            setattr(self.pago, attr, valor)
        self._pendientes_avisos = []
        self._pendientes_eventos = []
        self.rollbacks += 1

    # ── ORM de mentira ────────────────────────────────────────────────────
    def add(self, obj):
        if isinstance(obj, Notificacion):
            self.notificaciones.append(obj)
            self._pendientes_avisos.append(obj)
        elif isinstance(obj, PagoEvento):
            self._pendientes_eventos.append(obj)
        elif isinstance(obj, Suscripcion):
            self.suscripciones_creadas.append(obj)
        return None

    def flush(self):
        for aviso in self._pendientes_avisos:
            tipo = aviso.tipo or ""
            if self.fallar_notificacion or (
                    self.largo_tipo is not None and len(tipo) > self.largo_tipo):
                raise RuntimeError(
                    "value too long for type character varying(%s)" % self.largo_tipo)
        for evento in self._pendientes_eventos:
            if evento.notificacion_id in self.eventos:
                raise IntegrityError(
                    "duplicate key value violates unique constraint", None, None)
        self.flushes += 1

    def expire(self, instancia):  # noqa: ARG002 - el ORM re-lee al instante
        return None

    def query(self, *modelos):
        return _Consulta(self, modelos[0] if modelos else None)

    def execute(self, stmt):
        tabla = stmt.table.name
        valores = _valores(stmt)
        if tabla == "pagos":
            self.updates_pago.append(valores)
            for clave in ("estado", "payment_id", "pagado_en", "metodo_pago",
                          "tipo_pago", "detalle_json", "estado_detalle"):
                if clave in valores:
                    setattr(self.pago, clave, valores[clave])
            return _FakeResult(1)
        if tabla == "solicitudes_planes":
            self.updates_solicitud.append(valores)
            solicitud = self.solicitud
            if solicitud is None:
                return _FakeResult(0)
            if "comentario_admin" in valores:
                # `_promover_solicitud_webhook`: cierra/reabre solo si está abierta.
                if solicitud.estado not in ("iniciado", "pending"):
                    return _FakeResult(0)
            elif solicitud.estado != "pending":
                # `activar_plan`: `UPDATE ... WHERE estado = 'pending'`.
                return _FakeResult(0)
            solicitud.estado = valores.get("estado", solicitud.estado)
            if "comentario_admin" in valores:
                solicitud.comentario_admin = valores["comentario_admin"]
            return _FakeResult(1)
        raise AssertionError(f"update inesperado: {tabla}")

    def primero(self, modelo, criterios):
        tipo = getattr(modelo, "class_", modelo)
        if modelo is Usuario:
            return self.alumno
        if modelo is Pago:
            ref = _valor_de(criterios, "external_reference")
            if ref is not None:
                return self.pago if self.pago.external_reference == ref else None
            pid = _valor_de(criterios, "payment_id")
            if pid is not None:
                return self.pago if str(self.pago.payment_id) == str(pid) else None
            pago_id = _valor_de(criterios, "id")
            if pago_id is not None and pago_id != self.pago.id:
                return None
            return self.pago
        if tipo is Pago:            # `query(Pago.id)` -> el choque de payment_id
            return None
        if modelo is SolicitudPlan:
            return self.solicitud
        if modelo is Plan:
            return self.plan
        if tipo is Plan:            # `query(Plan.nombre)`
            return (self.plan.nombre,) if self.plan else None
        if modelo is PagoEvento:
            return None
        return None                 # Suscripcion, Pedido, PagoDiferido...

    def todos(self, modelo):
        if modelo in (Usuario,):
            return list(self.admins)
        return []


def _procesar(pago, solicitud, *, largo_tipo=60, fallar_notificacion=False,
              alumno=None, detalle=None, db=None):
    """Corre `procesar_notificacion` de verdad sobre la DB falsa."""
    db = db or _DBFalsa(pago=pago, solicitud=solicitud, largo_tipo=largo_tipo,
                        alumno=alumno)
    db.fallar_notificacion = fallar_notificacion
    evento = PagoEvento(notificacion_id="notif-1", tipo="payment",
                        recurso_id=str((detalle or _detalle())["id"]))
    svc.procesar_notificacion(db, evento, detalle or _detalle())
    return db, evento


def _tipos_commiteados(db):
    return [n.tipo for n in db.notificaciones_commit]


# ── a) Los tipos de alerta caben en la columna ───────────────────────────────
def test_todos_los_tipos_de_alerta_caben_en_la_columna():
    fuente = (_BACKEND / "app" / "services" / "pagos.py").read_text(encoding="utf-8")
    tipos = re.findall(r'_alertar_admins\(\s*db,\s*[^,]+,\s*"([^"]+)"', fuente)
    largo = Notificacion.__table__.c.tipo.type.length

    assert largo == 60, "migración 111: notificaciones.tipo es VARCHAR(60)"
    assert tipos, "el regex tiene que encontrar los tipos literales de _alertar_admins"
    for tipo in tipos:
        assert len(tipo) <= largo, f"'{tipo}' ({len(tipo)}) no cabe en VARCHAR({largo})"
    assert {
        "pago_aprobado_solicitud_rechazada", "pago_aprobado_en_cola",
        "pago_monto_no_coincide", "pago_aprobado_sin_plan",
        "pago_bazar_sin_pedido", "pago_bazar_pedido_vencido",
    } <= set(tipos)


# ── b) Un aviso fallido NUNCA revierte el cobro ──────────────────────────────
@pytest.mark.parametrize("largo_tipo,fallar", [
    (20, False),   # la columna vieja: el INSERT de la alerta de 33 caracteres falla
    (60, True),    # la excepcion forzada en el aviso
])
def test_aviso_fallido_no_revierte_el_pago_ni_el_evento(caplog, largo_tipo, fallar):
    pago = _pago(estado="expirado")
    solicitud = _solicitud(estado="expirada")
    with caplog.at_level(logging.WARNING, logger="app.services.pagos"):
        db, evento = _procesar(pago, solicitud, largo_tipo=largo_tipo,
                               fallar_notificacion=fallar)

    # El pago quedo APROBADO con su payment_id y el evento con pago_id: solo se
    # perdio el aviso (el savepoint revirtio el INSERT fallido, nada mas).
    assert db.pago_commit == {"estado": "aprobado",
                              "payment_id": "196712346503"}
    assert pago.pagado_en is not None
    assert evento.pago_id == 44
    assert evento.resultado == "aplicado"
    assert db.suscripciones_creadas == []
    assert "pago_aprobado_solicitud_rechazada" not in _tipos_commiteados(db)
    assert any("No se pudo avisar a los admins" in r.getMessage()
               for r in caplog.records), "el fallo del aviso deja un WARNING"


def test_con_la_columna_vieja_el_aviso_falla_pero_el_pago_avanza():
    """Reproduce el incidente: con `tipo` VARCHAR(20) la alerta no entra.

    Antes, ese INSERT fallido hacia rollback de TODO: el pago volvia a `expirado`.
    Ahora se pierde solo el aviso (y queda el WARNING) y el pago queda aprobado.
    """
    pago = _pago(estado="expirado")
    db, evento = _procesar(pago, _solicitud(estado="expirada"), largo_tipo=20)

    assert db.pago_commit["estado"] == "aprobado"
    assert evento.pago_id == 44
    assert db.suscripciones_creadas == []
    # La campana generica ("pagó plan X", 18 caracteres) SI entra: es la que se vio.
    assert _tipos_commiteados(db) == ["plan_pagado_online"]


# ── c) Aprobado sobre pago expirado + solicitud expirada ─────────────────────
def test_approved_sobre_solicitud_expirada_deja_pago_aprobado_y_alerta():
    pago = _pago(estado="expirado")
    solicitud = _solicitud(estado="expirada")
    db, evento = _procesar(pago, solicitud)

    assert db.pago_commit == {"estado": "aprobado",
                              "payment_id": "196712346503"}
    assert evento.pago_id == 44
    assert evento.resultado == "aplicado"
    assert solicitud.estado == "expirada", "no se reabre sola la solicitud"
    assert db.suscripciones_creadas == [], "no se activa el plan automaticamente"

    alertas = [n for n in db.notificaciones_commit
               if n.tipo == "pago_aprobado_solicitud_rechazada"]
    assert len(alertas) == 1, "la alerta al admin quedo commiteada"
    mensaje = alertas[0].mensaje
    assert "Valentina Pérez" in mensaje, "nombre del alumno"
    assert "$78.000" in mensaje, "monto cobrado"
    assert "196712346503" in mensaje, "numero de operacion de Mercado Pago"
    assert "EXPIRADA" in mensaje
    assert "activa el plan desde la ficha del alumno" in mensaje
    assert alertas[0].alumno_id == 1, "destinatario: el admin del box"
    assert db.savepoints >= 1, "la alerta va dentro de un SAVEPOINT"


# ── d) Rechazo y luego aprobacion con el mismo external_reference ────────────
def test_rejected_y_luego_approved_no_activa_el_plan_y_avisa():
    """Caso Flavio: pago 49 rechazado, segundo intento aprobado sobre el MISMO
    `external_reference` (otro payment). El pago queda aprobado, la alerta se crea
    y el plan NO se activa."""
    pago = _pago(pago_id=49, estado="rechazado", payment_id="197880085088",
                 referencia_id=184)
    solicitud = _solicitud(estado="rejected", solicitud_id=184)
    alumno = SimpleNamespace(id=7, nombre="Flavio Soto")

    db, evento = _procesar(pago, solicitud, alumno=alumno,
                           detalle=_detalle(payment_id=197880023974))

    assert db.pago_commit == {"estado": "aprobado",
                              "payment_id": "197880023974"}
    assert evento.pago_id == 49
    assert evento.resultado == "aplicado"
    assert solicitud.estado == "rejected", "una solicitud rechazada no se revive sola"
    assert db.suscripciones_creadas == []

    alertas = [n for n in db.notificaciones_commit
               if n.tipo == "pago_aprobado_solicitud_rechazada"]
    assert len(alertas) == 1
    assert "Flavio Soto" in alertas[0].mensaje
    assert "RECHAZADA" in alertas[0].mensaje
    assert "197880023974" in alertas[0].mensaje


# ── e) Reintento del mismo aviso: duplicado, sin segunda alerta ──────────────
def test_reintento_del_mismo_notificacion_es_duplicado_y_no_repite_alerta(monkeypatch):
    pago = _pago(estado="expirado")
    db = _DBFalsa(pago=pago, solicitud=_solicitud(estado="expirada"))
    monkeypatch.setattr(svc.mp, "leer_pago", lambda recurso_id: _detalle())

    primero = svc.procesar_aviso_pago(
        db, notificacion_id="aviso-unico", tipo="payment",
        recurso_id="196712346503")
    segundo = svc.procesar_aviso_pago(
        db, notificacion_id="aviso-unico", tipo="payment",
        recurso_id="196712346503")

    assert primero == "aplicado"
    assert segundo == "duplicado"
    assert len(db.eventos) == 1, "una sola fila en pagos_eventos"
    alertas = [n for n in db.notificaciones_commit
               if n.tipo == "pago_aprobado_solicitud_rechazada"]
    assert len(alertas) == 1, "el reintento no crea una segunda alerta"
    assert db.suscripciones_creadas == []


# ── ya_en_cola: antes no alertaba (hueco silencioso) ─────────────────────────
def test_ya_en_cola_ahora_avisa_a_los_admins(monkeypatch):
    def _activar(*args, **kwargs):
        raise svc.aprobacion_planes.SolicitudNoProcesable("ya_en_cola")

    monkeypatch.setattr(svc.aprobacion_planes, "activar_plan", _activar)

    pago = _pago(estado="pendiente")
    db, evento = _procesar(pago, _solicitud(estado="pending"))

    assert db.pago_commit["estado"] == "aprobado"
    assert evento.pago_id == 44
    assert db.suscripciones_creadas == []
    alertas = [n for n in db.notificaciones_commit
               if n.tipo == "pago_aprobado_en_cola"]
    assert len(alertas) == 1
    assert "Valentina Pérez" in alertas[0].mensaje
    assert "$78.000" in alertas[0].mensaje
    assert "196712346503" in alertas[0].mensaje
    assert "otro plan en cola" in alertas[0].mensaje
    assert "activa el plan desde la ficha del alumno" in alertas[0].mensaje


# ── f) La preferencia de membresia vence a los 10 min; la del Bazar no ───────
class _PreferenciaFalsa:
    def __init__(self):
        self.payload = None

    def create(self, datos):
        self.payload = datos
        return {"status": 201,
                "response": {"id": "pref-1", "init_point": "https://mp/init"}}


class _SDKFalso:
    def __init__(self, preferencia):
        self._preferencia = preferencia

    def preference(self):
        return self._preferencia


def _config_mp(monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "MERCADOPAGO_HABILITADO", True, raising=False)
    monkeypatch.setattr(settings, "MERCADOPAGO_ACCESS_TOKEN", "TEST-token",
                        raising=False)
    monkeypatch.setattr(settings, "MERCADOPAGO_MODO", "test", raising=False)
    monkeypatch.setattr(settings, "MERCADOPAGO_WEBHOOK_SECRET", "secreto",
                        raising=False)
    monkeypatch.setattr(settings, "MERCADOPAGO_BACK_URL_BASE", "https://app.test/",
                        raising=False)
    monkeypatch.setattr(settings, "MERCADOPAGO_NOTIFICATION_URL", "", raising=False)
    monkeypatch.setattr(settings, "MERCADOPAGO_TEST_BUYER_EMAIL", "", raising=False)


def test_preferencia_de_membresia_vence_a_los_10_minutos(monkeypatch):
    _config_mp(monkeypatch)
    pref = _PreferenciaFalsa()
    monkeypatch.setitem(mp._SDK_CACHE, "TEST-token", _SDKFalso(pref))

    mp.crear_preferencia(pago=_pago(), titulo="Plan Promo",
                         vigencia_minutos=svc.MINUTOS_LINK_MP)

    payload = pref.payload
    assert payload["expires"] is True
    desde = datetime.fromisoformat(payload["expiration_date_from"])
    hasta = datetime.fromisoformat(payload["expiration_date_to"])
    assert desde.tzinfo is not None and hasta.tzinfo is not None, (
        "ISO 8601 con zona horaria de Chile")
    assert desde.utcoffset() == hasta.utcoffset()
    assert hasta - desde == timedelta(minutes=10)
    assert svc.MINUTOS_LINK_MP == 10


def test_preferencia_del_bazar_no_lleva_vencimiento(monkeypatch):
    _config_mp(monkeypatch)
    pref = _PreferenciaFalsa()
    monkeypatch.setitem(mp._SDK_CACHE, "TEST-token", _SDKFalso(pref))

    mp.crear_preferencia(pago=_pago(concepto="bazar"), titulo="Polera x1")

    assert "expires" not in pref.payload
    assert "expiration_date_from" not in pref.payload
    assert "expiration_date_to" not in pref.payload


def test_el_servicio_pide_la_vigencia_solo_para_membresia(monkeypatch):
    capturado = []

    def falso(*, pago, titulo, email="", rut="", excluir_medios=(),
              vigencia_minutos=None):
        capturado.append({"concepto": pago.concepto, "titulo": titulo,
                          "vigencia": vigencia_minutos})
        return "pref-1", "https://mp/init"

    monkeypatch.setattr(svc.mp, "crear_preferencia", falso)

    for pago in (_pago(concepto="membresia"), _pago(concepto="bazar")):
        svc._crear_preferencia(_DBFalsa(pago=pago), pago, titulo="X")

    assert [(c["concepto"], c["vigencia"]) for c in capturado] == [
        ("membresia", 10),
        ("bazar", None),
    ]


# ── h) Tras 10 min vence el intento y se puede reintentar ────────────────────
class _DBBloqueo:
    """DB mínima del guard: sin solicitudes pendientes y con los pagos dados."""

    def __init__(self, pagos=()):
        self._pagos = list(pagos)

    def query(self, modelo):  # noqa: ARG002
        pagos = self._pagos

        class _Q:
            def filter(self, *a, **k):  # noqa: ARG002
                return self

            def order_by(self, *a, **k):  # noqa: ARG002
                return self

            def first(self):
                return None

            def all(self):
                return pagos

        return _Q()


def test_a_los_9_min_sigue_bloqueado_y_a_los_10_se_puede_reintentar():
    """Mientras el link de MP siga vivo (10 min) no se abre otro checkout; al
    vencer, el intento se cierra y el alumno puede pedir un cobro nuevo."""
    assert svc.MINUTOS_LINK_MP == 10
    assert svc.MINUTOS_GUARD_MEMBRESIA == svc.MINUTOS_LINK_MP

    pago_9 = _pago(estado="iniciado")
    pago_9.created_at = AHORA - timedelta(minutes=9)
    assert svc.bloqueo_solicitud_en_curso(
        _DBBloqueo([pago_9]), tenant_id=TENANT, alumno_id=7,
        ahora=AHORA) == "pago_en_curso"
    assert svc.pago_vencido(pago_9, ahora=AHORA) is False

    pago_10 = _pago(estado="iniciado")
    pago_10.created_at = AHORA - timedelta(minutes=10)
    assert svc.bloqueo_solicitud_en_curso(
        _DBBloqueo([pago_10]), tenant_id=TENANT, alumno_id=7, ahora=AHORA) is None
    assert svc.pago_vencido(pago_10, ahora=AHORA) is True
