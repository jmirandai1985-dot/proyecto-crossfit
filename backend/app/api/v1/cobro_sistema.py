"""Router de la mensualidad del sistema (`/api/v1/cobro-sistema`).

El box (tenant) le paga una mensualidad al dueño del sistema. Acá vive SÓLO la
capa HTTP; la regla del aviso y el registro de pagos están en
`app/services/cobro_sistema.py`.

Permisos (dos niveles, ambos con el `tenant_id` del token):
  * `GET /estado` — ADMIN del box (`get_current_admin`): el panel del box lee
    si debe la mensualidad. Si no hay nada que avisar responde únicamente
    `{"mostrar": false}` (sin monto ni datos bancarios).
  * `GET/PUT /config`, `GET/POST /pagos`, `DELETE /pagos/{periodo}` — SOLO el
    DUEÑO DEL SISTEMA (`get_dueno_sistema`, ids en
    `settings.SISTEMA_DUENO_USUARIO_IDS`).

Ninguna consulta sale del `tenant_id` del usuario autenticado: un box no puede
ver ni tocar la configuración ni los pagos de otro.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_admin, get_dueno_sistema
from app.core.rate_limit import LIMIT_CONFIG_LECTURA, LIMIT_CRITICO, limiter
from app.db.database import get_db
from app.models.cobro_sistema import (
    DIA_COBRO_DEFAULT, CobroSistemaConfig,
)
from app.services import cobro_sistema as svc

router = APIRouter()

# Un periodo inválido en la URL/en el cuerpo es un error de datos (422).
MSG_PERIODO_INVALIDO = svc.MSG_PERIODO


class ConfigUpdate(BaseModel):
    """Cuerpo de PUT /config.

    Todos los campos son opcionales: sólo se aplican los que vienen en el
    request (`model_fields_set`). Las REGLAS (rango del día, monto > 0,
    formato del periodo y largos máximos) las valida `svc.validar_config`,
    que es pura y se prueba sin BD.
    """
    activo: Optional[bool] = None
    dia_cobro: Optional[int] = None
    monto_clp: Optional[int] = None
    desde_periodo: Optional[str] = None
    banco: Optional[str] = None
    tipo_cuenta: Optional[str] = None
    numero_cuenta: Optional[str] = None
    titular: Optional[str] = None
    rut: Optional[str] = None
    correo: Optional[str] = None


class PagoRegistro(BaseModel):
    """Cuerpo de POST /pagos: el mes que se registra y, si se quiere, el monto."""
    periodo: str
    monto_clp: Optional[int] = None


def _config_como_dict(cfg, tenant_id: int) -> dict:
    """Configuración del box lista para el panel (o los defaults si no hay fila)."""
    if cfg is None:
        return {
            "tenant_id": tenant_id,
            "configurado": False,
            "activo": False,
            "dia_cobro": DIA_COBRO_DEFAULT,
            "monto_clp": None,
            "desde_periodo": None,
            "banco": None,
            "tipo_cuenta": None,
            "numero_cuenta": None,
            "titular": None,
            "rut": None,
            "correo": None,
            "updated_at": None,
        }
    return {
        "tenant_id": cfg.tenant_id,
        "configurado": True,
        "activo": bool(cfg.activo),
        "dia_cobro": cfg.dia_cobro,
        "monto_clp": cfg.monto_clp,
        "desde_periodo": cfg.desde_periodo,
        "banco": cfg.banco,
        "tipo_cuenta": cfg.tipo_cuenta,
        "numero_cuenta": cfg.numero_cuenta,
        "titular": cfg.titular,
        "rut": cfg.rut,
        "correo": cfg.correo,
        "updated_at": cfg.updated_at.isoformat() if cfg.updated_at else None,
    }


def _pago_como_dict(pago) -> dict:
    return {
        "periodo": pago.periodo,
        "monto_clp": pago.monto_clp,
        "pagado_en": pago.pagado_en.isoformat() if pago.pagado_en else None,
        "registrado_por": pago.registrado_por,
    }


# ── Box: ¿hay que avisar que debe la mensualidad? (admin del tenant) ─────────
@router.get("/estado")
@limiter.limit(LIMIT_CONFIG_LECTURA)
def estado_cobro_tenant(
    request: Request,
    current_user: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Estado del aviso de la mensualidad del box del TOKEN.

    Si no hay nada que avisar responde SÓLO `{"mostrar": false}`: ni monto ni
    datos bancarios. Cuando hay aviso agrega `monto_clp` y `datos_pago`.
    """
    tenant_id = current_user["tenant_id"]
    estado = svc.obtener_estado(db, tenant_id)
    if not estado.get("mostrar"):
        return {"mostrar": False}
    return estado


