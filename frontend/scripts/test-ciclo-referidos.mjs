// Test aislado de la tarjeta "Tu ciclo de referidos" (Invita y gana).
//   Ejecutar:  node scripts/test-ciclo-referidos.mjs
//
// Cubre la lógica PURA del contador (`src/utils/cicloReferidos.js`) y una guarda
// de FUENTE sobre `src/pages/alumno/InvitaYGana.jsx`: la pantalla ya no puede
// volver al crédito por referido ni a la "promoción mensual", no puede escribir
// el porcentaje a mano (lo lee de la API) y el contador tiene que ser accesible.
import { readFileSync } from 'node:fs';
import {
    MAX_SEGMENTOS, escalonAlcanzado, metaDelCiclo, partesFaltan,
    resumenCicloReferidos, textoFaltan, textoMeta, textoPaso4, tramosDeEscalera,
} from '../src/utils/cicloReferidos.js';

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');

let fallos = 0;
const ok = (cond, msg) => {
    if (cond) {
        console.log('  PASS  ' + msg);
    } else {
        fallos++;
        console.log('  FAIL  ' + msg);
    }
};

const ESCALERA_UNO = [
    { id: 10, umbral_referidos: 3, premio_texto: '1 mes gratis (30 días)' },
];
const ESCALERA_TRES = [
    { id: 1, umbral_referidos: 1, premio_texto: '10 % de descuento extra' },
    { id: 2, umbral_referidos: 2, premio_texto: '7 días gratis' },
    { id: 3, umbral_referidos: 3, premio_texto: '1 mes gratis (30 días)' },
];

const resumen = ({ referidos, escalera = ESCALERA_UNO,
    porcentajeInvitador = 20, programaActivo = true }) => resumenCicloReferidos({
    referidos, escalera, porcentajeInvitador, programaActivo,
});

console.log('== 1. Escalera de UN tramo (hoy: 3 = mes gratis) ==');
const r0 = resumen({ referidos: 0 });
ok(r0.meta === 3, 'con 0 referidos la meta es el tramo (3)');
ok(r0.estado === 'neutro', '0 referidos: recuadro neutro');
ok(r0.premio === null && r0.premioAlcanzado === false, '0 referidos: sin premio');
ok(r0.faltan === 3, '0 referidos: faltan 3');
ok(r0.llenos === 0, '0 referidos: barra vacía');
ok(r0.segmentos === 3 && r0.segmentada === true, 'barra de 3 segmentos');

const r1 = resumen({ referidos: 1 });
ok(r1.meta === 3, '1 referido: la meta sigue en el tramo');
ok(r1.estado === 'asegurado', '1 referido: recuadro "ya aseguras" el %');
ok(r1.faltan === 2 && r1.llenos === 1, '1 referido: faltan 2 y hay 1 segmento lleno');
ok(r1.siguiente?.id === 10, '1 referido: el siguiente escalón es el tramo');

const r2 = resumen({ referidos: 2 });
ok(r2.estado === 'asegurado', '2 referidos: sigue asegurado el % (no hay tramo)');
ok(r2.faltan === 1, '2 referidos: falta 1');
ok(textoFaltan(r2.faltan, '1 mes gratis (30 días)')
    === 'Te falta 1 referido para ganar: 1 mes gratis (30 días).',
    '2 referidos: singular en la línea de lo que falta');

const r3 = resumen({ referidos: 3 });
ok(r3.estado === 'premio', '3 referidos: recuadro de premio alcanzado');
ok(r3.premio?.id === 10 && r3.premioAlcanzado === true, '3 referidos: premio del tramo');
ok(r3.meta === 3 && r3.llenos === 3 && r3.faltan === 0, '3 de 3 (barra completa)');

const r5 = resumen({ referidos: 5 });
ok(r5.meta === 3, '5 referidos: la meta es el tramo más alto');
ok(r5.premio?.id === 10 && r5.estado === 'premio', '5 referidos: premio alcanzado');
ok(r5.llenos === 3, '5 referidos: la barra no se pasa de la meta');
ok(r5.referidos === 5, '5 referidos: el valor REAL no se toca (lo usan los cálculos)');
ok(r5.referidosMostrados === 3, '5 referidos con meta 3: el contador muestra 3 de 3');
ok(r3.referidosMostrados === 3 && r2.referidosMostrados === 2
    && r0.referidosMostrados === 0, 'el contador visible nunca supera la meta');

