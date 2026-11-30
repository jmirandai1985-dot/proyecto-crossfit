"""Carga en `recuperacion` el padrón BoxMagic que HOY no está en `activacion`.

FASE 1: sólo simulación en una rama de Neon. `--destino prod` aborta con 2.
La pestaña de activación es INTOCABLE: se lee antes, se excluye del upsert y se
verifica que su conjunto de filas (id, correo, nombre, estado, grupo) no cambió.

Qué hace
--------
1. Lee el Excel del 2026-11-05 (hoja 1, columnas `Nombre`, `Email`, `Estado`) con
   el mismo esquema del importador. Normaliza el correo (lower + strip).
2. Antes de escribir, lee de la base los correos de `candidatos_boxmagic` del
   tenant 1 con `grupo = 'activacion'`.
3. Guard 1: ese grupo debe tener EXACTAMENTE 129 filas; si no, aborta con 5.
4. Guard 2: si un correo del Excel está en activación, se omite y se cuenta como
   "protegido". No se modifica esa fila.
5. Guard 3: si el Excel tiene correos duplicados, aborta con 4.
6. Para el resto: upsert por `(tenant_id=1, correo)` con `grupo='recuperacion'`,
   `nombre` y `estado_boxmagic` del Excel. No se borra ninguna fila.
7. Con `--aplicar` (y `--confirmar "APLICAR RAMA"`) escribe SÓLO en la rama,
   verifica que activación siga en 129 y con el mismo conjunto, y recién ahí
   hace commit. Sin `--aplicar` es dry-run y no hace commit.

Uso:
    py -3.12 backend/scripts/cargar_recuperacion_boxmagic.py --destino branch --dry-run
    py -3.12 backend/scripts/cargar_recuperacion_boxmagic.py --destino branch \\
        --aplicar --confirmar "APLICAR RAMA"

La URL se lee SÓLO de `LIMPIEZA_BRANCH_URL` (postgresql://, Neon, sin -pooler).
Nunca se imprime la URL ni se conecta a PROD/TEST.
"""
from __future__ import annotations

import argparse
import contextlib
import importlib
import os
import re
import sys
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

with contextlib.suppress(AttributeError, OSError):
    # Consola de Windows: evita cp1252 al pipear la salida.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BACKEND_DIR = Path(__file__).resolve().parents[1]
ARCHIVO_POR_DEFECTO = BACKEND_DIR / "data" / "candidatos_boxmagic_2026-11-05.xlsx"

TENANT_ID = 1
ACTIVACION_ESPERADA = 129
GRUPO_ACTIVACION = "activacion"
GRUPO_RECUPERACION = "recuperacion"
CONFIRMAR_APLICAR = "APLICAR RAMA"

# Mismo vocabulario que el modelo/importador. Se repite acá para que el script
# no importe `app.db.database` ni cree un engine con `settings.DATABASE_URL`.
ESTADOS_BOXMAGIC = ("Activo", "Inactivo", "Congelado", "Nuevo", "Prueba")

ALIAS_COLUMNAS = {
    "nombre": ("nombre", "nombres", "nombre completo"),
    "correo": ("email", "e mail", "correo", "correo electronico"),
    "estado": ("estado",),
}

EXIT_OK = 0
EXIT_CONFIG = 2
EXIT_DATOS = 4
EXIT_CONTEO = 5


class ErrorConfig(RuntimeError):
    """Falta configuración o la URL no es la rama permitida."""


class ErrorConteo(RuntimeError):
    """El grupo activacion no tiene exactamente 129 filas o cambió."""


@dataclass(frozen=True)
class FilaExcel:
    """Una fila usable del Excel (sin datos sensibles adicionales)."""

    nombre: str
    correo: str
    estado_boxmagic: str


@dataclass
class ResultadoExcel:
    """Lectura del Excel, sin tocar la base."""

    filas: list = field(default_factory=list)
    saltadas: list = field(default_factory=list)
    duplicados: list = field(default_factory=list)
    estados_raros: list = field(default_factory=list)
    total_filas: int = 0


