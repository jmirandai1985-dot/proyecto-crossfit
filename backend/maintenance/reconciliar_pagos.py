"""Reconciliación de pagos online (Mercado Pago): webhooks perdidos y expirados.

POR QUÉ EXISTE
--------------
Los webhooks se pierden (deploy justo cuando MP notificaba, timeout, un 503
nuestro). Si el único camino para aplicar un pago fuera el webhook, un alumno que
pagó podría quedarse sin plan y nadie se enteraría. Este job hace tres cosas:

1. **Reconcilia** los pagos ABIERTOS aprobados en Mercado Pago (webhook perdido):
   mira solo pagos de la pasarela (`origen='mercadopago'`), en estado
   `iniciado`/`pendiente`/`en_proceso`, con más de 15 min y con una
   `external_reference` consultable (se excluyen los prefijos de
   `PREFIJOS_REFERENCIA_NO_CONSULTABLES`: cobros manuales y automáticos `ap:`).
   Le pregunta a MP por `external_reference` y, si hay un pago real, lo aplica
   con la MISMA función del webhook (`services/pagos.aplicar_pago`). El evento
   sintético se registra en `pagos_eventos` (`notificacion_id = reconciliacion-<id>`),
   así que un webhook que llegue tarde después no duplica nada. Si un evento
   existente quedó sin procesar (`procesado_en IS NULL`) o en `error`, se
   reprocesa (mismo reintento que el webhook); un fallo de un pago no frena el
   resto. El informe separa `aplicados` (solo cuando el resultado es
   `"aplicado"`) de `otros` (duplicado, monto no coincide, desconocido).
2. **Expira** los pagos que nunca se cobraron (`services/pagos.expirar_pendientes`):
   a los **30 min** un pedido del Bazar se rechaza y su stock vuelve; la
   membresía tiene DOS umbrales: **10 min** para el intento `iniciado` (el alumno
   nunca hizo nada en MP) y **30 min** para un pago REAL
   `pendiente`/`en_proceso` (ya hubo aviso, merece margen). Sin esto, un pedido
   abandonado deja stock bloqueado para siempre. El umbral vive en
   `services/pagos.py` (`MINUTOS_BAZAR` / `MINUTOS_MEMBRESIA` /
   `MINUTOS_LINK_MP`): acá NO se repite.
   `main()` corre la reconciliación ANTES de expirar: un pago aprobado en MP no
   puede cerrarse por vencimiento antes de rescatarse. `iniciado` es el caso que
   más necesita esta red: el checkout existe pero el primer aviso de MP puede
   haberse perdido. Si MP no tiene ningún pago (el alumno nunca hizo nada), no se
   aplica nada y el pago sigue invisible.
3. **Avisa** de los pagos de los últimos 3 días que quedaron CERRADOS y NO
   aprobados localmente (`expirado`, `rechazado`, `cancelado`, `reembolsado`…)
   pero que Mercado Pago ya muestra como `approved`:
   `avisar_pagos_aprobados_no_aplicados` consulta MP por `external_reference`,
   crea UN aviso en la campana de los admins del box (`tipo`
   `pago_aprobado_no_aplicado`, token `[pago:<id>]`) y NO aplica ni activa nada
   (no llama a `aplicar_pago` ni cambia el pago). Es idempotente (no repite el
   aviso del mismo pago), aísla cada pago en su SAVEPOINT y corta a 50 pagos por
   corrida. Esta pasada NO depende de `--aplicar`: corre siempre (sólo escribe
   notificaciones, no toca plata ni planes).

SEGURIDAD
---------
Los pasos 1 y 2 corren con `--dry-run` por DEFAULT: sólo informan lo que harían.
Para aplicarlos de verdad hay que pasar `--aplicar`. Es dinero: el default nunca
escribe pagos ni planes. El paso 3 (solo avisos) corre en ambos modos.

Uso:
    py -3.12 -m maintenance.reconciliar_pagos            (informe + avisos)
    py -3.12 -m maintenance.reconciliar_pagos --aplicar  (aplica + avisos)
"""
import argparse
import logging
import sys
from datetime import timedelta

from sqlalchemy import or_

from app.db.database import SessionLocal
from app.models.pago import Pago, PagoEvento
from app.services import mercadopago_cliente as mp
from app.services import notificaciones_panel
from app.services import pagos as servicio_pagos
from app.utils.santiago import ahora_santiago

