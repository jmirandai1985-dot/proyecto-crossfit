"""Mensualidad del sistema: reglas PURAS + permiso del dueño (sin BD ni API).

Fija:
  · `estado_cobro`: antes del día de cobro no muestra; el día del vencimiento
    es `vence_hoy`; después es `vencida` con `dias_atraso`; en meses cortos
    (febrero, abril) vence el ÚLTIMO día del mes aunque `dia_cobro` sea 30/31;
    un periodo anterior sin pagar sigue vencido aunque los siguientes estén
    pagados; no activo / sin `desde_periodo` / `desde_periodo` futuro /
    periodo pagado / periodo inválido → no muestra.
  · `get_dueno_sistema`: lista vacía (nadie pasa), con id (pasa), sin id (403).
  · validaciones puras de PUT /config y POST /pagos.
  · espejo modelo ↔ migración 113 y registro en `app/models/__init__.py`.

Correr (aislado):
    cd backend && py -3.12 -m pytest tests/test_cobro_sistema_unit.py --noconftest -q
"""
import re
import sys
from datetime import date
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import CheckConstraint, UniqueConstraint

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.config import settings  # noqa: E402
from app.core.dependencies import (  # noqa: E402
    get_dueno_sistema, ids_dueno_sistema,
)
from app.models.cobro_sistema import (  # noqa: E402
    LARGOS_TEXTO, CobroSistemaConfig, CobroSistemaPago,
)
from app.services.cobro_sistema import (  # noqa: E402
    estado_cobro, periodos_entre, validar_config, validar_pago,
    vencimiento_periodo,
)

# Lo que devuelve `estado_cobro` cuando no hay nada que avisar.
SIN_AVISO = {"mostrar": False, "estado": None, "periodo": None,
             "vence_el": None, "dias_atraso": None}


# ── 1. estado_cobro (PURA) ───────────────────────────────────────────────────
def test_antes_del_dia_de_cobro_no_se_muestra():
    estado = estado_cobro(date(2026, 12, 10), 30, "2026-12", [], True)

    assert estado == SIN_AVISO


def test_el_dia_del_vencimiento_avisa_vence_hoy():
    estado = estado_cobro(date(2026, 12, 30), 30, "2026-12", [], True)

    assert estado == {
        "mostrar": True,
        "estado": "vence_hoy",
        "periodo": "2026-12",
        "vence_el": "2026-12-30",
        "dias_atraso": 0,
    }


def test_despues_del_vencimiento_avisa_vencida_con_dias_de_atraso():
    estado = estado_cobro(date(2027, 1, 5), 30, "2026-12", [], True)

    assert estado["mostrar"] is True
    assert estado["estado"] == "vencida"
    assert estado["periodo"] == "2026-12"
    assert estado["vence_el"] == "2026-12-30"
    assert estado["dias_atraso"] == 6


def test_febrero_con_dia_30_vence_el_ultimo_dia_del_mes():
    assert vencimiento_periodo("2027-02", 30) == date(2027, 2, 28)
    assert vencimiento_periodo("2028-02", 30) == date(2028, 2, 29)  # bisiesto
    assert vencimiento_periodo("2027-04", 31) == date(2027, 4, 30)  # mes de 30
    assert vencimiento_periodo("2027-01", 31) == date(2027, 1, 31)

    # 1 de marzo: la mensualidad de febrero (día 30 → 28) ya está vencida.
    estado = estado_cobro(date(2027, 3, 1), 30, "2027-02", [], True)

    assert estado["estado"] == "vencida"
    assert estado["periodo"] == "2027-02"
    assert estado["vence_el"] == "2027-02-28"
    assert estado["dias_atraso"] == 1


def test_el_periodo_mas_antiguo_sin_pagar_sigue_vencido_aunque_el_actual_este_pagado():
    hoy = date(2027, 2, 10)

    estado = estado_cobro(hoy, 5, "2026-12", ["2027-01", "2027-02"], True)

    assert estado["mostrar"] is True
    assert estado["periodo"] == "2026-12"
    assert estado["estado"] == "vencida"
    assert estado["vence_el"] == "2026-12-05"
    assert estado["dias_atraso"] == (hoy - date(2026, 12, 5)).days


def test_con_el_anterior_pagado_el_aviso_pasa_al_mes_siguiente():
    estado = estado_cobro(date(2027, 1, 10), 5, "2026-12", ["2026-12"], True)

    assert estado["periodo"] == "2027-01"
    assert estado["estado"] == "vencida"
    assert estado["dias_atraso"] == 5


