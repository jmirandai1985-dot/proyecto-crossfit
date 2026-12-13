"""
Tramos del invitador (Parte C) — motor de premios por CICLO de facturación.

QUÉ RESUELVE
------------
El motor viejo de promociones por **mes calendario** (retirado el 13/12/2026)
pagaba umbrales **no excluyentes**: 3 referidos generaban una fila por cada
escalón alcanzado. Este motor paga por **ciclo de facturación del alumno** y UN
solo premio por ciclo: el escalón MÁS ALTO alcanzado.

REGLAS (aprobadas por el negocio)
---------------------------------
1. El ciclo sale de `suscripciones` (`fecha_inicio` → `fecha_expiracion`), no de
   una constante: un plan de 15 o 45 días cierra su ciclo cuando corresponde.
2. Un alumno **sin ciclo** (nunca compró plan, o no tiene uno vigente al
   evaluar) no se evalúa. Se retoma cuando contrate y cierre un ciclo.
3. **Un premio por ciclo**, garantizado por `UNIQUE (usuario_id,
   suscripcion_id)` + `ON CONFLICT DO NOTHING` (idempotente).
4. Ventana efectiva: si el alumno compró antes de que venciera su plan, hay dos
   ciclos solapados y una conversión se contaría dos veces. La ventana es
   `[inicio, min(fin, inicio de la siguiente suscripción))`, así cada conversión
   cae en el PRIMER ciclo que la contiene.
5. El premio queda CONGELADO (snapshot) al detectar: editar o apagar el escalón
   después no reescribe lo ya ganado.
6. NO hay confirmación del admin: al cerrar el ciclo el premio se APLICA SOLO
   (`evaluar_ciclos` → `_aplicar_premio`). `mes_gratis`/`dias_gratis` extienden la
   suscripción VIGENTE (la del ciclo siguiente); si el alumno no tiene plan
   vigente el premio queda `confirmado` con `aplicado_en = NULL` (guardado, no se
   pierde) y el job diario lo aplica cuando vuelva a tener plan
   (`aplicar_pendientes`). `descuento_extra` crea UN crédito pendiente en
   `creditos_referido` consumible en la próxima compra (no vence por no renovar).
7. Los premios **no se suman** entre sí: `descuento_extra` crea UN crédito en
   `creditos_referido` (mismo camino que la Fase 3b/5, que consume un crédito
   por compra), así el premio del tramo y el crédito individual del referido son
   conceptos separados que se aplican de forma independiente.
8. **Premio de consuelo** (regla cerrada con el negocio): si el alumno NO
   alcanza ningún escalón pero trajo 1 o más referidos convertidos en su ciclo,
   el programa está activo y `porcentaje_descuento_invitador > 0`, se crea UN
   `descuento_extra` con ESE porcentaje (el mismo con 1 o 2 referidos: no es por
   referido). Un ciclo entrega como máximo UN premio: el de tramo O el de
   consuelo, nunca los dos (`UNIQUE (usuario_id, suscripcion_id)`).

TRANSACCIONES
-------------
  * `evaluar_ciclos` NO commitea (el llamador decide: job o test). Inserta y
    aplica en la MISMA transacción: correrla dos veces no duplica créditos ni
    extensiones (idempotencia por `UNIQUE (usuario_id, suscripcion_id)` y por el
    crédito ligado al premio).
  * `evaluar_y_notificar` SÍ commitea: primero guarda los premios (ya aplicados)
    y después avisa (un aviso no puede tumbar la detección).
  * `aplicar_pendientes` tampoco commitea: el job cierra la transacción.
  * `confirmar_premio` / `rechazar_premio` se conservan como API interna
    (compatibilidad y filas históricas). YA NO se exponen por HTTP ni se usan
    desde la UI: el admin no confirma ni rechaza nada.
"""
from __future__ import annotations

import logging
import os
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Iterable, Optional

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.estados import (ESTADOS_SUSCRIPCION_NUNCA_VIGENTES,
                              vigente_hoy)
from app.models.referidos import (ConfiguracionReferidos, CreditoReferido,
                                  EstadoCreditoReferido,
                                  EstadoPromocionDetectada, EstadoReferido,
                                  MotorPremios, PremioTramoCiclo,
                                  ReferidoAplicado, TipoPremio, TramoReferido)
from app.models.suscripcion import Suscripcion
from app.models.usuario import RolUsuario, Usuario
from app.services.notificaciones_panel import notificar_admins_del_tenant
from app.utils.santiago import (fin_de_plan_chile, fecha_chile,
                                inicio_del_dia_chile)

__all__ = [
    "DIAS_EVALUACION_ATRAS",
    "DIAS_PREMIO_MES_GRATIS",
    "TIPO_NOTIFICACION",
    "UMBRAL_CONSUELO",
    "ErrorPromocion",
    "umbral_mas_alto",
    "decidir_premio",
    "es_premio_consuelo",
    "ventana_efectiva",
    "texto_premio",
    "dias_de_extension",
    "texto_escalera",
    "advertencias_escalera",
    "motor_del_tenant",
    "evaluar_ciclos",
    "evaluar_y_notificar",
    "confirmar_premio",
    "rechazar_premio",
    "aplicar_pendientes",
    "progreso_actual",
    "serializar_tramo",
    "serializar_premio",
]

# Ventana de ciclos que se revisan en cada corrida: cubre un deploy caído sin
# re-escanear años de historia. Configurable por entorno para el ensayo.
DIAS_EVALUACION_ATRAS = 7

# `notificaciones.tipo` es VARCHAR(20): entra con holgura.
TIPO_NOTIFICACION = "tramo_referido"

# "Mes gratis" son 30 días: el mes calendario siguiente puede tener 28/31, pero
# el premio que se promete es un mes de entrenamiento, no un mes del calendario.
DIAS_PREMIO_MES_GRATIS = 30


class ErrorPromocion(Exception):
    """Error de negocio con el status HTTP que el router debe devolver."""

    def __init__(self, mensaje: str, status_code: int = 409):
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.status_code = status_code


# Un premio de consuelo no tiene escalón: se guarda con `tramo_id = NULL` y
# `umbral_referidos = 0` (la columna no tiene CHECK y los tramos exigen
# umbral > 0, así que 0 identifica al consuelo sin columnas nuevas).
UMBRAL_CONSUELO = 0

# Nombre con el que se presenta el motor en la campana y el correo al admin.
NOMBRE_MOTOR = "Tramos del invitador"

logger = logging.getLogger(__name__)


