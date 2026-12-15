"""
Seed IDEMPOTENTE para la BD de TEST.
Siempre limpia los datos de prueba anteriores y los recrea con fechas DINAMICAS.
Cada corrida empieza desde cero, sin importar cuando se ejecute.
"""
from datetime import datetime, timedelta, timezone, date, time
import uuid
import importlib
import os
import sys
# PROD se obtiene de settings.DATABASE_URL con ENVIRONMENT=''
# (definido en _run_tests_orchestrator.py)


# ── SEGURIDAD: Verificar que ENVIRONMENT sea 'test' ───────────────
# Si alguien ejecuta este script directamente sin ENVIRONMENT=test,
# config.py cargaría .env (producción) y borraría datos reales.
# Esta verificación ocurre ANTES de cualquier import que cargue config.
ENV = os.environ.get("ENVIRONMENT", "")
if ENV != "test":
    print("="*60)
    print("ABORTADO: ENVIRONMENT debe ser 'test' para correr este seed.")
    print("Usa el orquestador (python _run_tests_orchestrator.py) o")
    print("exporta ENVIRONMENT=test manualmente antes de ejecutar.")
    print(f"ENVIRONMENT actual: '{ENV}'")
    print("="*60)
    sys.exit(1)

# MUST be set before any app import (redundante pero explícito)
os.environ["ENVIRONMENT"] = "test"

_config = importlib.import_module("app.core.config")
settings = _config.settings
engine = importlib.import_module("app.db.database").engine
Base = importlib.import_module("app.db.database").Base
importlib.import_module("app.models")  # registra todas las tablas en Base.metadata
DB = importlib.import_module("app.db.database").SessionLocal
text = importlib.import_module("sqlalchemy").text
Tenant = importlib.import_module("app.models.tenant").Tenant
Usuario = importlib.import_module("app.models.usuario").Usuario
Movimiento = importlib.import_module("app.models.movimiento").Movimiento
Plan = importlib.import_module("app.models.plan").Plan
Suscripcion = importlib.import_module("app.models.suscripcion").Suscripcion
Disciplina = importlib.import_module("app.models.disciplina").Disciplina
Horario = importlib.import_module("app.models.horario_base").HorarioBase
Clase = importlib.import_module("app.models.clase").Clase
Wod = importlib.import_module("app.models.wod").Wod
EstadoWod = importlib.import_module("app.models.wod").EstadoWod
WodMovimiento = importlib.import_module(
    "app.models.wod_movimiento").WodMovimiento
HistorialRM = importlib.import_module("app.models.historial_rm").HistorialRM
Reserva = importlib.import_module("app.models.reserva").Reserva
# Mis WODs: el `create_all()` del bootstrap de TEST sólo crea los modelos
# importados. Registrarlo acá garantiza `wod_resultados` en una rama nueva.
WodResultado = importlib.import_module("app.models.wod_resultado").WodResultado
# Bazar: tallas/variantes por producto (migración 083). Importar el módulo
# registra también `productos` y `producto_imagenes` (viven en el mismo archivo).
ProductoVariante = importlib.import_module(
    "app.models.producto").ProductoVariante

# ── MODELOS ANALÍTICOS / ML / DATA MARTS ────────────────────────────────────
# `Base.metadata.create_all()` sólo crea las tablas de los modelos que fueron
# IMPORTADOS. `app/models/__init__.py` no importa estos módulos y el seed tampoco
# los necesita para insertar datos, así que en una rama TEST vacía faltaban 7
# tablas que antes se heredaban de PROD: churn_gestion, daily_kpis, ml_modelos,
# monthly_kpis, predictions_churn, predictions_forecast y segmentacion_alumnos.
# Con la rama nueva (proyecto urban-training-box) eso hacía
# fallar los tests de churn/BI con "relation ... does not exist". Registrarlos
# acá garantiza que el bootstrap del esquema quede completo.
# (D6: `student_segments` se eliminó en la migración 062: no tenía consumidores.)
for _modelo_analitico in (
    "app.models.churn_gestion",
    "app.models.daily_kpis",
    "app.models.ml_modelo",
    "app.models.monthly_kpis",
    "app.models.predictions_churn",
    "app.models.predictions_forecast",
    "app.models.segmentacion_alumno",
):
    importlib.import_module(_modelo_analitico)

# Cuentas PERMANENTES del instituto (demo.*@urbanbox.cl): este seed borra TODOS los
# usuarios y TODOS los tenants, y `usuarios.tenant_id` es ON DELETE CASCADE, así que se
# capturan ANTES de la limpieza y se reinsertan AL FINAL (mismos ids y claves). La lista
# y los guards viven en `scripts/cuentas_instituto.py` (mismo módulo que usan los otros
# scripts de limpieza/purga para no tocarlas).
_BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)
_instituto = importlib.import_module("scripts.cuentas_instituto")


