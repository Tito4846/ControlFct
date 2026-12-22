/**
 * «Conversor De Facturas»: lo que no es pantalla (números, campos, verificaciones).
 * Las cuentas de verdad (qué está mal y qué sugerir) las hace el backend:
 * backend/app/extraccion/a_excel.py → `verificar`.
 */
import { importeAr } from '../../core/formato';
import { AlicuotaIva, ItemLeido, TributoLeido, LecturaExcel, NivelVerificacion, Verificacion } from '../../core/models';
import { cuitValido } from '../convertir/comprobantes';

/** Lo que se acepta subir (lo mismo que `FORMATOS` en a_excel.py). */
export const FORMATOS_A_EXCEL = /\.(xlsx|xlsm|xls|csv|txt|pdf|jpe?g|png|webp|bmp|tiff?)$/i;
export const ACEPTA = '.xlsx,.xlsm,.xls,.csv,.txt,.pdf,.jpg,.jpeg,.png,.webp,.bmp,.tif,.tiff';

/**
 * El encabezado, en una grilla de 6 columnas (`ancho`: cuántas ocupa). Fila 1:
 * emisor, su CUIT, receptor, su CUIT; fila 2: tipo, número y fecha. Sin CAE: los
 * tiques de controlador fiscal no lo llevan.
 */
export const CAMPOS_ENCABEZADO: { id: string; etiqueta: string; ancho: number; ayuda?: string }[] = [
  { id: 'emisor', etiqueta: 'Emisor', ancho: 2 },
  { id: 'emisor_cuit', etiqueta: 'CUIT del emisor', ancho: 1 },
  { id: 'receptor', etiqueta: 'Receptor', ancho: 2 },
  { id: 'receptor_cuit', etiqueta: 'CUIT del receptor', ancho: 1 },
  { id: 'tipo', etiqueta: 'Tipo de comprobante', ancho: 2 },
  { id: 'numero', etiqueta: 'Número', ancho: 2, ayuda: '00001-00000001' },
  { id: 'fecha', etiqueta: 'Fecha', ancho: 2, ayuda: 'DD/MM/AAAA' },
  { id: 'vencimiento', etiqueta: 'Vencimiento', ancho: 2, ayuda: 'DD/MM/AAAA' },
  { id: 'rubro', etiqueta: 'Rubro del emisor', ancho: 4, ayuda: 'Sale de la actividad impresa en la factura' },
];

/** Las 9 opciones literales de la columna TIPO de Xubio (lo mismo que tipos_xubio.py). */
export const TIPOS_XUBIO = [
  'Factura', 'Nota de Débito', 'Nota de Crédito', 'Otros Comprobantes', 'Recibo', 'Tique',
  'Extracto Bancario', 'Despacho de Importación', 'Liquidación',
] as const;
/** Sin IVA discriminado, estos van sin IVA y sin exigir alícuotas. */
export const TIPOS_SIN_IVA_SI_NO_DISCRIMINA = ['Tique', 'Extracto Bancario', 'Recibo'];

/** El tipo de Xubio de la lectura: el elegido si es uno de los 9; si no, «Factura». */
export function tipoXubio(l: LecturaExcel | null | undefined): string {
  const t = l?.encabezado['tipo_xubio'] ?? '';
  return (TIPOS_XUBIO as readonly string[]).includes(t) ? t : 'Factura';
}

/** Es una nota de crédito (por el tipo de Xubio o, si no se eligió, por el tipo leído). */
export function esNotaCredito(l: LecturaExcel | null | undefined): boolean {
  if (!l) return false;
  return l.encabezado['tipo_xubio'] ? tipoXubio(l) === 'Nota de Crédito' : /cr[eé]dito/i.test(l.encabezado['tipo'] ?? '');
}

/** Nota de crédito: todos los importes en positivo (Xubio invierte el movimiento por el TIPO). */
export function enPositivo(l: LecturaExcel): LecturaExcel {
  const abs = (v: number | null | undefined) => (typeof v === 'number' ? Math.abs(v) : v);
  return {
    ...l,
    totales: Object.fromEntries(Object.entries(l.totales).map(([k, v]) => [k, abs(v) ?? null])),
    items: l.items.map((it) => ({ ...it, cantidad: abs(it.cantidad) ?? null, precio: abs(it.precio) ?? null, importe: abs(it.importe) ?? null, impuestos_internos: abs(it.impuestos_internos) })),
    iva_alicuotas: l.iva_alicuotas.map((x) => ({ ...x, base: abs(x.base) ?? null, importe: abs(x.importe) ?? null })),
    tributos: (l.tributos ?? []).map((x) => ({ ...x, base: abs(x.base) ?? null, importe: abs(x.importe) ?? null })),
  };
}

