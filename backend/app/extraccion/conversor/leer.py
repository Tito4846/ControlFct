"""Paso 1, leer: el archivo (foto, captura, PDF, planilla) a una `Lectura`.
Fotos y capturas: QR de ARCA y Gemini (el OCR local, solo sin clave de Gemini).
"""

from __future__ import annotations

import io
import logging
import time
from pathlib import Path

from ..texto_pdf import paginas_del_original, texto_de_pagina
from .datos import IMAGENES, MAX_FILAS, MAX_PAGINAS, PLANILLAS, TOTALES, Hoja, Lectura
from .normalizar import (
    MOTORES,
    Modo,
    _aplicar_qr,
    _celda,
    _desde_json,
    _desde_texto,
    completar_desglose,
    completar_tributos,
    corregir_descripciones,
    corregir_importes_items,
    limpiar_nombres,
    normalizar_tributos,
    sugerir_productos,
)
from .rubro import completar_rubro
from .validar import verificar

logger = logging.getLogger(__name__)


def _imagen_a_lectura(nombre: str, imagen, lectura: Lectura, pasadas_extra: bool = True) -> Lectura:
    """La imagen leída con Tesseract (tesseract.extract_with_tesseract)."""
    from ..ocr import OCRNoDisponible
    from ..tesseract import extract_with_tesseract

    lectura.metodo = "ocr"
    try:
        datos = extract_with_tesseract(imagen, pasadas_extra=pasadas_extra)
    except OCRNoDisponible as exc:
        lectura.avisos.append(str(exc))
        return lectura
    except Exception as exc:
        logger.warning("OCR falló en %s: %s", nombre, exc)
        lectura.avisos.append(f"Tesseract no pudo leer el texto de la imagen ({str(exc)[:160] or type(exc).__name__}).")
        return lectura
    return _desde_json(lectura, datos, "ocr")


def modo_ocr(pedido: str | None = None) -> Modo:
    """Quién lee las imágenes: lo pedido en la petición; si no, FORCE_TESSERACT=true,
    u OCR_MODE (variable de entorno o .env): auto, gemini_only, paddle o tesseract_only
    (también sin el «_only»)."""
    from ..entorno import valor

    if pedido and pedido.lower() in MOTORES:
        return MOTORES[pedido.lower()]
    if valor("FORCE_TESSERACT").lower() in ("1", "true", "si", "sí", "yes"):
        return "tesseract"
    return MOTORES.get(valor("OCR_MODE").lower(), "auto")


def es_captura_limpia(imagen, contenido: bytes = b"") -> bool:
    """Una captura de pantalla (fondo blanco puro, pocos grises), no una foto: ahí
    el OCR local lee bien en menos de un segundo y no hace falta el modelo de visión."""
    exif = getattr(imagen, "getexif", dict)()
    if exif and (exif.get(0x010F) or exif.get(0x0110)):  # marca / modelo de cámara
        return False
    chica = imagen.convert("L")
    chica.thumbnail((500, 500))
    histograma = chica.histogram()
    total = sum(histograma) or 1
    blanco = sum(histograma[248:]) / total
    grises = sum(histograma[70:200]) / total
    return blanco >= 0.55 and grises <= 0.10


def _con_gemini(nombre: str, imagen, lectura: Lectura, plazo_s: float | None) -> Lectura | None:
    """Gemini, o None (con el aviso) si no estuvo disponible a tiempo."""
    from .. import gemini

    try:
        datos = gemini.leer_imagen(imagen, plazo_s=plazo_s)
        try:
            vistos = int(datos.pop("comprobantes_en_la_imagen", None) or 1)
        except (TypeError, ValueError):
            vistos = 1
        n = min(50, max(1, datos.pop("_comprobantes", 1), vistos))
        lectura.comprobantes_en_imagen = n
        if n > 1:
            lectura.avisos.append(
                f"La imagen tiene {n} comprobantes: se leyó el primero. Para leer cada uno, "
                "poné el recuadro azul sobre él y tocá «Leer recuadro»."
            )
        return _desde_json(lectura, datos, "ia")
    except gemini.GeminiNoDisponible as exc:
        lectura.avisos.append(f"{exc}")
        return None


def hay_ocr_local() -> bool:
    from .. import ocr, paddle

    return paddle.disponible() or ocr.disponible()


def _leer_local(nombre: str, imagen, lectura: Lectura, modo: Modo = "auto", pasadas_extra: bool = True) -> Lectura:
    """El OCR local: PaddleOCR si está instalado (opcional, más preciso); si no, o si
    falla, Tesseract."""
    from .. import paddle

    if modo in ("auto", "paddle") and paddle.disponible():
        try:
            return _desde_json(lectura, paddle.extract_with_paddleocr(imagen), "ocr")
        except Exception as exc:
            logger.warning("PaddleOCR falló en %s: %s", nombre, exc)
            lectura.avisos.append("PaddleOCR no pudo leer la imagen: se leyó con Tesseract.")
    elif modo == "paddle":
        lectura.avisos.append("PaddleOCR no está instalado (pip install paddleocr paddlepaddle): se leyó con Tesseract.")
    return _imagen_a_lectura(nombre, imagen, lectura, pasadas_extra=pasadas_extra)


