"""Bot de Xubio: importa en la página lo que la API no deja cargar (tiques, moneda
extranjera, extractos…). Todo lo demás va por ``xubio_api``.

Se abre solo si quedaron excepciones y se cierra apenas termina (ver
``services.carga_hibrida``). No escribe en consola: reporta con ``log(mensaje)``.
"""

import os
import re
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urljoin

from playwright.sync_api import Page, sync_playwright

from ..core import config
from .navegador import como_fuente, lanzar, nuevo_contexto
from .xubio_common import cambiar_empresa, crear_matar_popup, login_xubio


_IMPORTACION = {
    "Compras": ("Compras", "Comprobantes de Compra", "/NXV/compras/importacion-mis-comprobantes"),
    "Ventas": ("Ventas", "Comprobantes de Venta", "/NXV/ventas/importacion-mis-comprobantes"),
}


# La pantalla (Angular Material, vista el 2026-12-21) abre el formulario vacío y
# enseguida lo cambia por el resultado de la última importación, con «Nueva
# Importación». Lo que se cargue antes de ese cambio se pierde.
_IFRAME_ARCA = "iframe[src*='importacion-csv-afip']"
_MAS_USADO = re.compile(r"^\s*Producto m[aá]s usado\s*$", re.IGNORECASE)
_ASIGNACION = re.compile(r"Asignaci[oó]n de producto", re.IGNORECASE)
ESPERA_ASIGNACION_S = 10
ESPERA_ULTIMA_S = 8


def _ruta_del_marco(page: Page) -> str:
    return next((f.url.split("?")[0].rstrip("/") for f in page.frames if "importacion-csv-afip" in (f.url or "")), "")


def _boton_nueva(marco):
    return marco.locator("button:visible", has_text=re.compile(r"Nueva Importaci[oó]n", re.IGNORECASE)).first


def _abrir_formulario_nuevo(page: Page, marco, log: Callable[[str], None]):
    """Espera a que la pantalla quede quieta y deja el formulario vacío. Devuelve el campo del archivo."""
    entrada = marco.locator("input[type='file']").first
    entrada.or_(_boton_nueva(marco)).first.wait_for(state="attached", timeout=config.PLAYWRIGHT_ESPERA_MS)
    limite = time.monotonic() + ESPERA_ULTIMA_S
    # «/-1» es el formulario nuevo; sin importaciones anteriores no cambia nada y se sigue.
    while time.monotonic() < limite and not _ruta_del_marco(page).endswith("/-1"):
        if _boton_nueva(marco).count():
            log("      [INFO]: Xubio mostró la importación anterior: se abre «Nueva Importación».")
            _boton_nueva(marco).click(timeout=10000)
            _boton_nueva(marco).wait_for(state="hidden", timeout=10000)
            break
        page.wait_for_timeout(250)
    entrada.wait_for(state="attached", timeout=config.PLAYWRIGHT_ESPERA_MS)
    return entrada


def elegir_producto_mas_usado(page: Page, marco, log: Callable[[str], None] = print) -> bool:
    """En «Asignación de producto» deja siempre «Producto más usado». False si no se pudo."""
    lista = marco.get_by_role("combobox", name=_ASIGNACION).first
    limite = time.monotonic() + ESPERA_ASIGNACION_S
    while True:
        try:
            if _MAS_USADO.match(lista.inner_text(timeout=2000)):
                log("      [OK]: Asignación de producto: «Producto más usado».")
                return True
            if lista.get_attribute("aria-expanded") != "true":
                lista.click(timeout=3000)
            marco.get_by_role("option", name=_MAS_USADO).locator("visible=true").first.click(timeout=3000)
        except Exception:
            pass  # La pantalla se estaba redibujando: se prueba de nuevo.
        if time.monotonic() > limite:
            log("      [AVISO]: No se pudo elegir «Producto más usado» en la asignación de producto.")
            return False
        page.wait_for_timeout(300)