/** Bases y totales (el IVA va aparte, por alícuota). */
export const CAMPOS_TOTALES: { id: string; etiqueta: string }[] = [
  { id: 'neto_gravado', etiqueta: 'Neto gravado' },
  { id: 'no_gravado', etiqueta: 'No gravado' },
  { id: 'exento', etiqueta: 'Exento' },
  { id: 'impuestos_internos', etiqueta: 'Impuestos internos' },
  { id: 'percepcion_iibb', etiqueta: 'Percepción IIBB Bs. As.' },
  { id: 'otros_tributos', etiqueta: 'Otros tributos' },
  { id: 'total', etiqueta: 'Total' },
];

/** Todos los importes de `totales` (para «Usar»). */
const TOTALES = ['neto_gravado', 'no_gravado', 'exento', 'iva', 'impuestos_internos', 'percepcion_iibb', 'otros_tributos', 'total'];

/** Las alícuotas de IVA que se pueden elegir. */
export const ALICUOTAS_IVA = [21, 10.5, 27, 5, 2.5, 0];

const TOLERANCIA = 0.05;

/** «83.974,75», «83974.75», «$ 1.210» o vacío (null). */
export function aNumero(texto: string): number | null {
  let t = texto.replace(/[$\s]/g, '');
  if (!t) return null;
  const negativo = /^-|^\(.*\)$/.test(t);
  t = t.replace(/[()-]/g, '');
  if (t.includes(',') && t.includes('.')) {
    t = t.lastIndexOf(',') > t.lastIndexOf('.') ? t.replace(/\./g, '').replace(',', '.') : t.replace(/,/g, '');
  } else if (t.includes(',')) {
    t = t.replace(',', '.');
  } else if (/^\d{1,3}(\.\d{3})+$/.test(t)) {
    t = t.replace(/\./g, '');
  }
  const n = Number(t);
  return Number.isFinite(n) ? (negativo ? -n : n) : null;
}

/** 83974.75 → «83.974,75». */
export function aTexto(n: number | null | undefined): string {
  return importeAr(n);
}

/** El peor estado de un campo (para pintar el input). */
export function nivelDe(verificaciones: Verificacion[], campo: string): NivelVerificacion | null {
  const del = verificaciones.filter((v) => v.campo === campo);
  if (del.some((v) => v.nivel === 'error')) return 'error';
  if (del.some((v) => v.nivel === 'aviso')) return 'aviso';
  return del.length ? 'ok' : null;
}

export function contar(lectura: LecturaExcel, nivel: NivelVerificacion): number {
  return (lectura.verificaciones ?? []).filter((v) => v.nivel === nivel).length;
}

/** Sin la duda de un campo: una vez que la persona lo corrigió, ya está mirado. */
export function sinDuda(lectura: LecturaExcel, campo: string): LecturaExcel {
  // Lo que el usuario puso a mano deja de figurar como duda o como autocorregido.
  if (!(campo in lectura.dudas) && !(campo in (lectura.corregidos ?? {}))) return lectura;
  const dudas = { ...lectura.dudas };
  const corregidos = { ...lectura.corregidos };
  delete dudas[campo];
  delete corregidos[campo];
  return { ...lectura, dudas, corregidos };
}

/** Aplica la sugerencia de una verificación al campo que corresponde. */
export function usarSugerencia(lectura: LecturaExcel, v: Verificacion): LecturaExcel {
  if (v.sugerencia === null || v.sugerencia === undefined) return lectura;
  if (/^iva_\d+$/.test(v.campo) || TOTALES.includes(v.campo)) return conTotal(lectura, v.campo, Number(v.sugerencia));
  return sinDuda({ ...lectura, encabezado: { ...lectura.encabezado, [v.campo]: String(v.sugerencia) } }, v.campo);
}

const NOMBRE_GRUPO: Record<GrupoTributo, string> = {
  impuestos_internos: 'Impuestos internos',
  percepcion_iibb: 'Percepción IIBB Bs. As.',
  otros_tributos: 'Otros tributos',
};

/**
 * Un importe nuevo donde de verdad cuenta. El IVA, con desglose, se cambia en sus filas;
 * los tributos, con renglones, en sus renglones (si no, el cambio no hacía nada: el
 * total sale de las filas y el «Usar» quedaba ahí).
 */
