"""Ejecuciones del control de facturas para el frontend web.

Es el mismo recorrido de la app de escritorio, pero con estado consultable y
una pausa entre clientes. El contrato de datos es el que consume el Angular
(`frontend/src/app/core/models.ts`).

Por cliente, en orden: ARCA (Ventas/Compras) -> Xubio -> Auditoría
(Ventas/Compras). Cada paso queda con su estado y lo que reportan los bots se
guarda en el registro de la ejecución.

Las sesiones de ARCA se comparten entre clientes y pasos: un solo login por
credencial. Se mantiene viva con pings al portal y se renueva sola si
vence por inactividad (ver `bots/sesiones.py` y `bots/arca.py`).

A Xubio se le pide por su API, con la credencial de cada cliente (`xubio_api`).

Hay una sola ejecución a la vez: el bot de ARCA usa Chrome en la
computadora del servidor, oculto; con MODULONUEVO_HEADLESS=0 se ve.
"""

from __future__ import annotations

import calendar
import io
import json
import os
import re
import shutil
import threading
import time
import uuid
import zipfile
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeout

from ..auditor import procesar_cruce
from ..auditor.auxiliar_blanco import PREFIJO as PREFIJO_AUXILIAR
from ..auditor.auxiliar_blanco import crear_auxiliar, nombre_auxiliar
from ..auditor.corregir_libro import LibroIlegible, corregir_libro
from ..bots.arca import FiltroNoDisponible
from ..bots.sesiones import GestorSesiones
from ..core import base_datos, config
from ..core.controles import (
    descartar_si_vacia,
    nueva_carpeta_control,
    numero_de_carpeta,
)
from ..core.errors import (
    ArchivoEnUso,
    ArchivoNoEncontrado,
    BotError,
    Cancelado,
    ConfigInvalida,
    ConsentimientoRevocado,
    CredencialInvalida,
    EmpresaNoEncontrada,
    LoginError,
    SesionVencida,
)
from ..core.logging import get_logger
from ..core import mensajes_bot
from ..core.mensajes_bot import CAUSAS_DE_RED, causa_de, con_diagnostico_de_red, mensaje_legible, portal_de_paso, portal_del_texto
from ..core.paths import SUBCARPETA_CONTROL, carpeta_cliente, nombre_carpeta
from ..core.saneo import sanear
from ..core.storage import ClientesRepository, CredencialesXubioRepository
from . import libros_propios
from .credenciales import ServicioCredenciales

# Controles que se recuerdan (en memoria y en DATA_DIR/ejecuciones/<id>.json).
MAX_HISTORIAL = 100
# En la versión web la base no borra ninguno; este es el tope de los que se muestran.
MAX_HISTORIAL_WEB = 300
# Del registro técnico se guarda en disco solo el final (alcanza para ver qué falló).
MAX_LINEAS_LOG_GUARDADAS = 500
MAX_LINEAS_LOG = 5000
# debug_log.txt de la carpeta de salidas: al pasar este tamaño se renombra a
# debug_log.anterior.txt (se pisa el anterior) y se empieza uno nuevo.
MAX_BYTES_DEBUG_LOG = 2_000_000

_log_tecnico = get_logger("modulonuevo.ejecucion")

# «frenada»: la persona lo paró; no corre nada y se puede reanudar (`reanudar`).
ESTADOS_FINALES = {"finalizada", "cancelada", "error", "frenada"}


class ErrorEjecucion(Exception):
    def __init__(self, mensaje: str, estado: int = 400) -> None:
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.estado = estado


# --- Modelo ------------------------------------------------------------------


def _ahora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _tipo_de_linea(texto: str) -> str:
    t = texto.upper()
    if "[ERROR" in t:
        return "error"
    if "[AVISO" in t or "[CANCELADO" in t:
        return "aviso"
    if "[OK" in t or "CONSOLIDADO" in t or "GUARDADO:" in t:
        return "ok"
    return "info"


# Sin emojis en la interfaz (regla del proyecto).
_EMOJIS = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0001F000-\U0001F2FF"
    "\U0000FE0F"
    "]+"
)


@dataclass
class Paso:
    id: str
    etiqueta: str
    estado: str = "pendiente"
    mensaje: str = ""
    inicio: str | None = None
    fin: str | None = None


@dataclass
class ClienteEnCurso:
    nombre: str
    pasos: list[Paso]
    estado: str = "pendiente"
    carpeta: str = ""
    archivos: list[dict] = field(default_factory=list)
    # «Aplicar cambios»: por operación, el Libro IVA corregido, el AUX re-chequeado
    # y los cambios aplicados hasta ahora.
    corregidos: dict = field(default_factory=dict)
    # Por operación: cuándo se cargaron sus faltantes y cómo («xubio» la app, «manual»).
    subidos: dict = field(default_factory=dict)
    # Libros de Xubio («Ventas»/«Compras») que no se pudieron bajar: no se auditan
    # contra un libro vacío, tampoco si la auditoría se hace después de reanudar.
    xubio_fallidos: list = field(default_factory=list)


@dataclass
class Ejecucion:
    id: str
    usuario: str
    parametros: dict
    clientes: list[ClienteEnCurso]
    estado: str = "en_curso"
    creada: str = field(default_factory=_ahora)
    terminada: str | None = None
    cliente_actual: int = -1
    preguntar: bool = True
    pausa: dict | None = None
    cancelar_pedido: bool = False
    frenar_pedido: bool = False
    mensaje: str = ""
    log: list[dict] = field(default_factory=list)
    log_base: int = 0  # líneas viejas descartadas (el front pide por índice absoluto)
    # Avisos que no frenan el control y se muestran al terminar (letra distinta...).
    advertencias: list[dict] = field(default_factory=list)
    # Por cliente y operación: cuántos comprobantes coinciden (para la ventana).
    resumenes: list[dict] = field(default_factory=list)

    # Interno: la respuesta a la pausa.
    _respuesta: str | None = None
    _evento: threading.Event = field(default_factory=threading.Event)
    # Errores registrados por hilo: ARCA y Xubio corren en paralelo y cada paso
    # tiene que ver solo los suyos.
    _errores_hilo: dict = field(default_factory=dict)
    # id() de los pasos que fallaron por algo que reintentar no arregla (clave
    # mal, empresa que no existe...): el reintento del final los saltea.
    _no_reintentar: set = field(default_factory=set)
    # La última causa explicada en el registro (clave, cuándo): no se repite al toque.
    _ultima_causa: tuple = ("", 0.0)
    # El hilo que corre.
    _hilo: threading.Thread | None = None

    @property
    def corte_pedido(self) -> bool:
        """Hay que parar al terminar el paso en curso (por cancelar o por frenar)."""
        return self.cancelar_pedido or self.frenar_pedido

    def registrar(self, texto: str, tipo: str | None = None) -> None:
        texto = sanear(_EMOJIS.sub("", str(texto))).rstrip()
        if not texto.strip():
            return
        self.log.append(
            {"cuando": _ahora(), "texto": texto, "tipo": tipo or _tipo_de_linea(texto)}
        )
        if len(self.log) > MAX_LINEAS_LOG:
            sobra = len(self.log) - MAX_LINEAS_LOG
            del self.log[:sobra]
            self.log_base += sobra
        if (tipo or _tipo_de_linea(texto)) == "error":
            hilo = threading.get_ident()
            cantidad, _ = self._errores_hilo.get(hilo, (0, ""))
            self._errores_hilo[hilo] = (cantidad + 1, texto.strip())
        self._a_disco(texto)
        self._explicar(texto)

    def _explicar(self, texto: str) -> None:
        """Si la línea trae un error técnico (lo registran los bots tal cual), suma
        debajo qué significa: «net::ERR_NAME_NOT_RESOLVED» no le dice nada a nadie."""
        if (_tipo_de_linea(texto) not in ("error", "aviso")) or "Qué pasó:" in texto:
            return
        causa = causa_de(texto.split(":", 1)[-1], portal_del_texto(texto))
        # Los tiempos agotados y las pantallas distintas los manejan los bots (reintentan).
        if causa is None or causa[0] in ("timeout", "pantalla"):
            return
        clave, ahora = causa[0], time.monotonic()
        anterior, cuando = self._ultima_causa
        if clave == anterior and ahora - cuando < 60:
            return
        self._ultima_causa = (clave, ahora)
        self.registrar(f"      Qué pasó: {causa[1]}", "info")

    def _a_disco(self, texto: str) -> None:
        # También al log técnico (logs/backend.log, rota solo): ahí queda qué
        # pasó en cada control aunque se borre la carpeta de salidas.
        _log_tecnico.info("[%s] %s", self.id, texto.strip())
        # Como la app de escritorio: debug_log.txt en la carpeta elegida.
        try:
            carpeta = Path(self.parametros["carpeta"])
        except (KeyError, TypeError):
            return
        if carpeta.is_dir():
            archivo = carpeta / "debug_log.txt"
            try:
                if archivo.is_file() and archivo.stat().st_size > MAX_BYTES_DEBUG_LOG:
                    archivo.replace(carpeta / "debug_log.anterior.txt")
            except OSError:
                pass
            try:
                with open(archivo, "a", encoding="utf-8") as f:
                    f.write(f"[{datetime.now():%H:%M:%S}] {texto}\n")
            except OSError:
                pass

    def resumen(self) -> dict:
        totales = {"ok": 0, "con_errores": 0, "pendientes": 0}
        for c in self.clientes:
            if c.estado == "ok":
                totales["ok"] += 1
            elif c.estado == "con_errores":
                totales["con_errores"] += 1
            elif c.estado in ("pendiente", "en_curso"):
                totales["pendientes"] += 1
        return {
            "id": self.id,
            "usuario": self.usuario,
            "estado": self.estado,
            "creada": self.creada,
            "terminada": self.terminada,
            "mensaje": self.mensaje,
            "periodo": f"{self.parametros['desde']} al {self.parametros['hasta']}",
            "clientes": len(self.clientes),
            "nombres": [c.nombre for c in self.clientes],
            "totales": totales,
            "operaciones": estado_operaciones(self),
        }

    def detalle(self, log_desde: int = 0) -> dict:
        inicio = max(0, log_desde - self.log_base)
        return {
            **self.resumen(),
            "parametros": {k: v for k, v in self.parametros.items()},
            "cliente_actual": self.cliente_actual,
            "preguntar": self.preguntar,
            "cancelar_pedido": self.cancelar_pedido,
            "frenar_pedido": self.frenar_pedido,
            "pausa": self.pausa,
            "advertencias": self.advertencias,
            "resumenes": self.resumenes,
            "detalle_clientes": [
                {
                    "nombre": c.nombre,
                    "estado": c.estado,
                    "carpeta": c.carpeta,
                    "archivos": c.archivos,
                    "corregidos": c.corregidos,
                    "subidos": c.subidos,
                    "pasos": [p.__dict__ for p in c.pasos],
                }
                for c in self.clientes
            ],
            "log": self.log[inicio:],
            "log_total": self.log_base + len(self.log),
        }

    def a_guardar(self) -> dict:
        """Lo que queda en disco al terminar: todo menos el estado interno del hilo."""
        return {
            "version": 1,
            "id": self.id,
            "usuario": self.usuario,
            "parametros": self.parametros,
            "estado": self.estado,
            "creada": self.creada,
            "terminada": self.terminada,
            "mensaje": self.mensaje,
            "advertencias": self.advertencias,
            "resumenes": self.resumenes,
            "clientes": [
                {
                    "nombre": c.nombre,
                    "estado": c.estado,
                    "carpeta": c.carpeta,
                    "archivos": c.archivos,
                    "corregidos": c.corregidos,
                    "subidos": c.subidos,
                    "xubio_fallidos": c.xubio_fallidos,
                    "pasos": [p.__dict__ for p in c.pasos],
                }
                for c in self.clientes
            ],
            "log": self.log[-MAX_LINEAS_LOG_GUARDADAS:],
        }

    @classmethod
    def desde_guardado(cls, datos: dict) -> Ejecucion:
        ej = cls(
            id=str(datos["id"]),
            usuario=str(datos.get("usuario") or ""),
            parametros=dict(datos["parametros"]),
            clientes=[
                ClienteEnCurso(
                    nombre=c["nombre"],
                    # Los controles guardados antes de traducir los errores de los bots
                    # se ven igual de claros que los nuevos.
                    pasos=[
                        Paso(**{**p, "mensaje": mensaje_legible(p.get("mensaje") or "", portal_de_paso(p.get("id") or ""))})
                        for p in c.get("pasos") or []
                    ],
                    estado=c.get("estado") or "pendiente",
                    carpeta=c.get("carpeta") or "",
                    archivos=list(c.get("archivos") or []),
                    corregidos=dict(c.get("corregidos") or {}),
                    subidos=dict(c.get("subidos") or {}),
                    xubio_fallidos=list(c.get("xubio_fallidos") or []),
                )
                for c in datos.get("clientes") or []
            ],
            estado=datos.get("estado") or "error",
            creada=datos.get("creada") or _ahora(),
            terminada=datos.get("terminada"),
            preguntar=False,
            mensaje=datos.get("mensaje") or "",
            log=list(datos.get("log") or []),
            advertencias=[_advertencia_legible(a) for a in datos.get("advertencias") or []],
            resumenes=list(datos.get("resumenes") or []),
        )
        # Los pasos que fallaron se vuelven a diagnosticar con las reglas de hoy: un
        # control viejo no sigue mandando a «Corregí el CUIT» si ARCA solo estaba lenta.
        pasos = {(c.nombre, p.etiqueta): p for c in ej.clientes for p in c.pasos}
        for i, a in enumerate(ej.advertencias):
            paso = pasos.get((a.get("cliente"), str(a.get("titulo") or "").rsplit(":", 1)[0]))
            if a.get("tipo") == "paso_error" and paso is not None and paso.mensaje:
                detalle, acciones = _acciones_de_paso(paso)
                ej.advertencias[i] = {**a, "detalle": detalle, "acciones": acciones}
        if ej.estado not in ESTADOS_FINALES:
            # Quedó a medias (se apagó el servidor): no puede seguir corriendo.
            ej.estado = "error"
            ej.mensaje = ej.mensaje or "Se cortó: el servidor se apagó durante el control."
        return ej


