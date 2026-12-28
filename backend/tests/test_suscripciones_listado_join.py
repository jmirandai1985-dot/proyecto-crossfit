"""`GET /suscripciones` resuelve el alumno y el plan, y filtra el recurrente (hallazgo #30).

PROBLEMA: el panel del cobro recurrente pedía `GET /suscripciones?estado=activo`
(la lista COMPLETA del box), filtraba `mp_preapproval_id` en el navegador y además
traía TODOS los alumnos (`GET /usuarios`) para cruzar el nombre. Con un padrón de
1000 alumnos eso es un panel de 1000 filas para mostrar tres.

AHORA:
  * cada fila trae `alumno_nombre`, `alumno_correo` y `plan_nombre` (JOIN con
    `usuarios` y `planes`), sin perder NINGUNA columna de `suscripciones`;
  * el filtro `?recurrente=true|false` corre en el SERVIDOR (sin el parámetro no
    se filtra nada: el comportamiento anterior queda igual).

Sin base: la sesión es un doble (`_SesionFalsa`) que registra entidades, joins y
filtros, y devuelve las filas pedidas. Los WHERE se verifican compilando las
expresiones reales de SQLAlchemy.

Correr (aislado, sin servidor ni suite completa):
    cd backend && py -3.12 -m pytest tests/test_suscripciones_listado_join.py -q --noconftest
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import suscripciones as api_suscripciones       # noqa: E402
from app.models.auditoria import Auditoria                      # noqa: E402
from app.models.pago import Pago                                # noqa: E402
from app.models.plan import Plan                                # noqa: E402
from app.models.suscripcion import (                            # noqa: E402
    EstadoSuscripcion, Suscripcion,
)
from app.models.usuario import Usuario                           # noqa: E402

TENANT = 1


class _Consulta:
    """Cadena de query de mentira que registra lo que el endpoint arma."""

    def __init__(self, filas, registro):
        self._filas = filas
        self._registro = registro

    def outerjoin(self, entidad, _condicion):
        self._registro["joins"].append(entidad)
        return self

    def filter(self, *args, **kwargs):
        self._registro["filtros"].extend(args)
        return self

    def order_by(self, *args, **kwargs):
        self._registro["order_by"].extend(args)
        return self

    def all(self):
        return self._filas


class _ConsultaVacia:
    """Query de apoyo (pago aprobado, auditoría del alta, nombres): vacía.

    No se registra: no forma parte del listado (`joins`/`filtros` son los del
    listado de suscripciones) y devuelve cero filas.
    """

    def outerjoin(self, *args, **kwargs):
        return self

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        return []


class _SesionFalsa:
    def __init__(self, filas):
        self.filas = filas
        self.registro = {"entidades": [], "joins": [], "filtros": [],
                         "order_by": []}

    def query(self, *entidades):
        modelos = {getattr(e, "class_", e) for e in entidades}
        # Las consultas por lote que alimentan "Cargado por / Monto / Medio /
        # Origen" (`services/origen_suscripcion.py`) no son el listado.
        if Pago in modelos or Auditoria in modelos or modelos == {Usuario}:
            return _ConsultaVacia()
        self.registro["entidades"].extend(entidades)
        return _Consulta(self.filas, self.registro)


def _admin():
    return {"usuario_id": 1, "tenant_id": TENANT, "rol": "admin"}


def _suscripcion(estado=EstadoSuscripcion.activo, preapproval="preap-1"):
    ahora = datetime.now(timezone.utc)
    return Suscripcion(
        id=88, tenant_id=TENANT, usuario_id=55, plan_id=3, estado=estado,
        creditos_totales=8, creditos_disponibles=5, fecha_inicio=ahora,
        fecha_expiracion=ahora + timedelta(days=30),
        mp_preapproval_id=preapproval, mp_estado="authorized",
        es_compra_emergencia=False, puede_comprar_emergencia=True)


def _filas():
    return [(_suscripcion(), "Alumna Test", "alumna@test.com", "Plan Mensual")]


def _sql(filtros):
    return " AND ".join(str(filtro.compile(compile_kwargs={"literal_binds": True}))
                        for filtro in filtros)


def test_la_fila_trae_alumno_y_plan_sin_perder_columnas():
    sesion = _SesionFalsa(_filas())

    respuesta = api_suscripciones.listar_suscripciones(
        db=sesion, current_user=_admin())

    assert len(respuesta) == 1
    fila = respuesta[0]
    assert fila["alumno_nombre"] == "Alumna Test"
    assert fila["alumno_correo"] == "alumna@test.com"
    assert fila["plan_nombre"] == "Plan Mensual"
    # Compatibilidad: TODAS las columnas del modelo siguen ahí, con su valor.
    for columna in Suscripcion.__table__.columns:
        assert columna.name in fila, f"falta la columna {columna.name}"
    assert fila["estado"] == "activo"
    assert fila["id"] == 88 and fila["usuario_id"] == 55
    assert fila["mp_preapproval_id"] == "preap-1"


def test_hace_join_con_usuarios_y_planes():
    sesion = _SesionFalsa(_filas())

    api_suscripciones.listar_suscripciones(db=sesion, current_user=_admin())

    assert sesion.registro["joins"] == [Usuario, Plan]
    assert Suscripcion in sesion.registro["entidades"]
    assert sesion.registro["order_by"], "el listado mantiene su orden"


def test_la_fila_suma_como_se_cargo_el_plan():
    """Los campos opcionales de `OrigenSuscripcionOut` viajan en cada fila.

    Sin pago aprobado ni auditoría de alta no se adivina: `origen` es `sin_dato`
    y los datos quedan vacíos (la ficha pinta "Sin dato" / "Sin cobro registrado").
    """
    sesion = _SesionFalsa(_filas())

    fila = api_suscripciones.listar_suscripciones(
        db=sesion, current_user=_admin())[0]

    for clave in ("cargado_por_nombre", "cargado_en", "monto_clp",
                  "medio_pago", "origen", "en_cola"):
        assert clave in fila, f"falta la clave {clave}"
    assert fila["origen"] == "sin_dato"
    assert fila["cargado_por_nombre"] is None
    assert fila["monto_clp"] is None
    assert fila["medio_pago"] is None
    assert fila["en_cola"] is False


@pytest.mark.parametrize("recurrente", [None, True, False])
def test_el_filtro_de_recurrente(recurrente):
    """`recurrente=true` ⇒ sólo con `mp_preapproval_id`; `false` ⇒ sólo sin él."""
    sesion = _SesionFalsa(_filas())

    api_suscripciones.listar_suscripciones(
        db=sesion, current_user=_admin(), recurrente=recurrente)

    texto = _sql(sesion.registro["filtros"])
    assert "suscripciones.tenant_id = 1" in texto
    if recurrente is None:
        assert "mp_preapproval_id" not in texto, "sin parámetro no se filtra"
    elif recurrente is True:
        assert "suscripciones.mp_preapproval_id IS NOT NULL" in texto
    else:
        assert "suscripciones.mp_preapproval_id IS NULL" in texto


def test_los_filtros_de_antes_siguen_funcionando():
    sesion = _SesionFalsa(_filas())

    api_suscripciones.listar_suscripciones(
        db=sesion, current_user=_admin(), usuario_id=55, estado="activo")

    texto = _sql(sesion.registro["filtros"])
    assert "suscripciones.usuario_id = 55" in texto
    assert "suscripciones.estado = 'activo'" in texto


def test_una_fila_sin_alumno_o_plan_no_rompe():
    """El JOIN es LEFT: si el usuario/plan se borró, la fila sale con `None`."""
    sesion = _SesionFalsa([(_suscripcion(), None, None, None)])

    respuesta = api_suscripciones.listar_suscripciones(
        db=sesion, current_user=_admin())

    assert respuesta[0]["alumno_nombre"] is None
    assert respuesta[0]["plan_nombre"] is None


def test_el_endpoint_serializa_la_fila_a_json():
    """Las fechas y el enum tienen que salir como JSON (sin `response_model`)."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.core.dependencies import get_current_admin
    from app.db.database import get_db

    app = FastAPI()
    app.include_router(api_suscripciones.router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: _SesionFalsa(_filas())
    app.dependency_overrides[get_current_admin] = _admin

    respuesta = TestClient(app).get("/api/v1/suscripciones?recurrente=true")

    assert respuesta.status_code == 200, respuesta.text
    fila = respuesta.json()[0]
    assert fila["alumno_nombre"] == "Alumna Test"
    assert fila["plan_nombre"] == "Plan Mensual"
    assert fila["estado"] == "activo"
    assert isinstance(fila["fecha_expiracion"], str)
