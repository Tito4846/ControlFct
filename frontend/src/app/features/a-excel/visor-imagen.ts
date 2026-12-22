import { Component, DestroyRef, ElementRef, afterNextRender, computed, effect, inject, input, model, output, signal, viewChild } from '@angular/core';
import { LADO_MINIMO, SectorVista, Zona, dentroDeLaFoto, recuadroInicial, sectorCoincidente } from './sectores';
import { zoomPagina } from '../../core/ui/zoom';

const ZOOM_MAX = 4;
const PASO = 1.25;

/** Dónde va el centro de la foto en un sentido: centrada si entra, si no, sin pasarse de sus bordes. */
function dentro(centro: number, foto: number, marco: number): number {
  if (foto <= marco) return marco / 2;
  return Math.min(foto / 2, Math.max(marco - foto / 2, centro));
}

/**
 * La imagen del comprobante con zoom (botones, rueda del mouse o + / −), arrastre
 * para moverla, rotación de 90° y «100%» para volver al principio. Pensado para
 * mirar de cerca números borrosos (el 0 tachado y el 8 de las ticketeadoras). Los botones
 * están en la barra del panel (app-vista-archivo), que llama a estos métodos.
 *
 * La imagen arranca a todo el ancho y arriba; el zoom con la rueda se hace hacia
 * donde está el mouse. Con el teclado (el visor enfocado): + y − acercan y alejan,
 * las flechas mueven, 0 restablece y R rota.
 *
 * Con límites: se aleja hasta ver la foto entera y se mueve hasta sus bordes; si en un
 * sentido entra entera, queda centrada.
 *
 * Encima, el recuadro para leer una parte de la foto (una foto con varios tiques): se
 * arrastra y se agranda desde las esquinas, y acompaña el zoom y el giro porque va en la
 * misma capa que la imagen. También los sectores ya leídos, numerados (clic: su ficha).
 */
