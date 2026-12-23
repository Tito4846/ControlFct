import Swal from 'sweetalert2';
import { cantidadAr, importeAr } from '../../core/formato';
import { sinXubio } from './sin-xubio';
import { ResumenOperacion, Advertencia, CambioElegido, CampoCambio, CeldaVista, ComprobanteLetraDistinta, FilaConError, FilaFaltanteExcel, IvaAlicuota, mensajeDeError } from '../../core/models';
import { claveCambio, claveFila, destildarPorDefecto, elegirParaAplicar, estaIncluida, incluir, paraAplicar } from './seleccion';
import { aCorregir, cantidadComprobantes, ordenDe } from './tareas';

/**
 * Ventana de hallazgos al terminar un control: qué encontró la auditoría (y qué
 * pasos fallaron), qué hacer y las filas tal como están en el Excel, con el
 * error remarcado. Solo muestra: no modifica nada.
 *
 * - Arriba, una tira compacta con el resultado de cada operación (Ventas / Compras).
 * - Tres bloques por cliente:
 *   - «Subir a Xubio» (azul, siempre abierto, arriba de todo): partidas de ARCA no
 *     encontradas en el Libro IVA, tal como la hoja «Faltantes en Libro IVA» del AUX,
 *     con un checkbox por fila (qué va a Xubio) y «⬆ Subir a Xubio», que lleva lo
 *     tildado a «Faltantes a Xubio».
 *   - «Error» (rojo, abierto): letra, tipo, importe, CUIT o repetido, en una sola
 *     tabla de pares ARCA/Xubio con la columna «Corrección en Xubio». Cada par se
 *     tilda para corregirlo con el dato de ARCA; «Aplicar cambios» lo hace de verdad
 *     (corrige el Libro IVA en el servidor y vuelve a cruzar).
 *   - «A revisar» (ámbar, abierto): partidas del Libro IVA no encontradas en ARCA,
 *     tal como el bloque al pie de la primera hoja del AUX.
 *   Del Libro IVA, lo que el control ya explicó (tiques, extractos, exterior) lleva
 *   una observación; de los dos lados, lo que también está en «Error» lo avisa.
 * - Filtros: Todos | Error | Subir a Xubio | A revisar.
 * - Cada comprobante se tilda como cargado / resuelto (solo Acceso Total; queda en
 *   este navegador). Comprobante y CUIT se copian con un clic.
 * - Lo grave (el control no sirve) va aparte, arriba de los bloques.
 * - Se cuentan comprobantes (pares ARCA/Xubio), nunca filas.
 * - La grilla entra en el ancho de la ventana: sin scroll horizontal.
 * - Los botones de resolución solo responden en la vista Acceso Total (`canEdit`).
 */

import { COLUMNA_QUE_SUMA, Columna, Dato, NOTA_MOTIVO, aNumero, abreviarTipo, claseDe, cuit, esFaltante, esc, importe, normalizar, ordenarHallazgos, pesos, plural, texto } from './hallazgos-formato';
import { ESTILOS } from './ventana-errores.estilos';
import type { NotaFila } from './hallazgos-formato';
import { rectEnPagina, ventanaEnPagina } from '../../core/ui/zoom';

// Lo que usan otras pantallas y los tests sigue saliendo de acá.
export { abreviarTipo, esPrioridad, ordenarHallazgos } from './hallazgos-formato';
export { registroDeHallazgos } from './registro-hallazgos';
export type { BloqueRegistro, CeldaRegistro } from './registro-hallazgos';

/** Una partida de ARCA que hay que cargar en Xubio, lista para mostrar. */
export interface FilaFaltante {
  /** «CUIT|comprobante»: para el checkbox de «Subir a Xubio». */
  clave: string;
  fecha: string;
  tipo: string;
  tipoCompleto: string;
  comprobante: string;
  cuit: string;
  razon: string;
  total: string;
  /** IVA y total con signo (las notas de crédito restan), para sumar. */
  montos: Montos;
  /** Por qué no hace falta cargarla, o que ya figura en «Error» (solo con la hoja del Excel). */
  nota?: string;
}

// --- La hoja «Faltantes en Libro IVA» del Excel ---------------------------------------
//
// Lo que se muestra en «Subir a Xubio» es la hoja tal como está en el AUX (es lo mismo
// que sube el botón), sin etiquetas: cada fila lleva un checkbox para elegir a mano si
// va (una factura y su NC del mismo período, gastos no computables…). Solo se avisa si
// la misma partida figura en «Error» (letra/tipo/CUIT distinto).

/** Las hojas «Faltantes en Libro IVA» de los AUX, por «cliente|operación». */
export type FaltantesDelExcel = ReadonlyMap<string, readonly FilaFaltanteExcel[]>;

/** Lo que no cruzó, de cada lado, tal como está en los AUX. */
export interface HojasExcel {
  /** Partidas de ARCA no encontradas en el Libro IVA (hoja «Faltantes en Libro IVA»). */
  sinLibro: FaltantesDelExcel;
  /** Partidas del Libro IVA no encontradas en ARCA (bloque al pie de la primera hoja). */
  sinArca: FaltantesDelExcel;
}

export function claveExcel(cliente: string, operacion: string): string {
  return `${cliente}|${operacion}`;
}

/** Solo las hojas de ese cliente. */
function excelDelCliente(excel: FaltantesDelExcel | undefined, cliente: string): FaltantesDelExcel {
  return new Map([...(excel ?? new Map<string, readonly FilaFaltanteExcel[]>())].filter(([k]) => k.startsWith(`${cliente}|`)));
}

const claveComprobante = claveFila;

const NOTA_EN_ERROR: Record<string, string> = {
  letra_distinta: 'Ver «Error»: letra distinta',
  tipo_distinto: 'Ver «Error»: tipo distinto',
  importe_distinto: 'Ver «Error»: importe distinto',
  iva_distinto: 'Ver «Error»: IVA distinto',
  cuit_distinto: 'Ver «Error»: CUIT distinto',
  numero_distinto: 'Ver «Error»: número distinto',
};

/**
 * Las observaciones de cada partida (por CUIT y comprobante) según lo que encontró el
 * control. Lado ARCA: solo lo que pasó a «Error» (qué se sube lo decide quien sube).
 * Lado Libro IVA: tiques / extractos, exterior y el lado Xubio de lo que pasó a «Error».
 */
function notasDe(errores: readonly Advertencia[], cliente: string, operacion: string, lado: 'arca' | 'xubio'): Map<string, NonNullable<FilaVista['nota']>> {
  const notas = new Map<string, NonNullable<FilaVista['nota']>>();
  const anotar = (fila: CeldaVista[], nota: NonNullable<FilaVista['nota']>) => {
    const d = normalizar(fila);
    notas.set(claveComprobante(d['CUIT'], d['Comprobante']), nota);
  };
  const faltante = lado === 'arca' ? 'faltante_en_xubio' : 'faltante_en_arca';
  for (const e of errores) {
    if (e.cliente !== cliente || e.operacion !== operacion) continue;
    if (e.tipo === faltante) {
      for (const f of e.comprobantes as FilaConError[]) {
        const nota = f.motivo && NOTA_MOTIVO[f.motivo];
        if (nota) anotar(f.fila, nota);
      }
    } else if (NOTA_EN_ERROR[e.tipo]) {
      const nota = { texto: NOTA_EN_ERROR[e.tipo], tono: 'azul' as const };
      if (e.tipo === 'letra_distinta') {
        for (const c of e.comprobantes as ComprobanteLetraDistinta[]) anotar(lado === 'arca' ? c.fila_arca : c.fila_xubio, nota);
      } else {
        for (const f of e.comprobantes as FilaConError[]) if (f.origen === lado) anotar(f.fila, nota);
      }
    }
  }
  return notas;
}

function datosDeExcel(f: FilaFaltanteExcel): FilaVista['datos'] {
  return { Fecha: f.fecha, Tipo: f.tipo, Comprobante: f.comprobante, CUIT: f.cuit, 'Razón social': f.razon, IVA: f.iva ?? null, Total: f.total };
}

/** El desglose de IVA de una fila completa de ARCA (columnas «IVA 21%», «IVA 10,5%»…). */
function desgloseDeFila(fila: CeldaVista[]): IvaAlicuota[] {
  const detalle: IvaAlicuota[] = [];
  for (const c of fila) {
    const m = COLUMNA_ALICUOTA.exec(c.columna);
    const monto = m ? aNumero(c.valor) : null;
    if (m && monto) detalle.push({ alicuota: `${m[1].replace('.', ',')}%`, monto });
  }
  return detalle;
}

/** «IVA 21%: 5.000,00 · IVA 27%: 2.120,00» (el tooltip de la columna IVA). */
function textoDesglose(detalle: readonly IvaAlicuota[] | undefined): string {
  const partes = (detalle ?? []).filter((d) => d.monto).map((d) => `IVA ${d.alicuota}: ${texto(Math.abs(d.monto))}`);
  return partes.length ? partes.join(' · ') : 'Sin IVA discriminado';
}

/**
 * El IVA de la fila, sin signo: la suma del desglose si lo hay (es lo que muestra el
 * tooltip); si no, el número que vino (el backend ya lo suma), y si no, 0.
 */
function ivaDe(f: FilaVista): number {
  const desglose = (f.ivaDetalle ?? []).reduce((s, d) => s + Math.abs(d.monto || 0), 0);
  if (desglose) return Math.round(desglose * 100) / 100;
  return Math.abs(aNumero(f.datos['IVA']) ?? 0);
}

/** Las notas de crédito restan en los totales de lo tildado. */
function signoDe(tipo: CeldaVista['valor'] | undefined): 1 | -1 {
  return /^NC\b/.test(abreviarTipo(texto(tipo))) ? -1 : 1;
}

type Montos = { iva: number; total: number };

/** IVA y total de la fila con signo: las notas de crédito restan. */
function montosConSigno(f: FilaVista): Montos {
  const s = signoDe(f.datos['Tipo']);
  return { iva: s * ivaDe(f), total: s * Math.abs(aNumero(f.datos['Total']) ?? 0) };
}

/** Un importe con signo para «Subir a Xubio»: en rojo si resta. */
function celdaConSigno(n: number, extra = '', atributos = ''): string {
  return `<td class="num${n < 0 ? ' ve-negativo' : ''}${extra}"${atributos}>${esc(texto(n))}</td>`;
}

/** Las filas de la hoja, listas para la tarjeta de «Qué hay que hacer» (con su observación). */
export function filasDelExcel(filas: readonly FilaFaltanteExcel[], errores: readonly Advertencia[], cliente: string, operacion: string): FilaFaltante[] {
  const notas = notasDe(errores, cliente, operacion, 'arca');
  return filas.map((f) => ({
    clave: claveFila(f.cuit, f.comprobante),
    fecha: f.fecha,
    tipo: abreviarTipo(f.tipo),
    tipoCompleto: f.tipo,
    comprobante: f.comprobante,
    cuit: cuit(f.cuit),
    razon: f.razon,
    total: importe(f.total),
    montos: montosConSigno({ origen: 'ARCA', datos: datosDeExcel(f), ivaDetalle: f.iva_detalle }),
    nota: notas.get(claveComprobante(f.cuit, f.comprobante))?.texto,
  }));
}

/** Un hallazgo «faltante_en_xubio» armado desde la hoja, cuando el control no lo informó (todas fueron a «Error»). */
export function faltanteDesdeExcel(cliente: string, operacion: 'Ventas' | 'Compras', n: number): Advertencia {
  return {
    tipo: 'faltante_en_xubio',
    gravedad: 'corregir',
    cliente,
    operacion,
    titulo: `Partidas de ARCA no encontradas en el Libro IVA ${operacion}`,
    detalle: '',
    acciones: [],
    total: n,
    a_corregir: n,
    comprobantes: [],
    hoja: `Faltantes en Libro IVA ${operacion}`,
  };
}

/** Las partidas de ARCA no encontradas en el Libro IVA del hallazgo (sin la hoja del Excel): todas. */
export function faltantesParaCargar(a: Advertencia): FilaFaltante[] {
  if (a.tipo !== 'faltante_en_xubio') return [];
  return (a.comprobantes as FilaConError[])
    .map((f) => {
      const d = normalizar(f.fila);
      const tipo = texto(d['Tipo']);
      return {
        clave: claveFila(d['CUIT'], d['Comprobante']),
        fecha: texto(d['Fecha']),
        tipo: abreviarTipo(tipo),
        tipoCompleto: tipo,
        comprobante: texto(d['Comprobante']),
        cuit: cuit(d['CUIT']),
        razon: texto(d['Razón social']),
        total: importe(d['Total']),
        montos: montosConSigno({ origen: 'ARCA', datos: d, ivaDetalle: desgloseDeFila(f.mail ?? f.fila) }),
      };
    });
}

// --- La grilla -----------------------------------------------------------------------

interface FilaVista {
  origen: 'ARCA' | 'Xubio';
  /** Ventas / Compras: se muestra solo si la tabla mezcla las dos. */
  op?: string;
  datos: Partial<Record<Dato, CeldaVista['valor']>>;
  /** HTML ya armado para la celda Comprobante (con la letra marcada). */
  comprobante?: string;
  marca?: 'error' | 'ok' | 'aviso';
  /** En qué columna está la diferencia (por defecto, el comprobante). */
  marcaEn?: 'Comprobante' | 'Tipo' | 'CUIT' | 'Total' | 'IVA';
  /** Por qué no hay que hacer nada con esta fila (columna «Observación»). */
  nota?: NotaFila;
  /** Las alícuotas que forman el IVA (tooltip de la columna IVA en «Subir a Xubio»). */
  ivaDetalle?: IvaAlicuota[];
  /** Neto, no gravado, exento, IVA y otros tributos de la fila del Excel (tabla del mail de «A revisar»). */
  importes?: ImportesFila;
}

/** Los importes de una partida del Libro IVA, tal como están en el Excel del control. */
interface ImportesFila {
  neto: number | null;
  noGravado: number | null;
  exento: number | null;
  iva: number | null;
  otros: number | null;
}

/** Un comprobante: su par ARCA/Xubio (o sus copias repetidas) y qué cambiar en Xubio. */
interface Grupo {
  clase?: ClaseError;
  filas: FilaVista[];
  /** HTML de la celda «Corrección en Xubio». */
  correccion?: string;
  /** Para recordar si ya se cargó / resolvió (checkbox de la primera columna). */
  clave?: string;
  /** «Subir a Xubio»: el checkbox de la primera columna elige si la fila va al .zip. */
  subir?: { op: string; fila: string; incluida: boolean };
  /** «Error»: tildado para corregir con el dato de ARCA («Aplicar cambios»). */
  aplicar?: { clave: string; tildado: boolean };
}

/** Qué filas ya se marcaron como cargadas / resueltas, y si se pueden tildar (Acceso Total). */
interface Marcado {
  canEdit: boolean;
  hechas: ReadonlySet<string>;
  /** Para la selección de qué se sube y qué se corrige. */
  ejecucionId?: string;
  cliente: string;
  /** Hay «Aplicar cambios» (control terminado, desde Ejecuciones). */
  conAplicar: boolean;
}

const PREFIJO_HECHAS = 'cf-hallazgos-hechos:';

/** Las filas tildadas quedan en este navegador, por control (sin control, duran lo que la ventana). */
function leerHechas(ejecucionId?: string): Set<string> {
  if (!ejecucionId) return new Set();
  try {
    return new Set(JSON.parse(localStorage.getItem(PREFIJO_HECHAS + ejecucionId) ?? '[]') as string[]);
  } catch {
    return new Set();
  }
}

/** De cuántos controles se recuerdan los tildes (los más viejos se borran). */
const MAX_CONTROLES_HECHAS = 30;
const ORDEN_HECHAS = 'cf-hallazgos-hechos-orden';

function guardarHechas(ejecucionId: string | undefined, hechas: ReadonlySet<string>): void {
  if (!ejecucionId) return;
  try {
    localStorage.setItem(PREFIJO_HECHAS + ejecucionId, JSON.stringify([...hechas]));
    recordarOrdenHechas(ejecucionId);
  } catch {
    // Sin localStorage los tildes duran hasta cerrar la ventana.
  }
}

/** Anota el control como el último usado y borra los tildes de los más viejos. */
function recordarOrdenHechas(ejecucionId: string): void {
  let orden: string[] = [];
  try {
    const crudo = JSON.parse(localStorage.getItem(ORDEN_HECHAS) ?? '[]');
    if (Array.isArray(crudo)) orden = crudo.filter((x): x is string => typeof x === 'string');
  } catch {
    /* orden ilegible: se arma de nuevo */
  }
  // Los guardados antes de llevar el orden cuentan como los más viejos.
  const conocidos = new Set(orden);
  const sueltos: string[] = [];
  for (let i = 0; i < localStorage.length; i++) {
    const clave = localStorage.key(i);
    if (clave?.startsWith(PREFIJO_HECHAS)) {
      const id = clave.slice(PREFIJO_HECHAS.length);
      if (!conocidos.has(id) && id !== ejecucionId) sueltos.push(id);
    }
  }
  orden = [...sueltos, ...orden.filter((id) => id !== ejecucionId), ejecucionId];
  while (orden.length > MAX_CONTROLES_HECHAS) {
    localStorage.removeItem(PREFIJO_HECHAS + orden.shift());
  }
  localStorage.setItem(ORDEN_HECHAS, JSON.stringify(orden));
}

/** Clave estable de un comprobante dentro de un control (para el tilde de «hecho»). */
function claveDe(e: Advertencia, bloque: string, datos: FilaVista['datos']): string {
  return [e.cliente, e.operacion ?? '', bloque, cuit(datos['CUIT']), texto(datos['Comprobante']), abreviarTipo(texto(datos['Tipo']))].join('|');
}