# ── Reglas puras (sin BD: se prueban en tests unitarios) ────────────────────

def _umbral(tramo) -> int:
    """`umbral_referidos` de un ORM o de un dict (los tests usan dicts)."""
    if isinstance(tramo, dict):
        return int(tramo["umbral_referidos"])
    return int(tramo.umbral_referidos)


def _activo(tramo) -> bool:
    """Un tramo apagado no compite. Un dict sin `activo` se toma activo."""
    if isinstance(tramo, dict):
        return bool(tramo.get("activo", True))
    return tramo.activo is not False


def _valor(tramo):
    return tramo.get("valor_premio") if isinstance(tramo, dict) \
        else tramo.valor_premio


def _tipo(tramo):
    return tramo.get("tipo_premio") if isinstance(tramo, dict) \
        else tramo.tipo_premio


def umbral_mas_alto(convertidos: int, tramos: Iterable):
    """El escalón MÁS ALTO alcanzado con `convertidos`, o None.

    Es la regla de exclusividad del diseño: con 3 referidos y una escalera
    1/2/3 se devuelve UN tramo (el de 3), no los tres. Los tramos apagados no
    compiten. El empate no existe (`UNIQUE (tenant_id, umbral)`), pero si
    llegara a haber dos con el mismo umbral gana el primero visto.
    """
    mejor = None
    for tramo in tramos:
        if not _activo(tramo) or _umbral(tramo) > int(convertidos):
            continue
        if mejor is None or _umbral(tramo) > _umbral(mejor):
            mejor = tramo
    return mejor


def _porcentaje_consuelo(valor) -> Decimal:
    """El porcentaje configurado como Decimal > 0, o `Decimal(0)` si no sirve."""
    try:
        porcentaje = Decimal(str(valor if valor is not None else 0))
    except (TypeError, ValueError, ArithmeticError):
        return Decimal(0)
    return porcentaje if porcentaje > 0 else Decimal(0)


def decidir_premio(convertidos: int, tramos: Iterable, *,
                   porcentaje_invitador=0, programa_activo: bool = True):
    """Qué premio corresponde al cerrar el ciclo (regla pura, sin BD).

    Un solo premio por ciclo, en este orden:
      1. si alcanza algún escalón -> el MÁS ALTO alcanzado (`umbral_mas_alto`);
      2. si no alcanza ninguno pero trajo 1 o más referidos, el programa está
         activo y hay porcentaje -> UN `descuento_extra` de consuelo con ESE
         porcentaje (el mismo con 1 o 2 referidos: no es por referido);
      3. si no trajo referidos, el programa está apagado o el porcentaje es 0
         -> nada.

    Devuelve `{"origen": "tramo", "tramo": tramo}`,
    `{"origen": "consuelo", "porcentaje": Decimal}` o `None`. Nunca las dos
    ramas: el llamador escribe UNA fila por ciclo.
    """
    if int(convertidos) <= 0:
        return None
    tramo = umbral_mas_alto(convertidos, tramos)
    if tramo is not None:
        return {"origen": "tramo", "tramo": tramo}
    if not programa_activo:
        return None
    porcentaje = _porcentaje_consuelo(porcentaje_invitador)
    if porcentaje <= 0:
        return None
    return {"origen": "consuelo", "porcentaje": porcentaje}


def es_premio_consuelo(premio) -> bool:
    """¿La fila es un premio de consuelo (sin escalón)?

    Se identifica con columnas EXISTENTES: `tramo_id` NULL y
    `umbral_referidos <= 0`. Un premio de tramo cuyo escalón se borró también
    queda sin `tramo_id`, pero conserva su umbral (> 0): no se confunde.
    Acepta un ORM o un dict (los avisos viajan como dict).
    """
    def campo(nombre):
        if isinstance(premio, dict):
            return premio.get(nombre)
        return getattr(premio, nombre, None)

    try:
        umbral = int(campo("umbral_referidos") or 0)
    except (TypeError, ValueError):
        return False
    return campo("tramo_id") is None and umbral <= 0


def ventana_efectiva(inicio: date, fin: date,
                     siguiente_inicio: Optional[date] = None) -> tuple[date, date]:
    """Ventana de conteo de UN ciclo, recortada por la compra anticipada.

    `fin` es el ÚLTIMO día del ciclo (inclusivo). Si otra suscripción empezó
    antes de ese día, la conversión de ese día pertenece al ciclo siguiente: el
    fin efectivo pasa a ser ese nuevo inicio (exclusivo).
    """
    if siguiente_inicio is not None and siguiente_inicio < fin:
        return inicio, siguiente_inicio
    return inicio, fin


# ── Texto y días del premio ──────────────────────────────────────────────────

def _texto_decimal(valor) -> str:
    """`Decimal('12.50') -> '12,5'` (sin ceros de más, coma chilena)."""
    if valor is None:
        return "0"
    numero = Decimal(str(valor)).normalize()
    texto = format(numero, "f")
    return texto.replace(".", ",")


def texto_premio(tipo, valor=None) -> str:
    """Frase humana del premio, con la MISMA regla para panel y correo."""
    tipo = getattr(tipo, "value", tipo)
    if tipo == TipoPremio.mes_gratis.value:
        return f"1 mes gratis ({DIAS_PREMIO_MES_GRATIS} días)"
    if tipo == TipoPremio.dias_gratis.value:
        dias = int(Decimal(str(valor or 0)))
        return f"{dias} día{'s' if dias != 1 else ''} gratis"
    if tipo == TipoPremio.descuento_extra.value:
        return f"{_texto_decimal(valor)} % de descuento extra"
    if tipo == TipoPremio.creditos_gratis.value:
        creditos = int(Decimal(str(valor or 0)))
        return f"{creditos} crédito{'s' if creditos != 1 else ''} gratis"
    return "Premio de referidos"


def dias_de_extension(tipo, valor=None) -> int:
    """Días que extiende el premio (sólo `mes_gratis` / `dias_gratis`).

    Es una función pura para poder probar el cálculo sin BD. Un `dias_gratis`
    con valor inválido (>0 y entero) es un error de negocio: un premio que se
    prometió no puede aplicarse como 0 días en silencio.
    """
    tipo = getattr(tipo, "value", tipo)
    if tipo == TipoPremio.mes_gratis.value:
        return DIAS_PREMIO_MES_GRATIS
    if tipo != TipoPremio.dias_gratis.value:
        raise ValueError(f"El premio {tipo!r} no extiende una suscripción.")

    if valor is None:
        raise ValueError("El premio de días gratis no tiene valor.")
    dias = Decimal(str(valor))
    if dias != dias.to_integral_value() or dias <= 0:
        raise ValueError(f"Días gratis inválidos: {valor!r}.")
    return int(dias)


