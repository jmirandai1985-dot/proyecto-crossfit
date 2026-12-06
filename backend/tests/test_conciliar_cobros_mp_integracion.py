"""Conciliación de cobros automáticos aprobados en MP sin registro local (punto A).

INTEGRACIÓN contra la app real y la rama TEST (la fixture `db` falla cerrado si
`DATABASE_URL` no es de TEST). Mercado Pago se mockea SIEMPRE:
`mercadopago_cliente.buscar_cobros_autorizados` se reemplaza por un espía, así que
este archivo NUNCA sale a la red.

El servicio SÓLO DETECTA: ninguna prueba espera escrituras (la (g) lo verifica
contando filas antes y después).

Casos:
  a) cobro aprobado en MP sin fila en `pagos` → aparece en `detalle`/`faltantes`
  b) cobro aprobado con fila `ap:<id>`       → no aparece
  c) cobro de MP NO aprobado                 → no aparece
  d) suscripción 'rechazado' / 'inactiva'    → no se consulta a MP
  e) MP lanza `ErrorMercadoPago` en una      → `errores=1` y las demás siguen
  f) MP lanza `RuntimeError` en una          → `errores=1` y las demás siguen
  g) ninguna fila cambia (conteos antes/después)
  h) cobro fuera de la ventana de `dias`     → no aparece

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_conciliar_cobros_mp_integracion.py -q --noconftest
"""
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services import mercadopago_cliente as mp                  # noqa: E402
from app.services.conciliar_cobros_mp import (                     # noqa: E402
    DIAS_POR_DEFECTO,
    conciliar_cobros_mp,
)


# ── Fixtures ────────────────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def db():
    """Sesión contra la MISMA rama TEST que ve la app (falla cerrado)."""
    from app.core.config import is_test_db_url, settings
    from app.db.database import SessionLocal

    if not is_test_db_url(settings.DATABASE_URL):
        pytest.fail("DATABASE_URL no es una rama de TEST: aborto por seguridad")
    sesion = SessionLocal()
    yield sesion
    sesion.close()


class _BuscarCobros:
    """Espía de `mercadopago_cliente.buscar_cobros_autorizados` (cero red).

    `por_preapproval` mapea preapproval → lista de cobros que "devuelve MP" y
    `errores` preapproval → excepción a lanzar. Registra cada consulta en
    `llamadas` (y los kwargs en `argumentos`, para poder mirar la ventana).
    """

    def __init__(self):
        self.llamadas = []
        self.argumentos = []
        self.por_preapproval = {}
        self.errores = {}

    def __call__(self, preapproval_id, **kwargs):
        self.llamadas.append(preapproval_id)
        self.argumentos.append(kwargs)
        error = self.errores.get(preapproval_id)
        if error is not None:
            raise error
        return list(self.por_preapproval.get(preapproval_id) or [])


@pytest.fixture
def cobros(monkeypatch):
    """Sustituye `buscar_cobros_autorizados`: NUNCA se llama a MP de verdad."""
    espia = _BuscarCobros()
    monkeypatch.setattr(mp, "buscar_cobros_autorizados", espia)
    return espia


def _cobro(cobro_id, *, monto=44000, estado_pago="approved", estado_cobro=None,
           dias_atras=1):
    """Un `authorized_payment` como lo devuelve MP (`approved` por defecto)."""
    fecha = datetime.now(timezone.utc) - timedelta(days=dias_atras)
    datos = {
        "id": cobro_id,
        "preapproval_id": "preap-x",
        "status": estado_cobro or "processed",
        "transaction_amount": monto,
        "date_created": fecha.isoformat(),
    }
    if estado_pago is not None:
        datos["payment"] = {"id": f"pay-{cobro_id}", "status": estado_pago,
                            "date_approved": fecha.isoformat()}
    return datos


# ── Helpers de datos ────────────────────────────────────────────────────────
def _rut_valido() -> str:
    """RUT chileno válido y único (módulo 11)."""
    cuerpo = str(10_000_000 + uuid.uuid4().int % 90_000_000)
    suma, multiplo = 0, 2
    for digito in reversed(cuerpo):
        suma += int(digito) * multiplo
        multiplo = 2 if multiplo == 7 else multiplo + 1
    resto = 11 - suma % 11
    dv = "0" if resto == 11 else ("K" if resto == 10 else str(resto))
    return f"{cuerpo}-{dv}"


def _insertar_usuario(db, tenant_id, correo):
    return db.execute(text("""
        INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                              activo, estado, created_at)
        VALUES (:t, :r, :nom, :c, 'x', 'alumno', true, 'activo', now())
        RETURNING id"""),
        {"t": tenant_id, "r": _rut_valido(), "nom": f"Alumno {correo}",
         "c": correo}).scalar()


def _insertar_plan(db, tenant_id, nombre):
    return db.execute(text("""
        INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, precio_clp,
                            duracion_dias, activo, es_comercial)
        VALUES (:t, :n, 20, false, 40000, 30, true, true) RETURNING id"""),
        {"t": tenant_id, "n": nombre}).scalar()


