"""
Sincronización de suscripciones con Mercado Pago (`preapproval` + cobros autorizados).

QUÉ HACE
--------
El webhook público `/api/v1/mp/webhook` recibe los avisos de "Planes y suscripciones".
Antes sólo leía el `preapproval` y lo dejaba en el log; ahora aplica el resultado a
`suscripciones` (estado + vínculo) y registra el cobro recurrente en `pagos`.

CÓMO SE VINCULA UN PREAPPROVAL CON UNA SUSCRIPCIÓN
--------------------------------------------------
El `preapproval` lo crea ESTE backend (`crear_suscripcion_mp`, `POST /pagos/suscripcion`)
y en ese momento se guardan las dos cosas que después hacen el vínculo: el
`mp_preapproval_id` que devuelve MP y el `external_reference = sus:<id>`. Así el aviso
queda atado a la fila exacta y el correo deja de ser la única pista.

Aun así el webhook resuelve en orden de confianza decreciente (el vínculo puede faltar:
suscripciones viejas, creadas a mano desde el panel de MP, o el aviso que llega entre
el `flush` y el `commit` del alta):

1. `suscripciones.mp_preapproval_id` (UNIQUE): el camino normal. Se COMPLETA con el id
   que devuelve MP la primera vez.
2. `preapproval.external_reference`: `sus:<id>` (o el id pelado de la fila) que manda
   el alta de este backend; también sirve si el panel lo escribe a mano.

⚠️ NO hay tercer fallback por `payer_email`: el correo no identifica una suscripción y
menos aún un box (dos alumnos pueden compartir correo de familia, y un vínculo por
correo podría mover la suscripción de OTRO tenant). Si no coinciden el id ni la
referencia, NO se inventa una suscripción: se loguea `sin_suscripcion` con el
`preapproval_id`, el `external_reference` y el `payer_email` (para poder atarlo a mano
desde el panel) y se responde 200 (MP reintenta cada 15 min; crear filas a ciegas
duplicaría planes).
Tampoco se toca una fila que ya está vinculada a OTRO preapproval (`otro_preapproval`):
un alumno con dos cobros recurrentes no puede ver cómo el aviso de uno le cambia el
estado de la suscripción del otro.

ESTADOS
-------
`authorized` ⇒ `activo` · `pending` ⇒ `pendiente`.

`cancelled` / `paused` **NO cambian el estado del negocio**: MP dejó de cobrar el mes
siguiente, pero el alumno conserva lo que YA pagó. La fila sigue `activo` con su
`fecha_expiracion` intacta y el acceso lo decide la FECHA (`da_acceso_hoy` /
`marcar_plan_vencido`, que la pasa a `vencido` cuando el último día pagado termina).
Del aviso se guarda sólo la traza en `mp_estado` (`cancelled`/`paused`) y se manda UN
aviso al alumno. `inactiva` queda para las bajas del BOX y los casos manuales
(`shared.estados.ESTADOS_SUSCRIPCION_SIN_ACCESO`).

ALTA DESDE EL BOX (`POST /pagos/suscripcion`)
---------------------------------------------
`crear_suscripcion_mp` crea la fila `pendiente` (que NO da acceso: eso lo hace el
webhook con `authorized`) y el `preapproval` en MP con `external_reference=sus:<id>`.
Si MP falla, la fila se borra: nunca queda una suscripción fantasma. Antes de emitir
una autorización nueva se mira la anterior del mismo plan: si MP la tiene `pending` se
REUSA su checkout (dos clics no pueden producir dos cobros recurrentes) y si ya está
`authorized`/`activo` se responde 409. Además, el índice único parcial
`uq_suscripciones_pendiente_por_alumno_plan` (migración 082) impide que existan DOS
filas `pendiente` del mismo alumno+plan: si dos altas simultáneas pasan el chequeo de
reuso, la que pierde el INSERT recibe 409 (`MENSAJE_EN_PROCESO`) sin llegar a crear un
segundo `preapproval` en MP.

El mapa de ESTE módulo no reusa el de pagos a propósito: en un pago `authorized`
significa "todavía no hay plata" (`en_proceso`); en un `preapproval` significa "el
alumno autorizó el cobro recurrente" (activo). Son dos vocabularios distintos de MP.

IDEMPOTENCIA
------------
* Estado: `decidir_transicion()` no reescribe lo que ya está, y un `pending` atrasado no
  puede desactivar un plan autorizado (MP no garantiza el orden de los avisos).
* Cobros: `pagos.external_reference = 'ap:<id del cobro autorizado>'` es UNIQUE, así que
  el mismo cobro no se registra dos veces (ni con dos avisos simultáneos).
* El `status` NUNCA se toma del body del webhook: se relee en MP con el token del
  servidor (ver `api/v1/mp_webhook.py`).

PERIODO DEL PLAN
----------------
`_abrir_periodo` fija el PRIMER periodo (cuando MP autoriza el `preapproval`) y
`_extender_periodo` corre el vencimiento en cada COBRO APROBADO posterior: sin eso,
al terminar el primer mes el alumno perdía el acceso aunque MP ya le hubiera cobrado
el siguiente. La extensión ocurre UNA sola vez por cobro: sólo cuando la fila de
`pagos` pasa a `aprobado` y `pagado_en` se escribe por primera vez (los reintentos
del mismo aviso no suman periodos). El ancla es `max(vencimiento actual, hoy)`: no se
le quitan días al alumno ni se regalan días de un cobro atrasado.

RENOVACIÓN POR COBRO APROBADO (`_renovar_por_cobro_aprobado`)
-------------------------------------------------------------
La primera vez que un cobro queda `aprobado` (gate `pagado_en`), y en la MISMA
transacción que lo registra, se aplica el periodo nuevo completo:

  1. `_extender_periodo` corre `fecha_expiracion` (ver arriba);
  2. `_reponer_cupo` deja `creditos_disponibles` en las clases del plan: las clases
     NO se acumulan, lo que sobraba se pierde. Un plan ILIMITADO no cambia (`NULL`);
  3. `_reactivar_acceso` devuelve el acceso si la fila quedó `inactiva` porque MP
     canceló o pausó el cobro (`mp_estado` `cancelled`/`paused`) — filas HISTÓRICAS:
     desde que la cancelación ya no pasa la fila a `inactiva`, una baja del BOX
     (`inactiva` por otra razón) sigue sin reactivarse.

El acceso que vuelve dura LO PAGADO: sin un cobro nuevo no hay renovación
automática; al pasar la fecha, `maintenance/marcar_plan_vencido.py` deja la fila
`vencido` y el alumno pierde el acceso.

EL COBRO NO SE PIERDE (dos transacciones)
-----------------------------------------
El pago se guarda PRIMERO, en su propia transacción, y la renovación se aplica
DESPUÉS, aparte. La marca va en `pagos.detalle_json["renovacion_aplicada"]`
(`false` = pendiente, `true` = aplicada). Antes era UNA sola transacción: si la
renovación fallaba se deshacía también el pago y, como el webhook ya había
respondido 200, Mercado Pago no volvía a mandar el aviso — el cobro se perdía.
Ahora, si la renovación falla, el pago queda guardado con la marca en `false` y la
levanta el próximo aviso del mismo cobro (`renovacion_reintentada`) o
`maintenance/reconciliar_renovaciones_mp.py` en el job diario.

AVISOS AL ALUMNO (campana + correo)
-----------------------------------
`procesar_cobro` y `procesar_preapproval` avisan al alumno de lo que le importa de
su cobro automático:

  * `cobro_aprobado` — comprobante con monto, plan y fecha nueva. Sale UNA sola vez
    por cobro y SÓLO cuando la renovación de ese cobro quedó APLICADA
    (`renovacion_aplicada = true`): mientras está pendiente el periodo todavía no se
    extendió, así que el comprobante lo manda la conciliación diaria al aplicarla
    (`avisar_comprobante_cobro` + marca `comprobante_enviado`);
  * `cobro_rechazado` — el cobro no se completó (texto neutro: MP reintenta solo);
  * `susc_cancelada` / `suscripcion_pausada` — MP canceló o pausó el cobro
    automático. La suscripción sigue `activo` (el alumno conserva el periodo que ya
    pagó) y el aviso dice hasta qué fecha tiene acceso; si el periodo ya venció, esa
    frase no se manda.

Los avisos van SIEMPRE después del commit del negocio y en try/except con
`logger.warning`: un aviso no puede revertir un cobro, una renovación ni una baja.
Se mandan UNA sola vez por cobro o por transición (reintentos de MP incluidos), así
que no hay correos ni campanas repetidas. `notificaciones.tipo` es VARCHAR(20): por
eso la cancelación usa la forma corta `susc_cancelada` (ver las constantes
`TIPO_AVISO_*`).

⚠️ El access token no se loguea ni se guarda en `detalle_json`.
"""
import logging
import re
from datetime import datetime
from typing import Optional, Tuple

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.notificacion import Notificacion
from app.models.pago import Pago
from app.models.plan import Plan
from app.models.solicitud_plan import SolicitudPlan
from app.models.suscripcion import (
    EstadoSuscripcion, Suscripcion, es_suscripcion_pendiente_duplicada,
)
from app.models.transaccion_financiera import TransaccionFinanciera
from app.models.usuario import Usuario
from app.core.config import settings
from app.core.estados import ESTADOS_SUSCRIPCION_NUNCA_VIGENTES
from app.services import mercadopago_cliente as mp
from app.services import matricula_service
from app.services.aprobacion_planes import ORIGEN_MERCADOPAGO, plan_vigente_usable
from app.services.mercadopago_cliente import (
    estado_desde_mp, monto_clp, sin_none,
)
from app.services.notificaciones_panel import (
    notificar_admins_del_tenant, notificar_alumno,
)
from app.utils.planes import creditos_de_plan, datos_suscripcion_plan
from app.utils.santiago import (
    ahora_santiago, fecha_chile, fin_de_plan_chile, hoy_santiago, vigente_el_dia,
)

logger = logging.getLogger(__name__)

# Forma del id de un cobro autorizado de MP. Se valida antes de armar `ap:<id>`
# (64 caracteres: la columna `pagos.external_reference`), para no truncar dos ids
# distintos al mismo valor.
_ID_COBRO = re.compile(r"[A-Za-z0-9_-]{1,58}")

# Prefijo de `pagos.external_reference` para un cobro recurrente autorizado. Vive acá
# porque lo usan `referencia_de_cobro` y la conciliación diaria
# (`maintenance/reconciliar_renovaciones_mp.py`), que busca exactamente estos pagos.
PREFIJO_COBRO_AUTORIZADO = "ap:"

# ── Marca de la renovación, DENTRO de `pagos.detalle_json` (JSONB) ────────────
# Sin cambios de esquema: `procesar_cobro` guarda el pago y después renueva, así que
# hace falta decir en la propia fila si esa renovación ya se aplicó. Es lo que miran
# el reintento por webhook y la conciliación diaria.
#   * `true`  -> el periodo/cupo/acceso de ese cobro ya se aplicó;
#   * `false` -> pendiente de reintento (falló la renovación);
#   * ausente -> pago anterior a esta marca (renovó en la misma transacción, o es un
#                cobro que nunca estuvo aprobado): NINGÚN camino lo reintenta.
CLAVE_RENOVACION_APLICADA = "renovacion_aplicada"
CLAVE_RENOVACION_ERROR = "renovacion_error"
# POR QUÉ se aplicó (o no) la renovación de un cobro. Hoy el único valor es
# `incluido_en_apertura`: el primer cobro del preapproval es el PRIMER MES que ya
# abrió la autorización, así que se marca como aplicado SIN correr la fecha
# (decisión D1 de la auditoría de pago recurrente, hallazgo #1).
CLAVE_RENOVACION_MOTIVO = "renovacion_motivo"
MOTIVO_INCLUIDO_EN_APERTURA = "incluido_en_apertura"

# ── PRIMER COBRO = PRIMER MES (hallazgo #1 / decisión D1) ────────────────────
# La autorización de MP abre el periodo (`_abrir_periodo`) y ese periodo ES el
# primer mes pagado: si el primer cobro lo extendiera, el alumno pagaría un mes y
# recibiría dos (o el vencimiento se correría antes de tiempo sin plata nueva).
# Se considera "incluido en la apertura" cuando es el PRIMER cobro aprobado del
# preapproval Y además:
#   * la fila sigue `pendiente` (el cobro llegó ANTES que la autorización): no hay
#     periodo abierto y la autorización que viene abre UN solo periodo; o
#   * su fecha cae dentro de ±DIAS_TOLERANCIA_PRIMER_COBRO días de la apertura
#     (`fecha_inicio`, que escribe `_abrir_periodo` al autorizar).
# Los cobros SIGUIENTES extienden como siempre.
DIAS_TOLERANCIA_PRIMER_COBRO = 2

# Comprobante del cobro aprobado: se manda UNA sola vez por cobro, y sólo cuando la
# renovación ya quedó aplicada (ver `avisar_comprobante_cobro`). Misma mecánica:
# una clave en el JSONB, sin columnas nuevas.
CLAVE_COMPROBANTE_ENVIADO = "comprobante_enviado"

# Ingreso en caja del cobro: `transacciones_financieras` NO tiene clave única para
# el `ap:<id>` (la referencia viaja en la `descripcion`), así que el "ya existe" de
# `_registrar_ingreso_cobro` es un check-then-insert. Esta marca —en el propio
# `pagos.detalle_json`, escrita DENTRO del `FOR UPDATE` del pago— es lo que impide
# que el webhook y `maintenance/resolver_cobros_en_proceso` (o dos sesiones
# cualesquiera) registren la caja DOS veces (test de concurrencia, caso B).
CLAVE_CAJA_REGISTRADA = "caja_registrada"

RENOVACION_APLICADA = "aplicada"
RENOVACION_PENDIENTE = "pendiente"
RENOVACION_DESCONOCIDA = "desconocida"

# `preapproval.status` -> estado del negocio. Un status que no esté acá NO se adivina
# (se deja el estado como está y se guarda la traza en `mp_estado`).
# `cancelled`/`paused` NO están a propósito: ver `MP_ESTADOS_SIN_COBRO_AUTOMATICO`.
MAPA_ESTADO_PREAPPROVAL = {
    "authorized": EstadoSuscripcion.activo,
    "pending": EstadoSuscripcion.pendiente,
}

# MP avisa que DEJÓ DE COBRAR (el alumno canceló el débito automático o lo pausó).
# Eso NO es un cambio de estado del negocio: el acceso lo decide la FECHA
# (`fecha_expiracion`), porque el periodo ya pagado se conserva completo. Sólo se
# guarda la traza en `mp_estado` y se avisa UNA vez.
MP_ESTADOS_SIN_COBRO_AUTOMATICO = frozenset({"cancelled", "paused"})

