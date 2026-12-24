"""Subtítulo de "Nuevos del mes": `pagaron` / `en_prueba` (PRUEBAS PURAS, sin BD).

Qué fija (la regla de NUEVO NO cambia, sólo se parte en sus dos ramas):

  * `_sql_pago_nuevo` es la rama de PAGO de `_sql_es_nuevo`: transacción
    ingreso/membresía|matrícula del período ligada a su suscripción o solicitud,
    o pago de membresía aprobado del período. NO incluye la rama del plan Prueba.
  * `resumen_alumnos_nuevos` agrega `pagaron` y `en_prueba` SIN cambiar los campos
    que ya existían (`nuevos`, `migrados`, `total`, `total_creados`) y
    `pagaron + en_prueba == nuevos` (el subtítulo siempre cuadra con la cifra).
  * `pagaron` se cuenta con `_sql_es_nuevo AND _sql_pago_nuevo` y `en_prueba` con
    `_sql_es_nuevo AND NOT _sql_pago_nuevo`: los dos sobre el MISMO conjunto de
    nuevos (nunca sobre todos los creados del mes).
  * Caso de referencia real: 2 nuevos = Yorka (plan Prueba, sin pago) + Viviana
    (pagó $24.000 directo, sin Prueba) -> "1 pagaron plan · 1 en prueba".
  * `/kpis/desglose/alumnos` (lo que alimenta la tarjeta) reenvía los dos campos.

Correr (aislado):
    cd backend && py -3.12 -m pytest tests/test_nuevos_subtitulo_pagaron_en_prueba_unit.py -q --noconftest
"""
import sys
from datetime import date
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import kpis  # noqa: E402
from app.services import alumnos_nuevos as alumnos_svc  # noqa: E402

TENANT = 7
DESDE = date(2026, 12, 1)
HASTA = date(2027, 1, 1)


class _Resultado:
    """Fila falsa de `db.execute(...).first()`. Una tupla sirve: indexable y con len."""

    def __init__(self, first=None):
        self._first = first

    def first(self):
        return self._first


class _Db:
    def __init__(self, fila):
        self.res = _Resultado(first=fila)
        self.consultas = []

    def execute(self, sentencia, params=None):
        self.consultas.append((str(sentencia), dict(params or {})))
        return self.res


# ── 1. Los dos predicados: pago y plan Prueba son ramas separadas ─────────────
def test_la_rama_de_pago_no_es_la_del_plan_prueba():
    pago = alumnos_svc._sql_pago_nuevo("u")
    assert "transacciones_financieras tx" in pago
    assert "tx.tipo = 'ingreso'" in pago
    assert "categoria IN ('membresia', 'matricula')" in pago
    assert "pagos pg" in pago and "pg.estado = 'aprobado'" in pago
    assert "COALESCE(sx.usuario_id, spx.alumno_id)" in pago
    # La rama de PAGO no menciona el plan Prueba: eso lo decide `_sql_es_nuevo`.
    assert "planes pl" not in pago
    assert "LOWER(TRIM(pl.nombre)) = 'prueba'" not in pago


def test_la_definicion_de_nuevo_no_cambio_solo_se_parte():
    sql = alumnos_svc._sql_es_nuevo("u")
    # Sigue exigiendo NO migrado y arranca igual que antes.
    assert sql.startswith("((u.origen_adquisicion IS NULL")
    assert "u.origen_adquisicion <> 'migracion'" in sql
    # Las dos ramas: pago (helper) + plan Prueba (helper único).
    assert alumnos_svc._sql_pago_nuevo("u") in sql
    assert "suscripciones sp" in sql
    assert "LOWER(TRIM(pl.nombre)) = 'prueba'" in sql


# ── 2. El resumen agrega los dos campos y conserva los de siempre ─────────────
def test_resumen_agrega_pagaron_y_en_prueba_sin_tocar_los_existentes():
    # (total_creados, migrados, nuevos, pagaron, en_prueba)
    db = _Db((10, 7, 3, 1, 2))
    res = alumnos_svc.resumen_alumnos_nuevos(db, TENANT, DESDE, HASTA)
    assert res["nuevos"] == 3
    assert res["migrados"] == 7
    assert res["total"] == 10 and res["total_creados"] == 10
    assert res["pagaron"] == 1
    assert res["en_prueba"] == 2
    assert res["pagaron"] + res["en_prueba"] == res["nuevos"], (
        "el subtítulo tiene que sumar exactamente la cifra de Nuevos")


