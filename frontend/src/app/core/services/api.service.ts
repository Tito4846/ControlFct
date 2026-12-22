import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable, TimeoutError, catchError, firstValueFrom, throwError, timeout } from 'rxjs';
import { environment } from '../../../environments/environment';
import { AccionPausa, Ajustes, BorradorMail, EstadoGemini, EstadoGmail, LibroPropioSubido, CambioElegido, ResultadoAplicar, Cliente, ErrorApi, ClienteEntrada, ControlesPorCliente, DetalleEjecucion, FaltantesExcel, PedidoEjecucion, ResumenEjecucion, ResultadoConversion, ArchivoSubido, ArchivoLeido, ComprobanteExtraido, LecturaExcel, Verificacion, InfoActualizacion, EstadoActualizacion, UsuarioDeLaWeb } from '../models';
import type { BloqueRegistro } from '../../features/ejecucion/ventana-errores';
import type { VistaDeArchivo } from '../ui/vista-archivo';

/** Los pedidos a la API, sin estado. Las pantallas usan los stores. */
@Injectable({ providedIn: 'root' })
export class ApiService {
  private readonly http = inject(HttpClient);
  private readonly url = environment.apiUrl;

  // Clientes
  clientes(): Promise<Cliente[]> {
    return firstValueFrom(this.http.get<Cliente[]>(`${this.url}/clientes`));
  }
  crearCliente(datos: ClienteEntrada): Promise<Cliente> {
    return firstValueFrom(this.http.post<Cliente>(`${this.url}/clientes`, datos));
  }
  /** Entra a la API de Xubio con la credencial guardada: devuelve la empresa. */
  probarXubio(nombre: string): Promise<{ empresa: string }> {
    return firstValueFrom(
      this.http.post<{ empresa: string }>(`${this.url}/clientes/${encodeURIComponent(nombre)}/xubio/probar`, {}).pipe(errorLegible('No se pudo probar la credencial de Xubio.')),
    );
  }
  editarCliente(nombreOriginal: string, datos: ClienteEntrada): Promise<Cliente> {
    return firstValueFrom(this.http.put<Cliente>(`${this.url}/clientes/${encodeURIComponent(nombreOriginal)}`, datos));
  }
  /** Agrega los clientes del estudio que falten (pide la contraseña de Clientes). */
  precargarClientes(): Promise<ResultadoPrecarga> {
    return firstValueFrom(this.http.post<ResultadoPrecarga>(`${this.url}/clientes/precargar`, {}));
  }
  borrarCliente(nombre: string): Promise<void> {
    return firstValueFrom(this.http.delete<void>(`${this.url}/clientes/${encodeURIComponent(nombre)}`));
  }

  // Controles: 1er / 2do control de cada cliente en el período (desde en DD/MM/AAAA).
  controles(clientes: string[], desde: string): Promise<ControlesPorCliente> {
    return firstValueFrom(this.http.post<ControlesPorCliente>(`${this.url}/controles`, { clientes, desde }));
  }

  // Convertir AUX: la hoja «Faltantes en Libro IVA» al CSV de Mis Comprobantes, sin tocar los controles.
  convertirAux(archivos: ArchivoSubido[]): Promise<{ resultados: ResultadoConversion[] }> {
    return firstValueFrom(
      this.http.post<{ resultados: ResultadoConversion[] }>(`${this.url}/convertir-aux`, { archivos }).pipe(errorLegible('No se pudieron convertir los AUX.')),
    );
  }