# `mp_estado` que dejaban ESOS dos status cuando la fila SÍ se pasaba a `inactiva`
# (regla anterior). Se conserva para las filas históricas: es la única `inactiva` que
# un cobro aprobado puede deshacer (`_reactivar_acceso`). Una `inactiva` con otro
# `mp_estado` (o sin él) es una baja del BOX y NO se reactiva: un cobro suelto no le
# devuelve el acceso a quien el box dio de baja. Las cancelaciones NUEVAS ya no crean
# `inactiva` (ver `MP_ESTADOS_SIN_COBRO_AUTOMATICO`).
MP_ESTADOS_INACTIVA = frozenset({"cancelled", "paused"})

# ── Avisos al ALUMNO por el cobro mensual y por la baja del cobro automático ───
# `notificaciones.tipo` es VARCHAR(20) (`app/models/notificacion.py`): los nombres
# tienen que entrar ahí. `suscripcion_cancelada` son 21 caracteres y NO entra, de
# ahí la forma corta `susc_cancelada`. El MISMO texto viaja a
# `notificaciones_enviadas.tipo` (VARCHAR(50)) y a la campana del alumno
# (`frontend/src/components/CampanaNotificaciones.jsx`, ETIQUETAS_TIPO): si se
# renombra, hay que tocar los dos lados.
TIPO_AVISO_COBRO_APROBADO = "cobro_aprobado"        # 14
TIPO_AVISO_COBRO_RECHAZADO = "cobro_rechazado"      # 15
TIPO_AVISO_SUSC_CANCELADA = "susc_cancelada"        # 14
TIPO_AVISO_SUSC_PAUSADA = "suscripcion_pausada"     # 19
TIPOS_AVISO_COBRO_RECURRENTE = (
    TIPO_AVISO_COBRO_APROBADO,
    TIPO_AVISO_COBRO_RECHAZADO,
    TIPO_AVISO_SUSC_CANCELADA,
    TIPO_AVISO_SUSC_PAUSADA,
)

# `authorized_payment.status` -> estado del cobro. Se usa SÓLO si MP no adjuntó el
# `payment` (ese `payment.status` es la verdad: `approved`, `rejected`, ...).
# `processed` = "se intentó cobrar", no "se cobró": sin el pago no se marca `aprobado`.
MAPA_ESTADO_COBRO = {
    "scheduled": "pendiente",
    "processed": "en_proceso",
    "recycling": "en_proceso",
    "cancelled": "cancelado",
}

# Cómo se encontró la suscripción (queda en el log: dice si el vínculo está en el id
# guardado o si hubo que usar la referencia del alta).
VIA_PREAPPROVAL = "mp_preapproval_id"
VIA_REFERENCIA = "external_reference"

RESULTADO_ACTUALIZADA = "actualizada"
RESULTADO_SIN_CAMBIOS = "sin_cambios"
RESULTADO_OBSOLETO = "obsoleto"
RESULTADO_ESTADO_DESCONOCIDO = "estado_desconocido"
RESULTADO_SIN_SUSCRIPCION = "sin_suscripcion"
RESULTADO_COBRO_REGISTRADO = "cobro_registrado"
RESULTADO_COBRO_ACTUALIZADO = "cobro_actualizado"
# La renovación del periodo (fecha + cupo + acceso) se aplica en su propia
# transacción, después de guardar el cobro: estos dos resultados dicen qué pasó con
# ella, no con el pago (el pago queda registrado en los dos casos).
RESULTADO_RENOVACION_REINTENTADA = "renovacion_reintentada"
RESULTADO_RENOVACION_FALLIDA = "renovacion_fallida"
RESULTADO_DUPLICADO = "duplicado"
RESULTADO_MONTO_INVALIDO = "monto_invalido"
RESULTADO_SIN_ID = "sin_id"
RESULTADO_OTRO_PREAPPROVAL = "otro_preapproval"
RESULTADO_EN_COLA = "en_cola"


def valor_estado(estado) -> Optional[str]:
    """Texto del estado, venga como miembro del enum o como string de la BD."""
    if estado is None:
        return None
    return getattr(estado, "value", estado)


def estado_desde_preapproval(status) -> Optional[EstadoSuscripcion]:
    """Estado del negocio para un `status` de `preapproval`.

    `None` si no se conoce **o si MP dejó de cobrar** (`cancelled`/`paused`): eso no
    es un estado del negocio, el acceso lo decide la fecha (ver
    `MP_ESTADOS_SIN_COBRO_AUTOMATICO`).
    """
    return MAPA_ESTADO_PREAPPROVAL.get(str(status or "").strip().lower())


def decidir_transicion(actual, objetivo: Optional[EstadoSuscripcion]) -> bool:
    """¿Hay que escribir `objetivo` sobre `actual`?

    Los avisos de MP se reintentan cada 15 min y NO llegan ordenados: un `pending`
    viejo puede aparecer DESPUÉS del `authorized`. Aplicarlo tal cual le quitaría el
    plan a un alumno que ya pagó, así que `pendiente` sólo se escribe cuando la fila
    no está activa. El resto de los estados sí se aplica: `authorized` siempre gana.

    También se usa como GATE de los avisos que no cambian el estado: comparando el
    `status` de MP anterior con el nuevo (`decidir_transicion(mp_anterior, status)`),
    un reintento del mismo `cancelled`/`paused` no repite la notificación.
    """
    if objetivo is None:
        return False
    if valor_estado(actual) == valor_estado(objetivo):
        return False
    if objetivo is EstadoSuscripcion.pendiente:
        return valor_estado(actual) != EstadoSuscripcion.activo.value
    return True


def _id_de_referencia(valor) -> Optional[int]:
    """`sus:12`, `suscripcion:12` o `12` -> 12. Cualquier otra cosa -> `None`.

    Se aceptan las tres formas porque el `external_reference` del panel lo escribe una
    persona: el prefijo es una convención nuestra, no un formato que MP valide. El
    tope de 9 dígitos es el de un `id` de `suscripciones` (Integer).
    """
    texto = str(valor or "").strip()
    if ":" in texto:
        prefijo, _, resto = texto.partition(":")
        if prefijo.strip().lower() not in ("sus", "suscripcion", "suscripciones", "s"):
            return None
        texto = resto.strip()
    if not texto.isdigit() or len(texto) > 9:
        return None
    return int(texto)


def _suscripcion_por_preapproval(db: Session, preapproval_id: str):
    if not preapproval_id:
        return None
    return (db.query(Suscripcion)
            .filter(Suscripcion.mp_preapproval_id == preapproval_id)
            .first())


def _suscripcion_por_referencia(db: Session, referencia):
    suscripcion_id = _id_de_referencia(referencia)
    if suscripcion_id is None:
        return None
    return db.query(Suscripcion).filter(
        Suscripcion.id == suscripcion_id).first()


def buscar_suscripcion(
    db: Session, preapproval: dict,
) -> Tuple[Optional[Suscripcion], Optional[str]]:
    """(suscripción, cómo se encontró). Ver el orden en el docstring del módulo.

    Sólo dos caminos: el id de MP guardado y la `external_reference` del alta. NO se
    busca por `payer_email` (el correo no identifica una suscripción ni un box).
    """
    suscripcion = _suscripcion_por_preapproval(
        db, str(preapproval.get("id") or "").strip())
    if suscripcion is not None:
        return suscripcion, VIA_PREAPPROVAL

    suscripcion = _suscripcion_por_referencia(
        db, preapproval.get("external_reference"))
    if suscripcion is not None:
        return suscripcion, VIA_REFERENCIA

    # Sin coincidencia: se registra el caso (con las tres pistas, para poder atarlo a
    # mano desde el panel de MP) y NO se inventa una suscripción.
    logger.info(
        "MP suscripciones: preapproval %s sin coincidencia por id ni por "
        "external_reference (external_reference=%s, payer_email=%s); no se vincula",
        str(preapproval.get("id") or "?")[:64],
        str(preapproval.get("external_reference") or "-")[:40],
        str(preapproval.get("payer_email") or "-")[:60])
    return None, None


def _vincular(suscripcion: Suscripcion, preapproval_id: str) -> None:
    """Guarda el id de MP la PRIMERA vez (nunca pisa un vínculo existente)."""
    if not preapproval_id or suscripcion.mp_preapproval_id:
        return
    suscripcion.mp_preapproval_id = preapproval_id[:64]


def procesar_preapproval(db: Session, preapproval: dict) -> str:
    """Aplica un `preapproval` leído de MP. Idempotente: se puede llamar N veces."""
    preapproval_id = str(preapproval.get("id") or "").strip()
    status = str(preapproval.get("status") or "").strip().lower()
    suscripcion, via = buscar_suscripcion(db, preapproval)

    if suscripcion is None:
        logger.warning(
            "MP suscripciones: preapproval %s (status=%s) sin suscripción asociada "
            "en el box (external_reference=%s, payer_email=%s); no se escribe nada",
            preapproval_id[:64] or "?", status or "?",
            str(preapproval.get("external_reference") or "-")[:40],
            str(preapproval.get("payer_email") or "-")[:60])
        return RESULTADO_SIN_SUSCRIPCION

    # La fila ya está atada a OTRO preapproval (el alumno tiene dos cobros
    # recurrentes, o se vinculó mal por correo): el aviso de este no puede
    # cambiarle el estado a la suscripción del otro. Se loguea y se corta.
    if (suscripcion.mp_preapproval_id and preapproval_id
            and suscripcion.mp_preapproval_id != preapproval_id):
        logger.warning(
            "MP suscripciones: la suscripción #%s ya está vinculada al preapproval "
            "%s; el aviso del %s (vínculo=%s) no la toca",
            suscripcion.id, suscripcion.mp_preapproval_id, preapproval_id, via)
        return RESULTADO_OTRO_PREAPPROVAL

    _vincular(suscripcion, preapproval_id)
    anterior = suscripcion.estado
    mp_anterior = str(suscripcion.mp_estado or "").strip().lower()
    objetivo = estado_desde_preapproval(status)

    # La traza se guarda SIEMPRE (aunque el estado no cambie): es lo que después
    # permite explicar por qué la fila quedó como quedó.
    suscripcion.mp_estado = status[:30] or None
    suscripcion.mp_sincronizado_en = ahora_santiago()

    # ── MP DEJÓ DE COBRAR (`cancelled` / `paused`): el acceso NO se corta ──
    # El alumno conserva el periodo que ya pagó; la fila sigue `activo` con su
    # `fecha_expiracion` intacta y el corte lo hace la fecha (`marcar_plan_vencido`).
    if status in MP_ESTADOS_SIN_COBRO_AUTOMATICO:
        return _procesar_sin_cobro_automatico(
            db, suscripcion, status=status, mp_anterior=mp_anterior, via=via,
            preapproval_id=preapproval_id)

    if objetivo is None:
        db.commit()
        logger.warning(
            "MP suscripciones: suscripción #%s con status desconocido %r; no se "
            "cambia el estado", suscripcion.id, status)
        return RESULTADO_ESTADO_DESCONOCIDO

    if not decidir_transicion(anterior, objetivo):
        db.commit()
        if valor_estado(anterior) == valor_estado(objetivo):
            logger.info(
                "MP suscripciones: suscripción #%s ya estaba en %s (preapproval %s, "
                "vínculo=%s); sin cambios",
                suscripcion.id, valor_estado(objetivo), preapproval_id, via)
            return RESULTADO_SIN_CAMBIOS
        logger.info(
            "MP suscripciones: aviso %r atrasado para la suscripción #%s (%s); se "
            "ignora el estado y sólo se guarda la traza",
            status, suscripcion.id, valor_estado(anterior))
        return RESULTADO_OBSOLETO

    # ── FIX cola de planes: un cobro recurrente NO se activa de inmediato si el
    # alumno ya tiene OTRA membresía pagada vigente y usable. Se usa la MISMA
    # regla que `activar_plan` (Checkout Pro / aprobación manual): queda en cola
    # (`SolicitudPlan` 'en_cola') y se activa sola cuando la actual termine. La
    # `Suscripcion` pendiente queda como ancla del preapproval (su
    # `mp_preapproval_id` sigue siendo el vínculo de MP).
    if objetivo is EstadoSuscripcion.activo and \
            plan_vigente_usable(db, suscripcion.tenant_id,
                                suscripcion.usuario_id) is not None:
        _encolar_recurrente(db, suscripcion)
        db.commit()
        # El preapproval quedó AUTORIZADO: el cobro ya está comprometido aunque
        # el plan vaya EN COLA, así que la oferta de plan promo se cierra igual
        # que en la rama en cola de `activar_plan` (si no, quedaría `pendiente`
        # para siempre con su aviso vivo en la campana).
        _cerrar_oferta_pagada(db, suscripcion)
        logger.info(
            "MP suscripciones: suscripción #%s quedó EN COLA (preapproval %s "
            "status=%s, vínculo=%s): el alumno ya tiene otro plan vigente",
            suscripcion.id, preapproval_id, status, via)
        return RESULTADO_EN_COLA

    suscripcion.estado = objetivo
    if objetivo is EstadoSuscripcion.activo:
        # El periodo arranca cuando MP autoriza, no cuando el alumno abrió el
        # checkout: si pagó tres días después, esos tres días no se pierden.
        _abrir_periodo(db, suscripcion)
    db.commit()
    if objetivo is EstadoSuscripcion.activo:
        # Pago confirmado y plan activado: la oferta de plan promo se cierra
        # como `pagada`, igual que en `activar_plan`.
        _cerrar_oferta_pagada(db, suscripcion)
    logger.info(
        "MP suscripciones: suscripción #%s %s -> %s (preapproval %s status=%s, "
        "vínculo=%s)", suscripcion.id, valor_estado(anterior),
        valor_estado(objetivo), preapproval_id, status, via)
    # `cancelled`/`paused` NO llegan acá: se resuelven antes, en
    # `_procesar_sin_cobro_automatico` (el estado no cambia y el aviso sale ahí).
    return RESULTADO_ACTUALIZADA


def _procesar_sin_cobro_automatico(db: Session, suscripcion: Suscripcion, *,
                                   status: str, mp_anterior: str, via: str,
                                   preapproval_id: str) -> str:
    """MP avisó que DEJÓ DE COBRAR (`cancelled` / `paused`): el acceso NO se corta.

    El alumno conserva el periodo que YA pagó: la suscripción sigue `activo` con su
    `fecha_expiracion` intacta y, cuando ese día termine,
    `maintenance/marcar_plan_vencido` la pasa a `vencido` como a cualquier otra (el
    corte lo hace la FECHA, no el aviso de MP). `inactiva` queda para las bajas del
    BOX y los casos manuales (`ESTADOS_SUSCRIPCION_SIN_ACCESO`).

    Lo único que cambia acá es la traza (`mp_estado`, que el llamador ya escribió) y
    el aviso, UNA sola vez: el gate es el MISMO `decidir_transicion`, comparando el
    status de MP anterior con el nuevo. Un reintento del webhook con el mismo
    `cancelled` no repite ni la campana ni el correo.
    """
    cambio_en_mp = decidir_transicion(mp_anterior, status)
    db.commit()          # la traza se guarda aunque no haya nada que avisar
    if not cambio_en_mp:
        logger.info(
            "MP suscripciones: suscripción #%s ya estaba sin cobro automático "
            "(status=%s, estado=%s); sin aviso nuevo",
            suscripcion.id, status, valor_estado(suscripcion.estado))
        return RESULTADO_SIN_CAMBIOS
    logger.info(
        "MP suscripciones: suscripción #%s sin cobro automático (preapproval %s "
        "status=%s, vínculo=%s); sigue %s hasta %s",
        suscripcion.id, preapproval_id, status, via,
        valor_estado(suscripcion.estado),
        getattr(suscripcion, "fecha_expiracion", None))
    _avisar_cobro_automatico_terminado(db, suscripcion, status)
    return RESULTADO_ACTUALIZADA


