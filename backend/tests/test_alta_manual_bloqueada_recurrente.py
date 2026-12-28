"""El alta MANUAL de un plan se bloquea si el alumno tiene un cobro recurrente vivo.

Hallazgo #22. `POST /suscripciones` es el alta manual del admin. Si el alumno
tiene una suscripción vinculada a un `preapproval` de Mercado Pago
(`mp_preapproval_id`) que todavía no está cerrada, darle ADEMÁS un plan a mano
deja dos cobros por el mismo plan: MP le sigue cobrando todos los meses.

Regla: 409 cuando la suscripción recurrente del alumno tiene
`mp_preapproval_id` y su estado NO es `vencido`, `inactiva` ni `rechazado`
(`pendiente` y `activo` bloquean).

Sin base y sin Mercado Pago: la sesión es un doble (`_SesionFalsa`) inyectada con
`dependency_overrides`, el admin lo pone el propio test y el rate limiter se
resetea entre casos.

Correr (aislado, sin servidor ni suite completa):
    cd backend && py -3.12 -m pytest tests/test_alta_manual_bloqueada_recurrente.py -q --noconftest
"""
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import suscripciones as api_suscripciones       # noqa: E402
from app.core.dependencies import get_current_admin             # noqa: E402
from app.core.rate_limit import limiter                         # noqa: E402
from app.db.database import get_db                              # noqa: E402
from app.models.suscripcion import EstadoSuscripcion, Suscripcion  # noqa: E402

TENANT = 1
ALUMNO = 55
PLAN = 3


class _Consulta:
    """Cadena de query de mentira: `filter(...).order_by(...).first()`.

    `filtros` guarda las expresiones que recibe `filter()` para poder compilarlas
    en un test (así se verifica el WHERE sin base de datos).
    """

    def __init__(self, resultado, filtros=None):
        self._resultado = resultado
        self.filtros = filtros if filtros is not None else []

    def filter(self, *args, **kwargs):
        self.filtros.extend(args)
        return self

    def order_by(self, *args, **kwargs):
        return self

    def with_for_update(self):
        return self

    def first(self):
        return self._resultado


class _SesionFalsa:
    """Sesión de mentira: sólo responde lo que el alta consulta.

    La PRIMERA consulta a `Suscripcion` es la del cobro recurrente (la guarda
    nueva corre antes que nada); las siguientes son la búsqueda de la
    suscripción "gemela" de la ventana de idempotencia.
    """

    def __init__(self, *, recurrente=None, gemela=None):
        self.recurrente = recurrente
        self.gemela = gemela
        self.consultas = []
        self.consultas_suscripcion = 0
        self.commits = 0

    def query(self, modelo):
        if modelo is Suscripcion:
            self.consultas_suscripcion += 1
            resultado = (self._recurrente_vivo() if self.consultas_suscripcion == 1
                         else self.gemela)
        else:
            resultado = None
        consulta = _Consulta(resultado)
        self.consultas.append(consulta)
        return consulta

    def _recurrente_vivo(self):
        """Imita el WHERE de `_cobro_recurrente_vivo` (estado abierto y con id de MP).

        El doble no filtra por SQL, así que aplica la MISMA regla del módulo: si el
        estado está cerrado, la fila no es "un cobro recurrente vivo". El WHERE real
        se verifica compilando la consulta (ver
        `test_la_busqueda_solo_mira_cobros_recurrentes_del_mismo_box`).
        """
        fila = self.recurrente
        if fila is None or not getattr(fila, "mp_preapproval_id", None):
            return None
        estado = getattr(fila.estado, "value", fila.estado)
        if estado in api_suscripciones.ESTADOS_RECURRENTE_CERRADO:
            return None
        return fila

    def add(self, _objeto):
        raise AssertionError("el alta no debe escribir nada cuando se bloquea")

    def flush(self):
        raise AssertionError("el alta no debe escribir nada cuando se bloquea")

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass

    def refresh(self, _objeto):
        pass


