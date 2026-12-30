"""Unitarios puros de `maintenance/reconciliar_pagos.py` (sin base ni red).

Cubre:
  * contadores: `aplicados` solo con resultado `"aplicado"`; el resto va a `otros`;
  * reintento: un `PagoEvento` existente se reprocesa si `procesado_en` es NULL
    o su `resultado` es `"error"`;
  * orden de `main()`: `reconciliar` ANTES de `expirar`, y los avisos al final,
    con las funciones mockeadas (también el pasaje de `--aplicar`).

Correr:
    cd backend && py -3.12 -m pytest tests/test_reconciliar_pagos_unit.py -q --noconftest
"""
import sys
from pathlib import Path
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from maintenance import reconciliar_pagos as job  # noqa: E402


# ── Contadores ───────────────────────────────────────────────────────────────

def test_contar_resultado_solo_aplicado_va_a_aplicados():
    informe = {"aplicados": 0, "otros": 0}
    job._contar_resultado(informe, "aplicado")
    assert informe == {"aplicados": 1, "otros": 0}


def test_contar_resultado_otros_para_el_resto():
    informe = {"aplicados": 0, "otros": 0}
    for resultado in ("duplicado", "monto_no_coincide", "desconocido"):
        job._contar_resultado(informe, resultado)
    assert informe == {"aplicados": 0, "otros": 3}


# ── Reintento de eventos ─────────────────────────────────────────────────────

def test_debe_reprocesar_evento_sin_procesar_o_en_error():
    assert job._debe_reprocesar(None) is False
    sin_procesar = SimpleNamespace(procesado_en=None, resultado=None)
    assert job._debe_reprocesar(sin_procesar) is True
    en_error = SimpleNamespace(procesado_en="2026-12-28", resultado="error")
    assert job._debe_reprocesar(en_error) is True


def test_no_reprocesa_evento_ya_procesado():
    for resultado in ("aplicado", "duplicado", "monto_no_coincide"):
        evento = SimpleNamespace(procesado_en="2026-12-28", resultado=resultado)
        assert job._debe_reprocesar(evento) is False


# ── Orden de main() ──────────────────────────────────────────────────────────

class _SesionFalsa:
    def __init__(self):
        self.cerrada = False

    def close(self):
        self.cerrada = True


def _montar_main(monkeypatch):
    orden = []

    def fake_reconciliar(db, aplicar):
        orden.append(("reconciliar", aplicar))
        return {"aplicados": 0, "otros": 0}

    def fake_expirar(db, aplicar):
        orden.append(("expirar", aplicar))
        return {"candidatos": {}, "resultado": None}

    def fake_avisos(db):
        orden.append(("avisos", None))
        return {"avisados": 0}

    sesion = _SesionFalsa()
    monkeypatch.setattr(job, "SessionLocal", lambda: sesion)
    monkeypatch.setattr(job, "reconciliar", fake_reconciliar)
    monkeypatch.setattr(job, "expirar", fake_expirar)
    monkeypatch.setattr(job, "avisar_pagos_aprobados_no_aplicados", fake_avisos)
    return orden, sesion


def test_main_reconcilia_antes_de_expirar_con_aplicar(monkeypatch):
    orden, sesion = _montar_main(monkeypatch)
    assert job.main(["--aplicar"]) == 0
    assert orden == [
        ("reconciliar", True),
        ("expirar", True),
        ("avisos", None),
    ]
    assert sesion.cerrada is True


def test_main_sin_aplicar_mantiene_el_orden_en_dry_run(monkeypatch):
    orden, sesion = _montar_main(monkeypatch)
    assert job.main([]) == 0
    assert orden == [
        ("reconciliar", False),
        ("expirar", False),
        ("avisos", None),
    ]
    assert sesion.cerrada is True