def estado_pago_desde_cobro(cobro: dict) -> Optional[str]:
    """Estado interno (`pagos.estado`) del cobro autorizado.

    Manda el `status` del PAGO cuando MP lo adjunta: el del cobro (`scheduled`,
    `processed`, `recycling`, `cancelled`) habla del intento, no de la plata.
    """
    pago_mp = cobro.get("payment")
    if isinstance(pago_mp, dict):
        estado = estado_desde_mp(pago_mp.get("status"))
        if estado is not None:
            return estado
    return MAPA_ESTADO_COBRO.get(str(cobro.get("status") or "").strip().lower())


def referencia_de_cobro(cobro: dict) -> Optional[str]:
    """`ap:<id>`: clave de idempotencia del cobro recurrente (UNIQUE en `pagos`).

    Se usa el id del COBRO AUTORIZADO y no `payment.id` por dos razones: un cobro
    `scheduled` todavía no tiene pago, y el id del cobro es estable entre reintentos
    del aviso (que es exactamente lo que hay que deduplicar).
    """
    cobro_id = str(cobro.get("id") or "").strip()
    if not cobro_id or not _ID_COBRO.fullmatch(cobro_id):
        return None
    return f"{PREFIJO_COBRO_AUTORIZADO}{cobro_id}"


def payer_de_cobro(cobro: dict) -> Optional[str]:
    """Id del PAGADOR en MP, de donde venga (recortado a 64; `None` si no hay).

    Hallazgo #26: `suscripciones.mp_payer_id` existe desde la migración 098 y NADIE
    la escribía. Sirve para cruzar un aviso con la persona sin depender del correo
    (que cambia) ni del `preapproval` (que es del plan, no de la persona).

    El `authorized_payment` no trae el pagador siempre en el mismo lugar según la
    versión de la API, así que se prueba en orden y se toma el PRIMER valor no
    vacío: `payer_id`, `payer.id`, `payment.payer_id`, `payment.payer.id`.
    `None` = el cobro no trae pagador (nunca se escribe vacío en la suscripción).
    """
    candidatos = [cobro.get("payer_id")]
    pagador = cobro.get("payer")
    if isinstance(pagador, dict):
        candidatos.append(pagador.get("id"))
    pago_mp = cobro.get("payment")
    if isinstance(pago_mp, dict):
        candidatos.append(pago_mp.get("payer_id"))
        pagador_del_pago = pago_mp.get("payer")
        if isinstance(pagador_del_pago, dict):
            candidatos.append(pagador_del_pago.get("id"))
    for valor in candidatos:
        limpio = str(valor).strip() if valor is not None else ""
        if limpio and limpio.lower() not in ("none", "null"):
            return limpio[:64]
    return None


def _guardar_payer(suscripcion: Suscripcion, cobro: dict) -> Optional[str]:
    """Escribe `suscripciones.mp_payer_id` desde un cobro APROBADO.

    Reglas (migración 098):
      * NUNCA se sobrescribe con vacío: un cobro sin pagador deja la columna como está;
      * si el valor es el mismo no se toca (no ensucia `updated_at` ni el UPDATE);
      * gana el pagador del ÚLTIMO cobro aprobado (si MP cambió de tarjeta o de
        persona, la suscripción refleja el cobro más reciente).

    Devuelve el id guardado o `None` si no había nada que escribir. NO commitea: la
    transacción es la del cobro (`procesar_cobro`).
    """
    pagador = payer_de_cobro(cobro)
    if not pagador or suscripcion.mp_payer_id == pagador:
        return None
    suscripcion.mp_payer_id = pagador
    return pagador


def _fecha(valor) -> Optional[datetime]:
    """`2026-10-31T10:00:00.000-04:00` -> datetime; `None` si no se puede leer."""
    texto = str(valor or "").strip()
    if not texto:
        return None
    try:
        return datetime.fromisoformat(texto.replace("Z", "+00:00"))
    except ValueError:
        return None


def _snapshot(cobro: dict) -> Optional[dict]:
    """Copia chica y estable del cobro para auditoría (sin datos del pagador)."""
    datos = {clave: cobro.get(clave) for clave in
             ("id", "preapproval_id", "status", "transaction_amount",
              "currency_id", "date_created", "debit_date")
             if cobro.get(clave) is not None}
    pago_mp = cobro.get("payment")
    if isinstance(pago_mp, dict):
        datos["payment"] = sin_none({
            clave: pago_mp.get(clave) for clave in
            # `date_approved`: la fecha REAL del cobro (la que usa `pagado_en`,
            # ver `_fecha_pago_aprobado`); queda en la auditoría del pago.
            ("id", "status", "status_detail", "payment_method_id",
             "payment_type_id", "date_approved")})
    return datos or None


def _fecha_pago_aprobado(cobro: dict) -> Optional[datetime]:
    """Cuándo se COBRÓ de verdad el periodo, en orden de confianza (hallazgo #24).

    1. `payment.date_approved` — el instante REAL en que MP acreditó el pago;
    2. `debit_date` — el día en que MP intentó el débito del cobro programado;
    3. `date_created` — cuándo se CREÓ el cobro (puede ser días antes del débito).

    Antes se usaba `date_created` para todo: un cobro programado el 01 y aprobado
    el 05 quedaba con `pagado_en = 01`, una fecha en la que no había entrado plata
    (y que el comprobante al alumno mostraba como "cobramos"). Se cae al siguiente
    campo SÓLO si MP no manda el anterior.
    """
    pago_mp = cobro.get("payment")
    if isinstance(pago_mp, dict):
        fecha = _fecha(pago_mp.get("date_approved"))
        if fecha is not None:
            return fecha
    fecha = _fecha(cobro.get("debit_date"))
    if fecha is not None:
        return fecha
    return _fecha(cobro.get("date_created"))


def _completar_pago(pago: Pago, cobro: dict, estado: str) -> None:
    """Campos que dependen del cobro (se reaplican si el cobro cambió de estado)."""
    pago_mp = cobro.get("payment")
    pago_mp = pago_mp if isinstance(pago_mp, dict) else {}
    if pago_mp.get("id") is not None:
        pago.payment_id = str(pago_mp.get("id"))[:64]
    if pago_mp.get("payment_method_id"):
        pago.metodo_pago = str(pago_mp.get("payment_method_id"))[:50]
    if pago_mp.get("payment_type_id"):
        pago.tipo_pago = str(pago_mp.get("payment_type_id"))[:30]
    if pago_mp.get("status_detail"):
        pago.estado_detalle = str(pago_mp.get("status_detail"))[:60]
    if estado == "aprobado" and pago.pagado_en is None:
        # Fecha REAL del cobro (ver `_fecha_pago_aprobado`): `date_approved` manda.
        pago.pagado_en = _fecha_pago_aprobado(cobro) or ahora_santiago()
    pago.detalle_json = _snapshot(cobro)


def estado_renovacion(pago: Pago) -> str:
    """Estado de la renovación de ese cobro: aplicada / pendiente / desconocida.

    Se lee de `pagos.detalle_json` (JSONB, sin cambios de esquema). `desconocida`
    significa que la clave no está: o el pago es anterior a esta marca (renovó en la
    MISMA transacción en que se guardó, así que ya está aplicada) o nunca estuvo
    aprobado. En los dos casos `renovacion_aplicada` y la conciliación lo dejan en
    paz: sólo actúan sobre un `false` EXPLÍCITO, para no renovar dos veces un cobro
    viejo.
    """
    datos = pago.detalle_json if isinstance(pago.detalle_json, dict) else {}
    valor = datos.get(CLAVE_RENOVACION_APLICADA)
    if valor is True:
        return RENOVACION_APLICADA
    if valor is False:
        return RENOVACION_PENDIENTE
    return RENOVACION_DESCONOCIDA


def renovacion_aplicada(pago: Pago) -> bool:
    """¿La renovación de este cobro ya se aplicó? (`false` o ausente -> False).

    Atajo de lectura para `estado_renovacion(pago) == RENOVACION_APLICADA`: para
    decidir si hay que REINTENTAR no sirve (un pago sin marca tampoco se reintenta);
    usá `estado_renovacion`.
    """
    return estado_renovacion(pago) == RENOVACION_APLICADA


def caja_registrada(pago: Pago) -> bool:
    """¿El ingreso en caja de ESTE cobro ya se registró? (`false`/ausente -> False).

    Se lee de `pagos.detalle_json` (`CLAVE_CAJA_REGISTRADA`), igual que el resto de
    las marcas: sin columnas nuevas. La escribe `procesar_cobro` en la MISMA
    transacción del ingreso y DENTRO del `FOR UPDATE` del pago.
    """
    datos = pago.detalle_json if isinstance(pago.detalle_json, dict) else {}
    return datos.get(CLAVE_CAJA_REGISTRADA) is True


def _marcar_caja_registrada(pago: Pago) -> None:
    """Deja `caja_registrada = true` en `pagos.detalle_json`. NO commitea.

    ⚠️ `detalle_json` es JSONB sin `MutableDict`: se asigna SIEMPRE un dict NUEVO.
    Es la ÚLTIMA marca de la transacción del cobro: `_completar_pago` reescribe el
    JSON con el snapshot de MP, así que esto va después (igual que
    `renovacion_aplicada` y `comprobante_enviado`).
    """
    datos = dict(pago.detalle_json) if isinstance(pago.detalle_json, dict) else {}
    datos[CLAVE_CAJA_REGISTRADA] = True
    pago.detalle_json = datos


def _registrar_ingreso_cobro(db: Session, pago: Pago,
                             suscripcion: Suscripcion) -> bool:
    """Ingreso en caja del cobro recurrente APROBADO (hallazgo #4). NO commitea.

    Se escribe en la MISMA transacción del cobro: `procesar_cobro` guarda el pago
    y este ingreso con el mismo `commit`, así que o quedan los dos o no queda
    ninguno (nunca un cobro cobrado que no llegó a la caja, ni un ingreso de un
    pago que no se registró).

    POR QUÉ FALTABA: el cobro mensual de MP se registraba en `pagos`, pero la caja
    (`transacciones_financieras`) se escribía sólo en la aprobación manual
    (`services/aprobacion_planes.activar_plan`) y en el alta del mesón
    (`POST /suscripciones`). Un plan renovado por débito automático no aparecía en
    los reportes de ingreso.

    IDEMPOTENTE por `external_reference` del cobro (`ap:<id de MP>`, UNIQUE en
    `pagos`): la referencia viaja en la `descripcion` —la tabla no tiene columna
    propia y el esquema NO se toca— y se busca con `contains(..., autoescape=True)`
    antes de insertar, así un reintento del mismo aviso (o la reconciliación) no
    duplica el ingreso.

    Devuelve True si insertó la fila.
    """
    referencia = str(getattr(pago, "external_reference", "") or "").strip()
    if not referencia:
        return False
    monto = int(pago.monto_clp or 0)
    if monto <= 0:
        return False

    ya_existe = (
        db.query(TransaccionFinanciera.id)
        .filter(
            TransaccionFinanciera.tenant_id == pago.tenant_id,
            TransaccionFinanciera.categoria == "membresia",
            TransaccionFinanciera.referencia_tipo == "suscripcion",
            TransaccionFinanciera.descripcion.contains(referencia, autoescape=True),
        )
        .first()
    )
    if ya_existe is not None:
        logger.info(
            "MP suscripciones: el cobro %s ya tenía su ingreso en caja "
            "(transacción #%s); no se duplica", referencia,
            getattr(ya_existe, "id", "?"))
        return False

    db.add(TransaccionFinanciera(
        tenant_id=pago.tenant_id,
        tipo="ingreso",
        categoria="membresia",
        monto=monto,
        # La `external_reference` va acá porque es la ÚNICA clave de idempotencia
        # disponible sin migración (ver el docstring).
        descripcion=(f"Cobro recurrente MP {referencia} "
                     f"(suscripción #{suscripcion.id})"),
        referencia_tipo="suscripcion",
        referencia_id=suscripcion.id,
        fecha=hoy_santiago(),
    ))
    logger.info(
        "MP suscripciones: ingreso registrado para el cobro %s ($%s CLP, "
        "suscripción #%s)", referencia, monto, suscripcion.id)
    return True


def _marcar_renovacion(pago: Pago, *, aplicada: bool,
                       error: Optional[str] = None,
                       motivo: Optional[str] = None) -> None:
    """Deja la marca de la renovación en `pagos.detalle_json`. NO commitea.

    ⚠️ `detalle_json` es JSONB y la columna NO usa `MutableDict`: mutar el dict en su
    lugar NO se persiste. Por eso se asigna SIEMPRE un dict NUEVO.

    `motivo` explica POR QUÉ quedó aplicada sin extender (`incluido_en_apertura`,
    hallazgo #1). Si no se pasa y la marca ya estaba aplicada, se CONSERVA el que
    había: `procesar_cobro` vuelve a marcarla cuando el mismo cobro cambia de
    estado (`scheduled` -> `processed`) y ese motivo no puede perderse.
    """
    datos = dict(pago.detalle_json) if isinstance(pago.detalle_json, dict) else {}
    datos[CLAVE_RENOVACION_APLICADA] = bool(aplicada)
    if error and not aplicada:
        datos[CLAVE_RENOVACION_ERROR] = str(error)[:60]
    else:
        datos.pop(CLAVE_RENOVACION_ERROR, None)
    if motivo:
        datos[CLAVE_RENOVACION_MOTIVO] = str(motivo)[:40]
    elif not aplicada:
        datos.pop(CLAVE_RENOVACION_MOTIVO, None)
    pago.detalle_json = datos


def estado_motivo_renovacion(pago: Pago) -> Optional[str]:
    """Motivo con el que se aplicó la renovación (`incluido_en_apertura` o `None`)."""
    datos = pago.detalle_json if isinstance(pago.detalle_json, dict) else {}
    motivo = datos.get(CLAVE_RENOVACION_MOTIVO)
    return str(motivo) if motivo else None


