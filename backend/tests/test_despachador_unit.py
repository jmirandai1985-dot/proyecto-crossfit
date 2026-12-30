"""Tests unitarios del despachador de Cron Jobs — SIN red, sin base y sin tareas reales.

Se corre SIN `conftest.py` (ese conftest habla con la API en :8000 y aborta si el
servidor no es TEST):

    cd backend
    $env:ENVIRONMENT='test'; $env:EMAIL_MODO='noop'
    py -3.12 -m pytest tests/test_despachador_unit.py -q --noconftest

Todas las tareas están MOCKEADAS: `despachador._cargar_modulo` devuelve módulos
falsos que sólo registran orden/argumentos y devuelven lo que el test pida. No se
conecta a nada, no se corre ninguna tarea real y no sale ningún correo.

Qué se cubre
------------
  * orden exacto de las tareas de cada grupo (`nocturno`, `ops`, `retencion`);
  * aislamiento de errores: excepción, `False` o exit != 0 de una tarea no detiene
    a las siguientes y el run termina en exit 1 con el resumen de fallidas;
  * exit codes: 0 todo ok, 1 alguna falla, 2 grupo desconocido / sin grupo / args
    de más;
  * condiciones por DÍA DE CHILE (`America/Santiago`), no por fecha UTC: día 1 y
    15 para mantenimiento, día 1 para restore drill, días 4/5/6 para retención y
    "nada que hacer" en otro día;
  * `sys.argv` propio de cada tarea (argumentos de `retencion_cloud archivar`) y
    restauración después, incluso si la tarea falla;
  * el entorno (y `DRY_RUN`) no cambia entre tareas;
  * import PEREZOSO: una tarea omitida no se importa y un módulo roto no detiene
    al resto;
  * los módulos de las tareas están en el registro `maintenance/jobs.py`.
"""
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

import pytest  # noqa: E402

from maintenance import despachador as d  # noqa: E402
from maintenance import jobs as registro  # noqa: E402

CHILE = ZoneInfo("America/Santiago")


def _registro_log():
    lineas = []
    return lineas, lineas.append


def _sin_tareas_reales(monkeypatch):
    """Si algo intenta importar un módulo de verdad, el test falla con claridad."""
    def prohibido(nombre):
        raise AssertionError(f"el test no mockeó el módulo {nombre!r}")
    monkeypatch.setattr(d, "_cargar_modulo", prohibido)


def _fake_cargar(ejecutadas, mapa=None):
    """`_cargar_modulo` falso.

    `mapa` = {modulo: valor}; `valor` puede ser:
      * una excepción ⇒ se lanza al importar (módulo roto);
      * una función  ⇒ es el `main()` de la tarea;
      * cualquier otro valor ⇒ `main()` devuelve ese valor.
    """
    mapa = mapa or {}

    def fake(nombre):
        valor = mapa.get(nombre, 0)
        ejecutadas.append(nombre)
        if isinstance(valor, BaseException):
            raise valor
        if callable(valor):
            return SimpleNamespace(main=valor)
        return SimpleNamespace(main=lambda: valor)

    return fake


# ── orden de las tareas ───────────────────────────────────────────────────────
def test_nocturno_corre_las_6_tareas_en_orden(monkeypatch):
    ejecutadas = []

    def fake(nombre):
        def _main():
            ejecutadas.append(nombre)
            return 0
        return SimpleNamespace(main=_main)

    monkeypatch.setattr(d, "_cargar_modulo", fake)
    log, anotar = _registro_log()
    rc = d.despachar("nocturno", ahora=datetime(2026, 12, 18, 0, 1, tzinfo=CHILE),
                     log=anotar)
    assert rc == d.EXIT_OK
    assert ejecutadas == [
        "maintenance.activar_planes_en_cola",
        "maintenance.marcar_plan_vencido",
        "maintenance.recargar_planes_extendidos",
        "maintenance.ejecutar_bajas_programadas",
        "maintenance.avisar_suscripciones_atascadas",
        "maintenance.reconciliar_pagos",
    ]
    assert any("fin del grupo: 6 ok" in linea for linea in log)


