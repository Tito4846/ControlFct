import { NgTemplateOutlet } from '@angular/common';
import { Component, HostListener, computed, inject, output, signal } from '@angular/core';
import { AlertasService } from '../../core/ui/alertas.service';
import { aTexto } from './logica';
import { EstadoHistorial, HistorialConversor, RegistroHistorial, textoEstados } from './historial';

/** Una foto con varios tiques: una sola tarjeta con todos. */
export interface FotoDelHistorial {
  grupo: string;
  nombre: string;
  /** Sus tiques, en el orden de la foto. */
  tiques: RegistroHistorial[];
}

/** Una tarjeta: un comprobante suelto o una foto con sus tiques. */
type Entrada = { foto: null; h: RegistroHistorial; id: string } | { foto: FotoDelHistorial; h: RegistroHistorial; id: string };

/** Un día del historial: «Hoy · 01/12», con sus comprobantes. */
interface GrupoHistorial {
  dia: string;
  titulo: string;
  entradas: Entrada[];
}

/**
 * El historial del Conversor en un panel que se abre desde la derecha, encima de la
 * pantalla (no le quita lugar al editor). Se cierra con la ×, con Esc o tocando afuera.
 * Guarda los datos extraídos, no los archivos: tocar una tarjeta los carga en el editor.
 */
