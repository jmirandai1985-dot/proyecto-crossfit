"""Carga manual de un plan CON COBRO desde la ficha del alumno (admin).

Una sola pieza para el endpoint `POST /suscripciones/cargar-con-cobro`:

* Calcula el inicio sin pisar el plan vigente: si el alumno tiene un plan
  vigente hoy, el nuevo empieza el dia siguiente a su vencimiento; si no,
  empieza hoy. Si ya existe una suscripcion FUTURA, se rechaza (no se apilan
  dos futuras sin avisar).
* Valida el precio: `valor_cobrado_clp` entero >= 0 y <= precio de lista.
* Crea la `Suscripcion` con la misma regla de creditos/ciclos/recargas que el
  flujo equivalente (`datos_suscripcion_plan`) y guarda `precio_pagado_clp`.
* Si el valor cobrado es > 0 registra un `Pago` `aprobado` con el MISMO formato
  que un pago de Mercado Pago (concepto membresia, CLP, estado aprobado) pero
  con `origen='manual_admin'`, `registrado_por`, medio de pago, precio de lista
  y descuento; ademas crea la `TransaccionFinanciera` de membresia.
* Si el valor cobrado es 0 es una CORTESIA: crea la suscripcion con
  `precio_pagado_clp=0` y un `Pago` `aprobado` de $0 (migracion 108) con
  `metodo_pago`/`tipo_pago='cortesia'`, `precio_lista_clp` y `descuento_clp` =
  precio de lista, `registrado_por` y `es_cortesia` en `detalle_json`: asi queda
  QUIEN la cargo. NO crea `TransaccionFinanciera` (no hay ingreso) y el MRR la
  excluye (aporta 0).
* El descuento de un cobro manual (lista -> valor cobrado) queda SOLO en el `Pago`
  (`precio_lista_clp`, `descuento_clp` y `detalle_json`). El parametro
  `guardar_descuento` se sigue ACEPTANDO por compatibilidad pero YA NO TIENE
  EFECTO: no escribe `usuarios.descuento_convenio_pct` (decision 2026-12: ese
  porcentaje es solo informativo y no se crea al cobrar). El checkbox de la ficha
  que lo mandaba se elimina en la Parte B.
* Con el medio `paga_despues` (plan diferido, migracion 106): la suscripcion se
  activa EXACTAMENTE igual que hoy, pero NO se crea `Pago` ni
  `TransaccionFinanciera`: nace un `PagoDiferido` en estado `pendiente` con el
  monto, la fecha de pago acordada (hoy .. hoy + 90 dias, hora de Chile) y quien
  cargo el plan, en la MISMA transaccion. El ingreso se registra recien cuando
  el alumno paga (`services/pagos_diferidos.py`). Un alumno solo puede tener
  UNA deuda abierta a la vez (409 `pago_diferido_abierto`).
* Idempotencia: `idempotencia` (enviada por el front) viaja en
  `pagos.external_reference = 'manual:<clave>'` (UNIQUE). Un reintento con la
  misma clave devuelve el resultado existente sin duplicar nada. Ademas se
  mantiene la ventana de 10 minutos por alumno+plan como red contra el doble
  envio sin clave.

El servicio NO importa FastAPI: el endpoint traduce `ErrorCargaConCobro` a
HTTP. Los helpers de fechas/precio son puros para poder probarlos aislados.
"""
import logging
import re
import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.estados import (
    ESTADOS_SUSCRIPCION_NUNCA_VIGENTES,
    ESTADOS_SUSCRIPCION_SIN_ACCESO,
    es_plan_prueba,
    plan_es_prueba,
)
from app.models.pago import Pago
from app.models.pago_diferido import (
    ESTADO_PENDIENTE,
    PagoDiferido,
    es_deuda_abierta_duplicada,
)
from app.models.plan import Plan
from app.models.suscripcion import EstadoSuscripcion, Suscripcion
from app.models.transaccion_financiera import TransaccionFinanciera
from app.models.usuario import RolUsuario, Usuario
from app.services import descuento_convenio
from app.services import ofertas_plan
from app.services import pagos_diferidos
from app.services.auditoria_service import registrar_auditoria
from app.services.metricas_service import es_plan_de_prueba
from app.utils.planes import datos_suscripcion_plan
from app.utils.santiago import (
    ahora_santiago,
    fecha_chile,
    hoy_santiago,
    inicio_del_dia_chile,
)
# `MEDIO_CORTESIA` vive en `shared.estados` (definición ÚNICA de "cortesía"): acá se
# re-exporta porque es el módulo que ESCRIBE ese medio en `pagos`.
from shared.estados import MEDIO_CORTESIA

logger = logging.getLogger(__name__)

