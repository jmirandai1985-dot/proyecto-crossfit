"""Las constantes que ESPEJA el script SQL de expiración coinciden con las de `app/`.

POR QUÉ EXISTE
--------------
`maintenance/expirar_pendientes.py` habla con la base por `psql` y **no importa
`app/` a propósito** (corre con la imagen mínima del cron), así que copia a mano dos
valores que viven en la aplicación:

  * el prefijo de los cobros automáticos (`'ap:'`) — si el script se queda con otro
    valor, vuelve a EXPIRAR los cobros recurrentes que el job de 24 h todavía tiene
    que resolver;
  * el `referencia_tipo` de un cobro de plan (`'solicitud_plan'`) — si cambia, el
    script deja de cerrar las solicitudes de plan al expirar (o cierra las ajenas).

Este test falla si cualquiera de los dos lados cambia, y también si el valor deja de
entrar al SQL por la constante (o sea, si alguien escribe el literal a mano dentro
del SQL).

Sólo lee archivos e importa `app/`: sin base, sin red y sin servidor.

    cd backend; $env:ENVIRONMENT='test'
    py -3.12 -m pytest tests/test_constantes_expirar_sincronizadas.py -q --noconftest
"""
import re
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import pytest  # noqa: E402

from maintenance import expirar_pendientes  # noqa: E402

SCRIPT = BACKEND / "maintenance" / "expirar_pendientes.py"


def _valor_en_el_script(nombre: str) -> str:
    """Valor literal de `NOMBRE = "..."` en el script (no evalúa nada)."""
    fuente = SCRIPT.read_text(encoding="utf-8")
    encontrado = re.search(rf"^{nombre}\s*=\s*([\"'])(.*?)\1\s*$", fuente,
                           re.MULTILINE)
    assert encontrado, (
        f"`maintenance/expirar_pendientes.py` dejó de declarar {nombre} = \"...\": "
        "revisá qué espeja el script")
    return encontrado.group(2)


def test_el_prefijo_de_cobro_automatico_coincide_con_app():
    """`'ap:'`: el script NO debe expirar los cobros que resuelve el job de 24 h."""
    from app.services import suscripciones_mp

    valor_script = _valor_en_el_script("PREFIJO_COBRO_AUTORIZADO")
    assert valor_script == suscripciones_mp.PREFIJO_COBRO_AUTORIZADO, (
        f"el script espeja {valor_script!r} y app usa "
        f"{suscripciones_mp.PREFIJO_COBRO_AUTORIZADO!r}")
    # `services/pagos.py` es el que decide con `es_cobro_automatico`: mismo valor.
    from app.services import pagos as servicio_pagos

    assert servicio_pagos.PREFIJO_COBRO_AUTORIZADO == valor_script


def test_el_referencia_tipo_de_solicitud_coincide_con_app():
    """`'solicitud_plan'`: sin este valor el script no cierra la solicitud correcta."""
    from app.services import pagos as servicio_pagos

    valor_script = _valor_en_el_script("REFERENCIA_SOLICITUD_PLAN")
    assert valor_script == servicio_pagos.REFERENCIA_SOLICITUD_PLAN, (
        f"el script espeja {valor_script!r} y app usa "
        f"{servicio_pagos.REFERENCIA_SOLICITUD_PLAN!r}")


@pytest.mark.parametrize("sql", ["SQL_EXPIRAR", "SQL_CONTEO"])
def test_el_sql_usa_las_constantes_y_no_el_literal(sql):
    """El SQL se arma con las constantes: nadie escribe `'ap:%'` a mano."""
    fuente = getattr(expirar_pendientes, sql)
    prefijo = expirar_pendientes.PREFIJO_COBRO_AUTORIZADO
    referencia = expirar_pendientes.REFERENCIA_SOLICITUD_PLAN

    assert f"{prefijo}%" in fuente, (
        f"{sql} no filtra los cobros automáticos con {prefijo!r}: {fuente[:120]!r}")
    assert referencia in fuente, (
        f"{sql} no filtra por {referencia!r}: los conteos no coinciden con el cierre")
