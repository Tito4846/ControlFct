import { Injectable, computed, signal } from '@angular/core';
import { LecturaExcel } from '../../core/models';
import { Zona } from './sectores';

/**
 * Historial del Conversor: cada comprobante que se bajó a Excel o se subió a Xubio.
 *
 * Por ahora vive en el navegador: lo leído en localStorage y la imagen o el PDF
 * original en IndexedDB (ver `ArchivosHistorial`; en localStorage no entran). Para pasarlo al backend alcanza con
 * reemplazar `leer()` / `escribir()` por llamadas a la API: el resto de la pantalla
 * solo usa `registros`, `registrar`, `deLectura` y `cantidad`.
 */

export type EstadoHistorial = 'xubio' | 'excel';

/** Un tique que salió de una foto con varios (leído con el recuadro). */
export interface FotoHistorial {
  /** La misma foto subida una vez: todos sus tiques comparten este id. */
  grupo: string;
  /** El nombre de la foto («tiques.jpg»). */
  nombre: string;
  /** El número del tique en la foto y dónde está. */
  n: number;
  zona: Zona;
  /** Se guardó la foto entera (en IndexedDB, por `claveDeFoto(grupo)`). */
  conArchivo?: boolean;
}

export interface RegistroHistorial {
  /** Emisor + tipo + número: el mismo comprobante, aunque venga de otro archivo. */
  clave: string;
  /** «FC A», «NC B»… */
  tipo: string;
  numero: string;
  total: number | null;
  /** El proveedor (compra) o el cliente (venta); sin estudio elegido, el emisor. */
  razonSocial: string;
  cuit: string;
  archivo: string;
  empresa: string;
  operacion: 'Compras' | 'Ventas' | null;
  /** Lo que se hizo con él (puede ser las dos cosas). */
  estados: EstadoHistorial[];
  /** La última vez que se exportó (ISO). */
  fecha: string;
  /** Lo leído y corregido, para «Reabrir» (sin el texto crudo, que pesa). */
  lectura: LecturaExcel;
  /** Se guardó la imagen o el PDF original (en IndexedDB, por `clave`). */
  conArchivo?: boolean;
  /** Si salió de una foto con varios tiques: el historial los muestra juntos. */
  foto?: FotoHistorial;
}

/** Dónde se guarda la foto entera de un grupo (una sola vez para todos sus tiques). */
export const claveDeFoto = (grupo: string) => `foto|${grupo}`;

const CLAVE_STORAGE = 'cf-historial-v1';
const MAXIMO = 200;
/** Más grande no se guarda (el comprobante queda igual, sin la vista). */
const ARCHIVO_MAXIMO = 15 * 1024 * 1024;

/** «1 - Factura A» → «FC A»; «3 - Nota de Crédito B» → «NC B». */
export function tipoCorto(tipo: string | undefined): string {
  const t = (tipo ?? '').replace(/^\s*\d+\s*-\s*/, '').trim();
  return t
    .replace(/^factura de cr[eé]dito electr[oó]nica mipymes \(fce\)/i, 'FCE')
    .replace(/^nota de cr[eé]dito/i, 'NC')
    .replace(/^nota de d[eé]bito/i, 'ND')
    .replace(/^tique factura/i, 'TF')
    .replace(/^factura/i, 'FC');
}

/** «30/11 17:30». */
export function fechaCorta(iso: string): string {
  const d = new Date(iso);
  const dos = (n: number) => String(n).padStart(2, '0');
  return `${dos(d.getDate())}/${dos(d.getMonth() + 1)} ${dos(d.getHours())}:${dos(d.getMinutes())}`;
}

export function textoEstados(estados: EstadoHistorial[]): string {
  return estados.map((e) => (e === 'xubio' ? 'Subido a Xubio' : 'Excel descargado')).join(' y ');
}

export function claveDe(l: LecturaExcel): string {
  const e = l.encabezado ?? {}; // un archivo que no se pudo leer viene sin encabezado
  const numero = (e['numero'] ?? '').replace(/\D/g, '');
  if (!numero) return '';
  return [(e['emisor_cuit'] ?? '').replace(/\D/g, ''), tipoCorto(e['tipo']), numero].join('|');
}