logger = logging.getLogger(__name__)

# Un pago recién creado puede tardar en recibir su webhook: se espera antes de
# consultar a MP (evita duplicar trabajo con el webhook que viene en camino).
MINUTOS_ANTES_DE_RECONCILIAR = 15
LIMITE_POR_CORRIDA = 50

# ── Aviso de pagos aprobados en MP que quedaron cerrados sin aplicar ─────────
DIAS_VENTANA_AVISOS = 3
# Estos estados ya los cubre `reconciliar` (paso 2); la pasada de avisos mira
# los CERRADOS no aprobados (expirado / rechazado / cancelado / reembolsado…).
ESTADOS_ABIERTOS_RECONCILIACION = ("iniciado", "pendiente", "en_proceso")
# Cobros manuales y cobros automáticos (`ap:`) no se buscan con
# `mp.buscar_pagos(external_reference)`: no nacieron como Payment de Checkout
# Pro (los manuales usan `manual:<uuid>` o un uuid propio; los automáticos
# tienen su propia conciliación por `authorized_payments`).
PREFIJOS_REFERENCIA_NO_CONSULTABLES = ("manual:", "ap:")


def _debe_reprocesar(evento) -> bool:
    """True si un `PagoEvento` existente quedó sin procesar o en `error`.

    Mismo criterio que el camino del webhook: un evento con `procesado_en IS
    NULL` o `resultado == "error"` se puede reintentar; uno ya procesado con
    otro resultado no se vuelve a tocar.
    """
    return evento is not None and (
        evento.procesado_en is None or evento.resultado == "error")


def _contar_resultado(informe: dict, resultado: str) -> None:
    """Suma el `resultado` de `procesar_notificacion` al informe.

    `aplicados` cuenta SOLO el resultado `"aplicado"`; cualquier otro
    (duplicado, monto_no_coincide, desconocido, ...) va a `otros`.
    """
    if resultado == "aplicado":
        informe["aplicados"] += 1
    else:
        informe["otros"] += 1


def expirar(db, aplicar: bool) -> dict:
    """Cierra los pagos vencidos (o sólo los cuenta, en dry-run)."""
    ahora = ahora_santiago()
    abiertos = db.query(Pago).filter(
        Pago.estado.in_(("iniciado", "pendiente", "en_proceso"))).all()
    candidatos = {"bazar": 0, "membresia": 0}
    for pago in abiertos:
        # El umbral sale del SERVICIO (`pago_vencido`): 30 min Bazar, 5 min el
        # intento `iniciado`, 30 min un pago real `pendiente`/`en_proceso`. Ojo:
        # en `main` se expira ANTES de reconciliar, así que este conteo es
        # informativo — el rescate real de un webhook perdido es el reintento de
        # Mercado Pago (cada 15 min), que aplica el pago igual y avisa a los
        # admins si la solicitud ya estaba expirada (ver `_aplicar_beneficio`).
        if not servicio_pagos.pago_vencido(pago, ahora=ahora):
            continue
        if pago.concepto in candidatos:
            candidatos[pago.concepto] += 1

    if not aplicar:
        return {"candidatos": candidatos, "resultado": None}
    resultado = servicio_pagos.expirar_pendientes(db)
    return {"candidatos": candidatos, "resultado": resultado}


