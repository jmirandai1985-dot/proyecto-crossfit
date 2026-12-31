import React, { useEffect, useRef, useState } from 'react';
import { Check, Copy, ReceiptText } from 'lucide-react';
import BottomSheet from '../BottomSheet';
import { useCobroSistemaEstado } from '../../hooks/queries';
import { copiarAlPortapapeles } from '../../utils/referidos';
import {
    MENSAJE_SIN_DATOS_PAGO, colorAviso, filasDatosPago, hayAviso,
    textoAviso, textoMonto,
} from '../../utils/bannerMensualidad';

/**
 * Aviso de la mensualidad del sistema (banner del panel del admin del box).
 *
 * La fuente es `GET /api/v1/cobro-sistema/estado` (`useCobroSistemaEstado`,
 * `retry: false`). Si la respuesta es `{mostrar: false}`, todavía no cargó o
 * falló (red caída, error del servidor...), NO se dibuja nada: el aviso falla
 * en silencio y nunca molesta con un error propio.
 *
 * Cuando hay aviso:
 *   · `vence_hoy` -> banner naranja (#f97316), "Hoy vence la mensualidad del sistema".
 *   · `vencida`   -> banner rojo, "Mensualidad vencida hace N días" (singular "1 día").
 *   · el monto en CLP se muestra sólo si no es null.
 *   · "Ver datos de pago" abre el BottomSheet compartido con banco, tipo de
 *     cuenta, número, titular, RUT, correo y monto, cada uno con "Copiar"
 *     (`copiarAlPortapapeles` ya trae fallback para contextos sin HTTPS) y una
 *     confirmación breve "Copiado". Los campos vacíos no se muestran.
 *
 * El banner NO se puede cerrar y es SÓLO informativo: no procesa pagos.
 */
const BannerMensualidad = () => {
    const { data: estado } = useCobroSistemaEstado();
    const [abierto, setAbierto] = useState(false);
    const [copiado, setCopiado] = useState('');
    const [errorCopia, setErrorCopia] = useState('');
    const temporizador = useRef(null);

    useEffect(() => () => {
        if (temporizador.current) clearTimeout(temporizador.current);
    }, []);

    // Sin aviso, sin datos o con error: no se renderiza nada.
    if (!hayAviso(estado)) return null;

    const titulo = textoAviso(estado);
    const monto = textoMonto(estado.monto_clp);
    const filas = filasDatosPago(estado);

    const copiar = async (fila) => {
        setErrorCopia('');
        try {
            await copiarAlPortapapeles(fila.valor);
            setCopiado(fila.clave);
            if (temporizador.current) clearTimeout(temporizador.current);
            temporizador.current = setTimeout(() => setCopiado(''), 1500);
        } catch {
            setCopiado('');
            setErrorCopia('No se pudo copiar. Selecciónalo y cópialo a mano.');
        }
    };

    return (
        <>
            <div
                role="status"
                data-testid="banner-mensualidad"
                data-estado={estado.estado}
                style={{ backgroundColor: colorAviso(estado) }}
                className="mb-4 flex flex-col gap-3 rounded-xl px-4 py-3 text-white shadow-lg sm:flex-row sm:items-center sm:justify-between"
            >
                <div className="flex items-start gap-2">
                    <ReceiptText className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
                    <div className="min-w-0">
                        <p
                            className="text-sm font-bold leading-tight"
                            data-testid="banner-mensualidad-texto"
                        >
                            {titulo}
                        </p>
                        {monto && (
                            <p
                                className="mt-0.5 text-sm font-semibold"
                                data-testid="banner-mensualidad-monto"
                            >
                                Monto: {monto}
                            </p>
                        )}
                    </div>
                </div>
                <button
                    type="button"
                    onClick={() => setAbierto(true)}
                    data-testid="banner-mensualidad-ver"
                    className="shrink-0 rounded-lg bg-white/15 px-3 py-2 text-xs font-bold text-white transition-colors hover:bg-white/25"
                >
                    Ver datos de pago
                </button>
            </div>

            <BottomSheet
                isOpen={abierto}
                onClose={() => setAbierto(false)}
                title="Datos de pago"
                subtitle="Mensualidad del sistema"
            >
                {filas.length === 0 ? (
                    <p
                        className="text-sm text-zinc-300"
                        data-testid="banner-mensualidad-sin-datos"
                    >
                        {MENSAJE_SIN_DATOS_PAGO}
                    </p>
                ) : (
                    <ul className="divide-y divide-zinc-800">
                        {filas.map((fila) => (
                            <li
                                key={fila.clave}
                                className="flex items-center justify-between gap-3 py-3"
                                data-testid={`banner-mensualidad-fila-${fila.clave}`}
                            >
                                <div className="min-w-0">
                                    <p className="text-xs text-zinc-400">{fila.etiqueta}</p>
                                    <p className="break-words text-sm font-semibold text-zinc-100">
                                        {fila.valor}
                                    </p>
                                </div>
                                <button
                                    type="button"
                                    onClick={() => copiar(fila)}
                                    data-testid={`banner-mensualidad-copiar-${fila.clave}`}
                                    className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-zinc-700 px-3 py-1.5 text-xs font-semibold text-zinc-200 transition-colors hover:border-zinc-500"
                                >
                                    {copiado === fila.clave ? (
                                        <>
                                            <Check className="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />
                                            Copiado
                                        </>
                                    ) : (
                                        <>
                                            <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                                            Copiar
                                        </>
                                    )}
                                </button>
                            </li>
                        ))}
                    </ul>
                )}
                {errorCopia && (
                    <p className="mt-3 text-xs text-red-300" role="alert">{errorCopia}</p>
                )}
                <p className="mt-4 text-xs text-zinc-500">
                    Este aviso es sólo informativo: la transferencia la haces por tu banco
                    y el pago lo registra el dueño del sistema.
                </p>
            </BottomSheet>
        </>
    );
};

export default BannerMensualidad;
