/**
 * Columnas de los DESGLOSES de PLATA (Fase 1). Viven en un módulo compartido
 * para que la pestaña Kpis y el Dashboard pinten EXACTAMENTE la misma tabla
 * (mismas columnas, mismo origen) sobre los mismos endpoints `/kpis/desglose/*`.
 * `tipo`: 'texto' | 'clp' | 'fecha' | 'hora' (lo interpreta `KpiDesgloseModal`).
 *
 * Opcionales por columna (los usa el mismo modal, sin cambiar los desgloses viejos):
 *   - `principal: true` -> es el TÍTULO de la tarjeta en el celular (<768 px). Si ninguna
 *     lo trae, el título es la primera columna.
 *   - `testid` -> data-testid del campo (la tarjeta lo usa tal cual y la tabla le agrega
 *     `-tabla` para no repetir el id en el DOM).
 */

// Columnas de los tres desgloses de INGRESOS (día, mes y membresía): el ALUMNO va primero
// y "Medio de pago" y "Cargado por" son columnas propias (salen del cobro de cada
// transacción, ya resueltos por el backend).
const COLS_INGRESOS = [
    { key: 'alumno', label: 'Alumno', tipo: 'texto', principal: true },
    { key: 'plan', label: 'Plan', tipo: 'texto' },
    { key: 'monto', label: 'Monto', tipo: 'clp' },
    { key: 'medio_pago', label: 'Medio de pago', tipo: 'texto', testid: 'desglose-medio-pago' },
    { key: 'cargado_por', label: 'Cargado por', tipo: 'texto', testid: 'desglose-cargado-por' },
    { key: 'fecha', label: 'Fecha', tipo: 'fecha' },
    { key: 'hora', label: 'Hora', tipo: 'hora' },
    { key: 'origen', label: 'Origen', tipo: 'texto' },
    { key: 'categoria', label: 'Categoría', tipo: 'texto' },
];

export const COLS_INGRESOS_DIA = COLS_INGRESOS;

export const COLS_INGRESOS_MES = [
    ...COLS_INGRESOS,
    // El mes es NETO (ingresos y egresos): conserva la columna Tipo.
    { key: 'tipo', label: 'Tipo', tipo: 'texto' },
];

export const COLS_BAZAR = [
    { key: 'fecha', label: 'Fecha', tipo: 'fecha' },
    { key: 'hora', label: 'Hora', tipo: 'hora' },
    { key: 'alumno', label: 'Alumno', tipo: 'texto' },
    { key: 'estado', label: 'Estado', tipo: 'texto' },
    { key: 'monto', label: 'Monto', tipo: 'clp' },
];

// MRR mensualizado: `monto` es el APORTE MENSUAL REAL de la suscripción
// (precio cobrado o, si no hay cobro registrado, precio de lista; dividido por
// `periodo_meses`). La suma de `monto` es exactamente la cifra de la tarjeta.
export const COLS_MRR = [
    { key: 'alumno', label: 'Alumno', tipo: 'texto' },
    { key: 'plan', label: 'Plan', tipo: 'texto' },
    { key: 'periodo', label: 'Período', tipo: 'texto' },
    { key: 'precio_lista_clp', label: 'Precio lista', tipo: 'clp' },
    { key: 'precio_pagado_clp', label: 'Cobrado', tipo: 'clp' },
    { key: 'monto', label: 'Aporte mensual', tipo: 'clp' },
    { key: 'fecha_expiracion', label: 'Vence', tipo: 'fecha' },
];

// Alumnos nuevos (Diario/Mensual y por origen). PRIVACIDAD: sólo nombre, fecha de
// registro, origen, canal y campaña — nunca correo, teléfono ni RUT.
export const COLS_ALUMNOS = [
    { key: 'fecha', label: 'Fecha de registro', tipo: 'fecha' },
    { key: 'nombre', label: 'Alumno', tipo: 'texto' },
    { key: 'origen', label: 'Origen', tipo: 'texto' },
    { key: 'canal', label: 'Canal', tipo: 'texto' },
    { key: 'campana', label: 'Campaña', tipo: 'texto' },
];

// Fase 2b: columnas de actividad / activos / riesgo / conversión.
export const COLS_INGRESOS_MEMBRESIA = COLS_INGRESOS;
export const COLS_CLASES = [
    { key: 'fecha', label: 'Fecha', tipo: 'fecha' },
    { key: 'hora', label: 'Hora', tipo: 'texto' },
    { key: 'disciplina', label: 'Disciplina', tipo: 'texto' },
    { key: 'coach', label: 'Coach', tipo: 'texto' },
];
export const COLS_ACTIVIDAD = [
    { key: 'fecha', label: 'Fecha', tipo: 'fecha' },
    { key: 'alumno', label: 'Alumno', tipo: 'texto' },
    { key: 'disciplina', label: 'Disciplina', tipo: 'texto' },
];
export const COLS_OCUPACION = [
    { key: 'fecha', label: 'Fecha', tipo: 'fecha' },
    { key: 'disciplina', label: 'Disciplina', tipo: 'texto' },
    { key: 'asistentes', label: 'Asistentes', tipo: 'num' },
    { key: 'cupo', label: 'Cupo', tipo: 'num' },
    { key: 'pct', label: 'Ocupación', tipo: 'pct' },
];
export const COLS_ASISTENCIA = [
    { key: 'fecha', label: 'Fecha', tipo: 'fecha' },
    { key: 'disciplina', label: 'Disciplina', tipo: 'texto' },
    { key: 'asistentes', label: 'Asistentes', tipo: 'num' },
    { key: 'confirmadas', label: 'Reservas', tipo: 'num' },
    { key: 'pct', label: 'Asistencia', tipo: 'pct' },
];
export const COLS_ACTIVOS = [
    { key: 'nombre', label: 'Alumno', tipo: 'texto' },
    { key: 'plan', label: 'Plan', tipo: 'texto' },
    { key: 'fecha', label: 'Vence', tipo: 'fecha' },
];
export const COLS_RIESGO = [
    { key: 'nombre', label: 'Alumno', tipo: 'texto' },
    { key: 'nivel', label: 'Nivel', tipo: 'texto' },
];
export const COLS_CONVERSION = [
    { key: 'nombre', label: 'Alumno', tipo: 'texto' },
    { key: 'fecha', label: 'Inicio prueba', tipo: 'fecha' },
    { key: 'estado', label: 'Estado', tipo: 'texto' },
];
