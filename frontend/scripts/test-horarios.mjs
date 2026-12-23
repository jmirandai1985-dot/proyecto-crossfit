// Test aislado de la pantalla de Horarios (escritorio + vista móvil) — SIN navegador.
//   Ejecutar:  node scripts/test-horarios.mjs   (`npm run test:horarios`)
//
// POR QUÉ EXISTE: la pantalla de Horarios ganó botón "Nuevo horario", celdas vacías
// tocables, una vista propia para el celular y avisos en pantalla (antes `alert` y
// `window.confirm`). Todo eso vive en dos lugares que no se ven hasta abrir la app:
//   · `utils/horariosGrid.js` (reglas puras: días, turnos, chips, agrupación por franja):
//     se corre DE VERDAD acá, con los casos límite (sin horarios, mismo horario con dos
//     disciplinas, cupo NULL de Open Box / Musculación);
//   · el JSX de `pages/admin/Horarios.jsx` y `pages/admin/HorariosMovil.jsx`, que se
//     revisa por fuente (guardas de texto, como el resto de los tests de pantalla).
import { readFileSync } from 'node:fs';
import {
    DIAS, DIAS_CORTOS, TEXTO_CELDA, TURNOS, abreviaturasDisciplinas, agruparGrilla,
    alternarFranja, colorCelda, datosFormularioNuevo, diasVisibles, disciplinasDisponibles,
    esFijo, estiloChip, etiquetaCeldaGrilla, etiquetaCeldaVacia, franjaAbierta,
    franjasDelDia, indiceDiaHoy, primeraDisciplinaActiva, textoCupo, turnoDeHora,
} from '../src/utils/horariosGrid.js';
import { hoyChileStr } from '../src/utils/fecha.js';

let fallos = 0;
const eq = (obtenido, esperado, msg) => {
    const a = JSON.stringify(obtenido);
    const b = JSON.stringify(esperado);
    if (a === b) {
        console.log('  PASS  ' + msg);
    } else {
        fallos++;
        console.log(`  FAIL  ${msg}  (esperado: ${b} · obtenido: ${a})`);
    }
};
const ok = (valor, msg) => eq(!!valor, true, msg);

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8').replace(/\r\n/g, '\n');
// Sin comentarios: un patrón que sólo vive en un comentario no es una guarda.
const sinComentarios = (src) => src
    .replace(/\{\/\*[\s\S]*?\*\/\}/g, '')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '');

// ── Fixture: lo que devuelve `GET /horarios/grid-semanal` ────────────────────
const DIS = (id, nombre, extra = {}) => ({
    id, disciplina_id: id, disciplina_nombre: nombre, cupo_maximo: 16, activo: true, ...extra,
});
const GRID = [
    { dia_semana: 0, hora_inicio: '19:00:00', hora_fin: '20:00:00', cupo_maximo: 16, disciplinas: [DIS(1, 'CrossFit')] },
    { dia_semana: 0, hora_inicio: '07:00:00', hora_fin: '08:00:00', cupo_maximo: 12, disciplinas: [DIS(2, 'GAP')] },
    { dia_semana: 1, hora_inicio: '10:00:00', hora_fin: '11:00:00', cupo_maximo: 20, disciplinas: [DIS(1, 'CrossFit')] },
    { dia_semana: 2, hora_inicio: '18:00:00', hora_fin: '19:00:00', cupo_maximo: null, disciplinas: [DIS(3, 'Musculacion', { cupo_maximo: null })] },
];

console.log('A. Días, turnos y cupos');
eq(DIAS, ['Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo'],
    'los 7 días en el orden del backend (0=Lunes)');
eq(DIAS_CORTOS.length, 7, 'la fila de botones del celular tiene los 7 días');
eq(TURNOS.map((t) => t.label), ['AM', 'MD', 'PM'], 'los tres turnos del grid');
eq(turnoDeHora('07:00-08:00'), { id: 'am', label: 'AM', desde: 7, hasta: 11 }, '07:00 es AM');
eq(turnoDeHora('11:00-12:00').label, 'AM', 'las 11 siguen siendo AM (rango 7 a 11)');
eq(turnoDeHora('12:00-13:00').label, 'MD', '12:00 abre MD');
eq(turnoDeHora('17:30-18:30').label, 'MD', '17:30 todavía es MD');
eq(turnoDeHora('18:00-19:00').label, 'PM', '18:00 abre PM');
eq(turnoDeHora('23:00-23:59').label, 'PM', 'las 23 cierran el día en PM');
eq(turnoDeHora('06:00-07:00'), null, 'una franja fuera de turno no inventa etiqueta');
eq(turnoDeHora(''), null, 'sin hora tampoco revienta');

