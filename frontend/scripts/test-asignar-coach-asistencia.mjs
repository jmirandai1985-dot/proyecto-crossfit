// Test aislado de "Asignar coach" desde la pantalla Asistencia del admin.
//   Ejecutar:  node scripts/test-asignar-coach-asistencia.mjs
//
// Sin navegador ni red: prueba las funciones PURAS del filtro coach↔disciplina
// (`src/utils/asistenciaDia.js`) y hace guards de FUENTE sobre la tarjeta, la pantalla de
// Asistencia, la hoja/modal "Asignar coach" y el hook del PUT parcial.
import { readFileSync } from 'node:fs';
import {
    coachActivo, coachesActivos, coachesDeDisciplina, disciplinasPorCoach, esCoberturaCoach,
    otrosCoaches,
} from '../src/utils/asistenciaDia.js';

let fallos = 0;
const eq = (obtenido, esperado, msg) => {
    if (JSON.stringify(obtenido) === JSON.stringify(esperado)) {
        console.log('  PASS  ' + msg);
    } else {
        fallos++;
        console.log(`  FAIL  ${msg}  (esperado: ${JSON.stringify(esperado)} · obtenido: ${JSON.stringify(obtenido)})`);
    }
};
const ok = (cond, msg) => eq(Boolean(cond), true, msg);
const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
const entre = (texto, inicio, fin) => {
    const i = texto.indexOf(inicio);
    if (i < 0) return '';
    const j = texto.indexOf(fin, i + inicio.length);
    return j < 0 ? texto.slice(i) : texto.slice(i, j);
};

// ── 1. Funciones puras: coaches activos, disciplina y "otros" ───────────────
console.log('1. Filtro de coaches por disciplina (funciones puras)');
const COACHES = [
    { id: 1, nombre: 'Ana', estado: 'activo' },
    { id: 2, nombre: 'Beto', estado: 'activo' },
    { id: 3, nombre: 'Caro', estado: 'baja' },
    { id: 4, nombre: 'Dani', estado: 'pendiente_activacion' },
    { id: 5, nombre: 'Ema' },                        // sin estado ni activo -> no activo
    { id: 6, nombre: 'Fran', activo: true },
    { id: 7, nombre: 'Gon', activo: false },
];
const RELACIONES = [
    { coach_id: 1, disciplina_id: 10, activo: true },
    { coach_id: 2, disciplina_id: 20, activo: true },
    { coach_id: 3, disciplina_id: 10, activo: true },   // coach no activo -> fuera
    { coach_id: 5, disciplina_id: 10, activo: false },  // relación inactiva
    { coach_id: 6, disciplina_id: 10, activo: true },
];
eq(coachActivo({ estado: 'activo' }), true, 'estado activo -> coach activo');
eq(coachActivo({ estado: 'baja' }), false, 'estado baja -> no activo');
eq(coachActivo({ activo: true }), true, 'sin estado y activo=true -> activo');
eq(coachActivo({}), false, 'sin estado ni activo -> no activo');
eq(coachesActivos(COACHES).map((c) => c.id), [1, 2, 6], 'sólo coaches activos del box');
eq(disciplinasPorCoach(RELACIONES)[5], undefined, 'relación inactiva no entra al mapa');
eq(disciplinasPorCoach(RELACIONES)[1], ['10'], 'relación activa -> disciplina en texto');
eq(coachesDeDisciplina(COACHES, RELACIONES, 10).map((c) => c.id), [1, 6],
    'lista por defecto: activos con relación ACTIVA a la disciplina (10)');
eq(coachesDeDisciplina(COACHES, RELACIONES, '10').map((c) => c.id), [1, 6],
    'acepta el id de disciplina como texto');
eq(coachesDeDisciplina(COACHES, RELACIONES, 99).map((c) => c.id), [],
    'disciplina sin coaches -> lista vacía');
eq(coachesDeDisciplina(COACHES, RELACIONES, null), [],
    'clase sin disciplina -> lista vacía (los demás van en "otros")');
eq(otrosCoaches(COACHES, RELACIONES, 10).map((c) => c.id), [2],
    '"Ver otros coaches": resto de los ACTIVOS del box (sin los de la disciplina)');
