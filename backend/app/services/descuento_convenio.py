"""Descuento por convenio: la aritmetica del porcentaje del alumno.

⚠️ REGLA VIGENTE (2026-12): el porcentaje de `usuarios.descuento_convenio_pct` es
**SOLO INFORMATIVO**. Se muestra en las pantallas del admin, **NO cambia el precio
de ninguna compra** (ni Mercado Pago, ni solicitud por transferencia/voucher, ni
la vitrina de planes) y NO se crea al cargar un plan con cobro (el descuento de
un cobro manual vive SOLO en su `Pago`). Antes se aplicaba a las compras; eso se
retiró a proposito (decision de negocio 2026-12, ver `services/descuento_cobro.py`).

Vigencia (se resuelve AL LEER, sin cron ni columna nueva): el porcentaje vale
mientras dure el plan EN CURSO del alumno y hasta su `fecha_expiracion` (dia de
Chile, el ultimo dia cuenta completo). Sin plan en curso, o pasada esa fecha, se
trata como NO vigente (`convenio_vigente`). Un plan en cola (fecha_inicio futura)
no define la vigencia ni la extiende.

Reglas de la aritmetica (se conservan: las usa `porcentaje_desde_precios`, que es
como se saca el % exacto de un cobro manual y del objeto uniforme de descuento):
* El porcentaje se guarda EXACTO en `usuarios.descuento_convenio_pct`
  (NUMERIC(7,4), 0..100). Por ejemplo 60.000 -> 50.000 es 16,6667 %.
* El precio final se calcula con aritmetica Decimal y redondeo HALF_UP a peso
  entero: `ROUND(precio_lista * (100 - pct) / 100)`. Asi 60.000 con 16,6667 %
  vuelve a dar exactamente 50.000.
* En pantalla el porcentaje se muestra redondeado al entero mas cercano
  (16,6667 % -> 17 %). El porcentaje exacto NO se reemplaza por el redondeado.

Los helpers son puros (sin BD) para probarlos aislados. La lectura del alumno
vive en `porcentaje_de_alumno`, que tolera un objeto sin el atributo (tests con
dobles) y valores fuera de rango.
"""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Optional

from app.utils.santiago import fecha_chile, hoy_santiago

CIEN = Decimal("100")
CUATRO_DECIMALES = Decimal("0.0001")


class DescuentoConvenioInvalido(ValueError):
    """El porcentaje o el monto cobrado no sirven para este convenio."""


def _decimal(valor) -> Optional[Decimal]:
    if valor is None or isinstance(valor, bool):
        return None
    try:
        numero = valor if isinstance(valor, Decimal) else Decimal(str(valor))
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not numero.is_finite():
        return None
    return numero


def porcentaje_valido(pct) -> bool:
    """True si `pct` es un numero en el rango 0..100 (incluye 0)."""
    numero = _decimal(pct)
    return numero is not None and Decimal("0") <= numero <= CIEN


def normalizar_porcentaje(pct) -> Decimal:
    """Normaliza un porcentaje de convenio al NUMERIC(7,4) exacto (0..100)."""
    if not porcentaje_valido(pct):
        raise DescuentoConvenioInvalido(
            "El porcentaje de convenio debe estar entre 0 y 100.")
    return _decimal(pct).quantize(CUATRO_DECIMALES, rounding=ROUND_HALF_UP)


def porcentaje_de_alumno(alumno) -> Optional[Decimal]:
    """Porcentaje GUARDADO en el alumno (Decimal 0..100) o `None` si no tiene.

    Un 0 o NULL significa "sin descuento": se devuelve `None`. OJO: esto NO mira
    la vigencia — para el porcentaje informativo que se muestra usar
    `convenio_vigente`.
    """
    valor = getattr(alumno, "descuento_convenio_pct", None)
    if valor is None:
        return None
    numero = _decimal(valor)
    if numero is None or numero <= 0 or numero > CIEN:
        return None
    return numero


