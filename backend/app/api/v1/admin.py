"""Router de endpoints de administración (tarjetas/notificaciones del panel admin)."""
import calendar
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.core.dependencies import get_current_admin, get_current_coach
from app.core.estados import da_acceso_hoy, plan_comercial
from app.models.notificacion_enviada import NotificacionEnviada
from app.models.usuario import Usuario, RolUsuario
from app.models.suscripcion import Suscripcion
from app.models.plan import Plan
from app.models.reserva import Reserva
from app.models.clase import Clase
from app.models.disciplina import Disciplina
# ── Pantalla unificada "Pendientes" (Tanda 4) ──
# Los cuatro contadores salen de las MISMAS tablas que alimentan cada pestaña: si
# el badge dijera 3 y la lista mostrara 2, el admin dejaría de confiar en el badge.
from app.models.pedido import Pedido
from app.models.solicitud_plan import SolicitudPlan
from app.models.referidos import ReferidoAplicado
from app.utils.santiago import SANTIAGO, fecha_chile, hoy_santiago
# Bordes del mes del KPI "alumnos nuevos": UNA sola definición (la de reportes).
from app.api.v1.reportes import _inicio_fin_mes
# Código de referido de un alumno (ficha admin): se reutiliza la MISMA consulta
# que usa `mi-codigo` para el propio alumno, sin duplicar la lógica de búsqueda.
from app.api.v1.referidos import _codigo_propio
# Dedupe ATÓMICO del envío manual: la misma pieza que usan las alertas del scheduler
# (índice único parcial por alumno + tipo + día chileno), pero REABRIENDO la fila si
# el intento del mismo día falló (si no, el admin no podría reintentar hasta mañana).
# Se importan las privadas a propósito: duplicar el INSERT ... ON CONFLICT sería la
# forma de que las dos copias se desincronicen.
from app.services.alertas_email_service import (
    _marcar_fallido, guardar_contenido, reclamar_envio_manual,
)
from app.services.auditoria_service import registrar_auditoria
from app.services import aprobacion_planes
from app.services import dashboard_admin as dashboard_svc
from app.services import email_service
from app.services import pagos_del_dia as pagos_dia_svc
from app.services import referidos_service as svc
from app.services.email_service import (
    render_con_contacto, render_email_clase_prueba, render_email_contratar_plan,
    send_clase_prueba, send_contratar_plan,
)
from app.schemas.solicitud import ActivacionManualPlanRequest

router = APIRouter()

# Correos MANUALES del panel para los alumnos en prueba: un tipo por ESTADO, para
# que el registro de envíos no se mezcle con las alertas del scheduler. La clave es
# el `estado` de `estado_prueba()`.
TIPOS_PRUEBA_MANUAL = {
    "sin_clase": "prueba_clase_manual",
    "sin_plan": "prueba_plan_manual",
}