export function conTotal(lectura: LecturaExcel, campo: string, valor: number | null): LecturaExcel {
  const fila = /^iva_(\d+)$/.exec(campo)?.[1];
  const desglose = lectura.iva_alicuotas ?? [];
  if (valor !== null && (fila !== undefined || campo === 'iva')) {
    const filas = desglose.length ? desglose : [{ alicuota: null, base: lectura.totales['neto_gravado'] ?? null, importe: null }];
    let i = fila !== undefined ? Number(fila) : 0;
    let nuevo = valor;
    if (fila === undefined && filas.length > 1) {
      // El IVA total con varias alícuotas: la diferencia va a la fila que mejor la explica.
      const dif = valor - filas.reduce((s, f) => s + (f.importe ?? 0), 0);
      const lejania = (f: AlicuotaIva) =>
        f.base !== null && f.alicuota !== null ? Math.abs((f.importe ?? 0) + dif - (f.base * f.alicuota) / 100) : Infinity;
      i = filas.reduce((mejor, f, j) => (lejania(f) < lejania(filas[mejor]) ? j : mejor), filas.length - 1);
      nuevo = redondear((filas[i].importe ?? 0) + dif);
    }
    return sinDuda(conDesglose(lectura, filas.map((f, j) => (j === i ? { ...f, importe: nuevo } : f))), campo);
  }
  const renglones = lectura.tributos ?? [];
  if (renglones.length && (campo === 'impuestos_internos' || campo === 'percepcion_iibb' || campo === 'otros_tributos')) {
    const delGrupo = renglones.map((t, j) => (grupoTributo(t) === campo ? j : -1)).filter((j) => j >= 0);
    let filas: TributoLeido[];
    if (!delGrupo.length) {
      filas = valor ? [...renglones, { codigo: '', descripcion: NOMBRE_GRUPO[campo], base: null, importe: valor }] : renglones;
    } else {
      const ultimo = delGrupo[delGrupo.length - 1];
      const resto = delGrupo.slice(0, -1).reduce((s, j) => s + (renglones[j].importe ?? 0), 0);
      filas = renglones.map((t, j) => (j === ultimo ? { ...t, importe: valor === null ? null : redondear(valor - resto) } : t));
    }
    return sinDuda(conTributos(lectura, filas), campo);
  }
  return sinDuda({ ...lectura, totales: { ...lectura.totales, [campo]: valor } }, campo);
}

export function itemVacio(): ItemLeido {
  return { codigo: '', descripcion: '', cantidad: null, precio: null, alicuota: 21, importe: null };
}

export function sumaItems(items: ItemLeido[]): number {
  return Math.round(items.reduce((s, x) => s + (x.importe ?? 0), 0) * 100) / 100;
}

/** El desglose de IVA nuevo, con `totales.iva` igual a su suma. */
export function conDesglose(lectura: LecturaExcel, filas: AlicuotaIva[]): LecturaExcel {
  const iva = filas.length ? redondear(filas.reduce((s, f) => s + (f.importe ?? 0), 0)) : null;
  return sinDuda({ ...lectura, iva_alicuotas: filas, totales: { ...lectura.totales, iva } }, 'iva');
}

type GrupoTributo = 'impuestos_internos' | 'percepcion_iibb' | 'otros_tributos';

/** Las 24 percepciones de IIBB estándar de Xubio (lo mismo que percepciones.py). En una
 *  factura, IIBB siempre es percepción: nunca los conceptos «(Retención)». */
export const PERCEPCIONES_XUBIO = [
  'Ingresos Brutos Buenos Aires (Percepción)', 'Ingresos Brutos CABA (Percepción)', 'Ingresos Brutos Catamarca (Percepción)',
  'Ingresos Brutos Chaco (Percepción)', 'Ingresos Brutos Chubut (Percepción)', 'Ingresos Brutos Córdoba (Percepción)',
  'Ingresos Brutos Corrientes (Percepción)', 'Ingresos Brutos Entre Ríos (Percepción)', 'Ingresos Brutos Formosa (Percepción)',
  'Ingresos Brutos Jujuy (Percepción)', 'Ingresos Brutos La Pampa (Percepción)', 'Ingresos Brutos La Rioja (Percepción)',
  'Ingresos Brutos Mendoza (Percepción)', 'Ingresos Brutos Misiones (Percepción)', 'Ingresos Brutos Neuquén (Percepción)',
  'Ingresos Brutos Río Negro (Percepción)', 'Ingresos Brutos Salta (Percepción)', 'Ingresos Brutos San Juan (Percepción)',
  'Ingresos Brutos San Luis (Percepción)', 'Ingresos Brutos Santa Cruz (Percepción)', 'Ingresos Brutos Santa Fe (Percepción)',
  'Ingresos Brutos Santiago del Estero (Percepción)', 'Ingresos Brutos Tierra del Fuego (Percepción)', 'Ingresos Brutos Tucumán (Percepción)',
] as const;
export const PERCEPCION_BUENOS_AIRES = PERCEPCIONES_XUBIO[0];
/** Los conceptos estándar de Xubio que no son IIBB. */
export const OTROS_CONCEPTOS_XUBIO = ['IVA (Percepción)', 'Ganancias (Percepción)', 'Impuestos Internos'];

function sinTildes(texto: string): string {
  return (texto ?? '').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '');
}

