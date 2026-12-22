import { Component, ElementRef, effect, inject, input, model, output, signal, untracked, viewChild } from '@angular/core';
import { NgTemplateOutlet } from '@angular/common';
import { cuitValida, formatearCuit } from '../../core/cuit.pipe';
import { Cliente, ClienteEntrada, mensajeDeError } from '../../core/models';
import { ApiService } from '../../core/services/api.service';
import { ClientesStore } from '../../core/services/clientes.store';
import { Alerta } from '../../core/ui/alerta';
import { Avatar } from '../../core/ui/avatar';
import { Ayuda } from '../../core/ui/ayuda';
import { ConfirmModal } from '../../core/ui/confirm-modal';
import { Icono } from '../../core/ui/icono';

/**
 * Alta y edición de un cliente. En pantallas anchas va en el panel de la derecha
 * (`enPanel`), al lado de la lista; en las chicas, en un <dialog> que entra por el costado. La clave
 * fiscal y el Secret ID de Xubio no viajan al navegador: al editar, vacíos mantienen lo guardado.
 */
@Component({
  selector: 'app-cliente-form',
  imports: [Alerta, Avatar, ConfirmModal, Icono, NgTemplateOutlet, Ayuda],
  template: `
    @if (enPanel()) {
      @if (abierto()) {
        <section class="cl-card cl-form-panel" aria-labelledby="t-cliente-form">
          <ng-container *ngTemplateOutlet="contenido" />
        </section>
      }
    } @else {
      <dialog #dialogo (close)="abierto.set(false)" aria-labelledby="t-cliente-form" class="cl-drawer">
        <ng-container *ngTemplateOutlet="contenido" />
      </dialog>
    }

    <ng-template #contenido>
      <form class="cl-form" (submit)="$event.preventDefault(); guardar()" novalidate>
        <header class="cl-form-cab">
          @if (cliente(); as c) { <app-avatar [nombre]="nombre() || c.nombre" [grande]="true" /> }
          <div class="min-w-0 flex-1">
            <h2 id="t-cliente-form">{{ cliente() ? 'Editar cliente' : 'Nuevo cliente' }}</h2>
            <p>{{ cliente()?.nombre ?? 'Los datos para entrar a ARCA y a la API de Xubio.' }}</p>
          </div>
          <button type="button" class="mf-icono-btn" (click)="abierto.set(false)" aria-label="Cerrar"><app-icono nombre="cerrar" /></button>
        </header>

        <div class="cl-form-cuerpo">
          <label class="mf-campo">
            <span>Nombre del cliente</span>
            <input class="mf-input" name="nombre" [value]="nombre()" (input)="nombre.set($any($event.target).value)" required
              [attr.aria-invalid]="intentado() && !nombre().trim()" placeholder="Como figura en Xubio" />
            <small class="mf-ayuda">También es el nombre de la carpeta del cliente.</small>
          </label>

          <label class="mf-campo">
            <span>Email del cliente <span class="mf-tenue">(opcional)</span><app-ayuda texto="Para «Consultar al cliente»: el mail con los comprobantes a revisar se arma con esta dirección. Podés poner varias separadas por coma." /></span>
            <input class="mf-input" type="email" name="email" autocomplete="email" [value]="email()" (input)="email.set($any($event.target).value)"
              placeholder="contacto@empresa.com" [attr.aria-invalid]="emailInvalido()" />
            <small class="mf-ayuda">Para «Consultar al cliente»: arma el mail con los comprobantes a revisar. Varios, separados por coma.</small>
          </label>

          <fieldset class="cl-form-grupo">
            <legend class="sr-only">ARCA</legend>
            <h3>ARCA</h3>
            <label class="mf-campo">
              <span>CUIT de ingreso<app-ayuda texto="La CUIT con la que se entra a ARCA con clave fiscal. Si el estudio entra con la CUIT del contador, va la del contador." /></span>
              <input class="mf-input mono" name="cuit_login" inputmode="numeric" [value]="cuitLogin()" (input)="cuitLogin.set($any($event.target).value)"
                (blur)="cuitLogin.set(formatear(cuitLogin()))" placeholder="20-12345678-9" [attr.aria-invalid]="cuitInvalido(cuitLogin())" />
              <small class="mf-ayuda">Con la que se entra a la clave fiscal.</small>
            </label>
            <label class="mf-campo">
              <span>Clave fiscal<app-ayuda texto="La clave fiscal de esa CUIT de ingreso. Queda cifrada en el servidor y nunca se muestra en el navegador." /></span>
              <span class="relative block">
                <input class="mf-input mf-con-ver" name="clave" [type]="verClave() ? 'text' : 'password'" autocomplete="new-password" [value]="clave()" (input)="clave.set($any($event.target).value)"
                  [placeholder]="cliente()?.arca?.tiene_clave ? 'Guardada · escribila solo para cambiarla' : ''" />
                <button type="button" class="cl-ver" (click)="verClave.update((v) => !v)" [attr.aria-pressed]="verClave()" [attr.aria-label]="verClave() ? 'Ocultar clave fiscal' : 'Ver clave fiscal'"><app-icono [nombre]="verClave() ? 'ocultar' : 'ver'" [tam]="16" /></button>
              </span>
              @if (cliente()?.arca?.tiene_clave) { <small class="mf-ayuda" style="color: var(--color-ok-texto)">Hay una clave guardada.</small> }
            </label>
            <label class="mf-campo">
              <span>CUIT representado<app-ayuda texto="La CUIT de la empresa cuyos comprobantes se controlan. Si está mal, ARCA devuelve vacío o los comprobantes de otro." /></span>
              <input class="mf-input mono" name="cuit_representado" inputmode="numeric" [value]="cuitRepres()" (input)="cuitRepres.set($any($event.target).value)"
                (blur)="cuitRepres.set(formatear(cuitRepres()))" placeholder="30-12345678-9" [attr.aria-invalid]="cuitInvalido(cuitRepres())" />
              <small class="mf-ayuda">La empresa cuyos comprobantes se consultan (si el contador la representa con su clave).</small>
            </label>
          </fieldset>

          @if (!cliente()?.libro_propio) {
            <fieldset class="cl-form-grupo">
              <legend class="sr-only">Xubio</legend>
              <h3>API de Xubio<app-ayuda texto="Cada credencial entra a una sola empresa. Se crea en Xubio, adentro de la empresa de este cliente, dando de alta una «App Cliente»: ahí te da el Client ID y el Secret ID." /></h3>
              <label class="mf-campo">
                <span>Client ID</span>
                <input class="mf-input mono" name="xubio_client_id" autocomplete="off" spellcheck="false" [value]="clientId()" (input)="clientId.set($any($event.target).value)" />
              </label>
              <label class="mf-campo">
                <span>Secret ID<app-ayuda texto="Queda cifrado en el servidor y nunca se muestra en el navegador." /></span>
                <span class="relative block">
                  <input class="mf-input mf-con-ver" name="xubio_secret_id" [type]="verSecreto() ? 'text' : 'password'" autocomplete="new-password" [value]="secretId()" (input)="secretId.set($any($event.target).value)"
                    [placeholder]="cliente()?.xubio?.tiene_secreto ? 'Guardado · escribilo solo para cambiarlo' : ''" />
                  <button type="button" class="cl-ver" (click)="verSecreto.update((v) => !v)" [attr.aria-pressed]="verSecreto()" [attr.aria-label]="verSecreto() ? 'Ocultar Secret ID' : 'Ver Secret ID'"><app-icono [nombre]="verSecreto() ? 'ocultar' : 'ver'" [tam]="16" /></button>
                </span>
              </label>
              @if (cliente()?.xubio?.tiene_secreto) {
                <div class="flex flex-wrap items-center gap-2">
                  <button type="button" class="mf-btn mf-btn-suave mf-btn-chico" (click)="probarXubio()" [disabled]="probando()">{{ probando() ? 'Probando…' : 'Probar la credencial guardada' }}</button>
                  @if (prueba(); as p) {
                    <small role="status" [style.color]="p.ok ? 'var(--color-ok-texto)' : 'var(--color-error)'">{{ p.texto }}</small>
                  }
                </div>
              }
            </fieldset>
          }

          @if (error(); as e) { <app-alerta nivel="error" titulo="No se pudo guardar." [mensajes]="[e]" /> }
        </div>

        <footer class="cl-form-pie">
          @if (cliente()) {
            <button type="button" class="mf-btn mf-btn-peligro" (click)="confirmarBorrado.set(true)" [disabled]="guardando()"><app-icono nombre="borrar" [tam]="15" /> Borrar</button>
          }
          <button type="button" class="mf-btn mf-btn-suave ml-auto" (click)="abierto.set(false)">Cancelar</button>
          <button type="submit" class="mf-btn" [disabled]="guardando()">
            {{ guardando() ? 'Guardando…' : cliente() ? 'Guardar cambios' : 'Crear cliente' }}
          </button>
        </footer>
      </form>
    </ng-template>

    <app-confirm-modal [(abierto)]="confirmarBorrado" [titulo]="'¿Borrar ' + (cliente()?.nombre ?? '') + '?'" textoConfirmar="Sí, borrar" [peligro]="true" (confirmado)="borrar()">
      Se saca de config.json con sus claves. <strong class="text-texto">No se puede deshacer</strong>; los Excel ya generados quedan en sus carpetas.
    </app-confirm-modal>
  `,
})
export class ClienteForm {
  private readonly store = inject(ClientesStore);
  private readonly api = inject(ApiService);

