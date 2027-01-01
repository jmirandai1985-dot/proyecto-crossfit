"""Historial del alumno (servicio): las reglas del panel, con un caso armado a mano.

Por qué existe este archivo
---------------------------
El panel del Historial es el ÚNICO lugar donde el alumno y el box ven sus números juntos
(asistencia, plata, membresías, RMs). Este test fija esas reglas y, sobre todo, el dinero de
las cancelaciones:

  A. PURAS (sin BD): los 5 estados de una reserva, el margen de cancelación (30 min desde
     el 2026-12-22; 6 h antes de esa fecha), "mes con plan", el
     dinero de las transacciones (lo cobrado vs. el precio de lista), la paginación y el menú
     de secciones. Es lo que no puede cambiar sin un negocio distinto.
  B. SECCIONES contra TEST (in-process): la envoltura, el paginado, que `rms` devuelva LO MISMO
     que `rms_service` y que la privacidad del alumno (`incluir_privado=False`) no exponga la
     gestión del box.
  C. CASO ARMADO (escribe y RESTAURA): un alumno temporal con dos membresías que cuentan (una
     vencida y una vigente) y una que no (pendiente), sus transacciones reales (la vencida
     cobrada al precio de lista y con una devolución anotada; la vigente con descuento), un
     pedido del Bazar validado y uno pendiente, las 5 formas de una reserva y una clase
     suspendida por el box. Fija el total pagado, el % de asistencia (la cancelación TARDE
     cuenta como falta) y el promedio semanal, y compara "mes con plan" contra el predicado SQL
     compartido (`sql_suscripcion_vigente`). Al final borra todo lo que creó.
  D. SUSCRIPCIÓN SIN `fecha_inicio` (regresión del bug de prod del 2026-10-08): un alumno cuya
     membresía de prueba tiene `fecha_inicio` NULL —así la dejaba el alta del landing— no puede
     tumbar NINGUNA de las 7 secciones del panel: el inicio real de esa membresía es su
     `created_at`. También fija que el 500 no era "no hay filas" (un alumno vacío siempre
     respondió bien) ni el orden: la fila sin fecha es la MÁS VIEJA, no la más nueva.

No usa el servidor: habla con la MISMA rama TEST por `SessionLocal` (igual que la parte
in-process de `test_bi_mrr_vivo.py`). El guard `is_test_db_url` falla CERRADO: si el proceso no
está apuntando a TEST (o sea, si no definiste `ENVIRONMENT=test`), no corre nada.

Correr:
    ENVIRONMENT=test py -3.12 -m pytest tests/test_historial_alumno_service.py -q
"""
import json
import re
import sys
import uuid
from datetime import date, datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Query, Session

_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.services import historial_alumno_service as svc          # noqa: E402
from app.utils.santiago import SANTIAGO                            # noqa: E402

TENANT_ID = 1
ALUMNO_ID = 999          # alumno del seed de TEST (el mismo id que usa el resto de la suite)


@pytest.fixture(scope="module")
def db():
    """Sesión contra la MISMA rama TEST que ve la API (falla cerrado)."""
    from app.core.config import is_test_db_url, settings
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad "
                    "(define ENVIRONMENT=test / revisa .env.test)")
    print("\n[OK] base de datos de TEST confirmada\n")
    session = SessionLocal()
    yield session
    session.close()


# ── Helpers de objetos en memoria (parte A) ───────────────────────────────────
def _clase(fecha, hora_inicio, cancelada=False, clase_id=1):
    return SimpleNamespace(id=clase_id, fecha=fecha, hora_inicio=hora_inicio,
                           hora_fin=hora_inicio, cancelada=cancelada)


def _reserva(estado="confirmada", asistio=False, updated_at=None, reserva_id=9):
    return SimpleNamespace(id=reserva_id, estado=estado, asistio=asistio,
                           updated_at=updated_at, tokens_gastados=1)


def _suscripcion(inicio: date, fin: date, estado="activo"):
    return SimpleNamespace(
        id=1, plan_id=1,
        estado=estado,
        fecha_inicio=datetime.combine(inicio, time(12, 0), tzinfo=SANTIAGO),
        fecha_expiracion=datetime.combine(fin, time(12, 0), tzinfo=SANTIAGO),
    )


# ══════════════════════════════════════════════════════════════════════════════
# A. Reglas puras (sin BD)
# ══════════════════════════════════════════════════════════════════════════════
def test_a1_los_5_estados_de_una_reserva():
    """asistio / falto / reservada / cancelada / cancelada_tarde, cada uno con su caso."""
    ahora = datetime(2026, 3, 10, 12, 0, tzinfo=SANTIAGO)
    pasada = _clase(date(2026, 3, 9), time(19, 0))
    futura = _clase(date(2026, 3, 11), time(19, 0))

    assert svc.estado_asistencia(_reserva(asistio=True), pasada, ahora) == "asistio"
    assert svc.estado_asistencia(_reserva(), pasada, ahora) == "falto"
    assert svc.estado_asistencia(_reserva(), futura, ahora) == "reservada"

    # Cancelada con 10 h de margen: a tiempo (el crédito vuelve).
    hace_10h = datetime(2026, 3, 9, 9, 0, tzinfo=SANTIAGO)
    assert svc.estado_asistencia(
        _reserva(estado="cancelled", updated_at=hace_10h), pasada, ahora) == "cancelada"

    # Cancelada 2 h antes del inicio: TARDE (el crédito se gastó).
    assert svc.estado_asistencia(
        _reserva(estado="cancelled", updated_at=datetime(2026, 3, 9, 17, 0, tzinfo=SANTIAGO)),
        pasada, ahora) == "cancelada_tarde"

    # Las DOS formas de "cancelada" del sistema (el enum viejo y la que escribe la app).
    for estado in ("cancelled", "cancelada"):
        assert svc.estado_asistencia(
            _reserva(estado=estado, updated_at=hace_10h), pasada, ahora) == "cancelada"

    # Sin timestamp de cancelación no se inventa "tarde".
    assert svc.estado_asistencia(
        _reserva(estado="cancelled", updated_at=None), pasada, ahora) == "cancelada"

    # Una variante desconocida NO es cancelación (criterio exacto de shared.estados): la clase
    # ya pasó y no asistió => falto.
    assert svc.estado_asistencia(_reserva(estado="cancelled_x"), pasada, ahora) == "falto"


def test_a2_el_limite_de_la_cancelacion_tardia_son_6_horas():
    """Regla ANTERIOR (clase de marzo 2026, antes de la vigencia): el corte son las 6 h.

    A las 6 h exactas todavía es "a tiempo"; un minuto después, "tarde". Desde el
    2026-12-22 00:00 el corte son 30 minutos (ver `test_cancelacion_regla_minutos.py`).
    """
    inicio = datetime(2026, 3, 10, 19, 0, tzinfo=SANTIAGO)
    clase = _clase(inicio.date(), inicio.time())

    exacto = _reserva(estado="cancelled", updated_at=inicio - timedelta(hours=6))
    un_minuto_tarde = _reserva(estado="cancelled",
                               updated_at=inicio - timedelta(hours=6) + timedelta(minutes=1))

    assert svc.estado_asistencia(exacto, clase) == "cancelada"
    assert svc.estado_asistencia(un_minuto_tarde, clase) == "cancelada_tarde"


def test_a3_el_umbral_vive_en_un_solo_lugar():
    """Guard de divergencia: el margen de cancelación NO se copia en cada pantalla.

    1. `shared.reglas_cancelacion` (30 minutos desde el 2026-12-22 00:00 de Chile;
       6 horas para lo cancelado antes de esa fecha);
    2. el historial del alumno importa de ahí `minutos_limite`;
    3. `maintenance/mantenimiento_cloud.py` (A.3) usa los MISMOS valores en su SQL;
    4. `DELETE /reservas/{id}` pasa `minutos_limite(ahora)` al reembolso y
       `reembolsar_credito_reserva` decide con ese límite;
    5. el seed anual conserva las 6 h: son datos históricos y no se reinterpretan.
    """
    from maintenance import mantenimiento_cloud as men
    from shared import reglas_cancelacion as reglas

    reservas = (_BACKEND / "app" / "api" / "v1" / "reservas.py").read_text(encoding="utf-8-sig")
    servicio = (_BACKEND / "app" / "services" / "reservas_service.py").read_text(
        encoding="utf-8-sig")
    seed = (_BACKEND / "scripts" / "seed_anual_prod.py").read_text(encoding="utf-8-sig")

    assert reglas.MINUTOS_LIMITE_NUEVO == 30
    assert reglas.MINUTOS_LIMITE_ANTERIOR == 360
    assert svc.minutos_limite is reglas.minutos_limite, "el historial copió el umbral"
    assert men.MINUTOS_LIMITE_NUEVO == reglas.MINUTOS_LIMITE_NUEVO, "A.3 cambió el umbral nuevo"
    assert men.MINUTOS_LIMITE_ANTERIOR == reglas.MINUTOS_LIMITE_ANTERIOR, "A.3 cambió el umbral viejo"
    assert "minutos_limite(ahora)" in reservas, "el DELETE no usa la regla compartida"
    assert "minutos_limite=limite_minutos" in reservas, "el DELETE no pasa el límite al reembolso"
    assert "minutos_restantes >= minutos_limite" in servicio, "el reembolso no usa el límite"
    assert re.search(r"^HORAS_DEVOLUCION\s*=\s*6\b", seed, re.M), "el seed cambió su umbral"