ORIGEN_MANUAL_ADMIN = "manual_admin"
# `paga_despues` = plan diferido: el plan queda ACTIVO y la deuda se guarda en
# `pagos_diferidos` (ver `services/pagos_diferidos.py`).
MEDIO_PAGA_DESPUES = "paga_despues"
# `tarjeta` = cobro manual con tarjeta (el alumno pago en el box con su tarjeta).
# Es un medio MANUAL mas: crea su `Pago` aprobado como transferencia/efectivo y
# su etiqueta legible es "Tarjeta" (`pagos_del_dia.TIPOS_COBRO`).
MEDIOS_PAGO = ("transferencia", "tarjeta", "efectivo", "otro", MEDIO_PAGA_DESPUES)
# CORTESIA (valor cobrado 0, migracion 108): NO es un medio elegible, es la marca
# del `Pago` de $0 que deja constancia de que admin regalo el plan. Se guarda en
# `pagos.metodo_pago` y `pagos.tipo_pago` (`MEDIO_CORTESIA`, importado de
# `shared.estados`), y su etiqueta legible es "Cortesia"
# (`pagos_del_dia.TIPOS_COBRO`). No genera ingreso (`TransaccionFinanciera`).
VENTANA_IDEMPOTENCIA = timedelta(minutes=10)
_CLAVE_IDEMPOTENCIA = re.compile(r"^[A-Za-z0-9_-]{1,48}$")
ESTADOS_RECURRENTE_CERRADO = (
    EstadoSuscripcion.vencido.value,
    EstadoSuscripcion.inactiva.value,
    EstadoSuscripcion.rechazado.value,
    EstadoSuscripcion.anulada.value,
)


class ErrorCargaConCobro(Exception):
    """Error de negocio de la carga con cobro (el endpoint lo traduce a HTTP)."""

    def __init__(self, detail: str, status_code: int = 400, motivo: str = "invalido"):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code
        self.motivo = motivo


# ── Helpers puros (sin BD) ────────────────────────────────────────────────────
def es_plan_para_carga_con_cobro(plan) -> bool:
    """Plan comercial que se puede cobrar desde la ficha.

    Incluye planes activos y los OCULTOS que el admin haya creado (p. ej. un
    extendido oculto con precio): lo unico que exige es que sea comercial, con
    precio de lista mayor a 0 y que no sea un plan de prueba por nombre.
    """
    if plan is None:
        return False
    if getattr(plan, "es_comercial", True) is False:
        return False
    precio = getattr(plan, "precio_clp", None)
    if isinstance(precio, bool) or not isinstance(precio, int) or precio <= 0:
        return False
    return not es_plan_de_prueba(getattr(plan, "nombre", None))


def _dia(valor):
    """Normaliza fecha/datetime/ISO a dia calendario (en Chile si es datetime)."""
    if valor is None:
        return None
    if isinstance(valor, datetime):
        return fecha_chile(valor)
    if isinstance(valor, date):
        return valor
    if isinstance(valor, str):
        try:
            if len(valor) >= 10:
                return date.fromisoformat(valor[:10])
        except ValueError:
            return None
    return None


def _estado_texto(suscripcion):
    if isinstance(suscripcion, dict):
        estado = suscripcion.get("estado")
    else:
        estado = getattr(suscripcion, "estado", None)
    return str(getattr(estado, "value", estado) or "")


def _campo(suscripcion, nombre):
    if isinstance(suscripcion, dict):
        return suscripcion.get(nombre)
    return getattr(suscripcion, nombre, None)


def es_suscripcion_real(suscripcion) -> bool:
    """Real = estado fuera de `pendiente`/`rechazado` (misma regla de Vencidos)."""
    return _estado_texto(suscripcion) not in ESTADOS_SUSCRIPCION_NUNCA_VIGENTES


def tuvo_suscripcion_real(suscripciones) -> bool:
    """¿El alumno ya tuvo alguna vez una suscripcion real?"""
    return any(es_suscripcion_real(s) for s in (suscripciones or []))


def suscripciones_futuras(suscripciones, hoy: date):
    """Suscripciones REALES que aun no empiezan y no estan vencidas (dia Chile).

    Es la misma definicion que el chip "Vencidos" (`_suscripcion_futura_existe`).
    """
    futuras = []
    for s in (suscripciones or []):
        if not es_suscripcion_real(s):
            continue
        inicio = _dia(_campo(s, "fecha_inicio"))
        expiracion = _dia(_campo(s, "fecha_expiracion"))
        if inicio is not None and expiracion is not None \
                and inicio > hoy and expiracion >= hoy:
            futuras.append(s)
    return futuras


def vigentes_hoy(suscripciones, hoy: date):
    """Suscripciones que dan ACCESO hoy (misma regla `da_acceso_hoy`)."""
    vigentes = []
    for s in (suscripciones or []):
        estado = _estado_texto(s)
        if estado in ESTADOS_SUSCRIPCION_NUNCA_VIGENTES \
                or estado in ESTADOS_SUSCRIPCION_SIN_ACCESO:
            continue
        inicio = _dia(_campo(s, "fecha_inicio"))
        expiracion = _dia(_campo(s, "fecha_expiracion"))
        if inicio is None or expiracion is None:
            continue
        if inicio <= hoy <= expiracion:
            vigentes.append(s)
    return vigentes


def _disciplina_de_suscripcion(suscripcion, disciplina_por_suscripcion):
    """Disciplina del plan de una suscripcion (`{plan_id: disciplina_id}`)."""
    if not disciplina_por_suscripcion:
        return None
    return disciplina_por_suscripcion.get(_campo(suscripcion, "plan_id"))


