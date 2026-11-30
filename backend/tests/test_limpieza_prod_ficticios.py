"""Tests AISLADOS del script de limpieza de datos ficticios (sin base, sin Neon).

Qué fija este archivo:
  A. Allowlist exacta: acepta demo.prod.*, ml.seed.*, seed.*@urbanbox.test y
     @load.test; rechaza las cuentas protegidas y cualquier correo de afuera.
  B. `--destino prod` aborta con 2 y sin `LIMPIEZA_BRANCH_URL` aborta con 2.
  C. La URL de la rama no puede ser PROD, TEST ni un endpoint retirado.
  D. La selección (con SQLite en memoria / mocks) excluye protegidos y roles
     administrativos, y el límite de usuarios se respeta.
  E. El orden de borrado es hijos → padres y los manifests no llevan datos
     sensibles.
  F. El script NO tiene `.commit(` ni usa `settings.DATABASE_URL` ni
     `app.db.database`: la fase 1 sólo puede hacer ROLLBACK.

Correr (aislado, sin conftest ni servidor):
    py -3.12 -m pytest backend/tests/test_limpieza_prod_ficticios.py -q --noconftest
"""
from __future__ import annotations

import contextlib
import csv
import importlib.util
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

BACKEND = Path(__file__).resolve().parents[1]
SCRIPT = BACKEND / "scripts" / "limpieza_prod_ficticios.py"


def _cargar():
    """Carga el script por ruta (backend/scripts no es un paquete)."""
    nombre = "limpieza_prod_ficticios_test"
    if nombre in sys.modules:
        return sys.modules[nombre]
    spec = importlib.util.spec_from_file_location(nombre, SCRIPT)
    modulo = importlib.util.module_from_spec(spec)
    # dataclass necesita el módulo registrado antes de ejecutar el cuerpo.
    sys.modules[nombre] = modulo
    spec.loader.exec_module(modulo)
    return modulo


mod = _cargar()

IDS_FALSOS = {
    "prod": "ep-prod-falso",
    "prod_ids": ("ep-prod-falso", "ep-prod-viejo"),
    "test_ids": ("ep-test-falso",),
    "retirados": ("ep-retirado-falso",),
}


# ── A. Allowlist exacta ─────────────────────────────────────────────────────
@pytest.mark.parametrize("correo", [
    "demo.prod.1@example.com",
    "demo.prod.anual.300@example.com",
    "ML.SEED.7@TEST.LOCAL",
    "seed.alumno1@urbanbox.test",
    "carga_k6_alumno0020@load.test",
    "  demo.prod.2@example.com  ",
])
def test_allowlist_acepta_los_cuatro_origenes(correo):
    assert mod.correo_en_allowlist(correo) is True


@pytest.mark.parametrize("correo", [
    "demo.admin@urbanbox.cl",
    "perez.patricio89+alumno@gmail.com",
    "sebamedina2022@gmail.com",
    "alguien@example.com",
    "seed@urbanbox.test",
    "x@load.test.evil.com",
    "demo.prod.1@example.com.evil",
    "demo.prod.@example.com",
])
def test_allowlist_rechaza_protegidos_y_desconocidos(correo):
    assert mod.correo_en_allowlist(correo) is False


def test_correos_protegidos_incluyen_instituto_y_alias_gmail():
    for correo in (
        "demo.admin@urbanbox.cl",
        "demo.coach@urbanbox.cl",
        "demo.alumno@urbanbox.cl",
        "perez.patricio89@gmail.com",
        "perez.patricio89+alumno@gmail.com",
        "perez.patricio89+coach@gmail.com",
        "perez.patricio.89+coach@gmail.com",
        "sebamedina2022@gmail.com",
        "sebamedina2022+alumno@gmail.com",
    ):
        assert mod.es_correo_protegido(correo) is True
    assert mod.es_correo_protegido("otro@gmail.com") is False
    assert mod.correos_protegidos_en(
        ["x@y.cl", "demo.coach@urbanbox.cl", "sebamedina2022+coach@gmail.com"]
    ) == ["demo.coach@urbanbox.cl", "sebamedina2022+coach@gmail.com"]


