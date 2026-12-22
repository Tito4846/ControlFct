"""Xubio por su API: el Libro IVA y la carga de comprobantes contra un Xubio de mentira."""

from __future__ import annotations

import base64
import io
import json
import zipfile

import pandas as pd
import pytest
from backend.app.auditor.cruce_fo import columnas_libro_iva, fila_de_titulos_libro_iva
from backend.app.auditor.csv_arca import COLUMNAS_CSV
from backend.app.core.errors import EmpresaNoEncontrada, LoginError
from backend.app.extraccion.conversor.datos import Item, Lectura, Tributo
from backend.app.extraccion.conversor.exportar import Extras, excel_importacion
from backend.app.xubio_api import SesionXubio, cliente
from backend.app.xubio_api.lectura import leer_csv_arca, leer_xls
from backend.tests.xubio_falso import CLIENT_ID, SECRETO, XubioFalso


@pytest.fixture
def xubio(monkeypatch):
    falso = XubioFalso()
    monkeypatch.setattr(cliente, "BASE", falso.base)
    monkeypatch.setattr(cliente.time, "sleep", lambda s: None)
    yield falso
    falso.cerrar()


@pytest.fixture
def sesion(xubio):
    return SesionXubio("Acme", "20222222223", CLIENT_ID, SECRETO, log=lambda m: None)


def csv(*filas: dict) -> bytes:
    base = {"Fecha de Emisión": "2026-11-05", "Tipo de Comprobante": "1", "Punto de Venta": "4", "Número Desde": "20",
            "Tipo Doc. Receptor": "80", "Nro. Doc. Receptor": "30712345678", "Denominación Receptor": "PROVEEDOR UNO SA",
            "Tipo Cambio": "1,00", "Moneda": "PES", "IVA 21%": "210,00", "Imp. Neto Gravado IVA 21%": "1000,00",
            "Total IVA": "210,00", "Imp. Total": "1210,00"}
    lineas = [";".join(f'"{c}"' for c in COLUMNAS_CSV)]
    lineas += [";".join(str({**base, **f}.get(c, "")) for c in COLUMNAS_CSV) for f in filas]
    return ("\n".join(lineas) + "\n").encode()


def libro(ruta) -> pd.DataFrame:
    crudo = pd.read_excel(ruta, header=None)
    fila = fila_de_titulos_libro_iva(crudo)
    assert fila == 5  # como el informe que exporta Xubio
    return columnas_libro_iva(pd.read_excel(ruta, skiprows=fila))


# --- Libro IVA --------------------------------------------------------------------


def test_libro_iva_de_compras(xubio, sesion, tmp_path):
    xubio.por_pagina = 2  # obliga a recorrer páginas
    xubio.compra()
    xubio.compra(tipo=3, numeroDocumento="A-00003-00000011")
    xubio.compra(numeroDocumento="C-00001-00000012", importetotal=500.0,
                 transaccionProductoItems=[{"importe": 500.0, "iva": 0, "total": 500.0}])
    xubio.compra(
        numeroDocumento="A-00003-00000013", importetotal=1240.0,
        transaccionPercepcionItems=[{"percepcionImpuesto": {"ID": 32}, "importe": 20.0}, {"percepcionImpuesto": {"ID": 31}, "importe": 10.0}],
    )
    # La fecha del comprobante es de octubre, pero la fiscal es de noviembre: entra.
    xubio.compra(numeroDocumento="A-00003-00000014", fecha="2026-10-28")
    xubio.compra(numeroDocumento="A-00003-00000015", fechaFiscal="2026-12-01")

    r = sesion.descargar("Acme", "01/11/2026", "30/11/2026", False, True, str(tmp_path))

    assert [x.split("IVA ")[-1] for x in r.archivos] == ["COMPRAS - Acme - 01-11-2026 al 30-11-2026.xlsx"]
    t = libro(r.archivos[0])
    t = t[t["Comprobante"].notna()].set_index("Comprobante")
    assert len(t) == 5 and "A-00003-00000015" not in t.index
    factura = t.loc["A-00003-00000010"]
    assert (factura["Fecha"], factura["Tipo"], factura["CUIT"], factura["Condición IVA"]) == (
        "05/11/2026", "Factura", "30-71234567-8", "Responsable Inscripto")
    assert (factura["Neto gravado 21%"], factura["IVA 21%"], factura["Total"]) == (1000, 210, 1210)
    assert (t.loc["A-00003-00000011", "Tipo"], t.loc["A-00003-00000011", "Total"]) == ("Nota Crédito", -1210)
    assert t.loc["C-00001-00000012", "No gravado exento"] == 500
    assert (t.loc["A-00003-00000013", "Percepción IIBB"], t.loc["A-00003-00000013", "Percepción IVA"]) == (20, 10)


