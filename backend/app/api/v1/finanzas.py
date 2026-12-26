"""
Router de endpoints para transacciones financieras.
"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from sqlalchemy import text as sql_text
from datetime import date, datetime, timezone, timedelta
from pydantic import BaseModel, Field
from typing import Optional

from app.db.database import get_db
from app.models.transaccion_financiera import TransaccionFinanciera
from app.core.dependencies import get_current_admin
from app.utils.caja import resumir_dia          # el CÁLCULO (puro, testeable aislado)
from app.utils.santiago import hoy_santiago      # HOY en Chile (el proceso corre en UTC)
# Del cobro de una transacción a su medio de pago y "cargado por" (vínculo y etiquetas
# reutilizados de "Pagos del día" y del historial del alumno, una sola definición).
from app.services.cobros_transacciones import (
    cobro_de_fila,
    cobros_de_transacciones,
)
# Auditoría 1.1: un choque de UNIQUE/FK/CHECK es un 400/409 del cliente, no un 500.
from app.utils.db_commit import commit_o_4xx

router = APIRouter()


class TransaccionCreate(BaseModel):
    tipo: str = Field(..., pattern="^(ingreso|egreso)$")
    categoria: str = Field(..., min_length=1, max_length=50)
    monto: float = Field(..., gt=0)
    descripcion: Optional[str] = None
    fecha: date
    tenant_id: int = Field(..., gt=0)
    referencia_tipo: Optional[str] = None
    referencia_id: Optional[int] = None


@router.post("/transaccion")
def crear_transaccion(
    data: TransaccionCreate,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Registra un ingreso o egreso manual. Solo admin (tenant del token)."""
    # 🔒 SEGURIDAD: tenant_id SIEMPRE del token JWT (el body se ignora).
    data.tenant_id = current_user["tenant_id"]
    tx = TransaccionFinanciera(
        tenant_id=data.tenant_id,
        tipo=data.tipo,
        categoria=data.categoria,
        monto=data.monto,
        descripcion=data.descripcion,
        referencia_tipo=data.referencia_tipo,
        referencia_id=data.referencia_id,
        fecha=data.fecha,
    )
    db.add(tx)
    commit_o_4xx(
        db,
        "No se pudo registrar la transacción: revisa el tipo, el monto y la fecha.",
        contexto="crear_transaccion",
    )
    db.refresh(tx)
    return {"ok": True, "id": tx.id}