@Component({
  selector: 'app-historial-panel',
  imports: [NgTemplateOutlet],
  styles: `
    :host { --h-borde: var(--color-borde); --h-tenue: var(--color-tenue); --h-suave: #475569; --h-acento: var(--color-acento); --h-acento-suave: #eff6ff; --h-ok: var(--color-ok); --h-aviso: #b45309; --h-aviso-suave: #fffbeb; }
    .fondo { position: fixed; inset: 0; z-index: 60; background: rgba(15, 23, 42, .28); animation: aparece .15s ease-out; }
    .panel { position: fixed; top: 0; right: 0; bottom: 0; z-index: 61; display: flex; flex-direction: column; width: min(440px, calc(100vw / var(--zoom))); background: var(--color-panel); border-left: 1px solid var(--h-borde); box-shadow: -12px 0 32px rgba(15, 23, 42, .14); animation: entra .18s ease-out; font-size: .92rem; color: var(--color-texto); }
    @keyframes aparece { from { opacity: 0; } }
    @keyframes entra { from { transform: translateX(24px); opacity: 0; } }
    .cab { display: flex; flex-direction: column; gap: 10px; padding: 16px 16px 12px; border-bottom: 1px solid var(--h-borde); }
    .titulo { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; }
    .titulo h2 { margin: 0; font-size: 1.05rem; font-weight: 700; }
    .sub { margin: 2px 0 0; font-size: .78rem; color: var(--h-tenue); }
    .x { flex: none; display: inline-grid; place-items: center; width: 30px; height: 30px; border: 0; border-radius: 6px; background: transparent; color: var(--color-tenue); cursor: pointer; }
    .x:hover { background: var(--color-panel-alt); color: var(--color-texto); }
    .x svg { width: 14px; height: 14px; }
    .buscar { width: 100%; height: 36px; padding: 0 10px; border: 1px solid var(--color-borde-input); border-radius: 8px; font: inherit; font-size: .9rem; }
    .buscar:focus { outline: 2px solid var(--h-acento); outline-offset: -1px; border-color: var(--h-acento); }
    .pills { display: flex; flex-wrap: wrap; gap: 6px; }
    .pill { padding: 4px 12px; border: 1px solid var(--h-borde); border-radius: 999px; background: var(--color-panel); color: var(--h-suave); font: inherit; font-size: .8rem; font-weight: 600; cursor: pointer; }
    .pill:hover { border-color: var(--color-borde-input); color: var(--color-texto); }
    .pill[aria-pressed='true'] { border-color: var(--h-acento); background: var(--h-acento-suave); color: var(--h-acento); }
    .lista { flex: 1; overflow-y: auto; }
    ul { margin: 0; padding: 0; list-style: none; }
    .dia { position: sticky; top: 0; z-index: 1; margin: 0; padding: 8px 16px 6px; background: var(--color-panel-alt); border-bottom: 1px solid #f1f5f9; font-size: .74rem; font-weight: 700; letter-spacing: .02em; color: var(--h-tenue); text-transform: uppercase; }
    li { display: flex; align-items: stretch; border-bottom: 1px solid #f1f5f9; }
    li:hover { background: var(--color-panel-alt); }
    .item { flex: 1; min-width: 0; display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 4px 12px; padding: 10px 4px 10px 16px; border: 0; background: none; font: inherit; color: inherit; text-align: left; cursor: pointer; }
    .borrar { flex: none; display: grid; place-items: center; width: 34px; border: 0; background: none; color: #cbd5e1; cursor: pointer; }
    li:hover .borrar { color: var(--color-tenue); }
    .borrar:hover { color: var(--color-error, #dc2626) !important; background: #fef2f2; }
    .borrar svg { width: 15px; height: 15px; }
    .acciones-cab { display: flex; align-items: center; gap: 4px; }
    .vaciar { border: 0; background: none; padding: 4px 6px; border-radius: 6px; color: var(--h-tenue); font: inherit; font-size: .78rem; font-weight: 600; cursor: pointer; white-space: nowrap; }
    .vaciar:hover { color: var(--color-error, #dc2626); background: #fef2f2; }
    .razon { min-width: 0; font-weight: 600; overflow-wrap: anywhere; }
    .total { font-weight: 700; font-variant-numeric: tabular-nums; white-space: nowrap; text-align: right; }
    .meta { min-width: 0; font-size: .8rem; color: var(--h-tenue); font-variant-numeric: tabular-nums; }
    .der { display: flex; align-items: center; justify-content: flex-end; gap: 6px; }
    .badge { flex: none; padding: 1px 8px; border-radius: 999px; background: var(--h-acento-suave); color: var(--h-acento); font-size: .72rem; font-weight: 600; white-space: nowrap; }
    .badge.xubio { background: var(--color-ok-suave); color: var(--h-ok); }
    .badge.duplicado { background: var(--h-aviso-suave); color: var(--h-aviso); }
    .chevron { flex: none; width: 14px; height: 14px; color: var(--color-tenue); }
    .item:hover .chevron { color: var(--h-suave); }
    /* Una foto con varios tiques: la tarjeta agrupada y, desplegados, sus tiques con sangría. */
    li.foto .razon { display: inline-flex; align-items: center; gap: 6px; }
    .ic-foto { color: var(--h-acento); }
    .desplegar { flex: none; display: grid; place-items: center; width: 30px; border: 0; background: none; color: var(--color-tenue); cursor: pointer; }
    .desplegar:hover { color: var(--color-texto); background: var(--color-panel-alt); }
    .desplegar svg { width: 15px; height: 15px; transition: transform .15s; }
    li.hijo { background: var(--color-panel-alt); }
    li.hijo .item { padding-left: 34px; }
    .n { display: inline-grid; place-items: center; min-width: 18px; height: 18px; margin-right: 6px; padding: 0 4px; border-radius: 999px; background: var(--h-acento-suave); color: var(--h-acento); font-size: .72rem; font-weight: 700; vertical-align: 1px; }
    .vacio { padding: 24px 16px; color: var(--h-tenue); font-size: .86rem; text-align: center; }
    :is(button, input):focus-visible { outline: 2px solid var(--h-acento); outline-offset: -2px; }
  `,
  template: `
    <div class="fondo" (click)="cerrar.emit()" aria-hidden="true"></div>
    <aside class="panel" role="dialog" aria-modal="true" aria-labelledby="hist-t" aria-describedby="hist-sub">
      <header class="cab">
        <div class="titulo">
          <div>
            <h2 id="hist-t">Historial de comprobantes</h2>
            <p id="hist-sub" class="sub">Datos extraídos de tus comprobantes, con la imagen o el PDF original para verlo al reabrir.</p>
          </div>
          <div class="acciones-cab">
            @if (historial.cantidad()) {
              <button type="button" class="vaciar" (click)="vaciar()">Vaciar historial</button>
            }
            <button type="button" class="x" (click)="cerrar.emit()" aria-label="Cerrar el historial">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.25" stroke-linecap="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12" /></svg>
            </button>
          </div>
        </div>
        <input class="buscar" type="search" placeholder="Buscar proveedor, CUIT o número…" aria-label="Buscar en el historial" [value]="buscar()" (input)="buscar.set($any($event.target).value)" />
        <div class="pills" role="group" aria-label="Filtrar el historial">
          @for (p of filtros; track p.id) {
            <button type="button" class="pill" [attr.aria-pressed]="filtro() === p.id" (click)="filtro.set(p.id)">{{ p.texto }}</button>
          }
        </div>
      </header>
      <div class="lista">
        @for (g of grupos(); track g.dia) {
          <section [attr.aria-label]="g.titulo">
            <h3 class="dia">{{ g.titulo }}</h3>
            <ul>
              @for (e of g.entradas; track e.id) {
                @if (e.foto; as f) {
                  @let abierta = abiertas().has(f.grupo);
                  @let xubioF = todosEn(f.tiques, 'xubio');
                  <li class="foto">
                    <button type="button" class="item" (click)="reabrirFoto.emit(f)"
                      [attr.aria-label]="'Abrir la foto ' + f.nombre + ' con sus ' + f.tiques.length + ' tiques'"
                      [title]="'Abre la foto con sus ' + f.tiques.length + ' tiques, como cuando la subiste'">
                      <span class="razon"><span class="ic-foto" aria-hidden="true">▣</span> {{ f.tiques.length }} tiques · {{ f.nombre }}</span>
                      <span class="total">{{ '$ ' + importe(sumaFoto(f)) }}</span>
                      <span class="meta">{{ razonesFoto(f) }} · {{ hora(e.h.fecha) }}@if (f.tiques[0].foto?.conArchivo) { · <span title="Tiene guardada la foto entera">con archivo</span> }</span>
                      <span class="der">
                        <span class="badge" [class.xubio]="xubioF">{{ xubioF ? 'Subidos a Xubio' : 'Excel descargado' }}</span>
                        <svg class="chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.25" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6" /></svg>
                      </span>
                    </button>
                    <button type="button" class="desplegar" (click)="alternar(f.grupo)" [attr.aria-expanded]="abierta"
                      [attr.aria-label]="(abierta ? 'Ocultar' : 'Ver') + ' los ' + f.tiques.length + ' tiques de ' + f.nombre" [title]="abierta ? 'Ocultar los tiques' : 'Ver los tiques'">
                      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.25" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" [style.transform]="abierta ? 'rotate(180deg)' : null"><path d="m6 9 6 6 6-6" /></svg>
                    </button>
                    <button type="button" class="borrar" (click)="borrarFoto(f)" title="Borrar la foto y sus tiques del historial"
                      [attr.aria-label]="'Borrar del historial la foto ' + f.nombre + ' y sus ' + f.tiques.length + ' tiques'">
                      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6M10 11v6M14 11v6" /></svg>
                    </button>
                  </li>
                  @if (abierta) {
                    @for (h of f.tiques; track h.clave) {
                      <ng-container [ngTemplateOutlet]="fila" [ngTemplateOutletContext]="{ $implicit: h, hijo: true, foto: f }" />
                    }
                  }
                } @else {
                  <ng-container [ngTemplateOutlet]="fila" [ngTemplateOutletContext]="{ $implicit: e.h, hijo: false, foto: null }" />
                }
              }
            </ul>
          </section>
        } @empty {
          <p class="vacio">{{ historial.cantidad() ? 'Nada coincide con la búsqueda.' : 'Todavía no exportaste comprobantes: aparecen acá cuando los bajás a Excel o los subís a Xubio.' }}</p>
        }
      </div>
    </aside>

    <ng-template #fila let-h let-hijo="hijo" let-foto="foto">
      @let xubio = h.estados.includes('xubio');
      @let dup = duplicados().has(h.clave);
      <li [class.hijo]="hijo">
        <button type="button" class="item" (click)="foto ? reabrirFoto.emit(foto) : reabrir.emit(h)"
          [attr.aria-label]="'Abrir los datos de ' + (h.razonSocial || 'sin razón social') + ', ' + h.tipo + ' ' + h.numero"
          [title]="'Exportado ' + hora(h.fecha) + ' · ' + estados(h.estados)">
          <span class="razon">@if (hijo) { <span class="n">{{ h.foto?.n }}</span> }{{ h.razonSocial || 'Sin razón social' }}</span>
          <span class="total">{{ h.total === null ? '—' : '$ ' + importe(totalConSigno(h)) }}</span>
          <span class="meta">{{ h.tipo }} · {{ h.numero }} · {{ emision(h) ? 'emitido ' + emision(h) : hora(h.fecha) }}@if (h.conArchivo && !hijo) { · <span title="Tiene guardada la imagen o el PDF original">con archivo</span> }</span>
          <span class="der">
            @if (dup) {
              <span class="badge duplicado" title="Hay otro comprobante con el mismo número y el mismo total: revisá antes de subirlo a Xubio">Posible duplicado</span>
            }
            <span class="badge" [class.xubio]="xubio">{{ xubio ? 'Subido a Xubio' : 'Excel descargado' }}</span>
            <svg class="chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.25" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6" /></svg>
          </span>
        </button>
        <button type="button" class="borrar" (click)="borrar(h)" title="Borrar del historial"
          [attr.aria-label]="'Borrar del historial ' + h.tipo + ' ' + h.numero + (h.razonSocial ? ' de ' + h.razonSocial : '')">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6M10 11v6M14 11v6" /></svg>
        </button>
      </li>
    </ng-template>
  `,
})
export class HistorialPanel {
  protected readonly historial = inject(HistorialConversor);
  private readonly alertas = inject(AlertasService);
  readonly cerrar = output<void>();
  readonly reabrir = output<RegistroHistorial>();
  /** Una foto con varios tiques: se reabre entera, con todos. */
  readonly reabrirFoto = output<FotoDelHistorial>();
  /** Las fotos desplegadas (sus tiques a la vista en la lista). */
  protected readonly abiertas = signal<Set<string>>(new Set());

