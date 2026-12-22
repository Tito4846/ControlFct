import { Component, DestroyRef, ElementRef, computed, effect, inject, output, signal, viewChild } from '@angular/core';

export const URL_CLAVES_GEMINI = 'https://aistudio.google.com/api-keys';

interface PasoDemo {
  titulo: string;
  texto: string;
  /** Cuánto se acerca la cámara al botón (en pantallas angostas no se acerca). */
  zoom: number;
}

/** Cada paso: qué se hace y por qué. Los botones van como los muestra Google (en inglés). */
export const PASOS_GEMINI: PasoDemo[] = [
  { titulo: 'Entrá a Google AI Studio', zoom: 1.2, texto: 'Abrí aistudio.google.com/api-keys e iniciá sesión con tu cuenta de Google. La primera vez te pide aceptar los términos.' },
  { titulo: 'Tocá «Create API key»', zoom: 1.4, texto: 'Es «Crear clave de API», en la pantalla «API keys».' },
  { titulo: 'Elegí «Create project»', zoom: 1.4, texto: 'Toda clave va dentro de un proyecto: en la lista elegí «Create project» (crear proyecto). Si ya tenés uno, podés usarlo y saltear el paso que sigue.' },
  { titulo: 'Ponele nombre al proyecto', zoom: 1.4, texto: 'Cualquiera sirve, por ejemplo «Conversor de facturas». Después tocá «Create project».' },
  { titulo: 'Tocá «Create key»', zoom: 1.4, texto: 'Con el proyecto elegido, Google crea la clave en unos segundos.' },
  { titulo: 'Copiá la clave', zoom: 1.4, texto: 'Tocá el ícono de copiar. La clave es larga y suele empezar con «AQ.». Cuidala como una contraseña: no la mandes por mail ni por chat.' },
  { titulo: 'Pegala en la app', zoom: 1.3, texto: 'Volvé acá, abrí «Clave de Gemini», pegala y tocá «Probar y guardar». La app la prueba con Google antes de guardarla.' },
];

const PROYECTO = 'Conversor de facturas';
const CLAVE = 'AQ.Ejemplo-no-es-real…';
/** Cada cuánto avanza la reproducción. */
const TIC_MS = 50;
/** Cuándo sale el cursor hacia el botón, cuándo se empieza a escribir y cuánto dura el clic. */
const SALE_MS = 500;
const ESCRIBE_MS = 1500;
const CLIC_MS = 600;

/** Lo que dura un paso: lo que se tarda en leerlo. */
export function duracionPaso(paso: number): number {
  const ms = Math.max(4500, 2200 + PASOS_GEMINI[paso].texto.length * 40);
  return Math.ceil(ms / TIC_MS) * TIC_MS;
}

function minutos(ms: number): string {
  const seg = Math.floor(ms / 1000);
  return `${Math.floor(seg / 60)}:${String(seg % 60).padStart(2, '0')}`;
}

/**
 * «Video» de cómo sacar la clave de Gemini: se reproduce solo, con un cursor que va a cada
 * botón y hace clic, subtítulos, pausa y una barra para saltar de paso. No es un archivo de
 * video: las pantallas son dibujadas (no son las de Google), así no pesa y se ve nítido.
 * La clave que aparece es inventada; no abre ni guarda nada.
 */
