"""PDFs digitales con diseños fuera de la plantilla de ARCA: texto por coordenadas,
solo el ORIGINAL, emisor/receptor, tipo, importes (tablas horizontales, varias
alícuotas, percepciones), detalle y NC en positivo para Xubio. Los textos imitan
facturas reales (nombres inventados)."""

from __future__ import annotations

import pytest

from backend.app.extraccion.conversor.datos import Lectura
from backend.app.extraccion.conversor.exportar import en_positivo
from backend.app.extraccion.conversor.normalizar import (
    _desde_texto,
    desdoblar_neto,
    totales_efectivos,
)
from backend.app.extraccion.modelo import importe
from backend.app.extraccion.texto_factura import _tipo
from backend.app.extraccion.texto_pdf import (
    datos_del_codigo_de_barras,
    paginas_del_original,
    renglones,
)

ESTUDIO = "30710809883"


def _cuit(base10: str) -> str:
    """Un CUIT válido a partir de sus 10 primeros dígitos."""
    pesos = [5, 4, 3, 2, 7, 6, 5, 4, 3, 2]
    r = 11 - sum(int(d) * p for d, p in zip(base10, pesos)) % 11
    return base10 + str({11: 0, 10: 9}.get(r, r))


PROVEEDOR = _cuit("3071202511")
OTRO = _cuit("3052242816")


def _leer(texto: str) -> Lectura:
    return _desde_texto(Lectura(archivo="f.pdf", metodo="pdf"), [texto], pdf_digital=True)


def _cierra(l: Lectura) -> bool:
    t = totales_efectivos(l)
    return abs(sum(v or 0 for k, v in t.items() if k != "total") - t["total"]) <= 0.02


# --- 1. Texto por coordenadas y solo el ORIGINAL ------------------------------------


def test_renglones_ordenan_por_posicion_y_sacan_las_copias_superpuestas():
    tramos = [
        ("$ 60.721,15", 300, 500, 360, 510),  # dibujado antes que su rótulo
        ("IVA INSCRIPTO 10.50 %", 100, 500, 220, 510),
        ("IVA INSCRIPTO 10.50 %", 100.4, 500.3, 220.4, 510.3),  # negrita simulada
        ("TOTAL", 100, 480, 130, 490),
        ("$ 917.679,82", 300, 480, 360, 490),
    ]
    assert renglones(tramos) == "IVA INSCRIPTO 10.50 %   $ 60.721,15\nTOTAL   $ 917.679,82"


def test_solo_el_original_sin_copias_anexos_ni_talones():
    original = "ORIGINAL\nA FACTURA\nTOTAL $ 100,00\nGALENO S.A.\nRECIBIDO DE:\nTOTAL ADEUDADO $ 999,00"
    paginas, avisos = paginas_del_original([
        original,
        "Detalle de percepciones\nPercep. IIBB Buenos Aires 4.00 % $ 1,00",
        "DUPLICADO\nA FACTURA\nTOTAL $ 100,00",
        "TRIPLICADO\nA FACTURA",
        "Orden de trabajo nro: 103\nEmpresa: X",
    ])
    assert paginas[0].endswith("GALENO S.A.")  # sin el talón de pago
    assert len(paginas) == 2 and "Percep. IIBB" in paginas[1]
    assert any("2 páginas son copias" in a for a in avisos) and any("anexo" in a for a in avisos)


def test_codigo_de_barras_de_arca_trae_el_cuit_del_emisor():
    datos = datos_del_codigo_de_barras(f"{OTRO}01106486439500837706202611114")
    assert datos == {"cuit": OTRO, "tipo": "1", "punto_venta": "1064", "cae": "86439500837706"}


# --- 2 y 3. Números y tipo de comprobante -------------------------------------------


@pytest.mark.parametrize("texto, valor", [
    ("1.502.262,44", 1502262.44), ("45000,00", 45000.0), ("47107.44", 47107.44),
    ("$ 57000.00", 57000.0), ("9892.56", 9892.56), ("$ 66.794,58", 66794.58),
])
def test_montos_argentinos_y_anglosajones(texto, valor):
    assert importe(texto) == valor


@pytest.mark.parametrize("texto, codigo", [
    ("COD. 01", 1), ("COD 03", 3), ("Código Nº 01", 1), ("Codigo\nN? 01   Vencimiento", 1),
    ("COD. 011", 11), ("COD. 006", 6), ("COD. 013", 13), ("A   Nota de Credito", 3), ("C FACTURA", 11),
])
def test_tipo_con_variantes(texto, codigo):
    assert _tipo(texto) == codigo


# --- 4 y 5. Emisor/receptor e importes ------------------------------------------------

