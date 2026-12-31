"""Mensualidad del sistema: lo que el box (tenant) le paga al dueño.

Dos tablas (migración 113): `cobro_sistema_config` (una fila por box: si el
aviso está encendido, día de cobro, monto y datos para transferir) y
`cobro_sistema_pagos` (un registro por mes pagado, UNIQUE por box y periodo).

Reglas (fijadas en `tests/test_cobro_sistema_unit.py`):
  · El periodo es el mes de calendario 'YYYY-MM'. Vence el día `dia_cobro` de
    ese mes; si el mes es más corto (febrero, abril...) vence el ÚLTIMO día.
    El día de vencimiento vale completo (misma regla que las vigencias de los
    planes: se compara con el día de Chile, `hoy_santiago`).
  · El aviso muestra el periodo MÁS ANTIGUO sin pago cuyo vencimiento ya
    llegó (hoy >= vencimiento), aunque los meses siguientes estén pagados.
    Vencimiento == hoy → `vence_hoy`; vencimiento < hoy → `vencida`.
  · `estado_cobro` es PURA (sin BD ni FastAPI) y `hoy` se inyecta para
    poder probarla. `obtener_estado` es la que lee la BD.
  · Nada de esto toca el dinero de los alumnos, los planes ni Mercado Pago.
"""
import calendar
import re
from datetime import date, datetime

from sqlalchemy.exc import IntegrityError

from app.models.cobro_sistema import (
    DIA_COBRO_DEFAULT, DIA_COBRO_MAX, DIA_COBRO_MIN, LARGOS_TEXTO,
    CobroSistemaConfig, CobroSistemaPago,
)
from app.utils.santiago import ahora_santiago, hoy_santiago

# Periodo = mes de calendario 'YYYY-MM' (mes 01..12).
_PATRON_PERIODO = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")

# Campos de texto de la config (con su largo máximo, ver modelo) y la lista
# completa de campos que acepta PUT /config.
CAMPOS_TEXTO = tuple(LARGOS_TEXTO)
CAMPOS_CONFIG = ("activo", "dia_cobro", "monto_clp", "desde_periodo") + CAMPOS_TEXTO

# Cuántos periodos devuelve GET /pagos (los más recientes).
PERIODOS_LISTADO = 12

MSG_DIA_COBRO = "El día de cobro tiene que ser un número entre 1 y 31."
MSG_MONTO = "El monto tiene que ser un número entero mayor que 0."
MSG_PERIODO = "El periodo tiene que tener el formato YYYY-MM."


# ── Helpers de periodo (puros) ───────────────────────────────────────────────
def es_periodo_valido(valor) -> bool:
    """True si `valor` es un periodo 'YYYY-MM' (mes 01..12)."""
    return bool(_PATRON_PERIODO.match(str(valor or "").strip()))


def clave_periodo(dia) -> str:
    """Periodo 'YYYY-MM' del día calendario dado."""
    return f"{dia.year:04d}-{dia.month:02d}"


def periodos_entre(desde_periodo: str, hasta_periodo: str) -> list:
    """Periodos 'YYYY-MM' de `desde` a `hasta`, ambos incluidos y en orden.

    Lista vacía si `desde` es posterior a `hasta` o si alguna clave no es un
    periodo válido.
    """
    if not es_periodo_valido(desde_periodo) or not es_periodo_valido(hasta_periodo):
        return []
    anio, mes = (int(p) for p in str(desde_periodo).strip().split("-"))
    anio_fin, mes_fin = (int(p) for p in str(hasta_periodo).strip().split("-"))
    salida = []
    while (anio, mes) <= (anio_fin, mes_fin):
        salida.append(f"{anio:04d}-{mes:02d}")
        mes += 1
        if mes > 12:
            mes = 1
            anio += 1
    return salida


def _dia_cobro_valido(dia_cobro) -> int:
    """Día de cobro usable: fuera de 1..31 (o sin dato) cae al default 30."""
    try:
        dia = int(dia_cobro)
    except (TypeError, ValueError):
        return DIA_COBRO_DEFAULT
    if DIA_COBRO_MIN <= dia <= DIA_COBRO_MAX:
        return dia
    return DIA_COBRO_DEFAULT


def vencimiento_periodo(periodo: str, dia_cobro) -> date:
    """Día en que vence `periodo`: min(dia_cobro, último día de ese mes).

    Ej.: dia_cobro 30 en febrero de 2027 (28 días) vence el 28; en un
    bisiesto (2028) el 29.
    """
    anio, mes = (int(p) for p in str(periodo).strip().split("-")[:2])
    ultimo = calendar.monthrange(anio, mes)[1]
    return date(anio, mes, min(_dia_cobro_valido(dia_cobro), ultimo))


