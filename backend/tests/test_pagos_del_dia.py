"""
Cobros de planes del día: `GET /api/v1/admin/pagos-del-dia`.

Dos bloques, sin red y sin base:

1. **Contrato HTTP** (app mínima con sólo el router de admin, `get_db` sustituido
   y el servicio monkeypatcheado): sin token ⇒ 401, un ALUMNO ⇒ 403 (el guard
   real de `get_current_admin`), un admin ⇒ el resumen de SU tenant (`tenant_id`
   del token, nunca del body) y `dia` opcional validado como fecha.
2. **Reglas del servicio** con objetos de mentira: el rango del día en hora de
   Chile, la hora `HH:MM`, el estado del NEGOCIO (Activo sólo si el cobro está
   aprobado Y tiene suscripción activa) y las sumas del resumen.
3. **Medio de pago y "Cargado por"** (`medio_y_cargado_por`): la ÚNICA regla que
   traduce el cobro a etiquetas legibles para el admin (Mercado Pago con su tipo,
   cobro manual con su administrador, saldo de plan diferido) y que deja en
   `None` lo que no existe.

Además se fija, sobre el código, que el filtro es por día chileno
(`coalesce(pagado_en, created_at)`) y por tenant: sin esa columna, un cobro de
las 21:30 de Chile se iría al día UTC siguiente.

Correr (aislado, sin servidor ni suite completa):
    cd backend && py -3.12 -m pytest tests/test_pagos_del_dia.py -q --noconftest
"""
import inspect
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import admin as api_admin                    # noqa: E402
from app.core.dependencies import get_current_admin, get_current_user  # noqa: E402
from app.db.database import get_db                            # noqa: E402
from app.services import pagos_del_dia as svc                 # noqa: E402
from app.utils.santiago import SANTIAGO, hoy_santiago          # noqa: E402

RUTA = "/api/v1/admin/pagos-del-dia"

ADMIN = {"usuario_id": 9, "tenant_id": 1, "rol": "administrador"}
ALUMNO = {"usuario_id": 3, "tenant_id": 1, "rol": "alumno"}


class _SesionVacia:
    """La base no se toca: el servicio está monkeypatcheado en el contrato HTTP."""


def _app(usuario):
    """App mínima: sólo el router de admin. `usuario=None` deja la auth real."""
    app = FastAPI()
    app.include_router(api_admin.router, prefix="/api/v1/admin")
    app.dependency_overrides[get_db] = lambda: _SesionVacia()
    if usuario is not None:
        app.dependency_overrides[get_current_user] = lambda: usuario
    return TestClient(app, raise_server_exceptions=False)


# ── Bloque 1: contrato HTTP ─────────────────────────────────────────────────
def test_sin_token_es_401():
    assert _app(None).get(RUTA).status_code == 401


def test_un_alumno_no_ve_los_pagos_del_box():
    """El guard es el REAL (`get_current_admin`): el rol del token decide."""
    respuesta = _app(ALUMNO).get(RUTA)
    assert respuesta.status_code == 403
    assert "administrador" in respuesta.json()["detail"]


def test_el_admin_recibe_el_resumen_de_su_tenant(monkeypatch):
    llamadas = []

    def falso(db, tenant_id, dia=None):
        llamadas.append({"tenant_id": tenant_id, "dia": dia})
        return {"fecha": "2026-11-21",
                "resumen": {"cantidad": 0, "total_clp": 0}, "pagos": []}

    monkeypatch.setattr(svc, "resumen_del_dia", falso)
    respuesta = _app(ADMIN).get(RUTA)

    assert respuesta.status_code == 200
    assert respuesta.json()["fecha"] == "2026-11-21"
    # `tenant_id` sale del token (1), no de ningún parámetro del request.
    assert llamadas == [{"tenant_id": 1, "dia": None}]


def test_el_dia_opcional_llega_como_fecha(monkeypatch):
    capturado = {}

    def falso(db, tenant_id, dia=None):
        capturado["dia"] = dia
        return {"fecha": dia.isoformat(), "resumen": {}, "pagos": []}

    monkeypatch.setattr(svc, "resumen_del_dia", falso)
    respuesta = _app(ADMIN).get(RUTA, params={"dia": "2026-11-01"})

    assert respuesta.status_code == 200
    assert capturado["dia"] == date(2026, 11, 1)


