"""El auxiliar FO 04-01 del estudio, ya cargado con los datos del control.

Sale de la plantilla original en blanco (`plantillas/auxiliar-en-blanco.xlsx`), con su
formato y sus fórmulas en amarillo. Dos hojas: «Mis comprobantes» (ARCA, datos desde la
fila 7) y «Xubio» (Libro IVA, desde la fila 6). Se llenan con las mismas filas que
cruzó el control; las columnas amarillas quedan como fórmulas, para revisar o seguir
cargando a mano.
"""

from __future__ import annotations

from copy import copy
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook
from openpyxl.formula.translate import Translator

from ..core.archivos_excel import guardar_excel
from ..core.controles import limpiar_nombre, mes_anio
from .cruce_fo import ALICUOTAS_LIBRO_PROPIO, COLUMNAS_LIBRO_IVA, _norm_titulo, _numero, _solo_digitos

PREFIJO = "Auxiliar FO 04-01 - "
PLANTILLA = Path(__file__).with_name("plantillas") / "auxiliar-en-blanco.xlsx"
HOJA_ARCA, HOJA_LIBRO = "Mis comprobantes", "Xubio"
PRIMERA = {HOJA_ARCA: 7, HOJA_LIBRO: 6}
FILAS = 1000  # las que trae la plantilla con fórmulas

# La plantilla es la de Compras: en Ventas la otra parte es el cliente.
_TITULOS_VENTAS = {
    HOJA_ARCA: {"G6": "Tipo Doc. Receptor", "H6": "Nro. Doc. Receptor", "I6": "Denominación Receptor"},
    HOJA_LIBRO: {"D5": "Cliente"},
}

# Columnas A a P de «Mis comprobantes»: cómo se llaman en lo que baja ARCA (la bajada
# de hoy y la de antes, que es la de la plantilla).
_ARCA = (
    ("Fecha",), ("Tipo",), ("Punto de Venta",), ("Número Desde",), ("Número Hasta",), ("Cód. Autorización",),
    ("Tipo Doc. {parte}",), ("Nro. Doc. {parte}",), ("Denominación {parte}",), ("Tipo Cambio",), ("Moneda",),
    ("Neto Gravado Total", "Imp. Neto Gravado"), ("Neto No Gravado", "Imp. Neto No Gravado"),
    ("Op. Exentas", "Imp. Op. Exentas"), ("Total IVA", "IVA"), ("Imp. Total",),
)
_ARCA_NUMEROS = {2, 3, 4, 5, 9, 11, 12, 13, 14, 15}
# El Libro IVA del sistema del cliente (MATERIALES) nombra distinto algunas columnas.
_ALIAS_LIBRO = {"Proveedor": ("Cliente",), "Percepción IVA": ("Perc. IVA",), "Percepción IIBB": ("Perc. IIBB",)}


def nombre_auxiliar(operacion: str, fecha_desde: str, cliente: str) -> str:
    return f"{PREFIJO}{operacion} - {mes_anio(fecha_desde)} - {limpiar_nombre(cliente).rstrip('. ')}.xlsx"


def _buscar(df: pd.DataFrame, *titulos: str):
    """La columna de `df` con alguno de esos títulos (o nada)."""
    por_titulo = {_norm_titulo(c): c for c in reversed(list(df.columns))}
    return next((por_titulo[_norm_titulo(t)] for t in titulos if _norm_titulo(t) in por_titulo), None)


def _celda(valor, numero: bool = False):
    if valor is None or pd.isna(valor):
        return None
    if numero:
        n = _numero(valor)
        if n is not None:
            return int(n) if float(n).is_integer() else n
    texto = str(valor).strip()
    return texto or None


def _cuit_con_guiones(valor) -> str | None:
    """La fórmula de la clave espera «30-71507330-3»."""
    d = _solo_digitos(valor)
    return f"{d[:2]}-{d[2:10]}-{d[10]}" if len(d) == 11 else _celda(valor)


def _filas_arca(df: pd.DataFrame, operacion: str) -> list[list]:
    parte = "Receptor" if operacion == "Ventas" else "Emisor"
    columnas = [_buscar(df, *(t.format(parte=parte) for t in titulos)) for titulos in _ARCA]
    return [
        [
            None if c is None
            # El CUIT va como número: con guiones la clave no coincidiría con la de Xubio.
            else _celda(_solo_digitos(f[c]), True) if i == 7
            else _celda(f[c], i in _ARCA_NUMEROS)
            for i, c in enumerate(columnas)
        ]
        for f in df.to_dict("records")
    ]