eq(esCoberturaCoach(1, COACHES, RELACIONES, 10), false, 'coach de la disciplina no es cobertura');
eq(esCoberturaCoach(2, COACHES, RELACIONES, 10), true, 'coach de otra disciplina es cobertura');
eq(esCoberturaCoach(5, COACHES, RELACIONES, 10), true, 'coach sin relación vigente es cobertura');
eq(esCoberturaCoach(null, COACHES, RELACIONES, 10), false, 'sin selección no hay cobertura');

// ── 2. Tarjeta: botón sólo para admin, etiqueta para coach, touch 44px ──────
console.log('\n2. Tarjeta de clase: botón sólo admin, etiqueta para el resto');
const TARJETA = leer('../src/components/asistencia/TarjetaClaseAsistencia.jsx');
ok(TARJETA.includes('puedeAsignarCoach = false, onAsignarCoach = null'),
    'la tarjeta recibe el permiso y el callback (por defecto NO habilitado)');
ok(TARJETA.includes('const asignarCoach = puedeAsignarCoach && Boolean(onAsignarCoach);'),
    'sólo con permiso Y callback la insignia es botón');
const bloqueBoton = entre(TARJETA, 'sinCoach(clase) && (asignarCoach ? (', ') : (');
ok(bloqueBoton.includes('<button') && bloqueBoton.includes('type="button"'),
    'para el admin, "Sin coach" es un <button>');
ok(bloqueBoton.includes('min-h-11'), 'alto táctil mínimo 44 px (min-h-11)');
ok(bloqueBoton.includes('evento.stopPropagation()'),
    'tocarla NO abre/cierra la tarjeta (stopPropagation)');
ok(bloqueBoton.includes('onAsignarCoach(clase)'), 'abre la hoja "Asignar coach" con la clase');
const bloqueEtiqueta = entre(TARJETA, ') : (', '))}');
ok(bloqueEtiqueta.includes('<span') && !bloqueEtiqueta.includes('<button'),
    'para coach u otro rol sigue siendo la etiqueta de siempre');
ok(TARJETA.includes('role="button"') && TARJETA.includes('evento.target !== evento.currentTarget'),
    'el encabezado no anida <button> en <button> y la tecla no choca con la insignia');
ok(TARJETA.includes('Coach: {clase.coach}'), 'muestra el nombre del coach cuando ya tiene');
ok(TARJETA.includes('data-testid={`coach-clase-${clase.id}`}'),
    'el nombre del coach tiene su data-testid');

// ── 3. Pantalla Asistencia: sólo admin habilita la asignación ────────────────
console.log('\n3. Pantalla Asistencia: admin habilita, coach no');
const PANTALLA = leer('../src/pages/admin/Asistencia.jsx');
ok(PANTALLA.includes('const { rol } = useAuth();'), 'lee el rol de la sesión');
ok(PANTALLA.includes("const esAdmin = rol === 'administrador' || rol === 'admin';"),
    'admin/administrador es admin');
ok(PANTALLA.includes('puedeAsignarCoach: esAdmin'), 'pasa el permiso a la tarjeta');
ok(PANTALLA.includes('onAsignarCoach: esAdmin ? setClaseAsignarCoach : null'),
    'sólo el admin conecta el callback (coach/otro rol no)');
ok(PANTALLA.includes('<ModalAsignarCoach'), 'monta la hoja "Asignar coach"');
ok(PANTALLA.includes("avisar('Coach asignado')"), 'al terminar avisa "Coach asignado"');

// ── 4. Hoja/modal "Asignar coach": disciplina, otros, cobertura, errores ─────
console.log('\n4. Hoja/modal "Asignar coach"');
const MODAL = leer('../src/components/asistencia/ModalAsignarCoach.jsx');
ok(MODAL.includes("useUsuariosPorRol('coach')"), 'reutiliza el padrón de coaches existente');
ok(MODAL.includes('useCoachDisciplinas()'), 'reutiliza las relaciones coach-disciplina');
ok(MODAL.includes('useAsignarCoachClase()'), 'usa el hook del PUT parcial');
ok(MODAL.includes('coachesDeDisciplina(coaches, relaciones, disciplinaId)'),
    'la lista por defecto filtra por la disciplina de la clase');
