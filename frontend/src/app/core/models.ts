/** Lo que devuelve la API (backend/app/api/rutas.py). */

/** Qué puede hacer: ver y descargar, todo lo demás, y manejar los usuarios. Lo decide el servidor. */
export type Rol = 'mira' | 'opera' | 'administra';

/** Un usuario de la versión web, como lo ve el administrador. */
export interface UsuarioDeLaWeb {
  usuario: string;
  nombre: string;
  perfil: 'administrador' | 'operador' | 'supervisor';
  activo: boolean;
}

export interface Usuario {
  id: string;
  nombre: string;
  roles: Rol[];
  nivel?: string;
  nivel_nombre?: string;
  estudio_nombre?: string;
  conectado?: boolean;
}

export interface Cliente {
  nombre: string;
  arca: { cuit_login: string; cuit_representado: string; tiene_clave: boolean };
  /** La credencial de la API de Xubio de su empresa (el secreto nunca llega al navegador). */
  xubio?: { client_id: string; tiene_secreto: boolean };
  /** Datos que le faltan para correr todos los pasos («Clave fiscal», «CUIT representado»…). */
  faltantes: string[];
  /** Mail del cliente, para «Consultar al cliente» desde la ventana de errores. */
  email?: string;
  /** No usa Xubio (MATERIALES SAN FERNANDO): el Libro IVA de su sistema se carga a mano. */
  libro_propio?: boolean;
}

/** Libro IVA del sistema del cliente, ya cargado en el servidor para el próximo control. */
export interface LibroPropioSubido {
  id: string;
  nombre: string;
  filas: number;
  /** Del nombre del archivo («Libro IVA COMPRAS-msf-202611-al 24112026») o de la numeración de los comprobantes. */
  operacion?: 'Ventas' | 'Compras';
  /** Por qué no se sabe la operación (el nombre dice una y los comprobantes otra). */
  duda?: string;
  /** dd/mm/aaaa */
  desde?: string;
  hasta?: string;
}

export interface ClienteEntrada {
  nombre: string;
  arca: { cuit_login: string; clave: string; cuit_representado: string };
  /** Vacío deja lo que estaba guardado. */
  xubio?: { client_id: string; secret_id: string };
  email?: string;
}

export interface Ajustes {
  carpeta_salida: string;
  pausa_segundos: number;
  /** true: el backend corre en esta PC (app de escritorio). false: corre en un servidor. Las descargas van siempre por el navegador. */
  dialogos_locales: boolean;
  /** false: el bot de ARCA usa Google Chrome y la PC donde corre el backend no lo tiene. */
  chrome_instalado: boolean;
  /** Número de versión (archivo VERSION) y, en el instalador, fecha y hora del armado. */
  version?: string;
  compilado?: string | null;
  /** Fecha y hora de la instalación (app de escritorio): la ayuda sale una vez por instalación. */
  instalacion?: string | null;
  /** El usuario del bot que importa lo que la API de Xubio no acepta. También sugiere la cuenta de Gmail. */
  xubio: { usuario: string; tiene_clave: boolean; recordar: boolean; del_servidor: boolean };
}

/** La cuenta de Gmail donde se guardan los borradores a los clientes. */
export interface EstadoGmail {
  /** Solo con el backend en esta PC. */
  disponible: boolean;
  /** La app tiene el cliente de Google (viene con el instalador). */
  credenciales: boolean;
  /** Hay una casilla conectada. */
  configurado: boolean;
  cuenta: string;
  /** «Enviar como» (p. ej. un grupo); vacío: salen de la casilla. */
  remitente: string;
  /** Cuándo se tocó «Permitir» (ms): cambia con cada conexión. */
  conectado_en: number;
}

/** Un mail para dejar en «Borradores» de Gmail. Los adjuntos, en base64. */
export interface BorradorMail {
  para: string;
  asunto: string;
  html: string;
  texto: string;
  adjuntos: { nombre: string; contenido: string }[];
}