/** Por qué una liquidación bancaria no se sube (el aviso del bloque y al tildarla). */
const POR_QUE_LIQUIDACION = 'ya está cargada en Xubio dentro del extracto del banco; si la subís, queda repetida';

const POR_QUE_SIN_EXTRACTO = 'lo que falta en Xubio es el extracto del banco; si subís la liquidación y después cargás el extracto, queda repetida';

function esLiquidacion(g: Grupo): boolean {
  return g.filas[0]?.nota?.texto === NOTA_MOTIVO.liquidacion?.texto;
}

/** De un banco que todavía no tiene su extracto cargado en Xubio. */
function esSinExtracto(g: Grupo): boolean {
  return g.filas[0]?.nota?.texto === NOTA_MOTIVO.liquidacion_sin_extracto?.texto;
}

/**
 * Las liquidaciones bancarias de ARCA van en Xubio dentro del extracto (esté cargado
 * o falte): arrancan destildadas para no subirlas dos veces (una sola vez; después
 * manda el tilde).
 */
export function destildarLiquidaciones(errores: readonly Advertencia[], ejecucionId: string | undefined): void {
  for (const e of errores) {
    if (e.tipo !== 'faltante_en_xubio' || !e.operacion) continue;
    const claves = (e.comprobantes as FilaConError[])
      .filter((f) => (f.motivo === 'liquidacion' || f.motivo === 'liquidacion_sin_extracto') && 'fila' in f)
      .map((f) => {
        const d = normalizar(f.fila);
        return claveFila(d['CUIT'], d['Comprobante']);
      });
    if (claves.length) destildarPorDefecto(ejecucionId, e.cliente, e.operacion, claves);
  }
}

/**
 * Grilla de ancho fijo (sin scroll horizontal). Cada grupo es un `<tbody>`: los
 * pares ARCA/Xubio quedan juntos y separados del siguiente por un borde. Las
 * columnas Origen, Op. y Observación solo aparecen si hacen falta.
 */
function grilla(grupos: Grupo[], marcado?: Marcado): string {
  const filas = grupos.flatMap((g) => g.filas);
  if (!filas.length) return '';
  const conOrigen = new Set(filas.map((f) => f.origen)).size > 1;
  const conOp = new Set(filas.map((f) => f.op).filter(Boolean)).size > 1;
  const conNota = filas.some((f) => f.nota);
  const conCorr = grupos.some((g) => g.correccion);
  const conSubir = !!marcado && grupos.some((g) => g.subir);
  const conAplicar = !!marcado && marcado.conAplicar && grupos.some((g) => g.aplicar);
  const conHecho = !!marcado && !conSubir && !conAplicar && grupos.some((g) => g.clave);
  const conTilde = conHecho || conSubir || conAplicar;
  // «Subir a Xubio»: el IVA antes del total (NC en negativo) y los totales de lo tildado al pie.
  const conMontos = conSubir;
  // «IVA distinto»: el IVA de ARCA y el de Xubio, uno arriba del otro.
  const conIva = conMontos || grupos.some((g) => g.clase === 'iva');
  const bloqueo = marcado && !marcado.canEdit ? ` disabled title="${BLOQUEADO}"` : '';
  const todas = grupos.every((g) => !g.subir || g.subir.incluida);
  const todosAplicar = grupos.some((g) => g.aplicar) && grupos.every((g) => !g.aplicar || g.aplicar.tildado);
  const cols = [
    conTilde && '<col class="c-hecho">',
    conOrigen && '<col class="c-origen">',
    conOp && '<col class="c-op">',
    '<col class="c-fecha">',
    '<col class="c-tipo">',
    '<col class="c-comp">',
    '<col class="c-cuit">',
    '<col>',
    conNota && '<col class="c-nota">',
    conIva && '<col class="c-total">',
    '<col class="c-total">',
    // El importe (con la diferencia) necesita más lugar que letra o tipo.
    conCorr && `<col class="c-corr${grupos.some((g) => g.clase === 'importe' || g.clase === 'iva') ? ' c-corr-ancha' : ''}">`,
  ]
    .filter(Boolean)
    .join('');
  const cab = [
    conHecho && `<th class="h-hecho" title="${marcado!.canEdit ? 'Marcá lo que ya cargaste o resolviste' : 'Marcado por quien tiene Acceso Total'}">✓</th>`,
    conSubir &&
      `<th class="h-hecho"><input type="checkbox" data-incluir-todas aria-label="Subir todas" title="Tildadas: van a Xubio"${todas ? ' checked' : ''}${bloqueo}></th>`,
    conAplicar &&
      `<th class="h-hecho"><input type="checkbox" data-aplicar-todos aria-label="Tildar todos para aplicar" title="Tildados: se corrigen con el dato de ARCA al tocar «Aplicar cambios»"${todosAplicar ? ' checked' : ''}${bloqueo}></th>`,
    conOrigen && '<th>Origen</th>',
    conOp && '<th>Op.</th>',
    '<th>Fecha</th>',
    '<th>Tipo</th>',
    '<th>Comprobante</th>',
    '<th class="h-cuit">CUIT</th>',
    '<th>Razón social</th>',
    conNota && '<th>Observación</th>',
    conIva && '<th class="num">IVA</th>',
    '<th class="num">Total</th>',
    conCorr && '<th class="h-corr">Corrección en Xubio</th>',
  ]
    .filter(Boolean)
    .join('');
  const fila = (f: FilaVista, inicio: string, corr: string) => {
    const marcaEn = f.marcaEn ?? 'Comprobante';
    const marca = (col: Columna | 'IVA') => (f.marca && col === marcaEn ? ` marca ${f.marca}` : '');
    const tipo = texto(f.datos['Tipo']);
    const razon = texto(f.datos['Razón social']);
    const nro = texto(f.datos['Comprobante']);
    const comp = f.comprobante ?? esc(nro);
    const cuitTexto = cuit(f.datos['CUIT']);
    // Comprobante y CUIT se copian con un clic (para buscarlos en Xubio).
    const copiar = (valor: string) => (valor ? ` copiable" data-copiar="${esc(valor)}" title="Copiar ${esc(valor)}` : '');
    return `<tr>
      ${inicio}
      ${conOrigen ? `<td class="origen origen-${f.origen.toLowerCase()}">${f.origen}</td>` : ''}
      ${conOp ? `<td class="op">${esc(f.op ?? '')}</td>` : ''}
      <td>${esc(texto(f.datos['Fecha']))}</td>
      <td class="tipo${marca('Tipo')}" title="${esc(tipo)}">${esc(abreviarTipo(tipo))}</td>
      <td class="comp${marca('Comprobante')}${copiar(nro)}">${comp}</td>
      <td class="cuit${marca('CUIT')}${copiar(cuitTexto)}">${esc(cuitTexto)}</td>
      <td class="razon" title="${esc(razon)}">${esc(razon)}</td>
      ${conNota ? `<td>${f.nota ? `<span class="ve-nota ve-nota-${f.nota.tono}">${esc(f.nota.texto)}</span>` : ''}</td>` : ''}
      ${conMontos ? celdaIva(f) : conIva ? `<td class="num${marca('IVA')}">${esc(importe(f.datos['IVA'])) || '-'}</td>` : ''}
      ${conMontos ? celdaConSigno(montosConSigno(f).total, marca('Total')) : `<td class="num${marca('Total')}">${esc(importe(f.datos['Total']))}</td>`}
      ${corr}
    </tr>`;
  };
  const cuerpo = grupos
    .map((g) => {
      const hecha = conHecho && !!g.clave && marcado!.hechas.has(g.clave);
      const fuera = conSubir && !!g.subir && !g.subir.incluida;
      const elegido = conAplicar && !!g.aplicar?.tildado;
      const clases = [conCorr && 've-par', hecha && 've-hecha', fuera && 've-excluida', elegido && 've-elegido'].filter(Boolean).join(' ');
      const op = g.filas[0]?.op;
      const atributos = `${clases ? ` class="${clases}"` : ''}${g.clase ? ` data-clase="${g.clase}"` : ''}${op ? ` data-op="${esc(op)}"` : ''}`;
      const tilde = () => {
        if (conAplicar) {
          if (!g.aplicar) return `<td class="hecho" rowspan="${g.filas.length}"></td>`;
          return `<td class="hecho" rowspan="${g.filas.length}"><input type="checkbox" data-aplicar="${esc(g.aplicar.clave)}" aria-label="Corregir con el dato de ARCA" title="Corregir con el dato de ARCA"${g.aplicar.tildado ? ' checked' : ''}${bloqueo}></td>`;
        }
        if (conSubir) {
          if (!g.subir) return `<td class="hecho" rowspan="${g.filas.length}"></td>`;
          const { op, fila, incluida } = g.subir;
          const m = montosConSigno(g.filas[0]);
          const montos = ` data-iva="${m.iva}" data-total="${m.total}"`;
          return `<td class="hecho" rowspan="${g.filas.length}"><input type="checkbox" data-incluir data-op="${esc(op)}" data-fila="${esc(fila)}"${montos}${esLiquidacion(g) ? ' data-liquidacion' : esSinExtracto(g) ? ' data-sin-extracto' : ''} aria-label="Subir a Xubio"${incluida ? ' checked' : ''}${bloqueo}></td>`;
        }
        if (!g.clave) return `<td class="hecho" rowspan="${g.filas.length}"></td>`;
        return `<td class="hecho" rowspan="${g.filas.length}"><input type="checkbox" data-hecho="${esc(g.clave)}" aria-label="Cargado / resuelto"${hecha ? ' checked' : ''}${bloqueo}></td>`;
      };
      const filasHtml = g.filas
        .map((f, i) =>
          fila(
            f,
            conTilde && i === 0 ? tilde() : '',
            conCorr && i === 0 ? `<td class="corr" rowspan="${g.filas.length}">${g.correccion ?? ''}</td>` : '',
          ),
        )
        .join('');
      return `<tbody${atributos}>${filasHtml}</tbody>`;
    })
    .join('');
  let pie = '';
  if (conMontos) {
    // Antes de IVA: tilde, origen, op., fecha, tipo, comprobante, CUIT, razón social y observación.
    const antes = 1 + Number(conOrigen) + Number(conOp) + 5 + Number(conNota);
    const ops = conOp ? [...new Set(filas.map((f) => f.op ?? ''))] : [''];
    pie = `<tfoot>${ops
      .map((op) => {
        const sumas = sumarTildadas(grupos.filter((g) => g.subir?.incluida && (!op || g.subir.op === op)).map((g) => montosConSigno(g.filas[0])));
        const etiqueta = op ? `Total tildadas ${esc(op)}` : 'Total tildadas';
        return `<tr class="ve-totales" data-totales="${esc(op)}">
          <td colspan="${antes}" class="ve-totales-etiqueta">${etiqueta} <span class="ve-totales-nota">(las NC restan)</span></td>
          ${celdaConSigno(sumas.iva, '', ' data-suma="iva"')}
          ${celdaConSigno(sumas.total, '', ' data-suma="total"')}
          ${conCorr ? '<td></td>' : ''}
        </tr>`;
      })
      .join('')}</tfoot>`;
  }
  return `<div class="ve-grilla"><table${conCorr ? ' class="con-corr"' : ''}><colgroup>${cols}</colgroup><thead><tr>${cab}</tr></thead>${cuerpo}${pie}</table></div>`;
}

/** La celda IVA: el importe (con signo), y al pasar el mouse cada alícuota (tooltip propio, sin `title`). */
function celdaIva(f: FilaVista): string {
  return celdaConSigno(montosConSigno(f).iva, ' ve-con-desglose', ` data-desglose="${esc(textoDesglose(f.ivaDetalle))}"`);
}

/**
 * El tooltip de la columna IVA: uno solo, en el body (la grilla recorta lo que se sale),
 * que aparece al instante sobre la celda. Devuelve cómo sacarlo al cerrar la ventana.
 */
function instalarTooltipIva(popup: HTMLElement): () => void {
  const tip = document.createElement('div');
  tip.className = 've-tip';
  tip.setAttribute('role', 'tooltip');
  tip.hidden = true;
  document.body.appendChild(tip);
  const mostrar = (celda: HTMLElement) => {
    tip.textContent = celda.dataset['desglose'] ?? '';
    tip.hidden = false;
    const r = rectEnPagina(celda);
    const ancho = tip.offsetWidth;
    const alto = tip.offsetHeight;
    const izquierda = Math.max(8, Math.min(r.right - ancho, ventanaEnPagina().ancho - ancho - 8));
    const arriba = r.top - alto - 6 >= 8 ? r.top - alto - 6 : r.bottom + 6;
    tip.style.left = `${izquierda}px`;
    tip.style.top = `${arriba}px`;
  };
  popup.addEventListener('mouseover', (ev) => {
    const celda = (ev.target as HTMLElement).closest<HTMLElement>('[data-desglose]');
    if (celda) mostrar(celda);
  });
  popup.addEventListener('mouseout', (ev) => {
    const celda = (ev.target as HTMLElement).closest<HTMLElement>('[data-desglose]');
    if (celda && !celda.contains(ev.relatedTarget as Node | null)) tip.hidden = true;
  });
  popup.addEventListener('scroll', () => (tip.hidden = true), true);
  return () => tip.remove();
}

function sumarTildadas(montos: readonly Montos[]): Montos {
  const r = (n: number) => Math.round(n * 100) / 100;
  const s = montos.reduce((a, m) => ({ iva: a.iva + m.iva, total: a.total + m.total }), { iva: 0, total: 0 });
  return { iva: r(s.iva), total: r(s.total) };
}

/** Vuelve a sumar el pie de «Subir a Xubio» con lo que está tildado ahora. */
function actualizarTotales(tabla: HTMLTableElement): void {
  const cajas = [...tabla.querySelectorAll<HTMLInputElement>('input[data-incluir]')].filter((c) => c.checked);
  for (const fila of tabla.querySelectorAll<HTMLElement>('tr[data-totales]')) {
    const op = fila.dataset['totales'] ?? '';
    const sumas = sumarTildadas(
      cajas
        .filter((c) => !op || c.dataset['op'] === op)
        .map((c) => ({ iva: Number(c.dataset['iva']) || 0, total: Number(c.dataset['total']) || 0 })),
    );
    for (const celda of fila.querySelectorAll<HTMLElement>('[data-suma]')) {
      const n = sumas[celda.dataset['suma'] as keyof typeof sumas];
      celda.textContent = texto(n);
      celda.classList.toggle('ve-negativo', n < 0);
    }
  }
}

function conLetra(comprobante: string, clase: 'error' | 'ok'): string {
  const [letra, ...resto] = comprobante.split('-');
  return `<span class="letra letra-${clase}">${esc(letra)}</span>-${esc(resto.join('-'))}`;
}

/** Las filas tal como vienen (para lo grave y lo que no entra en los tres bloques). */
function filasDe(e: Advertencia): FilaVista[] {
  const clase = claseDe(e);
  return (e.comprobantes as FilaConError[]).map((f) => ({
    origen: f.origen === 'arca' ? 'ARCA' : 'Xubio',
    datos: normalizar(f.fila),
    marca: clase === 'info' || (f.motivo && NOTA_MOTIVO[f.motivo]) ? undefined : clase === 'aviso' ? 'aviso' : 'error',
    nota: f.motivo ? NOTA_MOTIVO[f.motivo] : undefined,
  }));
}

// --- Bloque «Error»: los mal cargados en Xubio, de a pares ----------------------------

type ClaseError = 'letra' | 'tipo' | 'importe' | 'iva' | 'cuit' | 'numero' | 'duplicado';

const CLASE_ERROR: Partial<Record<Advertencia['tipo'], ClaseError>> = {
  letra_distinta: 'letra',
  tipo_distinto: 'tipo',
  importe_distinto: 'importe',
  iva_distinto: 'iva',
  cuit_distinto: 'cuit',
  numero_distinto: 'numero',
  duplicado: 'duplicado',
};
const ORDEN_ERROR: readonly ClaseError[] = ['letra', 'tipo', 'importe', 'iva', 'cuit', 'numero', 'duplicado'];
const NOMBRE_ERROR: Record<ClaseError, string> = { letra: 'Letra', tipo: 'Tipo', importe: 'Importe', iva: 'IVA', cuit: 'CUIT', numero: 'Número', duplicado: 'Repetido' };

/** «Letra: A → C», con el valor de Xubio en rojo y el de ARCA en verde. `antes` y `despues` ya escapados. */
function cambio(etiqueta: string, antes: string, despues: string, extra = ''): string {
  return `<span class="ve-corr-et">${etiqueta}:</span> <span class="ve-valor ve-valor-error">${antes}</span> <span class="ve-flecha">→</span> <span class="ve-valor ve-valor-ok">${despues}</span>${extra}`;
}

/** Las filas de un error de a pares, juntadas en (ARCA, Xubio) en el orden en que vienen. */
function paresDe(e: Advertencia): { arca: FilaVista['datos']; xubio: FilaVista['datos'] }[] {
  const filas = e.comprobantes as FilaConError[];
  const arca = filas.filter((f) => f.origen === 'arca');
  const xubio = filas.filter((f) => f.origen === 'xubio');
  return arca.slice(0, xubio.length).map((a, i) => ({ arca: normalizar(a.fila), xubio: normalizar(xubio[i].fila) }));
}