def calcular_inicio_plan(suscripciones, hoy: date, *,
                         disciplina_plan=None,
                         disciplina_por_suscripcion=None) -> dict:
    """`{fecha_inicio, vigente_hasta}`: inicio sin pisar el plan vigente.

    Sin restriccion de disciplina: si hay plan vigente hoy, empieza el dia
    siguiente a su vencimiento (se toma el vencimiento mas lejano si hay mas
    de uno); si no hay plan vigente, hoy.

    Con `disciplina_plan` (migracion 103): solo encola detras de los planes
    vigentes de ESA MISMA disciplina. Si el alumno solo tiene un plan de otra
    disciplina (p. ej. CrossFit) y carga Musculacion, Musculacion empieza hoy,
    no al vencer CrossFit. Si ya tiene vigente uno de la misma disciplina,
    empieza al dia siguiente de su vencimiento.

    `disciplina_por_suscripcion` es un dict `{plan_id: disciplina_id}` que
    arma el llamador con los planes del alumno.
    """
    vigentes = vigentes_hoy(suscripciones, hoy)
    if disciplina_plan is not None:
        vigentes = [
            s for s in vigentes
            if _disciplina_de_suscripcion(s, disciplina_por_suscripcion)
            == disciplina_plan
        ]
    if not vigentes:
        return {"fecha_inicio": hoy, "vigente_hasta": None}
    hasta = max(_dia(_campo(s, "fecha_expiracion")) for s in vigentes)
    return {"fecha_inicio": hasta + timedelta(days=1), "vigente_hasta": hasta}


def validar_valor_cobrado(plan, valor_cobrado_clp) -> dict:
    """Valida el valor cobrado y devuelve el desglose exacto del descuento."""
    if isinstance(valor_cobrado_clp, bool) or not isinstance(valor_cobrado_clp, int):
        raise ErrorCargaConCobro(
            "El valor cobrado debe ser un numero entero en CLP.", 422,
            "valor_invalido")
    if valor_cobrado_clp < 0:
        raise ErrorCargaConCobro(
            "El valor cobrado no puede ser negativo.", 422, "valor_invalido")
    precio_lista = getattr(plan, "precio_clp", None)
    if isinstance(precio_lista, bool) or not isinstance(precio_lista, int) \
            or precio_lista <= 0:
        raise ErrorCargaConCobro(
            "El plan elegido no tiene un precio de lista valido para cobrar.", 400,
            "plan_sin_precio")
    if valor_cobrado_clp > precio_lista:
        raise ErrorCargaConCobro(
            f"El valor cobrado (${valor_cobrado_clp:,}) no puede superar el precio "
            f"de lista del plan (${precio_lista:,}).".replace(",", "."),
            422, "cobrado_mayor_que_lista")
    pct_exacto = descuento_convenio.porcentaje_desde_precios(
        precio_lista, valor_cobrado_clp)
    return {
        "precio_lista_clp": precio_lista,
        "valor_cobrado_clp": valor_cobrado_clp,
        "descuento_clp": precio_lista - valor_cobrado_clp,
        "descuento_pct": float(pct_exacto),
        "descuento_pct_mostrado": descuento_convenio.porcentaje_mostrado(pct_exacto),
        "descuento_pct_decimal": pct_exacto,
    }


def tipo_pago_manual(medio_pago: str) -> str:
    """Valor que se guarda en `pagos.tipo_pago` para que las superficies lo lean."""
    return str(medio_pago or "").strip().lower()


def _validar_medio(medio_pago):
    medio = str(medio_pago or "").strip().lower()
    if medio not in MEDIOS_PAGO:
        raise ErrorCargaConCobro(
            "Medio de pago invalido: usa transferencia, tarjeta, efectivo, otro "
            "o paga_despues.", 422, "medio_invalido")
    return medio


def _fecha_pago_diferida(fecha_pago, hoy: date) -> date:
    """Fecha de pago del plan diferido (regla en `services/pagos_diferidos`)."""
    try:
        return pagos_diferidos.validar_fecha_pago(fecha_pago, hoy)
    except pagos_diferidos.ErrorPagoDiferido as error:
        raise ErrorCargaConCobro(error.detalle, error.status_code,
                                 "fecha_pago_invalida") from error


def _validar_idempotencia(idempotencia):
    if idempotencia is None or str(idempotencia).strip() == "":
        return None
    clave = str(idempotencia).strip()
    if not _CLAVE_IDEMPOTENCIA.fullmatch(clave):
        raise ErrorCargaConCobro(
            "La clave de idempotencia debe tener entre 1 y 48 caracteres "
            "(letras, numeros, guion o guion bajo).", 422, "idempotencia_invalida")
    return clave


