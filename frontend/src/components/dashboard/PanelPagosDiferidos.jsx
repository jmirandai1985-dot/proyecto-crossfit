import React, { useCallback, useMemo, useState } from 'react';
// Lista + resumen: la MISMA familia `['pagos-diferidos']` que la etiqueta del
// inicio del alumno; aprobar/rechazar (en el modal) invalida todo junto.
import { usePagosDiferidosAdmin } from '../../hooks/queries';
import { mensajeError } from '../../services/queryClient';
// Día de Chile: los "Faltan N días" se cuentan contra hoy (Chile), nunca contra
// el reloj del navegador.
import { hoyChileStr } from '../../utils/fecha';
// Decisiones de "qué se ve" (orden, textos, qué filas llevan botón): puras y
// probadas en `scripts/test-pago-diferido-admin.mjs`.
import {
    TEXTO_VER_COMPROBANTE, filasPagoDiferido,
} from '../../utils/pagoDiferidoAdmin';
import ModalComprobanteDiferido from './ModalComprobanteDiferido';
import './pagosDiferidosAdmin.css';

/**
 * Panel "PAGOS DIFERIDOS": las deudas abiertas del box (planes cargados con
 * "Paga después" que el alumno todavía no paga).
 *
 * Se abre desde la tarjeta "Pagos diferidos" del inicio del admin: en el menú
 * del Dashboard de escritorio y en la hoja inferior del inicio móvil. Es el
 * MISMO componente en las dos vistas, así que la lista no puede discrepar.
 *
 * La lista es de TARJETAS apiladas en el celular y TABLA desde 768 px (el CSS
 * `.pgd-*` decide cuál se ve). Las vencidas van primero (lo ordena la util) y
 * SÓLO las filas con el comprobante en revisión llevan el botón "Ver
 * comprobante": las demás no tienen nada que revisar todavía.
 *
 * Aprobar y rechazar viven en `ModalComprobanteDiferido` (con el comprobante a
 * la vista), que es el MISMO modal que abre la franja "Plan diferido" de la
 * ficha del alumno: la acción y el bloqueo de doble clic se comportan igual.
 */
