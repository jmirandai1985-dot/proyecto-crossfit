"""
Modelo SQLAlchemy para la tabla suscripciones
"""
import enum

from sqlalchemy import (Column, Integer, String, Boolean, ForeignKey, Index,
                        CheckConstraint, Enum as SQLEnum, text)
from sqlalchemy.dialects.postgresql import TIMESTAMP
from sqlalchemy.sql import func

from app.db.database import Base

# ── UNA sola suscripción `pendiente` por (alumno, plan) ──────────────────────
# El nombre vive acá porque el índice se declara acá: el alta de Mercado Pago
# (`services/suscripciones_mp.crear_suscripcion_mp`) importa
# `es_suscripcion_pendiente_duplicada()` para traducir la violación a un 409 de
# negocio en vez de un 500. Cambiar el nombre del índice obliga a tocar UN lugar.
NOMBRE_INDICE_PENDIENTE_UNICA = "uq_suscripciones_pendiente_por_alumno_plan"
PREDICADO_PENDIENTE = "estado = 'pendiente'"


def es_suscripcion_pendiente_duplicada(error) -> bool:
    """¿Este `IntegrityError` es la violación del índice de pendientes (082)?

    Es la ÚLTIMA red de la regla "no dos altas en curso del mismo plan para el
    mismo alumno": entre crear la fila `pendiente` y guardar el
    `mp_preapproval_id` hay una llamada HTTP a MP, así que dos solicitudes
    simultáneas (doble clic, dos pestañas, reintento de red) pueden pasar
    `_previa_reutilizable()` a la vez y las dos intentar el INSERT. El índice
    único parcial de la migración 082 hace que la segunda choque acá, ANTES de
    llamar a Mercado Pago. Sin esta traducción, esa carrera termina en 500.
    """
    mensaje = str(getattr(error, "orig", error) or error)
    return NOMBRE_INDICE_PENDIENTE_UNICA in mensaje


class EstadoSuscripcion(str, enum.Enum):
    """Estados de una suscripción — ENUM nativo `estado_suscripcion` en Postgres.

    Los nombres coinciden 1:1 con los labels del tipo en la BD, igual que
    `RolUsuario` con `rol_usuario`. Mapear la columna como `Enum` (y no como
    `String`) hace que el ORM bindee el tipo correcto: con `String`, SQLAlchemy
    agregaba un cast `::VARCHAR` en los INSERT en lote (`insertmanyvalues`) que
    Postgres rechaza contra un enum nativo:
        column "estado" is of type estado_suscripcion
        but expression is of type character varying
    (pasaba en PROD, ej. con el seed masivo de suscripciones).
    """
    pendiente = "pendiente"
    activo = "activo"
    vencido = "vencido"
    rechazado = "rechazado"
    # ── `inactiva` (migración 068) ──
    # Mercado Pago dice `cancelled` o `paused` sobre el `preapproval`. Antes no
    # había dónde representarlo: `vencido` es "se le acabó la fecha" (lo pone el
    # job nocturno) y `rechazado` es "el admin/la pasarela no lo aprobó nunca".
    # Meter una cancelación en cualquiera de los dos ensuciaba esos reportes, así
    # que el enum nativo suma este label. Ver `shared/estados.py`: cuenta para las
    # métricas HISTÓRICAS (sí estuvo vigente) pero NO da acceso hoy.
    inactiva = "inactiva"
    # ── `anulada` (migración 110) ──
    # El admin anuló el plan desde la ficha del alumno: es DEFINITIVA (no existe
    # restaurar), no toca el pago ni el ingreso y las reservas futuras de ese
    # plan se cancelan con `cancelada_por_anulacion`. Ver `shared/estados.py`:
    # va en `ESTADOS_SUSCRIPCION_NUNCA_VIGENTES`, así que NO da acceso, NO cuenta
    # como plan futuro al cargar otro y NO suma en el historial de vigencia.
    # (El alta previa bloquea anular si hay `mp_preapproval_id`: una anulada
    # nunca queda con cobro recurrente vivo.)
    anulada = "anulada"


