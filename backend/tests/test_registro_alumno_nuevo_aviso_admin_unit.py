"""Registro público de alumno: aviso al admin SIN el correo "Nueva solicitud de registro".

Qué congela este test (AISLADO: sesión FALSA + TestClient, sin BD, sin red y sin
SMTP; el correo se intercepta, nunca sale nada):

  * `POST /alumnos/registro/alumno-nuevo` avisa al admin SÓLO por la campana del
    panel (`notificar_admins_del_tenant`, tipo `alumno_nuevo`): ese aviso SE QUEDA;
  * NO se manda el correo `enviar_email_solicitud_admin` ("Nueva solicitud de
    registro", el que pedía aprobar o rechazar): el alumno de prueba nace ACTIVO
    con su plan `Prueba`, no pasa por aprobación, así que ese correo era un resto
    del flujo antiguo;
  * el correo de credenciales al alumno (`send_solicitud_prueba_clase`) sigue
    saliendo igual.

La función `email_service.enviar_email_solicitud_admin` NO se borra (la siguen
usando los tests de escape de HTML y hay historial de correos con ese tipo):
acá sólo se verifica que el alta ya no la llame.

    cd backend && py -3.12 -m pytest tests/test_registro_alumno_nuevo_aviso_admin_unit.py -q --noconftest
"""
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import alumnos as api_alumnos            # noqa: E402
from app.core.dependencies import get_db                 # noqa: E402
from app.core.rate_limit import limiter                  # noqa: E402
from app.services import email_service, guardia_padron   # noqa: E402
from app.utils.rut import validar_rut                    # noqa: E402

RUTA = "/api/v1/alumnos/registro/alumno-nuevo"
TENANT = 1
CORREO = "alumno.prueba.aviso@example.com"
NOMBRE = "Alumno Prueba Aviso"


def _rut_valido(cuerpo="12345678"):
    """RUT con el dígito verificador correcto para un cuerpo dado."""
    for dv in "0123456789K":
        if validar_rut(f"{cuerpo}-{dv}"):
            return f"{cuerpo}-{dv}"
    raise AssertionError(f"sin DV válido para el cuerpo {cuerpo}")


class _PlanPrueba:
    """Plan "Prueba" ya existente en el box (evita que el alta lo cree)."""

    id = 55
    nombre = "Prueba"
    creditos = 1
    es_ilimitado = False
    duracion_dias = 7


class _ConsultaFalsa:
    def __init__(self, sesion):
        self._sesion = sesion

    def filter(self, *criterios):
        return self

    def join(self, *criterios):
        return self

    def order_by(self, *criterios):
        return self

    def first(self):
        return self._sesion.siguiente()

    def all(self):
        return self._sesion.siguiente()


class _SesionFalsa:
    """Sin BD: cada consulta devuelve el siguiente resultado prefijado, en orden.

    Orden de las consultas del alta sin coincidencias:
      (1) correo repetido -> `.first()`,
      (2) correo de un admin -> `.first()`,
      (3) RUT repetido -> `.first()`,
      (4) plan "Prueba" del box -> `.first()`.
    """

    def __init__(self, resultados=None, id_nuevo=901):
        self.resultados = list(resultados or [])
        self.id_nuevo = id_nuevo
        self.added = []
        self.commits = 0

    def query(self, *args, **kwargs):
        return _ConsultaFalsa(self)

    def siguiente(self):
        if not self.resultados:
            raise AssertionError(
                "consulta inesperada: el test no fijó un resultado para ella")
        return self.resultados.pop(0)

    def add(self, obj):
        self.added.append(obj)

    def flush(self):
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                obj.id = self.id_nuevo
            if getattr(obj, "created_at", None) is None:
                obj.created_at = datetime.now(timezone.utc)

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass

    def refresh(self, obj):
        pass

    def close(self):
        pass


def _cliente(sesion):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.state.limiter = limiter
    app.include_router(api_alumnos.router, prefix="/api/v1/alumnos")
    app.dependency_overrides[get_db] = lambda: sesion
    return TestClient(app, raise_server_exceptions=False)


