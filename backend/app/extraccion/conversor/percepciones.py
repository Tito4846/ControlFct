"""Percepciones de Ingresos Brutos -> el concepto de Xubio (Compras y Ventas).

En una factura, IIBB siempre es una **percepción**: los conceptos «(Retención)» son de
pagos y cobros y no se usan nunca acá. El nombre sale de:
1. la provincia, detectada en el texto del tributo («Bs As - 4% Part.», «Perc. ARBA», «IIBB Salta»);
2. el concepto que el cliente tiene en Xubio para esa provincia, si es una percepción
   (respeta los personalizados, como «Percepción IIBB Buenos Aires»);
3. si no tiene, el concepto estándar de Xubio: «Ingresos Brutos <Provincia> (Percepción)».
"""

from __future__ import annotations

import re
import unicodedata

# Las 24 jurisdicciones con el nombre estándar de Xubio y cómo pueden aparecer en la
# factura. CABA va antes que Buenos Aires: «Ciudad Autónoma de Buenos Aires» contiene
# «buenos aires».
JURISDICCIONES: dict[str, tuple[str, ...]] = {
    "Ingresos Brutos CABA (Percepción)": ("caba", "c.a.b.a", "capital federal", "capital", "agip", "ciudad autonoma", "ciudad de buenos aires", "cdad. bs. as"),
    "Ingresos Brutos Buenos Aires (Percepción)": ("buenos aires", "bs as", "bs. as.", "bsas", "arba", "pba", "pcia. bs. as", "provincia de buenos aires"),
    "Ingresos Brutos Catamarca (Percepción)": ("catamarca",),
    "Ingresos Brutos Chaco (Percepción)": ("chaco", "atp chaco"),
    "Ingresos Brutos Chubut (Percepción)": ("chubut",),
    "Ingresos Brutos Córdoba (Percepción)": ("cordoba", "cba", "rentas cordoba"),
    "Ingresos Brutos Corrientes (Percepción)": ("corrientes",),
    "Ingresos Brutos Entre Ríos (Percepción)": ("entre rios", "ater"),
    "Ingresos Brutos Formosa (Percepción)": ("formosa",),
    "Ingresos Brutos Jujuy (Percepción)": ("jujuy",),
    "Ingresos Brutos La Pampa (Percepción)": ("la pampa",),
    "Ingresos Brutos La Rioja (Percepción)": ("la rioja",),
    "Ingresos Brutos Mendoza (Percepción)": ("mendoza", "atm"),
    "Ingresos Brutos Misiones (Percepción)": ("misiones",),
    "Ingresos Brutos Neuquén (Percepción)": ("neuquen",),
    "Ingresos Brutos Río Negro (Percepción)": ("rio negro",),
    "Ingresos Brutos Salta (Percepción)": ("salta",),
    "Ingresos Brutos San Juan (Percepción)": ("san juan",),
    "Ingresos Brutos San Luis (Percepción)": ("san luis",),
    "Ingresos Brutos Santa Cruz (Percepción)": ("santa cruz",),
    "Ingresos Brutos Santa Fe (Percepción)": ("santa fe", "api santa fe"),
    "Ingresos Brutos Santiago del Estero (Percepción)": ("santiago del estero", "sgo del estero", "sgo. del estero"),
    "Ingresos Brutos Tierra del Fuego (Percepción)": ("tierra del fuego", "tdf"),
    "Ingresos Brutos Tucumán (Percepción)": ("tucuman",),
}
PERCEPCION_BUENOS_AIRES = "Ingresos Brutos Buenos Aires (Percepción)"