def test_iva_como_alicuota_y_moneda_extranjera(xubio, sesion, tmp_path):
    xubio.compra(transaccionProductoItems=[{"importe": 1000.0, "iva": 21, "total": 1210.0}])
    xubio.compra(numeroDocumento="A-00003-00000011", cotizacion=1000, importeMonPrincipal=1210000.0)
    t = libro(sesion.descargar("Acme", "01/11/2026", "30/11/2026", False, True, str(tmp_path)).archivos[0]).set_index("Comprobante")
    assert t.loc["A-00003-00000010", "IVA 21%"] == 210
    assert (t.loc["A-00003-00000011", "IVA 21%"], t.loc["A-00003-00000011", "Total"]) == (210000, 1210000)


def test_sin_registros_no_deja_archivo(sesion, tmp_path):
    r = sesion.descargar("Acme", "01/11/2026", "30/11/2026", True, True, str(tmp_path))
    assert r.sin_datos and not r.archivos and not list(tmp_path.iterdir())


def test_si_falla_un_libro_sigue_con_el_otro(xubio, sesion, tmp_path):
    xubio.compra()
    xubio.fallas[("GET", "/v2/comprobanteVentaBean")] = [500] * 3
    r = sesion.descargar("Acme", "01/11/2026", "30/11/2026", True, True, str(tmp_path))
    assert len(r.archivos) == 1
    assert [e["detalle"]["tipo"] for e in r.errores] == ["Ventas"]


# --- credencial -------------------------------------------------------------------


def test_la_credencial_de_otra_empresa_no_se_usa(xubio, sesion, tmp_path):
    xubio.cuit, xubio.empresa = "30-99999999-9", "OTRA SA"
    with pytest.raises(EmpresaNoEncontrada, match="OTRA SA"):
        sesion.descargar("Acme", "01/11/2026", "30/11/2026", True, True, str(tmp_path))
    with pytest.raises(EmpresaNoEncontrada):
        sesion.cargar("Compras", leer_csv_arca(csv({})))
    assert not xubio.creados


def test_secreto_incorrecto(xubio):
    with pytest.raises(LoginError) as e:
        SesionXubio("Acme", "20222222223", CLIENT_ID, "otro-secreto").verificar_empresa()
    assert "otro-secreto" not in str(e.value)


def test_token_vencido_se_renueva(xubio, sesion):
    sesion.verificar_empresa()
    xubio.vencidos.add("t1")
    assert sesion.verificar_empresa() == "Acme"
    assert xubio.tokens == 2


# --- subir ------------------------------------------------------------------------


def test_sube_el_csv_de_arca_y_no_repite(xubio, sesion):
    xubio.compra(transaccionProductoItems=[{"producto": {"ID": 52}, "importe": 1000.0, "iva": 210.0, "total": 1210.0}])
    datos = csv({}, {"Tipo de Comprobante": "3", "Número Desde": "21"}, {"Punto de Venta": "3", "Número Desde": "10"})

    resultados, avisos = sesion.cargar("Compras", leer_csv_arca(datos))

    assert [r.estado for r in resultados] == ["creado", "creado", "ya_estaba"]
    assert not avisos
    factura, nota = (d for _, d in xubio.creados)
    assert (factura["tipo"], factura["numeroDocumento"], factura["proveedor"], factura["fechaFiscal"]) == (
        1, "A-00004-00000020", {"ID": 7}, "2026-11-05")
    item = factura["transaccionProductoItems"][0]
    assert (item["producto"], item["importe"], item["iva"], item["total"]) == ({"ID": 52}, 1000, 210, 1210)
    assert (nota["tipo"], nota["importetotal"]) == (3, 1210)

    resultados, _ = sesion.cargar("Compras", leer_csv_arca(datos))
    assert [r.estado for r in resultados] == ["ya_estaba"] * 3
    assert len(xubio.creados) == 2


def recibidos(*filas: dict) -> bytes:
    """Como lo baja ARCA en «Recibidos»: con el emisor y también el CUIT del receptor (la propia empresa)."""
    lineas = csv(*filas).decode().splitlines()
    salida = []
    for n, linea in enumerate(lineas):
        c = linea.split(";")
        if n == 0:
            c = [x.replace("Receptor", "Emisor") for x in c]
        corte = 9
        propio = ['"Tipo Doc. Receptor"', '"Nro. Doc. Receptor"'] if n == 0 else ["80", "20222222223"]
        salida.append(";".join([*c[:corte], *propio, *c[corte:]]))
    return ("\n".join(salida) + "\n").encode()


