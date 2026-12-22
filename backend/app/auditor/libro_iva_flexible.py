"""Lectura flexible del Libro IVA propio (clientes sin Xubio).

Los Libros IVA de Ventas y Compras llegan de sistemas distintos (Crystal Reports,
Tango, Bejerman, Xubio) o editados a mano en Excel: los títulos cambian («Nro. De
comprobante», «Nro comprobante», «Comprobante»), aparecen columnas sin título,
títulos repetidos («Perc» y «perc») y filas de título más abajo. En vez de exigir
los títulos exactos, se deduce qué es cada columna:

1. La fila de títulos: la de más celdas de texto entre las primeras 15.
2. Por el título, normalizado (minúsculas, sin tildes, puntos ni «de») contra una
   lista de sinónimos.
3. Por el contenido, para lo que no se reconoció por título: CUIT, comprobante y
   fecha por su forma; el total, la columna que da la suma de las demás; el IVA de
   cada alícuota, por el cociente con el neto. El cociente también manda sobre el
   título: hay sistemas que exportan cambiados los títulos de 10,5 y 27.

Después cada fila se sanea: tipo FC / NC / ND, comprobante «A0003-00000010»,
importes como números y las notas de crédito siempre en negativo (sin invertir
las que ya vienen así). El documento no descarta filas: hay sistemas que exportan
el DNI del consumidor final con formato de CUIT («38-422680-0») y no cumple el
dígito verificador.

Sale una tabla con las columnas internas del cruce (``COLUMNAS``). Solo es
ilegible si no queda ningún comprobante válido.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import pandas as pd

from ..core.errors import ArchivoIlegible

# Campo -> columna interna del cruce (ver cruce_fo: «Tipo SF», «ImpNeto»…), en el
# orden de la hoja «Libro Iva» del programa original (27% antes que 10,5%).
COLUMNAS: dict[str, str] = {
    "fecha": "Fecha", "tipo": "Tipo SF", "comprobante": "Comprobante SF", "razon_social": "Proveedor",
    "cat": "Cat", "cuit": "CUIT", "neto": "ImpNeto", "exento": "No Gravado Exento",
    "iva_21": "IVA 21%", "iva_27": "IVA 27%", "iva_105": "IVA 10.5%", "iva_525": "IVA 5.25%",
    "iva_25": "IVA 2.5%", "iva_no_d": "IVA NO D", "perc_iva": "Perc. IVA", "perc_ib": "Perc. IIBB",
    "percepciones": "Otras Perc", "total": "Total",
}
# Títulos del archivo que se guarda (y que se vuelve a leer con este mismo lector).
TITULOS_GUARDADO: dict[str, str] = {
    "fecha": "Fecha", "tipo": "Tipo", "comprobante": "Nro comprobante", "razon_social": "Razon Social",
    "cat": "Cat", "cuit": "CUIT", "neto": "Importe Neto", "exento": "Exento", "iva_21": "Iva 21",
    "iva_105": "Iva 10,5", "iva_27": "Iva 27", "iva_525": "Iva 5,25", "iva_25": "Iva 2,5",
    "iva_no_d": "Iva No D", "perc_iva": "Perc Iva", "perc_ib": "Perc IB", "percepciones": "Otras Perc",
    "total": "Total",
}
IMPORTES = ("neto", "exento", "iva_21", "iva_105", "iva_27", "iva_525", "iva_25", "iva_no_d",
            "perc_iva", "perc_ib", "percepciones", "total")
ALICUOTAS = {"iva_21": 0.21, "iva_105": 0.105, "iva_27": 0.27, "iva_525": 0.0525, "iva_25": 0.025}
# Varias columnas del mismo campo se suman («Perc» y «perc», «Otras perc»…).
SE_SUMAN = {"exento", "iva_no_d", "perc_iva", "perc_ib", "percepciones"}
# Sin estos no se puede cruzar con ARCA.
OBLIGATORIOS = ("fecha", "comprobante", "total")

# Títulos normalizados (ver `normalizar_titulo`) de cada campo.
SINONIMOS: dict[str, set[str]] = {
    "fecha": {"fecha", "fecha comprobante", "fecha emision", "fecha cbte", "fec", "fecha factura", "fecha comp",
              "fecha documento"},
    "tipo": {"tipo", "tipo comprobante", "tipo cbte", "tipo comp", "tipo sf", "tc", "comprobante tipo", "tipo factura",
             "tipo doc comprobante", "cod comprobante", "tipo documento comprobante"},
    "comprobante": {"nro comprobante", "numero comprobante", "nro cbte", "comprobante", "n comprobante", "nro comp",
                    "comprobante sf", "cbte", "comprobante nro", "numero factura", "nro factura", "nro", "numero",
                    "n", "comprobante numero"},
    "letra": {"letra", "ltr"},
    "pto_venta": {"pto venta", "punto venta", "pv", "pto vta", "punto vta", "sucursal"},
    "razon_social": {"razon social", "proveedor", "cliente", "denominacion", "nombre", "razon social proveedor",
                     "razon social cliente", "apellido nombre", "nombre razon social", "denominacion comprador",
                     "denominacion vendedor"},
    "cat": {"cat", "categoria", "cond iva", "condicion iva", "situacion iva", "sit iva", "categoria iva", "resp iva",
            "tipo responsable", "condicion"},
    "cuit": {"cuit", "cuit cuil", "cuil", "cuit dni", "nro documento", "documento", "doc", "nro doc",
             "numero documento", "cuit proveedor", "cuit cliente", "nro cuit", "dni cuit"},
    "neto": {"importe neto", "neto", "neto gravado", "gravado", "imp neto", "neto grav", "importe gravado",
             "subtotal gravado", "neto gravado total", "neto total"},
    "exento": {"exento", "exentos", "no gravado", "no gravado exento", "exento no gravado", "op exentas", "exentas",
               "conceptos no gravados", "importe exento", "imp exento", "no grav exento", "neto no gravado"},
    "iva_21": {"iva 21", "iva21"},
    "iva_105": {"iva 105", "iva105"},
    "iva_27": {"iva 27", "iva27"},
    "iva_525": {"iva 525", "iva 5", "iva525"},
    "iva_25": {"iva 25", "iva25"},
    "iva_no_d": {"iva no d", "iva no discriminado", "iva nd"},
    "perc_iva": {"perc iva", "percepcion iva", "percepciones iva", "perc iva rg 3337", "ret perc iva"},
    "perc_ib": {"perc ib", "perc iibb", "percepcion iibb", "percepciones iibb", "perc ingresos brutos", "iibb",
                "perc ib bs as", "ingresos brutos", "percepcion ingresos brutos"},
    "percepciones": {"perc", "percepcion", "percepciones", "otras perc", "otras percepciones", "otros tributos",
                     "otros impuestos", "impuestos internos", "imp internos"},
    "total": {"total", "importe total", "total comprobante", "imp total", "total factura", "total general"},
}
_POR_TITULO = {t: campo for campo, ts in SINONIMOS.items() for t in ts}
_CONECTORES = {"de", "del", "la", "el", "los", "las", "y"}


class LibroIlegible(ArchivoIlegible):
    """El Libro IVA no tiene comprobantes que se puedan cruzar."""


@dataclass
class LibroLeido:
    tabla: pd.DataFrame  # con las columnas de COLUMNAS
    fila_titulos: int
    columnas: dict[str, list[str]]  # campo -> títulos del archivo de donde salió
    descartadas: int = 0
    avisos: list[str] = field(default_factory=list)

    def para_guardar(self) -> pd.DataFrame:
        """Con los títulos de TITULOS_GUARDADO (los vuelve a leer este mismo lector)."""
        return self.tabla.rename(columns={COLUMNAS[c]: TITULOS_GUARDADO[c] for c in COLUMNAS})


# --- Títulos -----------------------------------------------------------------------


def normalizar_titulo(texto) -> str:
    """«Nro. De comprobante» -> «nro comprobante»; «Iva 10,5 %» -> «iva 105»."""
    if texto is None or (isinstance(texto, float) and pd.isna(texto)):
        return ""
    s = unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"(\d)[.,](\d)", r"\1\2", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(p for p in s.split() if p not in _CONECTORES)


def _es_texto(v) -> bool:
    if v is None or isinstance(v, (int, float, datetime, date, pd.Timestamp)):
        return False
    s = str(v).strip()
    return bool(s) and s.lower() != "nan" and _numero(s) is None and _fecha(s) is None


def fila_de_titulos(crudo: pd.DataFrame, filas: int = 15) -> int:
    """La fila con más celdas de texto entre las primeras `filas` (la primera si empatan)."""
    mejor, cuantas = 0, -1
    for i in range(min(filas, len(crudo))):
        n = sum(_es_texto(v) for v in crudo.iloc[i].tolist())
        if n > cuantas:
            mejor, cuantas = i, n
    return mejor


def es_libro_propio(crudo: pd.DataFrame) -> bool:
    """El Libro IVA del sistema del cliente: con número de comprobante e importe neto
    entre sus títulos («Nro. De comprobante», «Importe neto»…). El de Xubio no los tiene."""
    if crudo.empty:
        return False
    titulos = {normalizar_titulo(v) for v in crudo.iloc[fila_de_titulos(crudo)].tolist()}
    return bool(titulos & {"nro comprobante", "numero comprobante", "n comprobante", "comprobante sf"}) and bool(
        titulos & {"importe neto", "imp neto", "neto gravado"}
    )


def _titulo_util(v) -> bool:
    t = "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v).strip()
    return bool(t) and t.lower() != "nan" and not t.lower().startswith("unnamed")


def _campo_por_titulo(n: str) -> str | None:
    if n in _POR_TITULO:
        return _POR_TITULO[n]
    if n.startswith("perc") or n.startswith("percepcion"):
        if re.search(r"\biva\b", n):
            return "perc_iva"
        if re.search(r"\b(ib|iibb|brutos|arba|agip)\b", n):
            return "perc_ib"
        return "percepciones"
    if "cuit" in n.split():
        return "cuit"
    if "razon social" in n:
        return "razon_social"
    if m := re.fullmatch(r"iva (\d+)(?: .*)?", n):
        return {"21": "iva_21", "105": "iva_105", "27": "iva_27", "525": "iva_525", "5": "iva_525", "25": "iva_25"}.get(m.group(1))
    return None


# --- Valores -----------------------------------------------------------------------


def _numero(v) -> float | None:
    """1.234,56 / 1,234.56 / (12,00) / $ -5 / 26980320 -> float. Texto: None."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return None if pd.isna(v) else float(v)
    s = str(v).strip().replace("$", "").replace(" ", "")
    if not s or s in {"-", "--"}:
        return 0.0 if s else None
    negativo = s.startswith("-") or (s.startswith("(") and s.endswith(")")) or s.endswith("-")
    s = s.strip("()-+")
    if not re.fullmatch(r"\d[\d.,]*", s):
        return None
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".") if re.search(r",\d{1,2}$", s) or s.count(",") == 1 and not re.search(r",\d{3}$", s) else s.replace(",", "")
    elif s.count(".") > 1:
        s = s.replace(".", "")
    try:
        n = float(s)
    except ValueError:
        return None
    return -n if negativo else n