@dataclass
class PlanCarga:
    """Clasificación de las filas del Excel contra la base."""

    nuevas: list = field(default_factory=list)          # [FilaExcel]
    actualizadas: list = field(default_factory=list)    # [(FilaExcel, existente)]
    sin_cambios: list = field(default_factory=list)     # [(FilaExcel, existente)]
    protegidas: list = field(default_factory=list)      # [FilaExcel] (están en activación)


# ══════════════════════════════════════════════════════════════════════════
#  PARTE PURA (tests sin base)
# ══════════════════════════════════════════════════════════════════════════
def normalizar_correo(valor) -> str:
    """Correo canónico: sin espacios alrededor y en minúsculas."""
    return str(valor or "").strip().lower()


def estado_canonico(estado) -> str:
    """Estado con la grafía canónica del modelo; uno raro se conserva recortado."""
    limpio = str(estado or "").strip()
    if not limpio:
        return ""
    for canonico in ESTADOS_BOXMAGIC:
        if limpio.lower() == canonico.lower():
            return canonico
    return limpio


def _sin_acentos(texto) -> str:
    """Texto comparable: sin acentos, sin signos y en minúsculas."""
    normal = unicodedata.normalize("NFKD", str(texto or ""))
    limpio = "".join(c for c in normal if not unicodedata.combining(c))
    limpio = "".join(c if (c.isalnum() or c.isspace()) else " " for c in limpio)
    return " ".join(limpio.lower().split())


def _texto(valor) -> str:
    """Celda -> texto recortado, sin los 'nan'/'None' de las celdas vacías."""
    if valor is None:
        return ""
    texto = str(valor).strip()
    return "" if texto.lower() in ("nan", "none", "nat") else texto


def _buscar_columna(columnas, clave):
    """Nombre real de la columna que corresponde a `clave` (None si no está)."""
    disponibles = {_sin_acentos(columna): columna for columna in columnas}
    for alias in ALIAS_COLUMNAS[clave]:
        if alias in disponibles:
            return disponibles[alias]
    return None


def leer_excel(ruta) -> ResultadoExcel:
    """Lee la hoja 1 con el esquema del importador. NO toca la base.

    - sin nombre o sin correo -> se saltea y se reporta por número de fila;
    - correo duplicado -> se reporta (el llamador aborta con 4);
    - estado raro -> se importa igual y se reporta.
    """
    from openpyxl import load_workbook

    libro = load_workbook(ruta, read_only=True, data_only=True)
    hoja = libro.worksheets[0]
    filas_excel = hoja.iter_rows(values_only=True)

    encabezado = None
    for fila in filas_excel:
        if fila and any(_texto(celda) for celda in fila):
            encabezado = fila
            break
    if encabezado is None:
        libro.close()
        raise ValueError("el Excel está vacío")

    columnas = list(encabezado)
    col_nombre = _buscar_columna(columnas, "nombre")
    col_correo = _buscar_columna(columnas, "correo")
    col_estado = _buscar_columna(columnas, "estado")
    faltantes = [nombre for nombre, columna in (
        ("Nombre", col_nombre), ("Email", col_correo), ("Estado", col_estado),
    ) if columna is None]
    if faltantes:
        libro.close()
        raise ValueError(
            "al Excel le faltan columnas obligatorias: " + ", ".join(faltantes)
            + ". Columnas encontradas: " + ", ".join(str(c) for c in columnas))

    idx_nombre = columnas.index(col_nombre)
    idx_correo = columnas.index(col_correo)
    idx_estado = columnas.index(col_estado)

    resultado = ResultadoExcel()
    vistos = set()
    numero = 1  # el encabezado fue la fila 1
    for fila in filas_excel:
        numero += 1
        if not fila or all(not _texto(celda) for celda in fila):
            continue
        resultado.total_filas += 1
        nombre = " ".join(_texto(fila[idx_nombre]).split())
        correo = normalizar_correo(_texto(fila[idx_correo]))
        estado_crudo = _texto(fila[idx_estado])

        motivos = []
        if not nombre:
            motivos.append("sin nombre")
        if not correo:
            motivos.append("sin correo")
        if motivos:
            resultado.saltadas.append({"fila": numero, "motivo": " y ".join(motivos)})
            continue

        if correo in vistos:
            resultado.duplicados.append({"fila": numero, "correo": correo})
            continue
        vistos.add(correo)

        estado_boxmagic = estado_canonico(estado_crudo) or "Activo"
        if estado_boxmagic.lower() not in {e.lower() for e in ESTADOS_BOXMAGIC}:
            resultado.estados_raros.append(
                {"fila": numero, "estado": estado_boxmagic})
        resultado.filas.append(FilaExcel(
            nombre=nombre, correo=correo, estado_boxmagic=estado_boxmagic))

    libro.close()
    return resultado


