"""Base de datos de la versión web (``DATABASE_URL``).

En la PC (app de escritorio) no se usa: todo sigue en archivos. En un servidor como
Render el disco se borra en cada deploy, así que ahí la base guarda:

- ``controles``: el historial (una fila por control, con todo su detalle en JSON).
- ``archivos``: los Excel/CSV/ZIP que generó cada control.
- ``datos_app``: copia de los archivos de ``DATA_DIR`` (clientes, llavero, ajustes…).
- ``xubio_*``: lo que se subió a Xubio (ver :mod:`core.base_xubio`).
- ``usuarios``, ``sesiones`` y ``pases``: el ingreso (ver :mod:`core.ingreso`).

El contenido de ``archivos`` y ``datos_app`` va cifrado con una clave que sale de
``MODULONUEVO_MASTER_KEY``: con la base sola no se pueden leer las claves fiscales.
Si esa clave se pierde o se cambia, lo guardado no se puede volver a abrir.

PostgreSQL en producción; ``sqlite:///ruta`` para los tests y para probar en la PC.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import config
from .errors import ConfigInvalida

_TABLAS = (
    """CREATE TABLE IF NOT EXISTS controles (
        id TEXT PRIMARY KEY, creada TEXT NOT NULL, estado TEXT NOT NULL,
        usuario TEXT NOT NULL, datos TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS controles_creada ON controles (creada)",
    """CREATE TABLE IF NOT EXISTS archivos (
        control TEXT NOT NULL REFERENCES controles (id) ON DELETE CASCADE,
        cliente INTEGER NOT NULL, nombre TEXT NOT NULL,
        huella TEXT NOT NULL, contenido {blob} NOT NULL,
        PRIMARY KEY (control, cliente, nombre))""",
    """CREATE TABLE IF NOT EXISTS datos_app (
        nombre TEXT PRIMARY KEY, huella TEXT NOT NULL, contenido {blob} NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS usuarios (
        usuario TEXT PRIMARY KEY, nombre TEXT NOT NULL, clave TEXT NOT NULL,
        perfil TEXT NOT NULL, activo INTEGER NOT NULL DEFAULT 1)""",
    """CREATE TABLE IF NOT EXISTS sesiones (
        token TEXT PRIMARY KEY, usuario TEXT NOT NULL, nombre TEXT NOT NULL,
        perfil TEXT NOT NULL, origen TEXT NOT NULL, expira BIGINT NOT NULL)""",
    "CREATE TABLE IF NOT EXISTS pases (id TEXT PRIMARY KEY, expira BIGINT NOT NULL)",
)


def activa() -> bool:
    return bool(config.DATABASE_URL)


class _Conexion:
    """Lo mínimo en común entre psycopg y sqlite3: las consultas van con ``?``."""

    def __init__(self, cruda, postgres: bool) -> None:
        self._cruda = cruda
        self._postgres = postgres

    def ejecutar(self, sql: str, *valores):
        return self._cruda.execute(sql.replace("?", "%s") if self._postgres else sql, valores)


@contextmanager
def conexion(url: str = "") -> Iterator[_Conexion]:
    """Una transacción: se confirma al salir bien y se deshace si algo falla."""
    url = url or config.DATABASE_URL
    if url.startswith("sqlite:///"):
        cruda = sqlite3.connect(url.removeprefix("sqlite:///"), timeout=15)
        cruda.execute("PRAGMA foreign_keys = ON")
        postgres = False
    elif url.startswith(("postgres://", "postgresql://")):
        import psycopg  # solo en el servidor (backend/requirements-web.txt)

        cruda = psycopg.connect(url, connect_timeout=10)
        postgres = True
    else:
        raise ConfigInvalida("DATABASE_URL tiene que empezar con postgresql:// (o sqlite:/// para probar).")
    try:
        yield _Conexion(cruda, postgres)
        cruda.commit()
    except BaseException:
        cruda.rollback()
        raise
    finally:
        cruda.close()


