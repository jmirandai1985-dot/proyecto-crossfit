"""Reportes vs KPIs/Dashboard sobre los MISMOS datos. INTEGRACIÓN (TEST).

NO se corre en esta rama: lo ejecuta Jebbus en una ventana aparte.

Fija las decisiones cerradas:
  * cuentas de prueba y planes gratuitos NO cuentan como membresía ni en el
    ranking ni en el histórico;
  * "clases impartidas" y "clases por coach" = `sql_clase_ejecutada` (coinciden
    con "Clases ejecutadas" del Mensual: realizada + >=1 reserva confirmada real);
  * cancelaciones = `listar_cancelaciones` (la misma cifra y desglose de KPIs);
  * alumnosActivos y nuevosAlumnosMes usan las funciones compartidas;
  * los bordes de mes son de CHILE: un alta a las 23:30 del último día cae en su
    mes, y a las 00:30 del día 1 en el mes nuevo;
  * aislamiento entre tenants.

Cada test crea un tenant FRESCO y lo borra en orden de claves foráneas.

    cd backend
    $env:ENVIRONMENT="test"; $env:EMAIL_MODO="noop"
    py -3.12 -m pytest tests/test_reportes_paridad_integracion.py -q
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

from app.api.v1 import kpis_populate  # noqa: E402
from app.api.v1 import reportes  # noqa: E402
from app.services import alumnos_nuevos as alumnos_nuevos_svc  # noqa: E402
from app.services import dashboard_admin as dashboard_svc  # noqa: E402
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
        {"n": f"Box {sufijo}", "s": f"box-{sufijo}".lower(),
         "pub": str(uuid.uuid4())}).scalar()


def _ins_usuario(db, tenant_id, sufijo, rol="alumno", *, es_prueba=False,
                 created_at=None):
    return db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, es_prueba, created_at)
        VALUES (:t, NULL, :nom, :c, 'x', :rol, true, 'activo', :p, :creado)
        RETURNING id"""),
        {"t": tenant_id, "nom": f"{rol.capitalize()} {sufijo}",
         "c": f"{rol}.{sufijo}@t.local", "rol": rol, "p": es_prueba,
         "creado": created_at or ahora_santiago()}).scalar()


def _ins_plan(db, tenant_id, nombre, precio):
    return db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, 20, false, :p, 30, true, true) RETURNING id"""),
        {"t": tenant_id, "n": nombre, "p": precio}).scalar()


def _ins_suscripcion(db, tenant_id, usuario_id, plan_id, inicio, fin):
    return db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion)
        VALUES (:t, :u, :p, 'activo', 20, 20, :ini, :fin) RETURNING id"""),
        {"t": tenant_id, "u": usuario_id, "p": plan_id,
         "ini": inicio, "fin": fin}).scalar()


def _ins_venta_membresia(db, tenant_id, suscripcion_id, monto=30000, fecha=None):
    """Membresía VENDIDA = transacción real de membresía (`membresias_vendidas`)."""
    db.execute(text("""
        INSERT INTO transacciones_financieras
            (tenant_id, tipo, categoria, monto, descripcion, referencia_tipo,
             referencia_id, fecha, created_at)
        VALUES (:t, 'ingreso', 'membresia', :m, 'x', 'suscripcion', :ref,
                :fecha, now())"""),
        {"t": tenant_id, "m": monto, "ref": suscripcion_id,
         "fecha": fecha or hoy_santiago()})


def _ins_disciplina(db, tenant_id, nombre):
    return db.execute(text(
        "INSERT INTO disciplinas (tenant_id, nombre) VALUES (:t, :n) RETURNING id"),
        {"t": tenant_id, "n": nombre}).scalar()


def _ins_horario(db, tenant_id, disciplina_id, fecha, *, cupo=10):
    """Plantilla de horario mínima: `clases.horario_base_id` es NOT NULL.

    Mismo patrón que `tests/asistencia_factory.horario`: día de la semana de la
    fecha de la clase, 09:00-10:00 y el cupo de la clase.
    """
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


def _ins_reserva(db, tenant_id, clase_id, alumno_id, estado="reserved",
                 asistio=False):
    db.execute(text("""
        INSERT INTO reservas (tenant_id, clase_id, alumno_id, asistio,
                              tokens_gastados, estado)
        VALUES (:t, :c, :a, :ok, 0, :e)"""),
        {"t": tenant_id, "c": clase_id, "a": alumno_id, "ok": asistio,
         "e": estado})


