"""Tests del mantenimiento PROD 2× al mes: casos OK y de falla con psql/SMTP mockeados.

Sin Neon, sin red, sin credenciales y sin mandar ningún correo. Verifican lo que importa del
job: que sin `MAINT_DB_URL` no se toque la base, que se rechacen el pooler y cualquier rol
que no sea `maint_rw`, que `ENVIRONMENT` tenga que ser `production`, que un `MAX_CAMBIOS` (o un
`MAX_VENCIDOS_PCT`/`MAX_HUERFANAS`) inválido no pueda llegar al SQL, que la transacción termine en
`ROLLBACK` en DRY-RUN y en `COMMIT` (con las guardas de volumen adentro) en REAL, que las guardas
no aborten en DRY-RUN pero sí informen con la lista COMPLETA y con cada regla y su tope, que un
fallo de escritura no se cuente como éxito, que la
verificación posterior sea obligatoria, que la integridad ponga el run rojo **sin** abortar
la escritura, y que ni el log ni el mail puedan filtrar la password del rol.

Y la regla del correo (**correo = algo que revisar**): un run verde —incluido "APLICADO n
cambios" y verificado en 0— NO manda nada (sólo log), mientras que cualquier falla (config,
lectura, escritura, verificación, guarda de volumen, integridad) o el free tier de Neon
pasado del umbral SÍ mandan alerta, con el asunto arrancando en `[ALERTA] Mantenimiento PROD:`.

Los ajustes del 2026-09-27 agregan: A.5(a)/(b) deciden por `disciplinas.requiere_coach` (y siguen
siendo complementarios: `EXISTS` vs `NOT EXISTS` sobre el mismo subquery — el 25/25 de PROD era el
tope de la lista, no un solapamiento), el conteo de cada lista es el **total real**
(`count(*) OVER ()`, calculado antes del `LIMIT`) y el correo lo dice cuando muestra menos filas,
`A5_NOTA_HASTA` agrega la nota de contexto junto a A.5(a) sin silenciar la alerta (y una fecha
inválida es exit 2), el log nombra la detección que puso el run rojo (código + título + conteo) y
el motivo del exit 4/9 cambia según el modo: en DRY-RUN no se aplicó nada.

Se corre con:
    py -3.12 -m pytest tests/test_mantenimiento_cloud.py -q --noconftest
"""
import os
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

import re  # noqa: E402
import subprocess  # noqa: E402
from datetime import date, timedelta  # noqa: E402

import ast  # noqa: E402 (guardia de la config: los `os.getenv` viven en un solo lugar)
import pytest  # noqa: E402

from maintenance import mantenimiento_cloud as men  # noqa: E402
from shared import estados  # noqa: E402  (la lista compartida: predicado de "cancelada")

CLAVE_FALSA = "SECRETO_FAKE_no_real"
URL = ("postgresql://maint_rw:" + CLAVE_FALSA
       + "@ep-prod-1234.us-east-2.aws.neon.tech/neondb?sslmode=require")
GMAIL_USER = "urban.training.box.2026@gmail.com"
APP_FAKE = "app-fake-no-real"          # App Password de mentira (nunca sale a la red)
ALEMBIC = "035_precio_snapshot_solicitudes"


# ── Doble de `correr()`: psql nunca se ejecuta de verdad ──────────────────────
def _filas(*filas) -> str:
    return "".join("|".join(str(c) for c in fila) + "\n" for fila in filas)


# Marcador de las listas que llevan el total delante: NO es una lista de claves, es el SQL. Si la
# consulta va con `count(*) OVER ()` (`men.sql_con_total()`: las detecciones A y las listas que
# declaran `"total": True`), el doble devuelve el total delante de cada fila — así prueba que el
# código PIDE la ventana, en vez de que el test la dé por supuesta. La clave `<clave>_total` de
# `_ctx` simula el caso que importa: 63 filas reales y 25 en la lista.
VENTANA_TOTAL = "count(*) OVER ()::text"


def _filas_lista(filas, total=None) -> str:
    """Salida de una lista de detección: 1ª columna = `count(*) OVER ()` (el TOTAL real).

    Por default el total es el número de filas, así los tests anteriores siguen midiendo lo mismo.
    `total=` (clave `<clave>_total` en `_ctx`) simula el caso que importa: la consulta real tiene
    63 filas y el `LIMIT` sólo trae 25 ⇒ el conteo reportado tiene que ser 63, no 25.
    """
    filas = list(filas or [])
    if not filas:
        return ""
    t = str(len(filas) if total is None else total)
    return _filas(*[[t] + list(f) for f in filas])


def _n_filas(n: int, estado: str = "activo") -> list:
    return [[str(1000 + i), f"Alumno {i}", "Plan Mensual", "2026-09-01", estado]
            for i in range(n)]


def _notif_inapp(n: int) -> list:
    """Filas de la bandeja in-app (paso 11): id, alumno_id, tipo, leida, creada."""
    return [[str(500 + i), "7", "recordatorio_clase", "false", "2025-01-01 10:00"]
            for i in range(n)]


def script_out(vencidos=0, susc=0, solic=0, users=0) -> str:
    """Salida realista de la transacción: los tags de comando + el resumen `paso|n`.

    psql imprime los tags (`BEGIN`, `SET`, `CREATE TABLE`, `INSERT 0 n`, `DO`, `ROLLBACK`…)
    aunque se use `-tA`, así que el fake los incluye a propósito: si el parser dependiera de
    que no estuvieran, estos tests fallarían.
    """
    return ("BEGIN\nSET\nCREATE TABLE\nINSERT 0 1\nINSERT 0 0\nINSERT 0 0\nINSERT 0 0\nDO\n"
            f"vencidos|{vencidos}\nhuerfanas_suscripciones|{susc}\n"
            f"huerfanas_solicitudes|{solic}\nhuerfanas_usuarios|{users}\nROLLBACK\n")


def script_out_cierre(cierre: int = 0, aforo: int = 0) -> str:
    """Salida de la transacción de consistencia (pasos 8-9): tags + resumen `paso|n`."""
    return ("BEGIN\nSET\nCREATE TABLE\nINSERT 0 1\nINSERT 0 0\nDO\n"
            f"cierre_asistencia|{cierre}\naforo_resync|{aforo}\nROLLBACK\n")


def script_out_purga(tokens: int = 0, notif: int = 0) -> str:
    """Salida de la transacción de purga (paso 10)."""
    return ("BEGIN\nSET\nCREATE TABLE\nINSERT 0 0\nINSERT 0 0\nDO\n"
            f"tokens_reset|{tokens}\nnotificaciones|{notif}\nROLLBACK\n")


def script_out_retencion(inapp: int = 0) -> str:
    """Salida de la transacción de retención in-app (paso 11)."""
    return ("BEGIN\nSET\nCREATE TABLE\nINSERT 0 0\nDO\n"
            f"notificaciones_inapp|{inapp}\nROLLBACK\n")


def _ctx(**kw) -> dict:
    """Estado de la base simulada. `despues='vacio'` simula que en REAL se aplicó de verdad.

    Las claves de la Fase 7 salen todas vacías/0: una corrida sana (nada que cerrar, nada que
    purgar, ninguna detección, MRR/churn con base de sobra) es el punto de partida de los tests
    viejos, que así siguen probando lo mismo que probaban.
    """
    ctx = {"vencidos": [], "susc_pendientes": [], "solicitudes": [], "usuarios_pendientes": [],
           "dup_rut": [], "dup_correo": [], "sin_usuario": "0", "sin_plan": "0",
           "fechas_malas": "0", "tamano_mb": 100, "script_out": script_out(),
           "script_out_cierre": script_out_cierre(), "script_out_purga": script_out_purga(),
           "script_rc": 0, "script_err": "", "despues": "igual",
           # ── Fase 7: detecciones (A), consistencia (C) y reporte (E) ──
           "a1a": "0", "a1b": [], "a1c": "0", "a2a": [], "a2b": [], "a2c": [],
           "a3_creditos": [], "a3_creditos_total": None, "a4a": "0", "a4b": [],
           "a5a": [], "a5b": [], "a5c": [], "a6": [], "a6_total": None,
           "cierre_pendientes": [], "aforo_resync": [], "tokens_reset": [], "notificaciones": [],
           # Paso 11: por default el rol NO tiene el GRANT (`f`) ⇒ el run es el de siempre, con
           # 3 transacciones. Los tests del paso 11 lo ponen en `"t"` a propósito.
           "inapp_permiso": "f", "notificaciones_inapp": [],
           "script_out_retencion": script_out_retencion(),
           # A.7: la ventana de 24 h sale en 0 (nada registrado) ⇒ chequeo verde e informativo.
           # Las 4 cifras van en el orden del SQL: total, enviadas, fallidas, desconocidas.
           "notif_fallidas": ("0", "0", "0", "0"), "notif_fallidas_lista": [],
           "mrr": "60000", "mrr_ant": "50000", "vigentes": "60", "bajas": "2",
           "ret_base": "40", "ret_siguen": "36",
           "cierre_rc": 0, "cierre_err": "", "purga_rc": 0, "purga_err": "",
           "retencion_rc": 0, "retencion_err": ""}
    ctx.update(kw)
    return ctx


def _respuesta(sql: str, ctx: dict, vistas: dict) -> str:
    """Respuesta de cada SELECT. Si aparece una consulta no contemplada, el test falla: así
    una consulta nueva nunca se cuela sin comportamiento definido.

    El orden de los `if` ES significativo: los marcadores de la Fase 7 van primero porque son
    más específicos (varias detecciones comparten fragmentos con las listas de otras fases).
    """
    # ── A.7: ventana de 24 h de `notificaciones_enviadas` (dos consultas, marcadores propios) ──
    # Van PRIMERO: las dos contienen `FROM notificaciones_enviadas`, que más abajo es la lista de
    # la purga (paso 10). Sin este orden A.7 se contestaría con la lista equivocada y el chequeo
    # pasaría siempre con 0 registradas (que es justo lo que el test tiene que poder distinguir).
    if "FILTER (WHERE real AND estado = 'fallido')" in sql:
        return "|".join(str(v) for v in ctx["notif_fallidas"]) + "\n"
    if "ORDER BY n.fecha_envio DESC" in sql:
        return _filas(*ctx["notif_fallidas_lista"])

    # ── Paso 11: la sonda de permisos del rol (devuelve `t`/`f`, como `psql -tA`) ──
    if "has_table_privilege(current_user, 'public.notificaciones'" in sql:
        return ctx["inapp_permiso"] + "\n"

    # ── A.3: se compara en Python, así que devuelve las columnas crudas, con el total delante
    # (`descuadre_creditos()` la lee con `sql_con_total`) ──
    if "s.creditos_totales - s.creditos_disponibles" in sql:
        return _filas_lista(ctx["a3_creditos"], ctx.get("a3_creditos_total"))

    # ── Detecciones escalares (A.1a, A.1c demo, A.4a) ──
    if "activo <> (estado = 'activo')" in sql:
        return ctx["a1a"] + "\n"
    if "ESCAPE" in sql:                       # A.1(c): allowlist PROD_PERMITIDOS
        return ctx["a1c"] + "\n"
    if "r.asistencia_marcada_at IS NULL AND EXISTS" in sql:
        return ctx["a4a"] + "\n"

    # ── Reporte E (MRR, retención/churn, bajas): cada consulta lleva su alias ──
    for alias, clave in (("AS mrr_hoy", "mrr"), ("AS mrr_mes_anterior", "mrr_ant"),
                         ("AS alumnos_vigentes", "vigentes"), ("AS bajas_mes", "bajas"),
                         ("AS retencion_base", "ret_base"),
                         ("AS retencion_siguen", "ret_siguen")):
        if alias in sql:
            return ctx[clave] + "\n"

    # ── Listas nuevas (detecciones A y fases 8-10): la 2ª lectura es la verificación ──
    for marcador, clave in (
            ("c.fecha DESC, c.id LIMIT 25", "a2a"),
            ("AS reservas_vivas", "aforo_resync"),
            ("GROUP BY alumno_id, clase_id", "a2b"),
            ("asistentes_confirmados > cupo_maximo", "a2c"),
            ("WHERE estado NOT IN (", "a1b"),
            ("asistio = true AND asistencia_marcada_at IS NULL", "a4b"),
            ("AND NOT EXISTS (SELECT 1 FROM coach_disciplinas", "a5a"),
            ("AND EXISTS (SELECT 1 FROM coach_disciplinas", "a5b"),
            ("FROM clases c JOIN usuarios u ON u.id = c.coach_id", "a5c"),
            ("estado ILIKE '%cancel%'", "a6"),
            ("JOIN clases c ON c.id = r.clase_id", "cierre_pendientes"),
            ("FROM password_reset_tokens", "tokens_reset"),
            ("FROM notificaciones_enviadas", "notificaciones"),
            # OJO: `FROM notificaciones ` (con espacio) es la bandeja in-app del paso 11; la de
            # arriba es `notificaciones_enviadas` (`_` en vez de espacio), así que no se pisan.
            ("FROM notificaciones ", "notificaciones_inapp"),
            ("(s.fecha_expiracion AT TIME ZONE 'America/Santiago')::date < current_date", "vencidos"),
            ("s.estado = 'pendiente'", "susc_pendientes"),
            ("FROM solicitudes_planes", "solicitudes"),
            ("u.estado = 'pendiente_activacion'", "usuarios_pendientes")):
        if marcador in sql:
            vistas[clave] = vistas.get(clave, 0) + 1
            if vistas[clave] > 1 and ctx["despues"] == "vacio":
                return ""                       # verificación posterior: la lista quedó vacía
            if VENTANA_TOTAL in sql:             # la lista pide el total real (`sql_con_total`)
                return _filas_lista(ctx[clave], ctx.get(f"{clave}_total"))
            return _filas(*ctx[clave])

    if "WHERE u.id IS NULL" in sql:
        return ctx["sin_usuario"] + "\n"
    if "WHERE p.id IS NULL" in sql:
        return ctx["sin_plan"] + "\n"
    if "fecha_expiracion < fecha_inicio" in sql:
        return ctx["fechas_malas"] + "\n"
    if "HAVING count(*) > 1" in sql:
        # los duplicados de la integridad también van con la ventana (tope `LIMITE_DUP`)
        clave = "dup_rut" if "rut" in sql else "dup_correo"
        return _filas_lista(ctx[clave], ctx.get(f"{clave}_total"))
    if "FROM alembic_version" in sql:
        return ALEMBIC + "\n"
    if "pg_database_size" in sql:
        return str(int(ctx["tamano_mb"] * 1024 * 1024)) + "\n"
    if "pg_stat_user_tables" in sql:
        return _filas(("usuarios", "120"), ("asistencias", "900"))
    if "rol = 'alumno' AND estado = 'activo'" in sql:
        return "87\n"
    if "rol = 'alumno' AND created_at" in sql:
        return "3\n"
    if "rol = 'alumno'" in sql:
        return "150\n"
    if "estado = 'vencido' AND updated_at" in sql:
        return "9\n"
    if "suscripciones WHERE estado = 'activo'" in sql:
        return "60\n"
    if "tipo = 'ingreso'" in sql:
        return "120000\n" if "fecha <" in sql else "150000\n"
    if "SELECT count(*)::text FROM usuarios" in sql:      # sonda de conexión (va al final)
        return "150\n"
    raise AssertionError(f"consulta no contemplada en el doble de psql: {sql[:100]}")


def _psql_falso(monkeypatch, ctx: dict) -> dict:
    """Mockea TODO lo que sale del proceso: `psql` (las 4 transacciones y las lecturas).

    La transacción se reconoce por el nombre de su tabla temporal (`_maint_cambios`,
    `_maint_cierre`, `_maint_purga`, `_maint_retencion`), así que cada fase puede tener su propio
    resumen y su propio error sin tocar las otras. La 4ª (paso 11) sólo existe si el test pone
    `inapp_permiso="t"`.
    """
    rastro = {"scripts": [], "sql": [], "vistas": {}}
    fases = {"_maint_cambios": ("script_out", "script_rc", "script_err"),
             "_maint_cierre": ("script_out_cierre", "cierre_rc", "cierre_err"),
             "_maint_purga": ("script_out_purga", "purga_rc", "purga_err"),
             "_maint_retencion": ("script_out_retencion", "retencion_rc", "retencion_err")}

    def fake(cmd):
        assert cmd[0] == "psql", f"solo debería correr psql: {cmd[0]}"
        if "-f" in cmd:                                   # una transacción de escritura
            script = Path(cmd[cmd.index("-f") + 1]).read_text(encoding="utf-8")
            rastro["scripts"].append(script)
            k_out, k_rc, k_err = next(v for k, v in fases.items() if k in script)
            rc, err = ctx[k_rc], ctx[k_err]
            return subprocess.CompletedProcess(cmd, rc, "" if rc else ctx[k_out], err)
        sql = cmd[cmd.index("-c") + 1]
        rastro["sql"].append(sql)
        return subprocess.CompletedProcess(cmd, 0, _respuesta(sql, ctx, rastro["vistas"]), "")

    monkeypatch.setattr(men, "correr", fake)
    return rastro


