// Test aislado de la cancelación de una reserva (regla de 30 minutos) y del
// modal de confirmación. Ejecutar:  node scripts/test-cancelar-reserva.mjs
//
// Cubre:
//   * PARIDAD con `backend/shared/reglas_cancelacion.py` (mismos minutos y la
//     misma vigencia: si alguien cambia uno solo, este test lo caza);
//   * la regla pura (`utils/reglaCancelacion.js`): margen según la fecha, textos
//     EXACTOS del modal, clase ya empezada, plan ilimitado y reserva sin cargo;
//   * el contrato de fuente del modal (`ModalCancelarReserva.jsx`), de "Mis
//     Reservas" (sin `window.confirm` ni menciones a 6 horas) y del botón
//     "Cancelar reserva" del hero del inicio.
//
// El repo no usa React Testing Library: el comportamiento de UI se fija por
// helpers puros + contrato de fuente, como el resto de `scripts/test-*.mjs`.
import { readFileSync } from 'node:fs';
import {
    MINUTOS_LIMITE_ANTERIOR, MINUTOS_LIMITE_NUEVO, TEXTO_DEVUELVE_CLASE,
    TEXTO_FALTAN_30_MIN, TEXTO_SE_LIBERA_CUPO, TEXTO_YA_EMPEZO,
    VIGENCIA_REGLA_NUEVA, instanteClase, minutosLimite, situacionCancelacion,
} from '../src/utils/reglaCancelacion.js';

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
const reglasPy = leer('../../backend/shared/reglas_cancelacion.py');
const modalSrc = leer('../src/components/ModalCancelarReserva.jsx');
const modalBaseSrc = leer('../src/components/ModalBase.jsx');
const misReservasSrc = leer('../src/pages/alumno/MisReservas.jsx');
const inicioSrc = leer('../src/pages/alumno/InicioMobile.jsx');
const queriesSrc = leer('../src/hooks/queries.js');

let fallos = 0;
const eq = (obtenido, esperado, msg) => {
    const a = JSON.stringify(obtenido);
    const b = JSON.stringify(esperado);
    if (a === b) console.log('  PASS  ' + msg);
    else {
        fallos++;
        console.log(`  FAIL  ${msg}  (esperado: ${b} - obtenido: ${a})`);
    }
};
const ok = (cond, msg) => eq(Boolean(cond), true, msg);
const coincide = (fuente, patron, msg) => ok(patron.test(fuente), msg);
const noCoincide = (fuente, patron, msg) => ok(!patron.test(fuente), msg);

console.log('== 1. Paridad con backend/shared/reglas_cancelacion.py ==');
const pyMin = (nombre) => Number(
    new RegExp(`^${nombre}\\s*=\\s*(\\d+)`, 'm').exec(reglasPy)?.[1]);
eq(MINUTOS_LIMITE_NUEVO, pyMin('MINUTOS_LIMITE_NUEVO'), 'MINUTOS_LIMITE_NUEVO = 30 en los dos');
eq(MINUTOS_LIMITE_ANTERIOR, pyMin('MINUTOS_LIMITE_ANTERIOR'),
    'MINUTOS_LIMITE_ANTERIOR = 360 en los dos');
eq([MINUTOS_LIMITE_NUEVO, MINUTOS_LIMITE_ANTERIOR], [30, 360],
    'la regla nueva son 30 minutos y la anterior 6 horas');
const pyVig = /VIGENCIA_REGLA_NUEVA\s*=\s*datetime\((\d+),\s*(\d+),\s*(\d+),\s*(\d+),\s*(\d+),\s*tzinfo=TZ_CHILE\)/
    .exec(reglasPy);
ok(pyVig, 'el backend define la vigencia como datetime(2026, 12, 22, 0, 0, tzinfo=Chile)');
if (pyVig) {
    eq([pyVig[1], pyVig[2], pyVig[3], pyVig[4], pyVig[5]].map(Number),
        [2026, 12, 22, 0, 0], 'vigencia del backend: 2026-12-22 00:00 hora de Chile');
    // El Date de JS tiene que caer en ESE mismo día chileno a las 00:00.
    const partes = new Intl.DateTimeFormat('en-CA', {
        timeZone: 'America/Santiago', year: 'numeric', month: '2-digit',
        day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
    }).formatToParts(VIGENCIA_REGLA_NUEVA);
    const valor = (tipo) => partes.find((p) => p.type === tipo)?.value;
    eq([valor('year'), valor('month'), valor('day'), valor('hour'), valor('minute')],
        ['2026', '12', '22', '00', '00'],
        'VIGENCIA_REGLA_NUEVA cae en 2026-12-22 00:00 hora de Chile');
}