def test_a4_mes_con_plan_lo_deciden_las_fechas_y_el_estado():
    """`suscripcion_del_mes`: espejo en Python de `sql_suscripcion_vigente`."""
    a_caballo = _suscripcion(date(2026, 2, 20), date(2026, 3, 20))

    assert svc.suscripcion_del_mes([a_caballo], 2026, 3) is not None
    assert svc.suscripcion_del_mes([a_caballo], 2026, 4) is None        # dejó de cubrir

    # Los bordes del mes cuentan (comparación inclusiva, como el SQL).
    assert svc.suscripcion_del_mes([_suscripcion(date(2026, 3, 31), date(2026, 6, 1))],
                                   2026, 3) is not None
    assert svc.suscripcion_del_mes([_suscripcion(date(2026, 1, 1), date(2026, 3, 1))],
                                   2026, 3) is not None
    assert svc.suscripcion_del_mes([_suscripcion(date(2026, 1, 1), date(2026, 2, 28))],
                                   2026, 3) is None

    # Lo que NUNCA estuvo vigente no cubre un mes, aunque sus fechas caigan adentro.
    for estado in ("pendiente", "rechazado"):
        assert svc.suscripcion_del_mes(
            [_suscripcion(date(2026, 3, 1), date(2026, 3, 30), estado=estado)], 2026, 3) is None
    # Y una liquidada ("vencido") SÍ cubre los meses en los que estuvo vigente.
    assert svc.suscripcion_del_mes(
        [_suscripcion(date(2026, 2, 1), date(2026, 4, 5), estado="vencido")], 2026, 3) is not None

    # Dos planes en el mismo mes: gana el que empezó más tarde (cubrió más días del mes).
    primero = _suscripcion(date(2026, 3, 1), date(2026, 3, 31))
    segundo = _suscripcion(date(2026, 3, 20), date(2026, 4, 20))
    assert svc.suscripcion_del_mes([primero, segundo], 2026, 3) is segundo


def test_a5_el_menu_de_secciones_anuncia_las_7_y_ninguna_reservada():
    """El menú lista las 7 secciones, todas disponibles y sin motivo.

    Ni `beneficios` (F2 de Fidelización) ni `bazar` (detalle de pedidos) están reservadas:
    la sección se anuncia cuando tiene contenido, y las dos lo tienen.
    """
    secciones = svc.secciones_disponibles()

    assert [s["id"] for s in secciones] == ["resumen", "asistencia", "pagos",
                                            "membresias", "bazar", "rms", "beneficios"]
    assert all(s["disponible"] is True and s["motivo"] is None for s in secciones)
    assert svc.SECCIONES_RESERVADAS == ()
    assert svc.normalizar_seccion("beneficios") == "beneficios"


def test_a6_paginado_y_seccion_normalizada():
    items = list(range(1, 26))
    pag = svc._paginado(items, 2, 10)
    assert pag["items"] == list(range(11, 21)) and pag["paginas"] == 3 and pag["total"] == 25

    # Una página fuera de rango devuelve vacío, no rompe.
    assert svc._paginado(items, 9, 10)["items"] == []
    assert svc.normalizar_seccion("no_existe") == svc.DEFAULT_SECCION
    assert svc.normalizar_seccion("pagos") == "pagos"


def test_a7_lo_cobrado_son_las_transacciones_no_el_precio_de_lista():
    """Regla 4, en puro: ingreso suma, devolución resta y un tipo raro no mueve la aguja."""
    def tx(tipo, monto):
        return SimpleNamespace(tipo=tipo, monto=monto)

    # Una membresía sin transacciones se cobró $0 (no el precio de lista del plan).
    assert svc.monto_cobrado([]) == 0
    assert svc.monto_cobrado([tx("ingreso", 33000)]) == 33000
    # Un descuento es un ingreso MENOR: el número sale de la transacción, no del plan.
    assert svc.monto_cobrado([tx("ingreso", 28000)]) == 28000
    # Devolución (egreso) y renovación (dos ingresos) del mismo mes.
    assert svc.monto_cobrado([tx("ingreso", 33000), tx("egreso", 3000)]) == 30000
    assert svc.monto_cobrado([tx("ingreso", 20000), tx("ingreso", 15000)]) == 35000
    # Un tipo desconocido se ignora y un monto NULL no rompe el cálculo.
    assert svc.monto_cobrado([tx("ajuste", 999), tx("ingreso", None)]) == 0
    assert (svc.signo_transaccion("ingreso"), svc.signo_transaccion("egreso"),
            svc.signo_transaccion("otro")) == (1, -1, 0)


# ══════════════════════════════════════════════════════════════════════════════
# B. Las secciones contra TEST (in-process, sólo lectura)
# ══════════════════════════════════════════════════════════════════════════════
@pytest.fixture(scope="module")
def alumno_test(db):
    """Un alumno real de TEST (se prefiere el del seed). Se omite si la rama no tiene."""
    fila = db.execute(text(
        "SELECT id FROM usuarios WHERE tenant_id = :t AND rol = 'alumno' "
        "ORDER BY (id = :preferido) DESC, id LIMIT 1"),
        {"t": TENANT_ID, "preferido": ALUMNO_ID}).first()
    if fila is None:
        pytest.skip("TEST no tiene alumnos")
    return int(fila[0])


def test_b1_la_envoltura_es_la_misma_en_las_7_secciones(db, alumno_test):
    for seccion in ("resumen", "asistencia", "pagos", "membresias", "bazar", "rms",
                    "beneficios"):
        panel = svc.panel(db, alumno_test, TENANT_ID, seccion=seccion)

        assert set(panel) == {"alumno", "seccion", "secciones", "incluye_privado", "datos"}
        assert panel["seccion"] == seccion
        assert panel["alumno"]["id"] == alumno_test
        # Las 7 secciones existen Y se anuncian (las últimas en llegar fueron `beneficios`, F2,
        # y `bazar`, el detalle de pedidos).
        assert len(panel["secciones"]) == 7
        assert isinstance(panel["datos"], dict)


def test_b2_alumno_inexistente_y_seccion_desconocida(db, alumno_test):
    assert svc.panel(db, 999_999_999, TENANT_ID, seccion="asistencia") is None
    # El tenant del token manda: el mismo id en OTRO tenant no existe.
    assert svc.panel(db, alumno_test, 999_999) is None
    assert svc.panel(db, alumno_test, TENANT_ID, seccion="no_existe")["seccion"] == "resumen"


def test_b3_asistencia_suma_los_5_estados_y_el_pct_no_se_sale_de_rango(db, alumno_test):
    datos = svc.panel(db, alumno_test, TENANT_ID, seccion="asistencia")["datos"]
    totales = datos["totales"]

    assert totales["total"] == sum(totales[e] for e in svc.ESTADOS_ASISTENCIA)
    assert totales["cuentan"] == sum(totales[e] for e in svc.ESTADOS_QUE_CUENTAN)
    assert 0 <= totales["pct_asistencia"] <= 100
    assert datos["paginado"]["total"] == totales["total"]
    assert len(datos["por_mes"]) <= svc.MESES_EN_PAYLOAD
    for item in datos["items"]:
        assert item["estado_asistencia"] in svc.ESTADOS_ASISTENCIA


def test_b4_pagos_cuadra_y_rms_es_el_mismo_que_rms_service(db, alumno_test):
    from app.services.rms_service import CAMPOS_SCHEMA, mejor_rm_por_movimiento

    pagos = svc.panel(db, alumno_test, TENANT_ID, seccion="pagos")["datos"]
    totales = pagos["totales"]
    assert totales["total_clp"] == totales["membresias_clp"] + totales["bazar_clp"]
    assert sum(a["total"] for a in pagos["por_anio"]) == totales["total_clp"]

    del_servicio = mejor_rm_por_movimiento(db, alumno_test, TENANT_ID)
    rms = svc.panel(db, alumno_test, TENANT_ID, seccion="rms", por_pagina=100)["datos"]

    assert rms["totales"]["movimientos"] == len(del_servicio)
    assert ([i["id"] for i in rms["items"]]
            == [r["id"] for r in del_servicio[:100]]), "la sección rms divergió del servicio"
    for item in rms["items"]:
        assert set(CAMPOS_SCHEMA).issubset(set(item))


def test_b5_membresias_cuadra_y_beneficios_tiene_su_seccion(db, alumno_test):
    datos = svc.panel(db, alumno_test, TENANT_ID, seccion="membresias")["datos"]
    resumen = datos["resumen"]

    assert resumen["meses_con_plan"] + resumen["meses_sin_plan"] == resumen["meses_como_alumno"]
    assert datos["paginado"]["total"] == resumen["meses_como_alumno"]

    # La sección de beneficios está ABIERTA (F2) y devuelve la misma envoltura que las demás: el
    # alumno de prueba no tiene regalos, así que la lista viene vacía con sus totales en cero.
    beneficios = svc.panel(db, alumno_test, TENANT_ID, seccion="beneficios")["datos"]
    assert beneficios["disponible"] is True and beneficios["motivo"] is None
    assert set(beneficios["totales"]) == {"total", "vigentes", "usados", "vencidos", "anulados"}
    assert beneficios["totales"]["total"] == len(beneficios["items"])


def test_b6_la_gestion_del_box_no_viaja_al_alumno(db, alumno_test):
    de_staff = svc.panel(db, alumno_test, TENANT_ID, seccion="resumen", incluir_privado=True)
    del_alumno = svc.panel(db, alumno_test, TENANT_ID, seccion="resumen", incluir_privado=False)

    assert de_staff["incluye_privado"] is True
    assert del_alumno["incluye_privado"] is False
    assert "gestion" in de_staff["datos"]
    assert "gestion" not in del_alumno["datos"]
    # Lo demás es idéntico: la privacidad no cambia ningún número del alumno.
    assert del_alumno["datos"]["asistencia"] == de_staff["datos"]["asistencia"]
    assert del_alumno["datos"]["pagos"] == de_staff["datos"]["pagos"]


# ══════════════════════════════════════════════════════════════════════════════
# C. Caso armado (escribe en TEST y RESTAURA al final)
# ══════════════════════════════════════════════════════════════════════════════
PRECIO_PLAN = 33000            # precio de lista del plan del caso armado
COBRADO_VIGENTE = 28000        # la membresía vigente se cobró CON descuento
DEVOLUCION_VENCIDA = 3000      # a la vencida se le anotó una devolución (egreso)
COBRADO_VENCIDA = PRECIO_PLAN - DEVOLUCION_VENCIDA
COBRADO_MEMBRESIAS = COBRADO_VENCIDA + COBRADO_VIGENTE
# 2026-12: `totales.descuentos_clp` suma SOLO los descuentos REALES del objeto
# uniforme (el `descuento_clp` del Pago de cada membresía). La devolución de la
# vencida es un egreso, no un descuento; y una membresía SIN Pago no suma nada.
DESCUENTOS = PRECIO_PLAN - COBRADO_VIGENTE
BAZAR_VALIDADO = 12500
BAZAR_PENDIENTE = 9999


