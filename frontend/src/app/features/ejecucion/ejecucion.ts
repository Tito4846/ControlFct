import { Component, computed, effect, inject, input, signal, untracked, viewChild } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { periodoLegible, tamanoLegible } from '../../core/fechas';
import { Advertencia, ArchivoGenerado, ClienteEjecucion, Corregido, FilaFaltanteExcel, PasoEjecucion, Subido, estaActiva, mensajeDeError } from '../../core/models';
import { cantidadAr, importeAr, pesosAr } from '../../core/formato';
import { descargarBlob, guardarEnCarpeta, nombreCarpeta, puedeElegirCarpeta } from '../../core/descargar';
import { Reintento, reintentoDe } from '../../core/reintento';
import { ApiService } from '../../core/services/api.service';
import { EjecucionStore } from '../../core/services/ejecucion.store';
import { PerspectivaService } from '../../core/services/perspectiva.service';
import { auxDe } from '../../core/services/subida-xubio.service';
import { Alerta } from '../../core/ui/alerta';
import { Encabezado } from '../../core/ui/encabezado';
import { AlertasService } from '../../core/ui/alertas.service';
import { ToastService } from '../../core/ui/toast';
import { VistaArchivo, VistaDeArchivo } from '../../core/ui/vista-archivo';
import {
  ContextoVentana,
  FaltantesDelExcel,
  HojasExcel,
  FilaFaltante,
  MailArmado,
  asuntoDe,
  CambioPar,
  cambiosDisponibles,
  claveExcel,
  contarErrores,
  esPrioridad,
  faltanteDesdeExcel,
  faltantesParaCargar,
  filasDelExcel,
  destildarLiquidaciones,
  avisarBorrador,
  avisoMail,
  mostrarVentanaDeErrores,
  registroDeHallazgos,
} from './ventana-errores';
import { CorreccionElegida, elegirParaAplicar, estaIncluida, excluidasDe, guardarPrecarga, incluir, paraAplicar } from './seleccion';
import { GRUPOS, Tarea, aCorregir, tareasDe } from './tareas';
import { sinXubio } from './sin-xubio';
import { HistorialControles } from './historial-controles';
import { HistorialLista } from './historial-lista';
import { BorradorGmail } from './borrador-gmail';
import { RegistroControl } from './registro-control';
import { ClientesStore } from '../../core/services/clientes.store';
import { ETIQUETA_ARCHIVO, Etapa, EstadoEtapa, INSIGNIA_CLIENTE, INSIGNIA_EJECUCION, Insignia, TEXTO_ETAPA, avanceDe, etapasDe } from './ejecucion.reglas';

/** Un paso que terminó mal o con avisos: lo único que se muestra del detalle si algo falló. */
interface Problema {
  nivel: 'error' | 'aviso';
  /** El paso («ARCA · Compras»): para encontrar su tarea. */
  etiqueta: string;
  titulo: string;
  mensaje: string;
}

/** Lo que pinta cada acordeón: el cliente ya resumido en etapas, avance y problemas. */
interface ClienteVista {
  indice: number;
  nombre: string;
  insignia: Insignia;
  etapas: Etapa[];
  avance: number;
  /** El paso que corre ahora en este cliente («ARCA · Compras»). */
  pasoActual: string | null;
  conError: boolean;
  problemas: Problema[];
  /** Tareas sin tildar de este cliente (se hacen en la pestaña «Qué hay que hacer»). */
  pendientes: number;
  carpeta: string;
  archivos: ArchivoGenerado[];
  /** Los archivos en bloques: Excel, CSV y el resto (cada uno con su título). */
  gruposArchivos: GrupoArchivos[];
  origen: ClienteEjecucion;
}

function problemasDe(pasos: readonly PasoEjecucion[]): Problema[] {
  return pasos
    .filter((p) => p.estado === 'error' || (p.estado === 'aviso' && !!p.mensaje))
    .map((p) => ({
      nivel: p.estado === 'error' ? ('error' as const) : ('aviso' as const),
      etiqueta: p.etiqueta,
      titulo: `${p.etiqueta} ${p.estado === 'error' ? 'falló' : 'terminó con avisos'}`,
      mensaje: p.mensaje || 'El bot no informó el motivo.',
    }));
}

/**
 * El monitoreo de un control: estado global, un acordeón por cliente con su
 * línea de tiempo (ARCA -> Xubio -> Auditoría).
 * El registro técnico de los bots no se muestra: queda en debug_log.txt.
 *
 * Los datos llegan del `EjecucionStore`, que consulta al backend cada poco más
 * de un segundo mientras el control está activo. Sin id en la dirección se
 * muestra la ejecución en curso o, si no hay, la última.
 */
@Component({
  selector: 'app-ejecucion',
  imports: [RouterLink, Alerta, VistaArchivo, Encabezado, HistorialControles, HistorialLista, RegistroControl, BorradorGmail],
  templateUrl: './ejecucion.html',
})
export class EjecucionPantalla {
  private readonly api = inject(ApiService);
  private readonly router = inject(Router);
  private readonly toast = inject(ToastService);
  private readonly alertas = inject(AlertasService);
  protected readonly store = inject(EjecucionStore);
  private readonly clientesStore = inject(ClientesStore);
  /** Empleado: sin nada de Nuevo control (reintentar, «Volver a correr»); cancelar y responder bloqueados; descargar sí. */
  protected readonly perspectiva = inject(PerspectivaService);

  /** De la ruta /ejecuciones/:id. */
  readonly id = input<string>();

  protected readonly insigniaEjecucion = INSIGNIA_EJECUCION;
  protected readonly etiquetaArchivo = ETIQUETA_ARCHIVO;
  protected readonly textoEtapa = TEXTO_ETAPA;
  /** Verde terminado, azul (con latido) procesando, gris pendiente. */
  protected readonly claseEtapa: Record<EstadoEtapa, string> = {
    ok: 'mf-badge mf-badge-ok',
    procesando: 'mf-badge mf-badge-acento',
    pendiente: 'mf-badge mf-badge-tenue',
    omitido: 'mf-badge mf-badge-tenue',
    aviso: 'mf-badge mf-badge-aviso',
    error: 'mf-badge mf-badge-error',
  };
  protected readonly tamanoLegible = tamanoLegible;

  protected readonly descargando = signal<string | null>(null);
  protected readonly errorDescarga = signal<string | null>(null);
  /** Clientes con la carpeta de archivos plegada (por nombre): de entrada, todas abiertas. */
  private readonly carpetasPlegadas = signal<ReadonlySet<string>>(new Set());

  protected readonly ej = this.store.actual;
  protected readonly activa = computed(() => estaActiva(this.ej()?.estado));

  // --- Pestañas: «Qué hay que hacer» y «Clientes y archivos» ----------------------------

