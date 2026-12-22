import { ChangeDetectionStrategy, Component, ElementRef, afterNextRender, computed, effect, inject, input, model, output, signal, viewChild } from '@angular/core';
import { DomSanitizer } from '@angular/platform-browser';
import { SectorVista, Zona } from './sectores';
import { VisorImagen } from './visor-imagen';

/**
 * El archivo original (foto o PDF) al lado de lo leído, con zoom y pantalla completa.
 * El PDF va con el visor del navegador; las fotos, con el visor de zoom (rueda hacia el
 * mouse, arrastre y teclado: + − flechas 0 R).
 *
 * En las fotos, «Leer recuadro» manda lo que está dentro del recuadro (ver VisorImagen)
 * para leerlo como un comprobante aparte: un sector de la foto.
 */
@Component({
  selector: 'app-vista-archivo',
  imports: [VisorImagen],
  changeDetection: ChangeDetectionStrategy.OnPush,
  styles: `
    :host { display: block; }
    @media (min-width: 1001px) { :host { position: sticky; top: 12px; } }
    /* Un <dialog>: abierto en el lugar; en pantalla completa, modal (por encima del encabezado y de todo). */
    .va { position: static; margin: 0; padding: 0; width: 100%; max-width: none; max-height: none; color: inherit; border: 1px solid var(--color-borde); border-radius: 10px; background: var(--color-panel-alt); overflow: hidden; }
    .va[open] { display: flex; flex-direction: column; }
    .va:modal { position: fixed; inset: 16px; width: auto; height: auto; box-shadow: 0 20px 60px rgba(15, 23, 42, .45); }
    .va::backdrop { background: rgba(15, 23, 42, .6); }
    .va-barra { display: flex; align-items: center; gap: 4px; padding: 6px 8px; background: var(--color-panel); border-bottom: 1px solid var(--color-borde); font-size: .8rem; }
    .va-barra button { min-width: 30px; height: 28px; padding: 0 8px; border: 1px solid var(--color-borde); border-radius: 6px; background: var(--color-panel); cursor: pointer; font-weight: 600; }
    .va-barra button:hover { background: var(--color-panel-alt); }
    .va-barra .pct { min-width: 46px; text-align: center; font-variant-numeric: tabular-nums; color: var(--color-suave); }
    .va-barra .sep { flex: 1; }
    .va-barra .va-leer { color: #1d4ed8; border-color: #93c5fd; }
    .va-barra .va-leer:disabled { opacity: .6; cursor: wait; }
    .va-foto { display: block; height: calc(100vh / var(--zoom) - 180px); min-height: 320px; }
    @media (max-width: 1000px) { .va-foto { height: calc(60vh / var(--zoom)); } }
    .va:modal .va-foto { height: auto; flex: 1; }
    iframe { display: block; width: 100%; height: calc(100vh / var(--zoom) - 200px); border: 0; }
    .va:modal iframe { flex: 1; height: auto; }
  `,
  template: `
    <dialog #dlg class="va" [attr.aria-label]="'El archivo original: ' + nombre()" (close)="alCerrar()" (click)="fuera($event)">
      <div class="va-barra">
        @if (foto(); as f) {
          <button type="button" (click)="f.alejar()" [disabled]="f.zoom() <= f.zoomMin()" aria-label="Alejar" title="Alejar (−)">−</button>
          <span class="pct" aria-live="polite">{{ f.porcentaje() }}</span>
          <button type="button" (click)="f.acercar()" [disabled]="f.zoom() >= f.zoomMax" aria-label="Acercar" title="Acercar (+)">+</button>
          <button type="button" (click)="f.restablecer()" title="La foto entera a la vista (0)">Ajustar</button>
          <button type="button" (click)="f.rotar()" aria-label="Rotar 90 grados" title="Rotar 90° (R)">⟳ 90°</button>
        } @else {
          <button type="button" (click)="cambiar(-25)" [disabled]="zoom() <= 25" aria-label="Alejar">−</button>
          <span class="pct" aria-live="polite">{{ zoom() }}%</span>
          <button type="button" (click)="cambiar(25)" [disabled]="zoom() >= 400" aria-label="Acercar">+</button>
          <button type="button" (click)="zoom.set(100)" title="La hoja entera a la vista">Ajustar</button>
        }
        <span class="sep"></span>
        @if (foto()) {
          @if (mostrarRecuadro()) {
            <button type="button" class="va-leer" (click)="leerRecuadro()" [disabled]="leyendo() || recortando()"
              title="Lee solo lo que está dentro del recuadro azul, como un comprobante aparte (un sector de la foto)">
              {{ leyendo() || recortando() ? 'Leyendo…' : 'Leer recuadro' }}
            </button>
          } @else {
            <button type="button" class="va-leer" (click)="forzado.set(true)"
              title="En la foto se vio un solo tique. Si tiene más, mostrá el recuadro azul para leerlos de a uno">
              Leer por partes
            </button>
          }
        }
        <button type="button" (click)="grande.set(!grande())" [attr.aria-pressed]="grande()">{{ grande() ? 'Cerrar' : 'Pantalla completa' }}</button>
      </div>
      @if (tipo() === 'imagen') {
        <app-visor-imagen class="va-foto" [src]="url()" [alt]="nombre()" [sectores]="sectores()" [(recuadro)]="recuadro" [conRecuadro]="mostrarRecuadro()" (elegir)="elegirSector.emit($event)"
          [leyendo]="leyendo() || recortando()" (leer)="leerRecuadro()" />
      } @else {
        <iframe [src]="pdf()" [title]="nombre()"></iframe>
      }
    </dialog>
  `,
})
export class VistaArchivo {
  private readonly sanitizer = inject(DomSanitizer);
  readonly url = input.required<string>();
  readonly tipo = input.required<'imagen' | 'pdf'>();
  readonly nombre = input('');
  /** Los sectores ya leídos de la foto y el recuadro para leer otro. */
  readonly sectores = input<SectorVista[]>([]);
  readonly recuadro = model<Zona | null>(null);
  readonly leyendo = input(false);
  /** Hay más de un tique en la foto: va el recuadro azul. Con uno solo no se muestra (salvo que se pida con «Leer por partes»). */
  readonly varios = input(true);
  /** «Leer por partes»: el recuadro a pedido, aunque se haya visto un solo tique. */
  protected readonly forzado = signal(false);
  protected readonly mostrarRecuadro = computed(() => this.varios() || this.forzado());
  /** El recorte del recuadro, para leerlo aparte. */
  readonly leer = output<{ recorte: Blob; zona: Zona }>();
  readonly elegirSector = output<string>();