  /** «Conversor De Facturas»: lo leído de cada archivo, con la verificación. */
  leerAExcel(archivos: ArchivoSubido[]): Promise<{ lecturas: LecturaExcel[] }> {
    return firstValueFrom(
      this.http.post<{ lecturas: LecturaExcel[] }>(`${this.url}/a-excel/leer`, { archivos }).pipe(errorLegible('No se pudieron leer los archivos.')),
    );
  }
  /** La verificación de nuevo, con lo corregido en pantalla. */
  verificarAExcel(lectura: LecturaExcel): Promise<{ verificaciones: Verificacion[] }> {
    return firstValueFrom(
      this.http.post<{ verificaciones: Verificacion[] }>(`${this.url}/a-excel/verificar`, { lectura }).pipe(errorLegible('No se pudo verificar.')),
    );
  }
  /** El .xlsx (en base64). */
  generarAExcel(lectura: LecturaExcel, extra: { operacion?: string; empresa?: string; extras?: unknown } = {}): Promise<{ nombre: string; contenido: string }> {
    return firstValueFrom(
      this.http.post<{ nombre: string; contenido: string }>(`${this.url}/a-excel/generar`, { lectura, ...extra }).pipe(errorLegible('No se pudo armar el Excel.')),
    );
  }
  // --- Usuarios de la versión web (solo el administrador) ---
  usuarios(): Promise<UsuarioDeLaWeb[]> {
    return firstValueFrom(this.http.get<UsuarioDeLaWeb[]>(`${this.url}/usuarios`).pipe(errorLegible('No se pudieron ver los usuarios.')));
  }
  guardarUsuario({ usuario, ...datos }: UsuarioDeLaWeb, clave: string): Promise<UsuarioDeLaWeb[]> {
    return firstValueFrom(
      this.http.put<UsuarioDeLaWeb[]>(`${this.url}/usuarios/${encodeURIComponent(usuario)}`, { ...datos, clave }).pipe(errorLegible('No se pudo guardar el usuario.')),
    );
  }
  /** El Excel recién armado como tabla, sin descargarlo. */
  vistaExcelArmado(nombre: string, contenido: string): Promise<VistaDeArchivo> {
    return firstValueFrom(this.http.post<VistaDeArchivo>(`${this.url}/a-excel/vista`, { nombre, contenido }).pipe(errorLegible('No se pudo mostrar el Excel.')));
  }
  /** Varios comprobantes (los tiques de una foto) en un solo .xls de Xubio: una factura por cada uno. */
  generarVariosAExcel(comprobantes: { lectura: LecturaExcel; extras: unknown }[], operacion: string, empresa: string): Promise<{ nombre: string; contenido: string }> {
    return firstValueFrom(
      this.http
        .post<{ nombre: string; contenido: string }>(`${this.url}/a-excel/generar-varios`, { comprobantes, operacion, empresa })
        .pipe(errorLegible('No se pudo armar el Excel.')),
    );
  }
  /** El .zip para «Importar desde Mis Comprobantes (ARCA)» de Xubio (no abre Xubio). */
  prepararXubioAExcel(lectura: LecturaExcel, operacion: string, empresa: string): Promise<{ listo: boolean; avisos: string[]; zip: { nombre: string; contenido: string } | null }> {
    return firstValueFrom(
      this.http
        .post<{ listo: boolean; avisos: string[]; zip: { nombre: string; contenido: string } | null }>(`${this.url}/a-excel/xubio/preparar`, { lectura, operacion, empresa })
        .pipe(errorLegible('No se pudo preparar para Xubio.')),
    );
  }
  /** Dry-run del .xls: número/tipo y nombres (proveedor por CUIT, productos, percepciones) contra lo traído de Xubio. */
  revisarParaXubio(lectura: LecturaExcel, operacion: string, empresa: string, extras: unknown): Promise<{ proveedor: string; verificaciones: Verificacion[] }> {
    return firstValueFrom(
      this.http
        .post<{ proveedor: string; verificaciones: Verificacion[] }>(`${this.url}/a-excel/xubio/revisar`, { lectura, operacion, empresa, extras })
        .pipe(errorLegible('No se pudo revisar contra Xubio.')),
    );
  }
  /** Catálogo de tributos de la empresa (opciones del desplegable) y el concepto literal de cada descripción leída. */
  tributosXubio(empresa: string, descripciones: string[]): Promise<{ opciones: string[]; conceptos: string[] }> {
    return firstValueFrom(
      this.http
        .post<{ opciones: string[]; conceptos: string[] }>(`${this.url}/a-excel/xubio/tributos`, { empresa, descripciones })
        .pipe(errorLegible('No se pudo armar el catálogo de tributos.')),
    );
  }
  /** Los productos de Xubio de la empresa ya traídos (Compras y Ventas). */
  productosXubio(cliente: string): Promise<ProductosXubio> {
    return firstValueFrom(
      this.http.get<ProductosXubio>(`${this.url}/a-excel/xubio/productos`, { params: { cliente } }).pipe(errorLegible('No se pudieron ver los productos de Xubio.')),
    );
  }
  /** De la lista de Xubio de la empresa, el producto para la factura (lo elige la IA por el detalle y el rubro). */
  elegirProductoXubio(rubro: string, descripciones: string[], alicuotas: number[], lista: string[]): Promise<{ producto: string }> {
    return firstValueFrom(
      this.http
        .post<{ producto: string }>(`${this.url}/a-excel/xubio/elegir-producto`, { rubro, descripciones, alicuotas, lista })
        .pipe(errorLegible('No se pudo elegir el producto de Xubio.')),
    );
  }
  /** Pide a la API de Xubio los productos, proveedores y percepciones de la empresa. */
  traerProductosXubio(cliente: string): Promise<ProductosXubio> {
    return firstValueFrom(
      this.http.post<ProductosXubio>(`${this.url}/a-excel/xubio/productos`, { cliente }).pipe(errorLegible('No se pudieron traer los productos de Xubio.')),
    );
  }
  /** Carga en Xubio, por su API, los comprobantes del .xls del Conversor. */
  subirExcelAXubio(cliente: string, operacion: 'Compras' | 'Ventas', nombre: string, contenido: string, repetir = false): Promise<ResultadoCargaXubio> {
    return firstValueFrom(
      this.http.post<ResultadoCargaXubio>(`${this.url}/a-excel/xubio/subir`, { cliente, operacion, nombre, contenido, repetir }).pipe(errorLegible('No se pudo subir a Xubio.')),
    );
  }
  /** Lee los comprobantes de PDF, fotos, CSV y planillas (los AUX vuelven marcados para convertirAux). */
  extraerComprobantes(archivos: ArchivoSubido[]): Promise<{ archivos: ArchivoLeido[]; comprobantes: ComprobanteExtraido[] }> {
    return firstValueFrom(
      this.http
        .post<{ archivos: ArchivoLeido[]; comprobantes: ComprobanteExtraido[] }>(`${this.url}/comprobantes/extraer`, { archivos })
        .pipe(errorLegible('No se pudieron leer los archivos.')),
    );
  }

