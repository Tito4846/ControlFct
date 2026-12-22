import { Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { CuitPipe, formatearCuit } from '../../core/cuit.pipe';
import { Cliente, ClienteEntrada, mensajeDeError } from '../../core/models';
import { AccesoClientesService } from '../../core/services/acceso-clientes.service';
import { ClientesStore } from '../../core/services/clientes.store';
import { PerspectivaService } from '../../core/services/perspectiva.service';
import { SesionService } from '../../core/services/sesion.service';
import { Alerta } from '../../core/ui/alerta';
import { Avatar } from '../../core/ui/avatar';
import { Encabezado } from '../../core/ui/encabezado';
import { Icono } from '../../core/ui/icono';
import { BorradorGmail } from '../ejecucion/borrador-gmail';
import { ClienteForm } from './cliente-form';
import { UsuarioBot } from './usuario-bot';
import { leerClientesJson } from './clientes-json';
import { leerClientesExcel } from './clientes-excel';

/** Las formas de cargar varios clientes de una vez (la de a uno abre el formulario). */
const FORMAS = [
  {
    id: 'excel', icono: 'XLS', opcion: 'Desde un Excel', corto: 'Varios de una vez, con nombre y CUIT.', titulo: 'Desde un Excel',
    detalle: 'Un .xlsx o .csv con nombre y CUIT. Ese CUIT se usa como ingreso y representado; la clave fiscal se carga a mano.',
  },
  {
    id: 'json', icono: '{ }', opcion: 'Desde un JSON', corto: 'Un archivo o pegando el texto.', titulo: 'Desde un JSON',
    detalle: 'Uno o varios clientes, con su CUIT y su credencial de la API de Xubio (Client ID y Secret ID). También el formato del config.json.',
  },
  {
    id: 'estudio', icono: '★', opcion: 'Los del estudio', corto: 'La lista que ya trae la app.', titulo: 'Los del estudio',
    detalle: 'Suma los clientes del estudio que falten y les copia la clave fiscal si ya la cargaste en uno. A los que ya están no los duplica.',
  },
] as const;
type FormaId = (typeof FORMAS)[number]['id'];

/** Los nombres; si son muchos, los primeros y cuántos más: el aviso no tapa la pantalla. */
const listar = (nombres: string[]): string =>
  nombres.length > 6 ? `${nombres.length} clientes (${nombres.slice(0, 4).join(', ')} y ${nombres.length - 4} más)` : nombres.join(', ');

@Component({
  selector: 'app-clientes',
  imports: [RouterLink, CuitPipe, Alerta, Avatar, Encabezado, Icono, ClienteForm, BorradorGmail, UsuarioBot],
  template: `
    <app-encabezado titulo="Clientes" bajada="Las empresas que se controlan y los datos para entrar a ARCA y a la API de Xubio.">
      @if (acceso.desbloqueado()) {
        @if (acceso.configurada()) {
          @if (!sesion.conectado()) { <button type="button" class="mf-btn mf-btn-suave" (click)="bloquear()" title="Vuelve a pedir la contraseña">Bloquear</button> }
        }
        <app-borrador-gmail [boton]="true" />
      }
    </app-encabezado>

    @if (acceso.configurada() === null) {
      <p class="mf-tenue">Cargando…</p>
    } @else if (!acceso.desbloqueado()) {
      <!-- Candado liviano: solo esta sección, «Nuevo control» sigue abierto -->
      <section class="mf-panel mx-auto mt-6 max-w-sm" aria-labelledby="t-candado">
        <form class="flex flex-col gap-3" (submit)="$event.preventDefault(); entrar()">
          <h2 id="t-candado" class="m-0 text-base">
            {{ acceso.configurada() ? 'Clientes protegidos' : 'Elegí una contraseña para Clientes' }}
          </h2>
          <p class="mf-ayuda m-0">
            @if (acceso.configurada()) {
              Escribí la contraseña para ver y editar los clientes.
            } @else {
              Se pide una sola vez en esta computadora. Mínimo 8 caracteres.
            }
          </p>
          <span class="relative block">
          <input
            class="mf-input mf-con-ver"
            [type]="verClave() ? 'text' : 'password'"
            [autocomplete]="acceso.configurada() ? 'current-password' : 'new-password'"
            [value]="clave()"
            (input)="clave.set($any($event.target).value)"
            aria-label="Contraseña de Clientes"
            placeholder="Contraseña"
            autofocus
          />
            <button type="button" class="mf-btn-link absolute inset-y-0 right-3 text-xs" (click)="verClave.update((v) => !v)" [attr.aria-pressed]="verClave()" [attr.aria-label]="verClave() ? 'Ocultar la contraseña' : 'Ver la contraseña'">
              {{ verClave() ? 'Ocultar' : 'Ver' }}
            </button>
          </span>
          @if (errorClave(); as e) { <p class="mf-ayuda m-0 text-red-600" role="alert">{{ e }}</p> }
          <button type="submit" class="mf-btn" [disabled]="!clave() || entrando()">
            {{ entrando() ? 'Entrando…' : acceso.configurada() ? 'Entrar' : 'Guardar y entrar' }}
          </button>
        </form>
      </section>
    } @else {

    @if (store.error(); as e) { <app-alerta nivel="error" titulo="No se pudieron cargar los clientes." [mensajes]="[e]" /> }
    @if (!perspectiva.editaClientes()) {
      <app-alerta nivel="info" [mensajes]="['Tu perfil solo permite ver los clientes. Si falta un dato, pedíselo a quien los carga.']" />
    }
    @if (guardadoRecien(); as g) {
      <app-alerta nivel="ok" [mensajes]="['Se guardó ' + g + '.']" [descartable]="true" (cerrado)="guardadoRecien.set(null)" />
    }
    @if (avisoPrecarga(); as a) {
      <app-alerta [nivel]="a.nivel" [mensajes]="a.mensajes" [descartable]="true" (cerrado)="avisoPrecarga.set(null)" />
    }

    <!-- Lista a la izquierda; a la derecha el resumen o el cliente que se está editando -->
    <div class="cl-grilla" [class.cl-grilla-con-panel]="anchoGrande()">
      <section class="cl-card cl-lista" aria-labelledby="t-lista" data-tour="lista-clientes">
        <div class="cl-lista-cab">
          <h2 id="t-lista">Listado</h2>
          <span class="mf-sub">{{ visibles().length }} de {{ store.lista().length }}</span>
          <label class="cl-buscar">
            <app-icono nombre="buscar" [tam]="16" />
            <input class="mf-input" type="search" [value]="busqueda()" (input)="busqueda.set($any($event.target).value)" placeholder="Buscar nombre, CUIT o mail…" aria-label="Buscar cliente" />
          </label>
        </div>

        <!-- Filtros de un clic, con su cantidad (reemplazan a las tarjetas) -->
        <div class="cl-filtros" role="group" aria-label="Filtrar clientes">
          @for (f of filtros(); track f.id) {
            <button type="button" class="cl-filtro" [class.activo]="filtro() === f.id" [class.cl-filtro-alerta]="f.alerta && f.cantidad > 0"
              [attr.aria-pressed]="filtro() === f.id" (click)="filtro.set(f.id)">
              {{ f.texto }} <span class="cl-filtro-num">{{ f.cantidad }}</span>
            </button>
          }
        </div>

        <div class="cl-tabla">
          <table>
            <thead>
              <tr>
                <th>Cliente</th>
                <th class="cl-opcional">CUIT de ingreso</th>
                <th class="cl-opcional">Mail</th>
                <th>Clave ARCA</th>
                <th class="cl-opcional">API Xubio</th>
                <th class="cl-opcional"><span class="sr-only">Acciones</span></th>
              </tr>
            </thead>
            <tbody>
              @for (c of visibles(); track c.nombre) {
                <tr [class.clicable]="perspectiva.editaClientes()" [class.activo]="formAbierto() && editando()?.nombre === c.nombre" (click)="perspectiva.editaClientes() && abrir(c)">
                  <td>
                    <span class="flex min-w-0 items-center gap-3">
                      <app-avatar [nombre]="c.nombre" />
                      <span class="min-w-0">
                        <span class="cl-nombre" [title]="c.nombre">{{ c.nombre }}</span>
                        <span class="cl-datos">
                          <span class="whitespace-nowrap"><b>CUIT:</b> <span class="mono">{{ c.arca.cuit_representado ? (c.arca.cuit_representado | cuit) : '—' }}</span></span>
                          @if (c.faltantes.length) {
                            <span class="mf-badge mf-badge-aviso" [title]="'Falta: ' + c.faltantes.join(', ')">{{ c.faltantes.length === 1 ? 'Falta 1 dato' : 'Faltan ' + c.faltantes.length + ' datos' }}</span>
                          } @else {
                            <span class="mf-badge mf-badge-acento">Completo</span>
                          }
                        </span>
                      </span>
                    </span>
                  </td>
                  <td class="mono cl-opcional whitespace-nowrap">{{ c.arca.cuit_login ? (c.arca.cuit_login | cuit) : '—' }}</td>
                  <td class="cl-mail cl-opcional" [title]="c.email ?? ''">
                    @if (c.email) { {{ c.email }} } @else { <span class="mf-tenue">Sin mail</span> }
                  </td>
                  <td>
                    @if (c.arca.tiene_clave) { <span class="mf-badge mf-badge-ok">Cargada</span> } @else { <span class="mf-badge mf-badge-aviso">Sin clave</span> }
                  </td>
                  <td class="cl-opcional">
                    @if (c.libro_propio) { <span class="mf-tenue" title="Su Libro IVA se carga a mano">No usa</span> }
                    @else if (c.xubio?.tiene_secreto) { <span class="mf-badge mf-badge-ok">Cargada</span> }
                    @else { <span class="mf-badge mf-badge-aviso">Sin API</span> }
                  </td>
                  <td class="cl-opcional text-right">
                    <button type="button" class="mf-btn mf-btn-suave mf-btn-chico" (click)="$event.stopPropagation(); abrir(c)" [disabled]="!perspectiva.editaClientes()" [attr.title]="bloqueoClientes()" [attr.aria-label]="'Editar ' + c.nombre">Editar</button>
                  </td>
                </tr>
              } @empty {
                <tr>
                  <td colspan="6">
                    <div class="cl-vacio">
                      @if (store.cargando() && !store.cargado()) {
                        Cargando clientes…
                      } @else if (busqueda() || filtro() !== 'todos') {
                        <strong>Nada para mostrar</strong>
                        <span>Ningún cliente coincide con la búsqueda o el filtro.</span>
                        <button type="button" class="mf-btn mf-btn-suave" (click)="busqueda.set(''); filtro.set('todos')">Ver todos</button>
                      } @else {
                        <strong>Todavía no hay clientes</strong>
                        <span>Cada cliente es una empresa que vas a controlar. Necesitás su nombre, la CUIT con la que entrás a ARCA, la clave fiscal, la CUIT de la empresa y la credencial de la API de Xubio.</span>
                        <button type="button" class="mf-btn" (click)="abrir(null)" [disabled]="!perspectiva.editaClientes()" [attr.title]="bloqueoClientes()">+ Cargar el primero</button>
                      }
                    </div>
                  </td>
                </tr>
              }
            </tbody>
          </table>
        </div>
        <p class="mf-ayuda cl-lista-pie">
          Se guardan en <code>config.json</code>, el mismo archivo que usa la app de escritorio.
          @if (perspectiva.canEdit()) { <a routerLink="/control" class="mf-btn-link">Ir a Nuevo control</a> }
        </p>
      </section>

      <aside class="cl-lado" aria-label="Detalle del cliente">
        @if (anchoGrande() && formAbierto()) {
          <app-cliente-form class="contents" [enPanel]="true" [(abierto)]="formAbierto" [cliente]="editando()" (guardado)="guardadoRecien.set($event)" />
        } @else {
          <section class="cl-card cl-resumen" aria-labelledby="t-resumen-cl">
            <h2 id="t-resumen-cl">Resumen</h2>
            <dl>
              <div><dt>Clientes</dt><dd>{{ store.lista().length }}</dd></div>
              <div><dt>Completos</dt><dd class="cl-ok">{{ store.lista().length - store.incompletos() }}</dd></div>
              <div><dt>Con datos faltantes</dt><dd [class.cl-mal]="store.incompletos() > 0">{{ store.incompletos() }}</dd></div>
              <div><dt>Sin clave fiscal</dt><dd [class.cl-mal]="sinClave() > 0">{{ sinClave() }}</dd></div>
            </dl>
            <p class="mf-ayuda m-0">Tocá un cliente de la lista para ver y editar sus datos{{ anchoGrande() ? ' acá' : '' }}.</p>
          </section>
          <!-- Primero se elige cómo; recién ahí aparece lo de esa forma, y nada más -->
          <section class="cl-card cl-json" aria-labelledby="t-agregar" data-tour="nuevo-cliente">
            @if (forma(); as f) {
              <header class="cl-json-cab">
                <button type="button" class="mf-icono-btn cl-volver" (click)="volverAElegir()" [disabled]="importando() || importandoExcel() || precargando()" aria-label="Elegir otra forma" title="Elegir otra forma"><app-icono nombre="derecha" [tam]="18" /></button>
                <div class="min-w-0">
                  <h2 id="t-agregar">{{ f.titulo }}</h2>
                  <p>{{ f.detalle }}</p>
                </div>
              </header>
              @if (f.id === 'excel') {
                <input #inputExcel type="file" class="cl-archivo" accept=".xlsx,.xls,.csv" aria-label="Archivo Excel de clientes" aria-describedby="cl-excel-estado"
                  (change)="alElegirExcel($event)" [disabled]="!perspectiva.editaClientes() || importandoExcel()" />
                <div id="cl-excel-estado" class="cl-json-estado" aria-live="polite">
                  @if (leyendoExcel()) {
                    <span class="mf-tenue">Leyendo archivo…</span>
                  } @else if (lecturaExcel(); as l) {
                    @if (l.error) {
                      <span class="cl-json-mal">{{ l.error }}</span>
                    } @else {
                      <p class="mf-tenue m-0 mb-1.5">{{ l.clientes.length }} {{ l.clientes.length === 1 ? 'cliente detectado' : 'clientes detectados' }}.</p>
                      <ul class="cl-json-detectados">
                        @for (c of l.clientes; track c.nombre) {
                          <li>
                            <span class="cl-json-nombre" [title]="c.nombre">{{ c.nombre }}</span>
                            <span class="mf-badge" [class.mf-badge-acento]="!c.existe" [class.mf-badge-aviso]="c.existe">{{ c.existe ? 'Se actualiza' : 'Nuevo' }}</span>
                          </li>
                        }
                      </ul>
                    }
                  } @else {
                    <span class="mf-tenue">Si ya existe, se actualiza.</span>
                  }
                </div>
                @if (nombreArchivoExcel()) {
                  <div class="cl-json-pie">
                    <button type="button" class="mf-btn-link" (click)="limpiarExcel(inputExcel)" [disabled]="importandoExcel()">Quitar</button>
                    <button type="button" class="mf-btn" (click)="importarExcel()" [disabled]="!lecturaExcel()?.clientes?.length || !perspectiva.editaClientes() || importandoExcel()" [attr.title]="bloqueoClientes()">
                      {{ importandoExcel() ? 'Guardando…' : textoCargarExcel() }}
                    </button>
                  </div>
                }
              } @else if (f.id === 'json') {
                <input #inputJson type="file" class="cl-archivo" accept=".json,.txt,application/json" aria-label="Archivo JSON de clientes" aria-describedby="cl-json-estado"
                  (change)="alElegirJson($event)" [disabled]="!perspectiva.editaClientes() || importando()" />
                <!-- Con un archivo elegido no se muestra el texto: trae claves -->
                @if (!archivoJson()) {
                <span class="mf-ayuda">o pegá el texto:</span>
                <textarea class="cl-json-texto" rows="4" spellcheck="false" autocomplete="off"
                  placeholder='{"EMPRESA S.A.": {"cuit": "…", "client_id": "…", "client_secret": "…"}}'
                  aria-label="JSON de clientes" aria-describedby="cl-json-estado" [value]="json()" (input)="json.set($any($event.target).value)"
                  [disabled]="!perspectiva.editaClientes() || importando()"></textarea>
                }
                <div id="cl-json-estado" class="cl-json-estado" aria-live="polite">
                  @if (lecturaJson(); as l) {
                    @if (l.error) {
                      <span class="cl-json-mal">{{ l.error }}</span>
                    } @else {
                      <p class="mf-tenue m-0 mb-1.5">{{ l.clientes.length }} {{ l.clientes.length === 1 ? 'cliente detectado' : 'clientes detectados' }}: {{ l.nuevos }} {{ l.nuevos === 1 ? 'nuevo' : 'nuevos' }}, {{ l.clientes.length - l.nuevos }} para actualizar.</p>
                      <ul class="cl-json-detectados">
                        @for (c of l.clientes; track c.nombre) {
                          <li>
                            <span class="cl-json-nombre" [title]="c.nombre">{{ c.nombre }}</span>
                            @if (c.api) { <span class="mf-badge mf-badge-ok" title="Trae el Client ID y el Secret ID">API</span> }
                            <span class="mf-badge" [class.mf-badge-acento]="!c.existe" [class.mf-badge-aviso]="c.existe">{{ c.existe ? 'Se actualiza' : 'Nuevo' }}</span>
                          </li>
                        }
                      </ul>
                    }
                  } @else {
                    <span class="mf-tenue">Si el cliente ya existe, se actualiza solo lo que traiga el JSON.</span>
                  }
                </div>
                <div class="cl-json-pie">
                  @if (json() || archivoJson()) {
                    <button type="button" class="mf-btn-link" (click)="limpiarJson(inputJson)" [disabled]="importando()">{{ archivoJson() ? 'Quitar' : 'Limpiar' }}</button>
                  }
                  <button type="button" class="mf-btn" (click)="importarJson()" [disabled]="!lecturaJson()?.clientes?.length || !perspectiva.editaClientes() || importando()" [attr.title]="bloqueoClientes()">
                    {{ importando() ? 'Guardando…' : textoCargar() }}
                  </button>
                </div>
              } @else {
                <div class="cl-json-pie">
                  <button type="button" class="mf-btn" (click)="precargar()" [disabled]="precargando() || !perspectiva.editaClientes()" [attr.title]="bloqueoClientes()">
                    {{ precargando() ? 'Agregando…' : 'Agregar los del estudio' }}
                  </button>
                </div>
              }
            } @else {
              <h2 id="t-agregar">Agregar clientes</h2>
              <p class="mf-ayuda m-0">¿Cómo los querés cargar?</p>
              <ul class="cl-formas">
                <li>
                  <button type="button" (click)="abrir(null)" [disabled]="!perspectiva.editaClientes()" [attr.title]="bloqueoClientes()">
                    <span class="cl-json-icono" aria-hidden="true"><app-icono nombre="persona" [tam]="20" /></span>
                    <span class="min-w-0 flex-1"><strong>Uno, a mano</strong><small>Completás sus datos en un formulario.</small></span>
                    <app-icono nombre="derecha" [tam]="16" />
                  </button>
                </li>
                @for (o of formas; track o.id) {
                  <li>
                    <button type="button" (click)="elegirForma(o.id)" [disabled]="!perspectiva.editaClientes()" [attr.title]="bloqueoClientes()">
                      <span class="cl-json-icono" aria-hidden="true">{{ o.icono }}</span>
                      <span class="min-w-0 flex-1"><strong>{{ o.opcion }}</strong><small>{{ o.corto }}</small></span>
                      <app-icono nombre="derecha" [tam]="16" />
                    </button>
                  </li>
                }
              </ul>
            }
          </section>
          <app-usuario-bot />
        }
      </aside>
    </div>

    }

    @if (!anchoGrande()) {
      <app-cliente-form [(abierto)]="formAbierto" [cliente]="editando()" (guardado)="guardadoRecien.set($event)" />
    }
  `,
})
export class ClientesPantalla {
  protected readonly store = inject(ClientesStore);
  protected readonly acceso = inject(AccesoClientesService);
  protected readonly perspectiva = inject(PerspectivaService);
  protected readonly sesion = inject(SesionService);
  /** Por qué están bloqueados los botones de edición (title). */
  protected readonly bloqueoClientes = computed(() =>
    this.perspectiva.editaClientes() ? null : 'Tu perfil solo permite ver y descargar',
  );

  protected readonly busqueda = signal('');
  /** Qué clientes se muestran (los botones de arriba de la tabla). */
  protected readonly filtro = signal<'todos' | 'completos' | 'faltantes' | 'sin_clave' | 'sin_api'>('todos');
  /** Pantalla ancha: el cliente se edita en el panel de la derecha, no en una ventana. */
  protected readonly anchoGrande = signal(typeof matchMedia !== 'undefined' && matchMedia('(min-width: 1024px)').matches);
  protected readonly formAbierto = signal(false);
  protected readonly editando = signal<Cliente | null>(null);
  protected readonly guardadoRecien = signal<string | null>(null);

  protected readonly clave = signal('');
  /** «Ver» de la contraseña de Clientes. */
  protected readonly verClave = signal(false);
  protected readonly entrando = signal(false);
  protected readonly errorClave = signal<string | null>(null);
  protected readonly precargando = signal(false);
  protected readonly avisoPrecarga = signal<{ nivel: 'ok' | 'info' | 'error'; mensajes: string[] } | null>(null);

  protected readonly formas = FORMAS;
  private readonly formaId = signal<FormaId | null>(null);
  /** La forma elegida en «Agregar clientes»; null mientras se elige. */
  protected readonly forma = computed(() => FORMAS.find((f) => f.id === this.formaId()) ?? null);

  protected elegirForma(id: FormaId): void {
    if (!this.perspectiva.editaClientes()) return;
    this.avisoPrecarga.set(null);
    this.formaId.set(id);
  }

  protected volverAElegir(): void {
    this.limpiarExcel();
    this.limpiarJson();
    this.formaId.set(null);
  }

  protected readonly sinClave = computed(() => this.store.lista().filter((c) => !c.arca.tiene_clave).length);

  protected readonly visibles = computed(() => {
    const q = this.busqueda().trim().toLocaleLowerCase('es');
    const digitos = q.replace(/\D/g, '');
    return this.store
      .lista()
      .filter((c) => {
        const f = this.filtro();
        if (f === 'completos') return !c.faltantes.length;
        if (f === 'faltantes') return c.faltantes.length > 0;
        if (f === 'sin_clave') return !c.arca.tiene_clave;
        if (f === 'sin_api') return !c.libro_propio && !c.xubio?.tiene_secreto;
        return true;
      })
      .filter(
        (c) =>
          !q ||
          c.nombre.toLocaleLowerCase('es').includes(q) ||
          (c.email ?? '').toLocaleLowerCase('es').includes(q) ||
          (digitos.length >= 3 && (c.arca.cuit_representado.includes(digitos) || c.arca.cuit_login.includes(digitos))),
      );
  });

  protected readonly filtros = computed(() => {
    const total = this.store.lista().length;
    const faltan = this.store.incompletos();
    return [
      { id: 'todos' as const, texto: 'Todos', cantidad: total, alerta: false },
      { id: 'completos' as const, texto: 'Completos', cantidad: total - faltan, alerta: false },
      { id: 'faltantes' as const, texto: 'Con datos faltantes', cantidad: faltan, alerta: true },
      { id: 'sin_clave' as const, texto: 'Sin clave fiscal', cantidad: this.sinClave(), alerta: true },
      { id: 'sin_api' as const, texto: 'Sin API de Xubio', cantidad: this.store.lista().filter((c) => !c.libro_propio && !c.xubio?.tiene_secreto).length, alerta: true },
    ];
  });

  constructor() {
    if (typeof matchMedia !== 'undefined') {
      const consulta = matchMedia('(min-width: 1024px)');
      const cambiar = (e: MediaQueryListEvent) => this.anchoGrande.set(e.matches);
      consulta.addEventListener('change', cambiar);
      inject(DestroyRef).onDestroy(() => consulta.removeEventListener('change', cambiar));
    }
    void this.acceso.revisar();
    void this.store.cargar(true);
  }

  protected async entrar(): Promise<void> {
    this.entrando.set(true);
    this.errorClave.set(null);
    try {
      await this.acceso.entrar(this.clave());
      this.clave.set('');
      void this.store.cargar(true);
    } catch (e) {
      this.errorClave.set(mensajeDeError(e, 'No se pudo verificar la contraseña.'));
    } finally {
      this.entrando.set(false);
    }
  }

  protected async bloquear(): Promise<void> {
    this.formAbierto.set(false);
    this.avisoPrecarga.set(null);
    this.guardadoRecien.set(null);
    await this.acceso.bloquear();
  }

  protected async precargar(): Promise<void> {
    if (!this.perspectiva.editaClientes()) return;
    this.precargando.set(true);
    this.avisoPrecarga.set(null);
    try {
      const r = await this.store.precargar();
      const lista = (nombres: string[]) => nombres.join(', ').replace(/\.$/, '');
      const mensajes: string[] = [];
      if (r.agregados.length) mensajes.push(`Se agregaron ${r.agregados.length}: ${lista(r.agregados)}.`);
      if (r.completados.length) mensajes.push(`Se completó la clave fiscal de ${r.completados.length}: ${lista(r.completados)}.`);
      if (r.ya_estaban.length) mensajes.push(`Ya estaban ${r.ya_estaban.length}.`);
      if (!r.con_clave) {
        mensajes.push(`Falta la clave fiscal del CUIT de ingreso ${formatearCuit(r.cuit_ingreso)}: cargala editando uno de ellos y volvé a precargar para que se copie al resto.`);
      }
      const hubo = r.agregados.length || r.completados.length;
      this.avisoPrecarga.set({ nivel: hubo ? 'ok' : 'info', mensajes: mensajes.length ? mensajes : ['No había nada para agregar.'] });
      this.volverAElegir();
    } catch (e) {
      this.avisoPrecarga.set({ nivel: 'error', mensajes: [mensajeDeError(e, 'No se pudieron precargar los clientes.')] });
    } finally {
      this.precargando.set(false);
    }
  }

  /** El JSON de «Desde un JSON»: lo pegado o lo que trae el archivo. */
  protected readonly json = signal('');
  protected readonly archivoJson = signal('');
  protected readonly importando = signal(false);

  /** Lo que se detecta en el JSON mientras se escribe (null con el cuadro vacío). */
  protected readonly lecturaJson = computed(() => {
    if (!this.json().trim()) return this.archivoJson() ? { clientes: [], nuevos: 0, error: 'El archivo está vacío.' } : null;
    try {
      const clientes = leerClientesJson(this.json()).map((c) => ({ nombre: c.nombre, existe: !!this.existente(c.nombre), api: !!c.xubio }));
      return { clientes, nuevos: clientes.filter((c) => !c.existe).length, error: null };
    } catch (e) {
      return { clientes: [], nuevos: 0, error: mensajeDeError(e, 'No se pudo leer el JSON.') };
    }
  });

  protected async alElegirJson(evento: Event): Promise<void> {
    const input = evento.target as HTMLInputElement;
    const archivo = input.files?.[0];
    this.limpiarJson();
    if (!archivo) return;
    try {
      const datos = await archivo.arrayBuffer();
      let texto: string;
      try {
        texto = new TextDecoder('utf-8', { fatal: true }).decode(datos);
      } catch {
        texto = new TextDecoder('windows-1252').decode(datos); // guardado como «ANSI» en el Bloc de notas
      }
      // Mientras se leía se eligió otro, o se salió de esta forma.
      if (input.files?.[0] !== archivo || !input.isConnected) return;
      this.json.set(texto);
      this.archivoJson.set(archivo.name);
    } catch (e) {
      this.avisoPrecarga.set({ nivel: 'error', mensajes: [mensajeDeError(e, 'No se pudo leer el archivo.')] });
    }
  }

  protected limpiarJson(input?: HTMLInputElement): void {
    this.json.set('');
    this.archivoJson.set('');
    if (input) input.value = '';
  }

  protected readonly textoCargar = computed(() => {
    const n = this.lecturaJson()?.clientes.length ?? 0;
    return n > 1 ? `Cargar ${n} clientes` : 'Cargar cliente';
  });

  /** El cliente ya cargado con ese nombre (sin mayúsculas ni punto final). */
  private existente(nombre: string): Cliente | undefined {
    const clave = (n: string) => n.trim().replace(/\.+$/, '').toLocaleLowerCase('es');
    return this.store.lista().find((c) => clave(c.nombre) === clave(nombre));
  }

  /** «Cargar»: da de alta (o actualiza, si ya está) cada cliente del JSON. */
  protected async importarJson(): Promise<void> {
    if (!this.perspectiva.editaClientes() || this.importando()) return;
    let clientes;
    try {
      clientes = leerClientesJson(this.json());
    } catch (e) {
      this.avisoPrecarga.set({ nivel: 'error', mensajes: [mensajeDeError(e, 'No se pudo leer el JSON.')] });
      return;
    }
    this.importando.set(true);
    this.avisoPrecarga.set(null);
    this.guardadoRecien.set(null);
    const agregados: string[] = [];
    const actualizados: string[] = [];
    const errores: string[] = [];
    for (const datos of clientes) {
      const existente = this.existente(datos.nombre);
      try {
        // Uno que ya estaba conserva su nombre y su mail si el JSON no los trae.
        await this.store.guardar(existente?.nombre ?? null, {
          ...datos,
          nombre: existente?.nombre ?? datos.nombre,
          email: datos.email ?? existente?.email,
        });
        (existente ? actualizados : agregados).push(existente?.nombre ?? datos.nombre);
      } catch (e) {
        errores.push(`${datos.nombre}: ${mensajeDeError(e, 'no se pudo guardar.')}`);
      }
    }
    this.importando.set(false);
    const mensajes = [
      ...(agregados.length ? [`Se agregó: ${listar(agregados)}.`] : []),
      ...(actualizados.length ? [`Se actualizó: ${listar(actualizados)}.`] : []),
      ...errores,
    ];
    this.avisoPrecarga.set({ nivel: errores.length ? 'error' : 'ok', mensajes });
    if (!errores.length) this.volverAElegir();
  }

  // --- Desde un Excel -------------------------------------------------

  protected readonly nombreArchivoExcel = signal('');
  protected readonly leyendoExcel = signal(false);
  protected readonly importandoExcel = signal(false);
  protected readonly lecturaExcel = signal<{ clientes: { nombre: string; existe: boolean }[]; error: string | null } | null>(null);
  private clientesExcel: ClienteEntrada[] = [];

  protected readonly textoCargarExcel = computed(() => {
    const n = this.lecturaExcel()?.clientes.length ?? 0;
    return n > 1 ? `Cargar ${n} clientes` : 'Cargar cliente';
  });

  protected async alElegirExcel(evento: Event): Promise<void> {
    const input = evento.target as HTMLInputElement;
    const archivo = input.files?.[0];
    if (!archivo) {
      this.limpiarExcel(input);
      return;
    }
    this.nombreArchivoExcel.set(archivo.name);
    this.leyendoExcel.set(true);
    this.lecturaExcel.set(null);
    this.clientesExcel = [];
    try {
      const clientes = await leerClientesExcel(archivo);
      this.clientesExcel = clientes;
      this.lecturaExcel.set({
        clientes: clientes.map((c) => ({ nombre: c.nombre, existe: !!this.existente(c.nombre) })),
        error: null,
      });
    } catch (e) {
      this.lecturaExcel.set({ clientes: [], error: mensajeDeError(e, 'No se pudo leer el Excel.') });
    } finally {
      this.leyendoExcel.set(false);
    }
  }

  protected limpiarExcel(input?: HTMLInputElement): void {
    this.nombreArchivoExcel.set('');
    this.lecturaExcel.set(null);
    this.clientesExcel = [];
    if (input) input.value = '';
  }

  /** Da de alta (o actualiza) cada cliente detectado en el Excel. */
  protected async importarExcel(): Promise<void> {
    if (!this.perspectiva.editaClientes() || this.importandoExcel() || !this.clientesExcel.length) return;
    const clientes = this.clientesExcel;
    this.importandoExcel.set(true);
    this.avisoPrecarga.set(null);
    this.guardadoRecien.set(null);
    const agregados: string[] = [];
    const actualizados: string[] = [];
    const errores: string[] = [];
    for (const datos of clientes) {
      const existente = this.existente(datos.nombre);
      try {
        await this.store.guardar(existente?.nombre ?? null, {
          ...datos,
          nombre: existente?.nombre ?? datos.nombre,
          email: datos.email ?? existente?.email,
        });
        (existente ? actualizados : agregados).push(existente?.nombre ?? datos.nombre);
      } catch (e) {
        errores.push(`${datos.nombre}: ${mensajeDeError(e, 'no se pudo guardar.')}`);
      }
    }
    this.importandoExcel.set(false);
    const mensajes = [
      ...(agregados.length ? [`Se agregó: ${listar(agregados)}.`] : []),
      ...(actualizados.length ? [`Se actualizó: ${listar(actualizados)}.`] : []),
      ...errores,
    ];
    this.avisoPrecarga.set({ nivel: errores.length ? 'error' : 'ok', mensajes });
    if (!errores.length) this.volverAElegir();
  }

  protected abrir(c: Cliente | null): void {
    if (!this.perspectiva.editaClientes()) return;
    this.editando.set(c);
    this.guardadoRecien.set(null);
    this.formAbierto.set(true);
  }
}
