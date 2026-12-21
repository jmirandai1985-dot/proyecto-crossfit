"""
El archivo semanal del coach (Bloque D) — `app/services/wod_semana.py`.

POR QUÉ ES UN TEST PURO (sin API ni base de datos): el formato del .xlsx es una regla de
negocio cerrada —orden de columnas, qué es un archivo roto y qué cae en "Otro"— y no
necesita ni servidor ni rama TEST para probarse. Las planillas se arman EN MEMORIA con
openpyxl: este test no lee ni escribe ningún archivo de nadie.

Contrato que se fija acá:
  * 7 días válidos (con o sin fila de encabezado) → 7 días ordenados por fecha;
  * `wod_tipo`: "amrap " → AMRAP · "RFT" o vacío → Otro (el coach no rompe el archivo);
  * calentamiento / musculación / aviso vacíos → None (son opcionales);
  * celdas combinadas, fila vacía en el medio, fecha repetida, fecha ilegible, >7 días y
    WOD sin nombre/descripción → error explícito y NINGÚN día inventado;
  * `payloads_de_semana` mapea a los campos de la tabla (musculacion → fuerza_habilidad,
    descripción → wod_principal) y sale `estado = publicado`.
"""
from datetime import date, datetime, timedelta
from io import BytesIO

import pytest
from openpyxl import Workbook, load_workbook

from app.services.wod_semana import (COLUMNAS, MAX_DIAS, NOMBRE_HOJA_INSTRUCCIONES,
                                     NOMBRE_HOJA_SEMANA, TIPOS_VALIDOS,
                                     ArchivoInvalido, generar_plantilla, leer_archivo,
                                     lunes_de_la_semana_siguiente, normalizar_tipo,
                                     payloads_de_semana)

FILA_OK = [
    date(2026, 10, 13), "400m trote", "5x5 Back Squat", "Fran", "For Time",
    "21-15-9 Thrusters/Pull-ups", "Trae calcetas",
]


def _xlsx(filas, combinar=None) -> bytes:
    """Planilla en memoria (bytes), como la subiría el coach."""
    wb = Workbook()
    hoja = wb.active
    for fila in filas:
        hoja.append(list(fila))
    if combinar:
        hoja.merge_cells(combinar)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _semana(n=7):
    """`n` días seguidos desde el lunes 2026-10-19 (semana lunes→domingo)."""
    return [[date(2026, 10, 19 + i), None, None, f"WOD {i + 1}", "For Time",
             f"Bloque {i + 1}", None] for i in range(n)]


def test_siete_dias_validos_se_ordenan_por_fecha():
    """(1) El caso feliz: 7 filas → 7 días, ordenados aunque vengan desordenados."""
    dias, errores = leer_archivo(_xlsx(list(reversed(_semana()))))
    assert errores == []
    assert len(dias) == MAX_DIAS
    assert [d["fecha"] for d in dias] == sorted(d["fecha"] for d in dias)
    # La planilla venía al revés y el primer WOD es el del 19 (el de la fecha menor).
    assert dias[0]["fecha"] == date(2026, 10, 19)
    assert dias[0]["wod_nombre"] == "WOD 1"
    assert dias[0]["wod_tipo"] == "For Time"


def test_la_fila_de_encabezado_no_se_confunde_con_un_dia():
    """(2) Si la primera fila son los títulos, se saltea y no aparece como error."""
    filas = [["fecha", "calentamiento", "musculacion", "wod_nombre", "wod_tipo",
              "wod_descripcion", "aviso"]] + _semana(7)
    dias, errores = leer_archivo(_xlsx(filas))
    assert errores == []
    assert len(dias) == MAX_DIAS


def test_tipo_desconocido_o_vacio_cae_en_otro():
    """(3) El vocabulario: lo que no es For Time/AMRAP/EMOM cae en "Otro"."""
    assert normalizar_tipo("amrap ") == "AMRAP"
    assert normalizar_tipo("emom") == "EMOM"
    assert normalizar_tipo("For time") == "For Time"
    assert normalizar_tipo("RFT") == "Otro"
    assert normalizar_tipo("") == "Otro"
    assert normalizar_tipo(None) == "Otro"


def test_opcionales_vacios_no_rompen_y_quedan_en_none():
    """(4) Calentamiento, musculación y aviso son opcionales (celda vacía)."""
    dias, errores = leer_archivo(_xlsx([FILA_OK]))
    assert errores == []
    dia = dias[0]
    assert dia["calentamiento"] == "400m trote"
    assert dia["musculacion"] == "5x5 Back Squat"
    assert dia["aviso"] == "Trae calcetas"
    assert dia["wod_tipo"] == "For Time"

    dias, errores = leer_archivo(_xlsx([_semana(1)[0]]))
    assert errores == []
    assert dias[0]["calentamiento"] is None
    assert dias[0]["musculacion"] is None
    assert dias[0]["aviso"] is None


def test_celdas_combinadas_son_error():
    """(5) El mockup las prohíbe: no se puede leer bien un día partido en dos celdas."""
    _, errores = leer_archivo(_xlsx(_semana(3), combinar="A1:A2"))
    assert any("combinadas" in e for e in errores)


