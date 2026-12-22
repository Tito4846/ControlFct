"""«Pasar a Excel»: leer, verificar y armar el .xlsx.

`datos/tique_ocr.txt` es el OCR real (Tesseract, 4000 px, psm 6) de la foto de un
tique factura A de FGC con los errores típicos: 8 leído como 6 en el neto y el
total, y un dígito mal en el CUIT del emisor. No hace falta Tesseract para correr
estas pruebas.
"""

from __future__ import annotations

import base64
import io
from pathlib import Path

from openpyxl import load_workbook

from backend.app.extraccion import a_excel
from backend.app.extraccion.a_excel import Item, Lectura

TIQUE = (Path(__file__).parent / "datos" / "tique_ocr.txt").read_text(encoding="utf-8")


def _lectura_del_tique() -> Lectura:
    lectura = a_excel._desde_texto(Lectura(archivo="tique.jpg", metodo="ocr"), [TIQUE])
    lectura.verificaciones = a_excel.verificar(lectura)
    return lectura


def _sugerencia(lectura: Lectura, campo: str):
    return next((v.sugerencia for v in lectura.verificaciones if v.campo == campo and v.sugerencia is not None), None)


def test_el_tique_se_lee_como_comprobante():
    l = _lectura_del_tique()
    assert l.tipo == "comprobante"
    assert l.encabezado["tipo"] == "81 - Tique Factura A"
    assert l.encabezado["numero"] == "00103-00000524"
    assert l.encabezado["fecha"] == "25/10/2026"
    assert l.encabezado["receptor_cuit"] == "30709864013"
    assert l.encabezado["receptor"] == "LOGYS SOLUTIONS SRL"
    assert len(l.items) == 8
    assert l.items[2].descripcion == "ENTRANA" and l.items[2].importe == 25619.83
    assert l.totales["iva"] == 17634.71


def test_la_verificacion_detecta_y_corrige_lo_mal_leido():
    l = _lectura_del_tique()
    # El OCR leyó 63.974,75 y 106.417,98: las cuentas dan el 8 que falta.
    assert _sugerencia(l, "neto_gravado") == 83974.75
    assert _sugerencia(l, "total") == 108417.98
    # El CUIT del emisor no pasa el dígito verificador; el de Ingresos Brutos ayuda a corregirlo.
    assert _sugerencia(l, "emisor_cuit") == "33714877769"
    assert l.verificaciones[0].nivel == "error"


def test_con_lo_corregido_la_verificacion_da_bien():
    l = _lectura_del_tique()
    l.totales.update(neto_gravado=83974.75, total=108417.98)
    l.encabezado["emisor_cuit"] = "33714877769"
    v = {(x.campo, x.nivel) for x in a_excel.verificar(l)}
    assert ("total", "ok") in v and ("iva", "ok") in v and ("emisor_cuit", "ok") in v
    assert ("neto_gravado", "error") not in v


def test_items_parecidos_se_avisan_por_la_cuenta_no_por_parecido():
    """Dos ítems de igual precio y otro importe: avisa la cuenta (no suman el neto), no el parecido."""
    items = [Item(descripcion="AGUA", cantidad=1, precio=3600, alicuota=21, importe=2937.79),
             Item(descripcion="AGUA C/GAS", cantidad=1, precio=3600, alicuota=21, importe=2937.73)]
    v = a_excel._verificar_items(items, {"neto_gravado": 5875.58})
    assert [x.titulo for x in v if x.nivel != "ok"] == ["Los ítems no suman el neto"]


def test_corregir_totales_solo_si_hay_una_salida():
    assert a_excel.corregir_totales({"neto_gravado": 1000.0, "iva": 210.0, "total": 1210.0}) is None  # ya cierra: nada que corregir
    assert a_excel.corregir_totales({"neto_gravado": 1000.0, "iva": 210.0, "total": 1216.0}) == {"total": 1210.0}


def test_cuit_parecido():
    assert "33714877769" in a_excel.cuits_parecidos("33714077769")
    assert a_excel._mejor_parecido("33714077769", "Ing. Brutos: 33714877760") == "33714877769"


def test_csv_a_excel_con_numeros_y_texto():
    csv = "Fecha;CUIT;Importe\n01/11/2026;20222222223;1.210,50\n02/11/2026;0001;99\n".encode("cp1252")
    l = a_excel.leer("ventas.csv", csv)
    assert l.tipo == "tabla"
    filas = l.hojas[0].filas
    assert filas[1] == ["01/11/2026", 20222222223, 1210.5]
    assert filas[2][1] == "0001"  # ceros a la izquierda quedan como texto
    ws = load_workbook(io.BytesIO(a_excel.generar(l)))["Hoja1"]
    assert ws["C2"].value == 1210.5
    assert "Verificación" in load_workbook(io.BytesIO(a_excel.generar(l))).sheetnames


