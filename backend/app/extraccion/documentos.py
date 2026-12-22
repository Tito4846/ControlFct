"""Comprobantes desde PDF digitales, para «Subir a Xubio».

Las fotos, capturas y PDF escaneados no se leen acá (tardan): van por el Conversor de
facturas. Por página:
1. El QR de ARCA, si se puede leer (datos exactos).
2. El texto del PDF.
3. Se combinan: lo del QR manda y el texto completa razón social e IVA.
Las páginas repetidas (ORIGINAL / DUPLICADO / TRIPLICADO) quedan una sola vez.
"""

from __future__ import annotations

from .modelo import Comprobante, clave
from .qr_afip import comprobante_del_qr, leer_qrs
from .texto_factura import combinar, comprobante_del_texto

MAX_PAGINAS = 40
# Menos de esto en una página = escaneada (o solo una imagen): no se lee.
MIN_TEXTO_DIGITAL = 40


def _de_pagina(imagen, texto: str, archivo: str, pagina: int) -> list[Comprobante]:
    """Los comprobantes de una página: los del QR completados con el texto."""
    del_texto = comprobante_del_texto(texto, archivo, pagina, "pdf")
    qrs = leer_qrs(imagen)
    if not qrs:
        return [del_texto] if del_texto else []
    # Con un solo QR, el texto es de ese comprobante; con varios, solo el QR.
    return [combinar(comprobante_del_qr(d, archivo, pagina), del_texto if len(qrs) == 1 else None) for d in qrs]


def _sin_repetidos(comprobantes: list[Comprobante]) -> list[Comprobante]:
    salida: dict[tuple, Comprobante] = {}
    sueltos: list[Comprobante] = []
    for c in comprobantes:
        k = clave(c)
        if not c.numero:
            sueltos.append(c)
        elif k in salida:
            combinar(salida[k], c)
        else:
            salida[k] = c
    return list(salida.values()) + sueltos


def extraer_pdf(nombre: str, contenido: bytes) -> tuple[list[Comprobante], list[str]]:
    import pypdfium2 as pdfium

    avisos: list[str] = []
    try:
        pdf = pdfium.PdfDocument(contenido)
    except Exception as exc:
        raise ValueError(f"«{nombre}» no es un PDF válido o tiene contraseña.") from exc
    comprobantes: list[Comprobante] = []
    escaneadas: list[int] = []
    try:
        total = len(pdf)
        if total > MAX_PAGINAS:
            avisos.append(f"Tiene {total} páginas: se leyeron las primeras {MAX_PAGINAS}.")
        for i in range(min(total, MAX_PAGINAS)):
            pagina = pdf[i]
            try:
                textpage = pagina.get_textpage()
                texto = textpage.get_text_range()
                textpage.close()
                if len(texto.strip()) < MIN_TEXTO_DIGITAL:
                    escaneadas.append(i + 1)
                    continue
                imagen = pagina.render(scale=150 / 72).to_pil()  # para el QR
                comprobantes += _de_pagina(imagen, texto, nombre, i + 1)
            finally:
                pagina.close()
    finally:
        pdf.close()
    if escaneadas and len(escaneadas) == min(total, MAX_PAGINAS):
        raise ValueError(f"«{nombre}» es un PDF escaneado (una foto, sin texto): leelo en «Conversor de facturas».")
    if escaneadas:
        avisos.append(f"Sin leer, por ser escaneadas: página(s) {', '.join(map(str, escaneadas))}. Van por «Conversor de facturas».")
    return _sin_repetidos(comprobantes), avisos