def _resultado_importacion(marco) -> tuple[bool | None, str] | None:
    """La tabla de «Importación finalizada»: (True, …) si todos salieron «Exitosa»,
    (False, …) si ninguno, (None, …) si algunos. None mientras no terminó."""
    if not marco.get_by_text(re.compile(r"Importaci[oó]n finalizada", re.IGNORECASE)).count():
        return None
    filas = marco.locator("body").evaluate(
        """b => [...b.querySelectorAll('.ag-row')].map(f => ['numerodocumento', 'estado'].map(
          c => (f.querySelector(`[col-id="${c}"]`)?.innerText || '').split('\\n')[0].trim())).filter(f => f[1])"""
    )
    if not filas:
        return None  # la tabla todavía está cargando
    progreso = re.search(r"/\s*(\d+)", marco.locator(".nroProgreso").first.inner_text(timeout=2000))
    total = max(int(progreso[1]) if progreso else 0, len(filas))
    mal = [f"{numero}: {estado}" for numero, estado in filas if not re.match(r"exitos", estado, re.IGNORECASE)]
    if not mal and total == len(filas):
        return True, f"Importación finalizada: {total} de {total} con estado «Exitosa»."
    if len(mal) == total:
        return False, "Importación finalizada sin importar ninguno. " + "; ".join(mal)
    if mal:
        return None, "Importación finalizada con problemas en: " + "; ".join(mal)
    return None, f"Importación finalizada. Los primeros {len(filas)} de {total} salieron «Exitosa»: revisá el resto en Xubio."


# El tipo que declara Chrome en Windows al elegir el archivo a mano. Playwright, conectado
# al Chrome de la persona, mandaba «application/zip».
_TIPOS = {".zip": "application/x-zip-compressed", ".xls": "application/vnd.ms-excel"}


def _poner_archivo(entrada, ruta: str) -> None:
    """Deja el archivo en el campo, sin ventanas ni carpetas de la persona: el contenido va
    directo a la página, así que anda igual en la PC y en el servidor, y el archivo se puede
    borrar enseguida."""
    archivo = Path(ruta)
    entrada.set_input_files({
        "name": archivo.name,
        "mimeType": _TIPOS.get(archivo.suffix.lower(), "application/octet-stream"),
        "buffer": archivo.read_bytes(),
    })


def _tiene_archivo(entrada) -> bool:
    try:
        return bool(entrada.evaluate("el => el.files.length", timeout=1000))
    except Exception:
        return False


def preparar_importacion_arca(
    page: Page,
    operacion: str,
    ruta_zip: str,
    log: Callable[[str], None] = print,
    captura: str | None = None,
) -> dict:
    """Abre la importación de Mis Comprobantes de la operación, carga el .zip y, en
    Compras, elige «Producto más usado», sin confirmar. Devuelve {"archivo_cargado",
    "boton_importar_habilitado", "producto_asignado"}."""
    if operacion not in _IMPORTACION:
        raise ValueError(f"Operación desconocida: {operacion}")
    menu, listado, _ = _IMPORTACION[operacion]

    log(f"   -> Xubio: {menu} > {listado} > Acciones > Importar > Desde Mis Comprobantes (ARCA)...")
    try:
        page.get_by_role("button", name="Rechazarlas todas").click(timeout=1500)
    except Exception:
        pass
    page.locator("a:visible", has_text=re.compile(rf"^\s*{menu}\s*$")).first.click(timeout=10000)
    page.locator("a:visible", has_text=re.compile(rf"^\s*{listado}\s*$", re.IGNORECASE)).first.click(timeout=10000)
    page.mouse.move(0, 0)

    acciones = page.locator("button:visible, a:visible", has_text=re.compile(r"^\s*Acciones\s*$"))
    acciones.first.wait_for(timeout=config.PLAYWRIGHT_ESPERA_MS)
    acciones.first.click()
    page.locator("a:visible", has_text=re.compile(r"^\s*Importar\s*$")).first.click(timeout=10000)
    page.locator("li:visible", has_text=re.compile(r"Desde Mis Comprobantes", re.IGNORECASE)).first.click(timeout=10000)

    # El formulario vive en un iframe de app.xubio.com.
    page.wait_for_selector(_IFRAME_ARCA, timeout=config.PLAYWRIGHT_ESPERA_MS)
    marco = page.frame_locator(_IFRAME_ARCA)
    entrada = _abrir_formulario_nuevo(page, marco, log)
    _poner_archivo(entrada, ruta_zip)

    nombre = os.path.basename(ruta_zip)
    cargado = False
    limite = time.monotonic() + 15
    while time.monotonic() < limite:
        if marco.get_by_text(nombre, exact=False).count() or _tiene_archivo(entrada):
            cargado = True
            break
        page.wait_for_timeout(250)
    if cargado:
        log(f"      [OK]: Archivo cargado: {nombre}")
    else:
        log(f"      [AVISO]: Xubio no muestra el archivo {nombre} como cargado.")
    producto = operacion != "Compras" or elegir_producto_mas_usado(page, marco, log)
    boton = marco.locator("button", has_text=re.compile(r"^\s*Importar\s*$")).first
    limite = time.monotonic() + 5
    while not (habilitado := bool(boton.count()) and boton.is_enabled()) and time.monotonic() < limite:
        page.wait_for_timeout(250)
    if captura:
        try:
            page.screenshot(path=captura)
        except Exception:
            pass
    if not habilitado:
        log("      [AVISO]: El botón «Importar» no se habilitó: revisá el archivo en la pantalla.")
    return {"archivo_cargado": cargado, "boton_importar_habilitado": habilitado, "producto_asignado": producto}


