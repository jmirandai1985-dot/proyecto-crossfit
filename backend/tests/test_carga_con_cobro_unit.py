"""Unitarios del servicio `carga_con_cobro` con una sesion falsa (sin BD)."""
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.models.pago import Pago  # noqa: E402
from app.models.suscripcion import Suscripcion  # noqa: E402
from app.models.transaccion_financiera import TransaccionFinanciera  # noqa: E402
from app.models.usuario import RolUsuario  # noqa: E402
from app.services import carga_con_cobro as svc  # noqa: E402

HOY = date(2026, 12, 16)
TENANT = 1
ADMIN_ID = 900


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
        return _Query(self, modelo)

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
                 periodo_meses=None, es_comercial=True, activo=True)
    datos.update(extra)
    return SimpleNamespace(**datos)


def _alumno(**extra):
    datos = dict(id=7, tenant_id=TENANT, rol=RolUsuario.alumno,
                 nombre="Ana Perez", correo="ana@box.test",
                 descuento_convenio_pct=None)
    datos.update(extra)
    return SimpleNamespace(**datos)


def _suscripcion(**extra):
    datos = dict(id=3, tenant_id=TENANT, usuario_id=7, plan_id=50,
                 estado="activo", creditos_totales=12, creditos_disponibles=12,
                 fecha_inicio=date(2026, 12, 1),
                 fecha_expiracion=date(2026, 12, 20),
                 proxima_recarga=None, recargas_pendientes=None,
                 precio_pagado_clp=None)
    datos.update(extra)
    return SimpleNamespace(**datos)


def _contexto(monkeypatch, *, suscripciones=None, recurrente=None,
              gemela=None, pago_existente=None, alumno=None, plan=None,
              pago_obj=None, sin_clave=False):
    monkeypatch.setattr(svc, "hoy_santiago", lambda: HOY)
    monkeypatch.setattr(svc, "ahora_santiago",
                        lambda: datetime(2026, 12, 16, 12, 0))
    auditorias = []
    monkeypatch.setattr(
        svc, "registrar_auditoria",
        lambda db, **kw: auditorias.append(kw))
    resultados = {}
    if alumno is not None:
        resultados[svc.Usuario] = [alumno]
    if plan is not None:
        resultados[svc.Plan] = [plan]
    if sin_clave:
        resultados[svc.Suscripcion] = [
            recurrente, gemela, list(suscripciones or []), []]
    else:
        # 1ª consulta: idempotencia por clave (no existe); luego recurrente,
        # suscripciones del alumno y la consulta de Prueba.
        resultados[svc.Suscripcion] = [
            None, recurrente, list(suscripciones or []), []]
    if pago_obj is not None:
        resultados[svc.Pago] = [pago_obj]
    return _Sesion(resultados), auditorias


def _cargar(db, **extra):
    datos = dict(
        tenant_id=TENANT, actor_id=ADMIN_ID, alumno_id=7, plan_id=50,
        valor_cobrado_clp=50000, medio_pago="transferencia",
        nota="acuerdo", guardar_descuento=True, idempotencia="clave_1",
        avisar_por_correo=False, background_tasks=None,
    )
    datos.update(extra)
    return svc.cargar_plan_con_cobro(db, **datos)


