"""Tributos -> concepto de Xubio: el catálogo del cliente es la única fuente de lo que
se muestra y se exporta; la exportación escribe el concepto tal cual."""

import pytest

from backend.app.extraccion.conversor.datos import Item, Lectura, Tributo
from backend.app.extraccion.conversor.exportar import (
    _hoja_impuestos,
    filas_compras,
    tributos_compras,
    tributos_xubio,
)
from backend.app.extraccion.conversor.normalizar import (
    _tributo,
    base_del_renglon,
    grupo_tributo,
    normalizar_tributos,
    tributos_de_texto,
)
from backend.app.extraccion.conversor.percepciones import (
    JURISDICCIONES,
    catalogo_cliente,
    opciones_tributo,
    provincia,
    resolver_percepcion_iibb,
    resolver_tributo_xubio,
)

# Lo que trae el Excel de productos de Xubio de una empresa (mezclado con productos).
PRODUCTOS_XUBIO = ["COMBUSTIBLE", "Percepción IIBB Bs. As.", "Percepción IIBB CABA", "Ingresos Brutos Buenos Aires (Retención)",
                   "IVA (Percepción)", "Impuestos Internos", "Honorarios", "Retención Ganancias"]
CATALOGO = catalogo_cliente(PRODUCTOS_XUBIO)


def test_son_las_24_jurisdicciones():
    assert len(JURISDICCIONES) == 24
    assert all(n.startswith("Ingresos Brutos ") and n.endswith(" (Percepción)") for n in JURISDICCIONES)


@pytest.mark.parametrize("texto, esperado", [
    ("Bs As - 4% Part.", "Ingresos Brutos Buenos Aires (Percepción)"),
    ("Perc. ARBA", "Ingresos Brutos Buenos Aires (Percepción)"),
    ("IIBB Salta", "Ingresos Brutos Salta (Percepción)"),
    ("Perc. IIBB AGIP", "Ingresos Brutos CABA (Percepción)"),
    ("Percep. IIBB Capital-Reg.(AGIP) 155/2010", "Ingresos Brutos CABA (Percepción)"),
    ("Perc IIBB Ciudad Autónoma de Buenos Aires", "Ingresos Brutos CABA (Percepción)"),
    ("Percepcion Ing. Brutos Córdoba", "Ingresos Brutos Córdoba (Percepción)"),
    ("Perc. IIBB Tucuman 1,5%", "Ingresos Brutos Tucumán (Percepción)"),
    ("Perc. IIBB Santiago del Estero", "Ingresos Brutos Santiago del Estero (Percepción)"),
])
def test_provincia_del_texto(texto, esperado):
    assert provincia(texto) == esperado
    assert resolver_percepcion_iibb(texto) == esperado


def test_catalogo_del_cliente_sin_retenciones_ni_productos():
    assert CATALOGO == ["Percepción IIBB Bs. As.", "Percepción IIBB CABA", "IVA (Percepción)", "Impuestos Internos"]


def test_opciones_literales_del_cliente_y_estandar_solo_lo_que_falta():
    op = opciones_tributo(CATALOGO)
    assert op[:4] == CATALOGO
    # Bs. As. y CABA personalizados: sin su estándar. El resto de las provincias, sí.
    assert "Ingresos Brutos Buenos Aires (Percepción)" not in op and "Ingresos Brutos CABA (Percepción)" not in op
    assert "Ingresos Brutos Salta (Percepción)" in op and "Ganancias (Percepción)" in op
    assert op.count("IVA (Percepción)") == 1 and op.count("Impuestos Internos") == 1
    assert len(op) == 4 + 22 + 1  # 22 provincias + Ganancias
    assert not [o for o in op if "Retención" in o]
    # Sin catálogo: las 24 + IVA, Ganancias e Impuestos Internos.
    assert len(opciones_tributo([])) == 27