  /** Los comprobantes revisados, armados como «Convertir AUX» (un .zip por operación y cliente). */
  prepararComprobantes(comprobantes: ComprobanteExtraido[]): Promise<{ resultados: ResultadoConversion[] }> {
    return firstValueFrom(
      this.http
        .post<{ resultados: ResultadoConversion[] }>(`${this.url}/comprobantes/preparar`, { comprobantes })
        .pipe(errorLegible('No se pudieron preparar los comprobantes.')),
    );
  }

  /** «Subir a Xubio» desde un control: el CSV que bajó ARCA, solo con las partidas faltantes (sin reescribirlas). */
  csvXubio(id: string, indice: number, operacion: 'Ventas' | 'Compras', excluir: string[]): Promise<{ resultados: ResultadoConversion[] }> {
    return firstValueFrom(
      this.http
        .post<{ resultados: ResultadoConversion[] }>(`${this.url}/ejecuciones/${id}/clientes/${indice}/csv-xubio`, { operacion, excluir })
        .pipe(errorLegible('No se pudo armar el archivo con el CSV de ARCA.')),
    );
  }

  /** Carga en Xubio, por su API, los comprobantes del CSV de ARCA que va en el .zip. */
  cargarEnXubio(cliente: string, operacion: 'Ventas' | 'Compras', zip: string, original?: { nombre: string }, repetir = false): Promise<ResultadoCargaXubio> {
    return firstValueFrom(
      this.http.post<ResultadoCargaXubio>(`${this.url}/convertir-aux/xubio`, { cliente, operacion, zip, original: !!original, nombre: original?.nombre ?? null, repetir }).pipe(errorLegible('No se pudo subir a Xubio.')),
    );
  }

  // Actualización de la app (GitHub Releases)
  actualizacion(): Promise<InfoActualizacion> {
    return firstValueFrom(this.http.get<InfoActualizacion>(`${this.url}/actualizacion`));
  }
  instalarActualizacion(): Promise<EstadoActualizacion> {
    return firstValueFrom(
      this.http.post<EstadoActualizacion>(`${this.url}/actualizacion/instalar`, {}).pipe(errorLegible('No se pudo actualizar.')),
    );
  }
  estadoActualizacion(): Promise<EstadoActualizacion> {
    return firstValueFrom(this.http.get<EstadoActualizacion>(`${this.url}/actualizacion/estado`));
  }

