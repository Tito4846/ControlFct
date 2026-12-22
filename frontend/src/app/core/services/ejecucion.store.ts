import { periodoLegibleDe } from '../fechas';
import { Injectable, PLATFORM_ID, computed, inject, signal } from '@angular/core';
import { isPlatformBrowser } from '@angular/common';
import { AccionPausa, DetalleEjecucion, LineaLog, PedidoEjecucion, ResumenEjecucion, estaActiva, mensajeDeError } from '../models';
import { ToastService } from '../ui/toast';
import { ApiService } from './api.service';

const CADA_MS = 1200;

/**
 * La ejecución que se está mirando y el historial reciente.
 *
 * Mientras una ejecución está activa se consulta cada poco más de un segundo y
 * el registro llega por partes (`log_desde`): solo las líneas nuevas.
 */
@Injectable({ providedIn: 'root' })
export class EjecucionStore {
  private readonly api = inject(ApiService);
  private readonly toast = inject(ToastService);
  private readonly navegador = isPlatformBrowser(inject(PLATFORM_ID));

  readonly actual = signal<DetalleEjecucion | null>(null);
  readonly log = signal<LineaLog[]>([]);
  readonly historial = signal<ResumenEjecucion[]>([]);
  readonly error = signal<string | null>(null);
  readonly enviando = signal(false);
  /** Hay una corriendo en el servidor (para el menú), aunque no sea la que se mira. */
  readonly hayActiva = signal(false);

  readonly activa = computed(() => estaActiva(this.actual()?.estado));

  private temporizador: ReturnType<typeof setTimeout> | null = null;
  private siguiendo: string | null = null;

  /** Al abrir la app: si hay una ejecución en curso, se la sigue (el menú muestra el punto). */
  async revisarActiva(): Promise<void> {
    if (!this.navegador) return;
    try {
      const a = await this.api.activa();
      this.hayActiva.set(!!a);
      if (a && !this.siguiendo) this.seguir(a.id);
    } catch {
      // Sin backend: cada pantalla avisa por su cuenta.
    }
  }

  async cargarHistorial(): Promise<void> {
    try {
      this.historial.set(await this.api.ejecuciones());
    } catch (e) {
      this.error.set(mensajeDeError(e));
    }
  }

  /** Lo saca del historial (en el servidor y en la lista). */
  async eliminar(id: string): Promise<void> {
    await this.api.eliminarEjecucion(id);
    this.historial.update((l) => l.filter((h) => h.id !== id));
    if (this.siguiendo === id) {
      this.detener();
      this.siguiendo = null;
      this.actual.set(null);
      this.log.set([]);
    }
  }

  /** «Ya los subí» (o deshacerlo): queda en el control y en el historial. */
  async marcarSubido(id: string, indice: number, operacion: 'Ventas' | 'Compras', como: 'xubio' | 'manual' | null): Promise<void> {
    const r = await this.api.marcarSubido(id, indice, operacion, como);
    this.historial.update((l) => l.map((h) => (h.id === id ? r : h)));
    const subido = r.operaciones?.find((o) => o.operacion === operacion && o.cliente === r.nombres?.[indice])?.subido ?? undefined;
    this.actual.update((a) =>
      a?.id !== id ? a : { ...a, detalle_clientes: a.detalle_clientes.map((c, i) => (i === indice ? { ...c, subidos: { ...c.subidos, [operacion]: subido } } : c)) },
    );
  }

  async iniciar(pedido: PedidoEjecucion): Promise<DetalleEjecucion> {
    this.enviando.set(true);
    try {
      const ej = await this.api.iniciar(pedido);
      this.mostrar(ej, true);
      this.hayActiva.set(true);
      this.programar();
      return ej;
    } finally {
      this.enviando.set(false);
    }
  }

  /** Empieza a mirar una ejecución (la activa o una del historial). */
  seguir(id: string): void {
    if (this.siguiendo === id && this.actual()) return;
    this.detener();
    this.siguiendo = id;
    this.actual.set(null);
    this.log.set([]);
    void this.consultar();
  }

  async responder(accion: AccionPausa): Promise<void> {
    const ej = this.actual();
    if (!ej) return;
    try {
      await this.api.responder(ej.id, accion);
      // La pausa se va enseguida: no hace falta esperar a la próxima consulta.
      this.actual.set({ ...ej, pausa: null, estado: 'en_curso', preguntar: accion === 'no_preguntar' ? false : ej.preguntar });
      void this.consultar();
    } catch (e) {
      this.error.set(mensajeDeError(e));
    }
  }

  async cancelar(): Promise<void> {
    const ej = this.actual();
    if (!ej) return;
    try {
      await this.api.cancelar(ej.id);
      this.actual.set({ ...ej, cancelar_pedido: true });
      void this.consultar();
    } catch (e) {
      this.error.set(mensajeDeError(e));
    }
  }

  /** Para al terminar el paso en curso, para seguirlo después. */
  async frenar(): Promise<void> {
    const ej = this.actual();
    if (!ej) return;
    await this.api.frenar(ej.id);
    this.actual.update((a) => (a?.id === ej.id ? { ...a, frenar_pedido: true } : a));
    void this.consultar();
  }