# ── Fixtures ─────────────────────────────────────────────────────────────────
@pytest.fixture(autouse=True)
def entorno(monkeypatch):
    """Entorno válido mínimo (todo por env: el módulo no lee ningún `.env`)."""
    for k, v in (("MAINT_DB_URL", URL),
                 ("ENVIRONMENT", "production"),
                 ("GMAIL_SMTP_USER", GMAIL_USER),
                 ("GMAIL_SMTP_APP_PASSWORD", APP_FAKE),
                 ("ALERT_EMAIL", "alertas@example.com"),
                 ("DRY_RUN", "1")):
        monkeypatch.setenv(k, v)
    for k in ("MAX_CAMBIOS", "MAX_VENCIDOS_PCT", "MAX_HUERFANAS",
              "DIAS_PENDIENTE", "NEON_LIMITE_MB", "NEON_UMBRAL_PCT",
              # Fase 7: topes, retenciones, allowlist y los límites de Neon (env group
              # `neon-api`). Se borran TODOS para que ningún test dependa de la máquina.
              "MAX_CIERRE", "MAX_PURGA", "DIAS_CIERRE_RESERVAS", "DIAS_PURGA_TOKENS",
              "DIAS_PURGA_NOTIF", "CREDITOS_DESCUADRE_TOLERANCIA", "PROD_PERMITIDOS",
              # Paso 11 (retención in-app): tope y retención propios.
              "MAX_PURGA_INAPP", "DIAS_PURGA_INAPP",
              # A.7: umbral de notificaciones fallidas (sin variable ⇒ 10%).
              "NOTIF_FALLIDAS_PCT",
              "TENANT_ID", "MIN_BASE_RETENCION", "NEON_CU_HORAS_LIMITE", "NEON_CU_UMBRAL_PCT",
              "NEON_RAMAS_LIMITE", "NEON_API_BASE", "NEON_API_KEY", "NEON_PROJECT_ID",
              # La nota de contexto de A.5(a): sin variable no hay nota (y los tests que la
              # quieren la setean ellos).
              "A5_NOTA_HASTA"):
        monkeypatch.delenv(k, raising=False)
    yield


@pytest.fixture
def mails(monkeypatch):
    """Captura los reportes en vez de mandarlos por Gmail SMTP.

    Acepta el `logger=` opcional de `enviar_email()` (el mantenimiento le pasa su `log()` para
    que los avisos del correo salgan `[maint]`): el doble lo ignora y sólo guarda el reporte.
    """
    capturados = []
    monkeypatch.setattr(men, "enviar_email",
                        lambda asunto, html, *a, **kw: capturados.append((asunto, html)) or True)
    return capturados


def _texto(mail) -> str:
    return mail[0] + "\n" + mail[1]


# ── Config: nada se toca si la config no está completa y correcta ─────────────
def test_a_sin_maint_db_url_exit_2_sin_tocar_la_base(monkeypatch, mails):
    monkeypatch.delenv("MAINT_DB_URL", raising=False)
    rastro = _psql_falso(monkeypatch, _ctx())

    assert men.main() == men.EXIT_CONFIG
    assert rastro["sql"] == [] and rastro["scripts"] == []
    assert len(mails) == 1                      # avisa igual: un job que no corre no es silencioso
    assert mails[0][0].startswith("[ALERTA] Mantenimiento PROD: configuración inválida")
    assert "faltan variables de entorno: MAINT_DB_URL" in mails[0][0]


@pytest.mark.parametrize("url,motivo", [
    (URL.replace("ep-prod-1234", "ep-prod-1234-pooler"), "'-pooler'"),
    (URL.replace("maint_rw", "backup_ro"), "el usuario no es maint_rw"),
    (URL.replace("maint_rw", "neondb_owner"), "el usuario no es maint_rw"),
    (URL.replace("postgresql://", "mysql://"), "no empieza con postgresql://"),
])
def test_b_url_invalida_exit_2(url, motivo, monkeypatch, mails):
    monkeypatch.setenv("MAINT_DB_URL", url)
    rastro = _psql_falso(monkeypatch, _ctx())

    assert men.main() == men.EXIT_CONFIG
    assert rastro["sql"] == []
    assert mails[0][0].startswith("[ALERTA] Mantenimiento PROD: configuración inválida")
    assert motivo in _texto(mails[0])
    assert CLAVE_FALSA not in _texto(mails[0])   # el motivo describe la regla, no el valor


def test_c_environment_no_production_exit_2(monkeypatch, mails):
    """Guarda dura: el job escribe en PROD, así que sólo corre con ENVIRONMENT=production."""
    monkeypatch.setenv("ENVIRONMENT", "test")
    rastro = _psql_falso(monkeypatch, _ctx())

    assert men.main() == men.EXIT_CONFIG
    assert rastro["sql"] == [] and rastro["scripts"] == []
    assert "ENVIRONMENT='test'" in mails[0][0]


# ── B4: `DRY_RUN` obligatorio (fail-closed, auditoría 2026-10-28) ─────────────
def test_c2_dry_run_ausente_exit_2_fail_closed(monkeypatch, mails):
    """Sin `DRY_RUN` el job NO elige un modo implícito: exit 2 + correo.

    Antes el default era `1` (en el código y en `Dockerfile.cron`), así que un env group
    incompleto producía runs **verdes que no aplicaban nada**: el fail-open del hallazgo B4.
    """
    monkeypatch.delenv("DRY_RUN", raising=False)
    rastro = _psql_falso(monkeypatch, _ctx())

    assert men.main() == men.EXIT_CONFIG
    assert rastro["sql"] == [] and rastro["scripts"] == []
    assert mails[0][0].startswith("[ALERTA] Mantenimiento PROD: configuración inválida")
    assert "DRY_RUN=no está definida" in mails[0][0]


@pytest.mark.parametrize("valor", ["", "   ", "2", "dry", "sí!"])
def test_c3_dry_run_desconocido_exit_2(valor, monkeypatch, mails):
    monkeypatch.setenv("DRY_RUN", valor)
    rastro = _psql_falso(monkeypatch, _ctx())

    assert men.main() == men.EXIT_CONFIG
    assert rastro["sql"] == [] and rastro["scripts"] == []
    assert "DRY_RUN" in mails[0][0]


@pytest.mark.parametrize("valor,esperado", [
    ("1", True), ("true", True), ("SI", True), ("sí", True), ("on", True),
    ("0", False), ("false", False), ("NO", False), ("off", False), (" 0 ", False),
])
def test_c4_dry_run_acepta_solo_los_valores_de_la_lista(valor, esperado, monkeypatch):
    monkeypatch.setenv("DRY_RUN", valor)
    assert men.dry_run_activo() is esperado


@pytest.mark.parametrize("valor", ["20; DROP TABLE usuarios--", "0", "1001", "abc", "2.5"])
def test_d_max_cambios_invalido_exit_2_nunca_llega_al_sql(valor, monkeypatch, mails):
    monkeypatch.setenv("MAX_CAMBIOS", valor)
    rastro = _psql_falso(monkeypatch, _ctx())

    assert men.main() == men.EXIT_CONFIG
    assert rastro["scripts"] == []               # no se escribió ni se corrió ningún script
    assert "MAX_CAMBIOS" in mails[0][0]


# ── La transacción: ROLLBACK en DRY-RUN, COMMIT + guarda en REAL ──────────────
def test_e_dry_run_usa_rollback_sin_guarda_y_no_manda_correo(monkeypatch, mails, capsys):
    """DRY-RUN sin cambios y sin problemas: ROLLBACK y **sólo log** (regla: correo = algo que
    revisar)."""
    rastro = _psql_falso(monkeypatch, _ctx())

    assert men.main() == men.EXIT_OK
    script = rastro["scripts"][0]
    assert script.rstrip().endswith("ROLLBACK;")
    assert "COMMIT;" not in script
    assert men.MARCA_GUARDA not in script        # en DRY-RUN la guarda la decide Python
    assert "SET LOCAL TIME ZONE 'America/Santiago'" in script
    assert "activo = false" in script            # el par del CHECK de la 034 va junto
    temporal = Path(tempfile.gettempdir()) / f"maint_cambios_{os.getpid()}.sql"
    assert not temporal.exists()                 # el script temporal se borra siempre
    assert mails == []                           # ni un correo
    assert "MAIL: no se envía" in capsys.readouterr().out


def test_f_real_usa_commit_con_la_guarda_de_volumen(monkeypatch, mails, capsys):
    monkeypatch.setenv("DRY_RUN", "0")
    monkeypatch.setenv("MAX_CAMBIOS", "5")
    rastro = _psql_falso(monkeypatch, _ctx(despues="vacio"))

    assert men.main() == men.EXIT_OK
    script = rastro["scripts"][0]
    assert script.rstrip().endswith("COMMIT;")
    assert "ROLLBACK;" not in script
    assert men.MARCA_GUARDA in script and "MAX_CAMBIOS=5" in script and "n > 5" in script
    assert mails == []                           # 0 cambios aplicados y verificados: sin correo
    assert "Transacción aplicada y verificada" in capsys.readouterr().out


# ── Guarda de volumen ────────────────────────────────────────────────────────
def test_g_dry_run_excede_max_cambios_informa_con_la_lista_completa(monkeypatch, mails):
    """En DRY-RUN la guarda NO aborta: run rojo (exit 6) con la lista COMPLETA en la alerta.

    Se pasa del tope global (`MAX_CAMBIOS`, acá bajado a 40): en 15 días 15-25 vencimientos son
    normales, 41 no. El 41 de 60 suscripciones activas (68 %) no toca la regla del % (tope 48).
    """
    monkeypatch.setenv("MAX_CAMBIOS", "40")
    filas = _n_filas(41)
    rastro = _psql_falso(monkeypatch, _ctx(vencidos=filas, script_out=script_out(vencidos=41)))

    assert men.main() == men.EXIT_GUARDA
    assert rastro["scripts"][0].rstrip().endswith("ROLLBACK;")
    asunto, html = mails[0]
    assert asunto.startswith("[ALERTA] Mantenimiento PROD: excede MAX_CAMBIOS (41 > 40)")
    assert html.count("<tr>") == 41               # las 41 filas, sin truncar
    assert "Alumno 40" in html and "Alumno 0" in html


def test_h_real_la_guarda_aborta_la_transaccion_exit_6(monkeypatch, mails):
    monkeypatch.setenv("DRY_RUN", "0")
    monkeypatch.setenv("MAX_CAMBIOS", "40")     # el tope global, bajado para probar la guarda
    filas = _n_filas(41)
    error = ("psql:/tmp/maint_cambios_1.sql:52: ERROR:  GUARDA DE VOLUMEN: 41 cambios > "
             "MAX_CAMBIOS=40 (no se aplica nada)\n"
             "CONTEXT:  PL/pgSQL function inline_code_block line 8 at RAISE\n")
    rastro = _psql_falso(monkeypatch, _ctx(vencidos=filas, script_rc=3, script_err=error))

    assert men.main() == men.EXIT_GUARDA
    assert rastro["scripts"][0].rstrip().endswith("COMMIT;")   # el script pedía COMMIT…
    assert rastro["vistas"]["vencidos"] == 1                   # …y NO se llegó a verificar
    asunto, html = mails[0]
    assert asunto.startswith("[ALERTA] Mantenimiento PROD: excede MAX_CAMBIOS (41 > 40)")
    assert "NO se aplicó nada" in asunto
    assert "GUARDA DE VOLUMEN" in html


# ── Fallas de escritura y de verificación ────────────────────────────────────
def test_i_escritura_falla_exit_7_y_nada_se_cuenta_como_ok(monkeypatch, mails):
    monkeypatch.setenv("DRY_RUN", "0")
    error = ("ERROR:  permission denied for table usuarios\n"
             f"psql: error: connection to server failed: {URL}\n")
    rastro = _psql_falso(monkeypatch, _ctx(script_rc=1, script_err=error))

    assert men.main() == men.EXIT_ESCRITURA
    asunto, html = mails[0]
    assert asunto.startswith("[ALERTA] Mantenimiento PROD: falló la transacción de escritura")
    assert "escritura rc=1" in asunto
    assert "permission denied" in html
    assert rastro["vistas"]["vencidos"] == 1       # sin verificación: no se aplicó nada


def test_j_verificacion_no_cuadra_exit_8(monkeypatch, mails):
    monkeypatch.setenv("DRY_RUN", "0")
    filas = _n_filas(2)
    rastro = _psql_falso(monkeypatch, _ctx(vencidos=filas, script_out=script_out(vencidos=2)))

    assert men.main() == men.EXIT_VERIFICACION
    assert rastro["vistas"]["vencidos"] == 2       # lectura previa + verificación
    asunto, html = mails[0]
    assert asunto.startswith("[ALERTA] Mantenimiento PROD: la verificación posterior no cuadró")
    assert "la base no quedó como debía" in asunto
    assert "esperado 0" in html


# ── Integridad: run rojo, pero NO aborta el mantenimiento ────────────────────
def test_k_integridad_pone_el_run_rojo_sin_abortar_la_escritura(monkeypatch, mails):
    monkeypatch.setenv("DRY_RUN", "0")
    rastro = _psql_falso(monkeypatch, _ctx(dup_rut=[["12345678-9", "2"]],
                                           sin_plan="1", despues="vacio"))

    assert men.main() == men.EXIT_INTEGRIDAD
    assert rastro["scripts"][0].rstrip().endswith("COMMIT;")   # la escritura SÍ corrió
    asunto, html = mails[0]
    assert asunto.startswith("[ALERTA] Mantenimiento PROD: integridad con 2 problema(s)")
    assert "RUT duplicados (1): 12345678-9 x2" in html
    assert "Suscripciones con plan inexistente: 1" in html


# ── Seguridad: ni el log ni el mail pueden filtrar la password ───────────────
def test_l_salida_saneada(monkeypatch, mails, capsys):
    monkeypatch.setenv("DRY_RUN", "0")
    _psql_falso(monkeypatch, _ctx(script_rc=1, script_err=f"psql: error: could not connect: {URL}"))

    assert men.main() == men.EXIT_ESCRITURA
    cap = capsys.readouterr()
    salida = cap.out + cap.err
    assert "://***@" in salida                       # la URI sale saneada
    assert CLAVE_FALSA not in salida                 # y la password nunca aparece
    assert CLAVE_FALSA not in _texto(mails[0])


def test_m_nombres_de_la_base_van_escapados_en_el_html(monkeypatch, mails):
    filas = [["7", "<script>alert(1)</script>", "Plan <b>X</b>", "2026-09-01", "activo"]]
    # Con un hallazgo de integridad el run es rojo (exit 4) y por eso SÍ hay alerta: es donde
    # viaja la lista de filas, así que acá se comprueba el escapado.
    _psql_falso(monkeypatch, _ctx(vencidos=filas, script_out=script_out(vencidos=1),
                                  dup_rut=[["12345678-9", "2"]]))

    assert men.main() == men.EXIT_INTEGRIDAD
    html = mails[0][1]
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


# ── Camino feliz ─────────────────────────────────────────────────────────────
def test_n_dry_run_ok_con_neon_alto_manda_la_alerta_de_espacio(monkeypatch, mails):
    """El único caso VERDE que avisa: Neon pasado del umbral (hay algo que revisar)."""
    filas = _n_filas(2)
    _psql_falso(monkeypatch, _ctx(vencidos=filas, script_out=script_out(vencidos=2),
                                  tamano_mb=430))

    assert men.main() == men.EXIT_OK
    asunto, html = mails[0]
    assert asunto.startswith("[ALERTA] Mantenimiento PROD: Neon al 83.98% del free tier")
    assert "430.0 MB de 512 MB" in html and "ALERTA" in html      # 430 MB > 80 % de 512 MB
    assert "planes_vencidos_mes" in html and "ingresos_mes" in html
    assert "Sin problemas ✅" in html


def test_o_real_ok_aplica_y_verifica_en_cero_sin_correo(monkeypatch, mails, capsys):
    """Aplica los 4 UPDATE y la verificación da 0: run verde y **sin correo** (sólo log)."""
    monkeypatch.setenv("DRY_RUN", "0")
    filas = _n_filas(2)
    rastro = _psql_falso(monkeypatch, _ctx(vencidos=filas, script_out=script_out(vencidos=2),
                                           despues="vacio"))

    assert men.main() == men.EXIT_OK
    assert rastro["vistas"]["vencidos"] == 2        # lectura previa + verificación
    assert mails == []
    salida = capsys.readouterr().out
    assert "Transacción aplicada y verificada: 2 cambio(s)" in salida
    assert "MAIL: no se envía" in salida


# ── Parseo de la salida de psql (los tags de comando NO son resultados) ──────
def test_p_psql_leer_ignora_los_tags_de_comando(monkeypatch):
    """`-tA` NO saca los tags: `SET` (de la zona horaria) llega antes del valor."""
    monkeypatch.setattr(men, "correr", lambda cmd: subprocess.CompletedProcess(
        cmd, 0, "SET\n149\n", ""))

    assert men.psql_leer(URL, "SELECT count(*)::text FROM usuarios") == [["149"]]
    assert men.psql_escalar(URL, "SELECT count(*)::text FROM usuarios") == "149"
    assert men.psql_entero(URL, "SELECT count(*)::text FROM usuarios") == 149


def test_q_parsear_resumen_ignora_los_tags(monkeypatch):
    salida = "BEGIN\nSET\nCREATE TABLE\nINSERT 0 3\nDO\nvencidos|3\nbasura sin pipe\n\nROLLBACK\n"

    assert men.parsear_resumen(salida) == {"vencidos": 3}
    assert men.parsear_resumen("") == {}


# ── La regla del correo: "correo = algo que revisar" ─────────────────────────
@pytest.mark.parametrize("code,neon_alto,esperado", [
    (men.EXIT_OK, False, False),         # todo verde ⇒ sólo log (incluso "APLICADO n cambios")
    (men.EXIT_OK, True, True),           # verde pero Neon pasado del umbral ⇒ alerta
    (men.EXIT_CONFIG, False, True),
    (men.EXIT_LECTURA, False, True),
    (men.EXIT_INTEGRIDAD, False, True),
    (men.EXIT_GUARDA, False, True),
    (men.EXIT_ESCRITURA, False, True),
    (men.EXIT_VERIFICACION, False, True),
])
def test_r_hay_que_avisar(code, neon_alto, esperado):
    """`hay_que_avisar()`: exit ≠ 0 (cualquier falla) o el free tier de Neon pasado. Nada más."""
    datos = {"neon": {"alerta": neon_alto, "pct": 81.0, "mb": 415.0, "limite_mb": 512}}

    assert men.hay_que_avisar(code, datos) is esperado


