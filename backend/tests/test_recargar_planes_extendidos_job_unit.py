"""Job `maintenance.recargar_planes_extendidos`: contrato de exit code (sin BD).

Qué fija
--------
  * sin errores por suscripción -> `main()` retorna 0;
  * si el servicio reporta errores por suscripción (habiendo procesado las demás)
    -> retorna 1 y deja en el log cada error del detalle;
  * si falla la corrida completa (el servicio levanta una excepción) -> retorna 1,
    hace rollback y cierra la sesión.

Se mockea la capa de servicio (`_recargar`) y la sesión (`SessionLocal`): no se
usa base de datos ni red.

Correr (aislado, desde backend):
    ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest \\
        tests/test_recargar_planes_extendidos_job_unit.py -q -rfE --tb=short --noconftest
"""
import logging
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from maintenance import recargar_planes_extendidos as job  # noqa: E402


class SesionFalsa:
    def __init__(self):
        self.rollbacks = 0
        self.closed = False

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


def _preparar_sesion(monkeypatch):
    sesion = SesionFalsa()
    monkeypatch.setattr(job, "SessionLocal", lambda: sesion)
    return sesion


def test_sin_errores_termina_con_exit_0(monkeypatch):
    sesion = _preparar_sesion(monkeypatch)
    llamadas = []

    def servicio(db):
        llamadas.append(db)
        return {"revisadas": 2, "recargadas": 2, "errores": 0,
                "errores_detalle": []}

    monkeypatch.setattr(job, "_recargar", servicio)

    assert job.main([]) == 0
    assert len(llamadas) == 1 and isinstance(llamadas[0], SesionFalsa)
    assert sesion.rollbacks == 0 and sesion.closed is True


def test_error_por_elemento_procesa_todos_y_termina_con_exit_1(monkeypatch, caplog):
    sesion = _preparar_sesion(monkeypatch)

    def servicio(db):
        # Simula el resultado del servicio: 3 revisadas, 2 recargadas y 1 con
        # error (el servicio aísla y sigue procesando las demás).
        return {
            "revisadas": 3,
            "recargadas": 2,
            "errores": 1,
            "errores_detalle": [
                {"suscripcion_id": 42, "error": "fallo simulado de recarga"},
            ],
        }

    monkeypatch.setattr(job, "_recargar", servicio)

    with caplog.at_level(logging.INFO, logger=job.logger.name):
        codigo = job.main([])

    assert codigo == 1
    assert sesion.rollbacks == 0 and sesion.closed is True
    texto = caplog.text
    assert "2 recargada(s) de 3 revisada(s), 1 error(es)" in texto, (
        "el resumen mantiene el conteo de todas las suscripciones procesadas")
    assert "Suscripción #42 no se pudo recargar" in texto
    assert "fallo simulado de recarga" in texto


def test_corrida_completa_fallida_termina_con_exit_1(monkeypatch, caplog):
    sesion = _preparar_sesion(monkeypatch)

    def servicio(db):
        raise RuntimeError("falla general simulada")

    monkeypatch.setattr(job, "_recargar", servicio)

    with caplog.at_level(logging.ERROR, logger=job.logger.name):
        codigo = job.main([])

    assert codigo == 1
    assert sesion.rollbacks == 1, "rollback ante el fallo general"
    assert sesion.closed is True
    assert "Error general al recargar planes extendidos" in caplog.text