/** La clave de Gemini del Conversor (GET/PUT/DELETE /api/ajustes/gemini). */
export interface EstadoGemini {
  configurada: boolean;
  /** Los últimos 4 caracteres, para reconocerla; la clave nunca llega al navegador. */
  final: string;
  /** «entorno»: sale de una variable de entorno y manda sobre la guardada desde acá. */
  origen: '' | 'archivo' | 'entorno';
  /** Al guardar sin poder probarla (sin internet). */
  aviso?: string;
}

/** Cuántos controles hubo de una operación en el período y cuál sería el próximo. */
export interface ResumenControl {
  realizados: number;
  proximo: number;
  /** «1er control», «2do control»… */
  proximo_texto: string;
  /** Fecha ISO del último AUX, o null si nunca se controló. */
  ultimo: string | null;
}

/** Por nombre de cliente. */
export type ControlesPorCliente = Record<string, { ventas: ResumenControl; compras: ResumenControl }>;

export type PasoId = 'arca' | 'xubio' | 'auditoria';

export interface PedidoEjecucion {
  clientes: string[];
  desde: string; // DD/MM/AAAA
  hasta: string;
  ventas: boolean;
  compras: boolean;
  pasos: Record<PasoId, boolean>;
  carpeta: string;
  /** Clientes sin Xubio: {cliente: {Compras: id, Ventas: id}} de /libros-propios. */
  libros?: Record<string, Record<string, string>>;
  /** Clientes con otro período u otras operaciones que el resto (desde/hasta en DD/MM/AAAA). */
  por_cliente?: Record<string, { desde?: string; hasta?: string; ventas?: boolean; compras?: boolean }>;
}

/** «frenada»: la persona lo paró y se puede reanudar (no está corriendo). */
export type EstadoEjecucion = 'en_curso' | 'esperando' | 'frenada' | 'finalizada' | 'cancelada' | 'error';
export type EstadoCliente = 'pendiente' | 'en_curso' | 'ok' | 'con_errores' | 'cancelado';
export type EstadoPaso = 'pendiente' | 'en_curso' | 'ok' | 'aviso' | 'error' | 'omitido';

export interface ResumenEjecucion {
  id: string;
  usuario: string;
  estado: EstadoEjecucion;
  creada: string;
  terminada: string | null;
  mensaje: string;
  periodo: string;
  clientes: number;
  /** Los clientes del control, en orden (para reconocerlo en el historial). */
  nombres?: string[];
  totales: { ok: number; con_errores: number; pendientes: number };
  /** En qué quedó cada cliente y operación (para el historial por mes). */
  operaciones?: EstadoOperacion[];
}

/** «Ya los subí»: cuándo y si lo cargó la app o lo dijo la persona. */
export interface Subido {
  fecha: string;
  como: 'xubio' | 'manual';
}

/** Cómo quedó una operación de un cliente en un control. */
export interface EstadoOperacion {
  cliente: string;
  operacion: 'Ventas' | 'Compras';
  /** DD/MM/AAAA. */
  desde: string;
  hasta: string;
  /** La auditoría llegó al final. */
  termino: boolean;
  /** Comprobantes: los que faltan cargar, corregir y consultar con el cliente. */
  faltan: number;
  corregir: number;
  consultar: number;
  /** Lo que deja el control sin valor (un paso que falló, ARCA o el libro vacíos). */
  graves: number;
  libro_propio: boolean;
  subido: Subido | null;
}

export interface PasoEjecucion {
  id: string;
  etiqueta: string;
  estado: EstadoPaso;
  mensaje: string;
  inicio: string | null;
  fin: string | null;
}

export interface ArchivoGenerado {
  nombre: string;
  tamano: number;
  modificado: string;
  tipo: 'arca' | 'xubio' | 'auditoria' | 'auxiliar_blanco' | 'otro';
}

