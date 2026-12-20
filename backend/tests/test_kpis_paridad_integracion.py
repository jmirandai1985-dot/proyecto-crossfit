"""KPIs/BI: paridad entre la TARJETA y su DESGLOSE (INTEGRACIÓN, rama TEST).

NO se corre en esta rama: lo ejecuta Jebbus en una ventana aparte.

Qué fija (decisiones cerradas de la auditoría del BI):
  * "compró plan" del embudo y de la cohorte = membresía PAGADA de alumno real, sin
    planes de prueba por nombre (`metricas_service.sql_membresia_comercial`): un
    "Prueba Premium" de $1.500 NO convierte;
  * los asistentes y la ocupación del BI excluyen las cuentas `es_prueba`;
  * clases ejecutadas usan `sql_clase_ejecutada` (realizada + reserva confirmada
    real); reservas / asistencias / cancelaciones / ocupación usan `sql_clase_realizada` y
    `listar_cancelaciones` (fecha de CLASE, sólo alumnos reales);
  * ingreso neto, ventas del Bazar y MRR salen de `metricas_service` (la suma de
    las filas del desglose == la cifra de la tarjeta);
  * "alumnos activos" del desglose == la base del Dashboard.

Cada test crea un tenant FRESCO y lo borra en orden de claves foráneas.
Se corre desde el día 2 del mes: el escenario necesita una clase REALIZADA del mes
en curso (si no, los tests se saltan con el motivo).

    cd backend
    $env:ENVIRONMENT="test"; $env:EMAIL_MODO="noop"
    pytest tests/test_kpis_paridad_integracion.py -q
"""
import sys
import uuid
from datetime import datetime, time, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import admin, kpis, kpis_populate  # noqa: E402
from app.services import dashboard_admin as dashboard_svc  # noqa: E402
from app.services import metricas_service as metricas  # noqa: E402
from app.utils.santiago import SANTIAGO, ahora_santiago, hoy_santiago  # noqa: E402


@pytest.fixture(scope="module")
def db():
    from app.core.config import is_test_db_url, settings
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad")
    sesion = SessionLocal()
    yield sesion
    sesion.close()


def _ins_tenant(db, sufijo):
    return db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :pub, true, now()) RETURNING id"""),
        {"n": f"Box KPIs {sufijo}", "s": f"kpis-{sufijo}".lower(),
         "pub": str(uuid.uuid4())}).scalar()


def _ins_usuario(db, tenant_id, sufijo, rol="alumno", *, es_prueba=False):
    return db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, es_prueba, created_at)
        VALUES (:t, NULL, :nom, :c, 'x', :rol, true, 'activo', :p, :creado)
        RETURNING id"""),
        {"t": tenant_id, "nom": f"{rol.capitalize()} {sufijo}",
         "c": f"{rol}.{sufijo}@t.local", "rol": rol, "p": es_prueba,
         "creado": ahora_santiago()}).scalar()


def _ins_plan(db, tenant_id, nombre, precio, *, comercial=True):
    return db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, 20, false, :p, 30, true, :c) RETURNING id"""),
        {"t": tenant_id, "n": nombre, "p": precio, "c": comercial}).scalar()


def _ins_suscripcion(db, tenant_id, usuario_id, plan_id, inicio, fin):
    return db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion)
        VALUES (:t, :u, :p, 'activo', 20, 20, :ini, :fin) RETURNING id"""),
        {"t": tenant_id, "u": usuario_id, "p": plan_id,
         "ini": inicio, "fin": fin}).scalar()


def _ins_disciplina(db, tenant_id, nombre):
    return db.execute(text(
        "INSERT INTO disciplinas (tenant_id, nombre) VALUES (:t, :n) RETURNING id"),
        {"t": tenant_id, "n": nombre}).scalar()


def _ins_horario(db, tenant_id, disciplina_id, fecha, *, cupo=10):
    """Plantilla de horario mínima: `clases.horario_base_id` es NOT NULL."""
    return db.execute(text("""
        INSERT INTO horarios (tenant_id, disciplina_id, dia_semana,
                              hora_inicio, hora_fin, cupo_maximo, activo)
        VALUES (:t, :d, :dia, '09:00', '10:00', :cupo, true)
        RETURNING id"""),
        {"t": tenant_id, "d": disciplina_id, "dia": fecha.weekday(),
         "cupo": cupo}).scalar()