def test_s_el_asunto_va_en_una_linea_y_recortado():
    """El motivo entra en el asunto del correo: una sola línea y sin pasarse de largo."""
    assert men._motivo_corto("a\n\nb   c") == "a b c"
    corto = men._motivo_corto("x" * 500)
    assert len(corto) == 140 and corto.endswith("…")
    assert men._motivo_corto("") == ""


# ══ Fase 7: detecciones A, límites de Neon B, consistencia C y reporte E ══════════════
# Config nueva (mismos criterios que MAX_CAMBIOS: se valida ANTES de tocar la base) ────
@pytest.mark.parametrize("var,valor", [("MAX_CIERRE", "0"), ("MAX_PURGA", "abc"),
                                       ("TENANT_ID", "0"), ("NEON_CU_HORAS_LIMITE", "-5"),
                                       ("CREDITOS_DESCUADRE_TOLERANCIA", "1; DROP TABLE x")])
def test_t_topes_nuevos_invalidos_exit_2(var, valor, monkeypatch, mails):
    """Un tope/umbral nuevo inválido corta ANTES de leer y de escribir (exit 2)."""
    monkeypatch.setenv(var, valor)
    rastro = _psql_falso(monkeypatch, _ctx())

    assert men.main() == men.EXIT_CONFIG
    assert rastro["sql"] == [] and rastro["scripts"] == []
    assert var in mails[0][0]


@pytest.mark.parametrize("patron", ["demo'; DROP TABLE usuarios--", "demo\\prod", "a", "demo prod"])
def test_u_prod_permitidos_invalido_exit_2(patron, monkeypatch, mails):
    """`PROD_PERMITIDOS` es el ÚNICO texto de env var que llega al SQL: si no es un patrón del
    charset seguro, no se corre nada (y menos se arma una consulta con eso)."""
    monkeypatch.setenv("PROD_PERMITIDOS", patron)
    rastro = _psql_falso(monkeypatch, _ctx())

    assert men.main() == men.EXIT_CONFIG
    assert rastro["sql"] == [] and rastro["scripts"] == []
    assert "PROD_PERMITIDOS" in mails[0][0]


def test_v_neon_api_base_tiene_que_ser_https(monkeypatch, mails):
    monkeypatch.setenv("NEON_API_BASE", "http://console.neon.tech/api/v2")
    rastro = _psql_falso(monkeypatch, _ctx())

    assert men.main() == men.EXIT_CONFIG
    assert rastro["scripts"] == []
    assert "NEON_API_BASE" in mails[0][0]


def test_v2_el_patron_like_escapa_el_underscore_y_no_puede_inyectar():
    """`_` es comodín de UN carácter en LIKE: se escapa para que sea literal. El `%` queda como
    comodín a propósito (es lo que hace útil al allowlist)."""
    assert men.patron_like("demo_prod.%@example.com") == "demo\\_prod.%@example.com"
    assert "ESCAPE" in men.sql_demo(("demo.prod.%@example.com",))
    assert men.sql_demo(()) == "false"


def test_v3_a1b_usa_la_lista_de_estados_conocidos_del_modulo():
    """La lista de estados vive en `ESTADOS_USUARIO`: la consulta se arma con ella, así que
    agregar un estado nuevo (o quitarlo) no puede dejar el SQL desactualizado."""
    cfg = {"permitidos": ("demo.prod.%@example.com",), "dias_cierre": 7, "tenant_id": 1}
    chequeo = next(c for c in men.detecciones_sql(cfg) if c["clave"] == "a1b_estados_desconocidos")

    for estado in men.ESTADOS_USUARIO:
        assert f"'{estado}'" in chequeo["sql"]
    assert "NOT IN" in chequeo["sql"]


# ── Las TRES transacciones ────────────────────────────────────────────────────
def test_w_las_tres_transacciones_llevan_su_guarda_y_escriben_solo_lo_suyo(monkeypatch, mails):
    """Orden y alcance: cambios → consistencia → purga, cada una con su tope y su COMMIT."""
    monkeypatch.setenv("DRY_RUN", "0")
    rastro = _psql_falso(monkeypatch, _ctx(despues="vacio", aforo_resync=_n_filas(1)))

    assert men.main() == men.EXIT_OK
    a, b, c = rastro["scripts"]
    assert a.rstrip().endswith("COMMIT;") and "MAX_CAMBIOS=500" in a
    assert "UPDATE suscripciones" in a and "FROM reservas" not in a
    assert b.rstrip().endswith("COMMIT;") and "MAX_CIERRE=500" in b
    assert "UPDATE reservas" in b and "UPDATE clases" in b and "DELETE" not in b
    assert c.rstrip().endswith("COMMIT;") and "MAX_PURGA=5000" in c
    assert c.count("DELETE FROM") == 2 and "UPDATE" not in c
    assert mails == []                     # verde y con los 3 resúmenes en 0: sólo log


def test_x_dry_run_cierra_asistencia_sin_tocar_el_estado(monkeypatch, mails):
    """D-6 (opción A): el cierre escribe `asistencia_marcada_at` + `asistencia_via='cierre'` y
    NO cambia `estado` — un `no_asistio` reescribiría los KPIs de asistencia ya publicados."""
    rastro = _psql_falso(monkeypatch, _ctx(cierre_pendientes=_n_filas(3)))

    assert men.main() == men.EXIT_OK
    script = rastro["scripts"][1]
    assert "asistencia_marcada_at = now()" in script
    assert "asistencia_via = 'cierre'" in script
    assert "no_asistio" not in script and "SET estado" not in script
    assert "cierre_asistencia" in script and "aforo_resync" in script
    assert script.rstrip().endswith("ROLLBACK;")        # DRY-RUN: no se aplicó nada
    assert mails == []


def test_y_max_cierre_excedido_en_dry_run_informa_con_la_lista_completa(monkeypatch, mails):
    """La guarda del paso 8-9 no aborta en DRY-RUN: informa (con la lista completa) y es rojo."""
    _psql_falso(monkeypatch, _ctx(cierre_pendientes=_n_filas(2),
                                  script_out_cierre=script_out_cierre(cierre=501)))

    assert men.main() == men.EXIT_GUARDA
    asunto, html = mails[0]
    assert asunto.startswith("[ALERTA] Mantenimiento PROD: excede MAX_CIERRE (501 > 500)")
    assert html.count("<tr>") == 2                       # las 2 filas de la lista, completas
    assert "cierre_asistencia" in html


def test_z_max_purga_excedido_en_dry_run_informa_exit_6(monkeypatch, mails):
    _psql_falso(monkeypatch, _ctx(tokens_reset=_n_filas(2),
                                  script_out_purga=script_out_purga(tokens=9000)))

    assert men.main() == men.EXIT_GUARDA
    asunto, html = mails[0]
    assert asunto.startswith("[ALERTA] Mantenimiento PROD: excede MAX_PURGA (9000 > 5000)")
    assert "tokens_reset" in html


def test_ap_la_guarda_del_cierre_aborta_en_real_exit_6(monkeypatch, mails):
    """En REAL la guarda aborta DENTRO del SQL: la clásica ya quedó aplicada y la purga NO corre."""
    monkeypatch.setenv("DRY_RUN", "0")
    error = "ERROR:  GUARDA DE VOLUMEN: 501 cierres > MAX_CIERRE=500 (no se aplica nada)\n"
    rastro = _psql_falso(monkeypatch, _ctx(despues="vacio", cierre_rc=3, cierre_err=error,
                                           cierre_pendientes=_n_filas(501)))

    assert men.main() == men.EXIT_GUARDA
    asunto, html = mails[0]
    assert asunto.startswith("[ALERTA] Mantenimiento PROD: excede MAX_CIERRE (501 > 500)")
    assert "NO se aplicó nada" in asunto and "GUARDA DE VOLUMEN" in html
    assert len(rastro["scripts"]) == 2                   # clásica + cierre; la purga NO corrió


def test_aq_la_guarda_de_la_purga_aborta_en_real_exit_6(monkeypatch, mails):
    monkeypatch.setenv("DRY_RUN", "0")
    error = "ERROR:  GUARDA DE VOLUMEN: 9000 filas purgadas > MAX_PURGA=5000\n"
    rastro = _psql_falso(monkeypatch, _ctx(despues="vacio", purga_rc=3, purga_err=error,
                                           tokens_reset=_n_filas(3)))

    assert men.main() == men.EXIT_GUARDA
    assert mails[0][0].startswith("[ALERTA] Mantenimiento PROD: excede MAX_PURGA")
    assert "MAX_PURGA" in mails[0][1]
    assert len(rastro["scripts"]) == 3                   # las 3 corrieron; la última abortó


def test_ao_verificacion_del_cierre_no_cuadra_exit_8(monkeypatch, mails):
    """Si en REAL el paso 8 no dejó su lista en 0, el run es rojo por verificación (exit 8)."""
    monkeypatch.setenv("DRY_RUN", "0")
    rastro = _psql_falso(monkeypatch, _ctx(cierre_pendientes=_n_filas(2)))

    assert men.main() == men.EXIT_VERIFICACION
    asunto, html = mails[0]
    assert asunto.startswith("[ALERTA] Mantenimiento PROD: la verificación posterior no cuadró")
    assert "la base no quedó como debía" in asunto
    assert "cierre_asistencia" in html
    assert len(rastro["scripts"]) == 2                   # se cortó en la fase del cierre


# ── Detecciones A.1–A.7 (sólo lectura) ────────────────────────────────────────
def test_aa_detecciones_rojas_exit_9_con_la_lista_completa_en_el_mail(monkeypatch, mails):
    """Un hallazgo rojo pone el run rojo (exit 9) SIN abortar la escritura, y la lista va
    completa. Exactamente el mismo contrato que la integridad (exit 4)."""
    filas = [["7", "alumno@example.com", "activo_x", "true"]]
    rastro = _psql_falso(monkeypatch, _ctx(a1b=filas, a2b=[["5", "97", "2"]]))

    assert men.main() == men.EXIT_DIAGNOSTICO
    asunto, html = mails[0]
    assert asunto.startswith(
        "[ALERTA] Mantenimiento PROD: los chequeos nuevos encontraron 2 problema(s)")
    assert "A.1(b) usuarios con un `estado` desconocido" in html
    assert "activo_x" in html and "alumno@example.com" in html
    assert "A.2(b) reservas vivas duplicadas" in html
    assert "🔴 rojo (exit 9)" in html
    assert len(rastro["scripts"]) == 3                   # las 3 transacciones corrieron igual


def test_ab_a4a_es_informativo_y_no_pone_el_run_rojo(monkeypatch, mails):
    """A.4(a) (reservas de clases pasadas sin marcar) es el INSUMO del paso 8: es normal que
    exista y el propio run lo cierra. Informativo: no cambia el exit code."""
    _psql_falso(monkeypatch, _ctx(a4a="12", cierre_pendientes=_n_filas(12)))

    assert men.main() == men.EXIT_OK
    assert mails == []


def test_ac_a5_sin_coach_posible_rojo_y_asignable_solo_informativo(monkeypatch, mails):
    """D-2: rojo sólo si la clase NO tiene coach Y su disciplina no tiene ningún coach activo;
    si hay coach disponible es un pendiente de asignación (informativo)."""
    _psql_falso(monkeypatch, _ctx(a5a=[["30", "2026-10-02", "19:00:00", "CrossFit"]],
                                  a5b=[["31", "2026-10-02", "20:00:00", "CrossFit"]],
                                  a4a="3"))

    assert men.main() == men.EXIT_DIAGNOSTICO
    asunto, html = mails[0]
    assert asunto.startswith("[ALERTA] Mantenimiento PROD: los chequeos nuevos encontraron 1")
    assert "A.5(a)" in html and "A.5(b)" in html
    assert "🔴 rojo (exit 9)" in html and "ℹ️ sólo informativo" in html
    assert "A.4(a)" in html                              # el informe también viaja al mail


def test_ad_a1c_demo_es_informativo_no_rojo(monkeypatch):
    """D-3: los usuarios `demo.prod.*` son intencionales (seed_ml_data_prod.py). Se cuentan en
    el mail, no son un hallazgo."""
    _psql_falso(monkeypatch, _ctx(a1c="104"))

    salida = men.detecciones(URL, men.leer_config())

    assert salida["hallazgos"] == []
    assert any("104" in i and "PROD_PERMITIDOS" in i for i in salida["informes"])


# ── A.3: descuadre de créditos (la regla que cambió con D-8) ──────────────────
def test_ae_a3_descuadre_mas_grande_que_la_tolerancia_es_rojo(monkeypatch, mails):
    """La tolerancia es SIMÉTRICA y tapa |descuadre| <= tolerancia; más allá es rojo. El
    descuadre negativo (se devolvieron más créditos de los que correspondía) puede venir de que
    el staff editó una reserva cancelada y `updated_at` se corrió: por eso se lo cubre igual
    que al positivo, en vez de tratarlo como imposible."""
    monkeypatch.setenv("CREDITOS_DESCUADRE_TOLERANCIA", "3")
    fila = [["9", "a@example.com", "20", "19", "1", "5", "0"]]   # gastó 1, esperado 5 ⇒ −4
    _psql_falso(monkeypatch, _ctx(a3_creditos=fila))

    assert men.main() == men.EXIT_DIAGNOSTICO
    html = mails[0][1]
    assert "A.3 suscripción 9 (a@example.com) gastó MENOS (devolución de más)" in html
    assert "A.3 descuadre de créditos por suscripción vigente" in html
    assert "1 de 20 (esperados 5" in html


def test_af_a3_cancelaciones_tardias_no_dan_falso_positivo(monkeypatch, mails):
    """La regla nueva (D-8): el consumo esperado SUMA las cancelaciones tardías (las que se
    hicieron con menos de 6 h no devolvieron el crédito). Sin esa suma, cada cancelación en
    plazo aparecería como descuadre: era el falso positivo a evitar."""
    # 4 reservas vivas + 2 cancelaciones tardías = 6 gastados ⇒ cuadra exacto
    fila = [["9", "a@example.com", "20", "14", "6", "4", "2"]]
    _psql_falso(monkeypatch, _ctx(a3_creditos=fila))

    assert men.main() == men.EXIT_OK
    assert mails == []


@pytest.mark.parametrize("tolerancia,esperado", [("0", men.EXIT_DIAGNOSTICO), ("1", men.EXIT_OK)])
def test_ag_a3_descuadre_positivo_lo_tapa_la_tolerancia(tolerancia, esperado, monkeypatch,
                                                        mails):
    """Descuadre positivo (se gastó de menos) es configurable: la variable existe para las
    devoluciones de más o las cancelaciones que la app no pudo acreditar por plan vencido."""
    monkeypatch.setenv("CREDITOS_DESCUADRE_TOLERANCIA", tolerancia)
    fila = [["9", "a@example.com", "20", "15", "5", "4", "0"]]   # gastó 5, esperado 4 ⇒ +1
    _psql_falso(monkeypatch, _ctx(a3_creditos=fila))

    assert men.main() == esperado
    if esperado == men.EXIT_DIAGNOSTICO:
        assert "gastó MÁS créditos de los que justifican sus reservas" in mails[0][1]


def test_ah_a3_la_consulta_usa_updated_at_y_la_regla_de_cancelacion():
    """La reconstrucción del consumo se apoya en `reservas.updated_at` (el momento de la
    cancelación), en la MISMA regla de devolución que `reservas.py` (30 minutos desde el
    2026-12-22 00:00 de Chile; 6 horas para lo cancelado antes de esa fecha) y en la guardia de
    imputación. `tokens_gastados` NO se usa como consumo (sigue saliendo de los créditos): sólo
    filtra las reservas walk-in (`> 0`), que no gastaron crédito."""
    sql = men.sql_descuadre_creditos({"tenant_id": 1})

    assert "r.updated_at >" in sql
    # Las dos reglas en UN CASE por `r.updated_at`: lo viejo no se reinterpreta.
    assert "CASE WHEN r.updated_at >= " in sql
    assert "2026-12-22 00:00:00" in sql
    assert "interval '30 minutes'" in sql
    assert "interval '360 minutes'" in sql
    assert "interval '6 hours'" not in sql
    assert "AT TIME ZONE 'America/Santiago'" in sql
    assert "JOIN LATERAL" in sql and sql.count("JOIN LATERAL") == 2
    assert sql.count("tokens_gastados") == 2             # sólo el filtro walk-in de cada LATERAL
    assert sql.count("r.tokens_gastados > 0") == 2
    assert "SUM(" not in sql.upper()                     # el consumo NO sale de tokens_gastados
    assert "(s.creditos_totales - s.creditos_disponibles)" in sql


def test_ai_a3_reserva_anterior_a_la_suscripcion_activa_no_se_marca(monkeypatch, mails):
    """2250→2251: la reserva se creó antes de que existiera la suscripción activa y la cobró la
    suscripción anterior (ya vencida). A.3 no debe imputársela a la 2251.

    La guardia va en las DOS LATERAL (vivas y tardías): una reserva anterior sólo se imputa a la
    suscripción actual si NO hubo otra suscripción que pudiera cobrarla. Así el backfill/seed
    (457 reservas anteriores a su suscripción) sigue cuadrando, pero la reserva de 2250 no se le
    atribuye a 2251.
    """
    sql = men.sql_descuadre_creditos({"tenant_id": 1})
    assert sql.count("r.fecha_reserva >= s.created_at") == 2
    assert sql.count("NOT EXISTS (SELECT 1 FROM suscripciones sp") == 2
    assert sql.count("sp.created_at <= r.fecha_reserva") == 2
    assert sql.count("r.tokens_gastados > 0") == 2

    # Antes del fix, la LATERAL contaba la reserva de 2250: 0 gastados vs 1 viva ⇒ descuadre -1.
    _psql_falso(monkeypatch, _ctx(
        a3_creditos=[["2251", "a@example.com", "8", "8", "0", "1", "0"]]))
    assert men.main() == men.EXIT_DIAGNOSTICO
    assert "A.3 suscripción 2251" in mails[0][1]
    mails.clear()

    # Después del fix la LATERAL devuelve 0: 0/0/0 ⇒ no es hallazgo y el run queda verde.
    _psql_falso(monkeypatch, _ctx(
        a3_creditos=[["2251", "a@example.com", "8", "8", "0", "0", "0"]]))
    assert men.main() == men.EXIT_OK
    assert mails == []