def comprobante_enviado(pago: Pago) -> bool:
    """¿Ya se le mandó al alumno el comprobante de ESTE cobro?

    Clave `comprobante_enviado` de `pagos.detalle_json` (JSONB, sin cambios de
    esquema), igual que `renovacion_aplicada`. Es lo que evita el comprobante
    duplicado cuando el mismo cobro pasa por el webhook (MP reintenta) y por la
    conciliación diaria.
    """
    datos = pago.detalle_json if isinstance(pago.detalle_json, dict) else {}
    return datos.get(CLAVE_COMPROBANTE_ENVIADO) is True


def _marcar_comprobante(pago: Pago, *, enviado: bool = True) -> None:
    """Deja `comprobante_enviado` en `detalle_json`. NO commitea.

    ⚠️ Igual que `_marcar_renovacion`: la columna es JSONB sin `MutableDict`, así
    que se asigna SIEMPRE un dict NUEVO o el cambio no se persiste.
    """
    datos = dict(pago.detalle_json) if isinstance(pago.detalle_json, dict) else {}
    datos[CLAVE_COMPROBANTE_ENVIADO] = bool(enviado)
    pago.detalle_json = datos


def _hay_cobros_aprobados(db: Session, suscripcion: Suscripcion, *,
                          excluir_pago_id: Optional[int] = None) -> bool:
    """¿Este preapproval ya tiene OTRO cobro recurrente `aprobado`? (sin el actual).

    Es lo que distingue el PRIMER cobro del preapproval (el que paga el primer mes
    que abre la autorización) de los meses siguientes (que extienden el periodo).

    Se cuenta POR PREAPPROVAL, no por fila: cuando el cobro recurrente quedó EN COLA
    y la cola activa el plan, el preapproval se traspasa a la fila nueva (hallazgo
    #3) y el primer cobro quedó guardado con `referencia_id` del ANCLA. Si se contara
    por fila, ese primer cobro sería invisible para la fila activa y el segundo se
    trataría como "primer mes" (no extendería). El vínculo viene de
    `detalle_json["preapproval_id"]`, que `_snapshot` guarda en cada cobro.
    """
    consulta = db.query(Pago.id).filter(
        Pago.tenant_id == suscripcion.tenant_id,
        Pago.estado == "aprobado",
        # Sólo cobros recurrentes: un pago de Checkout Pro nunca es el "primer mes"
        # de un `preapproval` (y no lleva este prefijo).
        Pago.external_reference.like(f"{PREFIJO_COBRO_AUTORIZADO}%"),
    )
    preapproval_id = str(suscripcion.mp_preapproval_id or "").strip()
    if preapproval_id:
        consulta = consulta.filter(
            Pago.detalle_json["preapproval_id"].astext == preapproval_id)
    else:
        # Sin vínculo de MP no hay preapproval que comparar: se cae a la fila.
        consulta = consulta.filter(
            Pago.referencia_tipo == "suscripcion",
            Pago.referencia_id == suscripcion.id)
    if excluir_pago_id is not None:
        consulta = consulta.filter(Pago.id != excluir_pago_id)
    return consulta.first() is not None


def primer_cobro_incluido_en_apertura(db: Session, *, suscripcion: Suscripcion,
                                      pago: Pago,
                                      excluir_pago_id: Optional[int] = None) -> bool:
    """¿Este cobro aprobado es el PRIMER MES que ya cubre la apertura? (hallazgo #1)

    Decisión D1: la autorización abre el periodo y ese periodo ES el primer mes, así
    que el primer cobro NO extiende nada. La regla, en orden:

    1. Sólo el PRIMER cobro aprobado del preapproval puede venir incluido
       (`_hay_cobros_aprobados`): un segundo cobro es un mes nuevo y siempre
       extiende.
    2. Si la fila todavía está `pendiente` —el cobro llegó ANTES que la autorización—
       tampoco se extiende: no hay periodo abierto que correr y la autorización que
       viene va a abrir UN solo periodo (`_abrir_periodo`).
    3. Si el periodo ya está abierto (`activo`/`vencido`/`inactiva`), se exige que la
       fecha del cobro caiga dentro de ±`DIAS_TOLERANCIA_PRIMER_COBRO` días de
       `fecha_inicio` (el instante de la apertura, que escribe `_abrir_periodo` al
       autorizar): ése es el cobro de ese primer mes. Un cobro que llega mucho
       después es el mes siguiente y extiende (D3: el periodo arranca cuando MP
       aprueba el cobro).

    La marca queda en el PAGO (`pagos.detalle_json`) porque `suscripciones` no tiene
    ninguna columna JSON y agregarla sería una migración; el "periodo abierto" ya
    está en la suscripción (`estado` + `fecha_inicio`), así que no hace falta otra
    columna.
    """
    if suscripcion is None or pago is None:
        return False
    if str(pago.estado or "") != "aprobado":
        return False
    if _hay_cobros_aprobados(db, suscripcion, excluir_pago_id=excluir_pago_id):
        return False
    # (2) El cobro llegó ANTES que la autorización: la fila sigue `pendiente`, o sea
    # que NO hay periodo abierto que extender. La autorización que viene va a abrir
    # UN solo periodo (`_abrir_periodo`), así que este cobro es ese primer mes.
    if valor_estado(suscripcion.estado) == EstadoSuscripcion.pendiente.value:
        return True
    # (3) Con el periodo ya abierto (`activo`/`vencido`/`inactiva`): sólo el cobro de
    # esos días es "el primer mes"; uno que llega mucho después es el mes siguiente y
    # extiende (D3: el periodo arranca cuando MP aprueba el cobro).
    apertura = fecha_chile(suscripcion.fecha_inicio)
    cobrado = fecha_chile(pago.pagado_en)
    if apertura is None or cobrado is None:
        return False
    return abs((cobrado - apertura).days) <= DIAS_TOLERANCIA_PRIMER_COBRO


def _cobro_incluido_en_apertura(db: Session, pago: Pago,
                                suscripcion: Suscripcion) -> bool:
    """Atajo con el `excluir_pago_id` correcto para un pago que YA existe."""
    return primer_cobro_incluido_en_apertura(
        db, suscripcion=suscripcion, pago=pago,
        excluir_pago_id=getattr(pago, "id", None))


def _monto_del_plan(db: Session, suscripcion: Suscripcion) -> Optional[int]:
    """Precio de lista del plan de esa suscripción (`None` si no se puede leer)."""
    plan_id = getattr(suscripcion, "plan_id", None)
    if not plan_id:
        return None
    plan = db.query(Plan).filter(Plan.id == plan_id).first()
    if plan is None:
        return None
    return monto_clp(plan.precio_clp)


def _monto_coincide_con_el_plan(db: Session, suscripcion: Suscripcion,
                                monto_cobrado) -> bool:
    """¿El monto del cobro es el precio del plan? (D4, hallazgo #16)

    Sin plan legible no hay contra qué comparar y se deja pasar (`True`): el
    `RenovacionSinPlan` de `renovar_cobro_aprobado` ya cubre ese caso.
    """
    esperado = _monto_del_plan(db, suscripcion)
    if esperado is None:
        return True
    return int(monto_clp(monto_cobrado)) == int(esperado)


def _avisar_admin_monto_no_coincide(db: Session, pago: Pago,
                                    suscripcion: Suscripcion,
                                    monto_cobrado, monto_esperado) -> None:
    """Aviso en la campana de los ADMINS del box (mismo mecanismo que pagos.py).

    `notificaciones_panel.notificar_admins_del_tenant` es el helper que ya usa
    `services/pagos._alertar_admins` para un monto que no coincide: no se inventa un
    canal nuevo. Best-effort: un aviso NUNCA tumba el cobro.
    """
    referencia = str(getattr(pago, "external_reference", "") or "")
    plan = (db.query(Plan).filter(Plan.id == suscripcion.plan_id).first()
            if getattr(suscripcion, "plan_id", None) else None)
    mensaje = (
        f"⚠️ Cobro recurrente {referencia or '?'}: Mercado Pago cobró "
        f"{_monto_texto(monto_cobrado)} y el plan {_nombre_plan(plan)} cuesta "
        f"{_monto_texto(monto_esperado)}. NO se renovó el periodo; revisa el cobro "
        "en Mercado Pago antes de tocar el plan del alumno.")
    try:
        creados = notificar_admins_del_tenant(
            db, suscripcion.tenant_id, TIPO_AVISO_ADMIN_MONTO_NO_COINCIDE, mensaje)
        logger.info(
            "MP suscripciones: monto no coincidente del cobro %s avisado a %s "
            "admin(es) del box %s", referencia or "?", creados, suscripcion.tenant_id)
    except Exception as error:  # pragma: no cover - best-effort
        logger.warning(
            "MP suscripciones: no se pudo avisar a los admins del monto no "
            "coincidente del cobro %s: %s", referencia or "?", error)


def _marcar_monto_no_coincide(db: Session, pago: Pago, suscripcion: Suscripcion,
                              monto_cobrado) -> bool:
    """Deja `renovacion_aplicada=false` + motivo y avisa al admin UNA sola vez.

    El PAGO ya está guardado en su propia transacción (la plata entró), así que acá
    sólo se escribe la marca y se commitea. Devuelve `True` si la marca es NUEVA
    (recién ahora se detectó): es lo que dispara la campana, para que un reintento
    del mismo aviso de MP no la repita.
    """
    aviso_nuevo = estado_motivo_renovacion(pago) != MOTIVO_MONTO_NO_COINCIDE
    esperado = _monto_del_plan(db, suscripcion)
    _marcar_renovacion(pago, aplicada=False, motivo=MOTIVO_MONTO_NO_COINCIDE)
    db.commit()
    logger.warning(
        "MP suscripciones: el cobro %s NO renueva: monto %s CLP != precio del plan "
        "%s CLP (suscripción #%s)",
        getattr(pago, "external_reference", "?"), monto_cobrado, esperado,
        getattr(suscripcion, "id", "?"))
    if aviso_nuevo:
        _avisar_admin_monto_no_coincide(db, pago, suscripcion, monto_cobrado,
                                        esperado)
    return aviso_nuevo