# Hallazgos que llegan de a pares de filas (ARCA y Libro IVA) por cada comprobante.
_DE_PARES = {"tipo_distinto", "cuit_distinto", "numero_distinto", "importe_distinto", "iva_distinto"}


def _cuantos(a: dict) -> int:
    """Comprobantes a tocar de un hallazgo (igual que `aCorregir` en el front)."""
    total = int(a.get("total") or 0)
    if a.get("tipo") in _DE_PARES:
        return (total + 1) // 2
    n = a.get("a_corregir")
    return total if n is None else int(n)


def _es_de(a: dict, op: str, otra: str) -> bool:
    """El hallazgo toca a esa operación. Los pasos que fallaron no la traen: sale de
    su título («ARCA · Compras: falló»; el de Xubio es de las dos)."""
    if a.get("operacion"):
        return a["operacion"] == op
    paso = str(a.get("titulo") or "").rsplit(":", 1)[0]
    return op in paso or otra not in paso


def estado_operaciones(ej: Ejecucion) -> list[dict]:
    """Por cliente y operación, en qué quedó el control: lo que el historial por mes
    necesita para decir si ese mes ya se controló y si se cargaron los faltantes.

    ``termino`` es True solo si la auditoría de esa operación llegó al final.
    """
    if not (ej.parametros.get("pasos") or {}).get("auditoria", True):
        return []  # sin auditoría solo se bajaron archivos: no es un control
    hechas = {(r.get("cliente"), r.get("operacion")) for r in ej.resumenes}
    propios = ej.parametros.get("libro_propio") or []
    filas: list[dict] = []
    for indice, c in enumerate(ej.clientes):
        p = parametros_de(ej.parametros, c.nombre)
        for op, otra in (("Compras", "Ventas"), ("Ventas", "Compras")):
            if not p.get(op.lower()):
                continue
            n = {"faltan": 0, "corregir": 0, "consultar": 0, "graves": 0}
            for a in ej.advertencias:
                if a.get("cliente") != c.nombre or a.get("gravedad") == "info" or not _es_de(a, op, otra):
                    continue
                tipo = a.get("tipo")
                if tipo in ("paso_error", "arca_vacio", "xubio_vacio"):
                    n["graves"] += 1
                elif tipo == "faltante_en_xubio":
                    n["faltan"] += _cuantos(a)
                elif tipo in ("faltante_en_arca", "total_no_cierra"):
                    n["consultar"] += _cuantos(a)
                else:
                    n["corregir"] += _cuantos(a)
            filas.append({
                "cliente": c.nombre,
                "operacion": op,
                "desde": p["desde"],
                "hasta": p["hasta"],
                "termino": (c.nombre, op) in hechas,
                **n,
                "libro_propio": c.nombre in propios,
                "subido": c.subidos.get(op),
            })
    return filas


def marcar_subido(ej: Ejecucion, indice: int, operacion: str, como: str | None) -> dict:
    """Anota (o borra, con `como` vacío) que los faltantes de esa operación ya se
    cargaron. No toca los hallazgos: que estén bien lo dice el próximo control."""
    if ej.estado not in ESTADOS_FINALES:
        raise ErrorEjecucion("El control todavía está corriendo.", 409)
    if not 0 <= indice < len(ej.clientes):
        raise ErrorEjecucion("Ese cliente no es de esta ejecución.", 404)
    cli = ej.clientes[indice]
    if not parametros_de(ej.parametros, cli.nombre).get(operacion.lower()):
        raise ErrorEjecucion(f"En este control no se hicieron {operacion}.", 422)
    otras = {k: v for k, v in cli.subidos.items() if k != operacion}
    cli.subidos = {**otras, operacion: {"fecha": _ahora(), "como": como}} if como else otras
    _guardar(ej)
    return ej.resumen()


# --- Registro de ejecuciones -------------------------------------------------

_ejecuciones: dict[str, Ejecucion] = {}
_orden: list[str] = []
_lock = threading.Lock()
# Toma todo `iniciar`: entre ver que no hay uno activo y registrar el nuevo.
_lock_inicio = threading.Lock()
# La carpeta de la que ya se leyó el historial (cambia en los tests).
_historial_de: Path | None = None


def _carpeta_historial() -> Path:
    return Path(config.DATA_DIR) / "ejecuciones"


