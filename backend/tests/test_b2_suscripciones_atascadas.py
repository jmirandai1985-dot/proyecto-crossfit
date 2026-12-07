"""Punto B2: avisar al admin de las suscripciones atascadas en `pendiente` 7 días.

Contrato que fija este archivo (sin red y sin base de datos):

  1. "atascada" = `estado='pendiente'` con más de 7 días desde `created_at`
     (mismo umbral que `cerrar_pendientes_por_silencio`);
  2. el aviso va a los admins del TENANT con
     `notificaciones_panel.notificar_admins_del_tenant` y UNA sola vez por
     suscripción (la marca es la notificación ya creada, token `[sus:<id>]`);
  3. NUNCA se cambian estados ni se toca la suscripción;
  4. sin admins activos no se crea nada y se reintenta en la próxima pasada;
  5. un error de una fila no aborta el lote.

`MP_SUSCRIPCION_RECURRENTE_HABILITADA` no se toca y no hay ninguna llamada a MP.

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_b2_suscripciones_atascadas.py -q
"""
import inspect
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services import avisar_suscripciones_atascadas as servicio    # noqa: E402
from app.services.cerrar_pendientes_por_silencio import (             # noqa: E402
    DIAS_POR_DEFECTO as DIAS_CERRAR,
)


class _SuscripcionFalsa:
    """Lo mínimo de `Suscripcion` que usa el servicio (no cambia nada de ella)."""

    def __init__(self, id_, tenant_id=1, usuario_id=2, plan_id=3, created_at=None):
        self.id = id_
        self.tenant_id = tenant_id
        self.usuario_id = usuario_id
        self.plan_id = plan_id
        self.estado = "pendiente"
        self.created_at = created_at or (datetime.now(timezone.utc) -
                                         timedelta(days=9))


class _ConsultaFalsa:
    def __init__(self, sesion):
        self.sesion = sesion

    def filter(self, *args, **kwargs):
        self.sesion.filtros.append(args)
        return self

    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        return self.sesion.candidatas

    def first(self):
        return self.sesion.marcas.pop(0) if self.sesion.marcas else None


class _SesionFalsa:
    def __init__(self, candidatas=(), marcas=()):
        self.candidatas = list(candidatas)
        self.marcas = list(marcas)
        self.filtros = []
        self.commits = 0
        self.rollbacks = 0
        self.falla_al_commitear = False

    def query(self, *args, **kwargs):
        return _ConsultaFalsa(self)

    def commit(self):
        if self.falla_al_commitear:
            raise RuntimeError("no se pudo commitear (simulado)")
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


# ── 1. El umbral: 7 días, el mismo de `cerrar_pendientes_por_silencio` ──────
def test_el_umbral_por_defecto_es_siete_dias():
    assert servicio.DIAS_POR_DEFECTO == 7
    assert servicio.DIAS_POR_DEFECTO == DIAS_CERRAR, (
        "B2 usa el MISMO umbral que el cierre por silencio")


def test_el_corte_sale_de_created_at_menos_los_dias():
    db = _SesionFalsa()
    ahora = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)

    servicio.suscripciones_atascadas(db, dias=7, ahora=ahora)

    filtros = db.filtros[0]
    corte = [f for f in filtros if "created_at" in str(getattr(f, "left", ""))]
    assert corte, "la consulta tiene que acotar por created_at"
    assert corte[0].right.value == ahora - timedelta(days=7)


def test_solo_mira_las_pendientes():
    db = _SesionFalsa()

    servicio.suscripciones_atascadas(db, ahora=datetime.now(timezone.utc))

    assert "estado" in str(db.filtros[0][0]), "el estado se filtra en la consulta"
    assert servicio.ESTADOS_ATASCADOS == ("pendiente",)


def test_el_tenant_opcional_agrega_su_filtro():
    db = _SesionFalsa()
    servicio.suscripciones_atascadas(db, tenant_id=5)
    assert len(db.filtros) == 2, "un filtro de estado/fecha y otro de tenant"


# ── 2. La marca: el aviso ya creado ────────────────────────────────────────
def test_sin_aviso_previo_no_hay_marca():
    assert servicio.aviso_ya_enviado(_SesionFalsa(marcas=[None]), 12) is False


def test_con_el_aviso_ya_creado_hay_marca():
    assert servicio.aviso_ya_enviado(_SesionFalsa(marcas=[7]), 12) is True


def test_el_token_identifica_la_suscripcion():
    assert servicio.token_de_aviso(12) == "[sus:12]"
    assert servicio.token_de_aviso("34") == "[sus:34]"


