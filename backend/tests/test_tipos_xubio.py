"""Tipo de comprobante de Xubio: las 9 opciones literales, el mapeo al leer y lo que
cambia en el .xls según el tipo."""

import pytest

from backend.app.extraccion.conversor.datos import AlicuotaIva, Item, Lectura, Tributo
from backend.app.extraccion.conversor.exportar import (
    _numero_xubio,
    en_positivo,
    filas_compras,
    filas_importacion,
)
from backend.app.extraccion.conversor.revision_xubio import revisar
from backend.app.extraccion.conversor.tipos_xubio import (
    TIPOS_XUBIO,
    tipo_xubio,
    tipo_xubio_de,
)


def test_las_9_opciones():
    assert TIPOS_XUBIO == ("Factura", "Nota de Débito", "Nota de Crédito", "Otros Comprobantes", "Recibo", "Tique",
                           "Extracto Bancario", "Despacho de Importación", "Liquidación")


@pytest.mark.parametrize("codigos, tipo", [
    ((1, 6, 11, 51, 201, 206, 211, 81, 82, 111), "Factura"),
    ((83,), "Tique"),
    ((2, 7, 12, 52, 115, 116), "Nota de Débito"),
    ((3, 8, 13, 53, 112, 113, 114), "Nota de Crédito"),
    ((4, 9, 15), "Recibo"),
    ((60, 61, 63, 64), "Liquidación"),
    ((39, 40, 99), "Otros Comprobantes"),
])
def test_mapeo_por_codigo(codigos, tipo):
    for c in codigos:
        assert tipo_xubio_de(f"{c:03d} - Algo") == tipo


def test_sin_codigo_por_el_texto_y_si_no_factura():
    assert tipo_xubio_de("", "DESPACHO DE IMPORTACION N° 26001IC04012345A") == "Despacho de Importación"
    assert tipo_xubio_de("", "Extracto bancario - octubre") == "Extracto Bancario"
    assert tipo_xubio_de("", "") == tipo_xubio_de("", "Ticket sin datos") == "Factura" or tipo_xubio_de("", "Ticket sin datos") == "Factura"
    assert tipo_xubio_de("") == "Factura"


def _lectura(tipo="001 - Factura A", tipo_x=None, **kw):
    e = {"emisor": "Prov", "emisor_cuit": "30710809883", "tipo": tipo, "numero": "00002-00000010", "fecha": "07/08/2026"}
    if tipo_x:
        e["tipo_xubio"] = tipo_x
    base = dict(tipo="comprobante", archivo="f.pdf", encabezado=e,
                items=[Item(descripcion="X", cantidad=1, precio=100.0, importe=100.0, alicuota=21.0)],
                totales={"neto_gravado": 100.0, "iva": 21.0, "total": 121.0})
    base.update(kw)
    return Lectura(**base)


def test_tipo_va_literal_en_la_columna_tipo():
    assert filas_compras(_lectura())[0][2] == "Factura"
    assert filas_compras(_lectura(tipo_x="Nota de Débito"))[0][2] == "Nota de Débito"
    assert filas_compras(_lectura("082 - Tique Factura B"))[0][2] == "Factura"  # antes, el 5 de compras
    assert filas_importacion(_lectura(tipo_x="Tique"), "Ventas")[0][2] == "Tique"
    # Lo elegido manda sobre el código leído.
    assert tipo_xubio(_lectura("003 - Nota de Crédito A", tipo_x="Factura")) == "Factura"
    # Algo que no es una de las 9: lo leído.
    assert tipo_xubio(_lectura("003 - Nota de Crédito A", tipo_x="NC")) == "Nota de Crédito"


def test_nota_de_credito_todo_en_positivo():
    l = _lectura(tipo_x="Nota de Crédito", items=[Item(descripcion="X", cantidad=-1, precio=-100.0, importe=-100.0, alicuota=21.0)],
                 totales={"neto_gravado": -100.0, "iva": -21.0, "exento": -5.0, "total": -131.0},
                 iva_alicuotas=[AlicuotaIva(alicuota=21.0, base=-100.0, importe=-21.0)],
                 tributos=[Tributo(descripcion="Ingresos Brutos Buenos Aires (Percepción)", importe=-5.0)])
    p = en_positivo(l)
    assert p.items[0].importe == 100.0 and p.totales["iva"] == 21.0 and p.tributos[0].importe == 5.0
    filas = filas_compras(p)
    assert filas[0][2] == "Nota de Crédito"
    assert all(v is None or not isinstance(v, (int, float)) or v >= 0 for f in filas for v in f)
    # Una factura con un renglón de bonificación en negativo no se toca.
    f = _lectura(items=[Item(descripcion="Bonif.", cantidad=1, precio=-10.0, importe=-10.0, alicuota=21.0)])
    assert en_positivo(f).items[0].importe == -10.0


@pytest.mark.parametrize("tipo_x", ["Tique", "Extracto Bancario", "Recibo"])
def test_sin_iva_discriminado_columna_iva_vacia(tipo_x):
    l = _lectura("", tipo_x=tipo_x, items=[Item(descripcion="X", cantidad=1, precio=121.0, importe=121.0)],
                 totales={"total": 121.0})
    assert filas_compras(l)[1][16] is None
    # Si discrimina IVA, va en pesos.
    assert filas_compras(_lectura("", tipo_x=tipo_x))[1][16] == 21.0


def test_despacho_con_numero_aduanero():
    l = _lectura("", tipo_x="Despacho de Importación")
    l.encabezado["numero"] = "26001IC04012345A"
    assert _numero_xubio(l) == "26001IC04012345A"
    titulos = [v.titulo for v in revisar(l, "Compras", None, {})["verificaciones"]]
    assert "Número inválido" not in titulos and "Sin letra" not in titulos


def test_tipo_no_valido_se_marca():
    titulos = [v.titulo for v in revisar(_lectura(tipo_x="NC"), "Compras", None, {})["verificaciones"]]
    assert "Tipo no válido para Xubio" in titulos
