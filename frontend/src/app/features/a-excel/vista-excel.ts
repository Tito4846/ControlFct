import { Component, input, output } from '@angular/core';
import { VistaArchivo, VistaDeArchivo } from '../../core/ui/vista-archivo';

/**
 * La planilla del ojo de Ejecuciones para el Excel que arma el Conversor. Va en un
 * componente aparte porque acá `app-vista-archivo` es la foto o el PDF original.
 */
@Component({
  selector: 'app-vista-excel',
  imports: [VistaArchivo],
  template: `<app-vista-archivo [abierta]="abierta()" [nombre]="nombre()" [vista]="vista()" [cargando]="!vista()" (cerrado)="cerrado.emit()" />`,
})
export class VistaExcel {
  readonly abierta = input(false);
  readonly nombre = input('');
  readonly vista = input<VistaDeArchivo | null>(null);
  readonly cerrado = output<void>();
}