  /** Lo que eligió el usuario; null = la que conviene (las tareas, si hay). */
  protected readonly pestana = signal<'tareas' | 'clientes' | null>(null);
  /** Lo que eligió el usuario en las píldoras: un cliente o «Todos» (null); undefined = todavía nada. */
  private readonly eleccionCliente = signal<string | null | undefined>(undefined);
  /**
   * Las tareas de un solo cliente (null = todos). Sin elección, la lista arranca en
   * el primer cliente con pendientes (o el primero): no se mezclan empresas.
   */
  protected readonly filtroCliente = computed<string | null>(() => {
    const clientes = this.clientesConTareas();
    if (clientes.length < 2) return null;
    const e = this.eleccionCliente();
    if (e === null || (e !== undefined && clientes.includes(e))) return e;
    return clientes.find((c) => this.pendientesDe(c) > 0) ?? clientes[0];
  });
  protected elegirCliente(cliente: string | null): void {
    this.eleccionCliente.set(cliente);
  }
  /** Las tareas que se ven (las del cliente elegido) y cuántas faltan: para «quedan X de Y». */
  protected readonly tareasVista = computed(() => {
    const solo = this.filtroCliente();
    return solo ? this.tareas().filter((t) => t.cliente === solo) : this.tareas();
  });
  protected readonly pendientesVista = computed(() => this.tareasVista().length);

  /** Terminado y con algo para hacer o ya corregido: hay pestañas. */
  protected readonly hayTareas = computed(() => !this.activa() && (this.tareas().length > 0 || this.corregidos().length > 0));
  protected readonly vista = computed(() => (this.hayTareas() ? (this.pestana() ?? 'tareas') : 'clientes'));

  /** «Ver sus tareas» desde un cliente: la pestaña de tareas con solo las de él. */
  protected verTareasDe(cliente: string): void {
    this.eleccionCliente.set(cliente);
    this.pestana.set('tareas');
    this.alInicio();
  }

  protected pendientesDe(cliente: string): number {
    return this.tareas().filter((t) => t.cliente === cliente).length;
  }

  /** El cliente que se está procesando ahora (mientras corre). */
  protected readonly clienteEnCurso = computed(() => this.ej()?.detalle_clientes.find((c) => c.estado === 'en_curso')?.nombre ?? null);

  /** El paso que corre ahora («ARCA · Compras»), para saber qué está haciendo el bot. */
  protected readonly pasoEnCurso = computed(
    () => this.ej()?.detalle_clientes.find((c) => c.estado === 'en_curso')?.pasos.find((p) => p.estado === 'en_curso')?.etiqueta ?? null,
  );

  // --- Encabezado ---------------------------------------------------------------------

  /** «Control de octubre 2026». */
  protected readonly titulo = computed(() => {
    const p = this.ej()?.parametros;
    return p ? `Control de ${periodoLegible(p.desde, p.hasta)}` : '';
  });

  /** «Iniciado el 17/11/26 18:05 · Ventas y Compras · 3 clientes» (con uno solo, su nombre). */
  protected readonly bajada = computed(() => {
    const e = this.ej();
    if (!e) return '';
    const ops = [e.parametros.ventas && 'Ventas', e.parametros.compras && 'Compras'].filter(Boolean).join(' y ');
    return [
      `Iniciado el ${this.fechaCorta(e.creada)}`,
      ops,
      e.detalle_clientes.length === 1 ? e.detalle_clientes[0].nombre : `${e.clientes} clientes`,
    ]
      .filter(Boolean)
      .join(' · ');
  });

  // --- Qué hay que hacer: los hallazgos como tareas para tildar --------------------------

  /** Los hallazgos y, si la hoja del Excel tiene faltantes sin hallazgo, uno armado desde la hoja. */
  protected readonly tareas = computed(() =>
    this.activa() ? [] : tareasDe([...(this.ej()?.advertencias ?? []), ...this.faltantesSoloEnHoja()], this.esPropio),
  );

  // --- Clientes sin Xubio (MATERIALES SAN FERNANDO) -----------------------------------

  /** Los que se controlaron contra el Libro IVA de su sistema: en pantalla no hay Xubio. */
  private readonly propios = computed(() => new Set(this.ej()?.parametros?.libro_propio ?? []));
  protected readonly esPropio = (cliente: string): boolean => this.propios().has(cliente);
  /** Todo el control es de clientes sin Xubio. */
  protected readonly todoPropio = computed(() => {
    const c = this.ej()?.detalle_clientes ?? [];
    return c.length > 0 && c.every((x) => this.esPropio(x.nombre));
  });
  /** Etiqueta del archivo: lo que la auditoría copió como libro es «Libro IVA», no «Xubio». */
  protected etiquetaDe(cliente: string, tipo: string): string {
    return tipo === 'xubio' && this.esPropio(cliente) ? 'Libro IVA' : (this.etiquetaArchivo[tipo] ?? tipo);
  }
  /** Las tareas no se tildan a mano: desaparecen cuando el control vuelve a correr y ya no aparecen. */
  protected readonly pendientes = computed(() => this.tareas().length);
  protected readonly gruposTareas = computed(() => {
    const visibles = this.tareasVista();
    const textos = visibles.every((t) => this.esPropio(t.cliente)) ? (t: string) => sinXubio(t.replace(/ en Xubio/g, ' en el sistema del cliente')) : (t: string) => t;
    return GRUPOS.map((g) => ({ ...g, titulo: textos(g.titulo), ayuda: textos(g.ayuda), tareas: visibles.filter((t) => t.grupo === g.id) })).filter((g) => g.tareas.length);
  });

  /** Cuántos comprobantes coinciden y cuántos hay para cargar, corregir y consultar (los del cliente elegido). */
  protected readonly cifras = computed(() => {
    const solo = this.filtroCliente();
    const resumenes = (this.ej()?.resumenes ?? []).filter((r) => !solo || r.cliente === solo);
    const arca = resumenes.reduce((n, r) => n + r.arca, 0);
    const coinciden = resumenes.reduce((n, r) => n + r.coinciden, 0);
    const comprobantes = (grupo: Tarea['grupo']) =>
      this.tareasVista()
        .filter((t) => t.grupo === grupo && t.advertencia.total > 0)
        .reduce((n, t) => n + (t.advertencia.tipo === 'faltante_en_xubio' ? this.faltantesDe(t.advertencia).length || t.advertencia.total : aCorregir(t.advertencia)), 0);
    const graves = this.tareasVista().filter((t) => t.advertencia.gravedad === 'grave').length;
    const cifra = (titulo: string, n: number, tono: string, detalle = '') => ({ titulo, valor: cantidadAr(n), tono: n ? tono : 'cero', detalle });
    return [
      ...(graves ? [cifra('Errores graves', graves, 'error')] : []),
      ...(arca ? [cifra('Están en ARCA y en el libro', coinciden, 'ok', `de ${cantidadAr(arca)}`)] : []),
      cifra('Para cargar', comprobantes('prioridad'), 'acento'),
      cifra('Para corregir', comprobantes('xubio'), 'error'),
      cifra('Para consultar', comprobantes('cliente'), 'aviso'),
    ];
  });

