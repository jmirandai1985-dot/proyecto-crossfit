"""Avisa al admin de las suscripciones ATASCADAS en `pendiente` (punto B2).

POR QUÉ EXISTE
--------------
Una suscripción nace `pendiente` al crear el `preapproval` de Mercado Pago
(`suscripciones_mp.crear_suscripcion_mp`) y sólo el webhook la mueve. Si el aviso se
pierde, si el alumno abandona el checkout o si MP deja el `preapproval` colgado, la
fila se queda `pendiente` sin que nadie se entere: el alumno no tiene acceso, el box
no cobra y el índice único parcial 082 le impide volver a intentar el alta.

`cerrar_pendientes_por_silencio` (punto B) ya resuelve las que MP canceló/pausó; este
servicio cubre el resto: las que MP todavía tiene vivas o en un estado que no cierra.
NO decide nada por el admin: sólo le avisa para que mire.

REGLA (mismo umbral que `cerrar_pendientes_por_silencio`)
---------------------------------------------------------
"Atascada" = `estado = 'pendiente'` y **más de 7 días** desde `created_at`
(`DIAS_POR_DEFECTO`). El enum `EstadoSuscripcion` no tiene `en_proceso`: el estado
"en proceso" de una suscripción ES `pendiente` (creada, esperando la autorización de
MP). `en_proceso` sólo existe en `pagos`.

QUÉ HACE Y QUÉ NO
-----------------
  * NO cambia estados, NO toca `pagos`, NO llama a Mercado Pago y NO borra nada;
  * avisa UNA sola vez por suscripción; la marca es la propia `Notificacion` creada
    (`tipo = "susc_atascada"` y el token `[sus:<id>]` en el mensaje). Es a propósito:
    `suscripciones` no tiene columna libre (ni JSON) donde dejar la marca y este
    cambio no agrega migraciones; la notificación es el registro que el admin ve, así
    que "ya avisé" y "hay un aviso en el panel" son la misma cosa;
  * si el box no tiene admins activos no se crea nada (`notificar_admins_del_tenant`
    devuelve 0) y la suscripción se reintenta en la próxima pasada;
  * un error en UNA fila no aborta el lote: se cuenta en `errores` y se sigue.

Lo corre `maintenance/avisar_suscripciones_atascadas.py`.
"""
import logging
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from app.models.notificacion import Notificacion
from app.models.suscripcion import EstadoSuscripcion, Suscripcion
from app.services import notificaciones_panel
from app.utils.santiago import ahora_santiago, fecha_chile

logger = logging.getLogger(__name__)

# Mismo umbral que `cerrar_pendientes_por_silencio` (regla de negocio de Jebbus).
DIAS_POR_DEFECTO = 7

# `notificaciones.tipo` es VARCHAR(20): "susc_atascada" son 13 caracteres.
TIPO_AVISO_SUSCRIPCION_ATASCADA = "susc_atascada"

# El enum no tiene `en_proceso`: `pendiente` ES la suscripción "en proceso".
ESTADOS_ATASCADOS = (EstadoSuscripcion.pendiente,)


def token_de_aviso(suscripcion_id) -> str:
    """Token estable que identifica la suscripción DENTRO del mensaje del aviso."""
    return f"[sus:{int(suscripcion_id)}]"


def aviso_ya_enviado(db: Session, suscripcion_id) -> bool:
    """¿Ya hay un aviso de atasco para ESTA suscripción?

    Se busca en `notificaciones` (la marca vive en el propio aviso, ver el
    docstring del módulo). Cuenta cualquier fila, aunque el admin ya la haya
    marcado como leída o la haya eliminado del panel: el aviso YA se dio.
    """
    return db.query(Notificacion.id).filter(
        Notificacion.tipo == TIPO_AVISO_SUSCRIPCION_ATASCADA,
        Notificacion.mensaje.contains(token_de_aviso(suscripcion_id),
                                      autoescape=True),
    ).first() is not None