function gruposError(e: Advertencia): Grupo[] {
  const clase = CLASE_ERROR[e.tipo];
  if (!clase) return [];
  const op = e.operacion ?? undefined;
  if (clase === 'letra') {
    return (e.comprobantes as ComprobanteLetraDistinta[]).map((c) => ({
      clase,
      filas: [
        { origen: 'ARCA', op, datos: normalizar(c.fila_arca), comprobante: conLetra(c.comprobante_arca, 'ok'), marca: 'ok' },
        { origen: 'Xubio', op, datos: normalizar(c.fila_xubio), comprobante: conLetra(c.comprobante_xubio, 'error'), marca: 'error' },
      ],
      correccion: cambio('Letra', esc(c.letra_xubio), esc(c.letra_arca)),
      clave: claveDe(e, 'error', normalizar(c.fila_xubio)),
    }));
  }
  if (clase === 'duplicado') {
    // Las copias del mismo comprobante (mismo CUIT, número y tipo) van juntas.
    const porClave = new Map<string, FilaVista[]>();
    for (const f of e.comprobantes as FilaConError[]) {
      const datos = normalizar(f.fila);
      const clave = [cuit(datos['CUIT']), texto(datos['Comprobante']), abreviarTipo(texto(datos['Tipo']))].join('|');
      porClave.set(clave, [...(porClave.get(clave) ?? []), { origen: 'Xubio', op, datos, marca: 'error' }]);
    }
    return [...porClave.values()].map((filas) => {
      const sobran = Math.max(1, filas.length - 1);
      return {
        clase,
        filas,
        correccion: `<span class="ve-corr-et">Repetido:</span> borrar ${sobran === 1 ? 'la copia' : `${sobran} copias`}`,
        clave: claveDe(e, 'error', filas[0].datos),
      };
    });
  }
  const marcaEn: FilaVista['marcaEn'] = clase === 'tipo' ? 'Tipo' : clase === 'cuit' ? 'CUIT' : clase === 'numero' ? 'Comprobante' : clase === 'iva' ? 'IVA' : 'Total';
  return paresDe(e).map(({ arca, xubio }) => {
    let correccion: string;
    if (clase === 'tipo') {
      correccion = cambio('Tipo', esc(abreviarTipo(texto(xubio['Tipo']))), esc(abreviarTipo(texto(arca['Tipo']))));
    } else if (clase === 'cuit') {
      correccion = cambio('CUIT', esc(cuit(xubio['CUIT'])), esc(cuit(arca['CUIT'])));
    } else if (clase === 'numero') {
      correccion = cambio('Número', esc(texto(xubio['Comprobante'])), esc(texto(arca['Comprobante'])));
    } else if (clase === 'iva') {
      const nx = Math.abs(aNumero(xubio['IVA']) ?? 0);
      const na = Math.abs(aNumero(arca['IVA']) ?? 0);
      correccion = cambio('IVA', esc(pesos(nx)), esc(pesos(na)), ` <span class="ve-diferencia">(${esc(pesos(na - nx))})</span>`);
    } else {
      const nx = aNumero(xubio['Total']);
      // En otra moneda se compara (y se corrige) con el total en pesos.
      const na = aNumero(arca['TotalPesos']) ?? aNumero(arca['Total']);
      const dif = nx !== null && na !== null ? ` <span class="ve-diferencia">(${esc(pesos(Math.abs(na) - Math.abs(nx)))})</span>` : '';
      correccion = cambio(
        'Importe',
        esc(nx === null ? importe(xubio['Total']) : pesos(nx)),
        esc(na === null ? importe(arca['Total']) : pesos(na)),
        dif,
      );
    }
    return {
      clase,
      filas: [
        { origen: 'ARCA', op, datos: arca, marca: 'ok', marcaEn },
        { origen: 'Xubio', op, datos: xubio, marca: 'error', marcaEn },
      ],
      correccion,
      clave: claveDe(e, 'error', xubio),
    };
  });
}

/** El HTML de la corrección como texto («Importe: $1.000,00 → $1.210,00 ($210,00)»). */
function textoPlano(html: string): string {
  return html
    .replace(/<[^>]+>/g, '')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&amp;/g, '&')
    .replace(/\s+/g, ' ')
    .trim();
}

/** Un par de «Error» que se puede corregir con el dato de ARCA («Aplicar cambios»). */
export interface CambioPar {
  /** Para la selección (`claveCambio`). */
  clave: string;
  /** Lo que se manda al backend. */
  datos: CambioElegido;
  /** «Importe: $117.149,10 → $116.450,40 (-$698,70)». */
  texto: string;
  comprobanteArca: string;
  razon: string;
}

const NRO_COMPROBANTE = /([A-Za-z])[-\s]*(\d+)[-\s]*(\d+)/;

/** El cambio de un par (letra, tipo, importe o CUIT); null si no se puede armar. */
function cambioDe(e: Advertencia, g: Grupo): CambioPar | null {
  // El número distinto es una sospecha: se confirma con la factura, no se aplica solo.
  // El IVA tampoco: hay que ver qué alícuota y qué neto corresponden.
  if (!g.clase || g.clase === 'duplicado' || g.clase === 'numero' || g.clase === 'iva' || g.filas.length < 2 || !e.operacion) return null;
  const campo: CampoCambio = g.clase;
  const arca = g.filas[0].datos;
  const xubio = g.filas[1].datos;
  const compXubio = texto(xubio['Comprobante']);
  const m = NRO_COMPROBANTE.exec(compXubio);
  if (!m) return null;
  const compArca = texto(arca['Comprobante']);
  const valorArca =
    campo === 'letra' ? compArca.trim().charAt(0).toUpperCase()
    : campo === 'tipo' ? texto(arca['Tipo'])
    : campo === 'importe' ? (aNumero(arca['TotalPesos']) ?? aNumero(arca['Total']) ?? texto(arca['Total']))
    : texto(arca['CUIT']).replace(/\D/g, '');
  if (valorArca === '') return null;
  return {
    clave: claveCambio(e.cliente, e.operacion, campo, claveFila(arca['CUIT'], compArca)),
    datos: {
      cliente: e.cliente,
      operacion: e.operacion === 'Ventas' ? 'Ventas' : 'Compras',
      campo,
      cuit: texto(xubio['CUIT']).replace(/\D/g, ''),
      pv: Number(m[2]),
      numero: Number(m[3]),
      comprobante: compXubio,
      valorArca,
    },
    texto: textoPlano(g.correccion ?? ''),
    comprobanteArca: compArca,
    razon: texto(arca['Razón social']),
  };
}

/** Los pares de un error, cada uno con su tilde de «Aplicar cambios». */
function gruposConCambio(e: Advertencia, ejecucionId: string | undefined): Grupo[] {
  return gruposError(e).map((g) => {
    const c = cambioDe(e, g);
    return c ? { ...g, aplicar: { clave: c.clave, tildado: paraAplicar(ejecucionId, c.clave) } } : g;
  });
}

/** Lo que se puede corregir con «Aplicar cambios» (letra, tipo, importe y CUIT distintos). */
export function cambiosDisponibles(errores: readonly Advertencia[]): CambioPar[] {
  return errores
    .filter((e) => CLASE_ERROR[e.tipo])
    .flatMap((e) => gruposError(e).map((g) => cambioDe(e, g)))
    .filter((c): c is CambioPar => !!c);
}

/** Cuántos comprobantes (no filas) tiene un error de carga. */
function comprobantesConError(e: Advertencia): number {
  return e.tipo === 'duplicado' ? gruposError(e).length : cantidadComprobantes(e);
}

// --- Conteo de los bloques -----------------------------------------------------------

export interface ConteoBloques {
  /** Comprobantes mal cargados en Xubio (pares). */
  error: number;
  /** Partidas de ARCA no encontradas en el Libro IVA (todas, como el Excel). */
  soloArca: number;
  /** Partidas del Libro IVA no encontradas en ARCA (todas, como el Excel). */
  soloXubio: number;
  /** De esas, las que el control ya explicó (tiques, extractos, exterior o ya en «Error»). */
  explicadas: number;
}

/**
 * Cuenta comprobantes, no filas. Con las hojas del Excel (ya filtradas a lo que muestra
 * la ventana), «Subir a Xubio» y «A revisar» cuentan las filas de la hoja; sin ellas,
 * todos los comprobantes del hallazgo.
 */
export function contarBloques(errores: readonly Advertencia[], sinLibro?: FaltantesDelExcel, sinArca?: FaltantesDelExcel): ConteoBloques {
  const n: ConteoBloques = { error: 0, soloArca: 0, soloXubio: 0, explicadas: 0 };
  const deHojas = (hojas: FaltantesDelExcel | undefined, lado: 'arca' | 'xubio') => {
    for (const [clave, filas] of hojas ?? []) {
      const corte = clave.lastIndexOf('|');
      const notas = notasDe(errores, clave.slice(0, corte), clave.slice(corte + 1), lado);
      if (lado === 'arca') n.soloArca += filas.length;
      else n.soloXubio += filas.length;
      n.explicadas += filas.filter((f) => notas.has(claveComprobante(f.cuit, f.comprobante))).length;
    }
  };
  deHojas(sinLibro, 'arca');
  deHojas(sinArca, 'xubio');
  for (const e of errores) {
    if (CLASE_ERROR[e.tipo]) {
      n.error += comprobantesConError(e);
      continue;
    }
    if (!esFaltante(e)) continue;
    const hojas = e.tipo === 'faltante_en_xubio' ? sinLibro : sinArca;
    if (hojas?.has(claveExcel(e.cliente, e.operacion ?? ''))) continue; // contada desde la hoja
    if (e.tipo === 'faltante_en_xubio') n.soloArca += e.total;
    else n.soloXubio += e.total;
    // Lado ARCA: nada se da por explicado (qué se sube lo elige quien sube).
    if (e.tipo === 'faltante_en_arca') n.explicadas += Math.max(0, e.total - aCorregir(e));
  }
  return n;
}

// --- Acciones ------------------------------------------------------------------------

const BLOQUEADO = 'Tu perfil solo permite ver y descargar';

/** Lo que la ventana necesita para armar el mail de «Consultar al cliente». */
export interface ContextoVentana {
  /** Mail de cada cliente (por nombre), cargado en Clientes. */
  emails: Record<string, string>;
  /** «01/11/2026 al 17/11/2026». */
  periodo: string;
  /** Cuenta de Gmail con la que se redacta (`authuser`): el usuario de Xubio del control. */
  cuenta?: string;
  /** Con el backend en esta PC: le pide que apriete Ctrl+V en Gmail cuando se abra. */
  pegarEnGmail?: () => Promise<void>;
  /** Con Gmail conectado: deja el mail en «Borradores» (con el Excel, si va) y devuelve la cuenta. */
  guardarBorrador?: (m: MailArmado, adjunto?: { cliente: string; operacion: string | null }) => Promise<{ cuenta: string; aviso: string }>;
  /** La cuenta donde quedan los borradores (vacía si no está conectada). */
  cuentaBorradores?: string;
  /** Con el backend en esta PC y Gmail sin conectar: abre la ventana para conectarlo y después guarda ese mail en «Borradores». */
  conectarYGuardar?: (m: MailArmado, adjunto?: { cliente: string; operacion: string | null }) => void;
  /** Abre la ventana para conectar Gmail (solo con el backend en esta PC). */
  configurarGmail?: () => void;
  /** El momento con el que se arman los saludos: la hora para el de arriba, el día para el final (por defecto, ahora). */
  hoy?: Date;
  /**
   * «Pedir que las carguen»: descarga el Excel de las partidas de ARCA no encontradas
   * (formato «Mis Comprobantes») para adjuntarlo; con operación, solo esa.
   */
  descargarExcelFaltantes?: (cliente: string, operacion: string | null) => Promise<void>;
  /** «Descargar hallazgos»: baja los avisos en un Excel (del cliente elegido, o de todos). */
  descargarHallazgos?: (cliente: string | null) => Promise<void>;
  /** Clientes que no usan Xubio (MATERIALES): los textos hablan de su Libro IVA. */
  libroPropio?: (cliente: string) => boolean;
}

/**
 * Las facturas de ARCA que no estaban en Xubio, dos avisos al cliente:
 * - `cargadas`: el estudio ya las subió; faltan percepciones, centro de costo y pago.
 * - `a_cargar`: el cliente las carga él mismo; se le dice cuáles.
 */
export type AvisoCarga = 'cargadas' | 'a_cargar';

/** El saludo de arriba según la hora: días hasta las 12:59, tardes hasta las 19:59, noches desde las 20 (y de madrugada). */
export function saludoInicial(ahora: Date = new Date()): string {
  const hora = ahora.getHours();
  const momento = hora >= 5 && hora < 13 ? 'buenos días' : hora >= 13 && hora < 20 ? 'buenas tardes' : 'buenas noches';
  return `Estimados ${momento}, ¿cómo están?`;
}

/** El saludo final según el día: lunes, comienzo de semana; viernes a domingo, fin de semana. */
export function saludoFinal(hoy: Date = new Date()): string {
  const dia = hoy.getDay(); // 0 domingo … 6 sábado
  if (dia === 1) return 'Saludos cordiales y buen comienzo de semana!!';
  if (dia === 5 || dia === 6 || dia === 0) return 'Saludos cordiales y buen fin de semana!!';
  return 'Saludos cordiales y buena semana!!';
}

/** El de la ventana abierta (se fija al abrirla). */
let contexto: ContextoVentana = { emails: {}, periodo: '' };

/**
 * «Consultar al cliente»: arma el mail con la estructura del estudio (saludo,
 * pedido, tabla de comprobantes con bordes y cierre) y abre el compose de Gmail
 * con la cuenta de la empresa (`authuser`), el destinatario y el asunto.
 *
 * El cuerpo NO va en la URL: Gmail solo acepta texto plano ahí y la tabla
 * llegaba como «a | b | c». El mail con la tabla (HTML) se copia al
 * portapapeles y se pega con Ctrl+V; Gmail abierto vacío pone la firma debajo.
 * Solo si no se puede copiar, el texto plano va en la URL (si entra).
 *
 * Se usa el compose de Gmail y no `mailto:` porque Windows resuelve `mailto:`
 * con la aplicación de correo predeterminada del sistema (en esta PC, Outlook),
 * y Gmail en el navegador nunca llegaba a abrirse.
 */
const COMPOSE_GMAIL = 'https://mail.google.com/mail/?view=cm&fs=1';

/** Hasta cuántos caracteres de cuerpo van en la URL del compose (respaldo sin portapapeles). */
export const MAX_CUERPO_URL = 1800;

/** El mail listo: link al compose de Gmail, el cuerpo con la tabla (HTML) y en texto. */
export interface MailArmado {
  /** Compose de Gmail: cuenta, destinatario y asunto (sin cuerpo). */
  url: string;
  /** Destinatarios («a@b.com,c@d.com»); vacío si el cliente no tiene mail. */
  para: string;
  /** Respaldo si no se pudo copiar: el mismo compose con el texto plano, o null si es largo. */
  urlConTexto: string | null;
  html: string;
  texto: string;
  /** Las partes, para juntar varios mails en uno («Subir todos a Gmail»). */
  partes?: PartesMail;
}

/** Un mail por partes: el saludo y el cierre van una vez; la sección (pedido + tabla), por aviso. */
interface PartesMail {
  saludo: string;
  cierre: string[];
  seccionHtml: string;
  seccionTexto: string[];
  cliente: string;
  libroPropio: boolean;
}

const MAIL_VALIDO = /^[^@\s,]+@[^@\s,]+\.[^@\s,]+$/;

/** URL del compose de Gmail; `URLSearchParams` codifica saltos de línea y acentos. */
export function urlComposeGmail(p: { cuenta?: string; para?: string; asunto: string; cuerpo?: string }): string {
  const q = new URLSearchParams();
  // authuser: Gmail redacta con esa cuenta (la de la empresa, con su firma)
  // aunque el navegador tenga otras abiertas. Solo si es un mail.
  const cuenta = (p.cuenta ?? '').trim();
  if (MAIL_VALIDO.test(cuenta)) q.set('authuser', cuenta);
  if (p.para) q.set('to', p.para);
  q.set('su', p.asunto);
  if (p.cuerpo) q.set('body', p.cuerpo);
  // URLSearchParams pasa los espacios a «+»; con %20 no hay dudas al decodificar.
  return `${COMPOSE_GMAIL}&${q.toString().replace(/\+/g, '%20')}`;
}

/** Los mails armados de la ventana abierta, por id del botón. */
const mailsArmados = new Map<string, MailArmado>();
/** Los que van con el Excel de partidas de ARCA no encontradas: de qué cliente y operación. */
const adjuntos = new Map<string, { cliente: string; operacion: string | null }>();

/** Columnas de importe: «62.502,25»; en cero, vacías o nulas (Factura C) «-». */
const COLUMNAS_IMPORTE = /neto|exent|iva|total|suma|diferencia|tributo/i;
/** Códigos y documentos: centrados en la tabla del mail. */
const COLUMNAS_CODIGO = /punto de venta|número desde|numero desde|nro\. doc|cuit|comprobante/i;

function celdaMail(columna: string, v: CeldaVista['valor'] | undefined): string {
  if (v === null || v === undefined || v === '') return COLUMNAS_IMPORTE.test(columna) ? '-' : '';
  if (COLUMNAS_IMPORTE.test(columna)) {
    const n = aNumero(v);
    if (n === null) return String(v);
    return n === 0 ? '-' : importeAr(n);
  }
  // Punto de venta, número, CAE y CUIT: enteros, sin separadores de miles.
  if (typeof v === 'number') return String(v);
  return String(v);
}

/** El cuadro del mail: títulos y, por fila, cada celda ya como texto. */
export interface TablaMail {
  columnas: string[];
  datos: string[][];
  /** Las filas de total al pie. */
  totales: string[][];
  /** Un segundo cuadro, solo para avisar: lo que no figura en ARCA por un motivo conocido. */
  informativo?: Omit<TablaMail, 'informativo'>;
}