def _resultado(suscripcion, plan, pago=None, *, alumno=None, correo_enviado=False,
               descuento_guardado=False, idempotente=False, motivo_inicio=None,
               vigente_hasta=None, valor=None, precio_lista=None,
               descuento_pct=None, medio_pago=None, pago_diferido=None) -> dict:
    """Respuesta comun (alta nueva o reintento idempotente)."""
    if valor is None:
        valor = (suscripcion.precio_pagado_clp
                 if getattr(suscripcion, "precio_pagado_clp", None) is not None
                 else int(getattr(plan, "precio_clp", 0) or 0))
    if precio_lista is None:
        precio_lista = int(getattr(plan, "precio_clp", 0) or 0)
    if descuento_pct is None:
        try:
            descuento_pct = float(descuento_convenio.porcentaje_desde_precios(
                precio_lista, valor)) if precio_lista > 0 else 0.0
        except descuento_convenio.DescuentoConvenioInvalido:
            descuento_pct = 0.0
    return {
        "id": suscripcion.id,
        "plan_id": plan.id,
        "plan": plan.nombre,
        "creditos_totales": suscripcion.creditos_totales,
        "creditos_disponibles": suscripcion.creditos_disponibles,
        "fecha_inicio": (suscripcion.fecha_inicio.isoformat()
                         if suscripcion.fecha_inicio else None),
        "fecha_expiracion": (suscripcion.fecha_expiracion.isoformat()
                             if suscripcion.fecha_expiracion else None),
        "proxima_recarga": (suscripcion.proxima_recarga.isoformat()
                            if getattr(suscripcion, "proxima_recarga", None) else None),
        "recargas_pendientes": getattr(suscripcion, "recargas_pendientes", None),
        "precio_lista_clp": precio_lista,
        "precio_final_clp": valor,
        "descuento_clp": max(0, precio_lista - valor),
        "descuento_pct": descuento_pct,
        "descuento_pct_mostrado": descuento_convenio.porcentaje_mostrado(descuento_pct),
        "medio_pago": medio_pago,
        "pago_id": (pago.id if pago is not None
                    else getattr(suscripcion, "pago_id", None)),
        # Plan diferido ("paga despues"): la deuda abierta que quedo creada (o
        # `None` en una carga normal / cortesia).
        "pago_diferido_id": (pago_diferido.id if pago_diferido is not None
                             else None),
        "fecha_pago": (pago_diferido.fecha_pago.isoformat()
                       if pago_diferido is not None
                       and pago_diferido.fecha_pago else None),
        "es_cortesia": valor == 0,
        "descuento_guardado": descuento_guardado,
        "correo_enviado": correo_enviado,
        "idempotente": idempotente,
        "motivo_inicio": motivo_inicio,
        "vigente_hasta": vigente_hasta.isoformat() if vigente_hasta else None,
        "alumno_id": suscripcion.usuario_id,
        "descuento_convenio_pct": (
            float(alumno.descuento_convenio_pct)
            if alumno is not None
            and getattr(alumno, "descuento_convenio_pct", None) is not None
            else None),
    }


def _resultado_existente_suscripcion(db: Session, suscripcion: Suscripcion) -> dict:
    """Reintento idempotente de una carga ya atada a su `Pago` (cobro o cortesía).

    El camino SIN `Pago` queda para los planes diferidos ("Paga después") y para
    las cortesías anteriores a la migración 108, que no tenían fila en `pagos`.
    """
    pago = None
    if getattr(suscripcion, "pago_id", None):
        pago = db.query(Pago).filter(
            Pago.id == suscripcion.pago_id,
            Pago.tenant_id == suscripcion.tenant_id,
        ).first()
    if pago is not None:
        return _resultado_existente(db, pago)
    # Plan diferido: la suscripcion NO tiene `Pago` (se crea recien al pagar),
    # asi que su deuda es lo que identifica el reintento.
    deuda = db.query(PagoDiferido).filter(
        PagoDiferido.suscripcion_id == suscripcion.id,
        PagoDiferido.tenant_id == suscripcion.tenant_id,
    ).order_by(PagoDiferido.id.desc()).first()
    plan = db.query(Plan).filter(Plan.id == suscripcion.plan_id).first()
    alumno = db.query(Usuario).filter(
        Usuario.id == suscripcion.usuario_id).first()
    inicio = _dia(getattr(suscripcion, "fecha_inicio", None))
    hoy = hoy_santiago()
    if inicio is not None and inicio > hoy:
        motivo = "al_vencer_plan_actual"
        vigente_hasta = inicio - timedelta(days=1)
    else:
        motivo = "hoy"
        vigente_hasta = None
    return _resultado(
        suscripcion, plan, None, alumno=alumno,
        idempotente=True, motivo_inicio=motivo,
        vigente_hasta=vigente_hasta,
        valor=(suscripcion.precio_pagado_clp
               if getattr(suscripcion, "precio_pagado_clp", None) is not None
               else int(getattr(plan, "precio_clp", 0) or 0)),
        precio_lista=int(getattr(plan, "precio_clp", 0) or 0),
        medio_pago=(MEDIO_PAGA_DESPUES if deuda is not None else None),
        pago_diferido=deuda,
    )