def procesar_cobro(db: Session, cobro: dict) -> str:
    """Registra un `authorized_payment` (cobro recurrente) en `pagos`.

    El cobro APROBADO escribe también su ingreso en la caja
    (`transacciones_financieras`, `categoria='membresia'`,
    `referencia_tipo='suscripcion'`) en la MISMA transacción del pago, y de forma
    IDEMPOTENTE por `external_reference` (`_registrar_ingreso_cobro`, hallazgo #4).
    Antes la caja sólo se escribía en la aprobación manual y en el alta del mesón,
    así que un plan renovado por débito automático no aparecía en los reportes de
    ingreso.

    Lo que SÍ hace, además de registrar el cobro: la PRIMERA vez que el cobro queda
    `aprobado` aplica el periodo nuevo completo (`renovar_cobro_aprobado`): corre
    `fecha_expiracion`, repone el cupo del plan y devuelve el acceso si MP lo había
    cortado.

    EXCEPCIÓN (hallazgo #1 / decisión D1): el PRIMER cobro del preapproval paga el
    mes que YA abrió la autorización (`_abrir_periodo`), así que se registra con
    `detalle_json["renovacion_motivo"] = "incluido_en_apertura"` y NO extiende el
    periodo (`primer_cobro_incluido_en_apertura`). Sin esto el alumno pagaba un mes
    y recibía dos. Los cobros siguientes renuevan como siempre.

    DOS TRANSACCIONES, en este orden (un cobro aprobado no se puede perder):

    1. el PAGO se guarda y se commitea solo (si viene aprobado, con
       `detalle_json["renovacion_aplicada"] = false`);
    2. la RENOVACIÓN se aplica aparte y, si sale bien, deja la marca en `true`.

    Si (2) falla, el pago queda guardado con la marca en `false`: no se deshace nada
    y la renovación se reintenta en el próximo aviso del mismo cobro
    (`renovacion_reintentada`) o con `maintenance/reconciliar_renovaciones_mp.py`.
    Los reintentos nunca duplican el pago (UNIQUE de `external_reference`) ni
    renuevan dos veces (marca + gate `pagado_en`).
    """
    referencia = referencia_de_cobro(cobro)
    if referencia is None:
        logger.warning("MP suscripciones: cobro autorizado sin id usable; se ignora")
        return RESULTADO_SIN_ID

    preapproval_id = str(cobro.get("preapproval_id") or "").strip()
    suscripcion = _suscripcion_por_preapproval(db, preapproval_id)
    if suscripcion is None:
        logger.warning(
            "MP suscripciones: cobro %s del preapproval %s sin suscripción asociada "
            "en el box; no se registra el cobro", referencia,
            preapproval_id or "?")
        return RESULTADO_SIN_SUSCRIPCION

    estado = estado_pago_desde_cobro(cobro)
    monto = monto_clp(cobro.get("transaction_amount"))
    if estado is None:
        estado_pago_mp = (cobro.get("payment") or {}).get("status") \
            if isinstance(cobro.get("payment"), dict) else None
        logger.warning(
            "MP suscripciones: cobro %s con status desconocido (%r / pago %r); no se "
            "registra", referencia, cobro.get("status"), estado_pago_mp)
        return RESULTADO_ESTADO_DESCONOCIDO
    if monto <= 0:
        # `pagos.monto_clp > 0` es un CHECK: sin monto no hay fila que insertar.
        logger.warning(
            "MP suscripciones: cobro %s con monto inválido (%r); no se registra",
            referencia, cobro.get("transaction_amount"))
        return RESULTADO_MONTO_INVALIDO

    existente = (db.query(Pago)
                 .filter(Pago.external_reference == referencia)
                 .first())
    if existente is not None:
        marca_antes = estado_renovacion(existente)
        comprobante_antes = comprobante_enviado(existente)
        if existente.estado == estado:
            # 2) MISMO estado: el aviso es un reintento de MP. Si la renovación quedó
            # PENDIENTE (el pago se guardó y la renovación falló), este aviso es la
            # oportunidad de completarla, SIN volver a registrar el cobro.
            if estado == "aprobado" and marca_antes == RENOVACION_PENDIENTE:
                # D4 (#16): un monto que no es el del plan NO renueva nunca.
                if not _monto_coincide_con_el_plan(db, suscripcion, monto):
                    _marcar_monto_no_coincide(db, existente, suscripcion, monto)
                    return RESULTADO_MONTO_NO_COINCIDE
                renovado = renovar_cobro_aprobado(
                    db, existente, suscripcion) is not None
                if renovado:
                    # La renovación recién se aplicó acá: el comprobante sale ahora
                    # (una sola vez por cobro; el helper respeta la marca).
                    avisar_comprobante_cobro(db, existente, suscripcion)
                    return RESULTADO_RENOVACION_REINTENTADA
                return RESULTADO_RENOVACION_FALLIDA
            logger.info(
                "MP suscripciones: cobro %s ya registrado (pago #%s, estado=%s, "
                "renovación=%s); no se duplica",
                referencia, existente.id, estado, marca_antes)
            # REINTENTO DEL COMPROBANTE (hallazgo #20): si la renovación ya está
            # aplicada pero el correo del comprobante falló en el aviso anterior, la
            # marca `comprobante_enviado` quedó SIN escribir y este reintento de MP
            # es la oportunidad de mandarlo. El helper respeta la marca (una sola
            # vez por cobro) y no escribe nada si ya se había enviado.
            if estado == "aprobado" and marca_antes == RENOVACION_APLICADA:
                avisar_comprobante_cobro(db, existente, suscripcion)
            return RESULTADO_DUPLICADO
        # ── LOCK del PAGO antes de escribir nada (hallazgo de concurrencia) ──
        # El webhook y `maintenance/resolver_cobros_en_proceso` pueden aplicar el
        # MISMO cobro a la vez. El ingreso en caja (`_registrar_ingreso_cobro`) es un
        # check-then-insert sobre `transacciones_financieras` (esa tabla no tiene
        # clave única para el `ap:<id>`) y la sesión es `autoflush=False`, así que sin
        # este bloqueo las DOS transacciones pasaban el "ya existe" y la caja quedaba
        # duplicada (test de concurrencia, caso B). `populate_existing()` es seguro
        # acá porque `existente` todavía no tiene cambios pendientes.
        bloqueado = (db.query(Pago)
                     .filter(Pago.external_reference == referencia)
                     .populate_existing()
                     .with_for_update()
                     .one_or_none())
        if bloqueado is None:   # el pago desapareció (no pasa hoy): nada que hacer
            db.rollback()
            return RESULTADO_DUPLICADO
        existente = bloqueado
        # Releer DENTRO del lock lo que se leyó sin bloquear arriba: el otro proceso
        # pudo haber aplicado el cobro mientras esperábamos el bloqueo.
        marca_antes = estado_renovacion(existente)
        comprobante_antes = comprobante_enviado(existente)
        caja_antes = caja_registrada(existente)
        # El mismo cobro cambió de estado (p. ej. `scheduled` -> `processed`).
        # `pagado_en` se escribe UNA sola vez, la primera vez que el cobro queda
        # aprobado: es el gate de "este cobro ya renovó el periodo".
        ya_pagado = existente.pagado_en is not None
        existente.estado = estado
        _completar_pago(existente, cobro, estado)
        # `_completar_pago` reescribe `detalle_json` con el snapshot de MP, así que la
        # marca de la renovación se vuelve a escribir SIEMPRE (no puede perderse).
        if marca_antes == RENOVACION_PENDIENTE:
            # El cobro pudo nacer `en_proceso` y aprobarse después: si es el PRIMER
            # cobro del preapproval, el mes que ya abrió la autorización lo cubre y no
            # hay que extender (hallazgo #1).
            if estado == "aprobado" and _cobro_incluido_en_apertura(
                    db, existente, suscripcion):
                _marcar_renovacion(existente, aplicada=True,
                                   motivo=MOTIVO_INCLUIDO_EN_APERTURA)
            else:
                _marcar_renovacion(existente, aplicada=False)
        elif marca_antes == RENOVACION_APLICADA:
            _marcar_renovacion(existente, aplicada=True)
        elif estado == "aprobado" and ya_pagado:
            # Pago aprobado de ANTES de esta marca: renovó en la MISMA transacción
            # con el código anterior. Se marca aplicada para que ni el reintento ni
            # la conciliación lo renueven otra vez.
            _marcar_renovacion(existente, aplicada=True)
        elif estado == "aprobado":
            # Primer mes cubierto por la apertura ⇒ aplicado SIN extender (D1).
            if _cobro_incluido_en_apertura(db, existente, suscripcion):
                _marcar_renovacion(existente, aplicada=True,
                                   motivo=MOTIVO_INCLUIDO_EN_APERTURA)
            else:
                _marcar_renovacion(existente, aplicada=False)
        if comprobante_antes:
            # El comprobante ya se mandó: `_completar_pago` reescribió el JSON con el
            # snapshot de MP, así que la marca se vuelve a poner (si no, un reintento
            # mandaría el comprobante otra vez).
            _marcar_comprobante(existente, enviado=True)
        if (estado == "aprobado" and not ya_pagado
                and not caja_antes):
            # Hallazgo #4: el ingreso en caja se escribe en ESTA transacción (la del
            # cobro), la primera vez que el cobro queda aprobado, y con el PAGO YA
            # BLOQUEADO (`FOR UPDATE`, arriba): dos procesos concurrentes no pueden
            # pasar los dos el "ya existe" de `_registrar_ingreso_cobro` — el segundo
            # espera el lock y, al entrar, ve `caja_registrada` (y `pagado_en`).
            _registrar_ingreso_cobro(db, existente, suscripcion)
            _marcar_caja_registrada(existente)
        elif caja_antes:
            # `_completar_pago` reescribió `detalle_json` con el snapshot de MP: la
            # marca de la caja se REPONE (mismo criterio que `comprobante_enviado`).
            # Sin esto, el segundo proceso borraría la marca y el ingreso volvería a
            # quedar como "sin registrar".
            _marcar_caja_registrada(existente)
        # Hallazgo #26: el pagador de MP se guarda con el cobro APROBADO, en la MISMA
        # transacción del cobro (nunca con vacío ni pisando el que ya estaba).
        if estado == "aprobado":
            _guardar_payer(suscripcion, cobro)
        # 1a) El estado del COBRO se guarda en su transacción, ANTES de renovar.
        db.commit()
        logger.info("MP suscripciones: cobro %s actualizado a %s",
                    referencia, estado)
        if estado == "rechazado":
            # Primera vez que ESTE cobro queda rechazado: el reintento del mismo
            # aviso cae en el `duplicado` de arriba y no repite el aviso.
            _avisar_cobro_rechazado(db, existente, suscripcion)
            return RESULTADO_COBRO_ACTUALIZADO
        if (estado == "aprobado"
                and estado_renovacion(existente) == RENOVACION_PENDIENTE):
            # D4 (#16): el monto tiene que ser el precio del plan para renovar.
            if not _monto_coincide_con_el_plan(db, suscripcion, monto):
                _marcar_monto_no_coincide(db, existente, suscripcion, monto)
                return RESULTADO_MONTO_NO_COINCIDE
            renovado = renovar_cobro_aprobado(db, existente, suscripcion) is not None
            # Comprobante: sólo si la renovación quedó aplicada; el helper además
            # garantiza un solo envío por cobro (marca `comprobante_enviado`).
            avisar_comprobante_cobro(db, existente, suscripcion)
            if not renovado:
                return RESULTADO_RENOVACION_FALLIDA
        return RESULTADO_COBRO_ACTUALIZADO

    pago = Pago(
        tenant_id=suscripcion.tenant_id,
        usuario_id=suscripcion.usuario_id,
        concepto="membresia",
        referencia_tipo="suscripcion",
        referencia_id=suscripcion.id,
        monto_clp=monto,
        moneda=str(cobro.get("currency_id") or "CLP")[:3].upper(),
        estado=estado,
        proveedor="mercadopago",
        origen="mercadopago",
        external_reference=referencia,
    )
    _completar_pago(pago, cobro, estado)
    incluido_en_apertura = False
    if estado == "aprobado":
        # Hallazgo #26: pagador del cobro aprobado -> `suscripciones.mp_payer_id`.
        # Va ANTES del INSERT/commit de abajo: viaja en la misma transacción.
        _guardar_payer(suscripcion, cobro)
        # D1 (hallazgo #1): el PRIMER cobro del preapproval paga el mes que ya abrió
        # la autorización, así que se marca APLICADO con motivo y NO extiende nada.
        # Los cobros siguientes nacen PENDIENTES y renuevan como siempre.
        incluido_en_apertura = _cobro_incluido_en_apertura(db, pago, suscripcion)
        if incluido_en_apertura:
            _marcar_renovacion(pago, aplicada=True,
                               motivo=MOTIVO_INCLUIDO_EN_APERTURA)
        else:
            # Nace PENDIENTE de renovación: si el proceso muere antes de aplicarla, la
            # conciliación diaria igual lo encuentra con `renovacion_aplicada = false`.
            _marcar_renovacion(pago, aplicada=False)
        # Hallazgo #4: el ingreso en caja va en la MISMA transacción del cobro
        # (`db.commit()` de abajo). Si el INSERT choca por el UNIQUE de
        # `external_reference` (otra ejecución del mismo aviso), el rollback se
        # lleva también este ingreso: nunca queda plata contada dos veces.
        _registrar_ingreso_cobro(db, pago, suscripcion)
        # Gemela de la rama de arriba: acá NO se toma `FOR UPDATE` porque la fila
        # todavía no existe y el UNIQUE de `external_reference` (mismo commit) deja
        # que SÓLO UNA transacción inserte el pago ⇒ sólo una escribe la caja. La
        # marca queda igual, para que cualquier camino posterior lo sepa.
        _marcar_caja_registrada(pago)
    db.add(pago)
    try:
        # 1a) El PAGO se guarda en SU PROPIA transacción: se responde 200 por él pase
        # lo que pase con la renovación.
        db.commit()
    except IntegrityError:
        # Carrera con otra ejecución del mismo aviso: el UNIQUE hizo su trabajo.
        db.rollback()
        logger.info(
            "MP suscripciones: cobro %s registrado en paralelo; no se duplica",
            referencia)
        return RESULTADO_DUPLICADO

    logger.info(
        "MP suscripciones: cobro %s registrado (suscripción #%s, monto=%s %s, "
        "estado=%s)", referencia, suscripcion.id, monto,
        pago.moneda or "CLP", estado)
    if estado == "rechazado":
        # Primera vez que ESTE cobro queda rechazado (la fila acaba de nacer).
        _avisar_cobro_rechazado(db, pago, suscripcion)
        return RESULTADO_COBRO_REGISTRADO
    if estado != "aprobado":
        return RESULTADO_COBRO_REGISTRADO

    if incluido_en_apertura:
        # Hallazgo #1: el cobro paga el mes que la autorización ya abrió. Se registra
        # (y se cobra en caja), se manda el comprobante y NO se corre la fecha.
        logger.info(
            "MP suscripciones: el cobro %s es el PRIMER MES del preapproval "
            "(incluido en la apertura de la suscripción #%s); el periodo NO se "
            "extiende", referencia, suscripcion.id)
        avisar_comprobante_cobro(db, pago, suscripcion)
        return RESULTADO_COBRO_REGISTRADO

    # D4 (#16): si el monto NO es el precio del plan no se renueva. El pago ya está
    # guardado (la plata entró) y queda con la marca + el aviso al admin.
    if not _monto_coincide_con_el_plan(db, suscripcion, monto):
        _marcar_monto_no_coincide(db, pago, suscripcion, monto)
        return RESULTADO_MONTO_NO_COINCIDE

    # 1b/1c/1d) Renovación en su propia transacción (ver `renovar_cobro_aprobado`).
    renovado = renovar_cobro_aprobado(db, pago, suscripcion) is not None
    # Comprobante: sólo si la renovación recién quedó APLICADA. Si quedó pendiente
    # no se avisa nada: lo manda la conciliación diaria al aplicarla, con la fecha
    # nueva, así el correo nunca anuncia un periodo que todavía no se extendió.
    avisar_comprobante_cobro(db, pago, suscripcion)
    return RESULTADO_COBRO_REGISTRADO if renovado else RESULTADO_RENOVACION_FALLIDA


# ── ALTA desde el box (`POST /pagos/suscripcion`) ───────────────────────────
class ErrorSuscripcion(Exception):
    """Error de negocio del alta (el endpoint lo traduce a HTTP).

    Igual que `services/pagos.ErrorPago`: `status_code` es el código con el que se
    responde y `detalle` el mensaje que ve el alumno (nunca un 500).

    `motivo` es el código CORTO y estable de la regla que rechazó el alta
    (`requiere_compra_previa`, `solo_planes_mensuales`, ...), igual que
    `mercadopago_cliente.PagoOnlineNoDisponible.motivo`: sirve para tests y para el
    log, sin agregarle campos al JSON del endpoint (que sigue devolviendo `detail`).
    """

    def __init__(self, detalle: str, status_code: int = 400,
                 motivo: Optional[str] = None):
        super().__init__(detalle)
        self.detalle = detalle
        self.status_code = status_code
        self.motivo = motivo


MENSAJE_YA_ACTIVA = ("Ya tienes este plan activo: no necesitas pagarlo de nuevo. "
                     "Si quieres renovarlo, escríbele al box.")
MENSAJE_NO_VERIFICABLE = ("No pudimos verificar tu suscripción anterior en Mercado "
                          "Pago. Revisa tu plan y vuelve a intentarlo en unos minutos.")
# Carrera del alta (migración 082): otra solicitud del MISMO alumno+plan ya tiene
# una fila `pendiente` y todavía no alcanzó a guardar su `mp_preapproval_id`.
MENSAJE_EN_PROCESO = ("Ya hay una suscripción en proceso para este plan. "
                      "Espera unos segundos y revisa tu suscripción antes de "
                      "reintentar.")

# ── Guardas del ALTA recurrente (auditoría 2026-12, hallazgo #11) ───────────
# D5: el cobro automático SOLO se inicia si el alumno ya tiene al menos una compra
# aprobada previa (si no, sería su primera compra hecha por débito automático, sin
# ningún pago confirmado en el box).
MOTIVO_REQUIERE_COMPRA_PREVIA = "requiere_compra_previa"
MENSAJE_REQUIERE_COMPRA_PREVIA = (
    "El cobro automático se activa sólo si ya tienes una compra aprobada en el "
    "box. Compra un plan (o pídele al box que active el tuyo) y vuelve a "
    "intentarlo."
)
# Sólo planes MENSUALES: el `preapproval` cobra `frequency=1 / frequency_type=months`
# (ver `mercadopago_cliente.crear_preapproval`), así que un plan de 90/180/365 días
# cobraría un mes y daría tres/seis/doce: los planes largos quedan en pago normal.
MOTIVO_SOLO_PLANES_MENSUALES = "solo_planes_mensuales"
MENSAJE_SOLO_PLANES_MENSUALES = (
    "El cobro automático es sólo para planes mensuales. Este plan es de otra "
    "duración: págalo con el checkout normal."
)
# La duración de un plan se representa SÓLO con `planes.duracion_dias` (Integer,
# default 30): no hay `es_mensual` ni "periodicidad" en el esquema. "Mensual" =
# exactamente 30 días, que es el default del modelo y el valor de todos los planes
# mensuales del repo (`fin_de_plan_chile(inicio, 30)`).
DIAS_PLAN_MENSUAL = 30

