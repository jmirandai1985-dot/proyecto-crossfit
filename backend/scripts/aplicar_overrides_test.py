"""Overrides desarrollo TEST (endpoint TEST de Neon): activa coach jesus, asigna crossfit, clase de hoy."""
import os
import sys
import importlib
from datetime import date, timedelta
from sqlalchemy import text

if os.environ.get("ENVIRONMENT", "") != "test":
    print("ERROR: solo con ENVIRONMENT=test")
    sys.exit(1)
os.environ["ENVIRONMENT"] = "test"

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND_DIR)
os.chdir(BACKEND_DIR)

_config = importlib.import_module("app.core.config")
settings = _config.settings
if not _config.is_test_db_url(settings.DATABASE_URL):
    print("ERROR: settings.DATABASE_URL no apunta a un endpoint TEST conocido")
    sys.exit(1)
SessionLocal = importlib.import_module("app.db.database").SessionLocal

print("=== APLICANDO OVERRIDES TEST (endpoint TEST de Neon) ===")
db = SessionLocal()
try:
    # T12: se escriben LOS DOS campos. `estado` es la fuente de verdad y `activo` es derivado:
    # el CHECK `ck_usuarios_activo_estado` exige `activo = (estado = 'activo')`, así que el
    # `SET activo=true` a secas que había acá sólo funcionaba si el usuario YA estaba activo
    # (y si no, la base lo rechazaba).
    r = db.execute(text(
        "UPDATE usuarios SET estado='activo', activo=true WHERE id=7"))
    db.commit()
    print(f"[OK] usuarios.estado='activo' + activo=True id=7 (filas: {r.rowcount})")
except Exception as e:
    db.rollback()
    print(f"[ERROR] usuario: {e}")

# Upsert coach_disciplinas para TODAS las disciplinas del coach 7
# id 1 = `crossfit` (nombre real de PRODUCCION); id 6 = clase intensiva del sabado
# (el override de abajo la renombra a 'Crossfit Extendido' solo en TEST).
for disc_id in (1, 6):  # crossfit + Clase Intensiva Sabado
    try:
        ex = db.execute(text(
            "SELECT id FROM coach_disciplinas WHERE tenant_id=1 AND coach_id=7 AND disciplina_id=:d"
        ), {"d": disc_id}).first()
        if ex:
            db.execute(
                text("UPDATE coach_disciplinas SET activo=true WHERE id=:i"), {"i": ex[0]})
            print(f"[OK] coach_disciplinas reactivada id={ex[0]} (7->{disc_id})")
        else:
            db.execute(text(
                "INSERT INTO coach_disciplinas (tenant_id,coach_id,disciplina_id,activo) VALUES (1,7,:d,true)"
            ), {"d": disc_id})
            print(f"[OK] coach_disciplinas creada (7->{disc_id})")
        db.commit()
    except Exception as e:
        db.rollback()
        print(f"[ERROR] coach_disciplinas disc {disc_id}: {e}")

# ── Overrides 2026-09-07 (se pierden al correr sync_test_from_prod desde PROD) ──

# a) Disciplina 6 -> 'Crossfit Extendido' (PROD todavia la trae como 'Clase Intensiva Sabado';
#    es un override de TEST, no se renombra nada en la base de produccion)
try:
    row = db.execute(text(
        "SELECT nombre FROM disciplinas WHERE tenant_id=1 AND id=6"
    )).first()
    if row and (row[0] or "").strip() == "Crossfit Extendido":
        print("[OK] disciplinas id=6 ya es 'Crossfit Extendido' (sin update)")
    else:
        r = db.execute(text(
            "UPDATE disciplinas SET nombre='Crossfit Extendido', activo=true "
            "WHERE tenant_id=1 AND id=6"
        ))
        db.commit()
        print(f"[OK] disciplinas id=6 -> 'Crossfit Extendido' (filas: {r.rowcount})")
except Exception as e:
    db.rollback()
    print(f"[ERROR] disciplinas id=6: {e}")

# b) Horario id=205 (sabado 10:00-12:00) -> cupo_maximo=20 (PROD trae 16)
try:
    r = db.execute(text(
        "UPDATE horarios SET cupo_maximo=20 WHERE tenant_id=1 AND id=205"
    ))
    db.commit()
    print(f"[OK] horarios id=205 cupo_maximo=20 (filas: {r.rowcount})")
except Exception as e:
    db.rollback()
    print(f"[ERROR] horarios id=205: {e}")

# c) coach_disciplinas coach 10 (sebastiana medina) -> disciplina 6 activo
try:
    ex = db.execute(text(
        "SELECT id FROM coach_disciplinas WHERE tenant_id=1 AND coach_id=10 AND disciplina_id=6"
    )).first()
    if ex:
        db.execute(
            text("UPDATE coach_disciplinas SET activo=true WHERE id=:i"), {"i": ex[0]})
        db.commit()
        print(f"[OK] coach_disciplinas reactivada id={ex[0]} (10->6)")
    else:
        db.execute(text(
            "INSERT INTO coach_disciplinas (tenant_id,coach_id,disciplina_id,activo) VALUES (1,10,6,true)"
        ))
        db.commit()
        print("[OK] coach_disciplinas creada (10->6)")
except Exception as e:
    db.rollback()
    print(f"[ERROR] coach_disciplinas (10->6): {e}")

try:
    # Auto-generar clases [hoy, hoy+28] (misma funcion que GET /clases, 4 semanas)
    from app.services.generar_clases import DIAS_ANTICIPACION, generar_clases_para_rango
    hoy = date.today()
    resultado = generar_clases_para_rango(db, 1, hoy, hoy + timedelta(days=DIAS_ANTICIPACION))
    print(f"[OK] clases auto-generadas: {resultado.get('creadas', 0)} creadas")
    # Buscar clase crossfit hoy mas cercana a 19:00 y asignar coach 7
    f = db.execute(text("""
        SELECT id, hora_inicio FROM clases
        WHERE tenant_id=1 AND disciplina_id=1 AND fecha=:f
        ORDER BY ABS(EXTRACT(HOUR FROM hora_inicio)-19) ASC, hora_inicio ASC LIMIT 1
    """), {"f": hoy}).first()
    if f:
        db.execute(
            text("UPDATE clases SET coach_id=7 WHERE id=:i"), {"i": f[0]})
        db.commit()
        print(f"[OK] clase id={f[0]} hora={f[1]} -> coach_id=7")
    else:
        print("[WARN] sin clase crossfit hoy tras generacion")
except Exception as e:
    db.rollback()
    print(f"[ERROR] clase: {e}")
finally:
    db.close()
print("=== OVERRIDES APLICADOS ===")
