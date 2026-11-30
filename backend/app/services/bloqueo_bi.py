"""Bloqueo temporal de Inteligencia de Negocio (6 meses desde la primera activación).

POR QUÉ EXISTE
--------------
El box viene de BoxMagic: los modelos (churn, forecast, estacionalidad, cohortes)
necesitan ~6 meses de datos reales para no publicar ruido. La pestaña BI se
bloquea hasta 6 meses después de la PRIMERA activación de un alumno del padrón
(link `POST /api/v1/migracion-boxmagic/activacion/completar`).

QUÉ NO BLOQUEA
--------------
`/kpis/diario`, `/kpis/mensual`, `/kpis/churn` y el resto de las pantallas siguen
igual: sólo los endpoints exclusivos del BI consultan este estado.

CÓMO SE GUARDA
--------------
`configuracion_negocio.bi_primera_activacion_en` (una fila por tenant) se escribe
UNA sola vez (idempotente: `UPDATE ... WHERE ... IS NULL`). El desbloqueo NO se
persiste: se calcula al leer sumando 6 meses de calendario y se muestra en
America/Santiago. Sin fecha = "todavía no se activó ningún alumno".
"""
from __future__ import annotations

from calendar import monthrange
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.models.configuracion import ConfiguracionNegocio

# ── Configuración del bloqueo ────────────────────────────────────────────────
MESES_BLOQUEO_BI = 6
ZONA_CHILE = ZoneInfo("America/Santiago")
MOTIVO_SIN_ACTIVACIONES = "sin_activaciones"
MOTIVO_VENTANA_MINIMA = "ventana_minima_datos"


class BloqueoBIError(Exception):
    """Inteligencia de Negocio todavía bloqueada.

    `main.py` la traduce a **423 Locked** con el cuerpo que pide el frontend
    (`detail`, `desbloquea_en`, `motivo`).
    """

    status_code = 423

    def __init__(self, estado: dict):
        self.estado = dict(estado or {})
        self.mensaje = _mensaje_bloqueo(self.estado)
        super().__init__(self.mensaje)

    def payload(self) -> dict:
        """Cuerpo JSON del 423 (las tres claves acordadas, sin datos extra)."""
        return {
            "detail": self.mensaje,
            "desbloquea_en": self.estado.get("desbloquea_en"),
            "motivo": self.estado.get("motivo"),
        }


def _aware(momento: datetime | None) -> datetime | None:
    """Instante tz-aware; los `timestamptz` leídos sin zona se asumen UTC."""
    if momento is None:
        return None
    if momento.tzinfo is None:
        return momento.replace(tzinfo=UTC)
    return momento


def _iso_fecha(momento: datetime | None) -> str | None:
    """Fecha ISO (`YYYY-MM-DD`) en la zona del momento; None si no hay valor."""
    return momento.date().isoformat() if momento is not None else None


def sumar_meses(momento: datetime, meses: int) -> datetime:
    """Suma meses de CALENDARIO sin desbordar meses cortos.

    31-ago + 6 = 28-feb (29 en año bisiesto); 31-ene + 1 = 28-feb; 31-mar + 1 =
    30-abr. Mismo criterio que `relativedelta` de dateutil, sin agregar la
    dependencia: se recorta el día al último del mes destino.
    """
    total = momento.month - 1 + int(meses)
    anio = momento.year + total // 12
    mes = total % 12 + 1
    dia = min(momento.day, monthrange(anio, mes)[1])
    return momento.replace(year=anio, month=mes, day=dia)


def calcular_desbloqueo(primera_activacion: datetime | None) -> datetime | None:
    """Desbloqueo = primera activación + 6 meses, expresado en America/Santiago."""
    fecha = _aware(primera_activacion)
    if fecha is None:
        return None
    return sumar_meses(fecha, MESES_BLOQUEO_BI).astimezone(ZONA_CHILE)


def estado_bi(primera_activacion: datetime | None,
              ahora: datetime | None = None) -> dict:
    """Estado del bloqueo, sin tocar la base (puro, `ahora` inyectable).

    - Sin fecha            -> bloqueada, motivo `sin_activaciones`, sin fecha.
    - Antes del desbloqueo -> bloqueada, motivo `ventana_minima_datos`.
    - Después              -> desbloqueada (`motivo` None).
    """
    actual = _aware(ahora) or datetime.now(UTC)
    primera = _aware(primera_activacion)
    desbloqueo = calcular_desbloqueo(primera)
    if primera is None:
        return {
            "bloqueada": True,
            "desbloquea_en": None,
            "motivo": MOTIVO_SIN_ACTIVACIONES,
            "bi_primera_activacion_en": None,
        }
    bloqueada = actual < desbloqueo
    return {
        "bloqueada": bloqueada,
        "desbloquea_en": _iso_fecha(desbloqueo),
        "motivo": MOTIVO_VENTANA_MINIMA if bloqueada else None,
        "bi_primera_activacion_en": _iso_fecha(primera),
    }


def _mensaje_bloqueo(estado: dict) -> str:
    """Mensaje único para el 423 y para el panel del frontend."""
    if estado.get("motivo") == MOTIVO_SIN_ACTIVACIONES:
        return ("Inteligencia de negocio se habilita cuando se active el primer "
                "alumno: necesita 6 meses de datos desde esa activación.")
    return (f"Inteligencia de negocio se habilita el {estado.get('desbloquea_en')}: "
            "necesita 6 meses de datos desde la primera activación.")


# ── Acceso a la configuración del tenant ────────────────────────────────────
def marcar_primera_activacion(db: Session, tenant_id: int,
                              ahora: datetime | None = None) -> None:
    """Fija la primera activación del box UNA sola vez (idempotente).

    `UPDATE ... WHERE bi_primera_activacion_en IS NULL`: si ya hay fecha no se
    pisa (una segunda activación no reinicia el contador). NO hace commit: corre
    dentro de la transacción del alta, que confirma (o revierte) todo junto.
    Si el box todavía no tiene fila de configuración, se crea vacía como hace el
    resto de la configuración.
    """
    momento = _aware(ahora) or datetime.now(UTC)
    fila = (
        db.query(ConfiguracionNegocio.id)
        .filter(ConfiguracionNegocio.tenant_id == tenant_id)
        .first()
    )
    if fila is None:
        db.add(ConfiguracionNegocio(tenant_id=tenant_id,
                                    bi_primera_activacion_en=momento))
        db.flush()
        return
    db.execute(
        update(ConfiguracionNegocio)
        .where(
            ConfiguracionNegocio.tenant_id == tenant_id,
            ConfiguracionNegocio.bi_primera_activacion_en.is_(None),
        )
        .values(bi_primera_activacion_en=momento)
    )
    db.flush()


def obtener_primera_activacion(db: Session,
                               tenant_id: int) -> datetime | None:
    """Fecha guardada de la primera activación del tenant (None si no hay)."""
    fila = (
        db.query(ConfiguracionNegocio.bi_primera_activacion_en)
        .filter(ConfiguracionNegocio.tenant_id == tenant_id)
        .first()
    )
    return None if fila is None else fila[0]


def estado_bi_tenant(db: Session, tenant_id: int,
                     ahora: datetime | None = None) -> dict:
    """Estado del bloqueo para el tenant (lo usan el 423 y `/kpis/estado-bi`)."""
    return estado_bi(obtener_primera_activacion(db, tenant_id), ahora)
