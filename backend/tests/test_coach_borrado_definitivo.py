"""Borrado DEFINITIVO (hard delete) de un coach dado de baja — AISLADO + integración.

Contexto: la cruz de la sección "Dados de baja" de Admin > Coaches abría el modal
de "Desactivar", que no tiene sentido para un coach que YA está desactivado. Ahora
esa cruz borra el registro de forma definitiva con `DELETE /usuarios/{id}/permanente`,
un endpoint APARTE: `DELETE /usuarios/{id}` sigue siendo baja lógica.

Parte A — AISLADA (sin BD, sin red): app mínima con el router REAL y una sesión
falsa que EVALÚA los filtros del query de `usuario` (así el 404 por tenant ajeno
es real, no un `None` de mentira):
  1. coach ACTIVO -> 409 "Primero dale de baja" y no borra nada;
  2. alumno -> 404; 3. admin -> 404; 4. coach de OTRO tenant -> 404;
  5. coach de baja sin historial -> 204, borra coach + coach_disciplinas +
     horarios_coach, commit único y auditoría con `permanente=True`;
  6. coach de baja CON una fila en una tabla bloqueante -> 409 y no borra nada.

Parte B — INTEGRACIÓN contra la BD TEST:
  7. alta -> baja lógica -> borrado definitivo: desaparece de `usuarios` y de
     `coach_disciplinas` (y queda la fila de auditoría);
  8. coach de baja con una notificación -> 409 y la fila SIGUE en la base.

Correr (aislado, contra TEST; NUNCA contra la rama de PROD):
    cd backend && py -3.12 -m pytest tests/test_coach_borrado_definitivo.py -q --noconftest
"""
import sys
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import usuarios as api_usuarios               # noqa: E402
from app.core.dependencies import get_current_admin, get_db   # noqa: E402
from app.core.rate_limit import limiter                       # noqa: E402
from app.models.usuario import RolUsuario, Usuario            # noqa: E402
from app.utils.rut import validar_rut                         # noqa: E402

RUTA = "/api/v1/usuarios/{id}/permanente"
TENANT = 1
OTRO_TENANT = 99


# ══════════════════════════════════════════════════════════════════════════════
# A. Sesión FALSA: evalúa los filtros del query de `Usuario` contra el objeto
# ══════════════════════════════════════════════════════════════════════════════
def _coincide(obj, criterio) -> bool:
    """Evalúa un filtro simple de SQLAlchemy (columna == valor) contra `obj`.

    El endpoint filtra por id, tenant_id y rol: alcanza para que el 404 por
    tenant ajeno (o por rol) sea el MISMO que daría la base, no un atajo del test.
    """
    clave = getattr(getattr(criterio, "left", None), "key", None)
    if clave is None:
        return False
    return getattr(obj, clave, None) == getattr(criterio.right, "value", criterio.right)


class _ConsultaUsuarios:
    """`db.query(Usuario)`: devuelve el primer objeto que cumple los filtros."""

    def __init__(self, objetos):
        self._objetos = list(objetos)
        self._criterios = ()

    def filter(self, *criterios):
        self._criterios = criterios
        return self

    def order_by(self, *criterios):
        return self

    def first(self):
        for obj in self._objetos:
            if all(_coincide(obj, c) for c in self._criterios):
                return obj
        return None

    def all(self):
        return [o for o in self._objetos
                if all(_coincide(o, c) for c in self._criterios)]


class _ConsultaGenerica:
    """Cualquier otro `query(...)`: `first()` consume la cola prefijada y
    `delete()` se anota (es lo que borra las tablas hijas del coach)."""

    def __init__(self, sesion):
        self._sesion = sesion

    def filter(self, *criterios):
        return self

    def order_by(self, *criterios):
        return self

    def first(self):
        if not self._sesion.respuestas:
            raise AssertionError(
                "consulta inesperada: el test no fijó un resultado para ella")
        return self._sesion.respuestas.pop(0)

    def all(self):
        return [self.first()]

    def delete(self, **kwargs):
        self._sesion.deletes_hijas += 1
        return 1


class _Resultado:
    def __init__(self, fila=None):
        self._fila = fila

    def first(self):
        return self._fila

    def all(self):
        return [] if self._fila is None else [self._fila]


