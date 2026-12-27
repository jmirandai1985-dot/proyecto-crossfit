"""
Router de endpoints para Solicitudes de Planes (flujo admin)
"""
import logging
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import or_, update
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_admin, get_current_user

# Servido de comprobantes (voucher de plan / certificado de estudiante): la
# resolución del path dentro de su carpeta base, el media type real y la respuesta
# viven en un helper común (mismo guard para ambos documentos).
from app.core.documentos_privados import (
    puede_ver_documento,
    respuesta_documento,
)
from app.core.rate_limit import LIMIT_CRITICO, limiter
from app.db.database import get_db
from app.models.notificacion import Notificacion
from app.models.pago import Pago
from app.models.plan import Plan
from app.models.solicitud_plan import SolicitudPlan
from app.models.suscripcion import Suscripcion
from app.models.usuario import Usuario
from app.schemas.solicitud import SolicitudPlanCreate

# La aprobación (suscripción + ingreso + auditoría + correo) vive en UN servicio:
# el webhook de Mercado Pago llama a la MISMA función con `actor_id=None`. Ver
# `services/aprobacion_planes.py`.
from app.services import aprobacion_planes
from app.services import certificado_estudiante
from app.services import mercadopago_cliente as mp

# F2: el descuento vigente del alumno se aplica al SOLICITAR un plan. La aritmética (`desglose`)
# y el ciclo de vida del beneficio (`vigente`/`usar`) viven en su servicio, no acá.
from app.services import beneficios_service as beneficios
from app.services import descuento_convenio

# Matrícula configurable: el monto del alumno NUEVO se congela en la solicitud
# (una sola función decide activa + alumno nuevo; ver `services/matricula_service`).
from app.services import matricula_service

# F3b: el descuento del programa de referidos tiene que conocerse ANTES de cobrar
# (el alumno transfiere el precio final, no el de lista). El servicio es el mismo
# que después CONVIERTE el referido al aprobar: una sola regla para las dos cosas.
from app.services import referidos_service as referidos
from app.services.auditoria_service import registrar_auditoria

# Avisos del PANEL (la campana): un solo módulo decide A QUIÉN y CÓMO se avisa
# (best-effort: un aviso nunca tumba la solicitud). Ver docs/NOTIFICACIONES_PANEL.md.
from app.services.notificaciones_panel import notificar_admins_del_tenant

# El guard de "solicitud en curso" es el MISMO para transferencia y tarjeta:
# mira la solicitud `pending` y también un checkout online `iniciado` que
# todavía no generó ningún webhook (ver `services/pagos.py`).
from app.services.pagos import (
    CODIGO_PAGO_DIFERIDO_PENDIENTE,
    MENSAJE_PAGO_DIFERIDO_PENDIENTE,
    MENSAJE_PAGO_EN_CURSO,
    bloqueo_solicitud_en_curso,
)
# Plan diferido ("paga después"): con una deuda abierta el ALUMNO no puede
# pedir otro plan (el staff sí: carga planes por el panel).
from app.services import pagos_diferidos
from app.utils.santiago import ahora_santiago

router = APIRouter()

logger = logging.getLogger(__name__)


def _solicitud_con_guard(solicitud_id: int, db: Session, current_user: dict,
                         etiqueta: str):
    """Carga la solicitud y aplica el guard de documentos.

    404 si la solicitud no existe; 403 si quien pide no es el alumno dueño ni
    staff del mismo box (convención del proyecto: no silenciar la autorización).
    """
    solicitud = db.query(SolicitudPlan).filter(
        SolicitudPlan.id == solicitud_id).first()
    if not solicitud:
        raise HTTPException(status_code=404, detail="Solicitud no encontrada")

    visible = puede_ver_documento(
        usuario_id=current_user["usuario_id"],
        tenant_id=current_user["tenant_id"],
        alumno_id=solicitud.alumno_id,
        tenant_documento=solicitud.tenant_id,
        rol=current_user.get("rol", ""),
    )
    if not visible:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"No puedes descargar {etiqueta} de esta solicitud",
        )
    return solicitud


