"""Integración de `POST /api/v1/segmentacion/generar` (admin, BD TEST).

Qué fija este archivo:
  * sin token -> 401/403; token de alumno -> 403;
  * el admin de OTRO tenant dispara la generación con el `tenant_id` de su JWT
    (spy de `_ejecutar_reentrenamiento`) y no toca las etiquetas del tenant 1;
  * con datos insuficientes -> 409 (misma base de prueba, sin auditoría);
  * con datos suficientes (entrenamiento monkeypatcheado) -> 200, escribe las
    etiquetas del tenant y registra auditoría `segmentacion_generada` con
    `n_alumnos` y `k`;
  * la ruta existente `POST /api/v1/segmentacion/reentrenar` sigue exigiendo
    `X-N8N-API-Key` (un token de admin NO sirve ahí).

Requiere la base de PRUEBA (ENVIRONMENT=test). Cada test crea su propio tenant y
lo borra al final (CASCADE).

Correr desde `backend/`:
    Remove-Item Env:DIRECT_URL -ErrorAction SilentlyContinue
    $env:ENVIRONMENT="test"; $env:EMAIL_MODO="noop"
    py -3.12 -m pytest tests/test_segmentacion_generar.py -q -rfE --tb=short --noconftest
"""
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import func, text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.config import is_test_db_url, settings  # noqa: E402
from app.core.security import create_access_token  # noqa: E402
from app.models.auditoria import Auditoria  # noqa: E402
from app.models.segmentacion_alumno import SegmentacionAlumno  # noqa: E402
from app.models.usuario import RolUsuario, Usuario  # noqa: E402
from tests.limpieza_test import borrar_tenant as _borrar_tenant  # noqa: E402


@pytest.fixture
def db():
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad")
    sesion = SessionLocal()
    yield sesion
    sesion.rollback()
    sesion.close()


@pytest.fixture(autouse=True)
def _sin_rate_limit(monkeypatch):
    from app.core.rate_limit import limiter
    monkeypatch.setattr(limiter, "enabled", False, raising=False)
    try:
        limiter.reset()
    except Exception:  # noqa: BLE001
        pass


@pytest.fixture(scope="module")
def cliente():
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


def _sufijo():
    return uuid.uuid4().hex[:10]


