"""API que consume el frontend Angular.

Mantiene el contrato del módulo web (clientes sin clave, ajustes, ejecuciones con
pasos por cliente y pausa, descarga por archivo) sobre nuestro backend: los bots
y las sesiones son los mismos de `backend/app`, y los datos siguen en
`config.json` / `xubio_credenciales.json`.

Las rutas están repartidas por tema:

- ``web_clientes``: clientes y la contraseña de la sección.
- ``web_conversion``: Convertir AUX, comprobantes, Conversor de facturas, Xubio.
- ``web_ejecuciones``: controles, ejecuciones y lo que sale de cada una.
- ``web_ajustes``: ajustes, actualización de la app e identidad.

Las rutas `/api/jobs` siguen existiendo para uso programático.
"""

from __future__ import annotations

from fastapi import APIRouter

from . import web_ajustes, web_clientes, web_conversion, web_ejecuciones
from .web_ejecuciones import _aux_activos, _sin_total_cero

__all__ = ["_aux_activos", "_sin_total_cero", "router"]

router = APIRouter(tags=["web"])
router.include_router(web_clientes.router)
router.include_router(web_conversion.router)
router.include_router(web_ajustes.router)
router.include_router(web_ejecuciones.router)
