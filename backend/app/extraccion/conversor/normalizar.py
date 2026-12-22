"""Paso 2, normalizar: lo leído (texto del OCR o JSON de Gemini) a la `Lectura`
limpia: encabezado, ítems, totales, alícuotas y tributos, con las correcciones.
"""

from __future__ import annotations

import difflib
import itertools
import logging
import re
from collections import Counter
from datetime import date, datetime
from typing import Literal

from ..modelo import TIPOS, cuit_valido, importe, nombre_tipo, norm
from ..modelo import fecha as fecha_iso
from ..texto_factura import _tipo as tipo_del_texto
from ..texto_factura import cuits as cuits_del_texto
from ..texto_pdf import datos_del_codigo_de_barras
from .datos import (
    ALICUOTAS,
    ETIQUETAS_ENCABEZADO,
    ETIQUETAS_TOTALES,
    MAX_FILAS,
    TOLERANCIA,
    TOTALES,
    AlicuotaIva,
    Hoja,
    Item,
    Lectura,
    Tributo,
)
from .percepciones import (
    PERCEPCION_BUENOS_AIRES,
    es_iibb,
    provincia,
    resolver_tributo_xubio,
)

logger = logging.getLogger(__name__)


_NUMERO = re.compile(r"-?\d[\d.,]*\d|\d")


def numeros(linea: str) -> list[float]:
    salida = []
    for m in _NUMERO.finditer(linea):
        v = importe(m.group(0))
        if v is not None:
            salida.append(v)
    return salida


def _ultimo_importe(linea: str) -> float | None:
    """El último número con decimales de la línea (el importe de la derecha)."""
    for m in reversed(list(_NUMERO.finditer(linea))):
        t = m.group(0)
        if re.search(r"[.,]\d{2}$", t):
            return importe(t)
    return None


def _palabras(linea: str) -> list[str]:
    return re.findall(r"[a-z]+", norm(linea))


def tiene(linea: str, frase: str, umbral: float = 0.75) -> bool:
    """`frase` está en la línea con las palabras en orden, tolerando letras mal
    leídas («IWPORTE TOTAL IVA», «WETO GRAVADO»)."""
    buscadas = frase.split()
    palabras = _palabras(linea)
    for i in range(len(palabras) - len(buscadas) + 1):
        if all(
            difflib.SequenceMatcher(None, palabras[i + j], b).ratio() >= umbral
            for j, b in enumerate(buscadas)
        ):
            return True
    return False


def _desplegar_tablas(lineas: list[str]) -> list[str]:
    """Pie en forma de tabla: los rótulos en un renglón y los importes en el de abajo
    («Sub-Total: IVA 21%: IVA 10,5%: Total:» / «47107.44 9892.56 0.00 $ 57000.00»):
    queda un renglón por rótulo con su importe («Sub-Total: 47107.44»…)."""
    salida: list[str] = []
    i = 0
    while i < len(lineas):
        linea = lineas[i]
        rotulos = [r.strip() for r in linea.split(":")[:-1]] if linea.rstrip().endswith(":") else []
        valores = [m.group(0) for m in _NUMERO.finditer(lineas[i + 1])] if i + 1 < len(lineas) else []
        sin_letras = i + 1 < len(lineas) and not re.search(r"[A-Za-zÁÉÍÓÚáéíóú]", lineas[i + 1])
        if len(rotulos) >= 2 and all(re.search(r"[A-Za-z]", r) for r in rotulos) and sin_letras and len(valores) == len(rotulos):
            salida += [f"{r}: {v}" for r, v in zip(rotulos, valores)]
            i += 2
            continue
        salida.append(linea)
        i += 1
    return salida


def _segmentos(lineas: list[str]) -> list[str]:
    """Varios importes en una línea («Bruto: 100 Impuestos: 21 Total: 121»): cada uno con
    su rótulo. También se separan las columnas del PDF (3+ espacios) entre un texto sin
    importe y otro rótulo («…RESPECTO A LA LEY   PERCEPCION DE IVA $ 13.590,41»)."""
    return [
        s
        for linea in _desplegar_tablas(lineas)
        for s in re.split(r"(?<=\d)\s+(?=[A-Za-zÁÉÍÓÚáéíóú])|(?<=[A-Za-zÁÉÍÓÚáéíóú.:)])\s{3,}(?=[A-Za-zÁÉÍÓÚáéíóú])", linea)
    ]


# «IVA 21%», «IVA 10,5 %:», «IVA INSCRIPTO 10.50 %» (no «IVA NO INSCRIPTO» ni «Neto Grav. IVA 21%»).
_IVA_ALICUOTA = re.compile(r"^\s*(?:i\.?v\.?a\.?)(?:\s+inscripto)?\s*(\d{1,2}(?:[.,]\d{1,2})?)\s*%")
# Lo que no es el total del comprobante aunque diga «total».
_NO_ES_TOTAL = re.compile(r"adeudad|saldo|\ben\s+letras\b")


def alicuotas_de_texto(lineas: list[str]) -> list[tuple[float, float]]:
    """Cada «IVA x%» con importe: [(21.0, 9892.56), (10.5, …)], sin repetir alícuota."""
    vistas: dict[float, float] = {}
    for linea in _segmentos(lineas):
        if not (m := _IVA_ALICUOTA.match(norm(linea))):
            continue
        alicuota, v = importe(m.group(1)), _ultimo_importe(linea)
        if alicuota and alicuota in ALICUOTAS and v and v > 0:
            vistas.setdefault(alicuota, v)
    return list(vistas.items())


# Percepciones y tributos con su renglón: IVA (RG 3337), IIBB (cada jurisdicción), Ganancias, impuestos internos.
_TRIBUTO = re.compile(r"\bperc\w*\.?|\bimp(?:uestos?|\.)?\s*int(?:ernos?|\.)?\b")


def tributos_de_texto(lineas: list[str]) -> list[Tributo]:
    """Los tributos uno por uno. Si un renglón es la suma de otros (Galeno: «Percep.
    Ing.Brutos (Ver detalle adjunto)» y, en la hoja 2, cada jurisdicción), quedan los
    del detalle."""
    leidos: list[Tributo] = []
    for linea in _segmentos(lineas):
        n = norm(linea)
        if not _TRIBUTO.search(n) or re.match(r"^\s*(?:importe\s+)?(?:total\s+)?otros\s+tributos", n):
            continue
        v = _ultimo_importe(linea)
        if not v or v <= 0:
            continue
        # La descripción: el rótulo sin el importe, el «$» ni el porcentaje del final.
        desc = re.sub(r"\s*[:$]?\s*\$?\s*-?[\d.,]+\s*$", "", linea).strip()
        desc = re.sub(r"\s*\d{1,2}(?:[.,]\d{1,2})?\s*%\s*$", "", desc).strip(" :$")
        # La base y la alícuota del renglón (con decimales o «%»: «RG 3337» queda).
        desc = re.sub(r"(?:\s+-?\$?\s*\d[\d.,]*[.,]\d{2}\s*%?|\s+\d{1,3}(?:[.,]\d+)?\s*%)+$", "", desc).strip(" :$")
        leidos.append(Tributo(descripcion=re.sub(r"\s{2,}", " ", desc)[:120], base=base_del_renglon(linea, v), importe=v))
    for t in list(leidos):
        otros = [x for x in leidos if x is not t]
        if len(otros) >= 2 and any(abs(t.importe - sum(x.importe for x in combo)) <= TOLERANCIA
                                   for k in range(2, len(otros) + 1) for combo in itertools.combinations(otros, k)):
            leidos.remove(t)
    return leidos


_PORCENTAJE = re.compile(r"(\d{1,3}(?:[.,]\d{1,4})?)\s*%")


def _base_por_alicuota(importe_: float, alicuota: float | None) -> float | None:
    """La base que da ese importe con esa alícuota (si la alícuota es creíble)."""
    return round(importe_ * 100 / alicuota, 2) if alicuota and 0 < alicuota <= 100 else None


def base_del_renglon(linea: str, importe_: float) -> float | None:
    """La base imponible de un renglón de percepción: «Perc. IIBB  68.174,00  3,00
    2.045,22» → 68.174,00. Si el renglón trae solo la alícuota (la factura de ARCA:
    «Alíc. %» e importe), la base que da ese importe con esa alícuota."""
    numeros = [m.group(0) for m in _NUMERO.finditer(_PORCENTAJE.sub(" ", linea))]
    con_decimales = [importe(t) for t in numeros if re.search(r"[.,]\d{2}$", t)]
    otros = [x for x in con_decimales[:-1] if x and x > 0]  # el último es el importe
    porcentajes = [importe(m.group(1)) for m in _PORCENTAJE.finditer(linea)]
    alicuotas = [x for x in porcentajes if x] or [x for x in otros if x <= 100 and x < importe_]
    bases = [x for x in otros if x > importe_]
    tolerancia = max(0.05, importe_ * 0.005)
    for b in bases:
        if not alicuotas or any(abs(b * a / 100 - importe_) <= tolerancia for a in alicuotas):
            return b
    return _base_por_alicuota(importe_, alicuotas[-1]) if alicuotas and not bases else None