def test_un_dia_malformado_es_422(monkeypatch):
    def falso(db, tenant_id, dia=None):  # pragma: no cover - no debe llamarse
        raise AssertionError("no debería llegar al servicio")

    monkeypatch.setattr(svc, "resumen_del_dia", falso)
    assert _app(ADMIN).get(RUTA, params={"dia": "ayer"}).status_code == 422


def test_la_ruta_exige_admin_por_token():
    ruta = next(r for r in api_admin.router.routes
                if getattr(r, "path", "") == "/pagos-del-dia")
    dependencias = [d.call for d in ruta.dependant.dependencies]
    assert get_current_admin in dependencias
    # El endpoint no recibe `tenant_id` ni `alumno_id`: no hay forma de pedir el
    # día de otro box por parámetro.
    nombres = set(inspect.signature(ruta.endpoint).parameters)
    assert nombres == {"dia", "db", "current_user"}


# ── Bloque 2: reglas del servicio ───────────────────────────────────────────
def _pago(**extra):
    datos = {
        "id": 12, "usuario_id": 3, "monto_clp": 40000, "estado": "aprobado",
        # 17:05 UTC = 14:05 en Chile (UTC-3 en noviembre).
        "pagado_en": datetime(2026, 11, 21, 17, 5, tzinfo=timezone.utc),
        "created_at": datetime(2026, 11, 21, 16, 0, tzinfo=timezone.utc),
    }
    datos.update(extra)
    return SimpleNamespace(**datos)


def _solicitud(**extra):
    datos = {"id": 55, "tenant_id": 1, "alumno_id": 3, "plan_id": 2}
    datos.update(extra)
    return SimpleNamespace(**datos)


def _alumno(**extra):
    datos = {"id": 3, "nombre": "Ana Pérez"}
    datos.update(extra)
    return SimpleNamespace(**datos)


def _plan(**extra):
    datos = {"id": 2, "nombre": "Plan Full"}
    datos.update(extra)
    return SimpleNamespace(**datos)


def _suscripcion(**extra):
    datos = {"id": 9, "pago_id": 12, "estado": "activo"}
    datos.update(extra)
    return SimpleNamespace(**datos)


def test_rango_del_dia_usa_los_bordes_de_chile():
    dia, inicio, fin = svc.rango_del_dia(date(2026, 11, 21))

    assert dia == date(2026, 11, 21)
    assert inicio == datetime(2026, 11, 21, 0, 0, 0, tzinfo=SANTIAGO)
    assert fin == datetime(2026, 11, 21, 23, 59, 59, tzinfo=SANTIAGO)
    assert inicio < fin


def test_rango_del_dia_por_defecto_es_hoy_en_chile():
    dia, inicio, fin = svc.rango_del_dia()

    assert dia == hoy_santiago()
    assert inicio.date() == fin.date() == dia
    # Un día completo, no una ventana móvil de 24 h corridas.
    assert (fin - inicio).total_seconds() < 24 * 3600


def test_hora_chile_convierte_utc_a_santiago():
    assert svc.hora_chile(
        datetime(2026, 1, 15, 2, 30, tzinfo=timezone.utc)) == "23:30"  # UTC-3
    assert svc.hora_chile(None) is None


def test_valor_estado_acepta_el_enum_de_suscripcion():
    """`str(EstadoSuscripcion.activo)` no sirve en py3.11+: se lee `.value`."""
    class _Estado:
        value = "activo"

    assert svc.valor_estado(_Estado()) == "activo"
    assert svc.valor_estado("vencido") == "vencido"
    assert svc.valor_estado(None) == ""


def test_pago_aprobado_con_suscripcion_activa_es_activo():
    fila = svc.serializar_pago(
        _pago(), _solicitud(), _alumno(), _plan(), _suscripcion())

    assert fila["estado"] == "activo"
    assert fila["estado_pago"] == "aprobado"
    assert fila["monto_clp"] == 40000
    assert fila["plan"] == "Plan Full"
    assert fila["nombre"] == "Ana Pérez"
    assert fila["hora"] == "14:05"
    assert fila["suscripcion_id"] == 9
    assert fila["solicitud_id"] == 55


def test_pago_aprobado_sin_suscripcion_es_pendiente_de_activar():
    """El caso del webhook perdido: la plata existe y el plan no."""
    fila = svc.serializar_pago(
        _pago(), _solicitud(estado="expirada"), _alumno(), _plan(), None)

    assert fila["estado"] == "pendiente"
    assert fila["estado_pago"] == "aprobado"


