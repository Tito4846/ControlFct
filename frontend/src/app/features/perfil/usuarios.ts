import { Component, inject, signal } from '@angular/core';
import { UsuarioDeLaWeb, mensajeDeError } from '../../core/models';
import { ApiService } from '../../core/services/api.service';
import { Encabezado } from '../../core/ui/encabezado';
import { ToastService } from '../../core/ui/toast';

const PERFILES: readonly { id: UsuarioDeLaWeb['perfil']; nombre: string; detalle: string }[] = [
  { id: 'operador', nombre: 'Operador', detalle: 'Hace todo: controles, subir a Xubio y clientes.' },
  { id: 'supervisor', nombre: 'Supervisor', detalle: 'Solo ve los controles y descarga.' },
  { id: 'administrador', nombre: 'Administrador', detalle: 'Lo del operador y además maneja los usuarios.' },
];

/** Usuarios de la versión web (solo el administrador; lo controla el servidor). */
@Component({
  selector: 'app-usuarios',
  imports: [Encabezado],
  template: `
    <app-encabezado titulo="Usuarios" bajada="Quién entra a la página y qué puede hacer. Los que vienen de ContadorWeb no se cargan acá." />

    <section class="mf-panel mb-4" aria-labelledby="t-usuario">
      <h2 id="t-usuario" class="mb-3 mt-0 text-lg font-semibold">{{ editando() ? 'Cambiar ' + editando() : 'Usuario nuevo' }}</h2>
      <form class="grid gap-3 sm:grid-cols-2" (submit)="$event.preventDefault(); guardar()">
        <label class="text-sm">Usuario
          <input class="mf-input mt-1" autocomplete="off" autocapitalize="none" spellcheck="false" required [disabled]="!!editando()" [value]="usuario()" (input)="usuario.set($any($event.target).value)" />
        </label>
        <label class="text-sm">Nombre
          <input class="mf-input mt-1" autocomplete="off" [value]="nombre()" (input)="nombre.set($any($event.target).value)" />
        </label>
        <label class="text-sm">Perfil
          <select class="mf-input mt-1" (change)="perfil.set($any($event.target).value)">
            @for (p of perfiles; track p.id) { <option [value]="p.id" [selected]="p.id === perfil()">{{ p.nombre }}: {{ p.detalle }}</option> }
          </select>
        </label>
        <label class="text-sm">{{ editando() ? 'Contraseña nueva (vacía: queda la que tiene)' : 'Contraseña (10 caracteres o más)' }}
          <input class="mf-input mt-1" type="password" autocomplete="new-password" [value]="clave()" (input)="clave.set($any($event.target).value)" />
        </label>
        <div class="flex flex-wrap gap-2 sm:col-span-2">
          <button type="submit" class="mf-btn" [disabled]="ocupado() || !usuario().trim() || (!editando() && !clave())">Guardar</button>
          @if (editando()) { <button type="button" class="mf-btn mf-btn-suave" (click)="limpiar()">Cancelar</button> }
        </div>
      </form>
    </section>

    <section class="mf-panel" aria-label="Usuarios cargados">
      <ul class="m-0 flex list-none flex-col gap-2 p-0">
        @for (u of lista(); track u.usuario) {
          <li class="flex flex-wrap items-center gap-2">
            <span class="min-w-0 flex-1"><strong>{{ u.nombre }}</strong> <span class="mf-tenue ml-1.5 text-sm">{{ u.usuario }}</span></span>
            <span class="mf-badge" [class.mf-badge-ok]="u.activo">{{ u.activo ? nombreDe(u) : 'Dado de baja' }}</span>
            <button type="button" class="mf-btn mf-btn-suave mf-btn-chico" (click)="editar(u)">Cambiar</button>
            <button type="button" class="mf-btn mf-btn-suave mf-btn-chico" [disabled]="ocupado()" (click)="activar(u)">{{ u.activo ? 'Dar de baja' : 'Volver a activar' }}</button>
          </li>
        }
      </ul>
    </section>
  `,
})
export class UsuariosPantalla {
  private readonly api = inject(ApiService);
  private readonly toast = inject(ToastService);

  protected readonly perfiles = PERFILES;
  protected readonly lista = signal<UsuarioDeLaWeb[]>([]);
  protected readonly editando = signal<string | null>(null);
  protected readonly usuario = signal('');
  protected readonly nombre = signal('');
  protected readonly perfil = signal<UsuarioDeLaWeb['perfil']>('operador');
  protected readonly clave = signal('');
  protected readonly ocupado = signal(false);

  constructor() {
    void this.correr(() => this.api.usuarios());
  }

  protected nombreDe(u: UsuarioDeLaWeb): string {
    return PERFILES.find((p) => p.id === u.perfil)?.nombre ?? u.perfil;
  }

  protected editar(u: UsuarioDeLaWeb): void {
    this.editando.set(u.usuario);
    this.usuario.set(u.usuario);
    this.nombre.set(u.nombre);
    this.perfil.set(u.perfil);
    this.clave.set('');
  }

  protected limpiar(): void {
    this.editando.set(null);
    this.usuario.set('');
    this.nombre.set('');
    this.perfil.set('operador');
    this.clave.set('');
  }

  protected async guardar(): Promise<void> {
    const usuario = this.usuario().trim();
    const activo = this.lista().find((u) => u.usuario === usuario)?.activo ?? true;
    if (await this.correr(() => this.api.guardarUsuario({ usuario, nombre: this.nombre(), perfil: this.perfil(), activo }, this.clave()))) {
      this.toast.ok('Usuario guardado');
      this.limpiar();
    }
  }

  protected async activar(u: UsuarioDeLaWeb): Promise<void> {
    await this.correr(() => this.api.guardarUsuario({ ...u, activo: !u.activo }, ''));
  }

  private async correr(pedido: () => Promise<UsuarioDeLaWeb[]>): Promise<boolean> {
    this.ocupado.set(true);
    try {
      this.lista.set(await pedido());
      return true;
    } catch (e) {
      this.toast.error('No se pudo guardar el usuario', mensajeDeError(e, ''));
      return false;
    } finally {
      this.ocupado.set(false);
    }
  }
}
