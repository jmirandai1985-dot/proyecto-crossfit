"""Servicio de alertas de email automáticas (renovación, inactividad, urgencia).

Usado por el scheduler (jobs diarios) y por endpoints admin de disparo manual.

── UNA fila por envío, sin carrera entre réplicas ────────────────────────────
Cada alerta RECLAMA su envío ANTES de mandarlo con `_reclamar_envio`: inserta la fila
`enviado` con `dia_chile`=hoy y un índice único parcial (`alumno_id, tipo, dia_chile`)
hace que, si DOS réplicas corren el job el mismo día, sólo una obtenga el id y mande el
correo; la otra recibe `None` y se va. Si el correo no sale, `_marcar_fallido` deja la
fila como `fallido` (visible en /admin). El envío pasa `registrar=False` a
`email_service.send_*` para que NO se cree una segunda fila del mismo correo.

── EL "HOY" DE UN PLAN ES EL DE CHILE (fix 2026-09-29) ────────────────────────
Un plan vale hasta las 23:59:59 del último día, hora de Chile: el día de `fecha_expiracion`
está vigente COMPLETO (el 30/09 un plan de septiembre sigue vigente; recién desde las 00:00
del 01/10 está vencido). Por eso acá NO se usa:
  * `date.today()` — la TZ del proceso, no la de Chile;
  * `fecha_expiracion::date` — la TZ de la sesión de Postgres (UTC en Neon), que entre las
    21:00 y las 23:59 CLT ya es mañana;
  * `fecha_expiracion > now()` — corta el último día a las 20:59 CLT.
El día se cuenta con `hoy_santiago()` y, en el SQL, con `sql_fecha_en_chile()`.
"""
import logging
from datetime import timedelta

from app.core.urls import url_frontend  # B.2
from app.core.estados import sql_fecha_en_chile
from app.services.metricas_service import sql_usuario_real
from shared.estados import ESTADOS_USUARIO_SIN_MRR, lista_sql
from app.utils.santiago import dias_para_vencer, hoy_santiago

logger = logging.getLogger("uvicorn.email")

# CTA "Renovar mi plan" → solicitud de plan del alumno (mismo patrón que las
# demás URLs de correos: settings.FRONTEND_URL, nunca dominios hardcodeados).
LINK_RENOVAR = url_frontend("/alumno/solicitar-plan")


def _formatear_fecha_es(fecha) -> str:
    from app.services.email_service import formatear_fecha_es
    return formatear_fecha_es(fecha)


def _fecha_es(valor) -> str:
    """Fecha del plan legible para el correo, o '' cuando no hay dato.

    `None` NO puede llegar a `formatear_fecha_es` (devolvería el texto 'None' dentro
    del HTML del correo): el llamador decide si la fecha existe.
    """
    return _formatear_fecha_es(valor) if valor else ""


def _sql_sin_plan_en_cola() -> str:
    """Fragmento SQL: excluye a los alumnos que YA tienen un plan en cola.

    Un alumno con el próximo plan pagado (`SolicitudPlan` en `en_cola`) no debe
    recibir el recordatorio de renovación: su plan siguiente ya está comprado y
    se activa solo. Es el mismo chequeo que el banner del Dashboard del alumno
    (`frontend/src/utils/bannerPlan.js`) aplica por el lado del frontend; acá se
    aplica en el SQL de las alertas de renovación (vence en 3 días / vence hoy).
    """
    return (
        "NOT EXISTS ("
        "SELECT 1 FROM solicitudes_planes sp "
        "WHERE sp.tenant_id = s.tenant_id "
        "AND sp.alumno_id = u.id "
        "AND sp.estado = 'en_cola')"
    )


def sin_plan_en_cola(columna_usuario_id, columna_tenant_id):
    """Predicado ORM espejo de `_sql_sin_plan_en_cola()`: el alumno NO tiene plan en cola.

    La MISMA regla en los dos lenguajes: existe una `SolicitudPlan` del mismo box y del
    mismo alumno en estado `en_cola` (el próximo plan ya está pagado y se activa solo).
    Acá se devuelve la NEGACIÓN para poder usarla como filtro (`~exists()`); las alertas
    por correo van en SQL crudo y usan el fragmento de arriba. Si el estado de la cola
    cambia, cambian los dos.
    """
    from sqlalchemy import exists
    from app.models.solicitud_plan import SolicitudPlan
    return ~exists().where(
        SolicitudPlan.tenant_id == columna_tenant_id,
        SolicitudPlan.alumno_id == columna_usuario_id,
        SolicitudPlan.estado == "en_cola",
    )


