"""Unitarios de los cambios de la auditoría de dashboard (sin BD ni red).

Cubre Nuevos/migrados, conversión con pago real, hojas inferiores móviles y
notificaciones con nombres legibles.
"""
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parents[1]
RAIZ = BACKEND.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import kpis_populate  # noqa: E402
from app.services import alumnos_nuevos as alumnos_svc  # noqa: E402


class _Res:
    def __init__(self, filas=None, first=None):
        self.filas = filas or []
        self._first = first

    def fetchall(self):
        return self.filas

    def all(self):
        return self.filas

    def first(self):
        return self._first


class _Db:
    def __init__(self, res):
        self.res = res
        self.consultas = []

    def execute(self, sentencia, params=None):
        self.consultas.append((str(sentencia), dict(params or {})))
        return self.res


def test_nuevo_exige_no_migrado_y_migrado_es_por_origen():
    sql_nuevo = alumnos_svc._sql_es_nuevo("u")
    assert "u.origen_adquisicion IS NULL" in sql_nuevo
    assert "u.origen_adquisicion <> 'migracion'" in sql_nuevo
    assert "transacciones_financieras" in sql_nuevo
    assert "LOWER(TRIM(pl.nombre)) = 'prueba'" in sql_nuevo
    assert alumnos_svc._sql_es_migrado("u") == "u.origen_adquisicion = 'migracion'"
    assert alumnos_svc.ORIGEN_MIGRACION == "migracion"


def test_resumen_cuenta_migrados_por_marca_y_no_por_resta():
    # La consulta trae 5 columnas: total_creados, migrados, nuevos y las dos del
    # subtítulo de "Nuevos del mes" (pagaron / en_prueba).
    db = _Db(_Res(first=(10, 7, 3, 1, 2)))
    res = alumnos_svc.resumen_alumnos_nuevos(
        db, 7, date(2026, 12, 1), date(2027, 1, 1))
    assert res == {"nuevos": 3, "migrados": 7, "total": 10,
                   "total_creados": 10, "pagaron": 1, "en_prueba": 2}
    assert res["pagaron"] + res["en_prueba"] == res["nuevos"]
    sql = db.consultas[0][0]
    assert "COUNT(*) FILTER (WHERE u.origen_adquisicion = 'migracion')" in sql
    assert "COUNT(*) FILTER (WHERE ((u.origen_adquisicion IS NULL" in sql


def test_listar_convertidos_usa_pago_real_y_excluye_migracion():
    filas = [
        SimpleNamespace(tx_id=2, fecha=date(2026, 12, 18),
                        created_at=None, monto=24000, usuario_id=11,
                        nombre="Ana", correo="ana@t.local",
                        plan_nombre="Plan Mensual", precio_lista=30000,
                        suscripcion_id=20, fecha_expiracion=None,
                        suscripcion_estado="activo"),
        SimpleNamespace(tx_id=1, fecha=date(2026, 12, 17),
                        created_at=None, monto=20000, usuario_id=11,
                        nombre="Ana", correo="ana@t.local",
                        plan_nombre="Plan Mensual", precio_lista=30000,
                        suscripcion_id=19, fecha_expiracion=None,
                        suscripcion_estado="activo"),
    ]
    db = _Db(_Res(filas=filas))
    alumnos = kpis_populate.listar_convertidos_prueba(
        db, 7, date(2026, 12, 1), date(2026, 12, 31), ids_prueba_mes=[11])
    assert len(alumnos) == 1
    assert alumnos[0]["id"] == 11 and alumnos[0]["nombre"] == "Ana"
    assert alumnos[0]["precio_clp"] == 44000
    assert alumnos[0]["monto_clp"] == 44000
    sql, params = db.consultas[0]
    for pieza in ("transacciones_financieras",
                  "t.tipo = 'ingreso'", "t.categoria = 'membresia'",
                  "suscripciones sx", "solicitudes_planes spx",
                  "pl.precio_clp > 0", "origen_adquisicion <> 'migracion'",
                  "NOT u.es_prueba"):
        assert pieza in sql, pieza
    assert params["desde"] == date(2026, 12, 1)
    assert params["hasta"] == date(2026, 12, 31)
    assert params["ids"] == [11]


