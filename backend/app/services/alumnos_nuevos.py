"""Definición ÚNICA de "alumno nuevo" y "alumno migrado" (decisión 4).

  * **Nuevo** = alumno creado en el período que pagó una primera membresía o
    matrícula en el período (transacción real de membresia/matricula o pago
    aprobado de membresía que NO sea cortesía), o que se inscribió sólo en el
    plan Prueba. Una cortesía (Pago de $0 con medio `cortesia`) no es un pago.
  * **Migrado** = el resto de las fichas de alumno creadas en el período.

NO se usa la coincidencia de correo con `candidatos_boxmagic`. Se excluyen las
cuentas `es_prueba=true` y los roles que no son `alumno`.
"""
from datetime import date
from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.estados import dia_chile, sql_es_plan_prueba
from app.models.usuario import RolUsuario, Usuario
from app.services.metricas_service import sql_transaccion_real
from shared.estados import sql_fecha_en_chile, sql_no_es_cortesia

ORIGENES_NUEVO_KPI = ("referido", "instagram", "facebook", "directo")

ORIGEN_MIGRACION = "migracion"
# El plan de prueba gratuito se nombra con `app.core.estados.sql_es_plan_prueba()`
# (la ÚNICA definición: igualdad normalizada `LOWER(TRIM(nombre)) = 'prueba'`).


def _sql_es_migrado(alias_u: str = "u") -> str:
    """Predicado SQL: la ficha es un traspaso del sistema viejo (BoxMagic)."""
    return f"{alias_u}.origen_adquisicion = '{ORIGEN_MIGRACION}'"


def _sql_no_migrado(alias_u: str = "u") -> str:
    """Predicado SQL: ficha que NO viene de migración (NULL = alta histórica)."""
    return (
        f"({alias_u}.origen_adquisicion IS NULL"
        f" OR {alias_u}.origen_adquisicion <> '{ORIGEN_MIGRACION}')"
    )


def _sql_pago_nuevo(alias_u: str = "u") -> str:
    """Predicado SQL: la rama de PAGO de `_sql_es_nuevo` (el alumno pagó).

    Es UNA de las dos ramas que hacen NUEVO a un alumno:
      * transacción `ingreso` de membresía/matrícula del período ligada a su
        suscripción o a su solicitud de plan (`sql_transaccion_real`: no vale una
        carga sin cobro ni una cuenta de prueba), o
      * pago de membresía APROBADO del período que NO sea una cortesía
        (`sql_no_es_cortesia`: el Pago de $0 con medio `cortesia` no es plata).

    La otra rama (solo "tiene plan Prueba") vive en `_sql_es_nuevo`. El subtítulo
    de "Nuevos del mes" cuenta `pagaron` con este predicado y `enPrueba` con
    `_sql_es_nuevo AND NOT` este; los dos suman el total de NUEVOS.
    """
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
        f"     AND {sql_no_es_cortesia('pg')}"
        f"     AND {sql_fecha_en_chile('COALESCE(pg.pagado_en, pg.created_at)')}"
        f"         >= :desde"
        f"     AND {sql_fecha_en_chile('COALESCE(pg.pagado_en, pg.created_at)')}"
        f"         < :hasta"
        f" )"
        f")"
    )  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros


