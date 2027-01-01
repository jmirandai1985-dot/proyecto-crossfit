"""Banderas de beneficios / plan en cola del padrón y Resumen de la ficha (sin BD ni red).

Qué fija este archivo
---------------------
  A. La lógica PURA de las banderas (`_banderas_beneficios_alumno`):
     * convenio = `descuento_convenio_pct` > 0 Y VIGENTE: vale hasta la
       `fecha_expiracion` del plan EN CURSO (`convenio_vigente`; sin plan en
       curso, vencido o con un plan en cola no cuenta), con el % mostrado
       redondeado (`descuento_pct_mostrado`, 16,6667 -> 17);
     * `tiene_beneficio` / `en_cola` salen de los ids resueltos en lote.
  B. `_banderas_beneficios_en_lote` hace TRES consultas para toda la página (sin
     N+1): sólo `alumno_id` distintos, filtrados por tenant, ventana vigente del
     beneficio (`ofrecido` + `vigente_hasta > ahora`), `estado='en_cola'` y la
     vigencia del plan EN CURSO (convenio informativo).
  C. El filtro `plan=beneficio|en_cola` de `GET /usuarios/` usa EXISTS
     correlacionados al usuario y al tenant; `?con_beneficios=true` devuelve la
     fila enriquecida (aditiva, validada contra `UsuarioListItem`), incluida la
     bandera `plan_vencido` y el `ultimo_envio_invitacion` (lotes, sin N+1).
     El convenio del filtro EXIGE además una suscripción activa en curso.
  D. Los conteos (`GET /usuarios/conteo-plan`) agregan `con_beneficio` y `en_cola`
     en la MISMA consulta con agregados condicionales.
  E. El Resumen de la ficha (`historial_alumno_service`):
     * `_plan_en_cola` arma nombre del plan, medio de pago (regla de `mis_pagos`)
       y fecha de aprobación (`updated_at`);
     * `_beneficios_vigentes` usa las MISMAS reglas: convenio informativo
       (`convenio_vigente` + `vigente_hasta` del plan en curso),
       fidelización (`beneficios_service.vivos`) y créditos de referidos pendientes.

Correr (aislado, desde backend):
    ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest tests/test_alumnos_banderas_beneficios_unit.py -q --noconftest
"""
import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

from fastapi import Response
from sqlalchemy.dialects import postgresql

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1.usuarios import (  # noqa: E402
    _banderas_beneficios_alumno, _banderas_beneficios_en_lote,
    _con_beneficio_existe, _items_con_beneficios, _plan_en_cola_existe,
    contar_alumnos_por_plan, listar_usuarios,
)
from app.models.beneficio import TipoBeneficio  # noqa: E402
from app.schemas.usuario import UsuarioListItem  # noqa: E402
from app.services import historial_alumno_service as svc  # noqa: E402
from app.utils.santiago import SANTIAGO  # noqa: E402

TENANT = 1
ADMIN = {"usuario_id": 1001, "tenant_id": TENANT, "rol": "administrador"}
AHORA = datetime(2026, 12, 18, 12, 0, tzinfo=SANTIAGO)


