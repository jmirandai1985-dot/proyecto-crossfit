"""
Ofertas de PLAN (promociones por oferta) — reglas de negocio (Parte A).

| Metodo | Ruta | Quien | Que hace |
|---|---|---|---|
| GET  | `/ofertas-plan/mias` | alumno (token) | sus ofertas PENDIENTES |
| GET  | `/ofertas-plan/planes-promo` | admin | planes promo (`solo_oferta`) del box |
| GET  | `/ofertas-plan?alumno_id=` | admin | ofertas de UN alumno (todos los estados) |
| POST | `/ofertas-plan` | admin | ofrece un plan promo (`{alumno_id, plan_id}`) |
| POST | `/ofertas-plan/{id}/anular` | admin | anula una oferta pendiente (sin body) |

CONTRATO de nombres (lo consume el frontend, `utils/ofertasPlan.js`):

* aviso de la campana: tipo `'oferta_plan'` (11 caracteres, entra en el
  VARCHAR(20) de `notificaciones.tipo`);
* oferta: `{id, estado, created_at, plan: {id, nombre, precio_clp, creditos,
  es_ilimitado, periodo_meses, duracion_dias}}`;
* plan promo: `{id, nombre, precio_clp, creditos, es_ilimitado, periodo_meses,
  duracion_dias}` (el plan pelado);
* errores de negocio (deuda abierta, oferta duplicada) = **409** con `detail`
  en espanol claro: la UI lo muestra tal cual, no lo reescribe.

Ciclo de vida de una oferta:

    pendiente  --(se confirma el pago: `marcar_pagada`)-->  pagada
    pendiente  --(el admin anula)------------------------->  anulada

En los dos finales se borra (soft delete) EL aviso de la campana de esa oferta:
mientras siga pendiente, el aviso sigue en la campana del alumno.

Visibilidad del plan promo (`solo_oferta = true`): en `GET /planes` y en
`GET /planes/{id}` lo ve UNICAMENTE el alumno con una oferta PENDIENTE de ESE
plan en SU box (`filtro_plan_visible` / `alumno_ve_plan`). El staff ve todo.
"""
import logging
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.notificacion import Notificacion
from app.models.oferta_plan import (
    ESTADO_ANULADA,
    ESTADO_PAGADA,
    ESTADO_PENDIENTE,
    TIPO_AVISO_OFERTA,
    OfertaPlan,
    es_oferta_pendiente_duplicada,
)
from app.models.plan import Plan
from app.models.usuario import Usuario
from app.services.auditoria_service import registrar_auditoria
from app.services.notificaciones_panel import notificar_alumno

logger = logging.getLogger(__name__)

__all__ = [
    "ErrorOfertaPlan", "ESTADO_ANULADA", "ESTADO_PAGADA", "ESTADO_PENDIENTE",
    "MENSAJE_DEUDA_ABIERTA", "MENSAJE_OFERTA_DUPLICADA", "MENSAJE_YA_NO_PENDIENTE",
    "TIPO_AVISO_OFERTA", "alumno_ve_plan", "anular", "filtro_plan_visible",
    "formatear_clp", "listar_ofertas", "marcar_pagada", "mensaje_aviso",
    "mis_ofertas", "ofrecer", "planes_promo", "serializar_oferta",
    "serializar_plan_promo", "tiene_oferta_pendiente",
]

# ── Mensajes (los leen el alumno y el admin: tuteo, sin voseo) ───────────────
MENSAJE_OFERTA_DUPLICADA = (
    "Este alumno ya tiene una oferta pendiente de ese plan. "
    "Anula la oferta anterior antes de ofrecerla de nuevo."
)
MENSAJE_DEUDA_ABIERTA = (
    "El alumno tiene un plan con pago pendiente (\"Paga después\"). "
    "Puedes ofrecerle una promo cuando esa deuda esté pagada."
)
MENSAJE_YA_NO_PENDIENTE = (
    "Esta oferta ya no está pendiente: fue pagada o anulada."
)
MENSAJE_PLAN_NO_PROMO = (
    "El plan elegido no es un plan promocional. Marca el plan como "
    "\"solo por oferta\" para poder ofrecerlo."
)
MENSAJE_PLAN_INACTIVO = (
    "El plan elegido está desactivado. Actívalo antes de ofrecerlo."
)


