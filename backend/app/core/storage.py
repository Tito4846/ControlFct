"""Persistencia en JSON.

Las credenciales (``arca.clave`` y ``xubio.secret_id`` de cada cliente en
``config.json``) se guardan **cifradas** con :mod:`core.crypto`
(cifrado de sobre: AES-256-GCM con una DEK por credencial, envuelta por la
KEK del KMS). La KEK nunca se escribe en estos archivos.

Separación de responsabilidades:

- El repositorio almacena y cifra al escribir, pero **nunca descifra**.
- La API solo usa las vistas ``listar_publico`` / ``obtener_publico`` y
  ``CredencialesXubioRepository.obtener`` (indicadores, sin secretos).
- El único que descifra es ``services.credenciales.ServicioCredenciales``.

Se mantiene el mismo formato de JSON que usaba la app de escritorio para que
ambas puedan convivir durante la migración.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .crypto import cifrar, migrar_valor
from .errors import ConfigInvalida
from .libro_propio import usa_libro_propio


class JsonStore:
    """Lectura/escritura atómica de un JSON."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()

    def read(self) -> dict[str, Any]:
        with self._lock:
            try:
                contenido = self.path.read_text(encoding="utf-8")
            except FileNotFoundError:
                return {}
            try:
                data = json.loads(contenido)
            except json.JSONDecodeError:
                return {}
            return data if isinstance(data, dict) else {}

    def write(self, data: dict[str, Any]) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporal = self.path.with_suffix(self.path.suffix + ".tmp")
            temporal.write_text(
                json.dumps(data, indent=4, ensure_ascii=False), encoding="utf-8"
            )
            # En Windows, un antivirus u OneDrive puede tener tomado el archivo un instante.
            for espera in (0.02, 0.05, 0.1, 0.2, 0.4, 0.8):
                try:
                    temporal.replace(self.path)
                    return
                except PermissionError:
                    time.sleep(espera)
            temporal.replace(self.path)


# Los secretos de cada cliente en config.json: (sección, campo).
_SECRETOS = (("arca", "clave"), ("xubio", "secret_id"))


