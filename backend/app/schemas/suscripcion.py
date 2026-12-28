"""
Esquemas Pydantic de la suscripción (lo que la ficha del alumno muestra de cada plan).
"""
from datetime import date
from typing import Optional

from pydantic import BaseModel, Field


class OrigenSuscripcionOut(BaseModel):
    """Cómo se cargó un plan: quién, cuándo, cuánto, con qué medio y de dónde.

    Todas las claves son OPCIONALES a propósito: se SUMAN a lo que ya devuelven
    `GET /suscripciones` y la sección Membresías del historial, así que ningún
    cliente existente se rompe si no las lee. `None` = sin dato (la ficha pinta
    "Sin dato" / "No aplica"; acá nunca se inventa un valor).

    Los códigos (`origen`, `medio_pago`) viajan sin traducir: las etiquetas
    visibles ("Carga manual", "Tarjeta (Mercado Pago)"…) viven en el helper puro
    del frontend (`frontend/src/utils/fichaPlanes.js`), una sola definición.
    """

    cargado_por_nombre: Optional[str] = Field(
        default=None,
        description=(
            "Nombre del administrador que cargó el plan; 'Pago en la app' cuando "
            "lo pagó el alumno por Mercado Pago; None si no hay dato."),
    )
    cargado_en: Optional[date] = Field(
        default=None,
        description="Fecha de creación de la suscripción, en hora de Chile.",
    )
    monto_clp: Optional[int] = Field(
        default=None,
        description=(
            "Monto realmente cobrado del Pago aprobado (0 en una cortesía). "
            "None = no hay cobro registrado."),
    )
    medio_pago: Optional[str] = Field(
        default=None,
        description=(
            "Código del medio: transferencia | tarjeta | efectivo | otro | "
            "mercadopago | cortesia. None = sin medio (plan sin cobro)."),
    )
    origen: Optional[str] = Field(
        default=None,
        description=(
            "Código del origen: pago_app | carga_manual | cortesia | "
            "traspaso_boxmagic | carga_sin_cobro | plan_extendido | sin_dato."),
    )
    en_cola: bool = Field(
        default=False,
        description="True si el plan todavía no parte (fecha_inicio futura, día de Chile).",
    )
