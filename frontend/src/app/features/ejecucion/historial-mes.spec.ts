import { describe, expect, it } from 'vitest';
import { EstadoOperacion, ResumenEjecucion } from '../../core/models';
import { estadoDe, historialPorMes, yaControlados } from './historial-mes';

const op = (x: Partial<EstadoOperacion> = {}): EstadoOperacion => ({
  cliente: 'UNO', operacion: 'Compras', desde: '01/11/2026', hasta: '30/11/2026', termino: true,
  faltan: 0, corregir: 0, consultar: 0, graves: 0, libro_propio: false, subido: null, ...x,
});
const control = (id: string, creada: string, ...operaciones: EstadoOperacion[]) =>
  ({ id, creada, estado: 'finalizada', operaciones }) as unknown as ResumenEjecucion;

describe('estadoDe', () => {
  it('«Al día» solo sin nada pendiente; lo subido espera otro control', () => {
    expect(estadoDe(op()).tipo).toBe('al_dia');
    expect(estadoDe(op({ faltan: 13, corregir: 2 })).texto).toBe('Faltan cargar 13');
    expect(estadoDe(op({ faltan: 1 })).texto).toBe('Falta cargar 1');
    expect(estadoDe(op({ consultar: 2 })).tipo).toBe('pendiente');
    expect(estadoDe(op({ faltan: 13, subido: { fecha: '', como: 'manual' } })).tipo).toBe('subido');
    expect(estadoDe(op({ termino: false })).tipo).toBe('incompleto');
    expect(estadoDe(op({ termino: false }), true).tipo).toBe('curso');
  });
});

describe('historialPorMes', () => {
  it('gana el último control terminado y quedan todos para abrir', () => {
    const [m] = historialPorMes([
      control('c', '2026-12-03', op({ termino: false })),
      control('b', '2026-12-02', op({ faltan: 2, hasta: '24/11/2026' })),
      control('a', '2026-12-01', op({ faltan: 9 })),
    ]);
    expect(m.titulo).toBe('Noviembre 2026');
    expect(m.clientes[0].operaciones).toMatchObject([{ id: 'b', texto: 'Faltan cargar 2', corte: 'al 24/11' }]);
    expect(m.clientes[0].controles.map((x) => x.id)).toEqual(['c', 'b', 'a']);
  });

  it('un control nuevo sin pendientes pasa lo subido a «Al día»', () => {
    const [m] = historialPorMes([control('b', '2026-12-02', op()), control('a', '2026-12-01', op({ faltan: 2, subido: { fecha: '', como: 'xubio' } }))]);
    expect(m.clientes[0].operaciones[0].tipo).toBe('al_dia');
  });

  it('ordena los meses, aparta los rangos y dice quién falta', () => {
    const meses = historialPorMes(
      [
        control('a', '2026-12-01', op({ desde: '01/10/2026', hasta: '31/10/2026' }), op({ cliente: 'DOS' })),
        control('r', '2026-11-30', op({ cliente: 'TRES', desde: '01/11/2025', hasta: '31/10/2026' })),
      ],
      ['UNO', 'DOS', 'TRES'],
    );
    expect(meses.map((m) => m.clave)).toEqual(['2026-11', '2026-10', '01/11/2025 al 31/10/2026']);
    expect(meses[0].sinControlar).toEqual(['UNO', 'TRES']);
    expect(meses[1].sinControlar).toEqual(['DOS']); // TRES está en el rango que incluye octubre
    expect(meses[2].sinControlar).toEqual([]);
  });
});

describe('yaControlados', () => {
  const pedido = { cliente: 'UNO', desde: '01/11/2026', hasta: '30/11/2026', ventas: true, compras: true };
  const historial = [control('v', '2026-12-02', op({ operacion: 'Ventas' })), control('c', '2026-12-01', op({ faltan: 13 }))];

  it('resume lo que ya hay de ese mes y lleva al que tiene pendientes', () => {
    expect(yaControlados(historial, [pedido])).toEqual([{ cliente: 'UNO', texto: 'Compras: faltan cargar 13 · Ventas: al día', id: 'c' }]);
    expect(yaControlados(historial, [{ ...pedido, compras: false }])[0].texto).toBe('Ventas: al día');
  });

  it('no avisa de otro mes, otro cliente ni de controles que no terminaron', () => {
    expect(yaControlados(historial, [{ ...pedido, desde: '01/10/2026', hasta: '31/10/2026' }])).toEqual([]);
    expect(yaControlados(historial, [{ ...pedido, cliente: 'DOS' }])).toEqual([]);
    expect(yaControlados([control('x', '2026-12-01', op({ termino: false }))], [pedido])).toEqual([]);
  });
});
