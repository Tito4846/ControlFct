"""Ingreso a Xubio (por connect.visma.com) y cambio de empresa, para el bot."""

from __future__ import annotations

import re
import time
import unicodedata
from collections.abc import Callable
from datetime import datetime
from difflib import SequenceMatcher, get_close_matches
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import TimeoutError as PlaywrightTimeout

from ..core import config
from ..core.errors import BotError, EmpresaNoEncontrada, LoginError, SelectorEmpresaNoDisponible
from .navegador import capturas_permitidas, como_fuente, inyectar


def crear_matar_popup(page):
    """
    Devuelve una función que cierra el popup de Xubio (el botón "x" que a
    veces tapa la pantalla) si está visible en ese momento. Se pasa como
    callback a login_xubio() y cambiar_empresa() porque el popup puede
    reaparecer en distintos puntos del flujo.
    """
    def matar_popup():
        try:
            boton_x = page.locator('span:text-is("x")').first
            if boton_x.is_visible(timeout=1000):
                boton_x.click()
        except Exception:  # el popup no está o desapareció: nada que cerrar
            pass
    return matar_popup


# Después de mandar la contraseña: cuánto se espera a Xubio en total, a los cuántos
# segundos se avisa y cuánto puede estar trabado ya dentro de Xubio antes de recargarlo.
ESPERA_ENTRAR_S = 60
AVISO_ENTRAR_S = 20
RECARGA_ENTRAR_S = 20
# Xubio a veces contesta «Email o contraseña incorrectos» con los datos bien y entra al
# volver a apretar «Iniciar sesión». Tope bajo: con la clave mal, cada intento suma para el bloqueo.
INTENTOS_CLAVE = 3
PAUSA_REINTENTO_MS = 2000
URL_ADENTRO = "https://xubio.com/NXV/ventas/comprobantes-de-venta"

# Lo que muestra el ingreso (Visma, en castellano o inglés) cuando no deja entrar.
_RECHAZO_CLAVE = re.compile(
    r"(incorrect|inválid|invalid|wrong|no coincide|not match).{0,60}|locked|bloquead", re.IGNORECASE
)
# La cuenta ya está bloqueada: insistir lo empeora.
_BLOQUEADA = re.compile(r"locked|bloquead", re.IGNORECASE)
_PIDE_PERSONA = re.compile(
    r"no soy un robot|not a robot|demasiados intentos|too many|código de verificación|"
    r"verification code|two-step|dos pasos|cambi\w+ (tu|su|la) contraseña|change your password",
    re.IGNORECASE,
)

# Lo que se ve en la pantalla, sin leer nunca el valor de un campo (la contraseña).
_JS_PANTALLA = r"""() => {
  const visible = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const limpio = (el) => (el.innerText || '').replace(/\s+/g, ' ').trim();
  const mensajes = [...document.querySelectorAll('[role=alert], .alert, [class*=error], [class*=validation]')]
    .filter(visible).map(limpio).filter((s) => s && s.length < 300);
  const captcha = [...document.querySelectorAll('iframe')].some((f) => {
    const r = f.getBoundingClientRect();
    // La insignia del captcha invisible mide 256x60 y no pide nada; el de «No soy un robot», 304x78.
    const enPantalla = r.bottom > 0 && r.right > 0 && getComputedStyle(f).visibility !== 'hidden';
    return enPantalla && r.width > 280 && r.height > 70 && /recaptcha|hcaptcha|challenges\.cloudflare/.test(f.src || '');
  });
  return { mensajes: [...new Set(mensajes)].slice(0, 3), captcha,
    texto: document.body ? limpio(document.body).slice(0, 220) : '' };
}"""


class _ClaveRechazada(LoginError):
    """El ingreso contestó que el usuario o la contraseña están mal: se puede volver a probar."""


def _pantalla(page) -> dict:
    try:
        return page.evaluate(_JS_PANTALLA) or {}
    except Exception:  # la página está navegando
        return {}