def _ins_clase(db, tenant_id, disciplina_id, coach_id, fecha):
    horario_id = _ins_horario(db, tenant_id, disciplina_id, fecha)
    return db.execute(text("""
        INSERT INTO clases (tenant_id, horario_base_id, disciplina_id, coach_id,
                            fecha, hora_inicio, hora_fin, cupo_maximo,
                            cupo_original, asistentes_confirmados, cancelada)
        VALUES (:t, :h, :d, :c, :f, '09:00', '10:00', 10, 10, 0, false)
        RETURNING id"""),
        {"t": tenant_id, "h": horario_id, "d": disciplina_id, "c": coach_id,
         "f": fecha}).scalar()


def _ins_reserva(db, tenant_id, clase_id, alumno_id, estado="confirmada",
                 asistio=False):
    db.execute(text("""
        INSERT INTO reservas (tenant_id, clase_id, alumno_id, asistio,
                              tokens_gastados, estado)
        VALUES (:t, :c, :a, :ok, 0, :e)"""),
        {"t": tenant_id, "c": clase_id, "a": alumno_id, "ok": asistio,
         "e": estado})


def _ins_transaccion(db, tenant_id, tipo, categoria, monto, fecha,
                     referencia_tipo=None, referencia_id=None):
    db.execute(text("""
        INSERT INTO transacciones_financieras (tenant_id, tipo, categoria, monto,
                                               fecha, descripcion,
                                               referencia_tipo, referencia_id)
        VALUES (:t, :tipo, :cat, :monto, :f, 'fixture de paridad',
                :rt, :rid)"""),
        {"t": tenant_id, "tipo": tipo, "cat": categoria, "monto": monto,
         "f": fecha, "rt": referencia_tipo, "rid": referencia_id})


def _inicio_dia_chile(fecha):
    return datetime.combine(fecha, time(0, 0), tzinfo=SANTIAGO)


def _fin_dia_chile(fecha):
    return datetime.combine(fecha, time(23, 59, 59), tzinfo=SANTIAGO)


def _borrar_tenant(db, tenant_id):
    pasos = [
        "DELETE FROM transacciones_financieras WHERE tenant_id = :t",
        "DELETE FROM reservas WHERE tenant_id = :t",
        "DELETE FROM clases WHERE tenant_id = :t",
        "DELETE FROM horarios WHERE tenant_id = :t",
        "DELETE FROM disciplinas WHERE tenant_id = :t",
        "DELETE FROM suscripciones WHERE tenant_id = :t",
        "DELETE FROM planes WHERE tenant_id = :t",
        "DELETE FROM usuarios WHERE tenant_id = :t",
        "DELETE FROM tenants WHERE id = :t",
    ]
    for sql in pasos:
        try:
            db.execute(text(sql), {"t": tenant_id})
        except Exception:
            db.rollback()
    db.commit()


def _escenario(db):
    """Box con una cohorte de prueba de 3 alumnos + una cuenta `es_prueba`.

    * A compra una membresía PAGADA este mes -> convierte.
    * B compra un plan de prueba CON precio simbólico ("Prueba Premium" $1.500):
      NO convierte (la definición 4 lo excluye por nombre).
    * C sigue en prueba.
    * T es una cuenta `es_prueba` con la misma membresía cara: no cuenta en nada.
    """
    suf = uuid.uuid4().hex[:8]
    tenant = _ins_tenant(db, suf)
    coach = _ins_usuario(db, tenant, f"coach.{suf}", rol="coach")
    plan_mensual = _ins_plan(db, tenant, "Plan Mensual", 30000)
    plan_prueba = _ins_plan(db, tenant, "Prueba", 0, comercial=False)
    plan_prueba_premium = _ins_plan(db, tenant, "Prueba Premium", 1500)
    disc = _ins_disciplina(db, tenant, "CrossFit")

    hoy = hoy_santiago()
    inicio_mes = hoy.replace(day=1)
    if hoy.day == 1:
        pytest.skip("El escenario necesita una clase REALIZADA del mes en curso: "
                    "correr este test desde el día 2 del mes.")
    al_a = _ins_usuario(db, tenant, f"a.{suf}")
    al_b = _ins_usuario(db, tenant, f"b.{suf}")
    al_c = _ins_usuario(db, tenant, f"c.{suf}")
    al_t = _ins_usuario(db, tenant, f"t.{suf}", es_prueba=True)

    for alumno in (al_a, al_b, al_c):
        _ins_suscripcion(db, tenant, alumno, plan_prueba,
                         _inicio_dia_chile(inicio_mes),
                         _fin_dia_chile(inicio_mes + timedelta(days=7)))

    subs_a = _ins_suscripcion(db, tenant, al_a, plan_mensual,
                              _inicio_dia_chile(hoy),
                              _fin_dia_chile(hoy + timedelta(days=30)))
    _ins_suscripcion(db, tenant, al_b, plan_prueba_premium,
                     _inicio_dia_chile(hoy),
                     _fin_dia_chile(hoy + timedelta(days=30)))
    subs_t = _ins_suscripcion(db, tenant, al_t, plan_mensual,
                              _inicio_dia_chile(hoy),
                              _fin_dia_chile(hoy + timedelta(days=30)))

    clase_ayer = _ins_clase(db, tenant, disc, coach, hoy - timedelta(days=1))
    clase_manana = _ins_clase(db, tenant, disc, coach, hoy + timedelta(days=1))
    _ins_reserva(db, tenant, clase_ayer, al_a, asistio=True)
    _ins_reserva(db, tenant, clase_ayer, al_t, asistio=True)
    _ins_reserva(db, tenant, clase_ayer, al_b, estado="cancelled")

    _ins_transaccion(db, tenant, "ingreso", "membresia", 30000, hoy,
                     "suscripcion", subs_a)
    _ins_transaccion(db, tenant, "egreso", "planilla", 5000, hoy)
    _ins_transaccion(db, tenant, "ingreso", "membresia", 900000, hoy,
                     "suscripcion", subs_t)
    db.commit()
    return {"tenant": tenant, "suf": suf, "hoy": hoy,
            "alumnos": {"a": al_a, "b": al_b, "c": al_c, "t": al_t}}