def _borrar_tenant(db, tenant_id):
    sub = "(SELECT id FROM usuarios WHERE tenant_id = :t)"
    pasos = [
        "DELETE FROM transacciones_financieras WHERE tenant_id = :t",
        "DELETE FROM pagos WHERE tenant_id = :t",
        "DELETE FROM creditos_referido WHERE tenant_id = :t",
        "DELETE FROM premios_tramo_ciclo WHERE tenant_id = :t",
        f"DELETE FROM referidos_aplicados WHERE usuario_invitador_id IN {sub} "
        f"OR usuario_invitado_id IN {sub}",
        f"DELETE FROM codigos_referido WHERE usuario_id IN {sub}",
        "DELETE FROM tramos_referido WHERE tenant_id = :t",
        "DELETE FROM configuracion_referidos WHERE tenant_id = :t",
        "DELETE FROM reservas WHERE tenant_id = :t",
        "DELETE FROM clases WHERE tenant_id = :t",
        "DELETE FROM horarios WHERE tenant_id = :t",
        "DELETE FROM disciplinas WHERE tenant_id = :t",
        "DELETE FROM suscripciones WHERE tenant_id = :t",
        "DELETE FROM planes WHERE tenant_id = :t",
        f"DELETE FROM notificaciones WHERE alumno_id IN {sub}",
        f"DELETE FROM notificaciones_enviadas WHERE alumno_id IN {sub}",
        "DELETE FROM auditoria WHERE tenant_id = :t",
        "DELETE FROM usuarios WHERE tenant_id = :t",
    ]
    for sql in pasos:
        try:
            db.execute(text(sql), {"t": tenant_id})
        except Exception:
            db.rollback()
    try:
        db.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": tenant_id})
    except Exception:
        db.rollback()
    db.commit()


def _inicio_dia_chile(fecha):
    return datetime.combine(fecha, time(0, 0), tzinfo=SANTIAGO)


def _fin_dia_chile(fecha):
    return datetime.combine(fecha, time(23, 59, 59), tzinfo=SANTIAGO)


def _escenario(db, *, sufijo=None, base=True):
    """Box con coach, plan pagado, 2 alumnos con membresía vigente y 2 clases.

    Una clase de AYER (realizada) con una reserva confirmada (con asistencia) y
    una reserva cancelada, y una clase de MAÑANA (futura) que no debe contarse
    como ejecutada. `base=False` crea sólo el tenant, el coach y el plan.
    """
    suf = sufijo or uuid.uuid4().hex[:8]
    tenant = _ins_tenant(db, suf)
    coach = _ins_usuario(db, tenant, f"coach.{suf}", rol="coach")
    plan = _ins_plan(db, tenant, "Plan Mensual", 30000)
    if not base:
        db.commit()
        return {"tenant": tenant, "suf": suf, "coach": coach, "plan": plan,
                "alumnos": [], "clases": []}
    disc = _ins_disciplina(db, tenant, "CrossFit")
    hoy = hoy_santiago()
    al1 = _ins_usuario(db, tenant, f"al1.{suf}")
    al2 = _ins_usuario(db, tenant, f"al2.{suf}")
    for alumno in (al1, al2):
        suscripcion_id = _ins_suscripcion(
            db, tenant, alumno, plan,
            _inicio_dia_chile(hoy), _fin_dia_chile(hoy + timedelta(days=30)))
        # Cada membresía vendida del mes tiene su transacción real de membresía.
        _ins_venta_membresia(db, tenant, suscripcion_id, monto=30000)
    clase_ayer = _ins_clase(db, tenant, disc, coach, hoy - timedelta(days=1))
    clase_manana = _ins_clase(db, tenant, disc, coach, hoy + timedelta(days=1))
    _ins_reserva(db, tenant, clase_ayer, al1, estado="confirmada", asistio=True)
    _ins_reserva(db, tenant, clase_ayer, al2, estado="cancelada")
    db.commit()
    return {"tenant": tenant, "suf": suf, "coach": coach, "plan": plan,
            "alumnos": [al1, al2], "clases": [clase_ayer, clase_manana]}


@pytest.fixture
def box(db):
    creados = []

    def crear(**kwargs):
        datos = _escenario(db, **kwargs)
        creados.append(datos["tenant"])
        return datos

    yield crear
    db.rollback()
    for tenant in creados:
        _borrar_tenant(db, tenant)


