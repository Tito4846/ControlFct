import { Component, input } from '@angular/core';

/** Ícono de línea que toma el color del texto: `<app-icono nombre="buscar" />`. */
@Component({
  selector: 'app-icono',
  host: { class: 'inline-flex shrink-0', 'aria-hidden': 'true' },
  template: `
    <svg [attr.width]="tam()" [attr.height]="tam()" viewBox="0 0 24 24" fill="none" stroke="currentColor" [attr.stroke-width]="trazo()" stroke-linecap="round" stroke-linejoin="round">
      @switch (nombre()) {
        @case ('buscar') { <svg:circle cx="11" cy="11" r="7" /><svg:path d="m21 21-4.3-4.3" /> }
        @case ('cerrar') { <svg:path d="M18 6 6 18" /><svg:path d="m6 6 12 12" /> }
        @case ('borrar') {
          <svg:path d="M3 6h18" /><svg:path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6" /><svg:path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
        }
        @case ('persona') {
          <svg:circle cx="12" cy="8" r="4.6" fill="currentColor" stroke="none" /><svg:path d="M2.5 24c0-5.6 4.3-9.4 9.5-9.4s9.5 3.8 9.5 9.4z" fill="currentColor" stroke="none" />
        }
        @case ('ok') { <svg:path d="M20 6 9 17l-5-5" /> }
        @case ('arriba') { <svg:path d="m18 15-6-6-6 6" /> }
        @case ('abajo') { <svg:path d="m6 9 6 6 6-6" /> }
        @case ('derecha') { <svg:path d="m9 18 6-6-6-6" /> }
        @case ('ver') { <svg:path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z" /><svg:circle cx="12" cy="12" r="3" /> }
        @case ('ocultar') {
          <svg:path d="M9.88 9.88a3 3 0 1 0 4.24 4.24" /><svg:path d="M10.73 5.08A10.43 10.43 0 0 1 12 5c7 0 10 7 10 7a13.16 13.16 0 0 1-1.67 2.68" />
          <svg:path d="M6.61 6.61A13.53 13.53 0 0 0 2 12s3 7 10 7a9.74 9.74 0 0 0 5.39-1.61" /><svg:path d="m2 2 20 20" />
        }
      }
    </svg>
  `,
})
export class Icono {
  readonly nombre = input.required<'buscar' | 'cerrar' | 'borrar' | 'ver' | 'ocultar' | 'persona' | 'ok' | 'arriba' | 'abajo' | 'derecha'>();
  readonly tam = input(18);
  readonly trazo = input(2);
}
