import { Component, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { filter } from 'rxjs';
import { NavigationEnd, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { ApiService } from './core/services/api.service';
import { ClientesStore } from './core/services/clientes.store';
import { EjecucionStore } from './core/services/ejecucion.store';
import { LecturaEnCursoService } from './core/services/lectura-en-curso.service';
import { PerspectivaService } from './core/services/perspectiva.service';
import { SesionService } from './core/services/sesion.service';
import { Recorrido } from './core/ui/recorrido';
import { RecorridoService } from './core/ui/recorrido.service';
import { Toasts } from './core/ui/toast';
import { UltimaDescarga, UltimaDescargaService } from './core/ui/ultima-descarga';
import { ElegirPerfil } from './features/perfil/elegir-perfil';
import { Ingreso } from './features/perfil/ingreso';
import { AvisoActualizacion } from './core/ui/aviso-actualizacion';

@Component({
  host: { '(window:scroll)': 'medirScroll()', '(window:resize)': 'medirScroll()' },
  imports: [RouterOutlet, RouterLink, RouterLinkActive, Toasts, Recorrido, ElegirPerfil, Ingreso, UltimaDescarga, AvisoActualizacion],
  selector: 'app-root',
  styleUrl: './app.css',
  templateUrl: './app.html',
})
export class App {
  protected readonly sesion = inject(SesionService);
  protected readonly ejecucion = inject(EjecucionStore);
  protected readonly clientes = inject(ClientesStore);
  protected readonly lectura = inject(LecturaEnCursoService);
  private readonly recorrido = inject(RecorridoService);
  protected readonly perspectiva = inject(PerspectivaService);
  private readonly router = inject(Router);
  private readonly api = inject(ApiService);
  private readonly ultimaDescarga = inject(UltimaDescargaService);

  /** El backend corre en esta PC (app de escritorio o local), no en un servidor. */
  protected readonly enEstaPc = signal(true);
  /** El bot de ARCA necesita Google Chrome y no está instalado donde corre el backend. */
  protected readonly faltaChrome = signal(false);
  /** «1.1.0» y cuándo se armó ese instalador: para no confundir versiones. */
  protected readonly version = signal('');
  protected readonly compilado = signal<string | null>(null);

  /** El botón flotante «Volver arriba». */
  protected readonly hayScroll = signal(false);

  constructor() {
    // Sin sesión no se pide nada: al ingresar se vuelve a cargar la página.
    if (this.sesion.necesitaIngresar()) return;
    // Para el contador de clientes en la pestaña.
    void this.actualizar();
    this.api.ajustes().then(
      (a) => {
        this.enEstaPc.set(a.dialogos_locales);
        this.faltaChrome.set(a.chrome_instalado === false);
        this.version.set(a.version ?? '');
        this.compilado.set(a.compilado ?? null);
        this.recorrido.definirInstalacion(a.instalacion ?? null, this.router.url);
      },
      () => this.recorrido.definirInstalacion(null, this.router.url),
    );
    // App de escritorio: la ventana avisa cuando termina de guardar un archivo (ver
    // desktop.py). Se muestra solo la última descarga, no la lista entera.
    (window as { __descargaTerminada?: (nombre: string, ruta: string, ok: boolean, tamano?: number) => void }).__descargaTerminada = (
      nombre,
      ruta,
      ok,
      tamano = 0,
    ) => this.ultimaDescarga.mostrar({ nombre, ruta, ok, tamano, cuando: new Date() });
    // El recorrido sale solo una vez después de cada instalación (ver definirInstalacion); después, con el «?».
    // Al cambiar de pantalla se cierra.
    this.router.events
      .pipe(filter((e): e is NavigationEnd => e instanceof NavigationEnd), takeUntilDestroyed())
      .subscribe((e) => this.recorrido.alNavegar(e.urlAfterRedirects));
    // El alto de la página cambia al navegar o cuando crece el contenido (registro, tablas).
    if (typeof ResizeObserver !== 'undefined') {
      const observador = new ResizeObserver(() => this.medirScroll());
      observador.observe(document.body);
      inject(DestroyRef).onDestroy(() => observador.disconnect());
    }
  }

  /** Aparece recién después de bajar más de una pantalla: no tapa nada mientras se trabaja arriba. */
  protected medirScroll(): void {
    const el = document.documentElement;
    this.hayScroll.set(el.scrollTop > el.clientHeight * 0.8);
  }

  /** El «?» del encabezado: el recorrido de la pantalla en la que se está. */
  protected verRecorrido(): void {
    this.recorrido.iniciar(this.recorrido.pantallaDe(this.router.url));
  }

  protected saltar(): void {
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  /** Al abrir: trae clientes, la ejecución en curso y el historial. */
  protected async actualizar(): Promise<void> {
    await Promise.all([this.clientes.cargar(true), this.ejecucion.revisarActiva(), this.ejecucion.cargarHistorial()]);
  }

  /** Vuelve a «¿Cómo deseas ingresar?». */
  protected cambiarPerfil(): void {
    this.perspectiva.cambiar();
  }

  /** Recién elegido: a la pantalla de inicio de esa perspectiva (el empleado no ve Nuevo control). */
  protected alElegirPerfil(): void {
    void this.router.navigateByUrl('/');
  }
}