def _crear_tenant(db, etiqueta="seg"):
    suf = _sufijo()
    tid = db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :p, true, now()) RETURNING id
    """), {"n": f"Box {etiqueta} {suf}", "s": f"box-{etiqueta}-{suf}",
           "p": str(uuid.uuid4())}).scalar()
    db.commit()
    return tid


def _crear_usuario(db, tenant_id, rol, nombre="Test"):
    usuario = Usuario(
        tenant_id=tenant_id,
        rut=("EX" + uuid.uuid4().hex[:8]).upper(),
        nombre=nombre,
        correo=f"{uuid.uuid4().hex[:10]}@test.local",
        password_hash="x", rol=rol, activo=True, estado="activo",
    )
    db.add(usuario)
    db.commit()
    db.refresh(usuario)
    return usuario


def _token(usuario, tenant_id, rol):
    return {"Authorization": "Bearer " + create_access_token({
        "usuario_id": usuario.id,
        "tenant_id": tenant_id,
        "rol": rol,
        "correo": usuario.correo,
    })}


def test_sin_token_responde_401_o_403(cliente):
    respuesta = cliente.post("/api/v1/segmentacion/generar")
    assert respuesta.status_code in (401, 403), respuesta.text


def test_token_de_alumno_recibe_403(cliente, db):
    tenant = _crear_tenant(db, "seg-alumno")
    try:
        alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Alumno")
        respuesta = cliente.post(
            "/api/v1/segmentacion/generar",
            headers=_token(alumno, tenant, "alumno"),
        )
        assert respuesta.status_code == 403, respuesta.text
        assert "administrador" in respuesta.json()["detail"]
    finally:
        _borrar_tenant(db, tenant)


def test_admin_de_otro_tenant_usa_el_tenant_del_jwt(cliente, db, monkeypatch):
    from app.api.v1 import segmentacion as seg_api

    tenant = _crear_tenant(db, "seg-otro")
    try:
        assert tenant != 1
        admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin")
        visto = {}

        def espia(db_arg, tenant_id):
            visto["tenant_id"] = tenant_id
            return {
                "status": "ok",
                "tenant_id": tenant_id,
                "entrenado_en": "2026-12-20T00:00:00+00:00",
                "k": 5,
                "n_alumnos": 0,
                "silhouette": 0.0,
                "arquetipos": {},
                "perfiles_cluster": {},
                "modelo_persistido": {},
                "etiquetas_persistidas": {},
            }

        monkeypatch.setattr(seg_api, "_ejecutar_reentrenamiento", espia)
        db.rollback()
        antes_tenant_1 = db.query(func.count(SegmentacionAlumno.id)).filter(
            SegmentacionAlumno.tenant_id == 1).scalar()

        respuesta = cliente.post(
            "/api/v1/segmentacion/generar",
            headers=_token(admin, tenant, "administrador"),
        )
        assert respuesta.status_code == 200, respuesta.text
        assert respuesta.json()["tenant_id"] == tenant
        assert visto == {"tenant_id": tenant}

        db.rollback()
        despues_tenant_1 = db.query(func.count(SegmentacionAlumno.id)).filter(
            SegmentacionAlumno.tenant_id == 1).scalar()
        assert despues_tenant_1 == antes_tenant_1

        auditoria = db.query(Auditoria).filter(
            Auditoria.tenant_id == tenant,
            Auditoria.accion == "segmentacion_generada",
        ).order_by(Auditoria.id.desc()).first()
        assert auditoria is not None
        assert auditoria.tenant_id == tenant
        assert auditoria.usuario_id == admin.id
    finally:
        _borrar_tenant(db, tenant)


def test_admin_sin_datos_suficientes_recibe_409(cliente, db):
    tenant = _crear_tenant(db, "seg-409")
    try:
        admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin")
        respuesta = cliente.post(
            "/api/v1/segmentacion/generar",
            headers=_token(admin, tenant, "administrador"),
        )
        assert respuesta.status_code == 409, respuesta.text
        assert "Datos insuficientes" in respuesta.json()["detail"]

        db.rollback()
        auditoria = db.query(Auditoria).filter(
            Auditoria.tenant_id == tenant,
            Auditoria.accion == "segmentacion_generada",
        ).first()
        assert auditoria is None
    finally:
        _borrar_tenant(db, tenant)


def test_admin_con_datos_suficientes_genera_etiquetas_y_audita(
        cliente, db, monkeypatch):
    import ml.segmentacion as seg_ml

    tenant = _crear_tenant(db, "seg-ok")
    try:
        admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin")
        alumno = _crear_usuario(db, tenant, RolUsuario.alumno, "Alumno")

        def entrenar_falso(db_arg, tenant_id, *args, **kwargs):
            assert tenant_id == tenant
            artefacto = {"dummy": True}
            metadata = {
                "k": 5,
                "n_alumnos": 1,
                "silhouette": 0.5,
                "perfiles_cluster": {
                    "0": {"n_alumnos": 1, "pct_suscripcion_activa": 1.0,
                          "medianas": {}},
                },
            }
            etiquetas = [{
                "usuario_id": alumno.id,
                "cluster_id": 0,
                "arquetipo": "ACTIVO_FIEL",
                "perfil_json": {"cluster": {"arquetipo": "ACTIVO_FIEL"}},
            }]
            return artefacto, metadata, etiquetas

        monkeypatch.setattr(seg_ml, "entrenar_segmentacion", entrenar_falso)

        respuesta = cliente.post(
            "/api/v1/segmentacion/generar",
            headers=_token(admin, tenant, "administrador"),
        )
        assert respuesta.status_code == 200, respuesta.text
        data = respuesta.json()
        assert data["status"] == "ok"
        assert data["tenant_id"] == tenant
        assert data["k"] == 5
        assert data["n_alumnos"] == 1
        assert data["etiquetas_persistidas"]["filas"] == 1

        db.rollback()
        fila = db.query(SegmentacionAlumno).filter(
            SegmentacionAlumno.tenant_id == tenant).one()
        assert fila.usuario_id == alumno.id
        assert fila.arquetipo == "ACTIVO_FIEL"

        auditoria = db.query(Auditoria).filter(
            Auditoria.tenant_id == tenant,
            Auditoria.accion == "segmentacion_generada",
        ).order_by(Auditoria.id.desc()).first()
        assert auditoria is not None
        assert auditoria.usuario_id == admin.id
        assert auditoria.detalle["n_alumnos"] == 1
        assert auditoria.detalle["k"] == 5
    finally:
        _borrar_tenant(db, tenant)


def test_reentrenar_existente_sigue_exigiendo_api_key(cliente, db):
    tenant = _crear_tenant(db, "seg-reentrenar")
    try:
        admin = _crear_usuario(db, tenant, RolUsuario.administrador, "Admin")
        respuesta = cliente.post(
            "/api/v1/segmentacion/reentrenar",
            headers=_token(admin, tenant, "administrador"),
        )
        assert respuesta.status_code == 401, respuesta.text
    finally:
        _borrar_tenant(db, tenant)


