"""
Créditos de una suscripción a partir de su plan: **UNA sola regla** para todos los flujos.

La regla
--------
  * Plan **ilimitado** (`es_ilimitado = True`) → `None`. Un plan sin cupo no tiene un "número de
    clases" que guardar: `NULL` es lo que el front pinta como "∞" (`pages/admin/Alumnos.jsx`,
    `components/AlumnoFichaCoach.jsx`, `pages/alumno/Dashboard.jsx`) y lo que el resto del backend
    trata como "no descontar" (`api/v1/reservas.py`, `services/beneficios_service.py`).
  * Plan **con cupo** → sus clases TAL CUAL (`plan.creditos`), incluso 0.

En PROD los ilimitados (King Kong, Donkey Kong, Diosa Griega, Influencer) están cargados con
`creditos = 0`, así que un `or 999` —el centinela viejo que vivía copiado en la aprobación de
solicitudes y en la compra de emergencia— guardaba `999` y el panel del box mostraba "999 créditos"
en un plan ilimitado (bug de producción del 2026-10-08, alumno 533). El alta manual del admin
(`pages/admin/Alumnos.jsx` → `POST /suscripciones`) ya mandaba `null` para esos planes: acá queda
escrito una sola vez para que los tres caminos coincidan.

Uso:
    from app.utils.planes import creditos_de_plan

    Suscripcion(**..., creditos_totales=creditos_de_plan(plan),
                     creditos_disponibles=creditos_de_plan(plan))

Y para la compra de emergencia, que además arrastra lo que le quedaba al alumno:

    from app.utils.planes import creditos_de_emergencia

    creditos = creditos_de_emergencia(plan, tokens_sobrantes)

Ver `backend/tests/test_creditos_de_plan.py` y `backend/tests/test_comprar_emergencia.py`.
"""
from datetime import date, datetime, timedelta
from typing import Optional

from app.utils.santiago import (fecha_chile, fin_de_plan_chile,
                                hoy_santiago, inicio_del_dia_chile)

# ── Planes EXTENDIDOS (trimestral / semestral / anual) ────────────────────────
DIAS_CICLO = 30
PERIODOS_EXTENDIDOS = (3, 6, 12)
SUFIJO_PERIODO = {3: "trimestral", 6: "semestral", 12: "anual"}

# Planes ESPECIALES de migración (sin precio, ocultos, reutilizables):
# 1..30 clases por ciclo, o Full (ilimitado). El nombre es determinista para
# poder buscar/crear el mismo plan sin duplicarlo.
CLASES_ESPECIAL_MIN = 1
CLASES_ESPECIAL_MAX = 30

# ── "Clases extra por mes" de una suscripción (migración 112) ─────────────────
# Clases que el admin le regala a UNA suscripción (p. ej. Gorila 12 + 4 extra).
# No cambia el plan (sigue siendo el que pagó) ni se hereda a suscripciones
# nuevas; se suma al cupo del plan en CADA recarga mensual de esa suscripción.
CLASES_EXTRA_MIN = 0
CLASES_EXTRA_MAX = 20


def validar_clases_extra_mes(valor) -> int:
    """Valida el extra mensual de una suscripción (entero entre 0 y 20).

    ValueError (el endpoint lo traduce a 400). No acepta bool, None ni fracciones.
    """
    mensaje = ("Las clases extra por mes deben ser un entero entre "
               f"{CLASES_EXTRA_MIN} y {CLASES_EXTRA_MAX}.")
    if isinstance(valor, bool) or valor is None:
        raise ValueError(mensaje)
    try:
        numero = int(valor)
    except (TypeError, ValueError):
        raise ValueError(mensaje)
    if isinstance(valor, float) and not valor.is_integer():
        raise ValueError(mensaje)
    if numero < CLASES_EXTRA_MIN or numero > CLASES_EXTRA_MAX:
        raise ValueError(mensaje)
    return numero


def cupo_efectivo_mes(creditos_totales, clases_extra_mes=0) -> int:
    """Cupo de un ciclo mensual: clases del PLAN + clases extra por mes.

    `creditos_totales` sigue siendo el cupo del plan (12); el extra sólo engorda
    el cupo de ESA suscripción (12 + 4 = 16). Ambos nunca negativos.
    """
    total = max(0, int(creditos_totales or 0))
    extra = max(0, int(clases_extra_mes or 0))
    return total + extra