def _totales(lineas: list[str]) -> dict[str, float | None]:
    t: dict[str, float | None] = {}
    iva_por_alicuota = 0.0
    neto_sin_rotulo = None
    for linea in _segmentos(lineas):
        v = _ultimo_importe(linea)
        if v is None:
            continue
        n = norm(linea)
        if tiene(linea, "no gravado"):
            t.setdefault("no_gravado", v)
        elif tiene(linea, "neto gravado") or tiene(linea, "subtotal gravado") or re.match(r"^\s*importe\s+gravado\b", n):
            t.setdefault("neto_gravado", v)
        elif re.match(r"^\s*(?:importe\s+neto|bruto|sub\s*-?\s*total)\b", n):
            neto_sin_rotulo = neto_sin_rotulo if neto_sin_rotulo is not None else v
        elif re.match(r"^\s*importe\s+iva\b", n):
            t.setdefault("iva", v)
        elif tiene(linea, "exento") or tiene(linea, "exentas"):
            t.setdefault("exento", v)
        elif re.search(r"\bimp(?:uestos?|\.)?\s*int(?:ernos?|\.)?\b", n):
            t["impuestos_internos"] = round((t.get("impuestos_internos") or 0) + v, 2)
        elif re.search(r"\bperc\w*\.?\s*(?:de\s+)?(?:iibb|ii\.?\s*bb|ing(?:resos)?\.?\s*brutos)", n):
            # Bs. As. (ARBA) aparte; las de otras jurisdicciones (CABA…) van a otros tributos.
            clave = "otros_tributos_det" if re.search(r"\b(caba|ciudad|agip|capital)\b", n) else "percepcion_iibb"
            t[clave] = round((t.get(clave) or 0) + v, 2)
        elif re.search(r"\bperc\w*\.?\s*(?:de\s+)?(?:l\s+)?i\.?v\.?a\b", n):
            # Percepción de IVA (RG 3337): un tributo más.
            t["otros_tributos_det"] = round((t.get("otros_tributos_det") or 0) + v, 2)
        elif tiene(linea, "otros tributos"):
            t.setdefault("otros_tributos", v)
        elif tiene(linea, "total iva"):
            t.setdefault("iva", v)
        elif _IVA_ALICUOTA.match(n) or re.search(r"\biva\s*\d{1,2}(?:[.,]\d{1,2})?\s*(?:%|:)", n):
            if "no inscripto" not in n:
                iva_por_alicuota += v
        elif _NO_ES_TOTAL.search(n):
            continue
        elif re.match(r"^\s*(?:importe\s+)?total\b(?!\s+(?:iva|otros|neto))", n) or tiene(linea, "total a pagar"):
            t.setdefault("total", v)
    if "iva" not in t and iva_por_alicuota:
        t["iva"] = round(iva_por_alicuota, 2)
    # «Importe neto» / «Bruto» / «Subtotal»: el neto gravado si no hay otro rótulo de neto.
    if neto_sin_rotulo is not None and not any(k in t for k in ("neto_gravado", "no_gravado", "exento")):
        t["neto_gravado"] = neto_sin_rotulo
    return _separar_tributos(t)


def _separar_tributos(t: dict[str, float | None]) -> dict[str, float | None]:
    """Muchas facturas listan las percepciones y además las suman en «Otros tributos»:
    si es así, «Otros tributos» queda solo con lo que no se separó."""
    otras = t.pop("otros_tributos_det", None)
    separadas = round((t.get("impuestos_internos") or 0) + (t.get("percepcion_iibb") or 0), 2)
    if t.get("otros_tributos") is None:
        if otras:
            t["otros_tributos"] = otras
        return t
    if separadas and t["otros_tributos"] >= separadas - TOLERANCIA:
        restado = dict(t, otros_tributos=round(t["otros_tributos"] - separadas, 2))
        if _cierra(restado) or not _cierra(t):
            return restado
    return t


# Lo que nunca es una razón social: mails, webs, teléfonos, la leyenda de la copia, domicilios…
_NO_ES_NOMBRE = re.compile(
    r"@|\bwww\b|https?:|\b(?:original|duplicado|triplicado)\b|\btel\b|tel[eé]fono|\bpiso\b|\bdpto\b|domicilio"
    r"|\biva\b|i\.v\.a|ingresos\s+brutos|ing\.\s*brutos|inicio\s+de\s+act|\bcuit\b|c\.u\.i\.t|capital\s+federal|\(\d{4}\)",
    re.IGNORECASE,
)
_SOCIEDAD_EN = re.compile(r"\b(?:S\.?\s?A\.?(?:\s?U\.?)?|S\.?\s?R\.?\s?L\.?|S\.?\s?A\.?\s?S\.?|S\.?\s?C\.?\s?A\.?|S\.?\s?H\.?|SOC(?:IEDAD)?)\s*$", re.IGNORECASE)


def _candidato_nombre(linea: str) -> str:
    """La primera columna de la línea si puede ser una razón social; si no, ""."""
    texto = re.split(r"\s{3,}", linea.strip())[0].strip(" :-")
    # Un número suelto pegado al final (n.º de socio, de cliente) no es parte del nombre.
    texto = re.sub(r"\s+\d{4,}\s*$", "", texto)
    letras = sum(ch.isalpha() for ch in texto)
    if letras < 4 or letras < 0.6 * len(texto.replace(" ", "")) or ":" in texto or _NO_ES_NOMBRE.search(texto):
        return ""
    # «$A» / «$RL» al final es «SA» / «SRL» mal leído.
    return re.sub(r"\$(?=(?:A|RL|AS)\b)", "S", re.sub(r"\s{2,}", " ", texto))[:200]


def _nombre_cerca(lineas: list[str], indice: int, hasta: int = 6) -> str:
    """La razón social arriba del CUIT: mejor la que termina en S.A./S.R.L./…; si no,
    la línea con letras más cercana (nunca un mail, una web, un teléfono ni «ORIGINAL»)."""
    candidatos = [c for j in range(indice - 1, max(-1, indice - hasta), -1) if (c := _candidato_nombre(lineas[j]))]
    return next((c for c in candidatos if _SOCIEDAD_EN.search(c)), candidatos[0] if candidatos else "")


# El bloque del receptor: «Apellido y Nombre / Razón Social:», «Señor(es):», «Cliente:», «Titular:», «DNI/CUIT:».
_ROTULO_RECEPTOR = re.compile(
    r"apellido\s+y\s+nombre|se[ñn]or(?:\s*\(?es\)?)?\s*:|\bsr\.?\s*\(?es\)?\s*:|\bcliente\s*:|\btitular\s*:|dni\s*/\s*cuit|destinatario",
    re.IGNORECASE,
)


def cuits_propios() -> set[str]:
    """La CUIT del estudio (CUIT_PROPIO, varias separadas por coma): ancla para saber
    quién es quién cuando la factura no lo dice con rótulos."""
    import os

    crudo = os.getenv("CUIT_PROPIO", "30710809883")
    return {d for c in crudo.split(",") if len(d := re.sub(r"\D", "", c)) == 11}


