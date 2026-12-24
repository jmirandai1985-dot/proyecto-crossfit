"""Router de las plantillas de Fidelización: catálogo, sugerencia, aplicables, preview y envío.

Cinco endpoints y UN servicio (`fidelizacion_plantillas`), que es donde viven el copy, los
datos reales del alumno, la sugerencia y el envío. Acá sólo se elige, se valida el ACL/tenant y se
devuelve.

  * `GET  /fidelizacion/plantillas` → lo que el modal puede mostrar (grupos reservados NO viajan).
  * `POST /fidelizacion/sugerir`    → qué plantilla le corresponde al alumno y por qué regla.
  * `POST /fidelizacion/sugerencias`→ la misma sugerencia en lote (columna "Recomendación").
  * `POST /fidelizacion/aplicables` → las plantillas que HOY se le pueden mandar a ese alumno.
  * `POST /fidelizacion/preview`    → el correo EXACTO que se va a mandar, sin mandarlo.
  * `POST /fidelizacion/enviar`     → lo manda y reporta `enviado` / `simulado` / `fallido`.

🔒 ACL: sólo admin del box (`get_current_admin`), igual que el resto de la pantalla de
Fidelización (trae la lista de alumnos en riesgo y sus correos). El `tenant_id` sale SIEMPRE del
token: un alumno de otro box es 404, no 403.

Errores: 422 si el id de plantilla no está en el catálogo (patrón del propio catálogo), 400 si la
plantilla existe pero a ESE alumno no se le puede mandar (ej. renovación sin membresía vigente) y
404 si el alumno no es del box. Un fallo de Gmail NO es un error de la petición: devuelve 200 con
`ok:false` y el detalle (mismo criterio que `notificaciones-enviadas/enviar-manual`).
"""
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_admin
from app.db.database import get_db
from app.models.usuario import Usuario
from app.services import fidelizacion_plantillas as svc

router = APIRouter()

# Tope de ids que acepta una consulta en lote (`/sugerencias`): la tabla del panel que la usa
# arranca con las filas del churn del box, y un lote sin tope sería un `IN (...)` sin techo.
MAX_ALUMNOS = 300


class EnvioPlantilla(BaseModel):
    """Qué plantilla y a qué alumno (el mismo cuerpo para preview y envío)."""

    plantilla: str = Field(
        ..., pattern=svc.PATRON_IDS,
        description="Id de la plantilla del catálogo (ej. 'inactividad_15_30').")
    alumno_id: int = Field(..., gt=0, description="Alumno del box del token.")


class ConsultaAlumno(BaseModel):
    """Sólo el alumno: es lo único que necesita la sugerencia (todavía no hay plantilla elegida)."""

    alumno_id: int = Field(..., gt=0, description="Alumno del box del token.")


class ConsultaAlumnos(BaseModel):
    """Varios alumnos: la tabla del panel pide la sugerencia de TODA su lista de una vez."""

    alumno_ids: list[int] = Field(
        ..., min_length=1, max_length=MAX_ALUMNOS,
        description="Ids de alumnos del box del token (los de otro box se omiten).")


def _alumno_del_box(db: Session, current_user: dict, alumno_id: int) -> Usuario:
    """El alumno, siempre DENTRO del tenant del token (otro box es 404, no 403)."""
    alumno = (
        db.query(Usuario)
        .filter(Usuario.id == alumno_id,
                Usuario.tenant_id == current_user["tenant_id"])
        .first()
    )
    if alumno is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Alumno {alumno_id} no encontrado en este box",
        )
    return alumno


@router.get("/plantillas")
def listar_plantillas(
    current_user: dict = Depends(get_current_admin),
):
    """Catálogo para el modal: modo de envío vigente + grupos + lista plana.

    Los grupos RESERVADOS (hoy `beneficios`, Fase 2) no se devuelven: el frontend dibuja lo
    que recibe, así que ocultar la opción es una decisión de una sola parte.
    """
    return svc.catalogo()


@router.post("/sugerir")
def sugerir_plantilla(
    datos: ConsultaAlumno,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Qué plantilla le corresponde al alumno según SUS datos reales (no manda ni renderiza nada).

    La sugerencia la define el servicio (`sugerir`): la pantalla no adivina. Devuelve la plantilla,
    la regla que ganó y el motivo; `plantilla:null` cuando hoy no hay una situación que la
    justifique (el alumno que entrenó ayer no necesita que nadie lo vaya a buscar).
    """
    alumno = _alumno_del_box(db, current_user, datos.alumno_id)
    return svc.sugerir(db, alumno)


@router.post("/sugerencias")
def sugerir_varios_alumnos(
    datos: ConsultaAlumnos,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """La MISMA sugerencia de `/sugerir`, para varios alumnos y en UNA petición.

    La usa la columna "Recomendación" del panel de Fidelización: la columna y la plantilla que
    propone el modal de envío salen así de la MISMA regla (`svc.sugerir_lote`), que es la única
    forma de que no puedan decir cosas distintas del mismo alumno (regla 10 del módulo).

    Un alumno de OTRO box NO es un error: se omite de la respuesta. Un 404 en un lote dejaría sin
    sugerencias a toda la tabla por una fila que no corresponde a este box.
    """
    alumnos = db.query(Usuario).filter(
        Usuario.id.in_(datos.alumno_ids),
        Usuario.tenant_id == current_user["tenant_id"],
    ).all()
    return {"sugerencias": {str(alumno_id): sugerencia
                            for alumno_id, sugerencia in svc.sugerir_lote(db, alumnos).items()}}


@router.post("/aplicables")
def plantillas_aplicables(
    datos: ConsultaAlumno,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Plantillas que HOY se le pueden mandar a este alumno (sólo las aplicables, no el catálogo).

    Las arma el servicio (`svc.aplicables`): prueba el `_contexto` de cada plantilla del grupo
    `gestion` (los grupos reservados nunca viajan) y devuelve la sugerida + las aplicables con su
    label, descripción y requisito. El modal dibuja sólo estas.
    """
    alumno = _alumno_del_box(db, current_user, datos.alumno_id)
    return svc.aplicables(db, alumno)


@router.post("/preview")
def preview_plantilla(
    datos: EnvioPlantilla,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Renderiza el correo con los datos REALES del alumno (no manda nada).

    Misma función que usa el envío: lo que el admin aprueba es lo que sale.
    """
    alumno = _alumno_del_box(db, current_user, datos.alumno_id)
    try:
        return svc.render(db, alumno, datos.plantilla)
    except svc.PlantillaSinDatos as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except svc.PlantillaDesconocida as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e))


@router.post("/enviar")
def enviar_plantilla(
    datos: EnvioPlantilla,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_admin),
):
    """Envía la plantilla elegida y deja el registro en `notificaciones_enviadas`.

    `ok:false` = Gmail falló (o el modo prueba no mandó): el detalle viene en
    `detalle_error` y el estado NUNCA se infla (`enviado` sólo si salió de verdad).
    """
    alumno = _alumno_del_box(db, current_user, datos.alumno_id)
    try:
        return svc.enviar(db, alumno, datos.plantilla)
    except svc.PlantillaSinDatos as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except svc.PlantillaDesconocida as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e))
