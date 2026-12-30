"""Consistencia entre el registro de jobs (`maintenance/jobs.py`) y `render.yaml`.

Sin red, sin base y sin correo: sólo lee archivos y hace imports. Se corre SIN
`conftest.py` (ese conftest habla con la API en :8000 y aborta si el servidor no es
TEST), igual que `test_retencion_unit.py` y `test_watchdog_backups.py`:

    py -3.12 -m pytest tests/test_jobs_registry.py -q --noconftest

QUÉ SE CUBRE (el "contrato único" de los Cron Jobs)
---------------------------------------------------
  * Todo `type: cron` de `render.yaml` está en el registro (por nombre), y todo cron
    de mantenimiento apunta a un módulo del registro: ni un cron huérfano ni un job
    escondido en el YAML.
  * Toda entrada PROGRAMADA de `JOBS` tiene su cron con el MISMO nombre y el MISMO
    `schedule` (los horarios viven en el registro; si alguien cambia uno solo, falla).
  * Todo módulo del registro IMPORTA y expone `main()` sin argumentos obligatorios:
    es lo mismo que valida el smoke test del build de `backend/Dockerfile.jobs`.
  * Los crons de jobs usan la imagen ÚNICA (`backend/Dockerfile.jobs`) y ninguno usa
    la retirada `Dockerfile.cola` (la que copiaba los módulos uno a uno).
"""
import importlib
import inspect
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
RAIZ = BACKEND.parent
sys.path.insert(0, str(BACKEND))

import pytest  # noqa: E402
import yaml  # noqa: E402

from maintenance import jobs as registro  # noqa: E402

# Sólo los jobs de mantenimiento: `dockerCommand: python -m maintenance.<módulo>`.
PREFIJO = "python -m maintenance."


def _crons():
    """Todos los `type: cron` de `render.yaml` (lista de dicts)."""
    datos = yaml.safe_load((RAIZ / "render.yaml").read_text(encoding="utf-8"))
    return [s for s in datos["services"] if s.get("type") == "cron"]


def _crons_de_mantenimiento():
    """Los crons cuyo `dockerCommand` es `python -m maintenance.<módulo> [args]`."""
    return [c for c in _crons()
            if str(c.get("dockerCommand", "")).strip().startswith(PREFIJO)]


def _modulo(comando: str) -> str:
    """`python -m maintenance.retencion_cloud archivar` -> `maintenance.retencion_cloud`."""
    partes = comando.split()
    assert partes[:2] == ["python", "-m"], f"dockerCommand inesperado: {comando!r}"
    return partes[2]


# ── render.yaml → registro ────────────────────────────────────────────────────
def test_todo_cron_esta_en_el_registro():
    """Ningún cron escapa del registro (aunque el comando no sea `python -m`)."""
    registrados = {job.name for job in registro.JOBS}
    huerfanos = [c["name"] for c in _crons() if c["name"] not in registrados]
    assert not huerfanos, f"crons que no están en maintenance/jobs.py: {huerfanos}"


def test_todo_cron_de_mantenimiento_apunta_a_un_modulo_del_registro():
    modulos = set(registro.modulos())
    fuera = {c["name"]: _modulo(c["dockerCommand"]) for c in _crons_de_mantenimiento()
             if _modulo(c["dockerCommand"]) not in modulos}
    assert not fuera, f"crons con un módulo que no está en el registro: {fuera}"


def test_los_crons_de_jobs_usan_la_imagen_unica():
    """`Dockerfile.cola` se retiró: ningún cron de mantenimiento puede usarlo."""
    malos = {c["name"]: c.get("dockerfilePath") for c in _crons_de_mantenimiento()
             if c.get("dockerfilePath") != "backend/Dockerfile.jobs"}
    assert not malos, f"crons con una imagen distinta de backend/Dockerfile.jobs: {malos}"


# ── registro → render.yaml ────────────────────────────────────────────────────
def test_todo_job_programado_tiene_su_cron_con_el_mismo_horario():
    """Nombre, módulo y `schedule` tienen que coincidir en los dos lados."""
    por_nombre = {c["name"]: c for c in _crons()}
    problemas = []
    for job in registro.programados():
        cron = por_nombre.get(job.name)
        if cron is None:
            problemas.append(f"{job.name}: está programado en el registro y no tiene cron")
            continue
        if _modulo(cron["dockerCommand"]) != job.module:
            problemas.append(f"{job.name}: módulo {job.module} != "
                             f"{_modulo(cron['dockerCommand'])} en render.yaml")
        if cron.get("schedule") != job.schedule:
            problemas.append(f"{job.name}: schedule {job.schedule!r} != "
                             f"{cron.get('schedule')!r} en render.yaml")
    assert not problemas, problemas


def test_run_daily_no_esta_en_el_registro():
    """`run_daily.py` es un runner interno, no un Cron Job de Render."""
    assert "maintenance.run_daily" not in registro.modulos()


def test_nombres_y_modulos_unicos():
    nombres = [job.name for job in registro.JOBS]
    assert len(nombres) == len(set(nombres)), "hay nombres de job duplicados"
    for job in registro.JOBS:
        assert job.module.startswith("maintenance."), job.module
        assert job.description.strip(), f"{job.name} no tiene descripción"


# ── contrato de los módulos ───────────────────────────────────────────────────
@pytest.mark.parametrize("module", registro.modulos())
def test_el_modulo_importa_y_expone_main(module):
    """El mismo chequeo del smoke test del build de `Dockerfile.jobs`."""
    modulo = importlib.import_module(module)
    assert callable(getattr(modulo, "main", None)), f"{module} no expone main()"


@pytest.mark.parametrize("module", registro.modulos())
def test_main_no_exige_argumentos(module):
    """Un cron no puede depender de argumentos obligatorios (ids, tenants, rutas)."""
    main = getattr(importlib.import_module(module), "main")
    obligatorios = [p.name for p in inspect.signature(main).parameters.values()
                    if p.default is inspect.Parameter.empty
                    and p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD,
                                   p.KEYWORD_ONLY)]
    assert not obligatorios, f"{module}.main() exige argumentos: {obligatorios}"


# ── descripción de la reconciliación de pagos MP (Fase 1) ─────────────────────
def test_reconciliar_pagos_describe_que_reconcilia_abiertos_y_avisa_cerrados():
    job = next(j for j in registro.JOBS
               if j.module == "maintenance.reconciliar_pagos")
    assert "no activa planes" not in job.description
    assert "Reconcilia" in job.description
    assert "abiertos" in job.description
    assert "avisa" in job.description
    assert "cerrados" in job.description
