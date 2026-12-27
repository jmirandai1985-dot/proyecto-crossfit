"""Desglose de "Ingresos" (Kpis) y "Detalle de Movimientos" (Reportes): medio de pago y
"cargado por" de cada cobro.

Pruebas UNITARIAS: sin base de datos, sin red y sin servidor. La sesión falsa ARMA la
consulta real de SQLAlchemy (sin conexión) y devuelve las filas preparadas, así una vía de
vínculo que desaparezca del SQL rompe el test.

Lo que se fija:

  1. Vías del vínculo transacción -> `Pago`: membresía (`referencia_tipo='suscripcion'`,
     resuelta por `historial_alumno_service` con sus tres vías), solicitud de plan
     (`solicitudes_planes.pago_id`) y el saldo de un plan diferido.
  2. Etiquetas: cobro manual con el nombre del administrador, Mercado Pago con
     "Pagó el alumno", diferido con "Transferencia". Salen del resolvedor ÚNICO de
     "Pagos del día" (`medio_y_cargado_por`).
  3. Sin pago enlazable (suscripción sin cobro, Bazar) -> `None`, nunca un valor inventado.
  4. Las filas del desglose traen las dos claves y el TOTAL no cambia (`total_cuadre` es la
     suma de los montos de las filas, igual que antes).

Correr (aislado):
    cd backend && py -3.12 -m pytest tests/test_desglose_ingresos_cobro_unit.py -q --noconftest
"""
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy.orm import Query, Session

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import finanzas                          # noqa: E402
from app.api.v1 import kpis                              # noqa: E402
from app.services import cobros_transacciones as cobros  # noqa: E402
from app.services import pagos_del_dia                   # noqa: E402

TENANT = 1
MOMENTO = datetime(2026, 11, 20, 15, 30, tzinfo=timezone.utc)


class _ConsultaSQL:
    """Query REAL sin conexión: valida el SQL y devuelve las filas que le pasamos."""

    def __init__(self, consulta, filas, sql):
        self._consulta = consulta
        self._filas = filas
        self._sql = sql

    def __getattr__(self, nombre):
        atributo = getattr(self._consulta, nombre)
        if not callable(atributo):
            return atributo

        def llamada(*args, **kwargs):
            resultado = atributo(*args, **kwargs)
            if isinstance(resultado, Query):
                return _ConsultaSQL(resultado, self._filas, self._sql)
            return resultado

        return llamada

    def all(self):
        self._sql.append(str(self._consulta))
        return list(self._filas)

    def first(self):
        self._sql.append(str(self._consulta))
        return self._filas[0] if self._filas else None


class _SesionFalsa:
    """Sesión falsa por (modelo, cantidad de columnas) de cada `query(...)`."""

    def __init__(self, por_modelo=None):
        self.por_modelo = por_modelo or {}
        self.sql = []
        self._sin_conexion = Session()

    def query(self, *modelos):
        primero = modelos[0]
        # La consulta puede empezar por el MODELO (`Pago`) o por una de sus COLUMNAS
        # (`SolicitudPlan.id`): en los dos casos la clave lleva el nombre de la tabla.
        nombre = getattr(primero, "__name__", None) or getattr(
            getattr(primero, "class_", None), "__name__", str(primero))
        base = self._sin_conexion.query(*modelos)
        return _ConsultaSQL(base, self.por_modelo.get((nombre, len(modelos)), []), self.sql)


def _pago(pago_id, *, origen="manual_admin", medio="efectivo", tipo="efectivo",
          concepto="membresia"):
    """Un `Pago` con lo que lee `medio_y_cargado_por`."""
    return SimpleNamespace(
        id=pago_id, origen=origen, proveedor=origen, metodo_pago=medio,
        tipo_pago=tipo, concepto=concepto, estado="aprobado", registrado_por=None,
    )


def _sesion(pagos=None, solicitudes=None):
    """Sesión falsa con las filas que devolverían las dos consultas del vínculo.

    `pagos`: filas de `pagos_aprobados_por_suscripcion` -> (Pago, suscripcion_id, admin).
    `solicitudes`: filas de `_pagos_aprobados_por_solicitud` -> (solicitud_id, Pago, admin).
    """
    return _SesionFalsa({("Pago", 3): list(pagos or []),
                         ("SolicitudPlan", 3): list(solicitudes or [])})


