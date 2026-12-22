"""El rubro del emisor: la actividad fiscal (nomenclador ARCA) que figura en el
comprobante, traducida por Gemini a una etiqueta comercial corta («Venta de
equipamiento informático y periféricos»).

La actividad sale de lo que leyó Gemini de la imagen («emisor_actividad») o, en un
PDF con texto o una foto leída con OCR, del renglón «Actividad: …» o de un código de
6 dígitos con su descripción. Si no figura, o no hay clave de Gemini, el rubro queda
vacío: no se inventa.
"""

from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

# Lo que tarda como mucho cada modelo en contestar (es un pedido de texto, corto).
ESPERA_S = 15

PROMPT = """Eres un clasificador comercial B2B en Argentina. Tu única tarea es traducir la descripción de una actividad fiscal (nomenclador ARCA/AFIP) en una etiqueta comercial corta de 4 a 8 palabras que resuma el producto o servicio principal que ofrece la empresa.

Reglas estrictas:
1. Usa la estructura: [Verbo o sustantivo comercial] + [Categoría del producto o servicio].
2. Elimina términos burocráticos como "n.c.p.", "al por menor", "al por mayor", "suministros de", "servicios relacionados con" o códigos numéricos.
3. Si hay más de una actividad, prioriza la más específica o comercialmente relevante.
4. Responde ÚNICAMENTE con la etiqueta final, sin puntos finales, sin comillas, sin explicaciones ni texto adicional.

Ejemplos:
- Entrada: "474010 - Venta al por menor de equipos y periféricos de informática y comunicaciones"
- Salida: Venta de equipamiento informático y periféricos

- Entrada: "620100 - Servicios de consultores en informática y suministros de programas de informática"
- Salida: Desarrollo de software y consultoría IT

- Entrada: "492290 - Transporte automotor de cargas n.c.p."
- Salida: Transporte y logística de cargas

- Entrada: "692000 - Servicios de contabilidad, auditoría y asesoría fiscal"
- Salida: Servicios contables y asesoría fiscal

Actividad fiscal a clasificar:
{{ACTIVIDAD_EXTRAIDA}}
"""

# «Actividad: Venta al por menor…», «Actividad principal: 474010 - …», «Act.: …».
_RENGLON = re.compile(r"^\s*act(?:ividad(?:es)?(?:\s+principal)?|\.)\s*[:\-]\s*(?P<v>.+?)\s*$", re.IGNORECASE | re.MULTILINE)
# «474010 - Venta al por menor de …» suelto (no «Inicio de actividades: 01/01/2020»).
_CODIGO = re.compile(r"^\s*(?P<v>\d{6}\s*[-–:]\s*[A-Za-zÁÉÍÓÚÑáéíóúñ].{8,}?)\s*$", re.MULTILINE)


def actividad_del_texto(texto: str) -> str:
    """La actividad impresa en el comprobante, o "" si no figura."""
    for patron in (_RENGLON, _CODIGO):
        for m in patron.finditer(texto or ""):
            valor = m.group("v").strip(" .")
            # «Inicio de actividades: 01/01/2020» o un renglón con solo números no es la actividad.
            if re.search(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]{4}", valor) and not re.search(r"\d{2}/\d{2}/\d{2,4}", valor):
                return valor[:300]
    return ""


def _limpiar(respuesta: str) -> str:
    """La primera línea, sin comillas, viñetas, «Salida:» ni punto final."""
    linea = next((l for l in (respuesta or "").splitlines() if l.strip()), "")
    linea = re.sub(r"^\s*(?:[-*•]\s*)?(?:salida\s*:\s*)?", "", linea, flags=re.IGNORECASE)
    return linea.strip().strip("\"'«»“”`").rstrip(".").strip()[:200]


# Pedido → respuesta: solo las que salieron bien (un fallo se vuelve a probar).
_cache: dict[str, str] = {}


