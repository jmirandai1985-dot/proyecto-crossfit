"""Integración de las tarjetas que tocan DINERO: Ingreso del mes y Membresías.

No usa red ni base real: la sesión es un doble que devuelve las filas ya
"consultadas" y se ejecutan las funciones REALES del servicio (serialización de
`pagos_del_dia`, agrupación por día y ranking). Así se valida el camino
completo —fila de `pagos` → respuesta del endpoint— sin depender de que el
servidor de test esté levantado.

También fija que los tres endpoints nuevos existen bajo `/admin` y exigen el
token de ADMINISTRADOR (el `tenant_id` sale del token, nunca de un parámetro).

Correr aislado:
    cd backend && py -3.12 -m pytest tests/test_ingreso_mes_integracion.py -q --noconftest
"""
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import admin as api_admin                 # noqa: E402
from app.core.dependencies import get_current_admin       # noqa: E402
from app.services import dashboard_admin as svc          # noqa: E402

ENERO = datetime(2020, 1, 3, 14, 0, tzinfo=timezone.utc)


class _Consulta:
    """Doble de `Query`: acepta la cadena de llamadas y devuelve las filas dadas."""

    def __init__(self, filas):
        self.filas = filas

    def outerjoin(self, *args, **kwargs):
        return self

    def join(self, *args, **kwargs):
        return self

    def select_from(self, *args, **kwargs):
        return self

    def filter(self, *args, **kwargs):
        return self

    def group_by(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def all(self):
        return list(self.filas)


class _Sesion:
    """Sesión de mentira: cada query devuelve las mismas filas preparadas."""

    def __init__(self, filas):
        self.filas = filas

    def query(self, *modelos):
        return _Consulta(self.filas)


def _pago(**extra):
    datos = {
        "id": 1, "usuario_id": 3, "concepto": "membresia",
        "referencia_id": 55, "monto_clp": 40000, "estado": "aprobado",
        "pagado_en": ENERO,
        "created_at": ENERO,
        "metodo_pago": "visa", "tipo_pago": "credit_card",
    }
    datos.update(extra)
    return SimpleNamespace(**datos)


# ── Ingreso del mes: pagos → serialización → totales y serie diaria ─────────
def _solicitud(**extra):
    datos = {"id": 55, "tenant_id": 1, "alumno_id": 3, "plan_id": 2,
             "estado": "approved"}
    datos.update(extra)
    return SimpleNamespace(**datos)


def _alumno(**extra):
    datos = {"id": 3, "nombre": "Ana Pérez", "correo": "ana@box.cl"}
    datos.update(extra)
    return SimpleNamespace(**datos)


def _plan(**extra):
    datos = {"id": 2, "nombre": "Plan Full", "precio_clp": 40000}
    datos.update(extra)
    return SimpleNamespace(**datos)


def test_ingreso_del_mes_integra_membresia_y_bazar(monkeypatch):
    filas = [
        (_pago(id=1, concepto="membresia", referencia_id=55, monto_clp=40000),
         _solicitud(), _alumno(), _plan()),
        (_pago(id=2, concepto="bazar", referencia_id=77, monto_clp=15000),
         None, _alumno(), None),
    ]
    monkeypatch.setattr(
        svc, "suscripciones_por_pago",
        lambda db, tenant_id, ids: {1: SimpleNamespace(id=9, pago_id=1, estado="activo")})
    # `_cargar_pagos_mes` consulta también las suscripciones de los pagos
    # diferidos (2 columnas). La sesión falsa devuelve filas de 4, así que esa
    # consulta se sustituye igual que las otras dos.
    monkeypatch.setattr(svc, "suscripciones_por_pago_diferido", lambda *a, **k: {})
    monkeypatch.setattr(
        svc, "productos_por_pedido",
        lambda db, tenant_id, ids: {77: "Camiseta · Talla M"})

    resumen = svc.resumen_ingreso_mes(_Sesion(filas), 1, anio=2020, mes=1)

    # El total del mes es la suma de los cobros APROBADOS (membresía + Bazar).
    assert resumen["total_clp"] == 55000
    assert resumen["total_membresia_clp"] == 40000
    assert resumen["total_bazar_clp"] == 15000
    assert resumen["cantidad"] == 2
    # Cada día del mes viaja con su total (31 días de enero).
    assert len(resumen["dias"]) == 31
    dia = next(d for d in resumen["dias"] if d["fecha"] == "2020-01-03")
    assert dia == {"fecha": "2020-01-03", "total_clp": 55000, "cantidad": 2}
    # La fila conserva el origen: el panel distingue plan de Bazar.
    assert [p["origen"] for p in resumen["pagos"]] == ["membresia", "bazar"]
    assert resumen["pagos"][1]["producto"] == "Camiseta · Talla M"


def test_ingreso_del_mes_sin_pagos_devuelve_cero_no_un_error(monkeypatch):
    monkeypatch.setattr(svc, "suscripciones_por_pago", lambda *a, **k: {})
    monkeypatch.setattr(svc, "suscripciones_por_pago_diferido", lambda *a, **k: {})
    monkeypatch.setattr(svc, "productos_por_pedido", lambda *a, **k: {})

    resumen = svc.resumen_ingreso_mes(_Sesion([]), 1, anio=2020, mes=1)

    assert resumen["total_clp"] == 0
    assert resumen["cantidad"] == 0
    assert len(resumen["dias"]) == 31
    assert all(d["total_clp"] == 0 for d in resumen["dias"])


# ── Membresías del mes: fuente ÚNICA `membresias_vendidas` ──────────────────
class _ResultadoMembresias:
    def __init__(self, filas=None, escalar=None):
        self._filas = filas or []
        self._escalar = escalar

    def fetchall(self):
        return self._filas

    def scalar(self):
        return self._escalar


class _SesionMembresias:
    """Sesión falsa: `membresias_vendidas` pide filas y `cargas_sin_cobro` un COUNT."""

    def __init__(self, filas, cargas=0):
        self.filas = filas
        self.cargas = cargas
        self.consultas = []

    def execute(self, sentencia, params=None):
        texto = str(sentencia)
        self.consultas.append((texto, dict(params or {})))
        if "SELECT COUNT(*) AS n" in texto:   # cargas_sin_cobro
            return _ResultadoMembresias(escalar=self.cargas)
        return _ResultadoMembresias(filas=self.filas)


def _fila_venta(plan_id, nombre, monto, *, alumno="Ana Pérez", precio=40000,
                dia="2026-01-10"):
    return SimpleNamespace(
        fecha=date.fromisoformat(dia),
        created_at=datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc),
        monto=monto, plan_id=plan_id, plan_nombre=nombre, precio_lista=precio,
        alumno=alumno, origen="Alta manual")


