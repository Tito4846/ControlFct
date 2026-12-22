"""Libro IVA propio con títulos, columnas y formatos de distintos sistemas.

Datos inventados, con las variantes de archivos reales (Crystal Reports, editados en Excel…).
"""

from __future__ import annotations

from datetime import datetime

import pandas as pd
import pytest

from backend.app.auditor import libro_iva_flexible as L


def _crudo(filas: list[list]) -> pd.DataFrame:
    return pd.DataFrame(filas, dtype=object)


def test_libro_de_ventas_con_titulos_de_otro_sistema():
    # Como el Libro IVA ventas real: «Nro. De comprobante», una columna sin título con 0/1,
    # «Perc» y «perc» repetidas, el 10,5 en su columna y las NC ya en negativo.
    crudo = _crudo([
        ["Fecha", "Tipo", "Nro. De comprobante", "Razon Social", None, "Cat", "CUIT", "Importe neto", "exento",
         "Iva 21", "Iva 27", "Iva 10,5", "Perc", "perc", "Perc IIBB", "Otras perc", "Total"],
        [datetime(2026, 11, 2), "FC", "A0017-00054791", "CLIENTE UNO SA", 1.0, "RI", "30-71927669-1",
         1000, 0, 210, 0, 0, 5, 7, 30, 0, 1252],
        [datetime(2026, 11, 3), "FC", "A0017-00054792", "CLIENTE DOS", 0.0, "RI", "30-71927857-0",
         2000, 0, 0, 0, 210, 0, 0, 0, 0, 2210],
        [datetime(2026, 11, 30), "NC", "A0017-00006535", "CLIENTE UNO SA", 1.0, "RI", "30-71927669-1",
         -276840, 0, -58136.4, 0, 0, 0, 0, 0, 0, -334976.4],
        [datetime(2026, 11, 30), "FC", "B0017-00000001", "CONSUMIDOR", 13.0, "CF", "38-422680-0",
         100, 0, 21, 0, 0, 0, 0, 0, 0, 121],
    ])
    leido = L.leer(crudo)
    t = leido.tabla
    assert len(t) == 4 and leido.descartadas == 0
    assert leido.columnas["percepciones"] == ["Perc_1", "perc_2", "Otras perc"]
    uno = t.iloc[0]
    assert (uno["Otras Perc"], uno["Perc. IIBB"], uno["Total"]) == (12.0, 30.0, 1252.0)
    assert t.iloc[1]["IVA 10.5%"] == 210 and t.iloc[1]["IVA 27%"] == 0
    nc = t.iloc[2]
    assert (nc["Tipo SF"], nc["ImpNeto"], nc["IVA 21%"], nc["Total"]) == ("NC", -276840.0, -58136.4, -334976.4)
    # El DNI del consumidor final con formato de CUIT no se descarta.
    assert t.iloc[3]["CUIT"] == "38-422680-0" and t.iloc[3]["Cat"] == "CF"


def test_la_fila_de_titulos_puede_estar_mas_abajo():
    crudo = _crudo([
        ["LIBRO IVA COMPRAS", None, None, None, None],
        ["Período 11/2026", None, None, None, None],
        [None, None, None, None, None],
        ["Fecha", "Comprobante", "Proveedor", "CUIT", "Total"],
        ["03/11/2026", "FC A 0003-00000010", "PROVEEDOR UNO SA", 30111111118, "1.210,00"],
        ["TOTAL", None, None, None, "1.210,00"],
    ])
    leido = L.leer(crudo)
    assert leido.fila_titulos == 3
    assert len(leido.tabla) == 1 and leido.descartadas == 1
    fila = leido.tabla.iloc[0]
    assert (fila["Comprobante SF"], fila["Tipo SF"], fila["CUIT"], fila["Total"]) == ("A0003-00000010", "FC", "30-11111111-8", 1210.0)
    # Sin columna de neto: es el total menos el resto.
    assert fila["ImpNeto"] == 1210.0