def texto_escalera(tramos: Iterable) -> list[str]:
    """La escalera como la lee el alumno: ``["1 referido = 15 % …", …]``.

    Se ordena por umbral y se usa `texto_premio` (la MISMA frase que el panel y
    el correo): una escalera no puede decir "30%" en un lado y "30 %" en otro.
    """
    activos = [t for t in tramos if _activo(t)]
    activos.sort(key=_umbral)
    return [f"{_umbral(t)} referido{'s' if _umbral(t) != 1 else ''} = "
            f"{texto_premio(_tipo(t), _valor(t))}" for t in activos]


def _peso_premio(tipo, valor) -> Decimal:
    """Peso comparable de un premio, para avisar de una escalera mal armada.

    30 días gratis ≈ un mes; un % se compara contra eso. Es sólo un aviso para
    el admin (no bloquea): la escalera puede premiar menos arriba si el negocio
    lo decide, pero conviene que lo vea.
    """
    tipo = str(getattr(tipo, "value", tipo))
    if tipo == TipoPremio.mes_gratis.value:
        return Decimal(DIAS_PREMIO_MES_GRATIS * 100) / Decimal(30)
    if tipo == TipoPremio.dias_gratis.value:
        return Decimal(str(valor or 0)) * 100 / Decimal(30)
    return Decimal(str(valor or 0))


def advertencias_escalera(tramos: Iterable) -> list[str]:
    """Saltos raros: un escalón que premia MENOS que el anterior."""
    activos = [t for t in tramos if _activo(t)]
    activos.sort(key=_umbral)
    avisos: list[str] = []
    anterior = None
    for tramo in activos:
        peso = _peso_premio(_tipo(tramo), _valor(tramo))
        if anterior is not None and peso < anterior[0]:
            avisos.append(
                f"El tramo de {_umbral(tramo)} referidos premia menos que el de "
                f"{anterior[1]}: revisa la escalera.")
        anterior = (peso, _umbral(tramo))
    return avisos


# ── Motor por box ───────────────────────────────────────────────────────────

def motor_del_tenant(db: Session, tenant_id: int) -> str:
    """El motor de premios CONFIGURADO para el box (`configuracion_referidos.motor_premios`).

    Lee la columna real (default `'promociones'` si el box todavía no tiene fila).
    La leen el "Tu ciclo" del alumno y la evaluación POR TENANT del job. (Antes
    estaba fijo en `'promociones'`; el job global igual evaluaba por la columna.)
    """
    valor = (db.query(ConfiguracionReferidos.motor_premios)
             .filter(ConfiguracionReferidos.tenant_id == tenant_id)
             .scalar())
    return valor or MotorPremios.promociones.value


def _tenants_con_motor_tramos(db: Session) -> set[int]:
    filas = (db.query(ConfiguracionReferidos.tenant_id)
             .filter(ConfiguracionReferidos.motor_premios
                     == MotorPremios.tramos.value)
             .all())
    return {int(tenant) for (tenant,) in filas}


def _dias_atras(dias_atras: Optional[int]) -> int:
    """Ventana de revisión: parámetro > variable de entorno > 7 días."""
    if dias_atras is not None:
        return max(int(dias_atras), 1)
    try:
        return max(int(os.getenv("TRAMOS_EVALUACION_ATRAS_DIAS",
                                 DIAS_EVALUACION_ATRAS)), 1)
    except (TypeError, ValueError):  # pragma: no cover - entorno mal escrito
        return DIAS_EVALUACION_ATRAS


# ── Evaluación al cierre del ciclo ──────────────────────────────────────────

def _ciclos_cerrados(db: Session, tenants: set[int], momento: datetime,
                     dias_atras: int) -> list[Suscripcion]:
    """Suscripciones que vencieron en la ventana y NO tienen premio evaluado.

    El `NOT EXISTS` contra `premios_tramo_ciclo` es lo que hace idempotente la
    corrida: un ciclo ya evaluado (aunque no haya alcanzado ningún tramo) no se
    vuelve a mirar en los días siguientes.
    """
    ya_evaluado = (db.query(PremioTramoCiclo.id)
                   .filter(PremioTramoCiclo.usuario_id == Suscripcion.usuario_id,
                           PremioTramoCiclo.suscripcion_id == Suscripcion.id)
                   .exists())
    consulta = (
        db.query(Suscripcion)
        .join(Usuario, Usuario.id == Suscripcion.usuario_id)
        .filter(
            Suscripcion.tenant_id.in_(tenants),
            Suscripcion.fecha_expiracion < momento,
            Suscripcion.fecha_expiracion >= momento - timedelta(days=dias_atras),
            Suscripcion.estado.notin_(ESTADOS_SUSCRIPCION_NUNCA_VIGENTES),
            Usuario.rol == RolUsuario.alumno,
            Usuario.estado == "activo",
            # Las cuentas de prueba/demostración no ganan premios (misma regla que
            # el resto de las métricas del box).
            Usuario.es_prueba.is_(False),
            ~ya_evaluado,
        )
        .order_by(Suscripcion.usuario_id, Suscripcion.fecha_inicio,
                  Suscripcion.id)
    )
    return consulta.all()


def _inicios_por_usuario(db: Session,
                         usuario_ids: list[int]) -> dict[int, list[date]]:
    """`{usuario_id: [fechas de inicio de TODAS sus suscripciones]}`.

    Una sola consulta para todos los candidatos: el bucle sólo compara fechas y
    no dispara N+1 (la lista suele ser corta, pero el job corre a diario).
    """
    if not usuario_ids:
        return {}
    filas = (db.query(Suscripcion.usuario_id, Suscripcion.fecha_inicio)
             .filter(Suscripcion.usuario_id.in_(usuario_ids))
             .order_by(Suscripcion.usuario_id, Suscripcion.fecha_inicio)
             .all())
    inicios: dict[int, list[date]] = {}
    for usuario_id, fecha_inicio in filas:
        dia = fecha_chile(fecha_inicio)
        if dia is not None:
            inicios.setdefault(int(usuario_id), []).append(dia)
    return inicios