def test_las_dos_columnas_salen_del_mismo_conjunto_de_nuevos():
    db = _Db((10, 7, 3, 1, 2))
    alumnos_svc.resumen_alumnos_nuevos(db, TENANT, DESDE, HASTA)
    sql, params = db.consultas[0]
    es_nuevo = alumnos_svc._sql_es_nuevo("u")
    pago = alumnos_svc._sql_pago_nuevo("u")
    assert f"COUNT(*) FILTER (WHERE {es_nuevo}" in sql
    assert f"AND {pago}) AS pagaron" in sql
    assert f"AND NOT {pago}) AS en_prueba" in sql
    # El filtro de creación sigue siendo el único WHERE (mismo período y mismo box).
    assert params == {"tid": TENANT, "desde": DESDE, "hasta": HASTA}
    assert "u.origen_adquisicion = 'migracion'" in sql


# ── 3. Caso de referencia: Yorka (Prueba) + Viviana (pagó $24.000) ────────────
def test_caso_de_referencia_dos_nuevos_uno_pago_uno_en_prueba():
    """2 nuevos = Yorka (plan Prueba, sin pago) + Viviana (pagó directo, sin Prueba).

    La base responde 2 creados (no migrados), los 2 son nuevos, 1 cumple la rama de
    pago y 1 queda sólo con el plan Prueba. El subtítulo de la tarjeta es
    "1 pagaron plan · 1 en prueba".
    """
    db = _Db((2, 0, 2, 1, 1))
    res = alumnos_svc.resumen_alumnos_nuevos(db, TENANT, DESDE, HASTA)
    assert res["nuevos"] == 2
    assert res["pagaron"] == 1, "Viviana pagó su plan: cuenta en pagaron"
    assert res["en_prueba"] == 1, "Yorka sólo tiene plan Prueba: cuenta en en_prueba"
    subtitulo = f"{res['pagaron']} pagaron plan · {res['en_prueba']} en prueba"
    assert subtitulo == "1 pagaron plan · 1 en prueba"
    assert res["pagaron"] + res["en_prueba"] == res["nuevos"]


# ── 4. El filtro por origen viaja al resumen (el subtítulo sigue sumando) ────
def test_origen_filtra_el_resumen_completo():
    db = _Db((4, 0, 4, 3, 1))
    res = alumnos_svc.resumen_alumnos_nuevos(
        db, TENANT, DESDE, HASTA, origen="instagram")
    sql, params = db.consultas[0]
    assert "AND u.origen_adquisicion = :origen" in sql
    assert params["origen"] == "instagram"
    assert res["pagaron"] + res["en_prueba"] == res["nuevos"]


# ── 5. La respuesta que alimenta la tarjeta trae los dos campos ───────────────
def test_desglose_alumnos_expone_pagaron_y_en_prueba(monkeypatch):
    visto = {}

    def falso_listar(db, tenant_id, desde, hasta, origen=None, excluir_migracion=False):
        return []

    def falso_resumen(db, tenant_id, desde, hasta, origen=None):
        visto["origen"] = origen
        return {"nuevos": 2, "migrados": 0, "total": 2, "total_creados": 2,
                "pagaron": 1, "en_prueba": 1}

    monkeypatch.setattr(kpis.alumnos_svc, "listar_alumnos_nuevos", falso_listar)
    monkeypatch.setattr(kpis.alumnos_svc, "resumen_alumnos_nuevos", falso_resumen)
    datos = kpis.desglose_alumnos(
        periodo="mes", fecha=None, year=2026, month=12, origen=None,
        excluir_migracion=True, pagina=1, por_pagina=50,
        current_user={"tenant_id": TENANT}, db=object())

    assert visto["origen"] is None
    # Los campos de siempre siguen igual...
    assert datos["migrados"] == 0 and datos["total_creados"] == 2
    # ...y los dos nuevos del subtítulo llegan a la tarjeta.
    assert datos["pagaron"] == 1
    assert datos["en_prueba"] == 1
    assert datos["pagaron"] + datos["en_prueba"] == 2
