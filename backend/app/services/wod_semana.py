"""
El archivo semanal del coach → los WODs de la semana (y sus avisos).

QUÉ ES
------
`POST /wods/semana-archivo` recibe el .xlsx del coach (una fila por día) y devuelve la
vista previa; `POST /wods/programar-semana` guarda lo que esa vista mostró. Este módulo es
el ÚNICO lugar donde vive el formato:

  * el ORDEN de las columnas: fecha | calentamiento | musculacion | wod_nombre |
    wod_tipo | wod_descripcion | aviso;
  * la VALIDACIÓN de lo que es un archivo roto (celdas combinadas, filas vacías en el
    medio, fechas repetidas, más de 7 días y las columnas que no pueden venir vacías);
  * la NORMALIZACIÓN de `wod_tipo`: el vocabulario del mockup (For Time / AMRAP / EMOM) y
    TODO lo demás cae en "Otro" — el coach no tiene que memorizar la lista;
  * la PLANTILLA que se descarga el coach (`generar_plantilla`): los mismos encabezados,
    las fechas de lunes a sábado de la semana siguiente y la lista de `wod_tipo`, para
    que la planilla que llena SIEMPRE cumpla el formato que `leer_archivo` acepta.

Las funciones son PURAS (no tocan la BD ni FastAPI): `leer_archivo` devuelve `(dias,
errores)` y `payloads_de_semana` arma los cuerpos que consume la API de WODs. Eso es lo que
permite probar el formato completo sin base de datos (`tests/test_wod_semana.py`).
"""
from datetime import date, datetime, timedelta
from io import BytesIO

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

# Las columnas, en el orden EXACTO del mockup (el archivo no lleva nombres).
COLUMNAS = ("fecha", "calentamiento", "musculacion", "wod_nombre", "wod_tipo",
            "wod_descripcion", "aviso")

# Tipo MIME del .xlsx: el que usan la descarga de la plantilla y los tests.
MEDIA_TYPE_XLSX = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

# Tipos "bonitos" del selector; cualquier otra cosa (celda vacía, "amrap 20", "RFT")
# entra como "Otro": el coach no puede romper el archivo por cómo escribe el tipo.
TIPOS_VALIDOS = ("For Time", "AMRAP", "EMOM")
TIPO_OTRO = "Otro"

# Una semana son 7 días: más filas que eso es una planilla de otro mes.
MAX_DIAS = 7
# 2 MB: una planilla de 7 filas no llega ni cerca; el tope está para no leer cualquier cosa.
MAX_BYTES = 2 * 1024 * 1024


class ArchivoInvalido(Exception):
    """El archivo no se puede ni abrir (no es .xlsx o está corrupto)."""


def normalizar_tipo(valor) -> str:
    """`wod_tipo` de la planilla → uno de los tipos del mockup, o "Otro".

    Se compara sin importar mayúsculas ni espacios ("amrap " → "AMRAP"); lo que no
    reconoce NO se descarta ni se inventa: cae en "Otro", que es lo que el WOD muestra.
    """
    texto = valor.strip() if isinstance(valor, str) else (
        str(valor).strip() if valor is not None else "")
    for tipo in TIPOS_VALIDOS:
        if texto.lower() == tipo.lower():
            return tipo
    return TIPO_OTRO


def _texto(celda) -> str:
    """Celda → texto limpio ("" cuando viene vacía). Fechas y números también."""
    if celda is None:
        return ""
    if isinstance(celda, (datetime, date)):
        return celda.strftime("%Y-%m-%d")
    return str(celda).strip()


def _fecha(celda):
    """Celda → `date`, o None si no se entiende. Acepta celda de fecha y AAAA-MM-DD."""
    if isinstance(celda, datetime):
        return celda.date()
    if isinstance(celda, date):
        return celda
    texto = _texto(celda)
    if not texto:
        return None
    try:
        return date.fromisoformat(texto[:10])
    except ValueError:
        return None