/** «Convertir AUX»: por cliente y período, el .zip (base64) y las partidas de ARCA no encontradas por operación. */
export interface ResultadoConversion {
  cliente: string;
  periodo: string;
  archivos: string[];
  partidas: Partial<Record<'Ventas' | 'Compras', number>>;
  /** Los comprobantes de cada .zip, para mostrarlos antes de subir. */
  filas?: Partial<Record<'Ventas' | 'Compras', { fecha: string; tipo: string; comprobante: string; cuit: string; razon: string; iva?: number | null; iva_detalle?: IvaAlicuota[]; total: string | number }[]>>;
  /** Un .zip por operación con partidas, cada uno con un solo CSV (lo que pide Xubio). */
  /** `original`: el .zip que exportó ARCA en el control, que se sube sin tocar. */
  zips: Partial<Record<'Ventas' | 'Compras', { nombre: string; contenido: string; original?: boolean }>>;
  /** Copia para mirar en Excel: CAE y CUIT como texto. */
  excel: { nombre: string; contenido: string } | null;
  /** Lo que no generó archivo, por ejemplo «Ventas: no hay partidas…». */
  avisos: string[];
  error: string | null;
}

/** Emisor o receptor de un comprobante: tipo de documento de ARCA (80 CUIT, 96 DNI, 99 consumidor final). */
export interface ParteComprobante {
  doc_tipo: number | null;
  doc_nro: string;
  nombre: string;
}

/** Un comprobante leído de un PDF, foto, CSV o planilla, para revisar antes de subirlo a Xubio. */
export interface ComprobanteExtraido {
  id: string;
  archivo: string;
  pagina: number | null;
  /** Cómo se leyó: el QR de ARCA es exacto; el OCR conviene revisarlo. */
  metodo: 'planilla' | 'qr' | 'pdf' | 'ocr' | 'manual';
  incluir: boolean;
  operacion: 'Ventas' | 'Compras' | null;
  /** El cliente del estudio (la empresa en Xubio). */
  cliente: string;
  /** AAAA-MM-DD. */
  fecha: string;
  tipo: number | null;
  punto_venta: number | null;
  numero: number | null;
  cae: string;
  emisor: ParteComprobante;
  receptor: ParteComprobante;
  moneda: string;
  tipo_cambio: number;
  /** Con las columnas del CSV de Mis Comprobantes («IVA 21%», «Imp. Total»…). */
  importes: Record<string, number | null>;
  avisos: string[];
}

/** Qué pasó con cada archivo al leerlo: los AUX van por «Convertir AUX». */
export interface ArchivoLeido {
  nombre: string;
  tipo: 'aux' | 'comprobantes' | 'error';
  cantidad: number;
  avisos: string[];
}

/** Un AUX subido: nombre y contenido en base64. */
export interface ArchivoSubido {
  nombre: string;
  contenido: string;
  /** «CUIT|comprobante» que no van al .zip (destildadas al revisar el control). */
  excluir?: string[];
}

export interface ClienteEjecucion {
  nombre: string;
  estado: EstadoCliente;
  carpeta: string;
  archivos: ArchivoGenerado[];
  pasos: PasoEjecucion[];
  /** «Aplicar cambios»: por operación, el Libro IVA corregido y el control re-chequeado. */
  corregidos?: Partial<Record<'Ventas' | 'Compras', Corregido>>;
  /** Operaciones cuyos faltantes ya se cargaron. */
  subidos?: Partial<Record<'Ventas' | 'Compras', Subido>>;
}

/** Lo que dejó «Aplicar cambios» en una operación (corrige el mismo Libro IVA y AUX del control). */
export interface Corregido {
  libro: string;
  aux: string;
  fecha: string;
  cambios: { campo: CampoCambio; cuit: string; pv: number; numero: number; comprobante: string; valor_arca: string | number; antes?: unknown; despues?: unknown }[];
}

export type CampoCambio = 'letra' | 'tipo' | 'importe' | 'cuit';

/** Un dato de ARCA para escribir en el Libro IVA (lo que manda «Aplicar cambios»). */
export interface CambioElegido {
  cliente: string;
  operacion: 'Ventas' | 'Compras';
  campo: CampoCambio;
  /** CUIT y comprobante como están en el Libro IVA (la fila a corregir). */
  cuit: string;
  pv: number;
  numero: number;
  comprobante: string;
  valorArca: string | number;
}

