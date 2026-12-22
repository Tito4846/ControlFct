/**
 * Todas las descargas de la app pasan por acá: descarga común del navegador, el
 * archivo va a Descargas. En la app de escritorio pregunta dónde guardarlo y muestra
 * la última descarga arriba a la derecha (ver desktop.py y ui/ultima-descarga.ts).
 */
/** Lo mínimo de la File System Access API que se usa (no está en los tipos de TS). */
interface CarpetaElegida {
  name: string;
  getDirectoryHandle(nombre: string, opciones: { create: boolean }): Promise<CarpetaElegida>;
  getFileHandle(nombre: string, opciones: { create: boolean }): Promise<{ createWritable(): Promise<{ write(b: Blob): Promise<void>; close(): Promise<void> }> }>;
}

/** ¿El navegador deja elegir una carpeta (`showDirectoryPicker`)? */
export function puedeElegirCarpeta(): boolean {
  return typeof (window as unknown as { showDirectoryPicker?: unknown }).showDirectoryPicker === 'function';
}

/**
 * Pide una carpeta con el explorador del navegador y guarda cada archivo dentro de
 * `subcarpetas` (por ejemplo Cliente/mmaaaa/Control de facturas), que se crean si no
 * están; si lo elegido ya es la primera (la del cliente), no se repite.
 * `null` si se cerró sin elegir (no se guarda nada); si no, la ruta donde quedaron.
 */
export async function guardarEnCarpeta(
  archivos: readonly { nombre: string; obtener: () => Promise<Blob> }[],
  subcarpetas: readonly string[] = [],
): Promise<string | null> {
  const elegir = (window as unknown as { showDirectoryPicker: (o: object) => Promise<CarpetaElegida> }).showDirectoryPicker;
  let carpeta: CarpetaElegida;
  try {
    carpeta = await elegir({ id: 'control-fct', mode: 'readwrite', startIn: 'downloads' });
  } catch (e) {
    if (e instanceof DOMException && e.name === 'AbortError') return null;
    throw e;
  }
  const ruta = [carpeta.name];
  const yaEsLaPrimera = !!subcarpetas[0] && carpeta.name.toLocaleLowerCase() === subcarpetas[0].toLocaleLowerCase();
  for (const nombre of yaEsLaPrimera ? subcarpetas.slice(1) : subcarpetas) {
    carpeta = await carpeta.getDirectoryHandle(nombre, { create: true });
    ruta.push(nombre);
  }
  for (const a of archivos) {
    const archivo = await carpeta.getFileHandle(a.nombre, { create: true });
    const escritura = await archivo.createWritable();
    await escritura.write(await a.obtener());
    await escritura.close();
  }
  return ruta.join('/');
}

/** Como el backend (paths.nombre_carpeta): sin caracteres prohibidos ni punto o espacio al final. */
export function nombreCarpeta(texto: string): string {
  return texto.replace(/[\\/*?:"<>|]/g, '').trim().replace(/[. ]+$/, '') || 'Cliente';
}

export function descargarBlob(nombre: string, blob: Blob): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = nombre;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
  // En la app de escritorio avisa la ventana cuando terminó de guardar (desktop.py). En el
  // navegador no hay quién avise: sin esto el panel de la última descarga no salía nunca.
  const w = window as unknown as { pywebview?: unknown; __descargaTerminada?: (nombre: string, ruta: string, ok: boolean, tamano: number) => void };
  if (!w.pywebview) w.__descargaTerminada?.(nombre, '', true, blob.size);
}
