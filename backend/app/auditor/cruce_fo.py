"""Auditoría FO 04-01: cruce entre comprobantes de ARCA y el Libro IVA de Xubio.

Reglas:
- No escribe en consola: reporta con `log(mensaje)`.
- Devuelve la ruta del Excel generado.
- Si falta alguno de los dos insumos, falla con `ArchivoNoEncontrado`.
"""

import os
import re
import unicodedata
from collections import Counter
from collections.abc import Callable

import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.utils.dataframe import dataframe_to_rows

from ..core.archivos_excel import guardar_excel
from ..core.controles import ordinal, ruta_siguiente_control, sin_prefijo_aux
from ..core.errors import ArchivoIlegible, ArchivoNoEncontrado
from ..core.libro_propio import usa_libro_propio
from . import libro_iva_flexible
from .resumen_general import agregar_hoja_resumen


def formatear_mes_anio(fecha_str):
    partes = fecha_str.split('/')
    if len(partes) == 3:
        return f"{partes[1]}-{partes[2][-2:]}"
    return fecha_str.replace('/', '-')

def _solo_digitos(valor) -> str:
    if valor is None or (isinstance(valor, float) and np.isnan(valor)):
        return ""
    texto = str(valor)
    if re.fullmatch(r"\d+\.0", texto):  # pandas lee el CUIT como float
        texto = texto[:-2]
    return re.sub(r"\D", "", texto)


def _nombre_legible(nombre) -> str:
    texto = " ".join(str(nombre or "").split())
    return texto.title() if texto.isupper() else texto


def _celda(valor):
    """Valor de una celda listo para JSON (sin NaN ni tipos de numpy)."""
    if valor is None:
        return None
    if isinstance(valor, (float, np.floating)):
        return None if np.isnan(valor) else float(valor)
    if isinstance(valor, (np.integer,)):
        return int(valor)
    texto = str(valor).strip()
    return texto or None


def _fila_vista(fila, columnas: list[tuple[str, object]]) -> list[dict]:
    """[(título, columna del DataFrame)] -> [{columna, valor}] para mostrar en la web."""
    return [
        {"columna": titulo, "valor": _celda(fila.get(col)) if col is not None else None}
        for titulo, col in columnas
    ]


def detectar_letras_distintas(
    df_arca, df_xubio, col_cuit_arca, col_prov_arca, col_fecha_arca=None, col_total_arca=None
) -> list[dict]:
    """Comprobantes del Libro IVA que en ARCA tienen el mismo CUIT, punto de
    venta y número pero otra letra (ej. ARCA «C-00002-00000006», Xubio «A-...»).

    Devuelve una entrada por comprobante: proveedor, comprobante de ARCA, la
    letra con la que quedó cargado en Xubio y las dos filas tal como están en
    cada planilla (para mostrarlas en la web con el error remarcado).
    """
    if col_cuit_arca is None or 'CUIT' not in df_xubio.columns:
        return []
    columnas_arca = [
        ("Fecha", col_fecha_arca),
        ("Tipo", 'Tipo' if 'Tipo' in df_arca.columns else None),
        ("Comprobante", 'Clave_Py'),
        ("Nro. Doc.", col_cuit_arca),
        ("Denominación", col_prov_arca),
        ("Imp. Total", col_total_arca),
    ]
    columnas_xubio = [
        ("Fecha", 'Fecha'),
        ("Tipo", 'Tipo'),
        ("Comprobante", 'Comprobante'),
        ("CUIT", 'CUIT'),
        ("Proveedor", 'Proveedor'),
        ("Condición IVA", 'Condición IVA'),
        ("Total", 'Total'),
    ]
    claves_arca = set(df_arca['Clave_Py'].astype(str))
    por_numero: dict[str, list[tuple[str, str, object]]] = {}
    for _, fila in df_arca.iterrows():
        letra, _, resto = str(fila['Clave_Py']).partition('-')
        if not resto:
            continue
        por_numero.setdefault(resto, []).append(
            (letra, _solo_digitos(fila.get(col_cuit_arca)), fila)
        )

    encontrados: list[dict] = []
    vistos: set[tuple[str, str]] = set()
    for _, fila in df_xubio.iterrows():
        comprobante = str(fila['Comprobante'])
        if comprobante in claves_arca:
            continue
        letra_x, _, resto = comprobante.partition('-')
        cuit_x = _solo_digitos(fila.get('CUIT'))
        if not resto or not cuit_x:
            continue
        for letra_a, cuit_a, fila_a in por_numero.get(resto, []):
            if cuit_a == cuit_x and letra_a != letra_x and (cuit_x, comprobante) not in vistos:
                vistos.add((cuit_x, comprobante))
                prov_a = fila_a.get(col_prov_arca) if col_prov_arca else None
                encontrados.append({
                    "proveedor": _nombre_legible(prov_a or fila.get('Proveedor')),
                    "cuit": cuit_x,
                    "comprobante_arca": f"{letra_a}-{resto}",
                    "comprobante_xubio": comprobante,
                    "letra_arca": letra_a,
                    "letra_xubio": letra_x,
                    "fila_arca": _fila_vista(fila_a, columnas_arca),
                    "fila_xubio": _fila_vista(fila, columnas_xubio),
                })
                break
    return encontrados


def texto_letras_distintas(cliente: str, operacion: str, letras: list[dict]) -> str:
    """«PICCININI – Compras: 1 comprobante con letra distinta ... Corregilo en Xubio.»"""
    n = len(letras)
    detalle = "; ".join(
        f"{l['proveedor']}, {l['comprobante_arca']} cargado como {l['letra_xubio']}"
        for l in letras
    )
    comprobantes = "1 comprobante" if n == 1 else f"{n} comprobantes"
    corregir = "Corregilo" if n == 1 else "Corregilos"
    return (
        f"{cliente} – {operacion}: {comprobantes} con letra distinta entre ARCA y Xubio "
        f"({detalle}). {corregir} en Xubio."
    )


def _valor(item: dict, columna: str):
    """El valor de una columna en una fila de la ventana de errores."""
    for celda in item.get("fila", []):
        if celda["columna"] == columna:
            return celda["valor"]
    return None


def _numero(valor) -> float | None:
    """Un importe de ARCA o de Xubio como número («604887,5», «1.234,56», 604887.5)."""
    if valor is None:
        return None
    if isinstance(valor, (int, float, np.integer, np.floating)):
        v = float(valor)
        return None if np.isnan(v) else v
    texto = str(valor).replace("$", "").replace(" ", "").strip()
    if not texto:
        return None
    if "," in texto and "." in texto:
        texto = texto.replace(".", "").replace(",", ".")
    elif "," in texto:
        texto = texto.replace(",", ".")
    try:
        return float(texto)
    except ValueError:
        return None


# Diferencias menores a esto son redondeos (centavos, tipo de cambio).
TOLERANCIA_IMPORTE = 1.0


def _total_cero(valor) -> bool:
    """El total es 0 (o redondea a 0). Vacío o ilegible no cuenta como 0."""
    numero = _numero(valor)
    return numero is not None and abs(numero) <= 0.02


def _clase_comprobante(tipo) -> str:
    """«FC», «NC» o «ND» según el tipo (para no confundir factura con nota)."""
    t = str(tipo or "").strip().lower()
    # «201 - Factura de Crédito electrónica MiPyMEs (FCE) A» es una factura.
    if "factura" in t and "nota" not in t:
        return "FC"
    # «NC» y «ND» sueltos: así los escribe el Libro IVA propio (MATERIALES).
    if t == "nc" or "crédito" in t or "credito" in t:
        return "NC"
    if t == "nd" or "débito" in t or "debito" in t:
        return "ND"
    return "FC"


def _clave_identidad(df, col_cuit, col_comp, usa_cuit: bool = True) -> pd.Series:
    """«CUIT|A-00001-00000005|FC» por fila: lo que identifica un comprobante.

    En Compras va la CUIT (dos proveedores pueden repetir número). En Ventas el
    número lo pone la empresa, así que alcanza con comprobante + clase; la CUIT del
    cliente se controla aparte (consumidor final puede no tenerla)."""
    tipo = df['Tipo'] if 'Tipo' in df.columns else pd.Series([""] * len(df), index=df.index)
    if usa_cuit and col_cuit is not None and col_cuit in df.columns:
        cuit = df[col_cuit].map(_solo_digitos)
    else:
        cuit = pd.Series([""] * len(df), index=df.index)
    return cuit + "|" + df[col_comp].astype(str) + "|" + tipo.map(_clase_comprobante)


def _faltantes_por_cuit(df_arca, df_xubio, col_cuit_arca, usa_cuit: bool = True):
    """Filas de ARCA sin par en Xubio y al revés, comparando (CUIT +) comprobante +
    tipo (factura / nota de crédito / débito). Un comprobante cargado dos veces
    en Xubio no se repite como faltante: ya se informa como duplicado."""
    def claves(df, col_cuit, col_comp):
        return _clave_identidad(df, col_cuit, col_comp, usa_cuit)

    ka = claves(df_arca, col_cuit_arca, 'Clave_Py')
    kx = claves(df_xubio, 'CUIT', 'Comprobante')

    def sin_par(propias, ajenas):
        disponibles = Counter(ajenas)
        marca = []
        for k in propias:
            if disponibles[k] > 0:
                disponibles[k] -= 1
                marca.append(False)
            else:
                marca.append(True)
        return pd.Series(marca, index=propias.index, dtype=bool)

    falta_en_xubio = sin_par(ka, kx)
    falta_en_arca = sin_par(kx, ka) & ~kx.duplicated(keep=False)
    return df_arca[falta_en_xubio], df_xubio[falta_en_arca]


# --- Libro IVA de Xubio: columnas por nombre ---------------------------------
COLUMNAS_LIBRO_IVA = [
    'Fecha', 'Tipo', 'Comprobante', 'Proveedor', 'CUIT', 'Condición IVA',
    'Neto gravado 21%', 'IVA 21%', 'Neto gravado 10.5%', 'IVA 10.5%',
    'Neto gravado 27%', 'IVA 27%', 'Neto gravado 2.5%', 'IVA 2.5%',
    'Neto gravado 5%', 'IVA 5%', 'Retención IVA', 'Percepción IVA',
    'Percepción IIBB', 'Impuestos internos', 'No gravado exento', 'Total',
]
# Sin estas el cruce no tiene sentido: se avisa en vez de cruzar mal.
COLUMNAS_LIBRO_IVA_CLAVE = ('Fecha', 'Tipo', 'Comprobante', 'CUIT', 'Total')


def _norm_titulo(texto) -> str:
    sin_tildes = unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode()
    return " ".join(sin_tildes.lower().replace(",", ".").split())


# Ventas trae «Cliente» donde Compras trae «Proveedor».
_SINONIMOS_LIBRO_IVA = {"cliente": "Proveedor", "razon social": "Proveedor", "cuit/cuil": "CUIT"}
_CANONICA_LIBRO_IVA = {_norm_titulo(c): c for c in COLUMNAS_LIBRO_IVA}


def fila_de_titulos_libro_iva(crudo: pd.DataFrame) -> int | None:
    """La fila con «Fecha» y «Comprobante» (Xubio pone arriba «Fecha desde:», etc.)."""
    for i in range(min(20, len(crudo))):
        titulos = {_norm_titulo(v) for v in crudo.iloc[i].tolist() if not pd.isna(v)}
        if "fecha" in titulos and "comprobante" in titulos:
            return i
    return None


def columnas_libro_iva(df: pd.DataFrame, nombre_archivo: str = "") -> pd.DataFrame:
    """El Libro IVA con las columnas de siempre, tomadas por su título (no por
    posición: si Xubio agrega o mueve una columna, el CUIT no cae en «Proveedor»).
    Las de importes que no vengan quedan vacías; sin las clave, ``ArchivoIlegible``."""
    origen: dict[str, object] = {}
    for c in df.columns:
        n = _norm_titulo(c)
        canonica = _CANONICA_LIBRO_IVA.get(n) or _SINONIMOS_LIBRO_IVA.get(n)
        if canonica and canonica not in origen:
            origen[canonica] = c
    faltan = [c for c in COLUMNAS_LIBRO_IVA_CLAVE if c not in origen]
    if faltan:
        raise ArchivoIlegible(
            f"El Libro IVA de Xubio{f' «{nombre_archivo}»' if nombre_archivo else ''} no tiene "
            f"{'la columna' if len(faltan) == 1 else 'las columnas'} {', '.join(faltan)}. "
            "Volvé a bajarlo de Xubio sin cambiarle las columnas.",
            detalle={"faltan": faltan},
        )
    return pd.DataFrame(
        {c: (df[origen[c]] if c in origen else pd.Series(np.nan, index=df.index)) for c in COLUMNAS_LIBRO_IVA},
        index=df.index,
    )


# --- Libro IVA propio (MATERIALES SAN FERNANDO): no usa Xubio ------------------
# Como el programa original («Control de Materiales», caso «es_san_fernando»): el
# Libro IVA viene del sistema del cliente y se carga a mano. Se lee con
# libro_iva_flexible (títulos con otras palabras, columnas sin título, el IVA de
# cada alícuota por su cociente con el neto…) y sus columnas quedan en la hoja
# «Libro Iva» con estos nombres, en este orden.
COLUMNAS_LIBRO_PROPIO: list[str] = list(libro_iva_flexible.COLUMNAS.values())
IMPORTES_LIBRO_PROPIO = [libro_iva_flexible.COLUMNAS[c] for c in libro_iva_flexible.IMPORTES]
# Tipo del sistema del cliente -> como lo escribe el programa original.
TIPOS_LIBRO_PROPIO = {'FC': 'Factura', 'NC': 'Nota Crédito', 'ND': 'Nota Débito'}
# IVA del Libro propio -> alícuota (para sacar el neto de cada una).
ALICUOTAS_LIBRO_PROPIO = {
    'IVA 21%': 0.21, 'IVA 10.5%': 0.105, 'IVA 27%': 0.27, 'IVA 2.5%': 0.025, 'IVA 5.25%': 0.0525,
}




# Xubio contestó «No hay registros» con la empresa del cliente ya activa (el bot la
# confirma antes de abrir el libro): lo normal es que ese mes no esté cargado.
_XUBIO_VACIO_DETALLE = (
    "En Xubio no hay ninguno cargado en esas fechas. Si ya los cargaron, "
    "revisá que estén en esta empresa y en este período."
)

# Para el Libro IVA propio los textos no hablan de Xubio (el orden importa).
_SIN_XUBIO = [
    ("Subir desde Faltantes a Xubio", "Cargar en el Libro IVA"),
    ("subilos a Xubio desde «Faltantes a Xubio»", "cargalos en el Libro IVA"),
    ("No está subido a Xubio", "No está en el Libro IVA"),
    ("Xubio no tiene nada cargado en el", "No hay nada cargado en el"),
    (_XUBIO_VACIO_DETALLE, "El Libro IVA que se cargó no tiene ninguno en esas fechas: revisá el archivo."),
    ("Subir a Xubio", "Cargar en el Libro IVA"),
    ("Revisar empresa en Xubio", "Revisar el Libro IVA"),
    ("Faltante en XUBIO", "Faltante en el Libro IVA"),
    ("la carga en Xubio", "el Libro IVA"),
    ("el Libro IVA de Xubio", "el Libro IVA"),
    ("ARCA / Xubio", "ARCA / Libro IVA"),
    ("en Xubio", "en el Libro IVA"),
    ("a Xubio", "al Libro IVA"),
    ("de Xubio", "del Libro IVA"),
    ("y Xubio", "y el Libro IVA"),
    ("Xubio", "el Libro IVA"),
]


def sin_xubio(valor):
    """Cambia «Xubio» por «el Libro IVA» en textos, listas y dicts (no en las claves)."""
    if isinstance(valor, str):
        for viejo, nuevo in _SIN_XUBIO:
            valor = valor.replace(viejo, nuevo)
        return re.sub(r"\b(el|al|del) el Libro IVA", r"\1 Libro IVA", valor).replace("«el Libro IVA", "«Libro IVA")
    if isinstance(valor, list):
        return [sin_xubio(v) for v in valor]
    if isinstance(valor, dict):
        return {k: (v if k in ("tipo", "origen", "gravedad", "columna", "motivo") else sin_xubio(v)) for k, v in valor.items()}
    return valor


def _cuits_distintos_ventas(df_arca, df_xubio, columnas_arca, columnas_xubio, col_cuit_arca) -> list[dict]:
    """Ventas: el mismo comprobante (número y clase) cargado en Xubio a otro cliente.

    Solo cuando los dos lados traen una CUIT (11 dígitos): a consumidor final ARCA
    informa DNI o 0 y Xubio suele dejarla vacía, y eso no es un error."""
    if col_cuit_arca is None or 'CUIT' not in df_xubio.columns or 'Clave_Py' not in df_arca.columns:
        return []
    ka = _clave_identidad(df_arca, None, 'Clave_Py', usa_cuit=False)
    kx = _clave_identidad(df_xubio, None, 'Comprobante', usa_cuit=False)
    unicas_a, unicas_x = ka[~ka.duplicated(keep=False)], kx[~kx.duplicated(keep=False)]
    por_clave_x = {k: i for i, k in unicas_x.items()}
    salida = []
    for i, k in unicas_a.items():
        j = por_clave_x.get(k)
        if j is None:
            continue
        fa, fx = df_arca.loc[i], df_xubio.loc[j]
        cuit_a, cuit_x = _solo_digitos(fa.get(col_cuit_arca)), _solo_digitos(fx.get('CUIT'))
        if len(cuit_a) == 11 and len(cuit_x) == 11 and cuit_a != cuit_x:
            salida += [
                {"origen": "arca", "fila": _fila_vista(fa, columnas_arca)},
                {"origen": "xubio", "fila": _fila_vista(fx, columnas_xubio)},
            ]
    return salida


# Se muestran todos; el tope solo evita mandar miles de filas a la web.
MAX_FILAS_POR_ERROR = 500