def _leer_imagen(nombre: str, contenido: bytes, motor: str | None = None) -> Lectura:
    """En cascada: el QR de ARCA (exacto) y después, según el modo:
    - gemini: solo Gemini, sin plazo ni respaldo;
    - paddle / tesseract: solo ese OCR local;
    - auto: con clave de Gemini, siempre Gemini (fotos y capturas), sin pasar al OCR
      local si falla; sin clave, el OCR local (PaddleOCR o Tesseract) con un aviso."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        imagen = Image.open(io.BytesIO(contenido))
        imagen.load()
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError(f"«{nombre}» no es una imagen válida.") from exc
    imagen = ImageOps.exif_transpose(imagen).convert("RGB")
    return _leer_pil(nombre, imagen, motor)


def _leer_pil(nombre: str, imagen, motor: str | None = None, lectura: Lectura | None = None) -> Lectura:
    """Una imagen ya abierta (foto, captura o página de un PDF escaneado): QR de ARCA y
    Gemini; el OCR local solo sin clave de Gemini (o si se pide)."""
    from .. import gemini
    from ..qr_afip import leer_qrs

    inicio = time.perf_counter()
    modo = modo_ocr(motor)
    qrs = leer_qrs(imagen)
    lectura = lectura or Lectura(archivo=nombre)

    if modo == "tesseract":
        lectura = _imagen_a_lectura(nombre, imagen, lectura)
    elif modo == "paddle":
        lectura = _leer_local(nombre, imagen, lectura, "paddle")
    elif modo == "gemini":
        if gemini.disponible():
            lectura = _con_gemini(nombre, imagen, lectura, None) or lectura
        else:
            lectura.avisos.append("OCR_MODE=gemini_only pero no hay clave de Gemini (GEMINI_API_KEY).")
    elif gemini.disponible():
        # Fotos y capturas, siempre con IA: el OCR local se equivoca demasiado en los
        # tiques (números, CUIT, razón social). Sin plazo ni respaldo local: se espera a
        # Gemini (que pasa solo al modelo siguiente si uno está saturado) y, si no pudo,
        # el archivo queda como no leído (con el motivo) para volver a subirlo.
        if (con_ia := _con_gemini(nombre, imagen, lectura, None)) is not None:
            lectura = con_ia
        elif not qrs:
            raise ValueError(f"{lectura.avisos.pop()} No se usó el OCR local porque comete muchos errores: volvé a subirla en un rato.")
    else:
        lectura = _leer_local(nombre, imagen, lectura)
        lectura.avisos.append(
            "Leída con el OCR local, que se equivoca seguido en los números: revisala bien o cargá la clave de Gemini "
            "con el botón «Clave de Gemini» del Conversor de facturas y volvé a subir la imagen."
        )
    if qrs:
        lectura = _aplicar_qr(lectura, qrs[0])
    lectura.duracion_ms = round((time.perf_counter() - inicio) * 1000)
    return lectura


def _leer_pdf(nombre: str, contenido: bytes) -> Lectura:
    import pypdfium2 as pdfium

    lectura = Lectura(archivo=nombre, metodo="pdf")
    try:
        pdf = pdfium.PdfDocument(contenido)
    except Exception as exc:
        raise ValueError(f"«{nombre}» no es un PDF válido o tiene contraseña.") from exc
    try:
        total = len(pdf)
        if total > MAX_PAGINAS:
            lectura.avisos.append(f"Tiene {total} páginas: se leyeron las primeras {MAX_PAGINAS}.")
        textos = []
        for i in range(min(total, MAX_PAGINAS)):
            pagina = pdf[i]
            try:
                # En orden visual (por coordenadas), no en el orden en que se dibujó.
                textos.append(texto_de_pagina(pagina))
            finally:
                pagina.close()
        if len("".join(textos).strip()) >= 40:
            # Solo el ORIGINAL: sin DUPLICADO/TRIPLICADO, anexos ni talones de pago.
            paginas, avisos = paginas_del_original(textos)
            lectura.avisos.extend(avisos)
            if len(paginas) > 1:
                lectura.avisos.append(f"El comprobante ocupa {len(paginas)} páginas: se leyeron como un solo documento.")
            return _desde_texto(lectura, ["\n".join(paginas)], pdf_digital=True)
        # Escaneado: OCR de la primera página (las demás suelen ser copias).
        pagina = pdf[0]
        try:
            imagen = pagina.render(scale=300 / 72).to_pil()
        finally:
            pagina.close()
        if total > 1:
            lectura.avisos.append(f"PDF escaneado de {total} páginas: se leyó la primera.")
        # Igual que una foto: Gemini primero y, si no está o falla, el OCR local.
        return _leer_pil(nombre, imagen.convert("RGB"), lectura=lectura)
    finally:
        pdf.close()


def _leer_planilla(nombre: str, contenido: bytes) -> Lectura:
    import pandas as pd

    from ..planillas import _leer_csv

    lectura = Lectura(archivo=nombre, metodo="planilla")
    sufijo = Path(nombre).suffix.lower()
    if sufijo in (".csv", ".txt"):
        tablas = {"Hoja1": _leer_csv(contenido)}
    else:
        motor = "xlrd" if sufijo == ".xls" else "openpyxl"
        try:
            with pd.ExcelFile(io.BytesIO(contenido), engine=motor) as libro:
                tablas = {h: pd.read_excel(libro, sheet_name=h, header=None, dtype=object) for h in libro.sheet_names[:60]}
        except Exception as exc:
            raise ValueError(f"«{nombre}» no se pudo abrir como planilla.") from exc
    for hoja, df in tablas.items():
        filas = [[_celda(v) for v in fila] for fila in df.itertuples(index=False, name=None)]
        filas = [f for f in filas if any(c is not None for c in f)]
        # Sin columnas vacías al final.
        ancho = max((max((i + 1 for i, c in enumerate(f) if c is not None), default=0) for f in filas), default=0)
        if len(filas) > MAX_FILAS:
            lectura.avisos.append(f"La hoja «{hoja}» tiene {len(filas)} filas: se pasan las primeras {MAX_FILAS}.")
        lectura.hojas.append(Hoja(nombre=str(hoja)[:31] or "Hoja", filas=[f[:ancho] for f in filas[:MAX_FILAS]]))
    lectura.tipo = "tabla"
    return lectura


def leer(nombre: str, contenido: bytes, motor: str | None = None) -> Lectura:
    """`motor` (opcional, para probar): auto, gemini, paddle o tesseract; si no,
    OCR_MODE."""
    nombre = Path(nombre).name
    sufijo = Path(nombre).suffix.lower()
    if sufijo in PLANILLAS:
        lectura = _leer_planilla(nombre, contenido)
    elif sufijo == ".pdf":
        lectura = _leer_pdf(nombre, contenido)
    elif sufijo in IMAGENES:
        lectura = _leer_imagen(nombre, contenido, motor)
    else:
        raise ValueError(f"«{nombre}»: formato no soportado (foto, captura, PDF, CSV o Excel).")
    # Una foto o captura (o un PDF escaneado) se lee con IA u OCR y puede venir con
    # errores: ahí se autocorrige y se avisa. Un PDF con texto o una planilla traen
    # los datos tal cual: ni autocorrecciones ni avisos.
    de_imagen = lectura.metodo in ("ia", "ocr")
    if lectura.tipo == "comprobante":
        if de_imagen:
            corregir_descripciones(lectura.items)
            corregir_importes_items(lectura.items, lectura.totales)
        limpiar_nombres(lectura)
        # El rubro antes que los productos: es el producto/servicio de cada ítem.
        completar_rubro(lectura)
        sugerir_productos(lectura.items, lectura.encabezado.get("rubro", ""))
    completar_desglose(lectura)
    if lectura.tipo == "comprobante" and de_imagen:
        completar_tributos(lectura)
    if lectura.tipo == "comprobante":
        # Las percepciones de IIBB con su concepto de Xubio, antes de mostrarlas o exportarlas.
        normalizar_tributos(lectura)
        # El tipo de Xubio (las 9 opciones; «Factura» si no se reconoce). Una nota de
        # crédito, con todo en positivo también en pantalla.
        from .exportar import en_positivo
        from .tipos_xubio import tipo_xubio

        lectura.encabezado["tipo_xubio"] = tipo_xubio(lectura)
        lectura = en_positivo(lectura)
    lectura.verificaciones = verificar(lectura)
    if not de_imagen:
        # Un PDF con texto trae los datos tal cual: solo se avisa si la cuenta no cierra
        # (neto + no gravado + exento + IVA + otros tributos ≠ total, con la diferencia).
        lectura.verificaciones = [
            v for v in lectura.verificaciones
            if v.nivel == "ok" or (lectura.metodo == "pdf" and v.nivel == "error" and v.campo in TOTALES)
        ]
    return lectura


def extract_invoice_data(ruta, motor: str | None = None) -> Lectura:
    """Un archivo del disco (PDF, foto, captura, planilla) → la Lectura, ya
    verificada. Lo mismo que hace el endpoint con lo que se sube."""
    from pathlib import Path

    ruta = Path(ruta)
    return leer(ruta.name, ruta.read_bytes(), motor)
