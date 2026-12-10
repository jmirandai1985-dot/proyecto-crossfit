// Flags de funcionalidad del FRONTEND (compartidos entre pantallas).
//
// Cobro recurrente en standby. Para reactivarlo: cambiar a true.
// Al reactivarlo, el backend también tiene que estar encendido
// (`MP_SUSCRIPCION_RECURRENTE_HABILITADA=true` y que `GET /pagos/disponibilidad`
// devuelva `suscripcion_recurrente_habilitada: true`).
export const COBRO_RECURRENTE_ACTIVO = false;