@Component({
  selector: 'app-visor-imagen',
  styles: `
    :host { display: block; position: relative; height: 100%; background: var(--color-panel-alt); }
    .vi-marco { position: relative; height: 100%; overflow: hidden; touch-action: none; cursor: grab; outline: none; user-select: none; -webkit-user-select: none; }
    .vi-marco:focus-visible { box-shadow: inset 0 0 0 2px #1d4ed8; }
    .vi-marco.arrastrando { cursor: grabbing; }
    .vi-lienzo { position: relative; transform-origin: center center; will-change: transform; }
    .vi-lienzo img { display: block; width: 100%; height: auto; user-select: none; -webkit-user-drag: none; }
    .vi-sector { position: absolute; box-sizing: border-box; border: calc(2px / var(--z)) solid #16a34a; background: rgba(22, 163, 74, .06); cursor: pointer; }
    .vi-sector.aviso { border-color: #d97706; background: rgba(217, 119, 6, .06); }
    .vi-sector.error { border-color: #dc2626; background: rgba(220, 38, 38, .06); }
    .vi-sector.activo { border-width: calc(3px / var(--z)); background: rgba(29, 78, 216, .08); }
    .vi-num { position: absolute; top: calc(4px / var(--z)); left: calc(4px / var(--z)); min-width: calc(20px / var(--z)); height: calc(20px / var(--z)); padding: 0 calc(5px / var(--z)); box-sizing: border-box; border-radius: calc(10px / var(--z)); background: #16a34a; color: #fff; font: 600 calc(12px / var(--z)) / calc(20px / var(--z)) system-ui, sans-serif; text-align: center; }
    .aviso > .vi-num { background: #d97706; }
    .error > .vi-num { background: #dc2626; }
    .activo > .vi-num { background: #1d4ed8; }
    /* El recuadro para leer: un «foco» sobre la foto (lo de afuera, apenas oscurecido), con
       borde limpio, esquinas en L para agrandarlo, su etiqueta arriba y «Leer» abajo. Los
       tamaños van divididos por el zoom para verse siempre iguales. */
    .vi-recuadro { --u: calc(1px / var(--z)); position: absolute; box-sizing: border-box; border: calc(2 * var(--u)) solid #fff; border-radius: calc(6 * var(--u));
      box-shadow: 0 0 0 calc(1.5 * var(--u)) #2563eb, 0 0 0 calc(200vmax * var(--u)) rgba(15, 23, 42, .32); cursor: move; outline: none; touch-action: none; transition: box-shadow .15s; }
    .vi-recuadro:hover, .vi-recuadro:focus-visible, .vi-recuadro.tomado { box-shadow: 0 0 0 calc(2.5 * var(--u)) #2563eb, 0 0 0 calc(200vmax * var(--u)) rgba(15, 23, 42, .4); }
    .vi-asa { position: absolute; width: calc(22 * var(--u)); height: calc(22 * var(--u)); box-sizing: border-box; border: calc(4 * var(--u)) solid #2563eb; filter: drop-shadow(0 0 calc(1 * var(--u)) rgba(255, 255, 255, .95)); }
    .vi-asa::after { content: ''; position: absolute; inset: calc(-10 * var(--u)); }
    .vi-asa.nw { left: calc(-6 * var(--u)); top: calc(-6 * var(--u)); border-right: 0; border-bottom: 0; border-top-left-radius: calc(8 * var(--u)); cursor: nwse-resize; }
    .vi-asa.ne { right: calc(-6 * var(--u)); top: calc(-6 * var(--u)); border-left: 0; border-bottom: 0; border-top-right-radius: calc(8 * var(--u)); cursor: nesw-resize; }
    .vi-asa.sw { left: calc(-6 * var(--u)); bottom: calc(-6 * var(--u)); border-right: 0; border-top: 0; border-bottom-left-radius: calc(8 * var(--u)); cursor: nesw-resize; }
    .vi-asa.se { right: calc(-6 * var(--u)); bottom: calc(-6 * var(--u)); border-left: 0; border-top: 0; border-bottom-right-radius: calc(8 * var(--u)); cursor: nwse-resize; }
    .vi-etiqueta { position: absolute; left: calc(-2 * var(--u)); bottom: calc(100% + 8 * var(--u)); display: inline-flex; align-items: center; gap: calc(6 * var(--u)); padding: calc(4 * var(--u)) calc(10 * var(--u));
      border-radius: 999px; background: #2563eb; color: #fff; font: 600 calc(12 * var(--u)) / 1.2 system-ui, sans-serif; white-space: nowrap; box-shadow: 0 calc(2 * var(--u)) calc(8 * var(--u)) rgba(15, 23, 42, .3); pointer-events: none; }
    .vi-etiqueta .n { display: inline-grid; place-items: center; min-width: calc(18 * var(--u)); height: calc(18 * var(--u)); border-radius: 999px; background: var(--color-panel); color: #2563eb; font-size: calc(11 * var(--u)); }
    .vi-leer { position: absolute; left: 50%; top: calc(100% + 10 * var(--u)); transform: translateX(-50%); display: inline-flex; align-items: center; gap: calc(6 * var(--u)); padding: calc(7 * var(--u)) calc(14 * var(--u));
      border: 0; border-radius: 999px; background: #2563eb; color: #fff; font: 600 calc(13 * var(--u)) / 1 system-ui, sans-serif; white-space: nowrap; cursor: pointer; box-shadow: 0 calc(4 * var(--u)) calc(14 * var(--u)) rgba(15, 23, 42, .35); }
    .vi-leer:hover { background: #1d4ed8; }
    /* Pegado al borde de la foto: la etiqueta y el botón van por dentro del recuadro. */
    .vi-recuadro.arriba .vi-etiqueta { bottom: auto; top: calc(8 * var(--u)); left: calc(8 * var(--u)); }
    .vi-recuadro.abajo .vi-leer { top: auto; bottom: calc(12 * var(--u)); }
    .vi-leer:disabled { opacity: .75; cursor: wait; }
    .vi-leer svg { width: calc(14 * var(--u)); height: calc(14 * var(--u)); }
    .vi-leer .giro { animation: vi-giro .8s linear infinite; }
    @keyframes vi-giro { to { transform: rotate(360deg); } }
  `,
  template: `
    <div
      #marco
      class="vi-marco"
      [class.arrastrando]="arrastrando()"
      tabindex="0"
      role="img"
      [attr.aria-label]="alt() + '. Rueda del mouse o + y − para el zoom; arrastrá o usá las flechas para moverla.'"
      (wheel)="rueda($event)"
      (pointerdown)="empezar($event)"
      (pointermove)="mover($event)"
      (pointerup)="soltar($event)"
      (pointercancel)="soltar($event)"
      (keydown)="tecla($event)"
      (dragstart)="$event.preventDefault()"
      (dblclick)="restablecer()"
    >
      <div class="vi-lienzo" [style.transform]="transformacion()" [style.--z]="zoom()">
        <img #imagen [src]="src()" (load)="alCargar()" alt="" draggable="false" />
        @for (s of sectores(); track s.archivo) {
          <div class="vi-sector" [class.aviso]="s.nivel === 'aviso'" [class.error]="s.nivel === 'error'" [class.activo]="s.activo"
            [style.left.%]="s.x * 100" [style.top.%]="s.y * 100" [style.width.%]="s.w * 100" [style.height.%]="s.h * 100"
            [title]="'Sector ' + s.n + ': clic para ver su ficha'" (click)="tocarSector(s.archivo)">
            <span class="vi-num">{{ s.n }}</span>
          </div>
        }
        @if (conRecuadro() && recuadro(); as r) {
          <div class="vi-recuadro" [class.tomado]="!!tomado" [class.arriba]="r.y < 0.06" [class.abajo]="r.y + r.h > 0.92" [style.left.%]="r.x * 100" [style.top.%]="r.y * 100" [style.width.%]="r.w * 100" [style.height.%]="r.h * 100"
            tabindex="0" role="group" aria-label="Recuadro para leer: arrastralo o movelo con las flechas; las esquinas (o Alt y las flechas) lo agrandan"
            (pointerdown)="tomar($event, 'mover')" (pointermove)="arrastrarRecuadro($event)" (pointerup)="largar($event)" (pointercancel)="largar($event)"
            (keydown)="teclaRecuadro($event)" (dblclick)="$event.stopPropagation()">
            @for (a of asas; track a) { <span class="vi-asa" [class]="'vi-asa ' + a" (pointerdown)="tomar($event, a)"></span> }
            @let p = proximo();
            <span class="vi-etiqueta" aria-hidden="true"><span class="n">{{ p.n }}</span>{{ p.releer ? 'Volver a leer el tique' : 'Tique nuevo' }}</span>
            <button type="button" class="vi-leer" [disabled]="leyendo()" (pointerdown)="$event.stopPropagation()" (dblclick)="$event.stopPropagation()" (click)="leer.emit()"
              [attr.aria-label]="p.releer ? 'Volver a leer el tique ' + p.n : 'Leer el recuadro como tique ' + p.n">
              @if (leyendo()) {
                <svg class="giro" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" aria-hidden="true"><path d="M21 12a9 9 0 1 1-6.2-8.6" /></svg> Leyendo…
              } @else {
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7V5a1 1 0 0 1 1-1h2M17 4h2a1 1 0 0 1 1 1v2M20 17v2a1 1 0 0 1-1 1h-2M7 20H5a1 1 0 0 1-1-1v-2M8 12h8" /></svg>
                {{ p.releer ? 'Releer' : 'Leer este tique' }}
              }
            </button>
          </div>
        }
      </div>
    </div>
  `,
})
export class VisorImagen {
  readonly src = input.required<string>();
  readonly alt = input('Imagen del comprobante');
  /** Los sectores ya leídos de esta foto. */
  readonly sectores = input<SectorVista[]>([]);
  /** El recuadro para leer (null: todavía no se puso; al cargar la foto se pone solo). */
  readonly recuadro = model<Zona | null>(null);
  /** Si se dibuja el recuadro (solo hace falta con varios tiques en la foto). */
  readonly conRecuadro = input(true);  /** Clic en un sector: su archivo (la lectura). */
  readonly elegir = output<string>();
  /** Se está leyendo un recuadro (el botón «Leer» del recuadro espera). */
  readonly leyendo = input(false);
  /** El botón «Leer este tique» del recuadro. */
  readonly leer = output<void>();
  /** Qué tique va a ser lo del recuadro: uno nuevo (el siguiente número) o uno ya leído que se relee. */
  protected readonly proximo = computed(() => {
    const r = this.recuadro();
    const sectores = this.sectores();
    const mismo = r ? sectorCoincidente(r, sectores) : null;
    return mismo ? { n: mismo.n, releer: true } : { n: Math.max(0, ...sectores.map((s) => s.n)) + 1, releer: false };
  });
  protected readonly asas = ['nw', 'ne', 'sw', 'se'] as const;
  protected tomado: { modo: 'mover' | 'nw' | 'ne' | 'sw' | 'se'; px: number; py: number; z: Zona; id: number } | null = null;
  /** El arrastre de la foto se movió: el clic que lo termina no elige un sector. */
  private movido = false;

