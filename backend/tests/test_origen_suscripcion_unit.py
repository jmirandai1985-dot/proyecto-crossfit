"""`services/origen_suscripcion.py`: cómo se cargó cada plan de la ficha (UNITARIO).

Reglas aprobadas (Resumen "Planes activos" + Membresías "Suscripciones registradas"):
pago manual, pago de Mercado Pago, cortesía de $0, traspaso sin pago, plan
extendido, alta sin cobro, plan en cola, "sin dato" y el respaldo en la auditoría
del alta. La auditoría y los nombres se resuelven UNA vez por lote (sin N+1).

Correr (aislado, sin base ni servidor):
    cd backend && py -3.12 -m pytest tests/test_origen_suscripcion_unit.py -q --noconftest
"""
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services import origen_suscripcion as svc  # noqa: E402
from app.utils.santiago import SANTIAGO  # noqa: E402

HOY = date(2026, 12, 28)
TENANT = 1


def _sus(sus_id=1, *, inicio=None, created_at=None, aprobado_por=None):
    """Suscripción mínima: sólo lo que lee el servicio."""
    return SimpleNamespace(
        id=sus_id,
        fecha_inicio=(inicio if inicio is not None
                      else datetime(2026, 12, 1, 12, 0, tzinfo=SANTIAGO)),
        fecha_expiracion=datetime(2027, 1, 1, 23, 59, tzinfo=SANTIAGO),
        created_at=(created_at if created_at is not None
                    else datetime(2026, 12, 1, 12, 0, tzinfo=SANTIAGO)),
        aprobado_por=aprobado_por,
        pago_id=None,
    )


def _pago(*, origen="manual_admin", monto=51000, tipo="transferencia",
          metodo=None, concepto="membresia"):
    """`Pago` de mentira con lo que leen `es_cobro_manual`, `es_cortesia` y el medio."""
    return SimpleNamespace(
        id=1, origen=origen, proveedor=origen, monto_clp=monto,
        tipo_pago=tipo,
        metodo_pago=(metodo if metodo is not None else tipo),
        concepto=concepto, estado="aprobado", registrado_por=None,
        detalle_json=None,
    )


class _Consulta:
    def __init__(self, filas):
        self._filas = filas

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        return list(self._filas)


class _SesionFalsa:
    """Sesión de mentira: devuelve las filas por nombre de modelo y anota cada query."""

    def __init__(self, por_modelo=None):
        self.por_modelo = por_modelo or {}
        self.consultas = []

    def query(self, *entidades):
        modelo = getattr(entidades[0], "class_", entidades[0])
        nombre = getattr(modelo, "__name__", str(modelo))
        self.consultas.append(nombre)
        return _Consulta(self.por_modelo.get(nombre, []))


# ── 1. La función pura: cada caso del diseño ───────────────────────────────────
def test_pago_manual_por_transferencia():
    datos = svc.datos_origen(
        _sus(), _pago(), nombre_registrado_por="Carla Admin", hoy=HOY)

    assert datos == {
        "cargado_por_nombre": "Carla Admin",
        "cargado_en": date(2026, 12, 1),
        "monto_clp": 51000,
        "medio_pago": "transferencia",
        "origen": "carga_manual",
        "en_cola": False,
    }


def test_pago_en_la_app_por_mercado_pago():
    pago = _pago(origen="mercadopago", tipo="credit_card", metodo="visa")

    datos = svc.datos_origen(
        _sus(), pago, nombre_registrado_por="No se usa", hoy=HOY)

    assert datos["origen"] == "pago_app"
    assert datos["medio_pago"] == "mercadopago"
    assert datos["cargado_por_nombre"] == "Pago en la app", (
        "lo pagó el alumno en la app: no hay administrador que lo cargara")
    assert datos["monto_clp"] == 51000


def test_cortesia_de_valor_cero():
    pago = _pago(monto=0, tipo="cortesia", metodo="cortesia")

    datos = svc.datos_origen(
        _sus(), pago, nombre_registrado_por="Carla Admin", hoy=HOY)

    assert datos["origen"] == "cortesia"
    assert datos["medio_pago"] == "cortesia", "la ficha lo pinta \"No aplica\""
    assert datos["monto_clp"] == 0, "la cortesía se muestra como $0"
    assert datos["cargado_por_nombre"] == "Carla Admin"


def test_medio_manual_sale_de_metodo_pago_si_no_hay_tipo():
    pago = _pago(tipo=None, metodo="Efectivo")

    datos = svc.datos_origen(_sus(), pago, hoy=HOY)

    assert datos["medio_pago"] == "efectivo"
    assert datos["origen"] == "carga_manual"


def test_medio_manual_desconocido_no_se_inventa():
    pago = _pago(tipo="paga_despues", metodo="otra_cosa")

    datos = svc.datos_origen(_sus(), pago, hoy=HOY)

    assert datos["medio_pago"] is None
    assert datos["origen"] == "carga_manual"


def test_traspaso_sin_pago_manda_la_auditoria():
    datos = svc.datos_origen(
        _sus(), None, accion_auditoria="cargar_plan_existente",
        nombre_auditoria="Carla Admin", hoy=HOY)

    assert datos["origen"] == "traspaso_boxmagic"
    assert datos["monto_clp"] is None, "sin Pago no hay monto cobrado"
    assert datos["medio_pago"] is None
    assert datos["cargado_por_nombre"] == "Carla Admin"


