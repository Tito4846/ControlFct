"""Control de Facturas como app de escritorio de Windows.

Un solo proceso: FastAPI (que además sirve el build de Angular) corre en un hilo
en 127.0.0.1 (siempre el mismo puerto, si está libre), y pywebview abre una ventana nativa (WebView2,
el motor de Edge que ya trae Windows) apuntando a ese servidor. Al cerrar la
ventana se apaga el servidor (los bots y el worker se detienen limpio) y termina
el proceso.

La ventana aparece enseguida con «Abriendo…» y el backend (pandas, Playwright)
se carga detrás; cuando responde, la ventana pasa a la app. Si ya hay una
abierta, un segundo doble clic la trae al frente en vez de abrir otra.

    Desarrollo:   python desktop.py          (antes: cd frontend && npx ng build)
    Empaquetado:  .\\build_app.ps1  ->  dist\\ControlFCT\\ControlFCT.exe

Empaquetado (PyInstaller), los datos van a Documentos\\ControlFCT (ver
backend/app/core/config.py), nunca a la carpeta del .exe.
"""

from __future__ import annotations

import multiprocessing
import os
import socket
import sys
import threading
import time
import urllib.request

TITULO = "Control de Facturas"
ESPERA_MAX_S = 90
# Un mutex con nombre por sesión de Windows: si ya existe, hay otra ventana abierta.
MUTEX = "Local\\ControlFCT-una-sola-ventana"

PANTALLA_CARGA = """<!doctype html>
<html lang="es"><head><meta charset="utf-8"><style>
  html,body{height:100%;margin:0}
  body{display:flex;align-items:center;justify-content:center;flex-direction:column;gap:18px;
    font-family:"Segoe UI",system-ui,sans-serif;color:#fff;
    background:linear-gradient(135deg,#0f2a5c 0%,#1e40af 55%,#0e7490 100%)}
  h1{font-size:26px;font-weight:600;margin:0}
  p{margin:0;opacity:.8;font-size:14px}
  .v{position:fixed;bottom:14px;font-size:12px;opacity:.6}
  .r{width:38px;height:38px;border:4px solid rgba(255,255,255,.25);border-top-color:#fff;
    border-radius:50%;animation:g 0.9s linear infinite}
  @keyframes g{to{transform:rotate(360deg)}}
</style></head><body>
  <div class="r"></div>
  <h1>Control de Facturas</h1>
  <p>Abriendo…</p>
  <p class="v">__VERSION__</p>
</body></html>"""


def _texto_version() -> str:
    """«Versión 1.1.0 · armada el 20/11/2026 14:30» (liviano: no carga el backend)."""
    from backend.app.version import COMPILADO, VERSION

    return f"Versión {VERSION}" + (f" · armada el {COMPILADO}" if COMPILADO else "")


def _salidas_sin_consola() -> None:
    """Con --noconsole, sys.stdout/stderr son None y cualquier print o log a
    consola rompe (uvicorn, Playwright). Se mandan a nul."""
    nulo = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115 - vive lo que vive el proceso
    if sys.stdout is None:
        sys.stdout = nulo
    if sys.stderr is None:
        sys.stderr = nulo


def _ya_hay_una_abierta() -> bool:
    """True si otra instancia tiene el mutex; en ese caso trae su ventana al frente.

    El handle del mutex queda abierto (en `_MUTEX_HANDLE`) mientras vive el
    proceso; Windows lo libera solo al salir."""
    if os.name != "nt":
        return False
    import ctypes

    kernel32 = ctypes.windll.kernel32
    user32 = ctypes.windll.user32
    global _MUTEX_HANDLE
    _MUTEX_HANDLE = kernel32.CreateMutexW(None, False, MUTEX)
    if kernel32.GetLastError() != 183:  # ERROR_ALREADY_EXISTS
        return False
    hwnd = user32.FindWindowW(None, TITULO)
    if hwnd:
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE: si estaba minimizada
        user32.SetForegroundWindow(hwnd)
    return True


_MUTEX_HANDLE = None


# Siempre el mismo puerto: la ventana guarda lo del navegador (localStorage: el
# recorrido ya visto, filtros, tildes) por dirección, y con un puerto distinto en
# cada apertura se perdía todo. Si está ocupado, prueba los siguientes y, como
# último recurso, uno cualquiera.
PUERTOS_FIJOS = (48517, 48518, 48519)


def _puerto_libre() -> int:
    """El primer puerto fijo libre en 127.0.0.1; si no hay, uno que dé el sistema."""
    for puerto in PUERTOS_FIJOS:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", puerto))
            except OSError:
                continue
            return puerto
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _esperar_servidor(url: str, servidor_vivo) -> bool:
    """True cuando /health responde; False si el servidor murió o pasó el tiempo."""
    limite = time.monotonic() + ESPERA_MAX_S
    while time.monotonic() < limite:
        if not servidor_vivo():
            return False
        try:
            with urllib.request.urlopen(f"{url}/health", timeout=2) as r:
                if r.status == 200:
                    return True
        except OSError:
            pass
        time.sleep(0.15)
    return False