eq(textoCupo(20), 'Cupo: 20', 'el cupo se muestra tal cual');
eq(textoCupo(0), 'Cupo: 0', 'el 0 es un cupo VÁLIDO (no es NULL)');
eq(textoCupo(null), 'sin cupo (acceso libre)', 'cupo NULL (Open Box / Musculación) se dice tal cual');
eq(textoCupo(undefined), 'sin cupo (acceso libre)', 'un cupo ausente se lee igual que NULL');

console.log('B. Chips y etiqueta FIJO (misma regla que el escritorio)');
eq(estiloChip('CrossFit'), estiloChip('crossfit'), 'el color del chip no depende de las mayúsculas');
eq(estiloChip('Musculación'), estiloChip('musculacion'), 'ni de las tildes');
ok(estiloChip('CrossFit').includes('ffb559'), 'CrossFit conserva su color');
ok(estiloChip('Disciplina inventada').includes('bg-zinc-800/50'), 'una disciplina sin color cae al gris por defecto');
eq(esFijo('CrossFit'), true, 'la insignia del box va marcada FIJO');
eq(esFijo('crossfit'), true, 'comparada normalizada');
eq(esFijo('Levantamiento Olímpico'), true, 'Levantamiento Olímpico también es FIJO');
eq(esFijo('Open Box'), false, 'Open Box no');
eq(esFijo('GAP'), false, 'GAP no');

console.log('A2. Días visibles: Lun-Sáb y Domingo solo si tiene horarios');
eq(diasVisibles(GRID), [0, 1, 2, 3, 4, 5], 'sin horarios el domingo, la fila muestra Lun a Sáb');
eq(diasVisibles([...GRID, {
    dia_semana: 6, hora_inicio: '10:00:00', hora_fin: '11:00:00', cupo_maximo: 10, disciplinas: [],
}]), [0, 1, 2, 3, 4, 5, 6], 'con al menos un horario el domingo, se agrega Domingo');
eq(diasVisibles(GRID, 6), [0, 1, 2, 3, 4, 5, 6],
    'si HOY es domingo se muestra igual (hoy tiene que poder elegirse)');
eq(diasVisibles([], 0), [0, 1, 2, 3, 4, 5], 'grid vacío: Lun a Sáb (sin inventar días)');
eq(diasVisibles(undefined), [0, 1, 2, 3, 4, 5], 'sin datos tampoco revienta');