@router.get("/pendientes/resumen")
def resumen_pendientes(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Contadores de las TRES colas de `/admin/pendientes`.

    Es una sola llamada para los badges (pestañas, menú lateral, campana y
    Dashboard): tres `COUNT` indexados en el box del token, sin traer filas.

      * `solicitudes` → solicitudes de plan CON comprobante esperando revisión (`pending`);
      * `pedidos`     → pedidos del Bazar con comprobante sin validar;
      * `registros`   → alumnos en `pendiente_activacion`.

    Ya NO hay contador de `premios`: los premios de referidos del invitador se
    aplican solos al cerrar su ciclo y el admin no confirma nada; su registro vive
    en Marketing -> Referidos. La cola vieja (`promociones_referidos_detectadas`)
    tampoco se cuenta: el motor mensual de promociones se retiró el 13/12/2026
    (solo queda el motor de tramos) y esa tabla es histórica.

    `total` es la suma: lo que el menú lateral muestra junto a "Pendientes".
    """
    tenant_id = current_user["tenant_id"]

    # Parte I (Solicitudes de plan): el badge "Pendientes → Solicitudes" sólo cuenta las
    # `pending` CON comprobante (transferencia, requiere validación manual). Las `pending`
    # SIN voucher son pagos ONLINE (Mercado Pago) que se resuelven solos vía webhook o
    # expiran a los 30 min (`expirar_pendientes`, services/pagos.py) — mismo criterio que
    # `pedidos` abajo: una intención de pago abandonada no es trabajo del admin.
    solicitudes = db.query(func.count(SolicitudPlan.id)).filter(
        SolicitudPlan.tenant_id == tenant_id,
        SolicitudPlan.estado == "pending",
        SolicitudPlan.voucher_url.isnot(None),
    ).scalar() or 0

    # Parte I: el badge "Pendientes → Pedidos" sólo cuenta los `pendiente` CON comprobante
    # (transferencia, requiere validación manual). Los `pendiente` SIN voucher son pagos ONLINE
    # (Mercado Pago) que se resuelven solos vía webhook o auto-rechazo a los 30 min.
    pedidos = db.query(func.count(Pedido.id)).filter(
        Pedido.tenant_id == tenant_id,
        Pedido.estado == "pendiente",
        Pedido.voucher_url.isnot(None),
    ).scalar() or 0

    registros = db.query(func.count(Usuario.id)).filter(
        Usuario.rol == RolUsuario.alumno,
        Usuario.estado == "pendiente_activacion",
        Usuario.tenant_id == tenant_id,
    ).scalar() or 0

    # La cola de PREMIOS se eliminó: los premios de referidos del invitador se
    # aplican solos al cerrar su ciclo y no hay nada que confirmar. El registro
    # vive en Marketing -> Referidos (no suma pendientes).
    contadores = {
        "solicitudes": int(solicitudes),
        "pedidos": int(pedidos),
        "registros": int(registros),
    }
    return {**contadores, "total": sum(contadores.values())}


@router.get("/alumnos-prueba-hoy")
def get_alumnos_prueba_hoy(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_coach),
):
    """Alumnos con plan "Prueba" registrados HOY. Admin y coach.

    - `get_current_coach` admite administrador y coach (403 para el resto).
    - "Hoy" se calcula en hora de Chile (America/Santiago) y se compara contra
      `usuarios.created_at` (TIMESTAMPTZ), por lo que es correcto aunque el
      servidor corra en UTC.

    Retorna: {total, alumnos: [{id, nombre, correo, hora_registro, plan,
    estado_suscripcion, creditos_disponibles, clase_tomada}]}.

    `clase_tomada` = última reserva con estado 'confirmada' del alumno:
    {disciplina, fecha, horario, coach} o None si aún no reservó clase.
    """
    tenant_id = current_user["tenant_id"]

    # Inicio del día de HOY en hora de Chile (tz-aware) → comparable con created_at.
    inicio_hoy = datetime.combine(hoy_santiago(), time.min, tzinfo=SANTIAGO)

    filas = (
        db.query(Usuario, Suscripcion)
        .join(Suscripcion, Suscripcion.usuario_id == Usuario.id)
        .join(Plan, Plan.id == Suscripcion.plan_id)
        .filter(
            Usuario.tenant_id == tenant_id,
            Usuario.rol == RolUsuario.alumno,
            Plan.tenant_id == tenant_id,
            Plan.nombre == "Prueba",
            Usuario.created_at >= inicio_hoy,
        )
        .order_by(Usuario.created_at.desc())
        .all()
    )

    # Deduplicar por alumno (por si hubiera >1 suscripción "Prueba"): la más reciente.
    vistos = set()
    alumnos = []
    for usuario, sus in filas:
        if usuario.id in vistos:
            continue
        vistos.add(usuario.id)
        alumnos.append({
            "id": usuario.id,
            "nombre": usuario.nombre,
            "correo": usuario.correo,
            "hora_registro": usuario.created_at.isoformat() if usuario.created_at else None,
            "plan": "Prueba",
            "estado_suscripcion": sus.estado,
            "creditos_disponibles": sus.creditos_disponibles,
        })

    # ── Última clase reservada (estado 'confirmada') de cada alumno ──────────
    # Sin relaciones ORM: JOIN manual Reserva→Clase→(Disciplina, Usuario coach).
    ids = [a["id"] for a in alumnos]
    ultima_clase = {}
    if ids:
        filas_res = (
            db.query(Reserva.alumno_id, Clase.fecha, Clase.hora_inicio,
                     Disciplina.nombre, Usuario.nombre)
            .join(Clase, Clase.id == Reserva.clase_id)
            .outerjoin(Disciplina, Disciplina.id == Clase.disciplina_id)
            .outerjoin(Usuario, Usuario.id == Clase.coach_id)
            .filter(
                Reserva.tenant_id == tenant_id,
                Reserva.alumno_id.in_(ids),
                Reserva.estado == "confirmada",
            )
            .order_by(Reserva.alumno_id, Clase.fecha.desc(),
                      Clase.hora_inicio.desc())
            .all()
        )
        for alumno_id, fecha, hora_inicio, disc_nombre, coach_nombre in filas_res:
            if alumno_id in ultima_clase:
                continue  # ya se guardó la más reciente (ordenado desc)
            ultima_clase[alumno_id] = {
                "disciplina": disc_nombre or "Sin disciplina",
                "fecha": fecha.isoformat() if fecha else None,
                "horario": hora_inicio.strftime("%H:%M") if hora_inicio else None,
                "coach": coach_nombre or "Sin asignar",
            }

    for a in alumnos:
        a["clase_tomada"] = ultima_clase.get(a["id"])

    return {"total": len(alumnos), "alumnos": alumnos}


# ═══════════════════════════════════════════════════════════════════════════════
#  TARJETA "ALUMNOS NUEVOS Y EN PRUEBA" (dashboard admin móvil <768px)
#
#  Dos listados para la misma tarjeta:
#    * "En prueba"  -> alumnos con el crédito de PRUEBA vigente: los que todavía no
#      tomaron la clase (🟡) y los que ya la tomaron sin contratar plan (🔵);
#    * "Nuevos del mes" -> los dados de alta en el mes en curso, con la MISMA
#      definición que el KPI del Dashboard ≥768px.
#
#  OJO: `get_alumnos_prueba_hoy` (arriba) NO se toca. Es el banner del panel de
#  escritorio ("X alumnos de prueba hoy") y su criterio es el de HOY: cambiarlo
#  alteraría una pantalla ≥768px, que queda igual que siempre.
# ═══════════════════════════════════════════════════════════════════════════════

def dias_desde_inscripcion(created_at, hoy=None) -> int:
    """Días (de CHILE) desde el alta del alumno: 0 = se inscribió hoy.

    Se cuentan DÍAS CHILENOS, no horas: un alta de las 21:30 CLT es "hoy" aunque en
    UTC ya sea mañana (mismo criterio que el resto del panel). Sin fecha -> 0, que es
    el lado honesto: nunca un número inventado.
    """
    dia_alta = fecha_chile(created_at)
    if dia_alta is None:
        return 0
    return max(0, ((hoy or hoy_santiago()) - dia_alta).days)


def estado_prueba(asistio_prueba: bool, tiene_plan_vigente: bool) -> str:
    """Estado del alumno en prueba (lo que pinta el panel móvil):

      'sin_clase'  -> 🟡 se inscribió y AÚN no tiene asistencia marcada con su crédito;
      'sin_plan'   -> 🔵 ya tomó la clase de prueba y sigue sin plan vigente;
      'convertido' -> ya tiene un plan vigente: contrató, así que la pantalla no lo
                      lista (sólo invita a los dos casos de arriba).
    """
    if tiene_plan_vigente:
        return "convertido"
    return "sin_plan" if asistio_prueba else "sin_clase"




def _suscripciones_prueba(db: Session, tenant_id: int):
    """`(Usuario, Suscripcion)` del plan "Prueba" con el crédito VIGENTE hoy.

    Se ordena para que la primera fila de cada alumno sea la de prueba que está
    corriendo (puede haber más de una suscripción "Prueba" histórica). La vigencia
    usa `da_acceso_hoy` (día de Chile: el día de vencimiento vale completo), igual
    que el resto del sistema.
    """
    return (
        db.query(Usuario, Suscripcion)
        .join(Suscripcion, Suscripcion.usuario_id == Usuario.id)
        .join(Plan, Plan.id == Suscripcion.plan_id)
        .filter(
            Usuario.tenant_id == tenant_id,
            Usuario.rol == RolUsuario.alumno,
            Plan.tenant_id == tenant_id,
            Plan.nombre == "Prueba",
            da_acceso_hoy(Suscripcion.estado, Suscripcion.fecha_expiracion,
                          Suscripcion.fecha_inicio),
        )
        .order_by(Usuario.id, Suscripcion.fecha_inicio.desc(), Suscripcion.id.desc())
        .all()
    )


def _alumnos_con_asistencia_de_prueba(db: Session, tenant_id: int, alumno_ids: list,
                                      inicio_prueba: dict) -> set:
    """Ids de los alumnos que YA tienen asistencia marcada con su crédito de prueba.

    La marca es `reservas.asistio = true` (la MISMA que usa todo el panel: reservar
    NO es asistir; `asistencias` es el histórico agregado) sobre una clase que cae
    DENTRO del período de la prueba (desde su `fecha_inicio`).
    """
    if not alumno_ids:
        return set()
    filas = (
        db.query(Reserva.alumno_id, Clase.fecha)
        .join(Clase, Clase.id == Reserva.clase_id)
        .filter(
            Reserva.tenant_id == tenant_id,
            Reserva.alumno_id.in_(alumno_ids),
            Reserva.asistio.is_(True),
        )
        .all()
    )
    asistieron = set()
    for alumno_id, fecha_clase in filas:
        if fecha_clase is None:
            continue
        inicio = inicio_prueba.get(alumno_id)
        # Sin `fecha_inicio` cargada (la columna es NULL-able en la BD real) cualquier
        # asistencia vale: es preferible clasificarlo como "ya fue" que afirmar que no
        # tomó una clase que sí tomó.
        if inicio is None or fecha_clase >= inicio:
            asistieron.add(alumno_id)
    return asistieron


def _planes_vigentes_por_alumno(db: Session, tenant_id: int, alumno_ids: list) -> dict:
    """`{alumno_id: nombre_del_plan}` con el plan COMERCIAL vigente HOY de cada alumno.

    Si un alumno tuviera más de una suscripción comercial vigente (dato anómalo),
    gana la de `fecha_inicio` más reciente: es la que el admin espera ver en la fila.
    `plan_comercial` deja fuera el "Pase de regreso" y el propio plan "Prueba".
    """
    if not alumno_ids:
        return {}
    filas = (
        db.query(Suscripcion.usuario_id, Plan.nombre)
        .join(Plan, Plan.id == Suscripcion.plan_id)
        .filter(
            Suscripcion.tenant_id == tenant_id,
            Suscripcion.usuario_id.in_(alumno_ids),
            Plan.nombre != "Prueba",
            plan_comercial(Plan.es_comercial),
            da_acceso_hoy(Suscripcion.estado, Suscripcion.fecha_expiracion,
                          Suscripcion.fecha_inicio),
        )
        .order_by(Suscripcion.usuario_id, Suscripcion.fecha_inicio.desc(),
                  Suscripcion.id.desc())
        .all()
    )
    planes = {}
    for usuario_id, nombre_plan in filas:
        planes.setdefault(usuario_id, nombre_plan)
    return planes


def _alumnos_con_plan_vigente(db: Session, tenant_id: int, alumno_ids: list) -> set:
    """Ids con un plan COMERCIAL vigente hoy: ya se convirtieron en clientes.

    Delega en `_planes_vigentes_por_alumno` para que el listado de "nuevos" y el
    conjunto de convertidos no puedan usar criterios distintos.
    """
    return set(_planes_vigentes_por_alumno(db, tenant_id, alumno_ids))


def envio_fue_hoy(ultimo_envio, hoy: date | None = None) -> bool:
    """¿El ÚLTIMO correo manual salió HOY en el calendario de CHILE?

    `_ultimos_envios_manuales` devuelve el instante como texto ISO (`timestamptz`
    leído sin zona), así que acá se aceptan las dos formas: texto y `datetime`.
    Un envío de las 21:30 CLT es "hoy" aunque en UTC ya sea mañana.

    Sin dato (o con un dato ilegible) devuelve `False`: el botón tiene que poder
    usarse; un valor sucio no puede dejarlo bloqueado para siempre.
    """
    if not ultimo_envio:
        return False
    if isinstance(ultimo_envio, str):
        try:
            ultimo_envio = datetime.fromisoformat(ultimo_envio)
        except ValueError:
            return False
    if not isinstance(ultimo_envio, datetime):
        return False
    return fecha_chile(ultimo_envio) == (hoy or hoy_santiago())


def _ultimos_envios_manuales(db: Session, alumno_ids: list, tipos=None) -> dict:
    """`{alumno_id: 'YYYY-MM-DDTHH:MM:SS'}` del ÚLTIMO correo MANUAL enviado.

    Una sola consulta (GROUP BY) para toda la lista: alimenta el "Correo enviado
    hace X" de cada fila. Sólo cuenta `estado = 'enviado'`: una fila `fallido` NO es
    un envío (el correo no salió).
    """
    if not alumno_ids:
        return {}
    tipos = tipos or tuple(TIPOS_PRUEBA_MANUAL.values())
    filas = (
        db.query(NotificacionEnviada.alumno_id,
                 func.max(NotificacionEnviada.fecha_envio))
        .filter(
            NotificacionEnviada.alumno_id.in_(alumno_ids),
            NotificacionEnviada.tipo.in_(tipos),
            NotificacionEnviada.estado == "enviado",
        )
        .group_by(NotificacionEnviada.alumno_id)
        .all()
    )
    return {alumno_id: (fecha.isoformat() if fecha else None)
            for alumno_id, fecha in filas}


@router.get("/alumnos-prueba")
def get_alumnos_en_prueba(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_coach),
):
    """Alumnos con el crédito de PRUEBA vigente, con su estado (panel móvil <768px).

    - `estado` = `estado_prueba()`: `sin_clase` (🟡 todavía no tomó la clase) o
      `sin_plan` (🔵 la tomó y sigue sin plan). Los `convertido` no se listan.
    - `dias_inscrito` = días de CHILE desde el alta (`dias_desde_inscripcion`).
    - `ultimo_envio` = fecha del último correo MANUAL de prueba (o None): es el
      "Correo enviado hace X" de la fila.
    - `total` / `sin_clase` / `sin_plan` cuentan lo MISMO que `alumnos` (el panel no
      suma a los convertidos).

    Tres consultas con IN para toda la página (asistencia, plan vigente y envíos
    manuales): nunca una por alumno.
    """
    tenant_id = current_user["tenant_id"]
    filas = _suscripciones_prueba(db, tenant_id)

    alumnos, ids, inicio_prueba = [], [], {}
    for usuario, sus in filas:
        if usuario.id in inicio_prueba:
            continue  # ya quedó la suscripción de prueba más reciente
        inicio_prueba[usuario.id] = fecha_chile(sus.fecha_inicio)
        ids.append(usuario.id)
        alumnos.append({
            "id": usuario.id,
            "nombre": usuario.nombre,
            "correo": usuario.correo,
            "fecha_alta": usuario.created_at.isoformat() if usuario.created_at else None,
            "dias_inscrito": dias_desde_inscripcion(usuario.created_at),
            "creditos_disponibles": sus.creditos_disponibles,
        })

    asistieron = _alumnos_con_asistencia_de_prueba(db, tenant_id, ids, inicio_prueba)
    convertidos = _alumnos_con_plan_vigente(db, tenant_id, ids)
    ultimos = _ultimos_envios_manuales(db, ids)

    listados = []
    for alumno in alumnos:
        alumno["asistio_prueba"] = alumno["id"] in asistieron
        alumno["estado"] = estado_prueba(alumno["asistio_prueba"],
                                        alumno["id"] in convertidos)
        alumno["ultimo_envio"] = ultimos.get(alumno["id"])
        if alumno["estado"] != "convertido":
            listados.append(alumno)

    return {
        "total": len(listados),
        "sin_clase": sum(1 for a in listados if a["estado"] == "sin_clase"),
        "sin_plan": sum(1 for a in listados if a["estado"] == "sin_plan"),
        "alumnos": listados,
    }


@router.get("/alumnos-nuevos")
def get_alumnos_nuevos(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_coach),
):
    """Alumnos dados de alta en el MES EN CURSO, con su fecha de alta.

    Reutiliza `_inicio_fin_mes()` de `reportes`: son los MISMOS bordes de mes que
    cuenta `nuevosAlumnosMes` (el "+N nuevos este mes" del KPI "Alumnos activos"),
    así el listado y el número no pueden decir cosas distintas.
    """
    tenant_id = current_user["tenant_id"]
    inicio, fin = _inicio_fin_mes()
    desde = inicio.date()
    hasta = fin.date() + timedelta(days=1)
    # Decisión 4: Nuevo = pagó membresía/matrícula o se inscribió en Prueba;
    # Migrado = resto de los creados. La lista es de NUEVOS; migrados es nota.
    from app.services import alumnos_nuevos as alumnos_nuevos_svc
    resumen = alumnos_nuevos_svc.resumen_alumnos_nuevos(
        db, tenant_id, desde, hasta)
    filas = alumnos_nuevos_svc.listar_alumnos_nuevos(
        db, tenant_id, desde, hasta)

    # Una sola consulta para todo el listado (no una por fila).
    planes_vigentes = _planes_vigentes_por_alumno(
        db, tenant_id, [fila["id"] for fila in filas])

    return {
        "total": resumen["nuevos"],
        "migrados": resumen["migrados"],
        "total_creados": resumen["total"],
        "desde": inicio.isoformat(),
        "hasta": fin.isoformat(),
        "alumnos": [{
            "id": fila["id"],
            "nombre": fila["nombre"],
            "fecha_alta": fila["fecha"],
            # La tarjeta "Convertidos" y este listado tienen que poder cruzarse:
            # si el alta ya contrató un plan comercial vigente, la fila lo dice.
            "convertido": fila["id"] in planes_vigentes,
            "plan_nombre": planes_vigentes.get(fila["id"]),
        } for fila in filas],
    }



@router.get("/alumnos-convertidos")
def get_alumnos_convertidos(
    anio: int,
    mes: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Altas de plan COMERCIAL de un mes, con el detalle que respalda el KPI.

    La tarjeta "Convertidos" del Dashboard sale de `monthly_kpis` y sólo muestra un
    número. Este endpoint permite abrir una vista dedicada con las MISMAS filas que
    cuentan ese número: suscripciones con `fecha_inicio` dentro del mes y un plan de
    precio > 0 (la definición de compra del BI, que deja fuera la prueba y los
    regalos). No filtra por `estado`: una compra del período sigue siendo una compra
    aunque el plan ya haya vencido.

    El mes se interpreta en hora de Chile, igual que el resto de los cortes del panel.
    """
    if mes < 1 or mes > 12:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Mes inválido: debe estar entre 1 y 12",
        )
    hoy = hoy_santiago()
    if anio < 2000 or anio > hoy.year + 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Año inválido",
        )

    desde = date(anio, mes, 1)
    hasta = date(anio, mes, calendar.monthrange(anio, mes)[1])
    inicio = datetime.combine(desde, time.min, tzinfo=SANTIAGO)
    fin = datetime.combine(hasta + timedelta(days=1), time.min, tzinfo=SANTIAGO)

    tenant_id = current_user["tenant_id"]
    filas = (
        db.query(Suscripcion, Usuario, Plan)
        .join(Usuario, Usuario.id == Suscripcion.usuario_id)
        .join(Plan, Plan.id == Suscripcion.plan_id)
        .filter(
            Suscripcion.tenant_id == tenant_id,
            Usuario.tenant_id == tenant_id,
            Usuario.rol == RolUsuario.alumno,
            Plan.tenant_id == tenant_id,
            Plan.precio_clp.isnot(None),
            Plan.precio_clp > 0,
            Suscripcion.fecha_inicio >= inicio,
            Suscripcion.fecha_inicio < fin,
        )
        .order_by(Suscripcion.fecha_inicio.desc(), Suscripcion.id.desc())
        .all()
    )

    alumnos = [{
        "id": usuario.id,
        "suscripcion_id": suscripcion.id,
        "nombre": usuario.nombre,
        "correo": usuario.correo,
        "plan_nombre": plan.nombre,
        "precio_clp": int(plan.precio_clp or 0),
        "fecha_inicio": (suscripcion.fecha_inicio.isoformat()
                         if suscripcion.fecha_inicio else None),
        "fecha_expiracion": (suscripcion.fecha_expiracion.isoformat()
                             if suscripcion.fecha_expiracion else None),
        "estado": (suscripcion.estado.value
                   if hasattr(suscripcion.estado, "value") else suscripcion.estado),
    } for suscripcion, usuario, plan in filas]

    return {
        "anio": anio,
        "mes": mes,
        "desde": str(desde),
        "hasta": str(hasta),
        "total": len(alumnos),
        "alumnos": alumnos,
    }