def _norm(texto: str) -> str:
    """Minúsculas, sin acentos, sin puntos ni guiones: «Bs. As.» -> «bs as»."""
    t = unicodedata.normalize("NFD", (texto or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9%]+", " ", t)).strip()


# Cada alias normalizado, como palabra entera («cba» no tiene que matchear en «cbaxx»).
_PATRONES = {
    estandar: [re.compile(rf"(?<![a-z0-9]){re.escape(_norm(nombre))}(?![a-z0-9])")
               for nombre in (estandar.removeprefix("Ingresos Brutos ").removesuffix(" (Percepción)"), *alias)]
    for estandar, alias in JURISDICCIONES.items()
}
_ES_IIBB = re.compile(r"\b(?:iibb|ii bb|ingresos brutos|ing brutos|ing br|brutos|arba|agip|ater|dgr|rentas)\b")
_ES_PERCEPCION = re.compile(r"\bperc")
_ES_RETENCION = re.compile(r"\bret(?:encion|enc|\b)")


def provincia(texto: str) -> str:
    """El concepto estándar de la provincia que nombra el texto, o "" si no nombra ninguna."""
    t = _norm(texto)
    for estandar, patrones in _PATRONES.items():
        if any(p.search(t) for p in patrones):
            return estandar
    return ""


# Tributos que nombran una provincia pero no son Ingresos Brutos.
_NO_ES_IIBB = re.compile(r"\b(?:iva|i v a|municip\w*|tasa|internos?|ganancias|suss|combustibles?|liq\w*|diox\w*|sellos)\b")


def es_iibb(texto: str) -> bool:
    """¿El tributo es de Ingresos Brutos? Por su rótulo («IIBB», «Ing. Brutos», «ARBA»…) o
    porque solo nombra una provincia («Bs As - 4% Part.»): en una factura, el tributo
    provincial es IIBB (salvo IVA, tasas municipales, internos, sellos…)."""
    t = _norm(texto)
    if _NO_ES_IIBB.search(t):
        return False
    return bool(_ES_IIBB.search(t) or provincia(texto))


def normalizar_percepcion_xubio(texto_crudo: str, conceptos_cliente: list[str] | None = None, defecto: str = "") -> str:
    """El texto crudo de un tributo de IIBB («Bs As - 4% Part.») -> el concepto de Xubio
    («Ingresos Brutos Buenos Aires (Percepción)», o el personalizado del cliente)."""
    return resolver_percepcion_iibb(texto_crudo, conceptos_cliente, defecto)


def resolver_percepcion_iibb(texto: str, conceptos_cliente: list[str] | None = None, defecto: str = "") -> str:
    """El concepto de Xubio para la percepción de IIBB que describe `texto`.

    Primero el del cliente (una percepción de esa provincia, nunca una retención); si no
    tiene, el estándar. Sin provincia en el texto, `defecto` (o "")."""
    estandar = provincia(texto) or defecto
    if not estandar:
        return ""
    candidatos = []
    for nombre in conceptos_cliente or []:
        n = _norm(nombre)
        if _ES_RETENCION.search(n) or not (_ES_PERCEPCION.search(n) or re.search(r"\biibb\b", n)):
            continue
        if provincia(nombre) == estandar:
            candidatos.append(nombre)
    if estandar in candidatos:
        return estandar
    return candidatos[0] if candidatos else estandar


# --- Catálogo de tributos del cliente (fuente única de lo que se muestra y se exporta) ---

IVA_PERCEPCION = "IVA (Percepción)"
GANANCIAS_PERCEPCION = "Ganancias (Percepción)"
IMPUESTOS_INTERNOS = "Impuestos Internos"

_ES_INTERNOS = re.compile(r"\b(?:imp(?:uestos?)? ?int(?:ernos?)?|internos)\b")
_ES_COMBUSTIBLE = re.compile(r"\b(?:diox\w* ?(?:de )?carb\w*|comb\w* ?liq\w*|itc|idc)\b")
_ES_IVA = re.compile(r"\b(?:iva|i v a)\b")
_ES_GANANCIAS = re.compile(r"\bganancias?\b")


def es_internos(nombre: str) -> bool:
    """¿El concepto es de impuestos internos (o de combustibles: ITC, IDC)?"""
    n = _norm(nombre)
    return bool(_ES_INTERNOS.search(n) or _ES_COMBUSTIBLE.search(n))


def _es_retencion(nombre: str) -> bool:
    return bool(_ES_RETENCION.search(_norm(nombre))) or nombre.strip().lower().endswith("(retención)")


def es_concepto_de_percepcion(nombre: str) -> bool:
    """¿El ítem de Xubio sirve para «Otros tributos» de una factura? Percepciones, IIBB,
    impuestos internos o lo que termina en «(Percepción)»; nunca una retención."""
    if not nombre or _es_retencion(nombre):
        return False
    n = _norm(nombre)
    return bool(_ES_PERCEPCION.search(n) or re.search(r"\biibb\b", n) or _ES_INTERNOS.search(n)
                or nombre.strip().lower().endswith("(percepción)"))


def catalogo_cliente(nombres: list[str]) -> list[str]:
    """Los nombres literales del cliente en Xubio que sirven como tributo (sin repetir)."""
    return list(dict.fromkeys(n.strip() for n in nombres if es_concepto_de_percepcion(n.strip())))


def _del_cliente(catalogo: list[str], tipo: str) -> list[str]:
    """Los ítems del cliente de un tipo: «internos», «iva», «ganancias» o un concepto estándar de IIBB."""
    salida = []
    for nombre in catalogo:
        n = _norm(nombre)
        if tipo == "internos":
            ok = bool(_ES_INTERNOS.search(n))
        elif tipo == "iva":
            ok = bool(_ES_IVA.search(n) and _ES_PERCEPCION.search(n)) and not _ES_IIBB.search(n)
        elif tipo == "ganancias":
            ok = bool(_ES_GANANCIAS.search(n))
        else:  # una provincia
            ok = provincia(nombre) == tipo and not _ES_IVA.search(n)
        if ok:
            salida.append(nombre)
    return salida


def opciones_tributo(catalogo: list[str]) -> list[str]:
    """Lo que se puede elegir en «Otros tributos»: los nombres literales del cliente y,
    solo para lo que el cliente no personalizó, los estándar de Xubio."""
    estandar = [p for p in JURISDICCIONES if not _del_cliente(catalogo, p)]
    if not _del_cliente(catalogo, "iva"):
        estandar.append(IVA_PERCEPCION)
    if not _del_cliente(catalogo, "ganancias"):
        estandar.append(GANANCIAS_PERCEPCION)
    if not _del_cliente(catalogo, "internos"):
        estandar.append(IMPUESTOS_INTERNOS)
    return list(dict.fromkeys([*catalogo, *estandar]))


def resolver_tributo_xubio(texto: str, catalogo: list[str] | None = None, defecto_iibb: str = PERCEPCION_BUENOS_AIRES) -> str:
    """El texto de un tributo (crudo de la factura o un concepto estándar) -> el nombre
    literal que va en la pantalla y en el .xls: el del cliente o, si no lo personalizó,
    el estándar. "" si no se reconoce (hay que elegirlo a mano)."""
    catalogo = catalogo or []
    texto = (texto or "").strip()
    if texto in opciones_tributo(catalogo):
        return texto
    n = _norm(texto)

    def del_cliente_o(tipo: str, estandar: str) -> str:
        propios = _del_cliente(catalogo, tipo)
        return estandar if estandar in propios else (propios[0] if propios else estandar)

    if _ES_INTERNOS.search(n) or _ES_COMBUSTIBLE.search(n):
        return del_cliente_o("internos", IMPUESTOS_INTERNOS)
    if _ES_GANANCIAS.search(n):
        return del_cliente_o("ganancias", GANANCIAS_PERCEPCION)
    if _ES_IVA.search(n) and _ES_PERCEPCION.search(n):
        return del_cliente_o("iva", IVA_PERCEPCION)
    if es_iibb(texto) or (_ES_PERCEPCION.search(n) and not _ES_IVA.search(n)):
        estandar = provincia(texto) or defecto_iibb
        return del_cliente_o(estandar, estandar) if estandar else ""
    return ""