const PIE_INFORMATIVO =
  'Además, les informamos estos otros comprobantes que tampoco figuran en ARCA, por el motivo que se indica en cada uno. Es solo para su conocimiento: no hace falta que los confirmen.';

/**
 * El total al pie: la suma directa de cada columna de importes, tal como se ve (las notas de
 * crédito ya van en negativo). `grupos`: de qué moneda u operación es cada fila; si hay más
 * de uno, un total por cada uno (sumar pesos con dólares, o ventas con compras, no dice nada).
 */
function totalesMail(columnas: readonly string[], datos: readonly string[][], grupos: readonly string[]): string[][] {
  const distintos = [...new Set(grupos)];
  return distintos.map((g) =>
    columnas.map((c, i) => {
      if (COLUMNAS_IMPORTE.test(c)) {
        const centavos = datos.reduce((s, fila, n) => s + (grupos[n] === g ? Math.round((aNumero(fila[i]) ?? 0) * 100) : 0), 0);
        return celdaMail(c, centavos / 100);
      }
      return i ? '' : distintos.length > 1 ? `TOTAL ${g}` : 'TOTAL';
    }),
  );
}

/** «IVA 21%», «IVA 10,5%»…: el IVA de una alícuota (el número es el porcentaje). */
const COLUMNA_ALICUOTA = /^\s*(?:imp\.?\s*)?iva\s*(\d+(?:[.,]\d+)?)\s*%?\s*$/i;
/** Las tres columnas de ARCA que en el mail van juntas en «Comprobante». */
const PARTES_COMPROBANTE = ['Tipo', 'Punto de Venta', 'Número Desde'] as const;

/** Columnas de ARCA que al cliente no le sirven: no van en el mail. */
const FUERA_DEL_MAIL = /autoriz|^tipo doc/i;

/** Una fila de ARCA con las notas de crédito en negativo, como en el Libro IVA de Xubio. */
function restarNc(fila: readonly CeldaVista[]): CeldaVista[] {
  const tipo = fila.find((c) => c.columna === 'Tipo')?.valor;
  const total = aNumero(fila.find((c) => /^(imp\. )?total$/i.test(c.columna))?.valor ?? null) ?? 0;
  if (signoDe(tipo) === 1 || total <= 0) return [...fila];
  return fila.map((c) => {
    const n = COLUMNAS_IMPORTE.test(c.columna) ? aNumero(c.valor) : null;
    return n ? { ...c, valor: -n } : c;
  });
}

/**
 * El IVA del mail, con una columna por alícuota («IVA 10,5%», «IVA 21%»…), solo las que
 * alguna fila tenga. Lo que vino sin discriminar queda en «IVA», que va si hace falta.
 */
function columnasIva(filas: readonly { detalle: readonly IvaAlicuota[]; total: CeldaVista['valor'] | undefined }[]): { columnas: string[]; celdas: string[][] } {
  const numero = (a: string) => parseFloat(a.replace(',', '.'));
  const detalles = filas.map((f) => f.detalle.filter((d) => d.monto));
  const alicuotas = [...new Set(detalles.flat().map((d) => d.alicuota))].sort((a, b) => numero(a) - numero(b));
  const suelto = filas.map((f, i) => (detalles[i].length ? null : f.total));
  const conSuelto = !alicuotas.length || suelto.some((v) => aNumero(v ?? null));
  return {
    columnas: [...alicuotas.map((a) => `IVA ${a}`), ...(conSuelto ? ['IVA'] : [])],
    celdas: filas.map((_, i) => [
      ...alicuotas.map((a) => celdaMail('IVA', detalles[i].find((d) => d.alicuota === a)?.monto)),
      ...(conSuelto ? [celdaMail('IVA', suelto[i])] : []),
    ]),
  };
}

/** «30707310657» → «30-70731065-7». Lo que no tiene 11 dígitos (un DNI) queda igual. */
function cuitConGuiones(v: CeldaVista['valor'] | undefined): string {
  const t = v === null || v === undefined ? '' : String(v).trim();
  const d = t.replace(/\D/g, '');
  return d.length === 11 ? `${d.slice(0, 2)}-${d.slice(2, 10)}-${d.slice(10)}` : t;
}

/** «11 - Factura C», 1, 7 → «Factura C-00001-00000007». */
function comprobanteMail(tipo: CeldaVista['valor'] | undefined, pv: CeldaVista['valor'] | undefined, numero: CeldaVista['valor'] | undefined): string {
  const nombre = String(tipo ?? '').replace(/^\s*\d+\s*-\s*/, '').trim();
  const digitos = (v: CeldaVista['valor'] | undefined, largo: number) => {
    const d = String(v ?? '').replace(/\D/g, '');
    return d ? d.padStart(largo, '0') : '';
  };
  const p = digitos(pv, 5);
  const n = digitos(numero, 8);
  return p && n ? `${nombre}-${p}-${n}` : nombre;
}

/**
 * La tabla del mail: las columnas de ARCA si vinieron; si no (controles viejos), las de la vista.
 * Con las de ARCA: Tipo, Punto de Venta y Número Desde van juntas en «Comprobante»; el
 * documento, con guiones; el IVA, en una columna por alícuota; y no van el código de
 * autorización ni el tipo de documento. Las notas de crédito restan, y al pie va el total.
 */
export function tablaMail(filas: FilaConError[]): TablaMail {
  const conMail = filas.find((f) => f.mail?.length);
  const base = (conMail?.mail ?? filas[0]?.fila ?? []).map((c) => c.columna);
  const alicuotas = base.filter((c) => COLUMNA_ALICUOTA.test(c));
  const juntar = PARTES_COMPROBANTE.every((c) => base.includes(c));
  const celdas = filas.map((f) => restarNc((conMail ? f.mail : undefined) ?? f.fila));
  // «Moneda» solo se muestra si hay alguna que no sea pesos.
  const monedas = celdas.map((fila) => texto(fila.find((c) => c.columna === 'Moneda')?.valor).trim()).map((m) => (/^(|\$|-|pes|ars)$/i.test(m) ? '$' : m));
  const conMoneda = monedas.some((m) => m !== '$');
  const columnas = base.flatMap((c) => {
    if (alicuotas.includes(c) || FUERA_DEL_MAIL.test(c) || (c === 'Moneda' && !conMoneda)) return [];
    if (juntar && c === 'Tipo') return ['Comprobante'];
    if (juntar && (PARTES_COMPROBANTE as readonly string[]).includes(c)) return [];
    return [c];
  });
  const iva = columnasIva(celdas.map((fila) => ({ detalle: desgloseDeFila(fila), total: fila.find((c) => c.columna === 'IVA')?.valor })));
  const datos = celdas.map((fila, i) => {
    const valores: Record<string, CeldaVista['valor']> = {};
    for (const c of fila) valores[c.columna] = c.valor;
    return columnas.flatMap((col) => {
      if (juntar && col === 'Comprobante') return comprobanteMail(valores['Tipo'], valores['Punto de Venta'], valores['Número Desde']);
      if (/^nro\. doc/i.test(col)) return cuitConGuiones(valores[col]);
      if (col === 'IVA') return iva.celdas[i];
      return celdaMail(col, valores[col]);
    });
  });
  const titulos = columnas.flatMap((c) => (c === 'IVA' ? iva.columnas : [c]));
  return { columnas: titulos, datos, totales: totalesMail(titulos, datos, monedas) };
}

// Plantilla oficial del estudio: todas las celdas con borde, para que al pegar
// en Gmail las columnas no queden sueltas.
const ESTILO_TABLA = 'border-collapse:collapse;border:1px solid #64748b;font-family:Calibri,Arial,sans-serif;font-size:13px';
const ESTILO_CELDA = 'border:1px solid #94a3b8;padding:5px 8px';
const ESTILO_TH = `${ESTILO_CELDA};background-color:#e2e8f0;font-weight:bold;text-align:center;white-space:nowrap`;

/** Filas alternadas, como una tabla de Excel. */
const FONDO_PAR = 'background-color:#f8fafc';

/** Importes a la derecha (el total en negrita), códigos y CUIT al centro. */
function estiloTd(columna: string): string {
  if (COLUMNAS_IMPORTE.test(columna)) {
    return `${ESTILO_CELDA};text-align:right;white-space:nowrap${/^(imp\. )?total$/i.test(columna.trim()) ? ';font-weight:bold' : ''}`;
  }
  if (COLUMNAS_CODIGO.test(columna)) return `${ESTILO_CELDA};text-align:center;white-space:nowrap`;
  return `${ESTILO_CELDA};text-align:left`;
}

/**
 * `tabla`: el cuadro ya armado (por ejemplo, el de «A revisar», igual que la
 * grilla de la ventana). Sin ella, se arma con los comprobantes del hallazgo.
 */
export function armarMail(e: Advertencia, ctx: ContextoVentana, tabla?: TablaMail, aviso: AvisoCarga = 'cargadas'): MailArmado {
  // Sin operación (el mail de «Todos» en «A revisar»): van las dos juntas.
  const operacion = e.operacion ? e.operacion.toLowerCase() : 'ventas y compras';
  const pedido =
    e.tipo === 'total_no_cierra'
      ? [
          `Enviamos detalles de facturas de ${operacion} en las que, en ARCA, el neto, el IVA y los demás conceptos no suman el total. Por favor, indicarnos a qué corresponde la diferencia (impuestos internos, combustibles u otro concepto) y enviarnos las facturas en cuanto las tengan.`,
        ]
      : e.tipo === 'faltante_en_arca'
        ? [
            `Enviamos detalles de comprobantes de ${operacion} que tenemos registrados y que no figuran en ARCA. Por favor, confirmarnos si corresponden y, si es así, enviarnos los comprobantes en cuanto los tengan.`,
          ]
        : aviso === 'a_cargar'
          ? [
              `Enviamos detalles de facturas de ${operacion} que están en Arca y que todavía no figuran en Xubio. Por favor cargarlas en cuanto puedan, junto con sus percepciones.`,
              'Al cargarlas, tener en cuenta a qué centro de costo corresponden y, en el caso que fueron abonadas, de qué forma fueron canceladas.',
            ]
          : [
              'Enviamos detalles de facturas que están en Arca y que fueron cargadas a Xubio; falta cargar las percepciones. Por favor enviarlas en cuanto las tengan.',
              'También aclarar en la factura a qué centro de costo imputamos y, en el caso que fueron abonadas, aclarar de qué forma fueron canceladas.',
            ];
  if (ctx.libroPropio?.(e.cliente)) pedido.splice(0, pedido.length, ...pedido.map(sinXubio));
  const saludo = saludoInicial(ctx.hoy);
  const cierre = ['Quedamos a la espera, muchas gracias.', saludoFinal(ctx.hoy)];
  const cuadroMail: TablaMail = tabla ?? tablaMail((e.comprobantes as FilaConError[]).filter((f) => 'fila' in f && !f.motivo));

  const parrafo = (t: string) => `<p style="margin:0 0 12px">${esc(t)}</p>`;
  // border="1" además del estilo: si Gmail descarta algún estilo al pegar, los bordes quedan.
  const cuadro = ({ columnas, datos, totales }: TablaMail, estilos = columnas.map(estiloTd)) =>
    `<table border="1" cellspacing="0" cellpadding="5" style="${ESTILO_TABLA}"><thead><tr>` +
    columnas.map((c) => `<th style="${ESTILO_TH}">${esc(c)}</th>`).join('') +
    '</tr></thead><tbody>' +
    datos
      .map((fila, n) => `<tr${n % 2 ? ` style="${FONDO_PAR}"` : ''}>` + fila.map((v, i) => `<td style="${estilos[i]}">${esc(v).replace(/\n/g, '<br>')}</td>`).join('') + '</tr>')
      .join('') +
    totales
      .map((fila) => '<tr style="background-color:#e2e8f0">' + fila.map((v, i) => `<td style="${estilos[i]};font-weight:bold">${esc(v)}</td>`).join('') + '</tr>')
      .join('') +
    '</tbody></table>';
  const enTexto = ({ columnas, datos, totales }: TablaMail) => [
    columnas.join(' | '),
    ...[...datos, ...totales].map((f) => f.map((v) => v.replace(/\n/g, ' / ') || ' ').join(' | ')),
    '',
  ];
  const { informativo } = cuadroMail;
  const seccionHtml =
    pedido.map(parrafo).join('') + cuadro(cuadroMail) + '<br>' + (informativo ? parrafo(PIE_INFORMATIVO) + cuadro(informativo) + '<br>' : '');
  const seccionTexto = [
    ...pedido.flatMap((t) => [t, '']),
    ...enTexto(cuadroMail),
    ...(informativo ? [PIE_INFORMATIVO, '', ...enTexto(informativo)] : []),
  ];
  const partes: PartesMail = { saludo, cierre, seccionHtml, seccionTexto, cliente: e.cliente, libroPropio: !!ctx.libroPropio?.(e.cliente) };
  const { html, texto } = cuerpoMail(partes.saludo, [partes], partes.cierre);

  const asuntoBase =
    aviso === 'a_cargar' && e.tipo !== 'total_no_cierra' && e.tipo !== 'faltante_en_arca'
      ? `Comprobantes de ${operacion} para cargar en Xubio · ${ctx.periodo} · ${e.cliente}`
      : `Consulta de comprobantes de ${operacion} · ${ctx.periodo} · ${e.cliente}`;
  const asunto = ctx.libroPropio?.(e.cliente) ? sinXubio(asuntoBase) : asuntoBase;
  const para = (ctx.emails[e.cliente] ?? '').split(',').map((m) => m.trim()).filter(Boolean).join(',');
  const base = { cuenta: ctx.cuenta, para, asunto };
  const url = urlComposeGmail(base);
  const urlConTexto = texto.length <= MAX_CUERPO_URL ? urlComposeGmail({ ...base, cuerpo: texto }) : null;
  return { url, para, urlConTexto, html, texto, partes };
}

/** Saludo, una o más secciones (pedido + tabla) y cierre: en HTML y en texto. */
function cuerpoMail(saludo: string, secciones: readonly Pick<PartesMail, 'seccionHtml' | 'seccionTexto'>[], cierre: readonly string[]) {
  const parrafo = (t: string) => `<p style="margin:0 0 12px">${esc(t)}</p>`;
  const html =
    '<div style="font-family:Arial,sans-serif;font-size:13px">' +
    parrafo(saludo) +
    secciones.map((s) => s.seccionHtml).join('') +
    cierre.map(parrafo).join('') +
    '</div>';
  const texto = [saludo, '', ...secciones.flatMap((s) => s.seccionTexto), ...cierre.flatMap((t) => [t, ''])].join('\n').trimEnd();
  return { html, texto };
}

/**
 * «Subir todos a Gmail»: los mails de un cliente en uno solo, con un saludo, cada
 * pedido con su tabla y un cierre. Null si no hay mails para juntar.
 */
export function unirMails(mails: readonly MailArmado[], ctx: ContextoVentana): MailArmado | null {
  const partes = mails.map((m) => m.partes).filter((p): p is PartesMail => !!p);
  const primera = partes[0];
  if (!primera) return null;
  if (partes.length === 1) return mails.find((m) => m.partes === primera) ?? null;
  const { html, texto } = cuerpoMail(primera.saludo, partes, primera.cierre);
  const asuntoBase = `Consulta de comprobantes · ${ctx.periodo} · ${primera.cliente}`;
  const asunto = primera.libroPropio ? sinXubio(asuntoBase) : asuntoBase;
  const para = mails[0].para;
  const base = { cuenta: ctx.cuenta, para, asunto };
  const urlConTexto = texto.length <= MAX_CUERPO_URL ? urlComposeGmail({ ...base, cuerpo: texto }) : null;
  return { url: urlComposeGmail(base), para, urlConTexto, html, texto };
}

/**
 * Copia sincrónica del mail (con la tabla), el respaldo de `copiarMailConFormato`.
 * Antes era la única: con el `navigator.clipboard` asincrónico Gmail se abría
 * antes de terminar de copiar y quedaba vacío, solo con la firma. Ahora Gmail
 * se abre recién cuando la copia terminó.
 */
export function copiarMail(m: Pick<MailArmado, 'html' | 'texto'>): boolean {
  const alCopiar = (ev: ClipboardEvent) => {
    ev.clipboardData?.setData('text/html', m.html);
    ev.clipboardData?.setData('text/plain', m.texto);
    ev.preventDefault();
  };
  // execCommand('copy') necesita algo seleccionado para disparar el evento.
  const apoyo = document.createElement('textarea');
  apoyo.value = m.texto;
  apoyo.setAttribute('readonly', '');
  apoyo.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0';
  document.body.appendChild(apoyo);
  apoyo.select();
  document.addEventListener('copy', alCopiar);
  let ok = false;
  try {
    ok = document.execCommand('copy');
  } catch {
    ok = false;
  } finally {
    document.removeEventListener('copy', alCopiar);
    apoyo.remove();
  }
  return ok;
}

/**
 * Copia el mail con formato (`text/html` con la tabla y `text/plain`) con
 * `navigator.clipboard.write`. Se espera a que termine ANTES de abrir Gmail: si
 * el navegador se abre primero, la app pierde el foco y la copia falla. Si el
 * portapapeles asincrónico no está (o no deja), se usa la copia sincrónica.
 */
export async function copiarMailConFormato(m: Pick<MailArmado, 'html' | 'texto'>): Promise<boolean> {
  try {
    if (navigator.clipboard?.write && typeof ClipboardItem !== 'undefined') {
      await navigator.clipboard.write([
        new ClipboardItem({
          'text/html': new Blob([m.html], { type: 'text/html' }),
          'text/plain': new Blob([m.texto], { type: 'text/plain' }),
        }),
      ]);
      return true;
    }
  } catch {
    // Sin permiso o sin foco: se prueba la copia sincrónica.
  }
  return copiarMail(m);
}

