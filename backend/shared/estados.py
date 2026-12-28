"""Estados compartidos por la app y el mantenimiento: la ÚNICA definición de cada criterio.

Dos criterios viven acá:

1. **`reservas.estado` = cancelada** (lista + helpers). `reservas.estado` es un
   `character varying(32)` (default `'reserved'`), no un enum: la base no impide que aparezca
   cualquier valor. En los datos conviven DOS formas de "cancelada":

* `'cancelled'` — la que ESCRIBE la app (`DELETE /reservas/{id}` de `app/api/v1/reservas.py`);
* `'cancelada'` — la del enum viejo `estado_reserva`, que `kpis_populate.py` todavía cuenta.

   Antes cada lado comparaba por su cuenta: la app contra el literal `'cancelled'` y el job con
   `ILIKE '%cancel%'`. Con dos criterios separados, una variante nueva rompía uno de los dos lados
   en silencio: un `'cancelled_x'` pasaba por "viva" en el paso 8, que le escribe `updated_at` —el
   dato con el que A.3 reconstruye la devolución del crédito—. Acá vive UNA lista, la que usan los
   dos.

2. **`suscripciones.estado` = "estuvo vigente"** (`ESTADOS_SUSCRIPCION_NUNCA_VIGENTES` +
   `sql_suscripcion_vigente()`) y **"da acceso hoy"** (`ESTADOS_SUSCRIPCION_SIN_ACCESO`, que corta
   la baja del BOX / los casos manuales). Ver el docstring de cada uno: el primero es el criterio
   de las métricas históricas (MRR del mes anterior, cohorte de retención/churn de 30 días); el
   segundo corta el acceso de una suscripción `inactiva` aunque sus fechas todavía den. Una
   cancelación o pausa de Mercado Pago **NO** entra en ninguno de los dos: la fila sigue `activo`
   y el acceso lo decide la `fecha_expiracion`.

3. **`planes.es_comercial` = "es una membresía de cliente"** (`COLUMNA_ES_COMERCIAL` +
   `sql_plan_comercial()`): excluye de las métricas los planes que existen para dar acceso sin
   ser un cliente (el "Pase de regreso").

4. **`pedidos.estado` = "venta del Bazar COBRADA"** (`ESTADOS_PAGO_BAZAR`): un pedido sólo es plata
   cobrada cuando está `validado` o `entregado`. Lo usan las tres pantallas que hablan de ventas
   del Bazar (BI → `daily_kpis.ingresos_bazar`, Reportes → Excel/histórico y el historial del
   alumno → sección Pagos), que antes tenían TRES reglas distintas (el Excel contaba también los
   `pendiente`).

5. **`pagos` = cortesía** (`MEDIO_CORTESIA`, `es_pago_cortesia()`, `sql_pago_cortesia()`): una
   cortesía es un `Pago` de $0 con medio `cortesia`. Sigue apareciendo en las listas, pero NO
   cuenta como cobro (no suma a las cantidades) ni como "alumno nuevo que pagó".

⚠️ **Este paquete no puede importar NADA** (ni `app`, ni SQLAlchemy, ni FastAPI): lo usa también el
Cron Job, cuya imagen (`backend/Dockerfile.cron`) copia sólo `maintenance/` y `shared/`. Los
predicados de SQLAlchemy viven en la app (`app/core/estados.py`).
"""
from typing import Final

# Lo que ESCRIBE la app al cancelar (una sola forma, la de siempre).
ESTADO_CANCELADO: Final[str] = "cancelled"

# ── Cancelación automática por SUSPENSIÓN de plan ─────────────────────────────
# `DELETE /reservas/{id}` escribe `cancelled` (cancelación manual del alumno) y
# `PUT /reservas/{id}` con `estado='cancelled'` hace lo mismo. La suspensión del
# plan (`crear_suspension`) cancela reservas SOLAS —sin que el alumno toque nada—
# y por una causa distinta (se va de vacaciones, no desistió de la clase). Reusar
# `'cancelled'` mezclaría en el historial/reportes una baja auto-servicio con una
# baja manual: por eso acá nace un estado nuevo y distinguible.
ESTADO_CANCELADA_POR_SUSPENSION: Final[str] = "cancelada_por_suspension"