def _reporte(db, tenant_id):
    return reportes.obtener_reportes_analytics(
        tenant_id=tenant_id, db=db, current_user={"tenant_id": tenant_id})


def _mes_actual(historico):
    return next(fila for fila in historico if fila["parcial"])


def _bucket(historico, anio, mes):
    return next(fila for fila in historico
                if (fila["anio"], fila["mes_num"]) == (anio, mes))


def test_reportes_coincide_con_kpis_y_dashboard(db, box):
    datos = box()
    tenant = datos["tenant"]
    hoy = hoy_santiago()
    inicio = reportes._primer_dia_mes(0)
    siguiente = reportes._primer_dia_mes_siguiente(0)
    reporte = _reporte(db, tenant)

    # alumnosActivos: la MISMA función del Dashboard.
    esperado_activos = dashboard_svc.listar_alumnos_activos(
        db, tenant, limite=1, hoy=hoy)["total"]
    assert reporte["alumnosActivos"] == esperado_activos == 2

    # Nuevos del mes: función compartida con días de Chile.
    esperado_nuevos = alumnos_nuevos_svc.contar_alumnos_nuevos(
        db, tenant, inicio, siguiente)
    assert reporte["nuevosAlumnosMes"] == esperado_nuevos == 2

    # Cancelaciones: misma función, misma cifra y mismo desglose que KPIs.
    esperado_cancel = kpis_populate.listar_cancelaciones(db, tenant, inicio, hoy)
    actividad = kpis_populate.calcular_actividad_mes(db, tenant, inicio, hoy)
    assert len(esperado_cancel) == 1
    assert reporte["cancelacionesMes"] == actividad["cancelaciones"] == 1
    assert reporte["cancelacionesDetalle"] == esperado_cancel
    assert reporte["cancelacionesDetalle"][0]["disciplina"] == "CrossFit"

    # Clases: impartidas == "Clases ejecutadas" del Mensual (sólo la de ayer).
    assert actividad["clases_ejecutadas"] == 1
    assert reporte["clasesImpartidas"] == actividad["clases_ejecutadas"]
    assert sum(c["clases"] for c in reporte["clasesPorCoach"]) == 1

    # Membresías: detalle, ranking e histórico comparten la definición.
    assert reporte["totalSuscripcionesMes"] == 2
    assert len(reporte["suscripcionesMes"]) == 2
    assert sum(p["altas"] for p in reporte["planesMasVendidos"]) == 2
    assert reporte["planesMasVendidos"][0]["plan_nombre"] == "Plan Mensual"
    assert _mes_actual(reporte["historicoMembresias"])["membresias"] == 2


def test_cuenta_de_prueba_con_plan_pagado_no_cuenta(db, box):
    datos = box()
    tenant = datos["tenant"]
    suf = datos["suf"]
    hoy = hoy_santiago()
    prueba = _ins_usuario(db, tenant, f"prueba.{suf}", es_prueba=True)
    suscripcion_prueba = _ins_suscripcion(
        db, tenant, prueba, datos["plan"],
        _inicio_dia_chile(hoy), _fin_dia_chile(hoy + timedelta(days=30)))
    # Aunque tenga su transacción de membresía, la cuenta es_prueba NO es venta.
    _ins_venta_membresia(db, tenant, suscripcion_prueba, monto=30000)
    _ins_reserva(db, tenant, datos["clases"][0], prueba, estado="cancelada")
    db.commit()

    reporte = _reporte(db, tenant)
    assert reporte["totalSuscripcionesMes"] == 2, (
        "la membresía de una cuenta de prueba no es una venta")
    assert sum(p["altas"] for p in reporte["planesMasVendidos"]) == 2
    assert _mes_actual(reporte["historicoMembresias"])["membresias"] == 2
    assert reporte["alumnosActivos"] == 2
    assert reporte["cancelacionesMes"] == 1, (
        "la reserva cancelada de la cuenta de prueba no es una cancelación")


def test_suscripcion_gratuita_no_es_membresia(db, box):
    datos = box()
    tenant = datos["tenant"]
    suf = datos["suf"]
    hoy = hoy_santiago()
    plan_gratis = _ins_plan(db, tenant, "Prueba", 0)
    alumno = _ins_usuario(db, tenant, f"gratis.{suf}")
    _ins_suscripcion(db, tenant, alumno, plan_gratis,
                     _inicio_dia_chile(hoy),
                     _fin_dia_chile(hoy + timedelta(days=7)))
    db.commit()

    reporte = _reporte(db, tenant)
    assert reporte["totalSuscripcionesMes"] == 2
    nombres = [p["plan_nombre"] for p in reporte["planesMasVendidos"]]
    assert "Prueba" not in nombres
    assert _mes_actual(reporte["historicoMembresias"])["membresias"] == 2