def _fila_vacia(fila) -> bool:
    return all(_texto(c) == "" for c in fila)


def leer_archivo(contenido: bytes) -> tuple[list[dict], list[str]]:
    """El .xlsx → `(dias, errores)`: los días VÁLIDOS y el detalle de lo que falló.

    Se devuelven las dos cosas juntas (y no se corta en el primer error) para que la vista
    previa diga exactamente qué fila está mal: el coach arregla la planilla una vez, no a
    ciegas. Una fila con error NO se cuela como día programado.
    """
    if not contenido:
        raise ArchivoInvalido("El archivo llegó vacío.")
    if len(contenido) > MAX_BYTES:
        raise ArchivoInvalido("El archivo es demasiado grande (máximo 2 MB).")

    try:
        hoja = load_workbook(BytesIO(contenido), data_only=True).active
    except Exception as exc:  # openpyxl levanta varios tipos según el daño
        raise ArchivoInvalido(
            f"No se pudo leer el archivo como Excel (.xlsx): {exc}") from exc

    if hoja is None:
        raise ArchivoInvalido("El archivo no tiene ninguna hoja con datos.")

    errores = []
    combinadas = list(hoja.merged_cells.ranges) if hoja.merged_cells else []
    if combinadas:
        rangos = ", ".join(str(r) for r in combinadas[:3])
        errores.append(f"El archivo tiene celdas combinadas ({rangos}): cada día va en su "
                       "propia fila, sin celdas unidas.")

    filas = list(hoja.iter_rows(values_only=True))
    # Encabezado: si la primera fila no arranca con una fecha, se la toma como títulos
    # (el mockup documenta las columnas y mucha gente las pega igual en la planilla).
    if filas and _fecha(filas[0][0] if filas[0] else None) is None:
        filas = filas[1:]

    dias = []
    vistas = set()
    for numero, fila in enumerate(filas, start=1):
        if _fila_vacia(fila):
            # Una fila vacía EN EL MEDIO es un error explícito: si se saltea en silencio,
            # el coach cree que programó un día que nunca se publicó.
            errores.append(f"La fila {numero} está vacía: saca las filas en blanco.")
            continue

        celdas = list(fila) + [None] * (len(COLUMNAS) - len(fila))
        fecha = _fecha(celdas[0])
        if fecha is None:
            errores.append(f"Fila {numero}: la fecha tiene que ser una fecha de Excel o "
                           "venir como AAAA-MM-DD (ej. 2026-10-13).")
            continue
        if fecha in vistas:
            errores.append(f"Fila {numero}: la fecha {fecha} está repetida.")
            continue

        nombre = _texto(celdas[3])
        descripcion = _texto(celdas[5])
        if not descripcion:
            errores.append(f"Fila {numero} ({fecha}): falta la descripción del WOD.")
            continue
        if not nombre:
            errores.append(f"Fila {numero} ({fecha}): falta el nombre del WOD.")
            continue

        vistas.add(fecha)
        dias.append({
            "fecha": fecha,
            "calentamiento": _texto(celdas[1]) or None,
            "musculacion": _texto(celdas[2]) or None,
            "wod_nombre": nombre,
            "wod_tipo": normalizar_tipo(celdas[4]),
            "wod_descripcion": descripcion,
            "aviso": _texto(celdas[6]) or None,
        })

    if len(dias) > MAX_DIAS:
        errores.append(f"El archivo trae {len(dias)} días: una semana son {MAX_DIAS} "
                       "(lunes a domingo), así que no se programó nada.")
        return [], errores

    if not dias and not errores:
        errores.append("El archivo no tiene ninguna fila con datos.")

    return sorted(dias, key=lambda d: d["fecha"]), errores