def test_nocturno_reconciliar_pagos_corre_con_aplicar(monkeypatch):
    """La tarea de reconciliación del nocturno pasa `--aplicar` (rescata abiertos)."""
    tareas = {t.modulo: t for t in d.GRUPOS["nocturno"]}
    tarea = tareas["maintenance.reconciliar_pagos"]
    assert tarea.args == ("--aplicar",)
    assert tarea.etiqueta == "reconciliar pagos MP"

    visto = {}

    def main_reconciliar():
        visto["argv"] = list(sys.argv[1:])
        return 0

    monkeypatch.setattr(
        d, "_cargar_modulo",
        _fake_cargar([], {"maintenance.reconciliar_pagos": main_reconciliar}))
    rc = d.despachar("nocturno", ahora=datetime(2026, 12, 18, 0, 1, tzinfo=CHILE))
    assert rc == d.EXIT_OK
    assert visto["argv"] == ["--aplicar"]


def test_ops_dia_1_corre_las_4_tareas_en_orden(monkeypatch):
    ejecutadas = []
    monkeypatch.setattr(d, "_cargar_modulo", _fake_cargar(ejecutadas, {}))
    log, anotar = _registro_log()
    rc = d.despachar("ops", ahora=datetime(2026, 12, 1, 3, 0, tzinfo=CHILE), log=anotar)
    assert rc == d.EXIT_OK
    assert ejecutadas == [
        "maintenance.backup_cloud",
        "maintenance.kpis_cloud",
        "maintenance.mantenimiento_cloud",
        "maintenance.restore_drill",
    ]


def test_ops_dia_15_corre_3_sin_restore_drill(monkeypatch):
    ejecutadas = []
    monkeypatch.setattr(d, "_cargar_modulo", _fake_cargar(ejecutadas, {}))
    rc = d.despachar("ops", ahora=datetime(2026, 12, 15, 3, 0, tzinfo=CHILE))
    assert rc == d.EXIT_OK
    assert ejecutadas == [
        "maintenance.backup_cloud",
        "maintenance.kpis_cloud",
        "maintenance.mantenimiento_cloud",
    ]


def test_ops_dia_18_salta_mantenimiento_y_drill_sin_importarlos(monkeypatch):
    ejecutadas = []
    monkeypatch.setattr(d, "_cargar_modulo", _fake_cargar(ejecutadas, {}))
    log, anotar = _registro_log()
    rc = d.despachar("ops", ahora=datetime(2026, 12, 18, 3, 0, tzinfo=CHILE), log=anotar)
    assert rc == d.EXIT_OK
    # Import PEREZOSO: lo omitido ni siquiera se importa.
    assert ejecutadas == ["maintenance.backup_cloud", "maintenance.kpis_cloud"]
    assert any("omitida" in l and "mantenimiento PROD" in l for l in log)
    assert any("omitida" in l and "restore drill" in l for l in log)


# ── aislamiento de errores y exit codes ───────────────────────────────────────
def test_aislamiento_una_tarea_que_falla_no_detiene_a_las_siguientes(monkeypatch):
    ejecutadas = []

    def main_boom():
        raise RuntimeError("falló la primera")

    def main_false():
        return False

    def main_2():
        return 2

    mapa = {
        "maintenance.activar_planes_en_cola": main_boom,
        "maintenance.marcar_plan_vencido": main_false,
        "maintenance.recargar_planes_extendidos": main_2,
    }
    monkeypatch.setattr(d, "_cargar_modulo", _fake_cargar(ejecutadas, mapa))
    log, anotar = _registro_log()
    rc = d.despachar("nocturno", ahora=datetime(2026, 12, 18, 0, 1, tzinfo=CHILE),
                     log=anotar)
    assert rc == d.EXIT_FALLO
    # Las 6 se intentaron, aunque las 3 primeras fallaran.
    assert ejecutadas == [
        "maintenance.activar_planes_en_cola",
        "maintenance.marcar_plan_vencido",
        "maintenance.recargar_planes_extendidos",
        "maintenance.ejecutar_bajas_programadas",
        "maintenance.avisar_suscripciones_atascadas",
        "maintenance.reconciliar_pagos",
    ]
    assert any("fin del grupo: 3 ok · 0 omitida(s) · 3 fallida(s)" in l for l in log)
    resumen = [l for l in log if "FALLIDAS:" in l]
    assert len(resumen) == 1
    assert "activar planes en cola" in resumen[0]
    assert "devolvio False" in resumen[0]
    assert "exit 2" in resumen[0]