# ── Cancelación automática por ANULACIÓN del plan (migración 110) ─────────────
# Cuando el admin anula un plan desde la ficha, las reservas FUTURAS de ESE plan
# se cancelan solas con esta causa. Es una cancelación más (la reserva deja de
# estar viva), distinguible de la manual y de la suspensión en el historial.
ESTADO_CANCELADA_POR_ANULACION: Final[str] = "cancelada_por_anulacion"

# Todo lo que se LEE como "cancelada": la misma lista para la app y para el SQL del job.
# `cancelada_por_suspension` y `cancelada_por_anulacion` SÍ entran acá: SON
# cancelaciones (la reserva deja de estar viva), sólo que con una causa
# distinguible. Si no estuvieran, la reserva cancelada seguiría "viva" para el
# índice parcial único (`uq_reservas_clase_alumno_viva`) y para el SQL del
# mantenimiento: el alumno no podría volver a reservar la clase cancelada y los
# reportes la contarían como activa. Como cada estado se escribe sólo con su
# causa, los reportes que quieren distinguir "manual vs suspensión vs anulación"
# filtran por el literal exacto.
ESTADOS_CANCELADA: Final[tuple] = (
    "cancelled", "cancelada", "cancelada_por_suspension", "cancelada_por_anulacion")


def lista_sql(estados: tuple | None = None) -> str:
    """`'cancelled', 'cancelada'`: la lista pronta para un `IN (...)` / `NOT IN (...)`.

    Los valores son constantes del código (nunca texto de una env var), así que interpolarlos en
    el SQL es seguro; el helper existe para que no haya una segunda lista escrita a mano.
    Se lee la constante del MÓDULO en cada llamada (no se captura como default), así que
    cambiarla se refleja en el SQL del job sin tocar nada más.
    """
    valores = ESTADOS_CANCELADA if estados is None else estados
    return ", ".join(f"'{e}'" for e in valores)


def es_cancelada(valor) -> bool:
    """¿Este `estado` es una cancelación? **Exacto**, igual que el `IN` del SQL del job.

    Deliberadamente no se adivina por parecido (nada de `lower()`, `strip()` ni `LIKE`):
    `'cancelled_x'` o `'Cancelled'` NO son cancelaciones. Una variante nueva se ve en la detección
    A.6 del mantenimiento —que la compara contra esta misma lista y pone el run rojo— en vez de
    tratarse como cancelada "por si acaso". `None` no es cancelación.
    """
    return valor in ESTADOS_CANCELADA


# ── `suscripciones.estado`: ¿esta suscripción pudo haber estado vigente en una fecha? ──────────
# A diferencia de `reservas.estado`, acá la columna SÍ es un enum nativo (`estado_suscripcion`,
# migración 023), así que la lista es cerrada: no hay variantes que adivinar. El enum se parte en
# dos, sin solapamiento ni huecos (test_g del test compartido lo verifica
# contra `EstadoSuscripcion` para que un estado nuevo no se clasifique en silencio):
#
#   * nunca vigentes → `pendiente` (todavía no se aprobó), `rechazado` (no se aprobó nunca) y
#     `anulada` (el admin anuló el plan desde la ficha, migración 110: la anulación es definitiva y
#     nunca cuenta como plan). Una fila así puede tener fechas que caigan dentro de la ventana,
#     pero NUNCA contó: no suma MRR ni entra a la cohorte de retención de ningún mes.
#   * vigentes → `activo` (lo está hoy), `vencido` (lo estuvo hasta su `fecha_expiracion`) e
#     `inactiva` (baja del BOX / caso manual; migración 068). Una `vencido` o una
#     `inactiva` SÍ cuentan para los meses en los que estuvieron vigentes: es justamente lo que se
#     estaba perdiendo al filtrar por el estado de HOY.
#
# El prefijo `ESTADOS_SUSCRIPCION_` no es decorativo: `app/api/v1/asistencia.py` tiene su propio
# `ESTADOS_VIGENTES` local (estados de RESERVA: confirmada/completada) y el test compartido falla si
# alguno de estos nombres se define fuera de acá (una sola definición por criterio).
ESTADOS_SUSCRIPCION_NUNCA_VIGENTES: Final[tuple] = ("pendiente", "rechazado", "anulada")
ESTADOS_SUSCRIPCION_VIGENTES: Final[tuple] = ("activo", "vencido", "inactiva")