def payloads_de_semana(dias: list[dict]) -> list[dict]:
    """Los días → el cuerpo de `WodCreate` de cada uno (un WOD por fecha).

    El mapeo a los nombres de la tabla es FIJO y no lo elige la pantalla:
    `musculacion` → `fuerza_habilidad` y `wod_descripcion` → `wod_principal` (los mismos
    campos que llena el formulario de Gestión de Clases). `estado` sale publicado: el WOD
    se ve el día que le toca por su propia `fecha`, sin ningún job que lo "publique".
    """
    return [{
        "fecha": dia["fecha"],
        "titulo": dia["wod_nombre"],
        "calentamiento": dia.get("calentamiento"),
        "fuerza_habilidad": dia.get("musculacion"),
        "wod_principal": dia["wod_descripcion"],
        "tipo_metcon": normalizar_tipo(dia.get("wod_tipo")),
        "estado": "publicado",
    } for dia in dias]


# ══════════════════════════════════════════════════════════════════════════════
# LA PLANTILLA que se descarga el coach (hoja "Semana" + hoja "Instrucciones")
# ══════════════════════════════════════════════════════════════════════════════
# La plantilla sale de ESTE módulo, igual que el lector: si el formato cambia, cambia
# en un solo lugar y `tests/test_wod_semana.py` prueba la ida y vuelta (plantilla →
# `leer_archivo`), así el coach no puede recibir una planilla que el lector rechace.
NOMBRE_HOJA_SEMANA = "Semana"
NOMBRE_HOJA_INSTRUCCIONES = "Instrucciones"
# Reglas del lector escritas para el coach (una por fila en la hoja "Instrucciones").
INSTRUCCIONES = (
    "Orden de las columnas (la fila 1 es el encabezado; no la borres): "
    "fecha, calentamiento, musculacion, wod_nombre, wod_tipo, wod_descripcion, aviso.",
    "La fecha va como AAAA-MM-DD (por ejemplo 2026-10-13).",
    "Escribe un dia por fila y borra la fila completa de los dias que no tengan WOD "
    "(una fila con fecha pero sin nombre y descripcion da error).",
    "No dejes filas vacias entre un dia y otro: una fila en blanco en el medio da error.",
    "wod_tipo: For Time, AMRAP o EMOM; cualquier otro queda como Otro.",
    "calentamiento, musculacion y aviso son opcionales.",
    "Maximo 7 dias (una semana, de lunes a domingo).",
    "No combines celdas: cada dia va en su propia fila.",
)
# Anchos de columna (en caracteres) del orden de COLUMNAS.
_ANCHOS = (12, 32, 32, 22, 14, 46, 30)
# Columnas (0-based) con texto largo: se ajusta el texto a la celda (wrap_text).
_COLUMNAS_CON_WRAP = (1, 2, 5)          # calentamiento, musculacion, wod_descripcion


def lunes_de_la_semana_siguiente(hoy: date) -> date:
    """Lunes de la semana SIGUIENTE a `hoy`, el día que arranca la plantilla.

    El coach publica la semana que viene: si `hoy` es lunes, el lunes de la semana
    siguiente es `hoy + 7` (no el de hoy). El resto de la semana da el próximo lunes.
    """
    return hoy - timedelta(days=hoy.weekday()) + timedelta(days=7)


