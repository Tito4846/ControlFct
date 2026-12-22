"""Hoja «Resumen» del AUX: ARCA en pesos y con signo, lo que falta de cada lado
(con los títulos y colores del AUX) y los totales."""

from __future__ import annotations

from pathlib import Path

import openpyxl
import pandas as pd

from backend.app.auditor import procesar_cruce
from backend.app.auditor.resumen_general import (
    AMARILLO,
    HOJA,
    NARANJA,
    titulo_arca_no_en_libro,
    titulo_libro_no_en_arca,
)

COLUMNAS_ARCA = [
    "Fecha", "Tipo", "Punto de Venta", "Número Desde", "Número Hasta", "Cód. Autorización",
    "Tipo Doc. Emisor", "Nro. Doc. Emisor", "Denominación Emisor", "Tipo Doc. Receptor",
    "Nro. Doc. Receptor", "Tipo Cambio", "Moneda", "Neto Grav. IVA 0%", "IVA 2,5%",
    "Neto Grav. IVA 2,5%", "IVA 5%", "Neto Grav. IVA 5%", "IVA 10,5%", "Neto Grav. IVA 10,5%",
    "IVA 21%", "Neto Grav. IVA 21%", "IVA 27%", "Neto Grav. IVA 27%", "Neto Gravado Total",
    "Neto No Gravado", "Op. Exentas", "Otros Tributos", "Total IVA", "Imp. Total",
]
COLUMNAS_XUBIO = [
    "Fecha", "Tipo", "Comprobante", "Proveedor", "CUIT", "Condición IVA",
    "Neto gravado 21%", "IVA 21%", "Neto gravado 10.5%", "IVA 10.5%", "Neto gravado 27%",
    "IVA 27%", "Neto gravado 2.5%", "IVA 2.5%", "Neto gravado 5%", "IVA 5%",
    "Retención IVA", "Percepción IVA", "Percepción IIBB", "Impuestos internos",
    "No gravado exento", "Total",
]


def _arca(tipo, pto, num, cuit, nombre, neto, iva, total, tc=1, moneda="$"):
    return {
        "Fecha": "2026-04-01", "Tipo": tipo, "Punto de Venta": pto, "Número Desde": num,
        "Número Hasta": num, "Cód. Autorización": 86139899295239, "Tipo Doc. Emisor": "CUIT",
        "Nro. Doc. Emisor": cuit, "Denominación Emisor": nombre, "Tipo Doc. Receptor": "CUIT",
        "Nro. Doc. Receptor": 30717538826, "Tipo Cambio": tc, "Moneda": moneda,
        "IVA 21%": iva, "Neto Grav. IVA 21%": neto, "Neto Gravado Total": neto,
        "Total IVA": iva, "Imp. Total": total,
    }


def _xubio(tipo, comp, cuit, nombre, neto, iva, total, exento=0, percepcion=0):
    fila = {c: 0 for c in COLUMNAS_XUBIO}
    fila.update({
        "Fecha": "01/04/2026", "Tipo": tipo, "Comprobante": comp, "Proveedor": nombre,
        "CUIT": cuit, "Condición IVA": "Responsable Inscripto", "Neto gravado 21%": neto,
        "IVA 21%": iva, "No gravado exento": exento, "Percepción IVA": percepcion, "Total": total,
    })
    return fila


def _preparar(tmp_path: Path) -> tuple[Path, Path]:
    arca = tmp_path / "arca.xlsx"
    xubio = tmp_path / "xubio.xlsx"
    pd.DataFrame([
        _arca("1 - Factura A", 3, 303287, 30707135596, "CITILAN", 18300, 3843, 22143),
        _arca("3 - Nota de Crédito A", 1, 669, 30715188321, "INTERRUTAS", 2340000, 491400, 2831400),
        _arca("1 - Factura A", 1, 394, 30715548646, "PARQUE CINKO", 56000, 11760, 67760, tc=1405, moneda="USD"),
        _arca("11 - Factura C", 3, 3182, 30628466846, "UNION INDUSTRIAL", None, None, 24500),
    ], columns=COLUMNAS_ARCA).to_excel(arca, index=False, startrow=1)
    pd.DataFrame([
        _xubio("Factura", "A-00003-00303287", "30-70713559-6", "CITILAN", 18300, 3843, 22143),
        _xubio("Nota Crédito", "A-00001-00000669", "30-71518832-1", "INTERRUTAS", 2340000, 491400, 2831400),
        _xubio("Factura", "A-00001-00000394", "30-71554864-6", "PARQUE CINKO", 78680000, 16522800, 95202800),
        _xubio("Extracto Bancario", "20260430", "30-50000319-3", "BANCO BBVA", 300, 63, 155173.4, exento=154810.4),
        _xubio("Factura", "A-00106-11710420", "30-70956507-5", "AYSA", 740655.86, 199977.08, 1007588.23, exento=7702.82, percepcion=59252.47),
    ], columns=COLUMNAS_XUBIO).to_excel(xubio, index=False)
    return arca, xubio


