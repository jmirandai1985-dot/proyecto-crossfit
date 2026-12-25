import React from 'react';
import { pastillaArquetipo } from './arquetipoEstilo';

// Los colores y las etiquetas por arquetipo viven en
// components/kpis/arquetipoEstilo.js (fuente única: los comparten este badge, el
// dropdown de filtro y el resumen por arquetipos de la pestaña BI).

/**
 * Pastilla del arquetipo de segmentación.
 *
 * `arquetipo` acepta el string del backend (`GET /kpis/churn` -> `arquetipo`)
 * o el objeto completo `{arquetipo, cluster_id, perfil, modelo_fecha}`.
 * Con el objeto, el `title` muestra el perfil del cluster (explicabilidad:
 * tamaño, días sin venir, asistencias/30d, % con plan y la regla que disparó).
 *
 * `enPrueba` (de `en_prueba` de `GET /kpis/churn`): cuando el modelo NO le asignó arquetipo
 * y el alumno tiene un plan de prueba vigente, la columna dice "En prueba" en vez de "Sin
 * segmentar". Con arquetipo, se muestra el arquetipo aunque `enPrueba` sea true. La decisión
 * vive en `pastillaArquetipo` (arquetipoEstilo.js), la misma que leen los tests en node.
 */
export const ArquetipoBadge = ({ arquetipo, enPrueba = false }) => {
    const valor = typeof arquetipo === 'string'
        ? arquetipo
        : arquetipo?.arquetipo;
    const pastilla = pastillaArquetipo(arquetipo, enPrueba);
    if (!pastilla) {
        // Sin arquetipo y sin prueba vigente: el texto plano de siempre.
        return <span className="text-zinc-500">Sin segmentar</span>;
    }
    const perfil = (valor && typeof arquetipo === 'object') ? arquetipo?.perfil : null;
    const cluster = perfil?.cluster;
    const med = cluster?.medianas;
    const title = med
        ? `${cluster.n_alumnos} alumnos en el segmento · `
          + `${med.dias_desde_ultima_asistencia} días sin venir · `
          + `${med.asistencias_ultimos_30_dias} asistencias/30d · `
          + `${Math.round((cluster.pct_suscripcion_activa || 0) * 100)}% con plan `
          + `(regla ${cluster.regla})`
        : undefined;
    return (
        <span
            className={`px-3 py-1 rounded-full text-xs font-bold whitespace-nowrap ${pastilla.badge}`}
            title={title}
        >
            {pastilla.label}
        </span>
    );
};

export default ArquetipoBadge;