def _ya_enviado(db, alumno_id: int, tipo: str, dias: int = 7) -> bool:
    """True si este alumno ya recibió ESTE tipo en los últimos `dias` (dedupe por ventana).

    Sólo cuenta `estado = 'enviado'`: una fila `fallido` (el correo NO salió) NO bloquea
    el reintento. El día se mide contra `now()` de Postgres (la columna es TIMESTAMPTZ).
    """
    from sqlalchemy import text
    fila = db.execute(text("""
        SELECT 1 FROM notificaciones_enviadas
         WHERE alumno_id = :alumno_id
           AND tipo = :tipo
           AND estado = 'enviado'
           AND fecha_envio >= now() - make_interval(days => :dias)
         LIMIT 1
    """), {"alumno_id": alumno_id, "tipo": tipo, "dias": dias}).first()
    return fila is not None


def _reclamar_envio(db, alumno_id: int, tipo: str, tenant_id: int = None):
    """Reclama ATÓMICAMENTE el envío de HOY para (alumno, tipo) y devuelve su id.

    Inserta la fila en estado `enviado` con `dia_chile` = hoy (Chile). El índice único
    parcial `uq_notif_alumno_tipo_dia (alumno_id, tipo, dia_chile)` hace que
    `INSERT ... ON CONFLICT DO NOTHING RETURNING id` devuelva el id SÓLO a la instancia
    que ganó la carrera: con DOS réplicas corriendo el mismo job el mismo día, una sola
    manda el correo (antes ambas veían `_ya_enviado()==False` y mandaban las dos).

    El `WHERE` del `ON CONFLICT` es el predicado EXACTO del índice parcial: sin él,
    Postgres no infiere el índice y el `ON CONFLICT` falla.

    Devuelve el id de la fila reclamada, o `None` si otra instancia ya la reclamó hoy.

    Como reclama ANTES de mandar, quien llama debe marcar `fallido` la fila si el correo
    no sale (`_marcar_fallido`); si no, quedaría una fila `enviado` que nunca salió.
    """
    from sqlalchemy import text
    fila = db.execute(text("""
        INSERT INTO notificaciones_enviadas
            (alumno_id, tenant_id, tipo, estado, fecha_envio, dia_chile)
        VALUES (:alumno_id, :tenant_id, :tipo, 'enviado', now(), :dia)
        ON CONFLICT (alumno_id, tipo, dia_chile)
            WHERE alumno_id IS NOT NULL AND dia_chile IS NOT NULL
            DO NOTHING
        RETURNING id
    """), {"alumno_id": alumno_id, "tenant_id": tenant_id, "tipo": tipo,
           "dia": hoy_santiago()})
    db.commit()
    return fila.scalar()


def _marcar_fallido(db, envio_id: int, error: str):
    """Marca `fallido` la fila reclamada (el correo NO salió) y guarda el motivo.

    Sin esto, la fila reclamada antes del envío quedaría como `enviado` aunque el correo
    nunca saliera: /admin/notificaciones mostraría un éxito falso. `error` se recorta a
    500 caracteres (la columna es TEXT, pero el motivo de SMTP no aporta más).
    """
    if not envio_id:
        return
    from sqlalchemy import text
    db.execute(text("""
        UPDATE notificaciones_enviadas
           SET estado = 'fallido', detalle_error = :err
         WHERE id = :id
    """), {"id": envio_id, "err": (error or "")[:500]})
    db.commit()