def _esperar_adentro(page, log: Callable[[str], None]) -> None:
    """Espera a Xubio después de mandar la contraseña.

    Si el ingreso rechaza los datos (`_ClaveRechazada`: `login_xubio` prueba de nuevo
    unas pocas veces) o pide algo a la persona, corta enseguida. Si queda en blanco ya
    dentro de Xubio, lo recarga una vez. Si no entra, deja dicho dónde quedó.
    """
    adentro = page.locator("#resaltarCompania")
    continuar = page.locator('button:has-text("Continuar inicio")')
    inicio = time.monotonic()
    avisado = recargado = False
    en_xubio_desde: float | None = None
    while True:
        try:
            adentro.or_(continuar).locator("visible=true").first.wait_for(state="visible", timeout=3000)
            if adentro.first.is_visible():
                return
            continuar.first.click(timeout=3000)
            page.wait_for_timeout(1000)
        except Exception:
            if page.is_closed():
                raise
        pantalla = _pantalla(page)
        partes = urlsplit(page.url or "")
        en_ingreso = (partes.hostname or "").endswith(("visma.com", "visma.net"))
        if en_ingreso:
            mensajes = pantalla.get("mensajes") or []
            rechazo = next((m for m in mensajes if _RECHAZO_CLAVE.search(m)), None)
            if rechazo and _BLOQUEADA.search(rechazo):
                raise LoginError(f"Xubio no dejó entrar: «{rechazo}». Revisá el usuario y la contraseña de Xubio.")
            if pantalla.get("captcha") or _PIDE_PERSONA.search(pantalla.get("texto") or ""):
                raise LoginError(
                    "Xubio pidió un captcha o un paso extra para iniciar sesión. Entrá a Xubio a mano "
                    "una vez con ese usuario, completalo y volvé a correr el control."
                )
            if rechazo:
                raise _ClaveRechazada(
                    f"Xubio no dejó entrar: «{rechazo}». Revisá el usuario y la contraseña de Xubio."
                )
        pasaron = time.monotonic() - inicio
        if pasaron > ESPERA_ENTRAR_S:
            log(f"      [INFO]: Xubio quedó en {partes.hostname}{partes.path}: «{pantalla.get('texto') or 'pantalla en blanco'}»")
            raise BotError(
                f"Xubio no terminó de abrir a tiempo (se esperó {ESPERA_ENTRAR_S} s). "
                "Puede estar lento: volvé a correr el control en unos minutos."
            )
        if pasaron > AVISO_ENTRAR_S and not avisado:
            avisado = True
            log("      [AVISO]: Xubio está tardando en abrir. Se sigue esperando...")
        if not (partes.hostname or "").endswith("xubio.com"):
            en_xubio_desde = None
        elif en_xubio_desde is None:
            en_xubio_desde = time.monotonic()
        elif not recargado and time.monotonic() - en_xubio_desde > RECARGA_ENTRAR_S:
            recargado = True
            try:
                page.goto(URL_ADENTRO, wait_until="domcontentloaded", timeout=20000)
            except Exception:
                pass


def _mandar_clave(page, usuario, fuente, es_jit, aceptar_cookies) -> None:
    """Completa el ingreso y aprieta «Iniciar sesión», desde el paso en que esté la
    pantalla: después de un rechazo puede quedar en el del email o en el de la contraseña."""
    clave = page.locator("#Password")
    email = page.locator("#Username")
    clave.or_(email).locator("visible=true").first.wait_for(timeout=config.PLAYWRIGHT_ESPERA_MS)
    aceptar_cookies()
    if not clave.is_visible():
        email.fill(usuario)
        try:
            page.click(".form-login-button-email", timeout=5000)
        except Exception:
            # El cartel de cookies llegó tarde y tapa el botón.
            aceptar_cookies()
            page.click(".form-login-button-email")
        clave.wait_for(state="visible")
    inyectar(page, "#Password", fuente, es_jit)
    # Se espera a que la página conteste: si no, en un reintento se leería el
    # rechazo anterior, que sigue en pantalla, como si fuera el nuevo.
    try:
        with page.expect_navigation(wait_until="commit", timeout=20000):
            page.click(".form-login-button-password")
    except PlaywrightTimeout:
        pass  # No navegó o tarda: lo resuelve _esperar_adentro.


