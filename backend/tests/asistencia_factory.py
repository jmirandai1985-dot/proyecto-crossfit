"""Fábrica de datos PROPIOS para los tests de integración de Asistencia.

Por qué existe
--------------
Los tests dependían de filas reales de la rama TEST (un horario fijo, un coach, tres
alumnos, una reserva). Eso producía dos problemas:
  · `uq_clases_horario_base_fecha` al reutilizar un horario real que ya tenía clase hoy;
  · tests que se SALTABAN en silencio cuando la rama no traía esos datos.

Esta fábrica crea SIEMPRE sus propias filas en el tenant indicado (por defecto el 1)
con nombres/correos únicos y las borra al final por los IDs que creó (nunca por tenant
completo). El orden de borrado respeta las FKs:
  auditoría de las reservas -> reservas -> clases -> horarios -> disciplinas -> usuarios
  -> tenants propios (si se creó uno).
"""
import uuid
from datetime import time
from types import SimpleNamespace

from sqlalchemy import text

from app.db.database import engine


def _in(ids):
    """`IN (a, b, ...)` con placeholders + parámetros para `text()`."""
    marcas = ", ".join(f":i{n}" for n in range(len(ids)))
    return f"({marcas})", {f"i{n}": valor for n, valor in enumerate(ids)}


