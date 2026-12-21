"""Publicacion semanal de WODs desde el archivo del coach — integracion.

QUE CUBRE (contra la rama TEST real, con TestClient y sin levantar servidor)
---------------------------------------------------------------------------
1. Vista previa valida (`POST /wods/semana-archivo`): 7 dias, sin errores y
   SIN escribir ningun WOD en la base.
2. Publicacion valida (`POST /wods/programar-semana` con disciplina): crea 7
   WODs en estado `publicado`, con fecha y campos mapeados (`musculacion` ->
   `fuerza_habilidad`, descripcion -> `wod_principal`), del tenant correcto y
   vinculados a las clases de esa fecha + disciplina.
3. Vista del alumno: `GET /wods/hoy` y, para un dia futuro de la semana, el
   endpoint real `GET /wods/?fecha=AAAA-MM-DD` (el que usa el frontend en
   `useWodsFecha`).
4. Todo o nada: una semana con un dia invalido (fecha ilegible o falta
   nombre/descripcion) devuelve error explicito y deja CERO WODs nuevos.
5. Permisos: coach sin la disciplina vinculada -> 403; alumno -> 403; coach
   publicando sin disciplina -> 400. En los tres casos no se crea ningun WOD.
6. Publicar dos veces la misma semana reemplaza los WODs anteriores: quedan 7
   WODs en total, las clases apuntan a los nuevos, los anteriores se borran y
   el listado del dia devuelve uno.
7. Aislamiento: los WODs de un tenant no aparecen para un alumno de otro.
8. Si un WOD anterior tiene resultados de alumnos, la segunda publicacion
   responde 409 (menciona la fecha) y la base queda sin cambios.
9. Un WOD compartido con una clase de otra disciplina no se borra aunque la
   clase de esta publicacion se re-apunte.
10. Atomicidad: una segunda publicacion con un dia invalido (o un aviso
    invalido en medio del lote) no borra ni cambia los WODs anteriores.

Todos los datos se crean en tenants NUEVOS del fixture (principal + uno minimo
para aislamiento) y se borran en su `finally`. Falla cerrado si ENVIRONMENT no
es `test`, si `EMAIL_MODO` no es `noop` o si la URL de la base no es de TEST.
Nunca usa el tenant 1 ni datos existentes. No envia correos.

    cd backend && ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest tests/test_wod_semana_integracion.py -q -rs --noconftest
"""
import os
import sys
import uuid
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.config import is_test_db_url, settings
from app.core.security import create_access_token
from app.utils.santiago import hoy_santiago

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# Entrada de la planilla -> lo que guarda `normalizar_tipo` en la BD.
TIPOS_ENTRADA = ["For Time", "amrap ", "EMOM", "RFT", None, "For time", "AMRAP"]
TIPOS_ESPERADOS = ["For Time", "AMRAP", "EMOM", "Otro", "Otro", "For Time", "AMRAP"]