def test_excel_del_comprobante_tiene_detalle_con_formulas():
    l = _lectura_del_tique()
    wb = load_workbook(io.BytesIO(a_excel.generar(l)))
    assert wb.sheetnames == ["Comprobante", "Detalle", "Verificación", "Texto leído"]
    detalle = wb["Detalle"]
    assert detalle["B4"].value == "ENTRANA"
    assert str(detalle.cell(10, 6).value).startswith("=SUM(F2:F9)")


def test_endpoints(cliente_demo):
    csv = base64.b64encode(b"a,b\n1,2\n").decode()
    r = cliente_demo.post("/api/a-excel/leer", json={"archivos": [
        {"nombre": "datos.csv", "contenido": csv},
        {"nombre": "carta.docx", "contenido": csv},
    ]})
    assert r.status_code == 200, r.text
    lecturas = r.json()["lecturas"]
    assert lecturas[0]["tipo"] == "tabla" and lecturas[0]["verificaciones"]
    assert "no soportado" in lecturas[1]["error"]

    r = cliente_demo.post("/api/a-excel/verificar", json={"lectura": lecturas[0]})
    assert r.status_code == 200 and r.json()["verificaciones"]

    r = cliente_demo.post("/api/a-excel/generar", json={"lectura": lecturas[0]})
    assert r.status_code == 200
    assert r.json()["nombre"] == "datos.xlsx"
    load_workbook(io.BytesIO(base64.b64decode(r.json()["contenido"])))


def test_cuit_con_varios_ceros_leidos_como_ocho():
    assert a_excel.cuits_cambiando_0_y_8("30789864813") == ["30709864013"]
    assert "30709864013" in a_excel.cuits_parecidos("30789864813")
    assert a_excel._mejor_parecido("30789864813", "") == "30709864013"


def test_desglose_de_iva_mal_y_sin_los_items():
    l = Lectura(
        tipo="comprobante",
        totales={"neto_gravado": 1100.0, "iva": None, "total": 1320.5},
        iva_alicuotas=[
            a_excel.AlicuotaIva(alicuota=21, base=1000, importe=201),  # 21% de 1000 es 210
            a_excel.AlicuotaIva(alicuota=10.5, base=100, importe=10.5),
        ],
        items=[Item(descripcion="A", alicuota=21, importe=1000), Item(descripcion="B", alicuota=27, importe=100)],
    )
    v = a_excel.verificar(l)
    fila = next(x for x in v if x.campo == "iva_0" and x.nivel == "error")
    assert fila.sugerencia == 210.0
    assert any(x.campo == "iva_1" and "ítems" in x.mensaje for x in v)  # no hay ítems al 10,5%
    assert any(x.campo == "iva" and "27%" in x.mensaje for x in v)  # ítems al 27% sin fila


def test_sin_desglose_se_arma_con_el_iva_leido():
    l = _lectura_del_tique()
    a_excel.completar_desglose(l)
    assert len(l.iva_alicuotas) == 1 and l.iva_alicuotas[0].importe == 17634.71


def test_generar_varios_arma_un_xls_con_una_factura_por_tique(entorno, cliente_demo):
    """Los tiques de una foto: un solo .xls de Xubio, con NUMERODECONTROL 1, 2... (no una factura gigante)."""
    import xlrd

    client, _ = entorno

    def tique(numero: str, importe: float) -> dict:
        return {"archivo": f"tiques · {numero}.jpg", "tipo": "comprobante",
                "encabezado": {"emisor": "LUEY GAS S.A.", "tipo": "81 - Tique Factura A", "numero": f"00005-{numero}", "fecha": "25/11/2026"},
                "items": [{"descripcion": "INFINIA DIESEL", "cantidad": 1, "precio": importe, "importe": importe, "alicuota": 21.0, "producto": "COMBUSTIBLE"}]}

    r = client.post("/api/a-excel/generar-varios", json={
        "comprobantes": [{"lectura": tique("00441734", 100.0)}, {"lectura": tique("00441735", 200.0)}],
        "operacion": "Compras", "empresa": "Acme",
    })
    assert r.status_code == 200, r.text
    datos = r.json()
    assert datos["nombre"].endswith(" - 2 comprobantes.xls")
    hoja = xlrd.open_workbook(file_contents=base64.b64decode(datos["contenido"])).sheet_by_index(0)
    cabeceras = [f for f in range(1, hoja.nrows) if hoja.cell_value(f, 1)]
    assert [hoja.cell_value(f, 0) for f in cabeceras] == [1, 2]


