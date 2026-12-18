"""Recarga automática de planes EXTENDIDOS — integración acotada contra BD TEST.

Cubre (sin tocar producción: falla cerrado si `DATABASE_URL` no es rama TEST):
  * creación del plan extendido (service real) y rechazo de duplicado activo;
  * recarga normal + auditoría (`accion='recarga_ciclo'`, antes/después) e
    idempotencia (doble corrida el mismo día no recarga dos veces);
  * salto de ciclos (avanza `proxima_recarga` hasta el futuro, descuenta
    `recargas_pendientes` por cada ciclo perdido y reinicia las clases una vez);
  * último ciclo y no recargar después del vencimiento;
  * suscripción de plan normal no afectada;
  * no duplicar clases ya reservadas para el ciclo nuevo + créditos nunca
    negativos (`reservadas_en_ciclo` real contra clases/reservas);
  * una suscripción con error no frena las demás.

Cada test crea su propio tenant (sufijo único) y lo borra al final (CASCADE).
Correr:
    cd backend && ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest \
        tests/test_planes_extendidos_recarga_integracion.py -q -rs --noconftest
"""
import sys
import uuid
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.config import is_test_db_url, settings  # noqa: E402
from app.models.auditoria import Auditoria  # noqa: E402
from app.models.clase import Clase  # noqa: E402
from app.models.disciplina import Disciplina  # noqa: E402
from app.models.horario_base import HorarioBase  # noqa: E402
from app.models.plan import Plan  # noqa: E402
from app.models.reserva import Reserva  # noqa: E402
from app.models.suscripcion import Suscripcion  # noqa: E402
from app.models.usuario import RolUsuario, Usuario  # noqa: E402
from app.services import planes_extendidos_service as svc  # noqa: E402
from app.utils.santiago import (  # noqa: E402
    SANTIAGO, fin_de_plan_chile, fin_del_dia_chile,
)

INICIO = datetime(2026, 1, 1, 0, 0, tzinfo=SANTIAGO)
PROX1 = datetime(2026, 1, 31, 0, 0, tzinfo=SANTIAGO)
EXPIRA3 = fin_de_plan_chile(INICIO, 90)     # 2026-04-01 23:59:59 Chile
AHORA1 = PROX1 + timedelta(minutes=5)


def _sufijo():
    return uuid.uuid4().hex[:12]


@pytest.fixture
def db():
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad")
    sesion = SessionLocal()
    yield sesion
    sesion.rollback()
    sesion.close()