console.log('== 2. Escalera de VARIOS tramos (1 / 2 / 3) ==');
const v0 = resumen({ referidos: 0, escalera: ESCALERA_TRES });
ok(v0.meta === 1 && v0.faltan === 1, '0 referidos: meta 1 y falta 1');
ok(v0.estado === 'neutro', '0 referidos: neutro');

const v1 = resumen({ referidos: 1, escalera: ESCALERA_TRES });
ok(v1.premio?.id === 1 && v1.estado === 'premio', '1 referido: alcanza el tramo 1');
ok(v1.meta === 2 && v1.siguiente?.id === 2, '1 referido: la meta pasa al tramo 2');

const v2 = resumen({ referidos: 2, escalera: ESCALERA_TRES });
ok(v2.premio?.id === 2 && v2.meta === 3, '2 referidos: premio tramo 2 y meta 3');

const v3 = resumen({ referidos: 3, escalera: ESCALERA_TRES });
ok(v3.premio?.id === 3 && v3.siguiente === null, '3 referidos: premio mayor y sin siguiente');
ok(v3.meta === 3, '3 referidos: la meta es el tramo más alto');

const v5 = resumen({ referidos: 5, escalera: ESCALERA_TRES });
ok(v5.premio?.id === 3 && v5.llenos === 3, '5 referidos: gana el tramo más alto');

console.log('== 3. Consuelo apagado (porcentaje 0 o programa inactivo) ==');
ok(resumen({ referidos: 0, porcentajeInvitador: 0 }).estado === 'oculto',
    'N=0 con % 0: sin recuadro');
ok(resumen({ referidos: 2, porcentajeInvitador: 0 }).estado === 'oculto',
    'N=2 con % 0: sin recuadro de consuelo');
ok(resumen({ referidos: 3, porcentajeInvitador: 0 }).estado === 'oculto',
    'premio alcanzado con % 0: tampoco hay recuadro');
ok(resumen({ referidos: 2, programaActivo: false }).estado === 'oculto',
    'programa inactivo: sin recuadro, aunque haya referidos');
ok(resumen({ referidos: 2, porcentajeInvitador: -5 }).estado === 'oculto',
    'un porcentaje negativo no habilita el consuelo');

console.log('== 4. Textos y bordes ==');
ok(textoFaltan(1, '7 días gratis') === 'Te falta 1 referido para ganar: 7 días gratis.',
    'singular de la línea de lo que falta');
ok(textoFaltan(2, '7 días gratis') === 'Te faltan 2 referidos para ganar: 7 días gratis.',
    'plural de la línea de lo que falta');
ok(textoFaltan(0, 'x') === '', 'sin faltantes no hay línea');
ok(partesFaltan(1).verbo === 'falta' && partesFaltan(1).sustantivo === 'referido',
    'partes en singular');
ok(partesFaltan(4).verbo === 'faltan' && partesFaltan(4).sustantivo === 'referidos',
    'partes en plural');
ok(textoMeta(1) === 'de 1 referido', 'meta 1: denominador en singular');
ok(textoMeta(3) === 'de 3 referidos', 'meta 3: denominador en plural');

const vacia = resumen({ referidos: 1, escalera: [] });
ok(vacia.meta === 0 && vacia.estado === 'oculto' && vacia.segmentos === 0,
    'sin escalera: no hay meta ni recuadro');
ok(vacia.referidosMostrados === 1,
    'sin escalera: el contador muestra los referidos reales sin romper');
ok(metaDelCiclo(0, []) === 0, 'metaDelCiclo sin escalera = 0');
ok(escalonAlcanzado(3, []) === null, 'escalonAlcanzado sin escalera = null');
ok(tramosDeEscalera([
    { umbral_referidos: '3' }, { umbral_referidos: 1 }, { umbral_referidos: 0 },
]).map((t) => t.umbral_referidos).join(',') === '1,3',
    'normaliza, descarta umbral 0 y ordena');
ok(MAX_SEGMENTOS === 6, 'el tope de segmentos es 6');

const seis = resumen({ referidos: 2, escalera: [
    { id: 1, umbral_referidos: 6, premio_texto: 'premio' },
] });
ok(seis.meta === 6 && seis.segmentada === true && seis.segmentos === 6,
    'meta 6: 6 segmentos');
