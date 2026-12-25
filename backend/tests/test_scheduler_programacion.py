"""Tests de la programación de jobs del scheduler: coalesce + catch-up + sin latido.

Qué fija este archivo
---------------------
Dos fallas reales en producción:
  1) `misfire_grace_time=3600` sin `coalesce`/`max_instances`: varios disparos
     pendientes se acumulaban y corrían todos → correos repetidos.
  2) `add_job` sin `next_run_time` programa el PRÓXIMO disparo FUTURO, así que un
     deploy a las 09:02 (justo tras el job de las 09:00) hacía que ese día la
     alerta NUNCA saliera. `_proximo_disparo_con_catchup` + `_programar` lo
     recuperan si el disparo de hoy cayó dentro de la ventana de gracia.

Y el diseño sin latido (2026-12, ahorro de Neon): NO existe ningún job `interval`
en el scheduler, y TODAS las instancias (líder y standby) agendan los 9 jobs de
negocio. El liderazgo se asegura en cada disparo (`_con_liderazgo`), no con un
latido que consultaba la base cada 5 minutos.

Sin BD: el lock de líder está doblado para que `iniciar_scheduler()` corra.

    py -3.12 -m pytest tests/test_scheduler_programacion.py -q --noconftest
"""
import ast
import sys
from datetime import datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import pytz  # noqa: E402
from apscheduler.schedulers.background import BackgroundScheduler  # noqa: E402
from apscheduler.triggers.cron import CronTrigger  # noqa: E402

import app.services.scheduler as sch  # noqa: E402
import app.services.scheduler_lock as sl  # noqa: E402

TZ = pytz.timezone("America/Santiago")


def _ahora(h, m, dia=30, mes=9, anio=2026):
    return TZ.localize(datetime(anio, mes, dia, h, m, 0))


class _SchedulerFalso:
    """Registra los `add_job`/`start`/`remove_job` sin arrancar nada real."""

    def __init__(self):
        self.jobs = []
        self.iniciado = False

    def add_job(self, func, trigger, **kwargs):
        self.jobs.append((func, trigger, kwargs))

    def remove_job(self, job_id):
        self.jobs = [j for j in self.jobs if j[2].get("id") != job_id]

    def start(self):
        self.iniciado = True

    def ids(self):
        return [kw.get("id") for _, _, kw in self.jobs]


# ══════════════════════════════════════════════════════════════════════════════
# Política anti-duplicados
# ══════════════════════════════════════════════════════════════════════════════
def test_programar_pasa_politica_antiduplicados(monkeypatch):
    """`_programar` fija coalesce/max_instances/misfire_grace_time y el id."""
    falso = _SchedulerFalso()
    monkeypatch.setattr(sch, "scheduler", falso)
    trig = CronTrigger(hour=8, minute=0, timezone=TZ)

    sch._programar(lambda: None, trig, "alerta_renovacion", "x", _ahora(5, 0))

    _, _, kw = falso.jobs[0]
    assert kw["id"] == "alerta_renovacion"
    assert kw["coalesce"] is True
    assert kw["max_instances"] == 1
    assert kw["misfire_grace_time"] == sch.GRACIA_SEG == 3600
    assert kw["replace_existing"] is True
    assert "next_run_time" not in kw          # aún no es la hora: sin catch-up


def test_programar_marca_catchup_si_ya_paso(monkeypatch):
    """Si el disparo de hoy ya pasó dentro de la ventana, se fija next_run_time."""
    falso = _SchedulerFalso()
    monkeypatch.setattr(sch, "scheduler", falso)
    trig = CronTrigger(hour=9, minute=0, timezone=TZ)

    sch._programar(lambda: None, trig, "alerta_inactividad", "x", _ahora(9, 30))

    _, _, kw = falso.jobs[0]
    assert kw["next_run_time"].hour == 9
    assert kw["next_run_time"].date() == _ahora(9, 30).date()


# ══════════════════════════════════════════════════════════════════════════════
# Catch-up: recuperar el disparo del día tras un reinicio
# ══════════════════════════════════════════════════════════════════════════════
def test_catchup_recupera_disparo_reciente():
    """09:30 con job de 09:00 → devuelve HOY 09:00 (dentro de la hora de gracia)."""
    trig = CronTrigger(hour=9, minute=0, timezone=TZ)
    d = sch._proximo_disparo_con_catchup(trig, _ahora(9, 30))
    assert d is not None
    assert (d.hour, d.minute) == (9, 0)
    assert d.date() == _ahora(9, 30).date()


