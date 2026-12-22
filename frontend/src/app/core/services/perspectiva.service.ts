import { Injectable, computed, inject, signal } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { escribirTexto, leerTexto } from '../almacen';
import { SesionService } from './sesion.service';

/**
 * Con qué perspectiva se mira la app, según los roles que da el servidor:
 *
 * - `empleado` (perfil Supervisor en la web): no ve nada de Nuevo control (ni la pestaña ni los botones que
 *   llevan ahí). El resto lo ve con las acciones bloqueadas; sí puede descargar todo.
 * - `total`: puede usar todo.
 *
 * Esto solo acomoda la pantalla: lo que de verdad se puede lo controla el servidor
 * (`permitido` en backend/app/core/ingreso.py). La perspectiva solo puede **bajar**
 * permisos: quien solo mira queda siempre en `empleado` y no ve la pantalla de
 * elección. Quien opera (o el modo local) elige; la elección vive en sessionStorage,
 * así que dura lo que dura la pestaña.
 */
export type Perspectiva = 'empleado' | 'total';

export const NOMBRE_PERSPECTIVA: Record<Perspectiva, string> = {
  empleado: 'Solo ver',
  total: 'Acceso Total',
};

export const BLOQUEADO_SOLO_VER = 'Tu perfil solo permite ver y descargar';

const CLAVE = 'control-fct.perspectiva';

/**
 * Elegir vista («¿Cómo deseas ingresar?», «Vista: …», «Cambiar perfil»). Apagado por
 * ahora: quien puede Acceso Total entra directo con todo. El empleado real de
 * ContadorWeb sigue restringido igual (eso no depende de este interruptor).
 */
export const VISTAS_ACTIVAS = false;

function guardada(): Perspectiva | null {
  const v = leerTexto('session', CLAVE);
  return v === 'empleado' || v === 'total' ? v : null;
}

@Injectable({ providedIn: 'root' })
export class PerspectivaService {
  private readonly sesion = inject(SesionService);

  /** Lo que se eligió en esta pestaña (null = todavía no se eligió). */
  private readonly elegida = signal<Perspectiva | null>(guardada());

  /** Los roles reales permiten «Acceso Total» (operador, administrador o modo local). */
  readonly puedeAccesoTotal = computed(() => this.sesion.puedeOperar());

  /** Se muestran la elección de vista y «Cambiar perfil». */
  readonly vistasActivas = VISTAS_ACTIVAS;

  /** La perspectiva con la que se pinta todo. */
  readonly perspectiva = computed<Perspectiva | null>(() => {
    if (!this.puedeAccesoTotal()) return 'empleado';
    return VISTAS_ACTIVAS ? this.elegida() : 'total';
  });

  /** Hay que mostrar la pantalla «¿Cómo deseas ingresar?». */
  readonly necesitaElegir = computed(() => this.perspectiva() === null);

  /** Correr controles, cargar en Xubio, editar clientes… (descargar no lo necesita). */
  readonly canEdit = computed(() => this.perspectiva() === 'total');

  /** Para el `title` de un botón bloqueado: explica por qué no responde. */
  readonly motivoBloqueo = computed(() => (this.canEdit() ? null : BLOQUEADO_SOLO_VER));

  /** Editar clientes pide el rol, y además la vista de Acceso Total. */
  readonly editaClientes = computed(() => this.sesion.puedeOperar() && this.canEdit());

  readonly nombre = computed(() => {
    const p = this.perspectiva();
    return p ? NOMBRE_PERSPECTIVA[p] : '';
  });

  elegir(p: Perspectiva): void {
    if (p === 'total' && !this.puedeAccesoTotal()) return;
    this.elegida.set(p);
    escribirTexto('session', CLAVE, p);
  }

  /** «Cambiar perfil»: borra la elección y vuelve a la pantalla inicial. */
  cambiar(): void {
    this.elegida.set(null);
    escribirTexto('session', CLAVE, null);
  }
}

/** La pantalla Usuarios es solo del administrador. */
export const soloAdministrador: CanActivateFn = () => inject(SesionService).administra() || inject(Router).parseUrl('/');

/** Nuevo control no existe para quien solo mira: va a Ejecuciones. */
export const soloAccesoTotal: CanActivateFn = () => inject(PerspectivaService).canEdit() || inject(Router).parseUrl('/ejecuciones');

/** La pantalla de inicio según la perspectiva. */
export function inicioSegunPerspectiva(): string {
  return inject(PerspectivaService).canEdit() ? 'control' : 'ejecuciones';
}
