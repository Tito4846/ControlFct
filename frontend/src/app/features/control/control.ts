import { Component, DestroyRef, HostListener, computed, effect, inject, signal, untracked } from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { AbstractControl, FormBuilder, ReactiveFormsModule, ValidationErrors, ValidatorFn, Validators } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import { startWith } from 'rxjs';
import { CuitPipe } from '../../core/cuit.pipe';
import {
  aniosRecientes,
  isoADmy,
  nombreDelMes,
  rangoDelAnio,
  rangoDelMes,
} from '../../core/fechas';
import { Cliente, ControlesPorCliente, ErrorApi, LibroPropioSubido, PasoId, PedidoEjecucion, ResumenControl, mensajeDeError } from '../../core/models';
import { ApiService } from '../../core/services/api.service';
import { ClientesStore } from '../../core/services/clientes.store';
import { EjecucionStore } from '../../core/services/ejecucion.store';
import { PerspectivaService } from '../../core/services/perspectiva.service';
import { SesionService } from '../../core/services/sesion.service';
import { Reintento, leerReintento } from '../../core/reintento';
import { Alerta } from '../../core/ui/alerta';
import { Ayuda } from '../../core/ui/ayuda';
import { AlertasService } from '../../core/ui/alertas.service';
import { Encabezado } from '../../core/ui/encabezado';
import { Icono } from '../../core/ui/icono';
import { ToastService } from '../../core/ui/toast';
import { yaControlados } from '../ejecucion/historial-mes';
import { BorradorControl, BorradorControlService, FotoPeriodo, ModoPeriodo } from './borrador-control.service';

type Operacion = 'ventas' | 'compras' | 'ambas';

/** El período de una foto en DD/MM/AAAA, o null si falta algo. */
function rangoDeFoto(f: FotoPeriodo): { desde: string; hasta: string } | null {
  const p = f.periodo;
  if (p.modo === 'mes') return rangoDelMes(p.mes);
  if (p.modo === 'anio') return rangoDelAnio(p.anio);
  const desde = isoADmy(p.desde);
  const hasta = isoADmy(p.hasta);
  return desde && hasta ? { desde, hasta } : null;
}

/** Mismo período y mismas operaciones (aunque uno diga «noviembre» y el otro 01/11–30/11). */
function mismaFoto(a: FotoPeriodo, b: FotoPeriodo): boolean {
  const ra = rangoDeFoto(a);
  const rb = rangoDeFoto(b);
  return (
    ra?.desde === rb?.desde && ra?.hasta === rb?.hasta && a.operaciones.ventas === b.operaciones.ventas && a.operaciones.compras === b.operaciones.compras
  );
}

/** Los tres pasos (ARCA -> Xubio -> Auditoría) se hacen siempre: no se eligen ni se muestran. */
const TODOS_LOS_PASOS: Record<PasoId, boolean> = { arca: true, xubio: true, auditoria: true };

/** Nada viene precargado: clientes, período y operaciones se eligen cada vez. */
// --- Validadores -------------------------------------------------------------------

/** Al menos un control del grupo en true (operaciones). */
const alMenosUno: ValidatorFn = (g: AbstractControl): ValidationErrors | null =>
  Object.values(g.value ?? {}).some(Boolean) ? null : { ninguno: true };

const listaNoVacia: ValidatorFn = (c: AbstractControl): ValidationErrors | null =>
  Array.isArray(c.value) && c.value.length ? null : { required: true };

/** En rango, «Hasta» no puede ser anterior a «Desde». Los ISO se comparan como texto. */
const rangoOrdenado: ValidatorFn = (g: AbstractControl): ValidationErrors | null => {
  const { modo, desde, hasta } = g.getRawValue() as { modo: ModoPeriodo; desde: string; hasta: string };
  return modo === 'rango' && desde && hasta && hasta < desde ? { rangoInvertido: true } : null;
};

/**
 * Un período que todavía no empezó no tiene información en ARCA ni en Xubio.
 * El tope del calendario no alcanza: escribiendo el mes a mano se podía pedir
 * diciembre en noviembre. Los ISO se comparan como texto.
 */
const periodoNoFuturo: ValidatorFn = (g: AbstractControl): ValidationErrors | null => {
  const { modo, mes, desde } = g.getRawValue() as { modo: ModoPeriodo; mes: string; desde: string };
  const hoy = new Date();
  const hoyIso = `${hoy.getFullYear()}-${String(hoy.getMonth() + 1).padStart(2, '0')}-${String(hoy.getDate()).padStart(2, '0')}`;
  if (modo === 'mes' && mes && mes > hoyIso.slice(0, 7)) return { periodoFuturo: true };
  if (modo === 'rango' && desde && desde > hoyIso) return { periodoFuturo: true };
  return null;
};

const dos = (n: number) => String(n).padStart(2, '0');
const aIso = (f: Date) => `${f.getFullYear()}-${dos(f.getMonth() + 1)}-${dos(f.getDate())}`;
const fechaDmy = (f: Date) => `${dos(f.getDate())}/${dos(f.getMonth() + 1)}/${f.getFullYear()}`;
/** '05/10/2026' -> Date local (sin hora). */
/** Lo que se recuerda del último control que se ejecutó (en este navegador). */
interface UltimoControl {
  clientes: string[];
  modo: ModoPeriodo;
  mes: string;
  anio: string;
  desde: string;
  hasta: string;
  ventas: boolean;
  compras: boolean;
  /** ISO: cuándo se ejecutó. */
  fecha: string;
}

/** Clientes que tienen que saltar a la vista en las listas (van en amarillo). */
const CLIENTES_DESTACADOS = new Set(['MATERIALES SAN FERNANDO S.A.']);

const CLAVE_ULTIMO = 'cf-ultimo-control';

function leerUltimo(): UltimoControl | null {
  try {
    const datos = JSON.parse(localStorage.getItem(CLAVE_ULTIMO) ?? 'null');
    return datos && Array.isArray(datos.clientes) ? (datos as UltimoControl) : null;
  } catch {
    return null;
  }
}

function guardarUltimo(u: UltimoControl): void {
  try {
    localStorage.setItem(CLAVE_ULTIMO, JSON.stringify(u));
  } catch {
    /* sin almacenamiento: no se recuerda */
  }
}

function dmyAFecha(dmy: string): Date {
  const [d, m, a] = dmy.split('/').map(Number);
  return new Date(a, m - 1, d);
}

@Component({
  selector: 'app-nuevo-control',
  imports: [ReactiveFormsModule, RouterLink, CuitPipe, Encabezado, Icono, Alerta, Ayuda],
  templateUrl: './control.html',
})
export class NuevoControl {
  private readonly fb = inject(FormBuilder);
  private readonly api = inject(ApiService);
  private readonly router = inject(Router);
  private readonly toast = inject(ToastService);
  private readonly alertas = inject(AlertasService);
  private readonly destroyRef = inject(DestroyRef);
  protected readonly clientes = inject(ClientesStore);
  protected readonly ejecucion = inject(EjecucionStore);
  protected readonly sesion = inject(SesionService);
  /** Empleado: ve todo el formulario, pero «Ejecutar control» queda bloqueado. */
  protected readonly perspectiva = inject(PerspectivaService);