def _importes_distintos(operacion, df_arca, df_xubio, columnas_arca, columnas_xubio, col_cuit_arca, col_total_arca):
    """Los pares ARCA / Xubio del mismo comprobante (mismo CUIT en Compras, mismo tipo)
    que difieren, en dos listas: los de otro total (más de ``TOLERANCIA_IMPORTE``) y los
    del mismo total con otro IVA (los que el Excel pinta de azul: `_estado_iva`). Los
    importes de ARCA en otra moneda se pasan a pesos con su tipo de cambio. Solo se
    comparan comprobantes únicos de cada lado: los repetidos ya se informan aparte."""
    if col_total_arca is None or "Total" not in df_xubio.columns or "Clave_Py" not in df_arca.columns:
        return [], []
    usa_cuit = operacion == "Compras" and col_cuit_arca is not None and "CUIT" in df_xubio.columns
    columnas = {str(c).strip().lower(): c for c in df_arca.columns}
    col_iva_arca = columnas.get("total iva", columnas.get("iva"))
    cols_iva_xubio = [c for c in df_xubio.columns if "iva" in str(c).lower() and "%" in str(c)]
    col_tc = next((c for c in df_arca.columns if "tipo cambio" in str(c).lower()), None)
    tipo_a = df_arca["Tipo"] if "Tipo" in df_arca.columns else pd.Series([""] * len(df_arca), index=df_arca.index)
    tipo_x = df_xubio["Tipo"] if "Tipo" in df_xubio.columns else pd.Series([""] * len(df_xubio), index=df_xubio.index)

    def clave(cuit, comp, tipo):
        return (_solo_digitos(cuit) if usa_cuit else "", str(comp), _clase_comprobante(tipo))

    por_clave_a: dict[tuple, list] = {}
    for i, fila in df_arca.iterrows():
        por_clave_a.setdefault(clave(fila.get(col_cuit_arca) if usa_cuit else "", fila["Clave_Py"], tipo_a[i]), []).append(fila)
    por_clave_x: dict[tuple, list] = {}
    for i, fila in df_xubio.iterrows():
        if "extracto" in str(tipo_x[i]).lower():
            continue
        por_clave_x.setdefault(clave(fila.get("CUIT") if usa_cuit else "", fila["Comprobante"], tipo_x[i]), []).append(fila)

    salida = []
    iva_distinto = []
    for k, filas_x in por_clave_x.items():
        filas_a = por_clave_a.get(k)
        if not filas_a or len(filas_a) != 1 or len(filas_x) != 1:
            continue
        fa, fx = filas_a[0], filas_x[0]
        total_a, total_x = _numero(fa.get(col_total_arca)), _numero(fx.get("Total"))
        if total_a is None or total_x is None:
            continue
        tc = _numero(fa.get(col_tc)) if col_tc else None
        if tc and tc > 0:
            total_a *= tc
        if abs(abs(total_a) - abs(total_x)) > TOLERANCIA_IMPORTE:
            fila_a = _fila_vista(fa, columnas_arca)
            if tc and tc > 1:
                # El Imp. Total de ARCA está en la moneda original; «Aplicar» tiene
                # que escribir en el Libro IVA (en pesos) este valor, no aquel.
                fila_a.append({"columna": "Total en pesos", "valor": round(total_a, 2)})
            salida += [
                {"origen": "arca", "fila": fila_a},
                {"origen": "xubio", "fila": _fila_vista(fx, columnas_xubio)},
            ]
        elif col_iva_arca is not None and cols_iva_xubio:
            iva_a = abs(_numero(fa.get(col_iva_arca)) or 0.0) * (tc if tc and tc > 1 else 1)
            iva_x = abs(sum(_numero(fx.get(c)) or 0.0 for c in cols_iva_xubio))
            if _estado_iva(iva_x, abs(total_x), iva_a, abs(total_a)) == "IVA distinto":
                iva_distinto += [
                    {"origen": origen, "fila": [*_fila_vista(f, cols), {"columna": "Total IVA", "valor": round(iva, 2)}]}
                    for origen, f, cols, iva in (("arca", fa, columnas_arca, iva_a), ("xubio", fx, columnas_xubio, iva_x))
                ]
    return salida, iva_distinto


# Las columnas de «Mis Comprobantes» que forman el Imp. Total (en minúsculas).
COLUMNAS_QUE_SUMAN = ("neto gravado total", "neto no gravado", "op. exentas", "otros tributos", "total iva")


# Orden en que se muestran las alícuotas (como en el Libro IVA).
ORDEN_ALICUOTAS = ("21", "10.5", "27", "2.5", "5", "0")


def _columnas_por_alicuota(df_arca) -> list[tuple[str, object, object]]:
    """[(porcentaje, columna del neto, columna del IVA)] de «Mis Comprobantes»
    («Neto Grav. IVA 21%» / «IVA 21%»…), en el orden del Libro IVA. La alícuota
    0% no tiene IVA (queda ``None``)."""
    netos, ivas = {}, {}
    for c in df_arca.columns:
        nombre = str(c).strip()
        m = re.search(r"(\d+(?:[.,]\d+)?)\s*%\s*$", nombre)
        if not m:
            continue
        pct = m.group(1).replace(",", ".")
        bajo = nombre.lower()
        if "neto" in bajo and "grav" in bajo:
            netos[pct] = c
        elif re.match(r"^(imp\.?\s*)?iva\s*\d", bajo):
            ivas[pct] = c
    pcts = sorted(set(netos) | set(ivas), key=lambda p: ORDEN_ALICUOTAS.index(p) if p in ORDEN_ALICUOTAS else len(ORDEN_ALICUOTAS))
    return [(p, netos.get(p), ivas.get(p)) for p in pcts]


def _totales_que_no_cierran(operacion, df_arca, df_xubio, columnas_arca, col_cuit_arca, col_total_arca):
    """Comprobantes de ARCA cuyas columnas (neto gravado, no gravado, exento,
    otros tributos e IVA) no suman el Imp. Total: ARCA no discrimina una parte
    (típico de combustibles). Los que no traen ningún desglose (facturas B/C) no
    se miran. Devuelve ``(filas, cuantos_bien_en_xubio)``: cuántos ya están en
    Xubio con el total completo."""
    if col_total_arca is None or "Clave_Py" not in df_arca.columns:
        return [], 0
    # En el orden de la planilla, con el nombre tal cual: así se muestran.
    partes = [c for c in df_arca.columns if str(c).strip().lower() in COLUMNAS_QUE_SUMAN]
    if not partes:
        return [], 0
    usa_cuit = operacion == "Compras" and col_cuit_arca is not None and "CUIT" in df_xubio.columns
    totales_x: dict[tuple, float] = {}
    if "Total" in df_xubio.columns and "Comprobante" in df_xubio.columns:
        for _, fx in df_xubio.iterrows():
            total_x = _numero(fx.get("Total"))
            if total_x is not None:
                clave = (_solo_digitos(fx.get("CUIT")) if usa_cuit else "", str(fx["Comprobante"]), _clase_comprobante(fx.get("Tipo")))
                totales_x[clave] = total_x

    no_cierran = []
    for _, fa in df_arca.iterrows():
        total = _numero(fa.get(col_total_arca))
        valores = [_numero(fa.get(c)) or 0.0 for c in partes]
        if total is None or not any(valores):
            continue
        # En las B y C ARCA no discrimina el neto ni el IVA: con una percepción en
        # «Otros Tributos» tampoco suman, y es normal.
        sin_tributos = [v for c, v in zip(partes, valores) if str(c).strip().lower() != "otros tributos"]
        if str(fa["Clave_Py"])[:1] in ("B", "C") and not any(sin_tributos):
            continue
        suma = round(sum(valores), 2)
        diferencia = round(total - suma, 2)
        if abs(diferencia) <= TOLERANCIA_IMPORTE:
            continue
        no_cierran.append((fa, total, diferencia))

    # Lo que se muestra: el neto y el IVA de cada alícuota («Neto gravado 21%»,
    # «IVA 21%»…) solo de las que usa alguno de estos comprobantes, y después el
    # no gravado, el exento y los otros tributos. Sin alícuotas en la planilla,
    # el neto y el IVA totales.
    alicuotas = _columnas_por_alicuota(df_arca)
    usadas = [
        (pct, neto, iva) for pct, neto, iva in alicuotas
        if any(_numero(fa.get(c)) for fa, _, _ in no_cierran for c in (neto, iva) if c is not None)
    ]
    if alicuotas:
        resto = [c for c in partes if str(c).strip().lower() not in ("neto gravado total", "total iva")]
        mostrar = [(t, c) for pct, neto, iva in usadas for t, c in ((f"Neto gravado {pct}%", neto), (f"IVA {pct}%", iva)) if c is not None]
        mostrar += [(str(c), c) for c in resto]
    else:
        mostrar = [(str(c), c) for c in partes]
    # El no gravado, el exento y los otros tributos van siempre (vacíos, con «-»):
    # son lo que debería sumar el Imp. Total. Las alícuotas, solo las que se usan.

    salida, bien_en_xubio = [], 0
    for fa, total, diferencia in no_cierran:
        clave = (_solo_digitos(fa.get(col_cuit_arca)) if usa_cuit else "", str(fa["Clave_Py"]), _clase_comprobante(fa.get("Tipo")))
        total_x = totales_x.get(clave)
        if total_x is not None and abs(abs(total_x) - abs(total)) <= TOLERANCIA_IMPORTE:
            bien_en_xubio += 1
        fila = _fila_vista(fa, columnas_arca) + [
            {"columna": titulo, "valor": round(_numero(fa.get(c)) or 0.0, 2)} for titulo, c in mostrar
        ] + [
            {"columna": "Diferencia", "valor": diferencia},
            {"columna": "Total Xubio", "valor": None if total_x is None else round(total_x, 2)},
        ]
        salida.append({"origen": "arca", "fila": fila})
    return salida, bien_en_xubio


# Días entre la fecha de ARCA y la del Libro IVA para creer que es la misma factura.
DIAS_NUMERO_DISTINTO = 5


def _fecha(valor):
    return pd.to_datetime(str(valor or "").strip(), format="%d/%m/%Y", errors="coerce")


def _numeros_distintos(falta_x: list[dict], falta_a: list[dict]) -> list[tuple[dict, dict]]:
    """Pares (ARCA, libro) que parecen la misma factura cargada con otro punto de
    venta o número: mismo CUIT, letra, clase e importe, y mismo número o fecha cercana.

    Solo si de cada lado hay uno solo con ese importe: con dos iguales (una cuota
    mensual, dos peajes) no se puede saber cuál es cuál."""
    def agrupar(filas, col_cuit, col_total):
        grupos: dict[tuple, list[dict]] = {}
        for f in filas:
            total, cuit = _numero(_valor(f, col_total)), _solo_digitos(_valor(f, col_cuit))
            if not cuit or total is None or _total_cero(total):
                continue
            comp = str(_valor(f, "Comprobante") or "")
            clave = (cuit, comp[:1], _clase_comprobante(_valor(f, "Tipo")), round(abs(total), 2))
            grupos.setdefault(clave, []).append(f)
        return grupos

    del_libro = agrupar(falta_a, "CUIT", "Total")
    pares = []
    for clave, filas_a in agrupar(falta_x, "Nro. Doc.", "Imp. Total").items():
        filas_x = del_libro.get(clave, [])
        if len(filas_a) != 1 or len(filas_x) != 1:
            continue
        fa, fx = filas_a[0], filas_x[0]
        mismo_numero = str(_valor(fa, "Comprobante"))[-8:] == str(_valor(fx, "Comprobante"))[-8:]
        dias = abs((_fecha(_valor(fa, "Fecha")) - _fecha(_valor(fx, "Fecha"))).days)
        if mismo_numero or dias <= DIAS_NUMERO_DISTINTO:  # sin fecha: NaN, no entra
            pares.append((fa, fx))
    return pares


def _clave_cuit(cuit, comprobante) -> tuple[str, str]:
    return (_solo_digitos(cuit), str(comprobante))


def _columnas_mail_arca(df_arca, operacion, col_fecha, col_cuit, col_prov, col_total) -> list[tuple[str, object]]:
    """Las columnas de ARCA, con sus títulos de «Mis Comprobantes», que van en la
    tabla del mail al cliente. La que no esté en la planilla queda vacía."""
    columnas = [str(c) for c in getattr(df_arca, "columns", [])]

    def buscar(*claves, evitar=()):
        for c in columnas:
            bajo = c.lower()
            if any(k in bajo for k in claves) and not any(e in bajo for e in evitar):
                return c
        return None

    parte = "Emisor" if operacion == "Compras" else "Receptor"
    # El IVA de cada alícuota («IVA 21%», «IVA 10,5%»…): en el mail, la celda IVA dice
    # el porcentaje de cada uno. Van después de «IVA» con su título tal cual.
    alicuotas = [(c, c) for c in columnas if re.match(r"^\s*(imp\.?\s*)?iva\s*\d", c, re.IGNORECASE)]
    return [
        ("Fecha", col_fecha),
        ("Tipo", buscar("tipo de comprobante") or ("Tipo" if "Tipo" in columnas else None)),
        ("Punto de Venta", buscar("punto de venta")),
        ("Número Desde", buscar("número desde", "numero desde")),
        ("Cód. Autorización", buscar("autoriz")),
        (f"Tipo Doc. {parte}", buscar("tipo doc")),
        (f"Nro. Doc. {parte}", col_cuit),
        (f"Denominación {parte}", col_prov),
        ("Imp. Neto Gravado", buscar("neto gravado total") or buscar("neto gravado", evitar=("no gravado", "iva "))),
        ("Imp. Op. Exentas", buscar("exent")),
        ("IVA", buscar("total iva") or next((c for c in columnas if c.strip().lower() == "iva"), None)),
        *alicuotas,
        ("Imp. Total", col_total),
    ]