def clases_extra_a_sumar(clases_extra_actual, clases_extra_nuevo) -> int:
    """Clases que se suman a `creditos_disponibles` al SUBIR el extra (delta).

    Subir de a a b suma `b - a` al saldo actual; bajarlo o dejarlo igual no suma
    ni quita nada (el alumno conserva las clases de su ciclo actual).
    """
    actual = max(0, int(clases_extra_actual or 0))
    nuevo = max(0, int(clases_extra_nuevo or 0))
    return max(0, nuevo - actual)


def aplicar_extra_a_disponibles(creditos_disponibles, clases_extra_actual,
                                clases_extra_nuevo):
    """`creditos_disponibles` resultante al cambiar el extra (delta inmediato).

    `None` (plan ilimitado / sin saldo) se queda `None`. Nunca resta: bajar o
    quitar el extra no le quita clases al ciclo que está corriendo.
    """
    if creditos_disponibles is None:
        return None
    return (int(creditos_disponibles)
            + clases_extra_a_sumar(clases_extra_actual, clases_extra_nuevo))


def creditos_de_plan(plan) -> Optional[int]:
    """Clases que le corresponden a una suscripción de `plan` (`None` = ilimitado).

    Acepta cualquier objeto con `es_ilimitado`/`creditos` (o `None`, si el plan no existe): sin
    plan no hay cupo que prometer, así que devuelve `None` en vez de inventar un número. Si el
    objeto no trae la marca `es_ilimitado`, se respeta su `creditos` tal cual (ante la duda, el
    número del plan; nunca un centinela inventado).
    """
    if plan is None or getattr(plan, "es_ilimitado", False):
        return None
    return getattr(plan, "creditos", None)


def creditos_de_emergencia(plan, tokens_sobrantes=0) -> Optional[int]:
    """Créditos que quedan después de una compra de emergencia: `plan + sobrantes`.

    Es la otra mitad de la misma regla (`creditos_de_plan` + lo que el alumno NO alcanzó a usar):

      * plan **ilimitado** → `None`: no hay un número que sumar (`NULL` = "∞" en el front);
      * plan **con cupo** → sus clases **más** `tokens_sobrantes`;
      * `tokens_sobrantes` `None` o negativo → cuenta como 0. Un saldo negativo no es
        "sobrante" y no se arrastra como deuda al plan nuevo.

    Por qué existe
    --------------
    `POST /comprar-emergencia` dice "1ra vez al año: acumula tokens sobrantes al mes
    siguiente" y calculaba `tokens_sobrantes`… para después guardar
    `creditos_de_plan(plan)` a secas: lo que le quedaba al alumno se **pisaba** (se
    devolvía en la respuesta y se perdía en la base). Hoy el guard del endpoint exige
    `creditos_disponibles == 0` (con clases disponibles no hace falta la emergencia), así
    que el caso es defensivo; pero la cuenta tiene que ser la correcta si ese guard se
    relaja, si el plan tiene un cupo mayor que 0 y, sobre todo, porque es la regla
    escrita en el endpoint: no puede depender de una precondición para no destruir datos.

    Ver `backend/tests/test_comprar_emergencia.py`.
    """
    del_plan = creditos_de_plan(plan)
    if del_plan is None:
        return None
    return del_plan + max(0, tokens_sobrantes or 0)


# ══════════════════════════════════════════════════════════════════════════════
# Planes EXTENDIDOS: clases por mes, datos iniciales de suscripción y recarga
# ══════════════════════════════════════════════════════════════════════════════
#
# Reglas (una sola definición para todos los flujos):
#   * Plan extendido: `periodo_meses` en {3, 6, 12}; `duracion_dias` = meses*30;
#     `creditos` = clases POR CICLO (las clases por mes del plan base);
#     `precio_clp` = precio total del periodo.
#   * Ciclo = 30 días contados desde el día de contratación (día de Chile).
#     La recarga ocurre al INICIO (00:00 Chile) del día `inicio + 30 días`, para
#     que el cron de la madrugada la aplique el día calendario que corresponde
#     (un `inicio + 30 días` con la hora de contratación correría la recarga un
#     día en el cron de las 00:xx).
#   * `fecha_expiracion` = fin del día de Chile de `inicio + duracion_dias`
#     (misma regla `fin_de_plan_chile` de todos los planes).
#   * `recargas_pendientes` = periodo_meses - 1 (la primera carga es el alta).