console.log('B2. Colores de celda: misma paleta que el chip, con contraste >= 4.5:1');
const luminancia = (hex) => {
    const canales = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
        .map((v) => (v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4)));
    return 0.2126 * canales[0] + 0.7152 * canales[1] + 0.0722 * canales[2];
};
const contraste = (fondo, texto) => {
    const a = luminancia(fondo);
    const b = luminancia(texto);
    return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
};
eq(colorCelda('CrossFit'), colorCelda('crossfit'), 'el color de celda no depende de mayúsculas');
eq(colorCelda('Musculación'), colorCelda('musculacion'), 'ni de tildes');
ok(/^#[0-9a-f]{6}$/.test(colorCelda('CrossFit')), 'devuelve un color hex de fondo');
ok(colorCelda('Disciplina inventada') !== colorCelda('CrossFit'),
    'una disciplina desconocida no reusa el color de otra');
for (const nombre of ['CrossFit', 'Musculación', 'Open Box', 'Levantamiento Olímpico', 'GAP',
    'Disciplina inventada']) {
    ok(contraste(colorCelda(nombre), TEXTO_CELDA) >= 4.5,
        `texto blanco sobre ${nombre} cumple contraste 4.5:1`);
}

console.log('B3. Abreviaturas de disciplinas y etiqueta de celda');
eq(abreviaturasDisciplinas(['CrossFit', 'GAP']).map((a) => a.abreviatura), ['C', 'G'],
    'sin choque: 1 letra por disciplina');
eq(abreviaturasDisciplinas(['CrossFit', 'Cardio']).map((a) => a.abreviatura), ['CR', 'CA'],
    'choque en la inicial: 2 letras en las dos que chocan');
eq(abreviaturasDisciplinas(['CrossFit', 'Cardio', 'GAP']).map((a) => a.abreviatura),
    ['CR', 'CA', 'G'], 'las que no chocan conservan 1 letra');
eq(abreviaturasDisciplinas([{ disciplina_nombre: 'Musculación' }, { disciplina_nombre: 'Movilidad' }])
    .map((a) => a.abreviatura), ['MU', 'MO'], 'acepta filas y normaliza tildes');
eq(abreviaturasDisciplinas([]), [], 'sin disciplinas no inventa abreviaturas');
eq(etiquetaCeldaGrilla(1, '10:00-11:00', [DIS(1, 'CrossFit'), DIS(3, 'Musculación')]),
    'Martes 10:00: CrossFit, Musculación', 'aria-label: día, hora y disciplinas');
eq(etiquetaCeldaGrilla(1, '10:00-11:00', []), 'Martes 10:00: libre', 'celda sin clases: libre');
eq(agruparGrilla([
    { dia_semana: 1, hora_inicio: '19:00', hora_fin: '20:00' },
    { dia_semana: 0, hora_inicio: '07:00', hora_fin: '08:00' },
    { dia_semana: 2, hora_inicio: '12:00', hora_fin: '13:00' },
]).filas, ['07:00-08:00', '12:00-13:00', '19:00-20:00'],
    'las franjas de la grilla completa van en orden cronológico');

console.log('C. agruparGrilla: filas, celdas y casos límite');
eq(agruparGrilla([]), { filas: [], celdasMap: {} }, 'sin horarios -> grid vacío (y no revienta)');
eq(agruparGrilla(undefined).filas, [], 'sin datos tampoco');
const { filas, celdasMap } = agruparGrilla(GRID);
eq(filas, ['07:00-08:00', '10:00-11:00', '18:00-19:00', '19:00-20:00'], 'las franjas salen ordenadas por hora');
eq(celdasMap['19:00-20:00'][0].disciplinas.length, 1, 'la celda del lunes 19:00 tiene su disciplina');
eq(celdasMap['19:00-20:00'][1], undefined, 'un día sin horario en esa franja no existe (celda vacía)');
eq(celdasMap['18:00-19:00'][2].cupo_maximo, null, 'la celda de acceso libre conserva su cupo NULL');

const DOBLE = [
    { dia_semana: 3, hora_inicio: '10:00', hora_fin: '11:00', cupo_maximo: 20, disciplinas: [DIS(1, 'CrossFit')] },
    { dia_semana: 3, hora_inicio: '10:00', hora_fin: '11:00', cupo_maximo: 8, disciplinas: [DIS(4, 'Open Box', { cupo_maximo: null })] },
];
const doble = agruparGrilla(DOBLE);
eq(doble.filas, ['10:00-11:00'], 'dos filas del MISMO horario son una sola franja');
eq(doble.celdasMap['10:00-11:00'][3].disciplinas.length, 2,
    'el mismo horario con dos disciplinas queda en UNA celda con las dos');
eq(doble.celdasMap['10:00-11:00'][3].disciplinas.map((d) => d.disciplina_nombre), ['CrossFit', 'Open Box'],
    'las dos disciplinas se conservan');
eq(doble.celdasMap['10:00-11:00'][3].cupo_maximo, 20,
    'el cupo de la celda fusionada es el mayor con tope (la sala libre no le pone techo)');
const DOS_SIN_TOPE = DOBLE.map((f) => ({ ...f, cupo_maximo: null }));
eq(agruparGrilla(DOS_SIN_TOPE).celdasMap['10:00-11:00'][3].cupo_maximo, null,
    'si NINGUNA tiene tope, la celda sigue sin cupo');

console.log('D. franjasDelDia: lo que se ve en el celular');
const lunes = franjasDelDia(GRID, 0);
eq(lunes.map((f) => f.horaKey), ['07:00-08:00', '19:00-20:00'], 'las franjas del lunes van ordenadas por hora');
eq(lunes.map((f) => f.turno.label), ['AM', 'PM'], 'cada franja trae su turno');
eq(lunes[1].horaInicio, '19:00', 'la tarjeta muestra la hora de inicio');
eq(lunes[1].horaFin, '20:00', 'y la de fin');
eq(franjasDelDia(GRID, 1).map((f) => f.horaKey), ['10:00-11:00'], 'filtra por el día elegido');
eq(franjasDelDia(GRID, 2)[0].cupo_maximo, null, 'la tarjeta de acceso libre conserva el cupo NULL');
eq(franjasDelDia(GRID, 6), [], 'un día sin horarios devuelve lista vacía ("No hay horarios este día.")');
eq(franjasDelDia([], 0), [], 'sin horarios en todo el box tampoco revienta');
eq(franjasDelDia(DOBLE, 3).length, 1, 'mismo horario con dos disciplinas -> UNA tarjeta en el celular');
eq(franjasDelDia(DOBLE, 3)[0].disciplinas.length, 2, '... con las dos disciplinas adentro');
eq(franjasDelDia(DOBLE, 3)[0].disciplinas.map((d) => d.disciplina_nombre), ['CrossFit', 'Open Box'],
    '... igual que la celda del escritorio');

console.log('E. Día de HOY (calendario chileno) y celda vacía');
eq(indiceDiaHoy('2026-10-05'), 0, 'un lunes es índice 0');
eq(indiceDiaHoy('2026-10-11'), 6, 'un domingo es índice 6');
eq(indiceDiaHoy('2026-12-21'), 0, '2026-12-21 es lunes');
eq(indiceDiaHoy('no-es-fecha'), 0, 'una fecha ilegible cae a Lunes (siempre hay un día marcado)');
const HOY = hoyChileStr();
const jsHoy = new Date(`${HOY}T12:00:00Z`).getUTCDay();
eq(indiceDiaHoy(), (jsHoy + 6) % 7, 'sin argumento usa HOY en America/Santiago (utils/fecha)');

eq(etiquetaCeldaVacia(0, '10:00-11:00'), 'Agregar horario el Lunes a las 10:00', 'aria-label de la celda vacía');
eq(etiquetaCeldaVacia(2, '16:00-17:00'), 'Agregar horario el Miércoles a las 16:00', 'con otro día y otra hora');
eq(etiquetaCeldaVacia(6, '19:00-20:00'), 'Agregar horario el Domingo a las 19:00', 'y el domingo');

console.log('F. "Agregar disciplina" y prellenado del modal');
const CATALOGO = [
    { id: 1, nombre: 'CrossFit', activo: true },
    { id: 2, nombre: 'GAP', activo: true },
    { id: 3, nombre: 'Yoga', activo: false },
    { id: 4, nombre: 'Open Box', activo: true, es_open_box: true },
];
eq(disciplinasDisponibles(CATALOGO, { disciplinas: [{ disciplina_id: 1 }] }).map((d) => d.id), [2, 4],
    'las ya cargadas en la celda y las inactivas no se ofrecen');
eq(disciplinasDisponibles(CATALOGO, undefined).map((d) => d.id), [1, 2, 4],
    'una celda vacía ofrece todas las activas');
eq(disciplinasDisponibles(CATALOGO, { disciplinas: CATALOGO.map((d) => ({ disciplina_id: d.id })) }), [],
    'si ya están todas, la lista queda vacía (se esconde el botón)');
eq(disciplinasDisponibles(null, undefined), [], 'sin catálogo no rompe');
eq(primeraDisciplinaActiva(CATALOGO), 1, 'Nuevo horario arranca en la primera disciplina ACTIVA');
eq(primeraDisciplinaActiva([{ id: 9, activo: false }, { id: 5, activo: true }]), 5,
    'si la primera está inactiva, se salta');
eq(primeraDisciplinaActiva([{ id: 9, activo: false }]), '', 'sin ninguna activa queda vacío (el select pide elegir)');
eq(primeraDisciplinaActiva([]), '', 'sin catálogo tampoco');
eq(datosFormularioNuevo(), { disciplina_id: '', dia_semana: 0, hora_inicio: '10:00', hora_fin: '11:00', cupo_maximo: 20 },
    'por defecto: lunes de 10:00 a 11:00 y cupo 20');
eq(datosFormularioNuevo({ disciplinaId: 4, dia: 3, horaKey: '16:00-17:00' }),
    { disciplina_id: 4, dia_semana: 3, hora_inicio: '16:00', hora_fin: '17:00', cupo_maximo: 20 },
    'la celda vacía abre el modal con SU día y SU franja ya cargados');

console.log('G. Acordeón de la vista móvil (una franja abierta a la vez)');
eq(alternarFranja(null, 'a'), 'a', 'sin nada abierto -> abre la tocada');
eq(alternarFranja('a', 'a'), null, 'tocar la abierta la cierra (toggle)');
eq(alternarFranja('a', 'b'), 'b', 'tocar otra abre esa y cierra la anterior');
eq(franjaAbierta(alternarFranja('a', 'b'), 'a'), false, 'la anterior queda cerrada');
eq(franjaAbierta(null, 'a'), false, 'sin nada abierto ninguna lo está');


console.log('H. Guardas de fuente: pantalla de escritorio');
const PAGINA = leer('../src/pages/admin/Horarios.jsx');
const MOVIL = leer('../src/pages/admin/HorariosMovil.jsx');
const CSS = leer('../src/pages/admin/horariosMovil.css');
const PAGINA_CODIGO = sinComentarios(PAGINA);
const MOVIL_CODIGO = sinComentarios(MOVIL);

// Botón "Nuevo horario" arriba a la derecha del encabezado.
ok(PAGINA.includes('data-testid="btn-nuevo-horario"'), 'el encabezado tiene el botón "Nuevo horario"');
ok(/onClick=\{\(\) => openNew\(\)\}/.test(PAGINA), 'y abre el MISMO modal con los valores por defecto');
ok(PAGINA_CODIGO.includes('bg-orange-500'), 'con el naranja de los botones principales del admin');
ok(/Nuevo horario\s*<\/button>/.test(PAGINA), 'el botón dice "Nuevo horario"');

// Celda vacía: <button> accesible que abre el modal con día y franja.
ok(/if \(!cell\) \{[\s\S]{0,400}<button[\s\S]{0,300}type="button"/.test(PAGINA_CODIGO),
    'la celda vacía es un <button> (se toca con el teclado y el lector de pantalla)');
ok(PAGINA.includes('aria-label={etiquetaCeldaVacia(dia, horaKey)}'),
    'su aria-label es "Agregar horario el {Día} a las {hora}"');
ok(PAGINA.includes('onClick={() => onEmptyClick(horaKey, dia)}'), 'al tocarla avisa el día y la franja');
ok(PAGINA.includes('onEmptyClick={openNew}'), '... y eso abre el modal de "Nuevo horario"');
ok(PAGINA.includes('repeating-linear-gradient'), 'conserva el aspecto rayado de la celda vacía');
ok(PAGINA.includes('group-hover:opacity-100'), 'el "+" sólo aparece al pasar el cursor');

// Grid de escritorio + vista móvil.
ok(PAGINA.includes('md:hidden') && PAGINA.includes('hidden md:block'),
    'escritorio hidden md:block y móvil md:hidden');
ok(PAGINA.includes('data-testid="horarios-movil"'), 'el bloque móvil está identificado');
ok(PAGINA.includes('<HorariosMovil'), 'la pantalla monta el componente de la vista móvil');
ok(PAGINA.includes('min-w-[800px]'), 'el grid de escritorio conserva su ancho mínimo');
for (const prop of ['grid=', 'disciplinas=', 'getAvailableDisciplinas=', 'onCrear=', 'onNuevo=', 'onEditar=', 'onEliminar=']) {
    ok(PAGINA.includes(prop), `la pantalla pasa la prop ${prop.slice(0, -1)} a la vista móvil`);
}

// Se conserva el resto: expandir, editar, eliminar y "+ Agregar disciplina".
ok(PAGINA.includes('onCellClick={handleCellClick}'), 'la celda con horarios sigue abriendo el detalle');
ok(PAGINA.includes('+ Agregar disciplina a este horario'), 'sigue el "+ Agregar disciplina a este horario"');
ok(PAGINA.includes('guardar.mutateAsync({ id: editingId, payload })'),
    'el guardado sigue por useGuardarHorarioBase sin cambios');
ok(PAGINA.includes('eliminar.mutateAsync(objetivo.id)'),
    'y el borrado por useEliminarHorarioBase sin cambios');
ok(PAGINA.includes('useGuardarHorarioBase') && PAGINA.includes('useEliminarHorarioBase'),
    'los dos hooks siguen declarados');
ok(PAGINA.includes("cupo_maximo: disc.cupo_maximo ?? ''"), 'el cupo NULL (migración 066) se conserva al editar');
ok(PAGINA.includes('if (!esOpenBoxForm && cupo_maximo) payload.cupo_maximo = cupo_maximo;'),
    'y al crear: sin cupo no se manda el parámetro');

// Avisos en pantalla, sin ventanas del navegador.
ok(!/window\.confirm\s*\(/.test(PAGINA_CODIGO), 'ya no hay window.confirm');
ok(!/(^|[^\w.])alert\s*\(/m.test(PAGINA_CODIGO), 'ya no hay alert()');
ok(PAGINA.includes("import ModalBase from '../../components/ModalBase'"),
    'la confirmación usa el ModalBase del proyecto (el mismo del padrón)');
ok(PAGINA.includes('¿Eliminar este horario?'), 'el modal pregunta "¿Eliminar este horario?"');
ok(PAGINA.includes('data-testid="cancelar-eliminar-horario"')
    && PAGINA.includes('data-testid="confirmar-eliminar-horario"'),
    'con las dos salidas: Cancelar y Eliminar');
ok(PAGINA.includes('data-testid="horarios-error"')
    && PAGINA.includes('data-testid="horarios-error-formulario"'),
    'los errores se muestran en pantalla (borrado y formulario)');
ok(PAGINA.includes('CLASES_CAPA.confirmacion'), 'la confirmación va en la capa de confirmaciones');
ok(PAGINA.includes('max-w-[95vw]'), 'el modal ocupa el ancho del celular con máximo 95vw');
ok(PAGINA.includes('min-h-[44px]'), 'los botones del modal miden 44px');


console.log('I. Guardas de fuente: vista móvil');
ok(MOVIL.includes("import './horariosMovil.css'"), 'el componente trae su CSS scopeado');
ok(MOVIL.includes("from '../../utils/horariosGrid'"), 'usa las reglas puras compartidas');
ok(!MOVIL.includes('hooks/queries') && !/services\/api/.test(MOVIL) && !/(^|[^\w.$])api\s*\./m.test(MOVIL),
    'NO llama a la API: recibe los datos por props');
ok(!/useMutation|use[A-Z][A-Za-z]*Query\(/.test(MOVIL), 'no duplica hooks de datos');
ok(MOVIL.includes('franjasDelDia(grid, dia)'), 'ordena y filtra las franjas con la regla pura');
ok(MOVIL.includes('indiceDiaHoy(hoy)') && MOVIL.includes("aria-current={esHoy ? 'date' : undefined}"),
    'el día de HOY queda preseleccionado y marcado');
ok(MOVIL.includes('>Hoy</span>'), 'la marca de HOY es texto visible (no un icono)');
ok(MOVIL.includes('No hay horarios este día.'), 'día sin horarios: mensaje propio');
ok(MOVIL.includes('estiloChip(d.disciplina_nombre)'), 'los chips usan los MISMOS colores del escritorio');
ok(MOVIL.includes('esFijo(d.disciplina_nombre)'), 'y la etiqueta FIJO, la misma regla');
ok(MOVIL.includes('textoCupo(f.cupo_maximo)'), 'el cupo se lee "Cupo: 20" o "sin cupo (acceso libre)"');
ok(MOVIL.includes('getAvailableDisciplinas(f.horaKey, dia)'),
    '"Agregar disciplina" reutiliza getAvailableDisciplinas');
ok(MOVIL.includes('disponibles.length > 0 &&'), 'el botón se esconde si no queda ninguna disciplina');
ok(MOVIL.includes('+ Agregar disciplina a este horario'), 'con el mismo texto del escritorio');
ok(MOVIL.includes('aria-expanded={esAbierta}') && MOVIL.includes('aria-controls={'),
    'el acordeón se anuncia (aria-expanded + aria-controls)');
ok(MOVIL.includes('alternarFranja(prev, clave)'), 'una sola franja abierta a la vez');
ok(MOVIL.includes('data-testid="btn-nuevo-horario-movil"'), 'el botón "Nuevo horario" del celular');
ok(MOVIL.includes('onClick={() => onNuevo(dia)}'), '... abre el modal con el día elegido');
ok(!/window\.confirm|alert\s*\(/.test(MOVIL_CODIGO), 'el móvil tampoco usa ventanas del navegador');
ok(!MOVIL.includes('title='), 'sin title=: en el teléfono no hay hover');
ok(!/\bmd:(hidden|block|flex|grid|w-)/.test(MOVIL), 'el componente móvil no usa breakpoints md:');
ok(!/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u.test(MOVIL), 'sin emojis en la vista móvil');

console.log('K. Vista "Grilla completa" del celular (solo consulta)');
ok(MOVIL.includes('data-testid="btn-ver-grilla-completa"'), 'existe el botón "Ver grilla completa"');
ok(/<button[\s\S]{0,160}?data-testid="btn-ver-grilla-completa"[\s\S]{0,300}?>\s*<LayoutGrid[\s\S]{0,140}?Ver grilla completa\s*<\/button>/.test(MOVIL),
    'es un <button type="button"> con el icono LayoutGrid y el texto visible');
ok(MOVIL.includes("useState('dia')") && MOVIL.includes("vista === 'grilla'"),
    'la vista es estado local de HorariosMovil (dia | grilla), sin rutas nuevas');
ok(MOVIL.includes('diasVisibles(grid, hoyIdx)') && MOVIL.includes('dias.map((i) =>'),
    'la fila de días usa diasVisibles (ya no 7 botones fijos)');
ok(!MOVIL.includes('DIAS_CORTOS.map'), 'la fila de días ya no recorre los 7 días fijos');
ok(MOVIL.includes('data-testid="btn-nuevo-horario-movil"')
    && MOVIL.includes('className="ub-hor-pie"'),
    'el botón fijo "Nuevo horario" sigue en la vista por día');
const inicioGrillaComp = MOVIL.indexOf('const VistaGrillaCompleta');
const finGrillaComp = MOVIL.indexOf('const HorariosMovil', inicioGrillaComp);
ok(inicioGrillaComp >= 0 && finGrillaComp > inicioGrillaComp,
    'la grilla completa vive en su propio bloque de solo lectura');
const GRILLA = sinComentarios(MOVIL.slice(inicioGrillaComp, finGrillaComp));
ok(!/onEditar|onEliminar|onNuevo|onCrear/.test(GRILLA),
    'la grilla es SOLO LECTURA: sin onEditar/onEliminar/onNuevo/onCrear dentro del bloque');
ok(!GRILLA.includes('btn-nuevo-horario-movil') && !GRILLA.includes('ub-hor-pie'),
    'en la vista grilla NO se muestra el botón fijo "Nuevo horario"');
ok(GRILLA.includes('data-testid="btn-volver-grilla"')
    && GRILLA.includes('aria-label="Volver a Horarios"')
    && GRILLA.includes('onClick={onVolver}'),
    'la grilla tiene la flecha atrás (btn-volver-grilla) que vuelve a la vista por día');
ok(GRILLA.includes('Grilla completa') && GRILLA.includes('Toca un cuadro para ver las clases'),
    'encabezado: título y subtítulo');
ok(GRILLA.includes('agruparGrilla(grid)') && GRILLA.includes('44px repeat(')
    && GRILLA.includes('minmax(0, 1fr)'),
    'cuadro: columna de hora de 44px + una columna por día visible');
ok(GRILLA.includes('etiquetaCeldaGrilla(d, horaKey, disciplinas)')
    && GRILLA.includes('aria-pressed={activa}'),
    'cada celda es un botón con aria-label de día/hora/disciplinas y aria-pressed');
ok(GRILLA.includes('colorCelda(disciplinas[0].disciplina_nombre)') && GRILLA.includes('TEXTO_CELDA'),
    'la celda usa el color de la primera disciplina y texto con contraste');
ok(GRILLA.includes('abreviaturaDe(disc.disciplina_nombre)'), 'la celda muestra las abreviaturas');
ok(GRILLA.includes('abreviaturasDisciplinas(disciplinasGrilla)'),
    'las abreviaturas se calculan una vez sobre todas las disciplinas de la grilla');
ok(GRILLA.includes('className="ub-hor-leyenda"') && GRILLA.includes('Libre')
    && GRILLA.includes('ub-hor-leyenda-abrev'),
    'leyenda: color + "Abreviatura Nombre" por disciplina y "Libre"');
ok(GRILLA.includes('Toca un cuadro') && GRILLA.includes('Horario libre, sin clases.')
    && GRILLA.includes('textoCupo(disc.cupo_maximo ?? cellSel.cupo_maximo)'),
    'panel de detalle: estado inicial, celda libre y cupo por disciplina');
ok(GRILLA.includes('seleccionada') && GRILLA.includes('setSeleccion({ horaKey, dia: d })'),
    'al tocar una celda se resalta y se muestra su detalle');
ok(GRILLA.includes('Vista de consulta. Para crear o editar un horario, vuelve a la vista por día.'),
    'pie de consulta visible');
ok(MOVIL.includes('const volverAlDia = () => {')
    && /const volverAlDia = \(\) => \{[\s\S]{0,120}?setVista\('dia'\)/.test(MOVIL),
    'volver a la vista por día conserva el día elegido (no llama a setDia)');
// CSS de la grilla y del botón.
ok(/\.ub-hor \.ub-hor-ver-grilla\s*\{[^}]*height: 48px/.test(CSS),
    'el botón "Ver grilla completa" mide 48px de alto y ancho completo');
ok(/\.ub-hor \.ub-hor-volver\s*\{[^}]*width: 44px[^}]*height: 44px/s.test(CSS),
    'la flecha atrás es un cuadrado de 44px');
ok(/\.ub-hor \.ub-hor-grilla\s*\{[^}]*display: grid[^}]*gap: 4px/s.test(CSS)
    && !/\.ub-hor-grilla\s*\{[^}]*overflow-x/.test(CSS),
    'el cuadro es grid con gap 4px y sin scroll lateral');
ok(/\.ub-hor \.ub-hor-celda\s*\{[^}]*height: 46px/.test(CSS),
    'cada celda mide 46px de alto');
ok(/\.ub-hor \.ub-hor-celda\.seleccionada\s*\{[^}]*outline/.test(CSS),
    'la celda seleccionada se resalta con outline');
ok(/\.ub-hor button:focus-visible\s*\{[^}]*outline/.test(CSS),
    'foco visible en los botones de la vista móvil');

console.log('J. CSS de la vista móvil (scopeado y tocable)');
ok(CSS.includes('.ub-hor {') && /^\.ub-hor \./m.test(CSS), 'las reglas van scopeadas bajo .ub-hor');
ok(!/^\s*\.ub-admin\b/m.test(CSS), 'NO usa .ub-admin (apagaría los botones)');
ok(/\.ub-hor \.ub-hor-pie\s*\{[^}]*position: fixed/.test(CSS), 'el botón "Nuevo horario" va fijo abajo');
ok(/\.ub-hor \.ub-hor-nuevo\s*\{[^}]*height: 48px/.test(CSS), 'de 48px de alto y ancho completo');
ok(/\.ub-hor \.ub-hor-btn\s*\{[^}]*min-height: 44px/.test(CSS), 'Editar/Eliminar de 44px de alto');
ok(/\.ub-hor \.ub-hor-agregar\s*\{[^}]*min-height: 44px/.test(CSS), 'y "Agregar disciplina" también');
ok(/\.ub-hor \.ub-hor-dias\s*\{[^}]*overflow-x: auto/.test(CSS),
    'sólo la fila de días puede hacer scroll horizontal');
ok(/\.ub-hor \.ub-hor-lista\s*\{[^}]*\}/.test(CSS) && !/\.ub-hor-lista\s*\{[^}]*overflow-x/.test(CSS),
    'la lista de franjas no tiene scroll lateral');
ok(/\.ub-hor \{[\s\S]{0,300}padding: 12px 12px 88px/.test(CSS),
    'la vista deja aire abajo para que el botón fijo no tape la última tarjeta');
ok(/\.ub-hor \.ub-hor-dia\s*\{[^}]*min-height: 48px/.test(CSS), 'los días del celular son tocables (48px)');
ok(/\.ub-hor \.ub-hor-vacio/.test(CSS), 'el estado vacío tiene estilo propio');

if (fallos > 0) {
    console.log(`\n${fallos} chequeo(s) fallido(s)`);
    process.exit(1);
}
console.log('\nTodos los chequeos pasaron.');