  protected readonly anios = aniosRecientes();
  protected readonly tiposPeriodo: { id: ModoPeriodo; texto: string }[] = [
    { id: 'mes', texto: 'Mes completo' },
    { id: 'anio', texto: 'Año completo' },
    { id: 'rango', texto: 'Elegir fecha' },
  ];

  // --- Formulario --------------------------------------------------------------------

  protected readonly form = this.fb.nonNullable.group({
    /** Nombres en el orden en que se procesan. */
    clientes: this.fb.nonNullable.control<string[]>([], listaNoVacia),
    periodo: this.fb.nonNullable.group(
      {
        modo: this.fb.nonNullable.control<ModoPeriodo>('mes'),
        mes: ['', Validators.required],
        anio: [{ value: '', disabled: true }, Validators.required],
        desde: [{ value: '', disabled: true }, Validators.required],
        hasta: [{ value: '', disabled: true }, Validators.required],
      },
      { validators: [rangoOrdenado, periodoNoFuturo] },
    ),
    operaciones: this.fb.nonNullable.group(
      { ventas: false, compras: false },
      { validators: alMenosUno },
    ),
  });

  /** Buscador de clientes: fuera del form, no viaja al backend. */
  protected readonly busqueda = this.fb.nonNullable.control('');

  // --- Estado derivado (signals sobre valueChanges) ----------------------------------

  private readonly valor = toSignal(this.form.valueChanges.pipe(startWith(this.form.value)), { initialValue: this.form.value });
  private readonly textoBusqueda = toSignal(this.busqueda.valueChanges, { initialValue: '' });

  protected readonly modo = computed(() => this.valor().periodo?.modo ?? 'mes');
  protected readonly opcionesOperaciones: { id: Operacion; texto: string }[] = [
    { id: 'ventas', texto: 'Ventas' },
    { id: 'compras', texto: 'Compras' },
    { id: 'ambas', texto: 'Las dos' },
  ];

  /** Lo elegido en Operaciones, como una sola opción (null si no hay ninguna). */
  protected readonly operacion = computed<Operacion | null>(() => {
    const o = this.valor().operaciones;
    return o?.ventas && o?.compras ? 'ambas' : o?.ventas ? 'ventas' : o?.compras ? 'compras' : null;
  });
  protected readonly seleccion = computed(() => this.valor().clientes ?? []);

  protected readonly disponibles = computed(() => {
    const elegidos = new Set(this.seleccion());
    const filtro = this.textoBusqueda().trim().toLocaleLowerCase('es');
    const digitos = filtro.replace(/\D/g, '');
    const coincide = (c: Cliente) =>
      !filtro || c.nombre.toLocaleLowerCase('es').includes(filtro) || (digitos.length >= 3 && c.arca.cuit_representado.includes(digitos));
    return this.clientes.lista().filter((c) => !elegidos.has(c.nombre) && coincide(c));
  });

  protected readonly elegidos = computed(() => {
    const porNombre = new Map(this.clientes.lista().map((c) => [c.nombre, c]));
    return this.seleccion().map((n) => porNombre.get(n)).filter((c): c is Cliente => !!c);
  });

  /** El período en DD/MM/AAAA, o null si falta algo. */
  protected readonly periodo = computed(() => {
    const p = this.valor().periodo;
    if (!p) return null;
    if (p.modo === 'mes') return rangoDelMes(p.mes ?? '');
    if (p.modo === 'anio') return rangoDelAnio(p.anio ?? '');
    const desde = isoADmy(p.desde ?? '');
    const hasta = isoADmy(p.hasta ?? '');
    return desde && hasta ? { desde, hasta } : null;
  });

  /** Hoy, para que los calendarios no dejen elegir fechas futuras (ARCA no las acepta). */
  protected readonly hoyIso = aIso(new Date());
  protected readonly mesActualIso = this.hoyIso.slice(0, 7);

  /** Un clic para lo de todos los meses: el anterior (lo normal) y el que corre. */
  protected readonly mesesRapidos = (() => {
    const hoy = new Date();
    const anterior = new Date(hoy.getFullYear(), hoy.getMonth() - 1, 1);
    const iso = (f: Date) => `${f.getFullYear()}-${dos(f.getMonth() + 1)}`;
    const corto = (f: Date) => nombreDelMes(iso(f)).split(' ')[0];
    return [
      { valor: iso(anterior), texto: `Mes anterior (${corto(anterior)})` },
      { valor: iso(hoy), texto: `Este mes (${corto(hoy)})` },
    ];
  })();

  protected elegirMes(mes: string): void {
    const c = this.form.controls.periodo.controls.mes;
    c.setValue(mes);
    c.markAsDirty();
  }

  /**
   * Qué período se va a controlar, explicado: días, si se corta en hoy, si
   * abarca varios meses, o qué corregir. Lo ve quien arma el control antes de
   * ejecutar, así no hay sorpresas.
   */
  protected readonly explicacionPeriodo = computed<{ texto: string; avisos: string[]; error: string | null } | null>(() => {
    const p = this.valor().periodo;
    if (!p) return null;
    if (p.modo === 'mes' && p.mes && p.mes > this.mesActualIso) {
      return {
        texto: '',
        avisos: [],
        error: `${nombreDelMes(p.mes).replace(/^./, (l) => l.toUpperCase())} todavía no empezó: no hay información para controlar. Elegí ${nombreDelMes(this.mesActualIso)} o un mes anterior.`,
      };
    }
    if (p.modo === 'rango') {
      const d = p.desde ?? '';
      const h = p.hasta ?? '';
      if (!d || !h) return null;
      if (h < d) return { texto: '', avisos: [], error: '«Hasta» es anterior a «Desde»: cambiá una de las dos fechas.' };
      if (d > this.hoyIso) return { texto: '', avisos: [], error: '«Desde» todavía no llegó: elegí una fecha de hoy para atrás.' };
    }
    const per = this.periodo();
    if (!per) return null;
    const desde = dmyAFecha(per.desde);
    const hastaPedido = dmyAFecha(p.modo === 'rango' ? isoADmy(p.hasta ?? '') : per.hasta);
    const hoy = dmyAFecha(isoADmy(this.hoyIso));
    const hasta = hastaPedido > hoy ? hoy : hastaPedido;
    const dias = Math.round((hasta.getTime() - desde.getTime()) / 86_400_000) + 1;
    const avisos: string[] = [];
    const finDeMes = new Date(hasta.getFullYear(), hasta.getMonth() + 1, 0);
    if (hastaPedido > hoy || (p.modo !== 'rango' && hasta.getTime() === hoy.getTime() && hoy < finDeMes)) {
      avisos.push(`El período todavía no terminó: se controla hasta hoy (${fechaDmy(hoy)}).`);
    }
    const meses = (hasta.getFullYear() - desde.getFullYear()) * 12 + hasta.getMonth() - desde.getMonth() + 1;
    if (meses > 1) {
      avisos.push(`Abarca ${meses} meses y va todo en un mismo control. Para un control por mes, elegí «Mes completo».`);
    }
    return { texto: `Se controla del ${fechaDmy(desde)} al ${fechaDmy(hasta)} (${dias} día${dias === 1 ? '' : 's'}).`, avisos, error: null };
  });