/** La percepción estándar de la provincia que nombra el texto (CABA antes que Buenos Aires), o ''. */
export function provinciaDe(texto: string): string {
  const d = ` ${sinTildes(texto).replace(/[^a-z0-9]+/g, ' ')} `;
  if (/ (?:caba|capital federal|capital|agip|ciudad autonoma|ciudad de buenos aires) /.test(d)) return PERCEPCIONES_XUBIO[1];
  if (/ (?:buenos aires|bs as|bsas|arba|pba) /.test(d)) return PERCEPCION_BUENOS_AIRES;
  return PERCEPCIONES_XUBIO.slice(2).find((p) => d.includes(` ${sinTildes(p).replace(/^ingresos brutos | \(percepcion\)$/g, '')} `)) ?? '';
}

/**
 * Los conceptos estándar de Xubio (las 24 percepciones de IIBB, IVA, Ganancias e Impuestos
 * Internos): las opciones mientras no llega el catálogo de la empresa del backend
 * (/a-excel/xubio/tributos, que suma los nombres literales del cliente).
 */
export function conceptosTributo(): string[] {
  return [...PERCEPCIONES_XUBIO, ...OTROS_CONCEPTOS_XUBIO];
}

/**
 * A qué total va una fila de otros tributos (lo mismo que `grupo_tributo` en
 * a_excel.py): impuestos internos, percepción IIBB Bs. As. o el resto.
 */
export function grupoTributo(t: TributoLeido): GrupoTributo {
  const d = sinTildes(t.descripcion);
  if (/\bimp(?:uestos?|\.)?\s*int(?:ernos?|\.)?\b/.test(d)) return 'impuestos_internos';
  // Una percepción de IIBB con provincia (como la deja el backend): Bs. As. a su total, el resto a otros tributos.
  const prov = provinciaDe(t.descripcion);
  if (prov && /\b(?:perc|iibb|ingresos brutos|ing\.? brutos)/.test(d)) return prov === PERCEPCION_BUENOS_AIRES ? 'percepcion_iibb' : 'otros_tributos';
  if (/\bperc\w*\.?.*\b(?:i[il1t]bb|ii\.?\s*bb|ing(?:resos)?\.?\s*brutos|arba)\b/.test(d) && !/\b(?:caba|ciudad|agip|capital)\b/.test(d)) {
    return 'percepcion_iibb';
  }
  return 'otros_tributos';
}

/**
 * Los otros tributos nuevos. Con filas, cada una suma una sola vez en su total
 * (impuestos internos, percepción IIBB Bs. As. u otros tributos): si no, la
 * percepción contaría dos veces en el total de la factura.
 */
export function conTributos(lectura: LecturaExcel, filas: TributoLeido[]): LecturaExcel {
  const totales = { ...lectura.totales };
  // Con renglones (o si se acaba de borrar el último), los renglones mandan: lo borrado deja de sumar.
  if (filas.length || (lectura.tributos ?? []).length) {
    const grupos = new Map<GrupoTributo, number>();
    for (const f of filas) grupos.set(grupoTributo(f), (grupos.get(grupoTributo(f)) ?? 0) + (f.importe ?? 0));
    for (const g of ['impuestos_internos', 'percepcion_iibb', 'otros_tributos'] as const) {
      totales[g] = grupos.get(g) ? redondear(grupos.get(g)!) : null;
    }
  }
  return sinDuda({ ...lectura, tributos: filas, totales }, 'otros_tributos');
}

/** 21 → «IVA 21%», 10.5 → «IVA 10,5%». */
export function nombreAlicuota(a: number | null): string {
  return a === null ? 'IVA' : `IVA ${String(a).replace('.', ',')}%`;
}

/** Una alícuota que no esté ya en el desglose (para «+ Agregar alícuota»). */
export function alicuotaLibre(filas: AlicuotaIva[]): number | null {
  return ALICUOTAS_IVA.find((a) => !filas.some((f) => f.alicuota === a)) ?? null;
}

/**
 * El IVA que dan los ítems en cada alícuota (lo mismo que `iva_de_items` en
 * a_excel.py). Si el detalle suma el neto, los importes son sin IVA; si suma el
 * total (tiques, factura B), lo incluyen.
 */
export function ivaDeItems(items: ItemLeido[], totales: Record<string, number | null>): Map<number, number> {
  const suma = items.reduce((s, x) => s + (x.importe ?? 0), 0);
  const neto = totales['neto_gravado'] ?? null;
  const total = totales['total'] ?? null;
  const conIva = total !== null && (neto === null || Math.abs(suma - total) < Math.abs(suma - neto));
  const salida = new Map<number, number>();
  for (const x of items) {
    if (x.alicuota === null || x.importe === null) continue;
    const iva = conIva ? x.importe - x.importe / (1 + x.alicuota / 100) : (x.importe * x.alicuota) / 100;
    salida.set(x.alicuota, (salida.get(x.alicuota) ?? 0) + iva);
  }
  for (const [a, v] of salida) salida.set(a, redondear(v));
  return salida;
}