def guardar_contenido(db, envio_id: int, asunto, cuerpo_html, tipo: str = None) -> bool:
    """Guarda `asunto` y `cuerpo_html` en la fila YA reclamada de notificaciones_enviadas.

    Es el complemento de los envíos con `registrar=False` (alertas del scheduler,
    invitaciones manuales, aviso de retiro): la fila existe desde ANTES del envío
    (`_reclamar_envio` / `reclamar_envio_manual`) y `email_service` no vuelve a
    escribirla. El contenido sale de `email_service.ULTIMO_ASUNTO` / `ULTIMO_HTML`
    (lo que `_enviar` acaba de armar, también en `EMAIL_MODO=noop`).

    `tipo` (o, si no llega, `email_service.ULTIMO_TIPO` que fija `_enviar`) se pasa
    por `email_service.contenido_para_guardar`: los tipos sensibles
    (`TIPOS_SIN_CONTENIDO`) guardan SOLO el asunto y dejan `cuerpo_html` en NULL.

    Best-effort: sin `envio_id` o sin contenido no hace nada; un fallo al guardar
    no convierte un correo enviado en fallido (se devuelve False y sigue).
    """
    if not envio_id:
        return False
    try:
        from sqlalchemy import text
        from app.services import email_service
        tipo_efectivo = tipo if tipo is not None else email_service.ULTIMO_TIPO
        asunto_ok, html_ok = email_service.contenido_para_guardar(
            tipo_efectivo, asunto, cuerpo_html)
        if asunto_ok is None and html_ok is None:
            return False
        db.execute(text("""
            UPDATE notificaciones_enviadas
               SET asunto = :asunto, cuerpo_html = :html
             WHERE id = :id
        """), {"asunto": asunto_ok, "html": html_ok, "id": envio_id})
        db.commit()
        return True
    except Exception as error:  # noqa: BLE001 - guardar contenido es best-effort
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        logger.warning(f"[notificaciones] no se guardo el contenido del envio {envio_id}: {error}")
        return False


def _guardar_contenido_ultimo(db, envio_id) -> bool:
    """Guarda en la fila reclamada el asunto/html que `_enviar` acaba de armar.

    Pasa `ULTIMO_TIPO` para que la regla de `TIPOS_SIN_CONTENIDO` se aplique también
    acá aunque quien llame no conozca el tipo.
    """
    from app.services import email_service
    return guardar_contenido(db, envio_id, email_service.ULTIMO_ASUNTO,
                             email_service.ULTIMO_HTML,
                             tipo=email_service.ULTIMO_TIPO)


# Tipos de los correos MANUALES de invitación de prueba (los de `/admin/alumnos-prueba`
# y el padrón de Alumnos). Propios del envío manual: no cuentan como alerta automática.
TIPOS_INVITACION_PRUEBA = ("prueba_clase_manual", "prueba_plan_manual")


def ultimos_envios_invitacion(db, alumno_ids, tipos=TIPOS_INVITACION_PRUEBA) -> dict:
    """`{alumno_id: fecha_envio.isoformat()}` del último correo manual de invitación.

    UNA sola consulta (MAX + GROUP BY) para toda la página: el padrón pinta el
    botón "Enviado hoy HH:MM" / "Último envío: dd/mm" sin N+1. Sólo cuenta
    `estado = 'enviado'`: una fila `fallido` (el correo NO salió) no marca la fila.
    """
    ids = [i for i in (alumno_ids or []) if i is not None]
    if not ids:
        return {}
    from sqlalchemy import func
    from app.models.notificacion_enviada import NotificacionEnviada
    filas = (
        db.query(NotificacionEnviada.alumno_id,
                 func.max(NotificacionEnviada.fecha_envio))
        .filter(
            NotificacionEnviada.alumno_id.in_(ids),
            NotificacionEnviada.tipo.in_(tuple(tipos)),
            NotificacionEnviada.estado == "enviado",
        )
        .group_by(NotificacionEnviada.alumno_id)
        .all()
    )
    return {alumno_id: fecha.isoformat()
            for alumno_id, fecha in filas if fecha is not None}