@pytest.fixture
def box(db):
    creados = []

    def crear():
        datos = _escenario(db)
        creados.append(datos["tenant"])
        return datos

    yield crear
    db.rollback()
    for tenant in creados:
        _borrar_tenant(db, tenant)


def _cu(tenant_id):
    return {"tenant_id": tenant_id}


def _desglose(db, funcion, tenant, **kwargs):
    return getattr(kpis, funcion)(current_user=_cu(tenant), db=db, **kwargs)


def test_embudo_y_desglose_de_conversion_cuadran(db, box):
    datos = box()
    tenant, hoy = datos["tenant"], datos["hoy"]
    inicio_mes = hoy.replace(day=1)

    embudo = kpis_populate.calcular_embudo_conversion(db, tenant, inicio_mes, hoy)
    assert embudo["alumnos_prueba"] == 3
    assert embudo["alumnos_plan_comprado"] == 1, (
        "un plan de prueba con precio simbólico ('Prueba Premium' $1.500) NO convierte")
    assert embudo["conversion_rate"] == pytest.approx(33.33)
    assert embudo["alumnos_clase_prueba_ejecutada"] == 1

    cohorte = kpis_populate.listar_cohorte_prueba(db, tenant, inicio_mes, hoy)
    assert cohorte["total"] == embudo["alumnos_prueba"]

    desglose = _desglose(db, "desglose_conversion", tenant,
                         periodo="mes", year=hoy.year, month=hoy.month)
    assert desglose["total_cuadre"] == embudo["alumnos_prueba"]
    assert desglose["total_filas"] == embudo["alumnos_prueba"]
    assert sum(1 for f in desglose["filas"]
               if f["estado"] == "Compró plan") == 1

    # La pantalla /admin/alumnos-convertidos usa la MISMA definición y muestra
    # solo la conversión con pago real (A), no la suscripción sin cobro de B.
    convertidos = admin.get_alumnos_convertidos(
        anio=hoy.year, mes=hoy.month, db=db, current_user=_cu(tenant))
    assert convertidos["total"] == embudo["alumnos_plan_comprado"] == 1
    assert len(convertidos["alumnos"]) == 1
    assert convertidos["alumnos"][0]["nombre"] == f"Alumno a.{datos['suf']}"
    assert convertidos["alumnos"][0]["precio_clp"] == 30000


