"""Panel de control de la ACTIVACIÓN de los alumnos migrados desde BoxMagic.

⚠️ No confundir con `api/v1/migracion.py` (prefijo `/api/v1/migracion`), que es un
utillaje viejo para correr ALTER TABLE ad-hoc por HTTP. Este router responde bajo
`/api/v1/migracion-boxmagic`; es de sólo lectura SALVO la corrección puntual del
padrón (`PUT /candidatos/{id}`), que sólo escribe `candidatos_boxmagic`.

QUÉ HACE
--------
`GET /activacion` responde en qué etapa del embudo está cada CANDIDATO del padrón de
BoxMagic (`candidatos_boxmagic`, grupo 'activacion'):

    sin_invitar -> correo_enviado -> password_cambiada -> registro_completo
                                                          -> plan_comprado

FUENTE DE DATOS (2026-12, antes de la migración real)
----------------------------------------------------
El padrón es el Excel de BoxMagic (`candidatos_boxmagic`): los alumnos reales existen
en el panel ANTES de tener cuenta en el SaaS. Cada candidato se cruza POR CORREO
(normalizado) con la tabla `usuarios` real:

  * si YA hay un `Usuario` con ese correo, la etapa se deduce de SUS columnas (la misma
    lógica de siempre, ver abajo);
  * si todavía NO hay cuenta, la etapa es `sin_invitar` (crear la cuenta es un paso
    POSTERIOR y aparte, el día de la migración real), SALVO que ya se le haya enviado
    el correo de activación (`correo_migracion_enviado_en` no nulo), en cuyo caso es
    `correo_enviado`.

Todo se DEDUCE de columnas que ya existen (no hay tabla de etapas que se pueda
desincronizar del dato real):

  * `plan_comprado`      -> tiene al menos una fila en `suscripciones` (cualquier
                            estado: haber comprado es un hecho, no un estado actual).
  * `registro_completo`  -> `acepta_tyc_en` y `acepta_salud_en` no nulos (dejó los
                            dos consentimientos del alta).
  * `password_cambiada`  -> `cambiar_password_al_login` en False Y
                            `correo_migracion_enviado_en` no nulo (migración 077).
                            El segundo requisito es clave: el alta pública normal
                            también deja el flag en False, así que sin la marca de
                            migración TODO alumno normal aparecería acá.
  * `correo_enviado`     -> `correo_migracion_enviado_en` no nulo.
  * `sin_invitar`        -> el resto.

DECISIONES
----------
* Alcance: sólo el padrón del box del token (`candidatos_boxmagic.tenant_id`) y, del
  lado de `usuarios`, sólo alumnos (`rol = 'alumno'`) del mismo box. Es un panel de
  administración, así que nunca se puede ver otra tenant.
* `activado_hoy` = el hito de la etapa alcanzada cayó en las últimas 24 h (ventana
  móvil, no día calendario: el panel se mira a cualquier hora). `sin_invitar` no
  tiene hito, así que siempre es False.
* En `password_cambiada` no hay columna propia del cambio de contraseña: se usa
  `correo_migracion_enviado_en`, el único instante de ese tramo que está en la fila.
* En la respuesta, `id` es el id del `Usuario` REAL (None si todavía no hay cuenta) y
  `candidato_id` el de `candidatos_boxmagic`. El panel usa `candidato_id` como clave de
  la fila y `id` para las acciones (que necesitan una cuenta real).

RECUPERACIÓN DE INACTIVOS (Fase 2)
----------------------------------
`GET /recuperacion` lista los CANDIDATOS del padrón con grupo 'recuperacion' (los que
en BoxMagic están `Inactivo`) y el estado de su oferta. `POST
/recuperacion/{candidato_id}/promocion` configura una oferta puntual y manda un correo
DEDICADO a esa oferta, y `PUT /recuperacion/{candidato_id}/marcar-recuperado` cierra el
ciclo cuando el alumno vuelve.

La oferta es un BENEFICIO REAL, no sólo un correo: `dias_gratis` son CLASES gratis
(el nombre del tipo quedó mal desde el principio; se mantiene por compatibilidad) y se
pueden ofrecer de 1 a 15 — el MISMO rango que valida Fidelización
(`beneficios_service.CLASES_MIN/MAX`). `descuento_porcentaje` es 1-100 %. El tipo
`descuento_monto` ya NO se ofrece (no tiene equivalente en el sistema de cobro): la
constante sobrevive sólo para las filas históricas.

Cuando ese alumno se registra (`POST /api/v1/alumnos/registro/alumno-nuevo`), el alta
aplica la oferta: liga la fila a la cuenta nueva, crea el `Beneficio` real y la marca
como `recuperado` (ver `services/promociones_recuperacion_service.py`).

El destinatario es el CANDIDATO del padrón (`candidato_id`, migración 080): los
desertores de BoxMagic todavía no tienen cuenta y crearla es un paso posterior. Si ese
correo ya existe en `usuarios`, la oferta se liga TAMBIÉN a la cuenta (`usuario_id`) y
el correo sale a esa persona; si no, `usuario_id` queda NULL.

`GET /recuperacion/{candidato_id}/promocion/preview` (Fase 6) devuelve el ASUNTO y el
HTML del correo que mandaría ese POST, para que el admin lo lea antes de confirmar. Es
de sólo lectura: no escribe en `promociones_recuperacion` ni manda nada.

CORRECCIÓN DEL PADRÓN (ambos paneles)
------------------------------------
`PUT /candidatos/{candidato_id}` permite corregir `nombre` y `correo` del padrón (el
Excel real trae correos truncados/mal escritos). Valida el correo, respeta el UNIQUE
`(tenant_id, correo)` y BLOQUEA el cambio de correo si el candidato ya tiene una cuenta
real: ese vínculo es por correo y cambiarlo rompería el LEFT JOIN.
"""
import hashlib
import logging
import secrets
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from fastapi import (APIRouter, BackgroundTasks, Depends, HTTPException,
                     Query, status)
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_admin
from app.core.security import get_password_hash
from app.core.urls import url_frontend
from app.db.database import get_db
from app.models.candidato_boxmagic import (
    ESTADO_BOXMAGIC_ACTIVO, ESTADO_BOXMAGIC_COMPLETADO, GRUPO_ACTIVACION,
    GRUPO_RECUPERACION, ORIGEN_BOXMAGIC, ORIGEN_MANUAL, CandidatoBoxmagic,
    normalizar_correo,
)
from app.models.configuracion import ConfiguracionNegocio
from app.models.plan import Plan
from app.models.promocion_recuperacion import (
    ESTADO_PROMO_ENVIADA, ESTADO_PROMO_RECUPERADO, ESTADO_PROMO_VENCIDA,
    TIPO_BENEFICIO_DIAS_GRATIS, TIPOS_BENEFICIO_PROMOCION, PromocionRecuperacion,
)
from app.models.suscripcion import Suscripcion
from app.models.token_migracion_boxmagic import TokenMigracionBoxmagic
from app.models.usuario import RolUsuario, Usuario
from app.services import beneficios_service, email_service
# Código de referido del alumno nuevo (Fase 2). Mismo helper que el auto-registro
# (`alumnos.py`) y el alta del admin (`usuarios.py`): sólo alumnos, en la misma
# transacción del alta (no commitea; el endpoint commitea).
from app.services.referidos_service import asignar_codigo_referido
# Hito del box para el bloqueo de Inteligencia de Negocio (6 meses desde la 1ª
# activación real del padrón). Idempotente y dentro de la misma transacción.
from app.services.bloqueo_bi import marcar_primera_activacion
# "¿Hace cuánto no entrena?" = última asistencia REAL (`reservas.asistio`), la misma
# fuente que el panel de Fidelización y la campaña de inactividad (ver
# `services/asistencia_real.py`, bug "En riesgo = 251").
from app.services.asistencia_real import ultima_asistencia_por_alumno
# El "hoy" de Chile y el fin del día se reusan de `utils/santiago.py` para no crear un
# segundo criterio de fechas en el proyecto.
from app.utils.santiago import fin_del_dia_chile, hoy_santiago

logger = logging.getLogger(__name__)

router = APIRouter()

# Un solo trabajo de envío de activación a la vez por proceso: si el admin
# repite el clic mientras corre una tanda, el segundo disparo NO agenda otro
# trabajo (cada corrida recalcula pendientes por su cuenta y el mismo alumno
# recibiría el correo dos veces). Ver `enviar_activaciones_en_tandas` /
# `enviar_activacion_masiva`.
_lock_corrida = threading.Lock()

# Embudo, de la etapa MENOS avanzada a la MÁS avanzada: es el orden en que se
# publica `resumen.por_etapa`, que siempre trae las CINCO claves (aunque estén en 0)
# para que el panel pueda dibujar el embudo completo sin defaults propios.
ETAPAS = (
    "sin_invitar",
    "correo_enviado",
    "password_cambiada",
    "registro_completo",
    "plan_comprado",
)

# "Activado hoy": el hito de la etapa alcanzada cayó en las últimas 24 h.
VENTANA_ACTIVACION = timedelta(hours=24)

# Vigencia del link de activación del envío masivo. No es un reset de contraseña
# (1 h): el candidato lee el correo cuando puede, así que una semana es el plazo
# razonable. Si vence sin usarse, la próxima corrida del envío le genera otro.
VIGENCIA_TOKEN_MIGRACION = timedelta(days=7)

# 404 genérico del link de activación. Es el MISMO texto que usa `validar-token`
# (arriba): ni la pantalla ni el alumno pueden deducir si el token no existía, ya se
# había usado o había vencido.
DETALLE_TOKEN_INVALIDO = "El link de activación es inválido o expiró."  # nosec B105 - mensaje de error del link, no una credencial