def diagnosticar(
    operacion: str,
    df_arca,
    df_xubio,
    df_faltantes_arca,
    df_faltantes_xubio,
    letras_distintas: list[dict],
    col_cuit_arca,
    col_prov_arca,
    col_fecha_arca,
    col_total_arca,
    fecha_desde: str | None = None,
) -> list[dict]:
    """Los errores que encontró la auditoría, cada uno con cómo solucionarlo.

    Tipos: ``arca_vacio``, ``xubio_vacio``, ``letra_distinta``,
    ``faltante_en_xubio``, ``faltante_en_arca`` y ``duplicado``. Cada error
    trae hasta ``MAX_FILAS_POR_ERROR`` filas tal como están en la planilla.
    """
    libro = f"Libro IVA {operacion}"
    columnas_arca = [
        ("Fecha", col_fecha_arca),
        ("Tipo", 'Tipo' if 'Tipo' in df_arca.columns else None),
        ("Comprobante", 'Clave_Py'),
        ("Nro. Doc.", col_cuit_arca),
        ("Denominación", col_prov_arca),
        ("Imp. Total", col_total_arca),
    ]
    columnas_xubio = [
        ("Fecha", 'Fecha'),
        ("Tipo", 'Tipo'),
        ("Comprobante", 'Comprobante'),
        ("CUIT", 'CUIT'),
        ("Proveedor" if operacion == "Compras" else "Cliente", 'Proveedor'),
        ("Total", 'Total'),
    ]
    columnas_mail = _columnas_mail_arca(df_arca, operacion, col_fecha_arca, col_cuit_arca, col_prov_arca, col_total_arca)

    def filas(df, columnas, origen, excluir=frozenset(), col_cuit=None, col_comp=None):
        salida = []
        for _, fila in df.iterrows():
            if excluir and _clave_cuit(fila.get(col_cuit), fila.get(col_comp)) in excluir:
                continue
            item = {"origen": origen, "fila": _fila_vista(fila, columnas)}
            if origen == "arca":
                # Las columnas de «Mis Comprobantes» para la tabla del mail al cliente.
                item["mail"] = _fila_vista(fila, columnas_mail)
            salida.append(item)
        return salida

    def error(tipo, gravedad, titulo, detalle, acciones, items, hoja=None, a_corregir=None):
        return {
            "tipo": tipo,
            "gravedad": gravedad,  # «grave»: el control no sirve; «corregir»: cargar bien en Xubio
            "operacion": operacion,
            "titulo": titulo,
            "detalle": detalle,
            "acciones": acciones,  # qué hacer, en etiquetas cortas («Corregir en Xubio»)
            "total": len(items),
            "comprobantes": items[:MAX_FILAS_POR_ERROR],
            # Cuántos hay que tocar de verdad (sin los que son normales).
            "a_corregir": len(items) if a_corregir is None else a_corregir,
            "hoja": hoja,
        }

    errores: list[dict] = []

    # Un lado vacío: el cruce entero queda mal, no tiene sentido listar faltantes.
    if len(df_arca) == 0 and len(df_xubio) > 0:
        errores.append(error(
            "arca_vacio", "grave",
            "ARCA no devolvió comprobantes",
            f"Xubio tiene {len(df_xubio)} en el {libro}; ARCA, ninguno. "
            "El CUIT representado tiene que ser el de la empresa.",
            ["Corregir CUIT del cliente"],
            [],
        ))
        return errores
    if len(df_xubio) == 0 and len(df_arca) > 0:
        errores.append(error(
            "xubio_vacio", "grave",
            f"Xubio no tiene nada cargado en el {libro}",
            f"ARCA tiene {len(df_arca)}. {_XUBIO_VACIO_DETALLE}",
            ["Subir a Xubio"],
            [],
        ))
        return errores

    if letras_distintas:
        errores.append(error(
            "letra_distinta", "corregir",
            "Letra distinta entre ARCA y Xubio",
            "Mismo CUIT, punto de venta y número; cambia solo la letra.",
            ["Corregir en Xubio"],
            letras_distintas,
        ))

    # Las letras distintas ya se informan aparte: no se repiten como faltantes.
    letras_arca = {(l["cuit"], l["comprobante_arca"]) for l in letras_distintas}
    letras_xubio = {(l["cuit"], l["comprobante_xubio"]) for l in letras_distintas}

    # En Compras el número solo no identifica un comprobante: dos proveedores
    # pueden tener «C-00001-00000001», y una factura y su nota de crédito también.
    # Para el diagnóstico se compara por CUIT + comprobante + tipo.
    if operacion == "Compras" and col_cuit_arca is not None and 'CUIT' in df_xubio.columns:
        df_faltantes_arca, df_faltantes_xubio = _faltantes_por_cuit(df_arca, df_xubio, col_cuit_arca)

    falta_x = filas(df_faltantes_arca, columnas_arca, "arca", letras_arca, col_cuit_arca, 'Clave_Py')

    # Liquidaciones de bancos (tipo 63 «Liquidaciones A»): en Xubio se cargan
    # como «Extracto Bancario» del mismo banco, con otro número.
    cuits_extracto = set()
    if 'CUIT' in df_xubio.columns:
        es_extracto = df_xubio['Tipo'].astype(str).str.lower().str.contains('extracto', na=False)
        cuits_extracto = set(df_xubio.loc[es_extracto, 'CUIT'].map(_solo_digitos))
    liquidaciones = [f for f in falta_x if _es_liquidacion(_valor(f, "Tipo"))]
    liq_con_extracto = [f for f in liquidaciones if _solo_digitos(_valor(f, "Nro. Doc.")) in cuits_extracto]
    # De un banco pero sin su extracto en Xubio: lo que falta cargar es el extracto, no
    # la liquidación suelta (cuando se cargue el extracto quedaría dos veces).
    con_extracto = {id(f) for f in liq_con_extracto}
    liq_sin_extracto = [
        f for f in liquidaciones
        if id(f) not in con_extracto and not _total_cero(_valor(f, "Imp. Total"))
        and any(_ES_BANCO.search(str(c["valor"] or "")) for c in f["fila"])
    ]
    apartadas = con_extracto | {id(f) for f in liq_sin_extracto}
    falta_x = [f for f in falta_x if id(f) not in apartadas]

    # Factura y nota de crédito del mismo período quedan las dos como faltantes:
    # quien sube elige a mano cuáles cargar (no se emparejan solas).


    # Tiques (peajes, combustible...) y extractos bancarios casi nunca figuran en
    # Mis Comprobantes: se informan aparte para que no parezcan errores.
    es_tique = df_faltantes_xubio['Tipo'].astype(str).str.lower().str.contains('tique|extracto', na=False)
    tiques = filas(df_faltantes_xubio[es_tique], columnas_xubio, "xubio", letras_xubio, 'CUIT', 'Comprobante')
    falta_a = filas(df_faltantes_xubio[~es_tique], columnas_xubio, "xubio", letras_xubio, 'CUIT', 'Comprobante')

    # Mismo CUIT y número con distinto tipo (ARCA «Factura», Xubio «Nota Débito»):
    # es un error de carga del tipo, no dos faltantes.
    # En Ventas, sin la CUIT (a consumidor final puede no estar en Xubio).
    def _clave_tipo(f, col_cuit):
        cuit = _solo_digitos(_valor(f, col_cuit)) if operacion == "Compras" else ""
        return (cuit, str(_valor(f, "Comprobante")))
    por_clave_x = {}
    for f in falta_a:
        por_clave_x.setdefault(_clave_tipo(f, "CUIT"), []).append(f)
    tipo_distinto = []
    for f in list(falta_x):
        pares = por_clave_x.get(_clave_tipo(f, "Nro. Doc."))
        if pares:
            xf = pares.pop(0)
            tipo_distinto += [f, xf]
            falta_x.remove(f)
            falta_a.remove(xf)
    if tipo_distinto:
        errores.append(error(
            "tipo_distinto", "corregir",
            "Tipo de comprobante distinto entre ARCA y Xubio",
            "Mismo CUIT y número; en Xubio quedó cargado con otro tipo (factura / nota de crédito / débito).",
            ["Corregir en Xubio"],
            tipo_distinto,
        ))

    # Mismo comprobante e importe, pero en Xubio con otro CUIT: es el mismo
    # comprobante cargado a otro proveedor, no dos faltantes.
    cuit_distinto = []
    if operacion == "Compras":
        # Por (comprobante, clase): una pasada en vez de comparar todos contra todos.
        candidatos_x: dict[tuple, list] = {}
        for xf in falta_a:
            candidatos_x.setdefault(
                (str(_valor(xf, "Comprobante")), _clase_comprobante(_valor(xf, "Tipo"))), []
            ).append(xf)
        sobran_a = []
        usados_x: set[int] = set()
        for f in falta_x:
            total_a = _numero(_valor(f, "Imp. Total"))
            par = None
            for xf in candidatos_x.get((str(_valor(f, "Comprobante")), _clase_comprobante(_valor(f, "Tipo"))), []):
                total_x = _numero(_valor(xf, "Total"))
                if (
                    id(xf) not in usados_x
                    and total_a is not None and total_x is not None
                    and abs(abs(total_a) - abs(total_x)) <= TOLERANCIA_IMPORTE
                ):
                    par = xf
                    break
            if par is None:
                sobran_a.append(f)
            else:
                usados_x.add(id(par))
                cuit_distinto += [f, par]
        quedan_x = [xf for xf in falta_a if id(xf) not in usados_x]
        falta_x, falta_a = sobran_a, quedan_x
    else:
        # Ventas: el comprobante está en los dos lados (no es faltante) pero en
        # Xubio quedó a nombre de otro cliente.
        cuit_distinto = _cuits_distintos_ventas(df_arca, df_xubio, columnas_arca, columnas_xubio, col_cuit_arca)
    if cuit_distinto:
        errores.append(error(
            "cuit_distinto", "corregir",
            "CUIT distinto entre ARCA y Xubio",
            (
                "Mismo comprobante e importe; en Xubio quedó cargado con otro CUIT (otro proveedor)."
                if operacion == "Compras" else
                "Mismo comprobante; en Xubio quedó cargado a nombre de otro cliente (otra CUIT)."
            ),
            ["Corregir en Xubio"],
            cuit_distinto,
            a_corregir=len(cuit_distinto) // 2,
        ))

    # La misma factura cargada con otro punto de venta o número: no son dos
    # faltantes. Si se cargara la «que falta», quedaría dos veces en el libro.
    if operacion == "Compras":
        pares_numero = _numeros_distintos(falta_x, falta_a)
        if pares_numero:
            usados = {id(f) for par in pares_numero for f in par}
            falta_x = [f for f in falta_x if id(f) not in usados]
            falta_a = [f for f in falta_a if id(f) not in usados]
            errores.append(error(
                "numero_distinto", "corregir",
                "Número distinto entre ARCA y Xubio",
                "Mismo CUIT e importe, con otro punto de venta o número: parece la misma factura mal numerada. "
                "Revisala con el comprobante y corregí el número; si cargás la de ARCA aparte, queda duplicada.",
                ["Corregir en Xubio"],
                [f for par in pares_numero for f in par],
                a_corregir=len(pares_numero),
            ))

    # Mismo comprobante en los dos lados pero con otro total: el importe quedó mal
    # cargado en Xubio (o falta una percepción, un impuesto interno...).
    importe_distinto, iva_distinto = _importes_distintos(
        operacion, df_arca, df_xubio, columnas_arca, columnas_xubio, col_cuit_arca, col_total_arca,
    )
    if importe_distinto:
        errores.append(error(
            "importe_distinto", "corregir",
            "Importe distinto entre ARCA y Xubio",
            "El mismo comprobante tiene otro total en Xubio. Revisá el importe, las percepciones y los impuestos internos.",
            ["Corregir en Xubio"],
            importe_distinto,
            hoja="Libro Iva",
            a_corregir=len(importe_distinto) // 2,
        ))
    if iva_distinto:
        errores.append(error(
            "iva_distinto", "corregir",
            "IVA distinto entre ARCA y Xubio",
            "El total coincide pero el IVA no: revisá la alícuota y el neto en Xubio. En el Excel están con fondo azul.",
            ["Corregir en Xubio"],
            iva_distinto,
            hoja="Libro Iva",
            a_corregir=len(iva_distinto) // 2,
        ))

    # Facturas de ARCA cuyas columnas no suman el Imp. Total. No frena nada: el
    # cruce se hace con el Imp. Total igual; se avisa para que en Xubio la
    # diferencia quede cargada (no gravado o impuestos internos).
    no_cierran, bien_en_xubio = _totales_que_no_cierran(
        operacion, df_arca, df_xubio, columnas_arca, col_cuit_arca, col_total_arca,
    )
    if no_cierran:
        n = len(no_cierran)
        uno = n == 1
        detalle = (
            f"{'En 1 comprobante' if uno else f'En {n} comprobantes'} de ARCA el neto, el IVA, el no gravado, "
            f"el exento y los otros tributos no suman el Imp. Total. Suele ser un impuesto que ARCA no "
            f"discrimina (por ejemplo, en combustibles). El control se hizo con el Imp. Total."
        )
        de_mas = sum(1 for f in no_cierran if (_valor(f, "Diferencia") or 0) < 0)
        if de_mas:
            detalle += (
                f" En {de_mas} las columnas suman más que el total (un subsidio, una bonificación o un saldo a favor "
                "que ARCA no informa): mirá el IVA en la factura antes de cargarlo, puede no ser el de ARCA."
            )
        detalle += " Consultá al cliente qué es la diferencia y revisá que en Xubio esté cargada (no gravado o impuestos internos)."
        if bien_en_xubio:
            detalle += (
                f" {'1 ya está' if bien_en_xubio == 1 else f'{bien_en_xubio} ya están'} en Xubio con el total completo."
            )
        # Siempre «A revisar»: aunque Xubio cierre, la parte sin discriminar hay
        # que consultarla (no se sabe a qué concepto corresponde).
        errores.append(error(
            "total_no_cierra", "corregir",
            "En ARCA las columnas no suman el total",
            detalle,
            ["Revisar la factura", "Consultar al cliente"],
            no_cierran,
            hoja="Mis Comprobantes",
            a_corregir=n,
        ))

    # Comprobantes con total 0 (anulados, en cero): no mueven plata, así que no son
    # hallazgo aunque falten de un lado. En el Excel quedan «Ok».
    falta_x = [f for f in falta_x if not _total_cero(_valor(f, "Imp. Total"))]
    falta_a = [f for f in falta_a if not _total_cero(_valor(f, "Total"))]

    # Proveedores del exterior (CUIT genérico 50-/51-/55-): no están en ARCA.
    exterior = [f for f in falta_a if _solo_digitos(_valor(f, "CUIT"))[:2] in ("50", "51", "55")]
    del_exterior = {id(f) for f in exterior}
    falta_a = [f for f in falta_a if id(f) not in del_exterior]

    # Todo lo de ARCA sin par en Xubio va junto, como el bloque «Partidas de
    # ARCA no encontradas en el Libro IVA …» del Excel. Las liquidaciones
    # bancarias se marcan como normales (`motivo`).
    sin_extracto = [{**f, "motivo": "liquidacion_sin_extracto"} for f in liq_sin_extracto]
    normales_arca = [{**f, "motivo": "liquidacion"} for f in liq_con_extracto]
    if falta_x or sin_extracto or normales_arca:
        partes = []
        if falta_x:
            partes.append(
                f"{len(falta_x)} no {'está' if len(falta_x) == 1 else 'están'} en el libro: "
                "subilos a Xubio desde «Faltantes a Xubio»."
            )
        if sin_extracto:
            uno = len(sin_extracto) == 1
            partes.append(
                f"{len(sin_extracto)} {'es liquidación bancaria' if uno else 'son liquidaciones bancarias'} "
                "sin el extracto en Xubio: cargá el extracto del banco, no la liquidación suelta."
            )
        if liq_con_extracto:
            partes.append(
                f"{len(liq_con_extracto)} {'es liquidación bancaria' if len(liq_con_extracto) == 1 else 'son liquidaciones bancarias'}: "
                "en Xubio están dentro del extracto del banco."
            )
        errores.append(error(
            "faltante_en_xubio", "corregir" if falta_x or sin_extracto else "info",
            f"Partidas de ARCA no encontradas en el {libro}",
            " ".join(partes),
            ["Subir desde Faltantes a Xubio"] if falta_x
            else ["Cargar el extracto del banco en Xubio"] if sin_extracto
            else ["Sin acción"],
            falta_x + sin_extracto + normales_arca,
            hoja=f"Faltantes en Libro IVA {operacion}",
            a_corregir=len(falta_x) + len(sin_extracto),
        ))
    # Todo lo del Libro IVA sin par en ARCA va junto, como en la sección
    # «Partidas del Libro IVA … no encontradas en ARCA» del Excel. Los extractos,
    # tiques y proveedores del exterior se marcan como normales (`motivo`).
    normales = (
        [{**f, "motivo": "exterior"} for f in exterior]
        + [{**f, "motivo": "tique"} for f in tiques]
    )
    if falta_a or normales:
        partes = []
        if falta_a:
            partes.append(
                "1 a revisar: está en Xubio y ARCA no lo informa en este período."
                if len(falta_a) == 1
                else f"{len(falta_a)} a revisar: están en Xubio y ARCA no los informa en este período."
            )
        desde = _fecha(fecha_desde)
        anteriores = sum(1 for f in falta_a if _fecha(_valor(f, "Fecha")) < desde)  # sin fecha: False
        if anteriores:
            partes.append(
                f"{anteriores} {'tiene' if anteriores == 1 else 'tienen'} fecha anterior al {fecha_desde}, desde "
                "donde se consultó ARCA: hay que buscarlos en el mes que corresponde."
            )
        if tiques:
            partes.append(
                f"{len(tiques)} {'es tique o extracto bancario' if len(tiques) == 1 else 'son tiques o extractos bancarios'}: "
                "ARCA no los informa en Mis Comprobantes, es normal."
            )
        if exterior:
            partes.append(
                f"{len(exterior)} de {'proveedor' if len(exterior) == 1 else 'proveedores'} del exterior (CUIT genérico): "
                "ARCA no los informa, es normal."
            )
        errores.append(error(
            "faltante_en_arca", "corregir" if falta_a else "info",
            f"Partidas del {libro} no encontradas en ARCA",
            " ".join(partes),
            ["Revisar en Xubio", "Consultar al cliente"] if falta_a else ["Sin acción"],
            falta_a + normales,
            hoja="Mis Comprobantes",
            a_corregir=len(falta_a),
        ))

    # Duplicados reales: mismo CUIT, mismo número y mismo tipo (una factura y una
    # nota de crédito pueden compartir número). El mismo número de proveedores
    # distintos tampoco es un error.
    repetidos = []
    copias = 0
    if 'CUIT' in df_xubio.columns:
        cuits = df_xubio['CUIT'].map(_solo_digitos)
        claves = cuits + "|" + df_xubio['Comprobante'].astype(str) + "|" + df_xubio['Tipo'].map(_clase_comprobante)
        mask = claves.duplicated(keep=False) & (cuits != "")
        repetidos = filas(df_xubio[mask], columnas_xubio, "xubio")
        copias = int(claves[mask].duplicated(keep="first").sum())  # las que sobran
    if repetidos:
        errores.append(error(
            "duplicado", "corregir",
            f"Cargado dos veces en el {libro}",
            "Mismo comprobante, mismo tipo y mismo CUIT repetido en Xubio.",
            ["Eliminar en Xubio"],
            repetidos,
            hoja="Libro Iva",
            a_corregir=copias,
        ))

    return errores


# --- Errores marcados en el Excel --------------------------------------------
# Las filas con error van en negrita (sin colores nuevos: los del Excel de
# siempre quedan como estaban). Solo los que hay que corregir, no los informativos.
ERRORES_EN_NEGRITA = {
    "duplicado": "Duplicado",
    "letra_distinta": "Letra distinta",
    "tipo_distinto": "Tipo distinto",
    "cuit_distinto": "CUIT distinto",
    "numero_distinto": "Número distinto",
    "importe_distinto": "Importe distinto",
    "total_no_cierra": "Columnas no suman el total",
    "faltante_en_xubio": "No está subido a Xubio",
    "faltante_en_arca": "Faltante en ARCA",
}


def _clave_fila(cuit, comprobante, tipo) -> tuple[str, str, str]:
    return (_solo_digitos(cuit), str(comprobante or "").strip(), _clase_comprobante(tipo))


def _claves_de_error(e: dict) -> tuple[set, set]:
    """Las filas (CUIT, comprobante, clase) de ARCA y de Xubio que tocan el error."""
    arca, xubio = set(), set()
    for item in e.get("comprobantes", []):
        if "fila_arca" in item:  # letra distinta
            fa = {c["columna"]: c["valor"] for c in item["fila_arca"]}
            fx = {c["columna"]: c["valor"] for c in item["fila_xubio"]}
            arca.add(_clave_fila(item["cuit"], item["comprobante_arca"], fa.get("Tipo")))
            xubio.add(_clave_fila(item["cuit"], item["comprobante_xubio"], fx.get("Tipo")))
            continue
        f = {c["columna"]: c["valor"] for c in item.get("fila", [])}
        if item.get("origen") == "arca":
            arca.add(_clave_fila(f.get("Nro. Doc."), f.get("Comprobante"), f.get("Tipo")))
        else:
            xubio.add(_clave_fila(f.get("CUIT"), f.get("Comprobante"), f.get("Tipo")))
    return arca, xubio


def _columnas(ws) -> dict[str, int]:
    return {str(c.value).strip().lower(): c.column for c in ws[1] if c.value is not None}