class _SesionFalsa:
    """Sesión sin BD para el endpoint de borrado definitivo.

    `usuarios`   = filas que puede devolver `query(Usuario)` (los filtros se evalúan).
    `respuestas` = cola de resultados de las consultas de BLOQUEO (una por tabla).
    `legado`     = True si la tabla legado `horarios_base` tiene una fila del coach.
    """

    def __init__(self, usuarios=(), respuestas=None, legado=False,
                 error_commit=None):
        self.usuarios = list(usuarios)
        self.respuestas = list(respuestas or [])
        self.legado = legado
        self.error_commit = error_commit
        self.deletes_hijas = 0
        self.borrados = []
        self.commits = 0
        self.rollbacks = 0

    def query(self, *args):
        if args and args[0] is Usuario:
            return _ConsultaUsuarios(self.usuarios)
        return _ConsultaGenerica(self)

    def execute(self, *args, **kwargs):
        return _Resultado(1 if self.legado else None)

    @contextmanager
    def begin_nested(self):
        yield self

    def delete(self, obj):
        self.borrados.append(obj)

    def commit(self):
        if self.error_commit is not None:
            error, self.error_commit = self.error_commit, None
            raise error
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def add(self, obj):
        pass

    def flush(self):
        pass

    def refresh(self, obj):
        pass

    def close(self):
        pass


def _cliente(sesion, tenant=TENANT):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.state.limiter = limiter
    app.include_router(api_usuarios.router, prefix="/api/v1/usuarios")
    app.dependency_overrides[get_db] = lambda: sesion
    app.dependency_overrides[get_current_admin] = lambda: {
        "usuario_id": 7, "tenant_id": tenant, "rol": "administrador"}
    return TestClient(app, raise_server_exceptions=False)


def _usuario(rol=RolUsuario.coach, estado="baja", activo=False,
             tenant_id=TENANT, id_=41, correo="coach.borrado@example.com"):
    return Usuario(
        id=id_, tenant_id=tenant_id, rut="11111111-1", nombre="Coach Borrado",
        telefono="+56911111111", correo=correo,
        password_hash="hash-viejo", rol=rol, activo=activo, estado=estado,
        cambiar_password_al_login=False,
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )



# ══════════════════════════════════════════════════════════════════════════════
# A. Guardas del endpoint (aisladas)
# ══════════════════════════════════════════════════════════════════════════════
def test_a1_un_coach_activo_no_se_borra_409(monkeypatch):
    """Primero hay que darlo de baja: el borrado definitivo no es un atajo."""
    coach = _usuario(estado="activo", activo=True)
    sesion = _SesionFalsa(usuarios=[coach])
    auditado = []
    monkeypatch.setattr(api_usuarios, "registrar_auditoria",
                        lambda *a, **k: auditado.append(k))

    r = _cliente(sesion).delete(RUTA.format(id=coach.id))

    assert r.status_code == 409, r.text
    assert "Primero dale de baja" in r.json()["detail"]
    assert sesion.borrados == [], "no se puede borrar un coach activo"
    assert sesion.deletes_hijas == 0
    assert sesion.commits == 0
    assert auditado == []
    # La fila sigue viva tal cual (no se tocó estado ni activo).
    assert (coach.estado, coach.activo) == ("activo", True)


@pytest.mark.parametrize("rol", [RolUsuario.alumno, RolUsuario.administrador])
def test_a2_alumnos_y_admins_no_existen_para_este_endpoint_404(monkeypatch, rol):
    """Sólo coaches: un alumno o un admin responden 404 (no 409: no se filtra)."""
    usuario = _usuario(rol=rol, estado="baja", activo=False)
    sesion = _SesionFalsa(usuarios=[usuario])
    monkeypatch.setattr(api_usuarios, "registrar_auditoria", lambda *a, **k: None)

    r = _cliente(sesion).delete(RUTA.format(id=usuario.id))

    assert r.status_code == 404, r.text
    assert "no encontrado" in r.json()["detail"]
    assert sesion.borrados == []
    assert sesion.commits == 0