def test_import_roto_es_una_falla_aislada_y_no_detiene_al_resto(monkeypatch):
    ejecutadas = []
    mapa = {
        "maintenance.backup_cloud": ImportError("No module named 'boto3'"),
    }
    monkeypatch.setattr(d, "_cargar_modulo", _fake_cargar(ejecutadas, mapa))
    log, anotar = _registro_log()
    rc = d.despachar("ops", ahora=datetime(2026, 12, 18, 3, 0, tzinfo=CHILE), log=anotar)
    assert rc == d.EXIT_FALLO
    assert ejecutadas == ["maintenance.backup_cloud", "maintenance.kpis_cloud"]
    assert any("ImportError" in l and "boto3" in l for l in log)


def test_modulo_sin_main_es_falla(monkeypatch):
    monkeypatch.setattr(d, "_cargar_modulo", lambda nombre: SimpleNamespace())
    log, anotar = _registro_log()
    ok, detalle = d.ejecutar_tarea(d.Tarea("sin main", "modulo.x"), log=anotar)
    assert ok is False
    assert "no expone main()" in detalle


def test_import_perezoso_real_con_modulo_inexistente_y_modulo_valido(monkeypatch):
    """Con el import REAL: un módulo que no existe falla, y `maintenance.jobs`
    (import real, seguro: sólo imprime el registro) corre y devuelve 0."""
    tareas = (
        d.Tarea("rota", "maintenance.modulo_que_no_existe_xyz"),
        d.Tarea("registro", "maintenance.jobs"),
    )
    log, anotar = _registro_log()
    rc = d.despachar_tareas(tareas, date(2026, 12, 18), log=anotar)
    assert rc == d.EXIT_FALLO
    assert any("rota" in l and "ModuleNotFoundError" in l for l in log)
    assert any("registro" in l and "· ok ·" in l for l in log)


@pytest.mark.parametrize("resultado, ok", [
    (0, True), (None, True), (True, True),
    (False, False), (1, False), (2, False), (-1, False),
])
def test_resultado_ok(resultado, ok):
    assert d._resultado_ok(resultado)[0] is ok


def test_system_exit_cero_es_ok_y_otro_es_falla():
    assert d._system_exit_ok(0)[0] is True
    assert d._system_exit_ok(None)[0] is True
    assert d._system_exit_ok(3)[0] is False


def test_log_no_filtra_secretos(monkeypatch):
    def main_boom():
        raise RuntimeError("no conecta a postgresql://usuario:clave-super-secreta@host/db")

    monkeypatch.setattr(d, "_cargar_modulo", _fake_cargar([], {"mod.a": main_boom}))
    log, anotar = _registro_log()
    rc = d.despachar_tareas((d.Tarea("a", "mod.a"),), date(2026, 12, 18), log=anotar)
    assert rc == d.EXIT_FALLO
    texto = "\n".join(log)
    assert "clave-super-secreta" not in texto
    assert "://***@" in texto


# ── sys.argv y entorno ────────────────────────────────────────────────────────
def test_sys_argv_propio_de_la_tarea_y_restauracion(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["pytest", "--noconftest", "previo"])
    visto = {}

    def main_retencion():
        visto["argv"] = list(sys.argv)
        return 0

    monkeypatch.setattr(d, "_cargar_modulo",
                        _fake_cargar([], {"maintenance.retencion_cloud": main_retencion}))
    rc = d.despachar_tareas(d.GRUPOS["retencion"], date(2026, 12, 4))
    assert rc == d.EXIT_OK
    assert visto["argv"] == [
        "maintenance.despachador:maintenance.retencion_cloud", "archivar",
    ]
    assert sys.argv == ["pytest", "--noconftest", "previo"]