# ── B.6/B.7: límites del plan Free en la API v2 de Neon (nunca sale a la red) ──
def _neon_falso(monkeypatch, ramas=None, cu_segundos=None, error=None) -> list:
    """Doble de `neon_api_get`: GET /projects/{id} y GET /projects/{id}/branches."""
    llamadas = []

    def fake(cfg, ruta, timeout=20):
        llamadas.append(ruta)
        if error:
            return {"ok": False, "status": 403, "datos": {}, "error": error}
        if ruta.endswith("/branches"):
            return {"ok": True, "status": 200, "datos": {"branches": ramas or []}, "error": ""}
        return {"ok": True, "status": 200, "error": "", "datos": {"project": {
            "compute_time_seconds": cu_segundos,
            "owner": {"subscription_type": "free"},
            "data_transfer_bytes": 123456, "written_data_bytes": 654321,
            "data_storage_bytes_hour": 999}}}

    monkeypatch.setattr(men, "neon_api_get", fake)
    return llamadas


def _env_neon(monkeypatch):
    monkeypatch.setenv("NEON_API_KEY", "napi_fake_no_real")
    monkeypatch.setenv("NEON_PROJECT_ID", "ep-prod-1234")


def test_ai_neon_api_sin_configurar_no_chequea_ni_rompe(monkeypatch, mails, capsys):
    """Sin el env group `neon-api` el job corre igual: B.6/B.7 quedan "no configurados"."""
    _psql_falso(monkeypatch, _ctx())
    llamadas = _neon_falso(monkeypatch, cu_segundos=999 * 3600)   # si se llamara, alertaría

    assert men.main() == men.EXIT_OK
    assert mails == [] and llamadas == []                # ni una llamada a la API
    assert "no configurado (faltan NEON_API_KEY, NEON_PROJECT_ID)" in capsys.readouterr().out


def test_aj_neon_api_cu_horas_sobre_el_umbral_avisa_por_mail(monkeypatch, mails):
    """B.6: 85 CU-horas de las 100 del plan Free (85 %) ⇒ correo, exit 0. Igual que la alerta
    de almacenamiento, es un aviso para mirar antes de que Neon corte: no aborta nada."""
    _env_neon(monkeypatch)
    _neon_falso(monkeypatch, cu_segundos=85 * 3600, ramas=[{"name": "main"}])
    _psql_falso(monkeypatch, _ctx())

    assert men.main() == men.EXIT_OK
    asunto, html = mails[0]
    assert asunto.startswith("[ALERTA] Mantenimiento PROD: Neon: CU-horas al 85.0%")
    assert "85.0 CU-horas de 100.0" in html
    assert "compute_time_seconds" in html                # se dice de qué campo salió
    assert "B.7 ramas:" in html and "✅" in html


def test_ak_neon_api_ramas_en_el_tope_avisa(monkeypatch, mails):
    """B.7: en el plan Free el proyecto admite 10 ramas; con 10 el drill no puede crear la suya."""
    _env_neon(monkeypatch)
    _neon_falso(monkeypatch, cu_segundos=3600, ramas=[{"name": f"r{i}"} for i in range(10)])
    _psql_falso(monkeypatch, _ctx())

    assert men.main() == men.EXIT_OK
    asunto, html = mails[0]
    assert "10 de 10 ramas" in asunto
    assert "el drill" in html and "r9" in html


def test_al_neon_api_caida_con_variables_puestas_es_rojo_exit_9(monkeypatch, mails):
    """Un chequeo CONFIGURADO que no corre tiene que verse: es hallazgo (exit 9), no silencio."""
    _env_neon(monkeypatch)
    _neon_falso(monkeypatch, error="HTTP 403: Forbidden")
    _psql_falso(monkeypatch, _ctx())

    assert men.main() == men.EXIT_DIAGNOSTICO
    asunto, html = mails[0]
    assert asunto.startswith("[ALERTA] Mantenimiento PROD: los chequeos nuevos encontraron 1")
    assert "no se pudo leer el proyecto en la API de Neon" in html
    assert "HTTP 403" in html


def test_am_neon_api_no_imprime_la_api_key(monkeypatch, mails, capsys):
    """La key viaja en el header: ni el log ni el mail pueden mostrarla."""
    _env_neon(monkeypatch)
    _neon_falso(monkeypatch, error="HTTP 500: boom")
    _psql_falso(monkeypatch, _ctx())

    assert men.main() == men.EXIT_DIAGNOSTICO
    salida = capsys.readouterr().out + _texto(mails[0])
    assert "napi_fake_no_real" not in salida


def test_an_neon_api_proyecto_con_forma_invalida_es_rojo_sin_llamar_a_la_api(monkeypatch, mails):
    """El id del proyecto se valida ANTES de armar la URL: nada de rutas con texto raro."""
    monkeypatch.setenv("NEON_API_KEY", "napi_fake_no_real")
    monkeypatch.setenv("NEON_PROJECT_ID", "EP-PROD!/../otro")
    _psql_falso(monkeypatch, _ctx())
    llamadas = _neon_falso(monkeypatch, cu_segundos=10 * 3600)

    assert men.main() == men.EXIT_DIAGNOSTICO
    assert llamadas == []
    assert "NEON_PROJECT_ID no tiene forma de id de proyecto" in mails[0][1]


# ── E: MRR / variación / churn de la cohorte de 30 días ───────────────────────
def test_ba_reporte_incluye_mrr_variacion_y_churn(monkeypatch, mails):
    """MRR y las demás métricas del bloque E con las MISMAS fórmulas del BI. Como el reponte
    viaja dentro de la alerta, se fuerza un rojo (integridad) para poder leerlo."""
    _psql_falso(monkeypatch, _ctx(mrr="60000", mrr_ant="50000", ret_base="40", ret_siguen="36",
                                  dup_rut=[["12345678-9", "2"]]))

    assert men.main() == men.EXIT_INTEGRIDAD
    html = mails[0][1]
    assert "variacion_mrr_pct" in html and "20.0" in html          # (60000−50000)/50000
    assert "retencion_30d_pct" in html and "churn_30d_pct" in html
    assert "alumnos_vigentes" in html and "bajas_mes" in html
    assert "planes_vencidos_mes" in html and "ingresos_mes" in html  # lo de la Fase 6 sigue


def test_bb_churn_no_se_publica_con_base_chica(monkeypatch, mails):
    """Con base < MIN_BASE_RETENCION se publica "sin dato" en vez de un porcentaje que no
    representa al box (el bug del 7600 % del BI)."""
    _psql_falso(monkeypatch, _ctx(ret_base="2", ret_siguen="1", a1b=[["1", "a@e.cl", "x", "t"]]))

    assert men.main() == men.EXIT_DIAGNOSTICO
    html = mails[0][1]
    assert "churn_nota" in html
    assert "sin dato: base 2" in html and "MIN_BASE_RETENCION 5" in html


def test_bc_el_mrr_usa_el_precio_de_lista_de_los_planes_vigentes():
    """Misma definición que `app/services/metricas_service.py::mrr` (una sola fórmula).

    El MRR es MENSUALIZADO: los planes extendidos (periodo_meses 3/6/12) dividen su
    precio total por el periodo; los normales (NULL) quedan en precio/1. División
    NUMÉRICA y redondeo al final, igual que `metricas_service.mrr`.
    """
    for clave in ("mrr", "mrr_mes_anterior"):
        sql = men.SQL_REPORTE[clave]
        assert ("sum(COALESCE(s.precio_pagado_clp, p.precio_clp)::numeric "
                "/ COALESCE(p.periodo_meses, 1))") in sql, clave
        assert "COALESCE(s.precio_pagado_clp, p.precio_clp) > 0" in sql, clave
        assert "ROUND(COALESCE(" in sql, clave
        assert "JOIN planes p" in sql, clave
        assert "JOIN usuarios u" in sql, clave
        assert "NOT u.es_prueba" in sql, clave
        assert "LOWER(p.nombre) NOT LIKE '%prueba%'" in sql, clave
        assert "estado = 'activo'" not in sql, clave  # el estado de HOY no define la vigencia
    assert estados.sql_suscripcion_vigente("s", "current_date") in men.SQL_REPORTE["mrr"]
    assert ("'{fin_ant}'::date" in men.SQL_REPORTE["mrr_mes_anterior"])


def test_cr_el_mrr_del_mes_anterior_y_el_churn_son_de_fecha_no_del_estado_de_hoy():
    """Guardia del fix del 2026-09-27 (bloque E): las 5 consultas definen "vigente" por FECHAS, con
    el MISMO predicado que la app (`shared.estados.sql_suscripcion_vigente`), así que una suscripción
    que vence HOY no desaparece de los meses en los que estuvo vigente (antes el MRR del mes anterior
    y la cohorte de 30 días se reescribían solos). El estado sólo descarta lo que nunca estuvo
    vigente (`pendiente`/`rechazado`): una rechazada no suma nunca."""
    pred = estados.sql_suscripcion_vigente
    nunca = estados.lista_sql(estados.ESTADOS_SUSCRIPCION_NUNCA_VIGENTES)

    # El mes de referencia (mes anterior) y la cohorte (hace 30 días) usan SU fecha, no current_date.
    assert pred("s", "'{fin_ant}'::date") in men.SQL_REPORTE["mrr_mes_anterior"]
    assert pred("s", "'{hace30}'::date") in men.SQL_REPORTE["retencion_base"]
    assert pred("s", "'{hace30}'::date") in men.SQL_REPORTE["retencion_siguen"]
    # El "hoy" del reporte (MRR, vigentes y los que siguen) usa la misma definición.
    assert pred("s2", "current_date") in men.SQL_REPORTE["retencion_siguen"]
    assert pred("s", "current_date") in men.SQL_REPORTE["mrr"]
    assert pred("s", "current_date") in men.SQL_REPORTE["alumnos_vigentes"]

    for clave in ("mrr", "mrr_mes_anterior", "alumnos_vigentes", "retencion_base",
                  "retencion_siguen"):
        sql = men.SQL_REPORTE[clave]
        # La prohibición es sobre el estado de la SUSCRIPCIÓN (`s`/`s2`): el "vigente HOY" no
        # puede decidir la vigencia histórica. `u.estado = 'activo'` es otra cosa —el alumno
        # habilitado— y desde T12 sí aparece (antes era `u.activo = true`, el MISMO dato).
        assert "s.estado = 'activo'" not in sql, clave
        assert "s2.estado = 'activo'" not in sql, clave
        assert nunca in sql, clave
        assert "fecha_inicio AT TIME ZONE 'America/Santiago')::date <=" in sql, clave
        assert "fecha_expiracion AT TIME ZONE 'America/Santiago')::date >=" in sql, clave


def test_cs_el_mrr_del_mes_anterior_llega_al_sql_con_el_ultimo_dia_del_mes(monkeypatch, mails):
    """El SQL que sale al proceso corta el mes ANTERIOR AL REPORTADO en `fin_ant` (su último día):
    si alguien lo cambia por `current_date`, la variación de MRR se compara contra el mes en curso."""
    rastro = _psql_falso(monkeypatch, _ctx(dup_rut=[["12345678-9", "2"]]))   # rojo para leer el mail

    assert men.main() == men.EXIT_INTEGRIDAD
    sql_ant = next(s for s in rastro["sql"] if "AS mrr_mes_anterior" in s)
    # El reporte del día 1 es el mes CERRADO, así que su "mes anterior" es el de dos meses atrás:
    # el borde se calcula desde el período reportado, no desde hoy (ver `periodo_reporte`).
    fin_ant = men.periodo_reporte(date.today())["ini"] - timedelta(days=1)

    assert f"(s.fecha_inicio AT TIME ZONE 'America/Santiago')::date <= '{fin_ant.isoformat()}'::date" in sql_ant
    assert f"(s.fecha_expiracion AT TIME ZONE 'America/Santiago')::date >= '{fin_ant.isoformat()}'::date" in sql_ant
    assert "estado = 'activo'" not in sql_ant
    assert "{fin_ant}" not in sql_ant                       # el placeholder se resolvió


def test_ct_el_dia_1_reporta_el_mes_cerrado_y_el_dia_15_el_parcial():
    """El correo del día 1 reporta el MES CERRADO (el anterior completo); el del 15, el mes EN CURSO
    rotulado "parcial".

    Bug corregido (2026-10-01): el reporte se calculaba siempre sobre el mes EN CURSO (`{ini}` = el
    día 1 del mes de hoy), así que el run del día 1 —a las 05:00, con el mes recién empezado— mandaba
    ingresos 0, variación −100 % y el churn de una cohorte de 30 días que no era la del mes que el
    admin creía estar leyendo. El día 15 sigue reportando el mes en curso, pero ahora lo dice.
    """
    # Día 1: el mes CERRADO anterior, COMPLETO (no el que recién empieza).
    dia1 = men.periodo_reporte(date(2026, 10, 1))
    assert (dia1["ini"], dia1["fin"]) == (date(2026, 9, 1), date(2026, 9, 30))
    assert dia1["mes"] == "2026-09 (cerrado)" and dia1["parcial"] is False

    # Día 15: el mes EN CURSO hasta HOY, con el rótulo puesto.
    dia15 = men.periodo_reporte(date(2026, 10, 15))
    assert (dia15["ini"], dia15["fin"]) == (date(2026, 10, 1), date(2026, 10, 15))
    assert dia15["mes"] == "2026-10 (parcial)" and dia15["parcial"] is True

    # El día 1 cruza el año sin caso especial (enero -> diciembre del año anterior).
    enero = men.periodo_reporte(date(2027, 1, 1))
    assert (enero["ini"], enero["fin"]) == (date(2026, 12, 1), date(2026, 12, 31))
    assert enero["mes"] == "2026-12 (cerrado)"

    # El período acota los DATOS del mes: sin el borde de arriba, el reporte del mes cerrado se
    # llevaba también lo que hubiera del mes que recién empieza.
    for clave in ("nuevos_alumnos_mes", "ingresos_mes", "bajas_mes"):
        assert "'{ini}'::date" in men.SQL_REPORTE[clave], clave
        assert "'{fin}'::date" in men.SQL_REPORTE[clave], clave
    # `planes_vencidos_mes` es la excepción A PROPÓSITO: cuenta cuándo se MARCÓ el vencido, y los
    # planes vencen el último día del mes (el run del día 1 los marca al empezar el mes siguiente).
    assert "'{fin}'" not in men.SQL_REPORTE["planes_vencidos_mes"]


# ── La regla del correo y el orden de los exit codes nuevos ───────────────────
def test_bd_hay_que_avisar_incluye_los_avisos_de_la_api_de_neon():
    base = {"neon": {"alerta": False}}

    assert men.hay_que_avisar(men.EXIT_OK, base) is False
    assert men.hay_que_avisar(men.EXIT_OK, {**base, "neon_api": {"alerta": True}}) is True
    assert men.hay_que_avisar(men.EXIT_OK, {**base, "neon_api": {}}) is False
    assert men.hay_que_avisar(men.EXIT_DIAGNOSTICO, base) is True
    assert men.hay_que_avisar(men.EXIT_INTEGRIDAD, base) is True


def test_be_la_integridad_gana_el_exit_y_las_detecciones_van_en_el_mail(monkeypatch, mails):
    """Con hallazgos de los dos tipos el exit es 4 (la integridad se evalúa primero) y el mail
    los trae todos: ninguno de los dos aborta la escritura."""
    _psql_falso(monkeypatch, _ctx(dup_rut=[["12345678-9", "2"]],
                                  a2c=[["1", "2026-09-01", "21", "20"]]))

    assert men.main() == men.EXIT_INTEGRIDAD
    html = mails[0][1]
    assert "RUT duplicados (1)" in html
    assert "A.2(c) clases por encima del cupo" in html


def test_bf_los_exit_codes_nuevos_tienen_titulo():
    assert men.TITULOS_EXIT[men.EXIT_DIAGNOSTICO] == "los chequeos nuevos encontraron algo"
    assert men.EXIT_DIAGNOSTICO == 9


# ── D-8 + C.8: "cancelada" no es un único literal y el cierre escribe `updated_at` ────────────
def test_bg_el_predicado_se_arma_con_la_lista_compartida_y_no_con_un_literal():
    """Guardia de regresión (punto 1 + lista compartida): `reservas.estado` es un
    `character varying(20)` y en los datos conviven `'cancelled'` (la que escribe la app) y
    `'cancelada'` (la del enum viejo `estado_reserva`). Todo el SQL del job arma el predicado con
    `shared.estados` (`sql_viva()`/`sql_cancelada()`), así que no queda un literal suelto que se
    pueda desactualizar: contra el literal, la otra variante pasa por "viva" y el paso 8 le
    reescribiría `updated_at` (el dato del que A.3 deduce la tardanza).

    El `ILIKE '%cancel%'` "por parecido" no vuelve: lo que cubría de más ahora lo delata A.6, que
    es un chequeo contra esta misma lista (no un predicado de escritura).
    """
    cfg = men.leer_config()
    sqls = [c["sql"] for c in men.consultas_lista(cfg["dias_pendiente"])]
    sqls += [c["sql"] for c in men.consultas_cierre(cfg)]
    sqls += [c["sql"] for c in men.consultas_purga(cfg)]
    sqls.append(men.sql_descuadre_creditos(cfg))
    sqls += [men.script_cambios(cfg["max_cambios"], cfg["dias_pendiente"], False),
             men.script_cierre(cfg["max_cierre"], cfg["dias_cierre"], False),
             men.script_purga(cfg["max_purga"], cfg["dias_purga_tokens"],
                              cfg["dias_purga_notif"], False)]

    todo = " ".join(sqls)
    assert men.lista_sql() == ", ".join(f"'{e}'" for e in estados.ESTADOS_CANCELADA)
    assert men.sql_viva() == f"r.estado NOT IN ({men.lista_sql()})"
    assert men.sql_cancelada() == f"r.estado IN ({men.lista_sql()})"
    assert men.sql_viva() in todo and men.sql_cancelada() in todo
    for sql in sqls:
        # ni el literal suelto ni el `ILIKE "por parecido"` que tenía el predicado: la lista sale
        # SIEMPRE de `shared.estados` (una sola definición para la app y el job)
        assert "ILIKE '%cancel%'" not in sql, sql[:140]

    # A.6 es la ÚNICA consulta con `ILIKE '%cancel%'`, y a propósito: busca las variantes que la
    # lista exacta no conoce (y las compara contra la MISMA lista)
    claves = {c["clave"]: c for c in men.detecciones_sql(cfg)}
    sin_a6 = " ".join(c["sql"] for k, c in claves.items()
                      if k != "a6_cancelaciones_no_previstas")
    assert "ILIKE '%cancel%'" not in sin_a6
    assert claves["a6_cancelaciones_no_previstas"]["sev"] == "rojo"
    assert "ILIKE '%cancel%'" in claves["a6_cancelaciones_no_previstas"]["sql"]
    assert men.lista_sql() in claves["a6_cancelaciones_no_previstas"]["sql"]