@Injectable({ providedIn: 'root' })
export class HistorialConversor {
  private readonly lista = signal<RegistroHistorial[]>(leer());
  private readonly archivos = new ArchivosHistorial();

  constructor() {
    // Los archivos de registros que ya no están (descartados por la cuota del navegador).
    void this.archivos.dejarSolo(this.clavesConArchivo());
  }

  /** Las claves de IndexedDB que siguen en uso: las de cada registro y la foto de cada grupo. */
  private clavesConArchivo(): Set<string> {
    return new Set(this.lista().flatMap((r) => [r.clave, ...(r.foto ? [claveDeFoto(r.foto.grupo)] : [])]));
  }

  /** Del más reciente al más viejo. */
  readonly registros = computed(() => [...this.lista()].sort((a, b) => b.fecha.localeCompare(a.fecha)));
  readonly cantidad = computed(() => this.lista().length);

  /** El registro de ese comprobante, si ya se exportó. */
  deLectura(l: LecturaExcel): RegistroHistorial | null {
    const clave = claveDe(l);
    return clave ? (this.lista().find((r) => r.clave === clave) ?? null) : null;
  }

  /**
   * `archivo`: la imagen o el PDF original, para verlo al reabrir. `foto`: si el tique
   * salió de una foto con varios, de cuál (y la foto entera, que se guarda una vez por grupo).
   */
  registrar(
    l: LecturaExcel,
    estado: EstadoHistorial,
    contexto: { empresa?: string; operacion?: 'Compras' | 'Ventas' | null } = {},
    archivo?: File | null,
    foto?: { datos: Omit<FotoHistorial, 'conArchivo'>; archivo?: File | null },
  ): void {
    const clave = claveDe(l);
    if (!clave) return;
    const guardaArchivo = !!archivo && archivo.size <= ARCHIVO_MAXIMO;
    if (guardaArchivo) void this.archivos.guardar(clave, archivo);
    let datosFoto: FotoHistorial | undefined;
    if (foto) {
      const grupo = foto.datos.grupo;
      const yaGuardada = this.lista().some((r) => r.foto?.grupo === grupo && r.foto.conArchivo);
      const guardaFoto = !yaGuardada && !!foto.archivo && foto.archivo.size <= ARCHIVO_MAXIMO;
      if (guardaFoto) void this.archivos.guardar(claveDeFoto(grupo), foto.archivo!);
      datosFoto = { ...foto.datos, conArchivo: yaGuardada || guardaFoto };
    }
    const e = l.encabezado;
    const lado = contexto.operacion === 'Ventas' ? 'receptor' : 'emisor';
    const previo = this.lista().find((r) => r.clave === clave);
    const registro: RegistroHistorial = {
      clave,
      tipo: tipoCorto(e['tipo']) || 'Comprobante',
      numero: e['numero'] ?? '',
      total: l.totales['total'] ?? null,
      razonSocial: e[lado] || e['emisor'] || '',
      cuit: e[`${lado}_cuit`] || e['emisor_cuit'] || '',
      archivo: l.archivo,
      empresa: contexto.empresa ?? previo?.empresa ?? '',
      operacion: contexto.operacion ?? previo?.operacion ?? null,
      estados: [...new Set([...(previo?.estados ?? []), estado])],
      fecha: new Date().toISOString(),
      lectura: { ...l, texto: '' },
      conArchivo: guardaArchivo || !!previo?.conArchivo,
      foto: datosFoto ?? previo?.foto,
    };
    const todos = [registro, ...this.lista().filter((r) => r.clave !== clave)];
    this.lista.set(todos.slice(0, MAXIMO));
    escribir(this.lista());
    if (todos.length > MAXIMO) void this.archivos.dejarSolo(this.clavesConArchivo());
  }

  /** La foto entera de un grupo de tiques, si se guardó. */
  fotoDe(f: FotoHistorial): Promise<File | null> {
    return f.conArchivo ? this.archivos.leer(claveDeFoto(f.grupo)).then((a) => a && new File([a], f.nombre, { type: a.type })) : Promise.resolve(null);
  }