def test_en_recibidos_el_proveedor_es_el_emisor(xubio, sesion):
    """Con el CUIT del receptor, la factura quedaba con la propia empresa como proveedor."""
    xubio.compra()
    xubio.proveedores.append({"proveedorid": 70, "nombre": "Acme", "cuit": "20-22222222-3"})
    c, = leer_csv_arca(recibidos({}))
    assert (c.documento, c.nombre, c.total) == ("30712345678", "PROVEEDOR UNO SA", 1210)
    resultados, _ = sesion.cargar("Compras", [c])
    assert resultados[0].estado == "creado" and xubio.creados[0][1]["proveedor"] == {"ID": 7}


def test_la_propia_empresa_nunca_es_el_proveedor(xubio, sesion):
    xubio.compra(numeroDocumento="A-00004-00000020", proveedor={"ID": 70})
    xubio.proveedores.append({"proveedorid": 70, "nombre": "Acme", "cuit": "20-22222222-3"})
    resultados, _ = sesion.cargar("Compras", leer_csv_arca(csv({}, {"Número Desde": "21", "Nro. Doc. Receptor": "20222222223"})))
    assert "cambiale el proveedor" in resultados[0].mensaje and "propia empresa" in resultados[1].mensaje
    assert not xubio.creados


@pytest.mark.parametrize("ficha, estado", [("ACME", "error"), ("Fantasía", "creado"), ("Proveedor Uno S.A.", "creado")])
def test_controla_el_nombre_de_la_ficha(xubio, sesion, ficha, estado):
    """Una ficha con el CUIT del proveedor y el nombre de la propia empresa dejaba la factura con ese nombre."""
    xubio.compra()
    xubio.proveedores[0]["nombre"] = ficha
    resultados, avisos = sesion.cargar("Compras", leer_csv_arca(csv({})))
    assert resultados[0].estado == estado and bool(xubio.creados) == (estado == "creado")
    assert ("corregile el nombre" in resultados[0].mensaje) == (ficha == "ACME")
    assert any("Revisá que sea el mismo" in a for a in avisos) == (ficha == "Fantasía")


def test_solo_dice_cargado_si_lo_encuentra_en_xubio(xubio, sesion, monkeypatch):
    xubio.compra()
    monkeypatch.setattr(xubio, "_crear", lambda camino, datos: {})  # contesta bien, pero no guarda nada
    resultados, _ = sesion.cargar("Compras", leer_csv_arca(csv({})))
    assert resultados[0].estado == "dudoso" and "no aparece" in resultados[0].mensaje


def test_proveedor_nuevo_se_crea_y_se_avisa(xubio, sesion):
    xubio.compra()
    fila = {"Tipo de Comprobante": "11", "Nro. Doc. Receptor": "20333333334", "Denominación Receptor": "NUEVO",
            "IVA 21%": "", "Imp. Neto Gravado IVA 21%": "", "Total IVA": "", "Imp. Total": "500,00"}
    resultados, avisos = sesion.cargar("Compras", leer_csv_arca(csv(fila)))
    assert [r.estado for r in resultados] == ["creado"]
    camino, alta = xubio.creados[0]
    assert (camino, alta["cuit"], alta["categoriaFiscal"]) == ("/ProveedorBean", "20-33333333-4", {"ID": 2})
    assert xubio.creados[1][1]["transaccionProductoItems"][0]["total"] == 500
    assert any("Se creó el proveedor" in a for a in avisos) and any("más usado de la empresa" in a for a in avisos)


@pytest.mark.parametrize("fila, motivo", [
    ({"Tipo de Comprobante": "83"}, "tiques"),
    ({"Moneda": "DOL", "Tipo Cambio": "1000"}, "moneda extranjera"),
    ({"Tipo de Comprobante": "777"}, "777"),
    ({"Imp. Total": "9999,00"}, "no suman el total"),
])
def test_lo_que_la_api_no_acepta_no_se_manda(xubio, sesion, fila, motivo):
    resultados, _ = sesion.cargar("Compras", leer_csv_arca(csv(fila)))
    assert resultados[0].estado == "error" and motivo in resultados[0].mensaje
    assert not xubio.creados


def test_si_se_corta_al_guardar_se_busca_y_no_se_repite(xubio, sesion):
    xubio.compra()
    xubio.fallas[("POST", "/comprobanteCompraBean")] = [-1]
    resultados, _ = sesion.cargar("Compras", leer_csv_arca(csv({})))
    assert [r.estado for r in resultados] == ["creado"]
    assert len(xubio.creados) == 1