export interface ResultadoAplicar {
  resultados: {
    cliente: string;
    indice: number;
    operacion: string;
    aplicados: number;
    no_aplicados: (CambioElegido & { motivo: string })[];
    libro: string | null;
    aux: string | null;
    /** Esa operación no se pudo aplicar (las demás sí). */
    error?: string;
  }[];
  ejecucion: DetalleEjecucion;
}

export interface LineaLog {
  cuando: string;
  texto: string;
  tipo: 'info' | 'ok' | 'aviso' | 'error';
}

export interface DetalleEjecucion extends ResumenEjecucion {
  parametros: {
    desde: string;
    hasta: string;
    ventas: boolean;
    compras: boolean;
    pasos: Record<PasoId, boolean>;
    carpeta: string;
    /** Solo en los controles de antes de la API de Xubio. */
    xubio_usuario?: string;
    /** Clientes sin Xubio en este control (su Libro IVA se cargó a mano). */
    libro_propio?: string[];
  };
  cliente_actual: number;
  preguntar: boolean;
  cancelar_pedido: boolean;
  /** Se pidió frenar: para al terminar el paso en curso. */
  frenar_pedido?: boolean;
  /** El control espera una respuesta: `vence` en segundos epoch. */
  pausa: Pausa | null;
  /** Avisos que no frenan el control; se muestran al terminar. */
  advertencias?: Advertencia[];
  /** Por cliente y operación: cuántos comprobantes de ARCA tienen su par en Xubio. */
  resumenes?: ResumenOperacion[];
  detalle_clientes: ClienteEjecucion[];
  log: LineaLog[];
  log_total: number;
}

export interface ResumenOperacion {
  cliente: string;
  operacion: 'Ventas' | 'Compras';
  arca: number;
  xubio: number;
  /** De los del libro, tiques y extractos sin par: ARCA no los informa. Los controles viejos no lo traen. */
  fuera_de_arca?: number;
  coinciden: number;
  /** Hallazgos graves o a corregir de esa operación (0 = sin errores). */
  a_corregir: number;
}

/** Una celda de una fila de Excel tal como la manda el backend. */
export interface CeldaVista {
  columna: string;
  valor: string | number | null;
}

/** Un comprobante que en Xubio quedó con otra letra que en ARCA. */
export interface ComprobanteLetraDistinta {
  proveedor: string;
  cuit: string;
  comprobante_arca: string;
  comprobante_xubio: string;
  letra_arca: string;
  letra_xubio: string;
  /** La fila en «Mis Comprobantes» (ARCA) y en el Libro IVA (Xubio). */
  fila_arca: CeldaVista[];
  fila_xubio: CeldaVista[];
}

/** Una fila de la hoja «Faltantes en Libro IVA …» del AUX, tal como está en el Excel. */
export interface FilaFaltanteExcel {
  fecha: string;
  /** «1 - Factura A». */
  tipo: string;
  /** «A-00014-01481153». */
  comprobante: string;
  /** Solo dígitos. */
  cuit: string;
  razon: string;
  /** El IVA del comprobante: la suma de sus columnas «IVA x%» del Excel de Mis comprobantes (0 en Factura C). Sin signo. */
  iva?: number | null;
  /** Las columnas «IVA x%» con importe: [{alicuota: '21%', monto: 350000}, …]. */
  iva_detalle?: IvaAlicuota[];
  /** Solo las partidas del Libro IVA sin ARCA: los importes para el mail al cliente. */
  neto?: number | null;
  no_gravado?: number | null;
  exento?: number | null;
  /** «Otros Tributos»: percepciones e impuestos internos. */
  otros?: number | null;
  total: number | null;
}

export interface IvaAlicuota {
  alicuota: string;
  monto: number;
}