def _resultado_existente(db: Session, pago: Pago) -> dict:
    """Resultado de un reintento idempotente (mismo `external_reference`)."""
    suscripcion = db.query(Suscripcion).filter(
        Suscripcion.id == pago.referencia_id,
        Suscripcion.tenant_id == pago.tenant_id,
    ).first()
    if suscripcion is None:
        raise ErrorCargaConCobro(
            "La clave de idempotencia ya fue usada por otro cobro.", 409,
            "idempotencia_duplicada")
    plan = db.query(Plan).filter(Plan.id == suscripcion.plan_id).first()
    alumno = db.query(Usuario).filter(
        Usuario.id == suscripcion.usuario_id).first()
    detalle = pago.detalle_json or {}
    valor = (max(0, (pago.precio_lista_clp or 0) - (pago.descuento_clp or 0))
             if pago.precio_lista_clp is not None else None)
    return _resultado(
        suscripcion, plan, pago, alumno=alumno,
        descuento_guardado=bool(detalle.get("descuento_guardado")),
        idempotente=True,
        motivo_inicio=detalle.get("motivo_inicio"),
        vigente_hasta=_dia(detalle.get("vigente_hasta")),
        valor=valor,
        precio_lista=pago.precio_lista_clp,
        descuento_pct=detalle.get("descuento_pct"),
        medio_pago=pago.metodo_pago,
    )