  /** Con este zoom la foto entra entera en el marco (depende de su forma, del giro y del panel). */
  readonly zoomMin = signal(1);
  readonly zoomMax = ZOOM_MAX;
  readonly zoom = signal(1);
  protected readonly giro = signal(0);
  private readonly x = signal(0);
  private readonly y = signal(0);
  protected readonly arrastrando = signal(false);
  private inicio: { px: number; py: number; x: number; y: number; id: number } | null = null;

  private readonly marco = viewChild.required<ElementRef<HTMLDivElement>>('marco');
  private readonly imagen = viewChild.required<ElementRef<HTMLImageElement>>('imagen');

  readonly porcentaje = computed(() => `${Math.round(this.zoom() * 100)}%`);
  protected readonly transformacion = computed(
    () => `translate(${this.x()}px, ${this.y()}px) scale(${this.zoom()}) rotate(${this.giro()}deg)`,
  );

  constructor() {
    // Otra imagen: vuelve al principio.
    effect(() => {
      this.src();
      this.restablecer();
    });
    // El panel cambia de tamaño (pantalla completa, ventana): se vuelve a encuadrar.
    const destruir = inject(DestroyRef);
    afterNextRender(() => {
      const obs = new ResizeObserver(() => this.limitar());
      obs.observe(this.marco().nativeElement);
      destruir.onDestroy(() => obs.disconnect());
    });
  }