def _etapa(alumno, plan_nombre):
    """Etapa del embudo, por prioridad de la MÁS avanzada a la MENOS avanzada."""
    if plan_nombre is not None:
        return "plan_comprado"
    if alumno.acepta_tyc_en is not None and alumno.acepta_salud_en is not None:
        return "registro_completo"
    if (alumno.cambiar_password_al_login is False
            and alumno.correo_migracion_enviado_en is not None):
        return "password_cambiada"
    if alumno.correo_migracion_enviado_en is not None:
        return "correo_enviado"
    return "sin_invitar"


def _como_utc(valor):
    """Instante tz-aware. Las columnas son `timestamptz`; sin zona se asume UTC."""
    if valor is None:
        return None
    if valor.tzinfo is None:
        return valor.replace(tzinfo=timezone.utc)
    return valor


def _hito(alumno, etapa, fecha_plan):
    """Instante del hito que define la etapa (None = la etapa no tiene hito)."""
    if etapa == "plan_comprado":
        return _como_utc(fecha_plan)
    if etapa == "registro_completo":
        instantes = [i for i in (_como_utc(alumno.acepta_tyc_en),
                                 _como_utc(alumno.acepta_salud_en)) if i is not None]
        return max(instantes) if instantes else None
    if etapa in ("password_cambiada", "correo_enviado"):
        # Sin columna del cambio de contraseña: se usa el envío del correo, el
        # único instante de este tramo que está en la fila.
        return _como_utc(alumno.correo_migracion_enviado_en)
    return None  # sin_invitar: ningún hito alcanzado todavía


def _candidatos(db: Session, tenant_id: int, grupo: str) -> list:
    """Padrón del box para UN panel ('activacion' | 'recuperacion').

    Es la fuente de la lista: los alumnos reales de BoxMagic existen acá aunque todavía
    no tengan cuenta en el SaaS. Ordenados por nombre (lo que ve el admin).
    """
    return (
        db.query(CandidatoBoxmagic)
        .filter(
            CandidatoBoxmagic.tenant_id == tenant_id,
            CandidatoBoxmagic.grupo == grupo,
        )
        .order_by(CandidatoBoxmagic.nombre.asc(), CandidatoBoxmagic.id.asc())
        .all()
    )


def _candidatos_activos(db: Session, tenant_id: int, ids=None) -> list:
    """Padrón que el envío masivo TIENE que invitar: grupo activación + estado Activo.

    `Nuevo`, `Prueba` y `Congelado` quedan fuera a propósito: esta corrida es sólo
    para los Activos de BoxMagic (los otros bloques son otra sesión). El filtro por
    `estado_boxmagic` es el que manda, no la etapa del embudo: un Activo que ya se
    registró igual entra acá y el guard de token vigente evita duplicarle el correo.

    `ids` acota a esos candidatos (los marcados a mano en el panel). Los filtros de
    tenant, grupo y estado se aplican SIEMPRE, encima del de ids: un id de otro box
    o de un candidato que no está Activo NO entra.
    """
    consulta = db.query(CandidatoBoxmagic).filter(
        CandidatoBoxmagic.tenant_id == tenant_id,
        CandidatoBoxmagic.grupo == GRUPO_ACTIVACION,
        CandidatoBoxmagic.estado_boxmagic == ESTADO_BOXMAGIC_ACTIVO,
    )
    if ids is not None:
        consulta = consulta.filter(CandidatoBoxmagic.id.in_(ids))
    return (
        consulta
        .order_by(CandidatoBoxmagic.nombre.asc(), CandidatoBoxmagic.id.asc())
        .all()
    )


def _ids_con_token_vigente(db: Session, ahora: datetime) -> set:
    """IDs de candidatos que YA tienen un token sin usar y sin vencer.

    Es el guard de idempotencia del envío masivo: si el admin aprieta el botón dos
    veces, el candidato que ya tiene un link vigente no recibe un segundo correo.
    Un token VENCIDO no cuenta (la próxima corrida le genera uno nuevo), y uno
    marcado como usado tampoco.
    """
    filas = (
        db.query(TokenMigracionBoxmagic.candidato_id)
        .filter(
            TokenMigracionBoxmagic.used_at.is_(None),
            TokenMigracionBoxmagic.expires_at > ahora,
        )
        .all()
    )
    return {fila[0] for fila in filas}


def _ids_activados(db: Session, tenant_id: int, candidatos) -> set:
    """IDs de candidatos que YA tienen cuenta real (activaron su cuenta).

    Cruce por correo contra `usuarios` (mismo criterio que el panel): si existe un
    `Usuario` del box con ese correo, la persona ya entró al sistema y NUNCA se le
    reenvía el correo de activación.
    """
    correos = [c.correo for c in candidatos if normalizar_correo(c.correo)]
    if not correos:
        return set()
    usuarios = _usuarios_por_correo(db, tenant_id, correos)
    return {c.id for c in candidatos if usuarios.get(c.correo) is not None}


def _marcar_migracion_completada(db: Session, tenant_id: int, cuando: datetime):
    """Guarda la PRIMERA corrida exitosa del envío masivo del box.

    La fecha vive en `configuracion_negocio.migracion_completada_en` (una fila por
    tenant) porque el hito es del BOX, no de un candidato: es la fecha que después
    usa BI/ML para contar los 6 meses de stand-by. Si ya tiene fecha NO se pisa:
    volver a correr el envío no reinicia el contador.
    """
    config = (
        db.query(ConfiguracionNegocio)
        .filter(ConfiguracionNegocio.tenant_id == tenant_id)
        .first()
    )
    if config is None:
        # Un box que nunca guardó datos bancarios no tiene fila: se crea vacía,
        # igual que hace el resto de la configuración.
        config = ConfiguracionNegocio(tenant_id=tenant_id)
        db.add(config)
    if config.migracion_completada_en is None:
        config.migracion_completada_en = cuando
        db.commit()
    return config



def _usuarios_por_correo(db: Session, tenant_id: int, correos: list) -> dict:
    """{correo_normalizado: Usuario} de las cuentas REALES del box.

    El cruce con el padrón es por correo porque `candidatos_boxmagic` no tiene FK a
    `usuarios` (la mayoría de los candidatos todavía no tiene cuenta). Se normalizan los
    DOS lados: `lower(trim(correo))` en SQL (el SaaS guarda el correo como lo escribió
    cada alumno) contra el correo ya normalizado del padrón. UNA consulta para todo el
    listado, no una por fila.
    """
    if not correos:
        return {}
    filas = (
        db.query(Usuario)
        .filter(
            Usuario.tenant_id == tenant_id,
            Usuario.rol == RolUsuario.alumno,
            func.lower(func.trim(Usuario.correo)).in_(correos),
        )
        .order_by(Usuario.id.asc())
        .all()
    )
    mapa: dict = {}
    for usuario in filas:
        # `setdefault`: si hubiera dos cuentas con el mismo correo, gana la más vieja
        # (id asc) en vez de que el resultado dependa del orden que devuelva Postgres.
        mapa.setdefault(normalizar_correo(usuario.correo), usuario)
    return mapa


