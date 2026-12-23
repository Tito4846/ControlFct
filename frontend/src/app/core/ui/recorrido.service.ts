import { Injectable, signal } from '@angular/core';

export interface PasoRecorrido {
  /** Qué se señala: `[data-tour="…"]`. Vacío: presentación en el medio. Sin elemento en pantalla, el paso se saltea. */
  objetivo: string;
  titulo: string;
  texto: string;
  /** Detalle en viñetas, para que el texto no quede en un solo bloque. */
  puntos?: string[];
}

/** El último paso de todas las pantallas: dónde volver a pedir ayuda. */
const AYUDA: PasoRecorrido = {
  objetivo: 'ayuda-recorrido',
  titulo: '¿Te perdiste?',
  texto: 'Tocá este «?» en cualquier pantalla y te la explico de nuevo, paso a paso.',
  puntos: [
    'Los «?» chiquitos al lado de cada dato explican qué es ese dato.',
    'Con las flechas ← → del teclado pasás de paso; con Esc cerrás la ayuda.',
  ],
};

/** El recorrido de cada pantalla (por el primer tramo de la ruta). */
const RECORRIDOS: Record<string, PasoRecorrido[]> = {
  control: [
    {
      objetivo: '',
      titulo: 'Nuevo control',
      texto: 'Acá armás el control: la app baja Mis Comprobantes de ARCA, baja el Libro IVA de Xubio y los cruza. Al final te deja un Excel (AUX) por cliente y operación con todo lo que no coincide.',
      puntos: ['Son 3 pasos: elegir los clientes, elegir el período y ejecutar.', 'Mientras corre podés seguir usando la PC: los bots trabajan solos.'],
    },
    {
      objetivo: 'clientes',
      titulo: 'Elegí los clientes',
      texto: 'A la izquierda están los «Disponibles»: tocá uno y pasa a «A procesar». Se controlan en ese orden.',
      puntos: [
        'Buscá por nombre o CUIT; con Enter sumás el primero que aparece.',
        '«Sumar todos» pasa todos los que se ven en la lista.',
        'Un «!» quiere decir que al cliente le faltan datos (clave de ARCA, CUIT…). Se cargan en «Clientes».',
        'En «A procesar», tocá un cliente para ponerle un período u operaciones distintos a los demás.',
      ],
    },
    {
      objetivo: 'libros',
      titulo: 'Libro IVA del sistema',
      texto: 'Aparece solo con clientes que no usan Xubio (como MATERIALES SAN FERNANDO). Cargá o arrastrá el Excel del Libro IVA que exporta su sistema: el de Compras, el de Ventas o los dos juntos.',
      puntos: ['Si es de Compras o de Ventas se detecta solo, y el período sale del nombre del archivo.', 'El bot baja ARCA y la auditoría lo cruza con este libro en vez de con Xubio.'],
    },
    {
      objetivo: 'periodo',
      titulo: 'Período y operaciones',
      texto: 'Qué mes se controla y si son ventas, compras o las dos.',
      puntos: [
        'Lo normal es «Mes completo». También hay año entero o un rango de fechas.',
        'Si el mes no terminó, se baja hasta hoy. Un mes que no empezó no se puede elegir.',
        'Arriba elegís para quién: «Todos» o un cliente puntual. Lo que cambies para un cliente vale solo para él.',
      ],
    },
    {
      objetivo: 'ejecutar',
      titulo: 'Ejecutar',
      texto: 'Arranca los bots y te lleva a la pantalla del control para ver el avance.',
      puntos: [
        'Si falta algo (clientes, período, operaciones), abajo te dice qué.',
        'Atajo: Ctrl + Enter.',
        'La próxima vez se cargan solos los clientes y el período del último control.',
      ],
    },
  ],
  ejecuciones: [
    {
      objetivo: '',
      titulo: 'El control',
      texto: 'Acá ves un control: mientras corre, el avance de cada cliente; cuando termina, lo que hay que hacer y los Excel que dejó.',
    },
    {
      objetivo: 'estado',
      titulo: 'Qué control es',
      texto: 'El mes, cuándo empezó, de qué cliente es y cómo terminó.',
      puntos: ['Mientras corre ves quién se está procesando y cuánto falta. Con «Frenar» para y después lo reanudás con los clientes que faltan; «Cancelar» lo corta del todo.'],
    },
    {
      objetivo: 'tareas',
      titulo: 'Qué hay que hacer',
      texto: 'Al terminar, es lo primero que se ve: cuántos comprobantes coinciden y cuántos hay para cargar, corregir o consultar. El número es lo que queda pendiente.',
      puntos: [
        '«Cargar en Xubio»: lo que está en ARCA y falta en el Libro IVA, con la suma de IVA y total de lo tildado. Destildá lo que no va.',
        '«Corregir en Xubio»: tildá los errores de carga y «Aplicar cambios» los corrige en el Excel con el dato de ARCA y vuelve a cruzar.',
        '«Consultar al cliente»: lo que está en el libro y no en ARCA, o no suma.',
      ],
    },
    {
      objetivo: 'hallazgos',
      titulo: 'Ver todos los hallazgos',
      texto: 'Abre una ventana con todo lo que encontró el control, por cliente y operación. Las tarjetas de arriba filtran por cliente o por estado.',
      puntos: [
        '«Subir a Xubio»: de ARCA y no está en el libro. Las liquidaciones bancarias vienen destildadas: ya están en Xubio dentro del extracto.',
        '«Error»: está en los dos pero distinto. Tildalo y «Aplicar cambios» lo corrige.',
        'En azul, los que tienen el mismo total pero otro IVA: se corrigen a mano en Xubio.',
        '«Las columnas no suman el total»: facturas de ARCA donde neto + IVA + otros no da el total.',
        'Un clic en un comprobante o CUIT lo copia.',
        'Abajo, «Descargar hallazgos (Excel)» los guarda como registro.',
      ],
    },
    {
      objetivo: 'hallazgos',
      titulo: 'Consultar al cliente',
      texto: 'En «A revisar», «✉ Consultar al cliente» deja el mail ya armado (saludo, tabla de comprobantes y período) en los Borradores de tu Gmail. No se envía solo: lo revisás y lo mandás vos.',
      puntos: [
        'La primera vez te pide conectar Gmail. Una vez guardado, el mismo botón abre tus Borradores.',
        'En «Subir a Xubio», «Pedir que las carguen» adjunta el Excel de lo que falta.',
      ],
    },
    {
      objetivo: 'clientes-ej',
      titulo: 'Clientes y archivos',
      texto: 'Cada cliente con sus pasos (ARCA, Xubio, auditoría) y los archivos del control.',
      puntos: [
        'El ojo abre el Excel acá mismo, con sus hojas y fórmulas, sin descargarlo.',
        'Con la flecha lo descargás; también podés bajar todos juntos.',
        'El AUX es el Excel del control: ARCA, el Libro IVA y los faltantes, con los totales y la diferencia abajo de todo.',
      ],
    },
    {
      objetivo: 'historial',
      titulo: 'Historial',
      texto: 'Todos los controles, del más nuevo al más viejo: la fecha, el cliente, el mes y cuántos clientes terminaron bien. Tocá uno para abrirlo.',
      puntos: ['«Buscar / por mes» muestra cada mes con sus clientes: qué está al día, qué falta y a quién no controlaste.', 'Con «Borrar», arriba a la derecha del control, lo sacás de la lista; los Excel quedan en las carpetas.'],
    },
  ],
  'convertir-aux': [
    {
      objetivo: '',
      titulo: 'Subir a Xubio',
      texto: 'Carga en Xubio los comprobantes que el control encontró en ARCA y faltan en el Libro IVA, sin tipearlos a mano.',
    },
    {
      objetivo: 'elegir',
      titulo: 'Elegí qué subir',
      texto: 'Lo más fácil: en el control, «⬆ Subir a Xubio» trae acá solo los comprobantes que dejaste tildados.',
      puntos: ['Si no, arrastrá los Excel «AUX - Control de facturas…» que dejó el control en la carpeta del cliente.'],
    },
    {
      objetivo: 'revision',
      titulo: 'Revisá los comprobantes',
      texto: 'La lista de lo que se va a subir. Destildá lo que no tiene que ir.',
    },
    {
      objetivo: 'resultado',
      titulo: 'Subilos',
      texto: 'Confirmá la empresa y tocá «Subir a Xubio»: la app los carga por la API de Xubio y te dice cómo le fue a cada uno. Los que ya están no se repiten.',
      puntos: ['Si preferís, descargá el archivo y lo importás a mano en Xubio.'],
    },
  ],
  'pasar-a-excel': [
    {
      objetivo: '',
      titulo: 'Conversor de facturas',
      texto: 'Pasa facturas en foto, captura, PDF o planilla a un Excel ordenado: encabezado, importes con el IVA por alícuota y el detalle.',
    },
    {
      objetivo: 'ax-archivos',
      titulo: 'Elegí los archivos',
      texto: 'Arrastrá o elegí hasta 20 archivos por vez: fotos de celular, capturas, PDF (de ARCA, de Xubio o escaneados), CSV, XLS o XLSX.',
      puntos: [
        'Una captura también la pegás con Ctrl + V.',
        'Se leen apenas los soltás. Tocá uno de la lista para verlo; con «×» lo quitás.',
        'Las fotos las lee la IA si está su clave; si no, el OCR. Sacalas derechas y con buena luz.',
      ],
    },
    {
      objetivo: 'ax-estudio',
      titulo: 'Empresa y operación',
      texto: 'Busca las CUIT de la factura entre tus clientes: si el cliente es el receptor es una compra; si es el emisor, una venta.',
      puntos: ['Podés cambiar la empresa y la operación; si no coincide con la factura, te avisa.'],
    },
    {
      objetivo: 'ax-verificar',
      titulo: 'Verificá lo que leí',
      texto: 'A la izquierda el archivo (con zoom, rotar y arrastrar); a la derecha lo leído, que podés corregir.',
      puntos: [
        'En rojo, lo que seguro está mal: CUIT inválida, importes que no suman el total, detalle que no da el neto.',
        'En amarillo, lo que conviene mirar.',
        'Cuando las cuentas dan el valor correcto aparece «Usar …»: un clic y queda corregido.',
      ],
    },
    {
      objetivo: 'ax-generar',
      titulo: 'Descargá el Excel',
      texto: 'Arma el .xlsx con el encabezado, los importes y el detalle. Si quedan cosas para revisar te avisa, pero lo podés descargar igual. Con «Vista previa» lo mirás antes, sin guardarlo.',
    },
  ],
  clientes: [
    {
      objetivo: '',
      titulo: 'Clientes',
      texto: 'Los datos para entrar a ARCA y a la API de Xubio por cada cliente.',
    },
    {
      objetivo: 'nuevo-cliente',
      titulo: 'Agregar clientes',
      texto: 'Elegí cómo cargarlos: uno a mano, desde un Excel, desde un JSON (archivo o texto) o los del estudio. Aparece solo lo de la forma que elijas. De cada cliente hacen falta:',
      puntos: [
        'El nombre del cliente (también es el de su carpeta).',
        'El Client ID y el Secret ID de la API de Xubio de esa empresa.',
        'La CUIT con la que se entra a ARCA y su clave fiscal.',
        'La CUIT de la empresa que se controla.',
      ],
    },
    {
      objetivo: 'lista-clientes',
      titulo: 'Listado',
      texto: 'Tocá un cliente para editarlo.',
      puntos: ['«Faltan» quiere decir que le faltan datos para correr el control.'],
    },
  ],
};

