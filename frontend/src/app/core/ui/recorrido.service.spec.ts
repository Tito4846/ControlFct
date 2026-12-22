import { TestBed } from '@angular/core/testing';
import { RecorridoService } from './recorrido.service';

describe('RecorridoService: la ayuda sale sola una vez por instalación', () => {
  const clave = 'cf-recorrido-inicial-visto';
  const yaVisto = (s: RecorridoService) => (s as unknown as { yaVisto(): boolean }).yaVisto();
  const marcar = (s: RecorridoService) => (s as unknown as { marcarVisto(): void }).marcarVisto();

  beforeEach(() => localStorage.removeItem(clave));

  it('una reinstalación la vuelve a mostrar; la misma instalación, no', () => {
    const s = TestBed.inject(RecorridoService);
    s.definirInstalacion('20261201100000', '/zzz');
    expect(yaVisto(s)).toBe(false);
    marcar(s);
    expect(yaVisto(s)).toBe(true);

    const otra = new RecorridoService();
    otra.definirInstalacion('20261205090000', '/zzz');
    expect(yaVisto(otra)).toBe(false);
  });

  it('en el navegador (sin instalación) se recuerda como antes', () => {
    localStorage.setItem(clave, '1');
    const s = new RecorridoService();
    s.definirInstalacion(null, '/zzz');
    expect(yaVisto(s)).toBe(true);
  });
});