@router.get("/activacion")
def get_activacion(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Estado de activación de CADA candidato del padrón + resumen del embudo.

    Sólo lectura: no escribe nada ni envía correos (el envío es Fase 2). Sirve para el
    panel que muestra a los ~712 alumnos reales de BoxMagic qué falta hacer con cada uno,
    ANTES de crear sus cuentas: mientras no exista el `Usuario`, el candidato aparece en
    `sin_invitar`.
    """
    tenant_id = current_user["tenant_id"]

    candidatos = _candidatos(db, tenant_id, GRUPO_ACTIVACION)
    # LEFT JOIN por correo contra las cuentas reales (una sola consulta para todo el
    # padrón): el candidato SIN cuenta simplemente no aparece en el mapa.
    usuarios = _usuarios_por_correo(
        db, tenant_id, [candidato.correo for candidato in candidatos])

    # UNA sola consulta de planes para todo el listado (no una por alumno: son
    # cientos de filas). Ordenada de la suscripción MÁS RECIENTE a la más vieja, así
    # la primera fila de cada alumno es el plan que se muestra y la fecha del hito.
    planes: dict = {}
    ids = [usuario.id for usuario in usuarios.values()]
    if ids:
        filas = (
            db.query(Suscripcion, Plan)
            .join(Plan, Plan.id == Suscripcion.plan_id)
            .filter(
                Suscripcion.tenant_id == tenant_id,
                Suscripcion.usuario_id.in_(ids),
            )
            .order_by(Suscripcion.fecha_inicio.desc(), Suscripcion.id.desc())
            .all()
        )
        for suscripcion, plan in filas:
            # `setdefault`: gana la primera = la más reciente.
            planes.setdefault(suscripcion.usuario_id,
                              (plan.nombre, suscripcion.fecha_inicio))

    desde_ventana = datetime.now(timezone.utc) - VENTANA_ACTIVACION

    listado = []
    por_etapa = {etapa: 0 for etapa in ETAPAS}
    total_activados_hoy = 0

    for candidato in candidatos:
        alumno = usuarios.get(candidato.correo)
        if alumno is None:
            # Sin cuenta real: si ya se le mandó el correo de activación, la etapa es
            # `correo_enviado`; si no, `sin_invitar`. El `hito` queda en None a
            # propósito: un correo recién enviado NO cuenta como "activado hoy"
            # (la cuenta todavía no se creó). `getattr` tolera fakes de tests viejos
            # sin la columna.
            if _como_utc(getattr(candidato, "correo_migracion_enviado_en", None)) is not None:
                etapa = "correo_enviado"
            else:
                etapa = "sin_invitar"
            plan_nombre, hito = None, None
        else:
            plan_nombre, fecha_plan = planes.get(alumno.id, (None, None))
            etapa = _etapa(alumno, plan_nombre)
            hito = _hito(alumno, etapa, fecha_plan)
        # Sin hito (sin_invitar) no puede estar "activado hoy": no pasó nada.
        activado_hoy = hito is not None and hito >= desde_ventana

        por_etapa[etapa] += 1
        if activado_hoy:
            total_activados_hoy += 1

        listado.append({
            # Id de la cuenta REAL (None mientras no exista) y del padrón: la fila del
            # panel se identifica por `candidato_id`, y las acciones usan `id`.
            "id": alumno.id if alumno is not None else None,
            "candidato_id": candidato.id,
            "nombre": candidato.nombre,
            "correo": candidato.correo,
            "estado_boxmagic": candidato.estado_boxmagic,
            # Origen de la fila: 'boxmagic' (Excel) | 'manual' (cargado a mano).
            # `getattr` para no romper fakes de tests viejos sin la columna.
            "origen": getattr(candidato, "origen", ORIGEN_BOXMAGIC),
            "etapa": etapa,
            "plan_comprado": plan_nombre,
            "activado_hoy": activado_hoy,
            # Para las CASILLAS del envío de activación (elegir a quién mandar):
            #   * `correo_ya_enviado`: ya se le mandó el correo al menos una vez.
            #   * `cuenta_activada`: ya tiene cuenta real (nunca se le reenvía).
            "correo_ya_enviado":
                _como_utc(candidato.correo_migracion_enviado_en) is not None,
            "cuenta_activada": alumno is not None,
        })

    return {
        "alumnos": listado,
        "resumen": {
            "total": len(listado),
            "por_etapa": por_etapa,
            "activados_hoy": total_activados_hoy,
        },
    }


class CandidatoManualIn(BaseModel):
    """Alta MANUAL de un alumno en el padrón (botón "+ Agregar alumno").

    Sólo `nombre` + `correo`: la etapa la deriva el panel (sin cuenta real el
    candidato cae en `sin_invitar`) y el origen lo fija el endpoint (`manual`).
    """

    nombre: str = Field(..., min_length=1, max_length=150)
    correo: EmailStr = Field(
        ..., max_length=150,
        description="Correo real del alumno (se guarda normalizado)")

    model_config = ConfigDict(extra="forbid")

    @field_validator("nombre")
    @classmethod
    def _nombre_no_vacio(cls, valor):
        limpio = " ".join(str(valor or "").split())
        if not limpio:
            raise ValueError("El nombre no puede estar vacío")
        return limpio

    @field_validator("correo")
    @classmethod
    def _correo_normalizado(cls, valor):
        return normalizar_correo(str(valor))


@router.post("/activacion", status_code=status.HTTP_201_CREATED)
def crear_candidato_manual(
    body: CandidatoManualIn,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Agrega a mano UN alumno al padrón del panel de Activación.

    Reglas (las mismas que el resto del padrón, sin inventar etapas nuevas):

      * entra con `origen='manual'` para distinguirlo del Excel de BoxMagic;
      * `grupo='activacion'` y estado `Activo`, así lo toma el MISMO flujo de
        tandas del envío masivo. Acá NO se manda ningún correo;
      * sin cuenta real, el panel lo muestra en la etapa `sin_invitar`;
      * si el correo ya está en el padrón (comparando sin mayúsculas ni
        espacios) -> 409 con mensaje claro, no se duplica;
      * si el correo ya es de una cuenta de usuario de la app -> 409 y NO se
        crea la fila.
    """
    tenant_id = current_user["tenant_id"]
    correo = normalizar_correo(str(body.correo))

    repetido = (
        db.query(CandidatoBoxmagic)
        .filter(
            CandidatoBoxmagic.tenant_id == tenant_id,
            func.lower(func.trim(CandidatoBoxmagic.correo)) == correo,
        )
        .first()
    )
    if repetido is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=("Ese correo ya está en el padrón de migración "
                    f"({repetido.nombre})."),
        )

    cuenta = (
        db.query(Usuario)
        .filter(
            Usuario.tenant_id == tenant_id,
            func.lower(func.trim(Usuario.correo)) == correo,
        )
        .first()
    )
    if cuenta is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=("Ese correo ya es de una cuenta de usuario de la app: "
                    "no se agregó al padrón."),
        )

    candidato = CandidatoBoxmagic(
        tenant_id=tenant_id,
        nombre=body.nombre,
        correo=correo,
        estado_boxmagic=ESTADO_BOXMAGIC_ACTIVO,
        grupo=GRUPO_ACTIVACION,
        origen=ORIGEN_MANUAL,
    )
    db.add(candidato)
    try:
        db.commit()
    except IntegrityError:
        # Carrera con el importador u otra alta: el UNIQUE (tenant_id, correo)
        # manda. Mismo mensaje que la pre-consulta.
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ese correo ya está en el padrón de migración.",
        )
    db.refresh(candidato)

    return {
        "candidato_id": candidato.id,
        "nombre": candidato.nombre,
        "correo": candidato.correo,
        "origen": ORIGEN_MANUAL,
        "estado_boxmagic": candidato.estado_boxmagic,
        "etapa": "sin_invitar",
    }



# ═══════════════════════════════════════════════════════════════════════════════
#  ENVÍO MASIVO DEL CORREO DE ACTIVACIÓN (sólo estado 'Activo')
#
#  Sale en SEGUNDO PLANO (`BackgroundTasks`) y en TANDAS: el padrón real tiene
#  cientos de candidatos (129 en el box de Maipú) y mandarlos en una sola ráfaga
#  de 0,4 s choca con el límite de Gmail (los 16 `Connection unexpectedly
#  closed` del 26/09) además de dejar la petición HTTP colgada varios minutos.
#  Cada tanda manda `TAMANO_TANDA_ACTIVACION` correos (con `espaciar_envio()`
#  entre uno y otro) y entre tanda y tanda se descansa `PAUSA_ENTRE_TANDAS_S`.
#
#  Cada candidato recibe un link ÚNICO (`/migracion/activar?token=...`) y en la
#  base sólo queda su hash sha256.
#
#  REANUDABLE: cada envío exitoso deja `correo_migracion_enviado_en` (la marca de
#  envío por alumno) y su token vigente. Si el proceso se corta a mitad de
#  camino, la próxima corrida SALTA a los que ya recibieron y sigue con los que
#  faltan; una marca o un token vencidos (> `VIGENCIA_TOKEN_MIGRACION`) vuelven a
#  habilitar el reenvío, igual que antes.
#
#  Los correos de RECUPERACIÓN no pasan por acá: son otro panel y salen de a uno.
# ═══════════════════════════════════════════════════════════════════════════════


def _nueva_sesion():
    """Sesión propia del trabajo en segundo plano (la del request ya se cerró)."""
    from app.db.database import SessionLocal
    return SessionLocal()


def _esperar_entre_tandas() -> None:
    """Descanso entre tandas (`time.sleep` en un hilo del threadpool).

    Va en su propia función para que los tests no duerman 3 minutos y para poder
    contar cuántas pausas hizo una corrida.
    """
    time.sleep(email_service.PAUSA_ENTRE_TANDAS_S)


def _pendientes_de_envio(candidatos, con_token_vigente, ahora,
                         reenviar: bool = False, activados=None):
    """Separa (a enviar, omitidos, reenvíos) con los guards de idempotencia.

    Con `reenviar=False` (el contrato de siempre) se OMITE un candidato si:
      * ya tiene un token sin usar y vigente, o
      * recibió el correo hace menos de `VIGENCIA_TOKEN_MIGRACION`, o
      * no tiene correo en el padrón.

    Con `reenviar=True` (reenviar a quien lo perdió) esos dos primeros guards NO
    omiten: el candidato entra como REENVÍO y, antes de mandarle, sus tokens sin
    usar se anulan (ver `enviar_activaciones_en_tandas`), así nunca hay dos links
    vigentes a la vez. Siguen omitiéndose los que no tienen correo y los que YA
    activaron su cuenta (`activados`): a esos NUNCA se les reenvía.

    Devuelve `(pendientes, omitidos, reenvios)`.
    """
    pendientes = []
    omitidos = 0
    reenvios = 0
    activados = activados or set()
    for candidato in candidatos:
        vigente = candidato.id in con_token_vigente
        enviado_en = _como_utc(candidato.correo_migracion_enviado_en)
        reciente = (enviado_en is not None
                    and (ahora - enviado_en) < VIGENCIA_TOKEN_MIGRACION)

        if reenviar:
            if not normalizar_correo(candidato.correo):
                omitidos += 1
                continue
            if candidato.id in activados:
                omitidos += 1
                continue
            if vigente or reciente:
                reenvios += 1
            pendientes.append(candidato)
            continue

        # reenviar=False: contrato de siempre, en el mismo orden de guards.
        if vigente:
            omitidos += 1
            continue
        if reciente:
            omitidos += 1
            continue
        if not normalizar_correo(candidato.correo):
            omitidos += 1
            continue
        pendientes.append(candidato)
    return pendientes, omitidos, reenvios