def _cifrar_cliente(
    datos: dict[str, Any], existente: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Cifra los secretos (``arca.clave``, ``xubio.secret_id``) antes de escribir y
    conserva los anteriores si vienen vacíos."""
    guardados = dict(datos)
    arca = dict(guardados.get("arca") or {})
    clave = str(arca.get("clave") or "")
    if clave:
        arca["clave"] = cifrar(clave)
    elif existente:
        previa = (existente.get("arca") or {}).get("clave")
        if previa:
            arca["clave"] = str(previa)
    guardados["arca"] = arca
    xubio = dict(guardados.get("xubio") or {})
    xubio.pop("tiene_secreto", None)
    secreto = str(xubio.pop("secret_id", "") or "")
    previo = (existente or {}).get("xubio") or {}
    if secreto:
        xubio["secret_id"] = cifrar(secreto)
    elif previo.get("secret_id") and xubio.get("client_id") == previo.get("client_id"):
        # Con otro Client ID el secreto viejo ya no sirve: hay que cargar el nuevo.
        xubio["secret_id"] = str(previo["secret_id"])
    if xubio:
        guardados["xubio"] = xubio
    return guardados


def _vista_publica(datos: dict[str, Any], nombre: str = "") -> dict[str, Any]:
    """Copia sin secretos: en su lugar van los indicadores ``tiene_clave`` y ``tiene_secreto``."""
    salida = dict(datos)
    arca = dict(salida.get("arca") or {})
    tenia_clave = bool(str(arca.pop("clave", "") or "").strip())
    arca["tiene_clave"] = tenia_clave
    salida["arca"] = arca
    xubio = dict(salida.get("xubio") or {})
    xubio["tiene_secreto"] = bool(str(xubio.pop("secret_id", "") or "").strip())
    salida["xubio"] = xubio
    # Sin Xubio: el Libro IVA se carga a mano en Nuevo control.
    salida["libro_propio"] = usa_libro_propio(nombre, arca.get("cuit_representado", ""))
    return salida


class ClientesRepository:
    """Clientes + credenciales fiscales (config.json)."""

    def __init__(self, config_path: Path, xubio_cred_path: Path):
        self.store = JsonStore(config_path)
        self.xubio_cred_path = Path(xubio_cred_path)
        self._lock = threading.RLock()

    # -- lectura interna (cifrada, tal cual disco) -------------------------
    def _cargar(self) -> dict[str, Any]:
        with self._lock:
            data = self.store.read()
            data.setdefault("clientes", {})
            self._migrar_xubio_global(data)
            return data

    def _migrar_xubio_global(self, data: dict[str, Any]) -> None:
        """Mueve `xubio_global` a su archivo propio (una sola vez)."""
        if "xubio_global" not in data:
            return
        if not self.xubio_cred_path.exists():
            global_xubio = dict(data["xubio_global"])
            clave = str(global_xubio.get("pass") or "")
            global_xubio["pass"] = cifrar(clave) if clave else ""
            JsonStore(self.xubio_cred_path).write(global_xubio)
        del data["xubio_global"]
        self.store.write(data)

    def listar_cifrado(self) -> dict[str, dict[str, Any]]:
        """Datos completos con los secretos cifrados. Solo uso interno."""
        return dict(self._cargar().get("clientes", {}))

    def obtener_cifrado(self, nombre: str) -> dict[str, Any] | None:
        return self._cargar().get("clientes", {}).get(nombre)

    # -- lectura pública (sin secretos) ------------------------------------
    def listar_publico(self) -> dict[str, dict[str, Any]]:
        return {
            nombre: _vista_publica(datos if isinstance(datos, dict) else {}, nombre)
            for nombre, datos in self.listar_cifrado().items()
        }

    def obtener_publico(self, nombre: str) -> dict[str, Any] | None:
        datos = self.obtener_cifrado(nombre)
        return _vista_publica(datos, nombre) if isinstance(datos, dict) else None

    # -- escritura ---------------------------------------------------------
    def guardar(self, nombre: str, datos: dict[str, Any]) -> dict[str, Any]:
        nombre = nombre.strip()
        if not nombre:
            raise ConfigInvalida("El nombre del cliente no puede estar vacío")
        with self._lock:
            data = self._cargar()
            existente = data["clientes"].get(nombre)
            guardados = _cifrar_cliente(datos, existente)
            data["clientes"][nombre] = guardados
            data["clientes"] = dict(
                sorted(data["clientes"].items(), key=lambda kv: kv[0].casefold())
            )
            self.store.write(data)
        return guardados

    def renombrar(self, viejo: str, nuevo: str) -> dict[str, Any]:
        nuevo = nuevo.strip()
        if not nuevo:
            raise ConfigInvalida("El nombre del cliente no puede estar vacío")
        with self._lock:
            data = self._cargar()
            clientes = data["clientes"]
            if viejo not in clientes:
                raise ConfigInvalida(f"No existe el cliente '{viejo}'")
            if nuevo != viejo and nuevo in clientes:
                # Sin esto se pisaban los datos (y la clave fiscal) del otro cliente.
                raise ConfigInvalida(f"Ya hay un cliente llamado '{nuevo}'")
            datos = clientes.pop(viejo)
            clientes[nuevo] = datos
            data["clientes"] = dict(
                sorted(clientes.items(), key=lambda kv: kv[0].casefold())
            )
            self.store.write(data)
        return datos

    def eliminar(self, nombre: str) -> bool:
        with self._lock:
            data = self._cargar()
            if nombre not in data["clientes"]:
                return False
            del data["clientes"][nombre]
            self.store.write(data)
            return True

    def transformar_secretos(self, funcion: Callable[[str], str]) -> int:
        """Aplica ``funcion`` a cada secreto guardado. Devuelve cuántos cambiaron.

        Lo usan la migración (texto plano / v1 -> v2) y la rotación de la KEK.
        """
        with self._lock:
            data = self._cargar()
            cambios = 0
            for datos in data["clientes"].values():
                if not isinstance(datos, dict):
                    continue
                for seccion, campo in _SECRETOS:
                    grupo = datos.get(seccion)
                    valor = str(grupo.get(campo) or "") if isinstance(grupo, dict) else ""
                    if not valor:
                        continue
                    nuevo = funcion(valor)
                    if nuevo != valor:
                        grupo[campo] = nuevo
                        cambios += 1
            if cambios:
                self.store.write(data)
            return cambios

    def cifrar_pendientes(self) -> int:
        """Pasa a ``enc:v2`` las claves en texto plano o en ``enc:v1``."""
        return self.transformar_secretos(migrar_valor)

    def borrar_claves(self, nombre: str | None = None, seccion: str = "arca") -> int:
        """Borrado físico de la clave de ARCA (o, con ``seccion="xubio"``, del secreto
        de la API de Xubio) y su DEK, de uno o de todos.

        Se reescribe el JSON sin el campo: no queda marca de "borrado", el
        valor cifrado y su DEK envuelta desaparecen del archivo.
        """
        with self._lock:
            data = self._cargar()
            borradas = 0
            for clave_cliente, datos in data["clientes"].items():
                if nombre is not None and clave_cliente != nombre:
                    continue
                grupo = datos.get(seccion) if isinstance(datos, dict) else None
                if isinstance(grupo, dict) and grupo.pop(dict(_SECRETOS)[seccion], None):
                    borradas += 1
            if borradas:
                self.store.write(data)
            return borradas


class CredencialesXubioRepository:
    """El usuario y la contraseña de Xubio del bot (xubio_credenciales.json).

    Todo va por la API, con la credencial de cada cliente. Esto lo usa solo el bot que
    importa lo que la API no acepta (ver ``services.carga_hibrida``).

    ``obtener`` devuelve la vista pública (sin contraseña). El único que puede
    leer la contraseña cifrada es ``ServicioCredenciales``, vía
    ``obtener_cifrado``.
    """

    def __init__(self, path: Path):
        self.store = JsonStore(path)

    def obtener_cifrado(self) -> dict[str, Any]:
        """Datos tal cual disco (el ``pass`` puede estar cifrado o ser legado)."""
        data = self.store.read()
        return {
            "user": str(data.get("user", "")),
            "pass": str(data.get("pass", "")),
            "recordar": bool(data.get("recordar", False)),
        }

    def obtener(self) -> dict[str, Any]:
        """Vista pública: nunca incluye la contraseña."""
        datos = self.obtener_cifrado()
        return {
            "user": datos["user"],
            "recordar": datos["recordar"],
            "tiene_pass": bool(datos["pass"].strip()),
        }

    def guardar(self, user: str, password: str, recordar: bool) -> dict[str, Any]:
        """Guarda las credenciales cifradas.

        Si el frontend manda `recordar=True` con la contraseña vacía (porque
        nunca se le devolvió la guardada), se conserva la que ya estaba.
        """
        actual = self.obtener_cifrado()
        clave = (password or "").strip()
        if recordar and not clave:
            clave = actual["pass"]
        datos = {
            "user": user.strip() if recordar else "",
            "pass": cifrar(clave) if clave else "",
            "recordar": bool(recordar),
        }
        self.store.write(datos)
        return datos

    def transformar_secretos(self, funcion: Callable[[str], str]) -> int:
        """Aplica ``funcion`` a la contraseña guardada. Devuelve 1 o 0."""
        datos = self.obtener_cifrado()
        clave = datos["pass"]
        if not clave:
            return 0
        nueva = funcion(clave)
        if nueva == clave:
            return 0
        datos["pass"] = nueva
        self.store.write(datos)
        return 1

    def cifrar_pendientes(self) -> int:
        """Pasa a ``enc:v2`` la contraseña en texto plano o en ``enc:v1``."""
        return self.transformar_secretos(migrar_valor)

    def borrar(self) -> bool:
        """Borrado físico del usuario, la contraseña cifrada y su DEK."""
        tenia = bool(self.obtener_cifrado()["pass"])
        self.store.write({"user": "", "pass": "", "recordar": False})
        return tenia