@pytest.mark.parametrize("texto, con_catalogo, sin_catalogo", [
    ("Bs As - 4% Part.", "Percepción IIBB Bs. As.", "Ingresos Brutos Buenos Aires (Percepción)"),
    ("Percep. IIBB Capital-Reg.(AGIP) 155/2010", "Percepción IIBB CABA", "Ingresos Brutos CABA (Percepción)"),
    ("PERCEPCION DE IVA (RG 3337)", "IVA (Percepción)", "IVA (Percepción)"),
    ("Imp. Comb. Líq.", "Impuestos Internos", "Impuestos Internos"),
    ("Perc IIBB Salta", "Ingresos Brutos Salta (Percepción)", "Ingresos Brutos Salta (Percepción)"),
    ("Percepción Ganancias", "Ganancias (Percepción)", "Ganancias (Percepción)"),
    # Un estándar ya elegido pasa al nombre del cliente si lo personalizó.
    ("Ingresos Brutos Buenos Aires (Percepción)", "Percepción IIBB Bs. As.", "Ingresos Brutos Buenos Aires (Percepción)"),
    ("Tasa municipal", "", ""),
])
def test_resolver_tributo_xubio(texto, con_catalogo, sin_catalogo):
    assert resolver_tributo_xubio(texto, CATALOGO) == con_catalogo
    assert resolver_tributo_xubio(texto) == sin_catalogo


def _factura(**kw):
    base = dict(tipo="comprobante", archivo="f.pdf",
                encabezado={"emisor": "YPF", "tipo": "001 - Factura A", "numero": "00001-00000001", "fecha": "07/08/2026"},
                items=[Item(descripcion="Nafta", cantidad=1, precio=1000.0, importe=1000.0, alicuota=21.0)],
                totales={"neto_gravado": 1000.0, "iva": 210.0})
    base.update(kw)
    return Lectura(**base)


def test_al_leer_queda_el_concepto_y_el_original_para_auditoria():
    l = _factura(tributos=[Tributo(descripcion="Bs As - 4% Part.", importe=2045.22), Tributo(descripcion="IIBB CABA 3%", importe=10.0),
                           Tributo(descripcion="PERCEPCION DE IVA (RG 3337)", importe=5.0), Tributo(descripcion="Tasa municipal Córdoba", importe=1.0)])
    normalizar_tributos(l)
    t = l.tributos
    assert (t[0].descripcion, t[0].importe, t[0].descripcion_original) == ("Ingresos Brutos Buenos Aires (Percepción)", 2045.22, "Bs As - 4% Part.")
    assert (t[1].descripcion, t[1].descripcion_original) == ("Ingresos Brutos CABA (Percepción)", "IIBB CABA 3%")
    assert t[2].descripcion == "IVA (Percepción)"
    # Lo que no se reconoce queda como vino (la pantalla lo marca en rojo).
    assert (t[3].descripcion, t[3].descripcion_original) == ("Tasa municipal Córdoba", "")
    # Los totales siguen igual: Bs. As. a su total, el resto a otros tributos.
    assert [grupo_tributo(x) for x in t] == ["percepcion_iibb", "otros_tributos", "otros_tributos", "otros_tributos"]
    # Con el catálogo del cliente, el nombre literal de su Xubio.
    l = _factura(tributos=[Tributo(descripcion="Bs As - 4% Part.", importe=2045.22)])
    normalizar_tributos(l, CATALOGO)
    assert l.tributos[0].descripcion == "Percepción IIBB Bs. As."


def test_exportacion_1_a_1_una_fila_por_tributo():
    l = _factura(tributos=[Tributo(descripcion="Percepción IIBB Bs. As.", importe=30.0),
                           Tributo(descripcion="Percepción IIBB Bs. As.", importe=12.5),
                           Tributo(descripcion="Ingresos Brutos Salta (Percepción)", importe=4.0)])
    filas = filas_compras(l, conceptos=CATALOGO)
    assert [(f[0], f[10], f[13], f[14], f[15], f[16], f[17]) for f in filas[2:]] == [
        (1, "Percepción IIBB Bs. As.", 1, None, 30.0, None, None),
        (1, "Percepción IIBB Bs. As.", 1, None, 12.5, None, None),
        (1, "Ingresos Brutos Salta (Percepción)", 1, None, 4.0, None, None),
    ]
    # El concepto va tal cual, aunque no sea válido (lo frena la revisión, no se transforma).
    l.tributos[0].descripcion = "Texto libre"
    assert filas_compras(l, conceptos=CATALOGO)[2][10] == "Texto libre"


def test_sin_renglones_los_totales_salen_con_el_catalogo():
    l = _factura(totales={"neto_gravado": 1000.0, "iva": 210.0, "percepcion_iibb": 30.0, "impuestos_internos": 5.0})
    assert tributos_xubio(l, CATALOGO) == [("Impuestos Internos", 5.0), ("Percepción IIBB Bs. As.", 30.0)]
    l = _factura(totales={"neto_gravado": 1000.0, "iva": 210.0, "percepcion_iibb": 30.0}, texto="Neto 1000\nPerc. IIBB Mendoza 30,00\n")
    assert tributos_xubio(l) == [("Ingresos Brutos Mendoza (Percepción)", 30.0)]


