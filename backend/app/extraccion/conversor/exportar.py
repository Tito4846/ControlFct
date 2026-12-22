"""Paso 4, exportar: la `Lectura` ya revisada a Excel. Con compra o venta, el .xls del
modelo de importación de Xubio; si no, un .xlsx con lo leído.
"""

from __future__ import annotations

import io
import logging
import re
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field

from .datos import ETIQUETAS_ENCABEZADO, ETIQUETAS_TOTALES, TOTALES, Hoja, Item, Lectura
from .normalizar import (
    _alicuota_de,
    _cantidad,
    _fmt_alicuota,
    agrupar_items,
    totales_efectivos,
)
from .percepciones import (
    IMPUESTOS_INTERNOS,
    es_iibb,
    es_internos,
    provincia,
    resolver_tributo_xubio,
)
from .tipos_xubio import DESPACHO, NOTA_CREDITO, SIN_IVA_SI_NO_DISCRIMINA, tipo_xubio
from .validar import verificar

logger = logging.getLogger(__name__)


def nombre_excel(lectura: Lectura, operacion: str | None = None, empresa: str = "") -> str:
    """Como el AUX de un control: «Conversor de facturas Compras con AFIP - 10-26 - Cliente.xlsx»."""
    from ...core.controles import mes_anio
    from ...core.paths import limpiar_nombre

    base = re.sub(r'[\\/*?:"<>|]', "", Path(lectura.archivo).stem).strip() or "documento"
    if lectura.tipo != "comprobante" or operacion not in ("Compras", "Ventas"):
        return f"{base}.xlsx"
    cliente = limpiar_nombre(empresa).rstrip(". ") or base
    fecha = lectura.encabezado.get("fecha", "")
    periodo = f" - {mes_anio(fecha)}" if re.fullmatch(r"\d{2}/\d{2}/\d{4}", fecha) else ""
    # El modelo de Xubio es .xls (Excel 97-2003).
    return f"Conversor de facturas {operacion} con AFIP{periodo} - {cliente}.xls"


class Extras(BaseModel):
    """Lo que se completa en la factura «como en Xubio» y no sale del archivo."""

    condicion: str = Field(default="", max_length=60)
    vencimiento: str = Field(default="", max_length=10)
    productos: list[str] = Field(default_factory=list, max_length=2000)
    centros: list[str] = Field(default_factory=list, max_length=2000)
    dto: list[float | None] = Field(default_factory=list, max_length=2000)
    # Un solo producto para todo el detalle: una fila por alícuota y los artículos en
    # «PRODUCTOOBSERVACION». Vacío: una fila por ítem.
    agrupar: str = Field(default="", max_length=60)


# El modelo de Xubio «Importar comprobantes» (modelo-importacion-ventas): una fila con
# la cabecera y una por ítem, unidas por NUMERODECONTROL. En compras va el proveedor.
COLUMNAS_IMPORTACION = [
    "NUMERODECONTROL", "CLIENTE", "TIPO", "NUMERO", "FECHA", "VENCIMIENTODELCOBRO",
    "COMPROBANTEASOCIADO", "MONEDA", "COTIZACION", "OBSERVACIONES", "PRODUCTOSERVICIO",
    "CENTRODECOSTO", "PRODUCTOOBSERVACION", "CANTIDAD", "PRECIO", "DESCUENTO", "IMPORTE", "IVA",
]


