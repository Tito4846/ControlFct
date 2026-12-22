"""El HTTP de la API de Xubio 1.1: token OAuth2, páginas, reintentos y errores."""

from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from typing import Any

from ..core.errors import BotError, LoginError
from ..core.secreto import Secreto
from .tokens import Tokens

BASE = "https://xubio.com/API/1.1"
ESPERA_S = 60
INTENTOS = 3
POR_PAGINA = 100
MAX_PAGINAS = 2000
# El token dura una hora: se pide otro un rato antes.
MARGEN_TOKEN_S = 120

Log = Callable[[str], None]


class ErrorXubio(BotError):
    """La API contestó con un error (o no se pudo hablar con ella)."""

    code = "xubio_api"

    def __init__(self, mensaje: str, *, status: int = 0, detalle: Any = None):
        super().__init__(mensaje, detalle=detalle)
        self.status = status


class RespuestaDudosa(ErrorXubio):
    """Se mandó algo para crear y no se sabe si Xubio lo guardó: no repetir a ciegas."""

    code = "xubio_api_dudoso"


class _SinRedirecciones(urllib.request.HTTPRedirectHandler):
    """La credencial no se manda a otra dirección."""

    def redirect_request(self, *args, **kwargs):
        return None


_abrir = urllib.request.build_opener(_SinRedirecciones()).open


def _espera(intento: int, cabeceras=None) -> None:
    pedida = (cabeceras.get("Retry-After") if cabeceras else "") or ""
    time.sleep(min(30.0, float(pedida)) if pedida.strip().isdigit() else 1.5 * intento)


def _motivo(cuerpo: bytes) -> str:
    """Lo que explica Xubio en el error, corto."""
    texto = cuerpo.decode("utf-8", errors="replace").strip()
    try:
        datos = json.loads(texto)
    except ValueError:
        return "" if texto.startswith("<") else " ".join(texto.split())[:300]
    if isinstance(datos, dict):
        for clave in ("description", "error_description", "mensaje", "message", "error"):
            if datos.get(clave):
                return " ".join(str(datos[clave]).split())[:300]
    return " ".join(str(datos).split())[:300]


