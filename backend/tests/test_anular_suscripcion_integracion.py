"""Anular plan desde la ficha + editar fecha de inicio — INTEGRACIÓN REAL.

Llama por HTTP a la API local contra la rama TEST. NO se ejecuta en la
validación local: se deja escrito para la corrida de Jebbus. Requiere la
migración 110 (`suscripciones.anulada_en/anulada_por/motivo_*` + enum `anulada`)
aplicada en TEST.

Cómo levantar la API local en modo test:
    cd backend
    $env:ENVIRONMENT='test'
    $env:EMAIL_MODO='noop'
    py -3.12 -m uvicorn app.main:app --host 127.0.0.1 --port 8000

Cómo correr SOLO este archivo:
    cd backend
    $env:BOX_TEST_BASE='http://localhost:8000/api/v1'
    py -3.12 -m pytest tests/test_anular_suscripcion_integracion.py -q -rs

Contrato que fija:
  * anular un plan vigente deja estado `anulada` con quien/cuando/motivo y NO
    toca el pago, `precio_pagado_clp` ni `transacciones_financieras`;
  * las reservas FUTURAS de ESE plan quedan `cancelada_por_anulacion` y el aforo
    baja; las de otro plan o pasadas no se tocan;
  * el plan en cola no se mueve; una anulada no cuenta como futura (ni como plan
    real) al cargar otro plan;
  * segunda anulación 409; cobro automático (`mp_preapproval_id`) 409 con el
    texto del modal Editar; estado no activo 409;
  * otro box 404; coach o alumno 403;
  * la previa cuenta solo las reservas futuras vigentes de ESE plan;
  * editar con `fecha_inicio` funciona, respeta inicio <= vencimiento (400) y
    editar sobre una anulada es 409.

DATOS: cada test crea su propio box (tenant nuevo) con `EscenarioAsistencia`,
usa correos/RUT únicos y limpia TODO en el teardown.
"""
import uuid
from contextlib import contextmanager
from datetime import date, time, timedelta

import pytest
import requests
from sqlalchemy import text

from app.core.security import create_access_token
from app.db.database import engine
from app.services.anulacion_suscripcion import TEXTO_COBRO_AUTOMATICO
from app.utils.santiago import fin_del_dia_chile, inicio_del_dia_chile
from tests.asistencia_factory import EscenarioAsistencia
from tests.asistencia_urls import base_test, url_test


def _headers(usuario):
    token = create_access_token({
        "usuario_id": usuario.id,
        "tenant_id": usuario.tenant_id,
        "rol": usuario.rol,
        "correo": usuario.correo,
    })
    return {"Authorization": f"Bearer {token}"}


def _marcar(sql, **params):
    with engine.begin() as conexion:
        conexion.execute(text(sql), params)


def _una(sql, **params):
    with engine.connect() as conexion:
        return conexion.execute(text(sql), params).first()


def _post(path, headers, body=None):
    return requests.post(url_test(path), headers=headers, json=body, timeout=30)


def _put(path, headers, body):
    return requests.put(url_test(path), headers=headers, json=body, timeout=30)


def _get(path, headers):
    return requests.get(url_test(path), headers=headers, timeout=30)


@pytest.fixture(scope="session", autouse=True)
def api_test_disponible():
    """La API local tiene que existir y estar en TEST; si no, se salta con el motivo."""
    raiz = base_test().replace("/api/v1", "")
    try:
        respuesta = requests.get(f"{raiz}/debug/db-url", timeout=3)
    except requests.RequestException as error:
        pytest.skip(
            "La API local no responde en "
            f"{base_test()}. Levantala con ENVIRONMENT=test y EMAIL_MODO=noop "
            f"(detalle: {error.__class__.__name__})")
    if respuesta.status_code != 200:
        pytest.skip(
            "La API local no está en ENVIRONMENT=test: /debug/db-url devolvió "
            f"{respuesta.status_code}. No se ejecutan tests contra otra base.")
    datos = respuesta.json()
    if not datos.get("is_safe"):
        pytest.skip(
            "La API local no está conectada a la rama de prueba "
            f"({datos.get('branch', 'sin branch')}).")


