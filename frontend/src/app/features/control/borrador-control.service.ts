import { Injectable, signal } from '@angular/core';
import { LibroPropioSubido } from '../../core/models';

export type ModoPeriodo = 'mes' | 'anio' | 'rango';

/** Lo que muestra «Período y operaciones»: el de todos o el de un cliente. */
export interface FotoPeriodo {
  periodo: { modo: ModoPeriodo; mes: string; anio: string; desde: string; hasta: string };
  operaciones: { ventas: boolean; compras: boolean };
}

/** Lo armado en Nuevo control al irse a otra pantalla. */
export interface BorradorControl {
  clientes: string[];
  /** Lo que mostraba el panel: lo de todos o lo de `clienteActivo`. */
  panel: FotoPeriodo;
  clienteActivo: string | null;
  general: FotoPeriodo | null;
  porCliente: Record<string, FotoPeriodo>;
  periodoDelLibro: string | null;
  avisoFechasLibros: string | null;
}

/**
 * Nuevo control se destruye al cambiar de pantalla: acá queda lo que se estaba armando y
 * los Libros IVA ya cargados (MATERIALES), para encontrarlo igual al volver. Vive en
 * memoria: se pierde al recargar o cerrar la app.
 */
@Injectable({ providedIn: 'root' })
export class BorradorControlService {
  borrador: BorradorControl | null = null;
  /** Por cliente y operación, el Libro IVA ya cargado en el servidor. */
  readonly libros = signal<Record<string, Partial<Record<'Ventas' | 'Compras', LibroPropioSubido>>>>({});
  /** El cliente cuyo Libro IVA se está subiendo (sigue aunque se cambie de pantalla). */
  readonly subiendoLibro = signal<string | null>(null);
  /** Un libro terminó de subirse con la pantalla cerrada: falta tomar su período. */
  readonly porAplicar = signal<string | null>(null);
}
