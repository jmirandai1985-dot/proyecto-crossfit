"""Hallazgo #26: `suscripciones.mp_payer_id` se guarda con el cobro APROBADO y los
avisos que escriben la suscripción pasan por el control de versión (`version`).

Columnas de la migración 098 que hasta ahora NADIE escribía:

  * `mp_payer_id`: el pagador de Mercado Pago. Se guarda desde el cobro aprobado,
    SIN sobrescribir nunca con vacío y sin reescribir el mismo valor.
  * `version`: contador de la fila. `renovar_cobro_aprobado` lo usa como control de
    concurrencia OPTIMISTA: el UPDATE condicional (`WHERE version = :leida`) sólo
    avanza si nadie más cambió la fila.

Tests AISLADOS (sin red, sin base de datos): objetos y sesión de mentira.
`MP_SUSCRIPCION_RECURRENTE_HABILITADA` no se toca.

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_mp_payer_id.py -q
"""
import inspect
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services import suscripciones_mp as servicio                # noqa: E402


class _SuscripcionFalsa:
    """Lo mínimo de `Suscripcion` que tocan los helpers."""

    def __init__(self, payer_id=None, id_=77, version=0):
        self.id = id_
        self.mp_payer_id = payer_id
        self.version = version


class _ResultadoFalso:
    def __init__(self, rowcount):
        self.rowcount = rowcount


class _SesionFalsa:
    """Anota los `execute` y devuelve el `rowcount` que se le pida."""

    def __init__(self, rowcount=1):
        self.rowcount = rowcount
        self.ejecutadas = []

    def execute(self, sentencia, parametros=None):
        self.ejecutadas.append((str(sentencia), parametros or {}))
        return _ResultadoFalso(self.rowcount)


# ── A. `payer_de_cobro`: de dónde sale el pagador ───────────────────────────
def test_payer_desde_payer_id_del_cobro():
    assert servicio.payer_de_cobro({"id": "1", "payer_id": 123456}) == "123456"


def test_payer_desde_el_objeto_payer():
    assert servicio.payer_de_cobro({"payer": {"id": "99887766"}}) == "99887766"


def test_payer_desde_el_pago_que_lo_acredita():
    cobro = {"id": "1", "payment": {"id": "9", "payer_id": "555"}}
    assert servicio.payer_de_cobro(cobro) == "555"

    cobro = {"id": "1", "payment": {"id": "9", "payer": {"id": 4242}}}
    assert servicio.payer_de_cobro(cobro) == "4242"


def test_payer_sin_pagador_es_none():
    assert servicio.payer_de_cobro({"id": "1"}) is None
    assert servicio.payer_de_cobro({"payer": {}}) is None
    assert servicio.payer_de_cobro({"payer_id": "   "}) is None
    assert servicio.payer_de_cobro({"payer_id": None}) is None


def test_payer_ignora_los_textos_vacios_que_manda_la_api():
    assert servicio.payer_de_cobro({"payer_id": "null", "payer": {"id": "8"}}) == "8"
    assert servicio.payer_de_cobro({"payer_id": "None"}) is None


def test_payer_se_recorta_a_64_caracteres():
    largo = "9" * 100
    assert servicio.payer_de_cobro({"payer_id": largo}) == "9" * 64


# ── B. `_guardar_payer`: escribe, nunca con vacío, no repite ────────────────
def test_guarda_el_payer_cuando_la_columna_esta_vacia():
    suscripcion = _SuscripcionFalsa()
    assert servicio._guardar_payer(suscripcion, {"payer_id": "777"}) == "777"
    assert suscripcion.mp_payer_id == "777"


def test_no_sobrescribe_con_vacio():
    suscripcion = _SuscripcionFalsa(payer_id="777")
    assert servicio._guardar_payer(suscripcion, {"id": "1"}) is None
    assert suscripcion.mp_payer_id == "777", "un cobro sin pagador no borra el que había"


def test_no_reescribe_el_mismo_valor():
    suscripcion = _SuscripcionFalsa(payer_id="777")
    assert servicio._guardar_payer(suscripcion, {"payer_id": "777"}) is None
    assert suscripcion.mp_payer_id == "777"


def test_un_pagador_nuevo_reemplaza_al_anterior():
    suscripcion = _SuscripcionFalsa(payer_id="777")
    assert servicio._guardar_payer(suscripcion, {"payer_id": "888"}) == "888"
    assert suscripcion.mp_payer_id == "888", "gana el último cobro aprobado"


# ── C. `_reservar_version`: UPDATE condicional por versión ─────────────────
def test_reserva_la_version_con_un_update_condicional():
    db = _SesionFalsa(rowcount=1)
    suscripcion = _SuscripcionFalsa(id_=77, version=3)

    assert servicio._reservar_version(db, suscripcion, version_leida=3) is True

    sentencia, parametros = db.ejecutadas[0]
    assert "UPDATE suscripciones SET version = version + 1" in sentencia
    assert "WHERE id = :id AND version = :v" in sentencia, (
        "el UPDATE tiene que ser condicional: sin el WHERE no hay control")
    assert parametros == {"id": 77, "v": 3}


def test_si_otro_proceso_cambio_la_version_no_la_reserva():
    db = _SesionFalsa(rowcount=0)
    suscripcion = _SuscripcionFalsa(id_=77, version=3)

    assert servicio._reservar_version(db, suscripcion, version_leida=3) is False


def test_la_version_admite_none_y_arranca_en_cero():
    db = _SesionFalsa(rowcount=1)
    suscripcion = _SuscripcionFalsa(version=None)

    assert servicio._reservar_version(db, suscripcion, version_leida=0) is True
    assert db.ejecutadas[0][1]["v"] == 0


# ── D. El cableado: dónde se llama cada helper ─────────────────────────────
def test_procesar_cobro_guarda_el_payer_solo_en_las_ramas_aprobadas():
    codigo = inspect.getsource(servicio.procesar_cobro)
    llamadas = [i for i in range(len(codigo))
                if codigo.startswith("_guardar_payer(", i)]
    assert len(llamadas) == 2, (
        "una llamada para el cobro que cambia de estado y otra para el que nace")
    for posicion in llamadas:
        antes = codigo[max(0, posicion - 400):posicion]
        assert 'estado == "aprobado"' in antes, (
            "sólo se guarda el pagador de un cobro APROBADO")


def test_la_renovacion_usa_el_control_de_version():
    codigo = inspect.getsource(servicio.renovar_cobro_aprobado)
    assert "version_leida = int(" in codigo, "hay que leer la versión antes de escribir"
    assert "_reservar_version(db, suscripcion" in codigo
    assert codigo.index("_reservar_version(") < codigo.index(
        "_marcar_renovacion(pago, aplicada=True)"), (
        "la versión se reserva ANTES de marcar la renovación como aplicada")


def test_el_control_de_version_va_por_sql_crudo():
    codigo = inspect.getsource(servicio._reservar_version)
    assert "db.execute(" in codigo and "text(" in codigo
    assert ".update(" not in codigo, (
        "la sesión es autoflush=False: un UPDATE por ORM podría no emitirse")
