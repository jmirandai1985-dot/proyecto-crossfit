"""
Esquemas Pydantic de los endpoints del Sistema de Referidos (Fase 3a).

Sólo se valida la FORMA de lo que viaja por HTTP; las reglas de negocio (código
existente/activo, anti-auto-referido, una sola aplicación por alumno) viven en
`app/services/referidos_service.py` y las consultas en
`app/api/v1/referidos.py`.

`extra="forbid"` en los cuerpos es parte de la seguridad: el invitado NO puede
mandar un `usuario_id` para aplicar el código a otra persona (el usuario sale
siempre del token) ni colar campos que el contrato no define.
"""
from datetime import date, datetime
from decimal import Decimal

from pydantic import (BaseModel, ConfigDict, EmailStr, Field, field_validator,
                      model_validator)

from app.models.referidos import PeriodoPromocion, TipoPremio


class ValidarCodigoRequest(BaseModel):
    """Cuerpo de `POST /referidos/validar-codigo`: el código que compartió el invitador.

    El largo máximo es el de la columna (`codigos_referido.codigo` es
    `varchar(20)`). No se exige el patrón `JPERE234` a propósito: un código con
    formato raro pero inexistente igual tiene que responder "no existe" (400),
    no un 422 que confunda al alumno.
    """

    codigo: str = Field(
        ..., min_length=1, max_length=20,
        description="Código de referido (se normaliza a mayúsculas y sin espacios).")

    model_config = ConfigDict(extra="forbid")


class MiCodigoOut(BaseModel):
    """Respuesta de `GET /referidos/mi-codigo`: el código del alumno autenticado."""

    codigo: str
    activo: bool
    fecha_creacion: datetime


class ValidarCodigoOut(BaseModel):
    """Respuesta de `POST /referidos/validar-codigo` cuando el código es válido."""

    valido: bool
    codigo: str
    referido_id: int
    estado: str
    mensaje: str


# ── Invitaciones alumno → alumno (migración 054) ─────────────────────────────

class InvitarAlumnoRequest(BaseModel):
    """Cuerpo de `POST /referidos/invitaciones`: el correo del amigo.

    `extra="forbid"`: el invitador NO manda su código ni su `usuario_id` (salen
    del token) ni el token del link (lo genera el backend). El máximo es el de
    `invitaciones.correo_prospecto` (`varchar(150)`), igual que el alta.
    """

    correo: EmailStr = Field(
        ..., max_length=150,
        description="Correo del amigo que recibirá la invitación.")

    model_config = ConfigDict(extra="forbid")


class InvitacionEnviadaOut(BaseModel):
    """Respuesta de `POST /referidos/invitaciones`.

    `enlace` incluye el `token_rastreo`: el alumno puede reenviarlo por su
    cuenta (WhatsApp, etc.) sin que el backend genere otra invitación.
    """

    id: int
    correo_prospecto: str
    codigo: str
    token_rastreo: str
    enlace: str
    estado: str
    fecha_envio: datetime


class MiInvitacionOut(BaseModel):
    """Respuesta de `GET /referidos/mi-invitacion`.

    `codigo=None` (con el resto en `None`) significa que ningún alumno invitó a
    este usuario: es un 200, no un 404, porque es un estado normal del alumno
    (y el front simplemente no prellena el campo).
    """

    codigo: str | None
    nombre_invitador: str | None = None
    estado: str | None = None
    fecha_registro: datetime | None = None


class ConfiguracionReferidosUpdate(BaseModel):
    """Cuerpo de `PUT /referidos/configuracion` (sólo admin).

    Los porcentajes son 0..100 con hasta 2 decimales: es el rango del CHECK de
    la tabla y del `Numeric(5, 2)`. Pydantic rechaza con 422 antes de tocar la
    BD, así que un -1 o un 100.01 nunca llega al UPDATE.
    """

    porcentaje_descuento_invitado: Decimal = Field(
        ..., ge=0, le=100, max_digits=5, decimal_places=2,
        description="% de descuento para el invitado (0-100).")
    porcentaje_descuento_invitador: Decimal = Field(
        ..., ge=0, le=100, max_digits=5, decimal_places=2,
        description="% de descuento para el invitador (0-100).")
    activo: bool = Field(
        ..., description="Apaga o enciende el programa sin borrar la configuración.")

    model_config = ConfigDict(extra="forbid")