# Los cobros del escenario, uno por vía y por medio de pago.
COBRO_MANUAL = (_pago(1, medio="efectivo", tipo="efectivo"), 9, "Carla Admin")
COBRO_MP = (_pago(2, origen="mercadopago", medio="visa", tipo="credit_card"), 10, None)
COBRO_DIFERIDO = (_pago(3, medio="transferencia", tipo="transferencia",
                        concepto="pago_diferido"), 11, "Carla Admin")
COBRO_SOLICITUD = (55, _pago(4, medio="transferencia", tipo="transferencia"),
                   "Carla Admin")


# ── 1. Las etiquetas salen del resolvedor único de "Pagos del día" ───────────
def test_usa_el_resolvedor_unico_de_pagos_del_dia():
    assert cobros.medio_y_cargado_por is pagos_del_dia.medio_y_cargado_por


# ── 2. Cada vía de vínculo, con su etiqueta ──────────────────────────────────
def test_membresia_cobrada_a_mano_trae_el_medio_y_el_administrador():
    cobros_mapa = cobros.cobros_de_transacciones(
        _sesion(pagos=[COBRO_MANUAL]), TENANT, [("suscripcion", 9)])

    assert cobros_mapa == {("suscripcion", 9): {
        "medio_pago": "Efectivo", "cargado_por": "Carla Admin"}}


def test_membresia_de_mercado_pago_dice_que_pago_el_alumno():
    cobros_mapa = cobros.cobros_de_transacciones(
        _sesion(pagos=[COBRO_MP]), TENANT, [("suscripcion", 10)])

    filtro = cobros_mapa[("suscripcion", 10)]
    assert filtro["medio_pago"] == "Tarjeta de crédito", "la etiqueta, no 'visa' ni 'credit_card'"
    assert filtro["cargado_por"] == "Pagó el alumno"


def test_saldo_de_plan_diferido_es_transferencia_con_su_administrador():
    cobros_mapa = cobros.cobros_de_transacciones(
        _sesion(pagos=[COBRO_DIFERIDO]), TENANT, [("suscripcion", 11)])

    assert cobros_mapa == {("suscripcion", 11): {
        "medio_pago": "Transferencia", "cargado_por": "Carla Admin"}}


def test_venta_por_solicitud_de_plan_trae_su_cobro():
    sesion = _sesion(solicitudes=[COBRO_SOLICITUD])
    cobros_mapa = cobros.cobros_de_transacciones(sesion, TENANT, [("solicitud_plan", 55)])

    assert cobros_mapa == {("solicitud_plan", 55): {
        "medio_pago": "Transferencia", "cargado_por": "Carla Admin"}}
    # La consulta de solicitudes une el `Pago` por `solicitudes_planes.pago_id` y trae el
    # nombre del administrador por `pagos.registrado_por`.
    sql = sesion.sql[-1]
    assert "JOIN pagos ON pagos.id = solicitudes_planes.pago_id" in sql
    assert "LEFT OUTER JOIN usuarios ON usuarios.id = pagos.registrado_por" in sql


# ── 3. Lo que no se puede enlazar queda en None (nunca se adivina) ───────────
def test_suscripcion_sin_cobro_queda_sin_medio_ni_cargado_por():
    sesion = _sesion()          # la consulta no devuelve ningún `Pago` para esa membresía
    cobros_mapa = cobros.cobros_de_transacciones(sesion, TENANT, [("suscripcion", 77)])

    assert cobros_mapa == {}, "una membresía sin Pago no entra al mapa"
    assert cobros.cobro_de_fila(cobros_mapa, "suscripcion", 77) == {
        "medio_pago": None, "cargado_por": None}


def test_bazar_y_referencias_desconocidas_quedan_en_none():
    sesion = _sesion(pagos=[COBRO_MANUAL])
    referencias = [("pedido", 12), (None, None), ("suscripcion", 9)]
    cobros_mapa = cobros.cobros_de_transacciones(sesion, TENANT, referencias)

    # Sólo se consultó la vía de suscripción: el Bazar y una referencia nula no consultan nada.
    assert len(sesion.sql) == 1
    assert "solicitudes_planes" not in sesion.sql[0]
    assert cobros.cobro_de_fila(cobros_mapa, "pedido", 12) == {
        "medio_pago": None, "cargado_por": None}
    assert cobros.cobro_de_fila(cobros_mapa, None, None) == {
        "medio_pago": None, "cargado_por": None}
    assert cobros.cobro_de_fila(cobros_mapa, "suscripcion", 9)["medio_pago"] == "Efectivo"


