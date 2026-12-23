"""El auxiliar FO 04-01 del estudio, en blanco para llenar a mano.

Es la plantilla original (`plantillas/auxiliar-en-blanco.xlsx`) sin ningún comprobante:
queda su formato, sus títulos y las fórmulas en amarillo, que se calculan solas al
cargar datos. Dos hojas: «Mis comprobantes» (ARCA) y «Xubio» (Libro IVA).
"""

from __future__ import annotations

from copy import copy
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.formula.translate import Translator
from openpyxl.utils import get_column_letter

from ..core.archivos_excel import guardar_excel
from ..core.controles import limpiar_nombre, mes_anio
from .libro_iva_flexible import normalizar_titulo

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

# Los clientes sin Xubio (MATERIALES): la hoja es la del Libro IVA de su sistema, con las
# columnas y el orden en que lo exporta, para pegar la exportación entera en A5 (con sus
# títulos) o en A6 (sin ellos).
HOJA_LIBRO_PROPIO = "Libro IVA"
TITULOS_LIBRO_PROPIO: dict[str, tuple[str | None, ...]] = {
    "Compras": (
        "Fecha", "Tipo", "Nro comprobante", "Razon Social", "CAT", "CUIT", "Importe Neto", "Exento", "Iva 21",
        "Iva 10,5", "Iva 27", "Iva 5,25", "Iva 2,5", "Iva No D", "Perc Iva", "Perc IB", "Otras Perc", "Total",
    ),
    # La quinta viene sin título.
    "Ventas": (
        "Fecha", "Tipo", "Nro. De comprobante", "Razon Social", None, "Cat", "CUIT", "Importe neto", "exento",
        "Iva 21", "Iva 27", "Iva 10,5", "Perc", "perc", "Perc IIBB", "Otras perc", "Total",
    ),
}
_FILAS_PLANTILLA = 1000
FILAS_LIBRO_PROPIO = 2000  # en un mes tiene cerca de 1000 ventas
_ANCHOS = {"fecha": 11.5, "tipo": 7, "razon social": 38.5, "cat": 6, "cuit": 15, "total": 17}


def _agregar_filas(ws, primera: int) -> None:
    """Sigue la plantilla (formato y fórmulas) hasta `FILAS_LIBRO_PROPIO`."""
    ultima = primera + _FILAS_PLANTILLA - 1
    for r in range(ultima + 1, primera + FILAS_LIBRO_PROPIO):
        for base in ws[ultima]:
            nueva = ws.cell(r, base.column)
            nueva._style = copy(base._style)
            if isinstance(base.value, str) and base.value.startswith("="):
                nueva.value = Translator(base.value, origin=base.coordinate).translate_formula(nueva.coordinate)


def _para_libro_propio(wb, operacion: str) -> None:
    """La hoja «Xubio» pasa a «Libro IVA», con las columnas del sistema del cliente. Las
    fórmulas amarillas quedan en W, X e Y, fuera de lo que se pega."""
    arca, libro = wb["Mis comprobantes"], wb["Xubio"]
    _agregar_filas(arca, 7)
    _agregar_filas(libro, 6)
    fin_arca, fin_libro = 6 + FILAS_LIBRO_PROPIO, 5 + FILAS_LIBRO_PROPIO
    libro.title = HOJA_LIBRO_PROPIO

    titulos = TITULOS_LIBRO_PROPIO[operacion]
    letra = {normalizar_titulo(t): get_column_letter(i) for i, t in enumerate(titulos, start=1)}
    primer_importe = titulos.index("CUIT") + 2
    texto_cab, importe_cab = copy(libro["D5"]._style), copy(libro["G5"]._style)
    texto, importe = copy(libro["D6"]._style), copy(libro["G6"]._style)
    for col in range(1, 23):
        libro.cell(5, col).value = titulos[col - 1] if col <= len(titulos) else None
        libro.cell(5, col)._style = copy(importe_cab if col >= primer_importe else texto_cab)
        for r in range(6, fin_libro + 1):
            libro.cell(r, col)._style = copy(importe if col >= primer_importe else texto)
    for r in range(6, fin_libro + 1):
        libro.cell(r, 1).number_format = "DD/MM/YYYY"

    # La plantilla agrupa anchos de varias columnas y oculta algunas: se definen de nuevo.
    for clave in [k for k, d in libro.column_dimensions.items() if d.min and d.min <= 22]:
        del libro.column_dimensions[clave]
    for col in range(1, 23):
        d = libro.column_dimensions[get_column_letter(col)]
        if col > len(titulos):
            d.hidden = True
        else:
            d.width = _ANCHOS.get(normalizar_titulo(titulos[col - 1]), 15 if col == 3 or col >= primer_importe else 6)

    comp, doc, total = letra["nro comprobante"], letra["cuit"], letra["total"]
    ivas = [letra[t] for t in ("iva 21", "iva 105", "iva 27", "iva 525", "iva 25") if t in letra]
    for r in range(6, fin_libro + 1):
        # «A0003-00000010» (o «A-00003-00000010») -> «00003-00000010», como en la otra hoja.
        numero = f'RIGHT("00000"&SUBSTITUTE(MID({comp}{r},2,LEN({comp}{r})-10),"-",""),5)&"-"&RIGHT({comp}{r},8)'
        # Exporta el DNI con forma de CUIT («11-222333-0»): sin el último dígito (ni ceros adelante) es el de ARCA.
        digitos = f'SUBSTITUTE({doc}{r},"-","")'
        documento = f'IF(AND(ISNUMBER(FIND("-",{doc}{r})),LEN({digitos})<>11),LEFT({digitos},LEN({digitos})-1)*1,{digitos})'
        libro[f"W{r}"] = f'=IF({comp}{r}="","",{numero}&{documento})'
        for col, suma, indice in (("X", "+".join(f"{c}{r}" for c in ivas), 2), ("Y", f"{total}{r}", 3)):
            en_arca = f"VLOOKUP(W{r},'Mis comprobantes'!$Q$7:$S${fin_arca},{indice},0)"
            # En el libro las notas de crédito van en negativo; en ARCA, en positivo.
            libro[f"{col}{r}"] = (
                f'=IF({comp}{r}="","",IF(ABS({suma}-IF({total}{r}>0,1,-1)*{en_arca})<=0.02,"Ok","Revisar"))'
            )
    for r in range(7, fin_arca + 1):
        arca[f"T{r}"] = f"=IF(D{r}=\"\",\"\",VLOOKUP(Q{r},'{HOJA_LIBRO_PROPIO}'!$W$6:$W${fin_libro},1,0))"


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
        _para_libro_propio(wb, operacion)
    return guardar_excel(wb, ruta)