  /** La imagen o el PDF original de ese registro, si se guardó. */
  archivoDe(r: RegistroHistorial): Promise<File | null> {
    return r.conArchivo ? this.archivos.leer(r.clave) : Promise.resolve(null);
  }

  /** Saca un comprobante del historial (no toca lo que ya se subió a Xubio ni el Excel bajado). */
  borrar(clave: string): void {
    this.borrarVarios([clave]);
  }

  /** Saca varios (los tiques de una foto); la foto entera se borra con el último de su grupo. */
  borrarVarios(claves: string[]): void {
    const fuera = new Set(claves);
    this.lista.update((ls) => ls.filter((r) => !fuera.has(r.clave)));
    escribir(this.lista());
    void this.archivos.dejarSolo(this.clavesConArchivo());
  }

  /** Vacía el historial. */
  borrarTodo(): void {
    this.lista.set([]);
    localStorage.removeItem(CLAVE_STORAGE);
    void this.archivos.dejarSolo(new Set());
  }
}

function leer(): RegistroHistorial[] {
  try {
    const datos = JSON.parse(localStorage.getItem(CLAVE_STORAGE) ?? '[]');
    return Array.isArray(datos) ? datos : [];
  } catch {
    return [];
  }
}

function escribir(registros: RegistroHistorial[]): void {
  // Si no entra (cuota del navegador), se descartan los más viejos hasta que entre.
  for (let n = registros.length; n > 0; n = Math.floor(n * 0.7)) {
    try {
      localStorage.setItem(CLAVE_STORAGE, JSON.stringify(registros.slice(0, n)));
      return;
    } catch {
      // seguir probando con menos
    }
  }
}

/**
 * Las imágenes y PDF originales del historial, en IndexedDB (clave del registro → File).
 * Base aparte de la de guardado.ts, que el Conversor vacía al abrir.
 */
class ArchivosHistorial {
  private static readonly BASE = 'cf-historial-archivos';
  private static readonly TABLA = 'archivos';

  guardar(clave: string, archivo: File): Promise<unknown> {
    return this.operar('readwrite', (t) => t.put(archivo, clave));
  }

  async leer(clave: string): Promise<File | null> {
    const r = await this.operar<unknown>('readonly', (t) => t.get(clave));
    return r instanceof Blob ? (r instanceof File ? r : new File([r], clave, { type: r.type })) : null;
  }

  borrar(clave: string): Promise<unknown> {
    return this.operar('readwrite', (t) => t.delete(clave));
  }

  /** Borra los archivos de claves que no están en `claves`. */
  async dejarSolo(claves: Set<string>): Promise<void> {
    const todas = (await this.operar<IDBValidKey[]>('readonly', (t) => t.getAllKeys())) ?? [];
    await Promise.all(todas.filter((k) => !claves.has(String(k))).map((k) => this.borrar(String(k))));
  }

  private abrir(): Promise<IDBDatabase> {
    return new Promise((ok, mal) => {
      const pedido = indexedDB.open(ArchivosHistorial.BASE, 1);
      pedido.onupgradeneeded = () => pedido.result.createObjectStore(ArchivosHistorial.TABLA);
      pedido.onsuccess = () => ok(pedido.result);
      pedido.onerror = () => mal(pedido.error);
    });
  }

  /** Sin IndexedDB (modo privado) o sin lugar: no se guarda y listo; el historial sigue. */
  private async operar<T>(modo: IDBTransactionMode, f: (t: IDBObjectStore) => IDBRequest): Promise<T | undefined> {
    try {
      const db = await this.abrir();
      return await new Promise<T>((ok, mal) => {
        const pedido = f(db.transaction(ArchivosHistorial.TABLA, modo).objectStore(ArchivosHistorial.TABLA));
        pedido.onsuccess = () => ok(pedido.result as T);
        pedido.onerror = () => mal(pedido.error);
      }).finally(() => db.close());
    } catch {
      return undefined;
    }
  }
}