class _Escenario:
    """Box propio (tenant nuevo) con alumno, coach, planes y admin ajeno."""

    def __init__(self):
        self.e = EscenarioAsistencia()
        self.tenant, self.admin = self.e.tenant_con_admin()
        self.otro_tenant, self.admin_otro = self.e.tenant_con_admin()
        self.alumno = self.e.usuario_en(self.tenant, "alumno",
                                        nombre="Alumna Plan")
        self.coach = self.e.usuario_en(self.tenant, "coach",
                                       nombre="Coach Plan")
        with self.en_tenant():
            self.disciplina = self.e.disciplina(requiere_coach=True)
            self.plan = self.e.plan(creditos=5, precio_clp=30000)
            self.plan_otro = self.e.plan(creditos=3, precio_clp=20000)
        self.suscripciones = []

    @contextmanager
    def en_tenant(self):
        anterior = self.e.tenant_id
        self.e.tenant_id = self.tenant
        try:
            yield
        finally:
            self.e.tenant_id = anterior

    def suscripcion(self, plan_id=None, estado="activo", inicio=None,
                    expiracion=None, precio_pagado_clp=None, pago_id=None,
                    mp_preapproval_id=None):
        """Suscripción del alumno con fechas/estado/dinero a medida (SQL)."""
        plan_id = plan_id or self.plan.id
        with self.en_tenant():
            sus = self.e.suscripcion(self.alumno.id, plan_id, 5)
        self.suscripciones.append(sus.id)
        inicio = inicio or date.today()
        expiracion = expiracion or (date.today() + timedelta(days=30))
        _marcar(
            "UPDATE suscripciones SET estado = CAST(:est AS estado_suscripcion), "
            "fecha_inicio = :ini, fecha_expiracion = :exp, "
            "precio_pagado_clp = :precio, pago_id = :pago, "
            "mp_preapproval_id = :pre "
            "WHERE id = :id",
            est=estado, ini=inicio_del_dia_chile(inicio),
            exp=fin_del_dia_chile(expiracion), precio=precio_pagado_clp,
            pago=pago_id, pre=mp_preapproval_id, id=sus.id)
        return sus.id

    def clase(self, dia, hora_inicio=time(18, 0), hora_fin=time(19, 0),
              asistentes=0):
        with self.en_tenant():
            horario = self.e.horario(self.disciplina.id, dia,
                                     hora_inicio, hora_fin)
            clase = self.e.clase(horario, dia, hora_inicio=hora_inicio,
                                 hora_fin=hora_fin, coach_id=self.coach.id)
        if asistentes:
            _marcar("UPDATE clases SET asistentes_confirmados = :n WHERE id = :i",
                    n=asistentes, i=clase.id)
        return clase

    def reserva(self, clase, suscripcion_id, estado="confirmada"):
        with self.en_tenant():
            reserva = self.e.reserva(clase.id, self.alumno.id, estado=estado)
        _marcar("UPDATE reservas SET suscripcion_id = :s WHERE id = :r",
                s=suscripcion_id, r=reserva.id)
        return reserva

    def pago(self, monto=30000):
        with engine.begin() as conexion:
            return conexion.execute(text(
                "INSERT INTO pagos (tenant_id, usuario_id, concepto, monto_clp, "
                "estado, origen, external_reference, metodo_pago, tipo_pago) "
                "VALUES (:t, :u, 'membresia', :m, 'aprobado', 'manual_admin', "
                ":ref, 'transferencia', 'transferencia') RETURNING id"),
                {"t": self.tenant, "u": self.alumno.id, "m": monto,
                 "ref": f"anular-plan-{uuid.uuid4().hex}"}).scalar()

    def limpiar(self):
        # Auditoría de las suscripciones creadas (no cuelga de un FK) + el
        # factory (que borra usuarios/planes/clases/tenants y, por CASCADE,
        # suscripciones, pagos y predicciones).
        if self.suscripciones:
            ids = ", ".join(str(int(s)) for s in self.suscripciones)
            with engine.begin() as conexion:
                conexion.execute(text(
                    f"DELETE FROM auditoria WHERE entidad = 'suscripcion' "
                    f"AND entidad_id IN ({ids})"))
        self.e.limpiar()


def _estado_reserva(reserva_id):
    return _una("SELECT estado FROM reservas WHERE id = :i",
                i=reserva_id).estado


def _aforo(clase_id):
    return _una("SELECT asistentes_confirmados FROM clases WHERE id = :i",
                i=clase_id).asistentes_confirmados


