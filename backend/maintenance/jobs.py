"""Registro central de los jobs de mantenimiento ejecutables por Cron Job.

POR QUÉ EXISTE
--------------
Cada Cron Job de Render es un servicio `type: cron` en `render.yaml` que corre
`python -m maintenance.<módulo>`. Hasta ahora esa relación (módulo ↔ cron ↔ imagen)
vivía SÓLO en `render.yaml` y en la cabeza de quien lo mantenía: un módulo nuevo sin
cron, un cron apuntando a un módulo que ya no existe, o una imagen que no copiaba el
módulo se descubrían en producción, de madrugada.

Este registro es la lista ÚNICA de jobs de mantenimiento. Lo usan:

  * `backend/Dockerfile.jobs` — smoke test del build: importa cada módulo del
    registro y exige que exponga `main()`. Si un módulo no importa con las
    dependencias de la imagen única, el BUILD falla (en vez de fallar el cron).
  * `backend/tests/test_jobs_registry.py` — consistencia registro ↔ `render.yaml`.

CONTRATO DE CADA JOB
--------------------
Todo módulo listado acá:
  * se ejecuta como `python -m <module>`; la imagen NO fija un `CMD` por job porque
    Render usa el `dockerCommand` de `render.yaml`;
  * expone `main(argv=None) -> int` y en `if __name__ == "__main__":` hace
    `sys.exit(main())`. Exit 0 = el job completó, 1 = falló;
  * NO exige argumentos obligatorios: un cron no puede depender de un id de tenant
    ni de datos hardcodeados en `render.yaml`.

EXCEPCIÓN: EL DESPACHADOR (2026-12-18)
--------------------------------------
`maintenance.despachador` agrupa varias tareas en UN servicio por franja horaria:
TRES servicios comparten el mismo módulo y el grupo viaja como argumento en el
`dockerCommand` (`python -m maintenance.despachador <nocturno|ops|retencion>`).
Su `main()` sin grupo no tiene argumentos obligatorios: devuelve **exit 2** con el
uso. Acá se registra `module="maintenance.despachador"` (sin args) porque
`test_jobs_registry.py` compara por módulo y `Dockerfile.jobs` valida el import.

CAMPOS
------
  * `name`: nombre EXACTO del servicio `type: cron` en `render.yaml`.
  * `module`: módulo de `python -m`.
  * `schedule`: expresión cron de Render, SIEMPRE en UTC (Chile = UTC-3 / UTC-4
    según el mes). `None` marca un job REGISTRADO pero NO PROGRAMADO (hoy no tiene
    cron propio); `tests/test_jobs_registry.py` lo exime de tener cron.
  * `description`: qué hace, en una línea.
  * `needs_app`: `True` si el módulo importa `app/` (SQLAlchemy + modelos). La
    imagen única copia `app/`, `shared/` y `maintenance/` completos, así que todos
    los jobs la usan; el flag documenta qué jobs dependen del código de la app
    (los otros hablan con la base por `psql`/`pg_dump` o por HTTP).

`run_daily.py` NO está en el registro: es un runner interno (docker-compose), no un
Cron Job de Render.

Uso:
    python -m maintenance.jobs            # imprime el registro
    python -m maintenance.jobs --list     # idem
"""
import argparse
import sys
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Job:
    """Un job de mantenimiento y su contrato de ejecución (ver el docstring)."""

    name: str
    module: str
    schedule: Optional[str]
    description: str
    needs_app: bool

    @property
    def programado(self) -> bool:
        """¿Tiene cron en `render.yaml`? (`schedule=None` = registrado sin cron)."""
        return self.schedule is not None