def meses_de_plan(duracion_dias) -> int:
    """Meses de 30 días que representa la duración (mínimo 1)."""
    try:
        dias = int(duracion_dias or DIAS_CICLO)
    except (TypeError, ValueError):
        dias = DIAS_CICLO
    return max(1, round(dias / DIAS_CICLO))


def es_plan_extendido(plan) -> bool:
    """¿El plan es un plan extendido nuevo (`periodo_meses` informado)?"""
    return bool(getattr(plan, "periodo_meses", None))


def plan_es_ilimitado(plan) -> bool:
    """¿El plan es ILIMITADO? `es_ilimitado=True` o `creditos NULL` (sin cupo).

    Misma regla que el frontend (`utils/alumnos.planEsIlimitado`): un plan sin
    número de clases no tiene cupo que recargar.
    """
    if plan is None:
        return False
    return (bool(getattr(plan, "es_ilimitado", False))
            or getattr(plan, "creditos", None) is None)


def clases_por_mes_de_plan(plan) -> int:
    """Clases por mes (por ciclo) de un plan.

    En un plan extendido `creditos` YA guarda las clases por ciclo. En un plan
    normal `creditos` es el total del periodo, así que se reparte entre sus meses
    de 30 días (un mensual de 30 días devuelve `creditos` tal cual).
    Ilimitado / sin plan / sin créditos -> 0.
    """
    if plan is None or getattr(plan, "es_ilimitado", False):
        return 0
    creditos = getattr(plan, "creditos", None)
    if creditos is None:
        return 0
    try:
        total = int(creditos)
    except (TypeError, ValueError):
        return 0
    if total <= 0:
        return 0
    if es_plan_extendido(plan):
        return total
    return max(0, round(total / meses_de_plan(getattr(plan, "duracion_dias", None))))


def nombre_plan_extendido(nombre_base: str, periodo_meses: int) -> str:
    """`<Nombre base> trimestral|semestral|anual` (máx. 100 caracteres)."""
    sufijo = SUFIJO_PERIODO[int(periodo_meses)]
    base = " ".join((nombre_base or "").split())
    max_base = max(1, 100 - len(sufijo) - 1)
    return f"{base[:max_base].rstrip()} {sufijo}"


def nombre_plan_especial_migracion(clases_por_ciclo=None,
                                   periodo_meses: int = 3,
                                   es_ilimitado: bool = False) -> str:
    """Nombre determinista de un plan ESPECIAL de migración.

    * Full (ilimitado): `Especial full trimestral` / `... semestral` / `... anual`.
    * Con cupo: `Especial N clases trimestral` / `... semestral` / `... anual`.
    """
    sufijo = SUFIJO_PERIODO[int(periodo_meses)]
    if es_ilimitado:
        return f"Especial full {sufijo}"
    return f"Especial {int(clases_por_ciclo)} clases {sufijo}"


def _inicio_ciclo_siguiente(inicio) -> datetime:
    """00:00 hora de Chile del día `inicio + 30 días`."""
    dia = fecha_chile(inicio) if isinstance(inicio, datetime) else inicio
    if dia is None:
        dia = hoy_santiago()
    return inicio_del_dia_chile(dia + timedelta(days=DIAS_CICLO))


