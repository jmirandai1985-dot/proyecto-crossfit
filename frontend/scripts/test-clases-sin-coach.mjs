// Test aislado del aviso "N clases de hoy sin coach" y de su panel de asignación.
//   Ejecutar:  node scripts/test-clases-sin-coach.mjs
//
// Sin navegador ni red. Cubre:
//   1. Las funciones PURAS de `utils/asistenciaDia.js`: solape de horarios, coaches LIBRES
//      a la hora de la clase (activo, sin otra clase que se solape, contiguas sí), coach
//      inactivo excluido, orden con la disciplina primero y las filas iguales al contador.
//   2. Guardas de fuente: el aviso del Dashboard y del Inicio móvil ABRE el panel (ya no
//      navega a /admin/asistencia), los dos usan `sinCoach`, el panel usa
//      `useAsignarCoachClase` y la misma regla, y comparte `OpcionCoach` con Asistencia.
import { readFileSync } from 'node:fs';
import {
    clasesSinCoach, coachOcupadoEnClase, coachesLibresParaClase, horaInicioCorta,
    horariosSeSolapan, rangoHorario, sinCoach, sinCoachPorCubrir,
} from '../src/utils/asistenciaDia.js';

let fallos = 0;
const eq = (obtenido, esperado, msg) => {
    const a = JSON.stringify(obtenido);
    const b = JSON.stringify(esperado);
    if (a === b) console.log('  PASS  ' + msg);
    else {
        fallos++;
        console.log(`  FAIL  ${msg}  (esperado: ${b} · obtenido: ${a})`);
    }
};
const ok = (cond, msg) => eq(Boolean(cond), true, msg);

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
const dash = leer('../src/pages/admin/Dashboard.jsx');
const movil = leer('../src/pages/admin/InicioMobileAdmin.jsx');
const panel = leer('../src/components/dashboard/PanelClasesSinCoach.jsx');
const tarjetaAsistencia = leer('../src/components/asistencia/TarjetaClaseAsistencia.jsx');
const opcion = leer('../src/components/asistencia/OpcionCoach.jsx');
const modal = leer('../src/components/asistencia/ModalAsignarCoach.jsx');
const util = leer('../src/utils/asistenciaDia.js');
const EMOJI = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
const VARIATION_SELECTOR = /\u{FE0F}/u;
const VOSEO = /\b(querés|podés|tenés|sabés|preferís|elegí|vení|hacé|andá|mirá|fijate|acordate|contame|decime|vos)\b/i;

// Trozo de fuente entre dos marcas (para revisar sólo la fila del aviso).
const entre = (fuente, desde, hasta) => {
    const a = fuente.indexOf(desde);
    const b = fuente.indexOf(hasta, a + 1);
    return a >= 0 && b > a ? fuente.slice(a, b) : '';
};

const COACHES = [
    { id: 1, nombre: 'Ana', estado: 'activo' },
    { id: 2, nombre: 'Beto', estado: 'activo' },
    { id: 3, nombre: 'Caro', estado: 'baja' },
    { id: 6, nombre: 'Fran', activo: true },
];
const RELACIONES = [
    { coach_id: 1, disciplina_id: 10, activo: true },
    { coach_id: 6, disciplina_id: 10, activo: true },
    { coach_id: 2, disciplina_id: 20, activo: true },
];
// Clase sin coach que exige coach (la que se quiere cubrir).
const CLASE = {
    id: 100, hora_inicio: '09:00:00', hora_fin: '10:00:00',
    disciplina_id: 10, disciplina_nombre: 'Funcional', requiere_coach: true, coach: null,
};
const conCoach = (id, coach, extra = {}) => ({
    id, hora_inicio: '09:00:00', hora_fin: '10:00:00',
    disciplina_id: 20, disciplina_nombre: 'Musculacion', requiere_coach: true, coach, ...extra,
});
const libres = (clases, clase = CLASE) => coachesLibresParaClase(clase, clases, COACHES, RELACIONES)
    .map((coach) => coach.id);

