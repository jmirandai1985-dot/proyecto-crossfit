"""Reglas de un plan restringido por disciplina (`planes.disciplina_id`).

Un plan con `disciplina_id = NULL` permite reservar cualquier clase (igual que
antes). Un plan con `disciplina_id` sólo permite clases de esa disciplina.

La reserva elige, entre las suscripciones vigentes del alumno, el plan cuya
disciplina coincide con la clase. Si el alumno tiene un plan específico de esa
disciplina y además un plan general (sin restricción), se prioriza el específico
para que la clase de Musculación no gaste créditos de su plan CrossFit.
"""
from sqlalchemy import case, or_

from app.models.plan import Plan


def plan_permite_disciplina(disciplina_plan, disciplina_clase) -> bool:
    """¿Un plan con `disciplina_plan` puede reservar una clase de `disciplina_clase`?"""
    if disciplina_plan is None:
        return True
    if disciplina_clase is None:
        return False
    return int(disciplina_plan) == int(disciplina_clase)


def filtrar_planes_para_clase(consulta, disciplina_clase_id):
    """Filtra una consulta que ya joinea `Plan` por los planes que aceptan la clase.

    Si la clase no tiene disciplina, sólo aplican los planes generales
    (`disciplina_id IS NULL`); un plan de una disciplina concreta no puede
    reservar una clase sin disciplina.
    """
    if disciplina_clase_id is None:
        return consulta.filter(Plan.disciplina_id.is_(None))
    return consulta.filter(or_(
        Plan.disciplina_id.is_(None),
        Plan.disciplina_id == disciplina_clase_id,
    ))


def orden_prioridad_plan(disciplina_clase_id):
    """Expresión de ORDER BY: primero el plan específico de la disciplina de la clase.

    Se agrega antes de los desempates de siempre (créditos, vencimiento, id).
    El llamador solo la incluye cuando la clase tiene disciplina: para una
    clase sin disciplina todos los candidatos son generales y el orden es el
    de siempre.
    """
    return case((Plan.disciplina_id.isnot(None), 0), else_=1).asc()


def mensaje_plan_no_permite(plan, disciplina_permitida=None) -> str:
    """Error claro (tuteo) cuando el plan no permite reservar esta clase."""
    nombre = getattr(plan, "nombre", None) or "actual"
    if disciplina_permitida:
        return (f"Tu plan {nombre} solo permite reservar clases de "
                f"{disciplina_permitida}.")
    return (f"Tu plan {nombre} no permite reservar clases de esta disciplina.")


def _clave_prioridad(suscripcion, plan, disciplina_clase_id):
    """Tupla de orden (mismo criterio que la consulta de `POST /reservas`)."""
    from datetime import date, datetime

    disciplina = getattr(plan, "disciplina_id", None)
    especifico = 0 if (disciplina is not None
                       and disciplina_clase_id is not None) else 1
    creditos = getattr(suscripcion, "creditos_disponibles", None)
    creditos_key = (1, 0) if creditos is None else (0, -int(creditos))
    expiracion = getattr(suscripcion, "fecha_expiracion", None)
    if isinstance(expiracion, datetime):
        expiracion = expiracion.date()
    expiracion_ord = expiracion.toordinal() if isinstance(expiracion, date) else 0
    sid = getattr(suscripcion, "id", 0) or 0
    return (especifico, creditos_key, -expiracion_ord, -int(sid))


def elegir_plan_para_clase(candidatos, disciplina_clase_id):
    """Elige la mejor suscripción `(suscripcion, plan)` para una clase.

    Descarta los planes que no permiten la disciplina de la clase, prioriza el
    plan específico de esa disciplina sobre el plan general, y desempata por
    créditos (más primero; ilimitado al final), vencimiento más lejano e id.
    Devuelve `None` si ningún candidato aplica.
    """
    compatibles = [
        (suscripcion, plan) for suscripcion, plan in candidatos
        if plan_permite_disciplina(
            getattr(plan, "disciplina_id", None), disciplina_clase_id)
    ]
    if not compatibles:
        return None
    return min(
        compatibles,
        key=lambda par: _clave_prioridad(*par, disciplina_clase_id),
    )
