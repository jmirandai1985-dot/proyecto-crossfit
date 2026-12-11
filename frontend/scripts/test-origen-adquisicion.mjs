// Test aislado de las reglas de ORIGEN DE ADQUISICIÓN (frontend puro, sin navegador).
//   node scripts/test-origen-adquisicion.mjs   (`npm run test:origen`)
//
// Prueba el parseo del link de la landing y la normalización que viaja al backend
// (el backend las vuelve a validar). Espejo de `tests/test_origen_adquisicion.py`.
import {
    normalizarOrigenParam, normalizarCampana, normalizarCodigo,
    extraerParametrosLanding, enlaceInvitacion,
} from '../src/utils/origenAdquisicion.js';

let fallos = 0;
const eq = (obt, esp, msg) => {
    if (JSON.stringify(obt) === JSON.stringify(esp)) {
        console.log('  PASS  ' + msg);
    } else {
        fallos++;
        console.log(`  FAIL  ${msg}  (esperado ${JSON.stringify(esp)} · obtenido ${JSON.stringify(obt)})`);
    }
};
// URLSearchParams falso: `.get()` devuelve el valor o null.
const sp = (map) => ({ get: (k) => (k in map ? map[k] : null) });

console.log('== ?origen (lista blanca) ==');
eq(normalizarOrigenParam('Instagram'), 'instagram', 'sin distinguir mayúsculas');
eq(normalizarOrigenParam('  facebook '), 'facebook', 'recorta espacios');
eq(normalizarOrigenParam('tiktok'), null, 'fuera de la lista -> null');
eq(normalizarOrigenParam(''), null, 'vacío -> null');
eq(normalizarOrigenParam(null), null, 'null -> null');

console.log('== campana (regex + minúsculas) ==');
eq(normalizarCampana('Promo-Diciembre'), 'promo-diciembre', 'minúsculas');
eq(normalizarCampana(' promo_2026 '), 'promo_2026', 'acepta _ y dígitos');
eq(normalizarCampana('con espacio'), null, 'espacio -> null');
eq(normalizarCampana('con!signo'), null, 'símbolo -> null');
eq(normalizarCampana('a'.repeat(60)), 'a'.repeat(60), '60 caracteres ok');
eq(normalizarCampana('a'.repeat(61)), null, '> 60 -> null');

console.log('== código de referido ==');
eq(normalizarCodigo('  rr eyes 503 '), 'RREYES503', 'mayúsculas y sin espacios');
eq(normalizarCodigo(''), '', 'vacío -> ""');

console.log('== extraer de la URL ==');
eq(extraerParametrosLanding(sp({ inv: 'tok123', ref: ' rreyes503 ', origen: 'Instagram', campana: 'PROMO-X' })),
    { inv: 'tok123', ref: 'RREYES503', origen: 'instagram', campana: 'promo-x' },
    'normaliza inv/ref/origen/campana');
eq(extraerParametrosLanding(sp({})),
    { inv: '', ref: '', origen: null, campana: null }, 'sin parámetros');

console.log('== enlace de invitación ==');
eq(enlaceInvitacion('rreyes503', 'https://box.cl'),
    'https://box.cl/landing?ref=RREYES503', 'origin + ref');
eq(enlaceInvitacion('rreyes503', 'https://box.cl/'),
    'https://box.cl/landing?ref=RREYES503', 'sin doble slash');
eq(enlaceInvitacion('', 'https://box.cl'), '', 'sin código -> ""');

console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);