class ErrorOfertaPlan(Exception):
    """Error de negocio de las ofertas de plan (el endpoint lo traduce a HTTP)."""

    def __init__(self, detalle: str, status_code: int = 400,
                 motivo: str = "invalido"):
        super().__init__(detalle)
        self.detalle = detalle
        self.status_code = status_code
        self.motivo = motivo


# ── Helpers puros (sin BD) ───────────────────────────────────────────────────
def formatear_clp(valor) -> str:
    """Monto en CLP con formato chileno: `$48.000` (sin decimales)."""
    try:
        numero = round(float(valor or 0))
    except (TypeError, ValueError):
        numero = 0
    return "$" + f"{numero:,}".replace(",", ".")


def mensaje_aviso(plan) -> str:
    """Texto del aviso de la campana (tuteo, sin emojis)."""
    nombre = str(getattr(plan, "nombre", "") or "Plan").strip()
    return (
        f"Tienes una oferta de plan: {nombre} por "
        f"{formatear_clp(getattr(plan, 'precio_clp', 0))}. "
        "Toca el aviso para ver el detalle y pagar."
    )


def _iso(valor) -> Optional[str]:
    """`datetime`/`date` -> ISO 8601 (o `None`). El frontend lo formatea."""
    if valor is None:
        return None
    try:
        return valor.isoformat()
    except AttributeError:
        return str(valor)


def serializar_plan_promo(plan) -> dict:
    """Plan promo tal como lo espera `GET /ofertas-plan/planes-promo`.

    Es el PLAN pelado (sin `plan` anidado ni `estado`): el frontend usa su `id`
    como `plan_id` al crear la oferta.
    """
    return {
        "id": plan.id,
        "nombre": plan.nombre,
        "precio_clp": int(plan.precio_clp or 0),
        "creditos": plan.creditos,
        "es_ilimitado": bool(plan.es_ilimitado),
        "periodo_meses": plan.periodo_meses,
        "duracion_dias": plan.duracion_dias,
    }


def serializar_oferta(oferta, plan) -> dict:
    """Oferta tal como la espera el frontend (`/mias` y `?alumno_id=`).

    `plan` viaja ANIDADO: la hoja del alumno y la seccion del admin leen de ahi
    el nombre, el precio, las clases y la duracion.
    """
    return {
        "id": oferta.id,
        "estado": oferta.estado,
        "created_at": _iso(oferta.created_at),
        "plan": serializar_plan_promo(plan) if plan is not None else None,
    }


# ── Regla de visibilidad del plan promo (`solo_oferta`) ──────────────────────
def _existe_oferta_pendiente(tenant_id: int, alumno_id: int):
    """`EXISTS (SELECT ofertas_plan.id FROM ofertas_plan WHERE ... plan_id = planes.id)`.

    `correlate(Plan)` va EXPLICITO para que la correlacion con el `planes` de
    afuera no dependa de la auto-correlacion de SQLAlchemy: adentro del EXISTS
    solo tiene que quedar `ofertas_plan`. El SQL compilado de la consulta
    completa se verifica en `tests/test_ofertas_plan_unit.py`
    (`FROM ofertas_plan WHERE ... plan_id = planes.id`, sin `planes` en el FROM
    interno, y `estado = 'pendiente'`).
    """
    return select(OfertaPlan.id).where(and_(
        OfertaPlan.tenant_id == tenant_id,
        OfertaPlan.alumno_id == alumno_id,
        OfertaPlan.plan_id == Plan.id,
        OfertaPlan.estado == ESTADO_PENDIENTE,
    )).correlate(Plan).exists()


def filtro_plan_visible(query, *, tenant_id: int, alumno_id: int):
    """Aplica la regla `solo_oferta` a un query de `Plan` (listado del alumno).

    `solo_oferta = false OR EXISTS (oferta PENDIENTE de ESE alumno en ESE box
    para ESE plan)`: un plan promo solo lo ve quien tiene la oferta viva. Un
    alumno de otro box no la ve (el `tenant_id` va en el EXISTS), y una oferta
    `pagada` o `anulada` deja de mostrarlo.
    """
    return query.filter(or_(
        Plan.solo_oferta.is_(False),
        _existe_oferta_pendiente(tenant_id, alumno_id),
    ))