def _filas_libro(df: pd.DataFrame) -> list[list]:
    if "ImpNeto" in df.columns:
        # El libro propio trae un solo neto: el de cada alícuota sale de su IVA y lo
        # que queda es del 21%.
        df = df.copy()
        resto = df["ImpNeto"].map(lambda v: _numero(v) or 0.0)
        for iva, alicuota in ALICUOTAS_LIBRO_PROPIO.items():
            if iva != "IVA 21%" and iva in df.columns:
                neto = df[iva].map(lambda v, a=alicuota: round((_numero(v) or 0.0) / a, 2))
                df[iva.replace("IVA", "Neto gravado")] = neto
                resto = resto - neto
        df["Neto gravado 21%"] = resto.round(2)
    columnas = [_buscar(df, t, *_ALIAS_LIBRO.get(t, ())) for t in COLUMNAS_LIBRO_IVA]
    filas = []
    for f in df.to_dict("records"):
        fila = [None if c is None else _celda(f[c], i > 5) for i, c in enumerate(columnas)]
        if columnas[4] is not None:
            fila[4] = _cuit_con_guiones(f[columnas[4]])
        filas.append(fila)
    return filas


def _ampliar(wb, filas: int) -> None:
    """Más comprobantes que las filas de la plantilla: se agregan con su formato y
    fórmulas, y los rangos pasan a incluirlas."""
    for hoja, primera in PRIMERA.items():
        ws, ultima = wb[hoja], primera + FILAS - 1
        for r in range(ultima + 1, primera + filas):
            for base in ws[ultima]:
                nueva = ws.cell(r, base.column)
                nueva._style = copy(base._style)
                if isinstance(base.value, str) and base.value.startswith("="):
                    nueva.value = Translator(base.value, origin=base.coordinate).translate_formula(nueva.coordinate)
    for hoja, primera in PRIMERA.items():
        # En «Mis comprobantes» las fórmulas buscan en «Xubio», y al revés.
        otra = PRIMERA[HOJA_LIBRO if hoja == HOJA_ARCA else HOJA_ARCA]
        for fila in wb[hoja].iter_rows(min_row=primera):
            for c in fila:
                if isinstance(c.value, str) and c.value.startswith("="):
                    c.value = c.value.replace(f"${otra + FILAS - 1},", f"${otra + filas - 1},")


def _titulo_arca(ruta, operacion: str) -> str:
    """«Mis Comprobantes Recibidos - CUIT 30…»: la primera fila de lo que baja ARCA."""
    try:
        titulo = str(pd.read_excel(ruta, header=None, nrows=1).iat[0, 0] or "").strip()
    except Exception:
        titulo = ""
    if titulo.lower().startswith("mis comprobantes"):
        return titulo
    return f"Mis Comprobantes {'Emitidos' if operacion == 'Ventas' else 'Recibidos'}"


def crear_auxiliar(ruta: Path | str, operacion: str, datos: dict) -> Path:
    """Deja en `ruta` el FO 04-01 de «Compras» o «Ventas» con los datos que cruzó el
    control (lo que entrega `procesar_cruce` en `avisar_datos`)."""
    wb = load_workbook(PLANTILLA)
    if operacion == "Ventas":
        for hoja, titulos in _TITULOS_VENTAS.items():
            for celda, titulo in titulos.items():
                wb[hoja][celda] = titulo
    wb[HOJA_ARCA]["A5"] = _titulo_arca(datos["ruta_arca"], operacion)

    tablas = {HOJA_ARCA: _filas_arca(datos["arca"], operacion), HOJA_LIBRO: _filas_libro(datos["xubio"])}
    filas = max(len(t) for t in tablas.values())
    if filas > FILAS:
        _ampliar(wb, filas)
    for hoja, tabla in tablas.items():
        for r, fila in enumerate(tabla, start=PRIMERA[hoja]):
            for c, valor in enumerate(fila, start=1):
                if valor is not None:
                    wb[hoja].cell(r, c).value = valor
    return guardar_excel(wb, ruta)