# El modelo de Xubio para compras (ej-importacion-compras.xls, hoja «Hoja1»): sin
# descuento ni comprobante asociado, con fecha fiscal y exento/no gravado; los impuestos
# internos y las percepciones van como filas más, con su nombre en PRODUCTOSERVICIOPERCEPCION.
COLUMNAS_COMPRAS = [
    "NUMERODECONTROL", "PROVEEDOR", "TIPO", "NUMERO", "FECHA", "VENCIMIENTODELPAGO", "MONEDA",
    "COTIZACION", "FECHAFISCAL", "OBSERVACIONES", "PRODUCTOSERVICIOPERCEPCION", "CENTRODECOSTO",
    "PRODUCTOOBSERVACION", "CANTIDAD", "PRECIO", "IMPORTE", "IVA", "EXENOGRAV",
]
# Nombre de cada impuesto en Xubio. Las percepciones de IIBB no van fijas: salen de la
# provincia (ver percepciones.py); el total suelto de «percepcion_iibb» es el de Bs. As.
OTROS_TRIBUTOS = "Otros Tributos"
TRIBUTOS_COMPRAS = (
    ("impuestos_internos", IMPUESTOS_INTERNOS),
    ("percepcion_iibb", "Ingresos Brutos Buenos Aires (Percepción)"),
    ("otros_tributos", OTROS_TRIBUTOS),
)
# Tique Factura A / B / C (081, 082, 111): en compras, Xubio los importa como tipo 5.
TIQUES_FACTURA = {81, 82, 111}


def _tipo_xubio(tipo: str) -> int | str:
    """Código de ARCA -> tipo de Xubio: 1 factura, 2 nota de débito, 3 nota de crédito."""
    m = re.match(r"\s*(\d+)", tipo or "")
    if not m:
        return ""
    codigo = int(m.group(1))
    for xubio, codigos in ((1, {1, 6, 11, 19, 51, 81, 82, 111}), (2, {2, 7, 12, 20, 52}), (3, {3, 8, 13, 21, 53})):
        if codigo in codigos:
            return xubio
    return codigo


# Código de ARCA -> letra del comprobante (la que va adelante en NUMERO).
LETRAS_ARCA = {
    **dict.fromkeys((1, 2, 3, 4, 5, 39, 60, 63, 81), "A"),
    **dict.fromkeys((6, 7, 8, 9, 10, 40, 61, 64, 82), "B"),
    **dict.fromkeys((11, 12, 13, 15, 16, 111), "C"),
    **dict.fromkeys((19, 20, 21), "E"),
    **dict.fromkeys((51, 52, 53, 54), "M"),
}
PUNTO_DE_VENTA_DEFECTO = "00001"


def _codigo_arca(tipo: str) -> int | None:
    m = re.match(r"\s*(\d+)", tipo or "")
    return int(m.group(1)) if m else None


def letra_del_tipo(tipo: str) -> str:
    """La letra del comprobante: la del código de ARCA y, si no hay código, la del texto."""
    if (codigo := _codigo_arca(tipo)) in LETRAS_ARCA:
        return LETRAS_ARCA[codigo]
    m = re.search(r"\b([ABCEM])\s*$", tipo or "")
    return m.group(1) if m else ""


def partes_numero(numero: str) -> tuple[str, str] | None:
    """«00001-00000001» (o «A-00001-00000001») -> («00001», «00000001»)."""
    m = re.fullmatch(r"\s*(?:[A-Z]\s*-\s*)?(\d{1,5})\s*-\s*(\d{1,8})\s*", numero or "")
    return (m.group(1).zfill(5), m.group(2).zfill(8)) if m else None


def _numero_xubio(lectura: Lectura) -> str:
    """«00001-00000001» con la letra del tipo -> «A-00001-00000001». Un punto de venta
    en cero sale como 00001: Xubio no acepta 00000 (la revisión previa lo avisa)."""
    numero = lectura.encabezado.get("numero", "")
    if tipo_xubio(lectura) == DESPACHO:
        return numero.strip()
    partes = partes_numero(numero)
    if not partes:
        return numero
    pv, nro = partes
    if int(pv) == 0:
        pv = PUNTO_DE_VENTA_DEFECTO
    letra = letra_del_tipo(lectura.encabezado.get("tipo", ""))
    return f"{letra + '-' if letra else ''}{pv}-{nro}"


def _fecha_xubio(texto: str):
    try:
        return datetime.strptime(texto.strip(), "%d/%m/%Y")
    except ValueError:
        return texto or None


def _tipo_compra(tipo: str) -> int | str:
    m = re.match(r"\s*(\d+)", tipo or "")
    return 5 if m and int(m.group(1)) in TIQUES_FACTURA else _tipo_xubio(tipo)


