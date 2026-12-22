"""Los productos/servicios, proveedores y percepciones de Xubio de cada empresa,
para el Conversor y la revisión previa del .xls.

Se traen por la API de Xubio y quedan en el maestro del cliente, por su CUIT
(services/maestros_xubio.py → data/xubio_maestros.json), para no pedirlos cada vez.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime

from ..core.errors import BotError
from ..core.storage import ClientesRepository, CredencialesXubioRepository
from .credenciales import ServicioCredenciales
from .importacion_xubio import ErrorImportacion, mensaje_de_xubio
from .maestros_xubio import XubioMaestrosService, como_listas, desde_bot

logger = logging.getLogger(__name__)
_bloqueo = threading.Lock()
maestros = XubioMaestrosService()


def guardados(cliente: str, clientes: ClientesRepository) -> dict:
    """Lo último traído de Xubio para el cliente: {Compras, Ventas, Proveedores,
    Percepciones, actualizado} (las listas que no se trajeron, vacías)."""
    return como_listas(maestros.del_cliente(cliente, clientes))


def traer(
    cliente: str,
    clientes: ClientesRepository,
    credenciales: CredencialesXubioRepository,
    log=logger.info,
) -> dict:
    """Pide a la API de Xubio las listas de la empresa del cliente."""
    if cliente not in clientes.listar_publico():
        raise ErrorImportacion(f"«{cliente}» no está en Clientes.", 404)
    if not (cuit := maestros.cuit_del_cliente(cliente, clientes)):
        raise ErrorImportacion(f"«{cliente}» no tiene CUIT en Clientes: cargalo para guardar sus datos de Xubio.", 422)
    if not _bloqueo.acquire(blocking=False):
        raise ErrorImportacion("Ya se están trayendo los productos de Xubio: esperá un momento.", 409)
    try:
        datos = ServicioCredenciales(clientes, credenciales).sesion_xubio(cliente, log).listas()
    except BotError as exc:
        raise ErrorImportacion(f"No se pudieron traer los productos de Xubio: {mensaje_de_xubio(exc)}", 502) from exc
    finally:
        _bloqueo.release()
    datos["actualizado"] = datetime.now().isoformat(timespec="seconds")
    nuevo = desde_bot(cliente, datos)
    # Si Xubio no devolvió proveedores o percepciones, quedan los que ya había (no se borran).
    anterior = maestros.obtener(cuit)
    nuevo.proveedores = nuevo.proveedores or anterior.proveedores
    nuevo.percepciones = nuevo.percepciones or anterior.percepciones
    return como_listas(maestros.guardar(cuit, nuevo))


def probar(cliente: str, clientes: ClientesRepository, credenciales: CredencialesXubioRepository) -> str:
    """El nombre de la empresa de Xubio a la que entra la credencial del cliente."""
    try:
        sesion = ServicioCredenciales(clientes, credenciales).sesion_xubio(cliente, logger.info)
        sesion.api.olvidar_token()  # que use la credencial, no un permiso de antes
        return sesion.verificar_empresa()
    except BotError as exc:
        raise ErrorImportacion(mensaje_de_xubio(exc), 502) from exc
