"""Guard unitario (sin red ni BD) contra la URL duplicada `/api/v1/api/v1`.

    cd backend && py -3.12 -m pytest tests/test_asistencia_urls_unit.py -q --noconftest
"""
from pathlib import Path

from tests.asistencia_urls import base_test, tiene_doble_api_v1, url_test

INTEGRACION = Path(__file__).with_name("test_asistencia_desmarcar_integracion.py")


def test_url_test_no_duplica_el_prefijo_api_v1():
    for path in ("/asistencia/clases/1/confirmar",
                 "asistencia/clases/1/confirmar",
                 "/api/v1/asistencia/clases/1/confirmar",
                 "api/v1/asistencia/clases/1/confirmar"):
        url = url_test(path, base="http://localhost:8000/api/v1")
        assert not tiene_doble_api_v1(url), url
        assert url == "http://localhost:8000/api/v1/asistencia/clases/1/confirmar"


def test_url_test_respeta_el_base_configurado():
    url = url_test("/reservas/9/asistencia", base="http://127.0.0.1:9000/api/v1/")
    assert url == "http://127.0.0.1:9000/api/v1/reservas/9/asistencia"
    assert base_test("http://127.0.0.1:9000/api/v1/") == \
        "http://127.0.0.1:9000/api/v1"


def test_el_archivo_de_integracion_no_vuelve_a_concatenar_el_prefijo():
    fuente = INTEGRACION.read_text(encoding="utf-8")
    assert '{BASE}/api/v1' not in fuente, (
        "quedó una URL como f\"{BASE}/api/v1/...\": usá url_test()")
    assert "api/v1/asistencia" not in fuente.replace("url_test(", ""), (
        "el path del endpoint no debe escribir el prefijo a mano")
