"""Liderazgo del scheduler SIN latido: se verifica en cada disparo de un job.

Por qué existe
--------------
El latido de 5 minutos (`job_vigilar_liderazgo`) consultaba Neon cada 5 min para
verificar el lock de líder; Neon suspende el compute a los 5 min de inactividad, así
que la base nunca dormía. Desde 2026-12:

  · NO hay job de intervalo (ni `LATIDO_MIN`, ni latido en líder ni en standby);
  · TODAS las instancias agendan los 9 jobs; cada disparo pasa por `_con_liderazgo`,
    que llama a `asegurar_liderazgo()` antes de ejecutar la lógica del job;
  · `asegurar_liderazgo()` verifica el lock si esta instancia cree ser líder y, si no
    lo es (o la verificación falla), lo suelta y lo intenta retomar; si no lo logra,
    el job se OMITE con un WARNING (sin error y sin ejecutar nada);
  · `lock_de_job` (job, día) sigue siendo la segunda línea de defensa, intacta.

Acá se fija, sin BD y sin correos:
  · no hay `add_job` de intervalo ni latido en el módulo;
  · programar los jobs NO consulta la base: sólo el disparo lo hace;
  · líder con el lock vivo → verifica y corre el job (no re-toma);
  · líder que perdió el lock → suelta la conexión, retoma y corre;
  · otra instancia es líder → el job se omite y su lógica no se ejecuta;
  · standby con el lock libre → en el PRIMER job pasa a liderar y lo corre;
  · el lock se verifica en OTRO hilo (no congela el event loop) y un error del lock
    omite el job sin tumbar el scheduler.

    py -3.12 -m pytest tests/test_scheduler_lider_latido.py -q --noconftest
"""
import ast
import asyncio
import logging
import sys
import threading
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import pytest  # noqa: E402
from apscheduler.schedulers.background import BackgroundScheduler  # noqa: E402

import app.services.scheduler as sch          # noqa: E402
import app.services.scheduler_lock as sl       # noqa: E402

FUENTE = (BACKEND / "app" / "services" / "scheduler.py").read_text(encoding="utf-8")


class _LockFalso:
    """Doble de `scheduler_lock`: registra el orden de las llamadas, sin BD."""

    def __init__(self, *, es_lider, verifica=True, toma=True):
        self.es_lider = es_lider
        self.verifica = verifica
        self.toma = toma
        self.llamadas = []

    def __call__(self, monkeypatch):
        monkeypatch.setattr(sl, "es_lider", lambda: self.es_lider)
        monkeypatch.setattr(sl, "verificar_lock_lider", self._verificar)
        monkeypatch.setattr(sl, "tomar_lock_lider", self._tomar)
        monkeypatch.setattr(sl, "olvidar_lock_lider", self._olvidar)
        return self

    def _verificar(self, conexion=None):
        self.llamadas.append("verificar")
        return self.verifica

    def _tomar(self):
        self.llamadas.append("tomar")
        if self.toma:
            self.es_lider = True
            return True
        return False

    def _olvidar(self):
        self.llamadas.append("olvidar")
        self.es_lider = False


def _job_que_anota(registro, nombre):
    """Job falso: anota en `registro` que su lógica se ejecutó."""
    async def _job():
        registro.append(nombre)
        return nombre
    return _job


def _disparar(job_id, func):
    """Corre UN disparo del job envuelto (como lo haría APScheduler)."""
    return asyncio.run(sch._con_liderazgo(job_id, func)())


# ══════════════════════════════════════════════════════════════════════════════
# Sin latido: ningún job de intervalo y programar no consulta la base
# ══════════════════════════════════════════════════════════════════════════════
def test_no_existe_ningun_job_de_intervalo_ni_latido():
    """El latido y su `LATIDO_MIN` ya no existen; el único `add_job` no es `interval`."""
    for nombre in ("LATIDO_MIN", "job_vigilar_liderazgo", "_programar_latido",
                   "sincronizar_liderazgo", "_quitar_jobs_de_negocio"):
        assert not hasattr(sch, nombre), f"{nombre} tendría que estar eliminado"
    llamadas = [n for n in ast.walk(ast.parse(FUENTE))
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr == "add_job"]
    assert len(llamadas) == 1, "tiene que haber UN solo add_job (en _programar)"
    argumentos = llamadas[0].args
    assert not (len(argumentos) >= 2 and isinstance(argumentos[1], ast.Constant)
                and argumentos[1].value == "interval")