  /** Una línea para la barra de abajo: qué se va a ejecutar. */
  protected readonly resumen = computed(() => {
    const v = this.valor();
    // Lo de todos, aunque el panel esté mostrando un cliente.
    const g = this.fotoGeneral();
    const ops = [g.operaciones.ventas && 'Ventas', g.operaciones.compras && 'Compras'].filter(Boolean).join(' + ');
    const per = rangoDeFoto(g);
    const nombres: Record<ModoPeriodo, () => string> = {
      mes: () => nombreDelMes(g.periodo.mes),
      anio: () => `año ${g.periodo.anio}`,
      rango: () => (per ? `${per.desde} – ${per.hasta}` : ''),
    };
    const periodo = per ? nombres[g.periodo.modo]() : '';
    const propios = (v.clientes ?? []).filter((n) => this.tienePropio(n)).length;
    const nota = propios ? `${propios} con período propio` : '';
    return [ops, periodo, nota].filter(Boolean).join(' · ');
  });

  protected readonly intentado = signal(false);

  // --- Clientes sin Xubio (MATERIALES SAN FERNANDO): Libro IVA cargado a mano ---------

  protected readonly propios = computed(() => this.elegidos().filter((c) => c.libro_propio));
  /** Los elegidos que usan Xubio y no tienen cargada la credencial de su API. */
  protected readonly sinXubio = computed(() => this.elegidos().filter((c) => !c.libro_propio && !c.xubio?.tiene_secreto).map((c) => c.nombre));
  /** Ninguno de los que usan Xubio la tiene: no hay con qué cruzar. */
  private readonly ningunoConXubio = computed(() => {
    const conXubio = this.elegidos().filter((c) => !c.libro_propio).length;
    return conXubio > 0 && this.sinXubio().length === conXubio;
  });

  protected irAClientes(): void {
    void this.router.navigate(['/clientes']);
  }

  // Los libros (y lo que se estaba armando) quedan en el servicio: no se pierden al cambiar de pantalla.
  private readonly guardado = inject(BorradorControlService);
  protected readonly libros = this.guardado.libros;
  protected readonly subiendoLibro = this.guardado.subiendoLibro;
  /** Los que todavía no tienen ninguno: con uno (Compras o Ventas) ya se puede ejecutar. */
  protected readonly librosFaltantes = computed(() => this.propios().filter((c) => !this.librosDe(c.nombre).length).map((c) => c.nombre));

  protected librosDe(nombre: string): { op: 'Ventas' | 'Compras'; libro: LibroPropioSubido }[] {
    const l = this.libros()[nombre];
    return (['Compras', 'Ventas'] as const).flatMap((op) => (l?.[op] ? [{ op, libro: l[op] }] : []));
  }

  /** Qué se controla de un cliente sin Xubio: lo que tiene Libro IVA cargado (no se elige). */
  private operacionesDeLibros(nombres: string[]): FotoPeriodo['operaciones'] {
    const ops = nombres.flatMap((n) => this.librosDe(n).map((x) => x.op));
    return { ventas: ops.includes('Ventas'), compras: ops.includes('Compras') };
  }

  /** Con solo clientes sin Xubio, las operaciones de todos salen también de los libros. */
  private sincronizarOperaciones(): void {
    if (!this.soloPropios()) return;
    const ops = this.operacionesDeLibros(this.propios().map((c) => c.nombre));
    const distintas = (o: FotoPeriodo['operaciones']) => o.ventas !== ops.ventas || o.compras !== ops.compras;
    if (distintas(this.form.controls.operaciones.getRawValue())) this.form.controls.operaciones.setValue(ops);
    const general = this.general();
    if (general && distintas(general.operaciones)) this.general.set({ ...general, operaciones: ops });
  }

  /** El panel muestra solo clientes sin Xubio: ahí la operación no se elige. */
  protected readonly operacionesAutomaticas = computed(() => {
    const activo = this.clienteActivo();
    return this.soloPropios() || (activo !== null && this.propios().some((c) => c.nombre === activo));
  });
  protected readonly textoOperaciones = computed(() => {
    const activo = this.clienteActivo();
    const o = this.operacionesDeLibros(activo !== null ? [activo] : this.propios().map((c) => c.nombre));
    return o.ventas && o.compras ? 'Compras y Ventas' : o.ventas ? 'Ventas' : o.compras ? 'Compras' : null;
  });

  // --- Período y operaciones de cada cliente -----------------------------------------
  // «Período y operaciones» edita lo de todos o, si se toca un cliente en «A procesar»,
  // solo lo de ese cliente. Lo que no se cambia para un cliente sale de lo de todos.

  /** El cliente que se está viendo en «Período y operaciones» (null: todos). */
  protected readonly clienteActivo = signal<string | null>(null);
  /** Lo de todos mientras el panel muestra un cliente. */
  private readonly general = signal<FotoPeriodo | null>(null);
  /** Los clientes con período u operaciones propios. */
  protected readonly porCliente = signal<Record<string, FotoPeriodo>>({});

  /** El período y las operaciones que muestra ahora el panel. */
  private foto(): FotoPeriodo {
    const v = this.form.getRawValue();
    return { periodo: { ...v.periodo }, operaciones: { ...v.operaciones } };
  }

  /** Lleva al panel un período y operaciones guardados. */
  private mostrar(f: FotoPeriodo): void {
    const { periodo, operaciones } = this.form.controls;
    periodo.controls.modo.setValue(f.periodo.modo);
    periodo.setValue({ ...f.periodo });
    operaciones.setValue({ ...f.operaciones });
  }

  /** Lo de todos, esté o no a la vista. */
  private fotoGeneral(): FotoPeriodo {
    this.valor();
    return this.clienteActivo() === null ? this.foto() : (this.general() ?? this.foto());
  }

  /** Lo de ese cliente: lo que está en el panel, lo suyo guardado o lo de todos. */
  private fotoDe(nombre: string): FotoPeriodo {
    this.valor();
    const f = this.clienteActivo() === nombre ? this.foto() : (this.porCliente()[nombre] ?? this.fotoGeneral());
    return this.propios().some((c) => c.nombre === nombre) ? { ...f, operaciones: this.operacionesDeLibros([nombre]) } : f;
  }

