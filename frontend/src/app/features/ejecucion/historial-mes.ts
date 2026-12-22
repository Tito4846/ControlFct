import { periodoLegible } from '../../core/fechas';
import { EstadoOperacion, ResumenEjecucion, estaActiva } from '../../core/models';

/**
 * El historial visto por mes: de cada cliente y operación, en qué quedó el último
 * control que llegó a terminar. «Al día» sale solo de un control sin pendientes;
 * marcar «Ya los subí» lo deja en «Subido», hasta que se vuelva a controlar.
 */
export type TipoEstado = 'curso' | 'incompleto' | 'pendiente' | 'subido' | 'al_dia';

export interface OperacionDelMes {
  operacion: 'Ventas' | 'Compras';
  tipo: TipoEstado;
  texto: string;
  /** «al 24/11» si el control no llegó al fin del mes. */
  corte: string;
  /** El control del que sale el estado. */
  id: string;
  creada: string;
}

export interface ClienteDelMes {
  cliente: string;
  operaciones: OperacionDelMes[];
  /** Todos sus controles de ese período, el más nuevo primero. */
  controles: { id: string; creada: string; texto: string }[];
}

export interface MesDelHistorial {
  clave: string;
  titulo: string;
  clientes: ClienteDelMes[];
  /** Clientes cargados en la app sin ningún control de ese mes (vacío en los rangos de varios meses). */
  sinControlar: string[];
}

export function estadoDe(o: EstadoOperacion, activa = false): { tipo: TipoEstado; texto: string } {
  if (!o.termino) return activa ? { tipo: 'curso', texto: 'Controlando…' } : { tipo: 'incompleto', texto: 'No se terminó' };
  if (o.graves) return { tipo: 'pendiente', texto: 'Revisar y repetir' };
  if (o.subido) return { tipo: 'subido', texto: o.libro_propio ? 'Cargado, falta re-controlar' : 'Subido, falta re-controlar' };
  if (o.faltan) return { tipo: 'pendiente', texto: o.faltan === 1 ? 'Falta cargar 1' : `Faltan cargar ${o.faltan}` };
  if (o.corregir) return { tipo: 'pendiente', texto: `${o.corregir} por corregir` };
  if (o.consultar) return { tipo: 'pendiente', texto: `${o.consultar} para consultar` };
  return { tipo: 'al_dia', texto: 'Al día' };
}

function partes(dmy: string): [string, string, string] {
  const [d = '', m = '', a = ''] = dmy.split('/');
  return [d, m, a];
}

const iso = (dmy: string) => partes(dmy).reverse().join('-');
const esMes = (clave: string) => /^\d{4}-\d{2}$/.test(clave);

/** «2026-11» si el período cae en un solo mes; si no, el rango tal cual. */
function claveDe(desde: string, hasta: string): string {
  const mes = iso(desde).slice(0, 7);
  return mes === iso(hasta).slice(0, 7) ? mes : `${desde} al ${hasta}`;
}

function ultimoDia(mes: string): number {
  const [a, m] = mes.split('-');
  return new Date(Number(a), Number(m), 0).getDate();
}

function corteDe(desde: string, hasta: string): string {
  const clave = claveDe(desde, hasta);
  if (!esMes(clave)) return '';
  const [dd, dm] = partes(desde);
  const [hd, hm] = partes(hasta);
  if (dd === '01') return Number(hd) === ultimoDia(clave) ? '' : `al ${hd}/${hm}`;
  return `${dd}/${dm} al ${hd}/${hm}`;
}

function tituloDe(clave: string, desde: string, hasta: string): string {
  const [a, m] = clave.split('-');
  const t = esMes(clave) ? periodoLegible(`01/${m}/${a}`, `${ultimoDia(clave)}/${m}/${a}`) : periodoLegible(desde, hasta);
  return t.charAt(0).toUpperCase() + t.slice(1);
}

const PESO: Record<TipoEstado, number> = { curso: 0, pendiente: 1, incompleto: 2, subido: 3, al_dia: 4 };
const pesoDe = (c: ClienteDelMes) => Math.min(...c.operaciones.map((o) => PESO[o.tipo]));
const linea = (o: { operacion: string; corte: string; texto: string }) =>
  `${o.operacion}${o.corte ? ' ' + o.corte : ''}: ${o.texto.toLocaleLowerCase('es')}`;