def _encabezado(texto: str, lineas: list[str]) -> dict[str, str]:
    e: dict[str, str] = {}
    encontrados = cuits_del_texto(texto)
    # Dónde aparece cada CUIT (también los mal leídos, para ubicar al receptor).
    posiciones: list[tuple[int, str]] = []
    for i, linea in enumerate(lineas):
        n = norm(linea)
        # «C.U.I.T.», «CUIT» o mal leído («C.U.T.T.»). Ingresos Brutos suele
        # repetir el CUIT: no cuenta como otra parte.
        if re.search(r"\bc\W{0,3}u\W{0,3}[il1t]\W{0,3}[til1]", n) and not re.search(r"brut|iibb|\bing\b", n):
            m = re.search(r"(\d{2})[-\s.]?(\d{8})[-\s.]?(\d)\b", linea)
            if m:
                posiciones.append((i, "".join(m.groups())))
        # Rótulos en una columna y valores en otra (Xubio): la CUIT sola en su línea.
        elif m := re.fullmatch(r"\s*(\d{2})-(\d{8})-(\d)\s*", linea):
            if cuit_valido("".join(m.groups())):
                posiciones.append((i, "".join(m.groups())))
    # Quién es quién: el CUIT en el bloque del receptor («Apellido y Nombre», «Señor(es):»,
    # «Cliente:», «Titular:», «DNI/CUIT:», en su línea o en las 3 de arriba) es del
    # receptor; el primero de los demás, del emisor.
    unicos: list[tuple[int, str, bool]] = []
    for i, c in posiciones:
        if any(c == u[1] for u in unicos):
            continue
        cerca = [lineas[i], *lineas[max(0, i - 3):i]]
        unicos.append((i, c, any(_ROTULO_RECEPTOR.search(l) for l in cerca)))
    if not unicos and encontrados:
        unicos = [(-1, c, False) for c in encontrados]
    del_receptor = [u for u in unicos if u[2]]
    del_emisor = [u for u in unicos if not u[2]]
    # El código de barras de ARCA trae el CUIT del emisor (Galeno no lo imprime en otro lado).
    barras = datos_del_codigo_de_barras(texto)
    if barras and not any(u[1] == barras["cuit"] for u in del_emisor):
        del_receptor = [u for u in unicos if u[1] != barras["cuit"]][:1] or del_receptor
        del_emisor = [(-1, barras["cuit"], False)]
    # El CUIT del estudio, si no lo resolvieron los rótulos: solo en la factura, o
    # debajo del otro, es el receptor (compra); arriba de todo, el emisor (venta).
    propios = cuits_propios()
    if not del_receptor and del_emisor and del_emisor[0][1] in propios and len(del_emisor) == 1:
        del_receptor, del_emisor = del_emisor, []
    elif not del_receptor and len(del_emisor) > 1:
        del_receptor = [del_emisor.pop(1)]
    for rol, lista in (("emisor", del_emisor), ("receptor", del_receptor)):
        if not lista:
            continue
        i, c, _ = lista[0]
        e[f"{rol}_cuit"] = c
        if i >= 0 and (nombre := _nombre_cerca(lineas, i)):
            e[rol] = nombre
    if "emisor" not in e and e.get("emisor_cuit"):
        # Sin nombre arriba del CUIT (o sin CUIT impreso): la razón social con S.A./S.R.L.
        # que no es la del receptor.
        receptor = norm(e.get("receptor", ""))
        for linea in lineas:
            c = _candidato_nombre(linea)
            if c and _SOCIEDAD_EN.search(c) and norm(c) != receptor and not (receptor and norm(c)[:8] == receptor[:8]):
                e["emisor"] = c
                break
    # Con rótulo, la razón social manda: «Sr.(es):» / «Apellido y Nombre» / «Cliente:» /
    # «Titular:» es el receptor; la primera otra «Razón Social:», el emisor.
    con_rotulo: dict[str, str] = {}
    for m in re.finditer(
        r"^(.*?)(?:raz[oó]n\s+social|se[ñn]or(?:\s*\(?es\)?)?|sr\.?\s*\(?es\)?|titular|cliente)\s*:\s*(.+)$", texto, re.IGNORECASE | re.MULTILINE
    ):
        # Hasta la columna siguiente («MERITI SRL   CUIT: …»).
        nombre = re.split(r"\s{3,}", m.group(2).strip())[0]
        nombre = re.sub(r"\s{2,}", " ", nombre).strip()[:200]
        if sum(ch.isalpha() for ch in nombre) < 3 or _NO_ES_NOMBRE.search(nombre):
            continue
        receptor = re.search(r"apellido|cliente|se[ñn]or|\bsr\b|titular", (m.group(0)[: m.start(2) - m.start(0)]).lower())
        con_rotulo.setdefault("receptor" if receptor or "emisor" in con_rotulo else "emisor", nombre)
    e.update(con_rotulo)
    if barras and len(cae := barras["cae"]) == 14:
        e.setdefault("cae", cae)
    if m := re.search(r"C\.?\s?A\.?\s?E\.?\s*(?:N(?:ro|[°º])?\.?)?\s*:?\s*(\d{14})\b", texto, re.IGNORECASE) or re.search(
        r"(?m)^(?=.*\bCAE\b).*?(?<!\d)(\d{14})(?!\d)", texto
    ):
        e["cae"] = m.group(1)

    codigo = tipo_del_texto(texto)
    if codigo is None and barras:
        codigo = int(barras["tipo"])
    if codigo is None and (m := re.search(r"\b0?(\d{2,3})\s*[-~—]\s*\S*\s*(?:tique\s+)?factura", norm(texto))):
        codigo = int(m.group(1))
    if codigo is None and (m := re.search(r"t\w?que\s+factura\W+([abc])\b", norm(texto))):
        codigo = {"a": 81, "b": 82, "c": 111}[m.group(1)]
    if codigo in (1, 6, 11) and re.search(r"t\w?que\s+factura", norm(texto)):
        codigo = {1: 81, 6: 82, 11: 111}[codigo]
    if codigo in TIPOS:
        e["tipo"] = nombre_tipo(codigo)
    if m := re.search(r"\b(\d{4,5})\s*-\s*(\d{8})\b", texto) or re.search(
        r"punto\s+de\s+venta\W{0,3}(\d{1,5})\b.{0,25}?n(?:ro|ú?mero|[°º])\.?\s*:?\s*(\d{1,8})\b", texto, re.IGNORECASE
    ):
        e["numero"] = f"{int(m.group(1)):05d}-{int(m.group(2)):08d}"
    if m := re.search(r"Fecha[^\d\n]{0,25}(\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4})", texto, re.IGNORECASE) or re.search(r"\b(\d{2}/\d{2}/\d{4})\b", texto):
        iso = fecha_iso(m.group(1))
        e["fecha"] = f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}" if iso else m.group(1)
    if v := _vencimiento_de_texto(texto):
        e["vencimiento"] = v
    return e


def _vencimiento_de_texto(texto: str) -> str | None:
    """«Fecha de Vto. para el pago: 15/12/2026» o «Vencimiento: …»; nunca el «Vto. de CAE»."""
    for m in re.finditer(r"(?:\bvto\b|\bvenc\w*)([^\d\n]{0,30})(\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4})", texto, re.IGNORECASE):
        if "cae" in m.group(1).lower():
            continue
        iso = fecha_iso(m.group(2))
        return f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}" if iso else m.group(2)
    return None


_ALICUOTA = re.compile(r"\(\s*(\d{1,2}[.,]\d{1,2})\s*\)|\b(\d{1,2}(?:[.,]\d{1,2})?)\s*%")


_CANT_PRECIO = re.compile(r"^\s*\*?\s*(\d+(?:[.,]\d+)?)\s*[-x×*]\s*(\d[\d.,]*)")


def _es_fin_del_detalle(linea: str) -> bool:
    return any(tiene(linea, f) for f in ("subtotal", "neto gravado", "no gravado", "total iva", "otros tributos", "ajuste")) or bool(
        re.match(r"^\s*(?:importe\s+(?:total|neto|iva|gravado|exento|otros)|total|bruto|iva\s*\d|sub\s*-\s*total|observaciones\s*:)", norm(linea))
    )


def _inicio_del_detalle(lineas: list[str]) -> int:
    """La línea de títulos del detalle: «Descripción», «Producto», «Servicio»…, mejor
    si en la misma línea dice cantidad, precio o importe (así no se toma una leyenda
    del pie como «…los datos ingresados en el detalle…»)."""
    titulos = ("descripcion", "producto", "detalle", "servicio", "articulo", "concepto")
    columnas = ("cantidad", "precio", "importe", "total", "subtotal")
    for i, l in enumerate(lineas):
        if any(tiene(l, t) for t in titulos) and any(tiene(l, c) for c in columnas):
            return i
    return next((i for i, l in enumerate(lineas) if tiene(l, "descripcion") or tiene(l, "producto") or tiene(l, "detalle")), -1)


def _items(lineas: list[str]) -> list[Item]:
    """El detalle. Dos formas comunes:
    - tique: «(700027)ENTRANA» y abajo «1.0000-31000.0000 (21.00) 25619.83»;
    - factura: «Descripción  1,00  1.000,00  21%  1.000,00» en una sola línea.
    """
    items: list[Item] = []
    descripcion_previa = ""
    # La descripción partida en varias líneas (facturas en PDF): se junta.
    partida: list[str] = []
    inicio = _inicio_del_detalle(lineas)
    for linea in lineas[inicio + 1 :] if inicio >= 0 else lineas:
        if _es_fin_del_detalle(linea):
            if items:
                break
            continue
        limpia = linea.strip(" =~-—*'‘")
        letras = re.sub(r"\d|[.,()%$/\-\s\[\]:]", "", limpia)
        valor = _ultimo_importe(limpia)
        ali = _ALICUOTA.search(limpia)
        if valor is not None and ali and len(letras) <= 3:
            # Línea solo de números: es la descripción de arriba.
            alicuota = importe(ali.group(1) or ali.group(2))
            cant = precio = None
            if m := _CANT_PRECIO.match(limpia):
                # Tique: «1.0000-31000.0000 (21.00) 25619.83».
                cant, precio = importe(m.group(1)), importe(m.group(2))
                codigo, desc = _separar_codigo(descripcion_previa)
            else:
                # Factura: «1.00 2,479,338.84 0.00 2,479,338.84 21.00% 3,000,000.00»:
                # cantidad, precio, (descuento), importe sin IVA, alícuota, con IVA.
                antes = [n for n in (importe(x.group(0)) for x in _NUMERO.finditer(limpia[: ali.start()])) if n is not None]
                if len(antes) >= 2:
                    valor = antes[-1]
                    cant, precio = (antes[0], antes[1]) if len(antes) >= 3 else (None, None)
                codigo, desc = _separar_codigo(" ".join(partida) or descripcion_previa)
            items.append(Item(codigo=codigo, descripcion=desc, cantidad=cant, precio=precio, alicuota=alicuota, importe=valor))
            descripcion_previa, partida = "", []
        elif valor is not None and len(letras) >= 3 and re.match(r"^\W*[A-Za-zÁÉÍÓÚÑáéíóúñ(]", limpia) and len(numeros(limpia)) >= 2:
            # Descripción y números en la misma línea.
            texto = re.split(r"\s+\d", limpia, maxsplit=1)[0]
            nums = [importe(m.group(0)) for m in _NUMERO.finditer(limpia[len(texto):])]
            nums = [n for n in nums if n is not None]
            alicuota = importe(ali.group(1) or ali.group(2)) if ali else None
            if ali:
                antes = [importe(m.group(0)) for m in _NUMERO.finditer(limpia[len(texto):ali.start()])]
                antes = [n for n in antes if n is not None]
                valor = antes[-1] if antes else valor
            codigo, desc = _separar_codigo(" ".join([*partida, texto]))
            items.append(Item(codigo=codigo, descripcion=desc, cantidad=nums[0] if len(nums) >= 3 else None,
                              precio=nums[1] if len(nums) >= 3 else None, alicuota=alicuota, importe=valor))
            descripcion_previa, partida = "", []
        elif len(letras) >= 4 and not re.match(r"^\s*itc\b", norm(limpia)):
            descripcion_previa = limpia
            partida = [*partida, limpia][-8:]
    return items


# Lo que puede ir entre los números de un renglón del detalle (unidad de medida).
_UNIDAD = re.compile(r"^(?:unidad(?:es)?|un|u|uni|kg|kgs|gr|lts?|litros?|mts?|m2|m3|hs|horas?|servicios?|meses?|dias?)\.?$", re.IGNORECASE)
_FECHA_SUELTA = re.compile(r"^\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}$")


def _es_numero(token: str) -> bool:
    return bool(re.fullmatch(r"\$?-?\d[\d.,]*%?|\$|-?\d[\d.,]*\s*%", token))