  // Ajustes
  ajustes(): Promise<Ajustes> {
    return firstValueFrom(this.http.get<Ajustes>(`${this.url}/ajustes`));
  }
  /** El backend (en esta PC) aprieta Ctrl+V en Gmail cuando se abre. */
  pegarMail(): Promise<void> {
    return firstValueFrom(this.http.post<void>(`${this.url}/mail/pegar`, {}));
  }
  /** Deja el mail en «Borradores» de Gmail (no lo manda). Devuelve la casilla donde quedó y, si hay algo para revisar, un aviso. */
  guardarBorrador(mail: BorradorMail): Promise<{ cuenta: string; aviso: string }> {
    return firstValueFrom(this.http.post<{ cuenta: string; aviso: string }>(`${this.url}/mail/borrador`, mail).pipe(errorLegible('No se pudo guardar el borrador.')));
  }
  estadoGmail(): Promise<EstadoGmail> {
    return firstValueFrom(this.http.get<EstadoGmail>(`${this.url}/ajustes/gmail`));
  }
  /** Abre Google en el navegador de la PC para elegir la casilla y tocar «Permitir». */
  conectarGmail(sugerida: string): Promise<EstadoGmail> {
    return firstValueFrom(this.http.post<EstadoGmail>(`${this.url}/ajustes/gmail/conectar`, { sugerida }).pipe(errorLegible('No se pudo abrir Google.')));
  }
  remitenteGmail(remitente: string): Promise<EstadoGmail> {
    return firstValueFrom(this.http.put<EstadoGmail>(`${this.url}/ajustes/gmail/remitente`, { remitente }).pipe(errorLegible('No se pudo guardar esa dirección.')));
  }
  /** El JSON del cliente «App de escritorio» de Google Cloud. */
  credencialesGmail(json: unknown): Promise<EstadoGmail> {
    return firstValueFrom(this.http.put<EstadoGmail>(`${this.url}/ajustes/gmail/credenciales`, json).pipe(errorLegible('No se pudo cargar el archivo.')));
  }
  borrarGmail(): Promise<EstadoGmail> {
    return firstValueFrom(this.http.delete<EstadoGmail>(`${this.url}/ajustes/gmail`).pipe(errorLegible('No se pudo desconectar la cuenta.')));
  }
  /** Con el que el bot importa lo que la API de Xubio no acepta. */
  guardarUsuarioXubio(usuario: string, clave: string): Promise<void> {
    return firstValueFrom(this.http.put<void>(`${this.url}/ajustes/xubio`, { usuario, clave }).pipe(errorLegible('No se pudo guardar el usuario de Xubio.')));
  }
  olvidarXubio(): Promise<void> {
    return firstValueFrom(this.http.delete<void>(`${this.url}/ajustes/xubio`));
  }
  estadoGemini(): Promise<EstadoGemini> {
    return firstValueFrom(this.http.get<EstadoGemini>(`${this.url}/ajustes/gemini`));
  }
  /** Google la prueba antes de guardarla: si la rechaza, tira el error con el motivo. */
  guardarGemini(clave: string): Promise<EstadoGemini> {
    return firstValueFrom(
      this.http.put<EstadoGemini>(`${this.url}/ajustes/gemini`, { clave }).pipe(errorLegible('No se pudo guardar la clave.')),
    );
  }
  borrarGemini(): Promise<EstadoGemini> {
    return firstValueFrom(this.http.delete<EstadoGemini>(`${this.url}/ajustes/gemini`).pipe(errorLegible('No se pudo borrar la clave.')));
  }

