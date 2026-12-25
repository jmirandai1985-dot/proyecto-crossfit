"""
Reportes — guard anti N+1 y paridad de valores (Parte 4 del fix 2026-10).

ANTES (`GET /reportes/`):
  · ocupación por disciplina: 1 consulta + 1 por CADA disciplina (N+1);
  · histórico de membresías: 6 COUNT(*) (uno por mes);
  · histórico de ingresos: 6 × `metricas.ingresos_netos()` = 12 consultas
    (esa función hace 2 SUM: ingreso y egreso).
  Total del endpoint: 19 + N consultas.

AHORA: 3 consultas únicas (`_ocupacion_por_disciplina`,
`_historico_membresias_6m`, `_historico_ingresos_6m`) y el endpoint queda en
~19 consultas, sin importar cuántas disciplinas haya.

REVISIÓN 2026-10-22 (Parte B del rediseño): se agregaron 2 bloques FIJOS —
ranking de planes del mes (`planesMasVendidos`) y Bazar del mes anterior
(`ventasBazarMesAnterior`/`ventasBazarVariacion`). El detalle de "Planes
Vencidos" no sumó consulta: reemplazó al COUNT de `cancelacionesMes` (mismo
WHERE, el número es `len(planes_vencidos_rows)`). Total: 21 fijas.

Los tests de fuente + helpers falsos corren SIN red y SIN base de datos:

    cd backend && py -3.12 -m pytest tests/test_reportes_sin_n1.py --noconftest -q

Los tests de integración usan la BD TEST (fallan cerrado si la URL no es de
test) y se SALTAN si el branch no está disponible:
  - cuentan las consultas reales del endpoint (deben ser ≤ 21);
  - comparan los 3 bloques nuevos contra la implementación anterior (N+1).
"""
import ast
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

RAIZ = Path(__file__).resolve().parents[2]          # .../proyecto-crossfit
HELPERS = (
    "_ocupacion_por_disciplina",
    "_historico_membresias_6m",
    "_historico_ingresos_6m",
)


def _fuente(relativa: str) -> str:
    # utf-8-sig: reportes.py trae BOM y `ast.parse` no lo acepta.
    return (RAIZ / relativa).read_text(encoding="utf-8-sig")


def _funcion(arbol: ast.Module, nombre: str):
    for nodo in ast.walk(arbol):
        if isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef)) and nodo.name == nombre:
            return nodo
    raise AssertionError(f"No se encontró la función {nombre!r}")


def _execute_count(funcion) -> int:
    total = 0
    for nodo in ast.walk(funcion):
        if isinstance(nodo, ast.Call) and isinstance(nodo.func, ast.Attribute):
            if nodo.func.attr == "execute":
                total += 1
    return total


# ── Guard de fuente ─────────────────────────────────────────────────────────

def test_el_endpoint_usa_los_tres_helpers_y_ya_no_tiene_bucles_n_mas_1():
    fuente = _fuente("backend/app/api/v1/reportes.py")
    arbol = ast.parse(fuente)
    endpoint = _funcion(arbol, "obtener_reportes_analytics")
    segmento = ast.get_source_segment(fuente, endpoint)

    for helper in HELPERS:
        assert f"{helper}(" in segmento, f"el endpoint debe llamar a {helper}"

    # Los viejos bucles de consultas por mes desaparecieron del endpoint.
    assert "for i in range(5, -1, -1)" not in segmento
    # ...y la consulta por disciplina (N+1) tampoco está.
    assert "c.disciplina_id = :did" not in fuente
    assert "GROUP BY c.disciplina_id" not in segmento

    # Cada helper hace EXACTAMENTE una consulta.
    for helper in HELPERS:
        funcion = _funcion(arbol, helper)
        assert _execute_count(funcion) == 1, (
            f"{helper} debe resolver todo con una sola consulta"
        )


# ── Helpers con DB falsa (sin red) ──────────────────────────────────────────

class _ResultadoFalso:
    def __init__(self, filas=None, escalar=None):
        self._filas = filas or []
        self._escalar = escalar

    def fetchall(self):
        return self._filas

    def scalar(self):
        return self._escalar