def test_sin_referencias_no_se_consulta_nada():
    sesion = _sesion(pagos=[COBRO_MANUAL])

    assert cobros.cobros_de_transacciones(sesion, TENANT, []) == {}
    assert sesion.sql == []


def test_una_sola_consulta_por_tabla_aunque_haya_muchas_filas():
    """Nada de N+1: tres membresías = UNA consulta (y ninguna de solicitudes)."""
    sesion = _sesion(pagos=[COBRO_MANUAL, COBRO_MP])

    cobros.cobros_de_transacciones(
        sesion, TENANT,
        [("suscripcion", 9), ("suscripcion", 10), ("suscripcion", 77)])

    assert len(sesion.sql) == 1
    assert "solicitudes_planes" not in sesion.sql[0]


# ── 4. Las filas de los endpoints: las dos claves nuevas, totales intactos ────
class _Resultado:
    def __init__(self, filas):
        self._filas = filas

    def fetchall(self):
        return list(self._filas)


class _DbEjecutora:
    """Sesión mínima para los `db.execute(...)`: devuelve los resultados en orden."""

    def __init__(self, resultados):
        self.resultados = list(resultados)

    def execute(self, *args, **kwargs):
        return _Resultado(self.resultados.pop(0))


def _fila_tx(*, categoria, monto, referencia_tipo, referencia_id, origen):
    return SimpleNamespace(
        fecha=date(2026, 11, 20), created_at=MOMENTO, tipo="ingreso",
        categoria=categoria, monto=monto, descripcion=f"Movimiento {categoria}",
        referencia_tipo=referencia_tipo, referencia_id=referencia_id, origen=origen,
        alumno="Ana Pérez", plan="Plan Full")


def test_desglose_ingresos_dia_trae_el_cobro_y_no_cambia_el_total(monkeypatch):
    tx_rows = [
        _fila_tx(categoria="membresia", monto=40000, referencia_tipo="suscripcion",
                 referencia_id=9, origen="Cobro manual"),
        _fila_tx(categoria="matricula", monto=10000, referencia_tipo="solicitud_plan",
                 referencia_id=55, origen="Solicitud de plan"),
    ]
    pedido = SimpleNamespace(fecha_pedido=MOMENTO, total=15000, estado="validado",
                             alumno="Ana Pérez",
                             # Pedido SIN `Pago` (histórico): la fila no inventa nada.
                             pago_origen=None, pago_proveedor=None,
                             tipo_pago=None, metodo_pago=None, pago_concepto=None,
                             admin_nombre=None)
    monkeypatch.setattr(kpis, "ingresos_brutos", lambda *a, **k: 50000)
    monkeypatch.setattr(kpis, "ventas_bazar", lambda *a, **k: 15000)
    monkeypatch.setattr(kpis, "cobros_de_transacciones", lambda db, tid, refs: {
        ("suscripcion", 9): {"medio_pago": "Efectivo", "cargado_por": "Carla Admin"},
    })

    respuesta = kpis.desglose_ingresos(
        periodo="dia", fecha=date(2026, 11, 20), year=None, month=None, pagina=1,
        por_pagina=100, current_user={"tenant_id": TENANT},
        db=_DbEjecutora([tx_rows, [pedido]]))

    filas = respuesta["filas"]
    membresia = next(f for f in filas if f["categoria"] == "membresia")
    assert membresia["medio_pago"] == "Efectivo"
    assert membresia["cargado_por"] == "Carla Admin"

    # La matrícula sin `Pago` enlazable y el Bazar quedan en None (la pantalla pinta "—").
    matricula = next(f for f in filas if f["categoria"] == "matricula")
    assert matricula["medio_pago"] is None and matricula["cargado_por"] is None
    bazar = next(f for f in filas if f["fuente"] == "bazar")
    assert bazar["medio_pago"] is None and bazar["cargado_por"] is None

    # El total y los subtotales son EXACTAMENTE los de siempre.
    assert respuesta["total_cuadre"] == 65000
    assert respuesta["subtotales"]["ingresos_membresia"] == 40000
    assert respuesta["subtotales"]["ingresos_matricula"] == 10000
    assert respuesta["subtotales"]["ingresos_bazar"] == 15000
    assert respuesta["total_cuadre"] == round(sum(f["monto"] for f in filas), 2)
    assert respuesta["total_filas"] == 3