def test_fila_vacia_en_el_medio_es_error():
    """(6) Una fila en blanco no se saltea en silencio: se avisa."""
    filas = _semana(3)
    filas.insert(1, [None, None, None, None, None, None, None])
    dias, errores = leer_archivo(_xlsx(filas))
    assert any("vacía" in e for e in errores)
    assert len(dias) == 3, "los días buenos se programan igual (19, 20 y 21)"


def test_fecha_repetida_es_error():
    """(7) Dos filas para el mismo día: se avisa y no se programa dos veces."""
    filas = _semana(2)
    filas[1][0] = filas[0][0]
    dias, errores = leer_archivo(_xlsx(filas))
    assert any("repetida" in e for e in errores)
    assert len(dias) == 1


def test_fecha_ilegible_es_error():
    """(8) La fecha tiene que ser fecha de Excel o AAAA-MM-DD (y la fila mala no entra)."""
    filas = _semana(2)
    filas[1][0] = "lunes 20"
    dias, errores = leer_archivo(_xlsx(filas))
    assert any("fecha" in e.lower() for e in errores)
    assert len(dias) == 1, "sólo entra el día que sí tiene fecha legible"

    # La primera fila sin fecha legible se toma como ENCABEZADO (el mockup documenta las
    # columnas y mucha gente las pega igual): no es un día y se avisa que no hay datos.
    dias, errores = leer_archivo(_xlsx([["lunes 19", None, None, "WOD", "For Time",
                                        "bloque", None]]))
    assert dias == []
    assert any("fila" in e.lower() for e in errores)


def test_mas_de_siete_dias_no_programa_nada():
    """(9) 8 filas no son una semana: se rechaza el lote completo."""
    dias, errores = leer_archivo(_xlsx(_semana(8)))
    assert any("7" in e for e in errores)
    assert dias == []


def test_wod_sin_nombre_o_sin_descripcion_es_error():
    """(10) El WOD es lo mínimo que no puede faltar."""
    sin_nombre = _semana(1)
    sin_nombre[0][3] = None
    dias, errores = leer_archivo(_xlsx(sin_nombre))
    assert any("nombre" in e for e in errores)
    assert dias == []

    sin_desc = _semana(1)
    sin_desc[0][5] = "  "
    dias, errores = leer_archivo(_xlsx(sin_desc))
    assert any("descripción" in e for e in errores)
    assert dias == []


def test_archivo_que_no_es_xlsx():
    """(11) Un .csv renombrado no se lee "a medias": se rechaza de frente."""
    with pytest.raises(ArchivoInvalido):
        leer_archivo(b"fecha,calentamiento\n2026-10-13,400m")
    with pytest.raises(ArchivoInvalido):
        leer_archivo(b"")


def test_payloads_mapean_a_los_campos_de_la_tabla():
    """(12) El puente con la API de WODs: mismos campos que el formulario manual."""
    dias, _ = leer_archivo(_xlsx([FILA_OK]))
    payloads = payloads_de_semana(dias)
    assert len(payloads) == 1
    cuerpo = payloads[0]
    assert cuerpo["fecha"] == date(2026, 10, 13)
    assert cuerpo["titulo"] == "Fran"
    assert cuerpo["calentamiento"] == "400m trote"
    assert cuerpo["fuerza_habilidad"] == "5x5 Back Squat"      # musculacion
    assert cuerpo["wod_principal"] == "21-15-9 Thrusters/Pull-ups"
    assert cuerpo["tipo_metcon"] == "For Time"
    assert cuerpo["estado"] == "publicado"


# ══════════════════════════════════════════════════════════════════════════════
# LA PLANTILLA QUE SE DESCARGA EL COACH (los mismos encabezados que lee el lector)
# ══════════════════════════════════════════════════════════════════════════════
LUNES = date(2026, 12, 28)


def _plantilla(lunes=LUNES) -> bytes:
    return generar_plantilla(lunes)


def _fecha_de(celda) -> date:
    """La celda de fecha de la plantilla, como `date` (openpyxl la lee como datetime)."""
    return celda.date() if isinstance(celda, datetime) else celda


def test_lunes_de_la_semana_siguiente():
    """(13) El lunes posterior a hoy: con hoy lunes, el de la semana que viene."""
    assert date(2026, 12, 21).weekday() == 0        # lunes
    assert lunes_de_la_semana_siguiente(date(2026, 12, 21)) == LUNES
    assert lunes_de_la_semana_siguiente(date(2026, 12, 23)) == LUNES   # miércoles
    assert date(2026, 12, 27).weekday() == 6        # domingo
    assert lunes_de_la_semana_siguiente(date(2026, 12, 27)) == LUNES   # mañana lunes
    assert lunes_de_la_semana_siguiente(date(2026, 12, 20)) == date(2026, 12, 21)