def test_suscripcion_vencida_no_cuenta_como_activa():
    fila = svc.serializar_pago(
        _pago(), _solicitud(), _alumno(), _plan(),
        _suscripcion(estado="vencido"))

    assert fila["estado"] == "pendiente"


def test_cobro_pendiente_es_pendiente_aunque_haya_suscripcion():
    fila = svc.serializar_pago(
        _pago(estado="pendiente", pagado_en=None), _solicitud(),
        _alumno(), _plan(), _suscripcion())

    assert fila["estado"] == "pendiente"
    # Sin `pagado_en` la hora sale del `created_at` (16:00 UTC = 13:00 Chile).
    assert fila["hora"] == "13:00"


def test_sin_alumno_y_sin_plan_no_se_inventan_datos():
    fila = svc.serializar_pago(
        _pago(usuario_id=77), None, None, None, None)

    assert fila["nombre"] == "Alumno #77"
    assert fila["plan"] == "Sin plan"
    assert fila["solicitud_id"] is None
    assert fila["estado"] == "pendiente"


class _Consulta:
    def __init__(self, filas):
        self.filas = filas

    def outerjoin(self, *args, **kwargs):
        return self

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def all(self):
        return list(self.filas)


class _SesionFalsa:
    """Sesión de mentira: devuelve las filas dadas, en ese orden."""

    def __init__(self, filas):
        self.filas = filas
        self.modelos = []

    def query(self, *modelos):
        self.modelos.append(modelos)
        return _Consulta(self.filas)


def test_resumen_del_dia_suma_y_cuenta_los_pendientes(monkeypatch):
    # Cada fila trae 5 columnas: pago, solicitud, alumno, plan y el nombre del
    # admin que cargó el cobro (JOIN a `usuarios` por `pagos.registrado_por`).
    filas = [
        (_pago(id=1, monto_clp=40000), _solicitud(id=55), _alumno(), _plan(), None),
        (_pago(id=2, monto_clp=30000, estado="pendiente", pagado_en=None),
         _solicitud(id=56), _alumno(), _plan(), None),
    ]
    sesion = _SesionFalsa(filas)
    pedidos = []
    monkeypatch.setattr(
        svc, "suscripciones_por_pago",
        lambda db, tenant_id, ids: (pedidos.append((tenant_id, list(ids)))
                                    or {1: _suscripcion()}))

    resumen = svc.resumen_del_dia(sesion, 1, dia=date(2026, 11, 21))

    assert resumen["fecha"] == "2026-11-21"
    assert resumen["resumen"] == {
        "cantidad": 2, "total_clp": 70000, "pendientes_activar": 1}
    assert [p["pago_id"] for p in resumen["pagos"]] == [1, 2]
    assert [p["estado"] for p in resumen["pagos"]] == ["activo", "pendiente"]
    # Las suscripciones se buscan SÓLO de esos pagos y del mismo box.
    assert pedidos == [(1, [1, 2])]


def test_el_total_de_la_tarjeta_es_la_suma_de_los_cobros_listados(monkeypatch):
    """Los dos cobros de prueba de hoy: 25.000 (membresía) + 15.000 (Bazar) = 40.000.

    Es el valor que pinta "Ingresos de hoy": sale de `resumen.total_clp`, la MISMA
    cifra que muestra el encabezado de "Pagos del día", y tiene que ser igual a la
    suma de los montos de la lista (nunca un total de otra fuente, como la caja de
    `transacciones_financieras`).
    """
    filas = [
        (_pago(id=8, monto_clp=25000, concepto="membresia"),
         _solicitud(id=55), _alumno(), _plan(), None),
        (_pago(id=9, monto_clp=15000, concepto="bazar", referencia_id=77),
         None, _alumno(), None, None),
    ]
    monkeypatch.setattr(
        svc, "suscripciones_por_pago",
        lambda db, tenant_id, ids: {8: _suscripcion(pago_id=8)})
    monkeypatch.setattr(
        svc, "productos_por_pedido",
        lambda db, tenant_id, ids: {77: "Camiseta · Talla M"})

    resumen = svc.resumen_del_dia(
        _SesionFalsa(filas), 1, dia=date(2026, 11, 21))

    assert resumen["resumen"]["cantidad"] == 2
    assert resumen["resumen"]["total_clp"] == 40000
    assert resumen["resumen"]["total_clp"] == sum(
        p["monto_clp"] for p in resumen["pagos"])
    assert [p["origen"] for p in resumen["pagos"]] == ["membresia", "bazar"]