def _fila_pdf(linea: str, con_iva_al_final: bool, numerado: bool) -> Item | None:
    """Un renglón del detalle de una factura en PDF: descripción y, a la derecha, los
    números (cantidad, precio, bonificación, alícuota, subtotal…). La cantidad y el
    precio son el par cuyo producto da el subtotal; lo que sobra a la izquierda es
    parte de la descripción («TC CCL: $1673.75»)."""
    tokens = linea.split()
    if tokens and _FECHA_SUELTA.match(tokens[0]):
        tokens = tokens[1:]
    # Desde la derecha: números, «$», porcentajes y la unidad de medida.
    fin = len(tokens)
    while fin and (_es_numero(tokens[fin - 1]) or _UNIDAD.match(tokens[fin - 1])):
        fin -= 1
    izquierda, derecha = tokens[:fin], [t for t in tokens[fin:] if t != "$" and not _UNIDAD.match(t)]
    alicuota = None
    numeros_: list[tuple[str, float]] = []
    for t in derecha:
        if t.endswith("%"):
            a = importe(t.rstrip("%"))
            # La alícuota de IVA (el «0%» de un descuento no).
            if a in ALICUOTAS:
                alicuota = a
            continue
        if (v := importe(t)) is not None:
            numeros_.append((t, v))
    if not numeros_:
        return None
    valores = [v for _, v in numeros_]
    if con_iva_al_final and len(valores) >= 2:
        subtotal = valores[-2]  # «Subtotal | Subtotal c/IVA»: el sin IVA es el anteúltimo
    else:
        subtotal = valores[-1]

    def igual(a: float, b: float) -> bool:
        return abs(a - b) <= max(TOLERANCIA, abs(b) * 0.001)

    cant = precio = None
    sobra: list[str] = []
    for i in range(len(valores) - 1):
        producto = valores[i] * valores[i + 1]
        if not valores[i]:
            continue
        # El subtotal sin IVA es cantidad × precio: está más a la derecha, o la última
        # columna es con IVA («% IVA | Imp. IVA | Total»: Bacc).
        sin_iva = next((v for v in valores[i + 2 :] if igual(producto, v)), None)
        con_iva = alicuota is not None and igual(round(producto * (1 + alicuota / 100), 2), valores[-1])
        if sin_iva is not None or con_iva or igual(producto, subtotal):
            cant, precio = valores[i], valores[i + 1]
            subtotal = sin_iva if sin_iva is not None else round(producto, 2) if con_iva else subtotal
            sobra = [t for t, _ in numeros_[:i]]
            break
    descripcion = " ".join([*izquierda, *sobra]).strip()
    if not re.search(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]{3,}", descripcion) and not sobra:
        return None
    codigo = ""
    palabras = descripcion.split()
    if numerado and palabras and palabras[0].isdigit():
        palabras = palabras[1:]  # «1 FMTV50 Servicio…»: el n.º de renglón
    if palabras and len(palabras) > 1 and re.fullmatch(r"(?=.*\d)[A-Z0-9][A-Z0-9-]{1,11}", palabras[0]):
        codigo, palabras = palabras[0], palabras[1:]
    descripcion = " ".join(palabras)
    return Item(codigo=codigo, descripcion=descripcion, cantidad=cant, precio=precio, alicuota=alicuota, importe=subtotal)


def _es_columna_de_numeros(texto: str) -> bool:
    """«1,00 unidades», «1.00 2,479,338.84 21.00%»: cantidades e importes, no texto."""
    tokens = texto.split()
    return bool(tokens) and all(_es_numero(t) or _UNIDAD.match(t) for t in tokens) and any(_es_numero(t) for t in tokens)


def items_pdf(lineas: list[str]) -> list[Item]:
    """El detalle de una factura en PDF (texto ya ordenado por coordenadas): cada
    renglón con la descripción a la izquierda y los números a la derecha; los renglones
    sin importe que siguen a un ítem son la continuación de su descripción."""
    inicio = _inicio_del_detalle(lineas)
    if inicio < 0:
        return []
    titulos = norm(lineas[inicio])
    con_iva_al_final = bool(re.search(r"c\s*/\s*iva|con\s+iva", titulos))
    numerado = bool(re.match(r"^\s*(?:n|n[°º]|item|it\.?|#)\s", titulos))
    items: list[Item] = []
    previa: list[str] = []
    # Las columnas de texto del último ítem cuando son dos o más («Artículo» y
    # «Observaciones», cada una partida en varios renglones): se juntan por columna.
    columnas: list[list[str]] | None = None
    for linea in lineas[inicio + 1 :]:
        # Una columna del renglón ya es el pie («Régimen de Transparencia…   Importe Neto: $ …»).
        if any(_es_fin_del_detalle(s) for s in re.split(r"\s{3,}", linea.strip())):
            break
        if re.fullmatch(r"\s*(?:iva|alicuota)\s*", norm(linea)):
            continue  # el título partido en dos renglones («Alicuota» / «IVA»)
        con_importe = _ultimo_importe(linea) is not None
        item = _fila_pdf(linea, con_iva_al_final, numerado) if con_importe else None
        if item:
            columnas = None
            # Lo de arriba sin números es el principio de la descripción (Bacc: «Fee de acceso…» / «Contable Piccinini 1 …»).
            if previa:
                item.descripcion = " ".join([*previa, item.descripcion]).strip()[:300]
            else:
                partes = [
                    p for p in re.split(r"\s{3,}", linea.strip())
                    if re.search(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]{3,}", p) and not _es_columna_de_numeros(p) and p != item.codigo
                ]
                if len(partes) >= 2:
                    columnas = [[p] for p in partes]
            items.append(item)
            previa = []
        elif re.search(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]{3,}", linea):
            texto = linea.strip()
            ultimo = items[-1].descripcion if items else ""
            # Abajo de un ítem y sin importe: sigue su descripción (Abate: «GB RAM DDR5…»),
            # salvo un rótulo («Referencia: …») o un texto en mayúsculas bajo uno que no lo es.
            sigue = (
                items and not previa and not con_importe and ":" not in texto
                and not (texto.isupper() and re.search(r"[a-záéíóúñ]", ultimo))
            )
            partes = re.split(r"\s{3,}", texto)
            if sigue and columnas and len(partes) in (1, len(columnas)):
                # Un trozo por columna; uno solo sigue la primera (la más ancha suele partirse más).
                for col, parte in zip(columnas, partes):
                    col.append(parte)
                items[-1].descripcion = " ".join(" ".join(c) for c in columnas)[:300]
            elif sigue:
                columnas = None
                items[-1].descripcion = f"{ultimo} {texto}".strip()[:300]
            elif not items or previa or con_importe:
                previa = [*previa, texto][-3:]
    return items


def desdoblar_neto(neto: float | None, alicuotas: list[tuple[float, float]]) -> list[AlicuotaIva]:
    """El IVA por alícuota con su base. Con una sola, la base es el neto. Con varias y
    un solo neto global, cada base es IVA / alícuota, ajustada para que sumen el neto
    (así Xubio recibe una línea por alícuota)."""
    if not alicuotas:
        return []
    if len(alicuotas) == 1:
        a, iva = alicuotas[0]
        return [AlicuotaIva(alicuota=a, base=neto, importe=iva)]
    bases = [round(iva / (a / 100), 2) for a, iva in alicuotas]
    if neto is not None and abs(sum(bases) - neto) <= max(1.0, 0.0005 * neto):
        mayor = max(range(len(bases)), key=lambda i: bases[i])
        bases[mayor] = round(bases[mayor] + neto - sum(bases), 2)
    return [AlicuotaIva(alicuota=a, base=b, importe=iva) for (a, iva), b in zip(alicuotas, bases)]


def _alicuota_de_items(items: list[Item], filas: list[AlicuotaIva]) -> None:
    """Los ítems sin alícuota: la única del comprobante o la que da su IVA con el importe."""
    for it in items:
        if it.alicuota is not None or it.importe is None:
            continue
        if len(filas) == 1:
            it.alicuota = filas[0].alicuota
            continue
        for f in filas:
            if f.alicuota and f.importe and abs(it.importe * f.alicuota / 100 - f.importe) <= 0.05:
                it.alicuota = f.alicuota
                break


def _separar_codigo(texto: str) -> tuple[str, str]:
    texto = re.sub(r"\s{2,}", " ", texto.strip())
    if m := re.match(r"^\(?\s*(\w{2,12})\s*\)\s*(.+)$", texto):
        return m.group(1), m.group(2).strip()
    # «0003 Servicios profesionales…»: el código numérico adelante.
    if m := re.match(r"^(\d{2,12})\s+([A-Za-zÁÉÍÓÚÑáéíóúñ].+)$", texto):
        return m.group(1), m.group(2).strip()
    return "", texto


def comprobante_de_texto(texto: str) -> tuple[dict[str, str], list[Item], dict[str, float | None]]:
    lineas = [l for l in texto.splitlines() if l.strip()]
    return _encabezado(texto, lineas), _items(lineas), _totales(lineas)


def parece_comprobante(encabezado: dict, totales: dict) -> bool:
    return bool(totales.get("total") is not None or encabezado.get("numero") or encabezado.get("emisor_cuit"))


def _cierra(t: dict[str, float | None]) -> bool:
    if t.get("total") is None:
        return False
    suma = sum(t.get(k) or 0 for k in TOTALES if k != "total")
    return abs(suma - t["total"]) <= TOLERANCIA