# ── MONTO DISTINTO AL DEL PLAN (auditoría 2026-12, hallazgo #16 / decisión D4) ──
# Un cobro recurrente cuyo monto no es el precio del plan NO renueva el periodo:
# se registra el pago (la plata entró), se deja la marca con este motivo y se avisa
# a los admins del box. Renovar con un monto raro regalaría o cobraría de más todos
# los meses, porque `transaction_amount` es el que se repite.
MOTIVO_MONTO_NO_COINCIDE = "monto_no_coincide"
# Resultado que `procesar_cobro` devuelve al webhook (200) cuando no renovó por esto.
RESULTADO_MONTO_NO_COINCIDE = "monto_no_coincide"
# `tipo` del aviso en la campana del admin. `notificaciones.tipo` es VARCHAR(20):
# `monto_no_coincide` (17) entra; `pago_monto_no_coincide` (21) NO entraría.
TIPO_AVISO_ADMIN_MONTO_NO_COINCIDE = "monto_no_coincide"
# `tipo` del aviso de ADMIN cuando un cobro recurrente es RECHAZADO por MP. Antes
# sólo se avisaba al ALUMNO, así que el box no se enteraba de un débito rebotando.
# `notificaciones.tipo` es VARCHAR(20): `cobro_rech_admin` (16) entra.
TIPO_AVISO_ADMIN_COBRO_RECHAZADO = "cobro_rech_admin"

# ── Interruptor del COBRO AUTOMÁTICO (decisión de negocio 2026-11-26) ─────────
# `POST /pagos/suscripcion` crea un `preapproval` de Mercado Pago: el alumno
# autoriza que MP le cobre SOLO todos los meses. Esa función se deja en el
# código (no se borra) pero APAGADA por defecto: el cobro automático no se ofrece
# hasta que el negocio lo habilite explícitamente con
# `MP_SUSCRIPCION_RECURRENTE_HABILITADA=true`. El pago único (`/pagos/membresia`)
# no depende de esta bandera.
# La bandera es un SETTING (`app/core/config.py`, `bool = False`) y no un
# `os.getenv` suelto: se valida al arrancar y queda declarada junto al resto de la
# configuración de pagos (`render.yaml`, `.env.example`).
MENSAJE_RECURRENTE_APAGADA = ("El cobro automático no está habilitado en este box. "
                              "Paga tu plan con el checkout normal.")


def suscripcion_recurrente_habilitada() -> bool:
    """¿Está habilitado el cobro automático? **Apagado por defecto** (fail-closed).

    Sale de `settings.MP_SUSCRIPCION_RECURRENTE_HABILITADA` (default `False`): el
    valor lo decide la configuración del entorno, no un `getenv` disperso.
    """
    return bool(settings.MP_SUSCRIPCION_RECURRENTE_HABILITADA)


def _abrir_periodo(db: Session, suscripcion: Suscripcion) -> None:
    """Reinicia la ventana del plan en el momento en que MP lo autoriza.

    La fila nace `pendiente` con la `fecha_expiracion` ya calculada, pero entre el
    alta y la autorización pueden pasar días (el alumno abandona el checkout y
    vuelve): sin esto el acceso se cortaría antes de tiempo —o el job nocturno la
    marcaría `vencido` apenas MP la activa—. Se llama SÓLO al pasar a `activo`
    (`vencido` -> `activo` o `inactiva` -> `activo` también son un periodo nuevo);
    una suscripción que ya estaba activa no entra acá porque no hay transición.
    """
    if not suscripcion.plan_id:
        return
    plan = db.query(Plan).filter(Plan.id == suscripcion.plan_id).first()
    if plan is None:
        return
    inicio = ahora_santiago()
    suscripcion.fecha_inicio = inicio
    suscripcion.fecha_expiracion = fin_de_plan_chile(inicio, plan.duracion_dias)


def _extender_periodo(db: Session, suscripcion: Suscripcion) -> Optional[datetime]:
    """Corre el vencimiento del plan al cobrarse un periodo nuevo. NO toca nada más.

    POR QUÉ EXISTE: `_abrir_periodo` fija el primer periodo cuando MP autoriza el
    `preapproval`, y hasta hoy era el ÚNICO lugar que escribía
    `fecha_expiracion` en este flujo. Un cobro recurrente aprobado (`procesar_cobro`)
    paga el mes SIGUIENTE: sin esto, al terminar el primer periodo el alumno perdía
    el acceso aunque Mercado Pago ya le hubiera cobrado.

    EL ANCLA NUNCA VA HACIA ATRÁS: `ancla = max(vencimiento actual, hoy)` (días de
    Chile, con `fecha_chile`). Así
      * un cobro que llega ANTES de que termine el periodo no le regala al alumno
        los días que todavía le quedaban (se suman al vencimiento real);
      * un cobro ATRASADO (MP reintenta cada 15 min durante días) no le descuenta
        días ya pagados: el periodo nuevo arranca hoy, completo.

    El vencimiento se escribe con `fin_de_plan_chile` —la ÚNICA definición del fin
    de un plan en el sistema (`ancla + duracion_dias` días, 23:59:59 hora de
    Chile)— así que un cobro mensual vence el mismo día que lo haría un alta o una
    renovación por cualquier otro camino (y respeta el cambio de hora de Chile).

    Devuelve la fecha escrita (`None` si no había plan que leer). Deliberadamente
    NO toca `estado`, `fecha_inicio` ni créditos: acá sólo se corre la FECHA. El cupo
    y el acceso los ajusta `_renovar_por_cobro_aprobado`, que es quien decide si al
    periodo nuevo le corresponde reponer clases y devolver el acceso.
    """
    if not suscripcion.plan_id:
        return None
    plan = db.query(Plan).filter(Plan.id == suscripcion.plan_id).first()
    if plan is None:
        return None
    hoy = hoy_santiago()
    previo = fecha_chile(suscripcion.fecha_expiracion) or hoy
    ancla = max(previo, hoy)
    suscripcion.fecha_expiracion = fin_de_plan_chile(ancla, plan.duracion_dias)
    return suscripcion.fecha_expiracion


def _reponer_cupo(db: Session, suscripcion: Suscripcion) -> Optional[int]:
    """Deja `creditos_disponibles` en las clases del plan al renovar. NO acumula.

    REGLA DE NEGOCIO (decidida): las clases NO se acumulan. Al empezar un periodo
    pagado el cupo vuelve al valor del plan y lo que sobraba se pierde — si se
    sumara, un alumno que no va nunca acumularía clases de meses ya pagados y podría
    usarlas todas después.

    Un plan ILIMITADO no tiene número que reponer (`creditos_de_plan` devuelve
    `None` = "∞"): se deja la columna como está. Se escribe SÓLO
    `creditos_disponibles`; `creditos_totales` es el snapshot del alta y no se toca
    acá (ver el reporte: si el plan cambió de cupo, los dos números pueden diferir).

    Devuelve el cupo escrito (`None` si ilimitado o sin plan). NO commitea.
    """
    if not suscripcion.plan_id:
        return None
    plan = db.query(Plan).filter(Plan.id == suscripcion.plan_id).first()
    if plan is None:
        return None
    cupo = creditos_de_plan(plan)
    if cupo is None:
        return None
    suscripcion.creditos_disponibles = cupo
    return cupo


def _reactivar_acceso(suscripcion: Suscripcion) -> bool:
    """Devuelve el acceso que cortó MERCADO PAGO cuando llega un cobro aprobado.

    Caso real: el alumno cancela el cobro automático, pero MP aprueba un cobro que
    ya estaba en curso. Sin esto el pago quedaba registrado y el alumno seguía sin
    acceso aunque había pagado el periodo.

    Se reactiva SÓLO la `inactiva` que nació de MP (`mp_estado` `cancelled`/`paused`,
    ver `MP_ESTADOS_INACTIVA`). Una `inactiva` por cualquier otro motivo (baja del
    box, suspensión manual) se queda `inactiva`: un cobro suelto no puede devolverle
    el acceso a quien el box dio de baja. Y el acceso que vuelve dura LO PAGADO:
    si no hay otro cobro, al vencer la fecha el job la pasa a `vencido`.

    Devuelve True si reactivó. NO commitea.
    """
    if valor_estado(suscripcion.estado) != EstadoSuscripcion.inactiva.value:
        return False
    mp_estado = str(suscripcion.mp_estado or "").strip().lower()
    if mp_estado not in MP_ESTADOS_INACTIVA:
        return False
    suscripcion.estado = EstadoSuscripcion.activo
    return True


def _renovar_por_cobro_aprobado(db: Session, suscripcion: Suscripcion):
    """Aplica un cobro APROBADO por PRIMERA vez: periodo + cupo + acceso.

    Es el punto único de la renovación, y NO commitea a propósito: `procesar_cobro`
    cierra esta MISMA transacción con el registro del cobro, así un fallo en
    cualquiera de los dos deja la base como estaba (ni cobro sin periodo, ni medio
    periodo sin cobro).

    Devuelve el resumen de lo aplicado (`None` si no había plan que leer: sin plan no
    hay periodo que correr y tampoco se toca el acceso, que se justifica por el
    periodo pagado).
    """
    fecha = _extender_periodo(db, suscripcion)
    if fecha is None:
        return None
    return {
        "fecha_expiracion": fecha,
        "creditos_disponibles": _reponer_cupo(db, suscripcion),
        "reactivada": _reactivar_acceso(suscripcion),
    }


class RenovacionSinPlan(Exception):
    """La suscripción no tiene plan legible: no hay periodo que renovar."""


def _reservar_version(db: Session, suscripcion: Suscripcion, *,
                      version_leida: int) -> bool:
    """Control de concurrencia OPTIMISTA sobre `suscripciones.version` (098).

    UPDATE condicional: sólo avanza la fila el proceso que sigue viendo la versión
    que leyó (`WHERE id = :id AND version = :v`), y la deja en `v + 1`. Si otra
    transacción ya la cambió, `rowcount` es 0 y este proceso NO aplica su escritura.

    No usa el ORM a propósito: la sesión es `autoflush=False`, así que un `UPDATE`
    por ORM podría no emitirse antes de la comprobación (misma trampa que duplicaba
    la caja, hallazgo de concurrencia). NO commitea.
    """
    filas = db.execute(
        text("UPDATE suscripciones SET version = version + 1 "
             "WHERE id = :id AND version = :v"),
        {"id": suscripcion.id, "v": int(version_leida)}).rowcount
    return filas == 1


def renovar_cobro_aprobado(db: Session, pago: Pago,
                           suscripcion: Suscripcion) -> Optional[dict]:
    """Renueva el periodo de un cobro APROBADO y deja la marca en el pago.

    Punto ÚNICO de la renovación: lo llaman `procesar_cobro` (webhook) y
    `maintenance/reconciliar_renovaciones_mp.py` (conciliación diaria).

    El PAGO ya está guardado antes de entrar acá, así que un fallo NO puede perder el
    cobro: se revierte sólo lo que alcanzó a escribir la renovación (fecha, cupo,
    estado) y el pago queda con `renovacion_aplicada = false` para que otro camino lo
    reintente. Commitea ella misma (la transacción es del llamador).

    Devuelve el resumen (`fecha_expiracion`, `creditos_disponibles`, `reactivada`) o
    `None` si no se pudo aplicar. Si OTRO proceso ya la había aplicado, devuelve
    `{"ya_aplicada": True}`: no es un error y no se toca nada. Si el MONTO del cobro
    no es el precio del plan devuelve `{"monto_no_coincide": True}` y deja el pago
    marcado con ese motivo, sin renovar (D4, hallazgo #16): así tampoco renueva la
    conciliación diaria, que entra por esta misma función.
    """
    referencia = pago.external_reference
    # Bloqueo de la fila del COBRO + relectura de la marca: el webhook y la
    # conciliación pueden coincidir en el mismo cobro, y sólo uno debe renovar.
    fila = (db.query(Pago)
            .filter(Pago.id == pago.id)
            .populate_existing()
            .with_for_update()
            .first())
    if fila is not None and estado_renovacion(fila) != RENOVACION_PENDIENTE:
        logger.info(
            "MP suscripciones: el cobro %s ya tenía la renovación aplicada (otro "
            "proceso se adelantó); no se renueva de nuevo", referencia)
        db.rollback()          # suelta el bloqueo sin escribir nada
        return {"ya_aplicada": True}

    # Versión de la suscripción que ESTE aviso leyó: la renovación sólo se aplica si
    # sigue siendo ésa (control optimista; ver `_reservar_version`).
    version_leida = int(getattr(suscripcion, "version", 0) or 0)

    # D4 (hallazgo #16): un cobro cuyo monto NO es el del plan no renueva NUNCA,
    # ni siquiera desde la conciliación diaria (que también entra por acá).
    if not _monto_coincide_con_el_plan(db, suscripcion, pago.monto_clp):
        db.rollback()          # suelta el bloqueo antes de marcar
        _marcar_monto_no_coincide(db, pago, suscripcion, pago.monto_clp)
        return {"monto_no_coincide": True}

    try:
        resultado = _renovar_por_cobro_aprobado(db, suscripcion)
        if resultado is None:
            raise RenovacionSinPlan("la suscripción no tiene un plan legible")
    except Exception as error:  # noqa: BLE001 - el cobro ya está cobrado
        db.rollback()
        logger.exception(
            "MP suscripciones: la renovación del cobro %s FALLÓ (%s); el pago queda "
            "guardado y se reintenta con el próximo aviso o con "
            "maintenance/reconciliar_renovaciones_mp.py",
            referencia, type(error).__name__)
        _marcar_fallo_renovacion(db, pago, type(error).__name__)
        return None

    # Control de concurrencia OPTIMISTA (`suscripciones.version`, migración 098):
    # sólo aplica la renovación el proceso que sigue viendo la versión que leyó. Si
    # otro aviso ya la cambió, se descarta lo aplicado acá y se responde lo mismo que
    # cuando el pago ya estaba renovado (no es un error: la otra transacción lo hizo).
    if not _reservar_version(db, suscripcion, version_leida=version_leida):
        db.rollback()
        logger.info(
            "MP suscripciones: la suscripción #%s cambió de versión mientras se "
            "renovaba el cobro %s (otro proceso se adelantó); no se aplica la "
            "renovación de este aviso", suscripcion.id, referencia)
        return {"ya_aplicada": True}

    _marcar_renovacion(pago, aplicada=True)
    db.commit()
    logger.info(
        "MP suscripciones: cobro %s renovado; periodo hasta %s, cupo=%s, "
        "reactivada=%s (suscripción #%s)", referencia,
        resultado["fecha_expiracion"], resultado["creditos_disponibles"],
        resultado["reactivada"], suscripcion.id)
    return resultado


def _marcar_fallo_renovacion(db: Session, pago: Pago, motivo: str) -> None:
    """Deja `renovacion_aplicada = false` (+ motivo) en su propia transacción.

    Best-effort: si tampoco se puede escribir se loguea. El pago nació con la marca
    en `false` (o la traía), así que la conciliación igual lo encuentra.
    """
    try:
        _marcar_renovacion(pago, aplicada=False, error=motivo)
        db.commit()
    except Exception:  # pragma: no cover - la marca es best-effort
        db.rollback()
        logger.exception(
            "MP suscripciones: no se pudo marcar la renovación pendiente del pago")