class ConfiguracionReferidosOut(BaseModel):
    """Respuesta de GET/PUT `/referidos/configuracion`.

    `configurada=False` significa que el box todavía no tiene fila y se están
    devolviendo los defaults (0% / inactivo); en ese caso GET no crea nada.
    """

    porcentaje_descuento_invitado: float
    porcentaje_descuento_invitador: float
    activo: bool
    configurada: bool


# ── La tarjeta FIJA del carrusel ("Invita y Gana") ──────────────────────────

# Límites de los campos de la tarjeta. ESPEJO en el frontend
# (`utils/referidos.js: MAX_*_TARJETA`) y en las columnas de `tarjeta_referidos`:
# los tres lados tienen que decir lo mismo o un texto "válido" en el panel
# explotaría al guardar. `test_referidos_tarjeta_unit.py` compara los defaults
# del servicio contra estos máximos.
TARJETA_TITULO_MAX = 80
TARJETA_TEXTO_MAX = 300
TARJETA_CTA_MAX = 40


class TarjetaReferidosOut(BaseModel):
    """Respuesta de GET/PUT `/referidos/tarjeta`.

    Siempre trae el copy EFECTIVO (nunca `null`): el backend resuelve los
    defaults, así el alumno no tiene que conocerlos. `personalizada=False`
    significa que el box no guardó ningún texto propio (o no tiene fila).
    """

    titulo: str
    texto: str
    cta: str
    visible: bool
    personalizada: bool


class TarjetaReferidosUpdate(BaseModel):
    """Cuerpo de `PUT /referidos/tarjeta` (sólo admin).

    `null` (o un texto en blanco) en `titulo`/`texto`/`cta` significa "volver al
    default de ese campo": el botón "Restablecer" del panel manda los tres en
    `null` y no hace falta un endpoint aparte. `visible` es obligatorio a
    propósito: apagar la tarjeta es una decisión explícita, nunca un efecto
    colateral de guardar un texto.
    """

    titulo: str | None = Field(
        None, max_length=TARJETA_TITULO_MAX,
        description="Título de la tarjeta; null = texto por defecto.")
    texto: str | None = Field(
        None, max_length=TARJETA_TEXTO_MAX,
        description="Texto de la tarjeta; null = texto por defecto.")
    cta: str | None = Field(
        None, max_length=TARJETA_CTA_MAX,
        description="Texto del botón; null = texto por defecto.")
    visible: bool = Field(
        ..., description="false oculta la tarjeta del carrusel (el programa sigue).")

    model_config = ConfigDict(extra="forbid")

    @field_validator("titulo", "texto", "cta")
    @classmethod
    def _vacio_es_default(cls, valor: str | None) -> str | None:
        """Recorta y convierte el blanco en `None` (= usar el default)."""
        if valor is None:
            return None
        return valor.strip() or None


# ── Fase 5: promociones por volumen ──────────────────────────────────────────

