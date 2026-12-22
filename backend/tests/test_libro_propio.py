"""MATERIALES SAN FERNANDO no usa Xubio: el Libro IVA sale de su sistema, se carga
a mano y se cruza con ARCA como el programa original («Control de Materiales»).

Datos inventados, con el formato de los archivos reales.
"""

from __future__ import annotations

import base64
import io
import time
from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import Workbook

from backend.app.auditor.cruce_fo import procesar_cruce
from backend.app.core.models import BotResult
from backend.app.core.vista_archivo import vista
from backend.app.services import ejecuciones as ejecuciones_srv

TITULOS_ARCA = [
    "Fecha", "Tipo", "Punto de Venta", "Número Desde", "Número Hasta", "Cód. Autorización",
    "Tipo Doc. Emisor", "Nro. Doc. Emisor", "Denominación Emisor", "Tipo Doc. Receptor",
    "Nro. Doc. Receptor", "Tipo Cambio", "Moneda", "Neto Grav. IVA 0%", "IVA 2,5%",
    "Neto Grav. IVA 2,5%", "IVA 5%", "Neto Grav. IVA 5%", "IVA 10,5%", "Neto Grav. IVA 10,5%",
    "IVA 21%", "Neto Grav. IVA 21%", "IVA 27%", "Neto Grav. IVA 27%", "Neto Gravado Total",
    "Neto No Gravado", "Op. Exentas", "Otros Tributos", "Total IVA", "Imp. Total",
]
TITULOS_LIBRO = [
    "Fecha", "Tipo", "Nro comprobante", "Razon Social", "CAT", "CUIT", "Importe Neto", "Exento",
    "Iva 21", "Iva 10,5", "Iva 27", "Iva 5,25", "Iva 2,5", "Iva No D", "Perc Iva", "Perc IB",
    "Otras Perc", "Total",
]


def _fila_arca(fecha, tipo, pto, num, cuit, nombre, neto21, iva21, total):
    f = dict.fromkeys(TITULOS_ARCA, 0)
    f.update({
        "Fecha": fecha, "Tipo": tipo, "Punto de Venta": pto, "Número Desde": num, "Número Hasta": num,
        "Cód. Autorización": 1, "Tipo Doc. Emisor": "CUIT", "Nro. Doc. Emisor": cuit,
        "Denominación Emisor": nombre, "Tipo Doc. Receptor": "CUIT", "Nro. Doc. Receptor": 30709250538,
        "Tipo Cambio": 1, "Moneda": "$", "IVA 21%": iva21, "Neto Grav. IVA 21%": neto21,
        "Neto Gravado Total": neto21, "Total IVA": iva21, "Imp. Total": total,
    })
    return [f[t] for t in TITULOS_ARCA]


def _archivos(carpeta: Path) -> tuple[Path, Path]:
    arca = Workbook()
    ws = arca.active
    ws.append(["Mis Comprobantes Recibidos - CUIT 30709250538"])
    ws.append(TITULOS_ARCA)
    ws.append(_fila_arca("03/11/2026", "1 - Factura A", 3, 10, 30111111118, "PROVEEDOR UNO SA", 1000, 210, 1210))
    ws.append(_fila_arca("05/11/2026", "1 - Factura A", 7, 55, 30222222229, "PROVEEDOR DOS SA", 500, 105, 605))
    ruta_arca = carpeta / "arca.xlsx"
    arca.save(ruta_arca)

    libro = Workbook()
    ws = libro.active
    ws.append(TITULOS_LIBRO)
    # Está en ARCA igual.
    ws.append([datetime(2026, 11, 3), "FC", "A0003-00000010", "PROVEEDOR UNO SA", "RI", "30-11111111-8",
               1000, 0, 210, 0, 0, 0, 0, 0, 0, 0, 0, 1210])
    # No está en ARCA. El sistema exporta cambiados 10,5 y 27: «Iva 27» trae el 10,5%.
    ws.append([datetime(2026, 10, 8), "ND", "A0015-00000099", "BANCO TRES", "RI", "30-33333333-0",
               1000, 0, 0, 0, 105, 0, 0, 0, 20, 30, 0, 1155])
    ruta_libro = carpeta / "Libro IVA COMPRAS-msf.xlsx"
    libro.save(ruta_libro)
    return ruta_arca, ruta_libro


