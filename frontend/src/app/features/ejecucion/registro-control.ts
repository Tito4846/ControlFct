import { Component, computed, input } from '@angular/core';
import { LineaLog } from '../../core/models';

/** Las líneas que explican otra («Qué pasó:», «Detalle técnico:») no se muestran sueltas. */
export function esExplicacion(l: LineaLog): boolean {
  return /^\s*(Qué pasó|Detalle técnico):/.test(l.texto);
}

/**
 * «[OK] · Se cargó el Libro IVA…» -> «Se cargó el Libro IVA…»: la línea sin las
 * marcas del registro. Vacía si es un separador («=====»).
 */
export function lineaLegible(texto: string): string {
  const t = texto
    .replace(/^\s*(?:\[[A-ZÁÉÍÓÚ ]+[^\]]*\]\s*)+/, '')
    .replace(/^[\s\-=>·•*]+/, '')
    .trim();
  return /[\p{L}\d]/u.test(t) ? t : '';
}

/** La última línea que dice algo (no un separador ni una explicación). */
export function ultimaLinea(lineas: readonly LineaLog[]): LineaLog | null {
  for (let i = lineas.length - 1; i >= 0; i--) {
    if (!esExplicacion(lineas[i]) && lineaLegible(lineas[i].texto)) return lineas[i];
  }
  return null;
}

/** Debajo del avance, en una línea discreta: lo último que hizo el bot. */
@Component({
  selector: 'app-registro-control',
  host: { class: 'block' },
  template: `
    <p [class]="'rc-actual rc-actual-' + (ultima()?.tipo ?? 'info')" aria-live="polite" [title]="texto()">
      <span class="rc-vivo" aria-hidden="true"></span>
      <span class="rc-actual-texto">{{ texto() }}</span>
    </p>
  `,
})
export class RegistroControl {
  readonly lineas = input.required<LineaLog[]>();

  protected readonly ultima = computed(() => ultimaLinea(this.lineas()));
  protected readonly texto = computed(() => {
    const u = this.ultima();
    return u ? `${lineaLegible(u.texto).replace(/[.…]+$/, '')}…` : 'Arrancando el bot…';
  });
}