def _precio_neto(cantidad: float | None, importe: float | None, observacion: str | None) -> tuple:
    """PRECIO x CANTIDAD tiene que dar el IMPORTE (neto), no el precio con IVA de la foto.
    Si el unitario no da justo con dos decimales, va como 1 con la cantidad en la observación."""
    cant = cantidad or 1
    if importe is None:
        return cant, None, observacion
    unitario = round(importe / cant, 2)
    if round(unitario * cant, 2) == round(importe, 2):
        return cant, unitario, observacion
    return 1, importe, f"{_cantidad(cant)}x {observacion or ''}".strip()


def discrimina_iva(lectura: Lectura) -> bool:
    """¿Va el IVA en pesos? No en una Factura C (monotributo), ni en un tique, extracto
    bancario o recibo que no discrimina IVA: ahí la columna IVA va vacía."""
    if letra_del_tipo(lectura.encabezado.get("tipo", "")) == "C":
        return False
    if tipo_xubio(lectura) in SIN_IVA_SI_NO_DISCRIMINA:
        t = totales_efectivos(lectura)
        return bool(t.get("iva") or any(x.importe for x in lectura.iva_alicuotas))
    return True


def _iva_en_pesos(detalle: list[list], iva_total: float | None) -> None:
    """La columna IVA (índice 6) en pesos: importe x alícuota, nunca el porcentaje. Si la
    suma difiere del IVA del comprobante solo por redondeo, el ajuste va a la fila más grande."""
    montos = [round(f[5] * f[6] / 100, 2) if f[5] and f[6] else None for f in detalle]
    calculado = round(sum(m or 0 for m in montos), 2)
    diferencia = round((iva_total or 0) - calculado, 2)
    if iva_total and diferencia and abs(diferencia) <= max(0.05, 0.01 * len(detalle)):
        mayor = max((i for i, m in enumerate(montos) if m), key=lambda i: montos[i], default=None)
        if mayor is not None:
            montos[mayor] = round(montos[mayor] + diferencia, 2)
    for f, m in zip(detalle, montos):
        f[6] = m


def filas_compras(lectura: Lectura, extras: Extras | None = None, proveedor: str = "",
                  conceptos: list[str] | None = None) -> list[list]:
    """Cabecera, detalle (o el detalle agrupado) y una fila por cada impuesto o percepción.
    `proveedor`: el nombre tal cual está en Xubio (cruzado por CUIT), si se conoce.
    `conceptos`: las percepciones e impuestos que el cliente tiene en Xubio."""
    extras = extras or Extras()
    e, t = lectura.encabezado, totales_efectivos(lectura)
    fecha = _fecha_xubio(e.get("fecha", ""))
    vence = _fecha_xubio(extras.vencimiento or e.get("vencimiento", "")) or fecha
    filas = [[1, proveedor or e.get("emisor", ""), tipo_xubio(lectura), _numero_xubio(lectura), fecha, vence,
              "pesos argentinos", "", fecha, Path(lectura.archivo).stem[:200]] + [None] * 8]
    detalle = []  # (producto, centro, observación, cantidad, precio, importe, alícuota)
    if extras.agrupar.strip() and lectura.items:
        centro = next((c for c in extras.centros if c), None)
        detalle = [(extras.agrupar.strip(), centro, obs, 1, suma, suma, a) for a, suma, obs in agrupar_items(lectura.items)]
    elif lectura.items:
        for n, it in enumerate(lectura.items):
            def de(lista, defecto=None):
                return lista[n] if n < len(lista) and lista[n] not in ("", None) else defecto
            cant, precio, obs = _precio_neto(it.cantidad, it.importe, it.descripcion or None)
            detalle.append((de(extras.productos, it.producto or it.codigo or it.descripcion[:60]), de(extras.centros),
                            obs, cant, precio, it.importe, it.alicuota))
    elif t.get("neto_gravado"):
        neto = t["neto_gravado"]
        detalle = [(extras.agrupar.strip() or "Según factura", None, None, 1, neto, neto, _alicuota_de(neto, t.get("iva") or 0.0))]
    # IVA: el monto en pesos. Factura C (sin IVA discriminado): la columna va vacía.
    detalle = [list(d) for d in detalle]
    if discrimina_iva(lectura):
        _iva_en_pesos(detalle, t.get("iva"))
    else:
        for d in detalle:
            d[6] = None
    # Lo exento y no gravado va en EXENOGRAV de la primera fila del detalle, menos lo que
    # ya figura en el detalle como renglón sin IVA, para no contarlo dos veces.
    en_detalle = sum(d[5] or 0 for d in detalle if not d[6]) if discrimina_iva(lectura) else 0
    exento = round((t.get("no_gravado") or 0) + (t.get("exento") or 0) - en_detalle, 2)
    exento = exento if exento >= 0.01 else None
    for n, (prod, centro, obs, cant, precio, importe, iva) in enumerate(detalle):
        filas.append([1] + [None] * 9 + [prod, centro, obs, cant, precio, importe, iva, exento if n == 0 else None])
    # Percepciones e impuestos: una fila cada uno con el mismo NUMERODECONTROL, CANTIDAD 1,
    # el nombre del tributo en PRODUCTOSERVICIOPERCEPCION y el monto en IMPORTE; PRECIO,
    # IVA y EXENOGRAV vacíos.
    for nombre, valor in tributos_compras(lectura, conceptos):
        filas.append([1] + [None] * 9 + [nombre, None, None, 1, None, valor, None, None])
    return filas