  /** Tiene período u operaciones distintos de los de todos. */
  protected tienePropio(nombre: string): boolean {
    return !mismaFoto(this.fotoDe(nombre), this.fotoGeneral());
  }

  /**
   * Cambia lo que muestra el panel: un cliente o todos (null). Lo que estaba a la
   * vista se guarda; si un cliente quedó igual que todos, deja de tener lo suyo.
   */
  protected verPeriodoDe(nombre: string | null, guardar = true): void {
    const actual = this.clienteActivo();
    if (actual === nombre) return;
    if (guardar) {
      if (actual === null) this.general.set(this.foto());
      else this.guardarCliente(actual, this.foto());
    }
    const general = this.general() ?? this.foto();
    this.clienteActivo.set(nombre);
    this.mostrar(nombre === null ? general : (this.porCliente()[nombre] ?? general));
    if (nombre === null) this.general.set(null);
  }

  private guardarCliente(nombre: string, f: FotoPeriodo): void {
    const general = this.general() ?? this.foto();
    this.porCliente.update((p) => {
      const resto = { ...p };
      if (mismaFoto(f, general)) delete resto[nombre];
      else resto[nombre] = f;
      return resto;
    });
  }

  /** «Usar el de todos»: el cliente del panel vuelve a lo general. */
  protected usarGeneral(): void {
    const nombre = this.clienteActivo();
    if (nombre === null) return;
    this.porCliente.update((p) => {
      const resto = { ...p };
      delete resto[nombre];
      return resto;
    });
    this.mostrar(this.general() ?? this.foto());
  }

  /** Período (DD/MM/AAAA) y operaciones con los que va a correr ese cliente. */
  protected efectivo(nombre: string): { desde: string; hasta: string; ventas: boolean; compras: boolean } {
    const f = this.fotoDe(nombre);
    const r = rangoDeFoto(f);
    return { desde: r?.desde ?? '', hasta: r?.hasta ?? '', ventas: f.operaciones.ventas, compras: f.operaciones.compras };
  }

  /** «Ventas», «Compras» o las dos, según lo que corre ese cliente. */
  protected opsDe(nombre: string): ('Ventas' | 'Compras')[] {
    const e = this.efectivo(nombre);
    return (['Ventas', 'Compras'] as const).filter((op) => (op === 'Ventas' ? e.ventas : e.compras));
  }

  /** La etiqueta de la fila cuando el cliente tiene período u operaciones propios. */
  protected textoPropio(nombre: string): string | null {
    if (!this.tienePropio(nombre)) return null;
    const f = this.fotoDe(nombre);
    const e = this.efectivo(nombre);
    const periodo =
      f.periodo.modo === 'mes' ? nombreDelMes(f.periodo.mes) : f.periodo.modo === 'anio' ? `año ${f.periodo.anio}` : `${e.desde.slice(0, 5)} – ${e.hasta.slice(0, 5)}`;
    const ops = e.ventas && e.compras ? 'V y C' : e.ventas ? 'Ventas' : e.compras ? 'Compras' : 'sin operación';
    return `${periodo} · ${ops}`;
  }

  /** Lo que está mal en lo propio de los clientes que no están a la vista (frena «Ejecutar»). */
  protected readonly erroresPropios = computed(() => {
    this.valor();
    const errores: string[] = [];
    for (const nombre of this.seleccion()) {
      if (nombre === this.clienteActivo() || !this.porCliente()[nombre]) continue;
      const f = this.porCliente()[nombre];
      const r = rangoDeFoto(f);
      if (!r) errores.push(`${nombre}: completá su período.`);
      else if (dmyAIso(r.hasta) < dmyAIso(r.desde)) errores.push(`${nombre}: «Hasta» es anterior a «Desde».`);
      const automaticas = this.propios().some((c) => c.nombre === nombre);
      if (!automaticas && !f.operaciones.ventas && !f.operaciones.compras) errores.push(`${nombre}: elegí Ventas, Compras o las dos.`);
    }
    return errores;
  });

  /** Para el servidor: lo propio de cada cliente, con las fechas en DD/MM/AAAA. */
  private pedidoPorCliente(clientes: string[]): NonNullable<PedidoEjecucion['por_cliente']> {
    const salida: NonNullable<PedidoEjecucion['por_cliente']> = {};
    for (const nombre of clientes) {
      // Un cliente sin Xubio puede diferir solo en las operaciones (las de sus libros).
      if (!this.porCliente()[nombre] && !this.tienePropio(nombre)) continue;
      salida[nombre] = this.efectivo(nombre);
    }
    return salida;
  }

  /** Solo clientes sin Xubio (MATERIALES): el control es ARCA contra el Libro IVA cargado. */
  protected readonly soloPropios = computed(() => this.elegidos().length > 0 && this.elegidos().every((c) => c.libro_propio));
  /** Lo que se tomó del nombre del Libro IVA («Período tomado del Libro IVA: …»). */
  protected readonly periodoDelLibro = signal<string | null>(null);
  /** Los dos libros cargados no cubren las mismas fechas (va en naranja). */
  protected readonly avisoFechasLibros = signal<string | null>(null);

  protected async cargarLibro(cliente: string, evento: Event): Promise<void> {
    const input = evento.target as HTMLInputElement;
    const archivos = Array.from(input.files ?? []);
    input.value = '';
    await this.subirLibros(cliente, archivos);
  }

  /** El cliente sobre el que se está arrastrando un archivo. */
  protected readonly libroEncima = signal<string | null>(null);

  protected sobreLibro(ev: DragEvent, cliente: string): void {
    ev.preventDefault();
    if (!this.subiendoLibro() && ev.dataTransfer?.types.includes('Files')) this.libroEncima.set(cliente);
  }

  protected salirDeLibro(ev: DragEvent): void {
    // Pasar por encima del texto o del botón del mismo cliente no es salir.
    if (!(ev.currentTarget as HTMLElement).contains(ev.relatedTarget as Node | null)) this.libroEncima.set(null);
  }

  protected async soltarLibro(cliente: string, ev: DragEvent): Promise<void> {
    ev.preventDefault();
    this.libroEncima.set(null);
    await this.subirLibros(cliente, Array.from(ev.dataTransfer?.files ?? []));
  }

  /** Uno o los dos Libros IVA, en cualquier orden: cada uno se reconoce solo. */
  private async subirLibros(cliente: string, archivos: File[]): Promise<void> {
    if (!archivos.length || this.subiendoLibro()) return;
    const validos = archivos.filter((a) => /\.(xlsx|xls|csv)$/i.test(a.name));
    if (validos.length < archivos.length) {
      const otros = archivos.filter((a) => !validos.includes(a)).map((a) => `«${a.name}»`).join(', ');
      await this.alertas.mostrarErrorHumano('Esto no es un Libro IVA', '', `${otros}: el Libro IVA tiene que ser un Excel (.xlsx o .xls) o un .csv.`);
    }
    for (const a of validos) await this.subirLibro(cliente, a);
  }

