"""`GET /referidos/mi-progreso`: datos de SOLO LECTURA del box del alumno.

Guarda de fuente + schema (sin BD ni red):
  * la respuesta trae únicamente `programa_activo` y
    `porcentaje_descuento_invitador` además de lo que ya mostraba la pantalla;
  * esos dos valores salen de `configuracion_referidos` del MISMO tenant que el
    alumno autenticado (el `tenant_id` es parámetro del servicio);
  * el % del INVITADO y el motor NO se exponen: la pantalla no los necesita.

    cd backend && py -3.12 -m pytest tests/test_mi_progreso_config_unit.py -q --noconftest
"""
import re
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.schemas.referidos import MiProgresoOut  # noqa: E402

SERVICIO = BACKEND / "app/services/tramos_referidos_service.py"

CAMPOS = {
    "motor",
    "ciclo",
    "referidos_convertidos",
    "tramo_alcanzado",
    "siguiente_tramo",
    "faltan_para_siguiente",
    "escalera",
    "premio_pendiente_aplicar",
    "mensaje",
    "programa_activo",
    "porcentaje_descuento_invitador",
}


def _bloque_progreso() -> str:
    fuente = SERVICIO.read_text(encoding="utf-8")
    inicio = fuente.index("def progreso_actual")
    fin = fuente.index("# ── Serialización")
    return fuente[inicio:fin]


def test_mi_progreso_out_expone_solo_los_campos_de_la_pantalla():
    datos = MiProgresoOut(motor="tramos")
    assert set(datos.model_dump()) == CAMPOS
    assert datos.programa_activo is False
    assert datos.porcentaje_descuento_invitador == 0.0


def test_mi_progreso_out_acepta_el_porcentaje_del_invitador():
    datos = MiProgresoOut(motor="tramos", programa_activo=True,
                          porcentaje_descuento_invitador=12.5,
                          referidos_convertidos=2)
    assert datos.programa_activo is True
    assert datos.porcentaje_descuento_invitador == 12.5
    assert datos.referidos_convertidos == 2


def test_progreso_actual_lee_la_configuracion_del_mismo_tenant():
    bloque = _bloque_progreso()
    assert "ConfiguracionReferidos.tenant_id == tenant_id" in bloque
    assert '"programa_activo"' in bloque
    assert '"porcentaje_descuento_invitador"' in bloque
    assert bloque.count("**datos_config") == 2, (
        "faltan las dos ramas del progreso (con ciclo y sin ciclo)")


def test_progreso_actual_no_expone_el_porcentaje_del_invitado_ni_el_motor():
    bloque = _bloque_progreso()
    # El invitador termina en "r": el del invitado no debe aparecer.
    assert re.search(r"porcentaje_descuento_invitado(?!r)", bloque) is None
    assert "motor_premios" not in bloque