def test_desglose_ingresos_bazar_manual_trae_medio_y_quien_cobro(monkeypatch):
    """La fila del Bazar sale del `Pago` del pedido (Bloque 4).

    Un pedido validado a mano por el admin ya tiene `Pago` (`concepto='bazar'`,
    `origen='manual_admin'`, `registrado_por` = el admin): la MISMA regla de
    "Pagos del día" (`medio_y_cargado_por`) devuelve el medio y quién cobró.
    """
    pedido = SimpleNamespace(
        fecha_pedido=MOMENTO, total=15000, estado="validado", alumno="Ana Pérez",
        pago_origen="manual_admin", pago_proveedor="manual_admin",
        tipo_pago="otro", metodo_pago="otro", pago_concepto="bazar",
        admin_nombre="Carla Admin")
    monkeypatch.setattr(kpis, "ingresos_brutos", lambda *a, **k: 0)
    monkeypatch.setattr(kpis, "ventas_bazar", lambda *a, **k: 15000)
    monkeypatch.setattr(kpis, "cobros_de_transacciones", lambda db, tid, refs: {})

    respuesta = kpis.desglose_ingresos(
        periodo="dia", fecha=date(2026, 11, 20), year=None, month=None, pagina=1,
        por_pagina=100, current_user={"tenant_id": TENANT},
        db=_DbEjecutora([[], [pedido]]))

    bazar = next(f for f in respuesta["filas"] if f["fuente"] == "bazar")
    assert bazar["medio_pago"] == "Otro"
    assert bazar["cargado_por"] == "Carla Admin"
    assert bazar["monto"] == 15000
    assert respuesta["total_cuadre"] == 15000


def test_detalle_de_movimientos_trae_el_cobro_solo_en_ingresos_de_membresia(monkeypatch):
    filas = [
        SimpleNamespace(
            id=1, tipo="ingreso", categoria="membresia", monto=40000,
            descripcion="Suscripcion plan", referencia_tipo="suscripcion",
            referencia_id=9, fecha=date(2026, 11, 20), created_at=MOMENTO,
            alumno="Ana Pérez", plan="Plan Full"),
        SimpleNamespace(
            id=2, tipo="egreso", categoria="gasto_operativo", monto=5000,
            descripcion="Arriendo", referencia_tipo=None, referencia_id=None,
            fecha=date(2026, 11, 20), created_at=MOMENTO, alumno=None, plan=None),
    ]
    monkeypatch.setattr(finanzas, "cobros_de_transacciones", lambda db, tid, refs: {
        ("suscripcion", 9): {"medio_pago": "Tarjeta de crédito",
                             "cargado_por": "Pagó el alumno"},
    })

    movimientos = finanzas.listar_transacciones(
        tenant_id=None, mes=11, anio=2026, db=_DbEjecutora([filas]),
        current_user={"tenant_id": TENANT})

    ingreso, egreso = movimientos
    assert ingreso["alumno"] == "Ana Pérez" and ingreso["plan"] == "Plan Full"
    assert ingreso["medio_pago"] == "Tarjeta de crédito"
    assert ingreso["cargado_por"] == "Pagó el alumno"

    # Egreso (y cualquier movimiento que no sea ingreso de membresía): todo en None.
    assert egreso["alumno"] is None and egreso["plan"] is None
    assert egreso["medio_pago"] is None and egreso["cargado_por"] is None

    # Las claves de siempre siguen ahí y los montos no cambian.
    assert (ingreso["id"], ingreso["monto"], ingreso["referencia_tipo"]) == (1, 40000.0, "suscripcion")
    assert (egreso["id"], egreso["monto"], egreso["tipo"]) == (2, 5000.0, "egreso")
