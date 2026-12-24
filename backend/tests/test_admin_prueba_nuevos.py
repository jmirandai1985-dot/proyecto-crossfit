"""Tarjeta "Alumnos nuevos y en prueba" del dashboard admin móvil (<768px).

Tests AISLADOS (sin red, sin base de datos): lo que se puede fijar sin DB es la
REGLA, no la consulta.

  A. `dias_desde_inscripcion` — días de CHILE desde el alta (0 = hoy). Un alta de
     las 21:30 CLT es "hoy" aunque en UTC ya sea mañana; sin fecha -> 0.
  B. `estado_prueba` — 🟡 sin clase / 🔵 ya asistió sin plan / convertido (contrató).
  C. El envío MANUAL no interfiere con las alertas AUTOMÁTICAS: tipos propios
     (`*_manual`), disjuntos de los del scheduler, y la fila la reclama el endpoint
     (`registrar=False` en el envío) para que no haya dos filas por correo.
  D. La sección `Alumnos nuevos de este mes` reutiliza la MISMA definición del KPI
     del panel (`_inicio_fin_mes` de reportes), no una copia.
  E. La asistencia se mide con `reservas.asistio` dentro de la ventana de la prueba
     (reservar NO es asistir) y el banner "prueba HOY" del escritorio queda intacto.
  F. Las 3 plantillas nuevas salen con los datos REALES (nombre, días, código) y con
     el encabezado de marca.

Correr (aislado):
    cd backend && py -3.12 -m pytest tests/test_admin_prueba_nuevos.py -q --noconftest
"""
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

try:
    from app.api.v1.admin import (          # noqa: E402
        TIPOS_PRUEBA_MANUAL, dias_desde_inscripcion, envio_fue_hoy, estado_prueba,
    )
    from app.services.email_service import (   # noqa: E402
        render_email_aviso_retiro, render_email_clase_prueba,
        render_email_contratar_plan,
    )
    from app.utils.santiago import SANTIAGO, hoy_santiago   # noqa: E402
except Exception as exc:   # pragma: no cover - entorno sin dependencias del backend
    pytest.skip(f"no se pudo importar el router de admin: {exc}",
                allow_module_level=True)

RAIZ = Path(__file__).resolve().parents[2]


def _fuente(relativa: str) -> str:
    return (RAIZ / relativa).read_text(encoding="utf-8")


def _bloque(fuente: str, desde: str, hasta: str) -> str:
    """El texto entre dos marcas (para mirar UNA función dentro de un archivo).

    Si la marca final no existe (la función es la ÚLTIMA del archivo), devuelve
    hasta el final: el test no depende de que haya otra función después.
    """
    inicio = fuente.index(desde)
    final = fuente.find(hasta, inicio)
    return fuente[inicio:] if final == -1 else fuente[inicio:final]


# ── A. Días desde la inscripción (días de CHILE) ─────────────────────────────

def test_a1_alta_de_hoy_es_cero_dias():
    hoy = hoy_santiago()
    instante = datetime.combine(hoy, datetime.min.time(), tzinfo=SANTIAGO)
    assert dias_desde_inscripcion(instante, hoy) == 0


def test_a2_cuenta_dias_de_calendario_chileno():
    hoy = hoy_santiago()
    ayer = hoy - timedelta(days=1)
    instante = datetime.combine(ayer, datetime.min.time(), tzinfo=SANTIAGO)
    assert dias_desde_inscripcion(instante, hoy) == 1
    hace_cinco = datetime.combine(hoy - timedelta(days=5), datetime.min.time(),
                                  tzinfo=SANTIAGO)
    assert dias_desde_inscripcion(hace_cinco, hoy) == 5


def test_a3_un_alta_de_noche_cuenta_por_el_dia_chileno():
    # 01:00 UTC del 10 = 21:00 CLT del 9: para el box, el alumno se inscribió el 9.
    instante = datetime(2026, 8, 10, 1, 0, tzinfo=timezone.utc)
    assert dias_desde_inscripcion(instante, date(2026, 8, 10)) == 1
    assert dias_desde_inscripcion(instante, date(2026, 8, 9)) == 0


def test_a4_sin_fecha_o_fecha_futura_no_inventa_dias():
    assert dias_desde_inscripcion(None) == 0
    futuro = datetime.combine(hoy_santiago() + timedelta(days=3),
                              datetime.min.time(), tzinfo=SANTIAGO)
    assert dias_desde_inscripcion(futuro) == 0


