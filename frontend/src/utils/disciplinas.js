// Comparadores de disciplinas: se normaliza al COMPARAR, sin renombrar nada
// en la base. Los nombres reales de produccion pueden venir con distinta
// capitalizacion o con/sin tilde (`crossfit`, `CrossFit`, `Levantamiento
// Olimpico`, `Levantamiento Olímpico`), asi que las reglas de UI no pueden
// depender de una igualdad literal.

export const normalizarDisciplina = (nombre) => String(nombre || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .trim()
    .toLowerCase()
    .replace(/\s+/g, ' ');

// Disciplina insignia del box (chip resaltado, reglas de coach pendiente, etc.).
export const esInsignia = (nombre) => normalizarDisciplina(nombre) === 'crossfit';
