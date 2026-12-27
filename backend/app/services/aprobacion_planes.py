"""
Aprobación de una solicitud de plan: UNA sola función para los dos caminos.

Antes esta lógica vivía dentro de `PUT /solicitudes/{id}/aprobar`. Con Mercado
Pago hay dos formas de que una solicitud quede aprobada (el admin con el
comprobante, o el webhook con el pago `approved`) y **no puede haber dos
verdades**: si cada camino creara su propia suscripción, un pago online podría
terminar con el plan duplicado o con dos ingresos en `transacciones_financieras`.

Qué hace `activar_plan` (en este orden, que importa):

1. `UPDATE ... WHERE estado='pending'` — candado atómico: de dos aprobaciones
   simultáneas (dos admins, o admin + webhook) sólo una obtiene `rowcount=1`.
   El check "leí y estaba pendiente" NO era seguro bajo MVCC.
2. Crea la `Suscripcion` activa (vigencia en hora de Chile, créditos de la regla
   compartida) y la notificación del alumno.
3. Expira las suscripciones activas del plan "Prueba" (upgrade).
4. Convierte el referido pendiente (F3b) — salvo que la compra traiga ya un
   descuento de fidelización; si el precio venía congelado (Mercado Pago o el
   monto de la transferencia), el descuento se mide contra lo cobrado.
5. Registra la `TransaccionFinanciera` (una sola vez), la auditoría y el correo.
6. Si el cobro es MANUAL (comprobante de transferencia aprobado por el admin, o
   activación manual), registra además el `Pago` `aprobado` con
   `origen='manual_admin'` y `registrado_por` = el admin, UNA sola vez por
   solicitud: sin él, las pantallas del admin mostraban "Medio de pago" y
   "Cargado por" vacíos. La rama EN COLA hace lo mismo con el `Pago` colgado de
   la solicitud. El flujo de Mercado Pago ya trae su `Pago`: no se toca.

`actor_id=None` es un valor VÁLIDO: significa "lo aprobó la pasarela".
`solicitudes_planes.aprobado_por` y `auditoria.usuario_id` son nullable, así que
una aprobación automática se distingue de una humana sin inventar un usuario
"sistema". `origen` queda en `origen_pago` y en el detalle de auditoría.
"""
import logging
import uuid
from typing import Optional

from sqlalchemy import and_, or_, update
from sqlalchemy.orm import Session

from app.models.notificacion import Notificacion
from app.models.pago import Pago
from app.models.plan import Plan
from app.models.solicitud_plan import SolicitudPlan
from app.models.suscripcion import Suscripcion
from app.models.transaccion_financiera import TransaccionFinanciera
from app.models.usuario import Usuario
from app.core.urls import url_frontend
from app.core.estados import plan_es_prueba, vigente_hoy
from app.services import beneficios_service as beneficios  # noqa: F401
from app.services import churn_service
from app.services import matricula_service
from app.services import ofertas_plan
from app.services import referidos_service as referidos
from app.services.auditoria_service import registrar_auditoria
from app.utils.planes import datos_suscripcion_plan
from app.utils.santiago import (ahora_santiago, fin_de_plan_chile,
                                hoy_santiago, vigente_el_dia)  # re-export: guard de vigencia

logger = logging.getLogger(__name__)

ORIGEN_MANUAL = "manual"
ORIGEN_MERCADOPAGO = "mercadopago"

# ── Pago MANUAL de una aprobación (Bloque 4) ─────────────────────────────────
# `pagos.origen` (migración 102) del cobro cargado/aprobado por un admin, los
# medios manuales (`carga_con_cobro.MEDIOS_PAGO`) y el `estado_detalle` que
# distingue un comprobante de transferencia aprobado de una activación manual.
ORIGEN_PAGO_MANUAL_ADMIN = "manual_admin"
MEDIO_PAGO_TRANSFERENCIA = "transferencia"
MEDIO_PAGO_OTRO = "otro"
ESTADO_DETALLE_COMPROBANTE = "comprobante_aprobado"
ESTADO_DETALLE_ACTIVACION_MANUAL = "activacion_manual"


class SolicitudNoProcesable(Exception):
    """La solicitud no existe (en ese box) o ya fue aprobada/rechazada.

    El endpoint la traduce a 404 / 400 con los mensajes de siempre; el webhook
    la trata como "duplicado" y no hace nada más.
    """

    def __init__(self, motivo: str):
        super().__init__(motivo)
        self.motivo = motivo


class PlanNoEncontrado(Exception):
    """La solicitud apunta a un plan que ya no existe (404 en el endpoint)."""


class AlumnoNoEncontrado(Exception):
    """El alumno no existe en el box del admin (404 en el endpoint).

    Se responde 404 (no 403) para no revelar que el id existe en otro tenant.
    """


class PagoOnlineNoConfirmado(Exception):
    """La solicitud es de pago online pero su cobro todavía no está confirmado.

    El admin no puede aprobarla a mano: la aprobación de una solicitud online la
    hace el webhook cuando Mercado Pago deja `pagos.estado='aprobado'`. Se traduce
    a 409 (el pago online no está confirmado).
    """

    def __init__(self, solicitud_id: int):
        super().__init__(str(solicitud_id))
        self.solicitud_id = solicitud_id


def precio_lista(solicitud, plan) -> int:
    """Precio de LISTA de la compra: el snapshot (P0-4) o el precio del plan.

    Es la base sobre la que se calcula cualquier descuento. Nunca el precio
    final: un % aplicado sobre otro % sería un descuento inventado.
    """
    valor = (solicitud.precio_clp_snapshot
             if solicitud.precio_clp_snapshot is not None
             else (plan.precio_clp if plan is not None else 0))
    return int(valor or 0)


def _validar_aprobacion_manual(db: Session, solicitud_id: int,
                               tenant_id: Optional[int]) -> None:
    """Bloquea aprobar a mano una solicitud online cuyo pago no está confirmado.

    `origen_pago='mercadopago'` es la INTENCIÓN de pagar (se setea al crear la
    preferencia), no la confirmación: si el alumno abandonó el checkout, la
    solicitud sigue en Pendientes y un admin podría aprobarla creyendo que está
    pagada. La única aprobación válida de una solicitud online es la del webhook
    (con `pagos.estado='aprobado'`). Acá se permite además el caso límite en que
    el pago YA quedó aprobado pero la activación falló y el admin la remata a mano.
    """
    consulta = db.query(SolicitudPlan).filter(SolicitudPlan.id == solicitud_id)
    if tenant_id is not None:
        consulta = consulta.filter(SolicitudPlan.tenant_id == tenant_id)
    solicitud = consulta.first()
    if solicitud is None:
        raise SolicitudNoProcesable("no_encontrada")
    if solicitud.origen_pago != ORIGEN_MERCADOPAGO:
        return
    pago = None
    if solicitud.pago_id is not None:
        pago = db.query(Pago).filter(Pago.id == solicitud.pago_id).first()
    if pago is None or pago.estado != "aprobado":
        raise PagoOnlineNoConfirmado(solicitud_id)