@router.get("/alumnos/{usuario_id}/codigo-referido")
def get_codigo_referido_alumno(
    usuario_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Código de referido de UN alumno del box, para la ficha del panel admin.

    `GET /referidos/mi-codigo` sólo responde al propio alumno (403 para staff);
    acá el admin consulta el código de cualquier alumno de SU box. Si el alumno
    no tiene fila en `codigos_referido` (alumno histórico sin backfill), se
    responde 200 con `codigo: null` en vez de un 404/500: es un estado normal
    del dato, no un error.
    """
    tenant_id = current_user["tenant_id"]
    alumno = db.query(Usuario).filter(
        Usuario.id == usuario_id,
        Usuario.tenant_id == tenant_id,
        Usuario.rol == RolUsuario.alumno,
    ).first()
    if alumno is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Alumno {usuario_id} no encontrado en este box",
        )

    try:
        codigo = _codigo_propio(db, usuario_id)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_404_NOT_FOUND:
            return {"codigo": None, "activo": False, "fecha_creacion": None}
        raise
    return svc.datos_mi_codigo(codigo)


@router.get("/alumnos/{usuario_id}/referidos-usados")
def get_referidos_usados(
    usuario_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Quién usó el código de referido de UN alumno, para la ficha admin.

    Lista las aplicaciones de código (`referidos_aplicados`) en las que el alumno
    fue el INVITADOR, con el nombre/correo del invitado (join a `usuarios`),
    ordenadas por fecha de ingreso descendente (la más reciente primero).

    Mismo guard que el endpoint vecino `codigo-referido`: el alumno tiene que
    existir, ser del box del token y tener rol alumno (si no → 404).
    """
    tenant_id = current_user["tenant_id"]
    alumno = db.query(Usuario).filter(
        Usuario.id == usuario_id,
        Usuario.tenant_id == tenant_id,
        Usuario.rol == RolUsuario.alumno,
    ).first()
    if alumno is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Alumno {usuario_id} no encontrado en este box",
        )

    filas = (
        db.query(ReferidoAplicado, Usuario)
        .join(Usuario, Usuario.id == ReferidoAplicado.usuario_invitado_id)
        .filter(ReferidoAplicado.usuario_invitador_id == usuario_id)
        .order_by(ReferidoAplicado.fecha_ingreso_codigo.desc(),
                  ReferidoAplicado.id.desc())
        .all()
    )

    def _iso(fecha):
        return fecha.isoformat() if fecha else None

    def _valor_estado(estado):
        return estado.value if hasattr(estado, "value") else estado

    return [{
        "usuario_invitado_id": aplicado.usuario_invitado_id,
        "nombre": invitado.nombre,
        "correo": invitado.correo,
        "fecha_ingreso_codigo": _iso(aplicado.fecha_ingreso_codigo),
        "estado": _valor_estado(aplicado.estado),
        "fecha_conversion": _iso(aplicado.fecha_conversion),
    } for aplicado, invitado in filas]