console.log('\n== 2. Minutos de margen según el momento ==');
eq(minutosLimite(new Date('2026-12-21T23:59:59-03:00')), 360,
    'un segundo antes de la vigencia rige la regla vieja (6 h)');
eq(minutosLimite(new Date('2026-12-22T00:00:00-03:00')), 30,
    'en la vigencia exacta rige la regla nueva (30 min)');
eq(minutosLimite(new Date('2027-03-01T12:00:00-03:00')), 30,
    'después de la vigencia rige la regla nueva');
eq(minutosLimite(null), 360, 'sin dato se conserva la regla anterior');

console.log('\n== 3. La clase se ubica en hora de CHILE ==');
eq(instanteClase('2026-12-22', '18:00').toISOString(), '2026-12-22T21:00:00.000Z',
    '18:00 en Chile (verano, UTC-3) = 21:00 UTC');
eq(instanteClase('2026-07-15', '18:00').toISOString(), '2026-07-15T22:00:00.000Z',
    '18:00 en Chile (invierno, UTC-4) = 22:00 UTC');
eq(instanteClase('', '18:00'), null, 'sin fecha no hay instante');

console.log('\n== 4. Textos del modal (regla nueva, ya vigente) ==');
const AHORA_NUEVO = new Date('2026-12-22T10:00:00-03:00');
const situ = (extra) => situacionCancelacion({
    claseFecha: '2026-12-22', horaInicio: '10:31', ahora: AHORA_NUEVO, ...extra,
});

const conMargen = situ();
eq(conMargen.devuelve, true, 'a 31 minutos la clase vuelve al plan');
eq(conMargen.texto, 'Si cancelas, la clase vuelve a tu plan.',
    'con devolución: el texto es el pedido');
eq(conMargen.texto, TEXTO_DEVUELVE_CLASE, 'el texto sale de la constante exportada');

const sinMargen = situ({ horaInicio: '10:20' });
eq(sinMargen.devuelve, false, 'a 20 minutos ya no se devuelve la clase');
eq(sinMargen.texto,
    'Faltan menos de 30 minutos para la clase. Si cancelas ahora, se te descontará la clase.',
    'sin devolución y faltan menos de 30 minutos: el texto es el pedido');
eq(sinMargen.texto, TEXTO_FALTAN_30_MIN, 'el texto sale de la constante exportada');

const empezada = situacionCancelacion({
    claseFecha: '2026-12-22', horaInicio: '09:50', ahora: AHORA_NUEVO,
});
eq(empezada.yaEmpezo, true, 'la clase ya empezó');
eq(empezada.devuelve, false, 'una clase empezada no devuelve la clase');
eq(empezada.texto, 'Esta clase ya empezó. Si cancelas, se te descontará la clase.',
    'clase ya empezada: el texto es el pedido');
eq(empezada.texto, TEXTO_YA_EMPEZO, 'el texto sale de la constante exportada');

const ilimitado = situ({ esIlimitado: true });
eq(ilimitado.devuelve, false, 'plan ilimitado: no hay clase que devolver');
eq(ilimitado.texto, 'Se liberará tu cupo.', 'plan ilimitado: el texto es el pedido');
eq(ilimitado.texto, TEXTO_SE_LIBERA_CUPO, 'el texto sale de la constante exportada');

const sinCargo = situ({ tokensGastados: 0 });
eq(sinCargo.devuelve, false, 'reserva sin cargo: no hay clase que devolver');
eq(sinCargo.texto, TEXTO_SE_LIBERA_CUPO, 'reserva sin cargo: se libera el cupo');