def _plan_vigente_usable(db: Session, tenant_id: int,
                         usuario_id: int) -> Optional[Suscripcion]:
    """La membresía que HOY está \"corriendo\" (fecha + créditos), o `None`.

    Regla de vencimiento normal (la MISMA del sistema): un plan se termina por lo
    que ocurra PRIMERO —su fecha de vencimiento O que se agoten sus créditos—. Por
    eso \"usable\" = `estado='activo'` + vigente por día chileno + (ilimitado /
    `creditos_disponibles IS NULL`, o `creditos_disponibles > 0`). Si hay más de
    una, gana la que vence más tarde (mismo criterio que
    `plan_vencimiento.suscripcion_vigente`).

    Sólo cuentan los planes PAGADOS (`Plan.precio_clp > 0`): el plan \"Prueba\" del
    alta (gratis, 1 crédito/7 días) y el \"Pase de regreso\" de Fidelización
    (también gratis) NO deben mandar a cola la PRIMERA compra real de un alumno —
    esa compra se activa ya y expira el plan de prueba (el flujo de upgrade de
    siempre).
    """
    return (db.query(Suscripcion)
            .join(Plan, Plan.id == Suscripcion.plan_id)
            .filter(
                Suscripcion.tenant_id == tenant_id,
                Suscripcion.usuario_id == usuario_id,
                Suscripcion.estado == "activo",
                Plan.precio_clp > 0,
                vigente_hoy(Suscripcion.fecha_expiracion),
                or_(Suscripcion.creditos_disponibles.is_(None),
                    Suscripcion.creditos_disponibles > 0),
            )
            .order_by(Suscripcion.fecha_expiracion.desc(),
                      Suscripcion.id.desc())
            .first())


def plan_vigente_usable(db: Session, tenant_id: int,
                        usuario_id: int) -> Optional[Suscripcion]:
    """La membresía PAGADA vigente y usable HOY del alumno, o `None`.

    Wrapper PÚBLICO de `_plan_vigente_usable` para los flujos que tienen que
    respetar la MISMA regla de cola sin pasar por `activar_plan` (hoy: el webhook
    de suscripciones recurrentes de MP, `services/suscripciones_mp.py`).
    """
    return _plan_vigente_usable(db, tenant_id, usuario_id)


def _cerrar_oferta_pagada(db: Session, solicitud) -> int:
    """Cierra como `pagada` la oferta de plan de esta solicitud (si existe).

    Se llama en las DOS ramas de `activar_plan` —activar HOY y dejar EN COLA—
    porque en las dos el pago ya está confirmado: la oferta no puede quedar
    `pendiente` con su aviso vivo en la campana del alumno. BEST-EFFORT: un
    problema al cerrar la oferta nunca corta la aprobación ni el encolado.
    """
    try:
        return ofertas_plan.marcar_pagada(
            db, tenant_id=solicitud.tenant_id,
            alumno_id=solicitud.alumno_id, plan_id=solicitud.plan_id)
    except Exception as e:      # noqa: BLE001 — la oferta nunca corta la aprobación
        logger.warning(
            "No se pudo cerrar la oferta de plan de la solicitud %s: %s",
            solicitud.id, e)
        return 0


def _pago_de_la_aprobacion(db: Session, solicitud,
                           suscripcion=None) -> Optional[Pago]:
    """El `Pago` que YA representa esta aprobación, o `None` si hay que crearlo.

    Se busca, en orden: el enlazado en la `Suscripcion`, el enlazado en la
    `SolicitudPlan` (el checkout de Mercado Pago, o la rama EN COLA) y uno
    colgado por referencia (`solicitud_plan` / `suscripcion`). Cualquiera sirve:
    un reintento, o el webhook que llega después de una aprobación manual, NO
    crean un segundo `Pago` (idempotente).
    """
    for pago_id in (getattr(suscripcion, "pago_id", None),
                    getattr(solicitud, "pago_id", None)):
        if pago_id:
            pago = (db.query(Pago)
                    .filter(Pago.id == pago_id,
                            Pago.tenant_id == solicitud.tenant_id)
                    .first())
            if pago is not None:
                return pago
    referencias = [and_(Pago.referencia_tipo == "solicitud_plan",
                        Pago.referencia_id == solicitud.id)]
    if suscripcion is not None:
        referencias.append(and_(Pago.referencia_tipo == "suscripcion",
                                Pago.referencia_id == suscripcion.id))
    return (db.query(Pago)
            .filter(Pago.tenant_id == solicitud.tenant_id)
            .filter(or_(*referencias))
            .order_by(Pago.id.desc())
            .first())


def _registrar_pago_manual(db: Session, solicitud, *, suscripcion=None,
                           monto: int, precio_lista: int,
                           actor_id: Optional[int], medio_pago: str,
                           estado_detalle: str, ahora) -> Optional[Pago]:
    """Crea (UNA sola vez) el `Pago` manual de una aprobación y lo enlaza.

    El comprobante de transferencia aprobado por el admin (y la activación
    manual) registraba su `TransaccionFinanciera` pero NO un `Pago`, así que las
    pantallas del admin mostraban "Medio de pago" y "Cargado por" vacíos. Acá
    queda el `Pago` `aprobado` con `origen='manual_admin'`, `registrado_por` =
    el admin que aprueba, el medio del flujo (`transferencia` / `otro`), el
    precio de lista y el descuento.

    En la rama EN COLA todavía NO hay `Suscripcion`: el `Pago` cuelga de la
    SOLICITUD (`referencia_tipo='solicitud_plan'`) y su id queda en
    `solicitudes_planes.pago_id`; cuando la cola se active, la suscripción
    hereda ese `pago_id` (`activar_planes_en_cola`).

    BEST-EFFORT: si esto falla la aprobación sigue (la plata ya quedó en su
    transacción); se loguea y se devuelve `None`.
    """
    existente = _pago_de_la_aprobacion(db, solicitud, suscripcion)
    if existente is not None:
        # Reintento (o el `Pago` del checkout): NO se crea otra fila, sólo se
        # completan los enlaces que estén vacíos.
        if suscripcion is not None and not getattr(suscripcion, "pago_id", None):
            suscripcion.pago_id = existente.id
        if not getattr(solicitud, "pago_id", None):
            solicitud.pago_id = existente.id
        db.commit()
        return existente
    try:
        referencia = (("suscripcion", suscripcion.id)
                      if suscripcion is not None
                      else ("solicitud_plan", solicitud.id))
        monto = int(monto or 0)
        precio_lista = int(precio_lista or 0)
        pago = Pago(
            tenant_id=solicitud.tenant_id,
            usuario_id=solicitud.alumno_id,
            concepto="membresia",
            referencia_tipo=referencia[0],
            referencia_id=referencia[1],
            monto_clp=monto,
            moneda="CLP",
            estado="aprobado",
            proveedor=ORIGEN_PAGO_MANUAL_ADMIN,
            origen=ORIGEN_PAGO_MANUAL_ADMIN,
            registrado_por=actor_id,
            precio_lista_clp=precio_lista,
            descuento_clp=max(0, precio_lista - monto),
            external_reference=str(uuid.uuid4()),
            metodo_pago=medio_pago,
            tipo_pago=medio_pago,
            estado_detalle=estado_detalle,
            pagado_en=ahora,
            detalle_json={
                "origen": ORIGEN_PAGO_MANUAL_ADMIN,
                "registrado_por": actor_id,
                "solicitud_id": solicitud.id,
                "medio_pago": medio_pago,
                "monto_clp": monto,
                "precio_lista_clp": precio_lista,
                "descuento_clp": max(0, precio_lista - monto),
                "estado_detalle": estado_detalle,
            },
        )
        db.add(pago)
        db.flush()
        if suscripcion is not None:
            suscripcion.pago_id = pago.id
        if not getattr(solicitud, "pago_id", None):
            solicitud.pago_id = pago.id
        db.commit()
        return pago
    except Exception as e:      # noqa: BLE001 — el Pago no puede tumbar la aprobación
        try:
            db.rollback()
        except Exception as exc:    # noqa: BLE001
            logger.debug("rollback del Pago manual fallo: %s", exc)
        logger.warning(
            "No se pudo registrar el Pago manual de la solicitud %s: %s",
            solicitud.id, e)
        return None


