"""Reglas del CERTIFICADO DE ESTUDIANTE (puras: sin Mercado Pago, sin HTTP).

REGLAS DE NEGOCIO (no se cambian acá, se codifican)

  A. La PRIMERA compra de un plan de estudiante pide el certificado y se cobra normal
     (un solo pago); la solicitud queda con el certificado "pendiente de revisión".
  B. El certificado llega al admin como pendiente, con aviso en la campana.
  C. El COBRO AUTOMÁTICO de un plan de estudiante sólo se crea cuando el admin YA
     aprobó el certificado: antes, nunca se abre una autorización en Mercado Pago.
  D. Próxima compra de un plan de estudiante, según el ÚLTIMO certificado:
       * aprobado                 → permitida
       * pendiente con ≤ 48 h     → permitida (gracia mientras el admin mira)
       * pendiente con > 48 h     → BLOQUEADA (el admin lo ve "Vencido")
       * rechazado                → BLOQUEADA
       * nunca subió certificado  → permitida (primera vez)
  E. Bloqueada = no puede comprar planes de ESTUDIANTE. Los planes normales no se
     tocan: la regla sólo se consulta cuando `planes.requiere_certificado_estudiante`.
  F. Si el admin rechaza el certificado y el alumno tiene un cobro automático de un
     plan de estudiante, se cancela en MP (eso vive en la API, no acá).
  G. El plazo es FIJO: 48 horas (`HORAS_VIGENCIA_PENDIENTE`). Este módulo no programa
     nada ni mira el reloj por su cuenta: `ahora` se inyecta.

QUÉ ES "EL ÚLTIMO CERTIFICADO"
La fila de `solicitudes_planes` (con `certificado_estudiante_url`) más reciente del
alumno. Las funciones leen tres atributos y NO tocan la base:

  * `certificado_estado`    -> "pendiente" | "aprobado" | "rechazado" (NULL = histórico)
  * `certificado_subido_en` -> cuándo lo subió (NULL = histórico: se usa `created_at`)
  * `created_at`            -> respaldo del anterior

`ultimo_certificado=None` significa "nunca subió certificado".
"""
from datetime import datetime, timezone
from typing import Optional

from app.utils.santiago import ahora_santiago

# Estados posibles de `solicitudes_planes.certificado_estado` (migración 099).
PENDIENTE = "pendiente"
APROBADO = "aprobado"
RECHAZADO = "rechazado"
ESTADOS = (PENDIENTE, APROBADO, RECHAZADO)

# Regla G: plazo FIJO de gracia mientras el admin revisa.
HORAS_VIGENCIA_PENDIENTE = 48

# Resultados de `estado_compra_plan_estudiante`.
PERMITIDA = "permitida"
PERMITIDA_PRIMERA_VEZ = "permitida_primera_vez"
BLOQUEADA_PENDIENTE_VENCIDA = "bloqueada_pendiente_vencida"
BLOQUEADA_RECHAZADA = "bloqueada_rechazada"

BLOQUEADAS = (BLOQUEADA_PENDIENTE_VENCIDA, BLOQUEADA_RECHAZADA)

# Estado que ve el ADMIN en la cola (incluye el "Vencido", que no se guarda: se
# deriva de las 48 h, así no hace falta un cron — regla G).
VISTA_VENCIDO = "vencido"

# Mensajes en TUTEO para el alumno (los usa la API en el 403 y el front tal cual).
MENSAJES_BLOQUEO = {
    BLOQUEADA_PENDIENTE_VENCIDA: (
        "Tu certificado de estudiante está en revisión y pasaron más de 48 horas: no "
        "podemos venderte un plan de estudiante hasta que el admin lo revise. Puedes "
        "contratar planes normales."),
    BLOQUEADA_RECHAZADA: (
        "Tu certificado de estudiante no fue aprobado. Puedes contratar planes "
        "normales."),
}
MENSAJE_COBRO_AUTOMATICO = (
    "Solo puedes activar el cobro automático cuando el admin apruebe tu certificado "
    "de estudiante.")

# Tipo del aviso al admin en la campana del panel. `notificaciones.tipo` es
# VARCHAR(20): el nombre pedido ("certificado_por_revisar") son 22 caracteres y no
# entra, así que va en la forma corta (19).
TIPO_AVISO_CERTIFICADO = "certificado_revisar"


def mensaje_aviso_admin(*, alumno: str, plan: str, solicitud_id: int) -> str:
    """Aviso de la campana del admin: quién subió el certificado y dónde revisarlo."""
    return (f"🎓 {alumno} subió su certificado de estudiante para {plan} "
            f"(solicitud #{solicitud_id}): revísalo en Pendientes → Solicitudes.")


def marcar_pendiente(solicitud, ahora: Optional[datetime] = None):
    """Deja la solicitud con el certificado PENDIENTE de revisión (reglas A y B).

    Escribe `certificado_estado` y arranca el reloj de las 48 h
    (`certificado_subido_en`). No commitea y no avisa: eso lo hace el llamador.
    """
    solicitud.certificado_estado = PENDIENTE
    solicitud.certificado_subido_en = _momento(ahora) or ahora_santiago()
    return solicitud


def ultimo_certificado_de_alumno(db, *, tenant_id: int, alumno_id: int):
    """La solicitud MÁS RECIENTE del alumno que trae certificado (o `None`).

    Es la ÚNICA función de este módulo que toca la base; las reglas de arriba son
    puras y se prueban sin sesión. El import del modelo va acá dentro para que el
    módulo se pueda importar (y testear) sin la app de base de datos.
    """
    from app.models.solicitud_plan import SolicitudPlan

    return (
        db.query(SolicitudPlan)
        .filter(
            SolicitudPlan.tenant_id == tenant_id,
            SolicitudPlan.alumno_id == alumno_id,
            SolicitudPlan.certificado_estudiante_url.isnot(None),
        )
        .order_by(
            SolicitudPlan.certificado_subido_en.desc().nullslast(),
            SolicitudPlan.created_at.desc().nullslast(),
            SolicitudPlan.id.desc(),
        )
        .first()
    )


