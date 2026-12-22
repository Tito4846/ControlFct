import Swal from 'sweetalert2';
import { Advertencia, FilaFaltanteExcel } from '../../core/models';
import { HojasExcel, claveExcel, mostrarVentanaDeErrores } from './ventana-errores';

const fila = (f: Partial<FilaFaltanteExcel>): FilaFaltanteExcel => ({
  fecha: '01/11/2026',
  tipo: '1 - Factura A',
  comprobante: 'A-00001-00000010',
  cuit: '30707310657',
  razon: 'PROVEEDOR',
  iva: null,
  iva_detalle: [],
  total: null,
  ...f,
});

const FACTURA = fila({
  comprobante: 'A-00001-00000010',
  iva: 7120,
  iva_detalle: [
    { alicuota: '21%', monto: 5000 },
    { alicuota: '27%', monto: 2120 },
  ],
  total: 40000,
});
const NC = fila({ tipo: '3 - Nota de Crédito A', comprobante: 'A-00001-00000011', iva: 210, iva_detalle: [{ alicuota: '21%', monto: 210 }], total: 1210 });
const FACTURA_C = fila({ tipo: '11 - Factura C', comprobante: 'C-00003-00003182', iva: 0, total: 24500 });
/** Como llegaba antes: sin el número de IVA, solo el desglose. */
const SIN_NUMERO = fila({ comprobante: 'A-00002-00000001', iva: undefined, iva_detalle: [{ alicuota: '21%', monto: 3414.15 }], total: 19672.15 });

const abrir = async (filas: FilaFaltanteExcel[]) => {
  const hojas: HojasExcel = { sinLibro: new Map([[claveExcel('Acme', 'Compras'), filas]]), sinArca: new Map() };
  const errores: Advertencia[] = [];
  void mostrarVentanaDeErrores(errores, [{ cliente: 'Acme', operacion: 'Compras', arca: 2, xubio: 0, coinciden: 0, a_corregir: 2 }], true, () => {}, `test-${Math.random()}`, hojas);
  await new Promise((r) => setTimeout(r, 0));
  const popup = Swal.getPopup()!;
  const tabla = popup.querySelector<HTMLTableElement>('[data-bloque="subir"] table')!;
  const titulos = [...tabla.querySelectorAll('thead th')].map((th) => th.textContent?.trim());
  const celda = (i: number, nombre: string) => tabla.querySelectorAll('tbody tr')[i].querySelectorAll<HTMLElement>('td')[titulos.indexOf(nombre)];
  const suma = (k: string) => tabla.querySelector<HTMLElement>(`tfoot [data-suma="${k}"]`)!;
  return { popup, tabla, titulos, celda, suma };
};

describe('«Subir a Xubio»: una columna IVA, tooltip y totales de lo tildado', () => {
  afterEach(() => Swal.close());

  it('una sola columna IVA, con el importe, justo antes de Total', async () => {
    const { titulos, celda } = await abrir([FACTURA, FACTURA_C, SIN_NUMERO]);
    expect(titulos.slice(-2)).toEqual(['IVA', 'Total']);
    expect(titulos).not.toContain('Total IVA');
    expect(celda(0, 'IVA').textContent).toBe('7.120,00');
    expect(celda(1, 'IVA').textContent).toBe('0,00');
    // Sin el número, se suma el desglose.
    expect(celda(2, 'IVA').textContent).toBe('3.414,15');
  });

  it('el tooltip propio muestra el desglose al pasar el mouse, sin title', async () => {
    const { celda } = await abrir([FACTURA, FACTURA_C]);
    const iva = celda(0, 'IVA');
    expect(iva.title).toBe('');
    expect(iva.dataset['desglose']).toBe('IVA 21%: 5.000,00 · IVA 27%: 2.120,00');
    expect(celda(1, 'IVA').dataset['desglose']).toBe('Sin IVA discriminado');

    iva.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
    const tip = document.querySelector<HTMLElement>('.ve-tip')!;
    expect(tip.hidden).toBe(false);
    expect(tip.textContent).toBe('IVA 21%: 5.000,00 · IVA 27%: 2.120,00');
    iva.dispatchEvent(new MouseEvent('mouseout', { bubbles: true }));
    expect(tip.hidden).toBe(true);
  });

  it('las NC se ven en negativo y restan en los totales de lo tildado', async () => {
    const { tabla, celda, suma } = await abrir([FACTURA, NC]);
    expect(celda(1, 'IVA').textContent).toBe('-210,00');
    expect(celda(1, 'Total').textContent).toBe('-1.210,00');
    expect(celda(1, 'Total').classList).toContain('ve-negativo');
    expect(suma('iva').textContent).toBe('6.910,00');
    expect(suma('total').textContent).toBe('38.790,00');

    const [cajaFactura] = tabla.querySelectorAll<HTMLInputElement>('input[data-incluir]');
    cajaFactura.click();
    expect(suma('total').textContent).toBe('-1.210,00');
    expect(suma('total').classList).toContain('ve-negativo');

    const todas = tabla.querySelector<HTMLInputElement>('input[data-incluir-todas]')!;
    todas.checked = false;
    todas.dispatchEvent(new Event('change'));
    expect(suma('iva').textContent).toBe('0,00');
    expect(suma('total').textContent).toBe('0,00');
  });
});