def activar_plan(db: Session, solicitud_id: int, *, tenant_id: Optional[int] = None,
                 actor_id: Optional[int] = None,
                 origen: str = ORIGEN_MANUAL,
                 background_tasks=None,
                 pago_id: Optional[int] = None,
                 forzar: bool = False,
                 comentario: Optional[str] = None,
                 medio_pago: Optional[str] = None,
                 estado_detalle_pago: Optional[str] = None) -> dict:
    """Aprueba la solicitud y activa el plan. Idempotente por el UPDATE condicional.

    `tenant_id` es el filtro de seguridad del endpoint del admin (un admin del
    box A no puede aprobar una solicitud del box B, y se responde 404 para no
    revelar que el id existe). El webhook NO lo pasa: la solicitud se localiza
    por el pago, que ya está atado a un tenant.

    `forzar=True` es la ÚNICA puerta que salta `_validar_aprobacion_manual`: la
    usa la activación manual del admin (`POST
    /admin/planes/{plan_id}/activar-manual`) cuando el cobro se verificó por
    fuera del sistema. Queda auditada (`forzado=True` en el detalle).

    Devuelve el mismo dict que respondía el endpoint (status, message y el
    desglose del cobro), para que el wrapper no cambie el contrato.

    `medio_pago` y `estado_detalle_pago` sólo describen el `Pago` MANUAL que se
    crea cuando el cobro lo confirma un humano (comprobante de transferencia:
    `transferencia` / `comprobante_aprobado`; activación manual del admin:
    `otro` / `activacion_manual`). El webhook de Mercado Pago no los usa: su
    `Pago` ya existe.
    """
    if origen == ORIGEN_MANUAL and not forzar:
        _validar_aprobacion_manual(db, solicitud_id, tenant_id)

    # ── Decidir ANTES del UPDATE atómico: ¿se activa ya o queda EN COLA? ──
    # Un plan nuevo NO se activa de inmediato si el alumno todavía tiene una
    # membresía "corriendo" (fecha + créditos): se marca en cola y se activa solo
    # cuando la actual termine (por fecha o por créditos, la regla de siempre).
    # El UPDATE atómico (`WHERE estado='pending'`) sigue siendo el candado contra
    # la doble aprobación.
    solicitud_previa = db.query(SolicitudPlan).filter(
        SolicitudPlan.id == solicitud_id)
    if tenant_id is not None:
        solicitud_previa = solicitud_previa.filter(
            SolicitudPlan.tenant_id == tenant_id)
    solicitud_previa = solicitud_previa.first()
    if solicitud_previa is None:
        raise SolicitudNoProcesable("no_encontrada")

    plan = db.query(Plan).filter(
        Plan.id == solicitud_previa.plan_id).first()
    if not plan:
        raise PlanNoEncontrado(solicitud_id)

    en_cola = (_plan_vigente_usable(
        db, solicitud_previa.tenant_id, solicitud_previa.alumno_id) is not None)
    if en_cola:
        # Un alumno no puede tener MÁS de un plan en cola a la vez.
        ya_en_cola = db.query(SolicitudPlan).filter(
            SolicitudPlan.tenant_id == solicitud_previa.tenant_id,
            SolicitudPlan.alumno_id == solicitud_previa.alumno_id,
            SolicitudPlan.estado == "en_cola",
            SolicitudPlan.id != solicitud_id,
        ).first()
        if ya_en_cola is not None:
            raise SolicitudNoProcesable("ya_en_cola")

    valores = {
        "estado": "en_cola" if en_cola else "approved",
        "aprobado_por": actor_id,
        # Lo que el admin ve en el historial: distingue una aprobación humana de
        # un cobro online (que no tiene comprobante que revisar).
        "comentario_admin": (comentario or (
            "Pagado online" if origen == ORIGEN_MERCADOPAGO else "Aprobado"
        ))[:500],
        "origen_pago": origen,
    }
    if pago_id is not None:
        valores["pago_id"] = pago_id

    consulta = (
        update(SolicitudPlan)
        .where(SolicitudPlan.id == solicitud_id)
        .where(SolicitudPlan.estado == "pending")
    )
    if tenant_id is not None:
        consulta = consulta.where(SolicitudPlan.tenant_id == tenant_id)
    resultado = db.execute(consulta.values(**valores))

    if resultado.rowcount == 0:
        # Distinguir "no existe / otro tenant" de "ya procesada".
        busqueda = db.query(SolicitudPlan).filter(
            SolicitudPlan.id == solicitud_id)
        if tenant_id is not None:
            busqueda = busqueda.filter(SolicitudPlan.tenant_id == tenant_id)
        existente = busqueda.first()
        raise SolicitudNoProcesable(
            "ya_procesada" if existente else "no_encontrada")

    solicitud = db.query(SolicitudPlan).filter(
        SolicitudPlan.id == solicitud_id).first()

    ahora = ahora_santiago()

    # ── Rama EN COLA: pago confirmado, plan SIN activar todavía ──
    if en_cola:
        resultado = _registrar_plan_en_cola(
            db, solicitud, plan, ahora, actor_id, origen, background_tasks,
            medio_pago=medio_pago, estado_detalle_pago=estado_detalle_pago)
        # El cobro YA se confirmó (el plan solo espera su turno): la oferta de
        # plan promo se cierra igual que en la rama normal. Antes esta rama
        # retornaba sin pasar por `marcar_pagada`, así que la oferta quedaba
        # `pendiente` para siempre y su aviso seguía en la campana.
        _cerrar_oferta_pagada(db, solicitud)
        return resultado

    # ── Crear la suscripción activa ──

    # ── Vigencia y créditos: UNA regla compartida (`datos_suscripcion_plan`).
    # Plan normal -> créditos del plan y `fin_de_plan_chile(inicio, duracion)`.
    # Plan extendido -> clases por ciclo, vencimiento a `periodo_meses*30` días,
    # `proxima_recarga` = inicio + 30 días y `recargas_pendientes` = meses - 1.
    datos_plan = datos_suscripcion_plan(plan, ahora)
    expiracion = datos_plan["fecha_expiracion"]

    suscripcion = Suscripcion(
        tenant_id=solicitud.tenant_id,
        usuario_id=solicitud.alumno_id,
        plan_id=solicitud.plan_id,
        estado="activo",
        creditos_totales=datos_plan["creditos_totales"],
        creditos_disponibles=datos_plan["creditos_disponibles"],
        fecha_inicio=ahora,
        fecha_expiracion=expiracion,
        proxima_recarga=datos_plan["proxima_recarga"],
        recargas_pendientes=datos_plan["recargas_pendientes"],
    )
    if pago_id is not None:
        suscripcion.pago_id = pago_id
    db.add(suscripcion)

    # Crear notificación de aprobado
    db.add(Notificacion(
        alumno_id=solicitud.alumno_id,
        tipo="aprobado",
        mensaje=f"✅ Tu plan {plan.nombre} ha sido aprobado y ya está ACTIVO",
        leida=False,
    ))

    # ── FIX 3: desbloqueo de acceso completo tras pagar ──
    # Si el alumno aún tiene una suscripción ACTIVA del plan 'Prueba', se
    # expira (estado='vencido') para que es_prueba pase a false. NO se borra el
    # historial: el enum sólo admite pendiente/activo/vencido/rechazado.
    sus_prueba = db.query(Suscripcion).join(
        Plan, Suscripcion.plan_id == Plan.id
    ).filter(
        Suscripcion.usuario_id == solicitud.alumno_id,
        Suscripcion.estado == "activo",
        plan_es_prueba(Plan.nombre),
    ).all()
    for sp in sus_prueba:
        sp.estado = "vencido"
        logger.info(
            "Suscripcion Prueba #%s del alumno %s expirada por upgrade a plan pago",
            sp.id, solicitud.alumno_id)

    # ── Fase 3b: el referido se resuelve al CONFIRMAR la compra ──
    # Si la solicitud YA trae un descuento de fidelización (`beneficio_id`) no se
    # toca nada: no se apilan descuentos y el referido queda pendiente.
    # El precio final puede venir YA CONGELADO (lo fijó la preferencia de Mercado
    # Pago, o es el monto que el alumno vio al transferir): la compra igual
    # CONVIERTE el referido —el invitador gana su crédito— pero el descuento se
    # mide contra ese monto y no contra un `%` recalculado con la configuración de
    # hoy. Antes esta rama se saltaba con cualquier `precio_final_clp`, así que un
    # pago online nunca convertía el referido.
    descuento_referido = None
    if solicitud.beneficio_id is None:
        db.flush()  # asigna el id de la suscripción sin commitear
        descuento_referido = referidos.confirmar_compra(
            db,
            tenant_id=solicitud.tenant_id,
            usuario_id=solicitud.alumno_id,
            precio_lista_clp=precio_lista(solicitud, plan),
            suscripcion_id=suscripcion.id,
            ahora=ahora,
            precio_final_clp=solicitud.precio_final_clp,
        )
        if (descuento_referido is not None
                and solicitud.precio_final_clp is None
                and descuento_referido["descuento_clp"] > 0):
            solicitud.precio_final_clp = descuento_referido["precio_final_clp"]

    # Precio que se cobra: el FINAL con descuento (fidelización, referido o
    # convenio) o el de lista. Se guarda en la suscripción: el MRR usa este valor
    # real en vez del precio de lista del plan (`precio_pagado_clp`).
    lista = precio_lista(solicitud, plan)
    cobrado = (solicitud.precio_final_clp
               if solicitud.precio_final_clp is not None
               else lista)
    suscripcion.precio_pagado_clp = cobrado

    db.commit()



    # ── Churn del alumno: al aprobar un plan cambia su situación ──
    churn_service.programar_recalculo(
        background_tasks, solicitud.tenant_id, solicitud.alumno_id)

    # El precio final (`lista`/`cobrado`) se calculó antes del commit para
    # guardarlo en `suscripcion.precio_pagado_clp`; acá se reusa para el ingreso y
    # la respuesta.

    # ── FIX 4: registrar la transacción financiera del pago aprobado ──
    # Mismo formato que POST /suscripciones para mantener consistencia. No debe
    # impedir la aprobación si falla. El monto es el PRECIO VIGENTE AL SOLICITAR
    # (snapshot P0-4), no el precio del plan al momento de aprobar: si el admin
    # lo cambia entre medio, el ingreso no puede quedar por el precio nuevo.
    try:
        alumno_tx = db.query(Usuario).filter(Usuario.id == solicitud.alumno_id).first()
        nombre_alumno_tx = alumno_tx.nombre if alumno_tx else f"usuario #{solicitud.alumno_id}"
        db.add(TransaccionFinanciera(
            tenant_id=suscripcion.tenant_id,
            tipo="ingreso",
            categoria="membresia",
            monto=cobrado,
            descripcion=(
                f"Suscripcion plan {plan.nombre} ({nombre_alumno_tx})"
            ),
            referencia_tipo="suscripcion",
            referencia_id=suscripcion.id,
            fecha=hoy_santiago(),
        ))
        db.commit()
    except Exception as e:
        db.rollback()
        logger.warning(f"No se pudo registrar transaccion financiera: {e}")

    # ── Matrícula (cobro ÚNICO del alumno nuevo): ingreso SEPARADO ──
    # Va en su propia `TransaccionFinanciera` (`categoria='matricula'`) y con el
    # monto CONGELADO en la solicitud: apagar/cambiar la matrícula después no mueve
    # esta compra. Así el ingreso total la suma (Reportes, Ingreso Mensual, caja)
    # sin inflar el ticket promedio de las membresías. No debe impedir la
    # aprobación si falla.
    if solicitud.matricula_clp_snapshot:
        try:
            matricula_service.registrar_ingreso(
                db,
                tenant_id=suscripcion.tenant_id,
                alumno_id=solicitud.alumno_id,
                monto=solicitud.matricula_clp_snapshot,
                referencia_tipo="suscripcion",
                referencia_id=suscripcion.id,
            )
            db.commit()
        except Exception as e:
            db.rollback()
            logger.warning(f"No se pudo registrar el ingreso de la matrícula: {e}")

    # ── Pago MANUAL de la aprobación (Bloque 4) ──
    # El comprobante de transferencia aprobado por el admin (y la activación
    # manual) registraba su ingreso pero NO un `Pago`: las pantallas del admin
    # mostraban "Medio de pago" y "Cargado por" vacíos. Ahora se crea UNA vez
    # por solicitud (idempotente), con `registrado_por` = el admin que aprueba.
    # El flujo de Mercado Pago NO pasa por acá: su `Pago` ya existe (`pago_id`)
    # y su `origen` es 'mercadopago'.
    if origen != ORIGEN_MERCADOPAGO:
        _registrar_pago_manual(
            db, solicitud, suscripcion=suscripcion,
            monto=cobrado, precio_lista=lista, actor_id=actor_id,
            medio_pago=(medio_pago or MEDIO_PAGO_TRANSFERENCIA),
            estado_detalle=(estado_detalle_pago or ESTADO_DETALLE_COMPROBANTE),
            ahora=ahora)

    # ── Auditoría interna: quién, cuándo, qué ──
    # `usuario_id=None` = lo hizo la pasarela (no hay humano que auditar).
    registrar_auditoria(
        db,
        tenant_id=solicitud.tenant_id,
        usuario_id=actor_id,
        accion="UPDATE" if origen == ORIGEN_MANUAL else "PAGO_APROBADO",
        entidad="solicitud_plan",
        entidad_id=solicitud.id,
        detalle={
            "estado": "approved",
            "alumno_id": solicitud.alumno_id,
            "plan_id": solicitud.plan_id,
            "voucher_url": solicitud.voucher_url,
            "origen": origen,
            "pago_id": pago_id,
            "monto_clp": cobrado,
            # Sólo aparece cuando el admin se saltó el guard del pago online.
            **({"forzado": True} if forzar else {}),
        },
    )



    # ── Correo al alumno: confirmación del plan aprobado (no bloqueante) ──
    # Primera vez vs renovación (mismo criterio que activar_alumno).
    try:
        alumno_obj = db.query(Usuario).filter(
            Usuario.id == solicitud.alumno_id).first()
        if alumno_obj and alumno_obj.correo:
            from app.services.email_service import (
                send_confirmacion_plan, send_confirmacion_renovacion_plan,
                formatear_fecha_es)
            # Renovación si existía ≥1 suscripción previa (sin contar la nueva).
            es_renovacion = db.query(Suscripcion).filter(
                Suscripcion.usuario_id == solicitud.alumno_id,
                Suscripcion.tenant_id == solicitud.tenant_id,
                Suscripcion.id != suscripcion.id,
            ).count() > 0
            fecha_vigencia = (formatear_fecha_es(suscripcion.fecha_expiracion)
                              if suscripcion.fecha_expiracion else "")
            link_app = url_frontend("/alumno/dashboard")
            cant = plan.creditos if plan and plan.creditos else 0
            if es_renovacion:
                send_confirmacion_renovacion_plan(
                    alumno_obj.nombre, alumno_obj.correo, plan.nombre,
                    cant, fecha_vigencia, link_app, alumno_obj.id)
            else:
                send_confirmacion_plan(
                    alumno_obj.nombre, alumno_obj.correo, plan.nombre,
                    cant, fecha_vigencia, link_app, alumno_obj.id)
    except Exception as e:
        logger.warning(f"No se pudo enviar correo de confirmación de plan: {e}")

    # ── Oferta de plan (Parte A): el pago se confirmó ────────────────────────
    # Si el plan venía de una OFERTA (promo por oferta), la oferta queda `pagada`
    # y su aviso desaparece de la campana del alumno. Es BEST-EFFORT (adentro ya
    # se traga cualquier error): un cobro confirmado no puede fallar porque no se
    # pudo cerrar la oferta. Mismo cierre que en la rama EN COLA (helper único).
    _cerrar_oferta_pagada(db, solicitud)

    return {
        "status": "approved",
        "message": "Plan activado exitosamente",
        # Fase 3b: el desglose real del cobro (auditable desde la respuesta).
        "precio_lista_clp": lista,
        "precio_final_clp": cobrado,
        "descuento_aplicado_clp": lista - cobrado,
        "descuento_referido_origen": (descuento_referido["origen"]
                                      if descuento_referido else None),
        "descuento_referido_pct": (descuento_referido["porcentaje"]
                                   if descuento_referido else None),
    }