/** Aviso discreto abajo a la derecha, por encima de la ventana de hallazgos. */
export function avisoMail(texto: string, tipo: 'ok' | 'error' = 'ok', enlace?: { texto: string; url: string }): HTMLElement {
  document.querySelector('.ve-aviso-mail')?.remove();
  const aviso = document.createElement('div');
  aviso.className = 've-aviso-mail';
  aviso.setAttribute('role', 'status');
  aviso.textContent = texto;
  aviso.style.cssText =
    'position:fixed;right:20px;bottom:20px;z-index:2000;max-width:min(420px,calc(100vw / var(--zoom) - 40px));padding:12px 16px;' +
    'border-radius:10px;font:600 14px/1.4 system-ui,sans-serif;color:#fff;box-shadow:0 8px 24px rgba(15,23,42,.3);' +
    `background:${tipo === 'ok' ? 'var(--color-ok)' : 'var(--color-error-texto)'}`;
  if (enlace) {
    const a = document.createElement('a');
    a.textContent = enlace.texto;
    a.href = enlace.url;
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
    a.style.cssText = 'display:inline-block;margin-left:10px;color:#fff;text-decoration:underline;white-space:nowrap';
    aviso.append(a);
  }
  document.body.appendChild(aviso);
  setTimeout(() => aviso.remove(), enlace ? 12000 : 6000);
  return aviso;
}

/**
 * Clic en «Consultar al cliente»: copia el mail con la tabla y recién después
 * abre Gmail (cuenta, destinatario y asunto). Si Gmail se abre primero, la app
 * pierde el foco y la copia falla.
 *
 * `pegar`: con el backend en esta PC, él aprieta Ctrl+V cuando Gmail queda
 * adelante. Solo con destinatario: sin él, Gmail deja el cursor en «Para» y el
 * mail se pegaría ahí.
 */
export async function abrirMail(m: MailArmado, pegar?: () => Promise<void>, adjunto = ''): Promise<void> {
  if (await copiarMailConFormato(m)) {
    let solo = false;
    if (pegar && m.para) {
      try {
        await pegar();
        solo = true;
      } catch {
        // Sin backend local: queda el Ctrl+V a mano.
      }
    }
    avisoMail(
      solo
        ? `Correo con tabla copiado: se pega solo en Gmail en unos segundos (no cambies de ventana).${adjunto}`
        : `Correo con tabla copiado al portapapeles. Presiona Ctrl + V en Gmail${adjunto ? `.${adjunto}` : ''}`,
    );
    window.open(m.url, '_blank', 'noopener,noreferrer');
    return;
  }
  // Sin portapapeles: el texto plano en la URL (sin bordes, pero completo), si entra.
  avisoMail(
    m.urlConTexto
      ? 'No se pudo copiar la tabla: Gmail se abre con el texto del correo.'
      : 'No se pudo copiar el correo: Gmail se abre sin el texto.',
    'error',
  );
  window.open(m.urlConTexto ?? m.url, '_blank', 'noopener,noreferrer');
}

/** El asunto con el que se armó el mail. */
export function asuntoDe(m: Pick<MailArmado, 'url'>): string {
  return new URL(m.url).searchParams.get('su') ?? '';
}

/** Los «Borradores» de esa casilla en Gmail. */
function urlBorradores(cuenta: string): string {
  return `https://mail.google.com/mail/?authuser=${encodeURIComponent(cuenta)}#drafts`;
}

/** Avisa que el mail quedó en «Borradores», con el enlace para ir. */
export function avisarBorrador(m: Pick<MailArmado, 'para'>, { cuenta, aviso }: { cuenta: string; aviso: string }): void {
  const listo = m.para ? `Borrador guardado para ${m.para}.` : 'Borrador guardado sin destinatario: completalo en Gmail (o cargá el email en Clientes).';
  avisoMail(aviso ? `${listo} ${aviso}` : listo, aviso ? 'error' : 'ok', { texto: 'Abrir Borradores', url: urlBorradores(cuenta) });
}

/**
 * Con Gmail conectado: deja el mail en «Borradores» sin salir de la app. Una vez
 * guardado, el mismo botón pasa a abrir los Borradores de Gmail.
 */
export async function guardarEnBorradores(m: MailArmado, boton: HTMLElement, guardar: () => Promise<{ cuenta: string; aviso: string }>): Promise<void> {
  if (boton.getAttribute('aria-busy') === 'true') return;
  const guardado = boton.dataset['borradorEn'];
  if (guardado) {
    window.open(urlBorradores(guardado), '_blank', 'noopener,noreferrer');
    return;
  }
  const texto = boton.textContent ?? '';
  boton.setAttribute('aria-busy', 'true');
  boton.textContent = 'Guardando borrador…';
  try {
    const hecho = await guardar();
    boton.dataset['borradorEn'] = hecho.cuenta;
    boton.textContent = `✓ Abrir en Borradores · ${texto.replace(/^✉ /, '')}`;
    boton.title = `Ya está guardado: abre los Borradores de ${hecho.cuenta} en Gmail.`;
    boton.classList.add('ve-boton-guardado');
    avisarBorrador(m, hecho);
  } catch (e) {
    boton.textContent = texto;
    avisoMail(`${mensajeDeError(e, 'No se pudo guardar el borrador.')} Mientras tanto podés usar «Solo copiar».`, 'error');
  } finally {
    boton.removeAttribute('aria-busy');
  }
}

/**
 * La opción manual, para los casos especiales: copia el mail con la tabla y NO abre
 * Gmail. Se pega donde haga falta (otra cuenta, Outlook, un mail ya empezado) y se
 * edita antes de mandarlo. El aviso dice a quién y con qué asunto iba.
 */
export async function copiarSinAbrir(m: MailArmado, adjunto = ''): Promise<boolean> {
  if (!(await copiarMailConFormato(m))) {
    avisoMail('No se pudo copiar el correo. Probá con «Consultar al cliente», que abre Gmail con el texto.', 'error');
    return false;
  }
  const asunto = asuntoDe(m);
  const datos = [m.para && `Para: ${m.para}`, asunto && `Asunto: ${asunto}`].filter(Boolean).join(' · ');
  avisoMail(`Correo con tabla copiado. Pegalo con Ctrl + V donde lo vayas a mandar y editalo antes de enviarlo.${datos ? ` ${datos.replace(/\.?$/, '.')}` : ''}${adjunto}`);
  return true;
}

/** «✉ Consultar al cliente»: abre Gmail con el mail armado (o bloqueado en Empleado). */
function botonMail(e: Advertencia, canEdit: boolean, tabla?: TablaMail, conOperacion = false, aviso?: AvisoCarga): string {
  // Con Ventas y Compras en el mismo bloque hay un mail por operación: el botón dice cuál.
  const nombre = aviso === 'cargadas' ? 'Avisar que se cargaron' : aviso === 'a_cargar' ? 'Pedir que las carguen' : 'Consultar al cliente';
  const texto = `✉ ${nombre}${conOperacion && e.operacion ? ` · ${esc(e.operacion)}` : ''}`;
  if (!canEdit) return `<button type="button" class="ve-boton ve-boton-gmail" disabled title="${BLOQUEADO}">${texto}</button>`;
  const email = contexto.emails[e.cliente];
  const aBorradores = !!(contexto.guardarBorrador ?? contexto.conectarYGuardar);
  const destino = aBorradores
    ? email
      ? `Guarda en Borradores de Gmail un mail para ${email}`
      : 'Guarda el mail en Borradores de Gmail, sin destinatario: el cliente no tiene email cargado (cargalo en Clientes)'
    : email
      ? `Abre Gmail con un mail a ${email}`
      : 'El cliente no tiene email cargado: se abre Gmail sin destinatario (cargalo en Clientes)';
  const m = armarMail(e, contexto, tabla, aviso);
  const queDice =
    aviso === 'cargadas'
      ? 'Avisa que ya las cargamos en Xubio y pide percepciones, centro de costo y forma de pago'
      : aviso === 'a_cargar'
        ? `Le pide al cliente que las cargue él en Xubio${aBorradores ? ', con el Excel de las partidas adjunto' : ' y descarga el Excel de las partidas para adjuntarlo'}`
        : '';
  const ayudaBase = `${queDice ? `${queDice}. ` : ''}${destino}. ${aBorradores ? 'No se envía: lo revisás y lo mandás vos.' : 'El mail con la tabla queda copiado: pegalo en Gmail con Ctrl + V.'}`;
  // Con otros clientes en la ventana, el de MATERIALES igual habla de su Libro IVA.
  const ayuda = contexto.libroPropio?.(e.cliente) ? sinXubio(ayudaBase) : ayudaBase;
  const id = String(mailsArmados.size + 1);
  mailsArmados.set(id, m);
  // Al pedir que las carguen, va con el Excel de las partidas (se descarga para adjuntarlo).
  if (aviso === 'a_cargar') adjuntos.set(id, { cliente: e.cliente, operacion: e.operacion ?? null });
  // Debajo, cómo sigue: Gmail se abre adelante y tapa el aviso de «copiado».
  return (
    `<span class="ve-mail-con-pista"><a class="ve-boton ve-boton-gmail" data-mail="${id}"${aviso ? ` data-aviso="${aviso}"` : ''} href="${esc(m.url)}" target="_blank" rel="noopener noreferrer" title="${esc(ayuda)}">${texto}</a>` +
    `<button type="button" class="ve-mail-manual" data-mail-copiar="${id}" title="Caso especial: copia el mail con la tabla sin abrir Gmail, para mandarlo desde otro lado o cambiarlo antes">Solo copiar</button></span>`
  );
}

/**
 * La línea de mails de cada cliente: dónde quedan (y cómo cambiarlo) y, si hay más de uno,
 * «Todo en un solo mail», que los junta (un saludo, cada pedido con su tabla y un cierre).
 */
function lineaMails(ctx: ContextoVentana): string {
  const donde = !ctx.configurarGmail
    ? '<span></span>'
    : ctx.cuentaBorradores
      ? `<span>✉ Los mails quedan en <strong>Borradores de ${esc(ctx.cuentaBorradores)}</strong>, sin enviarse. <button type="button" class="ve-enlace" data-gmail>Cambiar</button></span>`
      : '<span>✉ Los mails se guardan en Borradores de Gmail. La primera vez hay que <button type="button" class="ve-enlace" data-gmail>conectar Gmail</button>.</span>';
  return (
    `<div class="ve-mails" data-mails hidden>${donde}` +
    '<button type="button" class="ve-boton ve-boton-gmail" data-mail-todos-btn title="Junta todos los avisos del cliente en un solo mail (salvo «Partidas de ARCA no encontradas», que van con sus botones)">✉ Todo en un solo mail</button>' +
    '</div>'
  );
}

/**
 * Los mails de un cliente que entran en «Todo en un solo mail». Quedan afuera los de
 * «Partidas de ARCA no encontradas» (se mandan con sus propios botones) y, en «A revisar»
 * con pills, los de la operación no elegida.
 */
function mailsDelGrupo(grupo: HTMLElement): HTMLElement[] {
  return [...grupo.querySelectorAll<HTMLElement>('a[data-mail]')].filter(
    (a) => !a.closest('[data-bloque="subir"]') && !a.closest('.ve-mail-op[hidden]'),
  );
}

function destinoDe(accion: string, canEdit: boolean): { href: string } | null {
  const a = accion.toLowerCase();
  if (a.includes('clave de arca') || a.includes('cuit del cliente')) return { href: '/clientes' };
  // Nuevo control no existe para el empleado: «Volver a correr» queda como etiqueta.
  if (a.includes('volver a correr')) return canEdit ? { href: '/control' } : null;
  // «Convertir AUX» es el nombre viejo (controles guardados antes del cambio).
  if (a.includes('faltantes a xubio') || a.includes('convertir aux')) return { href: '/convertir-aux' };
  return null;
}

function botonesYEtiquetas(e: Advertencia, canEdit: boolean): { botones: string; etiquetas: string } {
  const botones: string[] = [];
  const etiquetas: string[] = [];
  for (const accion of e.acciones) {
    if (accion.toLowerCase().includes('xubio')) continue;
    if (accion === 'Sin acción') continue;
    if (accion === 'Consultar al cliente') {
      botones.push(botonMail(e, canEdit));
      continue;
    }
    const destino = destinoDe(accion, canEdit);
    if (destino && canEdit) {
      botones.push(`<a class="ve-boton" href="${esc(destino.href)}">${esc(accion)} →</a>`);
    } else if (destino) {
      botones.push(`<button type="button" class="ve-boton" disabled title="${BLOQUEADO}">${esc(accion)}</button>`);
    } else {
      etiquetas.push(`<span class="ve-etiqueta">${esc(accion)}</span>`);
    }
  }
  return { botones: botones.join(''), etiquetas: etiquetas.join('') };
}

/** «Subir a Xubio» de un clic en las partidas de ARCA no encontradas en el Libro IVA. */
function botonSubir(e: Advertencia, indice: number, canEdit: boolean, conOp: boolean, tildadas = aCorregir(e)): string {
  const texto = `⬆ Subir${conOp && e.operacion ? ` ${e.operacion}` : ''} a Xubio`;
  const op = esc(e.operacion ?? '');
  if (!canEdit) return `<button type="button" class="ve-boton ve-boton-chico" data-subir-op="${op}" disabled title="${BLOQUEADO}">${esc(texto)}</button>`;
  return `<button type="button" class="ve-boton ve-boton-chico" data-subir="${indice}" data-subir-op="${op}"${tildadas ? '' : ' disabled'} title="Lleva los comprobantes tildados a «Subir a Xubio», listos para cargar">${esc(texto)}</button>`;
}

// --- Los bloques ---------------------------------------------------------------------

function cantidadTexto(n: number): string {
  return `<span class="ve-cantidad"> (${plural(n, 'comprobante', 'comprobantes')})</span>`;
}

function plegar(n: number): string {
  return `<span class="ve-plegar" data-abierto="Ocultar ▴" data-cerrado="${esc(`Ver detalle${n ? ` (${n})` : ''} ▾`)}" aria-hidden="true"></span>`;
}

/** «Compras» si todo el bloque es de una sola operación (si mezcla, va la columna Op.). */
function metaOperacion(items: readonly Advertencia[]): string {
  const ops = new Set(items.map((e) => e.operacion).filter(Boolean));
  return ops.size === 1 ? `<span class="ve-meta">${esc([...ops][0])}</span>` : '';
}

function notaMas(mostrados: number, total: number, hoja?: string | null): string {
  if (total <= mostrados) return '';
  return `<p class="ve-mas">Se muestran ${mostrados} de ${total}${hoja ? ` · el resto en la hoja «${esc(hoja)}» del Excel` : ''}</p>`;
}

/**
 * Todos los bloques se leen igual: arriba qué es, cuántos y qué hacer; después una barra
 * con todo lo que se puede tocar (filtros a la izquierda, acciones a la derecha) y la tabla.
 */
function bloque(b: {
  clase: string;
  atributos: string;
  insignia: string;
  titulo: string;
  n: number;
  metas?: string;
  queHacer?: string;
  /** Filtros del bloque (pills). */
  filtros?: string;
  acciones?: string;
  cuerpo: string;
}): string {
  const barra = b.filtros || b.acciones ? `<div class="ve-acc">${b.filtros ?? ''}${b.acciones ? `<div class="ve-acciones">${b.acciones}</div>` : ''}</div>` : '';
  return `
    <details class="ve-error ${b.clase}" ${b.atributos} open>
      <summary>
        <span class="ve-cab">
          <span class="ve-linea"><span class="ve-insignia">${b.insignia}</span><span class="ve-titulo">${b.titulo}${b.n ? cantidadTexto(b.n) : ''}</span>${b.metas ?? ''}</span>
          ${b.queHacer ? `<span class="ve-que-hacer">${b.queHacer}</span>` : ''}
        </span>
        ${plegar(b.n)}
      </summary>
      <div class="ve-cuerpo">${barra}${b.cuerpo}</div>
    </details>`;
}

/**
 * Lo que no cruzó, de un lado, tal como está en el Excel: una fila por comprobante,
 * con su observación si el control ya la explicó. Sin la hoja (no se pudo leer),
 * todas las del hallazgo con su observación.
 */
function sinCruce(
  items: readonly Advertencia[],
  cliente: string,
  hojas: FaltantesDelExcel,
  lado: 'arca' | 'xubio',
  ejecucionId?: string,
): { ops: ('Ventas' | 'Compras')[]; grupos: Grupo[]; porOp: Map<'Ventas' | 'Compras', { n: number; adv?: Advertencia }>; hoja: string | null } {
  const tipo = lado === 'arca' ? 'faltante_en_xubio' : 'faltante_en_arca';
  const bloque = lado === 'arca' ? 'subir' : 'revisar';
  const advs = items.filter((e) => e.tipo === tipo);
  // Una hoja vacía (esa operación no tiene partidas) no cuenta.
  const opsHoja = [...hojas].filter(([, filas]) => filas.length).map(([k]) => k.slice(cliente.length + 1));
  const ops = (['Ventas', 'Compras'] as const).filter((op) => opsHoja.includes(op) || advs.some((e) => e.operacion === op && e.total));
  const grupos: Grupo[] = [];
  const porOp = new Map<'Ventas' | 'Compras', { n: number; adv?: Advertencia }>();
  let hoja: string | null = null;
  for (const op of ops) {
    const adv = advs.find((e) => e.operacion === op);
    const ref = adv ?? faltanteDesdeExcel(cliente, op, 0);
    const notas = notasDe(items, cliente, op, lado);
    const origen = lado === 'arca' ? 'ARCA' : 'Xubio';
    const fila = (datos: FilaVista['datos'], ivaDetalle?: IvaAlicuota[], importes?: ImportesFila): Grupo => {
      const clave = claveComprobante(datos['CUIT'], datos['Comprobante']);
      const nota = notas.get(clave);
      const filas: FilaVista[] = [{ origen, op, datos, marca: nota || lado === 'arca' ? undefined : 'aviso', nota, ivaDetalle, importes }];
      // ARCA: el checkbox elige si va a Xubio. Libro IVA: el tilde de «revisado».
      return lado === 'arca'
        ? { filas, subir: { op, fila: clave, incluida: estaIncluida(ejecucionId, cliente, op, clave) } }
        : { filas, clave: claveDe(ref, bloque, datos) };
    };
    const filas = hojas.get(claveExcel(cliente, op));
    if (filas) {
      grupos.push(...filas.map((f) => fila(datosDeExcel(f), f.iva_detalle, importesDeExcel(f))));
      porOp.set(op, { n: filas.length, adv });
    } else if (adv) {
      grupos.push(...(adv.comprobantes as FilaConError[]).map((f) => fila(normalizar(f.fila), desgloseDeFila(f.fila))));
      porOp.set(op, { n: adv.total, adv });
      hoja = adv.hoja;
    }
  }
  return { ops, grupos, porOp, hoja };
}