console.log('1. Solape de horarios');
eq(horariosSeSolapan(
    { hora_inicio: '09:00:00', hora_fin: '10:00:00' },
    { hora_inicio: '09:30:00', hora_fin: '10:30:00' },
), true, 'solape parcial -> se solapan');
eq(horariosSeSolapan(
    { hora_inicio: '10:00:00', hora_fin: '11:00:00' },
    { hora_inicio: '09:00:00', hora_fin: '10:00:00' },
), false, 'contiguas (10:00 empieza cuando la otra termina) -> NO se solapan');
eq(horariosSeSolapan(
    { hora_inicio: '11:00:00', hora_fin: '12:00:00' },
    { hora_inicio: '09:00:00', hora_fin: '10:00:00' },
), false, 'clases en horas distintas -> NO se solapan');
eq(horariosSeSolapan({ hora_inicio: '09:00:00', hora_fin: '10:00:00' }, {}), false,
    'sin horario no se inventa solape');

console.log('\n2. Coaches libres para una clase (función pura)');
eq(libres([CLASE]), [1, 6, 2], 'sin clases encima: activos, disciplina (1, 6) primero y luego el otro (2)');
eq(libres([CLASE, conCoach(101, 'Ana')]), [6, 2],
    'Ana está en otra clase a la misma hora -> no está libre');
eq(libres([CLASE, conCoach(101, 'Ana', { hora_inicio: '09:30:00', hora_fin: '10:30:00' })]), [6, 2],
    'solape parcial con Ana -> no está libre');
eq(libres([CLASE, conCoach(101, 'Ana', { hora_inicio: '10:00:00', hora_fin: '11:00:00' })]), [1, 6, 2],
    'clase CONTIGUA con Ana (10:00) -> Ana sigue libre');
eq(libres([CLASE, conCoach(101, 'Ana', { hora_inicio: '08:00:00', hora_fin: '09:00:00' })]), [1, 6, 2],
    'clase anterior que termina justo a las 9 -> Ana sigue libre');
eq(libres([CLASE]).includes(3), false, 'coach inactivo (estado baja) queda excluido');
eq(libres([CLASE, conCoach(101, 'Ana', { coach_id: 1 })]), [6, 2],
    'la ocupación también se detecta por coach_id cuando la fila lo trae');
eq(libres([CLASE, conCoach(101, 'Caro')]), [1, 6, 2],
    'una clase de un coach de baja no ocupa a nadie activo');
eq(libres([CLASE, conCoach(101, null)]), [1, 6, 2],
    'una clase sin coach no ocupa a nadie');
eq(libres([CLASE, conCoach(101, 'Ana', { disciplina_nombre: 'Open Box', requiere_coach: false })]), [6, 2],
    'ocupa igual aunque la otra clase no exija coach (es su horario)');
eq(coachOcupadoEnClase(CLASE, COACHES[0], [CLASE], COACHES), false,
    'la propia clase no se cuenta como ocupación');
eq(coachesLibresParaClase(CLASE, [CLASE], COACHES), coachesLibresParaClase(CLASE, [CLASE], COACHES, []),
    'sin relaciones el orden es el del padrón (la disciplina no cambia a nadie de lugar)');
eq(coachesLibresParaClase(null, [CLASE], COACHES, RELACIONES), [], 'sin clase no lista a nadie');

console.log('\n3. Filas del panel = número del aviso (misma regla)');
const hoy = [
    { id: 3, hora_inicio: '18:00:00', hora_fin: '19:00:00', disciplina_id: 20, requiere_coach: true, coach: null, estado: 'proxima' },
    { id: 1, hora_inicio: '07:00:00', hora_fin: '08:00:00', disciplina_id: 10, requiere_coach: false, coach: null, estado: 'realizada' },
    { id: 2, hora_inicio: '09:00:00', hora_fin: '10:00:00', disciplina_id: 10, requiere_coach: true, coach: null, estado: 'en_curso' },
    { id: 4, hora_inicio: '09:00:00', hora_fin: '10:00:00', disciplina_id: 10, requiere_coach: true, coach: 'Ana', estado: 'en_curso' },
    // Terminada y sin coach: YA no es trabajo pendiente -> no cuenta ni aparece en el panel.
    { id: 5, hora_inicio: '06:00:00', hora_fin: '07:00:00', disciplina_id: 10, requiere_coach: true, coach: null, estado: 'realizada' },
];
eq(clasesSinCoach(hoy).map((c) => c.id), [2, 3],
    'sólo las que exigen coach, no lo tienen y todavía se pueden cubrir, por hora de inicio');
eq(clasesSinCoach(hoy).length, hoy.filter(sinCoachPorCubrir).length,
    'la cantidad de filas es exactamente la del contador del aviso (sin terminadas)');