def test_a5_un_instante_sin_zona_se_asume_utc():
    # Lo que devuelve Postgres para una columna tz-aware leída sin zona.
    naive = datetime(2026, 8, 10, 1, 0)
    assert dias_desde_inscripcion(naive, date(2026, 8, 10)) == 1


# ── B. Clasificación del estado ──────────────────────────────────────────────

def test_b1_sin_asistencia_y_sin_plan_es_sin_clase():
    assert estado_prueba(asistio_prueba=False, tiene_plan_vigente=False) == "sin_clase"


def test_b2_asistio_y_sigue_sin_plan_es_sin_plan():
    assert estado_prueba(asistio_prueba=True, tiene_plan_vigente=False) == "sin_plan"


def test_b3_el_plan_vigente_manda_sobre_la_asistencia():
    assert estado_prueba(True, True) == "convertido"
    assert estado_prueba(False, True) == "convertido"

# ── C. El envío MANUAL no toca la dedupe de las alertas automáticas ──────────

def _tipos_reclamados_por_el_scheduler() -> set:
    """Tipos con los que el scheduler RECLAMA su envío diario (literales del servicio)."""
    import re
    fuente = _fuente("backend/app/services/alertas_email_service.py")
    return set(re.findall(r'_(?:reclamar_envio|ya_enviado)\([^)]*?"([a-z_]+)"', fuente))


def _tipos_registrados_en_email_service() -> set:
    """Todos los `tipo="..."` que ya existían en email_service (alertas y transaccionales)."""
    import re
    fuente = _fuente("backend/app/services/email_service.py")
    return set(re.findall(r'tipo="([a-z_]+)"', fuente))


def test_c1_los_tipos_manuales_son_propios_y_no_pisan_ninguna_alerta():
    manuales = set(TIPOS_PRUEBA_MANUAL.values())
    assert len(manuales) == 2
    assert all(t.endswith("_manual") for t in manuales)

    automaticos = _tipos_reclamados_por_el_scheduler()
    # Guardia del propio test: si el regex deja de encontrar los tipos del scheduler,
    # la comparación de abajo sería vacía y no probaría nada.
    assert len(automaticos) >= 4, f"no se leyeron los tipos automáticos: {automaticos}"

    assert not (manuales & automaticos)
    # Y tampoco reusa ningún `tipo` que ya existía en email_service (los `*_manual`
    # que agrega este bloque son los propios).
    preexistentes = {t for t in _tipos_registrados_en_email_service()
                     if not t.endswith("_manual")}
    assert not (manuales & preexistentes)


def test_c2_el_endpoint_reclama_la_fila_y_no_deja_que_email_service_la_escriba():
    fuente = _fuente("backend/app/api/v1/admin.py")
    enviar = _bloque(fuente, "def enviar_invitacion_prueba", "\n@router.")
    # La fila de notificaciones_enviadas la reclama el ENDPOINT (atómico, 1 por día
    # y por alumno+tipo) y el correo va con registrar=False: UNA fila por envío.
    assert "reclamar_envio_manual(db, alumno.id, tipo, tenant_id=tenant_id)" in enviar
    assert enviar.count("registrar=False") == 2
    # Si ya se mandó hoy, se devuelve la hora del envío (no un error).
    assert "ya_enviado" in enviar
    # El estado lo decide el backend: el cliente no elige la plantilla.
    assert "TIPOS_PRUEBA_MANUAL[estado]" in enviar


def test_c4_un_envio_fallido_se_puede_reintentar_el_mismo_dia():
    fuente = _fuente("backend/app/services/alertas_email_service.py")
    helper = _bloque(fuente, "def reclamar_envio_manual", "\n\ndef ")
    # El INSERT atómico primero (1 por día) y, si ya había fila, sólo se reabre la
    # que quedó FALLIDA: una fila `enviado` de hoy NO se reenvía.
    assert "_reclamar_envio(db, alumno_id, tipo, tenant_id=tenant_id)" in helper
    assert "estado = 'fallido'" in helper
    assert "SET estado = 'enviado'" in helper
    assert "WHERE alumno_id = :alumno_id" in helper
    assert "AND dia_chile = :dia" in helper