def test_membresias_del_mes_cuenta_transacciones_y_suma_cargas_aparte():
    filas = [
        _fila_venta(2, "Plan Full", 40000),
        _fila_venta(2, "Plan Full", 40000, alumno="Beto Díaz"),
        _fila_venta(6, "Plan Básico", 25000, precio=25000),
    ]
    db = _SesionMembresias(filas, cargas=4)

    resultado = svc.ranking_planes_mes(db, 1, anio=2020, mes=1)

    assert resultado["total_altas"] == 3
    assert resultado["monto"] == 105000.0
    assert [p["plan_nombre"] for p in resultado["planes"]] == ["Plan Full", "Plan Básico"]
    assert resultado["planes"][0]["altas"] == 2
    assert resultado["planes"][0]["total_clp"] == 80000
    assert resultado["planes"][0]["porcentaje"] == 66.7
    # Las cargas sin cobro son una línea APARTE: informan y NO suman al total.
    assert resultado["cargas_sin_cobro"] == 4
    assert "WITH tx_plan AS (" in db.consultas[0][0]



# ── MRR: integración consulta + agregación, con plan de prueba excluido ─────
def test_mrr_integra_y_excluye_planes_de_prueba():
    filas = [
        (SimpleNamespace(id=10, usuario_id=3),
         _plan(id=2, nombre="Plan Full", precio_clp=40000)),
        (SimpleNamespace(id=11, usuario_id=4),
         _plan(id=5, nombre="Prueba", precio_clp=1500)),
        (SimpleNamespace(id=12, usuario_id=3),
         _plan(id=6, nombre="Plan Básico", precio_clp=25000)),
    ]

    hoy = svc.hoy_santiago()
    resultado = svc.mrr_por_plan(_Sesion(filas), 1, fecha=hoy)

    assert resultado["fecha"] == hoy.isoformat()
    assert resultado["alumnos"] == 2          # dos planes vigentes del alumno 3
    assert resultado["total_clp"] == 65000    # Plan Full + Plan Básico
    assert [p["plan_nombre"] for p in resultado["planes"]] == [
        "Plan Full", "Plan Básico"]
    assert resultado["actual"] == {
        "total_clp": 65000, "alumnos": 2, "fecha_corte": hoy.isoformat()}
    assert "mes_anterior" not in resultado
    assert "variacion_clp" not in resultado
    assert "variacion_pct" not in resultado


# ── Contrato: rutas nuevas y guard de ADMIN ─────────────────────────────────
def test_los_endpoints_existen_y_exigen_admin():
    rutas = {r.path: r for r in api_admin.router.routes}
    for path in ("/ingreso-mes", "/membresias-mes", "/mrr",
                 "/alumnos-activos", "/ocupacion-mes"):
        assert path in rutas, f"falta la ruta {path}"
        dependencias = [d.call for d in rutas[path].dependant.dependencies]
        assert get_current_admin in dependencias, (
            f"{path} debe exigir el token de administrador")

    assert "fecha" in {p.name for p in rutas["/mrr"].dependant.query_params}, (
        "/mrr debe aceptar la fecha de corte opcional")


def test_mrr_pasa_la_fecha_de_hoy_al_servicio(monkeypatch):
    visto = {}
    hoy = svc.hoy_santiago()

    def falso(db, tenant_id, fecha=None):
        visto.update(tenant_id=tenant_id, fecha=fecha)
        return {"ok": True}

    monkeypatch.setattr(svc, "mrr_por_plan", falso)

    respuesta = api_admin.mrr(
        fecha=hoy, db=object(), current_user={"tenant_id": 7})

    assert respuesta == {"ok": True}
    assert visto == {"tenant_id": 7, "fecha": hoy}


def test_mrr_rechaza_una_fecha_pasada_con_mensaje_claro():
    with pytest.raises(HTTPException) as error:
        api_admin.mrr(
            fecha=svc.hoy_santiago() - timedelta(days=1), db=object(),
            current_user={"tenant_id": 7})

    assert error.value.status_code == 400
    assert "snapshot de créditos" in error.value.detail