  // Ejecuciones
  ejecuciones(): Promise<ResumenEjecucion[]> {
    return firstValueFrom(this.http.get<ResumenEjecucion[]>(`${this.url}/ejecuciones`));
  }
  /** Solo del historial: los archivos del control quedan en sus carpetas. */
  eliminarEjecucion(id: string): Promise<void> {
    return firstValueFrom(this.http.delete<void>(`${this.url}/ejecuciones/${id}`).pipe(errorLegible('No se pudo borrar el control del historial.')));
  }
  /** Anota que los faltantes de esa operación ya se cargaron (`como` null lo deshace). */
  marcarSubido(id: string, indice: number, operacion: 'Ventas' | 'Compras', como: 'xubio' | 'manual' | null): Promise<ResumenEjecucion> {
    return firstValueFrom(
      this.http
        .post<ResumenEjecucion>(`${this.url}/ejecuciones/${id}/clientes/${indice}/subido`, { operacion, como })
        .pipe(errorLegible('No se pudo anotar en el historial.')),
    );
  }
  activa(): Promise<ResumenEjecucion | null> {
    return firstValueFrom(this.http.get<ResumenEjecucion | null>(`${this.url}/ejecuciones/activa`));
  }
  /** Arranca un control. Los errores llegan como `ErrorApi`, listos para mostrar. */
  /** El Libro IVA del sistema del cliente (los que no usan Xubio), en base64. */
  subirLibroPropio(nombre: string, contenido: string): Promise<LibroPropioSubido> {
    return firstValueFrom(
      this.http.post<LibroPropioSubido>(`${this.url}/libros-propios`, { nombre, contenido }).pipe(errorLegible('No se pudo cargar el Libro IVA.')),
    );
  }
  iniciar(pedido: PedidoEjecucion): Promise<DetalleEjecucion> {
    return firstValueFrom(
      this.http.post<DetalleEjecucion>(`${this.url}/ejecuciones`, pedido).pipe(timeout(ESPERA_INICIAR_MS), errorLegible('No se pudo iniciar el control.')),
    );
  }
  ejecucion(id: string, logDesde = 0): Promise<DetalleEjecucion> {
    return firstValueFrom(this.http.get<DetalleEjecucion>(`${this.url}/ejecuciones/${id}`, { params: { log_desde: logDesde } }));
  }
  responder(id: string, accion: AccionPausa): Promise<ResumenEjecucion> {
    return firstValueFrom(this.http.post<ResumenEjecucion>(`${this.url}/ejecuciones/${id}/respuesta`, { accion }));
  }
  cancelar(id: string): Promise<ResumenEjecucion> {
    return firstValueFrom(this.http.post<ResumenEjecucion>(`${this.url}/ejecuciones/${id}/cancelar`, {}));
  }
  /** Para al terminar el paso en curso; lo que falta se sigue con `reanudar`. */
  frenar(id: string): Promise<ResumenEjecucion> {
    return firstValueFrom(this.http.post<ResumenEjecucion>(`${this.url}/ejecuciones/${id}/frenar`, {}));
  }
  reanudar(id: string): Promise<ResumenEjecucion> {
    return firstValueFrom(this.http.post<ResumenEjecucion>(`${this.url}/ejecuciones/${id}/reanudar`, {}));
  }
  /** Escribe los datos de ARCA elegidos en el Libro IVA, vuelve a cruzar y devuelve el control nuevo. */
  aplicarCambios(id: string, cambios: CambioElegido[]): Promise<ResultadoAplicar> {
    return firstValueFrom(
      this.http.post<ResultadoAplicar>(`${this.url}/ejecuciones/${id}/aplicar-cambios`, { cambios }).pipe(errorLegible('No se pudieron aplicar los cambios.')),
    );
  }

  /** Las partidas de ARCA no encontradas en el Libro IVA, leídas de la hoja «Faltantes» de cada AUX. */
  faltantes(id: string, indice: number): Promise<FaltantesExcel> {
    return firstValueFrom(this.http.get<FaltantesExcel>(`${this.url}/ejecuciones/${id}/clientes/${indice}/faltantes`));
  }

  /** Los hallazgos del control en un .xlsx, como registro; con cliente, solo los suyos. */
  hallazgosExcel(id: string, cliente: string | null, bloques: BloqueRegistro[]): Promise<{ nombre: string; contenido: string }> {
    return firstValueFrom(this.http.post<{ nombre: string; contenido: string }>(`${this.url}/ejecuciones/${id}/hallazgos-excel`, { cliente, bloques }));
  }