# ── El registro ──────────────────────────────────────────────────────────────
# ORDEN: el de los bloques históricos (los 5 de la auditoría B4, los horarios, la
# activación de planes, la retención de TEST 6-8, la de PROD 9-11, los dos nuevos,
# el marcado diario de vencidos, el aviso diario de suscripciones atascadas, la
# recarga de planes extendidos y los 3 servicios del DESPACHADOR 20-22).
# PROGRAMADOS hoy (los 5 `type: cron` de `render.yaml`): `box-crossfit-watchdog`,
# `box-crossfit-expirar-pendientes`, `box-crossfit-nocturno-prod`,
# `box-crossfit-ops-diario` y `box-crossfit-retencion-prod`. El resto sigue
# registrado con `schedule=None` (cubierto por un despachador y suspendido en
# Render, o cobro recurrente suspendido a propósito).
# Al agregar un job: una entrada acá, su `main()` en el módulo y su bloque cron en
# `render.yaml`. `tests/test_jobs_registry.py` falla si falta cualquiera de los tres.
JOBS: tuple[Job, ...] = (
    # 1) Backup diario de Neon a R2. CUBIERTO por el despachador `ops`
    #    (`box-crossfit-ops-diario`, `0 6 * * *`): el cron suelto está SUSPENDIDO
    #    en Render y ya no se declara en `render.yaml` ⇒ se registra SIN `schedule`.
    Job(
        name="proyecto-crossfit",
        module="maintenance.backup_cloud",
        schedule=None,
        description="Backup diario de Neon a Cloudflare R2 (pg_dump + subida).",
        needs_app=False,
    ),
    # 2) Mantenimiento de datos PROD (días 1 y 15). CUBIERTO por el despachador
    #    `ops` (`box-crossfit-ops-diario`, sólo días 1 y 15 de Chile): suspendido en
    #    Render y fuera de `render.yaml` ⇒ registrado SIN `schedule`.
    Job(
        name="box-crossfit-mantenimiento-prod",
        module="maintenance.mantenimiento_cloud",
        schedule=None,
        description="Vencidos, transacciones huérfanas, purga y retención de PROD.",
        needs_app=False,
    ),
    # 3) Watchdog de frescura del backup (sólo lee R2).
    Job(
        name="box-crossfit-watchdog",
        module="maintenance.watchdog_backups",
        schedule="0 12 * * *",                  # 09:00 CLT — 6 h después del backup
        description="Avisa si el backup de R2 no se renueva.",
        needs_app=False,
    ),
    # 4) Restore drill mensual en una rama Neon desechable. CUBIERTO por el
    #    despachador `ops` (`box-crossfit-ops-diario`, sólo el día 1 de Chile):
    #    suspendido en Render y fuera de `render.yaml` ⇒ registrado SIN `schedule`.
    Job(
        name="box-crossfit-restore-drill",
        module="maintenance.restore_drill",
        schedule=None,
        description="Restaura el último backup en una rama temporal y verifica integridad.",
        needs_app=False,
    ),
    # 5) KPIs, predicciones y reentrenamiento ML (reemplaza los workflows de n8n).
    #    CUBIERTO por el despachador `ops` (`box-crossfit-ops-diario`, diario):
    #    suspendido en Render y fuera de `render.yaml` ⇒ registrado SIN `schedule`.
    Job(
        name="box-crossfit-kpis-ml",
        module="maintenance.kpis_cloud",
        schedule=None,
        description="KPIs diarios/mensuales, predicciones y reentrenamiento ML por HTTP.",
        needs_app=False,
    ),
    # 5b) Expiración de pagos online no cobrados (migración 067).
    Job(
        name="box-crossfit-expirar-pendientes",
        module="maintenance.expirar_pendientes",
        schedule="0 * * * *",                   # cada hora en punto (UTC)
        description="Expira membresías y pedidos del Bazar que nunca se cobraron.",
        needs_app=False,
    ),
    # 5c) Activación de planes EN COLA (00:01 de Chile). CUBIERTO por el despachador
    #     `nocturno` (`box-crossfit-nocturno-prod`, `1 3 * * *`): suspendido en Render
    #     y fuera de `render.yaml` ⇒ registrado SIN `schedule`.
    Job(
        name="box-crossfit-activar-planes-prod",
        module="maintenance.activar_planes_en_cola",
        schedule=None,
        description="Activa las solicitudes `en_cola` cuyo plan actual ya no es usable.",
        needs_app=True,
    ),
    # 6-8) Retención de datos (B8) — TEST, en modo ENSAYO (`DRY_RUN=1`).
    #       Los 3 crons de TEST se ELIMINARON del blueprint (no tienen reemplazo: el
    #       despachador `retencion` apunta a PROD). Siguen registrados SIN `schedule`
    #       sólo para conservar el contrato del módulo; están SUSPENDIDOS en Render.
    Job(
        name="box-crossfit-retencion-archivar",
        module="maintenance.retencion_cloud",
        schedule=None,
        description="Retención TEST: archiva asistencias y reservas de más de 5 años.",
        needs_app=False,
    ),
    Job(
        name="box-crossfit-retencion-auditoria",
        module="maintenance.retencion_cloud",
        schedule=None,
        description="Retención TEST: TTL de auditoría (2 años).",
        needs_app=False,
    ),
    Job(
        name="box-crossfit-retencion-anonimizar",
        module="maintenance.retencion_cloud",
        schedule=None,
        description="Retención TEST: anonimiza bajas de más de 12 meses (IRREVERSIBLE).",
        needs_app=False,
    ),
    # 9-11) Retención de datos (B8) — PROD, en modo ENSAYO (`DRY_RUN=1`).
    #       Los 3 CUBIERTOS por el despachador `retencion` (`box-crossfit-retencion-prod`,
    #       `0 17 4,5,6 * *`): suspendidos en Render y fuera de `render.yaml` ⇒
    #       registrados SIN `schedule`.
    Job(
        name="box-crossfit-retencion-archivar-prod",
        module="maintenance.retencion_cloud",
        schedule=None,
        description="Retención PROD: archiva asistencias y reservas de más de 5 años.",
        needs_app=False,
    ),
    Job(
        name="box-crossfit-retencion-auditoria-prod",
        module="maintenance.retencion_cloud",
        schedule=None,
        description="Retención PROD: TTL de auditoría (2 años).",
        needs_app=False,
    ),
    Job(
        name="box-crossfit-retencion-anonimizar-prod",
        module="maintenance.retencion_cloud",
        schedule=None,
        description="Retención PROD: anonimiza bajas de más de 12 meses (IRREVERSIBLE).",
        needs_app=False,
    ),
    # 12) Bajas PROGRAMADAS (migración 097): la baja se aplica al vencer el último
    #     día pagado. CUBIERTO por el despachador `nocturno`
    #     (`box-crossfit-nocturno-prod`, `1 3 * * *`): suspendido en Render y fuera de
    #     `render.yaml` ⇒ registrado SIN `schedule`.
    Job(
        name="box-crossfit-bajas-programadas-prod",
        module="maintenance.ejecutar_bajas_programadas",
        schedule=None,
        description="Aplica las bajas programadas cuyo último día pagado ya pasó.",
        needs_app=True,
    ),
    # 13) Reconciliación de renovaciones de cobros recurrentes de MP.
    #     ⚠️ COBRO RECURRENTE, NO HABILITAR SIN AUTORIZACIÓN DE JEBBUS (2026-12-18).
    #     Los 4 crons de cobro recurrente quedaron SUSPENDIDOS y NO entran al
    #     despachador. Este job se sacó del blueprint activo (`render.yaml`) y se
    #     registra SIN `schedule` a propósito: un sync del Blueprint no puede
    #     volver a encenderlo. La configuración exacta de los 4, para recrearlos
    #     sólo con autorización, está en docs/CRON_JOBS_RENDER.md §11.
    Job(
        name="box-crossfit-reconciliar-renovaciones-prod",
        module="maintenance.reconciliar_renovaciones_mp",
        schedule=None,
        description="Reintenta las renovaciones MP con `renovacion_aplicada=false`.",
        needs_app=True,
    ),
    # 14) Vencidos a DIARIO: `marcar_plan_vencido` sólo corría dentro de
    #     `mantenimiento_cloud` (días 1 y 15), así que una suscripción que vencía un
    #     día 2 seguía `activo` —con acceso— hasta el 15. CUBIERTO por el despachador
    #     `nocturno` (`box-crossfit-nocturno-prod`, `1 3 * * *`): suspendido en Render
    #     y fuera de `render.yaml` ⇒ registrado SIN `schedule`.
    Job(
        name="box-crossfit-marcar-vencidos-prod",
        module="maintenance.marcar_plan_vencido",
        schedule=None,
        description="Marca 'vencido' las suscripciones activas cuyo último día pasó.",
        needs_app=True,
    ),
    # 15) Pendientes de Mercado Pago que quedaron sin activar (punto B de la
    #     auditoría): ocupan el índice único 082 y bloquean al alumno para volver a
    #     contratar ese plan (409 "en proceso" en el alta y en el alta manual).
    #     ⚠️ COBRO RECURRENTE, NO HABILITAR SIN AUTORIZACIÓN DE JEBBUS (2026-12-18).
    #     Sigue SUSPENDIDO y sin cron. Configuración exacta para recrearlo:
    #     docs/CRON_JOBS_RENDER.md §11.
    Job(
        name="box-crossfit-cerrar-pendientes-prod",
        module="maintenance.cerrar_pendientes_por_silencio",
        schedule=None,
        description=("Cierra las suscripciones 'pendiente' de más de 7 días que MP "
                     "canceló o pausó."),
        needs_app=True,
    ),
    # 16) Cobros automáticos APROBADOS en MP sin fila en `pagos` (punto A de la
    #     auditoría): webhook perdido. SÓLO DETECTA Y REPORTA (no escribe nada).
    #     ⚠️ COBRO RECURRENTE, NO HABILITAR SIN AUTORIZACIÓN DE JEBBUS (2026-12-18).
    #     Sigue SUSPENDIDO y sin cron. Configuración exacta para recrearlo:
    #     docs/CRON_JOBS_RENDER.md §11.
    Job(
        name="box-crossfit-conciliar-cobros-mp-prod",
        module="maintenance.conciliar_cobros_mp",
        schedule=None,
        description=("Detecta cobros aprobados en MP que la base no registró "
                     "(webhook perdido)."),
        needs_app=True,
    ),
    # 17) Cobros automáticos que quedaron `en_proceso` (MP avisó `processed` sin el
    #     objeto de pago): tras 24 h se re-consulta MP y se resuelve (el aprobado
    #     entra por `procesar_cobro`).
    #     ⚠️ COBRO RECURRENTE, NO HABILITAR SIN AUTORIZACIÓN DE JEBBUS (2026-12-18).
    #     Sigue SUSPENDIDO y sin cron. Configuración exacta para recrearlo:
    #     docs/CRON_JOBS_RENDER.md §11.
    Job(
        name="box-crossfit-resolver-cobros-en-proceso-prod",
        module="maintenance.resolver_cobros_en_proceso",
        schedule=None,
        description=("Resuelve los cobros 'en_proceso' re-consultando MP a las 24 h."),
        needs_app=True,
    ),
    # 18) Suscripciones `pendiente` ATASCADAS (punto B2 de la auditoría): las que MP
    #     nunca cerró no las toca `cerrar_pendientes_por_silencio` y nadie las mira:
    #     el alumno no tiene acceso, el box no cobra y la fila bloquea el alta (índice
    #     único 082). SÓLO AVISA al admin del box (campana del panel, una vez por
    #     suscripción): no cambia estados y no habla con Mercado Pago.
    #     CUBIERTO por el despachador `nocturno` (`box-crossfit-nocturno-prod`,
    #     `1 3 * * *`): suspendido en Render y fuera de `render.yaml` ⇒ registrado
    #     SIN `schedule`.
    Job(
        name="box-crossfit-avisar-suscripciones-atascadas-prod",
        module="maintenance.avisar_suscripciones_atascadas",
        schedule=None,
        description=("Avisa al admin de las suscripciones 'pendiente' de más de 7 días "
                     "que MP no cerró."),
        needs_app=True,
    ),
    # 19) Recarga de ciclos de planes EXTENDIDOS (trimestral/semestral/anual):
    #     cada 30 días reinicia las clases del ciclo y avanza la próxima recarga.
    #     Idempotente y aislado por suscripción (FOR UPDATE SKIP LOCKED).
    #     CUBIERTO por el despachador `nocturno` (`box-crossfit-nocturno-prod`,
    #     `1 3 * * *`): suspendido en Render y fuera de `render.yaml` ⇒ registrado
    #     SIN `schedule`.
    Job(
        name="box-crossfit-recargar-planes-prod",
        module="maintenance.recargar_planes_extendidos",
        schedule=None,
        description=("Recarga las clases del nuevo ciclo de los planes extendidos "
                     "y avanza proxima_recarga."),
        needs_app=True,
    ),
    # 19b) Reconciliación de pagos de Mercado Pago: con `--aplicar` RESCATA los
    #      pagos ABIERTOS aprobados en MP (webhook perdido) y AVISA a los admins
    #      de los pagos cerrados no aplicados (expirado/rechazado/cancelado) de
    #      los últimos 3 días.
    #      CUBIERTO por el despachador `nocturno` (`box-crossfit-nocturno-prod`,
    #      `1 3 * * *`): se registra SIN `schedule` (sin cron propio en Render).
    Job(
        name="box-crossfit-reconciliar-pagos-prod",
        module="maintenance.reconciliar_pagos",
        schedule=None,
        description=("Reconcilia los pagos abiertos aprobados en MP y avisa de "
                     "los cerrados que el sistema no aplicó (últimos 3 días)."),
        needs_app=True,
    ),
    # 20-22) DESPACHADOR (2026-12-18): agrupa en TRES Cron Jobs las tareas que
    #     corren en la misma franja y con las mismas credenciales (antes eran 12
    #     servicios sueltos). El módulo es `maintenance.despachador`; el grupo va
    #     como argumento en el `dockerCommand` de `render.yaml`
    #     (`python -m maintenance.despachador <nocturno|ops|retencion>`).
    #     El despachador NO cambia el comportamiento de las tareas: las invoca en
    #     orden, aísla los errores y decide por DÍA DE CHILE (America/Santiago).
    #
    #     PASO 2 (2026-12-18): `render.yaml` ya declara estos 3 servicios con su
    #     `schedule` y los crons viejos que reemplazan quedaron SUSPENDIDOS en el
    #     panel y fuera del blueprint (siguen acá registrados SIN `schedule`, no se
    #     borraron). Estos 3 son los únicos crons programados, junto con el watchdog
    #     y `box-crossfit-expirar-pendientes`.
    Job(
        name="box-crossfit-nocturno-prod",
        module="maintenance.despachador",
        schedule="1 3 * * *",                   # 00:01 CLT (UTC-3) — diario
        description=("Nocturno (00:01 CLT): planes en cola, vencidos, recarga de "
                     "extendidos, bajas programadas y aviso de atascadas."),
        needs_app=True,
    ),
    Job(
        name="box-crossfit-ops-diario",
        module="maintenance.despachador",
        schedule="0 6 * * *",                   # 03:00 CLT — diario (chile), días 1/15 y día 1
        description=("Ops diario (03:00 CLT): backup R2, KPIs/ML, mantenimiento "
                     "(días 1 y 15) y restore drill (día 1)."),
        needs_app=False,
    ),
    Job(
        name="box-crossfit-retencion-prod",
        module="maintenance.despachador",
        schedule="0 17 4,5,6 * *",              # 14:00 CLT (13:00 en invierno)
        description=("Retención PROD: día 4 archiva, día 5 auditoría y día 6 "
                     "anonimiza (DRY_RUN=1 fijo)."),
        needs_app=False,
    ),
)


