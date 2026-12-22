import { HttpClient, HttpErrorResponse, HttpInterceptorFn } from '@angular/common/http';
import { Injectable, PLATFORM_ID, computed, inject, signal } from '@angular/core';
import { isPlatformBrowser } from '@angular/common';
import { catchError, firstValueFrom, throwError, timeout } from 'rxjs';
import { environment } from '../../../environments/environment';
import { Rol, Usuario } from '../models';

/**
 * Quién usa la app. Lo dice el servidor en /api/sesion/modo:
 *
 * - En la web hay que ingresar, con usuario y contraseña (/api/sesion/ingresar) o
 *   desde ContadorWeb, que abre el módulo con `?pase=<pase firmado>` y acá se canjea
 *   en /api/sesion/entrar. Las dos dan un token de sesión (queda en esta pestaña) que
 *   va en `Authorization: Bearer` en cada pedido. Ver backend/app/core/ingreso.py.
 * - En la PC (app de escritorio) no hay ingreso: la identidad es un usuario de prueba
 *   que puede todo y se manda en encabezados X-Usuario-*.
 */

/** Un usuario de prueba con su nivel de ContadorWeb. */
export interface UsuarioDePrueba extends Usuario {
  nivel: string;
  modulos: string[];
}

export const MODULO_CONTROL = 'Impuestos/Control de facturas';

/** Los niveles de ContadorWeb: los administradores hacen todo, el usuario solo mira y descarga. */
export const USUARIOS_DE_PRUEBA: readonly UsuarioDePrueba[] = [
  { id: 'prueba-general', nombre: 'Administrador General de prueba', roles: ['opera', 'mira'], nivel: '200', nivel_nombre: 'Administrador General', modulos: ['*'] },
  { id: 'prueba-admin', nombre: 'Administrador de prueba', roles: ['opera', 'mira'], nivel: '100', nivel_nombre: 'Administrador', modulos: ['*'] },
  { id: 'prueba-usuario', nombre: 'Usuario de prueba', roles: ['mira'], nivel: '10', nivel_nombre: 'Usuario', modulos: [MODULO_CONTROL] },
];

/**
 * La app espera esta respuesta antes de pintar la primera pantalla: si el backend
 * no contesta, a los 5 s se sigue igual (las pantallas avisan el error).
 */
const ESPERA_MS = 5000;

const CLAVE_TOKEN = 'control-fct.sesion';

function leer(almacen: 'local' | 'session', clave: string): string | null {
  try {
    const a = almacen === 'local' ? globalThis.localStorage : globalThis.sessionStorage;
    return a ? a.getItem(clave) : null;
  } catch {
    return null;
  }
}

function escribir(almacen: 'local' | 'session', clave: string, valor: string | null): void {
  try {
    const a = almacen === 'local' ? globalThis.localStorage : globalThis.sessionStorage;
    if (!a) return;
    if (valor === null) a.removeItem(clave);
    else a.setItem(clave, valor);
  } catch {
    // Sin almacenamiento (modo privado): dura hasta recargar.
  }
}

interface Token {
  token: string;
  expira: number;
}

function tokenGuardado(): Token | null {
  try {
    const t = JSON.parse(leer('session', CLAVE_TOKEN) ?? 'null') as Token | null;
    return t && t.token && t.expira * 1000 > Date.now() ? t : null;
  } catch {
    return null;
  }
}

@Injectable({ providedIn: 'root' })
export class SesionService {
  private readonly http = inject(HttpClient);
  private readonly navegador = isPlatformBrowser(inject(PLATFORM_ID));

  /** Modo local (sin ContadorWeb): siempre el Administrador de prueba, que puede todo. */
  readonly identidadElegida = signal<UsuarioDePrueba>(USUARIOS_DE_PRUEBA[1]);
  /** La sesión abierta con el pase de ContadorWeb. */
  private readonly token = signal<Token | null>(tokenGuardado());
  /** Lo que confirmó el backend (/api/yo): es lo que usan las pantallas. */
  readonly usuario = signal<Usuario | null>(null);
  /** El servidor pide ingresar (la versión web) y todavía no se ingresó. */
  readonly necesitaIngresar = signal(false);
  /** También se puede entrar desde ContadorWeb. */
  readonly contadorweb = signal(false);
  private conLogin = false;
  /** Por qué no hay sesión (pase vencido, sin acceso...): se muestra en lugar de las pantallas. */
  readonly sinSesion = signal<string | null>(null);

  /** true = la sesión viene de ContadorWeb (no se muestran los usuarios de prueba). */
  readonly conectado = computed(() => this.usuario()?.conectado ?? false);
  /** Corre controles, sube a Xubio y edita clientes. Sin esto, solo ve y descarga. */
  readonly puedeOperar = computed(() => this.tiene('opera'));
  readonly administra = computed(() => this.tiene('administra'));

  tiene(rol: Rol): boolean {
    return this.usuario()?.roles.includes(rol) ?? false;
  }

