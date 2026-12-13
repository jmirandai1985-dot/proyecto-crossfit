# AUDITORÍA DE KPIs — DESGLOSE Y TRAZABILIDAD DE CADA TARJETA

> **Tipo:** auditoría de solo lectura. No se modificó código de la aplicación.
> **Autor:** revisión técnica (Cline). **Base:** `proyecto-crossfit`.
> **Reglas aplicadas:** lectura de código únicamente; SIN conexión a base de datos
> (ni local/test/prod); las consultas SQL de este informe son `SELECT` de solo
> lectura para que el dueño las corra en Neon. No hay commit ni push.

Objetivo: que cada tarjeta de métricas del panel pueda abrir, al pincharla, el
**desglose real** de su cifra (quién, qué, cuándo, cuánto), en vez del modal de
texto actual. Este documento es **auditoría + propuesta**; no implementa nada.

---

## 1. Resumen ejecutivo

- Se auditaron **33 tarjetas**: 12 de KPIs → Diario (incluye 4 de "Alumnos nuevos
  por origen" sin modal), 11 de Mensual (incluye 4 de origen), 11 de BI, más las
  tarjetas del **Dashboard principal** (8 con cifra).
- **La plata es el problema #1.** Hay dos "ingreso del mes" que **no son el mismo
  número**: en *Kpis → Mensual*, `Ingresos del mes` = **caja NETA** de
  `transacciones_financieras` (`metricas_service.ingresos_netos`: ingresos −
  egresos); en *Dashboard principal*, `Ingreso del mes` = **cobros APROBADOS** de
  la tabla `pagos` (membresías + Bazar). Mismo rótulo, fuente distinta. Los
  64.000 CLP de Nov-2026 de la pestaña Mensual salen de `transacciones_financieras`
  y hoy nadie puede verlos desglosados.
- **Bruto vs neto mal rotulado:** `Ingresos del mes` es neto; `Ingresos del día`
  (Diario) es **bruto** (membresía + bazar + matrícula, sin egresos). El nombre no
  lo dice.
- **Guardado vs en vivo:** Diario y Mensual se leen de `daily_kpis`/`monthly_kpis`
  (los puebla el job BI; si no corrió, `404`). BI y varias tarjetas del Dashboard
  se calculan **en vivo**. Muchas tarjetas "parecidas" comparan períodos distintos.
- **Desglose ya existe en el Dashboard** (Ingreso del mes por día, MRR por plan,
  Membresías del mes, Pagos del día). La vía más barata es **reutilizar esos
  endpoints** para el desglose de los KPIs equivalentes.
- **Primero:** desglose de **plata (familia A)** con **cuadre** garantizado,
  empezando por `mensual:ingresos_total` reutilizando el patrón de `pagos`/
  `transacciones_financieras`. Luego listas de alumnos (B) y clases (C).

---

## 2. Tabla de tarjetas auditadas

Convenciones: **VIVO** = se calcula al leer; **GUARDADO** = lo persiste el job BI
y se lee de la tabla del data mart. "Detalle hoy" = qué abre el clic actualmente.

### 2.1 KPIs → pestaña DIARIO (`GET /api/v1/kpis/diario?fecha=`)
Fuente: fila de `daily_kpis` para esa fecha. La puebla `POST /kpis/populate/daily`
(`kpis_populate.populate_daily_kpis`) por defecto para **AYER**; lo dispara el job
BI (n8n/cron). Si la fila no existe → `404 "KPI diario no encontrado"`.

| id catálogo | Nombre / componente | Campo backend | Tabla·columna·filtros | Bruto/Neto | Vivo/Guardado | Registros que la componen | Detalle hoy |
|---|---|---|---|---|---|---|---|
| `diario:alumnos_activos` | Alumnos activos · `KpiCard` L769 | `daily_kpis.alumnos_activos` | `suscripciones` join `planes`(comercial) join `usuarios`(rol alumno, `es_prueba=false`), `estado=activo`, `dia_chile(fecha_expiracion) >= objetivo` | n/a | GUARDADO (día) | filas de `suscripciones` (membresías), 1 por suscripción | Modal texto |
| `diario:alumnos_nuevos` | Alumnos nuevos · L771 | `daily_kpis.alumnos_nuevos` | `usuarios` rol alumno, `es_prueba=false`, `dia_chile(created_at)==objetivo` | n/a | GUARDADO (día) | filas de `usuarios` (fichas creadas) | Modal texto |
| `diario:asistentes_totales` | Asistentes del día · L773 | `daily_kpis.asistentes_totales` | `reservas` join `clases` fecha==objetivo + `sql_clase_realizada`, `asistio=true` | n/a | GUARDADO (día) | filas de `reservas` asistidas | Modal texto |
| (4 tarjetas) | Invitación de alumno / Instagram / Facebook / Directo · L781-784 | `GET /diario` → `alumnos_nuevos_por_origen` (calculado **en vivo** con `_alumnos_nuevos_por_origen`) | `usuarios` rol alumno, `origen_adquisicion IN (referido,instagram,facebook,directo)`, `dia_chile(created_at)` en `[fecha, fecha+1)`, **por tenant** | n/a | VIVO (no está en `daily_kpis`) | filas de `usuarios` agrupadas por `origen_adquisicion` | **Sin modal** (no hay id en el catálogo) |
| `diario:clases_ejecutadas` | Clases ejecutadas · L791 | `daily_kpis.clases_ejecutadas` | `clases` fecha==objetivo + `sql_clase_realizada` | n/a | GUARDADO | filas de `clases` | Modal texto |
| `diario:ocupacion_promedio` | Ocupación promedio · L793 | `daily_kpis.ocupacion_promedio` | `asistentes / SUM(clases.cupo_maximo)` de las clases realizadas del día. El numerador NO excluye `es_prueba` aquí | % | GUARDADO | reservas asistidas ÷ cupo | Modal texto |
| `diario:reservas_confirmadas` | Reservas confirmadas · L795 | `daily_kpis.reservas_confirmadas` | `reservas` `dia_chile(fecha_reserva)==objetivo`, `estado='confirmada'` | n/a | GUARDADO | filas de `reservas` | Modal texto |
| `diario:cancellaciones` | Cancelaciones · L797 | `daily_kpis.cancellaciones` | `reservas` `dia_chile(fecha_reserva)==objetivo`, `estado IN (cancelled, cancelada, cancelada_por_suspension)` | n/a | GUARDADO | filas de `reservas` canceladas | Modal texto |
| `diario:ingresos_total` | **Ingresos del día** · L803 | `daily_kpis.ingresos_total` = `membresia + bazar + matricula` | `transacciones_financieras` (membresía, matrícula; `sql_transaccion_real`) **+** `pedidos` cobrados (Bazar) | **BRUTO** (sin egresos) | GUARDADO | transacciones (memb+matrícula) + pedidos | Modal texto (dice "membresías y bazar", no menciona matrícula ni que es bruto) |
| `diario:ingresos_membresia` | Ingresos por membresía · L805 | `daily_kpis.ingresos_membresia` | `SUM(monto)` `transacciones_financieras` tipo=ingreso, `categoria='membresia'`, fecha (DATE)==objetivo, `sql_transaccion_real` | Bruto | GUARDADO | transacciones membresía | Modal texto |
| `diario:ingresos_bazar` | Ingresos por bazar · L807 | `daily_kpis.ingresos_bazar` = `metricas.ventas_bazar` | `pedidos` `estado IN (validado, entregado)`, `dia_chile(fecha_pedido)==objetivo`, excluye alumno `es_prueba` | Bruto | GUARDADO | pedidos cobrados del Bazar | Modal texto |

### 2.2 KPIs → pestaña MENSUAL (`GET /api/v1/kpis/mensual?year&month`)
Fuente: fila de `monthly_kpis` del mes. La puebla el job BI (`POST /kpis/populate/monthly`)
para meses **cerrados**. La pestaña arma el selector con `GET /kpis/mensual/periodos`
(sólo meses CON fila); un mes sin fila → "sin datos". `GET /kpis/mes-en-curso`
(cálculo **en vivo** de conversión/asistencia/ocupación del mes en curso) lo usa el
Dashboard, no esta pestaña.

| id catálogo | Nombre / componente | Campo backend | Tabla·columna·filtros | Bruto/Neto | Vivo/Guardado | Registros que la componen | Detalle hoy |
|---|---|---|---|---|---|---|---|
| `mensual:mrr` | Ingresos Recurrentes (MRR) · L901 | `monthly_kpis.mrr` = `metricas.mrr(tenant, fin_mes)` | `suscripciones` join `planes`(comercial) join `usuarios`(alumno, no `es_prueba`, estado ∉ `rechazado`), `sql_suscripcion_vigente(fecha=fin)`; **SUM `planes.precio_clp`** | Bruto (precio lista, no cobrado) | GUARDADO | suscripciones vigentes al cierre (por plan) | Modal texto |
| `mensual:ingresos_total` | **Ingresos del mes** · L903 | `monthly_kpis.ingresos_total` = `metricas.ingresos_netos(inicio,fin)` | `SUM(monto)` ingreso **−** `SUM(monto)` egreso de `transacciones_financieras` en el rango, `sql_transaccion_real` | **NETA** | GUARDADO | transacciones_financieras (ingresos y egresos) | Modal texto (los 64.000 CLP de Nov-2026; no se puede ver de qué viene) |
| `mensual:ingresos_bazar` | Ventas Bazar · L906 | `monthly_kpis.ingresos_bazar` = `metricas.ventas_bazar(inicio,fin)` | `pedidos` `estado IN (validado, entregado)`, `dia_chile(fecha_pedido)` en rango, excluye `es_prueba` | Bruto | GUARDADO | pedidos cobrados | Modal texto |
| `mensual:conversion_rate` | Conversión prueba→plan · L915 | `monthly_kpis.conversion_rate` = `calcular_embudo_conversion` | cohorte de `suscripciones` plan "Prueba" que empiezan en el mes; plan_comprado = de esa cohorte que compran plan `precio_clp>0` en el mes; `es_prueba=false` | % | GUARDADO | cohorte de alumnos prueba (numerador/denominador) | Modal texto |
| `mensual:churn_rate` | Riesgo de abandono · L917 | `monthly_kpis.churn_rate` = 100 − `retencion_cohorte` | `alumnos_vigentes` en la fecha; `None` si base < `MIN_BASE_RETENCION` (5) | % | GUARDADO | cohorte de alumnos vigentes | Modal texto |
| `mensual:alumnos_activos_inicio` | Alumnos activos (inicio) · L923 | `monthly_kpis.alumnos_activos_inicio` = `alumnos_vigentes(inicio_mes)` | `usuarios` rol alumno, `estado=activo`, no `es_prueba`, EXISTS suscripción comercial vigente en la fecha | n/a | GUARDADO | alumnos (histórico a la fecha) | Modal texto |
| `mensual:asistencia_promedio` | Asistencia real · L925 | `monthly_kpis.asistencia_promedio` = `calcular_asistencia_mes` | `reservas.asistio=true` ÷ `reservas.estado='confirmada'` de clases realizadas del mes, rol alumno, no `es_prueba` | % | GUARDADO | reservas (asistidas / confirmadas) | Modal texto |
| `mensual:frecuencia_semanal` | Frecuencia semanal · L927 | `monthly_kpis.frecuencia_semanal` | asistentes ÷ `alumnos_activos_inicio` ÷ `_semanas_transcurridas` | clases/sem | GUARDADO | reservas + alumnos | Modal texto |
| `mensual:ocupacion_promedio` | Ocupación promedio · L929 | `monthly_kpis.ocupacion_promedio` = `metricas.ocupacion_promedio` | asistentes (`asistio=true`, **excluye `es_prueba`**) ÷ `SUM(cupo_maximo)` de clases realizadas del mes | % | GUARDADO | reservas asistidas ÷ cupo | Modal texto |
| (4 tarjetas) | Alumnos nuevos por origen (Inv/IG/FB/Directo) · L937-940 | `GET /mensual` → `alumnos_nuevos_por_origen` (**en vivo**, sólo si existe fila del mes) | igual que Diario, ventana = `[día1, día1 del mes siguiente)` en día de Chile | n/a | VIVO | `usuarios` por `origen_adquisicion` | **Sin modal** |

### 2.3 KPIs → pestaña INTELIGENCIA DE NEGOCIO (BI)
Todo el BI está detrás de `require_bi_desbloqueada` (423 durante los 6 meses) +
`get_current_admin`. Mezcla **vivo** con **modelos guardados** (`predictions_*`).
`Kpis.jsx::cargarBi` combina: `/kpis/churn`, `/kpis/forecast`, `/reportes/`,
`/kpis/financiero`, `/kpis/bloques-horarios`, `/kpis/estacionalidad`,
`/kpis/cohortes`, `/kpis/mensual` (último mes cerrado).

| id catálogo | Nombre · L | Fuente backend | Origen del dato | Vivo/Guardado | Registros | Detalle hoy |
|---|---|---|---|---|---|---|
| `bi:alumnos_activos` | Alumnos activos · L1000 | `GET /reportes/` (`alumnosActivos`) ≈ `dashboard_admin.ids_alumnos_activos` | `usuarios`+`suscripciones` vigentes HOY, comercial, no `es_prueba` | VIVO | alumnos | Modal texto |
| `bi:alumnos_riesgo` | Alumnos en riesgo · L1008 | `GET /kpis/churn` | `predictions_churn` (última predicción), riesgo alto+crítico | GUARDADO (modelo) | alumnos con predicción | Modal texto |
| `bi:mrr` | MRR · L1017 | `GET /kpis/mensual` (mes cerrado) → `monthly_kpis.mrr` | igual que `mensual:mrr` | GUARDADO | suscripciones (por plan) | Modal texto |
| `bi:forecast_mes1` | Proyección mes 1 · L1251 | `GET /kpis/forecast` | `predictions_forecast` (ingresos_predicho) | GUARDADO (modelo) | filas de pronóstico por mes | Modal texto |
| `bi:ticket_promedio` | Ticket promedio · L1339 | `GET /kpis/financiero` | `AVG(monto)` transacciones ingreso `categoria='membresia'`, `sql_transaccion_real`, 1 vez por tx | VIVO | transacciones membresía | Modal texto |
| `bi:matricula` | Matrícula · L1354 | `GET /kpis/financiero` | `SUM(monto)` transacciones ingreso `categoria='matricula'` | VIVO | transacciones matrícula | Modal texto |
| `bi:ltv_estimado` | LTV estimado · L1372 | **frontend**: ARPU(`/reportes`) × vida(`/kpis/financiero`) | ARPU = ingresos netos/alumnos; vida = meses de alumnos | VIVO (mixto) | cálculo | Modal texto |
| `bi:vida_promedio` | Vida promedio · L1120 | `GET /kpis/financiero` | `AVG((fecha_baja|hoy) − created_at)` de alumnos | VIVO | alumnos | Modal texto |
| `bi:conversion_prueba` | Conversión prueba→plan · L— | `GET /kpis/mensual` (embudo) o `/kpis/cohortes` | `calcular_embudo_conversion` del mes cerrado | GUARDADO | cohorte prueba | Modal texto |
| `bi:asistencia_real` | Asistencia real · L1140 | mes cerrado / mes-en-curso | `calcular_asistencia_mes` (asistio ÷ confirmadas) | GUARDADO/VIVO | reservas | Modal texto |
| `bi:ocupacion` | Ocupación · L1150 | `metricas.ocupacion_promedio` | asistentes (no `es_prueba`) ÷ cupo, clases realizadas | GUARDADO | reservas ÷ cupo | Modal texto |

---

## 3. Hallazgos y discrepancias

1. **"Ingresos del mes" (Mensual) es NETA; "Ingresos del día" (Diario) es BRUTA.**
   `mensual:ingresos_total = ingresos_netos()` (ingresos − egresos de
   `transacciones_financieras`). `diario:ingresos_total = membresía + bazar +
   matrícula` (sin egresos, y el bazar sale de `pedidos`, no de transacciones).
   Ninguno de los dos nombres lo dice.

2. **Dos "ingreso del mes" distintos (mismo rótulo, fuente distinta).**
   *Kpis → Mensual* = caja neta de `transacciones_financieras`. *Dashboard
   principal → Negocio del mes → Ingreso del mes* = **pagos aprobados** de la tabla
   `pagos` (membresías + Bazar), por `pago.pagado_en/created_at`. Pueden diferir
   porque una fuente es transacciones (incluye matrícula y egresos, excluye Bazar)
   y la otra es pagos (incluye Bazar, no tiene egresos ni matrícula como pago).

3. **Dos "MRR" con definiciones distintas.** *Kpis* `mensual:mrr`/`bi:mrr` =
   `SUM(precio_clp)` de suscripciones comerciales **vigentes por fecha** al cierre.
   *Dashboard* `MRR` = `dashboard_admin.mrr_por_plan` = suscripciones vigentes
   **HOY y con créditos disponibles > 0**. El del Dashboard es más estricto
   (créditos > 0, estado `activo`) y es "de hoy", no del cierre.

4. **Bazar: dos fuentes.** `mensual:ingresos_bazar`/`diario:ingresos_bazar`
   cuentan **`pedidos`** cobrados (validado/entregado) por `fecha_pedido`. El
   *Dashboard* "Ventas Bazar" cuenta **`pagos`** con `concepto='bazar'` por
   `pagado_en`. Distinta tabla y distinta fecha → pueden no coincidir.

5. **Guardado vs en vivo (períodos que no coinciden).** Diario/Mensual son
   snapshots de `daily_kpis`/`monthly_kpis` (poblados por el job; si no corrió,
   `404` o "sin datos"). El Dashboard y el BI calculan en vivo. "Alumnos activos"
   del KPI (día guardado, cuenta membresías) ≠ "Alumnos activos" del Dashboard
   (alumnos distintos vigentes hoy).

6. **Contador de ocupación del DIARIO no excluye `es_prueba`.** En
   `populate_daily_kpis` el numerador `asistentes` no une `usuarios` para excluir
   pruebas; `metricas.ocupacion_promedio` (mensual/BI) **sí** excluye `es_prueba`.
   El `%` diario puede diferir del mensual por ese motivo además del período.

7. **"Alumnos nuevos por origen" (Diario y Mensual) NO abre modal**: esas 8
   tarjetas no tienen `id` en `detallesKpi.js` ni `onDetalle`. Es el único bloque
   sin ningún detalle.

8. **El texto del catálogo no coincide 100% con el código** en varios casos:
   * `diario:ingresos_total` dice "membresías y bazar"; el código **también suma
     matrícula** y no menciona que es **bruto** (sin egresos).
   * `mensual:mrr`/`bi:mrr` dicen "no descuenta descuentos ni egresos" (correcto),
     pero **no** aclaran que el "MRR del Dashboard" (otra pantalla) mide otra cosa.
   * `mensual:ingresos_total` dice "es el mismo número que Reportes muestra como
     ingreso neto" — **verificar**: Reportes calcula `ingresos_netos` con la misma
     fórmula, pero puede haber diferencias de período (mes en curso vs cerrado).

---

## 4. Familias de desglose y propuesta técnica

### Familia A — Movimientos de plata (la prioridad)
Tarjetas: `diario:ingresos_*`, `mensual:ingresos_total`, `mensual:ingresos_bazar`,
`bi:ticket_promedio`, `bi:matricula`, (y sus pares del Dashboard).

**Endpoint nuevo (o reutilización):** `GET /api/v1/kpis/desglose/ingresos`
- Params: `periodo=dia|mes`, `fecha` o `year&month`, `pagina`, `por_pagina`
  (máx 100), `orden=fecha|monto`.
- Reutiliza **los mismos helpers** que el KPI (no duplicar SQL):
  `metricas_service.ingresos_netos` para el TOTAL de cuadre de la tarjeta neta, y
  las mismas condiciones por fila (tipo, `categoria`, rango de `fecha`,
  `sql_transaccion_real`). Para el Bazar, `metricas_service.ventas_bazar_detalle`.
- Columnas por fila (transacciones): `fecha` (columna DATE, día de Chile),
  `created_at` (hora real), `tipo` (ingreso/egreso), `categoria`
  (membresía/matrícula/manual), `monto`, `descripcion`, `referencia_tipo`/`id`,
  y —resolviendo por referencia como ya hace `sql_transaccion_real`— `alumno` y
  `plan`.
- Columnas por fila (Bazar): `fecha_pedido` (día+hora), `alumno`, `producto`,
  `cantidad`, `total`, `estado`.
- **Cuadre:** la respuesta trae `total_cuadre` = suma de las filas = el número de
  la tarjeta. Como las filas usan EXACTAMENTE los mismos filtros que
  `ingresos_netos`/`ventas_bazar`, el total de la lista **debe** igualar la cifra.
  Para `mensual:ingresos_total` (neto) el desglose debe mostrar ingresos y egresos
  por separado + neto, para que la resta sea visible.

### Familia B — Listas de alumnos
Tarjetas: `diario:alumnos_activos`, `diario:alumnos_nuevos`,
`mensual:alumnos_activos_inicio`, `mensual:conversion_rate`,
`mensual:churn_rate`, `bi:alumnos_activos`, `bi:alumnos_riesgo`,
`bi:vida_promedio`, y las 4+4 de "Alumnos nuevos por origen".

**Endpoints:**
- `GET /api/v1/kpis/desglose/alumnos?grupo=activos|nuevos|prueba|riesgo|origen&fecha|year&month&pagina`
  - `activos`: reutiliza `dashboard_admin.ids_alumnos_activos` /
    `metricas_service.alumnos_vigentes` (mismos IDs que el número).
  - `nuevos`/`origen`: `usuarios` por `created_at` (día de Chile) y
    `origen_adquisicion`; ya existe `_alumnos_nuevos_por_origen` para el total —
    se agrega la lista con los mismos filtros + `id`, `nombre`, `correo`,
    `origen_adquisicion`, `canal_entrada`, `campana`, `created_at`.
  - `prueba`/`conversion`: reutiliza `calcular_embudo_conversion` (devuelve
    `ids_prueba_mes`); la lista = esos alumnos + si compraron plan y cuándo.
  - `riesgo`: `predictions_churn` (mismos IDs que `bi:alumnos_riesgo`).
- Columnas: `alumno_id`, `nombre`, `correo`, `plan`, fechas, y un enlace a la ficha.
- **Cuadre:** `total_cuadre` = cantidad de filas = número de la tarjeta (mismos
  IDs). Para tasas (B), ver familia D.

### Familia C — Clases con reservas y asistencia
Tarjetas: `diario:clases_ejecutadas`, `diario:reservas_confirmadas`,
`diario:cancellaciones`, `diario:asistentes_totales`, `diario:ocupacion_promedio`,
`mensual:asistencia_promedio`, `mensual:ocupacion_promedio`, `bi:asistencia_real`,
`bi:ocupacion`.

**Endpoint:** `GET /api/v1/kpis/desglose/clases?fecha|year&month&pagina`
- Reutiliza `sql_clase_realizada` + las mismas condiciones del populate
  (`Reserva.asistio`, `Reserva.estado`, `cupo_maximo`).
- Columnas: `clase_id`, `fecha`, `hora`, `disciplina`, `coach`, `cupo_maximo`,
  `reservas_confirmadas`, `asistentes`, `%`, y (opcional) `alumno` cuando se pide
  el detalle por reserva de una clase.
- **Cuadre:** suma de `asistentes` = `asistentes_totales`; `SUM(cupo)` = cupo del
  `%`. Reusar la misma agregación que `ocupacion_promedio`.

### Familia D — Tasas con numerador/denominador
Tarjetas: `mensual:conversion_rate`, `mensual:churn_rate`,
`mensual:asistencia_promedio`, `mensual:frecuencia_semanal`,
`diario:ocupacion_promedio`, `mensual:ocupacion_promedio`, `bi:*` de tasas.
- Desglose = **numerador y denominador** (+ la lista que los compone), no un
  cociente suelto. Ej. conversión: "N alumnos de prueba, M compraron (M/N)"; churn:
  "base de X vigentes, se fueron Y (Y/X)". Reutiliza `retencion_cohorte`
  (ya devuelve `base`) y `calcular_embudo_conversion`.
- **Cuadre:** mostrar numerador, denominador y el % calculado; el `%` debe
  reproducir `round(num/den*100, 2)`.

### Familia E — Cifras de modelo (proyección, LTV)
Tarjetas: `bi:forecast_mes1`, `bi:ltv_estimado`, (`bi:vida_promedio` como insumo).
- **Honestidad:** una proyección NO tiene "registros que la componen"; el desglose
  debe mostrar **la serie de entrada** (meses reales que alimentan el modelo,
  `monthly_kpis`) y los parámetros (`predictions_forecast`: `intervalo_confianza`,
  `tasa_crecimiento`, `notas`). Para LTV, mostrar ARPU (n=ingresos/alumnos) y vida
  (n meses) con su fórmula `ARPU × vida`.
- **Cuadre:** no aplica suma; se muestra el cálculo y sus dos insumos con sus
  propias listas (ARPU → familia A; vida → familia B).

---

## 5. Componente de frontend (modal vs página)

Un **único componente reutilizable** `KpiDesglose` que reciba
`{ titulo, endpoint, params, columnas, totalCuadre }` y renderice:
- Tabla paginada (reutiliza el patrón de tabla del Dashboard / `DataTable` si
  existe) con las columnas de la familia.
- **Fila de total de cuadre** fija al pie (debe igualar la cifra de la tarjeta).
- Paginación server-side (`pagina`/`por_pagina`), orden por fecha/monto.
- Enlace a la ficha del alumno (navega a `/admin/alumnos?...` con el alumno ya
  abierto) donde la familia lo permita (A, B).
- Estado de carga/error y un `aria-*` correcto (mismo estilo del `KpiDetalleModal`).

**Reutilización:** `KpiDetalleModal`/`DetalleModal` ya aportan el marco (título,
subtítulo, cierre, foco). Se puede **extender** para aceptar un slot de
desglose (tabla) debajo del bloque de valor, en vez de crear un modal nuevo.

**Decisión ABIERTA (pros/contras según el código actual):**
- **Modal grande** (extender `DetalleModal`):
  - Pros: es el patrón que ya usan HOY todas las tarjetas (`KpiDetalleModal`), el
    clic ya abre ese modal; menos cambio de navegación; el usuario no pierde el
    contexto del tablero; el `KpiDetalleModal` ya maneja foco/cierre.
  - Contras: poco espacio para tablas anchas (pagos con 6-7 columnas) y para
    paginar; en móvil una tabla ancha en modal es incómoda; el modal actual es de
    solo texto (habría que rediseñarlo para tabla + scroll interno).
- **Página/modal de pantalla completa** (ruta nueva `?detalle=<kpiId>` o modal
  "grande" tipo el `PanelIngresoMes` del Dashboard):
  - Pros: el Dashboard ya tiene paneles de desglose con tabla y scroll propio
    (`TarjetaConPanel`/`PanelIngresoMes`, `PanelMrr`); espacio para muchas
    columnas, paginación y total de cuadre; mejor en móvil con scroll vertical.
  - Contras: más navegación/estado (ruta o panel persistente); se aleja del clic
    actual "abre un modal" de Kpis.
- **Recomendación:** empezar **extendiendo `DetalleModal`** con un slot de tabla
  paginada (mantiene el clic actual), y si el ancho de columnas lo exige, ofrecer
  un botón "ver a pantalla completa" que reutilice el mismo componente en el
  patrón de panel del Dashboard. Decidir según cuántas columnas tenga la familia A.

---

## 6. Renombres y aclaraciones (tarjetas que hoy engañan)

- `mensual:ingresos_total`: **"Ingresos del mes" → "Ingreso neto del mes" (o "Caja
  neta del mes")**. Es ingresos − egresos. Aclarar en el catálogo que **resta
  egresos** y que el número de la otra pantalla (Dashboard, "Ingreso del mes") es
  de **pagos aprobados** y NO coincide.
- `diario:ingresos_total`: **"Ingresos del día" → "Ingresos del día (bruto)"** o
  "Cobros del día". Aclarar que suma **membresía + bazar + matrícula** y que **no**
  descuenta egresos.
- Dashboard "Ingreso del mes" (pagos): renombrar a **"Cobros aprobados del mes"**
  para no chocar con el "Ingreso neto del mes" del KPI (misma palabra, otra cifra).
- MRR: Kpis `mensual:mrr`/`bi:mrr` = "MRR de **mes cerrado** (precio lista)";
  Dashboard `MRR` = "MRR de **hoy** (con créditos)". Aclarar el período/definición
  en ambos textos.
- `diario:ingresos_bazar`/`mensual:ingresos_bazar`: aclarar que salen de
  **`pedidos`** cobrados (validado/entregado), y que el Dashboard "Ventas Bazar"
  sale de **`pagos`** `concepto='bazar'` (puede diferir).
- "Alumnos nuevos por origen" (8 tarjetas): crear sus ids en `detallesKpi.js` para
  que también abran detalle (hoy no abren nada).

---

## 7. Plan por fases (orden por valor) + esfuerzo + riesgos + tests

| Fase | Contenido | Esfuerzo | Riesgos |
|---|---|---|---|
| **1. Plata (A)** | Desglose de `mensual:ingresos_total` (ingresos/egresos/neto) + `diario:ingresos_*`, reutilizando `metricas_service`. **Primero**, porque es lo que el dueño sospecha y lo que no se puede explicar hoy. | **Medio** | Cuadre exacto (mismos filtros que `ingresos_netos`), zona horaria (`fecha` DATE vs `created_at`), `es_prueba`, y que la lista de Bazar salga de `pedidos` y no de `pagos`. |
| **2. Alumnos (B)** | Listas de activos/nuevos/origen/prueba/riesgo reutilizando `ids_alumnos_activos`, `_alumnos_nuevos_por_origen`, `calcular_embudo_conversion`. Incluye dar detalle a las 8 de origen. | **Bajo–Medio** | Definir "activo" para fechas pasadas (histórico); enlaces a ficha con tenant correcto. |
| **3. Clases (C)** | Desglose por clase (cupo/asistentes/%) reutilizando `sql_clase_realizada` y `ocupacion_promedio`. | **Medio** | Numerador de ocupación diaria no excluye `es_prueba` (corregir/unificar). |
| **4. Tasas (D)** | Numerador/denominador de conversión, churn, asistencia, frecuencia. | **Medio** | Mostrar N/D y el `%` reproducido; base mínima de churn (n/d). |
| **5. Modelo (E)** | Proyección y LTV: mostrar insumos y fórmula, no "filas". | **Bajo** | No prometer un desglose que el modelo no tiene; aclarar que es estimación. |

**Común a todas las fases:** el desglose queda **detrás de `get_current_admin`**
(igual que los KPI), **aislado por `tenant_id` del token**, con **paginación y tope
de filas** (máx. 100) y sin exponer `es_prueba`. El endpoint NUNCA recibe
`tenant_id` del cliente.

**Tests necesarios (integración, porque toca dinero y datos de alumnos):**
- **Cuadre:** la suma de las filas del desglose == el número de la tarjeta (mismos
  filtros). Para neto: ingresos − egresos == `ingresos_netos`.
- **Aislamiento por tenant:** filas de otro box no aparecen y no suman.
- **Permisos:** alumno/coach → 403; admin OK. BI → 423 dentro de los 6 meses.
- **Exclusión `es_prueba`:** transacciones/alumnos de prueba fuera del desglose
  (mismas que el KPI).
- **Día de Chile:** filas de la noche (21:00–23:59 CLT) caen en el día correcto.
- **Paginación/tope:** no devuelve más de `por_pagina`; total de cuadre es el del
  período completo (no el de la página).
- Unitarios: normalización de params (`periodo`, fechas) y cálculo del total de
  cuadre sin BD.

---

## 8. Consultas SQL de solo lectura (NO ejecutar aquí)

El dueño las corre en Neon. Parámetros de ejemplo: `:tenant_id = <id del box>`,
`:inicio = '2026-11-01'`, `:fin = '2026-11-30'`.

**Predicado `sql_transaccion_real(t)`** (de `metricas_service.py`), que excluye
transacciones atribuibles a cuentas `es_prueba`. Se repite tal cual en cada
consulta de plata:
```sql
(t.referencia_tipo IS NULL OR t.referencia_id IS NULL
 OR t.referencia_tipo NOT IN ('suscripcion','solicitud_plan','pedido')
 OR (t.referencia_tipo='suscripcion' AND NOT EXISTS (
      SELECT 1 FROM suscripciones s JOIN usuarios u ON u.id=s.usuario_id
      WHERE s.id=t.referencia_id AND s.tenant_id=t.tenant_id
        AND u.tenant_id=s.tenant_id AND u.es_prueba=true))
 OR (t.referencia_tipo='solicitud_plan' AND NOT EXISTS (
      SELECT 1 FROM solicitudes_planes sp JOIN usuarios u ON u.id=sp.alumno_id
      WHERE sp.id=t.referencia_id AND sp.tenant_id=t.tenant_id
        AND u.tenant_id=sp.tenant_id AND u.es_prueba=true))
 OR (t.referencia_tipo='pedido' AND NOT EXISTS (
      SELECT 1 FROM pedidos p JOIN usuarios u ON u.id=p.alumno_id
      WHERE p.id=t.referencia_id AND p.tenant_id=t.tenant_id
        AND u.tenant_id=p.tenant_id AND u.es_prueba=true)))
```

### 8.1 Qué compone "Ingresos del mes" (NETO) de Noviembre 2026
**Detalle fila a fila** (ingresos y egresos, con alumno y plan resueltos por
referencia). Reproduce `metricas_service.ingresos_netos`:
```sql
SELECT t.id, t.fecha, t.created_at, t.tipo, t.categoria, t.monto,
       t.descripcion, t.referencia_tipo, t.referencia_id,
       COALESCE(us.nombre, usp.nombre, up.nombre) AS alumno,
       COALESCE(pl.nombre, plp.nombre) AS plan
FROM transacciones_financieras t
LEFT JOIN suscripciones s   ON t.referencia_tipo='suscripcion'      AND s.id=t.referencia_id  AND s.tenant_id=t.tenant_id
LEFT JOIN usuarios us       ON us.id=s.usuario_id
LEFT JOIN planes pl         ON pl.id=s.plan_id
LEFT JOIN solicitudes_planes sp ON t.referencia_tipo='solicitud_plan' AND sp.id=t.referencia_id AND sp.tenant_id=t.tenant_id
LEFT JOIN usuarios usp      ON usp.id=sp.alumno_id
LEFT JOIN planes plp        ON plp.id=sp.plan_id
LEFT JOIN pedidos pe        ON t.referencia_tipo='pedido'           AND pe.id=t.referencia_id AND pe.tenant_id=t.tenant_id
LEFT JOIN usuarios up       ON up.id=pe.alumno_id
WHERE t.tenant_id = :tenant_id
  AND t.fecha >= :inicio AND t.fecha <= :fin
  AND ( t.referencia_tipo IS NULL OR t.referencia_id IS NULL
        OR t.referencia_tipo NOT IN ('suscripcion','solicitud_plan','pedido')
        OR (t.referencia_tipo='suscripcion' AND NOT EXISTS (
             SELECT 1 FROM suscripciones s2 JOIN usuarios u2 ON u2.id=s2.usuario_id
             WHERE s2.id=t.referencia_id AND s2.tenant_id=t.tenant_id
               AND u2.tenant_id=s2.tenant_id AND u2.es_prueba=true))
        OR (t.referencia_tipo='solicitud_plan' AND NOT EXISTS (
             SELECT 1 FROM solicitudes_planes sp2 JOIN usuarios u2 ON u2.id=sp2.alumno_id
             WHERE sp2.id=t.referencia_id AND sp2.tenant_id=t.tenant_id
               AND u2.tenant_id=sp2.tenant_id AND u2.es_prueba=true))
        OR (t.referencia_tipo='pedido' AND NOT EXISTS (
             SELECT 1 FROM pedidos p2 JOIN usuarios u2 ON u2.id=p2.alumno_id
             WHERE p2.id=t.referencia_id AND p2.tenant_id=t.tenant_id
               AND u2.tenant_id=p2.tenant_id AND u2.es_prueba=true)) )
ORDER BY t.fecha, t.created_at;
```
**Cuadre del neto** (suma de las filas de arriba agrupada; ingresos − egresos debe
dar los 64.000 CLP de la tarjeta):
```sql
SELECT tipo, categoria, COUNT(*) AS filas, SUM(monto) AS total
FROM transacciones_financieras t
WHERE t.tenant_id = :tenant_id AND t.fecha >= :inicio AND t.fecha <= :fin
  AND <predicado sql_transaccion_real(t) de arriba>
GROUP BY tipo, categoria
ORDER BY tipo, categoria;
-- NETO = SUM(total) FILTER (tipo='ingreso') - SUM(total) FILTER (tipo='egreso')
```

### 8.2 Ventas del Bazar de un mes
Reproduce `metricas_service.ventas_bazar_detalle` (pedidos COBRADOS):
```sql
SELECT p.id AS pedido_id,
       (p.fecha_pedido AT TIME ZONE 'America/Santiago')::date AS dia,
       p.fecha_pedido AS fecha_hora, u.nombre AS alumno, u.correo,
       p.estado, p.total
FROM pedidos p
LEFT JOIN usuarios u ON u.id=p.alumno_id AND u.tenant_id=p.tenant_id
WHERE p.tenant_id=:tenant_id
  AND (p.fecha_pedido AT TIME ZONE 'America/Santiago')::date >= :inicio
  AND (p.fecha_pedido AT TIME ZONE 'America/Santiago')::date <= :fin
  AND p.estado IN ('validado','entregado')
  AND NOT EXISTS (SELECT 1 FROM usuarios u2
                  WHERE u2.id=p.alumno_id AND u2.tenant_id=p.tenant_id AND u2.es_prueba=true)
ORDER BY p.fecha_pedido;
-- SUM(p.total) y COUNT(*) == diario/mensual "ingresos_bazar".
-- (El detalle POR PRODUCTO vive en las filas de ítems de cada pedido; su tabla exacta
--  debe confirmarse en el esquema antes de exponerla — no se asume aquí.)
```

### 8.3 Suscripciones que componen el MRR de un mes cerrado (al 2026-11-30)
Reproduce `metricas_service.mrr(tenant, :fin)`:
```sql
SELECT s.id AS suscripcion_id, u.nombre AS alumno, pl.nombre AS plan, pl.precio_clp,
       s.fecha_inicio, s.fecha_expiracion
FROM suscripciones s
JOIN planes pl ON pl.id=s.plan_id
JOIN usuarios u ON u.id=s.usuario_id AND u.tenant_id=s.tenant_id
WHERE s.tenant_id=:tenant_id
  AND u.rol='alumno' AND u.es_prueba=false
  AND u.estado NOT IN ('rechazado')
  AND s.estado NOT IN ('pendiente','rechazado')
  AND (s.fecha_inicio     AT TIME ZONE 'America/Santiago')::date <= DATE :fin
  AND (s.fecha_expiracion AT TIME ZONE 'America/Santiago')::date >= DATE :fin
  AND pl.es_comercial = true
ORDER BY u.nombre;
-- SUM(pl.precio_clp) == mensual.mrr / bi.mrr. Nota: un alumno con 2 planes vigentes
-- cuenta 2 veces (el KPI suma precio por suscripción, no por alumno).
```

### 8.4 Cohorte de conversión prueba→plan de un mes
Reproduce `calcular_embudo_conversion(tenant, :inicio, :fin)`:
```sql
-- (1) COHORTE: alumnos distintos con plan 'Prueba' que EMPIEZA en el mes
SELECT DISTINCT s.usuario_id, u.nombre, u.correo
FROM suscripciones s
JOIN planes pl ON pl.id=s.plan_id
JOIN usuarios u ON u.id=s.usuario_id AND u.tenant_id=s.tenant_id
WHERE s.tenant_id=:tenant_id AND u.rol='alumno' AND u.es_prueba=false
  AND pl.nombre='Prueba'
  AND (s.fecha_inicio AT TIME ZONE 'America/Santiago')::date BETWEEN :inicio AND :fin;

-- (2) de ESA cohorte, cuántos compraron plan pagado que empieza en el mes
WITH cohorte AS (
  SELECT DISTINCT s.usuario_id
  FROM suscripciones s JOIN planes pl ON pl.id=s.plan_id
  JOIN usuarios u ON u.id=s.usuario_id AND u.tenant_id=s.tenant_id
  WHERE s.tenant_id=:tenant_id AND u.rol='alumno' AND u.es_prueba=false
    AND pl.nombre='Prueba'
    AND (s.fecha_inicio AT TIME ZONE 'America/Santiago')::date BETWEEN :inicio AND :fin
)
SELECT COUNT(DISTINCT s.usuario_id) AS alumnos_plan_comprado
FROM suscripciones s JOIN planes pl ON pl.id=s.plan_id
JOIN usuarios u ON u.id=s.usuario_id AND u.tenant_id=s.tenant_id
WHERE s.tenant_id=:tenant_id AND u.rol='alumno' AND u.es_prueba=false AND pl.precio_clp>0
  AND s.usuario_id IN (SELECT usuario_id FROM cohorte)
  AND (s.fecha_inicio AT TIME ZONE 'America/Santiago')::date BETWEEN :inicio AND :fin;
-- conversion_rate = alumnos_plan_comprado / (len de (1)) * 100
```

---

## 9. Dudas / decisiones del dueño

1. ¿Se **unifican** los dos "ingreso del mes" (Kpis neto vs Dashboard pagos) en
   un solo número, o se **mantienen dos** con nombres distintos? Recomiendo
   renombrar ambos y dejar el desglose de cada uno con su fuente.
2. ¿El desglose de `mensual:ingresos_total` debe mostrar **solo transacciones**
   (membresía/matrícula/egresos) —que es lo que suma el neto— o **también** el
   Bazar (que NO está en el neto)? Para el cuadre, solo transacciones.
3. **Modal vs página** (ver §5): ¿se extiende `DetalleModal` o se usa el patrón de
   panel del Dashboard?
4. ¿El desglose muestra **egresos** junto a los ingresos (para explicar el neto) o
   solo ingresos? El neto exige ver la resta.
5. **Privacidad:** los desgloses exponen nombres y montos por alumno. Confirmar
   que van detrás de admin + tenant y con paginación (sí, propuesto).
6. **Bazar por producto:** confirmar el nombre de la tabla de ítems del pedido
   antes de exponer "producto" en el desglose.

---

## 10. COMPLEMENTO — desgloses que YA existen en el Dashboard principal y su relación con los KPIs

El **Dashboard admin** (`Dashboard.jsx` + `components/dashboard/PanelesNegocio.jsx`
+ `components/pagos/PagosDelDia.jsx`) ya abre paneles al pinchar sus tarjetas.
Fuentes confirmadas por código:
- **Ingreso del mes** → `GET /admin/ingreso-mes` (`dashboard_admin.resumen_ingreso_mes`):
  **cobros APROBADOS** de la tabla `pagos` (membresías + Bazar), por día.
- **MRR** → `GET /admin/mrr` (`dashboard_admin.mrr_por_plan`): por plan, vigente HOY
  con créditos > 0.
- **Membresías del mes** → `GET /admin/membresias-mes` (`dashboard_admin.ranking_planes_mes`):
  ranking de planes pagados (`pagos.membresia`, precio > 0).
- **Ventas Bazar** → resumen desde `pagos` (`concepto='bazar'`, `resumenAdmin.ingresoMes.pagos`).
- **Ingresos de hoy** → `usePagosDelDia` (**pagos del día**, misma función que alimenta
  la tarjeta y `PagosDelDia`; el comentario del código dice explícitamente que NO
  sale de `transacciones_financieras`).
- **Alumnos activos** → `ids_alumnos_activos` (vigente hoy). **Alumnos en riesgo** →
  snapshot churn (navega a Fidelización). **Nuevos del mes** → `GET /admin/alumnos-nuevos`.
- **Asistencia de hoy** → `GET /asistencia/clases-hoy` (en vivo).

### 10.1 Tarjeta de Kpis ↔ desglose del Dashboard (¿coincide?)

| Tarjeta Kpis (id) | Desglose en Dashboard | Fuente Dashboard | ¿Coincide? |
|---|---|---|---|
| `mensual:ingresos_total` (**neto** transacciones) | "Ingreso del mes" | `pagos` aprobados (memb+Bazar) | **NO** (tabla y criterio distintos; el KPI resta egresos e incluye matrícula; el Dashboard incluye Bazar) |
| `diario:ingresos_total` (bruto) | "Ingresos de hoy" | `pagos` del día | **NO** (pagos vs transacciones+pedidos; hoy vs guardado) |
| `diario:ingresos_membresia` | Parte de "Pagos del día" | `pagos` membresía | NO (misma idea, fuente distinta) |
| `diario:ingresos_bazar` / `mensual:ingresos_bazar` | "Ventas Bazar" | `pagos` `concepto='bazar'` | **NO** (KPI=`pedidos`; Dashboard=`pagos`) |
| `mensual:mrr` / `bi:mrr` | "MRR" | `pagos`/`suscripciones` HOY con créditos | **NO** (KPI=precio lista vigente al cierre; Dashboard=hoy con créditos>0) |
| `diario:asistentes_totales` | "Asistencia de hoy" | `/asistencia/clases-hoy` | NO (guardado AYER vs vivo hoy; misma idea de asistencia) |
| `diario:alumnos_activos` | "Alumnos activos" | `ids_alumnos_activos` (hoy) | NO (guardado, cuenta membresías vs alumnos distintos hoy) |
| `diario:alumnos_nuevos` | "Nuevos del mes" | `/admin/alumnos-nuevos` | NO (día guardado vs mes vivo) |
| `mensual:conversion_rate` | "Conversión prueba→plan" | `/kpis/mes-en-curso` (vivo) | NO (cerrado vs mes en curso) |
| `mensual:asistencia_promedio` | "Asistencia real" | mes-en-curso | NO (cerrado vs en curso) |
| `mensual:churn_rate` | "Alumnos en riesgo" | `predictions_churn` | **NO** (% de perdidos vs # en riesgo del modelo) |
| `mensual:alumnos_activos_inicio` | "Alumnos activos" | hoy | NO (inicio de mes vs hoy) |
| `bi:alumnos_riesgo` | "Alumnos en riesgo" | snapshot churn | **SÍ** (misma definición) |
| `bi:alumnos_activos` | "Alumnos activos" | `ids_alumnos_activos` | ~ (misma definición "vigente hoy"; verificar período) |
| `bi:mrr` | "MRR" | `pagos`/hoy | NO (= `mensual:mrr`, no el "MRR del dashboard") |
| "Alumnos nuevos por origen" (8) | — | — | Sin equivalente |
| `bi:forecast_*`, `bi:ticket_promedio`, `bi:matricula`, `bi:ltv_estimado`, `bi:vida_promedio`, clases/cancelaciones | — | — | Sin equivalente directo |

### 10.2 Qué agrupan hoy los desgloses del Dashboard y qué falta para "por movimiento"

- **Ingreso del mes** (`PanelIngresoMes`): agrupa **por DÍA** (`dias[]` con `total_clp`)
  + tres totales del mes (Total / Membresías / Bazar). **Falta**: detalle por PAGO
  (alumno, plan o producto, fecha **y hora**, método de pago, monto). Esos campos
  ya existen en `pagos` (`usuario_id`, `concepto`, `monto_clp`, `pagado_en`,
  `referencia_*`) → se puede agregar una tabla por pago reutilizando el patrón de
  `PagosDelDia`.
- **MRR** (`PanelMrr`): agrupa **por PLAN** (`planes[]` con altas/pct/total). **Falta**:
  detalle por alumno/suscripción (reutilizar `dashboard_admin._filas_mrr`).
- **Membresías del mes** (`PanelMembresiasMes`): **ranking por PLAN**. **Falta**:
  por alumno/fecha (listar `pagos` membresía aprobados con `usuario`, `pagado_en`).
- **Ventas Bazar** (`PanelVentasBazar`): resumen. **Falta**: lista de PEDIDOS
  (producto, comprador, fecha-hora, monto) → reutilizar `pedidos`.
- **Pagos del día** (`PagosDelDia`, el panel de "Ingresos de hoy"): YA está **por
  pago** (alumno, plan, estado, monto). Es el desglose más cercano a "por
  movimiento"; le faltaría método de pago y hora.
- **Nuevos del mes / Alumnos en riesgo**: ya son listas por alumno.

### 10.3 Relación `pagos` ↔ `transacciones_financieras` ↔ `pedidos`

- **`pagos`**: los crea Mercado Pago (checkout único y suscripción recurrente) y el
  Bazar; `concepto` = `membresia` | `bazar`; `estado` = aprobado/pendiente/…;
  fecha = `pagado_en` (o `created_at`). **Es la fuente del Dashboard** (Ingreso del
  mes, MRR, Membresías, Ventas Bazar, Pagos del día).
- **`transacciones_financieras`**: NO tiene `usuario_id` (se resuelve por
  `referencia_tipo`/`referencia_id`). Categorías: `membresia` (creada al activar/
  dar de alta la suscripción: `aprobacion_planes`, `suscripciones.py`,
  `suscripciones_mp`), `matricula` (`matricula_service`, ingreso APARTE),
  **manuales** (`POST /finanzas/transaccion`, cualquier tipo/categoría, incluye
  **egresos**). `fecha` es una columna **DATE** (día de Chile del escritor).
  **Es la fuente de los KPIs de plata** (`ingresos_netos`, diario membresía/
  matrícula, BI ticket/matrícula).
- **`pedidos`** (Bazar): al cobrarse generan un **`pago`** `concepto='bazar'` y el
  pedido queda `validado/entregado`; **NO** generan `transaccion_financiera`. Los
  KPIs de Bazar cuentan **`pedidos`**; el Dashboard cuenta **`pagos`** bazar.
- **Por qué hay montos en `transacciones_financieras` sin un `pago` aprobado:**
  egresos/gastos manuales, ingresos manuales de caja, **matrícula** (no genera
  `pago`), **alta manual de suscripción** (`crear_suscripcion`, mesón, sin pasar por
  MP/`pagos`), y transacciones de cuentas `es_prueba`. Por eso la caja NETA del KPI
  NO es igual a "cobros aprobados de `pagos`".
- **Por qué un `pago` aprobado puede no estar en el neto de transacciones:** el
  **Bazar** (pago sin transacción) y, en general, cualquier cobro que no haya
  generado su `transaccion_financiera`.

**SQL lado a lado para Nov-2026** (correr en Neon; `:tenant_id`, `:inicio='2026-11-01'`,
`:fin='2026-11-30'`). Normaliza las dos fuentes a columnas comunes y las apila:
```sql
SELECT 'TRANSACCION' AS origen, (t.fecha)::text AS dia,
       t.tipo AS clase, t.categoria AS concepto, t.monto,
       COALESCE(us.nombre, usp.nombre) AS alumno
FROM transacciones_financieras t
LEFT JOIN suscripciones s       ON t.referencia_tipo='suscripcion'      AND s.id=t.referencia_id  AND s.tenant_id=t.tenant_id
LEFT JOIN usuarios us           ON us.id=s.usuario_id
LEFT JOIN solicitudes_planes sp ON t.referencia_tipo='solicitud_plan'  AND sp.id=t.referencia_id AND sp.tenant_id=t.tenant_id
LEFT JOIN usuarios usp          ON usp.id=sp.alumno_id
WHERE t.tenant_id=:tenant_id AND t.fecha BETWEEN :inicio AND :fin
  AND ( t.referencia_tipo IS NULL OR t.referencia_id IS NULL
        OR t.referencia_tipo NOT IN ('suscripcion','solicitud_plan','pedido')
        OR (t.referencia_tipo='suscripcion' AND NOT EXISTS (SELECT 1 FROM suscripciones s2 JOIN usuarios u2 ON u2.id=s2.usuario_id WHERE s2.id=t.referencia_id AND s2.tenant_id=t.tenant_id AND u2.tenant_id=s2.tenant_id AND u2.es_prueba=true))
        OR (t.referencia_tipo='solicitud_plan' AND NOT EXISTS (SELECT 1 FROM solicitudes_planes sp2 JOIN usuarios u2 ON u2.id=sp2.alumno_id WHERE sp2.id=t.referencia_id AND sp2.tenant_id=t.tenant_id AND u2.tenant_id=sp2.tenant_id AND u2.es_prueba=true))
        OR (t.referencia_tipo='pedido' AND NOT EXISTS (SELECT 1 FROM pedidos p2 JOIN usuarios u2 ON u2.id=p2.alumno_id WHERE p2.id=t.referencia_id AND p2.tenant_id=t.tenant_id AND u2.tenant_id=p2.tenant_id AND u2.es_prueba=true)) )
UNION ALL
SELECT 'PAGO' AS origen,
       (COALESCE(pg.pagado_en, pg.created_at) AT TIME ZONE 'America/Santiago')::date::text AS dia,
       pg.estado AS clase, pg.concepto AS concepto, pg.monto_clp AS monto,
       u.nombre AS alumno
FROM pagos pg
LEFT JOIN usuarios u ON u.id=pg.usuario_id AND u.tenant_id=pg.tenant_id
WHERE pg.tenant_id=:tenant_id AND pg.estado='aprobado'
  AND (COALESCE(pg.pagado_en, pg.created_at) AT TIME ZONE 'America/Santiago')::date BETWEEN :inicio AND :fin
ORDER BY origen, dia;

-- Resumen por fuente (para comparar los dos "ingreso del mes"):
-- TRANSACCION neto = SUM(monto) FILTER (tipo/ingreso) - SUM(monto) FILTER (egreso)
-- PAGO  total       = SUM(monto)   (membresías + Bazar, aprobados)
```

### 10.4 Prioridad: ¿reutilizar un endpoint/componente existente o crear uno nuevo?

| Tarjeta(s) | ¿Reutilizable? | Base existente y ajuste | Esfuerzo |
|---|---|---|---|
| `mensual:ingresos_total` (neto) | **Casi** | `GET /finanzas/transacciones` ya lista el mes; **ajustes**: (1) aplicar `sql_transaccion_real`, (2) aceptar rango libre o `year&month` (hoy sólo mes), (3) separar ingreso/egreso + neto, (4) resolver alumno/plan por referencia. Devuelve `total_cuadre`. | Medio |
| `diario:ingresos_total` / `_membresia` / `_matricula` | Sí | Mismo endpoint con `periodo=dia&fecha=…`. | Medio (compartido) |
| `ingresos_bazar` (diario/mensual) | Sí | `metricas.ventas_bazar_detalle` ya da monto+nº; agregar la lista de `pedidos` (comprador, fecha-hora, estado). | Bajo |
| Dashboard "Ingreso del mes" (por pago) | Sí | Extender `PagosDelDia`/`PanelIngresoMes` para tabla por pago (alumno, plan/bazar, monto, estado, hora, método). `pagos` ya tiene los campos. | Bajo–Medio |
| `mensual:mrr` / `bi:mrr` / Dashboard "MRR" | Sí | `GET /admin/mrr` ya da por plan; para por alumno reutilizar `dashboard_admin._filas_mrr`. Para el KPI histórico, `metricas.mrr` (ya es la fuente). | Bajo–Medio |
| Alumnos (activos/nuevos/origen/prueba/riesgo) | Sí | `GET /admin/alumnos-nuevos`, `ids_alumnos_activos`, `_alumnos_nuevos_por_origen`, `calcular_embudo_conversion`, `predictions_churn`. Sólo falta exponer la lista con esos mismos filtros. | Bajo |
| Clases / cancelaciones / ocupación / asistencia | **Nuevo** (parcial) | No hay endpoint que liste clases con cupo/asistentes del período del KPI; reutiliza `sql_clase_realizada`/`ocupacion_promedio` pero requiere endpoint nuevo. | Medio |
| BI modelo (`forecast`, `ltv`, `vida`) | Sí (insumos) | Mostrar `predictions_forecast`, `monthly_kpis` (serie) y la fórmula ARPU×vida; no hay "filas". | Bajo |

**Conclusión de prioridad:** la **plata** se resuelve en gran parte **reutilizando**
`GET /finanzas/transacciones` (con ajustes) y el patrón de `PagosDelDia`; es la
familia de **mayor valor y menor cambio neto**. Las listas de alumnos reutilizan
endpoints que ya existen. Lo que exige **endpoint nuevo** de verdad es la familia
de **clases** y el **desglose fino de transacciones** para el neto.

---

> **Estado:** documento de auditoría y propuesta. No se modificó código de la
> aplicación, no se ejecutó ninguna consulta contra base de datos, y no hay commit
> ni push. Las consultas SQL de §8 y §10 son de solo lectura (`SELECT`) para que el
> dueño las corra en Neon.

---

## 11. PROPUESTA DE SOLUCIÓN

Resumen: cada tarjeta de Kpis abre, con el mismo clic, un **panel de desglose con
tabla, paginación y total de cuadre**, alimentado por endpoints que **reutilizan
las mismas consultas base del KPI** (misma fuente, mismos filtros) para que la suma
del detalle sea **exactamente** la cifra de la tarjeta.

### 11.1 Decisión de UX: modal vs página de detalle

**Recomendación: MODAL GRANDE (panel de desglose), no una página aparte.**

Base en el código actual:
- Las tarjetas de Kpis ya abren un modal de texto (`KpiDetalleModal` →
  `DetalleModal`) desde el estado `detalleKpi` de `Kpis.jsx`; el clic ya existe y
  no cambia.
- El Dashboard ya probó el patrón de **panel con tabla y scroll propio**
  (`TarjetaConPanel` + `PanelIngresoMes`/`PanelMrr` en
  `components/dashboard/PanelesNegocio.jsx`): misma pantalla, sin navegar.
- Lo único que le falta al `DetalleModal` actual es un **slot de tabla**.

**Conclusión:** extender `DetalleModal`/`KpiDetalleModal` con un slot de tabla
paginada (ancho ampliado, scroll interno) y reutilizar el estilo de tabla de
`PanelesNegocio`. Motivos concretos:
- *Modal (elegido):* mantiene el flujo actual (clic → modal), no cambia rutas ni el
  estado de pestaña (`?tab=`), y el `DetalleModal` ya resuelve foco/cierre/teclado.
  El Dashboard demuestra que una tabla cabe en un panel con scroll.
- *Página aparte (descartada para empezar):* obliga a rutas nuevas y a reconstruir
  el contexto de pestaña/período; el usuario pierde el tablero de fondo. Se puede
  ofrecer como botón "ver a pantalla completa" **después**, reutilizando el mismo
  componente, si una familia necesita más ancho (p. ej. plata con 7 columnas).
- Contra del modal a cuidar: tablas anchas en móvil. Mitigación: en pantallas
  chicas, mostrar tarjetas (una fila = una tarjeta) en vez de tabla, y el total de
  cuadre fijo arriba.

### 11.2 Diseño de detalle por familia

**Regla común:** toda tabla trae un **total de cuadre** fijo (arriba o al pie) que
es el número de la tarjeta; los filtros de la tabla son **los mismos del KPI**
(`tenant_id` del token, `es_prueba=false`/`sql_transaccion_real`, día de Chile,
rango del período). Paginación server-side, tope de filas 100.

**A) Plata**
| Tarjeta | Columnas del detalle | Totales que cuadran | Filtros |
|---|---|---|---|
| Ingresos del día (bruto) | fecha·hora (`created_at`), tipo, categoría, concepto, alumno, plan/producto, monto | suma membresía + bazar + matrícula = tarjeta; subtotales por categoría | día Chile, `tipo=ingreso`, `categoria IN (membresia,matricula)` + `pedidos` cobrados del día, `sql_transaccion_real` |
| Ingresos del mes (neto) | fecha, hora, tipo (ing/egr), categoría, alumno, plan, monto | SUM(ing) − SUM(egr) = tarjeta; mostrar ing, egr y neto por separado | rango del mes (col `fecha` DATE), todas las categorías (para ver egresos), `sql_transaccion_real` |
| MRR (mes/BI) | alumno, plan, `precio_clp`, fecha_inicio, fecha_expiracion | SUM(precio_clp) = tarjeta; desglose por plan | vigente por fecha al cierre, comercial, no `es_prueba`, estado ∉ sin-MRR |
| Ventas Bazar | `fecha_pedido` (día+hora), alumno, estado, total (+ producto si se expone) | SUM(total) = tarjeta; nº de pedidos | pedidos `validado/entregado`, día Chile, excluye alumno `es_prueba` |

**B) Alumnos**
| Tarjeta | Columnas | Totales | Filtros |
|---|---|---|---|
| Alumnos activos | alumno, plan, `fecha_expiracion` | # filas = tarjeta | `rol=alumno`, `estado=activo`, no `es_prueba`, suscripción comercial vigente en la fecha |
| Alumnos nuevos | nombre, correo, `created_at`, origen | # filas = tarjeta | `rol=alumno`, no `es_prueba`, `created_at` día/mes |
| Nuevos por origen (Inv/IG/FB/Directo) | nombre, correo, `created_at`, `canal_entrada`, `campana` | # filas por tarjeta | `origen_adquisicion` = el de la tarjeta, ventana del período |
| Alumnos en riesgo (BI) | alumno, probabilidad, nivel riesgo, motivo | # filas = tarjeta (alto+crítico) | última `predictions_churn`, `riesgo IN (alto,critico)` |
| Conversión prueba→plan | alumno, fecha de prueba, ¿compró plan?, fecha compra, plan | numerador/denominador y `%` = tarjeta | cohorte de prueba del mes (`calcular_embudo_conversion`) |

**C) Clases**
| Tarjeta | Columnas | Totales | Filtros |
|---|---|---|---|
| Clases realizadas | clase, fecha, hora, disciplina, coach, cupo | # filas = tarjeta | `sql_clase_realizada`, fecha del período |
| Asistentes | alumno, clase, fecha | # filas = tarjeta | `reservas.asistio=true`, clases realizadas |
| Reservas confirmadas | alumno, clase, `fecha_reserva` | # filas = tarjeta | `estado='confirmada'`, `fecha_reserva` día/mes |
| Cancelaciones | alumno, clase, estado | # filas = tarjeta | `estado IN (cancelled, cancelada, cancelada_por_suspension)` |
| Ocupación | clase, cupo, asistentes, `%` | SUM(asistentes) y SUM(cupo) → `%` = tarjeta | clases realizadas con cupo; asistentes excl. `es_prueba` |