def _hoja(v: dict, nombre: str) -> dict:
    return next(h for h in v["hojas"] if h["nombre"].startswith(nombre))


def test_cruza_el_libro_propio_como_el_programa_original(tmp_path):
    ruta_arca, ruta_libro = _archivos(tmp_path)
    errores: list[dict] = []
    salida = procesar_cruce(
        "MATERIALES SAN FERNANDO S.A.", "Compras", "01/11/2026", "30/11/2026", str(tmp_path),
        ruta_arca_manual=str(ruta_arca), ruta_xubio_manual=str(ruta_libro),
        log=lambda m: None, avisar_errores=errores.extend,
    )
    v = vista(Path(salida))

    libro = _hoja(v, "Libro Iva")
    cab = libro["filas"][0]
    assert cab[:21] == [
        "Fecha", "Tipo SF", "Comprobante SF", "Proveedor", "Cat", "CUIT", "ImpNeto", "No Gravado Exento",
        "IVA 21%", "IVA 27%", "IVA 10.5%", "IVA 5.25%", "IVA 2.5%", "IVA NO D", "Perc. IVA", "Perc. IIBB",
        "Otras Perc", "Total", "Comprobante", "Tipo", "Clave_Unica",
    ]
    filas = {f[cab.index("Comprobante")]: f for f in libro["filas"][1:] if len(f) > 20}
    # La que está en los dos cierra (las fórmulas se calculan en la vista).
    assert filas["A-00003-00000010"][cab.index("ESTADO CONCILIACIÓN")] == "Ok"
    assert filas["A-00003-00000010"][cab.index("Tipo")] == "Factura"
    # «Iva 27» del sistema queda como IVA 10.5%.
    assert filas["A-00015-00000099"][cab.index("IVA 10.5%")] == "105"
    assert filas["A-00015-00000099"][cab.index("IVA 27%")] == "0"
    # La de ARCA que falta en el libro entra al bloque naranja como FC.
    falta = filas["A-00007-00000055"]
    assert falta[cab.index("Tipo SF")] == "FC" and falta[cab.index("Total")] == "605"
    assert falta[cab.index("ESTADO CONCILIACIÓN")] == "No está en el Libro IVA"

    # La del libro que falta en ARCA: neto 10,5 = IVA / 0,105 y percepciones a Otros Tributos.
    mc = _hoja(v, "Mis Comprobantes")
    cab_a = mc["filas"][0]
    nd = next(f for f in mc["filas"] if f and f[0] == "A-00015-00000099")
    # Nota de débito de un banco sin comprobantes en ARCA: va como «Extracto Bancario».
    assert nd[cab_a.index("Tipo")] == "Extracto Bancario"
    assert nd[cab_a.index("IVA 10,5%")] == "105"
    assert nd[cab_a.index("Neto Grav. IVA 10,5%")] == "1000"
    assert nd[cab_a.index("Otros Tributos")] == "50"

    # Ni la ventana de errores ni el Excel hablan de Xubio.
    assert "Xubio" not in str(errores)
    assert not any("Xubio" in c for h in v["hojas"] for f in h["filas"] for c in f)


class _ArcaFalsa:
    def abrir_mis_comprobantes(self, cuit_representado=""):
        class _S:
            def is_closed(self):
                return False

            def close(self):
                pass

        return _S()

    def descargar(self, servicio, tipo, desde, hasta, cliente, carpeta, **kwargs):
        archivo = Path(carpeta) / f"Mis comprobantes - {tipo}.xlsx"
        archivo.write_bytes(b"arca")
        return BotResult(archivos=[str(archivo)])

    def renovar(self):
        pass

    def cerrar(self):
        pass