# ── El filtro, en el código del servicio ────────────────────────────────────
def test_el_filtro_es_por_dia_chileno_y_por_tenant():
    fuente = (BACKEND / "app" / "services" / "pagos_del_dia.py").read_text(
        encoding="utf-8")

    assert "func.coalesce(Pago.pagado_en, Pago.created_at)" in fuente, (
        "un `pendiente` no tiene pagado_en: sin el coalesce desaparece del día")
    assert "Pago.tenant_id == tenant_id" in fuente
    assert "Pago.estado.in_(ESTADOS_DEL_DIA)" in fuente
    assert "SolicitudPlan.tenant_id == Pago.tenant_id" in fuente, (
        "la solicitud del join no puede ser de otro box")
    assert "Pago.concepto.in_(CONCEPTOS_DEL_DIA)" in fuente, (
        "la lista del día incluye membresías Y compras del Bazar: las dos viven en `pagos`")


# ── Correo, origen y canal de pago (lo que pide la tarjeta "Ingresos de hoy") ─
def test_serializar_pago_incluye_correo_origen_y_canal():
    fila = svc.serializar_pago(
        _pago(metodo_pago="visa"), _solicitud(),
        _alumno(correo="ana@box.cl"), _plan(), _suscripcion())

    assert fila["correo"] == "ana@box.cl"
    assert fila["origen"] == "membresia"
    assert fila["origen_detalle"] == "Plan Full"
    assert fila["producto"] == "Plan Full"
    assert fila["canal"] == "Mercado Pago"
    assert fila["canal_detalle"] == "visa"
    assert fila["estado_pago"] == "aprobado"


def test_un_cobro_del_bazar_usa_el_producto_y_no_espera_suscripcion():
    fila = svc.serializar_pago(
        _pago(concepto="bazar", referencia_id=77), None, _alumno(), None, None,
        origen_detalle="Camiseta M")

    assert fila["origen"] == "bazar"
    assert fila["producto"] == "Camiseta M"
    assert fila["origen_detalle"] == "Camiseta M"
    assert fila["plan"] == "Camiseta M"
    # Un cobro aprobado del Bazar no tiene plan que activar: ya está "activo".
    assert fila["estado"] == "activo"


def test_el_medio_de_pago_sale_del_tipo_pago_de_mercadopago():
    """`pagos.tipo_pago` (payment_type_id) distingue crédito / débito / transferencia."""
    credito = svc.serializar_pago(
        _pago(tipo_pago="credit_card"), _solicitud(), _alumno(), _plan(), _suscripcion())
    debito = svc.serializar_pago(
        _pago(tipo_pago="debit_card"), _solicitud(), _alumno(), _plan(), _suscripcion())
    banco = svc.serializar_pago(
        _pago(tipo_pago="bank_transfer"), _solicitud(), _alumno(), _plan(), _suscripcion())

    assert credito["tipo_cobro"] == "Tarjeta de crédito"
    assert credito["tipo_cobro_clave"] == "tarjeta_credito"
    assert debito["tipo_cobro"] == "Tarjeta de débito"
    assert debito["tipo_cobro_clave"] == "tarjeta_debito"
    assert banco["tipo_cobro"] == "Transferencia"
    assert banco["tipo_cobro_clave"] == "transferencia"


def test_sin_tipo_de_pago_no_se_inventa_el_medio():
    """Sin `tipo_pago` se muestra el canal REAL (Mercado Pago), nunca un crédito supuesto."""
    fila = svc.serializar_pago(
        _pago(tipo_pago=None), _solicitud(), _alumno(), _plan(), _suscripcion())

    assert fila["tipo_cobro"] == "Mercado Pago"
    assert fila["tipo_cobro_clave"] == "canal"


def test_el_producto_del_bazar_lleva_la_talla_cuando_existe():
    assert svc.texto_producto("Camiseta", "M") == "Camiseta · Talla M"
    assert svc.texto_producto("Camiseta", None) == "Camiseta"
    assert svc.texto_producto(None, "M") is None
    assert svc.texto_producto("  ", "M") is None


