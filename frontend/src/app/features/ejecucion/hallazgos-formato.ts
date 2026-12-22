import { formatearCuit } from '../../core/cuit.pipe';
import { importeAr } from '../../core/formato';
import { Advertencia, CeldaVista, FilaConError } from '../../core/models';

/** Cómo se clasifican, ordenan y escriben los hallazgos (ventana, mail y registro en Excel). */

/** Primero lo grave, después lo mal cargado, después lo que falta y al final lo informativo. */
const ORDEN_CLASE: Record<string, number> = { grave: 0, mal: 1, aviso: 2, info: 3 };

/**
 * El aviso prioritario del estudio: «Partidas de ARCA no encontradas en el Libro IVA»
 * (no al revés). Va en «Subir a Xubio», el primer bloque, siempre abierto.
 */
export function esPrioridad(e: Advertencia): boolean {
  return e.tipo === 'faltante_en_xubio';
}

/**
 * Las «Partidas de ARCA no encontradas en el Libro IVA» siempre arriba (aunque sean
 * informativas); después, de lo más grave a lo informativo.
 */
export function ordenarHallazgos(errores: readonly Advertencia[]): Advertencia[] {
  const prioridad = (e: Advertencia) => (e.tipo === 'faltante_en_xubio' ? 0 : 1);
  return [...errores].sort((a, b) => prioridad(a) - prioridad(b) || ORDEN_CLASE[claseDe(a)] - ORDEN_CLASE[claseDe(b)]);
}

/**
 * Qué es cada hallazgo. Un comprobante que falta en un lado NO es un error de
 * carga: es un aviso (ámbar) — falta subirlo, o hay que preguntar. Error (rojo)
 * es lo que quedó mal cargado en Xubio: letra, tipo, CUIT, importe, repetido.
 */
export type Clase = 'grave' | 'mal' | 'aviso' | 'info';

export const AVISOS: ReadonlySet<Advertencia['tipo']> = new Set(['faltante_en_xubio', 'faltante_en_arca']);

export function claseDe(e: Advertencia): Clase {
  if (e.gravedad === 'grave') return 'grave';
  if (e.gravedad === 'info') return 'info';
  return AVISOS.has(e.tipo) ? 'aviso' : 'mal';
}

export function esFaltante(e: Advertencia): boolean {
  return AVISOS.has(e.tipo);
}

/** Columnas comunes a ARCA y Xubio (cada planilla las llama distinto). */
export const COLUMNAS = ['Fecha', 'Tipo', 'Comprobante', 'CUIT', 'Razón social', 'Total'] as const;
export type Columna = (typeof COLUMNAS)[number];
/**
 * Además de las columnas que se ven siempre: el total de ARCA ya en pesos (facturas en
 * otra moneda) y el IVA del comprobante (columna de «Subir a Xubio»).
 */
export type Dato = Columna | 'TotalPesos' | 'IVA';
export const ALIAS: Record<string, Dato> = {
  Fecha: 'Fecha',
  Tipo: 'Tipo',
  Comprobante: 'Comprobante',
  CUIT: 'CUIT',
  'Nro. Doc.': 'CUIT',
  Denominación: 'Razón social',
  Proveedor: 'Razón social',
  Cliente: 'Razón social',
  'Imp. Total': 'Total',
  Total: 'Total',
  'Total en pesos': 'TotalPesos',
  'Total IVA': 'IVA',
};