def test_titulos_de_10_5_y_27_cambiados_se_corrigen_por_el_cociente():
    crudo = _crudo([
        ["Fecha", "Tipo", "Nro comprobante", "CUIT", "Importe Neto", "Iva 21", "Iva 10,5", "Iva 27", "Total"],
        ["08/10/2026", "ND", "A0015-00000099", "30-33333333-0", 1000, 0, 0, 105, 1105],
        ["09/10/2026", "FC", "A0015-00000100", "30-33333333-0", 1000, 0, 270, 0, 1270],
    ])
    t = L.leer(crudo).tabla
    assert (t.iloc[0]["IVA 10.5%"], t.iloc[0]["IVA 27%"]) == (105, 0)
    assert (t.iloc[1]["IVA 27%"], t.iloc[1]["IVA 10.5%"]) == (270, 0)


def test_columnas_sin_titulo_conocido_se_deducen_por_el_contenido():
    crudo = _crudo([
        ["Día", "Ref", "Doc", "Gravado", "Impuesto", "Importe"],
        ["2026-11-03", "A 0003-00000010", "30-11111111-8", 1000, 210, 1210],
        ["2026-11-04", "A 0003-00000011", "30-22222222-9", 500, 105, 605],
        ["2026-11-05", "B 0003-00000012", "20-12345678-6", 100, 21, 121],
    ])
    leido = L.leer(crudo)
    assert leido.columnas["fecha"] == ["Día"] and leido.columnas["comprobante"] == ["Ref"]
    assert leido.columnas["total"] == ["Importe"] and leido.columnas["iva_21"] == ["Impuesto"]
    assert leido.tabla["Comprobante SF"].tolist() == ["A0003-00000010", "A0003-00000011", "B0003-00000012"]
    assert leido.tabla["Total"].tolist() == [1210, 605, 121]


@pytest.mark.parametrize("total", [1210, -1210])
def test_nota_de_credito_queda_en_negativo_sin_invertir_dos_veces(total):
    crudo = _crudo([
        ["Fecha", "Tipo", "Nro comprobante", "CUIT", "Importe Neto", "Iva 21", "Total"],
        ["10/11/2026", "Nota de Crédito A", "0003-00000020", "30-11111111-8", total / 1.21, total - total / 1.21, total],
    ])
    fila = L.leer(crudo).tabla.iloc[0]
    assert fila["Tipo SF"] == "NC" and fila["Total"] == -1210 and fila["ImpNeto"] < 0
    assert fila["Comprobante SF"] == "A0003-00000020"


@pytest.mark.parametrize("texto, esperado", [
    ("FC", ("FC", "")), ("NC", ("NC", "")), ("ND", ("ND", "")), ("FA", ("FC", "A")),
    ("Nota de Crédito B", ("NC", "B")), ("3 - Nota de Crédito A", ("NC", "A")), ("6", ("FC", "B")),
    ("Factura C", ("FC", "C")), ("N/C", ("NC", "")),
    ("Factura de Crédito electrónica MiPyMEs (FCE) A", ("FC", "A")), ("Nota de Crédito electrónica MiPyMEs (FCE) A", ("NC", "A")),
])
def test_tipo_y_letra(texto, esperado):
    assert L.tipo_y_letra(texto) == esperado


@pytest.mark.parametrize("texto, esperado", [
    ("1.234,56", 1234.56), ("1,234.56", 1234.56), ("(12,50)", -12.5), ("$ -5", -5.0), ("26980320", 26980320.0),
    ("-", 0.0), ("hola", None), (1252, 1252.0),
])
def test_numeros_en_cualquier_formato(texto, esperado):
    assert L._numero(texto) == esperado


def test_sin_comprobantes_validos_es_ilegible():
    crudo = _crudo([["Fecha", "Nro comprobante", "Total"], ["sin fecha", "x", "abc"]])
    with pytest.raises(L.LibroIlegible):
        L.leer(crudo)


def test_lo_guardado_se_vuelve_a_leer_igual():
    crudo = _crudo([
        ["Fecha", "Tipo", "Nro. De comprobante", "CUIT", "Importe neto", "Iva 10,5", "Total"],
        [datetime(2026, 11, 2), "NC", "A0017-00000001", "30-71927669-1", 1000, 105, 1105],
    ])
    primero = L.leer(crudo)
    guardado = primero.para_guardar()
    de_nuevo = L.leer(_crudo([guardado.columns.tolist(), *guardado.values.tolist()]))
    assert L.es_libro_propio(_crudo([guardado.columns.tolist()]))
    pd.testing.assert_frame_equal(primero.tabla, de_nuevo.tabla, check_dtype=False)