SN = f"""A   Numero: 00003-00002597
Fecha : 02-11-2026
Codigo
N? 01   Vencimiento : 10-11-2026
Total : $ 57000.00
ACME COMUNICACIONES SRL
Suipacha 128 Piso 1 Dpto B
0800-3456666
administracion@acme.com.ar
CUIT: {PROVEEDOR[:2]}-{PROVEEDOR[2:10]}-{PROVEEDOR[10]}   CUIT {PROVEEDOR[:2]}-{PROVEEDOR[2:10]}-{PROVEEDOR[10]}
IVA Responsable Incripto   Ing. Brutos: 902-582663-6
Titular: ESTUDIO Y ASOCIADOS S.A.
Domicilio: MOCTEZUMA 1347 Piso PB Dpto 1
DNI/CUIT: {ESTUDIO}
N Codigo Detalle Cantidad Precio Unitario Total
1 FMTV50 Servicio Combo Fibra + TV 50MB 1 47107.44 47107.44
Sub-Total: IVA 21%: IVA 10,5%: Total:
47107.44 9892.56 0.00 $ 57000.00
Sr. Cliente, el saldo de su cuenta es: $ 56990.00 .
CAE: 86440590821059"""


def test_tabla_horizontal_titular_y_mail_que_no_es_el_emisor():
    l = _leer(SN)
    e = l.encabezado
    assert (e["emisor"], e["emisor_cuit"]) == ("ACME COMUNICACIONES SRL", PROVEEDOR)
    assert (e["receptor"], e["receptor_cuit"]) == ("ESTUDIO Y ASOCIADOS S.A.", ESTUDIO)
    assert e["tipo"] == "1 - Factura A" and e["cae"] == "86440590821059"
    assert l.totales["neto_gravado"] == 47107.44 and l.totales["total"] == 57000.0
    assert [(a.alicuota, a.base, a.importe) for a in l.iva_alicuotas] == [(21.0, 47107.44, 9892.56)]
    it = l.items[0]
    assert (it.codigo, it.descripcion, it.cantidad, it.precio, it.alicuota, it.importe) == (
        "FMTV50", "Servicio Combo Fibra + TV 50MB", 1.0, 47107.44, 21.0, 47107.44)
    assert _cierra(l)


GALENO = f"""A 1064-01277197 FACTURA   Nº
Código Nº 01   Fecha   01/11/2026   ORIGINAL
{OTRO}01106486439500837706202611114
ESTUDIO Y ASOC SA   2319510
MOCTEZUMA 1347   Plan: 220
(1407) CAPITAL FEDERAL CAPITAL FEDERAL
I.V.A. :   INSCRIPTO   C.U.I.T.:   30-71080988-3
SALDO ANTERIOR (OCTUBRE 2026) $ 684.676,05
Fecha Concepto Importe
01/11/2026 001 Plan Medico $ 578.296,63
01/11/2026 050 Intereses por Mora $ 163.865,33
MATRIMONIO H/64 AÑOS
Importe Exento   $ 0,00
Importe Gravado por IVA   $ 742.161,96
Importe No Gravado por IVA   $ 0,00
IVA INSCRIPTO 10.50 %   $ 60.721,15
Codigo de Adhesion a Debito Automatico 02319510-9   IVA INSCRIPTO   21.00 %   $ 34.411,72
Clave de Pago Electronico 0002319510   IVA NO INSCRIPTO   0.00 %   $ 0,00
CONSULTE E INFÓRMESE RESPECTO A LA LEY   PERCEPCION DE IVA (RG 3337)   $ 13.590,41
Consulta del Saldo TE.5382-5055   Percep. Ing.Brutos (Ver detalle adjunto)   $ 66.794,58
TOTAL   $ 917.679,82
C.A.E. Nº: 86439500837706
MEDICINA PREPAGA S.A.
TOTAL ADEUDADO $ 1.602.355,87
Concepto   Porcentaje   Importe
Percep. IIBB Buenos Aires   4.00 %   $ 29.686,48
Percep. IIBB Capital-Reg.(AGIP) 155/2010   5.00 %   $ 37.108,10
TOTAL   $ 66.794,58"""


def test_dos_alicuotas_percepciones_por_jurisdiccion_y_total_sin_saldos():
    l = _leer(GALENO)
    e = l.encabezado
    # El CUIT del emisor sale del código de barras; el del estudio queda como receptor.
    assert (e["emisor_cuit"], e["receptor_cuit"]) == (OTRO, ESTUDIO)
    assert e["emisor"] == "MEDICINA PREPAGA S.A." and e["receptor"] == "ESTUDIO Y ASOC SA"
    assert l.totales["total"] == 917679.82  # ni «Total adeudado» ni el «TOTAL» de las percepciones
    # Un solo neto global con dos alícuotas: desdoblado por tasa y sumando el neto.
    assert [(a.alicuota, a.base, a.importe) for a in l.iva_alicuotas] == [
        (10.5, 578296.63, 60721.15), (21.0, 163865.33, 34411.72)]
    # El renglón «ver detalle adjunto» no se suma: van las jurisdicciones.
    assert [(t.descripcion, t.importe) for t in l.tributos] == [
        ("PERCEPCION DE IVA (RG 3337)", 13590.41), ("Percep. IIBB Buenos Aires", 29686.48),
        ("Percep. IIBB Capital-Reg.(AGIP) 155/2010", 37108.1)]
    assert [(i.codigo, i.descripcion, i.alicuota, i.importe) for i in l.items] == [
        ("001", "Plan Medico", 10.5, 578296.63), ("050", "Intereses por Mora", 21.0, 163865.33)]
    assert _cierra(l)


