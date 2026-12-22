"""Compras a Xubio: IVA en pesos, exento, punto de venta, letra/tipo, tributos y la
revisión previa contra los maestros de Xubio."""

from backend.app.extraccion.conversor.datos import Item, Lectura
from backend.app.extraccion.conversor.exportar import _numero_xubio, filas_compras
from backend.app.extraccion.conversor.revision_xubio import revisar

IVA, EXENOGRAV, PRODUCTO, PRECIO, IMPORTE = 16, 17, 10, 14, 15


def _factura(tipo="001 - Factura A", numero="00003-00000123", items=None, **totales):
    return Lectura(
        tipo="comprobante", archivo="f.pdf",
        encabezado={"emisor": "Proveedor SA", "emisor_cuit": "30-71080988-3", "tipo": tipo, "numero": numero, "fecha": "07/08/2026"},
        items=items if items is not None else [Item(descripcion="Servicio", cantidad=1, precio=83974.74, importe=83974.74, alicuota=21.0)],
        totales=totales,
    )


MAESTRO = {
    "Compras": [{"nombre": "Servicios Profesionales"}, {"nombre": "COMBUSTIBLE"}],
    "Proveedores": [{"nombre": "PROVEEDOR S.A. (Xubio)", "cuit": "30710809883"}],
    "Percepciones": [{"nombre": "Percepción IIBB Buenos Aires"}],
}


def test_iva_en_pesos_no_en_porcentaje():
    filas = filas_compras(_factura())
    assert filas[1][IVA] == 17634.70  # 21 % de 83.974,74


def test_iva_por_alicuota_y_ajuste_al_iva_de_la_factura():
    items = [Item(descripcion="A", cantidad=1, precio=100.0, importe=100.0, alicuota=21.0),
             Item(descripcion="B", cantidad=1, precio=33.33, importe=33.33, alicuota=10.5)]
    filas = filas_compras(_factura(items=items, iva=24.51))
    assert [f[IVA] for f in filas[1:3]] == [21.01, 3.5]  # 3,4997 -> 3,50; el centavo de diferencia, a la fila más grande


def test_factura_c_sin_iva_y_exento_en_exenograv():
    items = [Item(descripcion="Honorarios", cantidad=1, precio=1000.0, importe=1000.0, alicuota=21.0)]
    filas = filas_compras(_factura(tipo="011 - Factura C", items=items))
    assert filas[1][IVA] is None
    assert filas[0][3] == "C-00003-00000123"
    # Factura A con una parte exenta en los totales: va en EXENOGRAV, sin IVA.
    filas = filas_compras(_factura(exento=500.0))
    assert filas[1][EXENOGRAV] == 500.0 and filas[1][IVA] == 17634.70


def test_exento_que_ya_esta_en_el_detalle_no_se_cuenta_dos_veces():
    items = [Item(descripcion="Gravado", cantidad=1, precio=100.0, importe=100.0, alicuota=21.0),
             Item(descripcion="Exento", cantidad=1, precio=50.0, importe=50.0, alicuota=0.0)]
    filas = filas_compras(_factura(items=items, exento=50.0))
    assert filas[2][IVA] is None and all(f[EXENOGRAV] is None for f in filas[1:])


def test_tributos_en_filas_aparte():
    filas = filas_compras(_factura(percepcion_iibb=6717.98, impuestos_internos=90.54))
    tributos = [f for f in filas if f[PRODUCTO] in ("Impuestos Internos", "Ingresos Brutos Buenos Aires (Percepción)")]
    assert len(tributos) == 2
    for f in tributos:
        assert f[0] == 1 and f[13] == 1 and f[IMPORTE] and f[PRECIO] is None and f[IVA] is None and f[EXENOGRAV] is None


def test_punto_de_venta_en_cero_sale_00001_y_se_avisa():
    l = _factura(numero="00000-00000123")
    assert _numero_xubio(l) == "A-00001-00000123"
    titulos = [v.titulo for v in revisar(l, "Compras", None, MAESTRO)["verificaciones"]]
    assert "Punto de venta en 0" in titulos