  protected readonly zoom = signal(100);
  protected readonly grande = signal(false);
  protected readonly foto = viewChild(VisorImagen);

  /** El visor de PDF del navegador toma el zoom del «#zoom=». */
  protected readonly pdf = computed(() => this.sanitizer.bypassSecurityTrustResourceUrl(`${this.url()}#zoom=${this.zoom() === 100 ? 'page-width' : this.zoom()}`));

  constructor() {
    afterNextRender(() => this.abrir(this.grande()));
    effect(() => {
      const grande = this.grande();
      if (this.dlg().nativeElement.isConnected) this.abrir(grande);
    });
    // Archivo nuevo: vuelve al ancho del panel (la foto la reinicia su visor).
    effect(() => {
      this.url();
      this.zoom.set(100);
      this.forzado.set(false);
    });
  }

  private readonly dlg = viewChild.required<ElementRef<HTMLDialogElement>>('dlg');

  /** Abre el diálogo en el lugar o como modal (hay que cerrarlo para cambiar de modo). */
  private abrir(modal: boolean): void {
    const d = this.dlg().nativeElement;
    if (d.open && d.matches(':modal') === modal) return;
    if (d.open) d.close();
    if (modal) d.showModal();
    else d.show();
  }

  /** Esc o «Cerrar» en pantalla completa: vuelve al lugar. */
  protected alCerrar(): void {
    // El «close» llega después: si ya se volvió a abrir (cambio de modo), no es un cierre.
    if (this.dlg().nativeElement.open) return;
    this.grande.set(false);
    this.abrir(false);
  }

  /** Clic en el fondo oscuro. */
  protected fuera(ev: MouseEvent): void {
    if (this.grande() && ev.target === this.dlg().nativeElement) this.grande.set(false);
  }

  /** Armar el recorte tarda un momento: el botón ya dice «Leyendo…» y no se lee dos veces. */
  protected readonly recortando = signal(false);

  protected async leerRecuadro(): Promise<void> {
    if (this.recortando() || this.leyendo()) return;
    this.recortando.set(true);
    try {
      const zona = this.recuadro();
      const recorte = await this.foto()?.recortar();
      if (zona && recorte) this.leer.emit({ recorte, zona });
    } finally {
      this.recortando.set(false);
    }
  }

  protected cambiar(paso: number): void {
    this.zoom.update((z) => Math.min(400, Math.max(25, z + paso)));
  }
}