const PanelPagosDiferidos = () => {
    const hoy = hoyChileStr();
    const listaQ = usePagosDiferidosAdmin({ autoRefrescoMs: 30_000 });

    const deudas = useMemo(
        () => (Array.isArray(listaQ.data) ? listaQ.data : []),
        [listaQ.data],
    );
    const filas = useMemo(() => filasPagoDiferido(deudas, hoy), [deudas, hoy]);
    // La deuda cruda por id: la fila ya viene "formateada" y el modal necesita
    // el objeto original (id, alumno_nombre, plan_nombre, monto_clp, fecha_pago).
    const deudaPorId = useMemo(() => {
        const mapa = new Map();
        deudas.forEach((deuda) => mapa.set(deuda.id, deuda));
        return mapa;
    }, [deudas]);

    const [abiertaId, setAbiertaId] = useState(null);   // deuda del modal
    const [mensaje, setMensaje] = useState('');

    const deudaAbierta = abiertaId === null ? null : (deudaPorId.get(abiertaId) || null);

    const cerrarModal = useCallback(() => setAbiertaId(null), []);

    const abrirComprobante = (fila) => {
        setMensaje('');
        setAbiertaId(fila.id);
    };

    const clasePlazo = (fila) => `pgd-plazo${fila.tono === 'vencida' ? ' pgd-plazo--vencida' : ''}`;

    return (
        <div className="pgd-raiz" data-testid="panel-pagos-diferidos">
            <div className="pgd-panel">
                {mensaje && (
                    <p className="pgd-mensaje" data-testid="diferidos-mensaje">{mensaje}</p>
                )}

                {listaQ.error ? (
                    <div className="pgd-error-panel" role="alert">
                        <p data-testid="diferidos-error">
                            {mensajeError(listaQ.error, 'No se pudieron cargar los pagos diferidos.')}
                        </p>
                        <button
                            type="button"
                            className="pgd-reintentar"
                            onClick={() => listaQ.refetch()}
                            data-testid="diferidos-reintentar"
                        >
                            Reintentar
                        </button>
                    </div>
                ) : listaQ.isPending ? (
                    <p className="pgd-cargando" data-testid="diferidos-cargando">
                        Cargando los pagos diferidos…
                    </p>
                ) : filas.length === 0 ? (
                    <p className="pgd-vacio" data-testid="diferidos-vacio">
                        No hay pagos diferidos abiertos. Acá aparecen los planes cargados
                        con &quot;Paga después&quot; mientras el alumno no pague.
                    </p>
                ) : (
                    <>
                        {/* Celular: tarjetas apiladas */}
                        <div className="pgd-tarjetas" data-testid="diferidos-tarjetas">
                            {filas.map((fila) => (
                                <article
                                    key={fila.id}
                                    className={`pgd-tarjeta${fila.tono === 'vencida' ? ' pgd-tarjeta--vencida' : ''}`}
                                    data-testid={`diferido-tarjeta-${fila.id}`}
                                >
                                    <div className="pgd-tarjeta-top">
                                        <div>
                                            <p className="pgd-alumno">{fila.alumno}</p>
                                            <p className="pgd-plan">{fila.plan}</p>
                                        </div>
                                        <p className="pgd-monto">{fila.monto}</p>
                                    </div>
                                    <p className="pgd-fecha">{fila.fecha}</p>
                                    {fila.plazo && (
                                        <p className={clasePlazo(fila)}>{fila.plazo}</p>
                                    )}
                                    {fila.enRevision && (
                                        <span className="pgd-chip-revision">
                                            {fila.etiquetaRevision}
                                        </span>
                                    )}
                                    {fila.verComprobante && (
                                        <button
                                            type="button"
                                            className="pgd-btn pgd-btn-ver"
                                            onClick={() => abrirComprobante(fila)}
                                            data-testid={`diferido-ver-${fila.id}`}
                                        >
                                            {TEXTO_VER_COMPROBANTE}
                                        </button>
                                    )}
                                </article>
                            ))}
                        </div>

                        {/* Computador: tabla */}
                        <div className="pgd-tabla-wrap" data-testid="diferidos-tabla">
                            <table className="pgd-tabla">
                                <thead>
                                    <tr>
                                        <th scope="col">Alumno</th>
                                        <th scope="col">Plan</th>
                                        <th scope="col">Monto</th>
                                        <th scope="col">Fecha</th>
                                        <th scope="col">Estado</th>
                                        <th scope="col"><span className="sr-only">Acción</span></th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {filas.map((fila) => (
                                        <tr
                                            key={fila.id}
                                            className={fila.tono === 'vencida' ? 'pgd-fila-vencida' : undefined}
                                            data-testid={`diferido-fila-${fila.id}`}
                                        >
                                            <td>{fila.alumno}</td>
                                            <td>{fila.plan}</td>
                                            <td className="pgd-celda-monto">{fila.monto}</td>
                                            <td>{fila.fecha}</td>
                                            <td>
                                                {fila.enRevision ? (
                                                    <span className="pgd-chip-revision">
                                                        {fila.etiquetaRevision}
                                                    </span>
                                                ) : (
                                                    <span className={clasePlazo(fila)}>{fila.plazo}</span>
                                                )}
                                            </td>
                                            <td className="pgd-celda-accion">
                                                {fila.verComprobante && (
                                                    <button
                                                        type="button"
                                                        className="pgd-btn pgd-btn-ver"
                                                        onClick={() => abrirComprobante(fila)}
                                                        data-testid={`diferido-ver-fila-${fila.id}`}
                                                    >
                                                        {TEXTO_VER_COMPROBANTE}
                                                    </button>
                                                )}
                                            </td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </div>
                    </>
                )}
            </div>

            {deudaAbierta && (
                <ModalComprobanteDiferido
                    deuda={deudaAbierta}
                    onCerrar={cerrarModal}
                    onResultado={setMensaje}
                />
            )}
        </div>
    );
};

export default PanelPagosDiferidos;
