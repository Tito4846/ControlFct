"""Lo que se sube a Xubio, leído a comprobantes: el CSV de «Mis Comprobantes» (ARCA)
o el .xls del Conversor. Acá no se habla con Xubio. También arma el mismo archivo solo con
algunos comprobantes, para lo que importa el bot.
"""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from ..auditor.csv_arca import _norm, _numero
from ..auditor.csv_original import CsvArcaIlegible, _celdas, _texto, contenido_csv, zip_como_arca
from ..extraccion.conversor.exportar import COLUMNAS_COMPRAS, COLUMNAS_IMPORTACION, LETRAS_ARCA
from ..extraccion.conversor.tipos_xubio import _POR_CODIGO, FACTURA, NOTA_CREDITO, NOTA_DEBITO, RECIBO, TIQUE

# Los que `_POR_CODIGO` no tiene: servicios públicos (se cargan como facturas), exportación,
# y los tiques nota de crédito o débito.
_CODIGOS = {
    **_POR_CODIGO, 17: FACTURA, 18: FACTURA, 19: FACTURA, 20: NOTA_DEBITO, 21: NOTA_CREDITO, 109: TIQUE,
    110: NOTA_CREDITO, 117: NOTA_DEBITO,
}
_LETRAS = {
    **LETRAS_ARCA,
    **dict.fromkeys((17, 112, 115, 201, 202, 203), "A"),
    **dict.fromkeys((18, 113, 116, 206, 207, 208), "B"),
    **dict.fromkeys((109, 114, 117, 211, 212, 213), "C"),
}
MIPYME = frozenset({201, 202, 203, 206, 207, 208, 211, 212, 213})
_PESOS = {"", "$", "pes", "ars", "peso", "pesos", "pesos argentinos", "peso argentino"}

# Los que la API de Xubio deja crear (los demás van por el bot: ver ``enrutador``).
TIPOS_API = {FACTURA: 1, NOTA_DEBITO: 2, NOTA_CREDITO: 3, RECIBO: 6}


@dataclass
class Renglon:
    importe: float  # neto
    iva: float = 0.0
    exento: float = 0.0
    producto: str = ""  # nombre en Xubio; vacío: el más usado
    descripcion: str = ""
    centro: str = ""
    cantidad: float = 1.0


@dataclass
class Comprobante:
    tipo: str = ""  # uno de TIPOS_XUBIO
    numero: str = ""  # «A-00001-00000005»
    fecha: str = ""  # aaaa-mm-dd
    vence: str = ""
    fecha_fiscal: str = ""
    nombre: str = ""  # del proveedor o cliente
    documento: str = ""  # CUIT, CUIL o DNI, solo dígitos
    mipyme: bool = False
    cae: str = ""
    descripcion: str = ""
    renglones: list[Renglon] = field(default_factory=list)
    percepciones: list[tuple[str, float]] = field(default_factory=list)
    moneda: str = ""  # solo si no es en pesos
    limite: str = ""  # por qué la API no puede con este (el bot sí)
    problema: str = ""  # por qué no se puede cargar
    origen: int = 0  # su renglón en el CSV o su NUMERODECONTROL en el .xls

    @property
    def letra(self) -> str:
        return self.numero[0] if re.match(r"[A-Z]-", self.numero) else ""

    @property
    def total(self) -> float:
        return round(sum(r.importe + r.iva + r.exento for r in self.renglones) + sum(i for _, i in self.percepciones), 2)


class ArchivoInvalido(ValueError):
    """No es el archivo que se espera."""


def _fecha(v: Any) -> str:
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d")
    texto = str(v or "").strip()[:10]
    for formato in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(texto, formato).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return ""


def _es_pesos(moneda: Any) -> bool:
    return _norm(moneda or "") in _PESOS


def dato_malo(c: Comprobante, completo: bool = True) -> str:
    """Lo que ya se sabe que está mal, antes de tocar Xubio («» si nada)."""
    if not c.fecha:
        return "no tiene fecha"
    if not completo:
        return ""
    if not re.fullmatch(r"(?:[A-Z]-)?\d{5}-\d{8}", c.numero):
        return "el número no tiene la forma 00001-00000001"
    return "" if c.renglones else "no tiene importes"


def _lineas(texto: str) -> list[str]:
    """Los mismos renglones que ``bytes.splitlines`` (el de ``str`` corta en más lugares)."""
    return re.split(r"\r\n|\r|\n", texto)


# --- CSV de ARCA -----------------------------------------------------------------