def _mes_menos(anio: int, mes: int, k: int) -> tuple:
    """`(anio, mes)` de k meses antes (k >= 0)."""
    total = anio * 12 + (mes - 1) - k
    return total // 12, total % 12 + 1


@pytest.fixture
def escenario(db):
    """Alumno temporal con membresías, pedidos, las 5 reservas y una clase suspendida.

    Escribe en TEST y BORRA todo al salir (en orden inverso). Se omite si la rama no tiene
    horario base / disciplina / producto: no se inventan catálogos.
    """
    from app.utils.santiago import hoy_santiago

    hoy = hoy_santiago()
    horario = db.execute(text("SELECT id FROM horarios WHERE tenant_id = :t ORDER BY id LIMIT 1"),
                         {"t": TENANT_ID}).scalar()
    disciplina = db.execute(text("SELECT id FROM disciplinas WHERE tenant_id = :t "
                                 "ORDER BY id LIMIT 1"), {"t": TENANT_ID}).scalar()
    producto = db.execute(text("SELECT id FROM productos WHERE tenant_id = :t "
                               "ORDER BY id LIMIT 1"), {"t": TENANT_ID}).scalar()
    if not (horario and disciplina and producto):
        pytest.skip("TEST no tiene horario base / disciplina / producto para el caso armado")

    clases, alumno_id, plan_id, suscripciones_ids = [], None, None, []
    sufijo = f"{datetime.now():%Y%m%d%H%M%S}"
    mes_actual = (hoy.year, hoy.month)
    mes_2atras = _mes_menos(*mes_actual, 2)
    primero_m2, ultimo_m2 = svc._rango_mes(*mes_2atras)

    def _clase(dias, cancelada=False):
        return db.execute(text("""
            INSERT INTO clases (tenant_id, horario_base_id, disciplina_id, fecha, hora_inicio,
                                hora_fin, cupo_maximo, cupo_original, asistentes_confirmados,
                                cancelada)
            VALUES (:t, :h, :d, :f, '03:00', '04:00', 16, 16, 0, :c) RETURNING id"""),
            {"t": TENANT_ID, "h": horario, "d": disciplina,
             "f": hoy + timedelta(days=dias), "c": cancelada}).scalar()

    try:
        alumno_id = db.execute(text("""
            INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol, activo,
                                  estado, created_at)
            VALUES (:t, :r, 'Alumno Historial TEST', :c, 'x', 'alumno', true, 'activo', :alta)
            RETURNING id"""),
            {"t": TENANT_ID, "r": f"99{sufijo[-8:]}-9", "c": f"historial.{sufijo}@test.local",
             "alta": datetime.combine(hoy - timedelta(days=56), time(12, 0), tzinfo=SANTIAGO)}
        ).scalar()

        plan_id = db.execute(text("""
            INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                                duracion_dias, activo)
            VALUES (:t, :n, 12, false, :p, 30, true) RETURNING id"""),
            {"t": TENANT_ID, "n": f"Plan Historial TEST {sufijo}", "p": PRECIO_PLAN}).scalar()

        # Membresías: una VENCIDA en el mes de hace dos meses, una VIGENTE en el mes en curso
        # (el mes pasado queda SIN plan: el caso cubre el hueco) y una PENDIENTE, que nunca
        # contó. Fechas ancladas a MESES y no a "hoy - N días" para que el resultado no dependa
        # del día del mes en que se corra el test.
        for desde, hasta, estado in (
            (primero_m2, ultimo_m2, "vencido"),
            (date(mes_actual[0], mes_actual[1], 1), hoy + timedelta(days=10), "activo"),
            (hoy - timedelta(days=5), hoy + timedelta(days=25), "pendiente"),
        ):
            suscripciones_ids.append(db.execute(text("""
                INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                           creditos_totales, creditos_disponibles,
                                           fecha_inicio, fecha_expiracion)
                VALUES (:t, :u, :p, CAST(:e AS estado_suscripcion), 12, 3, :i, :f)
                RETURNING id"""),
                {"t": TENANT_ID, "u": alumno_id, "p": plan_id, "e": estado,
                 "i": datetime.combine(desde, time(12, 0), tzinfo=SANTIAGO),
                 "f": datetime.combine(hasta, time(12, 0), tzinfo=SANTIAGO)}).scalar())

        # El dinero que entró (regla 4): la VENCIDA se cobró al precio de lista y después se le
        # anotó una devolución; la VIGENTE se cobró con descuento; la PENDIENTE no tiene NINGUNA
        # transacción porque nunca se cobró. Este es el caso que el precio de lista no puede
        # representar.
        for indice, monto, tipo in ((0, PRECIO_PLAN, "ingreso"),
                                    (0, DEVOLUCION_VENCIDA, "egreso"),
                                    (1, COBRADO_VIGENTE, "ingreso")):
            db.execute(text("""
                INSERT INTO transacciones_financieras (tenant_id, tipo, categoria, monto,
                                                       descripcion, referencia_tipo,
                                                       referencia_id, fecha)
                VALUES (:t, :tp, 'membresia', :m, 'Cobro caso armado del historial',
                        'suscripcion', :r, :f)"""),
                {"t": TENANT_ID, "tp": tipo, "m": monto, "r": suscripciones_ids[indice],
                 "f": hoy - timedelta(days=30)})

        # 2026-12: el objeto de descuento de cada membresía se arma desde su `Pago`
        # (no desde la resta lista - transacciones). La VENCIDA tiene su Pago al
        # precio de lista (la devolución NO es un descuento); la VIGENTE, un cobro
        # manual con descuento; la PENDIENTE no tiene Pago (sin cobro).
        for indice, monto, lista, descuento in ((0, PRECIO_PLAN, PRECIO_PLAN, 0),
                                                (1, COBRADO_VIGENTE, PRECIO_PLAN,
                                                 PRECIO_PLAN - COBRADO_VIGENTE)):
            db.execute(text("""
                INSERT INTO pagos (tenant_id, usuario_id, concepto, referencia_tipo,
                                   referencia_id, monto_clp, estado, proveedor, origen,
                                   metodo_pago, tipo_pago, estado_detalle,
                                   external_reference, precio_lista_clp, descuento_clp,
                                   pagado_en, detalle_json)
                VALUES (:t, :u, 'membresia', 'suscripcion', :r, :m, 'aprobado',
                        'manual_admin', 'manual_admin', 'transferencia', 'transferencia',
                        'manual_admin', :er, :pl, :d, :pe, CAST(:dj AS jsonb))"""),
                {"t": TENANT_ID, "u": alumno_id, "r": suscripciones_ids[indice],
                 "m": monto, "er": f"manual:hist-{sufijo}-{indice}",
                 "pl": lista, "d": descuento,
                 "pe": datetime.combine(hoy, time(12, 0), tzinfo=SANTIAGO),
                 "dj": json.dumps({"descuento_pct": round(descuento * 100 / lista, 4)
                                   if descuento else None,
                                   "descuento_guardado": False})})

        # Bazar: uno validado (cuenta como plata) y uno pendiente (no).
        for estado, total in (("validado", BAZAR_VALIDADO), ("pendiente", BAZAR_PENDIENTE)):
            db.execute(text("""
                INSERT INTO pedidos (tenant_id, alumno_id, producto_id, cantidad, total, estado)
                VALUES (:t, :a, :p, 1, :tt, :e)"""),
                {"t": TENANT_ID, "a": alumno_id, "p": producto, "tt": total, "e": estado})

        # Las 5 formas de una reserva + una sobre una clase que suspendió el BOX.
        clases = [_clase(-30), _clase(-20), _clase(-10), _clase(-10), _clase(10),
                  _clase(-25, cancelada=True)]
        inicio_tarde = datetime.combine(hoy - timedelta(days=10), time(3, 0), tzinfo=SANTIAGO)

        def _reserva(indice, estado, asistio, updated_at=None):
            db.execute(text("""
                INSERT INTO reservas (tenant_id, clase_id, alumno_id, estado, asistio,
                                      tokens_gastados, updated_at)
                VALUES (:t, :c, :a, :e, :as, 1, COALESCE(CAST(:u AS timestamptz), now()))"""),
                {"t": TENANT_ID, "c": clases[indice], "a": alumno_id, "e": estado,
                 "as": asistio, "u": updated_at})

        _reserva(0, "confirmada", True)
        _reserva(1, "confirmada", False)
        _reserva(2, "cancelled", False, inicio_tarde - timedelta(hours=12))   # a tiempo
        _reserva(3, "cancelada", False, inicio_tarde - timedelta(hours=2))    # TARDE
        _reserva(4, "confirmada", False)                                      # futura
        _reserva(5, "confirmada", False)                                      # clase suspendida

        db.commit()
        yield {"alumno_id": alumno_id, "hoy": hoy, "sufijo": sufijo,
               "mes_2atras": mes_2atras, "suscripciones": suscripciones_ids}
    finally:
        db.rollback()
        try:
            if suscripciones_ids:
                db.execute(text("DELETE FROM transacciones_financieras "
                                "WHERE referencia_tipo = 'suscripcion' "
                                "AND referencia_id = ANY(:ids)"),
                           {"ids": suscripciones_ids})
                db.execute(text("DELETE FROM pagos "
                                "WHERE referencia_tipo = 'suscripcion' "
                                "AND referencia_id = ANY(:ids)"),
                           {"ids": suscripciones_ids})
            db.execute(text("DELETE FROM reservas WHERE alumno_id = :a"), {"a": alumno_id})
            db.execute(text("DELETE FROM pedidos WHERE alumno_id = :a"), {"a": alumno_id})
            db.execute(text("DELETE FROM suscripciones WHERE usuario_id = :a"), {"a": alumno_id})
            if clases:
                db.execute(text("DELETE FROM clases WHERE id = ANY(:ids)"), {"ids": clases})
            if alumno_id:
                db.execute(text("DELETE FROM usuarios WHERE id = :a"), {"a": alumno_id})
            if plan_id:
                db.execute(text("DELETE FROM planes WHERE id = :p"), {"p": plan_id})
            db.commit()
        except Exception as e:      # el borrado no debe tapar el fallo real del test
            db.rollback()
            print(f"\n[WARN] no se pudo limpiar el escenario: {e}")