/** «Libro IVA Compras» si es de una sola operación; si mezcla, «Libro IVA». */
function libroDe(ops: readonly string[]): string {
  return ops.length === 1 ? `Libro IVA ${ops[0]}` : 'Libro IVA';
}

/**
 * «Subir a Xubio»: partidas de ARCA no encontradas en el Libro IVA, tal como están en
 * la hoja «Faltantes en Libro IVA» del Excel (lo mismo que sube el botón).
 */
function bloqueSubir(
  items: readonly Advertencia[],
  cliente: string,
  hojas: FaltantesDelExcel,
  canEdit: boolean,
  registrar: (a: Advertencia) => number,
  conSubida: boolean,
  marcado: Marcado,
): string {
  const { ops, grupos, porOp, hoja } = sinCruce(items, cliente, hojas, 'arca', marcado.ejecucionId);
  if (!ops.length) return '';
  let n = 0;
  // Una fila de acciones por operación (con Ventas y Compras, cada una con su nombre adelante):
  // subir, y avisarle al cliente que ya las cargamos (faltan percepciones, centro de costo y
  // forma de pago) o, si las carga él, cuáles tiene que cargar.
  const filasAcciones: string[] = [];
  for (const [op, { n: k, adv }] of porOp) {
    n += k;
    const a = adv ?? faltanteDesdeExcel(cliente, op, k);
    const tildadas = grupos.filter((g) => g.subir?.op === op && g.subir.incluida).length;
    const botones: string[] = [];
    if (conSubida) botones.push(botonSubir(a, registrar(a), canEdit, false, tildadas));
    if (adv && (adv.comprobantes as FilaConError[]).some((f) => 'fila' in f && !f.motivo)) {
      botones.push(`<span data-op-mail="${op}">${botonMail(adv, canEdit, undefined, false, 'cargadas')}${botonMail(adv, canEdit, undefined, false, 'a_cargar')}</span>`);
    }
    if (botones.length) {
      const nombre = porOp.size > 1 ? `<span class="ve-op-nombre">${esc(op)}</span>` : '';
      filasAcciones.push(`<div class="ve-op-acciones" role="group" aria-label="Acciones de ${esc(op)}">${nombre}${botones.join('')}</div>`);
    }
  }
  const tildadas = grupos.filter((g) => g.subir?.incluida).length;
  const meta = `<span class="ve-meta" data-cuenta>${tildadas} de ${grupos.length} para subir</span>${ops.length === 1 ? `<span class="ve-meta">${ops[0]}</span>` : ''}`;
  // Liquidaciones bancarias: se avisa por qué no van (y por eso vienen destildadas).
  const liquidaciones = grupos.filter(esLiquidacion);
  const bancos = [...new Set(liquidaciones.map((g) => texto(g.filas[0].datos['Razón social']).trim()).filter(Boolean))];
  const todasLiq = liquidaciones.length > 0 && liquidaciones.length === grupos.length;
  const queHacer = todasLiq
    ? `No hay que subir nada: ${liquidaciones.length === 1 ? 'es una liquidación bancaria' : `son ${liquidaciones.length} liquidaciones bancarias`} que ya ${liquidaciones.length === 1 ? 'está cargada' : 'están cargadas'} en Xubio dentro del extracto del banco.`
    : 'Cargá estos comprobantes en Xubio. Destildá los que no van (una factura y su NC del mismo período, gastos no computables…).';
  const avisoLiq = liquidaciones.length
    ? `<div class="ve-aviso-liq" role="note"><strong>⚠ No subas a Xubio ${liquidaciones.length === 1 ? 'la liquidación bancaria' : `las ${liquidaciones.length} liquidaciones bancarias`}${bancos.length ? ` (${esc(bancos.join(', '))})` : ''}.</strong> ${liquidaciones.length === 1 ? 'Ya está cargada' : 'Ya están cargadas'} en Xubio dentro del extracto del banco: el control encontró ese extracto con la misma CUIT. Si ${liquidaciones.length === 1 ? 'la subís, queda repetida' : 'las subís, quedan repetidas'}. Por eso ${liquidaciones.length === 1 ? 'viene destildada' : 'vienen destildadas'}.</div>`
    : '';
  const sinExtracto = grupos.filter(esSinExtracto);
  const bancosSin = [...new Set(sinExtracto.map((g) => texto(g.filas[0].datos['Razón social']).trim()).filter(Boolean))];
  const avisoSin = sinExtracto.length
    ? `<div class="ve-aviso-liq" role="note"><strong>⚠ Falta cargar en Xubio el extracto del banco${bancosSin.length ? ` (${esc(bancosSin.join(', '))})` : ''}.</strong> ${sinExtracto.length === 1 ? 'Hay 1 liquidación bancaria' : `Hay ${sinExtracto.length} liquidaciones bancarias`} en ARCA y en el período no hay ningún extracto con esa CUIT. ${sinExtracto.length === 1 ? 'Viene destildada' : 'Vienen destildadas'}: se computan con el extracto.</div>`
    : '';
  return bloque({
    clase: 've-subir ve-bloque',
    atributos: 'data-bloque="subir"',
    insignia: 'Subir a Xubio',
    titulo: `Partidas de ARCA no encontradas en el ${esc(libroDe(ops))}`,
    n,
    metas: meta,
    queHacer,
    acciones: filasAcciones.join(''),
    cuerpo: `${avisoLiq}${avisoSin}${grilla(grupos, marcado)}${notaMas(grupos.length, n, hoja)}`,
  });
}

/** Los importes de una partida del Libro IVA leída del Excel (los controles viejos no los traen). */
function importesDeExcel(f: FilaFaltanteExcel): ImportesFila | undefined {
  if (f.neto === undefined && f.exento === undefined && f.otros === undefined) return undefined;
  return { neto: f.neto ?? null, noGravado: f.no_gravado ?? null, exento: f.exento ?? null, iva: f.iva ?? null, otros: f.otros ?? null };
}

/** Las columnas de importes del mail de «A revisar»: no gravado, exento y otros tributos solo si alguno tiene. */
const COLUMNAS_IMPORTES: readonly { titulo: string; valor: (i: ImportesFila) => number | null; siempre?: boolean }[] = [
  { titulo: 'Neto gravado', valor: (i) => i.neto, siempre: true },
  { titulo: 'Neto no gravado', valor: (i) => i.noGravado },
  { titulo: 'Exento', valor: (i) => i.exento },
  { titulo: 'IVA', valor: (i) => i.iva, siempre: true },
  { titulo: 'Otros tributos', valor: (i) => i.otros },
];

/**
 * Los cuadros del mail de «A revisar»: el de lo que hay que consultar al cliente, con el
 * neto, el IVA (una columna por alícuota) y los demás importes si el Excel del control los trae; y aparte, solo para
 * avisar, las que tienen un motivo normal (tiques, extractos, del exterior…), con ese motivo.
 * No van las que ya están en «Error» (letra, tipo, importe… distinto), que se corrigen ahí.
 * `conOp`: con Ventas y Compras juntas, una primera columna dice de cuál es cada una.
 * Las notas de crédito ya vienen restando del Libro IVA; al pie, el total de cada operación.
 */
function tablaRevisar(grupos: Grupo[], conOp = false): TablaMail {
  const filas = grupos.map((g) => g.filas[0]);
  const explicadas = filas.filter((f) => f.nota && !Object.values(NOTA_EN_ERROR).includes(f.nota.texto));
  const consultar = cuadroRevisar(filas.filter((f) => !f.nota), conOp);
  return explicadas.length ? { ...consultar, informativo: cuadroRevisar(explicadas, conOp) } : consultar;
}

/** Un cuadro del mail de «A revisar». Si las filas tienen observación, la última columna dice el motivo. */
function cuadroRevisar(filas: readonly FilaVista[], conOp: boolean): TablaMail {
  const conMotivo = filas.some((f) => f.nota);
  const conImportes = filas.some((f) => f.importes);
  const importes = conImportes ? COLUMNAS_IMPORTES.filter((c) => c.siempre || filas.some((f) => f.importes && c.valor(f.importes))) : [];
  const iva = columnasIva(filas.map((f) => ({ detalle: f.ivaDetalle ?? [], total: f.importes?.iva })));
  const columnas = [
    ...(conOp ? ['Operación'] : []), 'Fecha', 'Tipo', 'Comprobante', 'CUIT', 'Razón social',
    ...importes.flatMap((c) => (c.titulo === 'IVA' ? iva.columnas : [c.titulo])), 'Total', ...(conMotivo ? ['Motivo'] : []),
  ];
  const datos = filas.map((f, i) => [
    ...(conOp ? [f.op ?? ''] : []),
    texto(f.datos['Fecha']),
    abreviarTipo(texto(f.datos['Tipo'])),
    texto(f.datos['Comprobante']),
    cuit(f.datos['CUIT']),
    texto(f.datos['Razón social']),
    ...importes.flatMap((c) => (c.titulo === 'IVA' ? iva.celdas[i] : [celdaMail(c.titulo, f.importes ? c.valor(f.importes) : null)])),
    importe(f.datos['Total']),
    ...(conMotivo ? [f.nota?.texto ?? ''] : []),
  ]);
  return { columnas, datos, totales: totalesMail(columnas, datos, filas.map((f) => (conOp ? (f.op ?? '').toUpperCase() : ''))) };
}

/** «A revisar»: partidas del Libro IVA no encontradas en ARCA, tal como están en el Excel. */
function bloqueRevisar(items: readonly Advertencia[], cliente: string, hojas: FaltantesDelExcel, marcado: Marcado): string {
  const { ops, grupos, porOp, hoja } = sinCruce(items, cliente, hojas, 'xubio');
  const n = [...porOp.values()].reduce((s, o) => s + o.n, 0);
  if (!n) return '';
  const explicadas = grupos.filter((g) => g.filas[0].nota).length;
  const meta = ops.length === 1 ? `<span class="ve-meta">${ops[0]}</span>` : '';
  // Un mail por operación con lo que hay que consultar (sin las filas ya explicadas: ver `tablaRevisar`).
  // Con Ventas y Compras, las pills eligen: «Todos» (lo predeterminado), con un solo
  // mail de las dos, o una operación, con sus filas y su mail.
  const separar = porOp.size > 1;
  const todas = tablaRevisar(grupos, true);
  const mailTodos =
    separar && todas.datos.length
      ? `<span class="ve-mail-op" data-op-mail="">${botonMail(
          { ...(porOp.values().next().value!.adv ?? faltanteDesdeExcel(cliente, ops[0], n)), tipo: 'faltante_en_arca', cliente, operacion: null } as Advertencia,
          marcado.canEdit,
          todas,
        )}</span>`
      : '';
  const mails = mailTodos + [...porOp]
    .map(([op, { n: k, adv }]) => {
      const tabla = tablaRevisar(grupos.filter((g) => g.filas[0].op === op));
      if (!tabla.datos.length) return '';
      const a: Advertencia = { ...(adv ?? faltanteDesdeExcel(cliente, op, k)), tipo: 'faltante_en_arca', cliente, operacion: op };
      const boton = botonMail(a, marcado.canEdit, tabla, separar);
      return separar ? `<span class="ve-mail-op" data-op-mail="${op}" hidden>${boton}</span>` : boton;
    })
    .join('');
  const pills = separar
    ? `<div class="ve-pills" data-pills-op role="group" aria-label="Elegir operación">
        <button type="button" class="ve-pill" data-op-pill="" aria-pressed="true">Todos (${n})</button>
        ${[...porOp].map(([op, { n: k }]) => `<button type="button" class="ve-pill" data-op-pill="${op}" aria-pressed="false">${op} (${k})</button>`).join('')}
      </div>`
    : '';
  const queHacer =
    n > explicadas
      ? 'Consultalas con el cliente: pueden ser facturas manuales (CAI), tiques o errores de tipeo.'
      : 'Ya están explicadas: mirá la observación de cada una.';
  return bloque({
    clase: 've-aviso ve-bloque',
    atributos: 'data-bloque="revisar"',
    insignia: 'A revisar',
    titulo: `Partidas del ${esc(libroDe(ops))} no encontradas en ARCA`,
    n,
    metas: meta,
    queHacer,
    filtros: pills,
    acciones: mails,
    cuerpo: `${grilla(grupos, marcado)}${notaMas(grupos.length, n, hoja)}`,
  });
}

/** 2. «Error»: letra, tipo, importe, CUIT y repetidos en una sola tabla de pares. */
function bloqueError(items: readonly Advertencia[], marcado: Marcado): string {
  const errores = items.filter((e) => CLASE_ERROR[e.tipo]);
  if (!errores.length) return '';
  const grupos = errores
    .flatMap((e) => gruposConCambio(e, marcado.ejecucionId))
    .sort((a, b) => ORDEN_ERROR.indexOf(a.clase!) - ORDEN_ERROR.indexOf(b.clase!));
  const n = contarBloques(errores).error;
  const porClase = ORDEN_ERROR.map((c) => [c, contarBloques(errores.filter((e) => CLASE_ERROR[e.tipo] === c)).error] as const).filter(([, k]) => k > 0);
  const pills =
    porClase.length > 1
      ? `<div class="ve-pills" role="group" aria-label="Filtrar errores">
          <button type="button" class="ve-pill" data-pill="" aria-pressed="true">Todos (${n})</button>
          ${porClase.map(([c, k]) => `<button type="button" class="ve-pill" data-pill="${c}" aria-pressed="false">${NOMBRE_ERROR[c]} (${k})</button>`).join('')}
        </div>`
      : '';
  const conAplicar = marcado.conAplicar && grupos.some((g) => g.aplicar);
  return bloque({
    clase: 've-mal ve-bloque',
    atributos: 'data-bloque="error"',
    insignia: 'Error',
    titulo: 'Comprobantes con diferencias en Xubio',
    n,
    metas: metaOperacion(errores),
    queHacer: conAplicar
      ? 'Tildá los que querés corregir con el dato de ARCA y tocá «Aplicar cambios»: se corrige el Libro IVA, se vuelve a cruzar y queda un Excel nuevo.'
      : 'Corregilos en Xubio con el dato de ARCA.',
    filtros: pills,
    acciones: conAplicar
      ? `<span class="ve-aplicar-estado" data-aplicar-cuenta aria-live="polite"></span><button type="button" class="ve-boton ve-boton-chico" data-aplicar-btn${marcado.canEdit ? '' : ` disabled title="${BLOQUEADO}"`}>Aplicar cambios</button>`
      : '',
    cuerpo: `${grilla(grupos, marcado)}${notaMas(grupos.length, n, 'Libro Iva')}`,
  });
}

/** Lo que no es un comprobante (ARCA vacío, un paso que falló…): una tarjeta suelta, arriba. */
/** Las columnas que forman el Imp. Total: neto e IVA de cada alícuota («Neto
 * gravado 21%», «IVA 21%»…) o los totales, más no gravado, exento y otros tributos. */

/**
 * «Las columnas no suman el total»: cada factura de ARCA con el neto y el IVA
 * de cada alícuota que usa, el no gravado, el exento y los otros tributos, el Imp.
 * Total, la diferencia (lo que ARCA no discrimina) y cómo quedó en Xubio.
 */
function grillaSuma(e: Advertencia): string {
  const filas = (e.comprobantes as FilaConError[]).filter((f) => 'fila' in f);
  if (!filas.length) return '';
  const partes = filas[0].fila.map((c) => c.columna).filter((c) => COLUMNA_QUE_SUMA.test(c.trim()));
  const cab = ['Fecha', 'Comprobante', 'Razón social', ...partes, 'Imp. Total', 'Diferencia', 'En Xubio']
    .map((c, i) => `<th${i >= 3 ? ' class="num"' : ''}>${esc(c)}</th>`)
    .join('');
  const cuerpo = filas
    .map((f) => {
      const d = normalizar(f.fila);
      const v: Record<string, CeldaVista['valor']> = {};
      for (const c of f.fila) v[c.columna] = c.valor;
      const enXubio = v['Total Xubio'];
      const bienEnXubio = typeof enXubio === 'number' && typeof d.Total === 'number' && Math.abs(Math.abs(enXubio) - Math.abs(d.Total)) <= 1;
      const xubio = enXubio === null || enXubio === undefined ? '<td class="num">No está</td>' : `<td class="num${bienEnXubio ? ' marca ok' : ' marca error'}">${esc(importe(enXubio))}</td>`;
      // Como en el Excel: la alícuota que no usa el comprobante, con «-».
      const columnas = partes.map((p) => `<td class="num">${v[p] ? esc(importe(v[p])) : '-'}</td>`).join('');
      return `<tr><td>${esc(texto(d.Fecha))}</td><td class="comp">${esc(texto(d.Comprobante))}</td><td title="${esc(texto(d.Tipo))} · CUIT ${esc(cuit(d.CUIT))}">${esc(texto(d['Razón social']))}</td>${columnas}<td class="num">${esc(importe(d.Total))}</td><td class="num marca aviso">${esc(importe(v['Diferencia']))}</td>${xubio}</tr>`;
    })
    .join('');
  return `<div class="ve-grilla"><table class="ve-suma"><thead><tr>${cab}</tr></thead><tbody>${cuerpo}</tbody></table></div>`;
}