def test_c3_los_senders_nuevos_usan_su_tipo_manual_y_aceptan_registrar():
    fuente = _fuente("backend/app/services/email_service.py")
    for fn, tipo in (("send_clase_prueba", "prueba_clase_manual"),
                     ("send_contratar_plan", "prueba_plan_manual"),
                     ("send_aviso_retiro", "pedido_recordatorio_manual")):
        cuerpo = _bloque(fuente, f"def {fn}(", "\n\ndef ")
        assert f'tipo="{tipo}"' in cuerpo
        # Sin default: el envío manual SIEMPRE decide quién registra (el endpoint).
        assert "registrar: bool)" in cuerpo
        assert "registrar=registrar" in cuerpo


# ── D. "Alumnos nuevos de este mes" comparte la definición del KPI del panel ──

def test_d1_el_listado_usa_los_bordes_de_mes_de_reportes():
    fuente = _fuente("backend/app/api/v1/admin.py")
    assert "from app.api.v1.reportes import _inicio_fin_mes" in fuente
    endpoint = _bloque(fuente, "def get_alumnos_nuevos", "\n@router.")
    assert "_inicio_fin_mes()" in endpoint
    # El endpoint delega el conteo y la lista en la definición compartida de
    # Nuevos (creado en el mes, no migrado, pago real o plan Prueba).
    assert "resumen_alumnos_nuevos(" in endpoint
    assert "listar_alumnos_nuevos(" in endpoint
    assert "migrados" in endpoint


def test_d2_el_kpi_del_panel_cuenta_lo_mismo():
    reportes = _fuente("backend/app/api/v1/reportes.py")
    assert "nuevosAlumnosMes" in reportes
    # El conteo ya NO se reescribe en Reportes; usa la definición compartida de
    # "alumno nuevo" (resumen con nuevos/migrados).
    assert "alumnos_nuevos_svc.resumen_alumnos_nuevos(" in reportes
    assert "SELECT COUNT(*) FROM usuarios" not in reportes
    assert "u.created_at >= :inicio" not in reportes


# ── E. La asistencia de la prueba (y el banner del escritorio intacto) ────────

def test_e1_asistir_es_reservas_asistio_dentro_del_periodo_de_la_prueba():
    fuente = _fuente("backend/app/api/v1/admin.py")
    helper = _bloque(fuente, "def _alumnos_con_asistencia_de_prueba",
                     "\ndef _alumnos_con_plan_vigente")
    assert "Reserva.asistio.is_(True)" in helper     # reservar NO es asistir
    assert "fecha_clase >= inicio" in helper         # dentro de la ventana de la prueba
    # Una sola consulta con IN para toda la página (no N+1).
    assert "Reserva.alumno_id.in_(alumno_ids)" in helper


def test_e2_el_banner_de_prueba_hoy_del_escritorio_no_cambio():
    fuente = _fuente("backend/app/api/v1/admin.py")
    banner = _bloque(fuente, "def get_alumnos_prueba_hoy", "def dias_desde_inscripcion")
    # Sigue siendo "los de HOY" (created_at >= inicio del día chileno) y sin filtros
    # nuevos: la regla de oro es que ≥768px queda igual que hoy.
    assert "Usuario.created_at >= inicio_hoy" in banner
    assert "da_acceso_hoy" not in banner
    assert "plan_comercial" not in banner


# ── F. Las plantillas nuevas salen con los datos REALES ──────────────────────

def test_f1_clase_prueba_lleva_el_nombre_los_dias_y_la_marca():
    asunto, html = render_email_clase_prueba("Camila Soto", 3)
    assert "Camila Soto" in html
    assert "3 d" in html                    # "hace 3 días"
    assert "URBAN TRAINING BOX" in html     # encabezado de marca (_template)
    assert asunto


def test_f2_clase_prueba_el_mismo_dia_no_dice_hace_cero_dias():
    _, html = render_email_clase_prueba("Camila Soto", 0)
    assert "hoy mismo" in html
    assert "hace 0" not in html


def test_f3_contratar_plan_invita_a_elegir_plan():
    asunto, html = render_email_contratar_plan("Camila Soto")
    assert "Camila Soto" in html
    assert "/alumno/solicitar-plan" in html   # CTA al flujo de contratación
    assert asunto


def test_f4_aviso_retiro_lleva_producto_cantidad_y_codigo():
    asunto, html = render_email_aviso_retiro("Camila Soto", "Botella", 2, "UB-7K3M")
    assert "Camila Soto" in html
    assert "Botella" in html
    assert "x2" in html
    assert "UB-7K3M" in html
    assert "UB-7K3M" in asunto or "pedido" in asunto


