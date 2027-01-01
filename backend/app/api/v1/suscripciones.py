from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Query
from sqlalchemy.orm import Session
from typing import Optional
from datetime import date, datetime, timedelta, timezone
import logging

from pydantic import BaseModel, Field, field_validator
from app.db.database import get_db
from app.models.suscripcion import EstadoSuscripcion, Suscripcion
from app.models.transaccion_financiera import TransaccionFinanciera
from app.models.usuario import RolUsuario, Usuario
from app.core.dependencies import get_current_admin
from app.core.estados import da_acceso_hoy, es_plan_prueba, plan_es_prueba
from app.core.rate_limit import limiter, LIMIT_CRITICO
from app.services import anulacion_suscripcion
from app.services import carga_con_cobro as carga_cobro
from app.services import churn_service
from app.services import email_service
from app.services import referidos_service
from app.services import mercadopago_cliente as mp
from app.services import descuento_cobro
from app.services import origen_suscripcion
from app.services import planes_extendidos_service as planes_ext_service
from app.services.historial_alumno_service import pagos_aprobados_por_suscripcion
from app.services.auditoria_service import registrar_auditoria
from app.models.plan import Plan
from app.utils.planes import (PERIODOS_EXTENDIDOS,
                              aplicar_extra_a_disponibles,
                              calcular_carga_manual_extendida,
                              clases_extra_a_sumar, creditos_de_plan,
                              cupo_efectivo_mes, datos_suscripcion_plan,
                              plan_es_ilimitado, validar_clases_extra_mes)
from app.utils.santiago import (hoy_santiago, fecha_chile, fin_de_plan_chile,
                                fin_del_dia_chile, inicio_del_dia_chile)   # HOY en Chile (la TZ del proceso es UTC)

router = APIRouter()
logger = logging.getLogger(__name__)


# ── Idempotencia del alta manual de plan (ACID) ───────────────────────────────
# `POST /suscripciones` es el alta MANUAL del admin (ajuste/venta en el mesón).
# Un doble clic, dos pestañas o un reintento del móvil creaban DOS suscripciones
# y DOS ingresos en `transacciones_financieras`: el box quedaba con el doble de
# plata en caja y el alumno con el doble de créditos. La ventana es corta a
# propósito: un admin SÍ puede necesitar vender el mismo plan dos veces al mismo
# alumno (renovación) — sólo bloquea el duplicado inmediato, el que produce un
# reintento. Mismo plan + mismo alumno + misma ventana = un solo alta.
VENTANA_IDEMPOTENCIA = timedelta(minutes=10)


# ── Cobro automático VIVO: el alta manual choca con Mercado Pago (hallazgo #22) ─
# Si el alumno tiene una suscripción vinculada a un `preapproval` de MP
# (`mp_preapproval_id`) que todavía NO está cerrada, un alta manual le deja DOS
# fuentes de plan: el cargo mensual de MP sigue cobrando y el admin, además, le
# carga un plan a mano. El resultado es un cobro que el alumno no esperaba (o un
# acceso que no corresponde a lo que paga). Esos estados son los que
# "cierran" el cobro automático (una `anulada` nunca queda con preapproval vivo,
# pero se lista igual que `rechazado`); en cualquier otro (`pendiente`, `activo`)
# el alta manual se rechaza con 409 y un mensaje que dice qué hacer.
ESTADOS_RECURRENTE_CERRADO = (
    EstadoSuscripcion.vencido.value,
    EstadoSuscripcion.inactiva.value,
    EstadoSuscripcion.rechazado.value,
    EstadoSuscripcion.anulada.value,
)
MENSAJE_RECURRENTE_VIVO = (
    "Este alumno tiene un cobro automático de Mercado Pago vivo "
    "(suscripción #{suscripcion_id}, estado '{estado}'): el alta manual le "
    "dejaría dos cobros por el mismo plan. Cancela primero el cobro recurrente "
    "y vuelve a intentarlo."
)


def _cobro_recurrente_vivo(db: Session, tenant_id: int, usuario_id: int):
    """La suscripción del alumno con cobro automático de MP todavía VIVA.

    `None` = el alumno no tiene ningún `preapproval` abierto (nunca se suscribió,
    o su suscripción recurrente ya está `vencido`/`inactiva`/`rechazado`), así que
    el alta manual no puede chocar con Mercado Pago.

    Mira SÓLO las filas con `mp_preapproval_id` (las únicas que MP puede cobrar) y
    las del MISMO box: una suscripción recurrente de otro tenant no bloquea nada.
    """
    return (db.query(Suscripcion)
            .filter(Suscripcion.tenant_id == tenant_id,
                    Suscripcion.usuario_id == usuario_id,
                    Suscripcion.mp_preapproval_id.isnot(None),
                    Suscripcion.estado.notin_(ESTADOS_RECURRENTE_CERRADO))
            .order_by(Suscripcion.id.desc())
            .first())



class SuscripcionCreate(BaseModel):
    tenant_id: int
    usuario_id: int
    plan_id: int
    # Tipado con el ENUM (no `str`): un label inválido da 422 en el borde, en vez
    # de llegar a la BD y explotar con un 500. Los strings válidos ("activo", ...)
    # se coercionan al miembro del enum.
    estado: EstadoSuscripcion = EstadoSuscripcion.activo
    creditos_totales: Optional[int] = None
    creditos_disponibles: Optional[int] = None
    fecha_inicio: Optional[str] = None
    # OPCIONAL desde 2026-10-06: si no viene, se calcula `inicio + plan.duracion_dias`
    # (días de Chile) con la MISMA función que la aprobación de una solicitud
    # (`fin_de_plan_chile`). Antes era obligatoria.
    fecha_expiracion: Optional[str] = None


class SuscripcionUpdate(BaseModel):
    """Edición manual de una suscripción (sólo admin).

    Todos los campos son OPCIONALES: se actualiza únicamente lo que venga en el
    body (`model_dump(exclude_unset=True)` distingue "no vino" de "vino en null").
    `fecha_inicio` y `fecha_expiracion` viajan como ISO: si es una fecha sin hora
    ('YYYY-MM-DD') se interpreta como el DÍA chileno y se guarda en el borde
    chileno de ese día (inicio 00:00 horas para el inicio, 23:59:59 para el
    vencimiento, la misma regla de `fin_de_plan_chile`).
    """
    plan_id: Optional[int] = None
    fecha_inicio: Optional[str] = None
    fecha_expiracion: Optional[str] = None
    creditos_totales: Optional[int] = None
    creditos_disponibles: Optional[int] = None
    # "Clases extra por mes" (migración 112): 0..20, sólo planes con cupo. Al
    # subir el extra se suma la diferencia a `creditos_disponibles`; al bajarlo
    # no se le quita nada al ciclo actual (sólo aplica en la próxima recarga).
    clases_extra_mes: Optional[int] = None


def _periodo_extendido(plan) -> Optional[int]:
    """Meses del periodo si el plan es EXTENDIDO (3, 6 o 12); `None` si no.

    Sólo esos tres periodos recargan ciclos: un plan mensual (`periodo_meses`
    NULL) no programa recargas. Un valor raro se trata como plan normal.
    """
    periodo = getattr(plan, "periodo_meses", None)
    if periodo is None:
        return None
    try:
        periodo = int(periodo)
    except (TypeError, ValueError):
        return None
    return periodo if periodo in PERIODOS_EXTENDIDOS else None


def _plan_base_ilimitado(db: Session, plan) -> bool:
    """¿El plan base de este extendido es ILIMITADO? (sin recargas programadas).

    Un extendido hereda la marca de su plan base (`plan_referencia_id`); un plan
    especial de migración (sin base) se mira a sí mismo. Ilimitado = `es_ilimitado`
    o `creditos` NULL, la MISMA regla de `plan_es_ilimitado`: no hay cupo que
    recargar cada 30 días.
    """
    base = plan
    base_id = getattr(plan, "plan_referencia_id", None)
    if base_id is not None:
        base = db.query(Plan).filter(Plan.id == base_id).first() or plan
    return plan_es_ilimitado(base)