@router.post("/solicitar", status_code=status.HTTP_201_CREATED)
@limiter.limit(LIMIT_CRITICO)
def solicitar_plan(
    request: Request,
    data: SolicitudPlanCreate,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Crea una solicitud de plan pendiente de aprobación admin.
    NO activa el plan automáticamente.

    🔒 SEGURIDAD: tenant_id y alumno_id se derivan del JWT. Un alumno solo
    puede solicitar para sí mismo; coach/admin pueden hacerlo en nombre de
    un alumno del mismo box.
    """
    tenant_id = current_user["tenant_id"]
    rol = current_user.get("rol", "")

    # 🔒 IDOR: un alumno solo puede solicitar para sí mismo.
    #   Si manda un alumno_id ajeno → 403 explícito (no se silencia).
    if rol not in ("coach", "admin", "administrador"):
        if data.alumno_id != current_user["usuario_id"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No puedes solicitar un plan para otro alumno",
            )
        data.alumno_id = current_user["usuario_id"]
        # ── Plan diferido abierto: el alumno no puede pedir OTRO plan ──
        # Sus clases siguen funcionando igual (esto solo bloquea la compra de un
        # plan nuevo). El staff NO se bloquea: carga planes desde el panel.
        if pagos_diferidos.tiene_deuda_abierta(
                db, tenant_id=tenant_id, alumno_id=data.alumno_id):
            return JSONResponse(
                status_code=status.HTTP_409_CONFLICT,
                content={
                    "codigo": CODIGO_PAGO_DIFERIDO_PENDIENTE,
                    "detail": MENSAJE_PAGO_DIFERIDO_PENDIENTE,
                },
            )
    else:
        # Staff: permitir pedido en nombre de un alumno, pero dentro del box.
        # El alumno destino debe pertenecer al tenant del token.
        alumno_destino = db.query(Usuario).filter(
            Usuario.id == data.alumno_id,
            Usuario.tenant_id == tenant_id
        ).first()
        if not alumno_destino:
            raise HTTPException(
                status_code=403,
                detail="El alumno destino no pertenece a este box",
            )

    # El tenant SIEMPRE sale del token (nunca del body).
    data.tenant_id = tenant_id

    # Verificar que el plan existe
    plan = db.query(Plan).filter(Plan.id == data.plan_id).first()
    if not plan:
        raise HTTPException(status_code=404, detail="Plan no encontrado")

    # ── Reglas D/E del CERTIFICADO de estudiante también en TRANSFERENCIA ──
    # La MISMA regla que `/pagos/membresia` y `/pagos/suscripcion`: un plan de
    # estudiante con el certificado vencido (pendiente de más de 48 h) o rechazado
    # no se puede comprar NI por transferencia. Los planes normales no cambian.
    resultado_certificado = certificado_estudiante.resultado_compra_plan(
        db, tenant_id=data.tenant_id, alumno_id=data.alumno_id, plan=plan)
    if certificado_estudiante.esta_bloqueada(resultado_certificado):
        logger.info(
            "Solicitud de plan de estudiante BLOQUEADA (%s) para el alumno %s",
            resultado_certificado, data.alumno_id)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=certificado_estudiante.mensaje_bloqueo(resultado_certificado))

    # Verificar que no tenga una solicitud/pago EN CURSO. Además de la
    # `pending` histórica, cuenta un checkout online `iniciado` de menos de 30
    # min: si no, el alumno podría abrir una transferencia mientras tiene la
    # pasarela a medio camino (y el admin vería dos intenciones de compra).
    motivo = bloqueo_solicitud_en_curso(
        db, tenant_id=data.tenant_id, alumno_id=data.alumno_id)
    if motivo == "solicitud_pendiente":
        raise HTTPException(
            status_code=400, detail="Ya tienes una solicitud pendiente")
    if motivo == "pago_en_curso":
        raise HTTPException(status_code=400, detail=MENSAJE_PAGO_EN_CURSO)

    # ── F2: el descuento VIGENTE del alumno se aplica a ESTA compra ──
    # El precio de lista se conserva como snapshot (`precio_clp_snapshot`, P0-4) y la solicitud
    # guarda el % y el precio final: la aprobación cobra el FINAL, no el de lista. La aritmética es
    # del servicio (`desglose`): un `%` calculado en dos lados es un `%` que se desincroniza.
    descuento = {}
    origen_descuento = None
    pct_convenio = None
    lista = plan.precio_clp
    if isinstance(lista, int) and not isinstance(lista, bool) and lista > 0:
        vigente = beneficios.vigente(db, data.alumno_id, tipo=beneficios.TIPO_DESCUENTO)
        if vigente is not None:
            aritmetica = beneficios.desglose(vigente, lista)
            descuento = {
                "beneficio_id": vigente.id,
                "descuento_pct": aritmetica["descuento_pct"],
                "precio_final_clp": aritmetica["precio_final_clp"],
            }
            origen_descuento = "fidelizacion"

    # ── Fase 3b: el descuento del REFERIDO también se congela AL SOLICITAR ──
    # Antes se resolvía al aprobar: el alumno transfería el precio de lista y el
    # admin veía otro monto en la misma pantalla. `previsualizar_compra` NO
    # convierte el referido ni consume el crédito (eso sigue pasando al aprobar,
    # en `confirmar_compra`): sólo fija el número que se cobra. Sin apilar: si ya
    # hay un beneficio F2, el referido espera su turno (la misma regla que aplica
    # la aprobación).
    if not descuento and isinstance(lista, int) and not isinstance(lista, bool) \
            and lista > 0:
        premio = referidos.previsualizar_compra(
            db, tenant_id=data.tenant_id, usuario_id=data.alumno_id,
            precio_lista_clp=lista)
        if premio is not None and premio["descuento_clp"] > 0:
            descuento = {
                # `descuento_pct` es Integer en la solicitud: el % del programa se
                # guarda redondeado para mostrarlo; el monto que manda es el final.
                "descuento_pct": int(round(premio["porcentaje"])),
                "precio_final_clp": premio["precio_final_clp"],
            }
            origen_descuento = "referido"

    # ── Descuento por convenio (sin apilar con F2/referidos) ──
    # El porcentaje exacto vive en el alumno; la solicitud guarda el % redondeado
    # para mostrar y el precio final exacto (que es lo que se cobra y luego
    # registra el ingreso/la suscripción).
    if not descuento and isinstance(lista, int) and not isinstance(lista, bool) \
            and lista > 0:
        alumno_descuento = db.query(Usuario).filter(
            Usuario.id == data.alumno_id).first()
        pct_convenio = descuento_convenio.porcentaje_de_alumno(alumno_descuento)
        if pct_convenio is not None:
            aritmetica = descuento_convenio.desglose_convenio(lista, pct_convenio)
            descuento = {
                "descuento_pct": aritmetica["descuento_pct_mostrado"],
                "precio_final_clp": aritmetica["precio_final_clp"],
            }
            origen_descuento = "convenio"

    solicitud = SolicitudPlan(
        tenant_id=data.tenant_id,
        alumno_id=data.alumno_id,
        plan_id=data.plan_id,
        estado="pending",
        voucher_url=data.voucher_url,
        certificado_estudiante_url=data.certificado_estudiante_url,
        # Regla A/B: si la solicitud trae certificado, nace PENDIENTE DE REVISIÓN y
        # arranca el reloj de las 48 h. Las 4 columnas son de la migración 099.
        certificado_estado=(certificado_estudiante.PENDIENTE
                            if data.certificado_estudiante_url else None),
        certificado_subido_en=(ahora_santiago()
                               if data.certificado_estudiante_url else None),
        # ── P0-4 (S-01): snapshot del precio vigente AL SOLICITAR ──
        # La aprobación/ingreso NO debe depender de cambios de precio posteriores.
        precio_clp_snapshot=plan.precio_clp,
        # Matrícula (cobro único del alumno nuevo): se CONGELA acá. Si el admin la
        # apaga o la cambia después, esta solicitud conserva su monto (y la
        # transacción de `activar_plan` usa el snapshot, no el valor vigente).
        matricula_clp_snapshot=matricula_service.monto_para_alumno(
            db, data.tenant_id, data.alumno_id),
        **descuento,
    )
    db.add(solicitud)
    db.commit()
    db.refresh(solicitud)

    # El beneficio se marca USADO en el mismo movimiento: es la conversión que mide la F4 y ocurre
    # una sola vez (si la solicitud se rechaza, el descuento ya se aplicó a esta compra: volver a
    # usarlo sería el mismo regalo dos veces).
    if descuento.get("beneficio_id"):
        beneficio = beneficios.vigente(db, data.alumno_id, tipo=beneficios.TIPO_DESCUENTO)
        if beneficio is not None and beneficio.id == descuento["beneficio_id"]:
            try:
                beneficios.usar(db, beneficio, precio_lista_clp=plan.precio_clp)
            except beneficios.BeneficioError as e:
                # La solicitud YA está guardada con su descuento: si el uso falla, se dice y no se
                # rompe la solicitud (el panel lo puede ver en la pestaña Beneficios).
                logger.warning(f"No se pudo marcar el beneficio #{beneficio.id} como usado: {e}")

    # ── Campana del ADMIN: la solicitud con voucher también avisa ──
    # Antes la solicitud vivía SÓLO en el Dashboard (/admin/dashboard, GET
    # /solicitudes/pendientes): si el admin no entraba a esa pantalla, el voucher
    # quedaba sin revisar y nada se lo recordaba (la campana sólo tenía avisos para
    # el alumno). El mensaje dice el alumno y el plan —lo que el admin necesita para
    # ubicar el comprobante— y el #id para encontrarla en la lista de pendientes.
    # El `tipo` 'plan_solicitado' entra en la columna (`String(20)`: 14 caracteres).
    alumno_solicitante = db.query(Usuario).filter(
        Usuario.id == data.alumno_id).first()
    nombre_alumno = (
        alumno_solicitante.nombre if alumno_solicitante
        else f"Alumno #{data.alumno_id}")
    notificar_admins_del_tenant(
        db, data.tenant_id, "plan_solicitado",
        f"💳 Nueva solicitud de plan de {nombre_alumno}: "
        f"{plan.nombre} (solicitud #{solicitud.id})")

    # ── Regla B: el CERTIFICADO también llega al admin, como pendiente ──
    # Va en su propio aviso (`certificado_revisar`) para que el admin vea de un
    # golpe que hay un documento esperando revisión, sin depender de si la compra
    # se paga por transferencia o por Mercado Pago.
    # `commit=False`: la transacción la cierra este endpoint (mismo patrón que el
    # aviso de cobro sin resultado), por eso el commit explícito de abajo.
    if data.certificado_estudiante_url:
        notificar_admins_del_tenant(
            db, data.tenant_id, certificado_estudiante.TIPO_AVISO_CERTIFICADO,
            certificado_estudiante.mensaje_aviso_admin(
                alumno=nombre_alumno, plan=plan.nombre,
                solicitud_id=solicitud.id),
            commit=False)
        db.commit()

    return {
        "status": "pending",
        "message": "Solicitud enviada. El admin la revisará en 24h",
        "id": solicitud.id,
        # F2: el frontend muestra el precio de lista tachado y el final (y hasta cuándo valía).
        "precio_lista_clp": plan.precio_clp,
        "descuento_pct": solicitud.descuento_pct,
        "precio_final_clp": solicitud.precio_final_clp,
        "beneficio_id": solicitud.beneficio_id,
        # Origen informativo del descuento (fidelizacion | referido | convenio | None).
        "descuento_origen": origen_descuento,
        "descuento_convenio_pct": (
            float(pct_convenio) if origen_descuento == "convenio" else None),
        # Matrícula congelada en ESTA solicitud (None = no aplica).
        "matricula_clp": solicitud.matricula_clp_snapshot,
    }


@router.get("/pendientes")
def listar_solicitudes_pendientes(
    tenant_id: Optional[int] = None,
    solo_con_voucher: bool = False,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Lista solicitudes pendientes para el admin (solo admin, tenant del token).

    `solo_con_voucher=True` es el filtro de la cola "Pendientes → Solicitudes" del admin:
    sólo trae las `pending` que TIENEN comprobante (transferencia, requieren validación
    manual). Las `pending` SIN voucher son pagos ONLINE (Mercado Pago) que YA tuvieron
    al menos un aviso real de MP y se resuelven solos vía webhook o expiran a los 30 min
    (`expirar_pendientes`, services/pagos.py): no requieren acción del admin y no deben
    listarse en esa cola. Sin el flag se devuelve TODO, por compatibilidad con los
    consumidores que necesitan ver también el estado del pago online (p. ej. la pestaña
    "Solicitudes" del admin, que la explica con su badge del estado real del pago).

    Las solicitudes en `iniciado` NO aparecen con ni sin el flag: son la intención
    previa al primer webhook (el alumno todavía no hizo nada en Mercado Pago).
    """
    # 🔒 SEGURIDAD: tenant_id del token; el query param se ignora.
    tenant_id = current_user["tenant_id"]
    # ── Sin N+1 (era N+N): plan y alumno vienen en la MISMA consulta ────────
    # ANTES: 1 SELECT de `solicitudes_planes` + 2 por CADA fila (Plan y Usuario),
    # o sea 1+2N: con 20 pendientes eran 41 consultas.
    # AHORA: 1 SELECT con LEFT JOIN a `planes` y `usuarios` por `id` — el mismo
    # criterio de antes (el nombre se resolvía por id, sin filtro de tenant), así
    # que una solicitud huérfana sigue mostrando "Desconocido" en vez de romper.
    query = db.query(
        SolicitudPlan, Plan.nombre, Plan.precio_clp, Usuario.nombre,
        Usuario.correo, Pago.estado, Pago.external_reference, Pago.pagado_en,
    ).outerjoin(
        Plan, Plan.id == SolicitudPlan.plan_id,
    ).outerjoin(
        Usuario, Usuario.id == SolicitudPlan.alumno_id,
    ).outerjoin(
        Pago, Pago.id == SolicitudPlan.pago_id,
    ).filter(
        SolicitudPlan.tenant_id == tenant_id,
        SolicitudPlan.estado == "pending"
    )

    # Las solicitudes de pago online nacen SIN voucher (se crean antes de redirigir a
    # Mercado Pago): no son un comprobante que el admin deba revisar. Mismo criterio
    # que `GET /pedidos?solo_con_voucher=true` (Parte I de Pedidos).
    if solo_con_voucher:
        # El certificado de estudiante PENDIENTE también entra a la cola aunque la
        # solicitud no tenga voucher: los pagos ONLINE nacen sin comprobante, y si
        # no entraran acá el admin no tendría dónde aprobar/rechazar el certificado.
        query = query.filter(or_(
            SolicitudPlan.voucher_url.isnot(None),
            SolicitudPlan.certificado_estado == certificado_estudiante.PENDIENTE,
        ))

    filas = query.order_by(SolicitudPlan.created_at.desc()).all()

    results = []
    for (s, plan_nombre, plan_precio_clp, alumno_nombre, alumno_correo,
         pago_estado, pago_external_reference, pago_pagado_en) in filas:
        precio_lista = plan_precio_clp if plan_precio_clp is not None else 0
        results.append({
            "id": s.id,
            "alumno_nombre": alumno_nombre or "Desconocido",
            "alumno_email": alumno_correo or "",
            "plan_nombre": plan_nombre or "Desconocido",
            "plan_precio": (s.precio_clp_snapshot
                            if s.precio_clp_snapshot is not None
                            else precio_lista),
            # ── F2: el descuento que se le aplicó al precio de lista (NULL = sin beneficio) ──
            # El precio de lista ya viaja en `plan_precio`: acá van el % y lo que hay que cobrar.
            "descuento_pct": s.descuento_pct,
            "precio_final": (s.precio_final_clp if s.precio_final_clp is not None
                             else (s.precio_clp_snapshot
                                   if s.precio_clp_snapshot is not None
                                   else precio_lista)),
            "beneficio_id": s.beneficio_id,
            # Matrícula de esta compra (el alumno transfiere plan + matrícula).
            "matricula_clp": s.matricula_clp_snapshot,
            "voucher_url": s.voucher_url,
            "certificado_estudiante_url": s.certificado_estudiante_url,
            # ── Revisión del certificado (migración 099) ──
            # `certificado_estado_visible` incluye el "vencido" DERIVADO (pendiente de
            # más de 48 h): no se guarda, se calcula con la misma regla pura que
            # decide la compra. Los botones de aprobar/rechazar sólo se ofrecen con
            # un certificado en `pendiente`.
            "certificado_estado": s.certificado_estado,
            "certificado_estado_visible": certificado_estudiante.estado_visible(s),
            "certificado_subido_en": s.certificado_subido_en,
            "certificado_revisado_en": s.certificado_revisado_en,
            "puede_revisar_certificado": (
                bool(s.certificado_estudiante_url)
                and (s.certificado_estado or "").strip().lower()
                == certificado_estudiante.PENDIENTE),
            # ── Pago online (migración 067) ──
            # `origen_pago='mercadopago'` ⇒ NO hay comprobante. El panel decide el
            # badge según `pago_estado` (la confirmación REAL del webhook, no la
            # mera intención de pagar). `pago_id` queda para la trazabilidad.
            "origen_pago": s.origen_pago or "manual",
            "pago_id": s.pago_id,
            "pago_estado": pago_estado,
            "pago_external_reference": pago_external_reference,
            "pago_fecha": str(pago_pagado_en) if pago_pagado_en else None,
            "estado": s.estado,
            "created_at": s.created_at,
        })
    return results


@router.get("/alumno/{alumno_id}")
def listar_solicitudes_de_alumno(
    alumno_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Solicitudes de plan de UN alumno (para revisar SU comprobante).

    POR QUÉ EXISTE: el padrón (Admin → Alumnos) tiene un botón "Voucher" por fila.
    Ese modal no sabía qué solicitud mostrar —`/pendientes` sólo trae la COLA del box,
    así que la solicitud de un alumno ya aprobado o rechazado no aparecía— y terminaba
    pintando un comprobante INVENTADO (TXN y monto fijos) con un selector de plan: el
    admin creía estar revisando el pago sin haber visto ningún archivo. Con este
    listado el modal pide el comprobante REAL de la solicitud correcta al endpoint
    autenticado (`/{solicitud_id}/voucher`).

    🔒 Guard de documentos (mismo criterio que el voucher suelto): el alumno dueño o
    staff del MISMO box. Un alumno ajeno responde 403 explícito (no se silencia).

    Se ordena de la más nueva a la más vieja: la primera con `voucher_url` es la que
    el modal muestra por defecto (una pendiente primero, ver `solicitudConComprobante`
    en el front).
    """
    alumno = db.query(Usuario).filter(Usuario.id == alumno_id).first()
    if not alumno:
        raise HTTPException(status_code=404, detail="Alumno no encontrado")

    visible = puede_ver_documento(
        usuario_id=current_user["usuario_id"],
        tenant_id=current_user["tenant_id"],
        alumno_id=alumno_id,
        tenant_documento=alumno.tenant_id,
        rol=current_user.get("rol", ""),
    )
    if not visible:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No puedes ver los comprobantes de este alumno",
        )

    # El `tenant_id` de la solicitud también se filtra: el guard ya limita a dueño o
    # box, pero así una fila con tenant cruzado nunca se cuela en la respuesta.
    solicitudes = db.query(SolicitudPlan).filter(
        SolicitudPlan.alumno_id == alumno_id,
        SolicitudPlan.tenant_id == current_user["tenant_id"],
        # `iniciado` es una intención de pago online que todavía no tuvo ningún
        # aviso de MP: no es una solicitud que el admin deba ver (ni el alumno
        # como historial). Aparece recién cuando el webhook la abre/cierra.
        SolicitudPlan.estado != "iniciado",
    ).order_by(SolicitudPlan.created_at.desc()).limit(50).all()

    # Los planes se traen de una vez (una solicitud vieja puede apuntar a un plan
    # que ya no está activo; `Plan.nombre` sigue siendo el nombre con que se pidió).
    planes_por_id = {}
    if solicitudes:
        ids = {s.plan_id for s in solicitudes}
        planes_por_id = {
            p.id: p for p in db.query(Plan).filter(Plan.id.in_(ids)).all()
        }

    results = []
    for s in solicitudes:
        plan = planes_por_id.get(s.plan_id)
        results.append({
            "id": s.id,
            "estado": s.estado,
            "plan_nombre": plan.nombre if plan else "Desconocido",
            # Precio de LISTA (snapshot) y precio FINAL con descuento: los mismos dos
            # números que muestra la cola de Pendientes, para no inventar un monto.
            "plan_precio": (s.precio_clp_snapshot
                            if s.precio_clp_snapshot is not None
                            else (plan.precio_clp if plan else 0)),
            "descuento_pct": s.descuento_pct,
            "precio_final": (s.precio_final_clp if s.precio_final_clp is not None
                             else (s.precio_clp_snapshot
                                   if s.precio_clp_snapshot is not None
                                   else (plan.precio_clp if plan else 0))),
            # Matrícula congelada en la solicitud (None = no aplica).
            "matricula_clp": s.matricula_clp_snapshot,
            "voucher_url": s.voucher_url,
            "certificado_estudiante_url": s.certificado_estudiante_url,
            "comentario_admin": s.comentario_admin,
            # Pago online: el historial del alumno también muestra el badge.
            "origen_pago": s.origen_pago or "manual",
            "pago_id": s.pago_id,
            "created_at": s.created_at,
        })
    return results


@router.get("/{solicitud_id}/voucher")
def descargar_voucher(
    solicitud_id: int,
    inline: bool = False,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Devuelve el voucher de pago de una solicitud (usuario autenticado).

    - Por defecto: descarga forzada (Content-Disposition: attachment).
    - ?inline=1: se sirve para previsualizar (Content-Disposition: inline).

    El panel admin consume SIEMPRE este endpoint (con responseType='blob') para
    vista previa y descarga, en vez de la URL pública /static/uploads/... (que
    StaticFiles sirve SIN autenticación).
    """
    solicitud = _solicitud_con_guard(solicitud_id, db, current_user, "el voucher")

    if not solicitud.voucher_url:
        raise HTTPException(status_code=404, detail="Sin voucher disponible")

    # Dos orígenes posibles: comprobantes HISTÓRICOS en /static/uploads/... y los
    # NUEVOS en /privado/vouchers/ (private_uploads/). El helper resuelve el path
    # DENTRO de su carpeta base (anti traversal) y arma la respuesta.
    return respuesta_documento(solicitud.voucher_url, "voucher", inline)


@router.get("/{solicitud_id}/certificado")
def descargar_certificado(
    solicitud_id: int,
    inline: bool = False,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Devuelve el CERTIFICADO DE ESTUDIANTE de una solicitud (usuario autenticado).

    Espejo del endpoint del voucher: mismo guard (alumno dueño o staff del mismo
    box), mismos DOS orígenes de archivo y mismo ?inline=1 para previsualizar.

    Antes el certificado se subía a /static/uploads/ (público) y el panel lo abría
    por su URL: cualquiera con el link veía el documento del alumno. Ahora se sube
    con ?privado=1 y se sirve SOLO por este endpoint autenticado.
    """
    solicitud = _solicitud_con_guard(
        solicitud_id, db, current_user, "el certificado")

    if not solicitud.certificado_estudiante_url:
        raise HTTPException(status_code=404, detail="Sin certificado disponible")

    return respuesta_documento(
        solicitud.certificado_estudiante_url, "certificado", inline)


# ── Revisión del CERTIFICADO de estudiante (migración 099) ──────────────────
# Sólo el admin del box, y sólo mientras el certificado siga `pendiente`. El rechazo
# puede tocar DINERO (regla F): si el alumno tiene un cobro automático de un plan de
# estudiante, se cancela en Mercado Pago PRIMERO y, si MP falla, no se cambia nada.
_ESTADOS_CON_COBRO_AUTOMATICO = ("activo", "vencido", "pendiente")


def _solicitud_para_revisar(db: Session, solicitud_id: int, tenant_id: int):
    """Solicitud lista para revisar: 404 / 403 (otro box) / 409 (sin pendiente).

    El 403 es a propósito para otro box (así lo pide la regla del certificado); el
    resto de los documentos del módulo responde 404 para no revelar el id.
    """
    solicitud = db.query(SolicitudPlan).filter(
        SolicitudPlan.id == solicitud_id).first()
    if solicitud is None:
        raise HTTPException(status_code=404, detail="Solicitud no encontrada")
    if solicitud.tenant_id != tenant_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Esa solicitud es de otro box: no puedes revisar su certificado.")
    if not solicitud.certificado_estudiante_url:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=("Esta solicitud no tiene un certificado de estudiante para "
                    "revisar."))
    estado = str(getattr(solicitud.certificado_estado, "value",
                         solicitud.certificado_estado) or "").strip().lower()
    if estado != certificado_estudiante.PENDIENTE:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=("Ese certificado ya fue revisado"
                    + (f" ({estado})" if estado else "")
                    + ": sólo se puede revisar un certificado pendiente."))
    return solicitud


def _preapprovals_de_planes_estudiante(db: Session, *, tenant_id: int,
                                       alumno_id: int) -> list:
    """`mp_preapproval_id` VIVOS del alumno en planes que PIDEN certificado.

    Regla F: son los únicos que se cancelan al rechazar un certificado. Un cobro
    automático de un plan normal no se toca.
    """
    filas = (
        db.query(Suscripcion.mp_preapproval_id)
        .join(Plan, Plan.id == Suscripcion.plan_id)
        .filter(
            Suscripcion.tenant_id == tenant_id,
            Suscripcion.usuario_id == alumno_id,
            Suscripcion.mp_preapproval_id.isnot(None),
            Suscripcion.estado.in_(_ESTADOS_CON_COBRO_AUTOMATICO),
            Plan.requiere_certificado_estudiante.is_(True),
        )
        .order_by(Suscripcion.id.desc())
        .all()
    )
    ids: list = []
    for (preapproval_id,) in filas:
        limpio = (preapproval_id or "").strip()
        if limpio and limpio not in ids:
            ids.append(limpio)
    return ids


@router.put("/{solicitud_id}/certificado/aprobar")
@limiter.limit(LIMIT_CRITICO)
def aprobar_certificado(
    request: Request,
    solicitud_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """El admin APRUEBA el certificado: habilita comprar (y el cobro automático).

    No toca el estado de la solicitud ni el plan: el plan lo activa la aprobación
    de la solicitud (`/aprobar`) o el webhook del pago.
    """
    solicitud = _solicitud_para_revisar(
        db, solicitud_id, current_user["tenant_id"])

    solicitud.certificado_estado = certificado_estudiante.APROBADO
    solicitud.certificado_revisado_en = ahora_santiago()
    solicitud.certificado_revisado_por = current_user["usuario_id"]
    db.commit()
    db.refresh(solicitud)

    registrar_auditoria(
        db,
        tenant_id=current_user["tenant_id"],
        usuario_id=current_user["usuario_id"],
        accion="UPDATE",
        entidad="solicitud_plan",
        entidad_id=solicitud.id,
        detalle={
            "accion": "certificado_aprobado",
            "alumno_id": solicitud.alumno_id,
            "plan_id": solicitud.plan_id,
        },
    )

    return {
        "status": "aprobado",
        "solicitud_id": solicitud.id,
        "certificado_estado": certificado_estudiante.APROBADO,
        "message": "Certificado aprobado",
    }


@router.put("/{solicitud_id}/certificado/rechazar")
@limiter.limit(LIMIT_CRITICO)
def rechazar_certificado(
    request: Request,
    solicitud_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """El admin RECHAZA el certificado y, si hay, corta el cobro automático (F).

    Orden (la plata primero, igual que el `cancelar-recurrente` del admin):

      1. se buscan los cobros automáticos VIVOS del alumno en planes de ESTUDIANTE;
      2. se cancelan en Mercado Pago — si MP falla (502/503) el certificado queda
         como estaba: el admin reintenta;
      3. recién con el OK de MP el certificado pasa a `rechazado`.

    El mes ya pagado NO se devuelve ni se toca el acceso: la suscripción conserva su
    `fecha_expiracion` (ese mes se cobró y se usó).
    """
    solicitud = _solicitud_para_revisar(
        db, solicitud_id, current_user["tenant_id"])
    tenant_id = current_user["tenant_id"]

    preapprovals = _preapprovals_de_planes_estudiante(
        db, tenant_id=tenant_id, alumno_id=solicitud.alumno_id)
    cancelados: list = []
    for preapproval_id in preapprovals:
        try:
            datos_mp = mp.cancelar_preapproval(preapproval_id)
        except mp.PagoOnlineNoDisponible:
            logger.warning(
                "Certificado: MP no disponible al cancelar el cobro automático %s "
                "(solicitud %s)", preapproval_id, solicitud.id)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=("Mercado Pago no está disponible ahora: el cobro "
                        "automático NO se canceló y el certificado quedó como "
                        "estaba. Reintenta en unos minutos."),
            )
        except mp.ErrorMercadoPago as error:
            logger.warning(
                "Certificado: MP no confirmó la cancelación del cobro automático "
                "%s (solicitud %s): %s", preapproval_id, solicitud.id, error)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=("Mercado Pago no confirmó la cancelación del cobro "
                        "automático: el certificado quedó como estaba. Reintenta "
                        "en unos minutos."),
            )
        cancelados.append({
            "mp_preapproval_id": preapproval_id,
            "mp_estado": (datos_mp or {}).get("status"),
        })

    solicitud.certificado_estado = certificado_estudiante.RECHAZADO
    solicitud.certificado_revisado_en = ahora_santiago()
    solicitud.certificado_revisado_por = current_user["usuario_id"]
    db.commit()
    db.refresh(solicitud)

    registrar_auditoria(
        db,
        tenant_id=tenant_id,
        usuario_id=current_user["usuario_id"],
        accion="UPDATE",
        entidad="solicitud_plan",
        entidad_id=solicitud.id,
        detalle={
            "accion": "certificado_rechazado",
            "alumno_id": solicitud.alumno_id,
            "plan_id": solicitud.plan_id,
            "cobros_automaticos_cancelados": cancelados,
        },
    )

    return {
        "status": "rechazado",
        "solicitud_id": solicitud.id,
        "certificado_estado": certificado_estudiante.RECHAZADO,
        "cobros_cancelados": cancelados,
        "message": ("Certificado rechazado; el cobro automático de estudiante se "
                    "canceló" if cancelados else "Certificado rechazado"),
    }


@router.put("/{solicitud_id}/aprobar")

@limiter.limit(LIMIT_CRITICO)
def aprobar_solicitud(
    request: Request,
    solicitud_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Admin aprueba solicitud: cambia estado, crea suscripción y activa el plan.

    Además crea una notificación para el alumno y envía el correo de confirmación.

    SEGURIDAD: el admin sale del token JWT (get_current_admin), NO de un
    parámetro enviado por el cliente (elimina el spoofing de admin_id).

    La lógica vive en `services/aprobacion_planes.py::activar_plan` porque hay un
    SEGUNDO camino que también activa planes: el webhook de Mercado Pago cuando
    el pago queda `approved`. Dos copias de esta función serían dos verdades
    (plan duplicado o dos ingresos en `transacciones_financieras`). Este endpoint
    sólo valida, delega y traduce los errores de negocio a los mismos códigos y
    mensajes de siempre.
    """
    try:
        return aprobacion_planes.activar_plan(
            db,
            solicitud_id,
            # ── FIX S2 (seguridad): la solicitud debe ser del tenant del admin ──
            # Un admin del box A ya no puede aprobar solicitudes del box B
            # (cross-tenant). Se responde 404 (no 403) para no revelar que el id
            # existe en otro tenant.
            tenant_id=current_user["tenant_id"],
            actor_id=current_user["usuario_id"],
            origen=aprobacion_planes.ORIGEN_MANUAL,
            background_tasks=background_tasks,
            # Comprobante de transferencia aprobado a mano: su `Pago` manual queda
            # con medio `transferencia` y `registrado_por` = este admin.
            medio_pago=aprobacion_planes.MEDIO_PAGO_TRANSFERENCIA,
        )
    except aprobacion_planes.SolicitudNoProcesable as error:
        # Distinguir 404 (no existe / otro tenant), 400 (ya procesada) y 409
        # (el alumno ya tiene un plan en cola esperando su turno).
        if error.motivo == "no_encontrada":
            raise HTTPException(status_code=404,
                                detail="Solicitud no encontrada")
        if error.motivo == "ya_en_cola":
            raise HTTPException(
                status_code=409,
                detail=("El alumno ya tiene un plan en cola: primero debe "
                        "activarse el que está esperando."),
            )
        raise HTTPException(
            status_code=400,
            detail="La solicitud ya fue procesada (aprobada o rechazada)",
        )
    except aprobacion_planes.PlanNoEncontrado:
        raise HTTPException(status_code=404, detail="Plan no encontrado")
    except aprobacion_planes.PagoOnlineNoConfirmado:
        raise HTTPException(
            status_code=409,
            detail=("No se puede aprobar: el pago online de esta solicitud "
                    "todavía no está confirmado por Mercado Pago. Espera la "
                    "confirmación del cobro o rechazala."),
        )


@router.put("/{solicitud_id}/rechazar")
@limiter.limit(LIMIT_CRITICO)
def rechazar_solicitud(
    request: Request,
    solicitud_id: int,
    motivo: Optional[str] = "Rechazado",
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Admin rechaza solicitud y crea notificación. El admin sale del token JWT."""
    # 🔒 El admin autenticado por token (elimina el spoofing de admin_id)
    admin_id = current_user["usuario_id"]

    # ── FIX S2 (seguridad): la solicitud debe ser del tenant del admin ──
    # Un admin del box A ya no puede rechazar solicitudes del box B (cross-tenant).
    # Se devuelve 404 (no 403) para no revelar que el id existe en otro tenant.
    # ── FIX doble-procesamiento (ATOMICO): igual que aprobar.
    result = db.execute(
        update(SolicitudPlan)
        .where(SolicitudPlan.id == solicitud_id)
        .where(SolicitudPlan.tenant_id == current_user["tenant_id"])
        .where(SolicitudPlan.estado == "pending")
        .values(estado="rejected", aprobado_por=admin_id, comentario_admin=motivo)
    )
    if result.rowcount == 0:
        # Distinguir 404 (no existe / otro tenant) de 400 (ya procesada)
        solicitud = db.query(SolicitudPlan).filter(
            SolicitudPlan.id == solicitud_id,
            SolicitudPlan.tenant_id == current_user["tenant_id"],
        ).first()
        if not solicitud:
            raise HTTPException(status_code=404, detail="Solicitud no encontrada")
        raise HTTPException(
            status_code=400,
            detail="La solicitud ya fue procesada (aprobada o rechazada)",
        )
    solicitud = db.query(SolicitudPlan).filter(
        SolicitudPlan.id == solicitud_id).first()
    db.commit()

    # ── Auditoría interna: rechazo de comprobante ──
    registrar_auditoria(
        db,
        tenant_id=current_user["tenant_id"],
        usuario_id=current_user["usuario_id"],
        accion="UPDATE",
        entidad="solicitud_plan",
        entidad_id=solicitud.id,
        detalle={
            "estado": "rejected",
            "alumno_id": solicitud.alumno_id,
            "plan_id": solicitud.plan_id,
            "motivo": motivo,
        },
    )

    # Crear notificación de rechazo
    plan = db.query(Plan).filter(Plan.id == solicitud.plan_id).first()
    plan_nombre = plan.nombre if plan else "solicitado"
    notificacion = Notificacion(
        alumno_id=solicitud.alumno_id,
        tipo="rechazado",
        mensaje=f"❌ Tu solicitud para {plan_nombre} fue rechazada. Motivo: {motivo}. Puedes intentar de nuevo",
        leida=False,
    )
    db.add(notificacion)
    db.commit()

    return {"status": "rejected", "message": "Solicitud rechazada"}
