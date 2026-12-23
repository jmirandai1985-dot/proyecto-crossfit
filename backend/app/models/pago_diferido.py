"""
Modelo de la DEUDA de un plan cargado con "Paga despues" (plan diferido).

Cuando el administrador carga un plan con el medio `paga_despues`, el plan se
activa exactamente igual que cualquier otra carga, pero NO se crea un `Pago` ni
una `TransaccionFinanciera`: el ingreso se registra recien cuando el alumno paga
(con tarjeta via Mercado Pago o subiendo un comprobante de transferencia que el
admin aprueba). Lo que queda guardado es esta fila: el saldo pendiente, su fecha
de pago acordada y su ciclo de vida (`pendiente`, `en_revision`, `pagado`,
`anulado`).

Reglas que viven en el esquema:

* **Una sola deuda ABIERTA por alumno** (indice unico parcial
  `uq_pagos_diferidos_abierta_por_alumno`): abierta = `pendiente` o
  `en_revision`. El servicio traduce la violacion a un 409 de negocio
  (`es_deuda_abierta_duplicada`), igual que `es_suscripcion_pendiente_duplicada`.
* **`estado` es texto con CHECK**, no enum nativo: los estados pueden crecer sin
  una migracion de tipo.
* **El estado por fecha NO se guarda** (`antes` | `hoy` | `vencido`): se calcula
  con `hoy_santiago()` en `services/pagos_diferidos.py`. No hace falta ningun job.
"""
from sqlalchemy import (
    CheckConstraint,
    Column,
    Date,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP
from sqlalchemy.sql import func

from app.db.database import Base

# ── Estados de la deuda ──────────────────────────────────────────────────────
ESTADO_PENDIENTE = "pendiente"      # sin pagar
ESTADO_EN_REVISION = "en_revision"  # el alumno subio un comprobante
ESTADO_PAGADO = "pagado"            # cerrada con su Pago + ingreso
ESTADO_ANULADO = "anulado"          # cerrada sin pago
ESTADOS_PAGO_DIFERIDO = (
    ESTADO_PENDIENTE, ESTADO_EN_REVISION, ESTADO_PAGADO, ESTADO_ANULADO,
)
# "Abierta" = todavia es una deuda viva para el alumno (bloquea pedir otro plan
# y ocupa el indice unico parcial).
ESTADOS_ABIERTOS = (ESTADO_PENDIENTE, ESTADO_EN_REVISION)

# ── UNA sola deuda abierta por alumno (indice unico parcial) ──────────────────
# El nombre vive aca porque el indice se declara aca: `carga_con_cobro` importa
# `es_deuda_abierta_duplicada()` para traducir la violacion a un 409 en vez de
# un 500 (misma mecanica que `suscripciones.NOMBRE_INDICE_PENDIENTE_UNICA`).
NOMBRE_INDICE_ABIERTA_UNICA = "uq_pagos_diferidos_abierta_por_alumno"
PREDICADO_ABIERTA = "estado IN ('pendiente', 'en_revision')"


def es_deuda_abierta_duplicada(error) -> bool:
    """¿Este `IntegrityError` es la violacion del indice de deuda abierta?

    Red de la regla "un alumno solo puede tener UNA deuda abierta": el servicio
    ya consulta antes de crear, pero dos cargas simultaneas (doble clic, dos
    pestanas) pueden pasar el chequeo a la vez. El indice parcial hace que la
    segunda choque aca y el servicio responda 409 en vez de 500.
    """
    mensaje = str(getattr(error, "orig", error) or error)
    return NOMBRE_INDICE_ABIERTA_UNICA in mensaje


class PagoDiferido(Base):
    """Deuda de un plan cargado con "Paga despues"."""

    __tablename__ = "pagos_diferidos"

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey(
        "tenants.id", ondelete="CASCADE"), nullable=False)
    # Quien debe: el alumno dueno de la suscripcion activada.
    alumno_id = Column(Integer, ForeignKey(
        "usuarios.id", ondelete="CASCADE"), nullable=False)
    # El plan que ya quedo ACTIVO (el saldo es de esa suscripcion).
    suscripcion_id = Column(Integer, ForeignKey(
        "suscripciones.id", ondelete="CASCADE"), nullable=False)
    plan_id = Column(Integer, ForeignKey(
        "planes.id", ondelete="CASCADE"), nullable=False)
    # Saldo a pagar, CLP entero y > 0 (una cortesia no se puede diferir).
    monto_clp = Column(Integer, nullable=False)
    # Dia acordado de pago (hora de Chile): hoy .. hoy + 90 dias al cargar.
    fecha_pago = Column(Date, nullable=False)
    estado = Column(String(20), nullable=False, server_default=ESTADO_PENDIENTE,
                    default=ESTADO_PENDIENTE)
    # Administrador que cargo el plan con "Paga despues". SET NULL al borrar el
    # usuario (mismo criterio que `pagos.registrado_por`): siempre nace con valor.
    creado_por = Column(Integer, ForeignKey(
        "usuarios.id", ondelete="SET NULL"), nullable=True)
    # Comprobante de transferencia subido por el alumno (URL privada
    # `/privado/vouchers/...`, se sirve solo por el endpoint autenticado).
    voucher_url = Column(Text, nullable=True)
    voucher_subido_en = Column(TIMESTAMP(timezone=True), nullable=True)
    # Motivo del rechazo (lo ve el alumno) o nota del admin.
    comentario_admin = Column(String(500), nullable=True)
    # El `Pago` que cerro la deuda (tarjeta por webhook o aprobacion manual).
    pago_id = Column(Integer, ForeignKey(
        "pagos.id", ondelete="SET NULL"), nullable=True)
    pagado_en = Column(TIMESTAMP(timezone=True), nullable=True)
    aprobado_por = Column(Integer, ForeignKey(
        "usuarios.id", ondelete="SET NULL"), nullable=True)
    # Ultimo dia (Chile) en que se le mostro el pop-up de aviso al alumno: el
    # aviso sale una vez al dia, hasta que paga.
    ultimo_aviso_fecha = Column(Date, nullable=True)
    created_at = Column(TIMESTAMP(timezone=True),
                        nullable=False, server_default=func.now())
    updated_at = Column(TIMESTAMP(timezone=True), nullable=False,
                        server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        Index(
            NOMBRE_INDICE_ABIERTA_UNICA, "tenant_id", "alumno_id",
            unique=True, postgresql_where=text(PREDICADO_ABIERTA)),
        Index("ix_pagos_diferidos_tenant_estado", "tenant_id", "estado"),
        Index("ix_pagos_diferidos_alumno", "alumno_id"),
        CheckConstraint(
            "estado IN ('pendiente', 'en_revision', 'pagado', 'anulado')",
            name="ck_pagos_diferidos_estado"),
        CheckConstraint(
            "monto_clp > 0",
            name="ck_pagos_diferidos_monto_positivo"),
    )

    def __repr__(self):
        return (f"<PagoDiferido(id={self.id}, alumno_id={self.alumno_id}, "
                f"monto_clp={self.monto_clp}, estado='{self.estado}')>")