/**
 * Ya se mostró sola. Guarda la instalación en la que se vio: en la app de escritorio
 * cada instalación (o reinstalación) tiene su marca, así sale una vez después de
 * cada una. En el navegador no hay instalación: una vez por computadora («1»).
 */
const CLAVE_VISTO = 'cf-recorrido-inicial-visto';

/**
 * Recorrido guiado: señala las partes de una pantalla una por una. Se abre solo una
 * única vez después de cada instalación o reinstalación de la app (en el navegador,
 * una vez por computadora), en la primera pantalla; después, solo con el «?».
 */
@Injectable({ providedIn: 'root' })
export class RecorridoService {
  /** El recorrido en curso: los pasos que tienen algo en pantalla y cuál se muestra. */
  readonly actual = signal<{ pantalla: string; pasos: PasoRecorrido[]; indice: number } | null>(null);

  private espera: ReturnType<typeof setTimeout> | null = null;
  /** La instalación de la app (undefined: todavía no se sabe; null: navegador). */
  private instalacion: string | null | undefined = undefined;

  /**
   * Al abrir, cuando el servidor dice qué instalación es: si en esta todavía no se
   * mostró, la ayuda sale sola en la pantalla en la que se está.
   */
  definirInstalacion(instalacion: string | null, url: string): void {
    const primera = this.instalacion === undefined;
    this.instalacion = instalacion;
    if (primera && !this.yaVisto() && !this.actual() && !this.espera) this.esperarPrimeraVez(this.pantallaDe(url), 0);
  }