# Lo que dice Xubio después de «Importar». Nunca se vio la pantalla de resultado
# (no se puede probar sin importar de verdad), así que se reconoce por palabras,
# con cuidado: un «Archivo cargado correctamente» o «0 comprobantes importados» no
# es una importación, y si dice que importó algunos y rechazó otros hay que mirar.
_RESULTADO_OK = re.compile(
    r"import(?:aron|ó|ado|ados|ada|adas)\b|se (?:generaron|crearon|registraron)|importaci[oó]n (?:exitosa|finalizada|completa)",
    re.IGNORECASE,
)
_EXITO_SUELTO = re.compile(r"correctamente|con [ée]xito|exitos[ao]", re.IGNORECASE)
_HABLA_DE_IMPORTAR = re.compile(r"import|comprobante|registro|factura", re.IGNORECASE)
_SOLO_CARGA = re.compile(r"archivo\b.*\b(?:cargad|subid|seleccionad|adjuntad)", re.IGNORECASE)
_CERO = re.compile(
    r"\b0\s+(?:comprobantes?|registros?|facturas?)\b|import\w*\W{0,3}0\b|ning[uú]n (?:comprobante|registro)",
    re.IGNORECASE,
)
_ALGUNO = re.compile(
    r"\b[1-9]\d*\s+(?:comprobantes?|registros?|facturas?)\b|import\w*\W{0,3}[1-9]|\b[1-9]\d*\s+import",
    re.IGNORECASE,
)
_MAL_EN_CERO = re.compile(
    r"\b0\s+(?:con\s+)?(?:rechaz\w*|errore?s?|duplicad\w*|fallid\w*)|(?:rechaz\w*|errore?s?|duplicad\w*|fallid\w*)\W{0,3}0\b",
    re.IGNORECASE,
)
_RESULTADO_MAL = re.compile(
    r"\berror|no se pudo|no se pudieron|inv[aá]lid|rechaz|fall[oó]|ya (?:existe|fue|est[aá])|duplicad", re.IGNORECASE
)


def clasificar_respuesta(textos: list[str]) -> tuple[bool | None, str] | None:
    """De los carteles nuevos después de «Importar»: (True, texto) si importó,
    (False, texto) si no, (None, texto) si importó en parte o no queda claro, y
    None si todavía no hay nada que diga cómo terminó (se sigue esperando)."""
    for t in textos:
        ok = bool(_RESULTADO_OK.search(t)) or bool(_EXITO_SUELTO.search(t) and _HABLA_DE_IMPORTAR.search(t))
        # «0 rechazados» / «errores: 0» no es un problema.
        mal = bool(_RESULTADO_MAL.search(_MAL_EN_CERO.sub("", t)))
        if _SOLO_CARGA.search(t) and not re.search(r"import", t, re.IGNORECASE) and not mal:
            continue  # el aviso de que se cargó el archivo, no el resultado
        # «0 importados» es que no entró nada; «4 importados, 0 rechazados» no.
        if _CERO.search(t) and not _ALGUNO.search(t):
            return False, t
        if ok and mal:
            return None, t
        if mal:
            return False, t
        if ok:
            return True, t
    return None
# Si Xubio pide confirmar («¿Desea importar…?»), estos botones siguen adelante.
_CONFIRMAR = re.compile(r"^\s*(Aceptar|Confirmar|S[ií]|Continuar|Importar)\s*$", re.IGNORECASE)
ESPERA_RESULTADO_MS = 120_000