  acercar(): void {
    this.zoomHacia(this.zoom() * PASO);
  }

  alejar(): void {
    this.zoomHacia(this.zoom() / PASO);
  }

  protected alCargar(): void {
    this.restablecer();
    if (this.recuadro()) return;
    const img = this.imagen().nativeElement;
    this.recuadro.set(recuadroInicial(img.naturalWidth, img.naturalHeight, this.sectores().at(-1)));
  }

  /** Lo que está dentro del recuadro, derecho como se ve (con el giro), en JPEG. */
  async recortar(): Promise<Blob | null> {
    const r = this.recuadro();
    const img = this.imagen().nativeElement;
    if (!r || !img.naturalWidth) return null;
    const [sx, sy] = [Math.round(r.x * img.naturalWidth), Math.round(r.y * img.naturalHeight)];
    const [sw, sh] = [Math.max(1, Math.round(r.w * img.naturalWidth)), Math.max(1, Math.round(r.h * img.naturalHeight))];
    const giro = this.giro();
    const lienzo = document.createElement('canvas');
    [lienzo.width, lienzo.height] = giro % 180 ? [sh, sw] : [sw, sh];
    const ctx = lienzo.getContext('2d');
    if (!ctx) return null;
    ctx.fillStyle = '#fff';
    ctx.fillRect(0, 0, lienzo.width, lienzo.height);
    ctx.translate(lienzo.width / 2, lienzo.height / 2);
    ctx.rotate((giro * Math.PI) / 180);
    ctx.drawImage(img, sx, sy, sw, sh, -sw / 2, -sh / 2, sw, sh);
    return new Promise((ok) => lienzo.toBlob(ok, 'image/jpeg', 0.92));
  }

