"""Qué es un error y qué es un aviso en el cruce ARCA / Xubio.

Error (rojo): algo quedó mal cargado en Xubio — letra, tipo, CUIT, importe o
repetido. Aviso: un comprobante que está de un solo lado (falta cargarlo o hay
que preguntar). Acá se prueban los dos errores que antes pasaban como faltantes
o no se informaban: CUIT distinto e importe distinto.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from backend.app.auditor import procesar_cruce

from .test_auditor import COLUMNAS_ARCA, COLUMNAS_XUBIO


def _arca(path: Path, filas: list[dict]) -> None:
    datos = []
    for f in filas:
        datos.append({
            "Fecha": "07/04/2026", "Tipo": f.get("tipo", "11 - Factura C"), "Punto de Venta": 2,
            "Número Desde": f.get("numero", 6), "Número Hasta": f.get("numero", 6),
            "Denominación Emisor": f.get("nombre", "PROVEEDOR"),
            "Nro. Doc. Emisor": f["cuit"], "CUIT Emisor": f["cuit"],
            "Condición IVA": "Monotributista", "Neto Gravado 21%": 0, "IVA 21%": 0,
            "Neto gravado total": 0, "Total IVA": 0, "Otros Tributos": 0,
            "Imp. Total": f.get("total", 1000), "Tipo Cambio": f.get("tc", 1),
        })
    pd.DataFrame(datos, columns=COLUMNAS_ARCA).to_excel(path, index=False, startrow=1)


def _xubio(path: Path, filas: list[dict]) -> None:
    datos = []
    for f in filas:
        fila = {c: None for c in COLUMNAS_XUBIO}
        total = f.get("total", 1000)
        fila.update({
            "Fecha": "07/04/2026", "Tipo": f.get("tipo", "Factura"),
            "Comprobante": f.get("comprobante", "C-0002-00000006"),
            "Proveedor": f.get("nombre", "PROVEEDOR"), "CUIT": f["cuit"],
            "Condición IVA": "Monotributista", "No gravado exento": total, "Total": total,
        })
        datos.append(fila)
    pd.DataFrame(datos, columns=COLUMNAS_XUBIO).to_excel(path, index=False)


def _errores(tmp_path: Path, arca, xubio, operacion="Compras") -> dict[str, dict]:
    ra, rx = tmp_path / "arca.xlsx", tmp_path / "xubio.xlsx"
    _arca(ra, arca)
    _xubio(rx, xubio)
    errores: list[dict] = []
    procesar_cruce(
        "PICCININI", operacion, "01/04/2026", "30/04/2026", str(tmp_path),
        ruta_arca_manual=str(ra), ruta_xubio_manual=str(rx),
        log=lambda _: None, avisar_errores=errores.extend,
    )
    return {e["tipo"]: e for e in errores}


def test_mismo_importe_no_es_error(tmp_path: Path):
    errores = _errores(tmp_path, [{"cuit": "27479591992"}], [{"cuit": "27-47959199-2"}])
    assert errores == {}


def test_importe_distinto_es_error(tmp_path: Path):
    errores = _errores(tmp_path, [{"cuit": "27479591992", "total": 1000}], [{"cuit": "27-47959199-2", "total": 1100}])
    e = errores["importe_distinto"]
    assert e["gravedad"] == "corregir"
    assert e["a_corregir"] == 1
    assert [c["origen"] for c in e["comprobantes"]] == ["arca", "xubio"]
    # No es un faltante: el comprobante está en los dos lados.
    assert "faltante_en_xubio" not in errores and "faltante_en_arca" not in errores


def test_diferencia_de_centavos_no_es_error(tmp_path: Path):
    errores = _errores(tmp_path, [{"cuit": "27479591992", "total": 1000}], [{"cuit": "27-47959199-2", "total": 1000.4}])
    assert "importe_distinto" not in errores


def test_factura_en_dolares_se_compara_en_pesos(tmp_path: Path):
    errores = _errores(
        tmp_path,
        [{"cuit": "27479591992", "total": 100, "tc": 1000}],
        [{"cuit": "27-47959199-2", "total": 100000}],
    )
    assert "importe_distinto" not in errores


def test_nota_de_credito_compara_sin_signo(tmp_path: Path):
    errores = _errores(
        tmp_path,
        [{"cuit": "27479591992", "tipo": "13 - Nota de Crédito C", "total": 500}],
        [{"cuit": "27-47959199-2", "tipo": "Nota de Crédito", "total": -500}],
    )
    assert "importe_distinto" not in errores


def test_cuit_distinto_es_error_y_no_dos_faltantes(tmp_path: Path):
    errores = _errores(tmp_path, [{"cuit": "27479591992"}], [{"cuit": "27-94206263-5"}])
    e = errores["cuit_distinto"]
    assert e["gravedad"] == "corregir"
    assert e["a_corregir"] == 1
    assert "faltante_en_xubio" not in errores and "faltante_en_arca" not in errores


def test_otro_proveedor_con_otro_importe_siguen_siendo_faltantes(tmp_path: Path):
    errores = _errores(
        tmp_path,
        [{"cuit": "27479591992", "total": 1000}],
        [{"cuit": "27-94206263-5", "total": 7777}],
    )
    assert "cuit_distinto" not in errores
    assert errores["faltante_en_xubio"]["a_corregir"] == 1
    assert errores["faltante_en_arca"]["a_corregir"] == 1


def test_faltantes_cuentan_solo_los_que_hay_que_tocar(tmp_path: Path):
    # Un tique en Xubio es normal (ARCA no lo informa): no cuenta para «a revisar».
    errores = _errores(
        tmp_path,
        [{"cuit": "27479591992"}],
        [
            {"cuit": "27-47959199-2"},
            {"cuit": "30-67791583-4", "tipo": "Tique", "comprobante": "A-0006-00034327"},
            {"cuit": "30-71839989-7", "comprobante": "A-0006-00000001", "total": 5445},
        ],
    )
    e = errores["faltante_en_arca"]
    assert e["total"] == 2
    assert e["a_corregir"] == 1


def test_faltante_trae_las_columnas_de_arca_para_el_mail(tmp_path: Path):
    # «Consultar al cliente» arma la tabla con las columnas de «Mis Comprobantes».
    errores = _errores(
        tmp_path,
        [{"cuit": "27479591992", "total": 1210, "numero": 400205}],
        [{"cuit": "27-94206263-5", "total": 7777}],
    )
    item = errores["faltante_en_xubio"]["comprobantes"][0]
    mail = {c["columna"]: c["valor"] for c in item["mail"]}
    assert list(mail) == [
        "Fecha", "Tipo", "Punto de Venta", "Número Desde", "Cód. Autorización",
        "Tipo Doc. Emisor", "Nro. Doc. Emisor", "Denominación Emisor",
        "Imp. Neto Gravado", "Imp. Op. Exentas", "IVA", "IVA 21%", "Imp. Total",
    ]
    assert str(mail["Número Desde"]) == "400205"
    assert float(mail["Imp. Total"]) == 1210
    assert mail["Denominación Emisor"] == "PROVEEDOR"


def test_libro_xubio_sin_registros_no_es_error(tmp_path: Path):
    # Xubio dijo «Sin registros» y no bajó archivo: se cruza contra un libro vacío.
    ra = tmp_path / "arca.xlsx"
    _arca(ra, [{"cuit": "27479591992", "total": 1210}])
    errores: list[dict] = []
    salida = procesar_cruce(
        "PICCININI", "Compras", "01/04/2026", "30/04/2026", str(tmp_path),
        ruta_arca_manual=str(ra), ruta_xubio_manual=str(tmp_path / "no-existe.xlsx"),
        log=lambda _: None, avisar_errores=errores.extend, libro_xubio_vacio=True,
    )
    assert Path(salida).exists()
    # ARCA tiene uno y Xubio ninguno: es el aviso de siempre, no un archivo faltante.
    assert [e["tipo"] for e in errores] == ["xubio_vacio"]
    # La empresa ya estaba confirmada: el aviso manda a cargarlos, no a revisar el nombre.
    (vacio,) = errores
    assert vacio["titulo"] == "Xubio no tiene nada cargado en el Libro IVA Compras"
    assert "ARCA tiene 1." in vacio["detalle"] and "llamarse igual" not in vacio["detalle"]
    assert vacio["acciones"] == ["Subir a Xubio"]


def test_libro_propio_vacio_no_habla_de_xubio():
    from backend.app.auditor.cruce_fo import _XUBIO_VACIO_DETALLE, sin_xubio

    aviso = sin_xubio({
        "titulo": "Xubio no tiene nada cargado en el Libro IVA Compras",
        "detalle": f"ARCA tiene 3. {_XUBIO_VACIO_DETALLE}",
        "acciones": ["Subir a Xubio"],
    })
    assert "Xubio" not in str(aviso)
    assert aviso["titulo"] == "No hay nada cargado en el Libro IVA Compras"


def test_sin_libro_xubio_y_sin_aviso_sigue_siendo_error(tmp_path: Path):
    import pytest

    from backend.app.core.errors import ArchivoNoEncontrado

    ra = tmp_path / "arca.xlsx"
    _arca(ra, [{"cuit": "27479591992"}])
    with pytest.raises(ArchivoNoEncontrado):
        procesar_cruce(
            "PICCININI", "Compras", "01/04/2026", "30/04/2026", str(tmp_path),
            ruta_arca_manual=str(ra), ruta_xubio_manual=str(tmp_path / "no-existe.xlsx"),
            log=lambda _: None,
        )


def test_sin_comprobantes_en_ningun_lado_arma_el_control(tmp_path: Path):
    """ARCA devolvió 0 comprobantes y Xubio no tiene libro: el control se arma vacío."""
    ra = tmp_path / "arca.xlsx"
    _arca(ra, [])
    salida = procesar_cruce(
        "PICCININI", "Ventas", "01/09/2026", "30/09/2026", str(tmp_path),
        ruta_arca_manual=str(ra), ruta_xubio_manual=str(tmp_path / "no-existe.xlsx"),
        log=lambda _: None, avisar_errores=lambda _: None, libro_xubio_vacio=True,
    )
    assert Path(salida).exists()