def test_el_lock_solo_se_toca_al_arrancar_y_en_asegurar_liderazgo():
    """Sólo `iniciar_scheduler` (una vez) y `asegurar_liderazgo` (cada job) tocan el lock."""
    tocadores = set()
    for nodo in ast.walk(ast.parse(FUENTE)):
        if isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for sub in ast.walk(nodo):
                if isinstance(sub, ast.Name) and sub.id in (
                        "verificar_lock_lider", "tomar_lock_lider"):
                    tocadores.add(nodo.name)
    assert tocadores == {"asegurar_liderazgo", "iniciar_scheduler"}, (
        "el lock se consulta en el arranque y en cada disparo; en ningún otro lado "
        f"(en particular, ningún intervalo): {sorted(tocadores)}")


def test_programar_los_jobs_no_consulta_la_base(monkeypatch):
    """Un día sin disparos no llama a verificar_lock_lider ni a tomar_lock_lider."""
    lock = _LockFalso(es_lider=False, toma=False)(monkeypatch)
    real = BackgroundScheduler(timezone="America/Santiago")
    real.start(paused=True)
    try:
        monkeypatch.setattr(sch, "scheduler", real)
        sch._programar_jobs_de_negocio()          # 9 jobs agendados, ninguno se dispara
        assert lock.llamadas == [], "agendar no puede consultar el lock"
        assert sorted(j.id for j in real.get_jobs()) == sorted(sch.IDS_NEGOCIO)
        assert all(type(j.trigger).__name__ == "CronTrigger" for j in real.get_jobs())
    finally:
        real.shutdown(wait=False)


# ══════════════════════════════════════════════════════════════════════════════
# Un disparo: líder con el lock vivo
# ══════════════════════════════════════════════════════════════════════════════
def test_job_con_lider_ok_verifica_antes_de_correr(monkeypatch):
    """Verificación OK: el job corre y no se vuelve a tomar el lock."""
    lock = _LockFalso(es_lider=True, verifica=True)(monkeypatch)
    registro = []

    assert _disparar("alerta_renovacion", _job_que_anota(registro, "job")) == "job"

    assert lock.llamadas == ["verificar"]
    assert registro == ["job"]


def test_la_verificacion_del_lock_va_antes_de_la_logica_del_job(monkeypatch):
    orden = []
    lock = _LockFalso(es_lider=True, verifica=True)(monkeypatch)
    verificar_real = sl.verificar_lock_lider

    def verificar_que_anota(conexion=None):
        orden.append("lock")
        return verificar_real(conexion=conexion)

    monkeypatch.setattr(sl, "verificar_lock_lider", verificar_que_anota)

    async def _job():
        orden.append("job")
        return 0

    assert _disparar("cierre_mes", _job) == 0
    assert orden == ["lock", "job"]
    assert lock.llamadas == ["verificar"]


# ══════════════════════════════════════════════════════════════════════════════
# Lock perdido: se suelta la conexión muerta, se retoma y el job corre
# ══════════════════════════════════════════════════════════════════════════════
def test_job_con_lock_perdido_retoma_y_corre(monkeypatch):
    """Perdió el lock (p. ej. Neon suspendió la sesión): olvida, retoma y ejecuta."""
    lock = _LockFalso(es_lider=True, verifica=False, toma=True)(monkeypatch)
    registro = []

    assert _disparar("evaluar_tramos_referidos",
                     _job_que_anota(registro, "job")) == "job"

    assert lock.llamadas == ["verificar", "olvidar", "tomar"]
    assert lock.es_lider is True
    assert registro == ["job"]


def test_lider_que_pierde_el_lock_y_otra_instancia_lo_toma_omite_el_job(monkeypatch):
    lock = _LockFalso(es_lider=True, verifica=False, toma=False)(monkeypatch)
    registro = []

    assert _disparar("alerta_inactividad", _job_que_anota(registro, "job")) is None

    assert lock.llamadas == ["verificar", "olvidar", "tomar"]
    assert lock.es_lider is False
    assert registro == []


# ══════════════════════════════════════════════════════════════════════════════
# Otra instancia es líder: el job se omite (sin error) y no ejecuta su lógica
# ══════════════════════════════════════════════════════════════════════════════
def test_si_otra_instancia_es_lider_el_job_se_omite(monkeypatch, caplog):
    lock = _LockFalso(es_lider=False, toma=False)(monkeypatch)
    registro = []

    with caplog.at_level(logging.WARNING, logger="uvicorn.scheduler"):
        resultado = _disparar("generar_clases_diarias",
                              _job_que_anota(registro, "job"))

    assert resultado is None
    assert registro == [], "la lógica del job NO se ejecuta si no es líder"
    assert lock.llamadas == ["tomar"], "no verifica (no era líder): una sola consulta"
    texto = "\n".join(r.getMessage() for r in caplog.records)
    assert "generar_clases_diarias" in texto
    assert "OMITIDO" in texto and "otra instancia" in texto
    assert not any(r.levelno >= logging.ERROR for r in caplog.records), (
        "omitir por no ser líder NO es un error")


