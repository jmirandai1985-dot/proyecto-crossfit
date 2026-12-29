"""Aviso de pagos aprobados en Mercado Pago que el sistema no aplicó (INTEGRACION).

Cubre, contra la base de TEST y con Mercado Pago MOCKEADO (sin llamadas reales):
  * un pago local `expirado` (cerrado y no aprobado) que MP muestra `approved`
    genera UN aviso en la campana del admin del box, con alumno, monto, fecha y
    motivo; el pago NO se modifica y no se crea ningún evento ni suscripción;
  * una segunda corrida no duplica el aviso (idempotencia por `[pago:<id>]`) y
    no vuelve a consultar Mercado Pago;
  * una falla de Mercado Pago (timeout/ErrorMercadoPago) se loguea como warning
    y no tumba el job: se sigue con el pago siguiente y ese sí queda avisado.

Correr (Jebbus, con la base TEST):
    cd backend && ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest \
        tests/test_reconciliar_pagos_avisos_integracion.py -q -rs
"""
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text

_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.core.config import is_test_db_url, settings                  # noqa: E402
from app.models.notificacion import Notificacion                     # noqa: E402
from app.models.pago import Pago, PagoEvento                         # noqa: E402
from app.services import mercadopago_cliente as mp                   # noqa: E402
from maintenance import reconciliar_pagos as job                     # noqa: E402

pytestmark = pytest.mark.skipif(
    not is_test_db_url(settings.DATABASE_URL),
    reason="Integracion: necesita la base de TEST (ENVIRONMENT=test)",
)

TIPO = "pago_aprobado_no_aplicado"


@pytest.fixture()
def db():
    from app.db.database import SessionLocal
    sesion = SessionLocal()
    try:
        yield sesion
    finally:
        sesion.close()


