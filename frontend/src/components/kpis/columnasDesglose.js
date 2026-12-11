/**
 * Columnas de los DESGLOSES de PLATA (Fase 1). Viven en un módulo compartido
 * para que la pestaña Kpis y el Dashboard pinten EXACTAMENTE la misma tabla
 * (mismas columnas, mismo origen) sobre los mismos endpoints `/kpis/desglose/*`.
 * `tipo`: 'texto' | 'clp' | 'fecha' | 'hora' (lo interpreta `KpiDesgloseModal`).
 */
export const COLS_INGRESOS_DIA = [
    { key: 'fecha', label: 'Fecha', tipo: 'fecha' },
    { key: 'hora', label: 'Hora', tipo: 'hora' },
    { key: 'origen', label: 'Origen', tipo: 'texto' },
    { key: 'categoria', label: 'Categoría', tipo: 'texto' },
    { key: 'alumno', label: 'Alumno', tipo: 'texto' },
    { key: 'plan', label: 'Plan', tipo: 'texto' },
    { key: 'monto', label: 'Monto', tipo: 'clp' },
];

export const COLS_INGRESOS_MES = [
    { key: 'fecha', label: 'Fecha', tipo: 'fecha' },
    { key: 'hora', label: 'Hora', tipo: 'hora' },
    { key: 'tipo', label: 'Tipo', tipo: 'texto' },
    { key: 'categoria', label: 'Categoría', tipo: 'texto' },
    { key: 'origen', label: 'Origen', tipo: 'texto' },
    { key: 'alumno', label: 'Alumno', tipo: 'texto' },
    { key: 'plan', label: 'Plan', tipo: 'texto' },
    { key: 'monto', label: 'Monto', tipo: 'clp' },
];

export const COLS_BAZAR = [
    { key: 'fecha', label: 'Fecha', tipo: 'fecha' },
    { key: 'hora', label: 'Hora', tipo: 'hora' },
    { key: 'alumno', label: 'Alumno', tipo: 'texto' },
    { key: 'estado', label: 'Estado', tipo: 'texto' },
    { key: 'monto', label: 'Monto', tipo: 'clp' },
];

export const COLS_MRR = [
    { key: 'alumno', label: 'Alumno', tipo: 'texto' },
    { key: 'plan', label: 'Plan', tipo: 'texto' },
    { key: 'monto', label: 'Precio de lista', tipo: 'clp' },
    { key: 'fecha_expiracion', label: 'Vence', tipo: 'fecha' },
];