  /** Se fue a otra pantalla (una subida puede terminar después). */
  private cerrada = false;

  private async subirLibro(cliente: string, archivo: File): Promise<void> {
    this.subiendoLibro.set(cliente);
    try {
      const subido = await this.api.subirLibroPropio(archivo.name, await base64De(archivo));
      const op = subido.operacion ?? (await this.preguntarOperacion(subido));
      if (!op) return;
      const anterior = this.libros()[cliente]?.[op];
      this.libros.update((l) => ({ ...l, [cliente]: { ...l[cliente], [op]: subido } }));
      if (this.cerrada) this.guardado.porAplicar.set(cliente);
      else this.usarDatosDelLibro(cliente);
      const n = `${subido.filas} ${subido.filas === 1 ? 'comprobante' : 'comprobantes'}`;
      this.toast.ok(`Libro IVA ${op} cargado`, `${cliente}: ${n}${anterior ? `. Reemplaza a «${anterior.nombre}»` : ''}`);
    } catch (e) {
      this.subiendoLibro.set(null);
      // 422: el servidor leyó el archivo y no es un Libro IVA (lo que había cargado queda).
      const noEsLibro = e instanceof ErrorApi && e.estado === 422;
      await this.alertas.mostrarErrorHumano(
        noEsLibro ? 'Esto no es un Libro IVA' : 'No se pudo cargar el Libro IVA',
        e instanceof ErrorApi && !noEsLibro ? e.tecnico : '',
        mensajeDeError(e),
      );
    } finally {
      this.subiendoLibro.set(null);
    }
  }

  /** Solo si ni el nombre ni los comprobantes alcanzan para saberlo. */
  private async preguntarOperacion(subido: LibroPropioSubido): Promise<'Ventas' | 'Compras' | null> {
    const r = await this.alertas.elegir(
      '¿Este Libro IVA es de Compras o de Ventas?',
      `«${subido.nombre}»: ${subido.duda ?? 'no se pudo saber por el nombre ni por los comprobantes.'}`,
      'Compras',
      'Ventas',
    );
    return r === 'recomendada' ? 'Compras' : r === 'otra' ? 'Ventas' : null;
  }

  /**
   * El período sale del nombre de los Libros IVA: «…-202611-al 24112026» es del
   * 01/11/2026 al 24/11/2026. Si cubre el mes entero, queda «Mes completo». Con los dos
   * cargados y cortes distintos, va hasta el más nuevo (un cliente tiene un solo período).
   */
  private usarDatosDelLibro(cliente: string): void {
    const { periodo, operaciones } = this.form.controls;
    // Con otros clientes elegidos, el período del libro es solo de este cliente: el
    // panel pasa a mostrarlo y los demás siguen con lo de todos. Si es el único
    // elegido, va al general.
    if (this.seleccion().some((n) => n !== cliente)) this.verPeriodoDe(cliente);
    operaciones.setValue(this.operacionesDeLibros([cliente]));
    const rangos = this.librosDe(cliente)
      .map(({ op, libro }) => ({ op, desde: dmyAIso(libro.desde ?? ''), hasta: dmyAIso(libro.hasta ?? '') }))
      .filter((r) => r.desde && r.hasta)
      .sort((a, b) => b.hasta.localeCompare(a.hasta));
    if (!rangos.length) return;
    const [{ desde, hasta }, otro] = rangos;
    const finDeMes = aIso(new Date(Number(hasta.slice(0, 4)), Number(hasta.slice(5, 7)), 0));
    if (desde.endsWith('-01') && desde.slice(0, 7) === hasta.slice(0, 7) && hasta === finDeMes) {
      periodo.controls.modo.setValue('mes');
      periodo.controls.mes.setValue(desde.slice(0, 7));
    } else {
      periodo.controls.modo.setValue('rango');
      periodo.controls.desde.setValue(desde);
      periodo.controls.hasta.setValue(hasta > this.hoyIso ? this.hoyIso : hasta);
    }
    periodo.markAsDirty();
    this.periodoDelLibro.set(`Tomado del Libro IVA de ${cliente}: del ${isoADmy(desde)} al ${isoADmy(hasta)}.`);
    this.avisoFechasLibros.set(
      otro && (otro.desde !== desde || otro.hasta !== hasta)
        ? `Ojo: el de ${otro.op} es del ${isoADmy(otro.desde)} al ${isoADmy(otro.hasta)}; lo que ARCA tenga fuera de esas fechas va a figurar como faltante en ${otro.op}.`
        : null,
    );
  }

  protected quitarLibro(cliente: string, op: 'Ventas' | 'Compras'): void {
    this.libros.update((l) => {
      const resto = { ...l[cliente] };
      delete resto[op];
      return { ...l, [cliente]: resto };
    });
    // El período vuelve a salir del que queda.
    this.periodoDelLibro.set(null);
    this.avisoFechasLibros.set(null);
    if (this.librosDe(cliente).length) this.usarDatosDelLibro(cliente);
  }

  /** Lo que falta para poder ejecutar, en pocas palabras (panel de «Ejecutar»). */
  protected readonly faltan = computed(() => {
    this.valor();
    const f = this.form.controls;
    const p: { texto: string; seccion: string }[] = [];
    if (f.clientes.invalid) p.push({ texto: 'Elegir clientes', seccion: 't-clientes' });
    if (f.periodo.invalid || !this.periodo()) p.push({ texto: 'Completar el período', seccion: 't-parametros' });
    if (f.operaciones.invalid && !this.operacionesAutomaticas()) p.push({ texto: 'Elegir operaciones', seccion: 't-parametros' });
    this.libros();
    if (this.librosFaltantes().length) p.push({ texto: 'Libro IVA del sistema', seccion: 't-libros' });
    if (this.erroresPropios().length) p.push({ texto: 'Revisar el período de un cliente', seccion: 't-clientes' });
    if (this.ningunoConXubio()) p.push({ texto: 'Credencial de Xubio', seccion: 't-xubio' });
    return p;
  });

  /** La lista de «Ejecutar»: cada cosa, si ya está y a qué sección lleva. */
  protected readonly pasos = computed(() => {
    const faltan = this.faltan();
    const paso = (texto: string, seccion: string, falta: string) => ({ texto, seccion, listo: !faltan.some((f) => f.texto === falta) });
    return [
      paso('Clientes elegidos', 't-clientes', 'Elegir clientes'),
      ...(this.propios().length ? [paso('Libro IVA del sistema', 't-libros', 'Libro IVA del sistema')] : []),
      paso('Período', 't-parametros', 'Completar el período'),
      ...(this.operacionesAutomaticas() ? [] : [paso('Operaciones', 't-parametros', 'Elegir operaciones')]),
      ...(this.sinXubio().length ? [{ texto: 'Credencial de Xubio', seccion: 't-xubio', listo: false }] : []),
    ];
  });