def resultado_compra_plan(db, *, tenant_id: int, alumno_id: int, plan,
                          ahora: Optional[datetime] = None) -> str:
    """La regla D aplicada a UN plan concreto, lista para la API ('' = no aplica).

    Atajo de una sola consulta para las puertas de compra: si el plan no pide
    certificado devuelve `""` y no se consulta nada; si lo pide, devuelve el
    resultado de `estado_compra_plan_estudiante` con el ÚLTIMO certificado del
    alumno. La usan `/solicitudes/solicitar` (transferencia) y es la MISMA regla que
    aplican `/pagos/membresia` y `/pagos/suscripcion` (esos dos, además, miran el
    cobro automático con el mismo `ultimo_certificado_de_alumno`).

    Cada API traduce el resultado a su respuesta (403 con `mensaje_bloqueo()`).
    """
    if plan is None or not getattr(plan, "requiere_certificado_estudiante", False):
        return ""
    ultimo = ultimo_certificado_de_alumno(
        db, tenant_id=tenant_id, alumno_id=alumno_id)
    return estado_compra_plan_estudiante(ultimo, ahora or ahora_santiago())


def _estado(certificado) -> Optional[str]:
    """`certificado_estado` normalizado (`None` si la fila no lo trae)."""
    if certificado is None:
        return None
    estado = getattr(certificado, "certificado_estado", None)
    texto = str(getattr(estado, "value", estado) or "").strip().lower()
    return texto or None


def _momento(valor) -> Optional[datetime]:
    """Aware en UTC (los TIMESTAMP de la base vienen con tz; por si acaso)."""
    if not isinstance(valor, datetime):
        return None
    if valor.tzinfo is None:
        return valor.replace(tzinfo=timezone.utc)
    return valor


def subido_en(certificado) -> Optional[datetime]:
    """Cuándo subió el certificado (`certificado_subido_en`, o `created_at` histórico)."""
    if certificado is None:
        return None
    return (_momento(getattr(certificado, "certificado_subido_en", None))
            or _momento(getattr(certificado, "created_at", None)))


def horas_desde_subida(certificado, ahora: Optional[datetime] = None) -> Optional[float]:
    """Horas transcurridas desde que se subió (`None` si no hay fecha)."""
    momento = subido_en(certificado)
    if momento is None:
        return None
    ahora = _momento(ahora) or ahora_santiago()
    return (ahora - momento).total_seconds() / 3600.0


def pendiente_vencida(certificado, ahora: Optional[datetime] = None) -> bool:
    """¿Es un `pendiente` que ya pasó las 48 h de gracia? (reglas D y G)

    Sin fecha de subida se considera VENCIDO: es la opción conservadora (si no se
    puede probar que está dentro del plazo, no se regala la compra).
    """
    if _estado(certificado) not in (PENDIENTE, None):
        return False
    horas = horas_desde_subida(certificado, ahora)
    if horas is None:
        return True
    return horas > HORAS_VIGENCIA_PENDIENTE


def estado_compra_plan_estudiante(ultimo_certificado,
                                  ahora: Optional[datetime] = None) -> str:
    """¿Puede COMPRAR un plan de estudiante, según su último certificado? (regla D)

    Devuelve uno de los cuatro resultados. Un `pendiente` de 48 h o menos sigue
    permitido (gracia); pasadas las 48 h queda bloqueado hasta que el admin lo revise.
    """
    if ultimo_certificado is None:
        return PERMITIDA_PRIMERA_VEZ
    estado = _estado(ultimo_certificado)
    if estado == APROBADO:
        return PERMITIDA
    if estado == RECHAZADO:
        return BLOQUEADA_RECHAZADA
    # `pendiente` (o un histórico sin estado, que se trata como pendiente).
    if pendiente_vencida(ultimo_certificado, ahora):
        return BLOQUEADA_PENDIENTE_VENCIDA
    return PERMITIDA


def puede_cobro_automatico_estudiante(ultimo_certificado) -> bool:
    """¿Se puede abrir el cobro automático de un plan de estudiante? (regla C)

    Sólo con el certificado **aprobado**. Sin certificado, pendiente (aunque esté
    dentro de las 48 h) o rechazado, jamás: la autorización de Mercado Pago no se
    crea ni se le manda al alumno.
    """
    return _estado(ultimo_certificado) == APROBADO


def esta_bloqueada(resultado: str) -> bool:
    """¿El resultado de `estado_compra_plan_estudiante` impide la compra? (regla E)"""
    return resultado in BLOQUEADAS


def mensaje_bloqueo(resultado: str) -> Optional[str]:
    """Texto en tuteo para el alumno (`None` si no está bloqueada)."""
    return MENSAJES_BLOQUEO.get(resultado)


def estado_visible(ultimo_certificado, ahora: Optional[datetime] = None) -> Optional[str]:
    """Estado que muestra el ADMIN: pendiente / aprobado / rechazado / **vencido**.

    "Vencido" no se guarda: es un `pendiente` que pasó las 48 h, derivado al vuelo.
    """
    if ultimo_certificado is None:
        return None
    estado = _estado(ultimo_certificado)
    if estado is None:
        return VISTA_VENCIDO if pendiente_vencida(ultimo_certificado, ahora) else PENDIENTE
    if estado == PENDIENTE and pendiente_vencida(ultimo_certificado, ahora):
        return VISTA_VENCIDO
    return estado
