// Test aislado del modal "Publicar WOD" + carga del archivo semanal (Bloque D).
//   Ejecutar:  node scripts/test-publicar-wod.mjs   (npm run test:publicar-wod)
//
// POR QUÉ EXISTE: el modal publica entrenamientos para TODA la semana (y avisos con fecha)
// reusando endpoints que ya estaban en producción. Sus piezas:
//   1. "Aplicar a" usa el `clase_ids` de batch-create: [esta clase] sólo en "este horario";
//      "todo el día" y "la semana" van SIN `clase_ids` (todas las clases de cada fecha);
//   2. la semana es LUNES→DOMINGO y sale del util compartido (`utils/fecha.semanaEnCurso`);
//   3. el aviso del día reusa el aviso rápido del coach (mismo endpoint), no uno nuevo;
//   4. el archivo se previsualiza (no escribe) y sólo "Programar semana" publica;
//   5. el backend que lo recibe es del coach, valida la disciplina y guarda la semana +
//      los avisos en UNA transacción.
import { readFileSync, existsSync } from 'node:fs';

const leer = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
const MODAL = leer('../src/components/ModalPublicarWod.jsx');
const FECHA = leer('../src/utils/fecha.js');
const HOOKS = leer('../src/hooks/queries.js');
const WODS_API = leer('../../backend/app/api/v1/wods.py');
const CLASES_API = leer('../../backend/app/api/v1/clases.py');
const SERVICIO = leer('../../backend/app/services/wod_semana.py');
const AVISOS = leer('../../backend/app/services/avisos_marketing.py');

let fallos = 0;
const eq = (obtenido, esperado, msg) => {
    if (obtenido === esperado) {
        console.log('  PASS  ' + msg);
    } else {
        fallos++;
        console.log(`  FAIL  ${msg}  (esperado: ${esperado} · obtenido: ${obtenido})`);
    }
};
const ok = (cond, msg) => eq(Boolean(cond), true, msg);

