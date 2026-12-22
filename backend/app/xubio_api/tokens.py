"""Los permisos (``access_token``) de la API, compartidos por todo el proceso.

Cada credencial tiene el suyo y su propio candado: si varios pedidos lo necesitan a la
vez, uno solo lo pide y los demás esperan; las otras cuentas no se frenan. También se
guarda cifrado en la base, así un reinicio no obliga a pedir otro.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

from ..core import base_xubio

logger = logging.getLogger("modulonuevo.xubio")  # va a backend.log


class Tokens:
    def __init__(self, guardar: bool = False) -> None:
        self._guardar = guardar
        self._memoria: dict[str, tuple[str, float]] = {}
        self._candados: dict[str, threading.Lock] = {}
        self._lock = threading.Lock()

    def _candado(self, cuenta: str) -> threading.Lock:
        with self._lock:
            return self._candados.setdefault(cuenta, threading.Lock())

    def _en_base(self, accion: Callable, *args):
        """La base es solo una ayuda: si falla, se pide un permiso nuevo y se sigue."""
        if not self._guardar:
            return None
        try:
            return accion(*args)
        except Exception as exc:
            logger.warning("Permisos de Xubio: no se pudo usar la base (%s).", type(exc).__name__)
            return None

    def obtener(self, cuenta: str, pedir: Callable[[], tuple[str, float]], rechazado: str = "") -> str:
        """El permiso vigente. ``pedir`` devuelve (token, cuándo vence, en segundos de época);
        ``rechazado`` es uno que Xubio acaba de no aceptar."""
        with self._candado(cuenta):
            guardado = self._memoria.get(cuenta) or self._en_base(base_xubio.leer_token, cuenta)
            if not guardado or guardado[1] <= time.time() or guardado[0] == rechazado:
                guardado = pedir()
                self._en_base(base_xubio.guardar_token, cuenta, *guardado)
            self._memoria[cuenta] = guardado
            return guardado[0]

    def olvidar(self, cuenta: str | None = None) -> None:
        """El de una cuenta o, sin cuenta, todos (al borrar las credenciales)."""
        with self._lock:
            if cuenta is None:
                self._memoria.clear()
            else:
                self._memoria.pop(cuenta, None)
        self._en_base(base_xubio.borrar_token, cuenta)


compartidos = Tokens(guardar=True)
