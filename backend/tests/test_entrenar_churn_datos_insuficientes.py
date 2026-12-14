"""`ml/entrenar.entrenar_churn`: datos insuficientes no son un error (AISLADO, sin BD).

Qué fija este archivo
---------------------
Con pocos alumnos (o una sola clase) el split train/test no se puede hacer:
`train_test_split` con n_samples=1 y test_size=0.3 tira "the resulting train set will be empty".
Es un caso ESPERADO en un box que recién arranca, así que `entrenar_churn` levanta
`DatosInsuficientes` (subclase de ValueError) ANTES del split:
  * con 0 alumnos (features vacías);
  * con 1 alumno;
  * con >= MIN_ALUMNOS_ENTRENAR alumnos pero todas las etiquetas de una sola clase;
  * el endpoint manual conserva su contrato 409 ("Datos insuficientes: ...") porque
    `_clasificar_error` mapea ValueError -> 409.

Sin BD y sin entrenar: `features.build_features` y la asistencia de la ventana se doblan;
la sesión devuelve las suscripciones activas del escenario.

Correr:
    cd backend && py -3.12 -m pytest tests/test_entrenar_churn_datos_insuficientes.py --noconftest -q
"""
import sys
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import ml.entrenar as ml_entrenar  # noqa: E402
import ml.features as features  # noqa: E402
from app.api.v1 import ml  # noqa: E402


class _ConsultaFalsa:
    """`db.query(...).join(...).filter(...).distinct().all()`: devuelve las filas fijadas."""

    def __init__(self, filas):
        self._filas = filas

    def join(self, *args, **kwargs):
        return self

    def filter(self, *args, **kwargs):
        return self

    def distinct(self):
        return self

    def all(self):
        return list(self._filas)


class _SesionFalsa:
    """Sesión mínima: la única consulta de `entrenar_churn` es la de suscripciones activas."""

    def __init__(self, activos=()):
        self._activos = list(activos)

    def query(self, *columnas):
        return _ConsultaFalsa(self._activos)


def _df(n):
    """Features mínimas para `n` alumnos: las columnas que el flujo toca antes del split."""
    datos = {
        "usuario_id": list(range(1, n + 1)),
        "dias_para_vencer_plan": [10] * n,
        "tiene_suscripcion_activa": [1] * n,
    }
    for col in features.FEATURE_COLS:
        datos.setdefault(col, [0] * n)
    return pd.DataFrame(datos)


def _preparar(monkeypatch, df, *, activos=()):
    """Dobla `build_features` y `asistencias_entre_por_alumno`; devuelve la sesión falsa."""
    monkeypatch.setattr(ml_entrenar.features, "build_features",
                        lambda db, tenant_id, fecha: df.copy())
    monkeypatch.setattr(ml_entrenar, "asistencias_entre_por_alumno",
                        lambda *args, **kwargs: {})
    return _SesionFalsa(activos)


def test_min_alumnos_es_una_constante_visible():
    assert ml_entrenar.MIN_ALUMNOS_ENTRENAR == 30
    assert issubclass(ml_entrenar.DatosInsuficientes, ValueError)


def test_con_df_vacio_lanza_datos_insuficientes(monkeypatch):
    """Sin alumnos en el tenant el box recién arranca: DatosInsuficientes, no ValueError genérico."""
    db = _preparar(monkeypatch, _df(0))

    with pytest.raises(ml_entrenar.DatosInsuficientes) as err:
        ml_entrenar.entrenar_churn(db, 1, fecha_ref=date(2026, 12, 14))

    assert str(err.value) == "no hay alumnos (rol=alumno) en el tenant"
    assert ml._clasificar_error(err.value) == (
        409, "Datos insuficientes: no hay alumnos (rol=alumno) en el tenant")


def test_con_un_alumno_lanza_datos_insuficientes(monkeypatch):
    """El caso del job del lunes: 1 alumno a la fecha de corte -> DatosInsuficientes."""
    db = _preparar(monkeypatch, _df(1))  # sin suscripción activa -> 1 abandonado

    with pytest.raises(ml_entrenar.DatosInsuficientes) as err:
        ml_entrenar.entrenar_churn(db, 1, fecha_ref=date(2026, 12, 14))

    assert str(err.value) == (
        "1 alumnos y 1 abandonados a la fecha de corte; se necesitan >= 30 y ambas clases")


def test_con_todas_las_etiquetas_de_una_sola_clase_lanza_datos_insuficientes(monkeypatch):
    """30 alumnos alcanza por cantidad, pero si TODOS son de la misma clase tampoco se entrena."""
    filas = [(i,) for i in range(1, 31)]
    db = _preparar(monkeypatch, _df(30), activos=filas)  # todos con plan -> 0 abandonados

    with pytest.raises(ml_entrenar.DatosInsuficientes) as err:
        ml_entrenar.entrenar_churn(db, 1, fecha_ref=date(2026, 12, 14))

    assert str(err.value) == (
        "30 alumnos y 0 abandonados a la fecha de corte; se necesitan >= 30 y ambas clases")


def test_el_endpoint_manual_conserva_el_409_de_datos_insuficientes():
    """`_clasificar_error` mapea el ValueError (y su subclase) a 409; el helper también."""
    assert ml._clasificar_error(ml_entrenar.DatosInsuficientes("x")) == (
        409, "Datos insuficientes: x")

    class _DB:
        def __init__(self):
            self.rollbacks = 0

        def rollback(self):
            self.rollbacks += 1

        def commit(self):
            raise AssertionError("no debía commitear un fracaso")

    def _entrenar(_db, tenant_id):
        raise ml_entrenar.DatosInsuficientes("x")

    db = _DB()
    bloque, codigo = ml._entrenar_y_guardar(db, 1, "churn", _entrenar, None, None)

    assert codigo == 409
    assert bloque == {"status": "error", "codigo": 409,
                      "detail": "Datos insuficientes: x"}
    assert db.rollbacks == 1