def test_a3_un_coach_de_otro_tenant_da_404(monkeypatch):
    """El tenant sale del TOKEN: la fila de otro box no existe para este admin."""
    ajeno = _usuario(tenant_id=OTRO_TENANT, estado="baja", activo=False)
    sesion = _SesionFalsa(usuarios=[ajeno])
    monkeypatch.setattr(api_usuarios, "registrar_auditoria", lambda *a, **k: None)

    r = _cliente(sesion, tenant=TENANT).delete(RUTA.format(id=ajeno.id))

    assert r.status_code == 404, r.text
    assert sesion.borrados == []
    assert sesion.commits == 0


def test_a4_coach_de_baja_sin_historial_se_borra(monkeypatch):
    """Camino feliz: 204, borra el coach y sus dos tablas hijas, y audita."""
    coach = _usuario()
    # Una respuesta por tabla bloqueante (todas vacías) + horarios_base sin filas.
    sesion = _SesionFalsa(usuarios=[coach], respuestas=[None, None, None, None])
    auditado = []
    monkeypatch.setattr(
        api_usuarios, "registrar_auditoria",
        lambda db, **k: auditado.append(k))

    r = _cliente(sesion).delete(RUTA.format(id=coach.id))

    assert r.status_code == 204, r.text
    assert sesion.borrados == [coach], "tiene que borrar la fila del coach"
    assert sesion.deletes_hijas == 2, \
        "coach_disciplinas + horarios_coach (CASCADE) se borran explícitas"
    assert sesion.commits == 1, "un solo commit para todo el borrado"
    assert sesion.rollbacks == 0
    assert len(auditado) == 1
    assert auditado[0]["accion"] == "DELETE"
    assert auditado[0]["entidad"] == "usuario"
    assert auditado[0]["entidad_id"] == coach.id
    assert auditado[0]["detalle"]["permanente"] is True
    assert auditado[0]["detalle"]["correo"] == coach.correo


def test_a5_coach_de_baja_con_historial_no_se_borra_409(monkeypatch):
    """Una fila en una tabla con FK NO ACTION bloquea el borrado: 409 y nada más."""
    coach = _usuario()
    # La primera tabla consultada (notificaciones) YA tiene una fila; las otras
    # tres se consultan igual (el 409 lista TODAS las referencias que bloquean).
    sesion = _SesionFalsa(usuarios=[coach],
                          respuestas=[object(), None, None, None])
    monkeypatch.setattr(api_usuarios, "registrar_auditoria", lambda *a, **k: None)

    r = _cliente(sesion).delete(RUTA.format(id=coach.id))

    assert r.status_code == 409, r.text
    detalle = r.json()["detail"]
    assert "Tiene historial de notificaciones o solicitudes; no se puede borrar" in detalle
    assert "notificaciones" in detalle
    assert sesion.borrados == [], "no puede borrar nada si hay historial"
    assert sesion.deletes_hijas == 0
    assert sesion.commits == 0


def test_a6_la_tabla_legado_horarios_base_tambien_bloquea(monkeypatch):
    """`horarios_base` (legado, FK NO ACTION) se consulta aparte y bloquea."""
    coach = _usuario()
    sesion = _SesionFalsa(usuarios=[coach], respuestas=[None, None, None, None],
                          legado=True)
    monkeypatch.setattr(api_usuarios, "registrar_auditoria", lambda *a, **k: None)

    r = _cliente(sesion).delete(RUTA.format(id=coach.id))

    assert r.status_code == 409, r.text
    assert "horarios_base" in r.json()["detail"]
    assert sesion.borrados == []


def test_a7_el_endpoint_viejo_sigue_siendo_baja_logica():
    """El borrado definitivo es una ruta APARTE: `/usuarios/{id}` no cambió."""
    rutas = {getattr(r, "path", "") for r in api_usuarios.router.routes}
    assert "/{usuario_id}" in rutas, "el DELETE de baja lógica sigue existiendo"
    assert "/{usuario_id}/permanente" in rutas, "y el definitivo es otro endpoint"
    # El handler de baja lógica sigue siendo soft delete: no hay `db.delete` en él.
    import inspect
    fuente = inspect.getsource(api_usuarios.eliminar_usuario)
    assert 'usuario.estado = "baja"' in fuente
    assert "db.delete(" not in fuente