def _importe(v) -> float:
    n = _numero(v)
    return round(n, 2) if n is not None else 0.0


def _fecha(v) -> date | None:
    if v is None:
        return None
    if isinstance(v, pd.Timestamp):
        return None if pd.isna(v) else v.date()
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, (int, float)):
        if pd.isna(v) or not 20000 < v < 80000:  # número de serie de Excel
            return None
        return date(1899, 12, 30) + timedelta(days=int(v))
    s = str(v).strip().split(" ")[0]
    for patron, orden in ((r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", "amd"), (r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})", "dma")):
        if m := re.fullmatch(patron, s):
            a, b, c = (int(x) for x in m.groups())
            anio, mes, dia = (a, b, c) if orden == "amd" else (c if c > 99 else 2000 + c, b, a)
            try:
                return date(anio, mes, dia)
            except ValueError:
                return None
    return None


def _texto(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    s = str(v).strip()
    return "" if s.lower() in {"nan", "none", "nat"} else s


_RE_CUIT = re.compile(r"^\d{2}-?\d{6,8}-?\d$")
_RE_COMPROBANTE = re.compile(r"^[A-Z]?\s*-?\s*\d{4,5}-\d{8}$")
_RE_NUM_COMP = re.compile(r"([A-Z])?\s*-?\s*(\d{1,5})\s*[-/ ]\s*(\d{1,8})(?!\d)")
_CODIGOS_TIPO = {
    1: ("FC", "A"), 2: ("ND", "A"), 3: ("NC", "A"), 6: ("FC", "B"), 7: ("ND", "B"), 8: ("NC", "B"),
    11: ("FC", "C"), 12: ("ND", "C"), 13: ("NC", "C"), 51: ("FC", "M"), 52: ("ND", "M"), 53: ("NC", "M"),
    201: ("FC", "A"), 202: ("ND", "A"), 203: ("NC", "A"), 206: ("FC", "B"), 207: ("ND", "B"), 208: ("NC", "B"),
    211: ("FC", "C"), 212: ("ND", "C"), 213: ("NC", "C"),
}


def tipo_y_letra(texto: str) -> tuple[str, str]:
    """«NC» / «Nota de Crédito B» / «FA» / «3 - Nota de Crédito A» -> («NC», «B»)…
    Lo que no se reconoce queda como vino (y sin letra)."""
    s = _texto(texto).upper()
    if not s:
        return "", ""
    if m := re.match(r"^\s*0*(\d{1,3})\b", s):
        if int(m.group(1)) in _CODIGOS_TIPO:
            return _CODIGOS_TIPO[int(m.group(1))]
    plano = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    letra = ""
    sigla = re.sub(r"[\s/.]", "", plano)
    # «FC», «NC», «N/C» solos no traen letra (la C es de «factura» o «crédito»).
    if sigla not in {"FC", "NC", "ND", "FAC"}:
        if (m := re.search(r"(?:^|[\s\-_(])([ABCEM])(?:$|[\s\-_)])", plano)) or (m := re.fullmatch(r"(?:FC|FAC|NC|ND|F)-?([ABCEM])", sigla)):
            letra = m.group(1)
    # «Factura de Crédito electrónica MiPyMEs (FCE)» es una factura.
    if "FACTURA" in plano and "NOTA" not in plano:
        return "FC", letra
    if re.search(r"\bN\s*/?\s*C\b|CRED|^NC", plano):
        return "NC", letra
    if re.search(r"\bN\s*/?\s*D\b|DEB|^ND", plano):
        return "ND", letra
    if re.search(r"^F[ABCEM]?\b|^FC|FACT|TIQUE|TICKET", plano):
        return "FC", letra
    return s, letra


def comprobante(texto: str, letra: str = "", pto_venta: str = "") -> str:
    """«A0003-00000010», «A 3-10», «FC A 0003-00000010», «00003 00000010» -> «A0003-00000010».
    Sin punto de venta y número: «»."""
    s = _texto(texto).upper()
    m = _RE_NUM_COMP.search(s)
    if m:
        letra = m.group(1) or letra
        pv, num = m.group(2), m.group(3)
    elif (digitos := re.sub(r"\D", "", s)) and (pv := re.sub(r"\D", "", _texto(pto_venta))):
        num = digitos
    else:
        return ""
    if not int(num):
        return ""
    return f"{letra}{pv.zfill(4)}-{num.zfill(8)}"


def documento(v) -> str:
    """El CUIT con guiones si tiene 11 dígitos; si no, como vino (DNI, «38-422680-0»…)."""
    s = _texto(v)
    digitos = re.sub(r"\D", "", s)
    if len(digitos) == 11:
        return f"{digitos[:2]}-{digitos[2:10]}-{digitos[10]}"
    return s if digitos else ""


# --- Esquema por contenido -----------------------------------------------------------


def _proporcion(valores: list, prueba) -> float:
    llenos = [v for v in valores if _texto(v) or isinstance(v, (datetime, date, pd.Timestamp))]
    return sum(1 for v in llenos if prueba(v)) / len(llenos) if llenos else 0.0


def _es_cuit(v) -> bool:
    return bool(_RE_CUIT.match(_texto(v).replace(" ", "")))


def _es_comprobante(v) -> bool:
    return bool(_RE_COMPROBANTE.match(_texto(v).upper()))


def _es_fecha(v) -> bool:
    return isinstance(v, (datetime, date, pd.Timestamp)) or (isinstance(v, str) and _fecha(v) is not None)


def _es_numerica(serie: pd.Series) -> bool:
    llenos = [v for v in serie.tolist() if _texto(v)]
    return bool(llenos) and sum(_numero(v) is not None for v in llenos) / len(llenos) >= 0.9


def _alicuota_por_cociente(iva: pd.Series, neto: pd.Series, otras_iva: pd.DataFrame) -> str | None:
    """La alícuota de una columna de IVA por su cociente con el neto, en las filas donde
    es el único IVA (si hay dos alícuotas en la factura, el cociente no dice nada)."""
    sola = (iva.abs() > 0.009) & (neto.abs() > 0.009)
    if not otras_iva.empty:
        sola &= (otras_iva.abs() <= 0.009).all(axis=1)
    if sola.sum() == 0:
        return None
    cocientes = (iva[sola] / neto[sola]).abs()
    for campo, alicuota in ALICUOTAS.items():
        if ((cocientes - alicuota).abs() <= 0.002).mean() >= 0.8:
            return campo
    return None


def deducir_esquema(tabla: pd.DataFrame) -> tuple[dict[str, list[str]], list[str]]:
    """Campo -> columnas de `tabla` (títulos ya limpios y sin repetir)."""
    avisos: list[str] = []
    asignado: dict[str, list[str]] = {}
    libres: list[str] = []
    # 1) Por título.
    for col in tabla.columns:
        campo = _campo_por_titulo(normalizar_titulo(re.sub(r"_\d+$", "", col)))
        if campo and (campo in SE_SUMAN or campo not in asignado):
            asignado.setdefault(campo, []).append(col)
        else:
            libres.append(col)

    muestra = tabla.head(20)
    # 2) Por contenido: lo que tiene forma de CUIT, comprobante o fecha.
    for campo, prueba in (("cuit", _es_cuit), ("comprobante", _es_comprobante), ("fecha", _es_fecha)):
        if campo in asignado:
            continue
        for col in libres:
            if _proporcion(muestra[col].tolist(), prueba) >= 0.6:
                asignado[campo] = [col]
                libres.remove(col)
                avisos.append(f"«{col}» se tomó como {campo} por su contenido.")
                break

    numeros = {c: tabla[c].map(_importe) for c in tabla.columns if _es_numerica(tabla[c])}
    # El total: la columna que es la suma de las demás columnas de importes.
    if "total" not in asignado:
        importes = [c for campo in IMPORTES if campo != "total" for c in asignado.get(campo, [])]
        candidatas = [c for c in libres if c in numeros]
        for col in candidatas:
            otras = [c for c in importes + candidatas if c != col and c in numeros]
            if not otras:
                continue
            suma = sum(numeros[c] for c in otras)
            con_valor = numeros[col].abs() > 0.009
            if con_valor.sum() and ((numeros[col][con_valor] - suma[con_valor]).abs() <= 0.05).mean() >= 0.8:
                asignado["total"] = [col]
                libres.remove(col)
                avisos.append(f"«{col}» se tomó como total: es la suma de las demás columnas.")
                break

    # El IVA de cada alícuota por el cociente con el neto: manda sobre el título.
    neto_cols = asignado.get("neto", [])
    if len(neto_cols) == 1 and neto_cols[0] in numeros:
        neto = numeros[neto_cols[0]]
        de_iva = [(campo, asignado[campo][0]) for campo in ALICUOTAS if campo in asignado]
        de_iva += [(None, c) for c in libres if c in numeros]
        todas = [c for _, c in de_iva]
        por_cociente: dict[str, str] = {}
        for _, col in de_iva:
            otras = pd.DataFrame({c: numeros[c] for c in todas if c != col})
            if (campo := _alicuota_por_cociente(numeros[col], neto, otras)) and campo not in por_cociente:
                por_cociente[campo] = col
        if por_cociente:
            usadas = set(por_cociente.values())
            nuevo = dict(por_cociente)
            # Las de IVA sin evidencia se quedan con su título si quedó libre, o con
            # el que dejó la columna que se movió (títulos de 10,5 y 27 cambiados).
            sobrantes = [campo for campo, _ in de_iva if campo and campo not in nuevo]
            for campo, col in de_iva:
                if col in usadas or campo is None:
                    continue
                destino = campo if campo not in nuevo else next((s for s in sobrantes if s not in nuevo), None)
                if destino:
                    nuevo[destino] = col
            for campo in ALICUOTAS:
                asignado.pop(campo, None)
            for campo, col in nuevo.items():
                asignado[campo] = [col]
                if col in libres:
                    libres.remove(col)
            for campo, col in por_cociente.items():
                titulo_campo = _campo_por_titulo(normalizar_titulo(re.sub(r"_\d+$", "", col)))
                if titulo_campo and titulo_campo != campo:
                    avisos.append(f"«{col}» trae IVA al {ALICUOTAS[campo] * 100:g}%: se tomó así aunque el título diga otra cosa.")
    return asignado, avisos


# --- Lectura ------------------------------------------------------------------------


def _con_titulos(crudo: pd.DataFrame, fila: int) -> pd.DataFrame:
    """Los datos debajo de la fila de títulos, sin las columnas sin título y con los
    repetidos renombrados («Perc», «perc» -> «Perc_1», «perc_2»)."""
    titulos = crudo.iloc[fila].tolist()
    cuerpo = crudo.iloc[fila + 1:]
    columnas: dict[str, pd.Series] = {}
    vistos: dict[str, int] = {}
    repetidos = {n for n, k in pd.Series([normalizar_titulo(t) for t in titulos if _titulo_util(t)]).value_counts().items() if k > 1}
    for i, t in enumerate(titulos):
        if not _titulo_util(t):
            continue
        nombre = str(t).strip()
        n = normalizar_titulo(nombre)
        if n in repetidos:
            vistos[n] = vistos.get(n, 0) + 1
            nombre = f"{nombre}_{vistos[n]}"
        columnas[nombre] = cuerpo.iloc[:, i]
    return pd.DataFrame(columnas).reset_index(drop=True)


def leer(crudo: pd.DataFrame, nombre_archivo: str = "") -> LibroLeido:
    """El Libro IVA (todo el archivo, sin títulos: ``header=None``) -> LibroLeido."""
    archivo = f" «{nombre_archivo}»" if nombre_archivo else ""
    if crudo is None or crudo.dropna(how="all").empty:
        raise LibroIlegible(f"El Libro IVA{archivo} está vacío.")
    fila = fila_de_titulos(crudo)
    tabla = _con_titulos(crudo, fila)
    asignado, avisos = deducir_esquema(tabla)
    faltan = [c for c in OBLIGATORIOS if c not in asignado]
    if faltan:
        nombres = {"fecha": "la fecha", "comprobante": "el número de comprobante", "total": "el total"}
        raise LibroIlegible(
            f"No se encontró {', '.join(nombres[c] for c in faltan)} en el Libro IVA{archivo}. "
            "Revisá que tenga una fila de títulos (Fecha, Tipo, Nro comprobante, CUIT, Total…).",
            detalle={"faltan": faltan},
        )

    def valor(fila_datos: pd.Series, campo: str):
        cols = asignado.get(campo, [])
        return fila_datos[cols[0]] if cols else None

    filas: list[dict] = []
    descartadas = 0
    for _, f in tabla.iterrows():
        if f.isna().all():
            continue
        fecha = _fecha(valor(f, "fecha"))
        tipo, letra_tipo = tipo_y_letra(valor(f, "tipo")) if "tipo" in asignado else ("", "")
        texto_comp = _texto(valor(f, "comprobante"))
        if not tipo:
            tipo, letra_comp = tipo_y_letra(texto_comp) if re.search(r"[A-Za-z]{2}", texto_comp) else ("", "")
            letra_tipo = letra_tipo or letra_comp
        letra = _texto(valor(f, "letra")).upper()[:1] or letra_tipo
        comp = comprobante(texto_comp, letra, _texto(valor(f, "pto_venta")))
        if fecha is None or not comp or any("TOTAL" in _texto(f[c]).upper() for c in asignado.get("comprobante", [])):
            descartadas += 1
            continue
        importes = {campo: round(sum(_importe(f[c]) for c in asignado.get(campo, [])), 2) for campo in IMPORTES}
        if not any(importes.values()):
            descartadas += 1
            continue
        if "neto" not in asignado:
            otros = sum(v for k, v in importes.items() if k not in ("neto", "total"))
            importes["neto"] = round(importes["total"] - otros, 2)
        tipo = tipo or "FC"
        if tipo == "NC":
            # Unos sistemas las exportan en positivo y otros ya en negativo: van en negativo, sin invertir dos veces.
            importes = {k: (-v if v > 0 else v) for k, v in importes.items()}
        filas.append({
            "fecha": pd.Timestamp(fecha), "tipo": tipo, "comprobante": comp,
            "razon_social": _texto(valor(f, "razon_social")), "cat": _texto(valor(f, "cat")).upper(),
            "cuit": documento(valor(f, "cuit")), **importes,
        })
    if not filas:
        raise LibroIlegible(
            f"El Libro IVA{archivo} no tiene comprobantes que se puedan leer (con fecha, número y total).",
            detalle={"descartadas": descartadas},
        )
    if "tipo" not in asignado:
        avisos.append("No hay columna de tipo: los comprobantes sin «NC» o «ND» en el número se tomaron como facturas.")
    if "cuit" not in asignado:
        avisos.append("No hay columna de CUIT: el cruce va solo por número de comprobante.")
    sin_letra = sum(1 for r in filas if not r["comprobante"][:1].isalpha())
    if sin_letra:
        avisos.append(f"{sin_letra} comprobante(s) sin letra (A, B, C…): pueden no encontrarse en ARCA.")
    tabla_salida = pd.DataFrame(filas, columns=list(COLUMNAS)).rename(columns=COLUMNAS)
    return LibroLeido(tabla_salida, fila, asignado, descartadas, avisos)
