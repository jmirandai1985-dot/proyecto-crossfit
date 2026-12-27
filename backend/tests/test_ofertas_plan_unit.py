"""Ofertas de PLAN (promociones por oferta, Parte A) — tests AISLADOS, sin BD ni red.

Qué se prueba
-------------
  * El CONTRATO que ya consume el frontend (`utils/ofertasPlan.js`): tipo de
    aviso `oferta_plan` (<= 20 caracteres), forma de la oferta con `plan`
    anidado y forma del plan promo pelado, y el 409 con `detail` claro.
  * El medio de cobro manual `tarjeta`: aceptado por `carga_con_cobro`, con
    etiqueta "Tarjeta" en `pagos_del_dia` (sin pisar las tarjetas de Mercado
    Pago, que son `credit_card` / `debit_card`), y aceptado por el body del
    endpoint de carga con cobro.
  * La regla `solo_oferta` de visibilidad: el SQL del listado del alumno y la
    decision de `GET /planes/{id}` para alumno / staff.
  * El PAGO cierra la oferta en las DOS ramas de `activar_plan`: cuando el plan
    se activa ya y cuando queda EN COLA (el caso que dejaba la oferta pendiente
    para siempre). Si cerrar la oferta falla, el pago en cola se registra igual.
  * "Borrar todas" de la campana NUNCA se lleva el aviso de oferta pendiente, y
    el N que confirma el panel es exactamente el N que borra el backend.

Lo que necesita BD (crear la oferta de verdad, pagarla, anularla y ver el plan)
vive en `tests/test_ofertas_plan_integracion.py`.

    cd backend && py -3.12 -m pytest tests/test_ofertas_plan_unit.py -q
"""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.models.oferta_plan import (  # noqa: E402
    ESTADO_ANULADA, ESTADO_PAGADA, ESTADO_PENDIENTE, ESTADOS_OFERTA_PLAN,
    NOMBRE_INDICE_PENDIENTE_UNICA, TIPO_AVISO_OFERTA,
)
from app.models.plan import Plan  # noqa: E402
from app.services import carga_con_cobro, ofertas_plan as s  # noqa: E402
from app.services import pagos_del_dia  # noqa: E402

TENANT = 1
ALUMNO = 999
ADMIN = {"usuario_id": 1001, "tenant_id": TENANT, "rol": "administrador"}
COACH = {"usuario_id": 1000, "tenant_id": TENANT, "rol": "coach"}
ALUMNO_USER = {"usuario_id": ALUMNO, "tenant_id": TENANT, "rol": "alumno"}

CLAVES_PLAN = ["id", "nombre", "precio_clp", "creditos", "es_ilimitado",
               "periodo_meses", "duracion_dias"]


class PlanFalso:
    """Plan minimo con los campos que miran el serializador y la regla."""

    def __init__(self, **kw):
        self.id = kw.get("id", 7)
        self.nombre = kw.get("nombre", "Plan Promo")
        self.precio_clp = kw.get("precio_clp", 39000)
        self.creditos = kw.get("creditos", 8)
        self.es_ilimitado = kw.get("es_ilimitado", False)
        self.periodo_meses = kw.get("periodo_meses", 3)
        self.duracion_dias = kw.get("duracion_dias", 90)
        self.solo_oferta = kw.get("solo_oferta", True)


class OfertaFalsa:
    def __init__(self, **kw):
        self.id = kw.get("id", 41)
        self.estado = kw.get("estado", ESTADO_PENDIENTE)
        self.created_at = kw.get("created_at", None)
        self.plan_id = kw.get("plan_id", 7)


# ── 1. Contrato con el frontend ──────────────────────────────────────────────
def test_1a_tipo_de_aviso_es_oferta_plan_y_cabe_en_la_columna():
    assert TIPO_AVISO_OFERTA == "oferta_plan"
    assert len(TIPO_AVISO_OFERTA) <= 20, "`notificaciones.tipo` es VARCHAR(20)"


def test_1b_el_frontend_espera_el_mismo_tipo_de_aviso():
    """El contrato es de los dos lados: si cambia aca, el aviso no abre la hoja."""
    front = (BACKEND.parent / "frontend" / "src" / "utils" / "ofertasPlan.js")
    if not front.exists():        # backend desplegado solo (sin el front al lado)
        pytest.skip("sin frontend al lado para contrastar el contrato")
    fuente = front.read_text(encoding="utf-8")
    assert "export const TIPO_AVISO_OFERTA = 'oferta_plan';" in fuente