@Component({
  selector: 'app-demo-gemini',
  styles: `
    .dg { width: min(62rem, calc(100vw / var(--zoom) - 2rem)); max-height: calc(100dvh / var(--zoom) - 1.5rem); overflow: auto; }
    .dg-fondo { position: relative; height: clamp(300px, calc(100dvh / var(--zoom) - 15rem), 560px); overflow: hidden; border-radius: 12px; background: var(--color-marino); cursor: pointer; user-select: none; }
    .dg-ventana { position: absolute; inset: 20px 8% 104px; display: flex; flex-direction: column; border-radius: 12px; overflow: hidden; background: var(--color-panel);
      box-shadow: 0 24px 60px rgba(8, 15, 35, .45); font-size: .86rem; transition: transform .9s cubic-bezier(.4, 0, .2, 1), transform-origin .9s cubic-bezier(.4, 0, .2, 1); }
    .dg-barra { display: flex; align-items: center; gap: 6px; padding: 8px 12px; background: var(--color-panel-alt); border-bottom: 1px solid var(--color-borde); }
    .dg-barra i { width: 9px; height: 9px; border-radius: 50%; background: #cbd5e1; flex: none; }
    .dg-url { flex: 1; min-width: 0; margin-left: 6px; padding: 3px 12px; border-radius: 99px; background: var(--color-panel); border: 1px solid var(--color-borde); font-size: .78rem; color: var(--color-tenue); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .dg-esc { position: relative; flex: 1; min-height: 0; display: flex; }
    .dg-centro { margin: auto; display: flex; flex-direction: column; align-items: center; gap: 12px; padding: 16px; text-align: center; }
    .dg-lado { width: 150px; flex: none; display: flex; flex-direction: column; gap: 4px; padding: 16px 10px; border-right: 1px solid var(--color-borde); color: var(--color-tenue); }
    .dg-lado span { padding: 6px 10px; border-radius: 8px; }
    .dg-lado .dg-activo { background: var(--color-info-suave); color: var(--color-acento-texto); font-weight: 700; }
    .dg-lista { flex: 1; min-width: 0; padding: 18px 20px; }
    .dg-cab { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 14px; }
    .dg-cab b { font-size: 1.1rem; }
    .dg-fila { display: flex; align-items: center; gap: 12px; padding: 10px 12px; border: 1px solid var(--color-borde); border-radius: 8px; animation: dg-entra .35s ease-out; }
    .dg-fila > span:not(.dg-b) { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .dg-velo { position: absolute; inset: 0; display: grid; place-items: center; background: rgba(15, 23, 42, .28); padding: 12px; }
    .dg-caja { width: min(22rem, 100%); display: flex; flex-direction: column; gap: 8px; padding: 16px; border-radius: 12px; background: var(--color-panel); box-shadow: 0 12px 30px rgba(15, 23, 42, .2); animation: dg-entra .35s ease-out; }
    .dg-campo { min-height: 2.3rem; padding: 8px 10px; border: 1px solid var(--color-borde); border-radius: 8px; background: var(--color-panel-alt); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .dg-escribiendo::after { content: ''; display: inline-block; width: 1px; height: 1em; margin-left: 1px; vertical-align: text-bottom; background: var(--color-texto); }
    .dg-b { border: 0; border-radius: 99px; padding: 8px 16px; background: #1f2937; color: #fff; font: inherit; font-weight: 700; white-space: nowrap; transition: transform .15s ease; }
    .dg-op { border-radius: 6px; text-align: left; background: var(--color-info-suave); color: var(--color-acento-texto); }
    .dg-app { border-radius: 9px; background: var(--color-acento); }
    .dg-der { align-self: flex-end; }
    .dg-apagado { opacity: .5; }
    .dg-toca { outline: 3px solid var(--color-acento); outline-offset: 3px; animation: dg-pulso 1.5s ease-out infinite; }
    .dg-apretado { transform: scale(.93); }
    .dg-cursor { position: absolute; left: 0; top: 0; width: 24px; height: 24px; pointer-events: none; transition: transform .9s cubic-bezier(.4, 0, .2, 1); filter: drop-shadow(0 2px 3px rgba(0, 0, 0, .35)); }
    .dg-onda { position: absolute; left: -14px; top: -14px; width: 34px; height: 34px; border-radius: 50%; background: rgba(37, 99, 235, .45); animation: dg-onda .55s ease-out forwards; }
    .dg-copiada { position: absolute; left: 50%; bottom: 16px; transform: translateX(-50%); padding: 6px 14px; border-radius: 99px; background: #1f2937; color: #fff; }
    .dg-sub { position: absolute; inset: auto 0 0; min-height: 84px; display: grid; align-content: center; gap: 2px; padding: 10px 24px; background: #0f172a; color: #fff; text-align: center; }
    .dg-sub p { margin: 0; }
    .dg-fin { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 16px; padding: 20px; background: rgba(15, 23, 42, .88); color: #fff; text-align: center; cursor: default; animation: dg-entra .35s ease-out; }
    .dg-pausa { position: absolute; left: 50%; top: 42%; width: 72px; height: 72px; margin: -36px; display: grid; place-items: center; border-radius: 50%; background: rgba(15, 23, 42, .78); color: #fff; pointer-events: none; }
    .dg-controles { display: flex; align-items: center; gap: 12px; }
    .dg-play { width: 40px; height: 40px; flex: none; display: grid; place-items: center; border: 0; border-radius: 50%; background: var(--color-acento); color: #fff; cursor: pointer; }
    .dg-play:focus-visible { outline: 2px solid var(--color-acento); outline-offset: 2px; }
    .dg-tiempo { font-variant-numeric: tabular-nums; font-size: .85rem; white-space: nowrap; }
    .dg-tramos { flex: 1; display: flex; gap: 4px; }
    .dg-tramos button { height: 28px; padding: 0; border: 0; background: none; cursor: pointer; display: flex; align-items: center; border-radius: 6px; }
    .dg-tramos button:focus-visible { outline: 2px solid var(--color-acento); }
    .dg-tramos span { flex: 1; height: 6px; border-radius: 99px; background: var(--color-borde); overflow: hidden; }
    .dg-tramos button:hover span { height: 9px; }
    .dg-tramos i { display: block; height: 100%; background: var(--color-acento); }
    @keyframes dg-pulso { from { box-shadow: 0 0 0 3px rgba(37, 99, 235, .45); } to { box-shadow: 0 0 0 16px rgba(37, 99, 235, 0); } }
    @keyframes dg-onda { from { transform: scale(.3); } to { transform: scale(1.5); opacity: 0; } }
    @keyframes dg-entra { from { opacity: 0; translate: 0 8px; } }
    @media (max-width: 700px) { .dg-ventana { inset: 12px 12px 148px; } .dg-sub { min-height: 136px; padding: 10px 14px; } .dg-fondo { height: clamp(380px, calc(100dvh / var(--zoom) - 18rem), 520px); } .dg-lado { display: none; } }
    @media (prefers-reduced-motion: reduce) { .dg-toca, .dg-onda, .dg-caja, .dg-fila, .dg-fin { animation: none; } .dg-onda { display: none; } .dg-ventana, .dg-cursor, .dg-b { transition: none; } }
  `,
  template: `
    <dialog #dialogo class="mf-dialogo dg" aria-labelledby="t-demo-gemini" (close)="abierto.set(false)" (click)="alClicFuera($event)"
      (keydown.arrowright)="irA(paso() + 1)" (keydown.arrowleft)="irA(paso() - 1)">
      <div class="flex flex-col gap-3 p-4">
        <div class="flex items-center justify-between gap-3">
          <h2 id="t-demo-gemini" class="m-0 text-lg font-semibold">Cómo sacar la clave de Gemini</h2>
          <button type="button" class="mf-btn mf-btn-suave mf-btn-mini" (click)="abierto.set(false)">Cerrar</button>
        </div>

        <div class="dg-fondo" (click)="alternar()">
          <div #ventana class="dg-ventana" aria-hidden="true" [style.transform]="'scale(' + camara().zoom + ')'" [style.transform-origin]="camara().origen">
            <div class="dg-barra" aria-hidden="true"><i></i><i></i><i></i><span class="dg-url">{{ paso() === 6 ? 'Control de Facturas · Conversor' : 'aistudio.google.com/api-keys' }}</span></div>
            <div class="dg-esc">
              @switch (paso()) {
                @case (0) {
                  <div class="dg-centro">
                    <b class="text-lg">Google AI Studio</b>
                    <span class="mf-tenue">Iniciá sesión con tu cuenta de Google</span>
                    <span class="dg-b dg-toca" [class.dg-apretado]="clic()">Iniciar sesión</span>
                  </div>
                }
                @case (6) {
                  <div class="dg-velo">
                    <div class="dg-caja">
                      <b>Clave de Gemini</b>
                      <span class="dg-campo mono" [class.dg-escribiendo]="!pegada()">{{ pegada() ? claveEjemplo : '' }}</span>
                      <span class="dg-b dg-app dg-der dg-toca" [class.dg-apretado]="clic()">Probar y guardar</span>
                    </div>
                  </div>
                }
                @default {
                  <div class="dg-lado" aria-hidden="true"><span class="dg-activo">API keys</span><span>Projects</span><span>Usage</span></div>
                  <div class="dg-lista">
                    <div class="dg-cab">
                      <b>API keys</b>
                      @if (paso() === 1) {
                        <span class="dg-b dg-toca" [class.dg-apretado]="clic()">Create API key</span>
                      } @else {
                        <span class="dg-b dg-apagado" aria-hidden="true">Create API key</span>
                      }
                    </div>
                    @if (paso() === 5) {
                      <div class="dg-fila">
                        <span class="mono">{{ claveEjemplo }}</span>
                        <span class="mf-tenue">{{ proyecto }}</span>
                        <span class="dg-b dg-toca" [class.dg-apretado]="clic()">
                          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="9" y="9" width="12" height="12" rx="2" /><path d="M5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1" /></svg>
                        </span>
                      </div>
                    } @else {
                      <p class="mf-tenue m-0">Todavía no hay claves.</p>
                    }
                  </div>
                  @if (paso() >= 2 && paso() <= 4) {
                    <div class="dg-velo">
                      <div class="dg-caja">
                        @if (paso() === 3) {
                          <b>Create a new project</b>
                          <span class="mf-tenue">Name your project</span>
                          <span class="dg-campo" [class.dg-escribiendo]="nombre().length < proyecto.length">{{ nombre() }}</span>
                          <span class="dg-b dg-der dg-toca" [class.dg-apretado]="clic()">Create project</span>
                        } @else {
                          <b>Create a new key</b>
                          <span class="mf-tenue">Choose a project</span>
                          @if (paso() === 2) {
                            <span class="dg-campo">Select a project ▾</span>
                            <span class="dg-b dg-op dg-toca" [class.dg-apretado]="clic()">+ Create project</span>
                          } @else {
                            <span class="dg-campo">{{ proyecto }} ▾</span>
                            <span class="dg-b dg-der dg-toca" [class.dg-apretado]="clic()">Create key</span>
                          }
                        }
                      </div>
                    </div>
                  }
                }
              }
              @if (paso() === 5 && clic()) { <span class="dg-copiada" aria-hidden="true">¡Copiada!</span> }
            </div>
            <div class="dg-cursor" aria-hidden="true" [style.transition]="arranque() ? 'none' : null" [style.transform]="'translate(' + cursor().x + 'px, ' + cursor().y + 'px)'">
              @if (clic()) { <span class="dg-onda"></span> }
              <svg viewBox="0 0 24 24" width="24" height="24"><path d="M3 2l7 19 2.6-7.4L20 11z" fill="#111827" stroke="#fff" stroke-width="1.6" stroke-linejoin="round" /></svg>
            </div>
          </div>

          <div class="dg-sub" aria-live="polite">
            <p class="font-semibold">{{ paso() + 1 }}. {{ actual().titulo }}</p>
            <p class="text-sm">{{ actual().texto }}</p>
          </div>

          @if (terminada()) {
            <div class="dg-fin" (click)="$event.stopPropagation()">
              <p class="m-0 text-lg font-semibold">Listo, ya sabés cómo sacarla</p>
              <div class="flex flex-wrap justify-center gap-2">
                <a class="mf-btn mf-btn-chico" [href]="url" target="_blank" rel="noopener">Abrir Google AI Studio</a>
                <button type="button" class="mf-btn mf-btn-suave mf-btn-chico" (click)="cargar()">Ya la tengo: cargarla</button>
              </div>
            </div>
          } @else if (!andando()) {
            <span class="dg-pausa" aria-hidden="true"><svg viewBox="0 0 24 24" width="34" height="34" fill="currentColor"><path d="M8 5v14l11-7z" /></svg></span>
          }
        </div>

        <div class="dg-controles">
          <button #play type="button" class="dg-play" (click)="alternar()" [attr.aria-label]="accion()" [title]="accion()">
            <svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor" aria-hidden="true">
              @if (terminada()) { <path d="M12 5V1L6 6l6 5V7a5 5 0 1 1-5 5H5a7 7 0 1 0 7-7z" /> }
              @else if (andando()) { <path d="M6 5h4v14H6zM14 5h4v14h-4z" /> }
              @else { <path d="M8 5v14l11-7z" /> }
            </svg>
          </button>
          <div class="dg-tramos">
            @for (p of pasos; track p.titulo; let i = $index) {
              <button type="button" [style.flex]="duraciones[i]" [attr.aria-current]="i === paso() ? 'step' : null" [attr.aria-label]="'Paso ' + (i + 1) + ': ' + p.titulo" [title]="p.titulo" (click)="irA(i)">
                <span><i [style.width.%]="i < paso() ? 100 : i === paso() ? avance() : 0"></i></span>
              </button>
            }
          </div>
          <span class="dg-tiempo mf-tenue">{{ tiempo() }}</span>
        </div>

        <p class="mf-ayuda m-0">
          Las pantallas son un ejemplo: las de Google pueden verse distintas o en español.
          <a class="mf-btn-link underline" [href]="url" target="_blank" rel="noopener">Abrir Google AI Studio</a>
        </p>
      </div>
    </dialog>
  `,
})
export class DemoGemini {
  /** Terminó el video y quiere cargar la suya: se abre la ventana de la clave. */
  readonly cargarClave = output<void>();