**D) Tasas y frecuencias** — el detalle es **numerador y denominador** + la lista
que los compone (no un cociente suelto). Ej.: churn = base vigentes y cuántos se
fueron; asistencia = confirmadas y asistidas; frecuencia = asistencias ÷ alumnos ÷
semanas. El `%` mostrado debe reproducir `round(num/den*100, 2)` del KPI.

**E) Modelo/BI** — no hay "filas que sumen la cifra". Se muestra: (i) la **serie
de entrada** que alimentó al modelo (`monthly_kpis`), (ii) los parámetros
guardados (`predictions_forecast`: intervalo, tasa) o (iii) la fórmula con sus dos
insumos ya desglosados (LTV = ARPU × vida; vida ← lista de alumnos activos). Se
rotula explícitamente "estimación del modelo".

### 11.3 Endpoints por tarjeta (REUTILIZA · EXTIENDE · NUEVO)

Convención: *REUTILIZA* = ya existe y sirve tal cual (o casi) · *EXTIENDE* = mismo
endpoint/helper con un campo/parámetro que falta · *NUEVO* = ruta nueva que **reusa
los helpers** (no duplica SQL). Todos: `get_current_admin`, `tenant_id` del token,
y los filtros del KPI (`sql_transaccion_real`, `es_prueba`, día de Chile).

