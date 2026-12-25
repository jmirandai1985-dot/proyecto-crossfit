"""Unitarios de los PLANES DIFERIDOS ("paga despues") con sesion falsa (sin BD).

Cubre, aislado (sin base real y con `EMAIL_MODO=noop`):

* `estado_por_fecha` y `dias_vencido` (puros).
* la ventana de la fecha de pago: ausente, pasada, hoy, +90 y +91 dias.
* la regla "una sola deuda abierta" (el 409 de la carga y el indice unico
  parcial declarado en el modelo).
* la carga con `paga_despues`: plan ACTIVO, deuda `pendiente`, SIN `Pago` ni
  `TransaccionFinanciera`, auditoria propia y correo propio.
* el reintento idempotente devuelve la deuda existente.
* los dos correos se renderizan con el copy esperado y escapan el nombre/plan.
"""
import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.models.pago import Pago  # noqa: E402
from app.models.pago_diferido import (  # noqa: E402
    ESTADO_EN_REVISION,
    ESTADO_PAGADO,
    ESTADO_PENDIENTE,
    NOMBRE_INDICE_ABIERTA_UNICA,
    PagoDiferido,
    es_deuda_abierta_duplicada,
)
from app.models.suscripcion import Suscripcion  # noqa: E402
from app.models.transaccion_financiera import TransaccionFinanciera  # noqa: E402
from app.models.usuario import RolUsuario  # noqa: E402
from app.services import carga_con_cobro as carga  # noqa: E402
from app.services import email_service  # noqa: E402
from app.services import pagos_diferidos as pd  # noqa: E402

HOY = date(2026, 12, 16)
TENANT = 1
ADMIN_ID = 900