def test_error_al_guardar_queda_dudoso_y_corta(xubio, sesion):
    xubio.compra()
    xubio.fallas[("POST", "/comprobanteCompraBean")] = [500]
    resultados, _ = sesion.cargar("Compras", leer_csv_arca(csv({}, {"Número Desde": "21"})))
    assert [r.estado for r in resultados] == ["dudoso", "error"]
    assert not xubio.creados


@pytest.mark.parametrize("ocultos", [{"transaccionProductoItems", "deposito"}, {"transaccionProductoItems", "proveedor", "numeroDocumento", "tipo"}])
def test_el_listado_de_xubio_viene_sin_el_detalle(xubio, sesion, ocultos):
    """El Xubio real lista los comprobantes sin sus productos: hay que abrirlos."""
    xubio.compra(transaccionProductoItems=[{"producto": {"ID": 52}, "importe": 1000.0, "iva": 210.0, "total": 1210.0}], deposito={"ID": 5})
    xubio.ocultos = ocultos
    resultados, avisos = sesion.cargar("Compras", leer_csv_arca(csv({}, {"Punto de Venta": "3", "Número Desde": "10"})))
    assert [r.estado for r in resultados] == ["creado", "ya_estaba"] and not avisos
    (_, d), = xubio.creados
    assert d["transaccionProductoItems"][0]["producto"] == {"ID": 52} and d["deposito"] == {"ID": 5}


VENTA = {"Tipo de Comprobante": "6", "Nro. Doc. Receptor": "0", "Tipo Doc. Receptor": "99", "Denominación Receptor": "",
         "Cód. Autorización": "76000000000001"}


def test_venta_a_consumidor_final(xubio, sesion):
    xubio.ventas.append({"transaccionid": 1, "tipo": 1, "fecha": "2026-11-01", "numeroDocumento": "B-00004-00000001",
                         "cliente": {"ID": 9}, "importetotal": 1, "transaccionProductoItems": [{"producto": {"ID": 53}}]})
    resultados, _ = sesion.cargar("Ventas", leer_csv_arca(csv(VENTA)))
    assert [r.estado for r in resultados] == ["creado"]
    _, d = xubio.creados[0]
    assert (d["cliente"], d["puntoVenta"], d["numeroDocumento"], d["CAE"]) == ({"ID": 9}, {"ID": 81}, "B-00004-00000020", "76000000000001")
    assert not any("solicitarCAE" in p or "facturar" in p for p in xubio.pedidos)


def test_venta_con_numeracion_automatica_no_se_manda(xubio, sesion):
    xubio.numeracion_automatica = True
    xubio.ventas.append({"transaccionid": 1, "tipo": 1, "fecha": "2026-11-01", "numeroDocumento": "B-00004-00000001",
                         "cliente": {"ID": 9}, "importetotal": 1, "transaccionProductoItems": [{"producto": {"ID": 53}}]})
    resultados, _ = sesion.cargar("Ventas", leer_csv_arca(csv(VENTA)))
    assert "numeración automática" in resultados[0].mensaje
    assert not xubio.creados


def _lectura(**encabezado) -> Lectura:
    return Lectura(
        archivo="factura.pdf", tipo="comprobante",
        encabezado={"tipo": "001 - Factura A", "numero": "00004-00000020", "fecha": "05/11/2026", "emisor": "PROVEEDOR UNO SA", **encabezado},
        items=[Item(descripcion="Cajas", cantidad=3, precio=333.33, importe=1000.0, alicuota=21.0)],
        totales={"neto_gravado": 1000.0, "iva": 210.0, "total": 1240.0},
        tributos=[Tributo(descripcion="Ingresos Brutos Buenos Aires (Percepción)", importe=30.0)],
    )


def test_sube_el_xls_del_conversor(xubio, sesion):
    xubio.compra()
    xls = excel_importacion(_lectura(), "Compras", Extras(productos=["Fletes"]), "PROVEEDOR UNO SA")
    resultados, _ = sesion.cargar("Compras", leer_xls(xls, "Compras"))
    assert [(r.estado, r.mensaje) for r in resultados] == [("creado", "")]
    _, d = xubio.creados[0]
    assert d["transaccionProductoItems"][0]["producto"] == {"ID": 52}
    assert d["transaccionProductoItems"][0]["iva"] == 210
    assert d["transaccionPercepcionItems"] == [{"percepcionImpuesto": {"ID": 32}, "descripcion": "", "importe": 30}]
    assert d["importetotal"] == 1240


