"""Dashboard admin: la alerta de vencimientos avisa el fallo y ofrece Reintentar.

Qué fija este archivo (guard de fuente del FRONTEND, sin red y sin base). El commit
que reordenó el dashboard cambió la FORMA (la tarjeta "Vencimientos Inminentes" pasó
a ser una fila de "Requiere atención" y la carga local con `api.get` se reemplazó por
el hook compartido con el Inicio móvil), pero las propiedades son las mismas:

  A. El riesgo sale del resumen compartido (`useResumenAdmin`, churn en vivo) y los
     vencimientos de la consulta compartida (`useVencimientosInminentes`, 7 días): dos
     fuentes independientes, sin un `Promise.all` que las ate.
  B. Cuando la consulta falla NO se pinta un "0" que parezca "todo al día": el motivo
     va a la vista (`vencimientosError`) y la fila no se dibuja con un número falso
     (sólo con `planesPorVencer > 0`, que exige datos). El riesgo tampoco se pinta en 0
     mientras el modelo no esté reentrenado (`riesgoPendiente`).
  C. El bloque tiene un `AvisoCarga` con Reintentar (`cargarFidelizacion`), igual que el
     resto de la pantalla: antes, para volver a intentar había que recargar la página.
  D. No hay `admin_id` hardcodeado en la pantalla (el id sale del token).

Correr (aislado):
    cd backend && py -3.12 -m pytest tests/test_dashboard_fidelizacion_error_front.py -q --noconftest
"""
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]          # .../proyecto-crossfit


def _fuente(relativa: str) -> str:
    return (RAIZ / relativa).read_text(encoding="utf-8")


def test_a_los_vencimientos_salen_de_la_consulta_compartida():
    fuente = _fuente("frontend/src/pages/admin/Dashboard.jsx")
    assert "const cargarFidelizacion" in fuente
    # El riesgo vive en el resumen compartido; los vencimientos, en el hook compartido
    # con el Inicio móvil (mismos parámetros: 7 días).
    assert "useResumenAdmin(" in fuente
    assert "useVencimientosInminentes(tenant_id, 7)" in fuente
    assert "Promise.all(" not in fuente, (
        "un Promise.all ataría las dos fuentes: el fallo de una dejaría la otra vacía")


def test_b_el_error_se_avisa_y_no_se_pinta_un_cero_falso():
    fuente = _fuente("frontend/src/pages/admin/Dashboard.jsx")
    # El motivo del fallo de la consulta compartida queda a la vista (dentro del aviso:
    # "No se pudieron cargar: vencimientos inminentes: <motivo>")...
    assert "vencimientosQ.error" in fuente
    assert "mensajeError(vencimientosQ.error, 'No se pudo cargar el dato')" in fuente
    assert "secciones={[`vencimientos inminentes: ${vencimientosError}`]}" in fuente
    # ...y la fila del número sólo se dibuja con datos y valor > 0 (nunca un 0 falso).
    assert "planesPorVencer = vencimientosQ.data" in fuente
    assert "(planesPorVencer || 0) > 0 && (" in fuente
    # Riesgo: con el modelo sin reentrenar no se pinta un 0 que parezca "nadie en riesgo".
    assert "resumenAdmin.riesgoPendiente" in fuente
    assert "resumenAdmin.alumnosRiesgo > 0" in fuente


def test_c_el_bloque_ofrece_reintentar():
    fuente = _fuente("frontend/src/pages/admin/Dashboard.jsx")
    assert "from '../../components/AvisoCarga'" in fuente
    assert 'testid="aviso-fidelizacion"' in fuente
    assert "onReintentar={cargarFidelizacion}" in fuente, (
        "el Reintentar tiene que volver a pedir los vencimientos")
    assert "const cargarFidelizacion = () => vencimientosQ.refetch();" in fuente


def test_d_no_hay_admin_id_hardcodeado():
    fuente = _fuente("frontend/src/pages/admin/Dashboard.jsx")
    assert "admin_id" not in fuente
