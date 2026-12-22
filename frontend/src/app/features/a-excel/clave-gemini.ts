import { Component, ElementRef, effect, inject, signal, viewChild } from '@angular/core';
import { EstadoGemini, mensajeDeError } from '../../core/models';
import { AccesoClientesService } from '../../core/services/acceso-clientes.service';
import { ApiService } from '../../core/services/api.service';
import { PerspectivaService } from '../../core/services/perspectiva.service';
import { SesionService } from '../../core/services/sesion.service';
import { ToastService } from '../../core/ui/toast';
import { DemoGemini, URL_CLAVES_GEMINI } from './demo-gemini';

/**
 * «Clave de Gemini» del Conversor: el botón del encabezado (con un punto que dice si
 * hay clave) y la ventana para cargarla por primera vez o cambiarla, con un «?» que
 * muestra el video de cómo sacarla.
 *
 * La clave va al .env de la carpeta de datos (PUT /api/ajustes/gemini), que Google
 * prueba antes de guardar. Nunca vuelve al navegador: solo sus últimos 4 caracteres.
 * Cambiarla pide la contraseña de Clientes, como las demás credenciales.
 */
@Component({
  selector: 'app-clave-gemini',
  imports: [DemoGemini],
  template: `
    <!-- En la web la clave la pone el servidor: nadie la ve ni la carga. -->
    @if (!sesion.conectado() || (estado() && estado()!.origen !== 'entorno')) {
    <button type="button" class="mf-btn mf-btn-suave mf-btn-chico inline-flex items-center gap-1.5" (click)="abrir()" aria-haspopup="dialog" [attr.aria-expanded]="abierto()"
      [title]="estado()?.configurada ? 'Gemini lee las fotos y capturas. Clic para cambiar la clave.' : 'Sin clave de Gemini: las fotos se leen con el OCR local. Clic para cargarla.'">
      <span class="inline-block h-2 w-2 rounded-full" [style.background]="estado() === null ? 'var(--color-tenue)' : estado()!.configurada ? 'var(--color-ok)' : 'var(--color-aviso-texto)'" aria-hidden="true"></span>
      Clave de Gemini
    </button>
    }
    <app-demo-gemini #demo (cargarClave)="abrir()" />

    <dialog #dialogo (close)="abierto.set(false)" (click)="alClicFuera($event)" aria-labelledby="t-gemini" class="mf-dialogo w-[min(32rem,calc(100vw-2rem))]">
      <div class="flex flex-col gap-3 p-5">
        <div class="flex items-center gap-2">
          <h2 id="t-gemini" class="m-0 text-lg font-semibold">Clave de Gemini</h2>
          <button type="button" class="mf-btn mf-btn-suave mf-btn-chico" style="padding-inline: 14px" (click)="abierto.set(false); demo.abrir()" aria-haspopup="dialog"
            aria-label="Cómo sacar la clave de Gemini" title="Video: cómo sacar la clave de Gemini">?</button>
        </div>
        <p class="mf-tenue m-0 text-sm">
          Con la clave, las fotos y capturas se leen con la IA de Google (Gemini). Sin clave, con el OCR local, que lee peor.
          La sacás gratis en <a class="underline" style="color: var(--color-acento)" [href]="urlClaves" target="_blank" rel="noopener">aistudio.google.com/api-keys</a>.
        </p>

        @if (estado(); as e) {
          <p class="m-0 text-sm" role="status">
            @if (e.configurada) {
              <span class="mf-badge mf-badge-ok">Cargada</span>
              @if (e.final) { <span class="mf-tenue"> termina en <span class="mono">…{{ e.final }}</span></span> }
            } @else {
              <span class="mf-badge mf-badge-aviso">Sin clave</span>
            }
          </p>
          @if (e.origen === 'entorno') {
            <p class="mf-ayuda m-0 text-amber-700">Esta clave viene de una variable de entorno (GEMINI_API_KEY) del sistema o del servidor: manda sobre la que guardes acá. Para cambiarla, cambiá esa variable.</p>
          }
        }

        @if (!perspectiva.canEdit()) {
          <p class="mf-ayuda m-0">Tu perfil solo permite ver y descargar.</p>
        } @else if (acceso.configurada() === false) {
          <p class="mf-ayuda m-0">Para cargar la clave, primero creá la contraseña de la sección Clientes.</p>
        } @else if (!acceso.desbloqueado()) {
          <form class="flex flex-col gap-2" (submit)="$event.preventDefault(); desbloquear()">
            <label class="text-sm" for="gemini-acceso">Escribí la contraseña de Clientes para cambiarla</label>
            <div class="flex gap-2">
              <input id="gemini-acceso" class="mf-input" type="password" autocomplete="current-password" [value]="claveClientes()" (input)="claveClientes.set($any($event.target).value)" />
              <button type="submit" class="mf-btn" [disabled]="!claveClientes() || ocupado()">Entrar</button>
            </div>
          </form>
        } @else {
          <form class="flex flex-col gap-2" (submit)="$event.preventDefault(); guardar()">
            <label class="text-sm" for="gemini-clave">{{ estado()?.configurada ? 'Clave nueva' : 'Clave' }}</label>
            <span class="relative block">
              <input id="gemini-clave" class="mf-input mf-con-ver mono" [type]="ver() ? 'text' : 'password'" autocomplete="off" spellcheck="false"
                placeholder="AQ.…" [value]="nueva()" (input)="nueva.set($any($event.target).value)" />
              <button type="button" class="mf-btn-link absolute inset-y-0 right-3 text-xs" (click)="ver.update((v) => !v)" [attr.aria-pressed]="ver()" [attr.aria-label]="ver() ? 'Ocultar la clave' : 'Ver la clave'">
                {{ ver() ? 'Ocultar' : 'Ver' }}
              </button>
            </span>
            <div class="mt-1 flex flex-wrap items-center justify-between gap-2">
              @if (estado()?.configurada && estado()?.origen === 'archivo') {
                <button type="button" class="mf-btn mf-btn-suave mf-btn-peligro" (click)="borrar()" [disabled]="ocupado()">Borrar la clave</button>
              } @else { <span></span> }
              <button type="submit" class="mf-btn" [disabled]="!nueva().trim() || ocupado()">{{ ocupado() ? 'Probando…' : 'Probar y guardar' }}</button>
            </div>
          </form>
        }

        @if (error(); as e) { <p class="mf-ayuda m-0 text-red-600" role="alert">{{ e }}</p> }

        <div class="flex justify-end">
          <button type="button" class="mf-btn mf-btn-suave" (click)="abierto.set(false)">Cerrar</button>
        </div>
      </div>
    </dialog>
  `,
})
export class ClaveGemini {
  private readonly api = inject(ApiService);
  private readonly toast = inject(ToastService);
  protected readonly acceso = inject(AccesoClientesService);
  protected readonly perspectiva = inject(PerspectivaService);
  protected readonly sesion = inject(SesionService);

