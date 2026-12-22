import { Component, Injectable, inject, signal } from '@angular/core';

/** Cómo terminó: importado, cargado esperando «Importar» o sin poder confirmarlo. */
export type ResultadoSubida = 'importado' | 'cargado' | 'revisar';

export interface Subida {
  empresa: string;
  operacion: 'Ventas' | 'Compras';
  comprobantes: number;
  periodo: string;
  resultado: ResultadoSubida;
  /** ISO. */
  fecha: string;
}

const CLAVE = 'cf-subidas-xubio';
const MAXIMO = 10;

function leer(): Subida[] {
  try {
    const datos = JSON.parse(localStorage.getItem(CLAVE) ?? '[]');
    return Array.isArray(datos) ? (datos as Subida[]) : [];
  } catch {
    return [];
  }
}

/** Las últimas subidas a Xubio de «Subir a Xubio» (en este navegador). */
@Injectable({ providedIn: 'root' })
export class SubidasRecientes {
  readonly lista = signal<Subida[]>(leer());

  anotar(s: Omit<Subida, 'fecha'>): void {
    const nueva = [{ ...s, fecha: new Date().toISOString() }, ...this.lista()].slice(0, MAXIMO);
    this.lista.set(nueva);
    try {
      localStorage.setItem(CLAVE, JSON.stringify(nueva));
    } catch {
      /* sin almacenamiento: dura hasta cerrar la ventana */
    }
  }
}

const TEXTO: Record<ResultadoSubida, string> = {
  importado: 'Importado',
  cargado: 'Cargado, falta «Importar»',
  revisar: 'Revisar en Xubio',
};

/** «Últimas subidas» en la pantalla vacía de «Subir a Xubio». */
@Component({
  selector: 'app-subidas-recientes',
  styles: `
    :host { display: block; width: 100%; max-width: 520px; margin-top: 18px; text-align: left; }
    h3 { margin: 0 0 6px; font-size: 0.9rem; font-weight: 800; color: var(--color-texto); }
    ul { margin: 0; padding: 0; list-style: none; border: 1px solid var(--color-borde); border-radius: 10px; background: var(--color-panel); }
    li { display: grid; grid-template-columns: 1fr auto; gap: 2px 12px; align-items: center; padding: 8px 12px; }
    li + li { border-top: 1px solid var(--color-borde); }
    .sr-nombre { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 700; color: var(--color-texto); }
    .sr-meta { color: var(--color-tenue); font-size: 0.84rem; }
    .sr-estado { grid-row: 1 / span 2; grid-column: 2; padding: 2px 8px; border-radius: 999px; font-size: 0.78rem; font-weight: 700; white-space: nowrap; background: var(--color-aviso-suave); color: var(--color-aviso-texto); }
    .sr-estado.importado { background: var(--color-ok-suave); color: var(--color-ok-texto); }
  `,
  template: `
    @if (subidas.lista().length) {
      <h3>Últimas subidas</h3>
      <ul>
        @for (s of subidas.lista().slice(0, 5); track s.fecha) {
          <li>
            <span class="sr-nombre">{{ s.empresa }}</span>
            <span class="sr-meta">{{ s.operacion }} · {{ s.comprobantes }} {{ s.comprobantes === 1 ? 'comprobante' : 'comprobantes' }}{{ s.periodo ? ' · ' + periodo(s.periodo) : '' }} · {{ fecha(s.fecha) }}</span>
            <span class="sr-estado" [class.importado]="s.resultado === 'importado'">{{ texto[s.resultado] }}</span>
          </li>
        }
      </ul>
    }
  `,
})
export class SubidasRecientesLista {
  protected readonly subidas = inject(SubidasRecientes);
  protected readonly texto = TEXTO;

  /** «112026» → «11/2026»; otro formato queda como vino. */
  protected periodo(p: string): string {
    return /^\d{6}$/.test(p) ? `${p.slice(0, 2)}/${p.slice(2)}` : p;
  }

  protected fecha(iso: string): string {
    const d = new Date(iso);
    const dos = (n: number) => String(n).padStart(2, '0');
    return `${dos(d.getDate())}/${dos(d.getMonth() + 1)} ${dos(d.getHours())}:${dos(d.getMinutes())}`;
  }
}