def alumno_ve_plan(db: Session, *, tenant_id: int, alumno_id: int, plan) -> bool:
    """¿Este alumno puede ver este plan en `GET /planes/{id}`?

    Un plan normal (`solo_oferta = false`) se ve igual que siempre. Un plan promo
    solo lo ve el alumno con una oferta PENDIENTE de ese plan en su box.
    """
    if plan is None:
        return False
    if not bool(getattr(plan, "solo_oferta", False)):
        return True
    return db.query(OfertaPlan.id).filter(
        OfertaPlan.tenant_id == tenant_id,
        OfertaPlan.alumno_id == alumno_id,
        OfertaPlan.plan_id == plan.id,
        OfertaPlan.estado == ESTADO_PENDIENTE,
    ).first() is not None


# ── Consultas ────────────────────────────────────────────────────────────────
def _planes_por_id(db: Session, planes_ids) -> dict:
    """`{plan_id: Plan}` de una sola consulta (sin N+1 en la lista)."""
    ids = {pid for pid in planes_ids if pid is not None}
    if not ids:
        return {}
    filas = db.query(Plan).filter(Plan.id.in_(list(ids))).all()
    return {plan.id: plan for plan in filas}


def _serializar_lista(db: Session, ofertas) -> list:
    planes = _planes_por_id(db, {o.plan_id for o in ofertas})
    return [serializar_oferta(o, planes.get(o.plan_id)) for o in ofertas]


def planes_promo(db: Session, *, tenant_id: int) -> list:
    """Planes promo ACTIVOS del box (`solo_oferta = true`), para ofrecer.

    `GET /ofertas-plan/planes-promo` -> `[{id, nombre, precio_clp, creditos,
    es_ilimitado, periodo_meses, duracion_dias}]` (el plan pelado).
    """
    planes = db.query(Plan).filter(
        Plan.tenant_id == tenant_id,
        Plan.solo_oferta.is_(True),
        Plan.activo.is_(True),
    ).order_by(Plan.nombre.asc()).all()
    return [serializar_plan_promo(plan) for plan in planes]


def tiene_oferta_pendiente(db: Session, *, tenant_id: int, alumno_id: int,
                           plan_id: int) -> bool:
    """¿El alumno ya tiene una oferta PENDIENTE de ese plan en su box?"""
    return db.query(OfertaPlan.id).filter(
        OfertaPlan.tenant_id == tenant_id,
        OfertaPlan.alumno_id == alumno_id,
        OfertaPlan.plan_id == plan_id,
        OfertaPlan.estado == ESTADO_PENDIENTE,
    ).first() is not None


def listar_ofertas(db: Session, *, tenant_id: int, alumno_id: int) -> list:
    """TODAS las ofertas de un alumno (pendientes, pagadas y anuladas), para la
    ficha del admin (`GET /ofertas-plan?alumno_id=`)."""
    ofertas = db.query(OfertaPlan).filter(
        OfertaPlan.tenant_id == tenant_id,
        OfertaPlan.alumno_id == alumno_id,
    ).order_by(OfertaPlan.created_at.desc(), OfertaPlan.id.desc()).all()
    return _serializar_lista(db, ofertas)


def mis_ofertas(db: Session, *, tenant_id: int, alumno_id: int) -> list:
    """Las ofertas PENDIENTES del propio alumno (`GET /ofertas-plan/mias`)."""
    ofertas = db.query(OfertaPlan).filter(
        OfertaPlan.tenant_id == tenant_id,
        OfertaPlan.alumno_id == alumno_id,
        OfertaPlan.estado == ESTADO_PENDIENTE,
    ).order_by(OfertaPlan.created_at.desc(), OfertaPlan.id.desc()).all()
    return _serializar_lista(db, ofertas)


