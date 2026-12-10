"""Asigna el CÓDIGO DE REFERIDO a UN alumno (por correo) que ya activó sin código.

Caso puntual: un alumno que activó su cuenta desde el link del padrón ANTES del
arreglo de `completar_activacion` (que ahora asigna el código solo al activar). Para
el resto de los alumnos no hace falta: el fix ya lo hace en el alta.

Por defecto es SIMULACIÓN (no escribe). Con `--aplicar` escribe y hace commit, y exige
`--confirmar-host` igual al hostname de la base (fail-closed: no se aplica a ciegas).

Sólo toca alumnos (rol alumno). Nunca admin ni coach. Imprime SÓLO el hostname de la
base (nunca la URL ni la contraseña).

Uso:
    py -3.12 backend/scripts/asignar_codigo_referido_alumno.py --correo ricardo@box.cl
    py -3.12 backend/scripts/asignar_codigo_referido_alumno.py --correo ricardo@box.cl \\
        --aplicar --confirmar-host <hostname-de-la-base>
"""
from __future__ import annotations

import argparse
import sys
from urllib.parse import urlsplit

from sqlalchemy import func

from app.models.referidos import CodigoReferido
from app.models.usuario import RolUsuario, Usuario
from app.services.referidos_service import asignar_codigo_referido

try:  # consola de Windows: evita cp1252 al pipear la salida
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

EXIT_OK = 0
EXIT_CONFIG = 2   # confirmación de host inválida con --aplicar
EXIT_DATOS = 4    # no se puede resolver el alumno (no existe / no alumno / varios)


def normalizar_correo(valor) -> str:
    return str(valor or "").strip().lower()


def es_alumno(usuario) -> bool:
    rol = getattr(usuario, "rol", None)
    return getattr(rol, "value", rol) == RolUsuario.alumno.value


def hostname_de_url(url: str) -> str:
    """Hostname de la URL de conexión (NUNCA la URL completa ni la contraseña)."""
    return (urlsplit(str(url or "")).hostname or "").lower()


def parsear_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Asigna el código de referido a UN alumno (por correo).")
    parser.add_argument("--correo", required=True,
                        help="Correo del alumno (se normaliza: lower + strip).")
    parser.add_argument("--aplicar", action="store_true",
                        help="Escribe en la base (por defecto es SIMULACIÓN).")
    parser.add_argument("--confirmar-host", default="",
                        help="Hostname EXACTO de la base, requerido con --aplicar.")
    return parser.parse_args(argv)


def _usuarios_por_correo(db, correo_norm):
    """Todos los usuarios (de cualquier rol) con ese correo normalizado."""
    return (
        db.query(Usuario)
        .filter(func.lower(func.trim(Usuario.correo)) == correo_norm)
        .all()
    )


def ejecutar(db, *, correo, aplicar, confirmar_host, host, out=print) -> int:
    """Lógica completa sobre una sesión YA abierta (no conoce settings ni abre engine).

    Es lo que prueban los tests con dobles de sesión. Devuelve el código de salida.
    """
    correo_norm = normalizar_correo(correo)
    out(f"Base de datos (host): {host}")

    # Fail-closed: con --aplicar el host de la base tiene que coincidir EXACTO.
    if aplicar and confirmar_host != host:
        out("[guard] ABORTADO: con --aplicar, --confirmar-host debe coincidir EXACTO "
            "con el hostname de la base. No se escribió nada.")
        return EXIT_CONFIG

    filas = _usuarios_por_correo(db, correo_norm)
    alumnos = [u for u in filas if es_alumno(u)]

    if not filas:
        out(f"[abortado] No existe ningún usuario con el correo {correo_norm!r}.")
        return EXIT_DATOS
    if not alumnos:
        out(f"[abortado] El correo {correo_norm!r} existe pero NO es de un alumno "
            "(admin/coach). No se toca.")
        return EXIT_DATOS
    if len(alumnos) > 1:
        out(f"[abortado] Hay {len(alumnos)} alumnos con el correo {correo_norm!r}; "
            "no se puede elegir uno. No se escribió nada.")
        return EXIT_DATOS

    alumno = alumnos[0]
    existente = (db.query(CodigoReferido)
                 .filter(CodigoReferido.usuario_id == alumno.id)
                 .first())
    if existente is not None:
        out(f"[ok] El alumno #{alumno.id} ya tiene código de referido: "
            f"{existente.codigo}. No se hace nada.")
        return EXIT_OK

    if not aplicar:
        out(f"[SIMULACIÓN] Se asignaría un código de referido al alumno #{alumno.id} "
            f"({correo_norm}). No se escribió nada. Para aplicarlo: "
            f"--aplicar --confirmar-host {host}.")
        return EXIT_OK

    fila = asignar_codigo_referido(db, alumno)
    db.commit()
    codigo = getattr(fila, "codigo", None)
    out(f"[APLICADO] Código de referido asignado al alumno #{alumno.id}: {codigo}")
    return EXIT_OK


def main(argv=None) -> int:
    args = parsear_args(argv)
    # Imports de infraestructura DENTRO de main: importar el módulo (tests) no abre
    # engine ni conexión.
    from app.core.config import settings
    from app.db.database import SessionLocal

    host = hostname_de_url(getattr(settings, "DATABASE_URL", ""))
    db = SessionLocal()
    try:
        return ejecutar(db, correo=args.correo, aplicar=args.aplicar,
                        confirmar_host=args.confirmar_host, host=host)
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
