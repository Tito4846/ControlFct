"""Por dónde va cada comprobante: la API de Xubio o, si ella no lo acepta, el bot.

Se decide antes de mandar nada. Un dato mal (sin fecha, sin importes) no es una
excepción: ese comprobante no va por ningún lado y se dice por qué.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..core import config
from ..extraccion.conversor.tipos_xubio import OTROS, TIQUE
from .lectura import TIPOS_API, Comprobante, dato_malo

API, BOT = "api", "bot"


@dataclass(frozen=True)
class Ruta:
    carril: str
    motivo: str = ""  # por qué va por el bot


def clasificar(c: Comprobante, operacion: str) -> Ruta:
    """El carril del comprobante. Si le falta un dato, queda dicho en ``c.problema``."""
    if c.problema:
        return Ruta(API)
    if c.moneda:
        ruta = Ruta(BOT, f"está en moneda extranjera ({c.moneda}) y la API de Xubio no deja elegir la moneda")
    elif c.limite:
        ruta = Ruta(BOT, c.limite)
    elif c.tipo == TIQUE:
        ruta = Ruta(API) if config.SOPORTA_TIQUES_API else Ruta(BOT, "la API de Xubio no carga tiques")
    elif c.tipo in TIPOS_API or (c.tipo == OTROS and operacion == "Compras"):
        ruta = Ruta(API)
    else:
        ruta = Ruta(BOT, f"la API de Xubio no carga «{c.tipo or 'ese tipo'}» en {operacion}")
    # Lo que va por el bot lo termina de validar Xubio: solo hace falta la fecha para buscarlo.
    c.problema = dato_malo(c, completo=ruta.carril == API)
    return ruta


# Cómo se reconoce, en un rechazo de la API, que no soporta eso (y no que el dato esté mal).
# Ante la duda es un error: por el bot fallaría igual.
_NO_SOPORTADO = re.compile(
    r"no (?:est[aá] )?soportad[oa]|no soporta\b|not (?:supported|implemented)|unsupported"
    r"|no (?:est[aá] )?disponible (?:en|por|para|desde) la api|tipo de comprobante no (?:permitid|admitid|soportad)",
    re.IGNORECASE,
)


def es_limitacion(status: int, mensaje: str) -> bool:
    return status in (405, 501) or bool(_NO_SOPORTADO.search(mensaje))
