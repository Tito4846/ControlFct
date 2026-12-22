/**
 * El zoom de toda la página (`html { zoom: … }` en styles.css: 90 %, en la web y en la
 * app de Windows).
 *
 * Con zoom, el navegador mide en píxeles de la pantalla (`getBoundingClientRect`,
 * `clientX`, `innerWidth`), pero `top`/`left`/`translate` y el `scrollTop` de un
 * contenedor interno van en píxeles de la página, que después se achican. Para poner
 * algo donde se midió hay que dividir por este número.
 */
export function zoomPagina(): number {
  const z = parseFloat(getComputedStyle(document.documentElement).zoom);
  return z > 0 ? z : 1;
}

/** El rectángulo de un elemento, en píxeles de la página (para posicionar con `fixed`). */
export function rectEnPagina(el: Element): { top: number; left: number; right: number; bottom: number; width: number; height: number } {
  const z = zoomPagina();
  const r = el.getBoundingClientRect();
  return { top: r.top / z, left: r.left / z, right: r.right / z, bottom: r.bottom / z, width: r.width / z, height: r.height / z };
}

/** El tamaño de la ventana, en píxeles de la página. */
export function ventanaEnPagina(): { ancho: number; alto: number } {
  const z = zoomPagina();
  return { ancho: window.innerWidth / z, alto: window.innerHeight / z };
}