def test_sin_alumno_el_correo_es_null_no_un_texto_inventado():
    fila = svc.serializar_pago(_pago(usuario_id=77), None, None, None, None)

    assert fila["correo"] is None
    assert fila["canal"] == "Mercado Pago"
    assert fila["canal_detalle"] is None


# ── Medio de pago y "Cargado por": el ÚNICO resolvedor ───────────────────────
# La pantalla "Pagos del día" pregunta dos cosas de cada cobro: con qué se pagó
# y quién lo cargó. Las dos salen de `medio_y_cargado_por`: la etiqueta legible
# (nunca "credit_card" ni "visa") o None cuando el dato no existe.
def test_medio_pago_mercado_pago_credito_y_debito():
    credito = svc.medio_y_cargado_por(_pago(tipo_pago="credit_card"))
    debito = svc.medio_y_cargado_por(_pago(tipo_pago="debit_card"))

    assert credito == {"medio_pago": "Tarjeta de crédito",
                       "cargado_por": "Pagó el alumno"}
    assert debito == {"medio_pago": "Tarjeta de débito",
                      "cargado_por": "Pagó el alumno"}


def test_medio_pago_mercado_pago_cuenta_transferencia_y_efectivo():
    assert svc.medio_y_cargado_por(_pago(tipo_pago="account_money"))[
        "medio_pago"] == "Cuenta de Mercado Pago"
    assert svc.medio_y_cargado_por(_pago(tipo_pago="bank_transfer"))[
        "medio_pago"] == "Transferencia"
    assert svc.medio_y_cargado_por(_pago(tipo_pago="ticket"))[
        "medio_pago"] == "Efectivo"
    assert svc.medio_y_cargado_por(_pago(tipo_pago="atm"))[
        "medio_pago"] == "Efectivo"


def test_cobro_viejo_de_mercado_pago_sin_tipo_no_inventa_tarjeta():
    """Sin `tipo_pago` (cobros viejos) se dice "Mercado Pago", nunca una tarjeta."""
    cobro = svc.medio_y_cargado_por(_pago(tipo_pago=None, metodo_pago="visa"))

    assert cobro == {"medio_pago": "Mercado Pago",
                     "cargado_por": "Pagó el alumno"}


def test_manual_transferencia_efectivo_y_otro_con_su_admin():
    transferencia = svc.medio_y_cargado_por(
        _pago(origen="manual_admin", tipo_pago="transferencia",
              metodo_pago="transferencia"), "Carla Admin")
    efectivo = svc.medio_y_cargado_por(
        _pago(origen="manual_admin", tipo_pago="efectivo",
              metodo_pago="efectivo"), "Carla Admin")
    otro = svc.medio_y_cargado_por(
        _pago(origen="manual_admin", tipo_pago="otro", metodo_pago="otro"),
        "Carla Admin")

    assert transferencia == {"medio_pago": "Transferencia",
                             "cargado_por": "Carla Admin"}
    assert efectivo == {"medio_pago": "Efectivo", "cargado_por": "Carla Admin"}
    assert otro == {"medio_pago": "Otro", "cargado_por": "Carla Admin"}


def test_manual_con_admin_nulo_no_inventa_el_cargado_por():
    """Admin borrado (o `registrado_por` NULL): `cargado_por` es None, no "Admin #12"."""
    cobro = svc.medio_y_cargado_por(
        _pago(origen="manual_admin", tipo_pago="efectivo"), None)

    assert cobro == {"medio_pago": "Efectivo", "cargado_por": None}
    assert svc.medio_y_cargado_por(
        _pago(origen="manual_admin", tipo_pago="efectivo"), "   "
    )["cargado_por"] is None


def test_manual_sin_medio_conocido_devuelve_none():
    """Un valor que no es transferencia/efectivo/otro no se traduce a ciegas."""
    cobro = svc.medio_y_cargado_por(
        _pago(origen="manual_admin", tipo_pago=None, metodo_pago=None),
        "Carla Admin")

    assert cobro["medio_pago"] is None
    assert cobro["cargado_por"] == "Carla Admin"


def test_pago_diferido_aprobado_por_el_admin_es_transferencia():
    """El comprobante que aprobó el admin: transferencia y el admin que lo aprobó."""
    cobro = svc.medio_y_cargado_por(
        _pago(concepto="pago_diferido", origen="manual_admin",
              tipo_pago="transferencia", metodo_pago="transferencia"),
        "Carla Admin")

    assert cobro == {"medio_pago": "Transferencia",
                     "cargado_por": "Carla Admin"}