def convenio_vigente(alumno, fecha_expiracion, hoy: Optional[date] = None) -> Optional[Decimal]:
    """Porcentaje INFORMATIVO del alumno SI sigue vigente hoy, o `None`.

    Regla (2026-12): vale mientras dure el plan EN CURSO y hasta su
    `fecha_expiracion` inclusive (dia de Chile; el ultimo dia cuenta completo,
    mismo criterio que `vigente_el_dia`). Sin plan en curso (`fecha_expiracion`
    None) o con la fecha ya pasada, NO esta vigente. Un plan en cola no cuenta:
    `fecha_expiracion` tiene que ser la del plan en curso
    (`plan_vencimiento.suscripcion_en_curso` / `vencimiento_en_curso_lote`).

    Es SOLO INFORMATIVO: este porcentaje no cambia el precio de ninguna compra.
    """
    porcentaje = porcentaje_de_alumno(alumno)
    if porcentaje is None or fecha_expiracion is None:
        return None
    hoy = hoy or hoy_santiago()
    if isinstance(fecha_expiracion, datetime):
        dia = fecha_chile(fecha_expiracion)
    elif isinstance(fecha_expiracion, date):
        dia = fecha_expiracion
    else:
        return None
    if dia is None or dia < hoy:
        return None
    return porcentaje


def porcentaje_desde_precios(precio_lista_clp, valor_cobrado_clp) -> Decimal:
    """Porcentaje exacto (4 decimales) que lleva de la lista al valor cobrado.

    `(lista - cobrado) / lista * 100`, cuantizado a 4 decimales con HALF_UP.
    Rechaza valores negativos o cobrados mayores que la lista.
    """
    lista = _decimal(precio_lista_clp)
    cobrado = _decimal(valor_cobrado_clp)
    if lista is None or cobrado is None:
        raise DescuentoConvenioInvalido("Los montos deben ser numericos.")
    if lista <= 0:
        raise DescuentoConvenioInvalido(
            "El plan no tiene un precio de lista valido para calcular un descuento.")
    if cobrado < 0:
        raise DescuentoConvenioInvalido("El valor cobrado no puede ser negativo.")
    if cobrado > lista:
        raise DescuentoConvenioInvalido(
            "El valor cobrado no puede superar el precio de lista del plan.")
    pct = (lista - cobrado) / lista * CIEN
    return pct.quantize(CUATRO_DECIMALES, rounding=ROUND_HALF_UP)


def porcentaje_mostrado(pct) -> int:
    """Porcentaje redondeado al entero para mostrar en pantalla (17, 0, ...)."""
    numero = _decimal(pct)
    if numero is None:
        return 0
    return int(numero.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def precio_con_descuento(precio_lista_clp, pct) -> int:
    """Precio final entero CLP con el porcentaje aplicado (aritmetica historica).

    ⚠️ Ya NO se usa para cobrar: el convenio es SOLO INFORMATIVO (2026-12). Se
    conserva porque es la formula documentada de la que sale `porcentaje_desde_precios`
    (el redondeo HALF_UP a peso entero) y porque la fijan los unitarios.

    `ROUND(precio_lista * (100 - pct) / 100)` con HALF_UP. Sin porcentaje (None
    o 0) devuelve el precio de lista tal cual. Nunca devuelve negativo.
    """
    lista = _decimal(precio_lista_clp)
    if lista is None or lista < 0:
        raise DescuentoConvenioInvalido("El precio de lista debe ser un numero >= 0.")
    numero_pct = _decimal(pct)
    if numero_pct is None or numero_pct <= 0:
        return int(lista)
    if numero_pct > CIEN:
        raise DescuentoConvenioInvalido("El porcentaje de convenio no puede superar 100.")
    final = (lista * (CIEN - numero_pct) / CIEN).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP)
    return max(0, int(final))


def desglose_convenio(precio_lista_clp, pct) -> dict:
    """Desglose con la MISMA forma que el de beneficios/referidos.

    Devuelve `precio_lista_clp`, `descuento_pct` (el exacto, 4 decimales),
    `descuento_pct_mostrado`, `descuento_clp` y `precio_final_clp`.
    """
    lista = int(precio_lista_clp)
    exacto = _decimal(pct) or Decimal("0")
    final = precio_con_descuento(lista, exacto)
    return {
        "precio_lista_clp": lista,
        "descuento_pct": float(exacto),
        "descuento_pct_mostrado": porcentaje_mostrado(exacto),
        "descuento_clp": lista - final,
        "precio_final_clp": final,
    }