# ── B. Guards de configuración ──────────────────────────────────────────────
def test_destino_prod_aborta_con_codigo_2(capsys):
    assert mod.main(["--destino", "prod"]) == mod.EXIT_CONFIG
    assert "BLOQUEADO" in capsys.readouterr().out


def test_sin_limpieza_branch_url_aborta_con_codigo_2(monkeypatch, capsys):
    monkeypatch.delenv("LIMPIEZA_BRANCH_URL", raising=False)
    assert mod.main(["--destino", "branch", "--dry-run"]) == mod.EXIT_CONFIG
    assert "LIMPIEZA_BRANCH_URL no está definida" in capsys.readouterr().out


def test_url_prod_test_o_retirada_aborta():
    mod.validar_url_rama(
        "postgresql://u:secreto@ep-rama-nueva.neon.tech/db", IDS_FALSOS)
    for host in ("ep-prod-falso-pooler.us-west-2.aws.neon.tech",
                 "ep-test-falso-pooler.us-west-2.aws.neon.tech",
                 "ep-retirado-falso-pooler.us-west-2.aws.neon.tech"):
        with pytest.raises(mod.ErrorConfig):
            mod.validar_url_rama(f"postgresql://u:secreto@{host}/db", IDS_FALSOS)


def test_url_fuera_de_neon_aborta():
    with pytest.raises(mod.ErrorConfig):
        mod.validar_url_rama("postgresql://u:secreto@localhost/db", IDS_FALSOS)
    with pytest.raises(mod.ErrorConfig):
        mod.validar_url_rama("mysql://u:secreto@ep-x.neon.tech/db", IDS_FALSOS)


def test_url_igual_a_la_del_entorno_aborta():
    url = "postgresql://u:secreto@ep-rama-nueva.neon.tech/db"
    ids = dict(IDS_FALSOS, urls=(url,))
    with pytest.raises(mod.ErrorConfig):
        mod.validar_url_rama(url, ids)


# ── C. Selección con SQLite en memoria / mocks ──────────────────────────────
def test_seleccion_con_sqlite_en_memoria_excluye_protegidos():
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE usuarios (id INTEGER, correo TEXT, rol TEXT, created_at TEXT)")
    con.executemany(
        "INSERT INTO usuarios VALUES (?, ?, ?, ?)",
        [
            (1, "demo.prod.1@example.com", "alumno", "2026-10-02"),
            (2, "demo.prod.anual.300@example.com", "alumno", "2026-10-02"),
            (3, "seed.1@urbanbox.test", "alumno", "2026-10-02"),
            (4, "demo.admin@urbanbox.cl", "administrador", "2026-10-02"),
            (5, "perez.patricio89+alumno@gmail.com", "alumno", "2026-10-02"),
            (6, "alumno.real@example.com", "alumno", "2026-10-02"),
        ],
    )
    filas = [
        {"id": i, "correo": c, "rol": r, "created_at": f}
        for i, c, r, f in con.execute(
            "SELECT id, correo, rol, created_at FROM usuarios ORDER BY id")
    ]
    seleccion = mod.seleccionar_usuarios(filas)
    assert [u["id"] for u in seleccion] == [1, 2, 3]
    con.close()


def test_seleccion_respeta_la_lista_de_protegidos_inyectada():
    filas = [{"id": 1, "correo": "seed.1@urbanbox.test", "rol": "alumno"}]
    assert mod.seleccionar_usuarios(filas) != []
    assert mod.seleccionar_usuarios(
        filas, protegidos={"seed.1@urbanbox.test"}) == []


def test_roles_administrador_y_coach_se_detectan():
    filas = [
        {"id": 1, "correo": "demo.prod.1@example.com", "rol": "alumno"},
        {"id": 2, "correo": "demo.prod.2@example.com", "rol": "coach"},
        {"id": 3, "correo": "demo.prod.3@example.com", "rol": "administrador"},
    ]
    malos = mod.usuarios_con_rol_no_permitido(filas)
    assert [u["id"] for u in malos] == [2, 3]
    with pytest.raises(mod.ErrorProtegido):
        mod.revisar_guards_usuarios(filas)


