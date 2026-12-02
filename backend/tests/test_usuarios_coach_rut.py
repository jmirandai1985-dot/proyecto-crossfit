"""Alta de COACH: exige RUT real (misma regla que el alta de alumno) — AISLADO.

Contexto: el formulario de Coaches generaba un RUT falso `TEMP-1234567` para no
pedir el dato. Ahora el alta de coach exige el RUT real y valida su formato con
`app.utils.rut.validar_rut`, el MISMO módulo que usa el alta de alumno
(`api/v1/alumnos.py`); cualquier RUT que empiece con `TEMP-` se rechaza aunque
pudiera pasar el largo mínimo del schema.

SIN BD y SIN red: app mínima con el router REAL, `get_db` falsa (falla si algo
la consulta) y `get_current_admin` overrideado — mismo patrón que
`test_migracion_activacion_envio.py` / `test_activar_plan_manual.py`. El rechazo
ocurre por validación (Pydantic) o antes de la primera consulta, así que la
sesión nunca se usa.

Cubre:
  * POST de coach SIN RUT -> 422 (el campo es obligatorio);
  * POST de coach con RUT `TEMP-...` -> 422 con el mensaje explícito;
  * RE-ALTA de un coach dado de baja: el alta por RUT o correo del mismo box
    REACTIVA esa fila (mismo id, estado 'activo', datos y credenciales nuevos)
    sin crear otra;
  * alta con RUT o correo de un coach ACTIVO -> 409 y el registro no se toca;
  * RE-ALTA cruzada (RUT de la baja + correo de otra cuenta, o al revés) -> 409
    "Ya existe otra cuenta..." sin modificar la baja ni enviar correo;
  * IntegrityError al commitear la reactivación -> 409 (nunca 500) + rollback;
  * alta sin coincidencias -> crea la fila nueva como siempre.

    cd backend && py -3.12 -m pytest tests/test_usuarios_coach_rut.py -q --noconftest
"""
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy.exc import IntegrityError

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import usuarios as api_usuarios  # noqa: E402
from app.core.dependencies import get_current_admin, get_db  # noqa: E402
from app.core.rate_limit import limiter  # noqa: E402
from app.models.usuario import RolUsuario, Usuario  # noqa: E402
from app.services import email_service  # noqa: E402
from app.utils.rut import validar_rut  # noqa: E402

RUTA = "/api/v1/usuarios/"
TENANT = 1


def _rut_valido(cuerpo: str) -> str:
    """RUT con el dígito verificador correcto para un cuerpo dado."""
    for dv in "0123456789K":
        if validar_rut(f"{cuerpo}-{dv}"):
            return f"{cuerpo}-{dv}"
    raise AssertionError(f"sin DV válido para el cuerpo {cuerpo}")


class _SesionQueNoSeUsa:
    """El rechazo ocurre ANTES de consultar: si alguien toca la BD, el test falla."""

    def query(self, *args, **kwargs):
        raise AssertionError(
            "la validación del RUT del coach debe rechazar antes de consultar la BD")


class _ConsultaFalsa:
    def __init__(self, sesion):
        self._sesion = sesion

    def filter(self, *criterios):
        return self

    def order_by(self, *criterios):
        return self

    def first(self):
        return self._siguiente()

    def all(self):
        return self._siguiente()

    def _siguiente(self):
        if not self._sesion.resultados:
            raise AssertionError(
                "consulta inesperada: el test no fijó un resultado para ella")
        return self._sesion.resultados.pop(0)


class _SesionFalsa:
    """Sin BD: cada consulta devuelve el siguiente resultado prefijado, en orden.

    El orden de las consultas del endpoint es determinista:
      (1) coaches existentes con ese RUT/correo -> `.all()` (lista),
      (2) guard de unicidad contra OTRA cuenta -> `.first()`,
      (3) si no hay coach: RUT duplicado -> `.first()`,
      (4) si no hay coach: correo duplicado -> `.first()`.
    """

    def __init__(self, resultados=None, id_nuevo=501, error_commit=None):
        self.resultados = list(resultados or [])
        self.id_nuevo = id_nuevo
        self.error_commit = error_commit
        self.added = []
        self.commits = 0
        self.rollbacks = 0
        self.refrescados = []

    def query(self, *args, **kwargs):
        return _ConsultaFalsa(self)

    def add(self, obj):
        self.added.append(obj)

    def flush(self):
        # `db.flush()` es lo que asigna el id de la fila nueva en el alta normal.
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                obj.id = self.id_nuevo
            if getattr(obj, "created_at", None) is None:
                obj.created_at = datetime.now(timezone.utc)

    def commit(self):
        if self.error_commit is not None:
            error, self.error_commit = self.error_commit, None
            raise error
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def refresh(self, obj):
        self.refrescados.append(obj)

    def close(self):
        pass