# ── Avisos al alumno (campana + correo) por el cobro y por la baja en MP ──────
def _monto_texto(monto) -> str:
    """`44000` -> `$44.000` (formato chileno, el mismo de la campana del admin)."""
    try:
        return f"${int(monto):,}".replace(",", ".")
    except (TypeError, ValueError):
        return "$0"


def _fecha_texto(valor) -> Optional[str]:
    """Fecha de CHILE de un instante -> `31/10/2026` (`None` si no hay dato)."""
    if valor is None:
        return None
    dia = fecha_chile(valor)
    return f"{dia:%d/%m/%Y}" if dia is not None else None


def _usuario_y_plan(db: Session, usuario_id, plan_id):
    """`(Usuario, Plan)` para armar un aviso; `(None, None)` si no se pueden leer.

    Best-effort: es sólo para el texto de un aviso, así que una consulta que falla
    no puede tumbar el cobro ni la renovación.
    """
    try:
        usuario = (db.query(Usuario).filter(Usuario.id == usuario_id).first()
                   if usuario_id else None)
        plan = (db.query(Plan).filter(Plan.id == plan_id).first()
                if plan_id else None)
        return usuario, plan
    except Exception as error:  # pragma: no cover - best-effort
        logger.warning(
            "MP suscripciones: no se pudieron leer los datos del aviso "
            "(usuario %s, plan %s): %s", usuario_id, plan_id, error)
        return None, None


def _nombre_plan(plan) -> str:
    """Nombre del plan para el aviso ("tu plan" si no se pudo leer)."""
    nombre = getattr(plan, "nombre", None)
    return str(nombre) if nombre else "tu plan"


def _enviar_correo_aviso(tipo: str, usuario, nombre_plan: str,
                         monto_txt: Optional[str] = None,
                         vence_txt: Optional[str] = None) -> None:
    """Manda el correo del aviso (import perezoso: `email_service` es pesado).

    Los cuatro correos viven en `app/services/email_service.py` con el mismo patrón
    que `send_plan_rechazado` (escapan nombre/plan y registran en
    `notificaciones_enviadas` con su `tipo`). Cualquier fallo lo captura
    `_avisar_alumno`.
    """
    from app.services import email_service as correos

    alumno_id = getattr(usuario, "id", None)
    if tipo == TIPO_AVISO_COBRO_APROBADO:
        correos.send_cobro_aprobado(
            usuario.nombre, usuario.correo, nombre_plan, monto_txt, vence_txt,
            alumno_id=alumno_id)
    elif tipo == TIPO_AVISO_COBRO_RECHAZADO:
        correos.send_cobro_rechazado(
            usuario.nombre, usuario.correo, nombre_plan, alumno_id=alumno_id)
    elif tipo == TIPO_AVISO_SUSC_CANCELADA:
        correos.send_suscripcion_cancelada(
            usuario.nombre, usuario.correo, nombre_plan, vence_txt,
            alumno_id=alumno_id)
    elif tipo == TIPO_AVISO_SUSC_PAUSADA:
        correos.send_suscripcion_pausada(
            usuario.nombre, usuario.correo, nombre_plan, vence_txt,
            alumno_id=alumno_id)


def _avisar_alumno(db: Session, *, usuario, tipo: str, mensaje: str,
                   nombre_plan: str, monto_txt: Optional[str] = None,
                   vence_txt: Optional[str] = None) -> bool:
    """Campana del alumno + correo, cada uno con su try/except.

    Un aviso NUNCA puede revertir un cobro, una renovación ni una baja: si algo
    falla se loguea un warning y el negocio sigue. Se llama siempre DESPUÉS del
    commit del negocio (ver los llamadores).

    Devuelve `True` SÓLO si el CORREO salió (la campana no cuenta): es lo que
    `avisar_comprobante_cobro` necesita para decidir si deja la marca
    `comprobante_enviado` (hallazgo #20). Sin usuario no hay correo posible.
    """
    if usuario is None:
        return False
    try:
        notificar_alumno(db, usuario.id, tipo, mensaje)
    except Exception as error:  # pragma: no cover - la primitiva ya es best-effort
        logger.warning(
            "MP suscripciones: no se pudo crear el aviso '%s' del alumno %s: %s",
            tipo, usuario.id, error)
    try:
        _enviar_correo_aviso(tipo, usuario, nombre_plan, monto_txt, vence_txt)
    except Exception as error:  # pragma: no cover - best-effort
        logger.warning(
            "MP suscripciones: no se pudo mandar el correo '%s' del alumno %s: %s",
            tipo, usuario.id, error)
        return False
    return True


def avisar_comprobante_cobro(db: Session, pago: Pago,
                             suscripcion: Suscripcion) -> bool:
    """Comprobante del cobro mensual APROBADO: UNA vez y sólo si ya renovó.

    Dos condiciones, en este orden:

    1. la renovación de ESE cobro quedó APLICADA (`renovacion_aplicada = true`). Si
       quedó pendiente todavía no hay periodo nuevo que comprobar, así que NO se
       avisa nada: el comprobante lo manda la conciliación diaria
       (`maintenance/reconciliar_renovaciones_mp.py`) cuando aplica la renovación,
       con la fecha nueva;
    2. el comprobante no se mandó antes (`comprobante_enviado` en `detalle_json`):
       un reintento del webhook o una segunda pasada de la conciliación no repiten
       ni la campana ni el correo.

    La marca se guarda DESPUÉS del envío, y sólo si el correo salió (hallazgo #20):
    antes se escribía ANTES de mandar, así que un SMTP caído dejaba el cobro
    marcado como "comprobante enviado" y el alumno no lo recibía nunca. Ahora, si
    el envío falla la marca NO queda y el próximo aviso del mismo cobro (o la
    conciliación, si la renovación sigue pendiente) lo reintenta.
    Best-effort: cualquier error se loguea y NUNCA revierte el cobro ni la
    renovación (la sesión y su rollback son del llamador).

    Devuelve True si mandó el comprobante en esta llamada.
    """
    referencia = getattr(pago, "external_reference", "?")
    try:
        if estado_renovacion(pago) != RENOVACION_APLICADA:
            logger.info(
                "MP suscripciones: el cobro %s todavía no renovó; el comprobante "
                "sale cuando la renovación se aplique", referencia)
            return False
        if comprobante_enviado(pago):
            logger.info(
                "MP suscripciones: el comprobante del cobro %s ya se había enviado",
                referencia)
            return False

        usuario, plan = _usuario_y_plan(
            db, getattr(pago, "usuario_id", None),
            getattr(suscripcion, "plan_id", None))
        nombre_plan = _nombre_plan(plan)
        monto_txt = _monto_texto(getattr(pago, "monto_clp", None))
        vence_txt = _fecha_texto(getattr(suscripcion, "fecha_expiracion", None))
        mensaje = f"✅ Cobramos tu plan {nombre_plan} ({monto_txt})."
        if vence_txt:
            mensaje += f" Tu nueva fecha de vencimiento es el {vence_txt}."
        correo_ok = _avisar_alumno(
            db, usuario=usuario, tipo=TIPO_AVISO_COBRO_APROBADO,
            mensaje=mensaje, nombre_plan=nombre_plan,
            monto_txt=monto_txt, vence_txt=vence_txt)
        if not correo_ok:
            # La marca NO se escribe: el comprobante se reintenta en el próximo
            # aviso del cobro. La campana, si salió, ya quedó (no se duplica más
            # de lo que permite `notificar_alumno`).
            logger.warning(
                "MP suscripciones: el comprobante del cobro %s NO se pudo enviar; "
                "queda sin marca para reintentar", referencia)
            return False

        # Recién ACÁ, con el correo ya enviado, se deja la marca.
        _marcar_comprobante(pago, enviado=True)
        db.commit()
        return True
    except Exception as error:  # pragma: no cover - best-effort
        logger.warning("MP suscripciones: comprobante del cobro %s omitido: %s",
                       referencia, error)
        return False


def _avisar_cobro_rechazado(db: Session, pago: Pago,
                            suscripcion: Suscripcion) -> None:
    """Cobro mensual RECHAZADO (primera vez): campana + correo, texto neutro.

    Mercado Pago reintenta solo: el texto NO le pide al alumno pagar de nuevo, sólo
    revisar su medio de pago.
    """
    try:
        usuario, plan = _usuario_y_plan(
            db, getattr(pago, "usuario_id", None),
            getattr(suscripcion, "plan_id", None))
        nombre_plan = _nombre_plan(plan)
        mensaje = (f"Tu pago mensual del plan {nombre_plan} no se completó. "
                   "Mercado Pago reintentará el cobro. Si quieres evitar cortes, "
                   "revisa tu medio de pago en la app.")
        _avisar_alumno(db, usuario=usuario, tipo=TIPO_AVISO_COBRO_RECHAZADO,
                       mensaje=mensaje, nombre_plan=nombre_plan)

        # ── Aviso a los ADMINS del box ──────────────────────────────────────
        # Mismo mecanismo que `_avisar_admin_monto_no_coincide`: un cobro
        # recurrente que rebota NO se veía en ningún lado del panel y el admin se
        # enteraba recién cuando el alumno perdía el acceso. Best-effort: un aviso
        # NUNCA puede tumbar el cobro.
        try:
            nombre_alumno = (getattr(usuario, "nombre", None) or "Un alumno")
            monto_txt = _monto_texto(getattr(pago, "monto_clp", None))
            fecha_txt = (_fecha_texto(getattr(pago, "created_at", None))
                         or _fecha_texto(ahora_santiago()) or "?")
            mensaje_admin = (
                f"⚠️ Cobro recurrente RECHAZADO: {nombre_alumno} no pudo pagar el "
                f"plan {nombre_plan} ({monto_txt}) el {fecha_txt}. Mercado Pago "
                "reintentará solo; revisa el medio de pago del alumno si se repite.")
            creados = notificar_admins_del_tenant(
                db, suscripcion.tenant_id, TIPO_AVISO_ADMIN_COBRO_RECHAZADO,
                mensaje_admin)
            logger.info(
                "MP suscripciones: cobro rechazado del pago %s avisado a %s "
                "admin(es) del box %s",
                getattr(pago, "external_reference", "?"), creados,
                suscripcion.tenant_id)
        except Exception as error:  # pragma: no cover - best-effort
            logger.warning(
                "MP suscripciones: no se pudo avisar a los admin(es) del cobro "
                "rechazado %s: %s",
                getattr(pago, "external_reference", "?"), error)
    except Exception as error:  # pragma: no cover - best-effort
        logger.warning("MP suscripciones: aviso del cobro %s omitido: %s",
                       getattr(pago, "external_reference", "?"), error)


def _avisar_cobro_automatico_terminado(db: Session, suscripcion: Suscripcion,
                                       status: str) -> None:
    """Aviso de que el cobro automático TERMINÓ (`cancelled` / `paused`).

    Se llama desde `procesar_preapproval` DESPUÉS del commit y sólo dentro del gate de
    transición (una sola vez por cambio de status de MP). Otro `status` no avisa.

    El acceso NO se corta: el alumno conserva el periodo que ya pagó, así que el
    mensaje promete el acceso hasta `fecha_expiracion` (el día de vencimiento vale
    completo, `vigente_el_dia`). Si ese periodo YA venció, la frase del acceso no se
    dice: no hay nada que prometer.
    """
    estado_mp = str(status or "").strip().lower()
    if estado_mp == "cancelled":
        tipo, verbo = TIPO_AVISO_SUSC_CANCELADA, "Cancelaste"
    elif estado_mp == "paused":
        tipo, verbo = TIPO_AVISO_SUSC_PAUSADA, "Pausaste"
    else:
        return
    try:
        usuario, plan = _usuario_y_plan(
            db, getattr(suscripcion, "usuario_id", None),
            getattr(suscripcion, "plan_id", None))
        nombre_plan = _nombre_plan(plan)
        vence_txt = _fecha_texto(getattr(suscripcion, "fecha_expiracion", None))
        # "Sigue con acceso" = la fila DA acceso hoy: no es `pendiente`/`rechazado`
        # (nunca dio acceso: un checkout abandonado tiene fecha pero no periodo
        # pagado) y su día de vencimiento todavía no pasó.
        sigue_vigente = (
            bool(vence_txt)
            and valor_estado(suscripcion.estado) not in ESTADOS_SUSCRIPCION_NUNCA_VIGENTES
            and vigente_el_dia(getattr(suscripcion, "fecha_expiracion", None)))
        mensaje = f"{verbo} el cobro automático de tu plan {nombre_plan}."
        if sigue_vigente:
            mensaje += f" Tu acceso sigue hasta el {vence_txt}."
        mensaje += " Para seguir, compra un plan desde la app."
        _avisar_alumno(db, usuario=usuario, tipo=tipo, mensaje=mensaje,
                       nombre_plan=nombre_plan,
                       vence_txt=vence_txt if sigue_vigente else None)
    except Exception as error:  # pragma: no cover - best-effort
        logger.warning(
            "MP suscripciones: aviso del fin del cobro automático de la "
            "suscripción #%s omitido: %s",
            getattr(suscripcion, "id", "?"), error)


def _cerrar_oferta_pagada(db: Session, suscripcion: Suscripcion) -> int:
    """Cierra como `pagada` la oferta de plan promo de este cobro recurrente.

    El cobro automático de Mercado Pago confirma el pago igual que Checkout Pro
    (`activar_plan`): cuando el preapproval queda autorizado —se active el plan
    o quede EN COLA— la oferta tiene que cerrarse y su aviso salir de la
    campana del alumno. BEST-EFFORT: un problema al cerrar la oferta nunca corta
    el cobro (adentro `marcar_pagada` ya se traga los errores y acá se repite el
    guard).
    """
    try:
        # Import perezoso: `ofertas_plan` importa los modelos y la auditoría; no
        # hace falta cargarlo para el resto del módulo.
        from app.services import ofertas_plan
        return ofertas_plan.marcar_pagada(
            db, tenant_id=suscripcion.tenant_id,
            alumno_id=suscripcion.usuario_id, plan_id=suscripcion.plan_id)
    except Exception as e:      # noqa: BLE001 — la oferta nunca corta el cobro
        logger.warning(
            "No se pudo cerrar la oferta de plan del alumno %s: %s",
            suscripcion.usuario_id, e)
        return 0


