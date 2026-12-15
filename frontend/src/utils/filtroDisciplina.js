// Filtro por disciplina, compartido por "Mis Reservas" y "Clases disponibles"
// del Inicio móvil (<768px).
//
// POR QUÉ EXISTE: las dos pantallas pintan los MISMOS chips ("Todas" + cada
// disciplina), recuerdan lo último elegido durante la sesión y aplican el mismo
// criterio de coincidencia. Antes vivía copiado dentro de MisReservas; acá está
// una sola vez (util = cálculo; components/FiltroDisciplina = pintado;
// hooks/useFiltroDisciplina = estado + memoria de sesión).
//
// La disciplina SIEMPRE sale del `disciplina_nombre` que ya devuelve el backend
// (`GET /reservas` y `GET /clases`): no hay catálogo propio ni datos inventados.

import { esInsignia } from './disciplinas.js';

export const TODAS = 'Todas';

// Fila sin disciplina informada (dato incompleto del backend).
export const SIN_DISCIPLINA = 'Sin disciplina';

// Claves de sesión: cada pantalla recuerda SU última elección por separado
// (elegir "CrossFit" en el Inicio no cambia el filtro de Mis Reservas).
export const CLAVE_FILTRO_INICIO = 'ub-inicio.disciplina';
export const CLAVE_FILTRO_RESERVAS = 'misReservas.disciplina';
// (A2) Chips de "Asistencia" del panel ADMIN móvil: clave propia, así recordar una
// disciplina en la asistencia no cambia el filtro que el admin usó en otra pantalla.
export const CLAVE_FILTRO_ASISTENCIA = 'ub-admin.asistencia.disciplina';

export const disciplinaDe = (fila) => fila?.disciplina_nombre || SIN_DISCIPLINA;

// Disciplinas presentes en las filas: deduplicadas y ordenadas alfabéticamente
// (es-CL, para que "Á" no caiga al final).
export const disciplinasDe = (filas) => Array.from(new Set((filas || []).map(disciplinaDe)))
    .sort((a, b) => a.localeCompare(b, 'es'));

// Disciplina insignia del box: en los chips va PRIMERA y resaltada (relleno
// naranja sólido), y "Todas" pasa al final (antes iba primero). Mockup de
// "Clases disponibles".
// Se identifica con `esInsignia` (comparacion normalizada): el nombre REAL que
// devuelve el backend puede venir como `crossfit` o `CrossFit`, y se conserva
// tal cual para que el chip seleccionado siga coincidiendo con las filas.
export const DISCIPLINA_INSIGNIA = 'crossfit';

// Orden de los chips: insignia primero (solo si está en la lista), el resto
// alfabético, "Todas" al final. No inventa la insignia si el día no la tiene.
export const ordenarChips = (disciplinas) => {
    const lista = disciplinas || [];
    const insignia = lista.filter((d) => esInsignia(d));
    const resto = lista.filter((d) => !esInsignia(d));
    return [...insignia, ...resto, TODAS];
};

// Los chips sólo aportan con más de una disciplina: con una sola, "Todas" y esa
// disciplina devolverían exactamente la misma lista.
export const hayQueFiltrar = (disciplinas) => (disciplinas || []).length > 1;

// Lo recordado se ignora si ya no existe entre las disciplinas de la pantalla
// (p. ej. cambió el día elegido): en ese caso cae a "Todas".
export const filtroEfectivo = (recordado, disciplinas) => (
    recordado === TODAS || (disciplinas || []).includes(recordado) ? recordado : TODAS
);

export const coincideDisciplina = (fila, filtro) => (
    filtro === TODAS || disciplinaDe(fila) === filtro
);

export const filtrarPorDisciplina = (filas, filtro) => (
    (filas || []).filter((fila) => coincideDisciplina(fila, filtro))
);

// ── Memoria de la sesión (sessionStorage) ────────────────────────────────────
export const leerRecordado = (clave) => {
    try {
        return sessionStorage.getItem(clave) || TODAS;
    } catch {
        return TODAS;   // sessionStorage no disponible: se arranca en "Todas"
    }
};

export const recordar = (clave, valor) => {
    try {
        sessionStorage.setItem(clave, valor);
    } catch {
        // Sin sessionStorage el filtro sigue funcionando; sólo no se recuerda.
    }
};