def _normalizar_valor_premio(tipo: TipoPremio,
                             valor: Decimal | None) -> Decimal | None:
    """Regla ÚNICA del valor del premio según su tipo.

    La usan las promociones por umbral (Fase 5) y los tramos (Parte C): el
    premio es el MISMO concepto en los dos motores y no puede validarse distinto
    según la pantalla que lo creó.

      * `mes_gratis`      → no usa valor (se normaliza a `None`: son 30 días);
      * `dias_gratis`     → entero > 0;
      * `descuento_extra` → porcentaje > 0 y <= 100, hasta 2 decimales;
      * `creditos_gratis` → entero > 0 (créditos a sumar al plan vigente).
    """
    if tipo == TipoPremio.mes_gratis:
        return None
    if valor is None:
        raise ValueError("Debes indicar el valor del premio.")
    if -valor.as_tuple().exponent > 2:
        raise ValueError(
            "El valor del premio admite como máximo 2 decimales.")
    if tipo == TipoPremio.dias_gratis:
        if valor != valor.to_integral_value():
            raise ValueError("Los días gratis deben ser un número entero.")
        if valor <= 0:
            raise ValueError("Los días gratis deben ser mayores que 0.")
    elif tipo == TipoPremio.descuento_extra:
        if valor <= 0 or valor > 100:
            raise ValueError(
                "El descuento extra debe ser un porcentaje mayor que 0 "
                "y hasta 100.")
    elif tipo == TipoPremio.creditos_gratis:
        if valor != valor.to_integral_value():
            raise ValueError("Los créditos gratis deben ser un número entero.")
        if valor <= 0:
            raise ValueError("Los créditos gratis deben ser mayores que 0.")
    return valor


class PromocionReferidosCreate(BaseModel):
    """Cuerpo de `POST /referidos/promociones` (sólo admin).

    `valor_premio` depende del tipo y se valida acá para que un valor
    imposible nunca llegue a la BD:

      * `mes_gratis`    → no usa valor (se normaliza a `None`; son 30 días);
      * `dias_gratis`   → días enteros > 0;
      * `descuento_extra` → porcentaje > 0 y <= 100, hasta 2 decimales.
    """

    nombre: str = Field(..., min_length=1, max_length=150)
    umbral_referidos_convertidos: int = Field(..., ge=1, le=10_000)
    periodo: PeriodoPromocion = PeriodoPromocion.mensual
    tipo_premio: TipoPremio
    valor_premio: Decimal | None = Field(None, ge=0, le=10_000)
    activo: bool = True

    model_config = ConfigDict(extra="forbid")

    @field_validator("nombre")
    @classmethod
    def _nombre_no_vacio(cls, valor: str) -> str:
        """`"   "` no es un nombre: se recorta antes del mínimo."""
        limpio = valor.strip()
        if not limpio:
            raise ValueError("El nombre de la promoción no puede estar vacío.")
        return limpio

    @model_validator(mode="after")
    def _validar_valor_premio(self):
        """Normaliza/valida `valor_premio` según `tipo_premio`."""
        self.valor_premio = _normalizar_valor_premio(self.tipo_premio,
                                                     self.valor_premio)
        return self


class PromocionReferidosUpdate(PromocionReferidosCreate):
    """Cuerpo de `PUT /referidos/promociones/{id}` (mismos campos que crear)."""


class PromocionReferidosOut(BaseModel):
    """Una promoción del box tal como la muestra el panel del admin."""

    id: int
    nombre: str
    umbral_referidos_convertidos: int
    periodo: str
    tipo_premio: str
    valor_premio: float | None
    activo: bool
    premio_texto: str
    detecciones_pendientes: int = 0
    # ── Publicación en el carrusel "Novedades del box" (migración 056) ──
    # `publicada` = existe una tarjeta vinculada a esta promoción. NO dice si está
    # vigente hoy: `publicada_hasta` es el último instante de la ventana y el
    # front compara (el mismo criterio que el chip "Vigente/Vencido" de Marketing).
    publicada: bool = False
    aviso_id: int | None = None
    publicada_desde: datetime | None = None
    publicada_hasta: datetime | None = None
    # Texto ACTUAL de la tarjeta publicada. El modal de publicación lo usa para
    # abrirse con lo que el admin escribió la vez anterior: sin esto, "Guardar
    # cambios" arrancaría con el texto sugerido y pisaría el que ya estaba.
    publicada_titulo: str | None = None
    publicada_texto: str | None = None
    publicada_fijado_arriba: bool = False