export interface FilaDesglose extends AlicuotaIva {
  /** base × alícuota. */
  calculado: number | null;
  /** El IVA de los ítems de esa alícuota (null si el detalle no alcanza para calcularlo). */
  deItems: number | null;
  estado: NivelVerificacion;
  motivo: string;
}

/** Cada fila del desglose con lo que dan las cuentas, al instante (sin esperar al backend). */
export function revisarDesglose(lectura: LecturaExcel): FilaDesglose[] {
  const items = lectura.items;
  const calculable = items.length > 0 && items.every((x) => x.alicuota !== null && x.importe !== null);
  const porAlicuota = calculable ? ivaDeItems(items, lectura.totales) : null;
  const tolItems = Math.max(TOLERANCIA, 0.01 * items.length);
  return (lectura.iva_alicuotas ?? []).map((f) => {
    const calculado = f.base !== null && f.alicuota !== null ? redondear((f.base * f.alicuota) / 100) : null;
    const deItems = porAlicuota && f.alicuota !== null ? (porAlicuota.get(f.alicuota) ?? 0) : null;
    let estado: NivelVerificacion = 'ok';
    let motivo = 'Da con la base y con los ítems.';
    if (f.alicuota === null || f.importe === null) {
      estado = 'aviso';
      motivo = f.alicuota === null ? 'Falta la alícuota.' : 'Falta el importe del IVA.';
    } else if (calculado !== null && Math.abs(calculado - f.importe) > Math.max(TOLERANCIA, Math.abs(f.importe) * 0.0005)) {
      estado = 'error';
      motivo = `El ${String(f.alicuota).replace('.', ',')}% de la base es ${aTexto(calculado)}.`;
    } else if (deItems !== null && Math.abs(deItems - f.importe) > tolItems) {
      estado = 'aviso';
      motivo = `Los ítems de esta alícuota dan ${aTexto(deItems)} de IVA.`;
    } else if (deItems === null) {
      motivo = 'Da con la base (los ítems no alcanzan para comparar).';
    }
    return { ...f, calculado, deItems, estado, motivo };
  });
}

function redondear(n: number): number {
  return Math.round(n * 100) / 100;
}

// --- Para el estudio: de qué empresa es la factura y cómo queda desde su lado ---------

export type Operacion = 'Compras' | 'Ventas';

/** Una empresa del estudio, con las CUIT que la identifican (la representada y la de login). */
export interface EmpresaEstudio {
  nombre: string;
  cuits: string[];
}

/** La factura vista desde la empresa del estudio. */
export interface FacturaDelEstudio {
  empresa: string;
  operacion: Operacion;
  /** Cómo se detectó: por la CUIT del receptor, del emisor, o elegida a mano. */
  origen: 'receptor' | 'emisor' | 'manual' | 'trabajo' | 'defecto';
  /** El emisor y el receptor son clientes del estudio: se eligió uno (se puede cambiar). */
  ambigua?: boolean;
  /** Proveedor (compra) o cliente (venta). */
  contraparte: { nombre: string; cuit: string };
}

export const soloDigitos = (s: string | undefined | null) => (s ?? '').replace(/\D/g, '');

/**
 * La empresa del estudio de esta factura: si es el receptor, es una compra; si es
 * el emisor, una venta. Primero el receptor (lo más común: facturas de proveedores).
 */
export function detectarEmpresa(
  encabezado: Record<string, string>, empresas: EmpresaEstudio[], pista: { archivo?: string; trabajo?: string } = {},
): FacturaDelEstudio | null {
  const lados: ['receptor' | 'emisor', Operacion][] = [['receptor', 'Compras'], ['emisor', 'Ventas']];
  // El emisor y el receptor son los dos clientes del estudio: ¿desde cuál se mira?
  // 1) el nombre del archivo («Comprobantes de Venta»); 2) la empresa con la que se viene
  // trabajando; 3) si no, como siempre (compra).
  const deCadaLado = lados.map(([lado, operacion]) => {
    const cuit = soloDigitos(encabezado[`${lado}_cuit`]);
    const nombre = encabezado[lado] ?? '';
    const e = empresas.find((x) => cuit.length === 11 && x.cuits.some((c) => digitosDistintos(soloDigitos(c), cuit) <= 2))
      ?? empresas.find((x) => mismoNombre(x.nombre, nombre));
    return e ? adaptar(encabezado, e.nombre, operacion, lado) : null;
  });
  const [compra, venta] = deCadaLado;
  if (compra && venta && compra.empresa !== venta.empresa) {
    const archivo = (pista.archivo ?? '').toLowerCase();
    if (/\bventas?\b/.test(archivo) && !/\bcompras?\b/.test(archivo)) return { ...venta, ambigua: true };
    if (/\bcompras?\b/.test(archivo) && !/\bventas?\b/.test(archivo)) return { ...compra, ambigua: true };
    if (pista.trabajo === venta.empresa) return { ...venta, ambigua: true };
    return { ...compra, ambigua: true };
  }
  // 1) La CUIT tal cual; 2) la CUIT con 1 o 2 dígitos mal leídos (OCR); 3) el nombre.
  const pruebas: ((e: EmpresaEstudio, cuit: string, nombre: string) => boolean)[] = [
    (e, cuit) => cuit.length === 11 && e.cuits.map(soloDigitos).includes(cuit),
    (e, cuit) => cuit.length === 11 && e.cuits.some((c) => digitosDistintos(soloDigitos(c), cuit) <= 2),
    (e, _, nombre) => mismoNombre(e.nombre, nombre),
  ];
  for (const prueba of pruebas) {
    for (const [lado, operacion] of lados) {
      const cuit = soloDigitos(encabezado[`${lado}_cuit`]);
      const e = empresas.find((x) => prueba(x, cuit, encabezado[lado] ?? ''));
      if (e) return adaptar(encabezado, e.nombre, operacion, lado);
    }
  }
  return null;
}