  /** Esa sección ya está completa (el número del paso pasa a ✓). */
  protected listo(seccion: string): boolean {
    return !this.faltan().some((f) => f.seccion === seccion);
  }

  /** Elegidos a los que les falta algún dato: el bot los va a marcar con error. */
  protected readonly incompletos = computed(() => this.elegidos().filter((c) => c.faltantes.length));

  protected sacarIncompletos(): void {
    const fuera = new Set(this.incompletos().map((c) => c.nombre));
    this.setClientes(this.form.controls.clientes.value.filter((n) => !fuera.has(n)));
  }

  /** Lleva a la sección que falta completar y la remarca un momento. */
  protected irA(seccion: string): void {
    const caja = document.getElementById(seccion)?.closest('section');
    if (!caja) return;
    caja.scrollIntoView({ behavior: 'smooth', block: 'center' });
    caja.classList.add('nc-resaltar');
    setTimeout(() => caja.classList.remove('nc-resaltar'), 1600);
  }

  // --- 1er / 2do control ---------------------------------------------------------------

  /** Lo que respondió el servidor para la selección y el período actuales. */
  private readonly controles = signal<ControlesPorCliente>({});
  private pedidoControles = 0;

  /** Una etiqueta por operación elegida: «1er control», «2do control»… */
  protected destacado(nombre: string): boolean {
    return CLIENTES_DESTACADOS.has(nombre.trim().toUpperCase());
  }

  protected etiquetasControl(nombre: string): { texto: string; titulo: string; repetido: boolean }[] {
    const c = this.controles()[nombre];
    const o = this.efectivo(nombre);
    if (!c || !o.desde) return [];
    const ops = [o?.ventas && (['Ventas', c.ventas] as const), o?.compras && (['Compras', c.compras] as const)].filter(
      (x): x is readonly ['Ventas' | 'Compras', ResumenControl] => !!x,
    );
    if (!ops.length) return [];
    const detalle = ([op, r]: readonly ['Ventas' | 'Compras', ResumenControl]) =>
      r.ultimo
        ? `${op}: ya hubo ${r.realizados} control(es) en este período, el último el ${new Date(r.ultimo).toLocaleString('es-AR')}. Este será el ${r.proximo_texto}.`
        : `${op}: todavía no se controló este período.`;
    // Una sola etiqueta por cliente: si Ventas y Compras van por el mismo
    // control dice «4to control»; si no, «V: 4to · C: 2do control».
    const mismos = ops.every(([, r]) => r.proximo === ops[0][1].proximo);
    const texto = mismos
      ? ops[0][1].proximo_texto
      : ops.map(([op, r]) => `${op === 'Ventas' ? 'V' : 'C'}: ${r.proximo_texto.replace(' control', '')}`).join(' · ') + ' control';
    return [{ texto, titulo: ops.map(detalle).join('\n'), repetido: ops.some(([, r]) => r.realizados > 0) }];
  }

  /** Los elegidos que ya tienen un control terminado de ese mes: avisa, no frena. */
  protected readonly yaHechos = computed(() => {
    this.valor();
    const pedido = this.elegidos().flatMap((c) => {
      const { desde, hasta, ventas, compras } = this.efectivo(c.nombre);
      // Sin operación elegida todavía se avisa de las dos.
      const ninguna = !ventas && !compras;
      return desde && hasta ? [{ cliente: c.nombre, desde, hasta, ventas: ventas || ninguna, compras: compras || ninguna }] : [];
    });
    return yaControlados(this.ejecucion.historial(), pedido);
  });
  protected readonly verTodosHechos = signal(false);

  private async cargarControles(clientes: string[], desde: string): Promise<void> {
    const n = ++this.pedidoControles;
    try {
      // Cada cliente con su período: se pregunta una vez por cada «desde» distinto.
      const grupos = new Map<string, string[]>();
      for (const nombre of clientes) {
        const d = untracked(() => this.efectivo(nombre).desde) || desde;
        grupos.set(d, [...(grupos.get(d) ?? []), nombre]);
      }
      const partes = await Promise.all([...grupos].map(([d, nombres]) => this.api.controles(nombres, d)));
      const r = Object.assign({}, ...partes) as ControlesPorCliente;
      if (n === this.pedidoControles) this.controles.set(r);
    } catch {
      // Es solo informativo: si falla, no se muestran las etiquetas.
      if (n === this.pedidoControles) this.controles.set({});
    }
  }

  constructor() {
    // Al cambiar los clientes elegidos o el período, se pregunta qué control le toca a cada uno.
    effect(() => {
      const clientes = this.seleccion();
      const desde = this.periodo()?.desde;
      this.porCliente();
      this.clienteActivo();
      untracked(() => {
        if (!clientes.length || !desde) {
          this.pedidoControles++;
          this.controles.set({});
        } else void this.cargarControles(clientes, desde);
      });
    });

    effect(() => {
      this.soloPropios();
      this.propios();
      this.libros();
      this.valor();
      untracked(() => this.sincronizarOperaciones());
    });

    void this.clientes.cargar(true);
    void this.ejecucion.cargarHistorial();
    this.reaccionarACambios();

    // Viene de «Reintentar los que fallaron» (Ejecuciones).
    const reintento = leerReintento(typeof history !== 'undefined' ? history.state : null);
    if (reintento) this.aplicarReintento(reintento);
    else if (this.guardado.borrador) this.aplicarBorrador(this.guardado.borrador);
    else this.aplicarUltimo();
    this.destroyRef.onDestroy(() => {
      this.cerrada = true;
      this.guardarBorrador();
    });

    // Un Libro IVA que terminó de subirse mientras se miraba otra pantalla.
    effect(() => {
      const cliente = this.guardado.porAplicar();
      if (!cliente) return;
      untracked(() => {
        this.guardado.porAplicar.set(null);
        if (this.seleccion().includes(cliente)) this.usarDatosDelLibro(cliente);
      });
    });

    // Errores de conexión de la lista de clientes: toast, no un cartel en el layout.
    // Solo depende del error: el toast se dispara fuera del seguimiento del effect.
    effect(() => {
      const e = this.clientes.error();
      if (e) untracked(() => this.toast.error('No se pudieron cargar los clientes', e));
    });

    // Si un cliente recordado ya no existe, se saca de la selección.
    effect(() => {
      if (!this.clientes.cargado()) return;
      const existentes = new Set(this.clientes.lista().map((c) => c.nombre));
      const sel = this.form.controls.clientes.value;
      if (sel.some((n) => !existentes.has(n))) untracked(() => this.form.controls.clientes.setValue(sel.filter((n) => existentes.has(n))));
    });
  }

