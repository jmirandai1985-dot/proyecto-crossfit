"""Despachador de Cron Jobs agrupados por franja horaria (nocturno, ops, retención).

POR QUÉ EXISTE
--------------
Cada Cron Job de Render es un servicio `type: cron` facturado (US$1/mes de piso),
con su propio `dockerCommand`, su `schedule` y sus propios env groups. Las tareas
que hacen falta en la MISMA franja horaria y con las MISMAS credenciales se
agrupan en UN solo servicio que las ejecuta en orden, una tras otra:

  * `nocturno`   — `1 3 * * *` UTC (00:01 CLT): activa los planes en cola, marca
                   los vencidos, recarga los planes extendidos, aplica las bajas
                   programadas, avisa las suscripciones atascadas, reconcilia los
                   pagos abiertos aprobados en MP (con `--aplicar`) y avisa de
                   los cerrados que el sistema no aplicó.
  * `ops`        — `0 6 * * *` UTC (03:00 CLT): backup a R2, KPIs/ML,
                   mantenimiento PROD (sólo días 1 y 15 de Chile) y restore drill
                   (sólo el día 1 de Chile).
  * `retencion`  — `0 17 4,5,6 * *` UTC: día 4 de Chile archiva, día 5 auditoría
                   y día 6 anonimiza (`retencion_cloud`), siempre con `DRY_RUN=1`
                   fijado en el servicio.

El despachador NO cambia el comportamiento de los módulos: sólo los invoca en el
orden de la tabla `GRUPOS` (el mismo orden en que corrían como crons sueltos).

QUÉ GARANTIZA (y qué NO hace)
-----------------------------
  * **Aislamiento**: cada tarea se importa de forma PEREZOZA dentro de su propio
    `try/except`. Una tarea falla si lanza una excepción, devuelve `False` o
    devuelve un entero distinto de 0 (el contrato de `maintenance/jobs.py`).
    El despachador NUNCA se detiene por el fallo de una tarea: sigue con las
    siguientes. Exit 0 sólo si TODAS salieron bien; exit 1 si alguna falló (con
    el resumen de las fallidas); exit 2 si el grupo no existe o el uso es inválido.
  * **Sin fastapi**: sólo stdlib (`zoneinfo` incluido) ⇒ importa con la imagen
    `backend/Dockerfile.jobs`, que no instala fastapi/starlette/uvicorn.
  * **Día de Chile**: las condiciones por día usan `America/Santiago` (zoneinfo),
    NO la fecha UTC. La imagen trae `tzdata` por apt ⇒ `/usr/share/zoneinfo` existe.
  * **Entorno intacto**: se guarda `sys.argv` antes de cada tarea y se restaura en
    el `finally` (las tareas que leen argumentos de `sys.argv`, como
    `retencion_cloud archivar`, reciben SUS argumentos). Tampoco se toca
    `os.environ` (ni `DRY_RUN`) entre tareas: si una tarea modifica el entorno, se
    restaura al terminar.
  * **Log de inicio, fin y duración por tarea**, sin imprimir secretos: el detalle
    de un error pasa por `_sanear`, que tapa `://usuario:clave@`.

USO (lo fija `dockerCommand` en `render.yaml`)
----------------------------------------------
    python -m maintenance.despachador nocturno
    python -m maintenance.despachador ops
    python -m maintenance.despachador retencion

Exit codes: 0 = todas las tareas ejecutadas salieron bien (las omitidas por día de
Chile no cuentan como falla) · 1 = al menos una tarea falló · 2 = uso inválido
(grupo desconocido, sin grupo o con argumentos de más).
"""
import importlib
import os
import re
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime
from typing import Callable, Optional, Sequence
from zoneinfo import ZoneInfo

# Chile continental: UTC-4 en invierno y UTC-3 con horario de verano (DST).
ZONA_CHILE = ZoneInfo("America/Santiago")

EXIT_OK = 0
EXIT_FALLO = 1
EXIT_USO = 2


@dataclass(frozen=True)
class Tarea:
    """Una tarea del despachador: módulo `python -m`, argumentos y condición por día.

    `dias_chile=None` ⇒ corre todos los días. Con una tupla, corre SÓLO si el día
    del mes en Chile (zona `America/Santiago`) está en esa tupla; si no, se omite
    (no es falla) y queda registrado en el log.
    """

    etiqueta: str
    modulo: str
    args: tuple = ()
    dias_chile: Optional[tuple] = None

    @property
    def comando(self) -> str:
        """`maintenance.retencion_cloud archivar` (para el log)."""
        return " ".join((self.modulo, *self.args))


