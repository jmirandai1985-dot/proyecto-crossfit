"""
Configuración de la aplicación
Carga variables de entorno desde el archivo .env
"""
from pydantic_settings import BaseSettings
from typing import List
from urllib.parse import urlsplit


import logging
import os

# ── Entorno: FAIL-SAFE ──────────────────────────────────────────────────────
# `.env` (PROD) SOLO con ENVIRONMENT=production EXPLÍCITO. Cualquier otro valor
# (o ninguno) carga `.env.test`.
# Motivo: antes el default era `.env`, así que un proceso que no declaraba su
# entorno terminaba operando sobre PRODUCCIÓN sin quererlo (incidente 2026-09-26:
# un script de diagnóstico consultó PROD sólo por no tener ENVIRONMENT definido).
# Los caminos de PROD declaran su entorno explícitamente: render.yaml
# (ENVIRONMENT=production) y docker-compose.prod.yml; los de TEST también
# (docker-compose.yml, _run_tests_orchestrator.py, run_setup_test_db.py).
_ENVIRONMENT = (os.getenv("ENVIRONMENT") or "").strip().lower()


class Settings(BaseSettings):
    """
    Configuración de la aplicación usando Pydantic Settings
    Lee automáticamente las variables de entorno desde .env
    Si ENVIRONMENT=test, carga .env.test en vez de .env
    """

    # Información de la aplicación
    APP_NAME: str = "Box CrossFit Platform"
    APP_VERSION: str = "1.0.0"
    # DEBUG: default SEGURO en código (False). En desarrollo se sobrescribe
    # explícitamente a True en backend/.env y .env.test. NUNCA dejarlo True en
    # un entorno de producción real.
    DEBUG: bool = False

    # Base de datos PostgreSQL (Neon)
    DATABASE_URL: str = "postgresql://user:pass@localhost/dbname"

    # URL SIN pooler (host directo, sin "-pooler"): SOLO para comandos de
    # migración Alembic (necesita conexión directa para DDL/Alter). El runtime
    # (FastAPI + n8n) usa DATABASE_URL (pooler). Se deriva de DATABASE_URL.
    DIRECT_URL: str = ""

    # Seguridad JWT
    # La clave se lee del entorno (.env): JWT_SECRET_KEY o SECRET_KEY (legacy).
    # Nunca usar placeholders hardcodeados (ver normalización abajo).
    JWT_SECRET_KEY: str = ""
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 60

    # SECRET_KEY legacy (alias de JWT_SECRET_KEY; se normaliza al final)
    SECRET_KEY: str = ""

    # CORS / Frontend
    # ⚠️ PRODUCCIÓN REAL: FRONTEND_URL, BACKEND_PUBLIC_URL y CORS_ORIGINS se
    #    inyectan como variables de entorno de la plataforma (Render/Railway/Fly)
    #    con los dominios públicos reales. Pydantic BaseSettings da prioridad a
    #    las env vars del SO, así que acá solo viven defaults de desarrollo.
    FRONTEND_URL: str = "http://localhost:5173"

    # Monitoreo de errores (Sentry) — DSN opcional. Si está vacío, no se envía.
    SENTRY_DSN: str = ""

    # CORS - Dominios permitidos (env var de la plataforma en producción).
    CORS_ORIGINS: str = "http://localhost:5173,http://localhost:3000"

    # Configuración de archivos (vouchers)
    UPLOAD_DIR: str = "./uploads/vouchers"
    MAX_UPLOAD_SIZE_MB: int = 5

    # ── Almacenamiento de archivos (app/services/storage.py) ─────────────────
    # "local" (dev y TEST): disco (app/private_uploads y app/static/uploads).
    # "r2" (PROD): Cloudflare R2. El disco del contenedor de Render es EFÍMERO:
    # sin esto, cada deploy borraba los comprobantes, certificados e imágenes.
    # Default "local" a propósito: un entorno que no declare el backend sigue
    # funcionando igual que antes (nunca escribe a R2 por accidente).
    STORAGE_BACKEND: str = "local"
    # Bucket PROPIO de los archivos subidos por la app (distinto del de backups:
    # no compartir credenciales ni bucket con `box-crossfit-backups`).
    STORAGE_R2_ENDPOINT: str = ""
    STORAGE_R2_BUCKET: str = ""
    # Bucket PÚBLICO (imágenes del Bazar). Cloudflare expone el bucket COMPLETO
    # (r2.dev o dominio propio): no se puede hacer público sólo un prefijo, así que
    # los privados viven en STORAGE_R2_BUCKET (sin acceso público) y las imágenes en
    # este. Si queda vacío, se usa el mismo bucket (para dev/TEST: nunca en PROD,
    # ahí el voucher sería público).
    STORAGE_R2_PUBLIC_BUCKET: str = ""
    STORAGE_R2_ACCESS_KEY_ID: str = ""
    STORAGE_R2_SECRET_ACCESS_KEY: str = ""
    # URL pública del bucket público (el dominio r2.dev o el dominio propio). Con
    # esto se arma la URL de la imagen de un producto (la BD guarda la URL absoluta).
    STORAGE_R2_PUBLIC_BASE_URL: str = ""

    # Gmail SMTP (correos reales)
    GMAIL_SMTP_USER: str = ""
    GMAIL_SMTP_APP_PASSWORD: str = ""

    # Modo de envío de correos: "real" (por defecto) o "noop" (modo prueba).
    # En "noop" `email_service._enviar` NO abre SMTP y registra el intento como
    # `simulado` en notificaciones_enviadas: sirve para tests y para probar flujos
    # sin mandar correo a nadie. El default es "real" a propósito: un modo prueba
    # olvidado en PROD sería peor que un test que manda un correo de más.
    EMAIL_MODO: str = "real"

    # Interruptor ÚNICO de los jobs que corren SOLOS: el APScheduler de
    # `app/services/scheduler.py` (clases, 5 alertas de email, cierre de mes,
    # reentrenamiento de churn, promociones de referidos) y la generación de
    # clases del startup de `app/main.py`.
    # Default True a propósito: PRODUCCIÓN no cambia. En TEST va en `false`
    # (backend/.env.test) porque desde la Fase 3 de la migración su BD es un
    # ESPEJO de PROD con datos reales: un job disparado sin que nadie lo pida
    # altera la copia (clases nuevas, cierres de mes, filas en
    # notificaciones_enviadas) y arruina las comparaciones contra PROD.
    # Los correos ya estaban a salvo igual (doble candado EMAIL_MODO=noop +
    # fail-safe fuera de producción); esto apaga el resto de la cadena.
    SCHEDULER_ENABLED: bool = True

    # Cron Jobs de Render: API key para los endpoints de automatizacion que la usan
    # (`kpis_populate.py`, `ml.py`, `notificaciones_enviadas.py`). Se envia en el header
    # `X-N8N-API-Key` (nombre del header, se mantiene por compatibilidad con los Cron
    # Jobs ya desplegados) y se compara con secrets.compare_digest. OJO: desde 2026-10-02
    # ya NO existe `POST /api/v1/asistencia/n8n/evaluar-mes` (lo reemplazo el job
    # `cierre_mes` del scheduler interno), asi que esta key no autentica ningun webhook
    # de asistencia.
    #
    # NOMBRE CANONICO (2026-11-18): `CRON_API_KEY`. El proyecto ya no usa n8n (se migro a
    # Cron Jobs de Render), asi que el nombre viejo quedo solo como alias legacy abajo.
    # Switch sin downtime: definir `CRON_API_KEY` (mismo valor) en Render y redesplegar;
    # recien despues se puede borrar `N8N_API_KEY`.
    CRON_API_KEY: str = ""

    # LEGACY / DEPRECADO (2026-11-18): nombre que tenia la key cuando el proyecto usaba
    # n8n. `automation_api_key` lo sigue leyendo como fallback para que actualizar Render
    # y desplegar el backend NO tengan que ser simultaneos. Si solo esta definido este,
    # el arranque loguea un WARNING (ver guarda al final del modulo).
    N8N_API_KEY: str = ""

    # ── Dueño del sistema (`GET/PUT /api/v1/cobro-sistema/config`, pagos) ────
    # IDs de `usuarios.id` con el permiso de DUEÑO DEL SISTEMA (la mensualidad
    # que cada box le paga a Jebbus). No es un rol de la BD: es una lista de
    # ids separados por coma que se configura en las variables de entorno
    # (Render). VACÍO = nadie pasa (`get_dueno_sistema` responde 403): es
    # fail-closed a propósito.
    SISTEMA_DUENO_USUARIO_IDS: str = ""

    # Reactivación (correo "sin plan"): secret para firmar tokens HMAC del opt-out.
    # Generar con: openssl rand -hex 32
    REACTIVACION_OPT_OUT_SECRET: str = ""

    # URL base del BACKEND para links dentro de correos (p.ej. el opt-out de
    # reactivación vive en el backend, no en el frontend).
    # ⚠️ En producción real este valor se inyecta como env var de la plataforma
    #    (URL pública del API); el default localhost es solo para desarrollo.
    BACKEND_PUBLIC_URL: str = "http://localhost:8000"

    # Contrasena de los usuarios de PRUEBA (admin@test.com, alumno@test.com, el seed
    # 999/1000/1001 y los alumnos de carga de k6). Auditoria 4.1 (2026-10-29): el valor
    # estaba LITERAL en 8 archivos versionados (y era la misma clave en todos), asi que
    # cualquiera con el repo podia entrar a esas cuentas de TEST; si ese hash se copiaba
    # a otra base, la clave ya era publica.
    # Ahora vive en `backend/.env.test` (gitignored) o en una env var del proceso. Los
    # scripts la LEEN y abortan si falta; los tests la LEEN y generan una al azar cuando
    # crean su usuario. Vacio = no configurada (el default es no tener default).
    TEST_SEED_PASSWORD: str = ""

    # ── Pagos online: Mercado Pago Checkout Pro (migración 067) ─────────────
    # Credenciales SOLO por entorno (nunca en el repo). Ver docs/DISENO_PAGOS_MERCADOPAGO.md §9.
    #   MERCADOPAGO_HABILITADO=false  ⇒ el botón no se muestra y los POST de pago
    #     responden 503: la rama se puede mergear y desplegar sin encender nada.
    #   MERCADOPAGO_MODO=test         ⇒ se usa `sandbox_init_point` de la preferencia.
    #   MERCADOPAGO_WEBHOOK_SECRET    ⇒ secreto del webhook (distinto del access token).
    #     Vacío = el webhook responde 503 (fail-closed), nunca "aceptar sin firma".
    #   MERCADOPAGO_BACK_URL_BASE     ⇒ base del botón "volver" (default: FRONTEND_URL).
    MERCADOPAGO_HABILITADO: bool = False
    MERCADOPAGO_MODO: str = "test"
    MERCADOPAGO_ACCESS_TOKEN: str = ""
    MERCADOPAGO_PUBLIC_KEY: str = ""
    MERCADOPAGO_WEBHOOK_SECRET: str = ""
    MERCADOPAGO_BACK_URL_BASE: str = ""
    MERCADOPAGO_NOTIFICATION_URL: str = ""
    # Email del payer en modo test/sandbox (el test buyer de MP). En producción
    # se ignora y se usa el correo real del alumno: mezclar un correo real con
    # un collector de prueba rompe el checkout de MP.
    MERCADOPAGO_TEST_BUYER_EMAIL: str = ""

    # ── Cobro automático (suscripción recurrente / preapproval) ──────────────
    # APAGADO por defecto (decisión de negocio 2026-11-26): `POST /pagos/suscripcion`
    # crea un `preapproval` con el que MP le cobra SOLO todos los meses. La ruta y el
    # código se conservan, pero no se ofrecen hasta que el negocio lo habilite
    # explícitamente con `MP_SUSCRIPCION_RECURRENTE_HABILITADA=true`.
    # El pago único (`/pagos/membresia`) NO depende de esta bandera.
    MP_SUSCRIPCION_RECURRENTE_HABILITADA: bool = False

    @property
    def automation_api_key(self) -> str:
        """La key que valida los endpoints de automatizacion (KPIs/ML/segmentacion).

        `CRON_API_KEY` si esta definida (nombre canonico: la usan los Cron Jobs de
        Render), si no el alias legacy `N8N_API_KEY` (nombre de cuando el proyecto
        usaba n8n). Una sola definicion para los dos verificadores del backend
        (`kpis_populate._verificar_api_key_n8n` y `ml._verificar_api_key_n8n`).
        """
        return self.CRON_API_KEY or self.N8N_API_KEY

    @property
    def cors_origins_list(self) -> List[str]:
        """
        Convierte la cadena de CORS_ORIGINS en una lista
        """
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",")]

    class Config:
        """
        Configuración de Pydantic Settings
        FAIL-SAFE: `.env` (PROD) sólo con ENVIRONMENT=production; si no, `.env.test`.
        extra='ignore': tolera variables del .env que no están declaradas
        (p.ej. DATABASE_URL_PROD) sin romper la carga de settings.
        """
        env_file = ".env" if _ENVIRONMENT == "production" else ".env.test"
        env_file_encoding = "utf-8"
        case_sensitive = True
        extra = "ignore"