  protected readonly filtros = [
    { id: 'todos', texto: 'Todos' },
    { id: 'xubio', texto: 'Subidos a Xubio' },
    { id: 'excel', texto: 'Excel descargado' },
  ] as const;
  protected readonly buscar = signal('');
  protected readonly filtro = signal<'todos' | EstadoHistorial>('todos');
  protected readonly visibles = computed(() => {
    const q = this.buscar().trim().toLowerCase();
    const digitos = q.replace(/\D/g, '');
    const filtro = this.filtro();
    return this.historial.registros().filter((h) => {
      if (filtro !== 'todos' && !h.estados.includes(filtro)) return false;
      if (!q) return true;
      return h.razonSocial.toLowerCase().includes(q) || h.tipo.toLowerCase().includes(q)
        || (digitos.length >= 3 && (h.cuit.includes(digitos) || h.numero.replace(/\D/g, '').includes(digitos)));
    });
  });

  /**
   * Las tarjetas: los tiques de una misma foto van juntos en una sola (en el lugar del
   * más reciente), con todos los de la foto aunque el filtro deje ver solo alguno.
   */
  protected readonly entradas = computed<Entrada[]>(() => {
    const todos = this.historial.registros();
    const vistas = new Set<string>();
    const entradas: Entrada[] = [];
    for (const h of this.visibles()) {
      const g = h.foto?.grupo;
      if (!g) {
        entradas.push({ foto: null, h, id: h.clave });
        continue;
      }
      if (vistas.has(g)) continue;
      vistas.add(g);
      const tiques = todos.filter((r) => r.foto?.grupo === g).sort((a, b) => a.foto!.n - b.foto!.n);
      entradas.push(tiques.length > 1
        ? { foto: { grupo: g, nombre: h.foto!.nombre, tiques }, h, id: 'foto|' + g }
        : { foto: null, h, id: h.clave });
    }
    return entradas;
  });