class PublicarPromocionRequest(BaseModel):
    """Cuerpo de `POST /referidos/promociones/{id}/publicar` (sólo admin).

    Es el texto de la TARJETA del carrusel, no la configuración de la promoción:
    el premio y el umbral ya están congelados en la fila de `promociones_referidos`
    y la tarjeta sólo los anuncia. `tipo` no viaja: el backend fija `promocion` y
    el vínculo (`promocion_id`) sale de la URL.
    """

    titulo: str = Field(..., min_length=1, max_length=150)
    texto: str = Field(..., min_length=1, max_length=1000)
    vigente_desde: date
    vigente_hasta: date
    fijado_arriba: bool = False

    model_config = ConfigDict(extra="forbid")

    @field_validator("titulo", "texto")
    @classmethod
    def _sin_espacios_de_mas(cls, valor: str) -> str:
        """`"   "` no es un texto: se recorta antes del mínimo de Pydantic."""
        limpio = valor.strip()
        if not limpio:
            raise ValueError("El texto de la tarjeta no puede estar vacío.")
        return limpio

    @model_validator(mode="after")
    def _ventana_ordenada(self):
        """La ventana no puede terminar antes de empezar (misma regla que Marketing)."""
        if self.vigente_hasta < self.vigente_desde:
            raise ValueError("La vigencia no puede terminar antes de empezar.")
        return self


class PromocionDetectadaOut(BaseModel):
    """Un umbral alcanzado, con el premio CONGELADO al momento de detectar."""

    id: int
    promocion_id: int
    usuario_id: int
    alumno_nombre: str
    alumno_correo: str | None
    periodo_cumplido: str
    fecha_deteccion: datetime
    estado: str
    fecha_confirmacion: datetime | None
    confirmado_por_usuario_id: int | None
    nombre_promocion: str
    umbral_referidos_convertidos: int
    tipo_premio: str
    valor_premio: float | None
    premio_texto: str


class ConfirmarPromocionOut(BaseModel):
    """Resultado de confirmar un umbral: qué premio REAL se aplicó."""

    status: str
    mensaje: str
    tipo_premio: str
    premio_texto: str
    suscripcion_id: int | None = None
    fecha_expiracion_anterior: datetime | None = None
    fecha_expiracion_nueva: datetime | None = None
    dias_extendidos: int | None = None
    credito_referido_id: int | None = None
    porcentaje: float | None = None
    creditos_otorgados: int | None = None
    aviso: str | None = None


class RechazarPromocionOut(BaseModel):
    """Resultado de rechazar un umbral: no se aplica ningún premio."""

    status: str
    mensaje: str
    estado: str


# ── Parte C: tramos del invitador (escalera por ciclo) ──────────────────────

class TramoReferidoCreate(BaseModel):
    """Cuerpo de `POST /referidos/tramos` (sólo admin).

    `valor_premio` usa la MISMA regla que las promociones por umbral
    (`_normalizar_valor_premio`): un premio imposible no llega a la BD.
    """

    umbral_referidos: int = Field(..., ge=1, le=10_000)
    tipo_premio: TipoPremio
    valor_premio: Decimal | None = Field(None, ge=0, le=10_000)
    activo: bool = True

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def _validar_valor(self):
        self.valor_premio = _normalizar_valor_premio(self.tipo_premio,
                                                     self.valor_premio)
        return self


class TramoReferidoUpdate(TramoReferidoCreate):
    """Cuerpo de `PUT /referidos/tramos/{id}` (mismos campos que crear)."""


class TramoReferidoOut(BaseModel):
    """Un escalón de la escalera, tal como lo muestra el panel."""

    id: int
    umbral_referidos: int
    tipo_premio: str
    valor_premio: float | None
    premio_texto: str
    activo: bool
    premios_pendientes: int = 0