console.log('\n== 5. Antes de la vigencia sigue la regla de 6 horas ==');
const AHORA_VIEJO = new Date('2026-12-21T10:00:00-03:00');
const viejoConMargen = situacionCancelacion({
    claseFecha: '2026-12-21', horaInicio: '16:00', ahora: AHORA_VIEJO,
});
eq(viejoConMargen.limite, 360, 'antes de la vigencia el límite son 360 minutos');
eq(viejoConMargen.devuelve, true, 'a 6 horas de margen todavía se devuelve (regla vieja)');
const viejoSinMargen = situacionCancelacion({
    claseFecha: '2026-12-21', horaInicio: '12:00', ahora: AHORA_VIEJO,
});
eq(viejoSinMargen.devuelve, false, 'a 2 horas con la regla vieja no se devuelve');
coincide(viejoSinMargen.texto, /menos de 6 horas/, 'el aviso nombra las 6 horas');

console.log('\n== 6. ModalCancelarReserva: contrato de fuente ==');
coincide(modalSrc, /import ModalBase from '\.\/ModalBase'/,
    'usa el ModalBase compartido (dialog accesible, Escape y foco)');
coincide(modalBaseSrc, /role="dialog"/, 'ModalBase monta role="dialog"');
coincide(modalBaseSrc, /aria-modal="true"/, 'ModalBase marca aria-modal');
coincide(modalBaseSrc, /key !== 'Escape'/, 'ModalBase cierra con Escape');
coincide(modalSrc, /situacionCancelacion\(/, 'el aviso sale de la función compartida');
coincide(modalSrc, /\{situacion\.texto\}/, 'pinta el texto que calcula la regla');
coincide(modalSrc, /testId="modal-cancelar-reserva"/, 'testid del modal');
coincide(modalSrc, />\s*\n?\s*Mantener reserva\s*\n?\s*<\/button>/,
    'botón "Mantener reserva"');
coincide(modalSrc, /\{enviando \? 'Cancelando\.\.\.' : 'Cancelar reserva'\}/,
    'botón "Cancelar reserva"');
coincide(modalSrc, /focoInicialRef=\{mantenerRef\}/,
    'el foco arranca en la opción segura (Mantener reserva)');
noCoincide(modalSrc, /window\.confirm\(/, 'sin window.confirm');
noCoincide(modalSrc, /6 horas/, 'el modal no habla de 6 horas');

console.log('\n== 7. Mis Reservas y el hero del inicio usan LO MISMO ==');
noCoincide(misReservasSrc, /window\.confirm\(/, 'Mis Reservas ya no usa window.confirm');
noCoincide(misReservasSrc, /6 horas/, 'Mis Reservas ya no menciona las 6 horas');
coincide(misReservasSrc, /import ModalCancelarReserva from '\.\.\/\.\.\/components\/ModalCancelarReserva'/,
    'Mis Reservas usa el modal compartido');
coincide(misReservasSrc, /<ModalCancelarReserva/, 'Mis Reservas monta el modal');
coincide(misReservasSrc, /pedirCancelacion\(reserva\)/,
    'el botón "Cancelar" abre el modal en vez de confirmar directo');
coincide(misReservasSrc, /useMembresiaActiva\(\)/,
    'lee el plan vigente para saber si es ilimitado');
coincide(inicioSrc, /import ModalCancelarReserva from '\.\.\/\.\.\/components\/ModalCancelarReserva'/,
    'el inicio usa el mismo modal');
coincide(inicioSrc, /data-testid="btn-cancelar-reserva-hoy"/,
    'botón "Cancelar reserva" en el hero');
coincide(inicioSrc, /\{estadoHoy === 'reservada' && reservaHoy && \(/,
    'el botón aparece sólo con la reserva confirmada');
coincide(inicioSrc, />\s*\n?\s*Cancelar reserva\s*\n?\s*<\/button>/,
    'el botón dice "Cancelar reserva" (texto, sin icono)');
coincide(inicioSrc, /<ModalCancelarReserva[\s\S]*esIlimitado=\{ilimitado\}/,
    'el hero pasa si el plan es ilimitado');
coincide(queriesSrc, /api\.delete\(`\/api\/v1\/reservas\/\$\{reservaId\}`\)/,
    'useCancelarReserva sigue llamando al DELETE de la reserva');

console.log(`\n${fallos === 0 ? 'OK' : 'FALLAS'}: ${fallos} fallo(s)`);
process.exit(fallos === 0 ? 0 : 1);