def preparar() -> None:
    """Crea las tablas que falten (y corta si falta la clave maestra)."""
    _clave()
    blob = "BLOB" if config.DATABASE_URL.startswith("sqlite") else "BYTEA"
    with conexion() as c:
        for sql in _TABLAS:
            c.ejecutar(sql.format(blob=blob))


# --- Cifrado de lo que se guarda ------------------------------------------------


def _clave() -> bytes:
    secreto = os.getenv("MODULONUEVO_MASTER_KEY", "").strip()
    if len(secreto) < 32:
        raise ConfigInvalida(
            "Con base de datos hace falta MODULONUEVO_MASTER_KEY (32 caracteres o más): cifra lo que se guarda."
        )
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"control-fct-base-v1").derive(secreto.encode())


def _cerrar(datos: bytes, lugar: str) -> bytes:
    nonce = os.urandom(12)
    return nonce + AESGCM(_clave()).encrypt(nonce, datos, lugar.encode())


def _abrir(guardado, lugar: str) -> bytes:
    crudo = bytes(guardado)
    try:
        return AESGCM(_clave()).decrypt(crudo[:12], crudo[12:], lugar.encode())
    except InvalidTag as exc:
        raise ConfigInvalida(
            "Lo guardado en la base no se puede abrir con esta MODULONUEVO_MASTER_KEY: "
            "tiene que ser la misma con la que se guardó."
        ) from exc


def _huella(datos: bytes) -> str:
    return hashlib.sha256(datos).hexdigest()


# --- Copia de DATA_DIR ----------------------------------------------------------

# Lo que ya tiene su tabla o no hace falta conservar.
_NO_SE_COPIA = {"ejecuciones", "webview", "salidas", "logs"}
_lock = threading.Lock()
# nombre -> (mtime, tamaño, huella) de lo último que se guardó. Es None hasta que se
# trajo lo de la base: sin eso no se guarda nada (pisaría lo bueno con una carpeta vacía).
_copiados: dict[str, tuple[int, int, str]] | None = None


def _archivos_de_datos() -> dict[str, Path]:
    raiz = Path(config.DATA_DIR)
    salida = {}
    for a in raiz.rglob("*"):
        relativa = a.relative_to(raiz)
        if relativa.parts[0] in _NO_SE_COPIA or a.suffix in (".tmp", ".sqlite", ".db") or not a.is_file():
            continue
        salida[relativa.as_posix()] = a
    return salida


def traer_datos() -> int:
    """Al arrancar: repone en ``DATA_DIR`` lo guardado en la base. Si la base no
    contesta, falla (y el servidor no arranca): peor es seguir con los datos vacíos."""
    global _copiados
    raiz = Path(config.DATA_DIR).resolve()
    with _lock:
        _copiados = None
        vistos: dict[str, tuple[int, int, str]] = {}
        with conexion() as c:
            filas = c.ejecutar("SELECT nombre, huella, contenido FROM datos_app").fetchall()
        for nombre, huella, contenido in filas:
            destino = (raiz / nombre).resolve()
            if not destino.is_relative_to(raiz):
                continue
            datos = _abrir(contenido, f"datos:{nombre}")
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_bytes(datos)
            os.chmod(destino, 0o600)
            st = destino.stat()
            vistos[nombre] = (st.st_mtime_ns, st.st_size, huella)
        _copiados = vistos
        return len(filas)