def test_bh_el_paso_8_excluye_cualquier_cancelacion_y_el_paso_9_usa_lo_mismo():
    """Punto 1(a): el WHERE exacto del cierre. El paso 8 ESCRIBE `updated_at` ⇒ tiene que excluir
    cualquier forma de cancelación; el paso 9 (aforo) tiene que contar igual que el resto."""
    for dry in (True, False):
        cierre = men.script_cierre(500, 30, dry_run=dry)
        paso8, paso9 = cierre.split("-- 8)")[1].split("-- 9)")[0], cierre.split("-- 9)")[1]

        assert "UPDATE reservas AS r SET asistencia_marcada_at = now()" in paso8
        assert "updated_at = now()" in paso8              # escribe updated_at: de ahí el cuidado
        assert men.sql_viva() in paso8                   # ⇒ no toca NINGUNA cancelación
        assert "r.asistencia_marcada_at IS NULL" in paso8
        assert "SET estado" not in paso8                  # D-6: el estado no se toca
        # el conteo real y el `WHERE` del resync usan el MISMO predicado que el paso 8
        assert paso9.count(men.sql_viva()) == 2

    # las 2 listas con las que se lee y se verifica el cierre, con el mismo predicado
    for consulta in men.consultas_cierre({"dias_cierre": 30}):
        assert men.sql_viva() in consulta["sql"]


def test_bi_cancelada_con_anticipacion_no_la_toca_el_cierre_ni_la_cuenta_el_d8(monkeypatch,
                                                                               mails):
    """Punto 1(b): reserva CANCELADA con ≥ 6 h de anticipación.

    * el paso 8 no la toca (su `WHERE` es `sql_viva()`: excluye `'cancelled'` **y** `'cancelada'`),
      así que el `updated_at` de la cancelación —el dato del que A.3 deduce la tardanza— queda
      intacto después del cierre;
    * y no la cuenta como tardía: la regla de A.3 es "cancelada **y** cancelada menos de 6 h antes
      del inicio de la clase", o sea una devolución que la app no pudo acreditar. Con 7,5 h de
      anticipación no entra, así que después del cierre el run sigue verde (consumo = vivas).
    """
    # las 2 reglas tal como las implementa el SQL (el SQL en sí se verifica en las aserciones):
    # `viva` espeja `sql_viva()` = `NOT IN (shared.estados.ESTADOS_CANCELADA)`, EXACTO.
    def viva(estado):
        return not estados.es_cancelada(estado)

    def tardia(horas_antes, h=6):           # espejo de la LATERAL de A.3 (sólo canceladas)
        return horas_antes < h

    escenario = [{"estado": "cancelada", "horas_antes": 7.5},     # la del punto 1(b)
                 {"estado": "cancelled", "horas_antes": 2.0},     # tardía: SÍ cuenta
                 {"estado": "confirmada", "horas_antes": None},   # viva: cuenta como reserva
                 # con el `ILIKE '%cancel%'` viejo esta fila se trataba como cancelada; la lista
                 # exacta la deja viva y A.6 la delata (por eso A.6 es rojo, no informativo)
                 {"estado": "cancelled_x", "horas_antes": None}]
    assert [viva(r["estado"]) for r in escenario] == [False, False, True, True]
    assert [tardia(r["horas_antes"]) for r in escenario[:2]] == [False, True]

    cierre = men.script_cierre(500, 30, dry_run=False)
    assert men.sql_viva() in cierre                        # el cierre no la toca
    sql_a3 = men.sql_descuadre_creditos({"tenant_id": 1})
    assert men.sql_cancelada() in sql_a3                   # sólo las canceladas pueden ser tardías
    assert "r.updated_at >" in sql_a3
    assert "interval '30 minutes'" in sql_a3 and "interval '360 minutes'" in sql_a3

    # después del cierre (REAL) el run queda verde: 5 vivas + 0 tardías contra 5 gastados
    monkeypatch.setenv("DRY_RUN", "0")
    _psql_falso(monkeypatch, _ctx(despues="vacio",
                                  a3_creditos=[["9", "a@example.com", "20", "15", "5", "5", "0"]]))
    assert men.main() == men.EXIT_OK
    assert mails == []


def test_bj_las_tres_transacciones_son_idempotentes_y_escriben_tablas_disjuntas():
    """Punto 4: re-ejecutar el job no duplica ni revierte lo ya aplicado.

    1. cada transacción filtra lo que ya hizo (por estado, por `asistencia_marcada_at IS NULL` y
       por antigüedad), así que la segunda corrida no encuentra nada que volver a tocar;
    2. los únicos `INSERT` van a la tabla temporal de la propia transacción: en tablas reales no
       hay `INSERT`, así que nada se puede duplicar;
    3. las tablas que escribe cada una son DISJUNTAS: si la 2 o la 3 fallan (abortan y quedan sin
       aplicar), no pueden deshacer ni reescribir lo que la 1 ya confirmó con su `COMMIT`.
    """
    cambios = men.script_cambios(40, 30, False)
    cierre = men.script_cierre(500, 30, False)
    purga = men.script_purga(5000, 90, 180, False)

    # 1) filtros de idempotencia
    assert ("s.estado = 'activo' AND (s.fecha_expiracion AT TIME ZONE 'America/Santiago')::date"
            " < current_date") in cambios
    assert "s.estado = 'pendiente' AND s.created_at < now() - interval" in cambios
    assert "sp.estado = 'pending' AND sp.created_at < now() - interval" in cambios
    assert "u.estado = 'pendiente_activacion' AND u.created_at < now() - interval" in cambios
    assert "r.asistencia_marcada_at IS NULL" in cierre
    assert "c.asistentes_confirmados <> (SELECT count(*)" in cierre
    assert "expires_at < now() - interval" in purga
    assert "fecha_envio < now() - interval" in purga

    # 2) nada de INSERT en tablas reales (sólo a la temporal)
    for script, pasos in ((cambios, 4), (cierre, 2), (purga, 2)):
        assert script.count("INSERT INTO") == pasos
        assert script.count("INSERT INTO _maint_") == pasos

    # 3) tablas escritas por cada transacción (UPDATE / DELETE): disjuntas entre sí
    def escritas(script: str) -> set:
        return set(re.findall(r"(?:UPDATE|DELETE FROM)\s+([a-z_]+)", script))

    assert escritas(cambios) == {"suscripciones", "solicitudes_planes", "usuarios"}
    assert escritas(cierre) == {"reservas", "clases"}
    assert escritas(purga) == {"password_reset_tokens", "notificaciones_enviadas"}
    assert not (escritas(cambios) & escritas(cierre))
    assert not (escritas(cambios) & escritas(purga))
    assert not (escritas(cierre) & escritas(purga))


def test_bk_doble_corrida_no_duplica_ni_revierte_lo_aplicado(monkeypatch, mails, capsys):
    """Punto 4, de punta a punta: la 2ª corrida (con la base ya como tiene que quedar) genera
    EXACTAMENTE el mismo SQL, no encuentra nada pendiente, aplica 0 filas y vuelve a quedar verde:
    el job no acumula trabajo ni vuelve a tocar lo que ya aplicó la primera vez."""
    monkeypatch.setenv("DRY_RUN", "0")
    rastro1 = _psql_falso(monkeypatch, _ctx(
        despues="vacio", vencidos=_n_filas(1), cierre_pendientes=_n_filas(2),
        aforo_resync=_n_filas(1), tokens_reset=_n_filas(3),
        script_out=script_out(vencidos=1),
        script_out_cierre=script_out_cierre(cierre=2, aforo=1),
        script_out_purga=script_out_purga(tokens=3)))

    assert men.main() == men.EXIT_OK
    out1 = capsys.readouterr().out
    assert "vencidos=1" in out1 and "aforo_resync=1" in out1 and "tokens_reset=3" in out1

    # 2ª corrida: la base ya quedó limpia (listas vacías y las 3 transacciones en 0)
    rastro2 = _psql_falso(monkeypatch, _ctx(despues="vacio"))
    assert men.main() == men.EXIT_OK
    out2 = capsys.readouterr().out

    assert rastro1["scripts"] == rastro2["scripts"]     # mismo SQL: la 2ª no cambia de forma
    assert len(rastro2["scripts"]) == 3
    assert ("  cambios: huerfanas_solicitudes=0, huerfanas_suscripciones=0, "
            "huerfanas_usuarios=0, vencidos=0") in out2
    assert "  consistencia: aforo_resync=0, cierre_asistencia=0" in out2
    assert "  purga: notificaciones=0, tokens_reset=0" in out2
    assert mails == []                                  # las 2 corridas verdes: sólo log


def test_bl_neon_api_sin_credenciales_exit_0_y_un_solo_aviso_por_corrida(monkeypatch, mails,
                                                                        capsys):
    """Punto 2: sin `NEON_API_KEY`/`NEON_PROJECT_ID` el job sale 0 y la nota de "no configurado" es
    UNA por corrida (no una por chequeo, B.6 y B.7), tanto en el log como en el correo."""
    _psql_falso(monkeypatch, _ctx())
    llamadas = _neon_falso(monkeypatch, cu_segundos=999 * 3600, ramas=[{"name": "main"}])

    assert men.main() == men.EXIT_OK
    assert llamadas == [] and mails == []
    assert capsys.readouterr().out.count(
        "no configurado (faltan NEON_API_KEY, NEON_PROJECT_ID)") == 1

    # el mismo caso, pero con un run rojo (para que salga el correo): la nota va UNA vez
    _psql_falso(monkeypatch, _ctx(dup_rut=[["12345678-9", "2"]]))
    assert men.main() == men.EXIT_INTEGRIDAD
    assert len(mails) == 1
    assert mails[0][1].count("no configurado (faltan NEON_API_KEY, NEON_PROJECT_ID)") == 1


def test_bm_el_aforo_va_en_la_guarda_se_verifica_y_el_log_dice_cuantas_clases(monkeypatch,
                                                                             mails, capsys):
    """Punto 3: el resync de `clases.asistentes_confirmados` (paso 9) comparte la guarda
    `MAX_CIERRE` con el paso 8 (los 2 cuentan en `_maint_cierre`), se verifica después igual que el
    resto y el log informa cuántas CLASES cambió, no sólo el total de la transacción."""
    monkeypatch.setenv("DRY_RUN", "0")
    rastro = _psql_falso(monkeypatch, _ctx(despues="vacio", cierre_pendientes=_n_filas(2),
                                           aforo_resync=_n_filas(3),
                                           script_out_cierre=script_out_cierre(cierre=2, aforo=3)))

    assert men.main() == men.EXIT_OK
    cierre = rastro["scripts"][1]
    guarda = cierre.split("-- 9)")[1]
    assert "MAX_CIERRE=500" in guarda and "GUARDA DE VOLUMEN" in guarda
    assert cierre.index("-- 9)") < cierre.index("MAX_CIERRE")     # el aforo va DENTRO de la guarda
    out = capsys.readouterr().out
    assert "  consistencia: aforo_resync=3, cierre_asistencia=2" in out
    assert "Transacción aplicada y verificada: 5 cierre(s) (consistencia)" in out
    assert mails == []

    # y la verificación posterior incluye las 2 listas: si el aforo no quedó en 0, el run es rojo
    _psql_falso(monkeypatch, _ctx(despues="igual", cierre_pendientes=_n_filas(2),
                                  aforo_resync=_n_filas(3),
                                  script_out_cierre=script_out_cierre(cierre=2, aforo=3)))
    assert men.main() == men.EXIT_VERIFICACION
    html = mails[0][1]
    assert "aforo_resync 3 → 3 (esperado 0)" in html
    assert "cierre_asistencia 2 → 2 (esperado 0)" in html


# ══ Guardas de volumen POR REGLA: % de vencidos, huérfanas por lista y tope global ═══════════
# El freno ya no es un único `MAX_CAMBIOS`: la regla de negocio dice que todo plan vence el
# ÚLTIMO día del mes, así que el run del día 1 marca vencidos a todos los que no renovaron y ese
# volumen es ESPERABLE (tiene su propio tope porcentual). Las huérfanas, en cambio, son pocas por
# definición: muchas = anomalía (`MAX_HUERFANAS`, por cada lista). `MAX_CAMBIOS` queda como tope
# global de respaldo. La evaluación es una FUNCIÓN PURA: los primeros tests no necesitan dobles.
CFG_REGLAS = {"max_cambios": 500, "max_vencidos_pct": 80, "max_huerfanas": 10}


def _conteos(vencidos=0, susc=0, solic=0, users=0, activas=0, total=None) -> dict:
    """Conteos de un run, como los arma `main()` a partir de las 4 listas + el universo previo."""
    return {"vencidos": vencidos, "huerfanas_suscripciones": susc, "huerfanas_solicitudes": solic,
            "huerfanas_usuarios": users, "suscripciones_activas": activas,
            "total": vencidos + susc + solic + users if total is None else total}


def test_bn_evaluar_limites_devuelve_todas_las_reglas_en_orden_fijo():
    """La evaluación devuelve las 5 reglas SIEMPRE (con su conteo y su tope), aunque no se haya
    pasado ninguna: el log y el correo tienen que poder mostrar cada una. Y es PURA: mismo input,
    mismo output (sin base, sin reloj y sin entorno de por medio)."""
    reglas = men.evaluar_limites(_conteos(vencidos=10, susc=1, users=2, activas=100), CFG_REGLAS)

    assert [r["regla"] for r in reglas] == [
        "MAX_HUERFANAS:huerfanas_suscripciones", "MAX_HUERFANAS:huerfanas_solicitudes",
        "MAX_HUERFANAS:huerfanas_usuarios", "MAX_VENCIDOS_PCT", "MAX_CAMBIOS"]
    assert [(r["conteo"], r["limite"]) for r in reglas] == [(1, 10), (0, 10), (2, 10), (10, 80),
                                                            (13, 500)]
    assert men.limites_excedidos(reglas) == []
    assert men.evaluar_limites(_conteos(vencidos=10, susc=1, users=2, activas=100),
                               CFG_REGLAS) == reglas
    linea = men.linea_limites(reglas)
    assert "MAX_VENCIDOS_PCT=10/80" in linea and "MAX_CAMBIOS=13/500" in linea
    assert "EXCEDE" not in linea
    assert men.texto_excedidos([]) == ""


def test_bo_dia_1_vencidos_masivos_dentro_del_pct_no_corta():
    """El caso que motivó la regla: el día 1 vencen todos los que no renovaron. Con 80 % de 100
    suscripciones activas, 80 vencidos entran (y 81 no): el borde es exacto."""
    dentro = men.evaluar_limites(_conteos(vencidos=80, activas=100), CFG_REGLAS)
    assert men.limites_excedidos(dentro) == []
    assert dentro[3]["limite"] == 80
    assert "80 de 100 suscripción(es) activa(s) (80 %" in dentro[3]["detalle"]

    fuera = men.limites_excedidos(men.evaluar_limites(_conteos(vencidos=81, activas=100),
                                                      CFG_REGLAS))
    assert [r["variable"] for r in fuera] == ["MAX_VENCIDOS_PCT"]
    assert men.texto_excedidos(fuera) == "excede MAX_VENCIDOS_PCT (81 > 80)"

    # 100 % = "vencen todos": los vencidos son subconjunto del universo, nunca corta
    assert men.limites_excedidos(men.evaluar_limites(
        _conteos(vencidos=100, activas=100), {**CFG_REGLAS, "max_vencidos_pct": 100})) == []
    # 0 suscripciones activas: 0 vencidos no corta (nada que vencer)
    assert men.limites_excedidos(men.evaluar_limites(_conteos(), CFG_REGLAS)) == []


def test_bp_max_huerfanas_es_por_cada_lista_no_por_el_total():
    """12 pendientes viejas en UNA lista cortan aunque las otras dos estén en 0 y el total (12)
    esté muy por debajo del tope global (500): las huérfanas son pocas por definición."""
    excedidas = men.limites_excedidos(men.evaluar_limites(
        _conteos(susc=12, users=3, activas=0), CFG_REGLAS))

    assert [(r["regla"], r["conteo"], r["limite"]) for r in excedidas] == [
        ("MAX_HUERFANAS:huerfanas_suscripciones", 12, 10)]
    assert men.texto_excedidos(excedidas) == "excede MAX_HUERFANAS (12 > 10)"
    assert "12 huérfana(s) en suscripciones" in excedidas[0]["detalle"]

    # el borde es exacto (10 = tope: no corta) y `MAX_HUERFANAS=0` es un tope válido ("ninguna")
    assert men.limites_excedidos(men.evaluar_limites(
        _conteos(susc=10, users=10, activas=0), CFG_REGLAS)) == []
    assert [r["variable"] for r in men.limites_excedidos(men.evaluar_limites(
        _conteos(susc=1, activas=0), {**CFG_REGLAS, "max_huerfanas": 0}))] == ["MAX_HUERFANAS"]