/** El filtro de estado de una tarjeta suelta: la misma insignia que muestra. */
function verDeSuelta(e: Advertencia): 'error' | 'revisar' {
  return e.tipo === 'total_no_cierra' && e.gravedad !== 'info' ? 'revisar' : 'error';
}

function tarjeta(e: Advertencia, canEdit: boolean): string {
  const clase = e.tipo === 'total_no_cierra' && e.gravedad !== 'info' ? 'aviso' : claseDe(e);
  const n = e.total;
  const { botones, etiquetas } = botonesYEtiquetas(e, canEdit);
  const orden = ordenDe(e);
  return bloque({
    clase: `ve-${clase}`,
    atributos: `data-suelta="${verDeSuelta(e)}"${e.operacion ? ` data-op="${esc(e.operacion)}"` : ''}`,
    insignia: clase === 'grave' ? 'Grave' : clase === 'aviso' ? 'A revisar' : 'Error',
    titulo: esc(e.titulo),
    n,
    metas: `${e.operacion && !e.titulo.includes(e.operacion) ? `<span class="ve-meta">${esc(e.operacion)}</span>` : ''}${etiquetas}`,
    queHacer: orden ? esc(orden.orden) : '',
    acciones: botones,
    cuerpo: `${e.detalle ? `<p class="ve-detalle">${esc(e.detalle)}</p>` : ''}${e.tipo === 'total_no_cierra' ? grillaSuma(e) : grilla([{ filas: filasDe(e) }])}`,
  });
}

function esSuelta(e: Advertencia): boolean {
  return !CLASE_ERROR[e.tipo] && !esFaltante(e) && e.gravedad !== 'info';
}


/** Cuántos errores hay por gravedad. */
export function contarErrores(errores: readonly Advertencia[]): Record<Advertencia['gravedad'], number> {
  const n = { grave: 0, corregir: 0, info: 0 };
  for (const e of errores) n[e.gravedad] = (n[e.gravedad] ?? 0) + 1;
  return n;
}

/**
 * Lo que hay que gestionar en una operación: Error + Subir a Xubio + A revisar, en
 * comprobantes, sin las que el control ya explicó (tiques, extractos, exterior, o ya en «Error»).
 */
export function pendientesDe(errores: readonly Advertencia[], cliente: string, operacion: string, hojas?: HojasExcel): number {
  const n = conteoDe(errores, cliente, operacion, hojas);
  return n.error + n.soloArca + n.soloXubio - n.explicadas;
}

/** Los bloques de un cliente y una operación. */
function conteoDe(errores: readonly Advertencia[], cliente: string, operacion: string, hojas?: HojasExcel): ConteoBloques {
  const clave = claveExcel(cliente, operacion);
  const solo = (h: FaltantesDelExcel | undefined) => (h?.get(clave) ? new Map([[clave, h.get(clave)!]]) : undefined);
  return contarBloques(
    errores.filter((e) => e.cliente === cliente && e.operacion === operacion),
    solo(hojas?.sinLibro),
    solo(hojas?.sinArca),
  );
}

const OPERACIONES: readonly ResumenOperacion['operacion'][] = ['Ventas', 'Compras'];

/** Los números de los filtros de estado (Todos | Error | Subir a Xubio | A revisar). */
type ConteoFiltros = Record<'todos' | 'error' | 'subir' | 'revisar', number>;

/**
 * Los números de los filtros de un cliente (o de todos, con `null`). Las sueltas (un
 * paso que falló, ARCA vacío…) cuentan donde se ven: los errores graves en «Error»,
 * «Las columnas no suman» en «A revisar». Así «Todos» es la suma de los otros tres.
 */
function conteoCliente(errores: readonly Advertencia[], hojas: HojasExcel | undefined, cliente: string | null): ConteoFiltros {
  const delCliente = (c: string) => !cliente || c === cliente;
  const hoja = (h: FaltantesDelExcel | undefined) => h && new Map([...h].filter(([clave]) => delCliente(clave.slice(0, clave.lastIndexOf('|')))));
  const propios = errores.filter((e) => delCliente(e.cliente));
  const n = contarBloques(propios, hoja(hojas?.sinLibro), hoja(hojas?.sinArca));
  const sueltas = propios.filter(esSuelta);
  const error = n.error + sueltas.filter((e) => verDeSuelta(e) === 'error').length;
  const revisar = n.soloXubio + sueltas.filter((e) => verDeSuelta(e) === 'revisar').length;
  return { todos: error + n.soloArca + revisar, error, subir: n.soloArca, revisar };
}

/** «ARCA 52 · Libro IVA Ventas 51 · diferencia 1»: para ver enseguida si no trajeron lo mismo. */
export function textoCantidades(r: ResumenOperacion): string {
  const fuera = r.fuera_de_arca ?? 0;
  const libro = `ARCA <b>${cantidadAr(r.arca)}</b> · ${libroDe([r.operacion])} <b>${cantidadAr(r.xubio)}</b>${fuera ? ` (${fuera} no ${fuera === 1 ? 'va' : 'van'} en ARCA: tiques y extractos)` : ''}`;
  // Sin ese dato (controles viejos) la diferencia incluiría los tiques: no se muestra.
  if (r.fuera_de_arca === undefined) return libro;
  const diferencia = Math.abs(r.arca - (r.xubio - fuera));
  return `${libro} · ${diferencia ? `<b>diferencia ${diferencia}</b>` : 'misma cantidad'}`;
}

/**
 * El resumen: una fila por cliente con cuánto hay que gestionar (Ventas y Compras
 * juntos) y, al lado, cuánto coincide en cada operación que se corrió.
 * `interactivo`: la fila filtra la lista de abajo a ese cliente. Con un solo cliente no
 * se repite el nombre: ya está debajo del título.
 */
function bloqueResumen(
  resumenes: readonly ResumenOperacion[],
  clientes: readonly string[],
  errores: readonly Advertencia[],
  hojas?: HojasExcel,
  interactivo = false,
): string {
  if (!resumenes.length) return '';
  // Un cliente con hallazgos pero sin resumen (falló antes de cruzar) también tiene tarjeta.
  const porCliente = new Map<string, ResumenOperacion[]>();
  for (const r of resumenes) porCliente.set(r.cliente, [...(porCliente.get(r.cliente) ?? []), r]);
  for (const c of clientes) if (!porCliente.has(c)) porCliente.set(c, []);
  const tarjetas = [...porCliente]
    .map(([cliente, ops]) => {
      const modulos = OPERACIONES.flatMap((op) => ops.filter((r) => r.operacion === op)).map((r) => {
        const pendientes = pendientesDe(errores, cliente, r.operacion, hojas);
        return {
          pendientes,
          html: `<span class="ve-kpi-mod${pendientes ? ' ve-kpi-mod-mal' : ''}">
            <span class="ve-kpi-mod-cab"><span class="ve-kpi-op">${esc(r.operacion)}</span><span class="ve-kpi-mod-estado">${pendientes ? `${pendientes} a gestionar` : '✓ Al día'}</span></span>
            <span class="ve-kpi-num"><b>${r.coinciden}</b> de ${r.arca} comprobantes de ARCA coinciden con Xubio</span>
            <span class="ve-kpi-cant" title="Cuántos comprobantes trajo cada uno en el período">${textoCantidades(r)}</span>
          </span>`,
        };
      });
      // Los graves sueltos (un paso que falló…) también son pendientes.
      const sueltas = errores.filter((e) => e.cliente === cliente && esSuelta(e)).length;
      const pendientes = modulos.reduce((s, m) => s + m.pendientes, sueltas);
      const ok = pendientes === 0;
      const filtro = interactivo
        ? ` data-tarjeta="${esc(cliente)}" role="button" tabindex="0" aria-pressed="false" title="Ver los hallazgos de ${esc(cliente)}"`
        : '';
      const cuerpo = modulos.length ? modulos.map((m) => m.html).join('') : '<span class="ve-kpi-num">Sin resultado del cruce</span>';
      return `<li class="ve-kpi ${ok ? 've-kpi-ok' : 've-kpi-mal'}"${filtro}>
        <span class="ve-kpi-cab"${porCliente.size === 1 ? ' hidden' : ''}><span class="ve-kpi-nombre" title="${esc(cliente)}">${esc(cliente)}</span><span class="ve-kpi-estado">${ok ? '✓ Sin pendientes' : `${pendientes} a gestionar`}</span></span>
        <span class="ve-kpi-mods">${cuerpo}</span>
      </li>`;
    })
    .join('');
  return `<ul class="ve-kpis" aria-label="Resumen por cliente">${tarjetas}</ul>`;
}

/**
 * La barra de filtros por estado (Todos | Error | Subir a Xubio | A revisar). Los
 * números y qué se ve los ajusta la ventana al abrir y con cada clic.
 */
function filtrosGlobales(n: ConteoFiltros): string {
  const chips: [string, string, number][] = [
    ['', 'Todos', n.todos],
    ['error', 'Error', n.error],
    ['subir', 'Subir a Xubio', n.subir],
    ['revisar', 'A revisar', n.revisar],
  ];
  return `<div class="ve-filtros" role="group" aria-label="Filtrar por estado">${chips
    .map(
      ([id, nombre, k]) =>
        `<button type="button" class="ve-chip${id === 'error' ? ' ve-chip-error' : ''}" data-ver="${id}" aria-pressed="${id === ''}">${nombre} <span class="ve-chip-num">${k}</span></button>`,
    )
    .join('')}</div>`;
}

/** Botones que eligen uno de varios (pills, pestañas, filtros): marca el elegido y avisa. */
function grupoDeBotones(botones: NodeListOf<HTMLButtonElement>, atributo: 'aria-pressed' | 'aria-selected', alElegir: (b: HTMLButtonElement) => void): void {
  for (const b of botones) {
    b.addEventListener('click', (ev) => {
      ev.preventDefault();
      for (const otro of botones) otro.setAttribute(atributo, String(otro === b));
      alElegir(b);
    });
  }
}

/**
 * Abre la ventana de hallazgos. Devuelve la promesa de SweetAlert2 (se resuelve al cerrarla).
 * `canEdit` false (vista Empleado): los botones de resolución quedan deshabilitados y
 * «Volver a correr» pasa a ser una etiqueta (no hay Nuevo control).
 */
