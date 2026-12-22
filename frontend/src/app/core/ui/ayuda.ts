import { Component, ElementRef, inject, input, signal } from '@angular/core';
import { rectEnPagina, ventanaEnPagina } from './zoom';

let siguienteId = 0;

/**
 * Un «?» chiquito al lado de lo que puede confundir. Al pasar el mouse, al
 * enfocarlo con el teclado o al tocarlo (celular) muestra una o dos líneas de
 * explicación. Esc o tocar afuera lo cierra.
 */
@Component({
  selector: 'app-ayuda',
  host: {
    class: 'cf-ayuda',
    '(mouseenter)': 'abrir()',
    '(mouseleave)': 'abierto.set(false)',
    '(document:click)': 'alClicAfuera($event)',
    '(document:keydown.escape)': 'abierto.set(false)',
  },
  template: `
    <button
      type="button"
      class="cf-ayuda-boton"
      [attr.aria-label]="'Ayuda: ' + texto()"
      [attr.aria-describedby]="abierto() ? id : null"
      [attr.aria-expanded]="abierto()"
      (click)="$event.preventDefault(); $event.stopPropagation(); abrir()"
      (focus)="abrir()"
      (blur)="abierto.set(false)"
    >?</button>
    @if (abierto()) {
      <span class="cf-ayuda-globo" [style]="lugar()" role="tooltip" [id]="id">{{ texto() }}</span>
    }
  `,
})
export class Ayuda {
  private readonly el = inject(ElementRef<HTMLElement>);
  readonly texto = input.required<string>();
  /** Para los «?» pegados al borde derecho: el globo se abre hacia la izquierda. */
  readonly lado = input<'derecha' | 'izquierda'>('derecha');
  protected readonly abierto = signal(false);
  protected readonly lugar = signal<Record<string, string>>({});
  protected readonly id = `cf-ayuda-${++siguienteId}`;

  /** Debajo del «?», o arriba si abajo no entra, y sin salirse de la ventana. */
  protected abrir(): void {
    const r = rectEnPagina(this.el.nativeElement);
    const v = ventanaEnPagina();
    this.lugar.set({
      ...(v.alto - r.bottom < 170 && r.top > 170 ? { bottom: `${v.alto - r.top + 6}px` } : { top: `${r.bottom + 6}px` }),
      ...(this.lado() === 'izquierda'
        ? { right: `${Math.min(Math.max(8, v.ancho - r.right - 8), Math.max(8, v.ancho - 268))}px` }
        : { left: `${Math.max(8, Math.min(r.left - 8, v.ancho - 268))}px` }),
    });
    this.abierto.set(true);
  }

  protected alClicAfuera(ev: Event): void {
    if (this.abierto() && !this.el.nativeElement.contains(ev.target as Node)) this.abierto.set(false);
  }
}