def test_b7_el_endpoint_de_rms_delega_y_devuelve_lo_mismo(db, alumno_test):
    """`GET /historial-rm/alumnos/{id}/rms` ahora delega en el servicio: mismos ids y orden."""
    from app.api.v1 import historial_rm
    from app.services.rms_service import mejor_rm_por_movimiento

    del_servicio = mejor_rm_por_movimiento(db, alumno_test, TENANT_ID)
    del_endpoint = historial_rm.obtener_rms_alumno(
        alumno_id=alumno_test, tenant_id=None, db=db,
        current_user={"usuario_id": 1, "tenant_id": TENANT_ID, "rol": "administrador"})

    assert [r.id for r in del_endpoint] == [r["id"] for r in del_servicio]
    assert ([r.movimiento_nombre for r in del_endpoint]
            == [r["movimiento_nombre"] for r in del_servicio])
    for fila in del_endpoint:
        assert fila.tipo_rm, "tipo_rm tiene que venir con su default 'peso'"


def test_b8_el_endpoint_de_rms_ignora_el_tenant_del_query_param(db, alumno_test):
    """El tenant sale del token: pedir otro tenant no cambia el resultado."""
    from app.api.v1 import historial_rm

    mio = historial_rm.obtener_rms_alumno(
        alumno_id=alumno_test, tenant_id=None, db=db,
        current_user={"usuario_id": 1, "tenant_id": TENANT_ID, "rol": "administrador"})
    ajeno = historial_rm.obtener_rms_alumno(
        alumno_id=alumno_test, tenant_id=999_999, db=db,
        current_user={"usuario_id": 1, "tenant_id": TENANT_ID, "rol": "administrador"})

    assert [r.id for r in mio] == [r.id for r in ajeno]


def test_c1_el_dinero_pagado_sale_de_las_transacciones_reales(db, escenario):
    """Membresías: lo COBRADO (vencida = lista menos su devolución; vigente = con descuento),
    NO el precio de lista; la membresía pendiente y el pedido pendiente no son plata."""
    datos = svc.panel(db, escenario["alumno_id"], TENANT_ID, seccion="pagos")["datos"]
    totales = datos["totales"]

    assert totales["membresias_clp"] == COBRADO_MEMBRESIAS
    assert totales["descuentos_clp"] == DESCUENTOS
    assert totales["bazar_clp"] == BAZAR_VALIDADO
    assert totales["total_clp"] == COBRADO_MEMBRESIAS + BAZAR_VALIDADO
    assert totales["pagos"] == 3
    # El precio de lista NO se cuela en el total (2 x PRECIO_PLAN sería otra cifra).
    assert totales["membresias_clp"] != 2 * PRECIO_PLAN

    # Los 3 pagos están y la lista viene del más nuevo al más viejo (lo que promete el servicio).
    # NO se fija el orden EXACTO de los del MISMO día: el pedido de bazar es de HOY y la membresía
    # vigente arranca el 1° del mes, así que los días 1 del mes empatan y ese desempate no es lo que
    # este test mide (mide de dónde sale cada monto).
    assert sorted(i["tipo"] for i in datos["items"]) == ["bazar", "membresia", "membresia"]
    fechas = [i["fecha"] for i in datos["items"]]
    assert fechas == sorted(fechas, reverse=True), fechas

    # Se eligen por estado y no por posición: el orden de la lista no se asume acá.
    vigente = next(i for i in datos["items"]
                   if i["tipo"] == "membresia" and i["estado"] == "activo")
    vencida = next(i for i in datos["items"]
                   if i["tipo"] == "membresia" and i["estado"] == "vencido")
    assert (vencida["monto_clp"], vencida["precio_lista_clp"], vencida["descuento_clp"],
            vencida["transacciones"]) == (COBRADO_VENCIDA, PRECIO_PLAN, 0, 2), \
        "la devolución (egreso) tiene que restar y contar como transacción"
    # Lo cobrado sigue saliendo de las transacciones; el descuento sale del PAGO
    # (objeto uniforme). El Pago de la vencida es al precio de lista: sin descuento.
    assert vencida["descuento"] == {
        "precio_lista_clp": PRECIO_PLAN,
        "descuento_clp": 0,
        "descuento_pct": 0.0,
        "cobrado_clp": PRECIO_PLAN,
        "origen": "ninguno",
        "sin_cobro": False,
    }
    assert (vigente["monto_clp"], vigente["precio_lista_clp"], vigente["descuento_clp"],
            vigente["transacciones"]) == (COBRADO_VIGENTE, PRECIO_PLAN,
                                          PRECIO_PLAN - COBRADO_VIGENTE, 1), \
        "el descuento se ve en precio_lista_clp, pero se cobra lo que dice la transacción"
    assert vigente["descuento"]["origen"] == "manual"
    assert vigente["descuento"]["sin_cobro"] is False
    assert vigente["descuento"]["cobrado_clp"] == COBRADO_VIGENTE
    assert vigente["descuento"]["descuento_clp"] == PRECIO_PLAN - COBRADO_VIGENTE
    # El Bazar ya viene por su total real: no tiene precio de lista ni descuento.
    bazar = next(i for i in datos["items"] if i["tipo"] == "bazar")
    assert (bazar["monto_clp"], bazar["precio_lista_clp"],
            bazar["descuento_clp"]) == (BAZAR_VALIDADO, None, 0)
    assert bazar["descuento"] is None

    # La suscripción que NUNCA estuvo vigente no aparece como pago (ni con $0).
    cobradas = {i["referencia_id"] for i in datos["items"] if i["tipo"] == "membresia"}
    assert cobradas == set(escenario["suscripciones"][:2])
    assert escenario["suscripciones"][2] not in cobradas


def test_c2_los_5_estados_el_pct_y_el_promedio_semanal(db, escenario):
    datos = svc.panel(db, escenario["alumno_id"], TENANT_ID, seccion="asistencia")["datos"]
    totales = datos["totales"]

    assert (totales["asistio"], totales["falto"], totales["cancelada"],
            totales["cancelada_tarde"], totales["reservada"]) == (1, 1, 1, 1, 1)
    assert totales["total"] == 5 and totales["cuentan"] == 3
    # 1 asistida sobre 3 que cuentan: la cancelación TARDE pesa, la de a tiempo no.
    assert totales["pct_asistencia"] == 33
    # La clase que suspendió el BOX queda fuera del listado y del porcentaje.
    assert totales["clases_suspendidas"] == 1
    # "Alumno desde" (T2) es la PRIMERA suscripción (más antigua que el alta del usuario y
    # que la primera asistencia): los días como alumno y el promedio se miden desde ahí.
    primero_m2, _ultimo_m2 = svc._rango_mes(*escenario["mes_2atras"])
    desde = min(primero_m2, escenario["hoy"] - timedelta(days=56),
                escenario["hoy"] - timedelta(days=30))
    assert totales["dias_como_alumno"] == (escenario["hoy"] - desde).days
    assert totales["promedio_semanal"] == svc.promedio_semanal(
        1, desde, escenario["hoy"])                 # 1 asistencia / semanas REALES
    assert totales["ultima_asistencia"] == escenario["hoy"] - timedelta(days=30)


def test_c3_mes_con_plan_coincide_con_el_criterio_compartido(db, escenario):
    """La caminata en Python tiene que decir lo MISMO que el criterio compartido de vigencia.

    `sql_suscripcion_vigente` mira UNA fecha, así que comparar contra "vigente el último día
    del mes" da falso negativo cuando el plan termina a mitad de mes (el caso armado: la
    suscripción vencida termina el 30/08 y agosto SÍ es un mes con plan). El equivalente SQL del
    mes es el SOLAPAMIENTO del rango con los mismos estados, que es lo que se compara acá; del
    predicado compartido se exige la implicación (vigente el 1° del mes ⇒ mes con plan).
    """
    from shared.estados import ESTADOS_SUSCRIPCION_NUNCA_VIGENTES, lista_sql, \
        sql_fecha_en_chile, sql_suscripcion_vigente

    datos = svc.panel(db, escenario["alumno_id"], TENANT_ID, seccion="membresias")["datos"]
    sql_mes_con_plan = f"""
        SELECT COUNT(*) FROM suscripciones s
        WHERE s.tenant_id = :t AND s.usuario_id = :u
          AND s.estado NOT IN ({lista_sql(ESTADOS_SUSCRIPCION_NUNCA_VIGENTES)})
          AND {sql_fecha_en_chile('s.fecha_inicio')} <= :ultimo
          AND {sql_fecha_en_chile('s.fecha_expiracion')} >= :primero"""
    sql_vigente_en = f"""
        SELECT COUNT(*) FROM suscripciones s
        WHERE s.tenant_id = :t AND s.usuario_id = :u
          AND {sql_suscripcion_vigente('s', ':fecha')}"""

    for fila in datos["items"]:
        primero, ultimo = svc._rango_mes(fila["anio"], fila["mes"])
        params = {"t": TENANT_ID, "u": escenario["alumno_id"],
                  "primero": primero, "ultimo": ultimo}
        en_sql = db.execute(text(sql_mes_con_plan), params).scalar()

        assert fila["con_plan"] == (en_sql > 0), (
            f"{fila['anio']}-{fila['mes']} diverge del criterio SQL")

        vigente_el_primero = db.execute(
            text(sql_vigente_en), {"t": TENANT_ID, "u": escenario["alumno_id"],
                                   "fecha": primero}).scalar()
        if vigente_el_primero:
            assert fila["con_plan"] is True, "mes con plan contradice el predicado compartido"

    # La vencida cubre su mes y la vigente el suyo; la pendiente no cuenta para ninguno.
    assert datos["resumen"] == {
        "meses_como_alumno": 3,
        "meses_con_plan": 2,
        "meses_sin_plan": 1,
        "primer_mes": {"anio": escenario["mes_2atras"][0], "mes": escenario["mes_2atras"][1]},
    }
    # Del más nuevo al más viejo: mes en curso (vigente), mes pasado (hueco) y el de hace dos.
    assert [f["con_plan"] for f in datos["items"]] == [True, False, True]
    # La lista de suscripciones se ordena por fecha de INICIO, de la más nueva a la más vieja, y
    # muestra la pendiente marcada como no vigente. Las fechas del escenario son relativas a hoy
    # (la pendiente arranca "hoy - 5 días" y la vigente el 1° del mes), así que en los primeros días
    # del mes la pendiente es la MÁS NUEVA y va primera: se comprueba la REGLA (el orden por fecha y
    # que una no cuente como vigente), no una lista literal que dependa del día en que se corre.
    assert sorted(s["cuenta_como_vigente"] for s in datos["suscripciones"]) == [False, True, True]
    inicios = [s["fecha_inicio"] for s in datos["suscripciones"]]
    assert inicios == sorted(inicios, reverse=True), inicios
    assert datos["membresia_actual"]["plan"].startswith("Plan Historial TEST")