def _tramos_por_tenant(db: Session,
                       tenants: set[int]) -> dict[int, list[TramoReferido]]:
    """Los escalones ACTIVOS de cada box, del umbral más alto al más bajo."""
    filas = (db.query(TramoReferido)
             .filter(TramoReferido.tenant_id.in_(tenants),
                     TramoReferido.activo.is_(True))
             .order_by(TramoReferido.tenant_id,
                       TramoReferido.umbral_referidos.desc())
             .all())
    por_tenant: dict[int, list[TramoReferido]] = {}
    for tramo in filas:
        por_tenant.setdefault(int(tramo.tenant_id), []).append(tramo)
    return por_tenant


def _configuraciones_por_tenant(db: Session,
                               tenants: set[int]) -> dict[int, ConfiguracionReferidos]:
    """La configuración de cada box: `activo` y `porcentaje_descuento_invitador`.

    El consuelo depende de esos dos valores; se leen UNA vez para todos los
    ciclos de la corrida (el job evalúa un puñado de tenants por día).
    """
    filas = (db.query(ConfiguracionReferidos)
             .filter(ConfiguracionReferidos.tenant_id.in_(tenants))
             .all())
    return {int(config.tenant_id): config for config in filas}


def _contar_convertidos(db: Session, *, usuario_id: int, desde: date,
                        hasta: date) -> int:
    """Referidos convertidos del invitador en la ventana `[desde, hasta)`.

    Se comparan los DÍAS de Chile (igual que el resto del módulo): un
    `fecha_conversion` de las 22:00 del último día cuenta en ese ciclo, no en el
    siguiente por culpa de UTC.
    """
    return int(
        db.query(func.count(ReferidoAplicado.id))
        .filter(
            ReferidoAplicado.usuario_invitador_id == usuario_id,
            ReferidoAplicado.estado == EstadoReferido.convertido,
            ReferidoAplicado.fecha_conversion >= inicio_del_dia_chile(desde),
            ReferidoAplicado.fecha_conversion < inicio_del_dia_chile(hasta),
        )
        .scalar() or 0
    )


def evaluar_ciclos(db: Session, *, tenant_id: Optional[int] = None,
                   ahora: Optional[datetime] = None,
                   dias_atras: Optional[int] = None) -> list[dict]:
    """Evalúa los ciclos cerrados, crea los premios que falten y los APLICA (sin commit).

    NO hay cola de confirmación: cada premio nuevo se aplica en el acto con el
    snapshot congelado (`_aplicar_premio`). `mes_gratis`/`dias_gratis` extienden
    la suscripción VIGENTE (la del ciclo siguiente); si el alumno todavía no
    contrató, el premio queda `confirmado` con `aplicado_en = NULL` y
    `aplicar_pendientes` lo aplica en la primera corrida en que tenga plan.
    `descuento_extra` crea su crédito en el acto.

    Devuelve SÓLO los premios NUEVOS (los que hay que notificar), con el
    resultado de la aplicación (`aplicado`, `pendiente_de_aplicar`, días, % o
    crédito). Correrla dos veces devuelve `[]` la segunda vez: el
    `ON CONFLICT DO NOTHING` contra `uq_premios_tramo_ciclo_ciclo` y el
    `NOT EXISTS` de `_ciclos_cerrados` cubren los dos casos (misma corrida y
    corridas siguientes).

    Un ciclo sin ningún referido convertido **no escribe nada**.

    Cada ciclo entrega UN premio: el escalón más alto alcanzado o, si no
    alcanza ninguno, el descuento de consuelo (`decidir_premio`). La regla vive
    en una función pura y se prueba sin BD.
    """
    momento = ahora or datetime.now(timezone.utc)
    if tenant_id is not None:
        if motor_del_tenant(db, tenant_id) != MotorPremios.tramos.value:
            return []
        tenants = {int(tenant_id)}
    else:
        tenants = _tenants_con_motor_tramos(db)
    if not tenants:
        return []

    tramos_por_tenant = _tramos_por_tenant(db, tenants)
    configs = _configuraciones_por_tenant(db, tenants)
    if not tramos_por_tenant:
        # Un box sin escalera sigue pagando el consuelo: no se corta la corrida.
        logger.info("[Tramos] ningún box con motor 'tramos' tiene escalera activa")

    ciclos = _ciclos_cerrados(db, tenants, momento, _dias_atras(dias_atras))
    if not ciclos:
        return []

    usuario_ids = sorted({int(ciclo.usuario_id) for ciclo in ciclos})
    inicios = _inicios_por_usuario(db, usuario_ids)
    alumnos = {int(u.id): u for u in
               db.query(Usuario).filter(Usuario.id.in_(usuario_ids)).all()}

    nuevos: list[dict] = []
    for ciclo in ciclos:
        usuario_id = int(ciclo.usuario_id)
        tenant = int(ciclo.tenant_id)
        inicio = fecha_chile(ciclo.fecha_inicio)
        fin = fecha_chile(ciclo.fecha_expiracion)
        if inicio is None or fin is None or fin <= inicio:
            logger.warning(
                "[Tramos] ciclo inválido para la suscripción %s "
                "(inicio=%s, fin=%s); se omite", ciclo.id, inicio, fin)
            continue

        # Corte por compra anticipada: el día del nuevo inicio ya es del ciclo
        # siguiente, así una conversión no se cuenta dos veces.
        siguiente = next((dia for dia in inicios.get(usuario_id, [])
                          if dia > inicio), None)
        _, fin_ventana = ventana_efectiva(inicio, fin, siguiente)
        if siguiente is not None and siguiente < fin:
            hasta = fin_ventana                       # exclusivo
        else:
            hasta = fin + timedelta(days=1)           # último día incluido

        convertidos = _contar_convertidos(
            db, usuario_id=usuario_id, desde=inicio, hasta=hasta)
        if convertidos <= 0:
            continue

        config = configs.get(tenant)
        decision = decidir_premio(
            convertidos, tramos_por_tenant.get(tenant, []),
            porcentaje_invitador=(config.porcentaje_descuento_invitador
                                  if config is not None else 0),
            programa_activo=bool(config is not None and config.activo))
        if decision is None:
            continue

        if decision["origen"] == "tramo":
            tramo = decision["tramo"]
            tramo_id = tramo.id
            umbral_snapshot = int(tramo.umbral_referidos)
            tipo_premio = tramo.tipo_premio
            valor_premio = tramo.valor_premio
            es_consuelo = False
        else:
            # Consuelo: sin escalón, un solo % congelado (no es por referido).
            tramo_id = None
            umbral_snapshot = UMBRAL_CONSUELO
            tipo_premio = TipoPremio.descuento_extra
            valor_premio = decision["porcentaje"]
            es_consuelo = True

        premio_id = db.execute(
            insert(PremioTramoCiclo)
            .values(
                tenant_id=tenant,
                usuario_id=usuario_id,
                tramo_id=tramo_id,
                suscripcion_id=ciclo.id,
                ciclo_inicio=inicio,
                ciclo_fin=fin_ventana,
                referidos_convertidos=convertidos,
                # Snapshot: lo que se confirme es lo ganado HOY, no lo que la
                # escalera o la configuración digan al abrir la pantalla.
                umbral_referidos=umbral_snapshot,
                tipo_premio=tipo_premio,
                valor_premio=valor_premio,
                # El premio NACE CONFIRMADO: no hay cola de confirmación. Abajo se
                # aplica en el acto (extiende el plan o crea el crédito).
                estado=EstadoPromocionDetectada.confirmado,
                fecha_deteccion=momento,
            )
            .on_conflict_do_nothing(
                constraint="uq_premios_tramo_ciclo_ciclo")
            .returning(PremioTramoCiclo.id)
        ).scalar()
        if premio_id is None:
            continue  # ya evaluado en otra corrida: idempotente

        # Aplicación AUTOMÁTICA (sin confirmación del admin). Si el snapshot fuera
        # imposible (no debería: se valida al crear el tramo/configuración) el
        # premio queda guardado y el job NO se cae por un box.
        premio = db.get(PremioTramoCiclo, int(premio_id))
        aplicacion: dict = {}
        if premio is not None:
            try:
                aplicacion = _aplicar_premio(db, premio, momento)
            except ErrorPromocion as error:
                logger.error(
                    "[Tramos] no se pudo aplicar el premio %s: %s",
                    premio_id, error.mensaje)

        alumno = alumnos.get(usuario_id)
        premio_texto = texto_premio(tipo_premio, valor_premio)
        nuevos.append({
            "premio_id": int(premio_id),
            "tenant_id": tenant,
            "usuario_id": usuario_id,
            "alumno_nombre": alumno.nombre if alumno is not None else "",
            "alumno_correo": alumno.correo if alumno is not None else "",
            "suscripcion_id": int(ciclo.id),
            "ciclo_inicio": inicio,
            "ciclo_fin": fin_ventana,
            "referidos_convertidos": convertidos,
            # En el correo al admin es "referidos convertidos": en el consuelo
            # ese número es el real del ciclo (no hay umbral que mostrar).
            "umbral_referidos_convertidos": (convertidos if es_consuelo
                                             else umbral_snapshot),
            "umbral_referidos": umbral_snapshot,
            "es_consuelo": es_consuelo,
            "tipo_premio": str(getattr(tipo_premio, "value", tipo_premio)),
            "valor_premio": (float(valor_premio)
                             if valor_premio is not None else None),
            "premio_texto": premio_texto,
            "nombre_promocion": NOMBRE_MOTOR,
            "periodo_cumplido": (f"{inicio.day:02d}/{inicio.month:02d} - "
                                 f"{fin_ventana.day:02d}/{fin_ventana.month:02d}"),
            # Resultado de la aplicación (lo usa el aviso informativo).
            "aplicado": bool(aplicacion
                             and not aplicacion.get("pendiente_de_aplicar")),
            "pendiente_de_aplicar": bool(
                aplicacion.get("pendiente_de_aplicar")),
            "dias_extendidos": aplicacion.get("dias_extendidos"),
            "porcentaje": aplicacion.get("porcentaje"),
            "credito_referido_id": aplicacion.get("credito_referido_id"),
            "fecha_expiracion_nueva": aplicacion.get("fecha_expiracion_nueva"),
        })
    return nuevos