class _GestorSinXubio:
    def __init__(self, log=print):
        pass

    def arca(self, cuit_login, clave):
        return _ArcaFalsa()

    def cerrar(self):
        pass


def test_nuevo_control_usa_el_libro_cargado_a_mano(entorno, tmp_path, monkeypatch):
    client, _ = entorno
    from backend.app.core import config

    monkeypatch.setattr(config, "PAUSA_ENTRE_CLIENTES_S", 0)
    monkeypatch.setattr(ejecuciones_srv, "GestorSesiones", _GestorSinXubio)
    cruces: list[tuple[str, bool]] = []

    def cruce_falso(empresa, operacion, desde, hasta, carpeta, **kwargs):
        cruces.append((operacion, any(Path(carpeta).glob(f"IVA {operacion.upper()} - *.xlsx"))))

    monkeypatch.setattr(ejecuciones_srv, "procesar_cruce", cruce_falso)
    alta = client.post("/api/clientes", json={
        "nombre": "MATERIALES SAN FERNANDO S.A.",
        "arca": {"cuit_login": "20111111112", "clave": "secreto", "cuit_representado": "30709250538"},
    })
    assert alta.status_code == 201, alta.text
    clientes = client.get("/api/clientes").json()
    lista = clientes if isinstance(clientes, list) else clientes.get("clientes", clientes)
    assert any(c.get("libro_propio") for c in (lista.values() if isinstance(lista, dict) else lista))

    # Un Excel cualquiera no sirve: tiene que ser el del sistema.
    otro = io.BytesIO()
    Workbook().save(otro)
    mal = client.post("/api/libros-propios", json={"nombre": "otro.xlsx", "contenido": base64.b64encode(otro.getvalue()).decode()})
    assert mal.status_code == 422

    _, ruta_libro = _archivos(tmp_path)
    subido = client.post("/api/libros-propios", json={
        "nombre": ruta_libro.name, "contenido": base64.b64encode(ruta_libro.read_bytes()).decode(),
    })
    assert subido.status_code == 200, subido.text
    assert subido.json()["filas"] == 2

    pedido = {
        "clientes": ["MATERIALES SAN FERNANDO S.A."], "desde": "01/11/2026", "hasta": "30/11/2026",
        "ventas": False, "compras": True, "pasos": {"arca": True, "xubio": True, "auditoria": True},
        "carpeta": str(tmp_path / "salidas"),
    }
    sin_libro = client.post("/api/ejecuciones", json=pedido)
    assert sin_libro.status_code == 422 and "Libro IVA de Compras" in sin_libro.json()["detail"]["mensaje"]

    # Sin usuario de Xubio: no hace falta.
    pedido["libros"] = {"MATERIALES SAN FERNANDO S.A.": {"Compras": subido.json()["id"]}}
    respuesta = client.post("/api/ejecuciones", json=pedido)
    assert respuesta.status_code == 201, respuesta.text
    for _ in range(300):
        detalle = client.get(f"/api/ejecuciones/{respuesta.json()['id']}").json()
        if detalle["estado"] in {"finalizada", "cancelada", "error"}:
            break
        time.sleep(0.02)
    pasos = {p["id"]: p for p in detalle["detalle_clientes"][0]["pasos"]}
    assert pasos["xubio"]["etiqueta"].startswith("Libro IVA del sistema")
    assert pasos["xubio"]["estado"] == "ok", pasos["xubio"]
    assert pasos["auditoria_compras"]["estado"] == "ok"
    assert cruces == [("Compras", True)]


def test_periodo_y_operacion_salen_del_nombre_del_libro():
    from backend.app.services.libros_propios import periodo_de_nombre

    assert periodo_de_nombre("Libro IVA COMPRAS-msf-202611-al 24112026.xlsx") == {
        "operacion": "Compras", "desde": "01/11/2026", "hasta": "24/11/2026",
    }
    assert periodo_de_nombre("Libro IVA VENTAS-msf-202610-al 31102026.xls") == {
        "operacion": "Ventas", "desde": "01/10/2026", "hasta": "31/10/2026",
    }
    # Sin «al …»: el mes entero. Con un «al» de otro mes: también el mes entero.
    assert periodo_de_nombre("Libro IVA COMPRAS-msf-202602.xlsx")["hasta"] == "28/02/2026"
    assert periodo_de_nombre("Libro IVA COMPRAS-msf-202611-al 05122026.xlsx")["hasta"] == "30/11/2026"
    assert periodo_de_nombre("libro.xlsx") == {}