@pytest.fixture
def escenario(db):
    """Tenant + plan base + plan extendido (3 meses) del test. Se borra al final."""
    suf = _sufijo()
    tenant_id = db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :p, true, now()) RETURNING id
    """), {"n": f"Box ext {suf}", "s": f"box-ext-{suf}",
           "p": str(uuid.uuid4())}).scalar()
    db.commit()
    base = Plan(
        tenant_id=tenant_id, nombre=f"Plan Mensual {suf}", creditos=12,
        es_ilimitado=False, precio_clp=60000, duracion_dias=30, activo=True,
        es_comercial=True, genero="masculino",
    )
    db.add(base)
    db.commit()
    db.refresh(base)
    extendido = svc.crear_plan_extendido(
        db, tenant_id, plan_base_id=base.id, periodo_meses=3, precio_clp=150000)
    datos = {"tenant_id": tenant_id, "base": base, "extendido": extendido,
             "sufijo": suf, "contador": 0}
    try:
        yield datos
    finally:
        try:
            db.rollback()
            db.execute(text("DELETE FROM tenants WHERE id = :t"),
                       {"t": tenant_id})
            db.commit()
        except Exception as error:  # pragma: no cover
            db.rollback()
            print(f"\n[WARN] no se pudo limpiar el tenant {tenant_id}: {error}\n")


def _alumno(db, esc, nombre="Alumno Ext"):
    esc["contador"] += 1
    n = esc["contador"]
    suf = f"{esc['sufijo']}-{n}"
    alumno = Usuario(
        tenant_id=esc["tenant_id"],
        rut=f"EX{esc['sufijo'][:5]}{n:03d}".upper(),
        nombre=f"{nombre} {n}", correo=f"ext.{suf}@test.local",
        password_hash="x", rol=RolUsuario.alumno, activo=True, estado="activo",
    )
    db.add(alumno)
    db.commit()
    db.refresh(alumno)
    return alumno


def _suscripcion(db, esc, alumno, *, plan=None, total=12, disponibles=5,
                 prox=PROX1, pend=2, expira=EXPIRA3, estado="activo"):
    sus = Suscripcion(
        tenant_id=esc["tenant_id"], usuario_id=alumno.id,
        plan_id=(plan or esc["extendido"]).id, estado=estado,
        creditos_totales=total, creditos_disponibles=disponibles,
        fecha_inicio=INICIO, fecha_expiracion=expira,
        proxima_recarga=prox, recargas_pendientes=pend,
    )
    db.add(sus)
    db.commit()
    db.refresh(sus)
    return sus


def _auditorias_recarga(db, suscripcion_id):
    db.rollback()
    return (
        db.query(Auditoria)
        .filter(Auditoria.entidad == "suscripcion",
                Auditoria.entidad_id == suscripcion_id,
                Auditoria.accion == "UPDATE")
        .order_by(Auditoria.id)
        .all()
    )


def _fila(db, suscripcion_id):
    db.rollback()
    return db.query(Suscripcion).filter(Suscripcion.id == suscripcion_id).one()


def test_crear_plan_extendido_y_rechazar_duplicado_activo(db, escenario):
    ext = escenario["extendido"]
    base = escenario["base"]
    assert ext.nombre.endswith("trimestral")
    assert ext.plan_referencia_id == base.id
    assert ext.periodo_meses == 3
    assert ext.duracion_dias == 90
    assert ext.creditos == 12
    assert ext.genero is None
    assert ext.es_ilimitado is False
    assert ext.precio_clp == 150000
    with pytest.raises(svc.ErrorPlanExtendido) as err:
        svc.crear_plan_extendido(
            db, escenario["tenant_id"], plan_base_id=base.id,
            periodo_meses=3, precio_clp=160000)
    assert err.value.status_code == 409


def test_recarga_normal_audita_e_es_idempotente(db, escenario):
    alumno = _alumno(db, escenario)
    sus = _suscripcion(db, escenario, alumno, total=12, disponibles=3,
                       pend=2, prox=PROX1)
    primera = svc.recargar_planes_extendidos(db, ahora=AHORA1)
    assert primera["recargadas"] == 1 and primera["errores"] == 0

    fila = _fila(db, sus.id)
    assert fila.creditos_disponibles == 12
    assert fila.recargas_pendientes == 1
    assert fila.proxima_recarga == datetime(2026, 3, 2, 0, 0, tzinfo=SANTIAGO)

    auditorias = _auditorias_recarga(db, sus.id)
    assert len(auditorias) == 1
    detalle = auditorias[0].detalle
    assert detalle["accion"] == "recarga_ciclo"
    assert detalle["antes"]["creditos_disponibles"] == 3
    assert detalle["despues"]["creditos_disponibles"] == 12
    assert detalle["despues"]["recargas_pendientes"] == 1
    assert detalle["ciclos_avanzados"] == 1

    # Doble corrida el mismo día: no recarga ni audita de nuevo.
    segunda = svc.recargar_planes_extendidos(db, ahora=AHORA1)
    assert segunda["recargadas"] == 0 and segunda["errores"] == 0
    assert len(_auditorias_recarga(db, sus.id)) == 1


def test_salto_de_ciclos_ultimo_ciclo_y_vencimiento(db, escenario):
    alum1 = _alumno(db, escenario, "Alumno Salto")
    sus1 = _suscripcion(db, escenario, alum1, total=12, disponibles=1,
                        pend=2, prox=PROX1)
    alum2 = _alumno(db, escenario, "Alumno Ultimo")
    sus2 = _suscripcion(db, escenario, alum2, total=8, disponibles=0,
                        pend=1, prox=PROX1)
    alum3 = _alumno(db, escenario, "Alumno Vencido")
    sus3 = _suscripcion(
        db, escenario, alum3, total=8, disponibles=0, pend=2, prox=PROX1,
        expira=fin_del_dia_chile(date(2026, 1, 30)))  # ya vencida en AHORA1

    ahora = datetime(2026, 3, 10, 8, 0, tzinfo=SANTIAGO)
    res = svc.recargar_planes_extendidos(db, ahora=ahora)
    assert res["recargadas"] == 2 and res["errores"] == 0

    f1 = _fila(db, sus1.id)
    assert f1.creditos_disponibles == 12          # reinicio una sola vez
    assert f1.recargas_pendientes == 0             # 2 ciclos consumidos
    assert f1.proxima_recarga == datetime(2026, 4, 1, 0, 0, tzinfo=SANTIAGO)
    det1 = _auditorias_recarga(db, sus1.id)[0].detalle
    assert det1["ciclos_avanzados"] == 2

    f2 = _fila(db, sus2.id)
    assert f2.creditos_disponibles == 8
    assert f2.recargas_pendientes == 0
    assert f2.proxima_recarga == datetime(2026, 3, 2, 0, 0, tzinfo=SANTIAGO)

    f3 = _fila(db, sus3.id)
    assert f3.creditos_disponibles == 0            # expirada: no se toca
    assert f3.recargas_pendientes == 2
    assert _auditorias_recarga(db, sus3.id) == []

    # Después del vencimiento no vuelve a recargar (aunque queden pendientes).
    alum4 = _alumno(db, escenario, "Alumno Post Venc")
    sus4 = _suscripcion(db, escenario, alum4, total=8, disponibles=0,
                        pend=2, prox=PROX1)
    res4 = svc.recargar_planes_extendidos(
        db, ahora=datetime(2026, 4, 2, 0, 5, tzinfo=SANTIAGO))
    assert res4["recargadas"] == 0
    assert _fila(db, sus4.id).recargas_pendientes == 2


def test_suscripcion_de_plan_normal_no_se_afecta(db, escenario):
    alumno = _alumno(db, escenario, "Alumno Normal")
    normal = _suscripcion(
        db, escenario, alumno, plan=escenario["base"], total=12,
        disponibles=4, prox=None, pend=None)
    res = svc.recargar_planes_extendidos(db, ahora=AHORA1)
    assert res["recargadas"] == 0
    fila = _fila(db, normal.id)
    assert fila.creditos_disponibles == 4
    assert fila.proxima_recarga is None
    assert fila.recargas_pendientes is None
    assert _auditorias_recarga(db, normal.id) == []


def test_extendido_ilimitado_se_ignora_sin_error(db, escenario):
    """Un extendido ilimitado (Full) no tiene créditos ni recargas: el cron lo ignora."""
    tid = escenario["tenant_id"]
    suf = escenario["sufijo"]
    base_full = Plan(
        tenant_id=tid, nombre=f"Full {suf}", creditos=0, es_ilimitado=True,
        precio_clp=45000, duracion_dias=30, activo=True, es_comercial=True,
        genero="femenino",
    )
    db.add(base_full)
    db.commit()
    db.refresh(base_full)
    ext_full = svc.crear_plan_extendido(
        db, tid, plan_base_id=base_full.id, periodo_meses=6, precio_clp=240000)
    assert ext_full.es_ilimitado is True
    assert ext_full.creditos is None
    assert ext_full.duracion_dias == 180

    alumno = _alumno(db, escenario, "Alumno Full")
    ilimitado = Suscripcion(
        tenant_id=tid, usuario_id=alumno.id, plan_id=ext_full.id,
        estado="activo", creditos_totales=None, creditos_disponibles=None,
        fecha_inicio=INICIO, fecha_expiracion=fin_de_plan_chile(INICIO, 180),
        proxima_recarga=None, recargas_pendientes=None,
    )
    db.add(ilimitado)
    db.commit()
    db.refresh(ilimitado)

    res = svc.recargar_planes_extendidos(db, ahora=AHORA1)
    assert res["errores"] == 0
    assert all(x["suscripcion_id"] != ilimitado.id for x in res["recargas"])
    fila = _fila(db, ilimitado.id)
    assert fila.creditos_totales is None
    assert fila.creditos_disponibles is None
    assert fila.proxima_recarga is None
    assert fila.recargas_pendientes is None
    assert _auditorias_recarga(db, ilimitado.id) == []


def _clase_en(db, escenario, disciplina, horario, fecha):
    clase = Clase(
        tenant_id=escenario["tenant_id"], horario_base_id=horario.id,
        disciplina_id=disciplina.id, fecha=fecha, hora_inicio=time(8, 0),
        hora_fin=time(9, 0), cupo_maximo=20, asistentes_confirmados=0,
        cancelada=False,
    )
    db.add(clase)
    return clase


def test_recarga_no_duplica_reservas_del_ciclo_nuevo_y_creditos_no_negativos(
        db, escenario):
    alumno = _alumno(db, escenario, "Alumno Reservas")
    sus = _suscripcion(db, escenario, alumno, total=1, disponibles=5,
                       pend=2, prox=PROX1)
    disciplina = Disciplina(
        tenant_id=escenario["tenant_id"],
        nombre=f"Disciplina Ext {escenario['sufijo']}",
        es_open_box=False, requiere_coach=True, activo=True,
    )
    db.add(disciplina)
    db.flush()
    horario = HorarioBase(
        tenant_id=escenario["tenant_id"], disciplina_id=disciplina.id,
        dia_semana=0, hora_inicio=time(8, 0), hora_fin=time(9, 0),
        cupo_maximo=20, activo=True,
    )
    db.add(horario)
    db.flush()
    # Ciclo nuevo que empieza el 31-01: Feb 2 y Feb 3 DENTRO; Mar 5 FUERA.
    c1 = _clase_en(db, escenario, disciplina, horario, date(2026, 2, 2))
    c2 = _clase_en(db, escenario, disciplina, horario, date(2026, 2, 3))
    c3 = _clase_en(db, escenario, disciplina, horario, date(2026, 3, 5))
    db.flush()
    for clase in (c1, c2, c3):
        db.add(Reserva(
            tenant_id=escenario["tenant_id"], clase_id=clase.id,
            alumno_id=alumno.id, suscripcion_id=sus.id, tokens_gastados=1,
            estado="reserved", asistio=False,
        ))
    db.commit()

    assert svc.reservadas_en_ciclo(db, sus, PROX1) == 2

    res = svc.recargar_planes_extendidos(db, ahora=AHORA1)
    assert res["recargadas"] == 1 and res["errores"] == 0
    fila = _fila(db, sus.id)
    assert fila.creditos_disponibles == 0   # 1 clase de cupo - 2 reservadas, nunca negativo
    detalle = _auditorias_recarga(db, sus.id)[0].detalle
    assert detalle["reservadas_en_ciclo"] == 2


def test_una_suscripcion_con_error_no_frena_las_demas(db, escenario, monkeypatch):
    alum1 = _alumno(db, escenario, "Alumno Error")
    sus1 = _suscripcion(db, escenario, alum1, total=12, disponibles=5,
                        pend=2, prox=PROX1)
    alum2 = _alumno(db, escenario, "Alumno OK")
    sus2 = _suscripcion(db, escenario, alum2, total=10, disponibles=2,
                        pend=2, prox=PROX1)

    def reservadas_con_fallo(db_, sus, inicio):
        if sus.id == sus1.id:
            raise RuntimeError("fallo simulado de recarga")
        return 0
    monkeypatch.setattr(svc, "reservadas_en_ciclo", reservadas_con_fallo)

    res = svc.recargar_planes_extendidos(db, ahora=AHORA1)
    assert res["recargadas"] == 1
    assert res["errores"] == 1
    assert res["errores_detalle"][0]["suscripcion_id"] == sus1.id

    f1 = _fila(db, sus1.id)
    assert f1.creditos_disponibles == 5      # falló: rollback completo
    assert f1.recargas_pendientes == 2
    assert f1.proxima_recarga == PROX1
    assert _auditorias_recarga(db, sus1.id) == []

    f2 = _fila(db, sus2.id)
    assert f2.creditos_disponibles == 10     # la otra SÍ se recargó
    assert f2.recargas_pendientes == 1
    assert len(_auditorias_recarga(db, sus2.id)) == 1
