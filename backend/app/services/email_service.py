"""Servicio de envio de correos via Gmail SMTP (25 funciones)."""
import os
import re
from app.core.urls import url_frontend, en_produccion  # B.2: URLs de correo saneadas
import logging
import smtplib
import sys
import time
from email.message import EmailMessage
from datetime import datetime, timezone
from typing import Final
# `_escape_html`: el WhatsApp del box lo escribe el admin a mano y termina en el HTML del
# correo (`bloque_contacto`) y en el preview del panel — hay que escaparlo. Se importa con
# alias porque en este módulo `html` es el nombre de las variables con el cuerpo del correo.
from html import escape as _escape_html
from html.parser import HTMLParser

from app.core.config import settings

logger = logging.getLogger("uvicorn.email")

# ── El logo del gorila (encabezado de TODOS los correos) ──────────────────────
# Archivo: `frontend/public/imgs/logo-email.png` (copia de `logo/logo.png` del
# repo: 447x447, 35 KB, círculo NEGRO con el gorila en blanco).
#
# ⚠️ NO se usa `/imgs/logo.png` (el que ve la web): ese archivo es la variante
# BLANCA con fondo transparente que la pantalla de login necesita sobre su tarjeta
# oscura (`frontend/src/pages/Login.jsx`). En un correo esa variante se ve "rota":
# sus trazos son blancos y cualquier cliente que pinte el cuerpo en claro (o que
# aplique su modo oscuro invirtiendo sólo las imágenes) la deja invisible. El logo
# del correo tiene que llevar su PROPIO fondo opaco para leerse en cualquier
# cliente, y por eso es un archivo aparte.
#
# El correo usa la URL PÚBLICA (absoluta, vía `url_frontend`) y no un adjunto:
# antes había un `LOGO_PATH` local + un adjunto inline en base64 con `cid:`
# (`_logo_attachment`), que Gmail y Outlook bloquean en muchos casos —el correo
# llegaba SIN logo— y que además pesaba ~47 KB por correo.
#
# ⚠️ REQUISITO DE ENTORNO: `url_logo_email()` = `FRONTEND_URL` + LOGO_EMAIL_PATH.
#    En Render, `FRONTEND_URL` tiene que ser el dominio PÚBLICO https del frontend
#    (con Render los dos viven en el MISMO web service: `https://box-crossfit.
#    onrender.com`), nunca localhost: si queda en el default de desarrollo
#    (`http://localhost:5173`), el logo —y TODOS los links de los correos— apuntan
#    a una máquina que no existe para el destinatario. `GET /health` reporta ese
#    caso en `config_problemas` (`FRONTEND_URL apunta a localhost en producción`).
LOGO_EMAIL_PATH = "/imgs/logo-email.png"
# Ancho EN PANTALLA: 160 px (el archivo tiene 447 px, así que sobra resolución para
# pantallas retina sin re-encodear nada: el PNG del repo ya está optimizado).
LOGO_EMAIL_ANCHO = 160
LOGO_EMAIL_ALT = "Urban Training Box"
# Fondo del logo en el correo: el círculo negro del PNG se apoya en una "placa"
# clara para que el sticker se lea completo (borde incluido) aunque el cliente
# ignore el `background-color` del encabezado o aplique modo oscuro.
LOGO_EMAIL_FONDO = "#f4f4f5"

# Último error SMTP (para exponer detalle útil al admin en el Dashboard)
ULTIMO_ERROR_SMTP = None

# Id de la última fila creada en `notificaciones_enviadas` por `_registrar_envio`.
# Existe porque hay un consumidor que necesita LIGAR otra fila al envío (el correo que
# acompaña a un beneficio de Fidelización: `beneficios.notificacion_id` es lo que mide la
# F4) y esa fila sólo puede tener el id después del commit. Se resetea al principio de
# cada `_enviar`, así el id que se lee es el del envío que acaba de terminar (misma
# mecánica que `ULTIMO_ERROR_SMTP`, que ya se usa así en este módulo).
ULTIMO_ENVIO_ID = None

# Asunto y cuerpo HTML del último correo que pasó por `_enviar` (ya saneados y con
# el contacto del box puesto). Los usan los flujos que reclaman su fila ANTES de
# mandar (`registrar=False`: alertas del scheduler, invitaciones manuales, aviso de
# retiro) para guardar el contenido en ESA fila con `guardar_contenido`. Se
# resetean al principio de cada `_enviar`, igual que `ULTIMO_ENVIO_ID`.
# `ULTIMO_HTML` ya viene filtrado por `contenido_para_guardar`: en los tipos
# sensibles queda en None (ver `TIPOS_SIN_CONTENIDO`).
ULTIMO_TIPO = None
ULTIMO_ASUNTO = None
ULTIMO_HTML = None
# Largo máximo de `notificaciones_enviadas.asunto` (migración 104).
MAX_ASUNTO_GUARDADO = 500

# Tipos de correo cuyo contenido NO se guarda en `notificaciones_enviadas` (migración 104).
# Motivo: el modal de Notificaciones deja a cualquier admin leer el HTML completo, así
# que un correo con contraseña provisional, token de un solo uso o link de
# activación/reset quedaría expuesto para siempre en la base y en los respaldos. Para
# estos tipos se guarda SOLO el asunto; `cuerpo_html` queda en NULL.
# Es la ÚNICA fuente de la lista: los demás módulos (endpoint de contenido, tests) la
# importan desde acá; ningún archivo repite los valores.
TIPOS_SIN_CONTENIDO: Final[frozenset] = frozenset({
    # Valores de `tipo` que el código usa hoy.
    "reset_password",             # link de un solo uso /reset-password?token=...
    "bienvenida",                 # bienvenida con onboarding/token
    "activacion",                 # contraseña provisional del alumno en texto
    "bienvenida_activacion",      # credenciales de activación del alumno
    "credenciales_coach",         # contraseña provisional del coach en texto
    "solicitud_prueba_clase",     # contraseña temporal del lead en texto
    "migracion_activacion",       # link de un solo uso /migracion/activar?token=...
    "invitacion_referido",        # código de referido + link con token de rastreo
    "invitacion_externa_manual",  # invitación externa a la landing de registro
    # Nombres que la regla nombra pero que hoy no existen como `tipo` en el código:
    # se dejan como alias para que un flujo futuro no guarde contenido por un typo.
    "migracion_boxmagic",
    "invitacion_externa",
    "invitacion_alumno",
})


def normalizar_contenido_guardado(asunto, cuerpo_html):
    """Normaliza `(asunto, cuerpo_html)` antes de guardarlos en notificaciones_enviadas.

    * `asunto`: una sola línea (colapsa saltos/espacios), sin extremos, recortado a
      `MAX_ASUNTO_GUARDADO`; vacío/None → None.
    * `cuerpo_html`: se guarda TAL CUAL si es un texto con contenido; cualquier otro
      valor (None, "", espacios) → None.

    Nunca lanza: un contenido raro no puede romper el registro de un envío.
    """
    try:
        if asunto is None:
            asunto_limpio = None
        else:
            asunto_limpio = re.sub(r"\s+", " ", str(asunto)).strip()
            if asunto_limpio:
                asunto_limpio = asunto_limpio[:MAX_ASUNTO_GUARDADO]
            asunto_limpio = asunto_limpio or None
    except Exception:  # noqa: BLE001 - el contenido nunca rompe el registro
        asunto_limpio = None
    html_limpio = (cuerpo_html if isinstance(cuerpo_html, str)
                   and cuerpo_html.strip() else None)
    return asunto_limpio, html_limpio


def es_tipo_sin_contenido(tipo) -> bool:
    """True si `tipo` está en `TIPOS_SIN_CONTENIDO` (se guarda solo el asunto)."""
    try:
        return str(tipo or "").strip().lower() in TIPOS_SIN_CONTENIDO
    except Exception:  # noqa: BLE001 - un tipo raro nunca rompe el registro
        return False


def contenido_para_guardar(tipo, asunto, cuerpo_html):
    """ÚNICO punto que decide qué contenido se persiste en `notificaciones_enviadas`.

    Regla de seguridad (migración 104): si `tipo` está en `TIPOS_SIN_CONTENIDO`, se
    guarda SOLO el asunto normalizado y `cuerpo_html` queda en NULL; para el resto se
    guardan asunto y cuerpo normalizados. Lo usan `_enviar`, `_registrar_envio` y
    `alertas_email_service.guardar_contenido` (flujos `registrar=False`), así un flujo
    nuevo no puede olvidar la regla.
    """
    asunto_limpio, html_limpio = normalizar_contenido_guardado(asunto, cuerpo_html)
    if es_tipo_sin_contenido(tipo):
        return asunto_limpio, None
    return asunto_limpio, html_limpio


# Este placeholder va en el pie del template y `_enviar` lo reemplaza por el contacto
# REAL del box del alumno: el template es el mismo para todos los tenants, así que no
# puede saber el WhatsApp de cada uno.
PLACEHOLDER_CONTACTO = "{{CONTACTO_BOX}}"
# Sin WhatsApp/teléfono cargado en la configuración del negocio, la llamada a la acción
# es responder el correo (siempre funciona y no promete un canal que no existe).
CONTACTO_FALLBACK = "¿Tienes dudas? Responde este correo y te contesta el equipo del box."

# ── Modo de envío (`EMAIL_MODO`) ─────────────────────────────────────────────
# La ÚNICA puerta de salida de correos es `_enviar`: por eso el modo prueba vive acá
# y no en cada llamador (un test de cualquier servicio deja de poder mandar correo).
MODO_REAL = "real"
MODO_NOOP = "noop"
# Estado con el que se registra un envío en modo prueba: NUNCA "enviado".
ESTADO_SIMULADO = "simulado"
DETALLE_SIMULADO = "EMAIL_MODO=noop: el correo NO se envió (modo prueba)"

# ── Ráfagas de correo (FIX 2026-10-27) ───────────────────────────────────────
# Gmail corta la conexión cuando recibe muchos correos seguidos desde la misma
# cuenta: el 26/09/2026 hubo 16 `Connection unexpectedly closed`
# (`SMTPServerDisconnected`) en PROD, y cada uno se llevaba puesto a ESE
# destinatario (el `_enviar` devolvía `False` sin reintentar).
#   * `PAUSA_RAFAGA_S`: espaciado entre correos de una MISMA ráfaga. Lo aplican
#     los bucles de envío masivo (`alertas_email_service`, campaña de
#     fidelización) con `espaciar_envio()`: un envío suelto NO espera nada.
#   * `REINTENTOS_CORTE_SMTP`: reintentos EXTRA ante `SMTPServerDisconnected`,
#     cada uno con una conexión NUEVA (la que se cayó ya no sirve) y una pausa
#     corta. Va dentro de `_enviar`, así que protege a todos los llamadores.
PAUSA_RAFAGA_S = 0.4
PAUSA_REINTENTO_S = 1.0
REINTENTOS_CORTE_SMTP = 1
# Timeout (s) de la conexión SMTP (handshake TLS + login + envío). Sin esto,
# `smtplib.SMTP_SSL(...)` puede colgarse SIN LÍMITE si Gmail no responde y trabar
# la petición (o la tanda de activación en segundo plano). Mismo criterio que
# `maintenance/alertas.py` y `scripts/campana_inactividad_real.py`.
TIMEOUT_SMTP_S = 20

# ── Tandas del correo de ACTIVACIÓN (FIX 2026-12) ──────────────────────────
# El padrón de BoxMagic tiene cientos de candidatos (129 en el box de Maipú):
# mandarlos en UNA sola ráfaga de 0,4 s choca con el límite de Gmail (los 16
# `Connection unexpectedly closed` del 26/09) y deja la petición HTTP colgada
# minutos. Los correos de activación salen en tandas de
# `TAMANO_TANDA_ACTIVACION` con `PAUSA_ENTRE_TANDAS_S` de descanso entre una y
# otra, en segundo plano. Los correos de RECUPERACIÓN no usan esto: salen de a
# uno, cuando el admin lo decide. Ajustar acá, nunca en los llamadores.
TAMANO_TANDA_ACTIVACION = 25
PAUSA_ENTRE_TANDAS_S = 180


# Aviso de fail-safe: una sola vez por proceso (ver `avisar_failsafe_una_vez`).
_ya_avisado_failsafe = False


def _smtp_vacio() -> bool:
    """True si falta el usuario o la app password de Gmail (o son sólo espacios)."""
    return not ((settings.GMAIL_SMTP_USER or "").strip()
                and (settings.GMAIL_SMTP_APP_PASSWORD or "").strip())


def _en_render() -> bool:
    """True si el proceso corre en Render (`RENDER` presente y no vacía).

    Render define `RENDER=true` en todos sus servicios; un backend levantado a mano
    (localhost, un script, un contenedor local) NO la tiene. Se mira la PRESENCIA de
    la variable, no su valor: lo que importa es "¿estoy dentro de Render?".
    """
    return bool((os.getenv("RENDER") or "").strip())


def _forzar_noop_por_smtp() -> bool:
    """Guarda: producción FUERA de Render y sin credenciales SMTP ⇒ `noop` forzado.

    Motivo (incidente del 26/10/2026): un backend LOCAL levantado con
    `ENVIRONMENT=production` lee `backend/.env.prod` —que a propósito no trae
    credenciales— y escribe en la base de PROD. Sin esta guarda cada correo se
    intentaba mandar con `GMAIL_SMTP_USER` vacío y quedaba `fallido` en
    `notificaciones_enviadas` (245 filas en una ventana de 29 minutos).

    En Render la ausencia de SMTP es un problema de CONFIGURACIÓN del env group que
    hay que ver en `/health` (`problemas_de_config()`): ahí no se apaga nada en
    silencio, porque un deploy sano sí tiene credenciales. Fuera de producción el
    fail-safe de entorno ya fuerza `noop` y esta guarda no cambia nada.
    """
    return en_produccion() and not _en_render() and _smtp_vacio()


def modo_envio() -> str:
    """Modo vigente de envío de correos.

    FAIL-SAFE (fuera de producción): si `ENVIRONMENT != "production"` se fuerza `noop`
    aunque `EMAIL_MODO` diga "real". Motivo: un `.env` de TEST/PROD cruzado (o una env
    var pegada a mano) NO puede terminar mandando correo real a destinatarios reales.
    EN PRODUCCIÓN (`ENVIRONMENT=production`) manda lo que diga `EMAIL_MODO` (por eso el
    default sigue siendo "real"), SALVO producción fuera de Render sin SMTP: ahí la
    guarda `_forzar_noop_por_smtp()` también fuerza `noop`.
    """
    if not en_produccion():
        return MODO_NOOP
    if _forzar_noop_por_smtp():
        return MODO_NOOP
    return MODO_NOOP if (settings.EMAIL_MODO or "").strip().lower() == MODO_NOOP else MODO_REAL


def es_modo_simulado() -> bool:
    """True si los envíos NO salen de verdad (fuera de producción, `noop` o sin SMTP)."""
    return modo_envio() == MODO_NOOP


def espaciar_envio(segundos: float = None) -> float:
    """Pausa entre dos correos de una MISMA ráfaga. Devuelve lo que durmió.

    Lo llaman los bucles de envío masivo (los 5 de `alertas_email_service` y la
    campaña de `fidelizacion`), NO los envíos sueltos: un correo de bienvenida o
    un reset de contraseña no tienen por qué esperar 0,4 s.

    En modo prueba (`noop`) **no duerme**: no hay SMTP que cuidar y una ráfaga
    simulada de 300 correos no puede tardar 2 minutos.

    `segundos=None` usa `PAUSA_RAFAGA_S` (el default); un valor explícito sirve
    para los tests y para algún llamador que quiera otro ritmo.
    """
    if es_modo_simulado():
        return 0.0
    pausa = PAUSA_RAFAGA_S if segundos is None else max(0.0, float(segundos))
    if pausa:
        time.sleep(pausa)
    return pausa


def avisar_failsafe_una_vez() -> None:
    """Aviso único al arranque del fail-safe que esté forzando `noop`.

    Se llama desde el startup de la app (`app/main.py`): así queda VISIBLE en el log del
    deploy que los correos NO van a salir (en vez de descubrirlo cuando nadie los recibe).
    Dos casos, una sola vez por proceso:

    1. **CRITICAL** — producción fuera de Render sin credenciales SMTP
       (`_forzar_noop_por_smtp()`): es el incidente del 26/10/2026 y hay que verlo.
    2. **WARNING** — fuera de producción con `EMAIL_MODO=real`: el entorno fuerza `noop`.

    En producción DENTRO de Render, o con `EMAIL_MODO=noop` a propósito, no avisa: no
    hay nada anómalo que reportar.
    """
    global _ya_avisado_failsafe
    if _ya_avisado_failsafe:
        return
    _ya_avisado_failsafe = True
    if _forzar_noop_por_smtp():
        _log_seguro(
            "[email] CRITICAL: ENVIRONMENT=production sin GMAIL_SMTP_USER/"
            "GMAIL_SMTP_APP_PASSWORD y sin la variable RENDER (no es Render). "
            "Se fuerza EMAIL_MODO=noop: los correos NO se envian.",
            "critical")
        return
    if en_produccion():
        return
    if (settings.EMAIL_MODO or "").strip().lower() == MODO_NOOP:
        return
    _log_seguro(
        "[email] FAIL-SAFE: ENVIRONMENT=%r no es 'production'; se fuerza EMAIL_MODO=noop "
        "(se ignora EMAIL_MODO=%r). Los correos NO se envian."
        % (os.getenv("ENVIRONMENT"), settings.EMAIL_MODO),
        "warning")


def url_logo_email() -> str:
    """URL PÚBLICA del logo del gorila (absoluta y saneada por `url_frontend`)."""
    return url_frontend(LOGO_EMAIL_PATH)