  /** Al abrir la app: canjea el pase de ContadorWeb (si vino) y pregunta quién es. */
  async iniciar(): Promise<void> {
    if (!this.navegador) return;
    const pase = this.sacarPaseDeLaDireccion();
    try {
      const modo = await firstValueFrom(this.http.get<{ login: boolean; contadorweb: boolean }>(`${environment.apiUrl}/sesion/modo`).pipe(timeout(ESPERA_MS)));
      this.conLogin = modo.login;
      this.contadorweb.set(modo.contadorweb);
    } catch {
      // Sin backend todavía: lo que sigue avisa.
    }
    if (pase) {
      try {
        const r = await firstValueFrom(this.http.post<Token & { usuario: Usuario }>(`${environment.apiUrl}/sesion/entrar`, { pase }).pipe(timeout(ESPERA_MS)));
        this.guardarToken({ token: r.token, expira: r.expira });
      } catch (e) {
        this.guardarToken(null);
        this.usuario.set(null);
        this.sinSesion.set(mensajeDe(e, 'No se pudo abrir la sesión de ContadorWeb. Volvé a abrir Control de facturas desde el menú.'));
        this.necesitaIngresar.set(this.conLogin);
        return;
      }
    }
    if (this.conLogin && !this.token()) {
      this.necesitaIngresar.set(true);
      return;
    }
    try {
      this.usuario.set(await firstValueFrom(this.http.get<Usuario>(`${environment.apiUrl}/yo`).pipe(timeout(ESPERA_MS))));
      this.sinSesion.set(null);
    } catch (e) {
      if (e instanceof HttpErrorResponse && (e.status === 401 || e.status === 403)) {
        if (e.status === 401) this.guardarToken(null);
        this.usuario.set(null);
        this.sinSesion.set(mensajeDe(e, 'Entrá a Control de facturas desde ContadorWeb.'));
        this.necesitaIngresar.set(this.conLogin);
      } else {
        // Sin backend todavía: se muestra la identidad elegida igual; los pedidos avisan el error.
        this.usuario.set(this.token() ? null : this.identidadElegida());
      }
    }
  }

  /** Usuario y contraseña. Devuelve qué falló, o null si entró (y vuelve a cargar la página con la sesión). */
  async ingresar(usuario: string, clave: string): Promise<string | null> {
    try {
      const r = await firstValueFrom(this.http.post<Token>(`${environment.apiUrl}/sesion/ingresar`, { usuario, clave }));
      this.guardarToken({ token: r.token, expira: r.expira });
    } catch (e) {
      return mensajeDe(e, 'No se pudo ingresar. Revisá la conexión y probá de nuevo.');
    }
    window.location.reload();
    return null;
  }

  /** «Salir»: la sesión deja de valer también en el servidor. */
  async salir(): Promise<void> {
    try {
      await firstValueFrom(this.http.post(`${environment.apiUrl}/sesion/salir`, {}).pipe(timeout(ESPERA_MS)));
    } catch {
      // Igual se olvida acá; en el servidor vence sola.
    }
    this.guardarToken(null);
    window.location.reload();
  }

  /** El servidor contestó que la sesión ya no vale (venció o la cerró el administrador). */
  seVencio(mensaje: string): void {
    if (this.necesitaIngresar()) return;
    this.guardarToken(null);
    this.sinSesion.set(mensaje);
    this.necesitaIngresar.set(true);
  }

  /** Lo que lleva cada pedido a la API: el token de ContadorWeb o, en modo local, el usuario de prueba. */
  encabezados(): Record<string, string> {
    const t = this.token();
    if (t) return { Authorization: `Bearer ${t.token}` };
    const u = this.identidadElegida();
    return {
      'X-Usuario-Id': u.id,
      'X-Usuario-Nombre': encodeURIComponent(u.nombre),
      'X-Usuario-Nivel': u.nivel,
      'X-Usuario-Modulos': u.modulos.map(encodeURIComponent).join(','),
    };
  }

  private guardarToken(t: Token | null): void {
    this.token.set(t);
    escribir('session', CLAVE_TOKEN, t ? JSON.stringify(t) : null);
  }

  /** El pase va una sola vez: se saca de la barra para que no quede en el historial. */
  private sacarPaseDeLaDireccion(): string | null {
    try {
      const url = new URL(window.location.href);
      const pase = url.searchParams.get('pase');
      if (!pase) return null;
      url.searchParams.delete('pase');
      window.history.replaceState(window.history.state, '', url.pathname + url.search + url.hash);
      return pase;
    } catch {
      return null;
    }
  }
}

function mensajeDe(e: unknown, porDefecto: string): string {
  const detalle = e instanceof HttpErrorResponse ? e.error?.detail : null;
  return (typeof detalle === 'string' ? detalle : detalle?.mensaje) || porDefecto;
}

/** Le agrega la identidad a cada pedido a la API. */
export const sesionInterceptor: HttpInterceptorFn = (req, next) => {
  if (!req.url.startsWith(environment.apiUrl) || /\/sesion\/(entrar|ingresar|modo)$/.test(req.url)) return next(req);
  const sesion = inject(SesionService);
  return next(req.clone({ setHeaders: sesion.encabezados() })).pipe(
    catchError((e: unknown) => {
      if (e instanceof HttpErrorResponse && e.status === 401 && e.error?.detail?.code === 'sin_sesion') {
        sesion.seVencio(mensajeDe(e, 'Tu sesión terminó. Volvé a ingresar.'));
      }
      return throwError(() => e);
    }),
  );
};
