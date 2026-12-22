"""Comprobantes con total 0: no son hallazgo y en el Excel quedan «Ok»."""

from __future__ import annotations

from pathlib import Path

import openpyxl
import pandas as pd
import pytest

from backend.app.auditor import procesar_cruce

from .test_auditor import COLUMNAS_ARCA
from .test_letra_distinta import COLUMNAS_XUBIO


def _arca(path: Path, filas: list[tuple[int, str, float]]) -> None:
    """(número, cuit, total) con punto de venta 2."""
    datos = [{
        "Fecha": "07/04/2026", "Tipo": "11 - Factura C", "Punto de Venta": 2,
        "Número Desde": numero, "Número Hasta": numero, "Denominación Emisor": "PROVEEDOR",
        "Nro. Doc. Emisor": cuit, "CUIT Emisor": cuit, "Condición IVA": "Monotributista",
        "Neto Gravado 21%": 0, "IVA 21%": 0, "Neto gravado total": 0, "Total IVA": 0,
        "Otros Tributos": 0, "Imp. Total": total, "Tipo Cambio": 1,
    } for numero, cuit, total in filas]
    pd.DataFrame(datos, columns=COLUMNAS_ARCA).to_excel(path, index=False, startrow=1)


def _xubio(path: Path, filas: list[tuple[str, str, float]]) -> None:
    datos = []
    for comprobante, cuit, total in filas:
        fila = {c: None for c in COLUMNAS_XUBIO}
        fila.update({
            "Fecha": "07/04/2026", "Tipo": "Factura", "Comprobante": comprobante,
            "Proveedor": "PROVEEDOR", "CUIT": cuit, "Condición IVA": "Monotributista",
            "No gravado exento": total, "Total": total,
        })
        datos.append(fila)
    pd.DataFrame(datos, columns=COLUMNAS_XUBIO).to_excel(path, index=False)


def test_total_cero_no_es_hallazgo_y_queda_ok(tmp_path: Path):
    arca, xubio = tmp_path / "arca.xlsx", tmp_path / "xubio.xlsx"
    _arca(arca, [
        (6, "23473905639", 1000),   # está en los dos lados
        (7, "23473905639", 0),      # solo en ARCA, total 0
        (8, "23473905639", 500),    # solo en ARCA: sí es hallazgo
    ])
    _xubio(xubio, [
        ("C-0002-00000006", "23-47390563-9", 1000),
        ("C-0002-00000050", "23-47390563-9", 0),  # solo en Xubio, total 0
    ])
    errores: list[dict] = []
    salida = procesar_cruce(
        "PICCININI", "Compras", "01/04/2026", "30/04/2026", str(tmp_path),
        ruta_arca_manual=str(arca), ruta_xubio_manual=str(xubio),
        log=lambda _: None, avisar_errores=errores.extend,
    )
    por_tipo = {e["tipo"]: e for e in errores}
    # Solo el de 500 falta; los de total 0 no aparecen en ningún lado.
    assert set(por_tipo) == {"faltante_en_xubio"}
    comprobantes = [
        next(c["valor"] for c in f["fila"] if c["columna"] == "Comprobante")
        for f in por_tipo["faltante_en_xubio"]["comprobantes"]
    ]
    assert comprobantes == ["C-00002-00000008"]

    ws = openpyxl.load_workbook(salida)["Libro Iva"]
    titulos = {str(c.value).strip().lower(): c.column for c in ws[1] if c.value}
    c_comp, c_est = titulos["comprobante"], titulos["estado conciliación"]
    estados = {ws.cell(f, c_comp).value: ws.cell(f, c_est).value for f in range(2, ws.max_row + 1)}
    # El de ARCA con total 0 no se agrega como faltante ni va a la hoja que se sube a Xubio.
    assert "C-00002-00000007" not in estados
    from backend.app.auditor.csv_arca import filas_para_mostrar

    assert [f["comprobante"] for f in filas_para_mostrar(salida)["Compras"]] == ["C-00002-00000008"]
    # La fila de Xubio con total 0 conserva la fórmula «Ok» (no se pisa con un motivo).
    assert str(estados["C-00002-00000050"]).startswith("=IF(")


def test_descargas_de_la_app_no_pisan_archivos(tmp_path: Path):
    """App de escritorio: varias descargas seguidas a la misma carpeta no se pisan."""
    desktop = pytest.importorskip("desktop")  # no está en la rama de la web

    (tmp_path / "a.xlsx").write_text("x")
    (tmp_path / "a (2).xlsx").write_text("x")
    assert desktop._ruta_libre(str(tmp_path), "a.xlsx") == str(tmp_path / "a (3).xlsx")
    assert desktop._ruta_libre(str(tmp_path), "b.xlsx") == str(tmp_path / "b.xlsx")
    js = desktop._js_aviso_descarga('x "1".xlsx', r"C:\D\x.xlsx", True)
    assert js.endswith(r'("x \"1\".xlsx", "C:\\D\\x.xlsx", true, 0)')


def test_la_pantalla_no_muestra_faltantes_con_total_cero():
    """Los AUX viejos todavía los tienen en la hoja: la pantalla los saca igual."""
    from backend.app.api.routes.web import _sin_total_cero

    filas = [{"comprobante": "B-1", "total": 0.0}, {"comprobante": "B-2", "total": 10.0}, {"comprobante": "B-3", "total": None}]
    assert [f["comprobante"] for f in _sin_total_cero(filas)] == ["B-2", "B-3"]