const siete = resumen({ referidos: 2, escalera: [
    { id: 1, umbral_referidos: 7, premio_texto: 'premio' },
] });
ok(siete.meta === 7 && siete.segmentada === false,
    'meta 7: barra continua (no segmentada)');

console.log('== 4b. Paso 4 de "Cómo funciona": el texto sigue a la API ==');
const ESCALERA_DOS = [
    { id: 20, umbral_referidos: 2, premio_texto: '7 días gratis' },
];
const paso4Meta3 = textoPaso4(resumen({ referidos: 0 }));
ok(paso4Meta3.includes('si llegaste a 3 referidos convertidos'),
    'meta 3: el texto usa la meta que entrega la API');
ok(paso4Meta3.includes('ganas 1 mes gratis (30 días)'),
    'meta 3: el premio sale de la escalera (premio_texto)');
ok(paso4Meta3.includes('Con al menos 1 referido, recibes igual un descuento en tu siguiente ciclo.'),
    'menciona el descuento con al menos 1 referido');
const paso4Meta2 = textoPaso4(resumen({ referidos: 0, escalera: ESCALERA_DOS }));
ok(paso4Meta2.includes('si llegaste a 2 referidos convertidos'),
    'meta 2: el texto cambia solo al bajar la meta');
ok(paso4Meta2.includes('ganas 7 días gratis'),
    'meta 2: toma el premio del tramo correspondiente');
ok(!paso4Meta2.includes('3 referidos convertidos'),
    'meta 2: no arrastra la meta anterior');
const paso4SinEscalera = textoPaso4(resumen({ referidos: 0, escalera: [] }));
ok(!paso4SinEscalera.includes('referidos convertidos')
    && !paso4SinEscalera.includes('ganas '),
    'sin escalera (meta 0): versión genérica sin meta ni premio');
ok(paso4SinEscalera.includes('recibes igual un descuento en tu siguiente ciclo'),
    'sin escalera: conserva la regla del descuento con 1 referido');
ok(textoPaso4(null) === paso4SinEscalera,
    'sin resumen: no rompe y usa la versión genérica');

console.log('== 5. Fuente de InvitaYGana.jsx ==');
const fuente = leer('../src/pages/alumno/InvitaYGana.jsx');
ok(!/Promoción Mensual/i.test(fuente), 'ya no menciona la Promoción Mensual');
ok(!/Crédito por Referido/i.test(fuente), 'ya no menciona el Crédito por Referido');
ok(!/[\p{Extended_Pictographic}]/u.test(fuente), 'la pantalla no tiene emojis');
ok(fuente.includes('role="progressbar"'), 'la barra declara role="progressbar"');
for (const atributo of ['aria-valuenow', 'aria-valuemin', 'aria-valuemax',
    'aria-valuetext']) {
    ok(fuente.includes(atributo), `la barra expone ${atributo}`);
}
ok(fuente.includes('aria-label="Referidos de tu ciclo"'),
    'la barra tiene aria-label propio');
ok(fuente.includes('porcentaje_descuento_invitador'),
    'el % del invitador se lee de la API (no se escribe fijo)');
ok(!/\b20\s*%/.test(fuente), 'no hay un 20 % escrito a mano');
ok(fuente.includes('cajaAsegurado &&'), 'el recuadro se condiciona al estado');
ok(fuente.includes('Con 1 referido ya ganas'), 'texto del estado neutro');
ok(fuente.includes('Ya aseguras'), 'texto del estado asegurado');
ok(fuente.includes('Alcanzaste el premio mayor'), 'texto del premio alcanzado');
ok(fuente.includes('Se entrega un solo premio por ciclo'),
    'nota de un solo premio por ciclo');
ok(fuente.includes('sumas un referido en tu ciclo'), 'paso 3 de "Cómo funciona"');
const util = leer('../src/utils/cicloReferidos.js');
ok(fuente.includes('textoPaso4(resumen)') && fuente.includes('Se aplica solo en tu siguiente ciclo.'),
    'paso 4 de "Cómo funciona" usa el texto dinámico');
ok(util.includes('Al cerrar tu ciclo recibes automáticamente un solo premio')
    && util.includes('referidos convertidos'),
    'el util arma el paso 4 con la meta y el premio de la API');
ok(!fuente.includes('3 referidos') && !fuente.includes('2 referidos'),
    'el paso 4 no escribe "3 referidos" ni "2 referidos" a mano');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);