def _texto_de_la_percepcion(lectura: Lectura) -> str:
    """Sin renglones de tributos: el renglón del texto que habla de la percepción de IIBB
    (para sacar la provincia)."""
    for linea in (lectura.texto or "").splitlines():
        if es_iibb(linea) and provincia(linea) and "perc" in linea.lower():
            return linea
    return ""


def tributos_xubio(lectura: Lectura, catalogo: list[str] | None = None) -> list[tuple[str, float]]:
    """(PRODUCTOSERVICIOPERCEPCION, IMPORTE): una fila por cada renglón de tributos, con
    el concepto **tal cual** está elegido en la pantalla (sin volver a transformarlo).
    Sin renglones, una por cada total, con el nombre del catálogo del cliente."""
    t = totales_efectivos(lectura)
    filas: list[tuple[str, float]] = []
    if lectura.tributos:
        filas = [(x.descripcion, round(x.importe, 2)) for x in lectura.tributos if x.importe]
    else:
        texto_iibb = _texto_de_la_percepcion(lectura) or "Percepción IIBB"
        for nombre, valor in (
            (resolver_tributo_xubio(IMPUESTOS_INTERNOS, catalogo), t.get("impuestos_internos")),
            (resolver_tributo_xubio(texto_iibb, catalogo), t.get("percepcion_iibb")),
            # Sin renglón no se sabe qué es: va como «Otros Tributos» y la revisión pide elegirlo.
            (OTROS_TRIBUTOS, t.get("otros_tributos")),
        ):
            if valor:
                filas.append((nombre, valor))
    if not any(es_internos(n) for n, _ in filas):
        if internos := round(sum(i.impuestos_internos or 0 for i in lectura.items), 2):
            filas.append((resolver_tributo_xubio(IMPUESTOS_INTERNOS, catalogo), internos))
    return filas


def internos_son_el_no_gravado(lectura: Lectura, tributos: list[tuple[str, float]]) -> bool:
    """Combustibles: los «Conceptos no gravados» son los impuestos internos del pie (Imp.
    Diox. Carb. + Imp. Comb. Líq.). Si dan lo mismo, es una sola plata: va una vez."""
    internos = sum(v for n, v in tributos if es_internos(n))
    no_gravado = totales_efectivos(lectura).get("no_gravado") or 0
    return bool(internos and no_gravado and abs(no_gravado - internos) <= 0.05)


def tributos_compras(lectura: Lectura, conceptos: list[str] | None = None) -> list[tuple[str, float]]:
    """Las filas de tributos de compras: si los impuestos internos son los conceptos no
    gravados, quedan solo en EXENOGRAV (no también como fila de Impuestos Internos)."""
    tributos = tributos_xubio(lectura, conceptos)
    if internos_son_el_no_gravado(lectura, tributos):
        tributos = [(n, v) for n, v in tributos if not es_internos(n)]
    return tributos


