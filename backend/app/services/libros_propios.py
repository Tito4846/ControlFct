"""Libros IVA cargados a mano para los clientes sin Xubio (ver ``core.libro_propio``).

Se guardan como .xlsx (aunque lleguen como .xls o .csv) hasta que el control los
copia a su carpeta con el nombre que espera la auditoría.
"""

from __future__ import annotations

import io
import re
import uuid
from pathlib import Path

import pandas as pd

from ..auditor import libro_iva_flexible
from ..core import config

EXTENSIONES = (".xlsx", ".xls", ".csv")
MAX_BYTES = 20_000_000


class LibroPropioInvalido(Exception):
    def __init__(self, mensaje: str) -> None:
        super().__init__(mensaje)
        self.mensaje = mensaje


# Otros archivos que también traen fecha, comprobante y total, y se confunden con el
# Libro IVA: por el nombre y por títulos que el Libro IVA no tiene (ver `normalizar_titulo`).
_NOMBRES_AJENOS = (
    (re.compile(r"^aux\b|\bcontrol facturas\b"), "es un control que arma la app"),
    (re.compile(r"\bmis comprobantes\b"), "es el archivo «Mis Comprobantes» de ARCA"),
    (re.compile(r"\bpartidas arca\b"), "es el listado de faltantes de la app"),
    (re.compile(r"\bconversor facturas\b"), "es un Excel del Conversor de facturas"),
)
_TITULOS_AJENOS = (
    ({"estado conciliacion", "clave unica", "clave conciliacion", "diferencia iva", "diferencia monto"}, "es un control que arma la app"),
    ({"cod autorizacion", "nro doc emisor", "nro doc receptor", "denominacion emisor", "denominacion receptor"},
     "es el archivo «Mis Comprobantes» de ARCA"),
    ({"numerodecontrol"}, "es un Excel para importar en Xubio"),
)


def _es_otro_archivo(nombre: str, crudo: pd.DataFrame) -> str | None:
    """Qué es el archivo, si es uno de los que se confunden con el Libro IVA."""
    base = libro_iva_flexible.normalizar_titulo(Path(nombre).stem)
    for patron, que_es in _NOMBRES_AJENOS:
        if patron.search(base):
            return que_es
    titulos = {libro_iva_flexible.normalizar_titulo(v) for fila in crudo.head(15).values.tolist() for v in fila}
    return next((que_es for ajenos, que_es in _TITULOS_AJENOS if titulos & ajenos), None)


def _le_falta(leido: libro_iva_flexible.LibroLeido) -> str | None:
    """Con fecha, número y total solos puede ser un listado cualquiera (pagos, remitos):
    un Libro IVA dice además el IVA o el neto, y de quién es cada comprobante."""
    if not leido.columnas.keys() & {"neto", "iva_no_d", *libro_iva_flexible.ALICUOTAS}:
        return "no tiene columnas de neto ni de IVA"
    if not leido.columnas.keys() & {"cuit", "razon_social"}:
        return "no tiene columna de CUIT ni de razón social"
    return None


def _escribir(tabla: pd.DataFrame, ruta: Path) -> None:
    """El .xlsx que después se copia a la carpeta del cliente y se abre en Excel: la
    fecha como DD/MM/AAAA y columnas con ancho para que no se vea «###»."""
    from openpyxl.utils import get_column_letter

    with pd.ExcelWriter(ruta, engine="openpyxl") as w:
        tabla.to_excel(w, index=False, sheet_name="Libro IVA")
        ws = w.sheets["Libro IVA"]
        for i, titulo in enumerate(tabla.columns, start=1):
            serie = tabla[titulo]
            if pd.api.types.is_datetime64_any_dtype(serie):
                largo = 10
                for celda in ws[get_column_letter(i)][1:]:
                    celda.number_format = "DD/MM/YYYY"
            elif pd.api.types.is_numeric_dtype(serie):
                largo = max((len(f"{v:,.2f}") for v in serie.dropna()), default=4)
                for celda in ws[get_column_letter(i)][1:]:
                    celda.number_format = "#,##0.00"
            else:
                largo = int(serie.astype(str).str.len().max() or 0)
            ws.column_dimensions[get_column_letter(i)].width = min(max(largo, len(str(titulo))) + 3, 45)
        ws.freeze_panes = "A2"


def _carpeta() -> Path:
    carpeta = config.DATA_DIR / "libros_propios"
    carpeta.mkdir(parents=True, exist_ok=True)
    return carpeta


def _leer(nombre: str, contenido: bytes) -> pd.DataFrame:
    if nombre.lower().endswith(".csv"):
        for codificacion in ("utf-8-sig", "cp1252"):
            try:
                texto = contenido.decode(codificacion)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise LibroPropioInvalido(f"No se pudo leer «{nombre}».")
        separador = ";" if texto[:2000].count(";") > texto[:2000].count(",") else ","
        return pd.read_csv(io.StringIO(texto), header=None, sep=separador, dtype=object)
    return pd.read_excel(io.BytesIO(contenido), header=None)