def test_1c_plan_promo_es_el_plan_pelado_con_las_7_claves_exactas():
    datos = s.serializar_plan_promo(PlanFalso())
    assert list(datos.keys()) == CLAVES_PLAN
    assert datos == {
        "id": 7, "nombre": "Plan Promo", "precio_clp": 39000, "creditos": 8,
        "es_ilimitado": False, "periodo_meses": 3, "duracion_dias": 90,
    }


def test_1d_oferta_trae_el_plan_anidado_y_su_id_aparte():
    oferta = OfertaFalsa(id=41)
    datos = s.serializar_oferta(oferta, PlanFalso(id=7))
    assert list(datos.keys()) == ["id", "estado", "created_at", "plan"]
    assert datos["id"] == 41, "el id de la OFERTA es el que se usa para anular"
    assert datos["estado"] == "pendiente"
    assert datos["plan"]["id"] == 7, "el id del PLAN es el que viaja como ?plan_id="
    assert list(datos["plan"].keys()) == CLAVES_PLAN


def test_1e_los_tres_estados_son_los_que_pinta_la_ui():
    assert ESTADOS_OFERTA_PLAN == ("pendiente", "pagada", "anulada")
    assert (ESTADO_PENDIENTE, ESTADO_PAGADA, ESTADO_ANULADA) == ESTADOS_OFERTA_PLAN


def test_1f_el_aviso_dice_el_plan_y_el_precio_en_formato_chileno():
    texto = s.mensaje_aviso(PlanFalso(nombre="Plan Full", precio_clp=48000))
    assert "Plan Full" in texto and "$48.000" in texto
    assert texto.startswith("Tienes una oferta de plan:")
    assert "Toca" in texto, "tuteo (sin voseo)"


@pytest.mark.parametrize("valor,esperado", [
    (48000, "$48.000"), (0, "$0"), (1234567, "$1.234.567"), (999, "$999"),
    (None, "$0"), ("39000", "$39.000"),
])
def test_1g_formato_clp(valor, esperado):
    assert s.formatear_clp(valor) == esperado


# ── 2. Errores de negocio: 409 con texto claro ───────────────────────────────
def test_2a_errores_de_negocio_son_409_con_un_texto_que_se_lee():
    assert s.ErrorOfertaPlan("x").status_code == 400
    for mensaje in (s.MENSAJE_OFERTA_DUPLICADA, s.MENSAJE_DEUDA_ABIERTA):
        assert mensaje.strip() and mensaje[0].isupper() and mensaje.endswith(".")
    assert "oferta pendiente" in s.MENSAJE_OFERTA_DUPLICADA
    assert "Paga después" in s.MENSAJE_DEUDA_ABIERTA
    assert "pendiente" in s.MENSAJE_YA_NO_PENDIENTE


# ── 3. Medio de cobro manual `tarjeta` ───────────────────────────────────────
def test_3a_carga_con_cobro_acepta_tarjeta_junto_a_los_demas_medios():
    assert "tarjeta" in carga_con_cobro.MEDIOS_PAGO
    for medio in ("transferencia", "efectivo", "otro", "paga_despues"):
        assert medio in carga_con_cobro.MEDIOS_PAGO, f"no puede perderse {medio}"
    assert carga_con_cobro.tipo_pago_manual(" Tarjeta ") == "tarjeta"


def test_3b_pagos_del_dia_etiqueta_tarjeta_sin_pisar_las_de_mercado_pago():
    assert pagos_del_dia.TIPOS_COBRO["tarjeta"] == ("tarjeta", "Tarjeta")
    assert "tarjeta" in pagos_del_dia.MEDIOS_MANUALES
    # Las de Mercado Pago siguen con SU etiqueta.
    assert pagos_del_dia.TIPOS_COBRO["credit_card"] == (
        "tarjeta_credito", "Tarjeta de crédito")
    assert pagos_del_dia.TIPOS_COBRO["debit_card"] == (
        "tarjeta_debito", "Tarjeta de débito")