def datos_suscripcion_plan(plan, inicio) -> dict:
    """Datos iniciales de una Suscripcion a partir de un plan y su fecha de inicio.

    ÚNICO helper compartido por todos los lugares que crean una suscripción desde
    un plan (aprobación/compra/webhook/alta manual/Cargar plan/Cargar plan
    extendido). Para un plan NORMAL devuelve exactamente la regla de siempre
    (`creditos_de_plan` + `fin_de_plan_chile`) y la recarga en `None`. Para un
    plan EXTENDIDO agrega `proxima_recarga` y `recargas_pendientes` según las
    reglas del periodo; si el extendido es ILIMITADO (hereda `es_ilimitado=True`
    y `creditos NULL` del base) deja créditos en `None` y NO programa recargas.
    """
    es_extendido = es_plan_extendido(plan)
    if es_extendido:
        periodo = int(plan.periodo_meses)
        duracion = getattr(plan, "duracion_dias", None) or periodo * DIAS_CICLO
        if plan_es_ilimitado(plan):
            return {
                "creditos_totales": None,
                "creditos_disponibles": None,
                # El extra por mes es de UNA suscripción y NO se hereda: toda
                # suscripción nueva (renovación u otro plan) nace en 0.
                "clases_extra_mes": 0,
                "fecha_expiracion": fin_de_plan_chile(inicio, duracion),
                "proxima_recarga": None,
                "recargas_pendientes": None,
            }
        clases = clases_por_mes_de_plan(plan)
        return {
            "creditos_totales": clases,
            "creditos_disponibles": clases,
            "clases_extra_mes": 0,
            "fecha_expiracion": fin_de_plan_chile(inicio, duracion),
            "proxima_recarga": _inicio_ciclo_siguiente(inicio),
            "recargas_pendientes": max(0, periodo - 1),
        }
    creditos = creditos_de_plan(plan)
    return {
        "creditos_totales": creditos,
        "creditos_disponibles": creditos,
        "clases_extra_mes": 0,
        "fecha_expiracion": fin_de_plan_chile(
            inicio, getattr(plan, "duracion_dias", DIAS_CICLO)),
        "proxima_recarga": None,
        "recargas_pendientes": None,
    }


def _a_fecha_chile(valor, *, es_hoy=False):
    """Normaliza date/datetime/ISO a un `date` de Chile (o `hoy_santiago()`)."""
    if valor is None:
        if es_hoy:
            return hoy_santiago()
        raise ValueError("La fecha de término es obligatoria.")
    if isinstance(valor, datetime):
        return fecha_chile(valor)
    if isinstance(valor, date):
        return valor
    if isinstance(valor, str):
        try:
            return date.fromisoformat(valor)
        except ValueError:
            raise ValueError("La fecha de término debe tener el formato AAAA-MM-DD.")
    raise ValueError("La fecha de término es obligatoria.")


def calcular_carga_manual_extendida(periodo_meses, fecha_termino, hoy=None,
                                    sin_recargas: bool = False) -> dict:
    """Ciclos de una carga MANUAL de plan extendido (migrado), pura y sin BD.

    Del alumno migrado solo se conoce la fecha de término. Los ciclos se cuentan
    HACIA ATRÁS en bloques de 30 días: `inicio_calculado = fecha_termino - periodo*30
    días` (día de Chile) y los límites de ciclo son `inicio_calculado + 30*k días`
    para k = 1 .. periodo_meses - 1, a las 00:00 de Chile. El último ciclo termina
    en la fecha de término.

    * `proxima_recarga` = primer límite ESTRICTAMENTE posterior a `hoy` (día de
      Chile), como datetime 00:00 de Chile. Si no quedan límites (último ciclo):
      `None`.
    * `recargas_pendientes` = cantidad de límites desde `proxima_recarga` inclusive
      hasta el final (`0` si no hay límites futuros).
    * `sin_recargas=True` (plan Full ilimitado especial): valida las mismas fechas
      pero NO programa recargas: `proxima_recarga = None` y
      `recargas_pendientes = None` (no se crean columnas de recarga).
    * Valida rango: `fecha_termino` no puede ser anterior a hoy ni superar
      `periodo_meses * 30` días desde hoy (ValueError -> el endpoint responde 400).

    Caso de referencia: periodo 3, término 2027-03-01, hoy 2026-12-16 ->
    inicio_calculado 2026-12-01, límites 2026-12-31 y 2027-01-30,
    proxima_recarga 2026-12-31 00:00 Chile, recargas_pendientes 2.
    """
    try:
        periodo = int(periodo_meses)
    except (TypeError, ValueError):
        raise ValueError(
            "Periodo inválido: usa 3 (trimestral), 6 (semestral) o 12 (anual).")
    if periodo not in PERIODOS_EXTENDIDOS:
        raise ValueError(
            "Periodo inválido: usa 3 (trimestral), 6 (semestral) o 12 (anual).")

    fin = _a_fecha_chile(fecha_termino)
    hoy_dia = _a_fecha_chile(hoy, es_hoy=True)
    if fin < hoy_dia:
        raise ValueError("La fecha de término no puede ser anterior a hoy.")
    max_dias = periodo * DIAS_CICLO
    if (fin - hoy_dia).days > max_dias:
        raise ValueError(
            f"La fecha de término no puede superar los {max_dias} días del "
            f"periodo ({periodo} meses) desde hoy.")

    inicio_calculado = fin - timedelta(days=max_dias)
    if sin_recargas:
        return {
            "inicio_calculado": inicio_calculado,
            "proxima_recarga": None,
            "recargas_pendientes": None,
        }
    limites = [
        inicio_calculado + timedelta(days=DIAS_CICLO * k)
        for k in range(1, periodo)
    ]
    futuros = [dia for dia in limites if dia > hoy_dia]
    if not futuros:
        return {
            "inicio_calculado": inicio_calculado,
            "proxima_recarga": None,
            "recargas_pendientes": 0,
        }
    proxima_dia = futuros[0]
    pendientes = sum(1 for dia in limites if dia >= proxima_dia)
    return {
        "inicio_calculado": inicio_calculado,
        "proxima_recarga": inicio_del_dia_chile(proxima_dia),
        "recargas_pendientes": pendientes,
    }