  protected readonly pasos = PASOS_GEMINI;
  protected readonly url = URL_CLAVES_GEMINI;
  protected readonly claveEjemplo = CLAVE;
  protected readonly proyecto = PROYECTO;
  protected readonly duraciones = PASOS_GEMINI.map((_, i) => duracionPaso(i));

  protected readonly abierto = signal(false);
  protected readonly andando = signal(false);
  protected readonly paso = signal(0);
  /** Milisegundos reproducidos del paso: de acá salen el cursor, lo que se escribe y el clic. */
  private readonly t = signal(0);

  protected readonly actual = computed(() => this.pasos[this.paso()]);
  private readonly dura = computed(() => this.duraciones[this.paso()]);
  protected readonly avance = computed(() => Math.min(100, (this.t() / this.dura()) * 100));
  protected readonly terminada = computed(() => this.paso() === this.pasos.length - 1 && this.t() >= this.dura());
  protected readonly accion = computed(() => (this.terminada() ? 'Ver de nuevo' : this.andando() ? 'Pausar' : 'Reproducir'));
  /** «0:12 / 0:45», como en un video. */
  protected readonly tiempo = computed(() => {
    const total = this.duraciones.reduce((a, b) => a + b, 0);
    const van = this.duraciones.slice(0, this.paso()).reduce((a, b) => a + b, 0) + this.t();
    return `${minutos(van)} / ${minutos(total)}`;
  });
  protected readonly clic = computed(() => this.t() >= this.dura() - CLIC_MS && this.t() < this.dura());
  protected readonly nombre = computed(() => PROYECTO.slice(0, Math.max(0, Math.floor((this.t() - ESCRIBE_MS) / 65))));
  protected readonly pegada = computed(() => this.t() >= ESCRIBE_MS);

