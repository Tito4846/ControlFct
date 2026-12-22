"""«Subir a Xubio»: carga comprobantes en la empresa del cliente por la API de Xubio.

Entran el .zip con el CSV de ARCA (de un control o de «Convertir AUX») o el .xls del
Conversor. Se leen, se revisa cuáles ya están y se crean los que faltan, uno por uno.
Lo que la API no acepta lo importa el bot al final (ver ``carga_hibrida``). Volver a
subir el mismo archivo no repite nada.

El archivo se usa en memoria: no queda copia en el servidor.
"""

from __future__ import annotations

import io
import logging
import re
import threading
import zipfile
from functools import partial
from pathlib import Path

from ..auditor.csv_arca import PREFIJO_CSV
from ..core.errors import BotError
from ..core.storage import ClientesRepository, CredencialesXubioRepository
from ..xubio_api.lectura import ArchivoInvalido, Comprobante, leer_csv_arca, leer_xls, recortar_csv_arca, recortar_xls
from . import ejecuciones as ejecuciones_srv
from .carga_hibrida import CargaHibrida, Recorte
from .credenciales import ServicioCredenciales

logger = logging.getLogger("modulonuevo.xubio")  # va a backend.log
_candado = threading.Lock()
_en_curso: set[str] = set()  # clientes


class ErrorImportacion(Exception):
    def __init__(self, mensaje: str, status: int = 422):
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.status = status


def csv_de_operacion(zip_bytes: bytes, operacion: str) -> tuple[str, bytes]:
    """Del .zip del cliente (Ventas y/o Compras), el CSV de esa operación."""
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
            for nombre in z.namelist():
                if Path(nombre).name.startswith(f"{PREFIJO_CSV} {operacion} "):
                    return Path(nombre).name, z.read(nombre)
    except zipfile.BadZipFile as exc:
        raise ErrorImportacion("El archivo no es un .zip válido.") from exc
    raise ErrorImportacion(f"El .zip no tiene el CSV de {operacion}.")


def nombre_original(nombre: str, contenido: bytes) -> str:
    """El nombre que le puso ARCA a lo que exportó. Solo los controles viejos lo
    guardaban renombrado («Mis comprobantes - … .csv»): ahí se recupera el de ARCA,
    que es el del CSV de adentro con .zip."""
    nombre = Path(nombre).name
    if nombre.lower().startswith("comprobantes_consulta_csv_"):
        return nombre
    try:
        with zipfile.ZipFile(io.BytesIO(contenido)) as z:
            adentro = [n for n in z.namelist() if n.lower().endswith(".csv")]
    except zipfile.BadZipFile as exc:
        raise ErrorImportacion("El archivo de ARCA no es un .zip válido: volvé a correr el control.") from exc
    if len(adentro) != 1:
        raise ErrorImportacion("El .zip de ARCA tiene que traer un solo CSV: volvé a correr el control.")
    return f"{Path(adentro[0]).stem}.zip"


def preparar(
    cliente: str, operacion: str, zip_bytes: bytes,
    clientes: ClientesRepository, credenciales: CredencialesXubioRepository, log=logger.info, repetir: bool = False,
) -> dict:
    """El .zip que armó la app (Convertir AUX o comprobantes revisados)."""
    _validar(cliente, operacion, clientes)
    nombre, contenido = csv_de_operacion(zip_bytes, operacion)
    return _cargar(
        cliente, operacion, nombre, _leer(leer_csv_arca, contenido), partial(recortar_csv_arca, nombre, contenido),
        clientes, credenciales, repetir, log,
    )


def subir_original(
    cliente: str, operacion: str, nombre: str, contenido: bytes,
    clientes: ClientesRepository, credenciales: CredencialesXubioRepository, log=logger.info, repetir: bool = False,
) -> dict:
    """El .zip que exportó ARCA en el control (solo con los comprobantes tildados)."""
    _validar(cliente, operacion, clientes)
    nombre = nombre_original(nombre, contenido)
    return _cargar(
        cliente, operacion, nombre, _leer(leer_csv_arca, contenido), partial(recortar_csv_arca, nombre, contenido),
        clientes, credenciales, repetir, log,
    )