def test_c4_el_alumno_ve_sus_numeros_sin_la_gestion_del_box(db, escenario):
    del_alumno = svc.panel(db, escenario["alumno_id"], TENANT_ID, seccion="resumen",
                           incluir_privado=False)
    de_staff = svc.panel(db, escenario["alumno_id"], TENANT_ID, seccion="resumen")

    datos = del_alumno["datos"]
    assert "gestion" not in datos
    assert datos["asistencia"]["pct_asistencia"] == 33
    assert datos["membresia"]["meses_con_plan"] >= 2
    assert datos["pagos"]["total_clp"] == COBRADO_MEMBRESIAS + BAZAR_VALIDADO
    assert datos["membresia"]["actual"]["plan"].startswith("Plan Historial TEST")
    assert datos["asistencia"] == de_staff["datos"]["asistencia"]
    # El objeto UNIFORME de descuento del plan en curso también viaja al alumno
    # (no es dato de gestión): viene del `Pago` de la suscripción vigente.
    assert datos["membresia"]["actual"]["descuento"] == {
        "precio_lista_clp": PRECIO_PLAN,
        "descuento_clp": PRECIO_PLAN - COBRADO_VIGENTE,
        "descuento_pct": round((PRECIO_PLAN - COBRADO_VIGENTE) * 100 / PRECIO_PLAN, 4),
        "cobrado_clp": COBRADO_VIGENTE,
        "origen": "manual",
        "sin_cobro": False,
    }


def test_c5_la_racha_del_panel_ignora_el_mes_en_curso(db, alumno_test):
    """T2: la racha del Resumen arranca en el último mes COMPLETO.

    INTEGRACIÓN (se corre con el stack y el branch TEST arriba; acá no se ejecuta): el panel
    tiene que decir lo MISMO que `calcular_racha` arrancando en el mes ANTERIOR, no en el mes
    en curso. Un mes perfecto a mitad de camino no es un mes cerrado al 100%.
    """
    from app.services.asistencia_service import calcular_racha
    from app.utils.santiago import hoy_santiago

    hoy = hoy_santiago()
    anio_prev, mes_prev = svc._mes_anterior(hoy.year, hoy.month)
    esperado = calcular_racha(db, alumno_test, TENANT_ID, anio_prev, mes_prev)

    resumen = svc.panel(db, alumno_test, TENANT_ID, seccion="resumen")["datos"]
    assert resumen["asistencia"]["racha_meses_100"] == esperado



# ══════════════════════════════════════════════════════════════════════════════
# D. Suscripción SIN `fecha_inicio` (bug de prod del 2026-10-08, alumno 533)
# ══════════════════════════════════════════════════════════════════════════════
COBRADO_SIN_INICIO = 29000      # lo cobrado por la membresía que NO tiene fecha de inicio


@pytest.fixture
def escenario_sin_inicio(db):
    """Alumno temporal con la membresía de PRUEBA sin `fecha_inicio` (NULL en la BD).

    Es la fila que dejaba `POST /alumnos/registro` antes del arreglo (bug de prod del
    2026-10-08, alumno 533): esa alta no escribía `fecha_inicio` y, en la BD real, la columna es
    NULLABLE y SIN default (el modelo la declara NOT NULL, pero manda el esquema), así que el
    INSERT con NULL reproduce el caso exacto. Escribe en TEST y BORRA todo al salir.

    Si la base donde corre el test tiene `fecha_inicio` NOT NULL no hay forma de reproducir el
    alta vieja: los tests de este escenario se SALTAN (ver la comprobación de
    `information_schema` más abajo) en vez de reventar en la preparación con un
    `NotNullViolation` que no es la regresión.

    El alumno lleva DOS suscripciones que cuentan (la rota, de hace dos meses, y una vigente en
    el mes en curso) para que el panel tenga que ordenarlas y contarlas JUNTAS: el 500 no era
    "no hay suscripciones" —un alumno vacío siempre respondió bien—, era el NULL. Y las fechas
    van ancladas a MESES ("el 1° del mes de hace dos") para que el resultado no dependa del día
    del mes en que se corra el test.
    """
    from app.utils.santiago import hoy_santiago

    # El NULL explícito sólo se puede insertar si la columna lo acepta. En la base de TEST
    # `suscripciones.fecha_inicio` está como NOT NULL (con default), así que el INSERT del caso
    # fallaría con NotNullViolation en la PREPARACIÓN: eso no es la regresión que este
    # escenario vigila. Se consulta el catálogo (solo lectura) y, si no acepta NULL, se salta.
    es_nullable = db.execute(text("""
        SELECT is_nullable FROM information_schema.columns
        WHERE table_name = 'suscripciones'
          AND column_name = 'fecha_inicio'
          AND table_schema = ANY (current_schemas(false))
    """)).scalar()
    if es_nullable != "YES":
        pytest.skip("suscripciones.fecha_inicio es NOT NULL en esta base: "
                    "no se puede reproducir el alta antigua con NULL")

    hoy = hoy_santiago()
    mes_2atras = _mes_menos(hoy.year, hoy.month, 2)
    creada = datetime.combine(svc._rango_mes(*mes_2atras)[0], time(12, 0), tzinfo=SANTIAGO)
    vence = creada + timedelta(days=7)
    alumno_id, plan_id = None, None
    sufijo = f"{datetime.now():%Y%m%d%H%M%S}"

    try:
        alumno_id = db.execute(text("""
            INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol, activo,
                                  estado, created_at)
            VALUES (:t, :r, 'Alumno Sin Inicio TEST', :c, 'x', 'alumno', true, 'activo', :alta)
            RETURNING id"""),
            {"t": TENANT_ID, "r": f"97{sufijo[-8:]}-7", "c": f"sininicio.{sufijo}@test.local",
             "alta": creada}).scalar()

        plan_id = db.execute(text("""
            INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                                duracion_dias, activo)
            VALUES (:t, :n, 12, false, :p, 30, true) RETURNING id"""),
            {"t": TENANT_ID, "n": f"Plan Sin Inicio TEST {sufijo}", "p": PRECIO_PLAN}).scalar()

        # La suscripción del bug: `fecha_inicio` NULL y su `created_at` como único instante.
        rota_id = db.execute(text("""
            INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado, creditos_totales,
                                       creditos_disponibles, fecha_inicio, fecha_expiracion,
                                       created_at)
            VALUES (:t, :u, :p, CAST('vencido' AS estado_suscripcion), 1, 1, NULL, :f, :c)
            RETURNING id"""),
            {"t": TENANT_ID, "u": alumno_id, "p": plan_id, "f": vence, "c": creada}).scalar()

        vigente_id = db.execute(text("""
            INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado, creditos_totales,
                                       creditos_disponibles, fecha_inicio, fecha_expiracion)
            VALUES (:t, :u, :p, CAST('activo' AS estado_suscripcion), 12, 3, :i, :f)
            RETURNING id"""),
            {"t": TENANT_ID, "u": alumno_id, "p": plan_id,
             "i": datetime.combine(date(hoy.year, hoy.month, 1), time(12, 0), tzinfo=SANTIAGO),
             "f": datetime.combine(hoy + timedelta(days=10), time(12, 0),
                                   tzinfo=SANTIAGO)}).scalar()

        # El cobro de la membresía sin fecha de inicio: su pago sólo tiene el `created_at`.
        db.execute(text("""
            INSERT INTO transacciones_financieras (tenant_id, tipo, categoria, monto, descripcion,
                                                   referencia_tipo, referencia_id, fecha)
            VALUES (:t, 'ingreso', 'membresia', :m, 'Cobro de la prueba sin fecha de inicio',
                    'suscripcion', :r, :f)"""),
            {"t": TENANT_ID, "m": COBRADO_SIN_INICIO, "r": rota_id, "f": creada})

        db.commit()
        yield {"alumno_id": alumno_id, "creada": creada, "vence": vence,
               "mes_2atras": mes_2atras, "rota_id": rota_id, "vigente_id": vigente_id}
    finally:
        db.rollback()
        try:
            if alumno_id:
                db.execute(text("DELETE FROM transacciones_financieras "
                                "WHERE referencia_tipo = 'suscripcion' AND referencia_id IN "
                                "(SELECT id FROM suscripciones WHERE usuario_id = :a)"),
                           {"a": alumno_id})
                db.execute(text("DELETE FROM suscripciones WHERE usuario_id = :a"),
                           {"a": alumno_id})
                db.execute(text("DELETE FROM usuarios WHERE id = :a"), {"a": alumno_id})
            if plan_id:
                db.execute(text("DELETE FROM planes WHERE id = :p"), {"p": plan_id})
            db.commit()
        except Exception as e:      # el borrado no debe tapar el fallo real del test
            db.rollback()
            print(f"\n[WARN] no se pudo limpiar el escenario sin fecha de inicio: {e}")


def test_d1_ninguna_seccion_se_cae_con_una_suscripcion_sin_fecha_inicio(db, escenario_sin_inicio):
    """Regresión del 500 del alumno 533: `fecha_inicio` NULL no puede tumbar el panel.

    `resumen` y `membresias` morían en `_primer_mes` (`None.year` -> AttributeError) y `pagos`
    en su ordenamiento (comparar `None` con `date` -> TypeError). Se piden las 7 secciones: el
    bug no era de una pestaña, era el dato.
    """
    for seccion, _nombre in svc.SECCIONES:
        panel = svc.panel(db, escenario_sin_inicio["alumno_id"], TENANT_ID, seccion=seccion)
        assert panel["seccion"] == seccion
        assert panel["datos"] is not None