  readonly abierto = model(false);
  /** true: se muestra en el panel de la derecha en vez de una ventana. */
  readonly enPanel = input(false);
  /** null = alta. */
  readonly cliente = input<Cliente | null>(null);
  readonly guardado = output<string>();

  protected readonly formatear = formatearCuit;

  protected readonly nombre = signal('');
  protected readonly cuitLogin = signal('');
  protected readonly clave = signal('');
  protected readonly cuitRepres = signal('');
  protected readonly email = signal('');
  protected readonly verClave = signal(false);
  protected readonly clientId = signal('');
  protected readonly secretId = signal('');
  protected readonly verSecreto = signal(false);
  protected readonly probando = signal(false);
  protected readonly prueba = signal<{ ok: boolean; texto: string } | null>(null);
  protected readonly guardando = signal(false);
  protected readonly intentado = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly confirmarBorrado = signal(false);

  private readonly dialogo = viewChild<ElementRef<HTMLDialogElement>>('dialogo');

  constructor() {
    effect(() => {
      const abierto = this.abierto();
      const cliente = this.cliente();
      const enPanel = this.enPanel();
      const d = this.dialogo()?.nativeElement;
      untracked(() => {
        if (enPanel) {
          // En el panel, elegir otro cliente de la lista carga sus datos.
          if (abierto) this.cargar(cliente);
          return;
        }
        if (!d) return;
        if (abierto && !d.open) {
          this.cargar(cliente);
          d.showModal();
        }
        if (!abierto && d.open) d.close();
      });
    });
  }