def marcar_errores(wb, errores: list[dict], operacion: str) -> None:
    """Pinta de rojo claro y pone en negrita, en «Mis Comprobantes» y «Libro Iva»,
    las filas con error. Las columnas amarillas (totales y ajustes) quedan como están."""
    a_marcar = [e for e in errores if e["tipo"] in ERRORES_EN_NEGRITA and e.get("gravedad") != "info"]
    if not a_marcar:
        return
    claves = {
        e["tipo"]: _claves_de_error({**e, "comprobantes": [c for c in e["comprobantes"] if not c.get("motivo")]})
        for e in a_marcar
    }
    negrita = Font(bold=True)
    rojo_claro = PatternFill(start_color="FFCCCC", end_color="FFCCCC", fill_type="solid")

    def resaltar(ws, fila, hasta):
        for c in range(1, hasta + 1):
            celda = ws.cell(row=fila, column=c)
            # Negrita sin perder el color (las NC siguen en rojo).
            celda.font = Font(bold=True, color=celda.font.color) if celda.font.color is not None else negrita
            if not str(celda.fill.start_color.rgb or "").endswith("FFFF00"):
                celda.fill = rojo_claro

    if "Mis Comprobantes" in wb.sheetnames:
        ws = wb["Mis Comprobantes"]
        col = _columnas(ws)
        c_tipo = col.get("tipo")
        c_pto = col.get("punto de venta")
        c_num = col.get("número desde")
        c_doc = next((v for k, v in col.items() if k.startswith("nro. doc")), None)
        hasta = col.get("total ajustado", ws.max_column)
        if c_tipo and c_pto and c_num and c_doc:
            for fila in range(2, ws.max_row + 1):
                if str(ws.cell(fila, 1).value or "").startswith("Partidas del Libro IVA"):
                    break  # desde acá son las filas de Xubio agregadas al final
                tipo = str(ws.cell(fila, c_tipo).value or "")
                pto, num = ws.cell(fila, c_pto).value, ws.cell(fila, c_num).value
                if not tipo or pto in (None, "") or num in (None, ""):
                    continue
                try:
                    comp = f"{tipo.strip()[-1:].upper()}-{int(float(pto)):05d}-{int(float(num)):08d}"
                except (TypeError, ValueError):
                    continue
                clave = _clave_fila(ws.cell(fila, c_doc).value, comp, tipo)
                if any(clave in arca for arca, _ in claves.values()):
                    resaltar(ws, fila, hasta)

    if "Libro Iva" in wb.sheetnames:
        ws = wb["Libro Iva"]
        col = _columnas(ws)
        c_tipo, c_comp, c_cuit = col.get("tipo"), col.get("comprobante"), col.get("cuit")
        c_est = col.get("estado conciliación")
        hasta = c_est or ws.max_column
        if c_tipo and c_comp and c_cuit:
            for fila in range(2, ws.max_row + 1):
                comp = ws.cell(fila, c_comp).value
                if not comp:
                    continue
                clave = _clave_fila(ws.cell(fila, c_cuit).value, comp, ws.cell(fila, c_tipo).value)
                for tipo_error, (_, xubio) in claves.items():
                    if clave in xubio:
                        resaltar(ws, fila, hasta)
                        if c_est and tipo_error in ("letra_distinta", "tipo_distinto", "duplicado", "cuit_distinto", "numero_distinto", "importe_distinto"):
                            ws.cell(fila, c_est).value = ERRORES_EN_NEGRITA[tipo_error]
                        break


def formula_estado(fila: int, v_iva: str, v_tot: str, d_iva: str, d_tot: str) -> str:
    """ESTADO CONCILIACIÓN de una fila del Libro IVA (las letras de sus columnas).

    «Faltante en ARCA» solo si ARCA no trajo nada. Con par, una diferencia chica es
    redondeo: hasta $1 en el total y, en el IVA, hasta $1 o el 0,05 % (una factura en
    dólares pasa a pesos con los centavos multiplicados por el tipo de cambio)."""
    vi, vt, di, dt = (f"{c}{fila}" for c in (v_iva, v_tot, d_iva, d_tot))
    return (
        f'=IF(AND(ABS({di})<=0.02, ABS({dt})<=0.02), "Ok", '
        f'IF(AND({vi}=0, {vt}=0), "Faltante en ARCA", '
        f'IF(ABS({dt})>{TOLERANCIA_IMPORTE:g}, "Importe distinto", '
        f'IF(ABS({di})<=MAX({TOLERANCIA_IMPORTE:g}, ABS({vi})*0.0005), "Ok (redondeo)", "IVA distinto"))))'
    )


def conciliar_exacto(wb) -> None:
    """Compras: cada fila del Libro IVA toma los importes de SU fila de ARCA.
    Los colores de siempre (rosa de duplicado, amarillo de totales) no se tocan.

    El VLOOKUP por número solo agarraba el primer comprobante con ese número:
    si dos proveedores (o una factura y su NC) comparten número, uno quedaba
    como «Duplicado» en 0 o tomaba el importe del otro. Acá se busca por CUIT +
    comprobante + tipo y se referencia la celda exacta de «Mis Comprobantes».
    """
    if "Mis Comprobantes" not in wb.sheetnames or "Libro Iva" not in wb.sheetnames:
        return
    wa, wx = wb["Mis Comprobantes"], wb["Libro Iva"]
    ca, cx = _columnas(wa), _columnas(wx)
    a_tipo, a_pto, a_num = ca.get("tipo"), ca.get("punto de venta"), ca.get("número desde")
    a_doc = next((v for k, v in ca.items() if k.startswith("nro. doc")), None)
    a_iva, a_tot = ca.get("iva ajustado"), ca.get("total ajustado")
    x_tipo, x_comp, x_cuit = cx.get("tipo"), cx.get("comprobante"), cx.get("cuit")
    x_viva, x_vtot = cx.get("total iva s/arca"), cx.get("total monto s/arca")
    x_diva, x_dtot, x_est = cx.get("diferencia iva"), cx.get("diferencia monto"), cx.get("estado conciliación")
    if not all((a_tipo, a_pto, a_num, a_doc, a_iva, a_tot, x_tipo, x_comp, x_cuit, x_viva, x_vtot, x_diva, x_dtot, x_est)):
        return

    filas_arca: dict[tuple, list[int]] = {}
    for r in range(2, wa.max_row + 1):
        if str(wa.cell(r, 1).value or "").startswith("Partidas del Libro IVA"):
            break
        tipo = str(wa.cell(r, a_tipo).value or "")
        pto, num = wa.cell(r, a_pto).value, wa.cell(r, a_num).value
        try:
            comp = f"{tipo.strip()[-1:].upper()}-{int(float(pto)):05d}-{int(float(num)):08d}"
        except (TypeError, ValueError):
            continue
        filas_arca.setdefault(_clave_fila(wa.cell(r, a_doc).value, comp, tipo), []).append(r)

    l_iva, l_tot = get_column_letter(a_iva), get_column_letter(a_tot)
    l_diva, l_dtot = get_column_letter(x_diva), get_column_letter(x_dtot)
    for r in range(2, wx.max_row + 1):
        if str(wx.cell(r, 1).value or "").startswith("Partidas de ARCA"):
            break
        comp = wx.cell(r, x_comp).value
        tipo = str(wx.cell(r, x_tipo).value or "")
        if not comp or "extracto" in tipo.lower():
            continue
        disponibles = filas_arca.get(_clave_fila(wx.cell(r, x_cuit).value, comp, tipo))
        if disponibles:
            fa = disponibles.pop(0)
            wx.cell(r, x_viva).value = f"='Mis Comprobantes'!{l_iva}{fa}"
            wx.cell(r, x_vtot).value = f"='Mis Comprobantes'!{l_tot}{fa}"
        else:
            wx.cell(r, x_viva).value = 0
            wx.cell(r, x_vtot).value = 0
        wx.cell(r, x_est).value = formula_estado(
            r, get_column_letter(x_viva), get_column_letter(x_vtot), l_diva, l_dtot,
        )


AZUL_IVA = PatternFill(start_color="CCE8FF", end_color="CCE8FF", fill_type="solid")


# «Banco …», «Bco. Galicia», «HSBC Bank», o el banco cargado solo con su marca
# («BBVA», «ICBC»…). Solo cuenta junto con una nota de débito sin nada en ARCA.
_ES_BANCO = re.compile(
    r"\bBANCO\b|\w*BANK\b|\bBCO\b|\bBANCOR\b|\bBAPRO\b|\bBBVA\b|\bHSBC\b|\bICBC\b|\bCREDICOOP\b|"
    r"\bSUPERVIELLE\b|\bSANTANDER\b|\bCOMAFI\b|\bITA[UÚ]\b",
    re.IGNORECASE,
)


def _es_liquidacion(tipo) -> bool:
    """Tipos 60 a 64 de ARCA («63 - Liquidaciónes A»). Las de servicios públicos (luz,
    gas, agua: tipos 17 y 18) son facturas comunes: se cargan como cualquier otra."""
    t = str(tipo or "").lower()
    return "liquidaci" in t and not re.search(r"servicios?\s+p[úu]b", t)


def _fuera_de_arca(df_sin_par: pd.DataFrame) -> int:
    """Cuántos del libro sin par son tiques o extractos: ARCA no los informa, así que
    no cuentan al comparar cuántos comprobantes trajo cada uno."""
    if df_sin_par.empty or "Tipo" not in df_sin_par.columns:
        return 0
    return int(df_sin_par["Tipo"].astype(str).str.lower().str.contains("tique|extracto", na=False).sum())


def _signo_para_nc(es_nota_credito: bool, total: float) -> int:
    """Por cuánto multiplicar los importes de una fila para que una nota de crédito
    reste. Unos libros ya la traen en negativo (ahí no se toca). El resto va con el
    signo que trae cada importe: un no gravado negativo en una factura tiene que
    seguir restando (pasado a positivo, la fila sumaba de más)."""
    return -1 if es_nota_credito and total > 0 else 1


def _debitos_bancarios_como_extracto(df_libro: pd.DataFrame, cuits_arca: pd.Series) -> pd.Series:
    """Las notas de débito de un banco que no tiene ningún comprobante en ARCA en el
    período son débitos del resumen bancario (comisiones, mantenimiento, IVA): se
    computan con el resumen y no pasan por «Mis Comprobantes». Se tratan como un
    extracto («no figura en ARCA (normal)»), no como un faltante a revisar.

    Si el banco sí emite comprobantes electrónicos (ej. COMAFI), sus notas de débito
    se cruzan como cualquier otra: ahí un faltante es real.
    """
    tipos = df_libro['Tipo'].copy()
    if 'Proveedor' not in df_libro.columns or 'CUIT' not in df_libro.columns:
        return tipos
    en_arca = set(cuits_arca.map(_solo_digitos)) - {""}
    tipo_txt = tipos.astype(str).str.lower()
    es_nd = tipo_txt.str.contains(r"d[ée]bito", na=False) & ~tipo_txt.str.contains("extracto", na=False)
    es_banco = df_libro['Proveedor'].astype(str).str.contains(_ES_BANCO, na=False)
    sin_arca = ~df_libro['CUIT'].map(_solo_digitos).isin(en_arca)
    tipos[es_nd & es_banco & sin_arca] = "Extracto Bancario"
    return tipos


def _es_nc(tipo) -> bool:
    t = str(tipo or "").lower()
    return ("crédito" in t or "credito" in t) and "factura" not in t


def _comp_arca(tipo, pto, num) -> str | None:
    """«A-00001-00000123» de una fila de ARCA (tipo «1 - Factura A»)."""
    tipo = str(tipo or "").strip()
    if not tipo or pto in (None, "") or num in (None, ""):
        return None
    try:
        return f"{tipo[-1:].upper()}-{int(float(pto)):05d}-{int(float(num)):08d}"
    except (TypeError, ValueError):
        return None


def _estado_iva(iva_libro: float, tot_libro: float, iva_arca: float, tot_arca: float) -> str:
    """La misma regla que `formula_estado`, en Python."""
    di, dt = iva_libro - iva_arca, tot_libro - tot_arca
    if abs(di) <= 0.02 and abs(dt) <= 0.02:
        return "Ok"
    if iva_arca == 0 and tot_arca == 0:
        return "Faltante en ARCA"
    if abs(dt) > TOLERANCIA_IMPORTE:
        return "Importe distinto"
    if abs(di) <= max(TOLERANCIA_IMPORTE, abs(iva_arca) * 0.0005):
        return "Ok (redondeo)"
    return "IVA distinto"


def pintar_iva_distinto(wb, operacion: str) -> int:
    """Pinta de azul clarito (fondo real, no formato condicional) las filas con
    «IVA distinto» en «Libro Iva», su par en «Mis Comprobantes» y en «Resumen».

    El estado lo da una fórmula de Excel que openpyxl no calcula: acá se repite
    la cuenta con los valores de las celdas y la misma regla (`_estado_iva`).
    Devuelve cuántas filas del libro quedaron marcadas."""
    if "Mis Comprobantes" not in wb.sheetnames or "Libro Iva" not in wb.sheetnames:
        return 0
    wa, wx = wb["Mis Comprobantes"], wb["Libro Iva"]
    ca, cx = _columnas(wa), _columnas(wx)
    a_tipo, a_pto, a_num = ca.get("tipo"), ca.get("punto de venta"), ca.get("número desde")
    a_doc = next((v for k, v in ca.items() if k.startswith("nro. doc")), None)
    a_iva = ca.get("total iva") or ca.get("iva")
    a_tot = ca.get("imp. total")
    a_tc = ca.get("tipo cambio")
    a_hasta = ca.get("total ajustado", wa.max_column)
    x_tipo, x_comp, x_cuit = cx.get("tipo"), cx.get("comprobante"), cx.get("cuit")
    x_tot, x_est = cx.get("total"), cx.get("estado conciliación")
    x_ivas = [c for k, c in cx.items() if "iva" in k and "%" in k]
    if not all((a_tipo, a_pto, a_num, a_iva, a_tot, x_comp, x_tot, x_est)):
        return 0

    # ARCA: importes ya con signo y tipo de cambio (como «IVA/Total Ajustado»).
    arca_por_clave: dict[tuple, list[int]] = {}
    arca_por_comp: dict[str, int] = {}
    importes: dict[int, tuple[float, float]] = {}
    for r in range(2, wa.max_row + 1):
        if str(wa.cell(r, 1).value or "").startswith("Partidas del Libro IVA"):
            break
        tipo = wa.cell(r, a_tipo).value
        comp = _comp_arca(tipo, wa.cell(r, a_pto).value, wa.cell(r, a_num).value)
        if not comp:
            continue
        signo = -1 if _es_nc(tipo) else 1
        tc = _numero(wa.cell(r, a_tc).value) if a_tc else None
        tc = tc if tc and tc > 1 else 1.0
        iva = abs(_numero(wa.cell(r, a_iva).value) or 0.0) * signo * tc
        tot = abs(_numero(wa.cell(r, a_tot).value) or 0.0) * signo * tc
        importes[r] = (iva, tot)
        if a_doc:
            arca_por_clave.setdefault(_clave_fila(wa.cell(r, a_doc).value, comp, tipo), []).append(r)
        # Ventas busca por la columna A (la clave del VLOOKUP): el primero gana.
        arca_por_comp.setdefault(str(wa.cell(r, 1).value or comp).strip(), r)

    marcados: set[str] = set()
    marcados_doc: set[tuple[str, str]] = set()
    for r in range(2, wx.max_row + 1):
        if str(wx.cell(r, 1).value or "").startswith("Partidas de ARCA"):
            break
        estado = wx.cell(r, x_est).value
        # Solo las filas que concilia la fórmula: las que ya tienen un estado
        # escrito (duplicado, letra distinta…) se dejan como están.
        if not (isinstance(estado, str) and estado.startswith("=IF(")):
            continue
        comp = str(wx.cell(r, x_comp).value or "").strip()
        tipo = wx.cell(r, x_tipo).value if x_tipo else ""
        if not comp or "extracto" in str(tipo or "").lower():
            continue
        fa = None
        if operacion == "Compras" and a_doc and x_cuit:
            lista = arca_por_clave.get(_clave_fila(wx.cell(r, x_cuit).value, comp, tipo))
            fa = lista.pop(0) if lista else None
        else:
            fa = arca_por_comp.get(comp)
        iva_arca, tot_arca = importes.get(fa, (0.0, 0.0))
        iva_libro = sum(_numero(wx.cell(r, c).value) or 0.0 for c in x_ivas)
        tot_libro = _numero(wx.cell(r, x_tot).value) or 0.0
        if _estado_iva(iva_libro, tot_libro, iva_arca, tot_arca) != "IVA distinto":
            continue
        for c in range(1, x_est + 1):
            wx.cell(r, c).fill = AZUL_IVA
            wx.cell(r, c).font = Font(bold=True, color=wx.cell(r, c).font.color)
        if fa:
            for c in range(1, a_hasta + 1):
                wa.cell(fa, c).fill = AZUL_IVA
                wa.cell(fa, c).font = Font(bold=True, color=wa.cell(fa, c).font.color)
        marcados.add(comp)
        # El CUIT de ARCA: dos proveedores pueden compartir número de comprobante.
        if fa and a_doc:
            marcados_doc.add((_solo_digitos(wa.cell(fa, a_doc).value), comp))

    if marcados and "Resumen" in wb.sheetnames:
        wr = wb["Resumen"]
        cr = _columnas(wr)
        r_tipo, r_pto, r_num = cr.get("tipo"), cr.get("punto de venta"), cr.get("número desde")
        r_doc = next((v for k, v in cr.items() if k.startswith("nro. doc")), None)
        if r_tipo and r_pto and r_num:
            for r in range(2, wr.max_row + 1):
                comp = _comp_arca(wr.cell(r, r_tipo).value, wr.cell(r, r_pto).value, wr.cell(r, r_num).value)
                if r_doc and marcados_doc:
                    marcar = (_solo_digitos(wr.cell(r, r_doc).value), comp) in marcados_doc
                else:
                    marcar = comp in marcados
                if marcar:
                    for c in range(1, wr.max_column + 1):
                        wr.cell(r, c).fill = AZUL_IVA
                        wr.cell(r, c).font = Font(bold=True, color=wr.cell(r, c).font.color)
    return len(marcados)