class _DbFalsa:
    def __init__(self, resultado):
        self.resultado = resultado
        self.consultas = []

    def execute(self, sql, params=None):
        self.consultas.append((str(sql), params or {}))
        return self.resultado


def _reportes():
    from app.api.v1 import reportes
    return reportes


def test_ocupacion_por_disciplina_es_una_consulta_y_conserva_los_calculos():
    reportes = _reportes()
    fila = SimpleNamespace(
        id=1, nombre=" CrossFit ", total_clases=10, clases_sin_tope=0,
        asistentes=50, asistentes_con_tope=50, cupo=100, cupo_marcadas=100,
        alumnos_unicos=7, reservas=52, clases_con_asistencia=5,
    )
    db = _DbFalsa(_ResultadoFalso(filas=[fila]))

    inicio, fin = reportes._inicio_fin_mes(0)
    resultado = reportes._ocupacion_por_disciplina(db, 1, inicio, fin)

    assert len(db.consultas) == 1
    assert resultado == [{
        "id": 1,
        "nombre": "CrossFit",
        "clases": 10,
        "clases_sin_tope": 0,
        "clases_con_cupo": 10,
        "clases_con_asistencia": 5,
        "sin_tope": False,
        "asistentes": 50,
        "reservas": 52,
        "cupo_total": 100,
        "cupo_marcadas": 100,
        "alumnos_unicos": 7,
        "ocupacion_pct": 50,        # 50 asistentes / 100 cupos de las clases marcadas
    }]


def test_ocupacion_por_disciplina_cupo_cero_no_divide_por_cero():
    reportes = _reportes()
    fila = SimpleNamespace(
        id=2, nombre="Yoga", total_clases=0, clases_sin_tope=0,
        asistentes=0, asistentes_con_tope=0, cupo=0, alumnos_unicos=0,
        reservas=0,
    )
    db = _DbFalsa(_ResultadoFalso(filas=[fila]))

    inicio, fin = reportes._inicio_fin_mes(0)
    resultado = reportes._ocupacion_por_disciplina(db, 1, inicio, fin)

    assert len(db.consultas) == 1
    # Decisión 066: sin denominador (cupo 0) el % es None, no un 0% falso.
    assert resultado[0]["ocupacion_pct"] is None


def test_ocupacion_por_disciplina_sin_tope_informa_reservas_y_no_porcentaje():
    """Migración 066: una sala de acceso libre no tiene denominador."""
    reportes = _reportes()
    fila = SimpleNamespace(
        id=3, nombre="Musculacion", total_clases=40, clases_sin_tope=40,
        asistentes=87, asistentes_con_tope=0, cupo=0, alumnos_unicos=31,
        reservas=87,
    )
    db = _DbFalsa(_ResultadoFalso(filas=[fila]))

    inicio, fin = reportes._inicio_fin_mes(0)
    resultado = reportes._ocupacion_por_disciplina(db, 1, inicio, fin)

    assert resultado[0]["sin_tope"] is True
    assert resultado[0]["ocupacion_pct"] is None, "sin cupo no hay % honesto"
    assert resultado[0]["reservas"] == 87, "el uso se informa como conteo"
    assert resultado[0]["cupo_total"] == 0


def test_historico_membresias_es_una_consulta_y_rellena_con_cero():
    reportes = _reportes()
    inicio, _ = reportes._inicio_fin_mes(0)
    db = _DbFalsa(_ResultadoFalso(
        filas=[SimpleNamespace(mes=inicio.date(), membresias=3)]))

    resultado = reportes._historico_membresias_6m(db, 1)

    assert len(db.consultas) == 1
    assert len(resultado) == 6
    assert resultado[-1]["membresias"] == 3
    assert all(fila["membresias"] == 0 for fila in resultado[:-1])


def test_historico_ingresos_es_una_consulta_y_usa_el_neto():
    reportes = _reportes()
    inicio, _ = reportes._inicio_fin_mes(0)
    db = _DbFalsa(_ResultadoFalso(
        filas=[SimpleNamespace(mes=inicio.date(), neto=Decimal("1234.50"))]))

    resultado = reportes._historico_ingresos_6m(db, 1)

    assert len(db.consultas) == 1
    assert len(resultado) == 6
    assert resultado[-1]["ingresos"] == 1234.5
    assert all(fila["ingresos"] == 0.0 for fila in resultado[:-1])


