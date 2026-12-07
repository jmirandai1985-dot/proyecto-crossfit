"""099 - solicitudes_planes: revisión del certificado de estudiante

POR QUÉ EXISTE
El certificado de estudiante se subía (`certificado_estudiante_url`) pero nadie
registraba si el admin lo había mirado: una solicitud quedaba `approved` sin que el
certificado se hubiera revisado, y el cobro automático de un plan de estudiante se
podía crear con un certificado falso o vencido.

Cuatro columnas NUEVAS y nullable (no hay `ALTER` de columnas existentes):

* `certificado_estado`: "pendiente" | "aprobado" | "rechazado". NULL = esta solicitud
  no trae certificado.
* `certificado_subido_en`: cuándo lo subió el alumno. Es el reloj de las 48 h de
  gracia: un `pendiente` de más de 48 h bloquea la compra de planes de estudiante
  (y el admin lo ve "Vencido").
* `certificado_revisado_en` / `certificado_revisado_por`: quién y cuándo lo revisó.

BACKFILL (criterio)
Las filas históricas con `certificado_estudiante_url` no tienen fecha de subida, así
que se usa `created_at` como aproximación (es lo único que hay) y se marca:

  * solicitud `pending`  ⇒ `certificado_estado='pendiente'`
    (el admin todavía no la resolvió: el certificado queda por revisar);
  * solicitud `approved` ⇒ `certificado_estado='aprobado'`,
    `certificado_revisado_en = updated_at`, `certificado_revisado_por = aprobado_por`
    (la aprobación de la solicitud ES la revisión: ese pago ya se activó);
  * cualquier otro estado (`rejected`, `en_cola`, `expirada`, `iniciado`) queda NULL:
    no hay nada que revisar y marcarlo "rechazado" bloquearía compras sin motivo.

`APROBADO` en el backfill NO habilita el cobro automático por sí solo: eso lo decide
`services/certificado_estudiante.puede_cobro_automatico_estudiante` con el ÚLTIMO
certificado del alumno, y `MP_SUSCRIPCION_RECURRENTE_HABILITADA` sigue en false.

Revision ID: 099_certificado_estado
Revises: 098_suscripcion_campos_nuevos
Create Date: 2026-12-07

NOTA: el id de revisión va CORTO (22 caracteres) porque `alembic_version.version_num`
es VARCHAR(32) en estas bases; `099_certificado_estudiante_estado` (33) rebotaba al
final con `StringDataRightTruncation: value too long for type character varying(32)`.
"""
import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "099_certificado_estado"
down_revision: str | None = "098_suscripcion_campos_nuevos"
branch_labels = None
depends_on = None

TABLA = "solicitudes_planes"
# (nombre, tipo, kwargs) en el orden en que `upgrade` las agrega; el downgrade las
# elimina en orden INVERSO. Mismos tipos que `app/models/solicitud_plan.py`:
# `DateTime(timezone=True)` como `created_at` y `Integer` para la FK a usuarios.
COLUMNAS = (
    ("certificado_estado", sa.String(length=20), {"nullable": True}),
    ("certificado_subido_en", sa.DateTime(timezone=True), {"nullable": True}),
    ("certificado_revisado_en", sa.DateTime(timezone=True), {"nullable": True}),
    ("certificado_revisado_por", sa.Integer(), {"nullable": True}),
)


def _tablas() -> set:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columnas(tabla: str) -> set:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(tabla)}


def upgrade() -> None:
    """Agrega las cuatro columnas (idempotente) y rellena el histórico."""
    if TABLA not in _tablas():
        return
    existentes = _columnas(TABLA)
    for nombre, tipo, kwargs in COLUMNAS:
        if nombre in existentes:
            continue
        op.add_column(TABLA, sa.Column(nombre, tipo, **kwargs))

    # ── Backfill (ver el criterio en el docstring) ──
    op.execute("""
        UPDATE solicitudes_planes
           SET certificado_estado = 'pendiente',
               certificado_subido_en = COALESCE(created_at, now())
         WHERE certificado_estudiante_url IS NOT NULL
           AND certificado_estado IS NULL
           AND estado = 'pending'
    """)
    op.execute("""
        UPDATE solicitudes_planes
           SET certificado_estado = 'aprobado',
               certificado_subido_en = COALESCE(created_at, now()),
               certificado_revisado_en = COALESCE(updated_at, created_at, now()),
               certificado_revisado_por = aprobado_por
         WHERE certificado_estudiante_url IS NOT NULL
           AND certificado_estado IS NULL
           AND estado = 'approved'
    """)


def downgrade() -> None:
    """Elimina las columnas en orden INVERSO al de `upgrade`."""
    if TABLA not in _tablas():
        return
    existentes = _columnas(TABLA)
    for nombre, _tipo, _kwargs in reversed(COLUMNAS):
        if nombre in existentes:
            op.drop_column(TABLA, nombre)