def test_letra_que_no_coincide_con_el_tipo():
    l = _factura(tipo="006 - Factura A")  # el código 6 es Factura B
    errores = [v for v in revisar(l, "Compras", None, MAESTRO)["verificaciones"] if v.nivel == "error"]
    assert any(v.titulo == "Letra y tipo no coinciden" for v in errores)
    assert _numero_xubio(l).startswith("B-")  # manda el código de ARCA


def test_revision_contra_los_maestros():
    from backend.app.extraccion.conversor.exportar import Extras

    l = _factura(percepcion_iibb=10.0, impuestos_internos=5.0)
    r = revisar(l, "Compras", Extras(productos=["servicios profesionales"]), MAESTRO)
    assert r["proveedor"] == "PROVEEDOR S.A. (Xubio)"
    por_titulo = {v.titulo: v for v in r["verificaciones"]}
    # El producto escrito distinto: no está, y se sugiere el nombre exacto.
    assert por_titulo["Producto no está en Xubio"].opciones == ["Servicios Profesionales"]
    # Los tributos sin renglón salen con el catálogo: la percepción con el nombre del cliente,
    # los internos con el estándar (el cliente no tiene uno propio). Los dos son válidos.
    assert [f[10] for f in filas_compras(l, None, "", ["Percepción IIBB Buenos Aires"])[2:]] == [
        "Impuestos Internos", "Percepción IIBB Buenos Aires"]
    assert "Concepto de tributo no válido" not in por_titulo
    assert "Letra y tipo no coinciden" not in por_titulo
    # Con el nombre exacto, el producto pasa; el proveedor va con el nombre de Xubio.
    r = revisar(l, "Compras", Extras(productos=["Servicios Profesionales"]), MAESTRO)
    assert "Producto no está en Xubio" not in {v.titulo for v in r["verificaciones"]}
    assert filas_compras(l, None, r["proveedor"])[0][1] == "PROVEEDOR S.A. (Xubio)"


def test_sin_maestros_avisa_que_no_se_pudo_revisar():
    r = revisar(_factura(percepcion_iibb=10.0), "Compras", None, {})
    titulos = {v.titulo: v.nivel for v in r["verificaciones"]}
    assert titulos["Proveedores sin revisar"] == titulos["Productos sin revisar"] == titulos["Tributos con nombres estándar"] == "aviso"


def test_tributo_con_concepto_que_no_es_de_xubio_bloquea():
    from backend.app.extraccion.conversor.datos import Tributo

    l = _factura()
    l.tributos = [Tributo(descripcion="Tasa municipal", importe=5.0), Tributo(descripcion="Percepción IIBB Buenos Aires", importe=3.0)]
    errores = [v for v in revisar(l, "Compras", None, MAESTRO)["verificaciones"] if v.titulo == "Concepto de tributo no válido"]
    assert len(errores) == 1 and "Tasa municipal" in errores[0].mensaje and errores[0].nivel == "error"


def test_proveedor_que_no_esta():
    maestro = {**MAESTRO, "Proveedores": [{"nombre": "Otro", "cuit": "20111111112"}]}
    titulos = [v.titulo for v in revisar(_factura(), "Compras", None, maestro)["verificaciones"]]
    assert "Proveedor no está en Xubio" in titulos


def test_endpoint_revisar(cliente_demo, monkeypatch):
    from backend.app.services import productos_xubio

    monkeypatch.setattr(productos_xubio, "guardados", lambda c, clientes: MAESTRO)
    l = _factura()
    r = cliente_demo.post("/api/a-excel/xubio/revisar", json={
        "lectura": l.model_dump(), "operacion": "Compras", "empresa": "X", "extras": {"productos": ["Nada"]}})
    assert r.status_code == 200
    assert r.json()["proveedor"] == "PROVEEDOR S.A. (Xubio)"
    assert any(v["titulo"] == "Producto no está en Xubio" for v in r.json()["verificaciones"])