def test_catchup_no_rescata_disparo_viejo():
    """12:00 con job de 09:00 → fuera de la ventana (3h) → None."""
    trig = CronTrigger(hour=9, minute=0, timezone=TZ)
    assert sch._proximo_disparo_con_catchup(trig, _ahora(12, 0)) is None


def test_catchup_no_dispara_antes_de_la_hora():
    """08:00 con job de 09:00 → todavía no es la hora → None (lo programa normal)."""
    trig = CronTrigger(hour=9, minute=0, timezone=TZ)
    assert sch._proximo_disparo_con_catchup(trig, _ahora(8, 0)) is None


def test_catchup_cierre_mes_dia_1():
    """Cierre de mes (día 1, 00:05) se recupera si el proceso arranca 00:30."""
    trig = CronTrigger(day=1, hour=0, minute=5, timezone=TZ)
    d = sch._proximo_disparo_con_catchup(trig, _ahora(0, 30, dia=1, mes=10))
    assert d is not None
    assert (d.day, d.hour) == (1, 0)


def test_catchup_umbral_es_inclusivo():
    """Justo en el borde (exactamente 1h tarde) todavía se rescata."""
    trig = CronTrigger(hour=9, minute=0, timezone=TZ)
    assert sch._proximo_disparo_con_catchup(trig, _ahora(10, 0)) is not None
    assert sch._proximo_disparo_con_catchup(trig, _ahora(10, 1)) is None


# ══════════════════════════════════════════════════════════════════════════════
# Integración con APScheduler real (arrancado en pausa): el job queda agendado
# ══════════════════════════════════════════════════════════════════════════════
def test_scheduler_real_catchup_agenda_desde_el_pasado(monkeypatch):
    real = BackgroundScheduler(timezone=TZ)
    real.start(paused=True)
    try:
        monkeypatch.setattr(sch, "scheduler", real)
        sch._programar(lambda: None,
                       CronTrigger(hour=9, minute=0, timezone=TZ),
                       "alerta_inactividad", "x", _ahora(9, 30))
        job = real.get_job("alerta_inactividad")
        assert job.coalesce is True and job.max_instances == 1
        # catch-up: el próximo disparo es HOY 09:00 (en el pasado) → correrá al reactivar
        assert (job.next_run_time.hour, job.next_run_time.date()) == (9, _ahora(9, 30).date())
    finally:
        real.shutdown(wait=False)


def test_scheduler_real_sin_catchup_agenda_en_el_futuro(monkeypatch):
    """Sin catch-up, APScheduler agenda el próximo disparo futuro (no lo fuerza al pasado)."""
    real = BackgroundScheduler(timezone=TZ)
    real.start(paused=True)
    try:
        monkeypatch.setattr(sch, "scheduler", real)
        ahora = datetime.now(TZ)
        hora_futura = (ahora.hour + 2) % 24        # nunca "ya pasó": siempre agenda a futuro
        sch._programar(lambda: None,
                       CronTrigger(hour=hora_futura, minute=0, timezone=TZ),
                       "alerta_inactividad", "x", ahora)
        job = real.get_job("alerta_inactividad")
        assert job.next_run_time is not None
        assert job.next_run_time > ahora          # futuro, no forzado al pasado
    finally:
        real.shutdown(wait=False)


# ══════════════════════════════════════════════════════════════════════════════
# iniciar_scheduler(): líder programa los 9 jobs; standby no programa nada
# ══════════════════════════════════════════════════════════════════════════════
# 9 desde los Tramos de Referidos: los 8 de siempre (el último, `reentrenar_churn`)
# más `evaluar_tramos_referidos` (00:20 CLT). Si se agrega otro job, esta lista es
# el contrato. El job viejo de promociones por mes calendario se retiró el 13/12/2026.
IDS_ESPERADOS = ["generar_clases_diarias", "alerta_urgencia_renovacion",
                 "alerta_renovacion", "alerta_inactividad", "alerta_ultimo_credito",
                 "alerta_sin_creditos", "cierre_mes", "reentrenar_churn",
                 "evaluar_tramos_referidos"]


