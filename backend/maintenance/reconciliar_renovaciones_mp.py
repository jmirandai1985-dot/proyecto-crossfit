"""Reconcilia renovaciones de cobros recurrentes de MP que quedaron pendientes.

POR QUÉ EXISTE
--------------
`services/suscripciones_mp.procesar_cobro` guarda el PAGO primero (su propia
transacción) y aplica la renovación del periodo DESPUÉS, aparte, dejando la marca
`pagos.detalle_json["renovacion_aplicada"]`. Si esa renovación falla, el pago queda
guardado con la marca en `false` y el webhook YA respondió 200, así que Mercado Pago
no vuelve a mandar el aviso: sin este job, ese cobro nunca extendería el plan, ni
repondría el cupo, ni devolvería el acceso.

La renovación pendiente la reintentan (a) el próximo aviso del mismo cobro
(`procesar_cobro` detecta la marca en `false`) y (b) este job, una vez al día.
Cuando este job aplica la renovación manda también el COMPROBANTE del cobro
(campana + correo, con la fecha nueva) si el webhook no lo hizo antes: el alumno
nunca recibe un comprobante de un periodo que todavía no se extendió, ni dos veces.

USO
---
    # DRY-RUN (por defecto): NO escribe nada, sólo informa qué haría.
    python -m maintenance.reconciliar_renovaciones_mp

    # Aplica de verdad (así corre el Cron Job de Render).
    python -m maintenance.reconciliar_renovaciones_mp --aplicar

    # Filtrado a UN box (opcional).
    python -m maintenance.reconciliar_renovaciones_mp --tenant 1 --aplicar

Sin `--tenant` el alcance es GLOBAL: se usa `ejecutar_reconciliacion`, que resuelve
por sí mismo los boxes con cobros pendientes (el mismo camino que el paso 7/7 del
job diario). Un Cron Job NO puede depender de un id de tenant hardcodeado en
`render.yaml`, así que `--tenant` quedó como FILTRO opcional y no como requisito.

SEGURIDAD (por qué no renueva de más)
------------------------------------
* Sólo mira `pagos` con `external_reference LIKE 'ap:%'` (cobro recurrente), estado
  `aprobado` y `detalle_json->>'renovacion_aplicada' = 'false'` EXPLÍCITO. Un pago
  SIN la clave (anterior a esta marca) no entra: su renovación ya se aplicó en la
  misma transacción con el código viejo.
* Bloquea la SUSCRIPCIÓN (`SELECT ... FOR UPDATE`) y vuelve a leer la marca DENTRO
  del bloqueo: dos ejecuciones simultáneas se serializan y la segunda ve `true`.
* Cada pago va en su propia sesión/transacción: un error no arrastra a los demás.
* No cambia el `estado` del pago, ni montos, ni crea filas.

Exit code: 0 si no hubo errores; 1 si alguna renovación falló.
"""
import argparse
import logging
import sys
from typing import Optional

from sqlalchemy.orm import Session

from app.db.database import SessionLocal
from app.models.pago import Pago
from app.models.suscripcion import Suscripcion
from app.services.suscripciones_mp import (
    CLAVE_RENOVACION_APLICADA, PREFIJO_COBRO_AUTORIZADO, RENOVACION_PENDIENTE,
    avisar_comprobante_cobro, estado_renovacion, renovar_cobro_aprobado,
)
from app.utils.santiago import fecha_chile

logger = logging.getLogger(__name__)

# Único estado de `pagos` que renueva periodo (ver `services/mercadopago_cliente`).
ESTADO_PAGO_APROBADO = "aprobado"

# Tope por corrida: el job diario tiene que terminar dentro de su ventana.
LIMITE_POR_DEFECTO = 200


def _pendientes(db: Session, tenant_id: Optional[int] = None):
    """Query de los cobros con la renovación PENDIENTE (marca `false` explícita)."""
    consulta = db.query(Pago).filter(
        Pago.estado == ESTADO_PAGO_APROBADO,
        # Sólo cobros recurrentes: un pago de Checkout Pro nunca lleva esta marca.
        Pago.external_reference.like(f"{PREFIJO_COBRO_AUTORIZADO}%"),
        # `->>` (astext) devuelve el texto 'false', no el booleano: así una fila SIN
        # la clave (NULL) queda afuera y no se reintenta un cobro ya renovado.
        Pago.detalle_json[CLAVE_RENOVACION_APLICADA].astext == "false",
    )
    if tenant_id is not None:
        consulta = consulta.filter(Pago.tenant_id == tenant_id)
    return consulta.order_by(Pago.id)