def _hoja_semana(wb: Workbook, lunes: date):
    """Hoja 1 (ACTIVA): encabezados, fechas de lunes a sábado y la lista de `wod_tipo`."""
    hoja = wb.active
    hoja.title = NOMBRE_HOJA_SEMANA

    encabezado = Font(bold=True, color="3A2100")
    fondo = PatternFill("solid", fgColor="FDE4CF")     # naranja suave del box
    for columna, nombre in enumerate(COLUMNAS, start=1):
        celda = hoja.cell(row=1, column=columna, value=nombre)
        celda.font = encabezado
        celda.fill = fondo
        celda.alignment = Alignment(horizontal="center", vertical="center")
    hoja.freeze_panes = "A2"

    for columna, ancho in enumerate(_ANCHOS, start=1):
        letra = hoja.cell(row=1, column=columna).column_letter
        hoja.column_dimensions[letra].width = ancho

    # Filas 2 a 7: lunes a sábado. El resto de las celdas queda VACÍO (el coach escribe
    # su WOD y borra la fila completa de los días que no tenga).
    ultima_fila = 1 + 6
    for indice in range(6):
        fila = indice + 2
        celda = hoja.cell(row=fila, column=1, value=lunes + timedelta(days=indice))
        celda.number_format = "YYYY-MM-DD"
        for columna in _COLUMNAS_CON_WRAP:
            hoja.cell(row=fila, column=columna + 1).alignment = Alignment(
                wrap_text=True, vertical="top")

    # Lista desplegable en `wod_tipo` con los tipos del mockup (los MISMOS de
    # TIPOS_VALIDOS: no se repiten a mano).
    validacion = DataValidation(
        type="list",
        formula1='"' + ",".join(TIPOS_VALIDOS) + '"',
        allow_blank=True,
        showErrorMessage=False,     # un tipo raro NO se rechaza: el lector lo deja en "Otro"
    )
    validacion.promptTitle = "Tipo de WOD"
    validacion.prompt = "For Time, AMRAP o EMOM (cualquier otro queda como Otro)."
    hoja.add_data_validation(validacion)
    validacion.add(f"E2:E{ultima_fila}")
    return hoja


def _hoja_instrucciones(wb: Workbook, lunes: date):
    """Hoja 2: las reglas del lector en lenguaje simple y un ejemplo de fila como TEXTO."""
    hoja = wb.create_sheet(NOMBRE_HOJA_INSTRUCCIONES)
    hoja.column_dimensions["A"].width = 110
    titulo = hoja.cell(row=1, column=1, value="Cómo llenar la plantilla de la semana")
    titulo.font = Font(bold=True)
    fila = 2
    for regla in INSTRUCCIONES:
        celda = hoja.cell(row=fila, column=1, value=f"- {regla}")
        celda.alignment = Alignment(wrap_text=True, vertical="top")
        fila += 1
    # El ejemplo va como TEXTO en ESTA hoja (nunca como fila de datos en "Semana": el
    # lector la tomaría como un día más).
    hoja.cell(row=fila + 1, column=1,
              value="Ejemplo de una fila completa (copiala en la hoja Semana):"
              ).font = Font(bold=True)
    hoja.cell(
        row=fila + 2, column=1,
        value=(f"{lunes.isoformat()} | 400m trote + movilidad | 5x5 Back Squat | "
               "Fran | For Time | 21-15-9 Thrusters y Pull-ups | Trae calcetas")
    ).alignment = Alignment(wrap_text=True, vertical="top")
    hoja.cell(
        row=fila + 3, column=1,
        value=("En la hoja Semana cada dato va en su propia celda (columnas A a G), "
               "en ese orden: fecha, calentamiento, musculacion, wod_nombre, wod_tipo, "
               "wod_descripcion, aviso.")).alignment = Alignment(wrap_text=True)
    return hoja


def generar_plantilla(lunes: date) -> bytes:
    """El .xlsx de la semana que arranca el `lunes` dado, como bytes.

    * Hoja "Semana" (ACTIVA): encabezados de COLUMNAS en la fila 1 (negrita, fondo
      suave, fila congelada) y la fecha de lunes a sábado en las filas 2 a 7. Sin
      celdas combinadas. `wod_tipo` con lista desplegable de TIPOS_VALIDOS.
    * Hoja "Instrucciones": las reglas del lector y un ejemplo de fila como texto.

    Puro: no toca la base ni el disco (el endpoint devuelve estos bytes tal cual).
    """
    wb = Workbook()
    _hoja_semana(wb, lunes)
    _hoja_instrucciones(wb, lunes)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