# ══════════════════════════════════════════════════════════════════════════════
# B. INTEGRACIÓN contra la BD TEST (borrado real de filas)
# ══════════════════════════════════════════════════════════════════════════════
@pytest.fixture(scope="module")
def db():
    """Sesión contra la MISMA rama TEST que ve la API (falla cerrado)."""
    from app.core.config import is_test_db_url, settings
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad "
                    "(define ENVIRONMENT=test / revisa .env.test)")
    sesion = SessionLocal()
    yield sesion
    sesion.close()


@pytest.fixture(scope="module")
def cliente():
    """TestClient de la app real (sin levantar servidor y sin correr el lifespan)."""
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


@pytest.fixture(scope="module")
def box(db):
    """Box temporal: tenant + admin activo + una disciplina del box."""
    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}{uuid.uuid4().hex[:4]}"
    alta = datetime.now(timezone.utc)
    try:
        tenant = db.execute(text("""
            INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
            VALUES (:n, :s, :pub, true, :alta) RETURNING id"""),
            {"n": f"Box Borrado Coach TEST {sufijo}",
             "s": f"box-borrado-coach-{sufijo}", "pub": str(uuid.uuid4()),
             "alta": alta}).scalar()
        admin = db.execute(text("""
            INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                                  activo, estado, created_at)
            VALUES (:t, :r, 'Admin Borrado Coach TEST', :c, 'x', 'administrador',
                    true, 'activo', :alta) RETURNING id"""),
            {"t": tenant, "r": f"44{sufijo[-6:]}-4",
             "c": f"borrado.coach.admin.{sufijo}@test.local", "alta": alta}).scalar()
        disciplina = db.execute(text("""
            INSERT INTO disciplinas (tenant_id, nombre, activo)
            VALUES (:t, :n, true) RETURNING id"""),
            {"t": tenant, "n": f"CrossFit Borrado {sufijo}"}).scalar()
        db.commit()
    except Exception:
        db.rollback()
        raise

    from app.core.security import create_access_token
    token = "Bearer " + create_access_token({
        "usuario_id": admin, "tenant_id": tenant, "rol": "administrador",
        "correo": f"borrado.coach.admin.{sufijo}@test.local"})
    datos = {"db": db, "tenant_id": tenant, "admin_id": admin,
             "admin": {"Authorization": token}, "disciplina": disciplina,
             "sufijo": sufijo}
    try:
        yield datos
    finally:
        db.rollback()
        # `notificaciones` va PRIMERO: su FK a usuarios es NO ACTION y bloquearía
        # el DELETE del resto (es justo lo que prueba el test b2).
        for tabla in ("notificaciones", "coach_disciplinas", "disciplinas",
                      "auditoria", "usuarios"):
            try:
                with db.begin_nested():
                    db.execute(text(f"DELETE FROM {tabla} WHERE tenant_id = :t"),
                               {"t": tenant})
            except Exception:
                print(f"\n[WARN] no se pudo limpiar {tabla} del box {tenant}")
        try:
            with db.begin_nested():
                db.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": tenant})
        except Exception:
            print(f"\n[WARN] no se pudo borrar el box {tenant}")
        db.commit()


def _rut_unico() -> str:
    """RUT único con dígito verificador válido (el alta de coach lo exige)."""
    cuerpo = f"7{uuid.uuid4().int % 10**7:07d}"
    for dv in "0123456789K":
        if validar_rut(f"{cuerpo}-{dv}"):
            return f"{cuerpo}-{dv}"
    raise AssertionError("no se pudo generar un RUT válido para el test")


def _crear_coach(cliente, box, monkeypatch, nombre="Coach Borrado TEST"):
    """Alta real por la API (con su disciplina). Devuelve (id, correo)."""
    monkeypatch.setattr(
        "app.services.email_service.enviar_email_credenciales_coach",
        lambda **kwargs: True)
    sufijo = uuid.uuid4().hex[:10]
    correo = f"coach.borrar.{sufijo}@example.com"
    r = cliente.post("/api/v1/usuarios/", headers=box["admin"], json={
        "tenant_id": box["tenant_id"],
        "rut": _rut_unico(),
        "nombre": nombre,
        "correo": correo,
        "rol": "coach",
        "disciplina_ids": [box["disciplina"]],
    })
    assert r.status_code == 201, r.text
    return r.json()["id"], correo


