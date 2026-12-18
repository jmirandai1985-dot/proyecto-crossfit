"""Guardia contra el auto-registro público de alumnos que YA están en el padrón.

POR QUÉ EXISTE
--------------
`POST /alumnos/registro/alumno-nuevo` valida correo/RUT únicos contra `usuarios`,
pero hasta ahora no miraba `candidatos_boxmagic`: una persona que ya era alumna del
box (está en el padrón de BoxMagic) podía registrarse sola, recibir la clase de
prueba y quedar como alumna "nueva" en vez de migración. Caso real: el padrón tenía
`javierpurran.25@gmail.com` y la persona se registró como `javierpurran25@gmail.com`
(Gmail ignora los puntos); otros dos se registraron con el correo exacto del padrón.

REGLAS (decididas con el usuario; no cambiar sin pedirlo)
---------------------------------------------------------
Antes de crear nada, se comparan los datos del registro contra los candidatos del
MISMO tenant (`candidatos_boxmagic.tenant_id == tenant_id`) cuyo
`estado_boxmagic` NO sea "Completado" (cualquier grupo: `activacion` o
`recuperacion`). Matriz:

  1. El CORREO normalizado coincide con un candidato (sin importar si el nombre es
     igual o distinto) -> BLOQUEAR_CORREO (HTTP 409 en el endpoint). El mensaje
     depende del grupo del candidato y NO revela su nombre ni sus datos.
  2. El correo NO coincide pero el NOMBRE coincide FUERTE con un candidato ->
     AVISAR_NOMBRE: el registro se permite (cuenta con plan Prueba como hoy) y se
     avisa al administrador en la campana, indicando el usuario creado y el
     candidato probable.
  3. Ninguno coincide -> LIBRE: flujo idéntico al de siempre.

NORMALIZACIÓN DE NOMBRES (regla de coincidencia fuerte)
-------------------------------------------------------
`normalizar_nombre` pasa a minúsculas, quita tildes (NFKD), descarta la puntuación
(la convierte en espacio), colapsa espacios y devuelve los tokens separados por un
espacio. La comparación trabaja con CONJUNTOS de tokens:

  * coincide fuerte si el conjunto de tokens de un nombre es IGUAL al del otro; O
  * si el conjunto MENOR está contenido en el mayor y el menor tiene AL MENOS 2
    tokens (ej: "jose luis" contra "jose luis tapia figueroa");
  * un nombre de 1 solo token NUNCA coincide (ni siquiera consigo mismo).

Así "José Luis" y "JOSE LUIS TAPIA FIGUEROA" coinciden, pero "Juan" contra "Juan
Pérez" no.

NORMALIZACIÓN DE CORREOS
------------------------
Se reutiliza `candidato_boxmagic.normalizar_correo` (sin espacios y en minúsculas)
y se agrega, SOLO para `gmail.com` y `googlemail.com`, la regla de Gmail: se quitan
los puntos de la parte local y se descarta todo desde `+` (alias). La MISMA
normalización se aplica a ambos lados de la comparación (el correo que se registra
y el `correo` del candidato).

CONSULTAS
---------
Una sola consulta al padrón del tenant (`evaluar_registro`); la comparación se hace
en Python porque el padrón del box son pocos cientos de filas. No escribe nada: el
endpoint decide qué hacer con el veredicto.
"""
import re
import unicodedata
from dataclasses import dataclass
from typing import Optional

from app.models.candidato_boxmagic import (
    ESTADO_BOXMAGIC_COMPLETADO,
    GRUPO_ACTIVACION,
    GRUPO_RECUPERACION,
    CandidatoBoxmagic,
    grupo_desde_estado,
    normalizar_correo,
)

# ── Veredictos ────────────────────────────────────────────────────────────────
VEREDICTO_BLOQUEAR_CORREO = "BLOQUEAR_CORREO"
VEREDICTO_AVISAR_NOMBRE = "AVISAR_NOMBRE"
VEREDICTO_LIBRE = "LIBRE"

# Dominios donde Gmail ignora puntos y alias `+`. La regla NO se aplica a otros.
DOMINIOS_GMAIL = ("gmail.com", "googlemail.com")

# Mensajes públicos del bloqueo (HTTP 409). Sin datos del candidato y sin
# signos de exclamación. El de `recuperacion` es distinto al de `activacion`.
MENSAJE_BLOQUEO_ACTIVACION = (
    "Ya eres parte del box. Activa tu cuenta con el enlace que te enviamos "
    "al correo o escríbenos y te ayudamos.")
MENSAJE_BLOQUEO_RECUPERACION = (
    "Ya eres parte del box. La clase de prueba es solo para alumnos nuevos: "
    "escríbenos y coordinamos tu regreso.")


@dataclass(frozen=True)
class ResultadoGuardia:
    """Veredicto de la guardia más el candidato involucrado (None si LIBRE)."""
    veredicto: str
    candidato: Optional[object] = None


