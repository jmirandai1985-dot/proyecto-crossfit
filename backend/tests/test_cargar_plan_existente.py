"""Cargar plan existente (`POST /api/v1/suscripciones/cargar-existente`) — AISLADO.

SIN BD y SIN red: app mínima con el router REAL de suscripciones, `get_db` falsa
(sesión doble que responde por entidad) y el envío de correo monkeypatcheado. Mismo
patrón que `test_migracion_activacion_envio.py` (con `--noconftest`), NO se conecta
a ninguna base.

Cubre el alta manual de un plan que el alumno ya tenía en BoxMagic:
  a) plan con créditos -> suscripción activa con totales/disponibles del plan y
     vencimiento = día chileno a las 23:59:59;
  b) NO crea ninguna TransaccionFinanciera / Pago / solicitud (ni toca MP);
  c) plan ilimitado -> créditos NULL/NULL y se ignora `clases_restantes`;
  d) 409 si ya tiene plan vigente; el doble clic (2da llamada) responde 409 y NO
     crea otra suscripción;
  e) 409 si hay cobro recurrente de MP vivo;
  f) 404 si el plan o el alumno son de otro tenant / el usuario no es alumno;
  g) 401 sin sesión y 403 para un token que no es admin (alumno / coach);
  h) 422: clases < 1, clases > total, falta clases en plan con créditos, fecha
     pasada o de hoy, nota > 200;
  i) auditoría con la acción de traspaso y la nota;
  j) la suscripción creada es la que el sistema reconoce como "plan que da acceso
     hoy" (mismas condiciones que `da_acceso_hoy`, el predicado de `POST /reservas`);
  k) correo: apagado por defecto NO envía; encendido envía UNA vez; un fallo del
     correo no rompe la carga (`correo_enviado=false`); el HTML escapa nombre y plan.

    cd backend && ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest \
        tests/test_cargar_plan_existente.py -q --noconftest
"""
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.api.v1 import suscripciones                      # noqa: E402
from app.core.dependencies import (                       # noqa: E402
    get_current_admin, get_current_user, get_db,
)
from app.core.estados import (                            # noqa: E402
    ESTADOS_SUSCRIPCION_NUNCA_VIGENTES, ESTADOS_SUSCRIPCION_SIN_ACCESO,
)
from app.models.auditoria import Auditoria                # noqa: E402
from app.models.pago import Pago                          # noqa: E402
from app.models.plan import Plan                          # noqa: E402
from app.models.suscripcion import Suscripcion            # noqa: E402
from app.models.transaccion_financiera import TransaccionFinanciera  # noqa: E402
from app.models.usuario import RolUsuario, Usuario        # noqa: E402
from app.services import email_service                    # noqa: E402
from app.utils.santiago import (                          # noqa: E402
    fecha_chile, fin_del_dia_chile, hoy_santiago, vigente_el_dia,
)

TENANT = 1
OTRO_TENANT = 2
ADMIN_ID = 7
ALUMNO = 55
PLAN_ID = 3
OTRO_PLAN_ID = 99
RUTA = "/api/v1/suscripciones/cargar-existente"
DIAS = 10  # vencimiento de prueba (siempre futuro)


def _manana(n=DIAS):
    return hoy_santiago() + timedelta(days=n)


# ── Doble de SESIÓN ─────────────────────────────────────────────────────────
class _Savepoint:
    def commit(self):
        pass

    def rollback(self):
        pass


def _es_vigente(s):
    """Las MISMAS tres condiciones de `da_acceso_hoy` (el predicado de reservas):
    estado no "nunca vigente", estado no "sin acceso" y fecha vigente hoy (Chile)."""
    estado = getattr(s.estado, "value", s.estado)
    if estado in ESTADOS_SUSCRIPCION_NUNCA_VIGENTES:
        return False
    if estado in ESTADOS_SUSCRIPCION_SIN_ACCESO:
        return False
    return vigente_el_dia(s.fecha_expiracion)