/** Lo que no cruzó de un cliente, tal como está en sus AUX, por operación (solo las que tienen AUX). */
export interface FaltantesExcel {
  /** Partidas de ARCA no encontradas en el Libro IVA (hoja «Faltantes en Libro IVA …»). */
  sin_libro: Partial<Record<'Ventas' | 'Compras', FilaFaltanteExcel[]>>;
  /** Partidas del Libro IVA no encontradas en ARCA (bloque al pie de la primera hoja). */
  sin_arca: Partial<Record<'Ventas' | 'Compras', FilaFaltanteExcel[]>>;
}

/** Una fila de ARCA o de Xubio que forma parte de un error. */
export interface FilaConError {
  origen: 'arca' | 'xubio';
  fila: CeldaVista[];
  /** Solo ARCA: las columnas de «Mis Comprobantes» para la tabla del mail al cliente. */
  mail?: CeldaVista[];
  /** Partida sin ARCA que es normal: tique o extracto bancario, o proveedor del exterior. */
  motivo?: 'tique' | 'exterior' | 'anulada' | 'liquidacion' | 'liquidacion_sin_extracto';
}

export type TipoError =
  | 'arca_vacio'
  | 'xubio_vacio'
  | 'letra_distinta'
  | 'faltante_en_xubio'
  | 'faltante_en_arca'
  | 'duplicado'
  | 'tique_sin_arca'
  | 'liquidacion_bancaria'
  | 'anulada_con_nc'
  | 'exterior_sin_arca'
  | 'tipo_distinto'
  | 'cuit_distinto'
  | 'numero_distinto'
  | 'importe_distinto'
  | 'iva_distinto'
  | 'total_no_cierra'
  | 'paso_error';

/** Un error del control (ventana de errores), con cómo solucionarlo. */
export interface Advertencia {
  tipo: TipoError;
  /** grave: el control no sirve · corregir: hay que cargar bien en Xubio · info: no hace falta hacer nada. */
  gravedad: 'grave' | 'corregir' | 'info';
  cliente: string;
  operacion: 'Ventas' | 'Compras' | null;
  titulo: string;
  detalle: string;
  /** Qué hacer, en etiquetas cortas («Corregir en Xubio», «Consultar al cliente»). */
  acciones: string[];
  /** Cuántos comprobantes hay en total (en `comprobantes` llegan hasta 10). */
  total: number;
  /** Cuántos hay que tocar de verdad (sin los normales). No viene en controles viejos. */
  a_corregir?: number;
  comprobantes: (ComprobanteLetraDistinta | FilaConError)[];
  /** La hoja del Excel de la auditoría donde se ven todos. */
  hoja: string | null;
}

/** Pausa entre un cliente y el siguiente (cuenta regresiva). */
export interface Pausa {
  cliente: string;
  vence: number;
  segundos: number;
}

export type AccionPausa = 'continuar' | 'cancelar' | 'frenar' | 'no_preguntar';

export function estaActiva(estado: EstadoEjecucion | undefined | null): boolean {
  return estado === 'en_curso' || estado === 'esperando';
}

/**
 * Un error de la API ya traducido: `message` es lo que se le muestra al contador
 * y `tecnico` el detalle (código HTTP, respuesta del backend) para reportarlo.
 */
export class ErrorApi extends Error {
  constructor(
    mensaje: string,
    readonly tecnico: string,
    readonly estado: number,
  ) {
    super(mensaje);
    this.name = 'ErrorApi';
  }
}

export function mensajeDeError(e: unknown, porDefecto = 'Algo falló. Probá de nuevo.'): string {
  if (e instanceof ErrorApi) return e.message;
  const err = e as { status?: number; error?: { detail?: unknown } };
  if (err?.status === 0) return 'No se pudo hablar con el servidor. Revisá que el backend esté corriendo.';
  const d = err?.error?.detail;
  if (typeof d === 'string') return d;
  if (Array.isArray(d)) return d.map((x: { msg?: string }) => x.msg).filter(Boolean).join(' · ') || porDefecto;
  if (d && typeof d === 'object' && 'mensaje' in d) return String((d as { mensaje: string }).mensaje);
  return porDefecto;
}