class EscenarioAsistencia:
    """Crea y limpia datos de asistencia del tenant indicado."""

    def __init__(self, tenant_id=1):
        self.tenant_id = tenant_id
        self._sufijo = uuid.uuid4().hex[:10]
        self._contador = 0
        self.usuario_ids = []
        self.disciplina_ids = []
        self.horario_ids = []
        self.clase_ids = []
        self.reserva_ids = []
        self.suscripcion_ids = []
        self.plan_ids = []
        self.tenant_ids = []

    # ── Datos ──────────────────────────────────────────────────────────────
    def usuario(self, rol, nombre=None):
        self._contador += 1
        correo = f"asistencia.{rol}.{self._sufijo}.{self._contador}@test.local"
        nombre = nombre or f"Test {rol} {self._contador}"
        with engine.begin() as c:
            fila = c.execute(text(
                "INSERT INTO usuarios (tenant_id, nombre, correo, password_hash, "
                "rol, activo, estado, es_prueba) "
                "VALUES (:t, :n, :c, 'x', :r, true, 'activo', false) RETURNING id"
            ), {"t": self.tenant_id, "n": nombre, "c": correo, "r": rol}).first()
        self.usuario_ids.append(fila.id)
        return SimpleNamespace(
            id=fila.id, tenant_id=self.tenant_id, correo=correo, rol=rol,
            nombre=nombre,
        )

    def usuario_en(self, tenant_id, rol, nombre=None):
        """Usuario en OTRO tenant (para probar fronteras de box)."""
        anterior = self.tenant_id
        self.tenant_id = tenant_id
        try:
            return self.usuario(rol, nombre=nombre)
        finally:
            self.tenant_id = anterior

    def tenant_con_admin(self):
        """Tenant NUEVO + admin, para probar aislamiento sin tocar el box 1."""
        sufijo = uuid.uuid4().hex[:8]
        nombre = f"TEST Asistencia {sufijo}"
        subdominio = f"test-asist-{sufijo}"[:63]
        public_id = str(uuid.uuid4())
        with engine.begin() as c:
            tenant = c.execute(text(
                "INSERT INTO tenants (nombre, subdomain, public_id, activo) "
                "VALUES (:n, :s, :p, true) RETURNING id"
            ), {"n": nombre, "s": subdominio, "p": public_id}).first()
        self.tenant_ids.append(tenant.id)
        anterior = self.tenant_id
        self.tenant_id = tenant.id
        try:
            admin = self.usuario("administrador")
        finally:
            self.tenant_id = anterior
        return tenant.id, admin

    def disciplina(self, requiere_coach=True, es_open_box=False):
        nombre = f"TEST Asistencia {self._sufijo} {len(self.disciplina_ids) + 1}"
        with engine.begin() as c:
            fila = c.execute(text(
                "INSERT INTO disciplinas (tenant_id, nombre, es_open_box, "
                "requiere_coach, activo) "
                "VALUES (:t, :n, :ob, :rc, true) RETURNING id"
            ), {"t": self.tenant_id, "n": nombre, "ob": es_open_box,
                "rc": requiere_coach}).first()
        self.disciplina_ids.append(fila.id)
        return SimpleNamespace(id=fila.id, nombre=nombre)

    def horario(self, disciplina_id, fecha, hora_inicio, hora_fin, cupo_maximo=20):
        """Horario PROPIO con el día de semana de `fecha` (0=lunes)."""
        with engine.begin() as c:
            fila = c.execute(text(
                "INSERT INTO horarios (tenant_id, disciplina_id, dia_semana, "
                "hora_inicio, hora_fin, cupo_maximo, activo) "
                "VALUES (:t, :d, :dia, :hi, :hf, :cupo, true) RETURNING id"
            ), {"t": self.tenant_id, "d": disciplina_id, "dia": fecha.weekday(),
                "hi": hora_inicio, "hf": hora_fin, "cupo": cupo_maximo}).first()
        self.horario_ids.append(fila.id)
        return SimpleNamespace(
            id=fila.id, disciplina_id=disciplina_id, cupo_maximo=cupo_maximo,
            dia_semana=fecha.weekday(),
        )

    def clase(self, horario, fecha, hora_inicio=None, hora_fin=None,
              coach_id=None, cupo_maximo=20):
        hora_inicio = hora_inicio or time(10, 0)
        hora_fin = hora_fin or time(11, 0)
        with engine.begin() as c:
            fila = c.execute(text(
                "INSERT INTO clases (tenant_id, horario_base_id, disciplina_id, "
                "coach_id, fecha, hora_inicio, hora_fin, cupo_maximo, cupo_original, "
                "asistentes_confirmados, cancelada) "
                "VALUES (:t, :h, :d, :co, :f, :hi, :hf, :cupo, :cupo, 0, false) "
                "RETURNING id"
            ), {"t": self.tenant_id, "h": horario.id, "d": horario.disciplina_id,
                "co": coach_id, "f": fecha, "hi": hora_inicio, "hf": hora_fin,
                "cupo": cupo_maximo}).first()
        self.clase_ids.append(fila.id)
        return SimpleNamespace(
            id=fila.id, disciplina_id=horario.disciplina_id,
            hora_inicio=hora_inicio, hora_fin=hora_fin, fecha=fecha,
        )

    def reserva(self, clase_id, alumno_id, asistio=False, tokens_gastados=0,
                estado="confirmada", via=None, marcada_por=None,
                marcada_at=False):
        sql_marcada = "now()" if marcada_at else "NULL"
        with engine.begin() as c:
            fila = c.execute(text(
                "INSERT INTO reservas (tenant_id, clase_id, alumno_id, estado, "
                "asistio, tokens_gastados, asistencia_via, asistencia_marcada_por, "
                "asistencia_marcada_at) "
                "VALUES (:t, :c, :a, :e, :asis, :tok, :via, :por, "
                + sql_marcada + ") RETURNING id"
            ), {"t": self.tenant_id, "c": clase_id, "a": alumno_id, "e": estado,
                "asis": asistio, "tok": tokens_gastados, "via": via,
                "por": marcada_por}).first()
        self.reserva_ids.append(fila.id)
        return SimpleNamespace(
            id=fila.id, clase_id=clase_id, alumno_id=alumno_id,
            asistio=asistio, tokens_gastados=tokens_gastados,
        )



    def plan(self, *, creditos=5, es_ilimitado=False, precio_clp=30000):
        nombre = f"TEST Plan {self._sufijo} {len(self.plan_ids) + 1}"
        with engine.begin() as c:
            fila = c.execute(text(
                "INSERT INTO planes (tenant_id, nombre, creditos, es_ilimitado, "
                "es_estudiante, requiere_certificado_estudiante, precio_clp, "
                "duracion_dias, activo, es_comercial, primera_clase_tomada) "
                "VALUES (:t, :n, :cr, :il, false, false, :precio, 30, true, true, false) "
                "RETURNING id"
            ), {"t": self.tenant_id, "n": nombre, "cr": creditos,
                "il": es_ilimitado, "precio": precio_clp}).first()
        self.plan_ids.append(fila.id)
        return SimpleNamespace(id=fila.id, nombre=nombre, creditos=creditos,
                               es_ilimitado=es_ilimitado)

    def suscripcion(self, usuario_id, plan_id, creditos_disponibles,
                    estado="activo"):
        with engine.begin() as c:
            fila = c.execute(text(
                "INSERT INTO suscripciones (tenant_id, usuario_id, plan_id, estado, "
                "creditos_totales, creditos_disponibles, fecha_inicio, "
                "fecha_expiracion) "
                "VALUES (:t, :u, :p, :e, :tot, :disp, now(), "
                "now() + interval '30 days') RETURNING id"
            ), {"t": self.tenant_id, "u": usuario_id, "p": plan_id, "e": estado,
                "tot": creditos_disponibles,
                "disp": creditos_disponibles}).first()
        self.suscripcion_ids.append(fila.id)
        return SimpleNamespace(id=fila.id, usuario_id=usuario_id, plan_id=plan_id)

    # ── Limpieza ───────────────────────────────────────────────────────────
    def limpiar(self):
        """Borra SOLO lo creado por esta instancia, en orden de FK."""
        with engine.begin() as c:
            for clase_id in self.clase_ids:
                ids = [r[0] for r in c.execute(text(
                    "SELECT id FROM reservas WHERE clase_id = :c"), {"c": clase_id})]
                if ids:
                    marcas, params = _in(ids)
                    c.execute(text(
                        "DELETE FROM auditoria WHERE entidad IN ('reserva', 'asistencia') "
                        "AND entidad_id IN " + marcas), params)
                c.execute(text("DELETE FROM reservas WHERE clase_id = :c"),
                          {"c": clase_id})
            if self.clase_ids:
                marcas, params = _in(self.clase_ids)
                c.execute(text("DELETE FROM clases WHERE id IN " + marcas), params)
            if self.horario_ids:
                marcas, params = _in(self.horario_ids)
                c.execute(text("DELETE FROM horarios WHERE id IN " + marcas), params)
            if self.disciplina_ids:
                marcas, params = _in(self.disciplina_ids)
                c.execute(text("DELETE FROM disciplinas WHERE id IN " + marcas), params)
            if self.suscripcion_ids:
                marcas, params = _in(self.suscripcion_ids)
                c.execute(text("DELETE FROM suscripciones WHERE id IN " + marcas), params)
            if self.plan_ids:
                marcas, params = _in(self.plan_ids)
                c.execute(text("DELETE FROM planes WHERE id IN " + marcas), params)
            if self.usuario_ids:
                marcas, params = _in(self.usuario_ids)
                c.execute(text("DELETE FROM usuarios WHERE id IN " + marcas), params)
            if self.tenant_ids:
                marcas, params = _in(self.tenant_ids)
                c.execute(text("DELETE FROM tenants WHERE id IN " + marcas), params)
        # Evita doble borrado si `limpiar()` se llama dos veces.
        for lista in (self.usuario_ids, self.disciplina_ids, self.horario_ids,
                      self.clase_ids, self.reserva_ids, self.suscripcion_ids,
                      self.plan_ids, self.tenant_ids):
            lista.clear()