# ── Los grupos (orden de ejecución = orden de la tupla) ───────────────────────
# `nocturno` = `1 3 * * *` (UTC) · `ops` = `0 6 * * *` (UTC) ·
# `retencion` = `0 17 4,5,6 * *` (UTC). El `schedule` vive en
# `maintenance/jobs.py` (fuente de verdad del par nombre ↔ horario) y en
# `render.yaml`; acá sólo se define QUÉ corre cada grupo y en qué orden.
GRUPOS: dict = {
    "nocturno": (
        Tarea("activar planes en cola", "maintenance.activar_planes_en_cola"),
        Tarea("marcar planes vencidos", "maintenance.marcar_plan_vencido"),
        Tarea("recargar planes extendidos", "maintenance.recargar_planes_extendidos"),
        Tarea("ejecutar bajas programadas", "maintenance.ejecutar_bajas_programadas"),
        Tarea("avisar suscripciones atascadas", "maintenance.avisar_suscripciones_atascadas"),
        # Reconciliación de pagos MP con `--aplicar`: rescata los pagos ABIERTOS
        # aprobados en MP (webhook perdido) y además avisa a los admins de los
        # cerrados no aplicados (últimos 3 días).
        Tarea("reconciliar pagos MP", "maintenance.reconciliar_pagos",
              args=("--aplicar",)),
    ),
    "ops": (
        Tarea("backup a R2", "maintenance.backup_cloud"),
        Tarea("KPIs y ML", "maintenance.kpis_cloud"),
        # Días 1 y 15 de Chile (igual que el cron suelto `0 8 1,15 * *`).
        Tarea("mantenimiento PROD", "maintenance.mantenimiento_cloud",
              dias_chile=(1, 15)),
        # Día 1 de Chile (igual que el cron suelto `0 13 1 * *`).
        Tarea("restore drill", "maintenance.restore_drill", dias_chile=(1,)),
    ),
    "retencion": (
        Tarea("retencion archivar", "maintenance.retencion_cloud",
              args=("archivar",), dias_chile=(4,)),
        Tarea("retencion auditoria", "maintenance.retencion_cloud",
              args=("auditoria",), dias_chile=(5,)),
        Tarea("retencion anonimizar", "maintenance.retencion_cloud",
              args=("anonimizar",), dias_chile=(6,)),
    ),
}

GRUPOS_ORDEN = ("nocturno", "ops", "retencion")


def _sanear(texto: str) -> str:
    """Tapa credenciales embebidas en URLs (`://usuario:clave@` → `://***@`)."""
    return re.sub(r"://[^/@\s]+@", "://***@", str(texto))


def _ahora_chile(ahora: Optional[datetime] = None) -> datetime:
    """Momento en hora de Chile. Un `datetime` naive se interpreta como hora de Chile."""
    if ahora is None:
        return datetime.now(ZONA_CHILE)
    if ahora.tzinfo is None:
        return ahora.replace(tzinfo=ZONA_CHILE)
    return ahora.astimezone(ZONA_CHILE)


def _cargar_modulo(nombre: str):
    """Import perezoso del módulo de la tarea (lo mockean los tests unitarios)."""
    return importlib.import_module(nombre)


def _resultado_ok(resultado) -> tuple:
    """Traduce el retorno de `main()` a (ok, detalle).

    Falla si devuelve `False` o un entero distinto de 0. `0`, `None`, `True` y el
    resto de los valores no son falla (el contrato de `jobs.py` pide `int`, pero
    un `main()` sin `return` no se castiga como error).
    """
    if resultado is False:
        return False, "devolvio False"
    if isinstance(resultado, int) and not isinstance(resultado, bool) and resultado != 0:
        return False, f"exit {resultado}"
    return True, ""


def _system_exit_ok(code) -> tuple:
    """`SystemExit` de una tarea: código 0/None = éxito; otro = falla."""
    if code is None or code == 0:
        return True, ""
    if isinstance(code, int):
        return False, f"SystemExit({code})"
    return False, f"SystemExit({_sanear(code)})"