def _como_fecha(valor) -> date:
    """`hoy` como fecha de calendario (acepta date o datetime)."""
    return valor.date() if isinstance(valor, datetime) else valor


# ── Regla del aviso (PURA) ───────────────────────────────────────────────────
def _sin_aviso() -> dict:
    return {"mostrar": False, "estado": None, "periodo": None,
            "vence_el": None, "dias_atraso": None}


def estado_cobro(hoy, dia_cobro, desde_periodo, periodos_pagados, activo) -> dict:
    """¿Hay que avisarle al box que debe la mensualidad del sistema?

    PURA (sin BD). Recorre los periodos desde `desde_periodo` hasta el mes de
    `hoy` y toma el MÁS ANTIGUO sin pago cuyo vencimiento ya llegó:

      · vencimiento == hoy  → estado "vence_hoy", dias_atraso 0;
      · vencimiento < hoy   → estado "vencida", dias_atraso = (hoy - venc).days;
      · ninguno             → mostrar False.

    No se muestra si `activo` es falso, si falta `desde_periodo` (o no es un
    periodo válido) o si `desde_periodo` es posterior al mes de `hoy`.
    """
    if not activo or not desde_periodo or not es_periodo_valido(desde_periodo):
        return _sin_aviso()
    dia = _como_fecha(hoy)
    pagados = {str(p).strip() for p in (periodos_pagados or []) if p}
    for periodo in periodos_entre(desde_periodo, clave_periodo(dia)):
        if periodo in pagados:
            continue
        vence = vencimiento_periodo(periodo, dia_cobro)
        if vence > dia:
            # Este mes todavía no vence: los siguientes tampoco.
            return _sin_aviso()
        dias = (dia - vence).days
        return {
            "mostrar": True,
            "estado": "vence_hoy" if dias == 0 else "vencida",
            "periodo": periodo,
            "vence_el": vence.isoformat(),
            "dias_atraso": dias,
        }
    return _sin_aviso()


# ── Lectura de la BD ─────────────────────────────────────────────────────────
def _config_de(db, tenant_id):
    return db.query(CobroSistemaConfig).filter(
        CobroSistemaConfig.tenant_id == tenant_id).first()


def datos_pago_de(cfg) -> dict:
    """Datos para transferir que configuró el dueño (sólo se exponen con aviso)."""
    return {
        "banco": cfg.banco if cfg else None,
        "tipo_cuenta": cfg.tipo_cuenta if cfg else None,
        "numero_cuenta": cfg.numero_cuenta if cfg else None,
        "titular": cfg.titular if cfg else None,
        "rut": cfg.rut if cfg else None,
        "correo": cfg.correo if cfg else None,
    }


def obtener_estado(db, tenant_id) -> dict:
    """Estado del aviso para UN box: `estado_cobro` + monto y datos de pago.

    `monto_clp` y `datos_pago` se agregan SÓLO si `mostrar` es True: cuando no
    hay nada que avisar, la respuesta no lleva ni un dato bancario.
    """
    cfg = _config_de(db, tenant_id)
    pagados = [
        periodo for (periodo,) in db.query(CobroSistemaPago.periodo).filter(
            CobroSistemaPago.tenant_id == tenant_id).all()
    ]
    estado = estado_cobro(
        hoy_santiago(),
        cfg.dia_cobro if cfg is not None else DIA_COBRO_DEFAULT,
        cfg.desde_periodo if cfg is not None else None,
        pagados,
        bool(cfg.activo) if cfg is not None else False,
    )
    if estado["mostrar"]:
        estado["monto_clp"] = cfg.monto_clp
        estado["datos_pago"] = datos_pago_de(cfg)
    return estado


def listar_pagos(db, tenant_id, hoy=None) -> list:
    """Últimos 12 periodos del box, del MÁS NUEVO al más viejo.

    Arranca en `desde_periodo` de la config (sin config o sin `desde_periodo`
    no hay nada que listar) y nunca pasa del mes de `hoy`. Estado de cada mes:
    `pagado` (hay registro), `vencido` (venció antes de hoy) o `pendiente`
    (todavía no vence).
    """
    cfg = _config_de(db, tenant_id)
    desde = cfg.desde_periodo if cfg is not None else None
    if not es_periodo_valido(desde):
        return []
    dia = _como_fecha(hoy or hoy_santiago())
    periodos = periodos_entre(desde, clave_periodo(dia))[-PERIODOS_LISTADO:]
    pagos = {
        p.periodo: p for p in db.query(CobroSistemaPago).filter(
            CobroSistemaPago.tenant_id == tenant_id).all()
    }
    filas = []
    for periodo in periodos:
        pago = pagos.get(periodo)
        vence = vencimiento_periodo(periodo, cfg.dia_cobro)
        if pago is not None:
            estado = "pagado"
        elif vence < dia:
            estado = "vencido"
        else:
            estado = "pendiente"
        filas.append({
            "periodo": periodo,
            "estado": estado,
            "monto_clp": (pago.monto_clp
                          if pago is not None and pago.monto_clp is not None
                          else cfg.monto_clp),
            "vence_el": vence.isoformat(),
            "pagado_en": (pago.pagado_en.isoformat()
                          if pago is not None and pago.pagado_en else None),
        })
    return list(reversed(filas))


