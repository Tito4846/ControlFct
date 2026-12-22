"""El .xls de compras es el modelo de Xubio rellenado, no uno armado de cero."""

from datetime import datetime

import xlrd

from backend.app.extraccion.conversor.datos import Item, Lectura
from backend.app.extraccion.conversor.exportar import (
    COLUMNAS_COMPRAS,
    excel_importacion,
)
from backend.app.extraccion.conversor.plantilla_xls import (
    PLANTILLA_COMPRAS,
    _leer_ole,
    rellenar,
)


def test_rellena_la_plantilla_y_conserva_el_resto():
    f = datetime(2026, 8, 7)
    filas = [COLUMNAS_COMPRAS, [1, "Proveedor Ñandú", 1, "A-00001-00000001", f, f, "pesos argentinos", "", f, "Descripción €"]]
    filas += [[1] + [None] * 9 + [f"Producto {n} " + "x" * 300, None, None, 1, n, n, 21, None] for n in range(80)]
    salida = rellenar(PLANTILLA_COMPRAS, filas, {4, 5, 8})

    hoja = xlrd.open_workbook(file_contents=salida, formatting_info=True).sheet_by_index(0)
    assert hoja.name == "Hoja1" and hoja.nrows == len(filas)
    assert hoja.row_values(0) == COLUMNAS_COMPRAS
    assert hoja.cell_value(1, 1) == "Proveedor Ñandú" and hoja.cell_value(1, 9) == "Descripción €"
    assert hoja.cell_value(1, 4) == 46241.0  # 07/08/2026
    assert hoja.cell_value(81, 10).startswith("Producto 79")  # textos repartidos en CONTINUE
    # Las fechas con el formato de fecha del modelo; lo demás, con el general.
    original = xlrd.open_workbook(str(PLANTILLA_COMPRAS), formatting_info=True).sheet_by_index(0)
    assert hoja.cell_xf_index(1, 4) == original.cell_xf_index(1, 4)
    assert hoja.cell_xf_index(1, 1) == original.cell_xf_index(1, 1)
    # Los ejemplos del modelo no quedan.
    assert "Proveedor 1" not in hoja.col_values(1)

    cab_a, dir_a, streams_a = _leer_ole(PLANTILLA_COMPRAS.read_bytes())
    cab_b, dir_b, streams_b = _leer_ole(salida)
    assert cab_a[:44] == cab_b[:44]
    assert [e[:116] for e in dir_a] == [e[:116] for e in dir_b]
    distintos = [n for n in streams_a if streams_a[n] != streams_b[n]]
    assert len(distintos) == 1  # solo el libro; las propiedades del documento, iguales


def test_compras_sale_de_la_plantilla():
    lectura = Lectura(tipo="comprobante", archivo="f.pdf", encabezado={"emisor": "YPF S.A.", "tipo": "001 - Factura A", "fecha": "07/08/2026"},
                      items=[Item(descripcion="Nafta", cantidad=1, precio=100.0, importe=100.0, alicuota=21.0, producto="COMBUSTIBLE")])
    salida = excel_importacion(lectura, "Compras")
    _, _, streams = _leer_ole(salida)
    _, _, originales = _leer_ole(PLANTILLA_COMPRAS.read_bytes())
    assert streams[2] == originales[2]  # \x05SummaryInformation del archivo de Xubio
    hoja = xlrd.open_workbook(file_contents=salida).sheet_by_index(0)
    assert hoja.cell_value(1, 1) == "YPF S.A." and hoja.cell_value(2, 10) == "COMBUSTIBLE"


def test_varios_comprobantes_van_como_facturas_separadas():
    """Una foto con varios tiques: un solo .xls, pero cada tique con su NUMERODECONTROL
    (Xubio arma una factura por número, no una sola con todo)."""
    from backend.app.extraccion.conversor.exportar import excel_importacion_varios

    def tique(numero: str, importe: float) -> Lectura:
        return Lectura(tipo="comprobante", archivo=f"tiques · {numero}.jpg",
                       encabezado={"emisor": "LUEY GAS S.A.", "tipo": "081 - Tique Factura A", "numero": f"00005-{numero}", "fecha": "25/11/2026"},
                       items=[Item(descripcion="INFINIA DIESEL", cantidad=1, precio=importe, importe=importe, alicuota=21.0, producto="COMBUSTIBLE")])

    salida = excel_importacion_varios([(tique("00441734", 100.0), None, ""), (tique("00441735", 200.0), None, ""), (tique("00441736", 300.0), None, "")], "Compras")
    hoja = xlrd.open_workbook(file_contents=salida).sheet_by_index(0)
    control = [v for v in hoja.col_values(0)[1:] if v != ""]
    assert sorted(set(control)) == [1, 2, 3]
    # Cada número con su cabecera (proveedor y número) y su propio importe.
    cabeceras = [r for r in range(1, hoja.nrows) if hoja.cell_value(r, 1)]
    assert [hoja.cell_value(r, 0) for r in cabeceras] == [1, 2, 3]
    assert [hoja.cell_value(r, 3)[-8:] for r in cabeceras] == ["00441734", "00441735", "00441736"]
    importes = {hoja.cell_value(r, 0): hoja.cell_value(r, 15) for r in range(1, hoja.nrows) if hoja.cell_value(r, 15) != ""}
    assert importes == {1: 100.0, 2: 200.0, 3: 300.0}