def test_no_activo_no_muestra():
    estado = estado_cobro(date(2027, 1, 5), 30, "2026-12", [], False)

    assert estado == SIN_AVISO


@pytest.mark.parametrize("desde", [None, ""])
def test_sin_desde_periodo_no_muestra(desde):
    estado = estado_cobro(date(2027, 1, 5), 30, desde, [], True)

    assert estado == SIN_AVISO


def test_desde_periodo_futuro_no_muestra():
    estado = estado_cobro(date(2026, 11, 15), 30, "2026-12", [], True)

    assert estado == SIN_AVISO


def test_periodo_pagado_no_muestra():
    estado = estado_cobro(date(2026, 12, 30), 30, "2026-12", ["2026-12"], True)

    assert estado == SIN_AVISO


@pytest.mark.parametrize("desde", ["2026-13", "2026-1", "2026", "abc", "2026-00"])
def test_desde_periodo_invalido_no_muestra(desde):
    assert estado_cobro(date(2026, 12, 30), 30, desde, [], True) == SIN_AVISO


def test_periodos_entre_avanza_de_anio_y_no_invierte():
    assert periodos_entre("2026-11", "2027-02") == [
        "2026-11", "2026-12", "2027-01", "2027-02"]
    assert periodos_entre("2026-12", "2026-11") == []
    assert periodos_entre("2026-12", "") == []


# ── 2. Permiso de dueño del sistema ──────────────────────────────────────────
def test_dueno_sistema_lista_vacia_no_deja_pasar_a_nadie(monkeypatch):
    monkeypatch.setattr(settings, "SISTEMA_DUENO_USUARIO_IDS", "")

    with pytest.raises(HTTPException) as exc:
        get_dueno_sistema({"usuario_id": 7, "rol": "administrador"})

    assert exc.value.status_code == 403


def test_dueno_sistema_con_id_en_la_lista_pasa(monkeypatch):
    monkeypatch.setattr(settings, "SISTEMA_DUENO_USUARIO_IDS", " 7 , 9 ")
    usuario = {"usuario_id": 9, "rol": "administrador"}

    assert get_dueno_sistema(usuario) is usuario


def test_dueno_sistema_sin_id_en_la_lista_es_403(monkeypatch):
    monkeypatch.setattr(settings, "SISTEMA_DUENO_USUARIO_IDS", "7,9")

    with pytest.raises(HTTPException) as exc:
        get_dueno_sistema({"usuario_id": 3, "rol": "administrador"})

    assert exc.value.status_code == 403


def test_dueno_sistema_sin_usuario_id_es_403(monkeypatch):
    monkeypatch.setattr(settings, "SISTEMA_DUENO_USUARIO_IDS", "7,9")

    with pytest.raises(HTTPException) as exc:
        get_dueno_sistema({})

    assert exc.value.status_code == 403


def test_ids_dueno_sistema_ignora_basura_y_vacios():
    assert ids_dueno_sistema(" 7 , , x, 9 ") == {7, 9}
    assert ids_dueno_sistema("") == set()
    assert ids_dueno_sistema(None) == set()


# ── 3. Validaciones puras de PUT /config ─────────────────────────────────────
@pytest.mark.parametrize("dia", [0, 32, -1, 99])
def test_dia_cobro_fuera_de_rango_es_problema(dia):
    problemas = validar_config(dia_cobro=dia)

    assert problemas and "1 y 31" in problemas[0]


@pytest.mark.parametrize("dia", [1, 15, 30, 31])
def test_dia_cobro_valido_pasa(dia):
    assert validar_config(dia_cobro=dia) == []


@pytest.mark.parametrize("monto", [0, -5])
def test_monto_no_positivo_es_problema(monto):
    problemas = validar_config(monto_clp=monto)

    assert problemas and "mayor que 0" in problemas[0]


def test_monto_positivo_y_vacio_pasan():
    assert validar_config(monto_clp=15000) == []
    assert validar_config() == []


@pytest.mark.parametrize("periodo", ["2026-13", "2026-1", "2026", "abc", "2026-00"])
def test_desde_periodo_invalido_es_problema(periodo):
    problemas = validar_config(desde_periodo=periodo)

    assert problemas and "YYYY-MM" in problemas[0]


@pytest.mark.parametrize("periodo", ["2026-01", "2026-12", "", None])
def test_desde_periodo_valido_pasa(periodo):
    assert validar_config(desde_periodo=periodo) == []