def reclamar_envio_manual(db, alumno_id: int, tipo: str, tenant_id: int = None):
    """Reclama el envío MANUAL de hoy, REABRIENDO la fila si el intento anterior falló.

    Diferencia con `_reclamar_envio` (el que usa el scheduler): el índice único
    parcial bloquea por `(alumno, tipo, día chileno)`, así que una fila `fallido` del
    mismo día dejaría al admin sin poder reintentar hasta mañana — y el panel diría
    "ya enviado" sobre un correo que no salió. Acá:

      * si la fila de hoy dice `enviado`  -> `None`: ya se mandó, no se manda de nuevo;
      * si la fila de hoy dice `fallido`  -> se REABRE (`enviado`, fecha nueva,
        sin motivo de error) y se devuelve su id para reintentar el envío de verdad;
      * si no había fila -> la reclama `_reclamar_envio` (INSERT ... ON CONFLICT).

    El `tipo` tiene que ser PROPIO del envío manual (los `*_manual`): es lo que
    mantiene esta dedupe fuera del conteo de las alertas del scheduler.
    """
    envio_id = _reclamar_envio(db, alumno_id, tipo, tenant_id=tenant_id)
    if envio_id is not None:
        return envio_id

    # La fila de hoy existe (por eso el INSERT no devolvió id). Si quedó `fallido`,
    # este es el reintento del mismo día: se reabre en lugar de bloquearlo.
    from sqlalchemy import text
    fila = db.execute(text("""
        UPDATE notificaciones_enviadas
           SET estado = 'enviado', detalle_error = NULL, fecha_envio = now()
         WHERE id = (
             SELECT id FROM notificaciones_enviadas
              WHERE alumno_id = :alumno_id
                AND tipo = :tipo
                AND dia_chile = :dia
                AND estado = 'fallido'
              ORDER BY id DESC
              LIMIT 1)
        RETURNING id
    """), {"alumno_id": alumno_id, "tipo": tipo, "dia": hoy_santiago()})
    db.commit()
    return fila.scalar()



def enviar_alertas_renovacion(db, tenant_id: int = 1, dias_aviso: int = 3) -> dict:
    """EMAIL 3 (send_renovacion_plan): planes que vencen en `dias_aviso` días.

    El día objetivo es el DÍA CHILENO de vencimiento (hoy + `dias_aviso`, en hora de Chile), así
    que el aviso sale siempre `dias_aviso` días antes del último día del plan.
    """
    from sqlalchemy import text
    from app.services.email_service import send_renovacion_plan, espaciar_envio
    target = (hoy_santiago() + timedelta(days=dias_aviso)).isoformat()
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    rows = db.execute(text(f"""
        SELECT DISTINCT ON (u.id) u.id, u.nombre, u.correo, s.fecha_expiracion
        FROM suscripciones s
        JOIN usuarios u ON u.id = s.usuario_id
        WHERE s.tenant_id = :tid
          AND s.estado = 'activo'
          AND u.estado = 'activo'
          AND u.rol = 'alumno'
          AND {sql_usuario_real("u")}
          AND u.estado NOT IN ({lista_sql(ESTADOS_USUARIO_SIN_MRR)})
          AND {_sql_sin_plan_en_cola()}
          AND {sql_fecha_en_chile("s.fecha_expiracion")} = :target
        ORDER BY u.id, s.fecha_expiracion DESC
    """), {"tid": tenant_id, "target": target}).fetchall()  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros

    enviados, fallidos = [], []
    candidatos, deduplicados = len(rows), 0
    for r in rows:
        if _ya_enviado(db, r.id, "renovacion_plan", dias=2):
            deduplicados += 1
            continue
        envio_id = _reclamar_envio(db, r.id, "renovacion_plan", tenant_id=tenant_id)
        if envio_id is None:
            deduplicados += 1
            continue  # otra réplica ya lo reclamó hoy (índice único parcial)
        fecha_es = _formatear_fecha_es(r.fecha_expiracion)
        # registrar=False: la fila YA la escribió `_reclamar_envio`; que email_service
        # no inserte una SEGUNDA (antes eran 2 filas por envío, una con tenant NULL).
        ok = send_renovacion_plan(r.nombre, r.correo, fecha_es, LINK_RENOVAR,
                                  registrar=False)
        _guardar_contenido_ultimo(db, envio_id)
        if ok:
            enviados.append(r.correo)
        else:
            _marcar_fallido(db, envio_id, f"renovacion_plan FALLIDO -> {r.correo}")
            fallidos.append(r.correo)
        espaciar_envio()   # ráfaga: espacia el próximo correo (en noop no duerme)
    logger.info(
        f"[alertas] renovación: {candidatos} candidatos, {deduplicados} deduplicados, "
        f"{len(enviados)} enviados, {len(fallidos)} fallidos")
    return {"tipo": "renovacion", "enviados": len(enviados), "fallidos": len(fallidos),
            "candidatos": candidatos, "deduplicados": deduplicados,
            "detalle_enviados": enviados, "detalle_fallidos": fallidos}