if _ENVIRONMENT not in ("production", "test"):
    # Aviso fuerte y visible (no aborta: preferimos un default seguro + warning
    # antes que romper el arranque). Sin ENVIRONMENT definido ⇒ se asume TEST.
    logging.getLogger("app.core.config").warning(
        "[config] ENVIRONMENT=%r no reconocido: se asume TEST (se carga .env.test). "
        "Para trabajar contra producción define ENVIRONMENT=production explícitamente.",
        os.getenv("ENVIRONMENT"))


# Instancia global de configuración
# Se carga automáticamente desde .env al importar este módulo
settings = Settings()


# ── Guarda de arranque: la BD cargada tiene que ser la del ENVIRONMENT ────────
# POR QUÉ EXISTE (incidente 2026-11-18): un `.env.test` que quedó apuntando a la
# base de PRODUCCIÓN hizo que mutation testing + E2E consumieran la cuota entera de
# la cuenta de Neon y bloquearan PROD ("Your account or project has exceeded the
# quota"). `_ENVIRONMENT` ya elegía QUÉ archivo cargar, pero nadie verificaba que el
# HOST cargado correspondiera a ese entorno. Esto se valida en el arranque: si no
# coincide, se aborta con un mensaje claro en vez de escribir (o testear) sobre la
# base equivocada.
#
# Reglas (fail-closed; se evalúan sobre DATABASE_URL y DIRECT_URL):
#   * ENVIRONMENT != production y el host es de PROD  → aborta.
#   * ENVIRONMENT == production y el host es de TEST  → aborta.
# Un host DESCONOCIDO no aborta (Postgres de docker, localhost, una rama nueva que
# todavía no está en la topología): sólo se comparan los endpoints conocidos de
# `TEST_BRANCH_IDS` / `PROD_BRANCH_IDS`. La llamada está al final del módulo, porque
# esas tuplas se definen más abajo.
def _host_de_url(url: str) -> str:
    """Hostname en minúsculas de una URL de conexión ('' si no se puede parsear)."""
    try:
        return (urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return ""


def _endpoint_conocido(host: str, endpoints) -> bool:
    """True si el host contiene alguno de los ids de endpoint (pooler incluido)."""
    return any(endpoint in host for endpoint in endpoints)


def _verificar_entorno_db(entorno: str = None) -> None:
    """Aborta el arranque si la BD cargada no corresponde al ENVIRONMENT activo."""
    entorno = (_ENVIRONMENT if entorno is None else entorno) or ""
    es_prod = entorno == "production"
    for nombre in ("DATABASE_URL", "DIRECT_URL"):
        host = _host_de_url(getattr(settings, nombre, "") or "")
        if not host:
            continue
        if es_prod and es_url_postgres_local(getattr(settings, nombre, "") or ""):
            raise RuntimeError(
                f"[config] {nombre} apunta al Postgres LOCAL de "
                "docker-compose.local.yml con ENVIRONMENT=production. "
                "Abortando: un proceso de PRODUCCION no puede escribir en la "
                "base local de TEST.")
        if not es_prod and _endpoint_conocido(host, PROD_BRANCH_IDS):
            raise RuntimeError(
                f"[config] {nombre} apunta a la base de PRODUCCION ({host}) con "
                f"ENVIRONMENT={entorno or 'sin definir'} (se esperaba TEST). "
                "Abortando para no escribir ni consumir cuota de la base real: "
                "corregi backend/.env.test, o exporta ENVIRONMENT=production si "
                "de verdad queres operar sobre PROD.")
        if es_prod and _endpoint_conocido(host, TEST_BRANCH_IDS):
            raise RuntimeError(
                f"[config] {nombre} apunta a la base de TEST ({host}) con "
                "ENVIRONMENT=production. Abortando: un proceso de PRODUCCION no "
                "puede escribir en TEST.")


def _avisar_api_key_legacy() -> None:
    """WARNING si la automatización depende sólo del nombre viejo `N8N_API_KEY`."""
    if settings.N8N_API_KEY and not settings.CRON_API_KEY:
        logging.getLogger("app.core.config").warning(
            "[config] N8N_API_KEY esta deprecada: define CRON_API_KEY (mismo valor) "
            "en este entorno y en Render, y despues borra N8N_API_KEY.")


# ── Normalización de la clave JWT ────────────────────────────────────────────
# Prioridad 1: JWT_SECRET_KEY (definida en .env)
# Prioridad 2: SECRET_KEY (variable legacy, misma clave)
# Si ninguna está definida, security.py lanza error al firmar (sin secretos hardcodeados).
if not settings.JWT_SECRET_KEY:
    settings.JWT_SECRET_KEY = settings.SECRET_KEY


# ── CORS: validación de arranque (auditoría 1.2) ─────────────────────────────
# POR QUÉ EXISTE: un `CORS_ORIGINS` mal escrito no rompía NADA en el backend. El
# navegador simplemente no encontraba su `Origin` en la lista y bloqueaba TODAS las
# llamadas del frontend con un "CORS policy" en la consola — sin error en el log del
# servidor (la petición ni siquiera llegaba con las cabeceras correctas). Estos son
# los tres casos que se comieron horas de diagnóstico:
#   - `https://app.cl/` con barra final  → el navegador manda `https://app.cl` (sin barra)
#   - `*`                               → con `allow_credentials=True` el comodín abre el
#                                         API a cualquier sitio (y el token viaja en el header)
#   - el placeholder de ejemplo sin reemplazar (`https://tu-frontend.onrender.com`)
#
# Reglas: se sanea (strip + sin `/` final), se descartan duplicados y las entradas
# inválidas NUNCA se registran. En PRODUCCIÓN un problema aborta el arranque
# (fail-fast: mejor un deploy que no levanta que un frontend mudo); en TEST/dev se
# loguea un WARNING y se sigue con los orígenes que sí sirven.
_HOSTS_LOCALES = ("localhost", "127.0.0.1", "0.0.0.0", "::1")  # nosec B104  # lista de hosts locales, no un bind


def en_produccion(entorno: str = None) -> bool:
    """True si el entorno (por defecto el del proceso) es production."""
    valor = _ENVIRONMENT if entorno is None else entorno
    return (valor or "").strip().lower() == "production"


def _limpiar_origin(origen) -> str:
    """Un `Origin` del navegador no lleva `/` final ni espacios: se normaliza."""
    return (origen or "").strip().rstrip("/")


def problemas_cors_origins(origen: str, entorno: str = None) -> List[str]:
    """Problemas de UN origen CORS ya saneado (lista vacía = sirve).

    Se separa de `validar_cors_origins` para poder reusarlo en `/health` y en los
    tests sin tener que provocar el aborto del arranque.
    """
    prod = en_produccion(entorno)
    problemas: List[str] = []
    if origen == "*":
        return ["'*' no se acepta: con allow_credentials=True cualquier sitio podría "
                "llamar al API con las credenciales del alumno"]
    if any(c in origen for c in (" ", "\t", "\n", "\r")):
        problemas.append(f"{origen!r} tiene espacios o saltos de línea")
    partes = urlsplit(origen)
    if partes.scheme not in ("http", "https") or not partes.hostname:
        problemas.append(f"{origen!r} no es una URL absoluta http(s)://host[:puerto]")
        return problemas
    if partes.path or partes.query or partes.fragment:
        problemas.append(f"{origen!r} tiene path/query: el navegador manda sólo "
                         f"esquema://host:puerto ({partes.scheme}://{partes.netloc})")
    if prod:
        if partes.scheme != "https":
            problemas.append(f"{origen!r} debería ser https:// en producción")
        if (partes.hostname or "").lower() in _HOSTS_LOCALES:
            problemas.append(f"{origen!r} apunta a localhost en producción")
    return problemas


def validar_cors_origins(origins: List[str], entorno: str = None) -> List[str]:
    """Lista de orígenes CORS lista para `CORSMiddleware` (saneada y sin basura).

    Aborta con `RuntimeError` en producción si algo no sirve; en TEST/dev avisa
    por log y devuelve los orígenes válidos. Nunca devuelve `*`.
    """
    prod = en_produccion(entorno)
    limpios: List[str] = []
    problemas: List[str] = []
    for crudo in origins or []:
        origen = _limpiar_origin(crudo)
        if not origen:
            continue
        errores = problemas_cors_origins(origen, entorno)
        if errores:
            problemas.extend(errores)
            continue
        if origen not in limpios:
            limpios.append(origen)
    if not limpios:
        problemas.append("ningún origen válido quedó configurado en CORS_ORIGINS")
    if problemas:
        detalle = "; ".join(problemas)
        if prod:
            raise RuntimeError(f"[config] CORS_ORIGINS inválido: {detalle}")
        logging.getLogger("app.core.config").warning(
            "[config] CORS_ORIGINS con problemas (se usan sólo los válidos): %s", detalle)
    return limpios


# ── Guardas de seguridad TEST vs PROD ────────────────────────────────────────
# IDs de endpoints de Neon. Los endpoints son efímeros: al recrear una rama cambia
# el id (ep-xxxxx-xxxxx).
#
# TOPOLOGÍA ACTUAL (2026-11-18): cuenta de Neon NUEVA. La cuenta anterior agotó la
# cuota free (un `.env.test` mal apuntado hizo que mutation testing + E2E corrieran
# contra PROD) y Neon bloqueó PROD entero con "Your account or project has exceeded
# the quota". El proyecto nuevo se llama "urban-training-box" y vive en AWS US West
# 2 (Oregon), la misma región que Render.
#   - PROD = rama "production" del proyecto nuevo → ep-bitter-field-armkhpzr
#   - TEST = rama "test" del MISMO proyecto       → ep-spring-thunder-argjp1mm
#     (creada 2026-11-18 con la API de Neon, rama `br-silent-pine-aram54y2`,
#     copia de production DESPUÉS del restore; la declara backend/.env.test).
#
# ⚠️ ÚNICO lugar a actualizar cuando cambie de rama. Lo consumen:
#   - app/main.py  → GET /debug/db-url (conftest.py aborta los tests si da 404)
#   - run_setup_test_db.py, scripts/aplicar_overrides_test.py, ml/train_*.py
#     (abortan si la BD no es TEST, para no escribir sobre datos reales)
#   - scripts/sync_test_from_prod.py y scripts/restaurar_backup.py (origen/destino)
#   - app/core/config.py → guarda de arranque `_verificar_entorno_db()`
#
# HISTORIAL: los endpoints viejos NO se dejan en la whitelist. Todos ellos siguen
# vivos y con DATOS REALES (o credencial inválida), así que clasificarlos como TEST
# habilitaría escrituras destructivas (restaurar_backup hace TRUNCATE) sobre datos
# de producción. Van a `ENDPOINTS_RETIRADOS` (denylist) para que el guard falle
# CERRADO si alguien corre un script con un `.env` viejo.
TEST_BRANCH_IDS = (
    # TEST OFICIAL desde 2026-11-18: rama "test" del proyecto Neon nuevo
    # ("urban-training-box", endpoint ep-spring-thunder-argjp1mm). Es la que declara
    # backend/.env.test; todo proceso que corra en :8000 o contra TEST cae acá.
    # HISTORIAL: ep-crimson-tooth-akhx7q2s (TEST 2026-10-28 → 2026-11-18) está
    # RETIRADA en ENDPOINTS_RETIRADOS y no se vuelve a agregar.
    "ep-spring-thunder-argjp1mm",
)

# Endpoint de PROD. Se usa como DENYLIST: una URL que apunte a PROD NUNCA se
# clasifica como TEST, ni aunque contenga un id de TEST (copy/paste cruzado) ni si
# alguien agrega el id de PROD a la whitelist.
PROD_BRANCH_ID = "ep-bitter-field-armkhpzr"

# Todos los endpoints de PROD que alguna vez tuvieron datos reales. El actual va
# primero porque `scripts/sync_test_from_prod.py` valida el ORIGEN contra
# `PROD_BRANCH_ID`; esta tupla es sólo la denylist ampliada de `is_test_db_url`
# (y la usa la guarda de arranque para rechazar PROD cuando ENVIRONMENT != production).
PROD_BRANCH_IDS = (
    "ep-bitter-field-armkhpzr",  # PROD actual (proyecto "urban-training-box" nuevo,
                                 # 2026-11-18, Oregon)
    "ep-winter-star-akwis51j",   # PROD anterior (2026-10-24 → 2026-11-18): su cuenta
                                 # agotó la cuota free y quedó bloqueada
    "ep-bitter-cloud-arat6wil",  # PROD anterior (proyecto "urban-training-box",
                                 # 2026-10-18 → 2026-10-24): sigue vivo con datos reales
)

# Endpoints retirados pero TODAVÍA accesibles con datos reales (el TEST viejo era
# un espejo de PROD con alumnos y credenciales reales). Nunca son TEST.
#
# RETIRADAS COMO TEST (decisión del dueño, 2026-10-28): `lingering-fog` y
# `summer-river` NO son TEST nunca más. No se borran de esta denylist: siguen
# vivas (o con datos reales / credencial muerta) y sacarlas de acá habilitaría
# escrituras destructivas si alguien corre un script con un `.env` viejo.
# `summer-river` tenía la credencial REVOCADA al 2026-10-28 (verificado: su
# `.env`/contenedor local ya no la usa y ningún proceso activo la referencia).
ENDPOINTS_RETIRADOS = (
    "ep-crimson-tooth-akhx7q2s",      # TEST 2026-10-28 → 2026-11-18 (espejo de PROD):
                                      # su cuenta agotó la cuota y quedó inaccesible;
                                      # RETIRADA — no volver a ponerla en TEST_BRANCH_IDS
    "ep-lingering-fog-arywdnbg",      # TEST 2026-10-18 → 2026-10-24 (espejo de PROD); RETIRADA
    "ep-damp-base-b6mpe739",          # TEST anterior: credencial inválida desde 2026-10-18
    "ep-winter-boat-b6zpvtxu",        # TEST anterior: rama recreada (2026-10-13); su credencial
                                      # quedó inválida al rotar la contraseña
    "ep-summer-river-b6c8fj2f",       # TEST anterior: rama recreada (2026-10-04); credencial
                                      # REVOCADA y RETIRADA como TEST (2026-10-28)
    "ep-jolly-butterfly-b6ty2z89",    # TEST anterior: Neon ya la eliminó
    "ep-nameless-sound-b6km6wyi",     # PROD del proyecto "produccion2.0" (São Paulo)
    "ep-withered-silence-acly7gq5",   # PROD anterior (agotó cuota)
)


# ── Excepción ESTRECHA: el Postgres local de docker-compose.local.yml ────────
# Único caso en el que una URL que NO es de Neon se considera "TEST": el
# contenedor `postgres-local` del override de desarrollo. Las condiciones se
# exigen TODAS juntas:
#   * ENVIRONMENT == "test" (con production NUNCA se acepta; ver la guarda);
#   * host EXACTAMENTE "postgres-local" (el nombre del servicio en la red de
#     compose). `localhost` y `127.0.0.1` quedan RECHAZADOS a propósito: desde
#     el host no se distingue de cualquier Postgres ajeno;
#   * puerto 5432 y base "urban_training_dev" (los del compose local);
#   * DATABASE_URL y DIRECT_URL apuntando LOS DOS a ese mismo Postgres local.
# La denylist de PROD y la de endpoints retirados se evalúan ANTES: esta
# excepción no puede blanquear ninguna URL de Neon, ni por copy/paste.
POSTGRES_LOCAL_HOST = "postgres-local"
POSTGRES_LOCAL_PORT = 5432
POSTGRES_LOCAL_DB = "urban_training_dev"


def es_url_postgres_local(url: str) -> bool:
    """True SOLO si `url` tiene la forma exacta del Postgres local del compose.

    Mira la forma (host/puerto/base), no el ENVIRONMENT: para eso está
    `es_postgres_local_dev()`.
    """
    try:
        partes = urlsplit(url or "")
        puerto = partes.port
    except ValueError:
        return False
    return (
        partes.scheme in ("postgresql", "postgres")
        and (partes.hostname or "").lower() == POSTGRES_LOCAL_HOST
        and puerto == POSTGRES_LOCAL_PORT
        and (partes.path or "").strip("/") == POSTGRES_LOCAL_DB
    )


def es_postgres_local_dev(url: str) -> bool:
    """True SOLO para el Postgres local, con ENVIRONMENT=test y las DOS URLs locales.

    Es la excepción estrecha que permite correr la app/Alembic/tests contra la
    base de docker-compose.local.yml sin habilitar ningún otro host.
    """
    if _ENVIRONMENT != "test":
        return False
    if not es_url_postgres_local(url):
        return False
    return (
        es_url_postgres_local(settings.DATABASE_URL)
        and es_url_postgres_local(settings.DIRECT_URL)
    )


def is_test_db_url(url: str) -> bool:
    """True SOLO si `url` apunta a un endpoint TEST conocido y NO a PROD.

    Fail-safe: False ante duda (URL vacía, desconocida, o que contenga un endpoint
    de PROD o uno retirado que todavía guarde datos reales).

    Excepción ESTRECHA (2026-11-24): el Postgres local de docker-compose.local.yml
    (`postgres-local`) cuenta como TEST, pero SOLO con ENVIRONMENT=test, con el
    host/puerto/base exactos y con DATABASE_URL y DIRECT_URL apuntando los dos a
    esa base. Ver `es_postgres_local_dev()`: la denylist de PROD y los endpoints
    retirados se evalúan ANTES, así que ninguna URL de Neon se puede "blanquear".
    """
    u = url or ""
    if any(branch in u for branch in PROD_BRANCH_IDS):
        return False
    if any(branch in u for branch in ENDPOINTS_RETIRADOS):
        return False
    if any(branch in u for branch in TEST_BRANCH_IDS):
        return True
    return es_postgres_local_dev(u)


# ── Guardas que corren al importar (arranque de la app / scripts) ────────────
# Se llaman acá, al final, porque necesitan las tuplas de endpoints de arriba.
# Fail-fast: si la BD cargada no es la del ENVIRONMENT, la app NO levanta.
_verificar_entorno_db()
_avisar_api_key_legacy()

