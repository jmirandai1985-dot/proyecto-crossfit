"""
Modelos SQLAlchemy de la mensualidad del sistema (migración 113).

El box (tenant) le paga una mensualidad al dueño del sistema. Dos tablas,
espejo EXACTO de la migración (mismos CHECK/UNIQUE/índices):

  * `cobro_sistema_config` — una fila por box: si el aviso está encendido, el
    día de cobro (1..31, default 30), el monto en CLP, desde qué mes se cobra
    (`desde_periodo`, 'YYYY-MM') y los datos para transferir.
  * `cobro_sistema_pagos` — los meses pagados: UNIQUE (tenant_id, periodo).

Los textos llevan largo máximo (los de la columna) y la validación de
`PUT /api/v1/cobro-sistema/config` usa el MISMO diccionario `LARGOS_TEXTO`
(`services/cobro_sistema.py`): un texto que pasa la validación nunca puede
reventar el INSERT por largo.
"""
from sqlalchemy import (Boolean, CheckConstraint, Column, ForeignKey, Index,
                        Integer, String, UniqueConstraint)
from sqlalchemy.dialects.postgresql import TIMESTAMP
from sqlalchemy.sql import func

from app.db.database import Base

# ── Día de cobro ────────────────────────────────────────────────────────────
# El aviso cobra el día `dia_cobro` de cada mes; si el mes es más corto
# (febrero, abril...) vence el último día de ese mes. Default 30.
DIA_COBRO_DEFAULT = 30
DIA_COBRO_MIN = 1
DIA_COBRO_MAX = 31

# ── Largos máximos de los textos ────────────────────────────────────────────
# Única definición: las columnas de abajo y la validación de la config salen
# de acá.
LARGOS_TEXTO = {
    "banco": 100,
    "tipo_cuenta": 50,
    "numero_cuenta": 50,
    "titular": 120,
    "rut": 20,
    "correo": 200,
}


class CobroSistemaConfig(Base):
    """Configuración del cobro de la mensualidad del sistema para UN box."""

    __tablename__ = "cobro_sistema_config"

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey(
        "tenants.id", ondelete="CASCADE"), nullable=False)
    # `activo`: el aviso está encendido. Default false (un box nuevo no tiene
    # aviso hasta que el dueño lo configure).
    activo = Column(Boolean, nullable=False, server_default="false",
                    default=False)
    # `dia_cobro`: día del mes en que vence cada mensualidad (CHECK 1..31).
    dia_cobro = Column(Integer, nullable=False,
                       server_default=str(DIA_COBRO_DEFAULT),
                       default=DIA_COBRO_DEFAULT)
    # `monto_clp`: monto de la mensualidad en pesos. NULL = sin monto definido.
    monto_clp = Column(Integer, nullable=True)
    # `desde_periodo`: primer mes que se cobra ('YYYY-MM'). NULL = no se cobra
    # todavía (el aviso no se muestra).
    desde_periodo = Column(String(7), nullable=True)
    # Datos para transferir (los configura el dueño; los lee el admin del box
    # SOLO cuando hay un aviso que mostrar).
    banco = Column(String(LARGOS_TEXTO["banco"]), nullable=True)
    tipo_cuenta = Column(String(LARGOS_TEXTO["tipo_cuenta"]), nullable=True)
    numero_cuenta = Column(String(LARGOS_TEXTO["numero_cuenta"]), nullable=True)
    titular = Column(String(LARGOS_TEXTO["titular"]), nullable=True)
    rut = Column(String(LARGOS_TEXTO["rut"]), nullable=True)
    correo = Column(String(LARGOS_TEXTO["correo"]), nullable=True)
    created_at = Column(TIMESTAMP(timezone=True), nullable=False,
                        server_default=func.now())
    updated_at = Column(TIMESTAMP(timezone=True), nullable=False,
                        server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        # UNA configuración por box (espejo de la 113).
        UniqueConstraint("tenant_id", name="uq_cobro_sistema_config_tenant"),
        CheckConstraint("dia_cobro BETWEEN 1 AND 31",
                        name="ck_cobro_sistema_config_dia_cobro"),
    )

    def __repr__(self):
        return (f"<CobroSistemaConfig(tenant_id={self.tenant_id}, "
                f"activo={self.activo}, dia_cobro={self.dia_cobro}, "
                f"desde_periodo='{self.desde_periodo}')>")


class CobroSistemaPago(Base):
    """Un mes de la mensualidad del sistema ya pagado por el box."""

    __tablename__ = "cobro_sistema_pagos"

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey(
        "tenants.id", ondelete="CASCADE"), nullable=False)
    # `periodo`: el mes cobrado ('YYYY-MM').
    periodo = Column(String(7), nullable=False)
    monto_clp = Column(Integer, nullable=True)
    # `pagado_en`: cuándo se registró el pago (no es la fecha de la
    # transferencia: el dueño lo registra cuando la ve).
    pagado_en = Column(TIMESTAMP(timezone=True), nullable=False,
                       server_default=func.now())
    # `registrado_por`: quién lo registró (SET NULL: dar de baja al usuario no
    # borra el registro del pago).
    registrado_por = Column(Integer, ForeignKey(
        "usuarios.id", ondelete="SET NULL"), nullable=True)

    __table_args__ = (
        # UN pago por box y mes (red contra dos clics simultáneos).
        UniqueConstraint("tenant_id", "periodo",
                         name="uq_cobro_sistema_pagos_periodo"),
        Index("ix_cobro_sistema_pagos_tenant", "tenant_id"),
    )

    def __repr__(self):
        return (f"<CobroSistemaPago(tenant_id={self.tenant_id}, "
                f"periodo='{self.periodo}', monto_clp={self.monto_clp})>")