# ══════════════════════════════════════════════════════════════════════════════
# Standby: pasa a liderar en el primer job tras liberarse el lock
# ══════════════════════════════════════════════════════════════════════════════
def test_standby_se_vuelve_lider_en_el_primer_job_tras_liberarse_el_lock(monkeypatch):
    """Sin latido, la standby queda agendada y toma el relevo en su próximo disparo."""
    lock = _LockFalso(es_lider=False, toma=True)(monkeypatch)
    registro = []

    assert _disparar("alerta_renovacion", _job_que_anota(registro, "job1")) == "job1"
    assert lock.llamadas == ["tomar"]
    assert lock.es_lider is True

    # Ya es líder: el siguiente disparo verifica (no vuelve a tomar).
    assert _disparar("alerta_sin_creditos", _job_que_anota(registro, "job2")) == "job2"
    assert lock.llamadas == ["tomar", "verificar"]
    assert registro == ["job1", "job2"]


@pytest.mark.parametrize("es_lider, verifica, toma, esperado", [
    (True, True, True, "lider_ok"),
    (True, False, True, "lider_recuperado"),
    (False, True, True, "lider_nuevo"),
    (False, True, False, "standby"),
    (True, False, False, "standby"),
])
def test_asegurar_liderazgo_devuelve_el_estado(monkeypatch, es_lider, verifica, toma,
                                                esperado):
    _LockFalso(es_lider=es_lider, verifica=verifica, toma=toma)(monkeypatch)
    assert sch.asegurar_liderazgo() == esperado


# ══════════════════════════════════════════════════════════════════════════════
# El lock no puede bloquear el event loop ni tumbar el scheduler
# ══════════════════════════════════════════════════════════════════════════════
def test_el_lock_se_verifica_fuera_del_event_loop(monkeypatch):
    """`asegurar_liderazgo` habla con Neon (síncrono): el job lo manda a un hilo."""
    hilos = []

    def fake_asegurar():
        hilos.append(threading.get_ident())
        return "lider_ok"

    monkeypatch.setattr(sch, "asegurar_liderazgo", fake_asegurar)

    async def _job():
        return "corrio"

    assert _disparar("alerta_renovacion", _job) == "corrio"
    assert hilos and hilos[0] != threading.get_ident(), (
        "la verificación del lock corría en el hilo del event loop")


def test_si_el_lock_no_responde_el_job_se_omite_sin_tumbar_el_scheduler(monkeypatch,
                                                                        caplog):
    """Si Neon no responde, el job se omite con ERROR y el scheduler sigue vivo."""
    def boom():
        raise RuntimeError("sin BD")

    monkeypatch.setattr(sch, "asegurar_liderazgo", boom)
    registro = []

    with caplog.at_level(logging.ERROR, logger="uvicorn.scheduler"):
        assert _disparar("cierre_mes", _job_que_anota(registro, "job")) is None

    assert registro == []
    texto = "\n".join(r.getMessage() for r in caplog.records)
    assert "cierre_mes" in texto and "OMITIDO" in texto


# ══════════════════════════════════════════════════════════════════════════════
# Lo que NO se tocó: lock_de_job (job, día) y el claim atómico del correo
# ══════════════════════════════════════════════════════════════════════════════
def test_lock_de_job_sigue_en_los_jobs_de_dinero_y_alertas():
    for llamada in ('with lock_de_job("generar_clases_diarias") as puede',
                    'with lock_de_job("evaluar_tramos_referidos") as puede',
                    'with lock_de_job("cierre_mes") as puede',
                    'with lock_de_job("reentrenar_churn") as puede',
                    'with lock_de_job(f"alerta_{tipo}") as puede'):
        assert llamada in FUENTE, f"falta en scheduler.py: {llamada}"


def test_el_claim_atomico_de_notificaciones_sigue_intacto():
    alertas = (BACKEND / "app" / "services" / "alertas_email_service.py").read_text(
        encoding="utf-8")
    assert "ON CONFLICT (alumno_id, tipo, dia_chile)" in alertas
    modelo = (BACKEND / "app" / "models" / "notificacion_enviada.py").read_text(
        encoding="utf-8")
    assert 'Index("uq_notif_alumno_tipo_dia"' in modelo