# ── 3. El mensaje ──────────────────────────────────────────────────────────
def test_el_mensaje_lleva_token_dias_y_fecha():
    ahora = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    suscripcion = _SuscripcionFalsa(
        12, created_at=datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc))

    mensaje = servicio.mensaje_de_aviso(suscripcion, dias=7, ahora=ahora)

    assert "[sus:12]" in mensaje, "sin el token no hay deduplicación posible"
    assert "9 días" in mensaje
    assert "pendiente" in mensaje
    assert "alumno #2" in mensaje and "plan #3" in mensaje


# ── 4. El lote: avisa una vez por suscripción y no cambia estados ──────────
@pytest.fixture
def espia(monkeypatch):
    """Sustituye el envío real (campana del panel) y anota cada llamada."""
    llamadas = []

    def _notificar(db, tenant_id, tipo, mensaje, *, commit=True):
        llamadas.append({"tenant_id": tenant_id, "tipo": tipo,
                         "mensaje": mensaje, "commit": commit})
        return 1

    monkeypatch.setattr(servicio.notificaciones_panel,
                        "notificar_admins_del_tenant", _notificar)
    return llamadas


def test_avisa_una_vez_por_suscripcion(espia):
    db = _SesionFalsa(candidatas=[_SuscripcionFalsa(11), _SuscripcionFalsa(12)],
                      marcas=[None, None])

    resumen = servicio.avisar_suscripciones_atascadas(db)

    assert resumen == {"candidatas": 2, "avisadas": 2, "ya_avisadas": 0,
                       "errores": 0}
    assert len(espia) == 2
    assert [c["tipo"] for c in espia] == [servicio.TIPO_AVISO_SUSCRIPCION_ATASCADA] * 2
    assert all(c["commit"] is False for c in espia), (
        "la transacción del lote la cierra el servicio")
    assert "[sus:11]" in espia[0]["mensaje"] and "[sus:12]" in espia[1]["mensaje"]
    assert db.commits == 1, "una sola transacción para todo el lote"


def test_no_repite_el_aviso_si_ya_estaba(espia):
    db = _SesionFalsa(candidatas=[_SuscripcionFalsa(11), _SuscripcionFalsa(12)],
                      marcas=[1, None])

    resumen = servicio.avisar_suscripciones_atascadas(db)

    assert resumen["ya_avisadas"] == 1 and resumen["avisadas"] == 1
    assert len(espia) == 1 and "[sus:12]" in espia[0]["mensaje"]


def test_sin_admins_no_crea_nada_ni_commitea(monkeypatch):
    monkeypatch.setattr(servicio.notificaciones_panel,
                        "notificar_admins_del_tenant",
                        lambda *a, **k: 0)
    db = _SesionFalsa(candidatas=[_SuscripcionFalsa(11)], marcas=[None])

    resumen = servicio.avisar_suscripciones_atascadas(db)

    assert resumen == {"candidatas": 1, "avisadas": 0, "ya_avisadas": 0,
                       "errores": 0}
    assert db.commits == 0, "sin aviso no hay nada que guardar"


def test_un_error_no_aborta_el_lote(monkeypatch):
    llamadas = []

    def _falla_la_primera(db, tenant_id, tipo, mensaje, *, commit=True):
        llamadas.append(tenant_id)
        if len(llamadas) == 1:
            raise RuntimeError("la campana no aceptó el aviso (simulado)")
        return 1

    monkeypatch.setattr(servicio.notificaciones_panel,
                        "notificar_admins_del_tenant", _falla_la_primera)
    db = _SesionFalsa(candidatas=[_SuscripcionFalsa(11), _SuscripcionFalsa(12)],
                      marcas=[None, None])

    resumen = servicio.avisar_suscripciones_atascadas(db)

    assert resumen["errores"] == 1
    assert resumen["avisadas"] == 1, "la segunda sí se avisó"
    assert db.rollbacks == 1
    assert len(llamadas) == 2, "el lote siguió con la siguiente"


def test_si_el_commit_falla_no_se_reporta_como_avisada(espia):
    db = _SesionFalsa(candidatas=[_SuscripcionFalsa(11)], marcas=[None])
    db.falla_al_commitear = True

    resumen = servicio.avisar_suscripciones_atascadas(db)

    assert resumen["errores"] == 1 and resumen["avisadas"] == 0
    assert db.rollbacks == 1


def test_no_cambia_estados_ni_toca_la_suscripcion(espia):
    suscripcion = _SuscripcionFalsa(11)
    db = _SesionFalsa(candidatas=[suscripcion], marcas=[None])

    servicio.avisar_suscripciones_atascadas(db)

    assert suscripcion.estado == "pendiente", "sólo avisa: el estado lo decide el admin"
    codigo = inspect.getsource(servicio)
    assert ".estado =" not in codigo, "el servicio no escribe estados"
    assert "mercadopago_cliente" not in codigo, "no habla con Mercado Pago"
    assert "Suscripcion.estado.is_(" not in codigo and "estado=" not in codigo
