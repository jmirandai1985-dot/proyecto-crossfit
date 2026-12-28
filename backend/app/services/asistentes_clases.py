"""Asistentes (quién reservó) por clase — grilla móvil de reserva del alumno.

POR QUÉ EXISTE: la tarjeta de la grilla móvil muestra quién va a la clase
("Camila Rojas va") y, al tocar la fila, la lista completa de nombres. Todo el
rango se resuelve en UNA sola consulta (sin N+1) para las clases del box.

Reglas de datos y privacidad:
  · Cada asistente viaja SOLO con `alumno_id` y `nombre`: nunca correo, teléfono,
    RUT ni otro dato personal.
  · Solo reservas VIGENTES: la MISMA lista de estados que usa el resto de la app
    (`app.api.v1.asistencia` y `app.services.asistencia_service`), no una nueva.
  · Las cuentas `es_prueba = true` se excluyen, salvo el propio usuario que
    consulta (así se ve "Tú" en las clases donde reservó).
  · Los usuarios anonimizados (`anonimizado_en` no nulo, retención B8) se
    excluyen siempre.
  · El `tenant_id` sale SIEMPRE del token: lo pasa el endpoint.
  · Orden: `fecha_reserva` ascendente (orden de llegada a la clase).
"""
from datetime import date

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.clase import Clase
from app.models.reserva import Reserva
from app.models.usuario import Usuario
# Mismo criterio de "reserva vigente" que `app/api/v1/asistencia.py` y
# `app/services/asistencia_service.py` (confirmada / completada). No se escribe
# una segunda lista: se importa la que ya existe.
from app.services.asistencia_service import ESTADOS_VALIDOS as ESTADOS_RESERVA_VIGENTES

# Tope del rango que la grilla puede pedir de una sola vez. La semana de la
# grilla móvil son 7 días; 14 deja margen para dos semanas sin abrir la puerta a
# un barrido completo de la tabla.
MAX_DIAS_RANGO = 14


def validar_rango_asistentes(desde: date, hasta: date) -> None:
    """Valida el rango `[desde, hasta]` (ambos inclusive).

    Función PURA (sin BD): la usa el endpoint para responder 422 con un mensaje
    claro en español. Lanza `ValueError` cuando el rango no sirve.
    """
    if desde is None or hasta is None:
        raise ValueError("Debes indicar fecha_desde y fecha_hasta.")
    if hasta < desde:
        raise ValueError("La fecha hasta no puede ser anterior a la fecha desde.")
    dias = (hasta - desde).days + 1
    if dias > MAX_DIAS_RANGO:
        raise ValueError(
            f"El rango de fechas no puede superar los {MAX_DIAS_RANGO} días.")


def asistentes_por_clase(db: Session, tenant_id: int, desde: date, hasta: date,
                         usuario_actual_id: int) -> dict[int, list[dict]]:
    """`{clase_id: [{"alumno_id": int, "nombre": str}, ...]}` de las reservas
    vigentes de las clases del box con `fecha` entre `desde` y `hasta`.

    Una sola consulta: clases, reservas y usuarios se unen y ordenan en la BD.
    """
    filas = (
        db.query(Reserva.clase_id, Usuario.id, Usuario.nombre)
        .join(Clase, Clase.id == Reserva.clase_id)
        .join(Usuario, Usuario.id == Reserva.alumno_id)
        .filter(
            Reserva.tenant_id == tenant_id,
            Clase.tenant_id == tenant_id,
            Usuario.tenant_id == tenant_id,
            Clase.fecha >= desde,
            Clase.fecha <= hasta,
            Reserva.estado.in_(ESTADOS_RESERVA_VIGENTES),
            Usuario.anonimizado_en.is_(None),
            or_(
                Usuario.es_prueba.is_(False),
                Usuario.id == usuario_actual_id,
            ),
        )
        .order_by(Reserva.fecha_reserva.asc(), Reserva.id.asc())
        .all()
    )

    asistentes: dict[int, list[dict]] = {}
    vistos: set[tuple[int, int]] = set()
    for clase_id, alumno_id, nombre in filas:
        # El índice único parcial ya impide dos reservas vivas del mismo alumno
        # en la misma clase; el dedupe es la red por si el dato viene de antes.
        clave = (clase_id, alumno_id)
        if clave in vistos:
            continue
        vistos.add(clave)
        asistentes.setdefault(int(clase_id), []).append(
            {"alumno_id": int(alumno_id), "nombre": nombre}
        )
    return asistentes