def test_limite_de_usuarios_aborta_fuera_de_umbral():
    mod.validar_limite_usuarios(700, 700)
    with pytest.raises(mod.ErrorConteo):
        mod.validar_limite_usuarios(701, 700)


def test_clase_del_seed_solo_sin_datos_reales():
    assert mod.puede_borrarse_clase(10, 0, 0) is True
    assert mod.puede_borrarse_clase(10, 1, 0) is False
    assert mod.puede_borrarse_clase(10, 0, 1) is False
    assert mod.puede_borrarse_clase(None, 0, 0) is False


def test_clases_a_recalcular_excluye_las_del_seed():
    reservas = [{"clase_id": 10}, {"clase_id": 20}, {"clase_id": None}]
    assert mod.clases_a_recalcular(reservas, [10]) == {20}


def test_conceptos_usuarios_suman_total():
    filas = [
        {"id": 1, "correo": "demo.prod.1@example.com"},
        {"id": 2, "correo": "seed.1@urbanbox.test"},
        {"id": 3, "correo": "demo.admin@urbanbox.cl"},
        {"id": 4, "correo": "real1@example.com"},
        {"id": 5, "correo": "real2@example.com"},
    ]
    c = mod.conceptos_usuarios(filas, [1, 2])
    assert c == {"ficticios": 2, "protegidos": 1, "reales": 2, "total": 5}


# ── C bis. KEEP_EMAILS y regla "resto" ──────────────────────────────────────
def _filas_keep_resto():
    return [
        {"id": 1, "correo": "jesusmiranda26@gmail.com",
         "rol": "administrador", "created_at": "2026-01-01"},
        {"id": 2, "correo": "jmirandai1985@gmail.com",
         "rol": "alumno", "created_at": "2026-01-02"},
        {"id": 3, "correo": "jesussport2022@gmail.com",
         "rol": "coach", "created_at": "2026-01-03"},
        {"id": 4, "correo": "jesusmirandaiturriaga@gmail.com",
         "rol": "alumno", "created_at": "2026-01-04"},
        {"id": 5, "correo": "demo.admin@urbanbox.cl",
         "rol": "administrador", "created_at": "2026-01-05"},
        {"id": 6, "correo": "perez.patricio89+coach@gmail.com",
         "rol": "alumno", "created_at": "2026-01-06"},
        {"id": 7, "correo": "demo.prod.1@example.com",
         "rol": "alumno", "created_at": "2026-01-07"},
        {"id": 8, "correo": "coach.real@example.com",
         "rol": "coach", "created_at": "2026-01-08"},
        {"id": 9, "correo": "admin.real@example.com",
         "rol": "administrador", "created_at": "2026-01-09"},
        {"id": 10, "correo": "alumno.real@example.com",
         "rol": "alumno", "created_at": "2026-01-10"},
    ]


def test_keep_emails_son_exactamente_las_cuatro_y_normalizan():
    assert mod.KEEP_EMAILS == (
        "jesusmiranda26@gmail.com",
        "jmirandai1985@gmail.com",
        "jesussport2022@gmail.com",
        "jesusmirandaiturriaga@gmail.com",
    )
    assert len(mod.KEEP_EMAILS) == 4
    assert mod.es_keep_email(" JESUSMIRANDA26@GMAIL.COM ") is True
    assert mod.es_keep_email("otro@gmail.com") is False


def test_keep_y_protegidos_nunca_aparecen_en_la_lista_de_borrado():
    clas = mod.clasificar_usuarios(_filas_keep_resto())
    correos_borrar = {mod.normalizar_correo(u["correo"]) for u in clas["borrar"]}

    for correo in mod.KEEP_EMAILS:
        assert mod.normalizar_correo(correo) not in correos_borrar
    for correo in ("demo.admin@urbanbox.cl",
                   "perez.patricio89+coach@gmail.com"):
        assert mod.normalizar_correo(correo) not in correos_borrar

    assert [u["id"] for u in clas["keep"]] == [1, 2, 3, 4]
    assert [u["id"] for u in clas["protegidos"]] == [5, 6]
    assert [u["id"] for u in clas["seed"]] == [7]
    assert [u["id"] for u in clas["resto"]] == [8, 9, 10]
    assert [u["id"] for u in clas["borrar"]] == [7, 8, 9, 10]