**A) Plata**
- **Ingresos del día / del mes** → **NUEVO** `GET /api/v1/kpis/desglose/ingresos`
  (`periodo=dia|mes`, `fecha` o `year&month`, `tarjeta=bruto|neto`, `pagina`,
  `por_pagina`) — `kpis.py`. Reutiliza `metricas_service.ingresos_netos`
  (`metricas_service.py:170`) para el `total_cuadre` del neto y las mismas
  condiciones por fila. *Alternativa:* **EXTIENDE** `GET /finanzas/transacciones`
  (`finanzas.py:63`) — le **faltan**: `sql_transaccion_real`, rango libre (hoy sólo
  `mes/anio`), separar ingreso/egreso + neto, resolver alumno/plan por referencia y
  sumar los `pedidos` de Bazar del día. Por eso se prefiere un endpoint nuevo que no
  altere `/finanzas`.
- **MRR (mensual/BI)** → **REUTILIZA** `GET /admin/mrr` (`admin.py:989` →
  `dashboard_admin.mrr_por_plan:457`) para el desglose **por plan**; **EXTIENDE**
  (o `GET /kpis/desglose/mrr`) para el detalle **por alumno/suscripción**
  reutilizando `dashboard_admin._filas_mrr:421` y, para el KPI histórico,
  `metricas_service.mrr:131`.