  /** Por el día en que se exportó: «Hoy · 01/12», «Ayer · 30/11», «Jueves · 27/11»… */
  protected readonly grupos = computed<GrupoHistorial[]>(() => {
    const grupos: GrupoHistorial[] = [];
    for (const e of this.entradas()) {
      const dia = diaLocal(e.h.fecha);
      const ultimo = grupos[grupos.length - 1];
      if (ultimo?.dia === dia) ultimo.entradas.push(e);
      else grupos.push({ dia, titulo: tituloDia(e.h.fecha), entradas: [e] });
    }
    return grupos;
  });

  protected alternar(grupo: string): void {
    this.abiertas.update((s) => {
      const n = new Set(s);
      if (!n.delete(grupo)) n.add(grupo);
      return n;
    });
  }

  protected todosEn(tiques: RegistroHistorial[], estado: EstadoHistorial): boolean {
    return tiques.every((t) => t.estados.includes(estado));
  }

  protected sumaFoto(f: FotoDelHistorial): number {
    return Math.round(f.tiques.reduce((s, t) => s + this.totalConSigno(t), 0) * 100) / 100;
  }

  /** «LUEY GAS» o «LUEY GAS y 2 más». */
  protected razonesFoto(f: FotoDelHistorial): string {
    const nombres = [...new Set(f.tiques.map((t) => t.razonSocial).filter(Boolean))];
    if (!nombres.length) return 'Sin razón social';
    return nombres.length === 1 ? nombres[0] : `${nombres[0]} y ${nombres.length - 1} más`;
  }

