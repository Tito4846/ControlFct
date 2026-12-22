import { TestBed } from '@angular/core/testing';
import { vi } from 'vitest';
import { DemoGemini, PASOS_GEMINI, duracionPaso } from './demo-gemini';

describe('DemoGemini: cómo sacar la clave, paso a paso', () => {
  beforeEach(() => {
    // jsdom no trae showModal/close.
    HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.open = true; };
    HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) { this.open = false; };
    vi.useFakeTimers();
  });
  afterEach(() => vi.useRealTimers());

  function abrir() {
    const f = TestBed.createComponent(DemoGemini);
    const el = f.nativeElement as HTMLElement;
    const pedidos = { cargar: 0 };
    f.componentInstance.cargarClave.subscribe(() => pedidos.cargar++);
    f.componentInstance.abrir();
    f.detectChanges();
    const pasar = (ms: number) => { vi.advanceTimersByTime(ms); f.detectChanges(); };
    const titulo = () => el.querySelector('.dg-sub p')!.textContent!.trim();
    const play = () => el.querySelector<HTMLButtonElement>('.dg-play')!;
    return { f, el, pedidos, pasar, titulo, play };
  }

  it('se reproduce sola hasta el final y ofrece verla de nuevo', () => {
    const { f, el, pedidos, pasar, titulo, play } = abrir();
    PASOS_GEMINI.forEach((p, i) => {
      expect(titulo()).toBe(`${i + 1}. ${p.titulo}`);
      pasar(duracionPaso(i) - 200);
      expect(el.querySelector('.dg-onda')).not.toBeNull(); // el cursor hace clic
      if (i === 3) expect(el.querySelector('.dg-campo')!.textContent).toBe('Conversor de facturas');
      pasar(200);
    });
    expect(play().getAttribute('aria-label')).toBe('Ver de nuevo');
    const [van, total] = el.querySelector('.dg-tiempo')!.textContent!.split(' / ');
    expect(van).toBe(total);
    expect(pedidos.cargar).toBe(0); // sola no abre la ventana de la clave
    play().click();
    f.detectChanges();
    expect(titulo()).toContain(PASOS_GEMINI[0].titulo);
    expect(play().getAttribute('aria-label')).toBe('Pausar');
  });

  it('en pausa no avanza', () => {
    const { f, pasar, titulo, play } = abrir();
    play().click();
    f.detectChanges();
    pasar(60_000);
    expect(titulo()).toContain(PASOS_GEMINI[0].titulo);
    expect(play().getAttribute('aria-label')).toBe('Reproducir');
  });

  it('se salta de paso con la barra y al final se puede cargar la clave', () => {
    const { f, el, pedidos, pasar, titulo } = abrir();
    el.querySelectorAll<HTMLButtonElement>('.dg-tramos button')[PASOS_GEMINI.length - 1].click();
    f.detectChanges();
    expect(titulo()).toBe('7. Pegala en la app');
    pasar(duracionPaso(6));
    el.querySelector<HTMLButtonElement>('.dg-fin button')!.click();
    f.detectChanges();
    expect(pedidos.cargar).toBe(1);
    expect(el.querySelector('dialog')!.open).toBe(false);
  });
});