def cargar_plan_con_cobro(
    db: Session,
    *,
    tenant_id: int,
    actor_id: int,
    alumno_id: int,
    plan_id: int,
    valor_cobrado_clp: int,
    medio_pago: str,
    fecha_pago=None,
    nota=None,
    guardar_descuento: bool = False,
    idempotencia=None,
    avisar_por_correo: bool = False,
    background_tasks=None,
) -> dict:
    """Orquesta la carga con cobro. Ver el docstring del modulo.

    `guardar_descuento` se acepta por compatibilidad y NO tiene efecto: el
    descuento manual queda solo en el `Pago` (no escribe el porcentaje del alumno).
    """
    medio = _validar_medio(medio_pago)
    clave = _validar_idempotencia(idempotencia)
    nota_limpia = (str(nota).strip()[:200] or None) if nota is not None else None
    hoy = hoy_santiago()
    # La fecha de pago SOLO se usa con `paga_despues`: con otro medio se ignora.
    fecha_diferida = (_fecha_pago_diferida(fecha_pago, hoy)
                      if medio == MEDIO_PAGA_DESPUES else None)

    # Serializa dos cargas simultaneas del MISMO alumno (doble clic / dos pestanas).
    alumno = db.query(Usuario).filter(
        Usuario.id == alumno_id,
        Usuario.tenant_id == tenant_id,
    ).with_for_update().first()
    if alumno is None or alumno.rol != RolUsuario.alumno:
        raise ErrorCargaConCobro("Alumno no encontrado", 404, "alumno_no_encontrado")

    # Idempotencia explicita: la clave queda en la suscripcion y, cuando hay
    # `Pago`, en su `external_reference` (`manual:<clave>`). Un reintento devuelve
    # ese resultado (tambien en las cortesias, que desde la migracion 108 tienen
    # su `Pago` de $0).
    external_ref = f"manual:{clave}" if clave else f"manual:{uuid.uuid4().hex}"
    if clave:
        existente = db.query(Suscripcion).filter(
            Suscripcion.tenant_id == tenant_id,
            Suscripcion.idempotencia_carga == clave,
        ).first()
        if existente is not None:
            db.rollback()
            return _resultado_existente_suscripcion(db, existente)

    # Una sola deuda abierta por alumno: se revisa ANTES de crear nada (el
    # indice unico parcial es la ultima red, ver el commit mas abajo).
    if medio == MEDIO_PAGA_DESPUES and pagos_diferidos.tiene_deuda_abierta(
            db, tenant_id=tenant_id, alumno_id=alumno_id):
        raise ErrorCargaConCobro(pagos_diferidos.MENSAJE_DEUDA_ABIERTA, 409,
                                 "pago_diferido_abierto")

    plan = db.query(Plan).filter(
        Plan.id == plan_id,
        Plan.tenant_id == tenant_id,
    ).first()
    if plan is None:
        raise ErrorCargaConCobro("Plan no encontrado", 404, "plan_no_encontrado")
    if not es_plan_para_carga_con_cobro(plan):
        raise ErrorCargaConCobro(
            "El plan elegido no es un plan comercial con precio para cobrar.", 400,
            "plan_no_cobrable")

    # Cobro recurrente vivo de MP: un alta manual dejaria dos cobros por el mismo
    # plan (mismo guard que `crear_suscripcion` / `cargar_plan_*`).
    recurrente = db.query(Suscripcion).filter(
        Suscripcion.tenant_id == tenant_id,
        Suscripcion.usuario_id == alumno_id,
        Suscripcion.mp_preapproval_id.isnot(None),
        Suscripcion.estado.notin_(ESTADOS_RECURRENTE_CERRADO),
    ).order_by(Suscripcion.id.desc()).first()
    if recurrente is not None:
        raise ErrorCargaConCobro(
            "Este alumno tiene un cobro automatico de Mercado Pago vivo: el alta "
            "manual le dejaria dos cobros por el mismo plan. Cancela primero el "
            "cobro recurrente y vuelve a intentarlo.", 409, "recurrente_vivo")

    # Misma ventana de idempotencia que el alta manual cuando no vino clave.
    if not clave:
        gemela = db.query(Suscripcion).filter(
            Suscripcion.tenant_id == tenant_id,
            Suscripcion.usuario_id == alumno_id,
            Suscripcion.plan_id == plan.id,
            Suscripcion.created_at >= datetime.now(timezone.utc) - VENTANA_IDEMPOTENCIA,
        ).order_by(Suscripcion.id.desc()).first()
        if gemela is not None:
            raise ErrorCargaConCobro(
                "Ya existe una carga de este plan para este alumno hace menos de "
                "10 minutos. Si de verdad necesitas otra, espera unos minutos.",
                409, "duplicado_reciente")

    desglose = validar_valor_cobrado(plan, valor_cobrado_clp)
    # Una cortesia (valor 0) NO se puede diferir: no hay saldo que pagar despues.
    if medio == MEDIO_PAGA_DESPUES and desglose["valor_cobrado_clp"] <= 0:
        raise ErrorCargaConCobro(
            "Un plan con 'Paga después' tiene que tener un valor a cobrar "
            "mayor que 0: una cortesía no se puede diferir.", 422,
            "valor_diferido_invalido")

    # Suscripciones del alumno: futuro existente / plan vigente / inicio.
    suscripciones = db.query(Suscripcion).filter(
        Suscripcion.tenant_id == tenant_id,
        Suscripcion.usuario_id == alumno_id,
    ).order_by(Suscripcion.fecha_expiracion.desc(), Suscripcion.id.desc()).all()
    futuras = suscripciones_futuras(suscripciones, hoy)
    if futuras:
        futura = futuras[0]
        plan_futuro = db.query(Plan).filter(Plan.id == futura.plan_id).first()
        nombre = getattr(plan_futuro, "nombre", f"Plan #{futura.plan_id}")
        raise ErrorCargaConCobro(
            "El alumno ya tiene una suscripcion futura "
            f"({nombre}, empieza el "
            f"{_dia(futura.fecha_inicio).strftime('%d-%m-%Y')}). "
            "No se apilan dos planes futuros: edita o espera esa suscripcion.",
            409, "suscripcion_futura")

    disciplina_plan = getattr(plan, "disciplina_id", None)
    disciplina_por_suscripcion = None
    if disciplina_plan is not None and suscripciones:
        # La regla de inicio por disciplina necesita la disciplina del plan de
        # cada suscripcion vigente. Se consulta solo cuando el plan nuevo esta
        # restringido; los planes generales conservan la regla de siempre sin
        # una query extra.
        plan_ids = {
            getattr(s, "plan_id", None) for s in suscripciones
            if getattr(s, "plan_id", None) is not None
        }
        planes_existentes = []
        if plan_ids:
            planes_existentes = db.query(Plan).filter(
                Plan.id.in_(plan_ids)).all() or []
        disciplina_por_suscripcion = {
            p.id: getattr(p, "disciplina_id", None)
            for p in planes_existentes
        }
    inicio = calcular_inicio_plan(
        suscripciones, hoy,
        disciplina_plan=disciplina_plan,
        disciplina_por_suscripcion=disciplina_por_suscripcion,
    )
    inicio_dt = inicio_del_dia_chile(inicio["fecha_inicio"])
    datos_plan = datos_suscripcion_plan(plan, inicio_dt)
    # `guardar_descuento` NO tiene efecto (compat): ya no se guarda el porcentaje
    # en el alumno. `descuento_guardado` queda en False para decir la verdad:
    # el descuento vive solo en el `Pago` de abajo.
    descuento_guardado = False
    motivo_inicio = ("al_vencer_plan_actual"
                     if inicio["vigente_hasta"] else "hoy")

    suscripcion = Suscripcion(
        tenant_id=tenant_id,
        usuario_id=alumno_id,
        plan_id=plan.id,
        estado=EstadoSuscripcion.activo,
        creditos_totales=datos_plan["creditos_totales"],
        creditos_disponibles=datos_plan["creditos_disponibles"],
        fecha_inicio=inicio_dt,
        fecha_expiracion=datos_plan["fecha_expiracion"],
        proxima_recarga=datos_plan["proxima_recarga"],
        recargas_pendientes=datos_plan["recargas_pendientes"],
        precio_pagado_clp=desglose["valor_cobrado_clp"],
        idempotencia_carga=clave,
    )
    db.add(suscripcion)
    db.flush()

    pago = None
    pago_diferido = None
    if medio == MEDIO_PAGA_DESPUES:
        # PLAN DIFERIDO ("paga despues"): el plan queda ACTIVO igual que hoy,
        # pero NO se registra ingreso (ni `Pago` ni `TransaccionFinanciera`):
        # la deuda guarda el saldo y su fecha. El ingreso nace cuando el alumno
        # paga (tarjeta por webhook o comprobante aprobado por el admin).
        pago_diferido = PagoDiferido(
            tenant_id=tenant_id,
            alumno_id=alumno_id,
            suscripcion_id=suscripcion.id,
            plan_id=plan.id,
            monto_clp=desglose["valor_cobrado_clp"],
            fecha_pago=fecha_diferida,
            estado=ESTADO_PENDIENTE,
            creado_por=actor_id,
        )
        db.add(pago_diferido)
        db.flush()
    else:
        # PAGO de la carga: el cobro normal y la CORTESIA ($0) pasan por el MISMO
        # registro, asi que en los dos queda el medio, el precio de lista, el
        # descuento y quien lo cargo (`registrado_por`). La cortesia es un `Pago`
        # de $0 (migracion 108: `ck_pagos_monto_positivo` ahora es `>= 0`) con
        # `metodo_pago`/`tipo_pago` = 'cortesia' y NO genera ingreso: no entro
        # plata, asi que no se crea `TransaccionFinanciera`.
        es_cortesia = desglose["valor_cobrado_clp"] == 0
        detalle_pago = {
            "origen": ORIGEN_MANUAL_ADMIN,
            "registrado_por": actor_id,
            "medio_pago": medio,
            "nota": nota_limpia,
            "precio_lista_clp": desglose["precio_lista_clp"],
            "descuento_clp": desglose["descuento_clp"],
            "descuento_pct": desglose["descuento_pct"],
            "descuento_guardado": descuento_guardado,
            "motivo_inicio": motivo_inicio,
            "vigente_hasta": (inicio["vigente_hasta"].isoformat()
                              if inicio["vigente_hasta"] else None),
        }
        if es_cortesia:
            detalle_pago["es_cortesia"] = True
        pago = Pago(
            tenant_id=tenant_id,
            usuario_id=alumno_id,
            concepto="membresia",
            referencia_tipo="suscripcion",
            referencia_id=suscripcion.id,
            monto_clp=desglose["valor_cobrado_clp"],
            moneda="CLP",
            estado="aprobado",
            proveedor=ORIGEN_MANUAL_ADMIN,
            origen=ORIGEN_MANUAL_ADMIN,
            registrado_por=actor_id,
            precio_lista_clp=desglose["precio_lista_clp"],
            descuento_clp=desglose["descuento_clp"],
            external_reference=external_ref,
            metodo_pago=(MEDIO_CORTESIA if es_cortesia else medio),
            tipo_pago=(MEDIO_CORTESIA if es_cortesia
                       else tipo_pago_manual(medio)),
            estado_detalle=("cortesia_admin" if es_cortesia
                            else "cobro_manual_admin"),
            pagado_en=ahora_santiago(),
            detalle_json=detalle_pago,
        )
        db.add(pago)
        db.flush()
        suscripcion.pago_id = pago.id
        if not es_cortesia:
            nombre_alumno = alumno.nombre or f"usuario #{alumno_id}"
            db.add(TransaccionFinanciera(
                tenant_id=tenant_id,
                tipo="ingreso",
                categoria="membresia",
                monto=desglose["valor_cobrado_clp"],
                descripcion=f"Suscripcion plan {plan.nombre} ({nombre_alumno})",
                referencia_tipo="suscripcion",
                referencia_id=suscripcion.id,
                fecha=hoy_santiago(),
            ))

    # Al igual que los otros altas pagas, el plan Prueba activo se expira SOLO si
    # el nuevo plan empieza hoy. Si empieza al vencer el actual, el plan vigente
    # (incluido Prueba) NO se acorta.
    if not es_plan_prueba(plan.nombre) and motivo_inicio == "hoy":
        sus_prueba = db.query(Suscripcion).join(
            Plan, Suscripcion.plan_id == Plan.id
        ).filter(
            Suscripcion.tenant_id == tenant_id,
            Suscripcion.usuario_id == alumno_id,
            Suscripcion.estado == "activo",
            plan_es_prueba(Plan.nombre),
        ).all()
        for sp in sus_prueba:
            sp.estado = "vencido"

    # 🔒 2026-12: el descuento del cobro manual NO se escribe en el alumno
    # (`usuarios.descuento_convenio_pct` es solo informativo y no se crea al
    # cobrar). Antes aca se hacia `alumno.descuento_convenio_pct = ...` cuando
    # `guardar_descuento` venia marcado; se quito a proposito (decision 2026-12).

    suscripcion_id = suscripcion.id
    pago_id = pago.id if pago is not None else None
    pago_diferido_id = pago_diferido.id if pago_diferido is not None else None
    try:
        # La suscripcion y la deuda (o el pago + la transaccion) se confirman
        # en la MISMA transaccion: si algo falla no queda nada a medias.
        db.commit()
    except IntegrityError as error:
        db.rollback()
        # Red del indice unico parcial: dos cargas simultaneas del mismo alumno
        # con "paga despues" -> la segunda responde 409, nunca 500.
        if es_deuda_abierta_duplicada(error):
            raise ErrorCargaConCobro(
                pagos_diferidos.MENSAJE_DEUDA_ABIERTA, 409,
                "pago_diferido_abierto") from error
        raise
    db.refresh(suscripcion)

    registrar_auditoria(
        db,
        tenant_id=tenant_id,
        usuario_id=actor_id,
        accion="CREATE",
        entidad="suscripcion",
        entidad_id=suscripcion_id,
        detalle={
            "accion": ("cargar_plan_pago_diferido"
                       if pago_diferido is not None
                       else "cargar_plan_con_cobro"),
            "origen": ORIGEN_MANUAL_ADMIN,
            "admin_id": actor_id,
            "actor_id": actor_id,
            "alumno_id": alumno_id,
            "plan_id": plan.id,
            "plan_nombre": plan.nombre,
            "precio_lista_clp": desglose["precio_lista_clp"],
            "valor_cobrado_clp": desglose["valor_cobrado_clp"],
            "descuento_clp": desglose["descuento_clp"],
            "descuento_pct": desglose["descuento_pct"],
            "medio_pago": medio,
            "nota": nota_limpia,
            "pago_id": pago_id,
            # Plan diferido: la deuda abierta que nace (monto y fecha acordada).
            "pago_diferido_id": pago_diferido_id,
            "monto": desglose["valor_cobrado_clp"],
            "fecha_pago": (fecha_diferida.isoformat()
                           if fecha_diferida else None),
            "es_cortesia": desglose["valor_cobrado_clp"] == 0,
            # `guardar_descuento` = lo que pidio el cliente (compat, sin efecto);
            # `descuento_guardado` = si quedo un % en el alumno (siempre False).
            "guardar_descuento": bool(guardar_descuento),
            "descuento_guardado": descuento_guardado,
            "descuento_guardado_pct": (
                float(desglose["descuento_pct_decimal"])
                if descuento_guardado else None),
            "fecha_inicio": suscripcion.fecha_inicio.isoformat(),
            "fecha_expiracion": (suscripcion.fecha_expiracion.isoformat()
                                 if suscripcion.fecha_expiracion else None),
            "motivo_inicio": motivo_inicio,
            "vigente_hasta": (inicio["vigente_hasta"].isoformat()
                              if inicio["vigente_hasta"] else None),
            "creditos_totales": suscripcion.creditos_totales,
            "creditos_disponibles": suscripcion.creditos_disponibles,
            "proxima_recarga": (suscripcion.proxima_recarga.isoformat()
                                if suscripcion.proxima_recarga else None),
            "recargas_pendientes": suscripcion.recargas_pendientes,
        },
    )

    # ── Oferta de plan (Parte A) ─────────────────────────────────────────────
    # Si el plan cargado es el de una OFERTA pendiente y el cobro NO quedó
    # diferido ("Paga después" no es plata cobrada), la oferta se cierra como
    # `pagada` y su aviso sale de la campana del alumno. BEST-EFFORT: nunca
    # corta la carga.
    if pago_diferido is None:
        try:
            ofertas_plan.marcar_pagada(
                db, tenant_id=tenant_id, alumno_id=alumno_id, plan_id=plan.id)
        except Exception as e:      # noqa: BLE001 — la oferta nunca corta la carga
            logger.warning(
                "No se pudo cerrar la oferta de plan del alumno %s: %s",
                alumno_id, e)

    correo_enviado = False
    if pago_diferido is not None:
        # Correo del plan diferido: sale SIEMPRE (no depende del checkbox
        # `avisar_por_correo`), porque al alumno hay que contarle cuando paga.
        if (alumno.correo or "").strip():
            try:
                from app.services import email_service
                correo_enviado = bool(
                    email_service.enviar_email_pago_diferido_cargado(
                        nombre=alumno.nombre,
                        correo=alumno.correo,
                        plan=plan.nombre,
                        monto=desglose["valor_cobrado_clp"],
                        fecha_pago=fecha_diferida,
                        alumno_id=alumno.id,
                        tenant_id=tenant_id,
                    ))
            except Exception as error:  # noqa: BLE001 - el correo nunca tumba la carga
                logger.warning(
                    "No se pudo enviar el correo de plan diferido cargado "
                    "(deuda %s): %s", pago_diferido_id, error)
                correo_enviado = False
    elif avisar_por_correo and (alumno.correo or "").strip():
        try:
            from app.services import email_service
            correo_enviado = bool(email_service.enviar_email_plan_cargado(
                nombre=alumno.nombre,
                correo=alumno.correo,
                plan=plan.nombre,
                clases=(None if suscripcion.creditos_totales is None
                        else suscripcion.creditos_disponibles),
                fecha=suscripcion.fecha_expiracion,
                alumno_id=alumno.id,
                tenant_id=tenant_id,
            ))
        except Exception as error:  # noqa: BLE001 - el correo nunca tumba la carga
            logger.warning(
                "No se pudo enviar el correo de plan cargado con cobro "
                "(suscripcion %s): %s", suscripcion_id, error)
            correo_enviado = False

    if background_tasks is not None:
        try:
            from app.services import churn_service
            churn_service.programar_recalculo(
                background_tasks, tenant_id, alumno_id)
        except Exception as error:  # noqa: BLE001 - best-effort
            logger.warning("No se pudo programar el recalculo de churn: %s", error)

    return _resultado(
        suscripcion, plan, pago,
        alumno=alumno, correo_enviado=correo_enviado,
        descuento_guardado=descuento_guardado,
        motivo_inicio=motivo_inicio,
        vigente_hasta=inicio["vigente_hasta"],
        valor=desglose["valor_cobrado_clp"],
        precio_lista=desglose["precio_lista_clp"],
        descuento_pct=desglose["descuento_pct"],
        medio_pago=medio,
        pago_diferido=pago_diferido,
    )