  protected readonly importeAr = importeAr;

  /** IVA y total de lo tildado para subir (de todo, en los clientes sin Xubio). Las NC restan. */
  protected totalDe(a: Advertencia, filas: readonly FilaFaltante[]): { iva: number; total: number } {
    const van = this.esPropio(a.cliente) ? filas : filas.filter((f) => this.incluida(a, f));
    const r = (n: number) => Math.round(n * 100) / 100;
    return { iva: r(van.reduce((n, f) => n + f.montos.iva, 0)), total: r(van.reduce((n, f) => n + f.montos.total, 0)) };
  }

  /** Las listas de comprobantes que se abrieron o cerraron a mano; si no, solo la primera está abierta. */
  private readonly listas = signal<ReadonlyMap<string, boolean>>(new Map());

  protected listaAbierta(clave: string, porDefecto: boolean): boolean {
    return this.listas().get(clave) ?? porDefecto;
  }

  protected alternarLista(clave: string, abierta: boolean): void {
    this.listas.update((m) => new Map(m).set(clave, abierta));
  }
  /** Para el filtro: los clientes que tienen tareas. */
  protected readonly clientesConTareas = computed(() => [...new Set(this.tareas().map((t) => t.cliente))]);

  // --- Aplicar cambios: solo si se pide (elegir con checkbox, corregir con el botón) --

  /** Los pares de «Error» que se pueden corregir con el dato de ARCA. */
  protected readonly cambios = computed(() => (this.activa() ? [] : cambiosDisponibles(this.ej()?.advertencias ?? [])));
  /** Los tildados (se guardan en este navegador, por control). */
  protected readonly seleccionados = computed(() => {
    const id = this.ej()?.id;
    return this.cambios().filter((c) => paraAplicar(id, c.clave));
  });
  /** Esperando al servidor: los checkboxes y el botón quedan bloqueados. */
  protected readonly aplicando = signal(false);

  protected cambiosDe(a: Advertencia): CambioPar[] {
    return this.cambios().filter((c) => c.datos.cliente === a.cliente && c.datos.operacion === a.operacion && TIPO_CAMPO[a.tipo] === c.datos.campo);
  }

  protected elegidos(a: Advertencia): number {
    const id = this.ej()?.id;
    return this.cambiosDe(a).filter((c) => paraAplicar(id, c.clave)).length;
  }

  protected alternarCambios(a: Advertencia, ev: Event): void {
    if (!this.perspectiva.canEdit() || this.aplicando()) return;
    elegirParaAplicar(this.ej()?.id, this.cambiosDe(a).map((c) => c.clave), (ev.target as HTMLInputElement).checked);
  }

  /** Lo que ya dejó «Aplicar cambios» en el Libro IVA y su AUX, por cliente y operación. */
  protected readonly corregidos = computed(() =>
    (this.ej()?.detalle_clientes ?? []).flatMap((c, indice) =>
      (['Compras', 'Ventas'] as const)
        .map((op) => ({ indice, cliente: c.nombre, operacion: op, dato: c.corregidos?.[op] }))
        .filter((x): x is { indice: number; cliente: string; operacion: 'Compras' | 'Ventas'; dato: Corregido } => !!x.dato?.cambios.length)
        .map((x) => ({ ...x, cambios: x.dato.cambios.map(textoArreglo) })),
    ),
  );

  /**
   * Manda los tildados al servidor: corrige el Libro IVA, vuelve a cruzar y devuelve el
   * control nuevo. Recién con esa respuesta cambia la pantalla.
   */
  protected async aplicarCambios(): Promise<void> {
    const e = this.ej();
    const elegidos = this.seleccionados();
    if (!e || !elegidos.length || this.aplicando() || !this.perspectiva.canEdit()) return;
    this.aplicando.set(true);
    try {
      const r = await this.api.aplicarCambios(e.id, elegidos.map((c) => c.datos));
      const conError = r.resultados.filter((x) => x.error);
      // Los de una operación que falló (por ejemplo, Excel abierto) quedan tildados
      // para reintentar; los demás ya se aplicaron.
      const fallaron = new Set(conError.map((x) => `${x.cliente}|${x.operacion}`));
      elegirParaAplicar(
        e.id,
        elegidos.filter((c) => !fallaron.has(`${c.datos.cliente}|${c.datos.operacion}`)).map((c) => c.clave),
        false,
      );
      this.store.reemplazar(r.ejecucion);
      void this.cargarHojas(e.id);
      const aplicados = r.resultados.reduce((n, x) => n + x.aplicados, 0);
      const fallidos = r.resultados.flatMap((x) => x.no_aplicados);
      if (aplicados) {
        this.toast.ok(
          'Excel actualizado',
          `Se ${aplicados === 1 ? 'actualizó 1 comprobante' : `actualizaron ${aplicados} comprobantes`} en el Libro IVA y se re-chequeó el control.`,
        );
      } else {
        this.toast.aviso('No se aplicó ningún cambio', 'Ningún comprobante elegido se pudo corregir: mirá el motivo de cada uno.');
      }
      for (const x of conError) this.toast.aviso(`${x.cliente} · ${x.operacion}: no se aplicó`, x.error ?? '');
      if (fallidos.length) {
        this.toast.aviso(
          `${fallidos.length} ${fallidos.length === 1 ? 'cambio no se aplicó' : 'cambios no se aplicaron'}`,
          fallidos.map((f) => `${f.comprobante || f.numero}: ${f.motivo}`).join(' '),
        );
      }
    } catch (err) {
      void this.alertas.mostrarErrorHumano('No se pudieron aplicar los cambios', '', mensajeDeError(err));
    } finally {
      this.aplicando.set(false);
    }
  }

  /** Para la ventana de hallazgos: cuántos hay tildados y el botón. */
  private readonly aplicarDesdeVentana = {
    contar: () => this.seleccionados().length,
    alAplicar: () => void this.aplicarCambios(),
  };

  /** El destino del botón de la tarea; el empleado no ve los que arman un control nuevo. */
  protected destinoVisible(t: Tarea): Tarea['destino'] {
    const d = t.destino;
    return d && ('ruta' in d || this.perspectiva.canEdit()) ? d : undefined;
  }

  /** El botón de la tarea: una pantalla de la app o un control nuevo solo con ese cliente. */
  protected irA(t: Tarea): void {
    const d = this.destinoVisible(t);
    if (!d) return;
    if ('ruta' in d) {
      void this.router.navigate([d.ruta]);
      return;
    }
    const e = this.ej();
    if (!e) return;
    const p = e.parametros;
    const reintento = { clientes: [t.cliente], desde: p.desde, hasta: p.hasta, ventas: p.ventas, compras: p.compras, creada: e.creada };
    void this.router.navigate(['/control'], { state: { reintento } });
  }