def leer_csv_arca(contenido: bytes) -> list[Comprobante]:
    try:
        lineas = _lineas(_texto(contenido_csv(contenido)))
    except CsvArcaIlegible as exc:
        raise ArchivoInvalido(str(exc)) from exc
    inicio = next((i for i, x in enumerate(lineas[:10]) if "tipo de comprobante" in _norm(x) and "punto de venta" in _norm(x)), None)
    if inicio is None:
        raise ArchivoInvalido("El CSV no tiene el encabezado de «Mis Comprobantes» de ARCA.")
    # «Recibidos» trae el CUIT del emisor y también el del receptor (la propia empresa). La
    # contraparte es la que viene con su denominación; el otro lado queda con su título entero.
    titulos = [_norm(t) for t in _celdas(lineas[inicio])]
    lado = next((x for x in ("emisor", "receptor") if f"denominacion {x}" in titulos), "receptor")
    titulos = [t.removesuffix(f" {lado}") for t in titulos]
    salida = []
    for n, linea in enumerate(lineas[inicio + 1:], start=inicio + 1):
        celdas = _celdas(linea)
        if len(celdas) < len(titulos) or [_norm(x) for x in celdas[:2]] == [_norm(x) for x in _celdas(lineas[inicio])[:2]]:
            continue
        fila = dict(zip(titulos, celdas, strict=False))
        c = _de_arca(fila)
        c.origen = n
        salida.append(c)
    return salida


def recortar_csv_arca(nombre: str, contenido: bytes, origenes: set[int]) -> tuple[str, bytes]:
    """(nombre, .zip) con el encabezado y solo esos renglones, copiados tal cual: Xubio no
    acepta un CSV reescrito. Si van todos, el .zip de ARCA queda sin tocar."""
    crudo = contenido_csv(contenido)
    lineas = crudo.splitlines(keepends=True)
    datos = {c.origen for c in leer_csv_arca(contenido)}
    inicio = min(datos)
    csv = b"".join(x for i, x in enumerate(lineas) if i < inicio or i in origenes)
    if contenido.startswith(b"PK"):
        if origenes >= datos:
            return nombre, contenido
        if armado := zip_como_arca(contenido, csv):
            return nombre, armado
    buffer = io.BytesIO()
    base = re.sub(r"\.(csv|zip)$", "", nombre, flags=re.IGNORECASE)
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{base}.csv", csv)
    return f"{base}.zip", buffer.getvalue()


def _de_arca(fila: dict[str, str]) -> Comprobante:
    # Las notas de crédito van en positivo (Xubio les da vuelta el signo). Un importe
    # negativo suelto adentro de una factura sigue restando.
    signo = -1 if (_numero(fila.get("imp. total")) or 0) < 0 else 1

    def n(*nombres: str) -> float:
        return next((signo * (_numero(fila[x]) or 0.0) for x in nombres if x in fila), 0.0)

    m = re.match(r"\s*(\d+)", fila.get("tipo de comprobante", ""))
    codigo = int(m.group(1)) if m else 0
    letra = _LETRAS.get(codigo, "")
    pv, nro = _numero(fila.get("punto de venta")), _numero(fila.get("numero desde"))
    c = Comprobante(
        tipo=_CODIGOS.get(codigo, ""),
        numero=f"{letra + '-' if letra else ''}{int(pv or 0):05d}-{int(nro or 0):08d}",
        fecha=_fecha(fila.get("fecha de emision")),
        nombre=fila.get("denominacion", "").strip(),
        documento=re.sub(r"\D", "", fila.get("nro. doc.", "")).lstrip("0"),
        mipyme=codigo in MIPYME,
        cae=re.sub(r"\D", "", fila.get("cod. autorizacion", "")),
    )
    c.vence = c.fecha_fiscal = c.fecha
    if not c.tipo:
        c.problema = f"no se reconoce el tipo de comprobante {codigo or '(vacío)'} de ARCA"
        return c
    if not _es_pesos(fila.get("moneda")):
        c.moneda = fila.get("moneda", "").strip()
        return c

    total = n("imp. total")
    tributos = n("otros tributos")
    for a in ("21", "10,5", "27", "2,5", "5"):
        if neto := n(f"imp. neto gravado iva {a}%"):
            c.renglones.append(Renglon(importe=neto, iva=n(f"iva {a}%")))
    exento = round(n("imp. neto gravado iva 0%") + n("imp. neto no gravado") + n("imp. op. exentas"), 2)
    if not c.renglones and not exento:
        # Factura C y similares: ARCA solo informa el total.
        if n("total iva"):
            c.limite = "ARCA no informa el IVA por alícuota y la API de Xubio lo pide"
            return c
        exento = round(total - tributos, 2)
    if exento:
        c.renglones.append(Renglon(importe=exento))
    if tributos:
        c.percepciones.append(("", tributos))  # ARCA no dice de qué son
    if total and abs(c.total - total) > 1:
        c.problema = f"los importes de ARCA no suman el total ({c.total:.2f} contra {total:.2f}): cargalo a mano"
    return c


# --- .xls del Conversor -------------------------------------------------------------