# ── Aviso al admin (mismos dos canales que la Fase 5) ───────────────────────

def _mensaje_notificacion(premio: dict) -> str:
    """Texto INFORMATIVO de la campana: el premio YA se aplicó (o quedó guardado).

    No pide ninguna acción: el admin no confirma ni rechaza los premios de
    referidos (se aplican solos al cerrar el ciclo).
    """
    base = (f"{premio['alumno_nombre']} cerró su ciclo "
            f"({premio['periodo_cumplido']}) con "
            f"{premio['referidos_convertidos']} referido(s) convertido(s)")
    if premio.get("es_consuelo"):
        base += (", sin alcanzar el premio mayor: le corresponde "
                 f"{premio['premio_texto']} en su próxima compra")
    else:
        base += (f" y alcanzó el tramo de {premio['umbral_referidos']} "
                 f"({premio['premio_texto']})")

    if premio.get("aplicado"):
        return f"Se aplicó automáticamente. {base}."
    return (f"{base}. Quedó guardado y se aplicará solo en la primera corrida "
            "en que el alumno tenga un plan vigente.")


def _notificar(db: Session, premios: list[dict]) -> int:
    """Campana in-app a los admins de cada box (best-effort, una transacción)."""
    avisos = 0
    for premio in premios:
        try:
            avisos += notificar_admins_del_tenant(
                db, premio["tenant_id"], TIPO_NOTIFICACION,
                _mensaje_notificacion(premio), commit=False)
        except Exception:  # nosec B112 - best-effort: la primitiva ya es best-effort y no corta el job  # pragma: no cover
            continue
    if avisos:
        db.commit()
    return avisos


def _enviar_correos(detectadas: list[dict]) -> int:
    """Correo/log a `notificaciones_enviadas` (best-effort, después del commit)."""
    import logging

    enviados = 0
    try:
        from app.services.email_service import (
            enviar_email_promocion_referidos_admin)
    except Exception as error:  # pragma: no cover
        logging.getLogger("uvicorn").warning(
            f"No se pudo importar el correo de promociones: {error}")
        return 0

    for detectada in detectadas:
        try:
            if enviar_email_promocion_referidos_admin(
                    tenant_id=detectada["tenant_id"],
                    alumno_nombre=detectada["alumno_nombre"],
                    nombre_promocion=detectada["nombre_promocion"],
                    umbral=detectada["umbral_referidos_convertidos"],
                    premio_texto=detectada["premio_texto"],
                    periodo=detectada["periodo_cumplido"],
                    # Los premios de consuelo (motor de tramos) no "alcanzan un
                    # umbral": el correo cambia el texto, el canal es el mismo.
                    es_consuelo=bool(detectada.get("es_consuelo", False)),
                    # Motor de tramos: el premio YA se aplicó (True) o quedó
                    # guardado hasta que el alumno contrate (False). El motor viejo
                    # no manda la clave y conserva su texto de siempre.
                    aplicado=detectada.get("aplicado")):
                enviados += 1
        except Exception:  # pragma: no cover - un correo no corta el job  # nosec B112 - best-effort: un correo que falla no corta la campaña
            continue
    return enviados