eq(sinCoach(hoy.find((c) => c.id === 5)), true,
    'la clase terminada sin coach SIGUE siendo "sin coach" para la pantalla Asistencia');
eq(sinCoachPorCubrir(hoy.find((c) => c.id === 5)), false,
    'pero NO cuenta para el aviso ni para el panel (está realizada)');
eq(clasesSinCoach([{ ...CLASE, id: 90, estado: 'realizada' }]), [],
    'una clase realizada sin coach no aparece en el panel');
eq(clasesSinCoach([{ ...CLASE, id: 91, estado: 'en_curso' }]).map((c) => c.id), [91],
    'una clase en curso sin coach sí aparece');
eq(clasesSinCoach([{ ...CLASE, id: 92, estado: 'proxima' }]).map((c) => c.id), [92],
    'una clase por venir sin coach sí aparece');
eq(clasesSinCoach([{ ...CLASE, id: 93 }]).map((c) => c.id), [93],
    'sin estado (backend viejo) la clase sigue contando');
eq(clasesSinCoach([]), [], 'sin clases del día no hay filas');
eq(rangoHorario(CLASE), '09:00 – 10:00', 'cada fila muestra hora de inicio a fin');
eq(rangoHorario({}), '', 'sin hora no inventa texto');
eq(horaInicioCorta(CLASE), '09:00', 'hora corta para la confirmación');
ok(!VOSEO.test(util), 'el util no usa voseo');

console.log('\n4. El aviso ABRE el panel (ya no navega a Asistencia)');
const filaDash = entre(dash, 'testid="aviso-clases-sin-coach"', '</FilaAtencion>');
ok(filaDash.length > 0, 'existe la fila del aviso en el Dashboard');
ok(filaDash.includes('onClick={() => setPanelSinCoach(true)}'), 'escritorio: el aviso abre el panel');
ok(!filaDash.includes('/admin/asistencia'), 'escritorio: el aviso ya no navega a /admin/asistencia');
ok(dash.includes('clasesDia.filter(sinCoachPorCubrir).length'),
    'escritorio: el contador usa la MISMA regla del panel (sin terminadas)');
ok(/<PanelClasesSinCoach[\s\S]{0,200}?clases={clasesDia}/.test(dash),
    'escritorio: monta el panel con las clases del día ya cargadas');
const filaMovil = entre(movil, 'data-testid="aviso-clases-sin-coach-movil"', '</button>');
ok(filaMovil.length > 0, 'existe la fila del aviso en el Inicio móvil');
ok(filaMovil.includes('onClick={() => setPanelSinCoach(true)}'), 'celular: el aviso abre el panel');
ok(!filaMovil.includes('/admin/asistencia'), 'celular: el aviso ya no navega a /admin/asistencia');
ok(filaMovil.includes('aria-label='), 'celular: el aviso es un botón con nombre accesible');
ok(movil.includes('clases.filter(sinCoachPorCubrir).length'),
    'celular: el contador usa la MISMA regla del panel (sin terminadas)');
ok(/<PanelClasesSinCoach[\s\S]{0,200}?clases={clases}/.test(movil),
    'celular: monta el panel con las clases del día ya cargadas');
ok(/className="ub-capa-entrega md:hidden">\s*<PanelClasesSinCoach/.test(movil),
    'celular: el panel va por portal fuera de .ub-admin (el reset de button no le borra los colores)');

console.log('\n5. El panel: misma regla, PUT parcial, accesibilidad y errores');
ok(panel.includes('clasesSinCoach(clases)'),
    'las filas salen de clasesSinCoach (regla sinCoachPorCubrir, sin terminadas)');
ok(util.includes('export const sinCoachPorCubrir = (clase) => sinCoach(clase) && !esClaseTerminada(clase);'),
    'una sola definición de "sin coach por cubrir" en el util (usa esClaseTerminada)');
ok(util.includes('.filter(sinCoachPorCubrir)'),
    'clasesSinCoach filtra con esa única regla');
ok(util.includes('export const sinCoach = (clase) => Boolean(clase?.requiere_coach) && !clase?.coach;'),
    'sinCoach sigue existiendo sin mirar el estado (la usa la pantalla Asistencia)');
