/** Cómo se escriben los números contables en toda la app: «1.234.567,89». */

const IMPORTE = new Intl.NumberFormat('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const CANTIDAD = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 0 });

/** 83974.75 → «83.974,75»; sin dato, vacío. */
export function importeAr(n: number | null | undefined): string {
  return n === null || n === undefined || !Number.isFinite(n) ? '' : IMPORTE.format(n === 0 ? 0 : n);
}

/** 83974.75 → «$83.974,75»; en negativo, «-$83.974,75». */
export function pesosAr(n: number): string {
  return `${n < 0 ? '-' : ''}$${importeAr(Math.abs(n))}`;
}

/** 12345 → «12.345». */
export function cantidadAr(n: number): string {
  return CANTIDAD.format(n);
}
