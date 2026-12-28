"""
Modelo SQLAlchemy para la tabla usuarios
"""
from sqlalchemy import (Column, Integer, Float, String, Boolean, Date,
                        ForeignKey, Enum as SQLEnum, SmallInteger, Index,
                        CheckConstraint, Numeric, text)
from sqlalchemy.dialects.postgresql import TIMESTAMP
from sqlalchemy.sql import func
import enum

from app.db.database import Base


class RolUsuario(str, enum.Enum):
    """Enum para los roles de usuario"""
    alumno = "alumno"
    coach = "coach"
    administrador = "administrador"


class Usuario(Base):
    """
    Modelo de Usuario
    Representa a los usuarios del sistema (alumnos, coaches, administradores)
    """
    __tablename__ = "usuarios"

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey(
        "tenants.id", ondelete="CASCADE"), nullable=False)
    rut = Column(String(12), nullable=True)
    # nullable desde la migración 091: el alta por el link de activación de BoxMagic no
    # exige RUT (el padrón no copia los datos del Excel y el alumno lo completa
    # después). El UNIQUE `uq_rut_por_tenant` se mantiene: en Postgres cada NULL es
    # distinto, así que varios alumnos sin RUT conviven en el mismo box sin chocar.
    nombre = Column(String(150), nullable=False)
    telefono = Column(String(20), nullable=True)
    correo = Column(String(150), nullable=False)
    password_hash = Column(String(255), nullable=False)
    rol = Column(SQLEnum(RolUsuario, name="rol_usuario"),
                 nullable=False, default=RolUsuario.alumno)
    activo = Column(Boolean, nullable=False, default=True)
    # ── Flujo de registro/activación de alumno nuevo ──
    estado = Column(String(20), nullable=False, default="activo")
    # 'pendiente_activacion' | 'activo' | 'rechazado'
    # ── Cuentas que NO son alumnas reales (administradores, testers, demo) ──
    # Las métricas de KPIs (MRR, alumnos activos, ARPU, LTV, cohortes, Excel)
    # excluyen `es_prueba = true`. Default false: ninguna fila existente cambia.
    es_prueba = Column(Boolean, nullable=False, default=False,
                       server_default=text("false"))
    # ── Descuento por convenio (migración 102) ────────────────────────────────
    # Porcentaje exacto (0..100) que el box acordó con el alumno/empresa. Se
    # guarda con 4 decimales (p. ej. 16,6667 %) y se muestra redondeado (17 %).
    # NULL = sin convenio. El precio de compra se calcula en el backend con
    # ROUND(precio_lista * (100 - pct) / 100).
    descuento_convenio_pct = Column(Numeric(7, 4), nullable=True)
    # ── Reactivación (correo "sin plan") ──
    # Opt-out específico de ESTE tipo de notificación (no de todas): si False,
    # no se le envían correos de reactivación aunque siga sin plan.
    acepta_correo_reactivacion = Column(Boolean, nullable=False, default=True)
    cambiar_password_al_login = Column(Boolean, nullable=False, default=False)
    # Timestamp de envío del correo de activación en la migración BoxMagic
    # (NULL = no enviado aún). Es también la señal de que el alumno viene de esa
    # migración y no del alta pública normal (migración 077).
    correo_migracion_enviado_en = Column(TIMESTAMP(timezone=True), nullable=True)
    peso_kg = Column(Float, nullable=True)
    estatura_cm = Column(Integer, nullable=True)
    genero = Column(String(10), nullable=True)
    fecha_nacimiento = Column(Date, nullable=True)
    # ── Aceptaciones del alta pública (T&C + declaración de salud) ──────────
    # NULL en alumnos existentes; se completan en `registrar_alumno_nuevo`.
    # Se guarda CUÁNDO y QUÉ VERSIÓN aceptó (auditoría de consentimiento).
    acepta_tyc_en = Column(TIMESTAMP(timezone=True), nullable=True)
    acepta_tyc_version = Column(String(20), nullable=True)
    acepta_salud_en = Column(TIMESTAMP(timezone=True), nullable=True)
    acepta_salud_version = Column(String(20), nullable=True)
    # ── D3 (2026-10-28): nivel de atleta PERSISTIDO ──────────────────────────
    # Lo escribe `nivel_service.recalcular_nivel` (POST/PUT/DELETE de RM, cambios de
    # peso/género, job nocturno y auto-sanación al leer). NULL en un eje = "Sin datos",
    # NO "Principiante": el eje no publica (D1 exige >=2 movimientos clasificables).
    nivel_fuerza = Column(String(20), nullable=True)
    nivel_gimnastico = Column(String(20), nullable=True)
    nivel_atleta = Column(String(20), nullable=True)      # el menor de los ejes publicados
    nivel_movs_fuerza = Column(SmallInteger, nullable=True)
    nivel_movs_gimnasia = Column(SmallInteger, nullable=True)
    nivel_confianza = Column(String(10), nullable=True)   # alta | media | baja | sin_datos
    nivel_calculado_en = Column(TIMESTAMP(timezone=True), nullable=True)
    nivel_version = Column(String(10), nullable=True)     # regla usada (anti-staleness)
    # ── Churn / KPIs: fecha en que el alumno se dio de baja (NULL = activo) ──
    fecha_baja = Column(TIMESTAMP(timezone=True), nullable=True)
    # ── Baja DIFERIDA (migración 097) ────────────────────────────────────────
    # Instante en que la baja se hace efectiva. Se llena al dar de baja a un ALUMNO
    # con plan vigente = `fecha_expiracion` de su última suscripción con acceso.
    # NULL = sin baja programada. Mientras esté seteado el alumno SIGUE
    # `estado='activo'` (login y acceso intactos); el job diario
    # (`maintenance/ejecutar_bajas_programadas.py`) lo pasa a baja cuando el día ya
    # pasó. Coach/staff se dan de baja en el acto (no se programa).
    baja_programada_en = Column(TIMESTAMP(timezone=True), nullable=True)
    # ── Retención de datos (B8, migración 065) ──────────────────────────────
    # CUÁNDO se anonimizó la fila (nombre/correo/teléfono/RUT reemplazados por el
    # Cron Job `retencion_cloud` a los 12 meses de la baja). NULL = todavía no se
    # anonimizó (incluye a todo el que sigue activo). Es la marca de idempotencia
    # del job: sin ella cada corrida volvería a reescribir las mismas filas.
    anonimizado_en = Column(TIMESTAMP(timezone=True), nullable=True)
    # ── ORIGEN DE ADQUISICIÓN del alumno nuevo (landing pública) ────────────────
    # Datos CRUDOS e INMUTABLES: se escriben UNA vez al registrarse (alta pública
    # y `completar_activacion`) y NO se editan después. NULL en staff.
    #   origen_adquisicion: 'migracion' | 'instagram' | 'facebook' | 'referido' | 'directo'
    #   canal_entrada:      'instagram' | 'facebook' | 'directo' (por dónde llegó el link)
    #   campana:            texto corto opcional (ej. promo-diciembre)
    # Las reglas (prioridad, lista blanca, regex de campaña) viven en
    # `services/origen_adquisicion.py`; acá sólo se persisten.
    origen_adquisicion = Column(String(20), nullable=True)
    canal_entrada = Column(String(20), nullable=True)
    campana = Column(String(60), nullable=True)
    # ── Quién dio de alta al usuario desde el panel (migración 109) ─────────────
    # FK a la MISMA tabla (`usuarios.id`): el administrador que creó la cuenta con
    # `POST /usuarios/`. NULL = alta anterior a la columna, registro público del
    # alumno o cualquier camino que no sea ese endpoint. `SET NULL`: borrar al
    # administrador no borra al alumno ni su historia.
    # Usuario no declara `relationship()` (están comentadas más abajo), así que la
    # FK a sí misma no vuelve ambiguo ningún mapeo; si alguna vez se agrega una
    # relación, va con `foreign_keys` explícito.
    creado_por = Column(Integer, ForeignKey(
        "usuarios.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(TIMESTAMP(timezone=True),
                        nullable=False, server_default=func.now())

    # ── Índices ─────────────────────────────────────────────────────────────
    __table_args__ = (
        # Índice PARCIAL del job de retención (migración 065): barre sólo bajas
        # sin anonimizar. Declarado acá para que `create_all` de TEST y PROD
        # coincidan (el nombre es el mismo en los dos lados).
        Index("ix_usuarios_bajas_por_anonimizar", "fecha_baja",
              postgresql_where=text("anonimizado_en IS NULL")),
        # Métricas "alumnos nuevos por origen" (Landing/KPIs/Marketing): filtrar
        # por box y agrupar por origen en un solo índice.
        Index("ix_usuarios_tenant_origen_adquisicion",
              "tenant_id", "origen_adquisicion"),
        CheckConstraint(
            "descuento_convenio_pct IS NULL OR "
            "(descuento_convenio_pct >= 0 AND descuento_convenio_pct <= 100)",
            name="ck_usuarios_descuento_convenio_pct",
        ),
    )

    # Relaciones
    # tenant = relationship("Tenant", back_populates="usuarios")
    # suscripciones = relationship("Suscripcion", back_populates="usuario")
    # reservas = relationship("Reserva", back_populates="usuario")

    def __repr__(self):
        return f"<Usuario(id={self.id}, nombre='{self.nombre}', rol='{self.rol}')>"