def clasificar(filas, activacion_correos, existentes) -> PlanCarga:
    """Decide nuevas/actualizadas/sin cambios/protegidas sin escribir nada.

    `activacion_correos` son los correos normalizados del grupo activación.
    `existentes` son dicts con id/correo/nombre/estado_boxmagic/grupo.
    """
    protegidos = {normalizar_correo(c) for c in activacion_correos or () if c}
    por_correo = {}
    for fila in existentes or ():
        correo = normalizar_correo(fila.get("correo"))
        if correo:
            por_correo[correo] = fila

    plan = PlanCarga()
    for fila in filas or ():
        actual = por_correo.get(fila.correo)
        # Doble candado: por correo de activación y por el grupo leído de la base.
        if fila.correo in protegidos or (
                actual is not None and actual.get("grupo") == GRUPO_ACTIVACION):
            plan.protegidas.append(fila)
            continue
        if actual is None:
            plan.nuevas.append(fila)
            continue
        deseado = (fila.nombre, fila.estado_boxmagic, GRUPO_RECUPERACION)
        actual_tupla = (
            actual.get("nombre"), actual.get("estado_boxmagic"), actual.get("grupo"))
        if actual_tupla == deseado:
            plan.sin_cambios.append((fila, actual))
        else:
            plan.actualizadas.append((fila, actual))
    return plan


def proyectar_recuperacion(recuperacion_antes: int, plan: PlanCarga) -> int:
    """Conteo esperado de recuperación tras aplicar el plan (sin escribir)."""
    cambian_de_grupo = sum(
        1 for _, actual in plan.actualizadas
        if actual.get("grupo") != GRUPO_RECUPERACION)
    return int(recuperacion_antes) + len(plan.nuevas) + cambian_de_grupo


# ══════════════════════════════════════════════════════════════════════════
#  CONFIGURACIÓN Y GUARDS (sin abrir conexión)
# ══════════════════════════════════════════════════════════════════════════
def _sanitizar(texto, url: str = "") -> str:
    """Quita URLs y contraseñas de cualquier mensaje de error."""
    limpio = str(texto or "")
    if url:
        limpio = limpio.replace(url, "<URL oculta>")
    limpio = re.sub(r"(?i)postgres(?:ql)?://\S+", "<URL oculta>", limpio)
    limpio = re.sub(r"(?i)(password\s*=\s*)\S+", r"\1***", limpio)
    return limpio


def obtener_url_rama(env=None) -> str:
    """Lee `LIMPIEZA_BRANCH_URL`; aborta si no está definida."""
    valor = str((env or os.environ).get("LIMPIEZA_BRANCH_URL", "") or "").strip()
    if not valor:
        raise ErrorConfig(
            "LIMPIEZA_BRANCH_URL no está definida. Abortando: esta fase sólo puede "
            "conectarse a la rama directa de Neon declarada explícitamente.")
    return valor


def cargar_ids_entorno() -> dict:
    """Lee de `app.core.config` los endpoints conocidos y las URLs configuradas."""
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


def validar_formato_url(url: str) -> str:
    """Valida esquema/host y devuelve el host; no lee config ni conecta."""
    try:
        partes = urlsplit(url)
        host = (partes.hostname or "").lower()
    except ValueError as exc:
        raise ErrorConfig(f"LIMPIEZA_BRANCH_URL no es una URL válida: {exc}") from exc
    if partes.scheme != "postgresql":
        raise ErrorConfig("LIMPIEZA_BRANCH_URL debe ser una URL postgresql://")
    if not host:
        raise ErrorConfig("LIMPIEZA_BRANCH_URL no tiene host")
    if "-pooler" in host:
        raise ErrorConfig(
            "LIMPIEZA_BRANCH_URL usa el host -pooler. Esta fase exige la URL DIRECTA.")
    if "neon.tech" not in host:
        raise ErrorConfig("LIMPIEZA_BRANCH_URL no apunta a un host de Neon")
    return host