def _estado_suscripcion(suscripcion_id):
    return _una("SELECT estado::text AS estado FROM suscripciones WHERE id = :i",
                i=suscripcion_id).estado


# ── 1) Anular plan vigente: estado, autor, motivo, reservas y dinero ─────────
def test_anular_plan_vigente_marca_todo_y_no_toca_el_dinero():
    box = _Escenario()
    try:
        pago_id = box.pago(30000)
        sus_id = box.suscripcion(precio_pagado_clp=30000, pago_id=pago_id)
        otro_sus_id = box.suscripcion(plan_id=box.plan_otro.id)

        futuro = date.today() + timedelta(days=3)
        pasado = date.today() - timedelta(days=3)
        clase_futura = box.clase(futuro, asistentes=2)
        clase_pasada = box.clase(pasado, asistentes=1)
        clase_otro = box.clase(futuro, hora_inicio=time(20, 0),
                               hora_fin=time(21, 0), asistentes=1)
        reserva_futura = box.reserva(clase_futura, sus_id)
        reserva_pasada = box.reserva(clase_pasada, sus_id)
        reserva_otro = box.reserva(clase_otro, otro_sus_id)

        pago_antes = _una(
            "SELECT monto_clp, estado, updated_at FROM pagos WHERE id = :i",
            i=pago_id)
        tx_antes = _una(
            "SELECT count(*) AS n FROM transacciones_financieras "
            "WHERE tenant_id = :t", t=box.tenant).n

        respuesta = _post(
            f"/suscripciones/{sus_id}/anular", _headers(box.admin),
            {"motivo": "plan_equivocado", "motivo_texto": "se ignora"})

        assert respuesta.status_code == 200, respuesta.text
        assert respuesta.json() == {
            "suscripcion_id": sus_id, "reservas_canceladas": 1}

        fila = _una(
            "SELECT estado::text AS estado, anulada_por, anulada_en, "
            "motivo_anulacion, motivo_anulacion_texto, precio_pagado_clp, "
            "pago_id FROM suscripciones WHERE id = :i", i=sus_id)
        assert fila.estado == "anulada"
        assert fila.anulada_por == box.admin.id
        assert fila.anulada_en is not None
        assert fila.motivo_anulacion == "plan_equivocado"
        assert fila.motivo_anulacion_texto is None
        # El dinero NO cambia.
        assert fila.precio_pagado_clp == 30000
        assert fila.pago_id == pago_id
        pago_despues = _una(
            "SELECT monto_clp, estado, updated_at FROM pagos WHERE id = :i",
            i=pago_id)
        assert tuple(pago_despues) == tuple(pago_antes)
        tx_despues = _una(
            "SELECT count(*) AS n FROM transacciones_financieras "
            "WHERE tenant_id = :t", t=box.tenant).n
        assert tx_despues == tx_antes

        # Reservas: solo la futura de ESE plan se cancela; el aforo baja.
        assert _estado_reserva(reserva_futura.id) == "cancelada_por_anulacion"
        assert _estado_reserva(reserva_pasada.id) == "confirmada"
        assert _estado_reserva(reserva_otro.id) == "confirmada"
        assert _aforo(clase_futura.id) == 1
        assert _aforo(clase_pasada.id) == 1
        assert _aforo(clase_otro.id) == 1
        # La otra suscripción sigue activa.
        assert _estado_suscripcion(otro_sus_id) == "activo"

        # Auditoría con la acción y la nota de que el pago no se modificó.
        auditoria = _una(
            "SELECT detalle FROM auditoria WHERE entidad = 'suscripcion' "
            "AND entidad_id = :i ORDER BY id DESC LIMIT 1", i=sus_id)
        assert auditoria.detalle["accion"] == "anular_plan"
        assert auditoria.detalle["reservas_canceladas"] == 1
        assert auditoria.detalle["pago_id"] == pago_id
        assert auditoria.detalle["pago_no_modificado"] is True

        # No se avisa a la alumna (ni campana).
        avisos = _una("SELECT count(*) AS n FROM notificaciones "
                      "WHERE alumno_id = :i", i=box.alumno.id).n
        assert avisos == 0
    finally:
        box.limpiar()