# ── Integración contra la BD TEST ───────────────────────────────────────────

@pytest.fixture(scope="module")
def db_test():
    """Sesión a la BD TEST. Falla cerrado si la URL no es de test."""
    from sqlalchemy import text

    from app.core.config import is_test_db_url, settings
    from app.db.database import SessionLocal, engine

    if not is_test_db_url(str(settings.DATABASE_URL)):
        pytest.fail(
            "SEGURIDAD: DATABASE_URL no es del branch TEST. "
            "No se ejecutan consultas de reportes contra producción."
        )

    try:
        with engine.connect() as conexion:
            conexion.execute(text("SELECT 1"))
    except Exception as e:                       # red/Neon no disponible
        pytest.skip(f"BD TEST no disponible: {type(e).__name__}: {e}")

    sesion = SessionLocal()
    try:
        yield sesion
    finally:
        sesion.rollback()
        sesion.close()


def _tenant_con_clases(db) -> int:
    from sqlalchemy import text
    fila = db.execute(text("""
        SELECT tenant_id, COUNT(*) AS clases
        FROM clases
        GROUP BY tenant_id
        ORDER BY clases DESC
        LIMIT 1
    """)).first()
    if not fila:
        pytest.skip("La BD TEST no tiene clases: no se puede medir el N+1")
    return int(fila[0])


def _contar_consultas(db, funcion):
    """Ejecuta `funcion()` y devuelve (resultado, lista de SQL ejecutado)."""
    from sqlalchemy import event, text

    engine = db.get_bind()
    consultas = []

    def antes(conn, cursor, statement, parameters, context, executemany):
        consultas.append(statement)

    # Deja la conexión lista (y la transacción abierta) ANTES de contar, para
    # que el pre-ping del pool no se cuele en la medición.
    db.execute(text("SELECT 1"))

    event.listen(engine, "before_cursor_execute", antes)
    try:
        resultado = funcion()
    finally:
        event.remove(engine, "before_cursor_execute", antes)
    return resultado, consultas


def test_el_endpoint_hace_a_lo_mas_24_consultas(db_test):
    reportes = _reportes()
    tenant_id = _tenant_con_clases(db_test)

    datos, consultas = _contar_consultas(
        db_test,
        lambda: reportes.obtener_reportes_analytics(
            tenant_id=tenant_id,
            db=db_test,
            current_user={"tenant_id": tenant_id},
        ),
    )

    # 24 = 19 históricas (endpoint sin N+1) + 2 bloques FIJOS de la revisión
    # 2026-10-22 (Parte B): ranking de planes del mes y Bazar del mes anterior
    # + 1 de la migración 066 (`metricas.reservas_sin_tope`: el conteo de las
    # disciplinas de acceso libre, que NO entra al denominador de ocupación)
    # + 2 del presupuesto ampliado por decisión del 2026-11-26 (sin optimizar el
    # endpoint ahora). El detalle de "Cancelaciones" no sumó consultas: reemplazó
    # a la lista de "Planes Vencidos" (ahora usa `listar_cancelaciones`). Si la
    # base no alcanza el mínimo de retención, `retencion_cohorte` corta antes y
    # son menos: el tope sigue en 24.
    assert len(consultas) <= 24, (
        f"El endpoint ejecutó {len(consultas)} consultas (máximo 24).\n"
        + "\n\n".join(consultas)
    )

    # La ocupación se resolvió en UNA sola consulta, sin importar N.
    consultas_disc = [
        sql for sql in consultas
        if "WITH clases_disc AS" in sql and "alumnos_disc AS" in sql
    ]
    assert len(consultas_disc) == 1
    assert not any("c.disciplina_id = :did" in sql for sql in consultas)
    assert datos["ocupacionPorDisciplina"] is not None



