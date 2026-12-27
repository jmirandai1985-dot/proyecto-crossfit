"""
Modelo de las OFERTAS DE PLAN (promociones por oferta) — Parte A.

Una `OfertaPlan` es la promesa de un PLAN PROMO (`planes.solo_oferta = true`) a
UN alumno concreto de UN box: el alumno la ve en su campana (aviso tipo
`oferta_plan`), la paga con el flujo de compra que ya existe para un plan normal
(`POST /pagos/membresia` con Mercado Pago o la transferencia con comprobante) y
el plan se activa cuando el pago se confirma. Recien ahi la oferta pasa a
`pagada` y su aviso desaparece de la campana.

Reglas que viven en el esquema:

* **Una sola oferta PENDIENTE por (tenant, alumno, plan)** (indice unico parcial
  `uq_ofertas_plan_pendiente_por_alumno_plan`): el servicio ya consulta antes de
  crear, y el indice es la red contra dos administradores ofreciendo lo mismo a
  la vez (se traduce a un 409 de negocio, nunca a un 500).
* **`estado` es texto con CHECK** (`pendiente` | `pagada` | `anulada`), no enum
  nativo: los estados pueden crecer sin una migracion de tipo.
* **`notificacion_id`** guarda el aviso de la campana que creo la oferta. Con eso
  el servicio borra ESE aviso (y no el de las otras ofertas del alumno) al pagar
  o al anular.
"""
from sqlalchemy import (
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP
from sqlalchemy.sql import func

from app.db.database import Base

# ── Estados de la oferta ─────────────────────────────────────────────────────
ESTADO_PENDIENTE = "pendiente"   # el alumno todavia no paga
ESTADO_PAGADA = "pagada"         # el plan se activo: la oferta se cumplio
ESTADO_ANULADA = "anulada"       # el admin la quito: el aviso dejo de existir
ESTADOS_OFERTA_PLAN = (ESTADO_PENDIENTE, ESTADO_PAGADA, ESTADO_ANULADA)

# ── UNA sola oferta pendiente por (box, alumno, plan) ────────────────────────
# El nombre vive aca porque el indice se declara aca: `services/ofertas_plan.py`
# importa `es_oferta_pendiente_duplicada()` para traducir la violacion a un 409
# en vez de un 500 (misma mecanica que `es_deuda_abierta_duplicada`).
NOMBRE_INDICE_PENDIENTE_UNICA = "uq_ofertas_plan_pendiente_por_alumno_plan"
PREDICADO_PENDIENTE = "estado = 'pendiente'"

# Tipo de aviso de la campana (VARCHAR(20): 'oferta_plan' son 11 caracteres).
# Es el valor que espera el frontend (`utils/ofertasPlan.js`).
TIPO_AVISO_OFERTA = "oferta_plan"


def es_oferta_pendiente_duplicada(error) -> bool:
    """¿Este `IntegrityError` es la violacion del indice de oferta pendiente?

    Red de la regla "un alumno no puede tener dos veces la misma oferta
    pendiente": el servicio ya consulta antes de crear, pero dos ofertas
    simultaneas (doble clic, dos pestanas) pueden pasar el chequeo a la vez. El
    indice parcial hace que la segunda choque aca y el servicio responda 409.
    """
    mensaje = str(getattr(error, "orig", error) or error)
    return NOMBRE_INDICE_PENDIENTE_UNICA in mensaje


class OfertaPlan(Base):
    """Oferta de un plan promo a un alumno del box."""

    __tablename__ = "ofertas_plan"

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey(
        "tenants.id", ondelete="CASCADE"), nullable=False)
    # A quien se le ofrece (el destinatario del aviso de la campana).
    alumno_id = Column(Integer, ForeignKey(
        "usuarios.id", ondelete="CASCADE"), nullable=False)
    # El plan promo ofrecido (`planes.solo_oferta = true`).
    plan_id = Column(Integer, ForeignKey(
        "planes.id", ondelete="CASCADE"), nullable=False)
    estado = Column(String(20), nullable=False, server_default=ESTADO_PENDIENTE,
                    default=ESTADO_PENDIENTE)
    # Administrador que creo la oferta (SET NULL al borrar el usuario).
    creado_por = Column(Integer, ForeignKey(
        "usuarios.id", ondelete="SET NULL"), nullable=True)
    # Administrador que la anulo (NULL si la anulo la limpieza o si se pago).
    anulado_por = Column(Integer, ForeignKey(
        "usuarios.id", ondelete="SET NULL"), nullable=True)
    # El aviso de la campana que creo la oferta: se borra (soft delete,
    # `notificaciones.eliminada_en`) al pagar o al anular.
    notificacion_id = Column(Integer, ForeignKey(
        "notificaciones.id", ondelete="SET NULL"), nullable=True)
    pagada_en = Column(TIMESTAMP(timezone=True), nullable=True)
    anulada_en = Column(TIMESTAMP(timezone=True), nullable=True)
    created_at = Column(TIMESTAMP(timezone=True),
                        nullable=False, server_default=func.now())
    updated_at = Column(TIMESTAMP(timezone=True), nullable=False,
                        server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        Index(
            NOMBRE_INDICE_PENDIENTE_UNICA, "tenant_id", "alumno_id", "plan_id",
            unique=True, postgresql_where=text(PREDICADO_PENDIENTE),
        ),
        Index("ix_ofertas_plan_tenant_estado", "tenant_id", "estado"),
        Index("ix_ofertas_plan_alumno", "alumno_id"),
        Index("ix_ofertas_plan_plan", "plan_id"),
        CheckConstraint(
            "estado IN ('pendiente', 'pagada', 'anulada')",
            name="ck_ofertas_plan_estado",
        ),
    )

    def __repr__(self):
        return (f"<OfertaPlan(id={self.id}, alumno_id={self.alumno_id}, "
                f"plan_id={self.plan_id}, estado='{self.estado}')>")