def _existe(db, tabla, id_):
    db.rollback()
    return db.execute(text(f"SELECT 1 FROM {tabla} WHERE id = :i"),
                      {"i": id_}).first() is not None



def test_b1_alta_baja_y_borrado_definitivo(cliente, box, monkeypatch):
    """Alta -> baja lógica -> borrado definitivo: la fila desaparece de la base."""
    db = box["db"]
    coach_id, correo = _crear_coach(cliente, box, monkeypatch)

    # Quedó con su disciplina asignada (eso es lo que se borra con él).
    db.rollback()
    assert db.execute(text(
        "SELECT count(*) FROM coach_disciplinas WHERE coach_id = :c AND activo"),
        {"c": coach_id}).scalar() == 1

    # 1) Baja LÓGICA (la cruz de los activos, sin cambios): la fila sigue ahí.
    r = cliente.delete(f"/api/v1/usuarios/{coach_id}", headers=box["admin"])
    assert r.status_code == 204, r.text
    db.rollback()
    estado = db.execute(text(
        "SELECT estado, activo FROM usuarios WHERE id = :i"),
        {"i": coach_id}).first()
    assert tuple(estado) == ("baja", False), estado

    # 2) Borrado DEFINITIVO.
    r = cliente.delete(f"/api/v1/usuarios/{coach_id}/permanente",
                       headers=box["admin"])
    assert r.status_code == 204, r.text

    assert not _existe(db, "usuarios", coach_id), \
        "la fila del coach tiene que desaparecer de usuarios"
    db.rollback()
    quedan = db.execute(text(
        "SELECT count(*) FROM coach_disciplinas WHERE coach_id = :c"),
        {"c": coach_id}).scalar()
    assert quedan == 0, "sus coach_disciplinas también se borran"

    # 3) Auditoría del borrado definitivo.
    db.rollback()
    fila = db.execute(text("""
        SELECT accion, entidad, entidad_id, detalle
        FROM auditoria
        WHERE tenant_id = :t AND entidad = 'usuario' AND entidad_id = :i
        ORDER BY id DESC LIMIT 1"""),
        {"t": box["tenant_id"], "i": coach_id}).first()
    assert fila is not None, "el borrado definitivo tiene que quedar auditado"
    assert fila[0] == "DELETE" and fila[1] == "usuario"
    detalle = fila[3] if isinstance(fila[3], dict) else {}
    assert detalle.get("permanente") is True, detalle
    assert detalle.get("correo") == correo, detalle


def test_b2_coach_con_notificacion_no_se_borra(cliente, box, monkeypatch):
    """Con historial en una tabla bloqueante: 409 y la fila SIGUE en la base."""
    db = box["db"]
    coach_id, _correo = _crear_coach(cliente, box, monkeypatch, "Coach Con Historial")

    r = cliente.delete(f"/api/v1/usuarios/{coach_id}", headers=box["admin"])
    assert r.status_code == 204, r.text

    # Una notificación al coach (la FK NO ACTION es la que impide el borrado).
    db.rollback()
    db.execute(text("""
        INSERT INTO notificaciones (alumno_id, tipo, mensaje, leida, created_at)
        VALUES (:a, 'aprobado', 'Prueba de borrado definitivo', false, :alta)"""),
        {"a": coach_id, "alta": datetime.now(timezone.utc)})
    db.commit()

    r = cliente.delete(f"/api/v1/usuarios/{coach_id}/permanente",
                       headers=box["admin"])
    assert r.status_code == 409, r.text
    detalle = r.json()["detail"]
    assert "Tiene historial de notificaciones o solicitudes; no se puede borrar" in detalle
    assert "notificaciones" in detalle

    assert _existe(db, "usuarios", coach_id), \
        "no se puede borrar un coach con historial"
    db.rollback()
    assert db.execute(text(
        "SELECT count(*) FROM coach_disciplinas WHERE coach_id = :c"),
        {"c": coach_id}).scalar() >= 1, "tampoco se tocan sus disciplinas"