  protected readonly urlClaves = URL_CLAVES_GEMINI;
  protected readonly estado = signal<EstadoGemini | null>(null);
  protected readonly abierto = signal(false);
  protected readonly nueva = signal('');
  protected readonly ver = signal(false);
  protected readonly claveClientes = signal('');
  protected readonly ocupado = signal(false);
  protected readonly error = signal<string | null>(null);

  private readonly dialogo = viewChild.required<ElementRef<HTMLDialogElement>>('dialogo');

  constructor() {
    void this.cargar();
    effect(() => {
      const d = this.dialogo().nativeElement;
      if (this.abierto() && !d.open) d.showModal();
      if (!this.abierto() && d.open) d.close();
    });
  }

  protected abrir(): void {
    this.nueva.set('');
    this.ver.set(false);
    this.error.set(null);
    this.abierto.set(true);
    void this.acceso.revisar();
    void this.cargar();
  }

  protected async desbloquear(): Promise<void> {
    this.ocupado.set(true);
    this.error.set(null);
    try {
      await this.acceso.entrar(this.claveClientes());
      this.claveClientes.set('');
    } catch (e) {
      this.error.set(mensajeDeError(e, 'Contraseña incorrecta.'));
    } finally {
      this.ocupado.set(false);
    }
  }

  protected async guardar(): Promise<void> {
    this.ocupado.set(true);
    this.error.set(null);
    try {
      const e = await this.api.guardarGemini(this.nueva().trim());
      this.estado.set(e);
      this.nueva.set('');
      if (e.aviso) this.toast.aviso('Clave de Gemini guardada', e.aviso);
      else this.toast.ok('Clave de Gemini guardada', 'Google la aceptó: las próximas fotos se leen con Gemini.');
      this.abierto.set(false);
    } catch (e) {
      this.error.set(mensajeDeError(e, 'No se pudo guardar la clave.'));
    } finally {
      this.ocupado.set(false);
    }
  }

  protected async borrar(): Promise<void> {
    this.ocupado.set(true);
    this.error.set(null);
    try {
      this.estado.set(await this.api.borrarGemini());
      this.toast.ok('Clave de Gemini borrada', 'Las fotos se van a leer con el OCR local.');
    } catch (e) {
      this.error.set(mensajeDeError(e, 'No se pudo borrar la clave.'));
    } finally {
      this.ocupado.set(false);
    }
  }

  private async cargar(): Promise<void> {
    try {
      this.estado.set(await this.api.estadoGemini());
    } catch {
      // Sin backend: el punto queda gris; el resto de la pantalla ya avisa.
    }
  }

  /** Un clic en el fondo oscuro (fuera de la caja) cierra. */
  protected alClicFuera(evento: MouseEvent): void {
    if (evento.target === this.dialogo().nativeElement) this.abierto.set(false);
  }
}
