"""Versión nueva de la app de escritorio: la busca en GitHub Releases y la instala.

Al abrir, la app pregunta por el último release de GitHub. Si es más nuevo que el
instalado, avisa; con «Actualizar» baja ``ControlFCT-Setup.exe`` de ese release, lo
ejecuta en modo silencioso (se instala encima, con la misma barra de progreso de
siempre) y cierra la app para que el instalador pueda reemplazar los archivos. Al
terminar, el instalador la vuelve a abrir.

Solo instala en la app de escritorio empaquetada en Windows y con ningún control
corriendo. Solo baja de los releases del repo configurado.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

from ..core import config
from ..version import VERSION

REPO = os.getenv("MODULONUEVO_REPO_ACTUALIZACION", "OscarFlores18/ModuloNuevo")
ASSET = "ControlFCT-Setup.exe"
CACHE_S = 30 * 60
TIEMPO_S = 8

_lock = threading.Lock()
_cache: tuple[float, dict] | None = None
_estado: dict = {"estado": "inactivo", "porcentaje": 0, "mensaje": ""}


class ErrorActualizacion(Exception):
    def __init__(self, mensaje: str, status: int = 409):
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.status = status


def numero(version: str) -> tuple[int, ...]:
    """«v1.4.10» → (1, 4, 10). Lo que no es número no cuenta («dev» → ())."""
    return tuple(int(n) for n in re.findall(r"\d+", str(version or ""))[:4])


def es_mas_nueva(ultima: str, actual: str) -> bool:
    a, b = numero(ultima), numero(actual)
    return bool(a) and bool(b) and a > b


def puede_instalar() -> bool:
    return config.EMPAQUETADO and os.name == "nt"


def _pedir(url: str, tiempo: float = TIEMPO_S):
    pedido = urllib.request.Request(
        url, headers={"Accept": "application/vnd.github+json", "User-Agent": "ControlFCT-actualizador"}
    )
    return urllib.request.urlopen(pedido, timeout=tiempo)


def _url_valida(url: str) -> bool:
    return url.startswith(f"https://github.com/{REPO}/releases/download/") and url.endswith(f"/{ASSET}")


def _ultimo_release() -> dict:
    with _pedir(f"https://api.github.com/repos/{REPO}/releases/latest") as r:
        datos = json.loads(r.read().decode("utf-8"))
    asset = next((a for a in datos.get("assets") or [] if a.get("name") == ASSET), None)
    return {
        "ultima": str(datos.get("tag_name") or datos.get("name") or "").lstrip("vV"),
        "notas": str(datos.get("body") or "").strip()[:2000],
        "publicada": datos.get("published_at"),
        "pagina": datos.get("html_url"),
        "descarga": asset.get("browser_download_url") if asset else None,
        "tamano": int(asset.get("size") or 0) if asset else 0,
        # GitHub publica el SHA-256 de cada archivo del release («sha256:<hex>»).
        "sha256": _sha256_de(asset.get("digest") if asset else None),
    }


def _sha256_de(digest) -> str:
    """«sha256:ABC…» → «abc…»; otro formato o nada → «»."""
    algoritmo, _, valor = str(digest or "").partition(":")
    valor = valor.strip().lower()
    if algoritmo.lower() == "sha256" and re.fullmatch(r"[0-9a-f]{64}", valor):
        return valor
    return ""


def buscar(forzar: bool = False) -> dict:
    """¿Hay versión nueva? Sin internet o con GitHub caído: no hay (sin error)."""
    global _cache
    with _lock:
        if not forzar and _cache and time.monotonic() - _cache[0] < CACHE_S:
            release = _cache[1]
        else:
            try:
                release = _ultimo_release()
            except Exception:  # noqa: BLE001 - sin internet no se molesta a nadie
                release = {}
            _cache = (time.monotonic(), release)
    ultima = release.get("ultima") or ""
    return {
        "actual": VERSION,
        "ultima": ultima or None,
        "hay_nueva": es_mas_nueva(ultima, VERSION) and bool(release.get("descarga")),
        "notas": release.get("notas") or "",
        "publicada": release.get("publicada"),
        "pagina": release.get("pagina"),
        "tamano": release.get("tamano") or 0,
        "puede_instalar": puede_instalar(),
    }


def estado() -> dict:
    with _lock:
        return dict(_estado)


def _poner(**cambios) -> None:
    with _lock:
        _estado.update(cambios)


def instalar(hay_control_corriendo: bool, salir=None) -> dict:
    """Baja el instalador en segundo plano y, al terminar, lo ejecuta y cierra la app.
    ``salir``: cómo se cierra la app (por defecto, el proceso entero)."""
    if not puede_instalar():
        raise ErrorActualizacion("Solo la app de escritorio instalada se puede actualizar sola.", 400)
    if hay_control_corriendo:
        raise ErrorActualizacion("Hay un control corriendo: esperá a que termine para actualizar.")
    if estado()["estado"] in ("bajando", "instalando"):
        return estado()
    info = buscar(forzar=True)
    release = _cache[1] if _cache else {}
    url = release.get("descarga") or ""
    if not info["hay_nueva"] or not _url_valida(url):
        raise ErrorActualizacion("No hay una versión nueva para instalar.")
    sha256 = release.get("sha256") or ""
    if not sha256:
        # Sin la huella no se puede comprobar que el instalador sea el publicado.
        raise ErrorActualizacion(
            "GitHub no informó la huella (SHA-256) del instalador: bajalo a mano desde la página del release."
        )
    _poner(estado="bajando", porcentaje=0, mensaje=f"Bajando la versión {info['ultima']}…", version=info["ultima"])
    threading.Thread(target=_bajar_e_instalar, args=(url, sha256, salir), name="actualizacion", daemon=True).start()
    return estado()


def _bajar_e_instalar(url: str, sha256: str, salir) -> None:
    carpeta = Path(tempfile.mkdtemp(prefix="ControlFCT-actualizacion-"))
    destino = carpeta / ASSET
    try:
        with _pedir(url, tiempo=60) as r, open(destino, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            bajado = 0
            huella = hashlib.sha256()
            while bloque := r.read(1024 * 256):
                f.write(bloque)
                huella.update(bloque)
                bajado += len(bloque)
                if total:
                    _poner(porcentaje=min(99, int(bajado * 100 / total)))
        if total and destino.stat().st_size != total:
            raise OSError("la descarga quedó incompleta")
        if huella.hexdigest() != sha256:
            destino.unlink(missing_ok=True)
            raise OSError("el archivo bajado no coincide con el publicado (SHA-256 distinto)")
    except Exception as exc:  # noqa: BLE001
        _poner(estado="error", mensaje=f"No se pudo bajar la versión nueva: {exc}. Probá de nuevo más tarde.")
        return
    _poner(estado="instalando", porcentaje=100, mensaje="Instalando: la app se cierra y se vuelve a abrir sola.")
    try:
        subprocess.Popen(
            [str(destino), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"],
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            close_fds=True,
        )
    except OSError as exc:
        _poner(estado="error", mensaje=f"No se pudo abrir el instalador: {exc}.")
        return
    # Un momento para que la pantalla muestre «Instalando…»; después la app se
    # cierra para que el instalador pueda reemplazar sus archivos.
    time.sleep(2)
    (salir or (lambda: os._exit(0)))()