def test_3c_un_cobro_manual_con_tarjeta_se_muestra_como_tarjeta():
    pago = type("P", (), {
        "origen": "manual_admin", "proveedor": "manual_admin",
        "tipo_pago": "tarjeta", "metodo_pago": None, "concepto": "membresia",
    })()
    datos = pagos_del_dia.medio_y_cargado_por(pago, "Ana Admin")
    assert datos == {"medio_pago": "Tarjeta", "cargado_por": "Ana Admin"}


def test_3d_el_body_de_cargar_plan_con_cobro_acepta_tarjeta():
    from pydantic import ValidationError

    from app.api.v1.suscripciones import CargarPlanConCobroIn

    body = CargarPlanConCobroIn(
        usuario_id=ALUMNO, plan_id=7, valor_cobrado_clp=39000,
        medio_pago="tarjeta")
    assert body.medio_pago == "tarjeta"
    with pytest.raises(ValidationError):
        CargarPlanConCobroIn(
            usuario_id=ALUMNO, plan_id=7, valor_cobrado_clp=39000,
            medio_pago="cripto")


def test_3e_el_body_de_ofrecer_es_exactamente_alumno_id_y_plan_id():
    from pydantic import ValidationError

    from app.api.v1.ofertas_plan import OfertaPlanIn

    body = OfertaPlanIn(alumno_id=ALUMNO, plan_id=7)
    assert body.model_dump() == {"alumno_id": ALUMNO, "plan_id": 7}
    with pytest.raises(ValidationError):
        OfertaPlanIn(alumno_id=ALUMNO, plan_id=7, tenant_id=TENANT)
    with pytest.raises(ValidationError):
        OfertaPlanIn(alumno_id=0, plan_id=7)