def _combinar_totales(lecturas: list[dict[str, float | None]]) -> dict[str, float | None]:
    """Por cada importe, el más votado; si así no cierra, la combinación de
    valores leídos que sí cierra (la que más votos junta)."""
    votos = {k: Counter(l[k] for l in lecturas if l.get(k) is not None) for k in TOTALES}
    elegido = {k: (votos[k].most_common(1)[0][0] if votos[k] else None) for k in TOTALES}
    if _cierra(elegido):
        return elegido
    opciones = [list(votos[k]) or [None] for k in TOTALES]
    mejor, mejor_votos = None, -1
    for combo in itertools.islice(itertools.product(*opciones), 5000):
        t = dict(zip(TOTALES, combo))
        if _cierra(t):
            n = sum(votos[k][v] for k, v in t.items() if v is not None)
            if n > mejor_votos:
                mejor, mejor_votos = t, n
    return mejor or elegido


def _combinar(pasadas: list[str]) -> tuple[str, dict[str, str], list[Item], dict[str, float | None], dict[str, list[str]]]:
    leidas = [comprobante_de_texto(t) for t in pasadas]
    totales = _combinar_totales([l[2] for l in leidas])
    netos = {l[2]["neto_gravado"] for l in leidas if l[2].get("neto_gravado") is not None}
    sumas = [sum(x.importe or 0 for x in l[1]) for l in leidas if l[1]]
    if not _cierra(totales) and len(netos) > 1 and sumas:
        # Sin cuentas que cierren, el neto leído más parecido a lo que suma el detalle
        # («3.974,75» / «83.974,75» con ítems que suman 83.954,68: el segundo).
        totales["neto_gravado"] = min(netos, key=lambda n: min(abs(n - s) for s in sumas))
    encabezado: dict[str, str] = {}
    dudas: dict[str, list[str]] = {}
    for campo in ETIQUETAS_ENCABEZADO:
        valores = [l[0][campo] for l in leidas if l[0].get(campo)]
        if not valores:
            continue
        if campo.endswith("_cuit"):
            # Primero el que tiene el dígito verificador bien.
            validos = [v for v in valores if cuit_valido(v)]
            encabezado[campo] = Counter(validos or valores).most_common(1)[0][0]
        else:
            encabezado[campo] = Counter(valores).most_common(1)[0][0]
        if len(set(valores)) > 1:
            dudas[campo] = sorted(set(valores))
    for campo in TOTALES:
        valores = {l[2][campo] for l in leidas if l[2].get(campo) is not None}
        if len(valores) > 1:
            dudas[campo] = [_fmt(v) for v in sorted(valores)]
    # El detalle de la pasada que mejor suma el neto (o la que más ítems leyó).
    neto = totales.get("neto_gravado")

    def puntaje(i: int) -> tuple:
        items = leidas[i][1]
        suma = sum(x.importe or 0 for x in items)
        return (abs(suma - neto) if neto is not None and items else float("inf"), -len(items))

    mejor = min(range(len(leidas)), key=puntaje)
    return pasadas[mejor], encabezado, leidas[mejor][1], totales, dudas


def _desde_texto(lectura: Lectura, pasadas: list[str], pdf_digital: bool = False) -> Lectura:
    """`pdf_digital`: el texto de un PDF ya ordenado por coordenadas (ver texto_pdf.py):
    el detalle se lee por columnas y el IVA y los tributos renglón por renglón."""
    texto, encabezado, items, totales, dudas = _combinar(pasadas)
    lectura.texto = texto
    if parece_comprobante(encabezado, totales):
        lectura.tipo = "comprobante"
        lectura.encabezado, lectura.items, lectura.dudas = encabezado, items, dudas
        lectura.totales = {k: totales.get(k) for k in TOTALES}
        if pdf_digital:
            _completar_pdf(lectura, texto)
    else:
        lectura.tipo = "tabla"
        lectura.hojas = [hoja_de_texto(texto)]
    return lectura


def _completar_pdf(lectura: Lectura, texto: str) -> None:
    """Lo que un PDF digital permite leer exacto: el detalle por columnas, el IVA de
    cada alícuota (con el neto desdoblado si hay varias), cada tributo y el CAE."""
    lineas = [l for l in texto.splitlines() if l.strip()]
    if (items := items_pdf(lineas)) or not lectura.items:
        lectura.items = items
    t = lectura.totales
    if filas := desdoblar_neto(t.get("neto_gravado"), alicuotas_de_texto(lineas)):
        lectura.iva_alicuotas = filas
        t["iva"] = round(sum(f.importe or 0 for f in filas), 2)
    if tributos := tributos_de_texto(lineas):
        lectura.tributos = tributos
    _alicuota_de_items(lectura.items, lectura.iva_alicuotas)
    if cae := _encabezado(texto, lineas).get("cae"):
        lectura.encabezado["cae"] = cae


def hoja_de_texto(texto: str, nombre: str = "Texto") -> Hoja:
    """Cada línea una fila; las columnas, lo separado por 2+ espacios o tabs."""
    filas = []
    for linea in texto.splitlines():
        if not linea.strip():
            continue
        filas.append([_celda(c) for c in re.split(r"\t|\s{2,}", linea.strip())])
    return Hoja(nombre=nombre, filas=filas[:MAX_FILAS])


def _numero(v) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return importe(v)


def _entero(v) -> int | None:
    digitos = re.sub(r"\D", "", str(v if v is not None else ""))
    return int(digitos) if digitos else None


def _codigo_de_tipo(valor) -> int | None:
    """«81 - Tique Factura A», 81 o «Tique Factura A» → 81."""
    if isinstance(valor, (int, float)) and not isinstance(valor, bool):
        return int(valor)
    texto = str(valor or "").strip()
    if m := re.match(r"\D{0,3}(\d{1,3})\b", texto):
        return int(m.group(1))
    if codigo := tipo_del_texto(texto):
        return codigo
    if m := re.search(r"t\w?que\s+factura\W+([abc])\b", norm(texto)):
        return {"a": 81, "b": 82, "c": 111}[m.group(1)]
    return None


def _primero(d: dict, *claves):
    """El primer valor presente entre las claves (el esquema nuevo y el viejo)."""
    for k in claves:
        if d.get(k) not in (None, ""):
            return d[k]
    return None


def _desde_json(lectura: Lectura, datos: dict, metodo: Literal["ia", "ocr"]) -> Lectura:
    """El JSON fiscal (gemini.PROMPT; PaddleOCR y Tesseract arman el mismo, ver
    tesseract.json_de_texto) a una Lectura: así todas pasan por las mismas verificaciones."""
    lectura.metodo = metodo
    validaciones = datos.get("validaciones") if isinstance(datos.get("validaciones"), dict) else {}
    lectura.motor = str(validaciones.get("motor_utilizado") or ("gemini" if metodo == "ia" else "tesseract_local"))[:40]
    lectura.texto = str(datos.get("texto") or "")[:400_000]
    if isinstance(datos.get("dudas"), dict):
        lectura.dudas = {str(k): [str(x) for x in v][:5] for k, v in datos["dudas"].items() if isinstance(v, list)}
    if str(datos.get("tipo") or "").lower() == "tabla" or not isinstance(datos.get("encabezado"), dict):
        filas = [[_celda(c) for c in f] for f in (datos.get("filas") or []) if isinstance(f, list)]
        lectura.tipo = "tabla"
        lectura.hojas = [Hoja(nombre="Imagen", filas=filas[:MAX_FILAS])] if filas else [hoja_de_texto(lectura.texto)]
        return lectura

    g = datos.get("encabezado") or {}
    e: dict[str, str] = {}
    for rol in ("emisor", "receptor"):
        if nombre := str(_primero(g, f"{rol}_razon_social", rol) or "").strip():
            e[rol] = nombre[:200]
        if cuit := re.sub(r"\D", "", str(g.get(f"{rol}_cuit") or "")):
            # El 0 tachado de las ticketeadoras se lee como 8 (IA y OCR).
            if len(cuit) == 11 and not cuit_valido(cuit) and len(arreglos := cuits_cambiando_0_y_8(cuit)) == 1:
                lectura.avisos.append(
                    f"{ETIQUETAS_ENCABEZADO[rol + '_cuit']}: se leyó {cuit}, que no pasa el dígito verificador; "
                    f"cambiando 0 y 8 da {arreglos[0]}, que sí. Compará con la imagen."
                )
                cuit = arreglos[0]
            e[f"{rol}_cuit"] = cuit
    if (codigo := _codigo_de_tipo(_primero(g, "tipo_comprobante", "tipo_codigo"))) in TIPOS:
        e["tipo"] = nombre_tipo(codigo)
    pv = _entero(_primero(g, "punto_venta", "punto_de_venta"))
    numero = str(_primero(g, "numero_comprobante", "numero") or "")
    if m := re.fullmatch(r"\s*(\d{1,5})\s*-\s*(\d{1,8})\s*", numero):  # «00018-00076897» en un solo campo
        pv, numero = pv or int(m.group(1)), m.group(2)
    if (nro := _entero(numero)) is not None:
        e["numero"] = f"{pv or 0:05d}-{nro:08d}"
    if f := str(g.get("fecha") or "").strip():
        iso = fecha_iso(f)
        e["fecha"] = f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}" if iso else f
    if v := str(_primero(g, "fecha_vencimiento", "vencimiento") or "").strip():
        iso = fecha_iso(v)
        e["vencimiento"] = f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}" if iso else v
    # El CAE no se muestra, pero se guarda: lo pide la importación de Xubio.
    if len(cae := re.sub(r"\D", "", str(_primero(g, "cae", "codigo_autorizacion") or ""))) == 14:
        e["cae"] = cae
    # La actividad impresa (oculta): de ella sale el rubro (ver rubro.py).
    if actividad := str(_primero(g, "emisor_actividad", "actividad") or "").strip():
        e["actividad"] = actividad[:300]
    lectura.tipo = "comprobante"
    lectura.encabezado = e
    lectura.items = [
        Item(
            codigo=str(x.get("codigo") or "")[:40],
            descripcion=str(x.get("descripcion") or "")[:300],
            cantidad=_numero(x.get("cantidad")),
            precio=_numero(_primero(x, "precio_unitario", "precio")),
            alicuota=_numero(_primero(x, "alicuota_iva", "alicuota")),
            importe=_numero(x.get("importe")),
            impuestos_internos=_numero(x.get("impuestos_internos")),
        )
        for x in (datos.get("items") or [])[:2000]
        if isinstance(x, dict)
    ]
    t = datos.get("importes") if isinstance(datos.get("importes"), dict) else datos.get("totales") or {}
    lectura.totales = {k: _numero(t.get(k)) for k in TOTALES}
    lectura.iva_alicuotas = [
        AlicuotaIva(
            alicuota=_numero(x.get("alicuota")),
            base=_numero(_primero(x, "base_imponible", "base")),
            importe=_numero(_primero(x, "importe_iva", "importe")),
        )
        for x in (t.get("desglose_iva") or [])[:20]
        if isinstance(x, dict) and any(x.get(k) not in (None, "", 0) for k in ("base_imponible", "importe_iva", "base", "importe"))
    ]
    lectura.tributos = [_tributo(x) for x in (t.get("desglose_tributos") or [])[:30] if isinstance(x, dict)]
    lectura.tributos = [x for x in lectura.tributos if x.descripcion or x.importe]
    _conceptos_no_gravados(lectura)
    _items_de_combustible(lectura)
    for advertencia in (validaciones.get("advertencias") or [])[:5]:
        if not isinstance(advertencia, str) or not advertencia.strip():
            continue
        # Las advertencias de Gemini no se muestran: lo que no cierra ya lo dicen las cuentas.
        if metodo != "ia" and "cambiando 0 y 8" in advertencia:
            # Lo demás que no cierra ya lo dice la verificación.
            lectura.avisos.append(f"{advertencia.strip()[:300]} Compará con la imagen.")
    return lectura