def reconciliar(db, aplicar: bool) -> dict:
    """Busca en MP los pagos que nunca recibieron webhook."""
    corte = ahora_santiago() - timedelta(minutes=MINUTOS_ANTES_DE_RECONCILIAR)
    consulta = db.query(Pago).filter(
        Pago.origen == "mercadopago",
        or_(Pago.estado == "iniciado", Pago.estado == "pendiente",
            Pago.estado == "en_proceso"),
        Pago.created_at <= corte,
        Pago.external_reference.isnot(None),
    )
    # Mismos prefijos que la pasada de avisos: manuales y cobros automáticos
    # (`ap:`) no se consultan con `mp.buscar_pagos(external_reference)`.
    for prefijo in PREFIJOS_REFERENCIA_NO_CONSULTABLES:
        consulta = consulta.filter(~Pago.external_reference.like(f"{prefijo}%"))
    pendientes = (
        consulta.order_by(Pago.created_at).limit(LIMITE_POR_CORRIDA).all()
    )

    informe = {"revisados": len(pendientes), "encontrados": 0,
               "aplicados": 0, "sin_pago": 0, "errores": 0, "otros": 0}
    for pago in pendientes:
        try:
            resultados = mp.buscar_pagos(pago.external_reference)
        except mp.ErrorMercadoPago as error:
            logger.warning("Reconciliación: no se pudo consultar el pago %s: %s",
                           pago.id, error)
            informe["errores"] += 1
            continue
        # Se prefiere el pago aprobado; si no hay, el último que MP reporte.
        aprobados = [r for r in resultados if r.get("status") == "approved"]
        elegido = (aprobados or resultados or [None])[0]
        if not elegido:
            informe["sin_pago"] += 1
            continue
        informe["encontrados"] += 1
        if not aplicar:
            continue

        notificacion_id = f"reconciliacion-{elegido.get('id')}"
        evento = servicio_pagos.registrar_evento(
            db,
            notificacion_id=notificacion_id,
            tipo="payment", recurso_id=str(elegido.get("id")),
            firma_valida=False,
        )
        if evento is None:
            # El evento ya existía (reintento de esta corrida o webhook previo).
            # Si quedó sin procesar o en `error`, se reprocesa igual que el
            # camino del webhook (`procesar_aviso_pago`); si ya está procesado,
            # no se toca.
            evento = db.query(PagoEvento).filter(
                PagoEvento.notificacion_id == notificacion_id).first()
            if not _debe_reprocesar(evento):
                continue
        try:
            resultado = servicio_pagos.procesar_notificacion(db, evento, elegido)
            _contar_resultado(informe, resultado)
        except Exception as error:  # noqa: BLE001 - una fila no frena el resto
            db.rollback()
            logger.error("Reconciliación: fallo al aplicar el pago %s: %s",
                         pago.id, error)
            informe["errores"] += 1
    return informe


def pagos_para_avisar(db, *, ahora, dias: int = DIAS_VENTANA_AVISOS) -> list:
    """Pagos cerrados (no aprobados) de los últimos `dias` con referencia de MP.

    Mira los estados que NO cubre `reconciliar` (expirado, rechazado, cancelado,
    reembolsado…): quedaron cerrados localmente y MP pudo haberlos aprobado
    después. Sólo pagos de la pasarela (`origen='mercadopago'`) con una
    `external_reference` consultable en MP (se excluyen `manual:` y `ap:`).
    """
    corte = ahora - timedelta(days=max(int(dias), 1))
    consulta = db.query(Pago).filter(
        Pago.estado != "aprobado",
        Pago.estado.notin_(ESTADOS_ABIERTOS_RECONCILIACION),
        Pago.created_at >= corte,
        Pago.created_at <= ahora,
        Pago.origen == "mercadopago",
        Pago.external_reference.isnot(None),
    )
    for prefijo in PREFIJOS_REFERENCIA_NO_CONSULTABLES:
        consulta = consulta.filter(~Pago.external_reference.like(f"{prefijo}%"))
    return consulta.order_by(Pago.created_at.desc()).all()


def _resultado_approved(resultados) -> dict | None:
    """Primer resultado de MP con `status == 'approved'`, o None."""
    for resultado in resultados or []:
        if isinstance(resultado, dict) and resultado.get("status") == "approved":
            return resultado
    return None