# Estados desde los que se REABRE una solicitud para activarla a mano:
# `iniciado` (el alumno abrió el checkout y el webhook nunca llegó) y `expirada`
# (el cron la cerró por vencimiento). Son los dos estados en los que queda una
# compra ONLINE cuando Mercado Pago cobró pero el aviso no llegó al backend.
ESTADOS_REABRIBLES = ("iniciado", "expirada")

# Comentario que queda en el historial de la solicitud aprobada a mano.
COMENTARIO_MANUAL = "Activación manual del admin"


def _solicitud_para_activacion_manual(db: Session, *, tenant_id: int,
                                      alumno_id: int, plan_id: int,
                                      precio_clp: int) -> SolicitudPlan:
    """La solicitud que se va a aprobar a mano: la reusa o crea una nueva.

    Cada regla existe para que un humano y el webhook no terminen con DOS
    planes (o con un plan huérfano en la cola del admin):

    * Si el alumno ya tiene otra solicitud `pending` de un plan DISTINTO, se
      corta (409): aprobar dos compras a la vez deja la primera huérfana.
    * `approved` / `en_cola` en esta misma compra ⇒ no se activa nada (409).
    * `pending` ⇒ se usa tal cual (es la compra de siempre, con su precio).
    * `iniciado` / `expirada` ⇒ se REABRE a `pending` con un UPDATE condicional
      (el mismo estado del que parte `activar_plan`): el admin ya verificó el
      cobro, que es justo lo que el webhook no pudo confirmar.
    * No existe (o la anterior fue `rejected`) ⇒ se crea una `pending` nueva con
      el precio de lista: la fila vieja conserva su motivo en el historial.

    La fila nueva NO lleva matrícula ni descuentos online: el cobro lo cerró el
    admin por fuera del sistema y este endpoint no inventa montos.
    """
    otra_pendiente = (
        db.query(SolicitudPlan)
        .filter(
            SolicitudPlan.tenant_id == tenant_id,
            SolicitudPlan.alumno_id == alumno_id,
            SolicitudPlan.plan_id != plan_id,
            SolicitudPlan.estado == "pending",
        )
        .first()
    )
    if otra_pendiente is not None:
        raise SolicitudNoProcesable("otra_pendiente")

    ultima = (
        db.query(SolicitudPlan)
        .filter(
            SolicitudPlan.tenant_id == tenant_id,
            SolicitudPlan.alumno_id == alumno_id,
            SolicitudPlan.plan_id == plan_id,
        )
        .order_by(SolicitudPlan.id.desc())
        .first()
    )
    if ultima is not None:
        if ultima.estado == "approved":
            raise SolicitudNoProcesable("ya_activa")
        if ultima.estado == "en_cola":
            raise SolicitudNoProcesable("ya_en_cola")
        if ultima.estado == "pending":
            return ultima
        if ultima.estado in ESTADOS_REABRIBLES:
            reabierta = db.execute(
                update(SolicitudPlan)
                .where(SolicitudPlan.id == ultima.id)
                .where(SolicitudPlan.tenant_id == tenant_id)
                .where(SolicitudPlan.estado == ultima.estado)
                .values(estado="pending")
            )
            if reabierta.rowcount == 0:
                # El webhook (u otro admin) la movió mientras decidíamos.
                raise SolicitudNoProcesable("ya_procesada")
            ultima.estado = "pending"
            return ultima

    solicitud = SolicitudPlan(
        tenant_id=tenant_id,
        alumno_id=alumno_id,
        plan_id=plan_id,
        estado="pending",
        origen_pago=ORIGEN_MANUAL,
        precio_clp_snapshot=precio_clp,
    )
    db.add(solicitud)
    return solicitud