def test_d2_el_inicio_real_cae_al_created_at_de_la_suscripcion(db, escenario_sin_inicio):
    datos = svc.panel(db, escenario_sin_inicio["alumno_id"], TENANT_ID,
                      seccion="membresias")["datos"]

    # La membresía sin `fecha_inicio` muestra la fecha de su `created_at`, no un hueco.
    rota = next(s for s in datos["suscripciones"]
                if s["id"] == escenario_sin_inicio["rota_id"])
    assert rota["fecha_inicio"] == escenario_sin_inicio["creada"].date()
    assert rota["fecha_expiracion"] == escenario_sin_inicio["vence"].date()

    # Y ordena como la MÁS VIEJA: sin fecha no es "la más nueva" (un `DESC` la ponía primera).
    assert [s["id"] for s in datos["suscripciones"]] == [escenario_sin_inicio["vigente_id"],
                                                         escenario_sin_inicio["rota_id"]]


def test_d3_el_resumen_cuenta_los_meses_del_created_at(db, escenario_sin_inicio):
    """El mes de la membresía sin fecha es el de su `created_at`: ni se pierde ni se inventa."""
    mes_2atras = escenario_sin_inicio["mes_2atras"]
    resumen = svc.panel(db, escenario_sin_inicio["alumno_id"], TENANT_ID,
                        seccion="resumen")["datos"]

    assert resumen["membresia"]["meses_como_alumno"] == 3
    assert resumen["membresia"]["meses_con_plan"] == 2      # hace dos meses (la rota) + el actual
    assert resumen["membresia"]["meses_sin_plan"] == 1      # el mes pasado queda en el hueco
    assert resumen["membresia"]["actual"]["plan"].startswith("Plan Sin Inicio TEST")

    de_membresias = svc.panel(db, escenario_sin_inicio["alumno_id"], TENANT_ID,
                              seccion="membresias")["datos"]
    assert de_membresias["resumen"]["primer_mes"] == {"anio": mes_2atras[0],
                                                      "mes": mes_2atras[1]}
    # Del más nuevo al más viejo: mes en curso (vigente), el hueco y el de hace dos (la rota).
    assert [i["con_plan"] for i in de_membresias["items"]] == [True, False, True]


def test_d4_el_pago_de_la_membresia_sin_fecha_usa_el_created_at(db, escenario_sin_inicio):
    datos = svc.panel(db, escenario_sin_inicio["alumno_id"], TENANT_ID, seccion="pagos")["datos"]

    rota = next(i for i in datos["items"]
                if i["referencia_id"] == escenario_sin_inicio["rota_id"])
    assert rota["fecha"] == escenario_sin_inicio["creada"].date()
    assert rota["monto_clp"] == COBRADO_SIN_INICIO

    # Las DOS membresías que cuentan (la de prueba, ya cobrada, y la vigente), sin Bazar.
    assert datos["totales"]["pagos"] == 2
    assert datos["totales"]["total_clp"] == COBRADO_SIN_INICIO
    assert datos["totales"]["membresias_clp"] == COBRADO_SIN_INICIO
    assert datos["totales"]["bazar_clp"] == 0
    # Del más nuevo al más viejo: la vigente está en el mes en curso y la rota dos meses atrás.
    fechas = [i["fecha"] for i in datos["items"]]
    assert fechas == sorted(fechas, reverse=True), fechas
    assert datos["totales"]["ultimo_pago"] == fechas[0]


# ══════════════════════════════════════════════════════════════════════════════
# E. Nota y medio de pago del cobro manual (SOLO para el staff)
# ══════════════════════════════════════════════════════════════════════════════
# La carga con cobro de la ficha guarda la nota en `pagos.detalle_json->>'nota'` y el medio
# en `pagos.metodo_pago`. El historial los muestra en la sección Pagos, pero SOLO al staff
# (`incluir_privado=True`): al propio alumno esas claves no le llegan.
NOTA_MANUAL = "Pagó en efectivo en recepción; queda debiendo el resto."
MEDIO_MANUAL = "efectivo"
MEDIO_PASARELA = "visa"


def _contar_consultas(db, funcion):
    """Ejecuta `funcion()` y devuelve (resultado, lista de SQL ejecutado)."""
    from sqlalchemy import event

    engine = db.get_bind()
    consultas = []

    def antes(conn, cursor, statement, parameters, context, executemany):
        consultas.append(statement)

    # Deja la conexión lista (y la transacción abierta) ANTES de contar, para que el
    # pre-ping del pool no se cuele en la medición.
    db.execute(text("SELECT 1"))
    event.listen(engine, "before_cursor_execute", antes)
    try:
        resultado = funcion()
    finally:
        event.remove(engine, "before_cursor_execute", antes)
    return resultado, consultas


@pytest.fixture
def escenario_cobro_manual(db):
    """Alumno temporal con TRES membresías que cuentan, cada una con su cobro distinto:

      * S1 — cobro manual (`origen='manual_admin'`): dos pagos APROBADOS (gana el último por
        id) y además un pago `rechazado` MÁS NUEVO que no puede pisar al aprobado;
      * S2 — carga sin cobro (cortesía): sin `Pago` ni transacción;
      * S3 — cobro de la pasarela: `metodo_pago='visa'` y `detalle_json` sin nota.

    Son 3 membresías a propósito: la consulta de `pagos` tiene que ser UNA, no una por fila.
    Escribe en TEST y BORRA todo al salir.
    """
    from app.utils.santiago import hoy_santiago

    hoy = hoy_santiago()
    alumno_id, plan_id = None, None
    pagos_ids = []
    sufijo = f"{datetime.now():%Y%m%d%H%M%S}"

    def _pago(referencia_id, *, monto, estado, medio=None, detalle=None,
              origen="manual_admin"):
        pago_id = db.execute(text("""
            INSERT INTO pagos (tenant_id, usuario_id, concepto, referencia_tipo,
                               referencia_id, monto_clp, moneda, estado, proveedor, origen,
                               metodo_pago, tipo_pago, estado_detalle, external_reference,
                               pagado_en, detalle_json)
            VALUES (:t, :u, 'membresia', 'suscripcion', :r, :m, 'CLP', :e, :prov, :o,
                    :mp, :mp, :ed, :er, :pe, CAST(:dj AS jsonb))
            RETURNING id"""),
            {"t": TENANT_ID, "u": alumno_id, "r": referencia_id, "m": monto, "e": estado,
             "prov": origen, "o": origen, "mp": medio, "ed": origen,
             "er": f"manual:{sufijo}-{uuid.uuid4().hex[:12]}",
             "pe": datetime.combine(hoy, time(12, 0), tzinfo=SANTIAGO),
             "dj": json.dumps(detalle or {})}).scalar()
        pagos_ids.append(pago_id)
        return pago_id

    try:
        alumno_id = db.execute(text("""
            INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol, activo,
                                  estado, created_at)
            VALUES (:t, :r, 'Alumno Cobro Manual TEST', :c, 'x', 'alumno', true, 'activo', :alta)
            RETURNING id"""),
            {"t": TENANT_ID, "r": f"96{sufijo[-8:]}-6", "c": f"cobromanual.{sufijo}@test.local",
             "alta": datetime.combine(hoy, time(12, 0), tzinfo=SANTIAGO)}).scalar()

        plan_id = db.execute(text("""
            INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                                duracion_dias, activo)
            VALUES (:t, :n, 12, false, :p, 30, true) RETURNING id"""),
            {"t": TENANT_ID, "n": f"Plan Cobro Manual TEST {sufijo}", "p": PRECIO_PLAN}).scalar()

        def _suscripcion(dias_atras):
            inicio = datetime.combine(hoy - timedelta(days=dias_atras), time(12, 0),
                                      tzinfo=SANTIAGO)
            return db.execute(text("""
                INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                           creditos_totales, creditos_disponibles,
                                           fecha_inicio, fecha_expiracion)
                VALUES (:t, :u, :p, CAST('vencido' AS estado_suscripcion), 12, 3, :i, :f)
                RETURNING id"""),
                {"t": TENANT_ID, "u": alumno_id, "p": plan_id, "i": inicio,
                 "f": inicio + timedelta(days=30)}).scalar()

        s1, s2, s3 = _suscripcion(90), _suscripcion(60), _suscripcion(30)

        # S1: dos cobros manuales aprobados (el ÚLTIMO por id es el que manda) y, después, un
        # intento rechazado que no es plata cobrada y no puede ganar.
        _pago(s1, monto=PRECIO_PLAN, estado="aprobado", medio="transferencia",
              detalle={"nota": "Primer intento (reemplazado)"})
        _pago(s1, monto=PRECIO_PLAN, estado="aprobado", medio=MEDIO_MANUAL,
              detalle={"nota": NOTA_MANUAL})
        _pago(s1, monto=PRECIO_PLAN, estado="rechazado", medio="otro",
              detalle={"nota": "No usar: pago rechazado"})
        # S2 (cortesía): sin `Pago` (no hay cobro que detallar).
        # S3: cobro de la pasarela, con medio y SIN nota.
        _pago(s3, monto=PRECIO_PLAN, estado="aprobado", medio=MEDIO_PASARELA,
              detalle={"origen": "mercadopago"}, origen="mercadopago")

        db.commit()
        yield {"alumno_id": alumno_id, "s1": s1, "s2": s2, "s3": s3, "pagos": pagos_ids}
    finally:
        db.rollback()
        try:
            if alumno_id:
                db.execute(text("DELETE FROM suscripciones WHERE usuario_id = :a"),
                           {"a": alumno_id})
            if pagos_ids:
                db.execute(text("DELETE FROM pagos WHERE id = ANY(:ids)"), {"ids": pagos_ids})
            if alumno_id:
                db.execute(text("DELETE FROM usuarios WHERE id = :a"), {"a": alumno_id})
            if plan_id:
                db.execute(text("DELETE FROM planes WHERE id = :p"), {"p": plan_id})
            db.commit()
        except Exception as e:      # el borrado no debe tapar el fallo real del test
            db.rollback()
            print(f"\n[WARN] no se pudo limpiar el escenario de cobro manual: {e}")


