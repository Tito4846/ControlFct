"""«Subir a Xubio» en dos carriles: la API primero y el bot solo para las excepciones.

1. Se clasifica cada comprobante (``xubio_api.enrutador``) antes de mandar nada.
2. Los del carril API se crean uno por uno. El que la API rechaza por no soportarlo pasa
   a la cola del bot; el que tiene un dato mal, no.
3. Si quedó algo en la cola, recién ahí se abre el navegador, se importa un archivo con
   solo esos comprobantes y se cierra.

Para no duplicar, antes de abrir el bot se miran los que ya están en Xubio y los que el
bot ya importó. Si se corta después de apretar «Importar», quedan como dudosos y no se
vuelven a subir salvo que la persona lo pida (``repetir``).
"""

from __future__ import annotations

import logging
import re
import tempfile
import threading
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from ..auditor.csv_arca import _norm
from ..core import base_xubio, config
from ..core.errors import BotError
from ..xubio_api.carga import Resultado
from ..xubio_api.enrutador import BOT, clasificar
from ..xubio_api.lectura import Comprobante

logger = logging.getLogger("modulonuevo.xubio")  # va a backend.log

# (los renglones que van) -> (nombre, contenido) del archivo para el bot
Recorte = Callable[[set[int]], tuple[str, bytes]]
Log = Callable[[str], None]

# Un solo navegador de Xubio a la vez, para todos los clientes: es lo que más memoria usa.
_turno_bot = threading.Lock()
ESPERA_TURNO_S = 600

_ADENTRO = ("creado", "ya_estaba", "revisar")


def _clave(c: Comprobante) -> str:
    return f"{c.tipo}|{c.numero}|{c.documento or _norm(c.nombre)}|{c.fecha}"


def _cuantos(n: int, uno: str, varios: str) -> str:
    return f"{n} {uno if n == 1 else varios}"


