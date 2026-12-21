"""
Router de endpoints para gestión de WODs (Workout of the Day)
"""
import re
from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session, joinedload
from app.db.database import get_db
from app.models.wod import Wod, EstadoWod
from app.core.dependencies import get_current_user, get_current_coach, verificar_coach_disciplina
from app.core.estados import no_cancelada   # "reserva viva": la lista compartida con el job
from app.models.wod_movimiento import WodMovimiento
from app.models.wod_bloque import WodBloque
from app.models.movimiento import Movimiento
from app.models.clase import Clase
from app.models.reserva import Reserva
from app.models.coach_disciplina import CoachDisciplina
from app.models.aviso_marketing import AvisoMarketing
from app.services import avisos_marketing as avisos
from app.services import wod_semana
from app.services.asistencia_real import condicion_asistio
from app.services.movimiento_categoria import categoria_de
from app.schemas import wod as schemas
from app.schemas.wod_parse import WodParseRequest, WodParseResponse, MovimientoParseado, DebugInfo, FaseInfo, FaseMovimiento
from app.schemas.intensidad_relativa import IntensidadRelativaItem
from app.utils.santiago import hoy_santiago
from datetime import date, timedelta
from types import SimpleNamespace
from typing import List

router = APIRouter(prefix="/api/v1/wods", tags=["wods"])


# ──────────────────────────────────────────────
# PARSER DE TEXTO PARA WOD (v2 - más flexible)
# ──────────────────────────────────────────────

# Regex FLEXIBLE para múltiples formatos:
#   "Clean 5x3"                      → nombre="Clean", series=5, reps="3"
#   "Clean (Cargada) 5x3 @ 75%"      → nombre="Clean (Cargada)", series=5, reps="3", peso=75
#   "Push Press 3x5"                 → nombre="Push Press", series=3, reps="5"
#   "5 Clean"                        → nombre="Clean", series=5, reps=None  (solo series)
#   "10 cal Air Bike"                → nombre="Air Bike", reps="10 cal"    (solo reps, sin x)
#
# Estructura: todo hasta el primer número que no está entre paréntesis
# Luego: opcional "x" + reps, opcional "@" + peso%
PATRON_MOVIMIENTO = re.compile(
    # Grupo 1: nombre (non-greedy hasta espacios)
    r'^(.+?)\s+'
    r'(\d+)\s*'                         # Grupo 2: series (dígitos)
    # Grupo 3: opcional "x" + reps (ej: "3", "10-12", "AMRAP")
    r'(?:x\s*([\w\-\s\/]+?))?'
    r'(?:\s*@\s*(\d+(?:\.\d+)?)\s*%)?'  # Grupo 4: opcional "@ XX%"
    r'\s*$',
    re.IGNORECASE
)

# Segundo patrón: solo "5 Clean" (series como primer número, sin x)
PATRON_SOLO_SERIES = re.compile(
    r'^(\d+)\s+(.+?)\s*$',  # número seguido de nombre, sin x
    re.IGNORECASE
)

# Patrón: "10 cal Air Bike", "500m Row" - cantidad + unidad + nombre
PATRON_CANTIDAD_UNIDAD = re.compile(
    r'^(\d+)\s*(cal|m|km|round|rep|min|seg)\s+(.+?)\s*$',
    re.IGNORECASE
)

# Patrones para detectar líneas que NO son movimientos (descripciones)
PATRONES_DESCRIPCION = re.compile(
    r'^\s*(\d+\s*(min|minutes|rounds|rondas|rft|emom|amrap|for time|por tiempo|for distance))',
    re.IGNORECASE
)

# Palabras clave que indican que es una descripción, no un movimiento
PALABRAS_DESCRIPCION = [
    "rounds", "rondas", "amrap", "emom", "rft", "for time", "por tiempo",
    "for distance", "then", "luego", "descanso", "rest", "notas", "nota:"
]


def tiene_numeros(texto: str) -> bool:
    """Retorna True si el texto contiene al menos un dígito."""
    return bool(re.search(r'\d', texto))


def es_encabezado(texto: str) -> bool:
    """
    Detecta si una línea es un encabezado (todo mayúsculas sin números).
    Ej: "CALENTAMIENTO", "FUERZA", "WOD", "MOBILITY"
    """
    return (texto.isupper() and len(texto) <= 30 and not tiene_numeros(texto))


def parsear_linea_movimiento(linea: str):
    """
    Analiza una línea de texto y extrae nombre_movimiento, series, reps, peso.
    Soporta:
      - "Clean 5x3"                → series=5, reps="3"
      - "Push Press 3x5 @ 80%"     → series=3, reps="5", peso=80
      - "Clean (Cargada) 5x3"      → series=5, reps="3"  (nombre con paréntesis)
      - "5 Clean"                  → series=5, reps=None
      - "10 cal Air Bike"          → nombre="Air Bike", reps="10 cal"
      - "CALENTAMIENTO"            → None (encabezado)
      - "Pull-ups"                 → nombre="Pull-ups", series=None, reps=None
      - "10 Pull-ups"              → nombre="Pull-ups", series=None, reps="10"
      - "15 Box Jumps"             → nombre="Box Jumps", series=None, reps="15"
      - "5 Clean (Cargada)"        → nombre="Clean (Cargada)", series=5
    Retorna None si la línea es descripción o encabezado.
    """
    linea = linea.strip()
    if not linea:
        return None

    # Detectar ENCABEZADOS (solo letras mayúsculas, sin números)
    if es_encabezado(linea):
        return {"tipo": "encabezado", "nombre": linea}

    # Detectar palabras clave de descripción
    linea_lower = linea.lower()
    for palabra in PALABRAS_DESCRIPCION:
        if linea_lower.startswith(palabra):
            return {"tipo": "descripcion", "nombre": linea}

    # Saltar líneas de descripción (AMRAP, EMOM, etc.)
    if PATRONES_DESCRIPCION.search(linea):
        return {"tipo": "descripcion", "nombre": linea}

    # 1. Intentar "10 cal Air Bike" (cantidad + unidad + nombre)
    match3 = PATRON_CANTIDAD_UNIDAD.match(linea)
    if match3:
        cantidad = int(match3.group(1))
        unidad = match3.group(2).strip()
        nombre = match3.group(3).strip()
        if tiene_numeros(nombre):
            return None  # Si el "nombre" aún tiene números, no es válido
        return {
            "tipo": "movimiento",
            "nombre": nombre,
            "series": None,
            "repeticiones": f"{cantidad} {unidad}",
            "peso": None
        }

    # 2. Intentar patrón principal: "Nombre XxY @ Z%"
    #    Nota: el % se captura en grupo 4, pero NO se guarda el simbolo.
    #    Si el texto original tenia "@ 80%", es porcentaje de 1RM, no kg.
    #    En ese caso, guardamos en notas "Peso: 80%" y peso=None.
    match = PATRON_MOVIMIENTO.match(linea)
    if match:
        nombre = match.group(1).strip()
        series = int(match.group(2))
        repeticiones = match.group(3)
        peso_raw = match.group(4)

        if repeticiones:
            repeticiones = repeticiones.strip()
        else:
            repeticiones = None

        # Detectar si era % (porcentaje) mirando la línea original
        peso = None
        notas_porcentaje = None
        if peso_raw:
            # Verificar si la línea ORIGINAL tenía "%" después del número
            # El regex ya validó que el patrón es @ X%, pero solo capturó el número
            if '%' in linea:
                # Es un porcentaje - NO guardar en peso, guardar en notas
                notas_porcentaje = f"Peso: {peso_raw}%"
            else:
                peso = float(peso_raw)

        return {
            "tipo": "movimiento",
            "nombre": nombre,
            "series": series,
            "repeticiones": repeticiones,
            "peso": peso,
            "notas": notas_porcentaje
        }

    # 3. Intentar "5 Clean" (solo series, sin reps) - PERO con paréntesis
    #    También captura "5 Clean (Cargada)" → nombre="Clean (Cargada)", series=5
    match2 = PATRON_SOLO_SERIES.match(linea)
    if match2:
        segundo = match2.group(2).strip().lower()
        if not any(segundo.startswith(p) for p in ["min", "round", "rest", "descanso"]):
            nombre = match2.group(2).strip()
            # Verificar que el nombre sea válido (tenga letras)
            if re.search(r'[a-zA-Z]', nombre):
                series = int(match2.group(1))
                return {
                    "tipo": "movimiento",
                    "nombre": nombre,
                    "series": series,
                    "repeticiones": None,
                    "peso": None
                }

    # 4. Intentar NOMBRE SOLO (sin números, sin series, sin reps)
    #    Ej: "Pull-ups", "Box Jumps", "Handstand Push-ups"
    #    Solo letras, espacios, paréntesis, guiones
    match_nombre_solo = re.match(
        r'^([a-zA-ZÀ-ÿ][a-zA-ZÀ-ÿ\s\-\/\(\)]+)$', linea)
    if match_nombre_solo:
        nombre = match_nombre_solo.group(1).strip()
        # Ignorar si es muy corto o es palabra genérica
        if len(nombre) >= 3 and not es_encabezado(nombre):
            return {
                "tipo": "movimiento",
                "nombre": nombre,
                "series": None,
                "repeticiones": None,
                "peso": None
            }

    # 5. Intentar "10 nombre" (solo reps, sin series)
    #    Ej: "10 Pull-ups" → nombre=Pull-ups, reps="10"
    #    pero NO si podría ser "10 cal" (ya capturado arriba)
    match_reps_solo = re.match(r'^(\d+)\s+(.+)$', linea)
    if match_reps_solo:
        cantidad = int(match_reps_solo.group(1))
        nombre = match_reps_solo.group(2).strip()
        # Verificar que el nombre sea válido (tenga letras y no sea palabra de descripción)
        if re.search(r'[a-zA-Z]', nombre):
            nombre_lower = nombre.lower()
            if not any(nombre_lower.startswith(p) for p in ["min", "round", "rest", "descanso", "cal", "m ", "km"]):
                return {
                    "tipo": "movimiento",
                    "nombre": nombre,
                    "series": None,
                    "repeticiones": str(cantidad),
                    "peso": None
                }

    # No coincide con ningún patrón conocido
    return None