_JS_TEXTO_VISIBLE = r"""() => {
  const visible = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const sel = '[role=alert], [role=dialog], mat-snack-bar-container, .modal, .alert, .toast, .notification, .swal2-popup, '
    + '[class*=mensaje], [class*=message], [class*=result], [class*=resultado], [class*=error], [class*=success], [class*=exito]';
  const textos = [];
  for (const el of document.querySelectorAll(sel)) {
    if (!visible(el)) continue;
    const t = (el.innerText || '').replace(/\s+/g, ' ').trim();
    if (t && t.length < 600 && !textos.includes(t)) textos.push(t);
  }
  return textos;
}"""


def _textos_visibles(page: Page) -> list[str]:
    """Carteles visibles en la página y en sus iframes (el de la importación)."""
    textos: list[str] = []
    for marco in page.frames:
        try:
            for t in marco.evaluate(_JS_TEXTO_VISIBLE) or []:
                if t not in textos:
                    textos.append(t)
        except Exception:
            continue
    return textos


def _confirmar_si_pide(page: Page, log: Callable[[str], None]) -> bool:
    """Si después de «Importar» aparece un cuadro que pide confirmar, lo acepta (una vez)."""
    for marco in page.frames:
        try:
            dialogo = marco.locator("[role=dialog]:visible, .modal:visible, .swal2-popup:visible").first
            if not dialogo.count():
                continue
            boton = dialogo.locator("button:visible", has_text=_CONFIRMAR).first
            if boton.count() and boton.is_enabled():
                texto = (boton.inner_text(timeout=2000) or "").strip()
                boton.click(timeout=5000)
                log(f"      [INFO]: Xubio pidió confirmar: se apretó «{texto}».")
                return True
        except Exception:
            continue
    # Sin cuadro: un segundo paso dentro de la misma pantalla de importación
    # («Confirmar» debajo de la lista). «Importar» no, para no importar dos veces.
    for marco in page.frames:
        if "importacion" not in (marco.url or ""):
            continue
        try:
            boton = marco.locator("button:visible", has_text=_SEGUIR_EN_PANTALLA).first
            if boton.count() and boton.is_enabled():
                texto = (boton.inner_text(timeout=2000) or "").strip()
                boton.click(timeout=5000)
                log(f"      [INFO]: Xubio pidió un paso más: se apretó «{texto}».")
                return True
        except Exception:
            continue
    return False


_SEGUIR_EN_PANTALLA = re.compile(r"^\s*(Confirmar|Aceptar|Continuar|Finalizar)\s*$", re.IGNORECASE)


def _guardar_resultado(page: Page, log: Callable[[str], None]) -> None:
    """Captura y HTML de lo que mostró Xubio al importar (con capturas habilitadas)."""
    from datetime import datetime

    from .navegador import capturas_permitidas

    if not capturas_permitidas():
        return
    try:
        carpeta = Path(config.LOG_DIR) / "diagnostico"
        carpeta.mkdir(parents=True, exist_ok=True)
        sello = f"{datetime.now():%Y%m%d-%H%M%S}"
        page.screenshot(path=str(carpeta / f"xubio-importacion-{sello}.png"), full_page=True)
        partes = [page.content()] + [f.content() for f in page.frames[1:] if "importacion" in (f.url or "")]
        (carpeta / f"xubio-importacion-{sello}.html").write_text("\n<!-- iframe -->\n".join(partes), encoding="utf-8")
        log(f"      [INFO]: Captura de la importación guardada en {carpeta}")
    except Exception as exc:
        log(f"      [AVISO]: No se pudo guardar la captura de la importación: {exc}")