def validar_url_rama(url: str, ids: dict) -> None:
    """Fail-closed: postgresql://, Neon directo (sin -pooler), nunca PROD/TEST."""
    host = validar_formato_url(url)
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


def crear_engine(url: str):
    """Engine aislado (NullPool) SOLO para la URL de la rama."""
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool

    return create_engine(
        url, poolclass=NullPool, echo=False,
        connect_args={"connect_timeout": 15},
    )


# ══════════════════════════════════════════════════════════════════════════
#  BASE: lecturas, upsert y verificación de activación
# ══════════════════════════════════════════════════════════════════════════
def _exec(conn, sql: str, params: dict | None = None):
    """Ejecuta SQL fijo con parámetros (nunca interpola valores)."""
    from sqlalchemy import text

    return conn.execute(text(sql), params or {})


def _scalar(conn, sql: str, params: dict | None = None) -> int:
    """Primer valor de la consulta, convertido a int (0 si NULL)."""
    return int(_exec(conn, sql, params).scalar() or 0)


def leer_activacion(conn) -> list:
    """Filas del grupo activación del tenant 1 (id, correo, nombre, estado, grupo)."""
    filas = _exec(
        conn,
        "SELECT id, correo, nombre, estado_boxmagic, grupo "
        "FROM candidatos_boxmagic WHERE tenant_id = :tenant "
        "AND grupo = :grupo ORDER BY id",
        {"tenant": TENANT_ID, "grupo": GRUPO_ACTIVACION},
    ).fetchall()
    return [dict(f._mapping) for f in filas]


def leer_candidatos(conn) -> list:
    """Todas las filas del padrón del tenant 1, para clasificar el upsert."""
    filas = _exec(
        conn,
        "SELECT id, correo, nombre, estado_boxmagic, grupo "
        "FROM candidatos_boxmagic WHERE tenant_id = :tenant ORDER BY id",
        {"tenant": TENANT_ID},
    ).fetchall()
    return [dict(f._mapping) for f in filas]


def contar_grupo(conn, grupo: str) -> int:
    """Cuántos candidatos del tenant 1 están en `grupo`."""
    return _scalar(
        conn,
        "SELECT count(*) FROM candidatos_boxmagic "
        "WHERE tenant_id = :tenant AND grupo = :grupo",
        {"tenant": TENANT_ID, "grupo": grupo},
    )


def aplicar_plan(conn, plan: PlanCarga) -> tuple:
    """INSERT de nuevas y UPDATE de las que cambian. No toca activación."""
    insertadas = actualizadas = 0
    for fila in plan.nuevas:
        _exec(
            conn,
            "INSERT INTO candidatos_boxmagic "
            "(tenant_id, nombre, correo, estado_boxmagic, grupo, origen) "
            "VALUES (:tenant, :nombre, :correo, :estado, :grupo, 'boxmagic')",
            {"tenant": TENANT_ID, "nombre": fila.nombre, "correo": fila.correo,
             "estado": fila.estado_boxmagic, "grupo": GRUPO_RECUPERACION},
        )
        insertadas += 1
    for fila, actual in plan.actualizadas:
        _exec(
            conn,
            "UPDATE candidatos_boxmagic SET nombre = :nombre, "
            "estado_boxmagic = :estado, grupo = :grupo "
            "WHERE id = :id AND tenant_id = :tenant",
            {"id": actual.get("id"), "tenant": TENANT_ID, "nombre": fila.nombre,
             "estado": fila.estado_boxmagic, "grupo": GRUPO_RECUPERACION},
        )
        actualizadas += 1
    return insertadas, actualizadas


def _snapshot_activacion(filas) -> set:
    """Conjunto completo de filas de activación (id, correo normalizado y datos)."""
    return {
        (
            f.get("id"),
            normalizar_correo(f.get("correo")),
            f.get("nombre"),
            f.get("estado_boxmagic"),
            f.get("grupo"),
        )
        for f in filas or ()
    }


def verificar_activacion(conn, antes) -> tuple:
    """True si activación sigue en 129 y con el MISMO conjunto de filas."""
    despues = leer_activacion(conn)
    ok = (
        len(despues) == ACTIVACION_ESPERADA
        and _snapshot_activacion(antes) == _snapshot_activacion(despues)
    )
    return ok, despues