@router.post("/suscripciones", status_code=201)
@limiter.limit(LIMIT_CRITICO)
def crear_suscripcion(
    request: Request,
    data: SuscripcionCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    # 🔒 SEGURIDAD: tenant_id SIEMPRE del token JWT (el body se ignora).
    data.tenant_id = current_user["tenant_id"]

    # ── Cobro automático VIVO (hallazgo #22) ──
    # Un alta manual sobre un alumno que tiene un `preapproval` de MP abierto deja
    # DOS cobros por el mismo plan (MP sigue cobrando todos los meses). Se corta
    # ANTES de tocar la base: nada se crea y el admin recibe un 409 con el paso
    # que falta (cancelar el cobro recurrente).
    recurrente = _cobro_recurrente_vivo(db, data.tenant_id, data.usuario_id)
    if recurrente is not None:
        raise HTTPException(
            status_code=409,
            detail=MENSAJE_RECURRENTE_VIVO.format(
                suscripcion_id=recurrente.id,
                estado=getattr(recurrente.estado, "value", recurrente.estado)),
        )

    # ── Idempotencia (ACID): mismo alumno + mismo plan dentro de la ventana ──
    # El `FOR UPDATE` sobre la fila del ALUMNO serializa dos altas simultáneas
    # del MISMO alumno: el segundo request espera y, al entrar, ve la
    # suscripción que el primero acaba de commitear. Sin el lock, los dos
    # SELECT verían "no hay ninguna" y las dos altas pasarían (doble crédito,
    # doble ingreso en caja).
    db.query(Usuario).filter(
        Usuario.id == data.usuario_id,
        Usuario.tenant_id == data.tenant_id,
    ).with_for_update().first()

    gemela = db.query(Suscripcion).filter(
        Suscripcion.tenant_id == data.tenant_id,
        Suscripcion.usuario_id == data.usuario_id,
        Suscripcion.plan_id == data.plan_id,
        Suscripcion.created_at >= datetime.now(timezone.utc) - VENTANA_IDEMPOTENCIA,
    ).order_by(Suscripcion.id.desc()).first()

    if gemela is not None:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=(f"Ya existe una suscripción de este plan para este alumno "
                    f"(#{gemela.id}) creada hace menos de "
                    f"{int(VENTANA_IDEMPOTENCIA.total_seconds() // 60)} minutos. "
                    "Si de verdad necesitas otra alta, espera unos minutos."),
        )

    # ── Inicio: el body puede traerlo; si no, ahora (UTC, como antes). ──
    if data.fecha_inicio:
        try:
            inicio_dt = datetime.fromisoformat(
                data.fecha_inicio.replace('Z', '+00:00'))
        except Exception:
            raise HTTPException(
                status_code=400, detail="Formato de fecha_inicio inválido.")
    else:
        inicio_dt = datetime.now(timezone.utc)

    plan = db.query(Plan).filter(Plan.id == data.plan_id).first()
    if not plan:
        raise HTTPException(status_code=404, detail="Plan no encontrado")

    # ── Datos iniciales desde el plan: UNA regla compartida (`datos_suscripcion_plan`).
    # Plan normal -> se respeta el body (comportamiento de siempre). Plan extendido
    # -> si el body no trae créditos/vencimiento, salen del helper (clases por
    # ciclo, vencimiento a periodo_meses*30 días, recarga a los 30 días).
    datos_plan = datos_suscripcion_plan(plan, inicio_dt)
    es_extendido = getattr(plan, "periodo_meses", None) is not None
    if es_extendido:
        creditos_totales = (data.creditos_totales
                            if data.creditos_totales is not None
                            else datos_plan["creditos_totales"])
        creditos_disponibles = (data.creditos_disponibles
                                if data.creditos_disponibles is not None
                                else (creditos_totales
                                      if data.creditos_totales is not None
                                      else datos_plan["creditos_disponibles"]))
    else:
        creditos_totales = data.creditos_totales
        creditos_disponibles = data.creditos_disponibles

    # ── Vencimiento: si viene en el body se respeta; si no, ÚNICA regla
    # `inicio + plan.duracion_dias` (días de Chile), la MISMA que `aprobar_solicitud`. ──
    if data.fecha_expiracion:
        try:
            fecha_exp = datetime.fromisoformat(
                data.fecha_expiracion.replace('Z', '+00:00'))
        except Exception:
            raise HTTPException(
                status_code=400, detail="Formato de fecha_expiracion inválido.")
    else:
        fecha_exp = datos_plan["fecha_expiracion"]

    db_sus = Suscripcion(
        tenant_id=data.tenant_id,
        usuario_id=data.usuario_id,
        plan_id=data.plan_id,
        estado=data.estado,
        creditos_totales=creditos_totales,
        creditos_disponibles=creditos_disponibles,
        fecha_inicio=inicio_dt,
        fecha_expiracion=fecha_exp,
        proxima_recarga=(datos_plan["proxima_recarga"] if es_extendido else None),
        recargas_pendientes=(datos_plan["recargas_pendientes"] if es_extendido else None),
    )
    # El alta del mesón cobra el precio de lista (o el final con descuento de
    # referido, que se conoce tras `confirmar_compra`). Se guarda el valor real
    # en la suscripción para que el MRR no use la lista si se cobró distinto.
    db.add(db_sus)

    # ── Fase 3b: la compra queda CONFIRMADA con esta suscripción ──
    # `flush()` asigna el id sin commitear; `confirmar_compra` convierte el
    # referido del invitado / consume el crédito del invitador y devuelve el
    # precio que se debe cobrar. Suscripción, premio e ingreso van en la MISMA
    # transacción: no puede quedar una compra sin su descuento.
    db.flush()
    descuento_referido = referidos_service.confirmar_compra(
        db,
        tenant_id=data.tenant_id,
        usuario_id=data.usuario_id,
        precio_lista_clp=int(plan.precio_clp or 0),
        suscripcion_id=db_sus.id,
    )
    if descuento_referido is not None:
        db_sus.precio_pagado_clp = int(descuento_referido["precio_final_clp"])

    db.commit()
    db.refresh(db_sus)

    # ── FIX P3b (consistencia con aprobar_solicitud): al crear una membresía
    # paga, expirar la suscripción "Prueba" activa del alumno (estado='vencido')
    # para que el gate de modo prueba se desbloquee (es_usuario_prueba → False).
    # Mismo criterio que solicitudes_planes (FIX 3). No aplica si el plan nuevo
    # es "Prueba". Nunca debe impedir la creación si falla.
    try:
        # `Plan` está importado a nivel de módulo. Un import local acá volvía
        # `Plan` una variable local de TODA la función y el primer uso
        # (línea del plan principal) explotaba con UnboundLocalError.
        plan_nuevo = db.query(Plan).filter(Plan.id == data.plan_id).first()
        if plan_nuevo and not es_plan_prueba(plan_nuevo.nombre):
            sus_prueba = db.query(Suscripcion).join(
                Plan, Suscripcion.plan_id == Plan.id
            ).filter(
                Suscripcion.usuario_id == data.usuario_id,
                Suscripcion.estado == "activo",
                plan_es_prueba(Plan.nombre),
            ).all()
            for sp in sus_prueba:
                sp.estado = "vencido"
            db.commit()
    except Exception as e:
        import logging
        logging.getLogger("uvicorn").warning(f"No se pudo expirar suscripcion Prueba: {e}")

    # ── Auditoría interna: alta de suscripción (ajuste de tokens) ──
    registrar_auditoria(
        db,
        tenant_id=current_user["tenant_id"],
        usuario_id=current_user["usuario_id"],
        accion="CREATE",
        entidad="suscripcion",
        entidad_id=db_sus.id,
        detalle={
            "usuario_id": data.usuario_id,
            "plan_id": data.plan_id,
            "estado": data.estado,
            "creditos_totales": creditos_totales,
            "creditos_disponibles": creditos_disponibles,
            "proxima_recarga": (db_sus.proxima_recarga.isoformat()
                                if db_sus.proxima_recarga else None),
            "recargas_pendientes": db_sus.recargas_pendientes,
            # Fase 3b: el descuento que se aplicó a ESTA compra (0 = sin premio).
            "descuento_referido_clp": (descuento_referido["descuento_clp"]
                                       if descuento_referido is not None else 0),
        },
    )

    # Auto-insertar ingreso en transacciones_financieras
    try:
        plan = db.query(Plan).filter(Plan.id == data.plan_id).first()
        if plan and plan.precio_clp > 0:
            # Fase 3b: se registra el precio FINAL (con descuento de referido),
            # no el de lista: el ingreso tiene que ser lo que realmente se cobró.
            monto_facturado = (descuento_referido["precio_final_clp"]
                               if descuento_referido is not None
                               else plan.precio_clp)
            alumno_tx = db.query(Usuario).filter(Usuario.id == data.usuario_id).first()
            nombre_alumno_tx = alumno_tx.nombre if alumno_tx else f"usuario #{data.usuario_id}"
            tx = TransaccionFinanciera(
                tenant_id=data.tenant_id,
                tipo='ingreso',
                categoria='membresia',
                monto=monto_facturado,
                descripcion=f"Suscripcion plan {plan.nombre} ({nombre_alumno_tx})",
                referencia_tipo='suscripcion',
                referencia_id=db_sus.id,
                fecha=hoy_santiago(),
            )
            db.add(tx)
            db.commit()
    except Exception as e:
        # No debe impedir la creacion de la suscripcion si falla la transaccion
        import logging
        logging.getLogger("uvicorn").warning(
            f"No se pudo registrar transaccion financiera: {e}")

    # ── La membresía cambió el plan vigente y/o los créditos del alumno: se ENCOLA su recálculo
    # de churn (segundo plano, sin bloquear): la próxima lectura del panel ya trae el snapshot
    # fresco (motivo/recomendación/renovación de HOY). Mismo enganche que aprobar una solicitud.
    churn_service.programar_recalculo(background_tasks, data.tenant_id, data.usuario_id)

    return db_sus


