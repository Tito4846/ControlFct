"""Errores técnicos de los bots, en palabras de quien usa la app.

Playwright tira mensajes como «Page.click: Target page, context or browser has
been closed», que llegaban tal cual a la pantalla del empleado. Acá se traducen a
qué pasó y qué hacer. El mensaje original sigue en el registro del control, como
«Detalle técnico».

Un mensaje que ya está en castellano (los que arman los bots) vuelve igual.
"""

from __future__ import annotations

import re
import socket
from collections.abc import Callable

# Causas de red: ante una de estas se prueba si la PC tiene internet (`hay_internet`)
# para decir si el problema es la conexión de la PC o el portal.
CAUSAS_DE_RED = frozenset({"sin_internet", "dns", "conexion"})


def _titulo(sitio: str) -> str:
    return sitio[:1].upper() + sitio[1:]


# (clave, textos que la delatan, mensaje). El orden importa: gana la primera.
_CAUSAS: tuple[tuple[str, tuple[str, ...], Callable[[str], str]], ...] = (
    (
        "ventana_cerrada",
        (
            "target page, context or browser has been closed",
            "browser has been closed",
            "target closed",
            "browser closed",
            "connection closed",
        ),
        lambda s: (
            "Se cerró la ventana de Chrome del bot antes de terminar "
            "(la cerraron a mano o Chrome se cortó). Volvé a correr el control."
        ),
    ),
    (
        "chrome_colgado",
        ("page crashed", "target crashed", "renderer process", "crashpad"),
        lambda s: (
            "Chrome se colgó mientras el bot trabajaba en "
            f"{s} (suele ser falta de memoria en la PC). Cerrá programas que no uses "
            "y volvé a correr el control."
        ),
    ),
    (
        "sin_internet",
        (
            "net::err_internet_disconnected",
            "net::err_network_changed",
            "net::err_network_io_suspended",
            "net::err_network_access_denied",
        ),
        lambda s: (
            f"No hubo conexión con {s}: la PC se quedó sin internet mientras corría "
            "el control. Revisá la conexión (wifi o cable) y volvé a correrlo."
        ),
    ),
    (
        "dns",
        ("net::err_name_not_resolved", "net::err_name_resolution_failed", "getaddrinfo failed"),
        lambda s: (
            f"No hubo conexión con {s}: no se encontró su dirección en internet "
            "(sin internet o falla del DNS). Revisá la conexión y volvé a correr el control."
        ),
    ),
    (
        "proxy",
        ("net::err_proxy", "net::err_tunnel_connection_failed"),
        lambda s: (
            f"El proxy de la red no dejó entrar a {s}. Revisá la configuración de "
            "red de la PC (o pedile al que maneja la red que lo habilite)."
        ),
    ),
    (
        "certificado",
        ("net::err_cert_", "net::err_ssl_", "ssl handshake", "certificate verify failed"),
        lambda s: (
            f"Falló la conexión segura con {s} (certificado). Revisá que la fecha y "
            "la hora de la PC estén bien, o si un antivirus revisa las páginas seguras."
        ),
    ),
    (
        "bloqueado",
        ("net::err_blocked_by_client", "net::err_blocked_by_administrator", "net::err_blocked_by_response"),
        lambda s: (
            f"Algo de la PC (antivirus, firewall o un filtro) bloqueó la página de {s}. "
            "Revisá que deje entrar a la página y volvé a correr el control."
        ),
    ),
    (
        "conexion",
        (
            "net::err_connection",
            "net::err_timed_out",
            "net::err_address_unreachable",
            "net::err_empty_response",
            "net::err_network",
            "net::err_http2",
            "net::err_socket",
        ),
        lambda s: (
            f"No hubo conexión con {s}: cortó la conexión o no contestó. "
            "Puede estar caída o con problemas: volvé a correr el control en unos minutos."
        ),
    ),
    (
        "interrumpida",
        ("net::err_aborted",),
        lambda s: (
            f"La página de {s} se interrumpió mientras cargaba (pasa cuando el portal "
            "se recarga o redirige solo). Volvé a correr el control."
        ),
    ),
    (
        "archivo_abierto",
        ("permission denied", "permissionerror", "[errno 13]", "winerror 32", "being used by another process"),
        lambda s: (
            "No se pudo guardar un archivo porque está abierto en otro programa "
            "(por ejemplo, el Excel del control abierto en Excel). Cerralo y volvé a correr el control."
        ),
    ),
    (
        "disco_lleno",
        ("no space left", "[errno 28]", "winerror 112", "disk full"),
        lambda s: "El disco de la PC está lleno: liberá espacio y volvé a correr el control.",
    ),
    (
        "sin_memoria",
        ("memoryerror", "out of memory", "cannot allocate memory"),
        lambda s: "La PC se quedó sin memoria: cerrá programas que no uses y volvé a correr el control.",
    ),
    (
        "sin_chrome",
        # Playwright con channel="chrome" y la PC sin Google Chrome:
        # «Chromium distribution 'chrome' is not found at C:\...\chrome.exe».
        ("distribution 'chrome' is not found",),
        lambda s: (
            "Esta PC no tiene Google Chrome instalado y los bots lo necesitan. "
            "Instalalo desde google.com/chrome y volvé a correr el control."
        ),
    ),
    (
        "sin_navegador",
        ("executable doesn't exist", "playwright install"),
        lambda s: (
            "No se encontró el navegador del bot en la PC del servidor: hay que "
            "instalarlo (playwright install chrome)."
        ),
    ),
)

