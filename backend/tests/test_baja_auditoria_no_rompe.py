"""La auditoría es SECUNDARIA y AISLADA: si falla, no corta la respuesta ni descarta
los cambios pendientes del endpoint que la llama.

Bug 1 (reportado): dar de baja a un alumno (`DELETE /api/v1/usuarios/{id}`) respondía
500 aunque la baja YA estaba commiteada, porque `registrar_auditoria` dejaba escapar
el error de su propio INSERT. Para el admin el mensaje era "Error al eliminar" sobre
una baja que sí se había aplicado.

Bug 2 (este archivo): la primera corrección hacía `db.rollback()` de la sesión
COMPLETA cuando la auditoría fallaba, y eso podía descartar los cambios que el
llamador todavía tenía pendientes (un UPDATE/alta sin commitear). Ahora el INSERT de
la auditoría vive en un SAVEPOINT (`db.begin_nested()`): si falla se revierte SÓLO el
savepoint.

Contrato que fija este archivo (sin red y sin base de datos):

  1. un fallo al insertar/commitear la auditoría NO lanza: devuelve `None` y lo
     registra con `logger.warning` (accion, entidad y entidad_id);
  2. NUNCA se llama `db.rollback()` de la sesión completa, en ningún modo de fallo;
  3. los cambios pendientes del llamador SOBREVIVEN al fallo de la auditoría;
  4. si el propio rollback del savepoint falla, la excepción sigue sin escapar;
  5. camino feliz: `begin_nested` → `add` → `flush` → commit del savepoint →
     `commit` de la sesión → `refresh`, y devuelve el registro;
  6. la BAJA completa (`eliminar_usuario`) termina en 204 (devuelve `None`) aunque
     el commit de la auditoría reviente: el cambio ya está commiteado.

Correr (aislado, desde backend):
    py -3.12 -m pytest tests/test_baja_auditoria_no_rompe.py -q
"""
import logging

import pytest
from sqlalchemy.exc import InvalidRequestError

from app.api.v1.usuarios import eliminar_usuario
from app.models.auditoria import Auditoria
from app.services.auditoria_service import registrar_auditoria

LOGGER_AUDITORIA = "app.services.auditoria_service"


class _SavepointFalso:
    """SAVEPOINT de mentira: `rollback()` descarta SÓLO lo agregado desde que abrió.

    Es la pieza que distingue este fix del anterior: revertir el savepoint NO toca
    lo que la sesión ya tenía pendiente antes de abrirlo.
    """

    def __init__(self, sesion):
        self.sesion = sesion
        # Foto de la sesión al abrir el savepoint: lo anterior no se puede tocar.
        self.marca_pendientes = len(sesion.pendientes)
        self.marca_agregados = len(sesion.agregados)
        self.activo = True

    def commit(self):
        self.sesion._registrar("savepoint.commit")
        self.activo = False

    def rollback(self):
        self.sesion._registrar("savepoint.rollback")
        if not self.activo:               # igual que SQLAlchemy con uno ya liberado
            raise InvalidRequestError("el savepoint ya no está activo")
        del self.sesion.pendientes[self.marca_pendientes:]
        del self.sesion.agregados[self.marca_agregados:]
        self.activo = False


class SesionFalsa:
    """Sesión mínima: anota las llamadas, emula el SAVEPOINT y falla donde se le pida."""

    def __init__(self, falla_en=None, error=None):
        # Uno o varios puntos de falla: "flush", ("flush", "savepoint.rollback"), ...
        self.fallas = ({falla_en} if isinstance(falla_en, str) else set(falla_en or ()))
        self.error = error or RuntimeError("la tabla auditoria no acepta el INSERT")
        self.llamadas = []
        self.agregados = []
        self.pendientes = []      # lo que la sesión tiene sin commitear
        self.commitidos = []

    def _registrar(self, nombre):
        self.llamadas.append(nombre)
        if nombre in self.fallas:
            raise self.error

    def cambio_pendiente(self, descripcion):
        """El endpoint llamador deja un cambio sin commitear antes de auditar."""
        self.pendientes.append(descripcion)

    def begin_nested(self):
        self._registrar("begin_nested")
        return _SavepointFalso(self)

    def add(self, obj):
        self._registrar("add")
        self.agregados.append(obj)
        self.pendientes.append(obj)

    def flush(self):
        self._registrar("flush")

    def commit(self):
        self._registrar("commit")
        self.commitidos.extend(self.pendientes)
        self.pendientes.clear()

    def rollback(self):           # si el código la llama, queda en `llamadas`
        self._registrar("rollback")
        self.pendientes.clear()

    def refresh(self, obj):
        self._registrar("refresh")


def _avisos(caplog):
    """Warnings del logger de la auditoría (los que ve el operador en el log)."""
    return [r for r in caplog.records
            if r.name == LOGGER_AUDITORIA and r.levelno == logging.WARNING]