def test_un_coach_que_no_es_keep_ni_protegido_si_aparece_en_resto():
    clas = mod.clasificar_usuarios(_filas_keep_resto())
    assert "coach.real@example.com" in {u["correo"] for u in clas["resto"]}
    assert "coach.real@example.com" in {u["correo"] for u in clas["borrar"]}
    mod.revisar_guards_resto(clas["resto"])  # no aborta por rol
    mod.revisar_guards_borrado(clas["borrar"])


def test_rol_no_alumno_fuera_de_resto_sigue_abortando_con_codigo_3():
    seed_coach = {
        "id": 99, "correo": "demo.prod.99@example.com",
        "rol": "coach", "created_at": "2026-01-01",
    }
    with pytest.raises(mod.ErrorProtegido):
        mod.revisar_guards_usuarios([seed_coach])
    assert mod.EXIT_PROTEGIDO == 3


def test_conceptos_borrado_incluye_seed_resto_keep_y_protegidos():
    clas = mod.clasificar_usuarios(_filas_keep_resto())
    conceptos = mod.conceptos_borrado(
        _filas_keep_resto(),
        [u["id"] for u in clas["borrar"]],
        [u["id"] for u in clas["keep"]],
        [u["id"] for u in clas["seed"]],
        [u["id"] for u in clas["resto"]],
    )
    assert conceptos == {
        "a_borrar": 4,
        "seed": 1,
        "resto": 3,
        "keep": 4,
        "protegidos": 2,
        "total": 10,
    }


def test_main_mapea_el_error_de_rol_a_codigo_3(monkeypatch):
    monkeypatch.setenv(
        "LIMPIEZA_BRANCH_URL",
        "postgresql://usuario:secreto@ep-rama-test.neon.tech/db")
    monkeypatch.setattr(mod, "cargar_ids_entorno", lambda: {
        "prod": "ep-prod-falso", "prod_ids": ("ep-prod-falso",),
        "test_ids": ("ep-test-falso",), "retirados": (), "urls": (),
    })
    monkeypatch.setattr(
        mod, "crear_engine",
        lambda url: create_engine("sqlite://", poolclass=NullPool))

    def _falla_rol(conn, args):
        raise mod.ErrorProtegido("rol no permitido en el seed")

    monkeypatch.setattr(mod, "preparar_plan", _falla_rol)
    assert mod.main(["--destino", "branch", "--dry-run"]) == mod.EXIT_PROTEGIDO


def test_las_cuentas_keep_quedan_es_prueba_true_en_la_transaccion(tmp_path):
    ruta = tmp_path / "keep.sqlite"
    engine = create_engine(f"sqlite:///{ruta}", poolclass=NullPool)
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE usuarios ("
            " id INTEGER PRIMARY KEY,"
            " tenant_id INTEGER NOT NULL,"
            " correo TEXT NOT NULL,"
            " es_prueba INTEGER NOT NULL DEFAULT 0)"))
        for i, correo in enumerate(mod.KEEP_EMAILS, start=1):
            conn.execute(text(
                "INSERT INTO usuarios (id, tenant_id, correo, es_prueba) "
                "VALUES (:id, 1, :correo, 0)"), {"id": i, "correo": correo})
        conn.execute(text(
            "INSERT INTO usuarios (id, tenant_id, correo, es_prueba) "
            "VALUES (5, 1, 'otro@example.com', 0)"))

    conn = engine.connect()
    trans = conn.begin()
    try:
        assert mod.actualizar_keep(conn, [1, 2, 3, 4]) == 4
        estado = mod.leer_keep_estado(conn, [1, 2, 3, 4])
        assert all(fila["es_prueba"] is True for fila in estado)
        assert mod.leer_keep_estado(conn, [5])[0]["es_prueba"] is False
        trans.rollback()
        estado_rollback = mod.leer_keep_estado(conn, [1, 2, 3, 4])
        assert all(fila["es_prueba"] is False for fila in estado_rollback)
    finally:
        conn.close()
        engine.dispose()