def test_xls_con_producto_desconocido_no_se_manda(xubio, sesion):
    xls = excel_importacion(_lectura(), "Compras", Extras(productos=["No existe"]), "PROVEEDOR UNO SA")
    resultados, _ = sesion.cargar("Compras", leer_xls(xls, "Compras"))
    assert "No existe" in resultados[0].mensaje and not xubio.creados


# --- por la página ------------------------------------------------------------------


@pytest.fixture
def con_credencial(cliente_demo, xubio):
    r = cliente_demo.put("/api/clientes/Acme", json={"xubio": {"client_id": CLIENT_ID, "secret_id": SECRETO}})
    assert r.status_code == 200, r.text
    return cliente_demo


def test_la_credencial_se_guarda_cifrada_y_no_vuelve(con_credencial, entorno):
    from backend.app.core import config

    c = con_credencial.get("/api/clientes/Acme").json()
    assert c["xubio"] == {"client_id": CLIENT_ID, "tiene_secreto": True}
    assert c["faltantes"] == []
    en_disco = json.loads(config.CONFIG_PATH.read_text(encoding="utf-8"))["clientes"]["Acme"]["xubio"]
    assert SECRETO not in json.dumps(en_disco) and "tiene_secreto" not in en_disco
    # Editar otra cosa no la borra; otro Client ID deja sin efecto el secreto viejo.
    con_credencial.put("/api/clientes/Acme", json={"arca": {"cuit_login": "20111111112"}})
    assert con_credencial.get("/api/clientes/Acme").json()["xubio"]["tiene_secreto"]
    con_credencial.put("/api/clientes/Acme", json={"xubio": {"client_id": "otro"}})
    assert not con_credencial.get("/api/clientes/Acme").json()["xubio"]["tiene_secreto"]


def test_probar_la_credencial(con_credencial, xubio):
    assert con_credencial.post("/api/clientes/Acme/xubio/probar").json() == {"empresa": "Acme"}
    xubio.cuit = "30-99999999-9"
    r = con_credencial.post("/api/clientes/Acme/xubio/probar")
    assert r.status_code == 502 and "otra empresa" in r.json()["detail"]["mensaje"]


def test_subir_desde_la_pagina(con_credencial, xubio):
    xubio.compra()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("comprobantes_consulta_csv_recibidos.csv", csv({}))
    cuerpo = {"cliente": "Acme", "operacion": "Compras", "zip": base64.b64encode(buffer.getvalue()).decode(),
              "original": True, "nombre": "comprobantes_consulta_csv_recibidos.zip"}
    r = con_credencial.post("/api/convertir-aux/xubio", json=cuerpo).json()
    assert (r["importado"], r["mensaje"]) == (True, "1 comprobante cargado.")
    r = con_credencial.post("/api/convertir-aux/xubio", json=cuerpo).json()
    assert (r["importado"], r["mensaje"]) == (True, "1 ya estaba en Xubio.")


def test_traer_productos(con_credencial):
    r = con_credencial.post("/api/a-excel/xubio/productos", json={"cliente": "Acme"}).json()
    assert [p["nombre"] for p in r["Compras"]] == ["Mercaderías", "Fletes"]
    assert r["Proveedores"] == [{"nombre": "PROVEEDOR UNO SA", "cuit": "30712345678"}]


def test_sin_credencial_no_arranca_el_control(cliente_demo):
    cliente_demo.put("/api/clientes/Acme", json={"xubio": {"client_id": "otro"}})
    r = cliente_demo.post("/api/ejecuciones", json={"clientes": ["Acme"], "desde": "01/11/2026", "hasta": "30/11/2026"})
    assert r.status_code == 422 and "Client ID" in r.text


def test_si_la_credencial_falta_solo_en_uno_los_demas_corren(con_credencial, monkeypatch):
    from backend.app.services import ejecuciones

    monkeypatch.setattr(ejecuciones, "_arrancar", lambda *a, **k: None)
    arca = {"cuit_login": "20111111112", "clave": "x", "cuit_representado": "20222222223"}
    con_credencial.post("/api/clientes", json={"nombre": "Sin API", "arca": arca})
    r = con_credencial.post("/api/ejecuciones", json={"clientes": ["Acme", "Sin API"], "desde": "01/11/2026", "hasta": "30/11/2026"})
    assert r.status_code == 201, r.text
    with ejecuciones._lock:
        ejecuciones._ejecuciones.pop(r.json()["id"])
        ejecuciones._orden.remove(r.json()["id"])
