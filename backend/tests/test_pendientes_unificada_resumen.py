"""`GET /admin/pendientes/resumen`: los números de las tres pestañas y del menú.

Por qué existe (Tanda 4): la pantalla unificada `/admin/pendientes` muestra TRES
colas (solicitudes de plan, pedidos del Bazar y registros de alumnos) y sus badges
—igual que el menú lateral, la campana y el Dashboard— salen de este único
endpoint. Si un contador no filtrara por tenant, o contara filas YA resueltas, el
badge diría 3 y la lista mostraría 2: el admin dejaría de confiar en el número.

La cola de PREMIOS de referidos se eliminó: los premios del invitador se aplican
solos al cerrar su ciclo y no son un pendiente del admin. Su registro vive en
Marketing → Referidos. El resumen ya NO devuelve la clave `premios`.

Este test llama a la FUNCIÓN del endpoint con una sesión real (sin HTTP, así corre
sin uvicorn) y comprueba, en un box TEMPORAL que se borra al final:

  A. El contrato exacto: 3 enteros (`registros` en 0) + `total` = solicitudes +
     pedidos, con una fila ABIERTA y una CERRADA de cada cola (sólo cuenta la abierta).
  B. Aislamiento: el resumen de OTRO tenant no ve nada del box (todo en 0).
  C. Los registros en `pendiente_activacion` ya NO suman: ningún flujo deja a un
     alumno en ese estado (son filas históricas). `registros` se conserva en 0 por
     contrato con el front y el `total` es lo mismo que cuenta el "En revisión" del
     Inicio móvil (solicitudes + pedidos con comprobante).

Correr (aislado, sin uvicorn):
    cd backend && py -3.12 -m pytest tests/test_pendientes_unificada_resumen.py -q --noconftest
"""
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from app.api.v1.admin import resumen_pendientes
# Registra la tabla `pagos` en el metadata: `Pedido.pago_id` tiene FK a `pagos.id` y, sin este
# import, el flush de un `Pedido` nuevo falla con NoReferencedTableError (el test no importa
# `app.main`, que es lo que carga TODOS los modelos).
from app.models.pago import Pago  # noqa: F401

PREFIJO = "pendientes-resumen-test"
TENANT_INEXISTENTE = 10 ** 9          # ningún box del seed usa este id


@pytest.fixture(scope="module")
def db():
    from app.db.database import SessionLocal
    sesion = SessionLocal()
    try:
        yield sesion
    finally:
        sesion.close()


def _contexto(tenant_id):
    """`current_user` como lo arma `get_current_admin` (acá sólo importa el tenant)."""
    return {"usuario_id": 1, "tenant_id": tenant_id, "rol": "administrador",
            "correo": "pendientes@test.local"}


def _borrar_box(db, tenant):
    """Borra el box temporal de la hoja al tronco.

    Cada DELETE va en su propio savepoint: si una FK inesperada rechaza uno, el resto
    se limpia igual y lo que quedó se reporta como warning VISIBLE (no un residuo
    silencioso en la BD de TEST).
    """
    import warnings

    tablas = ["pedidos", "solicitudes_planes", "productos", "planes", "usuarios"]
    for _ in range(3):
        for tabla in list(tablas):
            try:
                with db.begin_nested():
                    db.execute(text(f"DELETE FROM {tabla} WHERE tenant_id = :t"),
                               {"t": tenant})
            except Exception:
                continue
            tablas.remove(tabla)
        if not tablas:
            break
    try:
        with db.begin_nested():
            db.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": tenant})
    except Exception:
        tablas.append("tenants")
    if tablas:
        warnings.warn(f"[residuo] box {tenant} de {PREFIJO}: quedaron {tablas}",
                      stacklevel=2)
    db.commit()


def _sincronizar_secuencias(db, tablas):
    """Pone cada secuencia en MAX(id)+1 (mismo patrón que `scripts/sync_test_from_prod.py`).

    TEST se rellena con dumps de PRODUCCIÓN, que traen los `id` explícitos: la secuencia
    se queda atrás y el siguiente INSERT choca con la PK (`duplicate key ... pkey`). No es
    un problema de este test sino del box, pero un test no puede depender de que nadie haya
    corrido un sync a mitad de la corrida: se sincroniza antes de insertar.
    """
    for tabla in tablas:
        db.execute(text(
            f"SELECT setval(pg_get_serial_sequence('{tabla}', 'id'), "
            f"COALESCE((SELECT MAX(id) FROM {tabla}), 0) + 1, false)"))