def activar_plan_manual(db: Session, *, tenant_id: int, alumno_id: int,
                        plan_id: int, actor_id: Optional[int] = None,
                        motivo: Optional[str] = None,
                        background_tasks=None) -> dict:
    """`POST /api/v1/admin/planes/{plan_id}/activar-manual`: activa sin MP.

    Es el rescate HUMANO para cuando el dinero entró por fuera del flujo online
    (efectivo, transferencia directa, o un cobro de Mercado Pago que se aprobó
    pero cuyo webhook nunca llegó al backend). Crea o retoma la solicitud y
    delega en `activar_plan` con `forzar=True`: el plan, los créditos, la
    vigencia (inicio AHORA en hora de Chile), la transacción financiera, la
    auditoría y el correo salen del MISMO código que una aprobación normal.

    `forzar=True` salta el guard que prohíbe aprobar a mano una solicitud con
    pago online sin confirmar (`_validar_aprobacion_manual`): el admin declara
    que verificó el cobro fuera del sistema. Queda auditado con
    `origen='manual'` y `forzado=True`, y si MP notifica después, la solicitud
    ya está `approved`: el webhook no duplica el plan.

    Seguridad: `tenant_id` sale del token del admin; un plan o un alumno de otro
    box responden 404 (no se revela que existen).
    """
    plan = (db.query(Plan)
            .filter(Plan.id == plan_id, Plan.tenant_id == tenant_id).first())
    if plan is None:
        raise PlanNoEncontrado(plan_id)

    alumno = (db.query(Usuario)
              .filter(Usuario.id == alumno_id,
                      Usuario.tenant_id == tenant_id).first())
    if alumno is None:
        raise AlumnoNoEncontrado(alumno_id)

    solicitud = _solicitud_para_activacion_manual(
        db, tenant_id=tenant_id, alumno_id=alumno_id, plan_id=plan_id,
        precio_clp=int(plan.precio_clp or 0))
    # La fila nueva necesita id antes de que `activar_plan` la busque.
    db.flush()

    comentario = COMENTARIO_MANUAL
    motivo_limpio = str(motivo or "").strip()
    if motivo_limpio:
        comentario = f"{COMENTARIO_MANUAL}: {motivo_limpio}"

    resultado = activar_plan(
        db, solicitud.id,
        tenant_id=tenant_id,
        actor_id=actor_id,
        origen=ORIGEN_MANUAL,
        background_tasks=background_tasks,
        forzar=True,
        comentario=comentario,
        # Activación manual: el flujo no tiene un medio de pago propio, así que
        # su `Pago` queda con `otro` y `registrado_por` = el admin que lo hizo.
        medio_pago=MEDIO_PAGO_OTRO,
        estado_detalle_pago=ESTADO_DETALLE_ACTIVACION_MANUAL,
    )
    resultado["solicitud_id"] = solicitud.id
    resultado["alumno_id"] = alumno_id
    resultado["plan_id"] = plan_id
    return resultado


