"""BI / KPIs: guardas de fuente y pruebas PURAS de las definiciones únicas.

Fija lo que la auditoría del BI dejó conectado a las definiciones compartidas
(mismo patrón que `test_membresia_comercial_unit.py`):

  A. GUARDAS DE FUENTE (texto, sin BD):
     * los archivos del alcance no deciden mes/día con `AT TIME ZONE 'UTC'`;
     * el embudo prueba→plan y la cohorte usan `sql_membresia_comercial` (no
       `Plan.precio_clp > 0` a secas, que dejaba entrar un plan de prueba con
       precio simbólico);
     * el KPI diario usa `sql_clase_realizada`, `listar_cancelaciones` y cuenta
       sólo alumnos reales en los asistentes;
     * `/kpis/cohortes` toma el día de alta con el día CHILENO y el "hoy" de
       `hoy_santiago()` (no `now()` de Postgres);
     * `ml.py` y `segmentacion.py` usan `datetime.now(timezone.utc)` SOLO como
       timestamp de registro (no para decidir mes/día).

  B. PRUEBAS PURAS:
     * los días de inactividad se miden desde el DÍA CHILENO del alta;
     * "hace X días" del último contacto también;
     * `get_cohortes` manda el `hoy` de Chile como parámetro.

Sin BD ni red:

    cd backend && py -3.12 -m pytest tests/test_kpis_definiciones_unit.py -q --noconftest
"""
import inspect
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import kpis, kpis_populate  # noqa: E402
from app.services import churn_service  # noqa: E402
from app.services import metricas_service as metricas  # noqa: E402

FUENTES = {
    "kpis.py": BACKEND / "app/api/v1/kpis.py",
    "kpis_populate.py": BACKEND / "app/api/v1/kpis_populate.py",
    "churn_service.py": BACKEND / "app/services/churn_service.py",
    "ml.py": BACKEND / "app/api/v1/ml.py",
    "segmentacion.py": BACKEND / "app/api/v1/segmentacion.py",
}


def _fuente(nombre: str) -> str:
    return FUENTES[nombre].read_text(encoding="utf-8-sig")


def _sin_comentarios(texto: str) -> str:
    """Código sin comentarios de línea (los guards no deben dispararse con la prosa)."""
    return "\n".join(linea.split("  #")[0]
                     for linea in texto.splitlines()
                     if not linea.lstrip().startswith("#"))


def _cuerpo(nombre: str, atributo: str) -> str:
    """Código de UNA función (para no confundirla con el resto del archivo)."""
    return _sin_comentarios(inspect.getsource(getattr(nombre, atributo)))


# ── A. Guardas de fuente ─────────────────────────────────────────────────────

def test_los_archivos_del_alcance_no_deciden_mes_dia_en_utc():
    for nombre in FUENTES:
        fuente = _sin_comentarios(_fuente(nombre))
        assert "AT TIME ZONE 'UTC'" not in fuente, (
            f"{nombre}: el mes/día se decide en America/Santiago, nunca en UTC")
        assert "created_at::date" not in fuente, (
            f"{nombre}: `::date` usa la TZ de la sesión (UTC); el día de Chile "
            f"se obtiene con `sql_fecha_en_chile`/`dia_chile`/`fecha_chile`")
        assert "created_at.date()" not in fuente, (
            f"{nombre}: `.date()` de un timestamptz sale en UTC; usar `fecha_chile`")


def test_el_embudo_y_la_cohorte_usan_la_membresia_comercial():
    # La definición única de compra real vive en `listar_convertidos_prueba`;
    # el embudo y la cohorte la consumen (ya no duplican la consulta).
    cuerpo = _cuerpo(kpis_populate, "listar_convertidos_prueba")
    assert 'sql_membresia_comercial("u", "pl")' in cuerpo, (
        "la conversión tiene que usar la definición única de membresía pagada")
    assert "sql_membresia_vendida" in cuerpo
    assert "Plan.precio_clp > 0" not in cuerpo or "pl.precio_clp > 0" in cuerpo
    for nombre in ("calcular_embudo_conversion", "listar_cohorte_prueba"):
        assert "listar_convertidos_prueba(" in _cuerpo(kpis_populate, nombre), (
            f"{nombre}: debe usar la definición compartida de conversión real")