def _relleno(celda) -> str:
    return celda.fill.fgColor.rgb if celda.fill.fill_type else ""


def test_hoja_resumen_en_el_aux(tmp_path: Path):
    arca, xubio = _preparar(tmp_path)
    aux = procesar_cruce(
        "Acme", "Compras", "01/04/2026", "30/04/2026", str(tmp_path),
        ruta_arca_manual=str(arca), ruta_xubio_manual=str(xubio),
    )
    wb = openpyxl.load_workbook(aux)
    assert wb.sheetnames[0] == "Mis Comprobantes" and wb.sheetnames[-1] == HOJA
    ws = wb[HOJA]
    filas = list(ws.iter_rows(values_only=True))
    titulos = list(filas[0])
    assert titulos == COLUMNAS_ARCA
    total = titulos.index("Imp. Total")
    neto = titulos.index("Neto Gravado Total")
    assert _relleno(ws.cell(1, total + 1)) == AMARILLO.fgColor.rgb

    # ARCA con par en el Libro IVA: originales iguales, totales en pesos y con signo.
    textos = [f[0] for f in filas]
    i_arca = textos.index(titulo_arca_no_en_libro("Compras"))
    encontradas = filas[1:i_arca - 1]
    assert len(encontradas) == 3
    nc = next(f for f in encontradas if "Crédito" in f[1])
    assert nc[total] == -2831400 and nc[neto] == -2340000
    assert nc[titulos.index("Neto Grav. IVA 21%")] == 2340000
    usd = next(f for f in encontradas if f[12] == "USD")
    assert usd[total] == 67760 * 1405
    assert usd[titulos.index("Neto Grav. IVA 21%")] == 56000

    # Cada sección: título, encabezado repetido y renglones en naranja.
    assert list(filas[i_arca + 1]) == COLUMNAS_ARCA
    factura_c = filas[i_arca + 2]
    assert factura_c[titulos.index("Denominación Emisor")] == "UNION INDUSTRIAL"
    assert factura_c[total] == 24500
    assert _relleno(ws.cell(i_arca + 3, 1)) == NARANJA.fgColor.rgb
    assert _relleno(ws.cell(i_arca + 3, total + 1)) == AMARILLO.fgColor.rgb

    # Los extractos bancarios no van en el resumen.
    assert not any(f[1] and "xtracto" in str(f[1]) for f in filas)
    assert not any(f[0] and "xtracto" in str(f[0]) for f in filas)

    i_fac = textos.index(titulo_libro_no_en_arca("Compras"))
    assert len(filas) - 2 - (i_fac + 2) == 1  # solo la factura, sin el extracto
    factura = filas[i_fac + 2]
    assert factura[3] == "A0010611710420"
    assert factura[titulos.index("Denominación Emisor")] == "AYSA"
    assert factura[titulos.index("Otros Tributos")] == 59252.47
    assert factura[titulos.index("Total IVA")] == 199977.08
    assert _relleno(ws.cell(i_fac + 3, 1)) == NARANJA.fgColor.rgb

    ultima = filas[-1]
    assert ultima[0] == "TOTAL"
    letra = openpyxl.utils.get_column_letter(total + 1)
    assert ultima[total] == f"=SUM({letra}2:{letra}{len(filas) - 2})"


def test_ventas_usa_sus_titulos(tmp_path: Path):
    arca, xubio = _preparar(tmp_path)
    aux = procesar_cruce(
        "Acme", "Ventas", "01/04/2026", "30/04/2026", str(tmp_path),
        ruta_arca_manual=str(arca), ruta_xubio_manual=str(xubio),
    )
    textos = [f[0] for f in openpyxl.load_workbook(aux)[HOJA].iter_rows(values_only=True)]
    assert titulo_libro_no_en_arca("Ventas") in textos