@pytest.fixture(scope="module")
def box(db, request):
    """Box temporal con UNA fila abierta + UNA cerrada en cada una de las 3 colas."""
    from app.models.pedido import Pedido
    from app.models.plan import Plan
    from app.models.producto import Producto
    from app.models.solicitud_plan import SolicitudPlan
    from app.models.usuario import RolUsuario

    sufijo = f"{datetime.now():%Y%m%d%H%M%S%f}"
    alta = datetime.now(timezone.utc)
    datos = {"ids": {}}

    tenant = db.execute(text("""
        INSERT INTO tenants (nombre, subdomain, public_id, activo, created_at)
        VALUES (:n, :s, :pub, true, :alta) RETURNING id"""),
        {"n": f"Box {PREFIJO} {sufijo}", "s": f"{PREFIJO}-{sufijo}",
         "pub": str(uuid.uuid4()), "alta": alta}).scalar()
    datos["tenant_id"] = tenant
    # Si una inserción de abajo falla, el `finally` de la fixture NO corre (nunca se
    # llegó al `yield`): el finalizer sí, así el box no queda en TEST.
    request.addfinalizer(lambda: _borrar_box(db, tenant))

    # Las secuencias pueden venir atrasadas de un dump de PROD (ver docstring del helper).
    _sincronizar_secuencias(db, ["planes", "productos"])

    def usuario(nombre, rol, estado):
        # `activo` es derivado de `estado`: la CHECK `ck_usuarios_activo_estado`
        # (migración 034) exige `activo = (estado = 'activo')`, así que un alumno
        # en `pendiente_activacion` va con activo=false.
        return db.execute(text("""
            INSERT INTO usuarios (tenant_id, rut, nombre, correo, password_hash, rol,
                                  activo, estado, created_at)
            VALUES (:t, :r, :n, :c, 'x', :rol, :activo, :estado, :alta) RETURNING id"""),
            {"t": tenant, "r": f"{sufijo[-6:]}-{uuid.uuid4().hex[:4]}", "n": nombre,
             "c": f"{PREFIJO}.{uuid.uuid4().hex[:10]}@test.local",
             "rol": getattr(rol, "value", rol), "estado": estado,
             "activo": estado == "activo", "alta": alta}).scalar()

    # Registros: 1 alumno esperando activación (+1 activo y +1 coach pendiente que NO cuentan).
    pendiente = usuario("Alumno Pendiente TEST", RolUsuario.alumno, "pendiente_activacion")
    activo = usuario("Alumno Activo TEST", RolUsuario.alumno, "activo")
    usuario("Coach Pendiente TEST", RolUsuario.coach, "pendiente_activacion")

    plan = Plan(tenant_id=tenant, nombre=f"Plan {sufijo}", precio_clp=20000)
    producto = Producto(tenant_id=tenant, nombre=f"Producto {sufijo}", precio=5000, stock=5)
    db.add_all([plan, producto])
    db.flush()

    # Solicitudes: 1 `pending` CON comprobante (transferencia, SÍ cuenta)
    # (+1 `approved`, que ya no es trabajo del admin).
    # Parte I (Solicitudes de plan): la `pending` SIN voucher (pago online) NO cuenta.
    db.add_all([
        SolicitudPlan(tenant_id=tenant, alumno_id=pendiente, plan_id=plan.id,
                      estado="pending", voucher_url="test://voucher.png"),
        SolicitudPlan(tenant_id=tenant, alumno_id=activo, plan_id=plan.id,
                      estado="approved"),
    ])
    # Pedidos: 1 `pendiente` CON comprobante (transferencia, SÍ cuenta) (+1 `entregado`).
    # Parte I: el `pendiente` SIN voucher (pago online) NO cuenta en la cola del admin.
    db.add_all([
        Pedido(tenant_id=tenant, alumno_id=activo, producto_id=producto.id,
               cantidad=1, total=5000, estado="pendiente",
               voucher_url="test://voucher.png"),
        Pedido(tenant_id=tenant, alumno_id=activo, producto_id=producto.id,
               cantidad=1, total=5000, estado="entregado"),
    ])
    db.commit()

    datos["ids"] = {"alumno_pendiente": pendiente}
    datos["db"] = db
    try:
        yield datos
    finally:
        db.rollback()
        _borrar_box(db, tenant)


# ── A. Contrato: 3 contadores, sólo las filas ABIERTAS ───────────────────────
def test_a_el_resumen_cuenta_solo_las_filas_abiertas_de_cada_cola(box):
    resumen = resumen_pendientes(box["db"], _contexto(box["tenant_id"]))

    assert resumen == {"solicitudes": 1, "pedidos": 1, "registros": 0,
                       "total": 2}, (
        "el box tiene UNA fila abierta y UNA cerrada por cola: sólo cuenta la abierta; "
        "los registros en `pendiente_activacion` NO suman (el escritorio cuenta lo "
        "mismo que el 'En revisión' del móvil)")
    assert all(isinstance(valor, int) for valor in resumen.values()), (
        "el front pinta estos valores directo en el badge: enteros, no Decimal")
    assert "premios" not in resumen, (
        "los premios de referidos se aplican solos: ya no son un pendiente")