# ── Aviso de la campana (best-effort) ────────────────────────────────────────
def _borrar_avisos(db: Session, avisos_ids, ahora=None) -> int:
    """Soft delete de los avisos de la campana de esas ofertas.

    `notificaciones.eliminada_en` es el borrado de la campana (migracion 063):
    el panel deja de listarlos y de contarlos en el badge. BEST-EFFORT: un
    problema aca no puede tumbar el pago ni la anulacion (se loguea y sigue).
    """
    ids = [int(i) for i in (avisos_ids or []) if i]
    if not ids:
        return 0
    momento = ahora or datetime.now(timezone.utc)
    try:
        marcados = db.query(Notificacion).filter(
            Notificacion.id.in_(ids),
            Notificacion.eliminada_en.is_(None),
        ).update({Notificacion.eliminada_en: momento}, synchronize_session=False)
        db.commit()
        return int(marcados or 0)
    except Exception as error:      # noqa: BLE001 — el aviso NUNCA corta el flujo
        logger.warning(
            "No se pudieron borrar los avisos de oferta %s: %s", ids, error)
        try:
            db.rollback()
        except Exception as exc:    # noqa: BLE001
            logger.debug("rollback best-effort fallo: %s", exc)
        return 0


# ── Crear la oferta (admin) ──────────────────────────────────────────────────
def ofrecer(db: Session, *, tenant_id: int, alumno_id: int, plan_id: int,
            actor_id: Optional[int] = None) -> dict:
    """Ofrece un plan promo a un alumno: crea la oferta y su aviso de campana.

    Errores de negocio (409, texto en espanol claro: la UI lo muestra tal cual):
      * el alumno tiene una DEUDA ABIERTA de plan diferido ("Paga despues");
      * ya tiene una OFERTA PENDIENTE de ese mismo plan.
    """
    alumno = db.query(Usuario).filter(
        Usuario.id == alumno_id, Usuario.tenant_id == tenant_id).first()
    if alumno is None:
        raise ErrorOfertaPlan(
            "No encontramos a ese alumno en este box.", 404, "alumno_no_encontrado")

    plan = db.query(Plan).filter(
        Plan.id == plan_id, Plan.tenant_id == tenant_id).first()
    if plan is None:
        raise ErrorOfertaPlan(
            "El plan elegido no existe en este box.", 404, "plan_no_encontrado")
    if not bool(plan.solo_oferta):
        raise ErrorOfertaPlan(MENSAJE_PLAN_NO_PROMO, 400, "plan_no_promo")
    if not bool(plan.activo):
        raise ErrorOfertaPlan(MENSAJE_PLAN_INACTIVO, 409, "plan_inactivo")

    # 1) Deuda abierta (plan diferido): mismo guard que la compra de un plan.
    # El import va ACA (no arriba) para no cerrar el ciclo
    # aprobacion_planes -> ofertas_plan -> pagos_diferidos -> pagos ->
    # aprobacion_planes.
    from app.services import pagos_diferidos
    if pagos_diferidos.tiene_deuda_abierta(
            db, tenant_id=tenant_id, alumno_id=alumno_id):
        raise ErrorOfertaPlan(MENSAJE_DEUDA_ABIERTA, 409, "deuda_abierta")

    # 2) Oferta duplicada (misma oferta pendiente del mismo plan).
    if tiene_oferta_pendiente(
            db, tenant_id=tenant_id, alumno_id=alumno_id, plan_id=plan.id):
        raise ErrorOfertaPlan(
            MENSAJE_OFERTA_DUPLICADA, 409, "oferta_duplicada")

    oferta = OfertaPlan(
        tenant_id=tenant_id, alumno_id=alumno_id, plan_id=plan.id,
        estado=ESTADO_PENDIENTE, creado_por=actor_id)
    db.add(oferta)
    try:
        # `flush` para tener el id: el indice unico parcial es la red contra dos
        # ofertas simultaneas del mismo plan (doble clic, dos pestanas).
        db.flush()
    except IntegrityError as error:
        db.rollback()
        if es_oferta_pendiente_duplicada(error):
            raise ErrorOfertaPlan(
                MENSAJE_OFERTA_DUPLICADA, 409, "oferta_duplicada") from error
        raise
    db.commit()
    db.refresh(oferta)

    # 3) Aviso de la campana del alumno (tipo `oferta_plan`). BEST-EFFORT y
    # DESPUES de guardar la oferta: si el aviso falla, la oferta existe igual y
    # el admin la ve en la ficha.
    aviso = notificar_alumno(
        db, alumno_id, TIPO_AVISO_OFERTA, mensaje_aviso(plan))
    if aviso is not None:
        try:
            oferta.notificacion_id = aviso.id
            db.commit()
        except Exception as error:      # noqa: BLE001 — el aviso es secundario
            logger.warning(
                "No se guardo el aviso %s en la oferta %s: %s",
                getattr(aviso, "id", None), oferta.id, error)
            db.rollback()

    registrar_auditoria(
        db, tenant_id=tenant_id, usuario_id=actor_id, accion="CREATE",
        entidad="oferta_plan", entidad_id=oferta.id,
        detalle={
            "alumno_id": alumno_id,
            "plan_id": plan.id,
            "plan_nombre": plan.nombre,
            "precio_clp": int(plan.precio_clp or 0),
            "estado": oferta.estado,
            "notificacion_id": oferta.notificacion_id,
        },
    )
    return serializar_oferta(oferta, plan)


