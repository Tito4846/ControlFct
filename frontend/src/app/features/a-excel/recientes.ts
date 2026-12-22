import { Component, computed, inject, output } from '@angular/core';
import { HistorialConversor, RegistroHistorial, fechaCorta } from './historial';
import { aTexto } from './logica';

const CUANTOS = 5;

/**
 * «Últimos comprobantes» debajo del cuadro para arrastrar archivos: lo último que se
 * bajó a Excel o se subió a Xubio, para reabrirlo sin buscarlo en el historial.
 */
@Component({
  selector: 'app-recientes-conversor',
  styles: `
    :host { display: block; width: 100%; max-width: 680px; margin: 20px auto auto; }
    .rc-cab { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; margin: 0 2px 8px; }
    .rc-cab h2 { margin: 0; font-size: 0.95rem; font-weight: 800; }
    ul { margin: 0; padding: 0; list-style: none; border: 1px solid var(--color-borde); border-radius: 10px; background: var(--color-panel); overflow: hidden; }
    li + li { border-top: 1px solid var(--color-borde); }
    button.rc-fila { display: grid; grid-template-columns: 1fr auto auto; align-items: center; gap: 4px 14px; width: 100%; padding: 9px 14px; border: 0; background: none; color: inherit; font: inherit; text-align: left; cursor: pointer; }
    button.rc-fila:hover, button.rc-fila:focus-visible { background: var(--color-panel-alt); }
    .rc-nombre { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 700; }
    .rc-meta { grid-column: 1; color: var(--color-tenue); font-size: 0.84rem; }
    .rc-total { grid-row: 1 / span 2; grid-column: 2; font-variant-numeric: tabular-nums; font-weight: 700; }
    .rc-estado { grid-row: 1 / span 2; grid-column: 3; padding: 2px 8px; border-radius: 999px; background: var(--color-info-suave); color: var(--color-acento-texto); font-size: 0.78rem; font-weight: 700; white-space: nowrap; }
    .rc-estado.xubio { background: var(--color-ok-suave); color: var(--color-ok-texto); }
  `,
  template: `
    @if (ultimos().length) {
      <div class="rc-cab">
        <h2>Últimos comprobantes</h2>
        @if (historial.cantidad() > ultimos().length) {
          <button type="button" class="mf-btn-link text-xs" (click)="verTodo.emit()">Ver todo el historial ({{ historial.cantidad() }})</button>
        }
      </div>
      <ul>
        @for (h of ultimos(); track h.clave) {
          <li>
            <button type="button" class="rc-fila" (click)="reabrir.emit(h)" [title]="'Reabrir ' + h.tipo + ' ' + h.numero">
              <span class="rc-nombre">{{ h.razonSocial || h.archivo }}</span>
              <span class="rc-meta">{{ h.tipo }} {{ h.numero }}{{ h.empresa ? ' · ' + h.empresa : '' }} · {{ fecha(h.fecha) }}</span>
              <span class="rc-total">{{ h.total === null ? '—' : '$ ' + importe(h) }}</span>
              <span class="rc-estado" [class.xubio]="h.estados.includes('xubio')">{{ h.estados.includes('xubio') ? 'Subido a Xubio' : 'Excel' }}</span>
            </button>
          </li>
        }
      </ul>
    }
  `,
})
export class RecientesConversor {
  protected readonly historial = inject(HistorialConversor);
  readonly reabrir = output<RegistroHistorial>();
  readonly verTodo = output<void>();

  protected readonly ultimos = computed(() => this.historial.registros().slice(0, CUANTOS));
  protected readonly fecha = fechaCorta;

  /** La nota de crédito, en negativo (se guarda en positivo). */
  protected importe(h: RegistroHistorial): string {
    const total = h.total ?? 0;
    return aTexto(h.tipo.startsWith('NC') ? -Math.abs(total) : total);
  }
}