def _preguntar(prompt: str) -> str:
    """La primera línea que contesta Gemini (limpia), o "" si no hay clave o no contestó."""
    from .. import gemini

    if prompt in _cache:
        return _cache[prompt]
    if not gemini.disponible():
        return ""
    from google import genai
    from google.genai import errors, types

    cliente = genai.Client(
        api_key=gemini.clave(),
        http_options=types.HttpOptions(timeout=ESPERA_S * 1000, retry_options=types.HttpRetryOptions(attempts=1)),
    )
    for m in gemini._con_cupo(list(dict.fromkeys([gemini.RAPIDO, gemini.modelo(), *gemini.RESPALDOS]))):
        try:
            respuesta = cliente.models.generate_content(
                model=m, contents=[prompt], config=types.GenerateContentConfig(temperature=0, max_output_tokens=64),
            )
        except errors.APIError as exc:
            if exc.code in (401, 403):
                break
            logger.info("Rubro: Gemini %s respondió %s; se prueba el siguiente.", m, exc.code)
            continue
        except Exception as exc:  # sin internet, tiempo agotado…
            logger.info("Rubro: Gemini %s no respondió: %s", m, exc)
            break
        if texto := _limpiar(respuesta.text or ""):
            _cache[prompt] = texto
            return texto
    return ""


def etiqueta(actividad: str) -> str:
    """La actividad fiscal → la etiqueta comercial (4 a 8 palabras). "" si no hay
    clave de Gemini o no contestó: el rubro es un dato de ayuda, no frena la lectura."""
    actividad = (actividad or "").strip()
    return _preguntar(PROMPT.replace("{{ACTIVIDAD_EXTRAIDA}}", actividad))[:60] if actividad else ""


def actividad_deducida(emisor: str, descripciones: list[str]) -> str:
    """Sin actividad impresa (casi todas las facturas electrónicas): lo que se sabe
    del emisor —su razón social y lo que facturó— para que el clasificador la deduzca."""
    detalle = "; ".join(dict.fromkeys(d.strip() for d in descripciones if d and d.strip()))[:600]
    if not detalle and not emisor:
        return ""
    partes = [f"Emisor: {emisor}" if emisor else "", f"Detalle facturado: {detalle}" if detalle else ""]
    return "(La factura no imprime la actividad; deducila de estos datos) " + ". ".join(p for p in partes if p)


def completar_rubro(lectura) -> None:
    """Pone en el encabezado la actividad («actividad», oculta, solo si está impresa)
    y el rubro («rubro»): de la actividad impresa o, si no figura, deducido del
    emisor y del detalle."""
    e = lectura.encabezado
    if e.get("rubro"):
        return
    if actividad := e.get("actividad") or actividad_del_texto(lectura.texto):
        e["actividad"] = actividad
    else:
        actividad = actividad_deducida(e.get("emisor", ""), [i.descripcion for i in lectura.items])
    if rubro := etiqueta(actividad):
        e["rubro"] = rubro


PROMPT_PRODUCTO = """Sos contador en Argentina y cargás comprobantes en Xubio. Elegí, de la lista de productos/servicios de la empresa, el que corresponde a esta factura.

Rubro del proveedor/cliente: {rubro}
Detalle facturado: {detalle}
Alícuotas de IVA del detalle: {alicuotas}

Lista (elegí exactamente uno, copiado tal cual):
{lista}

Reglas:
1. Priorizá lo que se facturó; el rubro sirve para desempatar o cuando el detalle no dice nada.
2. Si la lista tiene variantes por alícuota (21 %, 10,5 %, 27 %, exento), elegí la que coincide con las alícuotas del detalle.
3. Respondé ÚNICAMENTE con el nombre elegido, tal como figura en la lista, sin comillas ni explicaciones."""


def _clave(x: str) -> str:
    import unicodedata

    x = unicodedata.normalize("NFD", x.lower())
    return re.sub(r"\s+", " ", "".join(c for c in x if not unicodedata.combining(c))).strip().rstrip(".").strip()


def elegir_producto(rubro: str, descripciones: list[str], alicuotas: list[float], lista: list[str]) -> str:
    """El producto de `lista` (la de Xubio de la empresa) que corresponde a la
    factura, elegido por Gemini. "" si no hay lista, ni rubro ni detalle, o si
    Gemini contesta algo que no está en la lista."""
    lista = list(dict.fromkeys(p.strip() for p in lista if p and p.strip()))[:400]
    detalle = "; ".join(dict.fromkeys(d.strip() for d in descripciones if d and d.strip()))[:600]
    if not lista or not (rubro or detalle):
        return ""
    tasas = ", ".join(f"{a:g} %" for a in sorted(set(alicuotas))) or "sin dato"
    respuesta = _preguntar(PROMPT_PRODUCTO.format(
        rubro=rubro or "sin dato", detalle=detalle or "sin dato", alicuotas=tasas, lista="\n".join(f"- {p}" for p in lista),
    ))
    por_clave = {_clave(p): p for p in lista}
    return por_clave.get(_clave(respuesta), "")