// --- Conversor De Facturas (backend/app/extraccion/a_excel.py) ---------------------------

export type NivelVerificacion = 'ok' | 'aviso' | 'error';

export interface ItemLeido {
  codigo: string;
  descripcion: string;
  cantidad: number | null;
  precio: number | null;
  alicuota: number | null;
  importe: number | null;
  /** Impuestos internos del ítem (bebidas, cigarrillos, combustibles…). */
  impuestos_internos?: number | null;
  /** Producto o servicio sugerido (IA o reglas del backend). */
  producto?: string;
  /** Lo que se leyó antes de autocorregir la descripción. */
  leido?: string;
  /** El importe leído antes de autocorregirlo. */
  importe_leido?: number | null;
}

/** Una fila del desglose de IVA: alícuota (21, 10.5…), base imponible e IVA. */
export interface AlicuotaIva {
  alicuota: number | null;
  base: number | null;
  importe: number | null;
}

/** Una fila de «otros tributos»: percepción, impuesto interno, tasa… */
export interface TributoLeido {
  codigo: string;
  /** El concepto de Xubio (una percepción de IIBB llega ya normalizada). */
  descripcion: string;
  /** Lo que decía la factura («Bs As - 4% Part.»), solo para auditoría. */
  descripcion_original?: string;
  base: number | null;
  importe: number | null;
}

export interface HojaLeida {
  nombre: string;
  filas: (string | number | null)[][];
}

export interface Verificacion {
  /** emisor_cuit, neto_gravado, total, items, hojas… */
  campo: string;
  nivel: NivelVerificacion;
  mensaje: string;
  /** El valor que dan las cuentas (se ofrece «Usar»). */
  sugerencia: string | number | null;
  /** Corto, para la tarjeta; el mensaje queda en «¿Por qué?». */
  titulo?: string;
  datos?: string[];
  /** Lo que dio cada lectura, para elegir con un clic. */
  opciones?: string[];
}

/** Lo leído de un archivo: un comprobante (encabezado, ítems, totales) o una tabla (hojas). */
export interface LecturaExcel {
  archivo: string;
  tipo: 'comprobante' | 'tabla';
  /** «ia»: imagen leída con Gemini. */
  metodo: 'planilla' | 'pdf' | 'ocr' | 'ia';
  /** Qué leyó la imagen: «gemini», «paddleocr_local», «tesseract_local» (con «qr+» si se usó el QR de ARCA). */
  motor?: string;
  /** Cuánto tardó la lectura de la imagen. */
  duracion_ms?: number | null;
  /** Cuántos comprobantes se ven en la foto (lo cuenta Gemini); null: no se sabe. Con más de uno se muestra el recuadro. */
  comprobantes_en_imagen?: number | null;
  encabezado: Record<string, string>;
  items: ItemLeido[];
  totales: Record<string, number | null>;
  /** El IVA por alícuota; `totales.iva` es la suma de los importes. */
  iva_alicuotas: AlicuotaIva[];
  /** Otros tributos uno por uno; con filas, `totales.otros_tributos` es su suma. */
  tributos: TributoLeido[];
  hojas: HojaLeida[];
  texto: string;
  /** Lo que cada pasada de OCR leyó distinto. */
  dudas: Record<string, string[]>;
  /** Lo que se autocorrigió solo: campo -> lo que se había leído. */
  corregidos?: Record<string, string>;
  avisos: string[];
  verificaciones: Verificacion[];
  /** Solo si el archivo no se pudo leer. */
  error?: string;
}

/** ¿Hay una versión nueva de la app en GitHub Releases? */
export interface InfoActualizacion {
  actual: string;
  ultima: string | null;
  hay_nueva: boolean;
  notas: string;
  publicada: string | null;
  pagina: string | null;
  tamano: number;
  /** Solo la app de escritorio instalada se actualiza sola. */
  puede_instalar: boolean;
}

export interface EstadoActualizacion {
  estado: 'inactivo' | 'bajando' | 'instalando' | 'error';
  porcentaje: number;
  mensaje: string;
}
