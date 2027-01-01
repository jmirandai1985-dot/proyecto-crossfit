"""Objeto UNIFORME de descuento de un plan/cobro (sin BD ni red).

Qué fija este archivo (decision 2026-12)
----------------------------------------
  A. `descuento_cobro.objeto_descuento` se arma DESDE EL `Pago` aprobado:
     * plan sin `Pago` -> origen `ninguno`, `sin_cobro=True`, descuento 0
       (NO se inventa un 100 % de descuento);
     * cortesia real (`Pago` de $0 con medio `cortesia`) -> origen `cortesia`,
       descuento 100 %;
     * cobro manual con descuento -> origen `manual` y % exacto con
       `porcentaje_desde_precios` (caso Tamara: 51.000 / 40.000 = 21,5686 %);
     * pago online con promocion (F2/referido) -> origen `promo`;
     * pago con descuento que no es manual ni promo -> origen `porcentaje_vigente`;
     * pagos diferidos (el `Pago` que cierra la deuda no guarda lista ni
       descuento): se resuelve al leer con la lista del PLAN y lo cobrado del
       `Pago`, sin tocar datos historicos.
  B. La vigencia del convenio informativo sale del plan EN CURSO
     (`plan_vencimiento`): estado `activo` + ya empezo + no vencio; un plan en
     cola (fecha_inicio futura) no extiende la vigencia.

Correr (aislado, desde backend):
    ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest tests/test_descuento_cobro_unit.py -q --noconftest
"""
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy.dialects import postgresql

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services import descuento_cobro, plan_vencimiento  # noqa: E402

TENANT = 1
HOY = date(2026, 12, 18)