def login_xubio(page, usuario, password, matar_popup, log: Callable[[str], None] = print):
    """Login completo contra connect.visma.com / Xubio.

    ``password`` puede ser un ``str``/``Secreto`` o la tupla ``(fuente, es_jit)``
    de :func:`bots.navegador.como_fuente`; la contraseña se pide recién al
    escribirla y se borra de la memoria enseguida.
    """
    fuente, es_jit = password if isinstance(password, tuple) else como_fuente(password)
    log(f"   -> Iniciando sesión en Xubio con el usuario {usuario}...")
    page.goto("https://connect.visma.com/?returnUrl=%2Fconnect%2Fauthorize%2Fcallback%3Fredirect_uri%3Dhttps%253A%252F%252Fxubio.com%252FNXV%252FvismaConnect%252Fcallback%26response_type%3Dcode%2520id_token%26scope%3Dopenid%2520email%26response_mode%3Dform_post%26client_id%3Dxubio%26state%3Dxubio%26nonce%3D6890436f8d7e8befea5fd4302e574b5d")
    cookies = page.locator("#onetrust-accept-btn-handler")

    def aceptar_cookies():
        try:
            if cookies.is_visible():
                cookies.click(timeout=2000)
        except Exception:
            pass

    # Sin esperas fijas: se sigue apenas aparece el campo de usuario (o el cartel de cookies).
    page.locator("#Username").or_(cookies).first.wait_for(timeout=config.PLAYWRIGHT_ESPERA_MS)
    for intento in range(1, INTENTOS_CLAVE + 1):
        _mandar_clave(page, usuario, fuente, es_jit, aceptar_cookies)
        try:
            _esperar_adentro(page, log)
            break
        except _ClaveRechazada as exc:
            if intento == INTENTOS_CLAVE:
                raise LoginError(
                    f"{exc.mensaje} Se probó {INTENTOS_CLAVE} veces."
                ) from exc
            log(
                "      [AVISO]: Xubio rechazó el inicio de sesión; a veces pasa con los datos bien. "
                f"Se vuelve a apretar «Iniciar sesión» ({intento + 1}/{INTENTOS_CLAVE})..."
            )
            page.wait_for_timeout(PAUSA_REINTENTO_MS)
    matar_popup()


# --- Selector de compañía -----------------------------------------------------

# Sufijos societarios que no aportan al comparar nombres ("ACME S.R.L." vs "Acme").
_SUFIJOS = re.compile(r"\b(s a s|s a|sas|sa|s r l|srl|ltda|s c|sc)\b")


def _normalizar(texto: str) -> str:
    """Nombre comparable: minúsculas, sin acentos, sin puntuación ni sufijos."""
    sin_acentos = "".join(
        c
        for c in unicodedata.normalize("NFKD", str(texto or ""))
        if not unicodedata.combining(c)
    )
    base = re.sub(r"[^a-z0-9]+", " ", sin_acentos.lower())
    base = _SUFIJOS.sub(" ", base)
    return re.sub(r"\s+", " ", base).strip()


def _coincide(buscado: str, candidato: str) -> bool:
    """True si los dos nombres refieren a la misma empresa (a ojo humano)."""
    a, b = _normalizar(buscado), _normalizar(candidato)
    if not a or not b:
        return False
    if a == b or a in b or b in a:
        return True
    # Tolera diferencias de tipeo chicas entre config.json y Xubio.
    return SequenceMatcher(None, a, b).ratio() >= 0.86


def _texto_seguro(locator) -> str:
    try:
        return locator.inner_text(timeout=1000).strip()
    except Exception:
        return ""


def _esperar_buscador(page, timeout_ms: int):
    """El buscador del desplegable si llegó a mostrarse, o None."""
    buscador = page.locator("#buscador-empresa")
    try:
        buscador.wait_for(state="visible", timeout=timeout_ms)
    except Exception:
        return None
    return buscador


def _guardar_diagnostico(page, log: Callable[[str], None]) -> None:
    """Captura + HTML cuando el selector no abre, para poder diagnosticarlo.

    Solo con ``MODULONUEVO_CAPTURAS_DIAGNOSTICO=1`` y nunca durante el login.
    """
    if not capturas_permitidas():
        return
    try:
        carpeta = Path(config.LOG_DIR) / "diagnostico"
        carpeta.mkdir(parents=True, exist_ok=True)
        sello = f"{datetime.now():%Y%m%d-%H%M%S}"
        page.screenshot(path=str(carpeta / f"xubio-selector-{sello}.png"), full_page=True)
        (carpeta / f"xubio-selector-{sello}.html").write_text(
            page.content(), encoding="utf-8"
        )
        log(f"      [INFO]: Captura y HTML del selector guardados en {carpeta}")
    except Exception as exc:
        log(f"      [AVISO]: No se pudo guardar el diagnóstico: {exc}")


