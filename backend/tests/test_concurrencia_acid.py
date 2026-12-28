"""ACID / concurrencia: las cuatro carreras que se cerraron en el backend.

Qué fija este archivo (sin red y sin base de datos):

  A. `POST /reservas` — dos reservas simultáneas del MISMO alumno en la MISMA
     clase dejan UNA reserva, UN crédito gastado y UN asiento ocupado.
  B. `POST /reservas` — dos reservas simultáneas del MISMO alumno en DOS clases
     distintas con UN solo crédito: la segunda NO se crea (double-spend).
  C. `POST /suscripciones` — dos altas simultáneas iguales crean UNA suscripción
     y UN ingreso en caja (idempotencia del alta manual).
  D. `DELETE /pedidos/{id}` — dos borrados simultáneos devuelven el stock UNA vez
     y el segundo responde 404.
  E. `PUT /pedidos/{id}` — ya no escribe `estado` a mano: delega en las reglas de
     `PUT /{id}/estado` (transiciones, código de retiro, traza de entrega).
  F. La red de la BASE: el índice único parcial `uq_reservas_clase_alumno_viva`
     (migración 057) declara lo mismo que el modelo y la app traduce su
     violación a 400 (`es_reserva_duplicada`).
  G. `DELETE /reservas/{id}` — dos cancelaciones simultáneas de reservas DISTINTAS
     de la MISMA clase dejan el aforo en 0, no en 1: el `- 1` es un UPDATE
     atómico, no un read-modify-write en Python.
  H. `DELETE /reservas/{id}` — dos devoluciones simultáneas sobre la MISMA
     membresía devuelven los DOS créditos (`+2`), no uno.
  I. `DELETE /reservas/{id}` — el crédito vuelve a la membresía que lo PAGÓ
     (`reservas.suscripcion_id`, migración 059) y no a "la mejor que tenga hoy";
     el fallback (reserva sin dato o plan ya sin acceso) se audita, y una
     reserva con `tokens_gastados = 0` no devuelve nada.
  J. `PUT /reservas/{id}` — un `estado` de cancelación en el body NO evade la
     cancelación: delega en la MISMA función del DELETE, así que devuelve el
     crédito, libera el aforo, respeta las 6h y la idempotencia (409).

Cómo se simula Postgres sin Postgres
------------------------------------
`_Sesion` imita lo ÚNICO que decide estas carreras:

  * cada request trabaja sobre una COPIA de la fila (su snapshot), que se
    escribe en la "tabla" recién al commitear — así una lectura vieja NO ve
    mágicamente lo que escribió el otro request;
  * `with_for_update()` **bloquea** la fila hasta el commit/rollback: el segundo
    request ESPERA y, al entrar, descarta su snapshot y lee lo que el primero
    commiteó (READ COMMITTED + lock, que es lo que hace Postgres);
  * un `UPDATE ... SET col = col ± 1` se aplica al valor **commiteado**, no al
    snapshot del request: Postgres toma la fila con lock y re-lee su versión
    actual. Por eso dos `- 1` simultáneos dejan `-2`. `_Sesion.sin_atomico`
    apaga eso y deja el read-modify-write viejo (el bug de G y H);
  * `commit()` aplica el índice único parcial de reservas vivas (057) y escribe
    sólo los objetos SUCIOS, como el flush de SQLAlchemy.

`_filas()` duerme `RETARDO` DESPUÉS de leer: es la ventana en la que los dos
requests leen el mismo valor. Sin eso, los dos hilos podrían turnarse por azar y
el test pasaría sin probar nada.

Dos guardas de sensibilidad apagan la protección a propósito y muestran el bug:
con el índice apagado entra una segunda reserva viva (`test_a_meta...`) y sin el
`FOR UPDATE` el mismo crédito paga dos clases (`test_b_meta...`). Lo mismo con
`sin_atomico` en G y H: con el `± 1` en Python una cancelación pisa a la otra.
No es decoración: sin ellas, un test verde no diría si el verde se debe al
arreglo o a que los dos hilos se turnaron por azar.

En J la guarda va al revés y no es de concurrencia: se reinstala el PUT viejo
(`test_j7_meta...`, que sólo escribía el `estado` del body) y se comprueba que el
crédito NO vuelve, el aforo NO baja, no se audita y el segundo PUT no da 409 —
el bug C tal cual. Si ese meta-test deja de fallar así, los tests de J ya no
están probando la delegación.

Correr (aislado):
    cd backend && py -3.12 -m pytest tests/test_concurrencia_acid.py -q --noconftest
"""
import importlib.util
import re
import sys
import threading
import time
from datetime import datetime, time as hora_del_dia, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from fastapi import HTTPException                                       # noqa: E402
from sqlalchemy.exc import IntegrityError                             # noqa: E402

from app.api.v1 import pedidos as ped                                  # noqa: E402
from app.api.v1 import reservas as res                                 # noqa: E402
from app.api.v1 import suscripciones as sus                            # noqa: E402
from app.models.reserva import (                                       # noqa: E402
    NOMBRE_INDICE_RESERVA_UNICA, Reserva, es_reserva_duplicada,
)
from app.schemas.pedido import PedidoUpdate                            # noqa: E402
from app.schemas.reserva import ReservaCreate, ReservaUpdate            # noqa: E402
from app.utils.santiago import ahora_santiago, hoy_santiago            # noqa: E402
from shared.estados import ESTADOS_CANCELADA                           # noqa: E402
from app.core.estados import ESTADO_CANCELADO                          # noqa: E402

RETARDO = 0.10                      # segundos de ventana de carrera tras cada lectura
# Sólo las tablas en las que se pelea el valor: dormir en todas haría el archivo lento.
# `clases` entra por G: la ventana es "los dos leen el aforo antes de descontarlo".
_TABLAS_EN_DISPUTA = {"suscripciones", "reservas", "pedidos", "productos", "clases"}


# ══════════════════════════════════════════════════════════════════════════════
#  Doble de la BD: "tablas" en memoria + una sesión por request
# ══════════════════════════════════════════════════════════════════════════════
class _Almacen:
    """Estado compartido por las dos requests (la base de datos)."""

    def __init__(self, sin_indice=False, **tablas):
        self._mutex = threading.Lock()
        self._candados = {}
        self.tablas = {nombre: [dict(f) for f in filas]
                       for nombre, filas in tablas.items()}
        # Arranca arriba del id más alto sembrado: un INSERT no puede pisar una fila.
        self._secuencia = max([f.get("id") or 0 for filas in self.tablas.values()
                               for f in filas] or [0])
        self.sin_indice = sin_indice

    # ── filas (con el mutex: los dos hilos leen/escriben acá) ──
    def candado(self, tabla):
        with self._mutex:
            return self._candados.setdefault(tabla, threading.Lock())

    def filas(self, tabla):
        with self._mutex:
            return [dict(f) for f in self.tablas.get(tabla, [])]

    def nuevo_id(self):
        with self._mutex:
            self._secuencia += 1
            return self._secuencia

    def guardar(self, tabla, fila):
        with self._mutex:
            destino = self.tablas.setdefault(tabla, [])
            for i, actual in enumerate(destino):
                if actual.get("id") == fila.get("id"):
                    destino[i] = dict(fila)
                    return
            destino.append(dict(fila))

    def borrar(self, tabla, ident):
        with self._mutex:
            self.tablas[tabla] = [f for f in self.tablas.get(tabla, [])
                                  if f.get("id") != ident]

    def sumar(self, tabla, ident, columna, delta):
        """`SET col = col ± 1` sobre la fila COMMITEADA (lo que hace Postgres).

        El `UPDATE` toma la fila con lock y re-lee su versión actual: NO aplica
        el snapshot del request. Por eso dos `- 1` simultáneos dejan `-2` y dos
        `+ 1`, `+2`. La guarda `WHERE col > 0` no deja bajar de cero.
        """
        with self._mutex:
            for fila in self.tablas.get(tabla, []):
                if fila.get("id") == ident:
                    actual = fila.get(columna) or 0
                    if delta < 0 and actual <= 0:
                        return
                    fila[columna] = actual + delta
                    return


def _fila_de(obj) -> dict:
    """Columnas de un modelo ORM, como dict (lo que el INSERT escribiría)."""
    return {c.name: getattr(obj, c.name) for c in obj.__table__.columns}


