import { describe, expect, it } from 'vitest';
import { esExplicacion, lineaLegible, ultimaLinea } from './registro-control';

describe('línea del registro debajo del avance', () => {
  it('va sin las marcas del registro', () => {
    expect(lineaLegible(' [OK] · Se cargó el Libro IVA Compras')).toBe('Se cargó el Libro IVA Compras');
    expect(lineaLegible('-> No se generó ningún archivo')).toBe('No se generó ningún archivo');
    expect(lineaLegible(' ==========')).toBe('');
  });

  it('reconoce las líneas que explican un error', () => {
    expect(esExplicacion({ cuando: '', texto: '      Qué pasó: No hubo conexión', tipo: 'info' })).toBe(true);
    expect(esExplicacion({ cuando: '', texto: ' [OK] Listo', tipo: 'ok' })).toBe(false);
  });

  it('muestra la última línea que dice algo', () => {
    const l = ultimaLinea([
      { cuando: '', texto: ' [INICIO] CONTROL DE FACTURAS', tipo: 'info' },
      { cuando: '', texto: ' [ERROR] Xubio · Ventas: sin internet', tipo: 'error' },
      { cuando: '', texto: '      Detalle técnico: net::ERR', tipo: 'info' },
      { cuando: '', texto: ' ======', tipo: 'info' },
    ]);
    expect(l?.tipo).toBe('error');
    expect(ultimaLinea([])).toBeNull();
  });
});
