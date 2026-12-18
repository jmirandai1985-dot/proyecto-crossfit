"""Guardia contra el auto-registro de alumnos del padrón (SIN BD ni red).

Fija la matriz decidida con el usuario:
  1. correo normalizado del registro == correo normalizado de un candidato del
     tenant (estado_boxmagic != 'Completado', cualquier grupo) -> BLOQUEAR_CORREO,
     sin importar el nombre;
  2. correo distinto pero nombre con coincidencia FUERTE -> AVISAR_NOMBRE;
  3. nada -> LIBRE.

Normalización:
  * correo: sin espacios/minúsculas (`normalizar_correo`) + para gmail.com y
    googlemail.com quitar puntos y descartar `+alias` en la parte local;
  * nombre: minúsculas, sin tildes ni puntuación, tokens separados; la coincidencia
    fuerte es conjunto igual o subconjunto con >= 2 tokens en el menor; un nombre
    de 1 token NUNCA coincide.

Correr (aislado, desde backend):
    ENVIRONMENT=test EMAIL_MODO=noop py -3.12 -m pytest tests/test_guardia_padron_unit.py -q --noconftest
"""
import sys
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy.dialects import postgresql

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services import guardia_padron as gp  # noqa: E402

TENANT = 1


def _candidato(id=1, nombre="Javier Purrán", correo="javierpurran.25@gmail.com",
               estado="Activo", grupo="activacion", tenant_id=TENANT):
    return SimpleNamespace(
        id=id, nombre=nombre, correo=correo, estado_boxmagic=estado,
        grupo=grupo, tenant_id=tenant_id,
    )