  /** Un desplazamiento en la pantalla, en fracciones de la foto sin girar. */
  private aFoto(dx: number, dy: number): [number, number] {
    const g = this.giro();
    const [lx, ly] = g === 90 ? [dy, -dx] : g === 180 ? [-dx, -dy] : g === 270 ? [-dy, dx] : [dx, dy];
    const img = this.imagen().nativeElement;
    const z = this.zoom();
    return [lx / (img.offsetWidth * z || 1), ly / (img.offsetHeight * z || 1)];
  }

  protected tomar(e: PointerEvent, modo: 'mover' | 'nw' | 'ne' | 'sw' | 'se'): void {
    const z = this.recuadro();
    e.stopPropagation();
    if (e.button !== 0 || !z || this.tomado) return;
    e.preventDefault();
    this.tomado = { modo, px: e.clientX, py: e.clientY, z, id: e.pointerId };
    (e.currentTarget as Element).setPointerCapture(e.pointerId);
  }

  protected arrastrarRecuadro(e: PointerEvent): void {
    const t = this.tomado;
    if (!t || e.pointerId !== t.id) return;
    e.stopPropagation();
    const zp = zoomPagina();
    const [fx, fy] = this.aFoto((e.clientX - t.px) / zp, (e.clientY - t.py) / zp);
    const z = t.z;
    if (t.modo === 'mover') {
      this.recuadro.set(dentroDeLaFoto({ ...z, x: z.x + fx, y: z.y + fy }));
      return;
    }
    const lim = (v: number, min: number, max: number) => Math.min(max, Math.max(min, v));
    let [izq, arr, der, aba] = [z.x, z.y, z.x + z.w, z.y + z.h];
    if (t.modo.includes('w')) izq = lim(izq + fx, 0, der - LADO_MINIMO);
    if (t.modo.includes('e')) der = lim(der + fx, izq + LADO_MINIMO, 1);
    if (t.modo.includes('n')) arr = lim(arr + fy, 0, aba - LADO_MINIMO);
    if (t.modo.includes('s')) aba = lim(aba + fy, arr + LADO_MINIMO, 1);
    this.recuadro.set({ x: izq, y: arr, w: der - izq, h: aba - arr });
  }

  protected largar(e: PointerEvent): void {
    if (!this.tomado || e.pointerId !== this.tomado.id) return;
    e.stopPropagation();
    this.tomado = null;
  }

  /** Con el recuadro enfocado, las flechas lo mueven (Mayús: más rápido; Alt: lo agrandan o achican). */
  protected teclaRecuadro(e: KeyboardEvent): void {
    const z = this.recuadro();
    const paso = e.shiftKey ? 0.05 : 0.01;
    const d: Record<string, [number, number]> = { ArrowLeft: [-paso, 0], ArrowRight: [paso, 0], ArrowUp: [0, -paso], ArrowDown: [0, paso] };
    if (!z || !d[e.key]) return;
    e.preventDefault();
    e.stopPropagation();
    const [dx, dy] = d[e.key];
    this.recuadro.set(dentroDeLaFoto(e.altKey ? { ...z, w: z.w + dx, h: z.h + dy } : { ...z, x: z.x + dx, y: z.y + dy }));
  }

  protected tocarSector(archivo: string): void {
    if (!this.movido) this.elegir.emit(archivo);
  }

  restablecer(): void {
    this.zoom.set(1);
    this.giro.set(0);
    this.x.set(0);
    this.y.set(0);
    this.limitar();
  }

  rotar(): void {
    this.giro.update((g) => (g + 90) % 360);
    this.limitar();
  }

  /** Lleva el zoom y la posición a lo permitido. */
  private limitar(): void {
    const img = this.imagen().nativeElement;
    const marco = this.marco().nativeElement;
    const [w, h, ancho, alto] = [img.offsetWidth, img.offsetHeight, marco.clientWidth, marco.clientHeight];
    if (!w || !h || !ancho || !alto) return; // Todavía no cargó o el panel está cerrado.
    const [fotoAncho, fotoAlto] = this.giro() % 180 ? [h, w] : [w, h];
    this.zoomMin.set(Math.min(1, ancho / fotoAncho, alto / fotoAlto));
    const z = Math.min(ZOOM_MAX, Math.max(this.zoomMin(), this.zoom()));
    this.zoom.set(z);
    this.x.update((x) => dentro(img.offsetLeft + w / 2 + x, fotoAncho * z, ancho) - img.offsetLeft - w / 2);
    this.y.update((y) => dentro(img.offsetTop + h / 2 + y, fotoAlto * z, alto) - img.offsetTop - h / 2);
  }