def _insertar_suscripcion(db, tenant_id, usuario_id, plan_id, *, estado="activo",
                          preapproval=None):
    return db.execute(text("""
        INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado,
                                   creditos_totales, creditos_disponibles,
                                   fecha_inicio, fecha_expiracion, mp_preapproval_id)
        VALUES (:t, :u, :p, :e, 20, 20, now(), now() + interval '20 days', :mp)
        RETURNING id"""),
        {"t": tenant_id, "u": usuario_id, "p": plan_id, "e": estado,
         "mp": preapproval or f"preap-conc-{uuid.uuid4().hex[:10]}"}).scalar()


def _insertar_pago(db, tenant_id, usuario_id, suscripcion_id, referencia):
    """La fila que deja el webhook: `external_reference = 'ap:<id del cobro>'`."""
    return db.execute(text("""
        INSERT INTO pagos (tenant_id, usuario_id, concepto, referencia_tipo,
                           referencia_id, monto_clp, moneda, estado, proveedor,
                           external_reference)
        VALUES (:t, :u, 'membresia', 'suscripcion', :ref_id, 44000, 'CLP',
                'aprobado', 'mercadopago', :ext)
        RETURNING id"""),
        {"t": tenant_id, "u": usuario_id, "ref_id": suscripcion_id,
         "ext": referencia}).scalar()


def _contar(db, tabla, tenant_id):
    return db.execute(text(f"SELECT count(*) FROM {tabla} WHERE tenant_id = :t"),
                      {"t": tenant_id}).scalar()


def _suscripcion(db, suscripcion_id):
    db.rollback()
    db.expire_all()
    return db.execute(text(
        "SELECT estado, mp_estado FROM suscripciones WHERE id = :i"),
        {"i": suscripcion_id}).first()


@pytest.fixture
def escenario(db):
    """Box propio con un plan y dos alumnos (para lotes de 2 suscripciones)."""
    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}"
    datos = {"sufijo": sufijo, "tenant": None, "plan": None, "alumnos": []}
    try:
        datos["tenant"] = db.execute(text("""
            INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
            VALUES (:n, :s, :pub, true, now()) RETURNING id"""),
            {"n": f"Box Conc {sufijo}", "s": f"box-conc-{sufijo}".lower(),
             "pub": str(uuid.uuid4())}).scalar()
        datos["plan"] = _insertar_plan(db, datos["tenant"], f"Plan Conc {sufijo}")
        for i in range(2):
            datos["alumnos"].append(_insertar_usuario(
                db, datos["tenant"], f"conc{i}.{sufijo}@test.local"))
        db.commit()
    except Exception:
        db.rollback()
        raise

    yield datos

    db.rollback()
    try:
        for tabla in ("notificaciones", "notificaciones_enviadas"):
            db.execute(text(
                f"DELETE FROM {tabla} WHERE alumno_id IN "
                "(SELECT id FROM usuarios WHERE tenant_id = :t)"),
                {"t": datos["tenant"]})
        for tabla in ("pagos_eventos", "pagos", "auditoria", "suscripciones",
                      "usuarios", "planes"):
            db.execute(text(f"DELETE FROM {tabla} WHERE tenant_id = :t"),
                       {"t": datos["tenant"]})
        db.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": datos["tenant"]})
        db.commit()
    except Exception as error:  # pragma: no cover - sólo si el test rompió la BD
        db.rollback()
        print(f"\n[WARN] no se pudo limpiar el escenario de conciliación: {error}")


def _crear(escenario, db, *, indice=0, estado="activo", preapproval=None):
    """Suscripción del box de prueba (con preapproval propio si no se pasa uno)."""
    sub = _insertar_suscripcion(
        db, escenario["tenant"], escenario["alumnos"][indice], escenario["plan"],
        estado=estado, preapproval=preapproval)
    db.commit()
    return sub


def _conciliar(escenario, db, **kwargs):
    """Corre el servicio ACOTADO al box del test (no mira filas de otros)."""
    return conciliar_cobros_mp(db, tenant_id=escenario["tenant"], **kwargs)


# ── a) cobro aprobado sin fila en `pagos` → falta ───────────────────────────
def test_cobro_aprobado_sin_registro_aparece(db, escenario, cobros):
    sub = _crear(escenario, db, preapproval="preap-a")
    cobros.por_preapproval["preap-a"] = [_cobro("cobro-1", monto=44990)]

    resumen = _conciliar(escenario, db)

    assert (resumen["revisadas"], resumen["faltantes"],
            resumen["errores"]) == (1, 1, 0)
    assert len(resumen["detalle"]) == 1
    faltante = resumen["detalle"][0]
    assert isinstance(faltante, tuple), "el contrato del detalle es una tupla"
    assert faltante.suscripcion_id == sub
    assert faltante.mp_preapproval_id == "preap-a"
    assert faltante.authorized_payment_id == "cobro-1"
    assert faltante.monto == 44990
    assert faltante.fecha_mp is not None
    assert cobros.llamadas == ["preap-a"]