def _historial_suscripciones(db: Session, tenant_id: int, usuario_id: int):
    """Todas las suscripciones del alumno (para reglas de historial/inicio).

    Los dobles mínimos de tests sin `.all()` caen a `.first()`; la lógica real
    siempre usa `.all()`.
    """
    consulta = db.query(Suscripcion).filter(
        Suscripcion.tenant_id == tenant_id,
        Suscripcion.usuario_id == usuario_id,
    )
    try:
        return consulta.all()
    except AttributeError:
        una = consulta.first()
        return [una] if una is not None else []


class CargarPlanExistenteIn(BaseModel):
    """"Cargar plan existente": alta manual de un plan que el alumno YA tenia en
    BoxMagic (la plata ya se cobro alla). NO registra ningun cobro ni ingreso.

    `nota` es texto libre corto (max 200, validado en el borde -> 422). `clases_restantes`
    es obligatorio SOLO en los planes con creditos (el endpoint lo valida contra
    `plan.creditos`, porque depende del plan). `fecha_vencimiento` viaja como
    'YYYY-MM-DD' (el dia chileno de vencimiento).
    """
    usuario_id: int
    plan_id: int
    clases_restantes: Optional[int] = None
    fecha_vencimiento: str
    nota: Optional[str] = Field(default=None, max_length=200)
    avisar_por_correo: bool = False