def _conciliar_pago(pago_id: int, aplicar: bool) -> dict:
    """Reintenta la renovación de UN cobro, en su propia sesión/transacción.

    Devuelve un dict con `resultado` (`renovado`, `dry_run`, `ya_aplicada`,
    `sin_suscripcion`, `sin_pago` o `error`) y, cuando se conoce, el id de la
    suscripción y las fechas de vencimiento antes/después (días de Chile).
    """
    db = SessionLocal()
    try:
        pago = db.query(Pago).filter(Pago.id == pago_id).first()
        if pago is None:
            return {"resultado": "sin_pago"}
        if pago.referencia_tipo != "suscripcion" or pago.referencia_id is None:
            return {"resultado": "sin_suscripcion"}

        # BLOQUEO sobre la suscripción: dos conciliaciones simultáneas se serializan
        # acá y la segunda no puede renovar lo que la primera ya renovó.
        suscripcion = (db.query(Suscripcion)
                       .filter(Suscripcion.id == pago.referencia_id)
                       .populate_existing()
                       .with_for_update()
                       .first())
        if suscripcion is None:
            return {"resultado": "sin_suscripcion"}

        # La MARCA se relee DENTRO del bloqueo (otra ejecución pudo aplicarla).
        # Sólo se reintenta un `false` EXPLÍCITO: `true` ya está renovado y ausente
        # es un pago anterior a esta marca (renovó en la misma transacción).
        db.refresh(pago)
        fecha_antes = fecha_chile(suscripcion.fecha_expiracion)
        detalle = {"suscripcion_id": suscripcion.id, "fecha_antes": fecha_antes}
        if estado_renovacion(pago) != RENOVACION_PENDIENTE:
            detalle["resultado"] = "ya_aplicada"
            return detalle
        if not aplicar:
            detalle["resultado"] = "dry_run"
            return detalle

        resultado = renovar_cobro_aprobado(db, pago, suscripcion)
        if resultado is None:
            # `renovar_cobro_aprobado` ya revirtió y marcó el pago como pendiente.
            detalle["resultado"] = "error"
            return detalle
        if resultado.get("monto_no_coincide"):
            # D4 (hallazgo #16): el monto del cobro no es el del plan ⇒ NO se
            # renueva. `renovar_cobro_aprobado` ya dejó la marca y el motivo.
            detalle["resultado"] = "monto_no_coincide"
            return detalle
        if resultado.get("ya_aplicada"):
            # Otro proceso la aplicó entre el chequeo y el bloqueo del cobro.
            detalle["resultado"] = "ya_aplicada"
            return detalle
        detalle["resultado"] = "renovado"
        detalle["fecha_despues"] = fecha_chile(resultado["fecha_expiracion"])
        # Comprobante del cobro: la renovación recién quedó aplicada, así que el
        # alumno recibe el correo con la FECHA NUEVA. Si el webhook ya lo mandó (o
        # si otra pasada lo hizo), el helper lo saltea: una sola vez por cobro.
        avisar_comprobante_cobro(db, pago, suscripcion)
        return detalle
    except Exception as error:  # noqa: BLE001 - un cobro no puede frenar al resto
        db.rollback()
        logger.exception(
            "Conciliación MP: falló la renovación del pago #%s (%s)",
            pago_id, type(error).__name__)
        return {"resultado": "error"}
    finally:
        db.close()


def reconciliar(*, tenant_id: int, aplicar: bool = False,
                limite: int = LIMITE_POR_DEFECTO) -> dict:
    """Reintenta las renovaciones pendientes de UN box.

    `aplicar=False` (default) es DRY-RUN: recorre los cobros y no escribe NADA.
    Devuelve el resumen (contadores) para el log y para el job diario.
    """
    db = SessionLocal()
    try:
        ids = [fila[0] for fila in
               _pendientes(db, tenant_id).with_entities(Pago.id).limit(limite).all()]
    finally:
        db.close()

    resumen = {
        "tenant_id": tenant_id,
        "modo": "aplicar" if aplicar else "dry_run",
        "pendientes": len(ids),
        "renovados": 0,
        "simulados": 0,
        "ya_aplicada": 0,
        "sin_suscripcion": 0,
        "errores": 0,
    }
    if not ids:
        logger.info("Conciliación MP: sin renovaciones pendientes (tenant=%s)",
                    tenant_id)
        return resumen
    logger.info(
        "Conciliación MP: %s cobro(s) con renovación pendiente (tenant=%s, modo=%s)",
        len(ids), tenant_id, resumen["modo"])

    for pago_id in ids:
        detalle = _conciliar_pago(pago_id, aplicar)
        logger.info(
            "Conciliación MP: pago #%s (suscripción #%s) -> %s | fecha: %s -> %s",
            pago_id, detalle.get("suscripcion_id"), detalle["resultado"],
            detalle.get("fecha_antes"), detalle.get("fecha_despues") or "-")
        contador = {
            "renovado": "renovados",
            "dry_run": "simulados",
            "ya_aplicada": "ya_aplicada",
            "sin_suscripcion": "sin_suscripcion",
            "error": "errores",
        }.get(detalle["resultado"])
        if contador:
            resumen[contador] += 1

    logger.info("Conciliación MP: resumen %s", resumen)
    return resumen