# Diccionario de sinónimos/variantes para matching mejorado
SINONIMOS_MOVIMIENTOS = {
    "run": ["Remo", "Row", "Rowing Machine", "Correr", "Running"],
    "row": ["Remo", "Rowing Machine", "Run"],
    "remo": ["Row", "Rowing Machine", "Run"],
    "air bike": ["Air Bike", "Bike", "Bicicleta", "Assault Bike"],
    "bike": ["Air Bike", "Assault Bike", "Bicicleta"],
    "bicicleta": ["Air Bike", "Assault Bike", "Bike"],
    "ski": ["Ski Erg", "SkiErg"],
    "skierg": ["Ski Erg", "SkiErg"],
    "du": ["Double Unders", "Double Under", "DU"],
    "double under": ["Double Unders", "Double Under", "DU"],
    "su": ["Single Unders", "Single Under", "SU"],
    "muscle up": ["Bar Muscle-up", "Muscle-up", "Ring Muscle-up"],
    "hspu": ["Handstand Push-ups", "Handstand Push-up", "HSPU"],
    "handstand push": ["Handstand Push-ups", "HSPU"],
    "t2b": ["Toes to Bar", "T2B"],
    "toes to bar": ["Toes to Bar", "T2B"],
    "c2b": ["Chest to Bar", "C2B"],
    "chest to bar": ["Chest to Bar", "C2B"],
    "bmu": ["Bar Muscle-up", "BMU"],
    "rmu": ["Ring Muscle-up", "RMU"],
    "pull up": ["Pull-ups", "Pull-up", "Pull Ups"],
    "push up": ["Push-ups", "Push-up", "Push Ups"],
    "burpee": ["Burpees", "Burpee"],
    "wall ball": ["Wall Balls", "Wall Ball"],
    "box jump": ["Box Jumps", "Box Jump", "Box Jump Over"],
    "deadlift": ["Deadlift", "Deadlift (Peso Muerto)"],
    "dl": ["Deadlift", "Deadlift (Peso Muerto)"],
    "clean": ["Clean", "Clean (Cargada)"],
    "snatch": ["Snatch", "Snatch (Arrancada)"],
    "squat": ["Back Squat", "Front Squat", "Overhead Squat", "Air Squat"],
    "press": ["Push Press", "Press", "Shoulder Press", "Strict Press"],
    "thruster": ["Thruster"],
    "kb swing": ["Kettlebell Swing", "Kettlebell"],
    "kettlebell": ["Kettlebell Swing"],
}


def buscar_variante_movimiento(db: Session, nombre_buscado: str, tenant_id: int):
    """
    Si no encuentra el nombre exacto, prueba variantes/sinónimos.
    Ej: "run" → busca "Remo", "Row", "Rowing Machine"
    Retorna (Movimiento | None, variante_encontrada | None).
    """
    nombre_lower = nombre_buscado.strip().lower()

    # Buscar en diccionario de sinónimos
    for clave, variantes in SINONIMOS_MOVIMIENTOS.items():
        if clave in nombre_lower or nombre_lower in clave:
            for variante in variantes:
                mov = db.query(Movimiento).filter(
                    Movimiento.tenant_id == tenant_id,
                    Movimiento.nombre.ilike(f'%{variante}%'),
                    Movimiento.activo == True
                ).first()
                if mov:
                    print(
                        f"[PARSER] Synonym match: '{nombre_buscado}' -> '{clave}' -> '{variante}' ID={mov.id}")
                    return mov, variante
            break  # Ya probamos todas las variantes de esta clave

    # Si el nombre tiene abreviaturas comunes, buscar palabra por palabra
    palabras = nombre_lower.split()
    if len(palabras) == 1 and len(palabras[0]) <= 4:
        # Es una abreviatura corta (ej: "du", "su", "t2b")
        # Buscar movimientos que CONTENGAN esta abreviatura
        mov = db.query(Movimiento).filter(
            Movimiento.tenant_id == tenant_id,
            Movimiento.nombre.ilike(f'%{nombre_buscado}%'),
            Movimiento.activo == True
        ).first()
        if mov:
            print(
                f"[PARSER] Abbreviation match: '{nombre_buscado}' -> ID={mov.id} '{mov.nombre}'")
            return mov, mov.nombre

    return None, None


def calcular_score_matching(nombre_buscado: str, nombre_bd: str) -> int:
    """
    Calcula un score de similitud entre el nombre buscado y el nombre en BD.
    Premia:
    - Coincidencia exacta: 100 pts
    - Coincidencia exacta de palabras completas (en orden): 50 pts
    - Coincidencia de cada palabra: 10 pts
    - Coincidencia de caracteres: 1 pt
    Penaliza si el nombre en BD es mucho mas largo (da mas falsos positivos).
    """
    buscado_lower = nombre_buscado.lower().strip()
    bd_lower = nombre_bd.lower().strip()

    score = 0

    # 1. Coincidencia exacta
    if buscado_lower == bd_lower:
        return 100

    # 2. Coincidencia exacta de TODAS las palabras (en cualquier orden)
    palabras_buscado = buscado_lower.split()
    palabras_bd = bd_lower.split()
    palabras_comunes = [p for p in palabras_buscado if p in palabras_bd]
    score += len(palabras_comunes) * 10

    # Bonus si las palabras coinciden en orden exacto
    if len(palabras_buscado) >= 2 and len(palabras_buscado) == len(palabras_comunes):
        # Verificar que aparecen en orden en la BD
        idx = 0
        orden_ok = True
        for pal in palabras_buscado:
            found = False
            for j in range(idx, len(palabras_bd)):
                if pal == palabras_bd[j]:
                    idx = j + 1
                    found = True
                    break
            if not found:
                orden_ok = False
                break
        if orden_ok:
            score += 20

    # Bonus si el nombre buscado esta CONTENIDO en el nombre BD (sin ser demasiado largo)
    if buscado_lower in bd_lower:
        # Penalizar si el nombre en BD es mucho mas largo que el buscado
        # (ej: "Push" en "Handstand Push-ups" -> el nombre es mucho mas largo)
        if len(bd_lower) <= len(buscado_lower) * 2:
            score += 15
        else:
            score += 3  # coincidencia contenida pero con mucha diferencia de longitud

    # 3. Penalizar si el nombre BD tiene palabras extra que no estan en buscado
    palabras_extra = [
        p for p in palabras_bd if p not in palabras_buscado and len(p) >= 3]
    score -= len(palabras_extra) * 2

    return max(score, 0)


def buscar_movimiento_bd(db: Session, nombre: str, tenant_id: int):
    """
    Busca un movimiento por nombre en BD usando ILIKE.
    Estrategia progresiva con SCORE de similitud para evitar falsos positivos
    como "Push Press" → "Handstand Push-ups" (comparten "push" pero son distintos).

    Retorna (Movimiento | None, error_msg | None, debug_str | None).
    """
    palabras_buscado = nombre.split()

    # Obtener TODOS los movimientos candidatos del tenant
    # (esto es mas lento pero necesario para hacer scoring correcto)
    candidatos = db.query(Movimiento).filter(
        Movimiento.tenant_id == tenant_id,
        Movimiento.activo == True
    ).all()

    if not candidatos:
        # No hay movimientos en BD, intentar sinonimos directamente
        mov_variante, variante_nombre = buscar_variante_movimiento(
            db, nombre, tenant_id)
        if mov_variante:
            print(
                f"[PARSER] Synonym match (no candidates): '{nombre}' -> '{variante_nombre}' ID={mov_variante.id}")
            return mov_variante, None, f"encontrado por sinónimo '{variante_nombre}' ID={mov_variante.id}"
        return None, f"Movimiento '{nombre}' no encontrado en la base de datos", f"no encontrado: '{nombre}'"

    # Calcular score para cada candidato
    scored = []
    for cand in candidatos:
        s = calcular_score_matching(nombre, cand.nombre)
        if s > 0:
            scored.append((s, cand))

    if scored:
        # Ordenar por score descendente, luego por longitud de nombre (mas corto mejor)
        scored.sort(key=lambda x: (-x[0], len(x[1].nombre)))
        mejor_score, mejor_mov = scored[0]

        if mejor_score >= 15:  # Umbral minimo para considerar match
            print(
                f"[PARSER] Score match: '{nombre}' -> score={mejor_score} -> ID={mejor_mov.id} '{mejor_mov.nombre}'")
            return mejor_mov, None, f"encontrado por score={mejor_score} ID={mejor_mov.id}"
        else:
            print(
                f"[PARSER] Score too low: '{nombre}' -> best score={mejor_score} (umbral=15)")

    # Fallback: sinonimos
    mov_variante, variante_nombre = buscar_variante_movimiento(
        db, nombre, tenant_id)
    if mov_variante:
        print(
            f"[PARSER] Synonym match: '{nombre}' -> '{variante_nombre}' ID={mov_variante.id}")
        return mov_variante, None, f"encontrado por sinónimo '{variante_nombre}' ID={mov_variante.id}"

    # No encontrado
    print(f"[PARSER] NOT FOUND: '{nombre}'")
    return None, f"Movimiento '{nombre}' no encontrado en la base de datos", f"no encontrado: '{nombre}'"


