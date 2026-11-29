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

import csv
import importlib.util
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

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

