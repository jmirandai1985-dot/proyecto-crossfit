"""Alta de usuarios desde el panel: aviso a la campana y quién puede ver al autor.

Dos reglas PURAS (sin BD ni FastAPI) que usa `api/v1/usuarios.py`:

1. `mensaje_alumno_creado_por_admin(...)`: texto EXACTO del aviso que reciben
   TODOS los administradores activos del box (incluido el que hizo el alta)
   cuando un administrador crea a un ALUMNO con `POST /api/v1/usuarios/`.
   Va sin emojis.
2. `puede_ver_creado_por(rol)`: `creado_por_nombre` es dato del PERSONAL del
   box (administrador o coach). A un alumno (su propio perfil) no se le expone,
   aunque hoy `GET /usuarios/{id}` ya sea solo-admin: la regla queda explícita y
   probada para que un cambio de permisos no filtre el nombre en silencio.
"""
from typing import Final

# Roles de personal del box que pueden ver quién creó a un usuario.
ROLES_QUE_VEN_CREADO_POR: Final[tuple] = ("admin", "administrador", "coach")


def mensaje_alumno_creado_por_admin(nombre_admin: str, nombre_alumno: str,
                                    correo: str) -> str:
    """Texto del aviso de la campana cuando un admin crea a un alumno.

    "Nuevo alumno creado por <nombre del administrador>: <nombre del alumno>
    (<correo>)". Los nombres llegan listos para mostrar (Title Case, la misma
    capa de salida que `UsuarioResponse`); el correo es el del alumno creado.
    """
    return (f"Nuevo alumno creado por {nombre_admin}: "
            f"{nombre_alumno} ({correo})")


def puede_ver_creado_por(rol) -> bool:
    """¿Este rol puede recibir `creado_por_nombre`? Solo personal del box.

    `rol` puede llegar como texto (`admin`, `administrador`, `coach`) o como
    `RolUsuario`; se compara normalizado (minúsculas, sin espacios). Cualquier
    otro valor (alumno, vacío, None) -> False: el campo queda en None.
    """
    valor = getattr(rol, "value", rol)
    return str(valor or "").strip().lower() in ROLES_QUE_VEN_CREADO_POR