def mensaje_de_aviso(suscripcion: Suscripcion, *, dias: int,
                     ahora: Optional[datetime] = None) -> str:
    """Texto del aviso: qué suscripción, de quién y desde cuándo (días de Chile)."""
    ahora = ahora or ahora_santiago()
    creada = fecha_chile(suscripcion.created_at)
    desde = creada.strftime("%d/%m/%Y") if creada else "?"
    dias_dentro = (ahora.date() - creada).days if creada else int(dias)
    return (
        f"La suscripción {token_de_aviso(suscripcion.id)} "
        f"(alumno #{suscripcion.usuario_id}, plan #{suscripcion.plan_id}) lleva "
        f"{max(dias_dentro, int(dias))} días en 'pendiente' (desde el {desde}) sin "
        f"autorizarse en Mercado Pago. El alumno no tiene acceso y el cobro "
        f"automático no arrancó: revisa si terminó el checkout o cancélala.")


def suscripciones_atascadas(db: Session, *, tenant_id: Optional[int] = None,
                            dias: int = DIAS_POR_DEFECTO,
                            ahora: Optional[datetime] = None) -> list:
    """Suscripciones `pendiente` con más de `dias` días desde `created_at`."""
    ahora = ahora or ahora_santiago()
    corte = ahora - timedelta(days=max(int(dias), 1))
    consulta = db.query(Suscripcion).filter(
        Suscripcion.estado.in_(ESTADOS_ATASCADOS),
        Suscripcion.created_at <= corte,
    )
    if tenant_id is not None:
        consulta = consulta.filter(Suscripcion.tenant_id == tenant_id)
    return consulta.order_by(Suscripcion.id).all()


def avisar_suscripciones_atascadas(db: Session, *, tenant_id: Optional[int] = None,
                                   dias: int = DIAS_POR_DEFECTO,
                                   ahora: Optional[datetime] = None) -> dict:
    """Avisa a los admins de cada suscripción atascada (una sola vez por fila).

    Devuelve el resumen del lote: `candidatas` (las que entraron), `avisadas`
    (aviso creado en esta pasada), `ya_avisadas` (tenían la marca) y `errores`.
    NO cambia estados ni commitea dentro del bucle: cierra una sola transacción al
    final. Si el commit falla se revierte y el lote cuenta como error.
    """
    ahora = ahora or ahora_santiago()
    resumen = {"candidatas": 0, "avisadas": 0, "ya_avisadas": 0, "errores": 0}
    try:
        pendientes = suscripciones_atascadas(
            db, tenant_id=tenant_id, dias=dias, ahora=ahora)
    except Exception:
        logger.exception("Suscripciones atascadas: no se pudo leer la lista")
        resumen["errores"] += 1
        return resumen
    resumen["candidatas"] = len(pendientes)

    creados = 0
    for suscripcion in pendientes:
        try:
            if aviso_ya_enviado(db, suscripcion.id):
                resumen["ya_avisadas"] += 1
                continue
            avisos = notificaciones_panel.notificar_admins_del_tenant(
                db, suscripcion.tenant_id, TIPO_AVISO_SUSCRIPCION_ATASCADA,
                mensaje_de_aviso(suscripcion, dias=dias, ahora=ahora),
                commit=False)
        except Exception:
            resumen["errores"] += 1
            logger.exception(
                "Suscripciones atascadas: falló el aviso de la suscripción #%s",
                suscripcion.id)
            db.rollback()
            continue
        if not avisos:
            # Box sin admins ACTIVOS: no hay a quién avisar y no queda marca, así
            # que se reintenta en la próxima pasada.
            logger.info(
                "Suscripciones atascadas: el box %s no tiene admins activos para "
                "avisar de la suscripción #%s",
                suscripcion.tenant_id, suscripcion.id)
            continue
        creados += avisos
        resumen["avisadas"] += 1

    if creados:
        try:
            db.commit()
        except Exception:
            resumen["errores"] += 1
            resumen["avisadas"] = 0
            db.rollback()
            logger.exception(
                "Suscripciones atascadas: no se pudo guardar el lote de avisos")
            return resumen

    logger.info(
        "Suscripciones atascadas: %s candidatas, %s avisadas, %s ya avisadas, "
        "%s errores", resumen["candidatas"], resumen["avisadas"],
        resumen["ya_avisadas"], resumen["errores"])
    return resumen