def test_carga_con_cobro_crea_suscripcion_pago_y_transaccion_por_el_cobrado(monkeypatch):
    db, auditorias = _contexto(
        monkeypatch, alumno=_alumno(), plan=_plan(), suscripciones=[])
    resultado = _cargar(db)

    assert resultado["precio_lista_clp"] == 60000
    assert resultado["precio_final_clp"] == 50000
    assert resultado["descuento_clp"] == 10000
    assert resultado["descuento_pct"] == 16.6667
    assert resultado["descuento_pct_mostrado"] == 17
    assert resultado["es_cortesia"] is False
    # 2026-12: el descuento queda SOLO en el Pago; ya no se guarda el porcentaje
    # en el alumno (`guardar_descuento` se acepta por compatibilidad, sin efecto).
    assert resultado["descuento_guardado"] is False

    suscripciones = [o for o in db.added if isinstance(o, Suscripcion)]
    pagos = [o for o in db.added if isinstance(o, Pago)]
    transacciones = [o for o in db.added
                     if isinstance(o, TransaccionFinanciera)]
    assert len(suscripciones) == 1 and len(pagos) == 1 and len(transacciones) == 1
    sus, pago, tx = suscripciones[0], pagos[0], transacciones[0]
    assert sus.precio_pagado_clp == 50000
    assert sus.pago_id == pago.id
    assert sus.creditos_totales == 12 and sus.creditos_disponibles == 12
    assert pago.estado == "aprobado"
    assert pago.concepto == "membresia"
    assert pago.referencia_tipo == "suscripcion"
    assert pago.referencia_id == sus.id
    assert pago.monto_clp == 50000
    assert pago.precio_lista_clp == 60000
    assert pago.descuento_clp == 10000
    assert pago.origen == "manual_admin"
    assert pago.registrado_por == ADMIN_ID
    assert pago.metodo_pago == "transferencia"
    assert pago.tipo_pago == "transferencia"
    assert pago.external_reference == "manual:clave_1"
    assert tx.tipo == "ingreso" and tx.categoria == "membresia"
    assert tx.monto == 50000 and tx.referencia_id == sus.id
    assert auditorias and auditorias[-1]["detalle"]["accion"] == "cargar_plan_con_cobro"
    assert auditorias[-1]["detalle"]["valor_cobrado_clp"] == 50000


def test_guardar_descuento_ya_no_escribe_el_porcentaje_en_el_alumno(monkeypatch):
    """2026-12: el descuento del cobro manual queda SOLO en el `Pago`.

    `guardar_descuento=True` se sigue aceptando (compatibilidad del contrato)
    pero NO tiene efecto: no se escribe `usuarios.descuento_convenio_pct`.
    """
    alumno = _alumno()
    db, _ = _contexto(monkeypatch, alumno=alumno, plan=_plan(), suscripciones=[])
    resultado = _cargar(db, valor_cobrado_clp=50000, guardar_descuento=True)
    assert alumno.descuento_convenio_pct is None
    assert resultado["descuento_guardado"] is False
    # El descuento SI queda en el pago: lista, descuento y detalle_json.
    pago = next(o for o in db.added if isinstance(o, Pago))
    assert pago.precio_lista_clp == 60000
    assert pago.descuento_clp == 10000
    assert pago.monto_clp == 50000
    assert pago.detalle_json["descuento_pct"] == 16.6667
    assert pago.detalle_json["descuento_guardado"] is False

    alumno2 = _alumno()
    db2, _ = _contexto(monkeypatch, alumno=alumno2, plan=_plan(), suscripciones=[])
    _cargar(db2, valor_cobrado_clp=50000, guardar_descuento=False)
    assert alumno2.descuento_convenio_pct is None


def test_cortesia_cero_crea_pago_de_cero_con_quien_la_cargo(monkeypatch):
    """La cortesía es un `Pago` de $0 (migración 108): queda quién la cargó.

    Antes no creaba `Pago` (el CHECK `monto_clp > 0` no lo permitía) y no había
    forma de saber qué admin regaló el plan. Sigue SIN `TransaccionFinanciera`:
    no entró plata, así que no hay ingreso.
    """
    db, auditorias = _contexto(
        monkeypatch, alumno=_alumno(), plan=_plan(), suscripciones=[])
    resultado = _cargar(db, valor_cobrado_clp=0, guardar_descuento=False,
                        medio_pago="efectivo")

    assert resultado["es_cortesia"] is True
    assert resultado["precio_final_clp"] == 0
    suscripciones = [o for o in db.added if isinstance(o, Suscripcion)]
    assert len(suscripciones) == 1
    assert suscripciones[0].precio_pagado_clp == 0

    pagos = [o for o in db.added if isinstance(o, Pago)]
    assert len(pagos) == 1, "la cortesía deja su Pago de $0"
    pago = pagos[0]
    assert pago.monto_clp == 0
    assert pago.estado == "aprobado"
    assert pago.concepto == "membresia"
    assert pago.referencia_tipo == "suscripcion"
    assert pago.referencia_id == suscripciones[0].id
    assert pago.origen == "manual_admin" and pago.proveedor == "manual_admin"
    assert pago.registrado_por == ADMIN_ID
    assert pago.metodo_pago == "cortesia" and pago.tipo_pago == "cortesia"
    assert pago.estado_detalle == "cortesia_admin"
    assert pago.precio_lista_clp == 60000
    assert pago.descuento_clp == 60000, "cortesía = 100 % de descuento"
    assert pago.external_reference == "manual:clave_1"
    assert pago.detalle_json["es_cortesia"] is True
    assert pago.detalle_json["registrado_por"] == ADMIN_ID
    assert pago.detalle_json["nota"] == "acuerdo"
    assert suscripciones[0].pago_id == pago.id
    assert resultado["pago_id"] == pago.id

    # Sin plata no hay ingreso: la cortesía NO crea TransaccionFinanciera.
    assert not [o for o in db.added if isinstance(o, TransaccionFinanciera)]
    assert auditorias[-1]["detalle"]["es_cortesia"] is True
    assert auditorias[-1]["detalle"]["pago_id"] == pago.id