def test_libro_de_ventas_con_sus_titulos(entorno, tmp_path):
    """Ventas sale del mismo sistema con otros títulos y con 10,5 y 27 en su lugar."""
    client, _ = entorno
    titulos_arca = [t.replace("Emisor", "#").replace("Receptor", "Emisor").replace("#", "Receptor") for t in TITULOS_ARCA]
    arca = Workbook()
    ws = arca.active
    ws.append(["Mis Comprobantes Emitidos - CUIT 30709250538"])
    ws.append(titulos_arca)
    ws.append(_fila_arca("02/11/2026", "1 - Factura A", 17, 10, 30111111118, "CLIENTE UNO SA", 1000, 210, 1230))
    ws.append(_fila_arca("03/11/2026", "3 - Nota de Crédito A", 17, 5, 30111111118, "CLIENTE UNO SA", 100, 21, 121))
    ws.append(_fila_arca("04/11/2026", "201 - Factura de Crédito electrónica MiPyMEs (FCE) A", 22, 3, 30111111118, "CLIENTE UNO SA", 100, 21, 121))
    ws.append(_fila_arca("04/11/2026", "6 - Factura B", 17, 7, 11222333, "PEREZ JUAN", 100, 21, 121))
    ruta_arca = tmp_path / "arca.xlsx"
    arca.save(ruta_arca)

    libro = Workbook()
    ws = libro.active
    ws.append(["Fecha", "Tipo", "Nro. De comprobante", "Razon Social", None, "Cat", "CUIT", "Importe neto", "exento",
               "Iva 21", "Iva 27", "Iva 10,5", "Perc", "perc", "Perc IIBB", "Otras perc", "Total"])
    ws.append([datetime(2026, 11, 2), "FC", "A0017-00000010", "CLIENTE UNO SA", 1, "RI", "30-11111111-8",
               1000, 0, 210, 0, 0, 0, 0, 20, 0, 1230])
    ws.append([datetime(2026, 11, 3), "NC", "A0017-00000005", "CLIENTE UNO SA", 1, "RI", "30-11111111-8",
               -100, 0, -21, 0, 0, 0, 0, 0, 0, -121])
    ws.append([datetime(2026, 11, 4), "FC", "A0022-00000003", "CLIENTE UNO SA", 13, "RI", "30-11111111-8",
               100, 0, 21, 0, 0, 0, 0, 0, 0, 121])
    ws.append([datetime(2026, 11, 4), "FC", "B0017-00000007", "PEREZ JUAN", 0, "CF", "11-222333-0",
               100, 0, 21, 0, 0, 0, 0, 0, 0, 121])
    ws.append([datetime(2026, 11, 5), "FC", "A0017-00000011", "CLIENTE DOS SA", 1, "RI", "30-22222222-9",
               1000, 0, 0, 0, 105, 1, 2, 30, 4, 1142])
    ruta_libro = tmp_path / "Libro IVA ventas-msf-202611-al 02122026.xlsx"
    libro.save(ruta_libro)

    subido = client.post("/api/libros-propios", json={
        "nombre": ruta_libro.name, "contenido": base64.b64encode(ruta_libro.read_bytes()).decode(),
    })
    assert subido.status_code in (200, 201), subido.text
    datos = subido.json()
    assert (datos["filas"], datos["operacion"], datos["desde"], datos["hasta"]) == (5, "Ventas", "01/11/2026", "30/11/2026")

    from backend.app.services import libros_propios

    salida = procesar_cruce(
        "MATERIALES SAN FERNANDO S.A.", "Ventas", "01/11/2026", "30/11/2026", str(tmp_path),
        ruta_arca_manual=str(ruta_arca), ruta_xubio_manual=str(libros_propios.ruta(datos["id"])), log=lambda m: None,
    )
    v = vista(Path(salida))
    filas = _hoja(v, "Libro Iva")["filas"]
    cab = filas[0]
    sf = {(f[cab.index("Comprobante")], f[cab.index("Tipo SF")]): f for f in filas[1:] if len(f) > 20}
    for clave in (("A-00017-00000010", "FC"), ("A-00017-00000005", "NC"), ("B-00017-00000007", "FC"), ("A-00022-00000003", "FC")):
        assert sf[clave][cab.index("ESTADO CONCILIACIÓN")] == "Ok", clave
    dos = sf[("A-00017-00000011", "FC")]
    assert [dos[cab.index(c)] for c in ("IVA 10.5%", "IVA 27%", "Perc. IIBB", "Otras Perc")] == ["105", "0", "30", "7"]