def test_e1_el_staff_ve_la_nota_y_el_medio_del_cobro_manual(db, escenario_cobro_manual):
    """El admin ve, en la membresía cobrada a mano, la nota y el medio del ÚLTIMO pago aprobado."""
    alumno = escenario_cobro_manual["alumno_id"]
    de_staff = svc.panel(db, alumno, TENANT_ID, seccion="pagos",
                         incluir_privado=True)["datos"]
    por_suscripcion = {i["referencia_id"]: i for i in de_staff["items"]
                       if i["tipo"] == "membresia"}

    cobro = por_suscripcion[escenario_cobro_manual["s1"]]
    assert cobro["nota"] == NOTA_MANUAL, "gana el último APROBADO (el rechazado no cuenta)"
    assert cobro["medio_pago"] == MEDIO_MANUAL, "el medio del cobro manual viaja tal cual"

    pasarela = por_suscripcion[escenario_cobro_manual["s3"]]
    assert pasarela["nota"] is None, "un pago de la pasarela no tiene nota"
    assert pasarela["medio_pago"] == MEDIO_PASARELA, "el medio de la pasarela viaja tal cual"

    # Nada de lo demás cambia con `incluir_privado`: totales, por_anio, orden y paginación.
    del_alumno = svc.panel(db, alumno, TENANT_ID, seccion="pagos",
                           incluir_privado=False)["datos"]
    assert de_staff["totales"] == del_alumno["totales"]
    assert de_staff["por_anio"] == del_alumno["por_anio"]
    assert de_staff["paginado"] == del_alumno["paginado"]
    assert ([i["referencia_id"] for i in de_staff["items"]]
            == [i["referencia_id"] for i in del_alumno["items"]])


def test_e2_el_alumno_no_recibe_la_nota_ni_el_medio(db, escenario_cobro_manual):
    """`incluir_privado=False` (el alumno): las claves NO EXISTEN, no es que vengan en None."""
    alumno = escenario_cobro_manual["alumno_id"]
    datos = svc.panel(db, alumno, TENANT_ID, seccion="pagos", incluir_privado=False)["datos"]

    assert len(datos["items"]) == 3, "la privacidad no vacía la lista: están las 3 membresías"
    assert [i for i in datos["items"] if i["tipo"] == "membresia"], "hay membresías que mirar"
    for item in datos["items"]:
        assert "nota" not in item, f"el alumno no recibe la nota: {item}"
        assert "medio_pago" not in item, f"el alumno no recibe el medio de pago: {item}"

    # Tampoco por la función interna (el panel es el único camino, pero se vigila igual).
    for item in svc._items_pagos(db, alumno, TENANT_ID):
        assert "nota" not in item and "medio_pago" not in item

    # Y el TEXTO de la nota no aparece en ninguna parte del payload del alumno.
    cuerpo = json.dumps(datos, default=str)
    assert NOTA_MANUAL not in cuerpo
    assert "Pagó en efectivo" not in cuerpo


def test_e3_la_membresia_sin_pago_no_trae_nota(db, escenario_cobro_manual):
    """Carga sin cobro (cortesía): no hay `Pago`, así que no hay nota ni medio que mostrar."""
    alumno = escenario_cobro_manual["alumno_id"]
    datos = svc.panel(db, alumno, TENANT_ID, seccion="pagos",
                      incluir_privado=True)["datos"]
    cortesia = next(i for i in datos["items"]
                    if i["referencia_id"] == escenario_cobro_manual["s2"])

    assert cortesia["monto_clp"] == 0, "la cortesía no tiene transacciones"
    assert cortesia["nota"] is None
    assert cortesia["medio_pago"] is None
    # Para el staff la clave viene (vacía); para el alumno no viene nunca.
    assert "nota" in cortesia and "medio_pago" in cortesia
    publico = next(i for i in svc._items_pagos(db, alumno, TENANT_ID)
                   if i["referencia_id"] == escenario_cobro_manual["s2"])
    assert "nota" not in publico and "medio_pago" not in publico


def test_e4_una_sola_consulta_de_pagos_para_tres_membresias(db, escenario_cobro_manual):
    """Los pagos salen de UNA consulta para las 3 membresías (no una por fila).

    2026-12: el objeto UNIFORME de descuento se arma desde el `Pago`, así que la
    consulta a `pagos` la hacen TANTO el staff como el alumno (el objeto viaja en
    los dos payloads). Lo que cambia con `incluir_privado` son sólo las claves
    privadas (`nota`, `medio_pago`...), no las consultas.
    """
    alumno = escenario_cobro_manual["alumno_id"]

    publicos, consultas_publicas = _contar_consultas(
        db, lambda: svc._items_pagos(db, alumno, TENANT_ID, incluir_privado=False))
    privados, consultas_privadas = _contar_consultas(
        db, lambda: svc._items_pagos(db, alumno, TENANT_ID, incluir_privado=True))

    assert len([i for i in privados if i["tipo"] == "membresia"]) == 3
    assert len([i for i in publicos if i["tipo"] == "membresia"]) == 3
    assert len(consultas_privadas) == len(consultas_publicas), (
        "los datos privados del cobro no agregan consultas: ya se pidieron para el objeto")
    assert sum("FROM pagos" in c for c in consultas_publicas) == 1, \
        "una sola consulta a pagos para las 3 membresías (sin N+1)"
    assert sum("FROM pagos" in c for c in consultas_privadas) == 1
    for item in publicos:
        assert "nota" not in item and "medio_pago" not in item


def test_e5_la_nota_se_lee_como_texto_plano_y_acotado():
    """Reglas puras de lectura (sin BD): tipo, largo, ausencias y pago inexistente."""
    def pago(detalle, medio="transferencia"):
        # Un cobro MANUAL como los que guarda la carga con cobro: `origen='manual_admin'`
        # y el medio en `metodo_pago`/`tipo_pago`. La etiqueta legible y el "cargado por"
        # salen del resolvedor único de "Pagos del día" (`medio_y_cargado_por`).
        return SimpleNamespace(detalle_json=detalle, metodo_pago=medio, tipo_pago=medio,
                               origen="manual_admin")

    assert svc._privado_de_pago(pago({"nota": "  Hola  "})) == {
        "nota": "Hola", "medio_pago": "transferencia",
        "medio_pago_etiqueta": "Transferencia", "cargado_por": None}
    assert svc.NOTA_PAGO_MAX == 200
    assert svc._privado_de_pago(pago({"nota": "x" * 500}))["nota"] == "x" * svc.NOTA_PAGO_MAX
    assert svc._privado_de_pago(pago(None)) == {
        "nota": None, "medio_pago": "transferencia",
        "medio_pago_etiqueta": "Transferencia", "cargado_por": None}
    assert svc._privado_de_pago(pago("no-es-un-objeto"))["nota"] is None
    assert svc._privado_de_pago(pago({"nota": 123}))["nota"] is None
    assert svc._privado_de_pago(pago({"nota": "   "}))["nota"] is None
    sin_cobro = {"nota": None, "medio_pago": None,
                 "medio_pago_etiqueta": None, "cargado_por": None}
    assert svc._privado_de_pago(pago({}, medio=None)) == sin_cobro
    assert svc._privado_de_pago(pago({}, medio="  ")) == sin_cobro
    assert svc._privado_de_pago(None) == sin_cobro


# ══════════════════════════════════════════════════════════════════════════════
# F. Medio de pago y "Cargado por" de cada cobro (UNITARIO: sin base de datos)
# ══════════════════════════════════════════════════════════════════════════════
# La ficha (pestañas Pagos y Membresías) tiene que decir con qué se pagó y quién cargó el
# cobro. El cobro de cada membresía se resuelve por TRES vías —(a) `suscripciones.pago_id`,
# (b) `pagos.referencia_tipo='suscripcion'` y (c) la deuda de un plan diferido
# (`pagos_diferidos`)— y las etiquetas salen del resolvedor ÚNICO de "Pagos del día"
# (`pagos_del_dia.medio_y_cargado_por`), no de una segunda tabla de medios.
#
# La sesión falsa ARMA la consulta real con SQLAlchemy (sin conexión) y devuelve las filas
# preparadas: una vía de vínculo que desaparezca del SQL rompe el test sin tocar la base.
class _ConsultaSQL:
    """Query REAL sin conexión: valida el SQL y devuelve las filas que le pasamos."""

    def __init__(self, consulta, filas, sql):
        self._consulta = consulta
        self._filas = filas
        self._sql = sql

    def __getattr__(self, nombre):
        atributo = getattr(self._consulta, nombre)
        if not callable(atributo):
            return atributo

        def llamada(*args, **kwargs):
            resultado = atributo(*args, **kwargs)
            if isinstance(resultado, Query):
                return _ConsultaSQL(resultado, self._filas, self._sql)
            return resultado

        return llamada

    def _anotar(self):
        self._sql.append(str(self._consulta))

    def all(self):
        self._anotar()
        return list(self._filas)

    def first(self):
        self._anotar()
        return self._filas[0] if self._filas else None


class _SesionFalsa:
    """Sesión de mentira por (modelo, cantidad de columnas) de cada `query(...)`.

    La misma tabla se consulta con distinta forma —`query(Suscripcion)` para la lista de
    suscripciones y `query(Suscripcion, Plan)` para el plan vigente—, así que la clave es el
    nombre del primer modelo más cuántas columnas pide la consulta.
    """

    def __init__(self, por_modelo=None):
        self.por_modelo = por_modelo or {}
        self.sql = []
        self._sin_conexion = Session()

    def query(self, *modelos):
        clave = (getattr(modelos[0], "__name__", str(modelos[0])), len(modelos))
        base = self._sin_conexion.query(*modelos)
        return _ConsultaSQL(base, self.por_modelo.get(clave, []), self.sql)