_NO_GRAVADO = re.compile(r"\bno\s*grav")
_MONTO = r"(\d{1,3}(?:\.\d{3})+,\d{2}|\d+[,.]\d{2})"


def _conceptos_no_gravados(lectura: Lectura) -> None:
    """Los «CONCEPTOS NO GRAVADOS» del pie (en los tiques de combustible, el impuesto a
    los combustibles) son el neto no gravado, no un tributo: la IA a veces los pone en
    otros tributos, y de ahí terminaban como «Percepción IIBB». Se pasan a no gravado."""
    t = lectura.totales
    filas = [x for x in lectura.tributos if _NO_GRAVADO.search(norm(x.descripcion)) and x.importe]
    if filas:
        lectura.tributos = [x for x in lectura.tributos if x not in filas]
        monto = round(sum(x.importe or 0 for x in filas), 2)
        if not t.get("no_gravado"):
            t["no_gravado"] = monto
        if (otros := t.get("otros_tributos")) and abs(otros - monto) <= TOLERANCIA:
            t["otros_tributos"] = None
        return
    # Sin renglón: el pie del texto dice cuánto es; si ese monto quedó en un total de tributos, se mueve.
    m = re.search(r"conceptos?\s+no\s+gravad\w*\W{0,5}" + _MONTO, norm(lectura.texto or ""))
    monto = importe(m.group(1)) if m else None
    if not monto:
        return
    for campo in ("otros_tributos", "percepcion_iibb", "impuestos_internos"):
        if (v := t.get(campo)) and abs(v - monto) <= TOLERANCIA:
            t[campo] = None
            t["no_gravado"] = t.get("no_gravado") or monto
            lectura.tributos = [x for x in lectura.tributos if not (x.importe and abs(x.importe - monto) <= TOLERANCIA)]
            return


def _items_de_combustible(lectura: Lectura) -> None:
    """Tiques de combustible: «1,0000 x 969519,7500 INFINIA DIESEL» es el ítem (1 por ese
    importe); los renglones de abajo («BI x 1Un 1895,463», «511,495x189 (21,00)») son
    litros y precios informativos. La IA a veces toma litros × precio por litro, que no
    da el importe: si el texto trae «1,0000 x <importe>», el ítem queda 1 × importe."""
    texto = re.sub(r"\s+", " ", lectura.texto or "")
    for it in lectura.items:
        if not it.importe or it.cantidad is None or it.precio is None:
            continue
        if abs(it.cantidad * it.precio - it.importe) <= max(1.0, abs(it.importe) * 0.001):
            continue
        entero, decimales = f"{abs(it.importe):.2f}".split(".")
        if re.search(rf"\b1[,.]0{{2,4}}\s*[xX]\s*{entero}[,.]{decimales}0*\b", texto):
            it.cantidad, it.precio = 1.0, it.importe


def _tributo(x: dict) -> Tributo:
    codigo = str(x.get("codigo") or "").strip()
    descripcion = str(x.get("descripcion") or "").strip()
    # «07 - PERCEPCION IIBB BS AS» todo junto en la descripción.
    if not codigo and (m := re.match(r"^(\d{1,3})\s*[-–]\s*(.+)$", descripcion)):
        codigo, descripcion = m.group(1), m.group(2).strip()
    monto = _numero(x.get("importe"))
    base = _numero(_primero(x, "base_imponible", "base")) or None  # 0: no figuraba
    if base is None and monto:
        base = _base_por_alicuota(monto, _numero(x.get("alicuota")))
    return Tributo(codigo=codigo[:10], descripcion=descripcion[:120], base=base, importe=monto)


_ES_IMP_INTERNO = re.compile(r"\bimp(?:uestos?|\.)?\s*int(?:ernos?|\.)?\b")


_ES_PERC_IIBB = re.compile(r"\bperc\w*\.?.*\b(?:i[il1t]bb|ii\.?\s*bb|ing(?:resos)?\.?\s*brutos|arba)\b")


_OTRA_JURISDICCION = re.compile(r"\b(?:caba|ciudad|agip|capital)\b")


def grupo_tributo(x: Tributo) -> str:
    """A qué total va una fila de otros tributos: «impuestos_internos», «percepcion_iibb»
    (Bs. As.) u «otros_tributos» (el resto)."""
    d = norm(f"{x.descripcion}")
    if _ES_IMP_INTERNO.search(d):
        return "impuestos_internos"
    # Una percepción de IIBB con provincia (normalizada o no): Bs. As. va a su total,
    # las demás jurisdicciones a otros tributos.
    if es_iibb(x.descripcion) and (p := provincia(x.descripcion)):
        return "percepcion_iibb" if p == PERCEPCION_BUENOS_AIRES else "otros_tributos"
    if _ES_PERC_IIBB.search(d) and not _OTRA_JURISDICCION.search(d):
        return "percepcion_iibb"
    return "otros_tributos"


def totales_efectivos(lectura: Lectura) -> dict[str, float | None]:
    """Los totales con el IVA igual a la suma de sus filas y, si hay filas de otros
    tributos, cada fila sumada una sola vez en su total (impuestos internos,
    percepción IIBB Bs. As. u otros tributos): así no se cuentan dos veces."""
    t = dict(lectura.totales)
    if lectura.iva_alicuotas:
        t["iva"] = round(sum(x.importe or 0 for x in lectura.iva_alicuotas), 2)
    if lectura.tributos:
        grupos: dict[str, float] = {}
        for x in lectura.tributos:
            g = grupo_tributo(x)
            grupos[g] = round(grupos.get(g, 0) + (x.importe or 0), 2)
        # Con renglones, los renglones mandan: un tributo borrado deja de sumar.
        for g in GRUPOS_TRIBUTO:
            t[g] = grupos.get(g) or None
    return t


GRUPOS_TRIBUTO = ("impuestos_internos", "percepcion_iibb", "otros_tributos")


def normalizar_tributos(lectura: Lectura, catalogo: list[str] | None = None) -> None:
    """Cada renglón de tributos pasa al concepto de Xubio apenas se lee («Bs As - 4%
    Part.» -> «Ingresos Brutos Buenos Aires (Percepción)», o el nombre literal del
    `catalogo` del cliente si se conoce); el texto de la factura queda en
    `descripcion_original`. Lo que no se reconoce queda como vino: la pantalla lo marca
    y no deja exportarlo hasta elegir un concepto válido."""
    for x in lectura.tributos:
        if (concepto := resolver_tributo_xubio(x.descripcion, catalogo)) and concepto != x.descripcion:
            x.descripcion_original = x.descripcion_original or x.descripcion
            x.descripcion = concepto
        _corregir_base(x)


def _corregir_base(x: Tributo) -> None:
    """Base 0 es que no figuraba. Una «base» menor que el importe y de hasta 100 es la
    alícuota leída en su lugar (la factura de ARCA trae «Alíc. %», no la base): de ahí
    sale la base."""
    if not x.base:
        x.base = None
    elif x.importe and x.base < x.importe and x.base <= 100:
        x.base = _base_por_alicuota(x.importe, x.base)


def _tributos_sueltos_a_renglones(lectura: Lectura) -> None:
    """Si vinieron renglones de tributos y además un total suelto de un grupo sin
    renglón (p. ej. impuestos internos leídos aparte), ese total pasa a ser un
    renglón: así los renglones tienen todo y nada se pierde ni se cuenta dos veces."""
    if not lectura.tributos:
        return
    grupos = {grupo_tributo(x) for x in lectura.tributos}
    # «Otros tributos» suelto no: casi siempre es «Importe total otros tributos», la
    # suma de los renglones (y si el OCR lo leyó mal, inventaría un tributo).
    for g in ("impuestos_internos", "percepcion_iibb"):
        suelto = lectura.totales.get(g)
        if not suelto or g in grupos:
            continue
        lectura.tributos.append(Tributo(descripcion=ETIQUETAS_TOTALES[g], importe=suelto))