def test_borde_de_mes_en_chile_2330_cuenta_en_su_mes(db, box):
    """23:30 CLT del último día pertenece a ese mes; 00:30 del día 1 al nuevo."""
    datos = box(base=False)
    tenant = datos["tenant"]
    suf = datos["suf"]
    inicio_actual = reportes._primer_dia_mes(0)
    inicio_siguiente = reportes._primer_dia_mes_siguiente(0)
    inicio_anterior = reportes._primer_dia_mes(-1)
    ultimo_anterior = inicio_actual - timedelta(days=1)

    creado_2330 = datetime.combine(ultimo_anterior, time(23, 30), tzinfo=SANTIAGO)
    creado_0030 = datetime.combine(inicio_actual, time(0, 30), tzinfo=SANTIAGO)

    borde_anterior = _ins_usuario(db, tenant, f"borde.a.{suf}",
                                  created_at=creado_2330)
    borde_actual = _ins_usuario(db, tenant, f"borde.b.{suf}",
                                created_at=creado_0030)
    for alumno, inicio in ((borde_anterior, creado_2330),
                           (borde_actual, creado_0030)):
        suscripcion_id = _ins_suscripcion(
            db, tenant, alumno, datos["plan"], inicio,
            _fin_dia_chile(inicio_actual + timedelta(days=30)))
        # La fecha de la transacción es el DÍA CHILENO del alta (DATE).
        _ins_venta_membresia(db, tenant, suscripcion_id, monto=30000,
                             fecha=inicio.date())
    db.commit()

    # El alta de las 23:30 del último día es del mes ANTERIOR, no del actual.
    assert alumnos_nuevos_svc.contar_alumnos_nuevos(
        db, tenant, inicio_anterior, inicio_actual) == 1
    assert alumnos_nuevos_svc.contar_alumnos_nuevos(
        db, tenant, inicio_actual, inicio_siguiente) == 1

    reporte = _reporte(db, tenant)
    assert reporte["nuevosAlumnosMes"] == 1, (
        "el alta de las 23:30 del último día no puede caer en el mes siguiente")
    anterior = _bucket(reporte["historicoMembresias"],
                       inicio_anterior.year, inicio_anterior.month)
    assert anterior["membresias"] == 1, (
        "la membresía de las 23:30 del último día cuenta en su mes")
    assert _mes_actual(reporte["historicoMembresias"])["membresias"] == 1


def test_aislamiento_entre_tenants(db, box):
    uno = box()
    dos = box()
    hoy = hoy_santiago()

    reporte_uno = _reporte(db, uno["tenant"])
    reporte_dos = _reporte(db, dos["tenant"])
    assert reporte_uno["alumnosActivos"] == reporte_dos["alumnosActivos"] == 2
    assert reporte_uno["totalSuscripcionesMes"] == 2
    assert reporte_dos["totalSuscripcionesMes"] == 2

    plan_anual = _ins_plan(db, dos["tenant"], "Plan Anual", 200000)
    alumno = _ins_usuario(db, dos["tenant"], f"al3.{dos['suf']}")
    suscripcion_id = _ins_suscripcion(
        db, dos["tenant"], alumno, plan_anual,
        _inicio_dia_chile(hoy), _fin_dia_chile(hoy + timedelta(days=365)))
    _ins_venta_membresia(db, dos["tenant"], suscripcion_id, monto=200000)
    db.commit()

    reporte_uno = _reporte(db, uno["tenant"])
    reporte_dos = _reporte(db, dos["tenant"])
    assert reporte_uno["totalSuscripcionesMes"] == 2
    assert reporte_dos["totalSuscripcionesMes"] == 3
    assert reporte_uno["alumnosActivos"] == 2
    assert reporte_dos["alumnosActivos"] == 3
    nombres_uno = [p["plan_nombre"] for p in reporte_uno["planesMasVendidos"]]
    nombres_dos = [p["plan_nombre"] for p in reporte_dos["planesMasVendidos"]]
    assert "Plan Anual" not in nombres_uno
    assert "Plan Anual" in nombres_dos