def test_pago_diferido_sin_admin_en_pagos_queda_sin_cargado_por():
    """El `Pago` de un diferido sin `registrado_por` no tiene quién lo cargó.

    Es el caso del saldo que se cerró por webhook: `pagos.registrado_por` es
    NULL, así que `cargado_por` queda en None (se informa en la entrega).
    """
    cobro = svc.medio_y_cargado_por(
        _pago(concepto="pago_diferido", origen="mercadopago", tipo_pago=None),
        None)

    assert cobro == {"medio_pago": "Transferencia", "cargado_por": None}


def test_pago_diferido_pagado_con_tarjeta_muestra_el_medio_real():
    """Si MP informó el tipo, el medio es el REAL (no una transferencia supuesta)."""
    cobro = svc.medio_y_cargado_por(
        _pago(concepto="pago_diferido", origen="mercadopago",
              tipo_pago="credit_card"), None)

    assert cobro == {"medio_pago": "Tarjeta de crédito",
                     "cargado_por": "Pagó el alumno"}


def test_serializar_pago_expone_medio_pago_y_cargado_por():
    fila = svc.serializar_pago(
        _pago(origen="manual_admin", tipo_pago="efectivo",
              metodo_pago="efectivo"),
        _solicitud(), _alumno(), _plan(), _suscripcion(),
        nombre_admin="Carla Admin")

    assert fila["medio_pago"] == "Efectivo"
    assert fila["cargado_por"] == "Carla Admin"
    # El resto de la fila no cambia: mismo monto y mismo estado del negocio.
    assert fila["monto_clp"] == 40000
    assert fila["estado"] == "activo"


def test_serializar_pago_de_mercado_pago_dice_que_pago_el_alumno():
    fila = svc.serializar_pago(
        _pago(tipo_pago="credit_card"), _solicitud(), _alumno(), _plan(),
        _suscripcion())

    assert fila["medio_pago"] == "Tarjeta de crédito"
    assert fila["cargado_por"] == "Pagó el alumno"


def test_resumen_del_dia_entrega_el_nombre_del_admin_que_cargo(monkeypatch):
    """El nombre sale del JOIN a `usuarios` por `pagos.registrado_por`."""
    filas = [
        (_pago(id=3, origen="manual_admin", tipo_pago="transferencia",
               metodo_pago="transferencia"),
         _solicitud(id=57), _alumno(), _plan(), "Carla Admin"),
    ]
    monkeypatch.setattr(
        svc, "suscripciones_por_pago",
        lambda db, tenant_id, ids: {3: _suscripcion(pago_id=3)})

    resumen = svc.resumen_del_dia(
        _SesionFalsa(filas), 1, dia=date(2026, 11, 21))

    fila = resumen["pagos"][0]
    assert fila["medio_pago"] == "Transferencia"
    assert fila["cargado_por"] == "Carla Admin"


def test_el_resumen_une_usuarios_por_registrado_por():
    """El JOIN del admin es un alias aparte del JOIN del alumno."""
    fuente = (BACKEND / "app" / "services" / "pagos_del_dia.py").read_text(
        encoding="utf-8")

    assert "admin_ref = aliased(Usuario)" in fuente
    assert "admin_ref.id == Pago.registrado_por" in fuente
    assert "admin_ref.tenant_id == Pago.tenant_id" in fuente, (
        "el admin del cobro no puede ser de otro box")


# ── Cortesías: la fila se muestra, pero NO cuenta como cobro ─────────────────
def test_es_cortesia_solo_con_monto_cero_y_medio_cortesia():
    """Cortesía = Pago de $0 con medio `cortesia` (monto y medio, los dos)."""
    assert svc.es_cortesia(
        _pago(monto_clp=0, tipo_pago="cortesia", metodo_pago="cortesia")) is True
    # El medio se compara normalizado (mayúsculas / espacios no importan).
    assert svc.es_cortesia(
        _pago(monto_clp=0, tipo_pago=" CORTESIA ", metodo_pago=None)) is True
    assert svc.es_cortesia(
        _pago(monto_clp=0, tipo_pago=None, metodo_pago="Cortesía")) is False, (
        "la etiqueta legible no es el medio guardado")
    # Un Pago de $0 con otro medio NO es cortesía.
    assert svc.es_cortesia(
        _pago(monto_clp=0, tipo_pago="efectivo", metodo_pago="efectivo")) is False
    assert svc.es_cortesia(
        _pago(monto_clp=0, tipo_pago=None, metodo_pago=None)) is False
    # Si hay plata, la plata manda: cuenta como cobro.
    assert svc.es_cortesia(
        _pago(monto_clp=5000, tipo_pago="cortesia", metodo_pago="cortesia")) is False
    assert svc.es_cortesia(None) is False