def periodo_de_nombre(nombre: str) -> dict:
    """Lo que dice el nombre del archivo que exporta el sistema, por ejemplo
    «Libro IVA COMPRAS-msf-202611-al 24112026.xlsx»: operación «Compras» y
    período del 01/11/2026 al 24/11/2026. Lo que no se encuentra no viene."""
    import calendar
    from datetime import date

    base = Path(nombre or "").stem
    salida: dict = {}
    mayus = base.upper()
    if "COMPRA" in mayus and "VENTA" not in mayus:
        salida["operacion"] = "Compras"
    elif "VENTA" in mayus and "COMPRA" not in mayus:
        salida["operacion"] = "Ventas"

    hasta = None
    m_al = re.search(r"al\s*(\d{2})[-/.]?(\d{2})[-/.]?(\d{4})", base, re.IGNORECASE)
    if m_al:
        try:
            hasta = date(int(m_al.group(3)), int(m_al.group(2)), int(m_al.group(1)))
        except ValueError:
            hasta = None
    anio = mes = None
    for m in re.finditer(r"(?<!\d)(20\d{2})(0[1-9]|1[0-2])(?!\d)", base[: m_al.start()] if m_al else base):
        anio, mes = int(m.group(1)), int(m.group(2))
    if anio is None and hasta is not None:
        anio, mes = hasta.year, hasta.month
    if anio is None:
        return salida
    ultimo = date(anio, mes, calendar.monthrange(anio, mes)[1])
    if hasta is None or not (date(anio, mes, 1) <= hasta <= ultimo):
        hasta = ultimo
    salida["desde"] = f"01/{mes:02d}/{anio}"
    salida["hasta"] = hasta.strftime("%d/%m/%Y")
    return salida


def operacion_de_contenido(tabla: pd.DataFrame) -> str | None:
    """«Ventas» o «Compras» según la numeración de los comprobantes: los que emite el
    cliente salen de pocos puntos de venta y con números corridos; los que recibe, de
    muchos proveedores y salteados. None si no alcanza para decidir."""
    partes = tabla["Comprobante SF"].str.extract(r"^([A-Z]?)(\d+)-(\d+)$")
    d = pd.DataFrame({"tipo": tabla["Tipo SF"], "letra": partes[0], "pv": partes[1], "n": pd.to_numeric(partes[2])})
    d = d.dropna().drop_duplicates().sort_values("n")
    if len(d) < 5:
        return None
    saltos = d.groupby(["tipo", "letra", "pv"])["n"].diff().dropna()
    corridos = (saltos == 1).sum() / len(d)
    if corridos >= 0.6:
        return "Ventas"
    return "Compras" if corridos <= 0.35 and d["pv"].nunique() >= 4 else None


def guardar(nombre: str, contenido: bytes) -> dict:
    """Lee el Libro IVA del sistema del cliente (ver auditor.libro_iva_flexible) y lo guarda.
    Devuelve ``{"id", "nombre", "filas"}`` y, si el nombre lo dice, ``operacion``,
    ``desde`` y ``hasta`` (ver `periodo_de_nombre`). Si el nombre no dice la operación,
    sale del contenido; si dicen cosas distintas, va ``duda`` y no va ``operacion``."""
    nombre = Path(nombre or "libro.xlsx").name
    if not nombre.lower().endswith(EXTENSIONES):
        raise LibroPropioInvalido(f"«{nombre}» no es un Excel (.xlsx o .xls) ni un .csv.")
    if not contenido:
        raise LibroPropioInvalido(f"«{nombre}» está vacío.")
    if len(contenido) > MAX_BYTES:
        raise LibroPropioInvalido(f"«{nombre}» es demasiado grande.")
    try:
        crudo = _leer(nombre, contenido)
    except LibroPropioInvalido:
        raise
    except Exception as exc:
        raise LibroPropioInvalido(f"«{nombre}» no se puede abrir como Excel: está dañado o es otro tipo de archivo.") from exc
    if que_es := _es_otro_archivo(nombre, crudo):
        raise LibroPropioInvalido(f"«{nombre}» {que_es}. Cargá el Libro IVA que exporta el sistema del cliente.")
    # Cualquier sistema (o editado a mano): se deduce qué es cada columna y se guarda
    # ya normalizado, con los títulos que el control vuelve a leer igual.
    try:
        leido = libro_iva_flexible.leer(crudo, nombre)
    except libro_iva_flexible.LibroIlegible as exc:
        raise LibroPropioInvalido(exc.mensaje) from exc
    if falta := _le_falta(leido):
        raise LibroPropioInvalido(f"«{nombre}» {falta}. Cargá el Libro IVA que exporta el sistema del cliente.")

    ident = uuid.uuid4().hex[:16]
    _escribir(leido.para_guardar(), _carpeta() / f"{ident}.xlsx")
    (_carpeta() / f"{ident}.nombre").write_text(nombre, encoding="utf-8")
    salida = {"id": ident, "nombre": nombre, "filas": len(leido.tabla), **periodo_de_nombre(nombre)}
    por_nombre, por_contenido = salida.get("operacion"), operacion_de_contenido(leido.tabla)
    if por_nombre and por_contenido and por_nombre != por_contenido:
        del salida["operacion"]
        salida["duda"] = f"El nombre dice {por_nombre}, pero por la numeración de los comprobantes parece de {por_contenido}."
    elif por_contenido:
        salida["operacion"] = por_contenido
    if leido.avisos:
        salida["avisos"] = leido.avisos
    return salida


def ruta(ident: str) -> Path | None:
    if not re.fullmatch(r"[0-9a-f]{16}", str(ident or "")):
        return None
    archivo = _carpeta() / f"{ident}.xlsx"
    return archivo if archivo.is_file() else None


def nombre_original(ident: str) -> str:
    try:
        return (_carpeta() / f"{ident}.nombre").read_text(encoding="utf-8").strip()
    except OSError:
        return ""