def evaluar_y_notificar(db: Session, *, tenant_id: Optional[int] = None,
                        ahora: Optional[datetime] = None,
                        dias_atras: Optional[int] = None) -> dict:
    """Evaluación + commit + aviso. Es el cuerpo del job diario de las 00:20.

    El commit ocurre ANTES de avisar: el aviso es best-effort y no puede dejar
    un premio a medio guardar. Devuelve el resumen que el job loguea.
    """
    premios = evaluar_ciclos(db, tenant_id=tenant_id, ahora=ahora,
                             dias_atras=dias_atras)
    db.commit()

    avisos = _notificar(db, premios)
    # El correo al admin sale por el único redactor del proyecto (venía del
    # motor viejo y ahora vive en este módulo): el dict ya trae las claves.
    correos = _enviar_correos(premios)
    return {
        "premios": premios,
        "nuevos": len(premios),
        "avisos_campana": avisos,
        "correos": correos,
    }


# ── Confirmación del admin ──────────────────────────────────────────────────

def _premio_del_tenant(db: Session, tenant_id: int, premio_id: int,
                       *, bloquear: bool = False) -> Optional[PremioTramoCiclo]:
    """El premio del box; el de otro box se comporta como inexistente (404)."""
    consulta = db.query(PremioTramoCiclo).filter(
        PremioTramoCiclo.id == premio_id,
        PremioTramoCiclo.tenant_id == tenant_id,
    )
    if bloquear:
        consulta = consulta.with_for_update()
    return consulta.first()


def _suscripcion_a_extender(db: Session, *, tenant_id: int, usuario_id: int,
                            hoy: date):
    """La suscripción activa que vence más tarde, BLOQUEADA para extenderla."""
    return (
        db.query(Suscripcion)
        .filter(
            Suscripcion.tenant_id == tenant_id,
            Suscripcion.usuario_id == usuario_id,
            Suscripcion.estado == "activo",
            vigente_hoy(Suscripcion.fecha_expiracion,
                        Suscripcion.fecha_inicio, hoy=hoy),
        )
        .order_by(Suscripcion.fecha_expiracion.desc(), Suscripcion.id.desc())
        .with_for_update()
        .first()
    )


def _porcentaje_del_premio(premio: PremioTramoCiclo) -> Decimal:
    """Porcentaje congelado del `descuento_extra`, validado antes de usarlo."""
    try:
        porcentaje = Decimal(str(premio.valor_premio))
    except Exception:
        raise ErrorPromocion(
            "El premio no tiene un porcentaje válido para otorgar el crédito.",
            409)
    if porcentaje <= 0 or porcentaje > 100:
        raise ErrorPromocion(
            "El porcentaje del premio está fuera de rango (0–100).", 409)
    return porcentaje


def _resultado(premio: PremioTramoCiclo, *, mensaje: str, **extra) -> dict:
    tipo = str(getattr(premio.tipo_premio, "value", premio.tipo_premio))
    return {
        "status": "confirmado",
        "mensaje": mensaje,
        "premio_id": int(premio.id),
        "tipo_premio": tipo,
        "premio_texto": texto_premio(tipo, premio.valor_premio),
        "suscripcion_id": None,
        "fecha_expiracion_anterior": None,
        "fecha_expiracion_nueva": None,
        "dias_extendidos": None,
        "credito_referido_id": None,
        "porcentaje": None,
        "pendiente_de_aplicar": False,
        **extra,
    }


def _aplicar_premio(db: Session, premio: PremioTramoCiclo, momento: datetime,
                    confirmado_por: Optional[int] = None) -> dict:
    """Aplica UN premio con su snapshot congelado (plan o crédito). ÚNICO lugar.

    Lo usan el flujo AUTOMÁTICO (`evaluar_ciclos`, al cerrar el ciclo) y
    `confirmar_premio` (API interna). No commitea: el llamador cierra la
    transacción.

    - `confirmado_por=None` = automático (lo normal desde que el admin dejó de
      confirmar); el premio queda con `confirmado_por_usuario_id = NULL`.
    - `mes_gratis`/`dias_gratis`: extienden la suscripción VIGENTE (la del ciclo
      siguiente). Si el alumno no tiene plan vigente, el premio queda
      `confirmado` con `aplicado_en = NULL` (guardado) y `aplicar_pendientes` lo
      aplica cuando contrate.
    - `descuento_extra`: crea UN crédito pendiente en `creditos_referido`
      (consumible en la próxima compra; no depende del plan ni vence por no
      renovar). Idempotente: no crea un segundo crédito para el mismo premio.
    """
    tipo = str(getattr(premio.tipo_premio, "value", premio.tipo_premio))
    premio.estado = EstadoPromocionDetectada.confirmado
    premio.fecha_confirmacion = momento
    premio.confirmado_por_usuario_id = confirmado_por

    if tipo in (TipoPremio.mes_gratis.value, TipoPremio.dias_gratis.value):
        try:
            dias = dias_de_extension(tipo, premio.valor_premio)
        except ValueError as error:
            raise ErrorPromocion(str(error), 409)

        suscripcion = _suscripcion_a_extender(
            db, tenant_id=int(premio.tenant_id), usuario_id=int(premio.usuario_id),
            hoy=fecha_chile(momento))

        if suscripcion is None:
            premio.aplicado_en = None
            db.flush()
            return _resultado(
                premio,
                mensaje=("El premio quedó guardado como PENDIENTE DE APLICAR: "
                         "el alumno no tiene un plan vigente. Se aplicará solo "
                         "cuando contrate uno."),
                pendiente_de_aplicar=True,
                dias_extendidos=dias,
            )

        anterior = suscripcion.fecha_expiracion
        suscripcion.fecha_expiracion = fin_de_plan_chile(anterior, dias)
        premio.aplicado_en = momento
        db.flush()
        return _resultado(
            premio,
            mensaje=(f"Se extendió la suscripción {dias} día"
                     f"{'s' if dias != 1 else ''}."),
            suscripcion_id=int(suscripcion.id),
            fecha_expiracion_anterior=anterior,
            fecha_expiracion_nueva=suscripcion.fecha_expiracion,
            dias_extendidos=dias,
        )

    # `descuento_extra`: UN crédito pendiente, consumible en la próxima compra.
    porcentaje = _porcentaje_del_premio(premio)
    credito = (db.query(CreditoReferido)
               .filter(CreditoReferido.premio_tramo_ciclo_id == premio.id)
               .first())
    if credito is None:
        credito = CreditoReferido(
            tenant_id=int(premio.tenant_id),
            usuario_id=int(premio.usuario_id),
            premio_tramo_ciclo_id=premio.id,
            porcentaje=porcentaje,
            estado=EstadoCreditoReferido.pendiente,
            fecha_otorgado=momento,
        )
        db.add(credito)

    premio.aplicado_en = momento
    db.flush()
    return _resultado(
        premio,
        mensaje=(f"Se otorgó un crédito de {porcentaje}% para la próxima "
                 "compra del alumno."),
        credito_referido_id=int(credito.id),
        porcentaje=float(porcentaje),
    )