ok(tarjetaAsistencia.includes('sinCoach(clase)')
    && !tarjetaAsistencia.includes('sinCoachPorCubrir'),
'la tarjeta "Sin coach" de Asistencia NO cambió: sigue con sinCoach (también en terminadas)');
ok(!dash.includes('filter(sinCoach).length') && !movil.includes('filter(sinCoach).length'),
    'los contadores del aviso ya no usan la regla con terminadas');
ok(panel.includes('coachesLibresParaClase(clase, clases, coaches, relaciones)'),
    'los coaches por clase salen de la función pura (libres a esa hora)');
ok(panel.includes("useUsuariosPorRol('coach')"), 'reutiliza el padrón de coaches');
ok(panel.includes('useCoachDisciplinas()'), 'reutiliza las relaciones coach-disciplina');
ok(panel.includes('useAsignarCoachClase()'), 'asigna con el hook del PUT parcial');
ok(panel.includes('modoEmergencia: cobertura'), 'cobertura viaja como modo_emergencia');
ok(panel.includes('Este coach no es de esta disciplina. Quedará registrado como cobertura.'),
    'aviso previo de cobertura (mismo texto que el modal de Asistencia)');
ok(panel.includes('`Asignar a ${enConfirmacion.nombre} en ${clase.disciplina_nombre'),
    'confirmación corta "Asignar a X en Disciplina HH:MM"');
ok(panel.includes('e?.response?.data?.detail ||'), 'muestra el detail de la API si rechaza');
ok(panel.includes("data-testid=\"panel-sin-coach-error\"") && panel.includes('role="alert"'),
    'el error se muestra dentro del panel, sin cerrarlo');
ok(panel.includes('Todas las clases de hoy tienen coach'), 'estado vacío pedido');
ok(panel.includes('Sin coaches libres a esta hora'), 'fila sin coaches libres pedida');
ok(panel.includes('Otros coaches'), 'separador "Otros coaches"');
ok(panel.includes('role="dialog"') && panel.includes('aria-modal="true"')
    && panel.includes('aria-label="Clases de hoy sin coach"'),
'dialog con nombre accesible');
ok(panel.includes("evento.key === 'Escape'"), 'cierra con Escape');
ok(panel.includes('cerrarRef.current?.focus()'), 'foco inicial al abrir');
ok(panel.includes('data-testid="panel-sin-coach-cerrar"') && panel.includes('Cerrar'),
    'botón "Cerrar"');
ok(panel.includes('min-h-11'), 'objetivos táctiles de al menos 44 px');
ok(panel.includes('flex items-end justify-center') && panel.includes('sm:items-center'),
    'hoja inferior en celular y modal centrado en escritorio');
ok(!panel.includes('navigate('), 'el panel no navega a ninguna pantalla');
ok(!panel.includes('<ModalAsignarCoach'), 'es un panel propio (no abre la hoja de una sola clase)');

console.log('\n6. OpcionCoach compartido, sin duplicar, y sin emojis ni voseo');
ok(opcion.includes('const OpcionCoach = ('), 'existe el botón de coach compartido');
ok(opcion.includes('min-h-11'), 'el botón compartido mantiene los 44 px');
ok(modal.includes("import OpcionCoach from './OpcionCoach';"), 'Asistencia usa el compartido');
ok(!modal.includes('const OpcionCoach = ('), 'Asistencia no tiene una segunda copia');
ok(panel.includes("import OpcionCoach from '../asistencia/OpcionCoach';"), 'el panel usa el mismo');
// La variante `suave` es OPCIONAL: sin la prop, el botón conserva sus clases de siempre.
ok(opcion.includes("const suave = variante === 'suave';"),
    'OpcionCoach tiene una variante opcional (no obligatoria)');
ok(opcion.includes("'text-sm font-semibold'"),
    'sin variante: la letra del botón es la de siempre (text-sm font-semibold)');
ok(opcion.includes("'border-zinc-700 bg-zinc-950 text-zinc-200 hover:border-zinc-500'"),
    'sin variante: el borde del botón es el de siempre (border-zinc-700)');
ok(opcion.includes("'text-[13px] font-medium'") && opcion.includes("'border-zinc-800 bg-zinc-950 text-zinc-200 hover:border-zinc-600'"),
    'variante="suave": letra más chica/normal y borde más tenue');
ok(opcion.includes("? 'border-orange-500 bg-orange-500/10 text-orange-200'"),
    '"Elegido" se mantiene igual en las dos variantes');