  /** Centro del botón resaltado dentro de la ventana dibujada (sin contar el zoom). */
  private readonly destino = signal({ x: 0, y: 0 });
  private readonly salida = signal({ x: 0, y: 0 });
  private readonly angosta = signal(false);
  private readonly enCamino = computed(() => this.t() >= SALE_MS);
  /** El cursor aparece ya ubicado, no llega volando desde la esquina. */
  protected readonly arranque = computed(() => this.paso() === 0 && !this.enCamino());
  protected readonly cursor = computed(() => (this.enCamino() ? this.destino() : this.salida()));
  protected readonly camara = computed(() => {
    const p = this.cursor();
    const paso = this.enCamino() ? this.paso() : this.paso() - 1;
    return { zoom: this.angosta() || paso < 0 ? 1 : this.pasos[paso].zoom, origen: `${p.x}px ${p.y}px` };
  });

  private readonly dialogo = viewChild.required<ElementRef<HTMLDialogElement>>('dialogo');
  private readonly ventana = viewChild.required<ElementRef<HTMLElement>>('ventana');
  private readonly play = viewChild.required<ElementRef<HTMLButtonElement>>('play');
  private reloj: ReturnType<typeof setInterval> | undefined;

  constructor() {
    effect(() => {
      const d = this.dialogo().nativeElement;
      if (this.abierto() && !d.open) {
        d.showModal();
        this.play().nativeElement.focus({ preventScroll: true });
      }
      if (!this.abierto()) {
        this.andando.set(false);
        if (d.open) d.close();
      }
    });
    effect(() => {
      clearInterval(this.reloj);
      if (this.andando()) this.reloj = setInterval(() => this.tic(), TIC_MS);
    });
    // Cada paso dibuja otro botón: se busca dónde quedó.
    effect(() => {
      this.paso();
      setTimeout(() => this.medir());
    });
    // Al abrirse el diálogo (recién ahí tiene tamaño) y cuando cambia de tamaño.
    const tamano = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(() => this.medir());
    effect(() => tamano?.observe(this.ventana().nativeElement));
    inject(DestroyRef).onDestroy(() => {
      clearInterval(this.reloj);
      tamano?.disconnect();
    });
  }