def _viva(fila) -> bool:
    """¿La reserva está viva? El predicado del índice parcial de la 057."""
    return getattr(fila, "estado", None) not in ESTADOS_CANCELADA


def _id_del_update(sentencia):
    """El `id` del `WHERE` de un `UPDATE` (los endpoints filtran por id)."""
    for criterio in getattr(sentencia, "_where_criteria", ()):
        izquierda = getattr(criterio, "left", None)
        if getattr(izquierda, "key", None) == "id":
            return getattr(getattr(criterio, "right", None), "value", None)
    return None


def _salto_del_update(sentencia):
    """(columna, +1/-1) del `SET col = col ± 1` (el patrón atómico del código).

    Se lee del propio `UPDATE` en vez de adivinar por tabla: así el doble sirve
    para el `+1` del aforo, el `-1` del crédito y el `+1` de la devolución sin
    tener una lista de casos que se desincronice del endpoint.
    """
    for columna, expresion in sentencia._values.items():
        operador = getattr(getattr(expresion, "operator", None), "__name__", "")
        if operador in ("add", "sub"):
            return columna.key, (1 if operador == "add" else -1)
    raise AssertionError(f"UPDATE sin salto atómico: {sentencia}")


class _Consulta:
    """`db.query(Modelo)` con lo que usan estos cuatro endpoints."""

    def __init__(self, sesion, tabla):
        self.ses = sesion
        self.tabla = tabla
        self.criterios = []
        self.orden = []
        self.bloquear = False

    # ── API fluida ──
    def filter(self, *criterios):
        self.criterios.extend(criterios)
        return self

    def join(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        # El `ORDER BY` importa de verdad: `DELETE /reservas/{id}` elige con él a
        # qué membresía vuelve el crédito y el desempate por `id` es parte del
        # contrato. Mientras fue un no-op, el doble no podía ver una elección mal
        # hecha (tomaba siempre la primera fila del almacén).
        self.orden = list(args) + list(kwargs.values())
        return self

    def with_for_update(self):
        self.bloquear = True
        return self

    def all(self):
        return self._filas()

    def first(self):
        filas = self._filas()
        return filas[0] if filas else None

    # ── el fondo ──
    def _filas(self):
        bloqueado = self.bloquear and not _Sesion.sin_lock
        if bloqueado:
            # Postgres: la segunda request ESPERA acá hasta que la primera
            # commitee, y recién entonces lee (su snapshot viejo se descarta).
            candado = self.ses.almacen.candado(self.tabla)
            candado.acquire()
            self.ses._retener(candado)
            self.ses._olvidar(self.tabla)
        filas = [f for f in self.ses._ver(self.tabla) if _cumple(f, self.criterios)]
        if self.tabla in _TABLAS_EN_DISPUTA and not bloqueado:
            # La copia YA se tomó: dormir acá es la ventana del bug. (También
            # cuando no hay filas: "no existe todavía" es justo lo que leen los
            # dos requests para crear el duplicado.)
            time.sleep(RETARDO)
        return _ordenar(filas, self.orden)


class _Sesion:
    """Sesión mínima: un request = una sesión (como `get_db`)."""

    sin_lock = False                        # meta-tests: apaga el `FOR UPDATE`
    sin_atomico = False                     # meta-tests: `± 1` en Python (el bug)

    def __init__(self, almacen):
        self.almacen = almacen
        self._copias = {}                   # (tabla, id) -> snapshot del request
        self._originales = {}               # (tabla, id) -> cómo se leyó (para "sucio")
        self._deltas = []                   # [(tabla, id, columna, +1/-1)] sin commitear
        self._nuevos = []                   # [(tabla, obj)] sin commitear
        self._borrados = set()              # {(tabla, id)}
        self._candados = []
        self.committed = False
        self.rolled_back = False

    # ── API de Session ──
    def query(self, modelo):
        return _Consulta(self, modelo.__tablename__)

    def execute(self, sentencia, parametros=None):
        """Los `UPDATE` del código: `SET col = col ± 1` y la transición de estado."""
        if not hasattr(sentencia, "table"):
            # SQL crudo (`text()`): `UPDATE reservas SET estado = 'cancelled' ...`
            return self._cancelar_reserva(parametros or {})
        tabla = sentencia.table.name
        ident = _id_del_update(sentencia)
        columna, delta = _salto_del_update(sentencia)
        copia = self._fila(tabla, ident)
        actual = getattr(copia, columna)
        if tabla == "clases" and delta > 0:
            # `UPDATE clases SET asistentes = +1 WHERE asistentes < cupo`
            if actual >= copia.cupo_maximo:
                return SimpleNamespace(rowcount=0)
        if delta < 0 and (actual is None or actual <= 0):
            # `WHERE col > 0`: en 0 la fila no entra (ni aforo ni crédito negativo)
            return SimpleNamespace(rowcount=0)
        if self.sin_atomico:
            # Meta-test: el read-modify-write viejo, sobre el SNAPSHOT del request.
            # Es el bug: el último commit pisa el valor del otro (-1 -> -1, no -2).
            setattr(copia, columna, (actual or 0) + delta)
            return SimpleNamespace(rowcount=1)
        # El `± 1` atómico: se aplica al commitear, sobre el valor de la base.
        self._deltas.append((tabla, ident, columna, delta))
        return SimpleNamespace(rowcount=1)

    def _cancelar_reserva(self, parametros):
        """`UPDATE reservas SET estado=... WHERE id AND estado NOT IN (...)`: rowcount."""
        copia = self._fila("reservas", parametros.get("rid"))
        if getattr(copia, "tenant_id", None) != parametros.get("tid"):
            return SimpleNamespace(rowcount=0)
        if getattr(copia, "estado", None) in ESTADOS_CANCELADA:
            return SimpleNamespace(rowcount=0)      # ya cancelada -> 409
        copia.estado = ESTADO_CANCELADO
        return SimpleNamespace(rowcount=1)

    def add(self, obj):
        if getattr(obj, "id", None) is None:
            obj.id = self.almacen.nuevo_id()
        self._nuevos.append((self._tabla_de(obj), obj))

    def delete(self, obj):
        self._borrados.add((self._tabla_de(obj), obj.id))

    def flush(self):
        pass                                # los ids se asignan en `add`

    def _tabla_de(self, obj):
        """A qué tabla pertenece el objeto (los modelos ORM lo dicen; las copias no)."""
        if hasattr(obj.__class__, "__tablename__"):
            return obj.__tablename__
        for (tabla, _ident), copia in self._copias.items():
            if copia is obj:
                return tabla
        raise AssertionError(f"no sé a qué tabla pertenece {obj!r}")

    def commit(self):
        for tabla, obj in self._nuevos:
            self._verificar_indice(tabla, obj)
        for tabla, ident in self._borrados:
            self.almacen.borrar(tabla, ident)
        for (tabla, ident), copia in list(self._copias.items()):
            if (tabla, ident) in self._borrados:
                continue
            # Como el flush de SQLAlchemy: se escriben sólo los objetos SUCIOS. Una
            # copia que este request no tocó no puede pisar el valor que commiteó el
            # otro (eso sería el lost update del lado del doble).
            if dict(vars(copia)) != self._originales[(tabla, ident)]:
                self.almacen.guardar(tabla, dict(vars(copia)))
        for tabla, obj in self._nuevos:
            self.almacen.guardar(tabla, _fila_de(obj))
        # Los `± 1` atómicos van al final y sobre el valor ya commiteado.
        for tabla, ident, columna, delta in self._deltas:
            self.almacen.sumar(tabla, ident, columna, delta)
        self._liberar()
        self.committed = True

    def rollback(self):
        self._copias.clear()
        self._originales.clear()
        self._nuevos.clear()
        self._borrados.clear()
        self._deltas.clear()
        self._liberar()
        self.rolled_back = True

    def refresh(self, obj):
        pass

    def expire(self, obj):
        """`Session.expire`: la fila sigue en la base y el request ya no la retiene.

        No hay nada que recargar en el doble: el endpoint sólo lee `clase_id` y
        `alumno_id` después de expirar, y el `estado` nuevo ya lo escribió el
        `UPDATE` de la reserva (el request ve su propia escritura).
        """
        pass

    # ── el fondo ──
    def _ver(self, tabla):
        """Las filas visibles para ESTA sesión, con identidad estable."""
        filas = {f.get("id"): f for f in self.almacen.filas(tabla)}
        for (suya, ident), copia in self._copias.items():
            if suya == tabla:
                filas[ident] = dict(vars(copia))
        for suya, obj in self._nuevos:
            if suya == tabla:
                filas[getattr(obj, "id", None)] = _fila_de(obj)
        for suya, ident in self._borrados:
            if suya == tabla:
                filas.pop(ident, None)
        salida = []
        for ident, bruta in filas.items():
            clave = (tabla, ident)
            if clave not in self._copias:
                self._copias[clave] = SimpleNamespace(**bruta)
                self._originales[clave] = dict(bruta)
            salida.append(self._copias[clave])
        return salida

    def _fila(self, tabla, ident):
        filas = self._ver(tabla)
        if ident is not None:
            for fila in filas:
                if getattr(fila, "id", None) == ident:
                    return fila
            raise AssertionError(f"{tabla} id={ident} no existe")
        assert len(filas) == 1, f"se esperaba una sola fila en {tabla}: {filas}"
        return filas[0]

    def _verificar_indice(self, tabla, obj):
        """El índice único PARCIAL de la 057: una reserva viva por (clase, alumno)."""
        if tabla != "reservas" or self.almacen.sin_indice or not _viva(obj):
            return
        for otra in self.almacen.filas("reservas"):
            gemela = SimpleNamespace(**otra)
            if (_viva(gemela)
                    and gemela.clase_id == obj.clase_id
                    and gemela.alumno_id == obj.alumno_id):
                raise IntegrityError(
                    "INSERT INTO reservas ...", {},
                    Exception("duplicate key value violates unique constraint "
                              f'"{NOMBRE_INDICE_RESERVA_UNICA}"'))

    def _retener(self, candado):
        self._candados.append(candado)

    def _olvidar(self, tabla):
        for clave in [c for c in self._copias if c[0] == tabla]:
            del self._copias[clave]
        for clave in [c for c in self._originales if c[0] == tabla]:
            del self._originales[clave]

    def _liberar(self):
        while self._candados:
            self._candados.pop().release()


def _cumple(fila, criterios) -> bool:
    return all(_evalua(fila, criterio) for criterio in criterios)


def _columna_de(expresion, por_dia: bool = False):
    """(columna, ¿se compara por DÍA?) de un lado de la comparación.

    `da_acceso_hoy()` compara `date(timezone('America/Santiago', col)) >= hoy`,
    así que hay que desenvolver los `func.*` hasta la columna. Sin esto el doble
    no veía el filtro de vigencia y una membresía VENCIDA seguía apareciendo como
    candidata a recibir el crédito (justo el caso que el fallback tiene que
    detectar para redirigir y auditar).
    """
    while True:
        if getattr(expresion, "key", None):
            return expresion.key, por_dia
        # `or ()` NO sirve: `FunctionElement.clauses` es un `ClauseList` de
        # SQLAlchemy y evaluarlo en un `if` lanza "Boolean value of this clause
        # is not defined".
        crudas = getattr(expresion, "clauses", None)
        partes = list(crudas) if crudas is not None else []
        if not partes:
            return None, por_dia
        if getattr(expresion, "name", None) == "date":
            por_dia = True
        expresion = partes[-1]


def _evalua(fila, criterio) -> bool:
    """Evalúa `and_()`/`or_()`, eq, comparaciones y NOT IN; lo demás no filtra."""
    crudas = getattr(criterio, "clauses", None)
    clausulas = list(crudas) if crudas is not None else []
    conector = getattr(getattr(criterio, "operator", None), "__name__", "")
    if clausulas and conector in ("and_", "or_"):
        resultados = [_evalua(fila, clausula) for clausula in clausulas]
        return all(resultados) if conector == "and_" else any(resultados)
    clave, por_dia = _columna_de(getattr(criterio, "left", None))
    derecha = getattr(criterio, "right", None)
    if clave is None or derecha is None:
        return True
    actual = getattr(fila, clave, None)
    if por_dia and isinstance(actual, datetime):
        actual = actual.date()
    valor = getattr(derecha, "value", derecha)
    operador = getattr(getattr(criterio, "operator", None), "__name__", "")
    if operador == "eq":
        return actual == valor
    if operador in ("not_in_op", "notin_op"):
        return actual not in (valor or ())
    if operador in ("ge", "le", "gt", "lt"):
        try:
            if operador == "ge":
                return actual >= valor
            if operador == "le":
                return actual <= valor
            if operador == "gt":
                return actual > valor
            return actual < valor
        except TypeError:       # columna sin dato comparable en el doble: no filtra
            return True
    return True


def _orden(expresion):
    """(columna, descendente, nulos_al_final) de una expresión de `ORDER BY`."""
    descendente = nulos_al_final = False
    while hasattr(expresion, "modifier"):
        nombre = getattr(expresion.modifier, "__name__", "")
        if nombre == "desc_op":
            descendente = True
        elif nombre == "asc_op":
            descendente = False
        elif nombre == "nulls_last_op":
            nulos_al_final = True
        elif nombre == "nulls_first_op":
            nulos_al_final = False
        expresion = expresion.element
    return getattr(expresion, "key", None), descendente, nulos_al_final


def _ordenar(filas, expresiones):
    """El `ORDER BY` de la consulta: multi-clave y estable, de atrás para adelante.

    Los `NULL` van al final con `nulls_last()` y, sin él, primero (como en
    Postgres en `DESC`); las claves sin columna reconocible se ignoran.
    """
    for expresion in reversed(list(expresiones)):
        clave, descendente, nulos_al_final = _orden(expresion)
        if clave is None:
            continue
        con_dato = [f for f in filas if getattr(f, clave, None) is not None]
        sin_dato = [f for f in filas if getattr(f, clave, None) is None]
        con_dato.sort(key=lambda f: getattr(f, clave), reverse=descendente)
        filas = con_dato + sin_dato if nulos_al_final else sin_dato + con_dato
    return filas


def _en_paralelo(*tareas):
    """Corre las tareas en hilos que arrancan a la vez (dos requests de verdad)."""
    salida = [None] * len(tareas)
    barrera = threading.Barrier(len(tareas))

    def correr(indice, tarea):
        barrera.wait(timeout=10)
        try:
            salida[indice] = ("ok", tarea())
        except Exception as error:      # noqa: BLE001  (el test compara el tipo)
            salida[indice] = ("error", error)

    hilos = [threading.Thread(target=correr, args=(i, t)) for i, t in enumerate(tareas)]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join(timeout=20)
        assert not hilo.is_alive(), "un request quedó colgado (deadlock)"
    return salida


def _exitos(resultados):
    return [valor for etiqueta, valor in resultados if etiqueta == "ok"]


def _fallos(resultados):
    return [valor for etiqueta, valor in resultados if etiqueta == "error"]


# ══════════════════════════════════════════════════════════════════════════════
#  Andamiaje: rate limit / efectos de segundo plano apagados
# ══════════════════════════════════════════════════════════════════════════════
@pytest.fixture(autouse=True)
def _sin_rate_limit():
    """`POST /reservas` y `POST /suscripciones` están detrás de slowapi.

    Acá se llaman como funciones: sin `Request` real, slowapi se apaga (es su
    forma documentada de testear; `enabled` se mira en cada llamada).
    """
    previo_res, previo_sus = res.limiter.enabled, sus.limiter.enabled
    res.limiter.enabled = False
    sus.limiter.enabled = False
    yield
    res.limiter.enabled = previo_res
    sus.limiter.enabled = previo_sus


@pytest.fixture(autouse=True)
def _sin_segundo_plano(monkeypatch):
    """Churn (BackgroundTasks), auditoría y referidos no son parte de la carrera."""
    from app.services import churn_service
    monkeypatch.setattr(churn_service, "programar_recalculo", lambda *a, **k: None)
    monkeypatch.setattr(res, "registrar_auditoria", lambda *a, **k: None)
    monkeypatch.setattr(sus, "registrar_auditoria", lambda *a, **k: None)
    monkeypatch.setattr(sus.referidos_service, "confirmar_compra", lambda *a, **k: None)


# ══════════════════════════════════════════════════════════════════════════════
#  Semilla
# ══════════════════════════════════════════════════════════════════════════════
HOY = hoy_santiago()
VENCE = datetime.now(timezone.utc) + timedelta(days=10)


def _clase(ident, cupo=10, asistentes=0, fecha=None, hora_inicio=hora_del_dia(12, 0)):
    return {"id": ident, "tenant_id": 1, "fecha": fecha or HOY,
            "hora_inicio": hora_inicio, "cancelada": False,
            "cupo_maximo": cupo, "asistentes_confirmados": asistentes}


def _alumno(ident=42):
    return {"id": ident, "tenant_id": 1, "rol": "alumno",
            "nombre": "Alumno de prueba"}


def _membresia(creditos, ident=1, usuario_id=42):
    return {"id": ident, "tenant_id": 1, "usuario_id": usuario_id, "plan_id": 3,
            "estado": "activo", "creditos_totales": creditos,
            "creditos_disponibles": creditos,
            "fecha_inicio": HOY, "fecha_expiracion": VENCE}


def _reserva(ident, clase_id, alumno_id=42, estado="confirmada",
             suscripcion_id=None, tokens_gastados=1):
    """Una fila de `reservas`.

    `suscripcion_id` (migración 059) y `tokens_gastados` son obligatorios acá
    aunque el caso no los mire: el doble devuelve `SimpleNamespace`, así que un
    campo que falta explota con `AttributeError` en vez de valer None como en la
    base (donde `suscripcion_id` es NULL y `tokens_gastados` tiene DEFAULT 0).
    """
    return {"id": ident, "tenant_id": 1, "clase_id": clase_id,
            "alumno_id": alumno_id, "estado": estado,
            "suscripcion_id": suscripcion_id,
            "tokens_gastados": tokens_gastados}


def _pedido(estado="pendiente", cantidad=3):
    # `variante_id`/`talla` existen en el modelo desde la migración 083 (tallas del
    # Bazar). Acá el pedido va SIN talla: el DELETE debe devolver el stock plano.
    return {"id": 7, "tenant_id": 1, "alumno_id": 42, "producto_id": 5,
            "variante_id": None, "talla": None,
            "cantidad": cantidad, "estado": estado}


def _producto(stock=10):
    # `tiene_variantes` (083): en False el DELETE devuelve el stock plano.
    return {"id": 5, "tenant_id": 1, "nombre": "Polera", "stock": stock,
            "tiene_variantes": False}


def _con_sesion(almacen, llamada):
    """Corre la llamada con su propia sesión; si falla, la cierra (rollback).

    Es lo que hace `get_db` al cerrar la sesión: la transacción (y sus locks) se
    suelta. Sin esto, un error dentro de un endpoint dejaría el lock tomado y el
    OTRO request quedaría esperando para siempre.
    """
    sesion = _Sesion(almacen)
    try:
        return llamada(sesion)
    except BaseException:
        sesion.rollback()
        raise


def _reservar(almacen, clase_id):
    """Un request de `POST /reservas`: el alumno 42 reservando para sí mismo."""
    return _con_sesion(almacen, lambda sesion: res.crear_reserva(
        request=None,                   # slowapi se apaga en el fixture
        reserva_data=ReservaCreate(clase_id=clase_id, alumno_id=42, tenant_id=1),
        background_tasks=None,
        db=sesion,
        current_user={"tenant_id": 1, "usuario_id": 42, "rol": "alumno"},
    ))


def _borrar_pedido(almacen):
    """Un request de `DELETE /pedidos/{id}` (admin del box 1)."""
    return _con_sesion(almacen, lambda sesion: ped.eliminar_pedido(
        pedido_id=7,
        db=sesion,
        current_user={"tenant_id": 1, "usuario_id": 9, "rol": "admin"},
    ))


def _alta_de_plan(almacen):
    """Un request de `POST /suscripciones` (alta manual del admin)."""
    return _con_sesion(almacen, lambda sesion: sus.crear_suscripcion(
        request=None,                   # slowapi se apaga en el fixture
        data=sus.SuscripcionCreate(tenant_id=1, usuario_id=42, plan_id=3,
                                   creditos_totales=10, creditos_disponibles=10),
        background_tasks=None,
        db=sesion,
        current_user={"tenant_id": 1, "usuario_id": 9, "rol": "admin"},
    ))


def _almacen_de_reservas(creditos, *clases):
    return _Almacen(clases=list(clases), usuarios=[_alumno()],
                    suscripciones=[_membresia(creditos)], reservas=[])


# ══════════════════════════════════════════════════════════════════════════════
#  A. POST /reservas: el duplicado (misma clase, dos clics)
# ══════════════════════════════════════════════════════════════════════════════
def test_a_dos_reservas_simultaneas_de_la_misma_clase_dejan_una():
    almacen = _almacen_de_reservas(2, _clase(3))

    resultados = _en_paralelo(lambda: _reservar(almacen, 3),
                              lambda: _reservar(almacen, 3))

    assert len(_exitos(resultados)) == 1, resultados
    fallos = _fallos(resultados)
    assert [f.status_code for f in fallos] == [400]
    assert "ya tiene una reserva activa" in fallos[0].detail

    assert len(almacen.filas("reservas")) == 1          # UNA reserva, no dos
    assert almacen.filas("clases")[0]["asistentes_confirmados"] == 1   # un asiento
    assert almacen.filas("suscripciones")[0]["creditos_disponibles"] == 1  # un crédito


def test_a_meta_con_indice_apagado_entran_dos_reservas(monkeypatch):
    """Guarda de sensibilidad del ÍNDICE (secuencial, sin depender del timing).

    El pre-check de duplicados no puede ser la garantía: bajo concurrencia los dos
    requests pueden leer "no hay nada" (ver el meta-test del lock, abajo). Acá se
    apaga el índice y se ve que el segundo INSERT **entra**: sin él, no hay nada
    que impida la segunda reserva viva.
    """
    almacen = _Almacen(sin_indice=True, clases=[_clase(3)], usuarios=[_alumno()],
                       suscripciones=[_membresia(2)],
                       reservas=[{"id": 1, "clase_id": 3, "alumno_id": 42,
                                  "tenant_id": 1, "estado": "confirmada"}])
    sesion = _Sesion(almacen)
    sesion.add(Reserva(tenant_id=1, clase_id=3, alumno_id=42, estado="confirmada"))

    sesion.commit()                     # con el índice prendido esto sería IntegrityError

    assert len(almacen.filas("reservas")) == 2


# ══════════════════════════════════════════════════════════════════════════════
#  B. POST /reservas: el crédito (dos clases, un solo crédito)
# ══════════════════════════════════════════════════════════════════════════════
def test_b_un_credito_no_paga_dos_clases_simultaneas():
    almacen = _almacen_de_reservas(1, _clase(3), _clase(4))

    resultados = _en_paralelo(lambda: _reservar(almacen, 3),
                              lambda: _reservar(almacen, 4))

    assert len(_exitos(resultados)) == 1, resultados
    fallos = _fallos(resultados)
    assert [f.status_code for f in fallos] == [400]
    assert "No te quedan clases disponibles" in fallos[0].detail

    assert len(almacen.filas("reservas")) == 1          # una clase, no dos
    assert almacen.filas("suscripciones")[0]["creditos_disponibles"] == 0
    # El asiento de la clase que se quedó sin crédito se devuelve (rollback).
    asientos = sorted(c["asistentes_confirmados"] for c in almacen.filas("clases"))
    assert asientos == [0, 1]


def test_b_meta_sin_lock_el_test_detecta_el_doble_gasto(monkeypatch):
    """Guarda de sensibilidad: sin `FOR UPDATE`, un crédito paga DOS clases."""
    monkeypatch.setattr(_Sesion, "sin_lock", True)
    almacen = _almacen_de_reservas(1, _clase(3), _clase(4))

    resultados = _en_paralelo(lambda: _reservar(almacen, 3),
                              lambda: _reservar(almacen, 4))

    assert len(_exitos(resultados)) == 2, "el doble ya no reproduce la carrera"
    assert len(almacen.filas("reservas")) == 2
    assert almacen.filas("suscripciones")[0]["creditos_disponibles"] == 0


# ══════════════════════════════════════════════════════════════════════════════
#  C. POST /suscripciones: el alta manual repetida (doble ingreso en caja)
# ══════════════════════════════════════════════════════════════════════════════
PLAN = {"id": 3, "tenant_id": 1, "nombre": "Mensual", "duracion_dias": 30,
        "precio_clp": 30000, "activo": True}


def test_c_dos_altas_simultaneas_iguales_crean_una_sola():
    almacen = _Almacen(usuarios=[_alumno()], planes=[PLAN],
                       suscripciones=[], transacciones_financieras=[])

    resultados = _en_paralelo(lambda: _alta_de_plan(almacen),
                              lambda: _alta_de_plan(almacen))

    assert len(_exitos(resultados)) == 1, resultados
    fallos = _fallos(resultados)
    assert [f.status_code for f in fallos] == [409]
    assert "Ya existe una suscripción de este plan" in fallos[0].detail

    assert len(almacen.filas("suscripciones")) == 1        # una membresía
    # El ingreso en caja es el que duele: dos altas = el box facturaba doble.
    assert len(almacen.filas("transacciones_financieras")) == 1


def test_c_meta_sin_lock_el_test_detecta_la_doble_suscripcion(monkeypatch):
    """Guarda de sensibilidad: sin el lock del alumno, entran las dos altas."""
    monkeypatch.setattr(_Sesion, "sin_lock", True)
    almacen = _Almacen(usuarios=[_alumno()], planes=[PLAN],
                       suscripciones=[], transacciones_financieras=[])

    resultados = _en_paralelo(lambda: _alta_de_plan(almacen),
                              lambda: _alta_de_plan(almacen))

    assert len(_exitos(resultados)) == 2, "el doble ya no reproduce la carrera"
    assert len(almacen.filas("suscripciones")) == 2
    assert len(almacen.filas("transacciones_financieras")) == 2


# ══════════════════════════════════════════════════════════════════════════════
#  D. DELETE /pedidos/{id}: el stock devuelto dos veces
# ══════════════════════════════════════════════════════════════════════════════
def test_d_dos_borrados_simultaneos_devuelven_el_stock_una_sola_vez():
    almacen = _Almacen(pedidos=[_pedido()], productos=[_producto(stock=10)])

    resultados = _en_paralelo(lambda: _borrar_pedido(almacen),
                              lambda: _borrar_pedido(almacen))

    assert len(_exitos(resultados)) == 1, resultados
    fallos = _fallos(resultados)
    assert [f.status_code for f in fallos] == [404]

    assert almacen.filas("pedidos") == []
    assert almacen.filas("productos")[0]["stock"] == 13     # 10 + 3, UNA vez


def test_d_meta_sin_lock_el_test_detecta_el_doble_borrado(monkeypatch):
    """Guarda de sensibilidad: sin `FOR UPDATE`, los dos borrados "funcionan"."""
    monkeypatch.setattr(_Sesion, "sin_lock", True)
    almacen = _Almacen(pedidos=[_pedido()], productos=[_producto(stock=10)])

    resultados = _en_paralelo(lambda: _borrar_pedido(almacen),
                              lambda: _borrar_pedido(almacen))

    assert len(_exitos(resultados)) == 2, "el doble ya no reproduce la carrera"




# ══════════════════════════════════════════════════════════════════════════════
#  E. PUT /pedidos/{id}: el estado ya no se escribe a mano
# ══════════════════════════════════════════════════════════════════════════════
def _fuente(relativa):
    return (_BACKEND / relativa).read_text(encoding="utf-8-sig")


def _bloque(fuente, desde, hasta="\n@router."):
    """Texto desde `desde` hasta el próximo endpoint (mismo helper de los tests)."""
    inicio = fuente.index(desde)
    resto = fuente[inicio:]
    fin = resto.find(hasta, len(desde))
    return resto if fin == -1 else resto[:fin]


def test_e_put_del_pedido_delega_en_las_reglas_del_estado(monkeypatch):
    llamadas = []

    def _falso(**kwargs):
        llamadas.append(kwargs)
        return "pedido-validado"

    monkeypatch.setattr(ped, "actualizar_estado_pedido", _falso)

    resultado = ped.actualizar_pedido(
        pedido_id=7, pedido_data=PedidoUpdate(estado="validado"), db=None,
        current_user={"tenant_id": 1, "usuario_id": 9})

    assert resultado == "pedido-validado"
    assert llamadas == [{"pedido_id": 7, "nuevo_estado": "validado", "db": None,
                         "current_user": {"tenant_id": 1, "usuario_id": 9}}]


def test_e2_un_put_sin_estado_no_toca_el_pedido(monkeypatch):
    monkeypatch.setattr(ped, "actualizar_estado_pedido",
                        lambda **kw: pytest.fail("no debe delegar sin estado"))

    with pytest.raises(HTTPException) as exc:
        ped.actualizar_pedido(pedido_id=7, pedido_data=PedidoUpdate(), db=None,
                              current_user={"tenant_id": 1, "usuario_id": 9})

    assert exc.value.status_code == 400


def test_e3_la_fuente_del_put_ya_no_escribe_el_estado_a_mano():
    bloque = _bloque(_fuente("app/api/v1/pedidos.py"), "def actualizar_pedido")
    assert "for field, value in update_data.items()" not in bloque
    assert "actualizar_estado_pedido(" in bloque


def test_d3_el_delete_bloquea_el_pedido_y_el_producto():
    """`FOR UPDATE` en las filas que se tocan + stock devuelto con `or 0` (nunca `+=`).

    Son TRES bloqueos desde la migración 083: pedido, producto y (si el pedido
    trae talla) la fila de `producto_variantes`. El stock vuelve a UNA sola de
    las dos: la talla si existe, y el producto sólo si no maneja variantes.
    """
    bloque = _bloque(_fuente("app/api/v1/pedidos.py"), "def eliminar_pedido")
    assert bloque.count("with_for_update()") == 3
    assert "producto.stock or 0" in bloque
    assert "producto.stock +=" not in bloque
    assert "variante.stock or 0" in bloque



# ══════════════════════════════════════════════════════════════════════════════
#  F. La red de la BASE: el índice único parcial (migración 057)
# ══════════════════════════════════════════════════════════════════════════════
def _indice_del_modelo():
    for indice in Reserva.__table__.indexes:
        if indice.name == NOMBRE_INDICE_RESERVA_UNICA:
            return indice
    raise AssertionError("el modelo no declara el índice único de reserva viva")


def _migracion(nombre):
    ruta = _BACKEND / "alembic" / "versions" / f"{nombre}.py"
    spec = importlib.util.spec_from_file_location(nombre, ruta)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_f_el_indice_del_modelo_es_unico_parcial_y_por_clase_alumno():
    indice = _indice_del_modelo()
    assert indice.unique is True
    assert [c.name for c in indice.columns] == ["clase_id", "alumno_id"]
    predicado = indice.dialect_options["postgresql"]["where"].text
    assert predicado.startswith("estado NOT IN (")
    for estado in ESTADOS_CANCELADA:
        assert f"'{estado}'" in predicado


def test_f2_el_modelo_y_la_migracion_del_indice_declaran_lo_mismo():
    """Si el modelo y la migración VIGENTE divergen, `create_all` y PROD no coinciden.

    La 057 creó el índice; la 093 lo recrea con `cancelada_por_suspension` y la
    110 (anulación del plan) lo vuelve a recrear con
    `cancelada_por_anulacion`. El contrato con el modelo lo sostiene la última
    (la 057 y la 093 quedan congeladas con los estados de su momento).
    """
    migracion = _migracion("110_suscripcion_anulada")
    indice = _indice_del_modelo()

    assert migracion.TABLA_RESERVAS == Reserva.__tablename__ == "reservas"
    assert migracion.INDICE == indice.name == NOMBRE_INDICE_RESERVA_UNICA
    assert migracion.PREDICADO == indice.dialect_options["postgresql"]["where"].text
    assert migracion.down_revision == "109_usuarios_creado_por"

    # La 057 es histórica: su predicado NO se edita (es el congelado de ese momento).
    original = _migracion("057_reserva_unica_viva")
    assert original.INDICE == NOMBRE_INDICE_RESERVA_UNICA
    assert "cancelada_por_suspension" not in original.PREDICADO
    # La 093 también queda congelada: la anulación es de la 110.
    anterior = _migracion("093_reserva_suspension_viva")
    assert "cancelada_por_anulacion" not in anterior.PREDICADO


def test_f3_la_057_es_la_unica_cabeza_sobre_la_056():
    """Dos `down_revision` sobre la misma revisión = dos heads = deploy roto."""
    hijas = [archivo.stem
             for archivo in (_BACKEND / "alembic" / "versions").glob("*.py")
             if re.search(r"down_revision[^=]*=\s*['\"]056_aviso_promocion['\"]",
                          archivo.read_text(encoding="utf-8-sig", errors="ignore"))]
    assert hijas == ["057_reserva_unica_viva"], hijas


def test_f4_la_app_traduce_la_violacion_del_indice_a_400():
    """Ese `IntegrityError` no puede terminar en 500 en ninguno de los dos caminos."""
    error = IntegrityError("INSERT INTO reservas ...", {},
                           Exception("duplicate key value violates unique constraint "
                                     f'"{NOMBRE_INDICE_RESERVA_UNICA}"'))
    assert es_reserva_duplicada(error) is True
    assert es_reserva_duplicada(
        IntegrityError("INSERT INTO reservas ...", {}, Exception("otra cosa"))) is False

    for ruta in ("reservas", "asistencia"):
        assert "es_reserva_duplicada(error)" in _fuente(f"app/api/v1/{ruta}.py"), ruta


def test_f5_el_indice_deja_volver_a_reservar_despues_de_cancelar():
    almacen = _Almacen(reservas=[_reserva(1, 3, estado="cancelada")])

    primera = _Sesion(almacen)
    primera.add(Reserva(tenant_id=1, clase_id=3, alumno_id=42, estado="confirmada"))
    primera.commit()                       # la cancelada no choca
    assert len(almacen.filas("reservas")) == 2

    segunda = _Sesion(almacen)
    segunda.add(Reserva(tenant_id=1, clase_id=3, alumno_id=42, estado="confirmada"))
    with pytest.raises(IntegrityError) as exc:
        segunda.commit()
    assert es_reserva_duplicada(exc.value) is True



# ══════════════════════════════════════════════════════════════════════════════
#  G. DELETE /reservas/{id}: el aforo de la MISMA clase (dos reservas distintas)
# ══════════════════════════════════════════════════════════════════════════════
# La clase se siembra MAÑANA a las 12:00: con la hora de Chile eso deja siempre
# más de 6h de margen, así que el DELETE devuelve el crédito sin depender de la
# hora a la que se corran los tests.
MANANA = HOY + timedelta(days=1)


def _sin_comentarios(texto):
    """La fuente sin las líneas de comentario (los comentarios CITAN el bug)."""
    return "\n".join(linea for linea in texto.splitlines()
                     if not linea.strip().startswith("#"))


def _cancelar(almacen, reserva_id, alumno_id):
    """Un request de `DELETE /reservas/{id}` (el alumno dueño de la reserva)."""
    return _con_sesion(almacen, lambda sesion: res.eliminar_reserva(
        reserva_id=reserva_id,
        db=sesion,
        current_user={"tenant_id": 1, "usuario_id": alumno_id, "rol": "alumno"},
        background_tasks=None,
    ))


def _dos_reservas_en_la_misma_clase():
    """Dos alumnos con reserva viva en la clase 3 (2 asientos ocupados)."""
    return _Almacen(
        clases=[_clase(3, asistentes=2, fecha=MANANA)],
        usuarios=[_alumno(42), _alumno(43)],
        suscripciones=[_membresia(3, ident=1, usuario_id=42),
                       _membresia(3, ident=2, usuario_id=43)],
        reservas=[_reserva(11, 3), _reserva(12, 3, alumno_id=43)],
    )


def test_g_dos_cancelaciones_simultaneas_liberan_los_dos_asientos():
    almacen = _dos_reservas_en_la_misma_clase()

    resultados = _en_paralelo(lambda: _cancelar(almacen, 11, 42),
                              lambda: _cancelar(almacen, 12, 43))

    assert len(_exitos(resultados)) == 2, resultados
    assert all(r["reembolsado"] is True for r in _exitos(resultados))

    # DOS asientos liberados: 2 -> 0. Con read-modify-write quedaba en 1 (fantasma).
    assert almacen.filas("clases")[0]["asistentes_confirmados"] == 0
    assert {f["estado"] for f in almacen.filas("reservas")} == {ESTADO_CANCELADO}
    # Cada alumno recuperó SU crédito: dos devoluciones sobre dos membresías.
    assert [f["creditos_disponibles"] for f in almacen.filas("suscripciones")] == [4, 4]


def test_g_meta_sin_atomico_una_cancelacion_pisa_a_la_otra(monkeypatch):
    """Guarda de sensibilidad: con el `- 1` en Python (el bug), queda un ocupante."""
    monkeypatch.setattr(_Sesion, "sin_atomico", True)
    almacen = _dos_reservas_en_la_misma_clase()

    resultados = _en_paralelo(lambda: _cancelar(almacen, 11, 42),
                              lambda: _cancelar(almacen, 12, 43))

    assert len(_exitos(resultados)) == 2, "el doble ya no reproduce la carrera"
    assert almacen.filas("clases")[0]["asistentes_confirmados"] == 1


# ══════════════════════════════════════════════════════════════════════════════
#  H. DELETE /reservas/{id}: la devolución de crédito sobre la MISMA membresía
# ══════════════════════════════════════════════════════════════════════════════
def _dos_reservas_del_mismo_alumno():
    """El alumno 42 con UNA membresía y dos reservas vivas en clases distintas."""
    return _Almacen(
        clases=[_clase(3, asistentes=1, fecha=MANANA),
                _clase(4, asistentes=1, fecha=MANANA)],
        usuarios=[_alumno()],
        suscripciones=[_membresia(5)],
        reservas=[_reserva(11, 3), _reserva(12, 4)],
    )


def test_h_dos_devoluciones_simultaneas_suman_dos_creditos():
    almacen = _dos_reservas_del_mismo_alumno()

    resultados = _en_paralelo(lambda: _cancelar(almacen, 11, 42),
                              lambda: _cancelar(almacen, 12, 42))

    assert len(_exitos(resultados)) == 2, resultados
    assert all(r["reembolsado"] is True for r in _exitos(resultados))

    # 5 + 1 + 1: las DOS devoluciones. Con read-modify-write quedaba en 6.
    assert almacen.filas("suscripciones")[0]["creditos_disponibles"] == 7
    assert [f["asistentes_confirmados"] for f in almacen.filas("clases")] == [0, 0]


def test_h_meta_sin_atomico_una_devolucion_se_pierde(monkeypatch):
    """Guarda de sensibilidad: con el `+= 1` en Python (el bug), vuelve un crédito."""
    monkeypatch.setattr(_Sesion, "sin_atomico", True)
    almacen = _dos_reservas_del_mismo_alumno()

    resultados = _en_paralelo(lambda: _cancelar(almacen, 11, 42),
                              lambda: _cancelar(almacen, 12, 42))

    assert len(_exitos(resultados)) == 2, "el doble ya no reproduce la carrera"
    assert almacen.filas("suscripciones")[0]["creditos_disponibles"] == 6


def test_g3_el_delete_no_vuelve_al_ajuste_en_memoria():
    """La fuente de la cancelación: el `± 1` lo hace la BASE, nunca el objeto de Python.

    Desde el arreglo del PUT (`estado='cancelled'` por el body), la cancelación vive en
    `_cancelar_reserva` y la comparten DELETE y PUT: es ahí donde se mira.
    """
    bloque = _sin_comentarios(
        _bloque(_fuente("app/api/v1/reservas.py"), "def _cancelar_reserva"))

    assert "asistentes_confirmados -= 1" not in bloque
    assert "creditos_disponibles += 1" not in bloque
    assert "asistentes_confirmados=Clase.asistentes_confirmados - 1" in bloque
    # El reembolso se delega al servicio único (migración 059/auditoría).
    assert "reembolsar_credito_reserva(" in bloque


# ══════════════════════════════════════════════════════════════════════════════
#  I. DELETE /reservas/{id}: a QUÉ membresía vuelve el crédito (migración 059)
# ══════════════════════════════════════════════════════════════════════════════
# El alumno 42 con DOS planes: el 1 pagó la reserva y el 2 tiene MÁS créditos y
# vence MÁS TARDE, así que el `ORDER BY creditos_disponibles DESC,
# fecha_expiracion DESC` de antes elegía SIEMPRE el 2. El saldo total del alumno
# quedaba igual; el cuadre por plan, no.
VENCE = datetime.now(timezone.utc) + timedelta(days=10)
VENCE_TARDE = datetime.now(timezone.utc) + timedelta(days=30)
VENCIDA = datetime.now(timezone.utc) - timedelta(days=10)


def _dos_planes(creditos_pagador=2, creditos_otro=5, suscripcion_id=1,
                tokens_gastados=1, vencida=False):
    """Alumno 42, dos membresías y UNA reserva viva en la clase 3."""
    pagador = dict(_membresia(creditos_pagador, ident=1),
                   fecha_expiracion=VENCIDA if vencida else VENCE)
    return _Almacen(
        clases=[_clase(3, asistentes=1, fecha=MANANA)],
        usuarios=[_alumno()],
        suscripciones=[pagador,
                       dict(_membresia(creditos_otro, ident=2),
                            fecha_expiracion=VENCE_TARDE)],
        reservas=[_reserva(11, 3, suscripcion_id=suscripcion_id,
                           tokens_gastados=tokens_gastados)],
    )


def _creditos(almacen):
    """El saldo de cada membresía, en orden de id (el cuadre POR PLAN)."""
    return [f["creditos_disponibles"] for f in almacen.filas("suscripciones")]


def _auditorias(monkeypatch):
    """Captura lo que el endpoint registra en `auditoria` (sin tocar la base)."""
    llamadas = []
    monkeypatch.setattr(res, "registrar_auditoria",
                        lambda *args, **kwargs: llamadas.append(kwargs))
    return llamadas


def test_i1_el_credito_vuelve_a_la_membresia_que_lo_pago(monkeypatch):
    """Manda `reserva.suscripcion_id`, no el `ORDER BY` del fallback."""
    auditorias = _auditorias(monkeypatch)
    almacen = _dos_planes()             # el plan 2 tiene más créditos y vence después

    resultado = _cancelar(almacen, 11, 42)

    assert resultado["reembolsado"] is True
    # 2 + 1 al que pagó; el 2 queda intacto. Con el ORDER BY viejo: [2, 6].
    assert _creditos(almacen) == [3, 5]
    assert auditorias == []             # sin redirección no hay nada que auditar


def test_i2_sin_registro_cae_al_order_by_y_audita_la_redireccion(monkeypatch):
    """Reserva anterior a la 059 (`suscripcion_id` NULL): fallback + auditoría."""
    auditorias = _auditorias(monkeypatch)
    almacen = _Almacen(
        clases=[_clase(3, asistentes=1, fecha=MANANA)],
        usuarios=[_alumno()],
        # Empate EXACTO (mismos créditos, mismo vencimiento): decide `id DESC`,
        # que es el desempate que se agregó para que la elección no dependa del
        # plan de la base.
        suscripciones=[_membresia(4, ident=1), _membresia(4, ident=2)],
        reservas=[_reserva(11, 3, suscripcion_id=None)],
    )

    resultado = _cancelar(almacen, 11, 42)

    assert resultado["reembolsado"] is True
    assert _creditos(almacen) == [4, 5]
    assert len(auditorias) == 1, auditorias
    assert auditorias[0]["entidad"] == "reserva"
    assert auditorias[0]["entidad_id"] == 11
    detalle = auditorias[0]["detalle"]
    assert detalle["tipo"] == "reembolso_redirigido"
    assert detalle["motivo"] == "sin_registro"
    assert detalle["membresia_original_id"] is None
    assert detalle["membresia_destino_id"] == 2
    assert detalle["reserva_id"] == 11


def test_i3_si_la_que_pago_ya_no_da_acceso_redirige_y_audita(monkeypatch):
    """La membresía que pagó venció: el crédito vuelve a la que SÍ da acceso hoy."""
    auditorias = _auditorias(monkeypatch)
    almacen = _dos_planes(creditos_pagador=1, vencida=True)

    resultado = _cancelar(almacen, 11, 42)

    assert resultado["reembolsado"] is True
    assert _creditos(almacen) == [1, 6]        # la vencida no se toca
    detalle = auditorias[0]["detalle"]
    assert detalle["motivo"] == "membresia_original_sin_acceso"
    assert detalle["membresia_original_id"] == 1
    assert detalle["membresia_destino_id"] == 2
    assert detalle["reserva_id"] == 11


def test_i4_una_reserva_sin_credito_gastado_no_devuelve_nada(monkeypatch):
    """Bug B: la presencia sin cargo (`tokens_gastados = 0`) no regala un crédito."""
    auditorias = _auditorias(monkeypatch)
    almacen = _dos_planes(tokens_gastados=0)

    resultado = _cancelar(almacen, 11, 42)

    assert resultado["reembolsado"] is False
    assert _creditos(almacen) == [2, 5]
    assert "no gastó crédito" in resultado["mensaje"]
    assert auditorias == []        # no hubo reembolso: no hay redirección que auditar


def test_i5_la_fuente_del_delete_resuelve_por_la_columna_y_audita():
    """Guarda de la fuente: si alguien borra el dato, los tests de arriba mienten.

    `_cancelar_reserva` es la que resuelve el reembolso (la llaman DELETE y PUT).
    """
    fuente = _fuente("app/api/v1/reservas.py")
    bloque = _sin_comentarios(_bloque(fuente, "def _cancelar_reserva"))

    assert "reembolsar_credito_reserva(" in bloque
    # La resolución por `reserva.suscripcion_id` vive en el servicio único.
    servicio = _sin_comentarios(
        _bloque(_fuente("app/services/reservas_service.py"),
                "def reembolsar_credito_reserva"))
    assert "reserva.suscripcion_id" in servicio
    assert "reserva.suscripcion_id is not None" in servicio
    # El docstring NOMBRA el lock para explicarlo; el conteo es del CÓDIGO: sólo la
    # búsqueda por el DATO bloquea (el fallback por `ORDER BY` no toma lock).
    codigo = "".join(servicio.split('"""')[2:])
    assert codigo.count("with_for_update()") == 1   # la búsqueda por el DATO
    assert "Suscripcion.id.desc()" in servicio        # desempate determinista
    assert "tokens_gastados or 0) > 0" in servicio    # el bug B
    assert "reembolso_redirigido" in bloque           # se audita la redirección
    assert "registrar_auditoria(" in bloque

    # …y el DELETE no la copia: la llama.
    assert "_cancelar_reserva(" in _sin_comentarios(
        _bloque(fuente, "def eliminar_reserva"))


def test_i6_el_post_registra_la_membresia_que_cobra():
    bloque = _sin_comentarios(
        _bloque(_fuente("app/api/v1/reservas.py"), "def crear_reserva"))

    assert "suscripcion_id=membresia.id" in bloque
    assert "Suscripcion.id.desc()" in bloque


def test_i7_el_modelo_y_la_059_declaran_la_misma_columna_fk_e_indice():
    """Si el modelo y la migración divergen, `create_all` y PROD no coinciden."""
    migracion = _migracion("059_reserva_suscripcion_id")
    columna = Reserva.__table__.c.suscripcion_id

    assert columna.nullable is True
    (foranea,) = columna.foreign_keys          # una sola, a `suscripciones`
    assert foranea.column.table.name == "suscripciones"
    assert foranea.ondelete == "SET NULL"      # borrar el plan no borra la reserva
    assert migracion.TABLA == Reserva.__tablename__ == "reservas"
    assert migracion.COLUMNA == columna.name == "suscripcion_id"
    assert migracion.INDICE in {i.name for i in Reserva.__table__.indexes}
    assert migracion.down_revision == "058_tarjeta_referidos"

    from shared.estados import ESTADOS_SUSCRIPCION_NUNCA_VIGENTES
    # La 059 es histórica: su lista congelada es la de ese momento (después la
    # 110 sumó `anulada` a la lista compartida, sin tocar este backfill).
    assert migracion.ESTADOS_NUNCA_VIGENTES == ("pendiente", "rechazado")
    assert set(migracion.ESTADOS_NUNCA_VIGENTES) <= set(
        ESTADOS_SUSCRIPCION_NUNCA_VIGENTES)


def test_i8_el_backfill_solo_escribe_la_reserva_con_un_unico_candidato():
    """Adivinar sería escribir un dato FALSO en el registro que decide un reembolso."""
    sql = _migracion("059_reserva_suscripcion_id").sql_backfill()

    assert "GROUP BY r.id" in sql
    assert "count(*) AS total" in sql
    assert "min(s.id) AS suscripcion_id" in sql
    assert "k.total = 1" in sql                 # dos candidatos => queda NULL
    assert "AND r.suscripcion_id IS NULL" in sql



# ══════════════════════════════════════════════════════════════════════════════
#  J. PUT /reservas/{id}: `estado='cancelled'` por el body NO evade la cancelación
# ══════════════════════════════════════════════════════════════════════════════
# El PUT hacía `setattr(reserva, "estado", "cancelled")` con el string del body. La
# reserva quedaba cancelada —el aforo seguía ocupado y el crédito gastado— y el
# reembolso del DELETE (aforo atómico, ventana de 6h, membresía que pagó, auditoría,
# churn) nunca corría. Como el alumno ya no puede usar este PUT (P0-2), el que lo
# alcanza es el staff: el box cancelaba "por el panel" y el alumno perdía la clase.
def _clase_en_horas(horas, ident=3, asistentes=1):
    """Una clase que empieza dentro de `horas` (hora de Chile), para la ventana de 6h."""
    inicio = ahora_santiago() + timedelta(hours=horas)
    return _clase(ident, asistentes=asistentes, fecha=inicio.date(),
                  hora_inicio=hora_del_dia(inicio.hour, inicio.minute))


def _cancelar_por_put(almacen, reserva_id=11, extra=None, rol="admin", usuario_id=9):
    """Un request de `PUT /reservas/{id}` (staff del box 1) con el body de `extra`."""
    datos = {"estado": "cancelled"}
    datos.update(extra or {})
    return _con_sesion(almacen, lambda sesion: res.actualizar_reserva(
        reserva_id=reserva_id,
        reserva_data=ReservaUpdate(**datos),
        db=sesion,
        current_user={"tenant_id": 1, "usuario_id": usuario_id, "rol": rol},
        background_tasks=None,
    ))


def test_j1_el_put_que_cancela_devuelve_el_credito_y_libera_el_aforo(monkeypatch):
    """El bug C: cancelar por PUT dejaba el asiento ocupado y el crédito gastado."""
    auditorias = _auditorias(monkeypatch)
    almacen = _dos_planes()             # el plan 1 pagó la reserva 11 (clase 3, 1 asiento)

    resultado = _cancelar_por_put(almacen, 11)

    assert resultado.estado == ESTADO_CANCELADO
    assert almacen.filas("reservas")[0]["estado"] == ESTADO_CANCELADO
    assert almacen.filas("clases")[0]["asistentes_confirmados"] == 0     # el aforo baja
    assert _creditos(almacen) == [3, 5]                                  # el +1 va al que pagó
    assert auditorias == []             # sin redirección no hay nada que auditar


def test_j2_el_put_repetido_no_devuelve_el_credito_dos_veces(monkeypatch):
    """Idempotencia: antes el segundo PUT volvía a "cancelar" y no protestaba."""
    _auditorias(monkeypatch)
    almacen = _dos_planes()

    _cancelar_por_put(almacen, 11)
    with pytest.raises(HTTPException) as error:
        _cancelar_por_put(almacen, 11)

    assert error.value.status_code == 409          # el mismo 409 del DELETE
    assert _creditos(almacen) == [3, 5]            # UN crédito, no dos
    assert almacen.filas("clases")[0]["asistentes_confirmados"] == 0


def test_j3_el_put_dentro_de_las_6h_cancela_pero_no_devuelve(monkeypatch):
    """La ventana de 6h también vale por el PUT (si no, era la puerta de atrás)."""
    _auditorias(monkeypatch)
    almacen = _Almacen(
        clases=[_clase_en_horas(2)],
        usuarios=[_alumno()],
        suscripciones=[_membresia(2, ident=1)],
        reservas=[_reserva(11, 3, suscripcion_id=1)],
    )

    _cancelar_por_put(almacen, 11)

    assert almacen.filas("reservas")[0]["estado"] == ESTADO_CANCELADO
    assert almacen.filas("clases")[0]["asistentes_confirmados"] == 0
    assert _creditos(almacen) == [2]               # el crédito NO vuelve


def test_j4_el_put_acepta_la_variante_vieja_y_guarda_la_forma_de_la_app(monkeypatch):
    """`'cancelada'` (enum viejo) también cancela; se guarda `'cancelled'`."""
    _auditorias(monkeypatch)
    almacen = _dos_planes()

    _cancelar_por_put(almacen, 11, extra={"estado": "cancelada"})

    assert almacen.filas("reservas")[0]["estado"] == ESTADO_CANCELADO
    assert _creditos(almacen) == [3, 5]


def test_j5_el_put_audita_la_redireccion_del_fallback(monkeypatch):
    """El fallback auditado del DELETE también corre cuando se cancela por el PUT."""
    auditorias = _auditorias(monkeypatch)
    almacen = _Almacen(
        clases=[_clase(3, asistentes=1, fecha=MANANA)],
        usuarios=[_alumno()],
        # Empate EXACTO: decide el desempate `id DESC` (el plan 2).
        suscripciones=[_membresia(4, ident=1), _membresia(4, ident=2)],
        reservas=[_reserva(11, 3, suscripcion_id=None)],
    )

    _cancelar_por_put(almacen, 11)

    assert _creditos(almacen) == [4, 5]
    assert len(auditorias) == 1, auditorias
    detalle = auditorias[0]["detalle"]
    assert detalle["tipo"] == "reembolso_redirigido"
    assert detalle["motivo"] == "sin_registro"     # la reserva no tenía `suscripcion_id`
    assert detalle["membresia_destino_id"] == 2
    assert detalle["reserva_id"] == 11


def test_j6_el_alumno_sigue_sin_poder_cancelar_por_el_put():
    """No se abrió una puerta nueva: el PUT sigue siendo del staff (P0-2)."""
    almacen = _dos_planes()

    with pytest.raises(HTTPException) as error:
        _cancelar_por_put(almacen, 11, rol="alumno", usuario_id=42)

    assert error.value.status_code == 403
    assert almacen.filas("reservas")[0]["estado"] == "confirmada"
    assert _creditos(almacen) == [2, 5]
    assert almacen.filas("clases")[0]["asistentes_confirmados"] == 1


def test_j7_meta_sin_delegacion_el_put_evade_la_cancelacion(monkeypatch):
    """Guarda de sensibilidad: con el PUT viejo (`setattr` pelado) el bug aparece.

    Es el bug C tal cual: la reserva queda cancelada, el crédito NO vuelve, el aforo NO
    baja, la auditoría no se registra y un segundo PUT no da 409. Si este meta-test deja
    de fallar así, los tests de arriba ya no están probando la delegación.
    """
    auditorias = _auditorias(monkeypatch)

    def _put_viejo(reserva, *, tenant_id, current_user, db, background_tasks=None):
        """Lo que hacía el PUT: escribir el estado del body y commitear, nada más."""
        reserva.estado = ESTADO_CANCELADO
        db.commit()
        return {}

    monkeypatch.setattr(res, "_cancelar_reserva", _put_viejo)
    almacen = _dos_planes()

    _cancelar_por_put(almacen, 11)

    assert almacen.filas("reservas")[0]["estado"] == ESTADO_CANCELADO
    assert _creditos(almacen) == [2, 5]                                  # el crédito, perdido
    assert almacen.filas("clases")[0]["asistentes_confirmados"] == 1     # el asiento, ocupado
    assert auditorias == []
    _cancelar_por_put(almacen, 11)          # y no hay idempotencia: no explota


def test_j8_la_fuente_del_put_delega_y_no_reimplementa_la_cancelacion():
    """Guarda de la fuente: el PUT decide con la lista compartida y llama a la función."""
    fuente = _fuente("app/api/v1/reservas.py")
    put = _sin_comentarios(_bloque(fuente, "def actualizar_reserva",
                                   hasta="\ndef _cancelar_reserva"))

    assert "es_cancelada(" in put                    # la MISMA lista que el DELETE
    assert "_cancelar_reserva(" in put               # y la MISMA función
    assert "background_tasks=background_tasks" in put   # el churn de la devolución
    # No reimplementa la cancelación a mano (ni deja que el body la escriba):
    assert "asistentes_confirmados" not in put
    assert "creditos_disponibles" not in put
    assert "registrar_auditoria(" not in put
    assert "with_for_update()" not in put