def test_bq_el_asunto_nombra_cada_limite_superado_no_solo_que_se_paso_uno():
    """Función pura que arma `datos["estado"]` (y de ahí el asunto): con varias reglas pasadas
    las nombra a todas, con su conteo y su tope."""
    excedidas = men.limites_excedidos(men.evaluar_limites(
        _conteos(vencidos=90, susc=11, activas=100), {**CFG_REGLAS, "max_cambios": 50}))

    assert [r["variable"] for r in excedidas] == [
        "MAX_HUERFANAS", "MAX_VENCIDOS_PCT", "MAX_CAMBIOS"]
    assert men.texto_excedidos(excedidas) == ("excede MAX_HUERFANAS (11 > 10) y "
                                              "MAX_VENCIDOS_PCT (90 > 80) y "
                                              "MAX_CAMBIOS (101 > 50)")


@pytest.mark.parametrize("var,valor", [
    ("MAX_VENCIDOS_PCT", "-5"), ("MAX_VENCIDOS_PCT", "0"), ("MAX_VENCIDOS_PCT", "101"),
    ("MAX_VENCIDOS_PCT", "abc"), ("MAX_VENCIDOS_PCT", "2.5"),
    ("MAX_VENCIDOS_PCT", "80; DROP TABLE usuarios--"),
    ("MAX_HUERFANAS", "-1"), ("MAX_HUERFANAS", "abc"), ("MAX_HUERFANAS", "1e9"),
    ("MAX_HUERFANAS", "10 OR 1=1")])
def test_br_topes_nuevos_invalidos_exit_2_sin_tocar_la_base(var, valor, monkeypatch, mails):
    """Un límite nuevo que no sea un entero en rango (o negativo) aborta ANTES de leer y de
    escribir: ningún valor de env var puede llegar al SQL."""
    monkeypatch.setenv(var, valor)
    rastro = _psql_falso(monkeypatch, _ctx())

    assert men.main() == men.EXIT_CONFIG
    assert rastro["sql"] == [] and rastro["scripts"] == []
    assert var in mails[0][0]


def test_bs_dry_run_el_pct_de_vencidos_informa_con_la_lista_completa(monkeypatch, mails, capsys):
    """DRY-RUN con el % pasado: la transacción igual se ejecuta y termina en ROLLBACK (no se
    aplica nada), el run queda rojo con exit 6, el asunto nombra la regla y el cuerpo lleva la
    lista COMPLETA más cada regla con su conteo y su tope."""
    filas = _n_filas(50)                       # 50 de 60 activas = 83 % > 80 %
    rastro = _psql_falso(monkeypatch, _ctx(vencidos=filas, script_out=script_out(vencidos=50)))

    assert men.main() == men.EXIT_GUARDA
    assert rastro["scripts"][0].rstrip().endswith("ROLLBACK;")
    asunto, html = mails[0]
    assert asunto.startswith("[ALERTA] Mantenimiento PROD: excede MAX_VENCIDOS_PCT (50 > 48)")
    assert html.count("<tr>") == 50                       # las 50 filas, sin truncar
    assert "Límites de volumen — se pasó: MAX_VENCIDOS_PCT" in html
    assert "MAX_VENCIDOS_PCT</b>: 50 / 48 — 50 de 60 suscripción(es) activa(s) (83 % · tope 80 %)" \
        in html
    assert "MAX_HUERFANAS:huerfanas_suscripciones</b>: 0 / 10" in html
    assert "🚨 EXCEDE" in html
    out = capsys.readouterr().out
    assert "MAX_VENCIDOS_PCT=50/48 EXCEDE" in out
    assert "suscripciones_activas: 60" in out             # el denominador, en el resumen del log


def test_bt_dry_run_huerfanas_sobre_el_tope_por_lista(monkeypatch, mails):
    """La regla de huérfanas corta con muchas MENOS filas que el tope global: 11 pendientes viejas
    contra `MAX_HUERFANAS=10`, con `MAX_CAMBIOS` (500) intacto."""
    filas = _n_filas(11, estado="pendiente")
    rastro = _psql_falso(monkeypatch, _ctx(susc_pendientes=filas, script_out=script_out(susc=11)))

    assert men.main() == men.EXIT_GUARDA
    assert rastro["scripts"][0].rstrip().endswith("ROLLBACK;")
    asunto, html = mails[0]
    assert asunto.startswith("[ALERTA] Mantenimiento PROD: excede MAX_HUERFANAS (11 > 10)")
    assert "no se aplicaría nada" in asunto
    assert "MAX_HUERFANAS:huerfanas_suscripciones</b>: 11 / 10" in html
    assert html.count("<tr>") == 11


def test_bu_real_la_guarda_del_pct_aborta_en_el_sql_y_dice_cual_regla(monkeypatch, mails):
    """REAL: el % lo decide el SQL DENTRO de la transacción y ANTES del paso 1 (es el único
    momento en el que `estado = 'activo'` sigue siendo el universo previo). Si aborta, no se
    aplica nada, no se llega a verificar y el correo dice cuál regla cortó."""
    monkeypatch.setenv("DRY_RUN", "0")
    filas = _n_filas(50)
    error = ("psql:/tmp/maint_cambios_1.sql:11: ERROR:  GUARDA DE VOLUMEN: MAX_VENCIDOS_PCT: "
             "50 vencido(s) > 80% de 60 activa(s) (no se aplica nada)\n"
             "CONTEXT:  PL/pgSQL function inline_code_block line 7 at RAISE\n")
    rastro = _psql_falso(monkeypatch, _ctx(vencidos=filas, script_rc=3, script_err=error))

    assert men.main() == men.EXIT_GUARDA
    script = rastro["scripts"][0]
    assert "IF v * 100 > a * 80 THEN" in script            # enteros: sin floats y sin texto
    assert "MAX_VENCIDOS_PCT: % vencido(s) > 80%% de % activa(s)" in script
    assert script.index("IF v * 100") < script.index("-- 1)")   # ANTES de tocar nada
    assert rastro["vistas"]["vencidos"] == 1               # …y NO se llegó a verificar
    asunto, html = mails[0]
    assert asunto.startswith("[ALERTA] Mantenimiento PROD: excede MAX_VENCIDOS_PCT (50 > 48)")
    assert "MAX_VENCIDOS_PCT: 50 vencido(s)" in html       # el stderr de psql, saneado
    assert html.count("<tr>") == 50


def test_bv_las_tres_reglas_van_dentro_de_la_transaccion_en_real(monkeypatch, mails):
    """REAL: la transacción 1 lleva las 3 reglas adentro (el % antes del paso 1; el tope global y
    las 3 listas de huérfanas al final, sobre lo que la transacción REALMENTE tocó) y las otras
    dos transacciones siguen con su único tope de siempre."""
    monkeypatch.setenv("DRY_RUN", "0")
    monkeypatch.setenv("MAX_VENCIDOS_PCT", "70")
    monkeypatch.setenv("MAX_HUERFANAS", "4")
    rastro = _psql_falso(monkeypatch, _ctx(despues="vacio"))

    assert men.main() == men.EXIT_OK
    cambios, cierre, purga = rastro["scripts"]
    assert cambios.index("IF v * 100 > a * 70 THEN") < cambios.index("-- 1)")
    assert "n > 500 THEN" in cambios                       # tope global de respaldo
    for paso in men.HUERFANAS:
        assert f"WHERE paso = '{paso}';" in cambios        # una regla por cada lista
    assert "h > 4 THEN" in cambios
    assert cambios.count("GUARDA DE VOLUMEN") == 5         # 1 % + 1 global + 3 huérfanas
    assert "MAX_VENCIDOS_PCT" not in cierre + purga and "h > 4" not in cierre + purga
    assert "MAX_CIERRE=500" in cierre and "MAX_PURGA=5000" in purga


def test_bw_en_dry_run_ninguna_regla_viaja_en_el_sql(monkeypatch, mails):
    """DRY-RUN: ninguna guarda va en el SQL (la transacción se ejecuta para medir y termina en
    ROLLBACK); la decisión la toma Python con `evaluar_limites()`."""
    rastro = _psql_falso(monkeypatch, _ctx())

    assert men.main() == men.EXIT_OK
    script = rastro["scripts"][0]
    assert "GUARDA DE VOLUMEN" not in script
    assert "IF v * 100" not in script and "h > 10" not in script
    assert script.rstrip().endswith("ROLLBACK;")
    assert mails == []


def test_bx_el_aviso_del_correo_sale_con_maint_y_el_watchdog_sigue_con_backup(monkeypatch,
                                                                            capsys):
    """Punto 2: el módulo de correo compartido usa el `log()` de quien llama. En el mantenimiento
    el "Email enviado…" sale `[maint]`; sin `logger` (watchdog y drill) sigue saliendo `[backup]`."""
    class SMTPFalso:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def login(self, *a):
            pass

        def send_message(self, *a):
            pass

    from maintenance import alertas as al
    monkeypatch.setattr(al.smtplib, "SMTP_SSL", SMTPFalso)
    _psql_falso(monkeypatch, _ctx(dup_rut=[["12345678-9", "2"]]))    # run rojo ⇒ sale correo

    assert men.main() == men.EXIT_INTEGRIDAD
    out = capsys.readouterr().out
    assert "[maint] " in out and "Email enviado por Gmail SMTP" in out
    assert "[backup]" not in out                    # ni una línea con el prefijo del backup

    assert al.enviar_email("asunto", "<p>x</p>") is True
    assert "[backup] " in capsys.readouterr().out   # el default sigue siendo el de backups


def test_by_leer_config_expone_las_reglas_y_sus_defaults(monkeypatch):
    """Los 3 números de las reglas se leen en `leer_config()` (nada de defaults sueltos por el
    código) y los defaults son los documentados: 500 / 80 % / 10."""
    cfg = men.leer_config()
    assert (cfg["max_cambios"], cfg["max_vencidos_pct"], cfg["max_huerfanas"]) == (500, 80, 10)
    assert cfg["neon_api_key"] == "" and cfg["neon_project_id"] == ""   # las de Neon: opcionales

    monkeypatch.setenv("MAX_VENCIDOS_PCT", "95")
    monkeypatch.setenv("MAX_HUERFANAS", "0")
    monkeypatch.setenv("NEON_API_KEY", "napi_fake_no_real")
    cfg = men.leer_config()
    assert (cfg["max_vencidos_pct"], cfg["max_huerfanas"]) == (95, 0)
    assert cfg["neon_api_key"] == "napi_fake_no_real"


def test_bz_la_config_se_lee_solo_en_los_lectores_de_leer_config():
    """Punto 1 (centralizar la config, sin `os.getenv` esparcidos): fuera de los 7 lectores de
    `leer_config()` no hay ningún `os.getenv`/`os.environ` en el módulo. Se verifica con el AST
    del propio archivo: si mañana alguien lee una env var "por conveniencia" en medio del SQL,
    este test lo caza."""
    lectores = {"leer_config", "_entero", "_flotante", "_allowlist", "_url_https", "_texto",
                "_fecha_iso", "dry_run_activo"}
    arbol = ast.parse(Path(men.__file__).read_text(encoding="utf-8"))
    rangos = [(n.lineno, n.end_lineno) for n in ast.walk(arbol)
              if isinstance(n, ast.FunctionDef) and n.name in lectores]
    assert len(rangos) == len(lectores)      # los 7 siguen existiendo (no se renombró ninguno)

    sueltos = [n.lineno for n in ast.walk(arbol)
               if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
               and n.value.id == "os" and n.attr in ("getenv", "environ")
               and not any(ini <= n.lineno <= fin for ini, fin in rangos)]
    assert sueltos == []


# ── A.5 con `requiere_coach`, el conteo REAL y la nota de contexto (A5_NOTA_HASTA) ────────────
def _sql_de(clave: str) -> str:
    """El SQL de una detección por su clave (las detecciones se declaran como datos)."""
    return next(c["sql"] for c in men.detecciones_sql(men.leer_config()) if c["clave"] == clave)


def test_ca_a5_decide_por_requiere_coach_y_nunca_por_nombre():
    """Punto 1: A.5(a) y A.5(b) sacan del rojo las disciplinas self-service con el DATO
    `disciplinas.requiere_coach`, no con una lista de nombres metida en el SQL (el nombre sólo
    aparece en el backfill/pantalla que destilda la disciplina)."""
    for clave in ("a5a_sin_coach_posible", "a5b_sin_coach_asignable"):
        sql = _sql_de(clave)

        assert "COALESCE(d.requiere_coach, true)" in sql
        assert "Musculaci" not in sql and "Open Box" not in sql
        assert sql.count("coach_disciplinas") == 1 and "u.rol::text = 'coach'" in sql


def test_cb_a5a_y_a5b_son_complementarios_el_25_25_no_era_un_solapamiento():
    """La causa del "25 y 25": los dos WHERE son el MISMO —`NOT EXISTS` vs `EXISTS` sobre el mismo
    subquery—, así que ningún `clase_id` puede salir en los dos: no es un bug de predicado. Lo que
    se veía igual era el TOPE de la lista (por eso el conteo pasó a ser el total real)."""
    a5a, a5b = _sql_de("a5a_sin_coach_posible"), _sql_de("a5b_sin_coach_asignable")
    cuerpo = lambda sql: sql.split("WHERE c.coach_id IS NULL", 1)[1]      # noqa: E731

    assert "AND NOT EXISTS" in a5a and "AND NOT EXISTS" not in a5b
    assert cuerpo(a5a).replace("AND NOT EXISTS", "AND EXISTS") == cuerpo(a5b)


def test_cc_el_conteo_de_una_lista_es_el_total_real_no_el_tope_del_limit(monkeypatch, mails,
                                                                         capsys):
    """Con 63 clases en A.5(a) y 25 filas dentro del `LIMIT`, el log y el correo dicen **63** (y el
    correo aclara que muestra 25). Antes `n = len(filas)` y 63 se reportaba como 25."""
    filas = [["30", "2026-10-02", "19:00:00", "CrossFit"] for _ in range(25)]
    _psql_falso(monkeypatch, _ctx(a5a=filas, a5a_total=63))

    assert men.main() == men.EXIT_DIAGNOSTICO
    out = capsys.readouterr().out
    html = mails[0][1]

    assert "detecciones=1 hallazgo(s) [A.5(a)]" in out
    assert "ROJO (A.5(a)): clases futuras sin coach de una disciplina que exige coach" in out
    assert ": 63 fila(s) —" in out
    assert "A.5(a)" in html and "63 fila(s) (mostrando 25 de 63)" in html


def test_cd_sql_con_total_prefija_el_conteo_sin_tocar_el_resto_de_la_consulta():
    """`sql_con_total()` sólo agrega la columna del total: el WHERE, el ORDER BY y el LIMIT quedan
    idénticos, y la ventana se calcula ANTES del LIMIT (de ahí que el total sea el del conjunto)."""
    sql = _sql_de("a5a_sin_coach_posible")
    con_total = men.sql_con_total(sql)

    assert con_total.startswith("SELECT count(*) OVER ()::text, c.id::text")
    assert con_total.replace("SELECT count(*) OVER ()::text, ", "SELECT ", 1) == sql
    with pytest.raises(ValueError):
        men.sql_con_total("DELETE FROM clases")


def test_ce_a5_nota_hasta_vigente_se_agrega_al_log_y_al_correo_sin_silenciar(monkeypatch, mails,
                                                                            capsys):
    """Punto 2: con `A5_NOTA_HASTA` vigente la nota va JUNTO a A.5(a) en el log y en el correo, y
    la alerta SIGUE saliendo igual (exit 9): la nota explica, no silencia."""
    monkeypatch.setenv("A5_NOTA_HASTA", "2099-12-31")
    _psql_falso(monkeypatch, _ctx(a5a=[["30", "2026-10-02", "19:00:00", "CrossFit"]]))

    assert men.main() == men.EXIT_DIAGNOSTICO
    out = capsys.readouterr().out
    html = mails[0][1]

    assert "NOTA A.5(a) (esperado hasta 2099-12-31): Esperado en esta etapa" in out
    assert mails[0][0].startswith("[ALERTA] Mantenimiento PROD: los chequeos nuevos encontraron 1")
    assert "Nota A.5(a):" in html and "Asígnalos en la pantalla Coaches" in html
    assert "Esta nota se quita sola el 2099-12-31" in html
    assert "🔴 rojo (exit 9)" in html                     # la detección sigue igual de roja


@pytest.mark.parametrize("hoy,se_muestra", [("2026-10-30", True), ("2026-10-31", True),
                                            ("2026-11-01", False)])
def test_cf_a5_nota_el_mismo_dia_del_limite_todavia_se_muestra(hoy, se_muestra, monkeypatch):
    """El borde es `hoy <= A5_NOTA_HASTA` (el mismo día incluido). Es PURA: la fecha de hoy entra
    por parámetro, así que el test no depende del reloj de quien lo corre."""
    monkeypatch.setenv("A5_NOTA_HASTA", "2026-10-31")
    nota = men.nota_a5(men.leer_config(), date.fromisoformat(hoy))

    assert bool(nota) is se_muestra
    if se_muestra:
        assert "2026-10-31" in nota and "desarrollo" in nota


def test_cg_a5_nota_ausente_o_ya_vencida_no_aparece_en_el_correo(monkeypatch, mails):
    """Sin la variable no hay nota (default `None`) y con la fecha ya pasada tampoco: la detección
    queda exactamente como estaba (el correo sale igual, sin el texto de contexto)."""
    assert men.leer_config()["a5_nota_hasta"] is None

    monkeypatch.setenv("A5_NOTA_HASTA", "2026-01-01")
    _psql_falso(monkeypatch, _ctx(a5a=[["30", "2026-10-02", "19:00:00", "CrossFit"]]))

    assert men.main() == men.EXIT_DIAGNOSTICO
    html = mails[0][1]

    assert "Esperado en esta etapa" not in html and "Nota A.5(a)" not in html
    assert "A.5(a)" in html                               # la alerta sigue nombrando la detección