def _anular_tokens_sin_usar(db: Session, candidato_id: int, ahora: datetime) -> None:
    """Marca como usados los tokens VIGENTES del candidato (reenvío limpio).

    Se llama ANTES de generar el token nuevo de un reenvío: así el link anterior
    deja de funcionar en el momento y nunca hay dos links vigentes a la vez.
    """
    db.query(TokenMigracionBoxmagic).filter(
        TokenMigracionBoxmagic.candidato_id == candidato_id,
        TokenMigracionBoxmagic.used_at.is_(None),
    ).update({TokenMigracionBoxmagic.used_at: ahora},
             synchronize_session=False)


def _enviar_activacion_a_candidato(db: Session, candidato, tenant_id: int) -> str:
    """Un candidato: token de un solo uso + correo. Devuelve el resultado.

    "enviado" | "fallido" | "omitido". Si el envío falla, el token recién creado
    se invalida (`used_at`) para que la próxima corrida lo reintente en vez de
    saltearlo por "token vigente"; si el INSERT del token choca (colisión de
    hash, prácticamente imposible) se omite sin mandar correo.
    """
    # Se leen ANTES del primer commit: `expire_on_commit` invalida los atributos
    # del ORM y leerlos después dispararía un SELECT por candidato.
    candidato_id = candidato.id
    nombre = candidato.nombre
    correo = normalizar_correo(candidato.correo)
    token = secrets.token_urlsafe(32)
    fila_token = TokenMigracionBoxmagic(
        candidato_id=candidato_id,
        token_hash=hashlib.sha256(token.encode("utf-8")).hexdigest(),
        expires_at=datetime.now(timezone.utc) + VIGENCIA_TOKEN_MIGRACION,
    )
    db.add(fila_token)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return "omitido"

    link = url_frontend(f"/migracion/activar?token={token}")
    try:
        ok = email_service.enviar_email_migracion_boxmagic(
            {"id": None, "nombre": nombre, "correo": correo,
             "tenant_id": tenant_id},
            link)
    except Exception as e:  # noqa: BLE001 — una fila no puede cortar la tanda
        logger.warning(
            f"[migracion_activacion] no se pudo enviar el correo al candidato "
            f"{candidato_id}: {e}")
        ok = False

    if ok:
        candidato.correo_migracion_enviado_en = datetime.now(timezone.utc)
        db.commit()
        return "enviado"

    # El link no llegó a nadie: se invalida el token para que la próxima corrida
    # reintente en vez de saltear al candidato por un token vigente.
    fila_token.used_at = datetime.now(timezone.utc)
    db.commit()
    return "fallido"


def enviar_activaciones_en_tandas(tenant_id: int, candidato_ids=None,
                                  reenviar: bool = False) -> dict:
    """Trabajo en segundo plano: manda las activaciones en tandas. No propaga.

    Recorre los 'Activo' del padrón que todavía no recibieron el correo (ver
    `_pendientes_de_envio`) de a `TAMANO_TANDA_ACTIVACION` correos y descansa
    `PAUSA_ENTRE_TANDAS_S` entre tanda y tanda. Commit por candidato: si el
    proceso se corta, lo ya enviado queda marcado y lo pendiente se retoma en la
    próxima corrida (nadie recibe el correo dos veces).

    Devuelve el resumen de la corrida (lo usan los tests y el log).
    """
    resumen = {"enviados": 0, "fallidos": 0, "omitidos": 0, "tandas": 0,
               "total": 0, "reenvios": 0}
    if not _lock_corrida.acquire(blocking=False):
        # Ya hay una corrida en curso (doble clic, u otro worker del mismo
        # proceso): esta no calcula pendientes ni manda nada.
        logger.warning(
            f"[migracion_activacion] ya hay un envío de activación en curso, "
            f"se omite · tenant {tenant_id}")
        return resumen
    db = None
    try:
        db = _nueva_sesion()
        ahora = datetime.now(timezone.utc)
        candidatos = _candidatos_activos(db, tenant_id, ids=candidato_ids)
        activados = _ids_activados(db, tenant_id, candidatos) if reenviar else set()
        pendientes, omitidos, reenvios = _pendientes_de_envio(
            candidatos, _ids_con_token_vigente(db, ahora), ahora,
            reenviar=reenviar, activados=activados)
        resumen["total"] = len(candidatos)
        resumen["omitidos"] = omitidos
        resumen["reenvios"] = reenvios

        tamano = email_service.TAMANO_TANDA_ACTIVACION
        for inicio in range(0, len(pendientes), tamano):
            if resumen["tandas"]:
                _esperar_entre_tandas()
            resumen["tandas"] += 1
            for candidato in pendientes[inicio:inicio + tamano]:
                if reenviar:
                    # Reenvío: se anulan los tokens sin usar ANTES de generar el
                    # nuevo, así nunca quedan dos links vigentes a la vez.
                    _anular_tokens_sin_usar(db, candidato.id,
                                            datetime.now(timezone.utc))
                resultado = _enviar_activacion_a_candidato(
                    db, candidato, tenant_id)
                if resultado == "enviado":
                    resumen["enviados"] += 1
                elif resultado == "fallido":
                    resumen["fallidos"] += 1
                else:
                    resumen["omitidos"] += 1
                # Ráfaga: espacia el próximo correo (en `noop` no duerme).
                email_service.espaciar_envio()
            logger.info(
                f"[migracion_activacion] tanda {resumen['tandas']} lista · "
                f"tenant {tenant_id}: {resumen['enviados']} enviados, "
                f"{resumen['fallidos']} fallidos")

        if resumen["enviados"] > 0:
            _marcar_migracion_completada(db, tenant_id, ahora)
        logger.info(
            f"[migracion_activacion] envío terminado · tenant {tenant_id}: "
            f"{resumen['total']} en el padrón, {resumen['enviados']} enviados, "
            f"{resumen['fallidos']} fallidos, {resumen['omitidos']} omitidos, "
            f"{resumen['tandas']} tanda(s)")
        return resumen
    except Exception as e:  # noqa: BLE001 — el background no puede tumbar nada
        if db is not None:
            db.rollback()
        logger.error(
            f"[migracion_activacion] el envío en tandas se cortó · "
            f"tenant {tenant_id}: {e}", exc_info=True)
        return resumen
    finally:
        if db is not None:
            db.close()
        # El lock se libera SIEMPRE (éxito, error o retorno temprano del
        # cuerpo): si quedara tomado, ningún envío volvería a correr.
        _lock_corrida.release()


class EnviarActivacionIn(BaseModel):
    """Body OPCIONAL del envío de activación.

    - `candidato_ids`: se invita SÓLO a esos candidatos (1 a 1000). Omitido / sin
      body = todos los Activos pendientes (comportamiento de siempre). Lista vacía
      es 422 (no se puede "invitar a ninguno").
    - `reenviar`: reenvía a quienes YA recibieron el correo, anulando el link viejo
      (nunca quedan dos links vigentes). A los que ya activaron su cuenta NO se les
      reenvía aunque venga en `true`.
    """

    candidato_ids: list[int] | None = Field(
        default=None, min_length=1, max_length=1000,
        description="Ids del padrón a invitar (1..1000). Omitido = todos los Activos.")
    reenviar: bool = Field(
        default=False,
        description="Reenvía a quienes ya recibieron el correo (anula el link anterior).")

    model_config = ConfigDict(extra="forbid")


