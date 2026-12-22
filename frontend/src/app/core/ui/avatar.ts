import { Component, computed, input } from '@angular/core';

/** Cuadradito con las iniciales del cliente. */
@Component({
  selector: 'app-avatar',
  host: { class: 'cl-avatar', 'aria-hidden': 'true', '[class.cl-avatar-lg]': 'grande()' },
  template: '{{ iniciales() }}',
})
export class Avatar {
  readonly nombre = input.required<string>();
  readonly grande = input(false);

  protected readonly iniciales = computed(() => {
    const palabras = this.nombre()
      .replace(/[^\p{L}\p{N}\s]/gu, ' ')
      .split(/\s+/)
      // Afuera las sueltas en minúscula («Pérez y Asociados» → PA).
      .filter((p) => p.length > 1 || /[\p{Lu}\p{N}]/u.test(p));
    return (palabras.slice(0, 2).map((p) => p[0]).join('') || this.nombre().slice(0, 2)).toUpperCase();
  });
}
