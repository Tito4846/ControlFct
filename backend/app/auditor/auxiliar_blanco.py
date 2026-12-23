"""El auxiliar FO 04-01 del estudio, en blanco para llenar a mano.

Es la plantilla original (`plantillas/auxiliar-en-blanco.xlsx`) sin ningún comprobante:
queda su formato, sus títulos y las fórmulas en amarillo, que se calculan solas al
cargar datos. Dos hojas: «Mis comprobantes» (ARCA) y «Xubio» (Libro IVA).
"""

from __future__ import annotations

from pathlib import Path

from openpyxl import load_workbook

from ..core.archivos_excel import guardar_excel
from ..core.controles import limpiar_nombre, mes_anio

PREFIJO = "Auxiliar FO 04-01 - "
PLANTILLA = Path(__file__).with_name("plantillas") / "auxiliar-en-blanco.xlsx"

# La plantilla es la de Compras: en Ventas la otra parte es el cliente.
_TITULOS_VENTAS = {
    "Mis comprobantes": {
        "A5": "Mis Comprobantes Emitidos - CUIT ",
        "G6": "Tipo Doc. Receptor",
        "H6": "Nro. Doc. Receptor",
        "I6": "Denominación Receptor",
    },
    "Xubio": {"D5": "Cliente"},
}

# Los clientes sin Xubio (MATERIALES): la hoja es la del Libro IVA de su sistema.
HOJA_LIBRO_PROPIO = "Libro IVA"


def _para_libro_propio(wb) -> None:
    """La hoja «Xubio» pasa a «Libro IVA» y su clave acepta también cómo escribe los
    comprobantes ese sistema («A0003-00000010», sin guion tras la letra y con punto de
    venta de 4 dígitos); la original espera siempre «A-00003-00000010»."""
    libro = wb["Xubio"]
    libro.title = HOJA_LIBRO_PROPIO
    for (celda,) in libro.iter_rows(min_row=6, min_col=23, max_col=23):  # columna W
        r = celda.row
        celda.value = (
            f'=IF(C{r}="","",RIGHT("00000"&SUBSTITUTE(MID(C{r},2,LEN(C{r})-10),"-",""),5)'
            f'&"-"&RIGHT(C{r},8)&SUBSTITUTE(E{r},"-",""))'
        )
    for fila in wb["Mis comprobantes"].iter_rows(min_row=7):
        for c in fila:
            if isinstance(c.value, str) and c.value.startswith("="):
                c.value = c.value.replace("Xubio!", f"'{HOJA_LIBRO_PROPIO}'!")


def nombre_auxiliar(operacion: str, fecha_desde: str, cliente: str) -> str:
    return f"{PREFIJO}{operacion} - {mes_anio(fecha_desde)} - {limpiar_nombre(cliente).rstrip('. ')}.xlsx"


def crear_auxiliar(ruta: Path | str, operacion: str, libro_propio: bool = False) -> Path:
    """Deja en `ruta` el FO 04-01 de «Compras» o «Ventas», en blanco. `libro_propio`: el
    cliente no usa Xubio."""
    wb = load_workbook(PLANTILLA)
    if operacion == "Ventas":
        for hoja, titulos in _TITULOS_VENTAS.items():
            for celda, titulo in titulos.items():
                wb[hoja][celda] = titulo
    if libro_propio:
        _para_libro_propio(wb)
    return guardar_excel(wb, ruta)