def enviar_alertas_inactividad(db, tenant_id: int = 1, umbral_dias: int = 7) -> dict:
    """EMAIL 4 (send_alerta_inactividad): alumnos con 7+ días sin asistencia (1 envío/7 días).

    La última asistencia sale de `asistencia_real.sql_cte_asistencias()` —`reservas.asistio` sobre
    la fecha de la CLASE—: antes esta consulta leía la tabla histórica `asistencias`, que NO la
    puebla nadie, así que sólo podía alcanzar a quien tuviera una fila de seed. El umbral, el
    dedupe y el resto de la mecánica no cambian: lo que cambia es QUIÉN entra.
    """
    from sqlalchemy import text
    from app.services.asistencia_real import sql_cte_asistencias
    from app.services.email_service import send_alerta_inactividad, espaciar_envio
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    rows = db.execute(text(f"""
        WITH {sql_cte_asistencias()}
        SELECT u.id, u.nombre, u.correo,
               (SELECT MAX(a.fecha) FROM asistencias a WHERE a.usuario_id = u.id) AS ultima
        FROM usuarios u
        WHERE u.tenant_id = :tid
          AND u.rol = 'alumno'
          AND u.estado = 'activo'
          AND {sql_usuario_real("u")}
          AND u.estado NOT IN ({lista_sql(ESTADOS_USUARIO_SIN_MRR)})

    """), {"tid": tenant_id}).fetchall()  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros

    limite = hoy_santiago() - timedelta(days=umbral_dias)
    enviados, fallidos = [], []
    candidatos, deduplicados = len(rows), 0
    for r in rows:
        ultima = r.ultima
        if ultima is None:
            continue  # sin asistencia registrada → no aplica alerta aún
        if ultima > limite:
            continue  # asistió dentro del umbral → no está inactivo
        if _ya_enviado(db, r.id, "inactividad", dias=umbral_dias):
            deduplicados += 1
            continue
        envio_id = _reclamar_envio(db, r.id, "inactividad", tenant_id=tenant_id)
        if envio_id is None:
            deduplicados += 1
            continue  # otra réplica ya lo reclamó hoy
        ok = send_alerta_inactividad(r.nombre, r.correo, registrar=False)
        _guardar_contenido_ultimo(db, envio_id)
        if ok:
            enviados.append(r.correo)
        else:
            _marcar_fallido(db, envio_id, f"inactividad FALLIDO -> {r.correo}")
            fallidos.append(r.correo)
        espaciar_envio()   # ráfaga: espacia el próximo correo (en noop no duerme)
    logger.info(
        f"[alertas] inactividad: {candidatos} candidatos, {deduplicados} deduplicados, "
        f"{len(enviados)} enviados, {len(fallidos)} fallidos")
    return {"tipo": "inactividad", "enviados": len(enviados), "fallidos": len(fallidos),
            "candidatos": candidatos, "deduplicados": deduplicados,
            "detalle_enviados": enviados, "detalle_fallidos": fallidos}


def enviar_alertas_urgencia(db, tenant_id: int = 1) -> dict:
    """EMAIL 5 (send_alerta_urgencia_renovacion): planes cuyo ÚLTIMO DÍA es hoy (1 envío/día).

    ⚠️ El job corre a las 06:00 CLT: el plan que "vence HOY" sigue VIGENTE hasta las 23:59, así
    que el correo avisa de un vencimiento que todavía no ocurrió (antes el texto decía "tu plan
    ha expirado" con el plan vigente: el bug reportado del 30/09). El día objetivo es el día
    chileno de vencimiento, no el `date.today()` del proceso ni el `::date` de la sesión.
    """
    from sqlalchemy import text
    from app.services.email_service import (send_alerta_urgencia_renovacion,
                                            espaciar_envio)
    target = hoy_santiago().isoformat()
    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    rows = db.execute(text(f"""
        SELECT DISTINCT ON (u.id) u.id, u.nombre, u.correo
        FROM suscripciones s
        JOIN usuarios u ON u.id = s.usuario_id
        WHERE s.tenant_id = :tid
          AND s.estado = 'activo'
          AND u.estado = 'activo'
          AND u.rol = 'alumno'
          AND {sql_usuario_real("u")}
          AND u.estado NOT IN ({lista_sql(ESTADOS_USUARIO_SIN_MRR)})

          AND {_sql_sin_plan_en_cola()}
          AND {sql_fecha_en_chile("s.fecha_expiracion")} = :target
        ORDER BY u.id
    """), {"tid": tenant_id, "target": target}).fetchall()  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros

    enviados, fallidos = [], []
    candidatos, deduplicados = len(rows), 0
    for r in rows:
        if _ya_enviado(db, r.id, "vencimiento_inminente", dias=1):
            deduplicados += 1
            continue
        envio_id = _reclamar_envio(db, r.id, "vencimiento_inminente", tenant_id=tenant_id)
        if envio_id is None:
            deduplicados += 1
            continue  # otra réplica ya lo reclamó hoy
        ok = send_alerta_urgencia_renovacion(r.nombre, r.correo, registrar=False)
        _guardar_contenido_ultimo(db, envio_id)
        if ok:
            enviados.append(r.correo)
        else:
            _marcar_fallido(db, envio_id, f"vencimiento_inminente FALLIDO -> {r.correo}")
            fallidos.append(r.correo)
        espaciar_envio()   # ráfaga: espacia el próximo correo (en noop no duerme)
    logger.info(
        f"[alertas] urgencia: {candidatos} candidatos, {deduplicados} deduplicados, "
        f"{len(enviados)} enviados, {len(fallidos)} fallidos")
    return {"tipo": "urgencia_renovacion", "enviados": len(enviados), "fallidos": len(fallidos),
            "candidatos": candidatos, "deduplicados": deduplicados,
            "detalle_enviados": enviados, "detalle_fallidos": fallidos}


