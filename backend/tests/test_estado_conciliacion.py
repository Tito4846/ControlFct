"""Lo que salió al revisar un control real de MATERIALES: facturas que coinciden y
decían «Faltante en ARCA», notas de crédito sin su etiqueta, facturas cargadas con
otro número y partidas de meses anteriores. Datos inventados."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
from openpyxl import Workbook

from backend.app.auditor.cruce_fo import procesar_cruce
from backend.app.core.vista_archivo import vista

from .test_libro_propio import TITULOS_ARCA, TITULOS_LIBRO, _fila_arca, _hoja


def _libro(fecha, tipo, comp, cuit, nombre, neto, iva, total):
    return [fecha, tipo, comp, nombre, "RI", cuit, neto, 0, iva, 0, 0, 0, 0, 0, 0, 0, 0, total]


def _cruzar(tmp_path: Path, arca: list, libro: list):
    wa, wl = Workbook(), Workbook()
    wa.active.append(["Mis Comprobantes Recibidos - CUIT 30709250538"])
    wa.active.append(TITULOS_ARCA)
    for f in arca:
        wa.active.append(f)
    wl.active.append(TITULOS_LIBRO)
    for f in libro:
        wl.active.append(f)
    wa.save(tmp_path / "arca.xlsx")
    wl.save(tmp_path / "libro.xlsx")
    errores: list[dict] = []
    salida = procesar_cruce(
        "MATERIALES SAN FERNANDO S.A.", "Compras", "01/11/2026", "24/11/2026", str(tmp_path),
        ruta_arca_manual=str(tmp_path / "arca.xlsx"), ruta_xubio_manual=str(tmp_path / "libro.xlsx"),
        log=lambda m: None, avisar_errores=errores.extend,
    )
    hoja = _hoja(vista(Path(salida)), "Libro Iva")
    cab = hoja["filas"][0]
    estados = {
        f[cab.index("Comprobante")]: f[cab.index("ESTADO CONCILIACIÓN")]
        for f in hoja["filas"][1:] if len(f) >= len(cab)
    }
    return {e["tipo"]: e for e in errores}, estados


@pytest.mark.parametrize(
    ("iva_libro", "total_libro", "estado"),
    [
        (21000, 121000, "Ok"),
        (21000, 121000.03, "Ok (redondeo)"),
        (21008, 121000, "Ok (redondeo)"),  # centavos de dólar por el tipo de cambio
        (21500, 121000, "IVA distinto"),
        (21000, 121013, "Importe distinto"),
    ],
)
def test_si_esta_en_arca_nunca_dice_faltante(tmp_path, iva_libro, total_libro, estado):
    _, estados = _cruzar(
        tmp_path,
        [_fila_arca("03/11/2026", "1 - Factura A", 3, 10, 30111111118, "UNO SA", 100000, 21000, 121000)],
        [_libro(datetime(2026, 11, 3), "FC", "A0003-00000010", "30-11111111-8", "UNO SA", 100000, iva_libro, total_libro)],
    )
    assert estados["A-00003-00000010"] == estado


def test_las_notas_que_faltan_llevan_la_misma_etiqueta_que_las_facturas(tmp_path):
    _, estados = _cruzar(
        tmp_path,
        [
            _fila_arca("03/11/2026", "1 - Factura A", 3, 10, 30111111118, "UNO SA", 1000, 210, 1210),
            _fila_arca("03/11/2026", "3 - Nota de Crédito A", 3, 11, 30111111118, "UNO SA", 500, 105, 605),
            _fila_arca("03/11/2026", "2 - Nota de Débito A", 3, 12, 30111111118, "UNO SA", 300, 63, 363),
        ],
        [_libro(datetime(2026, 11, 3), "FC", "A0009-00000001", "30-99999999-0", "OTRO SA", 100, 21, 121)],
    )
    assert {estados[f"A-00003-000000{n}"] for n in (10, 11, 12)} == {"No está en el Libro IVA"}


def test_cargada_con_otro_numero_no_son_dos_faltantes(tmp_path):
    errores, estados = _cruzar(
        tmp_path,
        [_fila_arca("11/11/2026", "1 - Factura A", 15287, 699, 30111111118, "UNO SA", 1000, 210, 1210)],
        [_libro(datetime(2026, 11, 11), "FC", "A5287-00000699", "30-11111111-8", "UNO SA", 1000, 210, 1210)],
    )
    e = errores["numero_distinto"]
    assert e["a_corregir"] == 1 and [c["origen"] for c in e["comprobantes"]] == ["arca", "xubio"]
    assert "Xubio" not in e["titulo"] + e["detalle"]
    assert "faltante_en_xubio" not in errores and "faltante_en_arca" not in errores
    assert estados["A-05287-00000699"] == "Número distinto: en ARCA es A-15287-00000699"
    assert estados["A-15287-00000699"].startswith("Número distinto: ya está en el Libro IVA")


@pytest.mark.parametrize("caso", ["dos iguales", "fecha lejana"])
def test_si_no_se_sabe_cual_es_siguen_como_faltantes(tmp_path, caso):
    arca = [_fila_arca("20/11/2026", "1 - Factura A", 3, 10, 30111111118, "UNO SA", 1000, 210, 1210)]
    dia = 20
    if caso == "dos iguales":
        arca.append(_fila_arca("20/11/2026", "1 - Factura A", 3, 11, 30111111118, "UNO SA", 1000, 210, 1210))
    else:
        dia = 2
    errores, _ = _cruzar(
        tmp_path, arca,
        [_libro(datetime(2026, 11, dia), "FC", "A0003-00000099", "30-11111111-8", "UNO SA", 1000, 210, 1210)],
    )
    assert "numero_distinto" not in errores
    assert errores["faltante_en_xubio"]["a_corregir"] == len(arca)
    assert errores["faltante_en_arca"]["a_corregir"] == 1


def test_avisa_cuantas_son_de_antes_del_periodo(tmp_path):
    errores, _ = _cruzar(
        tmp_path,
        [_fila_arca("03/11/2026", "1 - Factura A", 3, 10, 30111111118, "UNO SA", 1000, 210, 1210)],
        [
            _libro(datetime(2026, 10, 8), "FC", "A0003-00000001", "30-22222222-9", "DOS SA", 100, 21, 121),
            _libro(datetime(2026, 11, 5), "FC", "A0003-00000002", "30-22222222-9", "DOS SA", 200, 42, 242),
        ],
    )
    e = errores["faltante_en_arca"]
    assert e["a_corregir"] == 2
    assert "1 tiene fecha anterior al 01/11/2026" in e["detalle"]


def test_columnas_que_no_suman_sin_falsas_alarmas_en_b_y_c(tmp_path):
    def con(fila, **valores):
        for titulo, v in valores.items():
            fila[TITULOS_ARCA.index(titulo.replace("_", " "))] = v
        return fila

    errores, _ = _cruzar(
        tmp_path,
        [
            # B y C con percepción: ARCA no discrimina el resto, es normal.
            con(_fila_arca("03/11/2026", "6 - Factura B", 3, 10, 30111111118, "UNO SA", 0, 0, 1000), Otros_Tributos=20),
            con(_fila_arca("03/11/2026", "11 - Factura C", 3, 11, 30111111118, "UNO SA", 0, 0, 1000), Otros_Tributos=20),
            # A: suma de menos y suma de más.
            _fila_arca("03/11/2026", "1 - Factura A", 3, 12, 30111111118, "UNO SA", 1000, 210, 1300),
            _fila_arca("03/11/2026", "1 - Factura A", 3, 13, 30111111118, "AGUA SA", 1000, 270, 700),
        ],
        [_libro(datetime(2026, 11, 3), "FC", "A0009-00000001", "30-99999999-0", "OTRO SA", 100, 21, 121)],
    )
    e = errores["total_no_cierra"]
    assert e["total"] == 2
    assert "En 1 las columnas suman más que el total" in e["detalle"]
