/**
 * Sectores de una foto con varios comprobantes (Conversor): cada uno es un recorte que
 * se lee aparte y queda como un comprobante propio.
 *
 * Las zonas van en fracciones (0 a 1) de la foto sin girar, así no dependen del zoom,
 * del giro ni del tamaño del panel.
 */

export interface Zona {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** Un sector dibujado sobre la foto. */
export interface SectorVista extends Zona {
  archivo: string;
  n: number;
  /** ok | aviso | error, como el punto de la pestaña. */
  nivel: string;
  activo: boolean;
}

export const LADO_MINIMO = 0.04;

const limitar = (v: number, min: number, max: number) => Math.min(max, Math.max(min, v));

/** La zona dentro de la foto y con un tamaño mínimo. */
export function dentroDeLaFoto(z: Zona): Zona {
  const w = limitar(z.w, LADO_MINIMO, 1);
  const h = limitar(z.h, LADO_MINIMO, 1);
  return { x: limitar(z.x, 0, 1 - w), y: limitar(z.y, 0, 1 - h), w, h };
}

/** Cuánto de `a` está dentro de `b` (0 a 1). */
export function cubierto(a: Zona, b: Zona): number {
  const ancho = Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x));
  const alto = Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));
  return a.w * a.h ? (ancho * alto) / (a.w * a.h) : 0;
}

/** El sector que el recuadro vuelve a leer: el que coincide casi entero con él (en los dos sentidos). */
export function sectorCoincidente<T extends Zona>(recuadro: Zona, sectores: T[]): T | null {
  let mejor: T | null = null;
  let max = 0;
  for (const s of sectores) {
    const v = Math.min(cubierto(recuadro, s), cubierto(s, recuadro));
    if (v > max) [mejor, max] = [s, v];
  }
  return max >= 0.6 ? mejor : null;
}

/**
 * Dónde empieza el recuadro: al lado del último sector leído (a la derecha si entra;
 * si no, abajo) o, sin sectores, una franja de la foto según su forma.
 */
export function recuadroInicial(ancho: number, alto: number, ultimo?: Zona | null): Zona {
  if (ultimo) {
    if (ultimo.x + ultimo.w + ultimo.w * 0.5 <= 1) return dentroDeLaFoto({ ...ultimo, x: ultimo.x + ultimo.w });
    if (ultimo.y + ultimo.h + ultimo.h * 0.5 <= 1) return dentroDeLaFoto({ ...ultimo, y: ultimo.y + ultimo.h });
    return dentroDeLaFoto(ultimo);
  }
  return ancho >= alto ? { x: 0.02, y: 0.03, w: 0.3, h: 0.94 } : { x: 0.03, y: 0.02, w: 0.94, h: 0.3 };
}

/** «foto-tiques.jpg» + 2 → «foto-tiques · 2.jpg» (el recorte se manda como JPEG). */
export function nombreDeSector(original: string, n: number): string {
  return `${original.replace(/\.[^.]+$/, '')} · ${n}.jpg`;
}