class _Q:
    """Cadena `query(modelo).filter(...).order_by(...).with_for_update().first()` falsa."""

    def __init__(self, sesion, modelo):
        self.sesion = sesion
        self.modelo = modelo
        self.criterios = []

    def filter(self, *criterios):
        self.criterios.extend(criterios)
        return self

    def order_by(self, *a, **k):
        return self

    def with_for_update(self, *a, **k):
        return self

    def _pares(self):
        pares = {}
        for criterio in self.criterios:
            left = getattr(criterio, "left", None)
            nombre = getattr(left, "name", None)
            if not nombre:
                continue          # `da_acceso_hoy(...)` es un BooleanClauseList (sin .left)
            right = getattr(criterio, "right", None)
            pares[nombre] = getattr(right, "value", None)
        return pares

    def first(self):
        modelo = getattr(self.modelo, "class_", self.modelo)
        pares = self._pares()

        if modelo is Plan:
            plan = self.sesion.plan
            if plan is None:
                return None
            if pares.get("id") is not None and pares["id"] != plan.id:
                return None
            if pares.get("tenant_id") is not None and pares["tenant_id"] != plan.tenant_id:
                return None
            if "activo" in pares and not bool(plan.activo):
                return None
            return plan

        if modelo is Usuario:
            alumno = self.sesion.alumno
            if alumno is None:
                return None
            if pares.get("id") is not None and pares["id"] != alumno.id:
                return None
            if pares.get("tenant_id") is not None and pares["tenant_id"] != alumno.tenant_id:
                return None
            if "rol" in pares:
                val = getattr(pares["rol"], "value", pares["rol"])
                if val != getattr(alumno.rol, "value", alumno.rol):
                    return None
            return alumno

        if modelo is Suscripcion:
            subs = list(self.sesion.suscripciones)
            if pares.get("usuario_id") is not None:
                subs = [s for s in subs if s.usuario_id == pares["usuario_id"]]
            if pares.get("tenant_id") is not None:
                subs = [s for s in subs if s.tenant_id == pares["tenant_id"]]
            if "mp_preapproval_id" in pares:
                # Cobro recurrente vivo (mismo filtro de `_cobro_recurrente_vivo`).
                cerrados = set(suscripciones.ESTADOS_RECURRENTE_CERRADO)
                return next((s for s in subs
                             if s.mp_preapproval_id
                             and getattr(s.estado, "value", s.estado) not in cerrados),
                            None)
            # "Plan que da acceso hoy" (`da_acceso_hoy`).
            return next((s for s in subs if _es_vigente(s)), None)

        return None


class _SesionFalsa:
    def __init__(self, *, plan=None, alumno=None):
        self.plan = plan
        self.alumno = alumno
        self.suscripciones = []
        self.agregados = []
        self.commits = 0
        self.rollbacks = 0
        self._next_id = 1

    def query(self, modelo):
        return _Q(self, modelo)

    def add(self, obj):
        self.agregados.append(obj)
        if isinstance(obj, Suscripcion):
            if getattr(obj, "id", None) is None:
                obj.id = self._next_id
                self._next_id += 1
            self.suscripciones.append(obj)

    def flush(self):
        pass

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def refresh(self, obj):
        pass

    def begin_nested(self):
        return _Savepoint()


def _plan(plan_id=PLAN_ID, *, creditos=10, ilimitado=False,
          tenant_id=TENANT, activo=True):
    return Plan(id=plan_id, tenant_id=tenant_id, nombre="Plan Intermedio",
                creditos=creditos, es_ilimitado=ilimitado, precio_clp=40000,
                duracion_dias=30, activo=activo)


def _alumno(*, usuario_id=ALUMNO, tenant_id=TENANT, rol=RolUsuario.alumno,
           correo="ricardo@test.com"):
    return Usuario(id=usuario_id, tenant_id=tenant_id, nombre="Ricardo Perez",
                   correo=correo, password_hash="x", rol=rol, activo=True,
                   estado="activo")


