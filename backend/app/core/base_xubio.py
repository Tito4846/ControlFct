"""Lo que «Subir a Xubio» deja guardado: permisos de la API, lotes, excepciones y eventos.

Va a la base de la versión web (``DATABASE_URL``) o, en la PC, a ``DATA_DIR/xubio.sqlite``.
No se guardan los archivos ni las credenciales: esas siguen cifradas en Clientes.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from . import base_datos, config, crypto

_TABLAS = (
    # Un permiso por credencial, cifrado. ``cuenta`` es una huella: no dice de quién es.
    "CREATE TABLE IF NOT EXISTS xubio_tokens (cuenta TEXT PRIMARY KEY, token TEXT NOT NULL, vence BIGINT NOT NULL)",
    # Cada «Subir a Xubio». estado: en_curso · terminado · fallado.
    """CREATE TABLE IF NOT EXISTS xubio_lotes (
        id TEXT PRIMARY KEY, cliente TEXT NOT NULL, operacion TEXT NOT NULL, archivo TEXT NOT NULL,
        creado TEXT NOT NULL, terminado TEXT NOT NULL DEFAULT '', estado TEXT NOT NULL, resumen TEXT NOT NULL DEFAULT '{{}}')""",
    "CREATE INDEX IF NOT EXISTS xubio_lotes_creado ON xubio_lotes (creado)",
    # La cola del bot. estado: pendiente · enviado (se apretó «Importar») · creado · dudoso · error.
    """CREATE TABLE IF NOT EXISTS xubio_excepciones (
        cliente TEXT NOT NULL, operacion TEXT NOT NULL, clave TEXT NOT NULL, lote TEXT NOT NULL,
        numero TEXT NOT NULL, nombre TEXT NOT NULL, motivo TEXT NOT NULL,
        estado TEXT NOT NULL, mensaje TEXT NOT NULL DEFAULT '', actualizado TEXT NOT NULL,
        PRIMARY KEY (cliente, operacion, clave))""",
    # Cómo le fue a cada comprobante de cada lote.
    """CREATE TABLE IF NOT EXISTS xubio_eventos (
        lote TEXT NOT NULL REFERENCES xubio_lotes (id) ON DELETE CASCADE, orden INTEGER NOT NULL,
        momento TEXT NOT NULL, carril TEXT NOT NULL, numero TEXT NOT NULL, nombre TEXT NOT NULL,
        estado TEXT NOT NULL, mensaje TEXT NOT NULL, PRIMARY KEY (lote, orden))""",
)
_preparadas: set[str] = set()
_lock = threading.Lock()


def _conexion():
    url = config.DATABASE_URL or f"sqlite:///{(Path(config.DATA_DIR) / 'xubio.sqlite').as_posix()}"
    with _lock:
        if url not in _preparadas:
            if not config.DATABASE_URL:
                Path(config.DATA_DIR).mkdir(parents=True, exist_ok=True)
            with base_datos.conexion(url) as c:
                for sql in _TABLAS:
                    c.ejecutar(sql.format())
            _preparadas.add(url)
    return base_datos.conexion(url)


def _ahora() -> str:
    return datetime.now().isoformat(timespec="seconds")


# --- Permisos de la API ----------------------------------------------------------


def leer_token(cuenta: str) -> tuple[str, float] | None:
    with _conexion() as c:
        fila = c.ejecutar("SELECT token, vence FROM xubio_tokens WHERE cuenta = ?", cuenta).fetchone()
    return (crypto.descifrar(fila[0], credencial="permiso de Xubio"), float(fila[1])) if fila else None


def guardar_token(cuenta: str, token: str, vence: float) -> None:
    cifrado = crypto.cifrar(token)
    with _conexion() as c:
        c.ejecutar("DELETE FROM xubio_tokens WHERE vence < ?", int(time.time()))
        c.ejecutar(
            "INSERT INTO xubio_tokens (cuenta, token, vence) VALUES (?, ?, ?) "
            "ON CONFLICT (cuenta) DO UPDATE SET token = excluded.token, vence = excluded.vence",
            cuenta, cifrado, int(vence),
        )


def borrar_token(cuenta: str | None = None) -> None:
    """El de una cuenta o, sin cuenta, todos."""
    with _conexion() as c:
        if cuenta is None:
            c.ejecutar("DELETE FROM xubio_tokens")
        else:
            c.ejecutar("DELETE FROM xubio_tokens WHERE cuenta = ?", cuenta)


# --- Lotes y eventos ----------------------------------------------------------------


def crear_lote(cliente: str, operacion: str, archivo: str) -> str:
    ident = uuid.uuid4().hex
    with _conexion() as c:
        c.ejecutar(
            "INSERT INTO xubio_lotes (id, cliente, operacion, archivo, creado, estado) VALUES (?, ?, ?, ?, ?, 'en_curso')",
            ident, cliente, operacion, archivo, _ahora(),
        )
    return ident


def terminar_lote(ident: str, estado: str, resumen: dict) -> None:
    with _conexion() as c:
        c.ejecutar(
            "UPDATE xubio_lotes SET estado = ?, terminado = ?, resumen = ? WHERE id = ?",
            estado, _ahora(), json.dumps(resumen, ensure_ascii=False), ident,
        )


def anotar_eventos(lote: str, eventos: list[dict]) -> None:
    """``eventos``: {orden, carril, numero, nombre, estado, mensaje}. Uno repetido se pisa."""
    momento = _ahora()
    with _conexion() as c:
        for e in eventos:
            c.ejecutar(
                "INSERT INTO xubio_eventos (lote, orden, momento, carril, numero, nombre, estado, mensaje) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (lote, orden) DO UPDATE SET momento = excluded.momento, "
                "carril = excluded.carril, estado = excluded.estado, mensaje = excluded.mensaje",
                lote, e["orden"], momento, e["carril"], e["numero"], e["nombre"], e["estado"], e["mensaje"],
            )


_LOTE = ("id", "cliente", "operacion", "archivo", "creado", "terminado", "estado", "resumen")


def _lote(fila) -> dict:
    datos = dict(zip(_LOTE, fila, strict=True))
    return {**datos, "resumen": json.loads(datos["resumen"])}


def lotes(cliente: str = "", cantidad: int = 50) -> list[dict]:
    donde, valores = ("WHERE cliente = ? ", (cliente,)) if cliente else ("", ())
    with _conexion() as c:
        filas = c.ejecutar(
            f"SELECT {', '.join(_LOTE)} FROM xubio_lotes {donde}ORDER BY creado DESC LIMIT ?", *valores, cantidad
        ).fetchall()
    return [_lote(f) for f in filas]


def lote(ident: str) -> dict | None:
    """El lote con lo que pasó con cada comprobante."""
    campos = ("orden", "momento", "carril", "numero", "nombre", "estado", "mensaje")
    with _conexion() as c:
        fila = c.ejecutar(f"SELECT {', '.join(_LOTE)} FROM xubio_lotes WHERE id = ?", ident).fetchone()
        eventos = c.ejecutar(f"SELECT {', '.join(campos)} FROM xubio_eventos WHERE lote = ? ORDER BY orden", ident).fetchall()
    return {**_lote(fila), "eventos": [dict(zip(campos, e, strict=True)) for e in eventos]} if fila else None


# --- Cola de excepciones ---------------------------------------------------------------


def encolar(lote: str, cliente: str, operacion: str, excepciones: list[dict]) -> None:
    """``excepciones``: {clave, numero, nombre, motivo}. Quedan pendientes."""
    with _conexion() as c:
        for e in excepciones:
            c.ejecutar(
                "INSERT INTO xubio_excepciones (cliente, operacion, clave, lote, numero, nombre, motivo, estado, actualizado) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'pendiente', ?) ON CONFLICT (cliente, operacion, clave) DO UPDATE SET "
                "lote = excluded.lote, motivo = excluded.motivo, estado = 'pendiente', mensaje = '', actualizado = excluded.actualizado",
                cliente, operacion, e["clave"], lote, e["numero"], e["nombre"], e["motivo"], _ahora(),
            )


def marcar(cliente: str, operacion: str, estados: dict[str, tuple[str, str]]) -> None:
    """{clave: (estado, mensaje)}."""
    with _conexion() as c:
        for clave, (estado, mensaje) in estados.items():
            c.ejecutar(
                "UPDATE xubio_excepciones SET estado = ?, mensaje = ?, actualizado = ? WHERE cliente = ? AND operacion = ? AND clave = ?",
                estado, mensaje, _ahora(), cliente, operacion, clave,
            )


def enviadas(cliente: str, operacion: str) -> dict[str, tuple[str, str]]:
    """Las que el bot ya importó, o quizás: {clave: (estado, cuándo)}. «enviado» es que se
    cortó después de apretar «Importar»."""
    with _conexion() as c:
        filas = c.ejecutar(
            "SELECT clave, estado, actualizado FROM xubio_excepciones "
            "WHERE cliente = ? AND operacion = ? AND estado IN ('enviado', 'creado', 'dudoso')",
            cliente, operacion,
        ).fetchall()
    return {f[0]: (f[1], f[2]) for f in filas}