def _abrir_selector_compania(page, matar_popup, log: Callable[[str], None]):
    """Abre el desplegable de compañías y devuelve el buscador ya visible.

    Xubio cambió varias veces cómo se abre este menú: hay builds donde alcanza
    con hover, otros donde hace falta click y otros donde un click de más sobre
    un menú abierto por hover lo vuelve a cerrar. Por eso se prueba **una**
    estrategia por vez y se verifica después de cada intento si el buscador
    quedó visible, en vez de asumir que hover+click siempre abre.
    """
    contenedor = page.locator(".compania").first
    nombre = page.locator("#resaltarCompania").first
    fila = nombre.locator("xpath=ancestor::li[1]").first
    icono = page.locator(".compania .fa, .compania i, .compania svg").first

    def hover_y_click():
        contenedor.hover(timeout=4000)
        contenedor.click(timeout=4000)

    estrategias = (
        ("hover sobre la compañía activa", lambda: contenedor.hover(timeout=4000)),
        ("click sobre la compañía activa", lambda: contenedor.click(timeout=4000)),
        ("click sobre el nombre de la compañía", lambda: nombre.click(timeout=4000)),
        ("hover + click sobre la compañía activa", hover_y_click),
        ("click sobre la fila de la compañía", lambda: fila.click(timeout=4000)),
        ("click sobre el icono del selector", lambda: icono.click(timeout=4000)),
    )

    # Con Xubio lento la barra de la compañía tarda en aparecer: se la espera una vez
    # (hasta 10 s) en vez de agotar los intentos de 4 s en vacío.
    try:
        contenedor.wait_for(state="visible", timeout=10000)
    except Exception:
        pass

    for descripcion, accion in estrategias:
        matar_popup()
        try:
            accion()
        except Exception as exc:
            primero = str(exc).splitlines()[0][:140] if str(exc) else type(exc).__name__
            log(f"      [INFO]: No se pudo {descripcion}: {primero}")
            continue
        buscador = _esperar_buscador(page, 2500)
        if buscador is not None:
            log(f"      [INFO]: Selector de compañías abierto ({descripcion}).")
            return buscador
        # Se cerró o no abrió: se sale del menú antes de probar la próxima.
        page.mouse.move(2, 2)
        page.wait_for_timeout(300)

    _guardar_diagnostico(page, log)
    raise SelectorEmpresaNoDisponible(
        "No se pudo abrir el selector de compañías de Xubio después de varios "
        "intentos (hover, click y click en la fila). Puede ser que Xubio haya "
        "cambiado el menú o que la sesión quedó a medio cargar. Se guardó una "
        "captura y el HTML de la pantalla en logs/diagnostico: reintentá el "
        "control y, si vuelve a pasar, revisá esos archivos.",
        detalle={"empresa_actual": _texto_seguro(nombre), "url": page.url},
    )


def _nombres_companias(page, limite: int = 60) -> list[str]:
    """Nombres que muestra el desplegable (sin filtrar), para poder avisar."""
    nombres: list[str] = []
    try:
        # De una sola vez y sin esperas (ver _link_compania_en_dom).
        textos = page.locator("#compania-lista li.licomp a").evaluate_all(
            "els => els.map(e => (e.textContent || '').trim())"
        )
    except Exception:
        return nombres
    for texto in (textos or [])[:limite]:
        if texto and texto not in nombres:
            nombres.append(texto)
    return nombres


def _link_compania_en_dom(page, nombre: str) -> str | None:
    """El ``href`` de la empresa dentro de ``#compania-lista``, esté visible o no.

    Xubio deja la lista completa en el DOM y la muestra/oculta por CSS. Por eso
    se puede resolver la empresa por nombre sin abrir el desplegable, que es
    justo lo que falla cuando cambian el header (ver diagnóstico 2026-11-13:
    hover y click no abrían el menú, pero la lista y los ``href`` estaban ahí).

    La lista se lee de una sola vez y sin esperas: antes se leía link por link
    y, si la página se recargaba en el medio, cada link esperaba 30 s y el bot
    quedaba trabado varios minutos (corrida del 20/11/2026).
    """
    try:
        opciones = page.locator("#compania-lista li.licomp a").evaluate_all(
            "els => els.map(e => [(e.textContent || '').trim(), e.getAttribute('href') || ''])"
        )
    except Exception:
        return None
    for texto, href in opciones or []:
        if texto and href and _coincide(nombre, texto):
            return href
    return None