@router.get("/transacciones")
def listar_transacciones(
    tenant_id: Optional[int] = Query(None),
    mes: Optional[int] = None,
    anio: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Lista todas las transacciones financieras del mes. Solo admin (tenant del token).

    Es la fuente del "Detalle de Movimientos" de Reportes. Cada fila trae, además del
    movimiento, los datos de la MEMBRESÍA cobrada cuando el ingreso es de membresía:
    `alumno`, `plan`, `medio_pago` (etiqueta legible: "Tarjeta de crédito", "Transferencia"…)
    y `cargado_por` ("Pagó el alumno" o el administrador que lo cargó). Los egresos y las
    demás categorías los traen en None (la pantalla pinta "—"). Es solo presentación: los
    montos y el orden no cambian.
    """
    # 🔒 SEGURIDAD: tenant_id del token; el query param se ignora.
    tenant_id = current_user["tenant_id"]
    ahora = datetime.now(timezone.utc)
    mes = mes or ahora.month
    anio = anio or ahora.year
    inicio = date(anio, mes, 1)
    if mes == 12:
        fin = date(anio + 1, 1, 1) - timedelta(days=1)
    else:
        fin = date(anio, mes + 1, 1) - timedelta(days=1)

    rows = db.execute(sql_text("""
        SELECT t.id, t.tenant_id, t.tipo, t.categoria, t.monto, t.descripcion,
               t.referencia_tipo, t.referencia_id, t.fecha, t.created_at,
               COALESCE(us.nombre, usp.nombre) AS alumno,
               COALESCE(pl.nombre, plp.nombre) AS plan
        FROM transacciones_financieras t
        LEFT JOIN suscripciones s ON t.referencia_tipo = 'suscripcion'
               AND s.id = t.referencia_id AND s.tenant_id = t.tenant_id
        LEFT JOIN usuarios us ON us.id = s.usuario_id AND us.tenant_id = s.tenant_id
        LEFT JOIN planes pl ON pl.id = s.plan_id
        LEFT JOIN solicitudes_planes sp ON t.referencia_tipo = 'solicitud_plan'
               AND sp.id = t.referencia_id AND sp.tenant_id = t.tenant_id
        LEFT JOIN usuarios usp ON usp.id = sp.alumno_id AND usp.tenant_id = sp.tenant_id
        LEFT JOIN planes plp ON plp.id = sp.plan_id
        WHERE t.tenant_id = :tid AND t.fecha >= :ini AND t.fecha <= :fin
        ORDER BY t.fecha DESC, t.created_at DESC
    """), {"tid": tenant_id, "ini": inicio, "fin": fin}).fetchall()

    # Medio de pago y "cargado por": sólo para los INGRESOS de membresía (los mismos que
    # muestran alumno y plan). Dos consultas como máximo para todo el mes.
    cobros = cobros_de_transacciones(
        db, tenant_id,
        [(r.referencia_tipo, r.referencia_id) for r in rows
         if r.tipo == "ingreso" and r.categoria == "membresia"])

    movimientos = []
    for r in rows:
        es_membresia = r.tipo == "ingreso" and r.categoria == "membresia"
        cobro = (cobro_de_fila(cobros, r.referencia_tipo, r.referencia_id)
                 if es_membresia else {"medio_pago": None, "cargado_por": None})
        movimientos.append({
            "id": r.id,
            "tipo": r.tipo,
            "categoria": r.categoria,
            "monto": float(r.monto),
            "descripcion": r.descripcion,
            "referencia_tipo": r.referencia_tipo,
            "referencia_id": r.referencia_id,
            "fecha": str(r.fecha),
            "created_at": str(r.created_at) if r.created_at else None,
            "alumno": r.alumno if es_membresia else None,
            "plan": r.plan if es_membresia else None,
            "medio_pago": cobro["medio_pago"],
            "cargado_por": cobro["cargado_por"],
        })
    return movimientos


@router.get("/resumen-hoy")
def resumen_caja_hoy(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Caja del DÍA en curso (hora de Chile) sumando `transacciones_financieras`.

    POR QUÉ: el panel móvil necesita "Ingresos de hoy" con el dinero REAL del día. No
    existía endpoint que sumara el día (el único total diario vive en el data mart BI,
    `daily_kpis`, que puede no estar publicado). Acá se reutiliza la MISMA tabla que
    alimenta los KPIs (`kpis_populate`), sin tocar ningún KPI existente.

    - `fecha` es una columna DATE que los escritores llenan con `hoy_santiago()` (aprobar
      una solicitud de plan, alta manual de suscripción, carga manual de Caja): el
      filtro usa el mismo día chileno, no el día UTC del servidor.
    - La carga manual (`POST /finanzas/transaccion`) sí acepta una fecha del pasado en
      el body; esas filas NO entran en "hoy" (es lo correcto: caja del día).
    - Solo admin, y el `tenant_id` sale del token (no de un query param).
    """
    # 🔒 SEGURIDAD: tenant_id del token JWT.
    tenant_id = current_user["tenant_id"]
    hoy = hoy_santiago()

    # GROUP BY tipo: una fila por tipo (máximo 2) en vez de traer todos los movimientos
    # del día solo para sumarlos en Python.
    filas = db.execute(sql_text("""
        SELECT tipo, COALESCE(SUM(monto), 0) AS total, COUNT(*) AS cantidad
        FROM transacciones_financieras
        WHERE tenant_id = :tid AND fecha = :hoy
        GROUP BY tipo
    """), {"tid": tenant_id, "hoy": hoy}).fetchall()

    resumen = resumir_dia([(r.tipo, r.total, r.cantidad) for r in filas])
    return {"fecha": str(hoy), **resumen}