  /** Las dependencias entre campos, con valueChanges: habilitar = mostrar y validar. */
  private reaccionarACambios(): void {
    const { periodo } = this.form.controls;

    // Cada tipo de período habilita solo sus campos (el resto ni se valida ni se usa).
    const { mes, anio, desde, hasta } = periodo.controls;
    const campos: Record<ModoPeriodo, AbstractControl[]> = { mes: [mes], anio: [anio], rango: [desde, hasta] };
    periodo.controls.modo.valueChanges.pipe(startWith(periodo.controls.modo.value), takeUntilDestroyed(this.destroyRef)).subscribe((modo) => {
      for (const [m, lista] of Object.entries(campos)) {
        for (const c of lista) m === modo ? c.enable({ emitEvent: false }) : c.disable({ emitEvent: false });
      }
      periodo.updateValueAndValidity();
    });

    // Un mes o un «Desde» que todavía no empezó (escrito a mano, el calendario no
    // lo frena): se avisa con una alerta y se vuelve a una fecha válida.
    mes.valueChanges.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((valor) => {
      if (valor && valor > this.mesActualIso) {
        const pedido = nombreDelMes(valor);
        mes.setValue(this.mesActualIso);
        this.avisoPeriodo.set(`${pedido.replace(/^./, (l) => l.toUpperCase())} todavía no empezó: se dejó ${nombreDelMes(this.mesActualIso)}.`);
      } else if (valor && valor !== this.mesActualIso) {
        this.avisoPeriodo.set(null);
      }
    });
    desde.valueChanges.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((valor) => {
      if (valor && valor > this.hoyIso) {
        desde.setValue(this.hoyIso);
        this.avisoPeriodo.set(`Esa fecha todavía no llegó: se dejó «Desde» en hoy (${isoADmy(this.hoyIso)}).`);
      } else if (valor && valor !== this.hoyIso) {
        this.avisoPeriodo.set(null);
      }
    });
  }

  /** Se corrigió una fecha futura: se avisa al lado del período, sin ventana. */
  protected readonly avisoPeriodo = signal<string | null>(null);

  /** Aviso arriba del formulario cuando se armó desde un control anterior. */
  protected readonly avisoReintento = signal<string | null>(null);

  private guardarBorrador(): void {
    this.guardado.borrador = {
      clientes: [...this.form.controls.clientes.value],
      panel: this.foto(),
      clienteActivo: this.clienteActivo(),
      general: this.general(),
      porCliente: this.porCliente(),
      periodoDelLibro: this.periodoDelLibro(),
      avisoFechasLibros: this.avisoFechasLibros(),
    };
  }

  /** Se vuelve de otra pantalla: queda como se había dejado. */
  private aplicarBorrador(b: BorradorControl): void {
    this.clienteActivo.set(b.clienteActivo);
    this.general.set(b.general);
    this.porCliente.set(b.porCliente);
    this.mostrar(b.panel);
    this.form.controls.clientes.setValue([...b.clientes]);
    this.periodoDelLibro.set(b.periodoDelLibro);
    this.avisoFechasLibros.set(b.avisoFechasLibros);
  }

  /** Carga clientes, período y operaciones del último control ejecutado desde acá. */
  private aplicarUltimo(): void {
    const u = leerUltimo();
    if (!u) return;
    const { periodo, operaciones, clientes } = this.form.controls;
    if (u.modo === 'mes' && u.mes && u.mes <= this.mesActualIso) {
      periodo.controls.modo.setValue('mes');
      periodo.controls.mes.setValue(u.mes);
    } else if (u.modo === 'anio' && this.anios.includes(u.anio)) {
      periodo.controls.modo.setValue('anio');
      periodo.controls.anio.setValue(u.anio);
    } else if (u.modo === 'rango' && u.desde && u.hasta && u.desde <= this.hoyIso) {
      periodo.controls.modo.setValue('rango');
      periodo.controls.desde.setValue(u.desde);
      periodo.controls.hasta.setValue(u.hasta > this.hoyIso ? this.hoyIso : u.hasta);
    }
    if (u.ventas || u.compras) operaciones.setValue({ ventas: !!u.ventas, compras: !!u.compras });
    clientes.setValue([...u.clientes]);
  }

  /** Ctrl + Enter (⌘ + Enter en Mac) ejecuta desde cualquier parte de la pantalla. */
  @HostListener('document:keydown', ['$event'])
  protected alAtajo(ev: KeyboardEvent): void {
    if (ev.key !== 'Enter' || !(ev.ctrlKey || ev.metaKey)) return;
    if (document.querySelector('.swal2-container, dialog[open]:modal')) return;
    ev.preventDefault();
    if (!this.ejecucion.enviando() && !this.ejecucion.hayActiva()) void this.ejecutar();
  }

  /**
   * Carga clientes, período y operaciones del control que se reintenta. Un mes
   * (o un año) completo vuelve como «Mes completo» («Año completo»); cualquier
   * otro período, como rango de fechas.
   */
  private aplicarReintento(r: Reintento): void {
    const [dd, mm, aaaa] = r.desde.split('/');
    const [hd, hm, ha] = r.hasta.split('/');
    const { periodo, operaciones, clientes } = this.form.controls;
    const hoyDmy = isoADmy(this.hoyIso);
    const finDeAnio = (hm === '12' && hd === '31') || r.hasta === hoyDmy;
    // Mes completo solo si llega al último día del mes (o a hoy, si el mes corre):
    // un rango del 01/11 al 15/11 tiene que volver como rango, no como todo noviembre.
    const ultimoDia = dos(new Date(Number(ha), Number(hm), 0).getDate());
    const finDeMes = hd === ultimoDia || r.hasta === hoyDmy;
    if (dd === '01' && mm === hm && aaaa === ha && finDeMes) {
      periodo.controls.modo.setValue('mes');
      periodo.controls.mes.setValue(`${aaaa}-${mm}`);
    } else if (dd === '01' && mm === '01' && aaaa === ha && finDeAnio && this.anios.includes(aaaa)) {
      periodo.controls.modo.setValue('anio');
      periodo.controls.anio.setValue(aaaa);
    } else {
      periodo.controls.modo.setValue('rango');
      periodo.controls.desde.setValue(`${aaaa}-${mm}-${dd}`);
      periodo.controls.hasta.setValue(`${ha}-${hm}-${hd}`);
    }
    operaciones.setValue({ ventas: !!r.ventas, compras: !!r.compras });
    clientes.setValue([...r.clientes]);
    // Tras cargar los faltantes hace falta el Libro IVA nuevo: el de antes daría lo mismo.
    if (r.trasSubir) this.libros.update((l) => Object.fromEntries(Object.entries(l).filter(([c]) => !r.clientes.includes(c))));
    // De los Libros IVA ya cargados solo sirven los del período que se reintenta.
    this.libros.update((l) =>
      Object.fromEntries(
        Object.entries(l).map(([c, ops]) => [c, Object.fromEntries(Object.entries(ops).filter(([, x]) => x.desde === r.desde && x.hasta === r.hasta))]),
      ),
    );
    const n = r.clientes.length;
    const cuando = new Date(r.creada);
    const fecha = isNaN(cuando.getTime()) ? '' : ` del ${cuando.toLocaleString('es-AR', { dateStyle: 'short', timeStyle: 'short' })}`;
    this.avisoReintento.set(
      r.trasSubir
        ? `Para confirmar lo que cargaste: ${r.clientes.join(', ')}, con el período del control${fecha}; si después no falta nada, queda «Al día».`
        : `Reintento del control${fecha}: se ${n === 1 ? 'cargó el cliente que falló' : `cargaron los ${n} clientes que fallaron`}, con el mismo período y las mismas operaciones. Revisá y ejecutá.`,
    );
    // Si se recarga la página, el formulario no se vuelve a pisar.
    try {
      history.replaceState({ ...history.state, reintento: null }, '');
    } catch {
      // Sin acceso al historial del navegador no pasa nada.
    }
  }

