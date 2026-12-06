"""Los migrados de BoxMagic no pagan matrícula (hallazgo #10 / D7).

REGLA APROBADA (D7): los alumnos migrados de BoxMagic están exentos de matrícula
SIEMPRE. El vínculo que ya existe entre el padrón (`candidatos_boxmagic`) y las
cuentas (`usuarios`) es el **correo normalizado** —no hay FK—: es el mismo cruce
que usan los paneles de migración y las dos tablas tienen el correo único por box,
así que el match es 1:1 y NO hace falta ninguna columna nueva.

Sin base: la sesión es un doble (`_SesionFalsa`) que responde por entidad y registra
los filtros de la búsqueda en el padrón (para poder verificar el WHERE compilado).

Correr (aislado, sin servidor ni suite completa):
    cd backend && py -3.12 -m pytest tests/test_matricula_migrados_boxmagic.py -q --noconftest
"""
import sys
from pathlib import Path
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.models.candidato_boxmagic import CandidatoBoxmagic       # noqa: E402
from app.models.suscripcion import Suscripcion                    # noqa: E402
from app.models.tenant import Tenant                              # noqa: E402
from app.models.usuario import Usuario                            # noqa: E402
from app.services import matricula_service                        # noqa: E402

TENANT = 1
ALUMNO = 55
MONTO_MATRICULA = 20000


class _Consulta:
    """Cadena de query de mentira; `join()` devuelve el resultado del join."""

    def __init__(self, resultado=None, resultado_join=None, filtros=None):
        self._resultado = resultado
        self._resultado_join = resultado_join
        self.filtros = filtros if filtros is not None else []

    def filter(self, *args, **kwargs):
        self.filtros.extend(args)
        return self

    def order_by(self, *args, **kwargs):
        return self

    def join(self, *args, **kwargs):
        return _Consulta(self._resultado_join)

    def first(self):
        return self._resultado


class _SesionFalsa:
    """Responde por entidad: box, alumno, padrón y membresía pagada."""

    def __init__(self, *, correo_alumno="alumna@test.com", candidato=None,
                 membresia_pagada=False, matricula_activa=True):
        self.correo_alumno = correo_alumno
        self.candidato = candidato
        self.membresia_pagada = membresia_pagada
        self.tenant = SimpleNamespace(
            id=TENANT, matricula_activa=matricula_activa,
            matricula_monto_clp=MONTO_MATRICULA, matricula_activada_en=None)
        self.consultas = []

    def query(self, modelo):
        entidad = getattr(modelo, "class_", modelo)
        if entidad is Tenant:
            consulta = _Consulta(self.tenant)
        elif entidad is Usuario:
            fila = (SimpleNamespace(correo=self.correo_alumno)
                    if self.correo_alumno is not None else None)
            consulta = _Consulta(fila)
        elif entidad is CandidatoBoxmagic:
            consulta = _Consulta(self.candidato)
        elif entidad is Suscripcion:
            # Sólo la consulta CON join es la de "membresía pagada".
            consulta = _Consulta(
                None, object() if self.membresia_pagada else None)
        else:
            consulta = _Consulta(None)
        self.consultas.append(consulta)
        return consulta


def _sql(sesion):
    """Todos los WHERE que se armaron, compilados (para ver el WHERE real)."""
    return " AND ".join(
        str(filtro.compile(compile_kwargs={"literal_binds": True}))
        for consulta in sesion.consultas for filtro in consulta.filtros)


# ── La exención ─────────────────────────────────────────────────────────────
def test_un_migrado_no_paga_matricula():
    """El correo está en el padrón ⇒ no es "nuevo" y no hay matrícula."""
    sesion = _SesionFalsa(candidato=object())

    assert matricula_service.es_migrado_boxmagic(sesion, TENANT, ALUMNO) is True
    assert matricula_service.alumno_es_nuevo(sesion, TENANT, ALUMNO) is False
    assert matricula_service.monto_para_alumno(sesion, TENANT, ALUMNO) is None


def test_un_alumno_nuevo_si_paga():
    """Sin padrón y sin membresía pagada: alumno nuevo, matrícula vigente."""
    sesion = _SesionFalsa(candidato=None)

    assert matricula_service.es_migrado_boxmagic(sesion, TENANT, ALUMNO) is False
    assert matricula_service.alumno_es_nuevo(sesion, TENANT, ALUMNO) is True
    assert matricula_service.monto_para_alumno(
        sesion, TENANT, ALUMNO) == MONTO_MATRICULA


def test_un_migrado_con_membresia_pagada_tampoco_paga():
    """Las dos razones juntas: migrado Y con membresía pagada ⇒ exento."""
    sesion = _SesionFalsa(candidato=object(), membresia_pagada=True)

    assert matricula_service.alumno_es_nuevo(sesion, TENANT, ALUMNO) is False
    assert matricula_service.monto_para_alumno(sesion, TENANT, ALUMNO) is None


def test_el_match_normaliza_mayusculas_y_espacios():
    """El correo de la cuenta se normaliza antes de buscar en el padrón."""
    sesion = _SesionFalsa(correo_alumno="  Alumna@Test.COM ", candidato=object())

    assert matricula_service.es_migrado_boxmagic(sesion, TENANT, ALUMNO) is True
    assert matricula_service.monto_para_alumno(sesion, TENANT, ALUMNO) is None
    # El WHERE del padrón normaliza el otro lado y lleva el correo en minúsculas.
    texto = _sql(sesion)
    assert "lower(trim(candidatos_boxmagic.correo))" in texto
    assert "alumna@test.com" in texto


def test_un_alumno_sin_correo_no_se_exime_a_ciegas():
    sesion = _SesionFalsa(correo_alumno=None, candidato=object())

    assert matricula_service.es_migrado_boxmagic(sesion, TENANT, ALUMNO) is False
    assert matricula_service.monto_para_alumno(
        sesion, TENANT, ALUMNO) == MONTO_MATRICULA


def test_el_padron_se_busca_dentro_del_mismo_box():
    """El match es (tenant, correo): un padrón de otro box no exime."""
    sesion = _SesionFalsa(candidato=None)

    matricula_service.es_migrado_boxmagic(sesion, TENANT, ALUMNO)

    assert "candidatos_boxmagic.tenant_id = 1" in _sql(sesion)


def test_sin_matricula_vigente_no_hay_monto():
    """Si el box no cobra matrícula, nadie paga (comportamiento que no cambia)."""
    sesion = _SesionFalsa(candidato=None, matricula_activa=False)

    assert matricula_service.monto_para_alumno(sesion, TENANT, ALUMNO) is None
    assert matricula_service.alumno_es_nuevo(sesion, TENANT, ALUMNO) is True