def _insertar_usuario(db, tenant_id, rol, correo, nombre):
    return db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash,
                              rol, activo, estado, created_at)
        VALUES (:t, :r, :nom, :c, 'x', :rol, true, 'activo', now())
        RETURNING id"""),
        {"t": tenant_id, "r": uuid.uuid4().hex[:10], "nom": nombre,
         "c": correo, "rol": rol}).scalar()


def _auth(usuario_id, tenant_id, rol, correo):
    return {"Authorization": "Bearer " + create_access_token({
        "usuario_id": usuario_id, "tenant_id": tenant_id,
        "rol": rol, "correo": correo,
    })}


@pytest.fixture(scope="module")
def db():
    """Sesion contra la MISMA rama TEST que ve la API (falla cerrado)."""
    from app.db.database import SessionLocal

    if (os.getenv("ENVIRONMENT") or "").strip().lower() != "test":
        pytest.fail("ENVIRONMENT debe ser 'test' para correr esta integracion "
                    "(nunca production)")
    if (settings.EMAIL_MODO or "").strip().lower() != "noop":
        pytest.fail("EMAIL_MODO debe ser 'noop': este test no puede enviar "
                    "correos reales")
    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad "
                    "(define ENVIRONMENT=test / revisa .env.test)")
    if settings.DIRECT_URL and not is_test_db_url(settings.DIRECT_URL):
        pytest.fail("DIRECT_URL no es una rama de TEST: aborto por seguridad "
                    "(borra DIRECT_URL del entorno / revisa .env.test)")
    sesion = SessionLocal()
    yield sesion
    sesion.close()


@pytest.fixture(scope="module")
def cliente():
    """TestClient de la app real, sin levantar uvicorn ni ejecutar el lifespan."""
    from fastapi.testclient import TestClient

    from app.main import app
    return TestClient(app)


@pytest.fixture()
def escenario(db):
    """Tenant principal (coach/alumno/disciplina/clases de la semana) + tenant B."""
    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}"
    hoy = hoy_santiago()
    fechas = [hoy + timedelta(days=i) for i in range(7)]
    t = t_b = None
    try:
        t = db.execute(text("""
            INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
            VALUES (:n, :s, :pub, true, now()) RETURNING id"""),
            {"n": f"Box WOD Semana {sufijo}",
             "s": f"box-wod-semana-{sufijo}", "pub": str(uuid.uuid4())}).scalar()

        correo_coach = f"coach.wodsem.{sufijo}@test.local"
        correo_coach_sin = f"coach.sin.{sufijo}@test.local"
        correo_alumno = f"alumno.wodsem.{sufijo}@test.local"
        coach = _insertar_usuario(db, t, "coach", correo_coach, "Coach WOD Semana")
        coach_sin = _insertar_usuario(
            db, t, "coach", correo_coach_sin, "Coach Sin Disciplina")
        alumno = _insertar_usuario(db, t, "alumno", correo_alumno, "Alumno WOD Semana")

        disc = db.execute(text(
            "INSERT INTO disciplinas (tenant_id, nombre, activo) "
            "VALUES (:t, :n, true) RETURNING id"),
            {"t": t, "n": f"CrossFit WOD Semana {sufijo}"}).scalar()
        horario = db.execute(text("""
            INSERT INTO horarios (tenant_id, disciplina_id, dia_semana,
                                  hora_inicio, hora_fin, cupo_maximo, activo)
            VALUES (:t, :d, :dia, '00:00', '01:00', 20, true) RETURNING id"""),
            {"t": t, "d": disc, "dia": hoy.weekday()}).scalar()
        db.execute(text("""
            INSERT INTO coach_disciplinas (tenant_id, coach_id, disciplina_id, activo)
            VALUES (:t, :c, :d, true)"""),
            {"t": t, "c": coach, "d": disc})
        # Una clase por cada dia de la semana para la disciplina principal.
        clases = []
        for fecha in fechas:
            clases.append(db.execute(text("""
                INSERT INTO clases (tenant_id, horario_base_id, coach_id,
                                    disciplina_id, fecha, hora_inicio, hora_fin,
                                    cupo_maximo, cupo_original,
                                    asistentes_confirmados, cancelada)
                VALUES (:t, :h, :co, :d, :f, '00:00', '01:00', 20, 20, 0, false)
                RETURNING id"""),
                {"t": t, "h": horario, "co": coach, "d": disc,
                 "f": fecha}).scalar())

        # Segundo tenant minimo para el test de aislamiento.
        t_b = db.execute(text("""
            INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
            VALUES (:n, :s, :pub, true, now()) RETURNING id"""),
            {"n": f"Box B WOD Semana {sufijo}",
             "s": f"box-b-wod-semana-{sufijo}", "pub": str(uuid.uuid4())}).scalar()
        correo_alumno_b = f"alumno.b.{sufijo}@test.local"
        alumno_b = _insertar_usuario(
            db, t_b, "alumno", correo_alumno_b, "Alumno B WOD Semana")
        db.commit()
    except Exception:
        db.rollback()
        raise

    yield {
        "tenant": t, "tenant_b": t_b, "hoy": hoy, "fechas": fechas,
        "sufijo": sufijo, "coach": coach, "coach_sin": coach_sin,
        "alumno": alumno, "alumno_b": alumno_b, "disc": disc,
        "horario": horario, "clases": clases,
        "coach_headers": _auth(coach, t, "coach", correo_coach),
        "coach_sin_headers": _auth(coach_sin, t, "coach", correo_coach_sin),
        "alumno_headers": _auth(alumno, t, "alumno", correo_alumno),
        "alumno_b_headers": _auth(alumno_b, t_b, "alumno", correo_alumno_b),
    }

    # Limpieza: primero las tablas que referencian a otras, despues los tenants.
    db.rollback()
    try:
        for tenant_id in (t, t_b):
            if tenant_id is None:
                continue
            for tabla in (
                "wod_resultados", "reservas", "clases", "horarios",
                "coach_disciplinas", "suscripciones", "planes",
                "avisos_marketing", "wods", "notificaciones_enviadas",
                "usuarios", "disciplinas",
            ):
                db.execute(text(f"DELETE FROM {tabla} WHERE tenant_id = :t"),
                           {"t": tenant_id})
            db.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": tenant_id})
        db.commit()
    except Exception as e:  # noqa: BLE001 — la limpieza no debe tapar el test
        db.rollback()
        print(f"\n[WARN] no se pudo limpiar el escenario WOD Semana: {e}")


def _planilla_semana(fechas, tipos=None):
    """Planilla en memoria (bytes), sin escribir archivos a disco."""
    wb = Workbook()
    hoja = wb.active
    for i, fecha in enumerate(fechas):
        tipo = TIPOS_ENTRADA[i] if tipos is None else tipos[i]
        hoja.append([
            fecha,
            f"Calentamiento {i + 1}",
            f"Musculacion {i + 1}",
            f"WOD Semana {i + 1}",
            tipo,
            f"Bloque {i + 1}",
            None,
        ])
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _subir_planilla(cliente, headers, contenido, nombre="semana.xlsx"):
    return cliente.post(
        "/api/v1/wods/semana-archivo",
        headers=headers,
        files={"archivo": (nombre, contenido, XLSX)},
    )


def _dias_desde_vista_previa(cliente, headers, fechas, tipos=None):
    r = _subir_planilla(cliente, headers, _planilla_semana(fechas, tipos))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["errores"] == [], body["errores"]
    assert len(body["dias"]) == len(fechas)
    return body["dias"]


def _publicar_semana(cliente, headers, dias, disciplina_id=None):
    params = {}
    if disciplina_id is not None:
        params["disciplina_id"] = disciplina_id
    return cliente.post(
        "/api/v1/wods/programar-semana",
        params=params,
        headers=headers,
        json={"dias": dias},
    )


def _contar_wods(db, tenant_id):
    db.expire_all()
    return db.execute(
        text("SELECT COUNT(*) FROM wods WHERE tenant_id = :t"),
        {"t": tenant_id},
    ).scalar()


def _ids_wods(db, tenant_id):
    db.expire_all()
    return set(db.execute(
        text("SELECT id FROM wods WHERE tenant_id = :t"),
        {"t": tenant_id},
    ).scalars().all())


def _clases_wod_por_fecha(db, tenant_id, disciplina_id):
    db.expire_all()
    filas = db.execute(text("""
        SELECT fecha, wod_id FROM clases
        WHERE tenant_id = :t AND disciplina_id = :d
    """), {"t": tenant_id, "d": disciplina_id}).mappings().all()
    return {fila["fecha"]: fila["wod_id"] for fila in filas}


def test_1_vista_previa_valida_devuelve_7_dias_y_no_escribe_wods(
    cliente, db, escenario,
):
    tenant = escenario["tenant"]
    fechas = escenario["fechas"]
    antes = _contar_wods(db, tenant)
    assert antes == 0, "el tenant nuevo arranca sin WODs"

    r = _subir_planilla(cliente, escenario["coach_headers"],
                        _planilla_semana(fechas))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["errores"] == []
    assert len(body["dias"]) == 7
    assert [d["fecha"] for d in body["dias"]] == [f.isoformat() for f in fechas]
    primero = body["dias"][0]
    assert primero["wod_nombre"] == "WOD Semana 1"
    assert primero["musculacion"] == "Musculacion 1"
    assert primero["wod_descripcion"] == "Bloque 1"
    assert primero["wod_tipo"] == "For Time"
    assert body["dias"][4]["wod_tipo"] == "Otro"  # RFT -> Otro

    assert _contar_wods(db, tenant) == antes, \
        "la vista previa NO puede crear ningun WOD"


def test_2_publicar_semana_crea_7_wods_publicados_y_vincula_clases(
    cliente, db, escenario,
):
    tenant = escenario["tenant"]
    fechas = escenario["fechas"]
    disc = escenario["disc"]
    dias = _dias_desde_vista_previa(
        cliente, escenario["coach_headers"], fechas)

    r = _publicar_semana(
        cliente, escenario["coach_headers"], dias, disciplina_id=disc)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["dias"] == 7
    assert body["clases_vinculadas"] == 7
    assert len(body["creados"]) == 7

    filas = db.execute(text("""
        SELECT id, tenant_id, fecha, titulo, calentamiento, fuerza_habilidad,
               wod_principal, tipo_metcon, estado::text AS estado
        FROM wods WHERE tenant_id = :t ORDER BY fecha
    """), {"t": tenant}).mappings().all()
    assert len(filas) == 7, "se crea exactamente un WOD por dia de la semana"
    por_fecha = {f["fecha"]: f for f in filas}
    for i, fecha in enumerate(fechas):
        fila = por_fecha[fecha]
        assert fila["tenant_id"] == tenant
        assert fila["estado"] == "publicado"
        assert fila["titulo"] == f"WOD Semana {i + 1}"
        assert fila["calentamiento"] == f"Calentamiento {i + 1}"
        assert fila["fuerza_habilidad"] == f"Musculacion {i + 1}", \
            "musculacion del .xlsx se mapea a fuerza_habilidad"
        assert fila["wod_principal"] == f"Bloque {i + 1}", \
            "la descripcion del .xlsx se mapea a wod_principal"
        assert fila["tipo_metcon"] == TIPOS_ESPERADOS[i]

    # La disciplina no vive en `wods`: queda representada por las clases
    # (clases.wod_id + clases.disciplina_id) de ese mismo tenant.
    filas_clases = db.execute(text("""
        SELECT id, fecha, wod_id
        FROM clases
        WHERE tenant_id = :t AND disciplina_id = :d
        ORDER BY fecha
    """), {"t": tenant, "d": disc}).mappings().all()
    assert len(filas_clases) == 7
    clase_por_fecha = {c["fecha"]: c for c in filas_clases}
    creados_por_fecha = {c["fecha"]: c for c in body["creados"]}
    for fecha in fechas:
        clase = clase_por_fecha[fecha]
        assert clase["wod_id"] == por_fecha[fecha]["id"]
        creado = creados_por_fecha[fecha.isoformat()]
        assert creado["wod_id"] == por_fecha[fecha]["id"]
        assert clase["id"] in creado["clase_ids"]


def test_3_alumno_ve_wod_de_hoy_y_de_un_dia_futuro(
    cliente, db, escenario,
):
    hoy = escenario["hoy"]
    fechas = escenario["fechas"]
    disc = escenario["disc"]
    dias = _dias_desde_vista_previa(
        cliente, escenario["coach_headers"], fechas)
    r = _publicar_semana(
        cliente, escenario["coach_headers"], dias, disciplina_id=disc)
    assert r.status_code == 200, r.text

    # Hoy: endpoint del WOD del dia.
    r = cliente.get("/api/v1/wods/hoy", headers=escenario["alumno_headers"])
    assert r.status_code == 200, r.text
    wod_hoy = r.json()
    assert wod_hoy is not None, "el alumno debe ver el WOD de hoy"
    assert wod_hoy["fecha"] == hoy.isoformat()
    assert wod_hoy["titulo"] == "WOD Semana 1"
    assert wod_hoy["calentamiento"] == "Calentamiento 1"
    assert wod_hoy["fuerza_habilidad"] == "Musculacion 1"
    assert wod_hoy["wod_principal"] == "Bloque 1"
    assert wod_hoy["estado"] == "publicado"

    # Dia futuro: el endpoint real es GET /api/v1/wods/?fecha=AAAA-MM-DD
    # (`listar_wods`, el mismo que consume `useWodsFecha` en el frontend).
    futuro = fechas[2]
    r = cliente.get(
        "/api/v1/wods/",
        params={"fecha": futuro.isoformat(), "estado": "publicado"},
        headers=escenario["alumno_headers"],
    )
    assert r.status_code == 200, r.text
    items = r.json()
    assert len(items) == 1
    wod_futuro = items[0]
    assert wod_futuro["fecha"] == futuro.isoformat()
    assert wod_futuro["titulo"] == "WOD Semana 3"
    assert wod_futuro["wod_principal"] == "Bloque 3"
    assert wod_futuro["estado"] == "publicado"

    # El detalle individual del mismo WOD tambien es accesible para el alumno.
    r = cliente.get(
        f"/api/v1/wods/{wod_futuro['id']}",
        headers=escenario["alumno_headers"],
    )
    assert r.status_code == 200, r.text
    assert r.json()["id"] == wod_futuro["id"]


def test_4_semana_con_un_dia_invalido_no_publica_nada(
    cliente, db, escenario,
):
    tenant = escenario["tenant"]
    fechas = escenario["fechas"]
    disc = escenario["disc"]
    antes = _contar_wods(db, tenant)
    assert antes == 0

    # Vista previa con una fecha ilegible: error explicito y 6 dias validos.
    fechas_malas = list(fechas)
    fechas_malas[3] = "2026-13-40"
    r = _subir_planilla(cliente, escenario["coach_headers"],
                        _planilla_semana(fechas_malas))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["errores"], "la fecha ilegible debe reportarse en errores"
    assert any("fecha" in e.lower() for e in body["errores"])
    assert len(body["dias"]) == 6
    assert _contar_wods(db, tenant) == antes

    dias = _dias_desde_vista_previa(
        cliente, escenario["coach_headers"], fechas)

    # Body con una fecha ilegible: 422 antes del handler -> cero WODs.
    con_fecha_mala = [dict(d) for d in dias]
    con_fecha_mala[2]["fecha"] = "no-es-fecha"
    r = _publicar_semana(
        cliente, escenario["coach_headers"], con_fecha_mala, disciplina_id=disc)
    assert r.status_code == 422, r.text
    assert "fecha" in r.text.lower()
    assert _contar_wods(db, tenant) == antes

    # Body con un dia sin nombre de WOD: 422 y cero WODs.
    sin_nombre = [dict(d) for d in dias]
    sin_nombre[1].pop("wod_nombre")
    r = _publicar_semana(
        cliente, escenario["coach_headers"], sin_nombre, disciplina_id=disc)
    assert r.status_code == 422, r.text
    assert "wod_nombre" in r.text
    assert _contar_wods(db, tenant) == antes

    # Body con un dia sin descripcion de WOD: 422 y cero WODs.
    sin_descripcion = [dict(d) for d in dias]
    sin_descripcion[4].pop("wod_descripcion")
    r = _publicar_semana(
        cliente, escenario["coach_headers"], sin_descripcion, disciplina_id=disc)
    assert r.status_code == 422, r.text
    assert "wod_descripcion" in r.text
    assert _contar_wods(db, tenant) == antes


def test_5_permisos_de_publicacion(cliente, db, escenario):
    tenant = escenario["tenant"]
    fechas = escenario["fechas"]
    disc = escenario["disc"]
    dias = _dias_desde_vista_previa(
        cliente, escenario["coach_headers"], fechas)
    antes = _contar_wods(db, tenant)
    assert antes == 0

    # Coach SIN la disciplina vinculada en coach_disciplinas -> 403.
    r = _publicar_semana(
        cliente, escenario["coach_sin_headers"], dias, disciplina_id=disc)
    assert r.status_code == 403, r.text
    assert _contar_wods(db, tenant) == antes

    # Alumno intentando publicar -> 403 (get_current_coach).
    r = _publicar_semana(
        cliente, escenario["alumno_headers"], dias, disciplina_id=disc)
    assert r.status_code == 403, r.text
    assert "coach" in r.json().get("detail", "").lower()
    assert _contar_wods(db, tenant) == antes

    # Coach publicando SIN disciplina_id -> 400.
    r = _publicar_semana(cliente, escenario["coach_headers"], dias)
    assert r.status_code == 400, r.text
    assert "disciplina_id" in r.json().get("detail", "")
    assert _contar_wods(db, tenant) == antes


def test_6_publicar_dos_veces_misma_semana_reemplaza_los_wods_anteriores(
    cliente, db, escenario,
):
    """Republicar la misma semana y disciplina reemplaza los WODs anteriores:
    quedan 7 WODs en total (no 14), las clases apuntan a los nuevos, los
    anteriores ya no existen y el listado del dia devuelve 1.
    """
    tenant = escenario["tenant"]
    fechas = escenario["fechas"]
    disc = escenario["disc"]
    hoy = escenario["hoy"]
    dias = _dias_desde_vista_previa(
        cliente, escenario["coach_headers"], fechas)

    r1 = _publicar_semana(
        cliente, escenario["coach_headers"], dias, disciplina_id=disc)
    assert r1.status_code == 200, r1.text
    ids1 = {c["wod_id"] for c in r1.json()["creados"]}
    assert len(ids1) == 7
    assert _contar_wods(db, tenant) == 7

    r2 = _publicar_semana(
        cliente, escenario["coach_headers"], dias, disciplina_id=disc)
    assert r2.status_code == 200, r2.text
    body2 = r2.json()
    ids2 = {c["wod_id"] for c in body2["creados"]}
    assert len(ids2) == 7
    assert ids1.isdisjoint(ids2), "la segunda publicacion crea WODs nuevos"
    assert set(body2.get("wods_reemplazados", [])) == ids1, \
        "los 7 WODs anteriores se informan como reemplazados"
    assert _contar_wods(db, tenant) == 7, \
        "quedan 7 WODs en total: los anteriores se borran, no se duplican"
    assert _ids_wods(db, tenant) == ids2, \
        "los WODs de la primera publicacion ya no existen en la base"

    clases = _clases_wod_por_fecha(db, tenant, disc)
    assert len(clases) == 7
    assert set(clases.values()) == ids2, \
        "las clases quedan apuntando a los WODs de la segunda publicacion"

    # El listado del dia devuelve un solo WOD (nuevo) para el alumno.
    r = cliente.get(
        "/api/v1/wods/",
        params={"fecha": hoy.isoformat(), "estado": "publicado"},
        headers=escenario["alumno_headers"],
    )
    assert r.status_code == 200, r.text
    assert len(r.json()) == 1
    assert r.json()[0]["id"] in ids2
    assert r.json()[0]["titulo"] == "WOD Semana 1"


def test_7_aislamiento_entre_tenants(cliente, db, escenario):
    tenant = escenario["tenant"]
    tenant_b = escenario["tenant_b"]
    fechas = escenario["fechas"]
    disc = escenario["disc"]
    hoy = escenario["hoy"]
    dias = _dias_desde_vista_previa(
        cliente, escenario["coach_headers"], fechas)

    r = _publicar_semana(
        cliente, escenario["coach_headers"], dias, disciplina_id=disc)
    assert r.status_code == 200, r.text
    assert _contar_wods(db, tenant) == 7
    assert _contar_wods(db, tenant_b) == 0

    # El alumno del otro tenant no ve nada: ni por fecha, ni el listado
    # completo, ni el WOD de hoy.
    r = cliente.get(
        "/api/v1/wods/",
        params={"fecha": hoy.isoformat()},
        headers=escenario["alumno_b_headers"],
    )
    assert r.status_code == 200, r.text
    assert r.json() == []

    r = cliente.get("/api/v1/wods/", headers=escenario["alumno_b_headers"])
    assert r.status_code == 200, r.text
    assert r.json() == []

    r = cliente.get("/api/v1/wods/hoy", headers=escenario["alumno_b_headers"])
    assert r.status_code == 200, r.text
    assert r.json() is None

    # Contraste: el alumno del tenant que publico si ve su WOD de hoy.
    r = cliente.get("/api/v1/wods/hoy", headers=escenario["alumno_headers"])
    assert r.status_code == 200, r.text
    assert r.json() is not None
    assert r.json()["titulo"] == "WOD Semana 1"


def test_8_republicar_con_resultado_de_alumno_rechaza_409_sin_cambios(
    cliente, db, escenario,
):
    tenant = escenario["tenant"]
    fechas = escenario["fechas"]
    disc = escenario["disc"]
    dias = _dias_desde_vista_previa(
        cliente, escenario["coach_headers"], fechas)

    r1 = _publicar_semana(
        cliente, escenario["coach_headers"], dias, disciplina_id=disc)
    assert r1.status_code == 200, r1.text
    creados_por_fecha = {c["fecha"]: c["wod_id"] for c in r1.json()["creados"]}
    ids1 = set(creados_por_fecha.values())
    assert len(ids1) == 7

    fecha_afectada = fechas[1]
    wod_afectado = creados_por_fecha[fecha_afectada.isoformat()]
    resultado_id = db.execute(text("""
        INSERT INTO wod_resultados (tenant_id, alumno_id, wod_id, modo,
                                    tiempo_segundos, created_at)
        VALUES (:t, :u, :w, 'rx', 845, now()) RETURNING id
    """), {"t": tenant, "u": escenario["alumno"],
           "w": wod_afectado}).scalar()
    db.commit()

    clases_antes = _clases_wod_por_fecha(db, tenant, disc)
    assert _contar_wods(db, tenant) == 7

    r2 = _publicar_semana(
        cliente, escenario["coach_headers"], dias, disciplina_id=disc)
    assert r2.status_code == 409, r2.text
    detalle = r2.json().get("detail", "")
    assert fecha_afectada.isoformat() in detalle
    assert "ya tiene resultados" in detalle

    # La base queda IDENTICA: no se crean WODs nuevos, no se borran los
    # anteriores, las clases conservan su wod_id y el resultado sigue intacto.
    assert _contar_wods(db, tenant) == 7
    assert _ids_wods(db, tenant) == ids1
    assert _clases_wod_por_fecha(db, tenant, disc) == clases_antes
    resultado = db.execute(
        text("SELECT id, wod_id FROM wod_resultados WHERE id = :r"),
        {"r": resultado_id},
    ).mappings().first()
    assert resultado is not None
    assert resultado["wod_id"] == wod_afectado


def test_9_wod_compartido_con_otra_disciplina_no_se_borra(
    cliente, db, escenario,
):
    tenant = escenario["tenant"]
    fechas = escenario["fechas"]
    disc = escenario["disc"]
    sufijo = escenario["sufijo"]
    dias = _dias_desde_vista_previa(
        cliente, escenario["coach_headers"], fechas)

    r1 = _publicar_semana(
        cliente, escenario["coach_headers"], dias, disciplina_id=disc)
    assert r1.status_code == 200, r1.text
    wods1 = {c["fecha"]: c["wod_id"] for c in r1.json()["creados"]}
    old_compartido = wods1[fechas[0].isoformat()]

    # Otra disciplina del mismo tenant con una clase que tambien usa ese WOD.
    disc_otra = db.execute(text(
        "INSERT INTO disciplinas (tenant_id, nombre, activo) "
        "VALUES (:t, :n, true) RETURNING id"),
        {"t": tenant, "n": f"Gap WOD Semana {sufijo}"}).scalar()
    horario_otra = db.execute(text("""
        INSERT INTO horarios (tenant_id, disciplina_id, dia_semana,
                              hora_inicio, hora_fin, cupo_maximo, activo)
        VALUES (:t, :d, :dia, '02:00', '03:00', 20, true) RETURNING id"""),
        {"t": tenant, "d": disc_otra, "dia": fechas[0].weekday()}).scalar()
    clase_otra = db.execute(text("""
        INSERT INTO clases (tenant_id, horario_base_id, coach_id, disciplina_id,
                            fecha, hora_inicio, hora_fin, cupo_maximo,
                            cupo_original, asistentes_confirmados, cancelada,
                            wod_id)
        VALUES (:t, :h, :co, :d, :f, '02:00', '03:00', 20, 20, 0, false, :w)
        RETURNING id"""),
        {"t": tenant, "h": horario_otra, "co": escenario["coach"],
         "d": disc_otra, "f": fechas[0], "w": old_compartido}).scalar()
    db.commit()

    r2 = _publicar_semana(
        cliente, escenario["coach_headers"], dias, disciplina_id=disc)
    assert r2.status_code == 200, r2.text
    body2 = r2.json()
    ids_nuevos = {c["wod_id"] for c in body2["creados"]}
    reemplazados = set(body2.get("wods_reemplazados", []))
    assert old_compartido not in reemplazados, \
        "el WOD compartido con otra disciplina no se borra"
    assert len(reemplazados) == 6
    assert _contar_wods(db, tenant) == 8, \
        "quedan los 7 nuevos + el WOD compartido que sigue en uso"
    assert _ids_wods(db, tenant) == ids_nuevos | {old_compartido}

    clases_main = _clases_wod_por_fecha(db, tenant, disc)
    assert set(clases_main.values()) == ids_nuevos
    assert clases_main[fechas[0]] != old_compartido
    wod_en_clase_otra = db.execute(
        text("SELECT wod_id FROM clases WHERE id = :c"), {"c": clase_otra},
    ).scalar()
    assert wod_en_clase_otra == old_compartido, \
        "la clase de la otra disciplina sigue apuntando al WOD compartido"


def test_10_atomicidad_segunda_publicacion_invalida_no_borra_anteriores(
    cliente, db, escenario,
):
    tenant = escenario["tenant"]
    fechas = escenario["fechas"]
    disc = escenario["disc"]
    hoy = escenario["hoy"]
    dias = _dias_desde_vista_previa(
        cliente, escenario["coach_headers"], fechas)

    r1 = _publicar_semana(
        cliente, escenario["coach_headers"], dias, disciplina_id=disc)
    assert r1.status_code == 200, r1.text
    ids1 = {c["wod_id"] for c in r1.json()["creados"]}
    clases_antes = _clases_wod_por_fecha(db, tenant, disc)
    assert _contar_wods(db, tenant) == 7

    # Segunda publicacion con un dia sin nombre -> 422 antes del handler.
    con_dia_malo = [dict(d) for d in dias]
    con_dia_malo[3].pop("wod_nombre")
    r = _publicar_semana(
        cliente, escenario["coach_headers"], con_dia_malo, disciplina_id=disc)
    assert r.status_code == 422, r.text
    assert _contar_wods(db, tenant) == 7
    assert _ids_wods(db, tenant) == ids1
    assert _clases_wod_por_fecha(db, tenant, disc) == clases_antes

    # Aviso invalido en medio del lote: el handler alcanza a crear WODs y
    # re-apuntar clases antes de fallar, pero el rollback deja todo igual.
    con_aviso_malo = [dict(d) for d in dias]
    con_aviso_malo[5]["aviso"] = "x" * 5000
    r = _publicar_semana(
        cliente, escenario["coach_headers"], con_aviso_malo, disciplina_id=disc)
    assert r.status_code == 400, r.text
    assert "aviso" in r.text.lower()
    assert _contar_wods(db, tenant) == 7
    assert _ids_wods(db, tenant) == ids1
    assert _clases_wod_por_fecha(db, tenant, disc) == clases_antes

    # El listado del dia sigue mostrando un solo WOD, el de la primera semana.
    r = cliente.get(
        "/api/v1/wods/",
        params={"fecha": hoy.isoformat(), "estado": "publicado"},
        headers=escenario["alumno_headers"],
    )
    assert r.status_code == 200, r.text
    assert len(r.json()) == 1
    assert r.json()[0]["id"] == clases_antes[hoy]


def test_11_plantilla_semana_permisos_y_descarga(cliente, db, escenario):
    """Plantilla .xlsx de la semana siguiente: la bajan el coach y el administrador.

    * 200 con el Content-Type del .xlsx y `Content-Disposition: attachment` con la fecha
      del lunes de la semana siguiente;
    * el archivo se abre como Excel y trae las 6 fechas (lunes a sábado);
    * el alumno recibe 403 (`get_current_coach`) y sin sesión es 401;
    * NO escribe nada: los WODs del tenant siguen en cero.
    """
    from app.services.wod_semana import (NOMBRE_HOJA_SEMANA,
                                         lunes_de_la_semana_siguiente)

    lunes = lunes_de_la_semana_siguiente(hoy_santiago())
    url = "/api/v1/wods/plantilla-semana"

    r = cliente.get(url, headers=escenario["coach_headers"])
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == XLSX
    assert r.headers["content-disposition"] == (
        f'attachment; filename="plantilla-wods-semana-{lunes.isoformat()}.xlsx"')

    wb = load_workbook(BytesIO(r.content))
    assert wb.sheetnames == [NOMBRE_HOJA_SEMANA, "Instrucciones"]
    hoja = wb.active
    fechas = [hoja.cell(row=fila, column=1).value for fila in range(2, 8)]
    assert [fecha.date() for fecha in fechas] == [
        lunes + timedelta(days=i) for i in range(6)]

    # IDA Y VUELTA con los bytes TAL CUAL se descargan: se llenan las 6 filas y el
    # lector del endpoint de subida (`leer_archivo`) los acepta sin un solo error.
    from app.services.wod_semana import leer_archivo
    for fila in range(2, 8):
        hoja.cell(row=fila, column=4, value=f"WOD {fila}")        # wod_nombre
        hoja.cell(row=fila, column=5, value="For Time")            # wod_tipo
        hoja.cell(row=fila, column=6, value="21-15-9 Thrusters y Pull-ups")
    lleno = BytesIO()
    wb.save(lleno)
    dias, errores = leer_archivo(lleno.getvalue())
    assert errores == []
    assert [dia["fecha"] for dia in dias] == [
        lunes + timedelta(days=i) for i in range(6)]

    # Administrador: mismo permiso que el resto de la semana del coach.
    correo_admin = f"admin.wodsem.{escenario['sufijo']}@test.local"
    admin = _insertar_usuario(db, escenario["tenant"], "administrador",
                              correo_admin, "Admin WOD Semana")
    db.commit()
    r_admin = cliente.get(url, headers=_auth(
        admin, escenario["tenant"], "administrador", correo_admin))
    assert r_admin.status_code == 200, r_admin.text
    assert r_admin.headers["content-type"] == XLSX

    # Alumno: 403. Sin sesión: 401.
    r_alumno = cliente.get(url, headers=escenario["alumno_headers"])
    assert r_alumno.status_code == 403, r_alumno.text
    r_anon = cliente.get(url)
    assert r_anon.status_code == 401, r_anon.text

    # Es una descarga: no escribe ningún WOD.
    assert _contar_wods(db, escenario["tenant"]) == 0