def test_asistencia_ocupacion_y_sus_desgloses_cuadran(db, box):
    datos = box()
    tenant, hoy = datos["tenant"], datos["hoy"]
    inicio_mes = hoy.replace(day=1)

    asistencia = kpis_populate.calcular_asistencia_mes(
        db, tenant, inicio_mes, hoy)
    assert asistencia["asistentes"] == 1, (
        "la asistencia de la cuenta es_prueba no se cuenta")
    assert asistencia["reservas"] == 1
    assert asistencia["asistencia_promedio"] == pytest.approx(100.0)

    ocupacion = metricas.ocupacion_promedio(db, tenant, inicio_mes, hoy)
    assert ocupacion == pytest.approx(10.0)  # 1 asistente / 10 cupo

    actividad = kpis_populate.calcular_actividad_mes(db, tenant, inicio_mes, hoy)
    assert actividad["clases_ejecutadas"] == 1, (
        "la clase de mañana todavía no es realizada")
    assert actividad["asistentes"] == asistencia["asistentes"]
    assert actividad["reservas_confirmadas"] == asistencia["reservas"]

    periodo = {"periodo": "mes", "year": hoy.year, "month": hoy.month}
    assert _desglose(db, "desglose_clases", tenant,
                     **periodo)["total_cuadre"] == actividad["clases_ejecutadas"]
    assert _desglose(db, "desglose_asistencias", tenant,
                     **periodo)["total_cuadre"] == asistencia["asistentes"]
    assert _desglose(db, "desglose_reservas", tenant,
                     **periodo)["total_cuadre"] == asistencia["reservas"]
    assert (_desglose(db, "desglose_ocupacion", tenant, **periodo)["total_cuadre"]
            == pytest.approx(ocupacion))
    assert (_desglose(db, "desglose_asistencia", tenant, **periodo)["total_cuadre"]
            == pytest.approx(asistencia["asistencia_promedio"]))


def test_cancelaciones_cuadran_con_la_tarjeta(db, box):
    datos = box()
    tenant, hoy = datos["tenant"], datos["hoy"]
    inicio_mes = hoy.replace(day=1)

    actividad = kpis_populate.calcular_actividad_mes(db, tenant, inicio_mes, hoy)
    desglose = _desglose(db, "desglose_cancelaciones", tenant,
                         periodo="mes", year=hoy.year, month=hoy.month)

    assert actividad["cancelaciones"] == 1
    assert desglose["total_cuadre"] == actividad["cancelaciones"]
    assert desglose["filas"][0]["alumno"] == f"Alumno b.{datos['suf']}"


def test_plata_cuadra_con_las_metricas_compartidas(db, box):
    import calendar
    datos = box()
    tenant, hoy = datos["tenant"], datos["hoy"]
    inicio_mes = hoy.replace(day=1)
    fin_mes = hoy.replace(day=calendar.monthrange(hoy.year, hoy.month)[1])

    neto = metricas.ingresos_netos(db, tenant, inicio_mes, hoy)
    assert neto == pytest.approx(25000.0), (
        "30.000 de membresía real menos 5.000 de egreso: la membresía de la cuenta "
        "de prueba (900.000) no existe para el BI")

    mes = _desglose(db, "desglose_ingresos", tenant,
                    periodo="mes", year=hoy.year, month=hoy.month)
    assert mes["total_cuadre"] == pytest.approx(neto)
    assert mes["subtotales"]["ingresos_netos_helper"] == pytest.approx(neto)

    dia = _desglose(db, "desglose_ingresos", tenant, periodo="dia", fecha=hoy)
    bruto = (metricas.ingresos_brutos(db, tenant, hoy, hoy)
             + metricas.ventas_bazar(db, tenant, hoy, hoy))
    assert dia["total_cuadre"] == pytest.approx(bruto)
    assert dia["subtotales"]["ingresos_brutos_helper"] == pytest.approx(bruto)

    mrr_fin = metricas.mrr(db, tenant, fin_mes)
    mrr = _desglose(db, "desglose_mrr", tenant, year=hoy.year, month=hoy.month)
    assert mrr["total_cuadre"] == pytest.approx(mrr_fin)
    assert mrr["mrr_helper"] == pytest.approx(mrr_fin)
    nombres = [f["alumno"] for f in mrr["filas"]]
    assert f"Alumno t.{datos['suf']}" not in nombres, (
        "el MRR no puede incluir la membresía de una cuenta de prueba")
    assert "Plan Mensual" in [f["plan"] for f in mrr["filas"]]


def test_alumnos_activos_cuadran_con_el_dashboard(db, box):
    datos = box()
    tenant, hoy = datos["tenant"], datos["hoy"]

    esperado = dashboard_svc.listar_alumnos_activos(
        db, tenant, limite=1000, hoy=hoy)
    desglose = _desglose(db, "desglose_activos", tenant, pagina=1,
                         por_pagina=100)

    assert desglose["total_cuadre"] == esperado["total"]
    assert desglose["total_filas"] == esperado["total"]
    nombres = [f["nombre"] for f in desglose["filas"]]
    assert f"Alumno t.{datos['suf']}" not in nombres, (
        "las cuentas de prueba no aparecen en el padrón activo")