def leer_xls(contenido: bytes, operacion: str) -> list[Comprobante]:
    import pandas as pd

    try:
        hojas = pd.read_excel(io.BytesIO(contenido), sheet_name=None, dtype=object, engine="xlrd")
    except Exception as exc:
        raise ArchivoInvalido("No se pudo leer el Excel: generalo de nuevo desde el Conversor.") from exc
    tabla = next(iter(hojas.values()))
    compras = operacion == "Compras"
    esperadas = COLUMNAS_COMPRAS if compras else COLUMNAS_IMPORTACION
    if faltan := [x for x in esperadas if x not in tabla.columns]:
        raise ArchivoInvalido(f"El Excel no es el de {operacion} del Conversor (falta la columna {faltan[0]}).")

    def texto(v) -> str:
        return "" if v is None or pd.isna(v) else str(v).strip()

    comprobantes: dict[int, Comprobante] = {}
    for _, f in tabla.iterrows():
        control = _numero(f["NUMERODECONTROL"])
        if control is None:
            continue
        if texto(f["TIPO"]) or texto(f["NUMERO"]):  # la cabecera
            vence = f["VENCIMIENTODELPAGO" if compras else "VENCIMIENTODELCOBRO"]
            c = Comprobante(
                tipo=texto(f["TIPO"]), numero=texto(f["NUMERO"]).upper(), fecha=_fecha(None if pd.isna(f["FECHA"]) else f["FECHA"]),
                vence=_fecha(None if pd.isna(vence) else vence), nombre=texto(f["PROVEEDOR" if compras else "CLIENTE"]),
                descripcion=texto(f["OBSERVACIONES"]),
            )
            c.vence = c.vence or c.fecha
            c.fecha_fiscal = (_fecha(None if pd.isna(f["FECHAFISCAL"]) else f["FECHAFISCAL"]) if compras else "") or c.fecha
            if not _es_pesos(texto(f["MONEDA"])):
                c.moneda = texto(f["MONEDA"])
            comprobantes[int(control)] = c
            continue
        c = comprobantes.get(int(control))
        importe = _numero(f["IMPORTE"])
        if c is None or importe is None:
            continue
        nombre = texto(f["PRODUCTOSERVICIOPERCEPCION" if compras else "PRODUCTOSERVICIO"])
        # En Compras, los impuestos y percepciones son renglones sin precio.
        if compras and _numero(f["PRECIO"]) is None and _numero(f["IVA"]) is None:
            c.percepciones.append((nombre, importe))
            continue
        iva = _numero(f["IVA"]) or 0.0
        c.renglones.append(Renglon(
            importe=importe,
            # Compras lo trae en pesos; Ventas, la alícuota.
            iva=iva if compras else round(importe * iva / 100, 2),
            exento=(_numero(f["EXENOGRAV"]) or 0.0) if compras else 0.0,
            producto="" if _norm(nombre) == "segun factura" else nombre,
            descripcion=texto(f["PRODUCTOOBSERVACION"]), centro=texto(f["CENTRODECOSTO"]),
            cantidad=_numero(f["CANTIDAD"]) or 1.0,
        ))
    if not compras and "Impuestos y percepciones" in hojas:
        for _, f in hojas["Impuestos y percepciones"].iterrows():
            m = re.match(r"Comprobante (\d+)", texto(f["DETALLE"]))
            c = comprobantes.get(int(m.group(1)) if m else 1)
            if c is not None and (importe := _numero(f["IMPORTE"])):
                c.percepciones.append((texto(f["CONCEPTO"]), importe))
    if not comprobantes:
        raise ArchivoInvalido("El Excel no tiene comprobantes.")
    for control, c in comprobantes.items():
        c.origen = control
    return list(comprobantes.values())


def recortar_xls(nombre: str, contenido: bytes, operacion: str, origenes: set[int]) -> tuple[str, bytes]:
    """El .xls del Conversor solo con esos comprobantes. Si van todos, queda sin tocar."""
    import pandas as pd

    from ..extraccion.conversor.exportar import _xls
    from ..extraccion.conversor.plantilla_xls import PLANTILLA_COMPRAS, rellenar

    if origenes >= {c.origen for c in leer_xls(contenido, operacion)}:
        return nombre, contenido
    hojas = pd.read_excel(io.BytesIO(contenido), sheet_name=None, dtype=object, engine="xlrd")
    nuevos = {viejo: n for n, viejo in enumerate(sorted(origenes), start=1)}

    def filas(tabla) -> list[list]:
        return [[None if pd.isna(v) else v for v in f] for f in tabla.itertuples(index=False)]

    principal = next(iter(hojas.values()))
    columna = list(principal.columns).index("NUMERODECONTROL")
    quedan = [[str(x) for x in principal.columns]]
    for f in filas(principal):
        control = _numero(f[columna])
        if control is not None and int(control) in nuevos:
            f[columna] = nuevos[int(control)]
            quedan.append(f)
    if operacion == "Compras":
        return nombre, rellenar(PLANTILLA_COMPRAS, quedan, {4, 5, 8})
    salida = [("Sheet0", quedan, {4, 5}, {14, 15, 16})]
    if (impuestos := hojas.get("Impuestos y percepciones")) is not None:
        suyos = []
        for f in filas(impuestos):
            m = re.match(r"Comprobante (\d+)(.*)", str(f[2] or ""))
            if m and int(m[1]) in nuevos:
                suyos.append([*f[:2], f"Comprobante {nuevos[int(m[1])]}{m[2]}", *f[3:]])
        if suyos:
            salida.append(("Impuestos y percepciones", [list(impuestos.columns), *suyos], set(), {3}))
    return nombre, _xls(salida)