# ── Dueño del sistema: configuración del cobro ───────────────────────────────
@router.get("/config")
def obtener_config(
    current_user: dict = Depends(get_dueno_sistema),
    db: Session = Depends(get_db),
):
    """Configuración de cobro del box del token (del dueño autenticado)."""
    tenant_id = current_user["tenant_id"]
    cfg = db.query(CobroSistemaConfig).filter(
        CobroSistemaConfig.tenant_id == tenant_id).first()
    return _config_como_dict(cfg, tenant_id)


@router.put("/config")
@limiter.limit(LIMIT_CRITICO)
def guardar_config(
    request: Request,
    data: ConfigUpdate,
    current_user: dict = Depends(get_dueno_sistema),
    db: Session = Depends(get_db),
):
    """Crea o actualiza la configuración de cobro del box del token.

    Valida con `svc.validar_config` (día 1..31, monto > 0 si viene, periodo
    YYYY-MM y largos máximos). Un 422 devuelve el primer problema como texto.
    """
    tenant_id = current_user["tenant_id"]
    textos = {campo: getattr(data, campo) for campo in svc.CAMPOS_TEXTO}
    problemas = svc.validar_config(
        dia_cobro=data.dia_cobro,
        monto_clp=data.monto_clp,
        desde_periodo=data.desde_periodo,
        textos=textos,
    )
    if problemas:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=problemas[0],
        )

    cfg = db.query(CobroSistemaConfig).filter(
        CobroSistemaConfig.tenant_id == tenant_id).first()
    if cfg is None:
        cfg = CobroSistemaConfig(tenant_id=tenant_id)
        db.add(cfg)

    enviados = data.model_fields_set
    for campo in svc.CAMPOS_CONFIG:
        if campo not in enviados:
            continue
        valor = getattr(data, campo)
        # Columnas NOT NULL: un null explícito no las pisa (se ignora).
        if campo in ("activo", "dia_cobro") and valor is None:
            continue
        if campo in svc.CAMPOS_TEXTO:
            valor = svc.normalizar_texto(valor)
        elif campo == "desde_periodo":
            valor = svc.normalizar_texto(valor)
        setattr(cfg, campo, valor)

    db.commit()
    db.refresh(cfg)
    return _config_como_dict(cfg, tenant_id)


# ── Dueño del sistema: pagos de la mensualidad ───────────────────────────────
@router.get("/pagos")
def listar_pagos(
    current_user: dict = Depends(get_dueno_sistema),
    db: Session = Depends(get_db),
):
    """Últimos 12 periodos del box del token con su estado y `pagado_en`."""
    tenant_id = current_user["tenant_id"]
    return {"pagos": svc.listar_pagos(db, tenant_id)}


@router.post("/pagos")
@limiter.limit(LIMIT_CRITICO)
def registrar_pago(
    request: Request,
    data: PagoRegistro,
    current_user: dict = Depends(get_dueno_sistema),
    db: Session = Depends(get_db),
):
    """Registra el pago de un mes del box del token.

    Idempotente: si ese periodo ya estaba registrado devuelve el mismo
    registro (mismo `pagado_en`), no lo duplica ni lo reescribe.
    """
    tenant_id = current_user["tenant_id"]
    problemas = svc.validar_pago(data.periodo, data.monto_clp)
    if problemas:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=problemas[0],
        )
    pago = svc.registrar_pago(
        db,
        tenant_id=tenant_id,
        periodo=str(data.periodo).strip(),
        monto=data.monto_clp,
        usuario_id=current_user["usuario_id"],
    )
    return _pago_como_dict(pago)


@router.delete("/pagos/{periodo}")
@limiter.limit(LIMIT_CRITICO)
def anular_pago(
    request: Request,
    periodo: str,
    current_user: dict = Depends(get_dueno_sistema),
    db: Session = Depends(get_db),
):
    """Anula el registro de pago de un mes del box del token (si se registró mal)."""
    tenant_id = current_user["tenant_id"]
    if not svc.es_periodo_valido(periodo):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=MSG_PERIODO_INVALIDO,
        )
    anulado = svc.anular_pago(db, tenant_id, str(periodo).strip())
    return {"periodo": str(periodo).strip(), "anulado": bool(anulado)}