# ═════════════════════════════════════════════════════════════════════════════
# ALERTAS DE CRÉDITOS (fidelización) — últimas 2
# ═════════════════════════════════════════════════════════════════════════════
def enviar_alertas_ultimo_credito(db, tenant_id: int = 1) -> dict:
    """EMAIL (último crédito): alumnos con EXACTAMENTE 1 crédito y plan vigente.

    El correo habla del PLAN, no del mes calendario: el crédito se pierde cuando
    vence el plan (o se acaban las clases), no el último día del mes. Por eso trae
    el nombre del plan, la fecha de contratación y la de vencimiento, y si el
    alumno ya compró el siguiente (`solicitudes_planes.estado = 'en_cola'`) lo dice:
    así no se le pide que renueve una segunda vez.

    Los días que le quedan al plan se calculan con la regla de día CHILENO del
    sistema (`dias_para_vencer`), que es la que decide la vigencia en todo el
    proyecto — nunca con los días del mes calendario (`_dias_restantes_mes`, que se
    eliminó por eso).

    Dedupe 7 días. Tipo registrado: 'ultimo_credito'.
    """
    from sqlalchemy import text
    from app.services.email_service import send_alerta_ultimo_credito, espaciar_envio

    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    rows = db.execute(text(f"""
        SELECT DISTINCT ON (u.id) u.id, u.nombre, u.correo, s.creditos_disponibles,
               p.nombre AS plan_nombre, s.fecha_inicio, s.fecha_expiracion,
               (SELECT p2.nombre
                  FROM solicitudes_planes sp
                  JOIN planes p2 ON p2.id = sp.plan_id
                 WHERE sp.tenant_id = s.tenant_id
                   AND sp.alumno_id = u.id
                   AND sp.estado = 'en_cola'
                 ORDER BY sp.id DESC
                 LIMIT 1) AS plan_en_cola_nombre
        FROM suscripciones s
        JOIN usuarios u ON u.id = s.usuario_id
        JOIN planes p ON p.id = s.plan_id
        WHERE s.tenant_id = :tid
          AND s.estado = 'activo'
          AND u.estado = 'activo'
          AND u.rol = 'alumno'
          AND s.creditos_disponibles = 1
          AND {sql_usuario_real("u")}
          AND u.estado NOT IN ({lista_sql(ESTADOS_USUARIO_SIN_MRR)})
          AND {sql_fecha_en_chile("s.fecha_expiracion")} >= :hoy
        ORDER BY u.id, s.fecha_expiracion DESC
    """), {"tid": tenant_id, "hoy": hoy_santiago()}).fetchall()  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros

    enviados, fallidos = [], []
    candidatos, deduplicados = len(rows), 0
    for r in rows:
        if _ya_enviado(db, r.id, "ultimo_credito", dias=7):
            deduplicados += 1
            continue
        envio_id = _reclamar_envio(db, r.id, "ultimo_credito", tenant_id=tenant_id)
        if envio_id is None:
            deduplicados += 1
            continue  # otra réplica ya lo reclamó hoy
        # Días de CHILE que le quedan al plan (0 = vence hoy): la regla del sistema.
        dias = dias_para_vencer(getattr(r, "fecha_expiracion", None))
        logger.info(
            "[alertas] ultimo_credito -> %s (su plan vence en %s día(s))", r.correo, dias)
        disponibles = getattr(r, "creditos_disponibles", None)
        ok = send_alerta_ultimo_credito(
            r.nombre, r.correo,
            plan_nombre=getattr(r, "plan_nombre", None),
            fecha_contratacion=_fecha_es(getattr(r, "fecha_inicio", None)),
            fecha_vencimiento=_fecha_es(getattr(r, "fecha_expiracion", None)),
            plan_en_cola=getattr(r, "plan_en_cola_nombre", None),
            creditos=disponibles if disponibles is not None else 1,
            registrar=False)
        _guardar_contenido_ultimo(db, envio_id)
        if ok:
            enviados.append(r.correo)
        else:
            _marcar_fallido(db, envio_id, f"ultimo_credito FALLIDO -> {r.correo}")
            fallidos.append(r.correo)
        espaciar_envio()   # ráfaga: espacia el próximo correo (en noop no duerme)
    logger.info(
        f"[alertas] ultimo_credito: {candidatos} candidatos, {deduplicados} deduplicados, "
        f"{len(enviados)} enviados, {len(fallidos)} fallidos")
    return {"tipo": "ultimo_credito", "enviados": len(enviados), "fallidos": len(fallidos),
            "candidatos": candidatos, "deduplicados": deduplicados,
            "detalle_enviados": enviados, "detalle_fallidos": fallidos}


