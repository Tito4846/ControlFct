import { describe, expect, it } from 'vitest';
import { Advertencia } from '../../core/models';
import { etapasDe } from './ejecucion.reglas';
import { sinXubio } from './sin-xubio';
import { tareasDe } from './tareas';

function adv(tipo: Advertencia['tipo'], cliente: string): Advertencia {
  return {
    tipo, cliente, operacion: 'Compras', gravedad: 'corregir', titulo: 't', detalle: '2 no están en el libro: subilos a Xubio.',
    acciones: [], total: 2, comprobantes: [], a_corregir: 2,
  } as unknown as Advertencia;
}

describe('clientes sin Xubio (MATERIALES)', () => {
  it('los textos hablan del Libro IVA y no de Xubio', () => {
    expect(sinXubio('Cambiá la letra en Xubio')).toBe('Cambiá la letra en el Libro IVA');
    expect(sinXubio('Corrección en Xubio')).toBe('Corrección en el sistema');
    expect(sinXubio('<button data-subir aria-label="Subir a Xubio">')).toBe('<button data-subir aria-label="Cargar en el sistema">');
  });

  it('las tareas de Materiales no mandan a Xubio; las de los demás sí', () => {
    const esPropio = (c: string) => c === 'MATERIALES SAN FERNANDO S.A.';
    const [m, otro] = tareasDe([adv('faltante_en_xubio', 'MATERIALES SAN FERNANDO S.A.'), adv('faltante_en_xubio', 'PICCININI')], esPropio);
    expect(m.orden).toContain('sistema del cliente');
    expect(m.orden + m.porque).not.toContain('Xubio');
    expect(m.destino).toBeUndefined();
    expect(otro.orden).toContain('Xubio');
    const [letra] = tareasDe([adv('letra_distinta', 'MATERIALES SAN FERNANDO S.A.')], esPropio);
    expect(letra.orden).toBe('Cambiá la letra de 2 comprobantes en el sistema del cliente');
  });

  it('sin Xubio son dos etapas: ARCA y la auditoría con el Libro IVA', () => {
    expect(etapasDe([], true).map((e) => e.titulo)).toEqual(['ARCA', 'Auditoría con el Libro IVA']);
    expect(etapasDe([]).map((e) => e.titulo)).toEqual(['ARCA', 'Xubio', 'Auditoría']);
  });
});