  // --- «Ya los subí»: lo que se cargó, hasta que otro control lo confirme --------------

  protected subidoDe(a: Advertencia): Subido | null {
    const c = this.ej()?.detalle_clientes.find((x) => x.nombre === a.cliente);
    return (a.operacion && c?.subidos?.[a.operacion]) || null;
  }

  protected textoSubido(a: Advertencia, s: Subido): string {
    return `${this.esPropio(a.cliente) ? 'Cargado en el sistema del cliente' : 'Subido a Xubio'} el ${this.fechaCorta(s.fecha)}`;
  }

  protected readonly marcando = signal(false);

  protected async marcarSubido(a: Advertencia, si: boolean): Promise<void> {
    const e = this.ej();
    const indice = e?.detalle_clientes.findIndex((c) => c.nombre === a.cliente) ?? -1;
    if (!e || indice < 0 || !a.operacion || this.marcando() || !this.perspectiva.canEdit()) return;
    this.marcando.set(true);
    try {
      await this.store.marcarSubido(e.id, indice, a.operacion, si ? 'manual' : null);
    } catch (err) {
      this.toast.error('No se pudo anotar', mensajeDeError(err));
    } finally {
      this.marcando.set(false);
    }
  }

  /** Nuevo control ya armado con ese cliente, período y operación, para confirmar lo subido. */
  protected volverAControlar(a: Advertencia): void {
    const e = this.ej();
    if (!e || !this.perspectiva.canEdit()) return;
    // El período que tuvo ese cliente (puede ser propio), no el general del control.
    const suyo = this.store.historial().find((h) => h.id === e.id)?.operaciones?.find((o) => o.cliente === a.cliente && o.operacion === a.operacion);
    const reintento: Reintento = {
      clientes: [a.cliente],
      desde: suyo?.desde ?? e.parametros.desde,
      hasta: suyo?.hasta ?? e.parametros.hasta,
      ventas: a.operacion === 'Ventas',
      compras: a.operacion === 'Compras',
      creada: e.creada,
      trasSubir: true,
    };
    void this.router.navigate(['/control'], { state: { reintento } });
  }

  /** Se muestra «Subir a Xubio»: control terminado y está el AUX (deshabilitado si no hay partidas o es Empleado). */
  protected puedeSubir(a: Advertencia): boolean {
    const c = this.clientes().find((x) => x.nombre === a.cliente);
    // Los que no usan Xubio (MATERIALES SAN FERNANDO) cargan los faltantes en su sistema.
    if (this.ej()?.parametros?.libro_propio?.includes(a.cliente)) return false;
    return a.tipo === 'faltante_en_xubio' && !!a.operacion && !this.activa() && !!c && !!auxDe(c.origen, a.operacion);
  }

  /**
   * Lleva a «Faltantes a Xubio» con el paso 2 ya armado: el AUX del control sin las
   * filas destildadas y las correcciones elegidas en «Error». Sin arrastrar archivos.
   */
  protected subirAXubio(a: Advertencia): void {
    const e = this.ej();
    const c = this.clientes().find((x) => x.nombre === a.cliente);
    if (!this.perspectiva.canEdit() || !e || !c || !a.operacion) return;
    const aux = auxDe(c.origen, a.operacion);
    if (!aux) {
      this.toast.error('No se encontró el AUX de este control.', `${c.nombre} · ${a.operacion}: usá «Subir a Xubio» con el archivo.`);
      return;
    }
    destildarLiquidaciones([a], e.id);
    const filas = this.faltantesDe(a);
    const partidas = filas.filter((f) => this.incluida(a, f));
    if (!partidas.length) {
      this.toast.aviso('No hay comprobantes tildados.', 'Tildá al menos uno para subirlo a Xubio.');
      return;
    }
    guardarPrecarga({
      ejecucionId: e.id,
      indice: c.indice,
      cliente: c.nombre,
      operacion: a.operacion,
      aux,
      excluir: excluidasDe(e.id, c.nombre, a.operacion),
      partidas: partidas.map(({ fecha, tipo, comprobante, cuit, razon, total }) => ({ fecha, tipo, comprobante, cuit, razon, total })),
      total: filas.length,
      correcciones: correccionesHechas(c.origen.corregidos?.[a.operacion]),
    });
    void this.router.navigate(['/convertir-aux'], { queryParams: { desde: 'control' } });
  }

  // --- Qué se sube: checkbox por comprobante (la misma elección que en la ventana) -----

  protected incluida(a: Advertencia, f: FilaFaltante): boolean {
    return estaIncluida(this.ej()?.id, a.cliente, a.operacion ?? '', f.clave);
  }

  /** Liquidaciones de bancos sin extracto en Xubio: arrancan destildadas (se carga el extracto). */
  protected sinExtracto(a: Advertencia): number {
    return (a.comprobantes as { motivo?: string }[]).filter((c) => c.motivo === 'liquidacion_sin_extracto').length;
  }

  protected tildadas(a: Advertencia, filas: readonly FilaFaltante[]): number {
    return filas.filter((f) => this.incluida(a, f)).length;
  }

  protected alternarFila(a: Advertencia, f: FilaFaltante, ev: Event): void {
    if (!this.perspectiva.canEdit()) return;
    incluir(this.ej()?.id, a.cliente, a.operacion ?? '', f.clave, (ev.target as HTMLInputElement).checked);
  }

  protected alternarTodas(a: Advertencia, filas: readonly FilaFaltante[], ev: Event): void {
    if (!this.perspectiva.canEdit()) return;
    const si = (ev.target as HTMLInputElement).checked;
    for (const f of filas) incluir(this.ej()?.id, a.cliente, a.operacion ?? '', f.clave, si);
  }

  /** Para la ventana de hallazgos (función suelta: se pasa como callback). */
  private readonly alSubir = (a: Advertencia) => this.subirAXubio(a);

  /** La ventana de hallazgos solo con esa tarea: los comprobantes tal cual están en el Excel. */
  protected async verDetalle(t: Tarea): Promise<void> {
    await this.asegurarHojas();
    const a = t.advertencia;
    // El armado desde la hoja no trae comprobantes: la ventana los toma del Excel.
    const reales = a.comprobantes.length || a.tipo !== 'faltante_en_xubio' ? [a] : [];
    void mostrarVentanaDeErrores(reales, [],this.perspectiva.canEdit(), this.alSubir, this.ej()?.id, this.hojaDe(t.advertencia), this.aplicarDesdeVentana, this.contextoVentana());
  }

  // --- Lo que no cruzó, tal como está en los AUX ---------------------------------------

  /** Por «cliente|operación»: partidas de ARCA sin Libro IVA y del Libro IVA sin ARCA, leídas del Excel. */
  private readonly hojas = signal<HojasExcel>({ sinLibro: new Map(), sinArca: new Map() });