  /** Sigue un control frenado con lo que le quedó por hacer. */
  async reanudar(): Promise<void> {
    const ej = this.actual();
    if (!ej) return;
    const r = await this.api.reanudar(ej.id);
    if (this.siguiendo !== ej.id) return;
    this.actual.update((a) => (a?.id === ej.id ? { ...a, estado: r.estado, frenar_pedido: false } : a));
    this.hayActiva.set(true);
    void this.consultar();
  }

  /** El control ya re-chequeado («Aplicar cambios»): reemplaza al que se ve. */
  reemplazar(ej: DetalleEjecucion): void {
    if (this.siguiendo === ej.id) this.mostrar(ej, true);
  }

  /**
   * Toast al terminar el control y, en la app de escritorio, si la ventana está atrás,
   * notificación de Windows con el resumen y parpadeo en la barra de tareas.
   */
  private avisarFin(ej: DetalleEjecucion): void {
    const { ok, con_errores } = ej.totales;
    const n = ej.clientes;
    const clientes = `${n} ${n === 1 ? 'cliente' : 'clientes'}`;
    let titulo: string;
    let resumen: string;
    if (ej.estado === 'cancelada') {
      titulo = 'Control cancelado';
      resumen = `${ok} de ${clientes} llegaron a terminar.`;
      this.toast.info(titulo, resumen);
    } else if (ej.estado === 'frenada') {
      titulo = 'Control frenado';
      resumen = `${n - ej.totales.pendientes} de ${clientes} hechos. Tocá «Reanudar» para seguir con lo que falta.`;
      this.toast.info(titulo, resumen);
    } else if (ej.estado === 'error' || (con_errores && !ok)) {
      titulo = 'El control terminó con errores';
      resumen = 'Mirá en «Qué hay que hacer» qué falló y volvé a correrlo.';
      this.toast.error(titulo, resumen);
    } else if (con_errores) {
      titulo = 'Control terminado, con errores';
      resumen = `${ok} de ${clientes} OK, ${con_errores} con errores o avisos.`;
      this.toast.aviso(titulo, `${ok} de ${clientes} OK. Los Excel bajados y el control quedaron en la carpeta de cada cliente.`);
    } else {
      titulo = 'Control terminado';
      resumen = `${clientes} OK.`;
      this.toast.ok(titulo, `${clientes}: los Excel de ARCA y Xubio y el control quedaron en la carpeta de cada cliente.`);
    }
    const legible = ej.periodo ? periodoLegibleDe(ej.periodo) : '';
    const periodo = legible ? `${legible.charAt(0).toUpperCase()}${legible.slice(1)} · ` : '';
    // App de escritorio (desktop.py expone `avisar`): si la ventana está atrás,
    // notificación de Windows y parpadeo en la barra de tareas.
    const api = (globalThis as { pywebview?: { api?: { avisar?: (t: string, texto: string) => unknown } } }).pywebview?.api;
    try {
      void api?.avisar?.(titulo, periodo + resumen);
    } catch {
      // En el navegador no existe: alcanza con el toast.
    }
  }

  private mostrar(ej: DetalleEjecucion, desdeCero: boolean): void {
    this.siguiendo = ej.id;
    this.actual.set(ej);
    this.log.update((l) => (desdeCero ? ej.log : [...l, ...ej.log]));
    this.error.set(null);
  }

  /**
   * Una consulta a la vez: si «Continuar» o «Cancelar» piden una mientras otra está
   * en vuelo, las dos pedían el mismo `log_desde` y el registro mostraba líneas repetidas.
   */
  private consultando = false;
  private consultarDeNuevo = false;

  private async consultar(): Promise<void> {
    if (this.consultando) {
      this.consultarDeNuevo = true;
      return;
    }
    this.consultando = true;
    try {
      await this.consultarUnaVez();
    } finally {
      this.consultando = false;
    }
    if (this.consultarDeNuevo) {
      this.consultarDeNuevo = false;
      void this.consultar();
    }
  }

  private async consultarUnaVez(): Promise<void> {
    const id = this.siguiendo;
    if (!id) return;
    const previo = this.actual();
    const desde = previo?.id === id ? previo.log_total : 0;
    try {
      const ej = await this.api.ejecucion(id, desde);
      if (this.siguiendo !== id) return; // se cambió de ejecución mientras tanto
      this.mostrar(ej, desde === 0);
      const sigue = estaActiva(ej.estado);
      // Recién terminó (los bots corren ocultos: si no se avisa, no hay cómo enterarse).
      if (!sigue && previo?.id === id && estaActiva(previo.estado)) this.avisarFin(ej);
      this.hayActiva.set(sigue);
      if (sigue) this.programar();
      else void this.cargarHistorial();
    } catch (e) {
      this.error.set(mensajeDeError(e));
      // Un corte de red no deja la pantalla congelada: se reintenta.
      if (estaActiva(previo?.estado)) this.programar(CADA_MS * 3);
    }
  }

  private programar(ms = CADA_MS): void {
    if (!this.navegador) return;
    if (this.temporizador) clearTimeout(this.temporizador);
    this.temporizador = setTimeout(() => {
      this.temporizador = null;
      void this.consultar();
    }, ms);
  }

  private detener(): void {
    if (this.temporizador) clearTimeout(this.temporizador);
    this.temporizador = null;
  }
}