def filas_importacion(lectura: Lectura, operacion: str, extras: Extras | None = None) -> list[list]:
    extras = extras or Extras()
    e, t = lectura.encabezado, lectura.totales
    lado = "emisor" if operacion == "Compras" else "receptor"
    fecha = _fecha_xubio(e.get("fecha", ""))
    cabecera = [
        1, e.get(lado, ""), tipo_xubio(lectura), _numero_xubio(lectura), fecha,
        _fecha_xubio(extras.vencimiento or e.get("vencimiento", "")) or fecha,
        "", "Pesos Argentinos", "", Path(lectura.archivo).stem[:200],
    ] + [None] * 8
    items = lectura.items or [Item(
        descripcion="Según factura", cantidad=1, precio=t.get("neto_gravado"), importe=t.get("neto_gravado"),
        alicuota=_alicuota_de(t.get("neto_gravado") or 0.0, t.get("iva") or 0.0),
    )]
    filas = [cabecera]
    if extras.agrupar.strip() and lectura.items:
        centro = next((c for c in extras.centros if c), None)
        for alicuota, suma, detalle in agrupar_items(lectura.items):
            filas.append([1] + [None] * 9 + [extras.agrupar.strip(), centro, detalle, 1, suma, None, suma, alicuota])
        return filas
    for n, it in enumerate(items):
        def de(lista, defecto=None):
            return lista[n] if n < len(lista) and lista[n] not in ("", None) else defecto
        filas.append([1] + [None] * 9 + [
            de(extras.productos, it.producto or it.codigo or it.descripcion[:60]), de(extras.centros), it.descripcion or None,
            it.cantidad, it.precio, de(extras.dto) or None, it.importe, it.alicuota,
        ])
    return filas


def _hoja_impuestos(lectura: Lectura, conceptos: list[str] | None = None) -> list[list]:
    """Ventas: el modelo no trae columnas para impuestos internos ni percepciones; van en
    otra hoja (la importación lee la primera) para cargarlos en «Percepciones e Impuestos».
    Con los totales efectivos: si los tributos vinieron renglón por renglón, salen de ahí."""
    t = totales_efectivos(lectura)
    internos = [(n + 1, i.descripcion, i.impuestos_internos) for n, i in enumerate(lectura.items) if i.impuestos_internos]
    filas: list[list] = [["Impuestos internos", n, desc, v] for n, desc, v in internos]
    if t.get("impuestos_internos") and not internos:
        filas.append(["Impuestos internos", None, "Total de la factura", t["impuestos_internos"]])
    # Percepciones y otros tributos, con el concepto elegido en la pantalla.
    for nombre, valor in tributos_xubio(lectura, conceptos):
        if not es_internos(nombre):
            filas.append([nombre, None, None, valor])
    return [["CONCEPTO", "ITEM", "DETALLE", "IMPORTE"], *filas] if filas else []


def _xls(hojas: list[tuple[str, list[list], set[int], set[int]]]) -> bytes:
    """Excel 97-2003 (.xls), como los modelos de Xubio: (nombre, filas, columnas de
    fecha, columnas de importe)."""
    import xlwt

    fecha = xlwt.easyxf(num_format_str="dd/mm/yyyy")
    numero = xlwt.easyxf(num_format_str="#,##0.00")
    negrita = xlwt.easyxf("font: bold on")
    wb = xlwt.Workbook(encoding="utf-8")
    for nombre, filas, fechas, numeros in hojas:
        ws = wb.add_sheet(nombre)
        for i, fila in enumerate(filas):
            for j, valor in enumerate(fila):
                if valor is None or valor == "":
                    continue
                if i == 0:
                    ws.write(i, j, valor, negrita)
                elif j in fechas and isinstance(valor, datetime):
                    ws.write(i, j, valor, fecha)
                elif j in numeros and isinstance(valor, (int, float)):
                    ws.write(i, j, valor, numero)
                else:
                    ws.write(i, j, valor)
        for j, titulo in enumerate(filas[0] if filas else []):
            ws.col(j).width = 256 * max(12, len(str(titulo)) + 2)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def en_positivo(lectura: Lectura) -> Lectura:
    """Las notas de crédito van a Xubio con los importes en positivo y su tipo (NC A/B/C):
    Xubio les da vuelta el signo. Las facturas quedan como están (un renglón de
    bonificación en negativo es válido)."""
    if tipo_xubio(lectura) != NOTA_CREDITO:
        return lectura
    copia = lectura.model_copy(deep=True)
    copia.totales = {k: abs(v) if isinstance(v, (int, float)) else v for k, v in copia.totales.items()}
    for it in copia.items:
        for campo in ("cantidad", "precio", "importe", "impuestos_internos"):
            if (v := getattr(it, campo)) is not None:
                setattr(it, campo, abs(v))
    for fila in [*copia.iva_alicuotas, *copia.tributos]:
        for campo in ("base", "importe"):
            if (v := getattr(fila, campo)) is not None:
                setattr(fila, campo, abs(v))
    return copia