def por_nombre(name: str) -> Job:
    """El job con ese nombre (nombre de servicio de Render). `KeyError` si no existe."""
    for job in JOBS:
        if job.name == name:
            return job
    raise KeyError(f"no hay ningún job registrado con name={name!r}")


def por_modulo(module: str) -> tuple[Job, ...]:
    """Jobs que corren ese módulo (`retencion_cloud` tiene 6, uno por cron;
    `despachador` tiene 3, uno por grupo)."""
    return tuple(job for job in JOBS if job.module == module)


def modulos() -> tuple[str, ...]:
    """Módulos únicos del registro (lo que el smoke test del build importa)."""
    vistos: list[str] = []
    for job in JOBS:
        if job.module not in vistos:
            vistos.append(job.module)
    return tuple(vistos)


def programados() -> tuple[Job, ...]:
    """Jobs que SÍ tienen cron en `render.yaml`."""
    return tuple(job for job in JOBS if job.programado)


def imprimir(salida=print) -> None:
    """Imprime el registro como tabla (lo usa el `CMD` de la imagen única)."""
    salida(f"{'NAME':45} {'SCHEDULE (UTC)':16} APP  MODULE")
    for job in JOBS:
        cron = job.schedule or "(no programado)"
        app = "sí" if job.needs_app else "no"
        salida(f"{job.name:45} {cron:16} {app:3}  {job.module}")


def main(argv=None) -> int:
    """CLI del registro: sólo informa (no ejecuta ningún job ni toca la base)."""
    parser = argparse.ArgumentParser(
        description="Registro central de los jobs de mantenimiento (sólo lectura).")
    parser.add_argument("--list", action="store_true",
                        help="imprime el registro (default)")
    parser.parse_args(argv)
    imprimir()
    return 0


if __name__ == "__main__":
    sys.exit(main())