def _pago_falso(pago_id, *, origen="manual_admin", medio=None, tipo=None,
                concepto="membresia", monto=35000, lista=40000, descuento=5000):
    """Un `Pago` de mentira con lo que leen `medio_y_cargado_por` y el objeto
    uniforme de descuento (`services/descuento_cobro.py`)."""
    return SimpleNamespace(
        id=pago_id, origen=origen, proveedor=origen, metodo_pago=medio,
        tipo_pago=tipo, concepto=concepto, detalle_json=None, estado="aprobado",
        registrado_por=None, monto_clp=monto, precio_lista_clp=lista,
        descuento_clp=descuento, estado_detalle=None,
    )


def _escenario_unitario():
    """Membresía de $40.000 de lista cobrada a mano en efectivo por $35.000."""
    suscripcion = SimpleNamespace(
        id=9, plan_id=2, estado="activo",
        fecha_inicio=datetime(2026, 1, 5, 12, 0, tzinfo=SANTIAGO),
        fecha_expiracion=datetime(2026, 2, 4, 12, 0, tzinfo=SANTIAGO),
        created_at=datetime(2026, 1, 5, 12, 0, tzinfo=SANTIAGO),
        creditos_totales=12, creditos_disponibles=3,
        es_compra_emergencia=False, pago_id=11,
    )
    plan = SimpleNamespace(id=2, nombre="Plan Full", precio_clp=40000,
                           es_ilimitado=False)
    alumno = SimpleNamespace(id=3, created_at=datetime(2025, 12, 1, 12, 0,
                                                       tzinfo=SANTIAGO))
    por_modelo = {
        ("Suscripcion", 1): [suscripcion],
        ("Suscripcion", 2): [(suscripcion, plan)],     # `_membresia_actual`
        ("Plan", 1): [plan],
        ("TransaccionFinanciera", 1): [SimpleNamespace(tipo="ingreso", monto=35000,
                                                       referencia_id=9)],
        ("Pago", 3): [(_pago_falso(11, medio="efectivo", tipo="efectivo"),
                       9, "Carla Admin")],
        ("Pedido", 2): [],
    }
    return alumno, por_modelo


def test_f1_el_cobro_se_resuelve_por_las_tres_vias_en_una_sola_consulta():
    """(a) `suscripciones.pago_id`, (b) `pagos.referencia_id` y (c) la deuda diferida.

    Es UNA consulta (nada de N+1) y trae los tres JOIN más el del administrador.
    """
    sesion = _SesionFalsa({("Pago", 3): []})

    assert svc._pagos_aprobados_por_suscripcion(sesion, TENANT_ID, [9]) == {}

    assert len(sesion.sql) == 1, "una sola consulta para todas las membresías"
    sql = sesion.sql[0]
    assert ("LEFT OUTER JOIN suscripciones AS suscripciones_2 "
            "ON suscripciones_2.pago_id = pagos.id") in sql, \
        "vía (a): la suscripción apunta al cobro que la activó (checkout de Mercado Pago)"
    assert ("LEFT OUTER JOIN suscripciones AS suscripciones_1 "
            "ON suscripciones_1.id = pagos.referencia_id") in sql, \
        "vía (b): el cobro apunta a la suscripción (carga con cobro / recurrente)"
    assert ("LEFT OUTER JOIN pagos_diferidos AS pagos_diferidos_1 "
            "ON pagos_diferidos_1.pago_id = pagos.id") in sql, \
        "vía (c): el saldo de un plan diferido"
    assert "pagos_diferidos_1.suscripcion_id IN" in sql, \
        "vía (c): la deuda dice de qué suscripción es"
    assert ("LEFT OUTER JOIN usuarios AS usuarios_1 "
            "ON usuarios_1.id = pagos.registrado_por") in sql, \
        "el administrador que cargó el cobro sale de `usuarios`"
    assert "pagos.estado = :" in sql, "sólo los pagos APROBADOS son plata cobrada"
    assert "ORDER BY pagos.id" in sql, "el último por id es el que gana"


def test_f2_gana_el_ultimo_aprobado_y_el_cobro_sin_vinculo_se_descarta():
    sesion = _SesionFalsa({("Pago", 3): [
        (_pago_falso(11, medio="efectivo", tipo="efectivo"), 9, "Carla Admin"),
        (_pago_falso(12, origen="mercadopago", medio="visa", tipo="credit_card"), 9, None),
        (_pago_falso(13, medio="otro", tipo="otro"), None, "Carla Admin"),
    ]})

    pagos = svc._pagos_aprobados_por_suscripcion(sesion, TENANT_ID, [9])

    assert set(pagos) == {9}, "un cobro que no cuelga de ninguna vía no se asigna a nadie"
    pago, nombre_admin = pagos[9]
    assert pago.id == 12, "gana el último pago aprobado (orden por id)"
    assert nombre_admin is None, "un cobro de Mercado Pago no tiene administrador"


def test_f3_cobro_manual_mercado_pago_y_diferido_en_la_privacidad():
    from app.services import pagos_del_dia as pagos_dia

    # UNA sola definición del dato: el historial usa el resolvedor de "Pagos del día".
    assert svc.medio_y_cargado_por is pagos_dia.medio_y_cargado_por

    manual = svc._privado_de_pago(
        _pago_falso(1, medio="transferencia", tipo="transferencia"), "Carla Admin")
    assert manual == {"nota": None, "medio_pago": "transferencia",
                      "medio_pago_etiqueta": "Transferencia",
                      "cargado_por": "Carla Admin"}

    pasarela = svc._privado_de_pago(
        _pago_falso(2, origen="mercadopago", medio="visa", tipo="credit_card"), None)
    assert pasarela["medio_pago"] == "visa", "el valor crudo se conserva (compatibilidad)"
    assert pasarela["medio_pago_etiqueta"] == "Tarjeta de crédito"
    assert pasarela["cargado_por"] == "Pagó el alumno"

    diferido = svc._privado_de_pago(
        _pago_falso(3, medio="transferencia", tipo="transferencia",
                    concepto="pago_diferido"), "Carla Admin")
    assert diferido["medio_pago_etiqueta"] == "Transferencia"
    assert diferido["cargado_por"] == "Carla Admin"


def test_f4_cortesia_sin_cobro_no_inventa_medio_ni_administrador():
    assert svc._privado_de_pago(None) == {
        "nota": None, "medio_pago": None,
        "medio_pago_etiqueta": None, "cargado_por": None}


def test_f5_membresias_del_staff_trae_pagado_medio_y_cargado_por():
    """`precio_clp` sigue siendo el de LISTA; `pagado_clp`, lo que entró de verdad."""
    alumno, por_modelo = _escenario_unitario()

    datos = svc._seccion_membresias(
        _SesionFalsa(por_modelo), alumno, TENANT_ID, 1, 25, incluir_privado=True)

    fila = datos["suscripciones"][0]
    assert fila["precio_clp"] == 40000, "el precio de lista del plan no cambia"
    assert fila["pagado_clp"] == 35000, "lo cobrado sale de las transacciones (regla 4)"
    assert fila["medio_pago_etiqueta"] == "Efectivo", "la etiqueta legible, no 'efectivo'"
    assert fila["cargado_por"] == "Carla Admin"
    # Cómo se cargó el plan (mismo `services/origen_suscripcion.py` que el Resumen):
    # pago manual en efectivo del admin -> carga manual, con su monto y su fecha.
    for clave in ("cargado_por_nombre", "cargado_en", "monto_clp", "medio_pago",
                  "origen", "en_cola"):
        assert clave in fila, f"falta la clave '{clave}' en la fila de Membresías"
    assert fila["origen"] == "carga_manual"
    assert fila["medio_pago"] == "efectivo"
    assert fila["cargado_por_nombre"] == "Carla Admin"
    assert fila["cargado_en"] == date(2026, 1, 5), "fecha de creación, en hora de Chile"
    assert fila["en_cola"] is False


def test_f6_el_alumno_no_recibe_los_datos_del_cobro_de_sus_membresias():
    """`incluir_privado=False`: las claves nuevas NO EXISTEN (no vienen en None)."""
    alumno, por_modelo = _escenario_unitario()
    sesion = _SesionFalsa(por_modelo)

    datos = svc._seccion_membresias(
        sesion, alumno, TENANT_ID, 1, 25, incluir_privado=False)

    fila = datos["suscripciones"][0]
    for clave in ("pagado_clp", "medio_pago_etiqueta", "cargado_por",
                  "cargado_por_nombre", "cargado_en", "monto_clp", "medio_pago",
                  "origen", "en_cola"):
        assert clave not in fila, f"el alumno no recibe '{clave}': {fila}"
    # 2026-12: el objeto UNIFORME de descuento (`descuento`) viaja TAMBIÉN al
    # alumno y se arma desde el `Pago`: UNA consulta a `pagos` en lote para todas
    # las suscripciones (la membresía actual reusa ese mismo objeto, sin N+1).
    # Las transacciones del cobro siguen sin pedirse para el alumno.
    assert sum("FROM pagos" in sql for sql in sesion.sql) == 1
    assert not any("FROM transacciones_financieras" in sql for sql in sesion.sql)
    assert fila["descuento"]["origen"] == "manual"
    assert fila["descuento"]["sin_cobro"] is False
    assert fila["descuento"]["descuento_clp"] == 5000
    assert fila["descuento"]["cobrado_clp"] == 35000


def test_f7_pagos_del_staff_y_del_alumno_con_medio_y_cargado_por():
    alumno, por_modelo = _escenario_unitario()

    de_staff = svc._items_pagos(
        _SesionFalsa(por_modelo), alumno.id, TENANT_ID, incluir_privado=True)
    cobro = de_staff[0]
    assert cobro["tipo"] == "membresia"
    assert cobro["medio_pago"] == "efectivo", "la clave cruda se conserva"
    assert cobro["medio_pago_etiqueta"] == "Efectivo"
    assert cobro["cargado_por"] == "Carla Admin"
    assert cobro["nota"] is None

    del_alumno = svc._items_pagos(
        _SesionFalsa(por_modelo), alumno.id, TENANT_ID, incluir_privado=False)
    for clave in ("nota", "medio_pago", "medio_pago_etiqueta", "cargado_por"):
        assert clave not in del_alumno[0], f"el alumno no recibe '{clave}'"