ok(MODAL.includes('otrosCoaches(coaches, relaciones, disciplinaId)'),
    '"Ver otros coaches" muestra el resto de los activos');
ok(MODAL.includes('esCoberturaCoach(seleccionado, coaches, relaciones, disciplinaId)'),
    'detecta si el elegido es de otra disciplina');
ok(MODAL.includes('modoEmergencia: cobertura'), 'asigna la cobertura con modo_emergencia');
ok(MODAL.includes('Esta disciplina no tiene coaches asignados'),
    'estado vacío de la disciplina');
ok(MODAL.includes('Ver otros coaches'), 'el enlace/botón "Ver otros coaches" está siempre');
ok(MODAL.includes('Este coach no es de esta disciplina. Quedará registrado como cobertura.'),
    'aviso de cobertura antes de confirmar');
ok(MODAL.includes("asignar.isPending ? 'Asignando…' : 'Asignar'"),
    'la acción se llama "Asignar"');
ok(MODAL.includes('e?.response?.data?.detail ||'), 'muestra el mensaje de error de la API');
ok(MODAL.includes('flex items-end justify-center') && MODAL.includes('sm:items-center'),
    'hoja inferior en celular y modal centrado en escritorio');
ok(MODAL.includes('min-h-11'), 'controles con alto táctil de al menos 44 px');

// ── 5. Hook: PUT parcial `{ coach_id }` e invalidación de queries ────────────
console.log('\n5. Hook useAsignarCoachClase (PUT parcial + refresco)');
const QUERIES = leer('../src/hooks/queries.js');
const hook = entre(QUERIES, 'export function useAsignarCoachClase()', '\nexport function');
ok(hook.includes('api.put(') && hook.includes('`/api/v1/clases/${claseId}`'),
    'llama al PUT /api/v1/clases/{id}');
ok(hook.includes('{ coach_id: coachId }'), 'manda SÓLO { coach_id } (PUT parcial)');
ok(hook.includes('modo_emergencia: true'), 'cobertura viaja como ?modo_emergencia=true');
ok(hook.includes("qc.invalidateQueries({ queryKey: ['clases'] })"),
    'invalida las clases (modal/listados)');
ok(hook.includes("qc.invalidateQueries({ queryKey: ['asistencia'] })"),
    'invalida la asistencia del día (tarjeta, Dashboard e Inicio móvil)');

// ── 6. El aviso del Dashboard abre el panel (ya no navega a Asistencia) ──────
console.log('\n6. Avatares del Dashboard: el aviso abre el panel de clases sin coach');
const DASH = leer('../src/pages/admin/Dashboard.jsx');
const MOVIL = leer('../src/pages/admin/InicioMobileAdmin.jsx');
const avisoEscritorio = entre(DASH, 'testid="aviso-clases-sin-coach"', '</FilaAtencion>');
const avisoMovil = entre(MOVIL, 'data-testid="aviso-clases-sin-coach-movil"', '</button>');
ok(avisoEscritorio.includes('onClick={() => setPanelSinCoach(true)}'),
    'aviso escritorio abre el panel de clases sin coach');
ok(!avisoEscritorio.includes('/admin/asistencia'),
    'aviso escritorio ya no navega a /admin/asistencia');
ok(avisoMovil.includes('onClick={() => setPanelSinCoach(true)}'),
    'aviso móvil abre el panel de clases sin coach');
ok(!avisoMovil.includes('/admin/asistencia'),
    'aviso móvil ya no navega a /admin/asistencia');
ok(DASH.includes('<PanelClasesSinCoach') && MOVIL.includes('<PanelClasesSinCoach'),
    'las dos pantallas montan el panel (el aviso tiene a dónde abrir)');

// ── 7. Sin emojis en lo nuevo ────────────────────────────────────────────────
console.log('\n7. Sin emojis en la UI nueva');
const EMOJI = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
ok(!EMOJI.test(MODAL) && !EMOJI.test(TARJETA) && !EMOJI.test(PANTALLA),
    'tarjeta, pantalla y modal sin emojis');
ok(!EMOJI.test(hook), 'hook sin emojis');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);