def _registrar_plan_en_cola(db: Session, solicitud, plan, ahora, actor_id,
                            origen, background_tasks, *,
                            medio_pago: Optional[str] = None,
                            estado_detalle_pago: Optional[str] = None) -> dict:
    """Registra la compra de un plan que queda EN COLA (sin activar aún).

    El dinero YA entró (se cobró), así que acá se resuelve el referido y se
    registra la transacción financiera y la auditoría; lo que NO se crea es la
    `Suscripcion` activa: se activa sola cuando el plan actual termine (ver
    `activar_planes_en_cola`).
    """
    db.add(Notificacion(
        alumno_id=solicitud.alumno_id,
        tipo="aprobado",
        mensaje=(f"✅ Tu plan {plan.nombre} está pagado y quedó EN COLA: "
                 "se activa automáticamente cuando termine tu plan actual."),
        leida=False,
    ))

    # Fase 3b: el referido se resuelve al CONFIRMAR la compra (el dinero ya entró),
    # aunque la suscripción se cree después. `suscripcion_id=None` porque todavía
    # no hay suscripción que vincular (`creditos_referido.suscripcion_id` es
    # NULL-able).
    descuento_referido = None
    if solicitud.beneficio_id is None:
        descuento_referido = referidos.confirmar_compra(
            db,
            tenant_id=solicitud.tenant_id,
            usuario_id=solicitud.alumno_id,
            precio_lista_clp=precio_lista(solicitud, plan),
            suscripcion_id=None,
            ahora=ahora,
            precio_final_clp=solicitud.precio_final_clp,
        )
        if (descuento_referido is not None
                and solicitud.precio_final_clp is None
                and descuento_referido["descuento_clp"] > 0):
            solicitud.precio_final_clp = descuento_referido["precio_final_clp"]

    db.commit()

    # ── Churn: pagar un plan (aunque quede en cola) cambia la situación ──
    churn_service.programar_recalculo(
        background_tasks, solicitud.tenant_id, solicitud.alumno_id)

    lista = precio_lista(solicitud, plan)
    cobrado = (solicitud.precio_final_clp
               if solicitud.precio_final_clp is not None else lista)

    # ── Ingreso YA (plata cobrada), con referencia a la SOLICITUD ──
    try:
        alumno_tx = db.query(Usuario).filter(Usuario.id == solicitud.alumno_id).first()
        nombre_alumno_tx = alumno_tx.nombre if alumno_tx else f"usuario #{solicitud.alumno_id}"
        db.add(TransaccionFinanciera(
            tenant_id=solicitud.tenant_id,
            tipo="ingreso",
            categoria="membresia",
            monto=cobrado,
            descripcion=(
                f"Suscripcion plan {plan.nombre} ({nombre_alumno_tx})"),
            referencia_tipo="solicitud_plan",
            referencia_id=solicitud.id,
            fecha=hoy_santiago(),
        ))
        db.commit()
    except Exception as e:
        db.rollback()
        logger.warning(f"No se pudo registrar transaccion financiera: {e}")

    # ── Pago MANUAL de la aprobación EN COLA (Bloque 4) ──
    # Mismo criterio que la rama normal: la plata ya entró, así que la solicitud
    # necesita su `Pago` con `registrado_por`. Acá todavía NO hay `Suscripcion`:
    # el `Pago` cuelga de la SOLICITUD y su id queda en
    # `solicitudes_planes.pago_id`; cuando la cola se active, la suscripción
    # hereda ese `pago_id` (`activar_planes_en_cola`). Si ya hay `Pago`
    # (reintento, o el checkout de Mercado Pago) NO se crea otro.
    if origen != ORIGEN_MERCADOPAGO:
        _registrar_pago_manual(
            db, solicitud, suscripcion=None,
            monto=cobrado, precio_lista=lista, actor_id=actor_id,
            medio_pago=(medio_pago or MEDIO_PAGO_TRANSFERENCIA),
            estado_detalle=(estado_detalle_pago or ESTADO_DETALLE_COMPROBANTE),
            ahora=ahora)

    # ── Matrícula (cobro único del alumno nuevo): ingreso separado ──
    # En la rama EN COLA todavía NO existe la `Suscripcion` (se crea al activarse),
    # así que la referencia es la SOLICITUD — el mismo criterio que la transacción
    # de membresía de arriba. Por la regla de la cola (`_plan_vigente_usable` exige
    # un plan PAGADO vigente) acá el snapshot es siempre None: el bloque queda como
    # guarda explícita para que la matrícula no se pierda si esa regla cambia.
    if solicitud.matricula_clp_snapshot:
        try:
            matricula_service.registrar_ingreso(
                db,
                tenant_id=solicitud.tenant_id,
                alumno_id=solicitud.alumno_id,
                monto=solicitud.matricula_clp_snapshot,
                referencia_tipo="solicitud_plan",
                referencia_id=solicitud.id,
            )
            db.commit()
        except Exception as e:
            db.rollback()
            logger.warning(f"No se pudo registrar el ingreso de la matrícula: {e}")

    registrar_auditoria(
        db,
        tenant_id=solicitud.tenant_id,
        usuario_id=actor_id,
        accion="UPDATE" if origen == ORIGEN_MANUAL else "PAGO_APROBADO",
        entidad="solicitud_plan",
        entidad_id=solicitud.id,
        detalle={
            "estado": "en_cola",
            "alumno_id": solicitud.alumno_id,
            "plan_id": solicitud.plan_id,
            "origen": origen,
            "pago_id": solicitud.pago_id,
            "monto_clp": cobrado,
        },
    )

    # ── Correo al alumno: su plan quedó EN COLA (no bloqueante) ──
    # Mismo patrón que la confirmación de plan aprobado: en TEST/noop queda
    # registrado como `simulado`; en PROD sale por SMTP.
    try:
        alumno_obj = db.query(Usuario).filter(
            Usuario.id == solicitud.alumno_id).first()
        if alumno_obj and alumno_obj.correo:
            from app.services.email_service import send_confirmacion_plan_en_cola
            send_confirmacion_plan_en_cola(
                alumno_obj.nombre, alumno_obj.correo, plan.nombre,
                url_frontend("/alumno/dashboard"), alumno_obj.id)
    except Exception as e:
        logger.warning(f"No se pudo enviar correo de plan en cola: {e}")

    return {
        "status": "approved",
        "message": "Plan pagado: quedó en cola y se activará automáticamente.",
        "estado": "en_cola",
        "precio_lista_clp": lista,
        "precio_final_clp": cobrado,
        "descuento_aplicado_clp": lista - cobrado,
        "descuento_referido_origen": (descuento_referido["origen"]
                                      if descuento_referido else None),
        "descuento_referido_pct": (descuento_referido["porcentaje"]
                                   if descuento_referido else None),
    }