def test_la_factura_de_credito_electronica_es_factura():
    from backend.app.auditor.cruce_fo import _clase_comprobante

    assert _clase_comprobante("201 - Factura de Crédito electrónica MiPyMEs (FCE) A") == "FC"
    assert _clase_comprobante("202 - Nota de Débito electrónica MiPyMEs (FCE) A") == "ND"
    assert _clase_comprobante("203 - Nota de Crédito electrónica MiPyMEs (FCE) A") == "NC"


def test_el_excel_de_materiales_va_sin_aux_y_se_reconoce_igual(tmp_path):
    from backend.app.api.routes.web import _aux_activos
    from backend.app.auditor.csv_arca import datos_del_nombre

    ruta_arca, ruta_libro = _archivos(tmp_path)

    def cruzar() -> str:
        return Path(procesar_cruce(
            "MATERIALES SAN FERNANDO S.A.", "Compras", "01/11/2026", "30/11/2026", str(tmp_path),
            ruta_arca_manual=str(ruta_arca), ruta_xubio_manual=str(ruta_libro), log=lambda m: None,
        )).name

    base = "Control de facturas Compras con AFIP - 11-26 - MATERIALES SAN FERNANDO S.A"
    assert cruzar() == f"{base} - 1er control.xlsx"
    # Cuenta como control previo (y también uno de antes, con «AUX»): no se pisa.
    assert cruzar() == f"{base} - 2do control.xlsx"
    (tmp_path / f"AUX - {base} - 3er control.xlsx").write_bytes(b"")
    nombre = cruzar()
    assert nombre == f"{base} - 4to control.xlsx"

    assert datos_del_nombre(nombre) == ("Compras", "11-26", "MATERIALES SAN FERNANDO S.A")
    assert _aux_activos([nombre, "IVA COMPRAS - MATERIALES.xlsx"]) == {"Compras": nombre}
    tipos = {a["nombre"]: a["tipo"] for a in ejecuciones_srv.listar_archivos(tmp_path)}
    assert tipos[nombre] == "auditoria"


def _excel(*filas) -> bytes:
    wb = Workbook()
    for f in filas:
        wb.active.append(list(f))
    salida = io.BytesIO()
    wb.save(salida)
    return salida.getvalue()


_FILA_LIBRO = [datetime(2026, 11, 3), "FC", "A0003-00000010", "PROVEEDOR UNO SA", "RI", "30-11111111-8",
               1000, 0, 210, 0, 0, 0, 0, 0, 0, 0, 0, 1210]


