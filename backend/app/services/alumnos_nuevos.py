"""Definición ÚNICA de "alumno nuevo" para KPIs (Diario/Mensual/mes-en-curso) y
el Dashboard (Fase 2a de AUDITORIA_KPIS_DESGLOSE §11).

Antes había tres definiciones distintas:
  * KPI Diario (`kpis_populate`): rol alumno, NO `es_prueba`, día chileno de
    `created_at` == día. Incluye TODOS los orígenes (migración incluida).
  * "Alumnos nuevos por origen" (kpis): 4 orígenes, pero SIN excluir `es_prueba`.
  * Dashboard `/admin/alumnos-nuevos`: bordes de mes en `created_at`, SIN excluir
    `es_prueba`.

Acá quedan UNA sola: rol `alumno`, `es_prueba = false`, día chileno de
`created_at` en `[desde, hasta)` (desde inclusivo, hasta exclusivo). El "alumno
nuevo" TOTAL incluye todos los orígenes; las tarjetas POR ORIGEN sólo cuentan
`ORIGENES_NUEVO_KPI` (migración NO cuenta: son traspasos del sistema viejo).

Privacidad: `listar_alumnos_nuevos` expone SOLO nombre, fecha de registro, origen,
canal y campaña — nunca correo, teléfono ni RUT.
"""
from datetime import date
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.estados import dia_chile
from app.models.usuario import RolUsuario, Usuario

# Orígenes que SÍ cuentan como "alumno nuevo" en los KPIs. 'migracion' NO cuenta.
ORIGENES_NUEVO_KPI = ("referido", "instagram", "facebook", "directo")


def _filtro_nuevos(db: Session, tenant_id: int, desde: date, hasta: date):
    """Query base de "alumno nuevo" en `[desde, hasta)` (días de Chile)."""
    return db.query(Usuario).filter(
        Usuario.tenant_id == tenant_id,
        Usuario.rol == RolUsuario.alumno,
        Usuario.es_prueba.is_(False),
        dia_chile(Usuario.created_at) >= desde,
        dia_chile(Usuario.created_at) < hasta,
    )


def contar_alumnos_nuevos(db: Session, tenant_id: int,
                          desde: date, hasta: date) -> int:
    """Cantidad de alumnos NUEVOS en `[desde, hasta)`. Incluye migración."""
    return int(_filtro_nuevos(db, tenant_id, desde, hasta)
               .with_entities(func.count(Usuario.id)).scalar() or 0)


def contar_por_origen(db: Session, tenant_id: int,
                      desde: date, hasta: date) -> dict:
    """Alumnos nuevos por los 4 orígenes del KPI (0 si no hay). Excluye migración
    y cuentas `es_prueba`. Devuelve SIEMPRE las cuatro claves."""
    filas = (
        _filtro_nuevos(db, tenant_id, desde, hasta)
        .with_entities(Usuario.origen_adquisicion, func.count(Usuario.id))
        .filter(Usuario.origen_adquisicion.in_(ORIGENES_NUEVO_KPI))
        .group_by(Usuario.origen_adquisicion)
        .all()
    )
    conteo = {clave: 0 for clave in ORIGENES_NUEVO_KPI}
    for origen, cantidad in filas:
        if origen in conteo:
            conteo[origen] = int(cantidad)
    return conteo


def listar_alumnos_nuevos(db: Session, tenant_id: int, desde: date, hasta: date,
                          origen: Optional[str] = None) -> list[dict]:
    """Filas de alumnos nuevos (nombre, fecha, origen, canal, campaña).

    Sin `origen` lista TODOS (migración incluida); con `origen` filtra a ese
    origen. Nunca expone correo, teléfono ni RUT."""
    query = db.query(
        Usuario.nombre, Usuario.created_at, Usuario.origen_adquisicion,
        Usuario.canal_entrada, Usuario.campana, Usuario.id,
    ).filter(
        Usuario.tenant_id == tenant_id,
        Usuario.rol == RolUsuario.alumno,
        Usuario.es_prueba.is_(False),
        dia_chile(Usuario.created_at) >= desde,
        dia_chile(Usuario.created_at) < hasta,
    )
    if origen:
        query = query.filter(Usuario.origen_adquisicion == origen)
    filas = query.order_by(Usuario.created_at.desc(), Usuario.id.desc()).all()
    return [{
        "nombre": nombre,
        "fecha": created_at.isoformat() if created_at else None,
        "origen": origen_adq,
        "canal": canal,
        "campana": campana,
    } for nombre, created_at, origen_adq, canal, campana, _id in filas]