# ── `suscripciones.estado`: ¿esta suscripción DA ACCESO hoy? ──────────────────────────────────────
# Tercer criterio, distinto de "estuvo vigente": el acceso se corta cuando el BOX da de baja la
# suscripción (`inactiva`), aunque la `fecha_expiracion` siga en el futuro. Una cancelación o
# pausa de Mercado Pago NO corta nada: el cobro automático deja de existir, pero el alumno
# conserva el periodo que ya pagó y la fila sigue `activo` con su `fecha_expiracion` (si después
# se re-autoriza, el webhook simplemente vuelve a confirmar `activo`).
# `vencido` NO está acá a propósito: el día de vencimiento vale completo y quien decide es la
# fecha (`sql_suscripcion_vigente` / `app.core.estados.vigente_hoy`).
ESTADOS_SUSCRIPCION_SIN_ACCESO: Final[tuple] = ("inactiva",)


# La vigencia se mide en DÍAS DE CHILE (`sql_fecha_en_chile()`): un plan vale hasta las
# 23:59:59 del último día, hora de Chile, y ese día cuenta COMPLETO (el 30/09 un plan de
# septiembre sigue VIGENTE; recién desde las 00:00 del 01/10 está vencido).
ZONA_CHILE: Final[str] = "America/Santiago"


def sql_fecha_en_chile(columna: str) -> str:
    """`(columna AT TIME ZONE 'America/Santiago')::date`: el DÍA CHILENO de un instante.

    Las columnas de fechas son `timestamptz`, así que `columna::date` NO da el día chileno: lo
    resuelve la TZ **de la sesión** de Postgres (UTC en Neon). Un plan que vence el 30/09 a las
    23:59 hora de Chile se guarda como `01/10 02:59:59+00`, y en UTC su `::date` es el 01/10: el
    plan quedaba vigente un día de más. Con el cast explícito, la MISMA fila es del 30/09 en
    cualquier sesión y con cualquier TZ del servidor.

    ⚠️ `columna` se interpola en el SQL: es una constante del código (`"s.fecha_expiracion"`,
    `"u.created_at"`), **nunca** texto de un request o de una env var.
    """
    return f"({columna} AT TIME ZONE '{ZONA_CHILE}')::date"


def sql_hoy_chile() -> str:
    """`(now() AT TIME ZONE 'America/Santiago')::date`: HOY en Chile, en SQL.

    Es el default de `sql_suscripcion_vigente()`: no depende de la TZ de la sesión ni de la del
    proceso (a las 21:00 CLT en UTC ya es mañana, y `current_date` daría el día siguiente).
    """
    return f"(now() AT TIME ZONE '{ZONA_CHILE}')::date"


