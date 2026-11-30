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
  F. El script NO usa `settings.DATABASE_URL` ni `app.db.database` y hace UN
     único `.commit(`, dentro del modo `--aplicar` confirmado.
  G. Transacciones colgantes: sólo suscripciones de usuarios del set, nunca las
     de Fanny (solicitud_plan) ni solicitudes_planes ajenas.
  H. `--aplicar` exige `--confirmar "APLICAR RAMA"` (código 8) antes de conectar
     y sólo corre con `--destino branch`.
  I. Integración (SQLite temporal, toca datos): el plan completo se aplica con
     COMMIT, tolera la ausencia de 2593 (47 colgantes), verifica la integridad
     DENTRO de la transacción y deja a Fanny intacta (usuario 9, pago 30,
     transacción 2643).
  J. Modo PROD: `--destino prod` sólo admite `--simular-transaccion` o
     `--aplicar` con `--confirmar "APLICAR PROD"` y `--respaldo` verificable
     (código 10); la URL sale SÓLO de `LIMPIEZA_PROD_URL`, su endpoint debe ser
     `PROD_HOST_ESPERADO` (nunca la rama de limpieza ni TEST) y no se imprime.
  K. Integración PROD: con 2593 presente, el plan no la incluye y el apply la
     conserva; sin ella el conteo baja sin abortar.
  L. Verificación previa al COMMIT: si falla hay ROLLBACK (nunca COMMIT) y código
     != 0; `candidatos_boxmagic` se compara antes vs después (129 y cualquier otro
     valor pasan sin mirar la constante 716) y `--candidatos-esperados N` sólo se
     valida cuando se pasa.

Correr (aislado, sin conftest ni servidor):
    py -3.12 -m pytest backend/tests/test_limpieza_prod_ficticios.py -q --noconftest
Correr sólo la integración de este archivo:
    py -3.12 -m pytest backend/tests/test_limpieza_prod_ficticios.py -q --noconftest -k integracion