def _etiqueta_xubio(item: dict) -> str:
    f = {c["columna"]: c["valor"] for c in item.get("fila", [])}
    tipo = str(f.get("Tipo") or "").lower()
    if item.get("motivo") == "exterior":
        return "Proveedor del exterior: no figura en ARCA (normal)"
    if "extracto" in tipo:
        return "Extracto bancario: no figura en ARCA (normal)"
    if "tique" in tipo:
        return "Tique: no figura en ARCA (normal)"
    return "No está en ARCA: revisar la carga en Xubio"


ETIQUETA_ARCA = {
    "faltante_en_xubio": "No está subido a Xubio",
    "total_no_cierra": "Las columnas no suman el Imp. Total: revisar la factura",
    "liquidacion_bancaria": "Liquidación bancaria: en Xubio está como extracto",
    "liquidacion_sin_extracto": "Liquidación bancaria: falta cargar el extracto en Xubio",
    "letra_distinta": "Letra distinta: corregir en Xubio",
    "tipo_distinto": "Tipo distinto: corregir en Xubio",
    "numero_distinto": "Número distinto: ya está en Xubio con otro número, no cargar de nuevo",
}


def etiquetar_filas(wb, errores: list[dict], libro_propio: bool = False) -> None:
    """Escribe qué pasa con cada fila sin par, en palabras: en «Libro Iva» en
    ESTADO CONCILIACIÓN y en el bloque naranja de «Mis Comprobantes» en una
    columna «Motivo»."""
    de_arca: dict[tuple, str] = {}
    de_xubio: dict[tuple, str] = {}
    for e in errores:
        if e["tipo"] == "numero_distinto":
            pares = e["comprobantes"]  # ARCA, libro, ARCA, libro…
            for fa, fx in zip(pares[::2], pares[1::2]):
                de_xubio[_clave_fila(_valor(fx, "CUIT"), _valor(fx, "Comprobante"), _valor(fx, "Tipo"))] = (
                    f"Número distinto: en ARCA es {_valor(fa, 'Comprobante')}"
                )
        for item in e.get("comprobantes", []):
            if "fila_arca" in item:
                fa = {c["columna"]: c["valor"] for c in item["fila_arca"]}
                fx = {c["columna"]: c["valor"] for c in item["fila_xubio"]}
                de_arca[_clave_fila(item["cuit"], item["comprobante_arca"], fa.get("Tipo"))] = ETIQUETA_ARCA["letra_distinta"]
                de_xubio[_clave_fila(item["cuit"], item["comprobante_xubio"], fx.get("Tipo"))] = (
                    f"Letra distinta: en ARCA es {item['comprobante_arca']}"
                )
                continue
            f = {c["columna"]: c["valor"] for c in item.get("fila", [])}
            if item.get("origen") == "arca":
                motivo = {
                    "liquidacion": "liquidacion_bancaria",
                    "liquidacion_sin_extracto": "liquidacion_sin_extracto",
                }.get(item.get("motivo"))
                clave_tipo = motivo or e["tipo"]
                if clave_tipo in ETIQUETA_ARCA:
                    de_arca[_clave_fila(f.get("Nro. Doc."), f.get("Comprobante"), f.get("Tipo"))] = ETIQUETA_ARCA[clave_tipo]
            else:
                clave = _clave_fila(f.get("CUIT"), f.get("Comprobante"), f.get("Tipo"))
                if e["tipo"] == "tipo_distinto":
                    de_xubio[clave] = "Tipo distinto: corregir en Xubio"
                elif e["tipo"] == "duplicado":
                    de_xubio[clave] = "Duplicado: cargado dos veces en Xubio"
                elif e["tipo"] == "faltante_en_arca":
                    de_xubio[clave] = _etiqueta_xubio(item)
    if not (de_arca or de_xubio):
        return
    if libro_propio:
        de_arca = {k: sin_xubio(v) for k, v in de_arca.items()}
        de_xubio = {k: sin_xubio(v) for k, v in de_xubio.items()}

    if "Libro Iva" in wb.sheetnames:
        ws = wb["Libro Iva"]
        col = _columnas(ws)
        c_tipo, c_comp, c_cuit, c_est = col.get("tipo"), col.get("comprobante"), col.get("cuit"), col.get("estado conciliación")
        if c_tipo and c_comp and c_cuit and c_est:
            en_bloque_arca = False
            for fila in range(2, ws.max_row + 1):
                if str(ws.cell(fila, 1).value or "").startswith("Partidas de ARCA"):
                    en_bloque_arca = True
                    continue
                comp = ws.cell(fila, c_comp).value
                if not comp:
                    continue
                clave = _clave_fila(ws.cell(fila, c_cuit).value, comp, ws.cell(fila, c_tipo).value)
                texto = (de_arca if en_bloque_arca else de_xubio).get(clave)
                if texto:
                    ws.cell(fila, c_est).value = texto

    if "Mis Comprobantes" in wb.sheetnames:
        ws = wb["Mis Comprobantes"]
        col = _columnas(ws)
        c_tipo = col.get("tipo")
        c_doc = next((v for k, v in col.items() if k.startswith("nro. doc")), None)
        c_motivo = col.get("total ajustado", ws.max_column) + 1
        titulo = None
        for fila in range(2, ws.max_row + 1):
            a = str(ws.cell(fila, 1).value or "")
            if a.startswith("Partidas del Libro IVA"):
                titulo = fila
                ws.cell(fila + 1, c_motivo, "Motivo").font = Font(bold=True)
                continue
            if titulo is None or fila <= titulo + 1 or not c_tipo or not c_doc:
                continue
            if not a or a.upper().startswith("TOTALES") or a.upper().startswith("DIFERENCIA"):
                continue
            clave = _clave_fila(ws.cell(fila, c_doc).value, a, ws.cell(fila, c_tipo).value)
            texto = de_xubio.get(clave)
            if texto:
                ws.cell(fila, c_motivo, texto)
        if titulo is not None:
            ws.column_dimensions[get_column_letter(c_motivo)].width = 52