def test_e3_los_convertidos_no_entran_en_el_listado():
    fuente = _fuente("backend/app/api/v1/admin.py")
    endpoint = _bloque(fuente, "def get_alumnos_en_prueba", "\n@router.")
    assert 'if alumno["estado"] != "convertido"' in endpoint
    assert '"sin_clase": sum(1 for a in listados' in endpoint


# ── G. La pantalla está cableada a los endpoints REALES ─────────────────────

def test_g1_la_tarjeta_y_la_pantalla_usan_los_endpoints_nuevos():
    # El fetch vive en el hook COMPARTIDO: lo usan el Inicio móvil (<768px) y la
    # ruta de escritorio /admin/alumnos-prueba (misma implementación, sin copias).
    hook = _fuente("frontend/src/hooks/useAlumnosPrueba.js")
    assert "api.get('/api/v1/admin/alumnos-prueba')" in hook
    assert "api.get('/api/v1/admin/alumnos-nuevos')" in hook

    panel = _fuente("frontend/src/components/PanelAlumnosPrueba.jsx")
    assert "/invitacion/preview`)" in panel      # vista previa (GET, sin efectos)
    assert "/invitacion`)" in panel              # envío (POST)
    # Las dos secciones de la pantalla completa.
    assert ">En prueba<" in panel
    # Parte A.1a: el título dice el mes exacto ("Alumnos nuevos de este mes").
    assert ">Alumnos nuevos de este mes<" in panel
    # Parte A.1b: cada alta muestra si convirtió a plan pagado o no.
    assert "a.convertido" in panel
    assert "Convertido" in panel and "Sin plan" in panel


def test_g2_la_fila_muestra_el_envio_manual_y_lleva_a_la_ficha():
    panel = _fuente("frontend/src/components/PanelAlumnosPrueba.jsx")
    assert "Correo enviado " in panel and "textoHace(a.ultimo_envio)" in panel
    # Tocar un nombre abre la FICHA del alumno en Alumnos (deep-link `?alumno_id=`),
    # la misma que el buscador; la pantalla aparte del historial ya no existe.
    assert "/admin/alumnos?alumno_id=${alumnoId}" in panel
    # La vista previa se muestra en un iframe sandbox (no editable, sin scripts).
    assert 'sandbox="" srcDoc={correo.preview.html}' in panel


def test_g3_la_tarjeta_suma_la_quinta_kpi_sin_tocar_las_cuatro_de_antes():
    # NOMBRE HISTÓRICO: f62def4 ("alinear inicio admin con Hoy, Negocio, Alumnos,
    # Conversión y Ocupación") reemplazó la fila de 5 KPIs por SECCIONES y el commit
    # del ORDEN NUEVO (celular primero) dejó seis bloques: Requiere atención, Hoy,
    # Plata del mes, Alumnos (con "Conversión prueba→plan" DENTRO), Operación del mes
    # y Alumnos de prueba. El embudo de prueba vive en el bloque Alumnos.
    fuente = _fuente("frontend/src/pages/admin/InicioMobileAdmin.jsx")
    for seccion in ('data-testid="admin-alumnos-mock"',
                    'data-testid="admin-ocupacion-mock"'):
        assert seccion in fuente
    assert 'label="Nuevos del mes"' in fuente
    assert 'label="Conversión prueba' in fuente          # "Conversión prueba→plan"
    # La cifra de conversión quedó DENTRO del bloque Alumnos (ya no hay sección aparte).
    inicio = fuente.index('data-testid="admin-alumnos-mock"')
    bloque_alumnos = fuente[inicio:fuente.index("</section>", inicio)]
    assert 'label="Conversión prueba' in bloque_alumnos
    # La capa móvil reusa el panel compartido (no duplica markup ni fetch).
    assert "<PanelAlumnosPrueba" in fuente
    assert "useAlumnosPrueba()" in fuente
    # Las tarjetas que el rediseño conservó siguen declaradas tal cual. "Alumnos
    # activos" volvió a ser TARJETA: el subtítulo `admin-activos` se retiró porque
    # repetía las cifras de las dos tarjetas del mismo bloque.
    assert 'label="Ingresos del día (bruto)"' in fuente
    assert 'label="Alumnos activos"' in fuente