DB_URL = settings.DATABASE_URL

print("="*60)
# SEGURIDAD: imprimir SOLO el host (nunca la URL con credenciales).
print(f"BD de TEST: host={DB_URL.split('@')[-1].split('/')[0]}...")
print("="*60)
if not _config.is_test_db_url(DB_URL):
    sys.exit("FATAL: Not test branch (ver TEST_BRANCH_IDS en app/core/config.py)")

# La branch TEST nueva clona a PROD con tablas/FKs/índices que el mapeo de modelos
# no conoce exactamente. La solución estructural es resetear TODO el schema public
# (CASCADE) y dejar que create_all() lo reconstruya limpio.
# Para evitar el caché del pooler de Neon entre el DROP y el CREATE, esta operación
# usa la conexión DIRECTA (sin "-pooler") con un engine NUEVO dedicado al setup.
from sqlalchemy import create_engine
# Conexión DIRECTA (sin "-pooler") para el DDL.
# ⚠️ El replace viejo ("-pooler.sa-east-1" -> ".sa-east-1") YA NO matcheaba: Neon
#    cambió el formato del host a `ep-XXXX-pooler.c-2.sa-east-1.aws.neon.tech`, así
#    que el DROP SCHEMA/CREATE viajaba por el pooler (con su caché de catálogo).
#    Se prioriza DIRECT_URL (la misma que usan alembic y el restore) y, si no
#    estuviera definida, un replace robusto que sirve para los dos formatos.
_setup_url = settings.DIRECT_URL or settings.DATABASE_URL.replace("-pooler.", ".")
setup_engine = create_engine(_setup_url, pool_pre_ping=True)

with setup_engine.connect() as reset_conn:
    reset_conn.execute(text("DROP SCHEMA public CASCADE"))
    reset_conn.execute(text("CREATE SCHEMA public"))
    reset_conn.execute(text("GRANT ALL ON SCHEMA public TO public"))
    reset_conn.commit()
    reset_conn.close()
setup_engine.dispose()

# create_all() también usa un engine fresco sobre la conexión directa para
# garantizar que el catálogo vea el esquema recién creado.
Base.metadata.create_all(bind=create_engine(_setup_url))
print("Tables created (schema public reseteado via directa + create_all limpio)")

