"""Orquestación de sesiones de los bots.

Un job abre **una** sesión de ARCA por CUIT de ingreso y la reutiliza para todos
los clientes y pasos. Antes esto abría un navegador y hacía login por cada llamada
al bot (dos veces por cliente). Xubio no usa navegador: ver ``xubio_api``.

`GestorSesiones` se crea y se usa dentro del hilo que corre el job: Playwright
sync no permite tocar un navegador desde otro hilo. Al terminar el job se llama
a `cerrar()` y los navegadores quedan cerrados.
"""

from __future__ import annotations

from collections.abc import Callable

from playwright.sync_api import sync_playwright

from ..core.secreto import Secreto
from .arca import SesionArca

Log = Callable[[str], None]


class GestorSesiones:
    def __init__(self, log: Log = print) -> None:
        self.log = log
        self._arca: dict[tuple[str, str], SesionArca] = {}
        self._pw = None

    def _playwright(self):
        """Uno solo para todo el job: Playwright sync no deja arrancar un segundo
        en el mismo hilo («Sync API inside the asyncio loop»)."""
        if self._pw is None:
            self._pw = sync_playwright().start()
        return self._pw

    # -- ARCA --------------------------------------------------------------
    def arca(self, cuit_login: str, clave) -> SesionArca:
        """La sesión de ARCA para esas credenciales (se crea la primera vez).

        ``clave`` puede ser una fuente JIT (invocable) o un ``str``/``Secreto``.
        La sesión se indexa por CUIT y una huella efímera: nunca por la clave.
        """
        if callable(clave) and not isinstance(clave, Secreto):
            huella = "jit"
        else:
            huella = Secreto.de(clave).huella()
        clave_sesion = ((cuit_login or "").strip(), huella)
        sesion = self._arca.get(clave_sesion)
        if sesion is None:
            sesion = SesionArca(
                cuit_login, clave, log=self.log, playwright=self._playwright()
            )
            sesion.abrir()
            self._arca[clave_sesion] = sesion
        else:
            sesion.asegurar_sesion()
        return sesion

    # -- cierre ------------------------------------------------------------
    def cerrar(self) -> None:
        for sesion in list(self._arca.values()):
            try:
                sesion.cerrar()
            except Exception:
                pass
        self._arca.clear()
        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception:
                pass
            self._pw = None

    def __enter__(self) -> GestorSesiones:
        return self

    def __exit__(self, *exc) -> None:
        self.cerrar()