@router.post("/activacion/enviar")
def enviar_activacion_masiva(
    background_tasks: BackgroundTasks,
    payload: EnviarActivacionIn | None = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """PROGRAMA el envío del correo de activación a los candidatos 'Activo'.

    Responde al toque: el envío corre en segundo plano en tandas (ver
    `enviar_activaciones_en_tandas`). Devuelve cuántos correos se van a mandar,
    cuántos se omiten y en cuántas tandas, para que el panel lo muestre.

    `omitidos` son los que no tienen correo en el padrón, los que ya tienen un
    token sin usar y vigente y los que recibieron el correo hace menos de
    `VIGENCIA_TOKEN_MIGRACION` (reanudación de una corrida cortada). El hito
    `configuracion_negocio.migracion_completada_en` lo guarda el trabajo en
    segundo plano cuando hay envíos REALES, no esta respuesta.
    """
    tenant_id = current_user["tenant_id"]
    candidato_ids = payload.candidato_ids if payload is not None else None
    reenviar = bool(payload.reenviar) if payload is not None else False
    ahora = datetime.now(timezone.utc)
    candidatos = _candidatos_activos(db, tenant_id, ids=candidato_ids)
    activados = _ids_activados(db, tenant_id, candidatos) if reenviar else set()
    con_token_vigente = _ids_con_token_vigente(db, ahora)
    pendientes, omitidos, reenvios = _pendientes_de_envio(
        candidatos, con_token_vigente, ahora,
        reenviar=reenviar, activados=activados)
    tamano = email_service.TAMANO_TANDA_ACTIVACION

    # Doble clic / segundo disparo mientras corre una tanda: NO se agenda otro
    # trabajo. Cada corrida recalcula pendientes por su cuenta, así que dos
    # trabajos a la vez le mandarían el mismo correo dos veces al alumno.
    en_curso = bool(pendientes) and _lock_corrida.locked()
    if en_curso:
        tandas = 0
    else:
        tandas = -(-len(pendientes) // tamano)
        if pendientes:
            background_tasks.add_task(
                enviar_activaciones_en_tandas, tenant_id, candidato_ids, reenviar)

    pausas = max(tandas - 1, 0) * email_service.PAUSA_ENTRE_TANDAS_S
    if en_curso:
        mensaje = ("Ya hay un envío de activación en curso. Espera a que "
                   "termine antes de volver a pedirlo.")
    elif pendientes:
        mensaje = (
            f"Envío programado: {len(pendientes)} correos en {tandas} tanda(s) "
            f"de {tamano} con {email_service.PAUSA_ENTRE_TANDAS_S // 60} min de "
            f"pausa entre tandas (aproximadamente {int(round(pausas / 60))} "
            "min). Refresca el padrón para ver el avance.")
    else:
        mensaje = ("No hay correos por enviar: todos los Activos ya recibieron "
                   "el suyo (o no tienen correo en el padrón).")

    return {
        "programado": bool(pendientes) and not en_curso,
        # Cuántos se programan y cuántos son REENVÍOS (ya habían recibido el correo).
        "programados": 0 if en_curso else len(pendientes),
        "reenvios": 0 if en_curso else reenvios,
        # `enviados`/`fallidos` quedan en 0 porque el envío ya NO ocurre dentro
        # de esta petición: el avance real se ve en el padrón (etapa
        # `correo_enviado`) y en el log del servidor.
        "enviados": 0,
        "fallidos": 0,
        "omitidos": omitidos,
        "total": len(candidatos),
        "pendientes": 0 if en_curso else len(pendientes),
        "tandas": tandas,
        "segundos_estimados": pausas,
        "mensaje": mensaje,
    }


@router.get("/activacion/validar-token")
def validar_token_activacion(
    token: str = Query(..., min_length=1, max_length=200,
                       description="Token del link de activación"),
    db: Session = Depends(get_db),
):
    """Valida el token del link y devuelve el nombre/correo del candidato.

    Endpoint PÚBLICO (lo llama la pantalla `/migracion/activar` antes de pedir los
    datos del alta). No consume el token: eso lo hace el endpoint de activación.
    Cualquier token inexistente, ya usado o vencido responde el MISMO 404 genérico
    —no se revela si el token existió—, igual que el reset de contraseña.
    """
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    fila = (
        db.query(TokenMigracionBoxmagic)
        .filter(TokenMigracionBoxmagic.token_hash == token_hash)
        .first()
    )
    ahora = datetime.now(timezone.utc)
    if (fila is None
            or fila.used_at is not None
            or _como_utc(fila.expires_at) <= ahora):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El link de activación es inválido o expiró.",
        )

    candidato = (
        db.query(CandidatoBoxmagic)
        .filter(CandidatoBoxmagic.id == fila.candidato_id)
        .first()
    )
    if candidato is None:
        # Token huérfano: mismo error genérico, sin filtrar qué pasó.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El link de activación es inválido o expiró.",
        )

    return {"nombre": candidato.nombre, "correo": candidato.correo}


# ═══════════════════════════════════════════════════════════════════════════════
#  ACTIVACIÓN DE LA CUENTA (Fase 2: la pantalla pública `/migracion/activar`)
#
#  El alumno llega desde el correo con `?token=...`; la pantalla valida el link con
#  `GET /activacion/validar-token` (arriba) y recién al enviar el formulario llama a
#  este POST. Es el ÚNICO endpoint de este router que ESCRIBE datos del alumno: crea
#  el `Usuario` real del padrón en la MISMA transacción en que consume el token.
#
#  TOKEN: mismo hash sha256, misma vigencia y mismo uso único que el reset de
#  contraseña. Cualquier token inexistente/vencido/usado responde el MISMO 404
#  genérico (no se revela cuál condición falló).
#
#  ESTADO DEL PADRÓN: al completarse, `candidatos_boxmagic.estado_boxmagic` pasa a
#  'Completado'. Ese valor no viene del Excel (ver `ESTADO_BOXMAGIC_COMPLETADO`) y
#  tiene dos efectos buscados: el panel deja de contarlo entre los 'Activo' y el envío
#  masivo —que filtra `estado_boxmagic == 'Activo'`— no le manda un SEGUNDO correo
#  ahora que ya tiene cuenta (el guard de token vigente sólo cubre mientras el token
#  está sin usar). La etapa del embudo NO depende de esa columna: se deduce de la
#  cuenta real (`acepta_tyc_en`/`acepta_salud_en`), así que queda en
#  'registro_completo' sola.
#
#  ROL Y DATOS: nace `alumno`, activo y SIN contraseña temporal (la elige el alumno
#  acá, así que `cambiar_password_al_login` queda en False). `rut`, `fecha_nacimiento`,
#  `estatura` y `peso` son OPCIONALES: el padrón no copia los datos sensibles del
#  Excel y el alumno los completa por su cuenta (migración 091: `usuarios.rut` deja de
#  ser NOT NULL para que el campo vacío sea el dato real, no un RUT inventado).
# ═══════════════════════════════════════════════════════════════════════════════


class CompletarActivacion(BaseModel):
    """Body del alta desde el link de activación (`POST /activacion/completar`).

    Las validaciones que pueden responder con el mensaje "pegado" al campo viven acá
    (Pydantic -> 422): contraseña corta, contraseñas distintas y consentimientos sin
    marcar. El 404 del token y el 409 del correo duplicado se resuelven en el endpoint
    porque necesitan la base de datos.
    """

    token: str = Field(..., min_length=1, max_length=200,
                       description="Token del link de activación")
    # 72 bytes es el límite real de bcrypt: más allá se truncaría en silencio.
    password: str = Field(..., min_length=8, max_length=72)
    password_confirm: str = Field(..., min_length=8, max_length=72)
    rut: Optional[str] = Field(
        None, max_length=12,
        description="RUT chileno en formato libre (opcional)")
    fecha_nacimiento: Optional[date] = None
    estatura: Optional[float] = Field(
        None, gt=0, le=300, description="Estatura en cm (opcional)")
    peso: Optional[float] = Field(
        None, gt=0, le=400, description="Peso en kg (opcional)")
    acepta_tyc: bool
    acepta_salud: bool

    @field_validator("rut")
    @classmethod
    def _rut_normalizado(cls, valor):
        """Mismo trato que el alta pública: recortado y en MAYÚSCULAS; vacío = None."""
        limpio = str(valor or "").strip().upper()
        return limpio or None

    @field_validator("fecha_nacimiento")
    @classmethod
    def _fecha_no_futura(cls, valor):
        if valor is not None and valor > hoy_santiago():
            raise ValueError("La fecha de nacimiento no puede ser futura")
        return valor

    @model_validator(mode="after")
    def _consentimientos_y_passwords(self):
        """Reglas que cruzan campos: se validan juntas para dar UN mensaje claro."""
        if self.password != self.password_confirm:
            raise ValueError("Las contraseñas no coinciden.")
        if not self.acepta_tyc:
            raise ValueError("Debes aceptar los Términos y Condiciones.")
        if not self.acepta_salud:
            raise ValueError("Debes aceptar la declaración de salud.")
        return self



@router.post("/activacion/completar")
def completar_activacion(
    datos: CompletarActivacion,
    db: Session = Depends(get_db),
):
    """Crea la cuenta real del alumno y consume el token (endpoint PÚBLICO).

    Todo ocurre en UNA transacción: usuario + `tokens_migracion_boxmagic.used_at` +
    `candidatos_boxmagic.estado_boxmagic`. Si algo falla después del `flush`, el
    `rollback()` deja el padrón y el token exactamente como estaban, así que el link
    sigue sirviendo para reintentar.
    """
    ahora = datetime.now(timezone.utc)
    token_hash = hashlib.sha256(datos.token.encode("utf-8")).hexdigest()
    fila = (
        db.query(TokenMigracionBoxmagic)
        .filter(TokenMigracionBoxmagic.token_hash == token_hash)
        .first()
    )
    # Inexistente, vencido o ya usado: el MISMO 404 que `validar-token` (no se revela
    # cuál de las tres condiciones falló).
    if (fila is None
            or fila.used_at is not None
            or _como_utc(fila.expires_at) <= ahora):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=DETALLE_TOKEN_INVALIDO,
        )

    candidato = (
        db.query(CandidatoBoxmagic)
        .filter(CandidatoBoxmagic.id == fila.candidato_id)
        .first()
    )
    # Token huérfano (padrón borrado) o candidato sin correo: no hay a quién crearle
    # la cuenta. Mismo error genérico, sin filtrar qué pasó.
    correo = normalizar_correo(candidato.correo) if candidato is not None else ""
    if not correo:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=DETALLE_TOKEN_INVALIDO,
        )

    # El correo es la identidad del padrón: si ya tiene cuenta en ESTE box, el link es
    # un duplicado (el alumno se registró por otra vía) y NO se crea una segunda.
    ya_existe = (
        db.query(Usuario)
        .filter(
            Usuario.tenant_id == candidato.tenant_id,
            func.lower(func.trim(Usuario.correo)) == correo,
        )
        .first()
    )
    if ya_existe is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ya existe una cuenta con este correo.",
        )

    usuario = Usuario(
        tenant_id=candidato.tenant_id,
        rut=datos.rut,
        nombre=candidato.nombre.strip(),
        correo=correo,
        password_hash=get_password_hash(datos.password),
        rol=RolUsuario.alumno,
        activo=True,
        estado="activo",
        # Alumno que viene del padrón de BoxMagic: su origen de adquisición es la
        # MIGRACIÓN (no es un alumno "nuevo" para los KPIs). Si no se manda, se
        # deja 'migracion' explícito para no depender del backfill.
        origen_adquisicion="migracion",
        # El alumno ya eligió su contraseña: no hay temporal que cambiar al entrar.
        cambiar_password_al_login=False,
        peso_kg=datos.peso,
        estatura_cm=(round(datos.estatura)
                     if datos.estatura is not None else None),
        fecha_nacimiento=datos.fecha_nacimiento,
        acepta_tyc_en=ahora,
        acepta_tyc_version="1.0",
        acepta_salud_en=ahora,
        acepta_salud_version="1.0",
    )

    try:
        db.add(usuario)
        db.flush()
        # ── Sistema de Referidos (Fase 2): código SOLO para alumnos ──
        # Mismo patrón que el auto-registro (`alumnos.py`) y el alta del admin
        # (`usuarios.py`): se asigna en la MISMA transacción, DESPUÉS del flush (el
        # usuario ya tiene id) y ANTES de consumir el token y commitear. Su propio
        # try/except: un fallo del código NO se confunde con el manejo de
        # IntegrityError por correo/rut, que es del `flush()` de arriba. Si falla,
        # el `rollback()` deja el link SIN USAR y el candidato sin cambiar.
        try:
            asignar_codigo_referido(db, usuario)
        except Exception:
            db.rollback()
            logger.exception(
                "[migracion_activacion] alta revertida: falló la generación del "
                "código de referido (candidato=%s)", candidato.id)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="No pudimos activar tu cuenta. Contacta al box.",
            )
        # Primera activación REAL del box (link del padrón): se guarda una sola
        # vez y arranca la ventana de 6 meses del bloqueo de Inteligencia de
        # Negocio. Va en esta misma transacción: si el alta falla, no queda hito.
        marcar_primera_activacion(db, candidato.tenant_id, ahora)
        # Uso único del link y cierre del padrón: los tres cambios viajan juntos.
        fila.used_at = ahora
        candidato.estado_boxmagic = ESTADO_BOXMAGIC_COMPLETADO
        db.commit()
    except IntegrityError as e:
        db.rollback()
        detalle = str(getattr(e, "orig", e)).lower()
        if "not-null" in detalle or "null value" in detalle:
            # Esquema viejo (falta la migración 091, `usuarios.rut` nullable): NO es
            # culpa de los datos del alumno, así que no se disfraza de 409.
            logger.error(
                "[migracion_activacion] alta rechazada por un NOT NULL: "
                "¿falta `alembic upgrade head`? %s", detalle)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="No pudimos activar tu cuenta. Contacta al box.",
            ) from e
        if "correo" in detalle:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Ya existe una cuenta con este correo.",
            ) from e
        if "rut" in detalle:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Ya existe una cuenta con ese RUT en el box.",
            ) from e
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No se pudo crear la cuenta: revisa los datos.",
        ) from e
    except Exception:
        # Cualquier otro fallo deshace el alta completa: no queda usuario sin token
        # consumido ni candidato marcado 'Completado' sin cuenta.
        db.rollback()
        raise

    return {"mensaje": "Cuenta activada. Ya puedes iniciar sesión."}