  pantallaDe(url: string): string {
    return url.split(/[/?#]/).filter(Boolean)[0] ?? 'control';
  }

  hayRecorrido(pantalla: string): boolean {
    return !!RECORRIDOS[pantalla]?.length;
  }

  /** Al cambiar de pantalla, el recorrido abierto (de la anterior) se cierra. */
  alNavegar(url: string): void {
    this.cerrar();
    if (this.espera) clearTimeout(this.espera);
    this.espera = null;
    // Hasta saber qué instalación es no se abre (lo abre definirInstalacion).
    if (this.instalacion !== undefined && !this.yaVisto()) this.esperarPrimeraVez(this.pantallaDe(url), 0);
  }

  /**
   * Primera vez en esta computadora: espera a que la pantalla termine de dibujarse
   * (los clientes vienen del servidor) y abre el recorrido. Apenas aparece queda
   * visto, aunque se cierre o se cambie de pantalla: no vuelve a salir solo.
   */
  private esperarPrimeraVez(pantalla: string, intento: number): void {
    if (!this.hayRecorrido(pantalla) || intento > 12) return;
    this.espera = setTimeout(() => {
      this.espera = null;
      const pasos = this.pasosDe(pantalla);
      // Con una ventana abierta (aviso, formulario) o la pantalla a medio cargar, espera un poco más.
      const ocupado = !!document.querySelector('.swal2-container, dialog[open]:modal');
      if (ocupado || pasos.filter((p) => p.objetivo).length < Math.min(2, RECORRIDOS[pantalla].length - 1)) {
        this.esperarPrimeraVez(pantalla, intento + 1);
        return;
      }
      this.marcarVisto();
      this.actual.set({ pantalla, pasos, indice: 0 });
    }, intento ? 500 : 900);
  }

  private marca(): string {
    return this.instalacion ? `instalacion-${this.instalacion}` : '1';
  }

  private yaVisto(): boolean {
    try {
      return localStorage.getItem(CLAVE_VISTO) === this.marca();
    } catch {
      return true; // sin almacenamiento no se puede recordar: mejor no abrirlo en cada visita
    }
  }

  private marcarVisto(): void {
    try {
      localStorage.setItem(CLAVE_VISTO, this.marca());
    } catch {
      /* sin almacenamiento: queda como estaba */
    }
  }

  iniciar(pantalla: string): void {
    const pasos = this.pasosDe(pantalla);
    if (!pasos.length) return;
    this.actual.set({ pantalla, pasos, indice: 0 });
  }

  siguiente(): void {
    const a = this.actual();
    if (!a) return;
    if (a.indice + 1 >= a.pasos.length) this.terminar();
    else this.actual.set({ ...a, indice: a.indice + 1 });
  }

  anterior(): void {
    const a = this.actual();
    if (a && a.indice > 0) this.actual.set({ ...a, indice: a.indice - 1 });
  }

  /** Terminar o saltar. */
  terminar(): void {
    this.cerrar();
  }

  private cerrar(): void {
    this.actual.set(null);
  }

  /** Los pasos que se pueden mostrar ahora: la presentación, lo que está en pantalla y el «?». */
  private pasosDe(pantalla: string): PasoRecorrido[] {
    return [...(RECORRIDOS[pantalla] ?? []), AYUDA].filter((p) => !p.objetivo || this.elemento(p));
  }

  elemento(p: PasoRecorrido): HTMLElement | null {
    if (!p.objetivo) return null;
    return document.querySelector<HTMLElement>(`[data-tour="${p.objetivo}"]`);
  }
}