def test_combustibles_internos_iguales_al_no_gravado_van_una_vez():
    l = _factura(totales={"neto_gravado": 1000.0, "iva": 210.0, "no_gravado": 150.5},
                 tributos=[Tributo(descripcion="Imp. Diox. Carb.", importe=20.5), Tributo(descripcion="Imp. Comb. Líq.", importe=130.0),
                           Tributo(descripcion="Perc. IIBB Bs As", importe=10.0)])
    normalizar_tributos(l)
    assert [x.descripcion for x in l.tributos] == ["Impuestos Internos", "Impuestos Internos", "Ingresos Brutos Buenos Aires (Percepción)"]
    assert tributos_compras(l) == [("Ingresos Brutos Buenos Aires (Percepción)", 10.0)]
    filas = filas_compras(l)
    assert filas[1][17] == 150.5  # EXENOGRAV, una sola vez
    assert "Impuestos Internos" not in [f[10] for f in filas]


def test_internos_distintos_del_no_gravado_siguen_en_su_fila():
    l = _factura(totales={"neto_gravado": 1000.0, "iva": 210.0, "no_gravado": 40.0},
                 tributos=[Tributo(descripcion="Impuestos Internos", importe=90.0)])
    filas = filas_compras(l)
    assert filas[1][17] == 40.0 and ("Impuestos Internos" in [f[10] for f in filas])


def test_ventas_usa_el_concepto_elegido():
    l = _factura(tributos=[Tributo(descripcion="Percepción IIBB CABA", importe=20.0)])
    assert _hoja_impuestos(l)[1] == ["Percepción IIBB CABA", None, None, 20.0]


def test_endpoint_tributos(cliente_demo, monkeypatch):
    from backend.app.services import productos_xubio

    monkeypatch.setattr(productos_xubio, "guardados", lambda c, clientes: {"Compras": [{"nombre": n} for n in PRODUCTOS_XUBIO]})
    r = cliente_demo.post("/api/a-excel/xubio/tributos", json={"empresa": "Acme", "descripciones": ["Bs As - 4% Part.", "Tasa"]})
    assert r.status_code == 200
    assert r.json()["conceptos"] == ["Percepción IIBB Bs. As.", ""]
    assert r.json()["opciones"][:4] == CATALOGO
    # Sin empresa: los estándar.
    r = cliente_demo.post("/api/a-excel/xubio/tributos", json={"descripciones": ["Bs As - 4% Part."]})
    assert r.json()["conceptos"] == ["Ingresos Brutos Buenos Aires (Percepción)"]


@pytest.mark.parametrize("linea, base", [
    ("Percepcion IIBB Bs As  68.174,00  3,00  2.045,22", 68174.0),  # base, alícuota e importe
    ("Per./Ret. de Ingresos Brutos  Bs As  3,00  2.045,22", 68174.0),  # factura de ARCA: solo la alícuota
    ("Percepción IIBB 3% 2.045,22", 68174.0),
    ("07 - PERCEPCION IIBB BS AS 83974.76 6717.98", 83974.76),
    ("Percep. IIBB: 2.045,22", None),  # sin base ni alícuota: no se inventa
])
def test_base_imponible_de_la_percepcion(linea, base):
    importe = float(linea.split()[-1].replace(".", "").replace(",", ".")) if "," in linea.split()[-1] else float(linea.split()[-1])
    assert base_del_renglon(linea, importe) == base


def test_la_base_llega_al_renglon_y_la_descripcion_queda_limpia():
    filas = tributos_de_texto(["Percepcion IIBB Bs As 3,00 2.045,22", "Percepción IVA RG 3337 300,00"])
    assert [(t.descripcion, t.base) for t in filas] == [("Percepcion IIBB Bs As", 68174.0), ("Percepción IVA RG 3337", None)]


def test_base_de_gemini_cero_o_con_la_alicuota_en_su_lugar():
    assert _tributo({"descripcion": "Perc IIBB", "base_imponible": 0, "alicuota": 3, "importe": 2045.22}).base == 68174.0
    lectura = Lectura(archivo="f.jpg", tributos=[Tributo(descripcion="Perc IIBB", base=3.0, importe=2045.22), Tributo(descripcion="Tasa", base=0, importe=10.0)])
    normalizar_tributos(lectura)
    assert [t.base for t in lectura.tributos] == [68174.0, None]
