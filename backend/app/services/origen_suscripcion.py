"""Cómo se cargó cada plan de la ficha del alumno (quién, cuándo, cuánto y de dónde).

Una sola definición para las dos listas de la ficha:

  * el Resumen (tarjeta "Planes activos"), que lee `GET /suscripciones`;
  * la pestaña Membresías (tabla "Suscripciones registradas"), que lee
    `GET /alumnos/{id}/historial?seccion=membresias`.

Reglas (las del diseño aprobado):

  * Con `Pago` APROBADO:
      - cortesía (`Pago` de $0 con medio `cortesia`) -> origen `cortesia`.
      - Mercado Pago -> origen `pago_app`, medio `mercadopago`
        ("Tarjeta (Mercado Pago)" en la ficha).
      - carga manual del admin -> origen `carga_manual`, medio de la carga
        (`transferencia` / `tarjeta` / `efectivo` / `otro`) y monto `monto_clp`.
  * Sin `Pago`: manda la auditoría del alta (`entidad='suscripcion'`, CREATE):
      - `cargar_plan_existente` -> `traspaso_boxmagic`,
      - `cargar_plan_extendido` -> `plan_extendido`,
      - `cargar_plan_con_cobro` / `cargar_plan_pago_diferido` -> `carga_manual`,
      - cualquier otra alta auditada -> `carga_sin_cobro`,
      - sin auditoría no se adivina: `sin_dato`.
  * "Cargado por": un pago de Mercado Pago dice "Pago en la app"; si no, el
    nombre de `pagos.registrado_por`; si no hay pago, `suscripciones.aprobado_por`;
    si tampoco, el usuario de la auditoría del alta. Sin nombre queda `None`
    (la ficha pinta "Sin dato").
  * `cargado_en`: fecha de creación de la suscripción, en hora de Chile.
  * `en_cola`: el plan todavía no parte (`fecha_inicio` en el futuro, día de Chile).

El dinero NO se toca: esto sólo lee (`pagos`, `auditoria`, `usuarios`). El pago
que se mira es el APROBADO y lo aporta quien llama
(`historial_alumno_service.pagos_aprobados_por_suscripcion`, que resuelve las
tres vías cobro↔membresía en UNA consulta); acá se agregan, como máximo, dos
consultas por lote (auditoría y nombres), nunca una por plan.

Las etiquetas visibles ("Carga manual", "Transferencia", "Sin cobro registrado"…)
viven en el helper puro del frontend (`frontend/src/utils/fichaPlanes.js`): acá
sólo viajan códigos y datos.
"""
from typing import Final, Optional

from app.models.auditoria import Auditoria
from app.models.usuario import Usuario
from app.schemas.suscripcion import OrigenSuscripcionOut
from app.services.pagos_del_dia import (
    es_cobro_manual, es_cortesia, tipo_cobro_del_pago,
)
from app.utils.santiago import fecha_chile, hoy_santiago

# ── Códigos de origen (los traduce `utils/fichaPlanes.js`) ────────────────────
ORIGEN_PAGO_APP: Final[str] = "pago_app"
ORIGEN_CARGA_MANUAL: Final[str] = "carga_manual"
ORIGEN_CORTESIA: Final[str] = "cortesia"
ORIGEN_TRASPASO_BOXMAGIC: Final[str] = "traspaso_boxmagic"
ORIGEN_CARGA_SIN_COBRO: Final[str] = "carga_sin_cobro"
ORIGEN_PLAN_EXTENDIDO: Final[str] = "plan_extendido"
ORIGEN_SIN_DATO: Final[str] = "sin_dato"

# ── Códigos de medio de pago ──────────────────────────────────────────────────
MEDIO_TRANSFERENCIA: Final[str] = "transferencia"
MEDIO_TARJETA: Final[str] = "tarjeta"
MEDIO_EFECTIVO: Final[str] = "efectivo"
MEDIO_OTRO: Final[str] = "otro"
MEDIO_MERCADO_PAGO: Final[str] = "mercadopago"
MEDIO_CORTESIA: Final[str] = "cortesia"
# Los cuatro medios que el admin elige a mano en "Cargar plan con cobro".
MEDIOS_CARGA: Final[tuple] = (
    MEDIO_TRANSFERENCIA, MEDIO_TARJETA, MEDIO_EFECTIVO, MEDIO_OTRO,
)

# Texto del "Cargado por" cuando el alumno pagó solo por la app (neutro: no
# supone el género de la persona). Mismo criterio que `pagos_del_dia.PAGADOR_ALUMNO`,
# con el texto aprobado para la ficha.
CARGADO_POR_PAGO_APP: Final[str] = "Pago en la app"