def _cargar_historial() -> None:
    """Suma los controles guardados en disco. Se llama con `_lock` tomado."""
    global _historial_de
    carpeta = _carpeta_historial()
    if _historial_de == carpeta:
        return
    if base_datos.activa():
        textos = base_datos.leer_controles(MAX_HISTORIAL_WEB)
    else:
        textos = []
        for archivo in carpeta.glob("*.json") if carpeta.is_dir() else ():
            try:
                textos.append(archivo.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
    _historial_de = carpeta
    for texto in textos:
        try:
            ej = Ejecucion.desde_guardado(json.loads(texto))
        except (ValueError, KeyError, TypeError):
            continue  # uno roto no impide ver el resto
        _ejecuciones.setdefault(ej.id, ej)
        if base_datos.activa():
            _reservar_carpetas(ej)
    _orden[:] = sorted(_ejecuciones, key=lambda i: _ejecuciones[i].creada)
    _recortar()


def _recortar() -> None:
    """Olvida los controles terminados más viejos (y su archivo). Con `_lock` tomado."""
    while len(_orden) > (MAX_HISTORIAL_WEB if base_datos.activa() else MAX_HISTORIAL):
        viejo = _orden[0]
        if _ejecuciones[viejo].estado not in ESTADOS_FINALES:
            break
        _orden.pop(0)
        del _ejecuciones[viejo]
        if base_datos.activa():
            continue  # deja de mostrarse, pero queda en la base
        try:
            (_carpeta_historial() / f"{viejo}.json").unlink(missing_ok=True)
        except OSError:
            pass


# --- Versión web: el control y sus archivos viven en la base --------------------

# Ocupa el lugar de una carpeta cuyos archivos están en la base: sin eso, después de
# un deploy el próximo control del mes volvía a ser el «1er control», en la misma carpeta.
_MARCA = ".en-la-base"


def _carpeta_web(cli: ClienteEnCurso) -> Path | None:
    """La carpeta del cliente, solo si está adentro de la de salidas del servidor."""
    if not cli.carpeta:
        return None
    carpeta = Path(cli.carpeta).resolve()
    return carpeta if carpeta.is_relative_to(Path(config.OUTPUT_DIR).resolve()) else None


def _reservar_carpetas(ej: Ejecucion) -> None:
    for cli in ej.clientes:
        carpeta = _carpeta_web(cli)
        if carpeta and cli.archivos and not carpeta.exists():
            try:
                carpeta.mkdir(parents=True)
                (carpeta / _MARCA).touch()
                cuando = datetime.fromisoformat(ej.terminada or ej.creada).timestamp()
                os.utime(carpeta / _MARCA, (cuando, cuando))
                os.utime(carpeta, (cuando, cuando))
            except (OSError, ValueError):
                _log_tecnico.warning("No se pudo reservar %s", carpeta, exc_info=True)


def _reponer_archivos(ej: Ejecucion) -> None:
    """Vuelve a poner en el disco los Excel que se borraron con un deploy."""
    if ej.estado not in ESTADOS_FINALES:
        return
    carpetas = {i: c for i, cli in enumerate(ej.clientes) if (c := _carpeta_web(cli))}
    faltan = {
        (i, a["nombre"])
        for i, carpeta in carpetas.items()
        for a in ej.clientes[i].archivos
        if Path(a["nombre"]).name == a["nombre"] and not (carpeta / a["nombre"]).is_file()
    }
    if not faltan:
        return
    for (i, nombre), datos in base_datos.leer_archivos(ej.id, faltan).items():
        carpetas[i].mkdir(parents=True, exist_ok=True)
        (carpetas[i] / nombre).write_bytes(datos)


def _guardar_en_base(ej: Ejecucion) -> None:
    archivos = {
        (i, a["nombre"]): carpeta / a["nombre"]
        for i, cli in enumerate(ej.clientes)
        if (carpeta := _carpeta_web(cli))
        for a in cli.archivos
    }
    datos = json.dumps(ej.a_guardar(), ensure_ascii=False, default=str)
    for espera in (1, 3, None):
        try:
            base_datos.guardar_control(ej.id, ej.creada, ej.estado, ej.usuario, datos, archivos)
            base_datos.guardar_datos()  # lo que el control haya guardado en DATA_DIR
            return
        except Exception:
            _log_tecnico.exception("[%s] No se pudo guardar el control en la base", ej.id)
            if espera is None:
                ej.registrar("[AVISO] El control no se pudo guardar en la base de datos: descargá los archivos ahora.", "aviso")
                return
            time.sleep(espera)


def _guardar(ej: Ejecucion) -> None:
    """Escribe el control terminado en disco. Si falla, el historial sigue en memoria."""
    if base_datos.activa():
        _guardar_en_base(ej)
        return
    carpeta = _carpeta_historial()
    try:
        carpeta.mkdir(parents=True, exist_ok=True)
        temporal = carpeta / f"{ej.id}.json.tmp"
        temporal.write_text(
            json.dumps(ej.a_guardar(), ensure_ascii=False, default=str), encoding="utf-8"
        )
        temporal.replace(carpeta / f"{ej.id}.json")
    except OSError:
        pass


def listar() -> list[dict]:
    with _lock:
        _cargar_historial()
        return [_ejecuciones[i].resumen() for i in reversed(_orden)]


def obtener(ejecucion_id: str) -> Ejecucion:
    with _lock:
        _cargar_historial()
        e = _ejecuciones.get(ejecucion_id)
        if e is None:
            raise ErrorEjecucion("No existe esa ejecución.", 404)
        if base_datos.activa():
            _reponer_archivos(e)
    return e


def eliminar(ejecucion_id: str) -> None:
    """Saca un control del historial (memoria y su .json). No toca los Excel ni
    las carpetas del cliente. Uno que está corriendo no se puede borrar."""
    with _lock:
        _cargar_historial()
        ej = _ejecuciones.get(ejecucion_id)
        if ej is None:
            raise ErrorEjecucion("No existe esa ejecución.", 404)
        if ej.estado not in ESTADOS_FINALES:
            raise ErrorEjecucion("Ese control está corriendo: cancelalo o esperá a que termine para borrarlo.", 409)
        if base_datos.activa():
            base_datos.borrar_control(ejecucion_id)
        del _ejecuciones[ejecucion_id]
        if ejecucion_id in _orden:
            _orden.remove(ejecucion_id)
        try:
            (_carpeta_historial() / f"{ejecucion_id}.json").unlink(missing_ok=True)
        except OSError:
            pass


def activa() -> Ejecucion | None:
    with _lock:
        _cargar_historial()
        for i in reversed(_orden):
            if _ejecuciones[i].estado not in ESTADOS_FINALES:
                return _ejecuciones[i]
    return None


def _pasos_para(p: dict, libro_propio: bool = False) -> list[Paso]:
    ops = [("ventas", "Ventas"), ("compras", "Compras")]
    pasos: list[Paso] = []
    if p["pasos"]["arca"]:
        pasos += [Paso(f"arca_{o}", f"ARCA · {e}") for o, e in ops if p[o]]
    elegidas = " y ".join(e for o, e in ops if p[o])
    if libro_propio and (p["pasos"]["xubio"] or p["pasos"]["auditoria"]):
        # Sin Xubio: el paso «xubio» trae el Libro IVA que se cargó a mano.
        pasos.append(Paso("xubio", "Libro IVA del sistema · " + elegidas))
    elif p["pasos"]["xubio"] and not libro_propio:
        pasos.append(Paso("xubio", "Xubio · " + elegidas))
    if p["pasos"]["auditoria"]:
        pasos += [Paso(f"auditoria_{o}", f"Auditoría · {e}") for o, e in ops if p[o]]
    return pasos


CAMPOS_POR_CLIENTE = ("desde", "hasta", "ventas", "compras")


def parametros_de(parametros: dict, cliente: str) -> dict:
    """Los parámetros con los que corre ese cliente: los generales y, encima, su
    período u operaciones propios (``por_cliente``)."""
    propio = (parametros.get("por_cliente") or {}).get(cliente) or {}
    return {**parametros, **{k: v for k, v in propio.items() if k in CAMPOS_POR_CLIENTE}}


def _periodo(texto_desde: str, texto_hasta: str, quien: str, ajustes: list[str], avisos: list[str]) -> tuple[str, str]:
    """Valida un período y lo devuelve como texto DD/MM/AAAA. Si termina después de
    hoy, se recorta a hoy (ARCA no acepta fechas futuras) y queda el aviso."""
    sufijo = f" ({quien})" if quien else ""
    desde = _validar_fecha(texto_desde, "Desde" + sufijo, ajustes)
    hasta = _validar_fecha(texto_hasta, "Hasta" + sufijo, ajustes)
    if hasta < desde:
        raise ErrorEjecucion(f"La fecha «Hasta»{sufijo} es anterior a «Desde».", 422)
    hoy = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    if desde > hoy:
        raise ErrorEjecucion(f"El período{sufijo} empieza el {desde:%d/%m/%Y}, que todavía no llegó.", 422)
    if hasta > hoy:
        avisos.append(
            f"El período{sufijo} pedía hasta el {hasta:%d/%m/%Y}, que todavía no "
            f"llegó: se controla hasta hoy, {hoy:%d/%m/%Y}."
        )
        hasta = hoy
    return desde.strftime("%d/%m/%Y"), hasta.strftime("%d/%m/%Y")


def _validar_fecha(texto: str, etiqueta: str, ajustes: list[str] | None = None) -> datetime:
    """DD/MM/AAAA. Un día que el mes no tiene (31/02, 31/11) se lleva al último
    día del mes en vez de cortar el control; el ajuste queda en `ajustes`."""
    m = re.fullmatch(r"\s*(\d{1,2})/(\d{1,2})/(\d{4})\s*", str(texto or ""))
    if not m:
        raise ErrorEjecucion(
            f"La fecha «{etiqueta}» tiene que tener el formato DD/MM/AAAA.", 422
        )
    dia, mes, anio = (int(x) for x in m.groups())
    if not 1 <= mes <= 12 or dia < 1:
        raise ErrorEjecucion(f"La fecha «{etiqueta}» ({texto}) no existe.", 422)
    ultimo = calendar.monthrange(anio, mes)[1]
    if dia > ultimo:
        if ajustes is not None:
            ajustes.append(
                f"«{etiqueta}»: el {dia:02d}/{mes:02d} no existe, se usa el "
                f"{ultimo:02d}/{mes:02d}/{anio} (último día del mes)."
            )
        dia = ultimo
    return datetime(anio, mes, dia)


def iniciar(
    usuario: str,
    pedido: dict,
    clientes_repo: ClientesRepository,
    credenciales_repo: CredencialesXubioRepository,
) -> Ejecucion:
    """Valida el pedido y arranca el hilo. Devuelve la ejecución nueva."""
    # Dos pedidos juntos (doble clic) no pueden pasar los dos el «no hay otro en curso».
    with _lock_inicio:
        return _iniciar(usuario, pedido, clientes_repo, credenciales_repo)


def _iniciar(
    usuario: str,
    pedido: dict,
    clientes_repo: ClientesRepository,
    credenciales_repo: CredencialesXubioRepository,
) -> Ejecucion:
    if activa() is not None:
        raise ErrorEjecucion(
            "Ya hay un control en curso. Esperá a que termine, frenalo o cancelalo.", 409
        )

    nombres = [n for n in dict.fromkeys(pedido.get("clientes") or []) if n]
    if not nombres:
        raise ErrorEjecucion("Elegí al menos un cliente.", 422)
    config_clientes = clientes_repo.listar_publico()
    desconocidos = [n for n in nombres if n not in config_clientes]
    if desconocidos:
        raise ErrorEjecucion(
            "No existen estos clientes: " + ", ".join(desconocidos), 422
        )

    ajustes_fecha: list[str] = []
    avisos_fecha: list[str] = []
    # ARCA no acepta fechas futuras: si el mes no terminó (ej. hoy es 26 y se
    # pidió hasta el 30), se toma la fecha más alta posible, que es hoy.
    desde, hasta = _periodo(pedido.get("desde", ""), pedido.get("hasta", ""), "", ajustes_fecha, avisos_fecha)
    ventas, compras = bool(pedido.get("ventas")), bool(pedido.get("compras"))

    # Cada cliente puede tener su período o sus operaciones (uno solo Ventas, otro
    # hasta el 24): se guarda solo lo que cambia respecto del pedido general.
    por_cliente: dict[str, dict] = {}
    for nombre, propio in (pedido.get("por_cliente") or {}).items():
        if nombre not in nombres or not isinstance(propio, dict):
            continue
        ajuste: dict = {}
        if propio.get("desde") or propio.get("hasta"):
            d, h = _periodo(propio.get("desde") or desde, propio.get("hasta") or hasta, nombre, ajustes_fecha, avisos_fecha)
            if (d, h) != (desde, hasta):
                ajuste.update(desde=d, hasta=h)
        for op, general in (("ventas", ventas), ("compras", compras)):
            if op in propio and bool(propio[op]) != general:
                ajuste[op] = bool(propio[op])
        if ajuste:
            por_cliente[nombre] = ajuste

    def ops_de(nombre: str) -> tuple[bool, bool]:
        a = por_cliente.get(nombre, {})
        return a.get("ventas", ventas), a.get("compras", compras)

    sin_ops = [n for n in nombres if not any(ops_de(n))]
    if sin_ops:
        raise ErrorEjecucion(
            "Elegí Ventas, Compras o las dos"
            + (f" para {', '.join(sin_ops)}." if len(sin_ops) < len(nombres) else "."),
            422,
        )

    pasos = pedido.get("pasos") or {}
    pasos = {k: bool(pasos.get(k)) for k in ("arca", "xubio", "auditoria")}
    if not any(pasos.values()):
        raise ErrorEjecucion("Elegí al menos un paso (ARCA, Xubio o Auditoría).", 422)

    carpeta_cruda = (pedido.get("carpeta") or "").strip()
    carpeta = Path(carpeta_cruda).expanduser() if carpeta_cruda else config.OUTPUT_DIR
    try:
        carpeta.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ErrorEjecucion(
            f"No se pudo usar la carpeta «{carpeta}»: {exc}", 422
        ) from exc
    if not carpeta.is_dir():
        raise ErrorEjecucion(
            f"La carpeta «{carpeta}» no existe en la computadora del servidor.", 422
        )

    # Clientes sin Xubio (MATERIALES SAN FERNANDO): el Libro IVA lo cargan a mano.
    propios = [n for n in nombres if config_clientes[n].get("libro_propio")]
    libros: dict[str, dict[str, str]] = {}
    if propios and (pasos["xubio"] or pasos["auditoria"]):
        pedidos = pedido.get("libros") or {}
        for nombre in propios:
            v, c = ops_de(nombre)
            for op, elegida in (("Ventas", v), ("Compras", c)):
                if not elegida:
                    continue
                ident = str((pedidos.get(nombre) or {}).get(op) or "")
                if not ident:
                    raise ErrorEjecucion(
                        f"{nombre} no usa Xubio: cargá su Libro IVA de {op} (el Excel de su sistema) antes de empezar.",
                        422,
                    )
                if libros_propios.ruta(ident) is None:
                    raise ErrorEjecucion(
                        f"El Libro IVA de {op} que se cargó para {nombre} ya no está: volvé a cargarlo.", 422
                    )
                libros.setdefault(nombre, {})[op] = ident

    servicio = ServicioCredenciales(clientes_repo, credenciales_repo)
    if pasos["xubio"]:
        con_xubio = [n for n in nombres if n not in propios]
        sin_api = []
        for nombre in con_xubio:
            try:
                servicio.datos_xubio(nombre)
            except BotError:
                sin_api.append(nombre)
        # Si le falta solo a algunos, el control corre y ellos terminan con error.
        if sin_api and len(sin_api) == len(con_xubio):
            raise ErrorEjecucion(
                f"Falta la credencial de la API de Xubio de {', '.join(sin_api)}: cargá el Client ID y el Secret ID en Clientes.",
                422,
            )

    parametros = {
        "desde": desde,
        "hasta": hasta,
        "ventas": ventas,
        "compras": compras,
        "por_cliente": por_cliente,
        "pasos": pasos,
        "carpeta": str(carpeta),
        "libro_propio": propios,
        "libros": libros,
    }
    ej = Ejecucion(
        id=uuid.uuid4().hex[:12],
        usuario=usuario,
        parametros=parametros,
        clientes=[ClienteEnCurso(n, _pasos_para(parametros_de(parametros, n), n in propios)) for n in nombres],
    )
    for ajuste in ajustes_fecha:
        ej.registrar(f"[AVISO] {ajuste}", "aviso")
    for aviso in avisos_fecha:
        ej.registrar(f"[AVISO] {aviso}", "aviso")
    with _lock:
        _cargar_historial()
        _ejecuciones[ej.id] = ej
        _orden.append(ej.id)
        _recortar()
    if base_datos.activa():
        _guardar(ej)  # si el servidor se reinicia en el medio, queda que se cortó

    _arrancar(ej, servicio)
    return ej


def _arrancar(ej: Ejecucion, servicio: ServicioCredenciales, reanudado: bool = False) -> None:
    ej._hilo = threading.Thread(
        target=_correr,
        args=(ej, servicio, reanudado),
        name=f"control-{ej.id}",
        daemon=True,
    )
    ej._hilo.start()


def responder_pausa(ej: Ejecucion, accion: str) -> None:
    if accion not in ("continuar", "cancelar", "frenar", "no_preguntar"):
        raise ErrorEjecucion("Acción desconocida.", 422)
    if ej.pausa is None:
        raise ErrorEjecucion("La ejecución no está esperando una respuesta.", 409)
    ej._respuesta = accion
    ej._evento.set()


def cancelar(ej: Ejecucion) -> None:
    if ej.estado in ESTADOS_FINALES:
        raise ErrorEjecucion("La ejecución ya terminó.", 409)
    ej.cancelar_pedido = True
    ej.registrar(
        "[AVISO] Cancelación pedida: se corta al terminar el paso en curso.", "aviso"
    )
    if ej.pausa is not None:
        ej._respuesta = "cancelar"
        ej._evento.set()


def frenar(ej: Ejecucion) -> None:
    """Para el control al terminar el paso en curso, para seguirlo después: lo que
    falta queda pendiente (no omitido, como al cancelar)."""
    if ej.estado in ESTADOS_FINALES:
        raise ErrorEjecucion("La ejecución ya terminó.", 409)
    if ej.cancelar_pedido:
        raise ErrorEjecucion("El control ya se está cancelando.", 409)
    if ej.frenar_pedido:
        return
    ej.frenar_pedido = True
    ej.registrar("[AVISO] Freno pedido: se para al terminar el paso en curso.", "aviso")
    if ej.pausa is not None:
        ej._respuesta = "frenar"
        ej._evento.set()


def _falta_hacer(cli: ClienteEnCurso) -> bool:
    return any(x.estado == "pendiente" for x in cli.pasos)


def _empezado(cli: ClienteEnCurso) -> bool:
    return any(x.inicio for x in cli.pasos)


def reanudar(
    ejecucion_id: str,
    usuario: str,
    clientes_repo: ClientesRepository,
    credenciales_repo: CredencialesXubioRepository,
) -> Ejecucion:
    """Sigue un control frenado: hace solo lo que quedó pendiente."""
    ej = obtener(ejecucion_id)
    with _lock_inicio:
        if ej.estado != "frenada":
            raise ErrorEjecucion("Este control no está frenado: no hay nada para reanudar.", 409)
        if activa() is not None:
            raise ErrorEjecucion(
                "Hay otro control en curso. Esperá a que termine, frenalo o cancelalo para reanudar este.", 409
            )
        if _lock_aplicar.locked():
            raise ErrorEjecucion("Se están aplicando cambios en un control. Esperá a que termine.", 409)
        if ej._hilo is not None:
            # El hilo anterior todavía puede estar guardando lo que se frenó.
            ej._hilo.join(timeout=10)
            if ej._hilo.is_alive():
                raise ErrorEjecucion("El control se está terminando de frenar. Probá en unos segundos.", 409)

        servicio = ServicioCredenciales(clientes_repo, credenciales_repo)
        for cli in ej.clientes:
            if not (_falta_hacer(cli) and _empezado(cli)):
                continue
            # Quedó por la mitad. Si ya no están los archivos que había bajado, se hace
            # de nuevo entero: la auditoría los necesita.
            carpeta = Path(cli.carpeta) if cli.carpeta else None
            if any(carpeta is None or not (carpeta / a["nombre"]).is_file() for a in cli.archivos):
                ej.registrar(f"[AVISO] {cli.nombre}: faltan archivos de los que se habían bajado. Se hace de nuevo.", "aviso")
                for x in cli.pasos:
                    x.estado, x.mensaje, x.inicio, x.fin = "pendiente", "", None, None
                cli.archivos, cli.carpeta, cli.xubio_fallidos = [], "", []
                ej.resumenes[:] = [r for r in ej.resumenes if r.get("cliente") != cli.nombre]
                ej.advertencias[:] = [a for a in ej.advertencias if a.get("cliente") != cli.nombre]

        ej.frenar_pedido = ej.cancelar_pedido = False
        ej.terminada = None
        ej.mensaje = ""
        ej.estado = "en_curso"
        # En el disco o la base sigue «frenada» hasta que termine: si la app se cierra
        # en el medio, se puede volver a reanudar desde acá.
        _arrancar(ej, servicio, reanudado=True)
    return ej


# --- El recorrido ---------------------------------------------------------------


def listar_archivos(carpeta: Path, desde_ts: float | None = None) -> list[dict]:
    """Los Excel/CSV de la carpeta (y el .zip con el CSV que exporta ARCA). Con `desde_ts`, solo los escritos desde ese
    momento: la carpeta <Cliente>/<mmaaaa> la comparten todos los controles de ese
    mes, y sin el filtro se mezclaban archivos de otros controles (otras fechas,
    o Compras en un control de solo Ventas)."""
    if not carpeta.is_dir():
        return []
    archivos = []
    for a in sorted(carpeta.iterdir(), key=lambda x: x.name.casefold()):
        if a.is_file() and a.suffix.lower() in (".xlsx", ".xls", ".csv", ".zip") and not a.name.startswith("~$"):
            st = a.stat()
            if desde_ts is not None and st.st_mtime < desde_ts - 1:
                continue
            tipo = (
                "auditoria"
                if a.name.startswith(("AUX - ", "Control de facturas "))
                else "auxiliar_blanco"
                if a.name.startswith(PREFIJO_AUXILIAR)
                else "arca"
                if a.name.startswith("Mis comprobantes")
                else "xubio"
                if a.name.startswith("IVA ")
                else "otro"
            )
            archivos.append(
                {
                    "nombre": a.name,
                    "tamano": st.st_size,
                    "modificado": datetime.fromtimestamp(st.st_mtime).isoformat(
                        timespec="seconds"
                    ),
                    "tipo": tipo,
                }
            )
    return archivos


# Fallas que no se arreglan volviendo a probar. Con clave o CUIT mal, reintentar
# además suma intentos fallidos en ARCA (puede bloquear la clave fiscal).
_NO_SE_REINTENTA = (
    LoginError,
    CredencialInvalida,
    ConfigInvalida,
    ConsentimientoRevocado,
    EmpresaNoEncontrada,
    Cancelado,
)


def _dejar_auxiliar(ej: Ejecucion, cliente: str, operacion: str, desde: str, carpeta: Path, datos: list[dict]) -> None:
    """El FO 04-01 con los datos que se cruzaron y sus fórmulas, al lado del AUX: para
    revisar o seguir a mano. Si no se puede armar, el control sigue igual."""
    if not datos:
        return
    try:
        crear_auxiliar(carpeta / nombre_auxiliar(operacion, desde, cliente), operacion, datos[-1])
    except Exception as exc:
        ej.registrar(f"      [AVISO] No se pudo dejar el auxiliar FO 04-01 de {operacion}: {exc}", "aviso")


def _correr_paso(ej: Ejecucion, paso: Paso, funcion) -> BaseException | None:
    paso.estado = "en_curso"
    paso.inicio = _ahora()
    hilo = threading.get_ident()
    errores_antes = ej._errores_hilo.get(hilo, (0, ""))[0]
    error: BaseException | None = None
    try:
        funcion()
    except Exception as exc:  # los bots tiran Exception genérica
        error = exc
        paso.estado = "error"
        if isinstance(exc, _NO_SE_REINTENTA):
            ej._no_reintentar.add(id(paso))
        crudo = " ".join(str(exc).split())[:400] or type(exc).__name__
        # En pantalla y en el registro, en criollo; debajo, el texto técnico.
        paso.mensaje = _mensaje_de_error(crudo, portal_de_paso(paso.id))
        # Esta línea ya explica la causa: que el registro no la repita al toque.
        ej._ultima_causa = ((causa_de(crudo) or ("", ""))[0], time.monotonic())
        ej.registrar(f" [ERROR] {paso.etiqueta}: {paso.mensaje}", "error")
        if paso.mensaje != crudo:
            ej.registrar(f"      Detalle técnico: {crudo}", "info")
    else:
        # Algunos bots atrapan su propio error y solo lo registran.
        errores_despues, ultimo = ej._errores_hilo.get(hilo, (0, ""))
        if errores_despues > errores_antes:
            paso.estado = "aviso"
            paso.mensaje = mensaje_legible(ultimo[:300], portal_de_paso(paso.id))
        else:
            paso.estado = "ok"
    paso.fin = _ahora()
    return error


def _mensaje_de_error(crudo: str, portal: str | None) -> str:
    """El error en criollo; si es de red, dice además si la PC tiene internet."""
    causa = causa_de(crudo, portal)
    if causa is None:
        return crudo
    if causa[0] not in CAUSAS_DE_RED:
        return causa[1]
    try:
        internet = mensajes_bot.hay_internet()
    except Exception:
        internet = None
    return con_diagnostico_de_red(causa[0], causa[1], portal, internet)


def _acciones_de_paso(paso: Paso) -> tuple[str, list[str]]:
    """Qué pasó (en criollo) y qué hacer, según el paso que falló."""
    m = (paso.mensaje or "").lower()
    portal = "ARCA" if paso.id.startswith("arca_") else "Xubio"
    if "sin internet" in m:
        return "La PC se quedó sin internet.", ["Volver a correr"]
    if "no hubo conexión" in m:
        return f"No hubo conexión con {portal}.", ["Volver a correr"]
    if portal == "ARCA" and "entre los perfiles" in m:
        return "El CUIT de ingreso a ARCA no representa a este cliente.", ["Corregir clave de ARCA"]
    if "está abierto en otro programa" in m:
        return "Un archivo del control estaba abierto en otro programa.", ["Volver a correr"]
    # «No apareció el campo de la clave en 45 s (… o ARCA muy lenta)»: no se sabe
    # si fue el CUIT o ARCA caída. Mandar a «Corregí el CUIT» confundía cuando ARCA
    # estaba lenta: primero se reintenta y, si se repite, se revisan los datos.
    if portal == "ARCA" and "no apareció" in m and "muy lenta" in m:
        return (
            "ARCA no mostró a tiempo la pantalla de la clave: puede estar lenta, "
            "o el CUIT de ingreso o la clave fiscal no son correctos.",
            ["Volver a correr", "Revisar clave de ARCA"],
        )
    if portal == "Xubio" and ("credencial" in m or "client id" in m or "secret id" in m):
        # Falta, no la acepta o es de otra empresa.
        return paso.mensaje, ["Corregir credencial de Xubio"]
    if "clave" in m or "login" in m or "contraseña" in m or "credencial" in m or "iniciar sesión" in m:
        return f"No se pudo entrar a {portal}.", [f"Corregir clave de {portal}"]
    if "empresa" in m or "compañ" in m:
        return paso.mensaje, ["Corregir credencial de Xubio"]
    if "no se encontró el archivo" in m or ("archivo" in m and "esperado" in m):
        return "Faltó el Excel de ARCA o de Xubio.", ["Revisar paso anterior"]
    if "tiempo" in m or "timeout" in m or "vencid" in m:
        return f"{portal} no respondió a tiempo.", ["Volver a correr"]
    return paso.mensaje, ["Volver a correr"]


def _advertencia_legible(a: dict) -> dict:
    """Un hallazgo guardado de un paso que falló, con el detalle traducido."""
    if a.get("tipo") != "paso_error" or not a.get("detalle"):
        return a
    return {**a, "detalle": mensaje_legible(a["detalle"], portal_de_paso(a.get("titulo") or ""))}


def _error_de_paso(cliente: str, paso: Paso) -> dict:
    return {
        "tipo": "paso_error",
        "gravedad": "grave" if paso.estado == "error" else "corregir",
        "cliente": cliente,
        "operacion": None,
        "titulo": f"{paso.etiqueta}: {'falló' if paso.estado == 'error' else 'terminó con avisos'}",
        "detalle": _acciones_de_paso(paso)[0],
        "acciones": _acciones_de_paso(paso)[1],
        "total": 0,
        "a_corregir": 0,
        "comprobantes": [],
        "hoja": None,
    }


def _olvidar_errores_de_paso(ej: Ejecucion, cli: ClienteEnCurso) -> None:
    """Se vuelven a armar cuando el cliente termina otra vez."""
    ej.advertencias[:] = [
        a for a in ej.advertencias if not (a.get("cliente") == cli.nombre and a.get("tipo") == "paso_error")
    ]


def _pasos_a_reintentar(ej: Ejecucion, cli: ClienteEnCurso) -> list[Paso]:
    """Pasos de ARCA o Xubio que fallaron por algo que un segundo intento puede arreglar."""
    return [
        x
        for x in cli.pasos
        if (x.id.startswith("arca_") or x.id == "xubio")
        and x.estado == "error"
        and id(x) not in ej._no_reintentar
    ]


def _esperar_o_cancelar(ej: Ejecucion, segundos: float) -> bool:
    """Espera antes de un reintento; False si en el medio se canceló o frenó el control."""
    fin = time.monotonic() + max(0.0, segundos)
    while time.monotonic() < fin:
        if ej.corte_pedido:
            return False
        time.sleep(min(0.5, max(0.0, fin - time.monotonic())))
    return not ej.corte_pedido


def _cerrar_cancelado(ej: Ejecucion) -> None:
    for c in ej.clientes:
        if c.estado in ("pendiente", "cancelado") or _falta_hacer(c):
            c.estado = "cancelado"
            for x in c.pasos:
                if x.estado == "pendiente":
                    x.estado = "omitido"
    ej.estado = "cancelada"
    ej.mensaje = "Se canceló el control."
    ej.registrar("[CANCELADO] PROCESO CANCELADO.", "aviso")


def _inicio_de(cli: ClienteEnCurso) -> float | None:
    """Cuándo empezó el cliente (antes de frenar), para listar los archivos que ya bajó."""
    inicios = []
    for x in cli.pasos:
        try:
            inicios.append(datetime.fromisoformat(x.inicio or "").timestamp())
        except ValueError:
            continue
    return min(inicios, default=None)


def _pausa(ej: Ejecucion, cliente: str) -> str:
    if not ej.preguntar:
        return "continuar"
    segundos = config.PAUSA_ENTRE_CLIENTES_S
    ej._respuesta = None
    ej._evento.clear()
    ej.pausa = {
        "cliente": cliente,
        "vence": time.time() + segundos,
        "segundos": segundos,
    }
    ej.estado = "esperando"
    # Si se pidió frenar o cancelar justo antes de abrir la pausa, no se espera.
    if not ej.corte_pedido:
        ej._evento.wait(segundos)
    ej.pausa = None
    ej.estado = "en_curso"
    return ej._respuesta or "continuar"


class _HiloBot:
    """Un hilo dedicado con su propio ``GestorSesiones``.

    Playwright sync solo deja usar un navegador desde el hilo que lo abrió, y
    las sesiones se reutilizan entre clientes: por eso cada portal tiene su
    hilo fijo durante toda la ejecución.
    """

    def __init__(self, nombre: str, log) -> None:
        self._local = threading.local()
        self._log = log
        self._ejecutor: ThreadPoolExecutor | None = None
        self._nombre = nombre

    def _gestor(self) -> GestorSesiones:
        gestor = getattr(self._local, "gestor", None)
        if gestor is None:
            gestor = self._local.gestor = GestorSesiones(log=self._log)
        return gestor

    def enviar(self, funcion) -> Future:
        if self._ejecutor is None:
            self._ejecutor = ThreadPoolExecutor(
                max_workers=1, thread_name_prefix=f"bot-{self._nombre}"
            )
        return self._ejecutor.submit(lambda: funcion(self._gestor()))

    def cerrar(self) -> None:
        if self._ejecutor is None:
            return
        try:
            self._ejecutor.submit(
                lambda: getattr(self._local, "gestor", None) and self._local.gestor.cerrar()
            ).result(timeout=120)
        except Exception:
            pass
        self._ejecutor.shutdown(wait=False)
        self._ejecutor = None


def _correr(ej: Ejecucion, servicio: ServicioCredenciales, reanudado: bool = False) -> None:
    p = ej.parametros
    _, mes, anio = p["desde"].split("/")
    frenado = False
    hilo_arca = _HiloBot("arca", ej.registrar)
    hilo_xubio = _HiloBot("xubio", ej.registrar)
    try:
        if reanudado:
            faltan = [c.nombre for c in ej.clientes if _falta_hacer(c)]
            ej.registrar(f"[REANUDADO] Sigue el control: {len(faltan)} cliente(s) por hacer. {', '.join(faltan)}".rstrip())
        else:
            ej.registrar("[INICIO] CONTROL DE FACTURAS")
        ej.registrar(
            f" Período {p['desde']} al {p['hasta']} · "
            f"{len(ej.clientes)} cliente(s) · usuario {ej.usuario}"
        )
        if not mensajes_bot.hay_internet():
            ej.registrar(
                " [AVISO] La PC no tiene internet en este momento: ARCA y Xubio van a "
                "fallar. Revisá la conexión (wifi o cable); si vuelve, el control sigue solo."
            )

        # Cuándo empezó cada cliente (para listar sus archivos también al reintentar).
        inicios: dict[int, float] = {
            i: t for i, c in enumerate(ej.clientes) if (t := _inicio_de(c)) is not None
        }

        def procesar_cliente(indice: int, cli: ClienteEnCurso, reintento: bool = False, sigue: bool = False) -> None:
            """Un cliente: ARCA y Xubio en paralelo y después la auditoría.

            `reintento`: vuelve a correr solo los pasos que fallaron (y las
            auditorías que no se pudieron hacer), en la misma carpeta del control.
            `sigue`: se había frenado por la mitad; hace los pasos que quedaron
            pendientes (los que fallaron los vuelve a probar el reintento del final).
            """

            def toca(paso: Paso) -> bool:
                if sigue:
                    return paso.estado == "pendiente"
                return not reintento or paso.estado in ("pendiente", "error")

            # Su período y sus operaciones (pueden ser distintos a los del resto).
            p = parametros_de(ej.parametros, cli.nombre)
            _, mes, anio = p["desde"].split("/")

            ej.cliente_actual = indice
            cli.estado = "en_curso"
            if reintento:
                ej.registrar(f"[REINTENTO {indice + 1}/{len(ej.clientes)}] {cli.nombre}")
            elif sigue:
                ej.registrar(f"[{indice + 1}/{len(ej.clientes)}] SIGUE: {cli.nombre}")
            else:
                ej.registrar(f"[{indice + 1}/{len(ej.clientes)}] PROCESANDO: {cli.nombre}")
            if cli.nombre in (ej.parametros.get("por_cliente") or {}):
                ops = " y ".join(o for o, si in (("Ventas", p["ventas"]), ("Compras", p["compras"])) if si)
                ej.registrar(f" -> Período propio: {p['desde']} al {p['hasta']} · {ops}")

            # Si la credencial de este cliente no se puede leer (clave que no se
            # descifra, cliente borrado), fallan sus pasos de ARCA y el control
            # sigue con los demás clientes en vez de cortarse entero.
            error_credencial: BaseException | None = None
            cuit_login = clave_arca = cuit_repres = ""
            if any(paso.id.startswith("arca_") and toca(paso) for paso in cli.pasos):
                try:
                    cred = servicio.arca(cli.nombre)
                    cuit_login = cred.cuit_login
                    clave_arca = cred.clave
                    cuit_repres = cred.cuit_representado
                except Exception as exc:
                    error_credencial = exc

            # Cada control tiene su carpeta: Control de facturas/1er control, 2do...
            # El reintento usa la misma (si no se borró por quedar vacía).
            if (reintento or sigue) and cli.carpeta and Path(cli.carpeta).is_dir():
                carpeta = Path(cli.carpeta)
            else:
                carpeta, _ = nueva_carpeta_control(
                    carpeta_cliente(Path(p["carpeta"]), cli.nombre, mes, anio)
                )
                cli.carpeta = str(carpeta)
                ej.registrar(f" -> Carpeta: {carpeta} ({carpeta.name})")
            inicio_cliente = inicios.setdefault(indice, time.time())

            servicio_arca = None

            def no_llego(paso: Paso) -> None:
                # Al cancelar no se hace; al frenar queda pendiente para cuando se reanude.
                paso.estado = "omitido" if ej.cancelar_pedido else "pendiente"

            def hacer_arca(sesion, tipo, _cuit_repres=cuit_repres, _cli=cli.nombre):
                nonlocal servicio_arca
                # Los botones Emitidos/Recibidos están solo en la entrada del
                # servicio: cada tipo arranca con Mis Comprobantes recién abierto.
                if servicio_arca is not None:
                    try:
                        servicio_arca.close()
                    except Exception:
                        pass
                    servicio_arca = None
                for intento in (1, 2):
                    if servicio_arca is None or servicio_arca.is_closed():
                        servicio_arca = sesion.abrir_mis_comprobantes(_cuit_repres)
                    try:
                        return sesion.descargar(
                            servicio_arca,
                            tipo,
                            p["desde"],
                            p["hasta"],
                            _cli,
                            str(carpeta),
                            bajar_excel=True,
                            # El CSV de ARCA es el que se sube a Xubio («Subir a
                            # Xubio» deja solo las filas faltantes, sin reescribirlas).
                            # Los clientes sin Xubio (MATERIALES) no lo usan.
                            bajar_csv=_cli not in p.get("libro_propio", []),
                        )
                    except (SesionVencida, FiltroNoDisponible, PlaywrightTimeout) as exc:
                        # PlaywrightTimeout: ARCA lento (no abrió la pestaña o no
                        # respondió un clic): se reabre Mis Comprobantes como con el filtro.
                        if intento == 2:
                            raise
                        try:
                            servicio_arca.close()
                        except Exception:
                            pass
                        servicio_arca = None
                        if isinstance(exc, SesionVencida):
                            ej.registrar(
                                "      [AVISO]: Sesión de ARCA vencida. "
                                "Se renueva y se reintenta..."
                            )
                            sesion.renovar()
                        else:
                            ej.registrar(
                                "      [AVISO]: ARCA está tardando en responder. "
                                "Se vuelve a abrir Mis Comprobantes y se reintenta..."
                            )
                            # Un respiro: con ARCA lento, reabrir al instante vuelve a fallar.
                            time.sleep(config.ARCA_ESPERA_REINTENTO_S)
                return None

            def correr_pasos_arca(gestor, _pasos=[x for x in cli.pasos if x.id.startswith("arca_") and toca(x)]):
                """Hilo de ARCA: Ventas y Compras en la misma sesión."""
                nonlocal servicio_arca
                try:
                    for paso in _pasos:
                        if ej.corte_pedido:
                            no_llego(paso)
                            continue
                        ej.registrar(f" -> {paso.etiqueta}")
                        tipo = "Emitidos" if paso.id == "arca_ventas" else "Recibidos"

                        def hacer_paso_arca(_tipo=tipo):
                            if error_credencial is not None:
                                raise error_credencial
                            sesion = gestor.arca(cuit_login, clave_arca)
                            return hacer_arca(sesion, _tipo)

                        _correr_paso(ej, paso, hacer_paso_arca)
                        cli.archivos = listar_archivos(carpeta, inicio_cliente)
                finally:
                    if servicio_arca is not None:
                        try:
                            servicio_arca.close()
                        except Exception:
                            pass
                        servicio_arca = None

            def correr_paso_xubio(_gestor, _pasos=[x for x in cli.pasos if x.id == "xubio" and toca(x)]):
                """Hilo de Xubio: corre a la par de ARCA."""
                for paso in _pasos:
                    if ej.corte_pedido:
                        no_llego(paso)
                        continue
                    ej.registrar(f" -> {paso.etiqueta}")
                    cli.xubio_fallidos = []

                    def hacer_libro_propio(_cli=cli.nombre, _carpeta=carpeta):
                        """Copia el Libro IVA cargado a mano con el nombre que espera la auditoría."""
                        nombre_seguro = "".join(c for c in _cli if c.isalnum() or c in "._- ").strip()
                        desde, hasta = p["desde"].replace("/", "-"), p["hasta"].replace("/", "-")
                        for op, elegida in (("Ventas", p["ventas"]), ("Compras", p["compras"])):
                            if not elegida:
                                continue
                            origen = libros_propios.ruta((p.get("libros", {}).get(_cli) or {}).get(op, ""))
                            if origen is None:
                                raise ArchivoNoEncontrado(
                                    f"Falta el Libro IVA de {op} de {_cli}: cargalo en Nuevo control y volvé a correrlo.",
                                    detalle={"cliente": _cli, "paso": "xubio"},
                                )
                            destino = Path(_carpeta) / f"IVA {op.upper()} - {nombre_seguro} - {desde} al {hasta}.xlsx"
                            shutil.copyfile(origen, destino)
                            ej.registrar(
                                f"      [OK]: Libro IVA {op} del sistema del cliente "
                                f"(«{libros_propios.nombre_original((p['libros'][_cli])[op]) or origen.name}»)."
                            )

                    def hacer_xubio():
                        if cli.nombre in p.get("libro_propio", []):
                            return hacer_libro_propio()
                        resultado = servicio.sesion_xubio(cli.nombre, ej.registrar).descargar(
                            cli.nombre,
                            p["desde"],
                            p["hasta"],
                            p["ventas"],
                            p["compras"],
                            str(carpeta),
                        )
                        # Si falla un libro se anota y sigue con el otro:
                        # se guarda cuál falló para no auditar contra un libro vacío.
                        for e in getattr(resultado, "errores", None) or []:
                            tipo_fallido = (e.get("detalle") or {}).get("tipo")
                            if tipo_fallido:
                                cli.xubio_fallidos.append(tipo_fallido)
                        return resultado

                    _correr_paso(ej, paso, hacer_xubio)
                    cli.archivos = listar_archivos(carpeta, inicio_cliente)

            # ARCA y Xubio no dependen uno del otro: se bajan en paralelo, cada
            # uno en su hilo (ARCA con su navegador; Xubio, por su API). La auditoría espera a los dos.
            futuros = []
            if any(x.id.startswith("arca_") and toca(x) for x in cli.pasos):
                futuros.append(hilo_arca.enviar(correr_pasos_arca))
            if any(x.id == "xubio" and toca(x) for x in cli.pasos):
                futuros.append(hilo_xubio.enviar(correr_paso_xubio))
            for futuro in futuros:
                futuro.result()

            for paso in cli.pasos:
                if not paso.id.startswith("auditoria_") or not toca(paso):
                    continue
                if ej.corte_pedido:
                    no_llego(paso)
                    continue
                operacion = "Ventas" if paso.id == "auditoria_ventas" else "Compras"
                # Sin la descarga de ARCA o de Xubio no hay nada que cruzar: el
                # paso queda omitido en vez de cruzar contra un libro vacío (eso
                # daría todo como faltante). Cuenta también el «aviso»: el bot
                # registró un error aunque no haya cortado.
                fallidos = [
                    x.etiqueta
                    for x in cli.pasos
                    if (x.id == f"arca_{operacion.lower()}" and x.estado in ("error", "aviso"))
                    or (x.id == "xubio" and x.estado == "error")
                ]
                if operacion in cli.xubio_fallidos:
                    fallidos.append(f"Xubio (Libro IVA {operacion})")
                if fallidos:
                    paso.estado = "omitido"
                    paso.mensaje = f"No se cruzó: falló {' y '.join(fallidos)}."
                    ej.registrar(f" -> {paso.etiqueta}: omitida ({paso.mensaje})", "aviso")
                    continue
                ej.registrar(f" -> {paso.etiqueta}")
                # Xubio corrió bien en este control: si no dejó el Libro IVA es
                # porque no tenía registros («Sin registros»), no un error.
                xubio_sin_registros = any(x.id == "xubio" and x.estado in ("ok", "aviso") for x in cli.pasos)
                errores_auditoria: list[dict] = []
                datos_cruce: list[dict] = []
                _correr_paso(
                    ej,
                    paso,
                    lambda op=operacion: procesar_cruce(
                        cli.nombre,
                        op,
                        p["desde"],
                        p["hasta"],
                        str(carpeta),
                        log=ej.registrar,
                        avisar_errores=errores_auditoria.extend,
                        avisar_resumen=lambda r, _c=cli.nombre: ej.resumenes.append({**r, "cliente": _c}),
                        avisar_datos=datos_cruce.append,
                        libro_xubio_vacio=xubio_sin_registros,
                    ),
                )
                # Lo que encontró la auditoría no frena el control: el paso queda
                # OK y los errores se muestran al terminar, con cómo solucionarlos
                # (ventana de errores en la web).
                for e in errores_auditoria:
                    ej.advertencias.append({**e, "cliente": cli.nombre})
                if paso.estado == "ok":
                    _dejar_auxiliar(ej, cli.nombre, operacion, p["desde"], carpeta, datos_cruce)

            # Pasos que fallaron (login, empresa de Xubio, descargas...): también
            # van a la ventana de errores, con qué revisar.
            for x in cli.pasos:
                if x.estado in ("error", "aviso") and x.mensaje:
                    ej.advertencias.append(_error_de_paso(cli.nombre, x))

            cli.archivos = listar_archivos(carpeta, inicio_cliente)
            if not cli.archivos and descartar_si_vacia(carpeta):
                # No bajó nada: el control no cuenta y el próximo usa este número.
                ej.registrar(
                    f" -> No se generó ningún archivo: se borró la carpeta «{carpeta.name}» "
                    "y el próximo control del período usa ese número.",
                    "aviso",
                )
                cli.carpeta = ""
            cli.estado = (
                "con_errores"
                if any(x.estado in ("error", "aviso") for x in cli.pasos)
                else "ok"
            )
            if ej.cancelar_pedido and any(x.estado == "omitido" for x in cli.pasos):
                cli.estado = "cancelado"
            elif _falta_hacer(cli):
                cli.estado = "pendiente"  # se frenó por la mitad: lo que falta se hace al reanudar
            ej.registrar("-----------------------------------------")

        # Al reanudar, los que ya se hicieron no se tocan.
        por_hacer = [(i, c) for i, c in enumerate(ej.clientes) if c.estado == "pendiente"]
        for n, (indice, cli) in enumerate(por_hacer):
            if ej.corte_pedido:
                break
            if _empezado(cli):
                _olvidar_errores_de_paso(ej, cli)
            procesar_cliente(indice, cli, sigue=_empezado(cli))

            if n < len(por_hacer) - 1 and not ej.corte_pedido:
                accion = _pausa(ej, cli.nombre)
                if accion == "cancelar":
                    ej.cancelar_pedido = True
                elif accion == "frenar":
                    ej.frenar_pedido = True
                elif accion == "no_preguntar":
                    ej.preguntar = False

        # Reintento: lo que falló por ARCA o Xubio (sesión vencida, corte de
        # internet, sitio lento) casi siempre anda en otro intento. Se vuelve a
        # probar solo lo que falló, hasta REINTENTOS_VUELTAS veces, con una espera
        # antes de cada vuelta (el sitio suele estar lento un rato). El registro
        # dice qué falló, en qué intento va y si se arregló.
        vueltas = max(0, config.REINTENTOS_VUELTAS)
        for vuelta in range(1, vueltas + 1):
            a_reintentar = [
                (indice, cli) for indice, cli in enumerate(ej.clientes) if _pasos_a_reintentar(ej, cli)
            ]
            if not a_reintentar or ej.corte_pedido:
                break
            espera = config.REINTENTO_ESPERA_S * vuelta
            ej.registrar(
                f"[REINTENTO] Intento {vuelta + 1} de {vueltas + 1}: {len(a_reintentar)} "
                f"cliente(s) con fallas de ARCA o Xubio. Se vuelven a probar los pasos que "
                f"fallaron{f' en {espera:g} s' if espera else ''}.",
                "aviso",
            )
            for _indice, cli in a_reintentar:
                for x in _pasos_a_reintentar(ej, cli):
                    ej.registrar(f"   · {cli.nombre} · {x.etiqueta}: {x.mensaje or 'falló'}", "aviso")
            if not _esperar_o_cancelar(ej, espera):
                break
            for indice, cli in a_reintentar:
                if ej.corte_pedido:
                    break
                fallidos = _pasos_a_reintentar(ej, cli)
                etiquetas = [x.etiqueta for x in fallidos]
                for x in fallidos:
                    x.estado, x.mensaje, x.inicio, x.fin = "pendiente", "", None, None
                # Las auditorías que no se pudieron hacer por esas fallas, también.
                ops = {x.id.split("_", 1)[1] for x in fallidos if x.id.startswith("arca_")}
                if any(x.id == "xubio" for x in fallidos):
                    ops |= {"ventas", "compras"}
                for x in cli.pasos:
                    if x.id.startswith("auditoria_") and x.id.split("_", 1)[1] in ops and x.estado != "ok":
                        x.estado, x.mensaje, x.inicio, x.fin = "pendiente", "", None, None
                # Los errores de paso de este cliente se vuelven a armar al terminar.
                _olvidar_errores_de_paso(ej, cli)
                procesar_cliente(indice, cli, reintento=True)
                if any(x.estado in ("pendiente", "omitido") for x in fallidos):
                    break  # se frenó o canceló antes de volver a probarlos todos
                siguen = [x for x in cli.pasos if x.etiqueta in etiquetas and x.estado == "error"]
                if not siguen:
                    ej.registrar(
                        f"[REINTENTO OK] {cli.nombre}: {', '.join(etiquetas)} se arregló en el intento {vuelta + 1}.",
                        "ok",
                    )
                elif vuelta == vueltas or any(id(x) in ej._no_reintentar for x in siguen):
                    for x in siguen:
                        x.mensaje = f"{x.mensaje} (se probó {vuelta + 1} veces)".strip()
                    ej.registrar(
                        f"[REINTENTO] {cli.nombre}: {', '.join(x.etiqueta for x in siguen)} sigue fallando "
                        f"después de {vuelta + 1} intentos. Hay que revisarlo a mano.",
                        "error",
                    )

        if ej.cancelar_pedido:
            _cerrar_cancelado(ej)
        elif ej.frenar_pedido and any(_falta_hacer(c) or _pasos_a_reintentar(ej, c) for c in ej.clientes):
            # El estado cambia al final, con los navegadores cerrados: si no, se podría
            # reanudar mientras este hilo todavía está terminando.
            frenado = True
        else:
            ej.estado = "finalizada"
            con_errores = sum(1 for c in ej.clientes if c.estado == "con_errores")
            ej.mensaje = (
                "Terminó sin errores."
                if not con_errores
                else f"Terminó: {con_errores} cliente(s) con errores o avisos."
            )
            ej.registrar("[OK] PROCESO DE CONTROL DE FACTURAS FINALIZADO.", "ok")
    except Exception as exc:
        ej.estado = "error"
        ej.mensaje = f"El control se cortó: {mensaje_legible(str(exc))}"
        ej.registrar(f"[ERROR] El control se cortó: {exc}", "error")
    finally:
        hilo_arca.cerrar()
        hilo_xubio.cerrar()
        ej.pausa = None
        ej.cliente_actual = -1
        ej.terminada = _ahora()
        if frenado and ej.cancelar_pedido:
            _cerrar_cancelado(ej)  # se canceló mientras se terminaba de frenar
        elif frenado:
            faltan = sum(1 for c in ej.clientes if _falta_hacer(c))
            ej.mensaje = (
                f"Frenado: {len(ej.clientes) - faltan} de {len(ej.clientes)} cliente(s) hechos."
                if faltan
                else "Frenado antes de volver a probar lo que falló."
            )
            ej.registrar(f"[FRENADO] {ej.mensaje} «Reanudar» sigue con lo que falta.", "aviso")
            ej.estado = "frenada"
        ej.frenar_pedido = False
        _guardar(ej)


def ruta_archivo(ej: Ejecucion, indice: int, nombre: str) -> Path:
    """Un archivo generado para un cliente, sin salir de su carpeta."""
    if not 0 <= indice < len(ej.clientes) or not ej.clientes[indice].carpeta:
        raise ErrorEjecucion("Ese cliente no tiene carpeta en esta ejecución.", 404)
    if nombre not in {a["nombre"] for a in ej.clientes[indice].archivos}:
        raise ErrorEjecucion("Ese archivo no es de esta ejecución.", 404)
    carpeta = Path(ej.clientes[indice].carpeta).resolve()
    archivo = (carpeta / nombre).resolve()
    if not archivo.is_relative_to(carpeta) or not archivo.is_file():
        raise ErrorEjecucion("No se encontró el archivo.", 404)
    return archivo


def guardar_archivo(ej: Ejecucion, indice: int, nombre: str, destino: Path) -> dict:
    """Copia un archivo del cliente a la ruta elegida en «Guardar como»."""
    origen = ruta_archivo(ej, indice, nombre)
    try:
        shutil.copy2(origen, destino)
    except PermissionError as exc:
        raise ErrorEjecucion(
            f"No se pudo guardar «{Path(destino).name}»: ya existe y está abierto (¿en Excel?). Cerralo y volvé a intentar.", 409
        ) from exc
    except OSError as exc:
        raise ErrorEjecucion(f"No se pudo guardar «{destino}»: {exc}", 422) from exc
    return {"ruta": str(destino)}


def archivos_del_cliente(ej: Ejecucion, indice: int) -> tuple[Path, list[dict]]:
    """La carpeta de salida del cliente y sus archivos; error si no hay nada que bajar."""
    if not 0 <= indice < len(ej.clientes) or not ej.clientes[indice].carpeta:
        raise ErrorEjecucion("Ese cliente no tiene carpeta en esta ejecución.", 404)
    origen = Path(ej.clientes[indice].carpeta)
    # Solo los de este control (no todo lo que haya en la carpeta del mes).
    archivos = [a for a in ej.clientes[indice].archivos if (origen / a["nombre"]).is_file()]
    if not archivos:
        raise ErrorEjecucion("Ese cliente no tiene archivos generados.", 404)
    return origen, archivos


def operacion_de(nombre: str) -> str | None:
    """«Ventas» o «Compras» según el archivo; None si no se sabe."""
    n = nombre.casefold()
    if " emitidos " in n or n.startswith("iva ventas") or "facturas ventas" in n:
        return "Ventas"
    if " recibidos " in n or n.startswith("iva compras") or "facturas compras" in n:
        return "Compras"
    return None


def plan_de_archivos(ej: Ejecucion, indice: int) -> tuple[Path, list[tuple[str, Path]]]:
    """La carpeta de origen y, por archivo, su ruta relativa dentro de <mmaaaa>:
    `Control de facturas/<N° control>/…`, todos juntos (Ventas y Compras)."""
    origen, archivos = archivos_del_cliente(ej, indice)
    destino = Path(SUBCARPETA_CONTROL)
    if numero_de_carpeta(origen):
        destino = destino / origen.name
    return origen, [(a["nombre"], destino / a["nombre"]) for a in archivos]


def zip_de_archivos(ej: Ejecucion, indice: int) -> tuple[str, bytes]:
    """«Descargar todos» sin ventanas (servidor): un .zip con
    <Cliente>/<mmaaaa>/Control de facturas/<N° control>/…"""
    origen, plan = plan_de_archivos(ej, indice)
    _, mes, anio = parametros_de(ej.parametros, ej.clientes[indice].nombre)["desde"].split("/")
    raiz = Path(nombre_carpeta(ej.clientes[indice].nombre), f"{mes}{anio}")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        for nombre, relativa in plan:
            z.write(origen / nombre, (raiz / relativa).as_posix())
    return f"{raiz.parts[0]} - {mes}{anio}.zip", buffer.getvalue()


def _misma_carpeta(a: Path, b: Path) -> bool:
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return False


def exportar_archivos(
    ej: Ejecucion, indice: int, destino: Path | None, base_por_defecto: Path | None = None
) -> dict:
    """Copia los archivos del cliente con el formato de la app de escritorio y DRLiqui.

    - Con carpeta elegida: se crea adentro la del cliente, igual que en Descargas:
      `<elegida>/<Cliente>/<mmaaaa>/Control de facturas/`. Si lo elegido ya es la
      carpeta del cliente (se llama igual), no se repite: `<elegida>/<mmaaaa>/…`.
    - Sin carpeta elegida: se crea la del cliente en Descargas:
      `<Descargas>/<Cliente>/<mmaaaa>/Control de facturas/`. Si vuelve Descargas
      misma (la ventana abre ahí y se tocó «Seleccionar carpeta» sin entrar a
      ninguna) cuenta como sin elegir.
    - Ventas y Compras van juntos, sin subcarpetas por operación.

    Si uno no se puede copiar (por ejemplo, ya existe y está abierto en Excel),
    los demás se copian igual y ese queda en `fallas`.
    """
    origen, plan = plan_de_archivos(ej, indice)
    _, mes, anio = parametros_de(ej.parametros, ej.clientes[indice].nombre)["desde"].split("/")
    base = Path(base_por_defecto or Path.home() / "Downloads")
    if destino is not None and _misma_carpeta(destino, base):
        destino = None
    try:
        if destino is not None:
            if not Path(destino).is_dir():
                raise ErrorEjecucion(f"La carpeta «{destino}» no existe.", 422)
            del_cliente = nombre_carpeta(ej.clientes[indice].nombre)
            raiz = Path(destino)
            if raiz.name.casefold() != del_cliente.casefold():
                raiz = raiz / del_cliente
            carpeta = raiz / f"{mes}{anio}"
            carpeta.mkdir(parents=True, exist_ok=True)
        else:
            # carpeta_cliente ya incluye «Control de facturas»; el plan la agrega.
            carpeta = carpeta_cliente(base, ej.clientes[indice].nombre, mes, anio).parent
    except OSError as exc:
        raise ErrorEjecucion(f"No se pudo crear la carpeta para los archivos: {exc}", 422) from exc

    copiados: list[str] = []
    fallas: list[dict] = []
    for nombre, relativa in plan:
        destino_archivo = carpeta / relativa
        try:
            destino_archivo.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(origen / nombre, destino_archivo)
            copiados.append(nombre)
        except PermissionError:
            fallas.append({"nombre": nombre, "motivo": "Ya existe y está abierto (¿en Excel?). Cerralo y volvé a descargar."})
        except OSError as exc:
            fallas.append({"nombre": nombre, "motivo": str(exc)})
    carpeta_final = carpeta / plan[0][1].parent if plan else carpeta / SUBCARPETA_CONTROL
    return {"carpeta": str(carpeta_final), "elegida": destino is not None, "copiados": copiados, "fallas": fallas}



# --- Aplicar cambios: corregir el Libro IVA y volver a cruzar -------------------

SUFIJO_CORREGIDO = " - corregido"
_lock_aplicar = threading.Lock()


def _con_sufijo(nombre: str) -> str:
    base = Path(nombre)
    return f"{base.stem}{SUFIJO_CORREGIDO}{base.suffix}"


def es_corregido(nombre: str) -> bool:
    return Path(nombre).stem.endswith(SUFIJO_CORREGIDO)


def _archivo_de(cli: ClienteEnCurso, patron: str, extensiones: tuple[str, ...] = (".xlsx", ".xls")) -> str | None:
    """El archivo original (no el corregido) del cliente que empieza con ``patron``.
    Por defecto solo Excel: ARCA deja también su CSV con el mismo nombre."""
    for a in cli.archivos:
        nombre = a["nombre"]
        if (
            nombre.lower().startswith(patron.lower())
            and nombre.lower().endswith(extensiones)
            and not es_corregido(nombre)
        ):
            return nombre
    return None


def originales_arca_de(ej: Ejecucion, indice: int, operacion: str) -> list[Path]:
    """Lo que exportó ARCA con «CSV» en este control para la operación (un .zip por
    tramo del período), tal cual lo bajó: es lo que se sube a Xubio."""
    if not 0 <= indice < len(ej.clientes):
        raise ErrorEjecucion("Ese cliente no es de esta ejecución.", 404)
    cli = ej.clientes[indice]
    tipo = "emitidos" if operacion == "Ventas" else "recibidos"
    nombres = [
        a["nombre"] for a in cli.archivos
        if a["nombre"].lower().startswith(f"comprobantes_consulta_csv_{tipo}")
    ]
    if not nombres:
        # Controles de ayer: el .zip de ARCA quedó guardado como «Mis comprobantes - … .csv».
        viejo = _archivo_de(cli, f"Mis comprobantes - {tipo.capitalize()} - ", (".csv",))
        if viejo and ruta_archivo(ej, indice, viejo).read_bytes()[:2] == b"PK":
            nombres = [viejo]
    if not nombres:
        raise ErrorEjecucion(
            f"Este control no tiene el archivo CSV de ARCA de {operacion}. Volvé a correr el "
            "control para subirlo a Xubio.",
            404,
        )
    return [ruta_archivo(ej, indice, n) for n in nombres]


def aplicar_cambios(ej: Ejecucion, cambios: list[dict]) -> dict:
    """Corrige en el Libro IVA del control las celdas elegidas (letra, tipo, importe o
    CUIT con el dato de ARCA) y vuelve a correr el cruce sobre el mismo AUX.

    No quedan copias aparte: el Libro IVA y el «AUX … N° control.xlsx» de la carpeta
    del control se reemplazan por los corregidos (lo arreglado deja de estar en rojo).
    Los hallazgos y el resumen de esa operación se reemplazan por los del cruce nuevo.
    """
    if ej.estado not in ESTADOS_FINALES:
        raise ErrorEjecucion("El control todavía está corriendo.", 409)
    if not cambios:
        raise ErrorEjecucion("No hay cambios para aplicar.", 422)
    por_operacion: dict[tuple[str, str], list[dict]] = {}
    for c in cambios:
        por_operacion.setdefault((c["cliente"], c["operacion"]), []).append(c)

    if not _lock_aplicar.acquire(blocking=False):
        raise ErrorEjecucion("Ya se están aplicando cambios. Esperá a que termine.", 409)
    resultados: list[dict] = []
    fallas: list[ErrorEjecucion] = []
    try:
        # Cada cliente y operación por su cuenta: si uno falla (por ejemplo, su
        # Excel está abierto), los demás se aplican igual y se informa cuál no.
        for (nombre, operacion), lista in por_operacion.items():
            indice = next((i for i, c in enumerate(ej.clientes) if c.nombre == nombre), None)
            try:
                if indice is None:
                    raise ErrorEjecucion(f"«{nombre}» no es un cliente de este control.", 404)
                resultados.append(_aplicar_en(ej, indice, operacion, lista))
            except ErrorEjecucion as exc:
                fallas.append(exc)
                resultados.append({
                    "cliente": nombre, "indice": indice if indice is not None else -1, "operacion": operacion,
                    "aplicados": 0, "no_aplicados": [], "libro": None, "aux": None, "error": exc.mensaje,
                })
        if fallas and len(fallas) == len(resultados):
            raise fallas[0] if len(fallas) == 1 else ErrorEjecucion(
                " ".join(r["error"] for r in resultados), fallas[0].estado
            )
        return {"resultados": resultados, "ejecucion": ej.detalle()}
    finally:
        try:
            # Lo que sí se aplicó queda guardado aunque otra operación haya fallado.
            if len(fallas) < len(resultados):
                _guardar(ej)
        finally:
            _lock_aplicar.release()


def _aplicar_en(ej: Ejecucion, indice: int, operacion: str, cambios: list[dict]) -> dict:
    cli = ej.clientes[indice]
    if not cli.carpeta or not Path(cli.carpeta).is_dir():
        raise ErrorEjecucion(f"No está la carpeta del control de {cli.nombre}.", 404)
    carpeta = Path(cli.carpeta)
    libro = _archivo_de(cli, f"IVA {operacion.upper()} - ")
    tipo_arca = "Emitidos" if operacion == "Ventas" else "Recibidos"
    arca = _archivo_de(cli, f"Mis comprobantes - {tipo_arca} - ")
    aux = _archivo_de(cli, f"AUX - Control de facturas {operacion} ") or _archivo_de(cli, f"Control de facturas {operacion} ")
    if not libro or not arca or not aux:
        faltan = [n for n, v in (("Libro IVA", libro), ("ARCA", arca), ("AUX", aux)) if not v]
        raise ErrorEjecucion(
            f"{cli.nombre} · {operacion}: falta {', '.join(faltan)} en la carpeta del control.", 422
        )
    ruta_libro = carpeta / libro
    ruta_aux = carpeta / aux
    # Controles viejos dejaban copias «… - corregido»: si están, se parte de esa
    # (tiene los cambios anteriores) y después se borran.
    viejos = [p for p in (carpeta / _con_sufijo(libro), carpeta / _con_sufijo(aux)) if p.is_file()]
    origen = viejos[0] if viejos and viejos[0].name == _con_sufijo(libro) else ruta_libro
    # Si algo falla, el Libro IVA y el AUX vuelven a como estaban: así los archivos
    # y los hallazgos guardados nunca quedan desparejos.
    try:
        previo_libro = ruta_libro.read_bytes()
        previo_aux = ruta_aux.read_bytes() if ruta_aux.is_file() else None
    except OSError as exc:
        raise ErrorEjecucion(f"No se pudo leer el Libro IVA de {cli.nombre}: {exc}", 422) from exc
    try:
        hecho = corregir_libro(origen, ruta_libro, [{k: v for k, v in c.items() if k not in ("cliente", "operacion")} for c in cambios])
    except ArchivoEnUso as exc:
        raise ErrorEjecucion(f"{cli.nombre} · {operacion}: {exc}", 409) from exc
    except (LibroIlegible, OSError) as exc:
        raise ErrorEjecucion(f"No se pudo corregir el Libro IVA de {cli.nombre}: {exc}", 422) from exc

    def deshacer_libro() -> None:
        for ruta, previo in ((ruta_libro, previo_libro), (ruta_aux, previo_aux)):
            try:
                if previo is None:
                    ruta.unlink(missing_ok=True)
                else:
                    ruta.write_bytes(previo)
            except OSError:
                pass

    errores: list[dict] = []
    resumenes: list[dict] = []
    datos_cruce: list[dict] = []
    log: list[str] = []
    try:
        procesar_cruce(
            cli.nombre,
            operacion,
            parametros_de(ej.parametros, cli.nombre)["desde"],
            parametros_de(ej.parametros, cli.nombre)["hasta"],
            str(carpeta),
            ruta_arca_manual=str(carpeta / arca),
            ruta_xubio_manual=str(ruta_libro),
            ruta_salida_manual=str(ruta_aux),
            log=log.append,
            avisar_errores=errores.extend,
            avisar_resumen=resumenes.append,
            avisar_datos=datos_cruce.append,
        )
    except ArchivoEnUso as exc:
        deshacer_libro()
        raise ErrorEjecucion(f"{cli.nombre} · {operacion}: {exc} No se aplicó ningún cambio.", 409) from exc
    except BotError as exc:
        deshacer_libro()
        raise ErrorEjecucion(f"No se pudo volver a cruzar {cli.nombre} · {operacion}: {exc}", 422) from exc
    except Exception as exc:
        deshacer_libro()
        raise ErrorEjecucion(
            f"No se pudo volver a cruzar {cli.nombre} · {operacion}: {mensaje_legible(str(exc))} "
            "No se aplicó ningún cambio.",
            500,
        ) from exc

    # Los hallazgos de esa operación pasan a ser los del cruce nuevo (los pasos que
    # fallaron, sin operación, quedan).
    ej.advertencias = [
        a for a in ej.advertencias
        if not (a.get("cliente") == cli.nombre and a.get("operacion") == operacion and a.get("tipo") != "paso_error")
    ] + [{**e, "cliente": cli.nombre} for e in errores]
    ej.resumenes = [
        r for r in ej.resumenes if not (r.get("cliente") == cli.nombre and r.get("operacion") == operacion)
    ] + [{**r, "cliente": cli.nombre} for r in resumenes]

    for p in viejos:
        try:
            p.unlink()
        except OSError:
            pass
    nombres = {a["nombre"] for a in cli.archivos if not es_corregido(a["nombre"])}
    desde = parametros_de(ej.parametros, cli.nombre)["desde"]
    if nombre_auxiliar(operacion, desde, cli.nombre) in nombres:
        _dejar_auxiliar(ej, cli.nombre, operacion, desde, carpeta, datos_cruce)
    cli.archivos = [a for a in listar_archivos(carpeta) if a["nombre"] in nombres]
    previo = cli.corregidos.get(operacion) or {}
    cli.corregidos[operacion] = {
        "libro": ruta_libro.name,
        "aux": ruta_aux.name,
        "fecha": _ahora(),
        "cambios": list(previo.get("cambios") or []) + [
            {k: v for k, v in c.items() if k in ("campo", "cuit", "pv", "numero", "comprobante", "valor_arca", "antes", "despues")}
            for c in hecho["aplicados"]
        ],
    }
    ej.registrar(
        f"[CAMBIOS] {cli.nombre} · {operacion}: {len(hecho['aplicados'])} aplicado(s) con el dato "
        f"de ARCA en «{ruta_libro.name}»; control actualizado «{ruta_aux.name}».",
        "ok",
    )
    return {
        "cliente": cli.nombre,
        "indice": indice,
        "operacion": operacion,
        "aplicados": len(hecho["aplicados"]),
        "no_aplicados": hecho["no_aplicados"],
        "libro": ruta_libro.name,
        "aux": ruta_aux.name,
    }