# ── 2) Reglas 409: ya anulada, cobro automático y estado no activo ───────────
def test_segunda_anulacion_cobro_automatico_y_estado_no_activo_son_409():
    box = _Escenario()
    try:
        sus_id = box.suscripcion()
        primera = _post(f"/suscripciones/{sus_id}/anular", _headers(box.admin),
                        {"motivo": "alumno_equivocado"})
        assert primera.status_code == 200, primera.text

        segunda = _post(f"/suscripciones/{sus_id}/anular", _headers(box.admin),
                        {"motivo": "alumno_equivocado"})
        assert segunda.status_code == 409, segunda.text
        assert "anulado" in segunda.json()["detail"].lower()

        # Cobro automático recurrente: mismo texto que el modal Editar.
        sus_mp = box.suscripcion(
            plan_id=box.plan_otro.id,
            mp_preapproval_id=f"pre-{uuid.uuid4().hex[:12]}")
        con_mp = _post(f"/suscripciones/{sus_mp}/anular", _headers(box.admin),
                       {"motivo": "plan_equivocado"})
        assert con_mp.status_code == 409, con_mp.text
        assert con_mp.json()["detail"] == TEXTO_COBRO_AUTOMATICO
        assert _estado_suscripcion(sus_mp) == "activo"

        # Una vencida no se puede anular (solo estado activo).
        sus_vencida = box.suscripcion(estado="vencido")
        vencida = _post(f"/suscripciones/{sus_vencida}/anular",
                        _headers(box.admin), {"motivo": "plan_equivocado"})
        assert vencida.status_code == 409, vencida.text
        assert "activo" in vencida.json()["detail"]

        # Motivo fuera de la lista: 422 en español (validación pydantic).
        sus_otra = box.suscripcion(plan_id=box.plan_otro.id)
        invalido = _post(f"/suscripciones/{sus_otra}/anular",
                         _headers(box.admin), {"motivo": "porque_si"})
        assert invalido.status_code == 422, invalido.text
        assert "Motivo" in str(invalido.json()["detail"])
    finally:
        box.limpiar()


# ── 3) Otro box 404; coach y alumno 403 ──────────────────────────────────────
def test_otro_box_404_y_roles_no_admin_403():
    box = _Escenario()
    try:
        sus_id = box.suscripcion()

        ajeno = _post(f"/suscripciones/{sus_id}/anular",
                      _headers(box.admin_otro), {"motivo": "plan_equivocado"})
        assert ajeno.status_code == 404, ajeno.text
        previa_ajena = _get(f"/suscripciones/{sus_id}/anulacion-previa",
                            _headers(box.admin_otro))
        assert previa_ajena.status_code == 404, previa_ajena.text

        for usuario in (box.coach, box.alumno):
            r_rol = _post(f"/suscripciones/{sus_id}/anular",
                          _headers(usuario), {"motivo": "plan_equivocado"})
            assert r_rol.status_code == 403, r_rol.text
            r_previa = _get(f"/suscripciones/{sus_id}/anulacion-previa",
                            _headers(usuario))
            assert r_previa.status_code == 403, r_previa.text

        # Nada se anuló con los intentos rechazados.
        assert _estado_suscripcion(sus_id) == "activo"
    finally:
        box.limpiar()


# ── 4) La previa: solo reservas futuras vigentes de ESE plan ─────────────────
def test_previa_cuenta_solo_reservas_futuras_vigentes_del_plan():
    box = _Escenario()
    try:
        sus_id = box.suscripcion()
        otro_sus = box.suscripcion(plan_id=box.plan_otro.id)
        futuro = date.today() + timedelta(days=2)
        pasado = date.today() - timedelta(days=2)
        c1 = box.clase(futuro)
        c2 = box.clase(futuro, hora_inicio=time(19, 0), hora_fin=time(20, 0))
        c3 = box.clase(futuro, hora_inicio=time(21, 0), hora_fin=time(22, 0))
        cp = box.clase(pasado)
        co = box.clase(futuro, hora_inicio=time(7, 0), hora_fin=time(8, 0))
        box.reserva(c1, sus_id)                            # cuenta
        box.reserva(c2, sus_id)                            # cuenta
        box.reserva(c3, sus_id, estado="cancelled")        # cancelada: no
        box.reserva(cp, sus_id)                            # pasada: no
        box.reserva(co, otro_sus)                          # otro plan: no

        respuesta = _get(f"/suscripciones/{sus_id}/anulacion-previa",
                         _headers(box.admin))

        assert respuesta.status_code == 200, respuesta.text
        assert respuesta.json() == {"reservas_futuras": 2}
    finally:
        box.limpiar()