def ejecutar(conn, filas, aplicar: bool) -> int:
    """Lee la base, clasifica y (si `aplicar`) escribe y verifica. No cierra conn."""
    activacion_antes = leer_activacion(conn)
    print(f"\n[activación] antes: {len(activacion_antes)} "
          f"(esperado {ACTIVACION_ESPERADA})")
    if len(activacion_antes) != ACTIVACION_ESPERADA:
        print(f"[guard] ABORTADO: activación tiene {len(activacion_antes)} filas; "
              f"debe tener exactamente {ACTIVACION_ESPERADA}. No se escribió nada.")
        return EXIT_CONTEO

    recuperacion_antes = contar_grupo(conn, GRUPO_RECUPERACION)
    existentes = leer_candidatos(conn)
    activacion_correos = {
        normalizar_correo(f.get("correo")) for f in activacion_antes if f.get("correo")}
    plan = clasificar(filas, activacion_correos, existentes)

    print("\n[plan]")
    print(f"  filas usables del Excel:              {len(filas)}")
    print(f"  nuevas a crear:                       {len(plan.nuevas)}")
    print(f"  existentes a actualizar:              {len(plan.actualizadas)}")
    print(f"  existentes sin cambios:               {len(plan.sin_cambios)}")
    print(f"  protegidas (omitidas por activación): {len(plan.protegidas)}")

    print(f"\n[recuperación] antes: {recuperacion_antes}")
    if not aplicar:
        print(f"[activación] después (proyectada): {len(activacion_antes)}")
        print(f"[recuperación] después (proyectada): "
              f"{proyectar_recuperacion(recuperacion_antes, plan)}")
        print("\n[DRY-RUN] no se ejecutó ningún INSERT/UPDATE ni commit.")
        return EXIT_OK

    aplicar_plan(conn, plan)
    ok, activacion_despues = verificar_activacion(conn, activacion_antes)
    recuperacion_despues = contar_grupo(conn, GRUPO_RECUPERACION)
    print(f"\n[activación] después: {len(activacion_despues)}")
    print(f"[activación] conjunto id/correo/datos sin cambios: {'SI' if ok else 'NO'}")
    print(f"[recuperación] después: {recuperacion_despues}")

    if not ok:
        print("[guard] ABORTADO: activación cambió. Se hará ROLLBACK; no se persiste nada.")
        return EXIT_CONTEO

    conn.commit()
    ok_post, activacion_post = verificar_activacion(conn, activacion_antes)
    print(f"\n[post-commit] activación: {len(activacion_post)}")
    print(f"[post-commit] conjunto id/correo/datos sin cambios: "
          f"{'SI' if ok_post else 'NO'}")
    if not ok_post:
        print("[CRITICO] activación cambió después del commit. Revisar la rama.")
        return EXIT_CONTEO
    print("\n[COMMIT] cambios persistidos en la rama. Activación intacta.")
    return EXIT_OK


def imprimir_lectura(resultado: ResultadoExcel, archivo) -> None:
    """Resumen del Excel ANTES de tocar la base (sin nombres)."""
    print("=" * 74)
    print(f"Excel: {archivo}")
    print(f"Filas del Excel: {resultado.total_filas}")
    print(f"Filas usables:   {len(resultado.filas)}")
    print(f"Saltadas (sin nombre o sin correo): {len(resultado.saltadas)}")
    for fila in resultado.saltadas:
        print(f"   - fila {fila['fila']}: {fila['motivo']}")
    if resultado.duplicados:
        print(f"Correos duplicados en el Excel: {len(resultado.duplicados)}")
        for fila in resultado.duplicados:
            print(f"   - fila {fila['fila']}: {fila['correo']}")
    if resultado.estados_raros:
        print(f"Estados fuera de {ESTADOS_BOXMAGIC}: {len(resultado.estados_raros)}")
        for fila in resultado.estados_raros:
            print(f"   - fila {fila['fila']}: '{fila['estado']}' (se importa igual)")
    por_estado = Counter(f.estado_boxmagic for f in resultado.filas)
    print("Por estado: " + ", ".join(
        f"{estado}={cantidad}" for estado, cantidad in sorted(por_estado.items())))
    print("=" * 74)


