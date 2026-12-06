"""Monto del cobro recurrente distinto al precio del plan (hallazgo #16 / D4).

REGLA APROBADA (D4): si el monto de un cobro recurrente NO coincide con el precio
del plan, el cobro NO renueva el periodo. Se registra el pago (la plata entró), se
deja `renovacion_aplicada=false` con `renovacion_motivo="monto_no_coincide"` y se
avisa a los admins del box con el mecanismo que ya existe
(`notificaciones_panel.notificar_admins_del_tenant`, el mismo que usa
`services/pagos._alertar_admins`).

Sin base y sin red: la sesión es un doble y `renovar_cobro_aprobado` /
`notificar_admins_del_tenant` / los avisos al alumno están mockeados, así que lo que
se verifica es la DECISIÓN (¿renueva o no?) y lo que queda escrito.

Correr (aislado, sin servidor ni suite completa):
    cd backend && py -3.12 -m pytest tests/test_cobro_monto_distinto.py -q --noconftest
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.models.pago import Pago                        # noqa: E402
from app.models.plan import Plan                        # noqa: E402
from app.models.suscripcion import (                    # noqa: E402
    EstadoSuscripcion, Suscripcion,
)
from app.models.transaccion_financiera import TransaccionFinanciera  # noqa: E402
from app.models.usuario import Usuario                  # noqa: E402
from app.services import suscripciones_mp               # noqa: E402

TENANT = 1
ALUMNO = 55
SUSCRIPCION = 77
PLAN_ID = 3
PRECIO_PLAN = 44000
AHORA = datetime.now(timezone.utc)


class _Consulta:
    """Cadena de query de mentira: todo devuelve `resultado`."""

    def __init__(self, resultado=None):
        self._resultado = resultado

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def join(self, *args, **kwargs):
        return self

    def populate_existing(self):
        return self

    def with_for_update(self):
        return self

    def first(self):
        return self._resultado


class _SesionFalsa:
    """Responde por entidad: suscripción, plan, usuario y "otro cobro aprobado"."""

    def __init__(self, *, suscripcion, plan, usuario,
                 pago_existente=None, otro_aprobado=None):
        self.suscripcion = suscripcion
        self.plan = plan
        self.usuario = usuario
        self.pago_existente = pago_existente
        self.otro_aprobado = otro_aprobado
        self.agregados = []
        self.commits = 0
        self.rollbacks = 0

    def query(self, modelo):
        entidad = getattr(modelo, "class_", modelo)
        if entidad is Suscripcion:
            return _Consulta(self.suscripcion)
        if entidad is Plan:
            return _Consulta(self.plan)
        if entidad is Usuario:
            return _Consulta(self.usuario)
        if entidad is Pago:
            # `query(Pago.id)` = ¿hay otro cobro aprobado?; `query(Pago)` = la fila.
            return _Consulta(self.otro_aprobado if modelo is not Pago
                             else self.pago_existente)
        if entidad is TransaccionFinanciera:
            return _Consulta(None)      # el ingreso en caja todavía no existe
        return _Consulta(None)

    def add(self, objeto):
        self.agregados.append(objeto)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


def _suscripcion(*, inicio=None):
    return Suscripcion(
        id=SUSCRIPCION, tenant_id=TENANT, usuario_id=ALUMNO, plan_id=PLAN_ID,
        estado=EstadoSuscripcion.activo,
        creditos_totales=8, creditos_disponibles=8,
        fecha_inicio=inicio or (AHORA - timedelta(days=20)),
        fecha_expiracion=AHORA + timedelta(days=10),
        mp_preapproval_id="preap-1", mp_estado="authorized",
        mp_sincronizado_en=AHORA)


def _plan(precio=PRECIO_PLAN):
    return SimpleNamespace(id=PLAN_ID, tenant_id=TENANT, nombre="Plan Mensual",
                           creditos=8, es_ilimitado=False, precio_clp=precio,
                           duracion_dias=30)


def _cobro(monto):
    """`authorized_payment` aprobado HOY (fuera de la ventana del primer cobro)."""
    return {
        "id": "cobro-1",
        "preapproval_id": "preap-1",
        "status": "processed",
        "transaction_amount": monto,
        "currency_id": "CLP",
        "date_created": (AHORA - timedelta(days=20)).isoformat(),
        "payment": {"id": "555", "status": "approved",
                    "status_detail": "accredited", "payment_method_id": "visa",
                    "payment_type_id": "credit_card",
                    "date_approved": AHORA.isoformat()},
    }


@pytest.fixture
def espia_renovacion(monkeypatch):
    """Sustituye la renovación (necesita SQL real) y cuenta las llamadas."""
    llamadas = []

    def falso(db, pago, suscripcion):
        llamadas.append(pago)
        suscripciones_mp._marcar_renovacion(pago, aplicada=True)
        return {"fecha_expiracion": AHORA + timedelta(days=30),
                "creditos_disponibles": 8, "reactivada": False}

    monkeypatch.setattr(suscripciones_mp, "renovar_cobro_aprobado", falso)
    return llamadas


@pytest.fixture
def espia_admin(monkeypatch):
    """Captura el aviso a los admins (`notificar_admins_del_tenant`)."""
    avisos = []

    def falso(db, tenant_id, tipo, mensaje, **kwargs):
        avisos.append({"tenant_id": tenant_id, "tipo": tipo, "mensaje": mensaje})
        return 2          # el box tiene dos admins

    monkeypatch.setattr(suscripciones_mp, "notificar_admins_del_tenant", falso)
    return avisos


@pytest.fixture(autouse=True)
def _avisos_al_alumno(monkeypatch):
    """La campana y el correo del alumno no son parte de este hallazgo."""
    monkeypatch.setattr(suscripciones_mp, "notificar_alumno",
                        lambda *a, **k: None)
    monkeypatch.setattr(suscripciones_mp, "_enviar_correo_aviso",
                        lambda *a, **k: None)


def _sesion(**extra):
    return _SesionFalsa(suscripcion=_suscripcion(), plan=_plan(),
                        usuario=SimpleNamespace(id=ALUMNO, nombre="Alumna",
                                                correo="alumna@test.com"),
                        **extra)


# ── La regla en `procesar_cobro` ────────────────────────────────────────────
def _pagos_de(sesion):
    return [o for o in sesion.agregados if isinstance(o, Pago)]


def test_monto_igual_al_plan_renueva(espia_renovacion, espia_admin):
    """Camino feliz: el monto es el del plan ⇒ renueva y NO avisa al admin."""
    sesion = _sesion()

    resultado = suscripciones_mp.procesar_cobro(sesion, _cobro(PRECIO_PLAN))

    assert resultado == "cobro_registrado"
    assert len(espia_renovacion) == 1, "con el monto correcto tiene que renovar"
    assert espia_admin == []
    pago = _pagos_de(sesion)[0]
    assert pago.monto_clp == PRECIO_PLAN
    assert pago.detalle_json["renovacion_aplicada"] is True


def test_monto_distinto_no_renueva_y_avisa_al_admin(espia_renovacion,
                                                    espia_admin):
    """D4: monto distinto ⇒ pago registrado, marca con motivo y aviso al admin."""
    sesion = _sesion()

    resultado = suscripciones_mp.procesar_cobro(sesion, _cobro(50000))

    assert resultado == "monto_no_coincide"
    assert espia_renovacion == [], "con otro monto NO puede renovar"
    pago = _pagos_de(sesion)[0]
    assert pago.monto_clp == 50000            # el pago se registra igual
    assert pago.estado == "aprobado"
    assert pago.detalle_json["renovacion_aplicada"] is False
    assert pago.detalle_json["renovacion_motivo"] == "monto_no_coincide"
    # Aviso al admin, con el mecanismo existente y los dos montos en el texto.
    assert len(espia_admin) == 1
    assert espia_admin[0]["tenant_id"] == TENANT
    assert espia_admin[0]["tipo"] == "monto_no_coincide"
    assert "$50.000" in espia_admin[0]["mensaje"]
    assert "$44.000" in espia_admin[0]["mensaje"]
    assert "NO se renovó" in espia_admin[0]["mensaje"]


def test_el_tipo_del_aviso_entra_en_la_columna(espia_admin):
    """`notificaciones.tipo` es VARCHAR(20): el tipo no puede pasarse."""
    from app.models.notificacion import Notificacion

    tipo = suscripciones_mp.TIPO_AVISO_ADMIN_MONTO_NO_COINCIDE
    assert tipo == "monto_no_coincide"
    assert len(tipo) <= Notificacion.__table__.c.tipo.type.length


# ── La comparación de montos ────────────────────────────────────────────────
@pytest.mark.parametrize("monto,precio,esperado", [
    (44000, 44000, True),
    (50000, 44000, False),
    (43999, 44000, False),
    (0, 0, True),
    (44000, 0, False),          # el plan gratis no puede cobrar un mes
    ("44000", 44000, True),     # MP manda strings: se normaliza con `monto_clp`
])
def test_el_monto_tiene_que_ser_el_del_plan(monto, precio, esperado):
    sesion = _SesionFalsa(suscripcion=_suscripcion(), plan=_plan(precio),
                          usuario=SimpleNamespace(id=ALUMNO))

    assert suscripciones_mp._monto_coincide_con_el_plan(
        sesion, _suscripcion(), monto) is esperado


def test_sin_plan_legible_no_se_bloquea_la_renovacion():
    """Sin plan no hay contra qué comparar: la deja pasar (`RenovacionSinPlan` corta)."""
    sesion = _SesionFalsa(suscripcion=_suscripcion(), plan=None,
                          usuario=SimpleNamespace(id=ALUMNO))

    assert suscripciones_mp._monto_coincide_con_el_plan(
        sesion, _suscripcion(), 50000) is True


# ── La marca y el aviso son idempotentes ────────────────────────────────────
def test_el_aviso_se_manda_una_sola_vez_por_cobro(espia_admin):
    pago = Pago(id=9, tenant_id=TENANT, usuario_id=ALUMNO, concepto="membresia",
                referencia_tipo="suscripcion", referencia_id=SUSCRIPCION,
                monto_clp=50000, estado="aprobado",
                external_reference="ap:cobro-1", detalle_json={})
    sesion = _sesion()

    primero = suscripciones_mp._marcar_monto_no_coincide(
        sesion, pago, _suscripcion(), 50000)
    segundo = suscripciones_mp._marcar_monto_no_coincide(
        sesion, pago, _suscripcion(), 50000)

    assert (primero, segundo) == (True, False)
    assert len(espia_admin) == 1, "un reintento de MP no repite la campana"
    assert pago.detalle_json["renovacion_motivo"] == "monto_no_coincide"


# ── Red de seguridad: la conciliación diaria tampoco renueva ────────────────
def test_renovar_cobro_aprobado_no_renueva_si_el_monto_no_coincide(
        monkeypatch, espia_admin):
    """La función es el punto ÚNICO de la renovación: también filtra el monto."""
    llamadas = []
    monkeypatch.setattr(suscripciones_mp, "_renovar_por_cobro_aprobado",
                        lambda *a, **k: llamadas.append("renovar"))

    pago = Pago(id=9, tenant_id=TENANT, usuario_id=ALUMNO, concepto="membresia",
                referencia_tipo="suscripcion", referencia_id=SUSCRIPCION,
                monto_clp=50000, estado="aprobado",
                external_reference="ap:cobro-1",
                detalle_json={"renovacion_aplicada": False})
    sesion = _sesion(pago_existente=pago)

    resultado = suscripciones_mp.renovar_cobro_aprobado(
        sesion, pago, _suscripcion())

    assert resultado == {"monto_no_coincide": True}
    assert llamadas == []      # ni siquiera intentó renovar
    assert pago.detalle_json["renovacion_aplicada"] is False
    assert pago.detalle_json["renovacion_motivo"] == "monto_no_coincide"