# ── MIGRACIONES POST-CREATE (BD nueva puede no tener columnas migradas) ──
# Son idempotentes; el mismo ALTER/CREATE existe en sync_test_from_prod.py
with engine.connect() as conn:
    conn.execute(text(
        "ALTER TABLE disciplinas ADD COLUMN IF NOT EXISTS requiere_coach BOOLEAN NOT NULL DEFAULT true"))
    conn.execute(text(
        "ALTER TABLE planes ADD COLUMN IF NOT EXISTS es_estudiante BOOLEAN NOT NULL DEFAULT false"))
    conn.execute(text(
        "ALTER TABLE planes ADD COLUMN IF NOT EXISTS requiere_certificado_estudiante BOOLEAN NOT NULL DEFAULT false"))
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS coach_disciplinas (
            id SERIAL PRIMARY KEY,
            tenant_id INT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            coach_id INT NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
            disciplina_id INT NOT NULL REFERENCES disciplinas(id) ON DELETE CASCADE,
            activo BOOLEAN NOT NULL DEFAULT true,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """))
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS cobertura_emergencia (
            id SERIAL PRIMARY KEY,
            tenant_id INT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            usuario_id INT REFERENCES usuarios(id) ON DELETE CASCADE,
            coach_id INT NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
            clase_id INT NOT NULL REFERENCES clases(id) ON DELETE CASCADE,
            disciplina_id INT NOT NULL REFERENCES disciplinas(id) ON DELETE CASCADE,
            accion VARCHAR(50) NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """))
    conn.execute(text(
        "ALTER TABLE cobertura_emergencia ADD COLUMN IF NOT EXISTS usuario_id INT REFERENCES usuarios(id) ON DELETE CASCADE"))
    conn.execute(text(
        "ALTER TABLE pedidos ADD COLUMN IF NOT EXISTS voucher_url VARCHAR(500)"))
    # ── Migración 087/088: ahorro del plan largo + matrícula configurable ──
    # `create_all()` crea las columnas sólo en un schema NUEVO; una branch TEST ya
    # creada necesita el ALTER (mismo criterio que las columnas de arriba).
    conn.execute(text(
        "ALTER TABLE planes ADD COLUMN IF NOT EXISTS plan_referencia_id INTEGER "
        "REFERENCES planes(id) ON DELETE SET NULL"))
    conn.execute(text(
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS matricula_activa "
        "BOOLEAN NOT NULL DEFAULT false"))
    conn.execute(text(
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS matricula_monto_clp INTEGER"))
    conn.execute(text(
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS matricula_activada_en "
        "TIMESTAMP WITH TIME ZONE"))
    conn.execute(text(
        "ALTER TABLE solicitudes_planes ADD COLUMN IF NOT EXISTS "
        "matricula_clp_snapshot INTEGER"))
    conn.commit()
print("[OK] Migraciones post-create aplicadas (requiere_coach, es_estudiante, coach_disciplinas, cobertura_emergencia, pedidos.voucher_url)")
# ── DEFAULTS DE SERVIDOR (paridad con PROD) ────────────────────────────────
# `create_all()` crea las columnas desde los modelos, pero los `default=` de
# SQLAlchemy son defaults del ORM (Python): NO generan `DEFAULT` en PostgreSQL.
# PROD sí tiene esos DEFAULT (los agregaron las migraciones/el esquema histórico)
# y varios tests hacen INSERT por SQL crudo omitiendo esas columnas. En el branch
# TEST viejo se heredaban de PROD; en el proyecto nuevo (urban-training-box, rama
# test vacía) faltaban y los INSERT fallaban con NotNullViolation (p. ej.
# usuarios.acepta_correo_reactivacion). Este bloque replica los 82 defaults.
_DEFAULTS_SERVIDOR_1 = """
ALTER TABLE asistencias ALTER COLUMN clase SET DEFAULT 'WOD'::character varying;
ALTER TABLE asistencias ALTER COLUMN presente SET DEFAULT false;
ALTER TABLE avisos_marketing ALTER COLUMN fijado_arriba SET DEFAULT false;
ALTER TABLE churn_gestion ALTER COLUMN estado_gestion SET DEFAULT 'PENDIENTE'::character varying;
ALTER TABLE clases ALTER COLUMN asistentes_confirmados SET DEFAULT 0;
ALTER TABLE clases ALTER COLUMN cancelada SET DEFAULT false;
ALTER TABLE clases ALTER COLUMN cupo_maximo SET DEFAULT 20;
ALTER TABLE coach_disciplinas ALTER COLUMN activo SET DEFAULT true;
ALTER TABLE daily_kpis ALTER COLUMN alumnos_activos SET DEFAULT 0;
ALTER TABLE daily_kpis ALTER COLUMN alumnos_nuevos SET DEFAULT 0;
ALTER TABLE daily_kpis ALTER COLUMN asistentes_totales SET DEFAULT 0;
ALTER TABLE daily_kpis ALTER COLUMN cancellaciones SET DEFAULT 0;
ALTER TABLE daily_kpis ALTER COLUMN clases_ejecutadas SET DEFAULT 0;
ALTER TABLE daily_kpis ALTER COLUMN ingresos_bazar SET DEFAULT 0;
ALTER TABLE daily_kpis ALTER COLUMN ingresos_membresia SET DEFAULT 0;
ALTER TABLE daily_kpis ALTER COLUMN ingresos_total SET DEFAULT 0;
ALTER TABLE daily_kpis ALTER COLUMN ocupacion_promedio SET DEFAULT 0;
ALTER TABLE daily_kpis ALTER COLUMN reservas_confirmadas SET DEFAULT 0;
ALTER TABLE disciplinas ALTER COLUMN activo SET DEFAULT true;
ALTER TABLE disciplinas ALTER COLUMN es_open_box SET DEFAULT false;
ALTER TABLE disciplinas ALTER COLUMN requiere_coach SET DEFAULT true;
ALTER TABLE historial_rm ALTER COLUMN tipo_rm SET DEFAULT 'peso'::character varying;
ALTER TABLE hitos_alumno ALTER COLUMN notificado SET DEFAULT false;
ALTER TABLE horarios ALTER COLUMN activo SET DEFAULT true;
ALTER TABLE horarios ALTER COLUMN cupo_maximo SET DEFAULT 15;
ALTER TABLE monthly_kpis ALTER COLUMN alumnos_activos_inicio SET DEFAULT 0;
ALTER TABLE monthly_kpis ALTER COLUMN alumnos_baja SET DEFAULT 0;
ALTER TABLE monthly_kpis ALTER COLUMN alumnos_clase_prueba_ejecutada SET DEFAULT 0;
ALTER TABLE monthly_kpis ALTER COLUMN alumnos_plan_comprado SET DEFAULT 0;
ALTER TABLE monthly_kpis ALTER COLUMN alumnos_prueba SET DEFAULT 0;
ALTER TABLE monthly_kpis ALTER COLUMN asistencia_promedio SET DEFAULT 0;
ALTER TABLE monthly_kpis ALTER COLUMN churn_rate SET DEFAULT 0;
ALTER TABLE monthly_kpis ALTER COLUMN conversion_rate SET DEFAULT 0;
ALTER TABLE monthly_kpis ALTER COLUMN frecuencia_semanal SET DEFAULT 0;
ALTER TABLE monthly_kpis ALTER COLUMN ingresos_bazar SET DEFAULT 0;
ALTER TABLE monthly_kpis ALTER COLUMN ingresos_total SET DEFAULT 0;
ALTER TABLE monthly_kpis ALTER COLUMN mrr SET DEFAULT 0;
ALTER TABLE monthly_kpis ALTER COLUMN ocupacion_promedio SET DEFAULT 0;
ALTER TABLE movimientos ALTER COLUMN activo SET DEFAULT true;
ALTER TABLE movimientos ALTER COLUMN categoria SET DEFAULT 'fuerza'::character varying;
"""
_DEFAULTS_SERVIDOR_2 = """
ALTER TABLE notificaciones_enviadas ALTER COLUMN estado SET DEFAULT 'enviado'::character varying;
ALTER TABLE pedidos ALTER COLUMN estado SET DEFAULT 'pendiente'::character varying;
ALTER TABLE planes ALTER COLUMN activo SET DEFAULT true;
ALTER TABLE planes ALTER COLUMN duracion_dias SET DEFAULT 30;
ALTER TABLE planes ALTER COLUMN es_comercial SET DEFAULT true;
ALTER TABLE planes ALTER COLUMN es_estudiante SET DEFAULT false;
ALTER TABLE planes ALTER COLUMN es_ilimitado SET DEFAULT false;
ALTER TABLE planes ALTER COLUMN primera_clase_tomada SET DEFAULT false;
ALTER TABLE planes ALTER COLUMN requiere_certificado_estudiante SET DEFAULT false;
ALTER TABLE predictions_churn ALTER COLUMN probabilidad_churn SET DEFAULT 0;
ALTER TABLE predictions_churn ALTER COLUMN riesgo_nivel SET DEFAULT 'BAJO'::character varying;
ALTER TABLE predictions_forecast ALTER COLUMN alumnos_predicho SET DEFAULT 0;
ALTER TABLE predictions_forecast ALTER COLUMN ingresos_predicho SET DEFAULT 0;
ALTER TABLE predictions_forecast ALTER COLUMN intervalo_confianza SET DEFAULT 95;
ALTER TABLE predictions_forecast ALTER COLUMN tasa_crecimiento SET DEFAULT 0;
ALTER TABLE productos ALTER COLUMN activo SET DEFAULT true;
ALTER TABLE productos ALTER COLUMN alerta_stock_enviada SET DEFAULT false;
ALTER TABLE productos ALTER COLUMN dias_anuncio SET DEFAULT 0;
ALTER TABLE productos ALTER COLUMN stock SET DEFAULT 0;
ALTER TABLE reservas ALTER COLUMN asistio SET DEFAULT false;
ALTER TABLE reservas ALTER COLUMN estado SET DEFAULT 'reserved'::character varying;
ALTER TABLE reservas ALTER COLUMN tokens_gastados SET DEFAULT 0;
ALTER TABLE retencion_alumnos ALTER COLUMN estado_plan SET DEFAULT 'activo'::character varying;
ALTER TABLE segmentacion_alumnos ALTER COLUMN arquetipo SET DEFAULT 'ACTIVO_FIEL'::character varying;
ALTER TABLE suscripciones ALTER COLUMN es_compra_emergencia SET DEFAULT false;
ALTER TABLE suscripciones ALTER COLUMN puede_comprar_emergencia SET DEFAULT true;
ALTER TABLE tenants ALTER COLUMN activo SET DEFAULT true;
ALTER TABLE usuarios ALTER COLUMN acepta_correo_reactivacion SET DEFAULT true;
ALTER TABLE usuarios ALTER COLUMN activo SET DEFAULT true;
ALTER TABLE usuarios ALTER COLUMN cambiar_password_al_login SET DEFAULT false;
ALTER TABLE usuarios ALTER COLUMN estado SET DEFAULT 'activo'::character varying;
ALTER TABLE usuarios ALTER COLUMN rol SET DEFAULT 'alumno'::rol_usuario;
ALTER TABLE wod_movimientos ALTER COLUMN fase SET DEFAULT NULL::character varying;
ALTER TABLE wod_movimientos ALTER COLUMN orden SET DEFAULT 1;
ALTER TABLE wods ALTER COLUMN activo SET DEFAULT true;
ALTER TABLE wods ALTER COLUMN estado SET DEFAULT 'draft'::estadowod;
"""
with engine.connect() as conn:
    conn.execute(text(_DEFAULTS_SERVIDOR_1))
    conn.execute(text(_DEFAULTS_SERVIDOR_2))
    conn.commit()
print("[OK] Defaults de servidor alineados con PROD (82 columnas)")


# ── Alembic: alinear el stamp con el esquema recién construido ──────────────
# `create_all()` construye el esquema desde los MODELOS (incluye las migraciones
# ya fusionadas) pero NO toca `alembic_version`: TEST quedaba con el esquema al día
# y el número viejo. Desfase real detectado el 2026-09-26: TEST con esquema de la
# 036 pero `alembic_version = 035_precio_snapshot_solicitudes` (mientras PROD ya
# estaba en 036), lo que hacía que un `alembic upgrade head` contra TEST intentara
# re-aplicar la 036 sobre un esquema que ya la tenía.
# Con este stamp programático la versión de TEST siempre refleja lo que
# `create_all()` acaba de crear. Se hace acá (fin del bloque de DDL) y no al final
# del script, para que quede claro que es parte de la construcción del esquema.
try:
    from alembic import command as _alembic_command
    from alembic.config import Config as _AlembicConfig

    _backend_dir = os.path.dirname(os.path.abspath(__file__))
    _alembic_cfg = _AlembicConfig(os.path.join(_backend_dir, "alembic.ini"))
    # script_location absoluto: no dependemos del cwd desde el que se ejecute el seed.
    _alembic_cfg.set_main_option("script_location", os.path.join(_backend_dir, "alembic"))
    # env.py toma la URL de settings.DIRECT_URL (TEST, forzado arriba).
    _alembic_command.stamp(_alembic_cfg, "head")
    print("[OK] alembic stamp head (la versión de TEST ahora coincide con los modelos)")
except Exception as _e:  # noqa: BLE001
    # No se aborta el seed por esto (romperíamos toda la suite), pero se avisa
    # fuerte: si esto falla, TEST queda con el desfase de versión.
    print(f"[WARN] no se pudo hacer 'alembic stamp head' en TEST: "
          f"{type(_e).__name__}: {_e}")
    print("[WARN] TEST puede quedar con alembic_version desfasado respecto del esquema")

db = DB()
try:
    # ── 0. CUENTAS DEL INSTITUTO: se capturan ANTES de la limpieza ───────────────
    # El DELETE de abajo borra todos los usuarios y todos los tenants (y el tenant se
    # lleva sus usuarios por CASCADE): sin esta captura, las 3 cuentas permanentes del
    # instituto desaparecerían de TEST. Se reinsertan al final, con sus mismos ids,
    # correos y password_hash, para que sigan sirviendo de demo.
    _instituto_previas = _instituto.capturar(db)
    if _instituto_previas:
        print(f"\n=== CUENTAS DEL INSTITUTO: {len(_instituto_previas)} se conservan "
              f"(se reinsertan al final)")
        for _f in _instituto_previas:
            print(f"   - {_f.get('correo')} (id={_f.get('id')})")
    else:
        print("\n=== CUENTAS DEL INSTITUTO: no hay ninguna en TEST (nada que conservar)")

    # ── 1. LIMPIAR TODO ───────────────────────────────────
    print("\n=== LIMPIANDO datos anteriores...")
    # Orden inverso de FK
    db.execute(text("DELETE FROM solicitudes_planes"))
    db.execute(text("DELETE FROM notificaciones_enviadas"))
    db.execute(text("DELETE FROM notificaciones"))
    db.execute(text("DELETE FROM reservas"))
    db.execute(text("DELETE FROM wod_movimientos"))
    db.execute(text("DELETE FROM historial_rm"))
    db.execute(text("DELETE FROM wods"))
    db.execute(text("DELETE FROM clases"))
    db.execute(text("DELETE FROM horarios"))
    db.execute(text("DELETE FROM suscripciones"))
    db.execute(text("DELETE FROM planes"))
    db.execute(text("DELETE FROM movimientos"))
    db.execute(text("DELETE FROM usuarios"))
    db.execute(text("DELETE FROM disciplinas"))
    db.execute(text("DELETE FROM tenants"))
    db.flush()
    print("   LIMPIEZA COMPLETA.")

    # ── 2. FECHAS DINÁMICAS ───────────────────────────────
    ahora = datetime.now(timezone.utc)
    hoy = date.today()
    print(f"\n   Fecha actual: {hoy}")

    # Password REAL de los usuarios de prueba (mismo mecanismo que el registro
    # real de coaches/alumnos en usuarios.py -> get_password_hash / bcrypt).
    _HASH = importlib.import_module("app.core.security").get_password_hash("Test1234!")
    print("   Password hash bcrypt generado para usuarios seed ('Test1234!')")

    # ── 3. TENANT ─────────────────────────────────────────
    db.add(Tenant(id=1, nombre="Box Test", subdomain="test-box",
                  public_id=str(uuid.uuid4())))
    db.flush()
    print("   Tenant 1")

    # ── 4. USUARIOS ───────────────────────────────────────
    db.add(Usuario(id=999, tenant_id=1, rut="99.999.999-9",
                   nombre="Alumno Test",
                   correo="at@t.com", password_hash=_HASH, rol="alumno",
                   peso_kg=70, genero="masculino", activo=True))
    db.flush()
    print("   Alumno 999")

    db.add(Usuario(id=1000, tenant_id=1, rut="11.111.111-1",
                   nombre="Coach Test",
                   correo="ct@t.com", password_hash=_HASH, rol="coach", activo=True))
    db.flush()
    print("   Coach 1000")

    db.add(Usuario(id=1001, tenant_id=1, rut="11.111.111-2",
                   nombre="Admin Test",
                   correo="admin@test.com", password_hash=_HASH, rol="administrador", activo=True))
    db.flush()
    print("   Admin 1001")

    db.add(Usuario(id=1010, tenant_id=1, rut="11.111.111-3",
                   nombre="Alumno Admin Test",
                   correo="alumno_admin@test.com", password_hash=_HASH, rol="alumno",
                   peso_kg=75, genero="masculino", activo=True))
    db.flush()
    print("   Alumno Admin 1010")

    # Alumno DEDICADO a los tests de dinero (test_p0_4_dinero.py): aprobar una
    # solicitud crea una suscripción ACTIVA, y si se usara el 999 quedaría con 2
    # activas → GET /planes/membresia-activa y POST /reservas eligen la suscripción
    # por "más créditos y vence más tarde", así que al descontar un crédito la
    # lectura cambia de fila y el saldo parece no bajar (rompía test_07 de
    # test_panel_alumno: "Crédito no se descontó: 50 -> 50").
    # Mismo criterio que el 1010 de los tests de admin (LOG_AISLAMIENTO_TESTS.md).
    db.add(Usuario(id=1012, tenant_id=1, rut="11.111.111-4",
                   nombre="Alumno Dinero Test",
                   correo="alumno_dinero@test.com", password_hash=_HASH, rol="alumno",
                   peso_kg=80, genero="masculino", activo=True))
    db.flush()
    print("   Alumno Dinero 1012")

    # ── 5. MOVIMIENTOS (con categorías) ───────────────────
    mov_data = [
        ("Clean", "fuerza"), ("Snatch", "fuerza"),
        ("Deadlift", "fuerza"), ("Back Squat", "fuerza"),
        ("Pull-ups", "gimnastico"), ("Burpees", "metabolico"),
        ("Box Jumps", "metabolico"), ("Wall Balls", "metabolico"),
        ("Row", "cardio"), ("Assault Bike", "cardio"),
        ("Ski Erg", "cardio"),
    ]
    mov_ids = {}
    for nombre, cat in mov_data:
        m = Movimiento(tenant_id=1, nombre=nombre, activo=True, categoria=cat)
        db.add(m)
        db.flush()
        mov_ids[nombre] = m.id
    print(f"   {len(mov_data)} movimientos con categorias")

    # ── 6. PLAN ───────────────────────────────────────────
    db.add(Plan(id=1, tenant_id=1, nombre="Plan Test",
                precio_clp=0, creditos=50,
                duracion_dias=30, activo=True, genero="unisex"))
    db.flush()
    print("   Plan 1")

    # ── 7. SUSCRIPCIÓN (una sola, siempre) ────────────────
    # Asegurar que solo exista UNA suscripción activa
    db.execute(text("DELETE FROM suscripciones WHERE usuario_id = 999"))
    db.flush()
    db.add(Suscripcion(tenant_id=1, usuario_id=999, plan_id=1,
                       fecha_inicio=ahora - timedelta(days=10),
                       fecha_expiracion=ahora + timedelta(days=20),
                       creditos_disponibles=50, estado='activo'))
    db.flush()
    count = db.execute(text(
        "SELECT COUNT(*) FROM suscripciones WHERE usuario_id = 999 AND estado = 'activo'")).scalar()
    assert count == 1, f"Esperaba exactamente 1 suscripcion activa, hay {count}"
    print("   Suscripcion activa (50 creditos) [OK: exactamente 1]")

    # ── 8. DISCIPLINAS ─────────────────────────────────────
    # Nombres alineados con PRODUCCION (ver scripts/sync_test_from_prod.py):
    # sin tildes y en minusculas donde corresponde (`crossfit`). No se renombra
    # nada en la base: los comparadores de UI/backend normalizan al comparar.
    disc_data = [
        (1, "crossfit"), (2, "Open Box"), (3,
                                            "Musculacion"), (4, "Levantamiento Olimpico"),
    ]
    # Gap se crea como ACTIVA (sin horarios asignados todavía; se mostrará
    # con el badge "sin horarios" en lugar de tratarla como inactiva)
    # ── Migración 066: Open Box y Musculacion son de ACCESO LIBRE ───────────
    # No tienen cupo (sala libre: el alumno entra y entrena). El seed tiene que
    # nacer con `es_open_box=True` para que sus horarios/clases se generen sin
    # tope; si nacieran con cupo, `run_tests.bat` volvería a inventar el
    # placeholder que la decisión de negocio eliminó.
    open_box = {2, 3}                     # Open Box, Musculacion
    db.add(Disciplina(id=5, tenant_id=1, nombre="Gap", activo=True))
    for d_id, d_nombre in disc_data:
        db.add(Disciplina(id=d_id, tenant_id=1, nombre=d_nombre, activo=True,
                          es_open_box=(d_id in open_box)))
    db.flush()
    print(f"   {len(disc_data)} disciplinas activas + Gap (activa)")

    # ── 8b. COACH-DISCIPLINA (coach 1000 asignado a crossfit disc 1) ──
    CoachDisciplina = importlib.import_module(
        "app.models.coach_disciplina").CoachDisciplina
    db.add(CoachDisciplina(tenant_id=1, coach_id=1000, disciplina_id=1, activo=True))
    db.flush()
    print("   Coach 1000 asignado a crossfit (disc 1)")
    db.flush()

    # ── 9. HORARIO BASE (UNO por disciplina activa) ──────
    # Regla de negocio: el seed genera 1 horario por disciplina.
    # En produccion real, un box puede tener multiples turnos por disciplina.
    # Eso es una decision de negocio separada, no del seed de test.
    # REGLA DE NEGOCIO CONFIRMADA: los domingos NO hay clases (dia de descanso).
    # El horario base se asocia al primer dia con clases (hoy si no es domingo,
    # si no, manana que siempre es lunes).
    dia_horario = hoy.weekday()
    if hoy.weekday() == 6:  # hoy es domingo -> no hay clases hoy
        dia_horario = (hoy + timedelta(days=1)).weekday()
    horario_id_map = {}
    # Migración 066: Open Box (disc 2) y Musculacion (disc 3) van SIN CUPO
    # (`None`): son salas de acceso libre. Generar sus clases con un número
    # volvería a inflar el denominador del KPI de ocupación.
    horario_data = [
        # (id, disciplina_id, hora_inicio, hora_fin, cupo, dia_semana)
        (1, 1, time(10, 0), time(11, 0), 20, dia_horario),  # crossfit
        (2, 2, time(10, 0), time(11, 0), None, dia_horario),  # Open Box
        (3, 3, time(10, 0), time(11, 0), None, dia_horario),  # Musculacion
        (4, 4, time(10, 0), time(11, 0), 12, dia_horario),  # Levantamiento Olimpico
    ]
    for h_id, disc_id, h_ini, h_fin, cupo, dia in horario_data:
        db.add(Horario(id=h_id, tenant_id=1, disciplina_id=disc_id,
                       dia_semana=dia, hora_inicio=h_ini, hora_fin=h_fin,
                       cupo_maximo=cupo, activo=True))
        horario_id_map[disc_id] = h_id
    db.flush()
    print(f"   {len(horario_data)} horario(s) base (1 por disciplina)")

    # ── 10. CLASES (hoy + mañana para tests de reserva futura) ─
    class_counter = 1
    # Saltar domingos: la operación está cerrada los domingos (test_c16 lo verifica).
    # Si "mañana" es domingo, usar el lunes siguiente para la clase futura.
    manana = hoy + timedelta(days=1)
    if manana.weekday() == 6:  # Sunday
        manana = manana + timedelta(days=1)
    # REGLA DE NEGOCIO: domingo es dia sin clases (test_c16 lo verifica).
    # - "hoy": si es domingo, simplemente NO se generan clases para hoy (sin desplazar).
    # - "manana": conserva su logica ya existente de saltar si cae domingo.
    fechas_clases = []
    if hoy.weekday() != 6:
        fechas_clases.append(hoy)
    manana = hoy + timedelta(days=1)
    if manana.weekday() == 6:
        manana = manana + timedelta(days=1)
    fechas_clases.append(manana)

    for fecha_clase in fechas_clases:
        for disc_id, (h_id, h_ini, h_fin, cupo) in {d[1]: (d[0], d[2], d[3], d[4]) for d in horario_data}.items():
            db.add(Clase(id=class_counter, tenant_id=1, disciplina_id=disc_id,
                         horario_base_id=h_id, fecha=fecha_clase,
                         hora_inicio=h_ini, hora_fin=h_fin,
                         coach_id=1000 if disc_id == 1 else None, cupo_maximo=cupo))
            class_counter += 1
    db.flush()
    total_clases = class_counter - 1
    print(
        f"   {total_clases} clase(s) ({', '.join(str(f) for f in fechas_clases)}, {len(horario_data)} disciplinas c/u)")

    # ── 11. WOD PUBLICADO PARA HOY ────────────────────────
    clean_id = mov_ids.get("Clean", 1)
    wod = Wod(tenant_id=1, fecha=hoy, titulo="WOD Test",
              descripcion="WOD de prueba para tests",
              coach_id=1000, estado=EstadoWod.publicado)
    db.add(wod)
    db.flush()
    wod_mov = WodMovimiento(wod_id=wod.id, movimiento_id=clean_id,
                            orden=1, series=3, repeticiones="10")
    db.add(wod_mov)
    db.flush()
    print("   WOD publicado para hoy")

    # Extra safety: force-clean any suscripcion for user 999 that startup_event might have created
    # and ensure exactly 1 remains
    db.execute(text(
        "DELETE FROM suscripciones WHERE usuario_id = 999 AND creditos_disponibles != 50"))
    db.flush()
    count_final = db.execute(text(
        "SELECT COUNT(*) FROM suscripciones WHERE usuario_id = 999 AND estado = 'activo'")).scalar()
    if count_final != 1:
        db.execute(text("DELETE FROM suscripciones WHERE usuario_id = 999"))
        db.flush()
        db.add(Suscripcion(tenant_id=1, usuario_id=999, plan_id=1,
                           fecha_inicio=ahora - timedelta(days=10),
                           fecha_expiracion=ahora + timedelta(days=20),
                           creditos_disponibles=50, estado='activo'))
        db.flush()
        print("   [SAFETY] Suscripcion recreada forzosamente")

    # ── RESYNC DE SECUENCIAS SERIAL ──────────────────────────────────────────
    # El seed inserta IDs explicitos (tenant 1, users 999/1000/1001/1010,
    # plan 1, disciplinas 1-5...) pero deja las secuencias en 1. Si luego la app
    # inserta una fila autoincremental (ej. crear_usuario crea el plan "Prueba"),
    # choca con UniqueViolation (id=1 ya existe). Resincronizar a MAX(id)+1.
    if _instituto_previas:
        _reinsertadas = _instituto.restaurar(db, _instituto_previas)
        db.flush()
        print(f"   [OK] Cuentas del instituto reinsertadas: {_reinsertadas} de "
              f"{len(_instituto_previas)}")
        faltan = [f.get("correo") for f in _instituto_previas
                  if f.get("correo") not in
                  {r[0] for r in db.execute(text(
                      "SELECT correo FROM usuarios WHERE correo = ANY(:c)"),
                      {"c": list(_instituto.CUENTAS_INSTITUTO)}).fetchall()}]
        if faltan:
            print(f"   [WARN] no se pudieron restaurar: {', '.join(map(str, faltan))}")

    _RESYNC = {
        "tenants": "tenants_id_seq",
        "usuarios": "usuarios_id_seq",
        "movimientos": "movimientos_id_seq",
        "disciplinas": "disciplinas_id_seq",
        "planes": "planes_id_seq",
        "horarios": "horarios_id_seq",
        "suscripciones": "suscripciones_id_seq",
        "clases": "clases_id_seq",
        "reservas": "reservas_id_seq",
        "historial_rm": "historial_rm_id_seq",
        "wods": "wods_id_seq",
        "wod_movimientos": "wod_movimientos_id_seq",
        "coach_disciplinas": "coach_disciplinas_id_seq",
    }
    for _tabla, _seq in _RESYNC.items():
        db.execute(text(f"""
            SELECT setval('{_seq}',
              COALESCE((SELECT MAX(id)+1 FROM {_tabla}), 1), false)
        """))
    db.flush()
    print("   [OK] Secuencias resincronizadas (MAX(id)+1)")

    db.commit()
    count_verify = db.execute(text(
        "SELECT COUNT(*) FROM suscripciones WHERE usuario_id = 999 AND estado = 'activo'")).scalar()
    assert count_verify == 1, f"FATAL: {count_verify} suscripciones activas para alumno 999 despues del commit"
    print(f"\n=== DONE! Test DB ready. Fecha: {hoy} ===")
except Exception as e:
    db.rollback()
    print(f"\nError: {e}")
    raise
finally:
    db.close()
