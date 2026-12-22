import { Component, inject, signal } from '@angular/core';
import { SesionService } from '../../core/services/sesion.service';

/** Inicio de sesión de la versión web. En la app de escritorio no aparece. */
@Component({
  selector: 'app-ingreso',
  host: { class: 'pf-pantalla' },
  template: `
    <main class="pf-caja" aria-labelledby="t-ingreso">
      <p class="pf-marca">Control de Facturas</p>
      <h1 id="t-ingreso" class="pf-titulo">Ingresá a tu cuenta</h1>
      @if (sesion.sinSesion(); as motivo) {
        <p style="color: var(--color-texto)" class="mf-aviso mf-aviso-error mx-auto mb-4 w-full max-w-sm text-left" role="status">{{ motivo }}</p>
      }
      <form style="color: var(--color-texto)" class="mf-panel mx-auto flex w-full max-w-sm flex-col gap-3 text-left" (submit)="$event.preventDefault(); entrar()">
        <label class="text-sm" for="ing-usuario">Usuario</label>
        <input id="ing-usuario" class="mf-input" autocomplete="username" autocapitalize="none" spellcheck="false" required autofocus
          [value]="usuario()" (input)="usuario.set($any($event.target).value)" />
        <label class="text-sm" for="ing-clave">Contraseña</label>
        <input id="ing-clave" class="mf-input" type="password" autocomplete="current-password" required
          [value]="clave()" (input)="clave.set($any($event.target).value)" />
        @if (error(); as e) { <p class="mf-ayuda m-0 text-red-600" role="alert">{{ e }}</p> }
        <button type="submit" class="mf-btn" [disabled]="!usuario().trim() || !clave() || ocupado()">{{ ocupado() ? 'Entrando…' : 'Ingresar' }}</button>
      </form>
      @if (sesion.contadorweb()) {
        <p class="mf-ayuda pf-nota">¿Usás ContadorWeb? Entrá desde su menú, en «Control de facturas»: no hace falta otra contraseña.</p>
      }
    </main>
  `,
})
export class Ingreso {
  protected readonly sesion = inject(SesionService);
  protected readonly usuario = signal('');
  protected readonly clave = signal('');
  protected readonly ocupado = signal(false);
  protected readonly error = signal<string | null>(null);

  protected async entrar(): Promise<void> {
    if (this.ocupado()) return;
    this.ocupado.set(true);
    this.error.set(await this.sesion.ingresar(this.usuario(), this.clave()));
    this.clave.set('');
    this.ocupado.set(false);
  }
}