  /** Solo la parte del Excel de esa advertencia (para abrir la ventana con un solo hallazgo). */
  private hojaDe(a: Advertencia): HojasExcel | undefined {
    if (!a.operacion || (a.tipo !== 'faltante_en_xubio' && a.tipo !== 'faltante_en_arca')) return undefined;
    const clave = claveExcel(a.cliente, a.operacion);
    const lado = a.tipo === 'faltante_en_xubio' ? 'sinLibro' : 'sinArca';
    const filas = this.hojas()[lado].get(clave);
    if (!filas) return undefined;
    const vacio: FaltantesDelExcel = new Map();
    return { sinLibro: vacio, sinArca: vacio, [lado]: new Map([[clave, filas]]) };
  }

  /** Para «Qué hay que hacer» y el acordeón: la hoja del Excel o, si no se pudo leer, lo del hallazgo. */
  protected faltantesDe(a: Advertencia): FilaFaltante[] {
    const filas = a.operacion ? this.hojas().sinLibro.get(claveExcel(a.cliente, a.operacion)) : undefined;
    return filas && a.operacion ? filasDelExcel(filas, this.ej()?.advertencias ?? [], a.cliente, a.operacion) : faltantesParaCargar(a);
  }

  /** Lee las hojas cuando el control terminó (una vez por control). */
  private readonly claveHojas = computed(() => {
    const e = this.ej();
    return e && !estaActiva(e.estado) ? e.id : null;
  });

  private async cargarHojas(id: string): Promise<void> {
    const e = this.ej();
    if (!e) return;
    const sinLibro = new Map<string, FilaFaltanteExcel[]>();
    const sinArca = new Map<string, FilaFaltanteExcel[]>();
    await Promise.all(
      e.detalle_clientes.map(async (c, indice) => {
        if (!c.archivos.some((a) => /^(?:AUX - )?Control de facturas/i.test(a.nombre))) return;
        try {
          const leido = await this.api.faltantes(id, indice);
          for (const op of ['Ventas', 'Compras'] as const) {
            if (leido.sin_libro?.[op]) sinLibro.set(claveExcel(c.nombre, op), leido.sin_libro[op]);
            if (leido.sin_arca?.[op]) sinArca.set(claveExcel(c.nombre, op), leido.sin_arca[op]);
          }
        } catch {
          // Sin el Excel se muestra lo del hallazgo.
        }
      }),
    );
    if (this.claveHojas() === id) this.hojas.set({ sinLibro, sinArca });
  }

