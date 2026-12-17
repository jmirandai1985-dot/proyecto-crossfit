"""Descuento por convenio: UNA sola aritmetica para cobrar y para mostrar.

Reglas
------
* El porcentaje se guarda EXACTO en `usuarios.descuento_convenio_pct`
  (NUMERIC(7,4), 0..100). Por ejemplo 60.000 -> 50.000 es 16,6667 %.
* El precio final se calcula con aritmetica Decimal y redondeo HALF_UP a peso
  entero: `ROUND(precio_lista * (100 - pct) / 100)`. Asi 60.000 con 16,6667 %
  vuelve a dar exactamente 50.000.
* En pantalla el porcentaje se muestra redondeado al entero mas cercano
  (16,6667 % -> 17 %). El porcentaje exacto NO se reemplaza por el redondeado:
  guardar 17 volveria a dejar el precio en 49.800 en vez de 50.000.

Los helpers son puros (sin BD) para probarlos aislados. La lectura del alumno
vive en `porcentaje_de_alumno`, que tolera un objeto sin el atributo (tests con
dobles) y valores fuera de rango.
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Optional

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
    """Porcentaje de convenio del alumno (Decimal 0..100) o `None` si no tiene.

    Un 0 o NULL significa "sin descuento": se devuelve `None` para que el resto
    del codigo use el camino de siempre (precio de lista).
    """
    valor = getattr(alumno, "descuento_convenio_pct", None)
    if valor is None:
        return None
    numero = _decimal(valor)
    if numero is None or numero <= 0 or numero > CIEN:
        return None
    return numero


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
    """Precio final entero CLP con el porcentaje de convenio aplicado.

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