def test_inicio_al_dia_siguiente_del_vencimiento_del_plan_vigente(monkeypatch):
    vigente = _suscripcion(
        fecha_inicio=date(2026, 12, 1), fecha_expiracion=date(2026, 12, 20))
    db, _ = _contexto(monkeypatch, alumno=_alumno(), plan=_plan(),
                      suscripciones=[vigente])
    resultado = _cargar(db)

    assert resultado["motivo_inicio"] == "al_vencer_plan_actual"
    assert resultado["vigente_hasta"] == "2026-12-20"
    assert resultado["fecha_inicio"].startswith("2026-12-21T00:00:00")
    sus = [o for o in db.added if isinstance(o, Suscripcion)][0]
    assert sus.fecha_inicio.date() == date(2026, 12, 21)
    assert sus.fecha_expiracion.date() == date(2027, 1, 20)
    # El plan vigente NO se toca (no se modifica el objeto original).
    assert vigente.estado == "activo"
    assert vigente.fecha_expiracion == date(2026, 12, 20)


def test_sin_plan_vigente_empieza_hoy(monkeypatch):
    db, _ = _contexto(monkeypatch, alumno=_alumno(), plan=_plan(), suscripciones=[])
    resultado = _cargar(db)
    assert resultado["motivo_inicio"] == "hoy"
    assert resultado["fecha_inicio"].startswith("2026-12-16T00:00:00")


def test_suscripcion_futura_existente_se_rechaza_sin_apilar(monkeypatch):
    futura = _suscripcion(
        id=9, estado="activo", fecha_inicio=date(2026, 12, 20),
        fecha_expiracion=date(2027, 1, 20))
    db, _ = _contexto(monkeypatch, alumno=_alumno(), plan=_plan(),
                      suscripciones=[futura])
    with pytest.raises(svc.ErrorCargaConCobro) as error:
        _cargar(db)
    assert error.value.status_code == 409
    assert error.value.motivo == "suscripcion_futura"
    assert not db.added


def test_doble_envio_sin_clave_se_bloquea_por_la_ventana(monkeypatch):
    gemela = _suscripcion(id=4)
    db, _ = _contexto(monkeypatch, alumno=_alumno(), plan=_plan(),
                      gemela=gemela, suscripciones=[], sin_clave=True)
    with pytest.raises(svc.ErrorCargaConCobro) as error:
        _cargar(db, idempotencia=None)
    assert error.value.status_code == 409
    assert error.value.motivo == "duplicado_reciente"
    assert not db.added


