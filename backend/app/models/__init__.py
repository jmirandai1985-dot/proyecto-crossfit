"""
Módulo de modelos SQLAlchemy
"""
from app.models.tenant import Tenant
from app.models.usuario import Usuario, RolUsuario
from app.models.wod import Wod, EstadoWod
from app.models.wod_movimiento import WodMovimiento
from app.models.wod_bloque import WodBloque
from app.models.wod_resultado import WodResultado
from app.models.notificacion import Notificacion
from app.models.notificacion_enviada import NotificacionEnviada
from app.models.movimiento import Movimiento
from app.models.plan import Plan
from app.models.pago import Pago, PagoEvento
# Deuda de un plan cargado con "Paga despues" (migracion 106). Se importa aca
# para que `create_all()` (TEST) y Alembic la conozcan igual que al resto.
from app.models.pago_diferido import PagoDiferido
# Oferta de un plan promo a un alumno (promociones por oferta, migracion 107).
# Se importa aca para que `create_all()` (TEST) y Alembic la conozcan igual que
# al resto.
from app.models.oferta_plan import OfertaPlan
from app.models.suscripcion import Suscripcion
from app.models.cobertura_emergencia import CoberturaEmergencia
from app.models.transaccion_financiera import TransaccionFinanciera
from app.models.configuracion import ConfiguracionNegocio
from app.models.clase import Clase
from app.models.coach_disciplina import CoachDisciplina
from app.models.disciplina import Disciplina
from app.models.historial_rm import HistorialRM
from app.models.horario_base import HorarioBase
from app.models.horario_coach import HorarioCoach
from app.models.pedido import Pedido
from app.models.producto import Producto, ProductoImagen, ProductoVariante
from app.models.reserva import Reserva
from app.models.suspension_plan import SuspensionPlan
from app.models.promocion_recuperacion import PromocionRecuperacion
from app.models.candidato_boxmagic import CandidatoBoxmagic
from app.models.archivo_retencion import (
    AsistenciaArchivo, ReservaArchivo, RetencionBloqueo,
)
from app.models.retencion import RetencionAlumno
from app.models.solicitud_plan import SolicitudPlan
from app.models.asistencia import Asistencia
from app.models.hito_alumno import HitoAlumno
from app.models.auditoria import Auditoria
from app.models.password_reset_token import PasswordResetToken
from app.models.token_migracion_boxmagic import TokenMigracionBoxmagic
from app.models.beneficio import Beneficio, EstadoBeneficio, TipoBeneficio
from app.models.aviso_marketing import AvisoMarketing
# Mensualidad del sistema (migración 113): lo que el box le paga al dueño.
# Se importa aca para que `create_all()` (TEST) y Alembic las conozcan igual
# que al resto.
from app.models.cobro_sistema import CobroSistemaConfig, CobroSistemaPago
from app.models.referidos import (
    CodigoReferido, ConfiguracionReferidos, CreditoReferido,
    EstadoCreditoReferido, EstadoInvitacion, EstadoPromocionDetectada,
    EstadoReferido, Invitacion, MotorPremios, OrigenInvitacion,
    PeriodoPromocion, PremioTramoCiclo, PromocionReferidos,
    PromocionReferidosDetectada, ReferidoAplicado, TarjetaReferidos,
    TipoPremio, TramoReferido,
)

__all__ = ["Tenant", "Usuario", "RolUsuario",
           "Wod", "EstadoWod", "WodMovimiento", "WodBloque", "WodResultado", "Notificacion",
           "NotificacionEnviada",
           "Movimiento", "Plan", "PagoDiferido", "OfertaPlan", "Suscripcion", "CoberturaEmergencia",
           "TransaccionFinanciera", "ConfiguracionNegocio",
           "Clase", "CoachDisciplina", "Disciplina", "HistorialRM",
           "HorarioBase", "HorarioCoach", "Pedido", "Producto",
           "ProductoImagen", "ProductoVariante", "Reserva", "SuspensionPlan",
           "PromocionRecuperacion",
           "CandidatoBoxmagic",
           "AsistenciaArchivo", "ReservaArchivo", "RetencionBloqueo",
           "RetencionAlumno", "SolicitudPlan", "Asistencia", "HitoAlumno",
           "Auditoria", "PasswordResetToken", "TokenMigracionBoxmagic",
           "Beneficio", "EstadoBeneficio",
           "TipoBeneficio", "AvisoMarketing",
           "CobroSistemaConfig", "CobroSistemaPago",
           "Invitacion", "OrigenInvitacion", "EstadoInvitacion",
           "CodigoReferido", "ReferidoAplicado", "EstadoReferido",
           "CreditoReferido", "EstadoCreditoReferido",
           "ConfiguracionReferidos", "PromocionReferidos",
           "PeriodoPromocion", "TipoPremio", "PromocionReferidosDetectada",
           "EstadoPromocionDetectada", "TarjetaReferidos",
           "MotorPremios", "TramoReferido", "PremioTramoCiclo"]