- **Ventas Bazar (diario/mensual)** → **EXTIENDE** `metricas_service.ventas_bazar_detalle`
  (`metricas_service.py:230`), que ya devuelve monto+nº; se expone la lista vía
  `GET /kpis/desglose/bazar` reutilizando su mismo WHERE.

**B) Alumnos**
- **Alumnos activos** → **REUTILIZA** `GET /admin/alumnos-activos` (`admin.py:1018`)
  / `dashboard_admin.ids_alumnos_activos:493`. Para el "activo de un día guardado"
  (Diario/Mensual), **EXTIENDE** con parámetro `fecha` (usa
  `metricas_service.alumnos_vigentes:366`).
- **Alumnos nuevos** → **REUTILIZA** `GET /admin/alumnos-nuevos` (`admin.py:478`).
  Para Diario (día), **EXTIENDE** con `fecha`; para el mes ya sirve.
- **Nuevos por origen (8 tarjetas)** → **NUEVO** `GET /kpis/desglose/alumnos?grupo=origen&origen=instagram|facebook|referido|directo&<periodo>`,
  reutilizando el filtro de `_alumnos_nuevos_por_origen` (`kpis.py`). *Alternativa:*
  **EXTIENDE** `/admin/alumnos-nuevos` con un parámetro `origen`.