def test_misma_clave_devuelve_el_resultado_existente_sin_duplicar(monkeypatch):
    monkeypatch.setattr(svc, "hoy_santiago", lambda: HOY)
    auditorias = []
    monkeypatch.setattr(svc, "registrar_auditoria",
                        lambda db, **kw: auditorias.append(kw))
    pago = SimpleNamespace(
        id=31, tenant_id=TENANT, usuario_id=7, referencia_id=3,
        precio_lista_clp=60000, descuento_clp=10000,
        metodo_pago="transferencia", origen="manual_admin",
        detalle_json={"descuento_guardado": True,
                      "motivo_inicio": "hoy", "descuento_pct": 16.6667})
    existente = _suscripcion(
        id=3, precio_pagado_clp=50000, pago_id=31,
        idempotencia_carga="clave_repetida",
        fecha_inicio=datetime(2026, 12, 16, 0, 0),
        fecha_expiracion=datetime(2027, 1, 15, 23, 59))
    alumno = _alumno(descuento_convenio_pct=Decimal("16.6667"))
    db = _Sesion({
        svc.Usuario: [alumno, alumno],
        svc.Pago: [pago],
        svc.Suscripcion: [existente, existente],
        svc.Plan: [_plan()],
    })
    resultado = _cargar(db, idempotencia="clave_repetida")

    assert resultado["idempotente"] is True
    assert resultado["id"] == 3
    assert resultado["pago_id"] == 31
    assert resultado["precio_final_clp"] == 50000
    assert resultado["descuento_guardado"] is True
    assert not db.added
    assert db.rolled_back is True
    assert not auditorias


def test_misma_clave_de_cortesia_no_duplica_y_devuelve_la_existente(monkeypatch):
    monkeypatch.setattr(svc, "hoy_santiago", lambda: HOY)
    existente = _suscripcion(
        id=12, precio_pagado_clp=0, pago_id=None,
        idempotencia_carga="clave_cortesia",
        fecha_inicio=datetime(2026, 12, 16, 0, 0),
        fecha_expiracion=datetime(2027, 1, 15, 23, 59))
    alumno = _alumno()
    db = _Sesion({
        svc.Usuario: [alumno, alumno],
        svc.Suscripcion: [existente],
        svc.Plan: [_plan()],
    })
    resultado = _cargar(db, valor_cobrado_clp=0, idempotencia="clave_cortesia")

    assert resultado["idempotente"] is True
    assert resultado["id"] == 12
    assert resultado["es_cortesia"] is True
    assert resultado["pago_id"] is None
    assert not db.added


def test_misma_clave_de_cortesia_con_pago_cero_devuelve_cortesia(monkeypatch):
    """Reintento de una cortesía NUEVA (con su Pago de $0, migración 108).

    `_resultado_existente` resuelve la suscripción por `suscripciones.pago_id` y
    recalcula el valor como `precio_lista - descuento` (0): la respuesta sigue
    siendo de cortesía y trae el `pago_id`.
    """
    monkeypatch.setattr(svc, "hoy_santiago", lambda: HOY)
    pago = SimpleNamespace(
        id=32, tenant_id=TENANT, usuario_id=7, referencia_id=13,
        precio_lista_clp=60000, descuento_clp=60000,
        metodo_pago="cortesia", origen="manual_admin",
        detalle_json={"es_cortesia": True, "motivo_inicio": "hoy",
                      "descuento_pct": 100.0, "descuento_guardado": False})
    existente = _suscripcion(
        id=13, precio_pagado_clp=0, pago_id=32,
        idempotencia_carga="clave_cortesia_pago",
        fecha_inicio=datetime(2026, 12, 16, 0, 0),
        fecha_expiracion=datetime(2027, 1, 15, 23, 59))
    alumno = _alumno()
    db = _Sesion({
        svc.Usuario: [alumno, alumno],
        svc.Pago: [pago],
        svc.Suscripcion: [existente, existente],
        svc.Plan: [_plan()],
    })
    resultado = _cargar(db, valor_cobrado_clp=0,
                        idempotencia="clave_cortesia_pago")

    assert resultado["idempotente"] is True
    assert resultado["id"] == 13
    assert resultado["pago_id"] == 32
    assert resultado["es_cortesia"] is True
    assert resultado["medio_pago"] == "cortesia"
    assert resultado["precio_final_clp"] == 0
    assert resultado["descuento_clp"] == 60000
    assert not db.added


