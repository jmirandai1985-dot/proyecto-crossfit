"""Tests AISLADOS de `cargar_recuperacion_boxmagic.py` (sin Neon, sin PROD).

Cubren:
  * un correo fuera de activación con estado Inactivo -> recuperación;
  * un correo fuera de activación con estado Activo -> recuperación (grupo forzado);
  * un correo que ya está en activación NO se toca;
  * activación con != 129 aborta con 5;
  * --destino prod aborta con 2;
  * sin LIMPIEZA_BRANCH_URL aborta con 2;
  * --dry-run no llama a commit;
  * duplicados en el Excel abortan con 4 antes de conectar.

Se usa un Excel de prueba generado con openpyxl y una base SQLite temporal.
Nunca se usa el Excel real de `backend/data/` ni una base real.

    py -3.12 -m pytest backend/tests/test_cargar_recuperacion_boxmagic.py -q --noconftest
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from openpyxl import Workbook
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

BACKEND = Path(__file__).resolve().parents[1]
SCRIPT = BACKEND / "scripts" / "cargar_recuperacion_boxmagic.py"
COLUMNAS = ["Nombre", "Email", "Estado"]


def _cargar():
    """Carga el script por ruta (backend/scripts no es un paquete)."""
    nombre = "cargar_recuperacion_boxmagic_test"
    if nombre in sys.modules:
        return sys.modules[nombre]
    spec = importlib.util.spec_from_file_location(nombre, SCRIPT)
    modulo = importlib.util.module_from_spec(spec)
    sys.modules[nombre] = modulo
    spec.loader.exec_module(modulo)
    return modulo


mod = _cargar()


def _crear_excel(ruta, filas):
    """Excel mínimo con las columnas que usa el script."""
    libro = Workbook()
    hoja = libro.active
    hoja.append(COLUMNAS)
    for nombre, correo, estado in filas:
        hoja.append([nombre, correo, estado])
    libro.save(ruta)
    return ruta


def _crear_db(ruta, activacion=129, extras=()):
    """SQLite temporal con la tabla mínima y `activacion` filas de activación."""
    engine = create_engine(f"sqlite:///{ruta}", poolclass=NullPool)
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE candidatos_boxmagic ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " tenant_id INTEGER NOT NULL,"
            " nombre TEXT NOT NULL,"
            " correo TEXT,"
            " estado_boxmagic TEXT NOT NULL,"
            " grupo TEXT NOT NULL,"
            " origen TEXT NOT NULL DEFAULT 'boxmagic')"))
        for i in range(1, int(activacion) + 1):
            conn.execute(text(
                "INSERT INTO candidatos_boxmagic "
                "(tenant_id, nombre, correo, estado_boxmagic, grupo, origen) "
                "VALUES (1, :nombre, :correo, 'Activo', 'activacion', 'boxmagic')"),
                {"nombre": f"Activo {i}", "correo": f"activo{i}@example.com"})
        for fila in extras:
            conn.execute(text(
                "INSERT INTO candidatos_boxmagic "
                "(tenant_id, nombre, correo, estado_boxmagic, grupo, origen) "
                "VALUES (1, :nombre, :correo, :estado, :grupo, 'boxmagic')"),
                {"nombre": fila["nombre"], "correo": fila["correo"],
                 "estado": fila["estado"], "grupo": fila["grupo"]})
    engine.dispose()
    return ruta


def _leer_fila(ruta, correo):
    engine = create_engine(f"sqlite:///{ruta}", poolclass=NullPool)
    try:
        with engine.connect() as conn:
            fila = conn.execute(text(
                "SELECT id, nombre, correo, estado_boxmagic, grupo, origen "
                "FROM candidatos_boxmagic WHERE tenant_id = 1 AND correo = :correo"),
                {"correo": correo}).fetchone()
            return dict(fila._mapping) if fila else None
    finally:
        engine.dispose()


def _contar(ruta, grupo):
    engine = create_engine(f"sqlite:///{ruta}", poolclass=NullPool)
    try:
        with engine.connect() as conn:
            return int(conn.execute(text(
                "SELECT count(*) FROM candidatos_boxmagic "
                "WHERE tenant_id = 1 AND grupo = :grupo"),
                {"grupo": grupo}).scalar() or 0)
    finally:
        engine.dispose()


class _ConnEspia:
    """Connection que delega todo y cuenta los commit()."""

    def __init__(self, conn):
        self._conn = conn
        self.commits = 0

    def __getattr__(self, nombre):
        return getattr(self._conn, nombre)

    def commit(self):
        self.commits += 1
        return self._conn.commit()


class _EngineFalso:
    """Engine falso que devuelve conexiones SQLite al archivo temporal."""

    def __init__(self, ruta_db, espiar=False):
        self.ruta_db = str(ruta_db)
        self.espiar = espiar
        self.espia = None

    def connect(self):
        engine = create_engine(f"sqlite:///{self.ruta_db}", poolclass=NullPool)
        conn = engine.connect()
        if self.espiar:
            self.espia = _ConnEspia(conn)
            return self.espia
        return conn

    def dispose(self):
        pass


def _preparar_main(monkeypatch, ruta_db, espiar=False):
    """Deja un entorno de rama falso y un engine SQLite en lugar de Neon."""
    monkeypatch.setenv("LIMPIEZA_BRANCH_URL",
                       "postgresql://usuario:secreto@ep-rama-test.neon.tech/db")
    monkeypatch.setattr(mod, "cargar_ids_entorno", lambda: {
        "prod": "ep-prod-falso",
        "prod_ids": ("ep-prod-falso",),
        "test_ids": ("ep-test-falso",),
        "retirados": (),
        "urls": (),
    })
    engine = _EngineFalso(ruta_db, espiar=espiar)
    monkeypatch.setattr(mod, "crear_engine", lambda url: engine)
    return engine


# ── Flujo principal (SQLite + engine falso) ─────────────────────────────────
def test_correo_inactivo_fuera_de_activacion_va_a_recuperacion(tmp_path, monkeypatch):
    db = _crear_db(tmp_path / "db.sqlite", activacion=129)
    excel = _crear_excel(tmp_path / "ok.xlsx", [
        ("Persona Inactiva", "nuevo.inactivo@example.com", "Inactivo"),
    ])
    _preparar_main(monkeypatch, db)

    codigo = mod.main(["--destino", "branch", "--archivo", str(excel),
                       "--aplicar", "--confirmar", mod.CONFIRMAR_APLICAR])

    assert codigo == mod.EXIT_OK
    fila = _leer_fila(db, "nuevo.inactivo@example.com")
    assert fila is not None
    assert fila["grupo"] == "recuperacion"
    assert fila["estado_boxmagic"] == "Inactivo"
    assert _contar(db, "activacion") == 129


def test_correo_activo_fuera_de_activacion_tambien_va_a_recuperacion(tmp_path, monkeypatch):
    db = _crear_db(tmp_path / "db.sqlite", activacion=129)
    excel = _crear_excel(tmp_path / "activo.xlsx", [
        ("Persona Activa", "nuevo.activo@example.com", "Activo"),
    ])
    _preparar_main(monkeypatch, db)

    codigo = mod.main(["--destino", "branch", "--archivo", str(excel),
                       "--aplicar", "--confirmar", mod.CONFIRMAR_APLICAR])

    assert codigo == mod.EXIT_OK
    fila = _leer_fila(db, "nuevo.activo@example.com")
    assert fila is not None
    assert fila["grupo"] == "recuperacion"   # el grupo se fuerza, no se deriva del estado
    assert fila["estado_boxmagic"] == "Activo"
    assert _contar(db, "activacion") == 129


def test_correo_que_ya_esta_en_activacion_no_se_toca(tmp_path, monkeypatch):
    db = _crear_db(tmp_path / "db.sqlite", activacion=128, extras=[{
        "nombre": "Original", "correo": "protegido@example.com",
        "estado": "Activo", "grupo": "activacion",
    }])
    excel = _crear_excel(tmp_path / "protegido.xlsx", [
        ("Cambiado", "protegido@example.com", "Inactivo"),
    ])
    _preparar_main(monkeypatch, db)

    codigo = mod.main(["--destino", "branch", "--archivo", str(excel),
                       "--aplicar", "--confirmar", mod.CONFIRMAR_APLICAR])

    assert codigo == mod.EXIT_OK
    fila = _leer_fila(db, "protegido@example.com")
    assert fila["nombre"] == "Original"
    assert fila["estado_boxmagic"] == "Activo"
    assert fila["grupo"] == "activacion"
    assert _contar(db, "activacion") == 129
    assert _contar(db, "recuperacion") == 0


def test_activacion_distinta_de_129_aborta_con_5(tmp_path, monkeypatch):
    db = _crear_db(tmp_path / "db.sqlite", activacion=128)
    excel = _crear_excel(tmp_path / "x.xlsx", [
        ("Alguien", "alguien@example.com", "Inactivo"),
    ])
    _preparar_main(monkeypatch, db)

    codigo = mod.main(["--destino", "branch", "--archivo", str(excel), "--dry-run"])

    assert codigo == mod.EXIT_CONTEO
    assert _leer_fila(db, "alguien@example.com") is None
    assert _contar(db, "activacion") == 128


def test_destino_prod_aborta_con_2(tmp_path):
    excel = _crear_excel(tmp_path / "x.xlsx", [("A", "a@example.com", "Inactivo")])
    assert mod.main(["--destino", "prod", "--archivo", str(excel)]) == mod.EXIT_CONFIG


def test_sin_limpieza_branch_url_aborta_con_2(tmp_path, monkeypatch):
    monkeypatch.delenv("LIMPIEZA_BRANCH_URL", raising=False)
    excel = _crear_excel(tmp_path / "x.xlsx", [("A", "a@example.com", "Inactivo")])
    assert mod.main(["--destino", "branch", "--dry-run", "--archivo", str(excel)]) \
        == mod.EXIT_CONFIG


def test_dry_run_no_llama_a_commit_ni_escribe(tmp_path, monkeypatch):
    db = _crear_db(tmp_path / "db.sqlite", activacion=129)
    excel = _crear_excel(tmp_path / "x.xlsx", [
        ("Nueva", "nueva.dry@example.com", "Inactivo"),
    ])
    engine = _preparar_main(monkeypatch, db, espiar=True)

    codigo = mod.main(["--destino", "branch", "--dry-run", "--archivo", str(excel)])

    assert codigo == mod.EXIT_OK
    assert engine.espia is not None
    assert engine.espia.commits == 0
    assert _leer_fila(db, "nueva.dry@example.com") is None
    assert _contar(db, "activacion") == 129


def test_duplicados_en_excel_abortan_con_4_antes_de_conectar(tmp_path, monkeypatch):
    excel = _crear_excel(tmp_path / "dup.xlsx", [
        ("Uno", "dup@example.com", "Inactivo"),
        ("Dos", "DUP@example.com", "Activo"),
    ])
    _preparar_main(monkeypatch, tmp_path / "no-debe-usarse.sqlite")

    def _no_conectar(url):
        raise AssertionError("el script intentó conectar antes de abortar por duplicados")

    monkeypatch.setattr(mod, "crear_engine", _no_conectar)
    assert mod.main(["--destino", "branch", "--archivo", str(excel), "--dry-run"]) \
        == mod.EXIT_DATOS


def test_aplicar_sin_confirmar_aborta_con_2(tmp_path):
    excel = _crear_excel(tmp_path / "x.xlsx", [("A", "a@example.com", "Inactivo")])
    assert mod.main(["--destino", "branch", "--aplicar", "--archivo", str(excel)]) \
        == mod.EXIT_CONFIG


def test_url_pooler_aborta_con_2(tmp_path, monkeypatch):
    monkeypatch.setenv(
        "LIMPIEZA_BRANCH_URL",
        "postgresql://usuario:secreto@ep-rama-pooler.neon.tech/db")
    monkeypatch.setattr(mod, "cargar_ids_entorno", lambda: {
        "prod": "ep-prod-falso", "prod_ids": ("ep-prod-falso",),
        "test_ids": ("ep-test-falso",), "retirados": (), "urls": (),
    })
    excel = _crear_excel(tmp_path / "x.xlsx", [("A", "a@example.com", "Inactivo")])
    assert mod.main(["--destino", "branch", "--dry-run", "--archivo", str(excel)]) \
        == mod.EXIT_CONFIG


def test_url_no_postgresql_aborta_con_2(tmp_path, monkeypatch):
    monkeypatch.setenv("LIMPIEZA_BRANCH_URL", "mysql://u:p@ep-rama.neon.tech/db")
    excel = _crear_excel(tmp_path / "x.xlsx", [("A", "a@example.com", "Inactivo")])
    assert mod.main(["--destino", "branch", "--dry-run", "--archivo", str(excel)]) \
        == mod.EXIT_CONFIG


# ── Lectura pura del Excel ───────────────────────────────────────────────────
def test_leer_excel_normaliza_correo_y_detecta_duplicados_y_estados_raros(tmp_path):
    excel = _crear_excel(tmp_path / "lectura.xlsx", [
        ("Ana", " Ana.Perez@Example.COM ", "Activo"),
        ("Duplicada", "ana.perez@example.com", "Inactivo"),
        ("Rara", "rara@example.com", "Suspendido"),
        ("Sin correo", "", "Inactivo"),
    ])

    resultado = mod.leer_excel(excel)

    assert resultado.total_filas == 4
    assert [f.correo for f in resultado.filas] == [
        "ana.perez@example.com", "rara@example.com"]
    assert resultado.filas[0].estado_boxmagic == "Activo"
    assert resultado.filas[1].estado_boxmagic == "Suspendido"
    assert len(resultado.duplicados) == 1
    assert resultado.duplicados[0]["correo"] == "ana.perez@example.com"
    assert len(resultado.saltadas) == 1
    assert len(resultado.estados_raros) == 1


def test_clasificar_protege_activacion_por_correo_y_por_grupo():
    filas = [
        mod.FilaExcel("Nueva", "nueva@example.com", "Activo"),
        mod.FilaExcel("Protegida", "protegida@example.com", "Inactivo"),
        mod.FilaExcel("Protegida 2", "protegida2@example.com", "Inactivo"),
    ]
    existentes = [
        {"id": 99, "correo": "protegida2@example.com", "nombre": "Original",
         "estado_boxmagic": "Activo", "grupo": "activacion"},
    ]
    plan = mod.clasificar(filas, {"protegida@example.com"}, existentes)

    assert [f.correo for f in plan.nuevas] == ["nueva@example.com"]
    assert [f.correo for f in plan.protegidas] == [
        "protegida@example.com", "protegida2@example.com"]
    assert plan.actualizadas == []
