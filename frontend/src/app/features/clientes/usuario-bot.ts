import { Component, inject, signal } from '@angular/core';
import { mensajeDeError } from '../../core/models';
import { ApiService } from '../../core/services/api.service';
import { PerspectivaService } from '../../core/services/perspectiva.service';

/** El usuario de Xubio con el que el bot importa lo que la API no acepta. */
@Component({
  selector: 'app-usuario-bot',
  host: { class: 'block' },
  template: `
    <section class="cl-card cl-json" aria-labelledby="t-bot-xubio">
      <header class="cl-json-cab">
        <span class="cl-json-icono" aria-hidden="true">BOT</span>
        <div class="min-w-0">
          <h2 id="t-bot-xubio">Usuario de Xubio para el bot</h2>
          <p>Solo para lo que la API no carga: tiques, moneda extranjera, extractos, despachos y liquidaciones. Sirve para todos los clientes y tiene que poder entrar a sus empresas.</p>
        </div>
      </header>
      <form class="flex flex-col gap-2" (submit)="$event.preventDefault(); guardar()">
        <input class="mf-input" type="email" autocomplete="off" placeholder="Email de Xubio" aria-label="Email de Xubio"
          [value]="usuario()" (input)="usuario.set($any($event.target).value)" [disabled]="!perspectiva.editaClientes()" />
        <input class="mf-input" type="password" autocomplete="new-password" aria-label="Contraseña de Xubio"
          [placeholder]="guardado() ? 'Contraseña guardada' : 'Contraseña'"
          [value]="clave()" (input)="clave.set($any($event.target).value)" [disabled]="!perspectiva.editaClientes()" />
        @if (error(); as e) { <p class="mf-ayuda m-0 text-red-600" role="alert">{{ e }}</p> }
        @if (listo()) { <p class="mf-ayuda m-0" role="status">Guardado. La contraseña queda cifrada.</p> }
        <button type="submit" class="mf-btn mf-btn-suave" [disabled]="!usuario().trim() || !clave() || guardando() || !perspectiva.editaClientes()">
          {{ guardando() ? 'Guardando…' : 'Guardar' }}
        </button>
      </form>
    </section>
  `,
})
export class UsuarioBot {
  private readonly api = inject(ApiService);
  protected readonly perspectiva = inject(PerspectivaService);
  protected readonly usuario = signal('');
  protected readonly clave = signal('');
  protected readonly guardado = signal(false);
  protected readonly guardando = signal(false);
  protected readonly listo = signal(false);
  protected readonly error = signal<string | null>(null);

  constructor() {
    void this.api.ajustes().then(
      ({ xubio }) => {
        this.usuario.set(xubio.usuario);
        this.guardado.set(xubio.tiene_clave);
      },
      () => undefined,
    );
  }

  protected async guardar(): Promise<void> {
    this.guardando.set(true);
    this.listo.set(false);
    this.error.set(null);
    try {
      await this.api.guardarUsuarioXubio(this.usuario().trim(), this.clave());
      this.clave.set('');
      this.guardado.set(true);
      this.listo.set(true);
    } catch (e) {
      this.error.set(mensajeDeError(e, 'No se pudo guardar.'));
    } finally {
      this.guardando.set(false);
    }
  }
}
