"""Rubro del emisor: la actividad impresa en la factura → etiqueta comercial."""

from backend.app.extraccion.conversor import rubro
from backend.app.extraccion.conversor.datos import Lectura


def test_actividad_con_rotulo():
    texto = "ACME S.A.\nCUIT: 30-71080988-3\nActividad: 474010 - Venta al por menor de equipos de informática\nInicio de actividades: 01/01/2020"
    assert rubro.actividad_del_texto(texto) == "474010 - Venta al por menor de equipos de informática"


def test_codigo_suelto():
    assert rubro.actividad_del_texto("Factura A\n492290 - Transporte automotor de cargas n.c.p.\n") == "492290 - Transporte automotor de cargas n.c.p"


def test_inicio_de_actividades_no_es_la_actividad():
    assert rubro.actividad_del_texto("Inicio de Actividades: 01/03/2015\nIngresos Brutos: 901-123456-7") == ""


def test_limpiar_respuesta():
    assert rubro._limpiar('"Transporte y logística de cargas."\n') == "Transporte y logística de cargas"
    assert rubro._limpiar("Salida: Servicios contables y asesoría fiscal") == "Servicios contables y asesoría fiscal"


def test_completar_rubro(monkeypatch):
    monkeypatch.setattr(rubro, "etiqueta", lambda a: "Venta de equipamiento informático")
    lectura = Lectura(tipo="comprobante", texto="Actividad: 474010 - Venta al por menor de equipos")
    rubro.completar_rubro(lectura)
    assert lectura.encabezado["rubro"] == "Venta de equipamiento informático"
    assert lectura.encabezado["actividad"].startswith("474010")


def test_sin_actividad_impresa_se_deduce_del_emisor_y_el_detalle(monkeypatch):
    from backend.app.extraccion.conversor.datos import Item

    pedidos = []
    monkeypatch.setattr(rubro, "etiqueta", lambda a: pedidos.append(a) or "Venta de combustibles")
    lectura = Lectura(tipo="comprobante", texto="Factura B\nTotal 1.210,00", encabezado={"emisor": "YPF S.A."},
                      items=[Item(descripcion="Nafta Infinia")])
    rubro.completar_rubro(lectura)
    assert lectura.encabezado["rubro"] == "Venta de combustibles"
    assert "actividad" not in lectura.encabezado  # no estaba impresa
    assert "YPF S.A." in pedidos[0] and "Nafta Infinia" in pedidos[0]


def test_sin_datos_no_inventa(monkeypatch):
    monkeypatch.setattr(rubro, "_preguntar", lambda p: "no debería usarse")
    lectura = Lectura(tipo="comprobante", texto="Total 1.210,00")
    rubro.completar_rubro(lectura)
    assert "rubro" not in lectura.encabezado


LISTA = ["COMBUSTIBLE", "Combustible al 27%", "Gastos de asesoramiento", "Producto al 21% (PROD21)"]


def test_elegir_producto_de_la_lista(monkeypatch):
    pedidos = []
    monkeypatch.setattr(rubro, "_preguntar", lambda p: pedidos.append(p) or "combustible al 27%")
    assert rubro.elegir_producto("Venta de combustibles", ["Nafta Infinia"], [27.0], LISTA) == "Combustible al 27%"
    assert "Nafta Infinia" in pedidos[0] and "- Gastos de asesoramiento" in pedidos[0] and "27 %" in pedidos[0]


def test_elegir_producto_fuera_de_la_lista_no_vale(monkeypatch):
    monkeypatch.setattr(rubro, "_preguntar", lambda p: "Nafta premium")
    assert rubro.elegir_producto("Venta de combustibles", ["Nafta"], [21.0], LISTA) == ""
    assert rubro.elegir_producto("", [], [], LISTA) == ""
    assert rubro.elegir_producto("Venta de combustibles", ["Nafta"], [], []) == ""


def test_endpoint_elegir_producto(cliente_demo, monkeypatch):
    monkeypatch.setattr(rubro, "_preguntar", lambda p: "Gastos de asesoramiento")
    r = cliente_demo.post("/api/a-excel/xubio/elegir-producto", json={
        "rubro": "Servicios contables y asesoría fiscal", "descripciones": ["Honorarios mayo"], "alicuotas": [21], "lista": LISTA})
    assert r.status_code == 200 and r.json() == {"producto": "Gastos de asesoramiento"}