def _suscripcion(*, estado="activo", dias=20, mp=None, usuario_id=ALUMNO,
                 tenant_id=TENANT):
    return Suscripcion(
        tenant_id=tenant_id, usuario_id=usuario_id, plan_id=PLAN_ID,
        estado=estado, creditos_totales=10, creditos_disponibles=10,
        fecha_inicio=datetime.now(timezone.utc),
        fecha_expiracion=fin_del_dia_chile(hoy_santiago() + timedelta(days=dias)),
        mp_preapproval_id=mp)


# ── App/TestClient ──────────────────────────────────────────────────────────
async def _admin_falso():
    return {"usuario_id": ADMIN_ID, "tenant_id": TENANT, "rol": "admin"}


def _cliente(sesion, rol="admin"):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.core.rate_limit import limiter

    app = FastAPI()
    app.state.limiter = limiter
    app.include_router(suscripciones.router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: sesion
    if rol == "admin":
        app.dependency_overrides[get_current_admin] = _admin_falso
    else:
        async def _no_admin():
            return {"usuario_id": 999, "tenant_id": TENANT, "rol": rol}
        app.dependency_overrides[get_current_user] = _no_admin
    return TestClient(app)


def _cliente_sin_sesion(sesion):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.core.rate_limit import limiter

    app = FastAPI()
    app.state.limiter = limiter
    app.include_router(suscripciones.router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: sesion
    return TestClient(app)


def _body(**kw):
    base = {"usuario_id": ALUMNO, "plan_id": PLAN_ID,
            "clases_restantes": 4, "fecha_vencimiento": str(_manana())}
    base.update(kw)
    return base


@pytest.fixture(autouse=True)
def _sin_rate_limit(monkeypatch):
    """El rate limit no es lo que se prueba acá: se apaga (y se limpia) para no
    arrastrar el contador in-memory entre tests. No toca ninguna base."""
    from app.core.rate_limit import limiter
    monkeypatch.setattr(limiter, "enabled", False, raising=False)
    try:
        limiter.reset()
    except Exception:  # noqa: BLE001 — la limpieza nunca corta el test
        pass


@pytest.fixture(autouse=True)
def _correo_apagado(monkeypatch):
    """Por defecto el correo no manda nada (sin SMTP). Cada test de correo lo
    vuelve a monkeypatchear con su propio doble."""
    monkeypatch.setattr(email_service, "enviar_email_plan_cargado",
                        lambda *a, **k: True)


# ══════════════════════════════════════════════════════════════════════════
# (a)(b) Plan con créditos: crea la suscripción activa SIN registrar cobro
# ══════════════════════════════════════════════════════════════════════════
def test_a_plan_con_creditos_asigna_totales_disponibles_y_vencimiento():
    sesion = _SesionFalsa(plan=_plan(creditos=10), alumno=_alumno())
    venc = _manana()
    r = _cliente(sesion).post(
        RUTA, json=_body(clases_restantes=4, fecha_vencimiento=str(venc)))
    assert r.status_code == 201, r.text
    datos = r.json()
    assert datos["plan"] == "Plan Intermedio"
    assert (datos["creditos_totales"], datos["creditos_disponibles"]) == (10, 4)
    assert datos["correo_enviado"] is False

    creadas = [o for o in sesion.agregados if isinstance(o, Suscripcion)]
    assert len(creadas) == 1
    sub = creadas[0]
    assert getattr(sub.estado, "value", sub.estado) == "activo"
    assert (sub.creditos_totales, sub.creditos_disponibles) == (10, 4)
    assert (sub.tenant_id, sub.usuario_id, sub.plan_id) == (TENANT, ALUMNO, PLAN_ID)
    # Vence a las 23:59:59 del DÍA CHILENO elegido.
    assert fecha_chile(sub.fecha_expiracion) == venc
    assert (sub.fecha_expiracion.hour, sub.fecha_expiracion.minute,
            sub.fecha_expiracion.second) == (23, 59, 59)


def test_b_no_crea_ingreso_pago_ni_solicitud():
    sesion = _SesionFalsa(plan=_plan(creditos=10), alumno=_alumno())
    r = _cliente(sesion).post(RUTA, json=_body())
    assert r.status_code == 201, r.text
    # Sólo la suscripción (+ la auditoría del traspaso). NADA de dinero.
    assert not any(isinstance(o, (TransaccionFinanciera, Pago))
                   for o in sesion.agregados)
    assert all(isinstance(o, (Suscripcion, Auditoria)) for o in sesion.agregados)


# ══════════════════════════════════════════════════════════════════════════
# (c) Plan ilimitado: créditos NULL/NULL e ignora clases_restantes
# ══════════════════════════════════════════════════════════════════════════
def test_c_plan_ilimitado_deja_creditos_en_null_e_ignora_clases():
    sesion = _SesionFalsa(plan=_plan(creditos=None, ilimitado=True),
                          alumno=_alumno())
    r = _cliente(sesion).post(RUTA, json=_body(clases_restantes=999))
    assert r.status_code == 201, r.text
    datos = r.json()
    assert datos["creditos_totales"] is None
    assert datos["creditos_disponibles"] is None
    sub = [o for o in sesion.agregados if isinstance(o, Suscripcion)][0]
    assert sub.creditos_totales is None and sub.creditos_disponibles is None


# ══════════════════════════════════════════════════════════════════════════
# (d) 409 si ya tiene plan vigente + doble clic no duplica
# ══════════════════════════════════════════════════════════════════════════
def test_d_409_si_ya_tiene_plan_vigente():
    sesion = _SesionFalsa(plan=_plan(creditos=10), alumno=_alumno())
    sesion.suscripciones.append(_suscripcion(estado="activo", dias=15))

    r = _cliente(sesion).post(RUTA, json=_body())

    assert r.status_code == 409, r.text
    assert "plan vigente" in r.json()["detail"].lower()
    assert not any(isinstance(o, Suscripcion) for o in sesion.agregados)


def test_d_doble_clic_no_crea_una_segunda_suscripcion():
    sesion = _SesionFalsa(plan=_plan(creditos=10), alumno=_alumno())
    cliente = _cliente(sesion)

    primera = cliente.post(RUTA, json=_body())
    segunda = cliente.post(RUTA, json=_body())

    assert primera.status_code == 201, primera.text
    assert segunda.status_code == 409, segunda.text
    creadas = [o for o in sesion.agregados if isinstance(o, Suscripcion)]
    assert len(creadas) == 1


# ══════════════════════════════════════════════════════════════════════════
# (e) 409 si hay cobro recurrente de Mercado Pago vivo
# ══════════════════════════════════════════════════════════════════════════
def test_e_409_si_hay_cobro_recurrente_vivo():
    sesion = _SesionFalsa(plan=_plan(creditos=10), alumno=_alumno())
    sesion.suscripciones.append(
        _suscripcion(estado="activo", dias=15, mp="preapproval-vivo"))

    r = _cliente(sesion).post(RUTA, json=_body())

    assert r.status_code == 409, r.text
    assert "recurrente" in r.json()["detail"].lower() or \
        "Mercado Pago" in r.json()["detail"]
    assert not any(isinstance(o, Suscripcion) for o in sesion.agregados)


# ══════════════════════════════════════════════════════════════════════════
# (f) 404 si el plan o el alumno son de otro tenant / el usuario no es alumno
# ══════════════════════════════════════════════════════════════════════════
def test_f_404_si_el_plan_es_de_otro_tenant():
    # El plan existe pero en OTRO box: el query del endpoint filtra por tenant
    # del token, así que aparecería "no encontrado" (sin revelar que existe allá).
    sesion = _SesionFalsa(plan=_plan(tenant_id=OTRO_TENANT), alumno=_alumno())

    r = _cliente(sesion).post(RUTA, json=_body())

    assert r.status_code == 404, r.text
    assert r.json()["detail"] == "Plan no encontrado"


def test_f_404_si_el_alumno_es_de_otro_tenant():
    sesion = _SesionFalsa(plan=_plan(), alumno=_alumno(tenant_id=OTRO_TENANT))

    r = _cliente(sesion).post(RUTA, json=_body())

    assert r.status_code == 404, r.text
    assert r.json()["detail"] == "Alumno no encontrado"


def test_f_404_si_el_usuario_no_es_alumno():
    sesion = _SesionFalsa(plan=_plan(), alumno=_alumno(rol=RolUsuario.coach))

    r = _cliente(sesion).post(RUTA, json=_body())

    assert r.status_code == 404, r.text
    assert r.json()["detail"] == "Alumno no encontrado"


# ══════════════════════════════════════════════════════════════════════════
# (g) 401 sin sesión y 403 para un token que no es admin
# ══════════════════════════════════════════════════════════════════════════
def test_g_401_sin_sesion():
    sesion = _SesionFalsa(plan=_plan(), alumno=_alumno())
    r = _cliente_sin_sesion(sesion).post(RUTA, json=_body())
    assert r.status_code == 401, r.text


@pytest.mark.parametrize("rol", ["alumno", "coach"])
def test_g_403_para_token_que_no_es_admin(rol):
    sesion = _SesionFalsa(plan=_plan(), alumno=_alumno())
    r = _cliente(sesion, rol=rol).post(RUTA, json=_body())
    assert r.status_code == 403, r.text
    assert not any(isinstance(o, Suscripcion) for o in sesion.agregados)


# ══════════════════════════════════════════════════════════════════════════
# (h) 422 de validación
# ══════════════════════════════════════════════════════════════════════════
@pytest.mark.parametrize("clases", [0, -3, 11, 999])
def test_h_422_clases_fuera_de_rango(clases):
    sesion = _SesionFalsa(plan=_plan(creditos=10), alumno=_alumno())
    r = _cliente(sesion).post(RUTA, json=_body(clases_restantes=clases))
    assert r.status_code == 422, r.text
    assert not any(isinstance(o, Suscripcion) for o in sesion.agregados)


def test_h_422_falta_clases_en_plan_con_creditos():
    sesion = _SesionFalsa(plan=_plan(creditos=10), alumno=_alumno())
    r = _cliente(sesion).post(RUTA, json=_body(clases_restantes=None))
    assert r.status_code == 422, r.text


@pytest.mark.parametrize("dias", [0, -1, -30])
def test_h_422_fecha_pasada_o_de_hoy(dias):
    sesion = _SesionFalsa(plan=_plan(creditos=10), alumno=_alumno())
    r = _cliente(sesion).post(
        RUTA, json=_body(fecha_vencimiento=str(hoy_santiago() + timedelta(days=dias))
                         if dias else str(hoy_santiago())))
    assert r.status_code == 422, r.text


def test_h_422_nota_mas_de_200():
    sesion = _SesionFalsa(plan=_plan(creditos=10), alumno=_alumno())
    r = _cliente(sesion).post(RUTA, json=_body(nota="x" * 201))
    assert r.status_code == 422, r.text


# ══════════════════════════════════════════════════════════════════════════
# (i) Auditoría: acción de traspaso + nota (única trazabilidad del origen)
# ══════════════════════════════════════════════════════════════════════════
def test_i_auditoria_registra_el_traspaso_y_la_nota():
    sesion = _SesionFalsa(plan=_plan(creditos=10), alumno=_alumno())
    r = _cliente(sesion).post(
        RUTA, json=_body(clases_restantes=6, nota="viene de BoxMagic"))
    assert r.status_code == 201, r.text

    auditorias = [o for o in sesion.agregados if isinstance(o, Auditoria)]
    assert len(auditorias) == 1
    a = auditorias[0]
    assert a.accion == "CREATE"
    assert a.entidad == "suscripcion"
    assert a.usuario_id == ADMIN_ID
    det = a.detalle
    assert det["accion"] == "cargar_plan_existente"
    assert det["origen"] == "traspaso_boxmagic"
    assert det["usuario_id"] == ALUMNO
    assert det["plan_id"] == PLAN_ID
    assert det["creditos_disponibles"] == 6
    assert det["nota"] == "viene de BoxMagic"


# ══════════════════════════════════════════════════════════════════════════
# (j) La suscripción creada es "plan que da acceso hoy" (las condiciones de
#     `da_acceso_hoy`, el MISMO predicado de `POST /reservas` / asistencia)
# ══════════════════════════════════════════════════════════════════════════
def test_j_la_suscripcion_creada_da_acceso_hoy():
    sesion = _SesionFalsa(plan=_plan(creditos=10), alumno=_alumno())
    r = _cliente(sesion).post(RUTA, json=_body())
    assert r.status_code == 201, r.text

    sub = [o for o in sesion.agregados if isinstance(o, Suscripcion)][0]
    estado = getattr(sub.estado, "value", sub.estado)
    # `da_acceso_hoy` == estado fuera de "nunca vigentes" + fuera de "sin acceso"
    # + `vigente_hoy(fecha_expiracion)` (días de Chile). Las tres se cumplen.
    assert estado not in ESTADOS_SUSCRIPCION_NUNCA_VIGENTES
    assert estado not in ESTADOS_SUSCRIPCION_SIN_ACCESO
    assert vigente_el_dia(sub.fecha_expiracion) is True
    assert _es_vigente(sub) is True


# ══════════════════════════════════════════════════════════════════════════
# (k) Correo OPCIONAL (best-effort) + escape del HTML
# ══════════════════════════════════════════════════════════════════════════
def test_k_sin_avisar_no_envia_correo(monkeypatch):
    llamadas = []
    monkeypatch.setattr(email_service, "enviar_email_plan_cargado",
                        lambda *a, **k: llamadas.append(k) or True)
    sesion = _SesionFalsa(plan=_plan(creditos=10), alumno=_alumno())
    r = _cliente(sesion).post(RUTA, json=_body(avisar_por_correo=False))
    assert r.status_code == 201, r.text
    assert r.json()["correo_enviado"] is False
    assert llamadas == []


def test_k_con_avisar_envia_una_vez(monkeypatch):
    llamadas = []
    monkeypatch.setattr(email_service, "enviar_email_plan_cargado",
                        lambda **k: llamadas.append(k) or True)
    sesion = _SesionFalsa(plan=_plan(creditos=10), alumno=_alumno())
    r = _cliente(sesion).post(
        RUTA, json=_body(avisar_por_correo=True, clases_restantes=5))
    assert r.status_code == 201, r.text
    assert r.json()["correo_enviado"] is True
    assert len(llamadas) == 1
    assert llamadas[0]["clases"] == 5
    assert llamadas[0]["plan"] == "Plan Intermedio"


def test_k_fallo_de_correo_no_rompe_la_carga(monkeypatch):
    def _revienta(**k):
        raise RuntimeError("SMTP caído")
    monkeypatch.setattr(email_service, "enviar_email_plan_cargado", _revienta)
    sesion = _SesionFalsa(plan=_plan(creditos=10), alumno=_alumno())
    r = _cliente(sesion).post(RUTA, json=_body(avisar_por_correo=True))
    assert r.status_code == 201, r.text
    assert r.json()["correo_enviado"] is False
    assert any(isinstance(o, Suscripcion) for o in sesion.agregados)


def test_k_el_html_escapa_nombre_y_plan():
    asunto, html = email_service.render_email_plan_cargado(
        "<Ricardo>", "<Plan>", 5, date(2026, 12, 31))
    assert "Tu plan ya esta cargado" in asunto
    assert "&lt;Ricardo&gt;" in html
    assert "&lt;Plan&gt;" in html
    assert "<Ricardo>" not in html
    assert "<Plan>" not in html
    # Plan ilimitado: sin "te quedan N clases".
    _asunto2, html2 = email_service.render_email_plan_cargado(
        "Ana", "Full", None, date(2026, 12, 31))
    assert "Te quedan" not in html2
    assert "Vence el" in html2