def encabezado_marca() -> str:
    """EL encabezado de marca: uno solo para TODOS los correos del sistema.

    Existe por el bug de las ~21 copias: cada correo nuevo se armaba su propio header
    (unas veces con el `h1` de texto, otras con el adjunto inline) y el box terminaba con
    correos de dos marcas distintas. Todo correo que se agregue tiene que pasar por acá.

    El logo va por URL ABSOLUTA (no base64 ni `cid:`) y con `alt` + el nombre en texto
    debajo: si el cliente bloquea imágenes remotas (Outlook por defecto), el correo se
    sigue entendiendo.

    El PNG del logo lleva fondo claro propio (`LOGO_EMAIL_FONDO`): es la variante con
    el círculo negro, así que se lee igual sobre el encabezado oscuro y sobre un
    cuerpo blanco (y sobrevive al modo oscuro de los clientes, que invierte imágenes).
    """
    return f"""
    <div style="background-color:#09090b;border:3px solid #ff8c00;border-radius:8px;padding:24px 20px;text-align:center;">
      <img src="{url_logo_email()}" width="{LOGO_EMAIL_ANCHO}" alt="{LOGO_EMAIL_ALT}"
           style="display:block;margin:0 auto;width:{LOGO_EMAIL_ANCHO}px;max-width:100%;height:auto;border:0;border-radius:12px;outline:none;text-decoration:none;background-color:{LOGO_EMAIL_FONDO};padding:10px;" />
      <p style="color:#ffffff;font-size:20px;font-weight:900;letter-spacing:2px;margin:14px 0 0;font-family:Arial,sans-serif;">
        URBAN TRAINING BOX
      </p>
      <p style="color:#ff8c00;font-size:12px;font-weight:bold;letter-spacing:3px;margin:8px 0 0;font-family:Arial,sans-serif;">
        – TU BOX DE ÉLITE –
      </p>
    </div>
    """


def _solo_digitos(valor) -> str:
    """Sólo los dígitos de un teléfono escrito como sea (+56 9 1234 5678, (9)1234-5678)."""
    return "".join(ch for ch in str(valor or "") if ch.isdigit())


def wa_link(whatsapp) -> str:
    """Link de WhatsApp del número del box (o `""` si no alcanza para armar uno)."""
    digitos = _solo_digitos(whatsapp)
    if len(digitos) < 8:
        return ""
    if len(digitos) <= 9:
        # Sin código de país: el box es chileno (9 dígitos = 9 XXXX XXXX) -> +56.
        digitos = "56" + digitos
    return f"https://wa.me/{digitos}"


def contacto_del_box(tenant_id=None, db=None) -> str:
    """El WhatsApp/teléfono del box desde la CONFIGURACIÓN DEL NEGOCIO (o `""`).

    Único lector de `configuracion_negocio.whatsapp` en los correos. Por defecto abre una
    sesión corta y la cierra: el template y `_enviar` no reciben una `Session` (mismo
    criterio que `_registrar_envio`). Un box sin fila de configuración, sin número, o una
    DB con problemas devuelven `""`: el correo sale igual, con el fallback que no promete
    nada.

    `db` (OPCIONAL) = reutilizar una sesión que YA existe. Es obligatorio desde un
    endpoint: abrir una SEGUNDA conexión mientras el request tiene la suya tomada deja al
    handler esperando un checkout del pool (con Neon detrás del pooler, el preview del
    aviso de retiro se quedaba "Pendiente" sin responder). El llamador sigue siendo el
    dueño de `db`: acá NUNCA se cierra.
    """
    if not tenant_id:
        return ""
    try:
        from app.models.configuracion import ConfiguracionNegocio
        propia = db is None
        if propia:
            from app.db.database import SessionLocal
            db = SessionLocal()
        try:
            config = (db.query(ConfiguracionNegocio)
                        .filter(ConfiguracionNegocio.tenant_id == tenant_id)
                        .first())
            return (getattr(config, "whatsapp", None) or "").strip()
        finally:
            if propia:
                db.close()
    except Exception as e:
        logger.warning(f"No se pudo leer el contacto del box: {e}")
        return ""


def bloque_contacto(tenant_id=None, db=None) -> str:
    """La llamada a la acción del pie: responder el correo y, si hay, el WhatsApp del box."""
    numero = contacto_del_box(tenant_id, db=db)
    link = wa_link(numero)
    if not link:
        return (f'<p style="color:#71717a;font-size:13px;line-height:1.6;'
                f'text-align:center;margin:18px 0 0;">{CONTACTO_FALLBACK}</p>')
    return (
        '<p style="color:#71717a;font-size:13px;line-height:1.6;text-align:center;'
        'margin:18px 0 0;">¿Tienes dudas? <strong>Responde este correo</strong> o '
        f'escríbenos al <a href="{link}" style="color:#c2410c;font-weight:bold;">'
        f'WhatsApp {_escape_html(numero)}</a>.</p>')


def render_con_contacto(html: str, tenant_id=None, db=None) -> str:
    """Reemplaza el placeholder de contacto por el del box REAL (idempotente).

    Se usa en los DOS caminos del correo: `_enviar` (lo que sale de verdad) y el preview
    (`fidelizacion_plantillas.render`), así el admin ve exactamente lo que se manda.
    Sin el placeholder no se toca la BD (y volver a pasar el html ya resuelto no hace nada).

    `db` (OPCIONAL): sesión del request para resolver el contacto SIN abrir una segunda
    conexión. Ver `contacto_del_box` (desde un endpoint SIEMPRE hay que pasarla).
    """
    html = html or ""
    if PLACEHOLDER_CONTACTO not in html:
        return html
    return html.replace(PLACEHOLDER_CONTACTO, bloque_contacto(tenant_id, db=db))


def _tenant_de_alumno(alumno_id):
    """El tenant del alumno, para resolver el contacto del box (o `None`)."""
    if not alumno_id:
        return None
    try:
        from app.db.database import SessionLocal
        from app.models.usuario import Usuario
        db = SessionLocal()
        try:
            alumno = db.query(Usuario).filter(Usuario.id == alumno_id).first()
            return alumno.tenant_id if alumno else None
        finally:
            db.close()
    except Exception as e:
        logger.warning(f"No se pudo resolver el tenant del alumno {alumno_id}: {e}")
        return None


def _template(titulo: str, saludo: str, cuerpo: str, boton_texto: str, boton_url: str,
             bloque_extra: str = "") -> str:
    """Template visual comun: encabezado de marca, cuerpo motivacional, boton CTA y contacto.

    El encabezado NO se arma acá: sale de `encabezado_marca()` (una sola definición).
    El pie deja `PLACEHOLDER_CONTACTO`, que resuelve `render_con_contacto()` con el
    WhatsApp del box del alumno.
    """
    return f"""<!DOCTYPE html>
<html><body style="margin:0;padding:0;background-color:#f4f4f5;font-family:Arial,Helvetica,sans-serif;">
<div style="max-width:600px;margin:0 auto;background-color:#ffffff;">
  <div style="background-color:#09090b;padding:24px 32px;text-align:center;">
    {encabezado_marca()}
  </div>
  <div style="padding:36px 32px;">
    <h1 style="color:#09090b;font-size:26px;margin:0 0 16px;">{titulo}</h1>
    <p style="color:#3f3f46;font-size:16px;line-height:1.6;">{saludo}</p>
    <p style="color:#3f3f46;font-size:16px;line-height:1.6;">{cuerpo}</p>
    {bloque_extra}
    <div style="text-align:center;margin:28px 0 8px;">
      <a href="{boton_url}" style="display:inline-block;background-color:#f97316;color:#ffffff;text-decoration:none;padding:14px 32px;border-radius:8px;font-weight:bold;font-size:16px;">{boton_texto}</a>
    </div>
    {PLACEHOLDER_CONTACTO}
  </div>
  <div style="background-color:#f4f4f5;padding:16px 32px;text-align:center;color:#71717a;font-size:12px;">
    <p style="margin:0;">Urban Training Box — CrossFit Maipú</p>
  </div>
</div>
</body></html>"""


def _registrar_envio(alumno_id, tipo, estado, detalle_error=None, mes_referencia=None,
                     destinatario_correo=None, destinatario_nombre=None,
                     destinatario_rol=None, tenant_id=None,
                     asunto=None, cuerpo_html=None):
    """Inserta registro en notificaciones_enviadas.

    `alumno_id` puede ser None (correos al admin/lead): en ese caso el tenant y el
    destinatario salen de los parámetros `tenant_id` / `destinatario_*`.

    `asunto` y `cuerpo_html` (migración 104): el correo completo TAL COMO SE ENVIÓ
    (o se habría enviado en `EMAIL_MODO=noop`), normalizados con
    `contenido_para_guardar`: si `tipo` es sensible (`TIPOS_SIN_CONTENIDO`) se guarda
    solo el asunto y `cuerpo_html` queda en NULL. Se guardan también en `fallido` y
    `simulado`.

    Devuelve el id de la fila creada (o `None` si no se pudo registrar) y lo deja en
    `ULTIMO_ENVIO_ID`: hay un solo consumidor del id (el correo que acompaña a un
    beneficio, que se liga por `beneficios.notificacion_id`).
    """
    global ULTIMO_ENVIO_ID
    try:
        from app.db.database import SessionLocal
        from app.models.notificacion_enviada import NotificacionEnviada
        from app.models.usuario import Usuario
        asunto_guardado, html_guardado = contenido_para_guardar(
            tipo, asunto, cuerpo_html)
        db = SessionLocal()
        if alumno_id:
            alumno = db.query(Usuario).filter(Usuario.id == alumno_id).first()
            if alumno:
                tenant_id = alumno.tenant_id
                destinatario_correo = destinatario_correo or alumno.correo
                destinatario_nombre = destinatario_nombre or alumno.nombre
        # Sin alumno y sin tenant no se puede scopear en la pantalla: se registra igual
        # (queda con tenant NULL y no se lista, como el resto de filas huérfanas).
        reg = NotificacionEnviada(
            alumno_id=alumno_id, tipo=tipo, estado=estado,
            detalle_error=detalle_error, fecha_envio=datetime.now(timezone.utc),
            tenant_id=tenant_id, mes_referencia=mes_referencia,
            destinatario_correo=destinatario_correo,
            destinatario_nombre=destinatario_nombre,
            destinatario_rol=destinatario_rol,
            asunto=asunto_guardado, cuerpo_html=html_guardado)
        db.add(reg)
        db.commit()
        ULTIMO_ENVIO_ID = reg.id
        db.close()
        return ULTIMO_ENVIO_ID
    except Exception as e:
        logger.warning(f"No se pudo registrar envio: {e}")
        return None


def _limpiar_header(valor) -> str:
    """Deja `valor` en UNA sola línea (criterio idéntico al de `email.policy`).

    `email.policy.header_store_parse` rechaza un valor de header cuando
    `len(valor.splitlines()) > 1`, pero su mensaje sólo menciona linefeed/CR
    (CPython issue 22233): U+2028, U+2029, NEL U+0085, VT 0x0b, FF 0x0c y
    FS/GS/RS 0x1c-0x1e también disparan ese mismo error. Se usa el join de
    splitlines (la inversa exacta de ese chequeo) en vez de un replace de los
    separadores LF y CR, que dejaba pasar a los otros ocho cuando venían en el
    medio del valor: el correo fallaba al armar msg["To"] / msg["Subject"].
    """
    return "".join(str(valor if valor is not None else "").splitlines())


def _log_seguro(mensaje: str, nivel: str = "error") -> None:
    """Loguea sin poder romper nunca (ni por encoding ni por un handler roto).

    El mensaje se fuerza a ASCII y la llamada va envuelta en su propio try: un
    carácter raro no puede hacer explotar el logging ni enmascarar el error.
    """
    try:
        seguro = mensaje.encode("ascii", "backslashreplace").decode("ascii")
    except Exception:
        seguro = "<mensaje no representable>"
    try:
        getattr(logger, nivel, logger.error)(seguro)
    except Exception:
        try:
            print(seguro, file=sys.stderr)
        except Exception:  # nosec B110 - último recurso del logger: no hay a dónde más reportar
            pass