  /** Mismo número (los últimos 8 dígitos) y mismo total que otro del historial. */
  protected readonly duplicados = computed(() => {
    const porClave = new Map<string, string[]>();
    for (const h of this.historial.registros()) {
      const nro = h.numero.replace(/\D/g, '').slice(-8);
      if (!nro || h.total === null) continue;
      const k = `${nro}|${h.total.toFixed(2)}`;
      porClave.set(k, [...(porClave.get(k) ?? []), h.clave]);
    }
    return new Set([...porClave.values()].filter((c) => c.length > 1).flat());
  });

  protected readonly estados = textoEstados;
  protected importe(n: number): string {
    return aTexto(n);
  }
  /** La nota de crédito con su total en negativo (se guarda en positivo). */
  protected totalConSigno(h: RegistroHistorial): number {
    return h.total !== null && h.tipo.startsWith('NC') ? -Math.abs(h.total) : (h.total ?? 0);
  }
  /** La fecha de emisión del comprobante (DD/MM/AAAA), si se leyó. */
  protected emision(h: RegistroHistorial): string {
    return /^\d{2}\/\d{2}\/\d{4}$/.test(h.lectura?.encabezado?.['fecha'] ?? '') ? h.lectura.encabezado['fecha'] : '';
  }
  /** «16:45» de cuando se exportó. */
  protected hora(iso: string): string {
    const d = new Date(iso);
    return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
  }

  /** Saca un comprobante del historial (lo ya subido a Xubio o el Excel bajado no cambian). */
  protected async borrar(h: RegistroHistorial): Promise<void> {
    const ok = await this.alertas.confirmarAccionPeligrosa(
      'Borrar del historial',
      `${h.tipo} ${h.numero}${h.razonSocial ? ' de ' + h.razonSocial : ''}. Solo se saca de esta lista: lo que ya subiste a Xubio o el Excel que bajaste no cambian.`,
      'Sí, borrar',
    );
    if (ok) this.historial.borrar(h.clave);
  }

  protected async borrarFoto(f: FotoDelHistorial): Promise<void> {
    const ok = await this.alertas.confirmarAccionPeligrosa(
      'Borrar la foto del historial',
      `${f.nombre} y sus ${f.tiques.length} tiques. Solo se sacan de esta lista: lo que ya subiste a Xubio o el Excel que bajaste no cambian.`,
      'Sí, borrar',
    );
    if (ok) this.historial.borrarVarios(f.tiques.map((t) => t.clave));
  }

  protected async vaciar(): Promise<void> {
    const n = this.historial.cantidad();
    const ok = await this.alertas.confirmarAccionPeligrosa(
      'Vaciar el historial',
      `Se borran los ${n} ${n === 1 ? 'comprobante' : 'comprobantes'} de esta lista. No se puede deshacer; lo que ya subiste a Xubio no cambia.`,
      'Sí, vaciar',
    );
    if (ok) this.historial.borrarTodo();
  }

  @HostListener('document:keydown.escape')
  protected alEscape(): void {
    // Con una confirmación abierta, Esc la cierra a ella y no al panel.
    if (document.querySelector('.swal2-container')) return;
    this.cerrar.emit();
  }
}

function diaLocal(iso: string): string {
  const d = new Date(iso);
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
}

const DIAS = ['Domingo', 'Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado'];

function tituloDia(iso: string, hoy = new Date()): string {
  const d = new Date(iso);
  const dos = (n: number) => String(n).padStart(2, '0');
  const ddmm = `${dos(d.getDate())}/${dos(d.getMonth() + 1)}`;
  const medianoche = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const dias = Math.round((medianoche(hoy) - medianoche(d)) / 86_400_000);
  if (dias === 0) return `Hoy · ${ddmm}`;
  if (dias === 1) return `Ayer · ${ddmm}`;
  if (dias > 1 && dias < 7) return `${DIAS[d.getDay()]} · ${ddmm}`;
  return `${ddmm}/${d.getFullYear()}`;
}