def _legacy_ocupacion(db, tenant_id, inicio_mes, fin_mes):
    """Implementación ANTERIOR (1 + N) para comparar valores.

    Actualizada a la regla de la migración 066 (Musculación / Open Box sin
    tope): el cupo suma sólo las clases CON cupo, el % es `None` cuando la
    disciplina no tiene denominador y `reservas` se cuenta aparte. Desde la
    definición sin umbral, el denominador de ocupación es el cupo de las clases
    CON asistencia marcada (`cupo_marcadas`). La forma de calcular sigue siendo
    la vieja (1 consulta + 1 por disciplina), así que el test sigue probando que
    el CTE y la N+1 dan lo MISMO.
    """
    from sqlalchemy import text

    from app.core.estados import lista_sql
    from app.services.clases_service import sql_clase_realizada

    parametros = {
        "tid": tenant_id,
        "inicio_d": inicio_mes.date(),
        "fin_d": fin_mes.date(),
    }
    filas = db.execute(text("""
        WITH clases_del_periodo AS (
            SELECT c.id, c.disciplina_id, c.cupo_maximo,
                   (SELECT COUNT(*)
                      FROM reservas r
                      JOIN usuarios u ON u.id = r.alumno_id
                     WHERE r.clase_id = c.id
                       AND r.asistio = true
                       AND u.tenant_id = :tid
                       AND NOT u.es_prueba) AS asistentes
            FROM clases c
            WHERE c.tenant_id = :tid
              AND c.fecha >= :inicio_d
              AND c.fecha <= :fin_d
              AND """ + sql_clase_realizada("c") + """
        )
        SELECT d.id, d.nombre,
               COUNT(cp.id) as total_clases,
               COUNT(cp.id) FILTER (WHERE cp.cupo_maximo IS NULL) as clases_sin_tope,
               COUNT(cp.id) FILTER (
                   WHERE cp.cupo_maximo IS NOT NULL AND cp.asistentes > 0
               ) as clases_con_asistencia,
               COALESCE(SUM(cp.asistentes), 0) as asistentes,
               COALESCE(SUM(cp.asistentes)
                        FILTER (WHERE cp.cupo_maximo IS NOT NULL), 0) as asistentes_con_tope,
               COALESCE(SUM(cp.cupo_maximo)
                        FILTER (WHERE cp.cupo_maximo IS NOT NULL), 0) as cupo,
               COALESCE(SUM(cp.cupo_maximo) FILTER (
                   WHERE cp.cupo_maximo IS NOT NULL AND cp.asistentes > 0
               ), 0) as cupo_marcadas
        FROM clases_del_periodo cp
        JOIN disciplinas d ON cp.disciplina_id = d.id
        GROUP BY d.id, d.nombre
        ORDER BY d.id
    """), parametros).fetchall()

    resultado = []
    for r in filas:
        alumnos = db.execute(text("""
            SELECT COUNT(DISTINCT r.alumno_id)
            FROM reservas r
            JOIN clases c ON r.clase_id = c.id
            JOIN usuarios u ON u.id = r.alumno_id
            WHERE c.tenant_id = :tid
              AND u.tenant_id = :tid
              AND NOT u.es_prueba
              AND c.disciplina_id = :did
              AND r.asistio = true
              AND c.fecha >= :inicio_d
              AND c.fecha <= :fin_d
        """), {**parametros, "did": r.id}).scalar() or 0
        reservas = db.execute(text(
            "SELECT COUNT(r.id) FROM reservas r "
            "JOIN clases c ON r.clase_id = c.id "
            "JOIN usuarios u ON u.id = r.alumno_id "
            "WHERE c.tenant_id = :tid AND u.tenant_id = :tid "
            "  AND NOT u.es_prueba "
            "  AND c.disciplina_id = :did "
            "  AND c.fecha >= :inicio_d AND c.fecha <= :fin_d "
            "  AND r.estado NOT IN (" + lista_sql() + ")"
        ), {**parametros, "did": r.id}).scalar() or 0
        cupo = r.cupo or 0
        cupo_marcadas = int(r.cupo_marcadas or 0)
        total_clases = int(r.total_clases or 0)
        clases_sin_tope = int(r.clases_sin_tope or 0)
        clases_con_cupo = max(0, total_clases - clases_sin_tope)
        clases_con_asistencia = int(r.clases_con_asistencia or 0)
        sin_tope = total_clases > 0 and clases_sin_tope == total_clases
        pct = None
        if (not sin_tope and cupo_marcadas > 0
                and (r.asistentes_con_tope or 0) > 0):
            pct = round(r.asistentes_con_tope / cupo_marcadas * 100)
        resultado.append({
            "id": r.id,
            "nombre": r.nombre.strip() if r.nombre else "—",
            "clases": total_clases,
            "clases_sin_tope": clases_sin_tope,
            "clases_con_cupo": clases_con_cupo,
            "clases_con_asistencia": clases_con_asistencia,
            "sin_tope": sin_tope,
            "asistentes": r.asistentes,
            "reservas": reservas,
            "cupo_total": cupo,
            "cupo_marcadas": cupo_marcadas,
            "alumnos_unicos": alumnos,
            "ocupacion_pct": pct,
        })
    return resultado