# ─────────────────────────────────────────────────────────────────────────────
# 1. Un fallo de la auditoría no corta la respuesta
# ─────────────────────────────────────────────────────────────────────────────
def test_un_fallo_al_insertar_la_auditoria_no_lanza(caplog):
    """El caso del bug: el INSERT de la auditoría falla y el endpoint NO ve 500."""
    db = SesionFalsa(falla_en="flush")

    with caplog.at_level(logging.WARNING, logger=LOGGER_AUDITORIA):
        resultado = registrar_auditoria(
            db, tenant_id=1, usuario_id=1001, accion="DELETE",
            entidad="usuario", entidad_id=5132, detalle={"rol": "alumno"})

    assert resultado is None, "un fallo de auditoría devuelve None, no propaga"
    assert db.llamadas == ["begin_nested", "add", "flush", "savepoint.rollback"], (
        "el INSERT va dentro del savepoint y el fallo se revierte ahí")
    avisos = _avisos(caplog)
    assert avisos, "el fallo se registra con logger.warning"
    mensaje = avisos[0].getMessage()
    for dato in ("DELETE", "usuario", "5132"):
        assert dato in mensaje, f"el warning tiene que decir {dato}: {mensaje}"


def test_un_fallo_al_commitear_la_auditoria_no_lanza(caplog):
    """También si el que falla es el commit de la sesión (no sólo el INSERT)."""
    db = SesionFalsa(falla_en="commit")

    with caplog.at_level(logging.WARNING, logger=LOGGER_AUDITORIA):
        resultado = registrar_auditoria(
            db, tenant_id=1, usuario_id=1001, accion="UPDATE",
            entidad="suscripcion", entidad_id=77)

    assert resultado is None
    assert db.llamadas == ["begin_nested", "add", "flush", "savepoint.commit", "commit"]
    assert _avisos(caplog), "el fallo se registra con logger.warning"


def test_si_el_rollback_del_savepoint_tambien_falla_no_escapa_la_excepcion(caplog):
    """Doble fallo (INSERT + rollback del savepoint): nunca tumba la request."""
    db = SesionFalsa(falla_en=("flush", "savepoint.rollback"))

    with caplog.at_level(logging.WARNING, logger=LOGGER_AUDITORIA):
        resultado = registrar_auditoria(
            db, tenant_id=1, usuario_id=1, accion="DELETE", entidad="usuario")

    assert resultado is None
    assert "savepoint.rollback" in db.llamadas
    assert len(_avisos(caplog)) >= 2, (
        "quedan los dos avisos: la auditoría falló y el savepoint no se pudo revertir")
    assert "rollback" not in db.llamadas, (
        "ni en el peor caso se revierte la sesión completa")


# ─────────────────────────────────────────────────────────────────────────────
# 2. NUNCA se revierte la sesión completa (ningún modo de fallo)
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("falla", [
    "begin_nested", "add", "flush", "savepoint.commit", "commit", "refresh",
])
def test_ningun_fallo_hace_rollback_de_la_sesion_completa(falla):
    db = SesionFalsa(falla_en=falla)
    db.cambio_pendiente("UPDATE usuarios SET estado='baja' WHERE id=5132")

    assert registrar_auditoria(
        db, tenant_id=1, usuario_id=1, accion="DELETE",
        entidad="usuario", entidad_id=5132) is None

    assert "rollback" not in db.llamadas, (
        f"falla en {falla!r}: un db.rollback() descartaría los cambios pendientes "
        "del endpoint que llamó a la auditoría")


# ─────────────────────────────────────────────────────────────────────────────
# 3. El fallo de la auditoría NO descarta los cambios pendientes del llamador
# ─────────────────────────────────────────────────────────────────────────────
def test_un_fallo_de_la_auditoria_conserva_los_cambios_pendientes_del_llamador():
    """El motivo del SAVEPOINT: el endpoint hizo un UPDATE y todavía no commiteó."""
    db = SesionFalsa(falla_en="flush")
    cambio = "UPDATE usuarios SET estado='baja', activo=false WHERE id=5132"
    db.cambio_pendiente(cambio)

    resultado = registrar_auditoria(
        db, tenant_id=1, usuario_id=1001, accion="DELETE",
        entidad="usuario", entidad_id=5132)

    assert resultado is None
    assert db.pendientes == [cambio], (
        "el UPDATE pendiente del llamador sigue en la sesión: sólo se revirtió el "
        "savepoint de la auditoría")
    assert db.agregados == [], "la fila de auditoría sí se descartó"
    assert db.commitidos == [], "no se commiteó nada (el llamador decide cuándo)"

# ─────────────────────────────────────────────────────────────────────────────
# 4. Camino feliz: la auditoría sigue guardando lo mismo de siempre
# ─────────────────────────────────────────────────────────────────────────────
def test_camino_feliz_devuelve_el_registro_y_commitea_una_vez():
    db = SesionFalsa()

    registro = registrar_auditoria(
        db, tenant_id=7, usuario_id=1001, accion="DELETE", entidad="usuario",
        entidad_id=5133, detalle={"rol": "alumno", "coach_liberado": None})

    assert isinstance(registro, Auditoria)
    assert (registro.tenant_id, registro.usuario_id) == (7, 1001)
    assert (registro.accion, registro.entidad, registro.entidad_id) == (
        "DELETE", "usuario", 5133)
    assert registro.detalle == {"rol": "alumno", "coach_liberado": None}
    assert db.llamadas == [
        "begin_nested", "add", "flush", "savepoint.commit", "commit", "refresh"]
    assert db.commitidos == [registro], "la fila se confirma con el commit de la sesión"
    assert db.pendientes == [], "no queda nada sin commitear"