export function mostrarVentanaDeErrores(
  errores: readonly Advertencia[],
  resumenes: readonly ResumenOperacion[] = [],
  canEdit = true,
  /** Si viene, las partidas de ARCA no encontradas llevan «Subir a Xubio» (cierra la ventana y sube). */
  alSubirAXubio?: (a: Advertencia) => void,
  /** Para recordar (en este navegador) qué filas se marcaron como cargadas / resueltas. */
  ejecucionId?: string,
  /** Lo que no cruzó, tal como está en los AUX («Subir a Xubio» y «A revisar»). */
  hojas?: HojasExcel,
  /** «Aplicar cambios»: cuántos hay tildados en todo el control y qué hacer al tocarlo (cierra la ventana). */
  aplicar?: { contar: () => number; alAplicar: () => void },
  /** Mails de los clientes y período, para «Consultar al cliente». */
  ctx: ContextoVentana = { emails: {}, periodo: '' },
  /** Abrir con un cliente ya elegido (por ejemplo, desde su fila). */
  clienteInicial?: string,
) {
  contexto = ctx;
  mailsArmados.clear();
  adjuntos.clear();
  const hechas = leerHechas(ejecucionId);
  destildarLiquidaciones(errores, ejecucionId);
  const graves = contarErrores(errores).grave;
  const ordenados = ordenarHallazgos(errores);
  const porCliente = new Map<string, Advertencia[]>();
  for (const e of ordenados) porCliente.set(e.cliente, [...(porCliente.get(e.cliente) ?? []), e]);
  // Un cliente sin hallazgos pero con partidas en el Excel también aparece.
  for (const [clave, filas] of [...(hojas?.sinLibro ?? []), ...(hojas?.sinArca ?? [])]) {
    const cliente = clave.slice(0, clave.lastIndexOf('|'));
    if (filas.length && !porCliente.has(cliente)) porCliente.set(cliente, []);
  }
  const unSoloCliente = porCliente.size === 1;
  // «Subir a Xubio» puede venir de un hallazgo armado desde la hoja: se guardan acá.
  const subibles: Advertencia[] = [];
  const registrar = (a: Advertencia) => subibles.push(a) - 1;

  const hayAlgo = errores.length > 0 || porCliente.size > 0;
  // Los números de los filtros: de todos y de cada cliente.
  const conteoTotal = conteoCliente(errores, hojas, null);
  const conteoPorCliente = new Map([...porCliente.keys()].map((c) => [c, conteoCliente(errores, hojas, c)] as const));
  // Con tarjetas, la lista es de a un cliente: no se mezclan empresas. Sin tarjetas
  // (la ventana de un solo hallazgo) se ve todo lo que vino.
  const conTarjetas = hayAlgo && resumenes.length > 0;
  // Con un solo cliente no hay nada que elegir: ni filas para tocar ni «Ver otro cliente».
  const conEleccion = conTarjetas && new Set([...porCliente.keys(), ...resumenes.map((r) => r.cliente)]).size > 1;
  const barra =
    hayAlgo && conteoTotal.todos > 0
      ? `<div class="ve-barra">${filtrosGlobales(conteoTotal)}${
          conEleccion
            ? '<span class="ve-filtro-tarjeta" data-filtro-tarjeta hidden><b data-filtro-nombre></b><button type="button" class="ve-limpiar" data-limpiar>← Ver otro cliente</button></span>'
            : ''
        }</div>`
      : '';
  const guia = conTarjetas ? '<p class="ve-guia" data-guia>Seleccioná un cliente arriba para ver el detalle de sus hallazgos.</p>' : '';
  const vacio = '<p class="ve-guia" data-sin-hallazgos hidden>Este cliente no tiene hallazgos.</p>';
  // Elegido de entrada: el que pidieron, o el único que hay.
  const elegidoAlAbrir = clienteInicial && porCliente.has(clienteInicial) ? clienteInicial : porCliente.size === 1 ? [...porCliente.keys()][0] : null;
  // Debajo del título: de quién y de qué período (con un solo cliente, su nombre).
  const sub = [unSoloCliente ? [...porCliente.keys()][0] : porCliente.size ? `${porCliente.size} clientes` : '', ctx.periodo && `Período ${ctx.periodo}`]
    .filter(Boolean)
    .map((t) => esc(t))
    .join(' · ');
  const lista = [...porCliente.entries()]
    .map(
      ([cliente, items]) => {
        const marcado: Marcado = { canEdit, hechas, ejecucionId, cliente, conAplicar: !!aplicar };
        // En el mismo orden que los filtros: Error, Subir a Xubio, A revisar.
        const sueltas = (ver: string) => items.filter((e) => esSuelta(e) && verDeSuelta(e) === ver).map((e) => tarjeta(e, canEdit)).join('');
        return `<section class="ve-grupo" data-cliente="${esc(cliente)}">
        ${unSoloCliente ? '' : `<p class="ve-cliente">${esc(cliente)}</p>`}
        ${canEdit ? lineaMails(ctx) : ''}
        ${sueltas('error')}
        ${bloqueError(items, marcado)}
        ${bloqueSubir(items, cliente, excelDelCliente(hojas?.sinLibro, cliente), canEdit, registrar, !!alSubirAXubio, marcado)}
        ${sueltas('revisar')}
        ${bloqueRevisar(items, cliente, excelDelCliente(hojas?.sinArca, cliente), marcado)}
      </section>`;
      },
    )
    .join('');

  // Todos los clientes de la ventana sin Xubio (MATERIALES): se habla de su Libro IVA.
  const textos = porCliente.size && ctx.libroPropio && [...porCliente.keys()].every(ctx.libroPropio) ? sinXubio : (t: string) => t;
  let sacarTooltipIva = () => {};
  return Swal.fire({
    title: hayAlgo ? 'Hallazgos del control' : 'Control sin hallazgos',
    willClose: () => sacarTooltipIva(),
    html: textos(`${ESTILOS}
      <div class="ve">
        ${
          sub || (hayAlgo && ctx.descargarHallazgos)
            ? `<div class="ve-cabeza">${sub ? `<p class="ve-sub">${sub}</p>` : '<span></span>'}${
                errores.length && ctx.descargarHallazgos
                  ? '<button type="button" class="ve-limpiar ve-descargar" data-descargar-hallazgos title="Baja los hallazgos en un Excel para guardarlos como registro">⬇ Descargar hallazgos (Excel)</button>'
                  : ''
              }</div>`
            : ''
        }
        ${
          graves
            ? `<div class="ve-grave-aviso" role="alert"><span class="ve-grave-icono" aria-hidden="true">!</span><span><strong>El control terminó con ${graves === 1 ? 'un error grave' : `${graves} errores graves`}.</strong> Hasta corregirlo, el resultado no es confiable.</span></div>`
            : ''
        }
        ${bloqueResumen(resumenes, [...porCliente.keys()], errores, hojas, conEleccion)}
        ${guia}
        ${barra}
        ${vacio}
        ${lista}
      </div>`),
    width: 'min(1480px, 94vw)',
    customClass: { popup: 've-popup' },
    confirmButtonText: 'Cerrar',
    showCloseButton: true,
    closeButtonAriaLabel: 'Cerrar los hallazgos',
    confirmButtonColor: '#2563eb',
    focusConfirm: true,
    didOpen: (popup) => {
      sacarTooltipIva = instalarTooltipIva(popup);
      for (const b of popup.querySelectorAll('[data-gmail]')) {
        b.addEventListener('click', (ev) => {
          ev.preventDefault();
          Swal.close();
          contexto.configurarGmail?.();
        });
      }
      // «Subir a Xubio»: cierra la ventana y sube.
      for (const b of popup.querySelectorAll<HTMLButtonElement>('button[data-subir]')) {
        b.addEventListener('click', (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
          const a = subibles[Number(b.dataset['subir'])];
          Swal.close();
          if (a && alSubirAXubio) alSubirAXubio(a);
        });
      }
      // Filtros: el cliente (tarjeta del resumen) y el estado, combinados. Con tarjetas
      // y ninguna elegida no se ve la lista: solo la guía para elegir un cliente.
      const filtro: { cliente: string | null; ver: string } = { cliente: elegidoAlAbrir, ver: '' };
      const chips = popup.querySelectorAll<HTMLButtonElement>('button[data-ver]');
      const tarjetas = popup.querySelectorAll<HTMLElement>('[data-tarjeta]');
      const conteoActual = () => (filtro.cliente && conteoPorCliente.get(filtro.cliente)) || conteoTotal;
      /** Si hay errores en lo que se ve, «Error» va primero: se elige solo. */
      const priorizarError = () => {
        if (conteoActual().error > 0) filtro.ver = 'error';
      };
      const filtrar = () => {
        // Estado: «Error» desaparece en 0; los otros se deshabilitan.
        const n = conteoActual();
        for (const chip of chips) {
          const id = chip.dataset['ver'] ?? '';
          const k = n[(id || 'todos') as keyof ConteoFiltros] ?? 0;
          const num = chip.querySelector('.ve-chip-num');
          if (num) num.textContent = String(k);
          chip.disabled = !!id && !k;
          if (id === 'error') chip.hidden = !k;
        }
        if (filtro.ver && !n[filtro.ver as keyof ConteoFiltros]) filtro.ver = '';
        for (const chip of chips) chip.setAttribute('aria-pressed', String((chip.dataset['ver'] ?? '') === filtro.ver));
        const { cliente, ver } = filtro;
        const esperando = conTarjetas && !cliente;
        const guiaEl = popup.querySelector<HTMLElement>('[data-guia]');
        if (guiaEl) guiaEl.hidden = !esperando;
        const barraEl = popup.querySelector<HTMLElement>('.ve-barra');
        if (barraEl) barraEl.hidden = esperando;
        const sinHallazgos = popup.querySelector<HTMLElement>('[data-sin-hallazgos]');
        if (sinHallazgos) sinHallazgos.hidden = !cliente || !!conteoPorCliente.get(cliente)?.todos;
        // Tarjetas: la elegida resaltada, las otras atenuadas por igual (en reposo, todas normales).
        for (const t of tarjetas) t.setAttribute('aria-pressed', String(t.dataset['tarjeta'] === cliente));
        popup.querySelector('.ve-kpis')?.toggleAttribute('data-filtrando', !!cliente);
        const aviso = popup.querySelector<HTMLElement>('[data-filtro-tarjeta]');
        if (aviso) {
          aviso.hidden = !cliente;
          const nombre = aviso.querySelector('[data-filtro-nombre]');
          if (nombre) nombre.textContent = cliente ?? '';
        }
        for (const d of popup.querySelectorAll<HTMLElement>('.ve-grupo > details')) {
          d.hidden = !!ver && (d.dataset['bloque'] ?? d.dataset['suelta']) !== ver;
        }
        for (const grupo of popup.querySelectorAll<HTMLElement>('.ve-grupo')) {
          grupo.hidden =
            esperando || (!!cliente && grupo.dataset['cliente'] !== cliente) || (!!ver && !grupo.querySelector(':scope > details:not([hidden])'));
        }
      };
      grupoDeBotones(chips, 'aria-pressed', (b) => {
        filtro.ver = b.dataset['ver'] ?? '';
        filtrar();
      });
      const alternarTarjeta = (t: HTMLElement) => {
        filtro.cliente = filtro.cliente === t.dataset['tarjeta'] ? null : (t.dataset['tarjeta'] ?? null);
        if (filtro.cliente) priorizarError();
        filtrar();
      };
      for (const t of tarjetas) {
        t.addEventListener('click', () => alternarTarjeta(t));
        t.addEventListener('keydown', (ev) => {
          if (ev.key !== 'Enter' && ev.key !== ' ') return;
          ev.preventDefault();
          alternarTarjeta(t);
        });
      }
      popup.querySelector('[data-limpiar]')?.addEventListener('click', (ev) => {
        ev.preventDefault();
        filtro.cliente = null;
        filtrar();
      });
      // «Descargar hallazgos»: del cliente elegido arriba, o de todos.
      const botonDescargar = popup.querySelector<HTMLButtonElement>('[data-descargar-hallazgos]');
      const textoDescargar = () => {
        if (botonDescargar) botonDescargar.textContent = filtro.cliente || unSoloCliente ? '⬇ Descargar hallazgos (Excel)' : '⬇ Descargar hallazgos de todos (Excel)';
      };
      botonDescargar?.addEventListener('click', async (ev) => {
        ev.preventDefault();
        if (!contexto.descargarHallazgos) return;
        botonDescargar.disabled = true;
        try {
          await contexto.descargarHallazgos(filtro.cliente);
          avisoMail('Se descargó el Excel con los hallazgos.');
        } catch {
          avisoMail('No se pudo descargar el Excel de los hallazgos.', 'error');
        } finally {
          botonDescargar.disabled = false;
        }
      });
      for (const t of tarjetas) t.addEventListener('click', textoDescargar);
      popup.querySelector('[data-limpiar]')?.addEventListener('click', textoDescargar);
      textoDescargar();
      // Al abrir: si hay errores en lo que se ve, se empieza por ellos.
      if (!conTarjetas || filtro.cliente) priorizarError();
      filtrar();
      // Pills del bloque «Error»: Letra / Tipo / Importe…
      for (const pills of popup.querySelectorAll<HTMLElement>('.ve-pills')) {
        const bloque = pills.closest('.ve-bloque');
        grupoDeBotones(pills.querySelectorAll<HTMLButtonElement>('button[data-pill]'), 'aria-pressed', (b) => {
          const clase = b.dataset['pill'];
          for (const par of bloque?.querySelectorAll<HTMLElement>('tbody.ve-par') ?? []) par.hidden = !!clase && par.dataset['clase'] !== clase;
        });
      }
      // «A revisar» con Ventas y Compras: «Todos» (al abrir) o una operación, cada uno con su botón de mail.
      for (const pills of popup.querySelectorAll<HTMLElement>('[data-pills-op]')) {
        const bloque = pills.closest('.ve-bloque');
        const mostrar = (op: string) => {
          for (const t of bloque?.querySelectorAll<HTMLElement>('tbody[data-op]') ?? []) t.hidden = !!op && t.dataset['op'] !== op;
          for (const m of bloque?.querySelectorAll<HTMLElement>('[data-op-mail]') ?? []) m.hidden = m.dataset['opMail'] !== op;
        };
        const botones = pills.querySelectorAll<HTMLButtonElement>('button[data-op-pill]');
        grupoDeBotones(botones, 'aria-pressed', (b) => mostrar(b.dataset['opPill'] ?? ''));
      }
      // Tilde «cargado / resuelto» (solo Acceso Total; el empleado lo ve deshabilitado).
      const marcadas = new Set(hechas);
      for (const caja of popup.querySelectorAll<HTMLInputElement>('input[data-hecho]')) {
        caja.addEventListener('change', () => {
          if (!canEdit) return;
          const clave = caja.dataset['hecho']!;
          if (caja.checked) marcadas.add(clave);
          else marcadas.delete(clave);
          caja.closest('tbody')?.classList.toggle('ve-hecha', caja.checked);
          guardarHechas(ejecucionId, marcadas);
        });
      }
      // Qué se sube: checkbox por fila en «Subir a Xubio» y «Usar dato ARCA / Mantener
      // Xubio» en «Error» (si el par está en «Subir a Xubio», son la misma elección).
      const grupoDe = (el: Element) => el.closest<HTMLElement>('.ve-grupo');
      const sincronizar = (grupo: HTMLElement | null) => {
        if (!grupo) return;
        const cajas = [...grupo.querySelectorAll<HTMLInputElement>('input[data-incluir]')];
        for (const c of cajas) c.closest('tbody')?.classList.toggle('ve-excluida', !c.checked);
        const tildadas = cajas.filter((c) => c.checked).length;
        const cuenta = grupo.querySelector('[data-cuenta]');
        if (cuenta) cuenta.textContent = `${tildadas} de ${cajas.length} para subir`;
        for (const tabla of grupo.querySelectorAll<HTMLTableElement>('table')) actualizarTotales(tabla);
        const todas = grupo.querySelector<HTMLInputElement>('input[data-incluir-todas]');
        if (todas) {
          todas.checked = tildadas === cajas.length;
          todas.indeterminate = tildadas > 0 && tildadas < cajas.length;
        }
        if (canEdit) {
          for (const b of grupo.querySelectorAll<HTMLButtonElement>('button[data-subir-op]')) {
            b.disabled = !cajas.some((c) => c.checked && c.dataset['op'] === b.dataset['subirOp']);
          }
        }
      };
      const tildar = (caja: HTMLInputElement) => {
        const cliente = grupoDe(caja)?.dataset['cliente'] ?? '';
        incluir(ejecucionId, cliente, caja.dataset['op'] ?? '', caja.dataset['fila'] ?? '', caja.checked);
      };
      for (const caja of popup.querySelectorAll<HTMLInputElement>('input[data-incluir]')) {
        caja.addEventListener('change', () => {
          if (!canEdit) return;
          tildar(caja);
          sincronizar(grupoDe(caja));
          if (caja.checked && caja.hasAttribute('data-liquidacion')) {
            avisoMail(`Ojo: es una liquidación bancaria, ${POR_QUE_LIQUIDACION}.`, 'error');
          } else if (caja.checked && caja.hasAttribute('data-sin-extracto')) {
            avisoMail(`Ojo: es una liquidación bancaria, ${POR_QUE_SIN_EXTRACTO}.`, 'error');
          }
        });
      }
      for (const todas of popup.querySelectorAll<HTMLInputElement>('input[data-incluir-todas]')) {
        todas.addEventListener('change', () => {
          if (!canEdit) return;
          for (const caja of todas.closest('table')?.querySelectorAll<HTMLInputElement>('input[data-incluir]') ?? []) {
            caja.checked = todas.checked;
            tildar(caja);
          }
          sincronizar(grupoDe(todas));
          const liq = todas.closest('table')?.querySelectorAll('input[data-liquidacion]').length ?? 0;
          if (todas.checked && liq) {
            avisoMail(`Ojo: tildaste ${liq === 1 ? 'una liquidación bancaria' : `${liq} liquidaciones bancarias`}: ${POR_QUE_LIQUIDACION}.`, 'error');
          } else if (todas.checked && todas.closest('table')?.querySelector('input[data-sin-extracto]')) {
            avisoMail(`Ojo: tildaste liquidaciones bancarias: ${POR_QUE_SIN_EXTRACTO}.`, 'error');
          }
        });
      }
      // «Aplicar cambios»: tildar solo elige; el cambio lo hace el servidor al tocar el botón.
      const contarAplicar = () => {
        const n = aplicar?.contar() ?? 0;
        for (const cuenta of popup.querySelectorAll('[data-aplicar-cuenta]')) {
          cuenta.textContent = n ? `${n} ${n === 1 ? 'tildado' : 'tildados'}` : 'Ninguno tildado';
        }
        for (const b of popup.querySelectorAll<HTMLButtonElement>('button[data-aplicar-btn]')) {
          b.textContent = n ? `Aplicar cambios (${n})` : 'Aplicar cambios';
          if (canEdit) b.disabled = !n;
        }
        for (const tabla of popup.querySelectorAll('table')) {
          const cajas = [...tabla.querySelectorAll<HTMLInputElement>('input[data-aplicar]')];
          const todos = tabla.querySelector<HTMLInputElement>('input[data-aplicar-todos]');
          if (!todos || !cajas.length) continue;
          const k = cajas.filter((c) => c.checked).length;
          todos.checked = k === cajas.length;
          todos.indeterminate = k > 0 && k < cajas.length;
        }
      };
      const elegir = (cajas: HTMLInputElement[], si: boolean) => {
        elegirParaAplicar(ejecucionId, cajas.map((c) => c.dataset['aplicar'] ?? ''), si);
        for (const c of cajas) {
          c.checked = si;
          c.closest('tbody')?.classList.toggle('ve-elegido', si);
        }
        contarAplicar();
      };
      for (const caja of popup.querySelectorAll<HTMLInputElement>('input[data-aplicar]')) {
        caja.addEventListener('change', () => {
          if (canEdit) elegir([caja], caja.checked);
        });
      }
      for (const todos of popup.querySelectorAll<HTMLInputElement>('input[data-aplicar-todos]')) {
        todos.addEventListener('change', () => {
          if (canEdit) elegir([...(todos.closest('table')?.querySelectorAll<HTMLInputElement>('input[data-aplicar]') ?? [])], todos.checked);
        });
      }
      for (const b of popup.querySelectorAll<HTMLButtonElement>('button[data-aplicar-btn]')) {
        b.addEventListener('click', (ev) => {
          ev.preventDefault();
          if (!canEdit || !aplicar?.contar()) return;
          Swal.close();
          aplicar.alAplicar();
        });
      }
      contarAplicar();
      for (const grupo of popup.querySelectorAll<HTMLElement>('.ve-grupo')) sincronizar(grupo);
      // «Consultar al cliente»: el mail con la tabla queda copiado mientras se abre Gmail.
      // La opción manual (`copiarSinAbrir`) hace lo mismo pero sin abrir Gmail.
      popup.addEventListener('click', (ev) => {
        const boton = (ev.target as HTMLElement).closest<HTMLElement>('a[data-mail], button[data-mail-copiar]');
        const id = boton?.dataset['mail'] ?? boton?.dataset['mailCopiar'] ?? '';
        const m = boton ? mailsArmados.get(id) : undefined;
        if (!boton || !m) return;
        ev.preventDefault();
        const adjunto = adjuntos.get(id);
        const aBorradores = contexto.guardarBorrador;
        if (aBorradores && !boton.dataset['mailCopiar']) {
          void guardarEnBorradores(m, boton, () => aBorradores(m, adjunto));
          return;
        }
        if (contexto.conectarYGuardar && !boton.dataset['mailCopiar']) {
          Swal.close();
          contexto.conectarYGuardar(m, adjunto);
          return;
        }
        const descargar = adjunto && contexto.descargarExcelFaltantes;
        const avisoAdjunto = descargar ? ' El Excel de las partidas se descargó: adjuntalo al mail.' : '';
        if (boton.dataset['mailCopiar']) void copiarSinAbrir(m, avisoAdjunto);
        else void abrirMail(m, contexto.pegarEnGmail, avisoAdjunto);
        if (descargar) {
          descargar(adjunto.cliente, adjunto.operacion).catch(() =>
            avisoMail('No se pudo descargar el Excel de las partidas para adjuntar.', 'error'),
          );
        }
      });
      // «Todo en un solo mail»: con más de un mail en el cliente, todos juntos en uno.
      for (const grupo of popup.querySelectorAll<HTMLElement>('.ve-grupo')) {
        const linea = grupo.querySelector<HTMLElement>('[data-mails]');
        const boton = linea?.querySelector<HTMLButtonElement>('button[data-mail-todos-btn]');
        if (!linea || !boton) continue;
        boton.hidden = mailsDelGrupo(grupo).length < 2;
        linea.hidden = !grupo.querySelector('a[data-mail]') || (boton.hidden && !contexto.configurarGmail);
        boton.addEventListener('click', (ev) => {
          ev.preventDefault();
          const mails = mailsDelGrupo(grupo)
            .map((a) => mailsArmados.get(a.dataset['mail'] ?? ''))
            .filter((m): m is MailArmado => !!m);
          const m = unirMails(mails, contexto);
          const aBorradores = contexto.guardarBorrador;
          if (m && aBorradores) void guardarEnBorradores(m, boton, () => aBorradores(m));
          else if (m && contexto.conectarYGuardar) {
            Swal.close();
            contexto.conectarYGuardar(m);
          } else if (m) void abrirMail(m, contexto.pegarEnGmail, ` Van ${mails.length} avisos en un solo mail.`);
        });
      }
      // Copia rápida: clic en el comprobante o la CUIT.
      popup.addEventListener('click', (ev) => {
        const celda = (ev.target as HTMLElement).closest<HTMLElement>('[data-copiar]');
        if (!celda) return;
        void navigator.clipboard
          ?.writeText(celda.dataset['copiar'] ?? '')
          .then(() => {
            celda.classList.add('ve-copiado');
            setTimeout(() => celda.classList.remove('ve-copiado'), 900);
          })
          .catch(() => undefined);
      });
    },
    // Sin animación: si la pestaña está atrás (mirando el Chrome del bot), el
    // navegador congela las animaciones y la ventana quedaba transparente.
    showClass: { popup: '', backdrop: 'swal2-backdrop-show', icon: '' },
    hideClass: { popup: '', backdrop: '', icon: '' },
  });
}