/** Cuántos dígitos cambian entre dos CUIT del mismo largo. */
export function digitosDistintos(a: string, b: string): number {
  if (a.length !== b.length) return 99;
  return [...a].filter((d, i) => d !== b[i]).length;
}

const SOCIEDAD = /\b(s\.?\s?a\.?\s?s?|s\.?\s?r\.?\s?l|s\.?\s?a\.?\s?u|srl|sas|sau|sa)\b\.?/g;
/** «Vendedora Prueba S.A.» y «VENDEDORA PRUEBA SA» son la misma empresa. */
export function mismoNombre(a: string, b: string): boolean {
  const n = (s: string) => s.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(SOCIEDAD, ' ').replace(/[^a-z0-9]+/g, ' ').trim();
  const x = n(a), y = n(b);
  return x.length >= 4 && y.length >= 4 && (x === y || x.includes(y) || y.includes(x));
}

/** La empresa con la que se viene trabajando: queda elegida si la factura no la nombra. */
const CLAVE_TRABAJO = 'cf-empresa-de-trabajo';
/** La empresa del estudio que se toma cuando la factura no nombra a ningún cliente. */
const EMPRESA_POR_DEFECTO = /piccinini/i;
export function empresaPorDefecto(empresas: EmpresaEstudio[]): EmpresaEstudio | null {
  return empresas.find((e) => EMPRESA_POR_DEFECTO.test(e.nombre)) ?? null;
}

export function empresaDeTrabajo(): string {
  try { return localStorage.getItem(CLAVE_TRABAJO) ?? ''; } catch { return ''; }
}
export function recordarEmpresaDeTrabajo(nombre: string): void {
  try { if (nombre) localStorage.setItem(CLAVE_TRABAJO, nombre); } catch { /* sin almacenamiento */ }
}

// --- Proveedores (y clientes) corregidos a mano ---------------------------------------
// «FOC FUELS MARKETING SA» con un CUIT mal leído -> «FGC FUELS MARKETING SA» y su CUIT: lo
// que se corrige una vez queda para las próximas facturas (por CUIT y por nombre leído).
const CLAVE_CONTRAPARTES = 'cf-contrapartes-v1';
type Contraparte = { nombre: string; cuit: string };

const claveNombre = (n: string) => 'n:' + n.normalize('NFD').replace(/[^A-Za-z0-9]/g, '').toUpperCase();
const claveCuit = (c: string) => 'c:' + soloDigitos(c);

function contrapartes(): Record<string, Contraparte> {
  try { return JSON.parse(localStorage.getItem(CLAVE_CONTRAPARTES) ?? '{}') ?? {}; } catch { return {}; }
}

/** Guarda la corrección: lo leído (nombre y CUIT) -> lo correcto. */
export function recordarContraparte(leidoNombre: string, leidoCuit: string, nombre: string, cuit: string): void {
  if (!nombre.trim()) return;
  const m = contrapartes();
  const valor = { nombre: nombre.trim(), cuit: soloDigitos(cuit) };
  for (const k of [leidoNombre && claveNombre(leidoNombre), soloDigitos(leidoCuit).length === 11 && claveCuit(leidoCuit),
    claveNombre(nombre), valor.cuit.length === 11 && claveCuit(valor.cuit)]) if (k) m[k] = valor;
  // Lo anterior que llevaba a este mismo nombre queda con el CUIT nuevo.
  for (const k of Object.keys(m)) if (m[k].nombre === valor.nombre) m[k] = valor;
  try { localStorage.setItem(CLAVE_CONTRAPARTES, JSON.stringify(m)); } catch { /* sin almacenamiento */ }
}