"""
from __future__ import annotations

import ast
import contextlib
import csv
import importlib.util
import json
import re
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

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
    assert "sólo admite --simular-transaccion" in capsys.readouterr().out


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


# ── F. El único COMMIT vive en el modo aplicar confirmado ───────────────────
def _rango_funcion(nombre: str) -> tuple:
    """(primera, última) línea del `def nombre` del script, vía AST."""
    arbol = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.FunctionDef) and nodo.name == nombre:
            return nodo.lineno, nodo.end_lineno
    raise AssertionError(f"no se encontró la función {nombre} en el script")


def test_el_script_solo_hace_commit_en_el_modo_aplicar_confirmado():
    fuente = SCRIPT.read_text(encoding="utf-8")
    assert "settings.DATABASE_URL" not in fuente
    assert "app.db.database" not in fuente
    assert "LIMPIEZA_BRANCH_URL" in fuente
    assert "rollback" in fuente.lower()

    lineas = fuente.splitlines()
    commits = [i for i, linea in enumerate(lineas, 1) if ".commit(" in linea]
    assert len(commits) == 1, commits
    inicio, fin = _rango_funcion("_aplicar_y_verificar")
    assert inicio <= commits[0] <= fin

    # El gate de --confirmar corre antes de leer la URL: sin la frase no hay red.
    linea_gate = next(
        i for i, linea in enumerate(lineas, 1)
        if "validar_confirmacion_aplicar(args)" in linea)
    linea_respaldo = next(
        i for i, linea in enumerate(lineas, 1)
        if "validar_respaldo(args.respaldo)" in linea)
    linea_url = next(
        i for i, linea in enumerate(lineas, 1)
        if "obtener_url_rama()" in linea and "url =" in linea)
    assert linea_gate < linea_respaldo < linea_url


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


# ── H. Modo --aplicar: gate de confirmación (sin conexión) ──────────────────
def test_validar_confirmacion_exige_la_frase_exacta():
    mod.validar_confirmacion_aplicar(
        SimpleNamespace(aplicar=True, confirmar="APLICAR RAMA"))
    for frase in ("", "APLICAR", "aplicar rama", "APLICAR RAMA ", "APLICAR  RAMA",
                  "APLICAR RAMA!"):
        with pytest.raises(mod.ErrorConfirmacion):
            mod.validar_confirmacion_aplicar(
                SimpleNamespace(aplicar=True, confirmar=frase))
    # Sin --aplicar la frase no habilita nada ni molesta.
    mod.validar_confirmacion_aplicar(
        SimpleNamespace(aplicar=False, confirmar=""))


def test_aplicar_sin_confirmar_aborta_con_codigo_8_sin_conectar(monkeypatch, capsys):
    monkeypatch.delenv("LIMPIEZA_BRANCH_URL", raising=False)

    def _no_conectar(url):
        raise AssertionError("--aplicar sin confirmar no debe crear el engine")

    monkeypatch.setattr(mod, "crear_engine", _no_conectar)
    assert mod.main(["--destino", "branch", "--aplicar"]) == mod.EXIT_CONFIRMACION
    assert mod.EXIT_CONFIRMACION == 8
    assert "confirmar" in capsys.readouterr().out.lower()


@pytest.mark.parametrize("frase", ["", "APLICAR", "aplicar rama", "APLICAR RAMA ",
                                   "APLICAR RAMA!"])
def test_aplicar_con_confirmacion_incorrecta_aborta_con_codigo_8(
        monkeypatch, frase, capsys):
    monkeypatch.delenv("LIMPIEZA_BRANCH_URL", raising=False)
    monkeypatch.setattr(
        mod, "crear_engine",
        lambda url: pytest.fail("no debe crear el engine sin la frase exacta"))
    argumentos = ["--destino", "branch", "--aplicar"]
    if frase:
        argumentos += ["--confirmar", frase]
    assert mod.main(argumentos) == mod.EXIT_CONFIRMACION
    assert "código 8" in capsys.readouterr().out


def test_destino_prod_dry_run_aborta_con_codigo_2(monkeypatch, capsys):
    """Un dry-run de PROD que no simula la transacción sigue bloqueado."""
    monkeypatch.delenv("LIMPIEZA_PROD_URL", raising=False)
    monkeypatch.setattr(
        mod, "crear_engine",
        lambda url: pytest.fail("no debe conectar en un dry-run plano de PROD"))
    assert mod.main(["--destino", "prod", "--dry-run"]) == mod.EXIT_CONFIG
    assert "sólo admite --simular-transaccion" in capsys.readouterr().out


@pytest.mark.parametrize("frase", ["", "APLICAR RAMA", "aplicar prod",
                                   "APLICAR PROD ", "APLICAR PROD!"])
def test_aplicar_prod_con_confirmacion_incorrecta_aborta_con_codigo_8(
        monkeypatch, frase, capsys):
    monkeypatch.delenv("LIMPIEZA_PROD_URL", raising=False)
    monkeypatch.setattr(
        mod, "crear_engine",
        lambda url: pytest.fail("no debe crear el engine sin la frase de PROD"))
    argumentos = ["--destino", "prod", "--aplicar"]
    if frase:
        argumentos += ["--confirmar", frase]
    assert mod.main(argumentos) == mod.EXIT_CONFIRMACION
    assert "APLICAR PROD" in capsys.readouterr().out


def test_aplicar_prod_sin_respaldo_aborta_con_codigo_10(monkeypatch, capsys):
    monkeypatch.delenv("LIMPIEZA_PROD_URL", raising=False)
    monkeypatch.setattr(
        mod, "crear_engine",
        lambda url: pytest.fail("no debe crear el engine sin respaldo"))
    assert mod.main(["--destino", "prod", "--aplicar",
                     "--confirmar", "APLICAR PROD"]) == mod.EXIT_RESPALDO
    assert mod.EXIT_RESPALDO == 10
    assert "respaldo" in capsys.readouterr().out.lower()


def test_aplicar_prod_con_respaldo_inexistente_aborta_con_codigo_10(
        tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("LIMPIEZA_PROD_URL", raising=False)
    monkeypatch.setattr(mod, "crear_engine",
                        lambda url: pytest.fail("no debe crear el engine"))
    ruta = tmp_path / "no-existe.dump"
    assert mod.main(["--destino", "prod", "--aplicar", "--confirmar",
                     "APLICAR PROD", "--respaldo", str(ruta)]) == mod.EXIT_RESPALDO
    assert "no existe" in capsys.readouterr().out


def test_aplicar_prod_con_respaldo_vacio_aborta_con_codigo_10(
        tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("LIMPIEZA_PROD_URL", raising=False)
    monkeypatch.setattr(mod, "crear_engine",
                        lambda url: pytest.fail("no debe crear el engine"))
    ruta = tmp_path / "vacio.dump"
    ruta.write_bytes(b"")
    assert mod.main(["--destino", "prod", "--aplicar", "--confirmar",
                     "APLICAR PROD", "--respaldo", str(ruta)]) == mod.EXIT_RESPALDO
    assert "vacío" in capsys.readouterr().out


def test_aplicar_prod_con_pg_restore_fallido_aborta_con_codigo_10(
        tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("LIMPIEZA_PROD_URL", raising=False)
    monkeypatch.setattr(mod, "crear_engine",
                        lambda url: pytest.fail("no debe crear el engine"))
    ruta = tmp_path / "respaldo.dump"
    ruta.write_bytes(b"PGDMP")
    monkeypatch.setattr(
        mod, "_pg_restore_list",
        lambda destino: SimpleNamespace(returncode=1, stdout="", stderr=""))
    assert mod.main(["--destino", "prod", "--aplicar", "--confirmar",
                     "APLICAR PROD", "--respaldo", str(ruta)]) == mod.EXIT_RESPALDO
    assert "pg_restore" in capsys.readouterr().out


def test_validar_respaldo_acepta_dump_verificado(tmp_path):
    ruta = tmp_path / "respaldo.dump"
    ruta.write_bytes(b"PGDMP")
    llamadas = []

    def _verificador(destino):
        llamadas.append(destino)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    assert mod.validar_respaldo(ruta, ejecutar=_verificador) == ruta
    assert mod.validar_respaldo(str(ruta), ejecutar=_verificador) == ruta
    assert llamadas == [ruta, ruta]


def test_validar_respaldo_falla_sin_ruta_y_sin_binario(tmp_path):
    with pytest.raises(mod.ErrorRespaldo):
        mod.validar_respaldo("", ejecutar=lambda destino: None)
    ruta = tmp_path / "respaldo.dump"
    ruta.write_bytes(b"PGDMP")

    def _sin_binario(destino):
        raise FileNotFoundError("pg_restore")

    with pytest.raises(mod.ErrorRespaldo):
        mod.validar_respaldo(ruta, ejecutar=_sin_binario)


def test_respaldo_solo_aplica_a_prod(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("LIMPIEZA_BRANCH_URL", raising=False)
    ruta = tmp_path / "respaldo.dump"
    ruta.write_bytes(b"PGDMP")
    assert mod.main(["--destino", "branch", "--simular-transaccion",
                     "--respaldo", str(ruta)]) == mod.EXIT_CONFIG
    assert "sólo aplica a --destino prod" in capsys.readouterr().out


def test_url_prod_solo_admite_el_endpoint_de_production():
    host = mod.PROD_HOST_ESPERADO
    rama = mod.PROD_HOST_PROHIBIDO
    test = "ep-spring-thunder-argjp1mm"
    retirado = "ep-winter-star-akwis51j"
    aceptadas = (
        f"postgresql://usuario:secreto@{host}/db",
        f"postgresql://usuario:secreto@{host}.us-west-2.aws.neon.tech/db",
    )
    for url in aceptadas:
        mod.validar_url_prod(url, IDS_FALSOS, env={})

    rechazadas = (
        # La rama de limpieza NUNCA es PROD.
        f"postgresql://usuario:secreto@{rama}.us-west-2.aws.neon.tech/db",
        # Pooler y sufijos del mismo endpoint tampoco.
        f"postgresql://usuario:secreto@{host}-pooler.us-west-2.aws.neon.tech/db",
        f"postgresql://usuario:secreto@otro-{host}.us-west-2.aws.neon.tech/db",
        # Un host que empieza igual pero no es Neon.
        f"postgresql://usuario:secreto@{host}.evil.example.com/db",
        # TEST y endpoints retirados.
        f"postgresql://usuario:secreto@{test}.us-west-2.aws.neon.tech/db",
        f"postgresql://usuario:secreto@{retirado}.us-west-2.aws.neon.tech/db",
        # Esquema incorrecto o sin host.
        f"postgres://usuario:secreto@{host}/db",
        f"mysql://usuario:secreto@{host}/db",
        "postgresql://usuario:secreto@/db",
    )
    for url in rechazadas:
        with pytest.raises(mod.ErrorConfig):
            mod.validar_url_prod(url, IDS_FALSOS, env={})


def test_url_prod_no_puede_ser_la_url_de_la_rama():
    url = f"postgresql://usuario:secreto@{mod.PROD_HOST_ESPERADO}/db"
    with pytest.raises(mod.ErrorConfig):
        mod.validar_url_prod(url, IDS_FALSOS, env={"LIMPIEZA_BRANCH_URL": url})


def test_sin_limpieza_prod_url_aborta_con_codigo_2(monkeypatch, capsys):
    monkeypatch.delenv("LIMPIEZA_PROD_URL", raising=False)
    monkeypatch.setattr(
        mod, "crear_engine",
        lambda url: pytest.fail("no debe conectar sin LIMPIEZA_PROD_URL"))
    assert mod.main(["--destino", "prod", "--simular-transaccion"]) == mod.EXIT_CONFIG
    assert "LIMPIEZA_PROD_URL no está definida" in capsys.readouterr().out


def test_la_url_de_prod_no_se_imprime_en_la_salida(monkeypatch, capsys):
    secreto = "secreto-prod-no imprimir"
    url = f"postgresql://usuario:{secreto}@{mod.PROD_HOST_ESPERADO}/db"
    monkeypatch.setenv("LIMPIEZA_PROD_URL", url)
    monkeypatch.delenv("LIMPIEZA_BRANCH_URL", raising=False)
    monkeypatch.setattr(mod, "cargar_ids_entorno", lambda: {
        "prod": mod.PROD_HOST_ESPERADO,
        "prod_ids": (mod.PROD_HOST_ESPERADO,),
        "test_ids": ("ep-test-falso",), "retirados": (), "urls": (),
    })
    monkeypatch.setattr(
        mod, "crear_engine",
        lambda valor: create_engine("sqlite://", poolclass=NullPool))

    def _plan_falla(conn, args):
        raise mod.ErrorConteo("conteo de prueba: se corta antes de tocar datos")

    monkeypatch.setattr(mod, "preparar_plan", _plan_falla)
    assert mod.main(["--destino", "prod", "--simular-transaccion"]) == mod.EXIT_CONTEO

    salida = capsys.readouterr().out
    assert url not in salida
    assert secreto not in salida
    assert "postgresql://" not in salida
    assert "conteo de prueba" in salida


def test_confirmar_solo_no_habilita_el_modo_aplicar(monkeypatch):
    """Sin `--aplicar` la frase no cambia el modo: sigue siendo dry-run."""
    monkeypatch.delenv("LIMPIEZA_BRANCH_URL", raising=False)
    assert mod.main(["--destino", "branch", "--dry-run",
                     "--confirmar", "APLICAR RAMA"]) == mod.EXIT_CONFIG


def test_aplicar_no_commitea_si_un_guard_falla(monkeypatch):
    eventos = []

    class _Trans:
        is_active = True

        def rollback(self):
            eventos.append("rollback")

        def commit(self):
            eventos.append("commit")

    monkeypatch.setattr(mod, "ejecutar_plan_aplicado",
                        lambda conn, plan: {"codigo": mod.EXIT_CONTEO})
    codigo = mod._aplicar_y_verificar(None, None, _Trans(), {})
    assert codigo == mod.EXIT_CONTEO
    assert eventos == ["rollback"]


def test_main_mapea_la_verificacion_a_codigo_9(monkeypatch, capsys):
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
    monkeypatch.setattr(mod, "preparar_plan", lambda conn, args: {"vacio": True})
    monkeypatch.setattr(mod, "_aplicar_y_verificar",
                        lambda *args, **kwargs: mod.EXIT_VERIFICACION)
    assert mod.main(["--destino", "branch", "--aplicar",
                     "--confirmar", "APLICAR RAMA"]) == mod.EXIT_VERIFICACION
    assert mod.EXIT_VERIFICACION == 9


def test_describir_colgantes_tolera_48_o_47():
    assert "48" in mod.describir_colgantes(48)
    texto_47 = mod.describir_colgantes(47)
    assert "47" in texto_47
    assert str(mod.TRANSACCION_BORRADA_MANUAL) in texto_47
    # Un conteo inesperado sólo se reporta: no aborta por sí mismo.
    assert "47" in mod.describir_colgantes(0)
    assert mod.TRANSACCIONES_COLGANTES_MINIMAS == 47


# ── I. Integración: aplicar completa sobre un esquema SQLite temporal ───────
# El esquema replica las columnas que usan los pasos, los guards y los conteos.
# No hay 2593: el caso cubre justamente su ausencia en la rama.
def _traducir_sql_pg(sql: str, params) -> tuple:
    """Traduce `= ANY(:x)` / `<> ALL(:x)` (PostgreSQL) a `json_each` (SQLite).

    Lo usan SÓLO los tests locales: el script sigue hablando SQL de PostgreSQL.
    """
    valores = dict(params or {})
    nombres = set()

    def _sustituir(operador):
        def _reemplazo(match):
            nombre = match.group(1)
            nombres.add(nombre)
            return f"{operador} (SELECT value FROM json_each(:{nombre}))"
        return _reemplazo

    traducido = re.sub(r"= ANY\(:(\w+)\)", _sustituir("IN"), sql)
    traducido = re.sub(r"<> ALL\(:(\w+)\)", _sustituir("NOT IN"), traducido)
    for nombre in nombres:
        valores[nombre] = json.dumps(valores[nombre])
    # SQLite no adapta `datetime` sin avisar: en estos tests la marca sólo se
    # compara contra una tabla vacía, así que basta el ISO.
    for nombre, valor in list(valores.items()):
        if isinstance(valor, datetime):
            valores[nombre] = valor.isoformat()
    return traducido, valores


@pytest.fixture
def pg_compatible(monkeypatch):
    """Corre `_exec`/`_exec_in` del script sobre SQLite (sólo en estos tests)."""
    from sqlalchemy import bindparam

    def _exec_sqlite(conn, sql, params=None):
        traducido, valores = _traducir_sql_pg(sql, params)
        return conn.execute(text(traducido), valores)

    def _exec_in_sqlite(conn, sql, params, nombres):
        consulta = text(sql)
        for nombre in nombres:
            consulta = consulta.bindparams(bindparam(nombre, expanding=True))
        return conn.execute(consulta, params or {})

    monkeypatch.setattr(mod, "_exec", _exec_sqlite)
    monkeypatch.setattr(mod, "_exec_in", _exec_in_sqlite)


_ESQUEMA_LIMPIEZA = {
    "usuarios": ("id INTEGER PRIMARY KEY, tenant_id INTEGER NOT NULL, "
                 "correo TEXT NOT NULL, rol TEXT NOT NULL, created_at TEXT, "
                 "es_prueba INTEGER NOT NULL DEFAULT 0"),
    "notificaciones": "id INTEGER PRIMARY KEY, alumno_id INTEGER",
    "notificaciones_enviadas": "id INTEGER PRIMARY KEY, alumno_id INTEGER",
    "solicitudes_planes": ("id INTEGER PRIMARY KEY, tenant_id INTEGER, "
                           "alumno_id INTEGER, aprobado_por INTEGER, "
                           "plan_id INTEGER, estado TEXT"),
    "asistencias": ("id INTEGER PRIMARY KEY, tenant_id INTEGER, "
                    "usuario_id INTEGER, clase_id INTEGER"),
    "reservas": ("id INTEGER PRIMARY KEY, tenant_id INTEGER, "
                 "alumno_id INTEGER, clase_id INTEGER"),
    "cobertura_emergencia": ("id INTEGER PRIMARY KEY, coach_id INTEGER, "
                             "usuario_id INTEGER, coach_original_id INTEGER, "
                             "clase_id INTEGER"),
    "hitos_alumno": "id INTEGER PRIMARY KEY, alumno_id INTEGER",
    "historial_rm": "id INTEGER PRIMARY KEY, alumno_id INTEGER",
    "wod_resultados": "id INTEGER PRIMARY KEY, alumno_id INTEGER",
    "beneficios": "id INTEGER PRIMARY KEY, tenant_id INTEGER, alumno_id INTEGER",
    "creditos_referido": "id INTEGER PRIMARY KEY, usuario_id INTEGER",
    "premios_tramo_ciclo": "id INTEGER PRIMARY KEY, usuario_id INTEGER",
    "promociones_referidos_detectadas": "id INTEGER PRIMARY KEY, usuario_id INTEGER",
    "referidos_aplicados": ("id INTEGER PRIMARY KEY, usuario_invitador_id INTEGER, "
                            "usuario_invitado_id INTEGER"),
    "codigos_referido": "id INTEGER PRIMARY KEY, usuario_id INTEGER",
    "invitaciones": ("id INTEGER PRIMARY KEY, enviado_por_usuario_id INTEGER, "
                     "usuario_registrado_id INTEGER"),
    "avisos_marketing": "id INTEGER PRIMARY KEY, creado_por INTEGER",
    "pagos_eventos": "id INTEGER PRIMARY KEY, pago_id INTEGER",
    "pagos": ("id INTEGER PRIMARY KEY, tenant_id INTEGER, usuario_id INTEGER, "
              "referencia_tipo TEXT, referencia_id INTEGER"),
    "pedidos": "id INTEGER PRIMARY KEY, tenant_id INTEGER, alumno_id INTEGER",
    "suspensiones_plan": "id INTEGER PRIMARY KEY, usuario_id INTEGER",
    "suscripciones": ("id INTEGER PRIMARY KEY, tenant_id INTEGER, "
                      "usuario_id INTEGER"),
    "promociones_recuperacion": ("id INTEGER PRIMARY KEY, tenant_id INTEGER, "
                                 "usuario_id INTEGER, candidato_id INTEGER"),
    "retencion_alumnos": "id INTEGER PRIMARY KEY, alumno_id INTEGER",
    "churn_gestion": "id INTEGER PRIMARY KEY, usuario_id INTEGER",
    "predictions_churn": ("id INTEGER PRIMARY KEY, tenant_id INTEGER, "
                          "usuario_id INTEGER"),
    "segmentacion_alumnos": ("id INTEGER PRIMARY KEY, tenant_id INTEGER, "
                             "usuario_id INTEGER"),
    "password_reset_tokens": "id INTEGER PRIMARY KEY, usuario_id INTEGER",
    "auditoria": ("id INTEGER PRIMARY KEY, tenant_id INTEGER, "
                  "usuario_id INTEGER"),
    "transacciones_financieras": ("id INTEGER PRIMARY KEY, tenant_id INTEGER, "
                                  "tipo TEXT, categoria TEXT, monto INTEGER, "
                                  "descripcion TEXT, referencia_tipo TEXT, "
                                  "referencia_id INTEGER, fecha TEXT"),
    "clases": "id INTEGER PRIMARY KEY, tenant_id INTEGER, created_at TEXT",
    "coach_disciplinas": "id INTEGER PRIMARY KEY, coach_id INTEGER",
    "candidatos_boxmagic": ("id INTEGER PRIMARY KEY, tenant_id INTEGER, "
                            "correo TEXT"),
    "tokens_migracion_boxmagic": "id INTEGER PRIMARY KEY, candidato_id INTEGER",
    "daily_kpis": "id INTEGER PRIMARY KEY, tenant_id INTEGER",
    "monthly_kpis": "id INTEGER PRIMARY KEY, tenant_id INTEGER",
    "predictions_forecast": "id INTEGER PRIMARY KEY, tenant_id INTEGER",
    "ml_modelos": "id INTEGER PRIMARY KEY, tenant_id INTEGER",
}

# La rama tiene 716 candidatos del padrón: no se toca ninguno.
_CANDIDATOS_BOXMAGIC = 716
# Colgantes históricos sin la 2593 (borrada a mano en la rama).
_COLGANTES_SIN_2593 = 47


def _crear_esquema(conn) -> None:
    for tabla, columnas in _ESQUEMA_LIMPIEZA.items():
        conn.execute(text(f"CREATE TABLE {tabla} ({columnas})"))


def _sembrar_limpieza(conn, con_2593: bool = False,
                      candidatos: int = _CANDIDATOS_BOXMAGIC) -> None:
    """Un ficticio, 4 KEEP (Fanny = 9), 9 protegidos, N candidatos y colgantes."""
    usuarios = [
        (1, "demo.prod.1@example.com", "alumno"),
        (2, "jesusmiranda26@gmail.com", "administrador"),
        (3, "jmirandai1985@gmail.com", "alumno"),
        (4, "jesusmirandaiturriaga@gmail.com", "alumno"),
        (5, "demo.admin@urbanbox.cl", "administrador"),
        (6, "demo.coach@urbanbox.cl", "coach"),
        (7, "demo.alumno@urbanbox.cl", "alumno"),
        (8, "perez.patricio89@gmail.com", "alumno"),
        (9, "jesussport2022@gmail.com", "coach"),
        (10, "perez.patricio89+alumno@gmail.com", "alumno"),
        (11, "perez.patricio89+coach@gmail.com", "coach"),
        (12, "sebamedina2022@gmail.com", "alumno"),
        (13, "sebamedina2022+alumno@gmail.com", "alumno"),
        (14, "perez.patricio.89+coach@gmail.com", "coach"),
    ]
    conn.execute(
        text("INSERT INTO usuarios (id, tenant_id, correo, rol, created_at, es_prueba) "
             "VALUES (:id, 1, :correo, :rol, '2026-11-01', 0)"),
        [{"id": i, "correo": c, "rol": r} for i, c, r in usuarios])

    conn.execute(text(
        "INSERT INTO suscripciones (id, tenant_id, usuario_id) VALUES (2249, 1, 1)"))
    conn.execute(
        text("INSERT INTO transacciones_financieras (id, tenant_id, tipo, categoria, "
             "monto, descripcion, referencia_tipo, referencia_id, fecha) "
             "VALUES (:id, 1, 'ingreso', 'membresia', 1000, NULL, 'suscripcion', "
             "2249, '2026-11-02')"),
        [{"id": 1000 + i} for i in range(_COLGANTES_SIN_2593)])
    conn.execute(text(
        "INSERT INTO transacciones_financieras (id, tenant_id, tipo, categoria, "
        "monto, descripcion, referencia_tipo, referencia_id, fecha) VALUES "
        "(2000, 1, 'ingreso', 'membresia', 1000, 'DEMOPROD pago', 'suscripcion', "
        "2249, '2026-11-03')"))
    conn.execute(text(
        "INSERT INTO transacciones_financieras (id, tenant_id, tipo, categoria, "
        "monto, descripcion, referencia_tipo, referencia_id, fecha) VALUES "
        "(2643, 1, 'ingreso', 'membresia', 54000, "
        "'Suscripcion plan prueba (fanny carrasco)', 'solicitud_plan', 170, "
        "'2026-11-21')"))
    conn.execute(text(
        "INSERT INTO solicitudes_planes (id, tenant_id, alumno_id, aprobado_por, "
        "plan_id, estado) VALUES (170, 1, 9, NULL, 27, 'approved')"))
    conn.execute(text(
        "INSERT INTO pagos (id, tenant_id, usuario_id, referencia_tipo, "
        "referencia_id) VALUES (30, 1, 9, 'solicitud_plan', 170)"))
    conn.execute(
        text("INSERT INTO candidatos_boxmagic (id, tenant_id, correo) "
             "VALUES (:id, 1, :correo)"),
        [{"id": i, "correo": f"padron{i}@box.test"}
         for i in range(1, candidatos + 1)])

    if con_2593:
        # Caso PROD: la 2593 existe ligada a la suscripción de una cuenta
        # protegida. No cae en la regla de colgantes, así que se conserva y
        # tampoco queda como referencia colgante.
        conn.execute(text(
            "INSERT INTO suscripciones (id, tenant_id, usuario_id) "
            "VALUES (2250, 1, 8)"))
        conn.execute(text(
            "INSERT INTO transacciones_financieras (id, tenant_id, tipo, categoria, "
            "monto, descripcion, referencia_tipo, referencia_id, fecha) VALUES "
            "(2593, 1, 'ingreso', 'membresia', 54000, 'Suscripcion plan 2249', "
            "'suscripcion', 2250, '2026-11-20')"))


def _db_limpieza(tmp_path, con_2593: bool = False,
                 candidatos: int = _CANDIDATOS_BOXMAGIC):
    """Engine SQLite temporal con el esquema completo y los datos de la rama."""
    ruta = tmp_path / "limpieza.sqlite"
    engine = create_engine(f"sqlite:///{ruta}", poolclass=NullPool)
    with engine.begin() as conn:
        _crear_esquema(conn)
        _sembrar_limpieza(conn, con_2593=con_2593, candidatos=candidatos)
    return engine


def _args_plan(**extra):
    base = {"max_usuarios": mod.MAX_USUARIOS_DEFECTO, "manifest": None}
    base.update(extra)
    return SimpleNamespace(**base)


def test_plan_de_aplicacion_no_incluye_fanny_ni_solicitudes_planes(
        tmp_path, pg_compatible):
    engine = _db_limpieza(tmp_path)
    try:
        with engine.connect() as conn:
            plan = mod.preparar_plan(conn, _args_plan())
    finally:
        engine.dispose()

    assert plan["ids_borrar"] == [1]
    assert mod.FANNY_USUARIO_ID not in plan["ids_borrar"]
    assert mod.FANNY_TRANSACCION_ID not in plan["ids_transacciones_colgantes"]
    assert len(plan["ids_transacciones_colgantes"]) == _COLGANTES_SIN_2593

    pasos = {p.tabla: p for p in plan["pasos"]}
    assert pasos["solicitudes_planes"].params["u"] == [1]
    assert pasos["pagos"].params["u"] == [1]
    assert pasos["suscripciones"].params["u"] == [1]
    assert mod.FANNY_PAGO_ID not in pasos["pagos"].params["u"]
    assert str(mod.FANNY_TRANSACCION_ID) not in str(
        pasos["transacciones_financieras"].params)


def test_integracion_aplicar_sin_2593_hace_commit_y_verifica(
        tmp_path, pg_compatible):
    """Aplica TODO el plan con COMMIT, con 47 colgantes y la 2593 ausente."""
    engine = _db_limpieza(tmp_path)
    conn = engine.connect()
    trans = conn.begin()
    try:
        plan = mod.preparar_plan(conn, _args_plan())
        assert len(plan["ids_transacciones_colgantes"]) == _COLGANTES_SIN_2593
        assert plan["antes"]["a_borrar"] == 1

        resultado = mod.ejecutar_plan_aplicado(conn, plan)
        assert resultado["codigo"] == mod.EXIT_OK, resultado["fallos"]
        assert resultado["fallos"] == []
        assert resultado["borradas_colgantes"] == _COLGANTES_SIN_2593
        assert resultado["keep_marcadas"] == mod.KEEP_ESPERADAS
        assert sum(resultado["refs_antes"].values()) == 0
        assert sum(resultado["refs_despues"].values()) == 0
        # La verificación corre dentro de la transacción, antes del COMMIT.
        assert mod.verificar_integridad(conn, plan, resultado) == []
        trans.commit()

        with engine.connect() as verif:
            assert verif.execute(text(
                "SELECT count(*) FROM usuarios WHERE id = 1")).scalar() == 0
            assert verif.execute(text(
                "SELECT count(*) FROM usuarios WHERE es_prueba = 1")).scalar() == 4
            assert verif.execute(text(
                "SELECT count(*) FROM candidatos_boxmagic")).scalar() == 716
            assert verif.execute(text(
                "SELECT count(*) FROM transacciones_financieras")).scalar() == 1
            assert verif.execute(text(
                "SELECT count(*) FROM transacciones_financieras "
                "WHERE id = :id AND referencia_tipo = 'solicitud_plan'"),
                {"id": mod.FANNY_TRANSACCION_ID}).scalar() == 1
            assert verif.execute(text(
                "SELECT usuario_id FROM pagos WHERE id = :id"),
                {"id": mod.FANNY_PAGO_ID}).scalar() == mod.FANNY_USUARIO_ID
            assert verif.execute(text(
                "SELECT referencia_id FROM pagos WHERE id = :id"),
                {"id": mod.FANNY_PAGO_ID}).scalar() == 170
            assert verif.execute(text(
                "SELECT count(*) FROM solicitudes_planes")).scalar() == 1
    finally:
        if trans.is_active:
            with contextlib.suppress(Exception):
                trans.rollback()
        conn.close()
        engine.dispose()


def test_integracion_verificacion_detecta_pago_de_fanny_borrado(
        tmp_path, pg_compatible):
    """Si el pago 30 desaparece, la verificación lo detecta ANTES del COMMIT."""
    engine = _db_limpieza(tmp_path)
    conn = engine.connect()
    trans = conn.begin()
    try:
        plan = mod.preparar_plan(conn, _args_plan())
        resultado = mod.ejecutar_plan_aplicado(conn, plan)
        assert resultado["codigo"] == mod.EXIT_OK
        conn.execute(text("DELETE FROM pagos WHERE id = :id"),
                     {"id": mod.FANNY_PAGO_ID})

        fallos = mod.verificar_integridad(conn, plan, resultado)
        assert any(f"pago {mod.FANNY_PAGO_ID}" in f for f in fallos), fallos
        trans.rollback()

        with engine.connect() as verif:
            assert verif.execute(text(
                "SELECT count(*) FROM pagos WHERE id = :id"),
                {"id": mod.FANNY_PAGO_ID}).scalar() == 1
    finally:
        if trans.is_active:
            with contextlib.suppress(Exception):
                trans.rollback()
        conn.close()
        engine.dispose()


def test_integracion_simulacion_deja_la_base_intacta(tmp_path, pg_compatible):
    """El mismo plan en modo simulación no persiste nada (ROLLBACK)."""
    engine = _db_limpieza(tmp_path)
    conn = engine.connect()
    trans = conn.begin()
    try:
        plan = mod.preparar_plan(conn, _args_plan())
        assert mod.ejecutar_simulacion(conn, plan) == mod.EXIT_OK
        trans.rollback()

        with engine.connect() as verif:
            assert verif.execute(text(
                "SELECT count(*) FROM usuarios")).scalar() == 14
            assert verif.execute(text(
                "SELECT count(*) FROM transacciones_financieras")).scalar() == 49
    finally:
        if trans.is_active:
            with contextlib.suppress(Exception):
                trans.rollback()
        conn.close()
        engine.dispose()


def test_integracion_aplicar_y_verificar_hace_commit_y_resume(
        tmp_path, pg_compatible, capsys):
    """El orquestador del modo aplicar: COMMIT, verificación nueva y resumen."""
    engine = _db_limpieza(tmp_path)
    conn = engine.connect()
    trans = conn.begin()
    try:
        plan = mod.preparar_plan(conn, _args_plan())
        assert mod._aplicar_y_verificar(engine, conn, trans, plan, "") == mod.EXIT_OK
        assert not trans.is_active

        salida = capsys.readouterr().out
        assert "COMMIT" in salida
        assert "APLICADA" in salida
        assert "47" in salida
        assert "usuarios borrados: 1" in salida
    finally:
        if trans.is_active:
            with contextlib.suppress(Exception):
                trans.rollback()
        conn.close()
        engine.dispose()

    with engine.connect() as verif:
        assert verif.execute(text(
            "SELECT count(*) FROM usuarios WHERE id = 1")).scalar() == 0
        assert verif.execute(text(
            "SELECT count(*) FROM transacciones_financieras "
            "WHERE id = :id"), {"id": mod.FANNY_TRANSACCION_ID}).scalar() == 1


def test_integracion_aplicar_y_verificar_devuelve_codigo_9_si_fanny_no_esta(
        tmp_path, pg_compatible, capsys):
    """Si la verificación falla, el modo aplicar revierte y devuelve 9."""
    engine = _db_limpieza(tmp_path)
    conn = engine.connect()
    trans = conn.begin()
    try:
        plan = mod.preparar_plan(conn, _args_plan())
        conn.execute(text("DELETE FROM pagos WHERE id = :id"),
                     {"id": mod.FANNY_PAGO_ID})
        codigo = mod._aplicar_y_verificar(engine, conn, trans, plan, "")
        assert codigo == mod.EXIT_VERIFICACION
        assert mod.EXIT_VERIFICACION == 9
        assert not trans.is_active
        salida = capsys.readouterr().out
        assert "código 9" in salida
        assert "ROLLBACK" in salida
        assert "base queda intacta" in salida
    finally:
        if trans.is_active:
            with contextlib.suppress(Exception):
                trans.rollback()
        conn.close()
        engine.dispose()

    # El ROLLBACK dejó la base como estaba: ni el usuario ficticio ni el pago se
    # borraron, y el COMMIT nunca ocurrió.
    with engine.connect() as verif:
        assert verif.execute(text(
            "SELECT count(*) FROM usuarios WHERE id = 1")).scalar() == 1
        assert verif.execute(text(
            "SELECT count(*) FROM pagos WHERE id = :id"),
            {"id": mod.FANNY_PAGO_ID}).scalar() == 1
        assert verif.execute(text(
            "SELECT count(*) FROM transacciones_financieras")).scalar() == 49


def test_integracion_prod_aplicar_conserva_2593_presente(tmp_path, pg_compatible):
    """En PROD la 2593 puede existir: no está en ninguna lista y el apply la deja."""
    engine = _db_limpieza(tmp_path, con_2593=True)
    conn = engine.connect()
    trans = conn.begin()
    try:
        plan = mod.preparar_plan(conn, _args_plan())
        assert 2593 not in plan["ids_transacciones_colgantes"]
        assert len(plan["ids_transacciones_colgantes"]) == _COLGANTES_SIN_2593

        resultado = mod.ejecutar_plan_aplicado(conn, plan)
        assert resultado["codigo"] == mod.EXIT_OK, resultado["fallos"]
        assert resultado["borradas_colgantes"] == _COLGANTES_SIN_2593
        assert mod.verificar_integridad(conn, plan, resultado) == []
        trans.commit()

        with engine.connect() as verif:
            assert verif.execute(text(
                "SELECT count(*) FROM transacciones_financieras "
                "WHERE id = 2593")).scalar() == 1
            assert verif.execute(text(
                "SELECT count(*) FROM transacciones_financieras")).scalar() == 2
            assert verif.execute(text(
                "SELECT count(*) FROM transacciones_financieras "
                "WHERE id = :id"), {"id": mod.FANNY_TRANSACCION_ID}).scalar() == 1
    finally:
        if trans.is_active:
            with contextlib.suppress(Exception):
                trans.rollback()
        conn.close()
        engine.dispose()


def test_integracion_prod_2593_no_aparece_en_el_plan_aunque_exista(
        tmp_path, pg_compatible, capsys):
    """El plan de PROD tampoco lista 2593 cuando la fila está presente."""
    engine = _db_limpieza(tmp_path, con_2593=True)
    try:
        with engine.connect() as conn:
            plan = mod.preparar_plan(conn, _args_plan())
    finally:
        engine.dispose()
    mod._imprimir_transacciones_colgantes(
        plan["transacciones_colgantes"], plan["monto_transacciones_colgantes"])
    salida = capsys.readouterr().out
    assert "\n2593" not in salida   # no aparece como fila del listado
    assert "no entra en la lista" in salida
    assert "filas=47" in salida


@pytest.mark.parametrize("total", [129, 1, 3, 716])
def test_integracion_candidatos_pasa_igual_antes_y_despues(
        tmp_path, pg_compatible, total):
    """Cualquier total del padrón pasa: se compara antes vs después, no 716."""
    engine = _db_limpieza(tmp_path, candidatos=total)
    conn = engine.connect()
    trans = conn.begin()
    try:
        plan = mod.preparar_plan(conn, _args_plan())
        assert plan["candidatos_antes"] == total
        assert mod._aplicar_y_verificar(engine, conn, trans, plan, "") == mod.EXIT_OK
        assert not trans.is_active
    finally:
        if trans.is_active:
            with contextlib.suppress(Exception):
                trans.rollback()
        conn.close()
        engine.dispose()

    with engine.connect() as verif:
        assert verif.execute(text(
            "SELECT count(*) FROM candidatos_boxmagic")).scalar() == total
        assert verif.execute(text(
            "SELECT count(*) FROM usuarios WHERE id = 1")).scalar() == 0


def test_integracion_candidatos_distintos_antes_y_despues_aborta_sin_commit(
        tmp_path, pg_compatible, capsys):
    """Si el padrón cambia durante la transacción, ROLLBACK y código != 0."""
    engine = _db_limpieza(tmp_path, candidatos=129)
    conn = engine.connect()
    trans = conn.begin()
    try:
        plan = mod.preparar_plan(conn, _args_plan())
        conn.execute(text(
            "INSERT INTO candidatos_boxmagic (id, tenant_id, correo) "
            "VALUES (900, 1, 'nuevo@box.test')"))

        codigo = mod._aplicar_y_verificar(engine, conn, trans, plan, "")
        assert codigo == mod.EXIT_CONTEO
        assert codigo != 0
        assert not trans.is_active
        salida = capsys.readouterr().out
        assert "candidatos_boxmagic cambió" in salida
        assert "ROLLBACK" in salida
    finally:
        if trans.is_active:
            with contextlib.suppress(Exception):
                trans.rollback()
        conn.close()
        engine.dispose()

    with engine.connect() as verif:
        assert verif.execute(text(
            "SELECT count(*) FROM usuarios WHERE id = 1")).scalar() == 1
        assert verif.execute(text(
            "SELECT count(*) FROM candidatos_boxmagic")).scalar() == 129


def test_verificar_integridad_ignora_la_constante_sin_argumento(
        tmp_path, pg_compatible):
    """Sin --candidatos-esperados la constante 716 no se evalúa."""
    engine = _db_limpieza(tmp_path, candidatos=129)
    conn = engine.connect()
    trans = conn.begin()
    try:
        plan = mod.preparar_plan(conn, _args_plan())
        resultado = mod.ejecutar_plan_aplicado(conn, plan)
        assert resultado["codigo"] == mod.EXIT_OK

        assert mod.CANDIDATOS_BOXMAGIC_ESPERADOS == 716
        assert mod.verificar_integridad(conn, plan, resultado) == []
        assert mod.verificar_integridad(conn, plan, resultado, 129) == []
        fallos = mod.verificar_integridad(conn, plan, resultado, 716)
        assert any("--candidatos-esperados pide 716" in f for f in fallos), fallos
        trans.rollback()
    finally:
        if trans.is_active:
            with contextlib.suppress(Exception):
                trans.rollback()
        conn.close()
        engine.dispose()


def test_integracion_candidatos_esperados_por_argumento_se_valida(
        tmp_path, pg_compatible, capsys):
    """Con --candidatos-esperados 716 y 129 reales: código 9 y ROLLBACK."""
    engine = _db_limpieza(tmp_path, candidatos=129)
    conn = engine.connect()
    trans = conn.begin()
    try:
        plan = mod.preparar_plan(conn, _args_plan())
        codigo = mod._aplicar_y_verificar(engine, conn, trans, plan, "",
                                          "prod", 716)
        assert codigo == mod.EXIT_VERIFICACION
        assert codigo != 0
        assert not trans.is_active
        assert "--candidatos-esperados pide 716" in capsys.readouterr().out
    finally:
        if trans.is_active:
            with contextlib.suppress(Exception):
                trans.rollback()
        conn.close()
        engine.dispose()

    with engine.connect() as verif:
        assert verif.execute(text(
            "SELECT count(*) FROM usuarios WHERE id = 1")).scalar() == 1


def test_integracion_candidatos_esperados_correcto_pasa(tmp_path, pg_compatible):
    """Con el total correcto por argumento, la verificación previa deja commitear."""
    engine = _db_limpieza(tmp_path, candidatos=129)
    conn = engine.connect()
    trans = conn.begin()
    try:
        plan = mod.preparar_plan(conn, _args_plan())
        assert mod._aplicar_y_verificar(
            engine, conn, trans, plan, "", "prod", 129) == mod.EXIT_OK
        assert not trans.is_active
    finally:
        if trans.is_active:
            with contextlib.suppress(Exception):
                trans.rollback()
        conn.close()
        engine.dispose()

    with engine.connect() as verif:
        assert verif.execute(text(
            "SELECT count(*) FROM usuarios WHERE id = 1")).scalar() == 0
        assert verif.execute(text(
            "SELECT count(*) FROM candidatos_boxmagic")).scalar() == 129


def test_dry_run_avisa_por_la_constante_sin_abortar(tmp_path, pg_compatible, capsys):
    """La constante 716 sólo deja un aviso informativo en el dry-run."""
    engine = _db_limpieza(tmp_path, candidatos=129)
    conn = engine.connect()
    trans = conn.begin()
    try:
        plan = mod.preparar_plan(conn, _args_plan())
        assert plan["candidatos_antes"] == 129
        assert mod.ejecutar_dry_run(conn, plan) == mod.EXIT_OK
        salida = capsys.readouterr().out
        assert "candidatos_boxmagic=129" in salida
        assert "no aborta nada" in salida
    finally:
        if trans.is_active:
            with contextlib.suppress(Exception):
                trans.rollback()
        conn.close()
        engine.dispose()

