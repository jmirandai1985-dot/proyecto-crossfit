"""Limpieza FASE 1 de los datos ficticios: ensayo en una rama de Neon o en PROD.

Qué hace (y qué NO hace)
────────────────────────
Esta fase trabaja en DOS destinos, cada uno con su URL y su modo:

  * `--destino branch` (por defecto histórico): sólo se conecta a la rama de Neon
    declarada en `LIMPIEZA_BRANCH_URL`, que no puede ser PROD ni TEST. Es donde se
    ensaya todo.
  * `--destino prod`: la rama `production`, leída SOLO de `LIMPIEZA_PROD_URL`
    (nunca se imprime). Acepta dos modos y nada más: `--simular-transaccion`
    (dry-run con ROLLBACK, sin confirmación) y `--aplicar --confirmar
    "APLICAR PROD" --respaldo <ruta.dump>`. Cualquier otro uso aborta con 2.

Por defecto hace un dry-run (cuenta y reporta sin borrar). Con
`--simular-transaccion` ejecuta el UPDATE de KEEP y los DELETE dentro de UNA
transacción y termina siempre con ROLLBACK: sirve para medir los conteos reales
y comprobar el orden de las FK, pero no persiste nada.

Con `--aplicar` (frase `"APLICAR RAMA"` en branch, `"APLICAR PROD"` en prod)
ejecuta ESE MISMO plan en UNA transacción y verifica la integridad DENTRO de ella,
después de los DELETE/UPDATE y ANTES del COMMIT: sólo si todo cuadra confirma; si
algo falla hace ROLLBACK y sale con 9, así que nunca se persiste un estado
inconsistente. Sin la frase exacta aborta antes de conectarse; en prod además
exige `--respaldo` verificable con `pg_restore --list` (código 10).

La verificación compara los conteos contra los medidos al INICIO de la misma
ejecución (`candidatos_boxmagic` antes vs después, KEEP, protegidos, referencias
colgantes y Fanny). `CANDIDATOS_BOXMAGIC_ESPERADOS` es sólo una referencia
informativa de la rama de ensayo: no aborta nunca. Si una corrida real necesita un
total exacto, se pasa `--candidatos-esperados N` y sólo entonces se valida.

Reglas de selección:
  * seed: correos de la allowlist (rol alumno) + resto: tenant 1 que NO es KEEP,
    NO está protegido y NO está en la allowlist. El resto puede tener cualquier
    rol; la guarda de rol sigue vigente SÓLO para el seed.
  * KEEP_EMAILS (4 cuentas) y protegidos nunca se borran; las KEEP se marcan
    `es_prueba=true` dentro de la misma transacción.
  * El paso de colgantes tolera que `transacciones_financieras.id=2593` exista o
    no (en la rama se borró a mano): proyecta y borra lo que haya, 48 o 47, y
    2593 no se agrega a ninguna lista. En PROD tampoco hay código que la borre o
    la conserve por id: manda la misma regla de `referencia_tipo='suscripcion'`.

Reglas duras (fail-closed):
  * `--destino prod` sin `--simular-transaccion` ni `--aplicar` aborta con 2.
  * Sin `LIMPIEZA_BRANCH_URL` (branch) o `LIMPIEZA_PROD_URL` (prod) aborta con 2.
  * La URL de PROD debe empezar por `postgresql://` y su endpoint tiene que ser
    EXACTAMENTE `PROD_HOST_ESPERADO`; la rama `ep-shiny-night-aroj5u0g`, TEST y
    los retirados se rechazan con 2.
  * `--aplicar` sin la frase exacta del destino aborta con 8.
  * `--aplicar` en prod sin respaldo verificable (`pg_restore --list`) aborta
    con 10, antes de leer la URL y de conectarse.
  * La URL de la rama no puede contener el endpoint de PROD, el de TEST ni uno
    retirado (se comparan contra las constantes de `app.core.config`).
  * Sólo `--aplicar` confirmado persiste cambios (un único COMMIT). El dry-run y
    la simulación terminan siempre en ROLLBACK.

Códigos de salida:
  0 OK · 2 configuración/guard · 3 protegido/allowlist/rol
  4 error inesperado · 5 conteos fuera de umbral · 6 colgantes · 7 referencias
  8 confirmación de --aplicar faltante/incorrecta · 9 verificación de integridad
  10 respaldo de PROD faltante, inexistente o no verificable

Uso (desde la raíz del repo):
    py -3.12 backend/scripts/limpieza_prod_ficticios.py --destino branch --dry-run
    py -3.12 backend/scripts/limpieza_prod_ficticios.py --destino branch \\
        --simular-transaccion --manifest limpieza_ficticios.csv
    py -3.12 backend/scripts/limpieza_prod_ficticios.py --destino branch \
        --aplicar --confirmar "APLICAR RAMA"
    py -3.12 backend/scripts/limpieza_prod_ficticios.py --destino prod \
        --simular-transaccion
    py -3.12 backend/scripts/limpieza_prod_ficticios.py --destino prod \
        --aplicar --confirmar "APLICAR PROD" --respaldo RUTA.dump
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import importlib
import os
import re
import subprocess
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

with contextlib.suppress(AttributeError, OSError):
    # Consola de Windows: evita cp1252 al pipear la salida.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BACKEND_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = BACKEND_DIR / "scripts"
for _ruta in (str(BACKEND_DIR), str(SCRIPTS_DIR)):
    if _ruta not in sys.path:
        sys.path.insert(0, _ruta)

# Fuente ÚNICA de las cuentas permanentes del instituto (mismo módulo que usan
# los demás scripts de limpieza). Importarlo no abre conexiones.
from cuentas_instituto import CUENTAS_INSTITUTO

# ── Configuración de la limpieza ────────────────────────────────────────────
TENANT_ID = 1
# Misma marca que `seed_anual_prod.MARCA_TS` (constante del seed, no `now()`).
MARCA_TS = datetime(2026, 10, 2, 4, 17, 3, 123456, tzinfo=UTC)
MARCAS_TRANSACCION = ("DEMOPROD%", "DEMOPRODANUAL%", "MLSEED%")
MAX_USUARIOS_DEFECTO = 700

# Variables de entorno con las URLs. Sólo se leen; NUNCA se imprimen ni se
# escriben en logs o manifiestos.
VARIABLE_URL_RAMA = "LIMPIEZA_BRANCH_URL"
VARIABLE_URL_PROD = "LIMPIEZA_PROD_URL"

# Frase exacta que habilita el borrado real (`--aplicar`), por destino. Sin ella
# no hay red.
CONFIRMAR_APLICAR = "APLICAR RAMA"
CONFIRMAR_APLICAR_PROD = "APLICAR PROD"

# Endpoint DIRECTO de la rama `production` (mismo valor que
# `app.core.config.PROD_BRANCH_ID`). Es el ÚNICO host aceptado en modo prod.
PROD_HOST_ESPERADO = "ep-bitter-field-armkhpzr"
# Rama de limpieza: jamás puede usarse como destino prod.
PROD_HOST_PROHIBIDO = "ep-shiny-night-aroj5u0g"
# Tiempo máximo de `pg_restore --list` al validar el respaldo.
TIMEOUT_PG_RESTORE = 120

# Paso de colgantes: la rama tenía 48 transacciones de suscripción sin respaldo.
# `transacciones_financieras.id=2593` se borró a mano, así que 47 también es un
# conteo válido. El id NO entra en ninguna lista de borrado: sólo se reporta la
# tolerancia y el guard 6 sigue comparando contra lo proyectado en esta corrida.
TRANSACCIONES_COLGANTES_ESPERADAS = 48
TRANSACCION_BORRADA_MANUAL = 2593
# Tras el paso de colgantes lo borrable es uno menos (nunca se proyecta 2593).
TRANSACCIONES_COLGANTES_MINIMAS = TRANSACCIONES_COLGANTES_ESPERADAS - 1

# Conteos de referencia de la rama de ensayo. KEEP y protegidos son guardas duras;
# el padrón NO: en PROD es otro (129) y sólo se compara antes vs después, o contra
# `--candidatos-esperados` cuando se pasa explícitamente.
KEEP_ESPERADAS = 4
PROTEGIDOS_ESPERADOS = 9
CANDIDATOS_BOXMAGIC_ESPERADOS = 716
# Fanny (cuenta KEEP): su pago y su transacción de solicitud de plan son intocables.
FANNY_USUARIO_ID = 9
FANNY_CORREO = "jesussport2022@gmail.com"
FANNY_PAGO_ID = 30
FANNY_TRANSACCION_ID = 2643
FANNY_REFERENCIA_TIPO = "solicitud_plan"

# Tablas que en una fase posterior se vaciarán COMPLETAS. En esta fase sólo se
# reporta cuántas filas tiene cada una: no se vacía ninguna.
TABLAS_VACIADO_COMPLETO = (
    "daily_kpis",
    "monthly_kpis",
    "predictions_churn",
    "predictions_forecast",
    "segmentacion_alumnos",
    "ml_modelos",
)

# Allowlist EXACTA de correos ficticios. Cualquier correo que no calce no se
# toca; si por un bug llegara a la selección, el guard aborta con código 3.
PATRONES_ALLOWLIST = (
    re.compile(r"^demo\.prod\.[^@\s]+@example\.com$", re.IGNORECASE),
    re.compile(r"^ml\.seed\.[^@\s]+@test\.local$", re.IGNORECASE),
    re.compile(r"^seed\.[^@\s]+@urbanbox\.test$", re.IGNORECASE),
    re.compile(r"^[^@\s]+@load\.test$", re.IGNORECASE),
)

# Protegidos además de las cuentas del instituto. Para Gmail se normaliza el
# alias: se quitan los puntos del local y se ignora todo lo que va desde el
# primer `+`, así cualquier alias (+alumno, +coach, …) sigue protegido.
PROTEGIDOS_GMAIL = (
    "perez.patricio89@gmail.com",
    "sebamedina2022@gmail.com",
)

# Cuentas que se CONSERVAN y se marcan es_prueba=true. Exactamente estas 4:
# no entran en la regla "resto" ni en la lista de borrado.
KEEP_EMAILS = (
    "jesusmiranda26@gmail.com",
    "jmirandai1985@gmail.com",
    "jesussport2022@gmail.com",
    "jesusmirandaiturriaga@gmail.com",
)

# Orden de borrado (hijos → padres). Es el invariante del script: cambiar el
# orden puede romper una FK NO ACTION o dejar filas huérfanas.
ORDEN_TABLAS = (
    "notificaciones",
    "notificaciones_enviadas",
    "solicitudes_planes",
    "asistencias",
    "reservas",
    "cobertura_emergencia",
    "hitos_alumno",
    "historial_rm",
    "wod_resultados",
    "beneficios",
    "creditos_referido",
    "premios_tramo_ciclo",
    "promociones_referidos_detectadas",
    "referidos_aplicados",
    "codigos_referido",
    "invitaciones",
    "avisos_marketing",
    "pagos_eventos",
    "pagos",
    "pedidos",
    "suspensiones_plan",
    "suscripciones",
    "promociones_recuperacion",
    "retencion_alumnos",
    "churn_gestion",
    "predictions_churn",
    "segmentacion_alumnos",
    "password_reset_tokens",
    "auditoria",
    "usuarios",
    "transacciones_financieras",
    "clases",
)

# Única tabla que el borrado de usuarios elimina por CASCADE y que no tiene un
# paso explícito (sólo aplica a coaches; el guard 3 impide coaches en el set).
TABLAS_CASCADA_SIN_PASO = ("coach_disciplinas",)

EXIT_OK = 0
EXIT_CONFIG = 2
EXIT_PROTEGIDO = 3
EXIT_INESPERADO = 4
EXIT_CONTEO = 5
EXIT_COLGANTES = 6
EXIT_REFERENCIAS = 7
EXIT_CONFIRMACION = 8
EXIT_VERIFICACION = 9
EXIT_RESPALDO = 10


class ErrorConfig(RuntimeError):
    """Falta configuración o la URL no es la rama permitida."""


class ErrorProtegido(RuntimeError):
    """El set incluye un correo protegido, uno fuera de allowlist o un rol no permitido."""


class ErrorConteo(RuntimeError):
    """Un conteo quedó fuera del umbral esperado."""


class ErrorColgantes(RuntimeError):
    """El paso de transacciones colgantes no borró exactamente lo proyectado."""


class ErrorReferencias(RuntimeError):
    """Quedaron referencias colgantes después de la simulación."""


class ErrorConfirmacion(RuntimeError):
    """`--aplicar` se pidió sin la frase exacta de `--confirmar`."""


class ErrorVerificacion(RuntimeError):
    """La verificación de integridad (antes del COMMIT) no cuadra con lo esperado."""


class ErrorRespaldo(RuntimeError):
    """El respaldo de PROD falta, no existe, está vacío o no se puede inspeccionar."""


# ══════════════════════════════════════════════════════════════════════════
#  PARTE PURA (los tests la ejercitan sin base de datos)
# ══════════════════════════════════════════════════════════════════════════
def normalizar_correo(correo) -> str:
    """Correo canónico para comparar: sin espacios y en minúsculas."""
    return str(correo or "").strip().lower()


def motivo_allowlist(correo) -> str:
    """Etiqueta legible del patrón de allowlist que acepta `correo`."""
    c = normalizar_correo(correo)
    for patron, etiqueta in zip(PATRONES_ALLOWLIST, (
        "demo.prod.%@example.com",
        "ml.seed.%@test.local",
        "seed.%@urbanbox.test",
        "%@load.test",
    )):
        if patron.match(c):
            return etiqueta
    return ""


def correo_en_allowlist(correo) -> bool:
    """True SOLO si el correo calza con uno de los cuatro patrones exactos."""
    c = normalizar_correo(correo)
    return bool(c) and any(p.match(c) for p in PATRONES_ALLOWLIST)


def _clave_proteccion(correo) -> str:
    """Clave de protección: Gmail sin puntos y sin alias `+…`; el resto exacto."""
    c = normalizar_correo(correo)
    if c.endswith("@gmail.com"):
        local = c[: -len("@gmail.com")].replace(".", "")
        return f"{local.split('+', 1)[0]}@gmail.com"
    return c


def correos_protegidos() -> frozenset:
    """Claves de TODOS los correos que ningún borrado puede tocar."""
    return frozenset(
        {_clave_proteccion(c) for c in CUENTAS_INSTITUTO}
        | {_clave_proteccion(c) for c in PROTEGIDOS_GMAIL}
    )


def es_correo_protegido(correo) -> bool:
    """True para cuentas del instituto y para los Gmail protegidos (con alias)."""
    if not correo:
        return False
    return _clave_proteccion(correo) in correos_protegidos()


def correos_protegidos_en(correos: Iterable[str]) -> list:
    """Subconjunto de `correos` que está protegido (en el orden recibido)."""
    return [c for c in correos or () if es_correo_protegido(c)]


def correos_fuera_de_allowlist(correos: Iterable[str]) -> list:
    """Subconjunto de `correos` que NO calza con la allowlist exacta."""
    return [c for c in correos or () if not correo_en_allowlist(c)]


KEEP_EMAILS_NORMALIZADOS = frozenset(normalizar_correo(c) for c in KEEP_EMAILS)


def es_keep_email(correo) -> bool:
    """True para las 4 cuentas KEEP (comparación por correo normalizado)."""
    return normalizar_correo(correo) in KEEP_EMAILS_NORMALIZADOS


def _valor_rol(rol) -> str:
    """Valor textual del rol (SQLAlchemy puede devolver el Enum miembro)."""
    return str(getattr(rol, "value", rol) or "").strip().lower()


def seleccionar_usuarios(filas: Sequence[dict], protegidos=None) -> list:
    """Filtra filas de `usuarios` por allowlist exacta, excluyendo protegidos.

    Recibe filas ya leídas de la base (dicts con id/correo/rol/created_at). La
    regla de negocio vive acá, no en el SQL, para que el dry-run, la simulación
    y los tests usen EXACTAMENTE el mismo criterio.
    """
    salida = []
    for fila in filas or ():
        correo = fila.get("correo")
        if not correo_en_allowlist(correo):
            continue
        if es_correo_protegido(correo):
            continue
        if es_keep_email(correo):
            continue
        if protegidos is not None and correo in protegidos:
            continue
        salida.append({
            "id": fila.get("id"),
            "correo": correo,
            "rol": _valor_rol(fila.get("rol")),
            "created_at": fila.get("created_at"),
            "motivo": motivo_allowlist(correo),
        })
    return salida


def seleccionar_keep(filas: Sequence[dict]) -> list:
    """Filas de las 4 cuentas KEEP (se conservan; se marcan es_prueba=true)."""
    salida = []
    for fila in filas or ():
        correo = fila.get("correo")
        if not es_keep_email(correo):
            continue
        salida.append({
            "id": fila.get("id"),
            "correo": correo,
            "rol": _valor_rol(fila.get("rol")),
            "created_at": fila.get("created_at"),
            "es_prueba": bool(fila.get("es_prueba")),
        })
    return salida


def seleccionar_resto(filas: Sequence[dict]) -> list:
    """Regla 'resto': NO KEEP, NO protegido y NO allowlist de seed.

    Puede incluir cualquier rol (alumno, coach, administrador). Es una excepción
    deliberada y ACOTADA a esta regla: la guarda de rol del seed sigue vigente.
    """
    salida = []
    for fila in filas or ():
        correo = fila.get("correo")
        if es_keep_email(correo):
            continue
        if es_correo_protegido(correo):
            continue
        if correo_en_allowlist(correo):
            continue
        salida.append({
            "id": fila.get("id"),
            "correo": correo,
            "rol": _valor_rol(fila.get("rol")),
            "created_at": fila.get("created_at"),
            "motivo": "resto (fuera de allowlist/KEEP/protegidos)",
        })
    return salida


def seleccionar_protegidos(filas: Sequence[dict]) -> list:
    """Filas protegidas (cuentas del instituto + Pato/Sebastián y alias)."""
    salida = []
    for fila in filas or ():
        if not es_correo_protegido(fila.get("correo")):
            continue
        salida.append({
            "id": fila.get("id"),
            "correo": fila.get("correo"),
            "rol": _valor_rol(fila.get("rol")),
            "created_at": fila.get("created_at"),
        })
    return salida


def clasificar_usuarios(filas: Sequence[dict]) -> dict:
    """Divide el tenant 1 en seed / resto / KEEP / protegidos y lista a borrar."""
    seed = seleccionar_usuarios(filas)
    resto = seleccionar_resto(filas)
    keep = seleccionar_keep(filas)
    protegidos = seleccionar_protegidos(filas)

    borrar = []
    vistos = set()
    for usuario in seed + resto:
        clave = usuario.get("id")
        if clave in vistos:
            continue
        vistos.add(clave)
        borrar.append(usuario)
    return {"seed": seed, "resto": resto, "keep": keep,
            "protegidos": protegidos, "borrar": borrar}


def usuarios_con_rol_no_permitido(filas: Iterable[dict]) -> list:
    """Usuarios del set cuyo rol NO es `alumno` (administrador/coach/etc.)."""
    return [f for f in filas or () if _valor_rol(f.get("rol")) != "alumno"]


def validar_limite_usuarios(cantidad: int, maximo: int) -> None:
    """Aborta con ErrorConteo si el conjunto a borrar supera `--max-usuarios`."""
    if cantidad > maximo:
        raise ErrorConteo(
            f"el conjunto a borrar tiene {cantidad} usuarios y el máximo es {maximo}")


def puede_borrarse_clase(clase, reservas_reales: int = 0,
                         asistencias_reales: int = 0) -> bool:
    """True si una clase del seed no tiene reservas ni asistencias REALES."""
    return bool(clase) and int(reservas_reales) == 0 and int(asistencias_reales) == 0


def clases_a_recalcular(reservas: Sequence[dict], clases_seed: Iterable[int]) -> set:
    """Clases REALES cuyo aforo queda desincronizado al borrar reservas ficticias."""
    seed = {int(c) for c in clases_seed or ()}
    return {
        int(r["clase_id"]) for r in reservas or ()
        if r.get("clase_id") is not None and int(r["clase_id"]) not in seed
    }


@dataclass(frozen=True)
class Paso:
    """Un DELETE explícito del orden de borrado."""

    tabla: str
    where: str
    params: dict
    nota: str = ""


def _filtro_ids(columnas: Sequence[str], ids: Sequence[int], nombre: str):
    """`(col1 = ANY(:n) OR col2 = ANY(:n))`; None si no hay ids."""
    ids = list(ids or ())
    if not ids:
        return None
    where = "(" + " OR ".join(f"{c} = ANY(:{nombre})" for c in columnas) + ")"
    return where, {nombre: ids}


def _o_filtros(*filtros):
    """Combina filtros con OR; devuelve `false` cuando no hay ninguno."""
    usados = [f for f in filtros if f]
    if not usados:
        return "false", {}
    where = "(" + " OR ".join(f[0] for f in usados) + ")"
    params = {}
    for _, p in usados:
        params.update(p)
    return where, params


def construir_pasos(ids_usuarios: Sequence[int],
                    ids_clases: Sequence[int],
                    ids_candidatos: Sequence[int] = ()) -> tuple:
    """Arma los DELETE en el orden de `ORDEN_TABLAS`, con sus WHERE y params.

    Los ids van como arrays (`= ANY`), nunca interpolados en el SQL. Si un set
    está vacío, ese paso queda con `WHERE false` y no borra nada.
    """
    u = sorted({int(x) for x in ids_usuarios or ()})
    c = sorted({int(x) for x in ids_clases or ()})
    cand = sorted({int(x) for x in ids_candidatos or ()})
    pasos = []

    def agregar(tabla: str, filtro, nota: str = ""):
        where, params = filtro if filtro else ("false", {})
        pasos.append(Paso(tabla=tabla, where=where, params=params, nota=nota))

    agregar("notificaciones", _filtro_ids(("alumno_id",), u, "u"))
    agregar("notificaciones_enviadas", _filtro_ids(("alumno_id",), u, "u"))
    agregar("solicitudes_planes",
            _filtro_ids(("alumno_id", "aprobado_por"), u, "u"))
    agregar("asistencias", _o_filtros(
        _filtro_ids(("usuario_id",), u, "u"),
        _filtro_ids(("clase_id",), c, "c")))
    agregar("reservas", _o_filtros(
        _filtro_ids(("alumno_id",), u, "u"),
        _filtro_ids(("clase_id",), c, "c")))
    agregar("cobertura_emergencia", _o_filtros(
        _filtro_ids(("coach_id", "usuario_id", "coach_original_id"), u, "u"),
        _filtro_ids(("clase_id",), c, "c")))
    agregar("hitos_alumno", _filtro_ids(("alumno_id",), u, "u"))
    agregar("historial_rm", _filtro_ids(("alumno_id",), u, "u"))
    agregar("wod_resultados", _filtro_ids(("alumno_id",), u, "u"))
    agregar("beneficios", _filtro_ids(("alumno_id",), u, "u"))
    agregar("creditos_referido", _filtro_ids(("usuario_id",), u, "u"))
    agregar("premios_tramo_ciclo", _filtro_ids(("usuario_id",), u, "u"))
    agregar("promociones_referidos_detectadas",
            _filtro_ids(("usuario_id",), u, "u"))
    agregar("referidos_aplicados",
            _filtro_ids(("usuario_invitador_id", "usuario_invitado_id"), u, "u"))
    agregar("codigos_referido", _filtro_ids(("usuario_id",), u, "u"))
    agregar("invitaciones",
            _filtro_ids(("enviado_por_usuario_id", "usuario_registrado_id"), u, "u"))
    agregar("avisos_marketing", _filtro_ids(("creado_por",), u, "u"))
    agregar("pagos_eventos", (
        "pago_id IN (SELECT id FROM pagos WHERE usuario_id = ANY(:u))",
        {"u": u},
    ) if u else None)
    agregar("pagos", _filtro_ids(("usuario_id",), u, "u"))
    agregar("pedidos", _filtro_ids(("alumno_id",), u, "u"))
    # Hijo de suscripciones (FK CASCADE): se borra ANTES para que el conteo
    # directo sea el real y no una cascada.
    agregar("suspensiones_plan", _filtro_ids(("usuario_id",), u, "u"))
    agregar("suscripciones", _filtro_ids(("usuario_id",), u, "u"))
    # Promociones del ficticio; las del candidato ficticio sólo si NO están
    # ligadas a una cuenta real (así no se toca una promoción de un usuario real).
    filtro_promo_usuario = _filtro_ids(("usuario_id",), u, "u")
    filtro_promo_cand = _filtro_ids(("candidato_id",), cand, "cand")
    if filtro_promo_cand:
        filtro_promo_cand = (
            f"({filtro_promo_cand[0]} AND usuario_id IS NULL)", filtro_promo_cand[1])
    agregar("promociones_recuperacion",
            _o_filtros(filtro_promo_usuario, filtro_promo_cand))
    agregar("retencion_alumnos", _filtro_ids(("alumno_id",), u, "u"))
    agregar("churn_gestion", _filtro_ids(("usuario_id",), u, "u"))
    agregar("predictions_churn", _filtro_ids(("usuario_id",), u, "u"))
    agregar("segmentacion_alumnos", _filtro_ids(("usuario_id",), u, "u"))
    agregar("password_reset_tokens", _filtro_ids(("usuario_id",), u, "u"))
    agregar("auditoria", _filtro_ids(("usuario_id",), u, "u"))
    agregar("usuarios", _filtro_ids(("id",), u, "u"))
    agregar("transacciones_financieras", (
        ("tenant_id = :tenant AND (descripcion LIKE :m1 "
         "OR descripcion LIKE :m2 OR descripcion LIKE :m3)"),
        {"tenant": TENANT_ID, "m1": MARCAS_TRANSACCION[0],
         "m2": MARCAS_TRANSACCION[1], "m3": MARCAS_TRANSACCION[2]},
    ), nota="marcadores DEMOPROD/MLSEED")
    if c:
        # El NOT EXISTS sólo mira datos REALES: las reservas/asistencias de los
        # ficticios se borran antes (y en dry-run todavía están). Así el conteo
        # del dry-run coincide con el de la simulación sin perder el fail-safe.
        filtro_real_r = " AND r.alumno_id <> ALL(:u)" if u else ""
        filtro_real_a = " AND a.usuario_id <> ALL(:u)" if u else ""
        params_clases = {"tenant": TENANT_ID, "c": c}
        if u:
            params_clases["u"] = u
        agregar("clases", (
            ("tenant_id = :tenant AND id = ANY(:c) "
             "AND NOT EXISTS (SELECT 1 FROM reservas r WHERE r.clase_id = clases.id"
             f"{filtro_real_r}) "
             "AND NOT EXISTS (SELECT 1 FROM asistencias a WHERE a.clase_id = clases.id"
             f"{filtro_real_a})"),
            params_clases,
        ))
    else:
        agregar("clases", None)

    assert tuple(p.tabla for p in pasos) == ORDEN_TABLAS
    return tuple(pasos)


# ══════════════════════════════════════════════════════════════════════════
#  CONFIGURACIÓN Y GUARDS (sin abrir la conexión)
# ══════════════════════════════════════════════════════════════════════════
def _sanitizar(texto, url: str = "") -> str:
    """Quita de un mensaje la URL completa y cualquier contraseña embebida."""
    limpio = str(texto or "")
    if url:
        limpio = limpio.replace(url, "<URL oculta>")
    # Cualquier URL postgres que venga embebida en un error (sin importar cuál).
    limpio = re.sub(r"(?i)postgres(?:ql)?://\S+", "<URL oculta>", limpio)
    limpio = re.sub(r"(?i)(password\s*=\s*)\S+", r"\1***", limpio)
    return limpio


def obtener_url_rama(env=None) -> str:
    """Lee `LIMPIEZA_BRANCH_URL`; aborta si no está definida."""
    valor = str((env or os.environ).get(VARIABLE_URL_RAMA, "") or "").strip()
    if not valor:
        raise ErrorConfig(
            "LIMPIEZA_BRANCH_URL no está definida. Abortando: esta fase sólo puede "
            "conectarse a una rama de Neon declarada explícitamente.")
    return valor


def obtener_url_prod(env=None) -> str:
    """Lee `LIMPIEZA_PROD_URL`; aborta si no está definida (nunca la imprime)."""
    valor = str((env or os.environ).get(VARIABLE_URL_PROD, "") or "").strip()
    if not valor:
        raise ErrorConfig(
            "LIMPIEZA_PROD_URL no está definida. Abortando: el modo prod sólo se "
            "conecta a la rama production declarada explícitamente en el entorno.")
    return valor


def cargar_ids_entorno() -> dict:
    """Lee de `app.core.config` los endpoints de PROD/TEST y los retirados."""
    # Fail-safe: si el proceso no declara entorno, config ya asume TEST. Fijarlo
    # evita el warning de arranque sin cambiar la URL de la rama (que es propia).
    os.environ.setdefault("ENVIRONMENT", "test")
    try:
        config = importlib.import_module("app.core.config")
    except Exception as exc:
        raise ErrorConfig(
            "no se pudo importar app.core.config para comparar los endpoints "
            f"conocidos ({_sanitizar(exc)}). Revisá backend/.env.test.") from exc
    prod = str(getattr(config, "PROD_BRANCH_ID", "") or "").strip()
    prod_ids = tuple(str(x) for x in (getattr(config, "PROD_BRANCH_IDS", ()) or ()) if x)
    test_ids = tuple(str(x) for x in (getattr(config, "TEST_BRANCH_IDS", ()) or ()) if x)
    retirados = tuple(str(x) for x in (getattr(config, "ENDPOINTS_RETIRADOS", ()) or ()) if x)
    ajustes = getattr(config, "settings", None)
    urls = tuple(
        str(getattr(ajustes, nombre, "") or "") for nombre in ("DATABASE_URL", "DIRECT_URL")
        if ajustes is not None and getattr(ajustes, nombre, "")
    )
    if not prod:
        raise ErrorConfig("app.core.config no declara PROD_BRANCH_ID")
    return {"prod": prod, "prod_ids": prod_ids, "test_ids": test_ids,
            "retirados": retirados, "urls": urls}


def validar_url_rama(url: str, ids: dict) -> None:
    """Fail-closed: la URL tiene que ser Neon y no puede ser PROD, TEST ni retirada."""
    try:
        partes = urlsplit(url)
        host = (partes.hostname or "").lower()
    except ValueError as exc:
        raise ErrorConfig(f"LIMPIEZA_BRANCH_URL no es una URL válida: {exc}") from exc
    if partes.scheme not in ("postgresql", "postgres"):
        raise ErrorConfig("LIMPIEZA_BRANCH_URL debe ser una URL postgresql://")
    if not host:
        raise ErrorConfig("LIMPIEZA_BRANCH_URL no tiene host")
    if "neon.tech" not in host:
        raise ErrorConfig("LIMPIEZA_BRANCH_URL no apunta a un host de Neon")

    if url in tuple(ids.get("urls") or ()):
        raise ErrorConfig(
            "LIMPIEZA_BRANCH_URL es la URL configurada del entorno actual "
            "(DATABASE_URL/DIRECT_URL). Abortando: esta fase sólo admite una rama aparte.")

    grupos = (
        ("PROD", (ids.get("prod"),) + tuple(ids.get("prod_ids") or ())),
        ("TEST", tuple(ids.get("test_ids") or ())),
        ("retirada", tuple(ids.get("retirados") or ())),
    )
    for etiqueta, endpoints in grupos:
        for endpoint in endpoints:
            if endpoint and endpoint.lower() in host:
                raise ErrorConfig(
                    f"LIMPIEZA_BRANCH_URL apunta a la rama {etiqueta}. "
                    "Abortando: esta fase no puede tocar PROD ni TEST.")


def _etiqueta_endpoint(host: str) -> str:
    """Primera etiqueta del host de Neon: `ep-x.region.aws.neon.tech` -> `ep-x`."""
    return (host or "").split(".", 1)[0].strip().lower()


def _host_es_prod(host: str) -> bool:
    """True sólo para el endpoint de PROD: host exacto o etiqueta exacta en Neon.

    `ep-bitter-field-armkhpzr-pooler…` y cualquier otro host que empiece igual
    pero siga con `-` se rechazan: el único aceptado es el endpoint directo.
    """
    if host == PROD_HOST_ESPERADO:
        return True
    return host.endswith(".neon.tech") and _etiqueta_endpoint(host) == PROD_HOST_ESPERADO


def validar_url_prod(url: str, ids: dict, env=None) -> None:
    """Fail-closed: la URL de PROD debe ser la rama `production` y nada más.

    Exige `postgresql://`, host directo `PROD_HOST_ESPERADO`, y rechaza la rama
    de limpieza, TEST, los endpoints retirados y la URL de la rama. La URL nunca
    se incluye en el mensaje de error.
    """
    valor = str(url or "")
    if not valor.startswith("postgresql://"):
        raise ErrorConfig("LIMPIEZA_PROD_URL debe empezar por postgresql://")
    try:
        host = (urlsplit(valor).hostname or "").lower()
    except ValueError as exc:
        raise ErrorConfig("LIMPIEZA_PROD_URL no es una URL válida") from exc
    if not host:
        raise ErrorConfig("LIMPIEZA_PROD_URL no tiene host")
    if PROD_HOST_PROHIBIDO in host:
        raise ErrorConfig(
            "LIMPIEZA_PROD_URL apunta a la rama de limpieza "
            f"'{PROD_HOST_PROHIBIDO}', que nunca puede ser PROD. Abortando.")
    if not _host_es_prod(host):
        raise ErrorConfig(
            "LIMPIEZA_PROD_URL no apunta a PROD: el host debe ser "
            f"'{PROD_HOST_ESPERADO}'. Abortando sin conectarse.")
    for endpoint in (tuple(ids.get("test_ids") or ())
                     + tuple(ids.get("retirados") or ())):
        if endpoint and endpoint.lower() in host:
            raise ErrorConfig(
                "LIMPIEZA_PROD_URL apunta a TEST o a un endpoint retirado. "
                "Abortando: el modo prod sólo admite la rama production.")
    rama = str((env or os.environ).get(VARIABLE_URL_RAMA, "") or "").strip()
    if rama and rama == valor:
        raise ErrorConfig(
            "LIMPIEZA_PROD_URL es la misma URL de LIMPIEZA_BRANCH_URL. "
            "Abortando: la rama de limpieza nunca es PROD.")


def _pg_restore_list(ruta: Path):
    """Ejecuta `pg_restore --list` sobre el respaldo. Nunca imprime su contenido."""
    return subprocess.run(
        ["pg_restore", "--list", str(ruta)],
        capture_output=True, text=True, timeout=TIMEOUT_PG_RESTORE, check=False,
    )


def validar_respaldo(ruta, ejecutar=None) -> Path:
    """Exige un respaldo existente, no vacío y legible por `pg_restore --list`.

    Sólo mira el tamaño y el código de salida: nunca abre ni imprime el dump.
    Cualquier fallo levanta ErrorRespaldo (código 10) y ocurre antes de leer la
    URL de PROD y de abrir cualquier conexión.
    """
    if not ruta:
        raise ErrorRespaldo(
            "--aplicar en prod exige --respaldo <ruta.dump>. No se conectó a PROD.")
    try:
        destino = Path(str(ruta)).expanduser()
        existe = destino.is_file()
        tamano = destino.stat().st_size if existe else 0
    except OSError as exc:
        raise ErrorRespaldo(
            f"no se pudo verificar el respaldo indicado ({exc.strerror})."
        ) from exc
    if not existe:
        raise ErrorRespaldo("el respaldo indicado no existe. No se conectó a PROD.")
    if tamano <= 0:
        raise ErrorRespaldo("el respaldo indicado está vacío. No se conectó a PROD.")

    verificador = ejecutar or _pg_restore_list
    try:
        resultado = verificador(destino)
    except FileNotFoundError as exc:
        raise ErrorRespaldo(
            "no se encontró el binario pg_restore; sin respaldo verificable no se "
            "aplica nada en PROD.") from exc
    except subprocess.TimeoutExpired as exc:
        raise ErrorRespaldo(
            "pg_restore --list no terminó a tiempo; el respaldo no se pudo "
            "verificar.") from exc
    except OSError as exc:
        raise ErrorRespaldo(
            f"no se pudo ejecutar pg_restore --list ({exc.strerror}).") from exc
    codigo = int(getattr(resultado, "returncode", 1) or 0)
    if codigo != 0:
        raise ErrorRespaldo(
            f"pg_restore --list falló con código {codigo}; el respaldo no es "
            "verificable y no se aplica nada en PROD.")
    return destino


def crear_engine(url: str):
    """Engine aislado (NullPool) SOLO para la URL de la rama."""
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool

    return create_engine(
        url, poolclass=NullPool, echo=False,
        connect_args={"connect_timeout": 15},
    )


def _exec(conn, sql: str, params: dict | None = None):
    """Ejecuta SQL fijo con parámetros (nunca interpola valores)."""
    from sqlalchemy import text

    return conn.execute(text(sql), params or {})


def _exec_in(conn, sql: str, params: dict, nombres: Sequence[str]):
    """Igual que `_exec`, pero expande `IN :lista` (PostgreSQL y SQLite)."""
    from sqlalchemy import bindparam, text

    stmt = text(sql)
    for nombre in nombres:
        stmt = stmt.bindparams(bindparam(nombre, expanding=True))
    return conn.execute(stmt, params or {})


def _scalar(conn, sql: str, params: dict | None = None) -> int:
    """Primer valor de la consulta, convertido a int (0 si NULL)."""
    return int(_exec(conn, sql, params).scalar() or 0)


# ══════════════════════════════════════════════════════════════════════════
#  SELECCIÓN Y CONTEOS CONTRA LA RAMA
# ══════════════════════════════════════════════════════════════════════════
def leer_usuarios_tenant(conn) -> list:
    """Todos los usuarios del tenant 1, con las columnas NO sensibles que usamos."""
    filas = _exec(
        conn,
        "SELECT id, correo, rol, created_at, es_prueba FROM usuarios "
        "WHERE tenant_id = :tenant ORDER BY id",
        {"tenant": TENANT_ID},
    ).fetchall()
    return [{
        "id": f.id,
        "correo": f.correo,
        "rol": _valor_rol(f.rol),
        "created_at": f.created_at,
        "es_prueba": bool(f.es_prueba),
    } for f in filas]


def actualizar_keep(conn, ids_keep: Sequence[int]) -> int:
    """UPDATE es_prueba=true para las cuentas KEEP. NO hace commit."""
    ids = sorted({int(x) for x in ids_keep or ()})
    if not ids:
        return 0
    r = _exec_in(
        conn,
        "UPDATE usuarios SET es_prueba = TRUE "
        "WHERE tenant_id = :tenant AND id IN :ids",
        {"tenant": TENANT_ID, "ids": ids},
        ("ids",),
    )
    return int(r.rowcount or 0)


def leer_keep_estado(conn, ids_keep: Sequence[int]) -> list:
    """Estado actual de es_prueba para las cuentas KEEP."""
    ids = sorted({int(x) for x in ids_keep or ()})
    if not ids:
        return []
    filas = _exec_in(
        conn,
        "SELECT id, correo, es_prueba FROM usuarios "
        "WHERE tenant_id = :tenant AND id IN :ids ORDER BY id",
        {"tenant": TENANT_ID, "ids": ids},
        ("ids",),
    ).fetchall()
    return [{"id": f.id, "correo": f.correo, "es_prueba": bool(f.es_prueba)}
            for f in filas]


def seleccionar_clases_seed(conn, ids_usuarios: Sequence[int]) -> dict:
    """Clases con la marca del seed que NO tienen reservas ni asistencias reales.

    "Real" = de un usuario que NO está en el set de ficticios. Las reservas y
    asistencias de ficticios se borran antes de las clases, así que no cuentan.
    Una sola consulta agregada: el seed puede tener miles de clases y no conviene
    hacer dos subconsultas por cada una.
    """
    u = sorted({int(x) for x in ids_usuarios or ()})
    filtro_reservas = "WHERE r.alumno_id <> ALL(:u)" if u else ""
    filtro_asistencias = "WHERE a.usuario_id <> ALL(:u)" if u else ""
    sql = (
        "SELECT c.id, COALESCE(rr.n, 0) AS reservas_reales, "
        "COALESCE(aa.n, 0) AS asistencias_reales "
        "FROM clases c "
        "LEFT JOIN (SELECT r.clase_id, count(*) AS n FROM reservas r "
        f"{filtro_reservas} GROUP BY r.clase_id) rr ON rr.clase_id = c.id "
        "LEFT JOIN (SELECT a.clase_id, count(*) AS n FROM asistencias a "
        f"{filtro_asistencias} GROUP BY a.clase_id) aa ON aa.clase_id = c.id "
        "WHERE c.tenant_id = :tenant AND c.created_at = :marca ORDER BY c.id"
    )
    params = {"tenant": TENANT_ID, "marca": MARCA_TS}
    if u:
        params["u"] = u
    filas = _exec(conn, sql, params).fetchall()

    total, seleccionadas, excluidas = [], [], []
    for fila in filas:
        clase_id = int(fila.id)
        reservas_reales = int(fila.reservas_reales or 0)
        asistencias_reales = int(fila.asistencias_reales or 0)
        total.append(clase_id)
        if puede_borrarse_clase(clase_id, reservas_reales, asistencias_reales):
            seleccionadas.append(clase_id)
        else:
            excluidas.append({
                "id": clase_id,
                "reservas_reales": reservas_reales,
                "asistencias_reales": asistencias_reales,
            })
    return {"total": total, "seleccionadas": seleccionadas, "excluidas": excluidas}


def contar_candidatos(conn) -> int:
    """Filas de `candidatos_boxmagic` del tenant 1 (no se toca ninguna)."""
    return _scalar(
        conn, "SELECT count(*) FROM candidatos_boxmagic WHERE tenant_id = :tenant",
        {"tenant": TENANT_ID})


def ids_candidatos_de_correos(conn, correos: Sequence[str]) -> list:
    """Ids del padrón cuyo correo normalizado está en `correos`."""
    limpios = [normalizar_correo(c) for c in correos or () if c]
    if not limpios:
        return []
    filas = _exec(
        conn,
        "SELECT id FROM candidatos_boxmagic WHERE tenant_id = :tenant "
        "AND lower(trim(correo)) = ANY(:correos)",
        {"tenant": TENANT_ID, "correos": limpios},
    ).fetchall()
    return [int(f.id) for f in filas]


def contar_tokens_migracion(conn) -> int:
    """Tokens del padrón del tenant 1 (no se borran en esta fase)."""
    return _scalar(
        conn,
        "SELECT count(*) FROM tokens_migracion_boxmagic t "
        "JOIN candidatos_boxmagic c ON c.id = t.candidato_id "
        "WHERE c.tenant_id = :tenant",
        {"tenant": TENANT_ID})


def contar_promociones_candidatos_reales(conn, ids_candidatos_ficticios: Sequence[int]) -> int:
    """Promociones de recuperación de candidatos REALES (no ficticios)."""
    sql = ("SELECT count(*) FROM promociones_recuperacion "
           "WHERE tenant_id = :tenant AND candidato_id IS NOT NULL")
    params = {"tenant": TENANT_ID}
    cand = sorted({int(x) for x in ids_candidatos_ficticios or ()})
    if cand:
        sql += " AND NOT (candidato_id = ANY(:cand))"
        params["cand"] = cand
    return _scalar(conn, sql, params)


def promociones_de_ficticios_sobre_candidatos_reales(
        conn, ids_usuarios: Sequence[int], ids_candidatos_ficticios: Sequence[int]) -> int:
    """Filas que el borrado de usuarios arrastraría y que pertenecen a un candidato real."""
    u = sorted({int(x) for x in ids_usuarios or ()})
    if not u:
        return 0
    sql = ("SELECT count(*) FROM promociones_recuperacion "
           "WHERE tenant_id = :tenant AND usuario_id = ANY(:u) "
           "AND candidato_id IS NOT NULL")
    params = {"tenant": TENANT_ID, "u": u}
    cand = sorted({int(x) for x in ids_candidatos_ficticios or ()})
    if cand:
        sql += " AND NOT (candidato_id = ANY(:cand))"
        params["cand"] = cand
    return _scalar(conn, sql, params)


def seleccionar_transacciones_colgantes(conn, ids_usuarios: Sequence[int]) -> list:
    """Transacciones que quedarían colgantes por borrar suscripciones de `ids_usuarios`.

    Sólo `referencia_tipo='suscripcion'`; nunca `solicitud_plan` (Fanny) ni
    `pedido`. Excluye las transacciones con marcador DEMOPROD/MLSEED porque esas
    las elimina el paso de marcadores existente.
    """
    u = sorted({int(x) for x in ids_usuarios or ()})
    if not u:
        return []
    sql = (
        "SELECT tf.id, tf.tipo, tf.monto, tf.fecha, tf.referencia_id, "
        "       s.usuario_id, u.correo, u.rol "
        "FROM transacciones_financieras tf "
        "JOIN suscripciones s ON s.id = tf.referencia_id "
        "JOIN usuarios u ON u.id = s.usuario_id "
        "WHERE tf.tenant_id = :tenant "
        "  AND s.tenant_id = :tenant "
        "  AND u.tenant_id = :tenant "
        "  AND tf.referencia_tipo = 'suscripcion' "
        "  AND s.usuario_id IN :u "
        "  AND (tf.descripcion IS NULL OR ("
        "       tf.descripcion NOT LIKE 'DEMOPROD%' "
        "       AND tf.descripcion NOT LIKE 'DEMOPRODANUAL%' "
        "       AND tf.descripcion NOT LIKE 'MLSEED%')) "
        "ORDER BY tf.id"
    )
    filas = _exec_in(conn, sql, {"tenant": TENANT_ID, "u": u}, ("u",)).fetchall()
    return [dict(f._mapping) for f in filas]


def borrar_transacciones_colgantes(conn, ids_transacciones: Sequence[int]) -> int:
    """Borra SOLO las filas de transacciones_financieras indicadas. NO hace commit."""
    ids = sorted({int(x) for x in ids_transacciones or ()})
    if not ids:
        return 0
    r = _exec_in(
        conn,
        "DELETE FROM transacciones_financieras "
        "WHERE tenant_id = :tenant AND id IN :ids "
        "AND referencia_tipo = 'suscripcion'",
        {"tenant": TENANT_ID, "ids": ids},
        ("ids",),
    )
    return int(r.rowcount or 0)


def validar_guard_6(esperadas: int, borradas: int) -> None:
    """Guard 6: el DELETE de colgantes debe afectar exactamente lo proyectado."""
    if int(esperadas) != int(borradas):
        raise ErrorColgantes(
            f"se proyectaron {esperadas} transacciones colgantes y se borraron "
            f"{borradas}; abortando con código 6.")


def validar_guard_7(refs_despues) -> None:
    """Guard 7: después de la simulación no puede quedar ninguna referencia colgante."""
    total = sum(int(v or 0) for v in (refs_despues or {}).values())
    if total != 0:
        detalle = ", ".join(f"{k}={v}" for k, v in (refs_despues or {}).items() if v)
        raise ErrorReferencias(
            f"quedaron {total} referencias colgantes después de la simulación "
            f"({detalle}); abortando con código 7.")


def describir_colgantes(cantidad) -> str:
    """Texto del paso de colgantes que tolera la ausencia de 2593 sin abortar.

    48 es el total histórico de la rama; 47 es válido porque 2593 se borró a
    mano. Cualquier otro conteo sólo se reporta: el guard 6 compara lo borrado
    contra lo proyectado en esta corrida.
    """
    n = int(cantidad or 0)
    if n == TRANSACCIONES_COLGANTES_ESPERADAS:
        return f"esperadas {TRANSACCIONES_COLGANTES_ESPERADAS}"
    if n == TRANSACCIONES_COLGANTES_MINIMAS:
        return (f"esperadas {TRANSACCIONES_COLGANTES_ESPERADAS} o "
                f"{TRANSACCIONES_COLGANTES_MINIMAS}: la "
                f"{TRANSACCION_BORRADA_MANUAL} no entra en la lista y se tolera "
                "su ausencia")
    return (f"fuera del rango {TRANSACCIONES_COLGANTES_MINIMAS}-"
            f"{TRANSACCIONES_COLGANTES_ESPERADAS}; el guard 6 compara contra lo "
            "proyectado en esta corrida")


def contar_pasos(conn, pasos: Sequence[Paso]) -> dict:
    """Filas que borraría cada paso (dry-run: SELECT count con el mismo WHERE)."""
    return {
        p.tabla: _scalar(
            conn, f"SELECT count(*) FROM {p.tabla} WHERE {p.where}", p.params)
        for p in pasos
    }


def ejecutar_pasos(conn, pasos: Sequence[Paso]) -> dict:
    """Ejecuta los DELETE en orden y devuelve `{tabla: rowcount}`. NO hace commit."""
    conteos = {}
    for p in pasos:
        r = _exec(conn, f"DELETE FROM {p.tabla} WHERE {p.where}", p.params)
        conteos[p.tabla] = int(r.rowcount or 0)
    return conteos


def contar_tablas(conn, tablas: Sequence[str]) -> dict:
    """Conteo total de cada tabla (para medir cascadas antes/después)."""
    return {t: _scalar(conn, f"SELECT count(*) FROM {t}") for t in tablas}


def estimar_cascada_dry_run(conn, ids_usuarios: Sequence[int]) -> dict:
    """Estimación de cascadas que no tienen paso explícito (sólo coach_disciplinas)."""
    u = sorted({int(x) for x in ids_usuarios or ()})
    if not u:
        return {}
    n = _scalar(
        conn,
        "SELECT count(*) FROM coach_disciplinas WHERE coach_id = ANY(:u)",
        {"u": u})
    return {"coach_disciplinas": n} if n else {}


def contar_huerfanos(conn) -> dict:
    """Filas de tablas clave que apuntan a un padre inexistente (calidad de datos)."""
    consultas = {
        "reservas_sin_alumno": (
            "SELECT count(*) FROM reservas r LEFT JOIN usuarios u ON u.id = r.alumno_id "
            "WHERE r.tenant_id = :tenant AND u.id IS NULL"),
        "reservas_sin_clase": (
            "SELECT count(*) FROM reservas r LEFT JOIN clases c ON c.id = r.clase_id "
            "WHERE r.tenant_id = :tenant AND c.id IS NULL"),
        "asistencias_sin_usuario": (
            "SELECT count(*) FROM asistencias a LEFT JOIN usuarios u ON u.id = a.usuario_id "
            "WHERE a.tenant_id = :tenant AND u.id IS NULL"),
        "asistencias_sin_clase": (
            "SELECT count(*) FROM asistencias a LEFT JOIN clases c ON c.id = a.clase_id "
            "WHERE a.tenant_id = :tenant AND a.clase_id IS NOT NULL AND c.id IS NULL"),
        "pagos_sin_usuario": (
            "SELECT count(*) FROM pagos p LEFT JOIN usuarios u ON u.id = p.usuario_id "
            "WHERE p.tenant_id = :tenant AND u.id IS NULL"),
        "pedidos_sin_alumno": (
            "SELECT count(*) FROM pedidos p LEFT JOIN usuarios u ON u.id = p.alumno_id "
            "WHERE p.tenant_id = :tenant AND u.id IS NULL"),
        "suscripciones_sin_usuario": (
            "SELECT count(*) FROM suscripciones s LEFT JOIN usuarios u ON u.id = s.usuario_id "
            "WHERE s.tenant_id = :tenant AND u.id IS NULL"),
        "notificaciones_sin_alumno": (
            "SELECT count(*) FROM notificaciones n LEFT JOIN usuarios u ON u.id = n.alumno_id "
            "WHERE u.id IS NULL"),
        "notificaciones_enviadas_sin_alumno": (
            "SELECT count(*) FROM notificaciones_enviadas n LEFT JOIN usuarios u "
            "ON u.id = n.alumno_id WHERE n.alumno_id IS NOT NULL AND u.id IS NULL"),
        "auditoria_sin_usuario": (
            "SELECT count(*) FROM auditoria a LEFT JOIN usuarios u ON u.id = a.usuario_id "
            "WHERE a.tenant_id = :tenant AND a.usuario_id IS NOT NULL AND u.id IS NULL"),
        "solicitudes_planes_sin_alumno": (
            "SELECT count(*) FROM solicitudes_planes sp LEFT JOIN usuarios u "
            "ON u.id = sp.alumno_id WHERE sp.tenant_id = :tenant AND u.id IS NULL"),
        "beneficios_sin_alumno": (
            "SELECT count(*) FROM beneficios b LEFT JOIN usuarios u ON u.id = b.alumno_id "
            "WHERE b.tenant_id = :tenant AND u.id IS NULL"),
    }
    return {k: _scalar(conn, sql, {"tenant": TENANT_ID}) for k, sql in consultas.items()}




def contar_referencias_colgantes(conn) -> dict:
    """Referencias polimórficas que apuntan a una fila que ya no existe."""
    return {
        "transacciones_financieras": _scalar(
            conn,
            "SELECT count(*) FROM transacciones_financieras tf "
            "WHERE tf.tenant_id = :tenant AND tf.referencia_id IS NOT NULL AND ("
            " (tf.referencia_tipo = 'suscripcion' AND NOT EXISTS "
            "   (SELECT 1 FROM suscripciones s WHERE s.id = tf.referencia_id))"
            " OR (tf.referencia_tipo = 'pedido' AND NOT EXISTS "
            "   (SELECT 1 FROM pedidos p WHERE p.id = tf.referencia_id)))",
            {"tenant": TENANT_ID}),
        "pagos": _scalar(
            conn,
            "SELECT count(*) FROM pagos pg "
            "WHERE pg.tenant_id = :tenant AND pg.referencia_id IS NOT NULL AND ("
            " (pg.referencia_tipo = 'suscripcion' AND NOT EXISTS "
            "   (SELECT 1 FROM suscripciones s WHERE s.id = pg.referencia_id))"
            " OR (pg.referencia_tipo = 'pedido' AND NOT EXISTS "
            "   (SELECT 1 FROM pedidos p WHERE p.id = pg.referencia_id))"
            " OR (pg.referencia_tipo = 'solicitud_plan' AND NOT EXISTS "
            "   (SELECT 1 FROM solicitudes_planes sp WHERE sp.id = pg.referencia_id)))",
            {"tenant": TENANT_ID}),
    }


def verificar_fanny(conn) -> list:
    """Fanny (usuario 9, KEEP) y su pago 30 / transacción 2643 deben seguir intactos.

    Devuelve la lista de fallos (vacía = todo intacto). Sólo lee.
    """
    fallos = []
    usuario = _exec(
        conn,
        "SELECT id, correo FROM usuarios WHERE tenant_id = :tenant AND id = :id",
        {"tenant": TENANT_ID, "id": FANNY_USUARIO_ID},
    ).fetchone()
    if usuario is None:
        fallos.append(f"Fanny: falta el usuario {FANNY_USUARIO_ID}")
    elif normalizar_correo(usuario.correo) != FANNY_CORREO:
        fallos.append(
            f"Fanny: el usuario {FANNY_USUARIO_ID} tiene otro correo "
            f"({usuario.correo})")

    pago = _exec(
        conn,
        "SELECT id, usuario_id FROM pagos WHERE tenant_id = :tenant AND id = :id",
        {"tenant": TENANT_ID, "id": FANNY_PAGO_ID},
    ).fetchone()
    if pago is None:
        fallos.append(f"Fanny: falta el pago {FANNY_PAGO_ID}")
    elif int(pago.usuario_id or 0) != FANNY_USUARIO_ID:
        fallos.append(
            f"Fanny: el pago {FANNY_PAGO_ID} quedó con usuario_id="
            f"{pago.usuario_id}")

    transaccion = _exec(
        conn,
        "SELECT id, referencia_tipo FROM transacciones_financieras "
        "WHERE tenant_id = :tenant AND id = :id",
        {"tenant": TENANT_ID, "id": FANNY_TRANSACCION_ID},
    ).fetchone()
    if transaccion is None:
        fallos.append(f"Fanny: falta la transacción {FANNY_TRANSACCION_ID}")
    elif (transaccion.referencia_tipo or "") != FANNY_REFERENCIA_TIPO:
        fallos.append(
            f"Fanny: la transacción {FANNY_TRANSACCION_ID} cambió de "
            f"referencia_tipo ({transaccion.referencia_tipo})")
    return fallos


def verificar_integridad(conn, plan, resultado, candidatos_esperados=None) -> list:
    """Verifica la integridad DENTRO de la transacción, antes del COMMIT.

    Devuelve la lista de fallos (vacía = se puede confirmar). No modifica nada.
    `candidatos_boxmagic` se compara contra el conteo real de ESTA ejecución
    (`plan["candidatos_antes"]`) y, sólo si se pasó `--candidatos-esperados`,
    también contra ese valor. La constante de la rama no aborta nunca.
    """
    fallos = []
    filas = leer_usuarios_tenant(conn)
    clasificacion = clasificar_usuarios(filas)

    restantes = clasificacion["borrar"]
    if restantes:
        fallos.append(
            f"quedan {len(restantes)} usuarios a borrar (debe ser 0)")

    keep = clasificacion["keep"]
    if len(keep) != KEEP_ESPERADAS:
        fallos.append(f"KEEP presentes {len(keep)}; se esperan {KEEP_ESPERADAS}")
    sin_marca = [u.get("correo") for u in keep if not u.get("es_prueba")]
    if sin_marca:
        fallos.append(f"KEEP sin es_prueba=true: {', '.join(sin_marca)}")

    protegidos_antes = {int(u["id"]) for u in plan.get("protegidos") or ()}
    protegidos_ahora = {int(u["id"]) for u in clasificacion["protegidos"]}
    faltan = sorted(protegidos_antes - protegidos_ahora)
    if faltan:
        fallos.append(f"protegidos faltantes: {faltan}")
    if len(protegidos_ahora) != PROTEGIDOS_ESPERADOS:
        fallos.append(
            f"protegidos presentes {len(protegidos_ahora)}; se esperan "
            f"{PROTEGIDOS_ESPERADOS}")

    candidatos_antes = int(plan.get("candidatos_antes") or 0)
    candidatos = contar_candidatos(conn)
    if candidatos != candidatos_antes:
        fallos.append(
            f"candidatos_boxmagic cambió: antes {candidatos_antes}, "
            f"después {candidatos}; la limpieza no debe tocar el padrón")
    if candidatos_esperados is not None and candidatos != int(candidatos_esperados):
        fallos.append(
            f"candidatos_boxmagic {candidatos}; --candidatos-esperados pide "
            f"{int(candidatos_esperados)}")

    refs = contar_referencias_colgantes(conn)
    if sum(refs.values()) != 0:
        fallos.append(f"referencias colgantes tras los DELETE: {refs}")

    if int(resultado.get("keep_marcadas", 0)) != KEEP_ESPERADAS:
        fallos.append(
            f"el UPDATE KEEP afectó {resultado.get('keep_marcadas')} filas; "
            f"se esperan {KEEP_ESPERADAS}")

    fallos.extend(verificar_fanny(conn))
    return fallos


def verificar_commit_informativo(conn, plan, resultado) -> list:
    """Relee tras el COMMIT SÓLO como aviso: nunca cambia el código de salida.

    Es una lectura: no escribe, no revierte y no puede dejar la base a medias.
    Todos los abortos reales ocurren antes del COMMIT, en `verificar_integridad`.
    """
    fallos = []
    candidatos = contar_candidatos(conn)
    if candidatos != int(plan.get("candidatos_antes") or 0):
        fallos.append(
            f"candidatos_boxmagic {candidatos}; antes de aplicar "
            f"{plan.get('candidatos_antes')}")

    refs = contar_referencias_colgantes(conn)
    if sum(refs.values()) != 0:
        fallos.append(f"referencias colgantes tras el COMMIT: {refs}")

    filas = leer_usuarios_tenant(conn)
    restantes = clasificar_usuarios(filas)["borrar"]
    if restantes:
        fallos.append(f"quedan {len(restantes)} usuarios a borrar")

    fallos.extend(verificar_fanny(conn))
    return fallos


def clases_reales_a_recalcular(conn, ids_usuarios: Sequence[int],
                               ids_clases_seed: Sequence[int]) -> list:
    """Clases reales con reservas de ficticios: su aforo queda por recalcular."""
    u = sorted({int(x) for x in ids_usuarios or ()})
    if not u:
        return []
    sql = ("SELECT DISTINCT r.clase_id FROM reservas r "
           "JOIN clases c ON c.id = r.clase_id "
           "WHERE r.alumno_id = ANY(:u) AND c.tenant_id = :tenant")
    params = {"u": u, "tenant": TENANT_ID}
    c = sorted({int(x) for x in ids_clases_seed or ()})
    if c:
        sql += " AND NOT (r.clase_id = ANY(:c))"
        params["c"] = c
    filas = _exec(conn, sql, params).fetchall()
    return sorted(int(f.clase_id) for f in filas)


def contar_vaciados(conn) -> dict:
    """Filas por tenant de las tablas que en una fase posterior se vaciarán."""
    return {
        t: _scalar(conn, f"SELECT count(*) FROM {t} WHERE tenant_id = :tenant",
                   {"tenant": TENANT_ID})
        for t in TABLAS_VACIADO_COMPLETO
    }


def conceptos_usuarios(filas: Sequence[dict], ids_ficticios: Iterable[int]) -> dict:
    """Totales de usuarios del tenant 1: ficticios, reales (resto) y protegidos."""
    ids_fict = {int(x) for x in ids_ficticios or ()}
    ids_prot = {int(f["id"]) for f in filas or () if es_correo_protegido(f.get("correo"))}
    total = len(filas or ())
    return {
        "ficticios": len(ids_fict),
        "protegidos": len(ids_prot),
        "reales": total - len(ids_fict | ids_prot),
        "total": total,
    }


def conceptos_borrado(filas: Sequence[dict], ids_borrar: Iterable[int],
                      ids_keep: Iterable[int], ids_seed: Iterable[int] = (),
                      ids_resto: Iterable[int] = ()) -> dict:
    """Conteos del dry-run nuevo: seed, resto, KEEP, protegidos y total."""
    ids_b = {int(x) for x in ids_borrar or ()}
    ids_k = {int(x) for x in ids_keep or ()}
    ids_s = {int(x) for x in ids_seed or ()}
    ids_r = {int(x) for x in ids_resto or ()}
    ids_p = {int(f["id"]) for f in filas or () if es_correo_protegido(f.get("correo"))}
    return {
        "a_borrar": len(ids_b),
        "seed": len(ids_s),
        "resto": len(ids_r),
        "keep": len(ids_k),
        "protegidos": len(ids_p),
        "total": len(filas or ()),
    }


# ══════════════════════════════════════════════════════════════════════════
#  SALIDA: MANIFIESTO Y TABLA
# ══════════════════════════════════════════════════════════════════════════
def _iso(valor) -> str:
    """Fecha ISO para el manifiesto; cadena vacía si no hay valor."""
    if hasattr(valor, "isoformat"):
        return valor.isoformat()
    return "" if valor is None else str(valor)


def escribir_manifest(ruta, usuarios: Sequence[dict]) -> Path:
    """CSV con id, correo, rol, created_at y motivo. Sin datos sensibles."""
    destino = Path(ruta)
    if destino.parent and str(destino.parent) not in ("", "."):
        destino.parent.mkdir(parents=True, exist_ok=True)
    with destino.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["id", "correo", "rol", "created_at", "motivo"])
        for u in usuarios or ():
            writer.writerow([
                u.get("id"),
                u.get("correo"),
                u.get("rol"),
                _iso(u.get("created_at")),
                u.get("motivo") or motivo_allowlist(u.get("correo")),
            ])
    return destino


def imprimir_tabla(encabezados: Sequence[str], filas: Sequence[Sequence]) -> None:
    """Tabla de texto simple (sin dependencias externas)."""
    datos = [[str(c) for c in fila] for fila in filas]
    anchos = [len(str(h)) for h in encabezados]
    for fila in datos:
        for i, celda in enumerate(fila):
            anchos[i] = max(anchos[i], len(celda))
    print("  ".join(str(h).ljust(anchos[i]) for i, h in enumerate(encabezados)))
    print("  ".join("-" * a for a in anchos))
    for fila in datos:
        print("  ".join(celda.ljust(anchos[i]) for i, celda in enumerate(fila)))


def parsear_args(argv=None):
    """CLI de la fase 1. `--destino` es obligatorio; prod exige su propio modo."""
    parser = argparse.ArgumentParser(
        description="Limpieza Fase 1 de datos ficticios (rama de Neon o PROD).")
    parser.add_argument("--destino", choices=("branch", "prod"), required=True,
                        help="branch = rama de Neon; prod = rama production "
                             "(sólo --simular-transaccion o --aplicar confirmado).")
    modo = parser.add_mutually_exclusive_group()
    modo.add_argument("--dry-run", action="store_true",
                      help="Cuenta y reporta sin borrar (modo por defecto).")
    modo.add_argument("--simular-transaccion", action="store_true",
                      help="Ejecuta los DELETE dentro de una transacción y hace ROLLBACK.")
    modo.add_argument("--aplicar", action="store_true",
                      help="Ejecuta el plan y hace COMMIT si pasan los guards; "
                           f"exige --confirmar '{CONFIRMAR_APLICAR}' en branch y "
                           f"'{CONFIRMAR_APLICAR_PROD}' + --respaldo en prod.")
    parser.add_argument("--confirmar", default="",
                        help=f"Frase exacta con --aplicar: '{CONFIRMAR_APLICAR}' "
                             f"(branch) o '{CONFIRMAR_APLICAR_PROD}' (prod).")
    parser.add_argument("--respaldo", metavar="RUTA.dump", default=None,
                        help="Respaldo de PROD verificable con pg_restore --list; "
                             "obligatorio con --destino prod --aplicar.")
    parser.add_argument("--manifest", metavar="RUTA.csv", default=None,
                        help="Escribe id, correo, rol, created_at y motivo.")
    parser.add_argument("--max-usuarios", type=int, default=MAX_USUARIOS_DEFECTO,
                        help=f"Máximo de usuarios a borrar (default {MAX_USUARIOS_DEFECTO}).")
    parser.add_argument("--candidatos-esperados", type=int, default=None,
                        metavar="N",
                        help="Opcional: exige ese total de candidatos_boxmagic en la "
                             "verificación previa al COMMIT. Sin este argumento sólo "
                             "se compara el conteo de antes contra el de después.")
    return parser.parse_args(argv)


def frase_confirmacion(destino) -> str:
    """Frase exacta que habilita el borrado real según el destino."""
    return CONFIRMAR_APLICAR_PROD if str(destino or "") == "prod" else CONFIRMAR_APLICAR


def validar_confirmacion_aplicar(args) -> None:
    """Gate de `--aplicar`: exige `--confirmar` idéntico a la frase del destino.

    Corre ANTES de leer la URL y de abrir la conexión: sin la frase exacta no
    hay ningún intento de red. Branch usa `APLICAR RAMA`; prod, `APLICAR PROD`.
    """
    if not getattr(args, "aplicar", False):
        return
    destino = str(getattr(args, "destino", "") or "")
    frase = frase_confirmacion(destino)
    if str(getattr(args, "confirmar", "") or "") != frase:
        raise ErrorConfirmacion(
            f"el modo --aplicar con --destino {destino or '?'} exige --confirmar "
            f"\"{frase}\" (exacto). No se conectó a ninguna URL.")



def revisar_guards_usuarios(ficticios: Sequence[dict]) -> None:
    """Guards 2, 3 y 4: protegidos, roles no permitidos y allowlist exacta."""
    correos = [u.get("correo") for u in ficticios or ()]
    protegidos = correos_protegidos_en(correos)
    if protegidos:
        raise ErrorProtegido(
            f"el set incluye {len(protegidos)} correo(s) protegido(s): "
            f"{', '.join(protegidos)}")
    fuera = correos_fuera_de_allowlist(correos)
    if fuera:
        raise ErrorProtegido(
            f"el set incluye {len(fuera)} correo(s) fuera de la allowlist: "
            f"{', '.join(fuera)}")
    roles = usuarios_con_rol_no_permitido(ficticios)
    if roles:
        detalle = ", ".join(
            f"{u.get('correo')} ({u.get('rol')})" for u in roles)
        raise ErrorProtegido(
            f"el set incluye {len(roles)} usuario(s) con rol no permitido: {detalle}")


def revisar_guards_resto(resto: Sequence[dict]) -> None:
    """La regla resto permite cualquier rol, pero NUNCA KEEP/protegido/allowlist."""
    correos = [u.get("correo") for u in resto or ()]
    protegidos = correos_protegidos_en(correos)
    if protegidos:
        raise ErrorProtegido(
            f"la regla resto incluye {len(protegidos)} correo(s) protegido(s): "
            f"{', '.join(protegidos)}")
    keep = [c for c in correos if es_keep_email(c)]
    if keep:
        raise ErrorProtegido(
            f"la regla resto incluye {len(keep)} cuenta(s) KEEP: {', '.join(keep)}")
    allowlist = [c for c in correos if correo_en_allowlist(c)]
    if allowlist:
        raise ErrorProtegido(
            f"la regla resto incluye {len(allowlist)} correo(s) de allowlist: "
            f"{', '.join(allowlist)}")


def revisar_guards_borrado(borrar: Sequence[dict]) -> None:
    """Fail-closed final: KEEP y protegidos no pueden estar en la lista de borrado."""
    keep = [u.get("correo") for u in borrar or () if es_keep_email(u.get("correo"))]
    if keep:
        raise ErrorProtegido(
            f"la lista de borrado incluye {len(keep)} cuenta(s) KEEP: {', '.join(keep)}")
    protegidos = correos_protegidos_en(u.get("correo") for u in borrar or ())
    if protegidos:
        raise ErrorProtegido(
            f"la lista de borrado incluye {len(protegidos)} correo(s) protegido(s): "
            f"{', '.join(protegidos)}")


def _movimientos_por_tabla(pasos: Sequence[Paso], directos: dict,
                           cascada: dict) -> list:
    """Filas de la tabla de salida: directas + cascada = total."""
    tablas = []
    for p in pasos:
        if p.tabla not in tablas:
            tablas.append(p.tabla)
    for tabla, n in (cascada or {}).items():
        if n and tabla not in tablas:
            tablas.append(tabla)
    return [
        (t, int(directos.get(t, 0)), int((cascada or {}).get(t, 0)),
         int(directos.get(t, 0)) + int((cascada or {}).get(t, 0)))
        for t in tablas
    ]


def _imprimir_movimientos(pasos, directos, cascada) -> None:
    filas = _movimientos_por_tabla(pasos, directos, cascada)
    print("\n[tabla por tabla]")
    imprimir_tabla(
        ("tabla", "filas_directas", "filas_por_cascada", "total"),
        filas + [("TOTAL", sum(f[1] for f in filas), sum(f[2] for f in filas),
                  sum(f[3] for f in filas))])


def _imprimir_usuarios(antes: dict, despues: dict, candidatos_antes: int,
                       candidatos_despues: int) -> None:
    print("\n[conteos de usuarios y padrón]")
    imprimir_tabla(
        ("concepto", "antes", "después"),
        [
            ("usuarios a borrar (seed + resto)", antes["a_borrar"], despues["a_borrar"]),
            ("  seed allowlist", antes["seed"], despues["seed"]),
            ("  resto (fuera de allowlist/KEEP/protegidos)", antes["resto"],
             despues["resto"]),
            ("usuarios KEEP (se conservan, es_prueba=true)", antes["keep"],
             despues["keep"]),
            ("usuarios protegidos (se conservan)", antes["protegidos"],
             despues["protegidos"]),
            ("total usuarios tenant 1", antes["total"], despues["total"]),
            ("candidatos_boxmagic tenant 1", candidatos_antes, candidatos_despues),
        ])


def _imprimir_chequeos(huerfanos: dict, refs: dict, aforo: Sequence[int],
                       clases_info: dict) -> None:
    print("\n[chequeos]")
    print(f"  huérfanos por tabla: {sum((huerfanos or {}).values())}")
    for k, v in (huerfanos or {}).items():
        if v:
            print(f"    {k}: {v}")
    print(f"  referencias colgantes: {sum((refs or {}).values())}")
    for k, v in (refs or {}).items():
        if v:
            print(f"    {k}: {v}")
    print(f"  clases reales con aforo a recalcular: {len(aforo)}")
    if aforo:
        muestra = ", ".join(str(i) for i in list(aforo)[:20])
        print(f"    ids: {muestra}" + (" ..." if len(aforo) > 20 else ""))
    print(f"  clases del seed: {len(clases_info.get('total') or [])} "
          f"(borrables {len(clases_info.get('seleccionadas') or [])}, "
          f"excluidas {len(clases_info.get('excluidas') or [])})")
    for c in (clases_info.get("excluidas") or [])[:10]:
        print(f"    excluida id={c['id']}: reservas_reales={c['reservas_reales']} "
              f"asistencias_reales={c['asistencias_reales']}")


def _imprimir_vaciados(antes: dict, despues: dict | None = None) -> None:
    print("\n[vaciados completos: SOLO reporte, no se vacía nada en esta fase]")
    filas = []
    for tabla, n in (antes or {}).items():
        filas.append((tabla, n, "-" if despues is None else despues.get(tabla, n)))
    imprimir_tabla(("tabla", "filas tenant 1 (antes)", "tras simulación"), filas)


def _imprimir_transacciones_colgantes(filas: Sequence[dict], monto_total) -> None:
    """Lista COMPLETA de transacciones_financieras que se borrarán en el paso nuevo."""
    print(f"\n[transacciones_financieras colgantes a borrar] "
          f"filas={len(filas)} ({describir_colgantes(len(filas))}) "
          f"monto_total={monto_total}")
    imprimir_tabla(
        ("id", "tipo", "monto", "fecha", "referencia_id", "usuario_id",
         "correo", "rol"),
        [(
            f.get("id"), f.get("tipo"), f.get("monto"), _iso(f.get("fecha")),
            f.get("referencia_id"), f.get("usuario_id"), f.get("correo"),
            _valor_rol(f.get("rol")),
        ) for f in filas])


def _imprimir_keep(keep: Sequence[dict]) -> None:
    """Muestra las 4 cuentas KEEP y el UPDATE que se haría en la transacción."""
    print(f"\n[KEEP] cuentas encontradas: {len(keep)} de {len(KEEP_EMAILS)}")
    imprimir_tabla(
        ("id", "correo", "rol", "created_at", "es_prueba_actual"),
        [(
            u.get("id"), u.get("correo"), u.get("rol"), _iso(u.get("created_at")),
            "true" if u.get("es_prueba") else "false",
        ) for u in keep])
    presentes = {normalizar_correo(u.get("correo")) for u in keep}
    faltantes = [c for c in KEEP_EMAILS if normalizar_correo(c) not in presentes]
    if faltantes:
        print(f"  [aviso] KEEP no encontradas en el tenant 1: {', '.join(faltantes)}")
    print(f"  UPDATE usuarios SET es_prueba = true para {len(keep)} cuenta(s) KEEP "
          "(misma transacción; dry-run lo muestra y no persiste).")


def _imprimir_lista_borrado(borrar: Sequence[dict]) -> None:
    """Lista COMPLETA (sin muestra) de usuarios a borrar, con total y verificación."""
    print(f"\n[lista completa de usuarios a borrar] {len(borrar)}")
    imprimir_tabla(
        ("id", "correo", "rol", "created_at", "motivo"),
        [(
            u.get("id"), u.get("correo"), u.get("rol"), _iso(u.get("created_at")),
            u.get("motivo"),
        ) for u in borrar])
    print(f"[lista] total a borrar: {len(borrar)}")
    keep_en_lista = [u for u in borrar if es_keep_email(u.get("correo"))]
    prot_en_lista = [u for u in borrar if es_correo_protegido(u.get("correo"))]
    print(f"[lista] KEEP en la lista de borrado: {len(keep_en_lista)} (debe ser 0)")
    print(f"[lista] protegidos en la lista de borrado: {len(prot_en_lista)} "
          "(debe ser 0)")


# ══════════════════════════════════════════════════════════════════════════
#  PLAN: selección, guards y conteos previos
# ══════════════════════════════════════════════════════════════════════════
def preparar_plan(conn, args) -> dict:
    """Selecciona seed + resto, aplica guards y deja los conteos previos."""
    filas = leer_usuarios_tenant(conn)
    clasificacion = clasificar_usuarios(filas)
    seed = clasificacion["seed"]
    resto = clasificacion["resto"]
    keep = clasificacion["keep"]
    protegidos = clasificacion["protegidos"]
    borrar = clasificacion["borrar"]

    # La guarda de rol se mantiene SÓLO para el seed/allowlist. La regla resto
    # permite cualquier rol, pero nunca KEEP/protegido/allowlist.
    revisar_guards_usuarios(seed)
    revisar_guards_resto(resto)
    revisar_guards_borrado(borrar)
    validar_limite_usuarios(len(borrar), args.max_usuarios)

    ids_borrar = [int(u["id"]) for u in borrar]
    ids_seed = [int(u["id"]) for u in seed]
    ids_resto = [int(u["id"]) for u in resto]
    ids_keep = [int(u["id"]) for u in keep]
    correos_borrar = [u["correo"] for u in borrar]

    transacciones_colgantes = seleccionar_transacciones_colgantes(conn, ids_borrar)
    ids_transacciones_colgantes = [int(t["id"]) for t in transacciones_colgantes]
    monto_transacciones_colgantes = sum(
        int(t.get("monto") or 0) for t in transacciones_colgantes)
    refs_antes = contar_referencias_colgantes(conn)

    clases_info = seleccionar_clases_seed(conn, ids_borrar)
    ids_clases = list(clases_info["seleccionadas"])

    ids_cand_fict = ids_candidatos_de_correos(conn, correos_borrar)
    candidatos_antes = contar_candidatos(conn)
    tokens_antes = contar_tokens_migracion(conn)
    promos_reales_antes = contar_promociones_candidatos_reales(conn, ids_cand_fict)
    promos_plan = promociones_de_ficticios_sobre_candidatos_reales(
        conn, ids_borrar, ids_cand_fict)
    if promos_plan:
        raise ErrorConteo(
            f"el borrado tocaría {promos_plan} promoción(es) de recuperación de "
            "candidatos REALES; se aborta antes de borrar.")

    pasos = construir_pasos(ids_borrar, ids_clases, ids_cand_fict)
    antes = conceptos_borrado(filas, ids_borrar, ids_keep, ids_seed, ids_resto)

    print("\n[selección]")
    print(f"  tenant: {TENANT_ID}")
    print(f"  seed allowlist (rol alumno): {len(seed)}")
    print(f"  resto (cualquier rol): {len(resto)}")
    print(f"  total a borrar: {len(borrar)}")
    print(f"  KEEP (se conservan, es_prueba=true): {len(keep)}")
    print(f"  protegidos (se conservan): {len(protegidos)}")
    print(f"  clases del seed seleccionadas: {len(ids_clases)} "
          f"(total marca {len(clases_info['total'])}, "
          f"excluidas {len(clases_info['excluidas'])})")
    print(f"  candidatos_boxmagic tenant 1: {candidatos_antes}")
    print(f"  tokens_migracion_boxmagic tenant 1: {tokens_antes}")
    print(f"  promociones_recuperacion de candidatos reales: {promos_reales_antes}")

    if args.manifest:
        ruta = escribir_manifest(args.manifest, borrar)
        print(f"\n[manifiesto] {ruta} ({len(borrar)} filas, sin datos sensibles)")

    _imprimir_keep(keep)
    _imprimir_transacciones_colgantes(
        transacciones_colgantes, monto_transacciones_colgantes)
    print(f"[colgantes] referencias colgantes actuales en BD: "
          f"{sum(refs_antes.values())} {refs_antes}")
    _imprimir_lista_borrado(borrar)

    return {
        "filas": filas,
        "seed": seed,
        "resto": resto,
        "keep": keep,
        "protegidos": protegidos,
        "borrar": borrar,
        "ids_borrar": ids_borrar,
        "ids_seed": ids_seed,
        "ids_resto": ids_resto,
        "ids_keep": ids_keep,
        "transacciones_colgantes": transacciones_colgantes,
        "ids_transacciones_colgantes": ids_transacciones_colgantes,
        "monto_transacciones_colgantes": monto_transacciones_colgantes,
        "refs_antes": refs_antes,
        "clases_info": clases_info,
        "ids_clases": ids_clases,
        "pasos": pasos,
        "ids_cand_fict": ids_cand_fict,
        "candidatos_antes": candidatos_antes,
        "tokens_antes": tokens_antes,
        "promos_reales_antes": promos_reales_antes,
        "antes": antes,
    }


def ejecutar_dry_run(conn, plan) -> int:
    """Cuenta lo que se borraría, sin ejecutar ningún DELETE ni UPDATE."""
    directos = contar_pasos(conn, plan["pasos"])
    directos["transacciones_financieras"] = (
        int(directos.get("transacciones_financieras", 0))
        + len(plan["transacciones_colgantes"]))
    cascada = estimar_cascada_dry_run(conn, plan["ids_borrar"])
    _imprimir_movimientos(plan["pasos"], directos, cascada)

    antes = plan["antes"]
    despues = {
        "a_borrar": 0,
        "seed": 0,
        "resto": 0,
        "keep": antes["keep"],
        "protegidos": antes["protegidos"],
        "total": antes["total"] - antes["a_borrar"],
    }
    _imprimir_usuarios(antes, despues, plan["candidatos_antes"],
                       plan["candidatos_antes"])
    if plan["candidatos_antes"] != CANDIDATOS_BOXMAGIC_ESPERADOS:
        print(f"[dry-run] aviso: candidatos_boxmagic={plan['candidatos_antes']} "
              f"(la rama de ensayo tenía {CANDIDATOS_BOXMAGIC_ESPERADOS}); es una "
              "referencia informativa: la verificación compara antes vs después "
              "y esta constante no aborta nada.")

    huerfanos = contar_huerfanos(conn)
    refs = contar_referencias_colgantes(conn)
    aforo = clases_reales_a_recalcular(conn, plan["ids_borrar"], plan["ids_clases"])
    _imprimir_chequeos(huerfanos, refs, aforo, plan["clases_info"])
    _imprimir_vaciados(contar_vaciados(conn))

    refs_antes_total = sum(plan["refs_antes"].values())
    print(f"\n[colgantes] transacciones a borrar: "
          f"{len(plan['transacciones_colgantes'])} | monto_total="
          f"{plan['monto_transacciones_colgantes']}")
    print(f"[colgantes] referencias colgantes antes (actuales en BD): "
          f"{refs_antes_total}")
    print(f"[colgantes] referencias colgantes después (proyectado): "
          f"{refs_antes_total}"
          + ("  (si >0, la simulación abortará con código 7)"
             if refs_antes_total else ""))
    print(f"\n[dry-run] KEEP: {len(plan['keep'])} cuenta(s) se marcarían "
          "es_prueba=true (UPDATE no ejecutado).")
    print("[dry-run] listado completo impreso arriba; no se ejecutó ningún "
          "DELETE ni UPDATE. La cascada real se mide con --simular-transaccion.")
    return EXIT_OK


def ejecutar_plan_aplicado(conn, plan) -> dict:
    """Ejecuta UPDATE KEEP + colgantes + DELETE y mide el resultado real.

    NO hace commit ni rollback: devuelve el resultado medido para que main
    revierta (dry-run/simulación) o confirme con COMMIT (`--aplicar`). Levanta
    ErrorReferencias (código 7) si el guard 7 falla; los demás fallos vuelven en
    `resultado["fallos"]` con `resultado["codigo"] = EXIT_CONTEO`.
    """
    tablas = list(dict.fromkeys(
        [p.tabla for p in plan["pasos"]] + list(TABLAS_CASCADA_SIN_PASO)))
    tablas_antes = contar_tablas(conn, tablas)
    huerfanos_antes = contar_huerfanos(conn)
    refs_antes = contar_referencias_colgantes(conn)
    aforo = clases_reales_a_recalcular(conn, plan["ids_borrar"], plan["ids_clases"])
    vaciados_antes = contar_vaciados(conn)
    keep_true_antes = sum(1 for u in plan["keep"] if u.get("es_prueba"))

    keep_marcadas = actualizar_keep(conn, plan["ids_keep"])
    borradas_colgantes = borrar_transacciones_colgantes(
        conn, plan["ids_transacciones_colgantes"])
    validar_guard_6(len(plan["transacciones_colgantes"]), borradas_colgantes)
    directos = ejecutar_pasos(conn, plan["pasos"])
    directos["transacciones_financieras"] = (
        int(directos.get("transacciones_financieras", 0)) + borradas_colgantes)

    tablas_despues = contar_tablas(conn, tablas)
    cascada = {}
    for tabla in tablas:
        removidas = tablas_antes[tabla] - tablas_despues[tabla]
        cascada[tabla] = max(0, removidas - int(directos.get(tabla, 0)))
    _imprimir_movimientos(plan["pasos"], directos, cascada)

    filas_despues = leer_usuarios_tenant(conn)
    clas_despues = clasificar_usuarios(filas_despues)
    borrar_restantes = clas_despues["borrar"]
    keep_despues = clas_despues["keep"]
    conceptos_despues = conceptos_borrado(
        filas_despues,
        [int(u["id"]) for u in borrar_restantes],
        [int(u["id"]) for u in keep_despues])
    keep_true_despues = sum(1 for u in keep_despues if u.get("es_prueba"))

    candidatos_despues = contar_candidatos(conn)
    tokens_despues = contar_tokens_migracion(conn)
    promos_reales_despues = contar_promociones_candidatos_reales(
        conn, plan["ids_cand_fict"])

    fallos = []
    if borrar_restantes:
        fallos.append(
            f"quedaron {len(borrar_restantes)} usuarios a borrar sin borrar")
    if conceptos_despues["a_borrar"] != 0:
        fallos.append("el conteo de usuarios a borrar después no es 0")
    if conceptos_despues["keep"] != plan["antes"]["keep"]:
        fallos.append("cambió el conteo de usuarios KEEP")
    if conceptos_despues["protegidos"] != plan["antes"]["protegidos"]:
        fallos.append("cambió el conteo de usuarios protegidos")
    if conceptos_despues["total"] != plan["antes"]["total"] - plan["antes"]["a_borrar"]:
        fallos.append("el total de usuarios no bajó exactamente por los borrados")
    if keep_marcadas != len(plan["ids_keep"]):
        fallos.append(
            f"UPDATE KEEP afectó {keep_marcadas} filas; se esperaban "
            f"{len(plan['ids_keep'])}")
    if keep_true_despues != len(keep_despues):
        fallos.append("alguna cuenta KEEP quedó con es_prueba != true")
    if int(directos.get("clases", 0)) != len(plan["ids_clases"]):
        fallos.append(
            "no se borraron todas las clases del seed seleccionadas "
            f"({directos.get('clases', 0)} de {len(plan['ids_clases'])})")
    if candidatos_despues != plan["candidatos_antes"]:
        fallos.append(
            f"candidatos_boxmagic cambió: {plan['candidatos_antes']} -> {candidatos_despues}")
    if tokens_despues != plan["tokens_antes"]:
        fallos.append(
            f"tokens_migracion_boxmagic cambió: {plan['tokens_antes']} -> {tokens_despues}")
    if promos_reales_despues != plan["promos_reales_antes"]:
        fallos.append(
            "promociones_recuperacion de candidatos reales cambió: "
            f"{plan['promos_reales_antes']} -> {promos_reales_despues}")

    huerfanos_despues = contar_huerfanos(conn)
    refs_despues = contar_referencias_colgantes(conn)
    validar_guard_7(refs_despues)
    if sum(huerfanos_despues.values()) > sum(huerfanos_antes.values()):
        fallos.append("aumentaron las filas huérfanas")
    if sum(refs_despues.values()) > sum(refs_antes.values()):
        fallos.append("aumentaron las referencias colgantes")

    print("\n[colgantes]")
    print(f"  transacciones borradas en el paso: {borradas_colgantes} "
          f"(esperadas {len(plan['transacciones_colgantes'])})")
    print(f"  monto eliminado: {plan['monto_transacciones_colgantes']}")
    print(f"  referencias colgantes antes: {sum(refs_antes.values())} {refs_antes}")
    print(f"  referencias colgantes después: {sum(refs_despues.values())} {refs_despues}")

    _imprimir_usuarios(plan["antes"], conceptos_despues,
                       plan["candidatos_antes"], candidatos_despues)
    _imprimir_chequeos(huerfanos_despues, refs_despues, aforo, plan["clases_info"])
    _imprimir_vaciados(vaciados_antes, contar_vaciados(conn))

    print("\n[guards de integridad]")
    imprimir_tabla(
        ("conteo", "antes", "después"),
        [
            ("usuarios a borrar", plan["antes"]["a_borrar"],
             conceptos_despues["a_borrar"]),
            ("KEEP es_prueba=true", keep_true_antes, keep_true_despues),
            ("transacciones colgantes borradas",
             len(plan["transacciones_colgantes"]), borradas_colgantes),
            ("candidatos_boxmagic", plan["candidatos_antes"], candidatos_despues),
            ("tokens_migracion_boxmagic", plan["tokens_antes"], tokens_despues),
            ("promociones de candidatos reales", plan["promos_reales_antes"],
             promos_reales_despues),
            ("huérfanos (total)", sum(huerfanos_antes.values()),
             sum(huerfanos_despues.values())),
            ("referencias colgantes (total)", sum(refs_antes.values()),
             sum(refs_despues.values())),
        ])

    if fallos:
        print("\n[conteos fuera de umbral]")
        for motivo in fallos:
            print(f"  - {motivo}")

    return {
        "codigo": EXIT_CONTEO if fallos else EXIT_OK,
        "fallos": fallos,
        "keep_marcadas": keep_marcadas,
        "keep_true_antes": keep_true_antes,
        "keep_true_despues": keep_true_despues,
        "borradas_colgantes": borradas_colgantes,
        "directos": directos,
        "cascada": cascada,
        "conceptos_despues": conceptos_despues,
        "candidatos_despues": candidatos_despues,
        "tokens_despues": tokens_despues,
        "promos_reales_despues": promos_reales_despues,
        "huerfanos_antes": huerfanos_antes,
        "huerfanos_despues": huerfanos_despues,
        "refs_antes": refs_antes,
        "refs_despues": refs_despues,
        "vaciados_antes": vaciados_antes,
        "vaciados_despues": contar_vaciados(conn),
    }


def ejecutar_simulacion(conn, plan) -> int:
    """Ejecuta el plan y deja que main haga ROLLBACK, incluso si todo salió bien."""
    resultado = ejecutar_plan_aplicado(conn, plan)
    if resultado["codigo"] != EXIT_OK:
        print("[simulación] ROLLBACK: no se persiste ningún cambio.")
        return resultado["codigo"]

    print(f"\n[simulación] UPDATE KEEP ({resultado['keep_marcadas']}) + "
          f"{resultado['borradas_colgantes']} transacciones colgantes + DELETE "
          "ejecutados y verificados. main hará ROLLBACK: no se persiste ningún "
          "cambio.")
    return EXIT_OK


def _etiqueta_destino(destino) -> str:
    """Texto del destino para los mensajes: 'PROD' o 'la rama'."""
    return "PROD" if str(destino or "") == "prod" else "la rama"


def _imprimir_resumen_aplicado(plan, resultado, destino="branch") -> None:
    """Resumen final del modo aplicar: conteos antes/después y lista de borrados."""
    refs_antes = sum(plan["refs_antes"].values())
    refs_despues = sum(resultado["refs_despues"].values())
    colgantes = len(plan["transacciones_colgantes"])
    print("\n" + "=" * 74)
    print(f"  RESUMEN DE LA LIMPIEZA APLICADA (COMMIT EN {_etiqueta_destino(destino)})")
    print("=" * 74)
    print(f"  usuarios borrados: {plan['antes']['a_borrar']} "
          f"(seed {plan['antes']['seed']} + resto {plan['antes']['resto']})")
    print(f"  KEEP marcadas es_prueba=true: {resultado['keep_marcadas']} "
          f"(antes {resultado['keep_true_antes']}, después "
          f"{resultado['keep_true_despues']})")
    print(f"  protegidos intactos: {resultado['conceptos_despues']['protegidos']}")
    print(f"  transacciones colgantes: proyectadas {colgantes} "
          f"({describir_colgantes(colgantes)}), borradas "
          f"{resultado['borradas_colgantes']}, monto "
          f"{plan['monto_transacciones_colgantes']}")
    print(f"  referencias colgantes antes: {refs_antes} | después: {refs_despues}")
    print(f"  candidatos_boxmagic: {plan['candidatos_antes']} -> "
          f"{resultado['candidatos_despues']}")
    print(f"  tokens_migracion_boxmagic: {plan['tokens_antes']} -> "
          f"{resultado['tokens_despues']}")
    _imprimir_movimientos(plan["pasos"], resultado["directos"],
                          resultado["cascada"])
    _imprimir_usuarios(plan["antes"], resultado["conceptos_despues"],
                       plan["candidatos_antes"], resultado["candidatos_despues"])
    _imprimir_vaciados(resultado["vaciados_antes"], resultado["vaciados_despues"])
    _imprimir_lista_borrado(plan["borrar"])
    print("\n[verificación] DENTRO de la transacción (antes del COMMIT): "
          "usuarios a borrar=0, "
          f"KEEP es_prueba=true={KEEP_ESPERADAS}, "
          f"protegidos={PROTEGIDOS_ESPERADOS}, "
          f"candidatos_boxmagic={plan['candidatos_antes']}->"
          f"{resultado['candidatos_despues']}, "
          "referencias colgantes=0, Fanny intacta (usuario 9 / pago 30 / "
          "transacción 2643).")
    print(f"[aplicar] limpieza APLICADA en {_etiqueta_destino(destino)} "
          "(único COMMIT).")


def _revertir(trans) -> None:
    """ROLLBACK defensivo: nunca se confirma algo que no pasó la verificación."""
    if trans is not None and getattr(trans, "is_active", False):
        trans.rollback()


def _releer_tras_commit(engine, plan, resultado, url: str = "") -> list:
    """Avisos de la relectura posterior. SÓLO informa: no cambia el código de salida."""
    avisos = []
    verif_conn = None
    try:
        verif_conn = engine.connect()
        avisos = verificar_commit_informativo(verif_conn, plan, resultado)
    except Exception as exc:  # noqa: BLE001 - la relectura no debe tumbar el proceso
        avisos = [("no se pudo releer tras el COMMIT: "
                   f"{type(exc).__name__}: {_sanitizar(exc, url)}")]
    finally:
        with contextlib.suppress(Exception):
            if verif_conn is not None:
                verif_conn.close()
    return avisos


def _aplicar_y_verificar(engine, conn, trans, plan, url: str = "",
                         destino: str = "branch",
                         candidatos_esperados=None) -> int:
    """Modo `--aplicar`: plan + verificación DENTRO de la transacción, un solo COMMIT.

    La verificación de integridad corre ANTES del COMMIT: si algo no cuadra se
    hace ROLLBACK y se devuelve EXIT_VERIFICACION (9); nunca se confirma un
    estado inconsistente. La relectura posterior es sólo informativa.
    """
    resultado = ejecutar_plan_aplicado(conn, plan)
    if resultado["codigo"] != EXIT_OK:
        _revertir(trans)
        print("\n[aplicar] ROLLBACK: los guards no pasaron; 0 cambios persistidos.")
        return resultado["codigo"]

    fallos = verificar_integridad(conn, plan, resultado, candidatos_esperados)
    if fallos:
        _revertir(trans)
        print("\n[verificación] ERROR (código 9): la transacción no pasó la "
              "verificación ANTES del COMMIT.")
        for motivo in fallos:
            print(f"  - {motivo}")
        print("[verificación] ROLLBACK: no se confirmó nada; la base queda intacta.")
        return EXIT_VERIFICACION

    trans.commit()
    print(f"\n[aplicar] COMMIT: UPDATE KEEP ({resultado['keep_marcadas']}) + "
          f"{resultado['borradas_colgantes']} transacciones colgantes + DELETE "
          f"persistidos en {_etiqueta_destino(destino)} tras verificar dentro de "
          "la misma transacción.")

    for aviso in _releer_tras_commit(engine, plan, resultado, url):
        print(f"[post-COMMIT][aviso] {aviso} (no cambia el código de salida)")

    _imprimir_resumen_aplicado(plan, resultado, destino)
    return EXIT_OK


# ══════════════════════════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════════════════════════
def main(argv=None) -> int:
    """Punto de entrada. El único COMMIT exige destino, frase y respaldo válidos."""
    args = parsear_args(argv)
    simular = bool(args.simular_transaccion)
    aplicar = bool(args.aplicar)
    prod = args.destino == "prod"
    modo = "APLICAR" if aplicar else ("simulación" if simular else "dry-run")
    print("=" * 74)
    print("  LIMPIEZA FASE 1 - FICTICIOS + RESTO (KEEP PROTEGIDO)")
    print("=" * 74)
    print(f"destino={args.destino}  modo={modo}")
    print(f"tenant={TENANT_ID}  max_usuarios={args.max_usuarios}")

    if args.max_usuarios <= 0:
        print("[guard] ABORTADO: --max-usuarios debe ser mayor que 0.")
        return EXIT_CONFIG
    if args.candidatos_esperados is not None and args.candidatos_esperados < 0:
        print("[guard] ABORTADO: --candidatos-esperados no puede ser negativo.")
        return EXIT_CONFIG
    if args.candidatos_esperados is not None and not aplicar:
        print("[aviso] --candidatos-esperados sólo se valida con --aplicar "
              "(la verificación corre antes del COMMIT).")

    # `--destino prod` ya no está bloqueado de plano, pero sólo admite dos modos:
    # el dry-run de simulación (ROLLBACK) y el aplicar confirmado con respaldo.
    # Cualquier otro uso (incluido el dry-run que no toca la base) aborta con 2.
    if prod and not (simular or aplicar):
        print("[guard] ABORTADO: --destino prod sólo admite --simular-transaccion "
              f"(dry-run con ROLLBACK) o --aplicar --confirmar "
              f"\"{CONFIRMAR_APLICAR_PROD}\" --respaldo <ruta.dump>.")
        return EXIT_CONFIG
    if not prod and args.respaldo:
        print("[guard] ABORTADO: --respaldo sólo aplica a --destino prod.")
        return EXIT_CONFIG

    try:
        validar_confirmacion_aplicar(args)
    except ErrorConfirmacion as exc:
        print(f"[guard] ABORTADO (código {EXIT_CONFIRMACION}): {_sanitizar(exc)}")
        return EXIT_CONFIRMACION

    if aplicar and prod:
        try:
            respaldo = validar_respaldo(args.respaldo)
        except ErrorRespaldo as exc:
            print(f"[guard] ABORTADO (código {EXIT_RESPALDO}): {_sanitizar(exc)}")
            return EXIT_RESPALDO
        print(f"[respaldo] verificado con pg_restore --list: {respaldo}")

    url = ""
    try:
        url = obtener_url_prod() if prod else obtener_url_rama()
        ids_entorno = cargar_ids_entorno()
        if prod:
            validar_url_prod(url, ids_entorno)
        else:
            validar_url_rama(url, ids_entorno)
    except ErrorConfig as exc:
        print(f"[guard] ABORTADO: {_sanitizar(exc, url)}")
        return EXIT_CONFIG

    try:
        engine = crear_engine(url)
    except Exception as exc:  # noqa: BLE001 - se reporta sin filtrar la URL
        print(f"[error] no se pudo preparar la conexión: {_sanitizar(exc, url)}")
        return EXIT_INESPERADO

    conn = None
    trans = None
    try:
        conn = engine.connect()
        trans = conn.begin()
        plan = preparar_plan(conn, args)
        if aplicar:
            return _aplicar_y_verificar(engine, conn, trans, plan, url,
                                        args.destino, args.candidatos_esperados)
        codigo = ejecutar_simulacion(conn, plan) if simular else ejecutar_dry_run(conn, plan)
        if trans.is_active:
            trans.rollback()
        print("\n[rollback] transacción revertida: 0 cambios persistidos.")
        return codigo
    except ErrorProtegido as exc:
        print(f"[guard] ABORTADO: {_sanitizar(exc, url)}")
        return EXIT_PROTEGIDO
    except ErrorConteo as exc:
        print(f"[guard] ABORTADO (conteos): {_sanitizar(exc, url)}")
        return EXIT_CONTEO
    except ErrorColgantes as exc:
        print(f"[guard 6] ABORTADO: {_sanitizar(exc, url)}")
        return EXIT_COLGANTES
    except ErrorReferencias as exc:
        print(f"[guard 7] ABORTADO: {_sanitizar(exc, url)}")
        return EXIT_REFERENCIAS
    except ErrorConfig as exc:
        print(f"[guard] ABORTADO: {_sanitizar(exc, url)}")
        return EXIT_CONFIG
    except Exception as exc:  # noqa: BLE001 - la fase 1 debe reportar y revertir
        print(f"[error] {type(exc).__name__}: {_sanitizar(exc, url)}")
        return EXIT_INESPERADO
    finally:
        if trans is not None and trans.is_active:
            with contextlib.suppress(Exception):
                trans.rollback()
        with contextlib.suppress(Exception):
            if conn is not None:
                conn.close()
        with contextlib.suppress(Exception):
            engine.dispose()


if __name__ == "__main__":
    sys.exit(main())