- **Alumnos en riesgo (BI)** → **REUTILIZA** `GET /kpis/churn` (`kpis.py:841`) que
  ya devuelve las filas de `predictions_churn`; sólo hay que pintarlas en el panel.
- **Conversión prueba→plan** → **REUTILIZA** `calcular_embudo_conversion`
  (`kpis_populate.py:350`, ya expone `ids_prueba_mes`); se **EXTIENDE** el detalle
  para devolver, por alumno, "compró plan / cuándo" (o `GET /kpis/desglose/alumnos?grupo=prueba`).

**C) Clases**
- **Clases realizadas, asistentes, reservas confirmadas, cancelaciones, ocupación**
  → **NUEVO** `GET /kpis/desglose/clases` (`fecha` o `year&month`, `pagina`).
  Reutiliza `sql_clase_realizada` (`clases_service`) + las mismas condiciones de
  `populate_daily_kpis`/`calcular_asistencia_mes` (`kpis_populate.py:147,301`) y
  `metricas_service.ocupacion_promedio:284`. Hoy **no** existe endpoint que liste
  clases con cupo/asistentes del período.

**D) Tasas y frecuencias**
- **Conversión, churn, asistencia, frecuencia** → **EXTIENDE** los desgloses de B
  (alumnos) y C (clases) para mostrar numerador y denominador; sin endpoint propio
  obligatorio, porque el detalle es "la lista que compone cada número".

