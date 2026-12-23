import { Component, DestroyRef, ElementRef, effect, inject, input, output, signal, viewChild } from '@angular/core';
import { EstadoGmail, mensajeDeError } from '../../core/models';
import { ApiService } from '../../core/services/api.service';
import { PerspectivaService } from '../../core/services/perspectiva.service';
import { ToastService } from '../../core/ui/toast';

/** Cuánto se espera a que la persona toque «Permitir» en el navegador. */
const ESPERA_PERMISO_MS = 5 * 60_000;

/**
 * La casilla de Gmail donde la app deja los mails a los clientes como borrador. Se abre
 * desde la ventana de hallazgos y, con `boton`, desde Clientes. Se conecta una sola vez
 * con «Permitir» de Google, en el navegador: la app nunca ve la contraseña.
 */
@Component({
  selector: 'app-borrador-gmail',
  template: `
    @if (boton() && estado()?.disponible) {
      <button type="button" class="mf-btn mf-btn-suave inline-flex items-center gap-2" (click)="abrir()" aria-haspopup="dialog"
        [title]="estado()!.configurado ? 'Los mails a los clientes se guardan en Borradores de ' + estado()!.cuenta : 'Conectá el Gmail donde guardar los mails a los clientes'">
        <span class="inline-block h-2 w-2 rounded-full" [style.background]="estado()!.configurado ? 'var(--color-ok)' : 'var(--color-aviso)'" aria-hidden="true"></span>
        Borradores de Gmail
      </button>
    }

    <dialog #dialogo (close)="abierto.set(false)" (click)="alClicFuera($event)" aria-labelledby="t-gmail" class="mf-dialogo w-[min(34rem,calc(100vw-2rem))]">
      <div class="flex flex-col gap-4 p-5">
        <div>
          <h2 id="t-gmail" class="m-0 text-lg font-semibold">Guardar los mails en Borradores de Gmail</h2>
          <p class="mf-tenue m-0 mt-1 text-sm">El mail queda listo en tu Gmail, con la tabla, el Excel adjunto y tu firma. La app nunca lo envía: lo revisás y lo mandás vos.</p>
        </div>

        @if (estado(); as e) {
          @if (!perspectiva.canEdit()) {
            <p class="mf-ayuda m-0">Tu perfil solo permite ver y descargar.</p>
          } @else if (!e.credenciales) {
            <p class="m-0 text-sm">En esta PC falta el archivo de Google de la app (el «client_secret… .json» de Google Cloud). Se carga una sola vez.</p>
            <label class="flex flex-col gap-1 text-sm">Archivo de credenciales
              <input class="mf-input" type="file" accept=".json,application/json" [disabled]="ocupado()" (change)="cargarCredenciales($event)" />
            </label>
          } @else if (esperando()) {
            <p class="m-0 flex items-center gap-2 text-sm" role="status"><span class="ej-spinner" aria-hidden="true"></span> Se abrió Google en tu navegador: elegí la casilla y tocá «Permitir».</p>
            <button type="button" class="mf-btn-link self-start" (click)="conectar()">No se abrió: probar de nuevo</button>
          } @else if (e.configurado) {
            <div class="flex flex-wrap items-center justify-between gap-2">
              <p class="m-0 text-sm" role="status"><span class="mf-badge mf-badge-ok">Conectado</span> <strong>{{ e.cuenta }}</strong></p>
              <span class="flex flex-wrap gap-2">
                <button type="button" class="mf-btn mf-btn-suave" (click)="conectar()" [disabled]="ocupado()">Cambiar casilla</button>
                <button type="button" class="mf-btn mf-btn-suave mf-btn-peligro" (click)="borrar()" [disabled]="ocupado()">Desconectar</button>
              </span>
            </div>
            <form class="flex flex-col gap-1 text-sm" (submit)="$event.preventDefault(); guardarRemitente()">
              <label for="gmail-de">Enviar como <span class="mf-tenue">(opcional)</span></label>
              <div class="flex gap-2">
                <input id="gmail-de" class="mf-input flex-1" type="email" autocomplete="off" [placeholder]="e.cuenta" aria-describedby="gmail-de-ayuda" [value]="remitente()" (input)="remitente.set($any($event.target).value)" />
                <button type="submit" class="mf-btn mf-btn-suave" [disabled]="ocupado() || remitente().trim().toLowerCase() === e.remitente">{{ ocupado() ? 'Comprobando…' : 'Guardar' }}</button>
              </div>
              <p id="gmail-de-ayuda" class="mf-ayuda m-0">Para que los mails salgan de otra dirección, por ejemplo un grupo. Tiene que estar en tu Gmail › Configuración › Cuentas › «Enviar como».</p>
            </form>
          } @else {
            <p class="m-0 text-sm">Una sola vez: elegí tu casilla en Google y tocá «Permitir». La app no ve tu contraseña ni lee tu correo.</p>
            <button type="button" class="mf-btn self-start" (click)="conectar()" [disabled]="ocupado()">Conectar Gmail</button>
          }
        }

        @if (error(); as e) { <p class="mf-ayuda m-0 text-red-600" role="alert">{{ e }}</p> }

        <div class="flex justify-end">
          <button type="button" class="mf-btn mf-btn-suave" (click)="abierto.set(false)">Cerrar</button>
        </div>
      </div>
    </dialog>
  `,
})
export class BorradorGmail {
  private readonly api = inject(ApiService);
  private readonly toast = inject(ToastService);
  protected readonly perspectiva = inject(PerspectivaService);