def test_lista_de_borrado_es_completa_y_muestra_el_total(capsys):
    filas = [{
        "id": i, "correo": f"user{i:02d}@example.com", "rol": "alumno",
        "created_at": f"2026-01-{i:02d}", "motivo": "resto",
    } for i in range(1, 26)]

    mod._imprimir_lista_borrado(filas)
    salida = capsys.readouterr().out

    assert "total a borrar: 25" in salida
    for i in range(1, 26):
        assert f"user{i:02d}@example.com" in salida
    assert "KEEP en la lista de borrado: 0" in salida
    assert "protegidos en la lista de borrado: 0" in salida

# ── D. Orden de borrado y SQL ───────────────────────────────────────────────
def test_orden_de_borrado_es_hijos_a_padres():
    pasos = mod.construir_pasos([1, 2], [3, 4])
    nombres = [p.tabla for p in pasos]
    assert tuple(nombres) == mod.ORDEN_TABLAS
    assert nombres.index("reservas") < nombres.index("clases")
    assert nombres.index("pagos_eventos") < nombres.index("pagos")
    assert nombres.index("usuarios") < nombres.index("clases")
    assert nombres.index("notificaciones") < nombres.index("usuarios")


def test_pasos_usan_ids_parametrizados_y_marcadores():
    pasos = {p.tabla: p for p in mod.construir_pasos([7], [9], [11])}
    assert "usuario_id = ANY(:u)" in pasos["pagos"].where
    assert pasos["usuarios"].params["u"] == [7]
    assert pasos["clases"].params["c"] == [9]
    assert pasos["clases"].params["u"] == [7]
    assert "r.alumno_id <> ALL(:u)" in pasos["clases"].where
    assert "a.usuario_id <> ALL(:u)" in pasos["clases"].where
    assert "candidato_id = ANY(:cand)" in pasos["promociones_recuperacion"].where
    assert pasos["promociones_recuperacion"].params["cand"] == [11]
    tx = pasos["transacciones_financieras"]
    assert tx.params["m1"] == "DEMOPROD%"
    assert tx.params["m2"] == "DEMOPRODANUAL%"
    assert tx.params["m3"] == "MLSEED%"
    assert tx.params["tenant"] == 1


def test_pasos_sin_ids_no_borran_usuarios():
    pasos = {p.tabla: p for p in mod.construir_pasos([], [])}
    assert pasos["usuarios"].where == "false"
    assert pasos["clases"].where == "false"
    # Las transacciones por marcador sí pueden existir aunque no haya usuarios.
    assert "descripcion LIKE :m1" in pasos["transacciones_financieras"].where


# ── E. Manifiesto y sanitización ────────────────────────────────────────────
def test_manifest_tiene_columnas_y_no_datos_sensibles(tmp_path):
    ruta = tmp_path / "manifest.csv"
    mod.escribir_manifest(ruta, [{
        "id": 42,
        "correo": "demo.prod.42@example.com",
        "rol": "alumno",
        "created_at": datetime(2026, 10, 2, 4, 17, 3, 123456, tzinfo=UTC),
        "motivo": "demo.prod.%@example.com",
    }])
    with ruta.open(encoding="utf-8", newline="") as fh:
        filas = list(csv.reader(fh))
    assert filas[0] == ["id", "correo", "rol", "created_at", "motivo"]
    assert filas[1][0] == "42"
    assert filas[1][1] == "demo.prod.42@example.com"
    assert "password" not in ruta.read_text(encoding="utf-8").lower()
    assert "rut" not in filas[0]