**E) Modelo/BI**
- **Proyección** → **REUTILIZA** `GET /kpis/forecast` (`kpis.py:1079`, trae
  `predictions_forecast`) + la serie de `GET /kpis/mensual/periodos`/`/estacionalidad`.
  Sólo UI: mostrar la serie de entrada y los parámetros.
- **LTV / vida promedio** → **REUTILIZA** `GET /kpis/financiero` (`kpis.py:1125`,
  vida y ticket) + el ARPU de `GET /reportes/`; el LTV se compone en el front.
  Sólo UI: mostrar la fórmula `ARPU × vida` con sus dos insumos ya desglosados.

### 11.4 Regla de cuadre (la suma del detalle = la cifra de la tarjeta)

**Principio:** UNA sola consulta base. El total que muestra la tarjeta y la lista
del detalle deben salir de **la misma función/WHERE**, no de dos cálculos escritos
por separado (que es justo el origen de las discrepancias actuales). Concretamente:
- El detalle **reutiliza el helper que ya calcula el KPI** (`metricas_service.*`,
  `kpis_populate.*`) para el `total_cuadre`, y usa **exactamente los mismos
  filtros** (`sql_transaccion_real`, `es_prueba`, día de Chile, rango) para listar
  las filas. El `total_cuadre` sale de sumar esas filas en el backend (o de la misma
  agregación), no de otra query.