# ── Auditoría del alta: acciones que explican el origen de un plan sin Pago ────
ENTIDAD_SUSCRIPCION: Final[str] = "suscripcion"
ACCION_AUDITORIA_ALTA: Final[str] = "CREATE"
ACCION_CARGAR_EXISTENTE: Final[str] = "cargar_plan_existente"
ACCION_CARGAR_CON_COBRO: Final[str] = "cargar_plan_con_cobro"
ACCION_CARGAR_DIFERIDO: Final[str] = "cargar_plan_pago_diferido"
ACCION_CARGAR_EXTENDIDO: Final[str] = "cargar_plan_extendido"
# Alta auditada SIN `detalle.accion` (el alta del mesón, `POST /suscripciones`):
# hay un admin que la cargó pero la auditoría no dice con qué flujo. Se marca así
# para distinguirla de "no hay auditoría" (que queda en `sin_dato`) y la ficha la
# rotula "Carga sin cobro".
ACCION_ALTA_SIN_DETALLE: Final[str] = "alta_plan"

# Acciones de alta que el sistema reconoce (misma lista que escribe la auditoría).
ACCIONES_AUDITORIA_ORIGEN: Final[tuple] = (
    ACCION_CARGAR_EXISTENTE, ACCION_CARGAR_CON_COBRO,
    ACCION_CARGAR_DIFERIDO, ACCION_CARGAR_EXTENDIDO,
)

ORIGEN_POR_ACCION: Final[dict] = {
    ACCION_CARGAR_EXISTENTE: ORIGEN_TRASPASO_BOXMAGIC,
    ACCION_CARGAR_EXTENDIDO: ORIGEN_PLAN_EXTENDIDO,
    ACCION_CARGAR_CON_COBRO: ORIGEN_CARGA_MANUAL,
    ACCION_CARGAR_DIFERIDO: ORIGEN_CARGA_MANUAL,
}


def _texto(valor) -> Optional[str]:
    """Texto recortado, o None si no hay un string con contenido."""
    if not isinstance(valor, str):
        return None
    texto = valor.strip()
    return texto or None


def _medio_manual(pago) -> Optional[str]:
    """Medio de una carga manual (`transferencia` / `tarjeta` / `efectivo` / `otro`).

    Sale del mismo resolvedor que "Pagos del día" (`tipo_cobro_del_pago`); un
    cobro viejo que sólo tenga `metodo_pago` se mira ahí también. Un valor que
    no es uno de los cuatro medios de la carga no se traduce (None).
    """
    clave, _etiqueta = tipo_cobro_del_pago(pago)
    if clave in MEDIOS_CARGA:
        return clave
    crudo = str(getattr(pago, "metodo_pago", None) or "").strip().lower()
    return crudo if crudo in MEDIOS_CARGA else None


def datos_origen(suscripcion, pago=None, *, nombre_registrado_por=None,
                 nombre_aprobado_por=None, nombre_auditoria=None,
                 accion_auditoria=None, hoy=None) -> dict:
    """Los seis campos de origen de UNA suscripción. PURA (sin BD ni reloj propio).

    Recibe la suscripción, su `Pago` aprobado (o None) y lo que se sepa de quién
    la cargó (`nombre_registrado_por` = el admin de `pagos.registrado_por`,
    `nombre_aprobado_por` = el de `suscripciones.aprobado_por`, `nombre_auditoria`
    = el de la auditoría del alta) más la acción interna de esa auditoría.
    `hoy` se inyecta (default: día de Chile) para probar `en_cola` sin reloj.

    Devuelve SIEMPRE las seis claves de `OrigenSuscripcionOut` (los None son
    "sin dato", nunca un valor inventado).
    """
    hoy = hoy or hoy_santiago()
    monto_clp = None
    medio_pago = None
    origen = ORIGEN_SIN_DATO

    es_manual = pago is not None and es_cobro_manual(pago)
    if pago is not None:
        bruto = getattr(pago, "monto_clp", None)
        try:
            monto_clp = None if bruto is None else int(bruto)
        except (TypeError, ValueError):
            monto_clp = None
        if es_cortesia(pago):
            origen = ORIGEN_CORTESIA
            medio_pago = MEDIO_CORTESIA
        elif es_manual:
            origen = ORIGEN_CARGA_MANUAL
            medio_pago = _medio_manual(pago)
        else:
            origen = ORIGEN_PAGO_APP
            medio_pago = MEDIO_MERCADO_PAGO
    elif accion_auditoria:
        origen = ORIGEN_POR_ACCION.get(accion_auditoria, ORIGEN_CARGA_SIN_COBRO)

    if pago is not None and not es_manual:
        # Lo pagó el alumno por la app: no hay administrador que lo cargara.
        cargado_por = CARGADO_POR_PAGO_APP
    else:
        cargado_por = (_texto(nombre_registrado_por)
                       or _texto(nombre_aprobado_por)
                       or _texto(nombre_auditoria))

    inicio = getattr(suscripcion, "fecha_inicio", None)
    en_cola = bool(inicio is not None and fecha_chile(inicio) > hoy)

    return OrigenSuscripcionOut(
        cargado_por_nombre=cargado_por,
        cargado_en=fecha_chile(getattr(suscripcion, "created_at", None)),
        monto_clp=monto_clp,
        medio_pago=medio_pago,
        origen=origen,
        en_cola=en_cola,
    ).model_dump()