@pytest.mark.parametrize("nombre, contenido, dice", [
    # El control de la app trae el Libro IVA con columnas de más: por el nombre o, renombrado, por los títulos.
    ("AUX - Control de facturas Compras con AFIP - 11-26 - X - 8vo control.xlsx", _excel(TITULOS_LIBRO, _FILA_LIBRO), "control que arma la app"),
    ("Libro IVA COMPRAS.xlsx", _excel([*TITULOS_LIBRO, "ESTADO CONCILIACION"], [*_FILA_LIBRO, "OK"]), "control que arma la app"),
    ("Libro IVA COMPRAS.xlsx", _excel(["Mis Comprobantes Recibidos"], TITULOS_ARCA,
                                      _fila_arca("03/11/2026", "1 - Factura A", 3, 10, 30111111118, "UNO SA", 1000, 210, 1210)), "Mis Comprobantes"),
    ("pagos.xlsx", _excel(["Fecha", "Numero", "Proveedor", "Total"], [datetime(2026, 11, 3), "0003-00000010", "UNO SA", 1210]), "neto ni de IVA"),
    ("Libro IVA COMPRAS.xlsx", _excel(["Producto", "Stock"], ["Cemento", 10]), "No se encontró"),
    ("Libro IVA COMPRAS.xlsx", b"%PDF-1.7 esto no es un Excel", "no se puede abrir"),
    ("Libro IVA COMPRAS.pdf", b"%PDF-1.7", "no es un Excel"),
])
def test_lo_que_no_es_un_libro_iva_no_se_carga(entorno, nombre, contenido, dice):
    client, _ = entorno
    r = client.post("/api/libros-propios", json={"nombre": nombre, "contenido": base64.b64encode(contenido).decode()})
    assert r.status_code == 422, r.text
    assert dice in r.json()["detail"]["mensaje"]


def test_un_libro_iva_con_otro_nombre_se_acepta(entorno):
    client, _ = entorno
    r = client.post("/api/libros-propios", json={
        "nombre": "noviembre.xlsx", "contenido": base64.b64encode(_excel(TITULOS_LIBRO, _FILA_LIBRO)).decode(),
    })
    assert r.status_code == 200 and r.json()["filas"] == 1, r.text


def _subir_numerados(client, nombre, comprobantes):
    filas = [[datetime(2026, 11, 3), "FC", comp, f"EMPRESA {i}", "RI", "30-11111111-8", 1000, 0, 210, *[0] * 8, 1210]
             for i, comp in enumerate(comprobantes)]
    r = client.post("/api/libros-propios", json={
        "nombre": nombre, "contenido": base64.b64encode(_excel(TITULOS_LIBRO, *filas)).decode(),
    })
    assert r.status_code == 200, r.text
    return r.json()


def test_compras_o_ventas_sale_del_contenido_si_el_nombre_no_lo_dice(entorno):
    client, _ = entorno
    emitidos = [f"A0017-{n:08d}" for n in range(500, 512)]
    recibidos = [f"A{pv:04d}-{pv * 731:08d}" for pv in range(1, 13)]
    assert _subir_numerados(client, "noviembre.xlsx", emitidos)["operacion"] == "Ventas"
    assert _subir_numerados(client, "noviembre.xlsx", recibidos)["operacion"] == "Compras"
    # Con pocos comprobantes no se adivina: lo contesta la persona.
    pocos = _subir_numerados(client, "noviembre.xlsx", recibidos[:2])
    assert "operacion" not in pocos and "duda" not in pocos
    # El nombre dice una cosa y los comprobantes otra.
    cruzado = _subir_numerados(client, "Libro IVA COMPRAS-msf-202611.xlsx", emitidos)
    assert "operacion" not in cruzado and "parece de Ventas" in cruzado["duda"]