def enlace_empresa(page, nombre: str) -> str | None:
    """El link para entrar a Xubio ya parado en la empresa del cliente
    (``https://xubio.com/NXV/Relogin?tenant=...``), o None si no se encuentra.

    Lo usa la ventana de hallazgos: «Corregir en Xubio» abre la empresa correcta
    en el navegador del usuario. Solo se aceptan direcciones de xubio.com.
    """
    href = _link_compania_en_dom(page, nombre)
    if not href:
        return None
    destino = urljoin(page.url, href)
    return destino if es_url_de_xubio(destino) else None


def es_url_de_xubio(url: str) -> bool:
    from urllib.parse import urlsplit

    partes = urlsplit(url or "")
    host = (partes.hostname or "").lower()
    return partes.scheme == "https" and (host == "xubio.com" or host.endswith(".xubio.com"))


def _empresa_activa(page) -> str:
    return _texto_seguro(page.locator("#resaltarCompania").first)


def _confirmar_cambio(
    page, matar_popup, nombre_cliente: str, log: Callable[[str], None]
) -> bool:
    """Espera la recarga y confirma que la empresa activa es la pedida.

    No se usa «networkidle»: Xubio casi nunca deja de pedir datos y ese wait
    agotaba siempre su tiempo. Se consulta el nombre hasta que coincida
    (30 s), que es además lo que tarda la recarga tras elegir la compañía.
    """
    matar_popup()
    for _ in range(120):  # 120 × 250 ms
        nueva = _empresa_activa(page)
        if nueva and _coincide(nombre_cliente, nueva):
            log(f"      [OK]: Empresa activa: '{nueva}'.")
            return True
        page.wait_for_timeout(250)

    nueva = _empresa_activa(page)
    if nueva:
        log(
            f"      [AVISO]: Se eligió '{nombre_cliente}' pero Xubio sigue "
            f"mostrando '{nueva}' como empresa activa."
        )
    else:
        log("      [AVISO]: Xubio tardó en mostrar la empresa nueva; se sigue igual.")
    return False


def _buscar_compania(page, buscador, texto: str, log: Callable[[str], None]):
    """Filtra la lista y devuelve el link de la empresa que coincide, o None.

    El filtro de Xubio es JS: se revisa la lista cada 150 ms hasta 3 s en vez
    de esperar un tiempo fijo.
    """
    buscador.click()
    buscador.fill("")
    buscador.fill(texto)
    opciones = page.locator("#compania-lista li.licomp a")
    for _ in range(20):  # 20 × 150 ms
        page.wait_for_timeout(150)
        try:
            total = opciones.count()
        except Exception:
            return None
        for i in range(total):
            opcion = opciones.nth(i)
            try:
                if not opcion.is_visible():
                    continue
                nombre = opcion.inner_text(timeout=500).strip()
            except Exception:
                continue
            if nombre and _coincide(texto, nombre):
                return opcion
    return None