@pytest.fixture()
def escenario(db):
    """Tenant propio con un admin activo y un alumno. Se borra al final."""
    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}"
    tenant_id = db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :p, true, now()) RETURNING id"""),
        {"n": f"Box avisos {sufijo}", "s": f"box-avisos-{sufijo}".lower(),
         "p": str(uuid.uuid4())}).scalar()
    admin_id = db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, created_at)
        VALUES (:t, :r, :nom, :c, 'x', 'administrador', true, 'activo', now())
        RETURNING id"""),
        {"t": tenant_id, "r": uuid.uuid4().hex[:10],
         "nom": f"Admin Avisos {sufijo}",
         "c": f"avisos.admin.{sufijo}@test.local"}).scalar()
    alumno_id = db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, created_at)
        VALUES (:t, :r, :nom, :c, 'x', 'alumno', true, 'activo', now())
        RETURNING id"""),
        {"t": tenant_id, "r": uuid.uuid4().hex[:10],
         "nom": f"Alumno Integracion {sufijo}",
         "c": f"avisos.alumno.{sufijo}@test.local"}).scalar()
    db.commit()
    datos = {"tenant_id": tenant_id, "admin_id": admin_id,
             "alumno_id": alumno_id, "sufijo": sufijo}
    try:
        yield datos
    finally:
        db.rollback()
        try:
            db.execute(text("DELETE FROM notificaciones "
                            "WHERE alumno_id IN (:a, :b)"),
                       {"a": admin_id, "b": alumno_id})
            db.execute(text("DELETE FROM pagos_eventos WHERE tenant_id = :t"),
                       {"t": tenant_id})
            db.execute(text("DELETE FROM pagos WHERE tenant_id = :t"),
                       {"t": tenant_id})
            db.execute(text("DELETE FROM usuarios WHERE tenant_id = :t"),
                       {"t": tenant_id})
            db.execute(text("DELETE FROM tenants WHERE id = :t"),
                       {"t": tenant_id})
            db.commit()
        except Exception:  # noqa: BLE001 - limpieza best-effort
            db.rollback()


def _pago(db, esc, *, estado="expirado", monto=45000, created_at=None):
    pago = Pago(
        tenant_id=esc["tenant_id"], usuario_id=esc["alumno_id"],
        concepto="membresia", monto_clp=monto, moneda="CLP",
        estado=estado, proveedor="mercadopago", origen="mercadopago",
        external_reference=str(uuid.uuid4()),
        created_at=created_at or datetime.now(timezone.utc),
    )
    db.add(pago)
    db.commit()
    db.refresh(pago)
    return pago


def _aprobado(pago, payment_id, *, fecha="2026-12-28T11:05:00.000-03:00"):
    return {
        "id": payment_id, "status": "approved", "status_detail": "accredited",
        "transaction_amount": pago.monto_clp,
        "external_reference": pago.external_reference,
        "date_approved": fecha, "payment_method_id": "visa",
        "payment_type_id": "credit_card",
    }


def _avisos(db, admin_id):
    db.expire_all()
    return (db.query(Notificacion)
            .filter(Notificacion.alumno_id == admin_id,
                    Notificacion.tipo == TIPO)
            .order_by(Notificacion.id)
            .all())


def test_pago_aprobado_en_mp_no_aplicado_genera_un_aviso(
        db, escenario, monkeypatch):
    pago = _pago(db, escenario, estado="expirado")
    llamadas = []

    def buscar(ref):
        llamadas.append(ref)
        return [_aprobado(pago, 910000001)]

    monkeypatch.setattr(mp, "buscar_pagos", buscar)

    informe = job.avisar_pagos_aprobados_no_aplicados(db)

    assert informe["avisados"] == 1
    assert informe["errores"] == 0
    assert llamadas == [pago.external_reference]
    avisos = _avisos(db, escenario["admin_id"])
    assert len(avisos) == 1, "un solo admin activo en el box -> un aviso"
    mensaje = avisos[0].mensaje
    assert f"[pago:{pago.id}]" in mensaje
    assert f"Alumno Integracion {escenario['sufijo']}" in mensaje
    assert "45.000" in mensaje
    assert "28/12/2026" in mensaje
    assert "expirado" in mensaje

    # La pasada es SOLO-AVISO: el pago no se aplica ni cambia de estado.
    db.expire_all()
    pago_db = db.query(Pago).filter(Pago.id == pago.id).one()
    assert pago_db.estado == "expirado"
    assert pago_db.payment_id is None
    assert db.query(PagoEvento).filter(
        PagoEvento.pago_id == pago.id).count() == 0


def test_segunda_corrida_no_duplica_el_aviso(db, escenario, monkeypatch):
    pago = _pago(db, escenario, estado="rechazado")
    llamadas = []

    def buscar(ref):
        llamadas.append(ref)
        return [_aprobado(pago, 910000002)]

    monkeypatch.setattr(mp, "buscar_pagos", buscar)

    primera = job.avisar_pagos_aprobados_no_aplicados(db)
    assert primera["avisados"] == 1
    assert len(llamadas) == 1

    segunda = job.avisar_pagos_aprobados_no_aplicados(db)
    assert segunda["avisados"] == 0
    assert segunda["ya_avisados"] == 1
    assert len(llamadas) == 1, "si ya está avisado no vuelve a consultar MP"
    assert len(_avisos(db, escenario["admin_id"])) == 1


def test_falla_de_mp_no_tumba_el_job_y_sigue_con_el_siguiente(
        db, escenario, monkeypatch, caplog):
    base = datetime.now(timezone.utc)
    pago_falla = _pago(db, escenario, estado="expirado",
                       created_at=base - timedelta(minutes=2))
    pago_ok = _pago(db, escenario, estado="cancelado",
                    created_at=base - timedelta(minutes=1))

    def buscar(ref):
        if ref == pago_falla.external_reference:
            raise mp.ErrorMercadoPago("timeout simulado")
        return [_aprobado(pago_ok, 910000003)]

    monkeypatch.setattr(mp, "buscar_pagos", buscar)

    with caplog.at_level("WARNING"):
        informe = job.avisar_pagos_aprobados_no_aplicados(db)

    assert informe["errores"] == 1
    assert informe["avisados"] == 1
    assert "fallo al consultar MP" in caplog.text
    avisos = _avisos(db, escenario["admin_id"])
    assert len(avisos) == 1
    assert f"[pago:{pago_ok.id}]" in avisos[0].mensaje