# ── Invitación MANUAL por correo (preview + envío) ───────────────────────────
def _alumno_prueba_para_invitar(db: Session, current_user: dict, alumno_id: int):
    """Guards comunes del preview y del envío: `(alumno, estado, dias_inscrito)`.

    El alumno tiene que ser del box del token y tener el crédito de prueba VIGENTE.
    Si ya contrató ('convertido') se corta acá: la invitación de prueba no
    corresponde y el panel no debe poder mandarla (mismo espíritu que el candado de
    las plantillas de Fidelización, que no mandan un correo que los datos no
    respaldan).
    """
    tenant_id = current_user["tenant_id"]
    alumno = (
        db.query(Usuario)
        .filter(Usuario.id == alumno_id, Usuario.tenant_id == tenant_id,
                Usuario.rol == RolUsuario.alumno)
        .first()
    )
    if not alumno:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Alumno {alumno_id} no encontrado en este box",
        )
    if not alumno.correo:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El alumno no tiene correo registrado: no hay a dónde mandar la invitación",
        )

    sus = (
        db.query(Suscripcion)
        .join(Plan, Plan.id == Suscripcion.plan_id)
        .filter(
            Suscripcion.usuario_id == alumno.id,
            Suscripcion.tenant_id == tenant_id,
            Plan.nombre == "Prueba",
            da_acceso_hoy(Suscripcion.estado, Suscripcion.fecha_expiracion,
                          Suscripcion.fecha_inicio),
        )
        .order_by(Suscripcion.fecha_inicio.desc(), Suscripcion.id.desc())
        .first()
    )
    if not sus:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El alumno no tiene el crédito de prueba vigente",
        )

    inicio = {alumno.id: fecha_chile(sus.fecha_inicio)}
    asistio = alumno.id in _alumnos_con_asistencia_de_prueba(db, tenant_id,
                                                            [alumno.id], inicio)
    convertido = alumno.id in _alumnos_con_plan_vigente(db, tenant_id, [alumno.id])
    estado = estado_prueba(asistio, convertido)
    if estado == "convertido":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El alumno ya tiene un plan vigente: no corresponde la invitación de prueba",
        )
    return alumno, estado, dias_desde_inscripcion(alumno.created_at)