# ── Versión en TEXTO PLANO real de cada correo ───────────────────────────────
# Antes la parte text/plain de TODOS los correos era un relleno sin contenido ni
# link: los filtros de spam lo penalizan y quien lee en texto plano no ve el link
# de activación. Acá se deriva un texto legible del MISMO html de la plantilla, con
# la librería estándar (sin dependencias nuevas).
class _HtmlATexto(HTMLParser):
    """Convierte HTML a texto plano legible (links, saltos; sin style/script/head)."""

    _IGNORAR = {"style", "script", "head"}
    _BLOQUE = {"br", "p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._partes = []
        self._saltar = 0
        self._href = None
        self._texto_enlace = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in self._IGNORAR:
            self._saltar += 1
            return
        if self._saltar:
            return
        if tag == "a":
            self._href = ""
            for nombre, valor in attrs:
                if nombre.lower() == "href" and valor:
                    self._href = valor
                    break
            self._texto_enlace = []
            return
        if tag == "li":
            self._partes.append("\n- ")
            return
        if tag in self._BLOQUE:
            self._partes.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in self._IGNORAR:
            if self._saltar:
                self._saltar -= 1
            return
        if self._saltar:
            return
        if tag == "a":
            self._cerrar_enlace()
            return
        if tag in self._BLOQUE:
            self._partes.append("\n")

    def handle_data(self, data):
        if self._saltar:
            return
        if self._href is not None:
            self._texto_enlace.append(data)
            return
        self._partes.append(data)

    def _cerrar_enlace(self):
        texto = "".join(self._texto_enlace).strip()
        href = (self._href or "").strip()
        self._href = None
        self._texto_enlace = []
        navegable = href.lower().startswith(("http://", "https://", "mailto:"))
        if not navegable:
            # `href` ausente o no navegable (p. ej. javascript:): sólo el texto.
            if texto:
                self._partes.append(texto)
            return
        if not texto or texto == href:
            self._partes.append(href)
        else:
            self._partes.append(f"{texto}: {href}")

    def texto(self):
        return "".join(self._partes)


def _normalizar_texto_plano(crudo: str) -> str:
    """Colapsa espacios, deja máximo una línea en blanco seguida y recorta extremos."""
    texto = crudo.replace("\xa0", " ").replace("\r\n", "\n").replace("\r", "\n")
    lineas = [re.sub(r"[ \t\f\v]+", " ", linea).strip()
              for linea in texto.split("\n")]
    salida = []
    en_blanco = False
    for linea in lineas:
        if linea == "":
            if en_blanco:
                continue
            en_blanco = True
            salida.append("")
        else:
            en_blanco = False
            salida.append(linea)
    return "\n".join(salida).strip()


def _html_a_texto(html: str) -> str:
    """Texto plano legible a partir del html del correo. Nunca lanza ("" si falla)."""
    try:
        if not html:
            return ""
        parser = _HtmlATexto()
        parser.feed(str(html))
        parser.close()
        return _normalizar_texto_plano(parser.texto())
    except Exception:  # noqa: BLE001 - un correo NUNCA cae por la versión de texto
        return ""


def _enviar(destinatario: str, asunto: str, html: str, alumno_id: int = None, tipo: str = "",
            mes_referencia=None, destinatario_nombre: str = None,
            destinatario_rol: str = None, tenant_id: int = None,
            registrar: bool = True) -> bool:
    """Envía via Gmail SMTP con log en BD.

    `alumno_id=None` + `destinatario_rol` (admin/lead) también se registra: son correos
    reales del sistema que antes quedaban invisibles en /admin/notificaciones.

    `registrar=False` NO escribe la fila de `notificaciones_enviadas`: lo usan los envíos
    que YA tienen su propia fila (las alertas del scheduler, que la reclaman ANTES de
    mandar para deduplicar sin carrera). Evita la fila DUPLICADA por cada envío.

    ── FIX (2026-09-26): el `From` NO se saneaba ──
    `To` y `Subject` pasaban por `_limpiar_header`, pero el `From` se armaba con
    `settings.GMAIL_SMTP_USER` crudo. Con un salto de línea o espacio pegado en la env
    var (dashboard de Render), `msg["From"] = ...` lanza
    "Header values may not contain linefeed or carriage return characters" ANTES de
    conectarse a Gmail, así que el 100% de los correos de ese entorno fallaba (107 filas
    `fallido` en PROD el 26/09). Ahora se sanea acá y también en el login SMTP.
    """
    global ULTIMO_ENVIO_ID, ULTIMO_TIPO, ULTIMO_ASUNTO, ULTIMO_HTML
    ULTIMO_ENVIO_ID = None
    ULTIMO_TIPO = None
    ULTIMO_ASUNTO = None
    ULTIMO_HTML = None
    try:
        from app.core.config import settings

        destinatario = _limpiar_header(destinatario).strip()
        asunto = _limpiar_header(asunto)
        # ── El pie con el contacto REAL del box (bloque C) ──
        # El template deja `PLACEHOLDER_CONTACTO` porque es el mismo para todos los
        # tenants; acá se reemplaza por el WhatsApp del box del alumno (o por el
        # fallback). Va ANTES del modo prueba: el correo simulado se registra igual con
        # el contacto ya puesto, y el html que se loguea es el que se mandaría.
        # El `if` es el que evita la consulta: un html que no trae el placeholder (tests
        # unitarios con "<p>x</p>", correos armados por otro servicio) no toca la BD.
        if PLACEHOLDER_CONTACTO in (html or ""):
            html = render_con_contacto(html, _tenant_de_alumno(alumno_id) or tenant_id)
        # Contenido que se PERSISTE (migración 104) y que, con `registrar=False`,
        # consume quien reclamó la fila (`guardar_contenido`). Para los tipos
        # sensibles (`TIPOS_SIN_CONTENIDO`) solo se expone el asunto: el HTML
        # completo nunca sale de este frame (se sigue mandando crudo al SMTP). Se
        # fija ANTES del modo prueba para que `EMAIL_MODO=noop` guarde lo permitido.
        ULTIMO_TIPO = tipo
        ULTIMO_ASUNTO, ULTIMO_HTML = contenido_para_guardar(tipo, asunto, html)
        # ── Modo prueba (EMAIL_MODO=noop): no se abre SMTP ──
        # El intento se registra como `simulado` (no `enviado`): el log de correos no
        # puede decir que algo salió cuando no salió.
        if es_modo_simulado():
            _log_seguro(f"[EMAIL_MODO=noop] correo SIMULADO a {destinatario!r}: {asunto!r}",
                        "info")
            if registrar and (alumno_id or tipo):
                _registrar_envio(alumno_id, tipo, ESTADO_SIMULADO, DETALLE_SIMULADO,
                                 mes_referencia=mes_referencia,
                                 destinatario_correo=destinatario,
                                 destinatario_nombre=destinatario_nombre,
                                 destinatario_rol=destinatario_rol, tenant_id=tenant_id,
                                 asunto=ULTIMO_ASUNTO, cuerpo_html=ULTIMO_HTML)
            return True
        # Env vars que se pegan a mano en un dashboard: hay que sanearlas siempre.
        remitente = _limpiar_header(settings.GMAIL_SMTP_USER or "").strip()
        usuario_smtp = remitente
        clave_smtp = (settings.GMAIL_SMTP_APP_PASSWORD or "").strip()
        if not usuario_smtp or not clave_smtp:
            raise RuntimeError(
                "Configuración SMTP incompleta: GMAIL_SMTP_USER y/o "
                "GMAIL_SMTP_APP_PASSWORD vacíos (o sólo espacios)")

        msg = EmailMessage()
        msg["From"] = f"Urban Training Box <{remitente}>"
        msg["To"] = destinatario
        msg["Subject"] = asunto
        texto = _html_a_texto(html) or "Este correo requiere un cliente que soporte HTML."
        msg.set_content(texto)
        msg.add_alternative(html, subtype="html")

        # ── Corte del servidor en medio de una ráfaga (FIX 2026-10-27) ──
        # Gmail corta la conexión cuando recibe demasiados correos seguidos
        # (`SMTPServerDisconnected`): el 26/09/2026 fueron 16 casos en PROD y cada
        # uno perdía a ESE destinatario, porque el `except` de abajo devolvía
        # `False` sin reintentar. Acá se reintenta con una conexión NUEVA (la que
        # se cayó ya no sirve para nada) después de una pausa corta. El registro en
        # `notificaciones_enviadas` sigue siendo UNO: el `fallido` recién se
        # escribe si se agotan los reintentos.
        intentos = max(1, int(REINTENTOS_CORTE_SMTP) + 1)
        for intento in range(1, intentos + 1):
            try:
                with smtplib.SMTP_SSL("smtp.gmail.com", 465,
                                      timeout=TIMEOUT_SMTP_S) as server:
                    server.login(usuario_smtp, clave_smtp)
                    server.send_message(msg)
                break
            except smtplib.SMTPServerDisconnected as e:
                if intento >= intentos:
                    raise
                _log_seguro(
                    f"[SMTP CORTE] destinatario={destinatario!r}: {e!r} — se "
                    f"reintenta con una conexión nueva "
                    f"({intento}/{intentos - 1})", "warning")
                time.sleep(PAUSA_REINTENTO_S)

        _log_seguro(f"Correo enviado a {destinatario!r}: {asunto!r}", "info")
        if registrar and (alumno_id or tipo):
            _registrar_envio(alumno_id, tipo, "enviado", mes_referencia=mes_referencia,
                             destinatario_correo=destinatario,
                             destinatario_nombre=destinatario_nombre,
                             destinatario_rol=destinatario_rol, tenant_id=tenant_id,
                             asunto=ULTIMO_ASUNTO, cuerpo_html=ULTIMO_HTML)
        return True
    except Exception as e:
        global ULTIMO_ERROR_SMTP
        ULTIMO_ERROR_SMTP = str(e)
        # El registro en BD va PRIMERO y en su propio try: antes, si el logging
        # reventaba (carácter raro en el destinatario), la fila se perdía.
        try:
            if registrar and (alumno_id or tipo):
                _registrar_envio(alumno_id, tipo, "fallido", str(e), mes_referencia,
                                 destinatario_correo=destinatario,
                                 destinatario_nombre=destinatario_nombre,
                                 destinatario_rol=destinatario_rol, tenant_id=tenant_id,
                                 asunto=ULTIMO_ASUNTO, cuerpo_html=ULTIMO_HTML)
        except Exception as err_registro:
            _log_seguro(f"[SMTP ERROR] no se pudo registrar el fallo: {err_registro!r}")
        _log_seguro(f"[SMTP ERROR] destinatario={destinatario!r}: {e!r}")
        return False


def enviar_renderizado(destinatario: str, asunto: str, html: str, alumno_id: int = None,
                       tipo: str = "", tenant_id: int = None) -> bool:
    """Manda un correo YA renderizado por la misma puerta que todo el resto (`_enviar`).

    Existe para los servicios que arman su propio HTML (hoy `fidelizacion_plantillas`):
    así no tocan `_enviar` directamente ni abren un segundo camino de envío con su
    propio logging en `notificaciones_enviadas`.
    """
    return _enviar(destinatario, asunto, html, alumno_id=alumno_id, tipo=tipo,
                   destinatario_nombre=None, tenant_id=tenant_id)


def enviar_renderizado_con_id(destinatario: str, asunto: str, html: str,
                              alumno_id: int = None, tipo: str = "",
                              tenant_id: int = None) -> tuple:
    """Igual que `enviar_renderizado`, pero devuelve `(ok, id_de_la_fila)`.

    `ok` es exactamente el valor de `_enviar` (no cambia el contrato de nadie) y el segundo
    elemento es la fila de `notificaciones_enviadas` que se acaba de crear, para que quien
    manda un correo pueda ligarlo desde OTRA tabla (hoy: el beneficio, que se mide por su
    correo). Si el envío falla o no se pudo registrar la fila, el id es `None`.
    """
    ok = enviar_renderizado(destinatario, asunto, html, alumno_id=alumno_id, tipo=tipo,
                           tenant_id=tenant_id)
    return ok, ULTIMO_ENVIO_ID


def enviar_email_bienvenida(alumno: dict, token_onboarding: str) -> bool:
    """Correo de bienvenida (nuevo alumno). Nombre obligatorio en dict."""
    nombre = alumno.get("nombre", "Atleta")
    correo = alumno.get("correo", "")
    if not correo:
        return False
    titulo = "Bienvenido a tu nueva versión"
    saludo = f"Hola {_escape_html(nombre.split()[0])}, tu camino hacia una mejor versi&oacute;n de ti comienza hoy."
    cuerpo = ("En Urban Training Box no solo entrenamos el cuerpo: forjamos disciplina, constancia y car&aacute;cter. "
              "Tu primera sesi&oacute;n es el primer paso de una transformaci&oacute;n que vas a disfrutar cada d&iacute;a. "
              "El equipo te va a acompa&ntilde;ar, la comunidad te va a impulsar, y t&uacute; vas a descubrir de lo que eres capaz.")
    url = url_frontend("/login")
    html = _template(titulo, saludo, cuerpo, "Comenzar mi camino", url)
    return _enviar(correo, f"¡Bienvenido a Urban Training Box, {nombre.split()[0]}! 🏋️", html,
                   alumno.get("id"), tipo="bienvenida")


def render_email_vencimiento_plan(nombre: str, plan: str, fecha_vencimiento) -> tuple:
    """Renderiza (asunto, html) del correo de vencimiento de plan.

    Fuente ÚNICA del copy: la usan el envío real (`enviar_email_vencimiento_plan`) y el
    preview del panel de Fidelización, así el correo que ve el admin es EXACTAMENTE el
    que se manda.
    """
    try:
        if isinstance(fecha_vencimiento, str):
            fecha_fmt = datetime.strptime(fecha_vencimiento[:10], "%Y-%m-%d").strftime("%d/%m/%Y")
        else:
            fecha_fmt = fecha_vencimiento.strftime("%d/%m/%Y")
    except Exception:
        fecha_fmt = str(fecha_vencimiento)
    plan = plan or "tu plan"
    titulo = "No dejes que el impulso se pierda"
    saludo = f"Hola {_escape_html(nombre.split()[0])}, tu plan {_escape_html(str(plan or ''))} vence el <strong>{fecha_fmt}</strong>."
    cuerpo = ("Cada sesi&oacute;n suma. Cada d&iacute;a de entrenamiento construye h&aacute;bitos que te sostienen "
              "cuando la motivaci&oacute;n baja. No dejes que el esfuerzo de estas semanas se detenga ahora: "
              "renueva tu plan y segu&iacute; avanzando con nosotros.")
    url = url_frontend("/alumno/solicitar-plan")
    html = _template(titulo, saludo, cuerpo, "Renovar mi plan", url)
    asunto = f"Tu plan {plan} está por vencer, {nombre.split()[0]} ⏳"
    return asunto, html


def enviar_email_vencimiento_plan(alumno: dict, fecha_vencimiento) -> bool:
    """Correo de vencimiento proximo de plan."""
    nombre = alumno.get("nombre", "Atleta")
    correo = alumno.get("correo", "")
    if not correo:
        return False
    asunto, html = render_email_vencimiento_plan(
        nombre, alumno.get("plan_nombre", "tu plan"), fecha_vencimiento)
    return _enviar(correo, asunto, html, alumno.get("id"), tipo="vencimiento")


def render_email_plan_sin_usar(nombre: str, plan: str) -> tuple:
    """Renderiza (asunto, html) del correo del alumno que activó su plan y no vino nunca.

    Fuente ÚNICA del copy: la usan el envío real y el preview del panel de Fidelización, así el
    correo que ve el admin es EXACTAMENTE el que se manda.

    El tono es de AYUDA, no de reclamo: el alumno ya pagó y todavía no arrancó, así que el mensaje
    ofrece agendar la primera sesión (nunca "te extrañamos", que daría por hecho que ya vino).
    No menciona cuántos días lleva: ese número puede no ser real (alumnos migrados sin
    asistencias registradas).
    """
    primer_nombre = nombre.split()[0]
    plan = plan or "tu plan"
    titulo = "Tu plan ya está activo"
    saludo = (f"Hola {_escape_html(primer_nombre)}, tienes el plan "
              f"<strong>{_escape_html(str(plan or ''))}</strong> activo y todavía no reservaste "
              "tu primera clase.")
    cuerpo = ("Tu plan ya está corriendo, así que no dejes pasar los días sin estrenarlo: la "
              "primera clase es la que rompe la inercia. Elige el horario que mejor te acomode y "
              "reserva ahora —el equipo te espera para arrancar con el pie derecho.")
    url = url_frontend("/alumno/mis-reservas")
    html = _template(titulo, saludo, cuerpo, "Reservar mi primera clase", url)
    asunto = f"Tu plan {plan} te está esperando, {primer_nombre} 🏋️"
    return asunto, html


def render_email_sin_plan_reciente(nombre: str) -> tuple:
    """Renderiza (asunto, html) del correo del alumno SIN plan vigente y con menos de 30 días
    sin entrenar (o sin asistencias registradas).

    Fuente ÚNICA del copy: la usan el envío real y el preview del panel de Fidelización, así el
    correo que ve el admin es EXACTAMENTE el que se manda. No menciona un número de días: sin
    asistencias registradas (alumnos migrados) ese número sería inventado.
    """
    primer_nombre = nombre.split()[0]
    titulo = "Tu plan terminó, tu lugar sigue acá"
    saludo = (f"Hola {_escape_html(primer_nombre)}, tu plan terminó y hoy no tienes un plan "
              "vigente.")
    cuerpo = ("Si quieres seguir entrenando, puedes activar uno nuevo en pocos minutos y retomar "
              "tus clases donde las dejaste. Tu lugar, tu gente y tu entrenador siguen acá.")
    url = url_frontend("/alumno/solicitar-plan")
    html = _template(titulo, saludo, cuerpo, "Activar mi plan", url)
    asunto = f"Tu plan terminó, {primer_nombre}: sigue entrenando con nosotros"
    return asunto, html


def render_email_fidelizacion(nombre: str, dias_ausente: int) -> tuple:
    """Renderiza (asunto, html) del correo de inactividad.

    Fuente UNICA de verdad: la usan el envio real (`enviar_email_fidelizacion`)
    y el preview del panel coach, para que el mensaje que el coach ve antes de
    confirmar sea EXACTAMENTE el que se envia.

    Es el copy del tramo del MEDIO del catalogo de Fidelizacion (15-30 dias sin venir). Los
    otros tramos tienen su propio texto porque el tono no puede ser el mismo: al que recien
    se esta desenganchando se le recuerda su horario (`..._temprana`) y al que ya lleva mas
    de un mes (o dejo de pagar) hay que ofrecerle coordinar la vuelta (`..._larga`).
    """
    titulo = "Tu box te está esperando"
    saludo = f"Hola {_escape_html(nombre.split()[0])}, notamos que llevas <strong>{dias_ausente} d&iacute;as</strong> sin entrenar."
    cuerpo = ("El descanso es parte del proceso, pero el impulso también se entrena. "
              "Tu lugar en Urban Training Box sigue esperándote: la comunidad, tu gente y tu propia mejora "
              "están listos para que vuelvas. Retoma donde lo dejaste, cada sesión cuenta.")
    url = url_frontend("/alumno/mis-reservas")
    html = _template(titulo, saludo, cuerpo, "Volver a entrenar", url)
    asunto = f"¡Te extrañamos en el box, {nombre.split()[0]}! 💪"
    return asunto, html


def render_email_fidelizacion_temprana(nombre: str, dias_ausente: int) -> tuple:
    """Renderiza (asunto, html) del correo del alumno que lleva POCO sin venir (7 a 14 días).

    Tono de recordatorio: lo que se rompe a las dos semanas es el HÁBITO, así que el mensaje
    apunta a volver al horario de siempre y no a "empezar de nuevo".
    """
    primer_nombre = nombre.split()[0]
    titulo = "Hace unos días que no te vemos"
    saludo = (f"Hola {_escape_html(primer_nombre)}, llevas <strong>{dias_ausente} días</strong> sin pasar por "
              "el box.")
    cuerpo = ("Una semana sin entrenar se nota, y también se recupera: vuelve a tu horario de "
              "siempre y el impulso vuelve con la primera sesión. Tu lugar, tu gente y tu "
              "entrenador de siempre siguen acá esperándote.")
    url = url_frontend("/alumno/mis-reservas")
    html = _template(titulo, saludo, cuerpo, "Volver a entrenar", url)
    asunto = f"Hace unos días que no te vemos, {primer_nombre} 💪"
    return asunto, html


def render_email_fidelizacion_larga(nombre: str, dias_ausente: int,
                                    plan_vencido: bool = False) -> tuple:
    """Renderiza (asunto, html) del correo del alumno con MÁS de un mes sin venir o sin plan.

    `plan_vencido` (hoy no tiene una membresía vigente) cambia DOS cosas, y las dos son porque
    el alumno las nota: la frase de la renovación —decirle "renueva tu plan" a alguien que todavía
    está pagando es un error— y el botón, que tiene que llevar a donde puede hacer algo (sin plan
    vigente, a activar uno; con plan vigente, a reservar su clase). El resto es el mismo mensaje.
    """
    primer_nombre = nombre.split()[0]
    titulo = "Volver también es entrenar"
    saludo = (f"Hola {_escape_html(primer_nombre)}, pasaron <strong>{dias_ausente} días</strong> desde tu "
              "última sesión.")
    if plan_vencido:
        saludo += (" Y hoy no tienes un plan vigente: las dos cosas se resuelven en la misma "
                   "conversación.")
    cuerpo = ("Después de un mes, la vuelta cuesta menos de lo que parece: no hace falta empezar "
              "de cero ni esperar el lunes perfecto. Elige un día, ven y armamos un plan que se "
              "ajuste a tu semana.")
    if plan_vencido:
        url = url_frontend("/alumno/solicitar-plan")
        boton = "Activar mi plan"
    else:
        url = url_frontend("/alumno/mis-reservas")
        boton = "Reservar mi clase"
    html = _template(titulo, saludo, cuerpo, boton, url)
    asunto = f"¿Volvemos, {primer_nombre}? Tu lugar sigue acá"
    return asunto, html


def render_email_riesgo_alto(nombre: str, dias_ausente: int) -> tuple:
    """Renderiza (asunto, html) del correo de acompañamiento del alumno en riesgo alto (ML).

    ⚠️ La probabilidad y el motivo del modelo son datos del ADMIN: no se escriben acá. Al
    alumno se le escribe como una persona del box que se preocupa, con sus días reales sin
    venir como único número. Un correo que le diga "98 % de probabilidad de abandono" lo
    expulsa del box, que es exactamente lo contrario de lo que busca la plantilla.

    El CTA invita a VOLVER A ENTRENAR (el botón lleva a reservar su clase): el correo lo manda
    el box, así que no se le pide al alumno "coordinar con el coach" ni hablar con nadie para
    poder volver.
    """
    primer_nombre = nombre.split()[0]
    titulo = "Nos importa cómo estás"
    saludo = (f"Hola {_escape_html(primer_nombre)}, hace <strong>{dias_ausente} días</strong> que no te vemos "
              "y queremos saber cómo estás.")
    cuerpo = ("No es sólo por el entrenamiento: si algo se te complicó —el tiempo, el trabajo, el "
              "ánimo—, el equipo del box está para ayudarte a sostener el hábito que venías "
              "construyendo. Cuéntanos qué te está frenando y vemos juntos cómo seguir.")
    url = url_frontend("/alumno/mis-reservas")
    html = _template(titulo, saludo, cuerpo, "Reservar mi clase", url)
    asunto = f"¿Cómo vienes, {primer_nombre}? Cuéntame"
    return asunto, html


# Tipo de beneficio que da un descuento (los labels son los del enum `tipo_beneficio`).
# Un tipo desconocido cae en el copy de clases, que es el único que no promete un
# descuento que nadie calculó.
TIPO_BENEFICIO_DESCUENTO = "descuento"


def render_email_beneficio(nombre: str, tipo: str, valor: int, vigente_hasta,
                           plan: str = None) -> tuple:
    """Renderiza (asunto, html) del correo que ACOMPAÑA a un beneficio (Fase 2).

    Fuente ÚNICA del copy del regalo: la usan la vista previa del panel (`POST
    /api/v1/beneficios/preview`) y el envío real (`POST /api/v1/beneficios` con "Avisar por
    correo"), así que lo que el admin aprueba es exactamente lo que recibe el alumno.

    `tipo` es el del catálogo de `beneficios_service` (`descuento` | `clases_gratis`),
    `valor` su unidad (% o nº de clases) y `vigente_hasta` la fecha REAL de la ventana: un
    regalo sin fecha es un regalo que el alumno no sabe hasta cuándo puede usar. `plan` es
    el plan al que se le SUMARON las clases (`None` cuando se le abrió un pase): cambia UNA
    frase, porque decirle "se sumaron a tu plan" a quien no tiene plan es mentirle.
    """
    from app.utils.santiago import fecha_chile
    primer_nombre = nombre.split()[0]
    dia = fecha_chile(vigente_hasta)
    fecha = dia.strftime("%d-%m-%Y") if dia else None
    hasta = f"<strong>{fecha}</strong>" if fecha else "los próximos días"

    if tipo == TIPO_BENEFICIO_DESCUENTO:
        titulo = "Un regalo del box para tu próximo plan"
        saludo = (f"Hola {_escape_html(primer_nombre)}, el box te dejó un <strong>{valor} % de "
                  "descuento</strong> en tu próximo plan.")
        cuerpo = (f"Ya está en tu cuenta y lo puedes usar hasta el {hasta}. Cuando "
                  "solicites tu plan desde la app vas a ver el precio con el descuento "
                  "aplicado: no tienes que hacer ningún trámite.")
        boton_texto = "Solicitar mi plan"
        url = url_frontend("/alumno/solicitar-plan")
        asunto = f"{primer_nombre}: tienes un {valor} % de descuento en tu próximo plan 🎁"
    else:
        cuantas = f"{valor} clase" + ("" if valor == 1 else "s")
        titulo = "Tus clases de regalo ya están cargadas"
        if plan:
            saludo = (f"Hola {_escape_html(primer_nombre)}, el box te regaló <strong>{cuantas}</strong> "
                      f"y ya están sumadas a tu plan <strong>{_escape_html(str(plan or ''))}</strong>.")
        else:
            saludo = (f"Hola {_escape_html(primer_nombre)}, el box te regaló <strong>{cuantas}</strong> "
                      "y ya están cargadas en tu cuenta.")
        cuerpo = (f"Las puedes usar hasta el {hasta}, reservando desde la app como "
                  "cualquier otra clase: no hay nada que activar.")
        boton_texto = "Reservar mi clase"
        url = url_frontend("/alumno/mis-reservas")
        asunto = f"{primer_nombre}: tienes {cuantas} de regalo en el box 🎁"

    return asunto, _template(titulo, saludo, cuerpo, boton_texto, url)


def enviar_email_fidelizacion(nombre: str, correo: str, dias_ausente: int) -> bool:
    """Correo de inactividad (SMTP centralizado via _enviar/settings GMAIL).

    FIX S4: se eliminaron los parámetros gmail_user/gmail_password (código muerto
    tras la migración a SMTP central; solo exponían credenciales en la firma y
    en el endpoint campana-email).
    """
    alumno = {"nombre": nombre, "correo": correo}
    asunto, html = render_email_fidelizacion(nombre, dias_ausente)
    return _enviar(correo, asunto, html, alumno.get("id"), tipo="inactividad")


def enviar_email_solicitud_admin(alumno: dict, tenant_id: int) -> bool:
    """Notifica al admin del MISMO tenant que un alumno nuevo está pendiente
    de activación.

    FIX cierre (test de esfuerzo): antes buscaba el primer admin GLOBAL de la
    BD (sin filtro de tenant) y un alumno de un box podía generar un correo al
    admin de otro box. Ahora filtra por tenant_id del alumno registrado.
    """
    nombre = alumno.get("nombre", "Alumno nuevo")
    correo_alumno = alumno.get("correo", "")
    correo_admin = None
    admin_nombre = None
    try:
        from app.db.database import SessionLocal
        from app.models.usuario import Usuario, RolUsuario
        db = SessionLocal()
        admin = db.query(Usuario).filter(
            Usuario.tenant_id == tenant_id,
            Usuario.rol == RolUsuario.administrador,
            # T12: `estado` es la fuente de verdad del "habilitado" (`activo` es derivado).
            Usuario.estado == "activo",
        ).order_by(Usuario.id).first()
        correo_admin = admin.correo if admin else None
        admin_nombre = admin.nombre if admin else None
        db.close()
    except Exception as e:
        logger.warning(f"No se pudo obtener admin: {e}")
    if not correo_admin:
        logger.warning("No hay admin con correo para notificar solicitud de registro")
        return False
    titulo = "Nueva solicitud de registro"
    saludo = "Un nuevo alumno solicitó su ingreso al box y está esperando tu revisión."
    cuerpo = (f"<strong>{_escape_html(nombre or '')}</strong> (<em>{_escape_html(str(correo_alumno or ''))}</em>) está pendiente de activación. "
              "Ingresa al panel de administración para aprobar o rechazar la solicitud.")
    url = url_frontend("/admin/alumnos-pendientes")
    html = _template(titulo, saludo, cuerpo, "Revisar solicitudes", url)
    # destinatario = el ADMIN del box (no un alumno): se registra con destinatario_rol.
    return _enviar(correo_admin, "📋 Nueva solicitud de registro en el box", html,
                   None, tipo="solicitud_registro",
                   destinatario_nombre=admin_nombre,
                   destinatario_rol="administrador", tenant_id=tenant_id)


def enviar_email_activacion_alumno(alumno: dict, password: str) -> bool:
    """Envía al alumno sus credenciales con la contraseña PROVISIONAL.

    Lo usa el alta del panel (Admin > Alumnos) cuando la contraseña la generó el
    backend (`usuarios._enviar_credenciales_alumno`) y el reenvío del registro de
    activación desde Admin > Notificaciones. El texto tiene que dejar clarísimo
    que la clave es PROVISIONAL y que el sistema se la va a pedir cambiar en el
    primer ingreso: es el único dato que el alumno necesita copiar del correo.

    ⚠️ El ALTA DE COACH no usa esta función: usa `enviar_email_credenciales_coach`
    (más abajo), que dice que la cuenta es de COACH y lista las disciplinas.
    """
    nombre = alumno.get("nombre", "Atleta")
    correo = alumno.get("correo", "")
    if not correo:
        return False
    titulo = "¡Tu cuenta está activa!"
    saludo = f"Hola {_escape_html(nombre.split()[0])}, tu cuenta en Urban Training Box fue activada y ya puedes ingresar."
    cuerpo = ("Estas son tus credenciales de acceso:<br/><br/>"
              f"<strong>Correo:</strong> {_escape_html(str(correo))}<br/>"
              f"<strong>Contrase&ntilde;a provisional:</strong> {_escape_html(str(password or ''))}<br/><br/>"
              "Copia la contraseña, toca el botón y entra con esos datos. En tu primer "
              "ingreso el sistema te va a pedir cambiarla por una tuya (es obligatorio, "
              "mínimo 8 caracteres); después vas a ver directo tu panel de alumno.")
    url = url_frontend("/login")
    html = _template(titulo, saludo, cuerpo, "Ingresar a mi cuenta", url)
    return _enviar(correo, f"¡Bienvenido a Urban Training Box, {nombre.split()[0]}! 🔑", html,
                   alumno.get("id"), tipo="activacion")


# ─────────────────────────────────────────────────────────────────────────
# CORREO DE CREDENCIALES DEL COACH (alta y reactivación desde el panel)
# ─────────────────────────────────────────────────────────────────────────
# El alta de coach NO recibe contraseña del admin: el backend genera una
# provisional aleatoria (`api/v1/usuarios.generar_password_provisional`), guarda
# sólo su hash y la manda acá. El copy tiene que dejar claro que la cuenta es de
# COACH (no de alumno), mostrar el correo de acceso, la contraseña provisional y
# las disciplinas asignadas, y llevar al login con un botón sin ambigüedad.
def render_email_credenciales_coach(nombre: str, correo: str, password: str,
                                    disciplinas=None, link: str = None) -> tuple:
    """Renderiza `(asunto, html)` del correo de credenciales de un COACH.

    Fuente ÚNICA del copy: la usan el envío real (`enviar_email_credenciales_coach`)
    y los tests, así el coach recibe exactamente el texto esperado. Pasa por
    `_template()` como todos los correos del sistema (encabezado de marca, botón
    naranja y pie con el contacto del box), no arma su propio HTML.

    `disciplinas` = nombres de las disciplinas ACTIVAS del coach. Sin ninguna, el
    cuerpo lo dice explícitamente (el admin todavía no se las asignó): es la
    diferencia entre "no tienes disciplinas" y "el correo no las muestra".
    """
    nombre = (nombre or "").strip() or "Coach"
    correo = (correo or "").strip()
    # Lista limpia: sin None ni cadenas vacías (una disciplina borrada no puede
    # pintar "None" en el correo).
    disciplinas = [str(d).strip() for d in (disciplinas or [])
                   if d is not None and str(d).strip()]

    if disciplinas:
        detalle_disciplinas = ", ".join(_escape_html(d) for d in disciplinas)
        bloque_disciplinas = (
            f"<strong>Disciplinas asignadas:</strong> {detalle_disciplinas}")
    else:
        bloque_disciplinas = (
            "<strong>Disciplinas asignadas:</strong> todavía no tienes ninguna "
            "asignada; el administrador del box las carga y con ellas aparecen tus "
            "clases en el panel.")

    asunto = f"Tu cuenta de coach en Urban Training Box, {nombre.split()[0]} 🔑"
    titulo = "Tu cuenta de COACH está lista"
    saludo = (f"Hola {_escape_html(nombre.split()[0])}, el box te creó una cuenta de "
              "<strong>COACH</strong> en Urban Training Box (no es una cuenta de "
              "alumno) y ya puedes entrar.")
    # Sin <p> propios: `_template` mete `cuerpo` dentro de un <p> con el estilo del
    # sistema (un <p> anidado se auto-cierra y el texto pierde el color). Se
    # separan los bloques con <br/>, igual que el resto de los correos.
    cuerpo = (
        f"<strong>Rol:</strong> Coach<br/>"
        f"{bloque_disciplinas}<br/><br/>"
        f"<strong>Correo de acceso:</strong> {_escape_html(correo)}<br/>"
        f"<strong>Contraseña provisional:</strong> "
        f"{_escape_html(str(password or ''))}<br/><br/>"
        "Copia la contraseña, toca el botón y entra con esos datos. En tu primer "
        "ingreso el sistema te va a pedir cambiarla (es obligatorio); después verás "
        "directo el panel del coach con las clases de tus disciplinas."
    )
    html = _template(titulo, saludo, cuerpo, "Entrar a mi panel de coach",
                     link or url_frontend("/login"))
    return asunto, html


def enviar_email_credenciales_coach(nombre: str, correo: str, password: str,
                                    disciplinas=None, link: str = None,
                                    tenant_id: int = None,
                                    coach_id: int = None) -> bool:
    """Manda al COACH sus credenciales provisionales (best-effort en el llamador).

    `coach_id` sólo se usa para dejar rastro en el log; la fila de
    `notificaciones_enviadas` se scopea con `tenant_id` y `destinatario_rol="coach"`
    (el coach NO es un alumno: `alumno_id` va en `None`).
    """
    if not correo:
        return False
    asunto, html = render_email_credenciales_coach(
        nombre, correo, password, disciplinas, link or url_frontend("/login"))
    ok = _enviar(correo, asunto, html, None, tipo="credenciales_coach",
                 destinatario_nombre=nombre, destinatario_rol="coach",
                 tenant_id=tenant_id)
    logger.info(
        f"[credenciales_coach] {'EXITOSO' if ok else 'FALLIDO'} -> {correo} "
        f"(coach_id={coach_id}, disciplinas={len(disciplinas or [])})")
    return ok


# ─────────────────────────────────────────────────────────────────────────
# PLANTILLAS DE CORREO — FLUJO REGISTRO / ACTIVACIÓN / RENOVACIÓN (COPY OFICIAL)
# Los placeholders [entre corchetes] se rellenan con datos reales de la BD.
# ─────────────────────────────────────────────────────────────────────────

MESES_ES = {
    1: "enero", 2: "febrero", 3: "marzo", 4: "abril", 5: "mayo", 6: "junio",
    7: "julio", 8: "agosto", 9: "septiembre", 10: "octubre", 11: "noviembre", 12: "diciembre",
}


def formatear_fecha_es(fecha) -> str:
    """Convierte date/datetime a formato '11 de septiembre de 2026'.

    Un `datetime` tz-aware (lo que devuelve la BD para una columna `timestamptz`) se lee en hora de
    CHILE antes de sacar el día: el plan vence a las 23:59:59 de Chile, y ese instante en UTC ya es
    el día siguiente — mostrar `fecha.day` a secas le decía al alumno una fecha de vencimiento
    corrida un día.
    """
    try:
        if isinstance(fecha, datetime) and fecha.tzinfo is not None:
            from app.utils.santiago import fecha_chile
            fecha = fecha_chile(fecha)
        return f"{fecha.day} de {MESES_ES[fecha.month]} de {fecha.year}"
    except Exception:
        return str(fecha)[:10]


def send_solicitud_prueba_clase(nombre: str, correo: str, password_temporal: str,
                                link_app: str, tenant_id: int = None) -> bool:
    """Lead nuevo - Bienvenida con credenciales temporales para agendar la clase de prueba.

    `tenant_id` (opcional) permite que la fila quede scopeada al box y se vea en
    /admin/notificaciones (el destinatario es un lead, no un alumno).
    """
    if not correo:
        return False
    titulo = "¡Felicidades! Has tomado la mejor decisión de tu vida 🔥"
    saludo = f"¡Hola, {_escape_html(nombre or '')}!"
    cuerpo = (
        "<p>Queremos felicitarte. Acabas de tomar la mejor decisión: hoy comienza el camino hacia tu mejor versión.</p>"
        "<p>Estás a un paso de pisar el box y comprobar de lo que eres capaz. En Urban Training Box no solo venimos a entrenar; "
        "venimos a romper barreras, a dejar atrás las excusas y a entrenar en una comunidad que te empuja a superarte todos los días.</p>"
        "<p>Hemos creado tu cuenta de acceso temporal en nuestra plataforma para que puedas agendar tu primera clase de prueba "
        "y revisar nuestros planes.</p>"
        f"<p><strong>Tu usuario (correo):</strong> {correo}<br/>"
        f"<strong>Tu contraseña temporal:</strong> {_escape_html(str(password_temporal or ''))}</p>"
        # Recuadro de ACCIÓN: qué hacer ahora, en 3 pasos. Antes la instrucción quedaba
        # perdida en el párrafo motivacional y el lead no sabía que debía cambiar la
        # contraseña ni dónde agendar. Va justo después de las credenciales y antes del
        # botón (que lo pone `_template`), con estilos inline porque los clientes de
        # correo no cargan CSS externo.
        "<div style=\"background-color:#fff7ed;border:1px solid #fdba74;border-left:4px solid #f97316;"
        "border-radius:8px;padding:20px 24px;margin:24px 0;\">"
        "<h2 style=\"color:#9a3412;font-size:18px;margin:0 0 12px;\">Tus próximos pasos</h2>"
        "<ol style=\"color:#3f3f46;font-size:15px;line-height:1.6;margin:0;padding-left:22px;\">"
        "<li style=\"margin:0 0 10px;\">Entra con tu correo y la contraseña temporal de arriba.</li>"
        "<li style=\"margin:0 0 10px;\">Te vamos a pedir que la cambies por una tuya (es obligatorio).</li>"
        "<li style=\"margin:0;\">Dentro verás la pestaña para agendar tu clase de prueba, y más adelante la de planes.</li>"
        "</ol>"
        "</div>"
        "<p>Ingresa a la plataforma, revisa los horarios, agenda tu clase de prueba y prepárate para vivir la experiencia real "
        "de Urban. Una vez que tomes tu clase y elijas tu plan, se te habilitarán todas las funciones completas del sistema.</p>"
        "<p>⚠️ <strong>IMPORTANTE (Postdata):</strong> Como este es nuestro primer correo, revisa muy bien tu bandeja de SPAM "
        "o correo no deseado, por si nuestras próximas notifications deciden esconderse por ahí.</p>"
        "<p>¡Nos vemos pronto en el box a darle con todo!<br/>— El equipo de Urban Training Box 🏋️‍♂️</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Ingresar a mi cuenta", link_app)
    ok = _enviar(correo, "¡Felicidades! Has tomado la mejor decisión de tu vida 🔥", html,
                 None, tipo="solicitud_prueba_clase",
                 destinatario_nombre=nombre, destinatario_rol="lead", tenant_id=tenant_id)
    logger.info(f"[solicitud_prueba_clase] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def send_invitacion_alumno(nombre_invitador: str, correo: str, codigo: str,
                           enlace: str, tenant_id: int = None) -> bool:
    """Invitación de un ALUMNO a un amigo: código visible + link rastreable.

    `enlace` ya viene armado por el router (`url_frontend('/landing?inv=...')`):
    acá NO se reconstruye, así el token y la URL tienen una sola fuente.

    Se registra como `lead` (el destinatario todavía no es alumno) para que el
    box lo vea en /admin/notificaciones. `alumno_id` queda NULL a propósito: el
    alumno es el REMITENTE, no el destinatario; si se pasara, `_registrar_envio`
    guardaría el correo del invitador en vez del prospecto.
    """
    if not correo:
        return False

    nombre = (nombre_invitador or "").strip() or "Un alumno del box"
    primer_nombre = nombre.split()[0]
    codigo_seguro = _escape_html((codigo or "").strip())
    titulo = "¡Te invitaron a entrenar con nosotros! 🔥"
    saludo = (f"¡Hola! {_escape_html(primer_nombre)} quiere que conozcas "
              "Urban Training Box.")
    cuerpo = (
        "<p>Ya entrena con nosotros y te dejó su código de referido para que "
        "pruebes una clase sin costo.</p>"
        f"<p><strong>Tu código de invitación:</strong> {codigo_seguro}</p>"
        "<p>Completa el formulario de la clase de prueba desde el botón de "
        "abajo: tu código queda vinculado a tu registro y lo verás precargado "
        "cuando elijas tu plan (sólo tienes que confirmarlo).</p>"
        "<p>¡Nos vemos en el box!</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Quiero mi clase de prueba", enlace)
    ok = _enviar(correo, "¡Te invitaron a entrenar en Urban Training Box! 🔥",
                 html, None, tipo="invitacion_referido",
                 destinatario_nombre=None, destinatario_rol="lead",
                 tenant_id=tenant_id)
    logger.info(
        f"[invitacion_referido] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def send_bienvenida_activacion(nombre: str, correo: str, password: str, plan_nombre: str,
                               cantidad_clases: int, fecha_vigencia: str, link_app: str,
                               tenant_id: int = None) -> bool:
    """Pago validado (primera activación) - Cuenta activa con resumen del plan."""
    if not correo:
        return False
    titulo = "¡Bienvenido a la manada! Tu cuenta en Urban Training Box ya está activa 🔥"
    saludo = (f"¡Felicidades, {_escape_html(nombre or '')}! El administrador ya validó tu comprobante y tu cuenta está 100% activa. "
              "Ya eres parte oficial de la manada Urban.")
    cuerpo = (
        "<p>Aquí tienes el resumen de tu contratación para que lo tengas siempre presente:</p>"
        f"<p><strong>Plan contratado:</strong> {_escape_html(str(plan_nombre or ''))}<br/>"
        f"<strong>Clases disponibles:</strong> {cantidad_clases} clases al mes<br/>"
        f"<strong>Vigencia:</strong> Hasta el {fecha_vigencia}</p>"
        "<p>Ya tienes acceso total a la plataforma. Entra ahora a tu panel, agenda tus próximos entrenamientos y prepárate "
        "para romper tus marcas en el Performance Hub. La constancia es la única que da resultados.</p>"
        "<p>Nos vemos en el box a darlo todo.<br/>— El equipo de Urban Training Box</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Ir a mi panel", link_app)
    ok = _enviar(correo, "¡Bienvenido a la manada! Tu cuenta en Urban Training Box ya está activa 🔥", html,
                 None, tipo="bienvenida_activacion",
                 destinatario_nombre=nombre, destinatario_rol="alumno",
                 tenant_id=tenant_id)
    logger.info(f"[bienvenida_activacion] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def send_renovacion_plan(nombre: str, correo: str, fecha_vencimiento: str, link_renovar: str,
                         registrar: bool = True) -> bool:
    """Vencimiento próximo (3 días antes) - Recordatorio de renovación."""
    if not correo:
        return False
    titulo = f"¡Atención, {_escape_html(nombre or '')}! Tu plan en Urban Training Box está por vencer ⏳"
    saludo = (f"¡Hola, {_escape_html(nombre or '')}! Queremos avisarte que tu plan actual está a punto de agotarse o cumplir su fecha de vigencia "
              "(Te quedan pocos días / clases disponibles).")
    cuerpo = (
        "<p>Para que no pierdas tu ritmo, tus horarios favoritos ni te quedes fuera de los WODs, te invitamos a renovar "
        "tu membresía con anticipación.</p>"
        "<p>Ingresa a la plataforma, revisa los planes, haz tu transferencia y envía tu comprobante al administrador "
        "para mantener tu cuenta activa al 100%.</p>"
        "<p>¡No bajes el ritmo ahora! Nos vemos en el box.</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Renovar mi plan", link_renovar)
    ok = _enviar(correo, f"¡Atención, {nombre}! Tu plan en Urban Training Box está por vencer ⏳", html,
                 None, tipo="renovacion_plan", registrar=registrar)
    logger.info(f"[renovacion_plan] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def send_alerta_inactividad(nombre: str, correo: str, registrar: bool = True) -> bool:
    """Inactividad (7+ días sin asistencia) - Email motivacional de la manada."""
    if not correo:
        return False
    titulo = f"¡Te echamos de menos en la manada, {_escape_html(nombre or '')}! ¿Cuándo vuelves? 👀🏋️‍♂️"
    saludo = f"¡Hola, {_escape_html(nombre or '')}! Hemos notado que llevas unos días sin aparecer por el box y la barra se siente sola sin ti."
    cuerpo = (
        "<p>Sabemos que las semanas se ponen pesadas, pero la constancia es la que construye los verdaderos resultados. "
        "No dejes que la flojera le gane a tus metas.</p>"
        "<p>Entra ahora mismo a la plataforma, revisa la programación y agenda tu próxima clase. ¡La manada te espera "
        "para darle con todo!</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Agendar mi próxima clase", url_frontend("/alumno/mis-reservas"))
    ok = _enviar(correo, f"¡Te echamos de menos en la manada, {nombre}! ¿Cuándo vuelves? 👀🏋️‍♂️", html,
                 None, tipo="inactividad", registrar=registrar)
    logger.info(f"[alerta_inactividad] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def send_alerta_urgencia_renovacion(nombre: str, correo: str, registrar: bool = True) -> bool:
    """ÚLTIMO DÍA del plan: vence HOY a las 23:59 (hora de Chile).

    ⚠️ Este correo sale la MAÑANA del último día (job de las 06:00 CLT) y desde el 2026-09-29 el
    texto dice lo que pasa de verdad: el plan TODAVÍA es vigente hasta las 23:59. Antes decía
    "¡tu plan ha expirado!" / "ha caducado" / "acceso restringido" — el bug reportado del 30/09:
    el alumno recibía "vencido" con el plan vigente todo el día. "Vencido" sólo se usa a partir del
    día siguiente, y para ese caso no hay correo: éste es el último aviso.
    """
    if not correo:
        return False
    titulo = f"¡{_escape_html(nombre or '')}, tu plan vence HOY a las 23:59! ⏳"
    saludo = (f"¡Hola, {_escape_html(nombre or '')}! Tu membresía en Urban Training Box vence HOY a las 23:59 "
              "(hora de Chile): es tu ÚLTIMO día para usar las clases que te quedan.")
    cuerpo = (
        "<p>Hoy todavía puedes agendar y entrenar — el plan está vigente hasta las 23:59 de hoy. "
        "Desde mañana la cuenta pasa a modo de acceso restringido.</p>"
        "<p>Para seguir entrenando con nosotros, activa tu nuevo plan: entra a la plataforma, "
        "selecciona tu plan, realiza el pago y envía tu comprobante al administrador para "
        "habilitar tu cuenta de inmediato.</p>"
        "<p>¡No te quedes fuera del box! Te esperamos para seguir sumando.</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Activar mi plan", url_frontend("/alumno/solicitar-plan"))
    ok = _enviar(correo, f"¡{nombre}, tu plan vence HOY a las 23:59! ⏳", html,
                 None, tipo="vencimiento_inminente", registrar=registrar)
    logger.info(f"[alerta_urgencia_renovacion] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def send_alerta_ultimo_credito(nombre: str, correo: str, plan_nombre: str,
                               fecha_contratacion: str, fecha_vencimiento: str,
                               plan_en_cola: str = None, creditos: int = 1,
                               registrar: bool = True) -> bool:
    """Último crédito: al alumno le queda 1 clase del plan que tiene vigente.

    El correo habla del PLAN, no del mes calendario (decir "aún quedan N días del
    mes" era incorrecto: el crédito se pierde cuando vence el plan). Trae nombre,
    fecha de contratación y de vencimiento —cualquier dato del plan se escapa antes
    de entrar al HTML porque lo escribe el admin del box— y, si el alumno ya compró
    el siguiente plan, el bloque que explica cuándo se activa.

    Disparador (orquestador): `enviar_alertas_ultimo_credito`
    (créditos_disponibles == 1 y plan vigente en día chileno).
    """
    if not correo:
        return False
    plan_seguro = _escape_html(str(plan_nombre or "tu plan"))
    contratado_seguro = _escape_html(str(fecha_contratacion or ""))
    vence_seguro = _escape_html(str(fecha_vencimiento or ""))
    clases_txt = f"{int(creditos)} clase" if int(creditos or 1) == 1 else f"{int(creditos)} clases"
    titulo = "⚠️ Te queda 1 crédito — ¡Aprovéchalo!"
    saludo = f"¡Hola, {_escape_html(nombre or '')}!"
    cuerpo = (
        f"<p>Te queda <strong>{clases_txt}</strong> de tu plan "
        f"<strong>{plan_seguro}</strong>, contratado el {contratado_seguro}, que vence "
        f"el {vence_seguro}. Úsala antes de esa fecha.</p>"
    )
    if plan_en_cola:
        cuerpo += (
            f"<p>Tu siguiente plan, <strong>{_escape_html(str(plan_en_cola))}</strong>, "
            "está en cola y se activará al día siguiente de que se acaben las clases "
            "de tu plan actual o termine su fecha de vencimiento.</p>"
        )
    cuerpo += (
        "<p>No esperes más: reserva tu clase y aprovecha tu crédito antes de que "
        "venza tu plan. Tu lugar en el box te está esperando.</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Reservar mi clase",
                     url_frontend("/alumno/mis-reservas"))
    ok = _enviar(correo, "⚠️ Te queda 1 crédito — ¡No pierdas esta oportunidad!", html,
                 None, tipo="ultimo_credito", registrar=registrar)
    logger.info(f"[ultimo_credito] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def send_alerta_sin_creditos(nombre: str, correo: str, registrar: bool = True) -> bool:
    """Sin créditos: el alumno tiene 0 créditos disponibles (no puede reservar).

    Disparador (orquestador): `enviar_alertas_sin_creditos`
    (créditos_disponibles == 0 y suscripción activa).
    """
    if not correo:
        return False
    titulo = "❌ Sin créditos — No puedes reservar"
    saludo = f"¡Hola, {_escape_html(nombre or '')}!"
    cuerpo = (
        "<p>Actualmente <strong>no tienes créditos disponibles</strong>, por lo que "
        "no podrás agendar nuevas clases.</p>"
        "<p>Para volver a entrenar, renueva tu plan: ingresa a la plataforma, elige "
        "tu plan, realiza el pago y envía tu comprobante al administrador.</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Renovar mi plan",
                     url_frontend("/alumno/solicitar-plan"))
    ok = _enviar(correo, "❌ Sin créditos — Renueva tu plan y sigue entrenando", html,
                 None, tipo="sin_creditos", registrar=registrar)
    logger.info(f"[sin_creditos] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def send_emergencia_cobertura(admin_correo: str, admin_id: int, mensaje: str,
                              coach_nombre: str, disciplina_nombre: str,
                              admin_nombre: str = None, tenant_id: int = None) -> bool:
    """Alerta al admin cuando un coach cubre una clase en modo emergencia.

    Decisión (19/08/2026): el canal real de alerta al admin es EMAIL (mismo
    patrón que health_check/enviar_email_solicitud_admin); la notificación
    in-app se guarda en la tabla `notificaciones` apuntando al admin.
    """
    if not admin_correo:
        return False
    titulo = "🚨 Cobertura de emergencia registrada"
    saludo = "Un coach activó la cobertura de emergencia en una clase."
    cuerpo = f"<p>{mensaje}</p><p>Revisa el panel de Supervisión para ver el detalle.</p>"
    url = url_frontend("/admin/supervision-clases")
    html = _template(titulo, saludo, cuerpo, "Ver supervisión", url)
    # destinatario = el ADMIN (no el alumno): se registra con alumno_id=None y
    # destinatario_rol para que aparezca en /admin/notificaciones como alerta al admin.
    return _enviar(
        admin_correo,
        f"🚨 Cobertura de emergencia: {coach_nombre} cubrió {disciplina_nombre}",
        html, None, tipo="emergencia_cobertura",
        destinatario_nombre=admin_nombre, destinatario_rol="administrador",
        tenant_id=tenant_id)


def enviar_email_promocion_referidos_admin(
        tenant_id: int, alumno_nombre: str, nombre_promocion: str,
        umbral: int, premio_texto: str, periodo: str,
        es_consuelo: bool = False, aplicado: bool = None) -> bool:
    """Avisa al admin del box que un alumno ganó un premio de referidos.

    Tres casos comparten el canal (campana + correo):
      * `aplicado=True`: el motor de tramos YA aplicó el premio al cerrar el
        ciclo (extendió el plan o creó el crédito). El correo es INFORMATIVO: el
        admin no confirma nada.
      * `aplicado=False`: el premio quedó GUARDADO (`aplicado_en = NULL`) y se
        aplicará solo cuando el alumno tenga un plan vigente.
      * `aplicado=None`: valor histórico del motor mensual de promociones,
        retirado el 13/12/2026. El backend ya no lo manda (tramos envía
        True/False); el parámetro se conserva para no romper llamadas antiguas y
        mantiene su texto.

    `es_consuelo=True` (motor de tramos): cerró su ciclo SIN alcanzar el premio
    mayor y le corresponde el descuento para quien invita. Ahí `umbral` llega con
    los referidos convertidos reales del ciclo, no con un umbral.

    Destinatario: primer admin ACTIVO del tenant (mismo patrón que
    `enviar_email_solicitud_admin`). El correo queda registrado en
    `notificaciones_enviadas` como destinatario ADMIN: es el canal de correo
    del aviso que además aparece en la campana in-app. No aplica ningún premio.
    """
    if not tenant_id:
        return False
    correo_admin = None
    admin_nombre = None
    try:
        from app.db.database import SessionLocal
        from app.models.usuario import Usuario, RolUsuario
        db = SessionLocal()
        admin = db.query(Usuario).filter(
            Usuario.tenant_id == tenant_id,
            Usuario.rol == RolUsuario.administrador,
            Usuario.estado == "activo",
        ).order_by(Usuario.id).first()
        correo_admin = admin.correo if admin else None
        admin_nombre = admin.nombre if admin else None
        db.close()
    except Exception as e:
        logger.warning(
            f"No se pudo obtener admin para promoción de referidos: {e}")

    if not correo_admin:
        logger.warning(
            "No hay admin con correo para notificar una promoción de "
            f"referidos (tenant={tenant_id})")
        return False

    if aplicado is True:
        titulo = "Premio de referidos aplicado"
        saludo = (f"{_escape_html(alumno_nombre or '')} cerró su ciclo de "
                  "referidos y el sistema ya le aplicó el premio.")
    elif aplicado is False:
        titulo = "Premio de referidos guardado"
        saludo = (f"{_escape_html(alumno_nombre or '')} cerró su ciclo de "
                  "referidos y ganó un premio que quedará guardado.")
    elif es_consuelo:
        # Sin escalón alcanzado: el texto no puede decir "cumplió el umbral".
        titulo = "Premio de referidos por confirmar"
        saludo = (f"{_escape_html(alumno_nombre or '')} cerró su ciclo de "
                  "referidos sin alcanzar el premio mayor.")
    else:
        titulo = "🎁 Un alumno alcanzó una promoción de referidos"
        saludo = (f"{_escape_html(alumno_nombre or '')} cumplió el umbral de la promoción "
                  f"\"{_escape_html(str(nombre_promocion or ''))}\".")
    cuerpo = (
        f"<p><strong>Referidos convertidos:</strong> {umbral}<br/>"
        f"<strong>Período:</strong> {periodo}<br/>"
        f"<strong>Premio:</strong> {premio_texto}</p>"
    )
    if aplicado is True:
        cuerpo += ("<p>Se aplicó automáticamente al cerrar el ciclo: no tienes "
                   "que confirmar nada.</p>")
    elif aplicado is False:
        cuerpo += ("<p>Quedó guardado y se aplicará automáticamente en la "
                   "primera corrida en que el alumno tenga un plan vigente.</p>")
    elif es_consuelo:
        cuerpo += ("<p>Le corresponde el descuento para quien invita. El premio no se "
                   "aplicó todavía: ingresa al panel y confírmalo o recházalo.</p>")
    else:
        cuerpo += ("<p>El premio no se aplicó todavía: ingresa al panel, revisa el umbral "
                   "y confírmalo o recházalo.</p>")
    url = url_frontend("/admin/marketing?tab=referidos")
    html = _template(titulo, saludo, cuerpo, "Ver premios por ciclo", url)
    if aplicado is True:
        asunto = f"Premio de referidos aplicado: {alumno_nombre}"
    elif aplicado is False:
        asunto = f"Premio de referidos guardado: {alumno_nombre}"
    elif es_consuelo:
        asunto = f"Premio de referidos por confirmar: {alumno_nombre}"
    else:
        asunto = f"🎁 Promoción de referidos alcanzada: {alumno_nombre}"
    return _enviar(
        correo_admin, asunto, html, None, tipo="promo_referido",
        destinatario_nombre=admin_nombre, destinatario_rol="administrador",
        tenant_id=tenant_id)


def send_reset_password(nombre: str, correo: str, link: str, tenant_id: int = None) -> bool:
    """Restablecimiento de contraseña — email con link de un solo uso (1 hora).

    El token llega en la URL del link; el backend solo guarda su hash sha256.

    `tenant_id` (B.4): este correo no tiene alumno destinatario, así que sin el tenant
    la fila de `notificaciones_enviadas` quedaba con tenant_id NULL y NO aparecía en
    /admin/notificaciones. El llamador (auth / reenvío) lo conoce y lo pasa.
    """
    if not correo:
        return False
    nombre_corto = (nombre or "").strip().split()[0] or "atleta"
    titulo = "Restablece tu contraseña 🔑"
    saludo = (f"¡Hola, {_escape_html(nombre_corto)}! Recibimos una solicitud para restablecer "
              "la contraseña de tu cuenta en Urban Training Box.")
    cuerpo = (
        "<p>Haz clic en el botón para crear una nueva contraseña. El link es "
        "<strong>válido por 1 hora</strong> y solo puede usarse <strong>una vez</strong>.</p>"
        "<p>Si no solicitaste este cambio, ignora este correo: tu contraseña "
        "seguirá siendo la misma.</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Restablecer mi contraseña", link)
    ok = _enviar(correo, "Restablece tu contraseña 🔑", html, None,
                 tipo="reset_password",
                 destinatario_nombre=nombre_corto, tenant_id=tenant_id)
    logger.info(f"[reset_password] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def send_confirmacion_renovacion_plan(nombre: str, correo: str, plan_nombre: str,
                                      cantidad_clases: int, fecha_vigencia: str, link_app: str,
                                      alumno_id: int = None) -> bool:
    """Confirmación de renovación - Admin validó el comprobante y el plan se extendió."""
    if not correo:
        return False
    titulo = f"¡Excelente decisión, {_escape_html(nombre or '')}! Tu plan ha sido renovado con éxito 🚀"
    saludo = (f"¡Felicidades, {_escape_html(nombre or '')}! Vemos que te gusta el ritmo y eso es mentalidad de la manada. "
              "El administrador ya validó tu comprobante de renovación y tu membresía ha sido extendida sin interrupciones.")
    cuerpo = (
        "<p>Aquí tienes los detalles actualizados de tu nuevo ciclo:</p>"
        f"<p><strong>Plan renovado:</strong> {_escape_html(str(plan_nombre or ''))}<br/>"
        f"<strong>Clases disponibles:</strong> {cantidad_clases} clases al mes<br/>"
        f"<strong>Nueva fecha de vigencia:</strong> Hasta el {fecha_vigencia}</p>"
        "<p>Tu cuenta sigue 100% activa y con acceso total al Performance Hub. Sigue agendando tus clases y destrozando tus metas.</p>"
        "<p>¡Nos vemos entrenando en el box!<br/>— El equipo de Urban Training Box 🏋️‍♂️</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Ir a mi panel", link_app)
    ok = _enviar(correo, f"¡Excelente decisión, {nombre}! Tu plan ha sido renovado con éxito 🚀", html,
                 alumno_id, tipo="confirmacion_renovacion")
    logger.info(f"[confirmacion_renovacion] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def send_confirmacion_plan(nombre: str, correo: str, plan_nombre: str,
                           cantidad_clases: int, fecha_vigencia: str, link_app: str,
                           alumno_id: int = None) -> bool:
    """Pago validado (PRIMERA vez) - plan activo con resumen.

    Copy distinto de la renovación: el alumno no "renueva", está activando su
    primer plan pago.
    """
    if not correo:
        return False
    titulo = f"¡{_escape_html(nombre or '')}, tu plan ya está ACTIVO! 🚀"
    saludo = (f"¡Felicidades, {_escape_html(nombre or '')}! El administrador validó tu comprobante "
              "y tu plan ya está activo.")
    cuerpo = (
        "<p>Aquí tienes el resumen de tu plan:</p>"
        f"<p><strong>Plan:</strong> {_escape_html(str(plan_nombre or ''))}<br/>"
        f"<strong>Clases disponibles:</strong> {cantidad_clases} clases al mes<br/>"
        f"<strong>Vigencia:</strong> Hasta el {fecha_vigencia}</p>"
        "<p>Ya puedes agendar tus clases, registrar tus marcas y acceder a todas "
        "las funciones del sistema.</p>"
        "<p>¡Nos vemos entrenando en el box!<br/>— El equipo de Urban Training Box 🏋️‍♂️</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Ir a mi panel", link_app)
    ok = _enviar(correo, f"¡{nombre}, tu plan ya está ACTIVO! 🚀", html,
                 alumno_id, tipo="confirmacion_plan")
    logger.info(f"[confirmacion_plan] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def send_confirmacion_plan_en_cola(nombre: str, correo: str, plan_nombre: str,
                                   link_app: str, alumno_id: int = None) -> bool:
    """Pago confirmado de un plan que queda EN COLA (renovación anticipada).

    El alumno pagó un plan nuevo mientras el actual sigue vigente: acá se le
    confirma que el cobro entró bien y que el plan nuevo se activará solo cuando
    el actual termine (por fecha o por créditos, lo que ocurra primero). No hay
    un correo aparte para la activación automática: ya se le avisa por la app.
    """
    if not correo:
        return False
    titulo = f"¡{_escape_html(nombre or '')}, tu pago está confirmado y tu plan queda en cola! 🎯"
    saludo = (f"¡Hola, {_escape_html(nombre or '')}! Recibimos tu pago correctamente y tu plan "
              f"<strong>{_escape_html(str(plan_nombre or ''))}</strong> quedó confirmado.")
    cuerpo = (
        "<p>Como todavía tienes un plan vigente, tu nueva membresía quedó "
        "reservada: seguirás con tu plan actual hasta que termine —por fecha o "
        "por créditos, lo que ocurra primero— y en ese momento el plan nuevo se "
        "activará automáticamente.</p>"
        "<p>No tienes que hacer nada más: te avisamos por la app y tu acceso "
        "continúa sin interrupciones.</p>"
        "<p>¡Nos vemos entrenando en el box!<br/>— El equipo de Urban Training Box 🏋️‍♂️</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Ir a mi panel", link_app)
    ok = _enviar(correo, f"¡{nombre}, tu pago está confirmado y tu plan queda en cola! 🎯", html,
                 alumno_id, tipo="plan_en_cola")
    logger.info(f"[plan_en_cola] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def send_confirmacion_plan_activado_cola(nombre: str, correo: str, plan_nombre: str,
                                         cantidad_clases: int, fecha_vigencia: str,
                                         link_app: str, alumno_id: int = None) -> bool:
    """Plan EN COLA activado automáticamente (terminó el plan anterior).

    Complementa a `send_confirmacion_plan_en_cola`: ese correo sale cuando el
    alumno paga un plan nuevo teniendo uno vigente (queda en cola); este sale
    cuando `activar_planes_en_cola` activa ese plan, sin intervención del admin.
    Reusa el asunto y la estructura de `send_confirmacion_plan`, pero con un
    `tipo` propio (`plan_activado_cola`) para distinguirlo en el log de correos.
    """
    if not correo:
        return False
    titulo = f"¡{_escape_html(nombre or '')}, tu plan ya está ACTIVO! 🚀"
    saludo = (f"¡Hola, {_escape_html(nombre or '')}! Tu plan anterior terminó y tu nueva membresía "
              f"<strong>{_escape_html(str(plan_nombre or ''))}</strong> quedó activa automáticamente.")
    cuerpo = (
        "<p>Aquí tienes el resumen de tu nuevo ciclo:</p>"
        f"<p><strong>Plan:</strong> {_escape_html(str(plan_nombre or ''))}<br/>"
        f"<strong>Clases disponibles:</strong> {cantidad_clases} clases al mes<br/>"
        f"<strong>Vigencia:</strong> Hasta el {fecha_vigencia}</p>"
        "<p>Tu acceso continúa sin interrupciones: ya puedes agendar tus clases, "
        "registrar tus marcas y acceder a todas las funciones del sistema.</p>"
        "<p>¡Nos vemos entrenando en el box!<br/>— El equipo de Urban Training Box 🏋️‍♂️</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Ir a mi panel", link_app)
    ok = _enviar(correo, f"¡{nombre}, tu plan ya está ACTIVO! 🚀", html,
                 alumno_id, tipo="plan_activado_cola")
    logger.info(f"[plan_activado_cola] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def send_plan_rechazado(nombre: str, correo: str, plan_nombre: str,
                        alumno_id: int = None, registrar: bool = True) -> bool:
    """Pago del plan que NO se completó (webhook: rechazo, cancelación o reembolso).

    Complementa la campana in-app (`notificaciones` tipo 'plan_rechazado', la
    escribe `services/pagos.py`): el alumno se entera de que el cobro no pasó y
    de que puede reintentarlo, en vez de quedarse esperando un plan que nunca
    se va a activar.

    El texto es NEUTRO a propósito: el mismo cierre cubre `rechazado`,
    `cancelado` y `reembolsado` (`ESTADOS_WEBHOOK_QUE_CIERRAN`), así que no se
    afirma quién rechazó el cobro ni que no se haya cobrado nunca. `tipo` y
    asunto se mantienen por compatibilidad con las notificaciones ya emitidas.

    No aplica a un rechazo MANUAL del admin: ese camino ya avisa al alumno con
    su propio texto y su motivo (`api/v1/solicitudes_planes.py`).
    """
    if not correo:
        return False
    nombre_seguro = _escape_html(nombre or "")
    plan_seguro = _escape_html(str(plan_nombre or "tu plan"))
    titulo = "❌ Tu pago no se pudo completar"
    saludo = (f"¡Hola, {nombre_seguro}! Tu pago del plan "
              f"<strong>{plan_seguro}</strong> no se completó, así que la "
              "membresía todavía NO quedó activa.")
    cuerpo = (
        "<p>El cobro no se concretó y tu solicitud quedó cerrada para que "
        "puedas intentarlo de nuevo.</p>"
        "<p>Puedes volver a intentarlo desde la app con otro medio de pago o "
        "con la misma tarjeta. Si el problema sigue, escríbenos y lo revisamos "
        "juntos.</p>"
        "<p>¡Te esperamos entrenando en el box!<br/>— El equipo de Urban "
        "Training Box 🏋️‍♂️</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Intentar de nuevo",
                     url_frontend("/alumno/solicitar-plan"))
    ok = _enviar(correo, "❌ Tu pago del plan no se pudo completar", html,
                 alumno_id, tipo="plan_rechazado", registrar=registrar)
    logger.info(f"[plan_rechazado] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def send_plan_expirado(nombre: str, correo: str, plan_nombre: str,
                       alumno_id: int = None, registrar: bool = True) -> bool:
    """Solicitud de plan EXPIRADA por falta de pago (job de expiración).

    Sólo se manda cuando la solicitud ya había sido visible para el admin (hubo
    un aviso real de Mercado Pago): un checkout abandonado sin ningún aviso de
    MP nunca se le mostró al alumno y no genera correo (ver
    `services/pagos.expirar_pendientes`).

    El texto no dice "rechazado": nadie rechazó nada, simplemente no se
    completó el pago a tiempo.
    """
    if not correo:
        return False
    nombre_seguro = _escape_html(nombre or "")
    plan_seguro = _escape_html(str(plan_nombre or "tu plan"))
    titulo = "⏳ Tu solicitud de plan expiró"
    saludo = (f"¡Hola, {nombre_seguro}! Tu solicitud del plan "
              f"<strong>{plan_seguro}</strong> expiró porque el pago no se "
              "completó a tiempo.")
    cuerpo = (
        "<p>La membresía NO quedó activa y no se te cobró nada. La solicitud se "
        "cerró para que puedas volver a intentarlo cuando quieras.</p>"
        "<p>Entra a la app y elige tu plan otra vez: el pago se hace online en "
        "unos minutos.</p>"
        "<p>¡Te esperamos entrenando en el box!<br/>— El equipo de Urban "
        "Training Box 🏋️‍♂️</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Volver a intentarlo",
                     url_frontend("/alumno/solicitar-plan"))
    ok = _enviar(correo, "⏳ Tu solicitud de plan expiró", html,
                 alumno_id, tipo="plan_expirado", registrar=registrar)
    logger.info(f"[plan_expirado] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def send_cobro_aprobado(nombre: str, correo: str, plan_nombre: str,
                        monto_clp: str, fecha_vigencia: str = None,
                        alumno_id: int = None, registrar: bool = True) -> bool:
    """Comprobante del COBRO MENSUAL aprobado (cobro automático de Mercado Pago).

    Complementa la campana del alumno (`notificaciones` tipo 'cobro_aprobado', la
    escribe `services/suscripciones_mp.py`): el alumno ve que el mes siguiente
    quedó pagado, con el monto y la fecha nueva, sin entrar a la app.

    `monto_clp` llega YA formateado ("$44.000") para que el correo y la campana
    digan exactamente lo mismo. `fecha_vigencia` es la del periodo pagado (día de
    Chile); si no se pudo calcular, el correo omite esa línea en vez de inventarla.
    """
    if not correo:
        return False
    nombre_seguro = _escape_html(nombre or "")
    plan_seguro = _escape_html(str(plan_nombre or "tu plan"))
    monto_seguro = _escape_html(str(monto_clp or ""))
    titulo = "✅ Tu pago mensual está confirmado"
    saludo = (f"¡Hola, {nombre_seguro}! Cobramos tu plan "
              f"<strong>{plan_seguro}</strong> y tu membresía sigue activa.")
    resumen = f"<strong>Monto cobrado:</strong> {monto_seguro}"
    if fecha_vigencia:
        resumen += (f"<br/><strong>Vigente hasta:</strong> "
                    f"{_escape_html(str(fecha_vigencia))}")
    cuerpo = (
        f"<p>Este es el comprobante de tu cobro automático:</p><p>{resumen}</p>"
        "<p>Puedes seguir agendando tus clases como siempre. Si ves algo raro en "
        "el monto, escríbenos y lo revisamos juntos.</p>"
        "<p>¡Nos vemos entrenando en el box!<br/>— El equipo de Urban Training "
        "Box 🏋️‍♂️</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Ver mis membresías",
                     url_frontend("/alumno/mi-historial?seccion=membresias"))
    ok = _enviar(correo, "✅ Tu pago mensual está confirmado", html,
                 alumno_id, tipo="cobro_aprobado", registrar=registrar)
    logger.info(f"[cobro_aprobado] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def send_cobro_rechazado(nombre: str, correo: str, plan_nombre: str,
                         alumno_id: int = None, registrar: bool = True) -> bool:
    """El COBRO MENSUAL no se completó (Mercado Pago lo rechazó).

    Texto NEUTRO y accionable, el mismo de la campana (tipo 'cobro_rechazado'):
    Mercado Pago reintenta solo, así que NO se le pide al alumno pagar de nuevo —
    sólo revisar su medio de pago para que el reintento no vuelva a fallar.
    """
    if not correo:
        return False
    nombre_seguro = _escape_html(nombre or "")
    plan_seguro = _escape_html(str(plan_nombre or "tu plan"))
    titulo = "⚠️ Tu pago mensual no se completó"
    saludo = (f"¡Hola, {nombre_seguro}! El cobro mensual de tu plan "
              f"<strong>{plan_seguro}</strong> no se completó.")
    cuerpo = (
        "<p><strong>Mercado Pago reintentará el cobro automáticamente.</strong> "
        "Si quieres evitar cortes en tu plan, revisa tu medio de pago en la app: "
        "una tarjeta vencida, sin cupo o rechazada por el banco son las causas "
        "más comunes.</p>"
        "<p>Si el problema sigue, escríbenos y lo revisamos juntos.</p>"
        "<p>¡Te esperamos entrenando en el box!<br/>— El equipo de Urban Training "
        "Box 🏋️‍♂️</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Revisar mi medio de pago",
                     url_frontend("/alumno/solicitar-plan"))
    ok = _enviar(correo, "⚠️ Tu pago mensual no se completó", html,
                 alumno_id, tipo="cobro_rechazado", registrar=registrar)
    logger.info(f"[cobro_rechazado] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def send_suscripcion_cancelada(nombre: str, correo: str, plan_nombre: str,
                               fecha_vigencia: str = None,
                               alumno_id: int = None,
                               registrar: bool = True) -> bool:
    """El cobro automático quedó CANCELADO. **El acceso NO se corta.**

    El alumno conserva el periodo que ya pagó: `fecha_vigencia` es el último día con
    acceso (lo calcula el llamador con `vigente_el_dia`). Cuando ese día termine, el
    job lo pasa a `vencido` como a cualquier otro plan: la FECHA manda, no el aviso de
    Mercado Pago. Si el periodo ya venció, el llamador NO manda la fecha y el correo no
    promete ningún acceso.
    """
    if not correo:
        return False
    nombre_seguro = _escape_html(nombre or "")
    plan_seguro = _escape_html(str(plan_nombre or "tu plan"))
    titulo = "🚫 Tu cobro automático quedó cancelado"
    saludo = (f"¡Hola, {nombre_seguro}! Cancelaste el cobro automático de tu plan "
              f"<strong>{plan_seguro}</strong> en Mercado Pago.")
    if fecha_vigencia:
        detalle = ("<p><strong>Tu acceso sigue hasta el "
                   f"{_escape_html(str(fecha_vigencia))}</strong>: es el periodo que ya "
                   "pagaste.</p>")
    else:
        detalle = ("<p>Tu periodo pagado ya terminó, así que el acceso quedó "
                   "deshabilitado.</p>")
    cuerpo = (
        f"{detalle}<p>Para seguir entrenando, compra un plan desde la app: el pago se "
        "hace online en unos minutos y el acceso se habilita al confirmarse.</p>"
        "<p>Si cancelaste por un problema con el cobro, escríbenos y lo revisamos "
        "juntos.</p>"
        "<p>¡Te esperamos entrenando en el box!<br/>— El equipo de Urban Training "
        "Box 🏋️‍♂️</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Comprar un plan",
                     url_frontend("/alumno/solicitar-plan"))
    ok = _enviar(correo, "🚫 Tu cobro automático quedó cancelado", html,
                 alumno_id, tipo="susc_cancelada", registrar=registrar)
    logger.info(f"[susc_cancelada] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def send_suscripcion_pausada(nombre: str, correo: str, plan_nombre: str,
                             fecha_vigencia: str = None,
                             alumno_id: int = None,
                             registrar: bool = True) -> bool:
    """El cobro automático quedó PAUSADO. **El acceso NO se corta.**

    Misma regla que la cancelación: el alumno conserva el periodo pagado hasta
    `fecha_vigencia` (el llamador la manda sólo si sigue vigente). La única diferencia
    con `send_suscripcion_cancelada` es el texto (pausa vs. cancelación) y el `tipo`
    con el que queda registrado en `notificaciones_enviadas`.
    """
    if not correo:
        return False
    nombre_seguro = _escape_html(nombre or "")
    plan_seguro = _escape_html(str(plan_nombre or "tu plan"))
    titulo = "⏸️ Tu cobro automático quedó en pausa"
    saludo = (f"¡Hola, {nombre_seguro}! Pausaste el cobro automático de tu plan "
              f"<strong>{plan_seguro}</strong> en Mercado Pago.")
    if fecha_vigencia:
        detalle = ("<p><strong>Tu acceso sigue hasta el "
                   f"{_escape_html(str(fecha_vigencia))}</strong>: es el periodo que ya "
                   "pagaste.</p>")
    else:
        detalle = ("<p>Tu periodo pagado ya terminó, así que el acceso quedó "
                   "deshabilitado.</p>")
    cuerpo = (
        f"{detalle}<p>Cuando quieras retomar, compra un plan desde la app: el pago se "
        "hace online en unos minutos y el acceso se habilita al confirmarse.</p>"
        "<p>Si la pausa fue un error, escríbenos y lo revisamos juntos.</p>"
        "<p>¡Te esperamos entrenando en el box!<br/>— El equipo de Urban Training "
        "Box 🏋️‍♂️</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Comprar un plan",
                     url_frontend("/alumno/solicitar-plan"))
    ok = _enviar(correo, "⏸️ Tu cobro automático quedó en pausa", html,
                 alumno_id, tipo="suscripcion_pausada", registrar=registrar)
    logger.info(f"[suscripcion_pausada] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def send_confirmacion_pedido(nombre: str, correo: str, producto_nombre: str,
                             cantidad: int, total: int, link_app: str,
                             alumno_id: int = None) -> bool:
    """Confirmación de compra en el Bazar (pedido creado, estado 'pendiente')."""
    if not correo:
        return False
    titulo = "¡Compra confirmada! 🛍️"
    saludo = f"Hola {_escape_html(nombre.split()[0])}, recibimos tu pedido del Bazar."
    cuerpo = (
        f"<p><strong>Producto:</strong> {_escape_html(str(producto_nombre or ''))}<br/>"
        f"<strong>Cantidad:</strong> {cantidad}<br/>"
        f"<strong>Total:</strong> ${total:,} CLP</p>"
        "<p>El administrador va a validar tu pedido y te avisará cuando esté "
        "listo para retirar.</p>"
        "<p>¡Gracias por comprar en Urban Training Box!<br/>"
        "— El equipo de Urban Training Box 🏋️‍♂️</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Ver mis pedidos", link_app)
    ok = _enviar(correo, "¡Compra confirmada! 🛍️", html,
                 alumno_id, tipo="confirmacion_pedido")
    logger.info(f"[confirmacion_pedido] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def send_alerta_stock_bajo(producto_nombre: str, stock_actual: int,
                           stock_minimo: int, tenant_id: int) -> bool:
    """Alerta al admin del box cuando un producto del Bazar queda bajo su umbral.

    Destinatario: primer admin ACTIVO del tenant (mismo patrón que
    `enviar_email_solicitud_admin`). No se registra en `notificaciones_enviadas`
    (esa tabla exige `alumno_id` NOT NULL y aquí el destinatario es el admin):
    la dedupe del ciclo la hace el flag `productos.alerta_stock_enviada`
    (ver `crear_pedido` en pedidos.py y el reset en PUT /productos/{id}).
    """
    if not tenant_id:
        return False
    correo_admin = None
    admin_nombre = None
    try:
        from app.db.database import SessionLocal
        from app.models.usuario import Usuario, RolUsuario
        db = SessionLocal()
        admin = db.query(Usuario).filter(
            Usuario.tenant_id == tenant_id,
            Usuario.rol == RolUsuario.administrador,
            # T12: `estado` es la fuente de verdad del "habilitado" (`activo` es derivado).
            Usuario.estado == "activo",
        ).order_by(Usuario.id).first()
        correo_admin = admin.correo if admin else None
        admin_nombre = admin.nombre if admin else None
        db.close()
    except Exception as e:
        logger.warning(f"No se pudo obtener admin para alerta de stock: {e}")
    if not correo_admin:
        logger.warning(
            f"No hay admin con correo para alerta de stock bajo (tenant={tenant_id})")
        return False

    titulo = "🚨 Stock bajo en el Bazar"
    saludo = "Uno de tus productos del Bazar quedó bajo su stock mínimo."
    cuerpo = (
        f"<p><strong>Producto:</strong> {_escape_html(str(producto_nombre or ''))}<br/>"
        f"<strong>Stock actual:</strong> {stock_actual}<br/>"
        f"<strong>Stock mínimo:</strong> {stock_minimo}</p>"
        "<p>Repón stock o ajusta el umbral del producto para desactivar esta alerta.</p>"
    )
    url = url_frontend("/admin/bazar")
    html = _template(titulo, saludo, cuerpo, "Ir al Bazar", url)
    ok = _enviar(correo_admin, "🚨 Stock bajo en el Bazar", html,
                 None, tipo="alerta_stock_bajo",
                 destinatario_nombre=admin_nombre, destinatario_rol="administrador",
                 tenant_id=tenant_id)
    logger.info(
        f"[alerta_stock_bajo] {'EXITOSO' if ok else 'FALLIDO'} -> "
        f"{correo_admin} ({producto_nombre}, stock={stock_actual})")
    return ok


# ═══════════════════════════════════════════════════════════════════════════════
#  CORREOS MANUALES del panel (los dispara un HUMANO, no el scheduler)
#
#  Regla común de los tres:
#    * se REGISTRAN con un `tipo` PROPIO (`*_manual`), distinto del que usa la
#      alerta automática equivalente: el índice único parcial
#      `uq_notif_alumno_tipo_dia (alumno_id, tipo, dia_chile)` los mantiene en
#      carriles separados, así que un envío manual NUNCA bloquea ni cuenta como
#      alerta del scheduler (y al revés);
#    * `registrar` NO tiene default: la fila de `notificaciones_enviadas` la
#      escribe el endpoint con `_reclamar_envio` ANTES de mandar (dedupe atómico
#      del día); si `email_service` registrara, habría DOS filas por envío.
# ═══════════════════════════════════════════════════════════════════════════════

def render_email_clase_prueba(nombre: str, dias_inscrito: int) -> tuple:
    """Invitación a USAR el crédito de prueba (alumno 🟡: aún no toma la clase).

    `dias_inscrito` son días de CHILE desde el alta (0 = hoy). El asunto y el HTML
    son los MISMOS que manda el envío real: el preview del panel no puede derivar.
    """
    asunto = "🎟️ Tu clase de prueba sigue disponible"
    titulo = "Tu clase de prueba te espera"
    saludo = f"¡Hola, {_escape_html(nombre or '')}!"
    cuando = ("hoy mismo" if dias_inscrito <= 0
              else f"hace {dias_inscrito} día{'s' if dias_inscrito != 1 else ''}")
    cuerpo = (
        f"<p>Te inscribiste {cuando} y todavía tienes tu "
        "<strong>clase de prueba gratis</strong> disponible (1 crédito, sin costo).</p>"
        "<p>Reserva el horario que más te acomode y ven a conocer el box: "
        "te acompañamos durante toda tu primera clase.</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Reservar mi clase de prueba",
                     url_frontend("/alumno/mis-reservas"))
    return asunto, html


def render_email_contratar_plan(nombre: str) -> tuple:
    """Invitación a CONTRATAR un plan (alumno 🔵: ya tomó la prueba, sin plan)."""
    asunto = "🏆 ¿Seguimos entrenando con nosotros?"
    titulo = "Tu clase de prueba fue el primer paso"
    saludo = f"¡Hola, {_escape_html(nombre or '')}!"
    cuerpo = (
        "<p>¡Ya tomaste tu clase de prueba y esperamos que te haya gustado!</p>"
        "<p>Elige el plan que más te acomode, paga y sube tu comprobante: el equipo "
        "activa tu membresía para que sigas entrenando sin cortar el ritmo.</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Elegir mi plan",
                     url_frontend("/alumno/solicitar-plan"))
    return asunto, html


def render_email_invitacion_externa(nombre_invitado: str, nombre_coach: str) -> tuple:
    """Invitación GENÉRICA a alguien que todavía NO existe en el sistema (Parte H).

    El coach escribe nombre + correo libre desde su panel. A diferencia de
    `render_email_clase_prueba` (que le habla a un alumno YA inscrito en prueba), acá no
    hay alumno en la BD todavía: el CTA manda a la landing pública de registro.
    """
    asunto = f"🥊 {nombre_invitado}, {nombre_coach} te invita a tu clase de prueba"
    titulo = "Tu clase de prueba te espera"
    saludo = f"¡Hola, {_escape_html(nombre_invitado or '')}!"
    cuerpo = (
        f"<p><strong>{_escape_html(str(nombre_coach or ''))}</strong> te invita a tomar tu "
        "<strong>clase de prueba</strong> en Urban Training Box.</p>"
        "<p>Ven a conocer el box, entrena con nosotros y vive la experiencia CrossFit "
        "desde el primer día. Sin costo y sin compromiso.</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Registrarme y agendar mi clase",
                     url_frontend("/landing"))
    return asunto, html


def render_email_aviso_retiro(nombre: str, producto: str, cantidad: int,
                              codigo: str) -> tuple:
    """Recordatorio MANUAL de retiro del Bazar (pedido validado, sin retirar).

    Es ADICIONAL a la campana automática `pedido_validado` (que ya viaja al alumno
    al validar): esto es un correo con el código, no la reemplaza ni la duplica.
    """
    asunto = f"🎁 {nombre}, tu pedido te espera en el box"
    titulo = "Tu pedido está listo para retirar"
    saludo = f"¡Hola, {_escape_html(nombre or '')}!"
    cuerpo = (
        f"<p><strong>{_escape_html(str(producto or ''))}</strong> x{cantidad} ya está validado y te espera "
        "en el mesón del box.</p>"
        "<p>Muestra este código al retirarlo:</p>"
        f"<p style=\"text-align:center;font-size:26px;font-weight:bold;"
        f"letter-spacing:2px;color:#09090b;margin:16px 0;\">{codigo}</p>"
        "<p>Si ya lo retiraste, ignora este correo.</p>"
    )
    html = _template(titulo, saludo, cuerpo, "Ver mis pedidos",
                     url_frontend("/alumno/mis-pedidos"))
    return asunto, html


def send_clase_prueba(nombre: str, correo: str, dias_inscrito: int,
                      registrar: bool) -> bool:
    """Manda la invitación a usar el crédito de prueba (tipo `prueba_clase_manual`)."""
    if not correo:
        return False
    asunto, html = render_email_clase_prueba(nombre, dias_inscrito)
    ok = _enviar(correo, asunto, html, None,
                 tipo="prueba_clase_manual", registrar=registrar)
    logger.info(f"[prueba_clase_manual] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def send_contratar_plan(nombre: str, correo: str, registrar: bool) -> bool:
    """Manda la invitación a contratar plan (tipo `prueba_plan_manual`)."""
    if not correo:
        return False
    asunto, html = render_email_contratar_plan(nombre)
    ok = _enviar(correo, asunto, html, None,
                 tipo="prueba_plan_manual", registrar=registrar)
    logger.info(f"[prueba_plan_manual] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def send_invitacion_externa(nombre_invitado: str, correo: str, nombre_coach: str,
                            tenant_id: int = None, registrar: bool = True) -> bool:
    """Manda la invitación externa a una persona que aún no existe (tipo `invitacion_externa_manual`).

    El destinatario es un LEAD (no un alumno): se registra con `destinatario_rol="lead"` para que
    quede visible en /admin/notificaciones, igual que la solicitud de prueba de un alumno nuevo.
    """
    if not correo:
        return False
    asunto, html = render_email_invitacion_externa(nombre_invitado, nombre_coach)
    ok = _enviar(correo, asunto, html, None,
                 tipo="invitacion_externa_manual", registrar=registrar,
                 destinatario_nombre=nombre_invitado, destinatario_rol="lead",
                 tenant_id=tenant_id)
    logger.info(f"[invitacion_externa_manual] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def send_aviso_retiro(nombre: str, correo: str, producto: str, cantidad: int,
                      codigo: str, registrar: bool) -> bool:
    """Manda el recordatorio de retiro (tipo `pedido_recordatorio_manual`)."""
    if not correo:
        return False
    asunto, html = render_email_aviso_retiro(nombre, producto, cantidad, codigo)
    ok = _enviar(correo, asunto, html, None,
                 tipo="pedido_recordatorio_manual", registrar=registrar)
    logger.info(f"[pedido_recordatorio_manual] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


# ═══════════════════════════════════════════════════════════════════════════════
#  PROMOCIÓN DE RECUPERACIÓN (migración BoxMagic, Fase 2)
#  Correo DEDICADO a una oferta puntual para un alumno inactivo: NO es uno de los
#  correos genéricos de Fidelización, porque el texto tiene que nombrar el beneficio
#  EXACTO (5 días, 20 %, $10.000) y su fecha de vencimiento. Los valores válidos de
#  `tipo_beneficio` son los de `promociones_recuperacion` (import perezoso del
#  modelo: este módulo no importa modelos al cargarse, igual que `_registrar_envio`).
# ═══════════════════════════════════════════════════════════════════════════════

def _beneficio_promocion_humano(tipo_beneficio: str, cantidad: int) -> str:
    """Traduce (tipo_beneficio, cantidad) a lenguaje humano.

    'dias_gratis' + 5 -> '5 clases gratis'  (el tipo se llama "días" por historia,
                                            pero son CLASES: el Beneficio que nace es
                                            `clases_gratis`)
    'descuento_porcentaje' + 20 -> '20% de descuento'
    'descuento_monto' + 10000 -> '$10.000 de descuento' (LEGADO: hay filas históricas
                                que el panel tiene que poder mostrar; ya no se ofrece)

    Un tipo desconocido devuelve un texto GENÉRICO a propósito: es preferible un
    correo que no promete nada raro a uno que invente un beneficio que el box no
    ofreció (el endpoint que crea la promoción ya valida el tipo).
    """
    from app.models.promocion_recuperacion import (
        TIPO_BENEFICIO_DESCUENTO_MONTO, TIPO_BENEFICIO_DESCUENTO_PORCENTAJE,
        TIPO_BENEFICIO_DIAS_GRATIS,
    )
    cantidad = int(cantidad or 0)
    if tipo_beneficio == TIPO_BENEFICIO_DIAS_GRATIS:
        clases = f"{cantidad} clase" + ("" if cantidad == 1 else "s")
        return f"{clases} gratis"
    if tipo_beneficio == TIPO_BENEFICIO_DESCUENTO_PORCENTAJE:
        return f"{cantidad}% de descuento"
    if tipo_beneficio == TIPO_BENEFICIO_DESCUENTO_MONTO:
        # CLP: separador de miles con punto y sin decimales (formato chileno).
        return f"${cantidad:,}".replace(",", ".") + " de descuento"
    return "un beneficio especial"


def render_email_promocion_recuperacion(nombre: str, tipo_beneficio: str,
                                        cantidad: int, vence_en) -> tuple:
    """Renderiza (asunto, html) del correo de recuperación: invitación a VOLVER.

    Fuente ÚNICA del copy: la usan el envío real (`enviar_email_promocion_recuperacion`),
    la vista previa del panel y (por eso) los tests, así el alumno recibe exactamente lo
    que el panel configuró.

    El correo cuenta TRES cosas y sólo tres: (1) hay una plataforma nueva y el atractivo
    concreto es el Performance Hub (RM + progreso); (2) el beneficio EXACTO que se le
    ofreció y hasta cuándo vale, junto con su clase de prueba gratis; (3) UN solo botón,
    "Quiero volver al box", que lleva a `/landing`, el formulario público de alumno nuevo.
    Ahí el candidato se registra como cualquier lead y la oferta se engancha sola en
    `POST /registro/alumno-nuevo` (`promociones_recuperacion_service`), que cruza el correo
    con la promoción pendiente. `/login` no sirve para este correo: un candidato de
    recuperación todavía NO tiene cuenta y no puede hacer nada ahí. Antes el botón
    apuntaba a `/alumno/mis-reservas` o a `/alumno/solicitar-plan`, pantallas que un
    alumno que vuelve todavía no puede alcanzar.

    `vence_en` es la fecha REAL de la oferta: una promoción sin fecha es una promoción que
    el alumno no sabe hasta cuándo puede usar.
    """
    from app.models.promocion_recuperacion import TIPO_BENEFICIO_DESCUENTO_PORCENTAJE

    primer_nombre = (nombre or "Atleta").split()[0]
    beneficio = _beneficio_promocion_humano(tipo_beneficio, cantidad)
    fecha = formatear_fecha_es(vence_en) if vence_en else None
    hasta = f"hasta el <strong>{fecha}</strong>" if fecha else "por tiempo limitado"

    titulo = "Te guardamos un lugar en el box"
    saludo = (f"¡Hola {_escape_html(primer_nombre)}! Hace tiempo que no te vemos entrenando con "
              "nosotros, y queremos que vuelvas — pero esta vez con algo que antes no "
              "tenías.")
    # El cierre cambia según el beneficio: "usa tu descuento" no le dice nada a quien se
    # le regalaron clases (y al revés).
    cierre = ("usa tu descuento cuando elijas tu plan"
              if tipo_beneficio == TIPO_BENEFICIO_DESCUENTO_PORCENTAJE
              else "usa tus clases gratis cuando quieras")
    cuerpo = (
        "Estrenamos una nueva plataforma para que vivas el box de otra forma: agenda tus "
        "clases desde el celular, lleva el registro de tus marcas personales en el "
        "Performance Hub (anota tus RM, mira cómo progresas, recibe tips para seguir "
        "mejorando), y mucho más.<br><br>"
        f"Para que vuelvas con todo, te tenemos <strong>{beneficio}</strong> esperándote, "
        f"válido {hasta}. Y tienes tu clase de prueba gratis lista para cuando quieras — "
        "ven, prueba la plataforma nueva, siente de nuevo la energía del box, y "
        f"{cierre}. Solo te toma un par de minutos crear tu acceso. Una vez adentro, "
        "agenda tu clase y nosotros te acompañamos en el regreso.")

    asunto = f"🔥 {primer_nombre}, tenemos algo nuevo que te va a encantar"
    return asunto, _template(titulo, saludo, cuerpo,
                             "Quiero volver al box", url_frontend("/landing"))


def enviar_email_promocion_recuperacion(alumno: dict, tipo_beneficio: str,
                                        cantidad: int, vence_en) -> tuple:
    """Manda la oferta de recuperación (tipo `migracion_promocion`) -> (ok, notificacion_id).

    El segundo elemento es la fila de `notificaciones_enviadas` que acaba de crear
    `_enviar` (o `None` si el envío falló o no se pudo registrar): es lo que permite
    ligar la oferta a su correo en `promociones_recuperacion.notificacion_id`, igual
    que `beneficios.notificacion_id`.

    Sin correo no se intenta nada: devuelve `(False, None)` y el que llama decide
    (la oferta se guarda igual, best-effort).
    """
    nombre = (alumno or {}).get("nombre") or "Atleta"
    correo = (alumno or {}).get("correo") or ""
    if not correo:
        return False, None
    asunto, html = render_email_promocion_recuperacion(
        nombre, tipo_beneficio, cantidad, vence_en)
    ok, notificacion_id = enviar_renderizado_con_id(
        correo, asunto, html, alumno_id=(alumno or {}).get("id"),
        tipo="migracion_promocion", tenant_id=(alumno or {}).get("tenant_id"))
    logger.info(f"[migracion_promocion] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok, notificacion_id


def render_email_migracion_boxmagic(nombre: str, link: str) -> tuple:
    """Renderiza (asunto, html) del correo de ACTIVACIÓN de un candidato BoxMagic.

    Fuente ÚNICA del copy: la usan el envío real (`enviar_email_migracion_boxmagic`)
    y los tests, así el alumno recibe exactamente el texto aprobado. Pasa por
    `_template()` como todos los correos del sistema (encabezado de marca, botón
    naranja y pie con el contacto del box), no arma su propio HTML.

    El link es de un solo uso y lo genera el endpoint de envío masivo
    (`/migracion/activar?token=...`); acá sólo se incrusta en el botón.
    """
    asunto = ("Tu cuenta de Urban Training Box ahora es digital - "
              "activa tu acceso aqui")
    titulo = "Tu cuenta ahora es digital"
    # El nombre viene del padrón (texto libre): se escapa antes de insertarlo en el
    # HTML. Sin esto, un nombre con `<`, `>` o `&` rompe el markup del correo.
    saludo = f"Hola {_escape_html(nombre or '')},"
    # Texto aprobado por el box: se copia TAL CUAL (sin tildes ni cambios de
    # redacción). Va como un solo párrafo, igual que el resto de los correos.
    cuerpo = (
        "Urban Training Box esta pasando a un nuevo sistema de gestion - y viene "
        "con hartas cosas nuevas: Tu Performance Hub (todas tus marcas y metricas "
        "de rendimiento en un solo lugar), Tu evolucion (ve tu progreso a traves "
        "del tiempo, clase a clase), El Bazar (pide tus productos y accesorios del "
        "box directo desde la app), y tus clases/plan/pagos todo desde un solo "
        "lugar. Si todavia tienes clases o creditos pendientes en BoxMagic se "
        "mantienen sin cambios hasta que se agoten. Despues de activar tu cuenta y "
        "entrar por primera vez te va a aparecer un aviso para instalar la app en "
        "la pantalla principal de tu telefono.")
    # Nota para usuarios de iPhone: va DESPUÉS del párrafo y ANTES del botón, como
    # caja destacada. Copy aprobado (sin tildes); sin emojis ni íconos. Se pasa a
    # `_template` por el slot `bloque_extra` para no duplicar la estructura.
    nota_iphone = (
        '<div style="background-color:#fff7ed;border:1px solid #fdba74;'
        'border-radius:8px;padding:12px 14px;color:#7c2d12;font-size:14px;'
        'line-height:1.55;margin-top:14px;">'
        '<strong>Si usas iPhone:</strong> abre este correo en Safari para activar '
        'tu cuenta. Despues de entrar, toca Compartir y luego Agregar a pantalla '
        'de inicio para instalar la app.'
        '</div>')
    return asunto, _template(titulo, saludo, cuerpo, "Activar mi cuenta", link,
                             bloque_extra=nota_iphone)


def enviar_email_migracion_boxmagic(candidato: dict, link: str) -> bool:
    """Manda el correo de activación a UN candidato del padrón (tipo propio).

    El destinatario todavía NO es un `Usuario` del SaaS: se manda con `alumno_id=None`
    y los datos del padrón en `destinatario_*`, para que el envío aparezca igual en
    /admin/notificaciones. `destinatario_rol='lead'` deja claro que no es un alumno
    con cuenta (el comentario de `notificaciones_enviadas` reserva NULL para alumno).

    Sin correo no se intenta nada: devuelve `False` y el envío masivo cuenta el
    candidato como omitido/fallido según corresponda.
    """
    nombre = (candidato or {}).get("nombre") or "Atleta"
    correo = (candidato or {}).get("correo") or ""
    if not correo:
        return False
    asunto, html = render_email_migracion_boxmagic(nombre, link)
    ok = _enviar(
        correo, asunto, html, None, tipo="migracion_activacion",
        destinatario_nombre=nombre, destinatario_rol="lead",
        tenant_id=(candidato or {}).get("tenant_id"))
    logger.info(
        f"[migracion_activacion] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


# ── "Cargar plan existente" (traspaso desde BoxMagic) ─────────────────────────
# El alumno ya tenia un plan en el sistema antiguo y el admin se lo carga a mano
# en la ficha (la plata ya se cobro alla). Este correo es OPCIONAL (por defecto el
# envio esta APAGADO desde el panel) y el texto es PROVISIONAL (sin tildes, como el
# correo de activacion): el box lo tiene que aprobar antes de encenderlo.
def render_email_plan_cargado(nombre: str, plan: str, clases, fecha) -> tuple:
    """Renderiza (asunto, html) del correo "Tu plan ya esta cargado".

    Fuente UNICA del copy: la usan el envio real (`enviar_email_plan_cargado`) y los
    tests, asi el alumno recibe exactamente el texto aprobado. Pasa por `_template()`
    como todos los correos del sistema (encabezado de marca, boton naranja y pie con
    el contacto del box); no arma su propio HTML.

    `clases=None` = plan ILIMITADO: el cuerpo omite el "te quedan N clases".
    El nombre y el plan vienen del padron (texto libre): se ESCAPAN antes de
    insertarlos en el HTML (mismo criterio que `render_email_migracion_boxmagic`).
    """
    asunto = "Tu plan ya esta cargado en Urban Training Box"
    titulo = "Tu plan ya esta cargado"
    saludo = f"Hola {_escape_html(nombre or '')},"
    fecha_txt = formatear_fecha_es(fecha)
    plan_seguro = _escape_html(plan or "")
    if clases is None:
        cuerpo = (f"Cargamos tu plan {plan_seguro} en la nueva app. "
                  f"Vence el {fecha_txt}. Ya puedes reservar tus clases desde la app.")
    else:
        cuerpo = (f"Cargamos tu plan {plan_seguro} en la nueva app. "
                  f"Te quedan {int(clases)} clases y vence el {fecha_txt}. "
                  f"Ya puedes reservar tus clases desde la app.")
    url = url_frontend("/login")
    return asunto, _template(titulo, saludo, cuerpo, "Ir a la app", url)


def enviar_email_plan_cargado(nombre: str, correo: str, plan: str, clases, fecha,
                              alumno_id: int = None, tenant_id: int = None) -> bool:
    """Manda el correo "Tu plan ya esta cargado" a UN alumno (tipo propio).

    Best-effort: devuelve `True/False` (lo que devuelve `_enviar`) para que el endpoint
    de "cargar plan existente" informe `correo_enviado` sin que un fallo de correo
    rompa la carga del plan. Sin correo no se intenta nada (`False`).
    """
    if not (correo or "").strip():
        return False
    asunto, html = render_email_plan_cargado(nombre, plan, clases, fecha)
    ok = _enviar(correo, asunto, html, alumno_id=alumno_id, tipo="plan_cargado",
                 destinatario_nombre=nombre, tenant_id=tenant_id)
    logger.info(f"[plan_cargado] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


# ── PLAN DIFERIDO ("paga despues", migracion 106) ────────────────────────────
# Dos correos con el mismo molde visual del resto (encabezado de marca, fondo
# #f4f4f5, cuerpo blanco, pie "Urban Training Box — CrossFit Maipú"), mobile
# first (ancho max 600, cuerpo 17-18 px) y SIN boton de "Reservar clase" ni
# emojis. El texto de usuario (nombre, plan) se escapa con `_escape_html`.
def _clp(monto) -> str:
    """Monto en CLP con separador de miles chileno ("$55.000")."""
    try:
        return f"${int(monto):,}".replace(",", ".")
    except (TypeError, ValueError):
        return "$0"


def _correo_urban(cuerpo_html: str, franja_html: str = "") -> str:
    """Estructura comun de los correos de plan diferido (mismo molde que `_template`).

    Igual que `_template` deja `PLACEHOLDER_CONTACTO`: `render_con_contacto`
    (dentro de `_enviar`) lo reemplaza por el WhatsApp del box.
    """
    return f"""<!DOCTYPE html>
<html><body style="margin:0;padding:0;background-color:#f4f4f5;font-family:Arial,Helvetica,sans-serif;">
<div style="max-width:600px;margin:0 auto;background-color:#ffffff;">
  <div style="background-color:#09090b;padding:20px 16px;text-align:center;">
    {encabezado_marca()}
  </div>
  {franja_html}
  <div style="padding:26px 20px 30px;">
    {cuerpo_html}
    {PLACEHOLDER_CONTACTO}
  </div>
  <div style="background-color:#f4f4f5;padding:16px 20px;text-align:center;color:#71717a;font-size:12px;">
    <p style="margin:0;">Urban Training Box — CrossFit Maipú</p>
  </div>
</div>
</body></html>"""


def _seccion_urban(titulo: str, texto: str) -> str:
    """Bloque con titulo chico naranja en mayusculas y su parrafo."""
    return (
        '<div style="margin:22px 0 0;">'
        '<p style="margin:0 0 6px;color:#f97316;font-size:13px;font-weight:bold;'
        'letter-spacing:1.5px;font-family:Arial,sans-serif;">'
        f'{titulo}</p>'
        '<p style="margin:0;color:#3f3f46;font-size:17px;line-height:1.6;'
        f'font-family:Arial,sans-serif;">{texto}</p>'
        '</div>'
    )


def _fila_detalle_urban(etiqueta: str, valor: str) -> str:
    """Una fila de la tabla de detalle del correo (etiqueta / valor)."""
    return (
        '<tr>'
        '<td style="padding:12px 14px;border-top:1px solid #e4e4e7;'
        'color:#71717a;font-size:15px;font-family:Arial,sans-serif;">'
        f'{etiqueta}</td>'
        '<td style="padding:12px 14px;border-top:1px solid #e4e4e7;'
        'color:#09090b;font-size:16px;font-weight:bold;text-align:right;'
        f'font-family:Arial,sans-serif;">{valor}</td>'
        '</tr>'
    )


def _tabla_detalle_urban(filas_html: str, ultima_html: str = "") -> str:
    """Tabla con sombra suave y borde, con cabecera naranja claro."""
    return (
        '<div style="margin:22px 0 0;border:1px solid #e4e4e7;border-radius:10px;'
        'overflow:hidden;box-shadow:0 2px 6px rgba(9,9,11,0.08);">'
        '<div style="background-color:#ffedd5;padding:12px 14px;">'
        '<p style="margin:0;color:#9a3412;font-size:13px;font-weight:bold;'
        'letter-spacing:1.5px;font-family:Arial,sans-serif;">'
        'DETALLE DE TU PLAN</p>'
        '</div>'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="border-collapse:collapse;background-color:#ffffff;">'
        f'{filas_html}{ultima_html}'
        '</table>'
        '</div>'
    )


def render_email_pago_diferido_cargado(nombre: str, plan: str, monto,
                                       fecha_pago) -> tuple:
    """Renderiza `(asunto, html)` del correo "tu plan ya esta activo, pagas despues".

    Fuente UNICA del copy: la usan el envio real
    (`enviar_email_pago_diferido_cargado`) y los tests. Sin boton de "Reservar
    clase" (la accion es pagar cuando llegue la fecha) y sin emojis.
    """
    nombre_txt = (nombre or "").strip() or "Atleta"
    plan_txt = (plan or "").strip() or "tu plan"
    nombre_seguro = _escape_html(nombre_txt)
    plan_seguro = _escape_html(plan_txt)
    saldo = _clp(monto)
    fecha_txt = formatear_fecha_es(fecha_pago) if fecha_pago else ""
    asunto = f"Tu plan {plan_txt} ya está activo, pagas después"

    franja = (
        '<div style="background-color:#f97316;padding:20px 20px;">'
        '<p style="margin:0;color:#ffffff;font-size:21px;font-weight:900;'
        'line-height:1.25;font-family:Arial,sans-serif;">'
        'Aquí nadie entrena solo.</p>'
        '<p style="margin:8px 0 0;color:#ffffff;font-size:17px;line-height:1.5;'
        'font-family:Arial,sans-serif;">'
        f'Hola, {nombre_seguro}. Tu plan {plan_seguro} ya está activo.</p>'
        '</div>'
    )
    ultima = (
        '<tr>'
        '<td style="padding:14px;border-top:1px solid #e4e4e7;color:#09090b;'
        'font-size:17px;font-weight:bold;font-family:Arial,sans-serif;">'
        'Saldo a pagar</td>'
        '<td style="padding:14px;border-top:1px solid #e4e4e7;color:#f97316;'
        'font-size:26px;font-weight:900;text-align:right;'
        f'font-family:Arial,sans-serif;">{saldo}</td>'
        '</tr>'
    )
    detalle = _tabla_detalle_urban(
        _fila_detalle_urban("Plan", plan_seguro)
        + _fila_detalle_urban("Fecha de pago", _escape_html(fecha_txt)),
        ultima_html=ultima,
    )
    cuerpo = (
        _seccion_urban(
            "TU PLAN",
            "Ya puedes reservar tus clases desde hoy. Lo pagas más adelante, "
            "sin ningún costo adicional.")
        + detalle
        + _seccion_urban(
            "POR QUÉ ENTRENAS",
            "Entrenar no se trata solo de pagar una mensualidad. Se trata de "
            "llegar a la clase aunque el día haya sido largo, de la gente que "
            "te espera en el box y de esa meta que antes parecía lejos. Ese "
            "esfuerzo es tuyo, y no queremos que nada lo detenga.")
        + _seccion_urban(
            "ESTAMOS CONTIGO",
            "Eres parte de la manada Urban, y la manada se apoya siempre. Si en "
            "algún momento el mes se pone difícil, no lo pienses dos veces: "
            "habla con el administrador y activamos tu pago diferido. Sin "
            "trámites incómodos y sin juicios.")
        + _seccion_urban(
            "EL DÍA DE PAGO",
            "Te lo recordaremos en la app. Podrás pagar con tarjeta en un "
            "minuto, o subir tu comprobante si prefieres transferir.")
        + '<p style="margin:24px 0 0;color:#09090b;font-size:18px;font-weight:bold;'
          'font-family:Arial,sans-serif;">Nos vemos en el box.</p>'
        + '<p style="margin:4px 0 0;color:#3f3f46;font-size:17px;'
          'font-family:Arial,sans-serif;">Equipo Urban Training Box</p>'
    )
    return asunto, _correo_urban(cuerpo, franja)


def enviar_email_pago_diferido_cargado(nombre: str, correo: str, plan: str, monto,
                                       fecha_pago, alumno_id: int = None,
                                       tenant_id: int = None) -> bool:
    """Manda el correo del plan cargado con "Paga despues" (tipo propio).

    Best-effort: devuelve `True/False` para que la carga del plan informe
    `correo_enviado` sin que un fallo de correo rompa la carga. Sin correo no se
    intenta nada (`False`).
    """
    if not (correo or "").strip():
        return False
    asunto, html = render_email_pago_diferido_cargado(
        nombre, plan, monto, fecha_pago)
    ok = _enviar(correo, asunto, html, alumno_id=alumno_id,
                 tipo="pago_diferido_cargado", destinatario_nombre=nombre,
                 tenant_id=tenant_id)
    logger.info(
        f"[pago_diferido_cargado] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok


def render_email_pago_diferido_pagado(nombre: str, plan: str, monto, fecha_pago,
                                      vence_el=None) -> tuple:
    """Renderiza `(asunto, html)` del correo "recibimos tu pago, ya estas al dia".

    Fuente UNICA del copy: la usan el envio real
    (`enviar_email_pago_diferido_pagado`) y los tests. `fecha_pago` es el dia en
    que se pago (no la fecha acordada) y `vence_el` la expiracion del plan.
    """
    nombre_txt = (nombre or "").strip() or "Atleta"
    plan_txt = (plan or "").strip() or "tu plan"
    nombre_seguro = _escape_html(nombre_txt)
    plan_seguro = _escape_html(plan_txt)
    pagado_txt = _clp(monto)
    fecha_txt = formatear_fecha_es(fecha_pago) if fecha_pago else ""
    vence_txt = formatear_fecha_es(vence_el) if vence_el else ""
    asunto = "Recibimos tu pago, ya estás al día"

    cuerpo = (
        '<p style="margin:0;color:#09090b;font-size:24px;font-weight:900;'
        'line-height:1.25;font-family:Arial,sans-serif;">Recibimos tu pago</p>'
        '<p style="margin:14px 0 0;color:#3f3f46;font-size:17px;line-height:1.6;'
        'font-family:Arial,sans-serif;">'
        f'Hola, {nombre_seguro}. Pagaste el saldo pendiente de {pagado_txt} por '
        f'el plan {plan_seguro}. Con este pago ya estás al día.</p>'
        + _tabla_detalle_urban(
            _fila_detalle_urban("Plan", plan_seguro)
            + _fila_detalle_urban("Monto pagado", pagado_txt)
            + _fila_detalle_urban("Fecha de pago", _escape_html(fecha_txt))
            + _fila_detalle_urban("Tu plan vence el",
                                  _escape_html(vence_txt or "—")))
        + '<p style="margin:22px 0 0;color:#3f3f46;font-size:17px;line-height:1.6;'
          'font-family:Arial,sans-serif;">Recuerda tu fecha de vencimiento para '
          'renovar a tiempo. Gracias por ser parte de la manada Urban.</p>'
        + '<p style="margin:20px 0 0;color:#09090b;font-size:18px;font-weight:bold;'
          'font-family:Arial,sans-serif;">Equipo Urban Training Box</p>'
    )
    return asunto, _correo_urban(cuerpo)


def enviar_email_pago_diferido_pagado(nombre: str, correo: str, plan: str,
                                      monto, fecha_pago, vence_el=None,
                                      alumno_id: int = None,
                                      tenant_id: int = None) -> bool:
    """Manda el correo "ya estas al dia" cuando se paga el plan diferido.

    Best-effort: devuelve `True/False` sin lanzar (el pago ya quedo registrado).
    """
    if not (correo or "").strip():
        return False
    asunto, html = render_email_pago_diferido_pagado(
        nombre, plan, monto, fecha_pago, vence_el)
    ok = _enviar(correo, asunto, html, alumno_id=alumno_id,
                 tipo="pago_diferido_pagado", destinatario_nombre=nombre,
                 tenant_id=tenant_id)
    logger.info(
        f"[pago_diferido_pagado] {'EXITOSO' if ok else 'FALLIDO'} -> {correo}")
    return ok