# ── 5) Plan en cola intacto; una anulada no es "futura" al cargar otro plan ─
def test_plan_en_cola_no_se_mueve_y_la_anulada_no_es_futura_al_cargar_otro_plan():
    box = _Escenario()
    try:
        vigente_id = box.suscripcion(precio_pagado_clp=30000)
        cola_id = box.suscripcion(
            plan_id=box.plan_otro.id,
            inicio=date.today() + timedelta(days=31),
            expiracion=date.today() + timedelta(days=60))
        cola_antes = _una(
            "SELECT fecha_inicio, fecha_expiracion, estado::text AS estado "
            "FROM suscripciones WHERE id = :i", i=cola_id)

        anulada = _post(f"/suscripciones/{vigente_id}/anular",
                        _headers(box.admin), {"motivo": "plan_equivocado"})
        assert anulada.status_code == 200, anulada.text

        cola_despues = _una(
            "SELECT fecha_inicio, fecha_expiracion, estado::text AS estado "
            "FROM suscripciones WHERE id = :i", i=cola_id)
        assert tuple(cola_despues) == tuple(cola_antes), (
            "el plan en cola no se mueve cuando se anula otro")
        assert cola_despues.estado == "activo"

        # Anular la que estaba en cola: una anulada ya no cuenta como plan real
        # ni como suscripción futura al cargar otro plan sin cobro.
        anulada_cola = _post(f"/suscripciones/{cola_id}/anular",
                             _headers(box.admin),
                             {"motivo": "fecha_equivocada"})
        assert anulada_cola.status_code == 200, anulada_cola.text
        assert _estado_suscripcion(cola_id) == "anulada"

        carga = _post("/suscripciones/cargar-existente", _headers(box.admin), {
            "usuario_id": box.alumno.id,
            "plan_id": box.plan.id,
            "clases_restantes": 2,
            "fecha_vencimiento": (date.today() + timedelta(days=25)).isoformat(),
        })
        assert carga.status_code == 201, carga.text
        box.suscripciones.append(carga.json()["id"])
    finally:
        box.limpiar()


# ── 6) Editar con fecha_inicio; límite inicio <= vencimiento; anulada 409 ────
def test_editar_fecha_inicio_respeta_el_vencimiento_y_anulada_es_409():
    box = _Escenario()
    try:
        sus_id = box.suscripcion(
            inicio=date.today(),
            expiracion=date.today() + timedelta(days=30))
        nuevo_inicio = date.today() - timedelta(days=3)

        editada = _put(f"/suscripciones/{sus_id}", _headers(box.admin),
                       {"fecha_inicio": nuevo_inicio.isoformat()})
        assert editada.status_code == 200, editada.text
        dia = _una(
            "SELECT (fecha_inicio AT TIME ZONE 'America/Santiago')::date AS dia "
            "FROM suscripciones WHERE id = :i", i=sus_id).dia
        assert dia == nuevo_inicio, (
            "la fecha sin hora se guarda como el día chileno (00:00 de Chile)")

        # Inicio posterior al vencimiento resultante -> 400 en español.
        invalida = _put(f"/suscripciones/{sus_id}", _headers(box.admin),
                        {"fecha_inicio": (date.today()
                                          + timedelta(days=40)).isoformat()})
        assert invalida.status_code == 400, invalida.text
        assert "inicio" in invalida.json()["detail"].lower()

        # Anular y luego intentar editar: 409 (la anulación es definitiva).
        anulada = _post(f"/suscripciones/{sus_id}/anular",
                        _headers(box.admin), {"motivo": "plan_equivocado"})
        assert anulada.status_code == 200, anulada.text
        editar_anulada = _put(
            f"/suscripciones/{sus_id}", _headers(box.admin),
            {"fecha_expiracion": (date.today() + timedelta(days=45)).isoformat()})
        assert editar_anulada.status_code == 409, editar_anulada.text
        assert "anulado" in editar_anulada.json()["detail"].lower()
    finally:
        box.limpiar()