def ejecutar_reconciliacion(aplicar: bool = True) -> bool:
    """Paso del job diario: concilia TODOS los boxes que tengan cobros pendientes.

    Devuelve `False` (el runner diario lo marca en rojo) si alguna renovación falló.
    """
    db = SessionLocal()
    try:
        # `_pendientes()` ordena por `pagos.id` para conciliar fila por fila, pero
        # `ORDER BY` es INVÁLIDO con `SELECT DISTINCT` cuando la expresión no está en
        # la lista de selección:
        #   ProgrammingError: InvalidColumnReference: for SELECT DISTINCT, ORDER BY
        #   expressions must appear in select list
        # (el job `box-crossfit-reconciliar-renovaciones-prod` fallaba con eso). Acá
        # sólo importan los `tenant_id`, así que se quita el ORDER BY con
        # `.order_by(None)` y el orden se resuelve en Python con `sorted()`.
        tenants = sorted({int(fila[0]) for fila in
                          _pendientes(db).with_entities(Pago.tenant_id)
                          .order_by(None).distinct().all()})
    finally:
        db.close()
    if not tenants:
        logger.info("Conciliación MP: sin renovaciones pendientes en ningún box")
        return True
    errores = 0
    for tenant_id in tenants:
        errores += reconciliar(tenant_id=tenant_id, aplicar=aplicar)["errores"]
    return errores == 0


def main(argv=None) -> int:
    """CLI: DRY-RUN por defecto; escribe sólo con `--aplicar`.

    Sin `--tenant` el alcance es GLOBAL: `ejecutar_reconciliacion` resuelve los
    boxes con cobros pendientes (el mismo camino que el job diario), así que el
    Cron Job no depende de ningún id. Con `--tenant` se filtra a ese box.
    Exit 0 si no hubo errores, 1 si alguna renovación falló.
    """
    parser = argparse.ArgumentParser(
        description="Reintenta las renovaciones de cobros recurrentes de Mercado "
                    "Pago que quedaron pendientes (DRY-RUN por defecto).")
    parser.add_argument("--tenant", type=int, default=None,
                        help="filtra a UN box (tenant_id). Sin esto, todos los "
                             "boxes con cobros pendientes.")
    parser.add_argument("--aplicar", action="store_true",
                        help="escribe los cambios (sin esto es DRY-RUN)")
    parser.add_argument("--limite", type=int, default=LIMITE_POR_DEFECTO,
                        help="máximo de cobros por box y por corrida "
                             f"(default {LIMITE_POR_DEFECTO})")
    args = parser.parse_args(argv)

    # Sin `basicConfig`, el `logger.info` de `reconciliar` se perdería al correr el
    # script a mano (el handler por defecto sólo emite WARNING+). Mismo formato que
    # `run_daily.py`; si el runner ya configuró logging, esto no lo duplica porque
    # `basicConfig` es no-op cuando ya hay handlers.
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")

    modo = "APLICAR" if args.aplicar else "DRY-RUN"
    if args.tenant is None:
        # Alcance GLOBAL: los boxes salen de la propia base (los que tienen cobros
        # con `renovacion_aplicada=false`), NUNCA de un id fijo en render.yaml.
        ok = ejecutar_reconciliacion(aplicar=args.aplicar)
        print(f"[{modo}] todos los boxes -> {'OK' if ok else 'CON ERRORES'}")
        return 0 if ok else 1

    resumen = reconciliar(tenant_id=args.tenant, aplicar=args.aplicar,
                          limite=args.limite)
    print(f"[{modo}] {resumen}")
    return 0 if resumen["errores"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

