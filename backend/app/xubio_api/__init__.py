"""Xubio por su API oficial (https://xubio.com/API/documentation): sin navegador.

- ``cliente``: el HTTP (token, páginas, reintentos y errores en castellano).
- ``libro_iva``: los comprobantes de la API -> el Libro IVA en Excel que lee la auditoría.
- ``lectura``: el CSV de ARCA y el .xls del Conversor -> comprobantes para cargar.
- ``carga``: crea esos comprobantes en Xubio, sin repetir los que ya están.
- ``sesion``: todo lo anterior para la empresa de un cliente.

Cada credencial (Client ID / Secret ID) entra a **una sola empresa**: por eso va en
cada cliente y antes de usarla se verifica que el CUIT de esa empresa sea el suyo.
"""

from .cliente import ClienteXubio, ErrorXubio, RespuestaDudosa
from .sesion import SesionXubio

__all__ = ["ClienteXubio", "ErrorXubio", "RespuestaDudosa", "SesionXubio"]