def _sql(expr) -> str:
    return str(expr.compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def _pago(**extra):
    """`Pago` de mentira con lo que mira el objeto uniforme."""
    datos = dict(
        id=1, concepto="membresia", referencia_tipo="suscripcion",
        monto_clp=0, origen="manual_admin", metodo_pago="transferencia",
        tipo_pago="transferencia", estado_detalle="manual_admin",
        precio_lista_clp=None, descuento_clp=None, detalle_json={},
    )
    datos.update(extra)
    return SimpleNamespace(**datos)


# ── A. Objeto uniforme ────────────────────────────────────────────────────────
def test_a1_plan_sin_pago_es_sin_cobro_sin_descuento():
    objeto = descuento_cobro.objeto_descuento(51000, None)
    assert objeto == {
        "precio_lista_clp": 51000,
        "descuento_clp": 0,
        "descuento_pct": 0.0,
        "cobrado_clp": 0,
        "origen": descuento_cobro.ORIGEN_NINGUNO,
        "sin_cobro": True,
    }
    # El helper publico dice lo mismo (plan con pago_id NULL).
    assert descuento_cobro.objeto_sin_cobro(33000)["sin_cobro"] is True


def test_a2_cobro_manual_con_descuento_caso_tamara():
    """Caso real (usuario 685, susc 2509, pago 45): lista 51.000, cobrado 40.000."""
    pago = _pago(
        monto_clp=40000, precio_lista_clp=51000, descuento_clp=11000,
        origen="manual_admin", metodo_pago="transferencia",
        detalle_json={"descuento_pct": 21.5686, "descuento_guardado": True},
    )
    objeto = descuento_cobro.objeto_descuento(51000, pago)
    assert objeto["origen"] == descuento_cobro.ORIGEN_MANUAL
    assert objeto["sin_cobro"] is False
    assert objeto["precio_lista_clp"] == 51000
    assert objeto["descuento_clp"] == 11000
    assert objeto["cobrado_clp"] == 40000
    assert abs(objeto["descuento_pct"] - 21.5686) < 0.0001


def test_a3_cobro_manual_sin_descuento_no_tiene_origen():
    pago = _pago(monto_clp=60000, precio_lista_clp=60000, descuento_clp=0)
    objeto = descuento_cobro.objeto_descuento(60000, pago)
    assert objeto["origen"] == descuento_cobro.ORIGEN_NINGUNO
    assert objeto["sin_cobro"] is False
    assert objeto["descuento_clp"] == 0 and objeto["descuento_pct"] == 0.0
    assert objeto["cobrado_clp"] == 60000


def test_a4_cortesia_real_es_100_por_ciento():
    pago = _pago(monto_clp=0, precio_lista_clp=60000, descuento_clp=60000,
                 metodo_pago="cortesia", tipo_pago="cortesia",
                 estado_detalle="cortesia_admin",
                 detalle_json={"es_cortesia": True, "descuento_pct": 100.0})
    objeto = descuento_cobro.objeto_descuento(60000, pago)
    assert objeto["origen"] == descuento_cobro.ORIGEN_CORTESIA
    assert objeto["sin_cobro"] is False
    assert objeto["precio_lista_clp"] == 60000
    assert objeto["descuento_clp"] == 60000
    assert objeto["descuento_pct"] == 100.0
    assert objeto["cobrado_clp"] == 0


def test_a4b_cortesia_se_reconoce_por_la_regla_unica_aunque_falte_detalle_json():
    """`es_pago_cortesia` (shared.estados): monto 0 + medio `cortesia`."""
    pago = _pago(monto_clp=0, precio_lista_clp=60000, descuento_clp=60000,
                 metodo_pago="cortesia", tipo_pago=None, estado_detalle=None,
                 detalle_json=None)
    objeto = descuento_cobro.objeto_descuento(60000, pago)
    assert objeto["origen"] == descuento_cobro.ORIGEN_CORTESIA
    assert objeto["descuento_pct"] == 100.0


def test_a5_pago_online_con_promocion_es_promo():
    pago = _pago(monto_clp=48000, precio_lista_clp=60000, descuento_clp=12000,
                 origen="mercadopago", metodo_pago="visa", tipo_pago="credit_card")
    objeto = descuento_cobro.objeto_descuento(60000, pago, es_promo=True)
    assert objeto["origen"] == descuento_cobro.ORIGEN_PROMO
    assert objeto["descuento_clp"] == 12000
    assert objeto["cobrado_clp"] == 48000
    assert objeto["descuento_pct"] == 20.0


def test_a6_pago_online_con_descuento_sin_promocion_es_porcentaje_vigente():
    pago = _pago(monto_clp=50000, precio_lista_clp=60000, descuento_clp=10000,
                 origen="mercadopago", metodo_pago="visa")
    objeto = descuento_cobro.objeto_descuento(60000, pago, es_promo=False)
    assert objeto["origen"] == descuento_cobro.ORIGEN_PORCENTAJE_VIGENTE
    assert objeto["descuento_clp"] == 10000
    assert objeto["cobrado_clp"] == 50000


def test_a7_checkout_pro_con_matricula_no_ensucia_lo_cobrado_del_plan():
    """En MP `monto_clp` incluye la matricula; el descuento es solo del plan."""
    pago = _pago(monto_clp=70000, precio_lista_clp=60000, descuento_clp=10000,
                 origen="mercadopago", metodo_pago="visa")
    objeto = descuento_cobro.objeto_descuento(60000, pago, es_promo=True)
    assert objeto["precio_lista_clp"] == 60000
    assert objeto["descuento_clp"] == 10000
    assert objeto["cobrado_clp"] == 50000, "cobrado del PLAN, sin la matricula"


def test_a8_pago_diferido_que_cierra_la_deuda_se_resuelve_al_leer():
    """El `Pago` de la deuda (migracion 106) no guarda lista ni descuento."""
    # Impago: todavia no hay Pago -> sin cobro (no es un 100 % de descuento).
    assert descuento_cobro.objeto_descuento(60000, None)["sin_cobro"] is True

    # Pagado con descuento fijado al cargar el plan (saldo 45.000 de una lista 60.000).
    pago = _pago(concepto="pago_diferido", referencia_tipo="pago_diferido",
                 monto_clp=45000, precio_lista_clp=None, descuento_clp=None,
                 origen="mercadopago", metodo_pago=None, tipo_pago=None,
                 estado_detalle="approved")
    objeto = descuento_cobro.objeto_descuento(60000, pago)
    assert descuento_cobro.es_pago_diferido(pago) is True
    assert objeto["origen"] == descuento_cobro.ORIGEN_MANUAL
    assert objeto["precio_lista_clp"] == 60000
    assert objeto["descuento_clp"] == 15000
    assert objeto["cobrado_clp"] == 45000
    assert objeto["descuento_pct"] == 25.0
    assert objeto["sin_cobro"] is False

    # Pagado al precio de lista -> sin descuento.
    pago_lleno = _pago(concepto="pago_diferido", referencia_tipo="pago_diferido",
                       monto_clp=60000, origen="mercadopago")
    lleno = descuento_cobro.objeto_descuento(60000, pago_lleno)
    assert lleno["origen"] == descuento_cobro.ORIGEN_NINGUNO
    assert lleno["descuento_clp"] == 0
    assert lleno["cobrado_clp"] == 60000


def test_a9_el_descuento_guardado_en_el_pago_manda_sobre_la_resta():
    pago = _pago(monto_clp=55000, precio_lista_clp=60000, descuento_clp=5000)
    objeto = descuento_cobro.objeto_descuento(99000, pago)
    assert objeto["precio_lista_clp"] == 60000
    assert objeto["descuento_clp"] == 5000
    assert objeto["cobrado_clp"] == 55000
    assert objeto["descuento_pct"] == 8.3333


def test_a10_origenes_y_forma_del_objeto():
    assert set(descuento_cobro.ORIGENES) == {
        "manual", "porcentaje_vigente", "promo", "cortesia", "ninguno"}
    objeto = descuento_cobro.objeto_descuento(60000, None)
    assert set(objeto) == {
        "precio_lista_clp", "descuento_clp", "descuento_pct",
        "cobrado_clp", "origen", "sin_cobro"}


# ── B. Vigencia del convenio informativo: plan EN CURSO ───────────────────────
class _QueryFalsa:
    def __init__(self, filas=None):
        self.filas = filas if filas is not None else []
        self.filtros = []

    def join(self, *a, **k):
        return self

    def filter(self, *expr):
        self.filtros.extend(expr)
        return self

    def group_by(self, *a, **k):
        return self

    def order_by(self, *a, **k):
        return self

    def all(self):
        return list(self.filas)

    def first(self):
        return self.filas[0] if self.filas else None


class _SesionFalsa:
    def __init__(self, filas=None):
        self.filas = filas or []
        self.queries = []

    def query(self, *a, **k):
        q = _QueryFalsa(self.filas)
        self.queries.append(q)
        return q


def test_b1_el_plan_en_curso_exige_activo_y_haber_empezado():
    """`estado='activo'` + `fecha_inicio <= hoy <= fecha_expiracion`.

    El borde de abajo es lo que deja FUERA al plan en cola (fecha_inicio futura).
    """
    db = _SesionFalsa(filas=[(SimpleNamespace(id=3), SimpleNamespace())])
    fila = plan_vencimiento.suscripcion_en_curso(
        db, SimpleNamespace(id=7, tenant_id=TENANT), HOY)
    assert fila is not None
    sql = " && ".join(_sql(f) for f in db.queries[0].filtros)
    assert "suscripciones.estado = 'activo'" in sql
    assert "suscripciones.fecha_inicio" in sql
    assert "suscripciones.fecha_expiracion" in sql
    assert f"'{HOY.isoformat()}'" in sql


def test_b2_vencimiento_en_curso_lote_una_consulta_y_dia_chile():
    momento = datetime(2027, 1, 16, 1, 0, tzinfo=timezone.utc)
    db = _SesionFalsa(filas=[(7, momento)])
    res = plan_vencimiento.vencimiento_en_curso_lote(db, TENANT, [7, 8], hoy=HOY)
    assert res == {7: date(2027, 1, 15)}, "01:00 UTC del 16 ya es el 15 en Chile"
    assert len(db.queries) == 1, "una sola consulta para toda la página"
    sql = " && ".join(_sql(f) for f in db.queries[0].filtros)
    assert "suscripciones.tenant_id = 1" in sql
    assert "suscripciones.usuario_id IN (7, 8)" in sql
    assert "suscripciones.estado = 'activo'" in sql
    assert "suscripciones.fecha_inicio" in sql

    # Sin ids no consulta nada.
    db_vacia = _SesionFalsa()
    assert plan_vencimiento.vencimiento_en_curso_lote(db_vacia, TENANT, []) == {}
    assert db_vacia.queries == []