def sql_suscripcion_vigente(alias: str = "s", fecha: str | None = None) -> str:
    """Predicado SQL de "suscripción vigente **en ese día (de Chile)**".

    Sin argumentos devuelve:

        s.estado NOT IN ('pendiente', 'rechazado', 'anulada')
          AND (s.fecha_inicio AT TIME ZONE 'America/Santiago')::date
              <= (now() AT TIME ZONE 'America/Santiago')::date
          AND (s.fecha_expiracion AT TIME ZONE 'America/Santiago')::date
              >= (now() AT TIME ZONE 'America/Santiago')::date

    **Por qué no `estado = 'activo'` (bug corregido el 2026-09-27):** `estado` es el estado de
    HOY, así que usarlo para mirar un mes pasado hace que el dato histórico dependa de lo que pasó
    hoy. Vencida una suscripción hoy (pasa a `vencido`), desaparecía del MRR del mes anterior y de
    la cohorte de retención de hace 30 días **aunque estuviera vigente en esa fecha**: la variación
    de MRR y el churn del correo se reescribían solos. Lo que define la vigencia en una fecha son
    las FECHAS; el estado sólo sirve para descartar lo que nunca estuvo vigente.

    **Por qué el día es el de Chile (bug corregido el 2026-09-29):** la regla es que el plan vale
    hasta las 23:59:59 del último día, hora de Chile (el 30/09 un plan de septiembre sigue
    vigente). El `::date` a secas lo resolvía la TZ de la sesión, así que entre las 20:00/21:00 y
    las 23:59 CLT —y con las filas guardadas como `01/10 02:59+00` de un plan que vence el 30/09—
    el día se corría un lugar. El cast `AT TIME ZONE` lo resuelve en el propio SQL y deja de
    depender de una env var.

    Los días se comparan inclusivos (`<=` y `>=`): una suscripción que empieza o vence el MISMO
    día cuenta como vigente ese día COMPLETO. El `fecha_inicio <=` también descarta las
    suscripciones que todavía no empiezan.

    ⚠️ `alias` y `fecha` se interpolan en el SQL: son constantes del código (`"s"`, `"s2"`,
    `"'{fin_ant}'::date"`, `":hasta"`, `sql_hoy_chile()`), **nunca** texto que venga de una env var
    o de un request. Pasar `fecha="current_date"` es correcto SOLO dentro de una sesión con
    `SET LOCAL TIME ZONE 'America/Santiago'` (es lo que hace el mantenimiento por psql).
    """
    fecha = fecha or sql_hoy_chile()
    return (f"{alias}.estado NOT IN ({lista_sql(ESTADOS_SUSCRIPCION_NUNCA_VIGENTES)})"
            f" AND {sql_fecha_en_chile(alias + '.fecha_inicio')} <= {fecha}"
            f" AND {sql_fecha_en_chile(alias + '.fecha_expiracion')} >= {fecha}")


# ── `planes.es_comercial`: ¿esta suscripción es una membresía (de cliente)? ────────────────────
# El "Pase de regreso" (beneficio de Fidelización, F2) y cualquier regalo futuro se materializan
# como una suscripción para que el alumno pueda reservar, pero NO son clientes ni ingresos: si
# contaran, inflarían el MRR, la retención (un alumno "vuelve" gratis), las cohortes, la cuenta de
# vigentes, el churn y el dataset del ML (una fila que el modelo aprendería como cliente real).
#
# Lo decide la COLUMNA `planes.es_comercial` (migración 037), NO el nombre del plan: renombrar
# "Pase de regreso" no puede cambiar una métrica, y un plan nuevo se marca al crearlo. El plan
# "Prueba" del autoservicio sigue con `es_comercial = true` a propósito: no se movió ninguna
# métrica existente.
COLUMNA_ES_COMERCIAL: Final[str] = "es_comercial"


def sql_plan_comercial(alias: str = "p") -> str:
    """Predicado SQL de "el plan de esa suscripción cuenta como MEMBRESÍA".

    Devuelve, por ejemplo:

        p.es_comercial = true

    Se combina con `sql_suscripcion_vigente()` (vigencia por FECHAS) y NO está dentro de él: son
    dos criterios distintos y quien mira el pasado sigue necesitando los dos. Las 5 vistas que lo
    usan (MRR, retención/cohortes, "vigentes", churn y el dataset del ML) lo llaman con el alias
    de SU join de `planes`.

    ⚠️ `alias` se interpola en el SQL: es una constante del código (`"p"`, `"p2"`, …), **nunca**
    texto que venga de un request o de una env var.
    """
    return f"{alias}.{COLUMNA_ES_COMERCIAL} = true"


# ── `pedidos.estado`: ¿esta venta del Bazar ya está COBRADA? ───────────────────────────────────
# El Bazar cobra por pedido: el alumno sube el comprobante y el box valida. Sólo `validado`
# (cobrado, esperando retiro) y `entregado` (cobrado y retirado) son plata cobrada; `pendiente`
# es un pedido con comprobante sin revisar y `cancelado` nunca se cobró.
#
# Antes cada pantalla decidía por su cuenta y las tres definiciones no coincidían:
#   · el BI (`daily_kpis.ingresos_bazar`) leía `transacciones_financieras` con `categoria='bazar'`
#     → como el Bazar NO inserta transacciones, el KPI quedaba SIEMPRE en 0;
#   · el Excel de Reportes contaba `estado != 'cancelado'` (o sea también los `pendiente`);
#   · el historial del alumno ya usaba esta lista.
ESTADOS_PAGO_BAZAR: Final[tuple] = ("validado", "entregado")