def subir_excel(
    cliente: str, operacion: str, nombre: str, xls: bytes,
    clientes: ClientesRepository, credenciales: CredencialesXubioRepository, log=logger.info, repetir: bool = False,
) -> dict:
    """El .xls del Conversor de facturas."""
    _validar(cliente, operacion, clientes)
    if not xls.startswith(bytes.fromhex("D0CF11E0")):
        raise ErrorImportacion("El Excel no es el .xls del Conversor: generalo de nuevo.")
    nombre = f"{Path(nombre).stem or operacion}.xls"  # el bot distingue el archivo por la extensión
    return _cargar(
        cliente, operacion, nombre, _leer(leer_xls, xls, operacion), partial(recortar_xls, nombre, xls, operacion),
        clientes, credenciales, repetir, log,
    )


def _validar(cliente: str, operacion: str, clientes: ClientesRepository) -> None:
    if operacion not in ("Ventas", "Compras"):
        raise ErrorImportacion("Operación inválida: Ventas o Compras.")
    if cliente not in clientes.listar_publico():
        raise ErrorImportacion(f"«{cliente}» no está en Clientes.", 404)
    # Un control en curso está leyendo de Xubio: si se carga en el medio, sale a medias.
    if ejecuciones_srv.activa() is not None:
        raise ErrorImportacion("Hay un control en curso: esperá a que termine para subir a Xubio.", 409)


def _leer(lector, *args) -> list[Comprobante]:
    try:
        comprobantes = lector(*args)
    except ArchivoInvalido as exc:
        raise ErrorImportacion(str(exc)) from exc
    if not comprobantes:
        raise ErrorImportacion("El archivo no tiene comprobantes para subir.")
    return comprobantes


def mensaje_de_xubio(exc: BaseException) -> str:
    """El error, con los textos del control adaptados a una acción suelta."""
    motivo = ejecuciones_srv._mensaje_de_error(str(exc) or type(exc).__name__, "Xubio")
    return re.sub("(v|V)olvé a correr(?: el control|lo)", lambda m: f"{m[1]}olvé a intentar", motivo)


def _cargar(
    cliente: str, operacion: str, archivo: str, comprobantes: list[Comprobante], recortar: Recorte,
    clientes: ClientesRepository, credenciales: CredencialesXubioRepository, repetir: bool, log,
) -> dict:
    # Una carga por cliente a la vez: dos del mismo podrían crear lo mismo dos veces.
    with _candado:
        if cliente in _en_curso:
            raise ErrorImportacion(f"Ya hay una carga en Xubio de «{cliente}» en curso: esperá a que termine.", 409)
        _en_curso.add(cliente)
    registro: list[str] = []

    def anotar(m: str) -> None:
        registro.append(m)
        log(m)

    try:
        servicio = ServicioCredenciales(clientes, credenciales)
        carga = CargaHibrida(
            cliente, operacion, archivo, servicio.sesion_xubio(cliente, anotar), lambda: servicio.bot_xubio(anotar), recortar,
            explicar=mensaje_de_xubio, repetir=repetir, log=anotar,
        )
        salida = carga.correr(comprobantes)
    except BotError as exc:
        logger.warning("Subir a Xubio: %s", exc)
        # Falla antes de crear nada: mientras se cargan, los errores van por comprobante.
        raise ErrorImportacion(f"No se cargó nada en Xubio: {mensaje_de_xubio(exc)}", 502) from exc
    finally:
        with _candado:
            _en_curso.discard(cliente)
    return {"cliente": cliente, "operacion": operacion, "archivo": archivo, **salida, "log": registro[-8:]}