  /** Las partidas de ARCA no encontradas en un .xlsx (formato «Mis Comprobantes»), para adjuntar al mail. */
  faltantesExcel(id: string, indice: number, operacion: string | null): Promise<{ nombre: string; contenido: string }> {
    const params: Record<string, string> = operacion ? { operacion } : {};
    return firstValueFrom(this.http.get<{ nombre: string; contenido: string }>(`${this.url}/ejecuciones/${id}/clientes/${indice}/faltantes-excel`, { params }));
  }

  /** Un archivo del control como Blob, para bajarlo por el navegador (la descarga lleva los encabezados de sesión). */
  /** El Excel o CSV del control como tabla (el ojo de «Archivos»), sin descargarlo. */
  vistaArchivo(id: string, indice: number, nombre: string): Promise<VistaDeArchivo> {
    return firstValueFrom(
      this.http
        .get<VistaDeArchivo>(`${this.url}/ejecuciones/${id}/clientes/${indice}/archivos/${encodeURIComponent(nombre)}/vista`)
        .pipe(errorLegible('No se pudo abrir el archivo.')),
    );
  }
  archivo(id: string, indice: number, nombre: string): Promise<Blob> {
    return firstValueFrom(this.http.get(`${this.url}/ejecuciones/${id}/clientes/${indice}/archivos/${encodeURIComponent(nombre)}`, { responseType: 'blob' }));
  }
  /**
   * Con el backend en esta PC: abre la ventana de Windows para elegir la carpeta y
   * copia ahí los archivos del cliente (<elegida>/mmaaaa/Control de facturas/N° control).
   * Si se cierra sin elegir, vuelve `cancelado` y no se copia nada.
   */
  exportar(id: string, indice: number): Promise<ResultadoExportar> {
    return firstValueFrom(
      this.http
        .post<ResultadoExportar>(`${this.url}/ejecuciones/${id}/clientes/${indice}/exportar`, {}, { params: { ventana: true } })
        .pipe(errorLegible('No se pudieron guardar los archivos.')),
    );
  }
  /** Todos los archivos del cliente en un .zip con Cliente/mmaaaa/Control de facturas/N° control. */
  zip(id: string, indice: number): Promise<Blob> {
    return firstValueFrom(this.http.get(`${this.url}/ejecuciones/${id}/clientes/${indice}/archivos.zip`, { responseType: 'blob' }));
  }
}

export interface ResultadoPrecarga {
  agregados: string[];
  ya_estaban: string[];
  /** true si se reutilizó la clave fiscal de un cliente con el mismo CUIT de ingreso. */
  con_clave: boolean;
  /** Precargados que ya estaban sin clave y se completaron con la compartida. */
  completados: string[];
  /** El CUIT con el que entran a ARCA todos los precargados. */
  cuit_ingreso: string;
  clientes: Cliente[];
}

/** Iniciar valida credenciales y crea carpetas: más de 30 s es que el servidor no responde. */
const ESPERA_INICIAR_MS = 30_000;

/**
 * Operador de RxJS que traduce cualquier falla del pedido a un `ErrorApi` con un
 * mensaje que entiende el contador (sin códigos), y guarda el detalle técnico.
 */
export function errorLegible<T>(porDefecto: string) {
  return (fuente: Observable<T>): Observable<T> =>
    fuente.pipe(catchError((e: unknown) => throwError(() => traducirError(e, porDefecto))));
}

export function traducirError(e: unknown, porDefecto: string): ErrorApi {
  if (e instanceof ErrorApi) return e;
  if (e instanceof TimeoutError) {
    return new ErrorApi('El servidor tardó demasiado en responder. Revisá que el backend esté funcionando y probá de nuevo.', 'Timeout esperando la respuesta del servidor.', 0);
  }
  if (!(e instanceof HttpErrorResponse)) {
    return new ErrorApi(porDefecto, e instanceof Error ? e.message : String(e), 0);
  }
  const detalle = e.error?.detail;
  const delBackend = typeof detalle === 'string' ? detalle : typeof detalle?.mensaje === 'string' ? detalle.mensaje : '';
  const cuerpo = typeof e.error === 'string' ? e.error : JSON.stringify(e.error ?? {}, null, 2);
  const tecnico = `HTTP ${e.status} ${e.statusText || ''} · ${e.url ?? ''}
${cuerpo}`.trim();
  let mensaje: string;
  if (e.status === 0) mensaje = 'No se pudo hablar con el servidor. Revisá que el backend esté corriendo.';
  else if (e.status === 401 || e.status === 403) mensaje = delBackend || 'No tenés permiso para hacer esto.';
  else if (e.status === 404) mensaje = delBackend || 'No se encontró lo que se pidió en el servidor.';
  // Un 500 con mensaje propio del backend («No se pudo volver a cruzar…») dice
  // qué pasó: se muestra. Sin mensaje es un error no previsto.
  else if (e.status >= 500) mensaje = delBackend || 'El servidor tuvo un error interno. Probá de nuevo; si sigue, pasá el detalle técnico.';
  else mensaje = delBackend || porDefecto;
  return new ErrorApi(mensaje, tecnico, e.status);
}

