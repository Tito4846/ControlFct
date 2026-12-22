import { describe, expect, it } from 'vitest';

import type { PasoEjecucion } from '../../core/models';
import { etapasDe } from './ejecucion.reglas';

const paso = (id: string, estado: PasoEjecucion['estado']) => ({ id, etiqueta: id, estado, mensaje: '', inicio: null, fin: null }) as PasoEjecucion;

describe('un cliente frenado por la mitad', () => {
  const pasos = [paso('arca_ventas', 'ok'), paso('arca_compras', 'pendiente'), paso('xubio', 'ok'), paso('auditoria_ventas', 'pendiente')];
  const estados = (corriendo: boolean) => etapasDe(pasos, false, corriendo).map((e) => e.estado);

  it('mientras corre, la etapa a medias sigue en marcha', () => {
    expect(estados(true)).toEqual(['procesando', 'ok', 'pendiente']);
  });

  it('frenado, queda pendiente en vez de girar', () => {
    expect(estados(false)).toEqual(['pendiente', 'ok', 'pendiente']);
  });
});