def ejecutar_tarea(tarea: Tarea, log: Callable = print) -> tuple:
    """Ejecuta UNA tarea aislada: import perezoso, `sys.argv` propio y entorno a salvo.

    Devuelve `(ok, detalle)`. Nunca propaga una excepción de la tarea (salvo
    `KeyboardInterrupt`), así el despachador sigue con las siguientes.
    """
    argv_previo = list(sys.argv)
    entorno_previo = dict(os.environ)
    inicio = time.monotonic()
    log(f"[despachador]   inicio  {tarea.etiqueta} · {tarea.comando}")
    ok, detalle = False, ""
    try:
        # La tarea ve SUS argumentos como si se hubiera invocado con `python -m`.
        sys.argv = [f"maintenance.despachador:{tarea.modulo}", *tarea.args]
        modulo = _cargar_modulo(tarea.modulo)
        main = getattr(modulo, "main", None)
        if not callable(main):
            ok, detalle = False, "el modulo no expone main()"
        else:
            ok, detalle = _resultado_ok(main())
    except SystemExit as e:                 # un main() que llame sys.exit()
        ok, detalle = _system_exit_ok(e.code)
    except Exception as e:                  # noqa: BLE001 (aislamiento de la tarea)
        ok, detalle = False, f"{type(e).__name__}: {e}"
    finally:
        sys.argv = argv_previo
        # `no altera DRY_RUN ni el entorno entre tareas`: si la tarea tocó
        # `os.environ` (p. ej. normalizar una URL), se restaura tal cual estaba.
        if dict(os.environ) != entorno_previo:
            os.environ.clear()
            os.environ.update(entorno_previo)
    duracion = time.monotonic() - inicio
    estado = "ok" if ok else "FALLO"
    sufijo = f" · {_sanear(detalle)}" if detalle else ""
    log(f"[despachador]   fin     {tarea.etiqueta} · {estado} · {duracion:.2f}s{sufijo}")
    return ok, detalle


def despachar_tareas(tareas: Sequence, fecha_chile: date,
                     log: Callable = print) -> int:
    """Corre las tareas en orden aplicando la condición por día de Chile.

    Devuelve `EXIT_OK` si todas las tareas EJECUTADAS salieron bien (las omitidas
    por día no son falla) y `EXIT_FALLO` si alguna falló.
    """
    log(f"[despachador] === {fecha_chile.isoformat()} (America/Santiago) · "
        f"{len(tareas)} tarea(s) en el grupo ===")
    fallidas = []
    omitidas = 0
    for tarea in tareas:
        if tarea.dias_chile is not None and fecha_chile.day not in tarea.dias_chile:
            omitidas += 1
            dias = ", ".join(str(d) for d in tarea.dias_chile)
            log(f"[despachador]   omitida {tarea.etiqueta} · dia de Chile = "
                f"{fecha_chile.day} (solo corre los dias {dias})")
            continue
        ok, detalle = ejecutar_tarea(tarea, log=log)
        if not ok:
            fallidas.append((tarea, detalle))
    ejecutadas = len(tareas) - omitidas
    ok_count = ejecutadas - len(fallidas)
    log(f"[despachador] fin del grupo: {ok_count} ok · {omitidas} omitida(s) · "
        f"{len(fallidas)} fallida(s) de {len(tareas)} tarea(s)")
    if fallidas:
        resumen = "; ".join(f"{t.etiqueta} [{t.comando}] → {_sanear(d)}"
                            for t, d in fallidas)
        log(f"[despachador] FALLIDAS: {resumen}")
        return EXIT_FALLO
    return EXIT_OK


def despachar(grupo: str, ahora: Optional[datetime] = None,
              log: Callable = print) -> int:
    """Despacha un grupo (`nocturno` | `ops` | `retencion`). `EXIT_USO` si no existe."""
    tareas = GRUPOS.get(grupo)
    if tareas is None:
        log(f"[despachador] grupo desconocido: {grupo!r} · "
            f"grupos validos: {', '.join(GRUPOS_ORDEN)}")
        return EXIT_USO
    momento = _ahora_chile(ahora)
    log(f"[despachador] === grupo '{grupo}' · "
        f"{momento.strftime('%Y-%m-%d %H:%M:%S %Z')} ===")
    return despachar_tareas(tareas, momento.date(), log=log)


def main(argv=None) -> int:
    """CLI: `python -m maintenance.despachador <nocturno|ops|retencion>`."""
    args = list(sys.argv[1:] if argv is None else argv)
    uso = f"uso: python -m maintenance.despachador {{{' | '.join(GRUPOS_ORDEN)}}}"

    if len(args) != 1:
        print(uso, file=sys.stderr)
        if not args:
            print("falta el grupo a ejecutar", file=sys.stderr)
        else:
            print(f"se esperaba 1 grupo y llegaron {len(args)}: {args!r}",
                  file=sys.stderr)
        return EXIT_USO
    grupo = args[0]
    if grupo not in GRUPOS:
        print(uso, file=sys.stderr)
        print(f"grupo desconocido: {grupo!r}", file=sys.stderr)
        print(f"grupos validos: {', '.join(GRUPOS_ORDEN)}", file=sys.stderr)
        return EXIT_USO
    return despachar(grupo)


if __name__ == "__main__":
    sys.exit(main())