def test_g4_el_dashboard_abre_la_pantalla_y_la_ruta_existe():
    # La tarjeta "Alumnos nuevos de este mes" del Dashboard se borró (repetía "Nuevos
    # del mes"): la ruta `/admin/alumnos-prueba` sigue viva y la abre Reportes.
    dashboard = _fuente("frontend/src/pages/admin/Dashboard.jsx")
    assert "setDesgloseNuevos(true)" in dashboard
    reportes = _fuente("frontend/src/pages/admin/Reportes.jsx")
    assert "navigate('/admin/alumnos-prueba')" in reportes

    app = _fuente("frontend/src/App.jsx")
    assert "pages/admin/AlumnosPrueba" in app
    assert 'path="alumnos-prueba"' in app

    pagina = _fuente("frontend/src/pages/admin/AlumnosPrueba.jsx")
    assert "<PanelAlumnosPrueba" in pagina and "embebido" in pagina


# ── H. El "último envío" del correo manual (día de CHILE) ────────────────────

def test_h1_el_envio_de_hoy_se_mide_en_el_dia_chileno():
    # 01:00 UTC del 10 = 21:00 CLT del 9: para el box el correo salió el día 9.
    instante = datetime(2026, 8, 10, 1, 0, tzinfo=timezone.utc)
    assert envio_fue_hoy(instante, date(2026, 8, 9)) is True
    assert envio_fue_hoy(instante, date(2026, 8, 10)) is False


def test_h2_acepta_el_texto_iso_que_devuelve_la_lista():
    # `_ultimos_envios_manuales` devuelve `fecha.isoformat()` (texto).
    assert envio_fue_hoy("2026-08-09T21:00:00+00:00", date(2026, 8, 9)) is True
    # Un instante SIN zona se asume UTC: es lo que devuelve Postgres para una
    # columna tz-aware leída sin zona (mismo criterio que `fecha_chile`).
    assert envio_fue_hoy("2026-08-10T01:00:00", date(2026, 8, 9)) is True


def test_h3_sin_dato_o_dato_ilegible_no_bloquea_el_boton():
    assert envio_fue_hoy(None) is False
    assert envio_fue_hoy("") is False
    assert envio_fue_hoy("no-es-fecha") is False
    assert envio_fue_hoy(12345) is False


def test_h4_el_preview_dice_si_el_correo_ya_salio_hoy():
    fuente = _fuente("backend/app/api/v1/admin.py")
    preview = _bloque(fuente, "def preview_invitacion_prueba", "\n@router.")
    assert '"ultimo_envio": ultimo' in preview
    assert '"enviado_hoy": envio_fue_hoy(ultimo)' in preview


def test_h5_el_modal_muestra_el_ultimo_envio_y_no_se_tapa():
    panel = _fuente("frontend/src/components/PanelAlumnosPrueba.jsx")
    # La hoja se abre DESDE una pantalla completa (`.screen`, z-index 50): sin
    # `.sobre` la hoja (41) quedaba detrás y "no pasaba nada" aunque el GET
    # respondiera 200 (el bug que ya se había arreglado en el aviso del Bazar).
    assert 'className="scrim sobre"' in panel
    assert 'className="sheet sobre"' in panel
    # El último envío se ve ANTES de confirmar; si ya salió hoy no se reenvía.
    assert "ultimo_envio" in panel and "enviado_hoy" in panel
    assert "Ya enviado hoy" in panel
    assert "Enviar de nuevo" in panel


# ── I. Permisos: el coach puede ver e invitar alumnos de prueba ───────────────

def test_i_el_coach_puede_ver_e_invitar_alumnos_de_prueba():
    """El flujo \"alumnos de prueba\" (ver + invitar por correo) acepta coach además
    de admin: `get_current_coach` admite `coach`/`admin`/`administrador`. El resto
    del panel admin sigue cerrado a `get_current_admin` (sólo administrador)."""
    fuente = _fuente("backend/app/api/v1/admin.py")

    flujo_prueba = ("get_alumnos_prueba_hoy", "get_alumnos_en_prueba",
                    "get_alumnos_nuevos", "preview_invitacion_prueba",
                    "enviar_invitacion_prueba")
    for nombre in flujo_prueba:
        cuerpo = _bloque(fuente, f"def {nombre}", "\n@router.")
        assert "get_current_coach" in cuerpo, nombre
        assert "get_current_admin" not in cuerpo, nombre

    # Los endpoints del admin que NO son del flujo de prueba siguen sólo-admin.
    for nombre in ("resumen_pendientes", "get_alumnos_convertidos"):
        cuerpo = _bloque(fuente, f"def {nombre}", "\n@router.")
        assert "get_current_admin" in cuerpo, nombre
        assert "get_current_coach" not in cuerpo, nombre