def test_la_plantilla_trae_los_7_encabezados_y_las_6_fechas():
    """(14) Hoja activa "Semana": COLUMNAS exactas y lunes a sábado consecutivos."""
    wb = load_workbook(BytesIO(_plantilla()))
    assert wb.sheetnames == [NOMBRE_HOJA_SEMANA, NOMBRE_HOJA_INSTRUCCIONES]
    assert wb.sheetnames == ["Semana", "Instrucciones"]
    hoja = wb.active
    assert hoja.title == NOMBRE_HOJA_SEMANA

    encabezados = tuple(hoja.cell(row=1, column=i + 1).value
                        for i in range(len(COLUMNAS)))
    assert encabezados == COLUMNAS
    assert encabezados == ("fecha", "calentamiento", "musculacion", "wod_nombre",
                           "wod_tipo", "wod_descripcion", "aviso")

    fechas = [_fecha_de(hoja.cell(row=f, column=1).value) for f in range(2, 8)]
    assert fechas == [LUNES + timedelta(days=i) for i in range(6)]
    assert [f.weekday() for f in fechas] == [0, 1, 2, 3, 4, 5]   # lunes a sábado

    # Estilo útil: encabezado en negrita, fila congelada, wrap en los textos largos y
    # el resto de las celdas VACÍO (el coach las llena o borra la fila).
    assert hoja.cell(row=1, column=1).font.bold is True
    assert hoja.freeze_panes == "A2"
    assert hoja.cell(row=2, column=6).alignment.wrap_text is True     # wod_descripcion
    for fila in range(2, 8):
        for columna in range(2, len(COLUMNAS) + 1):
            assert hoja.cell(row=fila, column=columna).value is None


def test_la_lista_desplegable_de_wod_tipo_es_la_de_tipos_validos():
    """(15) La validación de `wod_tipo` lleva EXACTAMENTE TIPOS_VALIDOS (no se copia)."""
    hoja = load_workbook(BytesIO(_plantilla())).active
    validaciones = list(hoja.data_validations.dataValidation)
    assert len(validaciones) == 1
    validacion = validaciones[0]
    assert validacion.type == "list"
    valores = [t.strip() for t in validacion.formula1.strip('"').split(",")]
    assert valores == list(TIPOS_VALIDOS) == ["For Time", "AMRAP", "EMOM"]
    assert "E2" in str(validacion.sqref) and "E7" in str(validacion.sqref)


def test_la_plantilla_no_tiene_celdas_combinadas_y_su_hoja_de_instrucciones():
    """(16) Sin celdas combinadas (el lector las rechaza) y las reglas en texto simple."""
    wb = load_workbook(BytesIO(_plantilla()))
    for hoja in wb.worksheets:
        assert not list(hoja.merged_cells.ranges), f"{hoja.title} tiene celdas combinadas"

    instr = wb[NOMBRE_HOJA_INSTRUCCIONES]
    textos = "\n".join(str(c.value) for c in instr["A"] if c.value)
    assert "borra la fila completa" in textos
    assert "filas vacias" in textos
    assert "wod_tipo: For Time, AMRAP o EMOM" in textos and "Otro" in textos
    assert "son opcionales" in textos
    assert "Maximo 7 dias" in textos
    assert "Orden de las columnas" in textos
    # El ejemplo va como TEXTO en la hoja de instrucciones (nunca como fila de la semana).
    assert LUNES.isoformat() in textos
    assert "For Time" in textos and "|" in textos


def test_ida_y_vuelta_la_plantilla_llena_la_acepta_el_lector():
    """(17) Llenar las 6 filas (nombre y descripción) → 6 días y 0 errores.

    Es la garantía de la descarga: la plantilla TAL CUAL se baja, con las filas que el
    coach llena, pasa por `leer_archivo` sin un solo error. Y con una fila con fecha
    pero sin descripción da el error que documenta la hoja de instrucciones.
    """
    wb = load_workbook(BytesIO(generar_plantilla(LUNES)))
    hoja = wb.active
    for fila in range(2, 8):
        hoja.cell(row=fila, column=4, value=f"WOD del día {fila}")   # wod_nombre
        hoja.cell(row=fila, column=5, value="AMRAP")                  # wod_tipo
        hoja.cell(row=fila, column=6, value="21-15-9 Thrusters y Pull-ups")
    buf = BytesIO()
    wb.save(buf)

    dias, errores = leer_archivo(buf.getvalue())
    assert errores == []
    assert len(dias) == 6
    assert [d["fecha"] for d in dias] == [LUNES + timedelta(days=i) for i in range(6)]
    assert all(d["wod_tipo"] == "AMRAP" for d in dias)
    assert all(d["wod_nombre"] == f"WOD del día {fila}" for fila, d in enumerate(dias, 2))
    # calentamiento, musculacion y aviso son opcionales: la plantilla los deja vacíos.
    assert all(d["calentamiento"] is None and d["musculacion"] is None
               and d["aviso"] is None for d in dias)

    # Una fila con fecha pero SIN descripción: el error esperado y ningún día inventado.
    wb2 = load_workbook(BytesIO(generar_plantilla(LUNES)))
    wb2.active.cell(row=2, column=4, value="Fran")
    buf2 = BytesIO()
    wb2.save(buf2)
    dias2, errores2 = leer_archivo(buf2.getvalue())
    assert dias2 == []
    assert any("descripción" in e for e in errores2)