@router.get("/alumnos-prueba/{alumno_id}/invitacion/preview")
def preview_invitacion_prueba(
    alumno_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_coach),
):
    """Vista previa del correo manual: el asunto y el HTML EXACTOS que se mandan.

    GET sin efectos: no manda ni registra nada. Usa las MISMAS funciones de render
    que el envío real (como el preview del panel coach), así el modal no puede
    mostrar algo distinto de lo que sale.
    """
    alumno, estado, dias = _alumno_prueba_para_invitar(db, current_user, alumno_id)

    if estado == "sin_clase":
        asunto, html = render_email_clase_prueba(alumno.nombre, dias)
    else:
        asunto, html = render_email_contratar_plan(alumno.nombre)
    # El pie del box se resuelve con la MISMA conexión del request (ver
    # email_service.contacto_del_box): abrir otra dejaba al handler esperando el pool.
    html = render_con_contacto(html, current_user["tenant_id"], db=db)

    # El "último envío" viaja en el MISMO GET: el modal lo muestra antes de
    # decidir (y sabe si ya salió HOY, para no ofrecer un envío que el backend
    # va a descartar por la dedupe diaria).
    ultimo = _ultimos_envios_manuales(db, [alumno.id]).get(alumno.id)

    return {
        "alumno_id": alumno.id,
        "nombre": alumno.nombre,
        "destinatario": alumno.correo,
        "asunto": asunto,
        "html": html,
        "estado": estado,
        "tipo": TIPOS_PRUEBA_MANUAL[estado],
        "dias_inscrito": dias,
        "ultimo_envio": ultimo,
        "enviado_hoy": envio_fue_hoy(ultimo),
    }