def _cerrar_planes_no_usables(db: Session, solicitud, ahora) -> list[int]:
    """Marca `vencido` los planes ACTIVOS del alumno que ya no dan acceso.

    Se llama al activar un plan EN COLA, justo ANTES de crear la suscripción nueva:
    el plan que dejó de ser usable —se le acabaron las clases
    (`creditos_disponibles = 0`) o pasó su fecha de vencimiento en día CHILENO— tiene
    que salir de `activo`, porque si no el alumno queda con DOS planes "vigentes" y
    las métricas, el banner del Dashboard y la ficha siguen leyendo el viejo.

    NO decide la cola ni cuándo se activa: eso sigue siendo sólo
    `_plan_vigente_usable` / el job diario. Acá únicamente se limpia el estado del
    plan que ya terminó. Devuelve los ids cerrados.

    Una suscripción activa sin fecha de vencimiento se considera vencida (vigente_el_dia devuelve False con None).
    """
    abiertas = db.query(Suscripcion).filter(
        Suscripcion.tenant_id == solicitud.tenant_id,
        Suscripcion.usuario_id == solicitud.alumno_id,
        Suscripcion.estado == "activo",
    ).all()

    cerradas: list[int] = []
    for sus in abiertas:
        sin_creditos = sus.creditos_disponibles == 0
        vencida = not vigente_el_dia(sus.fecha_expiracion, ahora)
        if not (sin_creditos or vencida):
            continue   # plan gratis/vigente con clases: no se toca (no es el que terminó)
        sus.estado = "vencido"
        cerradas.append(sus.id)
        logger.info(
            "Suscripción #%s del alumno %s marcada 'vencido' al activar el plan en cola",
            sus.id, solicitud.alumno_id)
    return cerradas