def avisar_pagos_aprobados_no_aplicados(db, *, ahora=None,
                                         limite: int = LIMITE_POR_CORRIDA) -> dict:
    """Avisa a los admins de pagos aprobados en MP que el sistema no aplicó.

    Pasada SOLO-AVISO (no depende de `--aplicar` y nunca toca `pagos` ni activa
    planes/pedidos): por cada pago cerrado no aprobado de los últimos 3 días
    consulta MP por `external_reference`; si MP lo muestra `approved`, crea el
    aviso en la campana de los admins activos del box (`insertar_avisos_admins`
    dentro de un SAVEPOINT por pago). Es idempotente por pago (marca `[pago:<id>]`
    en el mensaje del aviso, tipo `pago_aprobado_no_aplicado`). Si MP falla o un
    pago da error se loguea un warning y se sigue con el siguiente. Devuelve el
    resumen `{candidatos, revisados, avisados, ya_avisados, sin_pago_aprobado,
    sin_admins, omitidos_por_tope, errores}`.
    """
    ahora = ahora or ahora_santiago()
    informe = {"candidatos": 0, "revisados": 0, "avisados": 0,
               "ya_avisados": 0, "sin_pago_aprobado": 0, "sin_admins": 0,
               "omitidos_por_tope": 0, "errores": 0}
    try:
        candidatos = pagos_para_avisar(db, ahora=ahora)
    except Exception as error:  # noqa: BLE001 - el job nunca cae por la lectura
        db.rollback()
        logger.warning("Avisos MP: no se pudo leer los pagos: %s", error)
        informe["errores"] += 1
        return informe
    informe["candidatos"] = len(candidatos)

    for pago in candidatos:
        if informe["revisados"] >= limite:
            informe["omitidos_por_tope"] += 1
            continue
        try:
            pago_id = pago.id
            tenant_id = pago.tenant_id
        except Exception as error:  # noqa: BLE001 - fila ilegible no frena el resto
            logger.warning("Avisos MP: no se pudo leer un pago de la lista: %s",
                           error)
            informe["errores"] += 1
            continue
        try:
            if servicio_pagos.aviso_pago_no_aplicado_ya_enviado(db, pago_id):
                informe["ya_avisados"] += 1
                continue
        except Exception as error:  # noqa: BLE001 - una fila no frena el resto
            db.rollback()
            logger.warning("Avisos MP: no se pudo revisar el pago %s: %s",
                           pago_id, error)
            informe["errores"] += 1
            continue

        informe["revisados"] += 1
        try:
            resultados = mp.buscar_pagos(pago.external_reference)
        except Exception as error:  # noqa: BLE001 - MP caído no tumba el job
            logger.warning("Avisos MP: fallo al consultar MP para el pago %s: %s",
                           pago_id, error)
            informe["errores"] += 1
            continue

        aprobado = _resultado_approved(resultados)
        if aprobado is None:
            informe["sin_pago_aprobado"] += 1
            continue

        try:
            motivo = f"en el sistema quedó '{pago.estado}'"
            fecha_aprobacion = servicio_pagos._fecha_mp(
                aprobado.get("date_approved"))
            mensaje = servicio_pagos.mensaje_pago_aprobado_no_aplicado(
                db, pago, motivo, fecha_aprobacion=fecha_aprobacion,
                operacion=aprobado.get("id"))
            with db.begin_nested():
                creados = notificaciones_panel.insertar_avisos_admins(
                    db, tenant_id,
                    servicio_pagos.TIPO_AVISO_PAGO_APROBADO_NO_APLICADO,
                    mensaje)
            db.commit()
        except Exception as error:  # noqa: BLE001 - SAVEPOINT por pago
            db.rollback()
            logger.warning("Avisos MP: falló el aviso del pago %s: %s",
                           pago_id, error)
            informe["errores"] += 1
            continue
        if creados:
            informe["avisados"] += 1
        else:
            informe["sin_admins"] += 1
            logger.info("Avisos MP: el box %s del pago %s no tiene admins activos",
                        tenant_id, pago_id)

    try:
        db.commit()
    except Exception as error:  # noqa: BLE001 - cierre best-effort
        db.rollback()
        logger.warning("Avisos MP: no se pudo cerrar la transacción: %s", error)
    return informe


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aplicar", action="store_true",
                        help="escribe los cambios (por defecto sólo informa)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    aplicar = bool(args.aplicar)
    logger.info("Reconciliación de pagos MP — modo %s",
                "APLICAR" if aplicar else "DRY-RUN")

    db = SessionLocal()
    try:
        # Reconciliar ANTES de expirar: un pago aprobado en MP no puede quedar
        # cerrado por vencimiento antes de rescatarse.
        informe = reconciliar(db, aplicar)
        expirados = expirar(db, aplicar)
        # Pasada solo-aviso: independiente de `--aplicar`, nunca activa nada.
        avisos = avisar_pagos_aprobados_no_aplicados(db)
        logger.info("Reconciliación: %s", informe)
        logger.info("Vencidos: %s", expirados)
        logger.info("Avisos de pagos aprobados sin aplicar: %s", avisos)
        return 0
    except Exception as error:  # pragma: no cover - proceso operativo
        db.rollback()
        logger.exception("Reconciliación abortada: %s", error)
        return 1
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