def test_sanitizar_oculta_url_y_password():
    url = "postgresql://usuario:secreto@ep-rama.neon.tech/db"
    texto = mod._sanitizar(f"falló {url} password=secreto", url)
    assert "secreto" not in texto
    assert url not in texto
    # También sin pasar la URL explícita (errores de config/driver).
    texto_sin_param = mod._sanitizar(f"falló {url}")
    assert "secreto" not in texto_sin_param
    assert "postgresql://" not in texto_sin_param


# ── F. La fase 1 no puede persistir nada ────────────────────────────────────
def test_el_script_no_hace_commit_y_solo_usa_la_url_de_la_rama():
    fuente = SCRIPT.read_text(encoding="utf-8")
    assert ".commit(" not in fuente
    assert "settings.DATABASE_URL" not in fuente
    assert "app.db.database" not in fuente
    assert "LIMPIEZA_BRANCH_URL" in fuente
    assert "ROLLBACK" in fuente or "rollback" in fuente


# ── G. Transacciones financieras colgantes ──────────────────────────────────
def _db_colgantes(tmp_path):
    """SQLite mínima con usuarios/suscripciones/transacciones/solicitudes."""
    from sqlalchemy import create_engine as _ce
    from sqlalchemy import text as _t

    ruta = tmp_path / "colgantes.sqlite"
    engine = _ce(f"sqlite:///{ruta}", poolclass=NullPool)
    with engine.begin() as conn:
        conn.execute(_t(
            "CREATE TABLE usuarios (id INTEGER PRIMARY KEY, tenant_id INTEGER NOT NULL,"
            " correo TEXT NOT NULL, rol TEXT NOT NULL, es_prueba INTEGER NOT NULL DEFAULT 0)"))
        conn.execute(_t(
            "CREATE TABLE suscripciones (id INTEGER PRIMARY KEY, tenant_id INTEGER NOT NULL,"
            " usuario_id INTEGER NOT NULL)"))
        conn.execute(_t(
            "CREATE TABLE transacciones_financieras (id INTEGER PRIMARY KEY,"
            " tenant_id INTEGER NOT NULL, tipo TEXT NOT NULL, categoria TEXT NOT NULL,"
            " monto INTEGER NOT NULL, descripcion TEXT, referencia_tipo TEXT,"
            " referencia_id INTEGER, fecha TEXT NOT NULL)"))
        conn.execute(_t(
            "CREATE TABLE solicitudes_planes (id INTEGER PRIMARY KEY,"
            " tenant_id INTEGER NOT NULL, alumno_id INTEGER NOT NULL,"
            " aprobado_por INTEGER, plan_id INTEGER, estado TEXT)"))
        conn.execute(_t(
            "INSERT INTO usuarios (id,tenant_id,correo,rol,es_prueba) VALUES "
            "(1,1,'delete@example.com','alumno',0),"
            "(2,1,'jesussport2022@gmail.com','alumno',0)"))
        conn.execute(_t(
            "INSERT INTO suscripciones (id,tenant_id,usuario_id) VALUES "
            "(100,1,1),(200,1,2)"))
        conn.execute(_t(
            "INSERT INTO transacciones_financieras "
            "(id,tenant_id,tipo,categoria,monto,descripcion,referencia_tipo,referencia_id,fecha) VALUES "
            "(1000,1,'ingreso','membresia',64000,'Sub delete','suscripcion',100,'2026-10-08'),"
            "(1001,1,'ingreso','membresia',44000,'Sub KEEP','suscripcion',200,'2026-10-09'),"
            "(1002,1,'ingreso','membresia',1000,'DEMOPROD pago','suscripcion',100,'2026-10-10'),"
            "(1003,1,'ingreso','membresia',1500,NULL,'suscripcion',100,'2026-10-11'),"
            "(1004,1,'ingreso','membresia',2000,'Pedido','pedido',900,'2026-10-12'),"
            "(1005,1,'ingreso','membresia',3000,'MLSEED pago','suscripcion',100,'2026-10-13'),"
            "(2643,1,'ingreso','membresia',1500,'Suscripcion plan prueba (fanny carrasco)',"
            "'solicitud_plan',170,'2026-11-21')"))
        conn.execute(_t(
            "INSERT INTO solicitudes_planes (id,tenant_id,alumno_id,aprobado_por,plan_id,estado) "
            "VALUES (170,1,2,NULL,27,'approved')"))
    return engine