def excel_importacion(lectura: Lectura, operacion: str, extras: Extras | None = None, proveedor: str = "",
                      conceptos: list[str] | None = None) -> bytes:
    """El .xls con el modelo de importación de Xubio (Compras: «Hoja1»; Ventas: «Sheet0»)."""
    lectura = en_positivo(lectura)
    if operacion == "Compras":
        # En compras los impuestos internos y las percepciones van como filas del
        # comprobante. Se rellena el archivo de Xubio (rechaza uno armado de cero).
        from .plantilla_xls import PLANTILLA_COMPRAS, rellenar

        return rellenar(PLANTILLA_COMPRAS, [COLUMNAS_COMPRAS, *filas_compras(lectura, extras, proveedor, conceptos)], {4, 5, 8})
    hojas = [("Sheet0", [COLUMNAS_IMPORTACION, *filas_importacion(lectura, operacion, extras)], {4, 5}, {14, 15, 16})]
    if impuestos := _hoja_impuestos(lectura, conceptos):
        hojas.append(("Impuestos y percepciones", impuestos, set(), {3}))
    return _xls(hojas)


def excel_importacion_varios(comprobantes: list[tuple[Lectura, Extras | None, str]], operacion: str,
                             conceptos: list[str] | None = None) -> bytes:
    """Varios comprobantes en un solo .xls de importación de Xubio: cada uno con su
    NUMERODECONTROL (1, 2, 3...), así Xubio arma una factura por cada uno y no una sola.
    `comprobantes`: (lectura, extras, proveedor en Xubio). Una foto con varios tiques se
    sube de una vez (una sola corrida del bot)."""
    def numerar(filas: list[list], n: int) -> list[list]:
        return [[n, *f[1:]] for f in filas]

    if operacion == "Compras":
        from .plantilla_xls import PLANTILLA_COMPRAS, rellenar

        filas = [COLUMNAS_COMPRAS]
        for n, (lectura, extras, proveedor) in enumerate(comprobantes, start=1):
            filas += numerar(filas_compras(en_positivo(lectura), extras, proveedor, conceptos), n)
        return rellenar(PLANTILLA_COMPRAS, filas, {4, 5, 8})
    filas, impuestos = [COLUMNAS_IMPORTACION], []
    for n, (lectura, extras, _) in enumerate(comprobantes, start=1):
        lectura = en_positivo(lectura)
        filas += numerar(filas_importacion(lectura, operacion, extras), n)
        # La hoja de impuestos (informativa) dice de qué comprobante es cada fila.
        numero = _numero_xubio(lectura)
        for concepto, item, detalle, importe in _hoja_impuestos(lectura, conceptos)[1:]:
            impuestos.append([concepto, item, f"Comprobante {n} ({numero})" + (f": {detalle}" if detalle else ""), importe])
    hojas = [("Sheet0", filas, {4, 5}, {14, 15, 16})]
    if impuestos:
        hojas.append(("Impuestos y percepciones", [["CONCEPTO", "ITEM", "DETALLE", "IMPORTE"], *impuestos], set(), {3}))
    return _xls(hojas)