def test_el_camino_feliz_no_toca_los_cambios_previos_del_llamador():
    """Un UPDATE pendiente se confirma junto con la auditoría (no se pierde ni se duplica)."""
    db = SesionFalsa()
    cambio = "UPDATE usuarios SET estado='baja' WHERE id=5132"
    db.cambio_pendiente(cambio)

    assert registrar_auditoria(
        db, tenant_id=1, usuario_id=1001, accion="DELETE",
        entidad="usuario", entidad_id=5132) is not None

    assert db.commitidos[0] == cambio, "el cambio del llamador viaja en el mismo commit"
    assert db.commitidos[1].entidad_id == 5132, "y la auditoría va con él"
    assert "rollback" not in db.llamadas


# ─────────────────────────────────────────────────────────────────────────────
# 5. La BAJA sigue respondiendo 204 aunque la auditoría reviente
# ─────────────────────────────────────────────────────────────────────────────
class _UsuarioFalso:
    """Lo mínimo que toca `eliminar_usuario` de un alumno."""

    def __init__(self, id_=5133, rol="alumno"):
        self.id = id_
        self.rol = rol
        self.estado = "activo"
        self.activo = True
        # Baja DIFERIDA (migración 097): `eliminar_usuario` la consulta para no
        # repetir una baja ya programada. `None` = no hay baja programada, así que
        # el endpoint sigue y aplica la baja inmediata (lo que este test mide).
        self.baja_programada_en = None


class _SesionBaja(SesionFalsa):
    """Commitea la baja (1er commit) y falla en el commit de la auditoría (2do)."""

    def __init__(self, usuario):
        super().__init__()
        self.usuario = usuario
        self.commits = 0
        self.rollbacks_de_sesion = 0
        self.auditorias = []

    def query(self, *args, **kwargs):
        return self

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        """`_preapprovals_a_cancelar` ordena por vencimiento desc."""
        return self

    def all(self):
        """Sin suscripciones con cobro automático: la baja NO habla con Mercado Pago."""
        return []

    def first(self):
        return self.usuario

    def scalar(self):
        """`_fin_de_acceso_vigente` pide `MAX(fecha_expiracion)`.

        `None` = el alumno no tiene un plan que dé acceso hoy ⇒ baja inmediata,
        que es exactamente lo que mide este archivo.
        """
        return None

    def add(self, obj):
        self.auditorias.append(obj)
        super().add(obj)

    def commit(self):
        self.commits += 1
        if self.commits >= 2:                 # 2° commit = auditoría
            self.llamadas.append("commit")
            raise RuntimeError("la auditoría no se pudo guardar")
        super().commit()

    def rollback(self):
        self.rollbacks_de_sesion += 1
        super().rollback()


def test_la_baja_no_devuelve_500_si_la_auditoria_falla(caplog):
    usuario = _UsuarioFalso()
    db = _SesionBaja(usuario)

    with caplog.at_level(logging.WARNING, logger=LOGGER_AUDITORIA):
        resultado = eliminar_usuario(
            usuario_id=usuario.id, db=db,
            current_user={"usuario_id": 1001, "tenant_id": 1, "rol": "administrador"})

    assert resultado is None, "204: la baja se aplicó pese al fallo de auditoría"
    assert (usuario.estado, usuario.activo) == ("baja", False)
    assert db.commits == 2, "1 commit de la baja + 1 intento de auditoría"
    assert len(db.auditorias) == 1, "la auditoría se intentó registrar"
    assert db.rollbacks_de_sesion == 0, (
        "el fallo de la auditoría no revierte la sesión completa")
    assert any(r.levelno == logging.WARNING and r.name == LOGGER_AUDITORIA
               for r in caplog.records), "el fallo queda en el log, no en la respuesta"


def test_la_baja_no_se_pierde_si_la_auditoria_falla_antes_del_commit():
    """Variante dura: la auditoría falla y la baja todavía NO se había commiteado.

    Con `db.rollback()` de la sesión completa (versión anterior) la baja se perdía
    de la sesión. Con el savepoint, el cambio pendiente queda intacto para que el
    endpoint lo confirme cuando corresponda.
    """
    db = SesionFalsa(falla_en="flush")
    db.cambio_pendiente("UPDATE usuarios SET estado='baja' WHERE id=5133")

    assert registrar_auditoria(
        db, tenant_id=1, usuario_id=1001, accion="DELETE",
        entidad="usuario", entidad_id=5133) is None

    assert db.pendientes == ["UPDATE usuarios SET estado='baja' WHERE id=5133"]
    assert db.commitidos == []
    assert "rollback" not in db.llamadas