def confirmar_premio(db: Session, *, tenant_id: int, premio_id: int,
                     admin_id: int,
                     ahora: Optional[datetime] = None) -> dict:
    """Aplica un premio que quedó PENDIENTE (API interna, sin ruta HTTP).

    Se conserva para filas históricas / operaciones manuales: el flujo normal NO
    pasa por acá (el premio se aplica solo al cerrar el ciclo). No commitea.
    """
    premio = _premio_del_tenant(db, tenant_id, premio_id, bloquear=True)
    if premio is None:
        raise ErrorPromocion("Premio de tramo no encontrado.", 404)
    if premio.estado != EstadoPromocionDetectada.pendiente_confirmacion:
        raise ErrorPromocion(
            "Este premio ya fue confirmado o rechazado.", 409)

    return _aplicar_premio(db, premio, ahora or datetime.now(timezone.utc),
                           confirmado_por=admin_id)


def rechazar_premio(db: Session, *, tenant_id: int, premio_id: int,
                    admin_id: int,
                    ahora: Optional[datetime] = None) -> dict:
    """Rechaza un premio PENDIENTE (API interna, sin ruta HTTP ni uso en la UI).

    Ya no hay cola de confirmación: esto sólo sirve para filas históricas que
    quedaron en `pendiente_confirmacion`. No commitea.
    """
    premio = _premio_del_tenant(db, tenant_id, premio_id, bloquear=True)
    if premio is None:
        raise ErrorPromocion("Premio de tramo no encontrado.", 404)
    if premio.estado != EstadoPromocionDetectada.pendiente_confirmacion:
        raise ErrorPromocion(
            "Este premio ya fue confirmado o rechazado.", 409)

    premio.estado = EstadoPromocionDetectada.rechazado
    premio.fecha_confirmacion = ahora or datetime.now(timezone.utc)
    premio.confirmado_por_usuario_id = admin_id
    db.flush()
    return {
        "status": "rechazado",
        "mensaje": "El premio se rechazó y no se aplicó nada.",
        "estado": EstadoPromocionDetectada.rechazado.value,
        "premio_id": int(premio.id),
    }


def aplicar_pendientes(db: Session, *, tenant_id: Optional[int] = None,
                       ahora: Optional[datetime] = None) -> dict:
    """Aplica los premios confirmados que quedaron esperando un plan (sin commit).

    Corre dentro del mismo job diario: un premio `confirmado` con
    `aplicado_en = NULL` se aplica en la primera corrida en que el alumno tenga
    una suscripción vigente. `descuento_extra` no entra acá: su crédito ya se
    creó al confirmar.
    """
    momento = ahora or datetime.now(timezone.utc)
    consulta = (db.query(PremioTramoCiclo)
                .filter(PremioTramoCiclo.estado
                        == EstadoPromocionDetectada.confirmado,
                        PremioTramoCiclo.aplicado_en.is_(None),
                        PremioTramoCiclo.tipo_premio.in_(
                            [TipoPremio.mes_gratis, TipoPremio.dias_gratis])))
    if tenant_id is not None:
        consulta = consulta.filter(PremioTramoCiclo.tenant_id == tenant_id)
    pendientes = consulta.with_for_update().all()

    hoy = fecha_chile(momento)
    aplicados: list[dict] = []
    for premio in pendientes:
        try:
            dias = dias_de_extension(premio.tipo_premio, premio.valor_premio)
        except ValueError:  # pragma: no cover - snapshot corrupto
            logger.warning("[Tramos] premio %s con premio inválido; se omite",
                           premio.id)
            continue
        suscripcion = _suscripcion_a_extender(
            db, tenant_id=int(premio.tenant_id),
            usuario_id=int(premio.usuario_id), hoy=hoy)
        if suscripcion is None:
            continue
        anterior = suscripcion.fecha_expiracion
        suscripcion.fecha_expiracion = fin_de_plan_chile(anterior, dias)
        premio.aplicado_en = momento
        aplicados.append({
            "premio_id": int(premio.id),
            "usuario_id": int(premio.usuario_id),
            "suscripcion_id": int(suscripcion.id),
            "dias_extendidos": dias,
            "fecha_expiracion_anterior": anterior,
            "fecha_expiracion_nueva": suscripcion.fecha_expiracion,
        })
    db.flush()
    return {
        "aplicados": aplicados,
        "total": len(aplicados),
        "siguen_pendientes": len(pendientes) - len(aplicados),
    }


# ── Progreso del alumno ("Tu ciclo" en Invita y Gana) ───────────────────────