def test_aplicar_cambios_tambien_corrige_el_libro_propio(entorno, tmp_path):
    """Letra, tipo (con su signo), importe y CUIT: se corrige la copia del control y se vuelve a cruzar."""
    from backend.app.auditor.libro_iva_flexible import leer
    from backend.app.services.libros_propios import _escribir

    client, _ = entorno
    empresa = "MATERIALES SAN FERNANDO S.A."
    nombre = "MATERIALES SAN FERNANDO S.A."
    arca = Workbook()
    ws = arca.active
    ws.append(["Mis Comprobantes Recibidos - CUIT 30709250538"])
    ws.append(TITULOS_ARCA)
    for n in range(1, 5):
        ws.append(_fila_arca(f"0{n}/11/2026", "1 - Factura A", 3, n, 30111111118, "PROVEEDOR UNO SA", 1000 * n, 210 * n, 1210 * n))
    ws.append(_fila_arca("09/11/2026", "1 - Factura A", 3, 9, 30111111118, "PROVEEDOR UNO SA", 9000, 1890, 10890))
    arca.save(tmp_path / f"Mis comprobantes - Recibidos - {nombre} - 11-26 al 11-26.xlsx")

    def fila(dia, tipo, comp, cuit, n, total):
        return [datetime(2026, 11, dia), tipo, comp, "PROVEEDOR UNO SA", "RI", cuit,
                1000 * n, 0, 210 * n, 0, 0, 0, 0, 0, 0, 0, 0, total]

    bien = "30-11111111-8"
    crudo = pd.DataFrame([
        TITULOS_LIBRO,
        fila(1, "FC", "B0003-00000001", bien, 1, 1210),
        fila(2, "NC", "A0003-00000002", bien, 2, 2420),
        fila(3, "FC", "A0003-00000003", bien, 3, 3730),
        fila(4, "FC", "A0003-00000004", "30-11111112-6", 4, 4840),
        fila(9, "FC", "A0003-00000009", bien, 9, 10890),
    ])
    libro = tmp_path / f"IVA COMPRAS - {nombre} - 01-11-2026 al 30-11-2026.xlsx"
    _escribir(leer(crudo).para_guardar(), libro)

    errores: list[dict] = []
    ejecuciones_srv.procesar_cruce(
        empresa, "Compras", "01/11/2026", "30/11/2026", str(tmp_path), log=lambda _: None, avisar_errores=errores.extend,
    )
    tipos = {"letra_distinta", "tipo_distinto", "importe_distinto", "cuit_distinto"}
    assert tipos <= {e["tipo"] for e in errores}
    ej = ejecuciones_srv.Ejecucion(
        id="msf123", usuario="test",
        parametros={"desde": "01/11/2026", "hasta": "30/11/2026", "libro_propio": [empresa]},
        clientes=[ejecuciones_srv.ClienteEnCurso(empresa, [], carpeta=str(tmp_path), archivos=ejecuciones_srv.listar_archivos(tmp_path))],
        estado="finalizada",
        advertencias=[{**e, "cliente": empresa} for e in errores],
    )
    with ejecuciones_srv._lock:
        ejecuciones_srv._ejecuciones[ej.id] = ej

    base = {"cliente": empresa, "operacion": "Compras", "cuit": "30111111118", "pv": 3}
    r = client.post("/api/ejecuciones/msf123/aplicar-cambios", json={"cambios": [
        {**base, "campo": "letra", "numero": 1, "comprobante": "B-00003-00000001", "valorArca": "A"},
        {**base, "campo": "tipo", "numero": 2, "comprobante": "A-00003-00000002", "valorArca": "1 - Factura A"},
        {**base, "campo": "importe", "numero": 3, "comprobante": "A-00003-00000003", "valorArca": 3630},
        {**base, "campo": "cuit", "cuit": "30111111126", "numero": 4, "comprobante": "A-00003-00000004", "valorArca": "30111111118"},
    ]})

    assert r.status_code == 200, r.text
    [res] = r.json()["resultados"]
    assert res["aplicados"] == 4 and res["no_aplicados"] == []
    quedan = r.json()["ejecucion"]["advertencias"]
    assert not {a["tipo"] for a in quedan} & (tipos | {"faltante_en_xubio", "faltante_en_arca"})
    assert "Xubio" not in str(quedan)
    tabla = leer(pd.read_excel(libro, header=None)).tabla
    assert list(tabla["Total"]) == [1210, 2420, 3630, 4840, 10890]
    assert list(tabla["ImpNeto"]) == [1000, 2000, 3000, 4000, 9000]
    assert set(tabla["Tipo SF"]) == {"FC"} and set(tabla["CUIT"]) == {bien}
