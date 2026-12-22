"""Maestros de Xubio por CUIT del cliente (XubioMaestrosService)."""

import json

import pytest

from backend.app.services.maestros_xubio import (
    MaestroXubio,
    XubioMaestrosService,
    como_listas,
    desde_bot,
    limpiar_cuit,
)


class _Clientes:
    """Lo mínimo de ClientesRepository: el CUIT de cada empresa."""

    def __init__(self, cuits: dict[str, str]):
        self.cuits = cuits

    def obtener_publico(self, nombre):
        return {"arca": {"cuit_representado": self.cuits[nombre]}} if nombre in self.cuits else None


def test_limpiar_cuit():
    assert limpiar_cuit("30-71080988-3") == "30710809883"
    assert limpiar_cuit("3071080988") == "" and limpiar_cuit(None) == ""


def test_guardar_y_obtener_por_cuit(tmp_path):
    s = XubioMaestrosService(tmp_path)
    s.guardar("30-71080988-3", {
        "razonSocialCliente": "PICCININI y ASOCIADOS S.A.",
        "proveedores": {"30-71767626-9": "ABATE GROUP  S. R. L.", "123": "CUIT inválido", "30678774495": ""},
        "productos": ["Equipos de Computacion 10,5", " Equipos de Computacion 10,5 ", ""],
        "percepciones": ["Percepción IIBB Buenos Aires"],
    })
    datos = json.loads((tmp_path / "xubio_maestros.json").read_text(encoding="utf-8"))
    assert list(datos) == ["30710809883"]
    m = s.obtener("30710809883")
    assert m.proveedores == {"30717676269": "ABATE GROUP  S. R. L."}  # el nombre tal cual, con sus espacios
    assert m.productos == ["Equipos de Computacion 10,5"]
    assert s.obtener("20111111112") == MaestroXubio()
    with pytest.raises(ValueError):
        s.guardar("123", {})


def test_migra_lo_traido_por_nombre(tmp_path):
    (tmp_path / "xubio_productos.json").write_text(json.dumps({
        "PICCININI y ASOCIADOS S.A.": {"Compras": [{"nombre": "COMBUSTIBLE", "codigo": ""}], "Ventas": [{"nombre": "Honorarios", "codigo": "1"}],
                                       "actualizado": "2026-12-01T14:50:27"},
    }), encoding="utf-8")
    s = XubioMaestrosService(tmp_path)
    m = s.del_cliente("PICCININI y ASOCIADOS S.A.", _Clientes({"PICCININI y ASOCIADOS S.A.": "30-71080988-3"}))
    assert (m.razonSocialCliente, m.productos, m.productosVentas, m.actualizado) == (
        "PICCININI y ASOCIADOS S.A.", ["COMBUSTIBLE"], ["Honorarios"], "2026-12-01T14:50:27")
    assert not (tmp_path / "xubio_productos.json").exists()
    assert (tmp_path / "xubio_productos.json.migrado").exists()


def test_no_archiva_si_falta_el_cuit_de_alguna_empresa(tmp_path):
    (tmp_path / "xubio_productos.json").write_text(json.dumps({"Sin CUIT SA": {"Compras": []}}), encoding="utf-8")
    s = XubioMaestrosService(tmp_path)
    assert s.del_cliente("Sin CUIT SA", _Clientes({})) == MaestroXubio()
    assert (tmp_path / "xubio_productos.json").exists()


def test_del_bot_y_como_listas():
    m = desde_bot("ACME", {"Compras": [{"nombre": "A"}], "Ventas": [], "Proveedores": [{"nombre": "Prov", "cuit": "30710809883"}],
                           "Percepciones": [{"nombre": "Percepción IIBB Buenos Aires"}]})
    assert m.proveedores == {"30710809883": "Prov"}
    listas = como_listas(m)
    assert listas["Compras"] == [{"nombre": "A", "codigo": ""}]
    assert listas["Proveedores"] == [{"nombre": "Prov", "cuit": "30710809883"}]
    assert listas["Percepciones"] == [{"nombre": "Percepción IIBB Buenos Aires"}]


def test_endpoints_del_maestro(cliente_demo):
    r = cliente_demo.put("/api/xubio/maestros/20-22222222-3", json={"productos": ["Honorarios"], "proveedores": {"30710809883": "Prov SA"}})
    assert r.status_code == 200, r.text
    assert cliente_demo.get("/api/xubio/maestros/20222222223").json()["productos"] == ["Honorarios"]
    # El Conversor lo ve por el nombre de la empresa (Acme tiene ese CUIT en Clientes).
    listas = cliente_demo.get("/api/a-excel/xubio/productos", params={"cliente": "Acme"}).json()
    assert listas["Compras"] == [{"nombre": "Honorarios", "codigo": ""}]
    assert listas["Proveedores"] == [{"nombre": "Prov SA", "cuit": "30710809883"}]
    assert cliente_demo.get("/api/xubio/maestros/123").status_code == 422