def test_iniciar_scheduler_lider_programa_los_9_jobs(monkeypatch):
    """El arranque intenta tomar el lock y agenda los 9 jobs (sin latido)."""
    falso = _SchedulerFalso()
    programados = []
    intentos = []
    monkeypatch.setattr(sch, "scheduler", falso)
    monkeypatch.setattr(sch, "_programar",
                        lambda f, t, i, n, a: programados.append(i))
    monkeypatch.setattr(sl, "tomar_lock_lider", lambda: intentos.append(True) or True)

    sch.iniciar_scheduler()

    assert intentos == [True], "el arranque sigue intentando tomar el lock una vez"
    assert programados == IDS_ESPERADOS
    assert falso.iniciado is True
    assert falso.ids() == [], "ya no se agenda ningún latido del lock"


def test_no_existe_ningun_job_de_intervalo_en_el_scheduler(monkeypatch):
    """Con `iniciar_scheduler()` real: los 9 jobs son CronTrigger y no hay `interval`."""
    falso = _SchedulerFalso()
    monkeypatch.setattr(sch, "scheduler", falso)
    monkeypatch.setattr(sl, "tomar_lock_lider", lambda: True)

    sch.iniciar_scheduler()

    assert sorted(falso.ids()) == sorted(IDS_ESPERADOS)
    for _, trigger, kw in falso.jobs:
        assert isinstance(trigger, CronTrigger), f"{kw.get('id')} no es CronTrigger"
    assert "vigilar_liderazgo" not in falso.ids()
    # El latido del lock ya no existe en el módulo.
    assert not hasattr(sch, "LATIDO_MIN")
    assert not hasattr(sch, "job_vigilar_liderazgo")
    assert not hasattr(sch, "_programar_latido")
    assert not hasattr(sch, "sincronizar_liderazgo")


def test_el_unico_add_job_del_scheduler_no_es_de_intervalo():
    """`_programar` es el ÚNICO `add_job` del módulo y su trigger no es "interval"."""
    fuente = (BACKEND / "app" / "services" / "scheduler.py").read_text(encoding="utf-8")
    llamadas = [n for n in ast.walk(ast.parse(fuente))
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr == "add_job"]
    assert len(llamadas) == 1, "tiene que haber UN solo add_job (en _programar)"
    argumentos = llamadas[0].args
    assert not (len(argumentos) >= 2 and isinstance(argumentos[1], ast.Constant)
                and argumentos[1].value == "interval"), (
        "volvió a aparecer un job de intervalo (el latido que despertaba a Neon)")


def test_tramos_de_referidos_se_agendan_0020(monkeypatch):
    """El motor único (tramos) corre todos los días a las 00:20 CLT."""
    falso = _SchedulerFalso()
    monkeypatch.setattr(sch, "scheduler", falso)

    sch._programar_jobs_de_negocio()

    jobs = {kw.get("id"): (func, trigger) for func, trigger, kw in falso.jobs}
    func, trigger = jobs["evaluar_tramos_referidos"]
    # El job agendado va envuelto por `_con_liderazgo`; el original queda en __wrapped__.
    assert func.__wrapped__ is sch.job_evaluar_tramos_referidos
    assert "hour='0'" in str(trigger)
    assert "minute='20'" in str(trigger)


def test_iniciar_scheduler_standby_tambien_programa_los_9_jobs(monkeypatch):
    """La standby agenda los MISMOS 9 jobs: sin latido, si no nunca volvería a liderar.

    Cada disparo pasa por `_con_liderazgo` → `asegurar_liderazgo`: mientras otra
    instancia tenga el lock el job se omite; cuando lo libere, esta instancia lo toma.
    """
    falso = _SchedulerFalso()
    programados = []
    monkeypatch.setattr(sch, "scheduler", falso)
    monkeypatch.setattr(sch, "_programar",
                        lambda f, t, i, n, a: programados.append(i))
    monkeypatch.setattr(sl, "tomar_lock_lider", lambda: False)

    sch.iniciar_scheduler()

    assert programados == IDS_ESPERADOS
    assert falso.iniciado is True
    assert falso.ids() == []