@pytest.mark.parametrize("valor", ["31/12/2026", "2026-13-01", "2026-10-32", "20261031", "hoy"])
def test_ch_a5_nota_invalida_exit_2_y_ni_una_consulta(valor, monkeypatch, mails, capsys):
    """Una fecha inválida es config inválida: `ConfigError` ⇒ exit 2 y ni una consulta a la base
    (la config entera se valida antes de abrir psql)."""
    monkeypatch.setenv("A5_NOTA_HASTA", valor)
    with pytest.raises(men.ConfigError):
        men.leer_config()

    rastro = _psql_falso(monkeypatch, _ctx())
    assert men.main() == men.EXIT_CONFIG
    assert rastro["sql"] == [] and rastro["scripts"] == []
    assert f"A5_NOTA_HASTA={valor!r}" in capsys.readouterr().out
    assert mails[0][0].startswith("[ALERTA] Mantenimiento PROD: configuración inválida")


# ── Puntos 3 y 4: el log nombra la detección y el motivo depende del modo ─────────────────────
def test_ci_el_log_nombra_la_deteccion_que_puso_el_run_rojo(monkeypatch, mails, capsys):
    """Punto 3: el log dice CUÁL detección puso el run en rojo (código + título + conteo), no sólo
    "detecciones=1 hallazgo(s)"."""
    _psql_falso(monkeypatch, _ctx(a2c=[["1", "2026-09-01", "21", "20"]]))

    assert men.main() == men.EXIT_DIAGNOSTICO
    out = capsys.readouterr().out

    assert "detecciones=1 hallazgo(s) [A.2(c)]" in out
    assert ("ROJO (A.2(c)): clases por encima del cupo: 1 fila(s) — clase(s) con más "
            "asistentes confirmados que `cupo_maximo`") in out


def test_cj_en_dry_run_el_motivo_dice_que_no_se_aplico_nada(monkeypatch, mails):
    """Punto 4: en DRY-RUN no se aplicó nada, así que el motivo no puede decir "se aplicó igual";
    en REAL sí lo dice (el mantenimiento se aplicó y lo único que no aborta es la detección)."""
    monkeypatch.setenv("DRY_RUN", "1")
    _psql_falso(monkeypatch, _ctx(a5a=[["30", "2026-10-02", "19:00:00", "CrossFit"]]))

    assert men.main() == men.EXIT_DIAGNOSTICO
    assert "en DRY-RUN no se aplicó nada (la transacción terminó en ROLLBACK)" in mails[0][0]
    assert "se aplicó igual" not in mails[0][0]

    monkeypatch.setenv("DRY_RUN", "0")
    _psql_falso(monkeypatch, _ctx(a5a=[["30", "2026-10-02", "19:00:00", "CrossFit"]]))

    assert men.main() == men.EXIT_DIAGNOSTICO
    assert "el mantenimiento se aplicó igual: las detecciones A.1-A.7" in mails[1][0]


def test_ck_en_dry_run_el_motivo_de_la_integridad_tambien_dice_que_no_se_aplico(monkeypatch,
                                                                               mails):
    """El otro motivo que decía "se aplicó igual" era el de la integridad (exit 4)."""
    monkeypatch.setenv("DRY_RUN", "1")
    _psql_falso(monkeypatch, _ctx(dup_rut=[["12345678-9", "2"]]))

    assert men.main() == men.EXIT_INTEGRIDAD
    assert ("en DRY-RUN no se aplicó nada (la transacción terminó en ROLLBACK): la integridad "
            "no aborta el mantenimiento") in mails[0][1]

    monkeypatch.setenv("DRY_RUN", "0")
    _psql_falso(monkeypatch, _ctx(dup_rut=[["12345678-9", "2"]]))

    assert men.main() == men.EXIT_INTEGRIDAD
    assert "el mantenimiento se aplicó igual: la integridad no aborta " in mails[1][1]


# ── T2: el tope de una lista NO es su conteo (integridad, A.3 y paso 9) ───────────────────────
def test_cl_la_integridad_dice_el_total_real_y_no_el_tope_de_10(monkeypatch, mails):
    """`SQL_DUP_RUT` corta en `LIMITE_DUP` (10): el hallazgo tiene que decir el total (37) y,
    como el tope recortó, cuántas filas se muestran. Antes contaba las filas devueltas, o sea el
    tope — el mismo defecto del "25/25" de A.5(a) vs A.5(b)."""
    diez = [[f"111111{i}-9", "2"] for i in range(10)]
    _psql_falso(monkeypatch, _ctx(dup_rut=diez, dup_rut_total=37))

    assert men.main() == men.EXIT_INTEGRIDAD
    html = mails[0][1]
    assert "RUT duplicados (37) (mostrando 10 de 37)" in html
    assert "1111110-9 x2" in html                    # el detalle de las 10 que sí viajan
    assert "Correos duplicados" not in html          # esa lista no encontró nada


def test_co_sin_recorte_el_texto_de_la_integridad_es_el_de_antes(monkeypatch, mails):
    """Compatibilidad: con el tope sin recortar, el hallazgo se ve EXACTAMENTE como antes
    (`RUT duplicados (2): …`): el paréntesis se agrega sólo cuando hay filas afuera."""
    _psql_falso(monkeypatch, _ctx(dup_rut=[["12345678-9", "2"], ["9876543-2", "3"]],
                                  dup_correo=[["a@example.com", "2"]]))

    assert men.main() == men.EXIT_INTEGRIDAD
    html = mails[0][1]
    assert "RUT duplicados (2): 12345678-9 x2, 9876543-2 x3" in html
    assert "Correos duplicados (1): a@example.com x2" in html
    assert "mostrando" not in html


# ── RUT duplicados: los usuarios SIN RUT no son duplicados ────────────────────
def test_cp_la_consulta_de_rut_duplicados_excluye_los_vacios():
    """Guard de texto: el filtro de RUT vacíos va ANTES del GROUP BY.

    Sin él, los `rut` NULL (en PROD hay usuarios sin RUT) formaban un grupo con
    count > 1 y el run quedaba en rojo cada día 1 y 15. Con el filtro adelante, el
    total de `sql_con_total()` (el "(mostrando N de M)") cuenta los mismos grupos.
    """
    sql = men.SQL_DUP_RUT
    assert "WHERE rut IS NOT NULL AND btrim(rut) <> ''" in sql
    assert sql.index("WHERE rut IS NOT NULL") < sql.index("GROUP BY rut")
    assert "HAVING count(*) > 1" in sql
    assert f"LIMIT {men.LIMITE_DUP}" in sql
    # El chequeo de correos duplicados NO cambia (es otro chequeo).
    assert "GROUP BY correo" in men.SQL_DUP_CORREO
    assert "btrim(correo)" not in men.SQL_DUP_CORREO
    assert "IS NOT NULL" not in men.SQL_DUP_CORREO


def _doble_integridad_rut(monkeypatch, ruts):
    """Doble de `psql_leer`/`psql_entero` para `men.integridad()` (sin base ni psql).

    `ruts` es la columna `usuarios.rut` de una base imaginaria (None = NULL). El
    doble imita a PostgreSQL: aplica el filtro que traiga la consulta, así que si
    alguien saca el `WHERE rut IS NOT NULL AND btrim(rut) <> ''`, los NULL vuelven
    a contar como un grupo duplicado y el test falla.
    """
    consultas = []

    def leer(url, sql):
        consultas.append(sql)
        if "GROUP BY rut" in sql:
            hay_filtro = "rut IS NOT NULL" in sql and "btrim(rut) <> ''" in sql
            grupos = {}
            for rut in ruts:
                if hay_filtro and (rut is None or str(rut).strip() == ""):
                    continue
                grupos[rut] = grupos.get(rut, 0) + 1
            dups = {r: n for r, n in grupos.items() if n > 1}
            total = len(dups)
            return [[str(total), r, str(n)] for r, n in list(dups.items())[:men.LIMITE_DUP]]
        return []                       # correos duplicados: ninguno

    monkeypatch.setattr(men, "psql_leer", leer)
    monkeypatch.setattr(men, "psql_entero", lambda url, sql: 0)
    return consultas


def test_cq_usuarios_sin_rut_no_generan_el_hallazgo(monkeypatch):
    """(b) 20 NULL, un vacío y uno de espacios: ningún hallazgo de RUT duplicados."""
    consultas = _doble_integridad_rut(monkeypatch, [None] * 20 + ["", "   "])

    assert men.integridad(URL) == []
    assert any("WHERE rut IS NOT NULL AND btrim(rut) <> ''" in c for c in consultas), \
        "el filtro de vacíos tiene que viajar en la consulta"


def test_cr_rut_real_duplicado_sigue_detectandose(monkeypatch):
    """(a) un RUT real repetido sigue apareciendo (y los vacíos no ensucian el detalle)."""
    _doble_integridad_rut(monkeypatch, ["12345678-9", "12345678-9", None, None, "", "   "])

    assert men.integridad(URL) == ["RUT duplicados (1): 12345678-9 x2"]


def test_cs_rut_duplicado_con_vacios_conserva_el_mensaje_y_el_exit(monkeypatch, mails):
    """El formato del hallazgo y el exit 4 no cambian cuando hay un RUT real duplicado."""
    _psql_falso(monkeypatch, _ctx(dup_rut=[["12345678-9", "2"]]))

    assert men.main() == men.EXIT_INTEGRIDAD
    assert "RUT duplicados (1): 12345678-9 x2" in mails[0][1]
    assert "mostrando" not in mails[0][1]


def test_cm_a3_informa_las_revisadas_reales_y_las_que_se_evaluaron(monkeypatch):
    """A.3 evalúa hasta `LIMITE_A3` (200) vigentes: con 250 el informe dice 250 revisadas y que se
    evaluaron 5. Antes `revisadas` ERA el tope (200) y las 50 de más no existían para el correo."""
    cinco = [["9", "a@example.com", "20", "14", "6", "5", "0"]] + \
            [[str(i), f"b{i}@example.com", "20", "19", "1", "1", "0"] for i in range(1, 5)]
    _psql_falso(monkeypatch, _ctx(a3_creditos=cinco, a3_creditos_total=250))

    datos = men.detecciones(URL, men.leer_config())
    assert [i for i in datos["informes"] if i.startswith("A.3 suscripciones")] == [
        f"A.3 suscripciones vigentes revisadas: 250 (se evaluaron 5: el tope de A.3 "
        f"({men.LIMITE_A3}) deja el resto para la próxima corrida) (tolerancia 0)"]
    tabla = next(c for c in datos["listas"] if c["clave"] == "a3_creditos_descuadre")
    assert tabla["n"] == 1 and tabla["mostradas"] == 1      # el descuadre de la suscripción 9
    assert any("A.3 suscripción 9" in h for h in datos["hallazgos"])

    # sin recorte (el tope alcanza) el informe es el de siempre
    _psql_falso(monkeypatch, _ctx(a3_creditos=cinco))
    datos = men.detecciones(URL, men.leer_config())
    assert [i for i in datos["informes"] if i.startswith("A.3 suscripciones")] == [
        "A.3 suscripciones vigentes revisadas: 5 (tolerancia 0)"]


def test_cn_la_lista_del_paso_9_dice_el_total_real_y_no_el_tope_de_25(monkeypatch, mails):
    """La lista del paso 9 tenía `LIMIT 25` hardcodeado y el correo lo mostraba como si fueran
    todas: ahora usa `LIMITE_LISTA` y su `n` sale de `count(*) OVER ()` ⇒ 30 reales, 25 en la lista.
    """
    veinticinco = [[str(1000 + i), "2026-09-01", "0", "16", "3"] for i in range(25)]
    monkeypatch.setenv("DRY_RUN", "0")               # REAL: la verificación espera 0 después
    _psql_falso(monkeypatch, _ctx(despues="vacio", aforo_resync=veinticinco,
                                  aforo_resync_total=30, dup_rut=[["12345678-9", "2"]]))

    assert men.main() == men.EXIT_INTEGRIDAD         # cualquier rojo: el correo sale igual
    html = mails[0][1]
    assert ("Clases con el aforo desincronizado de sus reservas (paso 9) — 30 fila(s) "
            "(mostrando 25 de 30)") in html


def test_cp_c_9_el_conteo_real_lo_pide_la_consulta_y_no_el_doble(monkeypatch):
    """El `n` de la lista del paso 9 sale de la VENTANA: el doble de psql sólo devuelve el total
    delante si el SQL la trae (`sql_con_total`), así que si alguien la saca, el test lo ve."""
    _psql_falso(monkeypatch, _ctx())
    listas = men.leer_listas(URL, men.consultas_cierre({"dias_cierre": 30}))
    aforo = next(c for c in listas if c["clave"] == "aforo_resync")

    assert VENTANA_TOTAL in men.sql_con_total(aforo["sql"])
    assert aforo["n"] == 0 and aforo["mostradas"] == 0        # base sana: nada que resincronizar
    assert "total" not in aforo                              # la marca no viaja en el dict
    paso8 = next(c for c in listas if c["clave"] == "cierre_asistencia")
    assert "mostradas" not in paso8 and paso8["n"] == 0      # esa lista va completa: sin tope


def test_cq_a6_una_variante_de_cancelacion_desconocida_pone_el_run_rojo(monkeypatch, mails):
    """A.6 es la red que reemplaza al `ILIKE '%cancel%'`: una reserva `'cancelled_x'` NO es
    cancelación para el predicado exacto (el paso 8 le escribiría `updated_at` y el paso 9 la
    contaría en el aforo), así que el run queda rojo y el correo la nombra con su conteo."""
    _psql_falso(monkeypatch, _ctx(a6=[["cancelled_x", "7"]]))

    assert men.main() == men.EXIT_DIAGNOSTICO
    html = mails[0][1]
    assert "A.6 variantes de cancelación que el predicado no conoce: 1 fila(s)" in html
    assert "🔴 rojo (exit 9)" in html
    assert "cancelled_x" in html and ">7<" in html        # la fila viaja al correo


# ══ Paso 11: retención de la bandeja in-app (opt-in por GRANT) ══════════════════════════════
# Es la ÚNICA limpieza que faltaba (2026-10-26): los tokens de reset vencidos los borra el paso 10,
# las sesiones/refresh tokens NO existen (la sesión es un JWT sin tabla) y los usuarios que nunca
# confirman el registro los aparta el paso 4 (`rechazado`/`activo=false`), no los borra.
def test_cr_puede_purgar_inapp_exige_t_y_nunca_asume_el_permiso():
    """La sonda del rol es la única fuente: `t`/`true`/`on`/`1` habilitan; todo lo demás, no."""
    for crudo in ("t", "T", " true\n", "on", "1", "  t  "):
        assert men.puede_purgar_inapp(crudo) is True
    for crudo in ("", "   ", None, "f", "false", "0", "ff", "on!", "permission denied"):
        assert men.puede_purgar_inapp(crudo) is False


def test_cs_sin_grant_el_paso_11_no_existe_ni_se_lee_la_tabla(monkeypatch, mails, capsys):
    """Sin GRANT no hay 4ª transacción y NO se intenta el `SELECT`: un `permission denied` sería
    exit 3 y cortaría el run ANTES de aplicar las otras tres (por eso la sonda va primero)."""
    rastro = _psql_falso(monkeypatch, _ctx())            # `inapp_permiso` default = "f"

    assert men.main() == men.EXIT_OK
    assert len(rastro["scripts"]) == 3                   # las de siempre: nada cambió en PROD
    assert not any("_maint_retencion" in s for s in rastro["scripts"])
    assert not any("FROM notificaciones " in sql for sql in rastro["sql"])
    salida = capsys.readouterr().out
    assert "paso 11 OMITIDO" in salida and "retencion=0" in salida
    assert mails == []                                   # verde: sólo log, como siempre


def test_ct_con_grant_el_paso_11_es_la_cuarta_transaccion_con_su_tope_y_su_filtro(monkeypatch,
                                                                                  mails):
    """Con el GRANT: 4ª transacción, guarda propia (`MAX_PURGA_INAPP`) y **sólo** `notificaciones`
    (la bandeja in-app), con su filtro por antigüedad."""
    monkeypatch.setenv("DRY_RUN", "0")
    rastro = _psql_falso(monkeypatch, _ctx(inapp_permiso="t", despues="vacio",
                                           notificaciones_inapp=_notif_inapp(3),
                                           script_out_retencion=script_out_retencion(3)))

    assert men.main() == men.EXIT_OK
    a, _, _, d = rastro["scripts"]                        # las 4, en orden
    assert a.rstrip().endswith("COMMIT;") and "MAX_CAMBIOS" in a
    assert d.rstrip().endswith("COMMIT;") and "MAX_PURGA_INAPP=2000" in d
    assert d.count("DELETE FROM") == 1 and "DELETE FROM notificaciones\n" in d
    assert "interval '365 days'" in d                    # retención por default
    assert "UPDATE" not in d and "password_reset_tokens" not in d
    assert "notificaciones_enviadas" not in d            # la del paso 10 es otra tabla
    assert "paso 11 · retención in-app" in d
    assert mails == []


def test_cu_dry_run_la_retencion_termina_en_rollback_y_sin_guarda(monkeypatch, mails):
    """En DRY-RUN el `DELETE` corre igual y se deshace: el número que va al correo es el real."""
    rastro = _psql_falso(monkeypatch, _ctx(inapp_permiso="t", notificaciones_inapp=_notif_inapp(2),
                                           script_out_retencion=script_out_retencion(2)))

    assert men.main() == men.EXIT_OK
    retencion = rastro["scripts"][3]
    assert retencion.rstrip().endswith("ROLLBACK;")
    assert "GUARDA DE VOLUMEN" not in retencion          # en DRY-RUN ninguna guarda viaja
    assert mails == []