class Suscripcion(Base):
    __tablename__ = "suscripciones"

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey(
        "tenants.id", ondelete="CASCADE"), nullable=False)
    usuario_id = Column(Integer, ForeignKey(
        "usuarios.id", ondelete="CASCADE"), nullable=False)
    plan_id = Column(Integer, ForeignKey(
        "planes.id", ondelete="CASCADE"), nullable=False)
    # ENUM nativo `estado_suscripcion` (migración 023). Antes: String(20) con
    # default "activa", que NO existe en el enum real (el default es "pendiente").
    estado = Column(SQLEnum(EstadoSuscripcion, name="estado_suscripcion"),
                    nullable=False, server_default="pendiente",
                    default=EstadoSuscripcion.pendiente)
    creditos_totales = Column(Integer, nullable=True)
    creditos_disponibles = Column(Integer, nullable=True)
    # ── "Clases extra por mes" (migración 112) ────────────────────────────────
    # Clases que el admin le regala a ESTA suscripción (p. ej. Gorila 12 + 4
    # extra = 16 al mes). `creditos_totales` sigue siendo el cupo del PLAN; el
    # cupo mensual efectivo es `creditos_totales + clases_extra_mes` y la recarga
    # automática lo aplica en cada ciclo. NO se hereda: toda suscripción nueva
    # nace en 0. En planes ilimitados (sin cupo) no aplica y queda en 0.
    clases_extra_mes = Column(Integer, nullable=False,
                              server_default=text("0"), default=0)
    fecha_inicio = Column(TIMESTAMP(timezone=True),
                          nullable=False, server_default=func.now())
    fecha_expiracion = Column(TIMESTAMP(timezone=True), nullable=False)
    # ── Espejo informativo del cobro recurrente (migración 098) ──
    # Cuándo MP va a hacer el próximo cobro (`auto_recurring.next_payment_date`).
    # NO decide nada: el acceso lo sigue dando `fecha_expiracion` y la fecha real
    # la manda MP en cada aviso. NULL en las compras que no son de MP.
    next_payment_date = Column(TIMESTAMP(timezone=True), nullable=True)
    voucher_url = Column(String(500), nullable=True)
    # NO ACTION, como la BASE real: `suscripciones_aprobado_por_fkey` nació sin
    # ON DELETE (`sql/schema_clean.sql`) y así protege el registro de quién
    # aprobó la suscripción. Las altas de la pasarela dejan la columna NULL
    # desde el INSERT (no por borrar al usuario), así que no hace falta SET NULL.
    aprobado_por = Column(Integer, ForeignKey(
        "usuarios.id", ondelete="NO ACTION"), nullable=True)
    es_compra_emergencia = Column(Boolean, nullable=False, default=False)
    puede_comprar_emergencia = Column(Boolean, nullable=False, default=True)
    fecha_compra_emergencia = Column(TIMESTAMP(timezone=True), nullable=True)
    # Trazabilidad del alta automática por pasarela (migración 067): NULL en
    # las suscripciones nacidas de una aprobación manual o del mesón.
    pago_id = Column(Integer, ForeignKey(
        "pagos.id", ondelete="SET NULL"), nullable=True)
    # ── Valor REALMENTE cobrado por el plan (migración 102) ───────────────────
    # CLP entero. NULL = se usa `planes.precio_clp` (comportamiento histórico).
    # 0 = cortesía: la suscripción existe pero no aporta al MRR. El MRR de esta
    # suscripción es COALESCE(precio_pagado_clp, planes.precio_clp) / periodo.
    precio_pagado_clp = Column(Integer, nullable=True)
    # Clave de idempotencia de la carga manual con cobro (incluye cortesías, que
    # no tienen fila en `pagos`). Única por tenant cuando no es NULL.
    idempotencia_carga = Column(String(64), nullable=True)
    # ── Vínculo con Mercado Pago "Planes y suscripciones" (migración 068) ──
    # `mp_preapproval_id` es el id del `preapproval` (la suscripción recurrente
    # en MP). UNIQUE: dos suscripciones del box no pueden reclamar el mismo
    # cobro recurrente. NULL = todavía no se vinculó (se completa con la primera
    # notificación que llegue; ver `services/suscripciones_mp.py`).
    mp_preapproval_id = Column(String(64), nullable=True)
    # Último `status` CRUDO de MP (`authorized`, `pending`, `paused`, ...). No se
    # usa para decidir nada: el estado del negocio es `estado`. Sirve para
    # auditar por qué quedó así sin volver a consultar la API.
    mp_estado = Column(String(30), nullable=True)
    mp_sincronizado_en = Column(TIMESTAMP(timezone=True), nullable=True)
    # Id del PAGADOR en MP (migración 098): el alumno del lado de Mercado Pago.
    # Sirve para cruzar un aviso con la persona sin depender del correo (que cambia)
    # ni del `preapproval` (que es del plan, no de la persona).
    mp_payer_id = Column(String(64), nullable=True)
    # Contador de versión de la fila (migración 098): qué versión del `preapproval`
    # originó esta suscripción / control de concurrencia al aplicar avisos. Nace en
    # 0 en la base (`server_default`) para no necesitar backfill.
    version = Column(Integer, nullable=False, server_default=text("0"), default=0)
    # ── Planes EXTENDIDOS: recarga automática cada 30 días ────────────────────
    # NULL en planes normales (no cambian de comportamiento). En un plan extendido:
    # `proxima_recarga` = inicio del próximo ciclo (00:00 hora de Chile) y
    # `recargas_pendientes` = ciclos que faltan recargar (periodo_meses - 1).
    proxima_recarga = Column(TIMESTAMP(timezone=True), nullable=True)
    recargas_pendientes = Column(Integer, nullable=True)
    # ── Anulación del plan desde la ficha (migración 110) ─────────────────────
    # Trazabilidad de la anulación (estado `anulada`). NULL en todo lo demás.
    # `anulada_por` es el admin que anuló; SET NULL para que borrar al admin no
    # borre la fila de la suscripción. La anulación NO toca `pago_id`,
    # `precio_pagado_clp` ni ninguna tabla de plata.
    anulada_en = Column(TIMESTAMP(timezone=True), nullable=True)
    anulada_por = Column(Integer, ForeignKey(
        "usuarios.id", ondelete="SET NULL"), nullable=True)
    # Motivo de lista fija (20 chars): plan_equivocado | alumno_equivocado |
    # fecha_equivocada | otro. El texto libre SOLO aplica con `otro` (300 max).
    motivo_anulacion = Column(String(20), nullable=True)
    motivo_anulacion_texto = Column(String(300), nullable=True)
    created_at = Column(TIMESTAMP(timezone=True),
                        nullable=False, server_default=func.now())
    updated_at = Column(TIMESTAMP(timezone=True), nullable=False,
                        server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        Index('ix_suscripciones_tenant_id', 'tenant_id'),
        Index('ix_suscripciones_usuario_id', 'usuario_id'),
        Index('ix_suscripciones_estado', 'estado'),
        # UNIQUE con el MISMO nombre que crea la migración 068 (el seed de TEST
        # arma el esquema con `create_all()`, así que los nombres tienen que
        # coincidir para no dejar dos objetos para la misma regla).
        Index('ix_suscripciones_mp_preapproval_id', 'mp_preapproval_id',
              unique=True),
        # ── Migración 082: UNA sola suscripción `pendiente` por (alumno, plan) ──
        # Único PARCIAL: los planes activos/vencidos/inactivos no entran (el
        # alumno puede tener histórico y volver a comprar el mismo plan). Es la
        # red de la carrera del alta de MP: el INSERT de la segunda solicitud
        # choca antes de que esa solicitud llegue a crear otro `preapproval`
        # (el que pierde recibe 409, `es_suscripcion_pendiente_duplicada`).
        Index(
            NOMBRE_INDICE_PENDIENTE_UNICA,
            'usuario_id', 'plan_id',
            unique=True,
            postgresql_where=text(PREDICADO_PENDIENTE),
        ),
        CheckConstraint(
            "precio_pagado_clp IS NULL OR precio_pagado_clp >= 0",
            name="ck_suscripciones_precio_pagado_no_negativo",
        ),
        Index(
            "uq_suscripciones_idempotencia_carga",
            "tenant_id", "idempotencia_carga",
            unique=True,
            postgresql_where=text("idempotencia_carga IS NOT NULL"),
        ),
    )