export interface ResultadoExportar {
  /** Se cerró la ventana sin elegir carpeta: no se copió nada (y no vienen los demás campos). */
  cancelado?: boolean;
  /** Dónde quedaron (…\Cliente\mmaaaa\Control de facturas\N° control). */
  carpeta: string;
  elegida: boolean;
  copiados: string[];
  /** Los que no se pudieron copiar (por ejemplo, abiertos en Excel). */
  fallas: { nombre: string; motivo: string }[];
}

export interface ProductoXubio {
  nombre: string;
  codigo: string;
}

export interface ProductosXubio {
  Compras: ProductoXubio[];
  Ventas: ProductoXubio[];
  Proveedores?: { nombre: string; cuit: string }[];
  Percepciones?: { nombre: string }[];
  actualizado: string | null;
}

/** Cómo le fue a cada comprobante. `revisar`: se cargó con diferencias; `dudoso`: no se sabe si quedó; `pendiente`: es para el bot y no se pudo subir. */
export interface ComprobanteCargado {
  numero: string;
  nombre: string;
  estado: 'creado' | 'ya_estaba' | 'revisar' | 'dudoso' | 'pendiente' | 'error';
  mensaje: string;
  carril: 'api' | 'bot';
  /** Por qué fue por el bot. */
  motivo: string;
  /** El bot ya lo subió (o quizás): se repite solo si la persona lo pide. */
  repetible: boolean;
}

/** Los renglones a mostrar después de subir: los que no entraron bien y los avisos. */
export function detalleDeCarga(r: ResultadoCargaXubio): string[] {
  return [
    ...r.comprobantes.filter((c) => c.estado !== 'creado' && c.estado !== 'ya_estaba').map((c) => `${c.numero}${c.nombre ? ` (${c.nombre})` : ''}: ${[c.motivo, c.mensaje].filter(Boolean).join('. ')}`),
    ...r.avisos,
  ];
}

/** Lo que hay que preguntar antes de repetir algo que el bot ya subió, o null si no hay nada. */
export function preguntaRepetir(r: ResultadoCargaXubio): string[] | null {
  const lista = r.comprobantes.filter((c) => c.repetible).map((c) => `${c.numero}: ${c.mensaje}`);
  return lista.length ? [...lista, 'Repetilos solo si miraste en Xubio y no están: si están, quedan dos veces.'] : null;
}

/** Cuántos fueron por la API o por el bot y cómo terminaron. */
export interface CarrilXubio {
  total: number;
  exitosos: number;
  ya_estaban: number;
  errores: number;
  sin_confirmar: number;
  pendientes: number;
}

export interface ResultadoCargaXubio {
  cliente: string;
  operacion: string;
  archivo: string;
  /** true: están todos en Xubio · false: no se cargó ninguno · null: una parte, o hay algo para revisar. */
  importado: boolean | null;
  /** «3 comprobantes cargados, 1 ya estaba en Xubio.» */
  mensaje: string;
  comprobantes: ComprobanteCargado[];
  /** Lo que se resolvió solo y conviene mirar (proveedores creados, producto elegido). */
  avisos: string[];
  /** La carga guardada: /xubio/lotes/{lote}. */
  lote: string;
  resumen: {
    api: CarrilXubio;
    bot: CarrilXubio;
    /** Proveedores o clientes que se dieron de alta en Xubio. */
    creados: { tipo: 'proveedor' | 'cliente'; nombre: string; documento: string; condicion: string }[];
    rechazos: { numero: string; nombre: string; carril: 'api' | 'bot'; estado: string; motivo: string }[];
  };
  log: string[];
}
