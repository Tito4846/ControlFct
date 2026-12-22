"""Clientes que no usan Xubio: el Libro IVA sale de su propio sistema y se carga
a mano en «Nuevo control» (hoy solo MATERIALES SAN FERNANDO S.A.).

El cruce con ARCA es el del programa original «Control de Materiales» (caso
``es_san_fernando``): ver ``auditor.cruce_fo.COLUMNAS_LIBRO_PROPIO``.
"""

from __future__ import annotations

import re

CUITS_LIBRO_PROPIO = frozenset({"30709250538"})
NOMBRES_LIBRO_PROPIO = frozenset({"MATERIALES SAN FERNANDO S.A."})


def usa_libro_propio(nombre: str, cuit_representado: str = "") -> bool:
    cuit = re.sub(r"\D", "", str(cuit_representado or ""))
    return cuit in CUITS_LIBRO_PROPIO or str(nombre or "").strip().upper() in NOMBRES_LIBRO_PROPIO