# ── Sesion falsa (mismo patron que test_carga_con_cobro_unit.py) ──────────────
class _Query:
    def __init__(self, sesion, modelo):
        self.sesion = sesion
        self.modelo = modelo

    def filter(self, *args, **kwargs):
        return self

    def with_for_update(self):
        return self

    def join(self, *args, **kwargs):
        return self

    def outerjoin(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def first(self):
        return self.sesion.siguiente(self.modelo)

    def all(self):
        return self.sesion.siguiente(self.modelo)


class _Sesion:
    """Sesion falsa: devuelve resultados encolados por modelo y registra adds."""

    def __init__(self, resultados):
        self.resultados = {k: list(v) for k, v in resultados.items()}
        self.added = []
        self.pending = []
        self.next_id = 1
        self.committed = False
        self.rolled_back = False

    def query(self, modelo, *args):
        # `db.query(Plan.nombre)` / `db.query(PagoDiferido.id)` llegan con una
        # columna: se encola (y se busca) por el MODELO, no por la columna.
        return _Query(self, getattr(modelo, "class_", modelo))

    def siguiente(self, modelo):
        cola = self.resultados.get(modelo, [])
        if not cola:
            return None
        return cola.pop(0)

    def add(self, obj):
        self.added.append(obj)
        self.pending.append(obj)

    def flush(self):
        for obj in self.pending:
            if getattr(obj, "id", None) is None:
                obj.id = self.next_id
                self.next_id += 1
        self.pending.clear()

    def commit(self):
        self.committed = True

    def refresh(self, obj):
        return None

    def rollback(self):
        self.rolled_back = True


def _plan(**extra):
    datos = dict(id=50, tenant_id=TENANT, nombre="Plan Full", precio_clp=60000,
                 creditos=12, es_ilimitado=False, duracion_dias=30,
                 periodo_meses=None, es_comercial=True, activo=True,
                 disciplina_id=None)
    datos.update(extra)
    return SimpleNamespace(**datos)


def _alumno(**extra):
    datos = dict(id=7, tenant_id=TENANT, rol=RolUsuario.alumno,
                 nombre="Ana Pérez", correo="ana@box.test",
                 descuento_convenio_pct=None)
    datos.update(extra)
    return SimpleNamespace(**datos)


def _contexto_diferido(monkeypatch, *, alumno=None, plan=None, deuda_abierta=None,
                       suscripciones=None):
    """Sesion falsa para `cargar_plan_con_cobro` con `paga_despues`."""
    monkeypatch.setattr(carga, "hoy_santiago", lambda: HOY)
    monkeypatch.setattr(carga, "ahora_santiago",
                        lambda: datetime(2026, 12, 16, 12, 0))
    auditorias = []
    monkeypatch.setattr(carga, "registrar_auditoria",
                        lambda db, **kw: auditorias.append(kw))
    correos = []
    monkeypatch.setattr(
        email_service, "enviar_email_pago_diferido_cargado",
        lambda **kw: correos.append(kw) or True)
    resultados = {
        carga.Usuario: [alumno or _alumno()],
        carga.Plan: [plan or _plan()],
        # idempotencia por clave (no existe), recurrente, suscripciones, Prueba
        carga.Suscripcion: [None, None, list(suscripciones or []), []],
        PagoDiferido: [deuda_abierta],
    }
    return _Sesion(resultados), auditorias, correos


def _cargar_diferido(db, **extra):
    datos = dict(
        tenant_id=TENANT, actor_id=ADMIN_ID, alumno_id=7, plan_id=50,
        valor_cobrado_clp=55000, medio_pago="paga_despues",
        fecha_pago=date(2027, 1, 7), nota=None, guardar_descuento=False,
        idempotencia="clave_1", avisar_por_correo=False,
        background_tasks=None,
    )
    datos.update(extra)
    return carga.cargar_plan_con_cobro(db, **datos)


# ── Puros: estado por fecha y dias vencido ───────────────────────────────────
def test_estado_por_fecha_antes_hoy_vencido():
    assert pd.estado_por_fecha(date(2027, 1, 7), date(2026, 12, 16)) == "antes"
    assert pd.estado_por_fecha(date(2026, 12, 16), date(2026, 12, 16)) == "hoy"
    assert pd.estado_por_fecha(date(2026, 12, 15), date(2026, 12, 16)) == "vencido"
    # Acepta texto ISO (lo que devuelve el front) y no revienta sin dato.
    assert pd.estado_por_fecha("2026-12-15", "2026-12-16") == "vencido"
    assert pd.estado_por_fecha(None, date(2026, 12, 16)) == "antes"


def test_dias_vencido_cuenta_solo_atrasos():
    assert pd.dias_vencido(date(2026, 12, 10), date(2026, 12, 16)) == 6
    assert pd.dias_vencido(date(2026, 12, 16), date(2026, 12, 16)) == 0
    assert pd.dias_vencido(date(2027, 1, 7), date(2026, 12, 16)) == 0


def test_mostrar_aviso_sale_el_dia_de_pago_y_una_vez_al_dia_vencido():
    hoy = date(2026, 12, 16)
    # El dia de pago sale (nunca se le mostro).
    assert pd.mostrar_aviso(ESTADO_PENDIENTE, hoy, None, hoy) is True
    # Ya se le mostro hoy: no vuelve a salir el mismo dia.
    assert pd.mostrar_aviso(ESTADO_PENDIENTE, hoy, hoy, hoy) is False
    # Vencida: sale una vez al dia (el aviso de ayer no bloquea el de hoy).
    assert pd.mostrar_aviso(
        ESTADO_PENDIENTE, date(2026, 12, 10), date(2026, 12, 15), hoy) is True
    assert pd.mostrar_aviso(
        ESTADO_PENDIENTE, date(2026, 12, 10), hoy, hoy) is False
    # Antes de la fecha: no sale. Con el comprobante en revision: no sale.
    assert pd.mostrar_aviso(
        ESTADO_PENDIENTE, date(2027, 1, 7), None, hoy) is False
    assert pd.mostrar_aviso(
        ESTADO_EN_REVISION, date(2026, 12, 10), None, hoy) is False
    assert pd.mostrar_aviso(
        ESTADO_PAGADO, date(2026, 12, 10), None, hoy) is False


# ── Validacion de la fecha de pago (ausente, pasada, hoy, +90, +91) ──────────
def test_validar_fecha_pago_ausente_se_rechaza():
    with pytest.raises(pd.ErrorPagoDiferido) as error:
        pd.validar_fecha_pago(None, HOY)
    assert error.value.status_code == 422


def test_validar_fecha_pago_pasada_se_rechaza():
    with pytest.raises(pd.ErrorPagoDiferido) as error:
        pd.validar_fecha_pago(date(2026, 12, 15), HOY)
    assert error.value.status_code == 422
    assert "anterior a hoy" in error.value.detalle


def test_validar_fecha_pago_hoy_y_90_dias_se_aceptan():
    assert pd.validar_fecha_pago(date(2026, 12, 16), HOY) == date(2026, 12, 16)
    assert pd.validar_fecha_pago("2027-03-16", HOY) == date(2027, 3, 16)
    # 16-12-2026 + 90 dias = 16-03-2027 (limite exacto, entra).
    assert pd.validar_fecha_pago("2027-03-16", HOY) == date(2027, 3, 16)


def test_validar_fecha_pago_91_dias_se_rechaza():
    with pytest.raises(pd.ErrorPagoDiferido) as error:
        pd.validar_fecha_pago(date(2027, 3, 17), HOY)
    assert error.value.status_code == 422
    assert "90" in error.value.detalle


# ── Regla: una sola deuda abierta por alumno ─────────────────────────────────
def test_el_modelo_declara_el_indice_unico_parcial_de_deuda_abierta():
    indices = [arg for arg in PagoDiferido.__table_args__
               if getattr(arg, "name", None) == NOMBRE_INDICE_ABIERTA_UNICA]
    assert len(indices) == 1
    indice = indices[0]
    assert indice.unique is True
    assert [c.name for c in indice.columns] == ["tenant_id", "alumno_id"]
    predicado = str(indice.dialect_options["postgresql"]["where"])
    assert "pendiente" in predicado and "en_revision" in predicado


def test_es_deuda_abierta_duplicada_reconoce_la_violacion_del_indice():
    error = IntegrityError(
        "INSERT", {},
        Exception(f'duplicate key value violates unique constraint '
                  f'"{NOMBRE_INDICE_ABIERTA_UNICA}"'))
    assert es_deuda_abierta_duplicada(error) is True
    otro = IntegrityError("INSERT", {}, Exception("otra cosa"))
    assert es_deuda_abierta_duplicada(otro) is False


def test_segunda_deuda_abierta_responde_409(monkeypatch):
    existente = SimpleNamespace(id=99, estado=ESTADO_PENDIENTE)
    db, auditorias, correos = _contexto_diferido(
        monkeypatch, deuda_abierta=existente)
    with pytest.raises(carga.ErrorCargaConCobro) as error:
        _cargar_diferido(db)
    assert error.value.status_code == 409
    assert error.value.motivo == "pago_diferido_abierto"
    assert not db.added
    assert not auditorias and not correos


# ── Carga con "paga despues" ─────────────────────────────────────────────────
def test_paga_despues_activa_el_plan_sin_pago_ni_transaccion(monkeypatch):
    alumno = _alumno()
    db, auditorias, correos = _contexto_diferido(
        monkeypatch, alumno=alumno, suscripciones=[])

    resultado = _cargar_diferido(db, fecha_pago=date(2027, 1, 7))

    suscripciones = [o for o in db.added if isinstance(o, Suscripcion)]
    deudas = [o for o in db.added if isinstance(o, PagoDiferido)]
    assert len(suscripciones) == 1 and len(deudas) == 1
    assert not [o for o in db.added if isinstance(o, Pago)]
    assert not [o for o in db.added if isinstance(o, TransaccionFinanciera)]

    suscripcion, deuda = suscripciones[0], deudas[0]
    assert suscripcion.estado.value == "activo"
    assert suscripcion.precio_pagado_clp == 55000
    assert suscripcion.pago_id is None
    assert deuda.suscripcion_id == suscripcion.id
    assert deuda.plan_id == 50
    assert deuda.alumno_id == 7
    assert deuda.monto_clp == 55000
    assert deuda.fecha_pago == date(2027, 1, 7)
    assert deuda.estado == ESTADO_PENDIENTE
    assert deuda.creado_por == ADMIN_ID
    assert deuda.pago_id is None and deuda.pagado_en is None

    assert resultado["medio_pago"] == "paga_despues"
    assert resultado["pago_diferido_id"] == deuda.id
    assert resultado["fecha_pago"] == "2027-01-07"
    assert resultado["pago_id"] is None
    assert resultado["es_cortesia"] is False

    detalle = auditorias[-1]["detalle"]
    assert detalle["accion"] == "cargar_plan_pago_diferido"
    assert detalle["pago_diferido_id"] == deuda.id
    assert detalle["monto"] == 55000
    assert detalle["fecha_pago"] == "2027-01-07"
    assert detalle["actor_id"] == ADMIN_ID

    # El correo A sale SIEMPRE con este medio (aunque avisar_por_correo=False).
    assert len(correos) == 1
    assert correos[0]["plan"] == "Plan Full"
    assert correos[0]["monto"] == 55000
    assert correos[0]["fecha_pago"] == date(2027, 1, 7)
    assert correos[0]["correo"] == "ana@box.test"


def test_paga_despues_exige_fecha_valida(monkeypatch):
    db, _, _ = _contexto_diferido(monkeypatch)
    with pytest.raises(carga.ErrorCargaConCobro) as error:
        _cargar_diferido(db, fecha_pago=None)
    assert error.value.status_code == 422
    assert error.value.motivo == "fecha_pago_invalida"
    assert not db.added

    db2, _, _ = _contexto_diferido(monkeypatch)
    with pytest.raises(carga.ErrorCargaConCobro) as error2:
        _cargar_diferido(db2, fecha_pago=date(2027, 3, 17))
    assert error2.value.status_code == 422
    assert not db2.added


def test_paga_despues_no_admite_cortesia(monkeypatch):
    db, _, _ = _contexto_diferido(monkeypatch)
    with pytest.raises(carga.ErrorCargaConCobro) as error:
        _cargar_diferido(db, valor_cobrado_clp=0)
    assert error.value.status_code == 422
    assert error.value.motivo == "valor_diferido_invalido"
    assert not db.added


def test_fecha_pago_se_ignora_con_otro_medio(monkeypatch):
    """Una transferencia normal con `fecha_pago` sigue creando su `Pago`."""
    db, auditorias, _ = _contexto_diferido(monkeypatch, suscripciones=[])
    resultado = _cargar_diferido(
        db, medio_pago="transferencia", fecha_pago="no-es-fecha")
    assert resultado["pago_diferido_id"] is None
    assert resultado["fecha_pago"] is None
    assert len([o for o in db.added if isinstance(o, Pago)]) == 1
    assert not [o for o in db.added if isinstance(o, PagoDiferido)]
    assert auditorias[-1]["detalle"]["accion"] == "cargar_plan_con_cobro"


def test_reintento_idempotente_devuelve_la_deuda_existente(monkeypatch):
    monkeypatch.setattr(carga, "hoy_santiago", lambda: HOY)
    suscripcion = SimpleNamespace(
        id=3, tenant_id=TENANT, usuario_id=7, plan_id=50, estado="activo",
        creditos_totales=12, creditos_disponibles=12,
        fecha_inicio=date(2027, 1, 1), fecha_expiracion=date(2027, 1, 31),
        proxima_recarga=None, recargas_pendientes=None,
        precio_pagado_clp=55000, pago_id=None, created_at=None)
    deuda = SimpleNamespace(id=44, suscripcion_id=3, tenant_id=TENANT,
                            fecha_pago=date(2027, 1, 7), estado=ESTADO_PENDIENTE)
    db = _Sesion({PagoDiferido: [deuda], carga.Plan: [_plan()],
                  carga.Usuario: [_alumno()]})

    resultado = carga._resultado_existente_suscripcion(db, suscripcion)

    assert resultado["idempotente"] is True
    assert resultado["pago_diferido_id"] == 44
    assert resultado["fecha_pago"] == "2027-01-07"
    assert resultado["medio_pago"] == "paga_despues"
    assert resultado["pago_id"] is None


# ── Comprobante: solo URLs del almacenamiento privado de vouchers ────────────
def test_url_de_comprobante_privada_se_acepta():
    url = "/privado/vouchers/voucher_abc123.pdf"
    assert pd.validar_url_voucher_privada(url) == url


@pytest.mark.parametrize("url", [
    "",
    None,
    "/static/uploads/voucher_abc.jpg",       # almacenamiento publico
    "https://ejemplo.test/voucher.jpg",       # dominio externo
    "/privado/vouchers/../secreto.pdf",       # traversal
    "/privado/vouchers/sub/carpeta.pdf",      # subcarpeta
    "/privado/vouchers/",                     # sin archivo
])
def test_url_de_comprobante_invalida_se_rechaza(url):
    with pytest.raises(pd.ErrorPagoDiferido) as error:
        pd.validar_url_voucher_privada(url)
    assert error.value.status_code == 422
    assert error.value.codigo == "voucher_invalido"


# ── Correos: copy esperado, mobile first y escapado ──────────────────────────
def test_correo_cargado_renderiza_el_copy_esperado():
    asunto, html = email_service.render_email_pago_diferido_cargado(
        "Ana Pérez", "Plan Full", 55000, date(2027, 1, 7))

    assert asunto == "Tu plan Plan Full ya está activo, pagas después"
    for texto in (
        "Aquí nadie entrena solo.",
        "Hola, Ana Pérez. Tu plan Plan Full ya está activo.",
        "TU PLAN",
        "DETALLE DE TU PLAN",
        "7 de enero de 2027",
        "Saldo a pagar",
        "$55.000",
        "POR QUÉ ENTRENAS",
        "ESTAMOS CONTIGO",
        "EL DÍA DE PAGO",
        "Nos vemos en el box.",
        "Equipo Urban Training Box",
        "Urban Training Box — CrossFit Maipú",
        "Ya puedes reservar tus clases desde hoy",
        # Franja naranja y ancho maximo del correo (mobile first).
        "#f97316",
        "max-width:600px",
        "#f4f4f5",
    ):
        assert texto in html, texto
    # Sin boton de "Reservar clase" y sin emojis.
    assert "Reservar clase" not in html
    assert "http://localhost" not in html


def test_correo_pagado_renderiza_el_copy_esperado():
    asunto, html = email_service.render_email_pago_diferido_pagado(
        "Ana Pérez", "Plan Full", 55000, date(2026, 12, 16),
        vence_el=date(2027, 1, 31))

    assert asunto == "Recibimos tu pago, ya estás al día"
    for texto in (
        "Recibimos tu pago",
        "Hola, Ana Pérez. Pagaste el saldo pendiente de $55.000 por el plan "
        "Plan Full. Con este pago ya estás al día.",
        "Monto pagado",
        "16 de diciembre de 2026",
        "Tu plan vence el",
        "31 de enero de 2027",
        "Recuerda tu fecha de vencimiento para renovar a tiempo.",
        "Gracias por ser parte de la manada Urban.",
        "Equipo Urban Training Box",
        "Urban Training Box — CrossFit Maipú",
        "max-width:600px",
    ):
        assert texto in html, texto


def test_correos_escapan_nombre_y_plan_con_caracteres_especiales():
    nombre = '<script>alert("x")</script> & Cía'
    plan = "Plan <b>Full</b> & más"

    asunto_a, html_a = email_service.render_email_pago_diferido_cargado(
        nombre, plan, 55000, date(2027, 1, 7))
    assert "<script>" not in html_a
    assert "&lt;script&gt;" in html_a
    assert "&amp; Cía" in html_a
    assert "<b>Full</b>" not in html_a
    assert "&lt;b&gt;Full&lt;/b&gt;" in html_a
    # El asunto NO es HTML (lo sanea `_limpiar_header` al enviar): solo se
    # verifica que sea una linea y que no rompa el render del correo.
    assert "\n" not in asunto_a and "\r" not in asunto_a
    assert "ya está activo" in asunto_a

    _asunto_b, html_b = email_service.render_email_pago_diferido_pagado(
        nombre, plan, 55000, date(2026, 12, 16), vence_el=None)
    assert "<script>" not in html_b
    assert "&lt;script&gt;" in html_b
    assert "<b>Full</b>" not in html_b
    # Sin fecha de vencimiento el campo no se inventa.
    assert "Tu plan vence el" in html_b
    assert "—" in html_b


def test_enviar_correos_sin_destinatario_no_intenta_nada():
    assert email_service.enviar_email_pago_diferido_cargado(
        "Ana", "", "Plan Full", 55000, date(2027, 1, 7)) is False
    assert email_service.enviar_email_pago_diferido_pagado(
        "Ana", "   ", "Plan Full", 55000, date(2026, 12, 16)) is False


# ── Vista del alumno (etiqueta + pop-up) ─────────────────────────────────────
def _deuda(**extra):
    datos = dict(id=44, tenant_id=TENANT, alumno_id=7, suscripcion_id=3,
                 plan_id=50, monto_clp=55000, fecha_pago=date(2027, 1, 7),
                 estado=ESTADO_PENDIENTE, voucher_url=None,
                 voucher_subido_en=None, comentario_admin=None,
                 ultimo_aviso_fecha=None, pago_id=None, pagado_en=None,
                 aprobado_por=None, creado_por=ADMIN_ID)
    datos.update(extra)
    return SimpleNamespace(**datos)


def test_vista_alumno_arma_la_etiqueta_y_el_aviso():
    db = _Sesion({pd.Plan: [("Plan Full",)]})
    vista = pd.vista_alumno(db, _deuda(), hoy=date(2026, 12, 16))
    assert vista["plan_nombre"] == "Plan Full"
    assert vista["monto_clp"] == 55000
    assert vista["fecha_pago"] == "2027-01-07"
    assert vista["estado_fecha"] == "antes"
    assert vista["dias_vencido"] == 0
    assert vista["mostrar_aviso"] is False

    db2 = _Sesion({pd.Plan: [("Plan Full",)]})
    vencida = _deuda(fecha_pago=date(2026, 12, 10))
    vista2 = pd.vista_alumno(db2, vencida, hoy=date(2026, 12, 16))
    assert vista2["estado_fecha"] == "vencido"
    assert vista2["dias_vencido"] == 6
    assert vista2["mostrar_aviso"] is True

    db3 = _Sesion({pd.Plan: [("Plan Full",)]})
    vista3 = pd.vista_alumno(
        db3, _deuda(fecha_pago=date(2026, 12, 10),
                    ultimo_aviso_fecha=date(2026, 12, 16)),
        hoy=date(2026, 12, 16))
    assert vista3["mostrar_aviso"] is False


# ── Vista del admin (lista GET /pagos-diferidos) ─────────────────────────────
def test_vista_admin_expone_la_suscripcion_de_la_deuda():
    """`suscripcion_id` viaja en la lista del admin (solo lectura).

    La ficha del alumno lo necesita para marcar la suscripcion exacta a la que
    pertenece la deuda; sin el campo la marca no se puede ubicar.
    """
    deuda = _deuda(id=44, suscripcion_id=3)
    vista = pd.vista_admin(deuda, "Ana Pérez", "Plan Full", HOY)
    assert vista["suscripcion_id"] == 3
    # Es el id de la SUSCRIPCION, no el de la deuda ni el del plan.
    assert vista["suscripcion_id"] != vista["id"]
    assert vista["suscripcion_id"] != deuda.plan_id
    assert vista["id"] == 44

    # Una deuda sin suscripcion (dato viejo o suscripcion borrada) devuelve None
    # y la fila igual se arma: la ficha simplemente no marca nada extra.
    sin_suscripcion = pd.vista_admin(
        _deuda(suscripcion_id=None), "Ana Pérez", "Plan Full", HOY)
    assert sin_suscripcion["suscripcion_id"] is None
    assert sin_suscripcion["alumno_id"] == 7
    assert sin_suscripcion["monto_clp"] == 55000


# ── Resumen del box (GET /pagos-diferidos/resumen) ───────────────────────────
def test_resumen_cuenta_vence_hoy_ademas_de_vencidos(monkeypatch):
    """`vence_hoy` = deudas ABIERTAS cuya fecha de pago es HOY (dia de Chile).

    El resumen sale de `listar_abiertas` (mismo conjunto que `cantidad`: solo
    `pendiente`/`en_revision` y del tenant); el estado por fecha lo calcula
    `estado_por_fecha` con el dia de Chile. `vence_hoy` y `vencidos` no se
    solapan: hoy es aviso, antes de hoy es atraso. Los tres campos de siempre
    no cambian.
    """
    monkeypatch.setattr(pd, "hoy_santiago", lambda: HOY)
    filas = [
        # Se cobra HOY (pendiente) -> cuenta en vence_hoy.
        (_deuda(id=1, fecha_pago=HOY), "Ana Pérez", "Plan Full"),
        # Se cobra HOY con el comprobante en revision -> tambien es deuda abierta.
        (_deuda(id=2, fecha_pago=HOY, estado=ESTADO_EN_REVISION), "Bea Soto", "Plan Full"),
        # Fecha pasada -> vencida.
        (_deuda(id=3, fecha_pago=date(2026, 12, 14)), "Camila Rojas", "Plan Full"),
        # Fecha futura -> a tiempo (ni vence hoy ni vencida).
        (_deuda(id=4, fecha_pago=date(2027, 1, 7)), "Daniela Paz", "Plan Full"),
    ]
    # La sesion falsa encola resultados por modelo: `[filas]` = UNA consulta que
    # devuelve esas 4 filas (cada fila es (deuda, alumno_nombre, plan_nombre)).
    db = _Sesion({PagoDiferido: [filas]})

    resultado = pd.resumen(db, tenant_id=TENANT)

    assert resultado["cantidad"] == 4
    assert resultado["total_clp"] == 4 * 55000
    assert resultado["vence_hoy"] == 2
    assert resultado["vencidos"] == 1
    # Solo se agrega `vence_hoy`: los campos de la tarjeta siguen iguales.
    assert set(resultado) == {"cantidad", "total_clp", "vencidos", "vence_hoy"}


def test_resumen_sin_deudas_abiertas_devuelve_ceros(monkeypatch):
    monkeypatch.setattr(pd, "hoy_santiago", lambda: HOY)
    db = _Sesion({PagoDiferido: [[]]})

    assert pd.resumen(db, tenant_id=TENANT) == {
        "cantidad": 0, "total_clp": 0, "vencidos": 0, "vence_hoy": 0,
    }