def guardar_datos() -> int:
    """Pasa a la base lo que cambió en ``DATA_DIR``. Devuelve cuántos archivos."""
    global _copiados
    if not activa():
        return 0
    with _lock:
        if _copiados is None:
            return 0
        actuales = _archivos_de_datos()
        nuevos = dict(_copiados)
        cambios: list[tuple[str, str, bytes]] = []
        for nombre, ruta in actuales.items():
            try:
                st = ruta.stat()
                previo = _copiados.get(nombre)
                if previo and previo[:2] == (st.st_mtime_ns, st.st_size):
                    continue
                datos = ruta.read_bytes()
            except FileNotFoundError:
                continue  # lo reemplazaron justo ahora: va en la próxima
            huella = _huella(datos)
            nuevos[nombre] = (st.st_mtime_ns, st.st_size, huella)
            if not previo or previo[2] != huella:
                cambios.append((nombre, huella, datos))
        borrados = [n for n in _copiados if n not in actuales]
        if cambios or borrados:
            with conexion() as c:
                for nombre, huella, datos in cambios:
                    c.ejecutar(
                        "INSERT INTO datos_app (nombre, huella, contenido) VALUES (?, ?, ?) "
                        "ON CONFLICT (nombre) DO UPDATE SET huella = excluded.huella, contenido = excluded.contenido",
                        nombre, huella, _cerrar(datos, f"datos:{nombre}"),
                    )
                for nombre in borrados:
                    c.ejecutar("DELETE FROM datos_app WHERE nombre = ?", nombre)
        for nombre in borrados:
            nuevos.pop(nombre, None)
        _copiados = nuevos
        return len(cambios) + len(borrados)


# --- Controles ------------------------------------------------------------------


def guardar_control(ident: str, creada: str, estado: str, usuario: str, datos: str, archivos: dict[tuple[int, str], Path]) -> None:
    """El control y sus archivos (los que cambiaron), todo en una transacción."""
    with conexion() as c:
        c.ejecutar(
            "INSERT INTO controles (id, creada, estado, usuario, datos) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (id) DO UPDATE SET estado = excluded.estado, datos = excluded.datos",
            ident, creada, estado, usuario, datos,
        )
        previos = {
            (cliente, nombre): huella
            for cliente, nombre, huella in c.ejecutar(
                "SELECT cliente, nombre, huella FROM archivos WHERE control = ?", ident
            ).fetchall()
        }
        for (cliente, nombre), ruta in archivos.items():
            if not ruta.is_file():
                continue  # no está en este disco: queda el que ya tiene la base
            contenido = ruta.read_bytes()
            huella = _huella(contenido)
            if previos.get((cliente, nombre)) == huella:
                continue
            c.ejecutar(
                "INSERT INTO archivos (control, cliente, nombre, huella, contenido) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT (control, cliente, nombre) DO UPDATE SET huella = excluded.huella, contenido = excluded.contenido",
                ident, cliente, nombre, huella, _cerrar(contenido, f"archivo:{ident}:{cliente}:{nombre}"),
            )
        for cliente, nombre in previos.keys() - archivos.keys():
            c.ejecutar("DELETE FROM archivos WHERE control = ? AND cliente = ? AND nombre = ?", ident, cliente, nombre)


def leer_controles(cantidad: int) -> list[str]:
    """El JSON de los controles más nuevos."""
    with conexion() as c:
        return [f[0] for f in c.ejecutar("SELECT datos FROM controles ORDER BY creada DESC LIMIT ?", cantidad).fetchall()]


def leer_archivos(ident: str, faltan: set[tuple[int, str]]) -> dict[tuple[int, str], bytes]:
    """El contenido de esos archivos del control (los que estén)."""
    salida = {}
    with conexion() as c:
        for cliente, nombre in faltan:
            fila = c.ejecutar(
                "SELECT contenido FROM archivos WHERE control = ? AND cliente = ? AND nombre = ?", ident, cliente, nombre
            ).fetchone()
            if fila:
                salida[(cliente, nombre)] = _abrir(fila[0], f"archivo:{ident}:{cliente}:{nombre}")
    return salida


def borrar_control(ident: str) -> None:
    with conexion() as c:
        c.ejecutar("DELETE FROM archivos WHERE control = ?", ident)
        c.ejecutar("DELETE FROM controles WHERE id = ?", ident)
