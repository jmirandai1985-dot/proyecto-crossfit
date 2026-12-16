/**
 * rut — texto de RUT de un ALUMNO para MOSTRAR (tolerante a null/undefined).
 *
 * Por qué existe: los alumnos que activan su cuenta desde el link de migración
 * BoxMagic pueden quedar con `rut = NULL` (migración 091, `usuarios.rut`
 * nullable). La ficha y los buscadores no pueden pintar un hueco ni reventar
 * al hacer `.trim()`/`.toUpperCase()` sobre null, así que TODA pantalla que
 * muestre el RUT de un alumno pasa por acá.
 *
 * No valida ni inventa RUT: si hay texto lo muestra tal cual (recortado); si
 * falta (null, undefined o vacío) devuelve `SIN_RUT` (`—`).
 */
export const SIN_RUT = '—';

export const formatearRut = (rut) => {
    if (rut === null || rut === undefined) return SIN_RUT;
    const texto = String(rut).trim();
    return texto || SIN_RUT;
};