- La respuesta incluye `total_cuadre` (y, si aplica, subtotales: ingreso/egreso,
  por categoría, por plan) para que el front lo pinte fijo.
- Test de integración obligatorio por desglose: `suma(filas) == total_cuadre ==
  cifra del endpoint KPI` para el mismo período/tenant.

**Tarjetas que hoy NO cuadrarían y por qué:**
- **`mensual:ingresos_total` (neto transacciones) vs Dashboard "Ingreso del mes"
  (pagos aprobados):** fuentes distintas → el detalle de una no explica la cifra de
  la otra. Es el caso de los **64.000 CLP de Nov-2026**.
- **Ingresos del día vs `/finanzas/transacciones`:** la lista de finanzas no aplica
  `sql_transaccion_real`, mezcla todas las categorías, no incluye Bazar desde
  `pedidos` y usa sólo `mes/anio` → no suma igual.
- **Bazar (KPIs `pedidos`) vs Dashboard (pagos bazar):** tabla y fecha distintas.
- **MRR (Kpis: precio lista vigente al cierre) vs Dashboard (hoy con créditos > 0):**
  definición y período distintos.
- **`diario:ocupacion_promedio` vs mensual/BI:** el diario **no** excluye
  `es_prueba` en el numerador; el mensual sí → el `%` no coincide con una lista que
  sí los excluya.
