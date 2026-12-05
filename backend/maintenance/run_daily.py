"""
Job diario 02:30 AM - Mantenimiento crítico
Ejecuta: backup + planes vencidos + planes en cola + huérfanas + health + neon usage
         + reconciliación de renovaciones de Mercado Pago
"""

import os
import sys
import logging
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + '/..')

# Crear logger
log_dir = os.path.join(os.path.dirname(__file__), '..', 'logs')
os.makedirs(log_dir, exist_ok=True)
logging.basicConfig(
    filename=os.path.join(log_dir, f'maintenance_daily_{datetime.now().strftime("%Y%m%d")}.log'),
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


def _paso(paso, nombre, funcion, *args, **kwargs):
    """Ejecuta un paso y loguea el resultado REAL (fix H1, 2026-09-27).

    Antes se logueaba "✅ <paso> OK" sin mirar el valor de retorno: los scripts de
    mantenimiento devuelven `False` cuando fallan (`backup_neon`, `health_check`,
    `marcar_plan_vencido`, `transacciones_huerfanas`, `verificar_integridad`,
    `neon_usage_alerts`, `reporte_estadisticas`), así que un job con fallas quedaba con TODOS
    los ✅ en el log y nadie se enteraba. Ahora sólo un `False` explícito cuenta como fallo:
    `None` (los scripts que no devuelven nada) sigue siendo OK, y un `True` también.
    """
    try:
        resultado = funcion(*args, **kwargs)
    except Exception as e:
        logger.error(f"❌ {nombre} falló: {e}")
        return False
    if resultado is False:
        logger.error(f"❌ {nombre} devolvió False (ver el detalle arriba en el log)")
        return False
    logger.info(f"✅ {paso} {nombre} OK")
    return True


def run():
    logger.info("🔧 INICIANDO JOB DIARIO")
    resultados = []

    try:
        # 1. Backup
        logger.info("1/8 Ejecutando backup_neon...")
        from maintenance.backup_neon import ejecutar_backup
        resultados.append(_paso("1/8", "backup_neon", ejecutar_backup))
    except Exception as e:
        logger.error(f"❌ Backup falló: {e}")
        resultados.append(False)

    try:
        # 2. Planes vencidos
        logger.info("2/8 Marcando planes vencidos...")
        from maintenance.marcar_plan_vencido import marcar_vencidos
        resultados.append(_paso("2/8", "marcar_plan_vencido", marcar_vencidos))
    except Exception as e:
        logger.error(f"❌ Marcar vencidos falló: {e}")
        resultados.append(False)

    try:
        # 3. Planes en cola (se activan cuando terminó el plan actual)
        logger.info("3/8 Activando planes en cola...")
        from maintenance.activar_planes_en_cola import activar_en_cola
        resultados.append(_paso("3/8", "activar_planes_en_cola", activar_en_cola))
    except Exception as e:
        logger.error(f"❌ Activar planes en cola falló: {e}")
        resultados.append(False)

    try:
        # 4. Transacciones huérfanas
        logger.info("4/8 Limpiando transacciones huérfanas...")
        from maintenance.transacciones_huerfanas import limpiar_huerfanas
        resultados.append(_paso("4/8", "transacciones_huerfanas", limpiar_huerfanas))
    except Exception as e:
        logger.error(f"❌ Limpiar huérfanas falló: {e}")
        resultados.append(False)

    try:
        # 5. Health check
        logger.info("5/8 Verificando salud...")
        from maintenance.health_check import verificar_salud
        resultados.append(_paso("5/8", "health_check", verificar_salud))
    except Exception as e:
        logger.error(f"❌ Health check falló: {e}")
        resultados.append(False)

    try:
        # 6. Alertas Neon
        logger.info("6/8 Verificando uso Neon...")
        from maintenance.neon_usage_alerts import verificar_uso
        resultados.append(_paso("6/8", "neon_usage", verificar_uso))
    except Exception as e:
        logger.error(f"❌ Neon usage falló: {e}")
        resultados.append(False)

    try:
        # 7. Renovaciones de cobros recurrentes de MP que quedaron pendientes.
        # Va AL FINAL a propósito: reaprovecha lo que dejaron los pasos anteriores
        # (planes vencidos / en cola) y no frena el resto del job si falla.
        logger.info("7/8 Reconciliando renovaciones de Mercado Pago...")
        from maintenance.reconciliar_renovaciones_mp import ejecutar_reconciliacion
        resultados.append(_paso("7/8", "reconciliar_renovaciones_mp",
                                ejecutar_reconciliacion))
    except Exception as e:
        logger.error(f"❌ Reconciliar renovaciones MP falló: {e}")
        resultados.append(False)

    try:
        # 8. Bajas PROGRAMADAS (migración 097): alumnos a los que se les dio de baja
        # con plan vigente conservan el acceso hasta el último día pagado; acá se
        # aplica la baja real cuando ese día ya pasó.
        # Va DESPUÉS de marcar_vencidos y de activar_planes_en_cola: así, si el alumno
        # volvió a tener un plan que da acceso hoy, el job NO lo da de baja (y limpia
        # la programación).
        logger.info("8/8 Ejecutando bajas programadas...")
        from maintenance.ejecutar_bajas_programadas import ejecutar_bajas_programadas
        resultados.append(_paso("8/8", "ejecutar_bajas_programadas",
                                ejecutar_bajas_programadas))
    except Exception as e:
        logger.error(f"❌ Bajas programadas falló: {e}")
        resultados.append(False)

    fallos = resultados.count(False)
    if fallos:
        logger.error(f"❌ JOB DIARIO TERMINADO CON {fallos} FALLO(S) de {len(resultados)} pasos")
    else:
        logger.info("✅ JOB DIARIO COMPLETADO")


if __name__ == '__main__':
    run()
