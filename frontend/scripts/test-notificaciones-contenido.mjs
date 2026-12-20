// Test aislado del visor de contenido de los correos enviados (/admin/notificaciones).
//   Ejecutar:  node scripts/test-notificaciones-contenido.mjs
//
// Cubre:
//   1. reglas puras de `src/utils/notificacionesEnviadas.js` (contenido nulo de
//      filas anteriores a la migración 104, etiquetas de estado);
//   2. el contrato de la pantalla: la fila abre el modal, pide el contenido al
//      endpoint solo lectura, muestra el cuerpo en iframe sandbox + srcdoc (nunca
//      dangerouslySetInnerHTML) y avisa "Contenido no disponible" si es null.
import { readFileSync } from 'node:fs';
import {
    MENSAJE_CONTENIDO_NO_DISPONIBLE, MENSAJE_CONTENIDO_SENSIBLE,
    esContenidoSensible, etiquetaEstadoNotificacion,
    tieneContenidoNotificacion,
} from '../src/utils/notificacionesEnviadas.js';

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
const ok = (cond, msg) => eq(Boolean(cond), true, msg);
const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');

console.log('== 1. Contenido disponible vs fila anterior (null) ==');
eq(tieneContenidoNotificacion({ contenido_disponible: true, cuerpo_html: '<p>hola</p>' }), true,
    'fila nueva con cuerpo -> hay contenido');
eq(tieneContenidoNotificacion({ asunto: null, cuerpo_html: null, contenido_disponible: false }), false,
    'fila anterior a la migración 104 -> sin contenido');
eq(tieneContenidoNotificacion({ contenido_disponible: true, cuerpo_html: '   ' }), false,
    'cuerpo vacío -> sin contenido');
eq(tieneContenidoNotificacion({ contenido_disponible: false, cuerpo_html: '<p>x</p>' }), false,
    'si el backend dice que no está disponible, manda el backend');
eq(tieneContenidoNotificacion(null), false, 'null no rompe');
eq(tieneContenidoNotificacion(undefined), false, 'undefined no rompe');
ok(MENSAJE_CONTENIDO_NO_DISPONIBLE.startsWith('Contenido no disponible:'),
    'el mensaje empieza con "Contenido no disponible:"');
ok(MENSAJE_CONTENIDO_NO_DISPONIBLE.includes('antes de que el sistema guardara su contenido'),
    'el mensaje explica que el correo es anterior al guardado');
ok(!/[\u{1F300}-\u{1FAFF}]/u.test(MENSAJE_CONTENIDO_NO_DISPONIBLE),
    'el mensaje no lleva emojis');

console.log('\n== 1b. Correo sensible (credenciales/token): solo asunto y aviso ==');
eq(esContenidoSensible({ motivo: 'sensible' }), true, 'motivo sensible -> es contenido sensible');
eq(esContenidoSensible({ motivo: 'sin_contenido' }), false,
    'fila legacy sin contenido NO es sensible');
eq(esContenidoSensible({}), false, 'sin motivo no es sensible');
eq(esContenidoSensible(null), false, 'null no rompe');
eq(tieneContenidoNotificacion({
    contenido_disponible: false, cuerpo_html: null, motivo: 'sensible',
}), false, 'sensible nunca se muestra como cuerpo HTML');
eq(MENSAJE_CONTENIDO_SENSIBLE,
    'Este correo contiene datos de acceso y no se guarda su contenido.',
    'el aviso sensible tiene el texto acordado');
ok(!/[\u{1F300}-\u{1FAFF}]/u.test(MENSAJE_CONTENIDO_SENSIBLE),
    'el aviso sensible no lleva emojis');
ok(MENSAJE_CONTENIDO_SENSIBLE !== MENSAJE_CONTENIDO_NO_DISPONIBLE,
    'el aviso sensible es distinto del aviso de filas anteriores');

console.log('\n== 2. Etiqueta de estado ==');
eq(etiquetaEstadoNotificacion('enviado'), 'Enviado', 'enviado');
eq(etiquetaEstadoNotificacion('fallido'), 'Fallido', 'fallido');
eq(etiquetaEstadoNotificacion('simulado'), 'Simulado (modo prueba)', 'simulado (EMAIL_MODO=noop)');
eq(etiquetaEstadoNotificacion(null), 'Sin estado', 'sin estado no rompe');

console.log('\n== 3. Pantalla de Notificaciones: modal con el correo tal como salió ==');
const pagina = leer('../src/pages/admin/Notificaciones.jsx');
ok(pagina.includes('api.get(\n                `/api/v1/notificaciones-enviadas/${item.id}/contenido`)')
    || pagina.includes('/api/v1/notificaciones-enviadas/${item.id}/contenido'),
    'pide el contenido al endpoint solo lectura por id');
ok(pagina.includes('onRowClick={(row) => abrirCorreo(row)}'),
    'tocar una notificación abre la ventana del correo');
ok(pagina.includes('sandbox=""') && pagina.includes('srcDoc={correoAbierto.data.cuerpo_html}'),
    'el cuerpo se muestra en iframe sandbox con srcdoc');
ok(!pagina.includes('dangerouslySetInnerHTML'),
    'nunca se usa dangerouslySetInnerHTML');
ok(pagina.includes('tieneContenidoNotificacion(correoAbierto.data)')
    && pagina.includes('{MENSAJE_CONTENIDO_NO_DISPONIBLE}'),
    'contenido nulo -> muestra el aviso de "Contenido no disponible"');
ok(pagina.includes('esContenidoSensible(correoAbierto.data)')
    && pagina.includes('{MENSAJE_CONTENIDO_SENSIBLE}'),
    'correo sensible -> muestra el asunto y el aviso de datos de acceso');
ok(pagina.includes('data-testid="contenido-sensible"')
    && pagina.includes('data-testid="contenido-no-disponible"')
    && pagina.includes('data-testid="iframe-correo-notificacion"'),
    'anclas de test para el aviso sensible, el aviso legacy y el iframe');
ok(pagina.includes('Destinatario: ') && pagina.includes('Fecha: ') && pagina.includes('Estado: '),
    'la ventana muestra destinatario, fecha/estado');
ok(pagina.includes('data-testid="asunto-correo-notificacion"')
    && pagina.includes('Asunto'),
    'la ventana muestra el asunto');
ok(pagina.includes('data-testid={`ver-correo-${row.id}`}') && pagina.includes('Ver correo'),
    'botón explícito "Ver correo" en la fila (además del clic en la fila)');
const bloqueModal = pagina.slice(pagina.indexOf('data-testid="modal-correo-notificacion"'));
ok(bloqueModal.length > 0 && !/[\u{1F300}-\u{1FAFF}]/u.test(bloqueModal),
    'la ventana nueva no usa emojis');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);