def _avisar_error(texto: str) -> None:
    """Sin consola no hay dónde leer un error: se muestra una ventana de Windows."""
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, texto, TITULO, 0x10)
    except Exception:
        print(texto, file=sys.stderr)


# Los archivos que bajó la app en esta sesión: el panel de la última descarga solo
# puede abrir estos (no cualquier ruta que le pase la página).
_DESCARGADOS: set[str] = set()


def _descargado(ruta: str) -> str | None:
    ruta = os.path.normcase(os.path.abspath(str(ruta or "")))
    return ruta if ruta in _DESCARGADOS and os.path.isfile(ruta) else None


# Notificación de Windows (la de abajo a la derecha). Sale con el nombre y el ícono
# de la app usando su identificador del menú Inicio: en una app instalada es la
# ruta del .exe; en desarrollo, el de PowerShell.
_AUMID_POWERSHELL = "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe"

_SCRIPT_NOTIFICACION = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$xml = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('__XML__'))
$doc = New-Object Windows.Data.Xml.Dom.XmlDocument
$doc.LoadXml($xml)
$toast = New-Object Windows.UI.Notifications.ToastNotification $doc
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('__AUMID__').Show($toast)
"""


def _xml_notificacion(titulo: str, texto: str) -> str:
    from xml.sax.saxutils import escape

    return (
        "<toast><visual><binding template=\"ToastGeneric\">"
        f"<text>{escape(titulo)}</text><text>{escape(texto)}</text>"
        "</binding></visual></toast>"
    )


def _script_notificacion(titulo: str, texto: str, aumid: str) -> str:
    import base64

    xml = base64.b64encode(_xml_notificacion(titulo, texto).encode("utf-8")).decode("ascii")
    return _SCRIPT_NOTIFICACION.replace("__XML__", xml).replace("__AUMID__", aumid.replace("'", "''"))


def _notificar_windows(titulo: str, texto: str) -> bool:
    """Muestra la notificación sin abrir ninguna ventana (PowerShell oculto)."""
    if os.name != "nt":
        return False
    import base64
    import subprocess

    aumid = sys.executable if getattr(sys, "frozen", False) else _AUMID_POWERSHELL
    codificado = base64.b64encode(_script_notificacion(titulo, texto, aumid).encode("utf-16-le")).decode("ascii")
    try:
        subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-EncodedCommand", codificado],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return False
    return True


class _ApiVentana:
    """Lo que la página puede pedirle a la ventana (``window.pywebview.api``)."""

    def abrir_descarga(self, ruta: str = "") -> bool:
        """Abre con su programa (Excel) un archivo que bajó la app."""
        archivo = _descargado(ruta)
        if not archivo or os.name != "nt":
            return False
        os.startfile(archivo)
        return True

    def mostrar_descarga(self, ruta: str = "") -> bool:
        """Abre la carpeta del archivo con el archivo marcado."""
        archivo = _descargado(ruta)
        if not archivo or os.name != "nt":
            return False
        import subprocess

        # Como texto y con las comillas solo en la ruta: en una lista, Python encierra todo
        # («"/select,C:\Mis cosas\a.xlsx"») y el Explorador abre Documentos.
        subprocess.Popen(f'explorer /select,"{archivo}"')
        return True

    def avisar(self, titulo: str = "", texto: str = "") -> bool:
        """Terminó un control: si la ventana no está al frente, sale una notificación
        de Windows con el resumen y el ícono de la barra de tareas parpadea hasta que
        se la abre (FlashWindowEx)."""
        if os.name != "nt":
            return False
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, TITULO)
        if not hwnd or user32.GetForegroundWindow() == hwnd:
            return False
        _notificar_windows(titulo or TITULO, texto)

        class FLASHWINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.UINT),
                ("hwnd", wintypes.HWND),
                ("dwFlags", wintypes.DWORD),
                ("uCount", wintypes.UINT),
                ("dwTimeout", wintypes.DWORD),
            ]

        # FLASHW_ALL | FLASHW_TIMERNOFG: parpadea hasta que la ventana pasa al frente.
        info = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, 0x3 | 0xC, 0, 0)
        user32.FlashWindowEx(ctypes.byref(info))
        return True


class _Backend:
    """FastAPI en un hilo. Se arranca con la ventana ya visible (`arrancar`)."""

    def __init__(self) -> None:
        self.servidor = None
        self.hilo: threading.Thread | None = None

    def arrancar(self, ventana) -> None:
        # Importar recién acá (tarda: pandas, Playwright) con la pantalla de
        # carga ya a la vista. config.py decide las carpetas (Documentos\ControlFCT).
        try:
            import uvicorn

            from backend.app.core import config
            from backend.app.main import app
        except Exception as exc:  # noqa: BLE001 - sin consola, se avisa y se cierra
            _avisar_error(f"No se pudo iniciar Control de Facturas.\n\n{exc}")
            ventana.destroy()
            return

        puerto = _puerto_libre()
        url = f"http://127.0.0.1:{puerto}"
        self.servidor = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=puerto,
                log_config=None,  # sin handlers de consola: el backend ya escribe en LOG_DIR
                log_level="warning",
                access_log=False,
                lifespan="on",
            )
        )
        self.hilo = threading.Thread(target=self.servidor.run, name="uvicorn", daemon=True)
        self.hilo.start()

        if not _esperar_servidor(url, self.hilo.is_alive):
            _avisar_error(
                "No se pudo iniciar Control de Facturas.\n\n"
                f"Revisá el registro en:\n{config.LOG_DIR}"
            )
            ventana.destroy()
            return
        ventana.load_url(url)

    def detener(self) -> None:
        if self.servidor is not None:
            self.servidor.should_exit = True
        if self.hilo is not None:
            self.hilo.join(timeout=15)


def _carpeta_webview():
    """Misma carpeta de datos que el backend, sin importarlo (eso es lo lento)."""
    from pathlib import Path

    env = os.getenv("MODULONUEVO_DATA_DIR")
    if env:
        return Path(env) / "webview"
    if getattr(sys, "frozen", False):
        return Path.home() / "Documents" / "ControlFCT" / "data" / "webview"
    return Path(__file__).resolve().parent / "backend" / "data" / "webview"


# --- Descargas -----------------------------------------------------------------------
# Varias descargas seguidas (p. ej. «Descargar todos» del conversor) van a la carpeta
# elegida para la primera, sin volver a preguntar.
RAFAGA_S = 4.0


def _carpeta_descargas() -> str:
    from pathlib import Path

    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders"
        ) as clave:
            return winreg.QueryValueEx(clave, "{374DE290-123F-4565-9164-39C4925E467B}")[0]
    except Exception:  # noqa: BLE001 - sin registro, la de siempre
        return str(Path.home() / "Downloads")


def _ruta_libre(carpeta: str, nombre: str) -> str:
    """`carpeta/nombre`, o `nombre (2).ext`, `(3)`… si ya existe (no pisar nada sin preguntar)."""
    from pathlib import Path

    destino = Path(carpeta) / nombre
    n = 2
    while destino.exists():
        destino = Path(carpeta) / f"{Path(nombre).stem} ({n}){Path(nombre).suffix}"
        n += 1
    return str(destino)


def _js_aviso_descarga(nombre: str, ruta: str, ok: bool, tamano: int = 0) -> str:
    import json

    return (
        "window.__descargaTerminada && window.__descargaTerminada("
        f"{json.dumps(nombre)}, {json.dumps(ruta)}, {'true' if ok else 'false'}, {int(tamano)})"
    )


def _instalar_descargas() -> None:
    """Reemplaza cómo pywebview maneja las descargas en WebView2.

    - Pregunta dónde guardar y RESPETA lo elegido. pywebview abría «Guardar como»
      adentro del evento sin diferirlo; WebView2 no esperaba la respuesta y el
      archivo terminaba en Descargas aunque se eligiera otra carpeta.
    - Sin el panel de descargas de Edge (`Handled`): se apilaban todas las
      descargas. En su lugar la página muestra un panel con la última, con
      «Abrir» y «Mostrar en carpeta» (`window.__descargaTerminada`).
    - La próxima vez el diálogo abre en la última carpeta elegida.
    """
    import threading as _th

    from webview import settings as webview_settings
    from webview.platforms import edgechromium as edge

    WinForms = edge.WinForms
    estado = {"carpeta": None, "hasta": 0.0}

    def avisar(ventana, nombre: str, ruta: str, ok: bool) -> None:
        tamano = 0
        if ok:
            _DESCARGADOS.add(os.path.normcase(os.path.abspath(ruta)))
            try:
                tamano = os.path.getsize(ruta)
            except OSError:
                pass
        # Fuera del hilo de la interfaz: run_js espera y desde acá se trabaría.
        _th.Thread(target=lambda: ventana.run_js(_js_aviso_descarga(nombre, ruta, ok, tamano)), daemon=True).start()

    def seguir(self, operacion, nombre: str) -> None:
        def cambio(_sender, _args):
            nombre_estado = str(operacion.State)
            if nombre_estado in ("Completed", "Interrupted"):
                avisar(self.pywebview_window, nombre, str(operacion.ResultFilePath), nombre_estado == "Completed")

        operacion.StateChanged += cambio

    def on_download_starting(self, sender, args):
        if not webview_settings["ALLOW_DOWNLOADS"]:
            args.Cancel = True
            return
        args.Handled = True  # sin el panel de descargas de Edge
        nombre = os.path.basename(str(args.ResultFilePath))

        if estado["carpeta"] and time.monotonic() < estado["hasta"]:
            args.ResultFilePath = _ruta_libre(estado["carpeta"], nombre)
            estado["hasta"] = time.monotonic() + RAFAGA_S
            seguir(self, args.DownloadOperation, nombre)
            return

        diferido = args.GetDeferral()

        def preguntar():
            try:
                dialogo = WinForms.SaveFileDialog()
                dialogo.Title = "Guardar archivo"
                dialogo.InitialDirectory = estado["carpeta"] or _carpeta_descargas()
                dialogo.FileName = nombre
                ext = os.path.splitext(nombre)[1]
                dialogo.Filter = (f"Archivo {ext}|*{ext}|" if ext else "") + "Todos los archivos (*.*)|*.*"
                dialogo.OverwritePrompt = True
                if dialogo.ShowDialog(self.form) == WinForms.DialogResult.OK:
                    args.ResultFilePath = dialogo.FileName
                    estado["carpeta"] = os.path.dirname(str(dialogo.FileName))
                    estado["hasta"] = time.monotonic() + RAFAGA_S
                    seguir(self, args.DownloadOperation, nombre)
                else:
                    args.Cancel = True
                    estado["hasta"] = 0.0
            except Exception:  # noqa: BLE001 - que la descarga no quede colgada
                args.Cancel = True
            finally:
                diferido.Complete()

        # Después de devolver el evento (diferido): el diálogo modal adentro del
        # evento es justo lo que hacía que WebView2 ignorara la ruta elegida.
        self.form.BeginInvoke(edge.Action(preguntar))

    edge.EdgeChrome.on_download_starting = on_download_starting


def _ruta_chrome() -> str | None:
    """chrome.exe de Google Chrome (en Archivos de programa o instalado solo para el usuario)."""
    if os.name != "nt":
        return None
    bases = (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"), os.environ.get("LOCALAPPDATA"))
    for base in filter(None, bases):
        ruta = os.path.join(base, "Google", "Chrome", "Application", "chrome.exe")
        if os.path.isfile(ruta):
            return ruta
    try:  # Instalado en otra carpeta: lo dice el registro («App Paths»).
        import winreg

        for raiz in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(raiz, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe") as clave:
                    ruta = winreg.QueryValue(clave, None)
            except OSError:
                continue
            if ruta and os.path.isfile(ruta):
                return ruta
    except ImportError:
        pass
    return None


def _usar_chrome() -> None:
    """Lo que la app abre en el navegador (links externos como Gmail, ARCA o Xubio) va
    siempre a Google Chrome, no al navegador predeterminado de Windows (que suele ser
    Edge). pywebview y el resto usan `webbrowser.open`: Chrome queda como preferido.
    Sin Chrome instalado, sigue el predeterminado."""
    import webbrowser

    if ruta := _ruta_chrome():
        webbrowser.register("chrome-app", None, webbrowser.BackgroundBrowser(ruta), preferred=True)


def main() -> int:
    _salidas_sin_consola()
    if _ya_hay_una_abierta():
        return 0

    import webview

    _usar_chrome()
    if os.name == "nt":
        _instalar_descargas()

    # Descargas de la página (Excel, .zip) y links externos (Gmail) en el navegador.
    webview.settings["ALLOW_DOWNLOADS"] = True
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True

    backend = _Backend()
    ventana = webview.create_window(
        TITULO,
        html=PANTALLA_CARGA.replace("__VERSION__", _texto_version()),
        width=1280,
        height=800,
        min_size=(1024, 680),
        text_select=True,
        js_api=_ApiVentana(),
    )
    # Bloquea hasta que se cierra la ventana; `arrancar` corre en otro hilo con
    # la ventana ya abierta. private_mode=False: sessionStorage y localStorage
    # (tildes, filtros) duran entre aperturas.
    webview.start(
        backend.arrancar,
        ventana,
        private_mode=False,
        storage_path=str(_carpeta_webview()),
    )

    # Ventana cerrada: se apaga el servidor (lifespan detiene el worker y los bots).
    backend.detener()
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    code = main()
    import logging

    logging.shutdown()  # vuelca el log antes de salir
    # Un hilo de un bot colgado no puede retener el proceso después de cerrar la ventana.
    os._exit(code)