/** Aplica lo recordado al emisor y al receptor; lo cambiado queda como autocorregido (naranja y aviso). */
export function aplicarContrapartes(l: LecturaExcel): LecturaExcel {
  // Un archivo que no se pudo leer llega sin encabezado (solo el error).
  if (!l.encabezado) return l;
  const m = contrapartes();
  let e = l.encabezado;
  const corregidos = { ...l.corregidos };
  const avisos: Verificacion[] = [];
  for (const lado of ['emisor', 'receptor']) {
    const nombre = e[lado] ?? '';
    const cuit = e[`${lado}_cuit`] ?? '';
    const r = (soloDigitos(cuit).length === 11 ? m[claveCuit(cuit)] : undefined) ?? (nombre ? m[claveNombre(nombre)] : undefined);
    if (!r || (r.nombre === nombre && (!r.cuit || r.cuit === soloDigitos(cuit)))) continue;
    e = { ...e, [lado]: r.nombre, ...(r.cuit ? { [`${lado}_cuit`]: r.cuit } : {}) };
    if (r.nombre !== nombre && nombre) corregidos[lado] = nombre;
    if (r.cuit && r.cuit !== soloDigitos(cuit) && cuit) corregidos[`${lado}_cuit`] = cuit;
    avisos.push({
      campo: lado, nivel: 'aviso', sugerencia: null, titulo: `Autocorregí el ${lado} (como lo corregiste antes)`,
      mensaje: `Se leyó «${nombre}${cuit ? ' · ' + cuit : ''}» y lo dejé como lo corregiste la otra vez.`,
      datos: [`Leído ${nombre}`, `Ahora ${r.nombre}`],
    });
  }
  if (!avisos.length) return l;
  const campos = new Set(avisos.map((v) => v.campo));
  return { ...l, encabezado: e, corregidos, verificaciones: [...avisos, ...l.verificaciones.filter((v) => !campos.has(v.campo) || v.nivel === 'ok')] };
}

/**
 * Un CUIT que no pasa el dígito verificador, arreglado con el de otra lectura del mismo
 * proveedor (o cliente): en una foto con varios tiques de LUEY GAS, si en uno se leyó
 * 30693525625 (un 8 como 6) y en los otros 30693525825, que sí es válido, se usa ese.
 * Solo si difiere en 1 o 2 dígitos y no hay dos candidatos distintos. Queda como
 * autocorregido (naranja, con lo leído), igual que lo recordado a mano.
 */
export function cuitDeOtrasLecturas(l: LecturaExcel, otras: LecturaExcel[]): LecturaExcel {
  if (!l.encabezado) return l;
  otras = otras.filter((o) => !!o.encabezado);
  let e = l.encabezado;
  const corregidos = { ...l.corregidos };
  const avisos: Verificacion[] = [];
  for (const lado of ['emisor', 'receptor']) {
    const campo = `${lado}_cuit`;
    const nombre = e[lado] ?? '';
    const leido = soloDigitos(e[campo]);
    if (!nombre || leido.length !== 11 || cuitValido(leido)) continue;
    const candidatos = new Set(
      otras
        .filter((o) => o.archivo !== l.archivo && mismoNombre(o.encabezado[lado] ?? '', nombre))
        .map((o) => soloDigitos(o.encabezado[campo]))
        .filter((c) => cuitValido(c) && digitosDistintos(c, leido) <= 2),
    );
    if (candidatos.size !== 1) continue;
    const [bueno] = candidatos;
    e = { ...e, [campo]: bueno };
    corregidos[campo] = leido;
    avisos.push({
      campo, nivel: 'aviso', sugerencia: null, titulo: `Autocorregí el CUIT del ${lado}`,
      mensaje: `Se leyó ${leido}, que no pasa el dígito verificador; dejé ${bueno}, el de ${nombre} en las otras lecturas. Compará con la imagen.`,
      datos: [`Leído ${leido}`, `Ahora ${bueno}`],
    });
  }
  if (!avisos.length) return l;
  const campos = new Set(avisos.map((v) => v.campo));
  return { ...l, encabezado: e, corregidos, verificaciones: [...avisos, ...l.verificaciones.filter((v) => !campos.has(v.campo))] };
}

/** La factura desde el lado de la empresa: en una compra la contraparte es el emisor; en una venta, el receptor. */
export function adaptar(encabezado: Record<string, string>, empresa: string, operacion: Operacion, origen: FacturaDelEstudio['origen']): FacturaDelEstudio {
  const lado = operacion === 'Compras' ? 'emisor' : 'receptor';
  return { empresa, operacion, origen, contraparte: { nombre: encabezado[lado] ?? '', cuit: soloDigitos(encabezado[`${lado}_cuit`]) } };
}

/** «30-71080988-3». */
export function cuitConGuiones(cuit: string): string {
  const d = soloDigitos(cuit);
  return d.length === 11 ? `${d.slice(0, 2)}-${d.slice(2, 10)}-${d.slice(10)}` : cuit;
}