def normalizar_correo_gmail(valor) -> str:
    """Correo canónico para comparar: `normalizar_correo` + regla de Gmail.

    Para `gmail.com` / `googlemail.com` (solo esos dominios) se descarta el alias
    (`+...`) y los puntos de la parte local; el dominio queda igual. Un valor sin
    `@` se devuelve tal como lo deja `normalizar_correo` (no se inventa nada).
    """
    correo = normalizar_correo(valor)
    if "@" not in correo:
        return correo
    local, dominio = correo.rsplit("@", 1)
    if dominio in DOMINIOS_GMAIL:
        local = local.split("+", 1)[0].replace(".", "")
    return f"{local}@{dominio}"


def normalizar_nombre(valor) -> str:
    """Nombre canónico: minúsculas, sin tildes, sin puntuación, espacios colapsados."""
    texto = unicodedata.normalize("NFKD", str(valor or ""))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    texto = texto.lower()
    texto = re.sub(r"[^a-z0-9]+", " ", texto).strip()
    return " ".join(texto.split())


def tokens_nombre(valor) -> set:
    """Conjunto de tokens del nombre normalizado (vacío si no hay nombre)."""
    return set(normalizar_nombre(valor).split())


def nombre_coincide_fuerte(nombre_a, nombre_b) -> bool:
    """¿Los nombres coinciden "fuerte" según la regla documentada arriba?

    * conjuntos de tokens iguales; O
    * el conjunto menor está contenido en el mayor y el menor tiene >= 2 tokens;
    * un nombre de 1 solo token NUNCA coincide.
    """
    a = tokens_nombre(nombre_a)
    b = tokens_nombre(nombre_b)
    if len(a) < 2 or len(b) < 2:
        return False
    if a == b:
        return True
    menor, mayor = (a, b) if len(a) <= len(b) else (b, a)
    return menor.issubset(mayor)


def candidato_es_completado(candidato) -> bool:
    """¿El candidato ya salió del padrón activo? (`estado_boxmagic = Completado`)."""
    estado = str(getattr(candidato, "estado_boxmagic", "") or "").strip().lower()
    return estado == ESTADO_BOXMAGIC_COMPLETADO.lower()


def grupo_de(candidato) -> str:
    """Grupo del candidato (`activacion` / `recuperacion`), con fallback por estado."""
    grupo = str(getattr(candidato, "grupo", "") or "").strip().lower()
    if grupo in (GRUPO_ACTIVACION, GRUPO_RECUPERACION):
        return grupo
    return grupo_desde_estado(getattr(candidato, "estado_boxmagic", ""))


def mensaje_bloqueo(candidato) -> str:
    """Mensaje público del 409 según el grupo del candidato (sin datos suyos)."""
    if grupo_de(candidato) == GRUPO_RECUPERACION:
        return MENSAJE_BLOQUEO_RECUPERACION
    return MENSAJE_BLOQUEO_ACTIVACION


def mensaje_aviso_admin(usuario, candidato) -> str:
    """Texto del aviso al administrador para el caso AVISAR_NOMBRE.

    Indica el usuario recién creado y el candidato probable del padrón. Es un
    aviso interno (campana del box), por eso sí lleva nombres y correos.
    """
    nombre_usuario = getattr(usuario, "nombre", None) or "sin nombre"
    correo_usuario = getattr(usuario, "correo", None) or "sin correo"
    nombre_candidato = getattr(candidato, "nombre", None) or "sin nombre"
    correo_candidato = getattr(candidato, "correo", None) or "sin correo"
    return (
        "Posible alumno del padrón: revisar. "
        f"Usuario creado: {nombre_usuario} ({correo_usuario}). "
        f"Candidato probable: {nombre_candidato} ({correo_candidato}).")


def evaluar_registro(db, tenant_id: int, correo, nombre) -> ResultadoGuardia:
    """Evalúa un registro público contra el padrón del tenant (UNA consulta).

    Devuelve `ResultadoGuardia` con BLOQUEAR_CORREO (prioridad: si el correo
    coincide con un candidato, el nombre no importa), AVISAR_NOMBRE o LIBRE, más
    el candidato involucrado. Ignora los candidatos `Completado` y los de otro
    tenant. No escribe nada.
    """
    candidatos = (
        db.query(CandidatoBoxmagic)
        .filter(CandidatoBoxmagic.tenant_id == tenant_id)
        .order_by(CandidatoBoxmagic.id)
        .all()
    )
    activos = [c for c in candidatos if not candidato_es_completado(c)]

    correo_buscado = normalizar_correo_gmail(correo)
    if correo_buscado:
        for candidato in activos:
            if normalizar_correo_gmail(getattr(candidato, "correo", None)) == correo_buscado:
                return ResultadoGuardia(VEREDICTO_BLOQUEAR_CORREO, candidato)

    for candidato in activos:
        if nombre_coincide_fuerte(nombre, getattr(candidato, "nombre", None)):
            return ResultadoGuardia(VEREDICTO_AVISAR_NOMBRE, candidato)

    return ResultadoGuardia(VEREDICTO_LIBRE, None)