def parsear_args(argv=None):
    """CLI: --destino obligatorio, dry-run por defecto y --aplicar confirmado."""
    parser = argparse.ArgumentParser(
        description="Carga en recuperación el padrón BoxMagic que no está en activación.")
    parser.add_argument("--destino", choices=("branch", "prod"), required=True,
                        help="branch = rama directa de Neon; prod queda BLOQUEADO.")
    parser.add_argument("--archivo", default=str(ARCHIVO_POR_DEFECTO),
                        help="Excel del padrón (default: backend/data/...2026-11-05.xlsx).")
    modo = parser.add_mutually_exclusive_group()
    modo.add_argument("--dry-run", action="store_true",
                      help="Sólo simula y cuenta (modo por defecto).")
    modo.add_argument("--aplicar", action="store_true",
                      help=f"Escribe en la rama; exige --confirmar '{CONFIRMAR_APLICAR}'.")
    parser.add_argument("--confirmar", default="",
                        help=f"Frase exacta requerida con --aplicar: '{CONFIRMAR_APLICAR}'.")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    """Punto de entrada. Nunca conecta fuera de LIMPIEZA_BRANCH_URL."""
    args = parsear_args(argv)
    aplicar = bool(args.aplicar)
    print("=" * 74)
    print("  CARGA DEL GRUPO RECUPERACIÓN - PADRÓN BOXMAGIC (TENANT 1)")
    print("=" * 74)
    print(f"destino={args.destino}  modo={'APLICAR' if aplicar else 'dry-run'}")

    if args.destino == "prod":
        print("[guard] ABORTADO: --destino prod está BLOQUEADO en esta fase.")
        return EXIT_CONFIG
    if aplicar and args.confirmar != CONFIRMAR_APLICAR:
        print(f"[guard] ABORTADO: --aplicar exige --confirmar \"{CONFIRMAR_APLICAR}\".")
        return EXIT_CONFIG

    url = ""
    try:
        url = obtener_url_rama()
        validar_formato_url(url)
        ids_entorno = cargar_ids_entorno()
        validar_url_rama(url, ids_entorno)
    except ErrorConfig as exc:
        print(f"[guard] ABORTADO: {_sanitizar(exc, url)}")
        return EXIT_CONFIG

    archivo = Path(args.archivo)
    if not archivo.is_absolute():
        archivo = BACKEND_DIR / archivo
    if not archivo.is_file():
        print(f"[error] no existe el Excel: {archivo}")
        return EXIT_DATOS

    try:
        resultado = leer_excel(archivo)
    except (ValueError, OSError) as exc:
        print(f"[error] no se pudo leer el Excel: {_sanitizar(exc, url)}")
        return EXIT_DATOS
    imprimir_lectura(resultado, archivo)

    if resultado.duplicados:
        print("[guard] ABORTADO: el Excel tiene correos duplicados. "
              "No se escribió nada.")
        return EXIT_DATOS

    try:
        engine = crear_engine(url)
    except Exception as exc:  # noqa: BLE001 - se reporta sin filtrar la URL
        print(f"[error] no se pudo preparar la conexión: {_sanitizar(exc, url)}")
        return EXIT_DATOS

    conn = None
    trans = None
    try:
        conn = engine.connect()
        trans = conn.begin()
        return ejecutar(conn, resultado.filas, aplicar)
    except ErrorConteo as exc:
        print(f"[guard] ABORTADO (conteos): {_sanitizar(exc, url)}")
        return EXIT_CONTEO
    except ErrorConfig as exc:
        print(f"[guard] ABORTADO: {_sanitizar(exc, url)}")
        return EXIT_CONFIG
    except Exception as exc:  # noqa: BLE001 - la fase 1 reporta y revierte
        print(f"[error] {type(exc).__name__}: {_sanitizar(exc, url)}")
        return EXIT_DATOS
    finally:
        if trans is not None and trans.is_active:
            with contextlib.suppress(Exception):
                trans.rollback()
            print("[rollback] transacción revertida: 0 cambios persistidos.")
        with contextlib.suppress(Exception):
            if conn is not None:
                conn.close()
        with contextlib.suppress(Exception):
            engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