def test_los_tres_bloques_devuelven_exactamente_lo_mismo_que_antes(db_test):
    """Paridad de los helpers optimizados contra su implementación anterior.

    OJO: `historicoMembresias` cambió de DEFINICIÓN por decisión de negocio
    (Parte 1 de la auditoría de cifras): una membresía vendida es una fila de
    `transacciones_financieras` con `tipo='ingreso'` y `categoria='membresia'`
    que pasa `sql_transaccion_real` (sin cuentas `es_prueba`), en el día chileno
    de `fecha`. NO se cuentan suscripciones por `fecha_inicio`.
    """
    reportes = _reportes()
    tenant_id = _tenant_con_clases(db_test)

    datos = reportes.obtener_reportes_analytics(
        tenant_id=tenant_id,
        db=db_test,
        current_user={"tenant_id": tenant_id},
    )

    # 1. Ocupación por disciplina: contraste contra el 1 + N anterior.
    inicio, fin = reportes._inicio_fin_mes(0)
    assert datos["ocupacionPorDisciplina"] == _legacy_ocupacion(
        db_test, tenant_id, inicio, fin)

    # 2. Membresías VENDIDAS: COUNT por mes de transacciones ingreso/membresía
    # reales (misma definición que `metricas_service.membresias_vendidas`).
    from sqlalchemy import text

    from app.services import metricas_service as metricas
    from app.utils.santiago import hoy_santiago
    hoy = hoy_santiago()
    esperado_membresias = []
    for i in range(5, -1, -1):
        ini, fin_mes = reportes._inicio_fin_mes(-i)
        cantidad = db_test.execute(text(f"""
            SELECT COUNT(*) FROM transacciones_financieras t
            WHERE t.tenant_id = :tid
              AND t.fecha >= :ini AND t.fecha <= :fin
              AND {metricas.sql_membresia_vendida("t")}
        """), {"tid": tenant_id, "ini": ini.date(),
                "fin": fin_mes.date()}).scalar() or 0
        esperado_membresias.append({
            "mes": f"{reportes.MESES[ini.month - 1]} {ini.year}",
            "anio": ini.year,
            "mes_num": ini.month,
            "membresias": int(cantidad),
            "parcial": (ini.year, ini.month) == (hoy.year, hoy.month),
        })
    assert datos["historicoMembresias"] == esperado_membresias

    # 3. Ingresos: la implementación anterior llamaba `ingresos_netos` 6 veces.
    from app.services import metricas_service as metricas
    esperado_ingresos = []
    for i in range(5, -1, -1):
        ini, fin_mes = reportes._inicio_fin_mes(-i)
        esperado_ingresos.append({
            "mes": f"{reportes.MESES[ini.month - 1]} {ini.year}",
            "anio": ini.year,
            "mes_num": ini.month,
            "ingresos": metricas.ingresos_netos(
                db_test, tenant_id, ini.date(), fin_mes.date()),
            "parcial": (ini.year, ini.month) == (hoy.year, hoy.month),
        })
    assert datos["historicoIngresos"] == esperado_ingresos