def importar_arca(
    page: Page,
    operacion: str,
    ruta_zip: str,
    log: Callable[[str], None] = print,
    espera_ms: int = ESPERA_RESULTADO_MS,
    al_importar: Callable[[], None] = lambda: None,
) -> dict:
    """El recorrido completo: carga el .zip, aprieta «Importar» y espera lo que
    contesta Xubio. Devuelve lo de `preparar_importacion_arca` más:

    - ``importado``: True (Xubio dijo que importó), False (dijo que no o dio
      error) o None (no se reconoció la respuesta: hay que mirar en Xubio).
    - ``mensaje``: lo que mostró Xubio.
    """
    salida = preparar_importacion_arca(page, operacion, ruta_zip, log=log)
    salida.update(importado=None, mensaje="")
    if not salida["boton_importar_habilitado"]:
        salida.update(importado=False, mensaje="Xubio no habilitó el botón «Importar» con este archivo.")
        return salida
    if not salida["producto_asignado"]:
        salida.update(importado=False, mensaje="No se pudo elegir «Producto más usado» en la asignación de producto: no se importó nada.")
        return salida

    marco = page.frame_locator(_IFRAME_ARCA)
    boton = marco.locator("button", has_text=re.compile(r"^\s*Importar\s*$")).first
    antes = set(_textos_visibles(page))
    # Un confirm() nativo también se acepta: la persona ya confirmó en la app.
    page.on("dialog", lambda d: d.accept())
    log("   -> Apretando «Importar» en Xubio...")
    al_importar()
    boton.click(timeout=10000)

    confirmado = False
    limite = time.monotonic() + espera_ms / 1000
    nuevos: list[str] = []
    while time.monotonic() < limite:
        page.wait_for_timeout(700)
        nuevos = [t for t in _textos_visibles(page) if t not in antes]
        try:
            decision = _resultado_importacion(marco)
        except Exception:
            decision = None  # la pantalla se estaba redibujando
        decision = decision or clasificar_respuesta(nuevos)
        if decision is not None:
            salida.update(importado=decision[0], mensaje=decision[1])
            break
        if not confirmado and _confirmar_si_pide(page, log):
            confirmado = True
            antes |= set(nuevos)
    if salida["importado"] is None and not salida["mensaje"]:
        salida["mensaje"] = nuevos[0] if nuevos else "Xubio no mostró ningún mensaje después de «Importar»."
    _guardar_resultado(page, log)
    if salida["importado"]:
        log(f"      [OK]: Xubio importó el archivo: «{salida['mensaje']}»")
    elif salida["importado"] is False:
        log(f"      [ERROR]: Xubio no importó el archivo: «{salida['mensaje']}»")
    else:
        log(f"      [AVISO]: No se reconoció la respuesta de Xubio: «{salida['mensaje']}». Revisá en Xubio si se importó.")
    return salida


# «Acciones > Importar > Desde Excel» del listado de comprobantes: un cuadro de
# Xubio (FAFPopup) con el archivo .xls (formato 2003) y el botón «Importar».
_LISTADOS = {"Compras": "/NXV/compras/comprobantes-de-compra", "Ventas": "/NXV/ventas/comprobantes-de-venta"}
_JS_POPUPS = r"""() => {
  const visible = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const textos = [];
  for (const el of document.querySelectorAll('.FAFPopup, #overDiv, [class*=Popup], [class*=popup]')) {
    if (!visible(el)) continue;
    const t = (el.innerText || '').replace(/\s+/g, ' ').trim();
    if (t && t.length < 1500 && !textos.includes(t)) textos.push(t);
  }
  return textos;
}"""


def _carteles(page: Page) -> list[str]:
    textos = _textos_visibles(page)
    try:
        for t in page.evaluate(_JS_POPUPS) or []:
            if t not in textos:
                textos.append(t)
    except Exception:
        pass
    return textos


def abrir_importacion_excel(page: Page, operacion: str, ruta_xls: str, log: Callable[[str], None] = print) -> dict:
    """Abre «Importar > Desde Excel» de la operación y carga el .xls, sin importar."""
    if operacion not in _LISTADOS:
        raise ValueError(f"Operación desconocida: {operacion}")
    log(f"   -> Xubio: {operacion} > Comprobantes > Acciones > Importar > Desde Excel...")
    page.goto(urljoin("https://xubio.com", _LISTADOS[operacion]))
    try:
        page.get_by_role("button", name="Rechazarlas todas").click(timeout=1500)
    except Exception:
        pass
    acciones = page.locator("button:visible, a:visible", has_text=re.compile(r"^\s*Acciones\s*$"))
    acciones.first.wait_for(timeout=config.PLAYWRIGHT_ESPERA_MS)
    acciones.first.click()
    page.locator("a:visible", has_text=re.compile(r"^\s*Importar\s*$")).first.click(timeout=10000)
    page.locator("li:visible", has_text=re.compile(r"Desde Excel", re.IGNORECASE)).first.click(timeout=10000)
    entrada = page.locator("input[name='FILE_importar_xlsFile']").first
    entrada.wait_for(state="attached", timeout=config.PLAYWRIGHT_ESPERA_MS)
    _poner_archivo(entrada, ruta_xls)
    log(f"      [OK]: Archivo cargado: {os.path.basename(ruta_xls)}")
    boton = page.locator("a[wdgname='AplicacionImportar']:visible").first
    return {"archivo_cargado": True, "boton_importar_habilitado": bool(boton.count())}