@router.get("/alumnos-prueba/{alumno_id}/invitacion/vista-previa")
def vista_previa_invitacion_prueba(
    alumno_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Vista previa SOLO ADMIN del correo manual (la usa el padrón de escritorio).

    Es el MISMO payload que `preview_invitacion_prueba` (mismo armado: las funciones
    de render de `email_service` y el contacto del box), sin enviar ni registrar
    nada. La única diferencia es el guard: acá sólo administrador; el `preview` del
    panel móvil sigue admitiendo coach porque ese flujo ya existía así.
    """
    return preview_invitacion_prueba(alumno_id=alumno_id, db=db,
                                     current_user=current_user)


@router.post("/alumnos-prueba/{alumno_id}/invitacion")
def enviar_invitacion_prueba(
    alumno_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_coach),
):
    """Manda la invitación manual (un correo por alumno + tipo + día).

    El estado lo decide el BACKEND (el mismo `estado_prueba()` que pinta la lista):
    el correo que sale es el que corresponde al dato, sin que el cliente pueda pedir
    la plantilla equivocada.

    Dedupe: `_reclamar_envio` reclama la fila de HOY con el índice único parcial
    `(alumno_id, tipo, dia_chile)` — la MISMA pieza que usan las alertas del
    scheduler, pero con un `tipo` PROPIO (`*_manual`): no bloquea ni cuenta como
    alerta automática. Si ya se mandó hoy no se manda de nuevo y se devuelve la hora
    del envío (`ya_enviado: true`) para que la fila diga "Correo enviado hace X".
    """
    alumno, estado, dias = _alumno_prueba_para_invitar(db, current_user, alumno_id)
    tenant_id = current_user["tenant_id"]
    tipo = TIPOS_PRUEBA_MANUAL[estado]

    envio_id = reclamar_envio_manual(db, alumno.id, tipo, tenant_id=tenant_id)
    if envio_id is None:
        return {
            "exito": True,
            "ya_enviado": True,
            "estado": "enviado",
            "detalle_error": None,
            "tipo": tipo,
            "estado_prueba": estado,
            "dias_inscrito": dias,
            "enviado_en": _ultimos_envios_manuales(db, [alumno.id]).get(alumno.id),
        }

    if estado == "sin_clase":
        exito = send_clase_prueba(alumno.nombre, alumno.correo, dias, registrar=False)
    else:
        exito = send_contratar_plan(alumno.nombre, alumno.correo, registrar=False)
    # La fila ya la reclamó `reclamar_envio_manual` (el envío no registra otra): acá
    # se guarda el asunto y el cuerpo HTML que `_enviar` acaba de armar, también en
    # `EMAIL_MODO=noop` (migración 104), para verlo en /admin/notificaciones.
    guardar_contenido(db, envio_id, email_service.ULTIMO_ASUNTO,
                      email_service.ULTIMO_HTML, tipo=tipo)

    detalle_error = None
    if not exito:
        detalle_error = email_service.ULTIMO_ERROR_SMTP or (
            "No se pudo enviar el correo (revisar SMTP y el correo del alumno).")
        _marcar_fallido(db, envio_id, f"{tipo} FALLIDO -> {alumno.correo}")

    registrar_auditoria(
        db,
        tenant_id=tenant_id,
        usuario_id=current_user["usuario_id"],
        accion="EMAIL_MANUAL",
        entidad="usuario",
        entidad_id=alumno.id,
        detalle={"tipo": tipo, "estado_prueba": estado, "dias_inscrito": dias,
                 "exito": exito, "origen": "panel_admin_movil"},
    )

    return {
        "exito": exito,
        "ya_enviado": False,
        "estado": "enviado" if exito else "fallido",
        "detalle_error": detalle_error,
        "tipo": tipo,
        "estado_prueba": estado,
        "dias_inscrito": dias,
        "enviado_en": (_ultimos_envios_manuales(db, [alumno.id]).get(alumno.id)
                       if exito else None),
    }


# ── Activación manual de un plan (rescate del admin, sin Mercado Pago) ───────
@router.post("/planes/{plan_id}/activar-manual")
def activar_plan_manual(
    plan_id: int,
    datos: ActivacionManualPlanRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Activa un plan a mano para un alumno del box.

    Para cuando el dinero entró por fuera del flujo online (efectivo,
    transferencia directa) o cuando Mercado Pago COBRÓ pero el webhook nunca
    llegó: antes, en ese caso, el admin no podía aprobar la solicitud (409 por
    el guard del pago online sin confirmar) y el alumno quedaba sin plan.

    Usa la MISMA función que la aprobación normal (`activar_plan` con
    `forzar=True`): crea la suscripción con inicio HOY (hora de Chile), los
    créditos del plan, la transacción financiera, la auditoría y el correo al
    alumno. Si el alumno ya tiene un plan vigente, el nuevo queda EN COLA.

    Seguridad: `tenant_id` y `actor_id` salen del JWT del admin
    (`get_current_admin`), nunca del body. Un plan o un alumno de otro box
    responden 404 (no se revela que existen).
    """
    try:
        return aprobacion_planes.activar_plan_manual(
            db,
            tenant_id=current_user["tenant_id"],
            alumno_id=datos.alumno_id,
            plan_id=plan_id,
            actor_id=current_user["usuario_id"],
            motivo=datos.motivo,
            background_tasks=background_tasks,
        )
    except aprobacion_planes.PlanNoEncontrado:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Plan no encontrado")
    except aprobacion_planes.AlumnoNoEncontrado:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Alumno no encontrado")
    except aprobacion_planes.SolicitudNoProcesable as error:
        if error.motivo == "ya_en_cola":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=("El alumno ya tiene un plan en cola: primero debe "
                        "activarse el que está esperando."))
        if error.motivo == "otra_pendiente":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=("El alumno tiene otra solicitud pendiente: actívala o "
                        "recházala antes de activar esta."))
        if error.motivo == "ya_activa":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="El alumno ya tiene este plan activo.")
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="La solicitud ya fue procesada (aprobada o rechazada).")