def _sql(expr) -> str:
    return str(expr.compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def _alumno(id=1, nombre="Ana", pct=None):
    return SimpleNamespace(
        id=id, nombre=nombre, correo=f"a{id}@test.cl", telefono="+569",
        rol="alumno", activo=True, estado="activo", baja_programada_en=None,
        created_at=AHORA, descuento_convenio_pct=pct,
    )


class QueryFalsa:
    def __init__(self, filas=None, resultado=None):
        self._filas = filas if filas is not None else []
        self._resultado = resultado
        self.filtros = []
        self.distinct_llamado = False

    def filter(self, *expr):
        self.filtros.extend(expr)
        return self

    def outerjoin(self, *a, **k):
        return self

    def join(self, *a, **k):
        return self

    def distinct(self):
        self.distinct_llamado = True
        return self

    def group_by(self, *a, **k):
        return self

    def count(self):
        return len(self._filas)

    def order_by(self, *a, **k):
        return self

    def offset(self, n):
        return self

    def limit(self, n):
        return self

    def all(self):
        return list(self._filas)

    def first(self):
        return self._filas[0] if self._filas else None

    def one(self):
        return self._resultado

    def scalar(self):
        return self._resultado


class SesionFalsa:
    """Sesión mínima: cada `db.query(...)` consume la próxima configuración."""

    def __init__(self, resultados=None):
        self.resultados = list(resultados or [])
        self.queries = []
        self.args = []

    def query(self, *args):
        self.args.append(args)
        cfg = self.resultados.pop(0) if self.resultados else {}
        q = QueryFalsa(filas=cfg.get("filas"), resultado=cfg.get("resultado"))
        self.queries.append(q)
        return q


def _filtros_sql(query):
    return " && ".join(_sql(f) for f in query.filtros)


# ── A. Banderas puras ─────────────────────────────────────────────────────────
HOY = date(2026, 12, 18)
VIGENCIA = date(2027, 1, 15)      # fecha_expiracion del plan EN CURSO


def test_a1_convenio_activo_redondea_el_porcentaje_mostrado():
    flags = _banderas_beneficios_alumno(
        _alumno(pct=16.6667), set(), set(), vigencia=VIGENCIA, hoy=HOY)
    assert flags["tiene_convenio"] is True
    assert flags["descuento_pct_mostrado"] == 17
    assert abs(flags["descuento_convenio_pct"] - 16.6667) < 0.0001
    assert flags["tiene_beneficio"] is False and flags["en_cola"] is False


def test_a1b_convenio_informativo_solo_cuenta_si_sigue_vigente():
    """Vale hasta la fecha_expiracion del plan EN CURSO; sin plan o vencido, no."""
    vigente = _banderas_beneficios_alumno(
        _alumno(pct=16.6667), set(), set(), vigencia=VIGENCIA, hoy=HOY)
    assert vigente["tiene_convenio"] is True

    # El dia de vencimiento cuenta completo.
    ultimo_dia = _banderas_beneficios_alumno(
        _alumno(pct=16.6667), set(), set(),
        vigencia=date(2026, 12, 18), hoy=HOY)
    assert ultimo_dia["tiene_convenio"] is True

    # Pasada la fecha del plan en curso -> no vigente.
    vencido = _banderas_beneficios_alumno(
        _alumno(pct=16.6667), set(), set(),
        vigencia=date(2026, 12, 17), hoy=HOY)
    assert vencido["tiene_convenio"] is False
    assert vencido["descuento_convenio_pct"] is None

    # Sin plan en curso (None: p. ej. solo tiene un plan EN COLA) -> no vigente.
    sin_plan = _banderas_beneficios_alumno(
        _alumno(pct=16.6667), set(), set(), vigencia=None, hoy=HOY)
    assert sin_plan["tiene_convenio"] is False
    assert sin_plan["descuento_pct_mostrado"] is None


def test_a2_sin_convenio_cero_o_nulo_queda_no_activo():
    for pct in (None, 0, 0.0):
        flags = _banderas_beneficios_alumno(
            _alumno(pct=pct), set(), set(), vigencia=VIGENCIA, hoy=HOY)
        assert flags["tiene_convenio"] is False
        assert flags["descuento_convenio_pct"] is None
        assert flags["descuento_pct_mostrado"] is None


def test_a3_beneficio_y_cola_salen_de_los_ids_en_lote():
    flags = _banderas_beneficios_alumno(_alumno(id=7), {7}, {7})
    assert flags["tiene_convenio"] is False
    assert flags["tiene_beneficio"] is True
    assert flags["en_cola"] is True
    ajeno = _banderas_beneficios_alumno(_alumno(id=8), {7}, {7})
    assert ajeno["tiene_beneficio"] is False and ajeno["en_cola"] is False


# ── B. Cálculo en lote (sin N+1) ──────────────────────────────────────────────
def test_b1_tres_consultas_para_toda_la_pagina():
    db = SesionFalsa([
        {"filas": [(1,), (2,)]},            # beneficios vigentes
        {"filas": [(2,)]},                   # planes en cola
        {"filas": [(3, date(2027, 1, 15))]},  # plan EN CURSO (vigencia del convenio)
    ])
    usuarios = [_alumno(1, pct=16.6667), _alumno(2), _alumno(3, pct=10)]
    res = _banderas_beneficios_en_lote(db, TENANT, usuarios, ahora=AHORA)

    assert len(db.queries) == 3, "beneficios, cola y vigencia del plan en curso (no N+1)"
    assert res[1]["tiene_beneficio"] is True and res[1]["en_cola"] is False
    # Alumno 1 tiene porcentaje pero SIN plan en curso -> no vigente.
    assert res[1]["tiene_convenio"] is False
    assert res[2]["tiene_beneficio"] is True and res[2]["en_cola"] is True
    # Alumno 3 tiene porcentaje y plan en curso vigente -> convenio informativo visible.
    assert res[3]["tiene_convenio"] is True and res[3]["descuento_pct_mostrado"] == 10

    sql_beneficios = _filtros_sql(db.queries[0])
    assert db.queries[0].distinct_llamado is True
    assert "beneficios.tenant_id = 1" in sql_beneficios
    assert "beneficios.alumno_id IN (1, 2, 3)" in sql_beneficios
    assert "beneficios.estado = 'ofrecido'" in sql_beneficios
    assert "beneficios.vigente_hasta >" in sql_beneficios

    sql_cola = _filtros_sql(db.queries[1])
    assert db.queries[1].distinct_llamado is True
    assert "solicitudes_planes.tenant_id = 1" in sql_cola
    assert "solicitudes_planes.alumno_id IN (1, 2, 3)" in sql_cola
    assert "solicitudes_planes.estado = 'en_cola'" in sql_cola

    # La vigencia sale del plan activo que YA EMPEZÓ y no venció (un plan en cola no cuenta).
    sql_vigencia = _filtros_sql(db.queries[2])
    assert "suscripciones.tenant_id = 1" in sql_vigencia
    assert "suscripciones.usuario_id IN (1, 2, 3)" in sql_vigencia
    assert "suscripciones.estado = 'activo'" in sql_vigencia
    assert "suscripciones.fecha_inicio" in sql_vigencia
    assert "suscripciones.fecha_expiracion" in sql_vigencia


def test_b2_pagina_vacia_no_consulta():
    db = SesionFalsa([])
    assert _banderas_beneficios_en_lote(db, TENANT, []) == {}
    assert db.queries == []


def test_b3_items_con_beneficios_arma_filas_sin_n_plus_1():
    db = SesionFalsa([
        {"filas": [(2,)]},                      # beneficios vivos
        {"filas": [(3,)]},                      # planes en cola
        {"filas": [(1, date(2027, 1, 15))]},    # plan en curso (vigencia)
        {"filas": []},                          # plan vencido
        {"filas": []},                          # invitaciones manuales
    ])
    filas = _items_con_beneficios(db, TENANT, [_alumno(1, pct=16.6667), _alumno(2)])
    assert len(db.queries) == 5
    assert filas[0]["id"] == 1 and filas[0]["descuento_pct_mostrado"] == 17
    assert filas[0]["tiene_convenio"] is True
    assert filas[1]["tiene_beneficio"] is True and filas[1]["en_cola"] is False
    assert "created_at" in filas[0] and "correo" in filas[0]
    assert filas[0]["plan_vencido"] is False and filas[0]["ultimo_envio_invitacion"] is None


def test_b4_schema_aditivo_acepta_banderas_y_defaults():
    base = {
        "id": 5, "nombre": "Camila Soto", "correo": "camila@example.cl",
        "rol": "alumno", "activo": True, "estado": "activo",
        "created_at": AHORA,
    }
    sin = UsuarioListItem.model_validate(base).model_dump()
    assert sin["tiene_convenio"] is False and sin["tiene_beneficio"] is False
    assert sin["en_cola"] is False and sin["descuento_pct_mostrado"] is None
    con = UsuarioListItem.model_validate({
        **base, "tiene_convenio": True, "descuento_convenio_pct": 16.6667,
        "descuento_pct_mostrado": 17, "tiene_beneficio": True, "en_cola": True,
    }).model_dump()
    assert con["descuento_pct_mostrado"] == 17 and con["en_cola"] is True


# ── C. Filtros y banderas en el listado ───────────────────────────────────────
def test_c1_exists_de_con_beneficio_y_en_cola():
    sql_beneficio = _sql(_con_beneficio_existe(TENANT, ahora=AHORA))
    assert "usuarios.descuento_convenio_pct IS NOT NULL" in sql_beneficio
    assert "usuarios.descuento_convenio_pct > 0" in sql_beneficio
    # El convenio SOLO cuenta si hay un plan EN CURSO vigente hoy (solo informativo).
    assert "EXISTS (SELECT *" in sql_beneficio
    assert "suscripciones.tenant_id = usuarios.tenant_id" in sql_beneficio
    assert "suscripciones.usuario_id = usuarios.id" in sql_beneficio
    assert "suscripciones.estado = 'activo'" in sql_beneficio
    assert "suscripciones.fecha_inicio" in sql_beneficio
    assert "suscripciones.fecha_expiracion" in sql_beneficio
    assert "beneficios.tenant_id = 1" in sql_beneficio
    assert "beneficios.alumno_id = usuarios.id" in sql_beneficio
    assert "beneficios.estado = 'ofrecido'" in sql_beneficio
    assert "beneficios.vigente_hasta >" in sql_beneficio

    sql_cola = _sql(_plan_en_cola_existe(TENANT))
    assert "solicitudes_planes.tenant_id = 1" in sql_cola
    assert "solicitudes_planes.alumno_id = usuarios.id" in sql_cola
    assert "solicitudes_planes.estado = 'en_cola'" in sql_cola


def _listar(plan, db, con_beneficios=False):
    return listar_usuarios(
        response=Response(), tenant_id=None, skip=0, limit=100, activo=None,
        rol="alumno", buscar=None, estado=None, alta=None, con_membresia=False,
        excluir_prueba=False, plan=plan, con_beneficios=con_beneficios,
        db=db, current_user=ADMIN,
    )


def test_c2_plan_beneficio_filtra_por_convenio_o_fidelizacion():
    db = SesionFalsa([{"filas": []}])
    _listar("beneficio", db)
    sql = _filtros_sql(db.queries[0])
    assert "usuarios.descuento_convenio_pct > 0" in sql
    assert "beneficios.estado = 'ofrecido'" in sql
    assert "beneficios.alumno_id = usuarios.id" in sql


def test_c3_plan_en_cola_filtra_por_solicitud_en_cola():
    db = SesionFalsa([{"filas": []}])
    _listar("en_cola", db)
    sql = _filtros_sql(db.queries[0])
    assert "solicitudes_planes.estado = 'en_cola'" in sql
    assert "solicitudes_planes.alumno_id = usuarios.id" in sql


def test_c4_con_beneficios_enriquece_la_pagina_con_banderas():
    db = SesionFalsa([
        {"filas": [_alumno(1), _alumno(2, pct=16.6667), _alumno(3)]},
        {"filas": [(3,)]},   # beneficios vivos
        {"filas": [(1,)]},   # planes en cola
        {"filas": [(2, date(2027, 1, 15))]},  # plan en curso (vigencia del convenio)
        {"filas": [(2,)]},   # plan vencido (misma regla del chip "Vencidos")
        {"filas": [(1, AHORA)]},   # último correo manual de invitación de prueba
    ])
    filas = _listar(None, db, con_beneficios=True)
    assert len(db.queries) == 6, (
        "1 listado + 3 lotes de banderas (beneficios, cola, vigencia) "
        "+ 1 de plan vencido + 1 de invitaciones"
    )
    assert filas[0]["en_cola"] is True and filas[0]["tiene_beneficio"] is False
    assert filas[0]["plan_vencido"] is False
    assert filas[0]["ultimo_envio_invitacion"] == AHORA.isoformat()
    assert filas[1]["descuento_pct_mostrado"] == 17
    assert filas[1]["plan_vencido"] is True
    assert filas[1]["ultimo_envio_invitacion"] is None
    assert filas[2]["tiene_beneficio"] is True
    assert filas[2]["plan_vencido"] is False


# ── D. Conteos de los chips ───────────────────────────────────────────────────
def test_d1_conteo_agrega_con_beneficio_y_en_cola_en_la_misma_consulta():
    db = SesionFalsa([{"resultado": (10, 7, 2, 5, 3, 4)}])
    body = contar_alumnos_por_plan(
        tenant_id=None, estado=None, alta=None, excluir_prueba=False,
        db=db, current_user=ADMIN,
    )
    assert len(db.queries) == 1
    assert body == {
        "todos": 10, "con_plan": 7, "vencidos": 2,
        "con_beneficio": 5, "en_cola": 3, "en_prueba": 4, "sin_plan": 3,
    }
    agregados = db.args[0]
    assert len(agregados) == 6
    assert "beneficios.estado = 'ofrecido'" in _sql(agregados[3])
    assert "solicitudes_planes.estado = 'en_cola'" in _sql(agregados[4])
    sql_en_prueba = _sql(agregados[5])
    assert "suscripciones.estado = 'activo'" in sql_en_prueba
    assert "lower(trim(planes.nombre)) = 'prueba'" in sql_en_prueba, (
        "el plan Prueba se nombra con el helper único (app.core.estados.plan_es_prueba)")
    assert "es_prueba" not in sql_en_prueba


# ── E. Resumen de la ficha (plan en cola + beneficios vigentes) ───────────────
def test_e1_plan_en_cola_arma_nombre_medio_y_fecha():
    solicitud = SimpleNamespace(
        id=4, plan_id=9, origen_pago="manual", voucher_url="/static/v1.png",
        updated_at=AHORA, created_at=AHORA,
    )
    db = SesionFalsa([{"filas": [(solicitud, "Mensual full")]}])
    res = svc._plan_en_cola(db, alumno_id=1, tenant_id=TENANT)
    assert res["plan_nombre"] == "Mensual full"
    assert res["medio_pago"] == "voucher"
    assert res["fecha_aprobacion"] == date(2026, 12, 18)
    sql = _filtros_sql(db.queries[0])
    assert "solicitudes_planes.estado = 'en_cola'" in sql
    assert "solicitudes_planes.tenant_id = 1" in sql
    assert "solicitudes_planes.alumno_id = 1" in sql


def test_e2_sin_solicitud_en_cola_no_hay_aviso():
    db = SesionFalsa([{"filas": []}])
    assert svc._plan_en_cola(db, alumno_id=1, tenant_id=TENANT) is None


def test_e3_beneficios_vigentes_usa_las_reglas_compartidas(monkeypatch):
    beneficio_pct = SimpleNamespace(
        id=1, tipo=TipoBeneficio.descuento, valor=20, vigente_hasta=AHORA,
    )
    beneficio_clases = SimpleNamespace(
        id=2, tipo=TipoBeneficio.clases_gratis, valor=3, vigente_hasta=AHORA,
    )
    monkeypatch.setattr(
        svc, "beneficios_vivos", lambda db, alumno_id: [beneficio_pct, beneficio_clases])
    # 1ª consulta: el plan EN CURSO (fecha_expiracion -> vigencia del convenio).
    # 2ª consulta: créditos de referido pendientes.
    plan_en_curso = SimpleNamespace(
        fecha_expiracion=datetime(2027, 1, 15, 23, 59, tzinfo=SANTIAGO))
    db = SesionFalsa([
        {"filas": [(plan_en_curso, SimpleNamespace())]},
        {"resultado": 2},
    ])
    alumno = SimpleNamespace(id=1, descuento_convenio_pct=16.6667)

    res = svc._beneficios_vigentes(db, alumno, TENANT, hoy=date(2026, 12, 18))
    assert res["convenio"]["descuento_pct_mostrado"] == 17
    assert res["convenio"]["vigente_hasta"] == date(2027, 1, 15)
    assert res["convenio"]["origen"] == "porcentaje_vigente"
    assert len(res["fidelizacion"]) == 2
    assert res["fidelizacion"][0]["unidad"] == "pct"
    assert res["fidelizacion"][1]["unidad"] == "clases"
    assert res["fidelizacion"][0]["vigente_hasta"] == date(2026, 12, 18)
    assert res["referidos"]["descuentos_disponibles"] == 2
    sql = _filtros_sql(db.queries[1])
    assert "creditos_referido.estado = 'pendiente'" in sql
    assert "creditos_referido.tenant_id = 1" in sql
    assert "creditos_referido.usuario_id = 1" in sql


def test_e3b_convenio_informativo_vencido_no_se_muestra(monkeypatch):
    """Sin plan EN CURSO vigente hoy el convenio informativo no viaja (2026-12)."""
    monkeypatch.setattr(svc, "beneficios_vivos", lambda db, alumno_id: [])
    plan_vencido = SimpleNamespace(
        fecha_expiracion=datetime(2026, 12, 17, 23, 59, tzinfo=SANTIAGO))
    db = SesionFalsa([
        {"filas": [(plan_vencido, SimpleNamespace())]},
        {"resultado": 0},
    ])
    alumno = SimpleNamespace(id=1, descuento_convenio_pct=16.6667)
    res = svc._beneficios_vigentes(db, alumno, TENANT, hoy=date(2026, 12, 18))
    assert res["convenio"] is None


def test_e4_sin_beneficios_ninguno_devuelve_bloque_vacio(monkeypatch):
    monkeypatch.setattr(svc, "beneficios_vivos", lambda db, alumno_id: [])
    db = SesionFalsa([{"filas": []}, {"resultado": 0}])
    alumno = SimpleNamespace(id=1, descuento_convenio_pct=None)
    res = svc._beneficios_vigentes(db, alumno, TENANT, hoy=date(2026, 12, 18))
    assert res["convenio"] is None
    assert res["fidelizacion"] == []
    assert res["referidos"]["descuentos_disponibles"] == 0