/** `historial` llega con el control más nuevo primero, como lo da el servidor. */
export function historialPorMes(historial: readonly ResumenEjecucion[], clientes: readonly string[] = []): MesDelHistorial[] {
  const meses = new Map<string, { desde: string; hasta: string; clientes: Map<string, ClienteDelMes> }>();
  for (const h of historial) {
    for (const o of h.operaciones ?? []) {
      const clave = claveDe(o.desde, o.hasta);
      let mes = meses.get(clave);
      if (!mes) meses.set(clave, (mes = { desde: o.desde, hasta: o.hasta, clientes: new Map() }));
      let c = mes.clientes.get(o.cliente);
      if (!c) mes.clientes.set(o.cliente, (c = { cliente: o.cliente, operaciones: [], controles: [] }));

      const nueva: OperacionDelMes = {
        operacion: o.operacion,
        ...estadoDe(o, estaActiva(h.estado)),
        corte: corteDe(o.desde, o.hasta),
        id: h.id,
        creada: h.creada,
      };
      // Gana el más nuevo; uno que no se terminó solo se muestra si no hay otro que sí.
      const i = c.operaciones.findIndex((x) => x.operacion === o.operacion);
      if (i < 0) c.operaciones.push(nueva);
      else if (c.operaciones[i].tipo === 'incompleto' && nueva.tipo !== 'incompleto') c.operaciones[i] = nueva;

      const previo = c.controles.find((x) => x.id === h.id);
      if (previo) previo.texto += ` · ${linea(nueva)}`;
      else c.controles.push({ id: h.id, creada: h.creada, texto: linea(nueva) });
    }
  }

  /** Quién ya se controló en un rango de varios meses que incluye ese mes entero. */
  const cubiertos = (mes: string) =>
    [...meses]
      .filter(([k, m]) => !esMes(k) && iso(m.desde) <= `${mes}-01` && iso(m.hasta) >= `${mes}-${ultimoDia(mes)}`)
      .flatMap(([, m]) => [...m.clientes.keys()]);

  return [...meses]
    .sort(([ka, a], [kb, b]) => iso(b.hasta).slice(0, 7).localeCompare(iso(a.hasta).slice(0, 7)) || Number(esMes(kb)) - Number(esMes(ka)))
    .map(([clave, m]) => {
      const lista = [...m.clientes.values()];
      for (const c of lista) c.operaciones.sort((x, y) => x.operacion.localeCompare(y.operacion));
      lista.sort((x, y) => pesoDe(x) - pesoDe(y) || x.cliente.localeCompare(y.cliente, 'es'));
      const vistos = new Set(esMes(clave) ? [...m.clientes.keys(), ...cubiertos(clave)] : clientes);
      return { clave, titulo: tituloDe(clave, m.desde, m.hasta), clientes: lista, sinControlar: clientes.filter((x) => !vistos.has(x)) };
    });
}

export interface YaControlado {
  cliente: string;
  /** «Compras: faltan cargar 13 · Ventas: al día». */
  texto: string;
  id: string;
}

/** Para Nuevo control: de lo que se está por pedir, qué ya tiene un control terminado de ese mes. */
export function yaControlados(
  historial: readonly ResumenEjecucion[],
  pedido: readonly { cliente: string; desde: string; hasta: string; ventas: boolean; compras: boolean }[],
): YaControlado[] {
  const meses = new Map(historialPorMes(historial).map((m) => [m.clave, m]));
  return pedido.flatMap((p) => {
    const c = meses.get(claveDe(p.desde, p.hasta))?.clientes.find((x) => x.cliente === p.cliente);
    const ops = (c?.operaciones ?? []).filter(
      (o) => (o.operacion === 'Ventas' ? p.ventas : p.compras) && o.tipo !== 'incompleto' && o.tipo !== 'curso',
    );
    if (!ops.length) return [];
    // El link va al control que tiene algo pendiente, si hay; si no, al último.
    const destino = ops.find((o) => o.tipo === 'pendiente') ?? ops.reduce((a, b) => (b.creada > a.creada ? b : a));
    return [{ cliente: p.cliente, texto: ops.map(linea).join(' · '), id: destino.id }];
  });
}