def test_cv_dry_run_la_retencion_por_encima_del_tope_informa_exit_6(monkeypatch, mails):
    """La guarda del paso 11 no aborta en DRY-RUN: informa (lista completa) y deja el run rojo."""
    _psql_falso(monkeypatch, _ctx(inapp_permiso="t", notificaciones_inapp=_notif_inapp(3),
                                  script_out_retencion=script_out_retencion(2001)))

    assert men.main() == men.EXIT_GUARDA
    asunto, html = mails[0]
    assert asunto.startswith("[ALERTA] Mantenimiento PROD: excede MAX_PURGA_INAPP (2001 > 2000)")
    assert "Retención in-app (paso 11)" in html
    assert html.count("<tr>") == 3                       # las 3 filas de la lista, completas
    assert "4 transacciones" in html


def test_cw_el_correo_dice_que_el_paso_11_se_omitio_y_cuantas_transacciones_corrieron(
        monkeypatch, mails):
    """Con un rojo cualquiera sale el correo: ahí se ve el aviso del paso omitido y el título con
    3. Un bloque vacío sin explicación se leería como "la bandeja ya está limpia"."""
    _psql_falso(monkeypatch, _ctx(dup_rut=[["12345678-9", "2"]]))

    assert men.main() == men.EXIT_INTEGRIDAD
    html = mails[0][1]
    assert "3 transacciones" in html and "4 transacciones" not in html
    assert "paso 11 OMITIDO" in html and "GRANT de la Fase 11" in html
    assert "Retención in-app (paso 11)" in html


def test_cx_consultas_retencion_respeta_el_permiso_y_la_retencion_configurada():
    cfg = {"dias_purga_inapp": 90}
    assert men.consultas_retencion(cfg, False) == []     # sin permiso ni se arma la consulta
    (consulta,) = men.consultas_retencion(cfg, True)
    assert consulta["clave"] == "notificaciones_inapp"
    assert "interval '90 days'" in consulta["sql"]
    assert "FROM notificaciones " in consulta["sql"]
    assert "password_reset_tokens" not in consulta["sql"]
    assert consulta["cabeceras"] == ("id", "alumno_id", "tipo", "leida", "creada")


@pytest.mark.parametrize("var,valor", [("MAX_PURGA_INAPP", "0"), ("MAX_PURGA_INAPP", "dos mil"),
                                       ("MAX_PURGA_INAPP", "1; DROP TABLE notificaciones--"),
                                       ("DIAS_PURGA_INAPP", "0"), ("DIAS_PURGA_INAPP", "3651")])
def test_cy_tope_y_retencion_del_paso_11_invalidos_exit_2(var, valor, monkeypatch, mails):
    """Mismos criterios que los otros topes: se valida ANTES de tocar la base (exit 2)."""
    monkeypatch.setenv(var, valor)
    rastro = _psql_falso(monkeypatch, _ctx())

    assert men.main() == men.EXIT_CONFIG
    assert rastro["sql"] == [] and rastro["scripts"] == []
    assert var in mails[0][0]


def test_cz_los_defaults_del_paso_11_son_2000_y_365(monkeypatch):
    cfg = men.leer_config()
    assert (cfg["max_purga_inapp"], cfg["dias_purga_inapp"]) == (2000, 365)

    monkeypatch.setenv("MAX_PURGA_INAPP", "500")
    monkeypatch.setenv("DIAS_PURGA_INAPP", "730")
    cfg = men.leer_config()
    assert (cfg["max_purga_inapp"], cfg["dias_purga_inapp"]) == (500, 730)


# ── A.7: notificaciones por correo fallidas (ventana de 24 h) ─────────────────
def _a7(enviadas: int, fallidos: int, simuladas: int = 0, desconocidos: int = 0,
        excluidas: int = 0) -> tuple:
    """Las 6 cifras de la ventana tal como las devuelve `psql -tA`: enviadas, fallidas, simuladas,
    desconocidas, registradas y excluidas (el orden de `sql_notif_fallidas()`). Los `simulado` y las
    `excluidas` existen de verdad (`email_service.ESTADO_SIMULADO`, modo prueba; y los 496 usuarios
    `@example.com` de PROD): es lo que hay hoy en las dos bases."""
    return (str(enviadas), str(fallidos), str(simuladas), str(desconocidos),
            str(enviadas + fallidos + simuladas + desconocidos), str(excluidas))


def _fallidas(n: int) -> list:
    """Filas de la lista de A.7: id, alumno_id, tipo, enviada, error."""
    return [[str(900 + i), "7", "vencimiento", "2026-10-26 09:00",
             "SMTPRecipientsRefused: 550 mailbox unavailable"] for i in range(n)]


@pytest.mark.parametrize("intentos,fallidos,umbral,suficiente,excede", [
    (0, 0, 10, False, False),     # sin intentos no hay razón que evaluar
    (4, 4, 10, False, False),     # 100%, pero muestra chica: el % es ruido
    (5, 0, 10, True, False),      # justo el mínimo de intentos, ninguna falla
    (20, 1, 10, True, False),     # 5% < 10%
    (100, 9, 10, True, False),    # 9% < 10% (el entero no redondea hacia arriba)
    (10, 1, 10, True, True),      # exactamente el umbral ⇒ avisa (es `>=`, no `>`)
    (5, 1, 10, True, True),       # 20% con el mínimo de intentos
    (100, 4, 5, True, False),     # 4% < 5%: el umbral es configurable
    (100, 5, 5, True, True),      # 5% justo con umbral 5%
])
def test_da_a7_decide_por_volumen_y_por_umbral_en_enteros(intentos, fallidos, umbral, suficiente,
                                                          excede):
    """Las dos condiciones son obligatorias y la comparación es en ENTEROS (`fallidos*100 >=
    intentos*umbral`), igual que `guarda_vencidos()`: sin floats no hay 9.999999 que se lea como
    10. El `pct` del dict es sólo para mostrar y no interviene en la decisión."""
    ev = men.evaluar_notif_fallidas(intentos, fallidos, umbral)

    assert (ev["suficiente"], ev["excede"]) == (suficiente, excede)
    assert (ev["intentos"], ev["fallidos"]) == (intentos, fallidos)
    assert ev["pct"] == (round(fallidos * 100.0 / intentos, 1) if intentos else 0.0)


def test_db_a7_por_encima_del_umbral_es_exit_9_con_la_lista_en_el_mail(monkeypatch, mails,
                                                                       capsys):
    """2 de 12 (16.7%) con umbral 10% ⇒ hallazgo rojo: exit 9 y correo, SIN abortar la escritura
    (las 3 transacciones corren igual, como en la integridad). El mail trae qué falló y el error."""
    rastro = _psql_falso(monkeypatch, _ctx(notif_fallidas=_a7(10, 2),
                                           notif_fallidas_lista=_fallidas(2)))

    assert men.main() == men.EXIT_DIAGNOSTICO
    asunto, html = mails[0]
    assert asunto.startswith("[ALERTA] Mantenimiento PROD: los chequeos nuevos encontraron 1")
    assert "A.7 notificaciones por correo fallidas (últimas 24 h)" in html
    assert "10 enviada(s) y 2 fallida(s) de 12 intento(s) (16.7%) — umbral 10%" in html
    assert "550 mailbox unavailable" in html and "🔴 rojo (exit 9)" in html
    assert len(rastro["scripts"]) == 3                # las 3 transacciones corrieron igual
    out = capsys.readouterr().out
    assert "ROJO (A.7)" in out and "2 de 12 (16.7%)" in out


def test_dc_a7_muestra_chica_es_informativa_y_no_pone_el_run_rojo(monkeypatch, mails):
    """Con menos de `NOTIF_FALLIDAS_MIN_ENVIOS` envíos el % no significa nada: 2 de 3 es 66.7% y
    NO es alerta. La regla del correo es "correo = algo que revisar": llenarlo de ruido le enseña
    al admin a ignorarlo, y la muestra chica es el caso normal de un box de este tamaño."""
    _psql_falso(monkeypatch, _ctx(notif_fallidas=_a7(1, 2), notif_fallidas_lista=_fallidas(2)))

    assert men.main() == men.EXIT_OK
    assert mails == []
    salida = men.detecciones(URL, men.leer_config())
    assert salida["hallazgos"] == []
    assert any(i.startswith("A.7") and "muestra menor a 5" in i for i in salida["informes"])


def test_dd_a7_sin_registros_el_informe_lo_dice_y_el_run_sigue_verde(monkeypatch, mails):
    """0 registradas en 24 h no es un hallazgo (puede que no hubiera nada que mandar), pero el
    informe lo dice: un bloque vacío se leería como "todo bien" sin haber mirado nada."""
    _psql_falso(monkeypatch, _ctx())          # default: ("0", "0", "0", "0")

    assert men.main() == men.EXIT_OK
    assert mails == []
    salida = men.detecciones(URL, men.leer_config())
    assert salida["hallazgos"] == []
    assert any(i.startswith("A.7") and "0 registradas" in i for i in salida["informes"])
    assert salida["notif"] == {"intentos": 0, "fallidos": 0, "suficiente": False, "excede": False,
                               "pct": 0.0}


def test_de_a7_estado_desconocido_se_informa_sin_cambiar_el_exit(monkeypatch, mails):
    """Misma regla que A.6: un `estado` que el código no escribe se VE (es un registro de envíos
    en el que no se puede confiar) pero no es un hallazgo por sí solo: `fallidos` cuenta EXACTO
    `'fallido'`, así que un valor nuevo no se esconde dentro del conteo."""
    _psql_falso(monkeypatch, _ctx(notif_fallidas=_a7(9, 0, 0, 1)))

    assert men.main() == men.EXIT_OK
    salida = men.detecciones(URL, men.leer_config())
    assert salida["hallazgos"] == []
    informe = next(i for i in salida["informes"] if i.startswith("A.7"))
    assert "9 enviada(s) y 0 fallida(s) de 9 intento(s) (0.0%)" in informe
    assert "1 con un `estado` desconocido" in informe


def test_df_a7_el_umbral_es_configurable_por_env(monkeypatch, mails):
    """1 de 20 intentos es 5%: verde con el default (10%) y rojo con `NOTIF_FALLIDAS_PCT=5`."""
    _psql_falso(monkeypatch, _ctx(notif_fallidas=_a7(19, 1), notif_fallidas_lista=_fallidas(1)))
    assert men.main() == men.EXIT_OK

    monkeypatch.setenv("NOTIF_FALLIDAS_PCT", "5")
    _psql_falso(monkeypatch, _ctx(notif_fallidas=_a7(19, 1), notif_fallidas_lista=_fallidas(1)))
    assert men.main() == men.EXIT_DIAGNOSTICO
    assert "supera NOTIF_FALLIDAS_PCT=5%" in mails[0][1]


def test_dg_a7_la_lista_se_lee_solo_si_hay_fallidas(monkeypatch):
    """Una consulta menos en el caso normal (casi todas las corridas): sin fallidas no se lee la
    lista, y con fallidas SÍ (si no, el correo no podría decir cuál falló ni por qué)."""
    rastro = _psql_falso(monkeypatch, _ctx())
    men.main()
    assert not any("ORDER BY n.fecha_envio DESC" in s for s in rastro["sql"])

    rastro = _psql_falso(monkeypatch,
                         _ctx(notif_fallidas=_a7(19, 1), notif_fallidas_lista=_fallidas(1)))
    men.main()
    (lista,) = [s for s in rastro["sql"] if "ORDER BY n.fecha_envio DESC" in s]
    assert "n.estado = 'fallido'" in lista and "interval '24 hours'" in lista
    assert "FROM notificaciones_enviadas n " in lista     # la tabla de ENVIADAS, no la bandeja
    assert "detalle_error" in lista


def test_dh_a7_el_bloque_dice_cuantas_filas_se_muestran(monkeypatch, mails):
    """`n` es el conteo REAL de fallidas (40) y `mostradas` lo que entró por `LIMITE_LISTA` (3):
    el correo dice "mostrando 3 de 40" para que el tope no se lea como el tamaño del problema."""
    _psql_falso(monkeypatch, _ctx(notif_fallidas=_a7(60, 40),
                                  notif_fallidas_lista=_fallidas(3)))

    assert men.main() == men.EXIT_DIAGNOSTICO
    html = mails[0][1]
    assert "40 de 100 (40.0%)" in html
    assert "40 fila(s) (mostrando 3 de 40)" in html


@pytest.mark.parametrize("valor", ["0", "101", "diez", "10; DROP TABLE notificaciones--"])
def test_di_a7_umbral_invalido_exit_2_sin_tocar_la_base(valor, monkeypatch, mails):
    """Mismos criterios que los otros números: rango (1..100) y entero, validados ANTES de leer
    ni escribir nada. Un texto que llegue al SQL es el riesgo que `_entero()` corta acá."""
    monkeypatch.setenv("NOTIF_FALLIDAS_PCT", valor)
    rastro = _psql_falso(monkeypatch, _ctx())

    assert men.main() == men.EXIT_CONFIG
    assert rastro["sql"] == [] and rastro["scripts"] == []
    assert "NOTIF_FALLIDAS_PCT" in mails[0][0]


def test_dj_a7_defaults_10_por_ciento_y_minimo_5_envios(monkeypatch):
    """El umbral es configurable; el mínimo de envíos es una CONSTANTE a propósito (no hay caso de
    negocio para bajarlo a 1 y volver a llenar el correo de ruido)."""
    assert (men.NOTIF_FALLIDAS_PCT_DEFECTO, men.NOTIF_FALLIDAS_MIN_ENVIOS) == (10, 5)
    assert men.leer_config()["notif_fallidas_pct"] == 10

    monkeypatch.setenv("NOTIF_FALLIDAS_PCT", "25")
    assert men.leer_config()["notif_fallidas_pct"] == 25


def test_dk_a7_el_log_dice_las_cifras_aunque_el_run_quede_verde(monkeypatch, capsys):
    """La pregunta "¿el correo está fallando?" se contesta en la primera pantalla del run: el log
    lleva las cifras de la ventana en TODAS las corridas, no sólo cuando hay hallazgo (y cuando la
    muestra es chica lo dice, para que un 0% no se confunda con "todo bien")."""
    _psql_falso(monkeypatch, _ctx(notif_fallidas=_a7(29, 1)))
    assert men.main() == men.EXIT_OK
    out = capsys.readouterr().out
    assert "A.7 notificaciones por correo 24 h: 30 intento(s) reales, 1 fallida(s) (3.3%)" in out
    assert "umbral NOTIF_FALLIDAS_PCT=10%" in out

    _psql_falso(monkeypatch, _ctx(notif_fallidas=_a7(3, 0)))
    assert men.main() == men.EXIT_OK
    out = capsys.readouterr().out
    assert "muestra < 5 intentos: no se evalúa el umbral" in out


def test_dl_a7_los_simulados_no_cuentan_como_intentos(monkeypatch, mails):
    """`simulado` es un estado REAL —el modo prueba de `email_service`, donde el correo NO sale y
    la fila se registra igual— y es lo que hay hoy en TEST. Si contara en el denominador, un box en
    modo prueba con el SMTP roto se vería como "todo bien"; y no puede contarse como "desconocido"
    (esa falsa alarma apareció recién al validar el SQL contra la base de TEST)."""
    _psql_falso(monkeypatch, _ctx(notif_fallidas=_a7(0, 0, 35)))

    assert men.main() == men.EXIT_OK
    salida = men.detecciones(URL, men.leer_config())
    assert salida["hallazgos"] == []
    informe = next(i for i in salida["informes"] if i.startswith("A.7"))
    assert "35 simulada(s) y 0 intento(s) reales" in informe
    assert "desconocido" not in informe            # `simulado` está en ESTADOS_ENVIO

    # 2 de 10 intentos (20%) con 30 simulados de fondo: el % se mide sobre los intentos reales,
    # así que los simulados no lo diluyen hacia abajo.
    _psql_falso(monkeypatch, _ctx(notif_fallidas=_a7(8, 2, 30),
                                  notif_fallidas_lista=_fallidas(2)))

    assert men.main() == men.EXIT_DIAGNOSTICO
    html = mails[0][1]
    assert "2 de 10 (20.0%)" in html
    assert "30 simulada(s) en modo prueba (no son intentos de envío)" in html


def test_dm_a7_excluye_los_destinatarios_de_demo_y_lo_informa(monkeypatch, mails):
    """`example.com` es un dominio RESERVADO por la RFC 2606 (no recibe correo nunca) y ahí apunta
    todo lo sintético: en PROD **496 de los 511 `usuarios` son `@example.com`**. Si A.7 los contara
    quedaría rojo para siempre después de cada seed —el 26/10/2026 daba 166 fallidas de 305
    intentos, TODAS de `demo.prod.anual.N@example.com`— y taparía un SMTP roto de verdad. Se
    excluyen del cálculo y se informan (nunca en silencio)."""
    _psql_falso(monkeypatch, _ctx(notif_fallidas=_a7(139, 0, 0, 0, 166)))

    assert men.main() == men.EXIT_OK
    assert mails == []
    salida = men.detecciones(URL, men.leer_config())
    informe = next(i for i in salida["informes"] if i.startswith("A.7"))
    assert "139 enviada(s) y 0 fallida(s) de 139 intento(s)" in informe
    assert "166 excluida(s) por ser de demo/dominio reservado" in informe

    # El SQL los deja afuera y la lista del correo usa el MISMO predicado: una falla de demo no
    # puede colarse en el mail ni inflar el %.
    cfg = men.leer_config()
    for sql in (men.sql_notif_fallidas(cfg), men.sql_notif_fallidas_lista(cfg)):
        assert "'%@example.com'" in sql and "'%@example.net'" in sql and "'%@example.org'" in sql
        assert "NOT LIKE" in sql
        assert "demo.prod.%@example.com" in sql        # PROD_PERMITIDOS por defecto
        assert "LEFT JOIN usuarios" in sql             # el correo del alumno, no sólo el snapshot