@router.post("/suscripciones/cargar-existente", status_code=201)
@limiter.limit(LIMIT_CRITICO)
def cargar_plan_existente(
    request: Request,
    data: CargarPlanExistenteIn,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Carga a mano el plan que el alumno ya tenia en el sistema antiguo (BoxMagic).

    Activa la suscripcion SIN registrar NINGUN cobro: no crea `TransaccionFinanciera`,
    ni `Pago`, ni solicitud de plan, ni toca Mercado Pago. El dinero ya se cobro en el
    sistema viejo; aca solo se le devuelve el acceso al alumno en la app nueva.

    Reutiliza la MISMA nocion de "plan vigente" que `POST /reservas` / `GET /me/acceso`
    (`da_acceso_hoy`) y el MISMO guard de cobro recurrente vivo que `crear_suscripcion`.
    La doble carga (doble clic / carrera) se corta con un `FOR UPDATE` sobre la fila del
    alumno + la consulta de "ya tiene plan vigente": la segunda llamada ve la
    suscripcion que la primera acaba de commitear y responde 409 sin crear otra.

    Respuesta: id de la suscripcion, plan, creditos_totales, creditos_disponibles,
    fecha_expiracion y si se envio el correo (best-effort).
    """
    # 🔒 SEGURIDAD: tenant y actor SIEMPRE del JWT (el body no los manda).
    tenant_id = current_user["tenant_id"]
    actor_id = current_user["usuario_id"]

    # ── Plan: del box del token y ACTIVO (404 si no; sin revelar que existe en otro box) ──
    plan = db.query(Plan).filter(
        Plan.id == data.plan_id,
        Plan.tenant_id == tenant_id,
        Plan.activo.is_(True),
    ).first()
    if plan is None:
        raise HTTPException(status_code=404, detail="Plan no encontrado")

    # ── Alumno: del box del token y con rol alumno (404 si no) ──
    alumno = db.query(Usuario).filter(
        Usuario.id == data.usuario_id,
        Usuario.tenant_id == tenant_id,
        Usuario.rol == RolUsuario.alumno,
    ).first()
    if alumno is None:
        raise HTTPException(status_code=404, detail="Alumno no encontrado")

    # ── Fecha de vencimiento: 'YYYY-MM-DD', FUTURA en el dia de Chile ──
    try:
        venc = date.fromisoformat(str(data.fecha_vencimiento))
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=422,
            detail="La fecha de vencimiento debe tener el formato AAAA-MM-DD.")
    if venc <= hoy_santiago():
        raise HTTPException(
            status_code=422,
            detail="La fecha de vencimiento debe ser posterior a hoy.")

    # ── Créditos: dependen del plan (con créditos vs ilimitado) ──
    if plan.es_ilimitado or plan.creditos is None:
        creditos_totales = None
        creditos_disponibles = None
    else:
        total = int(plan.creditos)
        if data.clases_restantes is None:
            raise HTTPException(
                status_code=422,
                detail="Debes indicar cuántas clases le quedan al alumno.")
        try:
            clases = int(data.clases_restantes)
        except (ValueError, TypeError):
            raise HTTPException(
                status_code=422,
                detail="Las clases restantes deben ser un número entero.")
        if clases < 1 or clases > total:
            raise HTTPException(
                status_code=422,
                detail=f"Las clases restantes deben estar entre 1 y {total}.")
        creditos_totales = total
        creditos_disponibles = clases

    # ── Doble carga (ACID): se serializa por la fila del ALUMNO ──
    # El segundo request espera el commit del primero y, al entrar, ve la
    # suscripción recién creada en las consultas de abajo (=> 409, sin duplicar).
    db.query(Usuario).filter(
        Usuario.id == data.usuario_id,
        Usuario.tenant_id == tenant_id,
    ).with_for_update().first()

    # ── Cobro recurrente de MP VIVO: mismo guard que `crear_suscripcion` ──
    recurrente = _cobro_recurrente_vivo(db, tenant_id, data.usuario_id)
    if recurrente is not None:
        raise HTTPException(
            status_code=409,
            detail=MENSAJE_RECURRENTE_VIVO.format(
                suscripcion_id=recurrente.id,
                estado=getattr(recurrente.estado, "value", recurrente.estado)),
        )

    # ── Opciones SIN cobro: solo si el alumno NUNCA tuvo una suscripción real ──
    # Misma regla que el chip "Vencidos": pendiente y rechazado no cuentan.
    historial = _historial_suscripciones(db, tenant_id, data.usuario_id)
    # Los planes con disciplina (migración 103) se pueden cargar sin cobro
    # aunque el alumno ya tenga un plan de OTRA disciplina (p. ej. CrossFit +
    # Musculación). El resto mantiene la regla de traspaso BoxMagic.
    es_plan_disciplina = getattr(plan, "disciplina_id", None) is not None
    if carga_cobro.tuvo_suscripcion_real(historial) and not es_plan_disciplina:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=("Este alumno ya tuvo una suscripción: usa la opción "
                    "\"Cargar plan con cobro\" o edita su plan vigente."),
        )

    hoy = hoy_santiago()
    futuras = carga_cobro.suscripciones_futuras(historial, hoy)
    if futuras:
        db.rollback()
        futura = futuras[0]
        raise HTTPException(
            status_code=409,
            detail=("Este alumno ya tiene una suscripción futura "
                    f"(empieza el {futura.fecha_inicio.strftime('%d-%m-%Y')}). "
                    "No se apilan dos planes futuros."),
        )

    inicio_calculado = None
    if es_plan_disciplina:
        # Regla de inicio por disciplina: si no tiene un plan vigente de la
        # MISMA disciplina empieza hoy aunque tenga CrossFit; si ya tiene uno
        # de la misma disciplina, empieza el día siguiente a su vencimiento.
        plan_ids = {
            s.plan_id for s in historial
            if getattr(s, "plan_id", None) is not None
        }
        planes_hist = []
        if plan_ids:
            planes_hist = db.query(Plan).filter(
                Plan.id.in_(plan_ids)).all() or []
        disciplinas_por_plan = {
            p.id: getattr(p, "disciplina_id", None) for p in planes_hist
        }
        disciplinas_por_plan[plan.id] = plan.disciplina_id
        inicio_calculado = carga_cobro.calcular_inicio_plan(
            historial, hoy,
            disciplina_plan=plan.disciplina_id,
            disciplina_por_suscripcion=disciplinas_por_plan,
        )
        if venc < inicio_calculado["fecha_inicio"]:
            raise HTTPException(
                status_code=422,
                detail=("La fecha de vencimiento debe ser igual o posterior al "
                        "inicio del plan "
                        f"({inicio_calculado['fecha_inicio'].strftime('%d-%m-%Y')})."),
            )
    else:
        # ── El alumno NO debe tener ya un plan VIGENTE (misma regla que reservas/acceso) ──
        vigente = db.query(Suscripcion).filter(
            Suscripcion.tenant_id == tenant_id,
            Suscripcion.usuario_id == data.usuario_id,
            da_acceso_hoy(Suscripcion.estado, Suscripcion.fecha_expiracion),
        ).first()
        if vigente is not None:
            db.rollback()
            raise HTTPException(
                status_code=409,
                detail=(f"Este alumno ya tiene un plan vigente (suscripción #{vigente.id}). "
                        "Edítalo desde la ficha en lugar de cargar uno nuevo."),
            )
    # ── Alta: suscripción ACTIVA, SIN cobro. Vence a las 23:59:59 del día chileno. ──
    fecha_inicio_sus = (
        inicio_del_dia_chile(inicio_calculado["fecha_inicio"])
        if inicio_calculado is not None else datetime.now(timezone.utc)
    )
    # Plan extendido (p. ej. si se invoca el endpoint con uno): la recarga sale
    # de la MISMA regla compartida. Un extendido ilimitado queda sin recarga.
    es_extendido = getattr(plan, "periodo_meses", None) is not None
    datos_plan = datos_suscripcion_plan(plan, fecha_inicio_sus) if es_extendido else None
    db_sus = Suscripcion(
        tenant_id=tenant_id,
        usuario_id=data.usuario_id,
        plan_id=plan.id,
        estado=EstadoSuscripcion.activo,
        creditos_totales=creditos_totales,
        creditos_disponibles=creditos_disponibles,
        fecha_inicio=fecha_inicio_sus,
        fecha_expiracion=fin_del_dia_chile(venc),
        proxima_recarga=(datos_plan["proxima_recarga"] if es_extendido else None),
        recargas_pendientes=(datos_plan["recargas_pendientes"] if es_extendido else None),
    )
    db.add(db_sus)
    db.flush()
    db.commit()
    db.refresh(db_sus)

    # ── Auditoría: ÚNICA trazabilidad del origen (no hay columna nueva) ──
    registrar_auditoria(
        db,
        tenant_id=tenant_id,
        usuario_id=actor_id,
        accion="CREATE",
        entidad="suscripcion",
        entidad_id=db_sus.id,
        detalle={
            "accion": "cargar_plan_existente",
            "origen": "traspaso_boxmagic",
            "usuario_id": data.usuario_id,
            "plan_id": plan.id,
            "plan_nombre": plan.nombre,
            "creditos_totales": creditos_totales,
            "creditos_disponibles": creditos_disponibles,
            "fecha_inicio": (db_sus.fecha_inicio.isoformat()
                             if db_sus.fecha_inicio else None),
            "fecha_expiracion": (db_sus.fecha_expiracion.isoformat()
                                 if db_sus.fecha_expiracion else None),
            "nota": data.nota,
        },
    )

    # ── Correo OPCIONAL (best-effort: un fallo NO rompe la carga) ──
    correo_enviado = False
    if data.avisar_por_correo and (alumno.correo or "").strip():
        clases_email = None if creditos_totales is None else creditos_disponibles
        try:
            correo_enviado = bool(email_service.enviar_email_plan_cargado(
                nombre=alumno.nombre,
                correo=alumno.correo,
                plan=plan.nombre,
                clases=clases_email,
                fecha=db_sus.fecha_expiracion,
                alumno_id=alumno.id,
                tenant_id=tenant_id,
            ))
        except Exception as error:  # noqa: BLE001 — el correo nunca tumba la carga
            logger.warning(
                "No se pudo enviar el correo de plan cargado (suscripción %s): %s",
                db_sus.id, error)
            correo_enviado = False

    return {
        "id": db_sus.id,
        "plan_id": plan.id,
        "plan": plan.nombre,
        "creditos_totales": creditos_totales,
        "creditos_disponibles": creditos_disponibles,
        "fecha_inicio": (db_sus.fecha_inicio.isoformat()
                         if db_sus.fecha_inicio else None),
        "fecha_expiracion": (db_sus.fecha_expiracion.isoformat()
                             if db_sus.fecha_expiracion else None),
        "motivo_inicio": ("al_vencer_plan_actual"
                          if inicio_calculado and inicio_calculado["vigente_hasta"]
                          else "hoy"),
        "correo_enviado": correo_enviado,
    }

class CargarPlanExtendidoIn(BaseModel):
    """Body del POST /suscripciones/cargar-extendido (carga manual, sin cobro).

    Dos formas:
      * Plan base normal: `plan_base_id` + periodo (3, 6 o 12 meses) + fecha de
        término. El ciclo se carga completo (clases por mes del plan base).
      * Plan ESPECIAL de migración (sin precio, oculto): sin `plan_base_id`;
        se manda `clases_por_ciclo` (entero 1..30) o `es_ilimitado=true` (Full).
    """
    usuario_id: int
    plan_base_id: Optional[int] = None
    clases_por_ciclo: Optional[int] = None
    es_ilimitado: bool = False
    periodo_meses: int
    fecha_termino: str


@router.post("/suscripciones/cargar-extendido", status_code=201)
@limiter.limit(LIMIT_CRITICO)
def cargar_plan_extendido(
    request: Request,
    data: CargarPlanExtendidoIn,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Carga manual de un plan EXTENDIDO a un alumno migrado (sin cobro).

    Usa el plan extendido del box para (plan base + periodo) o lo crea OCULTO
    (`activo=false`, precio provisorio = precio del base * periodo). Los ciclos se
    cuentan hacia ATRÁS desde `fecha_termino` en bloques de 30 días; la
    suscripción nace ACTIVA con el ciclo completo de clases y la recarga
    automática programada. Plan + suscripción + auditoría van en UNA transacción:
    si algo falla no queda nada a medias. No registra pago ni toca Mercado Pago.
    """
    # 🔒 SEGURIDAD: tenant y actor SIEMPRE del JWT (el body no los manda).
    tenant_id = current_user["tenant_id"]
    actor_id = current_user["usuario_id"]

    # ── Fecha de término: 'YYYY-MM-DD' ──
    try:
        fecha_termino = date.fromisoformat(str(data.fecha_termino))
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=422,
            detail="La fecha de término debe tener el formato AAAA-MM-DD.")

    # ── Alumno: del box del token y con rol alumno (404 si no) ──
    alumno = db.query(Usuario).filter(
        Usuario.id == data.usuario_id,
        Usuario.tenant_id == tenant_id,
        Usuario.rol == RolUsuario.alumno,
    ).first()
    if alumno is None:
        raise HTTPException(status_code=404, detail="Alumno no encontrado")

    # ── Plan: normal (base del box) o ESPECIAL de migración (sin base) ──
    es_especial = data.plan_base_id is None
    base = None
    if es_especial:
        # Especial: no exige plan base activo/comercial/con precio. Valida
        # clases 1..30 o Full y el periodo antes de tocar la suscripción.
        try:
            planes_ext_service.validar_especial_migracion(
                data.clases_por_ciclo, data.periodo_meses, data.es_ilimitado)
        except planes_ext_service.ErrorPlanExtendido as error:
            raise HTTPException(status_code=error.status_code, detail=error.detail)
    else:
        if data.clases_por_ciclo is not None or data.es_ilimitado:
            raise HTTPException(
                status_code=400,
                detail="No combines un plan base con un plan especial de migración.")
        base = db.query(Plan).filter(
            Plan.id == data.plan_base_id,
            Plan.tenant_id == tenant_id,
        ).first()
        try:
            planes_ext_service.validar_base_para_extendido(base)
        except planes_ext_service.ErrorPlanExtendido as error:
            raise HTTPException(status_code=error.status_code, detail=error.detail)

    # ── Ciclos: límites hacia atrás desde la fecha de término ──
    # Full (especial ilimitado) o un plan base ILIMITADO (Full, Musculación/Open
    # Box ilimitados): mismas fechas, pero SIN recargas programadas.
    especial_ilimitado = bool(es_especial and data.es_ilimitado)
    base_ilimitada = bool(base is not None and (
        getattr(base, "es_ilimitado", False)
        or getattr(base, "creditos", None) is None))
    sin_recargas = especial_ilimitado or base_ilimitada
    try:
        calculo = calcular_carga_manual_extendida(
            data.periodo_meses, fecha_termino, hoy_santiago(),
            sin_recargas=sin_recargas)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))

    # ── Doble carga (ACID): se serializa por la fila del ALUMNO ──
    db.query(Usuario).filter(
        Usuario.id == data.usuario_id,
        Usuario.tenant_id == tenant_id,
    ).with_for_update().first()

    # ── Cobro recurrente de MP VIVO: mismo guard que cargar_plan_existente ──
    recurrente = _cobro_recurrente_vivo(db, tenant_id, data.usuario_id)
    if recurrente is not None:
        raise HTTPException(
            status_code=409,
            detail=MENSAJE_RECURRENTE_VIVO.format(
                suscripcion_id=recurrente.id,
                estado=getattr(recurrente.estado, "value", recurrente.estado)),
        )

    # ── Opciones SIN cobro: solo si el alumno NUNCA tuvo una suscripción real ──
    historial = _historial_suscripciones(db, tenant_id, data.usuario_id)
    if carga_cobro.tuvo_suscripcion_real(historial):
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=("Este alumno ya tuvo una suscripción: usa la opción "
                    "\"Cargar plan con cobro\" o edita su plan vigente."),
        )

    # ── El alumno NO debe tener ya un plan VIGENTE ──
    vigente = db.query(Suscripcion).filter(
        Suscripcion.tenant_id == tenant_id,
        Suscripcion.usuario_id == data.usuario_id,
        da_acceso_hoy(Suscripcion.estado, Suscripcion.fecha_expiracion),
    ).first()
    if vigente is not None:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=(f"Este alumno ya tiene un plan vigente (suscripción #{vigente.id}). "
                    "Edítalo desde la ficha en lugar de cargar uno nuevo."),
        )

    # ── Alta en UNA transacción: plan (o reutilizado) + suscripción + auditoría ──
    periodo = int(data.periodo_meses)
    fecha_expiracion = fin_del_dia_chile(fecha_termino)
    fecha_inicio = inicio_del_dia_chile(calculo["inicio_calculado"])
    try:
        plan_ext, base_usada, plan_creado = (
            planes_ext_service.resolver_plan_para_carga_extendida(
                db, tenant_id,
                plan_base_id=data.plan_base_id,
                clases_por_ciclo=(data.clases_por_ciclo if es_especial else None),
                periodo_meses=periodo,
                # Sólo el especial Full viaja como es_ilimitado; el base
                # ilimitado se hereda dentro del servicio (no es un especial).
                es_ilimitado=especial_ilimitado,
            )
        )
        # Créditos del ciclo: en Full (ilimitado) son NULL; en el resto, N.
        clases = creditos_de_plan(plan_ext)
        # `flush_o_4xx`: si el nombre/índice único choca, 409 sin dejar nada a medias.
        from app.utils.db_commit import flush_o_4xx
        flush_o_4xx(
            db,
            "No se pudo crear el plan extendido: revisa el plan base.",
            unico="Ya existe un plan con ese nombre en este box.",
            contexto="cargar_plan_extendido:plan",
        )
        db_sus = Suscripcion(
            tenant_id=tenant_id,
            usuario_id=data.usuario_id,
            plan_id=plan_ext.id,
            estado=EstadoSuscripcion.activo,
            creditos_totales=clases,
            creditos_disponibles=clases,
            fecha_inicio=fecha_inicio,
            fecha_expiracion=fecha_expiracion,
            proxima_recarga=calculo["proxima_recarga"],
            recargas_pendientes=calculo["recargas_pendientes"],
        )
        db.add(db_sus)
        flush_o_4xx(
            db,
            "No se pudo cargar el plan extendido: revisa los datos enviados.",
            unico="Ya existe una suscripción igual para este alumno.",
            contexto="cargar_plan_extendido:suscripcion",
        )
    except planes_ext_service.ErrorPlanExtendido as error:
        db.rollback()
        raise HTTPException(status_code=error.status_code, detail=error.detail)
    except HTTPException:
        raise
    except Exception:
        db.rollback()
        raise

    proxima_iso = (db_sus.proxima_recarga.isoformat()
                   if db_sus.proxima_recarga else None)
    fecha_exp_iso = db_sus.fecha_expiracion.isoformat()
    fecha_inicio_iso = db_sus.fecha_inicio.isoformat()

    # ── Auditoría: trazabilidad del origen (misma transacción del alta) ──
    registrar_auditoria(
        db,
        tenant_id=tenant_id,
        usuario_id=actor_id,
        accion="CREATE",
        entidad="suscripcion",
        entidad_id=db_sus.id,
        detalle={
            "accion": "cargar_plan_extendido",
            "origen": "traspaso_boxmagic",
            "usuario_id": data.usuario_id,
            "plan_id": plan_ext.id,
            "plan_nombre": plan_ext.nombre,
            # Se indica siempre si fue un plan especial de migración (sin base).
            "es_especial": bool(es_especial),
            "es_especial_ilimitado": bool(es_especial and data.es_ilimitado),
            "es_ilimitado": bool(plan_ext.es_ilimitado),
            "especial_clases_por_ciclo": (
                None if (not es_especial or data.es_ilimitado)
                else plan_ext.creditos),
            "plan_base_id": base_usada.id if base_usada else None,
            "plan_base_nombre": base_usada.nombre if base_usada else None,
            "periodo_meses": periodo,
            "fecha_termino": fecha_termino.isoformat(),
            "inicio_calculado": calculo["inicio_calculado"].isoformat(),
            "creditos_totales": clases,
            "creditos_disponibles": clases,
            "fecha_inicio": fecha_inicio_iso,
            "fecha_expiracion": fecha_exp_iso,
            "proxima_recarga": proxima_iso,
            "recargas_pendientes": db_sus.recargas_pendientes,
            "plan_creado": bool(plan_creado),
        },
    )
    # `registrar_auditoria` commitea si logró insertar; si la auditoría falló
    # (es secundaria), el alta sigue pendiente y se confirma acá. En ambos casos
    # plan + suscripción + auditoría quedan en la MISMA transacción.
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(db_sus)
    db.refresh(plan_ext)

    return {
        "id": db_sus.id,
        "plan_id": plan_ext.id,
        "plan": plan_ext.nombre,
        "plan_creado": bool(plan_creado),
        "plan_activo": bool(plan_ext.activo),
        "es_especial": bool(es_especial),
        "es_ilimitado": bool(plan_ext.es_ilimitado),
        "plan_base_id": base_usada.id if base_usada else None,
        "plan_base": base_usada.nombre if base_usada else None,
        "periodo_meses": periodo,
        "creditos_totales": db_sus.creditos_totales,
        "creditos_disponibles": db_sus.creditos_disponibles,
        "fecha_inicio": db_sus.fecha_inicio.isoformat(),
        "fecha_expiracion": (db_sus.fecha_expiracion.isoformat()
                             if db_sus.fecha_expiracion else None),
        "fecha_termino": fecha_termino.isoformat(),
        "inicio_calculado": calculo["inicio_calculado"].isoformat(),
        "proxima_recarga": (db_sus.proxima_recarga.isoformat()
                            if db_sus.proxima_recarga else None),
        "recargas_pendientes": db_sus.recargas_pendientes,
    }