def test_compra_con_tarjeta_no_aplica_el_convenio_informativo(monkeypatch):
    """2026-12: el porcentaje del alumno es SOLO INFORMATIVO.

    Con un convenio de 16,6667 % guardado en el alumno, la compra online cobra
    el PRECIO DE LISTA: el convenio ya no cambia el precio de ninguna compra.
    """
    from app.services import pagos as pagos_svc
    from app.models.solicitud_plan import SolicitudPlan

    monkeypatch.setattr(pagos_svc, "_cerrar_iniciados_vencidos",
                        lambda *a, **k: 0)
    monkeypatch.setattr(pagos_svc, "bloqueo_solicitud_en_curso",
                        lambda *a, **k: None)
    monkeypatch.setattr(pagos_svc.beneficios, "vigente",
                        lambda *a, **k: None)
    monkeypatch.setattr(pagos_svc.referidos, "previsualizar_compra",
                        lambda *a, **k: None)
    monkeypatch.setattr(pagos_svc.matricula_service, "monto_para_alumno",
                        lambda *a, **k: 0)
    monkeypatch.setattr(pagos_svc.mp, "configuracion", lambda: {
        "access_token": "test", "modo": "test", "sandbox": True,
        "test_buyer_email": "", "webhook_secret": "s",
        "notification_url": "", "back_url_base": "https://app.test"})
    capturado = {}
    monkeypatch.setattr(
        pagos_svc.mp, "crear_preferencia",
        lambda **kw: (capturado.update(kw) or ("pref-1", "https://mp.test/init")))

    alumno = _alumno(descuento_convenio_pct=Decimal("16.6667"))
    plan = _plan()
    db = _Sesion({svc.Usuario: [alumno], svc.Plan: [plan]})
    resultado = pagos_svc.crear_pago_membresia(
        db, current_user={"usuario_id": 7, "tenant_id": TENANT,
                          "rol": "alumno"},
        plan_id=50)

    assert resultado["monto_clp"] == 60000
    assert capturado["pago"].monto_clp == 60000
    solicitud = next(o for o in db.added
                     if isinstance(o, SolicitudPlan))
    pago = next(o for o in db.added if isinstance(o, Pago))
    assert solicitud.precio_clp_snapshot == 60000
    assert solicitud.precio_final_clp == 60000
    assert solicitud.descuento_pct is None
    assert pago.monto_clp == 60000
    assert pago.precio_lista_clp == 60000
    assert pago.descuento_clp == 0
    assert pago.origen == "mercadopago"


def test_plan_de_otro_tenant_o_alumno_inexistente_da_404(monkeypatch):
    db, _ = _contexto(monkeypatch, alumno=None, plan=_plan(), suscripciones=[])
    with pytest.raises(svc.ErrorCargaConCobro) as error:
        _cargar(db)
    assert error.value.status_code == 404

    db2, _ = _contexto(monkeypatch, alumno=_alumno(), plan=None, suscripciones=[])
    with pytest.raises(svc.ErrorCargaConCobro) as error:
        _cargar(db2)
    assert error.value.status_code == 404


def test_plan_no_comercial_o_sin_precio_se_rechaza(monkeypatch):
    db, _ = _contexto(monkeypatch, alumno=_alumno(),
                      plan=_plan(es_comercial=False), suscripciones=[])
    with pytest.raises(svc.ErrorCargaConCobro) as error:
        _cargar(db)
    assert error.value.status_code == 400
    assert error.value.motivo == "plan_no_cobrable"


def test_endpoints_nuevos_exigen_admin():
    from app.api.v1.suscripciones import router as router_susc
    from app.api.v1.usuarios import router as router_usu
    from app.core.dependencies import get_current_admin

    def _deps(router, sufijo, metodo):
        rutas = [r for r in router.routes
                 if getattr(r, "path", "").endswith(sufijo)
                 and metodo in getattr(r, "methods", set())]
        assert rutas, sufijo
        return [d.call for d in rutas[0].dependant.dependencies]

    assert get_current_admin in _deps(
        router_susc, "/suscripciones/cargar-con-cobro", "POST")
    assert get_current_admin in _deps(
        router_usu, "/descuento-convenio", "PUT")


def test_backend_bloquea_carga_sin_cobro_si_ya_tuvo_plan():
    fuente = (BACKEND / "app" / "api" / "v1" / "suscripciones.py").read_text(
        encoding="utf-8")
    assert fuente.count("carga_cobro.tuvo_suscripcion_real(historial)") == 2, (
        "los dos endpoints sin cobro (existente y extendido) deben validar el "
        "historial real en el backend")