  /** Lleva la vista al principio del control (al cambiar de pestaña desde abajo). */
  private alInicio(): void {
    document.getElementById('t-ejecucion')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  /** Se borró desde el historial el control que se estaba mirando: se pasa al último. */
  protected irAlUltimo(): void {
    void this.router.navigate(['/ejecuciones'], { replaceUrl: true });
  }

  // --- Reintentar ----------------------------------------------------------

  /** Terminado y con clientes que fallaron o no llegaron a correr: se pueden reintentar. */
  protected readonly reintento = computed(() => {
    const e = this.ej();
    return e && !this.activa() && e.estado !== 'frenada' ? reintentoDe(e) : null;
  });

  // --- Frenar y reanudar ----------------------------------------------------------------

  /** Los clientes que quedaron por hacer en un control frenado. */
  protected readonly porHacer = computed(() => {
    const e = this.ej();
    return e?.estado === 'frenada' ? e.detalle_clientes.filter((c) => c.estado === 'pendiente').map((c) => c.nombre) : [];
  });
  protected readonly reanudando = signal(false);

  protected async frenar(): Promise<void> {
    if (!this.perspectiva.canEdit()) return;
    try {
      await this.store.frenar();
      this.toast.info('Frenando el control', 'Termina el paso en curso y se frena. Después lo podés reanudar.');
    } catch (e) {
      this.toast.error('No se pudo frenar el control', mensajeDeError(e));
    }
  }

  protected async reanudar(): Promise<void> {
    const e = this.ej();
    if (!e || !this.perspectiva.canEdit() || this.reanudando()) return;
    this.reanudando.set(true);
    try {
      await this.store.reanudar();
    } catch (err) {
      this.toast.error('No se pudo reanudar', mensajeDeError(err));
    } finally {
      this.reanudando.set(false);
    }
  }

  /** Abre Nuevo control con esos clientes, el mismo período y las mismas operaciones. */
  protected reintentar(): void {
    if (!this.perspectiva.canEdit()) return;
    const r = this.reintento();
    if (r) void this.router.navigate(['/control'], { state: { reintento: r } });
  }

  private readonly formatoFecha = new Intl.DateTimeFormat('es-AR', { day: '2-digit', month: '2-digit', year: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });

  /** «17/11/26 18:05». */
  protected fechaCorta(iso: string): string {
    const d = new Date(iso);
    return isNaN(d.getTime()) ? iso : this.formatoFecha.format(d).replace(',', '');
  }

  // --- Reloj (cuenta regresiva de la pausa entre clientes) ---------------------------

  /** Avanza una vez por segundo solo mientras el control está activo. */
  private readonly ahora = signal(Date.now());


  // --- KPIs --------------------------------------------------------------------------

  /** Los que llegaron al final (los cancelados no cuentan). */
  protected readonly procesados = computed(() => this.ej()?.detalle_clientes.filter((c) => c.estado === 'ok' || c.estado === 'con_errores').length ?? 0);

  /** Pasos que fallaron, sumando todos los clientes. */
  protected readonly errores = computed(
    () => this.ej()?.detalle_clientes.reduce((n, c) => n + c.pasos.filter((p) => p.estado === 'error').length, 0) ?? 0,
  );

  protected readonly progreso = computed(() => avanceDe(this.ej()?.detalle_clientes.flatMap((c) => this.pasosVisibles(c)) ?? []));

  /** Sin Xubio (MATERIALES), copiar el Libro IVA cargado es instantáneo: no cuenta en el avance. */
  private pasosVisibles(c: ClienteEjecucion): PasoEjecucion[] {
    return this.esPropio(c.nombre) ? c.pasos.filter((p) => p.id !== 'xubio' && !p.id.startsWith('xubio_')) : c.pasos;
  }

  protected readonly clientes = computed<ClienteVista[]>(() =>
    (this.ej()?.detalle_clientes ?? []).map((c, indice) => {
      const archivos = ordenarArchivos(c.archivos);
      return {
        indice,
        nombre: c.nombre,
        insignia: INSIGNIA_CLIENTE[c.estado],
        etapas: etapasDe(c.pasos, this.esPropio(c.nombre), this.activa()),
        avance: avanceDe(this.pasosVisibles(c)),
        pasoActual: c.pasos.find((p) => p.estado === 'en_curso')?.etiqueta ?? null,
        conError: c.estado === 'con_errores',
        problemas: problemasDe(c.pasos),
        pendientes: this.pendientesDe(c.nombre),
        carpeta: c.carpeta,
        archivos,
        gruposArchivos: agruparArchivos(archivos),
        origen: c,
      };
    }),
  );

  /**
   * Faltantes en IVA que están en la hoja del Excel pero sin hallazgo (el control las
   * pasó a «Error»): uno armado desde la hoja, para que también sean una tarea.
   */
  private readonly faltantesSoloEnHoja = computed<Advertencia[]>(() => {
    const reales = (this.ej()?.advertencias ?? []).filter(esPrioridad);
    return (this.ej()?.detalle_clientes ?? []).flatMap((c) =>
      (['Ventas', 'Compras'] as const)
        .filter((op) => !reales.some((a) => a.cliente === c.nombre && a.operacion === op))
        .map((op) => [op, this.hojas().sinLibro.get(claveExcel(c.nombre, op))?.length ?? 0] as const)
        .filter(([, n]) => n > 0)
        .map(([op, n]) => faltanteDesdeExcel(c.nombre, op, n)),
    );
  });

  // --- Pausa entre clientes ----------------------------------------------------------

  protected readonly segundosPausa = computed(() => {
    const p = this.ej()?.pausa;
    return p ? Math.max(0, Math.ceil(p.vence - this.ahora() / 1000)) : 0;
  });
  // --- Ventana de errores (lo que encontró la auditoría y los pasos que fallaron) -----

  protected readonly conteoErrores = computed(() => contarErrores(this.ej()?.advertencias ?? []));

  /**
   * Mails de los clientes, período y cuenta de Gmail para «Consultar al
   * cliente». Gmail redacta con la cuenta del estudio que haya quedado guardada
   * (`authuser`); sin ninguna, con la que esté abierta.
   */
  private contextoVentana(): ContextoVentana {
    const emails: Record<string, string> = {};
    for (const c of this.clientesStore.lista()) if (c.email) emails[c.nombre] = c.email;
    // Los controles de antes de la API de Xubio la traen en los parámetros.
    const cuenta = this.ej()?.parametros?.xubio_usuario?.trim() || this.cuentaXubio();
    // Backend en esta PC: aprieta Ctrl+V en Gmail por nosotros.
    const pegarEnGmail = this.enEstaPc() ? () => this.api.pegarMail() : undefined;
    const gmail = this.borradorGmail().estado();
    const ctx: ContextoVentana = { emails, periodo: this.ej()?.periodo ?? '', cuenta, pegarEnGmail,
      guardarBorrador: gmail?.configurado ? (m, adjunto) => this.guardarBorrador(m, adjunto, ctx) : undefined,
      cuentaBorradores: gmail?.configurado ? gmail.cuenta : '',
      conectarYGuardar: gmail?.disponible && !gmail.configurado ? (m, adjunto) => this.conectarYGuardar(m, adjunto) : undefined,
      configurarGmail: gmail?.disponible ? () => this.configurarGmail() : undefined, descargarExcelFaltantes: (c, op) => this.descargarExcelFaltantes(c, op),
      descargarHallazgos: (c) => this.descargarHallazgos(c),
      libroPropio: this.esPropio,
    };
    return ctx;
  }

  // --- Borradores de Gmail --------------------------------------------------------------

  private readonly borradorGmail = viewChild.required(BorradorGmail);
  /** Se conecta Gmail desde la ventana de hallazgos: al cerrar, se vuelve a ella. */
  private volverAHallazgos = false;

  private configurarGmail(): void {
    this.volverAHallazgos = true;
    this.borradorGmail().abrir();
  }

  /** El mail que se quiso guardar sin Gmail conectado: se guarda apenas se conecta. */
  private mailPendiente: { mail: MailArmado; adjunto?: { cliente: string; operacion: string | null } } | null = null;

  private conectarYGuardar(mail: MailArmado, adjunto?: { cliente: string; operacion: string | null }): void {
    this.mailPendiente = { mail, adjunto };
    this.configurarGmail();
  }

  protected async alCerrarGmail(): Promise<void> {
    if (!this.volverAHallazgos) return;
    this.volverAHallazgos = false;
    const pendiente = this.mailPendiente;
    this.mailPendiente = null;
    await this.verErrores();
    if (!pendiente) return;
    if (!this.borradorGmail().estado()?.configurado) {
      avisoMail('El mail no se guardó: falta conectar Gmail. Mientras tanto podés usar «Solo copiar».', 'error');
      return;
    }
    try {
      avisarBorrador(pendiente.mail, await this.guardarBorrador(pendiente.mail, pendiente.adjunto));
    } catch (e) {
      avisoMail(mensajeDeError(e, 'No se pudo guardar el borrador.'), 'error');
    }
  }

  private async guardarBorrador(m: MailArmado, adjunto?: { cliente: string; operacion: string | null }, ctx?: ContextoVentana): Promise<{ cuenta: string; aviso: string }> {
    const adjuntos = adjunto ? [await this.excelFaltantes(adjunto.cliente, adjunto.operacion)] : [];
    try {
      return await this.api.guardarBorrador({ para: m.para, asunto: asuntoDe(m), html: m.html, texto: m.texto, adjuntos });
    } catch (e) {
      // Si el permiso venció, con la ventana abierta el próximo clic tiene que pedir conectar.
      await this.borradorGmail().cargar();
      if (ctx && !this.borradorGmail().estado()?.configurado) {
        ctx.guardarBorrador = undefined;
        ctx.conectarYGuardar = (mail, adj) => this.conectarYGuardar(mail, adj);
      }
      throw e;
    }
  }

  /** «Descargar hallazgos»: los avisos del control en un Excel, como registro. */
  private async descargarHallazgos(cliente: string | null): Promise<void> {
    const e = this.ej();
    if (!e) throw new Error('Sin control');
    const bloques = registroDeHallazgos(e.advertencias ?? [], cliente);
    if (!bloques.length) throw new Error('Sin hallazgos');
    const { nombre, contenido } = await this.api.hallazgosExcel(e.id, cliente, bloques);
    const bytes = Uint8Array.from(atob(contenido), (c) => c.charCodeAt(0));
    descargarBlob(nombre, new Blob([bytes], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }));
  }