def _encolar_recurrente(db: Session, suscripcion: Suscripcion) -> int:
    """Deja el cobro recurrente EN COLA (`SolicitudPlan` 'en_cola') sin activarlo.

    Sólo se llama cuando el preapproval llega `authorized` pero el alumno YA tiene
    otra membresía pagada vigente y usable. El plan se activará solo cuando esa
    termine (`activar_planes_en_cola`); la `Suscripcion` pendiente queda como ancla
    del preapproval (su `mp_preapproval_id` sigue siendo el vínculo de MP).

    Idempotente: si el alumno YA tiene un plan en cola (p. ej. un reintento del
    aviso de MP), no se crea otro; se devuelve el id existente.
    """
    ya_en_cola = db.query(SolicitudPlan).filter(
        SolicitudPlan.alumno_id == suscripcion.usuario_id,
        SolicitudPlan.tenant_id == suscripcion.tenant_id,
        SolicitudPlan.estado == "en_cola",
    ).first()
    if ya_en_cola is not None:
        return ya_en_cola.id

    plan = db.query(Plan).filter(Plan.id == suscripcion.plan_id).first()
    precio = monto_clp(plan.precio_clp) if plan and plan.precio_clp else 0
    solicitud = SolicitudPlan(
        tenant_id=suscripcion.tenant_id,
        alumno_id=suscripcion.usuario_id,
        plan_id=suscripcion.plan_id,
        estado="en_cola",
        voucher_url=None,
        certificado_estudiante_url=None,
        precio_clp_snapshot=plan.precio_clp if plan else None,
        precio_final_clp=precio or None,
        # Matrícula: la MISMA regla que los otros flujos, pero acá el snapshot da
        # SIEMPRE `None`: esta rama sólo corre cuando el alumno YA tiene una
        # membresía PAGADA vigente (`plan_vigente_usable` exige `precio_clp > 0`),
        # o sea que nunca es "alumno nuevo". Se deja explícito para que no se
        # olvide si esa regla de cola cambia.
        matricula_clp_snapshot=matricula_service.monto_para_alumno(
            db, suscripcion.tenant_id, suscripcion.usuario_id),
        origen_pago=ORIGEN_MERCADOPAGO,
    )
    db.add(solicitud)
    db.flush()

    # Mismo aviso que la rama en_cola de `activar_plan`: el alumno ve que su plan
    # está pagado y esperando su turno.
    db.add(Notificacion(
        alumno_id=suscripcion.usuario_id,
        tipo="aprobado",
        mensaje=(f"✅ Tu plan {plan.nombre if plan else ''} está pagado y quedó "
                 "EN COLA: se activa automáticamente cuando termine tu plan "
                 "actual."),
        leida=False,
    ))
    return solicitud.id


def _previa_reutilizable(db: Session, alumno_id: int, plan_id: int):
    """La suscripción anterior de ese alumno para ese plan, si tiene `preapproval`.

    Se mira la MÁS RECIENTE con `mp_preapproval_id`: es la única de la que se puede
    saber qué pasó en MP. Sin id nunca se autorizó nada, así que no hay qué reusar.
    """
    return (db.query(Suscripcion)
            .filter(Suscripcion.usuario_id == alumno_id,
                    Suscripcion.plan_id == plan_id,
                    Suscripcion.mp_preapproval_id.isnot(None))
            .order_by(Suscripcion.id.desc())
            .first())


def _es_plan_mensual(plan) -> bool:
    """¿El plan dura UN mes? (hallazgo #11: sólo mensuales en el recurrente).

    La duración de un plan se representa SÓLO con `planes.duracion_dias` (Integer,
    default 30): NO hay `es_mensual` ni periodidad en el esquema. El `preapproval`
    de MP cobra `frequency=1 / frequency_type=months`, así que un plan de 90/180/365
    días cobraría UN mes y daría tres/seis/doce ⇒ sólo entran los `DIAS_PLAN_MENSUAL`.
    """
    try:
        return int(plan.duracion_dias) == DIAS_PLAN_MENSUAL
    except (TypeError, ValueError):   # pragma: no cover - duracion_dias es NOT NULL
        return False


def _tiene_compra_aprobada(db: Session, tenant_id: int, alumno_id: int) -> bool:
    """¿El alumno ya tiene ALGUNA compra aprobada en este box? (D5, hallazgo #11)

    Dos caminos, los dos reales:
      * un pago `aprobado` en `pagos` (Checkout Pro de un plan o del Bazar);
      * una suscripción de un plan PAGADO en el historial: es la MISMA definición de
        "membresía pagada" que usan la matrícula y la regla de la cola
        (`matricula_service.alumno_es_nuevo`), no una nueva.
    """
    pago = (db.query(Pago.id)
            .filter(Pago.tenant_id == tenant_id,
                    Pago.usuario_id == alumno_id,
                    Pago.estado == "aprobado")
            .first())
    if pago is not None:
        return True
    return not matricula_service.alumno_es_nuevo(db, tenant_id, alumno_id)


def crear_suscripcion_mp(db: Session, *, current_user: dict, plan_id: int) -> dict:
    """Crea la suscripción `pendiente` + su `preapproval` y devuelve el checkout.

    Igual que `services/pagos.crear_pago_membresia`, devuelve un dict con lo que el
    endpoint necesita: `suscripcion_id`, `init_point`, `monto_clp` y `estado`.

    Orden deliberado, con el `preapproval` DESPUÉS de la fila:

    1. la fila se crea y se confirma (`commit`) porque `external_reference` necesita
       su id (`sus:<id>`): es el vínculo que el webhook puede usar incluso si el
       aviso llega antes de que se guarde el id de MP;
    2. se crea el `preapproval` y se guarda su `id` en la MISMA fila (el webhook lo
       encuentra por `mp_preapproval_id` desde el primer aviso);
    3. si MP falla, la fila se borra: nunca queda una suscripción fantasma que
       aparezca en el panel del box ni en los reportes;
    4. entre (1) y (2) hay una llamada HTTP real a MP: si otra solicitud del
       MISMO alumno+plan ya confirmó su fila `pendiente` y todavía no guardó su
       `mp_preapproval_id`, el índice único parcial
       `uq_suscripciones_pendiente_por_alumno_plan` (migración 082) rechaza este
       INSERT y se responde 409 ANTES de crear un segundo `preapproval`.

    La fila nace `pendiente`: NO da acceso (`app.core.estados.da_acceso_hoy` exige
    `activo`). El acceso lo abre el webhook con `authorized`.

    La MATRÍCULA configurable NO se cobra en este flujo (decisión del 2026-11-17,
    aprobada): el `preapproval` de MP cobra `transaction_amount` TODOS los meses y
    no existe un "monto del primer pago", así que sumarla acá la cobraría en cada
    renovación. Tampoco hay `SolicitudPlan` en el camino normal donde congelarla
    (sólo en la rama de cola, que por definición es de un alumno NO nuevo). Hoy
    este flujo no tiene pantalla en el frontend (`useCrearSuscripcionMp` sin uso):
    la matrícula se cobra en Checkout Pro y en la transferencia.

    El monto es el **precio de lista** del plan. Los descuentos de una compra (F2) y
    el premio de referidos NO se aplican: acá el cobro se repite todos los meses con
    el `transaction_amount` autorizado, así que congelar un descuento de una sola vez
    lo regalaría para siempre (y el crédito de referido se consume una única vez).

    GUARDAS DEL ALTA (auditoría 2026-12, hallazgo #11) — 409 antes de crear nada:
      * `requiere_compra_previa` (D5): el alumno tiene que tener al menos una compra
        aprobada (un pago `aprobado` o una membresía pagada en el historial);
      * `solo_planes_mensuales`: el `preapproval` cobra todos los meses, así que un
        plan de 90/180/365 días quedaría pagando un mes y recibiendo tres/seis/doce.
    La COLA no cambia: si el alumno ya tiene un plan vigente y usable el cobro sigue
    entrando en cola (`_encolar_recurrente`) como siempre.
    """
    if not suscripcion_recurrente_habilitada():
        # Fail-closed ANTES de tocar la base o Mercado Pago (decisión 2026-11-26):
        # no nace una fila `pendiente` ni se emite un `preapproval`, así que no hay
        # forma de iniciar un cobro automático con la bandera apagada.
        raise ErrorSuscripcion(MENSAJE_RECURRENTE_APAGADA, 503)

    config = mp.configuracion()  # fail-fast: sin pasarela no se escribe nada
    tenant_id = current_user["tenant_id"]
    alumno_id = current_user["usuario_id"]

    plan = db.query(Plan).filter(
        Plan.id == plan_id, Plan.tenant_id == tenant_id).first()
    if plan is None:
        raise ErrorSuscripcion("Plan no encontrado", 404)

    monto = monto_clp(plan.precio_clp)
    if monto <= 0:
        raise ErrorSuscripcion(
            "Ese plan no tiene precio de venta online: pídele al box que te lo active",
            400)

    usuario = db.query(Usuario).filter(Usuario.id == alumno_id).first()
    correo = str(getattr(usuario, "correo", "") or "").strip()
    if "@" not in correo:
        # `payer_email` es obligatorio en `POST /preapproval`: sin correo no hay
        # checkout posible (y el alumno tampoco podría recibir el comprobante).
        raise ErrorSuscripcion(
            "Tu usuario no tiene un correo válido: el box tiene que completarlo "
            "antes de que puedas suscribirte", 400)

    # ── Guardas del ALTA (hallazgo #11) — ANTES de crear la fila o el checkout ──
    # (a) D5: el cobro automático se inicia con una compra aprobada previa.
    if not _tiene_compra_aprobada(db, tenant_id, alumno_id):
        logger.info(
            "MP suscripciones: el alumno %s no tiene ninguna compra aprobada; no "
            "puede iniciar el cobro automático", alumno_id)
        raise ErrorSuscripcion(MENSAJE_REQUIERE_COMPRA_PREVIA, 409,
                               motivo=MOTIVO_REQUIERE_COMPRA_PREVIA)
    # (b) Sólo planes MENSUALES: el `preapproval` cobra todos los meses.
    if not _es_plan_mensual(plan):
        logger.info(
            "MP suscripciones: el plan %s dura %r días (no es mensual); no se "
            "ofrece el cobro automático al alumno %s",
            plan.id, getattr(plan, "duracion_dias", None), alumno_id)
        raise ErrorSuscripcion(MENSAJE_SOLO_PLANES_MENSUALES, 409,
                               motivo=MOTIVO_SOLO_PLANES_MENSUALES)

    # ── ¿Ya hay una autorización viva para este plan? ──
    previa = _previa_reutilizable(db, alumno_id, plan.id)
    if previa is not None:
        try:
            actual = mp.leer_preapproval(previa.mp_preapproval_id)
        except mp.ErrorMercadoPago as error:
            logger.warning("MP suscripciones: no se pudo releer el preapproval %s de "
                           "la suscripción #%s: %s", previa.mp_preapproval_id,
                           previa.id, error)
            # Fail-closed: sin saber si la anterior sigue autorizada, emitir otra
            # podría terminar en DOS cobros recurrentes del mismo plan.
            raise ErrorSuscripcion(MENSAJE_NO_VERIFICABLE, 503) from error

        estado_mp = str(actual.get("status") or "").strip().lower()
        if estado_mp == "authorized":
            logger.info("MP suscripciones: el alumno %s ya tiene el plan %s "
                        "autorizado (suscripción #%s); no se crea otra",
                        alumno_id, plan.id, previa.id)
            raise ErrorSuscripcion(MENSAJE_YA_ACTIVA, 409)

        if estado_mp == "pending":
            url = mp.url_checkout_preapproval(actual, config)
            if url:
                # Doble clic / reintento: se devuelve el checkout que YA existe.
                logger.info("MP suscripciones: se reusa el preapproval %s "
                            "(pendiente) de la suscripción #%s",
                            previa.mp_preapproval_id, previa.id)
                return {"suscripcion_id": previa.id, "init_point": url,
                        "monto_clp": monto,
                        "estado": valor_estado(previa.estado)}
            logger.warning("MP suscripciones: el preapproval %s sigue pendiente pero "
                           "sin init_point; se emite uno nuevo",
                           previa.mp_preapproval_id)
        else:
            logger.info("MP suscripciones: el preapproval %s de la suscripción #%s "
                        "está %r; se emite uno nuevo", previa.mp_preapproval_id,
                        previa.id, estado_mp or "?")

    # ── Alta: primero la fila (su id arma `sus:<id>`), después MP ──
    inicio = ahora_santiago()
    datos_plan = datos_suscripcion_plan(plan, inicio)
    suscripcion = Suscripcion(
        tenant_id=tenant_id,
        usuario_id=alumno_id,
        plan_id=plan.id,
        estado=EstadoSuscripcion.pendiente,
        creditos_totales=datos_plan["creditos_totales"],
        creditos_disponibles=datos_plan["creditos_disponibles"],
        fecha_inicio=inicio,
        fecha_expiracion=datos_plan["fecha_expiracion"],
        proxima_recarga=datos_plan["proxima_recarga"],
        recargas_pendientes=datos_plan["recargas_pendientes"],
        es_compra_emergencia=False,
    )
    db.add(suscripcion)
    try:
        db.commit()  # el id es la referencia que va a MP: tiene que existir ya
    except IntegrityError as error:
        # Carrera real (migración 082): otra solicitud del mismo alumno+plan ya
        # confirmó su fila `pendiente` y todavía está esperando la respuesta de
        # MP. El índice único parcial rechazó ESTE INSERT, así que esta
        # solicitud nunca llega a crear un segundo `preapproval`. Es un 409 de
        # negocio (no un 500): el alumno ya tiene un alta en curso que puede
        # retomar desde su suscripción.
        db.rollback()
        if not es_suscripcion_pendiente_duplicada(error):
            raise
        logger.info("MP suscripciones: el alumno %s ya tiene una suscripción "
                    "'pendiente' del plan %s en proceso; no se crea otra",
                    alumno_id, plan.id)
        raise ErrorSuscripcion(MENSAJE_EN_PROCESO, 409) from error

    referencia = f"sus:{suscripcion.id}"
    try:
        preapproval_id, init_point = mp.crear_preapproval(
            suscripcion_id=suscripcion.id,
            motivo=str(plan.nombre or "Plan"),
            email=correo,
            monto_clp=monto,
            referencia=referencia,
        )
    except Exception:
        # Nada a medias: si MP no dio el checkout, la fila pendiente se va con el
        # fallo (si no, el panel del box mostraría una suscripción que nadie pagó).
        # El id se lee ANTES de borrar: después del `delete` la instancia queda
        # expirada y accederla dispararía un SELECT sobre una fila que ya no está.
        suscripcion_id = suscripcion.id
        try:
            db.delete(suscripcion)
            db.commit()
        except Exception as error:  # pragma: no cover - best-effort
            db.rollback()
            logger.warning("MP suscripciones: no se pudo borrar la suscripción #%s "
                           "tras el fallo de MP: %s", suscripcion_id, error)
        raise

    suscripcion.mp_preapproval_id = preapproval_id
    db.commit()

    logger.info("MP suscripciones: suscripción #%s creada (plan %s, alumno %s, "
                "preapproval %s, monto=%s CLP, referencia=%s)", suscripcion.id,
                plan.id, alumno_id, preapproval_id, monto, referencia)
    return {"suscripcion_id": suscripcion.id, "init_point": init_point,
            "monto_clp": monto, "estado": valor_estado(suscripcion.estado)}