def _payload(**extra):
    hoy = datetime.now(timezone.utc).date()
    datos = {
        "tenant_id": TENANT,
        "nombre": NOMBRE,
        "correo": CORREO,
        "sexo": "M",
        "peso": 70.5,
        "estatura": 175,
        "rut": _rut_valido(),
        "telefono": "+56911112222",
        "fecha_nacimiento": hoy.replace(year=hoy.year - 25).isoformat(),
        "acepta_tyc": True,
        "acepta_salud": True,
    }
    datos.update(extra)
    return datos


def test_el_alta_de_alumno_de_prueba_avisa_por_campana_y_no_manda_correo_al_admin(monkeypatch):
    """El alta avisa por la campana (`alumno_nuevo`) y NO manda el correo al admin."""
    sesion = _SesionFalsa(resultados=[None, None, None, _PlanPrueba()])
    campana = []
    correos_alumno = []
    correos_admin = []

    # 1) La campana del panel: el aviso que SE QUEDA.
    def _notificar(db, tenant_id, tipo, mensaje, **kwargs):
        campana.append({"tenant_id": tenant_id, "tipo": tipo,
                        "mensaje": mensaje, "kwargs": kwargs})
        return 1

    monkeypatch.setattr(api_alumnos, "notificar_admins_del_tenant", _notificar)

    # 2) El correo de credenciales al alumno: sigue saliendo igual.
    def _correo_alumno(*args, **kwargs):
        correos_alumno.append({"args": args, "kwargs": kwargs})
        return True

    monkeypatch.setattr(api_alumnos, "send_solicitud_prueba_clase", _correo_alumno)

    # 3) El correo "Nueva solicitud de registro" al admin: se espía (si alguien
    #    lo vuelve a llamar, este test lo delata).
    def _correo_admin(*args, **kwargs):
        correos_admin.append({"args": args, "kwargs": kwargs})
        return True

    monkeypatch.setattr(email_service, "enviar_email_solicitud_admin", _correo_admin)

    # Efectos colaterales que no son el objeto de este test (sin BD).
    monkeypatch.setattr(
        api_alumnos.guardia_padron, "evaluar_registro",
        lambda db, tenant_id, correo, nombre: guardia_padron.ResultadoGuardia(
            guardia_padron.VEREDICTO_LIBRE, None))
    monkeypatch.setattr(api_alumnos, "asignar_codigo_referido",
                        lambda db, usuario: None)
    monkeypatch.setattr(
        api_alumnos.promociones_recuperacion_service,
        "aplicar_promocion_al_registrar", lambda db, usuario: None)

    r = _cliente(sesion).post(RUTA, json=_payload())

    assert r.status_code == 201, r.text
    assert r.json().get("email_enviado") is True
    assert sesion.commits >= 1

    # La campana del panel SÍ avisa, con el tipo y el alumno que corresponde.
    assert len(campana) == 1, "el admin tiene que recibir el aviso en la campana"
    assert campana[0]["tipo"] == "alumno_nuevo"
    assert campana[0]["tenant_id"] == TENANT
    assert NOMBRE in campana[0]["mensaje"]
    assert CORREO in campana[0]["mensaje"]

    # El correo "Nueva solicitud de registro" al admin NO se manda.
    assert correos_admin == [], (
        "el alumno de prueba no pasa por aprobación: no se manda el correo al admin")
    assert not hasattr(api_alumnos, "enviar_email_solicitud_admin"), (
        "el endpoint ya no importa enviar_email_solicitud_admin")

    # El correo de credenciales al alumno sigue saliendo (no se tocó ese flujo).
    assert len(correos_alumno) == 1, "el alumno tiene que recibir su contraseña temporal"
    assert correos_alumno[0]["args"][1] == CORREO
    assert correos_alumno[0]["kwargs"].get("tenant_id") == TENANT


def test_alumnos_py_dejo_de_referenciar_el_correo_de_solicitud_al_admin():
    """Guarda de FUENTE: el endpoint ya no menciona el correo viejo y la campana sigue."""
    fuente = (BACKEND / "app" / "api" / "v1" / "alumnos.py").read_text(encoding="utf-8")
    assert "enviar_email_solicitud_admin" not in fuente
    assert "notificar_admins_del_tenant(" in fuente
    assert '"alumno_nuevo"' in fuente