def test_transacciones_colgantes_solo_suscripcion_de_usuarios_en_borrado(tmp_path):
    engine = _db_colgantes(tmp_path)
    try:
        with engine.connect() as conn:
            filas = mod.seleccionar_transacciones_colgantes(conn, [1])
    finally:
        engine.dispose()

    assert [f["id"] for f in filas] == [1000, 1003]
    assert all(f["usuario_id"] == 1 for f in filas)
    assert all(f["correo"] == "delete@example.com" for f in filas)
    assert 2643 not in {f["id"] for f in filas}   # Fanny: solicitud_plan, no suscripcion


def test_integracion_colgantes_borra_solo_lo_proyectado_y_rollback(tmp_path):
    engine = _db_colgantes(tmp_path)
    conn = engine.connect()
    trans = conn.begin()
    try:
        filas = mod.seleccionar_transacciones_colgantes(conn, [1])
        ids = [int(f["id"]) for f in filas]
        assert ids == [1000, 1003]

        borradas = mod.borrar_transacciones_colgantes(conn, ids)
        mod.validar_guard_6(len(filas), borradas)
        assert borradas == 2

        restantes = {int(r.id) for r in conn.execute(text(
            "SELECT id FROM transacciones_financieras ORDER BY id"))}
        assert restantes == {1001, 1002, 1004, 1005, 2643}
        assert conn.execute(text(
            "SELECT count(*) FROM transacciones_financieras WHERE id=2643")).scalar() == 1
        assert conn.execute(text(
            "SELECT count(*) FROM solicitudes_planes WHERE id=170")).scalar() == 1

        trans.rollback()
        despues = {int(r.id) for r in conn.execute(text(
            "SELECT id FROM transacciones_financieras"))}
        assert {1000, 1003} <= despues
    finally:
        if trans.is_active:
            with contextlib.suppress(Exception):
                trans.rollback()
        conn.close()
        engine.dispose()


def test_guard_6_aborta_si_la_cantidad_no_coincide():
    mod.validar_guard_6(48, 48)
    with pytest.raises(mod.ErrorColgantes):
        mod.validar_guard_6(48, 47)
    assert mod.EXIT_COLGANTES == 6


def test_guard_7_aborta_si_quedan_referencias_colgantes():
    mod.validar_guard_7({"transacciones_financieras": 0, "pagos": 0})
    with pytest.raises(mod.ErrorReferencias):
        mod.validar_guard_7({"transacciones_financieras": 1, "pagos": 0})
    assert mod.EXIT_REFERENCIAS == 7



def _main_con_preparar_que_falla(monkeypatch, exc):
    monkeypatch.setenv(
        "LIMPIEZA_BRANCH_URL",
        "postgresql://usuario:secreto@ep-rama-test.neon.tech/db")
    monkeypatch.setattr(mod, "cargar_ids_entorno", lambda: {
        "prod": "ep-prod-falso", "prod_ids": ("ep-prod-falso",),
        "test_ids": ("ep-test-falso",), "retirados": (), "urls": (),
    })
    monkeypatch.setattr(
        mod, "crear_engine",
        lambda url: create_engine("sqlite://", poolclass=NullPool))

    def _falla(conn, args):
        raise exc

    monkeypatch.setattr(mod, "preparar_plan", _falla)
    return mod.main(["--destino", "branch", "--dry-run"])


def test_main_mapea_guard_6_a_codigo_6(monkeypatch):
    assert _main_con_preparar_que_falla(
        monkeypatch, mod.ErrorColgantes("no coincide")) == mod.EXIT_COLGANTES


def test_main_mapea_guard_7_a_codigo_7(monkeypatch):
    assert _main_con_preparar_que_falla(
        monkeypatch, mod.ErrorReferencias("quedan colgantes")) == mod.EXIT_REFERENCIAS