  /** «Pedir que las carguen»: baja el Excel de las partidas de ARCA no encontradas para adjuntarlo. */
  private async descargarExcelFaltantes(cliente: string, operacion: string | null): Promise<void> {
    const { nombre, contenido } = await this.excelFaltantes(cliente, operacion);
    const bytes = Uint8Array.from(atob(contenido), (c) => c.charCodeAt(0));
    descargarBlob(nombre, new Blob([bytes], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }));
  }

  private excelFaltantes(cliente: string, operacion: string | null): Promise<{ nombre: string; contenido: string }> {
    const e = this.ej();
    const indice = e?.detalle_clientes.findIndex((c) => c.nombre === cliente) ?? -1;
    if (!e || indice < 0) throw new Error('Cliente no encontrado');
    return this.api.faltantesExcel(e.id, indice, operacion);
  }

  /** Usuario de Xubio guardado en Ajustes (la cuenta de la empresa), de respaldo para `authuser`. */
  protected readonly cuentaXubio = signal('');
  /** El backend corre en esta PC (puede apretar teclas en Gmail). */
  private readonly enEstaPc = signal(false);

  /** Cuántas filas de faltantes se muestran en la tarjeta (el resto, en «Ver comprobantes»). */
  protected readonly maxFaltantes = 8;

  /**
   * Antes de abrir la ventana: si algún cliente con su Excel de control todavía no tiene
   * leídas sus hojas (se abrió mientras terminaba o falló la lectura), se vuelven a pedir.
   * Sin ellas el mail de «A revisar» sale sin neto ni IVA.
   */
  private async asegurarHojas(): Promise<void> {
    const id = this.claveHojas();
    const e = this.ej();
    if (!id || !e) return;
    const { sinLibro, sinArca } = this.hojas();
    const leido = (cliente: string) => [...sinLibro.keys(), ...sinArca.keys()].some((k) => k.startsWith(`${cliente}|`));
    const falta = e.detalle_clientes.some((c) => c.archivos.some((a) => /^(?:AUX - )?Control de facturas/i.test(a.nombre)) && !leido(c.nombre));
    if (falta) await this.cargarHojas(id);
  }

  protected async verErrores(): Promise<void> {
    // Sin saber si Gmail está conectado, los mails se abrirían para redactar.
    await Promise.all([this.asegurarHojas(), this.borradorGmail().estado() ? undefined : this.borradorGmail().cargar()]);
    const a = this.ej()?.advertencias;
    if (a?.length || this.hojas().sinLibro.size || this.hojas().sinArca.size)
      void mostrarVentanaDeErrores(a ?? [], this.ej()?.resumenes ?? [], this.perspectiva.canEdit(), this.todoPropio() ? undefined : this.alSubir, this.ej()?.id, this.hojas(), this.aplicarDesdeVentana, this.contextoVentana(), this.filtroCliente() ?? undefined);
  }

  protected readonly siguienteCliente = computed(() => {
    const e = this.ej();
    if (!e?.pausa) return null;
    const i = e.detalle_clientes.findIndex((c) => c.nombre === e.pausa!.cliente);
    return e.detalle_clientes[i + 1]?.nombre ?? null;
  });

  constructor() {
    void this.store.cargarHistorial();
    void this.clientesStore.cargar();
    this.api.ajustes().then(
      (a) => {
        this.cuentaXubio.set(a.xubio?.usuario?.trim() ?? '');
        this.enEstaPc.set(!!a.dialogos_locales);
      },
      () => undefined,
    );

    // El reloj corre solo con el control activo.
    effect((alLimpiar) => {
      if (!this.activa()) return;
      this.ahora.set(Date.now());
      const reloj = setInterval(() => this.ahora.set(Date.now()), 1000);
      alLimpiar(() => clearInterval(reloj));
    });

    effect(() => {
      const id = this.id();
      untracked(() => void this.abrir(id));
    });

    // Al terminar (o al abrir uno terminado), se leen las hojas «Faltantes en Libro IVA».
    effect(() => {
      const id = this.claveHojas();
      untracked(() => {
        this.hojas.set({ sinLibro: new Map(), sinArca: new Map() });
        if (id) void this.cargarHojas(id);
      });
    });

    // Las liquidaciones bancarias (ya están en Xubio en el extracto) arrancan destildadas.
    effect(() => {
      const e = this.ej();
      const advertencias = e?.advertencias;
      if (e && advertencias?.length) untracked(() => destildarLiquidaciones(advertencias, e.id));
    });
  }

  private async abrir(id: string | undefined): Promise<void> {
    this.carpetasPlegadas.set(new Set());
    this.pestana.set(null);
    this.listas.set(new Map());
    this.eleccionCliente.set(undefined);
    this.errorDescarga.set(null);
    if (id) {
      this.store.seguir(id);
      return;
    }
    // Sin id: la que está corriendo o, si no, la última.
    try {
      const activa = await this.api.activa();
      const elegida = activa?.id ?? (await this.api.ejecuciones())[0]?.id;
      if (elegida) void this.router.navigate(['/ejecuciones', elegida], { replaceUrl: true });
      else this.store.actual.set(null);
    } catch (e) {
      this.store.error.set(mensajeDeError(e));
    }
  }

  // --- Detener ----------------------------------------------------------------------

  /** Pide confirmación (SweetAlert2) y, si se confirma, frena el control. */
  protected async detener(): Promise<void> {
    if (!this.perspectiva.canEdit()) return;
    const ok = await this.alertas.confirmarAccionPeligrosa(
      '¿Cancelar el control?',
      'El paso que se está haciendo termina igual y los clientes que faltan quedan sin hacer. Para seguirlo más tarde, usá «Frenar».',
    );
    if (ok) await this.cancelar();
  }

  private async cancelar(): Promise<void> {
    await this.store.cancelar();
    if (this.ej()?.cancelar_pedido) {
      this.toast.aviso('Cancelación pedida', 'El paso en curso termina y después el control se frena.');
    } else {
      this.toast.error('No se pudo cancelar el control', this.store.error() ?? '');
    }
  }

  // --- Archivos ----------------------------------------------------------------------

  protected carpetaAbierta(nombre: string): boolean {
    return !this.carpetasPlegadas().has(nombre);
  }

  protected alternarCarpeta(nombre: string): void {
    this.carpetasPlegadas.update((plegadas) => {
      const s = new Set(plegadas);
      if (!s.delete(nombre)) s.add(nombre);
      return s;
    });
  }

  /** El ojo: el archivo como tabla, sin descargar nada. */
  protected readonly vistaAbierta = signal(false);
  protected readonly vistaNombre = signal('');
  protected readonly vistaDatos = signal<VistaDeArchivo | null>(null);
  protected readonly vistaCargando = signal(false);

  protected async ver(c: ClienteVista, archivo: ArchivoGenerado): Promise<void> {
    const e = this.ej();
    if (!e) return;
    this.vistaNombre.set(archivo.nombre);
    this.vistaDatos.set(null);
    this.vistaCargando.set(true);
    this.vistaAbierta.set(true);
    try {
      const v = await this.api.vistaArchivo(e.id, c.indice, archivo.nombre);
      // Si mientras tanto se abrió otro, este ya no va.
      if (this.vistaNombre() === archivo.nombre) this.vistaDatos.set(v);
    } catch (err) {
      this.vistaAbierta.set(false);
      this.toast.error('No se pudo ver el archivo', mensajeDeError(err, `No se pudo abrir «${archivo.nombre}».`));
    } finally {
      this.vistaCargando.set(false);
    }
  }

  protected sePuedeVer(nombre: string): boolean {
    return /\.(xlsx|xlsm|xls|csv|txt|zip)$/i.test(nombre);
  }

  /**
   * Descarga del navegador, igual que en «Subir a Xubio»: en la app de escritorio
   * pregunta dónde guardarlo; en el navegador va a Descargas.
   */
  protected async descargar(c: ClienteVista, archivo: ArchivoGenerado): Promise<void> {
    const e = this.ej();
    if (!e) return;
    this.descargando.set(`${c.indice}/${archivo.nombre}`);
    this.errorDescarga.set(null);
    try {
      descargarBlob(archivo.nombre, await this.api.archivo(e.id, c.indice, archivo.nombre));
    } catch (err) {
      const msg = mensajeDeError(err, `No se pudo descargar «${archivo.nombre}».`);
      this.errorDescarga.set(msg);
      this.toast.error('No se pudo descargar', msg);
    } finally {
      this.descargando.set(null);
    }
  }

  /**
   * Sin .zip y siempre preguntando dónde. En esta PC (app de escritorio): la ventana
   * de Windows para elegir carpeta; van a <elegida>/mmaaaa/Control de facturas/N° control.
   * En el navegador: su explorador de carpetas, si lo tiene; si no, sueltos a Descargas.
   * Cerrar sin elegir no guarda nada.
   */
  protected async descargarTodos(c: ClienteVista): Promise<void> {
    const e = this.ej();
    if (!e) return;
    this.descargando.set(`${c.indice}/*`);
    this.errorDescarga.set(null);
    try {
      if (this.enEstaPc()) {
        // Abre la ventana de Windows para elegir la carpeta; cerrada sin elegir, no se guarda nada.
        const r = await this.api.exportar(e.id, c.indice);
        if (r.cancelado) return;
        if (r.fallas.length) {
          this.errorDescarga.set(r.fallas.map((f) => `No se pudo guardar «${f.nombre}»: ${f.motivo}`).join(' '));
          this.toast.error(`${r.fallas.length} ${r.fallas.length === 1 ? 'archivo no se pudo guardar' : 'archivos no se pudieron guardar'}`, r.fallas[0].motivo);
        }
        if (r.copiados.length) this.toast.ok('Archivos guardados', r.carpeta);
        return;
      }
      // En el navegador: si deja elegir carpeta, se pide y van a <elegida>/<Cliente>/<mmaaaa>/Control de facturas.
      if (puedeElegirCarpeta()) {
        const [, mes, anio] = (e.parametros?.desde ?? '').split('/');
        const subcarpetas = [nombreCarpeta(c.nombre), ...(mes && anio ? [`${mes}${anio}`] : []), 'Control de facturas'];
        const carpeta = await guardarEnCarpeta(
          c.archivos.map((a) => ({ nombre: a.nombre, obtener: () => this.api.archivo(e.id, c.indice, a.nombre) })),
          subcarpetas,
        );
        if (carpeta !== null) this.toast.ok('Archivos guardados', carpeta);
        return;
      }
      for (const [i, archivo] of c.archivos.entries()) {
        // Una pausa corta entre descargas para que el navegador no las corte.
        if (i) await new Promise((r) => setTimeout(r, 400));
        descargarBlob(archivo.nombre, await this.api.archivo(e.id, c.indice, archivo.nombre));
      }
    } catch (err) {
      const msg = mensajeDeError(err, `No se pudieron descargar los archivos de ${c.nombre}.`);
      this.errorDescarga.set(msg);
      this.toast.error('No se pudo descargar', msg);
    } finally {
      this.descargando.set(null);
    }
  }
}