# ═══════════════════════════════════════════════════════════════════════════════
#  RECUPERACIÓN DE ALUMNOS INACTIVOS (Fase 2)
#
#  CRITERIO DE "QUIÉN ESTÁ EN EL PANEL" (cambió en 2026-12, antes de la migración
#  real): la lista es el PADRÓN de BoxMagic, no la tabla `usuarios`:
#
#      candidatos_boxmagic.tenant_id = <box del token>  ∧  grupo = 'recuperacion'
#
#  y ese grupo se deriva del estado del Excel (`Inactivo` -> 'recuperacion', ver
#  `grupo_desde_estado`). Antes se filtraba por asistencia real (7+ días sin venir, el
#  criterio de `fidelizacion.py`); ya no: los candidatos todavía no tienen cuenta, así
#  que no tienen asistencias que mirar, y quien decide quién dejó de venir es BoxMagic.
#
#  Cada candidato se cruza POR CORREO con `usuarios` (LEFT JOIN, ver
#  `_usuarios_por_correo`):
#    * CON cuenta real -> se muestran sus datos de contacto/asistencia y sus ofertas
#      quedan ligadas a los DOS ids (`candidato_id` + `usuario_id`);
#    * SIN cuenta real -> `ultima_asistencia`/`dias_ausente`/`telefono` en None, pero
#      la oferta se puede configurar igual: se cuelga del `candidato_id` y el correo
#      sale con el nombre/correo del padrón (migración 080). Antes se bloqueaba con
#      404 y el 100% de los envíos fallaba, que es el bug que corrige esta versión.
# ═══════════════════════════════════════════════════════════════════════════════

# Estados del alumno en el panel, en el orden en que se publican.
ESTADOS_RECUPERACION = (
    "sin_contactar",       # no se le envió ninguna oferta todavía
    "promocion_enviada",   # tiene una oferta con la ventana ABIERTA
    "vencida",             # se le ofreció algo y la ventana ya pasó
    "recuperado",          # volvió (lo marcó el admin)
)


def _estado_recuperacion(promo, ahora: datetime) -> str:
    """Estado del panel derivado de la ÚLTIMA oferta del alumno (None = sin ofertas).

    La ventana se mira junto con el estado: una fila guardada como 'enviada' con
    `vence_en` pasado es, a ojos del panel, 'vencida' (no hace falta que un job la
    reescriba; el estado persistido se respeta si alguien ya lo puso).
    """
    if promo is None:
        return "sin_contactar"
    if promo.estado == ESTADO_PROMO_RECUPERADO:
        return "recuperado"
    if promo.estado == ESTADO_PROMO_VENCIDA:
        return "vencida"
    vence = _como_utc(promo.vence_en)
    if vence is not None and vence > ahora:
        return "promocion_enviada"
    return "vencida"


def _promocion_json(promo):
    """La oferta tal como la publica el panel (None si el alumno no tiene ninguna)."""
    if promo is None:
        return None
    return {
        "id": promo.id,
        "tipo_beneficio": promo.tipo_beneficio,
        "cantidad": promo.cantidad,
        "vence_en": promo.vence_en.isoformat() if promo.vence_en else None,
        "estado": promo.estado,
        "creado_en": promo.creado_en.isoformat() if promo.creado_en else None,
        "notificacion_id": promo.notificacion_id,
    }


def _vence_en_chile(valor: datetime) -> datetime:
    """Instante de vencimiento: el FIN DEL DÍA (hora de Chile) de la fecha recibida.

    La oferta es un plazo por DÍA ("hasta el 31/12"), así que se usa la MISMA regla de
    vigencia que los planes (`fin_del_dia_chile`): vale hasta las 23:59:59 del día que
    el admin eligió, en Chile. Se toma el día TAL COMO viene en el payload (con o sin
    offset) y se descarta la hora: interpretar la medianoche UTC como medianoche local
    le robaba el último día a la oferta (en Chile son las 21:00 del día ANTERIOR) y el
    correo terminaba mostrando una fecha corrida.
    """
    return fin_del_dia_chile(valor.date())


def _candidato_del_tenant(db: Session, tenant_id: int, candidato_id: int):
    """El candidato INACTIVO del padrón del box del token, o 404.

    Es el destinatario de la oferta (migración 080): los desertores de BoxMagic no
    tienen cuenta real, así que no se puede resolver por `usuarios`. El filtro por
    `grupo` evita ofrecerle una recuperación a alguien del panel de activación.
    """
    candidato = (
        db.query(CandidatoBoxmagic)
        .filter(
            CandidatoBoxmagic.id == candidato_id,
            CandidatoBoxmagic.tenant_id == tenant_id,
            CandidatoBoxmagic.grupo == GRUPO_RECUPERACION,
        )
        .first()
    )
    if candidato is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Candidato no encontrado",
        )
    return candidato


def _cuenta_del_candidato(db: Session, tenant_id: int, candidato):
    """La cuenta REAL del candidato (por correo normalizado), o None si no tiene.

    No todas las filas del padrón tienen `usuarios`: la cuenta se crea el día de la
    migración real. Cuando existe, la oferta se liga también a `usuario_id`.
    """
    return _usuarios_por_correo(db, tenant_id, [candidato.correo]).get(candidato.correo)


def _candidato_del_box(db: Session, tenant_id: int, candidato_id: int):
    """Candidato del padrón del box (de CUALQUIER grupo), o 404.

    La edición del padrón aplica a activación y recuperación; a diferencia de
    `_candidato_del_tenant`, acá no se filtra por `grupo`.
    """
    candidato = (
        db.query(CandidatoBoxmagic)
        .filter(
            CandidatoBoxmagic.id == candidato_id,
            CandidatoBoxmagic.tenant_id == tenant_id,
        )
        .first()
    )
    if candidato is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Candidato no encontrado",
        )
    return candidato


class CandidatoEdicionIn(BaseModel):
    """Corrección puntual del padrón de BoxMagic (nombre + correo)."""

    nombre: str = Field(..., min_length=1, max_length=150)
    correo: EmailStr = Field(
        ..., max_length=150,
        description="Correo real del candidato (se guarda normalizado)")

    model_config = ConfigDict(extra="forbid")

    @field_validator("nombre")
    @classmethod
    def _nombre_no_vacio(cls, valor):
        limpio = " ".join(str(valor or "").split())
        if not limpio:
            raise ValueError("El nombre no puede estar vacío")
        return limpio

    @field_validator("correo")
    @classmethod
    def _correo_normalizado(cls, valor):
        return normalizar_correo(str(valor))