# ── B. Aislamiento entre boxes ───────────────────────────────────────────────
def test_b_otro_box_no_ve_los_pendientes_ajenos(box):
    resumen = resumen_pendientes(box["db"], _contexto(TENANT_INEXISTENTE))

    assert resumen == {"solicitudes": 0, "pedidos": 0, "registros": 0,
                       "total": 0}, (
        "los tres COUNT filtran por el tenant del token: un box sin datos ve ceros")


# ── C. Los registros en `pendiente_activacion` YA NO son un pendiente ────────
def test_c_los_registros_pendientes_de_activacion_no_suman(box):
    """Ningún flujo deja a un alumno en `pendiente_activacion`: no es trabajo del admin.

    El fixture deja un ALUMNO y un COACH por activar (fila histórica): el resumen
    tiene que devolver `registros` en 0 y no sumarlos al total.
    """
    pendientes = box["db"].execute(text(
        "SELECT count(*) FROM usuarios "
        "WHERE tenant_id = :t AND estado = 'pendiente_activacion'"),
        {"t": box["tenant_id"]}).scalar()
    assert pendientes == 2, "el fixture deja un ALUMNO y un COACH por activar"

    resumen = resumen_pendientes(box["db"], _contexto(box["tenant_id"]))
    assert resumen["registros"] == 0, (
        "la clave se conserva (contrato con el front) pero siempre en 0")
    assert resumen["total"] == resumen["solicitudes"] + resumen["pedidos"], (
        "el total es lo mismo que cuenta el 'En revisión' del móvil")


# ── D. Parte I: un `pendiente` SIN voucher (pago online) NO suma al badge ────
def test_d_un_pedido_pendiente_sin_voucher_no_se_cuenta(box):
    """El pago ONLINE (sin comprobante) se resuelve solo: no contamina la cola de pedidos."""
    from app.models.pedido import Pedido

    db = box["db"]
    assert resumen_pendientes(db, _contexto(box["tenant_id"]))["pedidos"] == 1, (
        "el fixture deja 1 pendiente CON voucher")

    producto_id = db.execute(text(
        "SELECT id FROM productos WHERE tenant_id = :t LIMIT 1"),
        {"t": box["tenant_id"]}).scalar()
    alumno_id = db.execute(text(
        "SELECT id FROM usuarios WHERE tenant_id = :t AND rol = 'alumno' "
        "AND estado = 'activo' LIMIT 1"), {"t": box["tenant_id"]}).scalar()

    db.add(Pedido(tenant_id=box["tenant_id"], alumno_id=alumno_id,
                  producto_id=producto_id, cantidad=1, total=5000,
                  estado="pendiente", voucher_url=None))
    db.commit()

    resumen = resumen_pendientes(db, _contexto(box["tenant_id"]))
    assert resumen["pedidos"] == 1, (
        "el pendiente SIN voucher (online) no requiere acción del admin: no se cuenta")

    db.rollback()  # deja el box como estaba (el fixture lo borra al final)


# ── E. Parte I (Solicitudes de plan): una `pending` SIN voucher NO suma ─────
def test_e_una_solicitud_pendiente_sin_voucher_no_se_cuenta(box):
    """El pago ONLINE (Mercado Pago, sin comprobante) se resuelve solo: no contamina
    la cola de solicitudes de plan (mismo criterio que `pedidos` en el test D)."""
    from app.models.solicitud_plan import SolicitudPlan

    db = box["db"]
    plan_id = db.execute(text(
        "SELECT id FROM planes WHERE tenant_id = :t LIMIT 1"),
        {"t": box["tenant_id"]}).scalar()
    assert plan_id is not None, "el fixture deja un plan en el box temporal"
    assert resumen_pendientes(db, _contexto(box["tenant_id"]))["solicitudes"] == 1, (
        "el fixture deja 1 solicitud pending CON voucher")

    # Lo que crea el checkout de Mercado Pago ANTES de redirigir: `pending` SIN voucher.
    db.add(SolicitudPlan(tenant_id=box["tenant_id"],
                         alumno_id=box["ids"]["alumno_pendiente"],
                         plan_id=plan_id, estado="pending",
                         voucher_url=None, origen_pago="mercadopago"))
    db.commit()

    resumen = resumen_pendientes(db, _contexto(box["tenant_id"]))
    assert resumen["solicitudes"] == 1, (
        "la solicitud SIN voucher (pago online) no requiere acción del admin: no se cuenta")

    db.rollback()  # deja el box como estaba (el fixture lo borra al final)

