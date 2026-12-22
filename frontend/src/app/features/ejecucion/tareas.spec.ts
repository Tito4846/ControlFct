import { describe, expect, it } from 'vitest';

import type { Advertencia } from '../../core/models';
import { ordenDe, sinLoNormal } from './tareas';

describe('sinLoNormal', () => {
  it('saca las aclaraciones de lo que es normal y deja lo que hay que revisar', () => {
    const detalle =
      '1 a revisar: está en Xubio y ARCA no lo informa en este período. 9 son tiques o extractos bancarios: ARCA no los informa en Mis Comprobantes, es normal.';
    expect(sinLoNormal(detalle)).toBe('1 a revisar: está en Xubio y ARCA no lo informa en este período.');
  });

  it('si solo había lo normal queda vacío (la tarea usa el título)', () => {
    expect(sinLoNormal('2 de proveedores del exterior (CUIT genérico): ARCA no los informa, es normal.')).toBe('');
    expect(sinLoNormal(null)).toBe('');
  });
});

describe('Xubio sin el Libro IVA del período', () => {
  const vacio: Advertencia = {
    tipo: 'xubio_vacio', gravedad: 'grave', cliente: 'FISCALES', operacion: 'Ventas', titulo: 'Xubio no tiene nada cargado en el Libro IVA Ventas',
    detalle: '', acciones: ['Subir a Xubio'], total: 0, comprobantes: [], hoja: null,
  };

  it('manda a cargarlos en Xubio, no a revisar el nombre de la empresa', () => {
    const o = ordenDe(vacio);
    expect(o?.orden).toContain('Cargá en Xubio');
    expect(o?.orden).not.toContain('se llame igual');
    expect(o?.destino).toEqual({ texto: 'Ir a Subir a Xubio', ruta: '/convertir-aux' });
  });

  it('con Libro IVA propio pide revisar el archivo cargado', () => {
    expect(ordenDe(vacio, true)?.orden).toContain('Revisá el Libro IVA que cargaste');
  });
});