  protected elegirOperacion(o: Operacion): void {
    const g = this.form.controls.operaciones;
    g.setValue({ ventas: o !== 'compras', compras: o !== 'ventas' });
    g.markAsDirty();
  }

  // --- Clientes ----------------------------------------------------------------------

  private setClientes(lista: string[]): void {
    const c = this.form.controls.clientes;
    c.setValue(lista);
    c.markAsDirty();
  }

  protected agregar(nombre: string): void {
    const sel = this.form.controls.clientes.value;
    if (!sel.includes(nombre)) this.setClientes([...sel, nombre]);
  }

  protected quitar(nombre: string): void {
    if (this.clienteActivo() === nombre) this.verPeriodoDe(null, false);
    this.porCliente.update((p) => {
      const resto = { ...p };
      delete resto[nombre];
      return resto;
    });
    this.setClientes(this.form.controls.clientes.value.filter((n) => n !== nombre));
  }

  protected agregarVisibles(): void {
    this.setClientes([...this.form.controls.clientes.value, ...this.disponibles().map((c) => c.nombre)]);
    this.busqueda.setValue('');
  }

  protected limpiar(): void {
    this.verPeriodoDe(null, false);
    this.setClientes([]);
    this.porCliente.set({});
  }

  /** Enter en el buscador: si queda uno solo, se suma. */
  protected alEnter(evento: Event): void {
    evento.preventDefault();
    const d = this.disponibles();
    if (d.length === 1) {
      this.agregar(d[0].nombre);
      this.busqueda.setValue('');
    }
  }

  protected mover(i: number, paso: -1 | 1): void {
    const s = [...this.form.controls.clientes.value];
    const j = i + paso;
    if (j < 0 || j >= s.length) return;
    [s[i], s[j]] = [s[j], s[i]];
    this.setClientes(s);
  }

  // --- Ejecutar ----------------------------------------------------------------------

  protected invalido(ruta: string): boolean {
    const c = this.form.get(ruta);
    return !!c && c.enabled && c.invalid && (c.dirty || this.intentado());
  }

  protected async ejecutar(): Promise<void> {
    if (!this.perspectiva.canEdit()) return;
    this.intentado.set(true);
    // Lo del cliente que está a la vista se guarda y el panel vuelve a lo de todos.
    this.verPeriodoDe(null);
    this.sincronizarOperaciones();
    const periodo = this.periodo();
    const f = this.form.controls;
    const incompleto =
      f.clientes.invalid ||
      f.periodo.invalid ||
      f.operaciones.invalid ||
      this.ningunoConXubio() ||
      this.librosFaltantes().length > 0 ||
      this.erroresPropios().length > 0;
    if (incompleto || !periodo) {
      // Sin ventana: lo que falta está escrito al lado del botón; se lleva a la primera sección.
      this.form.markAllAsTouched();
      const primera = this.faltan()[0];
      if (primera) this.irA(primera.seccion);
      return;
    }

    // Los clientes con datos incompletos no frenan: el bot los marca con error.
    // Lo normal es sacarlos y correr el resto.
    const incompletos = this.incompletos();
    if (incompletos.length) {
      const todos = incompletos.length === this.elegidos().length;
      const r = await this.alertas.elegir(
        incompletos.length === 1 ? 'Un cliente tiene datos incompletos' : `${incompletos.length} clientes tienen datos incompletos`,
        todos
          ? 'Van a terminar con error. Completá sus datos en Clientes o ejecutá igual.'
          : 'Van a terminar con error. Podés correr el control sin ellos y completarlos después.',
        todos ? 'Ir a Clientes' : 'Ejecutar sin ellos',
        'Ejecutar igual',
        incompletos.map((c) => `${c.nombre}: falta ${c.faltantes.join(', ')}`),
      );
      if (!r) return;
      if (todos && r === 'recomendada') {
        void this.router.navigate(['/clientes']);
        return;
      }
      if (!todos && r === 'recomendada') this.sacarIncompletos();
    }

    const v = this.form.getRawValue();
    try {
      const ej = await this.ejecucion.iniciar({
        clientes: v.clientes,
        desde: periodo.desde,
        hasta: periodo.hasta,
        ventas: v.operaciones.ventas,
        compras: v.operaciones.compras,
        pasos: TODOS_LOS_PASOS,
        carpeta: '',
        libros: Object.fromEntries(
          this.propios().map((c) => [c.nombre, Object.fromEntries(this.opsDe(c.nombre).map((op) => [op, this.libros()[c.nombre]?.[op]?.id ?? '']))]),
        ),
        por_cliente: this.pedidoPorCliente(v.clientes),
      });
      const p = v.periodo;
      const ultimo: UltimoControl = {
        clientes: v.clientes,
        modo: p.modo,
        mes: p.mes,
        anio: p.anio,
        desde: p.desde,
        hasta: p.hasta,
        ventas: v.operaciones.ventas,
        compras: v.operaciones.compras,
        fecha: new Date().toISOString(),
      };
      guardarUltimo(ultimo);
      this.toast.ok('Control iniciado', `${v.clientes.length} cliente(s) · ${this.resumen()}`);
      void this.router.navigate(['/ejecuciones', ej.id]);
    } catch (e) {
      // Mensaje claro para el contador y, plegado, el detalle técnico.
      void this.alertas.mostrarErrorHumano('No se pudo iniciar el control', e instanceof ErrorApi ? e.tecnico : '', mensajeDeError(e));
    }
  }
}

/** «24/11/2026» -> «2026-11-24» (vacío si no es una fecha). */
function dmyAIso(dmy: string): string {
  const m = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(dmy.trim());
  return m ? `${m[3]}-${m[2]}-${m[1]}` : '';
}

/** El archivo en base64 (sin el prefijo «data:…;base64,»). */
function base64De(archivo: Blob): Promise<string> {
  return new Promise((ok, mal) => {
    const lector = new FileReader();
    lector.onload = () => ok(String(lector.result).split(',', 2)[1] ?? '');
    lector.onerror = () => mal(new Error('No se pudo leer el archivo.'));
    lector.readAsDataURL(archivo);
  });
}