# ──────────────────────────────────────────────
# DETECCIÓN DE FASES (CALENTAMIENTO, FUERZA, WOD)
# ──────────────────────────────────────────────

# Palabras clave para detectar fases (en minúsculas)
FASE_PALABRAS = [
    # CALENTAMIENTO
    (["calentamiento", "warm up", "warmup", "warm-up", "mobilidad",
     "mobility", "activacion", "activation"], "CALENTAMIENTO"),
    # FUERZA / SKILL
    (["fuerza", "strength", "skill", "gimnastica", "gymnastics",
     "tecnic", "technique", "pesado", "heavy"], "FUERZA"),
    # WOD / METCON
    (["wod", "metcon", "trabajo", "entrenamiento",
     "for time", "amrap", "rft", "emom"], "WOD"),
]


def detectar_fase(linea: str):
    """
    Detecta si una línea indica el inicio de una fase.
    Retorna el nombre de la fase (CALENTAMIENTO, FUERZA, WOD) o None.
    """
    linea_lower = linea.strip().lower()
    for palabras, nombre_fase in FASE_PALABRAS:
        for palabra in palabras:
            if linea_lower == palabra or linea_lower.startswith(palabra) or linea_lower.endswith(palabra):
                return nombre_fase
    # También detectar si es encabezado mayúscula con palabra clave
    if es_encabezado(linea):
        linea_lower = linea.lower()
        for palabras, nombre_fase in FASE_PALABRAS:
            for palabra in palabras:
                if palabra in linea_lower:
                    return nombre_fase
    return None


def parse_wod_texto(texto: str, tenant_id: int, db: Session):
    """
    Función principal: recibe texto multilínea, lo parsea,
    detecta fases (CALENTAMIENTO, FUERZA, WOD) y agrupa movimientos.
    Retorna (movimientos_planos, errores, debug_list, fases_agrupadas).
    """
    if not texto or not texto.strip():
        return [], ["El texto está vacío"], [], []

    lineas = texto.strip().split('\n')
    movimientos = []  # legacy plano
    errores = []
    debug_list = []
    fases = []
    orden_global = 0

    # Estado del parseo por fases
    fase_actual = None
    fase_obj = None
    fase_descripcion = None

    print(f"\n[PARSER] ====== INICIANDO PARSEO CON FASES ======")
    print(f"[PARSER] Texto recibido:\n{texto}")
    print(f"[PARSER] Líneas: {len(lineas)}")

    for idx, linea in enumerate(lineas):
        linea = linea.strip()
        if not linea:
            continue

        debug_entry = DebugInfo(
            linea_original=linea,
            tipo="ok"
        )

        # ── 1. Detectar si es una NUEVA FASE ──
        nombre_fase = detectar_fase(linea)
        if nombre_fase:
            # Guardar fase anterior si existe
            if fase_obj is not None and len(fase_obj.movimientos) > 0:
                fases.append(fase_obj)

            # Iniciar nueva fase
            fase_actual = nombre_fase
            fase_obj = FaseInfo(nombre=nombre_fase, descripcion=None)
            fase_descripcion = None

            debug_entry.tipo = "fase"
            debug_entry.resultado_bd = f"inicio de fase: {nombre_fase}"
            print(f"[PARSER] Línea {idx}: FASE -> '{nombre_fase}'")
            debug_list.append(debug_entry)
            continue

        # ── 2. Parsear la línea como movimiento ──
        parsed = parsear_linea_movimiento(linea)

        # Caso: None → línea no parseable
        if parsed is None:
            debug_entry.tipo = "no_match"
            debug_entry.resultado_bd = "no se pudo parsear (formato no reconocido)"
            errores.append(f"Línea no reconocida: '{linea}'")
            print(f"[PARSER] Línea {idx}: NO MATCH -> '{linea}'")
            debug_list.append(debug_entry)
            continue

        # Caso: descripción (AMRAP, rounds, etc.) → guardar como descripción de fase actual
        if parsed.get("tipo") == "descripcion":
            if fase_obj is not None and fase_descripcion is None:
                fase_descripcion = linea
                fase_obj.descripcion = linea
                debug_entry.tipo = "descripcion"
                debug_entry.resultado_bd = f"descripción de fase '{fase_actual}': '{linea}'"
                print(
                    f"[PARSER] Línea {idx}: DESCRIPCIÓN DE FASE -> '{linea}'")
            else:
                debug_entry.tipo = "descripcion"
                debug_entry.resultado_bd = f"ignorado (descripción) - no genera error"
                print(f"[PARSER] Línea {idx}: DESCRIPCIÓN -> '{linea}'")
            debug_list.append(debug_entry)
            continue

        # Caso: encabezado (solo mayúsculas, no detectado como fase)
        if parsed.get("tipo") == "encabezado":
            debug_entry.tipo = "encabezado"
            debug_entry.resultado_bd = "ignorado (encabezado) - no genera error"
            print(f"[PARSER] Línea {idx}: ENCABEZADO -> '{linea}'")
            debug_list.append(debug_entry)
            continue

        # ── 3. Es un MOVIMIENTO → buscar en BD ──
        print(f"[PARSER] Línea {idx}: Buscando '{parsed['nombre']}'...")
        debug_entry.movimiento_buscado = parsed["nombre"]

        mov, error, debug_result = buscar_movimiento_bd(
            db, parsed["nombre"], tenant_id)
        debug_entry.resultado_bd = debug_result

        if error:
            debug_entry.tipo = "error"
            errores.append(error)
            debug_list.append(debug_entry)
            continue

        orden_global += 1
        debug_entry.tipo = "ok"
        debug_list.append(debug_entry)

        mov_parseado = MovimientoParseado(
            movimiento_id=mov.id,
            nombre=mov.nombre,
            orden=orden_global,
            series=parsed["series"],
            repeticiones=parsed["repeticiones"],
            peso=parsed["peso"]
        )
        movimientos.append(mov_parseado)

        # Agregar a la fase actual (o crear fase SIN_CLASIFICAR)
        fase_mov = FaseMovimiento(
            movimiento_id=mov.id,
            nombre=mov.nombre,
            series=parsed["series"],
            repeticiones=parsed["repeticiones"],
            peso=parsed["peso"]
        )

        if fase_obj is None:
            # No hay fase activa → crear fase SIN_CLASIFICAR
            fase_obj = FaseInfo(nombre="SIN_CLASIFICAR", descripcion=None)
            fase_actual = "SIN_CLASIFICAR"

        fase_obj.movimientos.append(fase_mov)
        print(
            f"[PARSER] ✓ Encontrado: '{mov.nombre}' (ID={mov.id}) en fase '{fase_actual}' series={parsed['series']} reps={parsed['repeticiones']}")

    # Guardar última fase si tiene movimientos
    if fase_obj is not None and len(fase_obj.movimientos) > 0:
        fases.append(fase_obj)

    if orden_global == 0 and not errores:
        errores.append("No se encontraron movimientos válidos en el texto")

    print(f"[PARSER] ====== PARSEO COMPLETADO ======")
    print(f"[PARSER] Movimientos encontrados: {orden_global}")
    print(f"[PARSER] Fases detectadas: {len(fases)}")
    for f in fases:
        print(
            f"  - {f.nombre}: {len(f.movimientos)} movimientos (desc: {f.descripcion})")
    print(f"[PARSER] Errores: {len(errores)}")
    print(f"[PARSER] Debug entries: {len(debug_list)}")

    return movimientos, errores, debug_list, fases


# ──────────────────────────────────────────────
# ENDPOINT DE PARSEO
# ──────────────────────────────────────────────