class CargarPlanConCobroIn(BaseModel):
    """Body del POST /suscripciones/cargar-con-cobro (carga manual CON cobro).

    `valor_cobrado_clp` es lo que el admin recibio de verdad (0 = cortesia).
    `idempotencia` la genera el front por intento para que un doble clic o un
    reintento devuelva el mismo resultado en vez de duplicar plan y cobro.
    `fecha_pago` ("YYYY-MM-DD") es la fecha acordada del plan diferido: solo se
    usa con `medio_pago = paga_despues` (con otro medio se ignora).
    """
    usuario_id: int = Field(..., gt=0)
    plan_id: int = Field(..., gt=0)
    valor_cobrado_clp: int = Field(..., ge=0)
    medio_pago: str = Field(
        ..., pattern="^(transferencia|tarjeta|efectivo|otro|paga_despues)$")
    fecha_pago: Optional[str] = Field(None, max_length=10)
    nota: Optional[str] = Field(None, max_length=200)
    guardar_descuento: bool = False
    idempotencia: Optional[str] = Field(None, max_length=48)
    avisar_por_correo: bool = False


@router.post("/suscripciones/cargar-con-cobro", status_code=201)
@limiter.limit(LIMIT_CRITICO)
def cargar_plan_con_cobro_endpoint(
    request: Request,
    data: CargarPlanConCobroIn,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Carga un plan al alumno y registra el cobro real (solo admin del box).

    La logica vive en `services/carga_con_cobro.py`: inicio sin pisar el plan
    vigente, validacion del precio, suscripcion (normal/extendida/ilimitada),
    pago aprobado con origen manual_admin, transaccion de caja, cortesia sin
    pago, descuento por convenio opcional, auditoria e idempotencia.

    Con `medio_pago = paga_despues` (plan diferido): el plan se activa igual,
    pero NO se registra ingreso: nace la deuda (`pago_diferido_id` y
    `fecha_pago` en la respuesta) que el alumno paga despues.

    🔒 SEGURIDAD: tenant y actor salen SIEMPRE del JWT (el body no los manda).
    """
    try:
        return carga_cobro.cargar_plan_con_cobro(
            db,
            tenant_id=current_user["tenant_id"],
            actor_id=current_user["usuario_id"],
            alumno_id=data.usuario_id,
            plan_id=data.plan_id,
            valor_cobrado_clp=data.valor_cobrado_clp,
            medio_pago=data.medio_pago,
            fecha_pago=data.fecha_pago,
            nota=data.nota,
            guardar_descuento=data.guardar_descuento,
            idempotencia=data.idempotencia,
            avisar_por_correo=data.avisar_por_correo,
            background_tasks=background_tasks,
        )
    except carga_cobro.ErrorCargaConCobro as error:
        raise HTTPException(status_code=error.status_code, detail=error.detail)


@router.put("/suscripciones/{suscripcion_id}")
@limiter.limit(LIMIT_CRITICO)
def editar_suscripcion(
    suscripcion_id: int,
    request: Request,
    data: SuscripcionUpdate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Edita una suscripción YA existente: plan, inicio, vencimiento y créditos.

    Se actualiza SÓLO lo que viene en el body (todos los campos son opcionales).
    Reglas:

      * la suscripción tiene que ser del box del token (404 si no existe allá);
      * una suscripción ANULADA es definitiva: 409 (no se edita);
      * `mp_preapproval_id` no nulo = alta automática de Mercado Pago: 409, porque
        el webhook de MP volvería a escribir esos campos y la desincronizaría;
      * si viene `plan_id`, el plan tiene que existir en el MISMO box (404 si no);
      * `fecha_inicio` (nuevo) se guarda a las 00:00 del día chileno si viene sin
        hora, y el inicio no puede quedar después del vencimiento resultante (400);
      * el estado final de créditos tiene que ser coherente:
        `creditos_disponibles <= creditos_totales + clases_extra_mes` (salvo
        plan ilimitado);
      * `clases_extra_mes` (0..20) sólo existe en suscripciones con cupo (plan
        ilimitado o `creditos_totales` NULL: 400 si viene distinto de 0 y, si
        el plan resultante deja de tener cupo, se resetea a 0). Al SUBIR el
        extra de a a b se suma `b - a` a `creditos_disponibles` en esta misma
        transacción; al bajarlo o quitarlo NO se le quita nada al ciclo actual
        (sólo la próxima recarga deja de incluirlo);
      * si el plan resultante es EXTENDIDO (trimestral / semestral / anual) y
        cambió el plan o el vencimiento, se recalculan `proxima_recarga` y
        `recargas_pendientes` con `calcular_carga_manual_extendida` (la misma
        regla de la carga manual: la fecha no puede ser anterior a hoy ni
        superar `periodo_meses * 30` días → 400). Un plan normal queda sin
        recargas programadas (`None`).

    Queda registrado en `auditoria` con los campos que REALMENTE cambiaron
    (antes/después). Mismo shape de respuesta que `listar_suscripciones`.
    """
    # 🔒 SEGURIDAD: tenant_id SIEMPRE del token JWT (el body no lo trae).
    tenant_id = current_user["tenant_id"]

    # `FOR UPDATE`: dos ediciones simultáneas de la misma suscripción se
    # serializan (la segunda espera y ve los valores ya guardados).
    suscripcion = (
        db.query(Suscripcion)
        .filter(Suscripcion.id == suscripcion_id,
                Suscripcion.tenant_id == tenant_id)
        .with_for_update()
        .first()
    )
    if suscripcion is None:
        raise HTTPException(status_code=404, detail="Suscripción no encontrada")

    # Una anulada es DEFINITIVA: no se edita (para corregir, el admin carga el
    # plan de nuevo sin cobro con "cargar-existente").
    estado_actual = getattr(suscripcion.estado, "value", suscripcion.estado)
    if estado_actual == EstadoSuscripcion.anulada.value:
        raise HTTPException(
            status_code=409,
            detail="Este plan ya está anulado.",
        )

    if suscripcion.mp_preapproval_id is not None:
        raise HTTPException(
            status_code=409,
            detail=("Esta suscripción está vinculada a un pago automático de "
                    "Mercado Pago y no se puede editar manualmente."),
        )

    cambios = data.model_dump(exclude_unset=True)

    # ── Plan resultante: el nuevo (si viene) o el actual. Siempre del MISMO box. ──
    if "plan_id" in cambios:
        plan = db.query(Plan).filter(
            Plan.id == cambios["plan_id"],
            Plan.tenant_id == tenant_id,
        ).first()
        if plan is None:
            raise HTTPException(status_code=404, detail="Plan no encontrado")
    else:
        plan = db.query(Plan).filter(Plan.id == suscripcion.plan_id).first()

    # ── Vencimiento: fecha sola ('YYYY-MM-DD') = día chileno completo ──
    if "fecha_expiracion" in cambios:
        valor = cambios["fecha_expiracion"]
        if not valor:
            raise HTTPException(status_code=400,
                                detail="Formato de fecha_expiracion inválido.")
        try:
            fecha_exp = datetime.fromisoformat(str(valor).replace('Z', '+00:00'))
        except Exception:
            raise HTTPException(status_code=400,
                                detail="Formato de fecha_expiracion inválido.")
        if fecha_exp.tzinfo is None:
            # Sin zona: es un DÍA de Chile (lo que elige el admin en el date picker).
            # Se guarda a las 23:59:59 de ese día, como `fin_de_plan_chile`.
            fecha_exp = fin_del_dia_chile(fecha_exp.date())
        cambios["fecha_expiracion"] = fecha_exp

    # ── Inicio: fecha sola ('YYYY-MM-DD') = 00:00 del día chileno ──
    if "fecha_inicio" in cambios:
        valor = cambios["fecha_inicio"]
        if not valor:
            raise HTTPException(status_code=400,
                                detail="Formato de fecha_inicio inválido.")
        try:
            fecha_ini = datetime.fromisoformat(str(valor).replace('Z', '+00:00'))
        except Exception:
            raise HTTPException(status_code=400,
                                detail="Formato de fecha_inicio inválido.")
        if fecha_ini.tzinfo is None:
            # Sin zona: es un DÍA de Chile (lo que elige el admin en el date
            # picker). Se guarda a las 00:00 de ese día (arranque del día).
            fecha_ini = inicio_del_dia_chile(fecha_ini.date())
        cambios["fecha_inicio"] = fecha_ini

    # ── El inicio no puede quedar después del vencimiento resultante ──
    inicio_resultante = cambios.get("fecha_inicio", suscripcion.fecha_inicio)
    expiracion_resultante = cambios.get(
        "fecha_expiracion", suscripcion.fecha_expiracion)
    if (inicio_resultante is not None and expiracion_resultante is not None
            and inicio_resultante > expiracion_resultante):
        raise HTTPException(
            status_code=400,
            detail=("La fecha de inicio no puede ser posterior a la fecha de "
                    "vencimiento."),
        )

    # ── "Clases extra por mes": rango, sólo planes con cupo y delta inmediato ──
    extra_anterior = int(getattr(suscripcion, "clases_extra_mes", 0) or 0)
    totales = cambios.get("creditos_totales", suscripcion.creditos_totales)
    sin_cupo = ((plan is not None and plan_es_ilimitado(plan))
                or totales is None)
    if "clases_extra_mes" in cambios:
        try:
            extra_nuevo = validar_clases_extra_mes(cambios["clases_extra_mes"])
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error))
        if sin_cupo and extra_nuevo != 0:
            raise HTTPException(
                status_code=400,
                detail=("Las clases extra por mes solo aplican a planes con "
                        "cupo (no a planes ilimitados)."),
            )
        cambios["clases_extra_mes"] = extra_nuevo
    extra_resultante = cambios.get("clases_extra_mes", extra_anterior)
    if sin_cupo and extra_resultante != 0:
        # El plan resultante no tiene cupo: el extra no aplica y no se arrastra.
        cambios["clases_extra_mes"] = 0
        extra_resultante = 0
    if extra_resultante > extra_anterior:
        # Subir el extra de a a b suma (b - a) a los disponibles AHORA MISMO,
        # en la misma transacción y con la fila bloqueada (`FOR UPDATE`).
        disponibles_base = cambios.get(
            "creditos_disponibles", suscripcion.creditos_disponibles)
        if disponibles_base is not None:
            cambios["creditos_disponibles"] = aplicar_extra_a_disponibles(
                disponibles_base, extra_anterior, extra_resultante)

    # ── Coherencia de créditos sobre el estado FINAL (no sólo el campo que vino) ──
    # El tope es el cupo EFECTIVO: créditos del plan + clases extra por mes. Al
    # BAJAR/quitar el extra el alumno conserva las clases de su ciclo actual, así
    # que el tope sigue siendo el cupo que tenía hasta que llegue la próxima
    # recarga (ahí ya se carga sólo el cupo nuevo, más chico).
    disponibles = cambios.get("creditos_disponibles", suscripcion.creditos_disponibles)
    if not sin_cupo and disponibles is not None:
        cupo_max = cupo_efectivo_mes(totales, extra_resultante)
        if extra_resultante < extra_anterior:
            cupo_max = max(cupo_max,
                           cupo_efectivo_mes(totales, extra_anterior))
        if disponibles > cupo_max:
            raise HTTPException(
                status_code=400,
                detail=("Los créditos disponibles no pueden superar los créditos "
                        f"totales ({disponibles} > {cupo_max})."),
            )

    # ── Recarga de ciclos: manda el plan resultante y su vencimiento ──
    # Un plan EXTENDIDO (trimestral / semestral / anual) recarga cada 30 días y
    # los ciclos se cuentan HACIA ATRÁS desde el día chileno de vencimiento, con
    # la MISMA función de la carga manual (`calcular_carga_manual_extendida`):
    # ahí también se valida el rango de la fecha (ni anterior a hoy ni más allá
    # de `periodo_meses * 30` días → 400). Sólo se recalcula cuando cambió el
    # plan o el vencimiento; un resultado que NO es extendido queda sin recargas.
    # OJO: `fecha_inicio` NO entra en esta cuenta: los ciclos se calculan hacia
    # atrás desde el vencimiento, así que mover el inicio no cambia
    # `proxima_recarga` ni `recargas_pendientes` (sólo se valida inicio <=
    # vencimiento, arriba).
    plan_resultante = cambios.get("plan_id", suscripcion.plan_id)
    fecha_resultante = cambios.get("fecha_expiracion", suscripcion.fecha_expiracion)
    if (plan_resultante != suscripcion.plan_id
            or fecha_resultante != suscripcion.fecha_expiracion):
        periodo = _periodo_extendido(plan)
        if periodo is None:
            cambios["proxima_recarga"] = None
            cambios["recargas_pendientes"] = None
        else:
            try:
                calculo = calcular_carga_manual_extendida(
                    periodo,
                    fecha_chile(fecha_resultante),
                    hoy_santiago(),
                    sin_recargas=_plan_base_ilimitado(db, plan),
                )
            except ValueError as error:
                raise HTTPException(status_code=400, detail=str(error))
            cambios["proxima_recarga"] = calculo["proxima_recarga"]
            cambios["recargas_pendientes"] = calculo["recargas_pendientes"]

    # ── Aplicar SÓLO lo que cambia + auditoría antes/después ──
    cambios_reales = {}
    for campo, nuevo in cambios.items():
        anterior = getattr(suscripcion, campo)
        if anterior == nuevo:
            continue
        cambios_reales[campo] = {
            "antes": anterior.isoformat() if isinstance(anterior, datetime) else anterior,
            "despues": nuevo.isoformat() if isinstance(nuevo, datetime) else nuevo,
        }
        setattr(suscripcion, campo, nuevo)

    if not cambios_reales:
        # Nada cambió: se cierra la transacción (suelta el lock) y se devuelve igual.
        # `refresh` porque el commit expira los atributos y la respuesta los serializa.
        db.commit()
        db.refresh(suscripcion)
        return suscripcion

    detalle_auditoria = {
        "usuario_id": suscripcion.usuario_id,
        "cambios": cambios_reales,
    }
    if "clases_extra_mes" in cambios_reales:
        # Cambio del extra: quién (auditoria.usuario_id) y cuándo
        # (auditoria.fecha) ya los guarda la fila; el detalle deja el
        # antes/después y cuántas clases se sumaron de inmediato.
        extra_final = cambios_reales["clases_extra_mes"]["despues"]
        detalle_auditoria["clases_extra_mes_cambio"] = {
            "antes": extra_anterior,
            "despues": extra_final,
            "clases_sumadas": clases_extra_a_sumar(extra_anterior, extra_final),
        }
    registrar_auditoria(
        db,
        tenant_id=tenant_id,
        usuario_id=current_user["usuario_id"],
        accion="UPDATE",
        entidad="suscripcion",
        entidad_id=suscripcion.id,
        detalle=detalle_auditoria,
    )
    # `registrar_auditoria` commitea: suscripción y auditoría quedan juntas.
    db.refresh(suscripcion)

    # El plan vigente / los créditos / el vencimiento cambiaron: se ENCOLA el
    # recálculo de churn del alumno, igual que el alta (`crear_suscripcion`).
    churn_service.programar_recalculo(background_tasks, tenant_id,
                                      suscripcion.usuario_id)

    return suscripcion