def enviar_alertas_sin_creditos(db, tenant_id: int = 1) -> dict:
    """EMAIL (sin créditos): alumnos con 0 créditos disponibles y suscripción
    activa. Dedupe 7 días. Tipo registrado: 'sin_creditos'."""
    from sqlalchemy import text
    from app.services.email_service import send_alerta_sin_creditos, espaciar_envio

    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text  -- SQL fijo: solo helpers/constantes, valores como parámetros
    rows = db.execute(text(f"""
        SELECT DISTINCT ON (u.id) u.id, u.nombre, u.correo
        FROM suscripciones s
        JOIN usuarios u ON u.id = s.usuario_id
        WHERE s.tenant_id = :tid
          AND s.estado = 'activo'
          AND u.estado = 'activo'
          AND u.rol = 'alumno'
          AND s.creditos_disponibles = 0
          AND {sql_usuario_real("u")}
          AND u.estado NOT IN ({lista_sql(ESTADOS_USUARIO_SIN_MRR)})
          AND {_sql_sin_plan_en_cola()}
          AND {sql_fecha_en_chile("s.fecha_expiracion")} >= :hoy
        ORDER BY u.id
    """), {"tid": tenant_id, "hoy": hoy_santiago()}).fetchall()  # nosec B608  # SQL fijo: solo helpers/constantes, valores como parámetros

    enviados, fallidos = [], []
    candidatos, deduplicados = len(rows), 0
    for r in rows:
        if _ya_enviado(db, r.id, "sin_creditos", dias=7):
            deduplicados += 1
            continue
        envio_id = _reclamar_envio(db, r.id, "sin_creditos", tenant_id=tenant_id)
        if envio_id is None:
            deduplicados += 1
            continue  # otra réplica ya lo reclamó hoy
        ok = send_alerta_sin_creditos(r.nombre, r.correo, registrar=False)
        _guardar_contenido_ultimo(db, envio_id)
        if ok:
            enviados.append(r.correo)
        else:
            _marcar_fallido(db, envio_id, f"sin_creditos FALLIDO -> {r.correo}")
            fallidos.append(r.correo)
        espaciar_envio()   # ráfaga: espacia el próximo correo (en noop no duerme)
    logger.info(
        f"[alertas] sin_creditos: {candidatos} candidatos, {deduplicados} deduplicados, "
        f"{len(enviados)} enviados, {len(fallidos)} fallidos")
    return {"tipo": "sin_creditos", "enviados": len(enviados), "fallidos": len(fallidos),
            "candidatos": candidatos, "deduplicados": deduplicados,
            "detalle_enviados": enviados, "detalle_fallidos": fallidos}