# ── Escritura ────────────────────────────────────────────────────────────────
def registrar_pago(db, tenant_id, periodo, monto=None, usuario_id=None):
    """Registra el pago de un mes. IDEMPOTENTE: si ya estaba, devuelve el existente.

    El UNIQUE (tenant_id, periodo) es la red contra dos registros simultáneos:
    si el INSERT choca, se devuelve la fila que quedó.
    """
    existente = db.query(CobroSistemaPago).filter(
        CobroSistemaPago.tenant_id == tenant_id,
        CobroSistemaPago.periodo == periodo,
    ).first()
    if existente is not None:
        return existente
    pago = CobroSistemaPago(
        tenant_id=tenant_id, periodo=periodo, monto_clp=monto,
        pagado_en=ahora_santiago(), registrado_por=usuario_id,
    )
    db.add(pago)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return db.query(CobroSistemaPago).filter(
            CobroSistemaPago.tenant_id == tenant_id,
            CobroSistemaPago.periodo == periodo,
        ).first()
    db.refresh(pago)
    return pago


def anular_pago(db, tenant_id, periodo) -> bool:
    """Borra el registro de pago de un mes (si se registró mal). True si había."""
    fila = db.query(CobroSistemaPago).filter(
        CobroSistemaPago.tenant_id == tenant_id,
        CobroSistemaPago.periodo == periodo,
    ).first()
    if fila is None:
        return False
    db.delete(fila)
    db.commit()
    return True


# ── Validaciones (PURAS) ─────────────────────────────────────────────────────
def normalizar_texto(valor):
    """Texto del formulario listo para guardar: sin bordes y '' = None."""
    if valor is None:
        return None
    texto = str(valor).strip()
    return texto or None


def _problemas_monto(monto_clp) -> list:
    try:
        monto = int(monto_clp)
    except (TypeError, ValueError):
        return [MSG_MONTO]
    return [] if monto > 0 else [MSG_MONTO]


def validar_config(dia_cobro=None, monto_clp=None, desde_periodo=None,
                   textos=None) -> list:
    """Problemas del cuerpo de PUT /config (lista vacía = se puede guardar).

    PURA: la usan el endpoint y el test unitario. `None` en un campo significa
    "no viene" y no se valida. Reglas: `dia_cobro` 1..31, `monto_clp` > 0 si
    viene, `desde_periodo` con formato YYYY-MM y textos dentro del largo de su
    columna (`LARGOS_TEXTO`).
    """
    problemas = []
    if dia_cobro is not None:
        try:
            dia = int(dia_cobro)
        except (TypeError, ValueError):
            problemas.append(MSG_DIA_COBRO)
        else:
            if not (DIA_COBRO_MIN <= dia <= DIA_COBRO_MAX):
                problemas.append(MSG_DIA_COBRO)
    if monto_clp is not None:
        problemas.extend(_problemas_monto(monto_clp))
    if desde_periodo not in (None, ""):
        if not es_periodo_valido(desde_periodo):
            problemas.append(
                "El primer mes a cobrar tiene que tener el formato YYYY-MM.")
    for campo, valor in (textos or {}).items():
        largo = LARGOS_TEXTO.get(campo)
        if valor is None or largo is None:
            continue
        if not isinstance(valor, str):
            problemas.append(f"El campo {campo} tiene que ser texto.")
        elif len(valor.strip()) > largo:
            problemas.append(f"El campo {campo} admite hasta {largo} caracteres.")
    return problemas


def validar_pago(periodo, monto_clp=None) -> list:
    """Problemas del cuerpo de POST /pagos (lista vacía = se puede registrar)."""
    problemas = [] if es_periodo_valido(periodo) else [MSG_PERIODO]
    if monto_clp is not None:
        problemas.extend(_problemas_monto(monto_clp))
    return problemas