class EscaleraTramosOut(BaseModel):
    """La escalera completa + lo que necesita la pantalla para avisar.

    `advertencias` no bloquea: son saltos raros (un tramo que premia menos que
    el anterior) para que el admin los vea antes de publicar.
    """

    motor: str
    tramos: list[TramoReferidoOut]
    escalera: list[str]
    advertencias: list[str] = []
    # ── Tarjeta publicada en el carrusel (decisión 4: la escalera completa) ──
    publicada: bool = False
    publicada_desde: datetime | None = None
    publicada_hasta: datetime | None = None
    publicada_titulo: str | None = None
    publicada_texto: str | None = None
    publicada_fijado_arriba: bool = False


class MotorPremiosUpdate(BaseModel):
    """Cuerpo de `PUT /referidos/tramos/motor` (sólo admin).

    Cambiar de motor NO reescribe premios ya detectados: cada fila conserva su
    snapshot. Lo único que cambia es cuál de los dos jobs evalúa.
    """

    motor_premios: str = Field(..., pattern="^(promociones|tramos)$")


class PremioTramoOut(BaseModel):
    """Un premio ganado al cierre de un ciclo, con el premio CONGELADO."""

    id: int
    usuario_id: int
    alumno_nombre: str
    alumno_correo: str | None = None
    tramo_id: int | None = None
    suscripcion_id: int | None = None
    ciclo_inicio: str
    ciclo_fin: str
    referidos_convertidos: int
    umbral_referidos: int
    tipo_premio: str
    valor_premio: float | None = None
    premio_texto: str
    # `True` = descuento de consuelo (sin escalón: `tramo_id` NULL, umbral 0):
    # el alumno trajo 1+ referidos pero no alcanzó el premio mayor.
    es_consuelo: bool = False
    estado: str
    fecha_deteccion: datetime
    fecha_confirmacion: datetime | None = None
    confirmado_por_usuario_id: int | None = None
    aplicado_en: datetime | None = None
    # `True` = el premio ya se aplicó (extendió el plan o creó el crédito). Se
    # aplica SOLO al cerrar el ciclo; el admin no confirma nada.
    aplicado: bool = False
    # `True` = confirmado esperando que el alumno tenga un plan vigente.
    pendiente_de_aplicar: bool = False


class ConfirmarPremioTramoOut(BaseModel):
    """LEGADO: resultado de confirmar un premio de tramo.

    Ya no se usa: no hay cola de confirmación y la ruta
    `POST /referidos/tramos/premios/{id}/confirmar` se eliminó. Se conserva el
    modelo por compatibilidad de contrato (reportado como candidato a eliminar).
    """

    status: str
    mensaje: str
    premio_id: int | None = None
    tipo_premio: str
    premio_texto: str
    suscripcion_id: int | None = None
    fecha_expiracion_anterior: datetime | None = None
    fecha_expiracion_nueva: datetime | None = None
    dias_extendidos: int | None = None
    credito_referido_id: int | None = None
    porcentaje: float | None = None
    pendiente_de_aplicar: bool = False


class RechazarPremioTramoOut(BaseModel):
    """LEGADO: resultado de rechazar un premio de tramo (ruta eliminada)."""

    status: str
    mensaje: str
    estado: str
    premio_id: int | None = None


class CicloAlumnoOut(BaseModel):
    """El ciclo de facturación EN CURSO del alumno (sin datos de terceros)."""

    suscripcion_id: int
    inicio: str
    fin: str
    dias_restantes: int


class MiProgresoOut(BaseModel):
    """`GET /referidos/mi-progreso`: qué lleva y cuánto le falta en su ciclo."""

    motor: str
    ciclo: CicloAlumnoOut | None = None
    referidos_convertidos: int = 0
    tramo_alcanzado: TramoReferidoOut | None = None
    siguiente_tramo: TramoReferidoOut | None = None
    faltan_para_siguiente: int | None = None
    escalera: list[TramoReferidoOut] = []
    premio_pendiente_aplicar: bool = False
    mensaje: str | None = None
    # Solo lectura para que la pantalla del alumno explique la regla del
    # invitador sin escribir el % a mano. Sale de la fila del MISMO tenant.
    programa_activo: bool = False
    porcentaje_descuento_invitador: float = 0.0