TIQUE_COMBUSTIBLE = """ESTACION DE SERVICIO LUEY GAS
TIQUE FACTURA A Nro. 0005-00441734
1,0000 x 969519,7500 INFINIA DIESEL
BI x 1Un 1895,463
511,495x189 (21,00)[99,76]   969519,75
TOT. NETO SIN IVA   969519,75
IVA 21,00 %   203599,15
NO INSCR. 0,00 %   0,00
CONCEPTOS NO GRAVADOS   2296,61
TOTAL   1175415,51"""


def _tique_combustible(importes: dict, items: list[dict]) -> Lectura:
    from backend.app.extraccion.conversor.normalizar import _desde_json

    datos = {"tipo": "comprobante", "texto": TIQUE_COMBUSTIBLE,
             "encabezado": {"emisor_razon_social": "LUEY GAS S.A.", "emisor_cuit": "30693525825", "tipo_comprobante": "81 - Tique Factura A",
                            "punto_venta": "00005", "numero_comprobante": "00441734", "fecha": "25/11/2026"},
             "importes": importes, "items": items}
    return _desde_json(Lectura(archivo="tique · 1.jpg"), datos, "ia")


def test_combustible_los_conceptos_no_gravados_van_a_no_gravado():
    """La IA puso «CONCEPTOS NO GRAVADOS» como tributo (terminaba como «Percepción IIBB»)."""
    l = _tique_combustible(
        {"neto_gravado": 969519.75, "desglose_iva": [{"alicuota": 21, "base_imponible": 969519.75, "importe_iva": 203599.15}],
         "desglose_tributos": [{"descripcion": "Conceptos no gravados", "importe": 2296.61}], "otros_tributos": 2296.61, "total": 1175415.51},
        [{"descripcion": "INFINIA DIESEL", "cantidad": 1, "precio_unitario": 969519.75, "alicuota_iva": 21, "importe": 969519.75}],
    )
    assert l.totales["no_gravado"] == 2296.61
    assert not l.totales.get("otros_tributos") and l.tributos == []
    # Sin renglón, solo en el total de otros tributos: también se mueve (lo dice el pie del texto).
    l = _tique_combustible({"neto_gravado": 969519.75, "otros_tributos": 2296.61, "total": 1175415.51}, [])
    assert l.totales["no_gravado"] == 2296.61 and not l.totales.get("otros_tributos")


def test_combustible_el_item_es_1_por_el_importe():
    """La IA tomó litros × precio por litro (no da el importe): el tique dice «1,0000 x 969519,7500»."""
    l = _tique_combustible({"neto_gravado": 969519.75, "no_gravado": 2296.61, "total": 1175415.51},
                           [{"descripcion": "INFINIA DIESEL", "cantidad": 500.551, "precio_unitario": 1895.46, "alicuota_iva": 21, "importe": 969519.75}])
    assert (l.items[0].cantidad, l.items[0].precio, l.items[0].importe) == (1.0, 969519.75, 969519.75)
    # Si cantidad × precio da el importe, no se toca.
    l = _tique_combustible({"total": 10.0}, [{"descripcion": "X", "cantidad": 2, "precio_unitario": 5, "importe": 10}])
    assert (l.items[0].cantidad, l.items[0].precio) == (2, 5)


def test_fecha_con_el_anio_mal_leido_no_pasa_como_correcta():
    """2026 leído como 2020 (el 6 de la ticketeadora parece un 0): antes daba «ok»."""
    from datetime import date

    from backend.app.extraccion.conversor.validar import _verificar_fecha

    hoy = date(2026, 12, 3)
    v = _verificar_fecha("25/11/2020", "TIQUE FACTURA A Nro. 0005-00441734 Fecha 25/11/26 Hora 08:40:31", hoy)
    assert v.nivel == "error" and v.sugerencia == "25/11/2026"
    # Sin el año en el texto: el más reciente que no quede en el futuro.
    assert _verificar_fecha("25/11/2020", "", hoy).sugerencia == "25/11/2026"
    assert _verificar_fecha("15/12/2018", "", hoy).sugerencia == "15/12/2025"
    # Una fecha de este año (o de hace menos de un año) sigue bien.
    assert _verificar_fecha("25/11/2026", "", hoy).nivel == "ok"
    assert _verificar_fecha("10/01/2026", "", hoy).nivel == "ok"