  /**
   * Cambia el zoom dejando quieto el punto (px, py) del marco (por defecto, el
   * centro de lo que se ve). La imagen escala y rota alrededor de su centro.
   */
  private zoomHacia(nuevo: number, px?: number, py?: number): void {
    const z = this.zoom();
    const z2 = Math.min(ZOOM_MAX, Math.max(this.zoomMin(), nuevo));
    if (z2 === z) return;
    const img = this.imagen().nativeElement;
    const marco = this.marco().nativeElement;
    // Centro de la imagen sin transformar (en coordenadas del marco).
    const cx = img.offsetLeft + img.offsetWidth / 2;
    const cy = img.offsetTop + img.offsetHeight / 2;
    const ax = (px ?? marco.clientWidth / 2) - cx;
    const ay = (py ?? marco.clientHeight / 2) - cy;
    this.x.set(ax - ((ax - this.x()) * z2) / z);
    this.y.set(ay - ((ay - this.y()) * z2) / z);
    this.zoom.set(z2);
    this.limitar();
  }

  protected rueda(e: WheelEvent): void {
    e.preventDefault();
    const r = this.marco().nativeElement.getBoundingClientRect();
    const factor = Math.exp(-e.deltaY * (e.deltaMode === 1 ? 0.05 : 0.0015));
    const zp = zoomPagina();
    this.zoomHacia(this.zoom() * factor, (e.clientX - r.left) / zp, (e.clientY - r.top) / zp);
  }

  protected empezar(e: PointerEvent): void {
    if (e.button !== 0) return;
    // Sin esto el navegador selecciona o arrastra la foto como archivo (sale una copia
    // transparente que se lleva fuera del cuadro). Al cancelarlo no enfoca solo: el foco
    // se pone a mano para que sigan andando el teclado (+, −, flechas).
    e.preventDefault();
    const marco = this.marco().nativeElement;
    marco.focus({ preventScroll: true });
    window.getSelection()?.removeAllRanges();
    this.inicio = { px: e.clientX, py: e.clientY, x: this.x(), y: this.y(), id: e.pointerId };
    this.movido = false;
    marco.setPointerCapture(e.pointerId);
    this.arrastrando.set(true);
  }

  protected mover(e: PointerEvent): void {
    if (!this.inicio || e.pointerId !== this.inicio.id) return;
    if (Math.abs(e.clientX - this.inicio.px) + Math.abs(e.clientY - this.inicio.py) > 4) this.movido = true;
    // El mouse se mide en la pantalla; x/y van en píxeles de la página (ver zoom.ts).
    const zp = zoomPagina();
    this.x.set(this.inicio.x + (e.clientX - this.inicio.px) / zp);
    this.y.set(this.inicio.y + (e.clientY - this.inicio.py) / zp);
    this.limitar();
  }

  protected soltar(e: PointerEvent): void {
    if (!this.inicio || e.pointerId !== this.inicio.id) return;
    this.marco().nativeElement.releasePointerCapture(e.pointerId);
    this.inicio = null;
    this.arrastrando.set(false);
  }

  protected tecla(e: KeyboardEvent): void {
    const paso = e.shiftKey ? 120 : 40;
    const acciones: Record<string, () => void> = {
      '+': () => this.acercar(),
      '=': () => this.acercar(),
      '-': () => this.alejar(),
      '0': () => this.restablecer(),
      r: () => this.rotar(),
      R: () => this.rotar(),
      ArrowLeft: () => this.x.update((v) => v + paso),
      ArrowRight: () => this.x.update((v) => v - paso),
      ArrowUp: () => this.y.update((v) => v + paso),
      ArrowDown: () => this.y.update((v) => v - paso),
    };
    const accion = acciones[e.key];
    if (!accion || e.ctrlKey || e.metaKey || e.altKey) return;
    e.preventDefault();
    accion();
    this.limitar();
  }
}
