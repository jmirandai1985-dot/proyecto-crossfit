"""Límite de largo de la descripción del WOD (guard del schema).

`wods.descripcion` es VARCHAR(500) (`backend/app/models/wod.py`). El schema era el
único de ese campo sin tope: un texto más largo llegaba a la base y terminaba en un
500 en vez de un 422 claro. Se alinea con Disciplina y Movimiento (`max_length=500`).

`wod_bloques.descripcion` es TEXT: ese campo NO se limita a propósito ("WOD con
bloques" guarda el detalle prescrito completo).

    cd backend && py -3.12 -m pytest tests/test_wod_schema_descripcion.py -q --noconftest
"""
import sys
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.schemas.wod import WodBloqueCreate, WodCreate, WodUpdate  # noqa: E402

LARGO_MAX = 500
TEXTO_MAX = "x" * LARGO_MAX
TEXTO_LARGO = "x" * (LARGO_MAX + 1)


def test_wod_create_acepta_el_maximo():
    wod = WodCreate(fecha=date(2026, 11, 29), descripcion=TEXTO_MAX)
    assert wod.descripcion == TEXTO_MAX


def test_wod_create_rechaza_mas_del_maximo():
    with pytest.raises(ValidationError):
        WodCreate(fecha=date(2026, 11, 29), descripcion=TEXTO_LARGO)


def test_wod_update_rechaza_mas_del_maximo():
    assert WodUpdate(descripcion=TEXTO_MAX).descripcion == TEXTO_MAX
    with pytest.raises(ValidationError):
        WodUpdate(descripcion=TEXTO_LARGO)


def test_bloque_es_texto_libre_sin_tope():
    """La descripción de un bloque vive en una columna TEXT: no se recorta."""
    texto = "x" * 2000
    assert WodBloqueCreate(descripcion=texto).descripcion == texto
