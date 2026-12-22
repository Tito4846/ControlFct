import { TestBed } from '@angular/core/testing';
import { LecturaExcel } from '../../core/models';
import { HistorialConversor, claveDe, tipoCorto } from './historial';

const lectura = (numero: string, tipo = '1 - Factura A', total = 1000): LecturaExcel =>
  ({
    archivo: `${numero}.pdf`,
    tipo: 'comprobante',
    metodo: 'pdf',
    encabezado: { emisor: 'ABATE GROUP S.R.L.', emisor_cuit: '30717676269', receptor: 'ESTUDIO S.A.', receptor_cuit: '30710809883', tipo, numero },
    items: [],
    totales: { total },
    iva_alicuotas: [],
    tributos: [],
    hojas: [],
    texto: 'texto crudo largo',
    dudas: {},
    corregidos: {},
    avisos: [],
    verificaciones: [],
  }) as unknown as LecturaExcel;

describe('Historial del Conversor', () => {
  beforeEach(() => {
    localStorage.removeItem('cf-historial-v1');
    TestBed.resetTestingModule();
  });

  it('abrevia el tipo y arma la clave del comprobante', () => {
    expect(tipoCorto('1 - Factura A')).toBe('FC A');
    expect(tipoCorto('3 - Nota de Crédito B')).toBe('NC B');
    expect(claveDe(lectura('00001-00002748'))).toBe('30717676269|FC A|0000100002748');
    expect(claveDe(lectura(''))).toBe('');
  });

  it('registra, junta lo que se hizo con el mismo comprobante y lo guarda en el navegador', () => {
    const h = TestBed.inject(HistorialConversor);
    h.registrar(lectura('00001-00002748'), 'excel', { empresa: 'ESTUDIO S.A.', operacion: 'Compras' });
    h.registrar(lectura('00001-00000111', '11 - Factura C', 45000), 'excel');
    h.registrar(lectura('00001-00002748'), 'xubio');

    expect(h.cantidad()).toBe(2);
    const [ultimo] = h.registros();
    expect(ultimo.numero).toBe('00001-00002748');
    expect(ultimo.estados).toEqual(['excel', 'xubio']);
    expect(ultimo.razonSocial).toBe('ABATE GROUP S.R.L.');
    expect(ultimo.empresa).toBe('ESTUDIO S.A.');
    expect(ultimo.lectura.texto).toBe('');
    expect(h.deLectura(lectura('00001-00000111', '11 - Factura C'))?.tipo).toBe('FC C');
    expect(h.deLectura(lectura('00009-00000001'))).toBeNull();

    // Otra pantalla (o recargar) lo vuelve a leer del navegador.
    TestBed.resetTestingModule();
    expect(TestBed.inject(HistorialConversor).cantidad()).toBe(2);
  });
});
