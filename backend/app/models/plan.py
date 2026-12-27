"""
Modelo SQLAlchemy para la tabla planes
"""
from sqlalchemy import Column, Integer, String, Boolean, ForeignKey, Index, text
from sqlalchemy.dialects.postgresql import TIMESTAMP
from sqlalchemy.sql import func

from app.db.database import Base


class Plan(Base):
    __tablename__ = "planes"

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey(
        "tenants.id", ondelete="CASCADE"), nullable=False)
    nombre = Column(String(100), nullable=False)
    creditos = Column(Integer, nullable=True)      # NULL = ilimitado
    es_ilimitado = Column(Boolean, nullable=False, default=False)
    genero = Column(String(20), nullable=True)
    # ── Restricción por disciplina (migración 103) ──
    # NULL = el plan permite reservar cualquier disciplina (comportamiento de
    # siempre). Un id = sólo permite reservar clases de esa disciplina (p. ej.
    # Musculación u Open Box). La reserva elige, entre los planes vigentes del
    # alumno, el que corresponde a la disciplina de la clase.
    disciplina_id = Column(Integer, ForeignKey(
        "disciplinas.id", ondelete="SET NULL"), nullable=True)
    es_estudiante = Column(Boolean, nullable=False, default=False)
    requiere_certificado_estudiante = Column(
        Boolean, nullable=False, default=False)
    precio_clp = Column(Integer, nullable=False)
    duracion_dias = Column(Integer, nullable=False, default=30)
    activo = Column(Boolean, nullable=False, default=True)
    # ── Comparación de ahorro contra un plan MENSUAL (planes de larga duración) ──
    # FK a otro plan del MISMO box; `ON DELETE SET NULL` para que borrar el mensual
    # no rompa el plan largo (el badge simplemente deja de mostrarse). El ahorro NO
    # se guarda: se recalcula con los precios vigentes de los dos planes.
    plan_referencia_id = Column(Integer, ForeignKey(
        "planes.id", ondelete="SET NULL"), nullable=True)
    # ── Plan EXTENDIDO (trimestral / semestral / anual) ────────────────────────
    # NULL = plan normal. 3, 6 o 12 = plan extendido: `plan_referencia_id` apunta
    # al plan base de la grilla, `duracion_dias` = periodo_meses * 30 y `creditos`
    # son las clases POR CICLO (las clases por mes del plan base). El precio
    # (`precio_clp`) es el total del periodo, fijado por el admin.
    periodo_meses = Column(Integer, nullable=True)
    # ── ¿Es una membresía COMERCIAL? ──
    # `false` = el plan se materializa como suscripción para habilitar el acceso, pero NO cuenta
    # como cliente: lo excluyen MRR, retención, cohortes, "vigentes", churn y el dataset del ML
    # (`shared.estados.sql_plan_comercial()`, migración 037). Hoy: el "Pase de regreso" de
    # Fidelización. El plan "Prueba" sigue en `true` (no se movió ninguna métrica a propósito).
    es_comercial = Column(Boolean, nullable=False, default=True)
    # ── Plan SOLO POR OFERTA (promociones por oferta, migracion 107) ──────────
    # `false` = plan normal (lo ve todo el mundo que cumpla el resto de las
    # reglas). `true` = plan PROMO: en `GET /planes` y en `GET /planes/{id}` lo
    # ve UNICAMENTE el alumno que tiene una OFERTA PENDIENTE de ESE plan en su
    # box (`services/ofertas_plan.filtro_plan_visible`); el resto de los alumnos
    # y cualquier listado publico no lo ven. El staff (admin/coach) lo ve igual
    # que siempre. Asi la pantalla de compra del alumno encuentra el plan de su
    # oferta y puede cobrarlo sin exponer la promo a todo el box.
    solo_oferta = Column(Boolean, nullable=False, default=False,
                         server_default="false")
    # ── Plan de prueba (registro de alumno nuevo) ──
    primera_clase_tomada = Column(Boolean, nullable=False, default=False)
    created_at = Column(TIMESTAMP(timezone=True),
                        nullable=False, server_default=func.now())

    # ── Un nombre de plan por box ──
    # UNIQUE porque dos planes con el mismo nombre en el mismo box son el mismo plan dos veces, y
    # porque es lo que respalda el `ON CONFLICT (tenant_id, nombre) DO NOTHING` con el que
    # `beneficios_service._crear_plan_del_pase` crea (una sola vez) el plan del pase. Hasta la
    # migración 040 ese "si no existe, créalo" se serializaba a mano con un `FOR UPDATE` del box.
    # El NOMBRE del índice es el MISMO que crea esa migración (`CREATE UNIQUE INDEX CONCURRENTLY
    # planes_tenant_nombre`): el seed de TEST y los drills arman el esquema con `create_all()`
    # (run_setup_test_db.py) y un nombre distinto dejaría dos objetos para la misma regla.
    __table_args__ = (
        Index('planes_tenant_nombre', 'tenant_id', 'nombre', unique=True),
        Index('ix_planes_disciplina_id', 'disciplina_id'),
        # Un solo plan extendido ACTIVO por (box, plan base, periodo). Los planes
        # normales y los legados (periodo_meses NULL) quedan fuera del índice.
        Index(
            'uq_planes_extendidos_activo',
            'tenant_id', 'plan_referencia_id', 'periodo_meses',
            unique=True,
            postgresql_where=text("periodo_meses IS NOT NULL AND activo"),
        ),
    )

    def __repr__(self):
        return f"<Plan(id={self.id}, nombre='{self.nombre}')>"
