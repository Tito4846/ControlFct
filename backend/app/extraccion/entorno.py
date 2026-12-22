"""Configuración del Conversor De Facturas por variable de entorno o archivo .env.

Un valor sale de, en este orden: la variable de entorno; un ``.env`` en la carpeta
de datos de la app (``Documentos\\ControlFCT\\data`` instalada; ``backend/data`` en
desarrollo); un ``.env`` en ``backend/``.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from ..core import config


def _de_archivo_env(ruta: Path, nombre: str) -> str:
    try:
        for linea in ruta.read_text(encoding="utf-8").splitlines():
            m = re.match(rf"\s*(?:export\s+)?{nombre}\s*=\s*(.*)$", linea)
            if m:
                return m.group(1).split(" #")[0].strip().strip("'\"")
    except OSError:
        pass
    return ""


def valor(nombre: str) -> str:
    if v := os.getenv(nombre, "").strip():
        return v
    for carpeta in (config.DATA_DIR, config.BACKEND_DIR):
        if v := _de_archivo_env(Path(carpeta) / ".env", nombre):
            return v
    return ""


def origen(nombre: str) -> str:
    """De dónde sale el valor: «entorno» (variable de entorno, que manda), «archivo» o «»."""
    if os.getenv(nombre, "").strip():
        return "entorno"
    for carpeta in (config.DATA_DIR, config.BACKEND_DIR):
        if _de_archivo_env(Path(carpeta) / ".env", nombre):
            return "archivo"
    return ""


def guardar(nombre: str, nuevo: str) -> None:
    """Escribe (o borra, con «») ``nombre`` en el ``.env`` de la carpeta de datos,
    sin tocar las demás líneas. Al borrar, también lo saca del ``.env`` de ``backend/``
    (desarrollo), que si no seguiría valiendo; al guardar no hace falta: manda el de datos."""
    patron = re.compile(rf"\s*(?:export\s+)?{re.escape(nombre)}\s*=")
    carpetas = [(config.DATA_DIR, True)] + ([] if nuevo else [(config.BACKEND_DIR, False)])
    for carpeta, escribir in carpetas:
        ruta = Path(carpeta) / ".env"
        try:
            lineas = ruta.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            lineas = []
        otras = [l for l in lineas if not patron.match(l)]
        if escribir and nuevo:
            otras.append(f"{nombre}={nuevo}")
        if otras == lineas or (not escribir and not ruta.exists()):
            continue
        ruta.parent.mkdir(parents=True, exist_ok=True)
        temporal = ruta.with_name(".env.tmp")
        temporal.write_text("\n".join(otras) + ("\n" if otras else ""), encoding="utf-8")
        temporal.replace(ruta)


def numero(nombre: str, por_defecto: float, minimo: float = 1.0) -> float:
    try:
        return max(minimo, float(valor(nombre) or por_defecto))
    except ValueError:
        return por_defecto