# ── b) cobro aprobado CON fila `ap:<id>` → no aparece ───────────────────────
def test_cobro_ya_registrado_no_aparece(db, escenario, cobros):
    sub = _crear(escenario, db, preapproval="preap-b")
    _insertar_pago(db, escenario["tenant"], escenario["alumnos"][0], sub,
                   "ap:cobro-2")
    db.commit()
    cobros.por_preapproval["preap-b"] = [_cobro("cobro-2")]

    resumen = _conciliar(escenario, db)

    assert (resumen["revisadas"], resumen["faltantes"],
            resumen["errores"]) == (1, 0, 0)
    assert resumen["detalle"] == []


# ── c) cobro NO aprobado en MP → no aparece ────────────────────────────────
def test_cobro_no_aprobado_no_aparece(db, escenario, cobros):
    _crear(escenario, db, preapproval="preap-c")
    cobros.por_preapproval["preap-c"] = [
        _cobro("cobro-rechazado", estado_pago="rejected"),
        _cobro("cobro-programado", estado_pago=None, estado_cobro="scheduled"),
    ]

    resumen = _conciliar(escenario, db)

    assert resumen["faltantes"] == 0
    assert resumen["detalle"] == []


# ── d) suscripción cerrada ('rechazado'/'inactiva') → no se consulta MP ────
@pytest.mark.parametrize("estado", ["rechazado", "inactiva"])
def test_suscripcion_cerrada_no_se_consulta(db, escenario, cobros, estado):
    _crear(escenario, db, estado=estado, preapproval=f"preap-{estado}")
    cobros.por_preapproval[f"preap-{estado}"] = [_cobro(f"cobro-{estado}")]

    resumen = _conciliar(escenario, db)

    assert resumen["revisadas"] == 0
    assert cobros.llamadas == [], "una suscripción cerrada no se consulta"
    assert resumen["faltantes"] == 0


# ── e) ErrorMercadoPago en una → `errores=1` y las demás siguen ────────────
def test_error_de_mp_no_aborta_el_lote(db, escenario, cobros):
    _crear(escenario, db, indice=0, preapproval="preap-e1")
    _crear(escenario, db, indice=1, preapproval="preap-e2")
    cobros.errores["preap-e1"] = mp.ErrorMercadoPago("MP caído (simulado)")
    cobros.por_preapproval["preap-e2"] = [_cobro("cobro-e2")]

    resumen = _conciliar(escenario, db)

    assert (resumen["revisadas"], resumen["faltantes"],
            resumen["errores"]) == (2, 1, 1)
    assert [c.authorized_payment_id for c in resumen["detalle"]] == ["cobro-e2"]


# ── f) excepción NO prevista en una → `errores=1` y las demás siguen ───────
def test_excepcion_no_prevista_no_aborta_el_lote(db, escenario, cobros):
    _crear(escenario, db, indice=0, preapproval="preap-f1")
    _crear(escenario, db, indice=1, preapproval="preap-f2")
    cobros.errores["preap-f1"] = RuntimeError("fallo del SDK (simulado)")
    cobros.por_preapproval["preap-f2"] = [_cobro("cobro-f2")]

    resumen = _conciliar(escenario, db)

    assert (resumen["revisadas"], resumen["faltantes"],
            resumen["errores"]) == (2, 1, 1)
    assert [c.authorized_payment_id for c in resumen["detalle"]] == ["cobro-f2"]


# ── g) la conciliación NO escribe nada ─────────────────────────────────────
def test_no_escribe_nada_en_la_base(db, escenario, cobros):
    sub = _crear(escenario, db, preapproval="preap-g")
    cobros.por_preapproval["preap-g"] = [_cobro("cobro-g")]
    antes = (_contar(db, "suscripciones", escenario["tenant"]),
             _contar(db, "pagos", escenario["tenant"]))
    antes_fila = _suscripcion(db, sub)

    resumen = _conciliar(escenario, db)

    despues = (_contar(db, "suscripciones", escenario["tenant"]),
               _contar(db, "pagos", escenario["tenant"]))
    assert despues == antes, "la conciliación NO crea ni borra filas"
    assert resumen["faltantes"] == 1
    fila = _suscripcion(db, sub)
    assert (fila.estado, fila.mp_estado) == (antes_fila.estado,
                                             antes_fila.mp_estado)


# ── h) cobro fuera de la ventana de `dias` → no aparece ────────────────────
def test_cobro_fuera_de_la_ventana_no_aparece(db, escenario, cobros):
    _crear(escenario, db, preapproval="preap-h")
    cobros.por_preapproval["preap-h"] = [
        _cobro("cobro-viejo", dias_atras=DIAS_POR_DEFECTO + 10),
        _cobro("cobro-reciente", dias_atras=1),
    ]

    resumen = _conciliar(escenario, db)

    assert [c.authorized_payment_id for c in resumen["detalle"]] == [
        "cobro-reciente"]
    assert resumen["faltantes"] == 1