- **"Alumnos activos" como conteo de membresías vs lista de alumnos:** un alumno con
  2 suscripciones vigentes cuenta 2 en el KPI; si el detalle lista **alumnos
  distintos**, `#filas ≠ cifra`. Solución: que el detalle liste **membresías**
  (una por suscripción) o que el KPI cuente alumnos distintos (ver 11.5).
- **Período guardado:** si el job BI no corrió, la tarjeta Diario/Mensual muestra el
  snapshot de **otro** día/mes; el detalle debe consultar **ese mismo período del
  snapshot** (la fecha guardada), no "hoy", para cuadrar.

### 11.5 Nombres, rótulos y fuentes oficiales

| Hoy | Problema | Propuesta de rótulo | Fuente OFICIAL y por qué |
|---|---|---|---|
| `mensual:ingresos_total` "Ingresos del mes" | es **neto** (ingresos − egresos) y su nombre lo oculta | **"Ingreso neto del mes"** | `metricas_service.ingresos_netos` (transacciones). Es la caja real del mes; única definición ya compartida con Reportes. |
| `diario:ingresos_total` "Ingresos del día" | es **bruto** (memb+bazar+matrícula, sin egresos) | **"Ingresos del día (bruto)"** | `daily_kpis.ingresos_total` (snapshot). Aclarar que suma matrícula y no resta egresos. |
| Dashboard "Ingreso del mes" | mismo nombre que el neto, otra cifra | **"Cobros aprobados del mes"** | `pagos` aprobados (memb+Bazar). Es "cobros", no "caja neta". |
| `mensual:mrr`/`bi:mrr` | dos "MRR" | **"MRR al cierre (precio de lista)"** | `metricas_service.mrr` — estable y comparable mes a mes; el oficial para "tamaño del negocio". |
| Dashboard "MRR" | otra definición | **"MRR de hoy (con créditos)"** | `dashboard_admin.mrr_por_plan` — operativo del día; útil, pero NO comparable con el del cierre. |
| `ingresos_bazar` (Kpis) | =`pedidos`; el Dashboard usa `pagos` | **"Ventas Bazar (pedidos cobrados)"** | `metricas_service.ventas_bazar_detalle` (`pedidos`). Es la regla única de "venta del Bazar"; el Dashboard debería alinearse a `pedidos` o rotularse "cobros Bazar". |
| KPI "Alumnos activos" | cuenta **membresías** (puede contar doble) | **"Membresías activas"** (o contar alumnos distintos) | Recomendado: **alumnos distintos** (`ids_alumnos_activos`), que es lo que el dueño espera al decir "alumnos". |
| 8 tarjetas "Alumnos nuevos por origen" | no abren detalle | mantener rótulo + agregar el desglose | `usuarios.origen_adquisicion` (dato crudo inmutable). |

### 11.6 Plan por fases (valor/riesgo) — archivos, esfuerzo (S/M/L), riesgo, tests

> **Marcas:** [DINERO] toca montos/caja · [PERMISOS] expone datos personales / nuevo
> endpoint admin.

**Fase 1 — Plata (los $64.000 de Nov-2026).** La de mayor valor y lo que hoy no se
puede explicar. [DINERO][PERMISOS]
- Backend: endpoint **NUEVO** `GET /kpis/desglose/ingresos` en
  `app/api/v1/kpis.py` que reutiliza `metricas_service.ingresos_netos` (total de
  cuadre) y lista ingresos/egresos por fila (alumno/plan por referencia). Para
  Bazar, `GET /kpis/desglose/bazar` sobre `ventas_bazar_detalle`. No tocar
  `/finanzas`.
- Frontend: `pages/admin/Kpis.jsx` (onDetalle de las tarjetas de ingresos);
  `components/kpis/KpiDetalleModal.jsx` + `DetalleModal` (slot de tabla);
  `components/kpis/KpiDesgloseTable.jsx` (tabla+paginación+total).
- **Esfuerzo: M.** **Riesgo: alto** (dinero + cuadre).
- Tests acotados (integración): `suma(filas)==ingresos_netos` para Nov; neto=ing−egr;
  aislamiento por tenant; `es_prueba` excluida; día Chile; 403 no-admin.

**Fase 2 — Alumnos (activos, nuevos, origen, riesgo, conversión).** [PERMISOS]
- Backend: **REUTILIZA** `/admin/alumnos-nuevos` (`admin.py:478`),
  `/admin/alumnos-activos` (`admin.py:1018`), `_alumnos_nuevos_por_origen`
  (`kpis.py`), `/kpis/churn` (`kpis.py:841`); **EXTIENDE** con `fecha`/`origen`;
  **NUEVO** `GET /kpis/desglose/alumnos` para origen/prueba.
- Frontend: onDetalle de esas tarjetas + `KpiDesgloseTable`; enlace a ficha del alumno.
- **Esfuerzo: S–M.** **Riesgo: medio** (nombres/correos de alumnos; paginación).
- Tests: `#filas==cifra` (mismos IDs/filtros); tenant; 403; enlace ficha correcto.

**Fase 3 — Clases (realizadas, asistentes, reservas, cancelaciones, ocupación).**
- Backend: **NUEVO** `GET /kpis/desglose/clases` reutilizando `sql_clase_realizada`,
  `populate_daily_kpis`/`calcular_asistencia_mes` y `ocupacion_promedio`. **Corregir**
  que el numerador de ocupación diaria excluya `es_prueba` (para cuadrar con la lista).
- Frontend: onDetalle de las tarjetas de clases + tabla por clase.
- **Esfuerzo: M.** **Riesgo: medio** (agregaciones; cupo NULL de Open Box).
- Tests: `SUM(asistentes)==asistentes_totales`; `SUM(cupo)`; día Chile; 403.

**Fase 4 — Tasas y frecuencias (conversión, churn, asistencia, frecuencia).**
- Backend: reutiliza los desgloses de Fase 2/3 mostrando **numerador y denominador**;
  sin endpoint propio obligatorio.
- Frontend: bloque "N / D = %" en el panel.
- **Esfuerzo: S.** **Riesgo: bajo–medio.** Tests: el `%` reproduce
  `round(num/den*100,2)`; `n/d` con base mínima.

**Fase 5 — Modelo/BI (proyección, LTV, vida).**
- Backend: **REUTILIZA** `/kpis/forecast` (`kpis.py:1079`) y `/kpis/financiero`
  (`kpis.py:1125`). Frontend: mostrar la serie de entrada y la fórmula
  `ARPU × vida`, rotulado como estimación.
- **Esfuerzo: S.** **Riesgo: bajo** (no inventar "filas"; es modelo).
- Tests: que el panel muestre los insumos y no prometa un desglose inexistente.

### 11.7 Riesgos y preguntas abiertas (decisión de Jebbus)

1. ¿Se **unifican** los dos "ingreso del mes" o se mantienen **dos** con rótulos
   distintos? (recomendado: dos, renombrados).
2. El desglose de **Ingreso neto del mes**: ¿incluye **egresos** en la tabla (para
   mostrar la resta) o sólo ingresos?
3. **"Alumnos activos"** = ¿membresías (puede contar doble) o **alumnos distintos**?
4. Un KPI **guardado** (Diario/Mensual): el desglose, ¿usa la **fecha del snapshot**
   o recalcula en vivo? (recomendado: la fecha del snapshot, para cuadrar).
5. **Bazar:** ¿se alinea el Dashboard a `pedidos` (regla oficial) o se mantiene en
   `pagos` con otro rótulo?
6. **MRR oficial** = ¿precio de lista al cierre (recomendado)? ¿El "MRR de hoy" queda
   como secundario/operativo?
7. **Modal vs página:** confirmar **modal** para empezar (con opción "pantalla
   completa" después).
8. **Privacidad:** ¿se permite mostrar montos por alumno en el panel de desglose
   (detrás de admin + tenant + paginación)?
9. **Producto del Bazar:** confirmar el nombre de la tabla de ítems del pedido antes
   de exponer "qué se vendió" (no se asume en este informe).
10. **BI:** ¿el desglose queda detrás de `require_bi_desbloqueada` (6 meses) además de
    admin? (hoy el BI ya lo está).

---

> **Estado:** §11 es propuesta de solución (análisis). Sólo se modificó este archivo;
> no se ejecutó SQL, no se tocó código de la aplicación y no hay commit ni push.
