def _cliente(sesion=None):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    sesion = _SesionQueNoSeUsa() if sesion is None else sesion
    app = FastAPI()
    app.state.limiter = limiter
    app.include_router(api_usuarios.router, prefix="/api/v1/usuarios")
    app.dependency_overrides[get_db] = lambda: sesion
    app.dependency_overrides[get_current_admin] = lambda: {
        "usuario_id": 7, "tenant_id": TENANT, "rol": "administrador"}
    return TestClient(app, raise_server_exceptions=False)


def _payload_coach(**extra):
    datos = {
        "tenant_id": TENANT,
        "nombre": "Coach RUT Prueba",
        "correo": "coach.rut.prueba@example.com",
        "password": "Provisoria123",
        "rol": "coach",
    }
    datos.update(extra)
    return datos


def _coach_existente(id_=41, estado="baja", activo=False,
                     rut=None, correo="coach.viejo@example.com"):
    return Usuario(
        id=id_, tenant_id=TENANT, rut=rut or _rut_valido("11111111"),
        nombre="Coach Viejo", telefono="+56911111111", correo=correo,
        password_hash="hash-viejo", rol=RolUsuario.coach, activo=activo,
        estado=estado, cambiar_password_al_login=False,
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


def _otra_cuenta(id_=99, rol=RolUsuario.alumno, rut=None,
                 correo="alumno.vigente@example.com"):
    """Cuenta VIGENTE de otro rol en el mismo box (choque de RUT/correo)."""
    return Usuario(
        id=id_, tenant_id=TENANT, rut=rut or _rut_valido("99999999"),
        nombre="Cuenta Vigente", telefono="+56999999999", correo=correo,
        password_hash="hash-otra", rol=rol, activo=True, estado="activo",
        cambiar_password_al_login=False,
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


def _credenciales(monkeypatch):
    """Registra los envíos de credenciales (best-effort) sin tocar la red.

    El alta de coach genera la contraseña provisional en el backend: el envío
    llega por `enviar_email_credenciales_coach(**kwargs)`, no con la del payload.
    """
    enviados = []

    def _fake(**kwargs):
        enviados.append(kwargs)
        return True

    monkeypatch.setattr(
        email_service, "enviar_email_credenciales_coach", _fake)
    return enviados


def test_alta_de_coach_sin_rut_responde_422():
    r = _cliente().post(RUTA, json=_payload_coach())

    assert r.status_code == 422, r.text
    errores = r.json()["detail"]
    assert any(e.get("loc", [])[-1:] == ["rut"] for e in errores), errores


def test_alta_de_coach_con_rut_temporal_responde_422():
    r = _cliente().post(RUTA, json=_payload_coach(rut="TEMP-1234567"))

    assert r.status_code == 422, r.text
    assert "TEMP-" in r.text
    assert "RUT real" in r.text


@pytest.mark.parametrize("campo", ["rut", "correo"])
def test_alta_de_coach_de_una_baja_reactiva_el_mismo_registro(monkeypatch, campo):
    """Dado de alta otra vez, el coach de baja se reactiva: mismo id, sin fila nueva."""
    coach = _coach_existente()
    # (1) `.all()` de coaches con ese RUT/correo; (2) guard de otra cuenta: libre.
    sesion = _SesionFalsa(resultados=[[coach], None])
    enviados = _credenciales(monkeypatch)

    payload = _payload_coach(
        rut=_rut_valido("44444444"), nombre="Coach Nuevo",
        correo="coach.nuevo@example.com", telefono="+56922222222")
    # El alta coincide con la baja por el RUT o por el correo (cualquiera de los dos).
    payload[campo] = coach.rut if campo == "rut" else coach.correo

    r = _cliente(sesion).post(RUTA, json=payload)

    assert r.status_code == 200, r.text
    assert r.json()["id"] == 41, "tiene que responder el MISMO registro"
    assert (coach.estado, coach.activo) == ("activo", True)
    assert coach.nombre == "Coach Nuevo"
    assert coach.correo == payload["correo"]
    assert coach.telefono == "+56922222222"
    assert coach.rut == payload["rut"]
    assert coach.cambiar_password_al_login is True
    assert coach.password_hash != "hash-viejo", \
        "se re-hashea con una contraseña provisional NUEVA"
    assert coach.password_hash.startswith("$2")
    assert sesion.added == [], "reactivar NO puede crear una fila nueva"
    # Credenciales: mismo envío del alta normal, con los datos actualizados y una
    # contraseña GENERADA (nunca la del payload ni la anterior del coach).
    assert len(enviados) == 1
    envio = enviados[0]
    assert envio["correo"] == payload["correo"]
    assert envio["nombre"] == "Coach Nuevo"
    assert envio["coach_id"] == 41
    password = envio["password"]
    assert password != "Provisoria123", "la contraseña del payload se ignora"
    assert len(password) >= 10
    assert api_usuarios.verify_password(password, coach.password_hash), \
        "el hash guardado corresponde a la contraseña enviada"


@pytest.mark.parametrize("campo", ["rut", "correo"])
def test_alta_de_coach_de_un_activo_responde_409_sin_tocar_nada(monkeypatch, campo):
    coach = _coach_existente(estado="activo", activo=True)
    sesion = _SesionFalsa(resultados=[[coach]])
    enviados = _credenciales(monkeypatch)

    payload = _payload_coach(
        rut=_rut_valido("44444444"), correo="coach.nuevo@example.com")
    payload[campo] = coach.rut if campo == "rut" else coach.correo

    r = _cliente(sesion).post(RUTA, json=payload)

    assert r.status_code == 409, r.text
    assert "coach activo" in r.json()["detail"]
    # El registro quedó intacto y no se envió nada.
    assert (coach.nombre, coach.correo, coach.telefono, coach.rut) == (
        "Coach Viejo", "coach.viejo@example.com", "+56911111111", coach.rut)
    assert (coach.estado, coach.activo) == ("activo", True)
    assert coach.password_hash == "hash-viejo"
    assert coach.cambiar_password_al_login is False
    assert enviados == []
    assert sesion.commits == 0


def test_alta_de_coach_sin_coincidencias_crea_un_registro_nuevo(monkeypatch):
    # (1) ningún coach con ese RUT/correo; (2) RUT libre; (3) correo libre.
    sesion = _SesionFalsa(resultados=[[], None, None], id_nuevo=777)
    # La auditoría del alta escribe en la BD real: en el test es no-op.
    monkeypatch.setattr(api_usuarios, "registrar_auditoria", lambda *a, **k: None)
    enviados = _credenciales(monkeypatch)
    rut = _rut_valido("33333333")

    r = _cliente(sesion).post(RUTA, json=_payload_coach(rut=rut))

    assert r.status_code == 201, r.text
    assert r.json()["id"] == 777
    assert len(sesion.added) == 1, "sin coincidencias se crea la fila nueva"
    nuevo = sesion.added[0]
    assert nuevo.rol == RolUsuario.coach
    assert nuevo.rut == rut
    assert (nuevo.estado, nuevo.activo) == ("activo", True)
    assert nuevo.cambiar_password_al_login is True
    assert nuevo.password_hash.startswith("$2")
    assert len(enviados) == 1
    password = enviados[0]["password"]
    assert password != "Provisoria123", "la contraseña del payload se ignora"
    assert len(password) >= 10
    assert api_usuarios.verify_password(password, nuevo.password_hash)


def test_reactivacion_con_rut_de_la_baja_y_correo_de_otra_cuenta_da_409(monkeypatch):
    """RUT de la baja + correo de OTRA cuenta vigente: no se reactiva ni se toca."""
    coach = _coach_existente()
    otra = _otra_cuenta()
    sesion = _SesionFalsa(resultados=[[coach], otra])
    enviados = _credenciales(monkeypatch)
    antes = (coach.nombre, coach.correo, coach.rut, coach.estado, coach.activo,
             coach.password_hash)

    payload = _payload_coach(
        rut=coach.rut, correo=otra.correo, nombre="Coach Nuevo",
        telefono="+56922222222")

    r = _cliente(sesion).post(RUTA, json=payload)

    assert r.status_code == 409, r.text
    assert "otra cuenta" in r.json()["detail"]
    assert (coach.nombre, coach.correo, coach.rut, coach.estado, coach.activo,
            coach.password_hash) == antes, "la fila de baja no se toca"
    assert enviados == []
    assert sesion.commits == 0


def test_reactivacion_con_correo_de_la_baja_y_rut_de_otra_cuenta_da_409(monkeypatch):
    """Correo de la baja + RUT de OTRA cuenta vigente: tampoco se reactiva."""
    coach = _coach_existente()
    otra = _otra_cuenta()
    sesion = _SesionFalsa(resultados=[[coach], otra])
    enviados = _credenciales(monkeypatch)
    antes = (coach.nombre, coach.correo, coach.rut, coach.estado, coach.activo,
             coach.password_hash)

    payload = _payload_coach(
        rut=otra.rut, correo=coach.correo, nombre="Coach Nuevo",
        telefono="+56922222222")

    r = _cliente(sesion).post(RUTA, json=payload)

    assert r.status_code == 409, r.text
    assert "otra cuenta" in r.json()["detail"]
    assert (coach.nombre, coach.correo, coach.rut, coach.estado, coach.activo,
            coach.password_hash) == antes, "la fila de baja no se toca"
    assert enviados == []
    assert sesion.commits == 0


def test_reactivacion_con_choque_de_unicidad_en_el_commit_da_409(monkeypatch):
    """Carrera en el commit (UNIQUE por tenant): rollback + 409, nunca un 500."""
    coach = _coach_existente()
    sesion = _SesionFalsa(
        resultados=[[coach], None],
        error_commit=IntegrityError(
            "UPDATE usuarios SET correo = ...", {},
            Exception("duplicate key value violates unique constraint "
                      "\"uq_correo_por_tenant\"")))
    enviados = _credenciales(monkeypatch)

    r = _cliente(sesion).post(RUTA, json=_payload_coach(rut=coach.rut))

    assert r.status_code == 409, r.text
    assert "otra cuenta" in r.json()["detail"]
    assert sesion.rollbacks == 1, "el commit fallido tiene que revertirse"
    assert enviados == []