def test_el_kpi_diario_cuenta_solo_alumnos_reales():
    cuerpo = _cuerpo(kpis_populate, "populate_daily_kpis")
    for pieza in ("sql_clase_realizada(", "listar_cancelaciones(",
                  "contar_alumnos_nuevos(", "Usuario.es_prueba.is_(False)",
                  "Usuario.rol == RolUsuario.alumno"):
        assert pieza in cuerpo, f"populate_daily_kpis dejó de usar `{pieza}`"


def test_cohortes_toma_el_dia_de_alta_chileno():
    cuerpo = _cuerpo(kpis, "get_cohortes")
    assert 'sql_fecha_en_chile("u.created_at")' in cuerpo, (
        "la cohorte (mes y ventana de 30/60/90 días) se mide con el DÍA CHILENO del alta")
    assert "now()" not in cuerpo, (
        "`get_cohortes` no debe depender de `now()` de Postgres: usa `hoy_santiago()`")
    assert ":hoy" in cuerpo


def test_los_dias_de_inactividad_miden_desde_la_fecha_chile_del_alta():
    for modulo in (kpis_populate, churn_service):
        cuerpo = _cuerpo(modulo, "_dias_inactividad")
        assert "fecha_chile(created_at)" in cuerpo, (
            f"{modulo.__name__}::_dias_inactividad tiene que usar el día de Chile del alta")
        assert "created_at.date()" not in cuerpo


def test_bloques_horarios_no_cuenta_asistencias_de_cuentas_de_prueba():
    cuerpo = _cuerpo(kpis, "get_bloques_horarios")
    assert "COALESCE(ua.es_prueba, false) = false" in cuerpo, (
        "la asistencia por bloque horario tiene que excluir las cuentas es_prueba")
    assert "sql_cte_asistencias()" in cuerpo


def test_ml_y_segmentacion_usan_utc_solo_como_timestamp_de_registro():
    """`datetime.now(timezone.utc)` es el INSTANTE del entrenamiento (se muestra tal cual).

    No decide mes/día ni días de nada, así que se deja (decisión de la auditoría).
    """
    ml = _fuente("ml.py")
    lineas_ml = [ln for ln in ml.splitlines() if "datetime.now(timezone.utc)" in ln]
    assert len(lineas_ml) == 1
    assert "entrenado_en" in lineas_ml[0], (
        "en ml.py el timestamp UTC es sólo la marca de `entrenado_en`")

    seg = _fuente("segmentacion.py")
    lineas_seg = [ln for ln in seg.splitlines() if "datetime.now(timezone.utc)" in ln]
    assert len(lineas_seg) == 1
    assert lineas_seg[0].strip() == "modelo_fecha = datetime.now(timezone.utc)", (
        "`modelo_fecha` es el instante del reentrenamiento que se guarda en la tabla")
    # Ni `ml.py` ni `segmentacion.py` calculan el "hoy" de Chile: no lo necesitan.
    for fuente in (ml, seg):
        assert "hoy_santiago" not in fuente


def test_kpis_y_populate_usan_las_funciones_compartidas():
    kpis_src = _fuente("kpis.py")
    for pieza in ("alumnos_svc.resumen_alumnos_nuevos(",
                  "alumnos_svc.contar_por_origen(",
                  "listar_alumnos_activos(",
                  "ids_alumnos_activos(",
                  "listar_cancelaciones(",
                  "sql_clase_realizada("):
        assert pieza in kpis_src, f"kpis.py dejó de usar `{pieza}`"
    pop = _fuente("kpis_populate.py")
    for pieza in ("metricas.mrr(", "metricas.ingresos_netos(",
                  "metricas.ingresos_categoria(",
                  "metricas.ventas_bazar(", "metricas.ocupacion_promedio(",
                  "metricas.alumnos_vigentes(", "metricas.retencion_cohorte("):
        assert pieza in pop, f"kpis_populate.py dejó de usar `{pieza}`"