ok(panel.includes('variante="suave"'), 'el panel pide la variante suave para sus coaches');
ok(!modal.includes('variante'), 'la hoja de Asistencia NO usa la variante (queda igual que hoy)');
for (const [nombre, fuente] of [['panel', panel], ['OpcionCoach', opcion],
    ['aviso escritorio', filaDash], ['aviso celular', filaMovil]]) {
    ok(!EMOJI.test(fuente) && !VARIATION_SELECTOR.test(fuente), `${nombre} sin emojis`);
    ok(!VOSEO.test(fuente), `${nombre} sin voseo`);
}
ok(!panel.includes('serviceWorker') && !dash.includes('serviceWorker')
    && !movil.includes('serviceWorker'),
'no se agregó aviso de versión nueva del service worker');

console.log('\n7. Estilo del encabezado de cada clase (disciplina y horario destacados)');
// La tarjeta: mismo testid, sin padding propio (el padding pasa a encabezado y cuerpo).
ok(panel.includes('className="overflow-hidden rounded-xl border border-zinc-800 bg-zinc-950"'),
    'la tarjeta de la clase agrega overflow-hidden y ya no lleva p-3 en el <li>');
ok(!panel.includes('border-zinc-800 bg-zinc-950 p-3'),
    'el padding de la tarjeta se movió a las dos zonas internas');
// Encabezado: borde izquierdo naranja + fondo un paso más claro que el cuerpo.
ok(panel.includes('border-l-4 border-orange-500 bg-zinc-900 p-3'),
    'encabezado con borde izquierdo naranja de 4 px, fondo bg-zinc-900 y padding de 12 px');
ok(/flex items-center justify-between gap-2 border-l-4 border-orange-500 bg-zinc-900 p-3/.test(panel),
    'el encabezado es un flex con la disciplina a la izquierda y la hora a la derecha');
// Nombre de la disciplina: etiqueta naranja sólida, blanca y en negrita. Los nombres largos
// (por ejemplo "Levantamiento Olimpico") NO se cortan con "...": bajan a dos líneas completas.
ok(panel.includes('min-w-0 break-words rounded-lg bg-orange-600 px-2.5 py-1.5 text-base font-bold leading-tight text-white'),
    'la disciplina va en una etiqueta naranja con texto blanco, min-w-0 + break-words y leading-tight');
ok(!panel.includes('truncate') && !panel.includes('whitespace-nowrap'),
    'el nombre de la disciplina ya no se corta con "..." ni se fuerza a una sola línea');
ok(/<span className="min-w-0 break-words [\s\S]{0,200}?\{\s*clase\.disciplina_nombre \|\| 'Clase'\s*\}/.test(panel),
    'el nombre completo de la disciplina vive en la etiqueta que puede envolver (sin recortar el dato)');
// Horario: pastilla a la derecha del MISMO encabezado, que no se achica, con reloj naranja.
ok(panel.includes('shrink-0 items-center gap-1.5 rounded-lg border border-zinc-500 bg-zinc-950 px-2.5 py-1.5 text-[15px] font-semibold tabular-nums text-zinc-100'),
    'la hora va en una pastilla shrink-0 (no la empuja el nombre) con borde y fondo propios');
ok(panel.includes("import { Clock } from 'lucide-react';")
    && panel.includes('<Clock className="h-[18px] w-[18px] text-orange-400" aria-hidden="true" />'),
'la pastilla lleva el reloj naranja de 18 px (icono del proyecto, aria-hidden)');
ok(panel.includes('{rangoHorario(clase)}'),
    'el horario sigue saliendo de rangoHorario (mismo formato "18:00 - 19:00")');
// Cuerpo: padding de 12 px con sangría a la izquierda para los coaches.
ok(panel.includes('space-y-2 p-3 pl-6'),
    'el cuerpo tiene padding de 12 px y sangría a la izquierda (pl-6)');
ok(panel.includes('data-testid={`sin-coach-clase-${clase.id}`}'),
    'la tarjeta conserva su data-testid');
ok(panel.includes('data-testid={`sin-coach-confirmar-${clase.id}`}')
    && panel.includes('data-testid={`sin-coach-sin-libres-${clase.id}`}'),
'la confirmación y el aviso de "sin coaches libres" conservan su data-testid');


console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);