# «HTTP 503», «status 502»: el portal contestó con un error suyo.
_HTTP_DEL_PORTAL = re.compile(r"\b(?:http|status)\W{0,3}(5\d\d)\b", re.IGNORECASE)
_TIMEOUT = re.compile(r"timeout (\d+)\s*ms exceeded", re.IGNORECASE)
# «Page.click: …», «Locator.fill: …»: una llamada de Playwright que falló.
_API_PLAYWRIGHT = re.compile(
    r"^\s*(page|locator|frame|elementhandle|browsercontext|browser|keyboard|mouse|response|request)\.\w+:",
    re.IGNORECASE,
)


def causa_de(texto: str, portal: str | None = None) -> tuple[str, str] | None:
    """(clave, mensaje) del error, o None si no es uno conocido (ya está en castellano)."""
    if not texto:
        return None
    m = texto.lower()
    sitio = portal or "la página"
    for clave, pistas, mensaje in _CAUSAS:
        if any(p in m for p in pistas):
            return clave, mensaje(sitio)
    if h := _HTTP_DEL_PORTAL.search(texto):
        return "portal_con_error", (
            f"{_titulo(sitio)} contestó con un error suyo (HTTP {h.group(1)}): el portal está "
            "con problemas. Volvé a correr el control en unos minutos."
        )
    if t := _TIMEOUT.search(texto):
        segundos = max(1, round(int(t.group(1)) / 1000))
        return "timeout", (
            f"{_titulo(sitio)} no respondió a tiempo (se esperó {segundos} s). "
            "Puede estar lenta: volvé a correr el control en unos minutos."
        )
    if _API_PLAYWRIGHT.match(texto):
        return "pantalla", (
            f"El bot no encontró en {sitio} lo que esperaba en la pantalla (la página "
            "cambió o tardó en cargar). Volvé a correr el control; si se repite, avisá."
        )
    return None


def mensaje_legible(texto: str, portal: str | None = None) -> str:
    """El mensaje para la pantalla. `portal`: «ARCA» o «Xubio», si se sabe."""
    causa = causa_de(texto, portal)
    return causa[1] if causa else texto


def con_diagnostico_de_red(clave: str, mensaje: str, portal: str | None, internet: bool | None) -> str:
    """Suma al mensaje de un error de red si la PC tiene internet ahora.

    `internet`: lo que dio `hay_internet` (None: no se pudo saber).
    """
    if clave not in CAUSAS_DE_RED or internet is None:
        return mensaje
    sitio = portal or "la página"
    if not internet:
        return (
            f"No hubo conexión con {sitio}: la PC está sin internet. Revisá la "
            "conexión (wifi o cable) y volvé a correr el control."
        )
    return f"{mensaje} (La PC sí tiene internet: el problema parece ser de {sitio}.)"


# Servidores conocidos y siempre arriba: si ninguno contesta, la PC no tiene internet.
_PRUEBAS_DE_INTERNET = (("1.1.1.1", 443), ("8.8.8.8", 53), ("208.67.222.222", 443))


def hay_internet(timeout: float = 2.5) -> bool:
    """True si la PC llega a internet (una conexión TCP corta, sin mandar datos)."""
    for host, puerto in _PRUEBAS_DE_INTERNET:
        try:
            with socket.create_connection((host, puerto), timeout=timeout):
                return True
        except OSError:
            continue
    return False


def portal_de_paso(paso_id_o_titulo: str) -> str | None:
    """«arca_ventas» / «ARCA · Ventas: falló» -> «ARCA»; lo mismo con Xubio."""
    t = paso_id_o_titulo.lower()
    if t.startswith("arca"):
        return "ARCA"
    if t.startswith("xubio"):
        return "Xubio"
    return None


def portal_del_texto(texto: str) -> str | None:
    """El portal que nombra una línea del registro («…xubio.com…» -> «Xubio»)."""
    t = texto.lower()
    if "xubio" in t:
        return "Xubio"
    if "arca" in t or "afip" in t:
        return "ARCA"
    return None