def test_conversion_y_padron_comparten_la_definicion_de_nuevos():
    poblar = (BACKEND / "app/api/v1/kpis_populate.py").read_text(encoding="utf-8")
    admin = (BACKEND / "app/api/v1/admin.py").read_text(encoding="utf-8")
    usuarios = (BACKEND / "app/api/v1/usuarios.py").read_text(encoding="utf-8")

    embudo = poblar[poblar.index("def calcular_embudo_conversion"):
                    poblar.index("def listar_cancelaciones")]
    assert "listar_convertidos_prueba(" in embudo
    assert "_ids_prueba_mes(" in embudo
    assert "origen_adquisicion != \"migracion\"" in poblar
    assert "listar_convertidos_prueba(" in admin
    assert "sql_membresia_vendida" in poblar
    assert "sql_membresia_comercial" in poblar
    # El padrón alta=mes_sin_migracion usa la MISMA definición de Nuevo.
    assert "_sql_es_nuevo(" in usuarios
    assert "resumen_alumnos_nuevos(" in admin
    assert "listar_alumnos_nuevos(" in admin


def test_celular_abre_hojas_inferiores_y_nuevos_usa_el_desglose_web():
    movil = (RAIZ / "frontend/src/pages/admin/InicioMobileAdmin.jsx").read_text(encoding="utf-8")
    modal = (RAIZ / "frontend/src/components/kpis/KpiDesgloseModal.jsx").read_text(encoding="utf-8")

    assert "data-testid=\"hoja-inferior-movil\"" in movil
    assert 'className="scrim"' in movil and 'className="sheet"' in movil
    assert "sheet-grab" in movil and "sheet-body" in movil and "sheet-foot" in movil
    assert "createPortal(" in movil
    assert "enHojaInferior" in movil
    assert modal.count("enHojaInferior") >= 2
    assert "desglose-hoja-inferior" in modal
    # Nuevos del mes: mismo endpoint/params que escritorio, sin navegar al padrón.
    assert "endpoint=\"/api/v1/kpis/desglose/alumnos\"" in movil
    assert "params={{ periodo: 'mes', year: anioNuevos, month: mesNuevos, excluir_migracion: true }}" in movil
    assert "navigate('/admin/alumnos?alta=mes_sin_migracion')" not in movil
    assert "setMostrarNuevosMes(true)" in movil
    # Las tres tarjetas que antes abrían panel en la página usan la hoja.
    for panel in ("<PanelMembresiasMes", "<PanelAlumnosActivos",
                  "<PanelOcupacionConDatos"):
        assert panel in movil
    assert movil.count("onCerrar={() => setPanelNegocio(null)}") >= 4
    assert movil.count("onCerrar={() => setMostrarOcupacion(false)}") >= 2
    assert movil.count("onCerrar={() => setMostrarAlumnosActivos(false)}") >= 2


def test_notificaciones_tipos_tecnicos_tienen_nombre_y_filtro():
    js = (RAIZ / "frontend/src/components/kpis/destinoNotificacion.js").read_text(
        encoding="utf-8")
    pantalla = (RAIZ / "frontend/src/pages/admin/Notificaciones.jsx").read_text(
        encoding="utf-8")
    esperadas = {
        "plan_cargado": "Plan cargado",
        "plan_activado_cola": "Plan en cola activado",
        "plan_en_cola": "Plan en cola",
        "prueba_clase_manual": "Invitación a clase de prueba",
        "migracion_activacion": "Activación de migración",
    }
    for slug, etiqueta in esperadas.items():
        assert f"{slug}: '{etiqueta}'" in js, slug
    assert "Object.keys(ETIQUETAS).map" in pantalla
    assert "etiquetaDe(v)" in pantalla


def test_pagina_convertidos_y_tarjeta_hablan_de_pago_real():
    pagina = (RAIZ / "frontend/src/pages/admin/AlumnosConvertidos.jsx").read_text(
        encoding="utf-8")
    assert "pago real" in pagina.lower()
    assert "migraciones" in pagina.lower()
    assert "Cobrado real" in pagina
    assert "Fecha de pago" in pagina
    assert "Valor de lista" not in pagina
    dashboard = (RAIZ / "frontend/src/pages/admin/Dashboard.jsx").read_text(
        encoding="utf-8")
    assert "alumnos-convertidos?anio=${resumenAdmin.periodoAnio}&mes=${resumenAdmin.periodoMes}" in dashboard