class CargaHibrida:
    def __init__(
        self, cliente: str, operacion: str, archivo: str, sesion, abrir_bot: Callable, recortar: Recorte,
        explicar: Callable[[BaseException], str] = str, repetir: bool = False, log: Log = logger.info,
    ) -> None:
        self.cliente = cliente
        self.operacion = operacion
        self.archivo = archivo
        self.sesion = sesion  # xubio_api.SesionXubio
        self.abrir_bot = abrir_bot  # devuelve bots.xubio.SesionXubio, sin abrir
        self.recortar = recortar
        self.explicar = explicar
        self.repetir = repetir
        self.log = log
        self.lote = ""

    def correr(self, comprobantes: list[Comprobante]) -> dict:
        self.lote = base_xubio.crear_lote(self.cliente, self.operacion, self.archivo)
        try:
            self.sesion.asegurar()  # si la credencial no anda, no se empieza
            resultados: dict[int, Resultado] = {}
            avisos = self._por_api(comprobantes, resultados)
            self._por_bot(comprobantes, resultados)
        except Exception as exc:
            self._en_base(base_xubio.terminar_lote, self.lote, "fallado", {"error": self.explicar(exc)})
            raise
        orden = [resultados[i] for i in range(len(comprobantes))]
        resumen = self._resumen(orden)
        self._en_base(base_xubio.terminar_lote, self.lote, "terminado", resumen)
        importado, mensaje = self._mensaje(orden)
        return {
            "lote": self.lote,
            # True: están todos en Xubio · False: no se cargó ninguno · None: una parte, o hay algo para revisar.
            "importado": importado,
            "mensaje": mensaje,
            "comprobantes": [r.a_dict() for r in orden],
            "avisos": avisos,
            "resumen": resumen,
        }

    def _en_base(self, accion: Callable, *args) -> None:
        """Lo que se anota después de cargar: si falla, lo cargado igual se informa."""
        try:
            accion(*args)
        except Exception:
            logger.exception("Subir a Xubio: no se pudo anotar en la base.")

    def _anotar(self, resultados: dict[int, Resultado], indices: list[int]) -> None:
        self._en_base(base_xubio.anotar_eventos, self.lote, [
            {"orden": i, "carril": r.carril, "numero": r.numero, "nombre": r.nombre, "estado": r.estado,
             "mensaje": ". ".join(x for x in (r.motivo, r.mensaje) if x)}
            for i in indices if (r := resultados[i])
        ])

    # -- carril 1 ------------------------------------------------------------------
    def _por_api(self, comprobantes: list[Comprobante], resultados: dict[int, Resultado]) -> list[str]:
        """Deja en ``resultados`` los de la API y, en estado «pendiente», los que son para el bot."""
        api: list[int] = []
        for i, c in enumerate(comprobantes):
            ruta = clasificar(c, self.operacion)
            if ruta.carril == BOT and not c.problema:
                resultados[i] = Resultado(c.numero, c.nombre, "pendiente", carril=BOT, motivo=ruta.motivo)
            else:
                api.append(i)
        self.log(f"      {len(api)} por la API y {len(resultados)} para el bot.")
        if not api:
            return []
        cargados, avisos = self.sesion.cargar(self.operacion, [comprobantes[i] for i in api])
        for i, r in zip(api, cargados, strict=True):
            if r.limite:
                r = Resultado(r.numero, r.nombre, "pendiente", carril=BOT, motivo=r.mensaje)
            resultados[i] = r
        self._anotar(resultados, api)
        return avisos

    # -- carril 2 ------------------------------------------------------------------
    def _por_bot(self, comprobantes: list[Comprobante], resultados: dict[int, Resultado]) -> None:
        cola = [i for i, r in sorted(resultados.items()) if r.estado == "pendiente"]
        if not cola:
            return

        def poner(indices: list[int], estado: str, mensaje: str = "", repetible: bool = False) -> None:
            for i in indices:
                resultados[i].estado, resultados[i].mensaje, resultados[i].repetible = estado, mensaje, repetible

        try:
            self._importar(comprobantes, resultados, cola, poner)
        except Exception as exc:
            # Lo de la API ya está cargado: se informa igual.
            logger.exception("Subir a Xubio: el carril del bot no pudo empezar.")
            poner([i for i in cola if resultados[i].estado == "pendiente"], "pendiente", self.explicar(exc))
        self._anotar(resultados, cola)

    def _importar(self, comprobantes, resultados, cola: list[int], poner) -> None:
        claves = {i: _clave(comprobantes[i]) for i in cola}
        encontrados = self._ya_estan(comprobantes, cola)
        poner(encontrados, "ya_estaba", "ya estaba en Xubio: no se repitió")
        antes = {} if self.repetir else base_xubio.enviadas(self.cliente, self.operacion)
        for i in (i for i in cola if i not in encontrados and claves[i] in antes):
            estado, cuando = antes[claves[i]]
            cuando = f"{cuando[8:10]}/{cuando[5:7]} a las {cuando[11:16]}"
            if estado == "creado":
                poner([i], "ya_estaba", f"el bot ya lo subió el {cuando}: no se repitió", repetible=True)
            else:
                poner([i], "dudoso", f"el bot lo intentó el {cuando} y no se supo si quedó: fijate en Xubio antes de repetirlo", repetible=True)
        cola = [i for i in cola if resultados[i].estado == "pendiente"]
        if not cola:
            return

        base_xubio.encolar(self.lote, self.cliente, self.operacion, [
            {"clave": claves[i], "numero": resultados[i].numero, "nombre": resultados[i].nombre, "motivo": resultados[i].motivo}
            for i in cola
        ])

        def cerrar(indices: list[int], estado: str, mensaje: str) -> None:
            poner(indices, estado, mensaje, repetible=estado == "dudoso")
            self._en_base(base_xubio.marcar, self.cliente, self.operacion, {claves[i]: (estado, mensaje) for i in indices})

        if not config.XUBIO_BOT:
            return cerrar(cola, "pendiente", "el bot de Xubio está apagado: importalo a mano desde Xubio")
        try:
            bot = self.abrir_bot()
        except BotError as exc:
            return cerrar(cola, "pendiente", self.explicar(exc))
        nombre, contenido = self.recortar({comprobantes[i].origen for i in cola})
        if not _turno_bot.acquire(timeout=ESPERA_TURNO_S):
            return cerrar(cola, "pendiente", "el bot de Xubio está ocupado con otro cliente: volvé a subirlo en un rato")
        try:
            importado, mensaje = self._correr_bot(bot, nombre, contenido, [claves[i] for i in cola])
        finally:
            _turno_bot.release()

        # Lo que dice la pantalla puede no ser por comprobante: se confirma con la API.
        try:
            estan = self._ya_estan(comprobantes, cola)
        except BotError:
            estan = []
        if estan:
            cerrar(estan, "creado", "")
        if resto := [i for i in cola if i not in estan]:
            if importado is None:
                cerrar(resto, "dudoso", f"no se sabe si quedó cargado, fijate en Xubio: {mensaje}")
            else:
                cerrar(resto, "creado" if importado else "error", "" if importado else mensaje)

    def _ya_estan(self, comprobantes, indices: list[int]) -> list[int]:
        estan = self.sesion.ya_estan(self.operacion, [comprobantes[i] for i in indices])
        return [i for i, esta in zip(indices, estan, strict=True) if esta]

    def _correr_bot(self, bot, nombre: str, contenido: bytes, claves: list[str]) -> tuple[bool | None, str]:
        """Abre el navegador, importa y lo cierra. (True importó · False no · None no se sabe, mensaje)."""
        apretado = False
        salida: dict = {}

        def al_importar() -> None:
            nonlocal apretado
            # Primero en la base: si el proceso se muere acá, no se vuelve a subir solo.
            base_xubio.marcar(self.cliente, self.operacion, {k: ("enviado", "") for k in claves})
            apretado = True

        self.log(f"      Se abre el bot de Xubio para {_cuantos(len(claves), 'comprobante', 'comprobantes')}.")
        try:
            with tempfile.TemporaryDirectory(prefix="xubio-", ignore_cleanup_errors=True) as carpeta:
                ruta = Path(carpeta) / re.sub(r'[<>:"/\\|?*]', "-", nombre)
                ruta.write_bytes(contenido)
                with bot as abierto:
                    salida = abierto.importar(self.cliente, self.operacion, str(ruta), al_importar)
        except Exception as exc:
            if not salida:  # si ya había respuesta, falló solo el cierre
                logger.warning("Subir a Xubio: el bot falló (%s).", type(exc).__name__)
                return (None if apretado else False), self.explicar(exc)
        self.log("      Se cerró el bot de Xubio.")
        return salida.get("importado"), salida.get("mensaje") or ""

    # -- cómo terminó --------------------------------------------------------------
    def _resumen(self, resultados: list[Resultado]) -> dict:
        def carril(nombre: str) -> dict:
            suyos = Counter(r.estado for r in resultados if r.carril == nombre)
            return {
                "total": sum(suyos.values()), "exitosos": suyos["creado"] + suyos["revisar"], "ya_estaban": suyos["ya_estaba"],
                "errores": suyos["error"], "sin_confirmar": suyos["dudoso"], "pendientes": suyos["pendiente"],
            }

        return {
            "api": carril("api"),
            "bot": carril(BOT),
            "creados": list(self.sesion.creados),
            "rechazos": [
                {"numero": r.numero, "nombre": r.nombre, "carril": r.carril, "estado": r.estado, "motivo": r.mensaje or r.motivo}
                for r in resultados if r.estado not in _ADENTRO
            ],
        }

    @staticmethod
    def _mensaje(resultados: list[Resultado]) -> tuple[bool | None, str]:
        n = Counter(r.estado for r in resultados)
        cargados = n["creado"] + n["revisar"]
        por_bot = sum(1 for r in resultados if r.carril == BOT and r.estado == "creado")
        partes = []
        if cargados:
            partes.append(_cuantos(cargados, "comprobante cargado", "comprobantes cargados") + (f" ({por_bot} por el bot)" if por_bot else ""))
        if n["ya_estaba"]:
            partes.append(_cuantos(n["ya_estaba"], "ya estaba en Xubio", "ya estaban en Xubio"))
        for estado, texto in (("revisar", "para revisar"), ("dudoso", "sin confirmar"), ("pendiente", "para el bot sin subir"), ("error", "sin cargar")):
            if n[estado]:
                partes.append(f"{n[estado]} {texto}")
        adentro = cargados + n["ya_estaba"]
        if adentro == len(resultados) and not n["revisar"]:
            importado: bool | None = True
        else:
            importado = None if adentro or n["dudoso"] else False
        return importado, f"{', '.join(partes)}."