@router.put("/candidatos/{candidato_id}")
def editar_candidato(
    candidato_id: int,
    body: CandidatoEdicionIn,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Corrige `nombre` y `correo` de UN candidato del padrón (ambos paneles).

    El Excel real de BoxMagic trae correos truncados/mal escritos; esto permite
    arreglarlos sin tocar la base a mano. Reglas:

      * el correo se valida con `EmailStr` y se guarda normalizado (sin espacios,
        minúsculas), igual que el importador;
      * si el correo nuevo ya pertenece a otro candidato del box -> 400 (respeta
        `uq_candidatos_boxmagic_tenant_correo`);
      * si el candidato YA tiene una cuenta real (`usuarios` por correo), cambiar el
        correo rompería el LEFT JOIN que los vincula -> 400; el nombre sí se puede
        corregir.
    """
    tenant_id = current_user["tenant_id"]
    candidato = _candidato_del_box(db, tenant_id, candidato_id)

    correo_nuevo = normalizar_correo(str(body.correo))
    cambia_correo = correo_nuevo != normalizar_correo(candidato.correo)

    if cambia_correo:
        cuenta = _cuenta_del_candidato(db, tenant_id, candidato)
        if cuenta is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=("Este candidato ya tiene una cuenta real: no se puede "
                        "cambiar el correo. Solo puedes editar el nombre."),
            )
        repetido = (
            db.query(CandidatoBoxmagic)
            .filter(
                CandidatoBoxmagic.tenant_id == tenant_id,
                CandidatoBoxmagic.correo == correo_nuevo,
                CandidatoBoxmagic.id != candidato.id,
            )
            .first()
        )
        if repetido is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Ya existe un candidato con ese correo",
            )

    candidato.nombre = body.nombre
    candidato.correo = correo_nuevo
    try:
        db.commit()
    except IntegrityError:
        # Carrera con otra alta/edición: el UNIQUE (tenant_id, correo) es la última
        # palabra. Se devuelve el mismo 400 claro que la pre-consulta.
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ya existe un candidato con ese correo",
        )
    db.refresh(candidato)

    return {
        "candidato_id": candidato.id,
        "nombre": candidato.nombre,
        "correo": candidato.correo,
    }


class CandidatoCorreoIn(BaseModel):
    """Correo puntual para una fila del padrón que llegó sin email."""

    correo: EmailStr = Field(
        ..., max_length=150,
        description="Correo real del candidato (se guarda normalizado)")

    model_config = ConfigDict(extra="forbid")

    @field_validator("correo")
    @classmethod
    def _correo_normalizado(cls, valor):
        return normalizar_correo(str(valor))


@router.patch("/candidato/{candidato_id}/correo")
def actualizar_correo_candidato(
    candidato_id: int,
    body: CandidatoCorreoIn,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Completa el correo de UN candidato del padrón (fila que vino sin email).

    Es el "UPSERT" del correo que usa la sección "Faltan correos" del panel: el
    Excel real trae candidatos sin email y, sin correo, el envío masivo no puede
    invitarlos. Valida el formato (`EmailStr`), guarda normalizado y respeta el
    UNIQUE `(tenant_id, correo)`: si ese correo ya es de otro candidato del box
    responde 409 (mismo dato que rompería el constraint), sin escribir nada.
    """
    tenant_id = current_user["tenant_id"]
    candidato = _candidato_del_box(db, tenant_id, candidato_id)
    correo_nuevo = normalizar_correo(str(body.correo))

    if correo_nuevo != normalizar_correo(candidato.correo):
        repetido = (
            db.query(CandidatoBoxmagic)
            .filter(
                CandidatoBoxmagic.tenant_id == tenant_id,
                CandidatoBoxmagic.correo == correo_nuevo,
                CandidatoBoxmagic.id != candidato.id,
            )
            .first()
        )
        if repetido is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Ya existe un candidato con ese correo en este box",
            )

    candidato.correo = correo_nuevo
    try:
        db.commit()
    except IntegrityError:
        # Carrera con otra edición/importación: el UNIQUE es la última palabra.
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ya existe un candidato con ese correo en este box",
        )
    db.refresh(candidato)

    return {
        "candidato_id": candidato.id,
        "nombre": candidato.nombre,
        "correo": candidato.correo,
    }


def _rango_cantidad(tipo_beneficio: str) -> tuple:
    """Máximo (y la unidad, en palabras) que acepta ese `tipo_beneficio`.

    Las clases gratis salen del MISMO rango que valida Fidelización
    (`beneficios_service.CLASES_MIN/MAX`): así el panel de Recuperación no puede ofrecer
    una cantidad que después el Beneficio real rechace. El % tiene su propio techo físico
    (100) porque un descuento mayor al precio no existe.
    """
    if tipo_beneficio == TIPO_BENEFICIO_DIAS_GRATIS:
        return beneficios_service.CLASES_MAX, "clases"
    return 100, "porcentaje"


class PromocionRecuperacionIn(BaseModel):
    """Oferta que el admin configura para un alumno inactivo.

    `cantidad` es la unidad de `tipo_beneficio`: CLASES gratis (`dias_gratis`, entre
    `CLASES_MIN` y `CLASES_MAX` — el nombre del campo es viejo, son clases, no días de
    calendario) o porcentaje (`descuento_porcentaje`, 1-100). El tipo se valida acá para
    que la tabla no acumule valores que ningún correo sabe contar, y `descuento_monto`
    ya no se acepta: no tiene equivalente en el sistema de cobro.
    """

    tipo_beneficio: str = Field(
        ..., description="dias_gratis | descuento_porcentaje")
    cantidad: int = Field(..., ge=1, description="Clases (1-15) o % de descuento")
    vence_en: datetime = Field(
        ..., description="Fecha hasta la que vale la oferta (ISO 8601). Se guarda el "
                         "FIN DE ESE DÍA en hora de Chile, igual que la vigencia de "
                         "los planes; la hora del payload se ignora.")

    model_config = ConfigDict(extra="forbid")

    @field_validator("tipo_beneficio")
    @classmethod
    def _tipo_valido(cls, valor):
        normalizado = str(valor or "").strip().lower()
        if normalizado not in TIPOS_BENEFICIO_PROMOCION:
            raise ValueError("Tipo de beneficio inválido: usa "
                             + " | ".join(TIPOS_BENEFICIO_PROMOCION))
        return normalizado

    @model_validator(mode="after")
    def _cantidad_del_tipo(self):
        """La cantidad tiene que caber en su unidad (un % de 120 o 20 clases no existen)."""
        maximo, que = _rango_cantidad(self.tipo_beneficio)
        if self.cantidad > maximo:
            raise ValueError(
                f"La cantidad de {que} tiene que estar entre 1 y {maximo} "
                f"(llegó {self.cantidad}).")
        return self


