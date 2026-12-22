/**
 * Clientes que no usan Xubio (MATERIALES SAN FERNANDO): el control cruza ARCA con
 * el Libro IVA que exporta su propio sistema. Lo que la pantalla diría de Xubio
 * se dice del Libro IVA o del sistema del cliente (como `sin_xubio` del backend).
 *
 * Solo se reemplaza «Xubio» con mayúscula: los nombres de clases y atributos del
 * HTML (`data-…`) van en minúscula y no se tocan.
 */
const REEMPLAZOS: readonly [RegExp, string][] = [
  [/Subir desde Faltantes a Xubio/g, 'Cargar en el sistema del cliente'],
  [/desde «Faltantes a Xubio»/g, 'en el sistema del cliente'],
  [/«?Faltantes a Xubio»?/g, 'el sistema del cliente'],
  [/Subir (\d+ )?a Xubio/g, 'Cargar $1en el sistema'],
  [/Corrección en Xubio/g, 'Corrección en el sistema'],
  [/ARCA ?\/ ?Xubio/g, 'ARCA / Libro IVA'],
  [/ en Xubio/g, ' en el Libro IVA'],
  [/ a Xubio/g, ' al Libro IVA'],
  [/ de Xubio/g, ' del Libro IVA'],
  [/ y Xubio/g, ' y el Libro IVA'],
  [/Xubio/g, 'Libro IVA'],
];

export function sinXubio(texto: string): string {
  return REEMPLAZOS.reduce((t, [patron, nuevo]) => t.replace(patron, nuevo), texto);
}