# ── Tarjeta "Pagos del día" del dashboard ───────────────────────────────────
@router.get("/pagos-del-dia")
def pagos_del_dia(
    dia: Optional[date] = Query(
        None, description="Día en hora de Chile (YYYY-MM-DD). Por defecto, hoy."),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Cobros de PLANES del día del box: cantidad, total CLP y lista.

    Filtra `pagos` por el día chileno de `coalesce(pagado_en, created_at)` y por
    estado `aprobado`/`pendiente` (un `iniciado` es un checkout abandonado: no se
    muestra). Cada fila dice si el plan ya está ACTIVO o si quedó "pendiente de
    activar" — el estado del negocio sale de la suscripción del cobro, no del
    estado de MP.

    🔒 `tenant_id` del token (`get_current_admin`): nunca se ve el día de otro box.
    """
    return pagos_dia_svc.resumen_del_dia(
        db, current_user["tenant_id"], dia=dia)

# ── Tarjetas "Negocio del mes" del dashboard ────────────────────────────────
# Las tres leen `pagos` (no `transacciones_financieras`, que es caja) y usan el
# mes calendario de America/Santiago. `tenant_id` sale SIEMPRE del token.
@router.get("/ingreso-mes")
def ingreso_mes(
    anio: Optional[int] = Query(
        None, ge=2000, le=2100, description="Año (default: el del mes en curso)"),
    mes: Optional[int] = Query(
        None, ge=1, le=12, description="Mes 1-12 (default: el mes en curso)"),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Cobros APROBADOS del mes agrupados por día (todos los planes + Bazar).

    `dias` trae cada día del mes con su total (0 incluido) y `total_clp` es la
    suma del mes. Reutiliza la serialización de "Pagos del día": la lista de
    cobros del mes y la del día no pueden describir el mismo pago distinto.
    """
    return dashboard_svc.resumen_ingreso_mes(
        db, current_user["tenant_id"], anio=anio, mes=mes)


@router.get("/membresias-mes")
def membresias_mes(
    anio: Optional[int] = Query(
        None, ge=2000, le=2100, description="Año (default: el del mes en curso)"),
    mes: Optional[int] = Query(
        None, ge=1, le=12, description="Mes 1-12 (default: el mes en curso)"),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Membresías VENDIDAS del mes, por plan (fuente ÚNICA: `membresias_vendidas`).

    Filas de `transacciones_financieras` con tipo `ingreso` y categoría
    `membresia` que pasan `sql_transaccion_real` (sin cuentas `es_prueba`) del
    mes calendario de Chile; el plan se resuelve por la referencia (suscripción
    o solicitud). NO usa `pagos` ni suscripciones por `fecha_inicio`.
    `cargas_sin_cobro` = suscripciones comerciales del período sin transacción de
    membresía: línea aparte, nunca se suma a `total_altas`.
    """
    return dashboard_svc.ranking_planes_mes(
        db, current_user["tenant_id"], anio=anio, mes=mes)


@router.get("/mrr")
def mrr(
    fecha: Optional[date] = Query(
        None,
        description=("Fecha de corte en Chile (YYYY-MM-DD). Sólo se admite "
                     "hoy: el MRR histórico requiere snapshot de créditos.")),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """MRR de HOY: membresías vigentes y con créditos disponibles.

    "Activa" = la MISMA regla de `_plan_vigente_usable`: estado activo, plan
    pagado (`precio_clp > 0`), vigente por día chileno y créditos `> 0` o
    `NULL` (ilimitado). Se excluyen los planes de prueba.

    No se compara con el cierre del mes anterior: no hay snapshot histórico
    de créditos. Una `fecha` distinta de hoy responde 400.
    """
    try:
        return dashboard_svc.mrr_por_plan(
            db, current_user["tenant_id"], fecha=fecha)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from error



@router.get("/alumnos-activos")
def alumnos_activos(
    limite: int = Query(
        10, ge=1, le=50,
        description="Cuántos alumnos devolver en el resumen (el total va aparte)"),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Resumen de alumnos ACTIVOS hoy: total + últimos `limite` (para el panel).

    "Activo" = usuario `rol='alumno'`, estado activo, no `es_prueba`, con una
    suscripción vigente hoy (día chileno). Es la MISMA base que usa el conteo de
    "Alumnos en riesgo" en `/kpis/churn` (`total_activos`), así que el riesgo
    nunca puede superar a los activos. El padrón completo sigue en
    `/admin/alumnos?estado=activo`.
    """
    return dashboard_svc.listar_alumnos_activos(
        db, current_user["tenant_id"], limite=limite)


@router.get("/ocupacion-mes")
def ocupacion_mes(
    anio: Optional[int] = Query(
        None, ge=2000, le=2100, description="Año (default: el del mes en curso)"),
    mes: Optional[int] = Query(
        None, ge=1, le=12, description="Mes 1-12 (default: el mes en curso)"),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Ocupación del mes POR CLASE: asistencias reales / cupo de cada realizada.

    Misma fórmula y filtros que `metricas_service.ocupacion_promedio` (la fuente
    del número de la tarjeta "Ocupación"): el total de este panel coincide con
    la tarjeta. Las clases sin cupo se informan aparte y no entran al %.
    """
    return dashboard_svc.ocupacion_mes_por_clase(
        db, current_user["tenant_id"], anio=anio, mes=mes)

