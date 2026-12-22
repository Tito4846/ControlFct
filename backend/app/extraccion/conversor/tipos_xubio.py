"""Tipo de comprobante de Xubio: las 9 opciones literales de la columna TIPO.

Al leer, sale del código fiscal (ARCA) o del texto; si no se reconoce, «Factura».
Se guarda en ``encabezado["tipo_xubio"]``, aparte de ``encabezado["tipo"]`` (el código
de ARCA con su letra, «001 - Factura A»), que sigue sirviendo para la letra del número
y para saber si discrimina IVA.
"""

from __future__ import annotations

import re

TIPOS_XUBIO = (
    "Factura",
    "Nota de Débito",
    "Nota de Crédito",
    "Otros Comprobantes",
    "Recibo",
    "Tique",
    "Extracto Bancario",
    "Despacho de Importación",
    "Liquidación",
)
FACTURA, NOTA_DEBITO, NOTA_CREDITO, OTROS, RECIBO, TIQUE, EXTRACTO, DESPACHO, LIQUIDACION = TIPOS_XUBIO

# Código fiscal (ARCA) -> tipo de Xubio. Facturas de crédito electrónica MiPyME (201…213)
# con su factura, débito o crédito.
_POR_CODIGO = {
    **dict.fromkeys((1, 6, 11, 51, 201, 206, 211, 81, 82, 111), FACTURA),
    83: TIQUE,
    **dict.fromkeys((2, 7, 12, 52, 115, 116, 202, 207, 212), NOTA_DEBITO),
    **dict.fromkeys((3, 8, 13, 53, 112, 113, 114, 203, 208, 213), NOTA_CREDITO),
    **dict.fromkeys((4, 9, 15), RECIBO),
    **dict.fromkeys((60, 61, 63, 64), LIQUIDACION),
    **dict.fromkeys((39, 40, 99), OTROS),
}

# Los que, sin IVA discriminado, van con la columna IVA vacía y sin exigir alícuotas.
SIN_IVA_SI_NO_DISCRIMINA = (TIQUE, EXTRACTO, RECIBO)


def _norm(texto: str) -> str:
    import unicodedata

    t = unicodedata.normalize("NFD", (texto or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def tipo_xubio_de(tipo_arca: str = "", texto: str = "") -> str:
    """El tipo de Xubio para el código fiscal leído («001 - Factura A» -> «Factura»).
    Despachos y extractos bancarios no tienen código: salen del texto. Si no se sabe, «Factura»."""
    if m := re.match(r"\s*(\d+)", tipo_arca or ""):
        if (codigo := int(m.group(1))) in _POR_CODIGO:
            return _POR_CODIGO[codigo]
    t = _norm(f"{tipo_arca}\n{texto}")
    if re.search(r"\bdespacho\b|\bdeclaracion de importacion\b|\baduana\b", t):
        return DESPACHO
    if re.search(r"\bextracto bancario\b|\bresumen de cuenta\b", t):
        return EXTRACTO
    nombre = _norm(tipo_arca)
    for patron, tipo in ((r"nota de credito", NOTA_CREDITO), (r"nota de debito", NOTA_DEBITO), (r"\brecibo\b", RECIBO),
                         (r"\bliquidacion\b", LIQUIDACION), (r"\btique\b(?! factura)|\bticket\b(?! factura)", TIQUE)):
        if re.search(patron, nombre):
            return tipo
    return FACTURA


def tipo_xubio(lectura) -> str:
    """El elegido en la pantalla (si es uno de los 9) o, si no, el que sale de lo leído."""
    elegido = (lectura.encabezado.get("tipo_xubio") or "").strip()
    return elegido if elegido in TIPOS_XUBIO else tipo_xubio_de(lectura.encabezado.get("tipo", ""), lectura.texto)