def _sql_es_nuevo(alias_u: str = "u") -> str:
    """Predicado SQL: alumno NUEVO (no migrado) de la definición de negocio.

    NUEVO = ficha creada en el período, con `origen_adquisicion != 'migracion'`
    (NULL cuenta como no migrado), que pagó membresía/matrícula en el período
    (`_sql_pago_nuevo`) o se inscribió en el plan Prueba.
    """
    u = alias_u
    return (
        f"({_sql_no_migrado(u)}"
        f" AND ("
        f" {_sql_pago_nuevo(u)}"
        f" OR EXISTS ("
        f"   SELECT 1 FROM suscripciones sp"
        f"   JOIN planes pl ON pl.id = sp.plan_id AND pl.tenant_id = sp.tenant_id"
        f"   WHERE sp.tenant_id = {u}.tenant_id AND sp.usuario_id = {u}.id"
        f"     AND {sql_es_plan_prueba('pl')}"
        f" )"
        f"))"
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
                           desde: date, hasta: date,
                           origen: Optional[str] = None) -> dict:
    """`{nuevos, migrados, total, total_creados, pagaron, en_prueba}` del rango.

    * `nuevos`: creados en el rango, NO migrados, que pagaron membresía/matrícula
      en el rango o entraron al plan Prueba.
    * `migrados`: creados en el rango con `origen_adquisicion='migracion'`
      (paguen o no; un migrado que paga sigue siendo migrado, nunca nuevo).
    * `total_creados`: todas las fichas de alumno real creadas en el rango
      (incluye los no migrados que no pagaron ni entraron a Prueba).
    `total` se conserva como alias histórico de `total_creados`.

    Subtítulo de "Nuevos del mes" (`pagaron` / `en_prueba`), SIEMPRE sobre el
    mismo conjunto de NUEVOS y SIN cambiar la regla:
      * `pagaron`: nuevos que cumplen la rama de PAGO de `_sql_es_nuevo`
        (`_sql_pago_nuevo`: transacción de membresía/matrícula ligada a su
        suscripción o solicitud, o pago de membresía aprobado del rango que no
        sea cortesía).
      * `en_prueba`: el resto de los nuevos (solo la rama "tiene plan Prueba").
    `pagaron + en_prueba == nuevos`, así el subtítulo cuadra con la cifra.
    `origen` (opcional) filtra TODO el resumen a uno de los 4 orígenes del KPI:
    el desglose de alumnos lo reenvía para que el subtítulo siga sumando su
    `total_cuadre` cuando se mira un origen puntual.
    """
    filtro_origen = ""
    params = {"tid": tenant_id, "desde": desde, "hasta": hasta}
    if origen:
        filtro_origen = " AND u.origen_adquisicion = :origen"
        params["origen"] = origen
    fila = db.execute(text(f"""
        SELECT COUNT(*) AS total_creados,
               COUNT(*) FILTER (WHERE {_sql_es_migrado("u")}) AS migrados,
               COUNT(*) FILTER (WHERE {_sql_es_nuevo("u")}) AS nuevos,
               COUNT(*) FILTER (WHERE {_sql_es_nuevo("u")}
                                  AND {_sql_pago_nuevo("u")}) AS pagaron,
               COUNT(*) FILTER (WHERE {_sql_es_nuevo("u")}
                                  AND NOT {_sql_pago_nuevo("u")}) AS en_prueba
        FROM usuarios u
        WHERE {_base_creados("u")}{filtro_origen}
    """), params).first()  # nosec B608
    total = int(fila[0] or 0) if fila else 0
    migrados = int(fila[1] or 0) if fila else 0
    nuevos = int(fila[2] or 0) if fila else 0
    pagaron = int(fila[3] or 0) if fila and len(fila) > 3 else 0
    en_prueba = int(fila[4] or 0) if fila and len(fila) > 4 else 0
    return {"nuevos": nuevos, "migrados": migrados, "total": total,
            "total_creados": total, "pagaron": pagaron, "en_prueba": en_prueba}


def contar_alumnos_nuevos(db: Session, tenant_id: int,
                          desde: date, hasta: date,
                          excluir_migracion: bool = False) -> int:
    """Cantidad de alumnos NUEVOS (no migrados) de la definición de negocio."""
    return resumen_alumnos_nuevos(db, tenant_id, desde, hasta)["nuevos"]


def contar_alumnos_migrados(db: Session, tenant_id: int,
                            desde: date, hasta: date) -> int:
    """Cantidad de MIGRADOS: creados en el rango con origen migración."""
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