  private cargar(c: Cliente | null): void {
    this.nombre.set(c?.nombre ?? '');
    this.cuitLogin.set(formatearCuit(c?.arca.cuit_login));
    this.clave.set('');
    this.cuitRepres.set(formatearCuit(c?.arca.cuit_representado));
    this.email.set(c?.email ?? '');
    this.verClave.set(false);
    this.clientId.set(c?.xubio?.client_id ?? '');
    this.secretId.set('');
    this.verSecreto.set(false);
    this.prueba.set(null);
    this.intentado.set(false);
    this.error.set(null);
  }

  protected emailInvalido(): boolean {
    const v = this.email().trim();
    return !!v && !v.split(',').every((m) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(m.trim()));
  }

  protected cuitInvalido(valor: string): boolean {
    return valor.replace(/\D/g, '').length > 0 && !cuitValida(valor);
  }

  protected async guardar(): Promise<void> {
    this.intentado.set(true);
    if (!this.nombre().trim()) {
      this.error.set('Poné el nombre del cliente.');
      return;
    }
    if (this.cuitInvalido(this.cuitLogin()) || this.cuitInvalido(this.cuitRepres())) {
      this.error.set('Revisá las CUIT: tienen que tener 11 dígitos y el último (verificador) tiene que coincidir.');
      return;
    }
    if (this.emailInvalido()) {
      this.error.set('El email no tiene un formato válido (ej. contacto@empresa.com).');
      return;
    }
    // Un secreto sin su Client ID (o un Client ID nuevo con el secreto viejo) no entra a ningún lado.
    const clientId = this.clientId().trim();
    const secretId = this.secretId().trim();
    const guardado = this.cliente()?.xubio;
    if ((secretId && !clientId) || (clientId && !secretId && !(guardado?.tiene_secreto && guardado.client_id === clientId))) {
      this.error.set('Para la API de Xubio van los dos: el Client ID y su Secret ID.');
      return;
    }
    const datos: ClienteEntrada = {
      nombre: this.nombre().trim(),
      arca: { cuit_login: this.cuitLogin(), clave: this.clave(), cuit_representado: this.cuitRepres() },
      xubio: { client_id: clientId, secret_id: secretId },
      email: this.email().split(',').map((m) => m.trim()).filter(Boolean).join(', '),
    };
    this.guardando.set(true);
    this.error.set(null);
    try {
      const c = await this.store.guardar(this.cliente()?.nombre ?? null, datos);
      this.abierto.set(false);
      this.guardado.emit(c.nombre);
    } catch (e) {
      this.error.set(mensajeDeError(e, 'No se pudo guardar el cliente.'));
    } finally {
      this.guardando.set(false);
    }
  }

  protected async probarXubio(): Promise<void> {
    const c = this.cliente();
    if (!c || this.probando()) return;
    this.probando.set(true);
    this.prueba.set(null);
    try {
      const r = await this.api.probarXubio(c.nombre);
      this.prueba.set({ ok: true, texto: `✓ Entra a «${r.empresa}».` });
    } catch (e) {
      this.prueba.set({ ok: false, texto: mensajeDeError(e, 'No se pudo probar.') });
    } finally {
      this.probando.set(false);
    }
  }

  protected async borrar(): Promise<void> {
    const c = this.cliente();
    if (!c) return;
    this.guardando.set(true);
    try {
      await this.store.borrar(c.nombre);
      this.abierto.set(false);
    } catch (e) {
      this.error.set(mensajeDeError(e, 'No se pudo borrar el cliente.'));
    } finally {
      this.guardando.set(false);
    }
  }
}