const ORDEN_ARCHIVO: Record<string, number> = { auditoria: 0, auxiliar_blanco: 1, arca: 2, xubio: 3, otro: 4 };


/** Qué campo corrige cada tipo de error (para encontrar los pares de una tarea). */
const TIPO_CAMPO: Partial<Record<Advertencia['tipo'], string>> = {
  letra_distinta: 'letra',
  tipo_distinto: 'tipo',
  importe_distinto: 'importe',
  cuit_distinto: 'cuit',
};

const NOMBRE_CAMPO: Record<string, string> = { letra: 'Letra', tipo: 'Tipo', importe: 'Importe', cuit: 'CUIT' };

/** Un cambio ya aplicado en el Excel: «Letra · A-0002-00000006 → C-0002-00000006». */
function textoArreglo(x: Corregido['cambios'][number]): { comprobante: string; campo: string; antes: string; despues: string } {
  const valor = (v: unknown) => (x.campo === 'importe' && typeof v === 'number' ? pesosAr(v) : v === null || v === undefined || v === '' ? '—' : String(v));
  return {
    comprobante: x.comprobante || `${x.pv}-${x.numero}`,
    campo: NOMBRE_CAMPO[x.campo] ?? x.campo,
    antes: valor(x.antes),
    despues: valor(x.despues ?? x.valor_arca),
  };
}

/** Lo ya corregido en el Excel: falta hacerlo también en Xubio. */
function correccionesHechas(c: Corregido | undefined): CorreccionElegida[] {
  return (c?.cambios ?? []).map((x) => {
    const valor = x.campo === 'importe' && typeof x.valor_arca === 'number' ? pesosAr(x.valor_arca) : String(x.valor_arca);
    return {
      comprobante: x.comprobante || `${x.pv}-${x.numero}`,
      razon: '',
      texto: `${NOMBRE_CAMPO[x.campo] ?? x.campo}: ${String(x.antes ?? '?')} → ${valor} (ya corregido en el Excel; corregilo también en Xubio)`,
    };
  });
}

/** Primero el AUX (el que se abre para revisar) y después lo que bajaron ARCA y Xubio. */
export interface GrupoArchivos {
  titulo: string;
  archivos: ArchivoGenerado[];
}

/** Excel y CSV por separado: en una lista sola se mezclaban los de ARCA. */
export function agruparArchivos(archivos: ArchivoGenerado[]): GrupoArchivos[] {
  const grupos: GrupoArchivos[] = [
    { titulo: 'Excel', archivos: archivos.filter((a) => /\.(xlsx|xlsm|xls)$/i.test(a.nombre)) },
    { titulo: 'CSV', archivos: archivos.filter((a) => /\.(csv|txt)$/i.test(a.nombre)) },
  ];
  const vistos = new Set(grupos.flatMap((g) => g.archivos));
  grupos.push({ titulo: 'Otros', archivos: archivos.filter((a) => !vistos.has(a)) });
  return grupos.filter((g) => g.archivos.length);
}

function ordenarArchivos(archivos: ArchivoGenerado[]): ArchivoGenerado[] {
  return [...archivos].sort((a, b) => (ORDEN_ARCHIVO[a.tipo] ?? 9) - (ORDEN_ARCHIVO[b.tipo] ?? 9) || a.nombre.localeCompare(b.nombre, 'es'));
}