def test_plan_extendido_y_alta_sin_cobro():
    extendido = svc.datos_origen(
        _sus(), None, accion_auditoria="cargar_plan_extendido", hoy=HOY)
    sin_cobro = svc.datos_origen(
        _sus(), None, accion_auditoria=svc.ACCION_ALTA_SIN_DETALLE, hoy=HOY)

    assert extendido["origen"] == "plan_extendido"
    assert sin_cobro["origen"] == "carga_sin_cobro"


def test_carga_manual_sin_pago_por_auditoria():
    con_cobro = svc.datos_origen(
        _sus(), None, accion_auditoria="cargar_plan_con_cobro", hoy=HOY)
    diferido = svc.datos_origen(
        _sus(), None, accion_auditoria="cargar_plan_pago_diferido", hoy=HOY)

    assert con_cobro["origen"] == "carga_manual"
    assert diferido["origen"] == "carga_manual"


def test_sin_pago_ni_auditoria_es_sin_dato():
    datos = svc.datos_origen(_sus(), None, hoy=HOY)

    assert datos["origen"] == "sin_dato"
    assert datos["cargado_por_nombre"] is None
    assert datos["monto_clp"] is None
    assert datos["medio_pago"] is None


def test_en_cola_cuando_el_inicio_es_futuro():
    futura = _sus(inicio=datetime(2027, 1, 5, 0, 0, tzinfo=SANTIAGO))

    assert svc.datos_origen(_sus(), None, hoy=HOY)["en_cola"] is False
    assert svc.datos_origen(futura, None, hoy=HOY)["en_cola"] is True


def test_cargado_en_y_en_cola_leen_el_dia_de_chile():
    # 02:00 UTC del 2 de diciembre = 23:00 del 1 de diciembre en Chile;
    # 02:00 UTC del 2 de enero = 23:00 del 1 de enero (todavía no parte).
    sus = _sus(
        inicio=datetime(2027, 1, 2, 2, 0, tzinfo=timezone.utc),
        created_at=datetime(2026, 12, 2, 2, 0, tzinfo=timezone.utc))

    datos = svc.datos_origen(sus, None, hoy=HOY)

    assert datos["cargado_en"] == date(2026, 12, 1)
    assert datos["en_cola"] is True, "su inicio (día de Chile) todavía no llega"


# ── 2. La auditoría del alta y los nombres: UNA consulta por lote ──────────────
def test_auditoria_toma_el_ultimo_alta_y_descarta_acciones_ajenas():
    sesion = _SesionFalsa({"Auditoria": [
        (9, 4, "CREATE", {"accion": "cargar_plan_existente"}),
        # Una acción de otra naturaleza colada como CREATE no explica el origen.
        (9, 4, "CREATE", {"accion": "recarga_ciclo"}),
        (9, 5, "CREATE", {"accion": "cargar_plan_con_cobro"}),
        # Alta sin `detalle.accion` (mesón): hay auditoría, flujo sin distinguir.
        (10, 6, "CREATE", {"usuario_id": 3}),
    ]})

    auditorias = svc.auditorias_de_origen(sesion, TENANT, [9, 10])

    assert auditorias[9] == ("cargar_plan_con_cobro", 5), "gana la última alta"
    assert auditorias[10] == (svc.ACCION_ALTA_SIN_DETALLE, 6)
    assert sesion.consultas == ["Auditoria"], "una sola consulta para todas"


def test_lote_completo_sin_n_mas_uno():
    """Dos planes: uno con pago manual y otro traspaso sin pago (+ nombres)."""
    con_pago = _sus(1)
    traspaso = _sus(2, aprobado_por=7)
    sesion = _SesionFalsa({
        "Auditoria": [
            (1, 7, "CREATE", {"accion": "cargar_plan_con_cobro"}),
            (2, 7, "CREATE", {"accion": "cargar_plan_existente"}),
        ],
        "Usuario": [(7, "Carla Admin")],
    })

    origenes = svc.origenes_por_suscripcion(
        sesion, TENANT, [con_pago, traspaso],
        {1: (_pago(monto=51000), "Carla Admin")}, hoy=HOY)

    assert origenes[1]["origen"] == "carga_manual"
    assert origenes[1]["monto_clp"] == 51000
    assert origenes[1]["medio_pago"] == "transferencia"
    assert origenes[1]["cargado_por_nombre"] == "Carla Admin"
    assert origenes[2]["origen"] == "traspaso_boxmagic"
    assert origenes[2]["monto_clp"] is None
    assert origenes[2]["cargado_por_nombre"] == "Carla Admin", (
        "sin Pago el nombre sale de la auditoría (o de `aprobado_por`)")
    assert sesion.consultas.count("Auditoria") == 1
    assert sesion.consultas.count("Usuario") == 1


def test_sin_pago_el_nombre_sale_de_aprobado_por():
    sus = _sus(3, aprobado_por=8)
    sesion = _SesionFalsa({"Usuario": [(8, "Carla Admin")]})

    origenes = svc.origenes_por_suscripcion(sesion, TENANT, [sus], {}, hoy=HOY)

    assert origenes[3]["cargado_por_nombre"] == "Carla Admin", (
        "un plan aprobado sin `Pago` muestra quién lo aprobó")
    assert origenes[3]["origen"] == "sin_dato", "sin auditoría no se adivina el origen"


def test_sin_suscripciones_no_consulta_nada():
    sesion = _SesionFalsa()

    assert svc.origenes_por_suscripcion(sesion, TENANT, [], {}, hoy=HOY) == {}
    assert sesion.consultas == []

