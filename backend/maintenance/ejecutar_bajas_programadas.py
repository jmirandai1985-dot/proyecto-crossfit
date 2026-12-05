"""Ejecuta las BAJAS DIFERIDAS de usuarios ("baja programada", migración 097).

Cuando el box da de baja a un ALUMNO con plan vigente, `DELETE /usuarios/{id}` NO le
corta el acceso: guarda `usuarios.baja_programada_en = fecha_expiracion` (su último día
pagado) y el alumno sigue entrando y reservando hasta ese día. Este job lo pasa a baja
cuando el día ya pasó.

REGLAS
* Día CHILENO completo (mismo criterio que `marcar_plan_vencido`):
  `dia_chile(baja_programada_en) < hoy_santiago()`.
* **Re-verifica el ACCESO antes de dar de baja**: si entre la programación y hoy el
  alumno volvió a tener un plan que da acceso hoy (renovó, se le cargó un plan a mano,
  un plan en cola se activó), NO se da de baja y se LIMPIA `baja_programada_en`
  (la programación quedó vieja).
* Los DOS campos juntos (`estado='baja'` + `activo=False`): el CHECK de la migración
  034 exige `activo == (estado == 'activo')`.
* Coach: `liberar_coach` (cierra horarios vigentes y clases futuras), igual que el
  soft delete de `usuarios.py`. Hoy la baja programada es SÓLO para alumnos; el coach
  se contempla igual por si alguna fila llega con la programación puesta.
* **NO escribe `usuarios.fecha_baja`** (decisión del producto: fuera de esta fase).
* Idempotente: sólo mira filas con `estado != 'baja'` (una vez dadas de baja, dejan de
  matchear).

Lo corre el Cron Job `box-crossfit-bajas-programadas-prod` de Render
(`python -m maintenance.ejecutar_bajas_programadas`) y, en TEST, el paso 8/8 de
`maintenance/run_daily.py`.
"""
import argparse
import logging
import sys

from app.core.estados import da_acceso_hoy, dia_chile
from app.db.database import SessionLocal
from app.models import Suscripcion, Usuario
from app.services.asignaciones_clases import liberar_coach
from app.utils.santiago import hoy_santiago

logger = logging.getLogger(__name__)


def _tiene_acceso_hoy(db, usuario) -> bool:
    """¿Alguna suscripción del usuario DA ACCESO hoy? (mismo criterio que reservas)."""
    return (
        db.query(Suscripcion.id)
        .filter(
            Suscripcion.tenant_id == usuario.tenant_id,
            Suscripcion.usuario_id == usuario.id,
            da_acceso_hoy(Suscripcion.estado, Suscripcion.fecha_expiracion),
        )
        .first()
        is not None
    )


def ejecutar_bajas_programadas() -> bool:
    """Aplica las bajas programadas cuyo día ya pasó.

    Devuelve `True` si el job corrió completo (mismo contrato que `marcar_vencidos`:
    el runner diario sólo mira `is False`), `False` si falló (rollback incluido).
    """
    db = SessionLocal()
    try:
        hoy = hoy_santiago()
        candidatos = (
            db.query(Usuario)
            .filter(
                Usuario.baja_programada_en.isnot(None),
                Usuario.estado != "baja",
                dia_chile(Usuario.baja_programada_en) < hoy,
            )
            .order_by(Usuario.id)
            .all()
        )

        aplicadas = 0
        limpiadas = 0
        for usuario in candidatos:
            if _tiene_acceso_hoy(db, usuario):
                # Volvió a tener plan: la programación ya no corresponde.
                usuario.baja_programada_en = None
                limpiadas += 1
                logger.info(
                    "Baja programada CANCELADA al usuario %s: volvió a tener un plan "
                    "que da acceso hoy", usuario.id)
                continue
            rol = (usuario.rol.value if hasattr(usuario.rol, "value")
                   else str(usuario.rol))
            usuario.estado = "baja"
            usuario.activo = False          # los DOS campos juntos (CHECK 034)
            if rol == "coach":
                liberar_coach(db, usuario.tenant_id, usuario.id, hoy)
            aplicadas += 1
            logger.info(
                "Usuario %s (%s) → baja programada aplicada (programada para %s)",
                usuario.id, rol, usuario.baja_programada_en)

        db.commit()
        logger.info(
            "✅ %s baja(s) programada(s) aplicada(s), %s programación(es) limpiada(s)",
            aplicadas, limpiadas)
        return True
    except Exception as e:
        db.rollback()
        logger.error(f"❌ Error ejecutando bajas programadas: {e}")
        return False
    finally:
        db.close()


def main(argv=None) -> int:
    """Punto de entrada CLI del job (contrato único de los Cron Jobs).

    NO tiene argumentos obligatorios: el alcance es GLOBAL (todas las bajas
    programadas cuyo último día pagado ya pasó), así que un `required=True` sólo
    obligaría a hardcodear datos en `render.yaml`.

    Exit 0 si el job completó (aunque no hubiera bajas que aplicar) y 1 si falló,
    igual que `activar_planes_en_cola` y `reconciliar_renovaciones_mp`. La lógica
    NO vive acá: es la MISMA función que llama el paso 8/8 de `run_daily.py`.
    """
    parser = argparse.ArgumentParser(
        description="Aplica las bajas programadas cuyo último día pagado ya pasó "
                    "(idempotente: sólo mira filas con estado != 'baja').")
    parser.parse_args(argv)

    # Sin `basicConfig` el `logger.info` de la función se pierde (el handler por
    # defecto sólo emite WARNING+) y Render mostraría un run VERDE sin el conteo
    # de bajas aplicadas. Mismo formato que `run_daily.py`.
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")

    return 0 if ejecutar_bajas_programadas() else 1


if __name__ == "__main__":
    sys.exit(main())