BACC = f"""A FACTURA
COD. 001
Punto de venta: 00001 Comp. Nro: 00005300
Razón Social: Software S.A.S.   Fecha emisión: 03/11/2026
Domicilio: Obispo Salguero 783   CUIT: {PROVEEDOR}
CUIT: {ESTUDIO}   Apellido y Nombre/Razón Social: Estudio Y Asociados S.A.
Servicio Cantidad Precio Unit. % IVA Imp.IVA Total
Fee de acceso (November-2026) - Estudio
Contable Estudio 1 67.058,68 21% 14.082,32 81.141,00
Referencia: None
Régimen de Transparencia Fiscal al Consumidor Ley 27.743   Importe Neto: $ 67.058,68
Importe IVA: $ 14.082,32
Importe Total: $ 81.141,00"""


def test_detalle_con_total_con_iva_y_descripcion_en_dos_renglones():
    l = _leer(BACC)
    assert l.encabezado["emisor"] == "Software S.A.S." and l.encabezado["receptor"] == "Estudio Y Asociados S.A."
    [it] = l.items
    assert it.descripcion == "Fee de acceso (November-2026) - Estudio Contable Estudio"
    assert (it.cantidad, it.precio, it.alicuota, it.importe) == (1.0, 67058.68, 21.0, 67058.68)
    assert _cierra(l)


def test_desdoblar_neto_ajusta_al_neto_global():
    filas = desdoblar_neto(742161.96, [(10.5, 60721.15), (21.0, 34411.72)])
    assert round(sum(f.base for f in filas), 2) == 742161.96


# --- 6. NC en positivo para Xubio -----------------------------------------------------


def test_nota_de_credito_va_a_xubio_en_positivo():
    l = _leer(SN.replace("N? 01", "N? 03"))
    l.totales = {k: -v if v else v for k, v in l.totales.items()}
    for x in [*l.items, *l.iva_alicuotas]:
        x.importe = -x.importe
    nc = en_positivo(l)
    assert nc.encabezado["tipo"] == "3 - Nota de Crédito A"
    assert nc.totales["total"] == 57000.0 and nc.items[0].importe == 47107.44 and nc.iva_alicuotas[0].importe == 9892.56
    assert l.totales["total"] == -57000.0  # el original no se toca


def test_descripcion_en_dos_columnas_se_junta_por_columna():
    """Xubio: «Artículo» y «Observaciones» partidas en varios renglones cada una."""
    from backend.app.extraccion.conversor.normalizar import items_pdf

    lineas = [
        "Cód.   Artículo   Observaciones   Cantidad   Precio % Dto.   Importe Alíc. IVA Impt. c/IVA",
        "0003   Servicios   Anticipo Cuota 3 - Balance   1.00 2,479,338.84 0.00 2,479,338.84 21.00% 3,000,000.00",
        "profesionales de   legal cierre 31-12-2025",
        "auditoria de estados",
        "contables.",
        "Observaciones:",
    ]
    (item,) = items_pdf(lineas)
    assert item.descripcion == (
        "Servicios profesionales de auditoria de estados contables. Anticipo Cuota 3 - Balance legal cierre 31-12-2025"
    )
    assert item.importe == 2479338.84


def test_numero_al_final_de_la_descripcion_no_es_otra_columna():
    """Abate: «… 512 GB SSD 16   1,00 unidades   …» y abajo «GB RAM DDR5…»."""
    from backend.app.extraccion.conversor.normalizar import items_pdf

    lineas = [
        "Código Producto / Servicio   Cantidad U. medida Precio Unit. % Bonif   Subtotal   Subtotal c/IVA",
        "DELL 15 DC15250 i5-1334U 512 GB SSD 16   1,00 unidades   1502262,44 0,00   1502262,44 10,5%   1660000,00",
        "GB RAM DDR5 15.6 FHD Touch- 10 Núcleos",
    ]
    (item,) = items_pdf(lineas)
    assert item.descripcion == "DELL 15 DC15250 i5-1334U 512 GB SSD 16 GB RAM DDR5 15.6 FHD Touch- 10 Núcleos"