def _traspasar_preapproval(db: Session, solicitud, suscripcion):
    """Mueve el vínculo de Mercado Pago del ANCLA a la fila que se activa (hallazgo #3).

    CASO REAL: un cobro recurrente puede quedar EN COLA (el alumno ya tenía un plan
    pagado vigente). El alta dejó una `Suscripcion` `pendiente` que guarda el
    `mp_preapproval_id` —el ANCLA— y la cola crea OTRA fila `activo` sin vínculo. Los
    cobros mensuales resuelven por `mp_preapproval_id`
    (`services/suscripciones_mp.procesar_cobro`), así que se acreditaban en el ancla
    `pendiente`: el alumno pagaba y **la fila que da acceso no se extendía nunca**.

    Qué hace, en este orden:
      1. busca el ancla: la `pendiente` del MISMO alumno y plan con
         `mp_preapproval_id` (la más nueva si hubiera varias);
      2. le quita el vínculo y la marca `rechazado` (libera el índice único parcial
         082 —`uq_suscripciones_pendiente_por_alumno_plan`— sin borrar historial);
      3. copia `mp_preapproval_id` y `mp_estado` a la fila nueva.
    El `flush` del medio es obligatorio: `mp_preapproval_id` es UNIQUE y no puede
    estar en las dos filas al mismo tiempo.

    Devuelve el id del ancla si movió el vínculo, `None` si no había nada que mover
    (la activación sigue exactamente como antes). NO commitea.
    """
    ancla = (
        db.query(Suscripcion)
        .filter(Suscripcion.tenant_id == solicitud.tenant_id,
                Suscripcion.usuario_id == solicitud.alumno_id,
                Suscripcion.plan_id == solicitud.plan_id,
                Suscripcion.estado == "pendiente",
                Suscripcion.mp_preapproval_id.isnot(None))
        .order_by(Suscripcion.id.desc())
        .first()
    )
    if ancla is None:
        return None

    preapproval_id = ancla.mp_preapproval_id
    mp_estado = ancla.mp_estado
    ancla.mp_preapproval_id = None
    ancla.estado = "rechazado"
    db.flush()          # libera el UNIQUE de `mp_preapproval_id`

    suscripcion.mp_preapproval_id = preapproval_id
    suscripcion.mp_estado = mp_estado
    db.flush()

    logger.info(
        "Plan en cola: el preapproval %s pasa del ancla #%s (pendiente → rechazado) "
        "a la suscripción #%s, que es la que da acceso (solicitud #%s)",
        preapproval_id, ancla.id, suscripcion.id, solicitud.id)
    return ancla.id


def activar_planes_en_cola(db: Session) -> list[int]:
    """Activa las solicitudes EN COLA cuyo plan actual ya NO es usable.

    Se llama desde el job diario (después de `marcar_plan_vencido`): un plan en
    cola se activa cuando el plan actual termina por lo que ocurra PRIMERO —su
    fecha de vencimiento O que se agoten sus créditos—, que es exactamente la
    condición que evalúa `_plan_vigente_usable`. Sin admin: la activación es
    automática y arranca sus propios 30 días.

    NO commitea (el llamador —job o test— decide la transacción).
    Devuelve los ids de las suscripciones creadas.

    Si la solicitud viene de un ALTA RECURRENTE (cobro automático de MP que quedó en
    cola), el `mp_preapproval_id` del ancla `pendiente` se TRASPASA a la suscripción
    nueva (`_traspasar_preapproval`, hallazgo #3): los cobros mensuales resuelven por
    ese id y tienen que acreditarse en la fila que da acceso, no en el ancla.
    """
    pendientes = db.query(SolicitudPlan).filter(
        SolicitudPlan.estado == "en_cola").all()

    creadas: list[int] = []
    for solicitud in pendientes:
        if _plan_vigente_usable(
                db, solicitud.tenant_id, solicitud.alumno_id) is not None:
            continue

        plan = db.query(Plan).filter(Plan.id == solicitud.plan_id).first()
        if plan is None:
            logger.warning(
                "Solicitud en cola #%s con plan #%s inexistente: se omite",
                solicitud.id, solicitud.plan_id)
            continue

        ahora = ahora_santiago()
        # El plan anterior se cierra ANTES de crear el nuevo: si sigue `activo`, el
        # alumno queda con dos planes vigentes (y las métricas/banners leen el viejo).
        _cerrar_planes_no_usables(db, solicitud, ahora)
        datos_plan = datos_suscripcion_plan(plan, ahora)
        suscripcion = Suscripcion(
            tenant_id=solicitud.tenant_id,
            usuario_id=solicitud.alumno_id,
            plan_id=solicitud.plan_id,
            estado="activo",
            creditos_totales=datos_plan["creditos_totales"],
            creditos_disponibles=datos_plan["creditos_disponibles"],
            fecha_inicio=ahora,
            fecha_expiracion=datos_plan["fecha_expiracion"],
            proxima_recarga=datos_plan["proxima_recarga"],
            recargas_pendientes=datos_plan["recargas_pendientes"],
            precio_pagado_clp=(
                solicitud.precio_final_clp
                if getattr(solicitud, "precio_final_clp", None) is not None
                else precio_lista(solicitud, plan)),
        )
        if solicitud.pago_id is not None:
            suscripcion.pago_id = solicitud.pago_id
        db.add(suscripcion)
        db.flush()  # asigna el id para la notificación sin commitear

        # ── Cobro RECURRENTE en cola: el vínculo de MP pasa a ESTA fila (#3) ──
        # `_encolar_recurrente` no deja `pago_id` (el alta del preapproval no crea
        # una fila en `pagos`) y marca `origen_pago='mercadopago'`; una compra de
        # Checkout Pro SÍ deja `pago_id`. Sin esto, los cobros mensuales seguirían
        # acreditándose en el ancla `pendiente` y el alumno pagaría sin que la fila
        # que da acceso se extienda.
        # `getattr`: el modelo SIEMPRE trae `origen_pago` (NOT NULL, default manual),
        # pero un doble de test puede no declararlo.
        origen = getattr(solicitud, "origen_pago", ORIGEN_MANUAL) or ORIGEN_MANUAL
        if solicitud.pago_id is None and origen == ORIGEN_MERCADOPAGO:
            _traspasar_preapproval(db, solicitud, suscripcion)

        solicitud.estado = "approved"

        db.add(Notificacion(
            alumno_id=solicitud.alumno_id,
            tipo="aprobado",
            mensaje=(f"✅ Tu plan {plan.nombre} quedó ACTIVO automáticamente: "
                     "empieza hoy."),
            leida=False,
        ))

        # ── Correo al alumno: su plan en cola se activó solo (no bloqueante) ──
        # Reusa el patrón/asunto de send_confirmacion_plan, con tipo propio
        # `plan_activado_cola` para distinguirlo en el log de correos.
        try:
            alumno_obj = db.query(Usuario).filter(
                Usuario.id == solicitud.alumno_id).first()
            if alumno_obj and alumno_obj.correo:
                from app.services.email_service import (
                    send_confirmacion_plan_activado_cola, formatear_fecha_es)
                send_confirmacion_plan_activado_cola(
                    alumno_obj.nombre, alumno_obj.correo, plan.nombre,
                    plan.creditos if plan and plan.creditos else 0,
                    formatear_fecha_es(suscripcion.fecha_expiracion),
                    url_frontend("/alumno/dashboard"), alumno_obj.id)
        except Exception as e:
            logger.warning(
                f"No se pudo enviar correo de plan activado desde cola: {e}")

        creadas.append(suscripcion.id)
        logger.info(
            "Plan en cola activado: solicitud #%s → suscripción #%s (usuario %s)",
            solicitud.id, suscripcion.id, solicitud.alumno_id)

    return creadas