/** El texto leído sin el número de CAE (no se muestra). */
export function sinCae(texto: string): string {
  return texto.replace(/(C\.?\s?A\.?\s?E\.?[^\d\n]{0,20})\d{14}/gi, '$1(oculto)');
}

// --- Productos de cada empresa (se recuerdan en esta computadora) ---------------------

const CLAVE_PRODUCTOS = 'cf-productos-por-empresa';

function leerProductos(): Record<string, string[]> {
  try {
    const crudo = JSON.parse(localStorage.getItem(CLAVE_PRODUCTOS) ?? '{}');
    return crudo && typeof crudo === 'object' ? crudo : {};
  } catch {
    return {};
  }
}

/**
 * Primero los que ya usó esa empresa (el último arriba), después los de Xubio. Con la
 * lista traída de Xubio (la de esa empresa y esa operación) se ofrecen solo los que
 * existen ahí; sin ella, solo los usados (no hay lista fija: el producto sale del
 * rubro del emisor).
 */
export function productosSugeridos(empresa: string, operacion: Operacion, deXubio: string[] = []): string[] {
  const usados = empresa ? (leerProductos()[`${empresa}|${operacion}`] ?? []) : [];
  const clave = (x: string) => x.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').trim();
  const vistos = new Set<string>();
  if (deXubio.length) {
    const existen = new Set(deXubio.map(clave));
    return [...usados.filter((x) => existen.has(clave(x))), ...deXubio].filter((x) => !vistos.has(clave(x)) && !!vistos.add(clave(x)));
  }
  return usados.filter((x) => !vistos.has(clave(x)) && !!vistos.add(clave(x)));
}

/**
 * Lo sugerido (por la IA o recordado), llevado al producto de Xubio que más se le
 * parece: el mismo nombre o el que comparte más palabras. Sin parecido, ''.
 */
export function productoMasParecido(sugerido: string, lista: string[]): string {
  const clave = (x: string) =>
    x.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[^a-z0-9%.]+/g, ' ').trim();
  const s = clave(sugerido);
  if (!s || !lista.length) return '';
  const igual = lista.find((p) => clave(p) === s);
  if (igual) return igual;
  const vacias = new Set(['gastos', 'gasto', 'del', 'los', 'las', 'por', 'con', 'para']);
  const palabras = (x: string) => x.split(' ').filter((w) => w.length > 2 && !vacias.has(w));
  const ps = palabras(s);
  let mejor = '';
  let puntos = 0;
  for (const p of lista) {
    const c = clave(p);
    const comunes = palabras(c).filter((w) => ps.some((x) => x === w || (x.length > 4 && w.length > 4 && (x.startsWith(w) || w.startsWith(x))))).length;
    // A igual parecido, el más corto (el genérico: «Combustible» antes que «Combustible exento»).
    if (comunes > puntos || (comunes === puntos && comunes > 0 && p.length < mejor.length)) {
      mejor = p;
      puntos = comunes;
    }
  }
  return puntos ? mejor : '';
}

/** Lo que el usuario eligió para una descripción: la próxima vez se sugiere eso. */
// v2: la anterior aprendía de los botones de arriba (p. ej. un puré como «Alquiler»).
const CLAVE_POR_ITEM = 'cf-producto-por-item-v2';
const claveItem = (empresa: string, descripcion: string) =>
  `${empresa}|${descripcion.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[^a-z0-9]+/g, ' ').trim()}`;

export function productoRecordado(empresa: string, descripcion: string): string {
  try {
    return (JSON.parse(localStorage.getItem(CLAVE_POR_ITEM) ?? '{}') as Record<string, string>)[claveItem(empresa, descripcion)] ?? '';
  } catch {
    return '';
  }
}

export function recordarProductoDeItem(empresa: string, descripcion: string, producto: string): void {
  if (!empresa || !descripcion.trim() || !producto) return;
  try {
    const todos = JSON.parse(localStorage.getItem(CLAVE_POR_ITEM) ?? '{}') as Record<string, string>;
    todos[claveItem(empresa, descripcion)] = producto;
    const claves = Object.keys(todos);
    for (const k of claves.slice(0, Math.max(0, claves.length - 500))) delete todos[k];
    localStorage.setItem(CLAVE_POR_ITEM, JSON.stringify(todos));
  } catch {
    /* sin almacenamiento */
  }
}

export function recordarProducto(empresa: string, producto: string, operacion: Operacion = 'Compras'): void {
  try {
    const todos = leerProductos();
    const clave = `${empresa}|${operacion}`;
    todos[clave] = [producto, ...(todos[clave] ?? []).filter((p) => p !== producto)].slice(0, 12);
    localStorage.setItem(CLAVE_PRODUCTOS, JSON.stringify(todos));
  } catch {
    /* sin almacenamiento: no se recuerda */
  }
}