def completar_desglose(lectura: Lectura) -> Lectura:
    """Sin desglose (OCR, PDF): una fila con el IVA leído, en la alícuota que da
    con el neto si da alguna. Con desglose, el IVA total es la suma de las filas."""
    if lectura.tipo != "comprobante":
        return lectura
    _tributos_sueltos_a_renglones(lectura)
    lectura.totales = t = totales_efectivos(lectura)
    if not lectura.iva_alicuotas and t.get("iva"):
        neto = t.get("neto_gravado")
        lectura.iva_alicuotas = [AlicuotaIva(alicuota=_alicuota_de(neto or 0, t["iva"]), base=neto, importe=t["iva"])]
    return lectura


Modo = Literal["auto", "gemini", "paddle", "tesseract"]


MOTORES: dict[str, Modo] = {
    "auto": "auto",
    "gemini": "gemini", "gemini_only": "gemini", "ia": "gemini",
    "paddle": "paddle", "paddleocr": "paddle",
    "tesseract": "tesseract", "tesseract_only": "tesseract",
}


def _aplicar_qr(lectura: Lectura, qr: dict) -> Lectura:
    """Los datos del QR de ARCA son exactos: mandan sobre lo leído."""
    from ..modelo import fecha as fecha_iso_qr

    del_qr: dict[str, str] = {}
    if c := re.sub(r"\D", "", str(qr.get("cuit") or "")):
        del_qr["emisor_cuit"] = c
    if iso := fecha_iso_qr(qr.get("fecha")):
        del_qr["fecha"] = f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}"
    if (codigo := _entero(qr.get("tipoCmp"))) in TIPOS:
        del_qr["tipo"] = nombre_tipo(codigo)
    if (nro := _entero(qr.get("nroCmp"))) is not None:
        del_qr["numero"] = f"{_entero(qr.get('ptoVta')) or 0:05d}-{nro:08d}"
    if _entero(qr.get("tipoDocRec")) == 80 and (rec := re.sub(r"\D", "", str(qr.get("nroDocRec") or ""))):
        del_qr["receptor_cuit"] = rec
    # El CAE no se muestra, pero se guarda (lo pide la importación de Xubio).
    if len(cae := re.sub(r"\D", "", str(qr.get("codAut") or ""))) == 14:
        lectura.encabezado["cae"] = cae
    total = _numero(qr.get("importe"))
    if lectura.tipo != "comprobante":
        lectura.tipo, lectura.hojas = "comprobante", []
        lectura.totales = {k: None for k in TOTALES}
    cambios = []
    for campo, valor in del_qr.items():
        leido = lectura.encabezado.get(campo)
        if leido and leido != valor:
            cambios.append(f"{ETIQUETAS_ENCABEZADO[campo]} {leido} → {valor}")
        lectura.encabezado[campo] = valor
        lectura.dudas.pop(campo, None)
    if total is not None:
        leido = lectura.totales.get("total")
        if leido is not None and abs(leido - total) > TOLERANCIA:
            cambios.append(f"Total {_fmt(leido)} → {_fmt(total)}")
        lectura.totales["total"] = total
        lectura.dudas.pop("total", None)
    lectura.motor = f"qr+{lectura.motor}" if lectura.motor else "qr"
    aviso = "Se leyó el QR de ARCA: CUIT del emisor, fecha, tipo, número y total salen de ahí (son exactos)."
    if cambios:
        aviso += " Corrigió lo leído: " + "; ".join(cambios) + "."
    lectura.avisos.append(aviso)
    return lectura


# Palabras de comercios (comida, bebidas, combustible, limpieza, servicios) para corregir
# lo que el OCR lee mal («NWINERAL» -> «MINERAL», «VATER» -> «WATER»).
_VOCABULARIO = set(["agua", "mineral", "gasificada", "saborizada", "water", "smart", "sprite", "fanta", "pepsi", "coca", "cola", "schweppes", "tonica", "soda", "gaseosa", "levite", "villavicencio", "cerveza", "quilmes", "stella", "artois", "corona", "heineken", "patagonia", "brahma", "vino", "tinto", "blanco", "rosado", "malbec", "cabernet", "syrah", "chardonnay", "espumante", "jugo", "naranja", "limon", "pomelo", "manzana", "durazno", "licuado", "limonada", "cafe", "cortado", "lagrima", "capuchino", "americano", "expreso", "te", "leche", "chocolate", "medialuna", "medialunas", "tostado", "tostados", "sandwich", "sandwiches", "jamon", "queso", "crudo", "cocido", "pollo", "carne", "vacio", "entrana", "bife", "chorizo", "morcilla", "asado", "matambre", "milanesa", "napolitana", "suprema", "salmon", "merluza", "pescado", "langostinos", "rabas", "papas", "papa", "fritas", "pure", "boniato", "batata", "calabaza", "zapallo", "ensalada", "mixta", "verde", "rucula", "tomate", "lechuga", "cebolla", "huevo", "huevos", "hamburguesa", "hamburguesas", "doble", "triple", "simple", "cheddar", "bacon", "panceta", "pan", "porcion", "porciones", "guarnicion", "postre", "helado", "flan", "tiramisu", "brownie", "torta", "empanada", "empanadas", "pizza", "muzzarella", "fugazzeta", "coleslaw", "salsa", "criolla", "chimichurri", "provoleta", "parrillada", "menu", "ejecutivo", "almuerzo", "cena", "desayuno", "merienda", "cubierto", "propina", "nafta", "super", "premium", "infinia", "gasoil", "diesel", "euro", "lubricante", "aceite", "filtro", "lavado", "lavandina", "detergente", "jabon", "liquido", "polvo", "papel", "higienico", "rollo", "cocina", "servilletas", "trapo", "rejilla", "escoba", "esponja", "desinfectante", "limpiador", "servicio", "servicios", "honorarios", "abono", "mensual", "alquiler", "expensas", "mantenimiento", "asesoramiento", "contable", "consultoria", "estudio", "acceso", "internet", "telefonia", "hosting", "licencia", "flete", "envio"])


_CONFUSIONES_LETRAS = (("NW", "M"), ("RN", "M"), ("VV", "W"), ("V", "W"), ("W", "V"), ("0", "O"), ("1", "I"), ("5", "S"), ("8", "B"))


def _corregir_palabra(palabra: str) -> str:
    base = norm(palabra)
    if len(base) < 4 or base in _VOCABULARIO or not re.search(r"[a-z]", base):
        return palabra
    candidatas = {base}
    for mal, bien in _CONFUSIONES_LETRAS:
        candidatas.add(norm(palabra.upper().replace(mal, bien)))
    mejor, puntaje = "", 0.0
    for c in candidatas:
        if c in _VOCABULARIO:
            mejor, puntaje = c, 1.0
            break
        # Parecida y con la misma primera letra (si no, «ACONT» terminaba en «BACON»).
        for m in difflib.get_close_matches(c, [v for v in _VOCABULARIO if v[0] == c[0]], n=1, cutoff=0.8):
            # Una es la otra con algo más al final («contables» / «contable», «servicio» /
            # «servicios»): es la misma palabra en plural o singular, no algo mal leído.
            if c.startswith(m) or m.startswith(c):
                continue
            p = difflib.SequenceMatcher(None, c, m).ratio()
            if p > puntaje:
                mejor, puntaje = m, p
    if not mejor or mejor == base:
        return palabra
    if palabra.isupper():
        return mejor.upper()
    return mejor.capitalize() if palabra[:1].isupper() else mejor


def corregir_descripcion(texto: str) -> str:
    """La descripción con las palabras mal leídas corregidas y las unidades arregladas
    («591NL» -> «591ML», «500 6R» -> «500 GR»)."""
    t = re.sub(r"(\d)\s*[NnHh][Ll]\b", lambda m: m.group(1) + ("ML" if m.group(0)[-1].isupper() else "ml"), texto)
    t = re.sub(r"(\d)\s*6[Rr]\b", r"\1GR", t)
    t = re.sub(r"(\d)\s*[Kk]6\b", r"\1KG", t)
    return re.sub(r"[A-Za-zÁÉÍÓÚÑáéíóúñ0-9]+", lambda m: _corregir_palabra(m.group(0)), t)


def corregir_descripciones(items: list[Item]) -> int:
    """Autocorrige cada ítem y guarda lo que decía en «leido». Devuelve cuántos cambió."""
    cambiados = 0
    for item in items:
        if item.leido:
            continue
        nueva = corregir_descripcion(item.descripcion)
        if nueva != item.descripcion:
            item.leido, item.descripcion = item.descripcion, nueva
            cambiados += 1
    return cambiados


def _tolerancia_items(n: int) -> float:
    return max(TOLERANCIA, 0.01 * n / 2)