  abrir(): void {
    this.paso.set(0);
    this.t.set(0);
    this.abierto.set(true);
    // Quien pidió menos movimiento en el sistema la ve en pausa.
    const quieta = globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;
    this.andando.set(!quieta);
    if (quieta) this.posar();
  }

  protected alternar(): void {
    if (this.terminada()) {
      this.irA(0);
      this.andando.set(true);
    } else {
      this.andando.update((a) => !a);
    }
  }

  protected irA(paso: number): void {
    if (paso < 0 || paso >= this.pasos.length) return;
    this.salida.set(this.cursor());
    this.paso.set(paso);
    this.t.set(0);
    if (!this.andando()) this.posar();
  }

  protected cargar(): void {
    this.abierto.set(false);
    this.cargarClave.emit();
  }

  protected alClicFuera(evento: MouseEvent): void {
    if (evento.target === this.dialogo().nativeElement) this.abierto.set(false);
  }

  /** offsetLeft/offsetTop no cuentan el zoom, así se puede medir en plena animación. */
  private medir(): void {
    const v = this.ventana().nativeElement;
    const boton = this.resaltado();
    if (!boton || !v.offsetWidth) return;
    let x = boton.offsetWidth / 2;
    let y = boton.offsetHeight / 2;
    for (let e: HTMLElement | null = boton; e && e !== v; e = e.offsetParent as HTMLElement | null) {
      x += e.offsetLeft;
      y += e.offsetTop;
    }
    this.angosta.set(v.offsetWidth < 560);
    this.destino.set({ x, y });
    // El video arranca con el cursor abajo a la derecha.
    if (this.paso() === 0 && !this.enCamino()) this.salida.set({ x: v.offsetWidth * 0.7, y: v.offsetHeight * 0.85 });
  }

  private tic(): void {
    const t = this.t() + TIC_MS;
    if (t < this.dura()) {
      this.t.set(t);
    } else if (this.paso() < this.pasos.length - 1) {
      this.irA(this.paso() + 1);
    } else {
      this.t.set(this.dura());
      this.andando.set(false);
    }
  }

  /** En pausa, un paso se muestra ya armado: cursor en el botón y texto escrito. */
  private posar(): void {
    this.t.set(this.dura() - CLIC_MS - TIC_MS);
  }

  private resaltado(): HTMLElement | null {
    return this.ventana().nativeElement.querySelector<HTMLElement>('.dg-toca');
  }
}