def test_sys_argv_se_restaura_aunque_la_tarea_falle(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["pytest", "-q"])

    def main_boom():
        assert sys.argv[1:] == []
        raise RuntimeError("boom")

    monkeypatch.setattr(d, "_cargar_modulo", _fake_cargar([], {"mod.a": main_boom}))
    rc = d.despachar_tareas((d.Tarea("a", "mod.a"),), date(2026, 12, 18))
    assert rc == d.EXIT_FALLO
    assert sys.argv == ["pytest", "-q"]


def test_dry_run_y_entorno_no_cambian_entre_tareas(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "1")
    monkeypatch.delenv("EXTRA_TAREA", raising=False)
    visto_por_la_segunda = []

    def main_que_toca_el_entorno():
        os.environ["DRY_RUN"] = "0"          # una tarea lo cambia...
        os.environ["EXTRA_TAREA"] = "sucio"  # ...y agrega una variable
        return 0

    def main_que_mira_el_entorno():
        visto_por_la_segunda.append(
            (os.environ.get("DRY_RUN"), os.environ.get("EXTRA_TAREA")))
        return 0

    mapa = {"mod.a": main_que_toca_el_entorno, "mod.b": main_que_mira_el_entorno}
    monkeypatch.setattr(d, "_cargar_modulo", _fake_cargar([], mapa))
    rc = d.despachar_tareas((d.Tarea("a", "mod.a"), d.Tarea("b", "mod.b")),
                            date(2026, 12, 18))
    assert rc == d.EXIT_OK
    assert visto_por_la_segunda == [("1", None)]
    assert os.environ.get("DRY_RUN") == "1"
    assert "EXTRA_TAREA" not in os.environ


# ── CLI: uso, grupo desconocido y exit 2 ──────────────────────────────────────
@pytest.mark.parametrize("argv", [["otro"], ["NOCTURNO"], ["nocturno", "ops"], [""]])
def test_grupo_desconocido_o_uso_invalido_da_exit_2(argv, capsys):
    _ = argv  # el grupo no llega a ejecutarse: no hace falta mockear nada
    assert d.main(argv) == d.EXIT_USO
    err = capsys.readouterr().err
    assert "uso: python -m maintenance.despachador {nocturno | ops | retencion}" in err
    if len(argv) == 1:
        assert f"grupo desconocido: {argv[0]!r}" in err
        assert "grupos validos: nocturno, ops, retencion" in err


def test_sin_grupo_da_exit_2(capsys):
    assert d.main([]) == d.EXIT_USO
    err = capsys.readouterr().err
    assert "falta el grupo a ejecutar" in err


def test_despachar_grupo_desconocido_no_toca_ninguna_tarea(monkeypatch):
    _sin_tareas_reales(monkeypatch)
    log, anotar = _registro_log()
    assert d.despachar("otro", log=anotar) == d.EXIT_USO
    assert any("grupo desconocido" in l for l in log)


def test_main_nocturno_con_todo_ok_da_exit_0(monkeypatch):
    ejecutadas = []
    monkeypatch.setattr(d, "_cargar_modulo", _fake_cargar(ejecutadas, {}))
    assert d.main(["nocturno"]) == d.EXIT_OK
    assert len(ejecutadas) == 6


def test_main_acepta_argv_explicito_y_no_depende_de_sys_argv(monkeypatch):
    ejecutadas = []
    monkeypatch.setattr(sys, "argv", ["pytest"])
    monkeypatch.setattr(d, "_cargar_modulo", _fake_cargar(ejecutadas, {}))
    assert d.main(["ops"]) == d.EXIT_OK
    assert ejecutadas[:2] == ["maintenance.backup_cloud", "maintenance.kpis_cloud"]


# ── coherencia con el registro y la imagen ────────────────────────────────────
def test_todos_los_modulos_de_las_tareas_estan_en_el_registro():
    modulos = set(registro.modulos())
    usados = {t.modulo for grupo in d.GRUPOS.values() for t in grupo}
    assert usados <= modulos
    assert "maintenance.despachador" in modulos


