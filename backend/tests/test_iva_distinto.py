"""Mismo total y otro IVA: sale como hallazgo en la pantalla, igual que el azul del Excel."""

from __future__ import annotations

import pandas as pd

from backend.app.auditor.cruce_fo import diagnosticar


def _diagnostico(iva_xubio: float, total_xubio: float = 121000.0, tipo_cambio: float = 1.0) -> dict:
    arca = pd.DataFrame({
        "Fecha": ["08/10/2026"], "Tipo": ["1 - Factura A"], "Clave_Py": ["A-00019-00099717"],
        "Tipo Cambio": [tipo_cambio], "Nro. Doc. Emisor": ["30537781323"], "Denominación Emisor": ["PROVEEDOR"],
        "Neto Gravado Total": [100000.0 / tipo_cambio], "Total IVA": [21000.0 / tipo_cambio], "Imp. Total": [121000.0 / tipo_cambio],
    })
    xubio = pd.DataFrame({
        "Fecha": ["08/10/2026"], "Tipo": ["Factura"], "Comprobante": ["A-00019-00099717"], "CUIT": ["30-53778132-3"],
        "Proveedor": ["PROVEEDOR"], "IVA 21%": [iva_xubio], "IVA 10,5%": [0.0], "Total": [total_xubio],
    })
    vacio = pd.DataFrame()
    errores = diagnosticar(
        "Compras", arca, xubio, vacio, vacio, [], "Nro. Doc. Emisor", "Denominación Emisor", "Fecha", "Imp. Total",
    )
    return {e["tipo"]: e for e in errores}


def test_mismo_total_con_otro_iva():
    e = _diagnostico(10500.0)["iva_distinto"]
    assert (e["gravedad"], e["total"], e["a_corregir"]) == ("corregir", 2, 1)
    iva = {c["origen"]: {x["columna"]: x["valor"] for x in c["fila"]}["Total IVA"] for c in e["comprobantes"]}
    assert iva == {"arca": 21000.0, "xubio": 10500.0}


def test_en_dolares_compara_en_pesos():
    assert "iva_distinto" not in _diagnostico(21000.0, tipo_cambio=1000.0)
    e = _diagnostico(10500.0, tipo_cambio=1000.0)["iva_distinto"]
    assert {x["columna"]: x["valor"] for x in e["comprobantes"][0]["fila"]}["Total IVA"] == 21000.0


def test_el_redondeo_y_el_importe_distinto_no_son_iva_distinto():
    assert "iva_distinto" not in _diagnostico(21000.5)
    errores = _diagnostico(10500.0, total_xubio=110500.0)
    assert "importe_distinto" in errores and "iva_distinto" not in errores
