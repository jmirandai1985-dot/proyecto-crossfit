"""Cancelación EN LOTE de reservas de un alumno (suspensión y anulación de plan).

Antes vivía dentro de `suspensiones_service._cancelar_reservas_del_rango`. Ahora
es un helper COMPARTIDO porque la anulación del plan (`anulacion_suscripcion`)
necesita el MISMO efecto sobre las reservas —pasar el estado, bajar el aforo
atómico con `-1` y `WHERE > 0`— cambiando sólo dos cosas:

  * qué reservas entran (cada llamador pasa sus condiciones), y
  * el estado nuevo (`cancelada_por_suspension` o `cancelada_por_anulacion`).

La devolución del crédito es OPCIONAL (`reembolsar_creditos`): la suspensión la
hace (la reserva individual se cancela dentro de un plan que sigue vivo); la
anulación del plan NO (el plan completo se anula, no hay créditos que devolver).

NO hace `commit()`: es parte de la transacción del llamador.
"""
from datetime import datetime

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.estados import no_cancelada
from app.models.clase import Clase
from app.models.reserva import Reserva
from app.services.reservas_service import reembolsar_credito_reserva, ReembolsoTransitorio
from app.utils.santiago import SANTIAGO, ahora_santiago


def cancelar_reservas_en_lote(db: Session, *, tenant_id: int, condiciones: list,
                              estado_nuevo: str,
                              reembolsar_creditos: bool = False) -> int:
    """Cancela las reservas VIVAS que cumplen `condiciones` (tenant + estado).

    Para cada reserva: pasa su `estado` a `estado_nuevo`, baja el aforo de la
    clase con un `-1` atómico sobre la fila (`WHERE asistentes_confirmados > 0`,
    el mismo patrón de la cancelación manual) y, sólo si `reembolsar_creditos`,
    devuelve el crédito con `reembolsar_credito_reserva` (ventana P0-3 de Chile).

    Devuelve cuántas reservas se cancelaron. No hace `commit()`.
    """
    reservas_vivas = (
        db.query(Reserva, Clase)
        .join(Clase, Reserva.clase_id == Clase.id)
        .filter(
            Reserva.tenant_id == tenant_id,
            no_cancelada(Reserva.estado),
            *condiciones,
        )
        .all()
    )

    canceladas = 0
    ahora = ahora_santiago()
    for reserva, clase in reservas_vivas:
        # Transición de estado (reserva que estaba viva pasa a la causa nueva).
        reserva.estado = estado_nuevo

        # Aforo atómico (mismo patrón que `_cancelar_reserva`): `- 1` en la base
        # sobre la fila bloqueada y `WHERE > 0` para no bajar de cero.
        db.execute(
            update(Clase)
            .where(Clase.id == clase.id)
            .where(Clase.asistentes_confirmados > 0)
            .values(asistentes_confirmados=Clase.asistentes_confirmados - 1)
            .execution_options(synchronize_session=False)
        )

        if reembolsar_creditos:
            # Devolución del crédito: MISMA lógica que la cancelación manual
            # (P0-3 de Chile para la ventana de 6h + reembolso por `suscripcion_id`).
            hora_inicio = clase.hora_inicio
            inicio_clase = datetime(
                clase.fecha.year, clase.fecha.month, clase.fecha.day,
                hora_inicio.hour, hora_inicio.minute, tzinfo=SANTIAGO,
            )
            horas_restantes = (inicio_clase - ahora).total_seconds() / 3600
            try:
                reembolsar_credito_reserva(
                    db, tenant_id=tenant_id, reserva=reserva,
                    horas_restantes=horas_restantes,
                )
            except ReembolsoTransitorio:
                # La devolución hizo rollback de TODO el request: la operación no
                # se confirma a medias. El llamador traduce esta excepción a 503.
                db.rollback()
                raise
        canceladas += 1

    return canceladas