def corregir_importes_items(items: list[Item], t: dict[str, float | None]) -> int:
    """Si el detalle no suma el neto (o el total), busca UN importe mal leído que lo
    arregle: el de un ítem igual a otro (misma cantidad, precio y alícuota) o un dígito
    que el lector confunde (3 y 9, 6 y 8…). Si hay una sola explicación, lo corrige y
    guarda lo leído en «importe_leido». Devuelve cuántos cambió (0 o 1)."""
    if len(items) < 2 or any(i.importe is None for i in items):
        return 0
    suma = round(sum(i.importe for i in items), 2)
    tol = _tolerancia_items(len(items))
    objetivos = [t.get(k) for k in ("neto_gravado", "total") if t.get(k) is not None]
    if not objetivos or any(abs(o - suma) <= tol for o in objetivos):
        return 0
    candidatos: dict[tuple[int, float], tuple[int, float]] = {}  # (ítem, valor) -> (prioridad, diferencia)
    for n, a in enumerate(items):
        gemelos = [b.importe for m, b in enumerate(items) if m != n and a.precio
                   and (a.cantidad, a.precio, a.alicuota) == (b.cantidad, b.precio, b.alicuota)
                   and b.importe != a.importe and abs(b.importe - a.importe) < 0.02 * max(a.importe, b.importe)]
        opciones = [(0, g) for g in gemelos] + [(1, v) for v in _variantes_importe(a.importe) if v > 0 and v != a.importe]
        for prioridad, valor in opciones:
            nueva = round(suma - a.importe + valor, 2)
            dif = min(abs(o - nueva) for o in objetivos)
            if dif <= tol:
                previo = candidatos.get((n, valor))
                if previo is None or (prioridad, dif) < previo:
                    candidatos[(n, valor)] = (prioridad, dif)
    if not candidatos:
        return 0
    orden = sorted(candidatos.items(), key=lambda x: x[1])
    mejor = orden[0]
    # Dos arreglos igual de buenos en ítems distintos: no se adivina.
    if len(orden) > 1 and orden[1][1] == mejor[1] and orden[1][0][0] != mejor[0][0]:
        return 0
    (n, valor), _ = mejor
    items[n].importe_leido, items[n].importe = items[n].importe, valor
    return 1


def sugerir_productos(items: list[Item], rubro: str = "") -> None:
    """El producto/servicio de cada ítem es el rubro del emisor (la actividad impresa
    en la factura, en pocas palabras: ver rubro.py). Sin rubro, queda vacío para
    elegirlo en pantalla."""
    for item in items:
        item.producto = rubro[:60]


def _celda(v):
    """Números y fechas como tales; lo demás, texto."""
    if v is None:
        return None
    if isinstance(v, float) and v != v:
        return None
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, (datetime, date)):
        return v.strftime("%d/%m/%Y")
    t = str(v).strip()
    if not t:
        return None
    # Ceros a la izquierda (CUIT, punto de venta) y números largos quedan como texto.
    if re.fullmatch(r"-?\$?\s*\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?|-?\d+(?:[.,]\d+)?", t) and not re.fullmatch(r"0\d+", t) and len(re.sub(r"\D", "", t)) <= 15:
        n = importe(t)
        if n is not None:
            return int(n) if n.is_integer() and not re.search(r"[.,]\d{1,2}$", t) else n
    return t


# Dígitos que el OCR confunde entre sí.
_CONFUSIONES = {"0": "689", "1": "74", "2": "7", "3": "985", "4": "1", "5": "63", "6": "058", "7": "12", "8": "3069", "9": "38"}


def _fmt(v: float | None) -> str:
    if v is None:
        return ""
    return f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _variantes(texto: str) -> list[tuple[int, str]]:
    """(posición, texto) con un dígito cambiado por otro que el OCR confunde."""
    salida = []
    for i, d in enumerate(texto):
        for r in _CONFUSIONES.get(d, ""):
            salida.append((i, texto[:i] + r + texto[i + 1 :]))
    return salida


def cuits_cambiando_0_y_8(cuit: str) -> list[str]:
    """CUIT válidos que salen de cambiar 0 por 8 y 8 por 0 (en las ticketeadoras el
    cero va tachado y en una foto borrosa parece un ocho). Los de menos cambios."""
    posiciones = [i for i, d in enumerate(cuit) if d in "08"]
    for cuantos in range(1, len(posiciones) + 1):
        validos = []
        for cambiar in itertools.combinations(posiciones, cuantos):
            c = "".join(("8" if d == "0" else "0") if i in cambiar else d for i, d in enumerate(cuit))
            if cuit_valido(c):
                validos.append(c)
        if validos:
            return validos
    return []


def _alicuota_de(neto: float, iva: float) -> float | None:
    if not neto:
        return None
    for a in ALICUOTAS:
        if abs(neto * a / 100 - iva) <= max(0.05, abs(iva) * 0.0005):
            return a
    return None


def _variantes_importe(v: float) -> list[float]:
    texto = f"{v:.2f}"
    return [float(x) for _, x in _variantes(texto)]


def _fmt_alicuota(a: float | None) -> str:
    return "" if a is None else f"{a:g}".replace(".", ",") + "%"


# --- Autocorrecciones que se avisan (quedan en «corregidos») ---------------------------

_BASURA_NOMBRE = re.compile(r"[$#@*|~^_=+<>{}\[\]\/%!?¡¿;:]")
_SOCIEDAD = re.compile(r"\b(S\.?\s?A\.?(\s?U\.?)?|S\.?\s?R\.?\s?L\.?|S\.?\s?A\.?\s?S\.?|S\.?\s?C\.?\s?A\.?|S\.?\s?H\.?)\s*$", re.IGNORECASE)
_MENCIONA_IIBB = re.compile(r"\b(?:iibb|ii\.?\s*bb|ing(?:resos)?\.?\s*brutos|arba)\b", re.IGNORECASE)


def _esqueleto(nombre: str) -> str:
    """Las letras del nombre sin sociedad ni basura («FOC FUELS MARKETING»)."""
    sin = _SOCIEDAD.sub("", _BASURA_NOMBRE.sub(" ", nombre))
    return re.sub(r"[^A-Z0-9]", "", sin.upper())


def completar_tributos(lectura: Lectura) -> None:
    """Si el total no cierra y hay un solo tributo leído (percepción u otros), ese tributo
    es lo que falta para el total (6.709,98 leído -> 6.717,98). Si la factura nombra
    Ingresos Brutos y solo se leyó «Otros tributos», es la percepción IIBB. Con los
    tributos renglón por renglón, lo mismo con el único renglón."""
    if lectura.tributos:
        if len(lectura.tributos) != 1 or lectura.tributos[0].importe is None:
            return
        t = totales_efectivos(lectura)
        fila = lectura.tributos[0]
        campo = grupo_tributo(fila)
        if t.get("total") is None or _cierra(t):
            return
        resto = round(t["total"] - sum(t.get(k) or 0 for k in TOTALES if k not in ("total", campo)), 2)
        if resto > 0 and abs(resto - fila.importe) <= 0.1 * resto:
            lectura.corregidos[campo] = _fmt(fila.importe)
            fila.importe = resto
            lectura.totales[campo] = resto
        return
    t = lectura.totales
    antes = {k: t.get(k) for k in ("percepcion_iibb", "otros_tributos")}
    iibb, otros = t.get("percepcion_iibb") or 0, t.get("otros_tributos") or 0
    if otros and not iibb and _MENCIONA_IIBB.search(lectura.texto or "") \
            and not re.search(r"\b(caba|agip|ciudad\s+aut)", lectura.texto or "", re.IGNORECASE):
        t["percepcion_iibb"], t["otros_tributos"] = otros, 0.0
        iibb, otros = otros, 0
    if t.get("total") is not None and not _cierra(t) and bool(iibb) != bool(otros):
        campo = "percepcion_iibb" if iibb else "otros_tributos"
        resto = round(t["total"] - sum(t.get(k) or 0 for k in TOTALES if k not in ("total", campo)), 2)
        if resto > 0 and abs(resto - t[campo]) <= 0.1 * resto:
            t[campo] = resto
    for campo, valor in antes.items():
        if valor and t.get(campo) != valor:
            lectura.corregidos[campo] = _fmt(valor)
    if antes["otros_tributos"] and not antes["percepcion_iibb"] and t.get("percepcion_iibb"):
        lectura.corregidos.pop("otros_tributos", None)
        lectura.corregidos["percepcion_iibb"] = "Otros tributos " + _fmt(antes["otros_tributos"])


def limpiar_nombres(lectura: Lectura) -> None:
    """Emisor y receptor que cada pasada leyó distinto solo por caracteres sueltos
    («FOC FUELS MARKETING $» / «… SA»): se queda con el más limpio (sin símbolos y con
    la sociedad), saca la duda y guarda lo leído en «corregidos»."""
    for campo in ("emisor", "receptor"):
        valores = lectura.dudas.get(campo)
        if not valores or len(valores) < 2:
            continue
        base = _esqueleto(valores[0])
        if not base or any(difflib.SequenceMatcher(None, base, _esqueleto(v)).ratio() < 0.85 for v in valores[1:]):
            continue
        limpio = min(valores, key=lambda v: (len(_BASURA_NOMBRE.findall(v)), not _SOCIEDAD.search(v), -len(v)))
        leido = lectura.encabezado.get(campo, "")
        if leido == limpio:
            leido = next(v for v in valores if v != limpio)
        lectura.encabezado[campo] = limpio
        lectura.corregidos[campo] = leido
        del lectura.dudas[campo]


def _cantidad(c: float | None) -> str:
    c = 1 if c is None else c
    return str(int(c)) if float(c).is_integer() else f"{c:.3f}".rstrip("0").replace(".", ",")


def agrupar_items(items: list[Item]) -> list[tuple[float | None, float, str]]:
    """Por alícuota: (alícuota, suma de los importes netos, «1x AGUA…; 2x ENTRAÑA»), con
    las cantidades leídas. El IVA de cada alícuota queda igual."""
    grupos: dict[float | None, tuple[float, list[str]]] = {}
    for it in items:
        suma, detalle = grupos.get(it.alicuota, (0.0, []))
        detalle.append(f"{_cantidad(it.cantidad)}x {it.descripcion.strip() or 'Sin descripción'}")
        grupos[it.alicuota] = (round(suma + (it.importe or 0), 2), detalle)
    return [(a, suma, "; ".join(d)) for a, (suma, d) in grupos.items()]