def test_el_despachador_esta_registrado_para_los_3_servicios_nuevos():
    nombres = {job.name for job in registro.por_modulo("maintenance.despachador")}
    assert nombres == {
        "box-crossfit-nocturno-prod",
        "box-crossfit-ops-diario",
        "box-crossfit-retencion-prod",
    }


def test_dockerfile_jobs_trae_tzdata_para_zoneinfo():
    dockerfile = (BACKEND / "Dockerfile.jobs").read_text(encoding="utf-8")
    assert "tzdata" in dockerfile, (
        "zoneinfo necesita tzdata para resolver America/Santiago en la imagen")


# ── condiciones por día de CHILE ──────────────────────────────────────────────
def test_condicion_por_dia_usa_fecha_de_chile_y_no_utc(monkeypatch):
    """02:00 UTC del día 2 es día 1 en Chile (UTC-3 en diciembre) ⇒ corre todo."""
    ejecutadas = []
    monkeypatch.setattr(d, "_cargar_modulo", _fake_cargar(ejecutadas, {}))
    ahora_utc = datetime(2026, 12, 2, 2, 0, tzinfo=timezone.utc)
    assert ahora_utc.date() == date(2026, 12, 2)          # día UTC = 2
    assert ahora_utc.astimezone(CHILE).date() == date(2026, 12, 1)   # día Chile = 1
    rc = d.despachar("ops", ahora=ahora_utc)
    assert rc == d.EXIT_OK
    assert len(ejecutadas) == 4


@pytest.mark.parametrize("dia, esperadas", [
    (1, ["backup", "kpis", "mantenimiento", "restore"]),
    (15, ["backup", "kpis", "mantenimiento"]),
    (2, ["backup", "kpis"]),
    (16, ["backup", "kpis"]),
    (31, ["backup", "kpis"]),
])
def test_ops_condiciones_por_dia(monkeypatch, dia, esperadas):
    nombres = {
        "maintenance.backup_cloud": "backup",
        "maintenance.kpis_cloud": "kpis",
        "maintenance.mantenimiento_cloud": "mantenimiento",
        "maintenance.restore_drill": "restore",
    }
    ejecutadas = []

    def fake(nombre):
        def _main():
            ejecutadas.append(nombres[nombre])
            return 0
        return SimpleNamespace(main=_main)

    monkeypatch.setattr(d, "_cargar_modulo", fake)
    rc = d.despachar("ops", ahora=datetime(2026, 12, dia, 3, 0, tzinfo=CHILE))
    assert rc == d.EXIT_OK
    assert ejecutadas == esperadas


@pytest.mark.parametrize("dia, trabajo", [(4, "archivar"), (5, "auditoria"), (6, "anonimizar")])
def test_retencion_un_solo_trabajo_por_dia(monkeypatch, dia, trabajo):
    vistos = []

    def main_retencion():
        vistos.append(list(sys.argv[1:]))
        return 0

    monkeypatch.setattr(d, "_cargar_modulo",
                        _fake_cargar([], {"maintenance.retencion_cloud": main_retencion}))
    rc = d.despachar("retencion", ahora=datetime(2026, 12, dia, 14, 0, tzinfo=CHILE))
    assert rc == d.EXIT_OK
    assert vistos == [[trabajo]]


@pytest.mark.parametrize("dia", [1, 3, 7, 15, 18, 31])
def test_retencion_otro_dia_no_hace_nada(monkeypatch, dia):
    _sin_tareas_reales(monkeypatch)
    log, anotar = _registro_log()
    rc = d.despachar("retencion", ahora=datetime(2026, 12, dia, 14, 0, tzinfo=CHILE),
                     log=anotar)
    assert rc == d.EXIT_OK
    assert sum(l.startswith("[despachador]   omitida") for l in log) == 3
    assert any("fin del grupo: 0 ok · 3 omitida(s) · 0 fallida(s)" in l for l in log)