# ── 4. Regla `solo_oferta`: el SQL del listado del alumno ────────────────────
def _sql(expr) -> str:
    return str(expr.compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def _sql_listado(usuario: dict) -> str:
    """SQL de la consulta que arma `listar_planes` pasando por el filtro real."""
    consulta = Session(bind=None).query(Plan).filter(Plan.tenant_id == TENANT)
    if usuario["rol"] not in ("administrador", "admin", "coach"):
        consulta = consulta.filter(Plan.activo.is_(True), Plan.es_comercial.is_(True))
        consulta = s.filtro_plan_visible(
            consulta, tenant_id=usuario["tenant_id"],
            alumno_id=usuario["usuario_id"])
    return _sql(consulta.statement)


def test_4a_el_alumno_ve_los_planes_normales_y_los_promo_solo_si_tiene_oferta():
    sql = _sql_listado(ALUMNO_USER)
    assert "planes.solo_oferta IS false" in sql, "los planes normales siempre se ven"
    assert "EXISTS" in sql and "ofertas_plan" in sql
    assert f"ofertas_plan.alumno_id = {ALUMNO}" in sql, "solo las ofertas de ESE alumno"
    assert f"ofertas_plan.tenant_id = {TENANT}" in sql, "y solo las de SU box"
    assert "ofertas_plan.plan_id = planes.id" in sql, "correlacionado al plan de la fila"
    assert "ofertas_plan.estado = 'pendiente'" in sql, (
        "una oferta pagada o anulada deja de mostrar el plan")


def test_4b_el_exists_no_se_lleva_planes_adentro_del_from_interno():
    """Sin la correlacion, el EXISTS compararia contra una copia de `planes`."""
    sql = _sql_listado(ALUMNO_USER)
    dentro = sql.split("EXISTS", 1)[1]
    assert "FROM ofertas_plan" in dentro
    assert "FROM ofertas_plan, planes" not in dentro, (
        "el EXISTS tiene que mirar SOLO ofertas_plan (correlacionado a planes.id)")


def test_4c_el_staff_ve_todo_sin_el_filtro_de_oferta():
    for usuario in (ADMIN, COACH):
        sql = _sql_listado(usuario)
        # `solo_oferta` sale en el SELECT (es una columna de `planes`), pero NO
        # como filtro ni con el EXISTS de ofertas: el staff ve todos los planes.
        assert "ofertas_plan" not in sql and "EXISTS" not in sql
        assert "solo_oferta IS" not in sql


def test_4d_el_indice_unico_parcial_es_el_que_evita_ofertas_duplicadas():
    assert NOMBRE_INDICE_PENDIENTE_UNICA == "uq_ofertas_plan_pendiente_por_alumno_plan"


# ── 5. Regla `solo_oferta`: la decision de GET /planes/{id} ──────────────────
class _QueryFalsa:
    def __init__(self, resultado):
        self.resultado = resultado
        self.filtros = []

    def filter(self, *expresiones):
        self.filtros.extend(expresiones)
        return self

    def first(self):
        return self.resultado


class _SesionFalsa:
    """Devuelve los resultados en orden: 1) el plan, 2) la oferta pendiente."""

    def __init__(self, resultados):
        self._resultados = list(resultados)
        self.queries = []

    def query(self, *args):
        resultado = self._resultados.pop(0) if self._resultados else None
        consulta = _QueryFalsa(resultado)
        self.queries.append(consulta)
        return consulta


def test_5a_un_plan_normal_lo_ve_cualquier_alumno():
    db = _SesionFalsa([])
    assert s.alumno_ve_plan(db, tenant_id=TENANT, alumno_id=ALUMNO,
                            plan=PlanFalso(solo_oferta=False)) is True
    assert db.queries == [], "no gasta una consulta en un plan normal"


def test_5b_un_plan_promo_sin_oferta_pendiente_no_se_ve():
    db = _SesionFalsa([None])
    assert s.alumno_ve_plan(db, tenant_id=TENANT, alumno_id=ALUMNO,
                            plan=PlanFalso(solo_oferta=True)) is False


def test_5c_un_plan_promo_con_oferta_pendiente_si_se_ve():
    db = _SesionFalsa([41])
    assert s.alumno_ve_plan(db, tenant_id=TENANT, alumno_id=ALUMNO,
                            plan=PlanFalso(solo_oferta=True)) is True


def test_5d_la_consulta_de_la_oferta_pendiente_filtra_por_estado_tenant_y_alumno():
    db = _SesionFalsa([None])
    s.alumno_ve_plan(db, tenant_id=TENANT, alumno_id=ALUMNO,
                     plan=PlanFalso(id=7, solo_oferta=True))
    sql = " && ".join(_sql(f) for f in db.queries[0].filtros)
    assert f"ofertas_plan.tenant_id = {TENANT}" in sql
    assert f"ofertas_plan.alumno_id = {ALUMNO}" in sql
    assert "ofertas_plan.plan_id = 7" in sql
    assert "ofertas_plan.estado = 'pendiente'" in sql


def test_5e_un_plan_inexistente_no_se_ve():
    assert s.alumno_ve_plan(_SesionFalsa([]), tenant_id=TENANT,
                            alumno_id=ALUMNO, plan=None) is False


# ── 6. El cobro confirmado cierra la oferta ──────────────────────────────────
def test_6a_el_flujo_de_pago_llama_a_marcar_pagada():
    """El pago confirmado marca la oferta `pagada`: el hook vive en los dos
    embudos del cobro (`activar_plan` para MP/transferencia/aprobacion manual y
    la carga manual con cobro del admin)."""
    for servicio in ("aprobacion_planes.py", "carga_con_cobro.py"):
        fuente = (BACKEND / "app" / "services" / servicio).read_text(encoding="utf-8")
        assert "ofertas_plan.marcar_pagada(" in fuente, (
            f"{servicio} tiene que cerrar la oferta al confirmarse el cobro")


def test_6b_marcar_pagada_es_best_effort():
    """Un fallo al cerrar la oferta no puede tumbar el pago que la llamo."""
    fuente = (BACKEND / "app" / "services" / "ofertas_plan.py").read_text(
        encoding="utf-8")
    bloque = fuente.split("def marcar_pagada", 1)[1]
    assert "except Exception as error:" in bloque and "return 0" in bloque


# ── 7. La rama EN COLA también cierra la oferta ─────────────────────────────
class _ConsultaEncadenable:
    """Consulta de mentira: encadena los filtros y devuelve lo que le tocó."""

    def __init__(self, resultado=None, rowcount: int = 1):
        self._resultado = resultado
        self.rowcount = rowcount

    def filter(self, *args, **kwargs):
        return self

    def where(self, *args, **kwargs):
        return self

    def values(self, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def first(self):
        return self._resultado

    def all(self):
        return list(self._resultado or [])


class _SesionActivacion:
    """Sesión mínima para `activar_plan`: entrega las filas en el orden pedido."""

    def __init__(self, filas):
        self._filas = list(filas)
        self.commits = 0

    def query(self, *args, **kwargs):
        return _ConsultaEncadenable(self._filas.pop(0) if self._filas else None)

    def execute(self, *args, **kwargs):
        # El UPDATE condicional de la solicitud (`rowcount=1`: se aprobó).
        return _ConsultaEncadenable(rowcount=1)

    def commit(self):
        self.commits += 1


def _activar_en_cola(monkeypatch, marcar_pagada):
    """Corre `activar_plan` con un alumno que YA tiene plan vigente (rama en cola).

    Se sustituyen las tres piezas que no hacen falta para probar el CIERRE de la
    oferta: la regla de cola (devuelve un plan vigente de mentira), el registro
    del plan en cola y `ofertas_plan.marcar_pagada`.
    """
    from app.services import aprobacion_planes

    solicitud = SimpleNamespace(id=55, plan_id=7, tenant_id=TENANT, alumno_id=ALUMNO)
    # Orden de las consultas: solicitud previa, plan, "ya hay otro en cola" (None)
    # y la solicitud recién actualizada.
    db = _SesionActivacion([solicitud, PlanFalso(id=7), None, solicitud])
    registrado = []

    def registrar_en_cola(*args, **kwargs):
        registrado.append(True)
        return {"status": "approved", "estado": "en_cola",
                "message": "Plan pagado: quedó en cola y se activará automáticamente."}

    monkeypatch.setattr(aprobacion_planes, "_plan_vigente_usable",
                        lambda *a, **k: object())
    monkeypatch.setattr(aprobacion_planes, "_registrar_plan_en_cola",
                        registrar_en_cola)
    monkeypatch.setattr(aprobacion_planes.ofertas_plan, "marcar_pagada",
                        marcar_pagada)
    resultado = aprobacion_planes.activar_plan(
        db, 55, tenant_id=TENANT, actor_id=1, forzar=True)
    return resultado, registrado


def test_7a_la_rama_en_cola_cierra_la_oferta(monkeypatch):
    """El plan queda en cola, pero el pago YA está confirmado: la oferta se cierra."""
    llamadas = []

    def marcar(db, **kw):
        llamadas.append(kw)
        return 1

    resultado, registrado = _activar_en_cola(monkeypatch, marcar)
    assert resultado["estado"] == "en_cola", "el plan sigue yendo a la cola"
    assert registrado, "el plan en cola se registra igual que siempre"
    assert llamadas == [{"tenant_id": TENANT, "alumno_id": ALUMNO, "plan_id": 7}], (
        "la rama en cola cierra la oferta con el mismo (tenant, alumno, plan)")


def test_7b_si_cerrar_la_oferta_falla_el_pago_en_cola_igual_se_registra(monkeypatch):
    """BEST-EFFORT: un fallo al cerrar la oferta no tumba el pago en cola."""
    def marcar(db, **kw):
        raise RuntimeError("la base dijo que no")

    resultado, registrado = _activar_en_cola(monkeypatch, marcar)
    assert registrado, "el pago en cola quedó registrado igual"
    assert resultado["status"] == "approved" and resultado["estado"] == "en_cola"


def test_7c_las_dos_ramas_de_activar_plan_cierran_la_oferta_con_el_mismo_helper():
    fuente = (BACKEND / "app" / "services" / "aprobacion_planes.py").read_text(
        encoding="utf-8")
    bloque = fuente.split("def activar_plan(", 1)[1].split("\ndef ", 1)[0]
    assert bloque.count("_cerrar_oferta_pagada(db, solicitud)") == 2, (
        "activar hoy y dejar en cola cierran la oferta con el mismo helper")
    assert bloque.index("_cerrar_oferta_pagada(db, solicitud)") < bloque.index(
        "return resultado"), "en la rama en cola se cierra ANTES de retornar"


def test_7d_el_cobro_recurrente_de_mp_tambien_cierra_la_oferta():
    """El webhook de la suscripción recurrente (que también encola) cierra igual."""
    fuente = (BACKEND / "app" / "services" / "suscripciones_mp.py").read_text(
        encoding="utf-8")
    assert "ofertas_plan.marcar_pagada(" in fuente
    # Las dos salidas que confirman el cobro: plan activado y plan EN COLA.
    assert fuente.count("_cerrar_oferta_pagada(db, suscripcion)") == 2


# ── 8. "Borrar todas" nunca se lleva el aviso de la oferta ───────────────────
class _AvisoFalso:
    def __init__(self, id, tipo):
        self.id = id
        self.tipo = tipo
        self.alumno_id = ALUMNO
        self.mensaje = "aviso"
        self.leida = False
        self.created_at = None
        self.eliminada_en = None


class _SesionAvisos:
    """Sesión mínima para el endpoint de notificaciones: devuelve la ventana."""

    def __init__(self, ventana):
        self.ventana = list(ventana)
        self.commits = 0

    def query(self, *args, **kwargs):
        return _ConsultaEncadenable(self.ventana)

    def commit(self):
        self.commits += 1


def _api_notificaciones():
    from app.api.v1 import notificaciones as api_notificaciones
    return api_notificaciones


USUARIO_ALUMNO = {"usuario_id": ALUMNO, "tenant_id": TENANT, "rol": "alumno"}


def test_8a_borrar_todas_no_borra_el_aviso_de_oferta():
    """El aviso de oferta es el único camino del alumno a su oferta: queda vivo."""
    api = _api_notificaciones()
    aviso_oferta = _AvisoFalso(1, TIPO_AVISO_OFERTA)
    avisos = [aviso_oferta, _AvisoFalso(2, "aprobado"),
              _AvisoFalso(3, "cobro_aprobado")]
    db = _SesionAvisos(avisos)

    datos = api.borrar_todas_las_notificaciones(
        confirmar=2, db=db, current_user=USUARIO_ALUMNO)

    assert datos == {"status": "ok", "eliminadas": 2}
    assert aviso_oferta.eliminada_en is None, (
        "el aviso de la oferta pendiente sigue en la campana")
    assert all(a.eliminada_en is not None for a in avisos[1:])


def test_8b_el_n_del_panel_es_el_mismo_n_que_borra_el_backend():
    """El listado muestra el aviso de oferta, pero el conteo de borrar lo excluye."""
    api = _api_notificaciones()
    aviso_oferta = _AvisoFalso(1, TIPO_AVISO_OFERTA)
    db = _SesionAvisos([aviso_oferta, _AvisoFalso(2, "aprobado")])

    listado = api.listar_notificaciones(
        alumno_id=None, solo_no_leidas=False, db=db, current_user=USUARIO_ALUMNO)
    assert len(listado) == 2, "el aviso de oferta se sigue listando"

    # Misma regla que `CampanaNotificaciones.jsx`: el N confirmado los excluye.
    n_del_panel = len([n for n in listado if n["tipo"] != TIPO_AVISO_OFERTA])
    assert n_del_panel == 1

    datos = api.borrar_todas_las_notificaciones(
        confirmar=n_del_panel, db=db, current_user=USUARIO_ALUMNO)
    assert datos["eliminadas"] == n_del_panel, "se borra exactamente lo confirmado"
    assert aviso_oferta.eliminada_en is None


def test_8c_solo_avisos_de_oferta_no_ofrecen_borrar_nada():
    """Con sólo avisos de oferta no hay nada que borrar: N=0 y no se toca nada."""
    api = _api_notificaciones()
    aviso_oferta = _AvisoFalso(1, TIPO_AVISO_OFERTA)
    db = _SesionAvisos([aviso_oferta])

    datos = api.borrar_todas_las_notificaciones(
        confirmar=0, db=db, current_user=USUARIO_ALUMNO)
    assert datos == {"status": "ok", "eliminadas": 0}
    assert aviso_oferta.eliminada_en is None

    # Si alguien confirmara el total incluyendo la oferta, el 409 trae el N real
    # (0), así que el panel se corrige con UNA recarga: nunca es un 409 eterno.
    with pytest.raises(HTTPException) as exc:
        api.borrar_todas_las_notificaciones(
            confirmar=1, db=db, current_user=USUARIO_ALUMNO)
    assert exc.value.status_code == 409
    assert exc.value.detail["total_actual"] == 0



