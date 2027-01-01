"""ÚNICA definición de "días para vencer el plan vigente de un alumno" (días de Chile).

POR QUÉ EXISTE
--------------
Antes había DOS caminos que calculaban lo mismo y podían NO coincidir en la misma
pantalla de Fidelización:

  * la **situación** (columna "Motivo"): un TEXTO congelado que escribía
    `kpis_populate` al poblar `predictions_churn` (query propia: `func.max`
    por alumno, comercial);
  * la **recomendación** (columna "Recomendación"): se calculaba EN VIVO en
    `fidelizacion_plantillas` (otra query + otra resta de fechas).

El alumno #165 (Josefa) mostraba "plan vence en 7 días" arriba y "Su plan vence en
3 día(s)" abajo: la situación venía de un snapshot viejo (poblado 4 días antes) y la
recomendación era de hoy. Ahora las dos columnas salen de UNA sola función y, además,
la situación dice la FECHA de vencimiento (no un nº de días que envejece): aunque el
snapshot se pobló días antes, el texto sigue siendo verdad servido al día siguiente.

REGLAS
------
* Días CALENDARIO de Chile: `fecha_chile(fecha_expiracion) - hoy_santiago()` — el día
  de vencimiento cuenta 0 (todavía sirve) y nunca es negativo (una suscripción ya
  vencida no dice "-2 días").
* Suscripción VIGENTE = `estado = 'activo'` y `vigente_hoy(fecha_expiracion)` (el día
  de vencimiento COMPLETO, en hora de Chile); si hay varias, gana la que vence MÁS
  TARDE (la que el alumno va a renovar).
* `sin_pase=True` excluye el "Pase de regreso" (por NOMBRE exacto, `plan_no_es_pase`): lo
  usa el churn/BI para no contar un pase regalado como plan vigente. Cuenta CUALQUIER otro
  plan con acceso (también los planes especiales de migración con `es_comercial=false`). La
  Fidelización (criterio 5 de sus plantillas) NO excluye el Pase (`sin_pase=False`).
"""
from datetime import date, datetime, timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.estados import plan_no_es_pase, vigente_hoy
from app.models.plan import Plan
from app.models.suscripcion import Suscripcion
from app.utils.santiago import fecha_chile, hoy_santiago

# Estado comercial de una membresía que HOY da acceso (el único que se considera vigente).
ESTADO_SUSCRIPCION_ACTIVO = "activo"

# El corte de "plan por vencer" que usa la RECOMENDACIÓN del churn (probabilidad y tramos).
# La SITUACIÓN (columna "Motivo") ya no nombra el nº de días por vencer: dice la FECHA de
# vencimiento del plan vigente (ver `motivo_situacion`), que es estable y no se desincroniza.
DIAS_PLAN_POR_VENCER = 7


def plural_dias(n: int) -> str:
    """`1 -> 'día'`, cualquier otro -> `'días'` (misma regla que el resto del módulo)."""
    return "día" if n == 1 else "días"


def motivo_situacion(dias_sin_asistir, dias_para_vencer, tiene_historial: bool = True) -> str:
    """El `motivo` (columna "Motivo" del panel de Fidelización) armado 100% EN VIVO.

    Texto ÚNICO para las dos ramas del BI (heurística y ML) y para el servido en vivo del panel:
    `dias_sin_asistir` (días desde la última asistencia, o desde el alta) + qué pasa con el plan
    vigente. Es la SITUACIÓN actual del alumno: del snapshot del modelo sólo quedan el riesgo, la
    probabilidad y el arquetipo (números del modelo), nunca esta frase.

    `tiene_historial=False` (nunca asistió, p. ej. un alumno migrado) cambia la base del texto a
    "Sin asistencias registradas": los días que se cuentan son desde su alta y no son días "sin
    asistir" reales.

    La frase del plan dice la FECHA (`plan vigente hasta DD/MM`), no el nº de días: una fecha
    no envejece. `dias_para_vencer` (los días de Chile que le quedan al plan, tal como los
    devuelve `dias_hasta`) se convierte ACÁ a esa fecha con `hoy + dias`, así el texto es el
    MISMO tanto en el snapshot como servido al día siguiente. Un texto con "vence en 6 días"
    quedaba viejo al día siguiente y había que refrescarlo con un regex frágil (que este diseño
    elimina). `dias_para_vencer = None` -> HOY no tiene un plan usable: "sin plan vigente".
    """
    if tiene_historial is False:
        base = "Sin asistencias registradas"
    else:
        dias_sin_asistir = int(dias_sin_asistir or 0)
        base = f"{dias_sin_asistir} {plural_dias(dias_sin_asistir)} sin asistir"
    if dias_para_vencer is None:
        return f"{base} · sin plan vigente"
    vence = hoy_santiago() + timedelta(days=int(dias_para_vencer))
    return f"{base} · plan vigente hasta {vence.day:02d}/{vence.month:02d}"


def dias_hasta(fecha_expiracion, hoy: date | None = None) -> int | None:
    """Días (de Chile) que le quedan a `fecha_expiracion` desde `hoy`. `None` entra/sale.

    Es la aritmética del módulo: la usan la situación del BI, la recomendación y el
    refresco en vivo. El día de vencimiento cuenta 0 y nunca hay negativos.
    """
    if fecha_expiracion is None:
        return None
    hoy = hoy or hoy_santiago()
    return max(0, (fecha_chile(fecha_expiracion) - hoy).days)