@router.post("/suscripciones/{suscripcion_id}/cancelar-recurrente")
@limiter.limit(LIMIT_CRITICO)
def cancelar_pago_recurrente(
    suscripcion_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Cancela el **cobro automático** de la suscripción en Mercado Pago. Sólo eso.

    Lo que hace: `PUT /preapproval/{id}` con `status="cancelled"` en MP, para que la
    pasarela deje de cobrar el mes siguiente.

    Lo que NO hace (a propósito):
      * NO da de baja al alumno ni le toca el acceso: la suscripción del box queda
        igual y el alumno conserva el periodo que ya pagó;
      * NO cambia `suscripciones.estado`: la confirmación real llega por webhook
        (`services/suscripciones_mp.procesar_preapproval`), que es el ÚNICO que
        escribe el estado a partir de lo que dice MP. Escribirlo acá sería adivinar.

    Reglas:
      * 404 si la suscripción no existe o es de otro box (tenant del token);
      * 409 si no tiene `mp_preapproval_id` (no hay cobro automático que cancelar);
      * si MP falla (red/4xx/5xx o pasarela apagada) se responde 502/503 y la base
        queda SIN CAMBIOS — no se escribe nada antes de tener el OK de MP;
      * la auditoría es best-effort: si falla, la respuesta sigue siendo 200.
    """
    # 🔒 SEGURIDAD: tenant_id SIEMPRE del token JWT.
    tenant_id = current_user["tenant_id"]

    suscripcion = db.query(Suscripcion).filter(
        Suscripcion.id == suscripcion_id,
        Suscripcion.tenant_id == tenant_id,
    ).first()
    if suscripcion is None:
        raise HTTPException(status_code=404, detail="Suscripción no encontrada")

    preapproval_id = (suscripcion.mp_preapproval_id or "").strip()
    if not preapproval_id:
        raise HTTPException(
            status_code=409,
            detail=("Esta suscripción no tiene cobro automático de Mercado Pago: "
                    "no hay nada que cancelar."),
        )

    # ── MP PRIMERO: si no confirma, la base no se toca ──
    try:
        datos_mp = mp.cancelar_preapproval(preapproval_id)
    except mp.PagoOnlineNoDisponible:
        logger.warning(
            "MP no disponible al cancelar el cobro automático de la suscripción %s",
            suscripcion.id)
        raise HTTPException(
            status_code=503,
            detail=("Mercado Pago no está disponible ahora. El cobro automático NO "
                    "se canceló y la suscripción quedó sin cambios."),
        )
    except mp.ErrorMercadoPago as error:
        logger.warning(
            "MP: no se pudo cancelar el cobro automático de la suscripción %s: %s",
            suscripcion.id, error)
        raise HTTPException(
            status_code=502,
            detail=("Mercado Pago no confirmó la cancelación. El cobro automático "
                    "NO se canceló y la suscripción quedó sin cambios."),
        )

    # ── Auditoría (best-effort: NUNCA rompe la respuesta) ──
    try:
        registrar_auditoria(
            db,
            tenant_id=tenant_id,
            usuario_id=current_user["usuario_id"],
            accion="UPDATE",
            entidad="suscripcion",
            entidad_id=suscripcion.id,
            detalle={
                "accion": "cancelar_recurrente",
                "usuario_id": suscripcion.usuario_id,
                "mp_preapproval_id": preapproval_id,
                "mp_estado": (datos_mp or {}).get("status"),
                "nota": ("sólo se canceló el cobro automático; el alumno conserva "
                         "su acceso hasta el fin del periodo pagado"),
            },
        )
    except Exception as error:  # noqa: BLE001 — best-effort
        logger.warning(
            "No se pudo auditar la cancelación del cobro automático de la "
            "suscripción %s: %s", suscripcion.id, error)

    return {
        "ok": True,
        "mensaje": "Cobro automático cancelado en Mercado Pago",
        "suscripcion_id": suscripcion.id,
        "mp_preapproval_id": preapproval_id,
        "mp_estado": (datos_mp or {}).get("status"),
    }


# ── "Anular plan" desde la ficha del alumno (solo admin del box) ──────────────
class AnularSuscripcionIn(BaseModel):
    """Body de POST /suscripciones/{id}/anular.

    `motivo` es obligatorio y de lista cerrada (fuera de la lista = 422 en
    español). `motivo_texto` SOLO se exige con `otro` (el servicio lo valida:
    recortado y máximo 300 caracteres; con los otros motivos se ignora).
    """

    motivo: str
    motivo_texto: Optional[str] = None

    @field_validator("motivo")
    @classmethod
    def _motivo_valido(cls, valor):
        normalizado = str(valor or "").strip().lower()
        if normalizado not in anulacion_suscripcion.MOTIVOS_ANULACION:
            raise ValueError(
                "Motivo de anulación inválido: usa plan_equivocado, "
                "alumno_equivocado, fecha_equivocada u otro.")
        return normalizado


@router.get("/suscripciones/{suscripcion_id}/anulacion-previa")
def anulacion_previa(
    suscripcion_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Cuántas reservas futuras tiene el plan antes de anularlo.

    Respuesta: `{"reservas_futuras": N}`. 404 si la suscripción no es del box
    del token. El modal lo usa para el recuadro naranja de aviso.
    """
    # 🔒 SEGURIDAD: tenant_id SIEMPRE del token JWT.
    tenant_id = current_user["tenant_id"]
    try:
        return anulacion_suscripcion.previa(db, tenant_id, suscripcion_id)
    except anulacion_suscripcion.ErrorAnulacionSuscripcion as error:
        raise HTTPException(status_code=error.status_code, detail=error.detail)


@router.post("/suscripciones/{suscripcion_id}/anular")
@limiter.limit(LIMIT_CRITICO)
def anular_suscripcion(
    suscripcion_id: int,
    request: Request,
    data: AnularSuscripcionIn,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Anula un plan ACTIVO del alumno (definitivo; no toca el dinero).

    Reglas en `services/anulacion_suscripcion.py`: solo estado `activo`, 409 si
    tiene cobro automático de MP o si ya está anulada, motivo de lista fija,
    cancela las reservas futuras de ESE plan con `cancelada_por_anulacion` y NO
    modifica pagos, transacciones ni `precio_pagado_clp`. No avisa a la alumna.

    Respuesta: `{"suscripcion_id", "reservas_canceladas"}`.
    """
    # 🔒 SEGURIDAD: tenant y actor SIEMPRE del token JWT.
    tenant_id = current_user["tenant_id"]
    try:
        resultado = anulacion_suscripcion.anular(
            db, tenant_id, current_user["usuario_id"], suscripcion_id,
            data.motivo, data.motivo_texto)
    except anulacion_suscripcion.ErrorAnulacionSuscripcion as error:
        raise HTTPException(status_code=error.status_code, detail=error.detail)

    # El plan anulado deja de dar acceso: se encola el recálculo de churn del
    # alumno, igual que `editar_suscripcion`.
    dueno = db.query(Suscripcion.usuario_id).filter(
        Suscripcion.id == suscripcion_id,
        Suscripcion.tenant_id == tenant_id,
    ).first()
    churn_service.programar_recalculo(
        background_tasks, tenant_id,
        dueno.usuario_id if dueno is not None else None)
    return resultado


def _suscripcion_publica(suscripcion, *, alumno_nombre=None, alumno_correo=None,
                         plan_nombre=None, anulada_por_nombre=None,
                         origen=None, descuento=None) -> dict:
    """Una fila de `suscripciones` + el alumno y el plan (hallazgo #30).

    Se emiten TODAS las columnas del modelo (leídas de la tabla, así nunca se
    olvida una) para no romper a quien ya consume el listado, MÁS:

      * `alumno_nombre` / `alumno_correo`: el nombre y el correo del alumno,
      * `plan_nombre`: el nombre del plan,

    que antes el panel tenía que cruzar por su cuenta contra `GET /usuarios`
    (traía TODOS los alumnos del box para pintar una fila). `estado` sale como
    texto (`activo`, `pendiente`, ...), igual que antes.

    Además: `anulada_por_nombre` (el admin que anuló el plan, resuelto en UNA
    consulta en lote por `listar_suscripciones`; None si no está anulada o si el
    admin ya no existe). Las columnas de la anulación (`anulada_en`,
    `motivo_anulacion`, `motivo_anulacion_texto`, `anulada_por`) y `precio_pagado_clp`
    ya viajan porque se emiten TODAS las columnas del modelo.

    `origen` son los campos opcionales de `schemas/suscripcion.OrigenSuscripcionOut`
    (`cargado_por_nombre`, `cargado_en`, `monto_clp`, `medio_pago`, `origen`,
    `en_cola`) que la ficha muestra por plan ("Cargado por", "Monto cobrado",
    "Medio de pago" y "Origen"): los calcula `services/origen_suscripcion.py` por
    lote. Se SUMAN como claves nuevas; ningún cliente que no las lea se rompe.
    """
    fila = {columna.name: getattr(suscripcion, columna.name, None)
            for columna in Suscripcion.__table__.columns}
    fila["estado"] = getattr(suscripcion.estado, "value", suscripcion.estado)
    fila["alumno_nombre"] = alumno_nombre
    fila["alumno_correo"] = alumno_correo
    fila["plan_nombre"] = plan_nombre
    fila["anulada_por_nombre"] = anulada_por_nombre
    fila.update(origen or {})
    # Objeto UNIFORME de descuento (misma forma que Resumen/Membresías/Pagos):
    # {precio_lista_clp, descuento_clp, descuento_pct, cobrado_clp, origen, sin_cobro}.
    fila["descuento"] = descuento
    return fila


@router.get("/suscripciones")
def listar_suscripciones(
    tenant_id: Optional[int] = Query(None),
    usuario_id: Optional[int] = None,
    estado: Optional[str] = None,
    recurrente: Optional[bool] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Listado de suscripciones del box, con el alumno y el plan ya resueltos.

    🔒 SEGURIDAD: `tenant_id` del token; el query param se ignora.

    Filtros:
      * `usuario_id` — sólo las de ese alumno;
      * `estado` — `activo`, `pendiente`, ...;
      * `recurrente` — `true` = sólo las que tienen cobro automático de Mercado
        Pago (`mp_preapproval_id`), `false` = sólo las que no. ANTES ese filtro se
        hacía en el navegador sobre la lista COMPLETA (`GET /suscripciones?estado=activo`)
        y el panel del cobro recurrente traía además todos los alumnos para cruzar
        el nombre (hallazgo #30: "panel sin 1000 alumnos"). Sin el parámetro no se
        filtra nada (comportamiento anterior).

    El JOIN con `usuarios` y `planes` es un `LEFT OUTER`: una fila sin alumno o sin
    plan (datos borrados) tiene que seguir apareciendo, con `null` en esos campos.
    """
    tenant_id = current_user["tenant_id"]
    query = (
        db.query(Suscripcion, Usuario.nombre, Usuario.correo, Plan.nombre,
                 Plan.precio_clp)
        .outerjoin(Usuario, Usuario.id == Suscripcion.usuario_id)
        .outerjoin(Plan, Plan.id == Suscripcion.plan_id)
        .filter(Suscripcion.tenant_id == tenant_id)
    )
    if usuario_id:
        query = query.filter(Suscripcion.usuario_id == usuario_id)
    if estado:
        query = query.filter(Suscripcion.estado == estado)
    if recurrente is not None:
        query = query.filter(
            Suscripcion.mp_preapproval_id.isnot(None) if recurrente
            else Suscripcion.mp_preapproval_id.is_(None))

    filas = query.order_by(Suscripcion.created_at.desc()).all()

    # Nombre de quien anuló: UNA consulta en lote para todos los ids distintos
    # de `anulada_por` (sin N+1). Si el admin ya no existe queda None.
    ids_anuladores = {s.anulada_por for s, *_ in filas if s.anulada_por}
    nombres_anulador = {}
    if ids_anuladores:
        nombres_anulador = {
            uid: nombre for uid, nombre in (
                db.query(Usuario.id, Usuario.nombre)
                .filter(Usuario.id.in_(ids_anuladores),
                        Usuario.tenant_id == tenant_id)
                .all()
            )
        }
    # Cómo se cargó cada plan (quién, monto, medio y origen) para la ficha: el pago
    # APROBADO sale de las tres vías cobro↔membresía en UNA consulta y el origen se
    # resuelve por lote (auditoría del alta + nombres). Nada de consultas por fila.
    suscripciones = [s for s, *_ in filas]
    pagos = pagos_aprobados_por_suscripcion(
        db, tenant_id, [s.id for s in suscripciones])
    origenes = origen_suscripcion.origenes_por_suscripcion(
        db, tenant_id, suscripciones, pagos)
    # Objeto UNIFORME de descuento por suscripción, armado desde su `Pago` aprobado
    # (misma forma que Resumen/Membresías/Pagos). En lote: sin N+1.
    objetos = descuento_cobro.objetos_descuento(db, tenant_id, [
        (suscripcion.id, round(plan_precio or 0),
         pagos.get(suscripcion.id, (None, None))[0])
        for suscripcion, _nombre, _correo, _plan_nombre, plan_precio in filas
    ])
    return [
        _suscripcion_publica(
            suscripcion, alumno_nombre=nombre,
            alumno_correo=correo, plan_nombre=plan_nombre,
            anulada_por_nombre=nombres_anulador.get(suscripcion.anulada_por),
            origen=origenes.get(suscripcion.id),
            descuento=objetos.get(suscripcion.id))
        for suscripcion, nombre, correo, plan_nombre, _plan_precio in filas
    ]