def nombre_excel_varios(lecturas: list[Lectura], operacion: str, empresa: str) -> str:
    """«Conversor de facturas Compras con AFIP - 11-26 - Cliente - 5 comprobantes.xls»."""
    base = nombre_excel(lecturas[0], operacion, empresa)
    return re.sub(r"\.xls$", f" - {len(lecturas)} comprobantes.xls", base) if len(lecturas) > 1 else base


def generar(lectura: Lectura, operacion: str | None = None, extras: Extras | None = None, proveedor: str = "",
            conceptos: list[str] | None = None) -> bytes:
    """Una factura con el estudio elegido sale con el modelo de importación de Xubio; lo
    demás (planillas, o sin compra/venta) se transcribe como antes."""
    if lectura.tipo == "comprobante" and operacion in ("Compras", "Ventas"):
        return excel_importacion(lectura, operacion, extras, proveedor, conceptos)
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    negrita = Font(bold=True)
    titulo = Font(bold=True, size=13)
    cabecera = PatternFill("solid", fgColor="E2E8F0")
    moneda = '#,##0.00'
    colores = {"error": "FEE2E2", "aviso": "FEF3C7", "ok": "DCFCE7"}

    wb = Workbook()
    wb.remove(wb.active)

    def anchos(ws, minimos: dict[int, int] | None = None):
        for col in ws.columns:
            largo = max((len(str(c.value)) for c in col if c.value is not None), default=8)
            letra = get_column_letter(col[0].column)
            ws.column_dimensions[letra].width = min(max(largo + 2, (minimos or {}).get(col[0].column, 10)), 60)

    if lectura.tipo == "tabla":
        for h in lectura.hojas or [Hoja()]:
            nombre = re.sub(r"[\\/*?:\[\]]", "", h.nombre)[:31] or "Hoja"
            ws = wb.create_sheet(nombre if nombre not in wb.sheetnames else f"{nombre[:28]}_{len(wb.sheetnames)}")
            for fila in h.filas:
                ws.append(list(fila))
            for fila in ws.iter_rows():
                for c in fila:
                    if isinstance(c.value, float):
                        c.number_format = moneda
            anchos(ws)
    else:
        e, t = lectura.encabezado, totales_efectivos(lectura)
        ws = wb.create_sheet("Comprobante")
        ws.append([e.get("tipo") or "Comprobante"])
        ws["A1"].font = titulo
        ws.append([])
        for campo, etiqueta in ETIQUETAS_ENCABEZADO.items():
            valor = e.get(campo, "")
            if campo == "fecha" and valor:
                try:
                    valor = datetime.strptime(valor, "%d/%m/%Y")
                except ValueError:
                    pass
            ws.append([etiqueta, valor])
            ws.cell(ws.max_row, 1).font = negrita
            if isinstance(valor, datetime):
                ws.cell(ws.max_row, 2).number_format = "DD/MM/YYYY"
        ws.append([])
        ws.append(["Importes"])
        ws.cell(ws.max_row, 1).font = titulo
        filas_importes = {}
        for campo in TOTALES:
            ws.append([ETIQUETAS_TOTALES[campo], t.get(campo)])
            filas_importes[campo] = ws.max_row
            ws.cell(ws.max_row, 1).font = negrita
            ws.cell(ws.max_row, 2).number_format = moneda
        partes = ",".join(f"B{filas_importes[k]}" for k in TOTALES if k != "total")
        ws.append(["Suma de los importes", f"=SUM({partes})"])
        ws.cell(ws.max_row, 2).number_format = moneda
        ws.append(["Diferencia con el total", f"=B{filas_importes['total']}-B{ws.max_row}"])
        ws.cell(ws.max_row, 2).number_format = moneda
        if lectura.iva_alicuotas:
            ws.append([])
            ws.append(["IVA por alícuota"])
            ws.cell(ws.max_row, 1).font = titulo
            ws.append(["Alícuota %", "Base imponible", "IVA"])
            for c in ws[ws.max_row]:
                c.font, c.fill = negrita, cabecera
            for x in lectura.iva_alicuotas:
                ws.append([x.alicuota, x.base, x.importe])
                for col in (2, 3):
                    ws.cell(ws.max_row, col).number_format = moneda
        if lectura.tributos:
            ws.append([])
            ws.append(["Otros tributos"])
            ws.cell(ws.max_row, 1).font = titulo
            ws.append(["Tributo", "Base imponible", "Importe"])
            for c in ws[ws.max_row]:
                c.font, c.fill = negrita, cabecera
            for x in lectura.tributos:
                ws.append([f"{x.codigo} - {x.descripcion}" if x.codigo else x.descripcion, x.base, x.importe])
                for col in (2, 3):
                    ws.cell(ws.max_row, col).number_format = moneda
        ws.append([])
        ws.append(["Archivo", lectura.archivo])
        ws.append(["Leído con", {"ocr": "OCR (foto o escaneo)", "ia": "IA (Gemini) de la imagen", "pdf": "texto del PDF", "planilla": "planilla"}[lectura.metodo]])
        anchos(ws, {1: 26, 2: 30})

        wd = wb.create_sheet("Detalle")
        wd.append(["Código", "Descripción", "Cantidad", "Precio unitario", "Alícuota IVA %", "Importe"])
        for c in wd[1]:
            c.font, c.fill = negrita, cabecera
        for x in lectura.items:
            wd.append([x.codigo or None, x.descripcion, x.cantidad, x.precio, x.alicuota, x.importe])
            for col in (4, 6):
                wd.cell(wd.max_row, col).number_format = moneda
        ultima = wd.max_row
        wd.append([None, "Total del detalle", None, None, None, f"=SUM(F2:F{max(ultima, 2)})" if lectura.items else 0])
        wd.cell(wd.max_row, 2).font = negrita
        wd.cell(wd.max_row, 6).number_format = moneda
        wd.cell(wd.max_row, 6).font = negrita
        fila_suma = wd.max_row
        wd.append([None, "Neto gravado del comprobante", None, None, None, f"=Comprobante!B{filas_importes['neto_gravado']}"])
        wd.cell(wd.max_row, 6).number_format = moneda
        wd.append([None, "Diferencia", None, None, None, f"=F{wd.max_row}-F{fila_suma}"])
        wd.cell(wd.max_row, 6).number_format = moneda
        anchos(wd, {2: 34})
        wd.freeze_panes = "A2"

    wv = wb.create_sheet("Verificación")
    wv.append(["Estado", "Dato", "Detalle"])
    for c in wv[1]:
        c.font, c.fill = negrita, cabecera
    nombres = {**ETIQUETAS_ENCABEZADO, **ETIQUETAS_TOTALES, "items": "Detalle", "hojas": "Hojas"}
    nombres.update({f"tributo_{i}": x.descripcion or "Otros tributos" for i, x in enumerate(lectura.tributos)})
    nombres.update({f"iva_{i}": f"IVA {_fmt_alicuota(x.alicuota)}".strip() for i, x in enumerate(lectura.iva_alicuotas)})
    for x in lectura.verificaciones or verificar(lectura):
        wv.append([{"ok": "Bien", "aviso": "Revisar", "error": "Error"}[x.nivel], nombres.get(x.campo, x.campo), x.mensaje])
        wv.cell(wv.max_row, 1).fill = PatternFill("solid", fgColor=colores[x.nivel])
        wv.cell(wv.max_row, 3).alignment = Alignment(wrap_text=True, vertical="top")
    for aviso in lectura.avisos:
        wv.append(["Nota", "", aviso])
    wv.column_dimensions["A"].width = 10
    wv.column_dimensions["B"].width = 22
    wv.column_dimensions["C"].width = 100

    if lectura.texto:
        wt = wb.create_sheet("Texto leído")
        wt.append(["Lo que se leyó del archivo, línea por línea"])
        wt["A1"].font = negrita
        for linea in lectura.texto.splitlines():
            if linea.strip():
                wt.append([linea])
        wt.column_dimensions["A"].width = 90

    salida = io.BytesIO()
    wb.save(salida)
    return salida.getvalue()
