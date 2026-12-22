import { Injectable, signal } from '@angular/core';

/** La lectura del Conversor de facturas, para mostrarla en su pestaña desde cualquier pantalla. */
@Injectable({ providedIn: 'root' })
export class LecturaEnCursoService {
  readonly leyendo = signal(false);
  /** Cómo terminó una lectura mientras se miraba otra pantalla (null: nada nuevo para ver). */
  readonly resultado = signal<'listo' | 'error' | null>(null);
}