  /** Muestra el botón que abre la ventana (si no, la abre quien lo usa con `abrir()`). */
  readonly boton = input(false);
  /** La casilla que se le propone a Google. */
  readonly sugerida = input('');
  /** Se cerró la ventana (con o sin cambios). */
  readonly cerrado = output<void>();

  /** Cómo está la casilla; null hasta que contesta el backend. */
  readonly estado = signal<EstadoGmail | null>(null);
  protected readonly abierto = signal(false);
  protected readonly remitente = signal('');
  protected readonly ocupado = signal(false);
  /** Google está abierto en el navegador, esperando el «Permitir». */
  protected readonly esperando = signal(false);
  protected readonly error = signal<string | null>(null);

  private readonly dialogo = viewChild.required<ElementRef<HTMLDialogElement>>('dialogo');
  private reloj: ReturnType<typeof setTimeout> | undefined;

  constructor() {
    void this.cargar();
    inject(DestroyRef).onDestroy(() => this.dejarDeEsperar());
    effect(() => {
      const d = this.dialogo().nativeElement;
      if (this.abierto() && !d.open) d.showModal();
      if (!this.abierto()) {
        this.dejarDeEsperar();
        if (d.open) {
          d.close();
          this.cerrado.emit();
        }
      }
    });
  }

  abrir(): void {
    this.error.set(null);
    this.remitente.set(this.estado()?.remitente ?? '');
    this.abierto.set(true);
    void this.cargar();
  }

  protected async conectar(): Promise<void> {
    this.dejarDeEsperar();
    await this.hacer(async () => {
      const antes = (await this.api.conectarGmail(this.estado()?.cuenta || this.sugerida())).conectado_en;
      if (!this.abierto()) return;
      this.esperando.set(true);
      this.esperarPermiso(antes, Date.now() + ESPERA_PERMISO_MS);
    }, 'No se pudo abrir Google.');
  }

  /** El permiso vuelve al backend por el navegador: se pregunta hasta que llega. */
  private esperarPermiso(antes: number, fin: number): void {
    this.reloj = setTimeout(async () => {
      await this.cargar();
      if (!this.esperando()) return;
      const e = this.estado();
      if (e?.configurado && e.conectado_en !== antes) {
        this.dejarDeEsperar();
        this.toast.ok('Gmail conectado', `Los mails a los clientes se guardan en Borradores de ${e.cuenta}.`);
        this.abierto.set(false);
      } else if (Date.now() < fin) {
        this.esperarPermiso(antes, fin);
      } else {
        this.dejarDeEsperar();
        this.error.set('Google no volvió. Tocá de nuevo el botón para conectar.');
      }
    }, 2000);
  }

  private dejarDeEsperar(): void {
    clearTimeout(this.reloj);
    this.esperando.set(false);
  }

  protected async guardarRemitente(): Promise<void> {
    await this.hacer(async () => {
      this.estado.set(await this.api.remitenteGmail(this.remitente().trim()));
      const e = this.estado()!;
      this.remitente.set(e.remitente);
      this.toast.ok('Guardado', `Los mails salen de ${e.remitente || e.cuenta}.`);
    }, 'No se pudo guardar esa dirección.');
  }

  protected async borrar(): Promise<void> {
    await this.hacer(async () => {
      this.estado.set(await this.api.borrarGmail());
      this.toast.ok('Gmail desconectado', 'Para guardar mails en Borradores hay que volver a conectarlo.');
    }, 'No se pudo desconectar la casilla.');
  }

  protected async cargarCredenciales(evento: Event): Promise<void> {
    const campo = evento.target as HTMLInputElement;
    const archivo = campo.files?.[0];
    if (!archivo) return;
    await this.hacer(async () => {
      let json: unknown;
      try {
        json = JSON.parse(await archivo.text());
      } catch {
        throw new Error('Ese archivo no es un JSON.');
      }
      this.estado.set(await this.api.credencialesGmail(json));
    }, 'No se pudo cargar el archivo.');
    campo.value = '';
  }

  private async hacer(accion: () => Promise<void>, siFalla: string): Promise<void> {
    this.ocupado.set(true);
    this.error.set(null);
    try {
      await accion();
    } catch (e) {
      this.error.set(mensajeDeError(e, siFalla));
    } finally {
      this.ocupado.set(false);
    }
  }

  async cargar(): Promise<void> {
    try {
      this.estado.set(await this.api.estadoGmail());
    } catch {
      // Sin backend: los mails siguen saliendo como siempre.
    }
  }

  protected alClicFuera(evento: MouseEvent): void {
    if (evento.target === this.dialogo().nativeElement) this.abierto.set(false);
  }
}
