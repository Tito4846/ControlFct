import { Advertencia, CeldaVista } from '../../core/models';
import { COLUMNA_QUE_SUMA, NOTA_MOTIVO, aNumero, abreviarTipo, claseDe, cuit, normalizar, ordenarHallazgos, plural, texto } from './hallazgos-formato';
import { ordenDe } from './tareas';

// --- «Descargar hallazgos»: lo mismo que la ventana, en filas para un Excel sin estilos ---

export type CeldaRegistro = string | number | null;

/** Un hallazgo como se ve en la ventana: insignia, título, qué hacer, detalle y su tabla. */
export interface BloqueRegistro {
  cliente: string;
  operacion: string;
  insignia: string;
  titulo: string;
  que_hacer: string;
  detalle: string;
  columnas: string[];
  filas: CeldaRegistro[][];
}

function numeroORaya(v: CeldaVista['valor'] | undefined): CeldaRegistro {
  if (v === null || v === undefined || v === '') return '-';
  return aNumero(v) ?? String(v);
}

function insigniaDe(e: Advertencia): string {
  if (e.tipo === 'total_no_cierra' && e.gravedad !== 'info') return 'A revisar';
  const clase = claseDe(e);
  return clase === 'grave' ? 'Grave' : clase === 'aviso' ? 'A revisar' : clase === 'info' ? 'Info' : 'Error';
}

/** Las filas de un hallazgo: «Letra distinta» trae ARCA y Xubio juntas. */
function filasRegistro(e: Advertencia): { origen: 'ARCA' | 'Xubio'; celdas: CeldaVista[]; nota: string }[] {
  return e.comprobantes.flatMap((c) =>
    'fila_arca' in c
      ? [
          { origen: 'ARCA' as const, celdas: c.fila_arca ?? [], nota: '' },
          { origen: 'Xubio' as const, celdas: c.fila_xubio ?? [], nota: '' },
        ]
      : [{ origen: c.origen === 'arca' ? ('ARCA' as const) : ('Xubio' as const), celdas: c.fila ?? [], nota: c.motivo ? (NOTA_MOTIVO[c.motivo]?.texto ?? '') : '' }],
  );
}

function tablaRegistro(e: Advertencia): { columnas: string[]; filas: CeldaRegistro[][] } {
  const filas = filasRegistro(e);
  if (!filas.length) return { columnas: [], filas: [] };
  if (e.tipo === 'total_no_cierra') {
    // Igual que la grilla de la ventana: cada alícuota y lo que suma, el total, la diferencia y Xubio.
    const partes = filas[0].celdas.map((c) => c.columna).filter((c) => COLUMNA_QUE_SUMA.test(c.trim()));
    return {
      columnas: ['Fecha', 'Comprobante', 'Razón social', ...partes, 'Imp. Total', 'Diferencia', 'En Xubio'],
      filas: filas.map(({ celdas }) => {
        const d = normalizar(celdas);
        const v: Record<string, CeldaVista['valor']> = {};
        for (const c of celdas) v[c.columna] = c.valor;
        const xubio = v['Total Xubio'];
        return [
          texto(d.Fecha), texto(d.Comprobante), texto(d['Razón social']),
          ...partes.map((p) => (v[p] ? numeroORaya(v[p]) : '-')),
          numeroORaya(d.Total), numeroORaya(v['Diferencia']),
          xubio === null || xubio === undefined ? 'No está' : numeroORaya(xubio),
        ];
      }),
    };
  }
  const conOrigen = new Set(filas.map((f) => f.origen)).size > 1;
  const conNota = filas.some((f) => f.nota);
  const conIva = e.tipo === 'iva_distinto';
  return {
    columnas: [...(conOrigen ? ['Origen'] : []), 'Fecha', 'Tipo', 'Comprobante', 'CUIT', 'Razón social', ...(conNota ? ['Observación'] : []), ...(conIva ? ['IVA'] : []), 'Total'],
    filas: filas.map((f) => {
      const d = normalizar(f.celdas);
      return [
        ...(conOrigen ? [f.origen] : []),
        texto(d.Fecha), abreviarTipo(texto(d.Tipo)), texto(d.Comprobante), cuit(d.CUIT), texto(d['Razón social']),
        ...(conNota ? [f.nota] : []),
        ...(conIva ? [numeroORaya(d.IVA)] : []),
        numeroORaya(d.Total),
      ];
    }),
  };
}

/** Los hallazgos (del cliente elegido o de todos) como se ven en la ventana, para el Excel. */
export function registroDeHallazgos(errores: readonly Advertencia[], cliente: string | null = null): BloqueRegistro[] {
  return ordenarHallazgos(errores.filter((e) => !cliente || e.cliente === cliente))
    .sort((a, b) => a.cliente.localeCompare(b.cliente))
    .map((e) => {
      const n = e.total;
      return {
        cliente: e.cliente,
        operacion: e.operacion ?? '',
        insignia: insigniaDe(e),
        titulo: `${e.titulo}${n ? ` (${plural(n, 'comprobante', 'comprobantes')})` : ''}`,
        que_hacer: ordenDe(e)?.orden ?? '',
        detalle: e.detalle,
        ...tablaRegistro(e),
      };
    });
}