@router.post("/parse", response_model=WodParseResponse)
def parsear_wod(
    data: WodParseRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Recibe texto plano de un WOD y devuelve los movimientos parseados,
    agrupados por fases (CALENTAMIENTO, FUERZA, WOD).
    Busca cada movimiento en la base de datos.
    Incluye debug_info con el detalle de cada línea procesada.

    🔒 SEGURIDAD: tenant_id SIEMPRE del token JWT (nunca del body).
    """
    # 🔒 SEGURIDAD: tenant_id del token.
    data.tenant_id = current_user["tenant_id"]
    movimientos, errores, debug_list, fases = parse_wod_texto(
        texto=data.texto,
        tenant_id=data.tenant_id,
        db=db
    )
    return WodParseResponse(
        movimientos=movimientos,
        errores=errores,
        debug_info=debug_list,
        fases=fases
    )


def _crear_wod_obj(db: Session, tenant_id: int, wod_data: schemas.WodCreate) -> Wod:
    """Crea (add + flush) un Wod con sus movimientos SIN commitear.

    Extraído de POST /wods para que /wods/batch-create reutilice EXACTAMENTE
    la misma construcción/validación (una fila Wod por fecha). El commit queda
    a cargo del caller, permitiendo transacción atómica multi-WOD.
    """
    estado_valor = wod_data.estado if wod_data.estado else "draft"
    nueva_wod = Wod(
        tenant_id=tenant_id,
        fecha=wod_data.fecha,
        hora_inicio=wod_data.hora_inicio,
        hora_fin=wod_data.hora_fin,
        titulo=wod_data.titulo,
        descripcion=wod_data.descripcion,
        calentamiento=wod_data.calentamiento,
        fuerza_habilidad=wod_data.fuerza_habilidad,
        wod_principal=wod_data.wod_principal,
        tipo_metcon=wod_data.tipo_metcon,
        coach_id=wod_data.coach_id,
        estado=EstadoWod[estado_valor]
    )
    db.add(nueva_wod)
    db.flush()

    # Bloque 3: los bloques del WOD (0 = WOD simple). Se guardan con el orden
    # normalizado 1..N para que el panel y "Mis WODs" los pinten en secuencia.
    for i, bloque in enumerate(wod_data.bloques or [], start=1):
        db.add(WodBloque(
            wod_id=nueva_wod.id,
            orden=bloque.orden or i,
            titulo=bloque.titulo,
            tipo_metcon=bloque.tipo_metcon,
            descripcion=bloque.descripcion,
        ))

    # Procesar movimientos: si viene fases[], aplanar a movimientos[] con campo fase
    if wod_data.fases:
        # Formato con fases agrupadas (del parser)
        orden = 1
        for fase in wod_data.fases:
            for mov in fase.movimientos:
                db.add(WodMovimiento(
                    wod_id=nueva_wod.id,
                    movimiento_id=mov.movimiento_id,
                    orden=orden,
                    series=mov.series,
                    repeticiones=mov.repeticiones,
                    peso=mov.peso,
                    tiempo=mov.tiempo,
                    notas=mov.notas,
                    fase=fase.nombre  # Guardar nombre de fase
                ))
                orden += 1
    else:
        # Formato tradicional plano (puede o no tener fase en cada movimiento)
        for i, mov_data in enumerate(wod_data.movimientos, start=1):
            db.add(WodMovimiento(
                wod_id=nueva_wod.id,
                movimiento_id=mov_data.movimiento_id,
                orden=mov_data.orden or i,
                series=mov_data.series,
                repeticiones=mov_data.repeticiones,
                peso=mov_data.peso,
                tiempo=mov_data.tiempo,
                notas=mov_data.notas,
                fase=mov_data.fase or None
            ))

    return nueva_wod


@router.post("/", response_model=schemas.WodResponse)
def crear_wod(
    wod_data: schemas.WodCreate,
    tenant_id: int = Query(None),
    current_user: dict = Depends(get_current_coach),
    disciplina_id: int = Query(
        None, description="ID de la disciplina para validar permisos del coach (OBLIGATORIO para coaches)"),
    modo_emergencia: bool = Query(
        False, description="Modo cobertura de emergencia"),
    db: Session = Depends(get_db)
):
    """
    Crea un WOD con movimientos.
    Acepta dos formatos:
      - movimientos[]: formato tradicional plano
      - fases[]: formato agrupado por fases (CALENTAMIENTO, FUERZA, WOD)

    Seguridad: coach_id se obtiene del token JWT (current_user), NO de un parametro del cliente.
    tenant_id también se deriva del token JWT.
    Los coaches solo pueden crear WODs en disciplinas a las que estan asignados.
    modo_emergencia=true permite crear WODs en disciplinas no asignadas (con auditoria).
    """
    # 🔒 SEGURIDAD: tenant_id SIEMPRE del token JWT.
    tenant_id = current_user["tenant_id"]
    coach_id = current_user["usuario_id"]
    rol = current_user.get("rol", "")

    # Verificar que el coach_id del body coincida con el usuario autenticado
    if wod_data.coach_id and wod_data.coach_id != coach_id:
        raise HTTPException(
            status_code=403, detail="No puedes crear WODs en nombre de otro coach")

    # Para coaches: validacion OBLIGATORIA de pertenencia a la disciplina
    if rol == "coach":
        if not disciplina_id:
            raise HTTPException(
                status_code=400, detail="disciplina_id es obligatorio para coaches")
        verificar_coach_disciplina(
            coach_id, disciplina_id, db,
            modo_emergencia=modo_emergencia,
            accion="crear_wod", tenant_id=tenant_id
        )
    # Admin: sin restricciones (bypass)

    nueva_wod = _crear_wod_obj(db, tenant_id, wod_data)

    db.commit()
    db.refresh(nueva_wod)
    # Usar from_orm_with_names para incluir nombres de movimientos
    return schemas.WodResponse.from_orm_with_names(nueva_wod)


@router.get("/", response_model=list[schemas.WodResponse])
def listar_wods(
    tenant_id: int = Query(None),
    fecha: date = Query(None),
    estado: str = Query(None),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    # 🔒 SEGURIDAD: tenant_id del token; el query param se ignora.
    tenant_id = current_user["tenant_id"]
    query = db.query(Wod).options(joinedload(Wod.bloques)).filter(
        Wod.tenant_id == tenant_id, Wod.activo == True)
    if fecha:
        query = query.filter(Wod.fecha == fecha)
    if estado:
        query = query.filter(Wod.estado == estado)
    wods = query.order_by(Wod.fecha.desc()).all()
    # Usar from_orm_with_names para incluir nombres de movimientos
    return [schemas.WodResponse.from_orm_with_names(w) for w in wods]


# ──────────────────────────────────────────────
# ENDPOINT: PLANTILLA DE LA SEMANA (la que se descarga el coach)
# ──────────────────────────────────────────────
# Va ANTES de `GET /{wod_id}`: es una ruta FIJA y, registrada después, FastAPI la
# tomaría como un id de WOD ("plantilla-semana" no es un entero → 422).

@router.get("/plantilla-semana")
def descargar_plantilla_semana(current_user: dict = Depends(get_current_coach)):
    """Plantilla .xlsx de la semana siguiente (lunes a sábado), lista para llenar.

    NO escribe en la base ni toca ningún WOD: arma el archivo en memoria con
    `wod_semana.generar_plantilla`, el MISMO módulo que lee el archivo que sube el
    coach (así la plantilla siempre cumple el formato que el lector acepta). Trae los
    encabezados, las fechas de la semana siguiente, la lista desplegable de `wod_tipo`
    y una hoja de instrucciones. El nombre del archivo lleva la fecha del lunes.

    Mismo permiso que el resto de la semana del coach (`get_current_coach`: coach y
    administrador) y sin rate limit propio, como sus endpoints hermanos.
    """
    lunes = wod_semana.lunes_de_la_semana_siguiente(hoy_santiago())
    contenido = wod_semana.generar_plantilla(lunes)
    return Response(
        content=contenido,
        media_type=wod_semana.MEDIA_TYPE_XLSX,
        headers={
            "Content-Disposition": (
                "attachment; "
                f'filename="plantilla-wods-semana-{lunes.isoformat()}.xlsx"'),
        },
    )


# ──────────────────────────────────────────────
# ENDPOINT: WOD DEL DÍA
# ──────────────────────────────────────────────

@router.get("/hoy")
def obtener_wod_hoy(
    tenant_id: int = Query(None),
    alumno_id: int = Query(None),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Retorna el WOD publicado para el día de hoy del tenant del usuario.
    Si se proporciona alumno_id, retorna el WOD de la clase donde ese
    alumno tiene una reserva activa HOY (discrimina por disciplina).
    Si no hay WOD para hoy o el alumno no tiene reserva, retorna None.

    🔒 SEGURIDAD: tenant_id del token. Si viene alumno_id, solo se permite
    consultarlo para sí mismo (o staff del mismo box).
    """
    from app.models.reserva import Reserva
    from app.models.clase import Clase
    # TZ Chile: con date.today() (UTC en el contenedor) entre 20:00 y 23:59 CLT ya
    # era "mañana" y el alumno no veía el WOD de su clase de hoy.
    from app.utils.santiago import hoy_santiago

    tenant_id = current_user["tenant_id"]
    rol = current_user.get("rol", "")

    # 🔒 IDOR: si se pasa alumno_id, validar que sea el propio o staff.
    if alumno_id is not None:
        if rol not in ("coach", "admin", "administrador") and alumno_id != current_user["usuario_id"]:
            raise HTTPException(
                status_code=403,
                detail="No puedes consultar el WOD de otro alumno",
            )

    hoy = hoy_santiago()

    # Si se especifica alumno, buscar el WOD de su clase reservada hoy
    if alumno_id:
        reserva_hoy = db.query(Reserva).join(Clase, Reserva.clase_id == Clase.id).filter(
            Reserva.alumno_id == alumno_id,
            Reserva.tenant_id == tenant_id,
            Clase.fecha == hoy,
            no_cancelada(Reserva.estado)
        ).order_by(Reserva.created_at.desc()).first()

        if reserva_hoy:
            # Obtener la clase directamente (no hay relationship, usamos FK)
            clase_reservada = db.query(Clase).filter(
                Clase.id == reserva_hoy.clase_id,
                Clase.tenant_id == tenant_id
            ).first()
            if clase_reservada and clase_reservada.wod_id:
                wod = db.query(Wod).options(joinedload(Wod.bloques)).filter(
                    Wod.id == clase_reservada.wod_id,
                    Wod.tenant_id == tenant_id,
                    Wod.activo == True
                ).first()
                if wod:
                    return schemas.WodResponse.from_orm_with_names(wod)
        return None

    # Sin alumno_id: comportamiento anterior (primer WOD del día)
    wod = db.query(Wod).options(joinedload(Wod.bloques)).filter(
        Wod.tenant_id == tenant_id,
        Wod.fecha == hoy,
        Wod.activo == True
    ).order_by(Wod.created_at.desc()).first()

    if not wod:
        return None

    return schemas.WodResponse.from_orm_with_names(wod)


# ─────────────────────────────────────────────────────────────────────────────
# Intensidad relativa (%RM) — la carga prescrita en un WOD vs el RM del alumno.
# ─────────────────────────────────────────────────────────────────────────────

def _primer_entero(texto: str) -> int | None:
    """Primer número entero de un texto libre de repeticiones ("8-10", "AMRAP", "3x5").

    Devuelve `None` si no hay ningún número: esa fila gimnástica no aporta un valor
    prescrito y se descarta (no rompe el endpoint).
    """
    if not texto:
        return None
    m = re.search(r'\d+', str(texto))
    return int(m.group()) if m else None


def _filas_intensidad_relativa(rows) -> List[dict]:
    """Convierte las filas del JOIN en los ítems que devuelve el endpoint.

    Se mantiene como función pura para poder testearla SIN base: recibe las filas ya
    traídas (con la asistencia REAL filtrada en la query: `reservas.asistio`) y aplica las reglas:
      · sólo `fuerza` (kg) y `gimnastico` (reps) — cardio/metabólico se descartan;
      · fuerza: `peso` nulo o 0 se descarta;
      · gimnástico: `repeticiones` se parsea con `_primer_entero`; sin número, se descarta.
    """
    filas: List[dict] = []
    for r in rows:
        cat = categoria_de(SimpleNamespace(nombre=r.nombre, categoria=r.categoria))
        if cat not in ("fuerza", "gimnastico"):
            continue
        if cat == "fuerza":
            valor = r.peso
            if not valor:
                continue
            valor_prescrito = float(valor)
        else:  # gimnastico
            valor = _primer_entero(r.repeticiones)
            if valor is None:
                continue
            valor_prescrito = float(valor)

        filas.append({
            "fecha": r.fecha,
            "wod_id": r.wod_id,
            "movimiento_id": r.movimiento_id,
            "movimiento_nombre": r.nombre,
            "categoria": cat,
            "valor_prescrito": valor_prescrito,
        })
    return filas


def _query_intensidad_relativa(db, alumno_id, tenant_id, desde):
    """JOIN reserva (asistencia REAL) → clase → wod → wod_movimientos → movimientos.

    La fuente de "asistió" es la ÚNICA del sistema: `reservas.asistio = true` +
    la reserva no cancelada (`condicion_asistio()` de `services/asistencia_real`).
    La tabla histórica `asistencias` NO se puebla desde las pantallas, así que
    leerla dejaba el Performance Hub vacío.

    `.select_from(Reserva)` es OBLIGATORIO: sin él, el primer `.join(Clase, ...)`
    referencia `reservas` en el ON sin que esté en el FROM, y Postgres tira
    "missing FROM-clause entry for table 'reservas'" (500 en el Performance Hub).
    """
    return (
        db.query(
            Wod.fecha.label("fecha"),
            Wod.id.label("wod_id"),
            WodMovimiento.movimiento_id,
            Movimiento.nombre.label("nombre"),
            Movimiento.categoria.label("categoria"),
            WodMovimiento.peso,
            WodMovimiento.repeticiones,
        )
        .select_from(Reserva)
        .join(Clase, Reserva.clase_id == Clase.id)
        .join(Wod, Clase.wod_id == Wod.id)
        .join(WodMovimiento, WodMovimiento.wod_id == Wod.id)
        .join(Movimiento, WodMovimiento.movimiento_id == Movimiento.id)
        .filter(
            Reserva.alumno_id == alumno_id,
            Reserva.tenant_id == tenant_id,
            condicion_asistio(Reserva),
            Wod.tenant_id == tenant_id,
            Wod.fecha >= desde,
        )
        .order_by(Wod.fecha.desc())
        .limit(200)
    )


@router.get("/intensidad-relativa", response_model=List[IntensidadRelativaItem])
def intensidad_relativa_wods(
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Carga prescrita en los WODs a los que el alumno REALMENTE asistió.

    Sólo los datos del alumno del token (scoping por JWT). Últimos 90 días o 200
    registros, lo que ocurra primero. La intensidad (% del RM) la calcula el
    frontend; acá sólo se entrega la prescripción cruda.
    """
    # 🔒 SEGURIDAD: tenant y alumno SIEMPRE del token JWT, nunca del query.
    tenant_id = current_user["tenant_id"]
    alumno_id = current_user["usuario_id"]

    desde = hoy_santiago() - timedelta(days=90)
    rows = _query_intensidad_relativa(db, alumno_id, tenant_id, desde).all()

    return _filas_intensidad_relativa(rows)


@router.get("/{wod_id}", response_model=schemas.WodResponse)
def obtener_wod(
    wod_id: int,
    tenant_id: int = Query(None),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    # 🔒 SEGURIDAD: tenant_id del token; el query param se ignora.
    tenant_id = current_user["tenant_id"]
    wod = db.query(Wod).options(joinedload(Wod.bloques)).filter(
        Wod.id == wod_id, Wod.tenant_id == tenant_id).first()
    if not wod:
        raise HTTPException(status_code=404, detail="WOD no encontrado")
    return schemas.WodResponse.from_orm_with_names(wod)


@router.put("/{wod_id}", response_model=schemas.WodResponse)
def actualizar_wod(
    wod_id: int,
    wod_data: schemas.WodUpdate,
    tenant_id: int = Query(None),
    current_user: dict = Depends(get_current_coach),
    disciplina_id: int = Query(
        None, description="ID de la disciplina para validar permisos del coach (OBLIGATORIO para coaches)"),
    modo_emergencia: bool = Query(
        False, description="Modo cobertura de emergencia"),
    db: Session = Depends(get_db)
):
    """
    Actualiza un WOD existente.
    Si envía movimientos[] o fases[], reemplaza todos los movimientos previos.

    Seguridad: coach_id se obtiene del token JWT (current_user), NO de un parametro del cliente.
    tenant_id también se deriva del token JWT.
    Los coaches solo pueden editar WODs en disciplinas a las que estan asignados.
    modo_emergencia=true permite editar WODs en disciplinas no asignadas (con auditoria).
    """
    # 🔒 SEGURIDAD: tenant_id SIEMPRE del token JWT.
    tenant_id = current_user["tenant_id"]
    wod = db.query(Wod).filter(
        Wod.id == wod_id, Wod.tenant_id == tenant_id).first()
    if not wod:
        raise HTTPException(status_code=404, detail="WOD no encontrado")

    coach_id = current_user["usuario_id"]
    rol = current_user.get("rol", "")

    # Verificar que el coach_id del body coincida con el usuario autenticado (si viene en el body)
    body_coach_id = getattr(wod_data, 'coach_id', None)
    if body_coach_id and body_coach_id != coach_id:
        raise HTTPException(
            status_code=403, detail="No puedes editar WODs en nombre de otro coach")

    # Para coaches: validacion OBLIGATORIA de pertenencia a la disciplina
    if rol == "coach":
        if not disciplina_id:
            raise HTTPException(
                status_code=400, detail="disciplina_id es obligatorio para coaches")
        verificar_coach_disciplina(
            coach_id, disciplina_id, db,
            modo_emergencia=modo_emergencia,
            accion="editar_wod", tenant_id=tenant_id
        )
    # Admin: sin restricciones (bypass)

    # Actualizar campos basicos
    if wod_data.titulo is not None:
        wod.titulo = wod_data.titulo
    if wod_data.descripcion is not None:
        wod.descripcion = wod_data.descripcion
    if wod_data.estado is not None:
        wod.estado = EstadoWod[wod_data.estado]

    # Actualizar campos de texto libre
    if wod_data.calentamiento is not None:
        wod.calentamiento = wod_data.calentamiento
    if wod_data.fuerza_habilidad is not None:
        wod.fuerza_habilidad = wod_data.fuerza_habilidad
    if wod_data.wod_principal is not None:
        wod.wod_principal = wod_data.wod_principal
    if wod_data.tipo_metcon is not None:
        wod.tipo_metcon = wod_data.tipo_metcon

    # Actualizar horarios
    if wod_data.hora_inicio is not None:
        wod.hora_inicio = wod_data.hora_inicio
    if wod_data.hora_fin is not None:
        wod.hora_fin = wod_data.hora_fin

    # Reemplazar movimientos si se enviaron
    if wod_data.fases or wod_data.movimientos:
        # Borrar movimientos viejos
        db.query(WodMovimiento).filter(
            WodMovimiento.wod_id == wod_id).delete()

        if wod_data.fases:
            # Nuevo formato con fases
            orden = 1
            for fase in wod_data.fases:
                for mov in fase.movimientos:
                    wod_mov = WodMovimiento(
                        wod_id=wod.id,
                        movimiento_id=mov.movimiento_id,
                        orden=orden,
                        series=mov.series,
                        repeticiones=mov.repeticiones,
                        peso=mov.peso,
                        tiempo=mov.tiempo,
                        notas=mov.notas,
                        fase=fase.nombre
                    )
                    db.add(wod_mov)
                    orden += 1
        elif wod_data.movimientos:
            # Formato tradicional plano (con o sin fase)
            for i, mov_data in enumerate(wod_data.movimientos, start=1):
                wod_mov = WodMovimiento(
                    wod_id=wod.id,
                    movimiento_id=mov_data.movimiento_id,
                    orden=mov_data.orden or i,
                    series=mov_data.series,
                    repeticiones=mov_data.repeticiones,
                    peso=mov_data.peso,
                    tiempo=mov_data.tiempo,
                    notas=mov_data.notas,
                    fase=mov_data.fase or None
                )
                db.add(wod_mov)

    # Bloque 3: si el body trae `bloques`, se REEMPLAZAN los del WOD (mismo
    # criterio que movimientos/fases). None = no se toca; [] = WOD simple.
    if wod_data.bloques is not None:
        db.query(WodBloque).filter(WodBloque.wod_id == wod.id).delete(
            synchronize_session=False)
        for i, bloque in enumerate(wod_data.bloques, start=1):
            db.add(WodBloque(
                wod_id=wod.id,
                orden=bloque.orden or i,
                titulo=bloque.titulo,
                tipo_metcon=bloque.tipo_metcon,
                descripcion=bloque.descripcion,
            ))

    db.commit()
    db.refresh(wod)
    return schemas.WodResponse.from_orm_with_names(wod)


@router.delete("/{wod_id}")
def eliminar_wod(
    wod_id: int,
    tenant_id: int = Query(None),
    disciplina_id: int = Query(
        None, description="Disciplina del WOD (opcional; para coaches, igual que el PUT)"),
    current_user: dict = Depends(get_current_coach),
    db: Session = Depends(get_db)
):
    # 🔒 SEGURIDAD: tenant_id SIEMPRE del token JWT.
    tenant_id = current_user["tenant_id"]
    wod = db.query(Wod).filter(
        Wod.id == wod_id, Wod.tenant_id == tenant_id).first()
    if not wod:
        raise HTTPException(status_code=404, detail="WOD no encontrado")

    # ── H-03: un coach solo borra WODs PROPIOS o de una disciplina que tenga asignada ──
    # Antes cualquier coach del box podia borrar el WOD de otra disciplina/coach.
    # Los WODs no tienen disciplina_id propio: se vinculan por sus clases
    # (clases.wod_id + clases.disciplina_id). Mismo criterio que POST /clases/{id}/ampliar-cupo.
    rol = current_user.get("rol", "")
    if rol not in ("admin", "administrador"):
        uid = current_user["usuario_id"]
        if wod.coach_id != uid:
            disc_de_clases = [
                r[0] for r in db.query(Clase.disciplina_id).filter(
                    Clase.wod_id == wod.id,
                    Clase.tenant_id == tenant_id,
                    Clase.disciplina_id.isnot(None),
                ).distinct().all()
            ]
            if disciplina_id:
                disc_de_clases.append(disciplina_id)
            mis_disc = {
                r[0] for r in db.query(CoachDisciplina.disciplina_id).filter(
                    CoachDisciplina.coach_id == uid,
                    CoachDisciplina.tenant_id == tenant_id,
                    CoachDisciplina.activo == True,  # noqa: E712
                ).all()
            }
            if not (set(disc_de_clases) & mis_disc):
                raise HTTPException(
                    status_code=403,
                    detail="Solo puedes eliminar WODs propios o de una disciplina que tengas asignada",
                )

    db.delete(wod)
    db.commit()
    return {"detail": "WOD eliminado"}


# ──────────────────────────────────────────────
# ENDPOINT: ASIGNAR WOD A CLASE
# ──────────────────────────────────────────────

def _exigir_estado_publicado(estado) -> None:
    """Rechaza un estado que no sea `publicado` con el 400 de negocio.

    Se usa tanto con una fila `Wod` como con el `estado` crudo del body de
    `/wods/batch-create`, para que el mensaje y la regla sean UNA sola.
    """
    valor = getattr(estado, "value", estado) or "draft"
    if valor != EstadoWod.publicado.value:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se puede asignar un WOD que no ha sido publicado",
        )


def _exigir_wod_publicado(wod: Wod) -> None:
    """Un borrador no se puede enlazar a una clase real.

    Es la primera barrera de la cadena: si el WOD nunca se publicó, la clase no
    puede quedar apuntándolo (y el alumno no lo verá ni podrá registrarlo).
    """
    _exigir_estado_publicado(wod.estado)


@router.post("/clases/{clase_id}/asignar-wod/{wod_id}")
def asignar_wod_a_clase(
    clase_id: int,
    wod_id: int,
    tenant_id: int = Query(None),
    current_user: dict = Depends(get_current_coach),
    modo_emergencia: bool = Query(
        False, description="Modo cobertura de emergencia"),
    db: Session = Depends(get_db)
):
    """
    Vincula un WOD a una clase especifica.
    La clase debe existir y el WOD debe existir.

    Seguridad: coach validado OBLIGATORIAMENTE contra la disciplina de la clase.
    tenant_id se deriva del token JWT.
    modo_emergencia=true permite operar en disciplinas no asignadas (con auditoria).
    Admin: sin restricciones.
    """
    # 🔒 SEGURIDAD: tenant_id SIEMPRE del token JWT.
    tenant_id = current_user["tenant_id"]
    # Verificar que la clase existe
    clase = db.query(Clase).filter(
        Clase.id == clase_id,
        Clase.tenant_id == tenant_id
    ).first()
    if not clase:
        raise HTTPException(status_code=404, detail="Clase no encontrada")

    # Validacion OBLIGATORIA: coach debe pertenecer a la disciplina de la clase
    coach_id = current_user["usuario_id"]
    rol = current_user.get("rol", "")
    if rol == "coach" and clase.disciplina_id:
        verificar_coach_disciplina(
            coach_id, clase.disciplina_id, db,
            modo_emergencia=modo_emergencia,
            clase_id=clase_id, accion="asignar_wod", tenant_id=tenant_id
        )
    # Admin: bypass

    # Verificar que el WOD existe
    wod = db.query(Wod).filter(
        Wod.id == wod_id,
        Wod.tenant_id == tenant_id
    ).first()
    if not wod:
        raise HTTPException(status_code=404, detail="WOD no encontrado")

    _exigir_wod_publicado(wod)

    # Asignar WOD a la clase
    clase.wod_id = wod_id
    # Auto-asignar coach si la clase no tiene coach_id
    if clase.coach_id is None:
        clase.coach_id = current_user["usuario_id"]
    db.commit()
    db.refresh(clase)

    return {
        "mensaje": "WOD asignado a clase exitosamente",
        "clase_id": clase.id,
        "wod_id": wod.id,
        "fecha": str(clase.fecha),
        "wod_titulo": wod.titulo
    }


# ──────────────────────────────────────────────
# ENDPOINT: ASIGNAR WOD A VARIAS CLASES (BATCH)
# ──────────────────────────────────────────────

@router.post("/batch")
def asignar_wod_batch(
    body: dict,
    tenant_id: int = Query(None),
    current_user: dict = Depends(get_current_coach),
    db: Session = Depends(get_db)
):
    """
    Asigna un WOD a varias clases en una sola operacion.
    Body: { "wod_id": int, "clase_ids": [int, int, ...] }

    Seguridad: valida que el coach autenticado pertenezca a la disciplina
    de CADA clase. Si una sola clase es de una disciplina ajena, TODO el batch falla con 403.
    El batch NO acepta `modo_emergencia`: la cobertura de emergencia es una acción
    EXPLÍCITA de la clase puntual (`/clases/{id}/asignar-wod?modo_emergencia=true`),
    no algo que un coach pueda activar para todo un lote desde el body.
    Una clase ya asignada a OTRO coach tampoco se puede tocar en el batch.
    tenant_id se deriva del token JWT.
    """
    # 🔒 SEGURIDAD: tenant_id SIEMPRE del token JWT.
    tenant_id = current_user["tenant_id"]
    wod_id = body.get("wod_id")
    clase_ids = body.get("clase_ids", [])

    if not wod_id or not isinstance(clase_ids, list) or len(clase_ids) == 0:
        raise HTTPException(
            status_code=400, detail="wod_id (int) y clase_ids (list) son obligatorios")

    coach_id = current_user["usuario_id"]
    rol = current_user.get("rol", "")

    # Verificar que el WOD existe
    wod = db.query(Wod).filter(
        Wod.id == wod_id,
        Wod.tenant_id == tenant_id
    ).first()
    if not wod:
        raise HTTPException(status_code=404, detail="WOD no encontrado")

    _exigir_wod_publicado(wod)

    # FASE 1: Validar TODAS las clases ANTES de asignar (todo o nada)
    clases_a_asignar = []
    for cid in clase_ids:
        clase = db.query(Clase).filter(
            Clase.id == cid,
            Clase.tenant_id == tenant_id
        ).first()
        if not clase:
            raise HTTPException(
                status_code=404, detail=f"Clase {cid} no encontrada")

        # Validar que el coach pertenece a la disciplina de esta clase.
        # `modo_emergencia=False` FIJO: el batch no puede cubrir emergencias en lote.
        if rol == "coach" and clase.disciplina_id:
            verificar_coach_disciplina(
                coach_id, clase.disciplina_id, db,
                modo_emergencia=False,
                clase_id=cid, accion="asignar_wod", tenant_id=tenant_id
            )

        # Una clase que YA es de otro coach no se puede reasignar en lote: el
        # panel manda el coach explícito (`/supervision/...`) para eso.
        if rol == "coach" and clase.coach_id not in (None, coach_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(f"La clase {cid} esta asignada a otro coach. "
                        "Solo el admin puede reasignarla."),
            )

        clases_a_asignar.append(clase)

    # FASE 2: Asignar WOD a todas las clases validadas
    for clase in clases_a_asignar:
        clase.wod_id = wod_id
        # Auto-asignar coach si la clase no tiene coach_id
        if clase.coach_id is None:
            clase.coach_id = current_user["usuario_id"]

    db.commit()

    return {
        "mensaje": f"WOD asignado a {len(clases_a_asignar)} clase(s)",
        "wod_id": wod_id,
        "actualizadas": len(clases_a_asignar),
        "wod_titulo": wod.titulo
    }


def _clase_en_alcance(clase, fecha, disciplina_id) -> bool:
    """¿Esta clase entra en el alcance (fecha + disciplina) de la publicación?

    **Puro** (no consulta la base): recibe la clase ya cargada y devuelve el MISMO
    criterio que aplica `crear_wods_batch` en las dos ramas (día completo y clases
    elegidas), para que el vínculo y su validación no puedan divergir.

    No mira al coach a propósito: el WOD es del HORARIO, no de una persona, así que
    una clase con `coach_id` NULL (o con el coach de otro horario) también lo recibe.

    Sin `disciplina_id` NO hay alcance posible: antes eso se traducía en
    `disciplina_id IS NULL`, que no encuentra ninguna clase (la columna es NOT NULL)
    y dejaba un WOD creado en 0 clases sin ningún error.
    """
    if disciplina_id is None:
        return False
    return (getattr(clase, "fecha", None) == fecha
            and getattr(clase, "disciplina_id", None) == disciplina_id)


def _exigir_disciplina_para_alcance(alcance: str, disciplina_id, rol: str = "") -> None:
    """Publicar en TODAS las clases del día exige `disciplina_id`, sea quien sea.

    Se valida ANTES de crear cualquier WOD: el alcance "día completo" se resuelve con
    fecha + disciplina, así que sin disciplina no hay a qué clases vincular el WOD (y
    el coach/admin se quedaba con un 200 y `clases_vinculadas: 0`). Para los coaches
    el mensaje es el histórico; para el resto se explica el motivo.
    """
    if alcance != "dia_completo" or disciplina_id is not None:
        return
    if rol == "coach":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="disciplina_id es obligatorio para coaches")
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=("Publicar en TODAS las clases del día requiere disciplina_id: "
                "sin él el WOD no se puede vincular a ninguna clase"))


@router.post("/batch-create")
def crear_wods_batch(
    body: schemas.WodBatchCreateRequest,
    tenant_id: int = Query(None),
    current_user: dict = Depends(get_current_coach),
    disciplina_id: int = Query(
        None, description="ID de la disciplina para validar permisos del coach (OBLIGATORIO para coaches)"),
    modo_emergencia: bool = Query(
        False, description="Modo cobertura de emergencia"),
    db: Session = Depends(get_db)
):
    """
    Crea VARIOS WODs (uno por fecha) y los vincula a las clases de su fecha +
    disciplina activa, TODO en una sola transacción atómica.

    Body: { "wods": [ {fecha, titulo, calentamiento, fuerza_habilidad,
                        wod_principal, tipo_metcon, estado, coach_id, ...}, ... ],
            "clase_ids": [int, ...]  # OPCIONAL: alcance del vínculo }
    (mismo shape que POST /wods, una entrada por día).

    - Si algo falla a mitad de tanda (ej. día 3 de 5) => rollback completo:
      NO quedan WODs parciales.
    - Reutiliza la validación de crear_wod (verificar_coach_disciplina) y el
      vínculo clase<->WOD del POST /wods/batch (misma disciplina + fecha).
    - ALCANCE: sin `clase_ids` se vinculan TODAS las clases de la fecha +
      disciplina (histórico). Con `clase_ids` se vinculan SOLO esas clases,
      validadas contra el tenant del token (una clase de otro gimnasio nunca
      se vincula) y filtradas por fecha + disciplina de cada WOD.
    """
    # 🔒 SEGURIDAD: tenant_id SIEMPRE del token JWT.
    tenant_id = current_user["tenant_id"]
    coach_id = current_user["usuario_id"]
    rol = current_user.get("rol", "")

    if not body.wods:
        raise HTTPException(
            status_code=400, detail="Debes enviar al menos 1 WOD (wods[])")

    fechas = [w.fecha for w in body.wods]
    if len(set(fechas)) != len(fechas):
        raise HTTPException(
            status_code=400,
            detail="Fechas duplicadas en la tanda: cada WOD debe ser de una fecha distinta")

    # ── Invariante de la cadena: un borrador NO se enlaza a clases ───────────
    # Se valida ANTES de crear cualquier WOD o consultar clases: si un solo día
    # viene `draft`, no se escribe nada y las clases quedan intactas. Mismo
    # mensaje que la asignación individual y el batch.
    for wd in body.wods:
        _exigir_estado_publicado(wd.estado)

    # ── ALCANCE del vínculo (punto 2: "todas las horas" vs "solo esta hora") ──
    # clase_ids=None  → TODAS las clases de la fecha + disciplina (histórico).
    # clase_ids=[...] → SOLO esas clases. Toda la validación ocurre ANTES de
    # crear nada: si algo no cuadra, no se escribe nada en la base.
    alcance = "seleccion" if body.clase_ids is not None else "dia_completo"
    clases_alcance = []
    if body.clase_ids is not None:
        ids_pedidos = list(dict.fromkeys(int(i) for i in body.clase_ids))
        if not ids_pedidos:
            raise HTTPException(
                status_code=400,
                detail="clase_ids no puede ser una lista vacía: omitilo para publicar en todas las horas del día")
        if len(ids_pedidos) > 200:
            raise HTTPException(
                status_code=400, detail="clase_ids excede el máximo de 200 clases")
        # 🔒 SEGURIDAD: el filtro por tenant sale SIEMPRE del token JWT. Una
        # clase de otro gimnasio NO se encuentra => no se vincula jamás.
        clases_alcance = db.query(Clase).filter(
            Clase.tenant_id == tenant_id,
            Clase.id.in_(ids_pedidos),
        ).all()
        ids_encontrados = {c.id for c in clases_alcance}
        ids_ajenos = [i for i in ids_pedidos if i not in ids_encontrados]
        if ids_ajenos:
            raise HTTPException(
                status_code=404,
                detail=f"Clase(s) no encontrada(s) en tu gimnasio: {ids_ajenos}")

    # ── El WOD del día completo se vincula por fecha + disciplina ────────────
    # Sin `disciplina_id` la consulta no encuentra ninguna clase (la columna es NOT
    # NULL) y el lote terminaba en 200 con `clases_vinculadas: 0`: el admin creía
    # haber publicado. Ahora es 400 para TODOS los roles (antes sólo el coach lo
    # validaba, más abajo). El alcance "seleccion" no cambia: ahí ya viene la clase.
    _exigir_disciplina_para_alcance(alcance, disciplina_id, rol)

    # Para coaches: validación OBLIGATORIA de pertenencia a la disciplina
    # (igual que POST /wods — misma validación, no reinventar).
    if rol == "coach":
        if not disciplina_id:
            raise HTTPException(
                status_code=400, detail="disciplina_id es obligatorio para coaches")
        verificar_coach_disciplina(
            coach_id, disciplina_id, db,
            modo_emergencia=modo_emergencia,
            accion="crear_wod", tenant_id=tenant_id)

    creados = []
    clases_total = 0
    try:
        for wd in body.wods:
            if wd.coach_id and wd.coach_id != coach_id:
                raise HTTPException(
                    status_code=403, detail="No puedes crear WODs en nombre de otro coach")

            # Crear el WOD de esta fecha (misma lógica que POST /wods)
            nueva_wod = _crear_wod_obj(db, tenant_id, wd)

            # Vincular las clases de ESA fecha + disciplina activa
            # (equivalente al POST /wods/batch que hoy hace el frontend por día).
            # Las dos ramas usan el MISMO predicado puro (`_clase_en_alcance`): no
            # mira al coach, así que una clase con `coach_id` NULL —o con el coach de
            # otro horario— también recibe el WOD.
            if alcance == "seleccion":
                # "Solo esta hora": únicamente las clases elegidas que son de
                # ESA fecha y ESA disciplina (el filtro por disciplina ya viene
                # validado arriba con verificar_coach_disciplina).
                clases_dia = [
                    c for c in clases_alcance
                    if _clase_en_alcance(c, wd.fecha, disciplina_id)
                ]
                if not clases_dia:
                    # Honestidad: mejor fallar de frente (y sin escribir nada)
                    # que crear un WOD que no queda publicado en ninguna clase.
                    raise HTTPException(
                        status_code=400,
                        detail=(f"Ninguna de las clases seleccionadas es del {wd.fecha} "
                                f"en esa disciplina: no se publicó nada. Elige otra clase "
                                f"o el alcance 'todas las horas'."))
            else:
                # La consulta ya acota por fecha + disciplina (y por tenant); el
                # predicado puro se aplica igual para que el vínculo y su validación
                # sean UNA sola regla (y para descartar cualquier fila que no cuadre).
                clases_dia = [
                    c for c in db.query(Clase).filter(
                        Clase.tenant_id == tenant_id,
                        Clase.fecha == wd.fecha,
                        Clase.disciplina_id == disciplina_id,
                    ).all()
                    if _clase_en_alcance(c, wd.fecha, disciplina_id)
                ]
            clase_ids = []
            for clase in clases_dia:
                clase.wod_id = nueva_wod.id
                # Auto-asignar coach si la clase no tiene coach_id (misma regla que /wods/batch)
                if clase.coach_id is None:
                    clase.coach_id = coach_id
                clase_ids.append(clase.id)
            # Un WOD sin ninguna clase no se ve en NINGUNA pantalla del alumno: si la
            # fecha + disciplina no encontró clases se rechaza el lote entero (el
            # `except` de abajo hace el rollback: no quedan WODs sueltos).
            if not clase_ids:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(f"El WOD del {wd.fecha} no quedó en ninguna clase "
                            f"(disciplina {disciplina_id})"))
            clases_total += len(clase_ids)

            creados.append({
                "wod": schemas.WodResponse.from_orm_with_names(nueva_wod),
                "clase_ids": clase_ids,
            })

        db.commit()
    except Exception:
        # Si falla cualquier WOD de la tanda => rollback completo (sin estado parcial)
        db.rollback()
        raise

    if alcance == "seleccion":
        mensaje = (f"{len(creados)} WOD(s) creados y publicados en {clases_total} "
                   f"clase(s) seleccionada(s)")
    else:
        mensaje = f"{len(creados)} WOD(s) creados y vinculados a {clases_total} clase(s)"
    return {
        "mensaje": mensaje,
        "creados": len(creados),
        "clases_vinculadas": clases_total,
        # "seleccion" = solo las clases pedidas · "dia_completo" = todas las del día
        "alcance": alcance,
        "wods": creados,
    }


# ──────────────────────────────────────────────
# ENDPOINTS: LA SEMANA DEL ARCHIVO DEL COACH (Bloque D)
# ──────────────────────────────────────────────

@router.post("/semana-archivo", response_model=schemas.SemanaArchivoResponse)
async def previsualizar_semana(
    archivo: UploadFile = File(..., description="Planilla .xlsx, una fila por día"),
    current_user: dict = Depends(get_current_coach),
):
    """Vista previa del archivo semanal del coach: NO escribe nada.

    Devuelve los días VÁLIDOS **y** los errores del archivo, juntos: la pantalla muestra la
    vista previa y, si hay filas malas, exactamente cuál y por qué. Los errores no se
    "arreglan" en silencio porque el coach programaría días que nunca se publicaron.

    El formato (orden de columnas, celdas combinadas, filas vacías, `wod_tipo` → "Otro")
    vive en `services/wod_semana.py`, que es puro y tiene test propio sin base de datos.
    """
    if not (archivo.filename or "").lower().endswith(".xlsx"):
        raise HTTPException(
            status_code=400,
            detail="El archivo tiene que ser Excel (.xlsx), con una fila por día.")
    try:
        dias, errores = wod_semana.leer_archivo(await archivo.read())
    except wod_semana.ArchivoInvalido as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"dias": dias, "errores": errores}


@router.post("/programar-semana")
def programar_semana(
    body: schemas.SemanaWodRequest,
    disciplina_id: int = Query(
        None, description="Disciplina de la semana (OBLIGATORIA para coaches)"),
    modo_emergencia: bool = Query(
        False, description="Modo cobertura de emergencia"),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_coach),
):
    """Publica la semana que el coach revisó en la vista previa.

    DOS COSAS, EN UNA TRANSACCIÓN:
      * un WOD por día (misma construcción que `POST /wods` y `batch-create`, vía
        `_crear_wod_obj`), vinculado a las clases de ESA fecha + disciplina —o sólo a
        `clase_ids`, si el alcance es una hora puntual—;
      * el aviso de cada día que traiga texto, con la ventana de ESE día de Chile
        (`payload_aviso_de_fecha` → `rango_vigencia`). El aviso se inserta en la MISMA
        transacción (`db.add`) y no con `avisos.crear()`, que commitea por dentro: si un día
        falla, no puede quedar media semana publicada.

    EL WOD DE CADA DÍA SE VE SOLO ESE DÍA porque lleva su `fecha` (el alumno lee el WOD de
    hoy, `GET /wods/hoy`): no hay ningún job nuevo que "publique" a medianoche — es cómo
    funciona el WOD desde antes.

    REEMPLAZO: si una clase destino ya tenía un WOD anterior, ese WOD se reemplaza por el
    nuevo. El anterior sólo se borra si, después de re-apuntar todas las clases de esta
    publicación, ninguna otra clase del tenant sigue apuntándolo. Si algún WOD que sí se
    borraría tiene resultados de alumnos registrados, la publicación completa se rechaza
    con 409 y no se cambia nada en la base.
    """
    tenant_id = current_user["tenant_id"]
    coach_id = current_user["usuario_id"]
    rol = current_user.get("rol", "")

    if not body.dias:
        raise HTTPException(status_code=400, detail="No hay días para programar")

    # ── Permisos: el MISMO filtro de POST /wods y batch-create (no uno nuevo) ──
    if rol == "coach":
        if not disciplina_id:
            raise HTTPException(
                status_code=400, detail="disciplina_id es obligatorio para coaches")
        verificar_coach_disciplina(
            coach_id, disciplina_id, db,
            modo_emergencia=modo_emergencia,
            accion="programar_semana", tenant_id=tenant_id)

    # ── Alcance opcional (misma semántica de `clase_ids` en batch-create) ──
    clases_alcance = []
    if body.clase_ids is not None:
        ids_pedidos = list(dict.fromkeys(int(i) for i in body.clase_ids))
        if not ids_pedidos:
            raise HTTPException(
                status_code=400,
                detail="clase_ids no puede ser una lista vacía: omitilo para "
                       "programar el día completo")
        if len(ids_pedidos) > 200:
            raise HTTPException(
                status_code=400, detail="clase_ids excede el máximo de 200 clases")
        # 🔒 SEGURIDAD: el filtro sale del token; una clase de otro box no se encuentra.
        clases_alcance = db.query(Clase).filter(
            Clase.tenant_id == tenant_id, Clase.id.in_(ids_pedidos)).all()
        ids_encontrados = {c.id for c in clases_alcance}
        ajenos = [i for i in ids_pedidos if i not in ids_encontrados]
        if ajenos:
            raise HTTPException(
                status_code=404,
                detail=f"Clase(s) no encontrada(s) en tu gimnasio: {ajenos}")

    # El aviso de cada día, indexado por fecha (sólo los que traen texto).
    avisos_por_fecha = {
        d.fecha: d.aviso.strip() for d in body.dias if (d.aviso or "").strip()
    }

    dias_creados = []
    clases_total = 0
    avisos_creados = 0
    candidatos_reemplazo = set()
    wods_reemplazados = []
    try:
        payloads = wod_semana.payloads_de_semana([d.model_dump() for d in body.dias])
        for crudo in payloads:
            wd = schemas.WodCreate(**crudo)
            nueva_wod = _crear_wod_obj(db, tenant_id, wd)

            if clases_alcance:
                clases_dia = [
                    c for c in clases_alcance
                    if c.fecha == wd.fecha and c.disciplina_id == disciplina_id
                ]
                if not clases_dia:
                    raise HTTPException(
                        status_code=400,
                        detail=(f"Ninguna de las clases seleccionadas es del {wd.fecha} "
                                f"en esa disciplina: no se programó nada."))
            else:
                clases_dia = db.query(Clase).filter(
                    Clase.tenant_id == tenant_id,
                    Clase.fecha == wd.fecha,
                    Clase.disciplina_id == disciplina_id,
                ).all()

            ids_clase = []
            for clase in clases_dia:
                wod_anterior_id = clase.wod_id
                if wod_anterior_id is not None and wod_anterior_id != nueva_wod.id:
                    candidatos_reemplazo.add(wod_anterior_id)
                clase.wod_id = nueva_wod.id
                if clase.coach_id is None:
                    clase.coach_id = coach_id
                ids_clase.append(clase.id)
            clases_total += len(ids_clase)

            texto_aviso = avisos_por_fecha.get(wd.fecha)
            if texto_aviso:
                datos = avisos.normalizar(
                    avisos.payload_aviso_de_fecha(texto_aviso, wd.fecha))
                problemas = avisos.validar(datos)
                if problemas:
                    raise HTTPException(
                        status_code=400,
                        detail=(f"El aviso del {wd.fecha} no es válido: "
                                f"{' '.join(problemas)}"))
                db.add(AvisoMarketing(
                    tenant_id=tenant_id, creado_por=coach_id, **datos))
                avisos_creados += 1

            dias_creados.append({
                "fecha": str(wd.fecha),
                "wod_id": nueva_wod.id,
                "titulo": nueva_wod.titulo,
                "clase_ids": ids_clase,
                "aviso": bool(texto_aviso),
            })

        # Reemplazo: primero se confirman los re-apuntes de clases y se calcula
        # qué WODs anteriores quedaron SIN ninguna clase del tenant que los use.
        if candidatos_reemplazo:
            db.flush()
            siguen_en_uso = {
                fila[0] for fila in db.query(Clase.wod_id).filter(
                    Clase.tenant_id == tenant_id,
                    Clase.wod_id.in_(candidatos_reemplazo),
                ).distinct().all()
                if fila[0] is not None
            }
            a_borrar = candidatos_reemplazo - siguen_en_uso
        else:
            a_borrar = set()

        # Salvaguarda: si alguno de los WODs que se borraría tiene resultados
        # de alumnos, se rechaza TODA la publicación antes de borrar y sin commit.
        if a_borrar:
            filas_resultados = db.execute(
                text("""
                    SELECT DISTINCT w.id, w.fecha
                    FROM wods w
                    JOIN wod_resultados wr ON wr.wod_id = w.id
                    WHERE w.tenant_id = :t AND w.id IN :ids
                    ORDER BY w.fecha
                """).bindparams(bindparam("ids", expanding=True)),
                {"t": tenant_id, "ids": sorted(a_borrar)},
            ).mappings().all()
            if filas_resultados:
                fechas_afectadas = sorted({
                    fila["fecha"] for fila in filas_resultados
                })
                mensajes = [
                    "No se puede reemplazar el WOD del "
                    f"{fecha.isoformat()}: ya tiene resultados de alumnos."
                    for fecha in fechas_afectadas
                ]
                if len(fechas_afectadas) == 1:
                    cierre = " Edita ese WOD en lugar de publicar la semana de nuevo."
                else:
                    cierre = " Edita esos WODs en lugar de publicar la semana de nuevo."
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=" ".join(mensajes) + cierre,
                )

            wods_viejos = db.query(Wod).filter(
                Wod.tenant_id == tenant_id,
                Wod.id.in_(a_borrar),
            ).all()
            for wod_viejo in wods_viejos:
                db.delete(wod_viejo)
            db.flush()
            wods_reemplazados = sorted(int(i) for i in a_borrar)

        db.commit()
    except Exception:
        # Un día malo = NADA publicado (nunca media semana a medias).
        db.rollback()
        raise

    return {
        "mensaje": (f"{len(dias_creados)} día(s) programados en {clases_total} clase(s)"
                    + (f" · {avisos_creados} aviso(s) con fecha" if avisos_creados else "")),
        "dias": len(dias_creados),
        "clases_vinculadas": clases_total,
        "avisos": avisos_creados,
        "creados": dias_creados,
        "wods_reemplazados": wods_reemplazados,
    }