def _admin_falso():
    return {"usuario_id": 1, "tenant_id": TENANT, "rol": "admin",
            "correo": "admin@test.com", "nombre": "Admin"}


def _cliente(sesion):
    app = FastAPI()
    app.state.limiter = limiter
    app.include_router(api_suscripciones.router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: sesion
    app.dependency_overrides[get_current_admin] = _admin_falso
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def _cuota_limpia():
    """El alta es LIMIT_CRITICO (30/min) y todos los casos pegan al mismo endpoint."""
    limiter.reset()
    yield
    limiter.reset()


def _suscripcion_recurrente(estado=EstadoSuscripcion.activo):
    return Suscripcion(id=88, tenant_id=TENANT, usuario_id=ALUMNO, plan_id=PLAN,
                       estado=estado, mp_preapproval_id="preap-vivo")


def _body(**extra):
    datos = {"tenant_id": 999, "usuario_id": ALUMNO, "plan_id": PLAN}
    datos.update(extra)
    return datos


def test_alta_manual_409_si_el_cobro_recurrente_esta_vivo():
    sesion = _SesionFalsa(recurrente=_suscripcion_recurrente())

    respuesta = _cliente(sesion).post("/api/v1/suscripciones", json=_body())

    assert respuesta.status_code == 409, respuesta.text
    detalle = respuesta.json()["detail"]
    assert "#88" in detalle and "activo" in detalle
    assert "Cancela primero el cobro recurrente" in detalle
    # Ni una escritura: no nace una suscripción ni un ingreso.
    assert sesion.commits == 0


@pytest.mark.parametrize("estado", [EstadoSuscripcion.pendiente,
                                    EstadoSuscripcion.activo])
def test_los_estados_abiertos_bloquean(estado):
    sesion = _SesionFalsa(recurrente=_suscripcion_recurrente(estado))

    assert _cliente(sesion).post(
        "/api/v1/suscripciones", json=_body()).status_code == 409


@pytest.mark.parametrize("estado", [EstadoSuscripcion.vencido,
                                    EstadoSuscripcion.inactiva,
                                    EstadoSuscripcion.rechazado,
                                    EstadoSuscripcion.anulada])
def test_los_estados_cerrados_no_bloquean(estado):
    """La guarda NO frena: el alta sigue y el que corta es otra validación.

    Sin plan en el box, la siguiente parada es el 404 "Plan no encontrado": eso
    prueba que se pasó el control del cobro recurrente (que devuelve 409).
    """
    sesion = _SesionFalsa(recurrente=_suscripcion_recurrente(estado))

    respuesta = _cliente(sesion).post("/api/v1/suscripciones", json=_body())

    assert respuesta.status_code == 404
    assert respuesta.json()["detail"] == "Plan no encontrado"


def test_la_busqueda_solo_mira_cobros_recurrentes_del_mismo_box():
    """El WHERE: mismo box + mismo alumno + con `mp_preapproval_id` + estado abierto."""
    sesion = _SesionFalsa(recurrente=None)

    api_suscripciones._cobro_recurrente_vivo(sesion, TENANT, ALUMNO)

    filtros = [str(filtro.compile(compile_kwargs={"literal_binds": True}))
               for consulta in sesion.consultas for filtro in consulta.filtros]
    texto = " AND ".join(filtros)
    assert "suscripciones.tenant_id = 1" in texto
    assert "suscripciones.usuario_id = 55" in texto
    assert "suscripciones.mp_preapproval_id IS NOT NULL" in texto
    assert "estado NOT IN ('vencido', 'inactiva', 'rechazado', 'anulada')" in texto


def test_los_estados_cerrados_son_exactamente_cuatro():
    assert set(api_suscripciones.ESTADOS_RECURRENTE_CERRADO) == {
        "vencido", "inactiva", "rechazado", "anulada"}
    assert "activo" not in api_suscripciones.ESTADOS_RECURRENTE_CERRADO
    assert "pendiente" not in api_suscripciones.ESTADOS_RECURRENTE_CERRADO