class ClienteXubio:
    """Una empresa de Xubio. ``secreto`` puede ser el valor o una función que lo da en
    el momento (así se descifra solo cuando hace falta pedir un token)."""

    def __init__(
        self, client_id: str, secreto: str | Secreto | Callable[[], Secreto], log: Log = print,
        tokens: Tokens | None = None, cuenta: str = "",
    ):
        self._client_id = (client_id or "").strip()
        self._secreto = secreto
        self.log = log
        # Compartidos entre pedidos si se da ``cuenta`` (ver ``tokens``); si no, propios.
        self._tokens = tokens if tokens is not None and cuenta else Tokens()
        self._cuenta = cuenta

    def __repr__(self) -> str:
        return "ClienteXubio(***)"

    # -- token --------------------------------------------------------------
    def _pedir_token(self) -> tuple[str, float]:
        del_momento = callable(self._secreto)
        secreto = self._secreto() if del_momento else Secreto.de(self._secreto)
        try:
            with secreto.revelar() as clave:
                par = base64.b64encode(f"{self._client_id}:{clave}".encode()).decode("ascii")
        finally:
            if del_momento:
                secreto.borrar()
        try:
            datos = self._enviar(
                "POST", "/TokenEndpoint", b"grant_type=client_credentials",
                {"Authorization": f"Basic {par}", "Content-Type": "application/x-www-form-urlencoded"},
                repetible=True,
            )
        except ErrorXubio as exc:
            if exc.status in (400, 401, 403):
                raise LoginError(
                    "Xubio no aceptó la credencial de la API de este cliente: revisá el Client ID y el Secret ID en Clientes."
                ) from None
            raise
        token = datos.get("access_token") if isinstance(datos, dict) else ""
        if not token:
            raise LoginError("Xubio no entregó el permiso de la API: revisá el Client ID y el Secret ID en Clientes.")
        try:
            dura = float(datos.get("expires_in") or 3600)
        except (TypeError, ValueError):
            dura = 3600.0
        return str(token), time.time() + max(60.0, dura - MARGEN_TOKEN_S)

    def olvidar_token(self) -> None:
        """Que el próximo pedido use la credencial (para probarla de verdad)."""
        self._tokens.olvidar(self._cuenta)

    # -- pedidos ------------------------------------------------------------
    def _enviar(self, metodo: str, camino: str, cuerpo: bytes | None, cabeceras: dict, *, repetible: bool) -> Any:
        """Un pedido. Los que no crean nada se repiten si Xubio falla o corta."""
        intento = 0
        while True:
            intento += 1
            pedido = urllib.request.Request(BASE + camino, data=cuerpo, method=metodo, headers={"Accept": "application/json", **cabeceras})
            try:
                with _abrir(pedido, timeout=ESPERA_S) as r:
                    crudo = r.read()
                break
            except urllib.error.HTTPError as exc:
                motivo = _motivo(exc.read() or b"")
                # 429 es «esperá»: Xubio no procesó nada, se puede repetir siempre.
                if intento < INTENTOS and (exc.code == 429 or (repetible and exc.code >= 500)):
                    _espera(intento, exc.headers)
                    continue
                # 501 es «eso no lo hago»: seguro no guardó nada.
                if exc.code >= 500 and exc.code != 501 and not repetible:
                    raise RespuestaDudosa(
                        f"Xubio falló al guardar (HTTP {exc.code}){': ' + motivo if motivo else ''}.", status=exc.code
                    ) from None
                raise ErrorXubio(
                    f"Xubio contestó con un error (HTTP {exc.code}){': ' + motivo if motivo else ''}.", status=exc.code
                ) from None
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                if repetible and intento < INTENTOS:
                    _espera(intento)
                    continue
                razon = str(getattr(exc, "reason", "") or exc) or type(exc).__name__
                if not repetible:
                    raise RespuestaDudosa(f"Se cortó la conexión con Xubio mientras guardaba ({razon}).") from None
                if "timed out" in razon.lower():
                    raise ErrorXubio(f"Xubio no respondió a tiempo (se esperó {ESPERA_S} s, {INTENTOS} veces).") from None
                raise ErrorXubio(f"No hubo conexión con Xubio: {razon}") from None
        if not crudo.strip():
            return {}
        try:
            return json.loads(crudo.decode("utf-8", errors="replace"))
        except ValueError:
            clase = ErrorXubio if repetible else RespuestaDudosa
            raise clase("Xubio contestó algo que no se pudo leer.") from None

    def pedir(self, metodo: str, camino: str, datos: dict | None = None, **parametros) -> Any:
        parametros = {k: v for k, v in parametros.items() if v not in (None, "")}
        if parametros:
            camino += "?" + urllib.parse.urlencode(parametros)
        cuerpo = None if datos is None else json.dumps(datos, ensure_ascii=False).encode("utf-8")
        token = ""
        for vez in (1, 2):
            token = self._tokens.obtener(self._cuenta, self._pedir_token, rechazado=token)
            cabeceras = {"Authorization": f"Bearer {token}"}
            if cuerpo is not None:
                cabeceras["Content-Type"] = "application/json; charset=utf-8"
            try:
                return self._enviar(metodo, camino, cuerpo, cabeceras, repetible=metodo == "GET")
            except ErrorXubio as exc:
                # Token vencido: Xubio no llegó a hacer nada, se repite con uno nuevo.
                if exc.status == 401 and vez == 1:
                    continue
                if exc.status in (401, 403):
                    raise LoginError(
                        "La credencial de la API de Xubio no tiene permiso para esto: revisala en Clientes y en la App Cliente de Xubio."
                    ) from None
                raise

    def obtener(self, camino: str, **parametros) -> Any:
        return self.pedir("GET", camino, **parametros)

    def crear(self, camino: str, datos: dict) -> dict:
        r = self.pedir("POST", camino, datos)
        return r if isinstance(r, dict) else {}

    def lista(self, camino: str, **parametros) -> list[dict]:
        """Las listas cortas, sin páginas."""
        r = self.obtener(camino, **parametros)
        if isinstance(r, dict):
            r = r.get("registros") or []
        return [x for x in r or [] if isinstance(x, dict)]

    def paginas(self, camino: str, limite: int = POR_PAGINA, **parametros) -> Iterator[dict]:
        """Todos los registros. Se avanza por el total y no por lo que trae cada página:
        Xubio puede saltear registros y devolver una página más corta."""
        for pagina in range(1, MAX_PAGINAS + 1):
            r = self.obtener(camino, pagina=pagina, limitePagina=limite, **parametros)
            if not isinstance(r, dict) or not isinstance(r.get("registros"), list):
                raise ErrorXubio("Xubio contestó una lista con un formato que no se esperaba.")
            yield from (x for x in r["registros"] if isinstance(x, dict))
            info = r.get("paginado") or {}
            por_pagina = int(info.get("limitePorPagina") or limite)
            total = info.get("totalDeRegistros")
            if (pagina * por_pagina >= int(total)) if total is not None else len(r["registros"]) < por_pagina:
                return
        raise ErrorXubio("Xubio devolvió demasiadas páginas: se cortó para no traer datos a medias.")
