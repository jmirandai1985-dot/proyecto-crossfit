"""
Paridad móvil/escritorio de los KPIs de alumnos — guard de fuente (test AISLADO:
sin red, sin base de datos).

QUÉ FIJA Y POR QUÉ (actualizado tras el reorden del dashboard, que unificó las dos
pantallas en el mismo orden y borró el subtítulo `admin-activos` del móvil, que
repetía dos tarjetas que ya estaban en el mismo bloque):

  * En el panel de ESCRITORIO (`Dashboard.jsx`) el bloque "Alumnos" tiene las tres
    tarjetas del embudo: "Alumnos activos" (su panel lleva al padrón filtrado
    `/admin/alumnos?estado=activo`), "Nuevos del mes" (abre el desglose de
    `/kpis/desglose/alumnos`) y "Conversión prueba→plan" (abre los convertidos).
    La ruta `/admin/alumnos-prueba` sigue viva y se entra desde Reportes.
  * En la capa MÓVIL (`InicioMobileAdmin.jsx`) el número de activos abre su panel,
    cuyo "Ver todo" navega a `?estado=activo`; y "Nuevos del mes" abre la hoja
    inferior con el MISMO desglose que el escritorio, sin navegar al padrón.
  * Las dos cifras son tarjetas KPI tocables (botones) y HERMANAS: un `<button>`
    dentro de otro no es HTML válido y el lector de pantalla anuncia mal qué se
    puede tocar.
  * Cada tarjeta tocable lleva su `aria-label` (el KPI lo arma con su label): el
    texto visible arranca con un número ("12"), así que sin etiqueta el nombre
    accesible no diría qué hace.
  * El caso de ERROR no pinta un 0 falso: la tarjeta de activos recibe el motivo de
    `resumenAdmin` y la de nuevos el de su propia consulta, y el componente `Kpi`
    muestra `s/d` + el motivo (y `n/d` cuando no hay valor).
  * Las filas de "Requiere atención" y las cifras de "Asistencia y ocupación" dejan
    objetivos táctiles de 44 px en el celular.

Correr (aislado):
    cd backend && py -3.12 -m pytest tests/test_dashboard_movil_kpis_paridad_front.py -q --noconftest
"""
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]          # .../proyecto-crossfit

DASHBOARD = "frontend/src/pages/admin/Dashboard.jsx"
MOVIL = "frontend/src/pages/admin/InicioMobileAdmin.jsx"
CSS = "frontend/src/pages/admin/inicioMobileAdmin.css"


def _fuente(relativa: str) -> str:
    return (RAIZ / relativa).read_text(encoding="utf-8")


def _bloque_alumnos(movil: str) -> str:
    """La sección `admin-alumnos-mock` completa (hasta su `</section>`)."""
    inicio = movil.index('data-testid="admin-alumnos-mock"')
    return movil[inicio:movil.index("</section>", inicio)]


# ── A. El contrato del escritorio (lo que la capa móvil tiene que copiar) ─────

def test_a1_el_escritorio_lleva_a_las_vistas_filtradas_y_al_desglose():
    dashboard = _fuente(DASHBOARD)
    assert "navigate('/admin/alumnos?estado=activo')" in dashboard
    assert "setDesgloseNuevos(true)" in dashboard
    # La pantalla de alumnos nuevos y en prueba sigue alcanzable (Reportes la abre).
    reportes = _fuente("frontend/src/pages/admin/Reportes.jsx")
    assert "navigate('/admin/alumnos-prueba')" in reportes


def test_a2_los_dos_numeros_del_movil_abren_su_detalle():
    bloque = _bloque_alumnos(_fuente(MOVIL))
    assert "onVerTodo={() => navigate('/admin/alumnos?estado=activo')}" in bloque, (
        "el panel de alumnos activos del móvil no lleva al padrón filtrado")
    assert "setMostrarNuevosMes(true)" in bloque, (
        "la tarjeta 'Nuevos del mes' del móvil debe abrir el detalle de Nuevos")
    assert "navigate('/admin/alumnos?alta=mes_sin_migracion')" not in bloque, (
        "Nuevos del mes ya no navega al padrón: abre la hoja inferior")


def test_a3_las_dos_cifras_son_tarjetas_tocables_no_anidadas():
    movil = _fuente(MOVIL)
    bloque = _bloque_alumnos(movil)
    for etiqueta in ('label="Alumnos activos"', 'label="Nuevos del mes"'):
        pos = bloque.index(etiqueta)
        ventana = bloque[pos:pos + 900]
        assert "onClick=" in ventana, f"{etiqueta} tiene que ser tocable"
    # El Kpi se pinta como <button> (o <div> si no es tocable): con onClick es botón.
    assert "const Etiqueta = onClick ? 'button' : 'div';" in movil
    assert "{...(onClick ? { type: 'button', 'aria-label': label } : {})}" in movil
    # Ningún botón dentro de otro botón en las tarjetas de Alumnos.
    for boton in re.findall(r"<button\b.*?</button>", bloque, flags=re.S):
        assert "<button" not in boton[1:], "hay un <button> anidado dentro de otro"


def test_a4_cada_tarjeta_tocable_tiene_etiqueta_accesible_y_el_testid_sigue():
    movil = _fuente(MOVIL)
    # El nombre accesible sale del label de la tarjeta (no de un texto suelto).
    assert "'aria-label': label" in movil
    # El testid del bloque Alumnos NO se mueve.
    assert 'data-testid="admin-alumnos-mock"' in movil


def test_a5_el_error_se_muestra_y_no_se_inventa_un_cero():
    movil = _fuente(MOVIL)
    bloque = _bloque_alumnos(movil)
    assert "error={resumenAdmin.errores.diario}" in bloque, (
        "la tarjeta de alumnos activos recibe el motivo de /admin/alumnos-activos")
    assert "error={desgloseNuevosMesQ.error ? 'No se pudo cargar' : ''}" in bloque, (
        "la tarjeta de Nuevos del mes imprime el error de su propia consulta")
    # El componente Kpi: con error dice 's/d' + motivo; sin valor, 'n/d' (nunca 0).
    assert "{error ? 's/d' : cargando ? '·' :" in movil
    assert "(valor ?? 'n/d')" in movil
    assert '<span className="kpi-error">{error}</span>' in movil


def test_a6_los_objetivos_tactiles_nuevos_miden_44px():
    css = _fuente(CSS)
    fila = css.split(".ub-admin .atencion-fila {", 1)[1].split("}", 1)[0]
    assert "min-height: 44px" in fila, "las filas de Requiere atención se tocan con el dedo"
    cifra = css.split(".ub-admin .doble-cifra {", 1)[1].split("}", 1)[0]
    assert "min-height: 84px" in cifra, "cada cifra de Asistencia y ocupación es un objetivo grande"
    assert ".ub-admin .doble-grid {" in css
