"""El texto de un PDF digital tal como se ve: renglón por renglón, de arriba abajo y
de izquierda a derecha, solo con las páginas del ORIGINAL.

pdfium entrega el texto en el orden en que se dibujó, que en muchas facturas no es
el visual: los rótulos por un lado y los importes por otro («IVA INSCRIPTO 10.50 %»
lejos de su «$ 60.721,15»). Acá se arma de nuevo con la posición de cada tramo.
Algunos sistemas dibujan cada texto varias veces encima (negrita simulada): se deja
una sola copia.
"""

from __future__ import annotations

import re

# Copias de la misma factura en el mismo PDF.
_COPIA = re.compile(r"\b(?:DUPLICADO|TRIPLICADO|CUADRUPLICADO)\b", re.IGNORECASE)
# Páginas que no son la factura: anexos (la orden de trabajo, un remito…).
_ANEXO = re.compile(r"^\s*(?:orden\s+de\s+trabajo|remito\b|anexo\b)", re.IGNORECASE)
# Desde acá, en la misma página, solo hay talones de pago (Galeno: «RECIBIDO DE:», «2 - ENTE RECAUDADOR»).
_TALON = re.compile(r"\brecibido\s+de\s*:|\bente\s+recaudador\b", re.IGNORECASE)
# Código de barras de ARCA: CUIT (11) + tipo (2-3) + punto de venta (4-5) + CAE (14) + vto. CAE (8) + verificador.
_BARRAS = re.compile(r"(?<!\d)(\d{11})(\d{2,3})(\d{4,5})(\d{14})(20\d{6})(\d)(?!\d)")


def _tramos(tp) -> list[tuple[str, float, float, float, float]]:
    """Los tramos de texto en el orden del PDF (cortados donde pdfium pone salto de
    línea), con su recuadro (izq., abajo, der., arriba); sin repetidos en el mismo lugar."""
    tramos: list[tuple[str, float, float, float, float]] = []
    texto: list[str] = []
    caja: tuple[float, float, float, float] | None = None

    def cerrar() -> None:
        nonlocal texto, caja
        t = "".join(texto).strip()
        if t and caja:
            tramos.append((t, *caja))
        texto, caja = [], None

    anterior: tuple[float, float, float, float] | None = None
    for i in range(tp.count_chars()):
        ch = tp.get_text_range(i, 1)
        if ch in ("\r", "\n", ""):
            cerrar()
            anterior = None
            continue
        if ch.isspace():
            texto.append(ch)
            continue
        l, b, r, t = tp.get_charbox(i, loose=True)
        # Un salto (hacia atrás, a otro renglón o muy a la derecha) es otro tramo aunque
        # pdfium no ponga salto de línea: «30710809883» y «PICCININI…» con el rótulo en el medio.
        if anterior is not None:
            alto = max(t - b, anterior[3] - anterior[1], 1.0)
            if l < anterior[0] - 1 or abs((b + t) - (anterior[1] + anterior[3])) / 2 > alto * 0.6 or l - anterior[2] > alto * 2.5:
                cerrar()
        texto.append(ch)
        anterior = (l, b, r, t)
        caja = (l, b, r, t) if caja is None else (min(caja[0], l), min(caja[1], b), max(caja[2], r), max(caja[3], t))
    cerrar()
    return tramos


def renglones(tramos: list[tuple[str, float, float, float, float]]) -> str:
    """Los tramos agrupados en renglones (los que comparten la altura), cada renglón
    de izquierda a derecha; un hueco grande entre tramos queda como tres espacios. El
    mismo texto dibujado encima de sí mismo (negrita simulada) queda una vez."""
    unicos: list[tuple[str, float, float, float, float]] = []
    for tr in tramos:
        if not any(tr[0] == u[0] and abs(tr[1] - u[1]) < 3 and abs(tr[2] - u[2]) < 3 for u in unicos):
            unicos.append(tr)
    ordenados = sorted(unicos, key=lambda x: (-(x[2] + x[4]) / 2, x[1]))
    grupos: list[list] = []  # [centro, alto, tramos]
    for tr in ordenados:
        centro, alto = (tr[2] + tr[4]) / 2, max(tr[4] - tr[2], 1.0)
        for g in grupos:
            if abs(g[0] - centro) <= min(g[1], alto) * 0.5:
                g[2].append(tr)
                break
        else:
            grupos.append([centro, alto, [tr]])
    grupos.sort(key=lambda g: -g[0])
    salida = []
    for _, alto, trs in grupos:
        trs.sort(key=lambda x: x[1])
        linea = trs[0][0]
        for prev, cur in zip(trs, trs[1:]):
            linea += ("   " if cur[1] - prev[3] > alto else " ") + cur[0]
        salida.append(linea)
    return "\n".join(salida)


def texto_de_pagina(pagina) -> str:
    """El texto de una página de pypdfium2, en orden visual."""
    tp = pagina.get_textpage()
    try:
        return renglones(_tramos(tp))
    finally:
        tp.close()


def _encabezado(texto: str, lineas: int = 4) -> str:
    return "\n".join(texto.strip().splitlines()[:lineas])


def paginas_del_original(paginas: list[str]) -> tuple[list[str], list[str]]:
    """Solo las páginas del comprobante ORIGINAL: sin las copias (DUPLICADO,
    TRIPLICADO…), sin anexos (orden de trabajo, remito) y sin los talones de pago
    del pie. Devuelve (páginas, avisos)."""
    avisos: list[str] = []
    salida: list[str] = []
    copias = anexos = 0
    for n, texto in enumerate(paginas):
        cabeza = _encabezado(texto)
        if n and _COPIA.search(cabeza):
            copias += 1
            continue
        if n and _ANEXO.search(cabeza):
            anexos += 1
            continue
        lineas = texto.splitlines()
        corte = next((i for i, l in enumerate(lineas) if _TALON.search(l)), None)
        salida.append("\n".join(lineas[:corte]) if corte is not None else texto)
    if copias:
        avisos.append(f"Se leyó solo el ORIGINAL: {copias} {'página es copia' if copias == 1 else 'páginas son copias'} (DUPLICADO/TRIPLICADO).")
    if anexos:
        avisos.append(f"{anexos} {'página es un anexo' if anexos == 1 else 'páginas son anexos'} (orden de trabajo, remito…): no se leyó.")
    return salida or paginas[:1], avisos


def datos_del_codigo_de_barras(texto: str) -> dict[str, str] | None:
    """El código de barras impreso de ARCA («30522428163 01 1064 86439500837706
    20261111 4», todo junto): CUIT del emisor, tipo, punto de venta y CAE. Solo si el
    CUIT es válido (así no se toma cualquier número largo)."""
    from .modelo import cuit_valido

    for m in _BARRAS.finditer(texto):
        cuit, tipo, pv, cae, _vto, _dv = m.groups()
        if cuit_valido(cuit):
            return {"cuit": cuit, "tipo": str(int(tipo)), "punto_venta": str(int(pv)), "cae": cae}
    return None
