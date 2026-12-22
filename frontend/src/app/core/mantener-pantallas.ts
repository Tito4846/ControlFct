import { Injectable } from '@angular/core';
import { ActivatedRouteSnapshot, BaseRouteReuseStrategy, DetachedRouteHandle, Route } from '@angular/router';

/**
 * Las rutas con `data: { mantener: true }` no se destruyen al cambiar de pantalla: se
 * guardan y vuelven como estaban. En el Conversor de facturas, así sigue la lectura
 * de una foto (y lo ya leído) mientras se mira otra pantalla. Se pierde al recargar.
 */
@Injectable()
export class MantenerPantallas extends BaseRouteReuseStrategy {
  private readonly guardadas = new Map<Route, DetachedRouteHandle>();

  override shouldDetach(ruta: ActivatedRouteSnapshot): boolean {
    return !!ruta.routeConfig?.data?.['mantener'];
  }

  override store(ruta: ActivatedRouteSnapshot, pantalla: DetachedRouteHandle | null): void {
    if (!ruta.routeConfig) return;
    if (pantalla) this.guardadas.set(ruta.routeConfig, pantalla);
    else this.guardadas.delete(ruta.routeConfig);
  }

  override shouldAttach(ruta: ActivatedRouteSnapshot): boolean {
    return !!ruta.routeConfig && this.guardadas.has(ruta.routeConfig);
  }

  override retrieve(ruta: ActivatedRouteSnapshot): DetachedRouteHandle | null {
    return (ruta.routeConfig && this.guardadas.get(ruta.routeConfig)) ?? null;
  }
}