console.log('== 1. Formulario manual: reusa batch-create y su alcance ==');
ok(/useCrearWodsBatch/.test(MODAL) && /crearBatch\.mutateAsync\(\{[\s\S]*params: \{ disciplina_id/
    .test(MODAL), 'publica con POST /wods/batch-create (el endpoint de Gestión de Clases)');
// Bloque 1: los horarios elegidos son los que viajan como `clase_ids` (una clase por dia);
// "Todos los horarios" omite la clave a proposito (el backend vincula todas las clases).
ok(MODAL.includes('if (planPublicacion.claseIds) body.clase_ids = planPublicacion.claseIds;'),
    'los horarios elegidos = solo esas clases (`clase_ids`); "todos" va sin el');
ok(MODAL.includes('wods: planPublicacion.fechas.map((fecha) => ({'),
    'un WOD por cada dia que se va a publicar (los que marca la grilla)');
ok(MODAL.includes('contenidoMetconDesdeFormulario(form, bloques)')
    && /fuerza_habilidad: \(form\?\.musculacion \|\| ''\)\.trim\(\) \|\| null/.test(
        leer('../src/utils/formulariosWod.js'))
    && /wod_principal: \(form\?\.wod_descripcion \|\| ''\)\.trim\(\)/.test(
        leer('../src/utils/formulariosWod.js')),
    'musculación → fuerza_habilidad y descripción → wod_principal (builder COMPARTIDO)');
ok(/'publicado'/.test(MODAL), 'el WOD sale publicado (se ve el día que le toca)');

console.log('== 2. La semana sale del util compartido (lunes→domingo) ==');
ok(/import \{[^}]*\bsemanaEnCurso\b[^}]*\} from '\.\.\/utils\/fecha'/.test(MODAL),
    'el modal no calcula fechas: usa `utils/fecha.semanaEnCurso`');
ok(/export function semanaEnCurso/.test(FECHA) && /lunes→domingo/.test(FECHA),
    'el util documenta y aplica la regla lunes→domingo');

console.log('== 3. El aviso es el MISMO del aviso rápido ==');
ok(/usePublicarAvisoRapido/.test(MODAL) && /avisoRapido\.mutateAsync\(/.test(MODAL),
    'publica el aviso por POST /marketing/aviso-rapido (sin endpoint nuevo)');
ok(/Aviso que verán los alumnos hoy/.test(MODAL),
    'el campo dice "hoy" (el aviso rápido es del día, también con "la semana")');

console.log('== 4. El archivo: vista previa primero, programar después ==');
ok(/accept="\.xlsx"/.test(MODAL), 'sólo acepta .xlsx');
ok(/usePrevisualizarSemana/.test(MODAL) && /useProgramarSemana/.test(MODAL),
    'usa la vista previa y el programar (dos pasos, como el mockup)');
ok(/data-testid="previa-semana"/.test(MODAL) && /data-testid="programar-semana"/.test(MODAL),
    'la vista previa y el botón "Programar semana" están');
ok(/data-testid="errores-archivo"/.test(MODAL), 'los errores del archivo se muestran');
ok(/Cancelar y volver al formulario manual/.test(MODAL), 'se puede volver al formulario manual');
ok(/fecha \| calentamiento \| musculacion \| wod_nombre \| wod_tipo \| wod_descripcion \| aviso/
    .test(MODAL), 'la ayuda muestra el ORDEN exacto de las columnas');

console.log('== 5. Hooks: los endpoints correctos ==');
ok(/api\.post\('\/api\/v1\/wods\/semana-archivo', datos/.test(HOOKS)
    && /multipart\/form-data/.test(HOOKS), 'la vista previa sube el .xlsx como multipart');
ok(/api\.post\(\s*'\/api\/v1\/wods\/programar-semana'/.test(HOOKS), 'el programar usa su endpoint');
ok(/qc\.invalidateQueries\(\{ queryKey: \['marketing'\] \}\)/.test(HOOKS),
    'programar la semana refresca también el carrusel de avisos del alumno');

console.log('== 6. Backend: endpoints, permisos y una sola transacción ==');
ok(WODS_API.includes('@router.post("/semana-archivo"'), 'existe POST /wods/semana-archivo');
ok(WODS_API.includes('@router.post("/programar-semana"'), 'existe POST /wods/programar-semana');
ok(/verificar_coach_disciplina\(\s*\n\s*coach_id, disciplina_id, db/.test(WODS_API),
    'valida la disciplina del coach (mismo filtro que POST /wods)');
ok(/nueva_wod = _crear_wod_obj\(db, tenant_id, wd\)/.test(WODS_API),
    'los WODs se crean con la MISMA función que batch-create');
ok(/db\.add\(AvisoMarketing\(/.test(WODS_API) && /db\.rollback\(\)/.test(WODS_API),
    'los avisos entran en la misma transacción (y hay rollback)');
ok(/payload_aviso_de_fecha/.test(AVISOS) && /rango_vigencia\(fecha, fecha\)/.test(AVISOS),
    'la ventana del aviso del día la arma `rango_vigencia` (una sola definición)');
ok(/def payloads_de_semana/.test(SERVICIO) && /TIPO_OTRO/.test(SERVICIO),
    'el mapeo a la tabla y el "Otro" viven en el servicio');
ok(existsSync(new URL('../../backend/tests/test_wod_semana.py', import.meta.url)),
    'el parseo tiene su test puro (sin base de datos)');
ok(/def leer_archivo/.test(SERVICIO) && /load_workbook/.test(SERVICIO),
    'el parseo usa openpyxl (ya estaba en requirements por los reportes)');


console.log('== 6. Bloque 1: una sola UI de entrada (dias + horarios por franja) ==');
ok(MODAL.includes('data-testid="wod-dias"') && MODAL.includes('data-testid={`wod-dia-${fecha}`}'),
    'el modo manual trae la grilla de dias de la semana (Lun-Dom)');
ok(MODAL.includes('const lunesDeLaSemana = useMemo(')
    && MODAL.includes('semanaEnCurso(hoy, offsetSemana)'),
    'la grilla sale del util compartido (lunes a domingo) con la semana elegida');
ok(MODAL.includes('data-testid="wod-semana"')
    && MODAL.includes("'Esta semana'") && MODAL.includes("'Próxima semana'"),
    'el modal ofrece elegir Esta semana / Próxima semana');
ok(MODAL.includes("if (semanaEnCurso(hoy, 1).includes(fechaClase)) return 'proxima';"),
    'si la clase cae en la proxima semana, el modal abre en "proxima"');
ok(MODAL.includes("if (fechaDiaDe(hoy) === 0 || fechaClaseYaPaso) return 'proxima';"),
    'y sigue abriendo en "proxima" si hoy es domingo o la fecha de la clase ya paso');
ok(MODAL.includes("return 'esta';"),
    'sin esos casos el default es "esta"');
ok(!MODAL.includes("(fechaDiaDe(hoy) === 0 || fechaClaseYaPaso ? 'proxima' : 'esta')"),
    'el ternario viejo (que ignoraba una clase futura de la proxima semana) ya no esta');
ok(MODAL.includes("from '../utils/franjasAsistencia'") && MODAL.includes('franjaDe(h) === f.id'),
    'los horarios se agrupan por franja con el util compartido (Manana/Tarde/Noche)');
ok(MODAL.includes('data-testid="alcance-todos"'),
    '"Todos los horarios" publica en todas las clases de cada dia (sin `clase_ids`)');
ok(MODAL.includes('data-testid={`horario-${h}`}'),
    'y cada horario se puede elegir por separado');
ok(MODAL.includes('data-testid="dias-sin-horario"'),
    'un dia marcado sin clase a ese horario avisa que NO se publica (no se crea un WOD suelto)');
ok(MODAL.includes('clasesSemana = []'),
    'la semana llega por prop (el panel ya la tiene): sin ella queda el horario de la clase');
const DASH = leer('../src/pages/coach/DashboardCoach.jsx');
eq((DASH.match(/<ModalPublicarWod/g) || []).length, 1,
    'el Resumen y la pestana Clases montan el MISMO modal (una sola montura en el panel)');
// Punto 5 (2026-11): la grilla por horario se reemplazó por los 3 sub-pasos. El "lápiz"
// que abría ESE modal es ahora el botón Editar de la tarjeta del día ("Publicar WOD").
ok(/data-testid="editar-wod-celda"/.test(DASH) && /abrirEditarWod\(/.test(DASH),
    'el boton Editar de la pestana Clases abre ESE modal con su WOD');
eq(DASH.includes('gestion-clases?fecha=${fechaISO}&clase='), false,
    'la celda de Clases ya no manda al formulario viejo');
// El modo EDICIÓN (antes: el formulario viejo de Gestión de Clases, ya retirada) vive en el
// mismo modal: se pre-carga con el WOD publicado y guarda con `PUT /wods/{id}`.
ok(MODAL.includes('wodEdicion') && MODAL.includes('useGuardarWod')
    && MODAL.includes('wodId: wodEdicion.id'),
    'editar un WOD publicado es un modo del mismo modal (PUT, sin crear otro WOD)');
ok(DASH.includes('abrirEditarWod') && DASH.includes('wodEdicion={wodEdicion}'),
    'el panel lo abre desde la grilla (✏️) y desde el detalle del WOD');
ok(DASH.includes('abrirCargaMasiva') && DASH.includes('soloArchivo={wodArchivo}'),
    'la carga masiva del Excel entra por el MISMO modal, sin clase');


console.log('== 7. Aviso: el horario elegido YA tiene un WOD publicado ==');
// Los horarios del modal salen de `useClasesRango` (GET /clases/), así que el
// `wod_id`/`wod_titulo` de cada clase tiene que venir en ESA respuesta.
ok(/c\.wod_id,/.test(CLASES_API) && /COALESCE\(w\.titulo, ''\) AS wod_titulo/.test(CLASES_API),
    'GET /clases/ trae `wod_id` y `wod_titulo` (fuente del aviso)');
ok(MODAL.includes('data-testid="wod-ya-publicado"'),
    'el modal tiene el bloque de aviso "wod-ya-publicado"');
ok(MODAL.includes('if (clasesSemanaQ.isLoading) return [];'),
    'mientras la consulta de la semana carga, el aviso NO se muestra');
ok(MODAL.includes('if (c?.wod_id == null) return;'),
    'solo cuentan las clases que YA tienen WOD');
ok(MODAL.includes('if (!planPublicacion.fechas.includes(fecha)) return;'),
    'solo mira los dias que de verdad se publican (planPublicacion.fechas)');
ok(MODAL.includes('if (horasElegidas.length > 0 && !horasElegidas.includes(h)) return;'),
    'sin horarios elegidos cuenta TODAS las clases de esos dias con WOD');
ok(MODAL.includes('Ya hay un WOD publicado el {diaMes(w.fecha)} a las {w.hora}: {w.titulo}'),
    'el aviso lista dia (dd/mm), hora y titulo ("... el 02/12 a las 18:00: Fuerza A")');
// Paso 2 verificado: POST /wods/batch-create REASIGNA `clase.wod_id` (no duplica ni
// da error). Por eso el aviso dice que el WOD actual se reemplaza.
ok(WODS_API.includes('clase.wod_id = nueva_wod.id'),
    'el backend reasigna clase.wod_id al publicar (el WOD anterior se reemplaza)');
ok(MODAL.includes('Al publicar se reemplazará el WOD actual.'),
    'y el aviso lo dice explicitamente');


console.log('== 8. Un WOD sin clases es un ERROR, no un 200 ==');
// Publicar "todas las clases del dia" sin `disciplina_id` filtraba
// `disciplina_id IS NULL` (la columna es NOT NULL): 0 clases vinculadas y 200
// OK con `clases_vinculadas: 0`. El coach/admin creia haber publicado.
ok(WODS_API.includes('_exigir_disciplina_para_alcance(alcance, disciplina_id, rol)'),
    'el endpoint exige disciplina_id ANTES de crear el WOD (para todos los roles)');
ok(WODS_API.includes('requiere disciplina_id'),
    'el 400 (no el coach) explica el motivo, no un mensaje generico');
ok(WODS_API.includes('status_code=status.HTTP_409_CONFLICT')
    && WODS_API.includes('en ninguna clase'),
    'si un dia queda sin clases responde 409 (dentro del try: rollback total)');
ok(WODS_API.includes('def _clase_en_alcance(')
    && (WODS_API.match(/_clase_en_alcance\(c, wd\.fecha, disciplina_id\)/g) || []).length === 2,
    'las dos ramas (dia completo / clases elegidas) usan el MISMO predicado puro');
// El modal NO se cierra con "WOD publicado en 0 clase(s)": muestra el motivo.
ok(MODAL.includes('(resultado?.clases_vinculadas ?? 0) === 0'),
    'el modal no cierra si el backend no vinculo ninguna clase');
ok(MODAL.includes('publicado en ninguna clase'),
    'y deja el motivo a la vista en el propio modal');
ok(/\(resultado\?\.clases_vinculadas \?\? 0\) === 0[\s\S]{0,300}?return;/.test(MODAL),
    'el guard corta ANTES de avisar/cerrar (return dentro del try, no cierra)');


console.log('== 9. "Descargar plantilla" en la pestana Cargar Excel ==');
// El boton vive junto a "Como debe venir el archivo?" y baja el .xlsx con el helper
// de descargas autenticadas del panel (axios responseType blob + Content-Disposition).
ok(MODAL.includes('data-testid="btn-descargar-plantilla"'),
    'el boton "Descargar plantilla" esta en la pestana Cargar Excel');
ok(MODAL.includes("{descargandoPlantilla ? 'Descargando...' : 'Descargar plantilla'}"),
    'el boton dice "Descargar plantilla" y "Descargando..." mientras baja');
ok(MODAL.includes("url: '/api/v1/wods/plantilla-semana'"),
    'llama al endpoint correcto: GET /api/v1/wods/plantilla-semana');
ok(/import api from '\.\.\/services\/api'/.test(MODAL)
    && MODAL.includes('descargarDocumentoAutenticado({')
    && MODAL.includes('cliente: api'),
    'usa el cliente api existente (helper de descarga autenticada del panel)');
ok(MODAL.includes("nombreFallback: 'plantilla-wods-semana.xlsx'"),
    'si no se puede leer el Content-Disposition usa plantilla-wods-semana.xlsx');
ok(MODAL.includes('data-testid="error-plantilla"')
    && MODAL.includes('No se pudo descargar la plantilla.'),
    'muestra un mensaje de error claro si la descarga falla');
ok(MODAL.includes('data-testid="ayuda-plantilla"')
    && MODAL.includes('La plantilla trae las fechas de la semana siguiente.'),
    'linea de ayuda: la plantilla trae las fechas de la semana siguiente');
// El backend arma la plantilla en memoria y NO escribe nada (solo lectura).
ok(WODS_API.includes('@router.get("/plantilla-semana")')
    && WODS_API.includes('wod_semana.generar_plantilla(lunes)')
    && WODS_API.includes('wod_semana.MEDIA_TYPE_XLSX'),
    'el endpoint arma el .xlsx en memoria con wod_semana.generar_plantilla');
const cuerpoPlantilla = WODS_API.slice(
    WODS_API.indexOf('def descargar_plantilla_semana'),
    WODS_API.indexOf('def obtener_wod_hoy'));
ok(cuerpoPlantilla.length > 0
    && !cuerpoPlantilla.includes('get_db')
    && !cuerpoPlantilla.includes('commit'),
    'la plantilla NO toca la base (sin get_db ni commit)');
ok(SERVICIO.includes('def lunes_de_la_semana_siguiente(')
    && SERVICIO.includes('def generar_plantilla(')
    && SERVICIO.includes("formula1='\"' + \",\".join(TIPOS_VALIDOS)"),
    'la plantilla sale del MISMO modulo del lector y con TIPOS_VALIDOS');


console.log('\n' + (fallos === 0 ? 'TODO OK' : `${fallos} FALLO(S)`));
process.exit(fallos === 0 ? 0 : 1);