def _pago_cortesia(**extra):
    datos = {
        "monto_clp": 0, "concepto": "membresia", "origen": "manual_admin",
        "proveedor": "manual_admin", "tipo_pago": "cortesia",
        "metodo_pago": "cortesia",
    }
    datos.update(extra)
    return _pago(**datos)


def test_cortesia_sigue_en_la_lista_pero_no_cuenta_como_cobro(monkeypatch):
    """2 cobros reales + 1 cortesía: cantidad 2, filas 3, mismo total en plata."""
    filas = [
        (_pago(id=21, monto_clp=40000, tipo_pago="credit_card"),
         _solicitud(id=60), _alumno(), _plan(), None),
        (_pago_cortesia(id=22), _solicitud(id=61), _alumno(), _plan(),
         "Carla Admin"),
        (_pago(id=23, monto_clp=25000, tipo_pago="debit_card"),
         _solicitud(id=62), _alumno(), _plan(), None),
    ]
    monkeypatch.setattr(
        svc, "suscripciones_por_pago",
        lambda db, tenant_id, ids: {
            21: _suscripcion(pago_id=21),
            22: _suscripcion(id=9, pago_id=22),
            23: _suscripcion(pago_id=23),
        })

    resumen = svc.resumen_del_dia(
        _SesionFalsa(filas), 1, dia=date(2026, 11, 21))

    # La cortesía NO suma a la cantidad de cobros…
    assert resumen["resumen"]["cantidad"] == 2
    # …pero su fila SIGUE en la lista (las 3).
    assert len(resumen["pagos"]) == 3
    assert [p["pago_id"] for p in resumen["pagos"]] == [21, 22, 23]
    # El total en plata no cambia: la cortesía ya sumaba $0.
    assert resumen["resumen"]["total_clp"] == 65000
    assert resumen["resumen"]["total_clp"] == sum(
        p["monto_clp"] for p in resumen["pagos"])
    # La fila de la cortesía se muestra con su medio y el admin que la cargó.
    cortesia = next(p for p in resumen["pagos"] if p["pago_id"] == 22)
    assert cortesia["medio_pago"] == "Cortesía"
    assert cortesia["tipo_cobro"] == "Cortesía"
    assert cortesia["cargado_por"] == "Carla Admin"
    assert cortesia["monto_clp"] == 0
    assert cortesia["es_cortesia"] is True
    # Las filas de cobro real no se marcan como cortesía.
    assert [p["es_cortesia"] for p in resumen["pagos"]] == [False, True, False]


def test_cortesia_no_cuenta_como_pendiente_de_activar(monkeypatch):
    """Sin plata de por medio, una cortesía no es un cobro "pendiente de activar"."""
    filas = [
        # Cobro real con webhook perdido: plata sí, plan no -> pendiente.
        (_pago(id=31, monto_clp=30000, tipo_pago="credit_card"),
         _solicitud(id=70), _alumno(), _plan(), None),
        # Cortesía sin suscripción activa: su fila queda "pendiente" en la lista,
        # pero no hay dinero que activar, así que no suma al aviso.
        (_pago_cortesia(id=32), _solicitud(id=71), _alumno(), _plan(),
         "Carla Admin"),
    ]
    # Ninguno de los dos tiene suscripción activa: las dos filas quedan
    # "pendiente" en la lista.
    monkeypatch.setattr(
        svc, "suscripciones_por_pago", lambda db, tenant_id, ids: {})

    resumen = svc.resumen_del_dia(
        _SesionFalsa(filas), 1, dia=date(2026, 11, 21))

    assert resumen["resumen"] == {
        "cantidad": 1, "total_clp": 30000, "pendientes_activar": 1}
    assert [p["estado"] for p in resumen["pagos"]] == ["pendiente", "pendiente"]
    assert len(resumen["pagos"]) == 2