def importar_excel(
    page: Page,
    operacion: str,
    ruta_xls: str,
    log: Callable[[str], None] = print,
    espera_ms: int = ESPERA_RESULTADO_MS,
    al_importar: Callable[[], None] = lambda: None,
) -> dict:
    """Carga el .xls en «Importar desde Excel», aprieta «Importar» y lee la
    respuesta. Igual que `importar_arca`: ``importado`` True, False o None."""
    salida = abrir_importacion_excel(page, operacion, ruta_xls, log=log)
    salida.update(importado=None, mensaje="")
    if not salida["boton_importar_habilitado"]:
        salida.update(importado=False, mensaje="Xubio no mostró el botón «Importar».")
        return salida
    antes = set(_carteles(page))
    page.on("dialog", lambda d: d.accept())
    log("   -> Apretando «Importar» en Xubio...")
    al_importar()
    page.locator("a[wdgname='AplicacionImportar']:visible").first.click(timeout=10000)
    limite = time.monotonic() + espera_ms / 1000
    nuevos: list[str] = []
    confirmado = False
    while time.monotonic() < limite:
        page.wait_for_timeout(700)
        nuevos = [t for t in _carteles(page) if t not in antes]
        decision = clasificar_respuesta(nuevos)
        if decision is not None:
            salida.update(importado=decision[0], mensaje=decision[1])
            break
        if not confirmado and _confirmar_si_pide(page, log):
            confirmado = True
            antes |= set(nuevos)
    if salida["importado"] is None and not salida["mensaje"]:
        salida["mensaje"] = nuevos[0] if nuevos else "Xubio no mostró ningún mensaje después de «Importar»."
    _guardar_resultado(page, log)
    if salida["importado"]:
        log(f"      [OK]: Xubio importó el Excel: «{salida['mensaje']}»")
    elif salida["importado"] is False:
        log(f"      [ERROR]: Xubio no importó el Excel: «{salida['mensaje']}»")
    else:
        log(f"      [AVISO]: No se reconoció la respuesta de Xubio: «{salida['mensaje']}». Revisá en Xubio si se importó.")
    return salida


class SesionXubio:
    """Una sesión de Chrome ya logueada en Xubio.

    Se debe usar desde el hilo que la creó, con ``with``: al salir cierra Chrome.
    """

    def __init__(
        self,
        usuario: str,
        password: str,
        log: Callable[[str], None] = print,
        visible: bool | None = None,
    ) -> None:
        self.usuario = usuario or ""
        # None = lo que diga la configuración (oculto por defecto).
        self._visible = visible
        self._fuente_pass, self._pass_jit = como_fuente(password)
        self.log = log
        self._pw = None
        self._browser = None
        self._context = None
        self._page: Page | None = None
        self._matar_popup = None

    def abrir(self) -> "SesionXubio":
        if self._browser is not None:
            return self
        self._pw = sync_playwright().start()
        try:
            self._browser = lanzar(self._pw, visible=self._visible)
            self._context = nuevo_contexto(self._browser, self.log, accept_downloads=True)
            self._page = self._context.new_page()
            self._matar_popup = crear_matar_popup(self._page)
            login_xubio(
                self._page,
                self.usuario,
                (self._fuente_pass, self._pass_jit),
                self._matar_popup,
                log=self.log,
            )
        except Exception:
            self.cerrar()
            raise
        return self

    def cerrar(self) -> None:
        try:
            if self._browser is not None:
                self._browser.close()
        finally:
            if not self._pass_jit:
                self._fuente_pass().borrar()
            self._browser = None
            self._context = None
            self._page = None
            self._matar_popup = None
            if self._pw is not None:
                try:
                    self._pw.stop()
                except Exception:
                    pass
                self._pw = None

    def __enter__(self) -> "SesionXubio":
        return self.abrir()

    def __exit__(self, *exc) -> None:
        self.cerrar()

    def importar(self, cliente: str, operacion: str, ruta: str, al_importar: Callable[[], None] = lambda: None) -> dict:
        """En la empresa del cliente, importa el .zip de ARCA o el .xls del Conversor.
        ``al_importar`` se llama justo antes de apretar «Importar»: si algo falla antes,
        seguro no se cargó nada."""
        if self._page is None:
            raise RuntimeError("La sesión de Xubio no está abierta.")
        cambiar_empresa(self._page, cliente, self._matar_popup, log=self.log)
        accion = importar_excel if ruta.lower().endswith(".xls") else importar_arca
        return accion(self._page, operacion, ruta, log=self.log, al_importar=al_importar)