def cambiar_empresa(page, nombre_cliente, matar_popup, log: Callable[[str], None] = print):
    """
    Verifica la empresa activa en Xubio y, si no coincide con nombre_cliente,
    la cambia. Primero resuelve la empresa por nombre dentro de
    ``#compania-lista`` (que Xubio deja en el DOM aunque el menú esté cerrado)
    y navega a su ``href`` ``/NXV/Relogin?tenant=...``; si eso no alcanza, cae
    al buscador "Buscar Empresa" del desplegable.

    La URL sale del link vivo de la lista, no de config.json, así que una URL
    vieja guardada no rompe el cambio. Antes se dependía de hover/click para
    abrir el menú; cuando Xubio cambió el CSS del header, el bot quedaba
    esperando un desplegable que nunca aparecía (diagnóstico 2026-11-13).

    Si la empresa no aparece, el error incluye la lista de empresas que Xubio
    está mostrando: casi siempre el problema es que el nombre del cliente en la
    app no coincide con el nombre real de la compañía en Xubio.
    """
    # 1) Leer la empresa actualmente activa. Si la barra no aparece en 15 s, Xubio
    # quedó a medio cargar (pasó en un control: el elemento estaba, oculto, un
    # minuto entero): se recarga una vez en vez de esperar de más.
    try:
        page.wait_for_selector('#resaltarCompania', state="visible", timeout=15000)
    except Exception:
        log("      [AVISO]: Xubio no mostró la empresa activa: se recarga la página...")
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector('#resaltarCompania', state="visible", timeout=config.PLAYWRIGHT_ESPERA_MS)
    empresa_actual = _texto_seguro(page.locator('#resaltarCompania').first)

    if _coincide(nombre_cliente, empresa_actual):
        log(f"   -> La empresa activa ya es '{empresa_actual}'.")
        return

    log(f"   -> Cambiando de empresa: '{empresa_actual}' -> '{nombre_cliente}'...")
    matar_popup()

    # 2) Camino directo: la lista de compañías ya está en el DOM aunque el menú
    #    esté cerrado. Ir al href /NXV/Relogin?tenant=... evita depender de que
    #    el desplegable se abra, que es lo que se rompe cuando Xubio cambia el
    #    CSS del header (hover/click no abren el menú pero la lista sigue ahí).
    href = _link_compania_en_dom(page, nombre_cliente)
    if href:
        destino = urljoin(page.url, href)
        log(f"      [INFO]: Cambiando por el link de la lista ({destino}).")
        try:
            page.goto(destino)
        except Exception as exc:
            primero = (
                str(exc).splitlines()[0][:140]
                if str(exc)
                else type(exc).__name__
            )
            log(f"      [AVISO]: No se pudo abrir el link de la empresa: {primero}")
        else:
            if _confirmar_cambio(page, matar_popup, nombre_cliente, log):
                return
            log(
                "      [AVISO]: El link no dejó la empresa esperada; "
                "se prueba el menú."
            )

    # 3) Abrir el selector de compañía (ver _abrir_selector_compania).
    buscador = _abrir_selector_compania(page, matar_popup, log)

    # La lista completa se lee antes de filtrar: sirve para el mensaje de error.
    disponibles = _nombres_companias(page)

    # 4) Filtrar por nombre y ubicar el resultado en la lista filtrada.
    # Si el nombre completo no trae resultados (diferencias de puntuación,
    # mayúsculas o espacios contra el nombre mostrado en Xubio), más abajo se
    # reintenta filtrando solo por la primera palabra.
    objetivo = _buscar_compania(page, buscador, nombre_cliente, log)
    if objetivo is None:
        # Reintento: el nombre en Xubio puede estar abreviado o tener el
        # nombre de fantasía adelante ("Estudio: PICCININI...").
        normalizado = _normalizar(nombre_cliente)
        primera = normalizado.split(" ")[0] if normalizado else ""
        if primera and primera != normalizado:
            log(f"      [INFO]: Sin resultados con el nombre completo, se busca por '{primera}'.")
            objetivo = _buscar_compania(page, buscador, primera, log)

    if objetivo is None:
        normalizados = {_normalizar(n): n for n in disponibles}
        parecidas = [
            normalizados[p]
            for p in get_close_matches(
                _normalizar(nombre_cliente), list(normalizados), n=3, cutoff=0.5
            )
        ]
        mensaje = (
            f"No se encontró la empresa '{nombre_cliente}' en el selector de "
            "compañías de Xubio."
        )
        if disponibles:
            mensaje += " Empresas visibles: " + ", ".join(disponibles[:15]) + "."
        if parecidas:
            mensaje += " ¿Quisiste decir '" + "' o '".join(parecidas) + "'?"
        mensaje += (
            " El nombre del cliente en la app tiene que coincidir con el nombre "
            "de la compañía en Xubio."
        )
        log(
            "      [INFO]: Empresas visibles en Xubio: "
            + (", ".join(disponibles[:15]) or "ninguna")
        )
        raise EmpresaNoEncontrada(
            mensaje,
            detalle={
                "cliente": nombre_cliente,
                "empresa_actual": empresa_actual,
                "disponibles": disponibles[:40],
            },
        )

    try:
        objetivo.click(timeout=4000)
    except Exception:
        # Si falla, es porque el popup interceptó el click en ese preciso milisegundo
        log("      [AVISO]: Popup interceptó el click. Matando y reintentando...")
        matar_popup()
        objetivo.click(timeout=10000)

    # 5) Esperar a que cargue la nueva empresa y confirmar que cambió
    _confirmar_cambio(page, matar_popup, nombre_cliente, log)