def lista_sql_pago_bazar() -> str:
    """`'validado', 'entregado'`: la lista pronta para un `IN (...)` en SQL crudo.

    Los valores son constantes del código (nunca texto de un request), así que interpolarlos en el
    SQL es seguro. Se lee la constante del MÓDULO en cada llamada (igual que `lista_sql()`), así que
    agregar un estado no obliga a tocar las consultas.
    """
    return lista_sql(ESTADOS_PAGO_BAZAR)


# ── `usuarios.estado`: estados que NO cuentan como cliente para el MRR ───────────────────────
# Un registro rechazado puede tener una suscripción date-vigente (p. ej. un alta que nunca se
# activó). No es un cliente: el MRR lo excluye aunque la fecha de la suscripción siga vigente.
# Es la MISMA lista que aplica `metricas_service.mrr()`; cualquier métrica que sume planes debe
# leerla de acá para no inventar una segunda definición.
ESTADOS_USUARIO_SIN_MRR: Final[tuple] = ("rechazado",)


# ── `pagos`: ¿este Pago es una CORTESIA (regalo)? ────────────────────────────────────────────
# Una cortesía es el `Pago` `aprobado` de $0 que deja "Cargar plan con cobro" cuando el admin
# carga un plan con valor 0 (migración 108): `metodo_pago` y `tipo_pago` = `cortesia` y
# `registrado_por` = el admin que la cargó. NO crea `TransaccionFinanciera` (no hay ingreso).
#
# La cortesía SIGUE apareciendo en las listas ("Pagos del día", historial del alumno), pero NO
# es un cobro: no suma a ninguna CANTIDAD (pagos del día, del mes, por día) ni convierte al
# alumno en "nuevo que pagó membresía". Los totales en plata no cambian (ya suman 0).
#
# Se exige el monto 0 ADEMÁS del medio: si una fila trae `cortesia` con plata, la plata manda
# (cuenta como cobro). Es la ÚNICA definición: la usan `pagos_del_dia`, `dashboard_admin`,
# `alumnos_nuevos` (SQL) y `carga_con_cobro` (que escribe el medio).
MEDIO_CORTESIA: Final[str] = "cortesia"


def es_pago_cortesia(monto_clp, tipo_pago=None, metodo_pago=None) -> bool:
    """Regla PURA: estos campos de `pagos` son de una cortesía (monto 0 y medio `cortesia`).

    El medio se compara normalizado (minúsculas, sin espacios), igual que
    `pagos_del_dia._clave`. Un monto ausente (`None`) se lee como 0, igual que
    `sql_pago_cortesia()`; cualquier monto distinto de 0 NO es cortesía.
    """
    try:
        monto = int(monto_clp or 0)
    except (TypeError, ValueError):
        return False
    if monto != 0:
        return False
    return (str(tipo_pago or "").strip().lower() == MEDIO_CORTESIA
            or str(metodo_pago or "").strip().lower() == MEDIO_CORTESIA)


def sql_pago_cortesia(alias: str = "pg") -> str:
    """Predicado SQL de `es_pago_cortesia()`: el `Pago` ES una cortesía.

    Espejo exacto del helper Python (monto 0 + medio `cortesia` en `tipo_pago` o
    `metodo_pago`). `COALESCE` evita que un monto `NULL` deje el `NOT (...)` en
    `NULL` y desaparezca filas que sí son cobros.

    ⚠️ `alias` se interpola en el SQL: es una constante del código (`"pg"`), **nunca**
    texto que venga de un request o de una env var.
    """
    a = alias
    return (
        f"(COALESCE({a}.monto_clp, 0) = 0"
        f" AND (LOWER(TRIM(COALESCE({a}.tipo_pago, ''))) = '{MEDIO_CORTESIA}'"
        f" OR LOWER(TRIM(COALESCE({a}.metodo_pago, ''))) = '{MEDIO_CORTESIA}'))"
    )


def sql_no_es_cortesia(alias: str = "pg") -> str:
    """Predicado SQL negado de `sql_pago_cortesia()`: el `Pago` SÍ es un cobro."""
    return f"NOT {sql_pago_cortesia(alias)}"