@router.get("/recuperacion")
def get_recuperacion(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Candidatos INACTIVOS del padrón + el estado de su oferta de recuperación.

    Sólo lectura. La lista sale de `candidatos_boxmagic` con grupo 'recuperacion' (los
    que en BoxMagic están Inactivo, ver el bloque de arriba) y cada uno se cruza por
    correo con la cuenta REAL del SaaS. Para cada uno se mira su oferta MÁS RECIENTE,
    que es la que manda: `sin_contactar` (nunca se le ofreció nada), `promocion_enviada`
    (oferta con ventana abierta), `vencida` (la ventana pasó) o `recuperado` (volvió).

    Un candidato SIN cuenta real también puede tener oferta: se cuelga de
    `candidato_id` (migración 080) y el correo sale con el nombre/correo del padrón.
    `id` sigue siendo la cuenta REAL (None mientras no exista).
    """
    tenant_id = current_user["tenant_id"]
    candidatos = _candidatos(db, tenant_id, GRUPO_RECUPERACION)
    usuarios = _usuarios_por_correo(
        db, tenant_id, [candidato.correo for candidato in candidatos])

    # UNA sola consulta de ofertas para todo el listado, de la más reciente a la más
    # vieja: la primera fila de cada candidato es la que define su estado. Se buscan
    # las ofertas nuevas (por `candidato_id`) y las históricas (por `usuario_id`,
    # anteriores a la migración 080); el resultado se indexa SIEMPRE por candidato
    # para que el panel no dependa de cuál de los dos ids traiga la fila.
    candidato_ids = [candidato.id for candidato in candidatos]
    candidato_por_usuario_id: dict = {}
    for candidato in candidatos:
        cuenta = usuarios.get(candidato.correo)
        if cuenta is not None:
            candidato_por_usuario_id[cuenta.id] = candidato.id

    promociones: dict = {}
    filtros_destinatario = []
    if candidato_ids:
        filtros_destinatario.append(
            PromocionRecuperacion.candidato_id.in_(candidato_ids))
    if candidato_por_usuario_id:
        filtros_destinatario.append(
            PromocionRecuperacion.usuario_id.in_(list(candidato_por_usuario_id)))

    if filtros_destinatario:
        filas = (
            db.query(PromocionRecuperacion)
            .filter(
                PromocionRecuperacion.tenant_id == tenant_id,
                or_(*filtros_destinatario),
            )
            .order_by(PromocionRecuperacion.creado_en.desc(),
                      PromocionRecuperacion.id.desc())
            .all()
        )
        for promo in filas:
            candidato_id = promo.candidato_id
            if candidato_id is None:
                candidato_id = candidato_por_usuario_id.get(promo.usuario_id)
            if candidato_id is not None:
                promociones.setdefault(candidato_id, promo)

    # Última asistencia REAL de las cuentas que existen (una sola consulta, sin N+1).
    # Los días se cuentan con el "hoy" de Chile, igual que `fidelizacion.py`: con la TZ
    # del servidor (UTC) el conteo se corre un día de noche.
    ids = list(candidato_por_usuario_id)
    ultimas = ultima_asistencia_por_alumno(db, tenant_id, ids) if ids else {}
    hoy = hoy_santiago()

    ahora = datetime.now(timezone.utc)
    listado = []
    por_estado = {estado: 0 for estado in ESTADOS_RECUPERACION}

    for candidato in candidatos:
        alumno = usuarios.get(candidato.correo)
        promo = promociones.get(candidato.id)
        estado = _estado_recuperacion(promo, ahora)
        por_estado[estado] += 1

        ultima = ultimas.get(alumno.id) if alumno is not None else None
        listado.append({
            # Id de la cuenta REAL (None mientras no exista) y del padrón: la fila del
            # panel se identifica por `candidato_id`, y las acciones (oferta / marcar
            # recuperado) operan sobre él. `id` solo se usa para mostrar datos que
            # requieren cuenta (asistencia, teléfono).
            "id": alumno.id if alumno is not None else None,
            "candidato_id": candidato.id,
            "nombre": candidato.nombre,
            "correo": candidato.correo,
            "telefono": alumno.telefono if alumno is not None else None,
            "ultima_asistencia": str(ultima) if ultima else None,
            "dias_ausente": (hoy - ultima).days if ultima else None,
            "estado": estado,
            "promocion": _promocion_json(promo),
        })

    return {
        "alumnos": listado,
        "resumen": {
            "total": len(listado),
            "por_estado": por_estado,
        },
    }


@router.get("/recuperacion/{candidato_id}/promocion/preview")
def preview_promocion_recuperacion(
    candidato_id: int,
    tipo_beneficio: str = Query(
        ..., description="dias_gratis | descuento_porcentaje"),
    cantidad: int = Query(..., ge=1, description="Clases (1-15) o % de descuento"),
    vence_en: datetime = Query(
        ..., description="Fecha hasta la que vale la oferta (ISO 8601). Igual que en el "
                         "POST, se toma el FIN DE ESE DÍA en hora de Chile."),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Vista previa (asunto + HTML) del correo de la oferta, SIN guardar ni enviar nada.

    Funciona para CUALQUIER candidato del padrón, tenga o no cuenta real: el nombre
    del correo sale de `candidatos_boxmagic`, que es el destinatario de la oferta
    (migración 080). Antes exigía una cuenta y los 459 desertores no podían ni ver
    el correo que se les iba a mandar.

    Es un GET sin efectos secundarios: NO crea la fila de `promociones_recuperacion`, NO
    registra el envío en `notificaciones_enviadas` y NO llama a ningún método de envío de
    `email_service`. Sólo lee al candidato (para su nombre) y la configuración del box
    (para el pie de contacto).

    El copy lo arma la MISMA función que usa el envío real
    (`email_service.render_email_promocion_recuperacion`, documentada como fuente única
    del texto) y el `{{CONTACTO_BOX}}` se resuelve con `render_con_contacto` igual que en
    `_enviar`: así lo que el admin lee antes de confirmar es exactamente el correo que
    recibiría el alumno, con su WhatsApp real y no un placeholder.

    `vence_en` se normaliza con `_vence_en_chile` por el mismo motivo: el correo real
    muestra el FIN DEL DÍA en Chile, así que la vista previa tiene que mostrar esa fecha
    y no la del payload.

    Un tipo de beneficio fuera de `TIPOS_BENEFICIO_PROMOCION` responde 422 (igual que el
    body del POST) — y lo mismo una `cantidad` fuera de su rango (clases 1-15, % 1-100):
    el preview no puede prometer una oferta que el POST rechazaría. Un `candidato_id` de
    otro box 404. La fecha pasada NO se rechaza: acá no se crea nada, y el formulario ya
    la bloquea antes de llegar al POST.
    """
    tipo = str(tipo_beneficio or "").strip().lower()
    if tipo not in TIPOS_BENEFICIO_PROMOCION:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Tipo de beneficio inválido: usa "
                   + " | ".join(TIPOS_BENEFICIO_PROMOCION),
        )
    maximo, que = _rango_cantidad(tipo)
    if cantidad > maximo:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"La cantidad de {que} tiene que estar entre 1 y {maximo} "
                   f"(llegó {cantidad}).",
        )

    tenant_id = current_user["tenant_id"]
    candidato = _candidato_del_tenant(db, tenant_id, candidato_id)

    asunto, html = email_service.render_email_promocion_recuperacion(
        candidato.nombre, tipo, cantidad, _vence_en_chile(vence_en))
    # El template deja el contacto como placeholder y el envío real lo resuelve en
    # `_enviar`: acá se resuelve igual (con la MISMA sesión del request, ver
    # `contacto_del_box`) para que la vista previa no muestre `{{CONTACTO_BOX}}`.
    html = email_service.render_con_contacto(html, tenant_id, db=db)
    return {"asunto": asunto, "html": html}


@router.post("/recuperacion/{candidato_id}/promocion",
             status_code=status.HTTP_201_CREATED)
def crear_promocion_recuperacion(
    candidato_id: int,
    body: PromocionRecuperacionIn,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Configura la oferta de un CANDIDATO del padrón y le manda el correo dedicado.

    El destinatario es `candidato_id` (migración 080): los desertores de BoxMagic NO
    tienen cuenta real todavía, así que la oferta se cuelga del padrón y el correo
    sale con su nombre/correo. Si ese correo YA existe en `usuarios`, la fila se liga
    también a `usuario_id` (las dos puertas) para que la oferta siga asociada a la
    cuenta cuando el alumno vuelva.

    La fila se guarda ANTES de mandar el correo: si el envío falla, la oferta existe
    igual (el admin la ve en el panel y puede contactar al alumno a mano) y el
    response lo dice con `correo_enviado: false`. Es el mismo criterio best-effort
    del resto del proyecto: una promesa registrada no se pierde porque el SMTP esté
    caído. `notificacion_id` queda en NULL si no hubo envío (o si no se pudo registrar
    la fila del envío) y liga la oferta a su correo cuando sí lo hubo.
    """
    tenant_id = current_user["tenant_id"]
    candidato = _candidato_del_tenant(db, tenant_id, candidato_id)
    cuenta = _cuenta_del_candidato(db, tenant_id, candidato)

    vence_en = _vence_en_chile(body.vence_en)
    if vence_en <= datetime.now(timezone.utc):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La oferta no puede vencer en el pasado",
        )

    promo = PromocionRecuperacion(
        tenant_id=tenant_id,
        candidato_id=candidato.id,
        usuario_id=cuenta.id if cuenta is not None else None,
        tipo_beneficio=body.tipo_beneficio,
        cantidad=body.cantidad,
        vence_en=vence_en,
        estado=ESTADO_PROMO_ENVIADA,
        creado_por=current_user.get("usuario_id"),
    )
    db.add(promo)
    db.commit()
    db.refresh(promo)

    correo_enviado = False
    notificacion_id = None
    try:
        correo_enviado, notificacion_id = (
            email_service.enviar_email_promocion_recuperacion(
                # `id` es la cuenta REAL (None si no existe): `notificaciones_enviadas`
                # tiene FK a `usuarios` y el envío se registra igual con el correo del
                # padrón en `destinatario_correo`.
                {"id": cuenta.id if cuenta is not None else None,
                 "nombre": candidato.nombre,
                 "correo": candidato.correo,
                 "tenant_id": tenant_id},
                body.tipo_beneficio, body.cantidad, vence_en)
        )
    except Exception as e:  # noqa: BLE001 — best-effort: la oferta YA está guardada
        logger.warning(
            f"[migracion_promocion] no se pudo enviar el correo al candidato "
            f"{candidato.id}: {e}")
        notificacion_id = None

    if notificacion_id:
        promo.notificacion_id = notificacion_id
        db.commit()

    return {
        **_promocion_json(promo),
        "candidato_id": candidato.id,
        "usuario_id": cuenta.id if cuenta is not None else None,
        "correo_enviado": bool(correo_enviado),
    }


@router.put("/recuperacion/{candidato_id}/marcar-recuperado")
def marcar_promocion_recuperado(
    candidato_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Marca como 'recuperado' la promoción VIGENTE del candidato del padrón.

    "Vigente" = la que todavía puede usar (`estado='enviada'` y `vence_en` futuro); una
    oferta vencida no se marca como recuperada porque no se puede canjear. Sin oferta
    vigente -> 404 (no es un error del cliente, es el estado real del dato).

    Busca la oferta por `candidato_id` (nuevas) o por `usuario_id` (históricas, cuando
    el candidato ya tiene cuenta real). No requiere que exista la cuenta.
    """
    tenant_id = current_user["tenant_id"]
    candidato = _candidato_del_tenant(db, tenant_id, candidato_id)
    cuenta = _cuenta_del_candidato(db, tenant_id, candidato)
    ahora = datetime.now(timezone.utc)

    filtros_destinatario = [PromocionRecuperacion.candidato_id == candidato.id]
    if cuenta is not None:
        filtros_destinatario.append(
            PromocionRecuperacion.usuario_id == cuenta.id)

    promo = (
        db.query(PromocionRecuperacion)
        .filter(
            PromocionRecuperacion.tenant_id == tenant_id,
            or_(*filtros_destinatario),
            PromocionRecuperacion.estado == ESTADO_PROMO_ENVIADA,
            PromocionRecuperacion.vence_en > ahora,
        )
        .order_by(PromocionRecuperacion.creado_en.desc(),
                  PromocionRecuperacion.id.desc())
        .first()
    )
    if promo is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El alumno no tiene una promoción vigente",
        )

    promo.estado = ESTADO_PROMO_RECUPERADO
    db.commit()

    return {
        **_promocion_json(promo),
        "candidato_id": candidato.id,
        "usuario_id": promo.usuario_id,
    }

