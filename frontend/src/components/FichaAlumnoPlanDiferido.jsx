import React, { useMemo, useState } from 'react';
// Franja "PLAN DIFERIDO" de la ficha del alumno (administrador).
//
// POR QUÉ EXISTE: el admin entra a la ficha de un alumno para cargarle un plan
// y tiene que ver, sin abrir otra pantalla, que ese alumno DEBE un plan diferido
// ("Paga después"). Los datos salen de la MISMA lista de deudas abiertas que la
// tarjeta "Pagos diferidos" del inicio (`usePagosDiferidosAdmin`): la ficha
// filtra por `alumno_id`, no hay endpoint nuevo. Sin deuda, quien la monta no la
// dibuja.
//
// Reutiliza lo que ya existe (no duplica lógica ni estilos):
//   · `filaPagoDiferido` (utils/pagoDiferidoAdmin.js) decide los textos, el tono
//     (naranja a tiempo / rojo vencido) y si lleva botón: SÓLO con el comprobante
//     en revisión;
//   · `ModalComprobanteDiferido` es el MISMO modal del panel del inicio: ahí
//     viven "Aprobar pago" y "Rechazar". Al terminar, los hooks invalidan
//     `['pagos-diferidos']`, la lista se refresca y la franja se actualiza (o
//     desaparece sola si la deuda quedó pagada).
//
// Mobile first: una o dos líneas compactas en el celular y el botón "Ver
// comprobante" a lo ancho abajo (44 px de alto); en computador el botón va a la
// derecha. Colores con el mismo patrón de los avisos de la ficha
// (`border-l-4` + fondo al 10 %), sin animación.
import { hoyChileStr } from '../utils/fecha';
import { TEXTO_VER_COMPROBANTE, filaPagoDiferido } from '../utils/pagoDiferidoAdmin';
import ModalComprobanteDiferido from './dashboard/ModalComprobanteDiferido';

const FichaAlumnoPlanDiferido = ({ deuda }) => {
    const [modalAbierto, setModalAbierto] = useState(false);
    // Día de Chile: "Faltan N días" / "Vencido hace N días" se cuentan contra hoy
    // (Chile), nunca contra el reloj del navegador.
    const hoyISO = hoyChileStr();
    const fila = useMemo(() => filaPagoDiferido(deuda, hoyISO), [deuda, hoyISO]);

    if (!deuda) return null;

    const vencida = fila.tono === 'vencida';

    return (
        <div
            className={`mx-3 mt-3 shrink-0 rounded-lg border-l-4 px-3 py-2 ${vencida
                ? 'border-red-500 bg-red-500/10'
                : 'border-orange-500 bg-orange-500/10'}`}
            data-testid="ficha-plan-diferido"
        >
            <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-2">
                <div className="min-w-0 flex-1">
                    {/* Línea 1: título + monto (+ el chip si hay comprobante por revisar). */}
                    <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm md:text-[15px] font-bold text-zinc-100">
                        <span>Plan diferido</span>
                        <span
                            className={`font-extrabold ${vencida ? 'text-red-300' : 'text-orange-300'}`}
                            data-testid="ficha-diferido-monto"
                        >
                            {fila.monto}
                        </span>
                        {fila.enRevision && (
                            <span
                                className="inline-flex items-center rounded-full border border-orange-500/50 bg-orange-500/15 px-2 py-0.5 text-[11px] font-semibold text-orange-200"
                                data-testid="ficha-diferido-revision"
                            >
                                {fila.etiquetaRevision}
                            </span>
                        )}
                    </p>
                    {/* Línea 2: fecha acordada + días que faltan (gris) o vencidos (rojo). */}
                    <p className="mt-0.5 text-xs md:text-[13px] text-zinc-400"
                        data-testid="ficha-diferido-fecha">
                        {fila.fecha}
                        {fila.plazo && (
                            <>
                                {' · '}
                                <span
                                    className={vencida ? 'font-semibold text-red-400' : ''}
                                    data-testid="ficha-diferido-plazo"
                                >
                                    {fila.plazo}
                                </span>
                            </>
                        )}
                    </p>
                </div>
                {/* Sólo con el comprobante en revisión: en las demás no hay nada
                    que revisar todavía y la franja no lleva botón. */}
                {fila.verComprobante && (
                    <button
                        type="button"
                        onClick={() => setModalAbierto(true)}
                        data-testid="ficha-diferido-ver-comprobante"
                        className="w-full md:w-auto md:shrink-0 min-h-[44px] px-4 rounded-lg border border-orange-500/60 bg-orange-500/15 text-sm font-semibold text-orange-200 hover:bg-orange-500/25 transition-colors"
                    >
                        {TEXTO_VER_COMPROBANTE}
                    </button>
                )}
            </div>

            {modalAbierto && (
                <ModalComprobanteDiferido
                    deuda={deuda}
                    onCerrar={() => setModalAbierto(false)}
                />
            )}
        </div>
    );
};

export default FichaAlumnoPlanDiferido;
