import { periodoLegibleDe } from '../../core/fechas';
import { ResumenEjecucion } from '../../core/models';

/** Cómo se nombra cada control del historial: lo mismo en la lista de la izquierda y en el panel «Por mes». */

const mayuscula = (t: string) => t.charAt(0).toUpperCase() + t.slice(1);

/** El cliente del control (lo que se busca a ojo); con varios, el primero y cuántos más. */
export function clienteDe(h: ResumenEjecucion): string {
  const nombres = h.nombres ?? [];
  if (!nombres.length) return h.clientes ? `${h.clientes} ${h.clientes === 1 ? 'cliente' : 'clientes'}` : 'Sin clientes';
  return nombres.length === 1 ? nombres[0] : `${nombres[0]} y ${nombres.length - 1} más`;
}

export function periodoDe(h: ResumenEjecucion): string {
  return mayuscula(periodoLegibleDe(h.periodo));
}

export function horaDe(iso: string): string {
  const d = new Date(iso);
  return isNaN(d.getTime()) ? '' : d.toLocaleTimeString('es-AR', { hour: '2-digit', minute: '2-digit', hour12: false });
}

export interface EstadoControl {
  tipo: 'ok' | 'mal' | 'error' | 'curso' | 'gris';
  texto: string;
}

/** Cómo terminó, en pocas palabras. */
export function estadoDe(h: ResumenEjecucion): EstadoControl {
  const { ok, con_errores: mal, pendientes } = h.totales;
  if (h.estado === 'en_curso') return { tipo: 'curso', texto: 'En curso…' };
  if (h.estado === 'esperando') return { tipo: 'curso', texto: 'Esperando respuesta' };
  if (h.estado === 'cancelada') return { tipo: 'gris', texto: 'Cancelado' };
  if (h.estado === 'error') return { tipo: 'error', texto: 'Se cortó' };
  if (h.estado === 'frenada') return { tipo: 'mal', texto: pendientes ? `Frenado, faltan ${pendientes}` : 'Frenado' };
  if (ok + mal + pendientes === 1) return mal ? { tipo: 'mal', texto: 'Con errores' } : pendientes ? { tipo: 'gris', texto: 'Sin hacer' } : { tipo: 'ok', texto: 'Terminado' };
  if (mal) return { tipo: 'mal', texto: `${mal} con errores` };
  if (pendientes) return { tipo: 'gris', texto: `${pendientes} sin hacer` };
  return ok ? { tipo: 'ok', texto: 'Terminado' } : { tipo: 'gris', texto: '—' };
}