def calcular_recarga_ciclo(*, proxima_recarga, recargas_pendientes,
                           fecha_expiracion, ahora, creditos_totales,
                           reservadas_en_ciclo: int = 0,
                           clases_extra_mes: int = 0) -> dict:
    """Calcula el estado de la suscripción tras la recarga automática de un ciclo.

    Es una función PURA (sin BD) para poder probar la aritmética de fechas,
    saltos de ciclo y créditos. El cupo del ciclo nuevo es el cupo EFECTIVO
    (`creditos_totales` del plan + `clases_extra_mes` de ESTA suscripción; p. ej.
    12 + 4 = 16) y NO se acumula con el saldo anterior: cada recarga reinicia el
    saldo a ese cupo. El llamador pasa el conteo de reservas YA hechas para el
    ciclo que empieza (`reservadas_en_ciclo`): esas clases se descuentan del cupo
    del nuevo ciclo para no duplicar créditos ya usados en reservas futuras, y el
    resultado nunca queda negativo.

    Devuelve `recargar=False` si no corresponde (no venció el ciclo, no quedan
    recargas, ya expiró o faltan datos). Si corresponde, `proxima_recarga` y
    `recargas_pendientes` quedan en una una sola pasada con TODOS los ciclos
    vencidos consumidos (cron caído varios días no acumula recargas), y
    `creditos_disponibles` es el cupo efectivo del ciclo nuevo (nunca negativo).
    """
    estado = {
        "recargar": False,
        "proxima_recarga": proxima_recarga,
        "recargas_pendientes": recargas_pendientes,
        "creditos_disponibles": None,
        "ciclos_avanzados": 0,
        "inicio_ciclo": None,
    }
    if (proxima_recarga is None or recargas_pendientes is None
            or int(recargas_pendientes) <= 0 or fecha_expiracion is None
            or creditos_totales is None):
        return estado
    if fecha_expiracion <= ahora:
        return estado
    if proxima_recarga > ahora:
        return estado

    pendientes = int(recargas_pendientes)
    prox = proxima_recarga
    ciclos = 0
    inicio_ciclo = None
    # Cada frontera de 30 días <= ahora consume UNA recarga pendiente. Si el cron
    # estuvo caído varios días, se consumen todos los ciclos vencidos; las clases
    # se reinician UNA sola vez (al final).
    while pendientes > 0 and prox <= ahora:
        inicio_ciclo = prox
        prox = inicio_del_dia_chile(fecha_chile(prox + timedelta(days=DIAS_CICLO)))
        pendientes -= 1
        ciclos += 1

    if ciclos == 0:
        return estado

    total = cupo_efectivo_mes(creditos_totales, clases_extra_mes)
    reservadas = max(0, int(reservadas_en_ciclo or 0))
    disponibles = max(0, total - reservadas)
    return {
        "recargar": True,
        "proxima_recarga": prox,
        "recargas_pendientes": pendientes,
        "creditos_disponibles": disponibles,
        "ciclos_avanzados": ciclos,
        "inicio_ciclo": inicio_ciclo,
    }