def _sql(expr):
    return str(expr.compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


class QueryFalsa:
    def __init__(self, filas):
        self._filas = list(filas)
        self.filtros = []
        self.ordenes = []

    def filter(self, *expr):
        self.filtros.extend(expr)
        return self

    def order_by(self, *cols):
        self.ordenes.extend(cols)
        return self

    def all(self):
        # Emula el WHERE tenant_id que arma el servicio (sólo filtra por el int).
        tenant = None
        for expr in self.filtros:
            valor = getattr(getattr(expr, "right", None), "value", None)
            if isinstance(valor, int):
                tenant = valor
        if tenant is None:
            return list(self._filas)
        return [c for c in self._filas
                if getattr(c, "tenant_id", tenant) == tenant]


class SesionFalsa:
    def __init__(self, candidatos=()):
        self.candidatos = list(candidatos)
        self.queries = []

    def query(self, *args):
        q = QueryFalsa(self.candidatos)
        self.queries.append(q)
        return q


def _evaluar(candidatos, correo, nombre, tenant=TENANT):
    db = SesionFalsa(candidatos)
    return gp.evaluar_registro(db, tenant, correo, nombre), db


# ── 1. Bloqueo por CORREO (el nombre no importa) ──────────────────────────────
def test_correo_exacto_bloquea_aunque_el_nombre_sea_distinto():
    cand = _candidato(correo="ana.perez@gmail.com", nombre="Ana Pérez")
    res, _ = _evaluar([cand], "ana.perez@gmail.com", "Nombre Completamente Distinto")
    assert res.veredicto == gp.VEREDICTO_BLOQUEAR_CORREO
    assert res.candidato is cand


def test_correo_gmail_con_punto_distinto_bloquea():
    """Caso real: padrón javierpurran.25 y registro javierpurran25."""
    cand = _candidato(correo="javierpurran.25@gmail.com", nombre="Javier Purrán")
    for registrado in ("javierpurran25@gmail.com", "javier.purran.25@gmail.com",
                       "JAVIERPURRAN25@GMAIL.COM"):
        res, _ = _evaluar([cand], registrado, "Otro Nombre")
        assert res.veredicto == gp.VEREDICTO_BLOQUEAR_CORREO, registrado
        assert res.candidato is cand


def test_alias_mas_tag_de_gmail_bloquea():
    cand = _candidato(correo="javierpurran25@gmail.com", nombre="Javier")
    res, _ = _evaluar([cand], "javierpurran25+promo@gmail.com", "Otro")
    assert res.veredicto == gp.VEREDICTO_BLOQUEAR_CORREO
    # También al revés: el padrón tiene el alias y el registro no.
    cand_alias = _candidato(correo="javier.purran+alta@googlemail.com")
    res2, _ = _evaluar([cand_alias], "javierpurran@googlemail.com", "Otro")
    assert res2.veredicto == gp.VEREDICTO_BLOQUEAR_CORREO


def test_mayusculas_y_espacios_en_el_correo_bloquean():
    cand = _candidato(correo="  javierpurran.25@gmail.com ")
    res, _ = _evaluar([cand], "  JAVIERPURRAN25@Gmail.com  ", "Otro")
    assert res.veredicto == gp.VEREDICTO_BLOQUEAR_CORREO


def test_la_regla_gmail_no_se_aplica_a_otros_dominios():
    """En hotmail/outlook el punto SÍ importa: no se ignora."""
    cand = _candidato(correo="javierpurran.25@hotmail.com")
    res, _ = _evaluar([cand], "javierpurran25@hotmail.com", "Otro Nombre")
    assert res.veredicto == gp.VEREDICTO_LIBRE
    assert res.candidato is None


# ── 2. Aviso por NOMBRE fuerte (correo distinto) ──────────────────────────────
def test_mismo_nombre_con_correo_distinto_avisa():
    cand = _candidato(nombre="José Luis Tapia Figueroa", correo="cand@test.cl")
    res, _ = _evaluar([cand], "otro.correo@gmail.com", "Jose Luis")
    assert res.veredicto == gp.VEREDICTO_AVISAR_NOMBRE
    assert res.candidato is cand


def test_nombre_con_tildes_y_puntuacion_avisa():
    cand = _candidato(nombre="jose luis tapia figueroa", correo="cand@test.cl")
    for nombre in ("José Luis", "JOSÉ-LUIS", "  josé   luis  "):
        res, _ = _evaluar([cand], "nuevo@test.cl", nombre)
        assert res.veredicto == gp.VEREDICTO_AVISAR_NOMBRE, nombre


def test_conjunto_igual_de_tokens_avisa_en_cualquier_orden():
    cand = _candidato(nombre="José Luis Tapia Figueroa", correo="cand@test.cl")
    res, _ = _evaluar([cand], "nuevo@test.cl", "Figueroa Tapia Luis José")
    assert res.veredicto == gp.VEREDICTO_AVISAR_NOMBRE


def test_nombre_de_un_solo_token_nunca_avisa():
    cand = _candidato(nombre="José", correo="cand@test.cl")
    res, _ = _evaluar([cand], "nuevo@test.cl", "José")
    assert res.veredicto == gp.VEREDICTO_LIBRE
    # Un token contra un nombre de dos tokens tampoco coincide.
    cand2 = _candidato(nombre="José Luis", correo="cand2@test.cl")
    res2, _ = _evaluar([cand2], "nuevo@test.cl", "José")
    assert res2.veredicto == gp.VEREDICTO_LIBRE


def test_nombre_sin_tokens_o_vacio_no_avisa():
    cand = _candidato(nombre="José Luis", correo="cand@test.cl")
    for nombre in ("", None, "   ", "---"):
        res, _ = _evaluar([cand], "nuevo@test.cl", nombre)
        assert res.veredicto == gp.VEREDICTO_LIBRE, nombre


def test_el_correo_tiene_prioridad_sobre_el_nombre():
    """Correo de un candidato + nombre de otro: bloquea por correo."""
    cand_correo = _candidato(id=1, nombre="Otra Persona", correo="match@gmail.com")
    cand_nombre = _candidato(id=2, nombre="José Luis", correo="otro@test.cl")
    res, _ = _evaluar([cand_correo, cand_nombre], "match@gmail.com", "José Luis")
    assert res.veredicto == gp.VEREDICTO_BLOQUEAR_CORREO
    assert res.candidato is cand_correo


# ── 3. Exclusiones: Completado, otro tenant, nadie ────────────────────────────
def test_candidato_completado_no_bloquea_ni_avisa():
    cand = _candidato(correo="javierpurran.25@gmail.com", nombre="José Luis Tapia",
                      estado="Completado")
    res, _ = _evaluar([cand], "javierpurran25@gmail.com", "José Luis")
    assert res.veredicto == gp.VEREDICTO_LIBRE
    assert res.candidato is None


def test_candidato_de_otro_tenant_no_bloquea():
    cand = _candidato(correo="javierpurran.25@gmail.com", nombre="José Luis",
                      tenant_id=2)
    res, _ = _evaluar([cand], "javierpurran25@gmail.com", "José Luis", tenant=1)
    assert res.veredicto == gp.VEREDICTO_LIBRE
    assert res.candidato is None


def test_ninguno_coincide_queda_libre():
    cand = _candidato(nombre="Ana María Soto", correo="ana@test.cl")
    res, _ = _evaluar([cand], "nuevo@test.cl", "Carlos Pérez")
    assert res.veredicto == gp.VEREDICTO_LIBRE
    assert res.candidato is None


# ── 4. Una sola consulta, por tenant y ordenada ───────────────────────────────
def test_una_sola_consulta_al_padron_del_tenant():
    cands = [_candidato(id=3, nombre="Ana", correo="a@test.cl")]
    res, db = _evaluar(cands, "nuevo@test.cl", "Carlos")
    assert res.veredicto == gp.VEREDICTO_LIBRE
    assert len(db.queries) == 1, "una única consulta (sin N+1 ni por candidato)"
    sql = " && ".join(_sql(f) for f in db.queries[0].filtros)
    assert "candidatos_boxmagic.tenant_id = 1" in sql
    assert "candidatos_boxmagic.id" in _sql(db.queries[0].ordenes[0])


# ── 5. Mensajes de bloqueo y aviso ────────────────────────────────────────────
def test_mensaje_bloqueo_por_grupo_sin_revelar_datos():
    activo = _candidato(nombre="Javier Purrán", correo="javier@gmail.com",
                        grupo="activacion")
    recuperacion = _candidato(nombre="Javier Purrán", correo="javier@gmail.com",
                              estado="Inactivo", grupo="recuperacion")
    msg_act = gp.mensaje_bloqueo(activo)
    msg_rec = gp.mensaje_bloqueo(recuperacion)
    assert msg_act == (
        "Ya eres parte del box. Activa tu cuenta con el enlace que te enviamos "
        "al correo o escríbenos y te ayudamos.")
    assert msg_rec == (
        "Ya eres parte del box. La clase de prueba es solo para alumnos nuevos: "
        "escríbenos y coordinamos tu regreso.")
    for mensaje in (msg_act, msg_rec):
        assert "Javier" not in mensaje and "javier" not in mensaje
        assert "!" not in mensaje


def test_grupo_por_fallback_del_estado_si_falta_el_grupo():
    inactivo = _candidato(estado="Inactivo", grupo="")
    assert gp.grupo_de(inactivo) == "recuperacion"
    assert gp.mensaje_bloqueo(inactivo) == gp.MENSAJE_BLOQUEO_RECUPERACION
    activo = _candidato(estado="Activo", grupo=None)
    assert gp.mensaje_bloqueo(activo) == gp.MENSAJE_BLOQUEO_ACTIVACION


def test_mensaje_aviso_admin_indica_usuario_y_candidato():
    usuario = SimpleNamespace(nombre="José Luis", correo="nuevo@test.cl")
    cand = _candidato(nombre="José Luis Tapia", correo="cand@test.cl")
    texto = gp.mensaje_aviso_admin(usuario, cand)
    assert "Posible alumno del padrón: revisar" in texto
    assert "nuevo@test.cl" in texto and "Usuario creado" in texto
    assert "cand@test.cl" in texto and "José Luis Tapia" in texto


# ── 6. Normalizadores puros ───────────────────────────────────────────────────
def test_normalizadores():
    assert gp.normalizar_correo_gmail(" JAVIER.PURRAN.25+Promo@Gmail.COM ") == \
        "javierpurran25@gmail.com"
    assert gp.normalizar_correo_gmail("a.b+c@googlemail.com") == "ab@googlemail.com"
    assert gp.normalizar_correo_gmail("a.b+c@hotmail.com") == "a.b+c@hotmail.com"
    assert gp.normalizar_correo_gmail("sin-arroba") == "sin-arroba"
    assert gp.normalizar_correo_gmail(None) == ""
    assert gp.normalizar_nombre("  José-Luis  TAPIA,  Figueroa ") == \
        "jose luis tapia figueroa"
    assert gp.nombre_coincide_fuerte("José Luis", "jose luis tapia figueroa") is True
    assert gp.nombre_coincide_fuerte("Juan", "Juan Pérez") is False