def procesar_cruce(
    empresa,
    operacion,
    fecha_desde,
    fecha_hasta,
    directorio_guardado,
    ruta_arca_manual=None,
    ruta_xubio_manual=None,
    log: Callable[[str], None] = print,
    ruta_salida_manual=None,
    avisar_letras_distintas: Callable[[list[dict]], None] | None = None,
    avisar_errores: Callable[[list[dict]], None] | None = None,
    avisar_resumen: Callable[[dict], None] | None = None,
    avisar_datos: Callable[[dict], None] | None = None,
    libro_xubio_vacio: bool = False,
) -> str:
    """Genera el control de facturas y devuelve la ruta del Excel.

    Nunca frena por duplicados ni por letras distintas: los anota y sigue.

    `libro_xubio_vacio`: Xubio contestó bien y sin comprobantes (no
    baja archivo): sin el Libro IVA se cruza contra uno vacío en vez de dar error.

    `avisar_datos`: recibe las filas de ARCA y del Libro IVA que se cruzaron, ya
    limpias (con ellas se llena el auxiliar FO 04-01).
    """
    log(f"      [INFO] Iniciando cruce FO 04-01 para {empresa} ({operacion})")
    
    # 1. RUTAS DE LOS ARCHIVOS
    tipo_arca = "Emitidos" if operacion == "Ventas" else "Recibidos"
    mes_anio_desde = formatear_mes_anio(fecha_desde)
    mes_anio_hasta = formatear_mes_anio(fecha_hasta)
    f_desde_limpia = fecha_desde.replace("/", "-")
    f_hasta_limpia = fecha_hasta.replace("/", "-")
    
    cliente_limpio_arca = re.sub(r'[\\/*?:"<>|]', "", empresa)
    nombre_seguro_xubio = "".join(c for c in empresa if c.isalnum() or c in "._- ").strip()
    
    ruta_arca = ruta_arca_manual if ruta_arca_manual else os.path.join(directorio_guardado, f"Mis comprobantes - {tipo_arca} - {cliente_limpio_arca} - {mes_anio_desde} al {mes_anio_hasta}.xlsx")
    ruta_xubio = ruta_xubio_manual if ruta_xubio_manual else os.path.join(directorio_guardado, f"IVA {operacion.upper()} - {nombre_seguro_xubio} - {f_desde_limpia} al {f_hasta_limpia}.xlsx")
    
    # Cada auditoría del mismo período es un control nuevo: no pisa los anteriores.
    ruta_control, numero_control, previos = ruta_siguiente_control(
        directorio_guardado, operacion, fecha_desde, empresa
    )
    # Al re-chequear con el Libro IVA corregido se reescribe el mismo AUX del control.
    ruta_salida = str(ruta_salida_manual) if ruta_salida_manual else str(ruta_control)

    if not ruta_arca_manual and not os.path.exists(ruta_arca):
        # ARCA no tenía comprobantes: el bot lo guarda como «… - (sin movimientos) - <período>.xlsx».
        vacio = os.path.join(
            directorio_guardado,
            f"Mis comprobantes - {tipo_arca} - {cliente_limpio_arca} - (sin movimientos) - {mes_anio_desde} al {mes_anio_hasta}.xlsx",
        )
        if os.path.exists(vacio):
            ruta_arca = vacio
    if not os.path.exists(ruta_arca):
        raise ArchivoNoEncontrado(
            f"No se encontró el archivo de ARCA esperado:\n{ruta_arca}",
            detalle={"cliente": empresa, "paso": "auditoria", "ruta": ruta_arca},
        )
    sin_libro_xubio = not os.path.exists(ruta_xubio)
    if sin_libro_xubio and libro_xubio_vacio:
        log(f"      [INFO] Xubio no tiene registros de {operacion} en el período: se cruza contra un Libro IVA vacío.")
    elif sin_libro_xubio:
        raise ArchivoNoEncontrado(
            f"No se encontró el archivo de Xubio esperado:\n{ruta_xubio}",
            detalle={"cliente": empresa, "paso": "auditoria", "ruta": ruta_xubio},
        )

    if previos:
        anterior = previos[-1]
        log(
            f"      [INFO] {operacion}: {ordinal(numero_control)} control "
            f"(el {ordinal(anterior.numero)} fue el "
            f"{anterior.modificado.strftime('%d/%m/%Y %H:%M')})"
        )
    else:
        log(f"      [INFO] {operacion}: 1er control del período")

    # =========================================================
    # LIMPIEZA DE NÚMEROS Y FECHAS
    # =========================================================
    def format_to_dd_mm_yyyy(x):
        if pd.isna(x): return ''
        s = str(x).strip()
        if s == '' or s.lower() == 'nan' or s.lower() == 'nat' or 'total' in s.lower(): return ''
        s = s.split(' ')[0] 
        m1 = re.match(r'^(\d{4})[-/](\d{2})[-/](\d{2})$', s)
        if m1: return f"{m1.group(3)}/{m1.group(2)}/{m1.group(1)}"
        m2 = re.match(r'^(\d{2})[-/](\d{2})[-/](\d{4})$', s)
        if m2: return f"{m2.group(1)}/{m2.group(2)}/{m2.group(3)}"
        if s.isdigit() and int(s) > 30000:
            try: return pd.to_datetime(int(s), unit='D', origin='1899-12-30').strftime('%d/%m/%Y')
            except: pass
        return s

    def parse_num(val):
        """ Limpiador universal de números: soporta floats, strings de Excel o de CSV. """
        if pd.isna(val) or val == '' or str(val).strip() == '-': return 0.0
        if isinstance(val, (int, float)): return float(val)
        v = str(val).replace('$', '').replace(' ', '').strip()
        if v == '': return 0.0
        is_neg = v.startswith('-') or (v.startswith('(') and v.endswith(')'))
        v = re.sub(r'[^\d,\.]', '', v)
        if ',' in v and '.' in v:
            v = v.replace('.', '').replace(',', '.')
        elif ',' in v:
            v = v.replace(',', '.')
        try:
            num = float(v)
            return -num if is_neg else num
        except ValueError:
            return 0.0

    # 1. CARGA Y LIMPIEZA DE ARCA
    df_arca = pd.read_csv(ruta_arca, skiprows=1) if ruta_arca.endswith('.csv') else pd.read_excel(ruta_arca, skiprows=1)
    df_arca.columns = df_arca.columns.str.strip()
    
    if 'Tipo' in df_arca.columns: df_arca = df_arca.dropna(subset=['Tipo'])
    else: df_arca = df_arca.dropna(how='all')

    df_arca.insert(0, 'Clave_Conciliacion', '')
    def extraer_letra(t):
        texto = str(t).upper()
        
        # 1. Buscamos inteligentemente las letras estándar (A, B, C, E, M) que estén solas como "palabra"
        match = re.search(r'\b([ABCEM])\b', texto)
        if match:
            return match.group(1)
            
        # 2. Si es un comprobante muy raro que no tiene letra aislada, usamos el método viejo (al revés)
        match_fallback = re.search(r'([A-Z])', texto[::-1])
        return match_fallback.group(1) if match_fallback else ''
    
    df_arca_temp = df_arca.copy()
    letra_tmp = df_arca_temp['Tipo'].apply(extraer_letra) if 'Tipo' in df_arca_temp.columns else pd.Series(['']*len(df_arca_temp))
    pto_tmp = df_arca_temp['Punto de Venta'].fillna(0).astype(str).str.replace(r'\.0$', '', regex=True).str.zfill(5) if 'Punto de Venta' in df_arca_temp.columns else pd.Series(['00000']*len(df_arca_temp))
    num_tmp = df_arca_temp['Número Desde'].fillna(0).astype(str).str.replace(r'\.0$', '', regex=True).str.zfill(8) if 'Número Desde' in df_arca_temp.columns else pd.Series(['00000000']*len(df_arca_temp))
    
    df_arca_temp['Clave_Py'] = letra_tmp + "-" + pto_tmp + "-" + num_tmp
    df_arca['Clave_Conciliacion'] = df_arca_temp['Clave_Py']
    df_arca_temp = df_arca_temp[df_arca_temp['Clave_Py'].astype(str).str.strip() != '-00000-00000000']
    
    arca_map = {
        'fecha': next((c for c in df_arca.columns if 'fecha' in str(c).lower()), None),
        'tipo': next((c for c in df_arca.columns if 'tipo' in str(c).lower() and 'cambio' not in str(c).lower()), None),
        'pto': next((c for c in df_arca.columns if 'punto de venta' in str(c).lower()), None),
        'num': next((c for c in df_arca.columns if 'número desde' in str(c).lower()), None),
        # Por título: «Nro. Doc. Emisor» en Recibidos, «Nro. Doc. Receptor» en Emitidos.
        'cuit': next((c for c in df_arca.columns if 'nro. doc' in str(c).lower()), df_arca.columns[8] if len(df_arca.columns) > 8 else None),
        'prov': next((c for c in df_arca.columns if 'denominaci' in str(c).lower()), None),
        'neto': next((c for c in df_arca.columns if 'neto gravado total' in str(c).lower() or ('neto' in str(c).lower() and 'total' in str(c).lower())), 
                     next((c for c in df_arca.columns if 'neto' in str(c).lower() and 'gravado' in str(c).lower() and '0%' not in str(c).lower() and 'no' not in str(c).lower()), None)),
        'exe': next((c for c in df_arca.columns if 'exent' in str(c).lower() or 'no gravado' in str(c).lower()), None),
        'iva': next((c for c in df_arca.columns if 'total iva' in str(c).lower() or 'iva' == str(c).lower().strip()), None),
        'trib': next((c for c in df_arca.columns if 'otros tributos' in str(c).lower() or 'tributos' in str(c).lower()), None),
        'tot': next((c for c in df_arca.columns if 'imp. total' in str(c).lower()),
                    next((c for c in df_arca.columns if 'total' in str(c).lower() and 'iva' not in str(c).lower() and 'neto' not in str(c).lower()), None)),
        'tc': next((c for c in df_arca.columns if 'tipo cambio' in str(c).lower()), None)
    }

    if arca_map['fecha']:
        df_arca[arca_map['fecha']] = df_arca[arca_map['fecha']].apply(format_to_dd_mm_yyyy)
        df_arca_temp[arca_map['fecha']] = df_arca[arca_map['fecha']]
    # Para el «Resumen»: ARCA tal cual, antes de sumarle las partidas del Libro IVA.
    df_arca_resumen = df_arca.copy()

    usa_cuit = operacion == "Compras"
    col_doc_arca = next(
        (c for c in df_arca_temp.columns if 'nro. doc' in str(c).lower()), arca_map['cuit']
    )
    ident_a = _clave_identidad(df_arca_temp, col_doc_arca, 'Clave_Py', usa_cuit)
    dups_a = set(df_arca_temp['Clave_Py'][ident_a.duplicated(keep=False)])
    df_arca_temp['Clave_Unica'] = df_arca_temp['Clave_Py'] + "_" + df_arca_temp.groupby('Clave_Py').cumcount().astype(str)

    def normalize_comp_standard(x):
        s = str(x).strip().upper()
        match = re.search(r'([A-Z])[-\s]*(\d+)[-\s]*(\d+)', s)
        if match: return f"{match.group(1)}-{match.group(2).zfill(5)}-{match.group(3).zfill(8)}"
        return s

    # 2. CARGA INTELIGENTE DE LIBRO IVA
    if sin_libro_xubio:
        df_xubio_raw = pd.DataFrame()
    else:
        df_xubio_raw = pd.read_csv(ruta_xubio, header=None) if ruta_xubio.endswith('.csv') else pd.read_excel(ruta_xubio, header=None)
    
    nombre_xubio = os.path.basename(ruta_xubio)
    # MATERIALES SAN FERNANDO trae el Libro IVA de su sistema (no de Xubio).
    libro_propio = libro_iva_flexible.es_libro_propio(df_xubio_raw)
    # El Excel de MATERIALES se llama «Control de facturas…», sin «AUX - ».
    if not ruta_salida_manual and (libro_propio or usa_libro_propio(empresa)):
        ruta_salida = sin_prefijo_aux(ruta_salida)
    if libro_propio:
        log(f"      [INFO] {operacion}: Libro IVA del sistema del cliente (no de Xubio).")
        leido = libro_iva_flexible.leer(df_xubio_raw, nombre_xubio)
        for aviso in leido.avisos:
            log(f"      [AVISO] {operacion}: {aviso}")
        df_xubio = leido.tabla
    elif df_xubio_raw.empty:
        df_xubio = pd.DataFrame(columns=COLUMNAS_LIBRO_IVA)
    else:
        header_idx = fila_de_titulos_libro_iva(df_xubio_raw)
        if header_idx is None:
            raise ArchivoIlegible(
                f"No se encontró la fila de títulos (Fecha, Comprobante…) en el Libro IVA «{nombre_xubio}». "
                "Volvé a bajarlo de Xubio.",
                detalle={"cliente": empresa, "paso": "auditoria", "ruta": ruta_xubio},
            )
        df_xubio = pd.read_csv(ruta_xubio, skiprows=header_idx) if ruta_xubio.endswith('.csv') else pd.read_excel(ruta_xubio, skiprows=header_idx)
        df_xubio = columnas_libro_iva(df_xubio, nombre_xubio)
    nuevas_cols = list(COLUMNAS_LIBRO_IVA)

    if libro_propio:
        # Como el original: sus columnas tal cual, más «Comprobante» (A-00529-00027744)
        # y «Tipo» (Factura / Nota Crédito / Nota Débito) para cruzar con ARCA.
        df_xubio = df_xubio.dropna(subset=['Tipo SF'])
        df_xubio['Comprobante'] = df_xubio['Comprobante SF'].apply(normalize_comp_standard)
        df_xubio['Tipo'] = df_xubio['Tipo SF'].map(
            lambda t: TIPOS_LIBRO_PROPIO.get(str(t).strip().upper(), str(t).strip())
        )
        for col in IMPORTES_LIBRO_PROPIO:
            df_xubio[col] = df_xubio[col].apply(parse_num)
    else:
        df_xubio = df_xubio.dropna(subset=['Tipo'])
        df_xubio['Comprobante'] = df_xubio['Comprobante'].apply(normalize_comp_standard)
        df_xubio['Condición IVA'] = df_xubio['Condición IVA'].astype(str).replace(r'^\s*RI\s*$', 'Responsable Inscripto', regex=True)

        for col in nuevas_cols[6:22]:
            df_xubio[col] = df_xubio[col].apply(parse_num)

    if operacion == "Compras" and col_doc_arca is not None:
        df_xubio['Tipo'] = _debitos_bancarios_como_extracto(df_xubio, df_arca_temp[col_doc_arca])

    c_fec_x_clean = next((c for c in df_xubio.columns if 'fecha' in str(c).lower()), None)
    if c_fec_x_clean:
        df_xubio = df_xubio.dropna(subset=[c_fec_x_clean])
        df_xubio = df_xubio[df_xubio[c_fec_x_clean].astype(str).str.strip() != '']
        df_xubio = df_xubio[~df_xubio[c_fec_x_clean].astype(str).str.upper().str.contains('TOTAL', na=False)]
        df_xubio[c_fec_x_clean] = df_xubio[c_fec_x_clean].apply(format_to_dd_mm_yyyy)

    df_xubio = df_xubio[df_xubio['Comprobante'].astype(str).str.strip() != '']
    df_xubio = df_xubio[~df_xubio['Comprobante'].astype(str).str.upper().str.contains('NAN', na=False)]
    df_xubio = df_xubio[~df_xubio['Comprobante'].astype(str).str.upper().str.contains('NONE', na=False)]
    df_xubio = df_xubio[~df_xubio['Comprobante'].astype(str).str.upper().str.contains('TOTAL', na=False)]

    ident_x = _clave_identidad(df_xubio, 'CUIT', 'Comprobante', usa_cuit)
    no_extracto = ~df_xubio['Tipo'].astype(str).str.lower().str.contains('extracto', na=False)
    dups_x = set(df_xubio['Comprobante'][ident_x.duplicated(keep=False) & no_extracto])

    all_dups = dups_a.union(dups_x)

    # Misma factura (mismo CUIT, punto de venta y número) con otra letra en
    # Xubio: casi siempre un error de carga en el Libro IVA. No frena el control.
    letras_distintas = detectar_letras_distintas(
        df_arca_temp, df_xubio, col_doc_arca, arca_map['prov'],
        arca_map['fecha'],
        next((c for c in df_arca_temp.columns if 'imp. total' in str(c).lower()), arca_map['tot']),
    )
    if letras_distintas:
        aviso = texto_letras_distintas(empresa, operacion, letras_distintas)
        log(f"      [AVISO] {sin_xubio(aviso) if libro_propio else aviso}")
        if avisar_letras_distintas is not None:
            avisar_letras_distintas(letras_distintas)

    # Los duplicados no frenan el control: se marcan en el Excel y se anotan.
    if all_dups:
        log(
            f"      [AVISO] {operacion}: {len(dups_a)} comprobante(s) duplicado(s) en ARCA "
            f"y {len(dups_x)} en Xubio."
        )
    df_xubio['Clave_Unica'] = df_xubio['Comprobante'] + "_" + df_xubio.groupby('Comprobante').cumcount().astype(str)

    # 3. IDENTIFICACIÓN DE FALTANTES
    # Una sola comparación para la ventana de errores, el Excel y el CSV de Xubio:
    # (CUIT en Compras +) comprobante + clase (factura / NC / ND).
    df_faltantes_arca, df_faltantes_xubio = _faltantes_por_cuit(df_arca_temp, df_xubio, col_doc_arca, usa_cuit)
    df_faltantes_arca, df_faltantes_xubio = df_faltantes_arca.copy(), df_faltantes_xubio.copy()

    # Ventana de errores de la web: qué está mal y cómo solucionarlo. Se arma
    # antes de convertir los USD para mostrar los importes como en la planilla.
    # También se usa para pintar en el Excel cada fila con error.
    errores_diag = diagnosticar(
        operacion, df_arca_temp, df_xubio, df_faltantes_arca, df_faltantes_xubio,
        letras_distintas, col_doc_arca, arca_map['prov'], arca_map['fecha'],
        next((c for c in df_arca_temp.columns if 'imp. total' in str(c).lower()), arca_map['tot']),
        fecha_desde=fecha_desde,
    )
    if libro_propio:
        errores_diag = sin_xubio(errores_diag)
    if avisar_errores is not None:
        avisar_errores(errores_diag)
    # Lo de la 2ª pasada (mismo comprobante con otra letra, tipo o CUIT) sigue en
    # «Faltantes» como lo dio el cruce: el AUX sale con sus errores. Solo deja de
    # estar si se corrige a mano o con «Aplicar cambios» (que vuelve a cruzar).
    if avisar_datos is not None:
        avisar_datos({"arca": df_arca_temp.copy(), "xubio": df_xubio.copy(), "ruta_arca": ruta_arca})
    if avisar_resumen is not None:
        # Cuántos comprobantes de ARCA tienen su par en Xubio (los demás son los
        # de la sección «Partidas de ARCA no encontradas…»).
        a_corregir = sum(1 for e in errores_diag if e["gravedad"] in ("grave", "corregir"))
        total_arca = len(df_arca_temp)
        avisar_resumen({
            "operacion": operacion,
            "arca": total_arca,
            "xubio": len(df_xubio),
            "fuera_de_arca": _fuera_de_arca(df_faltantes_xubio),
            "coinciden": max(total_arca - len(df_faltantes_arca), 0),
            "a_corregir": a_corregir,
        })

    # La hoja «Faltantes» es la que se convierte al CSV de Xubio: va como la da
    # ARCA (moneda original + tipo de cambio). En pesos solo se usa para el Libro
    # IVA del control y para la hoja «USD en pesos».
    # Los de total 0 no se cargan en Xubio (en los hallazgos ya quedan como «Ok»).
    col_total_falt = next((c for c in df_faltantes_arca.columns if str(c).strip().lower() in ('imp. total', 'importe total')), None)
    if col_total_falt is not None and not df_faltantes_arca.empty:
        df_faltantes_arca = df_faltantes_arca[~df_faltantes_arca[col_total_falt].map(_total_cero)].copy()
    df_faltantes_para_xubio = df_faltantes_arca.copy()
    df_faltantes_usd_pesos = df_faltantes_arca.iloc[:0]
    col_tc_faltantes = [c for c in df_faltantes_arca.columns if 'tipo cambio' in str(c).lower()]
    if col_tc_faltantes:
        tc_col = col_tc_faltantes[0]
        tc_values = pd.to_numeric(df_faltantes_arca[tc_col], errors='coerce').fillna(1)
        mask_usd = tc_values > 1
        if mask_usd.any():
            money_cols_names = [
                c for c in df_faltantes_arca.columns
                if any(kw in str(c).lower() for kw in ['imp.', 'iva', 'total', 'gravado', 'exenta', 'exento', 'tributo', 'monto', 'neto'])
                and not any(no in str(c).lower() for no in ['cambio', 'condici', 'moneda', 'tipo doc', 'nro. doc'])
            ]
            for c in money_cols_names:
                # Columna entera a número antes de asignar: con pandas 3 una
                # columna de texto no acepta floats por .loc.
                numeros = pd.to_numeric(df_faltantes_arca[c], errors='coerce')
                df_faltantes_arca[c] = numeros.where(~mask_usd, numeros.fillna(0) * tc_values)
            df_faltantes_usd_pesos = df_faltantes_arca[mask_usd]
    df_faltantes_usd_pesos = df_faltantes_usd_pesos.drop(columns=['Clave_Py', 'Clave_Unica', 'Clave_Conciliacion'], errors='ignore').copy()

    # --- LISTA INTELIGENTE DE TASAS ---
    tasas = [
        {'a_keys': ['21%'], 'x_n': 'Neto gravado 21%', 'x_i': 'IVA 21%'},
        {'a_keys': ['10,5%', '10.5%'], 'x_n': 'Neto gravado 10.5%', 'x_i': 'IVA 10.5%'},
        {'a_keys': ['27%'], 'x_n': 'Neto gravado 27%', 'x_i': 'IVA 27%'},
        {'a_keys': ['2,5%', '2.5%'], 'x_n': 'Neto gravado 2.5%', 'x_i': 'IVA 2.5%'},
        {'a_keys': [' 5%', '05%'], 'x_n': 'Neto gravado 5%', 'x_i': 'IVA 5%'}
    ]

    # «Neto No Gravado» y «Op. Exentas» van juntas a «No gravado exento» de Xubio.
    cols_exento_arca = [c for c in df_arca.columns if 'exent' in str(c).lower() or 'no gravado' in str(c).lower()]

    # 4. XUBIO -> ARCA (Inyectar)
    def inyectar_hacia_arca(row):
        nueva_fila = {c: np.nan for c in df_arca.columns}
        tipo_xubio = str(row.get('Tipo_Formateado', row.get('Tipo', ''))).lower()
        
        es_nota_credito = bool(re.search(r'\bnc\b', tipo_xubio) or (('crédito' in tipo_xubio or 'credito' in tipo_xubio) and 'factura' not in tipo_xubio))
        es_nota_debito = bool(re.search(r'\bnd\b', tipo_xubio) or 'débito' in tipo_xubio or 'debito' in tipo_xubio)
        signo_nc = _signo_para_nc(es_nota_credito, parse_num(row.get('Total')))
        
        nueva_fila['Clave_Conciliacion'] = row.get('Comprobante', '')
        if arca_map['fecha']: nueva_fila[arca_map['fecha']] = row.get('Fecha', '')
        
        if arca_map['tipo']: 
            if es_nota_credito: nueva_fila[arca_map['tipo']] = 'Nota de Crédito'
            elif es_nota_debito: nueva_fila[arca_map['tipo']] = 'Nota de Débito'
            elif re.search(r'\bfc\b', tipo_xubio) or 'factura' in tipo_xubio: nueva_fila[arca_map['tipo']] = 'Factura'
            else: nueva_fila[arca_map['tipo']] = row.get('Tipo', '')
        
        comp_str = str(row.get('Comprobante', ''))
        if '-' in comp_str:
            parts = comp_str.split('-')
            if len(parts) == 3:
                if arca_map['pto']: nueva_fila[arca_map['pto']] = parts[1]
                if arca_map['num']: nueva_fila[arca_map['num']] = parts[2]
        
        if arca_map['prov']: 
            pk = 'Proveedor' if 'Proveedor' in row else ('Cliente' if 'Cliente' in row else 'Denominación Emisor')
            nueva_fila[arca_map['prov']] = row.get(pk, '')
            
        if arca_map['cuit']: 
            dk = 'CUIT' if 'CUIT' in row else ('Documento' if 'Documento' in row else 'Nro. Doc. Emisor')
            nueva_fila[arca_map['cuit']] = row.get(dk, '')
            
        if arca_map['tot']: nueva_fila[arca_map['tot']] = parse_num(row.get('Total')) * signo_nc
        
        if arca_map['neto']:
            netos = [parse_num(row.get(c)) for c in row.keys() if 'neto' in str(c).lower()]
            nueva_fila[arca_map['neto']] = sum(netos) * signo_nc
                
        if arca_map['exe']:
            ek = next((k for k in row.keys() if 'exent' in str(k).lower() or 'no gravado' in str(k).lower()), 'Exento')
            nueva_fila[arca_map['exe']] = parse_num(row.get(ek)) * signo_nc
                
        if arca_map['iva']:
            ivas = [parse_num(row.get(c)) for c in row.keys() if 'iva' in str(c).lower() and '%' in str(c)]
            nueva_fila[arca_map['iva']] = sum(ivas) * signo_nc
            
        if arca_map['trib']:
            nt = ['perc. iva', 'ret. iva', 'perc. iibb', 'impuestos internos', 'otras perc', 'retención iva', 'percepción iva', 'percepción iibb']
            tribs = [parse_num(row.get(c)) for c in row.keys() if str(c).lower().strip() in nt]
            nueva_fila[arca_map['trib']] = sum(tribs) * signo_nc
            
        for t in tasas:
            n_val = parse_num(row.get(t['x_n']))
            i_val = parse_num(row.get(t['x_i']))
            
            c_na = next((c for c in df_arca.columns if 'neto' in str(c).lower() and 'total' not in str(c).lower() and any(k in str(c).lower() for k in t['a_keys'])), None)
            c_ia = next((c for c in df_arca.columns if 'iva' in str(c).lower() and 'neto' not in str(c).lower() and 'total' not in str(c).lower() and any(k in str(c).lower() for k in t['a_keys'])), None)
            
            if c_na: nueva_fila[c_na] = n_val * signo_nc
            if c_ia: nueva_fila[c_ia] = i_val * signo_nc

        if libro_propio:
            # Como el programa original: el neto de 10,5 / 27 / 2,5 / 5 sale del IVA
            # (IVA / alícuota) y el de 21% es lo que queda del neto total.
            suma_otros = 0.0
            col_neto_21 = None
            for col_iva, alicuota in ALICUOTAS_LIBRO_PROPIO.items():
                claves = [k for t in tasas if t['x_i'] == col_iva for k in t['a_keys']] or ([' 5%', '05%'] if '5.25' in col_iva else [])
                c_na = next((c for c in df_arca.columns if 'neto' in str(c).lower() and 'total' not in str(c).lower() and any(k in str(c).lower() for k in claves)), None)
                c_ia = next((c for c in df_arca.columns if 'iva' in str(c).lower() and 'neto' not in str(c).lower() and 'total' not in str(c).lower() and any(k in str(c).lower() for k in claves)), None)
                i_val = parse_num(row.get(col_iva))
                if c_ia: nueva_fila[c_ia] = i_val * signo_nc
                if col_iva == 'IVA 21%':
                    col_neto_21 = c_na
                elif c_na and i_val:
                    nueva_fila[c_na] = (i_val / alicuota) * signo_nc
                    suma_otros += i_val / alicuota
            resto = parse_num(row.get('ImpNeto')) - suma_otros
            if col_neto_21 and (abs(resto) > 0.000001 or parse_num(row.get('IVA 21%'))):
                nueva_fila[col_neto_21] = resto * signo_nc
            if arca_map['exe']:
                nueva_fila[arca_map['exe']] = parse_num(row.get('No Gravado Exento')) * signo_nc

        return nueva_fila

    importados_a_list = [inyectar_hacia_arca(row) for _, row in df_faltantes_xubio.iterrows()]
    df_importados_a = pd.DataFrame(importados_a_list) if importados_a_list else pd.DataFrame(columns=df_arca.columns)
    df_importados_a = df_importados_a.dropna(how='all')

    # 5. ARCA -> XUBIO (Inyectar)
    def inyectar_hacia_xubio(row):
        nueva_fila = {c: np.nan for c in df_xubio.columns}
        tipo_arca = str(row.get(arca_map['tipo'], '')).lower()
        
        # Filtro inteligente: Es Nota de Crédito SOLO si dice crédito y NO dice factura
        es_nota_credito_arca = ('crédito' in tipo_arca or 'credito' in tipo_arca) and 'factura' not in tipo_arca
        signo = -1 if es_nota_credito_arca else 1
        
        for c in df_xubio.columns:
            cl = str(c).lower()
            if 'comprobante' in cl: nueva_fila[c] = row.get('Clave_Py', '')
            if 'fecha' in cl:
                v_fec = row.get(arca_map['fecha'], '') if arca_map['fecha'] else row.get('Fecha', '')
                nueva_fila[c] = v_fec if pd.notna(v_fec) else ''
            if 'tipo' in cl and 'cambio' not in cl:
                if es_nota_credito_arca: nueva_fila[c] = 'Nota Crédito'
                elif 'débito' in tipo_arca or 'debito' in tipo_arca: nueva_fila[c] = 'Nota Débito'
                elif 'factura' in tipo_arca: nueva_fila[c] = 'Factura'
                else: 
                    v_tipo = row.get(arca_map['tipo'], '') if arca_map['tipo'] else ''
                    nueva_fila[c] = v_tipo if pd.notna(v_tipo) else ''
            if 'proveedor' in cl or 'cliente' in cl or 'denominaci' in cl or 'razón' in cl or 'razon' in cl:
                v_prov = row.get(arca_map['prov'], '') if arca_map['prov'] else row.get('Denominación Emisor', '')
                nueva_fila[c] = v_prov if pd.notna(v_prov) else ''
            if 'cuit' in cl or 'documento' in cl:
                v_cuit = row.get(arca_map['cuit']) if arca_map['cuit'] else row.get('Nro. Doc. Emisor', '')
                nueva_fila[c] = v_cuit if pd.notna(v_cuit) else ''
        
        c_tot_x = next((c for c in df_xubio.columns if 'total' in str(c).lower() and 'iva' not in str(c).lower()), None)
        if c_tot_x:
            c_tot_a = next((c for c in df_arca.columns if 'imp. total' in str(c).lower()), 'Imp. Total')
            nueva_fila[c_tot_x] = parse_num(row.get(c_tot_a)) * signo
            
        c_neto_x_total = next((c for c in df_xubio.columns if 'neto' in str(c).lower() and '%' not in str(c).lower() and '21' not in str(c) and '10' not in str(c) and '27' not in str(c)), None)
        if c_neto_x_total: nueva_fila[c_neto_x_total] = parse_num(row.get(arca_map['neto'])) * signo

        c_exe = next((c for c in df_xubio.columns if 'exent' in str(c).lower() or 'no gravado' in str(c).lower()), None)
        if c_exe: nueva_fila[c_exe] = sum(parse_num(row.get(c)) for c in cols_exento_arca) * signo
            
        c_trib = next((c for c in df_xubio.columns if 'percepción iva' in str(c).lower() or 'percepcion iva' in str(c).lower()), None)
        if c_trib: nueva_fila[c_trib] = parse_num(row.get(arca_map['trib'])) * signo
                
        for t in tasas:
            c_na = next((c for c in df_arca.columns if 'neto' in str(c).lower() and 'total' not in str(c).lower() and any(k in str(c).lower() for k in t['a_keys'])), None)
            c_ia = next((c for c in df_arca.columns if 'iva' in str(c).lower() and 'neto' not in str(c).lower() and 'total' not in str(c).lower() and any(k in str(c).lower() for k in t['a_keys'])), None)
            
            n_val = parse_num(row.get(c_na)) if c_na else 0.0
            i_val = parse_num(row.get(c_ia)) if c_ia else 0.0
            
            if t['x_n'] in df_xubio.columns: nueva_fila[t['x_n']] = n_val * signo
            if t['x_i'] in df_xubio.columns: nueva_fila[t['x_i']] = i_val * signo

        if libro_propio:
            if es_nota_credito_arca: tipo_sf = 'NC'
            elif 'débito' in tipo_arca or 'debito' in tipo_arca: tipo_sf = 'ND'
            else: tipo_sf = 'FC'
            nueva_fila['Tipo SF'] = tipo_sf
            nueva_fila['Tipo'] = tipo_sf
            nueva_fila['Otras Perc'] = parse_num(row.get(arca_map['trib'])) * signo if arca_map['trib'] else 0.0
            c_ia5 = next((c for c in df_arca.columns if 'iva' in str(c).lower() and 'neto' not in str(c).lower() and any(k in str(c).lower() for k in (' 5%', '05%'))), None)
            if c_ia5: nueva_fila['IVA 5.25%'] = parse_num(row.get(c_ia5)) * signo

        return nueva_fila

    importados_x_list = [inyectar_hacia_xubio(row) for _, row in df_faltantes_arca.iterrows()]
    df_importados_x = pd.DataFrame(importados_x_list) if importados_x_list else pd.DataFrame(columns=df_xubio.columns)
    df_importados_x = df_importados_x.dropna(how='all')

    # Cuántos comprobantes trajo cada uno, antes de agregar los que faltan del otro lado.
    cantidad_arca, cantidad_libro = len(df_arca_temp), len(df_xubio)
    cantidad_fuera = _fuera_de_arca(df_faltantes_xubio)

    df_faltantes_arca = df_faltantes_arca.drop(columns=['Clave_Py', 'Clave_Unica', 'Clave_Conciliacion'], errors='ignore')

    original_max_row_arca = len(df_arca) + 1

    if not df_importados_a.empty:
        df_vacia = pd.DataFrame([[np.nan]*len(df_arca.columns)], columns=df_arca.columns)
        df_vacia['Clave_Conciliacion'] = "---"
        df_titulo = pd.DataFrame([[np.nan]*len(df_arca.columns)], columns=df_arca.columns)
        df_titulo['Clave_Conciliacion'] = "---TITULO---"
        df_encabezados = pd.DataFrame([[np.nan]*len(df_arca.columns)], columns=df_arca.columns)
        df_encabezados['Clave_Conciliacion'] = "---ENCABEZADOS---"
        df_arca = pd.concat([df_arca, df_vacia, df_titulo, df_encabezados, df_importados_a], ignore_index=True)
    df_arca['Clave_Conciliacion'] = df_arca['Clave_Conciliacion'].fillna("")

    if not df_importados_x.empty:
        col_0_x = df_xubio.columns[0]
        df_vacia_x = pd.DataFrame([[np.nan]*len(df_xubio.columns)], columns=df_xubio.columns)
        df_vacia_x[col_0_x] = "---"
        df_titulo_x = pd.DataFrame([[np.nan]*len(df_xubio.columns)], columns=df_xubio.columns)
        df_titulo_x[col_0_x] = "---TITULO2---"
        df_encabezados_x = pd.DataFrame([[np.nan]*len(df_xubio.columns)], columns=df_xubio.columns)
        df_encabezados_x[col_0_x] = "---ENCABEZADOS2---"
        df_xubio = pd.concat([df_xubio, df_vacia_x, df_titulo_x, df_encabezados_x, df_importados_x], ignore_index=True)
        df_xubio[col_0_x] = df_xubio[col_0_x].fillna("")

    # 6. ESCRITURA EN EXCEL
    wb = Workbook()
    bold_font = Font(bold=True)
    right_align = Alignment(horizontal='right')
    orange_fill = PatternFill(start_color="FCE4D6", end_color="FCE4D6", fill_type="solid")
    yellow_fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
    light_red_fill = PatternFill(start_color="FFCCCC", end_color="FFCCCC", fill_type="solid")
    injected_fill = PatternFill(start_color="FCE4D6", end_color="FCE4D6", fill_type="solid")

    def get_col_letter_by_name(ws, name):
        for col in range(1, ws.max_column + 1):
            val = str(ws.cell(1, col).value).lower().strip()
            if name.lower() in val and len(val) <= len(name) + 2: return get_column_letter(col)
        return None
    
    def get_money_cols(ws):
        cols = []
        for c in range(1, ws.max_column + 1):
            val = ws.cell(1, c).value
            if val:
                header = str(val).lower()
                if any(kw in header for kw in ['imp.', 'iva', 'total', 'gravado', 'exenta', 'exento', 'tributo', 'ajustado', 'diferencia', 'monto', 'neto']):
                    cols.append(c)
        return cols

    # --- HOJA ARCA ---
    ws_arca = wb.active
    ws_arca.title = "Mis Comprobantes"
    for r in dataframe_to_rows(df_arca, index=False, header=True): ws_arca.append(r)

    col_tipo_arca = get_col_letter_by_name(ws_arca, 'tipo')
    col_pto_arca = get_col_letter_by_name(ws_arca, 'punto de venta')
    col_num_arca = get_col_letter_by_name(ws_arca, 'número desde')
    col_iva_arca = get_col_letter_by_name(ws_arca, 'total iva') or get_col_letter_by_name(ws_arca, 'iva')
    col_tot_arca = get_col_letter_by_name(ws_arca, 'imp. total')
    col_tc_arca = get_col_letter_by_name(ws_arca, 'tipo cambio')

    idx_iva_ajust = ws_arca.max_column + 1
    idx_tot_ajust = ws_arca.max_column + 2
    ws_arca.cell(1, idx_iva_ajust, "IVA Ajustado").fill = yellow_fill
    ws_arca.cell(1, idx_tot_ajust, "Total Ajustado").fill = yellow_fill
    letra_iva_ajust_arca = get_column_letter(idx_iva_ajust)
    letra_tot_ajust_arca = get_column_letter(idx_tot_ajust)

    max_row_arca = ws_arca.max_row
    n_col_arca = ws_arca.max_column  # max_column recorre toda la hoja: se calcula una vez
    fila_vacia_arca = None
    fila_titulo_arca = None

    for row in range(2, max_row_arca + 1):
        val_a = str(ws_arca[f"A{row}"].value or "").strip()
        
        if val_a == "---":
            for c in range(1, n_col_arca + 1): ws_arca.cell(row, c).value = ""
            fila_vacia_arca = row
            continue 
        
        if val_a == "---TITULO---":
            for c in range(1, n_col_arca + 1): ws_arca.cell(row, c).value = ""
            ws_arca[f"A{row}"].value = f"Partidas del Libro IVA {operacion} no encontradas en ARCA"
            ws_arca[f"A{row}"].font = bold_font
            fila_titulo_arca = row
            continue
            
        if val_a == "---ENCABEZADOS---":
            for c in range(1, n_col_arca + 1):
                let_c = get_column_letter(c)
                ws_arca.cell(row, c).value = f"={let_c}1"
                ws_arca.cell(row, c).font = bold_font
                if c != idx_iva_ajust and c != idx_tot_ajust: ws_arca.cell(row=row, column=c).fill = injected_fill
            ws_arca[f"{letra_iva_ajust_arca}{row}"].fill = yellow_fill
            ws_arca[f"{letra_tot_ajust_arca}{row}"].fill = yellow_fill
            continue

        if fila_titulo_arca and row > fila_titulo_arca:
            for c in range(1, n_col_arca + 1):
                if c != idx_iva_ajust and c != idx_tot_ajust: ws_arca.cell(row=row, column=c).fill = injected_fill
            if col_tot_arca:
                col_start_sum = "Z" if operacion == "Compras" else "X"
                col_end_sum = "AD" if operacion == "Compras" else "AB"
                ws_arca[f"{col_tot_arca}{row}"].value = f"=SUM({col_start_sum}{row}:{col_end_sum}{row})"

        if val_a != "" and val_a in all_dups:
            for c in range(1, n_col_arca + 1):
                if c != idx_iva_ajust and c != idx_tot_ajust: ws_arca.cell(row=row, column=c).fill = light_red_fill

        ws_arca[f"{letra_iva_ajust_arca}{row}"].fill = yellow_fill
        ws_arca[f"{letra_tot_ajust_arca}{row}"].fill = yellow_fill

        if val_a == "":
            if col_tipo_arca and col_pto_arca and col_num_arca:
                ws_arca[f"A{row}"].value = f'=RIGHT({col_tipo_arca}{row}, 1)&"-"&TEXT({col_pto_arca}{row}, "00000")&"-"&TEXT({col_num_arca}{row}, "00000000")'
        
        tc_mult = f" * IF(AND(ISNUMBER({col_tc_arca}{row}), {col_tc_arca}{row}>1), {col_tc_arca}{row}, 1)" if col_tc_arca else ""
        signo = f'IF(AND(OR(ISNUMBER(SEARCH("Crédito", {col_tipo_arca}{row})), ISNUMBER(SEARCH("Credito", {col_tipo_arca}{row}))), ISERR(SEARCH("Factura", {col_tipo_arca}{row}))), -1, 1)'
        
        if col_iva_arca: ws_arca[f"{letra_iva_ajust_arca}{row}"].value = f'=IF(ISNUMBER({col_iva_arca}{row}), ABS({col_iva_arca}{row}) * {signo}{tc_mult}, 0)'
        if col_tot_arca: ws_arca[f"{letra_tot_ajust_arca}{row}"].value = f'=IF(ISNUMBER({col_tot_arca}{row}), ABS({col_tot_arca}{row}) * {signo}{tc_mult}, 0)'
        # Las partidas traídas del Libro IVA ya están en pesos y con su signo.
        if fila_titulo_arca and row > fila_titulo_arca:
            if col_iva_arca: ws_arca[f"{letra_iva_ajust_arca}{row}"].value = f'=IF(ISNUMBER({col_iva_arca}{row}), {col_iva_arca}{row}, 0)'
            if col_tot_arca: ws_arca[f"{letra_tot_ajust_arca}{row}"].value = f'=IF(ISNUMBER({col_tot_arca}{row}), {col_tot_arca}{row}, 0)'

    # --- HOJA XUBIO ---
    ws_xubio = wb.create_sheet("Libro Iva")
    for r in dataframe_to_rows(df_xubio, index=False, header=True): ws_xubio.append(r)

    col_tipo_x = get_col_letter_by_name(ws_xubio, 'tipo')
    col_comp_x = get_col_letter_by_name(ws_xubio, 'comprobante')
    letra_tot_x = get_col_letter_by_name(ws_xubio, 'total')
    
    iva_cols_x = [get_column_letter(c) for c in range(1, ws_xubio.max_column + 1) if 'iva' in str(ws_xubio.cell(1, c).value).lower() and '%' in str(ws_xubio.cell(1, c).value)]

    idx_s_iva = ws_xubio.max_column + 1
    idx_s_tot = ws_xubio.max_column + 2
    idx_v_iva = ws_xubio.max_column + 3
    idx_v_tot = ws_xubio.max_column + 4
    idx_d_iva = ws_xubio.max_column + 5
    idx_d_tot = ws_xubio.max_column + 6
    idx_est = ws_xubio.max_column + 7

    titulos = ["TOTAL IVA S/LIBRO", "TOTAL MONTO S/LIBRO", "TOTAL IVA S/ARCA", "TOTAL MONTO S/ARCA", "DIFERENCIA IVA", "DIFERENCIA MONTO", "ESTADO CONCILIACIÓN"]
    for i, tit in enumerate(titulos): ws_xubio.cell(1, idx_s_iva + i, tit).fill = yellow_fill 

    letra_s_iva = get_column_letter(idx_s_iva)
    letra_s_tot = get_column_letter(idx_s_tot)
    letra_v_iva = get_column_letter(idx_v_iva)
    letra_v_tot = get_column_letter(idx_v_tot)
    letra_d_iva = get_column_letter(idx_d_iva)
    letra_d_tot = get_column_letter(idx_d_tot)
    letra_est = get_column_letter(idx_est)

    max_row_xubio = ws_xubio.max_row
    n_col_xubio = ws_xubio.max_column
    fila_vacia_xubio = None
    fila_titulo_xubio = None

    for row in range(2, max_row_xubio + 1):
        val_a = str(ws_xubio[f"A{row}"].value or "").strip() 
        val_c = str(ws_xubio[f"{col_comp_x}{row}"].value or "").strip() if col_comp_x else ""
        tipo_val = str(ws_xubio[f"{col_tipo_x}{row}"].value or "").lower() if col_tipo_x else ""
        
        is_dup = (val_c != "") and (val_c in all_dups) and ("extracto" not in tipo_val)
        
        if val_a == "---":
            for c in range(1, n_col_xubio + 1): ws_xubio.cell(row, c).value = ""
            fila_vacia_xubio = row
            continue
        
        if val_a == "---TITULO2---":
            for c in range(1, n_col_xubio + 1): ws_xubio.cell(row, c).value = ""
            ws_xubio[f"A{row}"].value = f"Partidas de ARCA no encontradas en el Libro IVA {operacion}"
            ws_xubio[f"A{row}"].font = bold_font
            fila_titulo_xubio = row
            continue
            
        if val_a == "---ENCABEZADOS2---":
            for c in range(1, n_col_xubio + 1):
                let_c = get_column_letter(c)
                ws_xubio.cell(row, c).value = f"={let_c}1"
                ws_xubio.cell(row, c).font = bold_font
                if c < idx_s_iva: ws_xubio.cell(row=row, column=c).fill = injected_fill
                else: ws_xubio.cell(row=row, column=c).fill = yellow_fill
            continue

        if fila_titulo_xubio and row > fila_titulo_xubio:
            for c in range(1, idx_s_iva): ws_xubio.cell(row=row, column=c).fill = injected_fill
            for c in range(idx_s_iva, idx_est + 1): ws_xubio.cell(row=row, column=c).fill = yellow_fill
                
            # Conservamos los totales del lado del libro para poder ver la plata faltante
            suma_iva = f"=SUM({','.join([f'{c}{row}' for c in iva_cols_x])})" if iva_cols_x else "=0"
            ws_xubio[f"{letra_s_iva}{row}"].value = suma_iva
            ws_xubio[f"{letra_s_tot}{row}"].value = f"={letra_tot_x}{row}" if letra_tot_x else "0"
            
            # Limpiamos las columnas de la foto (ARCA y Diferencias) para que no repitan info ni den cero
            ws_xubio[f"{letra_v_iva}{row}"].value = ""
            ws_xubio[f"{letra_v_tot}{row}"].value = ""
            ws_xubio[f"{letra_d_iva}{row}"].value = ""
            ws_xubio[f"{letra_d_tot}{row}"].value = ""
            faltante = "Faltante en el Libro IVA" if libro_propio else "Faltante en XUBIO"
            # Con total 0 no falta nada: «Ok» (igual que en los hallazgos).
            ws_xubio[f"{letra_est}{row}"].value = (
                f'=IF(AND(ISNUMBER({letra_s_tot}{row}), ABS({letra_s_tot}{row})<=0.02), "Ok", "{faltante}")'
            )
            continue

        if is_dup:
            for c in range(1, idx_s_iva): ws_xubio.cell(row=row, column=c).fill = light_red_fill
        elif col_tipo_x and "extracto" in tipo_val:
            for c in range(1, idx_s_iva): ws_xubio.cell(row, c).fill = orange_fill
        
        for c in range(idx_s_iva, idx_est + 1): ws_xubio.cell(row, c).fill = yellow_fill

        suma_iva = f"=SUM({','.join([f'{c}{row}' for c in iva_cols_x])})" if iva_cols_x else "=0"
        ws_xubio[f"{letra_s_iva}{row}"].value = suma_iva
        ws_xubio[f"{letra_s_tot}{row}"].value = f"={letra_tot_x}{row}" if letra_tot_x else "0"
        
        if is_dup:
            ws_xubio[f"{letra_v_iva}{row}"].value = 0
            ws_xubio[f"{letra_v_tot}{row}"].value = 0
            ws_xubio[f"{letra_d_iva}{row}"].value = f'={letra_s_iva}{row} - {letra_v_iva}{row}'
            ws_xubio[f"{letra_d_tot}{row}"].value = f'={letra_s_tot}{row} - {letra_v_tot}{row}'
            ws_xubio[f"{letra_est}{row}"].value = "Duplicado"
        else:
            if col_comp_x:
                ws_xubio[f"{letra_v_iva}{row}"].value = f'=IFERROR(VLOOKUP({col_comp_x}{row}, \'Mis Comprobantes\'!$A$2:${letra_tot_ajust_arca}${original_max_row_arca}, {idx_iva_ajust}, 0), 0)'
                ws_xubio[f"{letra_v_tot}{row}"].value = f'=IFERROR(VLOOKUP({col_comp_x}{row}, \'Mis Comprobantes\'!$A$2:${letra_tot_ajust_arca}${original_max_row_arca}, {idx_tot_ajust}, 0), 0)'
            
            ws_xubio[f"{letra_d_iva}{row}"].value = f'={letra_s_iva}{row} - {letra_v_iva}{row}'
            ws_xubio[f"{letra_d_tot}{row}"].value = f'={letra_s_tot}{row} - {letra_v_tot}{row}'
            ws_xubio[f"{letra_est}{row}"].value = formula_estado(row, letra_v_iva, letra_v_tot, letra_d_iva, letra_d_tot)

    regla_revisar = FormulaRule(
        formula=[f'OR(${letra_est}2="Faltante en ARCA",${letra_est}2="Importe distinto",${letra_est}2="IVA distinto")'],
        font=Font(bold=True),
    )
    if max_row_xubio >= 2:  # sin filas (libro vacío) no hay rango que marcar
        ws_xubio.conditional_formatting.add(f"A2:{letra_est}{max_row_xubio}", regla_revisar)

    # --- TOTALES FINALES ---
    t_a1, t_a2, t_a3 = max_row_arca + 2, max_row_arca + 3, max_row_arca + 4
    t_x1, t_x2, t_x3 = max_row_xubio + 2, max_row_xubio + 3, max_row_xubio + 4

    col_label_arca = get_column_letter(max(1, idx_iva_ajust - 1))
    col_label_xubio = get_column_letter(max(1, idx_s_iva - 1))
    ws_xubio.column_dimensions[col_label_xubio].hidden = False

    ws_arca[f"{col_label_arca}{t_a1}"] = "TOTALES ARCA"
    ws_arca[f"{col_label_arca}{t_a2}"] = f"TOTALES LIBRO IVA {operacion.upper()}"
    ws_arca[f"{col_label_arca}{t_a3}"] = "DIFERENCIA"
    
    ws_xubio[f"{col_label_xubio}{t_x1}"] = f"TOTALES LIBRO IVA {operacion.upper()}"
    ws_xubio[f"{col_label_xubio}{t_x2}"] = "TOTALES ARCA"
    ws_xubio[f"{col_label_xubio}{t_x3}"] = "DIFERENCIA"

    for row in [t_a1, t_a2, t_a3]: 
        ws_arca[f"{col_label_arca}{row}"].font = bold_font
        ws_arca[f"{col_label_arca}{row}"].alignment = right_align
    for row in [t_x1, t_x2, t_x3]: 
        ws_xubio[f"{col_label_xubio}{row}"].font = bold_font
        ws_xubio[f"{col_label_xubio}{row}"].alignment = right_align

    ws_arca[f"{letra_iva_ajust_arca}{t_a1}"].value = f"=SUM({letra_iva_ajust_arca}2:{letra_iva_ajust_arca}{max_row_arca})"
    ws_arca[f"{letra_tot_ajust_arca}{t_a1}"].value = f"=SUM({letra_tot_ajust_arca}2:{letra_tot_ajust_arca}{max_row_arca})"

    if letra_tot_x: ws_xubio[f"{letra_tot_x}{t_x1}"].value = f"=SUM({letra_tot_x}2:{letra_tot_x}{max_row_xubio})"
    for c_idx in range(idx_s_iva, idx_est):
        let = get_column_letter(c_idx)
        ws_xubio[f"{let}{t_x1}"].value = f"=SUM({let}2:{let}{max_row_xubio})"

    if letra_tot_ajust_arca and letra_tot_x:
        ws_arca[f"{letra_tot_ajust_arca}{t_a2}"].value = f"='Libro Iva'!{letra_tot_x}{t_x1}"
        ws_arca[f"{letra_tot_ajust_arca}{t_a3}"].value = f"={letra_tot_ajust_arca}{t_a1} - {letra_tot_ajust_arca}{t_a2}"
        ws_xubio[f"{letra_s_tot}{t_x2}"].value = f"='Mis Comprobantes'!{letra_tot_ajust_arca}{t_a1}"
        ws_xubio[f"{letra_s_tot}{t_x3}"].value = f"={letra_s_tot}{t_x1} - {letra_s_tot}{t_x2}"
    
    if letra_iva_ajust_arca and letra_s_iva:
        ws_arca[f"{letra_iva_ajust_arca}{t_a2}"].value = f"='Libro Iva'!{letra_s_iva}{t_x1}"
        ws_arca[f"{letra_iva_ajust_arca}{t_a3}"].value = f"={letra_iva_ajust_arca}{t_a1} - {letra_iva_ajust_arca}{t_a2}"
        ws_xubio[f"{letra_s_iva}{t_x2}"].value = f"='Mis Comprobantes'!{letra_iva_ajust_arca}{t_a1}"
        ws_xubio[f"{letra_s_iva}{t_x3}"].value = f"={letra_s_iva}{t_x1} - {letra_s_iva}{t_x2}"

    # --- HOJA FALTANTES (OPCIONAL EN ARCA) ---
    ws_faltantes = wb.create_sheet(f"Faltantes en Libro IVA {operacion}")
    df_faltantes_para_xubio = df_faltantes_para_xubio.drop(columns=['Clave_Py', 'Clave_Unica', 'Clave_Conciliacion'], errors='ignore')
    for r in dataframe_to_rows(df_faltantes_para_xubio, index=False, header=True): ws_faltantes.append(r)

    # Cuánto son en pesos las de otra moneda: hoja aparte (no se sube a Xubio;
    # el nombre no dice «faltante» a propósito). Va siempre, en Ventas y en
    # Compras: si no hay ninguna lo dice, así no parece que falta la hoja.
    ws_usd = wb.create_sheet("USD en pesos")
    for r in dataframe_to_rows(df_faltantes_usd_pesos, index=False, header=True): ws_usd.append(r)

    # --- ESTILOS DE MONEDA Y TAMAÑO DE COLUMNAS ---
    money_cols_arca = get_money_cols(ws_arca)
    money_cols_xubio = get_money_cols(ws_xubio)

    def aplicar_moneda(ws, max_data_row, max_total_row, cols_monto, rows_to_skip=None, fila_tit_xubio=None, idx_v_iva=None):
        if rows_to_skip is None: rows_to_skip = []
        for r in range(2, ws.max_row + 1):
            if r in rows_to_skip or r == max_data_row + 1: continue 
            val1 = str(ws.cell(r, 1).value or "").strip()
            if val1 in ["Facturas Originales en USD", f"Partidas de ARCA no encontradas en el Libro IVA {operacion}", f"Partidas del Libro IVA {operacion} no encontradas en ARCA"]: continue
            if isinstance(val1, str) and val1.startswith('=A1'): continue

            for c in cols_monto:
                celda = ws.cell(r, c)
                
                # Para filas inyectadas en Xubio, dejamos verdaderamente en blanco las de ARCA y Diferencias
                if ws.title == "Libro Iva" and fila_tit_xubio and r > fila_tit_xubio and idx_v_iva and c >= idx_v_iva and c < idx_v_iva + 4:
                    celda.value = ""
                    continue
                    
                if not isinstance(celda.value, str) or not celda.value.startswith('='):
                    if celda.value is None or celda.value == "" or (isinstance(celda.value, float) and np.isnan(celda.value)):
                        if r > max_data_row and r <= max_total_row: continue
                        celda.value = 0
                celda.number_format = '#,##0.00;[Red]-#,##0.00;"-"'

    filas_a_saltar = [r for r in [fila_vacia_arca, fila_titulo_arca] if r is not None]
    filas_a_saltar_xubio = [r for r in [fila_vacia_xubio, fila_titulo_xubio] if r is not None]
    
    aplicar_moneda(ws_arca, max_row_arca, t_a3, money_cols_arca, filas_a_saltar)
    aplicar_moneda(ws_xubio, max_row_xubio, t_x3, money_cols_xubio, filas_a_saltar_xubio, fila_titulo_xubio, idx_v_iva)
    cols_faltantes = get_money_cols(ws_faltantes)
    aplicar_moneda(ws_faltantes, ws_faltantes.max_row, ws_faltantes.max_row, cols_faltantes)

    # Notas de crédito: letra roja y en negativo en todas las hojas (el azul es
    # solo para las diferencias de IVA). ARCA las trae en positivo: ahí solo cambia
    # el formato, el valor guardado no se toca (las columnas «Ajustado» ya le
    # ponen el signo). El Libro IVA ya las trae en negativo: solo la letra.
    fmt_nc = '-#,##0.00;#,##0.00;"-"'

    def pintar_nc(ws, hasta_fila: int, cols_monto: list[int]) -> list[int]:
        col_tipo = get_col_letter_by_name(ws, 'tipo')
        if not col_tipo:
            return []
        ancho = ws.max_column
        filas_nc = []
        for r in range(2, hasta_fila + 1):
            tipo = str(ws[f"{col_tipo}{r}"].value or "").lower()
            if not (("crédito" in tipo or "credito" in tipo) and "factura" not in tipo):
                continue
            filas_nc.append(r)
            for c in range(1, ancho + 1):
                celda = ws.cell(r, c)
                celda.font = Font(bold=celda.font.bold, color="C00000")
            for c in cols_monto:
                celda = ws.cell(r, c)
                if isinstance(celda.value, (int, float)) and not isinstance(celda.value, bool) and celda.value > 0:
                    celda.number_format = fmt_nc
        return filas_nc

    pintar_nc(ws_arca, max_row_arca, [c for c in money_cols_arca if c not in (idx_iva_ajust, idx_tot_ajust)])
    pintar_nc(ws_xubio, max_row_xubio, [c for c in money_cols_xubio if c < idx_s_iva])
    nc_faltantes = pintar_nc(ws_faltantes, ws_faltantes.max_row, cols_faltantes)

    # Totales de los faltantes, separados por una fila vacía: el CSV para Xubio
    # lee la tabla hasta la primera fila vacía, así que no los toma.
    n_falt = ws_faltantes.max_row - 1
    if n_falt > 0:
        f_tot = ws_faltantes.max_row + 2
        fila_fin = ws_faltantes.max_row
        ws_faltantes.cell(f_tot, 1, "TOTALES").font = bold_font
        ws_faltantes.cell(f_tot + 1, 1, "TOTAL DE FACTURAS").font = bold_font
        ws_faltantes.cell(f_tot + 1, 2, n_falt).font = bold_font
        # Las NC están guardadas en positivo pero se ven en negativo: restan.
        tipo_f = get_col_letter_by_name(ws_faltantes, 'tipo') if nc_faltantes else None
        for c in cols_faltantes:
            let = get_column_letter(c)
            formula = f"=SUM({let}2:{let}{fila_fin})"
            if tipo_f:
                formula += f'-2*SUMIFS({let}2:{let}{fila_fin},{tipo_f}2:{tipo_f}{fila_fin},"*Nota de Cr*",{let}2:{let}{fila_fin},">0")'
            celda = ws_faltantes.cell(f_tot, c, formula)
            celda.font = bold_font
            celda.number_format = '#,##0.00;[Red]-#,##0.00;"-"'
    if not df_faltantes_usd_pesos.empty:
        cols_usd = get_money_cols(ws_usd)
        fin_usd = ws_usd.max_row
        aplicar_moneda(ws_usd, fin_usd, fin_usd, cols_usd)
        tipo_u = get_col_letter_by_name(ws_usd, 'tipo') if pintar_nc(ws_usd, fin_usd, cols_usd) else None
        # Total en pesos de cada importe, con fórmula (como en Excel a mano).
        fila_total = fin_usd + 2
        ws_usd.cell(fila_total, 1, "TOTAL").font = Font(bold=True)
        for c in cols_usd:
            letra = get_column_letter(c)
            formula = f"=SUM({letra}2:{letra}{fin_usd})"
            if tipo_u:
                formula += f'-2*SUMIFS({letra}2:{letra}{fin_usd},{tipo_u}2:{tipo_u}{fin_usd},"*Nota de Cr*",{letra}2:{letra}{fin_usd},">0")'
            celda = ws_usd.cell(fila_total, c, formula)
            celda.number_format = '#,##0.00;[Red]-#,##0.00;"-"'
            celda.font = Font(bold=True)

    for col_to_hide in ['D', 'E', 'F', 'G', 'H', 'L', 'K']: ws_arca.column_dimensions[col_to_hide].hidden = True
    for col_to_hide in ['E', 'S', 'T', 'U']: ws_xubio.column_dimensions[col_to_hide].hidden = True

    ws_arca.freeze_panes = "B2"
    ws_xubio.freeze_panes = "B2"
    ws_faltantes.freeze_panes = "B2"
    ws_usd.freeze_panes = "B2"

    for ws in (ws_arca, ws_xubio, ws_faltantes, ws_usd):
        ws.sheet_view.zoomScale = 80
        for col in range(1, ws.max_column + 1):
            letter = get_column_letter(col)
            header_val = str(ws.cell(1, col).value or "").lower()
            if 'denominaci' in header_val or 'proveedor' in header_val: ws.column_dimensions[letter].width = 40
            else:
                max_length = 0
                for row in range(1, ws.max_row + 1):
                    cell_val = ws.cell(row=row, column=col).value
                    if cell_val is not None:
                        str_val = str(cell_val)
                        if str_val in [f"Partidas del Libro IVA {operacion} no encontradas en ARCA", "Facturas Originales en USD", f"Partidas de ARCA no encontradas en el Libro IVA {operacion}"]: continue
                        if str_val.startswith('='):
                            length = max(len(header_val), 12)
                        elif isinstance(cell_val, (int, float)) and not isinstance(cell_val, bool) and ws.cell(row=row, column=col).number_format != 'General':
                            # Se ve con miles y dos decimales: «1.056.468,70»; si
                            # la columna queda más angosta Excel muestra «###».
                            length = len(f"{cell_val:,.2f}") + 1
                        else:
                            length = len(str_val)
                        max_length = max(max_length, length)
                adjusted_width = max_length + 2
                adjusted_width = max(adjusted_width, 10)
                adjusted_width = min(adjusted_width, 50)
                ws.column_dimensions[letter].width = adjusted_width

    # Cuántos comprobantes hay de cada lado: si uno trae 52 y el otro 51 se ve enseguida.
    cantidades = [("COMPROBANTES ARCA", cantidad_arca), (f"COMPROBANTES LIBRO IVA {operacion.upper()}", cantidad_libro)]
    if cantidad_fuera:
        cantidades.append(("TIQUES Y EXTRACTOS (NO VAN EN ARCA)", cantidad_fuera))
    cantidades.append(("DIFERENCIA DE CANTIDAD", cantidad_arca - (cantidad_libro - cantidad_fuera)))
    for ws, col_texto, col_numero, fila in (
        (ws_arca, col_label_arca, letra_tot_ajust_arca, t_a3 + 2),
        (ws_xubio, col_label_xubio, letra_s_tot, t_x3 + 2),
    ):
        for i, (texto, n) in enumerate(cantidades):
            etiqueta, celda = ws[f"{col_texto}{fila + i}"], ws[f"{col_numero}{fila + i}"]
            etiqueta.value, etiqueta.font, etiqueta.alignment = texto, bold_font, right_align
            celda.value, celda.font, celda.number_format = n, bold_font, '0;[Red]-0;0'

    # Después de los anchos: el aviso no tiene que ensanchar la columna de la fecha.
    if df_faltantes_usd_pesos.empty:
        ws_usd.cell(3, 1, f"No hay comprobantes en dólares entre los que faltan en el Libro IVA {operacion}.").font = Font(italic=True)

    if operacion == "Compras":
        conciliar_exacto(wb)
    marcar_errores(wb, errores_diag, operacion)
    etiquetar_filas(wb, errores_diag, libro_propio)
    # Hoja «Resumen» (formato para liquidar): si falla, el AUX sale igual.
    try:
        agregar_hoja_resumen(wb, operacion, df_arca_resumen, df_faltantes_arca, df_faltantes_xubio)
    except Exception as exc:
        log(f"      [AVISO] No se pudo armar la hoja Resumen de {operacion}: {exc}")
    # Diferencia de IVA: fondo azul clarito en «Libro Iva», «Mis Comprobantes» y «Resumen».
    try:
        n_iva = pintar_iva_distinto(wb, operacion)
        if n_iva:
            log(f"      [INFO] {n_iva} comprobante(s) con IVA distinto marcados en azul.")
    except Exception as exc:
        log(f"      [AVISO] No se pudieron marcar las diferencias de IVA de {operacion}: {exc}")

    guardar_excel(wb, ruta_salida)
    log(f"      [OK] Control de facturas generado: {ruta_salida}")
    return ruta_salida
