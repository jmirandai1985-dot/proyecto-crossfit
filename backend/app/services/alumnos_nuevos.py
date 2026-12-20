"""Definición ÚNICA de "alumno nuevo" y "alumno migrado" (decisión 4).

  * **Nuevo** = alumno creado en el período que pagó una primera membresía o
    matrícula en el período (transacción real de membresia/matricula o pago
    aprobado de membresía), o que se inscribió sólo en el plan Prueba.
  * **Migrado** = el resto de las fichas de alumno creadas en el período.

NO se usa la coincidencia de correo con `candidatos_boxmagic`. Se excluyen las
cuentas `es_prueba=true` y los roles que no son `alumno`.
"""
from datetime import date
from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.estados import dia_chile
from app.models.usuario import RolUsuario, Usuario
from app.services.metricas_service import sql_transaccion_real
from shared.estados import sql_fecha_en_chile

ORIGENES_NUEVO_KPI = ("referido", "instagram", "facebook", "directo")

_PLAN_PRUEBA = "prueba"


def _sql_es_nuevo(alias_u: str = "u") -> str:
    """Predicado SQL: alumno creado que cumple la definición de NUEVO."""
    u = alias_u
    return (
        f"("
        f" EXISTS ("
        f"   SELECT 1 FROM transacciones_financieras tx"
        f"   LEFT JOIN suscripciones sx"
        f"     ON tx.referencia_tipo = 'suscripcion'"
        f"    AND sx.id = tx.referencia_id AND sx.tenant_id = tx.tenant_id"
        f"   LEFT JOIN solicitudes_planes spx"
        f"     ON tx.referencia_tipo = 'solicitud_plan'"
        f"    AND spx.id = tx.referencia_id AND spx.tenant_id = tx.tenant_id"
        f"   WHERE tx.tenant_id = {u}.tenant_id"
        f"     AND tx.tipo = 'ingreso'"
        f"     AND tx.categoria IN ('membresia', 'matricula')"
        f"     AND tx.fecha >= :desde AND tx.fecha < :hasta"
        f"     AND COALESCE(sx.usuario_id, spx.alumno_id) = {u}.id"
        f"     AND {sql_transaccion_real('tx')}"
        f" )"
        f" OR EXISTS ("
        f"   SELECT 1 FROM pagos pg"
        f"   WHERE pg.tenant_id = {u}.tenant_id AND pg.usuario_id = {u}.id"
        f"     AND pg.concepto = 'membresia' AND pg.estado = 'aprobado'"
        f"     AND {sql_fecha_en_chile('COALESCE(pg.pagado_en, pg.created_at)')}"
        f"         >= :desde"
        f"     AND {sql_fecha_en_chile('COALESCE(pg.pagado_en, pg.created_at)')}"
        f"         < :hasta"
        f" )"
        f" OR EXISTS ("
        f"   SELECT 1 FROM suscripciones sp"
        f"   JOIN planes pl ON pl.id = sp.plan_id AND pl.tenant_id = sp.tenant_id"
        f"   WHERE sp.tenant_id = {u}.tenant_id AND sp.usuario_id = {u}.id"
        f"     AND LOWER(TRIM(pl.nombre)) = '{_PLAN_PRUEBA}'"
        f" )"
        f")"
    )  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros


def _base_creados(alias_u: str = "u") -> str:
    """Filtro común: alumno real creado en `[desde, hasta)` (día chileno)."""
    u = alias_u
    return (
        f"{u}.tenant_id = :tid"
        f" AND {u}.rol = 'alumno'"
        f" AND NOT {u}.es_prueba"
        f" AND {sql_fecha_en_chile(u + '.created_at')} >= :desde"
        f" AND {sql_fecha_en_chile(u + '.created_at')} < :hasta"
    )  # nosec B608


def resumen_alumnos_nuevos(db: Session, tenant_id: int,
                           desde: date, hasta: date) -> dict:
    """`{nuevos, migrados, total}` de las fichas creadas en `[desde, hasta)`."""
    fila = db.execute(text(f"""
        SELECT COUNT(*) AS total,
               COUNT(*) FILTER (WHERE {_sql_es_nuevo("u")}) AS nuevos
        FROM usuarios u
        WHERE {_base_creados("u")}
    """), {"tid": tenant_id, "desde": desde, "hasta": hasta}).first()  # nosec B608
    total = int(fila[0] or 0) if fila else 0
    nuevos = int(fila[1] or 0) if fila else 0
    return {"nuevos": nuevos, "migrados": max(0, total - nuevos), "total": total}


def contar_alumnos_nuevos(db: Session, tenant_id: int,
                          desde: date, hasta: date,
                          excluir_migracion: bool = False) -> int:
    """Cantidad de alumnos NUEVOS de la decisión 4 en `[desde, hasta)`."""
    return resumen_alumnos_nuevos(db, tenant_id, desde, hasta)["nuevos"]


def contar_alumnos_migrados(db: Session, tenant_id: int,
                            desde: date, hasta: date) -> int:
    """Cantidad de MIGRADOS: resto de los creados en el período."""
    return resumen_alumnos_nuevos(db, tenant_id, desde, hasta)["migrados"]


def contar_por_origen(db: Session, tenant_id: int,
                      desde: date, hasta: date) -> dict:
    """Alumnos NUEVOS por los 4 orígenes del KPI (0 si no hay)."""
    filas = db.execute(text(f"""
        SELECT u.origen_adquisicion, COUNT(*)
        FROM usuarios u
        WHERE {_base_creados("u")}
          AND u.origen_adquisicion IN ('referido', 'instagram', 'facebook', 'directo')
          AND {_sql_es_nuevo("u")}
        GROUP BY u.origen_adquisicion
    """), {"tid": tenant_id, "desde": desde, "hasta": hasta}).all()  # nosec B608
    conteo = {clave: 0 for clave in ORIGENES_NUEVO_KPI}
    for origen, cantidad in filas:
        if origen in conteo:
            conteo[origen] = int(cantidad)
    return conteo


def listar_alumnos_nuevos(db: Session, tenant_id: int, desde: date, hasta: date,
                          origen: Optional[str] = None,
                          excluir_migracion: bool = False,
                          incluir_migrados: bool = False) -> list[dict]:
    """Filas de alumnos NUEVOS (o todas si `incluir_migrados=True`)."""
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
    if not incluir_migrados:
        query = query.filter(
            text(_sql_es_nuevo("usuarios")).bindparams(desde=desde, hasta=hasta))
    filas = query.order_by(Usuario.created_at.desc(), Usuario.id.desc()).all()
    return [{
        "id": _id,
        "nombre": nombre,
        "fecha": created_at.isoformat() if created_at else None,
        "origen": origen_adq,
        "canal": canal,
        "campana": campana,
    } for nombre, created_at, origen_adq, canal, campana, _id in filas]