def suscripcion_vigente(db: Session, alumno, hoy: date | None = None,
                        sin_pase: bool = False):
    """`(Suscripcion, Plan)` de la membresía que HOY da acceso, o `None`.

    Si hay más de una, gana la que vence MÁS TARDE. `sin_pase=True` excluye el
    "Pase de regreso" (por nombre exacto, ver el docstring del módulo).
    """
    hoy = hoy or hoy_santiago()
    consulta = (
        db.query(Suscripcion, Plan)
        .join(Plan, Suscripcion.plan_id == Plan.id)
        .filter(
            Suscripcion.tenant_id == alumno.tenant_id,
            Suscripcion.usuario_id == alumno.id,
            Suscripcion.estado == ESTADO_SUSCRIPCION_ACTIVO,
            # El día de vencimiento cuenta COMPLETO y en hora de Chile.
            vigente_hoy(Suscripcion.fecha_expiracion, hoy=hoy),
        )
    )
    if sin_pase:
        consulta = consulta.filter(plan_no_es_pase(Plan.nombre))
    return consulta.order_by(
        Suscripcion.fecha_expiracion.desc(), Suscripcion.id.desc()).first()


def suscripcion_en_curso(db: Session, alumno, hoy: date | None = None,
                         tenant_id: int | None = None):
    """`(Suscripcion, Plan)` del plan que **cursa HOY** (activo, ya empezó y no vence), o `None`.

    A diferencia de `suscripcion_vigente` (que sólo mira `fecha_expiracion`), acá el
    borde de abajo TAMBIÉN cuenta: `estado='activo'` + `fecha_inicio <= hoy <=
    fecha_expiracion` (días de Chile). Así un **plan en cola** (fecha_inicio futura)
    no cuenta como "el plan en curso" — no extiende la vigencia de nada. Si hay más
    de uno, gana el que vence más tarde (mismo desempate que el resto del módulo).

    La usa la vigencia AL LEER del porcentaje informativo del alumno
    (`descuento_convenio.convenio_vigente`).
    """
    hoy = hoy or hoy_santiago()
    return (
        db.query(Suscripcion, Plan)
        .join(Plan, Suscripcion.plan_id == Plan.id)
        .filter(
            Suscripcion.tenant_id == (tenant_id if tenant_id is not None
                                      else alumno.tenant_id),
            Suscripcion.usuario_id == alumno.id,
            Suscripcion.estado == ESTADO_SUSCRIPCION_ACTIVO,
            vigente_hoy(Suscripcion.fecha_expiracion, Suscripcion.fecha_inicio, hoy),
        )
        .order_by(Suscripcion.fecha_expiracion.desc(), Suscripcion.id.desc())
        .first()
    )


def vencimiento_en_curso_lote(db: Session, tenant_id: int, ids: list,
                              hoy: date | None = None) -> dict:
    """`{usuario_id: fecha_expiracion (día de Chile)}` del plan EN CURSO de cada alumno.

    Versión en lote de `suscripcion_en_curso` (UNA consulta, sin N+1): sólo los
    alumnos con plan activo que ya empezó y no venció hoy; los planes en cola no
    aparecen. Un alumno sin plan en curso NO está en el dict.
    """
    ids = [i for i in ids if i is not None]
    if not ids:
        return {}
    hoy = hoy or hoy_santiago()
    filas = (
        db.query(Suscripcion.usuario_id, func.max(Suscripcion.fecha_expiracion))
        .join(Plan, Suscripcion.plan_id == Plan.id)
        .filter(
            Suscripcion.tenant_id == tenant_id,
            Suscripcion.usuario_id.in_(ids),
            Suscripcion.estado == ESTADO_SUSCRIPCION_ACTIVO,
            vigente_hoy(Suscripcion.fecha_expiracion, Suscripcion.fecha_inicio, hoy),
        )
        .group_by(Suscripcion.usuario_id)
        .all()
    )
    return {usuario_id: _dia_chile(vence) for usuario_id, vence in filas}


def _dia_chile(valor):
    """`date` del día de Chile para un instante de la BD (o el `date` tal cual)."""
    if valor is None:
        return None
    if isinstance(valor, datetime):
        return fecha_chile(valor)
    return valor


def dias_para_vencer_plan(db: Session, alumno, hoy: date | None = None,
                          sin_pase: bool = False) -> int | None:
    """Días para vencer el plan VIGENTE del alumno (o `None` si no tiene uno usable hoy).

    LA función: la llaman la situación (`kpis_populate`) y la recomendación
    (`fidelizacion_plantillas`). Una sola definición => un solo número.
    """
    fila = suscripcion_vigente(db, alumno, hoy, sin_pase)
    if fila is None:
        return None
    suscripcion, _plan = fila
    return dias_hasta(suscripcion.fecha_expiracion, hoy)


def dias_para_vencer_lote(db: Session, tenant_id: int, ids: list,
                          hoy: date | None = None,
                          sin_pase: bool = True) -> dict:
    """`{usuario_id: días_para_vencer}` para TODA una lista, en UNA query (sin N+1).

    Mismo criterio que `dias_para_vencer_plan` (vigente, vence más tarde, excepción del
    Pase opcional). Lo usa `GET /kpis/churn` para refrescar la situación en vivo.
    """
    if not ids:
        return {}
    hoy = hoy or hoy_santiago()
    consulta = (
        db.query(Suscripcion.usuario_id, func.max(Suscripcion.fecha_expiracion))
        .join(Plan, Suscripcion.plan_id == Plan.id)
        .filter(
            Suscripcion.tenant_id == tenant_id,
            Suscripcion.usuario_id.in_(ids),
            Suscripcion.estado == ESTADO_SUSCRIPCION_ACTIVO,
            vigente_hoy(Suscripcion.fecha_expiracion, hoy=hoy),
        )
    )
    if sin_pase:
        consulta = consulta.filter(plan_no_es_pase(Plan.nombre))
    filas = consulta.group_by(Suscripcion.usuario_id).all()
    return {uid: dias_hasta(vence, hoy) for uid, vence in filas}