export function esc(texto: unknown): string {
  return String(texto ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

export function texto(v: CeldaVista['valor'] | undefined): string {
  if (v === null || v === undefined) return '';
  if (typeof v === 'number') return importeAr(v);
  return String(v);
}

/**
 * Los importes con el mismo formato en ARCA y en Xubio (604.887,00). ARCA a veces
 * los manda como texto sin separadores («604887» o «604887,5»).
 */
export function importe(v: CeldaVista['valor'] | undefined): string {
  if (typeof v === 'string' && /^-?\d+([.,]\d+)?$/.test(v.trim())) return texto(Number(v.trim().replace(',', '.')));
  return texto(v);
}

/** La CUIT siempre como XX-XXXXXXXX-X (ARCA la manda sin guiones y Xubio con). */
export function cuit(v: CeldaVista['valor'] | undefined): string {
  if (v === null || v === undefined) return '';
  return formatearCuit(typeof v === 'number' ? String(Math.trunc(v)) : String(v));
}

const ABREVIATURAS: [RegExp, string][] = [
  [/^factura\b/i, 'FC'],
  // ARCA: «Nota de Crédito A»; Xubio: «Nota Crédito».
  [/^nota (de )?cr[eé]dito\b/i, 'NC'],
  [/^nota (de )?d[eé]bito\b/i, 'ND'],
  // ARCA lo manda como «Liquidaciónes A».
  [/^liquidaci[oó]n(es)?\b/i, 'Liq.'],
  [/^recibo\b/i, 'Rec.'],
  [/^tique factura\b/i, 'TF'],
  [/^otro comprobante\b/i, 'Otro'],
  [/^extracto bancario\b/i, 'Extracto'],
];

/**
 * «1 - Factura A» → «FC A», «3 - Nota de Crédito A» → «NC A», «63 - Liquidación A» → «Liq. A».
 * Lo que no reconoce queda como vino (sin el código del principio). El nombre completo va en el tooltip.
 */
export function abreviarTipo(tipo: string): string {
  const sinCodigo = tipo.replace(/^\s*\d+\s*-\s*/, '').trim();
  for (const [patron, corto] of ABREVIATURAS) {
    if (patron.test(sinCodigo)) return sinCodigo.replace(patron, corto).replace(/\s+/g, ' ');
  }
  return sinCodigo;
}

export function normalizar(fila: CeldaVista[]): Partial<Record<Dato, CeldaVista['valor']>> {
  const salida: Partial<Record<Dato, CeldaVista['valor']>> = {};
  for (const c of fila) {
    const col = ALIAS[c.columna];
    if (col && salida[col] === undefined) salida[col] = c.valor;
  }
  return salida;
}

export function aNumero(v: CeldaVista['valor'] | undefined): number | null {
  if (typeof v === 'number') return v;
  if (typeof v !== 'string') return null;
  const limpio = v.trim().replace(/\$|\s/g, '');
  // «604.887,50» (es-AR) o «604887.5» / «604887,5».
  const n = Number(/,\d{1,2}$/.test(limpio) ? limpio.replace(/\./g, '').replace(',', '.') : limpio.replace(/,/g, ''));
  return Number.isFinite(n) ? n : null;
}

export { pesosAr as pesos } from '../../core/formato';

export function plural(n: number, uno: string, varios: string): string {
  return `${n} ${n === 1 ? uno : varios}`;
}

/** La observación de una fila (gris) o un aviso azul. */
export interface NotaFila {
  texto: string;
  tono: 'neutro' | 'azul';
}

/** Lado Libro IVA: lo que es normal que no esté en ARCA (la columna ya se llama «Observación»). */
export const NOTA_MOTIVO: Partial<Record<NonNullable<FilaConError['motivo']>, NotaFila>> = {
  exterior: { texto: 'Del exterior', tono: 'neutro' },
  tique: { texto: 'Tique / extracto', tono: 'neutro' },
  liquidacion: { texto: 'Liquidación bancaria (en el extracto)', tono: 'neutro' },
  liquidacion_sin_extracto: { texto: 'Liquidación bancaria (falta el extracto)', tono: 'azul' },
};

/** Las columnas de ARCA que suman el total (neto e IVA por alícuota, no gravado, exento, otros tributos). */
export const COLUMNA_QUE_SUMA = /^(neto gravado \d|iva \d|neto gravado total$|total iva$|neto no gravado$|op\. exentas$|otros tributos$)/i;
