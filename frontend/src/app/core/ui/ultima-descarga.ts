import { Component, Injectable, inject, signal } from '@angular/core';
import { tamanoLegible } from '../fechas';

export interface Descarga {
  nombre: string;
  /** Dónde quedó guardado (app de escritorio). */
  ruta: string;
  ok: boolean;
  tamano: number;
  cuando: Date;
}

type ApiVentana = { abrir_descarga?: (ruta: string) => Promise<boolean>; mostrar_descarga?: (ruta: string) => Promise<boolean> };

function apiVentana(): ApiVentana | undefined {
  return (globalThis as { pywebview?: { api?: ApiVentana } }).pywebview?.api;
}

/** Cuánto queda a la vista si no se lo toca. */
const DURACION_MS = 15_000;

/**
 * La última descarga de la app de escritorio, como el panel de descargas del
 * navegador pero con un solo archivo: cada descarga nueva reemplaza a la anterior.
 * La avisa la ventana (desktop.py → `window.__descargaTerminada`).
 */
@Injectable({ providedIn: 'root' })
export class UltimaDescargaService {
  readonly actual = signal<Descarga | null>(null);
  private timer: ReturnType<typeof setTimeout> | undefined;

  mostrar(d: Descarga): void {
    this.actual.set(d);
    this.programarCierre();
  }

  /** Con el mouse encima no se va; al salir vuelve a contar. */
  pausar(): void {
    clearTimeout(this.timer);
  }

  programarCierre(): void {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.cerrar(), DURACION_MS);
  }

  cerrar(): void {
    clearTimeout(this.timer);
    this.actual.set(null);
  }
}

@Component({
  selector: 'app-ultima-descarga',
  template: `
    @if (servicio.actual(); as d) {
      <section class="ud-panel" role="status" aria-labelledby="ud-titulo" (mouseenter)="servicio.pausar()" (mouseleave)="servicio.programarCierre()">
        <header class="ud-cab">
          <h2 id="ud-titulo">{{ d.ok ? 'Última descarga' : 'No se pudo descargar' }}</h2>
          <button type="button" class="ud-cerrar" (click)="servicio.cerrar()" aria-label="Cerrar">✕</button>
        </header>
        <div class="ud-item" [class.ud-item-error]="!d.ok">
          <span class="ud-icono" aria-hidden="true">{{ icono(d.nombre) }}</span>
          <span class="ud-texto">
            <strong class="ud-nombre" [title]="d.ruta || d.nombre">{{ d.nombre }}</strong>
            <span class="ud-meta">
              @if (d.ok) {
                @if (d.tamano) { {{ tamano(d.tamano) }} · }{{ hace(d.cuando) }}
              } @else {
                La descarga se cortó
              }
            </span>
          </span>
          @if (d.ok && hayVentana()) {
            <span class="ud-acciones">
              <button type="button" class="ud-accion" (click)="mostrarEnCarpeta(d)" title="Mostrar en la carpeta" aria-label="Mostrar en la carpeta">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2V7z" /></svg>
              </button>
              <button type="button" class="ud-accion" (click)="abrir(d)" title="Abrir el archivo" aria-label="Abrir el archivo">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 01-1 1H5a1 1 0 01-1-1V7a1 1 0 011-1h5" /></svg>
              </button>
            </span>
          }
        </div>
      </section>
    }
  `,
  styles: `
    .ud-panel {
      position: fixed; top: 4.25rem; right: 1rem; z-index: 60; width: min(22rem, calc(100vw / var(--zoom) - 2rem));
      background: #1f1f1f; color: #f3f3f3; border-radius: 0.6rem; box-shadow: 0 10px 30px rgb(0 0 0 / 0.35);
      overflow: hidden; animation: ud-entrar 0.18s ease-out;
    }
    @keyframes ud-entrar { from { opacity: 0; transform: translateY(-6px); } }
    .ud-cab { display: flex; align-items: center; justify-content: space-between; padding: 0.65rem 0.75rem 0.4rem 1rem; }
    .ud-cab h2 { margin: 0; font-size: 0.95rem; font-weight: 600; }
    .ud-cerrar, .ud-accion {
      display: inline-flex; align-items: center; justify-content: center; width: 2rem; height: 2rem;
      border: 0; border-radius: 0.4rem; background: transparent; color: inherit; cursor: pointer;
    }
    .ud-cerrar:hover, .ud-accion:hover { background: rgb(255 255 255 / 0.1); }
    .ud-cerrar:focus-visible, .ud-accion:focus-visible { outline: 2px solid #60a5fa; outline-offset: 1px; }
    .ud-accion svg { width: 1.15rem; height: 1.15rem; }
    .ud-item { display: flex; align-items: flex-start; gap: 0.75rem; margin: 0 0.4rem 0.5rem; padding: 0.6rem; border-radius: 0.45rem; background: rgb(255 255 255 / 0.06); }
    .ud-icono {
      flex: none; display: inline-flex; align-items: center; justify-content: center; width: 1.9rem; height: 1.9rem;
      border-radius: 0.3rem; background: #1d6f42; color: #fff; font-size: 0.7rem; font-weight: 700;
    }
    .ud-item-error .ud-icono { background: var(--color-error-texto); }
    .ud-texto { min-width: 0; flex: 1; display: flex; flex-direction: column; gap: 0.2rem; }
    .ud-nombre {
      font-weight: 600; font-size: 0.875rem; line-height: 1.3; overflow-wrap: anywhere;
      display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden;
    }
    .ud-meta { font-size: 0.78rem; color: #b5b5b5; }
    .ud-acciones { flex: none; display: flex; gap: 0.15rem; }
  `,
})
export class UltimaDescarga {
  protected readonly servicio = inject(UltimaDescargaService);
  /** «Abrir» y «Mostrar en carpeta» solo existen en la app de escritorio. */
  protected hayVentana(): boolean {
    // pywebview agrega su api después de cargar la página: se pregunta al mostrar.
    return !!apiVentana()?.abrir_descarga;
  }
  protected readonly tamano = tamanoLegible;

  protected icono(nombre: string): string {
    const ext = /\.([a-z0-9]+)$/i.exec(nombre)?.[1]?.toLowerCase() ?? '';
    return ext.startsWith('xls') ? 'XLS' : ext === 'csv' ? 'CSV' : ext === 'zip' ? 'ZIP' : ext === 'pdf' ? 'PDF' : '⬇';
  }

  protected hace(cuando: Date): string {
    const min = Math.floor((Date.now() - cuando.getTime()) / 60_000);
    return min < 1 ? 'Recién' : min === 1 ? 'Hace 1 minuto' : `Hace ${min} minutos`;
  }

  protected abrir(d: Descarga): void {
    void apiVentana()?.abrir_descarga?.(d.ruta);
  }

  protected mostrarEnCarpeta(d: Descarga): void {
    void apiVentana()?.mostrar_descarga?.(d.ruta);
  }
}