# ── Anular la oferta (admin) ─────────────────────────────────────────────────
def anular(db: Session, *, tenant_id: int, oferta_id: int,
           actor_id: Optional[int] = None) -> dict:
    """Anula una oferta PENDIENTE y borra su aviso de la campana.

    Una oferta pagada o ya anulada responde 409: el historial no se reescribe.
    """
    oferta = db.query(OfertaPlan).filter(
        OfertaPlan.id == oferta_id, OfertaPlan.tenant_id == tenant_id).first()
    if oferta is None:
        raise ErrorOfertaPlan("Oferta no encontrada.", 404, "no_encontrada")
    if oferta.estado != ESTADO_PENDIENTE:
        raise ErrorOfertaPlan(MENSAJE_YA_NO_PENDIENTE, 409, "no_pendiente")

    ahora = datetime.now(timezone.utc)
    oferta.estado = ESTADO_ANULADA
    oferta.anulada_en = ahora
    oferta.anulado_por = actor_id
    db.commit()
    db.refresh(oferta)

    # El aviso deja de existir en la campana del alumno.
    _borrar_avisos(db, [oferta.notificacion_id], ahora)

    plan = db.query(Plan).filter(Plan.id == oferta.plan_id).first()
    registrar_auditoria(
        db, tenant_id=tenant_id, usuario_id=actor_id, accion="UPDATE",
        entidad="oferta_plan", entidad_id=oferta.id,
        detalle={
            "accion": "anular",
            "alumno_id": oferta.alumno_id,
            "plan_id": oferta.plan_id,
            "estado": oferta.estado,
        },
    )
    return serializar_oferta(oferta, plan)


# ── Pagar la oferta: la llama el flujo de pago al confirmarse el cobro ───────
def marcar_pagada(db: Session, *, tenant_id: int, alumno_id: int,
                  plan_id: int) -> int:
    """Cierra como `pagada` la oferta pendiente de ese (alumno, plan).

    La llaman los flujos que YA confirmaron el cobro y activaron el plan
    (`aprobacion_planes.activar_plan`: webhook de Mercado Pago, aprobacion del
    comprobante de transferencia y activacion manual; y `carga_con_cobro` cuando
    el admin carga el plan con un cobro real). BEST-EFFORT: si algo falla se
    loguea y el pago sigue su curso (la oferta quedaria pendiente, nunca un cobro
    a medias).

    Devuelve cuantas ofertas se cerraron (0 si no habia oferta de ese plan).
    """
    try:
        ofertas = db.query(OfertaPlan).filter(
            OfertaPlan.tenant_id == tenant_id,
            OfertaPlan.alumno_id == alumno_id,
            OfertaPlan.plan_id == plan_id,
            OfertaPlan.estado == ESTADO_PENDIENTE,
        ).all()
        if not ofertas:
            return 0
        ahora = datetime.now(timezone.utc)
        avisos = []
        for oferta in ofertas:
            oferta.estado = ESTADO_PAGADA
            oferta.pagada_en = ahora
            if oferta.notificacion_id:
                avisos.append(oferta.notificacion_id)
        db.commit()
        # El aviso desaparece de la campana: el backend lo borra al pagar.
        _borrar_avisos(db, avisos, ahora)
        return len(ofertas)
    except Exception as error:      # noqa: BLE001 — nunca corta el pago
        logger.warning(
            "No se pudo marcar como pagada la oferta del alumno %s "
            "(plan %s, box %s): %s", alumno_id, plan_id, tenant_id, error)
        try:
            db.rollback()
        except Exception as exc:    # noqa: BLE001
            logger.debug("rollback best-effort fallo: %s", exc)
        return 0