def test_texto_demasiado_largo_es_problema():
    largo = LARGOS_TEXTO["banco"]
    problemas = validar_config(textos={"banco": "X" * (largo + 1)})

    assert problemas and "banco" in problemas[0] and str(largo) in problemas[0]
    assert validar_config(textos={"banco": "X" * largo}) == []
    assert validar_config(textos={"banco": "Banco Falso", "rut": None}) == []


def test_validar_pago_revisa_periodo_y_monto():
    assert validar_pago("2026-12") == []
    assert validar_pago("2026-12", 15000) == []
    assert validar_pago("2026-13")
    assert validar_pago("2026-12", 0)
    assert validar_pago("2026-12", -1)


# ── 4. Espejo modelo ↔ migración 113 ─────────────────────────────────────────
VERSIONES = BACKEND / "alembic" / "versions"
MIGRACION = VERSIONES / "113_cobro_sistema_mensualidad.py"
_PATRON_DOWN = re.compile(r"down_revision[^=]*=\s*[\"']([^\"']+)[\"']")


def _fuente_migracion() -> str:
    return MIGRACION.read_text(encoding="utf-8")


def test_la_113_es_la_unica_hija_de_la_112_y_es_reversible():
    src = _fuente_migracion()

    assert 'revision: str = "113_cobro_sistema_mensualidad"' in src
    assert len("113_cobro_sistema_mensualidad") <= 32
    assert 'down_revision: Union[str, None] = "112_suscripcion_clases_extra"' in src
    assert "def downgrade()" in src
    assert "DROP TABLE IF EXISTS cobro_sistema_pagos" in src
    assert "DROP TABLE IF EXISTS cobro_sistema_config" in src

    hijas = []
    for ruta in sorted(VERSIONES.glob("*.py")):
        match = _PATRON_DOWN.search(ruta.read_text(encoding="utf-8", errors="replace"))
        if match and match.group(1) == "112_suscripcion_clases_extra":
            hijas.append(ruta.name)
    assert hijas == ["113_cobro_sistema_mensualidad.py"]


def test_los_modelos_espejan_columnas_check_y_unique_de_la_migracion():
    src = _fuente_migracion()
    config = CobroSistemaConfig.__table__
    pagos = CobroSistemaPago.__table__

    for tabla in ("cobro_sistema_config", "cobro_sistema_pagos"):
        assert f"CREATE TABLE IF NOT EXISTS {tabla}" in src, tabla

    for columna in ("tenant_id", "activo", "dia_cobro", "monto_clp",
                    "desde_periodo", "banco", "tipo_cuenta", "numero_cuenta",
                    "titular", "rut", "correo", "created_at", "updated_at"):
        assert columna in config.columns, columna
    for columna in ("tenant_id", "periodo", "monto_clp", "pagado_en",
                    "registrado_por"):
        assert columna in pagos.columns, columna

    uniques = {c.name for c in config.constraints if isinstance(c, UniqueConstraint)}
    assert "uq_cobro_sistema_config_tenant" in uniques
    uniques_pagos = {c.name for c in pagos.constraints if isinstance(c, UniqueConstraint)}
    assert "uq_cobro_sistema_pagos_periodo" in uniques_pagos
    checks = {c.name: str(c.sqltext) for c in config.constraints
              if isinstance(c, CheckConstraint)}
    assert "ck_cobro_sistema_config_dia_cobro" in checks
    assert "dia_cobro" in checks["ck_cobro_sistema_config_dia_cobro"]

    for nombre in ("uq_cobro_sistema_config_tenant",
                   "ck_cobro_sistema_config_dia_cobro",
                   "uq_cobro_sistema_pagos_periodo",
                   "ix_cobro_sistema_pagos_tenant"):
        assert nombre in src, nombre

    # Los largos máximos que valida PUT /config son los de las columnas.
    for campo, largo in LARGOS_TEXTO.items():
        assert config.columns[campo].type.length == largo, campo
        assert f"{campo} VARCHAR({largo})" in src, campo

    # El periodo (VARCHAR(7)) y los defaults del día de cobro.
    assert config.columns["desde_periodo"].type.length == 7
    assert pagos.columns["periodo"].type.length == 7
    assert "dia_cobro INTEGER NOT NULL DEFAULT 30" in src


def test_los_modelos_estan_registrados_en_el_paquete():
    from app.models import CobroSistemaConfig as Exportada
    from app.models import CobroSistemaPago as ExportadoPago

    assert Exportada is CobroSistemaConfig
    assert ExportadoPago is CobroSistemaPago
    init = (BACKEND / "app" / "models" / "__init__.py").read_text(encoding="utf-8")
    assert "CobroSistemaConfig" in init and "CobroSistemaPago" in init