def auditorias_de_origen(db, tenant_id: int, ids) -> dict:
    """`{suscripcion_id: (accion_interna, usuario_id)}` del alta de cada plan.

    UNA consulta para todas las suscripciones (nada de N+1). Sólo mira la
    auditoría de ALTA (`accion='CREATE'`, `entidad='suscripcion'`), que es la que
    escriben las cargas manuales (`cargar_plan_existente`, `cargar_plan_con_cobro`,
    `cargar_plan_pago_diferido`, `cargar_plan_extendido` y el alta del mesón sin
    `detalle.accion`). Las demás auditorías de la fila (recargas, anulación,
    cancelación del cobro recurrente…) no dicen cómo se cargó el plan.
    """
    ids = [i for i in ids if i is not None]
    if not ids:
        return {}
    filas = (
        db.query(Auditoria.entidad_id, Auditoria.usuario_id,
                 Auditoria.accion, Auditoria.detalle)
        .filter(Auditoria.tenant_id == tenant_id,
                Auditoria.entidad == ENTIDAD_SUSCRIPCION,
                Auditoria.accion == ACCION_AUDITORIA_ALTA,
                Auditoria.entidad_id.in_(ids))
        .order_by(Auditoria.id)
        .all()
    )
    por_suscripcion = {}
    for entidad_id, usuario_id, _accion, detalle in filas:
        interna = None
        if isinstance(detalle, dict):
            interna = _texto(detalle.get("accion"))
        if interna is not None and interna not in ACCIONES_AUDITORIA_ORIGEN:
            continue
        # Se queda la ÚLTIMA fila de alta (el orden por id lo garantiza). Un alta
        # sin `detalle.accion` es la del mesón: hay auditoría (y su usuario), pero
        # el flujo no se distingue.
        por_suscripcion[entidad_id] = (interna or ACCION_ALTA_SIN_DETALLE, usuario_id)
    return por_suscripcion


def nombres_de_usuarios(db, tenant_id: int, ids) -> dict:
    """`{usuario_id: nombre}` en UNA consulta (vacío si no hay ids)."""
    ids = {i for i in ids if i is not None}
    if not ids:
        return {}
    return {
        uid: nombre for uid, nombre in (
            db.query(Usuario.id, Usuario.nombre)
            .filter(Usuario.id.in_(ids), Usuario.tenant_id == tenant_id)
            .all()
        )
    }


def origenes_por_suscripcion(db, tenant_id: int, suscripciones,
                             pagos_por_suscripcion=None, *, hoy=None) -> dict:
    """`{suscripcion_id: {...datos_origen}}` de TODAS las suscripciones, por lote.

    `pagos_por_suscripcion` es `{suscripcion_id: (Pago, nombre_admin)}` (lo que
    devuelve `historial_alumno_service.pagos_aprobados_por_suscripcion`): se recibe
    armado para no repetir la consulta de pagos ni resolverla por fila. Las dos
    consultas que hace esta función (auditoría del alta y nombres) son una sola
    vez para toda la lista.
    """
    suscripciones = list(suscripciones or [])
    if not suscripciones:
        return {}
    pagos_por_suscripcion = pagos_por_suscripcion or {}
    ids = [s.id for s in suscripciones]
    auditorias = auditorias_de_origen(db, tenant_id, ids)

    # Nombres que faltan resolver: `aprobado_por` de la suscripción y el usuario
    # de la auditoría (el de `pago.registrado_por` ya viene en el pago).
    ids_nombres = {
        s.aprobado_por for s in suscripciones
        if getattr(s, "aprobado_por", None)
    }
    ids_nombres.update(
        usuario_id for _accion, usuario_id in auditorias.values() if usuario_id)
    nombres = nombres_de_usuarios(db, tenant_id, ids_nombres)

    hoy = hoy or hoy_santiago()
    resultado = {}
    for suscripcion in suscripciones:
        pago, nombre_admin = pagos_por_suscripcion.get(suscripcion.id, (None, None))
        accion, usuario_auditoria = auditorias.get(suscripcion.id, (None, None))
        resultado[suscripcion.id] = datos_origen(
            suscripcion, pago,
            nombre_registrado_por=nombre_admin,
            nombre_aprobado_por=nombres.get(getattr(suscripcion, "aprobado_por", None)),
            nombre_auditoria=nombres.get(usuario_auditoria),
            accion_auditoria=accion,
            hoy=hoy,
        )
    return resultado