def progreso_actual(db: Session, *, tenant_id: int, usuario_id: int,
                    ahora: Optional[datetime] = None) -> dict:
    """Estado del ciclo EN CURSO del alumno, sin datos de terceros.

    Devuelve `ciclo = None` cuando el alumno no tiene un plan vigente: es la
    misma regla que aplica el motor (sin ciclo no se evalúa), y la pantalla lo
    explica en vez de inventar un ciclo de 30 días.

    Además de la escalera y sus conteos, la pantalla necesita DOS datos de
    lectura del box para explicar el premio de consuelo: si el programa está
    encendido y el % configurado para quien invita. Se leen de la fila del
    MISMO tenant del alumno autenticado; no se expone nada más de la
    configuración.
    """
    momento = ahora or datetime.now(timezone.utc)
    hoy = fecha_chile(momento)

    tramos = (db.query(TramoReferido)
              .filter(TramoReferido.tenant_id == tenant_id,
                      TramoReferido.activo.is_(True))
              .order_by(TramoReferido.umbral_referidos)
              .all())
    escalera = [serializar_tramo(tramo) for tramo in tramos]

    config = (db.query(ConfiguracionReferidos)
              .filter(ConfiguracionReferidos.tenant_id == tenant_id)
              .first())
    datos_config = {
        "programa_activo": bool(config.activo) if config is not None else False,
        "porcentaje_descuento_invitador": (
            float(config.porcentaje_descuento_invitador)
            if config is not None
            and config.porcentaje_descuento_invitador is not None else 0.0),
    }

    pendiente = (db.query(PremioTramoCiclo)
                 .filter(PremioTramoCiclo.tenant_id == tenant_id,
                         PremioTramoCiclo.usuario_id == usuario_id,
                         PremioTramoCiclo.estado
                         == EstadoPromocionDetectada.confirmado,
                         PremioTramoCiclo.aplicado_en.is_(None))
                 .order_by(PremioTramoCiclo.id.desc())
                 .first())

    suscripcion = (db.query(Suscripcion)
                   .filter(Suscripcion.tenant_id == tenant_id,
                           Suscripcion.usuario_id == usuario_id,
                           Suscripcion.estado.notin_(
                               ESTADOS_SUSCRIPCION_NUNCA_VIGENTES),
                           vigente_hoy(Suscripcion.fecha_expiracion,
                                       Suscripcion.fecha_inicio, hoy=hoy))
                   .order_by(Suscripcion.fecha_expiracion.desc(),
                             Suscripcion.id.desc())
                   .first())
    if suscripcion is None:
        return {
            "motor": motor_del_tenant(db, tenant_id),
            "ciclo": None,
            "referidos_convertidos": 0,
            "tramo_alcanzado": None,
            "siguiente_tramo": escalera[0] if escalera else None,
            "faltan_para_siguiente": (escalera[0]["umbral_referidos"]
                                      if escalera else None),
            "escalera": escalera,
            "premio_pendiente_aplicar": pendiente is not None,
            "mensaje": ("Necesitas un plan vigente para que se evalúe tu "
                        "ciclo de referidos."),
            **datos_config,
        }

    inicio = fecha_chile(suscripcion.fecha_inicio)
    fin = fecha_chile(suscripcion.fecha_expiracion)
    siguiente = (db.query(func.min(Suscripcion.fecha_inicio))
                 .filter(Suscripcion.usuario_id == usuario_id,
                         Suscripcion.fecha_inicio > suscripcion.fecha_inicio)
                 .scalar())
    siguiente_dia = fecha_chile(siguiente) if siguiente is not None else None
    _, fin_ventana = ventana_efectiva(inicio, fin, siguiente_dia)

    # Del inicio del ciclo a HOY: el ciclo sigue abierto, así que se muestra el
    # progreso con lo que ya pasó (no se espera al cierre para informar).
    hasta = min(fin + timedelta(days=1), hoy + timedelta(days=1))
    if siguiente_dia is not None and siguiente_dia < hasta:
        hasta = siguiente_dia
    convertidos = _contar_convertidos(
        db, usuario_id=usuario_id, desde=inicio, hasta=hasta)

    alcanzado = umbral_mas_alto(convertidos, tramos)
    siguiente_tramo = next(
        (tramo for tramo in tramos
         if int(tramo.umbral_referidos) > int(convertidos)), None)

    return {
        "motor": motor_del_tenant(db, tenant_id),
        "ciclo": {
            "suscripcion_id": int(suscripcion.id),
            "inicio": inicio.isoformat(),
            "fin": fin_ventana.isoformat(),
            "dias_restantes": max((fin_ventana - hoy).days, 0),
        },
        "referidos_convertidos": convertidos,
        "tramo_alcanzado": serializar_tramo(alcanzado) if alcanzado else None,
        "siguiente_tramo": (serializar_tramo(siguiente_tramo)
                            if siguiente_tramo else None),
        "faltan_para_siguiente": (
            int(siguiente_tramo.umbral_referidos) - convertidos
            if siguiente_tramo else None),
        "escalera": escalera,
        "premio_pendiente_aplicar": pendiente is not None,
        "mensaje": None,
        **datos_config,
    }


# ── Serialización para el panel / la pantalla del alumno ────────────────────

def serializar_tramo(tramo: TramoReferido) -> dict:
    """Una fila de la escalera, con la frase del premio ya armada."""
    tipo = str(getattr(tramo.tipo_premio, "value", tramo.tipo_premio))
    return {
        "id": int(tramo.id),
        "umbral_referidos": int(tramo.umbral_referidos),
        "tipo_premio": tipo,
        "valor_premio": (float(tramo.valor_premio)
                         if tramo.valor_premio is not None else None),
        "premio_texto": texto_premio(tipo, tramo.valor_premio),
        "activo": bool(tramo.activo),
    }


def serializar_premio(premio: PremioTramoCiclo,
                      alumno: Optional[Usuario] = None) -> dict:
    """Fila de la cola de premios, con el snapshot congelado y el alumno."""
    tipo = str(getattr(premio.tipo_premio, "value", premio.tipo_premio))
    return {
        "id": int(premio.id),
        "usuario_id": int(premio.usuario_id),
        "alumno_nombre": alumno.nombre if alumno is not None else "",
        "alumno_correo": alumno.correo if alumno is not None else "",
        "tramo_id": premio.tramo_id,
        "suscripcion_id": premio.suscripcion_id,
        "ciclo_inicio": (premio.ciclo_inicio.isoformat()
                         if premio.ciclo_inicio else None),
        "ciclo_fin": (premio.ciclo_fin.isoformat()
                      if premio.ciclo_fin else None),
        "referidos_convertidos": int(premio.referidos_convertidos),
        "umbral_referidos": int(premio.umbral_referidos),
        "tipo_premio": tipo,
        "valor_premio": (float(premio.valor_premio)
                         if premio.valor_premio is not None else None),
        "premio_texto": texto_premio(tipo, premio.valor_premio),
        # Sin escalón (`tramo_id` NULL y umbral 0) = descuento de consuelo.
        "es_consuelo": es_premio_consuelo(premio),
        "estado": str(getattr(premio.estado, "value", premio.estado)),
        "fecha_deteccion": premio.fecha_deteccion,
        "fecha_confirmacion": premio.fecha_confirmacion,
        "confirmado_por_usuario_id": premio.confirmado_por_usuario_id,
        # `aplicado_en = NULL` con estado confirmado = premio GUARDADO esperando
        # que el alumno contrate un plan (no hay nada que confirmar).
        "aplicado_en": premio.aplicado_en,
        "aplicado": premio.aplicado_en is not None,
        "pendiente_de_aplicar": (premio.estado
                                 == EstadoPromocionDetectada.confirmado
                                 and premio.aplicado_en is None),
    }