# ── B. Pruebas puras ────────────────────────────────────────────────────────

def test_dias_de_inactividad_usa_el_dia_chileno_del_alta(monkeypatch):
    """Alta 02:00 UTC del 13/12 = 23:00 del 12/12 en Chile: cuenta un día antes."""
    creado = datetime(2026, 12, 13, 2, 0, tzinfo=timezone.utc)
    hoy = date(2026, 12, 13)
    assert kpis_populate._dias_inactividad(hoy, None, creado) == 1

    monkeypatch.setattr(churn_service, "_ultima_asistencia",
                        lambda db, tenant_id, usuario_id: None)
    assert churn_service._dias_inactividad(
        db=object(), tenant_id=1, usuario_id=1, created_at=creado, hoy=hoy) == 1


def test_dias_de_inactividad_sin_fecha_no_inventa_dato():
    assert kpis_populate._dias_inactividad(date(2026, 12, 13), None, None) == 0


class _ConsultaFalsa:
    """Imita `db.query(...).filter(...).order_by(...).all()`."""

    def __init__(self, filas):
        self._filas = filas

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        return self._filas


class _SesionFalsa:
    def __init__(self, filas):
        self._filas = filas

    def query(self, *args, **kwargs):
        return _ConsultaFalsa(self._filas)


def test_ultimo_contacto_mide_hace_dias_en_dia_chileno(monkeypatch):
    """Envío 02:00 UTC del 12/12 = 23:00 del 11/12 en Chile: "hace 2 días", no 1."""
    fila = SimpleNamespace(
        alumno_id=7, tipo="inactividad",
        fecha_envio=datetime(2026, 12, 12, 2, 0, tzinfo=timezone.utc))
    monkeypatch.setattr(kpis, "hoy_santiago", lambda: date(2026, 12, 13))

    contacto = kpis._ultimo_contacto_por_alumno(
        _SesionFalsa([fila]), tenant_id=1, ids=[7])

    assert contacto[7]["fecha"] == "2026-12-11"
    assert contacto[7]["hace_dias"] == 2


class _SesionCohortes:
    """Sesión falsa que CAPTURA el SQL y los parámetros de `get_cohortes`."""

    def __init__(self):
        self.sql = None
        self.params = None

    def execute(self, sentencia, params=None):
        self.sql = str(sentencia)
        self.params = params
        return SimpleNamespace(fetchall=lambda: [])


def test_cohortes_manda_el_hoy_de_chile_como_parametro(monkeypatch):
    monkeypatch.setattr(kpis, "hoy_santiago", lambda: date(2026, 12, 13))
    db = _SesionCohortes()

    datos = kpis.get_cohortes(db=db, current_user={"tenant_id": 1})

    assert db.params["hoy"] == date(2026, 12, 13)
    assert db.params["tid"] == 1
    assert ":hoy" in db.sql
    assert "now()" not in db.sql
    assert "(u.created_at AT TIME ZONE 'America/Santiago')::date" in db.sql
    assert datos["hoy"] == "2026-12-13"
    assert datos["cohortes"] == []


def test_membresia_comercial_excluye_planes_de_prueba_por_nombre():
    """La definición 4 (espejo Python) es la que gobierna "compró plan"."""
    assert metricas.es_membresia_comercial(30000, False, "alumno", "Plan Mensual")
    assert not metricas.es_membresia_comercial(1500, False, "alumno", "Prueba")
    assert not metricas.es_membresia_comercial(50000, False, "alumno", "Plan Test 50K")
    assert not metricas.es_membresia_comercial(30000, True, "alumno", "Plan Mensual")

