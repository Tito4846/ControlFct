import { Component, computed, input, output, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { ResumenEjecucion } from '../../core/models';
import { ClienteDelMes, MesDelHistorial, OperacionDelMes, historialPorMes } from './historial-mes';

const FECHA = new Intl.DateTimeFormat('es-AR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });

/** Sin mayúsculas ni tildes: «piccinini» encuentra «PICCININI», «noviembre» a «Noviembre». */
export function normalizarBusqueda(s: string): string {
  return s.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase().trim();
}

/** El historial de Ejecuciones por mes y cliente: qué está al día, qué falta cargar y qué no se controló. */
@Component({
  selector: 'app-historial-por-mes',
  imports: [RouterLink],
  template: `
    @for (m of meses(); track m.clave; let primero = $first) {
      <details class="hm-mes" [open]="primero || !!busqueda() || soloPendientes() || tieneActual(m)">
        <summary>
          <svg class="hm-flecha" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 6l6 6-6 6" /></svg>
          <strong>{{ m.titulo }}</strong>
          <span class="hm-cuentas">
            @if (porResolver(m); as n) { <span class="hm-cuenta" data-tipo="pendiente">{{ n }} por resolver</span> }
            @if (m.clientes.length - porResolver(m); as n) { <span class="hm-cuenta" data-tipo="al_dia">{{ n }} al día</span> }
          </span>
        </summary>
        <ul>
          <li class="hm-titulos" aria-hidden="true"><span>Cliente</span><span>Ventas</span><span>Compras</span></li>
          @for (c of m.clientes; track c.cliente) {
            @let abierta = abiertos().has(m.clave + c.cliente);
            <li>
              <span class="hm-nombre" [title]="c.cliente">{{ c.cliente }}</span>
              @for (op of OPERACIONES; track op) {
                @let o = operacion(c, op);
                @if (o) {
                  <a class="hm-op" [class.activo]="o.id === actual()" [attr.data-estado]="o.tipo" [routerLink]="['/ejecuciones', o.id]" (click)="elegido.emit()" [title]="op + ': abrir el control del ' + fecha(o.creada)">
                    <span class="hm-op-nombre">{{ op }}</span>
                    <span class="hm-chip">{{ o.texto }}</span>
                    @if (o.corte) { <small>{{ o.corte }}</small> }
                  </a>
                } @else {
                  <span class="hm-op hm-nada" [attr.aria-label]="op + ': sin controlar'">—</span>
                }
              }
              @if (c.controles.length > 1) {
                <button type="button" class="hm-ver" [attr.aria-expanded]="abierta" (click)="alternar(m.clave + c.cliente)" [title]="(abierta ? 'Ocultar' : 'Ver') + ' los ' + c.controles.length + ' controles de este mes'" [attr.aria-label]="(abierta ? 'Ocultar' : 'Ver') + ' los ' + c.controles.length + ' controles de ' + c.cliente">
                  {{ c.controles.length }}<svg class="hm-flecha" viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6" /></svg>
                </button>
                @if (abierta) {
                  <div class="hm-controles">
                    @for (x of c.controles; track x.id) {
                      <a [class.activo]="x.id === actual()" [routerLink]="['/ejecuciones', x.id]" (click)="elegido.emit()"><strong>{{ fecha(x.creada) }}</strong> {{ x.texto }}</a>
                    }
                  </div>
                }
              }
            </li>
          }
        </ul>
        @if (m.sinControlar.length && !soloPendientes()) {
          <details class="hm-sin">
            <summary>{{ m.sinControlar.length }} {{ m.sinControlar.length === 1 ? 'cliente sin controlar' : 'clientes sin controlar' }}</summary>
            <p>{{ m.sinControlar.join(', ') }}</p>
          </details>
        }
      </details>
    } @empty {
      <p class="hm-vacio">{{ busqueda() ? 'Nada coincide con «' + busqueda() + '».' : soloPendientes() ? 'No queda nada por resolver.' : 'Todavía no hay controles con auditoría.' }}</p>
    }
  `,
  styles: `
    /* Cada mes es una tarjeta; el título queda a la vista al bajar por sus clientes. */
    .hm-mes { margin-bottom: 8px; border: 1px solid var(--color-borde); border-radius: 12px; background: var(--color-panel); }
    .hm-mes > summary { position: sticky; top: 0; z-index: 1; display: flex; align-items: center; gap: 8px; min-height: 48px; padding: 6px 14px 6px 12px; border-radius: 11px; background: var(--color-panel); cursor: pointer; list-style: none; }
    .hm-mes > summary::-webkit-details-marker { display: none; }
    .hm-mes > summary:hover { background: var(--color-acento-fondo); }
    .hm-mes[open] > summary { border-bottom: 1px solid var(--color-borde); border-radius: 11px 11px 0 0; }
    .hm-mes > summary strong { font-size: 1rem; font-weight: 800; }
    .hm-flecha { flex: none; color: var(--color-tenue); transition: transform 0.15s; }
    .hm-mes[open] > summary .hm-flecha { transform: rotate(90deg); }
    .hm-cuentas { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 4px 6px; margin-left: auto; }
    /* Los mismos colores en todo el panel: ámbar pide acción, azul espera, verde está listo. */
    .hm-cuenta, .hm-chip { padding: 2px 10px; border: 1px solid var(--color-borde); border-radius: 999px; background: var(--color-panel-alt); color: var(--color-suave); font-size: 0.82rem; font-weight: 700; line-height: 1.4; }
    .hm-cuenta { white-space: nowrap; }
    .hm-cuenta[data-tipo='pendiente'], [data-estado='pendiente'] > .hm-chip { border-color: var(--color-aviso-borde); background: var(--color-aviso-suave); color: var(--color-aviso-texto); }
    .hm-cuenta[data-tipo='al_dia'], [data-estado='al_dia'] > .hm-chip { border-color: var(--color-ok-borde); background: var(--color-ok-suave); color: var(--color-ok-texto); }
    [data-estado='subido'] > .hm-chip, [data-estado='curso'] > .hm-chip { border-color: var(--color-info-borde); background: var(--color-info-suave); color: var(--color-acento-texto); }
    /* Una fila por cliente: nombre, en qué quedó cada operación y, si hay más de un control, cuántos. */
    ul { margin: 0; padding: 0 8px 0 14px; list-style: none; }
    li { display: grid; grid-template-columns: minmax(0, 1fr) 168px 168px 44px; align-items: center; column-gap: 6px; padding: 5px 0; }
    li + li { border-top: 1px solid var(--color-borde); }
    .hm-titulos { padding: 8px 0 4px; color: var(--color-tenue); font-size: 0.8rem; font-weight: 700; }
    .hm-titulos + li { border-top: 0; }
    .hm-titulos span + span { padding-left: 8px; }
    .hm-nombre { font-size: 0.92rem; font-weight: 700; line-height: 1.3; overflow-wrap: anywhere; }
    /* relative: el nombre oculto de adentro es absoluto y sin esto le sumaba otra barra al panel. */
    .hm-op { position: relative; display: flex; flex-direction: column; align-items: flex-start; gap: 2px; min-width: 0; padding: 5px 6px; border-radius: 9px; color: var(--color-tenue); text-decoration: none; }
    .hm-op small { padding-left: 11px; font-size: 0.8rem; white-space: nowrap; }
    .hm-nada { padding-left: 17px; }
    a.hm-op:hover { background: var(--color-panel-alt); }
    a.hm-op:hover .hm-chip { border-color: currentColor; }
    a.hm-op.activo { background: var(--color-acento-fondo); box-shadow: inset 0 0 0 1px var(--color-info-borde); }
    .hm-op-nombre { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
    .hm-ver { display: inline-flex; grid-column: 4; align-items: center; justify-content: center; gap: 3px; min-height: 32px; padding: 0; border: 1px solid var(--color-borde); border-radius: 8px; background: var(--color-panel); color: var(--color-suave); font: inherit; font-size: 0.82rem; font-weight: 700; cursor: pointer; }
    .hm-ver:hover, .hm-ver[aria-expanded='true'] { border-color: var(--color-info-borde); background: var(--color-acento-fondo); color: var(--color-acento-texto); }
    .hm-ver[aria-expanded='true'] .hm-flecha { transform: rotate(180deg); }
    .hm-controles { grid-column: 1 / -1; margin: 5px 6px 5px 0; padding: 4px; border-radius: 9px; background: var(--color-panel-alt); }
    .hm-controles a { display: flex; gap: 12px; padding: 5px 8px; border-radius: 6px; color: var(--color-suave); font-size: 0.85rem; text-decoration: none; }
    .hm-controles strong { flex: none; min-width: 78px; color: var(--color-texto); font-variant-numeric: tabular-nums; }
    .hm-controles a:hover { background: var(--color-panel); }
    .hm-controles a.activo { background: var(--color-acento-fondo); box-shadow: inset 0 0 0 1px var(--color-info-borde); }
    .hm-sin { padding: 6px 14px 8px; border-top: 1px solid var(--color-borde); color: var(--color-tenue); font-size: 0.85rem; }
    .hm-sin summary { width: fit-content; padding: 4px 0; font-weight: 700; cursor: pointer; }
    .hm-sin summary:hover { color: var(--color-acento-texto); }
    .hm-sin p { margin: 2px 0 4px; line-height: 1.5; }
    .hm-vacio { margin: 20px 0; color: var(--color-tenue); text-align: center; }
    @media (max-width: 640px) {
      .hm-titulos { display: none; }
      .hm-titulos + li { border-top: 0; }
      li { grid-template-columns: 1fr 1fr 44px; padding: 8px 0; }
      .hm-nombre { grid-column: 1 / -1; grid-row: 1; padding-right: 50px; }
      .hm-ver { grid-column: 3; grid-row: 1; }
      .hm-op { padding-left: 0; }
      .hm-op-nombre { position: static; width: auto; height: auto; clip-path: none; font-size: 0.8rem; }
      .hm-nada { visibility: hidden; }
    }
  `,
})
export class HistorialPorMes {
  readonly historial = input.required<readonly ResumenEjecucion[]>();
  /** Los clientes cargados en la app, para saber cuáles faltan. */
  readonly clientes = input<readonly string[]>([]);
  readonly busqueda = input('');
  /** El control que se está mirando. */
  readonly actual = input<string>();
  /** Deja solo lo que tiene algo pendiente (cargar, corregir, consultar o volver a controlar). */
  readonly soloPendientes = input(false);
  /** Se eligió un control. */
  readonly elegido = output<void>();

  protected readonly OPERACIONES = ['Ventas', 'Compras'] as const;
  /** Los clientes con sus controles anteriores desplegados. */
  protected readonly abiertos = signal<ReadonlySet<string>>(new Set());

  private readonly todos = computed(() => {
    const meses = historialPorMes(this.historial(), this.clientes());
    if (!this.soloPendientes()) return meses;
    return meses
      .map((m) => ({ ...m, clientes: m.clientes.filter((c) => c.operaciones.some((o) => o.tipo !== 'al_dia')) }))
      .filter((m) => m.clientes.length);
  });

  /** Busca por mes (queda entero) o por cliente (quedan solo los que coinciden). */
  protected readonly meses = computed(() => {
    const q = normalizarBusqueda(this.busqueda());
    if (!q) return this.todos();
    const va = (t: string) => normalizarBusqueda(t).includes(q);
    return this.todos().flatMap((m) => {
      if (va(m.titulo)) return [m];
      const clientes = m.clientes.filter((c) => va(c.cliente));
      const sinControlar = m.sinControlar.filter(va);
      return clientes.length || sinControlar.length ? [{ ...m, clientes, sinControlar }] : [];
    });
  });

  protected operacion(c: ClienteDelMes, op: OperacionDelMes['operacion']): OperacionDelMes | undefined {
    return c.operaciones.find((o) => o.operacion === op);
  }

  protected alternar(clave: string): void {
    const abiertos = new Set(this.abiertos());
    if (!abiertos.delete(clave)) abiertos.add(clave);
    this.abiertos.set(abiertos);
  }

  protected tieneActual(m: MesDelHistorial): boolean {
    return m.clientes.some((c) => c.controles.some((x) => x.id === this.actual()));
  }

  /** Los clientes del mes a los que todavía les falta algo. */
  protected porResolver(m: MesDelHistorial): number {
    return m.clientes.filter((c) => c.operaciones.some((o) => o.tipo !== 'al_dia')).length;
  }

  protected fecha(iso: string): string {
    const d = new Date(iso);
    return isNaN(d.getTime()) ? '' : FECHA.format(d).replace(',', '');
  }
}
